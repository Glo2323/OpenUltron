"""The brief: when it is told, what it knows, and that a failure isn't the end of it."""

from datetime import datetime

import pytest

from tests.projects.conftest import app, db, home, work  # noqa: F401
from ultron.projects import notify, registry
from ultron.server import assistant_tools, ultron_brain


@pytest.fixture(autouse=True)
def own_data(home, monkeypatch, tmp_path):  # noqa: F811
    kept = {}

    def kv(key, value=None):
        if value is not None:
            kept[key] = value
        return kept.get(key)

    monkeypatch.setattr(assistant_tools, "_kv", kv)
    return kept


def at(hour, minute=0):
    return datetime(2027, 1, 4, hour, minute)


@pytest.mark.parametrize(
    "when,idle,due",
    [
        (at(7, 59), 0, False),
        (at(8), 5, True),
        (at(8), 3600, False),  # nobody there
        (at(9, 30), 10, True),  # they just sat down
        (at(11), 9999, True),  # no longer waiting
        (at(12), 0, False),
        (at(8), None, True),  # can't tell
    ],
)
def test_when_it_is_told(when, idle, due):
    assert assistant_tools._brief_due(when, "08:00", idle) is due


def test_once_a_day_and_switched_off(own_data):
    own_data["brief_sent"] = "2027-01-04"
    assert not assistant_tools._brief_due(at(9), "08:00", 0)
    own_data["brief_sent"] = "2027-01-03"
    assert assistant_tools._brief_due(at(9), "08:00", 0)
    assert not assistant_tools._brief_due(at(9), "", 0)


def test_it_knows_the_projects(app, db):  # noqa: F811
    assert "no projects" in assistant_tools._projects_since_yesterday()
    project = registry.register(app)
    notify.alert(
        "task_completed",
        "Done", "Claude finished the login page.", project_id=project["id"], dedupe="x",
    )  # fmt: skip
    found = assistant_tools._projects_since_yesterday()
    assert found["projects"][0]["name"] == "calc"
    assert found["since_yesterday"] == ["Claude finished the login page."]


def test_it_says_good_morning_once(monkeypatch):
    for answer in ("Two meetings today.", "Good morning, sir. Two meetings today."):
        monkeypatch.setattr(ultron_brain, "reply", lambda *a, t=answer: (t, False))
        text = assistant_tools._morning_brief()
        assert text.lower().count("good morning") == 1 and "Two meetings" in text


def test_an_empty_answer_is_a_failure(monkeypatch):
    monkeypatch.setattr(ultron_brain, "reply", lambda *a: ("", False))
    with pytest.raises(RuntimeError):
        assistant_tools._morning_brief()


@pytest.mark.parametrize("works_on,tries", [(2, 2), (99, 3)])
def test_a_failed_brief_is_tried_again(monkeypatch, own_data, works_on, tries):
    class Stop(BaseException):
        pass

    made, told, rounds = [], [], []

    def brief():
        made.append(1)
        if len(made) < works_on:
            raise OSError("no network")
        return "Good morning"

    def sleep(_):
        rounds.append(1)
        if len(rounds) > 5:
            raise Stop

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at(9)

    monkeypatch.setattr(assistant_tools, "datetime", Clock)
    monkeypatch.setattr(assistant_tools, "_morning_brief", brief)
    # Whoever runs the tests may have left the PC.
    monkeypatch.setattr("ultron.server.app_tracker.idle_seconds", lambda: 0.0)
    monkeypatch.setattr(assistant_tools, "_fire_brief", told.append)
    monkeypatch.setattr(assistant_tools.time, "sleep", sleep)
    with pytest.raises(Stop):
        assistant_tools._scheduler()
    assert len(made) == tries and len(told) == (works_on < 3)
