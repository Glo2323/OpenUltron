"""Which coding agents are here, and what they are really doing.

Everything is asked from the agents' own documented commands. Where an agent
can't be asked, the answer says so instead of guessing.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from ultron.autonomy import claude_executor, opencode_executor
from ultron.projects import policy
from ultron.projects.store import ProjectStore, default_store

NAMES = {"claude": "Claude", "opencode": "OpenCode", "local": "Local model"}
PERMISSION = {"claude": "claude", "opencode": "opencode", "local": "local_agent"}


def pick(value: str) -> str:
    """The agent the user means."""
    word = value.lower()
    if "opencode" in word or "open code" in word:
        return "opencode"
    if "claude" in word:
        return "claude"
    if re.search(r"\b(local|ollama|native|own agent)\b", word):
        return "local"
    raise ValueError(f"I don't know an agent “{value}”. I can use Claude, OpenCode or "
                     "a local model.")  # fmt: skip


# -- who Ultron works with -----------------------------------------------------------

PARTNERS = ("opencode", "claude")


def partner(store: ProjectStore | None = None) -> str:
    """The agent that gets the user's projects unless they name another."""
    chosen = (store or default_store()).meta("partner")
    return chosen if chosen in PARTNERS else PARTNERS[0]


def set_partner(agent: str, store: ProjectStore | None = None) -> None:
    if agent not in PARTNERS:
        raise ValueError("My main partner can be OpenCode or Claude.")
    (store or default_store()).meta("partner", agent)


def other(agent: str) -> str:
    return next(a for a in PARTNERS if a != agent)


def able(wanted: str = "", store: ProjectStore | None = None) -> tuple[str, str]:
    """(an agent that can work now, why it isn't the partner). One the user named
    isn't replaced by another."""
    first = wanted or partner(store)
    state = check(first)
    if state["ready"]:
        return first, ""
    if not wanted:
        second = other(first)
        then = check(second)
        if then["ready"]:
            return second, state["why"]
        raise ValueError(f"{state['why']} {then['why']}")
    raise ValueError(state["why"])


def opencode_model(store: ProjectStore | None = None) -> str:
    """The model for work with OpenCode: its own default, or what the user picked."""
    chosen = (store or default_store()).meta("opencode-model")
    return (
        f"{opencode_executor.CHOSEN}{chosen}" if chosen else opencode_executor.DEFAULT
    )


_MODELS: dict[str, Any] = {"ts": 0.0, "found": []}


def opencode_models(max_age: float = 900) -> list[str]:
    """What OpenCode itself lists, as provider/name."""
    if time.time() - _MODELS["ts"] > max_age:
        cli = opencode_executor.find_cli()
        text = opencode_executor.ask_cli(cli, "models") if cli else ""
        _MODELS["found"] = [
            line.strip() for line in text.splitlines()
            if re.fullmatch(r"[\w.-]+(?:/[\w.:@-]+){1,3}", line.strip())
        ]  # fmt: skip
        _MODELS["ts"] = time.time()
    return _MODELS["found"]


def set_opencode_model(model: str, store: ProjectStore | None = None) -> None:
    if model and model not in opencode_models():
        raise ValueError(f"OpenCode doesn't list a model {model}.")
    (store or default_store()).meta("opencode-model", model)


