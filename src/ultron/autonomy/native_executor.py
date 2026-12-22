"""Bounded subprocess wrapper for Ultron's native local agent worker."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, ClassVar

from ultron.autonomy.models import Project, Task
from ultron.autonomy.task_executor import (
    ExecutionResult,
    OpenCodeExecutor,
    VerificationResult,
)
from ultron.core.paths import get_data_dir


@dataclass(slots=True)
class NativeAgentExecutor:
    """Execute tasks with Ultron's own ReAct agent, never the OpenCode CLI."""

    run_process: Callable[..., Any] | None = None

    _LOCAL_ENGINES: ClassVar[frozenset[str]] = frozenset(
        {"ollama", "lmstudio", "llamacpp", "vllm"}
    )

    @classmethod
    def validate_model(cls, model: str) -> None:
        provider, separator, model_name = str(model or "").partition("/")
        if (
            not separator
            or provider.lower() not in cls._LOCAL_ENGINES
            or not model_name.strip()
        ):
            raise ValueError(
                "Native autonomy requires provider/model using a supported local "
                "engine: ollama, lmstudio, llamacpp, or vllm."
            )

    def execute(
        self,
        task: Task,
        project: Project,
        *,
        on_started: Callable[[int], None] | None = None,
    ) -> ExecutionResult:
        self.validate_model(project.model)
        workspace = Path(project.workspace).expanduser().resolve()
        if not workspace.is_dir():
            return ExecutionResult(
                False, error=f"Workspace does not exist: {workspace}"
            )
        payload = {
            "project_id": project.id,
            "objective": project.objective,
            "workspace": str(workspace),
            "model": project.model,
            "task_key": task.task_key,
            "title": task.title,
            "prompt": (
                task.prompt
                + (
                    "\n\nPrevious attempt failed verification or execution: "
                    f"{task.error[-1600:]}\nCorrect the issue and apply the requested "
                    "changes; do not only describe them."
                    if task.attempts > 1 and task.error.strip()
                    else ""
                )
            ),
            "requires_approval": task.requires_approval,
            "browser_hosts": list(getattr(task, "browser_hosts", ())),
            "max_turns": 12,
            "backup_root": str(get_data_dir() / "autonomy-backups"),
        }
        command = [sys.executable, "-m", "ultron.autonomy.native_worker"]
        try:
            if self.run_process is None:
                proc, timed_out, resource_limited, peak_memory, cpu_seconds = (
                    OpenCodeExecutor._run_monitored(
                        command,
                        workspace=str(workspace),
                        timeout=task.timeout_seconds,
                        max_memory_mb=project.max_memory_mb,
                        on_started=on_started,
                        env=self._child_environment(),
                        input_text=json.dumps(payload, ensure_ascii=False),
                    )
                )
            else:
                proc = self.run_process(
                    command,
                    cwd=str(workspace),
                    input=json.dumps(payload, ensure_ascii=False),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=task.timeout_seconds,
                    check=False,
                    env=self._child_environment(),
                    on_started=on_started,
                )
                timed_out = bool(getattr(proc, "timed_out", False))
                resource_limited = bool(getattr(proc, "resource_limited", False))
                peak_memory = float(getattr(proc, "peak_memory_mb", 0.0))
                cpu_seconds = float(getattr(proc, "cpu_seconds", 0.0))
        except OSError as exc:
            return ExecutionResult(False, error=f"Could not start native worker: {exc}")
        except Exception as exc:
            return ExecutionResult(
                False,
                error=f"Native worker process failed: {type(exc).__name__}: {exc}",
            )

        raw = OpenCodeExecutor._text(getattr(proc, "stdout", "")).strip()
        stderr = OpenCodeExecutor._text(getattr(proc, "stderr", "")).strip()
        try:
            data = json.loads(raw.splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            worker_error = (
                f"Native worker exceeded the {task.timeout_seconds}s task timeout."
                if timed_out
                else (
                    "Native worker exceeded the configured process memory limit."
                    if resource_limited
                    else stderr or "Native worker returned invalid result JSON."
                )
            )
            return ExecutionResult(
                False,
                output=raw[-6000:],
                error=worker_error[-2000:],
                returncode=getattr(proc, "returncode", None),
                timed_out=timed_out,
                resource_limited=resource_limited,
                peak_memory_mb=peak_memory,
                cpu_seconds=cpu_seconds,
            )
        output = str(data.get("content") or "")
        success = bool(data.get("success")) and getattr(proc, "returncode", 1) == 0
        raw_tool_calls = data.get("tool_calls")
        tool_calls = tuple(
            item
            for item in raw_tool_calls[:100]
            if isinstance(item, dict)
        ) if isinstance(raw_tool_calls, list) else ()
        return ExecutionResult(
            success,
            output=output[-6000:],
            error=str(data.get("error") or stderr)[-2000:],
            returncode=getattr(proc, "returncode", None),
            timed_out=timed_out,
            resource_limited=resource_limited,
            peak_memory_mb=peak_memory,
            cpu_seconds=cpu_seconds,
            reported_tokens=int(data.get("reported_tokens") or 0),
            tool_calls=tool_calls,
        )

    @classmethod
    def verify(cls, task: Task, project: Project) -> VerificationResult:
        return OpenCodeExecutor.verify(
            task, project, env=cls._child_environment()
        )

    @staticmethod
    def modified_files(workspace: str) -> list[str]:
        return OpenCodeExecutor.modified_files(workspace)

    @staticmethod
    def _child_environment() -> dict[str, str]:
        allowed = {
            "PATH",
            "HOME",
            "USERPROFILE",
            "SystemRoot",
            "SystemDrive",
            "COMSPEC",
            "PATHEXT",
            "TEMP",
            "TMP",
            "LOCALAPPDATA",
            "APPDATA",
            "OPENJARVIS_HOME",
            "OPENJARVIS_CONFIG",
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "VIRTUAL_ENV",
        }
        allowed_names = {name.casefold() for name in allowed}
        environment = {
            key: value
            for key, value in os.environ.items()
            if key.casefold() in allowed_names and value
        }
        # Do not inherit caller-controlled import paths into worker/verifier
        # processes. Point Python at the installed Ultron package itself.
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        return environment


__all__ = ["NativeAgentExecutor"]
