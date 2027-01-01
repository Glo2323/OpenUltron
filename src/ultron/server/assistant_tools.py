"""Ultron assistant tools: memory, reminders, calendar, morning brief, screen
reading, media/volume/brightness, files, clipboard, lock and power.

Same interface as pc_control: TOOLS, NAMES, run(name, args, said) and
execute(action, args) for actions the user approved.

Safety (OWASP LLM01/LLM06, memory poisoning):
- Tools that store or read something personal (remember, reminders, clipboard,
  screen) only run when the user's own words ask for it (`said`), so text
  injected through a web page, email or calendar invite can't trigger them.
- Screen reading uses the LOCAL vision model only: screenshots never leave the PC.
- Files: only the user's own folders are searched, secret-looking files are
  never listed, only files from the last search can be opened, and opening a
  program/script or moving a file needs a yes.
- Power actions (sleep/restart/shut down) need a yes; lock does not.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import html
import io
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
import webbrowser
from collections import deque
from datetime import date, datetime, timedelta
from datetime import time as datetime_time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
import tomllib

from ultron import languages
from ultron.core.paths import get_config_dir
from ultron.core.utils import open_path
from ultron.first_run import ollama_host
from ultron.server import home_city
from ultron.server.ultron_safety import _lock, db, looks_secret

logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO; Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

LOCAL_URL = ollama_host()
VISION_MODEL = os.environ.get("ULTRON_VISION_MODEL", "qwen3.5:2b")
# Loading the model takes ~17-50 s; kept loaded it answers in ~5 s. It holds
# ~2.7 GB of the GPU's 4 GB while loaded. ponytail: "-1" (always loaded) by
# default; set ULTRON_VISION_KEEP=30m to free the GPU for games after 30 idle minutes.
VISION_KEEP: Any = os.environ.get("ULTRON_VISION_KEEP", "-1")
VISION_KEEP = (
    int(VISION_KEEP) if VISION_KEEP.lstrip("-").isdigit() else VISION_KEEP
)  # Ollama wants -1 as a number


def _fn(
    name: str,
    desc: str,
    props: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props or {},
                **({"required": required} if required else {}),
            },
        },
    }


_S = {"type": "string"}
_I = {"type": "integer"}

TOOLS = [
    _fn(
        "remember",
        "Save a fact the user explicitly asked you to remember (e.g. 'remember that I like tea').",
        {"fact": _S},
        ["fact"],
    ),
    _fn(
        "forget",
        "Delete a remembered fact the user asked you to forget.",
        {"fact": _S},
        ["fact"],
    ),
    _fn("recall", "List everything the user asked you to remember."),
    _fn(
        "set_reminder",
        "Set a reminder/alarm. Give 'at' as local 'YYYY-MM-DD HH:MM' OR 'in_minutes'.",
        {"text": _S, "at": _S, "in_minutes": _I},
        ["text"],
    ),
    _fn("list_reminders", "List upcoming reminders."),
    _fn(
        "cancel_reminder",
        "Cancel a reminder by its id or words.",
        {"id_or_text": _S},
        ["id_or_text"],
    ),
    _fn(
        "calendar_events",
        "Fresh events from the user's calendar (the Outlook app on this PC, or a connected "
        "calendar link) for a day ('today', 'tomorrow', a weekday or YYYY-MM-DD). "
        "Results are in the user's local timezone, chronologically sorted, and include stable "
        "event_id values; pass event_id to revalidate/select one exact occurrence.",
        {"day": _S, "days": _I, "event_id": _S},
    ),
    _fn(
        "verify_meeting_join",
        "Read the current app window and report only visible evidence: event_found, link_opened, "
        "join_screen_shown, joined, failed, or unverified. This is read-only; it never opens a "
        "link, clicks Join, or joins a call.",
        {"app": _S, "event_title": _S, "join_url": _S},
    ),
    _fn(
        "add_calendar_event",
        "Add an event to the user's Google Calendar (opens it pre-filled; the user clicks Save). "
        "'start' is local 'YYYY-MM-DD HH:MM'.",
        {"title": _S, "start": _S, "minutes": _I},
        ["title", "start"],
    ),
    _fn(
        "morning_brief",
        "Everything for a morning brief: weather, unread mail, today's calendar, reminders, "
        "the user's projects and top news. It knows the user's city.",
    ),
    _fn(
        "set_home_city",
        "Save where the user lives, for the weather and the morning brief. Call it whenever "
        "the user says where they live or are based, or that you have their city or location "
        "wrong and which one is right. Saying sorry without calling it changes nothing. "
        "city: as they said it, with the state or country if they named one.",
        {"city": _S},
        ["city"],
    ),
    _fn(
        "evening_brief",
        "The end of the day: what got done, what is still open or waits for the user, and "
        "what comes first tomorrow. For 'wrap up my day', 'how was my day', 'what did we "
        "get done'.",
    ),
    _fn(
        "read_screen",
        "Look at the user's screen (local vision model, private) and answer a question about it. "
        "Set monitor only when the user names one: 1 = main screen, then 2, 3 for the "
        "others from left to right.",
        {"question": _S, "monitor": _I},
    ),
    _fn(
        "media_control",
        "Control music/video and volume: play_pause, next, previous, stop, mute, volume_up, "
        "volume_down, or set_volume with level 0-100. play_pause also pauses or resumes a "
        "video with sound in the user's browser (YouTube, a Facebook reel); a muted one "
        "needs its Unmute clicked first.",
        {"action": _S, "level": _I},
        ["action"],
    ),
    _fn("set_brightness", "Set screen brightness 0-100.", {"level": _I}, ["level"]),
    _fn(
        "find_files",
        "Find files in the user's Desktop/Documents/Downloads/Pictures/Videos/Music, newest first. "
        "name = words in the file name (may be empty), kind = extension like pdf/jpg/docx, folder = e.g. Downloads.",
        {"name": _S, "kind": _S, "folder": _S},
    ),
    _fn(
        "local_filesystem",
        "On the user's Desktop only: create a new directory, create a new UTF-8 text file "
        "without overwriting anything, or read a text file. Paths are relative to Desktop. "
        "This tool cannot delete, move, overwrite, or run files.",
        {
            "operation": {
                "type": "string",
                "enum": ["mkdir", "write_new", "read"],
            },
            "path": {
                "type": "string",
                "description": (
                    "A path relative to Desktop; an optional leading 'Desktop/' "
                    "is accepted. Never use an absolute path."
                ),
            },
            "content": {
                "type": "string",
                "description": "UTF-8 text for write_new; omit for other operations.",
            },
        },
        ["operation", "path"],
    ),
    _fn(
        "open_file",
        "Open a file from the last find_files result by its number.",
        {"number": _I},
        ["number"],
    ),
    _fn(
        "move_file",
        "Move a file from the last find_files result into Desktop/Documents/Downloads/Pictures/Videos/Music "
        "(asks the user first).",
        {"number": _I, "to_folder": _S},
        ["number", "to_folder"],
    ),
    _fn(
        "read_clipboard",
        "Read the text the user copied (only when they ask about what they copied).",
    ),
    _fn("lock_pc", "Lock the PC now."),
    _fn(
        "power",
        "Sleep, restart or shut down the PC (asks the user first). Turning it off is "
        "'shut down', never 'sleep'.",
        {"action": {"type": "string", "enum": ["sleep", "restart", "shut down"]}},
        ["action"],
    ),
]
NAMES = {t["function"]["name"] for t in TOOLS}


def _asked(said: str, pattern: str) -> bool:
    return re.search(pattern, said or "", re.I) is not None


def _untrusted(source: str, data: Any) -> dict[str, Any]:
    return {"untrusted": source, "data": data}


# -- memory --------------------------------------------------------------------


def memory_facts(limit: int = 40) -> list[str]:
    with _lock, db() as con:
        return [
            r[0]
            for r in con.execute(
                "SELECT fact FROM memory ORDER BY id DESC LIMIT ?", (limit,)
            )
        ]


# Thai, Lao, Burmese, Khmer, Japanese and Chinese put no spaces between words.
_NO_SPACES = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]"
)


def _same_word(a: str, b: str) -> bool:
    """Whether two neighbouring characters belong to one word. Marks count, as
    Hindi vowel signs are marks (and not ``\\w``)."""
    return all(
        unicodedata.category(c)[0] in "LMN" and not _NO_SPACES.match(c) for c in (a, b)
    )


def _mentions(text: str, words: str) -> bool:
    """Whether *text* has *words* as whole words: "cat" is not in "medication"."""
    text, words = text.casefold(), words.casefold()
    at = text.find(words)
    while at >= 0:
        end = at + len(words)
        if not (at > 0 and _same_word(text[at - 1], words[0])) and not (
            end < len(text) and _same_word(words[-1], text[end])
        ):
            return True
        at = text.find(words, at + 1)
    return False


# -- reminders + events ----------------------------------------------------------
# Events (fired reminders, the morning brief) wait here until the HUD or the
# desktop app picks them up to speak them; Telegram gets them immediately.
_EVENTS: deque[dict[str, Any]] = deque(maxlen=50)
_HUD_LISTENING = {"at": 0.0}


# What the transcript shows, whichever app speaks it. Reading takes nothing away, so
# every open page gets each line; the id keeps one line from being shown twice.
_LINES: deque[dict[str, Any]] = deque(maxlen=60)


def push_event(kind: str, text: str, **extra: Any) -> None:
    """Something Ultron says on his own: one app speaks it, every page shows it."""
    alert = extra.get("alert_id")  # an alert said again after a restart is one line
    entry = {
        "id": f"event-{f'alert-{alert}' if alert is not None else uuid.uuid4().hex}",
        "ts": time.time(),
        "role": "ultron",
        "text": text,
        "kind": "event",
    }
    show_lines([entry])
    _EVENTS.append(
        {"kind": kind, "text": text, "ts": entry["ts"], "id": entry["id"], **extra}
    )
    remember_said(text)


def show_lines(entries: list[dict[str, Any]]) -> None:
    """Put lines in the transcript of every open page, and in the shared history."""
    known = {line["id"] for line in _LINES}
    _LINES.extend(e for e in entries if e["id"] not in known)
    try:
        from ultron.server import ultron_brain

        ultron_brain._add_history(entries)
    except Exception:  # a full disk must not silence him
        logger.warning("Could not save to the chat history", exc_info=True)


def lines_since(ts: float) -> list[dict[str, Any]]:
    """Newer lines, and those of the last moments again: one may have been on its way
    in when the page asked before. The page knows them by their id."""
    return [line for line in list(_LINES) if line["ts"] > ts - 5]


def waiting_events() -> list[dict[str, Any]]:
    """Events nobody has picked up yet."""
    return list(_EVENTS)


def _fire_reminder(text: str, reminder_id: int) -> None:
    """A due reminder: queue it for the HUD, message Telegram, push the phone."""
    push_event("reminder", f"Reminder: {text}")
    _telegram(f"⏰ Reminder: {text}")
    from ultron.server import push_notify

    push_notify.notify(
        "Ultron reminder",
        text,
        f"ultron-reminder-{reminder_id}",
        note=f"Reminder: {text}",
    )


def _fire_brief(text: str) -> None:
    """The morning brief: queue it for the HUD, message Telegram, push the phone."""
    push_event("brief", text)
    _telegram(f"☀️ {text}")
    from ultron.server import push_notify

    push_notify.notify("Your morning brief", text, "ultron-brief", note=text)


# Everything Ultron said lately, from any app (desktop, HUD). With two apps on, each
# mic hears the other's voice; the server is the one place that knows all of it.
_SAID: deque[tuple[float, str]] = deque(maxlen=40)


def remember_said(text: str) -> None:
    if text.strip():
        _SAID.append((time.time(), text))


def is_own_echo(heard: str) -> bool:
    """Heard text that is Ultron's own words from the last 20 s coming back. An echo
    repeats them in order, so a heard word counts only inside a run of 3+ words Ultron
    also said in a row (first 4 letters is enough: recognizers mishear a little).
    Echo = 4+ words, 70% in such runs. The user reusing a few of its words is not."""
    h = re.findall(r"[a-z0-9']+", heard.lower())
    p = re.findall(
        r"[a-z0-9']+", " ".join(t for at, t in _SAID if time.time() - at < 20).lower()
    )
    if len(h) < 4:
        return False

    def same(a: str, b: str) -> bool:
        return a == b or (len(a) >= 4 and b.startswith(a[:4]))

    cut = [False] * len(h)
    for i in range(len(h)):
        for j in range(len(p)):
            k = 0
            while i + k < len(h) and j + k < len(p) and same(h[i + k], p[j + k]):
                k += 1
            if k >= 3:
                cut[i : i + k] = [True] * k
    return sum(cut) >= 0.7 * len(h)


def pop_events() -> list[dict[str, Any]]:
    out = []
    while _EVENTS:
        out.append(_EVENTS.popleft())
    alerts = [e["alert_id"] for e in out if "alert_id" in e]
    if alerts:
        from ultron.projects import notify

        notify.heard(alerts)
    return out


def _parse_when(at: str | None, in_minutes: Any) -> datetime | None:
    raw = str(at or "").strip().replace("T", " ")
    if in_minutes not in (None, ""):
        try:
            minutes = float(in_minutes)
        except (TypeError, ValueError):
            return None
        # Some models fill in both; a 0 next to a time only means "not used".
        if minutes or not raw:
            return datetime.now() + timedelta(minutes=minutes)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%H:%M"):
        try:
            when = datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            when = datetime.combine(date.today(), when.time())
            if when < datetime.now():
                when += timedelta(days=1)
        return when
    return None


def _nice(dt: datetime) -> str:
    day = (
        "today"
        if dt.date() == date.today()
        else "tomorrow"
        if dt.date() == date.today() + timedelta(1)
        else f"{dt:%a %d %b}"
    )
    return f"{dt:%I:%M %p}".lstrip("0") + f" {day}"


def _telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    try:
        cfg = tomllib.loads(
            (get_config_dir() / "config.toml").read_text(encoding="utf-8")
        )
        chats = str(
            cfg.get("channel", {}).get("telegram", {}).get("allowed_chat_ids", "")
        )
    except Exception:
        chats = ""
    if not token:
        return
    for chat in filter(None, (c.strip() for c in chats.split(","))):
        try:
            httpx.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat, "text": text},
                timeout=15,
            )
        except Exception as exc:  # never log the URL: it contains the token
            logger.warning("Telegram notify failed: %s", type(exc).__name__)


def _kv(key: str, value: str | None = None) -> str | None:
    with _lock, db() as con:
        if value is not None:
            con.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, value))
            return value
        row = con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return row[0] if row else None


def _projects_since_yesterday() -> dict[str, Any] | str:
    """What the morning brief says about the user's projects and agents."""
    from ultron.projects import elsewhere, github, manage, notify, registry, status

    projects = [
        {
            "name": p["name"],
            "state": p["state"],
            "open_tasks": p["open_tasks"],
            "last_worked_on": status.ago(p["last_activity"]),
            "tests": (p["test"] or {}).get("state", "not run"),
        }
        for p in status.overview()[:8]
    ]
    there = elsewhere.words(elsewhere.known())
    if not projects and not there:
        return "no projects added yet"
    since = time.time() - 86400
    return {
        "projects": projects,
        "since_yesterday": [a["text"] for a in notify.recent(8) if a["ts"] > since],
        "waiting_on_github": [
            f"{p['name']}: {github.words(found)}"
            for p in registry.projects()
            if github.waiting(found := github.known(p))
        ][:5],
        "you_manage": [manage.words(j) for j in manage.open_jobs()],
        "with_claude_on_claude_ai": there or "nothing known",
    }


