"""Outlook's calendar, against a stand-in window that behaves as the real one did."""

import re
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.desktop_fakes import fake_desktop_control
from ultron.server import (
    assistant_tools,
    meeting_scheduler,
    outlook_calendar,
    ultron_brain,
    watchful,
)

MONDAY = date(2027, 1, 4)


def long(day):
    return f"{day:%B} {day.day}, {day.year}"


def span(first, last):
    if first == last:
        return long(first)
    if first.month == last.month:
        return f"{first:%B} {first.day}–{last.day}, {last.year}"
    year = f", {first.year}" if first.year != last.year else ""
    return f"{first:%B} {first.day}{year} – {long(last)}"


class Node:
    AutomationId = ""

    def __init__(self, name, kind="Button", act=None, on=False):
        self.Name, self.ControlTypeName = name, f"{kind}Control"
        self.act, self.on, self.text = act, on, None


class Event:
    def __init__(self, title, day, start="", end="", **more):
        self.title, self.day, self.start, self.end = title, day, start, end
        self.by = more.get("by", "")
        self.repeats = more.get("repeats", False)
        self.raw = more.get("raw", "")

    def name(self):
        when = f"{self.start} to {self.end}" if self.start else "all day event"
        parts = [self.title, when, f"{self.day:%A}, {long(self.day)}"]
        parts += [f"By {self.by}"] if self.by else []
        parts += ["Busy"] + (["Recurring event"] if self.repeats else [])
        return self.raw or ", ".join(parts)


class Outlook:
    """Windows 1 (the calendar) and 2 (an event's form)."""

    def __init__(self, events, open_=True):
        self.events, self.view, self.first = events, "Work week", MONDAY
        self.title = "Calendar - ME - Outlook" if open_ else ""
        self.minimized, self.log = False, []
        self.card = self.menu = self.dialog = self.form = None
        self.guests = self.sure = False

    def days(self):
        size = {"Work week": 4, "Week": 6, "Day": 0}[self.view]
        return self.first, self.first + timedelta(days=size)

    def press(self, node):
        node.act()

    def set(self, **values):
        self.__dict__.update(values)

    def turn(self, days):
        self.first += timedelta(days=days)

    def delete(self):
        self.events.remove(self.card)
        self.card = self.menu = self.dialog = None

    def edit(self):
        e = self.card
        self.form = {"Add title": e.title, "Start date": e.day, "Start time": e.start,
                     "End time": e.end, "event": e, "open": False}  # fmt: skip
        self.card = self.menu = None

    def new(self):
        self.form = {"Add title": "", "Start date": self.first, "Start time": "8:00 AM",
                     "End time": "8:30 AM", "event": None, "open": False}  # fmt: skip

    def save(self):
        f, self.form = self.form, None
        self.saved = f
        e = f["event"] or Event("", self.first)
        if not f["event"]:
            self.events.append(e)
        e.title, e.day = f["Add title"], f["Start date"]
        e.start, e.end = f["Start time"], f["End time"]

    def nodes(self):
        first, last = self.days()
        shown = [e for e in self.events if first <= e.day <= last]
        step = 7
        out = [Node(v, act=lambda v=v: self.set(view=v), on=v == self.view)
               for v in ("Work week", "Week")]  # fmt: skip
        out += [
            Node(f"{span(first, last)}, Jump to a specific date or date range."),
            Node(f"Loaded {len(shown)} events in 5 selected calendars "
                 f"{span(first, last)}.", "Text"),
            Node("Go to next month X", act=lambda: 1 / 0),  # at the side
            Node("Go to next week X", act=lambda: self.turn(step)),
            Node("Go to previous week X", act=lambda: self.turn(-step)),
            Node("New event", act=self.new),
        ]  # fmt: skip
        out += [Node(e.name(), act=lambda e=e: self.set(card=e)) for e in shown]
        menu = Node("This event", "MenuItem", lambda: self.menu())
        if self.card:
            go = {"Edit": self.edit, "Delete": lambda: self.set(dialog=True)}
            for name, act in go.items():
                later = self.card.repeats
                out.append(Node(name, act=(lambda a=act: self.set(menu=a))
                                if later else act))  # fmt: skip
        out += [menu] if self.menu else []
        if self.dialog:
            out += [Node("Are you sure you want to delete this event?", "Text"),
                    Node("Delete", act=self.delete)]  # fmt: skip
        return out

    def form_nodes(self):
        f = self.form
        if not f:
            return []
        d = f["Start date"]
        when = f"{d:%a} {d.month}/{d.day}/{d.year} {f['Start time']} - {f['End time']}"
        if self.sure:
            return [Node("OK", act=lambda: self.set(form=None, sure=False))]
        if not f["open"]:
            return [
                Node("Add title", "Edit"),
                Node("Series", "RadioButton", lambda: f.update(series=set())),
                Node(when, act=lambda: f.update(open=True)),
                Node("Send" if self.guests else "Save", act=self.save),
            ]
        out = [Node(n, "ComboBox") for n in ("Start date", "Start time", "End time")]
        if "series" in f:

            def flip(name):
                f["series"] ^= {name}

            for n in meeting_scheduler._DAY_NAMES:
                out.append(Node(n, "ListItem", lambda n=n: flip(n), n in f["series"]))
            until = f.get("until", date(2027, 6, 1))
            line = f"Occurs every week until {until:%b} {until.day}, {until.year}"
            out.append(Node(line, act=lambda: f.update(month=date(2027, 1, 1))))
        if month := f.get("month"):
            later = (month + timedelta(days=31)).replace(day=1)
            pick = f.update
            out += [
                Node(f"{month:%B %Y}, select to change the month"),
                Node("Go to next month X", act=lambda: pick(month=later)),
                Node(
                    f"18, {month:%B}, {month.year}",
                    act=lambda: pick(until=month.replace(day=18), month=None),
                ),
            ]
        return out

    def fill(self, node, text):
        if node.Name == "Start date":
            text = datetime.strptime(text, "%m/%d/%Y").date()
        self.form[node.Name] = text


