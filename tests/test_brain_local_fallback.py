"""The local fallback disables thinking and streams so replies start fast."""

import json

import httpx

from ultron.server import ultron_brain as b


class _FakeStream:
    def __init__(self, lines: list[str]):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        return None

    def iter_lines(self):
        yield from self._lines


def _sse(*deltas: dict) -> list[str]:
    chunks = [
        "data: "
        + json.dumps(
            {"model": "qwen3.5:2b", "choices": [{"delta": delta}]}
        )
        for delta in deltas
    ]
    return [*chunks, "data: [DONE]"]


def _drain(gen):
    out = []
    while True:
        try:
            out.append(next(gen))
        except StopIteration as stop:
            return out, stop.value


def test_local_stream_skips_reasoning_and_streams_content(monkeypatch):
    seen = {}

    def fake_stream(method, url, **kwargs):
        seen["url"] = url
        seen["json"] = kwargs["json"]
        return _FakeStream(
            _sse({"reasoning": "hmm"}, {"content": "Hello"}, {"content": "!"})
        )

    monkeypatch.setattr(b.httpx, "stream", fake_stream)
    chunks, msg = _drain(b._local_stream([{"role": "user", "content": "hi"}]))

    assert chunks == ["Hello", "!"]
    assert msg["content"] == "Hello!"
    assert seen["json"]["reasoning_effort"] == "none"
    assert seen["json"]["stream"] is True
    assert seen["url"].endswith("/v1/chat/completions")


def test_local_non_streamed_disables_thinking(monkeypatch):
    seen = {}

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    def fake_post(url, **kwargs):
        seen["json"] = kwargs["json"]
        return _Resp()

    monkeypatch.setattr(b.httpx, "post", fake_post)
    msg = b._local([{"role": "user", "content": "hi"}])

    assert msg["content"] == "ok"
    assert seen["json"]["reasoning_effort"] == "none"


def test_cloud_failure_uses_streaming_local_fallback(monkeypatch):
    def fail_stream(*args, **kwargs):
        raise httpx.ConnectError("OmniRoute down")

    def fake_local(messages):
        yield "Fast "
        yield "answer"
        return {"role": "assistant", "content": "Fast answer", "tool_calls": None}

    monkeypatch.setattr(b.httpx, "stream", fail_stream)
    monkeypatch.setattr(b, "_local_stream", fake_local)
    monkeypatch.setattr(b, "_tools", lambda own_browser=True: [])

    chunks, msg = _drain(
        b._chat_stream([{"role": "user", "content": "hi"}], model=b.CLOUD_MODEL)
    )

    assert chunks == ["Fast ", "answer"]
    assert msg["content"] == "Fast answer"


def test_missing_cloud_model_is_not_retried_every_turn(monkeypatch):
    monkeypatch.setattr(b, "_CLOUD_RETRY", {})
    monkeypatch.setattr(b, "_tools", lambda own_browser=True: [])
    calls = {"cloud": 0}

    def not_found(*args, **kwargs):
        calls["cloud"] += 1
        req = httpx.Request("POST", "http://127.0.0.1:20128/v1/chat/completions")
        resp = httpx.Response(404, request=req)
        raise httpx.HTTPStatusError("404", request=req, response=resp)

    def fake_local(messages):
        yield "ok"
        return {"role": "assistant", "content": "ok", "tool_calls": None}

    monkeypatch.setattr(b.httpx, "stream", not_found)
    monkeypatch.setattr(b, "_local_stream", fake_local)

    for _ in range(2):
        chunks, msg = _drain(
            b._chat_stream(
                [{"role": "user", "content": "hi"}], model=b.CLOUD_MODEL
            )
        )
        assert chunks == ["ok"]
        assert msg["content"] == "ok"
    assert calls["cloud"] == 1


def test_local_stream_falls_back_to_non_streamed_on_immediate_failure(monkeypatch):
    def fail_stream(*args, **kwargs):
        raise httpx.ConnectError("cannot stream")

    monkeypatch.setattr(b.httpx, "stream", fail_stream)
    monkeypatch.setattr(
        b,
        "_local",
        lambda messages: {"role": "assistant", "content": "fallback"},
    )

    chunks, msg = _drain(b._local_stream([{"role": "user", "content": "hi"}]))

    assert chunks == ["fallback"]
    assert msg["content"] == "fallback"
