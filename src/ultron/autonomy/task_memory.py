"""SQLite persistence and atomic state transitions for autonomy projects."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ultron.autonomy.models import Project, Task, TaskState
from ultron.core.paths import get_data_dir


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskMemory:
    """Durable project/task store with serialized, transactional updates."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            db_path = get_data_dir() / "autonomy.db"
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS autonomy_projects (
                    id TEXT PRIMARY KEY,
                    plan_hash TEXT NOT NULL UNIQUE,
                    objective TEXT NOT NULL,
                    workspace TEXT NOT NULL,
                    model TEXT NOT NULL,
                    agent TEXT NOT NULL DEFAULT 'build',
                    status TEXT NOT NULL,
                    authorized_at TEXT,
                    max_opencode_calls INTEGER NOT NULL,
                    opencode_calls INTEGER NOT NULL DEFAULT 0,
                    max_runtime_seconds INTEGER NOT NULL,
                    max_memory_mb INTEGER NOT NULL DEFAULT 4096,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS autonomy_tasks (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES autonomy_projects(id),
                    task_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    milestone TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    dependencies TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    requires_approval INTEGER NOT NULL,
                    retry_safe INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL,
                    timeout_seconds INTEGER NOT NULL,
                    verification TEXT NOT NULL,
                    browser_hosts TEXT NOT NULL DEFAULT '[]',
                    opencode_session TEXT,
                    result TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    files_modified TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    claim_id TEXT,
                    worker_pid INTEGER,
                    worker_started_at REAL,
                    executor_pid INTEGER,
                    executor_started_at REAL,
                    UNIQUE(project_id, task_key)
                );
                CREATE INDEX IF NOT EXISTS autonomy_tasks_ready
                    ON autonomy_tasks(project_id, state, priority DESC, created_at);
                CREATE TABLE IF NOT EXISTS autonomy_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    task_id TEXT,
                    kind TEXT NOT NULL,
                    message TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS autonomy_events_project
                    ON autonomy_events(project_id, id DESC);
                """
            )
            self._ensure_column(
                "autonomy_projects", "agent", "TEXT NOT NULL DEFAULT 'build'"
            )
            self._ensure_column(
                "autonomy_projects", "max_memory_mb", "INTEGER NOT NULL DEFAULT 4096"
            )
            self._ensure_column("autonomy_tasks", "claim_id", "TEXT")
            self._ensure_column("autonomy_tasks", "worker_pid", "INTEGER")
            self._ensure_column("autonomy_tasks", "worker_started_at", "REAL")
            self._ensure_column("autonomy_tasks", "executor_pid", "INTEGER")
            self._ensure_column("autonomy_tasks", "executor_started_at", "REAL")
            self._ensure_column(
                "autonomy_tasks", "browser_hosts", "TEXT NOT NULL DEFAULT '[]'"
            )
            self._conn.execute(
                "UPDATE autonomy_tasks SET state=? WHERE state=?",
                (TaskState.QUEUED.value, TaskState.PENDING.value),
            )
            self._conn.commit()

    def _ensure_column(self, table: str, column: str, declaration: str) -> None:
        """Add a field to an autonomy database created by an earlier version."""
        columns = {
            row["name"]
            for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")

    def create_project(
        self,
        *,
        project_id: str,
        plan_hash: str,
        objective: str,
        workspace: str,
        model: str,
        agent: str,
        max_opencode_calls: int,
        max_runtime_seconds: int,
        max_memory_mb: int,
        tasks: list[dict[str, Any]],
    ) -> None:
        now = _now()
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO autonomy_projects
                   (id, plan_hash, objective, workspace, model, agent, status,
                    authorized_at, max_opencode_calls, opencode_calls,
                    max_runtime_seconds, max_memory_mb,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'draft', NULL, ?, 0, ?, ?, ?, ?)""",
                (
                    project_id,
                    plan_hash,
                    objective,
                    workspace,
                    model,
                    agent,
                    max_opencode_calls,
                    max_runtime_seconds,
                    max_memory_mb,
                    now,
                    now,
                ),
            )
            for task in tasks:
                task_id = task["id"]
                self._conn.execute(
                    """INSERT INTO autonomy_tasks
                       (id, project_id, task_key, title, milestone, prompt,
                        dependencies, priority, state, requires_approval,
                        retry_safe, attempts, max_attempts, timeout_seconds,
                        verification, browser_hosts, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)""",
                    (
                        task_id,
                        project_id,
                        task["task_key"],
                        task["title"],
                        task["milestone"],
                        task["prompt"],
                        json.dumps(task["dependencies"]),
                        task["priority"],
                        TaskState.WAITING_APPROVAL.value,
                        int(task["requires_approval"]),
                        int(task["retry_safe"]),
                        task["max_attempts"],
                        task["timeout_seconds"],
                        json.dumps(task["verification"]),
                        json.dumps(task["browser_hosts"]),
                        now,
                        now,
                    ),
                )
            self._event_locked(
                project_id,
                None,
                "project_created",
                "Project plan imported; execution is not yet authorized.",
                {"task_count": len(tasks)},
            )

    def authorize_project(self, project_id: str) -> Project:
        now = _now()
        with self._lock, self._conn:
            project = self._project_row_locked(project_id)
            if project is None:
                raise KeyError(f"Project not found: {project_id}")
            if project["status"] != "draft":
                raise ValueError(
                    f"Project cannot be authorized from {project['status']}."
                )
            self._conn.execute(
                """UPDATE autonomy_projects
                   SET status='authorized', authorized_at=?, updated_at=? WHERE id=?""",
                (now, now, project_id),
            )
            self._conn.execute(
                """UPDATE autonomy_tasks SET state=?, updated_at=?
                   WHERE project_id=? AND state=? AND requires_approval=0""",
                (
                    TaskState.QUEUED.value,
                    now,
                    project_id,
                    TaskState.WAITING_APPROVAL.value,
                ),
            )
            self._event_locked(
                project_id,
                None,
                "project_authorized",
                "User authorized the imported project plan.",
                {},
            )
        return self.get_project(project_id)  # type: ignore[return-value]

    def approve_task(self, project_id: str, task_id: str) -> Task:
        now = _now()
        with self._lock, self._conn:
            project = self._project_row_locked(project_id)
            task = self._task_row_locked(task_id)
            if task is None or task["project_id"] != project_id:
                raise KeyError(f"Task not found in project: {task_id}")
            if project is None or project["status"] != "authorized":
                raise ValueError("The project must be authorized and active.")
            if task["state"] != TaskState.WAITING_APPROVAL.value:
                raise ValueError(f"Task is not waiting for approval: {task['state']}")
            self._conn.execute(
                "UPDATE autonomy_tasks SET state=?, updated_at=? WHERE id=?",
                (TaskState.QUEUED.value, now, task_id),
            )
            self._event_locked(
                project_id, task_id, "task_approved", "User approved this task.", {}
            )
        return self.get_task(task_id)  # type: ignore[return-value]

    def set_project_status(self, project_id: str, status: str) -> Project:
        allowed = {
            "paused": {"authorized"},
            "authorized": {"paused"},
            "stopped": {"authorized", "paused"},
        }
        now = _now()
        with self._lock, self._conn:
            row = self._project_row_locked(project_id)
            if row is None:
                raise KeyError(f"Project not found: {project_id}")
            if status not in allowed or row["status"] not in allowed[status]:
                raise ValueError(
                    f"Project cannot transition from {row['status']} to {status}."
                )
            self._conn.execute(
                "UPDATE autonomy_projects SET status=?, updated_at=? WHERE id=?",
                (status, now, project_id),
            )
            self._event_locked(
                project_id, None, f"project_{status}", f"Project set to {status}.", {}
            )
        return self.get_project(project_id)  # type: ignore[return-value]

    def claim_next_task(self, project_id: str) -> Task | None:
        """Reserve ready work without claiming its external process is running."""
        now = _now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                project = self._project_row_locked(project_id)
                if project is None:
                    raise KeyError(f"Project not found: {project_id}")
                if project["status"] != "authorized":
                    self._conn.execute("COMMIT")
                    return None
                if project["opencode_calls"] >= project["max_opencode_calls"]:
                    self._event_locked(
                        project_id,
                        None,
                        "execution_limit",
                        "Project execution-call limit reached.",
                        {
                            "calls": project["opencode_calls"],
                            "limit": project["max_opencode_calls"],
                        },
                    )
                    self._conn.execute("COMMIT")
                    return None

                rows = self._conn.execute(
                    """SELECT * FROM autonomy_tasks
                       WHERE project_id=? AND state IN (?, ?) AND claim_id IS NULL
                       ORDER BY priority DESC, rowid""",
                    (
                        project_id,
                        TaskState.QUEUED.value,
                        TaskState.PENDING.value,
                    ),
                ).fetchall()
                for row in rows:
                    dependencies = json.loads(row["dependencies"])
                    if not dependencies:
                        selected = row
                        break
                    placeholders = ",".join("?" for _ in dependencies)
                    states = self._conn.execute(
                        f"""SELECT task_key, state FROM autonomy_tasks
                            WHERE project_id=? AND task_key IN ({placeholders})""",
                        (project_id, *dependencies),
                    ).fetchall()
                    if len(states) == len(dependencies) and all(
                        item["state"] == TaskState.COMPLETED.value for item in states
                    ):
                        selected = row
                        break
                else:
                    self._conn.execute("COMMIT")
                    return None

                claim_id = uuid.uuid4().hex
                update = self._conn.execute(
                    """UPDATE autonomy_tasks SET state=?, claim_id=?, updated_at=?
                       WHERE id=? AND state IN (?, ?) AND claim_id IS NULL""",
                    (
                        TaskState.QUEUED.value,
                        claim_id,
                        now,
                        selected["id"],
                        TaskState.QUEUED.value,
                        TaskState.PENDING.value,
                    ),
                )
                if update.rowcount != 1:
                    self._conn.execute("COMMIT")
                    return None
                self._event_locked(
                    project_id,
                    selected["id"],
                    "task_claimed",
                    "Dependency-ready task reserved; no worker process is "
                    "confirmed yet.",
                    {"claim_id": claim_id},
                )
                claimed = self._task_row_locked(selected["id"])
                self._conn.execute("COMMIT")
                return self._task_from_row(claimed)
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def mark_task_running(
        self,
        task_id: str,
        *,
        claim_id: str,
        worker_pid: int,
        worker_started_at: float,
        process_id: int,
        process_started_at: float | None = None,
    ) -> Task:
        """Persist RUNNING only after the executor verifies its child is alive."""
        now = _now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._task_row_locked(task_id)
                if row is None:
                    raise KeyError(f"Task not found: {task_id}")
                project = self._project_row_locked(row["project_id"])
                if (
                    row["state"] != TaskState.QUEUED.value
                    or row["claim_id"] != claim_id
                ):
                    raise ValueError("Task reservation is no longer valid.")
                if project is None or project["status"] != "authorized":
                    raise ValueError("Project is not authorized to start work.")
                if project["opencode_calls"] >= project["max_opencode_calls"]:
                    raise ValueError("Project execution-call limit was reached.")
                executor_pid = (
                    int(process_id) if int(process_id) != int(worker_pid) else None
                )
                executor_started_at = (
                    float(process_started_at)
                    if process_started_at is not None and executor_pid is not None
                    else None
                )
                updated = self._conn.execute(
                    """UPDATE autonomy_tasks
                       SET state=?, attempts=attempts+1, started_at=?, updated_at=?,
                           claim_id=NULL, worker_pid=?, worker_started_at=?,
                           executor_pid=?, executor_started_at=?
                       WHERE id=? AND state=? AND claim_id=?""",
                    (
                        TaskState.RUNNING.value,
                        now,
                        now,
                        int(worker_pid),
                        float(worker_started_at),
                        executor_pid,
                        executor_started_at,
                        task_id,
                        TaskState.QUEUED.value,
                        claim_id,
                    ),
                )
                if updated.rowcount != 1:
                    raise ValueError("Task reservation was claimed by another worker.")
                self._conn.execute(
                    """UPDATE autonomy_projects SET opencode_calls=opencode_calls+1,
                       updated_at=? WHERE id=?""",
                    (now, row["project_id"]),
                )
                self._event_locked(
                    row["project_id"],
                    task_id,
                    "task_started",
                    "Worker process was verified active by the autonomy worker.",
                    {
                        "attempt": int(row["attempts"]) + 1,
                        "worker_pid": int(worker_pid),
                        "executor_pid": int(process_id),
                        "worker_process_id": int(process_id),
                        "opencode_pid": int(process_id),
                    },
                )
                result = self._task_row_locked(task_id)
                self._conn.execute("COMMIT")
                return self._task_from_row(result)  # type: ignore[return-value]
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def finish_task(
        self,
        task_id: str,
        *,
        state: TaskState,
        result: str = "",
        error: str = "",
        opencode_session: str | None = None,
        files_modified: list[str] | None = None,
        detail: dict[str, Any] | None = None,
    ) -> Task:
        if state not in {
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.BLOCKED,
            TaskState.QUEUED,
            TaskState.PENDING,
            TaskState.WAITING_APPROVAL,
        }:
            raise ValueError(f"Invalid terminal/recovery state: {state}")
        if state == TaskState.PENDING:
            state = TaskState.QUEUED
        now = _now()
        with self._lock, self._conn:
            row = self._task_row_locked(task_id)
            if row is None:
                raise KeyError(f"Task not found: {task_id}")
            if row["state"] not in {
                TaskState.RUNNING.value,
                TaskState.QUEUED.value,
                TaskState.PENDING.value,
            }:
                raise ValueError(f"Task is not claimed for execution: {row['state']}")
            uncertain_start = (
                row["state"] in {TaskState.QUEUED.value, TaskState.PENDING.value}
                and state == TaskState.WAITING_APPROVAL
                and bool((detail or {}).get("process_started"))
            )
            if uncertain_start:
                self._conn.execute(
                    """UPDATE autonomy_tasks
                       SET attempts=attempts+1, started_at=COALESCE(started_at, ?)
                       WHERE id=?""",
                    (now, task_id),
                )
                self._conn.execute(
                    """UPDATE autonomy_projects SET opencode_calls=opencode_calls+1,
                       updated_at=? WHERE id=?""",
                    (now, row["project_id"]),
                )
            finished_at = (
                now
                if state
                in {
                    TaskState.COMPLETED,
                    TaskState.FAILED,
                    TaskState.BLOCKED,
                }
                else None
            )
            self._conn.execute(
                """UPDATE autonomy_tasks SET state=?, result=?, error=?,
                   opencode_session=COALESCE(?, opencode_session), files_modified=?,
                   updated_at=?, finished_at=?, claim_id=NULL, worker_pid=NULL,
                   worker_started_at=NULL, executor_pid=NULL,
                   executor_started_at=NULL WHERE id=?""",
                (
                    state.value,
                    result,
                    error,
                    opencode_session,
                    json.dumps(files_modified or []),
                    now,
                    finished_at,
                    task_id,
                ),
            )
            kind = {
                TaskState.COMPLETED: "task_completed",
                TaskState.FAILED: "task_failed",
                TaskState.BLOCKED: "task_blocked",
                TaskState.PENDING: "task_retry",
                TaskState.QUEUED: "task_retry",
                TaskState.WAITING_APPROVAL: "approval_required",
            }[state]
            self._event_locked(
                row["project_id"],
                task_id,
                kind,
                error or result or state.value,
                detail or {},
            )
            updated = self._task_row_locked(task_id)
            return self._task_from_row(updated)

    def set_project_terminal_status(self, project_id: str, status: str) -> None:
        if status not in {"completed", "blocked"}:
            raise ValueError(f"Unsupported terminal project status: {status}")
        with self._lock, self._conn:
            row = self._project_row_locked(project_id)
            if row is None:
                raise KeyError(f"Project not found: {project_id}")
            if row["status"] in {"paused", "stopped"}:
                return
            now = _now()
            self._conn.execute(
                "UPDATE autonomy_projects SET status=?, updated_at=? WHERE id=?",
                (status, now, project_id),
            )
            self._event_locked(
                project_id, None, f"project_{status}", f"Project {status}.", {}
            )

    def recover_interrupted_tasks(self, project_id: str | None = None) -> int:
        """Move unknown-outcome RUNNING work to approval, never auto-replay it."""
        where = "WHERE state=?"
        params: list[Any] = [TaskState.RUNNING.value]
        if project_id:
            where += " AND project_id=?"
            params.append(project_id)
        now = _now()
        with self._lock, self._conn:
            claim_where = "WHERE state=? AND claim_id IS NOT NULL"
            claim_params: list[Any] = [TaskState.QUEUED.value]
            if project_id:
                claim_where += " AND project_id=?"
                claim_params.append(project_id)
            claims = self._conn.execute(
                f"SELECT id, project_id FROM autonomy_tasks {claim_where}",
                claim_params,
            ).fetchall()
            for row in claims:
                self._conn.execute(
                    """UPDATE autonomy_tasks SET claim_id=NULL, updated_at=?
                       WHERE id=? AND state=?""",
                    (now, row["id"], TaskState.QUEUED.value),
                )
                self._event_locked(
                    row["project_id"],
                    row["id"],
                    "task_claim_released",
                    "Unstarted task reservation was released after worker restart.",
                    {},
                )
            rows = self._conn.execute(
                f"""SELECT id, project_id, executor_pid, executor_started_at
                    FROM autonomy_tasks {where}""",
                params,
            ).fetchall()
            for row in rows:
                executor_action = self._stop_recorded_executor(
                    row["executor_pid"], row["executor_started_at"]
                )
                self._conn.execute(
                    """UPDATE autonomy_tasks SET state=?, error=?, updated_at=?,
                       claim_id=NULL, worker_pid=NULL, worker_started_at=NULL,
                       executor_pid=NULL, executor_started_at=NULL
                       WHERE id=?""",
                    (
                        TaskState.WAITING_APPROVAL.value,
                        "Worker stopped during execution; outcome is unknown "
                        "and must be reviewed before retry.",
                        now,
                        row["id"],
                    ),
                )
                self._event_locked(
                    row["project_id"],
                    row["id"],
                    "interrupted_task",
                    "Execution outcome is unknown; task was not automatically "
                    "repeated.",
                    {
                        "executor_pid": row["executor_pid"],
                        "executor_cleanup": executor_action,
                    },
                )
            return len(rows)

    @staticmethod
    def _stop_recorded_executor(
        process_id: int | None, process_started_at: float | None
    ) -> str:
        """Stop an orphaned child only when its persisted identity still matches."""
        if process_id is None or process_started_at is None:
            return "no_verified_executor_identity"
        import psutil

        try:
            process = psutil.Process(int(process_id))
            if abs(process.create_time() - float(process_started_at)) >= 0.05:
                return "pid_reused"
            descendants = process.children(recursive=True)
            for child in reversed(descendants):
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    continue
            process.terminate()
            _, alive = psutil.wait_procs([*descendants, process], timeout=2)
            for remaining in alive:
                remaining.kill()
            _, alive = psutil.wait_procs(alive, timeout=2)
            if alive:
                raise RuntimeError(
                    "Could not stop the recorded executor process tree; "
                    "recovery is aborted to avoid overlapping work."
                )
            return "terminated"
        except psutil.NoSuchProcess:
            return "already_exited"
        except psutil.AccessDenied as exc:
            raise RuntimeError(
                "Could not inspect or stop the recorded executor process; "
                "recovery is aborted to avoid overlapping work."
            ) from exc

    def block_tasks_with_failed_dependencies(self, project_id: str) -> int:
        """Mark descendants of failed/blocked work without touching unrelated tasks."""
        blocked_count = 0
        now = _now()
        with self._lock, self._conn:
            while True:
                rows = self._conn.execute(
                    """SELECT id, task_key, dependencies FROM autonomy_tasks
                       WHERE project_id=? AND state IN (?, ?)""",
                    (
                        project_id,
                        TaskState.QUEUED.value,
                        TaskState.PENDING.value,
                    ),
                ).fetchall()
                failed_keys = {
                    row["task_key"]
                    for row in self._conn.execute(
                        """SELECT task_key FROM autonomy_tasks
                           WHERE project_id=? AND state IN (?, ?)""",
                        (
                            project_id,
                            TaskState.FAILED.value,
                            TaskState.BLOCKED.value,
                        ),
                    ).fetchall()
                }
                changed = 0
                for row in rows:
                    dependencies = json.loads(row["dependencies"])
                    failed = sorted(set(dependencies) & failed_keys)
                    if not failed:
                        continue
                    message = "Blocked by failed prerequisite(s): " + ", ".join(failed)
                    self._conn.execute(
                        """UPDATE autonomy_tasks SET state=?, error=?, updated_at=?,
                           finished_at=?, claim_id=NULL, worker_pid=NULL,
                           worker_started_at=NULL WHERE id=? AND state IN (?, ?)""",
                        (
                            TaskState.BLOCKED.value,
                            message,
                            now,
                            now,
                            row["id"],
                            TaskState.QUEUED.value,
                            TaskState.PENDING.value,
                        ),
                    )
                    self._event_locked(
                        project_id,
                        row["id"],
                        "task_blocked",
                        message,
                        {"failed_dependencies": failed},
                    )
                    changed += 1
                blocked_count += changed
                if not changed:
                    break
        return blocked_count

    def get_project(self, project_id: str) -> Project | None:
        with self._lock:
            row = self._project_row_locked(project_id)
            return Project.from_row(dict(row)) if row else None

    def read_project_snapshot(
        self, project_id: str, *, event_limit: int = 500
    ) -> dict[str, Any] | None:
        """Read project, tasks, and audit events from one SQLite snapshot."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                project_row = self._project_row_locked(project_id)
                if project_row is None:
                    self._conn.execute("COMMIT")
                    return None
                task_rows = self._conn.execute(
                    """SELECT * FROM autonomy_tasks WHERE project_id=?
                       ORDER BY rowid""",
                    (project_id,),
                ).fetchall()
                event_rows = self._conn.execute(
                    """SELECT * FROM autonomy_events WHERE project_id=?
                       ORDER BY id DESC LIMIT ?""",
                    (project_id, max(1, min(int(event_limit), 1000))),
                ).fetchall()
                project = Project.from_row(dict(project_row))
                tasks = [self._task_from_row(row) for row in task_rows]
                events = [
                    {**dict(row), "detail": json.loads(row["detail"])}
                    for row in reversed(event_rows)
                ]
                self._conn.execute("COMMIT")
                return {"project": project, "tasks": tasks, "events": events}
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def list_projects(self) -> list[Project]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM autonomy_projects ORDER BY created_at DESC"
            ).fetchall()
            return [Project.from_row(dict(row)) for row in rows]

    def get_task(self, task_id: str) -> Task | None:
        with self._lock:
            return self._task_from_row(self._task_row_locked(task_id))

    def get_tasks(self, project_id: str) -> list[Task]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM autonomy_tasks WHERE project_id=?
                   ORDER BY rowid""",
                (project_id,),
            ).fetchall()
            return [self._task_from_row(row) for row in rows]

    def get_events(self, project_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM autonomy_events WHERE project_id=?
                   ORDER BY id DESC LIMIT ?""",
                (project_id, max(1, min(int(limit), 1000))),
            ).fetchall()
            return [
                {
                    **dict(row),
                    "detail": json.loads(row["detail"]),
                }
                for row in reversed(rows)
            ]

    def record_event(
        self,
        project_id: str,
        kind: str,
        message: str,
        *,
        task_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self._lock, self._conn:
            self._event_locked(project_id, task_id, kind, message, detail or {})

    def _project_row_locked(self, project_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM autonomy_projects WHERE id=?", (project_id,)
        ).fetchone()

    def _task_row_locked(self, task_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM autonomy_tasks WHERE id=?", (task_id,)
        ).fetchone()

    def _event_locked(
        self,
        project_id: str,
        task_id: str | None,
        kind: str,
        message: str,
        detail: dict[str, Any],
    ) -> None:
        self._conn.execute(
            """INSERT INTO autonomy_events
               (project_id, task_id, kind, message, detail, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                project_id,
                task_id,
                kind,
                message[:2000],
                json.dumps(detail, default=str)[:8000],
                _now(),
            ),
        )

    @staticmethod
    def _task_from_row(row: sqlite3.Row | None) -> Task | None:
        if row is None:
            return None
        data = dict(row)
        for field in (
            "dependencies",
            "verification",
            "files_modified",
            "browser_hosts",
        ):
            try:
                data[field] = json.loads(data[field])
            except (TypeError, json.JSONDecodeError):
                data[field] = []
        data["requires_approval"] = bool(data["requires_approval"])
        data["retry_safe"] = bool(data["retry_safe"])
        return Task.from_row(data)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


__all__ = ["TaskMemory"]
