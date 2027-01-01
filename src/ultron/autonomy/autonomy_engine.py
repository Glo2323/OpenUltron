"""Sequential execution loop that verifies work and continues approved plans."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any

import psutil

from ultron.autonomy.claude_executor import AGENTS as CLAUDE_AGENTS
from ultron.autonomy.claude_executor import ClaudeCodeExecutor
from ultron.autonomy.models import (
    Project,
    Task,
    TaskState,
    verification_is_complete,
)
from ultron.autonomy.native_executor import NativeAgentExecutor
from ultron.autonomy.opencode_executor import AGENTS as OPENCODE_AGENTS
from ultron.autonomy.opencode_executor import OpenCodeProjectExecutor
from ultron.autonomy.progress_reporter import ProgressReporter
from ultron.autonomy.recovery_manager import RecoveryManager
from ultron.autonomy.task_executor import (
    ExecutionResult,
    OpenCodeExecutor,
    VerificationResult,
)
from ultron.autonomy.task_manager import TaskManager
from ultron.projects import policy

logger = logging.getLogger(__name__)


def _backend_label(agent: str) -> str:
    if agent == "native_react":
        return "Ultron native agent"
    return "Claude" if agent in CLAUDE_AGENTS else "OpenCode"


@dataclass(frozen=True, slots=True)
class EngineResult:
    project_id: str
    status: str
    tasks_started: int
    tasks_completed: int
    message: str
    report_path: str | None = None


class AutonomyEngine:
    """Run dependency-ready tasks serially until a safe stopping condition.

    The engine never invents or expands project scope. It selects only tasks
    imported in a plan that a user explicitly authorized. Task verification
    must succeed before a task is marked complete.
    """

    def __init__(
        self,
        manager: TaskManager,
        executor: OpenCodeExecutor | Any | None = None,
        recovery: RecoveryManager | None = None,
        reporter: ProgressReporter | None = None,
        *,
        poll_interval_seconds: float = 1.0,
        monotonic=time.monotonic,
        sleeper=time.sleep,
    ) -> None:
        self.manager = manager
        self.memory = manager.memory
        self.executor = executor
        self.recovery = recovery or RecoveryManager(self.memory, sleeper=sleeper)
        self.reporter = reporter or ProgressReporter(self.memory)
        self.poll_interval_seconds = max(0.1, poll_interval_seconds)
        self._monotonic = monotonic
        self._sleep = sleeper
        self._run_lock = threading.Lock()

    def run(
        self,
        project_id: str,
        *,
        max_tasks: int = 10,
        max_runtime_seconds: int | None = None,
        continuous: bool = False,
        stop_event: threading.Event | None = None,
    ) -> EngineResult:
        if not 1 <= int(max_tasks) <= 100:
            raise ValueError("max_tasks must be between 1 and 100.")
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("An autonomy run is already active in this process.")
        try:
            return self._run(
                project_id,
                max_tasks=max_tasks,
                max_runtime_seconds=max_runtime_seconds,
                continuous=continuous,
                stop_event=stop_event or threading.Event(),
            )
        finally:
            self._run_lock.release()

    def _run(
        self,
        project_id: str,
        *,
        max_tasks: int,
        max_runtime_seconds: int | None,
        continuous: bool,
        stop_event: threading.Event,
    ) -> EngineResult:
        project = self.memory.get_project(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")
        if project.status != "authorized":
            if project.status == "completed":
                status = self.reporter.status_payload(project_id, detailed=False)
                if status["state"] != "COMPLETED":
                    return self._result(
                        project_id,
                        str(status["state"]).lower(),
                        0,
                        0,
                        status["message"],
                    )
            return self._result(
                project_id,
                project.status,
                0,
                0,
                f"Project is {project.status}; no work was started.",
            )
        executor = self._executor_for(project)
        executor.validate_model(project.model)
        requested_runtime = (
            project.max_runtime_seconds
            if max_runtime_seconds is None
            else max_runtime_seconds
        )
        runtime_limit = min(project.max_runtime_seconds, requested_runtime)
        if runtime_limit <= 0:
            raise ValueError("max_runtime_seconds must be positive.")
        started = self._monotonic()
        tasks_started = 0
        tasks_completed = 0
        tasks_dispatched = 0
        self._report(project_id)

        while True:
            current = self.memory.get_project(project_id)
            if current is None:
                raise KeyError(f"Project not found: {project_id}")
            if policy.stopped():
                return self._result(
                    project_id,
                    "stopped",
                    tasks_started,
                    tasks_completed,
                    "The emergency stop is on; no further task was started.",
                )
            if stop_event.is_set():
                return self._result(
                    project_id,
                    "stopped",
                    tasks_started,
                    tasks_completed,
                    "Worker received a stop request; current task boundary "
                    "was reached.",
                )
            if current.status != "authorized":
                if current.status == "completed":
                    status = self.reporter.status_payload(project_id, detailed=False)
                    if status["state"] != "COMPLETED":
                        return self._result(
                            project_id,
                            str(status["state"]).lower(),
                            tasks_started,
                            tasks_completed,
                            status["message"],
                        )
                return self._result(
                    project_id,
                    current.status,
                    tasks_started,
                    tasks_completed,
                    f"Worker stopped because project state is {current.status}.",
                )
            if self._monotonic() - started >= runtime_limit:
                self.memory.record_event(
                    project_id,
                    "runtime_limit",
                    "Worker reached its configured runtime limit.",
                    detail={"limit_seconds": runtime_limit},
                )
                self._report(project_id)
                return self._result(
                    project_id,
                    "execution_limit",
                    tasks_started,
                    tasks_completed,
                    f"Runtime limit reached ({runtime_limit}s); saved progress "
                    "is resumable.",
                )
            if tasks_dispatched >= max_tasks:
                tasks = self.memory.get_tasks(project_id)
                if tasks and all(
                    task.state == TaskState.COMPLETED and task.verified
                    for task in tasks
                ):
                    outcome = self._when_no_task_ready(project_id)
                    if outcome is not None:
                        status, message = outcome
                        return self._result(
                            project_id,
                            status,
                            tasks_started,
                            tasks_completed,
                            message,
                        )
                self.memory.record_event(
                    project_id,
                    "task_limit",
                    "Worker reached its configured per-run task limit.",
                    detail={"limit": max_tasks},
                )
                self._report(project_id)
                return self._result(
                    project_id,
                    "execution_limit",
                    tasks_started,
                    tasks_completed,
                    f"Task limit reached ({max_tasks}); saved progress is resumable.",
                )

            task = self.memory.claim_next_task(project_id)
            if task is None:
                outcome = self._when_no_task_ready(project_id)
                if outcome is not None:
                    status, message = outcome
                    return self._result(
                        project_id, status, tasks_started, tasks_completed, message
                    )
                if continuous:
                    stop_event.wait(self.poll_interval_seconds)
                    continue
                return self._result(
                    project_id,
                    "waiting",
                    tasks_started,
                    tasks_completed,
                    "No dependency-ready task is available yet.",
                )

            tasks_dispatched += 1
            self._report(project_id)
            backend_label = _backend_label(project.agent)
            self.memory.record_event(
                project_id,
                "task_dispatch",
                f"Submitting queued task {task.task_key} to {backend_label}.",
                task_id=task.id,
                detail={
                    "model": project.model,
                    "workspace": project.workspace,
                    "timeout_seconds": task.timeout_seconds,
                    "permission_auto_accept": False,
                },
            )
            process_started = False
            start_attempted = False

            def on_started(process_id: int) -> None:
                nonlocal process_started, start_attempted, tasks_started, task
                if process_started:
                    return
                start_attempted = True
                worker = psutil.Process(os.getpid())
                executor_process = psutil.Process(process_id)
                task = self.memory.mark_task_running(
                    task.id,
                    claim_id=task.claim_id or "",
                    worker_pid=worker.pid,
                    worker_started_at=worker.create_time(),
                    process_id=process_id,
                    process_started_at=executor_process.create_time(),
                )
                process_started = True
                tasks_started += 1
                self._report(project_id)

            try:
                execution = executor.execute(task, project, on_started=on_started)
            except Exception as exc:
                logger.exception("Unexpected executor failure for task %s", task.id)
                execution = ExecutionResult(
                    False,
                    error=f"Executor raised {type(exc).__name__}: {exc}",
                )
            if process_started:
                task_result = self._finish_attempt(project, task, execution, executor)
            else:
                uncertain_start = start_attempted or execution.returncode is not None
                startup_error = execution.blocked_reason or (
                    f"{backend_label} started or may have started, but active state "
                    "could not be persisted; inspect possible partial effects "
                    "before retrying."
                    if uncertain_start
                    else execution.error
                    or "Executor returned without verifying an active worker process."
                )
                self.memory.finish_task(
                    task.id,
                    state=(
                        TaskState.WAITING_APPROVAL
                        if uncertain_start or execution.blocked_reason
                        else TaskState.FAILED
                    ),
                    result=execution.output,
                    error=startup_error,
                    opencode_session=execution.session_id,
                    detail={
                        "returncode": execution.returncode,
                        "process_started": uncertain_start,
                        "timed_out": execution.timed_out,
                    },
                )
                task_result = TaskState.FAILED
            if task_result == TaskState.COMPLETED:
                tasks_completed += 1
            self._report(project_id)
            # Claude Code reports what a task would cost at API prices, also on a
            # subscription, so its number says nothing unexpected.
            if execution.reported_cost_usd > 0 and backend_label != "Claude":
                self.memory.record_event(
                    project_id,
                    "unexpected_reported_cost",
                    "OpenCode reported non-zero usage on a $0-authorized local "
                    "provider; paused the project.",
                    task_id=task.id,
                    detail={"reported_cost_usd": execution.reported_cost_usd},
                )
                latest = self.memory.get_project(project_id)
                if latest and latest.status == "authorized":
                    self.memory.set_project_status(project_id, "paused")
                self._report(project_id)
                return self._result(
                    project_id,
                    "paused",
                    tasks_started,
                    tasks_completed,
                    "Unexpected non-zero model cost was reported; project paused "
                    "for review.",
                )

    def _finish_attempt(
        self,
        project: Project,
        task: Task,
        execution: ExecutionResult,
        executor: Any,
    ) -> TaskState:
        if not execution.success:
            decision = self.recovery.decide(task, execution=execution)
            self.memory.finish_task(
                task.id,
                state=decision.state,
                result=execution.output,
                error=decision.reason or execution.error,
                opencode_session=execution.session_id,
                detail={
                    "execution_backend": project.agent,
                    "returncode": execution.returncode,
                    "timed_out": execution.timed_out,
                    "permission_required": execution.permission_required,
                    "resource_limited": execution.resource_limited,
                    "peak_memory_mb": execution.peak_memory_mb,
                    "cpu_seconds": execution.cpu_seconds,
                    "reported_tokens": execution.reported_tokens,
                    "reported_cost_usd": execution.reported_cost_usd,
                    "tool_calls": list(execution.tool_calls),
                },
            )
            self.recovery.wait_before_retry(decision)
            return decision.state

        # Kept before the checks run: a worker lost during them must not take the
        # agent's answer with it, and the checks may read it.
        self.memory.save_output(task.id, execution.output, execution.session_id)
        try:
            verification = executor.verify(task, project)
        except Exception as exc:
            logger.exception("Unexpected verification failure for task %s", task.id)
            verification = VerificationResult(
                False, error=f"Verifier raised {type(exc).__name__}: {exc}"
            )
        if verification.success and not verification_is_complete(
            task.verification, verification.commands
        ):
            verification = VerificationResult(
                False,
                commands=verification.commands,
                error=(
                    "Verifier reported success without matching successful "
                    "evidence for every authorized verification command."
                ),
            )
        files = executor.modified_files(project.workspace)
        if verification.success:
            self.memory.finish_task(
                task.id,
                state=TaskState.COMPLETED,
                result=execution.output,
                opencode_session=execution.session_id,
                files_modified=files,
                detail={
                    "execution_backend": project.agent,
                    "verification": list(verification.commands),
                    "reported_tokens": execution.reported_tokens,
                    "reported_cost_usd": execution.reported_cost_usd,
                    "peak_memory_mb": execution.peak_memory_mb,
                    "cpu_seconds": execution.cpu_seconds,
                    "files_modified": files,
                    "tool_calls": list(execution.tool_calls),
                },
            )
            return TaskState.COMPLETED

        decision = self.recovery.decide(task, verification=verification)
        self.memory.finish_task(
            task.id,
            state=decision.state,
            result=execution.output,
            error=decision.reason,
            opencode_session=execution.session_id,
            files_modified=files,
            detail={
                "execution_backend": project.agent,
                "verification": list(verification.commands),
                "verification_error": verification.error,
                "files_modified": files,
                "tool_calls": list(execution.tool_calls),
            },
        )
        self.recovery.wait_before_retry(decision)
        return decision.state

    def _when_no_task_ready(self, project_id: str) -> tuple[str, str] | None:
        project = self.memory.get_project(project_id)
        if project is None:
            return "missing", "Project not found."
        self.memory.block_tasks_with_failed_dependencies(project_id)
        tasks = self.memory.get_tasks(project_id)
        unknown = [
            task
            for task in tasks
            if task.state == TaskState.UNKNOWN
            or (task.state == TaskState.COMPLETED and not task.verified)
        ]
        if unknown:
            keys = ", ".join(task.task_key for task in unknown[:5])
            self.memory.record_event(
                project_id,
                "unknown_task_outcome",
                "Execution stopped because completion evidence is unknown.",
                detail={"task_keys": [task.task_key for task in unknown]},
            )
            self._report(project_id)
            return (
                "unknown",
                f"Task outcome is UNKNOWN for {keys}; review evidence before "
                "continuing.",
            )
        if tasks and all(
            task.state == TaskState.COMPLETED and task.verified for task in tasks
        ):
            self.memory.set_project_terminal_status(project_id, "completed")
            self._report(project_id)
            return (
                "completed",
                "All authorized tasks and their verification checks completed.",
            )
        if project.opencode_calls >= project.max_opencode_calls:
            self.memory.record_event(
                project_id,
                "execution_limit",
                "Project-wide execution-call limit reached.",
                detail={
                    "calls": project.opencode_calls,
                    "limit": project.max_opencode_calls,
                },
            )
            self._report(project_id)
            return (
                "execution_limit",
                "Project execution-call limit reached; increase it only after review.",
            )
        if any(task.state == TaskState.RUNNING for task in tasks) or any(
            task.state == TaskState.QUEUED and task.claim_id for task in tasks
        ):
            return None
        if any(task.state == TaskState.WAITING_APPROVAL for task in tasks):
            self._report(project_id)
            return (
                "waiting_approval",
                "One or more tasks need human approval; no approval was inferred.",
            )
        if any(task.state in {TaskState.FAILED, TaskState.BLOCKED} for task in tasks):
            self.memory.set_project_terminal_status(project_id, "blocked")
            self._report(project_id)
            return (
                "blocked",
                "Project has failed or blocked tasks; inspect the report before "
                "changing the plan.",
            )
        if any(task.state in {TaskState.PENDING, TaskState.QUEUED} for task in tasks):
            self.memory.set_project_terminal_status(project_id, "blocked")
            self.memory.record_event(
                project_id,
                "no_ready_task",
                "Pending tasks have no available dependency path.",
            )
            self._report(project_id)
            return "blocked", "No task is dependency-ready; execution stopped safely."
        self.memory.set_project_terminal_status(project_id, "completed")
        self._report(project_id)
        return "completed", "Project contains no remaining tasks."

    def _report(self, project_id: str) -> None:
        try:
            self.reporter.write(project_id)
        except Exception:
            logger.exception(
                "Could not write autonomy status report for %s", project_id
            )

    def _executor_for(self, project: Project) -> Any:
        if self.executor is not None:
            return self.executor
        if project.agent == "native_react":
            return NativeAgentExecutor()
        if project.agent in CLAUDE_AGENTS:
            return ClaudeCodeExecutor()
        if project.agent in OPENCODE_AGENTS:
            return OpenCodeProjectExecutor()
        return OpenCodeExecutor()

    def _result(
        self,
        project_id: str,
        status: str,
        tasks_started: int,
        tasks_completed: int,
        message: str,
    ) -> EngineResult:
        try:
            path = str(self.reporter.write(project_id))
        except Exception:
            logger.exception("Could not write final autonomy report for %s", project_id)
            path = None
        return EngineResult(
            project_id,
            status,
            tasks_started,
            tasks_completed,
            message,
            path,
        )


__all__ = ["AutonomyEngine", "EngineResult"]
