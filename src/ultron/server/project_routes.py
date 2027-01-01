"""Routes for the Projects page. Each guards itself like the other Ultron routes.

A press of a button in the page is the user's yes, so these act at once; what
widens Ultron's rights (folders, permissions, ending the emergency stop) only
works on the PC itself, never from a phone.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ultron.projects import (
    agents,
    assign,
    commands,
    conversations,
    delegate,
    elsewhere,
    git,
    manage,
    notify,
    policy,
    registry,
    status,
)
from ultron.projects.store import default_store
from ultron.server import project_tools

project_router = APIRouter(prefix="/v1/ultron")


def _guard(request: Request, *, body: bool = False, local: bool = False) -> None:
    from ultron.server import ultron_brain

    ultron_brain._check(request, json_body=body)
    if local:
        ultron_brain._local_only(request)


@contextmanager
def _said() -> Iterator[None]:
    """What this package refuses becomes an answer the page can show."""
    try:
        yield
    except policy.Refused as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, git.GitError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _project(project_id: str) -> dict[str, Any]:
    found = default_store().get("projects", project_id)
    if found is None:
        raise HTTPException(status_code=404, detail="I don't know that project.")
    return found


def _run(run_id: str) -> dict[str, Any]:
    found = default_store().get("runs", run_id)
    if found is None:
        raise HTTPException(status_code=404, detail="I don't know that command.")
    return commands.refresh(found)


# -- projects ------------------------------------------------------------------------


@project_router.get("/projects")
def list_projects(request: Request) -> dict[str, Any]:
    _guard(request)
    store = default_store()
    return {
        "projects": status.overview(store),
        "tasks": [
            status.task_view(d, store)
            for d in store.rows("delegations", tail="ORDER BY created DESC LIMIT 20")
        ],
        "runs": [status.run_view(r) for r in commands.live_runs(store)],
        "folders": [str(f) for f in policy.folders()],
        "found": registry.discover(store=store),
        "stopped": policy.stopped(),
        "alerts": notify.recent(30, store),
        "elsewhere": {**elsewhere.setup(store), "note": elsewhere.known(store)},
    }


class _Add(BaseModel):
    folder: str
    name: str = ""


@project_router.post("/projects")
def add_project(body: _Add, request: Request) -> dict[str, Any]:
    _guard(request, body=True, local=not policy.is_approved(Path(body.folder)))
    with _said():
        said = project_tools.execute("add", {"folder": body.folder, "name": body.name})
    return {"say": said}


@project_router.get("/projects/{project_id}")
def one_project(project_id: str, request: Request) -> dict[str, Any]:
    _guard(request)
    project = _project(project_id)
    report = status.report(project)
    return {**report, "say": status.words(report)}


@project_router.get("/projects/{project_id}/conversation")
def conversation(project_id: str, request: Request) -> dict[str, Any]:
    """What the user and Claude Code last said to each other. Only on this PC."""
    _guard(request, local=True)
    with _said():
        policy.require("files_read")
        return conversations.recent(Path(_project(project_id)["path"]))


@project_router.delete("/projects/{project_id}")
def forget_project(project_id: str, request: Request) -> dict[str, Any]:
    """Forget what is stored. The project's files stay."""
    _guard(request, local=True)
    project = _project(project_id)
    if (
        delegate.open_delegations(project_id)
        or commands.live_runs(None, project_id)
        or any(j["project_id"] == project_id for j in manage.open_jobs())
        or ((a := assign.latest(project_id)) and a["state"] in assign.OPEN)
    ):
        raise HTTPException(status_code=409, detail="Cancel what is going on first.")
    registry.forget(project)
    return {"ok": True}


@project_router.get("/projects/{project_id}/export")
def export_project(project_id: str, request: Request) -> PlainTextResponse:
    _guard(request)
    return PlainTextResponse(
        registry.export(_project(project_id)), media_type="application/json"
    )


class _Change(BaseModel):
    objective: str | None = None
    watch: bool | None = None
    commands: dict[str, str] | None = None
    look_again: bool = False


@project_router.post("/projects/{project_id}")
def change_project(project_id: str, body: _Change, request: Request) -> dict[str, Any]:
    # A project's own commands run without asking, so only the PC may set them.
    _guard(request, body=True, local=body.commands is not None)
    project, store = _project(project_id), default_store()
    with _said():
        for kind, line in (body.commands or {}).items():
            argv = commands.parse(line)
            commands.classify(argv)  # refuses what may never run
            registry.set_command(project, kind, argv)
            project = _project(project_id)
        if body.objective is not None:
            store.update("projects", project_id, objective=body.objective[:1000])
        if body.watch is not None:
            store.update("projects", project_id, watch=int(body.watch))
        if body.look_again:
            registry.refresh(_project(project_id))
    return _project(project_id)