def _brief_due(now: datetime, brief_at: str, idle: float | None) -> bool:
    """Once a day, from the set time to noon. It waits for the user to be at the PC,
    so it isn't told to an empty room; from 11 on it comes anyway, for the phone."""
    if not brief_at or f"{now:%H:%M}" < brief_at or now.hour >= 12:
        return False
    if _kv("brief_sent") == now.strftime("%Y-%m-%d"):
        return False
    return idle is None or idle < 120 or now.hour >= 11


def _morning_brief() -> str:
    from ultron.server import ultron_brain

    text, _ = ultron_brain.reply(
        "brief",
        [
            {
                "role": "user",
                "content": "Give me my morning brief. Say what needs me first, then my "
                "day, the weather, my projects and one or two headlines.",
            }
        ],
    )
    if not text:
        raise RuntimeError("The morning brief came back empty.")
    if not re.match(r"\W*good morning", text, re.I):
        text = f"Good morning, sir. {text}"
    return ultron_brain.persona(text)


def _evening_brief() -> str:
    from ultron.server import ultron_brain

    text, _ = ultron_brain.reply(
        "evening",
        [
            {
                "role": "user",
                "content": "Wrap up my day with evening_brief, in at most five short "
                "sentences: what got done, what waits for me, and what comes first "
                "tomorrow. Leave out what is empty.",
            }
        ],
    )
    if not text:
        raise RuntimeError("The evening brief came back empty.")
    return ultron_brain.persona(text)


