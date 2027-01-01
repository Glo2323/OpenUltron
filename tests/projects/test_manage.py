"""Ultron runs a project alone, through the real queue, worker and checks.
Only the Claude Code program itself is a stand-in."""

import pytest

from tests.projects.conftest import git, until
from tests.projects.test_delegate import BROKEN, MUL, review
from tests.projects.test_monitor import channels, project, said  # noqa: F401
from ultron.projects import (
    agents,
    delegate,
    manage,
    monitor,
    notify,
    policy,
    registry,
    status,
)
from ultron.server import project_tools, ultron_brain

TESTED = (
    "from calc import add, mul\n\n\n"
    "def test_all():\n    assert add(1, 2) == mul(3, 1)\n"
)


@pytest.fixture(autouse=True)
def with_claude(db):
    """These were written for Claude. test_partner.py has OpenCode, the default."""
    agents.set_partner("claude", db)


def step(problem, severity="medium"):
    return {"file": "calc.py", "line": 1, "severity": severity, "problem": problem,
            "fix": "The tests pass"}  # fmt: skip


def run(job, db):
    """Let the monitor go round until the job has ended."""
    watcher = monitor.Monitor(db)

    def ended():
        watcher.tick()
        now = db.get("jobs", job["id"])
        return now if now["state"] not in manage.OPEN else None

    return until(ended, 90)


