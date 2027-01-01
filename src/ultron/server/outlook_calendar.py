"""The user's schedule in the new Outlook app, signed in as they are.

The new Outlook has no automation interface, so this reads and presses its own controls
through Windows UI Automation, without the mouse or keyboard. Outlook that was closed is
opened and closed again; one that was open stays open, on the page it showed.

Only events without guests are changed or cancelled here: anything else would send mail
to other people.
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from ultron.server import meeting_scheduler

logger = logging.getLogger(__name__)

NAMES = {"change_meeting", "cancel_meeting"}
_S = {"type": "string"}
_WHICH = {
    "title": {**_S, "description": "The meeting's title as the calendar shows it"},
    "day": {
        **_S,
        "description": "Its day now: 'today', 'tomorrow', a weekday or YYYY-MM-DD",
    },
    "start": {
        **_S,
        "description": "Its start time now; only needed if the title is there twice",
    },
}
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "change_meeting",
            "description": (
                "Move or rename a meeting on the user's Outlook calendar. Give only "
                "what changes; the length stays the same unless new_end is given. Of a "
                "repeating meeting only that one day changes. Meetings with guests are "
                "refused."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    **_WHICH,
                    "new_title": _S,
                    "new_date": {**_S, "description": "YYYY-MM-DD"},
                    "new_start": {**_S, "description": "'17:30' or '5:30 PM'"},
                    "new_end": {**_S, "description": "'18:00' or '6:00 PM'"},
                },
                "required": ["title", "day"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_meeting",
            "description": (
                "Delete a meeting from the user's Outlook calendar, after they confirm "
                "(this asks them). Of a repeating meeting only that one day goes. "
                "Meetings with guests are refused."
            ),
            "parameters": {
                "type": "object",
                "properties": _WHICH,
                "required": ["title", "day"],
            },
        },
    },
]

FULL_READ_EVERY_S = 3600.0  # for heads-ups, while nobody is using the PC
IDLE_S = 120.0
MAX_STEPS = 60  # pages to turn to a far day
_LOCK = threading.RLock()  # one pair of hands on the window
_seen: dict[str, Any] = {"at": 0.0, "full": 0.0, "days": {}}


class OutlookError(RuntimeError):
    """Something in Outlook isn't as expected. The text is shown to the user."""


# -- what the controls say --------------------------------------------------------

_TIME = r"\d{1,2}:\d{2} [AP]M"
_DATE = r"[A-Z][a-z]+ \d{1,2}, \d{4}"
_TIMED = re.compile(
    rf"^(?P<title>.*), (?P<start>{_TIME}) to (?P<end>{_TIME}), "
    rf"[A-Z][a-z]+day, (?P<date>{_DATE})(?:, (?P<rest>.*))?$",
    re.S,
)
_ALL_DAY = re.compile(
    rf"^(?P<title>.*), all day event, [A-Z][a-z]+day, (?P<date>{_DATE})"
    r"(?:, (?P<rest>.*))?$",
    re.S | re.I,
)
_ICON = re.compile(r"^[A-Z][\w -]{0,40} icon, ")
_REPEATS = ("Recurring event", "Exception to recurring event")
_SHOWN_AS = ("Busy", "Free", "Tentative", "Away", "Out of office", "Working elsewhere")
_RANGE = re.compile(
    r"(?P<m1>[A-Z][a-z]+) (?P<d1>\d{1,2})(?:, (?P<y1>\d{4}))?"
    r"(?:\s*[–-]\s*(?:(?P<m2>[A-Z][a-z]+) )?(?P<d2>\d{1,2}), (?P<y2>\d{4}))?"
)
_LOADED = re.compile(r"Loaded (\d+) events? in .*? calendars? (.*?)\.?")


