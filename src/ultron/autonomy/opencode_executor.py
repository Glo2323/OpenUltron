"""Runs one authorized task in a user's project with OpenCode, through its CLI.

It is the counterpart of ``claude_executor``: the same words, the same limits. The
task goes in on standard input and events come back as JSON lines. ``opencode/plan``
can only read. ``opencode/build`` can also edit files in its workspace and run the
project's own test command, nothing else: every other tool is refused by OpenCode's
own permission rules, which are given to this one process and not written anywhere.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from ultron.autonomy.claude_executor import ClaudeCodeExecutor, _test_commands
from ultron.autonomy.models import Project, Task
from ultron.autonomy.task_executor import (
    ExecutionResult,
    OpenCodeExecutor,
    VerificationResult,
)

AGENTS = ("opencode/plan", "opencode/build")
DEFAULT = "opencode/default"
CHOSEN = "chosen/"  # before a model the user picked: chosen/provider/name
QUIET_S = 900
_MODEL = re.compile(r"[A-Za-z0-9_.-]{1,60}(?:/[A-Za-z0-9_.:@#-]{1,100}){1,3}")
_SIGN_IN = re.compile(
    r"\b(?:api key|unauthori[sz]ed|authenticat\w*|not (?:signed|logged) in|log ?in|"
    r"credentials?|model unavailable|40[13])\b",
    re.I,
)
_LIMIT = re.compile(
    r"\b(?:rate.?limit|usage|quota|credits?|billing|payment|insufficient|429|402|"
    r"too many requests|balance)\b",
    re.I,
)
_MAX_OUTPUT = 40_000


def find_cli() -> str:
    """Where OpenCode is, or "". A configured path that is wrong means: not here."""
    configured = os.environ.get("ULTRON_OPENCODE_BIN", "").strip()
    if configured:
        return configured if Path(configured).is_file() else ""
    return OpenCodeExecutor._find_cli()


def ask_cli(cli: str, *args: str, timeout: float = 20) -> str:
    """What a short OpenCode command prints, or ""."""
    try:
        proc = subprocess.run(
            [cli, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return f"{proc.stdout}\n{proc.stderr}"


@lru_cache(maxsize=8)
def _runs_alone(cli: str) -> bool:
    """OpenCode 2 works through a shared service, which wouldn't see our limits. With
    this flag it starts its own. Version 1 always does."""
    return "--standalone" in ask_cli(cli, "run", "--help")


def spellings(line: str) -> list[str]:
    """The ways to write a test command. PowerShell, which OpenCode uses on Windows,
    refuses the script behind plain "npm"."""
    found = [line]
    if os.name == "nt":
        program, _, rest = line.partition(" ")
        if program in ("npm", "npx", "pnpm", "yarn"):
            found.insert(0, f"{program}.cmd {rest}".strip())
    return found


def limits(build: bool, commands: list[str], inside: str = "") -> dict[str, Any]:
    """OpenCode's permission rules for one task. The last rule that fits counts.

    OpenCode 2 compares changes with their full path, and its tools that make and
    remove Git worktrees count as changes too. *inside*, the task's own folder, keeps
    those away from other copies of the project. Version 1 compares short paths."""
    shell: dict[str, str] = {"*": "deny"}
    if build:
        shell.update({x: "allow" for line in commands for x in spellings(line)})
    change: Any = "allow" if build else "deny"
    if build and inside:
        change = {"*": "deny"}
        for folder in (inside, inside.replace("\\", "/")):
            change[f"{folder}{'/' if '/' in folder else os.sep}*"] = "allow"
    return {
        "*": "deny",
        "read": {
            "*": "allow", "*.env": "deny", "*.env.*": "deny", "*.env.example": "allow",
        },
        "glob": "allow", "grep": "allow", "list": "allow",
        "todowrite": "allow", "todoread": "allow",
        "edit": change, "write": change, "patch": change,
        "bash": shell, "shell": shell,
        "external_directory": "deny",
    }  # fmt: skip


def environment(build: bool, commands: list[str], inside: str = "") -> dict[str, str]:
    """OpenCode's providers may need the user's own variables, so those stay.
    *inside* is for OpenCode 2, see ``limits``."""
    env = dict(os.environ)
    try:
        config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
    except ValueError:
        config = {}
    config = config if isinstance(config, dict) else {}
    rules = limits(build, commands, inside)
    config.update(permission=rules, share="disabled")
    # An agent's own rules win over the general ones, so they get the same.
    own = config.get("agent") if isinstance(config.get("agent"), dict) else {}
    config["agent"] = {
        **own,
        **{
            name: {
                **(own[name] if isinstance(own.get(name), dict) else {}),
                "permission": rules,
            }
            for name in ("build", "plan")
        },
    }
    if inside:
        # The user's own MCP servers are refused anyway, so don't start them.
        own_policies = config.get("policies")
        config["policies"] = [
            *(own_policies if isinstance(own_policies, list) else []),
            {"action": "mcp.use", "resource": "*", "effect": "deny"},
        ]
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    # The project's own settings could add tools, hooks or wider rights: leave them out.
    env["OPENCODE_DISABLE_PROJECT_CONFIG"] = "1"
    env["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
    return env


def step(part: dict[str, Any], workspace: str) -> str:
    """One thing OpenCode did, without the contents of files."""
    from ultron.projects.conversations import step_words

    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    given = state.get("input") if isinstance(state.get("input"), dict) else {}
    about = next(
        (
            str(given[k])
            for k in ("filePath", "path", "command", "pattern")
            if given.get(k)
        ),
        "",
    )
    words = step_words(str(part.get("tool") or ""), about, workspace)
    return f"{words} (refused)" if _refused(state) else words


def _refused(state: dict[str, Any]) -> bool:
    why = str(state.get("error") or "")
    return state.get("status") == "error" and bool(
        re.search(r"prevents you from|permission|denied|reject", why)
    )


@dataclass(slots=True)
class OpenCodeProjectExecutor:
    cli: str | None = None

    @staticmethod
    def validate_model(model: str) -> None:
        chosen = str(model or "").removeprefix(CHOSEN)
        if model != DEFAULT and not (
            str(model).startswith(CHOSEN) and _MODEL.fullmatch(chosen)
        ):
            raise ValueError(f"Use {DEFAULT}, or {CHOSEN} and a model of OpenCode.")

    @staticmethod
    def _command(cli: str, task: Task, project: Project) -> list[str]:
        command = [cli, "run", "--format", "json"]
        if _runs_alone(cli):
            command.append("--standalone")
        command += ["--agent", project.agent.partition("/")[2]]
        if project.model != DEFAULT:
            command += ["--model", project.model.removeprefix(CHOSEN)]
        if task.opencode_session:
            command += ["--session", task.opencode_session]
        else:
            command += ["--title", f"Ultron: {task.title[:60]}"]
        return command

    def execute(
        self,
        task: Task,
        project: Project,
        *,
        on_started: Callable[[int], None] | None = None,
    ) -> ExecutionResult:
        from ultron.projects import chatlog

        self.validate_model(project.model)
        workspace = Path(project.workspace).resolve()
        if not workspace.is_dir():
            return ExecutionResult(False, error=f"There is no folder {workspace}.")
        cli = self.cli or find_cli()
        if not cli:
            return ExecutionResult(
                False, blocked_reason="OpenCode isn't installed on this PC."
            )
        build = project.agent == "opencode/build"
        commands = _test_commands(task.prompt)
        prompt = ClaudeCodeExecutor._prompt(task, project)
        if build and commands:
            ways = " or ".join(x for c in commands for x in spellings(c))
            prompt += (
                f"\n\nThe only shell command you may run is: {ways}. Write it exactly "
                "so, alone. Other commands are refused: use the read, search and edit "
                "tools instead."
            )
        elif build:
            prompt += "\n\nYou can't run shell commands here."
        chatlog.add(task.id, "ultron", _asked(prompt))

        def heard(line: str) -> None:
            event = _event(line)
            part = event.get("part") if isinstance(event.get("part"), dict) else {}
            if event.get("type") == "text":
                chatlog.add(task.id, "agent", str(part.get("text") or ""))
            elif event.get("type") == "tool_use":
                chatlog.add(task.id, "step", step(part, str(workspace)))

        try:
            proc, timed_out, limited, memory, cpu = OpenCodeExecutor._run_monitored(
                self._command(cli, task, project),
                workspace=str(workspace),
                timeout=task.timeout_seconds,
                max_memory_mb=project.max_memory_mb,
                on_started=on_started,
                env=environment(
                    build, commands, str(workspace) if _runs_alone(cli) else ""
                ),
                input_text=prompt,
                on_line=heard,
                quiet_s=QUIET_S,
            )
        except OSError as exc:
            return ExecutionResult(False, error=f"OpenCode didn't start: {exc}")
        seen = parse_events(proc.stdout)
        usage: dict[str, Any] = {
            "output": seen["text"][-_MAX_OUTPUT:],
            "session_id": seen["session_id"],
            "returncode": proc.returncode,
            "timed_out": timed_out,
            "resource_limited": limited,
            "peak_memory_mb": memory,
            "cpu_seconds": cpu,
            "reported_cost_usd": seen["cost"],
            "reported_tokens": seen["tokens"],
            "tool_calls": tuple(seen["denied"]),
        }
        if timed_out:
            # It tries a busy or used-up model again and again without saying so.
            return ExecutionResult(
                False,
                blocked_reason="OpenCode gave no sign of life for too long, so I "
                "stopped it. Its model may be busy, its limit used up, or the work "
                "too long for one task.",
                **{**usage, "timed_out": False},
            )
        if limited:
            return ExecutionResult(
                False,
                error=f"OpenCode used over {project.max_memory_mb} MB of memory.",
                **usage,
            )
        if seen["error"]:
            why = f"OpenCode says: {seen['error'][:300]}"
            if _LIMIT.search(seen["error"]) or _SIGN_IN.search(seen["error"]):
                return ExecutionResult(False, blocked_reason=why, **usage)
            return ExecutionResult(False, error=why, **usage)
        if proc.returncode != 0 or not seen["text"]:
            said = seen["text"] or proc.stderr.strip()
            return ExecutionResult(
                False,
                error="OpenCode ended without a result. "
                + (said[-1500:] or f"Exit code {proc.returncode}."),
                **usage,
            )
        return ExecutionResult(True, **usage)

    @staticmethod
    def verify(task: Task, project: Project) -> VerificationResult:
        return OpenCodeExecutor.verify(task, project)

    @staticmethod
    def modified_files(workspace: str) -> list[str]:
        return OpenCodeExecutor.modified_files(workspace)


def _asked(prompt: str) -> str:
    from ultron.autonomy.claude_executor import RULES

    return prompt.removeprefix(RULES).strip()


def _event(line: str) -> dict[str, Any]:
    try:
        event = json.loads(line)
    except ValueError:
        return {}
    return event if isinstance(event, dict) else {}


def parse_events(output: str) -> dict[str, Any]:
    """What OpenCode's event stream says. Lines that aren't events are skipped."""
    seen: dict[str, Any] = {
        "session_id": None, "text": "", "error": "", "cost": 0.0, "tokens": 0,
        "denied": [],
    }  # fmt: skip
    said: list[str] = []
    for line in output.splitlines():
        event = _event(line)
        if isinstance(event.get("sessionID"), str) and event["sessionID"]:
            seen["session_id"] = event["sessionID"]
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        kind = event.get("type")
        if kind == "text" and part.get("text"):
            said.append(str(part["text"]))
        elif kind == "tool_use":
            said.clear()  # what it says before the last step isn't its answer
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            if _refused(state):
                seen["denied"].append({"denied": str(part.get("tool"))})
        elif kind == "error":
            seen["error"] = _error_words(event.get("error")) or "an unknown error"
        elif kind in ("step_finish", "step-finish"):
            try:
                seen["cost"] += max(0.0, float(part.get("cost") or 0))
            except (TypeError, ValueError):
                pass
            used = part.get("tokens")
            if isinstance(used, dict):
                seen["tokens"] += sum(
                    v for k, v in used.items()
                    if k in ("input", "output", "reasoning") and isinstance(v, int)
                )  # fmt: skip
    seen["denied"] = seen["denied"][:50]
    seen["text"] = "\n".join(said).strip()
    return seen


def _error_words(error: Any) -> str:
    if not isinstance(error, dict):
        return str(error or "")
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    said = data.get("message") or error.get("message") or ""
    code = data.get("statusCode")
    return " ".join(
        str(x) for x in (said, f"(error {code})" if code else "") if x
    ) or str(error.get("name") or "")


__all__ = [
    "AGENTS",
    "CHOSEN",
    "DEFAULT",
    "OpenCodeProjectExecutor",
    "ask_cli",
    "environment",
    "find_cli",
    "limits",
    "parse_events",
    "spellings",
]
