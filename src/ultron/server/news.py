"""The latest news: headlines by topic, news about anything, and opening a story.

Headlines come from Google News' public feeds, which need no key; the BBC's feeds
stand in when Google doesn't answer. Titles are text from outside: they go to the
model as untrusted data and are never followed as instructions.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import webbrowser
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx

logger = logging.getLogger(__name__)

# What people call a topic: Google's section and the BBC's feed for it.
_SECTIONS = {
    "top": ("", "news"),
    "world": ("WORLD", "news/world"),
    "national": ("NATION", "news/world/us_and_canada"),
    "business": ("BUSINESS", "news/business"),
    "technology": ("TECHNOLOGY", "news/technology"),
    "sports": ("SPORTS", "sport"),
    "science": ("SCIENCE", "news/science_and_environment"),
    "health": ("HEALTH", "news/health"),
    "entertainment": ("ENTERTAINMENT", "news/entertainment_and_arts"),
}
_SAME = {
    "international": "world", "global": "world", "us": "national", "u.s": "national",
    "american": "national", "finance": "business", "financial": "business",
    "economy": "business", "market": "business", "tech": "technology",
    "sport": "sports", "medical": "health", "celebrity": "entertainment",
    "movie": "entertainment", "breaking": "top", "general": "top", "main": "top",
}  # fmt: skip
CACHE_S = 300
TIMEOUT_S = 6.0
OLDEST_H = {"headlines": 48, "about": 24 * 14}
# Regular columns that a feed counts as news.
_FILLER = re.compile(
    r"\b(?:wordle|nyt (?:connections|strands|mini)|connections hints?|crossword|"
    r"horoscopes?|lottery|powerball|mega millions|quiz of the)\b",
    re.I,
)
_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_last: list[dict[str, Any]] = []  # what was read out last, for "open the second one"
_LOCK = threading.Lock()


def _region() -> tuple[str, str]:
    """(country, language), from ULTRON_NEWS_REGION such as ``US:en``."""
    match = re.fullmatch(
        r"([A-Za-z]{2}):([A-Za-z]{2})", os.environ.get("ULTRON_NEWS_REGION", "").strip()
    )
    return (match[1].upper(), match[2].lower()) if match else ("US", "en")


def _urls(topic: str, about: str) -> list[str]:
    country, language = _region()
    where = f"hl={language}-{country}&gl={country}&ceid={country}:{language}"
    google = "https://news.google.com/rss"
    if about:
        return [f"{google}/search?q={quote_plus(about)}&{where}"]
    section, bbc = _SECTIONS[topic]
    first = f"{google}/headlines/section/topic/{section}" if section else google
    return [f"{first}?{where}", f"https://feeds.bbci.co.uk/{bbc}/rss.xml"]


def _get(url: str) -> str:
    r = httpx.get(url, timeout=TIMEOUT_S, follow_redirects=True)
    r.raise_for_status()
    return r.text


def _age(ts: datetime | None) -> float | None:
    """Hours since then, or None when the feed doesn't say."""
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - ts).total_seconds() / 3600)


def _ago(hours: float | None) -> str:
    if hours is None:
        return "time unknown"
    if hours < 1:
        return f"{max(1, round(hours * 60))} min ago"
    if hours < 36:
        return f"{round(hours)} h ago"
    return f"{round(hours / 24)} days ago"


def _words(title: str) -> set[str]:
    return set(re.findall(r"[^\W_]{4,}", title.lower()))


def _same_story(a: str, b: str) -> bool:
    one, two = _words(a), _words(b)
    return bool(one and two) and len(one & two) >= 0.6 * min(len(one), len(two))