def _as_date(text: str) -> date:
    return datetime.strptime(text, "%B %d, %Y").date()


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_event(name: str) -> dict[str, Any] | None:
    """One event from the name of its button; None where the name isn't an event's."""
    name = _squash(name)
    found = _TIMED.match(name) or _ALL_DAY.match(name)
    if not found:
        return None
    parts = found.groupdict()
    try:
        day = _as_date(parts["date"])
    except ValueError:
        return None
    rest = (parts["rest"] or "").split(", ")
    repeats = rest[-1] in _REPEATS
    if repeats:
        rest.pop()
    shown_as = rest.pop() if rest and rest[-1] in _SHOWN_AS else ""
    by = next((i for i, part in enumerate(rest) if part.startswith("By ")), None)
    organiser = "" if by is None else ", ".join(rest[by:])[3:]
    place = ", ".join(rest if by is None else rest[:by])
    title = _ICON.sub("", parts["title"]).strip() or "(no title)"
    event: dict[str, Any] = {
        "title": title[:150],
        "day": day,
        "all_day": "start" not in parts,
        "place": place[:80],
        "organiser": organiser[:80],
        "shown_as": shown_as,
        "repeats": repeats,
        "begins": None,
        "ends": None,
    }
    if not event["all_day"]:
        begins = datetime.combine(day, _clock(parts["start"])).astimezone()
        ends = datetime.combine(day, _clock(parts["end"])).astimezone()
        if ends < begins:  # past midnight
            ends = datetime.combine(
                day + timedelta(days=1), _clock(parts["end"])
            ).astimezone()
        event.update(begins=begins, ends=ends)
    return event


def _clock(text: str) -> Any:
    return datetime.strptime(text, "%I:%M %p").time()


def parse_range(name: str) -> tuple[date, date] | None:
    """The days that a text like "January 4–10, 2027" names. None for a whole month."""
    found = _RANGE.fullmatch(_squash(name).split(", Jump to ")[0])
    if not found:
        return None
    p = found.groupdict()
    try:
        last = _as_date(
            f"{p['m2'] or p['m1']} {p['d2'] or p['d1']}, {p['y2'] or p['y1']}"
        )
        first = _as_date(f"{p['m1']} {p['d1']}, {p['y1'] or last.year}")
    except ValueError:
        return None
    return (first, last) if first <= last else None


def label(event: dict[str, Any]) -> str:
    """The event in words, for the user."""
    if event["all_day"]:
        return f"“{event['title']}” on {event['day']:%A %d %B}"
    return f"“{event['title']}” on {event['day']:%A %d %B}, {_hm(event['begins'])}"


def _hm(when: datetime) -> str:
    return f"{when.hour % 12 or 12}:{when:%M} {'AM' if when.hour < 12 else 'PM'}"


# -- Windows ----------------------------------------------------------------------


def _exe() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WindowsApps/olk.exe"


def available() -> bool:
    """Is the new Outlook on this PC, and may Ultron use apps?"""
    from ultron.server import ultron_brain

    if sys.platform != "win32" or not ultron_brain.desktop_control_enabled():
        return False
    return os.path.lexists(_exe()) or bool(_main_windows())


def _main_windows() -> list[int]:
    starts = ("Mail - ", "Calendar - ", "To Do - ", "People - ")
    return [h for h, t in meeting_scheduler._olk_windows() if t.startswith(starts)]


def _title(hwnd: int) -> str:
    return next((t for h, t in meeting_scheduler._olk_windows() if h == hwnd), "")


def _user32() -> Any:
    return ctypes.windll.user32


def _minimized(hwnd: int) -> bool:
    return bool(_user32().IsIconic(hwnd))


def _show_quietly(hwnd: int) -> None:
    _user32().ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE: the user keeps the keyboard


def _front() -> int:
    return int(_user32().GetForegroundWindow() or 0)


def _give_back(front: int, hwnd: int) -> None:
    """Return the keyboard to the user's window if Outlook took it."""
    if front and front != hwnd and _front() in (hwnd, 0) and not _minimized(front):
        from ultron.server import desktop_control

        desktop_control.focus(front)


def _minimize(hwnd: int) -> None:
    _user32().ShowWindow(hwnd, 7)  # SW_SHOWMINNOACTIVE


def _close(hwnd: int) -> None:
    _user32().PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE, as its X button


def _launch() -> None:
    try:
        subprocess.Popen([str(_exe())])
    except OSError:
        from ultron.server import pc_control

        pc_control.run("open_app", {"name": "Outlook"}, "open outlook")


@contextmanager
def _automation() -> Iterator[None]:
    # First: it sets how this thread talks to Windows, which can't be changed after.
    from ultron.server import desktop_control  # noqa: F401, I001

    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        yield


