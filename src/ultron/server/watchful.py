"""What Ultron says without being asked: a meeting that is about to start, a disk that
is almost full, an app of the user that went down, and how the day went.

It looks once a minute, says each thing once, and keeps to the user's alert settings
and quiet hours (`ultron.projects.notify`). Nothing here changes anything.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil

from ultron.projects import assign, commands, git, manage, notify, registry
from ultron.projects.store import ProjectStore, default_store

logger = logging.getLogger(__name__)
LOOK_EVERY_S = 60.0
CALENDAR_EVERY_S = 300.0
MEETING_MIN = 10
DISK_PERCENT, DISK_FREE = 95.0, 5_000_000_000
BATTERY = 15
_state: dict[str, Any] = {"looked": 0.0, "calendar": 0.0, "events": []}


def look(now: datetime | None = None) -> None:
    """One look at everything. A part that fails must not silence the others."""
    if time.monotonic() - _state["looked"] < LOOK_EVERY_S and _state["looked"]:
        return
    _state["looked"] = time.monotonic()
    now = now or datetime.now().astimezone()
    for part in (lambda: meetings(now), lambda: disks(now), lambda: battery(now), apps):
        try:
            part()
        except Exception:
            logger.warning("A look around failed", exc_info=True)


def _say(title: str, text: str, key: str) -> None:
    notify.alert("heads_up", title, text, dedupe=f"heads-up:{key}")


# -- meetings ------------------------------------------------------------------


def _events() -> list[dict[str, Any]]:
    """Today's calendar, asked for every five minutes."""
    from ultron.server import app_tracker, outlook_calendar

    link = os.environ.get("GOOGLE_CALENDAR_ICS", "").strip()
    if not link and not outlook_calendar.available():
        return []
    if not _state["calendar"] or (
        time.monotonic() - _state["calendar"] >= CALENDAR_EVERY_S
    ):
        from ultron.server import assistant_tools

        _state["calendar"] = time.monotonic()  # also after a failure: no hammering
        _state["events"] = (
            assistant_tools.calendar_events("today", days=2)
            if link
            else [
                outlook_calendar.public(event)
                for event in outlook_calendar.upcoming(
                    datetime.now().date(),
                    app_tracker.idle_seconds(),
                    notify.quiet_now(),
                )
            ]
        )
    return _state["events"]


def _start(event: dict[str, Any]) -> datetime | None:
    try:
        start = datetime.fromisoformat(str(event.get("start") or ""))
    except ValueError:
        return None
    return start if start.tzinfo else None  # a whole day has no hour to warn for


def meetings(now: datetime) -> None:
    for event in _events():
        start = _start(event)
        if start is None:
            continue
        minutes = (start - now).total_seconds() / 60
        if 0 < minutes <= MEETING_MIN:
            text = f"“{event['title']}” starts in {max(1, round(minutes))} minutes."
            if event.get("join_url"):
                text += " It has a link to join."
            _say("Coming up", text, f"{event.get('event_id')}:{start.isoformat()}")


# -- this PC -------------------------------------------------------------------


def disks(now: datetime) -> None:
    seen = set()
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype or "ro" in part.opts.split(","):
            continue
        try:
            use = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue  # an empty card reader, or a locked drive
        size = (use.total, use.free)
        if use.total < 20_000_000_000 or size in seen:
            continue
        seen.add(size)
        if use.percent >= DISK_PERCENT or use.free < DISK_FREE:
            week = f"{now:%G-%V}"  # once a week is enough to be told
            _say(
                "A disk is almost full",
                f"{part.mountpoint} has {use.free / 1e9:.1f} GB left of "
                f"{use.total / 1e9:.0f} GB.",
                f"disk:{part.mountpoint}:{week}",
            )


def battery(now: datetime) -> None:
    read = getattr(psutil, "sensors_battery", lambda: None)
    found = read()
    if found and not found.power_plugged and found.percent <= BATTERY:
        _say(
            "Battery low",
            f"{found.percent:.0f} percent left, and no charger is connected.",
            f"battery:{now:%Y-%m-%d:%H}",
        )


# -- apps that Ultron runs for the user ----------------------------------------