class Page:
    app: Outlook

    def __init__(self, hwnd):
        self.hwnd = hwnd

    def nodes(self):
        return self.app.nodes() if self.hwnd == 1 else self.app.form_nodes()

    def press(self, node):
        self.app.press(node)

    def fill(self, node, text):
        self.app.fill(node, text)

    def is_on(self, node):
        return node.on

    def escape(self):
        if self.hwnd == 2:
            self.app.form.update(open=False)
            return
        self.app.card = self.app.menu = None


@pytest.fixture
def outlook(monkeypatch):
    def start(*events, open_=True):
        app = Page.app = Outlook(list(events), open_)

        def windows():
            return ([(1, app.title)] if app.title else []) + (
                [(2, "X - Meeting - Calendar - ME")] if app.form else []
            )

        def close(hwnd):
            app.log.append(f"close {hwnd}")
            app.set(**({"title": ""} if hwnd == 1 else {"sure": True}))

        def launch():
            app.log.append("open")
            app.title = "Calendar - ME - Outlook"

        for name, fake in {
            "Page": Page,
            "available": lambda: True,
            "_automation": nullcontext,
            "_minimized": lambda h: app.minimized,
            "_show_quietly": lambda h: app.log.append("show"),
            "_minimize": lambda h: app.log.append("minimize"),
            "_close": close,
            "_front": lambda: 9,
            "_give_back": lambda *a: None,
            "_launch": launch,
        }.items():
            monkeypatch.setattr(outlook_calendar, name, fake)
        monkeypatch.setattr(meeting_scheduler, "_olk_windows", windows)
        return app

    monkeypatch.setattr(outlook_calendar, "_seen", {"at": 0.0, "full": 0.0, "days": {}})
    monkeypatch.setattr(outlook_calendar.time, "sleep", lambda s: None)
    monkeypatch.delenv("GOOGLE_CALENDAR_ICS", raising=False)
    return start


def test_what_an_event_is_called():
    event = outlook_calendar.parse_event(
        "Exam icon, Plan, part 2, 8:30 AM to 9:00 AM, Monday, January 4, 2027, "
        "Room 1, Floor 2, By A Person, Busy, Recurring event"
    )
    assert event["title"] == "Plan, part 2" and event["day"] == MONDAY
    assert event["place"] == "Room 1, Floor 2" and event["organiser"] == "A Person"
    assert event["repeats"] and event["shown_as"] == "Busy"
    assert f"{event['begins']:%H:%M}-{event['ends']:%H:%M}" == "08:30-09:00"
    assert event["begins"].tzinfo
    whole = outlook_calendar.parse_event(
        "Trip, all day event, Friday, January 1, 2027, Free"
    )
    assert whole["all_day"] and whole["begins"] is None and not whole["repeats"]
    for other in ("Go to next week January 4–8, 2027", "Save", "January 4–10, 2027"):
        assert outlook_calendar.parse_event(other) is None