class Page:
    """The controls of one Outlook window."""

    def __init__(self, hwnd: int) -> None:
        self.hwnd = hwnd

    def nodes(self) -> list[Any]:
        """Every control now. Outlook redraws often, so nothing is kept."""
        import uiautomation as auto

        try:
            top = auto.ControlFromHandle(self.hwnd)
            return [c for c, _depth in auto.WalkControl(top, maxDepth=60)]
        except Exception:  # it redrew while being read: the caller looks again
            return []

    def press(self, node: Any) -> None:
        from uiautomation import PatternId

        for pattern, act in (
            (PatternId.InvokePattern, "Invoke"),
            (PatternId.TogglePattern, "Toggle"),
            (PatternId.ExpandCollapsePattern, "Expand"),
            (PatternId.SelectionItemPattern, "Select"),
        ):
            found = node.GetPattern(pattern)
            if found is not None:
                getattr(found, act)()
                return
        raise OutlookError(f"Outlook's {_name(node)!r} can't be pressed.")

    def fill(self, node: Any, text: str) -> None:
        from uiautomation import PatternId

        found = node.GetPattern(PatternId.ValuePattern)
        if found is None:
            raise OutlookError(f"Outlook's {_name(node)!r} can't be filled in.")
        found.SetValue(text)

    def is_on(self, node: Any) -> bool:
        from uiautomation import PatternId

        for pattern, state in (
            (PatternId.TogglePattern, "ToggleState"),
            (PatternId.SelectionItemPattern, "IsSelected"),
        ):
            found = node.GetPattern(pattern)
            if found is not None:
                return bool(getattr(found, state))
        return False

    def escape(self) -> None:
        import uiautomation as auto

        top = auto.ControlFromHandle(self.hwnd)
        for node, _depth in auto.WalkControl(top, maxDepth=12):
            if node.ClassName == "Chrome_RenderWidgetHostHWND":
                for message in (0x0100, 0x0101):  # key down, key up
                    _user32().PostMessageW(node.NativeWindowHandle, message, 0x1B, 0)
                return


# -- finding and pressing -----------------------------------------------------------


def _name(node: Any) -> str:
    try:
        return _squash(node.Name or "")
    except Exception:
        return ""


def _kind(node: Any) -> str:
    try:
        return (node.ControlTypeName or "").removesuffix("Control")
    except Exception:
        return ""


