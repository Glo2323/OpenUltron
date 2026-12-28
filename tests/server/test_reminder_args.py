"""Reminders when the model leaves an argument empty or fills in one it doesn't use."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

pytest.importorskip("fastapi")

from ultron.server import assistant_tools, ultron_safety  # noqa: E402


@pytest.fixture(autouse=True)
def own_db(monkeypatch, tmp_path):
    monkeypatch.setattr(ultron_safety, "DB_PATH", tmp_path / "ultron.db")


def remind(text, **when):
    said = f"remind me to {text}"
    return assistant_tools.run("set_reminder", {"text": text, **when}, said)


def pending():
    rows = assistant_tools.run("list_reminders", {}, "")["reminders"]
    return [r["text"] for r in rows]


def due(text):
    with ultron_safety.db() as con:
        row = con.execute("SELECT due FROM reminders WHERE text=?", (text,)).fetchone()
    return datetime.fromtimestamp(row[0])


@pytest.mark.parametrize("unused", [0, "0", None, ""])
def test_the_time_counts_when_in_minutes_is_not_used(unused):
    at = (datetime.now() + timedelta(days=2)).replace(second=0, microsecond=0)
    remind("call mum", at=f"{at:%Y-%m-%d %H:%M}", in_minutes=unused)
    assert due("call mum") == at


@pytest.mark.parametrize("at", [None, "", "2031-01-02 18:30"])
def test_in_minutes_counts_when_it_is_given(at):
    before = datetime.now()
    remind("stretch", at=at, in_minutes=20)
    assert abs(due("stretch") - before - timedelta(minutes=20)) < timedelta(seconds=30)


def test_zero_minutes_without_a_time_is_now():
    remind("look up", in_minutes=0)
    assert abs(due("look up") - datetime.now()) < timedelta(seconds=30)


@pytest.mark.parametrize("args", [{}, {"id_or_text": ""}, {"id_or_text": None}])
def test_cancel_without_a_reminder_named_cancels_none(args):
    remind("call mum", in_minutes=30)
    remind("water the plants", in_minutes=60)
    answer = assistant_tools.run("cancel_reminder", args, "cancel my reminder")
    assert "which reminder" in answer
    assert pending() == ["call mum", "water the plants"]


def test_cancel_by_words_and_by_id():
    remind("call mum", in_minutes=30)
    remind("water the plants", in_minutes=60)
    remind("stretch", in_minutes=90)
    assistant_tools.run("cancel_reminder", {"id_or_text": "plants"}, "")
    assert pending() == ["call mum", "stretch"]
    assistant_tools.run("cancel_reminder", {"id_or_text": 1}, "")
    assert pending() == ["stretch"]
