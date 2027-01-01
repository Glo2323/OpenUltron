"""One finished job's record must not stand in for the report on every project."""

import re
from datetime import datetime, timezone

import pytest

from tests.projects.test_elsewhere import job, note  # noqa: F401
from tests.projects.test_monitor import project  # noqa: F401
from ultron.autonomy import progress_reporter
from ultron.projects import registry
from ultron.server import learning_memory, self_dev, ultron_brain

OLD = {"state": "COMPLETED", "project": {"id": "prj1"}, "message": "An old job."}


@pytest.fixture(autouse=True)
def old_job(monkeypatch):
    monkeypatch.setattr(
        progress_reporter, "live_status_snapshot", lambda *a, **k: dict(OLD)
    )
    monkeypatch.setattr(self_dev, "activity", lambda: "")


@pytest.mark.parametrize(
    "said",
    [
        "Awesome. Can you now go get a status report on all my other projects with "
        "Claude?",
        "Those fixes have came in but there's other projects there and you should be "
        "able to ask Claude for a status of",
        "flawed about my other projects.",
        "Alla Tron, status report.",
        "Ultron, status report",
        "what's the progress?",
    ],
)
def test_all_projects_are_reported(note, project, said):  # noqa: F811
    note(job(), job("Old one", "done"), job("Older one", "done"))
    answer = ultron_brain._instant("t", said)
    assert "An old job" not in answer
    assert "“Fix the window” is in progress" in answer and "calc" in answer
    assert "“Older one”, “Old one”" in answer


def test_a_named_project_is_reported_alone(note, project):  # noqa: F811
    note(job())
    answer = ultron_brain._instant("t", "What is the status on the calc project?")
    assert "calc" in answer and "Fix the window" not in answer
    answer = ultron_brain._instant("t", "What's the status on the open ultron project?")
    assert "Fix the window" in answer and "calc" not in answer


def test_no_project_goes_missing(note, project, tmp_path):  # noqa: F811
    note(job())
    names = [f"thing{i}" for i in range(14)]
    for name in names:
        registry.create(name)
    answer = ultron_brain._instant("t", "give me a status report on all my projects")
    told = sum(bool(re.search(rf"\b{n}\b", answer)) for n in [*names, "calc"])
    assert told == 12 and "and 3 more" in answer


@pytest.mark.parametrize(
    "said",
    [
        "what's the result of 5 percent of 200",
        "give me the weather report for Boston",
        "has my tax report finished printing",
    ],
)
def test_other_questions_go_to_the_model(project, said):  # noqa: F811
    assert ultron_brain._instant("t", said) is None


def test_a_running_job_still_answers(project, monkeypatch):  # noqa: F811
    running = {**OLD, "state": "RUNNING", "message": "It is running."}
    monkeypatch.setattr(
        progress_reporter, "live_status_snapshot", lambda *a, **k: running
    )
    assert ultron_brain._instant("t", "what's the progress?") == "It is running."


@pytest.mark.parametrize(
    ("at", "said"),
    [
        ("2027-01-01T09:05:00+00:00", "today at 9:05 AM"),
        ("2026-12-31T16:23:18+00:00", "yesterday at 4:23 PM"),
        ("2026-12-28T00:10:00+00:00", "on Monday at 12:10 AM"),
        ("2026-12-02T12:00:00+00:00", "on December 2 at 12:00 PM"),
        ("2025-12-02T12:00:00+00:00", "on December 2, 2025 at 12:00 PM"),
    ],
)
def test_times_are_said_as_people_say_them(at, said):
    now = datetime(2027, 1, 1, 11, 30, tzinfo=timezone.utc)
    assert progress_reporter.said_time(at, now) == said


def test_how_to_say_things_is_learned(monkeypatch):
    monkeypatch.setattr(learning_memory, "_spawn_llm", lambda *a: None)
    learning_memory.observe(
        "Ultron when you're giving me the time and date on the last event record can "
        "you make that it a more Friendlier way. I don't like the way it comes out",
        "I understand, sir.",
    )
    assert re.search("time and date.*Friendlier", learning_memory.context())


def test_a_complaint_alone_goes_to_the_extractor(monkeypatch):
    sent = []
    monkeypatch.setattr(learning_memory, "_spawn_llm", lambda *a: sent.append(a))
    monkeypatch.setattr(learning_memory, "_llm_enabled", lambda: True)
    learning_memory.observe("I don't like the way it comes out", "Sorry, sir.")
    assert sent