def _until(check: Callable[[], Any], seconds: float, every: float = 0.25) -> Any:
    """What `check` found, once it finds something; its last answer after that time."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            found = check()
        except OutlookError:
            raise
        except Exception:  # a control that went away meanwhile
            found = None
        if found or time.monotonic() >= deadline:
            return found
        time.sleep(every)


def _look(page: Any, name: str, kind: str = "Button") -> Any:
    """The control of this kind whose whole name matches the pattern, or None."""
    want = re.compile(name)
    return next(
        (n for n in page.nodes()
         if want.fullmatch(_name(n)) and _kind(n) == kind), None
    )  # fmt: skip


def _need(page: Any, name: str, what: str, kind: str = "Button", s: float = 8) -> Any:
    found = _until(lambda: _look(page, name, kind), s)
    if not found:
        raise OutlookError(f"I couldn't find {what} in Outlook.")
    return found


def _press(
    page: Any, name: str, what: str, kind: str = "Button", once: bool = False
) -> None:
    """Find it and press it; again if Outlook redrew it in between. `once`: a press that
    must not happen twice, so its failure is reported instead."""
    for last in (once, True):
        try:
            page.press(_need(page, name, what, kind))
            return
        except OutlookError:
            raise
        except Exception as exc:
            if last:
                raise OutlookError(f"Outlook didn't take {what}.") from exc
            time.sleep(0.3)


def _days_of(names: list[str]) -> tuple[date, date] | None:
    """The days on the page, from the button above it."""
    return next(
        (days for n in names if ", Jump to " in n and (days := parse_range(n))), None
    )


def _events_of(named: list[tuple[str, Any]]) -> list[tuple[dict[str, Any], Any]]:
    """The events among these controls. The chosen empty slot looks like one."""
    return [
        (event, node)
        for name, node in named
        if (event := parse_event(name))
        and _kind(node) == "Button"
        and not str(node.AutomationId or "").startswith("selectedInterval")
    ]


class Calendar:
    """Outlook's calendar page, and the way back to how the user left it."""

    def __init__(self, page: Any) -> None:
        self.page = page
        self.steps = 0
        self.view = ""
        self.unread = 0

    # reading

    def range(self) -> tuple[date, date] | None:
        return _days_of([_name(node) for node in self.page.nodes()])

    def events(self) -> list[tuple[dict[str, Any], Any]]:
        return _events_of([(_name(node), node) for node in self.page.nodes()])

    def settled(self) -> list[tuple[dict[str, Any], Any]]:
        """The events once the page has loaded: Outlook's own count and dates agree
        with what is there, and it stays so. An empty page must stay so for longer, as
        it looks the same while loading."""
        before, same = "", 0
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            named = [(_name(n), n) for n in self.page.nodes()]  # one walk: it is slow
            names = [name for name, _n in named]
            says = next((m for n in names if (m := _LOADED.fullmatch(n))), None)
            loading = any(n.startswith("Loading your events") for n in names)
            events = _events_of(named)
            now = str((says and says[0], sorted(str(e) for e, _n in events)))
            same = same + 1 if now == before else 0
            before = now
            if says and not loading and parse_range(says[2]) == _days_of(names):
                missing = int(says[1]) - len(events)
                if same >= (1 if events and not missing else 4):
                    self.unread = max(0, missing)  # names that I can't read yet
                    return events
            time.sleep(0.4)
        raise OutlookError("Outlook's calendar didn't finish loading.")

    # turning pages

    def show(self, day: date) -> None:
        days = self.range()
        if days and days[0] <= day <= days[1]:
            return
        if not self.view:
            views = ("Day", "Work week", "Week", "Month")
            for name in views:
                node = _look(self.page, name)
                if node is not None and self.page.is_on(node):
                    self.view = name
            if self.view != "Week":
                _press(self.page, "Week", "the Week view")
                if not _until(self._whole_week, 8):
                    raise OutlookError("Outlook didn't change to the week view.")
        for _ in range(MAX_STEPS):
            days = _until(self.range, 8)
            if not days:  # a date picker in front hides the page
                self.page.escape()
                days = _until(self.range, 4)
            if not days:
                raise OutlookError("I couldn't read which days Outlook shows.")
            if days[0] <= day <= days[1]:
                return
            self._turn(1 if day > days[1] else -1)
        raise OutlookError(f"{day:%d %B %Y} is too far away for me to page to.")

    def _whole_week(self) -> bool:
        days = self.range()
        return bool(days) and (days[1] - days[0]).days == 6

    def _turn(self, way: int) -> None:
        before = self.range()
        where = "next" if way > 0 else "previous"
        # "week": the small month calendar at the side has such buttons too
        _press(self.page, rf"Go to {where} week .*", f"the {where} page")
        if not _until(lambda: (now := self.range()) and now != before, 8):
            raise OutlookError("Outlook didn't turn the page.")
        self.steps += way
        self.settled()  # until then the buttons of the page before are still there

    def restore(self) -> None:
        while self.steps:
            self._turn(-1 if self.steps > 0 else 1)
        if self.view and self.view != "Week":
            _press(self.page, self.view, f"the {self.view} view")
        self.view = ""

    # one event

    def find(
        self, title: str, day: date, start: str = ""
    ) -> tuple[dict[str, Any], Any]:
        self.show(day)
        want = _squash(title).casefold()
        there = [(e, n) for e, n in self.settled() if e["day"] == day]
        hits = [x for x in there if x[0]["title"].casefold() == want] or [
            x for x in there if want and want in x[0]["title"].casefold()
        ]
        if start:
            at = meeting_scheduler._parse_time(start)
            hits = [x for x in hits if x[0]["begins"] and _hm(x[0]["begins"]) == at]
        if not hits:
            raise OutlookError(f"I don't see “{title}” on {day:%A %d %B} in Outlook.")
        if len(hits) > 1:
            times = "; ".join(label(e) for e, _n in hits[:5])
            raise OutlookError(f"More than one meeting fits: {times}. Which one?")
        return hits[0]