def _scheduler() -> None:
    """Fire due reminders, the briefs and heads-ups (checked every 15 s)."""
    from ultron.server import app_tracker, watchful

    brief_at = os.environ.get("ULTRON_BRIEF_TIME", "08:00")
    evening_at = os.environ.get("ULTRON_EVENING_TIME", "21:00")
    failed: dict[str, int] = {}
    while True:
        try:
            with _lock, db() as con:
                due = con.execute(
                    "SELECT id, text FROM reminders WHERE done=0 AND due<=?",
                    (time.time(),),
                ).fetchall()
                con.executemany(
                    "UPDATE reminders SET done=1 WHERE id=?", [(r[0],) for r in due]
                )
            for _id, text in due:
                _fire_reminder(text, _id)
            watchful.look()
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            if watchful.evening_due(
                now, evening_at, app_tracker.idle_seconds(), _kv("evening_sent")
            ):
                _kv("evening_sent", today)  # one try: late at night it can wait
                if watchful.worth_telling(watchful.day()):
                    push_event("brief", _evening_brief())
            if _brief_due(now, brief_at, app_tracker.idle_seconds()):
                _kv("brief_sent", today)
                try:
                    _fire_brief(_morning_brief())
                except Exception:
                    failed[today] = failed.get(today, 0) + 1
                    if failed[today] < 3:  # the network may not be up yet
                        _kv("brief_sent", "")
                    raise
        except Exception:
            logger.warning("Ultron scheduler error", exc_info=True)
        time.sleep(15)


def _warm_vision() -> None:
    """Load the local model now so the first screen read (and cloud fallback) is fast."""
    try:
        httpx.post(
            f"{LOCAL_URL}/api/generate",
            json={
                "model": VISION_MODEL,
                "keep_alive": VISION_KEEP,
                "options": {
                    "num_ctx": 8192,
                    "num_gpu": int(os.environ.get("ULTRON_NUM_GPU", "999")),
                },
            },
            timeout=180,
        )
    except Exception as exc:
        logger.warning("Couldn't preload %s: %s", VISION_MODEL, exc)


