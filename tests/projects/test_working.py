"""The status line: what he is busy with after his answer."""

import time

import pytest

from ultron.projects import assign, delegate, manage, registry, working
from ultron.projects.store import new_id


@pytest.fixture
def project(app, db):
    return registry.register(app)


def _assignment(db, project, state, **data):
    now, new = time.time(), new_id("a")
    db.insert(
        "assignments", id=new, project_id=project["id"], objective="fix it",
        granted="fix it", state=state, created=now, updated=now, expires=now + 60,
        data={"kinds": ["test"], "passed": [], **data},
    )  # fmt: skip
    return new


def _run(db, project, kind, state):
    db.insert(
        "runs", id=f"run_{kind}", project_id=project["id"], kind=kind, argv=["x"],
        cwd=project["path"], state=state, timeout=60, log="", created=time.time(),
    )  # fmt: skip
    return f"run_{kind}"


def _delegation(db, project, parent="", title="Add a page"):
    now, new = time.time(), new_id("d")
    db.insert(
        "delegations", id=new, project_id=project["id"], agent="claude", kind="code",
        title=title, request="r", parent_id=parent, workspace=project["path"],
        created=now, updated=now,
    )  # fmt: skip
    return new


def test_nothing_open_is_standby(project, db):
    assert working.now() is None
    _assignment(db, project, assign.GRANTED)  # only a permission
    _assignment(db, project, assign.DONE)
    _run(db, project, "dev", "running")  # an app that just keeps running
    assert working.now() is None


def test_an_assignment_says_what_he_does(project, db):
    run = _run(db, project, "test", "running")
    a = _assignment(db, project, assign.WORKING, run=run, kind="test")
    assert working.now() == {"state": "working", "text": "calc: running the tests"}
    db.update("runs", run, state="done")
    assert working.now()["text"] == "calc: checking the project"
    db.update("assignments", a, state=assign.WAITING, data={"until": time.time()})
    said = working.now()
    assert said["state"] == "waiting" and "try again at" in said["text"]
    db.update("assignments", a, state=assign.DONE)
    assert working.now() is None


def test_he_says_when_he_needs_you_and_not_forever(project, db):
    old = _assignment(db, project, assign.BLOCKED, need="Start Docker, then say go on.")
    assert working.now() == {
        "state": "needs_you", "text": "calc: Start Docker, then say go on",
    }  # fmt: skip
    db.update("assignments", old, updated=time.time() - working.ASKS_FOR_S - 1)
    assert working.now() is None
    db.update("assignments", old, updated=time.time())
    time.sleep(0.02)
    _assignment(db, project, assign.DONE)  # a later one succeeded
    assert working.now() is None


@pytest.mark.parametrize(
    ("agent", "state"),
    [
        (delegate.RUNNING, "working"),
        (delegate.QUEUED, "waiting"),
        (delegate.BLOCKED, "needs_you"),
        (delegate.UNKNOWN, None),  # no live process, so no claim
    ],
)
def test_agents_count_only_by_their_real_state(project, db, monkeypatch, agent, state):
    monkeypatch.setattr(delegate, "state", lambda d: {"state": agent, "why": "limit"})
    _delegation(db, project)
    _delegation(db, project, parent="m_1", title="part of a job")
    said = working.now()
    assert (said and said["state"]) == state
    if state == "working":
        assert said["text"] == "calc: Add a page"


def test_a_managed_job_names_its_step(project, db, monkeypatch):
    now = {"state": delegate.RUNNING, "why": ""}
    monkeypatch.setattr(delegate, "state", lambda d: now)
    task = _delegation(db, project, parent="m_1")
    db.insert(
        "jobs", id="m_1", project_id=project["id"], goal="g", state=manage.WORKING,
        steps=[{"title": "Add a login"}, {"title": "Test it"}], task=task,
        created=time.time(), updated=time.time(),
    )  # fmt: skip
    assert working.now()["text"] == "calc: step 1 of 2, Add a login"
    now["state"] = delegate.UNKNOWN
    assert working.now() is None


def test_several_are_counted_and_secrets_hidden(project, db):
    _assignment(db, project, assign.WORKING)
    db.insert(
        "projects", id="p2", name="site", path=project["path"] + "2",
        created=0, updated=0, last_activity=0,
    )  # fmt: skip
    key = "sk-" + "a1B2" * 10
    _assignment(db, {"id": "p2"}, assign.BLOCKED, need=f"Check the key {key}")
    assert working.now()["text"] == "calc: checking the project (+1 more)"
    db.delete("assignments", "project_id=?", (project["id"],))
    assert key not in working.now()["text"]
