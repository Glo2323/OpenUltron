"""Give a coding agent a tracked task, check the result, and bring it home.

A delegation is one task in the existing autonomy queue: a separate worker
process runs it, it survives a closed window, and it only completes when
Ultron's own checks pass. Work that changes files happens on a branch in a
separate copy (a Git worktree), so two agents never edit the same files and the
user's project stays as it is until they say "merge".
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from ultron.autonomy import processes
from ultron.autonomy.claude_executor import session_id_for
from ultron.autonomy.models import Task, TaskState
from ultron.autonomy.project_worker import default_controller
from ultron.autonomy.task_manager import TaskManager
from ultron.core.paths import get_data_dir
from ultron.projects import agents, commands, files, git, policy
from ultron.projects.git import GitError
from ultron.projects.store import ProjectStore, default_store, new_id

NOT_STARTED, QUEUED, RUNNING = "Not started", "Queued", "Running"
BLOCKED, COMPLETED, VERIFIED = "Blocked", "Completed", "Verified"
FAILED, UNKNOWN, CANCELLED = "Failed", "Unknown", "Cancelled"
OPEN = (NOT_STARTED, QUEUED, RUNNING, BLOCKED, UNKNOWN)
MAX_WORKERS = 3
LINKED = ("node_modules", ".venv", "venv")  # too big to copy: shared with the original


class DelegationError(ValueError):
    """Work that can't be handed over or taken back. The text is for the user."""


# -- starting ----------------------------------------------------------------------


def isolated(project: dict[str, Any]) -> bool:
    """Whether an agent can get its own copy: a repository with a commit."""
    folder = Path(project["path"])
    return git.is_repo(folder) and bool(git.head(folder))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:32].strip("-") or "task"


