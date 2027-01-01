"""Unified, evidence-backed view of every active project source.

Autonomy projects, self-dev jobs, and in-flight OpenCode bridge runs each have
their own lifecycle, but the user should see one truthful answer to "what are
you working on?". Every entry carries the worker identity and whether that
process is verifiably alive; a persisted RUNNING label alone is never enough.
"""

from __future__ import annotations

from typing import Any

from ultron.autonomy.progress_reporter import (
    _display_time,
    _epoch_utc,
    _time_context,
)

_STATE_ORDER = {
    "RUNNING": 0,
    "QUEUED": 1,
    "BLOCKED": 2,
    "FAILED": 3,
    "UNKNOWN": 4,
    "IDLE": 5,
    "COMPLETED": 6,
}


def _epoch_times(value: Any, zone) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    try:
        utc = _epoch_utc(float(value))
    except (TypeError, ValueError):
        return None, None
    return utc, _display_time(utc, zone)


def _entry(
    *,
    source: str,
    project_id: str,
    title: str,
    state: str,
    worker_active: bool,
    worker_alive: bool,
    worker_pid: int | None,
    worker_started_at_utc: str | None,
    worker_started_at_local: str | None,
    worker_heartbeat_at_utc: str | None,
    worker_heartbeat_at_local: str | None,
    last_event_at_utc: str | None,
    last_event_at_local: str | None,
    active_task: dict[str, Any] | None,
    message: str,
) -> dict[str, Any]:
    return {
        "id": project_id,
        "source": source,
        "title": title,
        "state": state,
        "worker_active": bool(worker_active),
        "worker_alive": bool(worker_alive),
        "worker_pid": worker_pid,
        "worker_started_at_utc": worker_started_at_utc,
        "worker_started_at_local": worker_started_at_local,
        "worker_heartbeat_at_utc": worker_heartbeat_at_utc,
        "worker_heartbeat_at_local": worker_heartbeat_at_local,
        "last_event_at_utc": last_event_at_utc,
        "last_event_at_local": last_event_at_local,
        "active_task": active_task,
        "message": message,
    }


def _autonomy_entry(payload: dict[str, Any] | None, zone) -> dict[str, Any] | None:
    if not payload:
        return None
    project = payload.get("project") or None
    state = str(payload.get("state") or "UNKNOWN")
    if not project and state != "UNKNOWN":
        return None
    if state == "COMPLETED":
        return None
    info = project if isinstance(project, dict) else {}
    project_id = str(info.get("id") or "autonomy")
    objective = " ".join(str(info.get("objective") or "Autonomy project").split())
    if len(objective) > 160:
        objective = objective[:157].rstrip() + "..."
    worker_pid = payload.get("worker_pid", info.get("worker_pid"))
    active_worker_pid = payload.get("active_worker_pid") or info.get(
        "active_worker_pid"
    )
    if worker_pid is None:
        worker_pid = active_worker_pid
    project_worker_alive = bool(
        payload.get("worker_alive", info.get("worker_alive", False))
    )
    active_worker_alive = bool(
        payload.get("active_worker_alive", info.get("active_worker_alive", False))
    )
    worker_active = bool(payload.get("worker_active", False))
    worker_alive = bool(
        project_worker_alive
        or active_worker_alive
        or (state == "RUNNING" and worker_active)
    )
    active_task = payload.get("active_task")
    if not isinstance(active_task, dict):
        active_task = None
    message = str(
        payload.get("message") or f"Autonomy project {project_id} is {state}."
    )
    if state == "RUNNING" and not worker_alive:
        state = "UNKNOWN"
        worker_active = False
        message = (
            f"The job “{objective}” says it is running, but I can't find its "
            "program, so how it stands is UNKNOWN."
        )
    started_utc = payload.get("worker_started_at_utc") or info.get(
        "worker_started_at_utc"
    )
    started_local = payload.get("worker_started_at_local") or info.get(
        "worker_started_at_local"
    )
    heartbeat_utc = payload.get("worker_heartbeat_at_utc") or info.get(
        "worker_heartbeat_at_utc"
    )
    heartbeat_local = payload.get("worker_heartbeat_at_local") or info.get(
        "worker_heartbeat_at_local"
    )
    last_event_utc = payload.get("last_event_at_utc")
    last_event_local = payload.get("last_event_at_local")
    if not started_local and started_utc:
        started_local = _display_time(started_utc, zone)
    if not heartbeat_local and heartbeat_utc:
        heartbeat_local = _display_time(heartbeat_utc, zone)
    if not last_event_local and last_event_utc:
        last_event_local = _display_time(last_event_utc, zone)
    return _entry(
        source="autonomy",
        project_id=project_id,
        title=objective,
        state=state,
        worker_active=worker_active,
        worker_alive=worker_alive,
        worker_pid=int(worker_pid) if worker_pid is not None else None,
        worker_started_at_utc=started_utc,
        worker_started_at_local=started_local,
        worker_heartbeat_at_utc=heartbeat_utc,
        worker_heartbeat_at_local=heartbeat_local,
        last_event_at_utc=last_event_utc,
        last_event_at_local=last_event_local,
        active_task=active_task,
        message=message,
    )


