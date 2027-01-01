"""What Ultron may do on this PC: one place to allow, ask first, or switch off.

Settings live in ``permissions.json``. A file that can't be read means "ask for
everything, no folders", never "allow". The emergency stop is kept there too, so
it survives a restart and every worker sees it.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, NamedTuple

from ultron.core.paths import get_config_dir

ALLOW, ASK, DENY = "allow", "ask", "deny"


class Permission(NamedTuple):
    title: str
    about: str
    default: str
    always_ask: bool = False  # high impact: can be switched off, never pre-approved
    can_ask: bool = True  # no: each single action decides whether to ask


def _choices(p: Permission) -> list[str]:
    if p.always_ask:
        return [ASK, DENY]
    return [ALLOW, ASK, DENY] if p.can_ask else [ALLOW, DENY]


PERMISSIONS: dict[str, Permission] = {
    "files_read": Permission("Read files", "In folders you approved", ALLOW),
    "files_write": Permission(
        "Create and change files", "In approved folders. The old version is kept", ALLOW
    ),
    "files_delete": Permission(
        "Delete files", "Moved to Ultron's own bin, so it can be undone", ASK
    ),
    "commands": Permission(
        "Run a project's own commands",
        "Its tests, build, checks and development server, and reading Git",
        ALLOW,
    ),
    "dependencies": Permission("Install packages", "npm, pip, uv, cargo", ASK),
    "other_commands": Permission(
        "Run any other command", "You see the exact command first", ASK, True
    ),
    "publish": Permission(
        "Push, publish or deploy", "Anything that leaves this PC", ASK, True
    ),
    "claude": Permission(
        "Work with Claude", "Uses your own Claude Code sign-in", ALLOW
    ),
    "opencode": Permission("Work with OpenCode", "The coding agent on this PC", ALLOW),
    "local_agent": Permission(
        "Work with a local model", "Ultron's own agent on Ollama", ALLOW
    ),
    "merge": Permission(
        "Bring an agent's work into your project", "From its separate copy", ASK
    ),
    "desktop": Permission(
        "Control apps",
        "Clicks, typing, keys and windows. Risky ones still ask",
        ALLOW,
        can_ask=False,
    ),
    "browser": Permission(
        "Use Ultron's browser", "Risky clicks still ask", ALLOW, can_ask=False
    ),
    "email": Permission("Send email", "You approve each one", ASK, True),
    "power": Permission("Sleep, restart or shut down", "", ASK, True),
}

# Existing assistant tools, so one switch covers a whole family of them.
_TOOL_PERMISSION = {
    "ask_opencode": "opencode",
    "draft_email": "email",
    "power": "power",
    "local_filesystem": "files_write",
    "move_file": "files_write",
    "open_app": "desktop",
    "close_app": "desktop",
    "open_file": "desktop",
    "windows": "desktop",
    "schedule_meeting": "desktop",
    "change_meeting": "desktop",
    "cancel_meeting": "desktop",
}
# Where these older tools can't ask first, a newer one can.
_ASKS_THROUGH = {"opencode": "agent_task", "files_write": "project_files"}
# Still answered during an emergency stop: looking, and stopping things.
_SAFE_WHILE_STOPPED = {
    "get_weather", "web_search", "recall", "list_reminders", "calendar_events",
    "system_status", "app_usage", "sentinel_mode", "latest_news", "projects",
    "ultron_safety",
}  # fmt: skip

_LOCK = threading.RLock()


class Refused(PermissionError):
    """An action the user's settings don't allow. The text is shown to the user."""


def _file() -> Path:
    return get_config_dir() / "permissions.json"


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {"broken": True}


def _save(data: dict[str, Any]) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".permissions-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


# -- the emergency stop ----------------------------------------------------------


def stopped() -> dict[str, Any] | None:
    """When and why everything was stopped, or None."""
    halt = _load().get("stopped")
    return halt if isinstance(halt, dict) else None


def set_stopped(on: bool, why: str = "") -> None:
    with _LOCK:
        data = {k: v for k, v in _load().items() if k != "broken"}
        if on:
            data["stopped"] = {"at": time.time(), "why": why[:200]}
        else:
            data.pop("stopped", None)
        _save(data)


# -- modes -----------------------------------------------------------------------


def mode(name: str) -> str:
    """allow, ask or deny, ignoring the emergency stop."""
    known = PERMISSIONS[name]
    data = _load()
    if data.get("broken"):
        return ASK if known.can_ask else DENY
    chosen = (data.get("modes") or {}).get(name)
    if chosen == ALLOW and known.always_ask:
        return ASK
    return chosen if chosen in _choices(known) else known.default


def set_mode(name: str, value: str) -> str:
    if name not in PERMISSIONS:
        raise KeyError(f"Unknown permission: {name}")
    if value not in (ALLOW, ASK, DENY):
        raise ValueError("Use allow, ask or deny.")
    if value not in _choices(PERMISSIONS[name]):
        raise ValueError(
            f"“{PERMISSIONS[name].title}” can only be: "
            f"{' or '.join(_choices(PERMISSIONS[name]))}."
        )
    with _LOCK:
        data = {k: v for k, v in _load().items() if k != "broken"}
        data.setdefault("modes", {})[name] = value
        _save(data)
    return value


def require(name: str) -> str:
    """The mode for an action about to happen; raises Refused when it may not."""
    if stopped():
        raise Refused(
            "Everything is stopped. Say “release the emergency stop” to let me "
            "work again."
        )
    current = mode(name)
    if current == DENY:
        raise Refused(f"“{PERMISSIONS[name].title}” is switched off in Permissions.")
    return current


def tool_refusal(tool: str) -> str:
    """Why an existing assistant tool may not run now, or "" when it may."""
    name = _TOOL_PERMISSION.get(tool, "")
    if not name and tool.startswith("desktop_"):
        name = "desktop"
    if not name and tool.startswith("browser_"):
        name = "browser"
    if stopped() and tool not in _SAFE_WHILE_STOPPED:
        return (
            "Everything is stopped. Say “release the emergency stop” to let me "
            "work again."
        )
    if name and mode(name) == DENY:
        return f"The user switched “{PERMISSIONS[name].title}” off in Permissions."
    if name in _ASKS_THROUGH and mode(name) == ASK:
        return (
            "The user wants to be asked before this. Use "
            f"{_ASKS_THROUGH[name]} instead, which asks them."
        )
    return ""


def overview() -> dict[str, Any]:
    data = _load()
    return {
        "permissions": [
            {
                "name": name,
                "title": p.title,
                "about": p.about,
                "mode": mode(name),
                "choices": _choices(p),
            }
            for name, p in PERMISSIONS.items()
        ],
        "folders": [str(f) for f in folders()],
        "stopped": stopped(),
        "broken": bool(data.get("broken")),
    }


# -- folders -----------------------------------------------------------------------


def folders() -> list[Path]:
    """Folders the user approved, that still exist."""
    listed = _load().get("folders")
    if not isinstance(listed, list):
        return []
    return [Path(f) for f in listed if Path(f).is_dir()]


def check_folder(value: str | Path) -> Path:
    """A folder that may be approved: real, and not a whole drive or system folder."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("Give the folder's full path.")
    path = path.resolve()
    if not path.is_dir():
        raise ValueError(f"There is no folder {path}.")
    home = Path.home().resolve()
    if path == Path(path.anchor) or path == home or home.is_relative_to(path):
        raise ValueError(
            f"{path} is too broad. Choose the folder that holds your projects."
        )
    config = get_config_dir().resolve()
    system = [
        Path(os.environ[v]).resolve()
        for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")
        if os.environ.get(v)
    ] or [Path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/boot", "/sys", "/proc")]
    for off_limits in (config, *system):
        if path.is_relative_to(off_limits) or off_limits.is_relative_to(path):
            raise ValueError(f"{path} belongs to the system or to Ultron itself.")
    if any(part.lower() in (".ssh", ".gnupg", ".aws", ".git") for part in path.parts):
        raise ValueError(f"{path} holds keys or Git's own data.")
    return path


def approve_folder(value: str | Path) -> Path:
    path = check_folder(value)
    with _LOCK:
        data = {k: v for k, v in _load().items() if k != "broken"}
        listed = data.setdefault("folders", [])
        if str(path) not in listed:
            listed.append(str(path))
            _save(data)
    return path


def revoke_folder(value: str | Path) -> bool:
    with _LOCK:
        data = {k: v for k, v in _load().items() if k != "broken"}
        listed = data.get("folders") or []
        keep = [f for f in listed if f != str(value)]
        data["folders"] = keep
        _save(data)
        return len(keep) < len(listed)


def is_approved(path: Path) -> bool:
    real = path.resolve()
    return any(real.is_relative_to(folder.resolve()) for folder in folders())


__all__ = [
    "ALLOW",
    "ASK",
    "DENY",
    "PERMISSIONS",
    "Refused",
    "approve_folder",
    "check_folder",
    "folders",
    "is_approved",
    "mode",
    "overview",
    "require",
    "revoke_folder",
    "set_mode",
    "set_stopped",
    "stopped",
    "tool_refusal",
]
