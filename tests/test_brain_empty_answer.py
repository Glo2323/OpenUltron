"""A model that ends with no text and no tool call (it spent every token "thinking")
is a failure the local model takes over, and NVIDIA/OpenRouter get
reasoning_effort "none" so that is rare. An OpenRouter model that refuses it is
asked again without it, once."""

import json

import httpx
import pytest

from ultron.server import ultron_brain as b

NVIDIA = "https://integrate.api.nvidia.com/v1/chat/completions"
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
AUTH_HEADERS = {"Authorization": "Bearer test-key"}


@pytest.mark.parametrize("url", [NVIDIA, OPENROUTER])
def test_nvidia_and_openrouter_take_reasoning_effort(url):
    assert b._accepts_reasoning_effort(url, AUTH_HEADERS)


@pytest.mark.parametrize("url", [GEMINI, "https://api.openai.com/v1/chat/completions"])
def test_other_direct_providers_dont(url):
    assert not b._accepts_reasoning_effort(url, AUTH_HEADERS)


@pytest.fixture
def direct_nvidia(monkeypatch):
    """The brain talks to NVIDIA directly; the local model answers "local"."""
    monkeypatch.setattr(b, "_endpoint", lambda model: (NVIDIA, AUTH_HEADERS, model))
    monkeypatch.setattr(b, "_tools", lambda own_browser=True: [])
    monkeypatch.setattr(
        b, "_local", lambda messages: {"role": "assistant", "content": "local"}
    )

    def fake_local_stream(messages):
        yield "local"
        return {"role": "assistant", "content": "local"}

    monkeypatch.setattr(b, "_local_stream", fake_local_stream)


class _ChatResponse:
    status_code = 200
    text = ""

    def __init__(self, message):
        self._message = message

    def raise_for_status(self):
        pass

    def json(self):
        return {"model": "nemo", "choices": [{"message": self._message}]}


def _answer_with(monkeypatch, message):
    monkeypatch.setattr(b.httpx, "post", lambda url, **kwargs: _ChatResponse(message))


def test_chat_hands_an_empty_answer_to_the_local_model(direct_nvidia, monkeypatch):
    _answer_with(monkeypatch, {"content": None})
    reply = b._chat([{"role": "user", "content": "x"}], tools=False)
    assert reply["content"] == "local"


def test_chat_keeps_a_tool_call_without_text(direct_nvidia, monkeypatch):
    tool_calls = [{"id": "1", "function": {"name": "f", "arguments": "{}"}}]
    _answer_with(monkeypatch, {"content": "", "tool_calls": tool_calls})
    reply = b._chat([{"role": "user", "content": "x"}], tools=True)
    assert reply["tool_calls"] == tool_calls


class _StreamResponse:
    def __init__(self, chunks):
        self._lines = [f"data: {json.dumps(chunk)}" for chunk in chunks]
        self._lines.append("data: [DONE]")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self):
        yield from self._lines


def test_stream_hands_an_empty_answer_to_the_local_model(direct_nvidia, monkeypatch):
    empty_chunks = [{"model": "nemo", "choices": [{"delta": {}}]}]
    monkeypatch.setattr(
        b.httpx, "stream", lambda method, url, **kwargs: _StreamResponse(empty_chunks)
    )
    chunks = list(
        b._chat_stream([{"role": "user", "content": "x"}], model=b.CLOUD_MODEL)
    )
    assert chunks == ["local"]


def test_stream_with_text_is_kept(direct_nvidia, monkeypatch):
    text_chunks = [{"model": "nemo", "choices": [{"delta": {"content": "hi"}}]}]
    monkeypatch.setattr(
        b.httpx, "stream", lambda method, url, **kwargs: _StreamResponse(text_chunks)
    )
    chunks = list(
        b._chat_stream([{"role": "user", "content": "x"}], model=b.CLOUD_MODEL)
    )
    assert chunks == ["hi"]


def test_an_empty_answer_with_no_local_model_says_so(direct_nvidia, monkeypatch):
    empty_chunks = [{"model": "nemo", "choices": [{"delta": {}}]}]
    monkeypatch.setattr(
        b.httpx, "stream", lambda method, url, **kwargs: _StreamResponse(empty_chunks)
    )

    def local_down(messages):
        raise b._local_off()  # what the real one raises when Ollama is off
        yield  # a generator, like the real one

    monkeypatch.setattr(b, "_local_stream", local_down)
    with pytest.raises(b._NoBrain, match="empty answer"):
        list(b._chat_stream([{"role": "user", "content": "x"}], model=b.CLOUD_MODEL))


REASONING_REFUSED_ERROR = {
    "error": {"code": 400, "message": "Reasoning is not supported for this model"}
}


def _error_response(status_code, payload):
    return httpx.Response(
        status_code, json=payload, request=httpx.Request("POST", OPENROUTER)
    )


@pytest.fixture
def direct_openrouter(direct_nvidia, monkeypatch):
    """The brain talks to OpenRouter directly; no model has refused anything yet."""
    monkeypatch.setattr(
        b, "_endpoint", lambda model: (OPENROUTER, AUTH_HEADERS, "vendor/model")
    )
    monkeypatch.setattr(b, "_REASONING_EFFORT_REFUSED_MODELS", set())


def test_chat_asks_again_without_reasoning_effort_and_remembers(
    direct_openrouter, monkeypatch
):
    request_bodies = []

    def post(url, json, **kwargs):
        request_bodies.append(dict(json))
        if "reasoning_effort" in json:
            return _error_response(400, REASONING_REFUSED_ERROR)
        return _ChatResponse({"content": "hello"})

    monkeypatch.setattr(b.httpx, "post", post)
    messages = [{"role": "user", "content": "x"}]
    assert b._chat(messages, tools=False)["content"] == "hello"
    assert ["reasoning_effort" in body for body in request_bodies] == [True, False]
    request_bodies.clear()
    assert b._chat(messages, tools=False)["content"] == "hello"
    assert len(request_bodies) == 1  # remembered: no second request any more


def test_chat_does_not_retry_another_400(direct_openrouter, monkeypatch):
    request_bodies = []

    def post(url, json, **kwargs):
        request_bodies.append(dict(json))
        return _error_response(400, {"error": {"message": "bad tool schema"}})

    monkeypatch.setattr(b.httpx, "post", post)
    reply = b._chat([{"role": "user", "content": "x"}], tools=False)
    assert reply["content"] == "local"
    assert len(request_bodies) == 1
    assert not b._REASONING_EFFORT_REFUSED_MODELS


class _StreamErrorResponse:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self._response

    def __exit__(self, *exc):
        return False


def test_stream_asks_again_without_reasoning_effort_and_remembers(
    direct_openrouter, monkeypatch
):
    request_bodies = []
    text_chunks = [{"model": "vendor/model", "choices": [{"delta": {"content": "hi"}}]}]

    def stream(method, url, json, **kwargs):
        request_bodies.append(dict(json))
        if "reasoning_effort" in json:
            return _StreamErrorResponse(_error_response(400, REASONING_REFUSED_ERROR))
        return _StreamResponse(text_chunks)

    monkeypatch.setattr(b.httpx, "stream", stream)
    messages = [{"role": "user", "content": "x"}]
    assert list(b._chat_stream(messages, model=b.CLOUD_MODEL)) == ["hi"]
    assert ["reasoning_effort" in body for body in request_bodies] == [True, False]
    request_bodies.clear()
    assert list(b._chat_stream(messages, model=b.CLOUD_MODEL)) == ["hi"]
    assert len(request_bodies) == 1  # remembered: no second request any more
