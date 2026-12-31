"""What is really going on in a project, by kind of evidence.

Four things are never mixed: what an agent says, what the repository shows,
which processes are alive now, and what Ultron checked itself.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import psutil

from ultron.projects import (
    agents,
    assign,
    commands,
    delegate,
    git,
    github,
    manage,
    registry,
)
from ultron.projects.store import ProjectStore, default_store

# The state that says most about a project, first.
_ORDER = (
    delegate.RUNNING,
    delegate.BLOCKED,
    delegate.UNKNOWN,
    delegate.QUEUED,
    delegate.FAILED,
)
_CARD = (
    "id", "name", "path", "languages", "frameworks", "objective", "last_activity",
    "branch", "watch",
)  # fmt: skip


def ago(ts: float | None) -> str:
    if not ts:
        return "never"
    seconds = max(0, time.time() - ts)
    for size, name in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = int(seconds // size)
            return f"{n} {name}{'s' * (n != 1)} ago"
    return "just now"


def task_view(d: dict[str, Any], store: ProjectStore | None = None) -> dict[str, Any]:
    """A delegation for people: Ultron's finding apart from the agent's words."""
    now = delegate.state(d)
    task = delegate.task_of(d)
    result = d["result"]
    return {
        "id": d["id"], "project_id": d["project_id"], "agent": agents.NAMES[d["agent"]],
        "kind": d["kind"], "title": d["title"], "state": now["state"],
        "why": now["why"], "created": d["created"], "updated": d["updated"],
        "branch": d["branch"], "session": delegate.session_of(d),
        "attempts": task.attempts if task else 0,
        "agent_said": (result.get("said") or (task.result if task else ""))[-3000:],
        "checks": result.get("checks", []), "files": result.get("files", []),
        "changes": result.get("changes", ""), "summary": result.get("summary", ""),
        "findings": result.get("findings", []), "merged": result.get("merged", ""),
        "dropped": bool(result.get("dropped")), "next_agent": d["next_agent"],
        "parent_id": d["parent_id"],
        "can_merge": bool(
            d["branch"] and d["outcome"] in (delegate.COMPLETED, delegate.VERIFIED)
            and d["kind"] == "build" and not result.get("merged")
            and not result.get("dropped") and not delegate.is_part(d)
        ),
    }  # fmt: skip


def run_view(run: dict[str, Any], *, log: bool = False) -> dict[str, Any]:
    from ultron.server.ultron_safety import redact

    view = {
        k: run[k]
        for k in ("id", "project_id", "kind", "state", "pid", "returncode", "head",
                  "note", "created", "started", "ended")
    }  # fmt: skip
    view["command"] = redact(
        " ".join([commands.program(run["argv"]), *run["argv"][1:]])
    )
    if log:
        view["log"] = commands.output(run)
    return view


def last_check(
    project: dict[str, Any], kind: str, store: ProjectStore, now: str = ""
) -> dict[str, Any] | None:
    """The newest finished run of a kind in the project itself, not in an agent's
    copy. ``current`` tells whether the code is still what it saw."""
    rows = store.rows(
        "runs",
        "project_id=? AND kind=? AND cwd=? AND ended IS NOT NULL",
        (project["id"], kind, project["path"]),
        "ORDER BY created DESC LIMIT 1",
    )
    if not rows:
        return None
    seen = rows[0]["dirty"]
    return {
        **run_view(rows[0]),
        "current": bool(seen)
        and seen == (now or git.fingerprint(Path(project["path"]))),
    }


def state(project: dict[str, Any], store: ProjectStore) -> str:
    """One word for a project, from its tasks only. Tests are shown beside it."""
    rows = store.rows(
        "delegations",
        "project_id=?",
        (project["id"],),
        "ORDER BY created DESC LIMIT 20",
    )
    if not rows:
        return delegate.NOT_STARTED
    open_now = {delegate.state(d)["state"] for d in rows if not d["outcome"]}
    for value in _ORDER:
        if value in open_now:
            return value
    ended = [d["outcome"] for d in rows if d["outcome"] != delegate.CANCELLED]
    return ended[0] if ended else delegate.CANCELLED


def processes_in(folder: Path) -> list[dict[str, Any]]:
    """Programs that work in the folder now, whoever started them."""
    found = []
    me = psutil.Process().pid
    for process in psutil.process_iter(["pid", "name", "create_time"]):
        try:
            place = Path(process.cwd())
            if process.pid != me and place.is_relative_to(folder):
                found.append(
                    {
                        "pid": process.pid,
                        "name": process.info["name"],
                        "started": process.info["create_time"],
                        "ports": sorted(
                            {
                                c.laddr.port
                                for c in process.net_connections(kind="inet")
                                if c.status == psutil.CONN_LISTEN
                            }
                        ),
                    }
                )
        except (psutil.Error, OSError, ValueError):
            continue
    return found[:40]


def report(
    project: dict[str, Any],
    store: ProjectStore | None = None,
    *,
    sessions: bool = True,
) -> dict[str, Any]:
    """Everything known about one project, each fact under its kind of evidence."""
    store = store or default_store()
    folder = Path(project["path"])
    where = ("project_id=?", (project["id"],))
    tasks = [
        task_view(d, store)
        for d in store.rows("delegations", *where, "ORDER BY created DESC LIMIT 30")
    ]
    given = [
        assign.view(a, store)
        for a in store.rows(
            "assignments",
            "project_id=? AND state<>?",
            (project["id"], assign.GRANTED),
            "ORDER BY created DESC LIMIT 5",
        )
    ]
    if not folder.is_dir():
        return {
            "project": project, "missing": True, "state": delegate.UNKNOWN,
            "tasks": tasks, "repository": {"git": False}, "processes": [], "runs": [],
            "checks": {}, "claude": None, "github": None, "jobs": [],
            "blockers": ["Its folder is gone."],
            "assignments": given,
            "facts": registry.facts(project["id"], store=store),
            "activity": store.rows("activity", *where, "ORDER BY id DESC LIMIT 40"),
        }  # fmt: skip
    now = git.fingerprint(folder)
    checks = {k: last_check(project, k, store, now) for k in ("test", "build", "lint")}
    blockers = [
        f"{t['title']}: {t['why']}" for t in tasks
        if t["state"] in (delegate.BLOCKED, delegate.UNKNOWN)
    ] + [
        f["text"] for f in registry.facts(project["id"], store=store)
        if f["kind"] == "blocker"
    ]  # fmt: skip
    for kind, check in checks.items():
        if check and check["state"] != commands.PASSED and check["current"]:
            blockers.append(f"The last {kind} did not pass ({check['state']}).")
    return {
        "project": project,
        "missing": False,
        "state": state(project, store),
        "tasks": tasks,
        "repository": git.facts(folder),
        "processes": processes_in(folder),
        "runs": [run_view(r) for r in commands.live_runs(store, project["id"])],
        "checks": checks,
        "claude": agents.claude_sessions(folder) if sessions else None,
        "blockers": blockers,
        "github": github.known(project, store),
        "jobs": [
            manage.view(j, store)
            for j in store.rows("jobs", *where, "ORDER BY created DESC LIMIT 5")
        ],
        "assignments": given,
        "facts": registry.facts(project["id"], store=store),
        "activity": store.rows("activity", *where, "ORDER BY id DESC LIMIT 40"),
    }


def overview(store: ProjectStore | None = None) -> list[dict[str, Any]]:
    """Every project in a few words, for the dashboard."""
    store = store or default_store()
    found = []
    for project in registry.projects(store):
        folder = Path(project["path"])
        there = folder.is_dir()
        rows = store.rows("delegations", "project_id=?", (project["id"],))
        found.append(
            {
                **{k: project[k] for k in _CARD},
                "missing": not there,
                "state": state(project, store) if there else delegate.UNKNOWN,
                "open_tasks": sum(not d["outcome"] for d in rows),
                "done_tasks": sum(
                    d["outcome"] in (delegate.COMPLETED, delegate.VERIFIED)
                    for d in rows
                ),
                "failed_tasks": sum(d["outcome"] == delegate.FAILED for d in rows),
                "running": len(commands.live_runs(store, project["id"])),
                "test": last_check(project, "test", store) if there else None,
            }
        )
    return found


# -- in words ----------------------------------------------------------------------


def _check_words(kind: str, check: dict[str, Any] | None) -> str:
    name = {"test": "tests", "build": "build", "lint": "code check"}[kind]
    if check is None:
        return ""
    verb = (
        "passed" if check["state"] == commands.PASSED else f"ended as {check['state']}"
    )
    if check["state"] == commands.FAILED:
        verb = "failed"
    old = "" if check["current"] else ", but the code has changed since"
    return f"The last {name} {verb} {ago(check['ended'])}{old}."


def words(r: dict[str, Any], *, agent: str = "") -> str:
    """A report in sentences, that says where each fact comes from."""
    project = r["project"]
    if r["missing"]:
        return f"{project['name']}'s folder is gone: {project['path']}."
    lines = [f"{project['name']}."]
    if r["jobs"] and r["jobs"][0]["open"]:
        lines.append(f"I'm managing it. {r['jobs'][0]['say']}")
    tasks = [t for t in r["tasks"] if not agent or t["agent"] == agents.NAMES[agent]]
    shown = [t for t in tasks if t["state"] in delegate.OPEN][:4] or tasks[:2]
    for t in shown:
        line = f"{t['agent']}, “{t['title']}”: {t['state']}."
        if t["why"]:
            line += f" {t['why'].rstrip('.')}."
        if t["files"]:
            line += f" {len(t['files'])} file(s) changed on its own branch."
            line += " It's merged." if t["merged"] else " It isn't merged yet."
        if t["findings"]:
            line += f" It reports {len(t['findings'])} finding(s)."
        lines.append(line)
    if not shown:
        who = agents.NAMES.get(agent, "an agent")
        lines.append(f"I haven't given {who} any work here.")
    claude = r["claude"]
    if claude and agent in ("", "claude"):
        if claude["live"]:
            names = ", ".join(s["name"] or s["id"][:8] for s in claude["live"][:3])
            lines.append(
                f"Claude Code says {len(claude['live'])} session(s) are open here "
                f"({names}). I see what changes in the files, not how far they are."
            )
        elif agent:
            lines.append(
                "Claude Code has no session open here now."
                if claude["asked"]
                else f"I can't reach Claude's sessions: {claude['why']}"
            )
        if agent and claude["last_seen"]:
            lines.append(
                "Its last conversation here was written "
                f"{ago(claude['last_seen']['ts'])}."
            )
    repo = r["repository"]
    if repo["git"]:
        line = f"In the files: branch {repo['branch'] or 'none'}, "
        line += (
            f"{repo['changed_count']} uncommitted file(s)"
            if repo["changed_count"]
            else "nothing uncommitted"
        )
        if repo["commits"]:
            last = repo["commits"][0]
            line += f". Last commit {ago(last['ts'])}: “{last['text'][:80]}”"
        lines.append(line + ".")
    else:
        lines.append("It isn't in Git, so I can't see its history.")
    if r["github"] and r["github"]["pulls"]:
        lines.append(github.words(r["github"]))
    running = [f"{x['command'][:60]} (process {x['pid']})" for x in r["runs"]]
    ports = [
        f"{p['name']} on port {p['ports'][0]}" for p in r["processes"] if p["ports"]
    ]
    if running or ports:
        lines.append(f"Running now: {', '.join((running + ports)[:4])}.")
    checked = [_check_words(k, c) for k, c in r["checks"].items()]
    lines += [c for c in checked if c] or ["I haven't run its tests yet."]
    if r["blockers"]:
        lines.append(
            f"In the way: {'; '.join(b.rstrip('.') for b in r['blockers'][:3])}."
        )
    return " ".join(lines)


__all__ = [
    "ago",
    "overview",
    "processes_in",
    "report",
    "run_view",
    "state",
    "task_view",
    "words",
]