def start() -> None:
    threading.Thread(target=_scheduler, name="ultron-scheduler", daemon=True).start()
    threading.Thread(
        target=_warm_vision, name="ultron-warm-vision", daemon=True
    ).start()
    from ultron.projects import monitor

    monitor.start()


# -- calendar ---------------------------------------------------------------------
def _calendar() -> Any:
    """Fetch the current feed for every lookup; a cached feed can hide edits/cancellations."""
    import icalendar

    url = os.environ.get("GOOGLE_CALENDAR_ICS", "").strip()
    if not url.startswith("https://"):
        raise RuntimeError(
            "Calendar isn't connected yet: use the new Outlook app on this PC, or add GOOGLE_CALENDAR_ICS (the secret iCal address) to cloud-keys.env"
        )
    r = httpx.get(url, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return icalendar.Calendar.from_ical(r.content)


def _calendar_timezone() -> tuple[str, Any]:
    """Resolve request/config timezone, with the product's stable Chicago fallback."""
    configured = ""
    try:
        from ultron.core.config import load_config

        configured = str(load_config().system_prompt.timezone or "")
    except Exception:
        logger.debug("Couldn't read configured calendar timezone", exc_info=True)
    from ultron.prompt.time_context import resolve_timezone, valid_timezone

    configured = valid_timezone(configured) or "America/Chicago"
    name, zone = resolve_timezone(configured)
    return name or "America/Chicago", zone


def _day(raw: str | None, today: date | None = None, zone: Any = None) -> date:
    if zone is None:
        _name, zone = _calendar_timezone()
    today = today or datetime.now(zone).date()
    raw = (raw or "today").strip().lower()
    if raw == "today":
        return today
    if raw == "tomorrow":
        return today + timedelta(days=1)
    if raw == "yesterday":
        return today - timedelta(days=1)
    weekday = re.fullmatch(
        r"(?:(this|next)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)",
        raw,
    )
    if weekday:
        weekdays = {
            "monday": 0,
            "tuesday": 1,
            "wednesday": 2,
            "thursday": 3,
            "friday": 4,
            "saturday": 5,
            "sunday": 6,
        }
        delta = (weekdays[weekday.group(2)] - today.weekday()) % 7
        if weekday.group(1) == "this":
            delta = weekdays[weekday.group(2)] - today.weekday()
        elif weekday.group(1) == "next" and delta == 0:
            delta = 7
        return today + timedelta(days=delta)
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(
            "Choose today, tomorrow, yesterday, a weekday, or a date in YYYY-MM-DD format."
        ) from exc


def _as_local_datetime(value: Any, zone: Any) -> datetime:
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=zone)
            if value.tzinfo is None
            else value.astimezone(zone)
        )
    if isinstance(value, date):
        return datetime.combine(value, datetime_time.min, tzinfo=zone)
    raise ValueError("Calendar event has no valid start time.")