def _raw_entry(raw: dict[str, Any], zone) -> dict[str, Any]:
    started_utc, started_local = _epoch_times(raw.get("worker_started_at"), zone)
    event_utc, event_local = _epoch_times(raw.get("last_event_at"), zone)
    worker_pid = raw.get("worker_pid")
    return _entry(
        source=str(raw.get("source") or "project"),
        project_id=str(raw.get("id") or "project"),
        title=str(raw.get("title") or "Project"),
        state=str(raw.get("state") or "UNKNOWN"),
        worker_active=bool(raw.get("worker_active")),
        worker_alive=bool(raw.get("worker_alive")),
        worker_pid=int(worker_pid) if worker_pid is not None else None,
        worker_started_at_utc=raw.get("worker_started_at_utc") or started_utc,
        worker_started_at_local=raw.get("worker_started_at_local") or started_local,
        worker_heartbeat_at_utc=raw.get("worker_heartbeat_at_utc"),
        worker_heartbeat_at_local=raw.get("worker_heartbeat_at_local"),
        last_event_at_utc=raw.get("last_event_at_utc") or event_utc,
        last_event_at_local=raw.get("last_event_at_local") or event_local,
        active_task=raw.get("active_task")
        if isinstance(raw.get("active_task"), dict)
        else None,
        message=str(raw.get("message") or ""),
    )


def active_projects_snapshot(
    autonomy: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return every live/persisted active project across all sources."""
    _timezone_name, zone = _time_context()
    if autonomy is None:
        from ultron.autonomy import progress_reporter

        try:
            autonomy = progress_reporter.live_status_snapshot(detailed=False)
        except Exception:
            autonomy = progress_reporter.unknown_status_payload()
    items: list[dict[str, Any]] = []
    autonomy_item = _autonomy_entry(autonomy, zone)
    if autonomy_item is not None:
        items.append(autonomy_item)
    try:
        from ultron.server import self_dev

        raw = self_dev.active_project()
        if raw:
            items.append(_raw_entry(raw, zone))
    except Exception:
        pass
    try:
        from ultron.server import opencode_bridge

        for raw in opencode_bridge.active_work_items():
            items.append(_raw_entry(raw, zone))
    except Exception:
        pass
    items.sort(
        key=lambda item: (
            _STATE_ORDER.get(str(item.get("state")), 99),
            str(item.get("source") or ""),
            str(item.get("id") or ""),
        )
    )
    return items


def active_projects_context(items: list[dict[str, Any]] | None = None) -> str:
    """Prompt/status sentence grounded only in verified live project state."""
    if items is None:
        items = active_projects_snapshot()
    if not items:
        return ""
    parts = []
    for item in items:
        pid = item.get("worker_pid")
        if pid is not None:
            worker = (
                f"worker PID {pid} "
                f"{'alive' if item.get('worker_alive') else 'not verifiably alive'}"
            )
        else:
            worker = "no live worker"
        parts.append(
            f"{item['source']} project {item['id']} is {item['state']} "
            f"({worker}): {item['message']}"
        )
    return (
        " Verified active projects (facts only; only a RUNNING project with a live "
        "worker means work is currently happening; say none of the ids and process "
        "numbers): " + " | ".join(parts) + "."
    )


__all__ = [
    "active_projects_context",
    "active_projects_snapshot",
]