@pytest.mark.parametrize("first, last", [
    (date(2027, 1, 4), date(2027, 1, 10)), (date(2026, 11, 30), date(2026, 12, 6)),
    (date(2026, 12, 28), date(2027, 1, 3)), (date(2026, 12, 31), date(2026, 12, 31)),
])  # fmt: skip
def test_which_days_a_page_shows(first, last):
    text = f"{span(first, last)}, Jump to a specific date or date range."
    assert outlook_calendar.parse_range(text) == (first, last)
    assert outlook_calendar.parse_range("January 2027, Jump to a specific date") is None


def test_reading_turns_to_the_day_and_back(outlook):
    sunday = MONDAY + timedelta(days=20)
    app = outlook(Event("Far", sunday, "1:00 PM", "2:00 PM"),
                  Event("Near", MONDAY, "1:00 PM", "2:00 PM"))  # fmt: skip
    found = assistant_tools.calendar_events(sunday.isoformat())
    assert [e["title"] for e in found] == ["Far"]
    assert datetime.fromisoformat(found[0]["start"]).tzinfo
    assert (app.view, app.first, app.log) == ("Work week", MONDAY, [])
    event_id = found[0]["event_id"]
    assert assistant_tools.calendar_events(sunday.isoformat(), 1, event_id) == found


def test_closed_outlook_is_closed_again_and_open_outlook_stays(outlook):
    app = outlook(Event("A", MONDAY, "1:00 PM", "2:00 PM"), open_=False)
    assert len(outlook_calendar.read(MONDAY)) == 1
    assert app.log == ["open", "close 1"]
    app = outlook(Event("A", MONDAY, "1:00 PM", "2:00 PM"))
    app.minimized = True
    outlook_calendar.read(MONDAY)
    assert app.log == ["show", "minimize"]


def test_an_event_it_cannot_read_is_not_kept_quiet(outlook):
    outlook(Event("Odd", MONDAY, raw="Odd, from Monday to Wednesday"))
    found = assistant_tools.run("calendar_events", {"day": "2027-01-04"}, "")
    assert "1 event(s)" in found["data"]["note"]


def test_moving_keeps_the_length_and_the_others(outlook):
    app = outlook(Event("Call", MONDAY, "1:00 PM", "1:45 PM"),
                  Event("Lunch", MONDAY, "12:00 PM", "1:00 PM"))  # fmt: skip
    said = outlook_calendar.run(
        "change_meeting",
        {"title": "call", "day": "2027-01-04", "new_date": "2027-01-05",
         "new_start": "3 PM"}, "",
    )  # fmt: skip
    assert "It is now “Call” on Tuesday 05 January, 3:00 PM" in said
    call, lunch = app.events
    assert (call.day.day, call.start, call.end) == (5, "3:00 PM", "3:45 PM")
    assert lunch.start == "12:00 PM" and app.form is None


@pytest.mark.parametrize("repeats", [False, True])
def test_deleting_waits_for_a_yes(outlook, repeats):
    app = outlook(Event("Call", MONDAY, "1:00 PM", "1:45 PM", repeats=repeats),
                  Event("Call", MONDAY + timedelta(days=1), "1:00 PM", "1:45 PM",
                        repeats=repeats))  # fmt: skip
    asked = outlook_calendar.run(
        "cancel_meeting", {"title": "Call", "day": "2027-01-04"}, ""
    )
    assert "“Call” on Monday 04 January, 1:00 PM" in asked["confirm"]
    assert ("Only that one day" in asked["confirm"]) is repeats
    assert len(app.events) == 2
    done = outlook_calendar.execute(asked["action"], asked["args"])
    assert done.startswith("Deleted “Call”") and "changed too" not in done
    assert [e.day.day for e in app.events] == [5]