def _link(source: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi  # a junction needs no administrator rights

        _winapi.CreateJunction(str(source), str(target))
    else:
        target.symlink_to(source, target_is_directory=True)


def make_copy(folder: Path, name: str, branch: str, onto: str = "") -> Path:
    """A working copy of the project. Without *branch* it is only to look at."""
    target = get_data_dir() / "worktrees" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    git.git(
        folder, "worktree", "add", *(["-b", branch] if branch else ["--detach"]),
        str(target), onto or "HEAD",
        timeout=300,
    )  # fmt: skip
    for item in LINKED:
        if (folder / item).is_dir() and not (target / item).exists():
            try:
                _link((folder / item).resolve(), target / item)
            except OSError:
                pass  # the tests then say what is missing
    return target


REVIEW_FORMAT = (
    "Only read; change nothing. Finish with one JSON object in a ```json block:\n"
    '{"summary": "two sentences", "findings": [{"file": "path from the project '
    'folder", "line": 12, "severity": "high|medium|low", "problem": "...", '
    '"fix": "..."}]}\n'
    "Name only files you have read. An empty list is a good answer when there is "
    "nothing to report."
)


def start(
    project: dict[str, Any],
    agent: str,
    kind: str,
    request: str,
    *,
    title: str = "",
    next_agent: str = "",
    next_request: str = "",
    parent_id: str = "",
    onto: str = "",
    store: ProjectStore | None = None,
) -> dict[str, Any]:
    """Create the task and start its worker. *kind* is ``review`` or ``build``.
    *onto* is a commit to go on from, instead of what the project has now."""
    store = store or default_store()
    policy.require(agents.PERMISSION[agent])
    if kind not in ("review", "build"):
        raise DelegationError("A task is a review or a build.")
    request = request.strip()
    if not request:
        raise DelegationError(f"Say what {agents.NAMES[agent]} should do.")
    if len(request) > 6000:
        raise DelegationError("That task is too long. Keep it under 6,000 characters.")
    ready = agents.check(agent)
    if not ready["ready"]:
        raise DelegationError(f"{agents.NAMES[agent]} can't take it: {ready['why']}")
    folder = Path(project["path"])
    if not folder.is_dir():
        raise DelegationError(f"{project['name']}'s folder is gone: {folder}.")
    if not policy.is_approved(folder):
        raise DelegationError(f"{folder} is no longer in a folder you approved.")

    delegation_id = new_id("d")
    title = (title or request.splitlines()[0])[:100]
    own_copy = isolated(project) and (kind == "build" or agent == "local" or bool(onto))
    if agent == "local" and not own_copy:
        # Its file tool can write, so without a copy a "review" could change files.
        raise DelegationError(
            "The local model only works in a separate copy, and that needs the "
            "project to be in Git with a first commit."
        )
    if kind == "build" and not own_copy:
        busy = [
            d
            for d in open_delegations(project["id"], store)
            if d["kind"] == "build" and not d["branch"]
        ]
        if busy:
            raise DelegationError(
                f"{agents.NAMES[busy[0]['agent']]} is already changing "
                f"{project['name']}, which isn't in Git. One at a time there."
            )
        files.backup(folder)
    workspace, branch, base = folder, "", onto or git.head(folder)
    if own_copy:
        name = f"{_slug(title)}-{delegation_id[-6:]}"
        branch = f"ultron/{name}"
        try:
            workspace = make_copy(folder, name, branch, onto)
        except GitError as exc:
            raise DelegationError(f"I couldn't make a separate copy: {exc}") from exc

    test = project["commands"].get("test")
    parts = [request]
    if kind == "review":
        parts.append(REVIEW_FORMAT)
    elif test:
        parts.append(
            "Run the project's tests before you finish, if you can.\n"
            f"Allowed command: {' '.join(test)}"
        )
    checks = ["review"] if kind == "review" else ["changes"]
    if kind == "build" and test:
        checks.append("tests")
    engine_agent, model = {
        "claude": (
            "claude_code/plan" if kind == "review" else "claude_code/build",
            "claude/default",
        ),
        "opencode": (
            "opencode/plan" if kind == "review" else "opencode/build",
            agents.opencode_model(store),
        ),
        "local": ("native_react", f"ollama/{ready['version']}"),
    }[agent]  # fmt: skip
    attempts = 2 if kind == "review" or own_copy else 1
    store.insert(
        "delegations",
        id=delegation_id,
        project_id=project["id"],
        agent=agent,
        kind=kind,
        title=title,
        request=request,
        parent_id=parent_id,
        workspace=str(workspace),
        branch=branch,
        base=base,
        fingerprint=git.fingerprint(workspace),
        next_agent=next_agent,
        next_request=next_request,
        created=time.time(),
        updated=time.time(),
    )
    controller = default_controller()
    try:
        manager = TaskManager(controller.memory)
        plan = manager.create_project(
            {
                "schema_version": 1,
                "objective": f"{project['name']}: {title}",
                "workspace": str(workspace),
                "model": model,
                "agent": engine_agent,
                "max_execution_calls": attempts + 3,  # leaves room for a retry
                "max_runtime_seconds": 7200,
                "tasks": [
                    {
                        "key": delegation_id,
                        "title": title,
                        "prompt": "\n\n".join(parts),
                        "retry_safe": attempts > 1,
                        "max_attempts": attempts,
                        "timeout_seconds": 3000,
                        "verification": [
                            [sys.executable, "-P", "-m", "ultron.projects.verify",
                             check, delegation_id, str(store.path)]
                            for check in checks
                        ],
                    }
                ],
            }
        )  # fmt: skip
        store.update("delegations", delegation_id, autonomy_id=plan.id)
        manager.authorize_project(plan.id)
    except Exception as exc:
        store.update("delegations", delegation_id, outcome=FAILED)
        raise DelegationError(f"I couldn't queue it: {exc}") from exc
    store.record(
        project["id"],
        "user",
        "delegated",
        f"Asked {agents.NAMES[agent]}: {title}",
        {"delegation": delegation_id, "branch": branch},
    )
    pump(store)
    return store.get("delegations", delegation_id) or {}


def pump(store: ProjectStore | None = None) -> int:
    """Start workers for queued tasks, a few at a time. Queued work also starts
    this way after a restart; interrupted work never does."""
    store = store or default_store()
    if policy.stopped():
        return 0
    waiting, busy = [], 0
    for d in open_delegations("", store):
        plan = default_controller().memory.get_project(d["autonomy_id"])
        if plan is None:
            continue
        if processes.alive(plan.worker_pid, plan.worker_started_at):
            busy += 1
        elif state(d)["state"] == QUEUED:
            waiting.append(d)
    started = 0
    for d in reversed(waiting):  # oldest first
        if busy + started >= MAX_WORKERS:
            break
        if policy.mode(agents.PERMISSION[d["agent"]]) == policy.DENY:
            continue
        result = default_controller().start(d["autonomy_id"], max_tasks=5)
        started += bool(result["ok"])
    return started


# -- state ------------------------------------------------------------------------


def task_of(delegation: dict[str, Any]) -> Task | None:
    if not delegation["autonomy_id"]:
        return None
    found = default_controller().memory.get_tasks(delegation["autonomy_id"])
    return found[0] if found else None


def state(delegation: dict[str, Any]) -> dict[str, str]:
    """Where a delegation really is, and why. Only a live, recorded process counts
    as running, and only passed checks count as completed."""

    def answer(value: str, why: str = "") -> dict[str, str]:
        return {"state": value, "why": " ".join(why.split())[:600]}

    if delegation["outcome"] in (CANCELLED, FAILED):
        return answer(delegation["outcome"], delegation["result"].get("why", ""))
    plan = (
        default_controller().memory.get_project(delegation["autonomy_id"])
        if delegation["autonomy_id"]
        else None
    )
    task = task_of(delegation)
    if plan is None or task is None:
        return answer(UNKNOWN, "Its task record is missing.")
    if plan.status == "draft":
        return answer(NOT_STARTED)
    if task.state == TaskState.COMPLETED:
        if not task.verified:
            return answer(UNKNOWN, "It says done, without passed checks.")
        tested = any("tests" in argv for argv in task.verification)
        if tested:
            return answer(VERIFIED, "The project's tests passed on this work.")
        if delegation["kind"] == "review":
            return answer(COMPLETED, "The answer arrived and could be read.")
        return answer(COMPLETED, "The files changed. There were no tests to run.")
    if plan.status == "stopped":
        other = delegation["result"].get("handed_to")
        why = f"{other} took it over." if other else "You cancelled it."
        return answer(CANCELLED, why)
    worker = processes.alive(plan.worker_pid, plan.worker_started_at)
    if task.state == TaskState.RUNNING:
        if not worker:
            return answer(UNKNOWN, "Its worker process is gone. I haven't confirmed "
                          "how far it got.")  # fmt: skip
        if processes.alive(task.executor_pid, task.executor_started_at):
            return answer(RUNNING, f"{agents.NAMES[delegation['agent']]} is working "
                          f"(process {task.executor_pid}).")  # fmt: skip
        return answer(RUNNING, f"{agents.NAMES[delegation['agent']]} has answered; "
                      "Ultron is checking the work.")  # fmt: skip
    if task.state in (TaskState.QUEUED, TaskState.PENDING):
        if plan.status == "paused":
            return answer(BLOCKED, "It is paused.")
        why = task.error if task.attempts else "It hasn't started yet."
        return answer(QUEUED, why)
    if task.state == TaskState.WAITING_APPROVAL:
        return answer(BLOCKED, task.error or "It is waiting for you.")
    return answer(FAILED, task.error)


def session_of(delegation: dict[str, Any]) -> str:
    """The agent's own conversation id, so the user can open it there."""
    task = task_of(delegation)
    if task is None:
        return ""
    if task.opencode_session:
        return task.opencode_session
    if delegation["agent"] == "claude" and task.state == TaskState.RUNNING:
        # The id was chosen before the attempt was counted.
        from dataclasses import replace

        return session_id_for(replace(task, attempts=max(0, task.attempts - 1)))
    return ""


def sessions_of(delegation: dict[str, Any]) -> list[str]:
    """Every conversation this task had: a new try can start a new one."""
    from dataclasses import replace

    task = task_of(delegation)
    found = [delegation["result"].get("session", ""), session_of(delegation)]
    if task is not None and delegation["agent"] == "claude":
        found = [
            session_id_for(replace(task, attempts=n)) for n in range(task.attempts + 1)
        ] + found
    return list(dict.fromkeys(s for s in found if s))


def open_delegations(
    project_id: str = "", store: ProjectStore | None = None
) -> list[dict[str, Any]]:
    """Newest first: everything that hasn't been settled."""
    where, params = "outcome=''", ()
    if project_id:
        where, params = f"{where} AND project_id=?", (project_id,)
    return (store or default_store()).rows(
        "delegations", where, params, "ORDER BY created DESC"
    )


# -- finishing --------------------------------------------------------------------


# Made to be shared: it shows which settings there are, without their values.
_TEMPLATE = re.compile(r"(?:^|/)\.env\.(?:example|sample|template|dist)$", re.I)


def staged(workspace: Path, base: str) -> list[str]:
    """Stage an agent's work and list its files, without links and secrets."""
    from ultron.security.file_policy import is_sensitive_file

    # Git skips what the project ignores, and fails when told to leave that out as well.
    ignored = git.try_git(workspace, "check-ignore", *LINKED).splitlines()
    linked = [f":(exclude,top){name}" for name in LINKED if name not in ignored]
    git.git(workspace, "add", "-A", "--", ".", *linked, *git.NOT_CACHES)
    names = git.git(workspace, "diff", "--cached", "--name-only", base).splitlines()
    # Judged by its place in the project: the copy itself is in Ultron's private folder,
    # so by their full path all files counted as secret, and the work was thrown away.
    top = Path(workspace.anchor)
    secret = [
        n for n in names if is_sensitive_file(top / n) and not _TEMPLATE.search(n)
    ]
    if secret:
        git.git(workspace, "reset", "-q", "--", *secret)
    return [n for n in names if n not in secret]


def _commit(d: dict[str, Any]) -> dict[str, Any]:
    folder = Path(d["workspace"])
    names = staged(folder, d["base"])
    if git.try_git(folder, "diff", "--cached", "--name-only"):
        git.git(
            folder, *git.identity(folder), "commit", "-q", "--no-verify",
            "-m", d["title"],
            "-m", f"Made by {agents.NAMES[d['agent']]} through Ultron ({d['id']}).",
        )  # fmt: skip
    return {
        "files": names[:200],
        "commit": git.head(folder)[:12],
        "changes": git.try_git(folder, "diff", "--shortstat", d["base"], "HEAD"),
    }


def settle(
    delegation: dict[str, Any], store: ProjectStore | None = None
) -> dict[str, Any] | None:
    """Record the end of a delegation once. None while it hasn't ended."""
    store = store or default_store()
    d = store.get("delegations", delegation["id"])
    if d is None or d["outcome"]:
        return None
    now = state(d)
    if now["state"] not in (COMPLETED, VERIFIED, FAILED, CANCELLED):
        return None
    task = task_of(d)
    result = {**d["result"], "why": now["why"]}
    if task is not None:
        result["said"] = task.result[-6000:]
        result["session"] = session_of(d)
        result["checks"] = [
            {
                "check": str(c["argv"][4]) if len(c.get("argv", [])) > 4 else "check",
                "passed": c.get("returncode") == 0,
                "output": str(c.get("stdout") or c.get("stderr") or "")[-600:],
            }
            for c in task.verification_result
        ]
    if now["state"] in (COMPLETED, VERIFIED) and d["kind"] == "build":
        try:
            if d["branch"]:
                result.update(_commit(d))
            elif task is not None:
                result["files"] = list(task.files_modified)[:200]
        except GitError as exc:
            result["why"] += f" I couldn't commit it on its branch: {exc}"
    changed = store.update_where(
        "delegations",
        "id=? AND outcome=''",
        (d["id"],),
        outcome=now["state"],
        result=result,
        updated=time.time(),
    )
    if not changed:
        return None  # somebody else was first
    name = agents.NAMES[d["agent"]]
    if result.get("said"):
        store.record(
            d["project_id"], "agent", "said", f"{name}: {result['said'][:500]}",
            {"delegation": d["id"], "session": result.get("session", "")},
        )  # fmt: skip
    store.record(
        d["project_id"], "check", now["state"].lower(),
        f"{d['title']}: {now['state']}. {now['why']}", {"delegation": d["id"]},
    )  # fmt: skip
    return store.get("delegations", d["id"])


def find(value: str = "", project_id: str = "", store: ProjectStore | None = None):
    """A delegation by id, or the newest one (of a project)."""
    store = store or default_store()
    if value:
        found = store.get("delegations", value)
        if found is None:
            raise DelegationError(f"I don't know a task {value}.")
        return found
    where, params = ("project_id=?", (project_id,)) if project_id else ("1", ())
    rows = store.rows("delegations", where, params, "ORDER BY created DESC LIMIT 1")
    if not rows:
        raise DelegationError("No work has been given to an agent yet.")
    return rows[0]


def cancel(d: dict[str, Any], store: ProjectStore | None = None) -> dict[str, str]:
    """End it now, together with the agent's process."""
    store = store or default_store()
    if d["outcome"]:
        raise DelegationError(f"“{d['title']}” already ended: {d['outcome']}.")
    result = default_controller().cancel(d["autonomy_id"])
    if not result["ok"]:
        raise DelegationError(result["message"])
    # Its checks run apart from the worker.
    for run in commands.live_runs(store, d["project_id"]):
        if run["note"] == f"for {d['id']}":
            commands.stop(run, store)
    settle(d, store)
    return state(d)


def retry(d: dict[str, Any], store: ProjectStore | None = None) -> None:
    """Go on with a task that is waiting for the user, or whose worker was lost."""
    store = store or default_store()
    policy.require(agents.PERMISSION[d["agent"]])
    if d["outcome"]:
        raise DelegationError(
            f"“{d['title']}” already ended: {d['outcome']}. Give it as a new task."
        )
    controller = default_controller()
    memory = controller.memory
    memory.recover_interrupted_tasks(d["autonomy_id"])
    task = task_of(d)
    plan = memory.get_project(d["autonomy_id"])
    if task is None or plan is None:
        raise DelegationError("Its task record is missing.")
    if plan.status == "paused":
        TaskManager(memory).resume(plan.id)
    if task.state == TaskState.WAITING_APPROVAL:
        memory.approve_task(plan.id, task.id)
    result = controller.start(plan.id, max_tasks=5)
    if not result["ok"]:
        raise DelegationError(result["message"])


# -- reviews and handing on --------------------------------------------------------


def parse_review(text: str) -> dict[str, Any] | None:
    """The findings in an agent's answer, or None when there are none to read."""
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    first, last = text.find("{"), text.rfind("}")
    if first >= 0:
        blocks.append(text[first : last + 1])
    for block in reversed(blocks[:20]):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        found = data.get("findings") if isinstance(data, dict) else None
        if not isinstance(found, list):
            continue
        findings = []
        for f in found[:50]:
            if not isinstance(f, dict) or not f.get("problem"):
                continue
            line = f.get("line")
            severity = str(f.get("severity") or "").lower()
            findings.append(
                {
                    "file": str(f.get("file") or "")[:300],
                    "line": line if isinstance(line, int) and line > 0 else None,
                    "severity": severity if severity in ("high", "medium", "low")
                    else "medium",
                    "problem": str(f["problem"])[:3000],
                    "fix": str(f.get("fix") or "")[:1500],
                }
            )  # fmt: skip
        return {"summary": str(data.get("summary") or "")[:1000], "findings": findings}
    return None


def locate_findings(folder: Path, findings: list[dict[str, Any]]) -> None:
    """Mark which findings point at a place that exists. It says nothing about
    whether the agent is right."""
    root = folder.resolve()
    for f in findings:
        path = (root / f["file"]).resolve() if f["file"] else root
        f["located"] = path.is_file() and path.is_relative_to(root)
        if f["located"] and f["line"]:
            with path.open("rb") as handle:
                f["located"] = sum(1 for _ in handle) >= f["line"]


def hand_on(
    d: dict[str, Any],
    picks: list[int] | None = None,
    agent: str = "",
    store: ProjectStore | None = None,
) -> dict[str, Any]:
    """Give the findings the user approved to an agent that implements them."""
    store = store or default_store()
    findings = d["result"].get("findings") or []
    if d["kind"] != "review" or d["outcome"] != COMPLETED:
        raise DelegationError("That isn't a finished review.")
    if not findings:
        raise DelegationError("The review found nothing to implement.")
    chosen = [f for n, f in enumerate(findings, 1) if not picks or n in picks]
    if not chosen or (picks and len(chosen) != len(set(picks))):
        raise DelegationError(f"The review has findings 1 to {len(findings)}.")
    agent = agent or d["next_agent"] or "opencode"
    lines = [
        f"{n}. {f['file']}{':' + str(f['line']) if f['line'] else ''}: {f['problem']}"
        + (f" Suggested: {f['fix']}" if f["fix"] else "")
        for n, f in enumerate(chosen, 1)
    ]
    request = (
        (d["next_request"] or "Implement these improvements, which the user approved.")
        + f"\nThey come from a review by {agents.NAMES[d['agent']]}. Check each one "
        "against the code first; skip one that is wrong and say why. Change nothing "
        "else.\n\n" + "\n".join(lines)
    )
    project = store.get("projects", d["project_id"])
    if project is None:
        raise DelegationError("Its project is no longer registered.")
    return start(
        project, agent, "build", request[:6000],
        title=f"Implement {len(chosen)} finding{'s' * (len(chosen) != 1)}: "
        f"{d['title']}",
        parent_id=d["id"], store=store,
    )  # fmt: skip


# -- bringing work home --------------------------------------------------------------


def overlaps(d: dict[str, Any], store: ProjectStore | None = None) -> dict[str, list]:
    """Files this work shares with other unmerged work of the same project."""
    mine = set(d["result"].get("files") or [])
    found = {}
    for other in (store or default_store()).rows(
        "delegations",
        "project_id=? AND id<>? AND branch<>'' AND (parent_id='' OR parent_id<>?)",
        (d["project_id"], d["id"], d["parent_id"]),
    ):  # fmt: skip
        shared = mine & set(other["result"].get("files") or [])
        if shared and not other["result"].get("merged") and _has_copy(other):
            found[other["title"]] = sorted(shared)
    return found


def _has_copy(d: dict[str, Any]) -> bool:
    return bool(d["branch"]) and Path(d["workspace"]).is_dir()


def is_part(d: dict[str, Any]) -> bool:
    """One step of a job Ultron manages. Only its last branch holds the whole."""
    return d["parent_id"].startswith(("m_", "a_")) and not d["result"].get("final")


def merge(d: dict[str, Any], store: ProjectStore | None = None) -> str:
    """Bring finished work into the project's current branch, or change nothing."""
    store = store or default_store()
    policy.require("merge")
    if not d["branch"]:
        raise DelegationError("That work was done in the project itself.")
    if is_part(d):
        raise DelegationError(
            "That is one step of a job I'm managing. Wait for the end."
        )
    if d["outcome"] not in (COMPLETED, VERIFIED):
        raise DelegationError(f"“{d['title']}” isn't finished: {state(d)['state']}.")
    if d["result"].get("merged"):
        raise DelegationError(f"“{d['title']}” is already in your project.")
    project = store.get("projects", d["project_id"])
    if project is None:
        raise DelegationError("Its project is no longer registered.")
    folder = Path(project["path"])
    if git.unmerged(folder) or git.try_git(
        folder, "rev-parse", "-q", "--verify", "MERGE_HEAD"
    ):
        raise DelegationError("The project has an unfinished merge. Finish it first.")
    mine = set(git.changed_files(folder)) & set(d["result"].get("files") or [])
    if mine:
        raise DelegationError(
            "You have uncommitted changes in the same files: "
            f"{', '.join(sorted(mine)[:5])}. Commit them first."
        )
    before = git.head(folder)
    try:
        git.git(
            folder, *git.identity(folder), "merge", "--no-ff", "--no-verify",
            "-m", f"Merge {d['title']} ({agents.NAMES[d['agent']]})", d["branch"],
            timeout=300,
        )  # fmt: skip
    except GitError as exc:
        conflicts = git.unmerged(folder)
        if git.try_git(folder, "rev-parse", "-q", "--verify", "MERGE_HEAD"):
            git.git(folder, "merge", "--abort")
        if git.head(folder) != before:
            raise DelegationError(f"The merge ended halfway: {exc}") from exc
        if conflicts:
            raise DelegationError(
                "It conflicts with newer changes in "
                f"{', '.join(conflicts[:5])}. I left your project as it was."
            ) from exc
        raise DelegationError(f"Git refused, and nothing changed: {exc}") from exc
    result = {**d["result"], "merged": git.head(folder)[:12], "before": before[:12]}
    store.update("delegations", d["id"], result=result, updated=time.time())
    store.record(
        project["id"], "repository", "merged", f"Merged “{d['title']}”.",
        {"commit": result["merged"], "before": before},
    )  # fmt: skip
    return result["merged"]


def drop_copy(d: dict[str, Any], store: ProjectStore | None = None) -> None:
    """Remove the separate copy and its branch. Merged work stays in the project."""
    store = store or default_store()
    if not d["outcome"]:
        raise DelegationError("It is still going on. Cancel it first.")
    if not d["branch"]:
        raise DelegationError("That work has no separate copy.")
    project = store.get("projects", d["project_id"])
    original = Path(project["path"]) if project is not None else None
    remove_copy(Path(d["workspace"]), original)
    if original is not None:
        git.try_git(original, "branch", "-D", d["branch"])
    store.update("delegations", d["id"], result={**d["result"], "dropped": True})


def remove_copy(folder: Path, original: Path | None) -> None:
    """Delete a copy made by ``make_copy``, and never what it shares."""
    root = (get_data_dir() / "worktrees").resolve()
    if folder.resolve() == root or not folder.resolve().is_relative_to(root):
        raise DelegationError("That work has no separate copy.")
    for item in LINKED:  # the shared folders first, so only the links go
        link = folder / item
        if files.is_link(link):
            os.rmdir(link) if os.name == "nt" else link.unlink()
        if files.is_link(link):  # going on would delete the original's files
            raise DelegationError(f"I couldn't detach {link}, so I left the copy.")
    if original is not None:
        git.try_git(original, "worktree", "remove", "--force", str(folder))
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    if original is not None:
        git.try_git(original, "worktree", "prune")


def stop_everything(why: str = "", store: ProjectStore | None = None) -> dict[str, int]:
    """The emergency stop: nothing new starts, and what Ultron started ends."""
    store = store or default_store()
    policy.set_stopped(True, why)
    ended = {"commands": 0, "agents": 0}
    for run in commands.live_runs(store):
        commands.stop(run, store)
        ended["commands"] += 1
    controller = default_controller()
    for plan in controller.memory.list_projects():
        if processes.alive(plan.worker_pid, plan.worker_started_at):
            controller.cancel(plan.id)
            ended["agents"] += 1
    for d in open_delegations("", store):
        settle(d, store)
    return ended


__all__ = [
    "DelegationError",
    "cancel",
    "drop_copy",
    "find",
    "hand_on",
    "isolated",
    "locate_findings",
    "merge",
    "open_delegations",
    "overlaps",
    "parse_review",
    "pump",
    "retry",
    "session_of",
    "sessions_of",
    "settle",
    "staged",
    "start",
    "state",
    "stop_everything",
    "task_of",
]
