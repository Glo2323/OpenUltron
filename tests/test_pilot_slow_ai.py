"""Pilot moves to the brain's model when its own stays silent."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from types import SimpleNamespace as NS

import httpx
import pytest

from ultron.server import pilot_mode as pm
from ultron.server import ultron_brain as b


def text(s: str) -> str:
    return "data: " + json.dumps({"choices": [{"delta": {"content": s}}]})


KEEPALIVE = 'data: {"model": "keepalive"}'


@pytest.fixture
def ai(monkeypatch):
    """OmniRoute with scripted lines per model; `ai.asked` lists who was asked.

    `ai.status` answers a model with an HTTP error instead, the way a provider
    answers a bad key or a missing local model (Ollama's 404).
    """
    fake = NS(asked=[], lines={}, status={})

    @contextmanager
    def stream(_method, _url, json, **_kw):  # noqa: A002
        model = json["model"]
        fake.asked.append(model)

        def raise_for_status() -> None:
            code = fake.status.get(model)
            if code:
                raise httpx.HTTPStatusError(
                    f"HTTP {code}",
                    request=httpx.Request("POST", "http://127.0.0.1"),
                    response=httpx.Response(code),
                )

        def lines():
            for item in fake.lines[model]:
                if isinstance(item, Exception):
                    raise item
                if isinstance(item, float):
                    time.sleep(item)
                else:
                    yield item

        yield NS(raise_for_status=raise_for_status, iter_lines=lines)

    monkeypatch.setattr(httpx, "stream", stream)
    # OmniRoute's own URL: which endpoint failed decides the wording, and a plain
    # 127.0.0.1 would take the "a provider answered" branch every time.
    chat = f"{b.OMNIROUTE}/v1/chat/completions"
    monkeypatch.setattr(b, "_endpoint", lambda m: (chat, {}, "brain"))
    monkeypatch.setattr(pm, "MODEL", "own")
    monkeypatch.setattr(pm, "FIRST_S", 0.1)
    monkeypatch.setitem(pm._SLOW, "until", 0.0)
    fake.lines["brain"] = [text("done")]
    return fake


@pytest.mark.parametrize(
    "silent",
    [
        [0.15, KEEPALIVE, 0.05, KEEPALIVE],
        [httpx.ReadTimeout("nothing at all")],
    ],
)
def test_a_silent_model_is_left_and_not_asked_again(ai, silent):
    ai.lines["own"] = silent
    assert list(pm._stream([])) == ["done"]
    assert list(pm._stream([])) == ["done"]
    assert ai.asked == ["own", "brain", "brain"]


def test_a_model_that_has_begun_may_take_its_time(ai):
    ai.lines["own"] = [text("click "), 0.15, KEEPALIVE, text("#1")]
    assert "".join(pm._stream([])) == "click #1"
    assert ai.asked == ["own"]


def test_no_second_model_once_text_was_written(ai):
    ai.lines["own"] = [text("click "), httpx.ReadTimeout("cut off")]
    got = pm._stream([])
    assert next(got) == "click "
    with pytest.raises(httpx.ReadTimeout):
        next(got)
    assert ai.asked == ["own"]


def test_the_last_model_is_waited_for(ai):
    ai.lines["own"] = [httpx.ReadTimeout("x")]
    ai.lines["brain"] = [0.15, KEEPALIVE, text("done")]
    assert list(pm._stream([])) == ["done"]


def test_when_every_model_fails_the_reason_is_worded_for_the_user(ai, monkeypatch):
    monkeypatch.delenv("ULTRON_PROVIDER", raising=False)
    ai.lines["own"] = [httpx.ReadTimeout("x")]
    ai.lines["brain"] = [httpx.ConnectError("refused")]
    ai.lines[b.LOCAL_MODEL] = [httpx.ConnectError("no local")]
    with pytest.raises(b._NoBrain, match="OmniRoute.*running") as excinfo:
        list(pm._stream([]))
    # the raw failure stays out of what the user hears
    assert "no local" not in str(excinfo.value)
    assert "refused" not in str(excinfo.value)


def test_cloud_failure_falls_back_to_the_local_model(ai, monkeypatch):
    """Pilot answers with the local Ollama model when every cloud model fails."""
    monkeypatch.setattr(b, "LOCAL_MODEL", "qwen3:4b")
    ai.lines["own"] = [httpx.ReadTimeout("x")]
    ai.lines["brain"] = [httpx.ConnectError("refused")]
    ai.lines["qwen3:4b"] = [
        json.dumps({"message": {"content": 'done "ok"'}, "done": True})
    ]
    assert list(pm._stream([])) == ['done "ok"']
    assert ai.asked == ["own", "brain", "qwen3:4b"]
    assert "Using local qwen3:4b" in pm.STATE["status"]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (401, "didn't accept the key"),
        (429, "usage limit"),
    ],
)
def test_a_rejected_key_is_not_worded_as_a_missing_offline_model(
    ai, monkeypatch, code, expected
):
    """A 401/429 and no pulled local model: the cloud's reason is the one to fix.

    `_NoLocalModel` says "run: ollama pull" because that is normally what an
    unreachable brain means. With a key the provider refused, that sentence sends
    the user to the wrong fix, so OmniRoute's own wording wins here.
    """
    monkeypatch.delenv("ULTRON_PROVIDER", raising=False)
    ai.lines["own"] = [httpx.ReadTimeout("x")]
    ai.status["brain"] = code
    ai.status[b.LOCAL_MODEL] = 404  # Ollama's "model not found"
    with pytest.raises(b._NoBrain, match=expected) as excinfo:
        list(pm._stream([]))
    assert "ollama pull" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("code", "expected"),
    [(401, "didn't accept the key"), (429, "usage limit")],
)
def test_a_slow_offline_model_does_not_hide_the_providers_reason(
    ai, monkeypatch, code, expected
):
    monkeypatch.delenv("ULTRON_PROVIDER", raising=False)
    ai.lines["own"] = [httpx.ReadTimeout("x")]
    ai.status["brain"] = code
    ai.lines[b.LOCAL_MODEL] = [httpx.ReadTimeout("x")]
    with pytest.raises(b._NoBrain, match=expected):
        list(pm._stream([]))


def test_a_wrong_google_key_is_called_a_wrong_key(monkeypatch):
    """Google answers 400, not 401: only the text of its answer tells (#355)."""

    def answer(request):
        if request.url.host == "ai.test":
            return httpx.Response(400, text="Please pass a valid API key")
        return httpx.Response(404)  # no offline model

    def stream(method, url, timeout=None, **kw):
        client = httpx.Client(transport=httpx.MockTransport(answer))
        return client.stream(method, url, **kw)

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setenv("ULTRON_PROVIDER", "gemini")
    headers = {"Authorization": "Bearer k"}
    monkeypatch.setattr(b, "_endpoint", lambda m: ("https://ai.test/v1", headers, m))
    with pytest.raises(b._NoBrain, match="gemini didn't accept the key"):
        list(pm._stream([]))


def test_an_unreachable_cloud_keeps_the_missing_model_message(ai, monkeypatch):
    """An offline setup: nothing was ever reachable, so the un-pulled model is it."""
    monkeypatch.delenv("ULTRON_PROVIDER", raising=False)
    ai.lines["own"] = [httpx.ReadTimeout("x")]
    ai.lines["brain"] = [httpx.ConnectError("refused")]
    ai.status[b.LOCAL_MODEL] = 404
    with pytest.raises(b._NoBrain, match="offline model isn't installed"):
        list(pm._stream([]))


NVIDIA = "https://integrate.api.nvidia.com/v1/chat/completions"
GOOGLE = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


@pytest.mark.parametrize(
    ("url", "model", "accepts", "asked"),
    [
        # thinks past the time limit unless told not to
        (NVIDIA, "m", lambda q: q.get("reasoning_effort") == "none", ["m"]),
        ("https://api.openai.com/v1", "m", lambda q: "temperature" not in q, ["m"]),
        ("https://api.anthropic.com/v1", "m", lambda q: "temperature" not in q, ["m"]),
        ("https://api.groq.com/v1", "m", lambda q: q["temperature"] == 0.1, ["m"]),
        # a model that can't switch its thinking off: asked again without that
        (
            "https://openrouter.ai/api/v1",
            "m",
            lambda q: "reasoning_effort" not in q,
            ["m", "m"],
        ),
        # Google's main model is busy: its lighter one answers
        (
            GOOGLE,
            "gemini-3.8-flash",
            lambda q: q["model"] == "gemini-3.5-flash-lite",
            ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        ),
    ],
)
def test_a_working_provider_is_not_left_for_the_local_model(
    monkeypatch, url, model, accepts, asked
):
    """(#514)"""
    sent = []

    def answer(request):
        body = json.loads(request.content)
        sent.append(body["model"])
        if accepts(body):
            return httpx.Response(200, text=text("done") + "\n\n")
        return httpx.Response(503 if url == GOOGLE else 400, text="reasoning: no")

    def stream(method, url, timeout=None, **kw):
        client = httpx.Client(transport=httpx.MockTransport(answer))
        return client.stream(method, url, **kw)

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(b, "_REASONING_EFFORT_REFUSED_MODELS", set())
    headers = {"Authorization": "Bearer k"}
    monkeypatch.setattr(b, "_endpoint", lambda m: (url, headers, model))
    assert list(pm._stream([])) == ["done"]
    assert sent == asked
