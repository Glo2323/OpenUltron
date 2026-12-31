"""The projects database: registry, memory, activity, runs, delegations, alerts.

One SQLite file (``projects.db``), written by the server, by detached run
supervisors and by the CLI, so every write is a short transaction.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ultron.core.paths import get_data_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
    repository TEXT NOT NULL DEFAULT '', languages TEXT NOT NULL DEFAULT '[]',
    frameworks TEXT NOT NULL DEFAULT '[]', tools TEXT NOT NULL DEFAULT '[]',
    commands TEXT NOT NULL DEFAULT '{}', objective TEXT NOT NULL DEFAULT '',
    watch INTEGER NOT NULL DEFAULT 1, head TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL,
    last_activity REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL,
    kind TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL,
    created REAL NOT NULL, updated REAL NOT NULL, UNIQUE(project_id, kind, text)
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL,
    source TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '{}', ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS activity_project ON activity(project_id, id DESC);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL,
    argv TEXT NOT NULL, cwd TEXT NOT NULL, state TEXT NOT NULL,
    timeout REAL NOT NULL, supervisor_pid INTEGER, supervisor_started REAL,
    pid INTEGER, pid_started REAL, heartbeat REAL, returncode INTEGER,
    head TEXT NOT NULL DEFAULT '', dirty TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '', log TEXT NOT NULL,
    created REAL NOT NULL, started REAL, ended REAL,
    announced INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS runs_project ON runs(project_id, created DESC);
CREATE TABLE IF NOT EXISTS delegations (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, agent TEXT NOT NULL,
    kind TEXT NOT NULL, title TEXT NOT NULL, request TEXT NOT NULL,
    autonomy_id TEXT NOT NULL DEFAULT '', parent_id TEXT NOT NULL DEFAULT '',
    workspace TEXT NOT NULL, branch TEXT NOT NULL DEFAULT '',
    base TEXT NOT NULL DEFAULT '', fingerprint TEXT NOT NULL DEFAULT '',
    next_agent TEXT NOT NULL DEFAULT '', next_request TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS delegations_project ON delegations(project_id, created DESC);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, project_id TEXT NOT NULL,
    title TEXT NOT NULL, text TEXT NOT NULL, dedupe TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '{}', channels TEXT NOT NULL DEFAULT '[]',
    ts REAL NOT NULL, spoken INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS alerts_dedupe ON alerts(dedupe, ts DESC);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, goal TEXT NOT NULL,
    state TEXT NOT NULL, steps TEXT NOT NULL DEFAULT '[]',
    at INTEGER NOT NULL DEFAULT 0,
    task TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '{}',
    grade TEXT NOT NULL DEFAULT '', comment TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS assignments (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, objective TEXT NOT NULL,
    granted TEXT NOT NULL, state TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}', history TEXT NOT NULL DEFAULT '[]',
    created REAL NOT NULL, updated REAL NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""
_JSON = {
    "languages", "frameworks", "tools", "commands", "argv", "evidence", "channels",
    "result", "steps", "data", "history",
}  # fmt: skip
_TABLES = {
    "projects", "facts", "activity", "runs", "delegations", "alerts", "jobs",
    "assignments",
}  # fmt: skip


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class ProjectStore:
    """Small typed layer over SQLite: rows go in and come out as dicts."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else get_data_dir() / "projects.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._open() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(_SCHEMA)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=20)
        con.row_factory = sqlite3.Row
        try:
            with self._lock, con:
                yield con
        finally:
            con.close()

    @staticmethod
    def _out(row: sqlite3.Row) -> dict[str, Any]:
        return {
            key: json.loads(row[key]) if key in _JSON else row[key]
            for key in row.keys()  # noqa: SIM118 -- sqlite3.Row iterates over values
        }

    @staticmethod
    def _in(values: dict[str, Any]) -> dict[str, Any]:
        return {
            k: json.dumps(v, ensure_ascii=False) if k in _JSON else v
            for k, v in values.items()
        }

    def insert(self, table: str, **values: Any) -> int:
        assert table in _TABLES
        row = self._in(values)
        marks = ",".join("?" for _ in row)
        with self._open() as con:
            cur = con.execute(
                f"INSERT INTO {table} ({','.join(row)}) VALUES ({marks})",  # noqa: S608
                tuple(row.values()),
            )
            return int(cur.lastrowid or 0)

    def update(self, table: str, row_id: Any, **values: Any) -> bool:
        return self.update_where(table, "id=?", (row_id,), **values) > 0

    def update_where(
        self, table: str, where: str, params: tuple[Any, ...], **values: Any
    ) -> int:
        """Update rows; *where* is always written in this package, never input."""
        assert table in _TABLES
        row = self._in(values)
        sets = ",".join(f"{k}=?" for k in row)
        with self._open() as con:
            return con.execute(
                f"UPDATE {table} SET {sets} WHERE {where}",  # noqa: S608
                (*row.values(), *params),
            ).rowcount

    def rows(
        self, table: str, where: str = "1", params: tuple[Any, ...] = (), tail: str = ""
    ) -> list[dict[str, Any]]:
        assert table in _TABLES
        with self._open() as con:
            found = con.execute(
                f"SELECT * FROM {table} WHERE {where} {tail}",  # noqa: S608
                params,
            ).fetchall()
        return [self._out(r) for r in found]

    def get(self, table: str, row_id: Any) -> dict[str, Any] | None:
        found = self.rows(table, "id=?", (row_id,))
        return found[0] if found else None

    def delete(self, table: str, where: str, params: tuple[Any, ...]) -> int:
        assert table in _TABLES
        with self._open() as con:
            return con.execute(
                f"DELETE FROM {table} WHERE {where}",  # noqa: S608
                params,
            ).rowcount

    def meta(self, key: str, value: str | None = None) -> str | None:
        with self._open() as con:
            if value is not None:
                con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))
                return value
            row = con.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
            return row[0] if row else None

    def record(
        self,
        project_id: str,
        source: str,
        kind: str,
        text: str,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        """Add to a project's history. *source* says who is telling: ``agent``
        (a claim), ``repository``, ``process``, ``check`` (evidence), ``user``."""
        from ultron.server.ultron_safety import redact

        now = time.time()
        self.insert(
            "activity",
            project_id=project_id,
            source=source,
            kind=kind,
            text=redact(" ".join(text.split()))[:600],
            evidence=evidence or {},
            ts=now,
        )
        self.update("projects", project_id, last_activity=now)


_DEFAULT: dict[Path, ProjectStore] = {}
_DEFAULT_LOCK = threading.Lock()


def default_store() -> ProjectStore:
    """The store of the current data folder (tests move that folder)."""
    path = get_data_dir() / "projects.db"
    with _DEFAULT_LOCK:
        if path not in _DEFAULT:
            _DEFAULT[path] = ProjectStore(path)
        return _DEFAULT[path]


__all__ = ["ProjectStore", "default_store", "new_id"]