def test_a_goal_becomes_checked_work_the_user_can_merge(project, app, db, claude):  # noqa: F811
    claude(
        {"say": review(step("Add mul. It multiplies."), step("Test mul"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        {"say": "Tested.", "files": {"tests/test_all.py": TESTED}},
        {"say": review(step("No docs", "low"))},
    )
    before = git(app, "rev-parse", "HEAD")
    job = run(manage.start(project, "Multiply too", db), db)
    assert job["state"] == manage.DONE, job
    assert [s["state"] for s in job["steps"]] == ["done", "done"]
    assert job["result"]["files"] == ["calc.py", "tests/test_all.py"]

    plan, first, second, last = claude.calls()
    assert "Multiply too" in plan["prompt"] and "Only read" in plan["prompt"]
    assert "step 1 of 2" in first["prompt"] and "step 2 of 2" in second["prompt"]
    assert "Judge this work" in last["prompt"] and last["cwd"] != str(app)

    # Nothing of it is in the project, and nothing was asked in between.
    assert git(app, "rev-parse", "HEAD") == before
    assert git(app, "status", "--porcelain") == ""
    told = said()
    assert len(told) == 4 and "My plan for calc: 1. Add mul. 2. Test mul" in told[0]
    assert "step 1 of 2 is done: Add mul" in told[1] and "Next: Test mul" in told[1]
    assert "2 of 2 step(s) done" in told[3] and "What grade" in told[3]
    assert "tests passed after each step" in told[3]

    # One merge brings every step.
    tasks = [status.task_view(d) for d in db.rows("delegations")]
    assert [t["id"] for t in tasks if t["can_merge"]] == [job["result"]["last"]]
    delegate.merge(delegate.find(job["result"]["last"]), db)
    assert "mul" in (app / "calc.py").read_text()
    assert (app / "tests" / "test_all.py").is_file()
    assert "It's in your project" in manage.words(db.get("jobs", job["id"]), db)


def test_failed_work_goes_back_once_then_is_told(project, app, db, claude, monkeypatch):  # noqa: F811
    monkeypatch.setattr(manage, "MAX_REPLANS", 0)
    claude(
        {"say": review(step("Add mul"), step("Break it"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        {"say": "Perfect!", "files": {"calc.py": BROKEN}},
    )
    job = run(manage.start(project, "Multiply", db), db)
    assert job["state"] == manage.STUCK
    assert [s["state"] for s in job["steps"]] == ["done", "failed"]
    assert job["steps"][1]["tries"] == manage.TRIES
    assert "An earlier try didn't pass" in claude.calls()[-1]["prompt"]
    assert "Step 2" in said()[-1] and "failed my checks" in said()[-1]
    # The step that did pass isn't lost.
    delegate.merge(delegate.find(job["result"]["last"]), db)
    assert (app / "calc.py").read_text() == MUL


def test_after_a_failed_step_he_plans_another_way(project, app, db, claude):  # noqa: F811
    claude(
        {"say": review(step("Add mul in one go"))},
        *[{"say": "It was too big for me."}] * 4,
        {"say": review(step("Add a small mul"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        {"say": review()},
    )
    job = run(manage.start(project, "Multiply", db), db)
    assert job["state"] == manage.DONE, job
    assert [s["state"] for s in job["steps"]] == ["failed", "done"]
    again = claude.calls()[5]["prompt"]
    assert "No file was changed" in again and "too big for me" in again
    told = " ".join(said())
    assert "I don't stop" in told and "Claude says: It was too big for me" in told


def test_a_big_goal_goes_on_until_nothing_is_missing(project, db, claude):  # noqa: F811
    claude(
        {"say": review(step("Add mul"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        {"say": review()},
        {"say": review(step("Test mul"))},
        {"say": "Tested.", "files": {"tests/test_all.py": TESTED}},
        {"say": review()},
    )
    job = run(manage.start(project, "Get it to a production level", db), db)
    assert job["state"] == manage.DONE and len(claude.calls()) == 7
    assert "Already done in these files: Add mul" in claude.calls()[3]["prompt"]
    assert job["result"]["files"] == ["calc.py", "tests/test_all.py"]


def test_an_f_is_no_reason_to_stop(project, app, db, claude, monkeypatch):  # noqa: F811
    monkeypatch.setattr(manage, "MAX_REPLANS", 0)
    claude(
        {"say": review(step("Add mul"), step("Break it"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        *[{"say": "Perfect!", "files": {"calc.py": BROKEN}}] * 4,
        {"say": review(step("Test mul"))},
        {"say": "Tested.", "files": {"tests/test_all.py": TESTED}},
        {"say": review()},
    )
    first = run(manage.start(project, "Multiply", db), db)
    assert first["state"] == manage.STUCK
    told = ultron_brain._instant("t", "You get a F you failed your task completely")
    assert told.startswith("F it is, and I'm not done")
    job = run(manage.find(store=db), db)
    assert job["id"] != first["id"] and job["state"] == manage.DONE
    prompt = claude.calls()[6]["prompt"]
    assert "Break it: failed" in prompt and "you failed your task completely" in prompt
    # It went on from the step that did pass, and the F stays in the records.
    assert job["result"]["files"] == ["calc.py", "tests/test_all.py"]
    assert db.get("jobs", first["id"])["grade"] == "F"


def test_what_the_last_review_finds_is_repaired(project, db, claude):  # noqa: F811
    claude(
        {"say": review(step("Add mul"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        {"say": review(step("mul has no test", "high"))},
        {"say": "Tested.", "files": {"tests/test_all.py": TESTED}},
    )
    job = run(manage.start(project, "Multiply", db), db)
    assert job["state"] == manage.DONE and len(claude.calls()) == 4
    assert "mul has no test" in claude.calls()[3]["prompt"]
    assert job["result"]["files"] == ["calc.py", "tests/test_all.py"]


def test_grades_reach_the_next_plan(project, db, claude):  # noqa: F811
    with pytest.raises(manage.ManageError, match="haven't managed"):
        manage.find(store=db)
    claude({"say": review()})
    job = run(manage.start(project, "Look", db), db)
    assert job["state"] == manage.DONE and "nothing to do" in job["result"]["why"]
    with pytest.raises(manage.ManageError, match="A\\+ to F"):
        manage.grade(job, "E", store=db)
    assert "B- it is" in manage.grade(job, "b minus", "Too few tests", db)
    assert "average grade B-" in manage.report_card(db)
    run(manage.start(project, "Again", db), db)
    assert "Grade B-: Too few tests" in claude.calls()[-1]["prompt"]


def test_stop_and_the_emergency_stop_end_it(project, db, claude):  # noqa: F811
    claude({"say": "x", "sleep": 60})
    job = manage.start(project, "Slow", db)
    with pytest.raises(manage.ManageError, match="one at a time"):
        manage.start(project, "Another", db)
    manage.tick(db)
    until(claude.calls)
    assert manage.stop(job, db)["state"] == manage.STOPPED
    assert not delegate.open_delegations("", db) and not manage.open_jobs(db)

    job = manage.start(project, "Slow", db)
    manage.tick(db)
    project_tools.stop_everything()
    manage.tick(db)
    policy.set_stopped(False)
    manage.tick(db)
    assert db.get("jobs", job["id"])["state"] == manage.STOPPED
    assert not delegate.open_delegations("", db)


def test_a_crash_while_handing_out_does_not_do_it_twice(project, db, claude):  # noqa: F811
    claude({"say": "x", "sleep": 60})
    job = manage.start(project, "Once", db)
    manage.tick(db)
    db.update("jobs", job["id"], task="")  # as if Ultron died before noting it
    manage.tick(db)
    assert len(db.rows("delegations", "parent_id=?", (job["id"],))) == 1
    assert db.get("jobs", job["id"])["task"]
    manage.stop(job, db)


def test_it_needs_git(work, db, claude):
    (work / "loose").mkdir()
    (work / "loose" / "package.json").write_text("{}")
    with pytest.raises(manage.ManageError, match="needs Git"):
        manage.start(registry.register(work / "loose"), "Anything", db)


@pytest.mark.parametrize(
    ("text", "action", "more"),
    [
        ("work on calc with claude by yourself", "start", {}),
        ("Manage calc by yourself: add a mul function", "start",
         {"goal": "add a mul function"}),
        ("take over calc on your own with claude", "start", {}),
        ("stop managing calc", "stop", {}),
        ("how are you doing with calc", "status", {}),
        ("show me your report card", "report_card", {}),
    ],
)  # fmt: skip
def test_sentences(project, text, action, more):  # noqa: F811
    name, args = project_tools.phrase(text)
    assert (name, args["action"]) == ("manage_project", action)
    assert {k: args[k] for k in more} == more


@pytest.mark.parametrize(
    "text",
    ["work on my essay with claude", "manage my inbox", "I give it a B",
     "run the backup yourself"],
)  # fmt: skip
def test_other_sentences_are_left_alone(project, text):  # noqa: F811
    assert project_tools.phrase(text) is None


def test_from_a_sentence_to_a_grade(project, db, claude):  # noqa: F811
    claude({"say": review()})
    asked = ultron_brain._instant("t", "work on calc with claude by yourself")
    assert "until you say merge" in asked and manage.open_jobs(db)
    assert "t" not in ultron_brain._DRAFTS
    told = ultron_brain._instant("t", "work on calc with claude by yourself")
    assert "already on it" in told and len(manage.open_jobs(db)) == 1
    run(manage.find(store=db), db)
    said_ = ultron_brain._instant("t", "I give you a B+ because you were fast")
    assert said_.startswith("B+ it is")
    assert manage.find(store=db)["comment"] == "you were fast"


def test_blocked_work_is_told(project, db, claude):  # noqa: F811
    claude({"say": "x", "auth_failed": True})
    job = manage.start(project, "Sign in", db)
    watcher = monitor.Monitor(db)
    until(lambda: watcher.tick() or notify.recent(store=db))
    assert notify.recent(store=db)[0]["kind"] in ("project_blocked", "task_failed")
    if db.get("jobs", job["id"])["state"] in manage.OPEN:
        manage.stop(job, db)


OFFER = (
    "I am not working on calc. Next, I need to implement the actual logic and the user "
    "interface, which I estimate will take three days."
)


def test_start_on_that_starts_the_work_he_offered(project):  # noqa: F811
    for text in (
        "Awesome i want you to start on that and keep me up to date",
        "Yea go ahead",
        "do it",
    ):
        found = project_tools.picks_up(text, OFFER)
        assert found["action"] == "start" and "user interface" in found["goal"]
    for text in ("start on that email", "yes", "play a song"):
        assert project_tools.picks_up(text, OFFER) is None
    assert project_tools.picks_up("go ahead", "It is 5 degrees.") is None


@pytest.mark.parametrize(
    ("text", "action"),
    [
        ("get calc to a producation level and only stop to ask me questions", "start"),
        ("calc was your idea, what is next and when will it be done", "next"),
        ("You don't stop because you got a F, find out why the test failed", "again"),
        ("So whats stopping you from moving foward", "again"),
        ("go on", "again"),
        ("So are you done with the implementation of the logic", "status"),
    ],
)
def test_words_about_a_stuck_job(project, db, text, action):  # noqa: F811
    import time

    db.insert("jobs", id="m_1", project_id=project["id"], goal="g", state="Stuck",
              steps=[], result={}, created=1.0, updated=time.time())  # fmt: skip
    tool, args = project_tools.phrase(text)
    assert (tool, args["action"]) == ("manage_project", action)


def test_no_date_is_made_up(project, db):  # noqa: F811
    told = project_tools.run(
        "manage_project", {"action": "next", "project": "calc"}, "what is next"
    )
    assert "I can't give you a date" in told["final"]
