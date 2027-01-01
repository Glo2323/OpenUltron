"""What Ultron says by himself: at the right time, once, and nothing made up."""

import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import psutil
import pytest

from tests.projects.conftest import app, db, home, until, work  # noqa: F401
from ultron.projects import assign, commands, monitor, notify, registry
from ultron.server import assistant_tools, news, ultron_brain, watchful

NOW = datetime(2027, 1, 4, 14, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fresh(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        watchful, "_state", {"looked": 0.0, "calendar": 0.0, "events": []}
    )
    monkeypatch.setattr(notify, "_send", lambda *a: None)
    monkeypatch.delenv("GOOGLE_CALENDAR_ICS", raising=False)


def texts():
    return [a["text"] for a in notify.recent(20) if a["kind"] == "heads_up"]


def test_a_meeting_is_announced_once_and_in_time(monkeypatch):
    def event(minutes, **more):
        start = (NOW + timedelta(minutes=minutes)).isoformat()
        return {
            "event_id": f"e{minutes}",
            "title": f"In {minutes}",
            "start": start,
            **more,
        }

    monkeypatch.setenv("GOOGLE_CALENDAR_ICS", "https://x")
    found = [event(8, join_url="https://x"), event(45), event(-5),
             {"event_id": "d", "title": "All day", "start": "2027-01-04"}]  # fmt: skip
    asked = []
    monkeypatch.setattr(
        assistant_tools, "calendar_events", lambda *a, **k: asked.append(1) or found
    )
    watchful.meetings(NOW)
    watchful.meetings(NOW + timedelta(minutes=1))
    assert texts() == ["“In 8” starts in 8 minutes. It has a link to join."]
    assert len(asked) == 1  # not every minute


def test_a_full_disk_is_said_once(monkeypatch):
    part = SimpleNamespace(mountpoint="M:\\", fstype="NTFS", opts="rw,fixed")
    monkeypatch.setattr(watchful.psutil, "disk_partitions", lambda all: [part])
    use = SimpleNamespace(total=500e9, free=200e9, percent=60)
    monkeypatch.setattr(watchful.psutil, "disk_usage", lambda p: use)
    watchful.disks(NOW)
    assert not texts()
    use.free, use.percent = 4e9, 99.2
    watchful.disks(NOW)
    watchful.disks(NOW)
    assert texts() == ["M:\\ has 4.0 GB left of 500 GB."]


def test_an_app_that_goes_down_is_noticed(app, db):  # noqa: F811
    (app / "serve.py").write_text(
        "import http.server, threading, time\n"
        "H = http.server.BaseHTTPRequestHandler\n"
        "s = http.server.HTTPServer(('127.0.0.1', 0), H)\n"
        "threading.Thread(target=s.serve_forever, daemon=True).start()\n"
        "while not open('stop').read(): time.sleep(0.05)\n"
        "s.server_close()\ntime.sleep(60)\n"  # alive, like a watcher after a crash
    )
    (app / "stop").write_text("")
    project = registry.register(app)
    run = commands.start([sys.executable, "serve.py"], app, project_id=project["id"],
                         kind="dev", timeout=0)  # fmt: skip
    until(lambda: assign.ports_of(db.get("runs", run["id"])))
    watchful.apps(db)
    assert not texts()
    (app / "stop").write_text("now")
    until(lambda: not assign.ports_of(db.get("runs", run["id"])))
    watchful.apps(db)
    assert not texts()  # it may be a restart
    watchful.apps(db)
    watchful.apps(db)
    assert len(texts()) == 1 and "no longer answers" in texts()[0]
    commands.stop(db.get("runs", run["id"]), db)


def test_an_app_that_ended_with_ultron_is_told_once_and_calmly(app, db):  # noqa: F811
    project = registry.register(app)
    run = commands.start([sys.executable, "-c", "import time; time.sleep(60)"], app,
                         project_id=project["id"], kind="dev", timeout=0)  # fmt: skip
    run = until(lambda: db.get("runs", run["id"])["pid"] and db.get("runs", run["id"]))
    db.meta(f"app-up:{run['id']}", "3000")
    psutil.Process(run["supervisor_pid"]).kill()
    until(lambda: commands.refresh(run, db)["state"] == commands.LOST)
    watchful.apps(db)
    monitor.Monitor(db).runs()
    watchful.apps(db)
    assert len(notify.recent(20)) == 1 and "isn't running any more" in texts()[0]
    assert "find the error" not in texts()[0]


def test_an_app_the_user_stopped_is_no_news(app, db):  # noqa: F811
    project = registry.register(app)
    run = commands.start([sys.executable, "-c", "import time; time.sleep(60)"], app,
                         project_id=project["id"], kind="dev", timeout=0)  # fmt: skip
    db.meta(f"app-up:{run['id']}", "3000")
    commands.stop(run, db)
    watchful.apps(db)
    assert not texts()


def test_the_evening_has_facts_only(app, db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(assistant_tools, "calendar_events", lambda *a, **k: [])
    monkeypatch.setattr(assistant_tools, "run", lambda *a: {"reminders": []})
    assert not watchful.worth_telling(watchful.day())
    project = registry.register(app)
    notify.alert("project_completed", "x", "calc works.", project_id=project["id"],
                 dedupe="1")  # fmt: skip
    found = watchful.day()
    assert found["done_today"] == ["calc works."]
    assert found["commits_today"] == ["calc: First version"]
    assert watchful.worth_telling(found)


@pytest.mark.parametrize("hour, idle, told, due", [
    (20, 0, "", False), (21, 0, "", True), (21, 900, "", False),
    (22, 0, "2027-01-04", False), (21, None, "", False),
])  # fmt: skip
def test_the_evening_comes_once_and_to_someone(hour, idle, told, due):
    now = datetime(2027, 1, 4, hour, 5)
    assert watchful.evening_due(now, "21:00", idle, told) is due
    assert not watchful.evening_due(now, "", idle, told)


def test_a_look_that_fails_does_not_end_the_others(monkeypatch):
    done = []
    monkeypatch.setattr(watchful, "meetings", lambda now: 1 / 0)
    monkeypatch.setattr(watchful, "apps", lambda: done.append(1))
    watchful.look(NOW)
    watchful.look(NOW)  # within the same minute
    assert done == [1]


# -- more about a story --------------------------------------------------------


@pytest.fixture
def told(monkeypatch):
    stories = [{"title": "Rocket lands safely after long flight", "source": "Site",
                "hours": 1, "link": "https://news.google.com/x"}]  # fmt: skip
    monkeypatch.setattr(news, "_last", stories)
    monkeypatch.setattr(news, "_told", {"c": True})
    return stories


def test_more_about_a_story_reads_the_article(told, monkeypatch):
    monkeypatch.setattr(ultron_brain, "web_search", lambda q: [
        {"title": "Something else entirely here", "link": "https://no", "snippet": ""},
        {"title": "Rocket lands safely after long flight", "link": "https://site/a",
         "snippet": "s"},
    ])  # fmt: skip
    asked = []
    monkeypatch.setattr(
        news, "_article", lambda u: asked.append(u) or "It landed. " * 60
    )
    assert news.open_asked("c", "tell me more about number 1") is None
    args = news.ask_for("c", "more about number 1")
    assert args == {"details": 1}
    got = news.run("latest_news", args, "")
    assert asked == ["https://site/a"] and "It landed" in got["data"]["text"]
    assert news.ask_for("other", "more about number 1") is None


def test_an_article_that_cannot_be_read_is_not_made_up(told, monkeypatch):
    monkeypatch.setattr(ultron_brain, "web_search", lambda q: [])
    assert "couldn't read that article" in news.run("latest_news", {"details": 1}, "")


def test_an_article_never_leads_into_the_users_network():
    assert news._article("https://127.0.0.1/x") == ""
    assert news._article("http://example.com/") == ""


def test_an_article_is_its_paragraphs():
    page = news._Paragraphs()
    long = "This is a sentence of the article that is long enough to count as text. "
    page.feed(
        f"<nav><p>{long}menu</p></nav><p>{long}</p><script>p</script><p>Short</p>"
    )
    assert page.found == [long.strip()]