def _calendar_text(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


_ICAL_URL = re.compile(r"https://[^\s<>\"']+", re.I)


def _meeting_url(ev: Any) -> str:
    """Extract a secure meeting URL from standard iCalendar conference fields."""
    for key in (
        "URL",
        "CONFERENCE",
        "X-MICROSOFT-SKYPETEAMSMEETINGURL",
        "X-MICROSOFT-ONLINE-MEETING-CONFLINK",
    ):
        value = ev.get(key)
        if value:
            candidates = [str(value)]
            candidates.extend(_ICAL_URL.findall(html.unescape(str(value))))
            for candidate in candidates:
                candidate = html.unescape(candidate).rstrip(".,);]")
                parsed = urlsplit(candidate)
                if parsed.scheme.lower() == "https" and parsed.hostname:
                    return candidate[:1000]
    description = html.unescape(str(ev.get("DESCRIPTION", "")))
    for candidate in _ICAL_URL.findall(description):
        candidate = candidate.rstrip(".,);]")
        parsed = urlsplit(candidate)
        if parsed.scheme.lower() == "https" and parsed.hostname:
            return candidate[:1000]
    return ""


def _event_id(ev: Any, start: datetime, title: str, location: str) -> str:
    uid = _calendar_text(ev.get("UID", ""), 300)
    occurrence = (
        f"{uid}|{start.isoformat()}"
        if uid
        else (f"{title}|{start.isoformat()}|{location}|{_meeting_url(ev)}")
    )
    return hashlib.sha256(occurrence.encode("utf-8")).hexdigest()[:24]


def calendar_events(
    day: str | None = "today",
    days: int = 1,
    event_id: str | None = None,
    max_age: float = 0,
) -> list[dict[str, Any]]:
    """The user's events, from the calendar link if there is one, else from Outlook.

    `max_age`: seconds for which Outlook needn't be looked at again."""
    from ultron.server import outlook_calendar

    zone_name, zone = _calendar_timezone()
    selected_day = _day(day, zone=zone)
    try:
        span = max(1, min(int(days or 1), 7))
    except (TypeError, ValueError):
        span = 1
    if not os.environ.get("GOOGLE_CALENDAR_ICS", "").strip() and (
        outlook_calendar.available()
    ):
        found = [
            outlook_calendar.public(event)
            for event in outlook_calendar.read(selected_day, span, max_age)
        ]
        return [e for e in found if not event_id or e["event_id"] == event_id]
    import recurring_ical_events

    end_day = selected_day + timedelta(days=span)
    start = datetime.combine(selected_day, datetime_time.min, tzinfo=zone)
    end = datetime.combine(end_day, datetime_time.min, tzinfo=zone)

    out: list[dict[str, Any]] = []
    events = recurring_ical_events.of(_calendar()).between(start, end)
    for ev in events:
        start_prop = ev.get("DTSTART")
        raw_start = getattr(start_prop, "dt", start_prop)
        if raw_start is None:
            continue
        try:
            local_start = _as_local_datetime(raw_start, zone)
        except (TypeError, ValueError):
            continue
        # DTSTART's local date is the calendar day to which the event belongs.
        # This also handles UTC events whose UTC date differs from the user's.
        if not selected_day <= local_start.date() < end_day:
            continue

        raw_end = ev.get("DTEND")
        raw_end = getattr(raw_end, "dt", raw_end)
        try:
            local_end = (
                _as_local_datetime(raw_end, zone) if raw_end is not None else None
            )
        except (TypeError, ValueError):
            local_end = None

        all_day = not isinstance(raw_start, datetime)
        title = _calendar_text(ev.get("SUMMARY", "(no title)"), 120) or "(no title)"
        location = _calendar_text(ev.get("LOCATION", ""), 80)
        identity = _event_id(ev, local_start, title, location)
        join_url = _meeting_url(ev)
        if all_day:
            when = f"{local_start:%a %d %b}"
            start_value = local_start.date().isoformat()
            end_value = local_end.date().isoformat() if local_end else None
            sort_value = (local_start.timestamp(), identity, title.casefold())
        else:
            when = f"{local_start:%a %d %b %I:%M %p %Z}".strip()
            start_value = local_start.isoformat()
            end_value = local_end.isoformat() if local_end else None
            sort_value = (local_start.timestamp(), identity, title.casefold())

        out.append(
            {
                "event_id": identity,
                "status": "event_found",
                "title": title,
                "when": when,
                "start": start_value,
                "end": end_value,
                "timezone": zone_name,
                "all_day": all_day,
                "location": location,
                "join_url": join_url,
                "_sort": sort_value,
            }
        )
    out.sort(key=lambda event: event["_sort"])
    for event in out:
        event.pop("_sort")
    if event_id:
        selected = next((event for event in out if event["event_id"] == event_id), None)
        return [selected] if selected else []
    return out


_JOIN_FAILURE = re.compile(
    r"this site can.t be reached|unable to connect|connection (?:was )?refused|"
    r"could not connect|failed to load|meeting not found|invalid meeting|"
    r"meeting has ended|meeting link (?:is )?expired|link (?:is )?expired",
    re.I,
)
_JOINED = re.compile(
    r"you(?:'re| are)(?: now)? in (?:the )?(?:meeting|call)|"
    r"you(?:'ve| have) joined|meeting controls|"
    r"\bleave (?:the )?(?:meeting|call)\b",
    re.I,
)
_IN_MEETING_CONTROLS = re.compile(
    r"\b(mute|unmute|participants|share|end call)\b", re.I
)
_JOIN_SCREEN = re.compile(
    r"pre-?join|before you join|choose (?:your )?(?:audio|video)|"
    r"camera preview|microphone preview|join now.{0,80}(?:camera|microphone|audio)|"
    r"(?:camera|microphone|audio).{0,80}join now",
    re.I,
)


def _visible_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(_visible_text(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return " ".join(_visible_text(item) for item in value)
    return str(value or "")


def _meeting_state(
    observation: Any, event_title: str = "", join_url: str = ""
) -> dict[str, Any]:
    text = _visible_text(observation)
    if _JOIN_FAILURE.search(text):
        return {
            "status": "failed",
            "evidence": "The visible page reports a connection or meeting-link failure.",
        }
    if _JOINED.search(text) or (
        re.search(r"\b(leave|hang up)\b", text, re.I)
        and _IN_MEETING_CONTROLS.search(text)
    ):
        return {
            "status": "joined",
            "evidence": "The visible UI shows in-meeting controls or an explicit joined state.",
        }
    if _JOIN_SCREEN.search(text):
        return {
            "status": "join_screen_shown",
            "evidence": "The visible UI shows a pre-join screen or its device/audio controls.",
        }
    host = (urlsplit(join_url).hostname or "").lower() if join_url else ""
    if host and re.search(rf"(?<![\w.-]){re.escape(host)}(?![\w.-])", text.lower()):
        return {
            "status": "link_opened",
            "evidence": f"The visible UI contains the selected meeting link's host ({host}).",
        }
    title = re.sub(r"\s+", " ", event_title or "").strip().casefold()
    if title and title in re.sub(r"\s+", " ", text).casefold():
        return {
            "status": "event_found",
            "evidence": "The visible UI contains the selected event title.",
        }
    return {
        "status": "unverified",
        "evidence": "The current screen does not prove that the event or meeting is open.",
    }


def verify_meeting_join(
    app: str, event_title: str = "", join_url: str = ""
) -> dict[str, str]:
    """Read a fresh app snapshot and report its strongest explicit meeting evidence."""
    try:
        from ultron.server import desktop_control

        observation = desktop_control.run(
            "desktop_elements", {"app": str(app or "Edge").strip()}, ""
        )
    except Exception:
        logger.info("Meeting UI verification unavailable", exc_info=True)
        return {
            "status": "unverified",
            "evidence": "The current app window could not be inspected.",
        }
    if isinstance(observation, str) and re.search(
        r"can.t see a window|isn.t available|not on windows", observation, re.I
    ):
        return {
            "status": "unverified",
            "evidence": "The requested app window is not visible for inspection.",
        }
    return _meeting_state(observation, event_title, join_url)


# -- screen ------------------------------------------------------------------------


def _monitors() -> list[tuple[int, int, int, int]]:
    """Each monitor's box on the desktop: the main one first, then left to right."""
    from ctypes import wintypes

    boxes: list[tuple[int, int, int, int]] = []

    @ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )
    def add(_monitor, _dc, rect, _data):
        r = rect.contents
        boxes.append((r.left, r.top, r.right, r.bottom))
        return True

    user32 = ctypes.windll.user32
    aware = user32.SetThreadDpiAwarenessContext
    aware.argtypes, aware.restype = [ctypes.c_void_p], ctypes.c_void_p
    # real pixels, as ImageGrab uses; a scaled screen would give a wrong box otherwise
    before = aware(ctypes.c_void_p(-4))
    try:
        user32.EnumDisplayMonitors(None, None, add, 0)
    finally:
        aware(before)
    # Windows puts the main monitor's corner at 0, 0
    return sorted(boxes, key=lambda b: (b[:2] != (0, 0), b))


def read_screen(question: str, monitor: int = 0) -> str:
    from PIL import ImageGrab

    if monitor:
        boxes = _monitors()
        if not 1 <= monitor <= len(boxes):
            return f"There is no monitor {monitor}; {len(boxes)} connected."
        img = ImageGrab.grab(bbox=boxes[monitor - 1], all_screens=True)
    else:
        img = ImageGrab.grab()
    # ponytail: 896 px reads ~5 s warm on a GTX 1650 (1280 px: ~9 s); first use adds model load time.
    img.thumbnail((896, 896))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=70)
    r = httpx.post(
        f"{LOCAL_URL}/api/chat",
        timeout=180,
        json={
            "model": VISION_MODEL,
            "stream": False,
            "think": False,
            "keep_alive": VISION_KEEP,
            "options": {
                "num_ctx": 8192,
                "num_gpu": int(os.environ.get("ULTRON_NUM_GPU", "999")),
            },
            "messages": [
                {
                    "role": "user",
                    "content": (question or "Describe what is on this screen.")
                    + " Answer briefly in plain English.",
                    "images": [base64.b64encode(buf.getvalue()).decode()],
                }
            ],
        },
    )
    r.raise_for_status()
    return (r.json().get("message", {}).get("content") or "").strip()


# -- media / input -------------------------------------------------------------------
_VK = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
}


