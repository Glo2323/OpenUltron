"""SQLite persistence and atomic state transitions for autonomy projects."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ultron.autonomy import processes
from ultron.autonomy.models import (
    Project,
    Task,
    TaskState,
    verification_is_complete,
)
from ultron.core.paths import get_data_dir


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_verification_complete(plan: Any, evidence: Any) -> bool:
    try:
        decoded_plan = json.loads(plan) if isinstance(plan, str) else plan
        decoded_evidence = (
            json.loads(evidence) if isinstance(evidence, str) else evidence
        )
    except (TypeError, json.JSONDecodeError):
        return False
    return verification_is_complete(decoded_plan, decoded_evidence)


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
                    updated_at TEXT NOT NULL,
                    worker_pid INTEGER,
                    worker_started_at REAL,
                    worker_heartbeat_at TEXT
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
                    verification_result TEXT NOT NULL DEFAULT '[]',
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
            self._ensure_column("autonomy_projects", "worker_pid", "INTEGER")
            self._ensure_column("autonomy_projects", "worker_started_at", "REAL")
            self._ensure_column("autonomy_projects", "worker_heartbeat_at", "TEXT")
            self._ensure_column("autonomy_tasks", "claim_id", "TEXT")
            self._ensure_column("autonomy_tasks", "worker_pid", "INTEGER")
            self._ensure_column("autonomy_tasks", "worker_started_at", "REAL")
            self._ensure_column("autonomy_tasks", "executor_pid", "INTEGER")
            self._ensure_column("autonomy_tasks", "executor_started_at", "REAL")
            self._ensure_column(
                "autonomy_tasks",
                "verification_result",
                "TEXT NOT NULL DEFAULT '[]'",
            )
            self._ensure_column(
                "autonomy_tasks", "browser_hosts", "TEXT NOT NULL DEFAULT '[]'"
            )
            self._conn.execute(
                "UPDATE autonomy_tasks SET state=? WHERE state=?",
                (TaskState.QUEUED.value, TaskState.PENDING.value),
            )
            self._migrate_unverified_completions()
            self._conn.commit()

    def _ensure_column(self, table: str, column: str, declaration: str) -> None:
        """Add a field to an autonomy database created by an earlier version."""
        columns = {
            row["name"]
            for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")

    def _migrate_unverified_completions(self) -> None:
        """Recover verifier evidence from audit rows or mark legacy claims UNKNOWN."""
        rows = self._conn.execute(
            """SELECT id, project_id, task_key, verification, verification_result
               FROM autonomy_tasks WHERE state=?""",
            (TaskState.COMPLETED.value,),
        ).fetchall()
        for row in rows:
            try:
                plan = json.loads(row["verification"])
                evidence = json.loads(row["verification_result"])
            except (TypeError, json.JSONDecodeError):
                plan, evidence = [], []
            if verification_is_complete(plan, evidence):
                continue

            events = self._conn.execute(
                """SELECT detail FROM autonomy_events
                   WHERE task_id=? AND kind='task_completed'
                   ORDER BY id DESC""",
                (row["id"],),
            ).fetchall()
            recovered = []
            for event in events:
                try:
                    detail = json.loads(event["detail"])
                except (TypeError, json.JSONDecodeError):
                    continue
                if not isinstance(detail, dict):
                    continue
                candidate = detail.get("verification")
                if verification_is_complete(plan, candidate):
                    recovered = candidate
                    break
            if recovered:
                self._conn.execute(
                    "UPDATE autonomy_tasks SET verification_result=? WHERE id=?",
                    (json.dumps(recovered), row["id"]),
                )
                continue

            message = (
                "Prior completion has no persisted successful verifier evidence; "
                "the outcome is unknown and must be reviewed."
            )
            self._conn.execute(
                "UPDATE autonomy_tasks SET state=?, error=? WHERE id=?",
                (TaskState.UNKNOWN.value, message, row["id"]),
            )
            self._event_locked(
                row["project_id"],
                row["id"],
                "completion_unverified",
                f"{row['task_key']} was marked UNKNOWN because verifier evidence "
                "could not be confirmed.",
                {},
            )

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

    def acquire_project_worker(
        self,
        project_id: str,
        *,
        worker_pid: int,
        worker_started_at: float,
        through_launcher: bool = False,
    ) -> Project:
        """Record the live worker owning a project across task boundaries.

        *through_launcher*: the caller starts a worker or is one, so a recorded
        parent or child of it is the same worker, not a second one.
        """
        now = _now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._project_row_locked(project_id)
                if row is None:
                    raise KeyError(f"Project not found: {project_id}")
                existing_pid = row["worker_pid"]
                existing_started = row["worker_started_at"]
                if (
                    existing_pid is not None
                    and existing_started is not None
                    and int(existing_pid) == int(worker_pid)
                    and abs(float(existing_started) - float(worker_started_at)) < 0.05
                ):
                    # The controller registers a detached child's identity right
                    # after spawn; the child confirms the same lease on startup.
                    self._conn.execute(
                        """UPDATE autonomy_projects
                           SET worker_heartbeat_at=?, updated_at=? WHERE id=?""",
                        (now, now, project_id),
                    )
                    self._conn.execute("COMMIT")
                    return self.get_project(project_id)  # type: ignore[return-value]
                if existing_pid is not None and existing_started is not None:
                    try:
                        alive = self._process_identity_matches(
                            existing_pid, existing_started
                        )
                    except RuntimeError as exc:
                        raise RuntimeError(
                            "Could not verify the recorded project worker; refusing "
                            "to start another."
                        ) from exc
                    if (
                        alive
                        and through_launcher
                        and processes.launched(worker_pid, existing_pid)
                    ):  # the worker itself was faster than whoever started it
                        self._conn.execute("COMMIT")
                        return self.get_project(project_id)  # type: ignore[return-value]
                    if alive and not (
                        through_launcher
                        and processes.launched(existing_pid, worker_pid)
                    ):
                        raise RuntimeError(
                            f"Another worker is already active for project "
                            f"{project_id} (PID {existing_pid})."
                        )
                self._conn.execute(
                    """UPDATE autonomy_projects
                       SET worker_pid=?, worker_started_at=?,
                           worker_heartbeat_at=?, updated_at=?
                       WHERE id=?""",
                    (
                        int(worker_pid),
                        float(worker_started_at),
                        now,
                        now,
                        project_id,
                    ),
                )
                self._event_locked(
                    project_id,
                    None,
                    "worker_started",
                    "Project worker started and recorded its live process identity.",
                    {
                        "worker_pid": int(worker_pid),
                        "worker_started_at": float(worker_started_at),
                    },
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return self.get_project(project_id)  # type: ignore[return-value]

    def heartbeat_project_worker(
        self,
        project_id: str,
        *,
        worker_pid: int,
        worker_started_at: float,
    ) -> None:
        """Refresh the worker lease only when it still belongs to this process."""
        now = _now()
        with self._lock, self._conn:
            updated = self._conn.execute(
                """UPDATE autonomy_projects SET worker_heartbeat_at=?
                   WHERE id=? AND worker_pid=?
                     AND ABS(worker_started_at - ?) < 0.05""",
                (
                    now,
                    project_id,
                    int(worker_pid),
                    float(worker_started_at),
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("Project worker lease is no longer held.")

    def release_project_worker(
        self,
        project_id: str,
        *,
        worker_pid: int,
        worker_started_at: float,
        detail: dict[str, Any] | None = None,
    ) -> bool:
        """Clear a worker lease owned by this exact process identity."""
        now = _now()
        with self._lock, self._conn:
            row = self._project_row_locked(project_id)
            if row is None:
                return False
            if (
                row["worker_pid"] != int(worker_pid)
                or row["worker_started_at"] is None
                or abs(float(row["worker_started_at"]) - float(worker_started_at))
                >= 0.05
            ):
                return False
            self._conn.execute(
                """UPDATE autonomy_projects
                   SET worker_pid=NULL, worker_started_at=NULL,
                       worker_heartbeat_at=NULL, updated_at=?
                   WHERE id=?""",
                (now, project_id),
            )
            self._event_locked(
                project_id,
                None,
                "worker_stopped",
                "Project worker exited and released its lease.",
                detail or {},
            )
            return True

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
                        f"""SELECT task_key, state, verification,
                                   verification_result
                            FROM autonomy_tasks
                            WHERE project_id=? AND task_key IN ({placeholders})""",
                        (project_id, *dependencies),
                    ).fetchall()
                    if len(states) == len(dependencies) and all(
                        item["state"] == TaskState.COMPLETED.value
                        and _json_verification_complete(
                            item["verification"], item["verification_result"]
                        )
                        for item in states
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
                           executor_pid=?, executor_started_at=?,
                           verification_result='[]'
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
            verification_result = (detail or {}).get("verification", [])
            if state == TaskState.COMPLETED:
                try:
                    verification_plan = json.loads(row["verification"])
                except (TypeError, json.JSONDecodeError):
                    verification_plan = []
                if not verification_is_complete(verification_plan, verification_result):
                    raise ValueError(
                        "A task cannot be completed without successful evidence "
                        "for every authorized verification command."
                    )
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
                   verification_result=?,
                   updated_at=?, finished_at=?, claim_id=NULL, worker_pid=NULL,
                   worker_started_at=NULL, executor_pid=NULL,
                   executor_started_at=NULL WHERE id=?""",
                (
                    state.value,
                    result,
                    error,
                    opencode_session,
                    json.dumps(files_modified or []),
                    json.dumps(verification_result),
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

    def save_output(self, task_id: str, result: str, session: str | None) -> None:
        """Keep a running task's answer while its checks still run."""
        with self._lock, self._conn:
            self._conn.execute(
                """UPDATE autonomy_tasks SET result=?,
                   opencode_session=COALESCE(?, opencode_session), updated_at=?
                   WHERE id=? AND state=?""",
                (result, session, _now(), task_id, TaskState.RUNNING.value),
            )

    def set_project_terminal_status(self, project_id: str, status: str) -> None:
        if status not in {"completed", "blocked"}:
            raise ValueError(f"Unsupported terminal project status: {status}")
        with self._lock, self._conn:
            row = self._project_row_locked(project_id)
            if row is None:
                raise KeyError(f"Project not found: {project_id}")
            if status == "completed":
                tasks = self._conn.execute(
                    """SELECT state, verification, verification_result
                       FROM autonomy_tasks WHERE project_id=?""",
                    (project_id,),
                ).fetchall()
                if any(
                    task["state"] != TaskState.COMPLETED.value
                    or not _json_verification_complete(
                        task["verification"], task["verification_result"]
                    )
                    for task in tasks
                ):
                    raise ValueError(
                        "A project cannot be marked completed until every task "
                        "has successful persisted verification evidence."
                    )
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
                f"""SELECT id, project_id, worker_pid, worker_started_at,
                           executor_pid, executor_started_at
                    FROM autonomy_tasks {where}""",
                params,
            ).fetchall()
            recovered_count = 0
            for row in rows:
                if self._process_identity_matches(
                    row["worker_pid"], row["worker_started_at"]
                ):
                    # A live worker owns this attempt. Never terminate its executor
                    # or change its task state as part of another recovery pass.
                    continue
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
                        "worker_pid": row["worker_pid"],
                        "executor_pid": row["executor_pid"],
                        "executor_cleanup": executor_action,
                    },
                )
                recovered_count += 1
            return recovered_count

    @staticmethod
    def _process_identity_matches(
        process_id: int | None, process_started_at: float | None
    ) -> bool:
        """Return true only when the PID still refers to the recorded process."""
        if process_id is None or process_started_at is None:
            return False
        import psutil

        try:
            return processes.matches(process_id, process_started_at)
        except (psutil.Error, OSError):
            # An uninspectable worker must not be treated as a confirmed exit.
            raise RuntimeError(
                "Could not verify the recorded worker process; recovery is "
                "aborted to avoid overlapping work."
            )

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
            "verification_result",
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
