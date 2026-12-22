"""Reliable Outlook (new Outlook) meeting creation via UI Automation.

The model-driven click loop struggles with Outlook's multi-window New event
form (date picker, time lists, recurrence panel, Save). This module performs
the same steps deterministically for ``schedule_meeting``: open Outlook,
switch to Calendar, fill the New event window, set date/time, optional weekly
recurrence with weekdays and end date, and Save. No attendees/invitations are
added; passwords are never typed.
"""

from __future__ import annotations

import calendar
import ctypes
import ctypes.wintypes as w
import logging
import re
import time
from datetime import date, timedelta
from typing import Any

logger = logging.getLogger(__name__)

NAME = "schedule_meeting"
NAMES = {NAME}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": NAME,
            "description": (
                "Reliably create a meeting on the user's Outlook calendar (new "
                "Outlook) using the New event window. Use this instead of clicking "
                "through Outlook yourself for any 'schedule/set up a meeting' "
                "request. Supports one meeting or a weekly recurring series on "
                "chosen weekdays with an end date. No attendees are invited. "
                "Date is YYYY-MM-DD; start/end are HH:MM (24h) or '5:30 PM'. If "
                "date is omitted for a weekly series, starts on the next chosen "
                "weekday; if repeat_until is omitted, repeats for one year."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "date": {
                        "type": "string",
                        "description": "Start date YYYY-MM-DD",
                    },
                    "start": {
                        "type": "string",
                        "description": "Start time, e.g. '17:30' or '5:30 PM'",
                    },
                    "end": {
                        "type": "string",
                        "description": "End time (default 30 minutes after start)",
                    },
                    "repeat": {
                        "type": "string",
                        "enum": ["none", "weekly"],
                        "description": "'weekly' for a repeating series (default none)",
                    },
                    "repeat_days": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Weekdays for a weekly series, e.g. ['MO','TH'] or "
                            "['Monday','Thursday']"
                        ),
                    },
                    "repeat_until": {
                        "type": "string",
                        "description": (
                            "End date YYYY-MM-DD for the series (default one year "
                            "after start; pass 'none' for no end date)"
                        ),
                    },
                    "notes": {"type": "string"},
                },
                "required": ["title", "start"],
            },
        },
    }
]


def _desktop_control() -> Any:
    """Load Windows UI Automation only when scheduling an Outlook meeting."""
    from ultron.server import desktop_control

    return desktop_control


_WEEKDAYS = {
    "MO": 0,
    "MON": 0,
    "MONDAY": 0,
    "TU": 1,
    "TUE": 1,
    "TUESDAY": 1,
    "WE": 2,
    "WED": 2,
    "WEDNESDAY": 2,
    "TH": 3,
    "THU": 3,
    "THURSDAY": 3,
    "FR": 4,
    "FRI": 4,
    "FRIDAY": 4,
    "SA": 5,
    "SAT": 5,
    "SATURDAY": 5,
    "SU": 6,
    "SUN": 6,
    "SUNDAY": 6,
}
_DAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]


def _parse_time(raw: Any) -> str:
    """'5:30 PM' / '17:30' -> canonical '5:30 PM'."""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("start time required")
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*([ap]m)?$", text, re.I)
    if not m:
        raise ValueError(f"couldn't read time {raw!r}; use HH:MM or '5:30 PM'")
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = (m.group(3) or "").lower()
    if minute > 59:
        raise ValueError(f"bad minutes in {raw!r}")
    if ampm:
        if not 1 <= hour <= 12:
            raise ValueError(f"bad time {raw!r}")
        if ampm == "pm" and hour != 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
    if not 0 <= hour <= 23:
        raise ValueError(f"bad hour in {raw!r}")
    h12 = hour % 12 or 12
    suffix = "AM" if hour < 12 else "PM"
    return f"{h12}:{minute:02d} {suffix}"


def _parse_date(raw: Any) -> date:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("date required (YYYY-MM-DD)")
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise ValueError(f"couldn't read date {raw!r}; use YYYY-MM-DD") from exc


def _parse_days(raw: Any) -> list[int]:
    vals = raw if isinstance(raw, list) else ([raw] if raw else [])
    out: list[int] = []
    for v in vals:
        key = re.sub(r"[^A-Za-z]", "", str(v or "")).upper()
        if key in _WEEKDAYS and _WEEKDAYS[key] not in out:
            out.append(_WEEKDAYS[key])
    return sorted(out)


