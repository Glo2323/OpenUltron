"""Read and write the Markdown memory files (MEMORY.md, USER.md) without data loss."""

from __future__ import annotations

import locale
from pathlib import Path


def read_memory_file(path: Path) -> str:
    """Return the file's text, or ``""`` if it does not exist.

    The files are UTF-8. Older versions wrote them in the system's encoding
    (cp1252 on many Windows PCs), so fall back to that for a file which isn't.
    """
    if not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        encoding = locale.getpreferredencoding(False)
        return path.read_text(encoding=encoding, errors="replace")


def write_memory_file(path: Path, text: str) -> None:
    """Write *text* as UTF-8.

    Opening the file empties it, so nothing may fail to encode after that. Half
    of an emoji, which JSON from a model can contain, is the one thing UTF-8
    can't hold: it becomes "?".
    """
    text = text.encode("utf-8", errors="replace").decode("utf-8")
    path.write_text(text, encoding="utf-8")