@contextmanager
def session() -> Iterator[Calendar]:
    """Outlook on its calendar. Afterwards it is as the user left it."""
    with _LOCK, _automation():
        windows = _main_windows()
        opened = not windows
        front = _front()
        if opened:
            _launch()
            windows = _until(_main_windows, 60, every=0.5)
            if not windows:
                raise OutlookError("Outlook didn't open.")
        hwnd = windows[0]
        was_minimized = not opened and _minimized(hwnd)
        calendar = Calendar(Page(hwnd))
        came_from = ""
        try:
            if was_minimized:
                _show_quietly(hwnd)  # a minimized page is not kept up to date
            if not _title(hwnd).startswith("Calendar - "):
                came_from = _title(hwnd).split(" - ")[0]
                _press(calendar.page, "Calendar", "the Calendar button")
                if not _until(lambda: _title(hwnd).startswith("Calendar - "), 15):
                    raise OutlookError("Outlook didn't open its calendar.")
            _until(calendar.range, 15)
            yield calendar
        finally:
            try:
                calendar.restore()
                if came_from and not opened:
                    _press(calendar.page, came_from, f"the {came_from} button")
            except Exception:
                logger.warning("Outlook's page couldn't be put back", exc_info=True)
            if opened:
                _close(hwnd)
            elif was_minimized:
                _minimize(hwnd)
            time.sleep(0.3)  # the last press may still bring it forward
            _give_back(front, hwnd)


# -- reading the schedule -----------------------------------------------------------


def public(event: dict[str, Any]) -> dict[str, Any]:
    """In the shape that calendar_events gives for a calendar link."""
    begins, ends = event["begins"], event["ends"]
    start = event["day"].isoformat() if event["all_day"] else begins.isoformat()
    key = f"outlook|{event['title']}|{start}|{event['place']}"
    return {
        "event_id": hashlib.sha256(key.encode("utf-8")).hexdigest()[:24],
        "status": "event_found",
        "title": event["title"],
        "when": f"{event['day']:%a %d %b}"
        if event["all_day"]
        else f"{begins:%a %d %b %I:%M %p}",
        "start": start,
        "end": None if event["all_day"] else ends.isoformat(),
        "timezone": datetime.now().astimezone().tzname() or "",
        "all_day": event["all_day"],
        "location": event["place"],
        "join_url": "",
        "organiser": event["organiser"],
        "repeats": event["repeats"],
        "shown_as": event["shown_as"],
    }


def _keep(events: list[dict[str, Any]], days: list[date], full: bool) -> None:
    for day in days:
        _seen["days"][day] = [e for e in events if e["day"] == day]
    _seen["at"] = time.monotonic()
    if full:
        _seen["full"] = time.monotonic()
        _seen["full_days"] = set(days)


def _sorted(days: list[date]) -> list[dict[str, Any]]:
    """What is known of these days, in order, each event once."""
    found: dict[str, dict[str, Any]] = {}
    for day in days:
        for event in _seen["days"].get(day, []):
            found.setdefault(str(event), event)  # drawn twice in overlapping calendars
    return sorted(
        found.values(),
        key=lambda e: (e["day"], not e["all_day"], str(e["begins"]), e["title"]),
    )


def read(first: date, days: int = 1, max_age: float = 0) -> list[dict[str, Any]]:
    """The events of these days, fresh from Outlook."""
    wanted = [first + timedelta(days=i) for i in range(days)]
    with _LOCK:
        recent = _seen["full"] and time.monotonic() - _seen["full"] < max_age
        if not (recent and _seen.get("full_days", set()).issuperset(wanted)):
            events: list[dict[str, Any]] = []
            unread = 0
            with session() as calendar:
                left = list(wanted)
                while left:
                    calendar.show(left[0])
                    shown = calendar.range()
                    if not shown:
                        raise OutlookError("I couldn't read which days Outlook shows.")
                    events += [e for e, _node in calendar.settled()]
                    unread += calendar.unread
                    left = [d for d in left if not shown[0] <= d <= shown[1]]
            _keep(events, wanted, full=True)
            _seen["unread"] = unread
        return _sorted(wanted)


def unread_note() -> str:
    """What the last reading left out, for an honest answer."""
    count = _seen.get("unread", 0)
    return (
        f"{count} event(s) on that Outlook page could not be read; tell the user to "
        "look at Outlook for them."
        if count
        else ""
    )


