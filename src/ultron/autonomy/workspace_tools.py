"""Workspace-confined filesystem operations for the native autonomy worker."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ultron.core.types import ToolResult
from ultron.tools._stubs import BaseTool, ToolSpec

_MAX_FILE_BYTES = 10 * 1024 * 1024
_MAX_READ_BYTES = 1024 * 1024
_MAX_RESULTS = 100
_SKIP_DIRS = {".git", ".ultron-backups", "__pycache__", "node_modules", ".venv"}


class WorkspaceFilesystemTool(BaseTool):
    """Read, search, create, edit, copy, and inspect workspace files.

    Every source and destination is resolved beneath the authorized workspace.
    Existing file contents are copied to a private backup directory before
    edits or moves. Moving a file is unavailable unless the task itself was
    separately approved.
    """

    tool_id = "workspace_fs"

    def __init__(
        self,
        workspace: str | Path,
        *,
        project_id: str,
        allow_destructive: bool = False,
        backup_root: str | Path,
    ) -> None:
        self._root = Path(workspace).expanduser().resolve(strict=True)
        if not self._root.is_dir():
            raise ValueError("Workspace must be an existing directory.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", project_id):
            raise ValueError("Project ID is not a safe backup namespace.")
        self._project_id = project_id
        self._allow_destructive = allow_destructive
        self._backup_root = (
            Path(backup_root).expanduser().resolve() / project_id
        ).resolve()
        if self._within(self._backup_root, self._root):
            raise ValueError("Backups must be stored outside the authorized workspace.")
        self._audit_log: list[dict[str, Any]] = []

    @property
    def audit_log(self) -> list[dict[str, Any]]:
        """Return a copy of metadata-only operation records."""
        return [dict(entry) for entry in self._audit_log]

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="workspace_fs",
            description=(
                "Perform a filesystem operation inside the authorized project "
                "workspace only. Operations: list, read, write, append, search, "
                "metadata, mkdir, copy, move. Edits are backed up outside the "
                "workspace. Move is available only for a separately approved task."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": [
                            "list",
                            "read",
                            "write",
                            "append",
                            "search",
                            "metadata",
                            "mkdir",
                            "copy",
                            "move",
                        ],
                    },
                    "path": {"type": "string"},
                    "destination": {"type": "string"},
                    "content": {"type": "string"},
                    "query": {"type": "string"},
                    "pattern": {"type": "string"},
                    "create_dirs": {"type": "boolean"},
                },
                "required": ["operation"],
            },
            category="filesystem",
            timeout_seconds=30.0,
            required_capabilities=["file:write"],
        )

    def execute(self, **params: Any) -> ToolResult:
        operation = str(params.get("operation") or "").strip().lower()
        try:
            handlers = {
                "list": self._list,
                "read": self._read,
                "write": self._write,
                "append": self._append,
                "search": self._search,
                "metadata": self._metadata,
                "mkdir": self._mkdir,
                "copy": self._copy,
                "move": self._move,
            }
            handler = handlers.get(operation)
            if handler is None:
                return self._failure(
                    f"Unsupported filesystem operation: {operation or '(empty)'}."
                )
            result = handler(params)
        except (OSError, UnicodeError, ValueError) as exc:
            result = self._failure(f"{operation} failed: {exc}")
        record: dict[str, Any] = {
            "operation": operation or "invalid",
            "success": result.success,
        }
        for key in ("path", "destination"):
            value = params.get(key)
            if isinstance(value, str):
                try:
                    record[key] = self._relative(self._resolve(value, allow_root=True))
                except (OSError, ValueError):
                    pass
        for key in ("size_bytes", "backup_created", "match_count"):
            if key in result.metadata:
                record[key] = result.metadata[key]
        self._audit_log.append(record)
        return result

    def _resolve(self, value: Any, *, allow_root: bool = False) -> Path:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("A non-empty workspace-relative path is required.")
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            candidate = self._root / candidate
        resolved = candidate.resolve(strict=False)
        if not self._within(resolved, self._root):
            raise ValueError("Path is outside the authorized workspace.")
        relative = resolved.relative_to(self._root)
        if not allow_root and relative == Path("."):
            raise ValueError("The workspace root is not a file path.")
        if any(part.lower() in _SKIP_DIRS for part in relative.parts):
            raise ValueError(
                "Access to internal metadata or dependency directories is denied."
            )
        from ultron.security.file_policy import is_sensitive_file

        if is_sensitive_file(candidate) or is_sensitive_file(resolved):
            raise ValueError("Access to sensitive files is denied.")
        return resolved

    @staticmethod
    def _within(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def _list(self, params: dict[str, Any]) -> ToolResult:
        directory = self._resolve(params.get("path", "."), allow_root=True)
        if not directory.is_dir():
            return self._failure(f"Not a directory: {params.get('path', '.')}")
        items = []
        for child in sorted(directory.iterdir(), key=lambda item: item.name.lower()):
            try:
                resolved = self._resolve(str(child), allow_root=True)
            except ValueError:
                continue
            if child.name.lower() in _SKIP_DIRS:
                continue
            try:
                stat = resolved.stat()
            except OSError:
                continue
            items.append(
                {
                    "name": child.name,
                    "type": "directory" if resolved.is_dir() else "file",
                    "size_bytes": stat.st_size if resolved.is_file() else None,
                }
            )
            if len(items) >= _MAX_RESULTS:
                break
        return self._success(f"Listed {len(items)} item(s).", items=items)

    def _read(self, params: dict[str, Any]) -> ToolResult:
        path = self._resolve(params.get("path"))
        if not path.is_file():
            return self._failure(f"Not a file: {params.get('path')}")
        size = path.stat().st_size
        if size > _MAX_READ_BYTES:
            return self._failure(f"File too large to read ({size} bytes).")
        raw = path.read_bytes()
        if b"\x00" in raw:
            return self._failure("Binary files are not supported by text read.")
        text = raw.decode("utf-8", errors="replace")
        return self._success(text, path=self._relative(path), size_bytes=size)

    def _write(self, params: dict[str, Any]) -> ToolResult:
        path = self._resolve(params.get("path"))
        content = params.get("content")
        if not isinstance(content, str):
            return self._failure("content must be a string.")
        new_bytes = content.encode("utf-8")
        if len(new_bytes) > _MAX_FILE_BYTES:
            return self._failure("Content exceeds the 10 MB limit.")
        return self._replace(
            path, new_bytes, create_dirs=bool(params.get("create_dirs"))
        )

    def _append(self, params: dict[str, Any]) -> ToolResult:
        path = self._resolve(params.get("path"))
        content = params.get("content")
        if not isinstance(content, str):
            return self._failure("content must be a string.")
        old_bytes = path.read_bytes() if path.exists() else b""
        new_bytes = old_bytes + content.encode("utf-8")
        if len(new_bytes) > _MAX_FILE_BYTES:
            return self._failure("Resulting file exceeds the 10 MB limit.")
        return self._replace(
            path, new_bytes, create_dirs=bool(params.get("create_dirs"))
        )

    def _replace(
        self, path: Path, content: bytes, *, create_dirs: bool
    ) -> ToolResult:
        if create_dirs:
            path.parent.mkdir(parents=True, exist_ok=True)
        elif not path.parent.is_dir():
            return self._failure(f"Parent directory does not exist: {path.parent}")
        backup_created = self._backup(path) if path.is_file() else False
        old_mode = path.stat().st_mode if path.exists() else None
        fd, temporary_name = tempfile.mkstemp(
            prefix=".ultron-write-", dir=str(path.parent)
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if old_mode is not None:
                temporary.chmod(old_mode)
            os.replace(temporary, path)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        if path.read_bytes() != content:
            return self._failure("Write verification failed; bytes did not match.")
        return self._success(
            f"Wrote and verified {self._relative(path)}.",
            path=self._relative(path),
            size_bytes=len(content),
            backup_created=backup_created,
        )

    def _search(self, params: dict[str, Any]) -> ToolResult:
        query = params.get("query")
        if not isinstance(query, str) or not query:
            return self._failure("search requires a non-empty query.")
        pattern = str(params.get("pattern") or "*")
        matches: list[str] = []
        needle = query.casefold()
        for current, dirs, names in os.walk(self._root, followlinks=False):
            dirs[:] = [
                name
                for name in dirs
                if name.lower() not in _SKIP_DIRS
                and not (Path(current) / name).is_symlink()
            ]
            for name in names:
                if len(matches) >= _MAX_RESULTS:
                    break
                if not fnmatch.fnmatchcase(name, pattern):
                    continue
                candidate = Path(current) / name
                try:
                    path = self._resolve(str(candidate))
                    if not path.is_file() or path.stat().st_size > _MAX_READ_BYTES:
                        continue
                    text = path.read_text(encoding="utf-8", errors="replace")
                except (OSError, ValueError):
                    continue
                for line_number, line in enumerate(text.splitlines(), start=1):
                    if needle in line.casefold():
                        matches.append(
                            f"{self._relative(path)}:{line_number}: {line[:300]}"
                        )
                        if len(matches) >= _MAX_RESULTS:
                            break
            if len(matches) >= _MAX_RESULTS:
                break
        return self._success(
            "\n".join(matches) if matches else "No matches found.",
            match_count=len(matches),
        )

    def _metadata(self, params: dict[str, Any]) -> ToolResult:
        path = self._resolve(params.get("path"), allow_root=True)
        stat = path.stat()
        return self._success(
            f"{self._relative(path)}: "
            f"{'directory' if path.is_dir() else 'file'}, {stat.st_size} bytes.",
            path=self._relative(path),
            is_directory=path.is_dir(),
            size_bytes=stat.st_size,
            modified_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        )

    def _mkdir(self, params: dict[str, Any]) -> ToolResult:
        path = self._resolve(params.get("path"))
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            return self._failure("Directory creation could not be verified.")
        return self._success(f"Created directory {self._relative(path)}.")

    def _copy(self, params: dict[str, Any]) -> ToolResult:
        source = self._resolve(params.get("path"))
        destination = self._resolve(params.get("destination"))
        if not source.is_file():
            return self._failure(f"Copy source is not a file: {params.get('path')}")
        if destination.exists():
            return self._failure("Copy refuses to overwrite an existing destination.")
        if source.stat().st_size > _MAX_FILE_BYTES:
            return self._failure("Copy source exceeds the 10 MB limit.")
        if params.get("create_dirs"):
            destination.parent.mkdir(parents=True, exist_ok=True)
        elif not destination.parent.is_dir():
            return self._failure("Copy destination parent does not exist.")
        shutil.copy2(source, destination)
        if destination.read_bytes() != source.read_bytes():
            return self._failure("Copy verification failed; contents did not match.")
        return self._success(
            f"Copied {self._relative(source)} to {self._relative(destination)}."
        )

    def _move(self, params: dict[str, Any]) -> ToolResult:
        if not self._allow_destructive:
            return self._failure(
                "Move is destructive and requires a separately approved task."
            )
        source = self._resolve(params.get("path"))
        destination = self._resolve(params.get("destination"))
        if not source.is_file():
            return self._failure(f"Move source is not a file: {params.get('path')}")
        if source.stat().st_size > _MAX_FILE_BYTES:
            return self._failure("Move source exceeds the 10 MB limit.")
        if destination.exists():
            return self._failure("Move refuses to overwrite an existing destination.")
        if params.get("create_dirs"):
            destination.parent.mkdir(parents=True, exist_ok=True)
        elif not destination.parent.is_dir():
            return self._failure("Move destination parent does not exist.")
        self._backup(source)
        original = source.read_bytes()
        source.replace(destination)
        if source.exists() or not destination.is_file():
            return self._failure("Move could not be verified.")
        if destination.read_bytes() != original:
            return self._failure("Move verification failed; contents did not match.")
        return self._success(
            f"Moved {self._relative(source)} to {self._relative(destination)} "
            "after backing up the source."
        )

    def _backup(self, path: Path) -> bool:
        if not path.is_file():
            return False
        relative = path.relative_to(self._root)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        backup = (
            self._backup_root
            / relative.parent
            / f"{relative.name}.{stamp}.bak"
        )
        directory = self._backup_root
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            directory.chmod(0o700)
        for part in relative.parent.parts:
            directory = directory / part
            directory.mkdir(exist_ok=True, mode=0o700)
            if os.name != "nt":
                directory.chmod(0o700)
        shutil.copy2(path, backup)
        if os.name != "nt":
            backup.chmod(0o600)
        if backup.read_bytes() != path.read_bytes():
            raise OSError("Backup verification failed.")
        return True

    def _relative(self, path: Path) -> str:
        return path.relative_to(self._root).as_posix() or "."

    @staticmethod
    def _success(content: str, **metadata: Any) -> ToolResult:
        return ToolResult(
            tool_name="workspace_fs",
            content=content,
            success=True,
            metadata=metadata,
        )

    @staticmethod
    def _failure(content: str) -> ToolResult:
        return ToolResult(tool_name="workspace_fs", content=content, success=False)


__all__ = ["WorkspaceFilesystemTool"]
