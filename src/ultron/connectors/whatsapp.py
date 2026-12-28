"""WhatsApp chat export connector.

Reads WhatsApp chat history from exported .txt files.  WhatsApp allows
exporting individual chats via *Chat → More → Export Chat* on iOS/Android,
producing plain-text files in a well-known format.

Export line format::

    1/15/24, 10:30 AM - Alice: Hey, how are you?
    1/15/24, 10:31 AM - Bob: Good thanks! Working on the project.

The date order, the 12- or 24-hour clock and, on iPhone, brackets around the
timestamp depend on the phone.

Each .txt file in the configured directory is parsed and yielded as a
single :class:`~openjarvis.connectors._stubs.Document` with ``doc_type``
``"message"`` and the message lines joined as content.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, List, Optional

from ultron.connectors._stubs import BaseConnector, Document, SyncStatus
from ultron.core.registry import ConnectorRegistry
from ultron.tools._stubs import ToolSpec

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Export line regex
# ---------------------------------------------------------------------------

# The date and clock follow the phone's language and region.  Matches lines like:
#   1/15/24, 10:30 AM - Sender: Message text        (Android, 12-hour clock)
#   15/01/2024, 22:30 - Sender: Message text        (Android, 24-hour clock)
#   15.01.24, 22:30 - Sender: Message text          (Android, German)
#   [15/01/2024, 22:30:05] Sender: Message text     (iPhone)
_LINE_RE = re.compile(
    r"^\[?(?P<timestamp>"
    r"(?P<first>\d{1,2})[/.-](?P<second>\d{1,2})[/.-](?P<year>\d{4}|\d{2}),?\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::\d{2})?"
    r"(?:\s*(?P<half>[AaPp])\.?\s?[Mm]\.?)?)"
    r"(?:\]|\s*-)\s*(?P<sender>.+?):\s*(?P<text>.+)$"
)

# iPhone exports put invisible direction marks before some lines.
_INVISIBLE = "\u200e\u200f\ufeff"


def _is_day_first(matches: List[re.Match[str]]) -> bool:
    """Tell whether the dates of one export are day/month or month/day.

    Every line of a file has the same order, so one number above 12 settles it.
    Without one, a 12-hour clock with slashes is read as month/day (US) and
    anything else as day/month.
    """
    if any(int(m["first"]) > 12 for m in matches):
        return True
    if any(int(m["second"]) > 12 for m in matches):
        return False
    return not all(m["half"] and "/" in m["timestamp"] for m in matches)


def _parse_timestamp(m: re.Match[str], *, day_first: bool) -> Optional[datetime]:
    """Turn the timestamp of a matched line into an aware datetime.

    Exports show the phone's local time without an offset, so read it in this
    computer's time zone.
    """
    first, second, year = int(m["first"]), int(m["second"]), int(m["year"])
    day, month = (first, second) if day_first else (second, first)
    hour = int(m["hour"])
    if m["half"]:
        hour = hour % 12 + (12 if m["half"] in "Pp" else 0)
    try:
        ts = datetime(
            year if year > 99 else 2000 + year,
            month,
            day,
            hour,
            int(m["minute"]),
        ).astimezone()
        ts.astimezone(timezone.utc)  # a date at the edge of the range fails here
        return ts
    except (ValueError, OverflowError, OSError):
        logger.debug("Could not parse WhatsApp timestamp: %r", m["timestamp"])
        return None


# ---------------------------------------------------------------------------
# WhatsAppConnector
# ---------------------------------------------------------------------------


@ConnectorRegistry.register("whatsapp")
class WhatsAppConnector(BaseConnector):
    """Read WhatsApp message history from exported .txt files.

    WhatsApp allows exporting individual chats as plain-text files via
    *Chat → More → Export Chat*.  Point this connector at the directory
    containing those files (one file per chat) and it will parse each file
    into a :class:`~openjarvis.connectors._stubs.Document`.

    Parameters
    ----------
    export_path:
        Path to the directory containing WhatsApp export .txt files.
        If empty, no documents are yielded.
    """

    connector_id = "whatsapp"
    display_name = "WhatsApp"
    auth_type = "filesystem"

    def __init__(self, export_path: str = "") -> None:
        self._export_path = Path(export_path) if export_path else Path("")
        self._items_synced: int = 0
        self._items_total: int = 0
        self._last_sync: Optional[datetime] = None

    # ------------------------------------------------------------------
    # BaseConnector interface
    # ------------------------------------------------------------------

    def is_connected(self) -> bool:
        """Return ``True`` if the export directory exists and contains .txt files."""
        if not self._export_path or not self._export_path.is_dir():
            return False
        return any(self._export_path.glob("*.txt"))

    def disconnect(self) -> None:
        """No-op: filesystem connector has nothing to disconnect."""

    def sync(
        self,
        *,
        since: Optional[datetime] = None,
        cursor: Optional[str] = None,  # noqa: ARG002
    ) -> Iterator[Document]:
        """Parse WhatsApp export files and yield one Document per chat file.

        Parameters
        ----------
        since:
            If provided, skip files (chats) whose most recent message is
            before this datetime.  A file is included if *any* of its
            messages are on or after *since*.
        cursor:
            Not used (included for API compatibility).

        Yields
        ------
        Document
            One document per .txt export file.  The document content is the
            full parsed text of the chat with timestamp and sender prefixes.
            Participants are extracted from the set of senders found.
        """
        if not self._export_path or not self._export_path.is_dir():
            return

        txt_files = sorted(self._export_path.glob("*.txt"))
        self._items_total = len(txt_files)
        synced = 0

        # A since without a time zone is local time, like the export's times.
        since_utc = since.astimezone(timezone.utc) if since is not None else None

        for txt_file in txt_files:
            doc = self._parse_export_file(txt_file, since=since_utc)
            if doc is not None:
                synced += 1
                yield doc

        self._items_synced = synced
        self._last_sync = datetime.now(tz=timezone.utc)

    def sync_status(self) -> SyncStatus:
        """Return sync progress from the most recent :meth:`sync` call."""
        return SyncStatus(
            state="idle",
            items_synced=self._items_synced,
            items_total=self._items_total,
            last_sync=self._last_sync,
        )

    # ------------------------------------------------------------------
    # MCP tools
    # ------------------------------------------------------------------

    def mcp_tools(self) -> List[ToolSpec]:
        """Expose two MCP tool specs for real-time WhatsApp queries."""
        return [
            ToolSpec(
                name="whatsapp_search_messages",
                description=(
                    "Search WhatsApp messages by keyword or sender name. "
                    "Returns matching messages with sender and timestamp."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query string",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of messages to return",
                            "default": 20,
                        },
                    },
                    "required": ["query"],
                },
                category="knowledge",
            ),
            ToolSpec(
                name="whatsapp_get_chat",
                description=(
                    "Retrieve the full message history for a specific WhatsApp chat "
                    "by chat name (the export filename without the .txt extension)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "chat_name": {
                            "type": "string",
                            "description": (
                                "Name of the chat (matches the .txt filename, "
                                "e.g. 'WhatsApp Chat with Alice')"
                            ),
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of messages to return",
                            "default": 50,
                        },
                    },
                    "required": ["chat_name"],
                },
                category="knowledge",
            ),
        ]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _parse_export_file(
        self, path: Path, *, since: Optional[datetime] = None
    ) -> Optional[Document]:
        """Parse a single WhatsApp export .txt file.

        Returns a :class:`Document` if the file contains parseable messages
        that are on or after *since*, or ``None`` if it should be skipped.
        """
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            logger.warning("Could not read WhatsApp export file: %s", path)
            return None

        chat_name = path.stem
        lines: List[str] = []
        participants: set[str] = set()
        latest_ts: Optional[datetime] = None
        earliest_ts: Optional[datetime] = None

        raw_lines = [line.strip().lstrip(_INVISIBLE) for line in raw.splitlines()]
        parsed_lines = [(line, _LINE_RE.match(line)) for line in raw_lines]
        day_first = _is_day_first([m for _, m in parsed_lines if m])

        for raw_line, m in parsed_lines:
            if not m:
                # System message or continuation line — append to previous
                if lines:
                    lines[-1] = lines[-1] + " " + raw_line
                continue

            sender, text = m["sender"], m["text"]
            dt = _parse_timestamp(m, day_first=day_first)

            participants.add(sender)

            if dt is not None:
                if earliest_ts is None or dt < earliest_ts:
                    earliest_ts = dt
                if latest_ts is None or dt > latest_ts:
                    latest_ts = dt

            # Format: "[timestamp] Sender: message"
            ts_label = dt.strftime("%Y-%m-%d %H:%M") if dt else m["timestamp"]
            lines.append(f"[{ts_label}] {sender}: {text}")

        if not lines:
            return None

        # Apply since filter: skip the whole chat if the latest message
        # predates the since threshold.
        if since is not None and latest_ts is not None and latest_ts < since:
            return None

        content = "\n".join(lines)
        path_hash = hashlib.sha1(path.name.encode(), usedforsecurity=False)
        doc_id = f"whatsapp:{path_hash.hexdigest()[:16]}"

        return Document(
            doc_id=doc_id,
            source="whatsapp",
            doc_type="message",
            content=content,
            title=chat_name,
            participants=sorted(participants),
            timestamp=(earliest_ts or datetime.now()).astimezone(timezone.utc),
            metadata={
                "chat_name": chat_name,
                "export_file": str(path),
                "message_count": len(lines),
            },
        )


__all__ = ["WhatsAppConnector"]
