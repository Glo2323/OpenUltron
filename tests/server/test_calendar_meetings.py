"""Calendar date selection and meeting verification through Ultron's tool path."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from tests.desktop_fakes import fake_desktop_control
from ultron.server import assistant_tools, pc_control, ultron_brain


class _Response:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self):
        pass


def _event(
    title: str,
    start: date | datetime,
    *,
    uid: str = "",
    end: date | datetime | None = None,
    location: str = "",
    description: str = "",
    url: str = "",
) -> dict:
    item = {
        "SUMMARY": title,
        "DTSTART": SimpleNamespace(dt=start),
        "UID": uid,
        "LOCATION": location,
        "DESCRIPTION": description,
    }
    if end is not None:
        item["DTEND"] = SimpleNamespace(dt=end)
    if url:
        item["URL"] = url
    return item


def _install_feed(monkeypatch, calendars, response_ids=None):
    """Provide an entirely local ICS/feed double; no calendar URL is contacted."""
    monkeypatch.setenv("GOOGLE_CALENDAR_ICS", "https://calendar.test/mock.ics")
    response_ids = list(response_ids or calendars)
    last_response_id = response_ids[-1]
    calls: list[tuple[datetime, datetime]] = []
    gets: list[str] = []

    def fake_get(url, **_kwargs):
        gets.append(url)
        response_id = response_ids.pop(0) if response_ids else last_response_id
        return _Response(response_id.encode())

    class _Calendar:
        @staticmethod
        def from_ical(content):
            return calendars[content.decode()]

    class _Recurring:
        def __init__(self, calendar):
            self.calendar = calendar

        def between(self, start, end):
            calls.append((start, end))
            return self.calendar["events"]

    monkeypatch.setattr(assistant_tools.httpx, "get", fake_get)
    monkeypatch.setitem(sys.modules, "icalendar", SimpleNamespace(Calendar=_Calendar))
    monkeypatch.setitem(
        sys.modules,
        "recurring_ical_events",
        SimpleNamespace(of=lambda calendar: _Recurring(calendar)),
    )
    monkeypatch.setattr(
        assistant_tools,
        "_calendar_timezone",
        lambda: ("America/Chicago", ZoneInfo("America/Chicago")),
    )
    return calls, gets


def test_weekday_selection_resolves_in_the_calendar_timezone():
    monday = date(2026, 12, 28)
    tuesday = date(2026, 12, 22)
    zone = ZoneInfo("America/Chicago")
    assert assistant_tools._day("Monday", today=tuesday, zone=zone) == monday
    assert assistant_tools._day("next monday", today=tuesday, zone=zone) == monday
    assert assistant_tools._day("Tuesday", today=tuesday, zone=zone) == tuesday
    assert assistant_tools._day("this monday", today=tuesday, zone=zone) == date(
        2026, 12, 21
    )
    assert assistant_tools._day("this monday", today=monday, zone=zone) == monday


def test_unsorted_feed_is_filtered_and_returned_chronologically(monkeypatch):
    events = [
        _event("Later", datetime(2026, 1, 13, 18, tzinfo=timezone.utc), uid="later"),
        _event("Earlier", datetime(2026, 1, 13, 15, tzinfo=timezone.utc), uid="early"),
        _event(
            "Other day",
            datetime(2026, 1, 14, 15, tzinfo=timezone.utc),
            uid="other",
        ),
    ]
    _install_feed(monkeypatch, {"feed": {"events": events}})

    result = assistant_tools.calendar_events("2026-01-13")

    assert [event["title"] for event in result] == ["Earlier", "Later"]
    assert all(event["timezone"] == "America/Chicago" for event in result)


def test_utc_event_is_converted_to_chicago_wall_time(monkeypatch):
    event = _event(
        "UTC invite",
        datetime(2026, 1, 13, 16, 0, tzinfo=timezone.utc),
        uid="utc",
    )
    _install_feed(monkeypatch, {"feed": {"events": [event]}})

    result = assistant_tools.calendar_events("2026-01-13")[0]

    assert result["start"] == "2026-01-13T10:00:00-06:00"
    assert result["when"] == "Tue 13 Jan 10:00 AM CST"


def test_utc_midnight_crossing_uses_the_local_calendar_date(monkeypatch):
    crossing = _event(
        "Late Chicago meeting",
        datetime(2026, 3, 10, 4, 30, tzinfo=timezone.utc),
        uid="crossing",
    )
    calls, _gets = _install_feed(monkeypatch, {"feed": {"events": [crossing]}})

    march_nine = assistant_tools.calendar_events("2026-03-09")
    march_ten = assistant_tools.calendar_events("2026-03-10")

    assert [event["title"] for event in march_nine] == ["Late Chicago meeting"]
    assert march_ten == []
    start, end = calls[0]
    assert start.isoformat() == "2026-03-09T00:00:00-05:00"
    assert end.isoformat() == "2026-03-10T00:00:00-05:00"


def test_calendar_lookup_refreshes_instead_of_returning_stale_feed(monkeypatch):
    calendars = {
        "first": {
            "events": [
                _event(
                    "Old title",
                    datetime(2026, 1, 13, 15, tzinfo=timezone.utc),
                )
            ]
        },
        "second": {
            "events": [
                _event(
                    "Updated title",
                    datetime(2026, 1, 13, 15, tzinfo=timezone.utc),
                )
            ]
        },
    }
    _calls, gets = _install_feed(
        monkeypatch, calendars, response_ids=["first", "second"]
    )

    first = assistant_tools.calendar_events("2026-01-13")
    second = assistant_tools.calendar_events("2026-01-13")

    assert first[0]["title"] == "Old title"
    assert second[0]["title"] == "Updated title"
    assert len(gets) == 2


def test_no_events_on_selected_local_date_returns_an_empty_list(monkeypatch):
    event = _event(
        "Previous day",
        datetime(2026, 1, 13, 4, 0, tzinfo=timezone.utc),
        uid="previous",
    )
    _install_feed(monkeypatch, {"feed": {"events": [event]}})

    assert assistant_tools.calendar_events("2026-01-13") == []
    result = assistant_tools.run(
        "calendar_events", {"day": "2026-01-13"}, "what is on my calendar"
    )
    assert result["data"]["status"] == "no_events"
    assert result["data"]["events"] == []


def test_exact_event_id_selection_revalidates_the_occurrence(monkeypatch):
    events = [
        _event(
            "Standup",
            datetime(2026, 1, 13, 15, tzinfo=timezone.utc),
            uid="standup-a",
        ),
        _event(
            "Planning",
            datetime(2026, 1, 13, 16, tzinfo=timezone.utc),
            uid="planning",
        ),
    ]
    _install_feed(monkeypatch, {"feed": {"events": events}})
    complete = assistant_tools.calendar_events("2026-01-13")

    selected_result = assistant_tools.run(
        "calendar_events",
        {"day": "2026-01-13", "event_id": complete[1]["event_id"]},
        "find that event",
    )
    vanished_result = assistant_tools.run(
        "calendar_events",
        {"day": "2026-01-13", "event_id": "not-a-current-event"},
        "find that event",
    )

    assert selected_result["data"]["status"] == "event_found"
    assert [event["title"] for event in selected_result["data"]["events"]] == [
        "Planning"
    ]
    assert vanished_result["data"]["status"] == "event_not_found"
    assert vanished_result["data"]["events"] == []


def test_tied_start_times_have_order_independent_stable_selection(monkeypatch):
    first = _event(
        "Alpha",
        datetime(2026, 1, 13, 15, tzinfo=timezone.utc),
        uid="alpha",
    )
    second = _event(
        "Beta",
        datetime(2026, 1, 13, 15, tzinfo=timezone.utc),
        uid="beta",
    )
    calendars = {
        "one": {"events": [second, first]},
        "two": {"events": [first, second]},
    }
    _install_feed(monkeypatch, calendars, response_ids=["one", "two"])

    one = assistant_tools.calendar_events("2026-01-13")
    two = assistant_tools.calendar_events("2026-01-13")

    assert [(event["title"], event["event_id"]) for event in one] == [
        (event["title"], event["event_id"]) for event in two
    ]


def _verify_via_ultron(
    monkeypatch, observation, *, title="Design review", url="https://teams.test/join"
):
    from ultron import owner_lock

    monkeypatch.setattr(owner_lock, "allowed", lambda _name: True)
    fake_desktop_control(
        monkeypatch,
        SimpleNamespace(run=lambda name, args, said: observation, NAMES=set()),
    )
    raw = ultron_brain._run_tool_raw(
        "calendar-regression",
        "verify_meeting_join",
        {"app": "Edge", "event_title": title, "join_url": url},
        "verify the meeting",
    )
    return json.loads(raw)


def test_link_open_failure_is_reported_as_failed_not_opened(monkeypatch):
    result = _verify_via_ultron(
        monkeypatch,
        {"page": {"window": "Edge", "text": ["This site can't be reached"]}},
    )

    assert result["status"] == "failed"


def test_browser_refusal_does_not_claim_that_a_meeting_link_opened(monkeypatch):
    monkeypatch.setattr(pc_control, "_switch_to_tab", lambda _site: False)
    monkeypatch.setattr(pc_control, "_showing", lambda _site: False)
    monkeypatch.setattr(pc_control.webbrowser, "open", lambda _url: False)

    result = pc_control.run(
        "open_website",
        {"url_or_search": "https://teams.test/join"},
        "open teams.test",
    )

    assert "Failed to open" in result


def test_approved_meeting_url_open_reports_browser_refusal(monkeypatch):
    monkeypatch.setattr(pc_control.webbrowser, "open", lambda _url: False)
    monkeypatch.setattr(pc_control, "_switch_to_tab", lambda _site: False)
    monkeypatch.setattr(pc_control, "_showing", lambda _site: False)

    pending = pc_control.run(
        "open_website",
        {"url_or_search": "https://teams.test/join"},
        "join my next meeting",
    )
    result = pc_control.execute(pending["action"], pending["args"])

    assert "confirm" in pending
    assert "Failed to open" in result


def test_verifier_distinguishes_event_link_and_prejoin_states(monkeypatch):
    observations = (
        (
            {"page": {"window": "Outlook", "text": ["Design review"]}},
            "event_found",
        ),
        (
            {"page": {"window": "Edge", "text": ["https://teams.test/join"]}},
            "link_opened",
        ),
        (
            {
                "page": {
                    "window": "Microsoft Teams",
                    "text": ["Join now", "Camera preview"],
                }
            },
            "join_screen_shown",
        ),
    )
    for observation, expected in observations:
        result = _verify_via_ultron(monkeypatch, observation)
        assert result["status"] == expected


def test_verified_join_is_reported_only_from_explicit_meeting_ui(monkeypatch):
    result = _verify_via_ultron(
        monkeypatch,
        {
            "page": {
                "window": "Microsoft Teams",
                "elements": ["#1 Button Leave meeting", "#2 Button Participants"],
                "text": ["You're in the meeting"],
            }
        },
    )

    assert result["status"] == "joined"
    assert "explicit joined state" in result["evidence"]


def test_prejoin_or_negative_text_never_counts_as_joined():
    result = assistant_tools._meeting_state(
        {"page": {"text": ["You're not in the meeting yet"]}}
    )

    assert result["status"] == "unverified"
    controls = assistant_tools._meeting_state(
        {"page": {"elements": ["Leave", "Mute", "Participants"]}}
    )
    assert controls["status"] == "joined"


def test_meeting_verifier_is_read_only_and_advertised_to_ultron():
    tool = next(
        item
        for item in assistant_tools.TOOLS
        if item["function"]["name"] == "verify_meeting_join"
    )

    assert "read-only" in tool["function"]["description"]
    assert "verify_meeting_join" in assistant_tools.NAMES


def test_reply_interface_uses_fresh_verifier_before_reporting_meeting_state(
    monkeypatch,
):
    from ultron import owner_lock
    from ultron.server import learning_memory

    observation = {
        "page": {
            "window": "Microsoft Teams",
            "text": ["Join now", "Camera preview"],
        }
    }
    monkeypatch.setattr(owner_lock, "allowed", lambda _name: True)
    fake_desktop_control(
        monkeypatch, SimpleNamespace(run=lambda *_args: observation, NAMES=set())
    )
    monkeypatch.setattr(ultron_brain, "_instant", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    monkeypatch.setattr(learning_memory, "context", lambda: "")
    monkeypatch.setattr(learning_memory, "observe", lambda *_args, **_kwargs: None)
    tool_result: list[str] = []
    monkeypatch.setattr(
        ultron_brain,
        "_run_tool",
        lambda conv, name, args, said="": (
            tool_result.append(ultron_brain._run_tool_raw(conv, name, args, said))
            or tool_result[-1]
        ),
    )
    rounds = {"count": 0}

    def chat_stream(_convo, *_args, **_kwargs):
        rounds["count"] += 1
        if rounds["count"] == 1:
            return_value = {
                "content": "",
                "tool_calls": [
                    {
                        "id": "verify-1",
                        "type": "function",
                        "function": {
                            "name": "verify_meeting_join",
                            "arguments": json.dumps(
                                {
                                    "app": "Teams",
                                    "event_title": "Design review",
                                    "join_url": "https://teams.test/join",
                                }
                            ),
                        },
                    }
                ],
            }
            if False:
                yield
            return return_value
        answer = "The join screen is shown; you are not joined yet."
        yield answer
        return {"content": answer}

    monkeypatch.setattr(ultron_brain, "_chat_stream", chat_stream)
    answer = "".join(
        item
        for item in ultron_brain.reply_events(
            "calendar-ui-fixture",
            [{"role": "user", "content": "verify the meeting join screen"}],
        )
        if isinstance(item, str)
    )

    assert json.loads(tool_result[0])["status"] == "join_screen_shown"
    assert "not joined yet" in answer
    assert rounds["count"] == 2


def test_request_timezone_overrides_configured_calendar_timezone(monkeypatch):
    from ultron.core import config
    from ultron.prompt.time_context import reset_request_timezone, set_request_timezone

    monkeypatch.setattr(
        config,
        "load_config",
        lambda: SimpleNamespace(
            system_prompt=SimpleNamespace(timezone="America/Chicago")
        ),
    )
    token = set_request_timezone("Asia/Tokyo")
    try:
        name, zone = assistant_tools._calendar_timezone()
    finally:
        reset_request_timezone(token)

    assert name == "Asia/Tokyo"
    assert zone == ZoneInfo("Asia/Tokyo")