def _glance(wanted: list[date]) -> bool:
    """Read the page that is on the screen anyway. False if it has other days."""
    windows = _main_windows()
    if (
        not windows
        or _minimized(windows[0])
        or not _title(windows[0]).startswith("Calendar - ")
    ):
        return False
    with _automation():
        calendar = Calendar(Page(windows[0]))
        shown = calendar.range()
        if not shown or not all(shown[0] <= d <= shown[1] for d in wanted):
            return False
        _keep([e for e, _node in calendar.settled()], wanted, full=False)
    return True


def upcoming(today: date, idle: float | None, quiet: bool) -> list[dict[str, Any]]:
    """Today and tomorrow for the heads-ups, without getting in the user's way.

    What is on the screen is simply read. Otherwise Outlook is looked up at most once an
    hour, while nobody uses the PC; in between, what was seen last still counts.
    """
    wanted = [today, today + timedelta(days=1)]
    with _LOCK:
        for day in [d for d in _seen["days"] if d < today]:
            del _seen["days"][day]
        try:
            if not _glance(wanted):
                due = (
                    not _seen["at"]
                    or today not in _seen["days"]
                    or time.monotonic() - _seen["at"] >= FULL_READ_EVERY_S
                )
                if due and not quiet and idle is not None and idle >= IDLE_S:
                    read(today, 2)
        except Exception as exc:
            logger.warning("Outlook's calendar couldn't be read: %s", exc)
        gone = ("canceled:", "cancelled:")  # still shown after the organiser's mail
        return [e for e in _sorted(wanted) if not e["title"].lower().startswith(gone)]


# -- changing it --------------------------------------------------------------------


def _own(event: dict[str, Any]) -> None:
    if event["organiser"]:
        raise OutlookError(
            f"{label(event)} has other people in it ({event['organiser']} organised "
            "it). Changing it would send them mail, so I left it alone. Please change "
            "it in Outlook yourself."
        )


def _form(before: set[int]) -> Page:
    """The window of an event that was just opened."""

    def new() -> int:
        return next(
            (h for h, _t in meeting_scheduler._olk_windows() if h not in before), 0
        )

    hwnd = _until(new, 12)
    if not hwnd:
        raise OutlookError("Outlook didn't open the meeting's window.")
    return Page(hwnd)


def _discard(form: Page, before: set[int]) -> None:
    """Close an event's window without keeping anything."""
    if form.hwnd in before:
        return
    try:
        _close(form.hwnd)
        _until(lambda: not _title(form.hwnd) or _look(form, "OK"), 4)
        if _title(form.hwnd):  # "Are you sure you want to discard this event?"
            _press(form, "OK", "the OK button")
    except Exception:
        logger.warning("An event window stayed open", exc_info=True)


def _save(form: Page) -> None:
    _seen["full"] = 0.0  # what was read before is out of date now
    if not _until(lambda: _look(form, "Save"), 6):
        if _look(form, "Send"):
            raise OutlookError(
                "That meeting has guests, and saving would send them mail. I left it "
                "as it was; please change it in Outlook yourself."
            )
        raise OutlookError("Outlook doesn't offer to save this meeting.")
    _press(form, "Save", "the Save button", once=True)
    if not _until(lambda: not _title(form.hwnd), 15):
        raise OutlookError("I pressed Save, but the meeting's window is still open.")


_WHEN = r"(?:Occurs every .*|\w{3} \d{1,2}/\d{1,2}/\d{4} .*)"


def _set_times(form: Page, day: date, start: str, end: str, check: bool = True) -> None:
    """Fill in date and times, and make sure the form took them."""
    if meeting_scheduler._time_of_day(end) <= meeting_scheduler._time_of_day(start):
        raise OutlookError("It has to end after it starts, on the same day.")
    when = f"{day.month}/{day.day}/{day.year}"
    _press(form, _WHEN, "the date and time")
    for field, text in (("Start date", when), ("Start time", start), ("End time", end)):
        _until(lambda f=field: _look(form, f, "ComboBox"), 6)
        box = _need(form, field, f"the {field.lower()} field", "ComboBox")
        form.fill(box, text)
        time.sleep(0.4)  # Outlook moves the other fields along
    want = f"{when} {start} - {end}"
    if check:
        _close_panel(form)
    if check and not _until(
        lambda: any(want in _name(n).replace("–", "-") for n in form.nodes()), 5
    ):
        raise OutlookError("Outlook didn't take the date or time.")


