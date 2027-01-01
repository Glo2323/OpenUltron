"""Import, validate, authorize, and prioritize project task plans."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from ultron.autonomy.browser_policy import normalize_browser_hosts
from ultron.autonomy.models import Project, Task
from ultron.autonomy.task_memory import TaskMemory


class PlanValidationError(ValueError):
    """Raised when a project plan is incomplete or unsafe to execute."""


class TaskManager:
    """Domain operations over :class:`TaskMemory`.

    Plans are immutable after import. A user must explicitly authorize the
    complete plan before routine tasks become executable; individual tasks
    marked ``requires_approval`` need a second, task-specific approval.
    """

    def __init__(
        self, memory: TaskMemory, *, allowed_roots: list[str | Path] | None = None
    ) -> None:
        self.memory = memory
        self._allowed_roots = (
            [Path(root).expanduser().resolve() for root in allowed_roots]
            if allowed_roots
            else None
        )

    def import_plan(self, path: str | Path) -> Project:
        plan_path = Path(path).expanduser()
        try:
            if plan_path.stat().st_size > 1_000_000:
                raise PlanValidationError("JSON plan files may not exceed 1 MB.")
            data = json.loads(plan_path.read_text(encoding="utf-8"))
        except PlanValidationError:
            raise
        except (OSError, json.JSONDecodeError) as exc:
            raise PlanValidationError(f"Cannot read JSON plan: {exc}") from exc
        if not isinstance(data, dict):
            raise PlanValidationError("Plan root must be a JSON object.")
        return self.create_project(data)

    def create_project(self, plan: dict[str, Any]) -> Project:
        if plan.get("schema_version") != 1:
            raise PlanValidationError("schema_version must be 1.")
        objective = self._required_text(plan, "objective", limit=4000)
        workspace_text = self._required_text(plan, "workspace", limit=2048)
        workspace = Path(workspace_text).expanduser().resolve()
        if not workspace.is_dir():
            raise PlanValidationError(f"Workspace is not a directory: {workspace}")
        if self._allowed_roots and not any(
            self._is_within(workspace, root) for root in self._allowed_roots
        ):
            raise PlanValidationError(
                f"Workspace is outside configured allow-listed roots: {workspace}"
            )
        model = self._required_text(plan, "model", limit=200)
        agent = str(plan.get("agent") or "build").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", agent):
            raise PlanValidationError(
                "agent must be 'native_react' or a valid OpenCode ID using "
                "letters, numbers, '.', '_', '-', and '/'."
            )
        if agent == "native_react":
            from ultron.autonomy.native_executor import NativeAgentExecutor

            try:
                NativeAgentExecutor.validate_model(model)
            except ValueError as exc:
                raise PlanValidationError(str(exc)) from exc
        elif agent.startswith("claude_code/"):
            from ultron.autonomy.claude_executor import AGENTS, ClaudeCodeExecutor

            if agent not in AGENTS:
                raise PlanValidationError(f"Use one of: {', '.join(AGENTS)}.")
            try:
                ClaudeCodeExecutor.validate_model(model)
            except ValueError as exc:
                raise PlanValidationError(str(exc)) from exc
        elif agent.startswith("opencode/"):
            from ultron.autonomy import opencode_executor

            if agent not in opencode_executor.AGENTS:
                raise PlanValidationError(
                    f"Use one of: {', '.join(opencode_executor.AGENTS)}."
                )
            try:
                opencode_executor.OpenCodeProjectExecutor.validate_model(model)
            except ValueError as exc:
                raise PlanValidationError(str(exc)) from exc
        else:
            from ultron.autonomy.task_executor import OpenCodeExecutor

            try:
                OpenCodeExecutor().validate_model(model)
            except ValueError as exc:
                raise PlanValidationError(str(exc)) from exc
        tasks_data = plan.get("tasks")
        if not isinstance(tasks_data, list) or not tasks_data:
            raise PlanValidationError("Plan must contain at least one task.")
        if len(tasks_data) > 100:
            raise PlanValidationError("A plan may contain at most 100 tasks.")
        tasks = self._validate_tasks(
            tasks_data, allow_browser_hosts=agent == "native_react"
        )
        if (
            "max_execution_calls" in plan
            and "max_opencode_calls" in plan
            and plan["max_execution_calls"] != plan["max_opencode_calls"]
        ):
            raise PlanValidationError(
                "max_execution_calls and its legacy alias max_opencode_calls "
                "must have the same value when both are supplied."
            )
        max_calls = self._bounded_int(
            plan.get("max_execution_calls", plan.get("max_opencode_calls", len(tasks))),
            "max_execution_calls",
            minimum=1,
            maximum=500,
        )
        max_runtime = self._bounded_int(
            plan.get("max_runtime_seconds", 1800),
            "max_runtime_seconds",
            minimum=30,
            maximum=86_400,
        )
        max_memory = self._bounded_int(
            plan.get("max_memory_mb", 4096),
            "max_memory_mb",
            minimum=256,
            maximum=32_768,
        )
        project_id = f"prj_{uuid.uuid4().hex[:12]}"
        plan_hash = hashlib.sha256(
            json.dumps(
                {
                    "objective": objective,
                    "workspace": str(workspace),
                    "model": model,
                    "agent": agent,
                    "max_opencode_calls": max_calls,
                    "max_runtime_seconds": max_runtime,
                    "max_memory_mb": max_memory,
                    "tasks": tasks,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        memory_tasks = []
        key_to_id = {task["task_key"]: f"tsk_{uuid.uuid4().hex[:12]}" for task in tasks}
        for task in tasks:
            memory_tasks.append(
                {
                    **task,
                    "id": key_to_id[task["task_key"]],
                    "dependencies": task["dependencies"],
                }
            )
        try:
            self.memory.create_project(
                project_id=project_id,
                plan_hash=plan_hash,
                objective=objective,
                workspace=str(workspace),
                model=model,
                agent=agent,
                max_opencode_calls=max_calls,
                max_runtime_seconds=max_runtime,
                max_memory_mb=max_memory,
                tasks=memory_tasks,
            )
        except sqlite3.IntegrityError as exc:
            if "plan_hash" in str(exc):
                raise PlanValidationError(
                    "This exact plan was already imported. Review the existing project "
                    "instead of creating a duplicate."
                ) from exc
            raise
        project = self.memory.get_project(project_id)
        assert project is not None
        return project

    def authorize_project(self, project_id: str) -> Project:
        return self.memory.authorize_project(project_id)

    def approve_task(self, project_id: str, task_id: str) -> Task:
        return self.memory.approve_task(project_id, task_id)

    def pause(self, project_id: str) -> Project:
        return self.memory.set_project_status(project_id, "paused")

    def resume(self, project_id: str) -> Project:
        return self.memory.set_project_status(project_id, "authorized")

    def stop(self, project_id: str) -> Project:
        return self.memory.set_project_status(project_id, "stopped")

    @staticmethod
    def _required_text(data: dict[str, Any], key: str, *, limit: int) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise PlanValidationError(f"{key} must be a non-empty string.")
        value = value.strip()
        if len(value) > limit:
            raise PlanValidationError(f"{key} exceeds {limit} characters.")
        return value

    @classmethod
    def _validate_tasks(
        cls, values: list[Any], *, allow_browser_hosts: bool = False
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        by_key: dict[str, dict[str, Any]] = {}
        for index, value in enumerate(values):
            if not isinstance(value, dict):
                raise PlanValidationError(f"tasks[{index}] must be an object.")
            key = cls._required_text(value, "key", limit=64)
            if key in by_key:
                raise PlanValidationError(f"Duplicate task key: {key}")
            title = cls._required_text(value, "title", limit=200)
            prompt = cls._required_text(value, "prompt", limit=8000)
            milestone = str(value.get("milestone") or "Milestone 1").strip()
            if len(milestone) > 200:
                raise PlanValidationError(f"Milestone for {key} is too long.")
            try:
                browser_hosts = normalize_browser_hosts(value.get("browser_hosts"))
            except ValueError as exc:
                raise PlanValidationError(
                    f"Invalid browser_hosts for {key}: {exc}"
                ) from exc
            if browser_hosts and not allow_browser_hosts:
                raise PlanValidationError(
                    "browser_hosts are available only for native_react tasks."
                )

            dependencies = value.get("depends_on", [])
            if (
                not isinstance(dependencies, list)
                or any(
                    not isinstance(item, str) or not item.strip()
                    for item in dependencies
                )
                or len(set(dependencies)) != len(dependencies)
            ):
                raise PlanValidationError(
                    f"depends_on for {key} must be a list of unique task keys."
                )
            verification = value.get("verification")
            if not isinstance(verification, list) or not verification:
                raise PlanValidationError(
                    f"Task {key} needs at least one verification argv command."
                )
            normalized_verification = []
            if len(verification) > 10:
                raise PlanValidationError(
                    f"Task {key} has too many verification commands."
                )
            for command in verification:
                if (
                    not isinstance(command, list)
                    or not command
                    or len(command) > 64
                    or any(
                        not isinstance(part, str) or not part or len(part) > 2048
                        for part in command
                    )
                ):
                    raise PlanValidationError(
                        f"Each verification command for {key} must be a "
                        "non-empty argv list."
                    )
                normalized_verification.append(command)

            task = {
                "task_key": key,
                "title": title,
                "milestone": milestone,
                "prompt": prompt,
                "dependencies": list(dependencies),
                "priority": cls._bounded_int(
                    value.get("priority", 50),
                    f"priority for {key}",
                    minimum=0,
                    maximum=100,
                ),
                "requires_approval": bool(value.get("requires_approval", False)),
                "retry_safe": bool(value.get("retry_safe", False)),
                "max_attempts": cls._bounded_int(
                    value.get("max_attempts", 1),
                    f"max_attempts for {key}",
                    minimum=1,
                    maximum=5,
                ),
                "timeout_seconds": cls._bounded_int(
                    value.get("timeout_seconds", 300),
                    f"timeout_seconds for {key}",
                    minimum=10,
                    maximum=3600,
                ),
                "verification": normalized_verification,
                "browser_hosts": list(browser_hosts),
            }
            by_key[key] = task
            result.append(task)

        for task in result:
            for dependency in task["dependencies"]:
                if dependency not in by_key:
                    raise PlanValidationError(
                        f"Task {task['task_key']} depends on unknown key {dependency}."
                    )
                if dependency == task["task_key"]:
                    raise PlanValidationError(
                        f"Task {task['task_key']} cannot depend on itself."
                    )
        cls._assert_acyclic(result)
        return result

    @staticmethod
    def _assert_acyclic(tasks: list[dict[str, Any]]) -> None:
        pending = {task["task_key"]: set(task["dependencies"]) for task in tasks}
        completed: set[str] = set()
        while pending:
            ready = {key for key, deps in pending.items() if deps <= completed}
            if not ready:
                raise PlanValidationError("Task dependencies contain a cycle.")
            completed.update(ready)
            for key in ready:
                pending.pop(key)

    @staticmethod
    def _bounded_int(value: Any, label: str, *, minimum: int, maximum: int) -> int:
        if isinstance(value, bool):
            raise PlanValidationError(f"{label} must be an integer.")
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise PlanValidationError(f"{label} must be an integer.") from exc
        if number != value or not minimum <= number <= maximum:
            raise PlanValidationError(
                f"{label} must be between {minimum} and {maximum}."
            )
        return number

    @staticmethod
    def _is_within(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False


__all__ = ["PlanValidationError", "TaskManager"]
