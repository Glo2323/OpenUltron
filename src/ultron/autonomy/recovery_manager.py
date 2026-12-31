"""Bounded retries and conservative interruption recovery."""

from __future__ import annotations

import time
from dataclasses import dataclass

from ultron.autonomy.models import Task, TaskState
from ultron.autonomy.task_executor import ExecutionResult, VerificationResult
from ultron.autonomy.task_memory import TaskMemory


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    state: TaskState
    retry_after_seconds: float = 0.0
    reason: str = ""


class RecoveryManager:
    """Retry only explicitly idempotent work; escalate unknown outcomes."""

    def __init__(
        self,
        memory: TaskMemory,
        *,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 60.0,
        sleeper=time.sleep,
    ) -> None:
        self.memory = memory
        self.base_backoff_seconds = max(0.0, base_backoff_seconds)
        self.max_backoff_seconds = max(self.base_backoff_seconds, max_backoff_seconds)
        self._sleep = sleeper

    def decide(
        self,
        task: Task,
        *,
        execution: ExecutionResult | None = None,
        verification: VerificationResult | None = None,
    ) -> RecoveryDecision:
        if execution and execution.blocked_reason:
            return RecoveryDecision(
                TaskState.WAITING_APPROVAL, reason=execution.blocked_reason
            )
        if execution and execution.timed_out:
            return RecoveryDecision(
                TaskState.WAITING_APPROVAL,
                reason=(
                    "Timed-out execution may have partial effects; inspect "
                    "before retrying."
                ),
            )
        if execution and execution.resource_limited:
            return RecoveryDecision(
                TaskState.WAITING_APPROVAL,
                reason=(
                    "OpenCode exceeded its process memory limit; inspect partial "
                    "effects and machine resources before retrying."
                ),
            )
        if execution and execution.permission_required:
            return RecoveryDecision(
                TaskState.WAITING_APPROVAL,
                reason="OpenCode requires an explicit permission decision.",
            )
        reason = (
            verification.error
            if verification is not None
            else (execution.error if execution is not None else "Task failed.")
        )
        if task.retry_safe and task.attempts < task.max_attempts:
            retry_index = max(0, task.attempts - 1)
            delay = min(
                self.max_backoff_seconds,
                self.base_backoff_seconds * (2**retry_index),
            )
            return RecoveryDecision(
                TaskState.QUEUED,
                retry_after_seconds=delay,
                reason=(
                    f"Retry {task.attempts + 1}/{task.max_attempts} after "
                    f"failure: {reason}"
                ),
            )
        return RecoveryDecision(TaskState.FAILED, reason=reason)

    def wait_before_retry(self, decision: RecoveryDecision) -> None:
        if (
            decision.state in {TaskState.QUEUED, TaskState.PENDING}
            and decision.retry_after_seconds > 0
        ):
            self._sleep(decision.retry_after_seconds)


__all__ = ["RecoveryDecision", "RecoveryManager"]
