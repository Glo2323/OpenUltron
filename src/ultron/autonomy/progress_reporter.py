"""Evidence-based project status and durable local reports."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import psutil

from ultron.autonomy.models import ExecutionState, Project, Task, TaskState
from ultron.autonomy.task_memory import TaskMemory
from ultron.core.paths import get_data_dir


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
                task.state.value == state
                or (state == TaskState.QUEUED.value and task.state == TaskState.PENDING)
                for task in tasks
            )
            for state in (
                TaskState.QUEUED.value,
                TaskState.RUNNING.value,
                TaskState.COMPLETED.value,
                TaskState.FAILED.value,
                TaskState.BLOCKED.value,
                TaskState.WAITING_APPROVAL.value,
            )
        }
        state, reason, active_task, stale_tasks = self._execution_state(project, tasks)
        by_milestone: dict[str, list[Task]] = {}
        for task in tasks:
            by_milestone.setdefault(task.milestone, []).append(task)
        milestones = [
            {
                "name": name,
                "counts": {
                    item: sum(
                        task.state.value == item
                        or (
                            item == TaskState.QUEUED.value
                            and task.state == TaskState.PENDING
                        )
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
            "worker_active": state == ExecutionState.RUNNING,
            "active_task": active_task,
            "stale_running_tasks": stale_tasks,
            "milestones": milestones,
        }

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
        data = self.snapshot(project_id) if project_id else self.current_snapshot()
        if data is None:
            return {
                "state": ExecutionState.IDLE.value,
                "project": None,
                "message": "No autonomy project is stored.",
                "worker_active": False,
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
                "state": (
                    TaskState.QUEUED.value
                    if task.state == TaskState.PENDING
                    else task.state.value
                ),
                "dependencies": list(task.dependencies),
                "browser_hosts": list(task.browser_hosts),
                "attempts": task.attempts,
                "max_attempts": task.max_attempts,
                "result": task.result[-6000:],
                "error": task.error[-2000:],
                "verification": [list(argv) for argv in task.verification],
                "files_modified": list(task.files_modified),
                "started_at": task.started_at,
                "finished_at": task.finished_at,
                "worker_active": (
                    self._worker_is_alive(task)
                    if task.state == TaskState.RUNNING
                    else False
                ),
            }
            for task in tasks
        ]
        message = self.status_message(data)
        payload: dict[str, Any] = {
            "state": data["state"].value,
            "message": message,
            "worker_active": data["worker_active"],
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
                events=data["events"],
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
        if state == ExecutionState.RUNNING and active:
            return (
                f"Project {identity} is RUNNING on "
                f"{active.task_key}: {active.title} ({active.milestone}); "
                f"{completed}/{total} tasks are verified complete."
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

    def _execution_state(
        self, project: Project, tasks: list[Task]
    ) -> tuple[ExecutionState, str, Task | None, list[Task]]:
        running = [task for task in tasks if task.state == TaskState.RUNNING]
        stale = [task for task in running if not self._worker_is_alive(task)]
        if running:
            if stale:
                return (
                    ExecutionState.BLOCKED,
                    "A persisted RUNNING task has no verifiably active worker.",
                    None,
                    stale,
                )
            return ExecutionState.RUNNING, "", running[0], []
        if project.status == "completed" or (
            tasks and all(task.state == TaskState.COMPLETED for task in tasks)
        ):
            return ExecutionState.COMPLETED, "", None, []
        if project.status == "draft":
            return ExecutionState.IDLE, "Plan has not been authorized.", None, []
        if project.status in {"paused", "stopped"}:
            return ExecutionState.IDLE, f"Project is {project.status}.", None, []
        if any(task.state == TaskState.FAILED for task in tasks):
            return ExecutionState.FAILED, "One or more tasks failed.", None, []
        if any(
            task.state in {TaskState.BLOCKED, TaskState.WAITING_APPROVAL}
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
        queued = [
            task.task_key
            for task in tasks
            if task.state in {TaskState.QUEUED, TaskState.PENDING}
        ]
        lines = [
            f"# Autonomy status: {project.id}",
            "",
            f"- **Objective:** {project.objective}",
            f"- **Status:** {project.status}",
            f"- **Execution state:** {data['state'].value}",
            f"- **Execution detail:** {data['reason'] or '—'}",
            f"- **Worker-confirmed active task:** "
            f"{active.task_key + ': ' + active.title if active else 'None'}",
            f"- **Queued tasks:** {', '.join(queued) or 'None'}",
            f"- **Workspace:** `{project.workspace}`",
            f"- **Model:** `{project.model}`",
            f"- **Execution agent:** `{project.agent}`",
            f"- **Execution calls:** "
            f"{project.opencode_calls}/{project.max_opencode_calls}",
            f"- **Worker process memory cap:** {project.max_memory_mb} MB",
            f"- **Authorized:** {project.authorized_at or 'No'}",
            "",
            "## Task summary",
            "",
            "| Task | Milestone | State | Attempts | Dependencies | Browser hosts |",
            "|---|---|---:|---:|---|---|",
        ]
        for task in tasks:
            dependencies = ", ".join(task.dependencies) or "—"
            browser_hosts = ", ".join(task.browser_hosts) or "—"
            title = task.title.replace("|", "\\|")
            milestone = task.milestone.replace("|", "\\|")
            lines.append(
                f"| {title} | "
                f"{milestone} | {task.state.value} | "
                f"{task.attempts}/{task.max_attempts} | {dependencies} | "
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
                f"- `{event['created_at']}` **{event['kind']}** {event['message']}"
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


__all__ = ["ProgressReporter", "live_status_snapshot"]
