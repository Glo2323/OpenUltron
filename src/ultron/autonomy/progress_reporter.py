"""Evidence-based project status and durable local reports."""

from __future__ import annotations

import threading
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any

import psutil

from ultron.autonomy.models import ExecutionState, Project, Task, TaskState
from ultron.autonomy.task_memory import TaskMemory
from ultron.core.paths import get_data_dir
from ultron.prompt.time_context import resolve_timezone


def _time_context() -> tuple[str | None, tzinfo | None]:
    """Resolve the request zone first, then the configured/system zone."""
    configured = ""
    try:
        from ultron.core.config import load_config

        configured = str(
            getattr(getattr(load_config(), "system_prompt", None), "timezone", "") or ""
        )
    except Exception:
        pass
    name, zone = resolve_timezone(configured)
    # Keep the OS's date-specific DST rules when its local zone has no IANA key.
    return name, zone if name is not None else None


def _display_time(value: str | None, zone: tzinfo | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    local = parsed.astimezone(zone) if zone is not None else parsed.astimezone()
    return local.isoformat(timespec="seconds")


def _epoch_utc(value: float | None) -> str | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(float(value), timezone.utc).isoformat(
            timespec="seconds"
        )
    except (OverflowError, OSError, ValueError):
        return None


class ProgressReporter:
    """Build reports only from persisted task, verification, and audit records."""

    def __init__(
        self, memory: TaskMemory, report_dir: str | Path | None = None
    ) -> None:
        self.memory = memory
        self.report_dir = (
            Path(report_dir)
            if report_dir is not None
            else get_data_dir() / "autonomy-reports"
        )

    def snapshot(self, project_id: str) -> dict[str, Any]:
        persisted = self.memory.read_project_snapshot(project_id, event_limit=500)
        if persisted is None:
            raise KeyError(f"Project not found: {project_id}")
        project: Project = persisted["project"]
        tasks: list[Task] = persisted["tasks"]
        events = persisted["events"]
        counts = {
            state: sum(
                self._effective_task_state(task).value == state for task in tasks
            )
            for state in (
                TaskState.QUEUED.value,
                TaskState.RUNNING.value,
                TaskState.COMPLETED.value,
                TaskState.FAILED.value,
                TaskState.BLOCKED.value,
                TaskState.WAITING_APPROVAL.value,
                TaskState.UNKNOWN.value,
            )
        }
        project_worker_alive = self._project_worker_is_alive(project)
        state, reason, active_task, stale_tasks = self._execution_state(
            project, tasks, project_worker_alive=project_worker_alive
        )
        by_milestone: dict[str, list[Task]] = {}
        for task in tasks:
            by_milestone.setdefault(task.milestone, []).append(task)
        milestones = [
            {
                "name": name,
                "counts": {
                    item: sum(
                        self._effective_task_state(task).value == item
                        for task in milestone_tasks
                    )
                    for item in counts
                },
                "task_keys": [task.task_key for task in milestone_tasks],
            }
            for name, milestone_tasks in by_milestone.items()
        ]
        return {
            "project": project,
            "tasks": tasks,
            "events": events,
            "counts": counts,
            "state": state,
            "reason": reason,
            "worker_active": project_worker_alive
            or any(
                task.state == TaskState.RUNNING and self._worker_is_alive(task)
                for task in tasks
            ),
            "project_worker_alive": project_worker_alive,
            "active_task": active_task,
            "stale_running_tasks": stale_tasks,
            "milestones": milestones,
        }

    @staticmethod
    def _effective_task_state(task: Task) -> TaskState:
        if task.state == TaskState.PENDING:
            return TaskState.QUEUED
        if task.state == TaskState.COMPLETED and not task.verified:
            return TaskState.UNKNOWN
        return task.state

    def current_snapshot(self) -> dict[str, Any] | None:
        """Return the most recently updated active project, or latest project."""
        projects = self.memory.list_projects()
        if not projects:
            return None
        candidates = []
        for status in ("authorized", "paused", "draft"):
            candidates = [project for project in projects if project.status == status]
            if candidates:
                break
        if not candidates:
            candidates = projects
        project = max(candidates, key=lambda item: item.updated_at)
        return self.snapshot(project.id)

    def status_payload(
        self, project_id: str | None = None, *, detailed: bool = True
    ) -> dict[str, Any]:
        timezone_name, zone = _time_context()
        timezone_label = timezone_name or "local"
        data = self.snapshot(project_id) if project_id else self.current_snapshot()
        if data is None:
            return {
                "state": ExecutionState.IDLE.value,
                "project": None,
                "message": "No autonomy project is stored.",
                "worker_active": False,
                "worker_alive": False,
                "worker_pid": None,
                "worker_started_at_utc": None,
                "worker_started_at_local": None,
                "worker_heartbeat_at_utc": None,
                "worker_heartbeat_at_local": None,
                "active_worker_pid": None,
                "active_worker_alive": False,
                "timezone": timezone_label,
                "last_event_at_utc": None,
                "last_event_at_local": None,
                "counts": {},
                "milestones": [],
                "tasks": [],
                "events": [],
            }

        project: Project = data["project"]
        tasks: list[Task] = data["tasks"]
        active: Task | None = data["active_task"]
        queued = [
            task
            for task in tasks
            if task.state in {TaskState.QUEUED, TaskState.PENDING}
        ]
        task_rows = [
            {
                "id": task.id,
                "key": task.task_key,
                "title": task.title,
                "milestone": task.milestone,
                "state": (self._effective_task_state(task).value),
                "dependencies": list(task.dependencies),
                "browser_hosts": list(task.browser_hosts),
                "attempts": task.attempts,
                "max_attempts": task.max_attempts,
                "result": task.result[-6000:],
                "error": task.error[-2000:],
                "verification": [list(argv) for argv in task.verification],
                "verification_result": list(task.verification_result),
                "verified": task.verified,
                "files_modified": list(task.files_modified),
                "started_at": task.started_at,
                "started_at_utc": task.started_at,
                "started_at_local": _display_time(task.started_at, zone),
                "finished_at": task.finished_at,
                "finished_at_utc": task.finished_at,
                "finished_at_local": _display_time(task.finished_at, zone),
                "worker_active": (
                    self._worker_is_alive(task)
                    if task.state == TaskState.RUNNING
                    else False
                ),
                "worker_pid": task.worker_pid,
            }
            for task in tasks
        ]
        message = self.status_message(data)
        updated_at_local = _display_time(project.updated_at, zone)
        worker_started_utc = _epoch_utc(project.worker_started_at)
        worker_started_local = _display_time(worker_started_utc, zone)
        worker_heartbeat_utc = project.worker_heartbeat_at
        worker_heartbeat_local = _display_time(worker_heartbeat_utc, zone)
        active_worker_alive = bool(
            active is not None
            and active.state == TaskState.RUNNING
            and self._worker_is_alive(active)
        )
        latest_event = data["events"][-1] if data["events"] else None
        latest_event_local = (
            _display_time(latest_event["created_at"], zone) if latest_event else None
        )
        if latest_event and latest_event_local:
            message += (
                f" Last recorded event: {latest_event_local} ({timezone_label}); "
                f"UTC {latest_event['created_at']}."
            )
        payload: dict[str, Any] = {
            "state": data["state"].value,
            "message": message,
            "worker_active": data["worker_active"],
            "worker_alive": data["project_worker_alive"],
            "worker_pid": project.worker_pid,
            "worker_started_at_utc": worker_started_utc,
            "worker_started_at_local": worker_started_local,
            "worker_heartbeat_at_utc": worker_heartbeat_utc,
            "worker_heartbeat_at_local": worker_heartbeat_local,
            "active_worker_pid": (
                active.worker_pid
                if active is not None and active.state == TaskState.RUNNING
                else None
            ),
            "active_worker_alive": active_worker_alive,
            "timezone": timezone_label,
            "updated_at_utc": project.updated_at,
            "updated_at_local": updated_at_local,
            "last_event_at_utc": (latest_event["created_at"] if latest_event else None),
            "last_event_at_local": latest_event_local,
            "project": {
                "id": project.id,
                "objective": project.objective,
                "status": project.status,
                "workspace": project.workspace,
                "model": project.model,
                "agent": project.agent,
                "execution_calls": project.opencode_calls,
                "max_execution_calls": project.max_opencode_calls,
                "opencode_calls": project.opencode_calls,
                "max_opencode_calls": project.max_opencode_calls,
                "authorized_at": project.authorized_at,
                "authorized_at_utc": project.authorized_at,
                "authorized_at_local": _display_time(project.authorized_at, zone),
                "created_at_utc": project.created_at,
                "created_at_local": _display_time(project.created_at, zone),
                "updated_at_utc": project.updated_at,
                "updated_at_local": updated_at_local,
                "worker_pid": project.worker_pid,
                "worker_alive": data["project_worker_alive"],
                "worker_started_at_utc": worker_started_utc,
                "worker_started_at_local": worker_started_local,
                "worker_heartbeat_at_utc": worker_heartbeat_utc,
                "worker_heartbeat_at_local": worker_heartbeat_local,
                "active_worker_pid": (
                    active.worker_pid
                    if active is not None and active.state == TaskState.RUNNING
                    else None
                ),
                "active_worker_alive": active_worker_alive,
            },
            "active_task": (
                {
                    "id": active.id,
                    "key": active.task_key,
                    "title": active.title,
                    "milestone": active.milestone,
                }
                if active
                else None
            ),
            "queued_count": len(queued),
            "completed_count": data["counts"][TaskState.COMPLETED.value],
            "task_count": len(tasks),
            "counts": data["counts"],
            "milestones": data["milestones"],
        }
        if detailed:
            payload.update(
                tasks=task_rows,
                stale_running_tasks=[
                    task.task_key for task in data["stale_running_tasks"]
                ],
                events=[
                    {
                        **event,
                        "created_at_utc": event["created_at"],
                        "created_at_local": _display_time(event["created_at"], zone),
                    }
                    for event in data["events"]
                ],
            )
        return payload

    @staticmethod
    def status_message(data: dict[str, Any]) -> str:
        project: Project = data["project"]
        tasks: list[Task] = data["tasks"]
        state: ExecutionState = data["state"]
        completed = data["counts"][TaskState.COMPLETED.value]
        total = len(tasks)
        active: Task | None = data["active_task"]
        objective = " ".join(project.objective.split())
        if len(objective) > 120:
            objective = objective[:117].rstrip() + "..."
        identity = f"{project.id} ({objective})"
        worker_alive = bool(data.get("project_worker_alive"))
        worker_note = (
            f" Live project worker PID {project.worker_pid} is confirmed active."
            if worker_alive and project.worker_pid is not None
            else ""
        )
        if state == ExecutionState.RUNNING and active:
            return (
                f"Project {identity} is RUNNING on "
                f"{active.task_key}: {active.title} ({active.milestone}); "
                f"{completed}/{total} tasks are verified complete.{worker_note}"
            )
        if state == ExecutionState.RUNNING:
            return (
                f"Project {identity} is RUNNING: a live worker process is "
                f"confirmed; no task is currently executing.{worker_note}"
            )
        if state == ExecutionState.QUEUED:
            return (
                f"Project {identity} has "
                f"{data['counts'][TaskState.QUEUED.value]} queued task(s); "
                "an active worker has not been confirmed."
            )
        if state == ExecutionState.COMPLETED:
            return (
                f"Project {identity} is COMPLETED: "
                f"all {total} task(s) have persisted verification results."
            )
        if state == ExecutionState.UNKNOWN:
            unknown = next(
                (
                    task
                    for task in tasks
                    if ProgressReporter._effective_task_state(task) == TaskState.UNKNOWN
                ),
                None,
            )
            if unknown:
                return (
                    f"Project {identity} is UNKNOWN at {unknown.task_key}: "
                    f"{unknown.error or 'successful verifier evidence is missing'}"
                )
            return f"Project {identity} is UNKNOWN: {data['reason']}"
        if state == ExecutionState.FAILED:
            failed = next(
                (task for task in tasks if task.state == TaskState.FAILED), None
            )
            detail = f" at {failed.task_key}: {failed.error[:240]}" if failed else ""
            return f"Project {identity} is FAILED{detail}."
        if state == ExecutionState.BLOCKED:
            stale = data["stale_running_tasks"]
            if stale:
                task = stale[0]
                return (
                    f"Project {identity} is BLOCKED: "
                    f"{task.task_key} is persisted as RUNNING, but its "
                    "worker process is not verifiably alive; recovery review "
                    "is required."
                )
            waiting = next(
                (task for task in tasks if task.state == TaskState.WAITING_APPROVAL),
                None,
            )
            if waiting:
                return (
                    f"Project {identity} is BLOCKED waiting "
                    f"for approval of {waiting.task_key}: {waiting.title}."
                )
            blocked = next(
                (task for task in tasks if task.state == TaskState.BLOCKED), None
            )
            if blocked:
                return (
                    f"Project {identity} is BLOCKED at "
                    f"{blocked.task_key}: {blocked.error[:240]}"
                )
            return f"Project {identity} is BLOCKED: {data['reason']}"
        detail = {
            "draft": "the plan is not authorized",
            "paused": "the project is paused",
            "stopped": "the project is stopped",
        }.get(project.status, "no task is active")
        return f"Project {identity} is IDLE: {detail}."

    @staticmethod
    def _worker_is_alive(task: Task) -> bool:
        """Reject stale RUNNING records and PID reuse before reporting activity."""
        if task.worker_pid is None or task.worker_started_at is None:
            return False
        try:
            process = psutil.Process(task.worker_pid)
            return (
                process.is_running()
                and abs(process.create_time() - task.worker_started_at) < 1.0
            )
        except (psutil.Error, OSError):
            return False

    @staticmethod
    def _project_worker_is_alive(project: Project) -> bool:
        """Only a recorded live process identity counts as an active project worker."""
        if project.worker_pid is None or project.worker_started_at is None:
            return False
        try:
            process = psutil.Process(project.worker_pid)
            return (
                process.is_running()
                and abs(process.create_time() - project.worker_started_at) < 1.0
            )
        except (psutil.Error, OSError):
            return False

    def _execution_state(
        self,
        project: Project,
        tasks: list[Task],
        *,
        project_worker_alive: bool = False,
    ) -> tuple[ExecutionState, str, Task | None, list[Task]]:
        running = [task for task in tasks if task.state == TaskState.RUNNING]
        stale = [task for task in running if not self._worker_is_alive(task)]
        if stale:
            return (
                ExecutionState.BLOCKED,
                "A persisted RUNNING task has no verifiably active worker.",
                None,
                stale,
            )

        unknown = [
            task
            for task in tasks
            if self._effective_task_state(task) == TaskState.UNKNOWN
        ]
        if unknown:
            return (
                ExecutionState.UNKNOWN,
                "A task is marked complete without verifiable persisted evidence.",
                None,
                [],
            )

        all_verified = bool(tasks) and all(
            task.state == TaskState.COMPLETED and task.verified for task in tasks
        )
        if project.status == "completed" and not all_verified:
            return (
                ExecutionState.UNKNOWN,
                "Project is marked completed, but not every task has verified "
                "completion evidence.",
                None,
                [],
            )
        if running:
            return ExecutionState.RUNNING, "", running[0], []
        if (tasks and all_verified) or (not tasks and project.status == "completed"):
            return ExecutionState.COMPLETED, "", None, []
        if project_worker_alive and project.status == "authorized":
            return ExecutionState.RUNNING, "", None, []
        if project.status == "draft":
            return ExecutionState.IDLE, "Plan has not been authorized.", None, []
        if project.status in {"paused", "stopped"}:
            return ExecutionState.IDLE, f"Project is {project.status}.", None, []
        if any(task.state == TaskState.FAILED for task in tasks):
            return ExecutionState.FAILED, "One or more tasks failed.", None, []
        if any(
            task.state
            in {
                TaskState.BLOCKED,
                TaskState.WAITING_APPROVAL,
            }
            for task in tasks
        ):
            return ExecutionState.BLOCKED, "A task needs review or approval.", None, []
        if project.opencode_calls >= project.max_opencode_calls and any(
            task.state in {TaskState.QUEUED, TaskState.PENDING} for task in tasks
        ):
            return (
                ExecutionState.BLOCKED,
                "Project execution-call limit was reached.",
                None,
                [],
            )
        ready = [
            task
            for task in tasks
            if task.state in {TaskState.QUEUED, TaskState.PENDING}
            and all(
                any(
                    dependency.task_key == key
                    and dependency.state == TaskState.COMPLETED
                    and dependency.verified
                    for dependency in tasks
                )
                for key in task.dependencies
            )
        ]
        if ready:
            return ExecutionState.QUEUED, "", None, []
        if any(task.state in {TaskState.QUEUED, TaskState.PENDING} for task in tasks):
            return (
                ExecutionState.BLOCKED,
                "Queued tasks have no dependency-ready path.",
                None,
                [],
            )
        return ExecutionState.IDLE, "No task is active.", None, []

    def render_markdown(self, project_id: str) -> str:
        data = self.snapshot(project_id)
        project: Project = data["project"]
        tasks: list[Task] = data["tasks"]
        active: Task | None = data["active_task"]
        timezone_name, zone = _time_context()
        timezone_label = timezone_name or "local"
        queued = [
            task.task_key
            for task in tasks
            if task.state in {TaskState.QUEUED, TaskState.PENDING}
        ]
        created_local = _display_time(project.created_at, zone)
        updated_local = _display_time(project.updated_at, zone)
        authorized_local = _display_time(project.authorized_at, zone)
        authorized_display = (
            f"{authorized_local} ({timezone_label}); UTC {project.authorized_at}"
            if authorized_local
            else "No"
        )
        lines = [
            f"# Autonomy status: {project.id}",
            "",
            f"- **Objective:** {project.objective}",
            f"- **Status:** {project.status}",
            f"- **Execution state:** {data['state'].value}",
            f"- **Execution detail:** {data['reason'] or '—'}",
            f"- **Worker-confirmed active task:** "
            f"{active.task_key + ': ' + active.title if active else 'None'}",
            f"- **Project worker:** "
            f"{project.worker_pid if project.worker_pid is not None else 'None'} "
            f"({'alive' if data.get('project_worker_alive') else 'unconfirmed'})",
            f"- **Queued tasks:** {', '.join(queued) or 'None'}",
            f"- **Workspace:** `{project.workspace}`",
            f"- **Model:** `{project.model}`",
            f"- **Execution agent:** `{project.agent}`",
            f"- **Execution calls:** "
            f"{project.opencode_calls}/{project.max_opencode_calls}",
            f"- **Worker process memory cap:** {project.max_memory_mb} MB",
            f"- **Created:** {created_local or 'Unknown'} ({timezone_label}); "
            f"UTC {project.created_at}",
            f"- **Project record updated:** {updated_local or 'Unknown'} "
            f"({timezone_label}); UTC {project.updated_at}",
            f"- **Authorized:** {authorized_display}",
            "",
            "## Task summary",
            "",
            "| Task | Milestone | State | Attempts | Started (local) | "
            "Finished (local) | Dependencies | Browser hosts |",
            "|---|---|---:|---:|---|---|---|---|",
        ]
        for task in tasks:
            dependencies = ", ".join(task.dependencies) or "—"
            browser_hosts = ", ".join(task.browser_hosts) or "—"
            title = task.title.replace("|", "\\|")
            milestone = task.milestone.replace("|", "\\|")
            started_local = _display_time(task.started_at, zone) or "—"
            finished_local = _display_time(task.finished_at, zone) or "—"
            lines.append(
                f"| {title} | "
                f"{milestone} | {self._effective_task_state(task).value} | "
                f"{task.attempts}/{task.max_attempts} | `{started_local}` | "
                f"`{finished_local}` | {dependencies} | "
                f"{browser_hosts} |"
            )
        for task in tasks:
            if task.result or task.error:
                lines.extend(["", f"### {task.task_key}: {task.title}", ""])
                if task.result:
                    lines.extend(
                        [
                            "**Execution output (captured):**",
                            "",
                            "```text",
                            task.result,
                            "```",
                            "",
                        ]
                    )
                if task.error:
                    lines.extend(
                        ["**Latest issue:**", "", "```text", task.error, "```", ""]
                    )
                if task.opencode_session:
                    lines.append(f"OpenCode session: `{task.opencode_session}`")
                if task.files_modified:
                    lines.append(
                        "Files observed in workspace git status: "
                        + ", ".join(f"`{path}`" for path in task.files_modified)
                    )
        lines.extend(["", "## Audit history", ""])
        for event in data["events"]:
            detail = event["detail"]
            lines.append(
                f"- `{_display_time(event['created_at'], zone) or 'Unknown'}` "
                f"({timezone_label}; UTC `{event['created_at']}`) "
                f"**{event['kind']}** {event['message']}"
            )
            if detail:
                lines.append(f"  - Evidence: `{detail}`")
        lines.append("")
        return "\n".join(lines)

    def write(self, project_id: str) -> Path:
        self.report_dir.mkdir(parents=True, exist_ok=True)
        target = self.report_dir / f"{project_id}.md"
        target.write_text(self.render_markdown(project_id), encoding="utf-8")
        return target


_STATUS_LOCK = threading.RLock()
_STATUS_MEMORY: TaskMemory | None = None


def live_status_snapshot(
    project_id: str | None = None, *, detailed: bool = True
) -> dict[str, Any]:
    """Shared persisted status source for the HUD, HTTP API, and conversation."""
    global _STATUS_MEMORY
    with _STATUS_LOCK:
        if _STATUS_MEMORY is None:
            _STATUS_MEMORY = TaskMemory()
        reporter = ProgressReporter(_STATUS_MEMORY)
    return reporter.status_payload(project_id, detailed=detailed)


def unknown_status_payload() -> dict[str, Any]:
    """A safe, shared response for callers that cannot read persisted status."""
    timezone_name, _zone = _time_context()
    return {
        "state": ExecutionState.UNKNOWN.value,
        "project": None,
        "message": (
            "Persisted autonomy status is unavailable; execution state is UNKNOWN."
        ),
        "worker_active": False,
        "worker_alive": False,
        "worker_pid": None,
        "worker_started_at_utc": None,
        "worker_started_at_local": None,
        "worker_heartbeat_at_utc": None,
        "worker_heartbeat_at_local": None,
        "active_worker_pid": None,
        "active_worker_alive": False,
        "timezone": timezone_name or "local",
        "last_event_at_utc": None,
        "last_event_at_local": None,
        "counts": {},
        "milestones": [],
        "tasks": [],
        "events": [],
    }


__all__ = [
    "ProgressReporter",
    "live_status_snapshot",
    "unknown_status_payload",
]