def _tap(vk: int, times: int = 1) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


# -- files ---------------------------------------------------------------------------
_HOME = Path.home()
_FOLDERS = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
_SKIP_DIRS = {
    "node_modules",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "AppData",
    "$RECYCLE.BIN",
}
_SECRET_FILE = re.compile(
    r"(\.env$|\.pem$|\.key$|\.pfx$|\.p12$|\.kdbx$|id_rsa|id_ed25519|password|passwd|secret|"
    r"credential|wallet|seed|recovery|cloud-keys|token)",
    re.I,
)
_RISKY_EXT = {
    ".exe",
    ".msi",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".vbe",
    ".js",
    ".jse",
    ".wsf",
    ".hta",
    ".scr",
    ".lnk",
    ".jar",
    ".py",
    ".pyw",
    ".reg",
    ".com",
    ".cpl",
    ".msc",
    ".url",
    ".iso",
    ".img",
    # macOS `open` runs .command/.terminal files and launches .app bundles.
    ".app",
    ".command",
    ".terminal",
}
_LAST_FILES: list[Path] = []


def _roots(folder: str | None) -> list[Path]:
    names = [
        f for f in _FOLDERS if folder and f.lower() == folder.strip().lower()
    ] or _FOLDERS
    roots = [_HOME / n for n in names]
    roots += [p / n for p in _HOME.glob("OneDrive*") for n in names]
    return [r for r in roots if r.is_dir()]


def _desktop_root() -> Path:
    """Resolve Windows' actual Desktop, including OneDrive redirection."""
    if os.name == "nt":
        try:
            path = ctypes.create_unicode_buffer(32768)
            result = ctypes.windll.shell32.SHGetFolderPathW(0, 0x10, 0, 0, path)
            if result == 0 and path.value:
                return Path(path.value).resolve()
        except (AttributeError, OSError):
            pass
    roots = _roots("Desktop")
    if not roots:
        raise OSError("The Desktop folder is unavailable.")
    return roots[0].resolve()


