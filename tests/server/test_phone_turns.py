"""A phone prompt survives a broken stream and says honestly how it ended."""

from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.server import phone_turns, push_notify, ultron_brain  # noqa: E402

TURN = "0123abcd-turn"


@pytest.fixture(autouse=True)
def clean():
    phone_turns._TURNS.clear()


def _until(check, seconds: float = 5.0) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("did not happen in time")


def _run(chunks, left, failed=lambda: False):
    return phone_turns.run(
        TURN,
        chunks,
        is_text=lambda c: not c.startswith("\x1e"),
        failed=failed,
        on_left=left.append,
    )


def test_finishes_after_the_stream_breaks():
    go, left, ran = threading.Event(), [], []

    def work():
        yield "One. "
        go.wait(5)
        ran.append("second step")
        yield "\x1e{}\n"
        yield "Two."

    stream = _run(work(), left)
    assert next(stream) == "One. "
    stream.close()  # the iPhone was locked
    assert phone_turns.status(TURN) == {"state": "running", "text": "One. "}
    go.set()
    _until(lambda: left)
    assert ran == ["second step"]
    assert left == ["One. Two."]
    assert phone_turns.status(TURN) == {"state": "done", "text": "One. Two."}


def test_a_stream_read_to_its_end_is_not_kept_twice():
    left = []
    assert list(_run(iter_gen("a", "b"), left)) == ["a", "b"]
    assert phone_turns.status(TURN)["state"] == "done"
    assert left == []


def test_cancel_stops_before_the_next_step():
    go, left, ran = threading.Event(), [], []

    def work():
        yield "One. "
        go.wait(5)
        yield "Two. "
        ran.append("third step")
        yield "Three."

    stream = _run(work(), left)
    next(stream)
    assert phone_turns.cancel(TURN) is True
    go.set()
    list(stream)
    assert phone_turns.status(TURN)["state"] == "stopped"
    assert ran == [] and left == []
    assert phone_turns.cancel(TURN) is False


def test_an_error_is_never_reported_as_done():
    assert list(_run(iter_gen("Sorry."), [], failed=lambda: True)) == ["Sorry."]
    assert phone_turns.status(TURN)["state"] == "failed"


def test_the_same_prompt_runs_once():
    list(_run(iter_gen("a"), []))
    assert list(_run(iter_gen("again"), [])) == []
    assert phone_turns.status(TURN)["text"] == "a"


def test_unknown_and_malformed_ids():
    assert phone_turns.status("nothing-like-it") == {"state": "unknown", "text": ""}
    assert not phone_turns.valid_id("../../etc")
    assert not phone_turns.valid_id(None)


def test_old_turns_are_dropped():
    for i in range(phone_turns._KEEP + 5):
        list(
            phone_turns.run(
                f"turn-number-{i}",
                iter_gen("x"),
                is_text=lambda c: True,
                failed=lambda: False,
                on_left=lambda t: None,
            )
        )
        _until(lambda i=i: phone_turns.status(f"turn-number-{i}")["state"] == "done")
    assert len(phone_turns._TURNS) <= phone_turns._KEEP
    assert phone_turns.status("turn-number-0")["state"] == "unknown"


def iter_gen(*items):
    yield from items


# -- the routes ---------------------------------------------------------------


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ultron_brain, "_history_file", lambda: tmp_path / "history.jsonl"
    )
    monkeypatch.setattr(push_notify, "is_phone_request", lambda _req: True)
    pushed: list[str] = []
    monkeypatch.setattr(
        push_notify, "notify_phone_done", lambda text, **_k: pushed.append(text)
    )
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://localhost")
    client.pushed = pushed
    return client


def _ask(client, **more):
    return client.post(
        "/v1/ultron/reply/stream",
        json={"messages": [{"role": "user", "content": "hi"}], **more},
    )


def test_route_reports_the_turn(api, monkeypatch):
    monkeypatch.setattr(
        ultron_brain, "reply_events", lambda *_a: iter_gen("Hello, ", "sir.")
    )
    assert _ask(api, turn_id=TURN).text == "Hello, sir."
    got = api.get("/v1/ultron/reply/status", params={"turn_id": TURN}).json()
    assert got == {"state": "done", "text": "Hello, sir."}
    assert api.pushed == ["Hello, sir."]


def test_a_failed_reply_is_not_pushed_as_finished(api, monkeypatch):
    def broken(*_a):
        yield "Let me see. "
        raise RuntimeError("no model")

    monkeypatch.setattr(ultron_brain, "reply_events", broken)
    assert "went wrong" in _ask(api, turn_id=TURN).text
    got = api.get("/v1/ultron/reply/status", params={"turn_id": TURN}).json()
    assert got["state"] == "failed"
    assert api.pushed == []


def test_a_reply_that_outlived_the_stream_is_in_the_history_once(api, monkeypatch):
    monkeypatch.setattr(ultron_brain, "reply_events", lambda *_a: iter_gen("Done."))
    kept = {}
    real = phone_turns.run

    def spy(*a, on_left, **k):
        kept["keep"] = on_left
        return real(*a, on_left=on_left, **k)

    monkeypatch.setattr(phone_turns, "run", spy)
    _ask(api, turn_id=TURN)
    kept["keep"]("Done.")
    # The phone comes back and uploads the same exchange.
    mine = {"id": f"phone-{TURN}-r", "role": "ultron", "text": "Done."}
    added = api.post("/v1/ultron/history", json={"entries": [mine]}).json()
    assert added == {"added": 0}
    entries = api.get("/v1/ultron/history").json()["entries"]
    assert [(e["role"], e["text"], e["from"]) for e in entries] == [
        ("user", "hi", "phone"),
        ("ultron", "Done.", "phone"),
    ]
