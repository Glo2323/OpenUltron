"""Watches the user's projects while Ultron runs, and tells what matters.

One thread, one short round every few seconds. It reads records and processes;
it never repeats work whose outcome is unknown.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from ultron.autonomy.project_worker import default_controller
from ultron.projects import (
    agents,
    assign,
    commands,
    delegate,
    elsewhere,
    git,
    github,
    manage,
    notify,
    registry,
    secrets,
)
from ultron.projects.store import ProjectStore, default_store

logger = logging.getLogger(__name__)
TICK_S = 4.0
REPO_EVERY_S = 30.0


def _in_short(said: str, most: int = 260) -> str:
    """The first sentences of an agent's own report, without code or passwords."""
    text = re.sub(r"```.*?(?:```|$)", " ", said, flags=re.S)
    text = secrets.hide(" ".join(re.sub(r"[*#`|]+", " ", text).split()))
    if len(text) <= most:
        return text
    cut = text[:most]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind(": "))
    return cut[: end + 1] if end > 30 else f"{cut.rsplit(' ', 1)[0]}…"


class Monitor:
    def __init__(self, store: ProjectStore | None = None) -> None:
        self._store = store
        self._repos_at = 0.0

    @property
    def store(self) -> ProjectStore:
        return self._store or default_store()

    def tick(self) -> None:
        """One round. A part that fails must not silence the others."""
        parts = [
            self.delegations, self.jobs, self.assignments, self.runs, self.plans,
            notify.requeue,
        ]  # fmt: skip
        if time.time() - self._repos_at >= REPO_EVERY_S:
            self._repos_at = time.time()
            parts += [self.repositories, self.sessions, self.github]
        for part in parts:
            try:
                part()
            except Exception:
                logger.warning(
                    "Project monitor: %s failed", part.__name__, exc_info=True
                )

    # -- agents -------------------------------------------------------------------

    def delegations(self) -> None:
        store = self.store
        for d in delegate.open_delegations("", store):
            done = delegate.settle(d, store)
            if done:
                self._ended(done)
                continue
            now = delegate.state(d)
            if d["parent_id"].startswith("a_"):
                continue  # the assignment itself finds another way, or asks
            if now["state"] in (delegate.BLOCKED, delegate.UNKNOWN):
                lost = now["state"] == delegate.UNKNOWN
                notify.alert(
                    "agent_disconnected" if lost else "project_blocked",
                    f"{agents.NAMES[d['agent']]} needs you" if not lost
                    else f"{agents.NAMES[d['agent']]}'s task lost its worker",
                    f"{self._name(d)}, “{d['title']}”: {now['why']}",
                    project_id=d["project_id"],
                    dedupe=f"{d['id']}:{now['state']}:{now['why'][:80]}",
                    evidence={"delegation": d["id"]}, store=store,
                )  # fmt: skip
        delegate.pump(store)

    def jobs(self) -> None:
        manage.tick(self.store)

    def assignments(self) -> None:
        assign.tick(self.store)

    def github(self) -> None:
        github.look_at_all(self.store)
        elsewhere.look_soon(self.store)

    def _name(self, d: dict[str, Any]) -> str:
        project = self.store.get("projects", d["project_id"])
        return project["name"] if project else "A project"

    def _ended(self, d: dict[str, Any]) -> None:
        agent, name = agents.NAMES[d["agent"]], self._name(d)
        result, outcome = d["result"], d["outcome"]
        if outcome == delegate.CANCELLED:
            return  # the user did that
        if d["parent_id"].startswith(("m_", "a_")):
            return  # a step of a bigger job, which reports as a whole
        kind, title = "task_completed", f"{agent} finished"
        if outcome == delegate.FAILED:
            tested = any(c["check"] == "tests" for c in result.get("checks", []))
            kind = "tests_failed" if tested else "task_failed"
            title = f"{agent} didn't succeed"
            text = f"{name}, “{d['title']}” failed my checks: {result['why'][:240]}"
        elif d["kind"] == "review":
            count = len(result.get("findings", []))
            text = f"{agent} looked at {name}"
            text += f": {count} finding(s)." if count else " and found no fault."
            if result.get("summary"):
                text += f" It says: {result['summary'][:200]}"
            if count and d["next_agent"]:
                kind, title = "approval_required", "Choose what to implement"
                text += (
                    " Tell me which ones to give to "
                    f"{agents.NAMES[d['next_agent']]}, or say implement all."
                )
        else:
            text = (
                f"{agent} finished “{d['title']}” in {name}. "
                f"{len(result.get('files', []))} file(s) changed. {result['why']}"
            )
            if said := _in_short(result.get("said", "")):
                text += f" {agent} says: {said}"
            if d["branch"]:
                text += " It's on its own branch; say merge it when you want it."
        notify.alert(
            kind, title, text, project_id=d["project_id"], dedupe=f"{d['id']}:ended",
            evidence={"delegation": d["id"]}, store=self.store,
        )  # fmt: skip
        if (
            outcome != delegate.FAILED
            and kind != "approval_required"
            and not delegate.open_delegations(d["project_id"], self.store)
            and len(self.store.rows("delegations", "project_id=?", (d["project_id"],)))
            > 1
        ):
            notify.alert(
                "project_completed", f"{name}: nothing left to do",
                f"All the tasks I was given for {name} have ended.",
                project_id=d["project_id"], dedupe=f"{d['id']}:all", store=self.store,
            )  # fmt: skip

    # -- commands -----------------------------------------------------------------

    def runs(self) -> None:
        store = self.store
        for run in store.rows("runs", "announced=0"):
            run = commands.refresh(run, store)
            if run["state"] in commands.LIVE:
                continue
            if not store.update_where(
                "runs", "id=? AND announced=0", (run["id"],), announced=1
            ):
                continue
            project = store.get("projects", run["project_id"])
            name = project["name"] if project else "your PC"
            if project:
                store.record(
                    project["id"], "check" if run["kind"] != "command" else "process",
                    run["kind"], f"{run['kind']}: {run['state']}",
                    {"run": run["id"], "returncode": run["returncode"]},
                )  # fmt: skip
            if (
                run["note"].startswith(("for d_", "for a_"))
                or run["state"] == commands.STOPPED
            ):
                continue  # part of an agent's task, or ended by the user
            passed = run["state"] == commands.PASSED
            what = " ".join([commands.program(run["argv"]), *run["argv"][1:]])[:80]
            kind = "command_ended"
            if run["kind"] == "publish":
                kind = "deployment_completed" if passed else "task_failed"
            elif not passed and run["kind"] in ("test", "build"):
                kind = (
                    f"{run['kind']}s_failed"
                    if run["kind"] == "test"
                    else "build_failed"
                )
            took = (run["ended"] or 0) - (run["started"] or run["created"])
            if passed and took < 20 and run["kind"] != "publish":
                continue  # the answer to the request itself already said it
            outcome = {
                commands.PASSED: "ended well",
                commands.LOST: "lost its supervisor, so I don't know how it ended",
                commands.TIMED_OUT: "was stopped because it took too long",
            }.get(run["state"], f"failed with code {run['returncode']}")
            notify.alert(
                kind, f"{name}: {run['kind']} {'done' if passed else 'needs a look'}",
                f"In {name}, “{what}” {outcome}.", project_id=run["project_id"],
                dedupe=f"{run['id']}:ended", evidence={"run": run["id"]}, store=store,
            )  # fmt: skip

    # -- plans that were imported by hand -------------------------------------------

    def plans(self) -> None:
        store = self.store
        mine = {d["autonomy_id"] for d in store.rows("delegations")}
        for plan in default_controller().memory.list_projects():
            if plan.id in mine:
                continue
            key = f"plan:{plan.id}"
            before = store.meta(key)
            if before == plan.status:
                continue
            store.meta(key, plan.status)
            if before is None or plan.status not in ("completed", "blocked"):
                continue  # first seen, or changed by the user
            done = plan.status == "completed"
            notify.alert(
                "project_completed" if done else "project_blocked",
                "A project plan is done" if done else "A project plan is stuck",
                f"“{plan.objective[:120]}” is {plan.status}.",
                dedupe=f"{key}:{plan.status}:{plan.updated_at}", store=store,
            )  # fmt: skip

    # -- the user's own work ----------------------------------------------------------

    def repositories(self) -> None:
        store = self.store
        for project in registry.projects(store):
            folder = Path(project["path"])
            if not project["watch"]:
                continue
            if not folder.is_dir():
                notify.alert(
                    "critical_error",
                    f"{project['name']}'s folder is gone",
                    f"I can't find {project['name']} at {folder} any more.",
                    project_id=project["id"],
                    dedupe=f"{project['id']}:gone",
                    store=store,
                )
                continue
            if not git.is_repo(folder):
                continue
            head = git.head(folder)
            branch = git.try_git(folder, "branch", "--show-current")
            if head and head != project["head"]:
                new = git.try_git(
                    folder, "log", "-5", "--format=%h %s",
                    f"{project['head']}..{head}" if project["head"] else head,
                )  # fmt: skip
                store.record(
                    project["id"], "repository", "commit",
                    f"On {branch or 'no branch'}: " + "; ".join(new.splitlines()),
                    {"from": project["head"][:12], "to": head[:12]},
                )  # fmt: skip
            if head != project["head"] or branch != project["branch"]:
                store.update("projects", project["id"], head=head, branch=branch)

    def sessions(self) -> None:
        """Claude sessions the user asked to hear about."""
        store = self.store
        for project in registry.projects(store):
            key = f"watch-claude:{project['id']}"
            if store.meta(key) not in ("on", "open"):
                continue
            found = agents.claude_sessions(Path(project["path"]))
            if not found["asked"]:
                continue
            if found["live"]:
                store.meta(key, "open")
            elif store.meta(key) == "open":
                store.meta(key, "off")
                repo = git.facts(Path(project["path"]))
                changed = repo.get("changed_count", 0)
                notify.alert(
                    "agent_disconnected",
                    f"Claude's session in {project['name']} ended",
                    f"Claude Code has no session open in {project['name']} now. "
                    f"I see {changed} uncommitted file(s). Whether the work is done "
                    "I can't tell from that; ask me to run the tests.",
                    project_id=project["id"], dedupe=f"{key}:{int(time.time())}",
                    store=store,
                )  # fmt: skip


_STARTED = threading.Event()


def start() -> None:
    """Begin watching, once per process."""
    if _STARTED.is_set():
        return
    _STARTED.set()

    def loop() -> None:
        monitor = Monitor()
        while True:
            monitor.tick()
            time.sleep(TICK_S)

    threading.Thread(target=loop, daemon=True, name="ultron-projects").start()


__all__ = ["Monitor", "start"]