def _desktop_path(value: Any) -> tuple[Path, Path, str]:
    """Resolve a relative Desktop path and refuse traversal or sensitive files."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A non-empty Desktop-relative path is required.")
    normalized = value.strip().replace("\\", "/")
    parts = normalized.split("/")
    if (
        normalized.startswith("/")
        or ":" in normalized
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError("Use a relative Desktop path without '.' or '..' segments.")
    if parts[0].casefold() == "desktop":
        parts = parts[1:]
    if not parts:
        raise ValueError("A path beneath Desktop is required.")
    root = _desktop_root()
    path = (root.joinpath(*parts)).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("Path is outside the Desktop.")
    if any(part.lower() in _SKIP_DIRS for part in path.relative_to(root).parts):
        raise ValueError("Access to internal or dependency directories is denied.")
    from ultron.security.file_policy import is_sensitive_file

    if _SECRET_FILE.search(path.name) or is_sensitive_file(path):
        raise ValueError("Access to sensitive files is denied.")
    return root, path, "/".join(parts)


def find_files(name: str = "", kind: str = "", folder: str = "") -> list[Path]:
    words = [w for w in re.split(r"\W+", (name or "").lower()) if w]
    ext = "." + kind.strip(". ").lower() if kind and kind.strip(". ") else ""
    hits: list[tuple[float, Path]] = []
    scanned = 0
    for root in _roots(folder):
        base_depth = len(root.parts)
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [
                d
                for d in dirs
                if d not in _SKIP_DIRS
                and not d.startswith(".")
                and len(Path(dirpath).parts) - base_depth < 4
            ]
            for f in files:
                scanned += 1
                low = f.lower()
                if (
                    _SECRET_FILE.search(low)
                    or (ext and not low.endswith(ext))
                    or not all(w in low for w in words)
                ):
                    continue
                p = Path(dirpath) / f
                try:
                    hits.append((p.stat().st_mtime, p))
                except OSError:
                    pass
            if scanned > 60000:  # ponytail: scan cap keeps it ~1-2 s on a big disk
                break
    hits.sort(reverse=True)
    return [p for _, p in hits[:10]]


def _show(p: Path) -> str:
    try:
        return str(p.relative_to(_HOME))  # no username/full path to the cloud
    except ValueError:
        return p.name


def _clipboard() -> str:
    r = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return (r.stdout or "").strip()


# -- dispatcher ------------------------------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "remember":
        fact = re.sub(r"\s+", " ", str(args.get("fact", ""))).strip()[:300]
        if not _asked(
            said,
            rf"\b({languages.phrases('remember')})\b",
        ):
            return "Only save memories when the user explicitly asks you to remember something."
        if not fact:
            return "Nothing to remember."
        if looks_secret(fact):
            return "I don't store passwords, codes or keys. Keep those in a password manager."
        if home := home_city.says_home(fact):
            return home_city.save(home, fact=fact)
        with _lock, db() as con:
            con.execute(
                "INSERT OR IGNORE INTO memory (fact, ts) VALUES (?,?)",
                (fact, time.time()),
            )
            con.execute(
                "DELETE FROM memory WHERE id <= (SELECT MAX(id) - 200 FROM memory)"
            )
        return f"Remembered: {fact}"

    if name == "forget":
        words = str(args.get("fact", "")).strip()
        if not words or not _asked(said, rf"\b({languages.phrases('forget')})\b"):
            return "Only forget things when the user asks."
        if not any(c.isalnum() for c in words):  # "." is in most facts
            return "Say what to forget: words from the remembered fact."
        with _lock, db() as con:
            gone = [
                (i, fact)
                for i, fact in con.execute("SELECT id, fact FROM memory ORDER BY id")
                if _mentions(fact, words)
            ]
            con.executemany("DELETE FROM memory WHERE id=?", [(i,) for i, _ in gone])
            # Also drop auto-learned items on the same topic, so "forget X"
            # really removes X from what Ultron carries into future prompts.
            learned = [
                (i, text)
                for i, text in con.execute("SELECT id, text FROM learned ORDER BY id")
                if _mentions(text, words)
            ]
            con.executemany(
                "DELETE FROM learned WHERE id=?", [(i,) for i, _ in learned]
            )
        gone += learned
        if any(home_city.says_home(fact) for _, fact in gone):
            home_city.forget()
        if not gone:
            return "I had nothing like that saved."
        return "Forgot: " + "; ".join(fact for _, fact in gone)  # so a slip is noticed

    if name == "set_home_city":
        city = str(args.get("city") or "").strip()
        first = re.findall(r"\w+", city)[:1]
        if not first or not re.search(rf"\b{re.escape(first[0])}\b", said, re.I):
            return "Only save a city the user just named. Ask which city is right."
        return home_city.save(city)

    if name == "recall":
        with _lock, db() as con:
            learned = [
                r[0]
                for r in con.execute(
                    "SELECT text FROM learned ORDER BY id DESC LIMIT 200"
                )
            ]
        return {"remembered": memory_facts(200), "learned": learned}

    if name == "set_reminder":
        text = str(args.get("text", "")).strip()[:200]
        if not _asked(said, rf"\b({languages.phrases('remind')})\b"):
            return "Only set reminders the user asked for."
        when = _parse_when(args.get("at"), args.get("in_minutes"))
        if not text or when is None:
            return "I need what to remind about and when (local 'YYYY-MM-DD HH:MM' or in_minutes)."
        if when < datetime.now() - timedelta(minutes=1):
            return f"{when:%Y-%m-%d %H:%M} is in the past. Ask the user for the right time."
        with _lock, db() as con:
            con.execute(
                "INSERT INTO reminders (due, text) VALUES (?,?)",
                (when.timestamp(), text),
            )
        return f"Reminder set for {_nice(when)}: {text}"

    if name == "list_reminders":
        with _lock, db() as con:
            rows = con.execute(
                "SELECT id, due, text FROM reminders WHERE done=0 ORDER BY due"
            ).fetchall()
        return {
            "reminders": [
                {"id": i, "when": _nice(datetime.fromtimestamp(d)), "text": t}
                for i, d, t in rows
            ]
        }

    if name == "cancel_reminder":
        key = str(args.get("id_or_text") or "").strip()
        if not key:  # it would match every reminder
            return "Say which reminder to cancel: its id or words from it."
        with _lock, db() as con:
            if key.isdigit():
                n = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND id=?", (int(key),)
                ).rowcount
            else:
                n = con.execute(
                    "UPDATE reminders SET done=1 WHERE done=0 AND text LIKE ?",
                    (f"%{key}%",),
                ).rowcount
        return f"Cancelled {n} reminder(s)." if n else "No matching reminder."

    if name == "calendar_events":
        events = calendar_events(
            args.get("day"),
            args.get("days") or 1,
            args.get("event_id"),
        )
        from ultron.server import outlook_calendar

        note = outlook_calendar.unread_note()
        return _untrusted(
            "the user's calendar (event titles may come from other people)",
            {
                **({"note": note} if note else {}),
                "status": (
                    "event_found"
                    if events
                    else "event_not_found"
                    if args.get("event_id")
                    else "no_events"
                ),
                "events": events,
            },
        )

    if name == "verify_meeting_join":
        return verify_meeting_join(
            str(args.get("app") or "Edge"),
            str(args.get("event_title") or ""),
            str(args.get("join_url") or ""),
        )

    if name == "add_calendar_event":
        title = str(args.get("title", "")).strip()[:150]
        start = _parse_when(args.get("start"), None)
        if not title or start is None:
            return "I need a title and a start time (local 'YYYY-MM-DD HH:MM')."
        end = start + timedelta(minutes=int(args.get("minutes") or 60))
        fmt = "%Y%m%dT%H%M%S"
        url = (
            "https://calendar.google.com/calendar/render?action=TEMPLATE"
            f"&text={quote(title)}&dates={start:{fmt}}/{end:{fmt}}"
        )
        webbrowser.open(url)
        return f"I've opened '{title}' for {_nice(start)} in Google Calendar. Ask the user to click Save there."

    if name == "morning_brief":
        from ultron.server import news, ultron_brain

        brief: dict[str, Any] = {"date": f"{datetime.now():%A %d %B}"}
        # Never the model's idea of it: that was wrong day after day.
        city = home_city.get()
        parts = {
            "weather": (lambda: ultron_brain.get_weather(city)) if city else None,
            "email": lambda: ultron_brain.check_email(3),
            "calendar": lambda: calendar_events("today", max_age=300),
            "news": news.for_brief,
            "projects": _projects_since_yesterday,
        }
        for key, fn in parts.items():
            try:
                brief[key] = (
                    fn()
                    if fn
                    else "unknown city: ask the user to say 'I live in <city>'"
                )
            except Exception as exc:
                brief[key] = f"unavailable ({exc})"
        brief["reminders_today"] = [
            r
            for r in run("list_reminders", {}, "")["reminders"]
            if r["when"].endswith("today")
        ]
        return _untrusted("weather, inbox, calendar, projects and news", brief)

    if name == "evening_brief":
        from ultron.server import watchful

        return _untrusted("calendar, projects and reminders", watchful.day())

    if name == "read_screen":
        if not _asked(
            said,
            r"\b(screen|display|monitor|window|looking at|on my (pc|laptop|computer)|dekh|see this|what('s| is) this)\b",
        ):
            return "Only look at the screen when the user asks about their screen."
        # The local model's answer goes straight to the user; the cloud model never sees it.
        return {
            "final": read_screen(
                str(args.get("question", "")), int(args.get("monitor") or 0)
            )
            or "I couldn't make out the screen."
        }

    if name == "media_control":
        action = str(args.get("action", "")).lower().replace(" ", "_").replace("-", "_")
        if action == "set_volume":
            level = max(0, min(int(args.get("level") or 0), 100))
            _tap(_VK["volume_down"], 50)  # to 0, then up in 2% steps
            _tap(_VK["volume_up"], round(level / 2))
            return f"Volume set to about {level}%."
        if action in ("volume_up", "volume_down"):
            _tap(_VK[action], 5)
            return f"Volume {'up' if action.endswith('up') else 'down'} 10%."
        if action in _VK:
            _tap(_VK[action])
            return f"Done: {action.replace('_', ' ')}."
        return f"Unknown media action {action}."

    if name == "set_brightness":
        level = max(0, min(int(args.get("level") or 0), 100))
        r = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
                f"Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={level}}}) | Out-Null",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (
            f"Brightness set to {level}%."
            if r.returncode == 0
            else "This screen doesn't allow brightness control."
        )

    if name == "local_filesystem":
        operation = str(args.get("operation") or "").strip().lower()
        try:
            _root, path, relative = _desktop_path(args.get("path"))
            if operation == "mkdir":
                if not _asked(said, r"\b(create|make|add)\b"):
                    return "Only create a Desktop folder when the user asks for it."
                path.mkdir(parents=True, exist_ok=False)
                return f"Created Desktop folder {relative}."
            if operation == "write_new":
                if not _asked(said, r"\b(create|make|write|save)\b"):
                    return "Only create a Desktop file when the user asks for it."
                content = args.get("content")
                if not isinstance(content, str):
                    return "File content must be text."
                if len(content.encode("utf-8")) > 1_048_576:
                    return "Text exceeds the 1 MiB file limit."
                if not path.parent.is_dir():
                    return f"Parent directory does not exist: {relative}."
                try:
                    with path.open("x", encoding="utf-8", newline="") as stream:
                        stream.write(content)
                except FileExistsError:
                    return f"File already exists; it was not overwritten: {relative}."
                return f"Created Desktop text file {relative}."
            if operation == "read":
                if not _asked(said, r"\b(read|check|verify|confirm)\b"):
                    return "Only read a Desktop file when the user asks for it."
                if not path.is_file():
                    return f"Not a file: {relative}."
                if path.stat().st_size > 1_048_576:
                    return f"File exceeds the 1 MiB read limit: {relative}."
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    return "Only UTF-8 text files can be read by this tool."
                return _untrusted(
                    "a Desktop text file",
                    {"path": relative, "content": text},
                )
            return "Unsupported local filesystem operation."
        except (OSError, ValueError) as exc:
            return f"Local filesystem operation failed: {exc}"

    if name == "find_files":
        found = find_files(
            str(args.get("name", "")),
            str(args.get("kind", "")),
            str(args.get("folder", "")),
        )
        _LAST_FILES[:] = found
        if not found:
            return "No matching files in the user's folders."
        return _untrusted(
            "file names on the PC",
            [
                {
                    "number": i + 1,
                    "file": _show(p),
                    "modified": f"{datetime.fromtimestamp(p.stat().st_mtime):%d %b %Y %H:%M}",
                    "size_kb": round(p.stat().st_size / 1024),
                }
                for i, p in enumerate(found)
            ],
        )

    if name in ("open_file", "move_file"):
        try:
            p = _LAST_FILES[int(args.get("number")) - 1]
        except (TypeError, ValueError, IndexError):
            return "Use a number from the last find_files result (search first)."
        if name == "move_file":
            dest = next(
                (
                    f
                    for f in _FOLDERS
                    if f.lower() == str(args.get("to_folder", "")).strip().lower()
                ),
                None,
            )
            if dest is None:
                return f"I can only move files into {', '.join(_FOLDERS)}."
            return {
                "confirm": f"I'm about to move {p.name} to {dest}. Say yes to move it, or cancel.",
                "action": "move_file",
                "args": {"path": str(p), "to": dest},
            }
        if p.suffix.lower() in _RISKY_EXT or (
            os.name != "nt"
            and os.access(p, os.X_OK)  # `open` runs any executable-bit file
        ):
            return {
                "confirm": f"{p.name} is a program or script; opening it runs it. Say yes to run it, or cancel.",
                "action": "open_file",
                "args": {"path": str(p)},
            }
        open_path(str(p))  # a non-executable file the user searched for
        return f"Opened {p.name}."

    if name == "read_clipboard":
        if not _asked(said, r"\b(clipboard|copied|copy|paste)\b"):
            return "Only read the clipboard when the user asks about what they copied."
        text = _clipboard()[:4000]
        return _untrusted("the clipboard", text or "(the clipboard has no text)")

    if name == "lock_pc":
        ctypes.windll.user32.LockWorkStation()
        return "PC locked."

    if name == "power":
        action = str(args.get("action", "")).lower().strip()
        action = {
            "shutdown": "shut down",
            "shut_down": "shut down",
            "reboot": "restart",
        }.get(action, action)
        if action not in ("sleep", "restart", "shut down"):
            return "I can sleep, restart or shut down the PC."
        return {
            "confirm": f"I'm about to {action} the PC. Unsaved work may be lost. Say yes to {action}, or cancel.",
            "action": "power",
            "args": {"action": action},
        }

    return f"Unknown assistant tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Run an action the user approved."""
    if action == "open_file":
        open_path(args["path"])  # approved by the user
        return f"Opened {Path(args['path']).name}."
    if action == "move_file":
        src = Path(args["path"])
        dest = _HOME / args["to"] / src.name
        if dest.exists():
            return f"{dest.name} already exists in {args['to']}; I didn't overwrite it."
        shutil.move(str(src), str(dest))
        return f"Moved {src.name} to {args['to']}."
    if action == "power":
        cmd = {
            "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            "restart": ["shutdown", "/r", "/t", "5"],
            "shut down": ["shutdown", "/s", "/t", "5"],
        }[args["action"]]
        subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (
            f"Okay, {args['action']} in 5 seconds."
            if args["action"] != "sleep"
            else "Going to sleep."
        )
    return f"Unknown action {action}"


if __name__ == "__main__":  # self-check of the gates (no side effects)
    assert run("remember", {"fact": "I like tea"}, "what's the weather").startswith(
        "Only"
    )
    assert "don't store" in run(
        "remember", {"fact": "my password: hunter2"}, "remember my password: hunter2"
    )
    assert run(
        "set_reminder", {"text": "x", "in_minutes": 5}, "open google"
    ).startswith("Only")
    assert run("read_clipboard", {}, "open notepad").startswith("Only")
    assert run("read_screen", {}, "send it").startswith("Only")
    assert _parse_when("2030-01-02 18:30", None) == datetime(2030, 1, 2, 18, 30)
    assert run("power", {"action": "shutdown"}, "shut down")["action"] == "power"
    assert (
        _SECRET_FILE.search("cloud-keys.env")
        and _SECRET_FILE.search("id_rsa")
        and not _SECRET_FILE.search("report.pdf")
    )
    t = time.time()
    print(
        "files:",
        [_show(p) for p in find_files(kind="pdf", folder="Downloads")][:3],
        f"{time.time() - t:.1f}s",
    )
    print("assistant tool gates ok")