def apps(store: ProjectStore | None = None) -> None:
    """An app that answered on a port and doesn't any more. A watcher can stay alive
    after its program crashed, so the port counts, not the process."""
    store = store or default_store()
    busy = {a["project_id"] for a in store.rows(
        "assignments", "state IN (?,?)", assign.OPEN)}  # fmt: skip
    for run in store.rows(
        "runs", "kind='dev' AND created>?", (time.time() - 14 * 86400,)
    ):
        key = f"app-up:{run['id']}"
        known = store.meta(key) or ""
        if known == "told" or run["state"] == commands.STOPPED:
            continue
        run = commands.refresh(run, store)
        ports = assign.ports_of(run) if run["state"] in commands.LIVE else []
        if ports:
            if known != str(ports[0]):
                store.meta(key, str(ports[0]))
            continue
        if not known or run["project_id"] in busy:
            continue  # it never answered, or it is being repaired right now
        if run["state"] in commands.LIVE and not known.startswith("gone:"):
            store.meta(key, f"gone:{known}")  # a restart takes a moment: look again
            continue
        store.meta(key, "told")
        if run["state"] == commands.STOPPED:
            continue
        project = store.get("projects", run["project_id"])
        name = project["name"] if project else "An app"
        if run["state"] == commands.LOST:
            notify.alert(
                "heads_up", f"{name} isn't running",
                f"{name} isn't running any more. It ended without an error of its own, "
                "most likely when Ultron or your PC was closed. Ask me to start it "
                "when you need it.",
                project_id=run["project_id"], dedupe=f"{run['id']}:down", store=store,
            )  # fmt: skip
            continue
        notify.alert(
            "heads_up", f"{name} went down",
            f"{name} no longer answers on port {known.removeprefix('gone:')}. Say find "
            "the error and fix it, and I'll look into it.",
            project_id=run["project_id"], dedupe=f"{run['id']}:down", store=store,
        )  # fmt: skip


# -- the evening ---------------------------------------------------------------


def day(now: datetime | None = None) -> dict[str, Any]:
    """Facts for the evening wrap-up: what was done, what is open, what comes first."""
    from ultron.server import assistant_tools

    now = now or datetime.now().astimezone()
    store = default_store()
    since = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if now.hour < 5:
        since -= 86400  # after midnight it is still the same evening
    commits = [
        f"{p['name']}: {line[:160]}"
        for p in registry.projects(store)[:12]
        for line in git.try_git(
            Path(p["path"]), "log", "-5", f"--since=@{int(since)}", "--format=%s"
        ).splitlines()
    ]
    found: dict[str, Any] = {
        "date": f"{now:%A %d %B}",
        "done_today": [
            a["text"] for a in notify.recent(40, store)
            if a["ts"] > since
            and a["kind"] in ("task_completed", "project_completed", "milestone")
        ][:10],
        "commits_today": commits[-10:],
        "waiting_for_the_user": [
            assign.words(a, store)
            for a in store.rows("assignments", "state=?", (assign.BLOCKED,),
                                "ORDER BY updated DESC LIMIT 5")
        ],
        "still_going_on": [
            *(assign.words(a, store) for a in store.rows(
                "assignments", "state IN (?,?)", assign.OPEN)),
            *(manage.words(j, store) for j in manage.open_jobs(store)),
        ],
    }  # fmt: skip
    try:
        found["tomorrow"] = [
            {"title": e["title"], "when": e.get("when") or e.get("start")}
            for e in assistant_tools.calendar_events("tomorrow", max_age=300)[:5]
        ]
    except Exception as exc:
        found["tomorrow"] = f"unavailable ({exc})"
    try:
        found["reminders"] = assistant_tools.run("list_reminders", {}, "")["reminders"][
            :8
        ]
    except Exception as exc:
        found["reminders"] = f"unavailable ({exc})"
    return found


def worth_telling(found: dict[str, Any]) -> bool:
    """An evening with nothing done and nothing ahead stays quiet."""
    return any(
        isinstance(found.get(k), list) and found[k]
        for k in ("done_today", "commits_today", "waiting_for_the_user",
                  "still_going_on", "tomorrow")
    )  # fmt: skip


def evening_due(now: datetime, at: str, idle: float | None, told: str | None) -> bool:
    """Once each evening, when the user is at the PC. Never to an empty room."""
    if not at or f"{now:%H:%M}" < at or told == f"{now:%Y-%m-%d}":
        return False
    return idle is not None and idle < 120 and not notify.quiet_now(now.hour)


__all__ = [
    "apps",
    "battery",
    "day",
    "disks",
    "evening_due",
    "look",
    "meetings",
    "worth_telling",
]
