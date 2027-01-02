"""A spoken "Yes." may close an app the owner asked to close, and nothing bigger."""

from __future__ import annotations

import time

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron import voice_id
from ultron.server import pc_control
from ultron.server import ultron_brain as brain

REFUSED = "couldn't confirm that was your voice"


class Proc:
    info = {"name": "olk.exe"}


@pytest.fixture
def closed(monkeypatch):
    done = []
    monkeypatch.setattr(pc_control, "_match_processes", lambda name: [Proc()])
    monkeypatch.setattr(
        pc_control,
        "execute",
        lambda action, args: done.append((action, args)) or "Closed Outlook.",
    )
    for name in ("_DRAFTS", "_OWNER_MATCH", "_USER_SURE"):
        monkeypatch.setattr(brain, name, {})
    monkeypatch.setattr(voice_id, "active", lambda: True)
    return done


@pytest.fixture
def speak(closed, monkeypatch):
    app = FastAPI()
    app.include_router(brain.ultron_router)
    client = TestClient(app, base_url="http://127.0.0.1")

    def say(text, score):
        """As the page does it: the voice check first, then the words."""
        monkeypatch.setattr(voice_id, "score", lambda clip: score)
        pcm = np.zeros(8000, np.int16).tobytes()
        url = "/v1/ultron/voice/check?rate=16000&conv=voice"
        if not client.post(url, content=pcm).json()["owner"]:
            return "ignored"
        body = {"messages": [{"role": "user", "content": text}], "spoken": True}
        return client.post("/v1/ultron/reply/stream", json=body).text

    return say


def ask(said, conv="voice"):
    return brain._run_tool(conv, "close_app", {"name": "outlook"}, said)


def test_a_short_yes_closes_what_the_owner_asked_to_close(speak, closed):
    brain._USER_SURE["voice"] = time.time()  # "Ultron, close Outlook" was their voice
    ask("close outlook")
    assert "close Outlook (1 process)" in brain._DRAFTS["voice"]["say"]
    assert speak("Yes.", None) == "Closed Outlook."
    assert len(closed) == 1


def test_it_does_not_when_nobody_knows_who_asked(speak, closed):
    ask("close outlook")
    assert speak("Yes.", None) == "ignored"
    brain._USER_SURE["voice"] = time.time()  # only after the question: too late
    assert speak("Yes.", None) == "ignored"
    assert not closed


def test_another_voice_still_answers_nothing(speak, closed):
    brain._USER_SURE["voice"] = time.time()
    ask("close outlook")
    assert speak("Yes, go ahead and close it", 0.1) == "ignored"
    assert not closed


@pytest.mark.parametrize("action", ["clean_temp", "open_url", "desktop_click"])
def test_bigger_steps_still_need_a_voice_that_can_be_judged(speak, closed, action):
    brain._USER_SURE["voice"] = time.time()
    brain._DRAFTS["voice"] = {
        "ts": time.time(), "kind": "pc", "say": "?", "action": action, "args": {},
    }  # fmt: skip
    assert speak("Yes.", None) == "ignored"
    brain._DRAFTS["voice"] = {
        "ts": time.time(),
        "to": "a@b.c",
        "subject": "",
        "body": "",
    }
    assert speak("Yes.", None) == "ignored"


@pytest.mark.parametrize(
    "said",
    [
        "Ultron close outlook. Yes, I approve you to close it.",
        "close outlook, you have my permission",
        "please close outlook without asking",
        "close outlook, yes",
    ],
)
def test_a_yes_in_the_same_sentence_counts(closed, said):
    brain._USER_SURE["voice"] = time.time()
    assert ask(said) == "Closed Outlook."
    assert not brain._DRAFTS


@pytest.mark.parametrize(
    "said",
    [
        "close outlook",
        "close outlook, I don't approve closing chrome",
        "I approve you to close outlook when I'm done",
        "close chrome, yes I approve",
        "did I say you have my permission to close outlook?",
    ],
)
def test_anything_less_is_asked_about(closed, said):
    brain._USER_SURE["voice"] = time.time()
    assert ask(said).startswith("Prepared but NOT")
    assert not closed


def test_it_is_asked_about_when_the_voice_was_not_theirs(closed):
    assert ask("close outlook, yes I approve").startswith("Prepared but NOT")


def test_the_whole_exchange_with_the_question_still_open(speak, closed):
    brain._USER_SURE["voice"] = time.time()
    ask("close outlook")
    said = "Ultron close outlook. Yes, I approve you to close it."
    assert speak(said, 0.5) == "Closed Outlook."
    assert len(closed) == 1


def test_yes_ultron_is_judged_for_any_step(speak, monkeypatch):
    draft = {"kind": "pc", "mod": "nope", "say": "?", "action": "x", "args": {}}
    for score, heard in ((0.35, "That action is disabled."), (0.2, "ignored")):
        monkeypatch.setattr(voice_id, "score_answer", lambda clip, s=score: s)
        brain._DRAFTS["voice"] = {**draft, "ts": time.time()}
        assert speak("Yes, Ultron.", None) == heard


def test_a_short_request_is_enough_to_know_the_owner(speak, closed, monkeypatch):
    monkeypatch.setattr(voice_id, "score_answer", lambda clip: 0.35)
    monkeypatch.setattr(brain, "_instant", lambda conv, said: "Hm?")
    speak("Ultron, close Outlook.", None)
    ask("close outlook")
    monkeypatch.setattr(voice_id, "score_answer", lambda clip: None)
    assert speak("Yes.", None) == "Closed Outlook."


@pytest.mark.parametrize(
    ("score", "heard"), [(0.2, "Closed Outlook."), (0.1, "ignored")]
)
def test_a_clearly_different_short_yes_is_refused(
    speak, closed, monkeypatch, score, heard
):
    brain._USER_SURE["voice"] = time.time()
    ask("close outlook")
    monkeypatch.setattr(voice_id, "score_answer", lambda clip: score)
    assert speak("Yes, Ultron.", None) == heard


def test_an_answer_needs_less_voice_than_a_sentence(monkeypatch):
    monkeypatch.setattr(voice_id, "active", lambda: True)
    monkeypatch.setattr(voice_id, "embed", lambda clip: np.ones(1))
    monkeypatch.setattr(voice_id, "_owner", lambda: np.ones(1))
    voice = np.ones(int(16000 * 0.5), np.float32)
    assert voice_id.score(voice) is None and voice_id.score_answer(voice) == 1.0
    assert voice_id.score_answer(voice[:4800]) is None


def test_yes_i_approve_is_a_yes():
    for said in (
        "Yes, I approve.",
        "yes I approve it, Ultron",
        "Yes, Ultron, please go ahead",
    ):
        assert brain._YES.match(said)
    assert not brain._YES.match("yes I approve of your taste but don't")
