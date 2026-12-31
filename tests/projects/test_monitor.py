"""Status, monitoring and alerts: only what the evidence supports."""

import sys
import time

import psutil
import pytest

from tests.projects.conftest import git, until
from tests.projects.test_delegate import MUL, review
from ultron.projects import commands, delegate, monitor, notify, registry, status
from ultron.server import assistant_tools


@pytest.fixture(autouse=True)
def channels(monkeypatch):
    """What would leave this PC, instead of sending it."""
    from ultron.server import push_notify

    sent = []
    monkeypatch.setattr(push_notify, "notify", lambda *a, **k: sent.append(a[0]))
    monkeypatch.setattr(assistant_tools, "_telegram", sent.append)
    assistant_tools._EVENTS.clear()
    notify._QUEUED.clear()
    yield sent
    assistant_tools._EVENTS.clear()


@pytest.fixture
def project(app, db):
    project = registry.register(app)
    registry.set_command(project, "test", [sys.executable, "-m", "pytest", "-q"])
    return registry.find("calc")


def said():
    return [e["text"] for e in assistant_tools.waiting_events()]


def test_register_detects_and_finds(project, app, work, db):
    assert project["languages"] == ["Python"] and project["frameworks"] == ["FastAPI"]
    assert registry.register(app)["id"] == project["id"]  # once
    assert registry.find("my calc project")["id"] == project["id"]
    assert registry.find()["id"] == project["id"]
    with pytest.raises(registry.RegistryError, match="I know: calc"):
        registry.find("other")
    (work / "group" / "site").mkdir(parents=True)
    (work / "group" / "site" / "package.json").write_text(
        '{"scripts": {"test": "vitest", "dev": "vite"}, "dependencies": {"react": "1"}}'
    )
    assert registry.discover() == [str(work / "group" / "site")]
    site = registry.register(work / "group" / "site")
    assert site["commands"] == {
        "test": ["npm", "run", "test"],
        "dev": ["npm", "run", "dev"],
    }
    with pytest.raises(registry.RegistryError, match="approved"):
        registry.register(work.parent)


def test_memory(project, db):
    registry.remember(project["id"], "decision", "Use SQLite for storage")
    registry.remember(project["id"], "decision", "Use SQLite for storage")
    registry.remember(project["id"], "blocker", "Waiting for the logo")
    found = registry.facts(project["id"], "what storage do we use")
    assert [f["text"] for f in found] == ["Use SQLite for storage"]
    with pytest.raises(registry.RegistryError, match="password or key"):
        registry.remember(
            project["id"], "note", "key is sk-abcdefghijklmnopqrstuvwx1234"
        )
    registry.correct(found[0]["id"], "Use Postgres")
    assert "Use Postgres" in registry.export(project)
    assert registry.forget_fact(found[0]["id"])
    assert "Waiting for the logo" in status.words(status.report(project))
    registry.forget(project)
    assert registry.projects() == [] and registry.facts(project["id"]) == []


def test_a_new_project_is_not_started_and_untested(project, claude):
    r = status.report(project)
    assert r["state"] == "Not started"
    text = status.words(r, agent="claude")
    assert "haven't given Claude any work" in text
    assert "no session open here now" in text and "haven't run its tests" in text


def test_an_open_claude_session_is_reported_as_open_not_as_progress(
    project, app, claude
):
    claude(
        {"say": "x"},
        sessions=[
            {"cwd": str(app), "sessionId": "abc", "name": "Login page"},
            {"cwd": "/elsewhere", "sessionId": "no"},
            {"sessionId": "no folder"},
        ],
    )
    text = status.words(status.report(project), agent="claude")
    assert "1 session(s) are open here (Login page)" in text
    assert "not how far they are" in text
    assert status.state(project, delegate.default_store()) == "Not started"


def test_tests_only_count_for_the_code_they_saw(project, app, db):
    from ultron.server.project_tools import _start_run

    assert _start_run(project, project["commands"]["test"], "test", 40)["state"] == (
        "passed"
    )
    assert "The last tests passed just now." in status.words(status.report(project))
    (app / "calc.py").write_text("def add(a, b):\n    return 0\n")
    assert "changed since" in status.words(status.report(project))


def test_finished_work_is_announced_once_with_its_evidence(
    project, db, claude, channels
):
    claude({"say": "Did it", "files": {"calc.py": MUL}})
    d = delegate.start(project, "claude", "build", "Add mul")
    watcher = monitor.Monitor(db)
    until(lambda: watcher.tick() or db.get("delegations", d["id"])["outcome"])
    for _ in range(3):
        watcher.tick()
    (text,) = said()
    assert "tests passed on this work" in text and "own branch" in text
    assert channels == ["Claude finished", f"Claude finished: {text}"]
    kinds = {(a["source"], a["kind"]) for a in db.rows("activity")}
    assert ("agent", "said") in kinds and ("check", "verified") in kinds


