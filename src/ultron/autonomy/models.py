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


class ExecutionState(StrEnum):
    """User-facing state derived from the persisted project/task snapshot."""

    RUNNING = "RUNNING"
    QUEUED = "QUEUED"
    IDLE = "IDLE"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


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

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Task:
        row = dict(row)
        row["state"] = TaskState(row["state"])
        row["dependencies"] = tuple(row["dependencies"])
        row["verification"] = tuple(tuple(argv) for argv in row["verification"])
        row["browser_hosts"] = tuple(row.get("browser_hosts", ()))
        row["files_modified"] = tuple(row["files_modified"])
        return cls(**row)
