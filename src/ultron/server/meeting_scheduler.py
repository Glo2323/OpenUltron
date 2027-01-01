"""Creating meetings in the new Outlook: what was asked, as dates and times.

`schedule_meeting` reads the request here; `outlook_calendar` fills in
Outlook's form.
No attendees or invitations are added; passwords are never typed.
"""

from __future__ import annotations

import calendar
import ctypes
import ctypes.wintypes as w
import logging
import re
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


# -- Windows ----------------------------------------------------------------------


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
    """Create the event in the new Outlook; returns what was verified there."""
    from ultron.server import outlook_calendar

    outlook_calendar.create(
        title=title,
        start_date=start_date,
        start_time=start_time,
        end_time=end_time,
        weekly=weekly,
        weekdays=weekdays,
        repeat_until=repeat_until,
        no_end_date=no_end_date,
        notes=notes,
    )
    when = f"{start_date:%a %d %b %Y}, {start_time}–{end_time}"
    if weekly:
        days = ", ".join(_DAY_NAMES[d] for d in weekdays)
        until = (
            "no end date"
            if no_end_date
            else (f"until {repeat_until:%d %b %Y}" if repeat_until else "")
        )
        return f'Scheduled recurring "{title}" every {days} {when} {until}'.strip()
    return f'Scheduled "{title}" on {when}.'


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