def _stories(xml: str, source: str, oldest: float) -> list[dict[str, Any]]:
    from ultron.connectors.news_rss import _parse_pub_date, _parse_rss_items

    found: list[dict[str, Any]] = []
    for item in _parse_rss_items(xml, max_items=60):
        title, by = " ".join(item["title"].split()), source
        if not source and " - " in title:  # Google ends a title with its publisher
            title, by = title.rsplit(" - ", 1)
        hours = _age(_parse_pub_date(item["pubDate"]))
        if (
            not title
            or _FILLER.search(title)
            or (hours is not None and hours > oldest)
            or any(_same_story(title, s["title"]) for s in found)
        ):
            continue
        found.append(
            {"title": title[:200], "source": by[:60], "hours": hours,
             "link": item["link"]}
        )  # fmt: skip
    return found


def topic_of(value: str) -> str:
    """The section a word names, or "" when it is a subject to search for."""
    word = re.sub(r"\s+news$", "", value.strip().lower().strip(".")) or "top"
    word = _SAME.get(word, word)
    return word if word in _SECTIONS else ""


def latest(topic: str = "", about: str = "", count: int = 5) -> list[dict[str, Any]]:
    """The newest stories. Raises RuntimeError when no source can be reached."""
    section = topic_of(topic)
    if not about and not section:
        about = topic  # "Formula 1" is no section, but it can be searched for
    about = " ".join(about.split())[:120]
    urls = _urls(section or "top", about)
    oldest = OLDEST_H["about" if about else "headlines"]
    kept = _cache.get(urls[0])
    if kept and time.monotonic() - kept[0] < CACHE_S:
        return kept[1][:count]
    answered = False
    for url in urls:
        source = "BBC" if "bbci" in url else ""
        try:
            stories = _stories(_get(url), source, oldest)
        except (httpx.HTTPError, SyntaxError, ValueError) as exc:
            # ET.ParseError is a SyntaxError: a page that isn't a feed
            logger.warning("News from %s failed: %s", urlparse(url).hostname, exc)
            continue
        answered = True
        if stories:
            _cache[urls[0]] = (time.monotonic(), stories)
            return stories[:count]
    if not answered:
        raise RuntimeError("I can't reach the news right now.")
    return []


def _view(stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"number": n, "title": s["title"], "source": s["source"],
         "when": _ago(s["hours"])}
        for n, s in enumerate(stories, 1)
    ]  # fmt: skip


def for_brief(count: int = 4) -> list[dict[str, Any]]:
    """Headlines for the morning brief, on the subject the user chose."""
    chosen = os.environ.get("ULTRON_NEWS_TOPIC", "").strip()
    return _view(latest(chosen, count=count))


# -- the tool ----------------------------------------------------------------------

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "latest_news",
            "description": "Today's news. Use it for any question about news, "
            "headlines or what is happening, not web_search. Name each story's source "
            "and only say what the titles say. open: the number of a story read out "
            "before, to open it in the user's browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "enum": list(_SECTIONS)},
                    "about": {
                        "type": "string",
                        "description": "A person, place, company or subject.",
                    },
                    "count": {"type": "integer", "description": "1 to 10, normally 5."},
                    "open": {"type": "integer", "description": "Story to open."},
                },
            },
        },
    }
]
NAMES = {"latest_news"}


