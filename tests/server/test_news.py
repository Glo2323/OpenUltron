"""The news: what counts as asking for it, which stories pass, and who stands in."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from ultron.server import news


def feed(*items):
    now = datetime.now(timezone.utc)
    rows = "".join(
        f"<item><title>{title}</title><link>{link}</link>"
        f"<pubDate>{format_datetime(now - timedelta(hours=hours))}</pubDate></item>"
        for title, hours, link in items
    )
    return f"<rss><channel>{rows}</channel></rss>"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(news, "_cache", {})
    monkeypatch.setattr(news, "_last", [])
    for name in ("ULTRON_NEWS_REGION", "ULTRON_NEWS_TOPIC"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def web(monkeypatch):
    """Fake feeds: part of an address -> its text, or an error to raise."""
    pages, asked = {}, []

    def get(url):
        asked.append(url)
        for part, answer in pages.items():
            if part in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(news, "_get", get)
    pages["asked"] = asked
    return pages


@pytest.mark.parametrize(
    "ask,args",
    [
        ("the latest news", {"topic": "top"}),
        ("What's the latest news?", {"topic": "top"}),
        ("news", {"topic": "top"}),
        ("today's headlines", {"topic": "top"}),
        ("any tech news today", {"topic": "technology"}),
        ("the latest sports news", {"topic": "sports"}),
        ("what's happening in the world today", {"topic": "top"}),
        ("news about SpaceX", {"about": "SpaceX"}),
        ("the latest news on the Dallas Cowboys", {"about": "Dallas Cowboys"}),
        ("the news about technology", {"topic": "technology"}),
        ("the news in the world", {"topic": "world"}),
    ],
)
def test_asking_for_news(ask, args):
    assert news.wanted(ask) == args


@pytest.mark.parametrize(
    "ask",
    [
        "any news on my project",
        "any news from Claude Code",
        "open the news tab",
        "open the news app",
        "news about my meeting",
        "good news, I got the job",
        "how is uptime-monitoring going",
        "play some music",
        "",
    ],
)
def test_not_the_news(ask):
    assert news.wanted(ask) is None


def test_stories_are_new_different_and_real_news(web):
    web["news.google"] = feed(
        ("Senate passes the budget bill - Reuters", 1, "https://a"),
        ("Budget bill passes Senate vote - CNN", 2, "https://b"),
        ("NYT Connections hints for today - Forbes", 1, "https://c"),
        ("Old storm report - AP", 90, "https://d"),
        ("Rocket reaches orbit - BBC", 3, "https://e"),
    )
    found = news.run("latest_news", {}, "")
    assert found["untrusted"]  # titles are text from outside
    assert [(s["title"], s["source"]) for s in found["data"]] == [
        ("Senate passes the budget bill", "Reuters"),
        ("Rocket reaches orbit", "BBC"),
    ]
    assert found["data"][0]["when"] == "1 h ago"


def test_bbc_stands_in(web):
    web["news.google"] = httpx.ReadTimeout("slow")
    web["bbci"] = feed(("Talks go on in Geneva", 1, "https://a"))
    assert news.latest()[0]["source"] == "BBC"


def test_a_page_that_is_no_feed_is_a_failure(web):
    web["news.google"] = "<html><p>consent"
    web["bbci"] = feed(("Talks go on in Geneva", 1, "https://a"))
    assert news.latest()[0]["source"] == "BBC"


def test_offline_says_so_and_invents_nothing(web):
    assert news.run("latest_news", {}, "") == "I can't reach the news right now."


def test_nothing_found_is_not_a_failure(web):
    web["news.google"] = feed()
    said = news.run("latest_news", {"about": "Zyxxy"}, "")
    assert said == "I found no recent news about Zyxxy."


def test_an_unknown_topic_is_searched_for(web):
    web["news.google"] = feed(("Race in Monaco - ESPN", 1, "https://a"))
    news.latest("Formula 1")
    assert "/search?q=Formula+1" in web["asked"][0]


def test_asked_again_soon_uses_what_it_has(web):
    web["news.google"] = feed(("Rocket reaches orbit - BBC", 1, "https://a"))
    news.latest()
    news.latest()
    assert len(web["asked"]) == 1


def test_region(web, monkeypatch):
    monkeypatch.setenv("ULTRON_NEWS_REGION", "gb:en")
    web["news.google"] = feed(("Rocket reaches orbit - BBC", 1, "https://a"))
    news.latest()
    assert "gl=GB" in web["asked"][0]


def test_open_a_story_that_was_read(web, monkeypatch):
    opened = []
    monkeypatch.setattr(news.webbrowser, "open", opened.append)
    assert "Ask for the news first" in news.run("latest_news", {"open": 1}, "")
    web["news.google"] = feed(
        ("Rocket reaches orbit - BBC", 1, "https://good"),
        ("Senate passes budget - CNN", 1, "file:///C:/bad.exe"),
    )
    news.run("latest_news", {}, "")
    assert "Which of those" in news.run("latest_news", {"open": 9}, "")
    assert "no safe link" in news.run("latest_news", {"open": 2}, "")
    assert opened == []
    assert "Opened story 1" in news.run("latest_news", {"open": 1}, "")
    assert opened == ["https://good"]


def test_the_brief_covers_the_chosen_subject(web, monkeypatch):
    monkeypatch.setenv("ULTRON_NEWS_TOPIC", "technology")
    web["news.google"] = feed(("Chip sales rise - WSJ", 1, "https://a"))
    assert news.for_brief()[0]["title"] == "Chip sales rise"
    assert "TECHNOLOGY" in web["asked"][0]


def test_the_brain_has_the_tool_and_fetches_first(monkeypatch):
    from ultron.server import ultron_brain as b

    assert "latest_news" in {t["function"]["name"] for t in b._all_tools()}
    calls = []
    monkeypatch.setattr(
        b, "_run_tool", lambda conv, name, args, said: calls.append((name, args)) or "x"
    )
    monkeypatch.setattr(b, "desktop_control_enabled", lambda: False)
    monkeypatch.setattr(news, "_told", {})
    assert b._instant("t", "open the second one") is None  # on the screen, not news
    assert b._prefetch("t", "Ultron, tell me the latest news").startswith("x\n")
    assert b._instant("t", "Ultron, open the second one please") == "x"
    assert b._instant("t", "open number 3") == "x"
    assert b._instant("other", "open the second one") is None
    b._instant("t", "tell me a joke")
    assert b._instant("t", "open the first one") is None  # the talk has moved on
    assert calls == [
        ("latest_news", {"topic": "top"}),
        ("latest_news", {"open": 2}),
        ("latest_news", {"open": 3}),
    ]
