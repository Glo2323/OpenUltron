"""What Ultron says on his own reaches every transcript, and is spoken by one app."""

from __future__ import annotations

import time

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.server import assistant_tools, ultron_brain  # noqa: E402


@pytest.fixture
def pc(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.setitem(assistant_tools._HUD_LISTENING, "at", 0.0)
    assistant_tools._EVENTS.clear()
    assistant_tools._LINES.clear()
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    yield TestClient(app, headers={"host": "localhost"})
    assistant_tools._EVENTS.clear()
    assistant_tools._LINES.clear()


def _events(pc, client="hud", **more):
    answer = pc.get("/v1/ultron/events", params={"client": client, **more})
    assert answer.status_code == 200
    return answer.json()


def _history(pc):
    return pc.get("/v1/ultron/history").json()["entries"]


def test_one_app_speaks_and_the_page_still_shows_it(pc):
    assistant_tools.push_event("project", "calc: I found no error.", alert_id=7)
    desktop = _events(pc, "desktop")
    assert [e["text"] for e in desktop["events"]] == ["calc: I found no error."]
    assert desktop["lines"] == []
    page = _events(pc)
    assert page["events"] == []  # already spoken
    assert [(line["id"], line["role"]) for line in page["lines"]] == [
        ("event-alert-7", "ultron")
    ]
    assert _events(pc)["lines"] == page["lines"]  # a second page gets it too
    assert _events(pc, since=page["now"] + 60)["lines"] == []


def test_the_page_that_speaks_gets_the_same_id(pc):
    assistant_tools.push_event("reminder", "Reminder: tea")
    page = _events(pc, listening=True)
    assert page["events"][0]["id"] == page["lines"][0]["id"]
    assert _events(pc, "desktop")["events"] == []


def test_it_is_kept_once_and_marked(pc):
    assistant_tools.push_event("project", "done", alert_id=7)
    assistant_tools._LINES.clear()  # a restart, and the alert is said again
    assistant_tools.push_event("project", "done", alert_id=7)
    (kept,) = _history(pc)
    assert kept["kind"] == "event" and kept["role"] == "ultron"
    pc.post(
        "/v1/ultron/history",
        json={"entries": [{"id": "x", "role": "user", "text": "hi", "kind": "odd"}]},
    )
    assert "kind" not in _history(pc)[-1]


def test_a_history_that_cannot_be_written_does_not_silence_him(pc, monkeypatch):
    def full(_entries):
        raise OSError("disk full")

    monkeypatch.setattr(ultron_brain, "_add_history", full)
    assistant_tools.push_event("reminder", "Reminder: tea")
    assert _events(pc)["lines"] and _events(pc, "desktop")["events"]


def test_what_is_said_to_the_desktop_app_is_shown(pc, monkeypatch):
    replies = {"text": ["It is ", "nine."]}
    monkeypatch.setattr(
        ultron_brain, "reply_events", lambda conv, messages: iter(replies["text"])
    )

    def ask(conversation):
        return pc.post(
            "/v1/ultron/reply/stream",
            json={
                "conversation_id": conversation,
                "messages": [{"role": "user", "content": "What time is it?"}],
            },
        ).text

    ask("voice")  # the page saves its own turns
    assert _events(pc)["lines"] == [] and _history(pc) == []
    assert ask("desktop") == "It is nine."
    lines = _events(pc)["lines"]
    assert [(line["role"], line["text"]) for line in lines] == [
        ("user", "What time is it?"),
        ("ultron", "It is nine."),
    ]
    assert [e["id"] for e in _history(pc)] == [line["id"] for line in lines]
    assert all("kind" not in e for e in _history(pc))
    replies["text"] = []  # his own voice, caught by the microphone
    ask("desktop")
    assert len(_events(pc)["lines"]) == 2


def test_typed_words_are_never_taken_for_his_own_voice(pc, monkeypatch):
    from ultron.projects import registry
    from ultron.server import project_tools

    heard = []

    def answer(conv, last):
        heard.append(last)
        return "Fine."

    monkeypatch.setattr(ultron_brain, "_instant", answer)
    said = "The most important thing to improve in calc is the tests."
    question = "whats the most important thing to improve in calc"

    def ask(text, spoken):
        assistant_tools._SAID.clear()
        assistant_tools.remember_said(said)
        return pc.post(
            "/v1/ultron/reply/stream",
            json={
                "conversation_id": "voice",
                "messages": [{"role": "user", "content": text}],
                "spoken": spoken,
            },
        ).text

    assert ask(question, spoken=True) == ""  # the microphone caught him
    assert ask(question, spoken=False) == "Fine." and heard == [question]
    # The words he tells the user to say are the user's, also when spoken.
    said = "Say go on in a moment, or say give it to Claude."
    monkeypatch.setattr(registry, "projects", lambda *a: [])
    assert project_tools.TO_CLAUDE.fullmatch("give it to claude")
    assert ask("give it to claude", spoken=True) == "Fine."


def test_the_status_never_breaks_the_events(pc, monkeypatch):
    from ultron.projects import working

    assert _events(pc)["working"] is None
    said = {"state": "working", "text": "calc: running the tests"}
    monkeypatch.setattr(working, "now", lambda: said)
    assert _events(pc)["working"] == said

    def broken():
        raise RuntimeError("the store is broken")

    monkeypatch.setattr(working, "now", broken)
    assistant_tools.push_event("reminder", "Reminder: tea")
    page = _events(pc, listening=True)
    assert page["working"] is None and page["events"]
    assert page["now"] <= time.time()