def _version(cli: str) -> str:
    try:
        out = subprocess.run(
            [cli, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
            env=claude_executor.environment(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    match = re.search(r"\d+\.\d+[\w.\-]*", out)
    return match[0] if match else ""


def local_models() -> list[str]:
    """Models Ollama has on this PC; empty when it isn't running."""
    from ultron.first_run import ollama_host

    host = ollama_host()
    if not re.match(r"https?://(localhost|127\.0\.0\.1|\[::1\])(:|/|$)", host):
        return []
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{host.rstrip('/')}/api/tags", timeout=2) as reply:
            data = json.load(reply)
        return [str(m["name"]) for m in data["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def local_model() -> str:
    """The user's default model when Ollama has it, else the first one that isn't
    only for embeddings."""
    from ultron.core.config import load_config

    models = [m for m in local_models() if "embed" not in m]
    chosen = load_config().intelligence.default_model
    return chosen if chosen in models else (models[0] if models else "")


def check(agent: str) -> dict[str, Any]:
    """Whether an agent can take work now, and why not."""
    result: dict[str, Any] = {
        "agent": agent, "name": NAMES[agent], "installed": False, "ready": False,
        "version": "", "why": "", "permission": policy.mode(PERMISSION[agent]),
    }  # fmt: skip
    if agent == "claude":
        cli = claude_executor.find_cli()
        if not cli:
            result["why"] = "Claude Code isn't installed on this PC."
            return result
        result.update(installed=True, version=_version(cli))
        if not result["version"]:
            result["why"] = (
                "Claude Code is installed but doesn't start. An old version may not "
                "work with your Node.js: update Claude Code, then retry this task."
            )
            return result
        state = claude_executor.signed_in(cli)
        result["ready"] = state is not False
        if state is False:
            result["why"] = claude_executor.SIGN_IN
        elif state is None:
            result["why"] = "Claude Code didn't say whether it is signed in."
    elif agent == "opencode":
        cli = opencode_executor.find_cli()
        if not cli:
            result["why"] = "OpenCode isn't installed on this PC."
            return result
        result.update(installed=True, version=_version(cli))
        result["ready"] = bool(result["version"])
        if not result["version"]:
            result["why"] = "OpenCode is installed but doesn't start."
    else:
        model = local_model()
        result.update(installed=bool(model), ready=bool(model), version=model)
        if not model:
            result["why"] = "Ollama isn't running here, or has no model."
    if result["permission"] == policy.DENY:
        result.update(ready=False, why="Switched off in Permissions.")
    return result


# -- Claude Code's own sessions ----------------------------------------------------


def _seconds(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def claude_sessions(folder: Path) -> dict[str, Any]:
    """Claude Code sessions for a folder.

    ``live`` comes from Claude Code itself. ``last_seen`` is only when a session
    last wrote its record: evidence of the past, not that it still works.
    """
    result: dict[str, Any] = {"asked": False, "live": [], "last_seen": None, "why": ""}
    cli = claude_executor.find_cli()
    if not cli:
        result["why"] = "Claude Code isn't installed on this PC."
        return result
    found = claude_executor.cli_json(cli, "agents", "--json")
    if isinstance(found, list):
        result["asked"] = True
        for item in found:
            if not isinstance(item, dict):
                continue
            place = str(item.get("cwd") or "")
            if not place or not Path(place).is_relative_to(folder):
                continue
            state = str(item.get("status") or item.get("state") or "")
            result["live"].append(
                {
                    "id": str(item.get("sessionId") or item.get("id") or ""),
                    "name": str(item.get("name") or "")[:120],
                    "status": state or "open",
                    "pid": item.get("pid"),
                    "started": _seconds(item.get("startedAt")),
                }
            )
    else:
        result["why"] = (
            "This version of Claude Code can't tell me which sessions are open."
        )
    records = (
        Path.home() / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder))
    )
    try:
        newest = max(records.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        result["last_seen"] = {"id": newest.stem, "ts": newest.stat().st_mtime}
    except (OSError, ValueError):
        pass
    return result


_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def overview(max_age: float = 60) -> list[dict[str, Any]]:
    """All agents; asked again at most once a minute, because starting them takes
    a second or two."""
    found = []
    for agent in NAMES:
        ts, value = _CACHE.get(agent, (0.0, {}))
        if time.time() - ts > max_age:
            value = check(agent)
            _CACHE[agent] = (time.time(), value)
        mode = policy.mode(PERMISSION[agent])
        found.append(
            {**value, "permission": mode, "ready": value["ready"] and mode != "deny"}
        )
    return found


__all__ = [
    "NAMES",
    "PARTNERS",
    "PERMISSION",
    "able",
    "check",
    "claude_sessions",
    "local_model",
    "opencode_model",
    "opencode_models",
    "other",
    "overview",
    "partner",
    "pick",
    "set_opencode_model",
    "set_partner",
]
