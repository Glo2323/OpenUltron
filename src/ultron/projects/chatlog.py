"""What Ultron and an agent say to each other, written down while it happens.

Claude Code keeps such a record itself. For OpenCode Ultron writes one from the events
its CLI prints, because where OpenCode keeps its own changes with its version. It stays
on this PC, without passwords, contents of files or what commands printed.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from ultron.core.paths import get_data_dir

KEPT_DAYS = 60
_MOST_BYTES = 3_000_000


def _file(task_id: str) -> Path:
    name = re.sub(r"[^A-Za-z0-9_-]", "", task_id)
    return get_data_dir() / "agent-chats" / f"{name}.jsonl"


def add(task_id: str, who: str, text: str) -> None:
    """*who* is ``ultron``, ``agent`` or ``step``. A record must never stop the work."""
    from ultron.server.ultron_safety import redact

    text = text.strip()
    if not text:
        return
    path = _file(task_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _MOST_BYTES:
            return
        line = {"who": who, "text": redact(text)[:20_000], "ts": time.time()}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read(task_id: str) -> list[dict[str, Any]]:
    try:
        lines = _file(task_id).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    said = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue  # it is being written
        if isinstance(item, dict) and {"who", "text", "ts"} <= item.keys():
            said.append(item)
    return said


def prune() -> None:
    """Forget chats nobody added to for a long time."""
    for path in (get_data_dir() / "agent-chats").glob("*.jsonl"):
        try:
            if time.time() - path.stat().st_mtime > KEPT_DAYS * 86400:
                path.unlink()
        except OSError:
            pass


__all__ = ["add", "prune", "read"]
