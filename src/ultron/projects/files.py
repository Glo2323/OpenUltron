"""File work inside approved folders, where every change can be undone.

Before anything is overwritten, moved or deleted, the old version goes into
``file-history/`` with a journal entry. Deleting *is* moving there. Paths are
resolved first, so ``..`` and links can't lead out of an approved folder, and
files that usually hold secrets are refused.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Iterator

from ultron.core.paths import get_data_dir
from ultron.projects import policy
from ultron.security.file_policy import is_sensitive_file

_JUNCTION = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT
MAX_READ = 200_000
MAX_WRITE = 5_000_000
MAX_BACKUP = 2_000_000_000
SKIP = {
    "node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build", "target",
    ".next", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".idea", ".gradle",
}  # fmt: skip
_LOCK = threading.RLock()


class FileError(ValueError):
    """A file request that can't be done as asked. The text is shown to the user."""


def locate(value: str | Path, *, base: Path | None = None) -> Path:
    """The real path of *value*, only when it is in an approved folder."""
    text = str(value or "").strip()
    if not text or "\0" in text:
        raise FileError("Say which file or folder.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        if base is None:
            raise FileError("Give the full path, or name the project it is in.")
        path = base / path
    # The name itself may be a link: where it leads counts, not where it sits.
    real = path.resolve()
    if not policy.is_approved(real):
        raise FileError(
            f"{real} isn't in a folder you approved. Approve its folder first."
        )
    parts = {p.lower() for p in real.parts}
    if ".git" in parts:
        raise FileError("I don't touch Git's own data. Use Git commands for that.")
    if is_sensitive_file(path) or is_sensitive_file(real):
        raise FileError(f"{real.name} may hold secrets, so I leave it alone.")
    return real


def _not_a_root(path: Path) -> None:
    if any(folder.resolve().is_relative_to(path) for folder in policy.folders()):
        raise FileError("That's a whole approved folder. Name something inside it.")


# -- history -----------------------------------------------------------------------


def _history() -> Path:
    folder = get_data_dir() / "file-history"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _journal(entry: dict[str, Any]) -> dict[str, Any]:
    entry = {"id": uuid.uuid4().hex[:10], "ts": time.time(), **entry}
    with _LOCK, (_history() / "journal.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def history(limit: int = 50) -> list[dict[str, Any]]:
    """Changes, newest first, with those already undone marked."""
    try:
        lines = (_history() / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries: list[dict[str, Any]] = []
    undone: set[str] = set()
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # a line cut off by a crash
        if entry.get("op") == "undo":
            undone.add(entry["of"])
        else:
            entries.append(entry)
    for entry in entries:
        entry["undone"] = entry["id"] in undone
    return entries[::-1][:limit]


def _keep(path: Path) -> str:
    """A copy of a file about to change; its place in the history."""
    kept = _history() / uuid.uuid4().hex
    shutil.copy2(path, kept)
    return kept.name


# -- reading -----------------------------------------------------------------------


def read(path: Path) -> str:
    if not path.is_file():
        raise FileError(f"{path.name} isn't a file.")
    with path.open("rb") as f:
        raw = f.read(MAX_READ + 1)
    if b"\0" in raw[:8000]:
        raise FileError(f"{path.name} isn't a text file.")
    text = raw[:MAX_READ].decode("utf-8", "replace")
    return text + ("\n[cut off: the file is longer]" if len(raw) > MAX_READ else "")


def is_link(path: Path) -> bool:
    """A symbolic link, or a Windows junction, which Python 3.11 can't name."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    tag = getattr(info, "st_reparse_tag", 0)
    return stat.S_ISLNK(info.st_mode) or tag == _JUNCTION


def walk(root: Path, *, depth: int = 6, limit: int = 20_000) -> Iterator[Path]:
    """Files under *root*, without dependency folders, links or secrets."""
    seen = 0
    # Agents' copies are in Ultron's own private folder: there only the place inside
    # the copy says whether a file is a secret.
    ours = root.resolve().is_relative_to((get_data_dir() / "worktrees").resolve())
    for folder, dirs, names in os.walk(root):
        level = len(Path(folder).relative_to(root).parts)
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP and not is_link(Path(folder) / d)
        )
        if level >= depth:
            dirs[:] = []
        for name in sorted(names):
            seen += 1
            if seen > limit:
                return
            path = Path(folder) / name
            judged = Path(root.anchor) / path.relative_to(root) if ours else path
            if not path.is_symlink() and not is_sensitive_file(judged):
                yield path


def listing(path: Path, limit: int = 200) -> list[str]:
    if not path.is_dir():
        raise FileError(f"{path} isn't a folder.")
    items = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    shown = [p.name + ("/" if p.is_dir() else "") for p in items[:limit]]
    return shown + (
        [f"... and {len(items) - limit} more"] if len(items) > limit else []
    )


def search(root: Path, *, name: str = "", text: str = "", limit: int = 50) -> list[str]:
    """Files whose name contains *name*, or lines that contain *text*."""
    if not name and not text:
        raise FileError("Say what to search for: part of a name, or some text.")
    hits: list[str] = []
    for path in walk(root, depth=12):
        if name and name.lower() not in path.name.lower():
            continue
        shown = path.relative_to(root).as_posix()
        if not text:
            hits.append(shown)
        elif path.stat().st_size <= 1_000_000:
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            hits += [
                f"{shown}:{n}: {line.strip()[:160]}"
                for n, line in enumerate(lines, 1)
                if text.lower() in line.lower()
            ]
        if len(hits) >= limit:
            break
    return hits[:limit]


# -- changing ----------------------------------------------------------------------


def make_folder(path: Path) -> dict[str, Any]:
    if path.exists():
        raise FileError(f"{path.name} already exists.")
    path.mkdir(parents=True)
    return _journal({"op": "make_folder", "path": str(path)})


def write(path: Path, content: str, *, overwrite: bool = False) -> dict[str, Any]:
    data = content.encode("utf-8")
    if len(data) > MAX_WRITE:
        raise FileError("That's more than 5 MB of text.")
    if path.is_dir():
        raise FileError(f"{path.name} is a folder.")
    if path.exists() and not overwrite:
        raise FileError(f"{path.name} already exists. Say so if I should replace it.")
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = _keep(path) if path.exists() else ""
    mode = path.stat().st_mode if kept else None
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        temp.write_bytes(data)
        if mode is not None:
            os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    if path.read_bytes() != data:
        raise FileError(f"{path.name} doesn't hold what I wrote. Check the disk.")
    return _journal({"op": "write", "path": str(path), "kept": kept})


def replace_text(path: Path, old: str, new: str) -> dict[str, Any]:
    """Change one passage; it has to be there exactly once."""
    if not old:
        raise FileError("Say which text to replace.")
    if not path.is_file():
        raise FileError(f"{path.name} isn't a file.")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FileError(f"{path.name} isn't a text file.") from exc
    if "\r\n" in text and "\r\n" not in old:  # Windows line ends, which reading hides
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
    count = text.count(old)
    if count != 1:
        raise FileError(
            f"That text is in {path.name} {count} times; it has to be there once."
        )
    return write(path, text.replace(old, new), overwrite=True)


def move(source: Path, target: Path) -> dict[str, Any]:
    _check_move(source, target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    return _journal({"op": "move", "moves": [[str(source), str(target)]]})


def _check_move(source: Path, target: Path) -> None:
    if not source.exists():
        raise FileError(f"{source.name} isn't there.")
    _not_a_root(source)
    if target.exists():
        raise FileError(f"{target.name} already exists there, so I left it.")
    if target.is_relative_to(source):
        raise FileError("A folder can't go inside itself.")


def organize(moves: list[tuple[Path, Path]]) -> dict[str, Any]:
    """Several moves as one change: all of them, or none."""
    if not moves:
        raise FileError("There is nothing to move.")
    if len({t for _, t in moves}) < len(moves) or len({s for s, _ in moves}) < len(
        moves
    ):
        raise FileError("Two of those moves collide.")
    for source, target in moves:
        _check_move(source, target)
    done: list[tuple[Path, Path]] = []
    try:
        for source, target in moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
            done.append((source, target))
    except OSError as exc:
        for source, target in reversed(done):
            shutil.move(str(target), str(source))
        raise FileError(f"I put everything back: {exc}") from exc
    return _journal({"op": "move", "moves": [[str(s), str(t)] for s, t in moves]})


def copy(source: Path, target: Path) -> dict[str, Any]:
    if not source.exists():
        raise FileError(f"{source.name} isn't there.")
    if target.exists():
        raise FileError(f"{target.name} already exists there, so I left it.")
    if target.is_relative_to(source):
        raise FileError("A folder can't go inside itself.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target)
    return _journal({"op": "copy", "path": str(target)})


def delete(path: Path) -> dict[str, Any]:
    """Move into Ultron's bin, where `undo` finds it."""
    if not path.exists():
        raise FileError(f"{path.name} isn't there.")
    _not_a_root(path)
    kept = uuid.uuid4().hex
    shutil.move(str(path), str(_history() / kept))
    return _journal({"op": "delete", "path": str(path), "kept": kept})


def backup(folder: Path) -> Path:
    """A zip of a folder, without dependencies and secrets."""
    if not folder.is_dir():
        raise FileError(f"{folder.name} isn't a folder.")
    target = get_data_dir() / "backups"
    target.mkdir(parents=True, exist_ok=True)
    archive = target / f"{folder.name}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    part = archive.with_suffix(".part")
    size = 0
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for path in walk(folder, depth=40, limit=200_000):
                size += path.stat().st_size
                if size > MAX_BACKUP:
                    raise FileError("That folder is over 2 GB, too big for a backup.")
                z.write(path, path.relative_to(folder))
        with zipfile.ZipFile(part) as z:
            if z.testzip() is not None:
                raise FileError("The backup didn't read back correctly.")
        part.replace(archive)
    finally:
        part.unlink(missing_ok=True)
    return archive


def undo(entry_id: str = "") -> str:
    """Take back one change: the given one, or the newest not yet undone."""
    with _LOCK:
        entry = next(
            (
                e
                for e in history(10_000)
                if (e["id"] == entry_id if entry_id else not e["undone"])
            ),
            None,
        )
        if entry is None:
            raise FileError("There is no change of mine to undo.")
        if entry["undone"]:
            raise FileError("That change is already undone.")
        text = _undo(entry)
        _journal({"op": "undo", "of": entry["id"]})
        return text


def _undo(entry: dict[str, Any]) -> str:
    op = entry["op"]
    if op == "move":
        pairs = [(Path(s), Path(t)) for s, t in entry["moves"]]
        for source, target in pairs:
            if not target.exists() or source.exists():
                raise FileError(f"{target.name} has changed since, so I left it.")
            _still_approved(source)
        for source, target in reversed(pairs):
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(source))
        return f"Moved {len(pairs)} item{'s' * (len(pairs) != 1)} back."
    path = Path(entry["path"])
    _still_approved(path)
    kept = _history() / entry["kept"] if entry.get("kept") else None
    if op == "delete":
        if path.exists():
            raise FileError(f"There is a new {path.name} there, so I left it.")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(kept), str(path))
        return f"Restored {path.name}."
    if op == "make_folder":
        try:
            path.rmdir()
        except OSError as exc:
            raise FileError(f"{path.name} isn't empty, so I left it.") from exc
        return f"Removed the folder {path.name}."
    # write and copy: put the old version back, keeping the one it replaces
    if path.exists():
        shutil.move(str(path), str(_history() / uuid.uuid4().hex))
    if kept is not None:
        shutil.copy2(kept, path)
        return f"Put the earlier {path.name} back."
    return f"Took {path.name} away again."


def _still_approved(path: Path) -> None:
    if not policy.is_approved(path):
        raise FileError(f"{path.parent} is no longer an approved folder.")


__all__ = [
    "FileError",
    "backup",
    "copy",
    "delete",
    "history",
    "is_link",
    "listing",
    "locate",
    "make_folder",
    "move",
    "organize",
    "read",
    "replace_text",
    "search",
    "undo",
    "walk",
    "write",
]