def _close_panel(form: Page) -> None:
    """Close the date panel, which hides the date line and Save while it is open."""
    for _ in range(3):  # a month picker on top of it takes the first Escape
        if not _look(form, "Start date", "ComboBox"):
            return
        form.escape()
        _until(lambda: not _look(form, "Start date", "ComboBox"), 2)


def _verified(calendar: Calendar, title: str, day: date, start: str) -> None:
    def there() -> bool:
        return any(
            e["title"] == title and e["day"] == day and _hm(e["begins"]) == start
            for e, _node in calendar.events()
            if e["begins"]
        )

    calendar.show(day)
    if not _until(there, 15, every=0.5):
        raise OutlookError(
            f"I saved “{title}”, but I don't see it at the right time in Outlook. "
            "Please check it there."
        )


def _card_button(
    calendar: Calendar, event: dict[str, Any], node: Any, what: str
) -> None:
    """Open the event's card and press Edit or Delete for this one day."""
    calendar.page.press(node)
    if not _until(lambda: _look(calendar.page, what), 6):
        calendar.page.escape()
        raise OutlookError(f"Outlook doesn't let me change {label(event)}.")
    _press(calendar.page, what, f"the {what} button", once=True)
    if event["repeats"]:
        _press(calendar.page, "This event", "“This event”", kind="MenuItem", once=True)


def create(
    *,
    title: str,
    start_date: date,
    start_time: str,
    end_time: str,
    weekly: bool,
    weekdays: list[int],
    repeat_until: date | None,
    no_end_date: bool = False,
    notes: str = "",
) -> None:
    with session() as calendar:
        before = {h for h, _t in meeting_scheduler._olk_windows()}
        _press(calendar.page, "New event", "the New event button")
        form = _form(before)
        try:
            form.fill(_need(form, "Add title", "the title field", "Edit"), title)
            if weekly:
                _press(form, "Series", "the Series option", kind="RadioButton")
            _set_times(form, start_date, start_time, end_time, check=not weekly)
            if weekly:
                _set_repeat(form, weekdays, repeat_until, no_end_date)
                _close_panel(form)
            if notes:
                form.fill(_need(form, "Event body", "the notes field", "Edit"), notes)
            _save(form)
        except BaseException:
            _discard(form, before)
            raise
        _verified(calendar, title, start_date, start_time)


def _set_repeat(
    form: Page, weekdays: list[int], until: date | None, no_end: bool
) -> None:
    for number, day in enumerate(meeting_scheduler._DAY_NAMES):
        node = _need(form, day, f"{day} in the repeat days", "ListItem")
        if form.is_on(node) != (number in weekdays):
            form.press(node)
            time.sleep(0.2)
    if no_end:
        if _look(form, "Remove end date"):
            _press(form, "Remove end date", "“Remove end date”")
    elif until:
        _press(form, r"Occurs every .* until .*", "the repeat's end date")
        _pick_month(form, until)
        day = rf"{until.day}, {until:%B}, {until.year}"
        _press(form, day, f"{until:%d %B %Y} in the month")
        ends = rf"Occurs every .* until {until:%b} {until.day}, {until.year}"
        if not _until(lambda: _look(form, ends), 5):
            raise OutlookError("Outlook didn't take the end date.")


def _pick_month(form: Page, want: date) -> None:
    """Turn the open month picker to this month."""
    head = r"([A-Z][a-z]+ \d{4}), select to change the month"
    for _ in range(MAX_STEPS):
        name = _name(_need(form, head, "the month picker"))
        shown = datetime.strptime(name.split(",")[0], "%B %Y").date()
        if shown == want.replace(day=1):
            return
        where = "next" if shown < want else "previous"
        _press(form, rf"Go to {where} month .*", f"the {where} month")
        _until(lambda n=name: not _look(form, re.escape(n)), 4)
    raise OutlookError(f"{want:%d %B %Y} is too far away for me to pick.")


