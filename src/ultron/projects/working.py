"""What Ultron is busy with after his answer, in one short line for the status.

The Ultron window asks every few seconds, so this only reads records and asks whether
the recorded processes live: no process list, no Git.
"""

from __future__ import annotations

import time
from typing import Any

from ultron.projects import assign, commands, delegate, manage
from ultron.projects.store import ProjectStore, default_store

WORKING, NEEDS_YOU, WAITING = "working", "needs_you", "waiting"
_FIRST = (WORKING, NEEDS_YOU, WAITING)
ASKS_FOR_S = 2 * 3600.0  # so long the status keeps saying that he needs you


def _assignments(store: ProjectStore) -> list[tuple[str, str, str]]:
    found = []
    newest: dict[str, dict[str, Any]] = {}
    for a in store.rows(
        "assignments", "state<>?", (assign.GRANTED,), "ORDER BY created"
    ):
        newest[a["project_id"]] = a
    for a in newest.values():
        data = a["data"]
        if a["state"] == assign.WORKING:
            state, doing = WORKING, "checking the project"
            if data.get("task"):
                agent = store.get("delegations", data["task"])
                fixing = "a coding agent is fixing what I found"
                state, doing = _of_agent(agent, fixing) or (state, doing)
            elif data.get("run"):
                run = store.get("runs", data["run"])
                if run and run["state"] in commands.LIVE:
                    doing = f"running {assign._CHECKS[data['kind']]}"
            found.append((state, a["project_id"], doing))
        elif a["state"] == assign.WAITING:
            until = time.localtime(data.get("until") or 0)
            at = time.strftime("%I:%M %p", until).lstrip("0")
            found.append((WAITING, a["project_id"], f"I try again at {at}"))
        elif a["state"] == assign.BLOCKED and time.time() - a["updated"] < ASKS_FOR_S:
            need = data.get("need") or "I can't go on without you"
            found.append((NEEDS_YOU, a["project_id"], need))
    return found


def _of_agent(d: dict[str, Any] | None, doing: str) -> tuple[str, str] | None:
    """An agent counts as working only while its recorded process is alive."""
    if d is None:
        return None
    now = delegate.state(d)
    if now["state"] == delegate.RUNNING:
        return WORKING, doing
    if now["state"] == delegate.BLOCKED:
        return NEEDS_YOU, now["why"] or "it is waiting for you"
    if now["state"] in (delegate.QUEUED, delegate.NOT_STARTED):
        why = now["why"] or "it hasn't started yet"
        # After a failed check that is the checker's raw output.
        return WAITING, why if len(why) < 80 else f"trying once more, {doing}"
    return None


def _jobs(store: ProjectStore) -> list[tuple[str, str, str]]:
    found = []
    for job in manage.open_jobs(store):
        if job["state"] == manage.PLANNING:
            doing = f"{manage.name_of(job, store)} is making the plan"
        elif job["state"] == manage.CHECKING:
            name = manage.name_of(job, store)
            doing = f"a fresh {name} session compares the result with the goal"
        else:
            doing = f"step {job['at'] + 1} of {len(job['steps'])}"
            if job["at"] < len(job["steps"]):
                doing += f", {job['steps'][job['at']]['title']}"
        agent = store.get("delegations", job["task"]) if job["task"] else None
        # Between two steps no agent runs, and Ultron himself moves the job on.
        if agent and delegate.state(agent)["state"] == delegate.UNKNOWN:
            continue
        now = _of_agent(agent, doing) or (WORKING, doing)
        found.append((now[0], job["project_id"], now[1]))
    return found


def _agents(store: ProjectStore) -> list[tuple[str, str, str]]:
    found = []
    for d in delegate.open_delegations("", store):
        if delegate.is_part(d):
            continue
        now = _of_agent(d, d["title"])
        if now:
            found.append((now[0], d["project_id"], now[1]))
    return found


def _others() -> list[tuple[str, str, str]]:
    """His own code changes and OpenCode, which keep their own records."""
    from ultron.server import opencode_bridge, self_dev

    own = self_dev.active_project()
    found = [(WORKING, "", own["title"])] if own and own["worker_alive"] else []
    return found + [
        (WORKING, "", item["title"]) for item in opencode_bridge.active_work_items()
    ]


def now(store: ProjectStore | None = None) -> dict[str, str] | None:
    """{"state": "working" | "needs_you" | "waiting", "text": ...}, or None."""
    from ultron.server.ultron_safety import redact

    store = store or default_store()
    found = [*_assignments(store), *_jobs(store), *_agents(store), *_others()]
    if not found:
        return None
    state, project_id, doing = min(found, key=lambda f: _FIRST.index(f[0]))
    project = store.get("projects", project_id) if project_id else None
    text = " ".join(redact(doing).split()).rstrip(".")
    if len(text) > 140:
        text = f"{text[:139].rstrip()}…"
    if project:
        text = f"{project['name']}: {text}"
    if len(found) > 1:
        text += f" (+{len(found) - 1} more)"
    return {"state": state, "text": text}


__all__ = ["NEEDS_YOU", "WAITING", "WORKING", "now"]