def test_meetings_with_other_people_are_left_alone(outlook):
    app = outlook(Event("Board", MONDAY, "1:00 PM", "2:00 PM", by="Someone"))
    which = {"title": "Board", "day": "2027-01-04"}
    for name in ("cancel_meeting", "change_meeting"):
        said = outlook_calendar.run(name, {**which, "new_start": "3 PM"}, "")
        assert "left it alone" in said
    app = outlook(Event("Mine", MONDAY, "1:00 PM", "2:00 PM"))
    app.guests = True
    said = outlook_calendar.run(
        "change_meeting", {"title": "Mine", "day": "2027-01-04", "new_start": "3 PM"},
        "",
    )  # fmt: skip
    assert "has guests" in said and app.events[0].start == "1:00 PM"
    assert app.form is None  # nothing left half done


def test_two_of_the_same_name_need_a_time(outlook):
    outlook(Event("Call", MONDAY, "1:00 PM", "1:45 PM"),
            Event("Call", MONDAY, "3:00 PM", "3:45 PM"))  # fmt: skip
    which = {"title": "Call", "day": "2027-01-04"}
    assert "More than one" in outlook_calendar.run("cancel_meeting", which, "")
    asked = outlook_calendar.run("cancel_meeting", {**which, "start": "15:00"}, "")
    assert "3:00 PM" in asked["confirm"]


def test_a_new_meeting_is_looked_up_after_saving(outlook):
    app = outlook()
    ask = {"title": "New", "date": "2027-01-12", "start": "9:00", "end": "10:00"}
    said = meeting_scheduler.run("schedule_meeting", ask, "")
    assert said.startswith('Scheduled "New"')
    assert (app.events[0].day.day, app.events[0].start) == (12, "9:00 AM")
    assert app.first == MONDAY


def test_heads_ups_dont_disturb(outlook, monkeypatch):
    app = outlook(Event("A", MONDAY, "1:00 PM", "2:00 PM"),
                  Event("Canceled: B", MONDAY, "3:00 PM", "4:00 PM"))  # fmt: skip
    app.minimized = True
    look = outlook_calendar.upcoming
    assert look(MONDAY, 5.0, False) == [] and look(MONDAY, 999.0, True) == []
    assert app.log == []
    assert [e["title"] for e in look(MONDAY, 999.0, False)] == ["A"]
    assert app.log == ["show", "minimize"]
    look(MONDAY, 999.0, False)
    assert len(app.log) == 2  # once an hour is enough
    app.minimized = False
    app.events[0].start = "1:30 PM"
    assert look(MONDAY, 5.0, False)[0]["begins"].minute == 30  # it is on the screen
    monkeypatch.setattr(
        watchful, "_state", {"looked": 0.0, "calendar": 0.0, "events": []}
    )
    monkeypatch.setattr(
        outlook_calendar, "upcoming", lambda *a: look(MONDAY, 5.0, False)
    )
    assert [e["title"] for e in watchful._events()] == ["A"]


def test_schedule_questions_dont_read_the_screen(outlook, monkeypatch):
    names = {t["function"]["name"] for t in ultron_brain._all_tools()}
    assert {"change_meeting", "cancel_meeting", "schedule_meeting"} <= names
    assert re.search("cancel_meeting", ultron_brain._guard_prompt())
    outlook()
    asked = []
    monkeypatch.setattr(ultron_brain, "desktop_control_enabled", lambda: True)
    monkeypatch.setattr(ultron_brain, "_run_tool", lambda *a: asked.append(a) or "")
    assert ultron_brain._prefetch("c", "what's my next meeting?") is None
    assert not asked


def test_a_weekly_meeting_gets_its_days_and_its_end(outlook):
    app = outlook()
    ask = {"title": "Class", "date": "2027-01-05", "start": "9:00", "repeat": "weekly",
           "repeat_days": ["TU", "TH"], "repeat_until": "2027-03-18"}  # fmt: skip
    assert "Tuesday, Thursday" in meeting_scheduler.run("schedule_meeting", ask, "")
    assert app.saved["series"] == {"Tuesday", "Thursday"}
    assert app.saved["until"] == date(2027, 3, 18)


def test_the_keyboard_goes_back_to_the_user(monkeypatch):
    focused = []
    fake_desktop_control(monkeypatch, SimpleNamespace(focus=focused.append))
    monkeypatch.setattr(outlook_calendar, "_minimized", lambda h: False)
    for now, count in ((9, 0), (1, 1)):  # the user's own window, then Outlook
        monkeypatch.setattr(outlook_calendar, "_front", lambda now=now: now)
        outlook_calendar._give_back(9, 1)
        assert len(focused) == count