class _Kind(BaseModel):
    kind: str


@project_router.post("/projects/{project_id}/run")
def run_project(project_id: str, body: _Kind, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    project = _project(project_id)
    argv = project["commands"].get(body.kind)
    if not argv:
        raise HTTPException(status_code=400, detail=f"It has no {body.kind} command.")
    with _said():
        policy.require("commands")
        return status.run_view(project_tools._start_run(project, argv, body.kind, 0.5))


@project_router.get("/runs/{run_id}")
def one_run(run_id: str, request: Request) -> dict[str, Any]:
    _guard(request)
    return status.run_view(_run(run_id), log=True)


@project_router.post("/runs/{run_id}/stop")
def stop_run(run_id: str, request: Request) -> dict[str, Any]:
    _guard(request)
    return status.run_view(commands.stop(_run(run_id)))


# -- memory ----------------------------------------------------------------------------


class _Fact(BaseModel):
    text: str
    kind: str = "note"


@project_router.post("/projects/{project_id}/facts")
def add_fact(project_id: str, body: _Fact, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    with _said():
        registry.remember(_project(project_id)["id"], body.kind, body.text)
    return {"facts": registry.facts(project_id)}


@project_router.post("/facts/{fact_id}")
def correct_fact(fact_id: int, body: _Fact, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    with _said():
        if not registry.correct(fact_id, body.text):
            raise HTTPException(status_code=404, detail="That note is gone.")
    return {"ok": True}


@project_router.delete("/facts/{fact_id}")
def delete_fact(fact_id: int, request: Request) -> dict[str, Any]:
    _guard(request)
    return {"ok": registry.forget_fact(fact_id)}


# -- agents ----------------------------------------------------------------------------


@project_router.get("/agents-ready")
def ready_agents(request: Request) -> dict[str, Any]:
    _guard(request)
    store = default_store()
    chosen = agents.opencode_model(store).partition("/")[2]
    return {
        "agents": agents.overview(),
        "partner": agents.partner(store),
        "model": "" if chosen == "default" else chosen,
        "models": agents.opencode_models(),
    }


class _Partner(BaseModel):
    agent: str | None = None
    model: str | None = None  # of OpenCode; "" is its own default


@project_router.post("/partner")
def choose_partner(body: _Partner, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    with _said():
        if body.model is not None:
            agents.set_opencode_model(body.model)
        if body.agent is not None:
            manage.switch(body.agent)
    return {"partner": agents.partner()}


class _Task(BaseModel):
    project_id: str
    agent: str
    kind: str
    request: str
    next_agent: str = ""
    in_place: bool = False


@project_router.post("/tasks")
def new_task(body: _Task, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    project = _project(body.project_id)
    if body.agent not in agents.NAMES or body.next_agent not in ("", *agents.NAMES):
        raise HTTPException(status_code=400, detail="I don't know that agent.")
    if body.kind == "build" and not body.in_place and not delegate.isolated(project):
        raise HTTPException(
            status_code=409,
            detail=f"{project['name']} has no Git history, so the agent would change "
            "it directly. A backup is made first.",
        )
    with _said():
        d = delegate.start(
            project, body.agent, body.kind, body.request, next_agent=body.next_agent
        )
        return status.task_view(d)


class _Pick(BaseModel):
    findings: list[int] = []
    agent: str = ""


@project_router.get("/tasks/{task_id}/chat")
def task_chat(task_id: str, request: Request) -> dict[str, Any]:
    """What Ultron and the agent say to each other. Only on this PC."""
    _guard(request, local=True)
    with _said():
        policy.require("files_read")
        d = delegate.find(task_id)
        return conversations.of_task(d, Path(_project(d["project_id"])["path"]))


@project_router.post("/tasks/{task_id}/approve")
def approve_findings(task_id: str, body: _Pick, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    if body.agent not in ("", *agents.NAMES):
        raise HTTPException(status_code=400, detail="I don't know that agent.")
    with _said():
        return status.task_view(
            delegate.hand_on(delegate.find(task_id), body.findings, body.agent)
        )


@project_router.post("/tasks/{task_id}/{action}")
def task_action(task_id: str, action: str, request: Request) -> dict[str, Any]:
    _guard(request)
    with _said():
        d = delegate.find(task_id)
        if action == "cancel":
            delegate.cancel(d)
        elif action == "retry":
            delegate.retry(d)
        elif action == "merge":
            delegate.merge(d)
        elif action == "discard":
            delegate.drop_copy(d)
        else:
            raise HTTPException(status_code=404, detail="Unknown action")
        return status.task_view(delegate.find(task_id))


# -- jobs Ultron manages ---------------------------------------------------------------


class _Goal(BaseModel):
    goal: str = ""


@project_router.post("/projects/{project_id}/manage")
def manage_project(project_id: str, body: _Goal, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    with _said():
        return manage.view(manage.start(_project(project_id), body.goal))


def _job(job_id: str) -> dict[str, Any]:
    found = default_store().get("jobs", job_id)
    if found is None:
        raise HTTPException(status_code=404, detail="I don't know that job.")
    return found


@project_router.post("/jobs/{job_id}/stop")
def stop_job(job_id: str, request: Request) -> dict[str, Any]:
    _guard(request)
    with _said():
        return manage.view(manage.stop(_job(job_id)))


class _Grade(BaseModel):
    grade: str
    comment: str = ""


@project_router.post("/jobs/{job_id}/grade")
def grade_job(job_id: str, body: _Grade, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    with _said():
        return {"say": manage.grade(_job(job_id), body.grade, body.comment)}


# -- assignments: one goal, seen through -----------------------------------------


class _Words(BaseModel):
    text: str = ""


@project_router.post("/projects/{project_id}/repair")
def repair_project(project_id: str, body: _Words, request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    with _said():
        words = body.text.strip() or "Find the error, fix it and run it again."
        return assign.view(assign.start(_project(project_id), words))


def _assignment(assignment_id: str) -> dict[str, Any]:
    found = default_store().get("assignments", assignment_id)
    if found is None:
        raise HTTPException(status_code=404, detail="I don't know that task.")
    return found


@project_router.post("/assignments/{assignment_id}/stop")
def stop_assignment(assignment_id: str, request: Request) -> dict[str, Any]:
    _guard(request)
    with _said():
        assign.stop(_assignment(assignment_id))
        return assign.view(_assignment(assignment_id))


@project_router.post("/assignments/{assignment_id}/go-on")
def resume_assignment(assignment_id: str, request: Request) -> dict[str, Any]:
    _guard(request)
    with _said():
        assign.resume(_assignment(assignment_id), "go on")
        return assign.view(_assignment(assignment_id))


# -- permissions, stop and notifications ------------------------------------------


@project_router.get("/permissions")
def permissions(request: Request) -> dict[str, Any]:
    _guard(request)
    return policy.overview()


class _Mode(BaseModel):
    name: str
    mode: str


@project_router.post("/permissions")
def set_permission(body: _Mode, request: Request) -> dict[str, Any]:
    # Switching something off is always welcome; allowing more needs the PC.
    _guard(request, body=True, local=body.mode != policy.DENY)
    if body.name not in policy.PERMISSIONS:
        raise HTTPException(status_code=404, detail="Unknown permission")
    with _said():
        policy.set_mode(body.name, body.mode)
    return policy.overview()


class _Folder(BaseModel):
    folder: str
    approve: bool = True


@project_router.post("/folders")
def set_folder(body: _Folder, request: Request) -> dict[str, Any]:
    _guard(request, body=True, local=body.approve)
    with _said():
        if body.approve:
            policy.approve_folder(body.folder)
        else:
            policy.revoke_folder(body.folder)
    return policy.overview()


@project_router.post("/emergency-stop")
def emergency_stop(request: Request) -> dict[str, Any]:
    """Ends everything Ultron does by itself. A paired phone may do it too."""
    _guard(request)
    return {"say": project_tools.stop_everything(), "stopped": policy.stopped()}


@project_router.post("/emergency-stop/release")
def release_stop(request: Request) -> dict[str, Any]:
    _guard(request, local=True)
    return {"say": project_tools.execute("release", {}), "stopped": policy.stopped()}


@project_router.get("/notifications")
def notifications(request: Request) -> dict[str, Any]:
    _guard(request)
    return {
        "settings": notify.settings(),
        "kinds": notify.KINDS,
        "channels": notify.CHANNELS,
        "recent": notify.recent(),
    }


@project_router.post("/notifications")
def set_notifications(body: dict[str, Any], request: Request) -> dict[str, Any]:
    _guard(request, body=True)
    if body.get("seen"):
        notify.mark_seen()
    with _said():
        return {"settings": notify.configure(body)}


class _Note(BaseModel):
    repo: str
    aloud: bool = False


@project_router.post("/elsewhere")
def follow_note(body: _Note, request: Request) -> dict[str, Any]:
    """Follow (or with "" stop following) Claude's status note about claude.ai."""
    _guard(request, body=True, local=True)
    with _said():
        setup = elsewhere.connect(body.repo, body.aloud)
    return {**setup, "note": elsewhere.look(max_age=0)}


__all__ = ["project_router"]
