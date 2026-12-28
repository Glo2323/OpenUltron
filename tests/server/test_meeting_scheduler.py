"""Deterministic Outlook meeting scheduling: parsing, defaults, brain wiring."""

from __future__ import annotations

from datetime import date

import pytest

from ultron.server import meeting_scheduler


def test_time_and_day_parsing():
    assert meeting_scheduler._parse_time("5:30 PM") == "5:30 PM"
    assert meeting_scheduler._parse_time("17:30") == "5:30 PM"
    assert meeting_scheduler._parse_time("12:00 AM") == "12:00 AM"
    assert meeting_scheduler._parse_time("12:00") == "12:00 PM"
    assert meeting_scheduler._add_minutes("5:30 PM", 30) == "6:00 PM"
    assert meeting_scheduler._parse_days(["Monday", "TH"]) == [0, 3]
    with pytest.raises(ValueError):
        meeting_scheduler._parse_time("25:99")


def test_schedule_meeting_builds_weekly_recurring_call(monkeypatch):
    seen: dict = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return 'Scheduled recurring "Call Mom"'

    monkeypatch.setattr(meeting_scheduler, "schedule_in_outlook", fake)
    out = meeting_scheduler.run(
        "schedule_meeting",
        {
            "title": "Call Mom",
            "date": "2026-12-21",
            "start": "5:30 PM",
            "repeat": "weekly",
            "repeat_days": ["Monday", "Thursday"],
            "repeat_until": "2027-12-20",
        },
        "",
    )
    assert out.startswith("Scheduled recurring")
    assert seen["title"] == "Call Mom"
    assert seen["start_date"] == date(2026, 12, 21)
    assert seen["start_time"] == "5:30 PM"
    assert seen["end_time"] == "6:00 PM"  # default 30 minutes
    assert seen["weekly"] is True
    assert seen["weekdays"] == [0, 3]
    assert seen["repeat_until"] == date(2027, 12, 20)
    assert seen["no_end_date"] is False


def test_schedule_meeting_single_and_defaults(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(
        meeting_scheduler,
        "schedule_in_outlook",
        lambda **kwargs: seen.update(kwargs) or "ok",
    )
    # weekly without a date starts on the next chosen weekday, one-year default end
    today = date.today()
    out = meeting_scheduler.run(
        "schedule_meeting",
        {
            "title": "Standup",
            "start": "09:00",
            "repeat": "weekly",
            "repeat_days": [today.strftime("%A")],
        },
        "",
    )
    assert out == "ok"
    assert seen["weekly"] is True
    assert seen["start_date"] == today
    assert seen["repeat_until"].year == today.year + 1
    # single event needs a date
    assert (
        "date"
        in meeting_scheduler.run(
            "schedule_meeting", {"title": "One off", "start": "10:00"}, ""
        ).lower()
    )


def test_schedule_meeting_validation():
    assert (
        "title"
        in meeting_scheduler.run(
            "schedule_meeting",
            {"title": "", "date": "2026-12-21", "start": "5:30 PM"},
            "",
        ).lower()
    )
    assert (
        "time"
        in meeting_scheduler.run(
            "schedule_meeting",
            {"title": "X", "date": "2026-12-21", "start": "bad"},
            "",
        ).lower()
    )


def test_schedule_meeting_is_wired_into_the_brain():
    from ultron.server import ultron_brain

    names = {t["function"]["name"] for t in ultron_brain._tools()}
    assert "schedule_meeting" in names
    guard = ultron_brain._guard_prompt()
    assert "schedule_meeting" in guard
