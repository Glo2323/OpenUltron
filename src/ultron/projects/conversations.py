"""What the user and Claude Code said to each other on this PC.

Claude Code keeps each conversation in a file of its own. Only the words of both
sides are read, only for folders the user approved, and never what tools printed.

The user chose that their words stay on this PC. So the Projects page shows them, and
they never go into the chat: from there they would reach the AI model with the next
question, and an online voice when they are spoken. Chats on claude.ai aren't on this
PC, so they can't be read here.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from ultron.projects import policy

# Read from the end, in pieces. One pasted picture is a line of megabytes, so the last
# words can be far from the end of the file.
CHUNK_BYTES = 1_000_000
MOST_BYTES = 150_000_000
_NOT_WORDS = re.compile(
    r"<(system-reminder|command-\w+|local-command-\w+|task-notification|ide_\w+)\b"
    r".*?</\1>",
    re.S,
)
# Text other programs put in the user's place. It isn't what the user said.
_NOT_THE_USER = re.compile(
    r"\s*(?:<[a-z][\w-]*[\s>]|\[(?:SYSTEM|MESSAGE FROM|Request interrupted)|Caveat: )"
)


def folder_of(project: Path) -> Path:
    """Where Claude Code keeps the conversations of a folder."""
    name = re.sub(r"[^A-Za-z0-9]", "-", str(project))
    return Path.home() / ".claude" / "projects" / name


def _files(project: Path) -> list[Path]:
    found = []
    try:
        for path in folder_of(project).glob("*.jsonl"):
            found.append((path.stat().st_mtime, path))
    except OSError:
        pass
    return [path for _, path in sorted(found, reverse=True)]


def _lines_from_end(path: Path) -> Iterator[bytes]:
    """The whole lines of a file, the last one first."""
    with path.open("rb") as f:
        at = f.seek(0, 2)
        stop = max(0, at - MOST_BYTES)
        pieces: list[bytes] = []  # of the line whose start isn't read yet, last first
        while at > stop:
            size = min(CHUNK_BYTES, at - stop)
            at -= size
            f.seek(at)
            first, *rest = f.read(size).split(b"\n")
            if rest:
                yield b"".join([rest.pop(), *reversed(pieces)])
                yield from reversed(rest)
                pieces = []
            pieces.append(first)
        if at == 0:
            yield b"".join(reversed(pieces))


def _words(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(part.get("text") or "")
        for part in content
        if isinstance(part, dict) and part.get("type") == "text"
    )


_CHAT = re.compile(r"<message\b(?P<about>[^>]*)>(?P<text>.*?)</message>", re.S)


def _own_words(text: str) -> str:
    """What the user wrote, out of what was put around it, or ""."""
    bare = re.sub(r'^(?:@"[^"\n]*"\s*)+', "", text)  # files sent along
    sent = "(sent a file)" if bare != text else ""
    text = bare
    if text.startswith("<wake"):  # a chat elsewhere, passed on to Claude Code here
        text = "\n".join(
            html.unescape(m["text"])
            for m in _CHAT.finditer(text)
            if 'from="human"' in m["about"] and 'trust="principal"' in m["about"]
        ).strip()
        return text or sent
    text = re.sub(r"</?pasted_content\b[^>]*>", "", text).strip()
    return "" if _NOT_THE_USER.match(text) else text or sent


def _time(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def read(path: Path, limit: int = 20) -> list[dict[str, Any]]:
    """The last things said in one conversation, oldest first, without secrets."""
    from ultron.server.ultron_safety import redact

    said: list[dict[str, Any]] = []  # newest first
    for line in _lines_from_end(path):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") not in ("user", "assistant"):
            continue
        if (
            item.get("isSidechain")
            or item.get("isMeta")
            or item.get("isCompactSummary")
        ):
            continue
        message = item.get("message")
        text = _words(message.get("content") if isinstance(message, dict) else None)
        text = _NOT_WORDS.sub("", text).strip()
        who = "you" if item["type"] == "user" else "claude"
        text = _own_words(text) if who == "you" else text
        if not text:
            continue
        if said and said[-1]["who"] == who == "claude":
            said[-1]["text"] = f"{text}\n{said[-1]['text']}"  # one answer, in pieces
        elif len(said) == limit:
            break
        else:
            said.append({"who": who, "text": text, "ts": _time(item.get("timestamp"))})
    return [{**s, "text": redact(s["text"])[-1500:]} for s in reversed(said)]


def recent(project: Path, limit: int = 20) -> dict[str, Any]:
    """The newest conversation in a project that has words in it."""
    if not policy.is_approved(project):
        raise policy.Refused(f"{project} isn't in a folder you approved.")
    files = _files(project)
    for path in files[:5]:
        try:
            said = read(path, limit)
        except OSError:
            continue
        if said:
            return {"id": path.stem, "said": said, "count": len(files)}
    return {"id": "", "said": [], "count": len(files)}


__all__ = ["folder_of", "read", "recent"]