def change(
    title: str,
    day: date,
    start: str = "",
    *,
    new_title: str = "",
    new_day: date | None = None,
    new_start: str = "",
    new_end: str = "",
) -> str:
    with session() as calendar:
        event, node = calendar.find(title, day, start)
        _own(event)
        moves = bool(new_day or new_start or new_end)
        if moves and event["all_day"]:
            raise OutlookError("I can only rename whole-day events, not move them.")
        before = {h for h, _t in meeting_scheduler._olk_windows()}
        old = label(event)
        _card_button(calendar, event, node, "Edit")
        form = _form(before)
        name = new_title or event["title"]
        on = new_day or event["day"]
        at = "" if event["all_day"] else new_start or _hm(event["begins"])
        try:
            if new_title:
                form.fill(_need(form, "Add title", "the title", "Edit"), new_title)
            if moves:
                length = int((event["ends"] - event["begins"]).total_seconds() // 60)
                until = new_end or (
                    meeting_scheduler._add_minutes(at, length)
                    if new_start
                    else _hm(event["ends"])
                )
                _set_times(form, on, at, until)
            _save(form)
        except BaseException:
            _discard(form, before)
            raise
        if at:
            _verified(calendar, name, on, at)
        where = f"“{name}” on {on:%A %d %B}" + (f", {at}" if at else "")
        only = " Only this one day changed." if event["repeats"] else ""
        return f"Changed {old}. It is now {where}.{only}"


def cancel(title: str, day: date, start: str = "") -> str:
    """Delete one event. Only after the user's yes."""
    with session() as calendar:
        event, node = calendar.find(title, day, start)
        _own(event)
        if event["title"] != title:
            raise OutlookError(f"“{title}” is no longer there. I deleted nothing.")
        others = sorted(str(e) for e, _n in calendar.events() if e != event)
        _seen["full"] = 0.0
        _card_button(calendar, event, node, "Delete")
        dialog = _until(
            lambda: any("want to delete" in _name(n) for n in calendar.page.nodes()), 4
        )
        if dialog:
            # the card's own Delete button may still be there, before the dialog's
            found = [
                n for n in calendar.page.nodes()
                if _kind(n) == "Button" and _name(n) == "Delete"
            ]  # fmt: skip
            calendar.page.press(found[-1])
        if not _until(lambda: event not in [e for e, _n in calendar.events()], 12):
            raise OutlookError(f"{label(event)} is still there; Outlook kept it.")
        left = sorted(str(e) for e, _n in calendar.settled())
        text = f"Deleted {label(event)}."
        if event["repeats"]:
            text += " The other days of this repeating meeting stay."
        if left != others:
            text += " Other events on that page changed too, so please look at Outlook."
        return text


def run(name: str, args: dict[str, Any], said: str) -> Any:
    from ultron.server import assistant_tools

    if not available():
        return "The new Outlook app isn't on this PC, so I can't change its calendar."
    title = _squash(str(args.get("title") or ""))[:150]
    if not title or not str(args.get("day") or "").strip():
        return "I need the meeting's title and the day it is on."
    try:
        day = assistant_tools._day(str(args["day"]))
        start = str(args.get("start") or "").strip()
        start = meeting_scheduler._parse_time(start) if start else ""
        if name == "cancel_meeting":
            with session() as calendar:
                event, _node = calendar.find(title, day, start)
            _own(event)
            one = " Only that one day goes." if event["repeats"] else ""
            return {
                "confirm": f"I'm about to delete {label(event)} from your Outlook "
                f"calendar.{one} Say yes to delete it, or cancel.",
                "action": "cancel_meeting",
                "args": {
                    "title": event["title"],
                    "day": event["day"].isoformat(),
                    "start": _hm(event["begins"]) if event["begins"] else "",
                },
            }
        new = {
            key: meeting_scheduler._parse_time(args[key]) if args.get(key) else ""
            for key in ("new_start", "new_end")
        }
        new_title = _squash(str(args.get("new_title") or ""))[:150]
        raw = str(args.get("new_date") or "").strip()
        new_day = assistant_tools._day(raw) if raw else None
        if not (new_title or new_day or any(new.values())):
            return "I need to know what to change: the title, the date or the time."
        return change(title, day, start, new_title=new_title, new_day=new_day, **new)
    except (OutlookError, ValueError) as exc:
        return str(exc)
    except Exception as exc:
        logger.warning("%s failed: %s", name, exc, exc_info=True)
        return f"I couldn't do that in Outlook: {exc}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Delete the event that the user approved."""
    if action != "cancel_meeting":
        return f"Unknown action {action}"
    return cancel(args["title"], date.fromisoformat(args["day"]), args["start"])