def _number(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _open(number: int) -> str:
    with _LOCK:
        stories = list(_last)
    if not stories:
        return "I haven't read any news yet. Ask for the news first."
    if not 1 <= number <= len(stories):
        return f"I read {len(stories)} stories. Which of those?"
    story = stories[number - 1]
    if urlparse(story["link"]).scheme != "https":
        return "That story has no safe link to open."
    webbrowser.open(story["link"])
    return f"Opened story {number}, from {story['source'] or 'its publisher'}."


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if args.get("open"):
        return _open(_number(args["open"], 0))
    count = min(10, max(1, _number(args.get("count"), 5)))
    topic, about = str(args.get("topic") or ""), str(args.get("about") or "")
    try:
        stories = latest(topic, about, count)
    except RuntimeError as exc:
        return str(exc)
    if not stories:
        return f"I found no recent news about {about or topic}."
    with _LOCK:
        _last[:] = stories
    return {"untrusted": "news headlines", "data": _view(stories)}


# -- plain questions ------------------------------------------------------------------

_TOPIC = "|".join(sorted({*_SECTIONS, *_SAME} - {"general", "main"}, key=len)[::-1])
_WHEN = r"(?: (?:today|tonight|now|right now|this (?:morning|evening|week)|please))*"
_NEWS = re.compile(
    r"(?:(?:what(?:'s|’s| is| are)?|read|get|any|is there(?: any)?|about|"
    r"catch me up on|update me on) )*"
    r"(?:(?:me|the|today(?:'s|’s)?|latest|current|recent|newest|new|some|all|big|"
    r"biggest) )*"
    rf"(?:(?P<topic>{_TOPIC})\.? )?(?:news|headlines|top stories)"
    rf"(?: headlines| stories)?{_WHEN}"
    r"(?: (?:about|on|in|from|regarding|for|with) (?:the )?(?P<about>.{2,80}?))?"
    rf"{_WHEN}",
    re.I,
)
_WORLD = re.compile(
    rf"what(?:'s|’s| is) (?:happening|going on|new) in the (?:world|news){_WHEN}", re.I
)
_NOT_NEWS = re.compile(
    r"\b(?:my|our|your|projects?|claude code|github|calendar|meetings?|e-?mails?|"
    r"inbox|tab|page|website|app)\b",
    re.I,
)


def wanted(ask: str) -> dict[str, Any] | None:
    """What a plain question asks of the news, or None when it is about something
    else. *ask* is without "Ultron", "tell me" and the like."""
    text = ask.strip().rstrip("?!. ")
    if len(text) > 160:
        return None
    if _WORLD.fullmatch(text):
        return {"topic": "top"}
    match = _NEWS.fullmatch(text)
    if not match or _NOT_NEWS.search(text):
        return None
    about = (match["about"] or "").strip()
    if about.lower() in ("world", "us", "u.s", "united states", "america"):
        about, topic = "", "world" if about.lower() == "world" else "national"
        return {"topic": topic}
    if about and topic_of(about):
        return {"topic": topic_of(about)}
    if about:
        return {"about": about}
    return {"topic": topic_of(match["topic"] or "top")}


_ORDINALS = ("first", "second", "third", "fourth", "fifth")
_OPEN = re.compile(
    r"(?:open|show me|read)(?: up)? (?:me )?(?:the )?(?:story |number |#)*"
    rf"(?:(?P<word>{'|'.join(_ORDINALS)})|(?P<digit>\d{{1,2}})(?:st|nd|rd|th)?)"
    r"(?: (?:one|story|article|headline|link))?(?: please)?",
    re.I,
)
_told: dict[str, bool] = {}  # conversations whose last question was about the news
HOW_TO_SAY = (
    "Tell the stories as a short numbered list with the numbers above, one line and "
    "the source for each. Add nothing the titles don't say. Then offer to open one. "
    "You have the news now, so don't fetch it again."
)


def ask_for(conv: str, ask: str) -> dict[str, Any] | None:
    """The tool call for a question about the news, remembered for `open_asked`."""
    args = wanted(ask)
    if args:
        _told[conv] = True
    return args


def open_asked(conv: str, text: str) -> dict[str, Any] | None:
    """ "Open the second one" is a story only right after the news. Anywhere else it
    is something on the user's screen. Called once for every message."""
    match = _OPEN.fullmatch(text.strip().rstrip("?!. ")) if _told.get(conv) else None
    if match is None:
        _told.pop(conv, None)
        return None
    word = (match["word"] or "").lower()
    return {"open": _ORDINALS.index(word) + 1 if word else int(match["digit"])}


__all__ = [
    "HOW_TO_SAY",
    "NAMES",
    "TOOLS",
    "ask_for",
    "for_brief",
    "latest",
    "open_asked",
    "run",
    "topic_of",
    "wanted",
]
