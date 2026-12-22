"""Shared models for the controlled autonomy workflow."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class TaskState(StrEnum):
    IDLE = "IDLE"
    QUEUED = "QUEUED"
    # Kept for databases and callers created before QUEUED was introduced.
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    UNKNOWN = "UNKNOWN"


class ExecutionState(StrEnum):
    """User-facing state derived from the persisted project/task snapshot."""

    RUNNING = "RUNNING"
    QUEUED = "QUEUED"
    IDLE = "IDLE"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


def verification_is_complete(
    plan: tuple[tuple[str, ...], ...] | list[list[str]],
    evidence: tuple[dict[str, Any], ...] | list[dict[str, Any]],
) -> bool:
    """Require one successful, matching result for every authorized verifier."""
    if (
        not isinstance(plan, (tuple, list))
        or not isinstance(evidence, (tuple, list))
        or not plan
        or len(plan) != len(evidence)
    ):
        return False
    for argv, result in zip(plan, evidence, strict=True):
        if (
            not isinstance(argv, (tuple, list))
            or not argv
            or any(not isinstance(argument, str) for argument in argv)
            or not isinstance(result, dict)
            or result.get("argv") != list(argv)
            or type(result.get("returncode")) is not int
            or result.get("returncode") != 0
            or result.get("timed_out")
            or result.get("resource_limited")
        ):
            return False
    return True


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    plan_hash: str
    objective: str
    workspace: str
    model: str
    agent: str
    status: str
    authorized_at: str | None
    max_opencode_calls: int
    opencode_calls: int
    max_runtime_seconds: int
    max_memory_mb: int
    created_at: str
    updated_at: str
    worker_pid: int | None = None
    worker_started_at: float | None = None
    worker_heartbeat_at: str | None = None

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Project:
        return cls(**row)


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    project_id: str
    task_key: str
    title: str
    milestone: str
    prompt: str
    dependencies: tuple[str, ...]
    priority: int
    state: TaskState
    requires_approval: bool
    retry_safe: bool
    attempts: int
    max_attempts: int
    timeout_seconds: int
    verification: tuple[tuple[str, ...], ...]
    browser_hosts: tuple[str, ...]
    opencode_session: str | None
    result: str
    error: str
    files_modified: tuple[str, ...]
    created_at: str
    updated_at: str
    started_at: str | None
    finished_at: str | None
    claim_id: str | None = None
    worker_pid: int | None = None
    worker_started_at: float | None = None
    executor_pid: int | None = None
    executor_started_at: float | None = None
    verification_result: tuple[dict[str, Any], ...] = ()

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Task:
        row = dict(row)
        row["state"] = TaskState(row["state"])
        row["dependencies"] = tuple(row["dependencies"])
        row["verification"] = tuple(tuple(argv) for argv in row["verification"])
        row["browser_hosts"] = tuple(row.get("browser_hosts", ()))
        row["files_modified"] = tuple(row["files_modified"])
        row["verification_result"] = tuple(row.get("verification_result", ()))
        return cls(**row)

    @property
    def verified(self) -> bool:
        """Whether persisted verifier results match this task's approved checks."""
        return verification_is_complete(self.verification, self.verification_result)