def _default_weekdays(start: date, days: list[int]) -> list[int]:
    return days or [start.weekday()]


def _next_date_for_days(today: date, days: list[int]) -> date:
    for i in range(7):
        d = today + timedelta(days=i)
        if d.weekday() in days:
            return d
    return today


def _date_label(d: date) -> str:
    return f"{d.day}, {calendar.month_name[d.month]}, {d.year}"


def _time_of_day(raw: str) -> tuple[int, int]:
    m = re.match(r"^(\d{1,2}):(\d{2}) (AM|PM)$", raw)
    if not m:
        raise ValueError(f"bad time {raw!r}")
    hour = int(m.group(1)) % 12 + (12 if m.group(3) == "PM" else 0)
    return hour, int(m.group(2))


def _add_minutes(t: str, minutes: int) -> str:
    hour, minute = _time_of_day(t)
    total = (hour * 60 + minute + minutes) % (24 * 60)
    h24, m = divmod(total, 60)
    return f"{h24 % 12 or 12}:{m:02d} {'AM' if h24 < 12 else 'PM'}"


# -- Windows / UI Automation helpers ----------------------------------------------


def _olk_windows() -> list[tuple[int, str]]:
    import psutil

    out: list[tuple[int, str]] = []
    user32 = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            name = psutil.Process(pid.value).name().lower()
        except Exception:
            return True
        if "olk" in name:
            out.append((hwnd, buf.value))
        return True

    user32.EnumWindows(each, 0)
    return out


def _main_window(timeout: float = 12.0) -> int:
    """Bring an Outlook main window up, opening Outlook if needed."""
    deadline = time.monotonic() + timeout
    launched = False
    while time.monotonic() < deadline:
        wins = [
            (h, t)
            for h, t in _olk_windows()
            if t.startswith(("Mail - ", "Calendar - ", "To Do - ", "People - "))
        ]
        if wins:
            fg = ctypes.windll.user32.GetForegroundWindow()
            for h, _ in wins:
                if h == fg:
                    _desktop_control().focus(h)
                    return h
            _desktop_control().focus(wins[0][0])
            return wins[0][0]
        if not launched:
            launched = True
            try:
                from ultron.server import pc_control

                pc_control.run("open_app", {"name": "Outlook"}, "open outlook")
            except Exception:
                pass
        time.sleep(0.5)
    raise RuntimeError("Outlook isn't open (new Outlook window not found).")


def _is_visible(hwnd: int) -> bool:
    user32 = ctypes.windll.user32
    return bool(user32.IsWindowVisible(hwnd))


def _window_by_hwnd(hwnd: int) -> Any:
    import uiautomation as auto

    return auto.ControlFromHandle(hwnd)


def _find_ctrl(
    win: Any,
    *,
    name_re: str | None = None,
    exact: str | None = None,
    prefix: str | None = None,
    contains: str | None = None,
    control_type: str | None = None,
    timeout: float = 4.0,
) -> Any:
    import uiautomation as auto

    deadline = time.monotonic() + timeout
    rx = re.compile(name_re, re.I) if name_re else None
    while time.monotonic() < deadline:
        try:
            for ctrl, _depth in auto.WalkControl(win, maxDepth=35):
                cname = ctrl.Name or ""
                ctype = ctrl.ControlTypeName or ""
                try:
                    r = ctrl.BoundingRectangle
                    if r.right <= r.left or r.bottom <= r.top:
                        continue
                except Exception:
                    continue
                if control_type and ctype != control_type:
                    continue
                if exact is not None and cname != exact:
                    continue
                if prefix is not None and not cname.startswith(prefix):
                    continue
                if contains is not None and contains.lower() not in cname.lower():
                    continue
                if rx is not None and not rx.search(cname):
                    continue
                return ctrl
        except Exception:
            pass
        time.sleep(0.25)
    return None


