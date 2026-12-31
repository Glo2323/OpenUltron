"""Tells the user what they want to know, once, where they want it."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from typing import Any

from ultron.core.paths import get_config_dir
from ultron.projects.store import ProjectStore, default_store

logger = logging.getLogger(__name__)

KINDS = {
    "task_completed": "A task is done",
    "task_failed": "A task didn't succeed",
    "project_completed": "All of a project's tasks are done",
    "tests_failed": "Tests fail",
    "build_failed": "A build fails",
    "command_ended": "A long command ended",
    "agent_disconnected": "An agent or worker is gone",
    "project_blocked": "Something is waiting for you",
    "critical_error": "Something went badly wrong",
    "approval_required": "You need to decide",
    "deployment_completed": "A push or deployment ended",
    "pull_request": "Something changed on GitHub",
    "milestone": "A milestone is reached",
    "heads_up": "Something needs you soon: a meeting, a full disk, an app that is down",
}
CHANNELS = {
    "desktop": "This PC (spoken, and in the tray)",
    "chat": "Telegram",
    "mobile": "Your paired phone",
    "email": "Email to yourself",
}
_URGENT = {"critical_error"}
REPEAT_AFTER_S = 24 * 3600
_LOCK = threading.Lock()


def _file() -> Any:
    return get_config_dir() / "notifications.json"


def settings() -> dict[str, Any]:
    """Which kinds go where. Everything but email is on until switched off."""
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    kinds = data.get("kinds") if isinstance(data.get("kinds"), dict) else {}
    channels = data.get("channels") if isinstance(data.get("channels"), dict) else {}
    quiet = data.get("quiet")
    return {
        "kinds": {k: bool(kinds.get(k, True)) for k in KINDS},
        "channels": {c: bool(channels.get(c, c != "email")) for c in CHANNELS},
        "quiet": quiet if _valid_quiet(quiet) else None,
    }


def _valid_quiet(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(type(h) is int and 0 <= h <= 23 for h in value)
        and value[0] != value[1]
    )


def configure(change: dict[str, Any]) -> dict[str, Any]:
    """Change some settings: {"kinds": {...}, "channels": {...}, "quiet": [22, 7]}."""
    with _LOCK:
        current = settings()
        for group, known in (("kinds", KINDS), ("channels", CHANNELS)):
            for name, on in (change.get(group) or {}).items():
                if name not in known or not isinstance(on, bool):
                    raise ValueError(f"I don't know the setting {name}.")
                current[group][name] = on
        if "quiet" in change:
            if change["quiet"] is not None and not _valid_quiet(change["quiet"]):
                raise ValueError("Quiet hours are two different hours from 0 to 23.")
            current["quiet"] = change["quiet"]
        path = _file()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(current, indent=2), encoding="utf-8")
        temp.replace(path)
        return current


def quiet_now(hour: int | None = None) -> bool:
    hours = settings()["quiet"]
    if not hours:
        return False
    now = datetime.now().hour if hour is None else hour
    start, end = hours
    return start <= now < end if start < end else now >= start or now < end


def alert(
    kind: str,
    title: str,
    text: str,
    *,
    project_id: str = "",
    dedupe: str,
    evidence: dict[str, Any] | None = None,
    store: ProjectStore | None = None,
) -> bool:
    """Tell the user something once. False when they already heard it, or have
    switched this kind off."""
    from ultron.server.ultron_safety import redact

    store = store or default_store()
    chosen = settings()
    if not chosen["kinds"][kind]:
        return False
    with _LOCK:
        if store.rows(
            "alerts", "dedupe=? AND ts>?", (dedupe, time.time() - REPEAT_AFTER_S)
        ):
            return False
        silent = quiet_now() and kind not in _URGENT
        channels = [] if silent else [c for c, on in chosen["channels"].items() if on]
        alert_id = store.insert(
            "alerts",
            kind=kind,
            project_id=project_id,
            title=title[:120],
            text=redact(" ".join(text.split()))[:500],
            dedupe=dedupe,
            evidence=evidence or {},
            channels=channels,
            ts=time.time(),
        )
    row = store.get("alerts", alert_id)
    if row and not silent:
        _send(row, channels)
    return True


def _send(row: dict[str, Any], channels: list[str]) -> None:
    from ultron.server import assistant_tools, push_notify

    if "desktop" in channels:
        assistant_tools.push_event("project", row["text"], alert_id=row["id"])
    if "mobile" in channels:
        push_notify.notify(row["title"], row["text"], f"ultron-{row['id']}")

    def slow() -> None:
        if "chat" in channels:
            assistant_tools._telegram(f"{row['title']}: {row['text']}")
        if "email" in channels:
            try:
                from ultron.server import ultron_brain

                own = ultron_brain._creds()[0]
                ultron_brain.send_email(own, f"Ultron: {row['title']}", row["text"])
            except Exception as exc:
                logger.warning("Email alert failed: %s", type(exc).__name__)

    if {"chat", "email"} & set(channels):
        threading.Thread(target=slow, daemon=True, name="ultron-alert").start()


def heard(alert_ids: list[int], store: ProjectStore | None = None) -> None:
    """The window on this PC took these, so they needn't be said again."""
    store = store or default_store()
    for alert_id in alert_ids:
        store.update("alerts", alert_id, spoken=1)


_QUEUED: set[tuple[str, int]] = set()


def requeue(store: ProjectStore | None = None) -> int:
    """Say again on this PC what nobody took: kept through quiet hours, or lost with
    a restart. Only from the last day, and once per start."""
    from ultron.server import assistant_tools

    store = store or default_store()
    if quiet_now() or not settings()["channels"]["desktop"]:
        return 0
    waiting = {e.get("alert_id") for e in assistant_tools.waiting_events()}
    count = 0
    for row in store.rows(
        "alerts", "spoken=0 AND seen=0 AND ts>?", (time.time() - 86400,), "ORDER BY id"
    ):
        key = (str(store.path), row["id"])
        if row["id"] in waiting or key in _QUEUED:
            continue
        _QUEUED.add(key)
        assistant_tools.push_event("project", row["text"], alert_id=row["id"])
        count += 1
    return count


def recent(limit: int = 50, store: ProjectStore | None = None) -> list[dict[str, Any]]:
    return (store or default_store()).rows(
        "alerts", tail=f"ORDER BY id DESC LIMIT {int(limit)}"
    )


def mark_seen(store: ProjectStore | None = None) -> int:
    return (store or default_store()).update_where("alerts", "seen=0", (), seen=1)


__all__ = [
    "CHANNELS",
    "KINDS",
    "alert",
    "configure",
    "heard",
    "mark_seen",
    "quiet_now",
    "recent",
    "requeue",
    "settings",
]