def test_a_lost_worker_is_told_and_not_restarted(project, db, claude):
    claude({"say": "x", "sleep": 60})
    d = delegate.start(project, "claude", "build", "Add mul")
    until(lambda: delegate.state(d)["state"] == "Running" and claude.calls())
    psutil.Process(delegate.task_of(d).worker_pid).kill()
    until(lambda: delegate.state(d)["state"] == "Unknown")
    watcher = monitor.Monitor(db)
    watcher.tick()
    watcher.tick()
    (text,) = said()
    assert "worker process is gone" in text
    assert len(claude.calls()) == 1
    assert status.report(project)["state"] == "Unknown"


def test_a_review_asks_which_findings_to_implement(project, db, claude):
    claude({"say": review({"file": "calc.py", "line": 1, "problem": "p"})})
    d = delegate.start(project, "claude", "review", "Look", next_agent="opencode")
    watcher = monitor.Monitor(db)
    until(lambda: watcher.tick() or db.get("delegations", d["id"])["outcome"])
    assert "which ones to give to OpenCode" in said()[0]
    assert notify.recent()[0]["kind"] == "approval_required"


def test_queued_work_starts_after_a_restart(project, db, claude, monkeypatch):
    claude({"say": review()})
    with monkeypatch.context() as closing:  # Ultron closes here
        closing.setattr(delegate, "pump", lambda store=None: 0)
        d = delegate.start(project, "claude", "review", "Look")
        assert delegate.state(d)["state"] == "Queued"
    watcher = monitor.Monitor(db)
    until(lambda: watcher.tick() or db.get("delegations", d["id"])["outcome"])
    assert db.get("delegations", d["id"])["outcome"] == "Completed"


def test_a_failing_command_is_told(project, app, db):
    commands.wait(
        commands.start(
            [sys.executable, "-c", "raise SystemExit(1)"], app,
            project_id=project["id"], kind="build",
        )["id"], 20,
    )  # fmt: skip
    monitor.Monitor(db).tick()
    assert "failed with code 1" in said()[0]
    assert notify.recent()[0]["kind"] == "build_failed"


def test_commits_become_activity(project, app, db):
    (app / "new.txt").write_text("x")
    git(app, "add", "-A")
    git(app, "commit", "-qm", "Add new file")
    monitor.Monitor(db).tick()
    row = db.rows("activity", "source='repository'")[0]
    assert "Add new file" in row["text"]


def test_a_watched_claude_session_that_ends(project, app, db, claude):
    from ultron.server.project_tools import _watch_claude

    claude({"say": "x"}, sessions=[{"cwd": str(app), "sessionId": "abc"}])
    assert "I'll tell you" in _watch_claude(project)
    watcher = monitor.Monitor(db)
    watcher.tick()
    assert said() == []
    claude({"say": "x"}, sessions=[])
    watcher._repos_at = 0
    watcher.tick()
    assert "Whether the work is done I can't tell" in said()[0]


# -- alerts ------------------------------------------------------------------------


def _alert(**more):
    return notify.alert("milestone", "T", "text", dedupe="x", **more)


def test_the_same_thing_is_said_once(db):
    assert _alert() and not _alert()


def test_switched_off(db, channels):
    notify.configure({"kinds": {"milestone": False}})
    assert not _alert()
    notify.configure({"kinds": {"milestone": True}, "channels": {"mobile": False}})
    assert _alert()
    until(lambda: channels == ["T: text"], 5)
    with pytest.raises(ValueError):
        notify.configure({"channels": {"pigeon": True}})


def test_quiet_hours_hold_it_until_later(db, channels):
    hour = time.localtime().tm_hour
    notify.configure({"quiet": [hour, (hour + 1) % 24]})
    assert _alert()
    assert said() == [] and channels == [] and notify.requeue(db) == 0
    notify.configure({"quiet": None})
    assert notify.requeue(db) == 1 and said() == ["text"]
    assert [notify.configure({"quiet": [22, 7]}), notify.quiet_now(23)][1]
    assert notify.quiet_now(6) and not notify.quiet_now(12)


def test_an_alert_nobody_heard_survives_a_restart(db):
    _alert()
    assistant_tools._EVENTS.clear()  # the restart
    notify._QUEUED.clear()
    assert notify.requeue(db) == 1
    assert [e["text"] for e in assistant_tools.pop_events()] == ["text"]
    notify._QUEUED.clear()
    assert notify.requeue(db) == 0


def test_the_page_gets_the_same_fields_with_and_without_the_folder(project):
    from ultron.projects import assign

    assign.start(project, "Make it start")
    here = status.report(project)
    gone = status.report({**project, "path": project["path"] + "-gone"})
    assert set(here) == set(gone)
    assert [a["objective"] for a in here["assignments"]] == ["Make it start"]