def _click_ctrl(ctrl: Any, hwnd: int, pause: float = 0.35) -> None:
    r = ctrl.BoundingRectangle
    _desktop_control().focus(hwnd)
    time.sleep(0.08)
    _desktop_control().click_at((r.left + r.right) // 2, (r.top + r.bottom) // 2)
    time.sleep(pause)


def _click_name(win: Any, hwnd: int, **kwargs: Any) -> bool:
    ctrl = _find_ctrl(win, **kwargs)
    if ctrl is None:
        return False
    _click_ctrl(ctrl, hwnd)
    return True


def _open_outlook_calendar() -> int:
    hwnd = _main_window()
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = _window_by_hwnd(hwnd)
        # Dismiss the "Outlook closed while you had items open" prompt if present.
        try:
            no = _find_ctrl(
                win, exact="No", control_type="ButtonControl", timeout=0.6
            )
            if no is not None:
                _click_ctrl(no, hwnd)
        except Exception:
            pass
        # Already in Calendar?
        if not (win.Name or "").startswith("Calendar - "):
            cal = _find_ctrl(
                win, exact="Calendar", control_type="ButtonControl", timeout=3.0
            )
            if cal is None:
                # maybe we are in a sub-view with a "Calendar" nav button later
                cal = _find_ctrl(
                    win, exact="Calendar", control_type="MenuItemControl", timeout=1.0
                )
            if cal is None:
                raise RuntimeError("I couldn't find the Calendar button in Outlook.")
            _click_ctrl(cal, hwnd, pause=0.9)
        # Wait until the window title is Calendar (or a Calendar window exists)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            wins = _olk_windows()
            calwins = [(h, t) for h, t in wins if t.startswith("Calendar - ")]
            if calwins:
                _desktop_control().focus(calwins[0][0])
                return calwins[0][0]
            time.sleep(0.35)
        return hwnd


def _open_new_event(calendar_hwnd: int) -> int:
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = _window_by_hwnd(calendar_hwnd)
        before = {h for h, _ in _olk_windows()}
        btn = _find_ctrl(
            win, exact="New event", control_type="ButtonControl", timeout=4.0
        )
        if btn is None:
            raise RuntimeError("I couldn't find the New event button in Outlook.")
        _click_ctrl(btn, calendar_hwnd, pause=0.8)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            for h, t in _olk_windows():
                tl = t.lower()
                if tl.startswith("new event") or (
                    h not in before and ("event" in tl or "meeting" in tl)
                ):
                    _desktop_control().focus(h)
                    return h
            time.sleep(0.35)
    raise RuntimeError("The Outlook New event window didn't open.")


def _pick_date(win: Any, hwnd: int, target: date) -> None:
    """The month calendar picker is already open; navigate and click target day."""
    import uiautomation as auto

    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        with auto.UIAutomationInitializerInThread():
            header = _find_ctrl(
                win,
                name_re=r"^[A-Z][a-z]+ \d{4}, select to change the month$",
                control_type="ButtonControl",
                timeout=2.0,
            )
        if header is None:
            time.sleep(0.3)
            continue
        m = re.match(r"^([A-Z][a-z]+) (\d{4})", header.Name or "")
        if not m:
            time.sleep(0.3)
            continue
        month = list(calendar.month_name).index(m.group(1))
        year = int(m.group(2))
        if (year, month) == (target.year, target.month):
            day = _find_ctrl(
                win,
                exact=_date_label(target),
                control_type="ButtonControl",
                timeout=3.0,
            )
            if day is None:
                day = _find_ctrl(
                    win, exact=_date_label(target), timeout=1.0
                )
            if day is None:
                raise RuntimeError(f"I couldn't click {_date_label(target)}.")
            _click_ctrl(day, hwnd, pause=0.5)
            return
        if (year, month) < (target.year, target.month):
            nxt = _find_ctrl(
                win,
                prefix="Go to next month",
                control_type="ButtonControl",
                timeout=2.0,
            )
            if nxt is None:
                raise RuntimeError("I couldn't change the calendar month.")
            _click_ctrl(nxt, hwnd, pause=0.3)
        else:
            prv = _find_ctrl(
                win,
                prefix="Go to previous month",
                control_type="ButtonControl",
                timeout=2.0,
            )
            if prv is None:
                raise RuntimeError("I couldn't change the calendar month.")
            _click_ctrl(prv, hwnd, pause=0.3)
    raise RuntimeError(f"I couldn't select {_date_label(target)} in the calendar.")


def _pick_time(win: Any, hwnd: int, button_name: str, label: str) -> None:
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        btn = _find_ctrl(
            win, exact=button_name, control_type="ButtonControl", timeout=3.0
        )
        if btn is None:
            raise RuntimeError(f"I couldn't find the {button_name} button.")
        _click_ctrl(btn, hwnd, pause=0.4)
    # Typing jumps the long time list to the requested time.
    _desktop_control().focus(hwnd)
    _desktop_control().type_text(label)
    time.sleep(0.5)
    item = _find_ctrl(
        win,
        name_re=rf"^{re.escape(label)}(?:\s*\(|$)",
        control_type="ListItemControl",
        timeout=3.0,
    )
    if item is None:
        # Try a slightly more permissive prefix match (Outlook may add "(0.5 hour)")
        item = _find_ctrl(
            win,
            prefix=label,
            control_type="ListItemControl",
            timeout=1.0,
        )
    if item is None:
        # The list may still be on the first page; try typing again.
        _desktop_control().type_text(label)
        time.sleep(0.5)
        item = _find_ctrl(
            win, prefix=label, control_type="ListItemControl", timeout=2.0
        )
    if item is None:
        raise RuntimeError(f"I couldn't find {label} in the time list.")
    _click_ctrl(item, hwnd, pause=0.45)


def _set_weekdays(win: Any, hwnd: int, wanted: list[int]) -> None:
    import uiautomation as auto

    for idx, dayname in enumerate(_DAY_NAMES):
        with auto.UIAutomationInitializerInThread():
            ctrl = _find_ctrl(
                win,
                exact=dayname,
                control_type="ListItemControl",
                timeout=2.0,
            )
            if ctrl is None:
                raise RuntimeError(f"I couldn't find {dayname} in the repeat days.")
            try:
                selected = bool(ctrl.GetSelectionItemPattern().IsSelected)
            except Exception:
                selected = False
        want = idx in wanted
        if selected != want:
            _click_ctrl(ctrl, hwnd, pause=0.25)


def _type_into(win: Any, hwnd: int, control_name: str, text: str) -> bool:
    ctrl = _find_ctrl(
        win, exact=control_name, control_type="EditControl", timeout=2.0
    )
    if ctrl is None:
        return False
    _click_ctrl(ctrl, hwnd, pause=0.2)
    _desktop_control().press("ctrl+a")
    _desktop_control().type_text(text)
    time.sleep(0.25)
    return True


def _close_picker(win: Any, hwnd: int) -> None:
    """Leave the date/time panel only when Save is reachable again."""
    for _ in range(4):
        save = _find_ctrl(
            win, exact="Save", control_type="ButtonControl", timeout=0.8
        )
        if save is not None:
            return
        _desktop_control().focus(hwnd)
        _desktop_control().press("esc")
        time.sleep(0.45)
    if _find_ctrl(win, exact="Save", control_type="ButtonControl", timeout=1.0) is None:
        raise RuntimeError("I couldn't close the Outlook date/time panel.")


def schedule_in_outlook(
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
) -> str:
    """Create the event in the open new Outlook; returns a verification message."""
    calendar_hwnd = _open_outlook_calendar()
    ev_hwnd = _open_new_event(calendar_hwnd)
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = _window_by_hwnd(ev_hwnd)
        if not _type_into(win, ev_hwnd, "Add title", title):
            raise RuntimeError("I couldn't find the event title field.")
        if weekly:
            series = _find_ctrl(
                win, exact="Series", control_type="RadioButtonControl", timeout=2.0
            )
            if series is None:
                series = _find_ctrl(win, contains="Series", timeout=1.0)
            if series is None:
                raise RuntimeError("I couldn't find the Series (repeat) option.")
            _click_ctrl(series, ev_hwnd, pause=0.7)
        # Open date/time (or recurrence) panel by clicking its summary button.
        dt_btn = _find_ctrl(
            win,
            name_re=r"^(?:Occurs every|\w{3} \d{1,2}/\d{1,2}/\d{4})",
            control_type="ButtonControl",
            timeout=3.0,
        )
        if dt_btn is None:
            raise RuntimeError("I couldn't open the event date/time panel.")
        _click_ctrl(dt_btn, ev_hwnd, pause=0.6)
        # Start date
        if not _click_name(
            win, ev_hwnd, exact="Start date", control_type="ButtonControl", timeout=3.0
        ):
            raise RuntimeError("I couldn't find the Start date button.")
        _pick_date(win, ev_hwnd, start_date)
        # Start time / end time
        _pick_time(win, ev_hwnd, "Start time", start_time)
        _pick_time(win, ev_hwnd, "End time", end_time)
        if weekly:
            _set_weekdays(win, ev_hwnd, weekdays)
            if no_end_date:
                btn = _find_ctrl(
                    win,
                    name_re=r"^Remove end date$",
                    control_type="ButtonControl",
                    timeout=1.5,
                )
                if btn is not None:
                    _click_ctrl(btn, ev_hwnd, pause=0.3)
            elif repeat_until is not None:
                end_btn = _find_ctrl(
                    win,
                    name_re=r"^Occurs every .* until ",
                    control_type="ButtonControl",
                    timeout=2.0,
                )
                if end_btn is None:
                    raise RuntimeError("I couldn't open the repeat end-date picker.")
                _click_ctrl(end_btn, ev_hwnd, pause=0.5)
                _pick_date(win, ev_hwnd, repeat_until)
        _close_picker(win, ev_hwnd)
        if notes:
            _type_into(win, ev_hwnd, "Event body", notes)
        save = _find_ctrl(
            win, exact="Save", control_type="ButtonControl", timeout=3.0
        )
        if save is None:
            raise RuntimeError("I couldn't find the Save button on the event.")
        _click_ctrl(save, ev_hwnd, pause=0.8)
    # Save normally closes the New event window.
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline and _is_visible(ev_hwnd):
        time.sleep(0.3)
    if _is_visible(ev_hwnd):
        raise RuntimeError("I clicked Save but the event window is still open.")
    when = f"{start_date:%a %d %b %Y}, {start_time}–{end_time}"
    if weekly:
        days = ", ".join(_DAY_NAMES[d] for d in weekdays)
        until = "no end date" if no_end_date else (
            f"until {repeat_until:%d %b %Y}" if repeat_until else ""
        )
        return f"Scheduled recurring \"{title}\" every {days} {when} {until}".strip()
    return f"Scheduled \"{title}\" on {when}."


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if name != NAME:
        return f"Unknown tool {name}"
    title = re.sub(r"\s+", " ", str(args.get("title") or "")).strip()[:150]
    if not title:
        return "I need a title for the meeting."
    try:
        start_time = _parse_time(args.get("start"))
    except ValueError as exc:
        return str(exc)
    end_raw = str(args.get("end") or "").strip()
    try:
        end_time = _parse_time(end_raw) if end_raw else _add_minutes(start_time, 30)
    except ValueError as exc:
        return str(exc)
    repeat = str(args.get("repeat") or "none").strip().lower()
    weekly = repeat in {"weekly", "week", "every week"}
    date_raw = str(args.get("date") or "").strip()
    days = _parse_days(args.get("repeat_days"))
    try:
        if date_raw:
            start_date = _parse_date(date_raw)
        elif weekly:
            days = days or [date.today().weekday()]
            start_date = _next_date_for_days(date.today(), days)
        else:
            return "I need the date for the meeting (YYYY-MM-DD)."
        if weekly:
            days = _default_weekdays(start_date, days)
            if start_date.weekday() not in days:
                days = sorted({*days, start_date.weekday()})
            until_raw = args.get("repeat_until")
            until_txt = "" if until_raw is None else str(until_raw).strip()
            no_end = until_txt.lower() in {"none", "no", "never", "indefinite"}
            repeat_until = None
            if not no_end:
                if until_txt:
                    repeat_until = _parse_date(until_txt)
                else:
                    try:
                        repeat_until = start_date.replace(year=start_date.year + 1)
                    except ValueError:  # Feb 29
                        repeat_until = start_date + timedelta(days=365)
        else:
            repeat_until = None
            no_end = False
            days = []
    except ValueError as exc:
        return str(exc)
    try:
        return schedule_in_outlook(
            title=title,
            start_date=start_date,
            start_time=start_time,
            end_time=end_time,
            weekly=weekly,
            weekdays=days,
            repeat_until=repeat_until,
            no_end_date=no_end,
            notes=str(args.get("notes") or "").strip()[:1000],
        )
    except Exception as exc:
        logger.warning("schedule_meeting failed: %s", exc)
        return f"I couldn't schedule the meeting in Outlook: {exc}"
