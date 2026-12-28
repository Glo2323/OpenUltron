"""A phone prompt survives a broken stream and says honestly how it ended."""

from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron import phone_link  # noqa: E402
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


def _run(chunks, ends, failed=lambda: False):
    return phone_turns.run(
        TURN,
        chunks,
        is_text=lambda c: not c.startswith("\x1e"),
        failed=failed,
        on_end=lambda state, text: ends.append((state, text)),
    )


def test_finishes_after_the_stream_breaks():
    go, ends, ran = threading.Event(), [], []

    def work():
        yield "One. "
        go.wait(5)
        ran.append("second step")
        yield "\x1e{}\n"
        yield "Two."

    stream = _run(work(), ends)
    assert next(stream) == "One. "
    stream.close()  # the iPhone was locked
    assert phone_turns.status(TURN) == {"state": "running", "text": "One. "}
    go.set()
    _until(lambda: ends)
    assert ran == ["second step"]
    assert ends == [("done", "One. Two.")]
    assert phone_turns.status(TURN) == {"state": "done", "text": "One. Two."}


def test_trouble_afterwards_still_closes_the_stream():
    def trouble(*_a):
        raise OSError("disk full")

    stream = phone_turns.run(
        TURN,
        iter_gen("a", "b"),
        is_text=lambda c: True,
        failed=lambda: False,
        on_end=trouble,
    )
    assert list(stream) == ["a", "b"]
    assert phone_turns.status(TURN)["state"] == "done"


def test_cancel_stops_before_the_next_step():
    go, ends, ran = threading.Event(), [], []

    def work():
        yield "One. "
        go.wait(5)
        yield "Two. "
        ran.append("third step")
        yield "Three."

    stream = _run(work(), ends)
    next(stream)
    assert phone_turns.cancel(TURN) is True
    go.set()
    list(stream)
    assert phone_turns.status(TURN)["state"] == "stopped"
    assert ran == [] and ends[0][0] == "stopped"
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
                on_end=lambda *_a: None,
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
    monkeypatch.setattr(phone_link, "KEY", tmp_path / "phone.key")
    ended: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        push_notify,
        "turn_ended",
        lambda state, text, approval: ended.append((state, text, approval)),
    )
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://localhost")
    client.headers["x-ultron-phone"] = phone_link.pair()
    client.ended = ended
    return client


def _ask(client, **more):
    return client.post(
        "/v1/ultron/reply/stream",
        json={"messages": [{"role": "user", "content": "hi"}], **more},
    )


def _state(client):
    return client.get("/v1/ultron/reply/status", params={"turn_id": TURN}).json()


def test_the_phone_is_told_how_its_prompt_ended(api, monkeypatch):
    monkeypatch.setattr(
        ultron_brain, "reply_events", lambda *_a: iter_gen("Hello, ", "sir.")
    )
    assert _ask(api, turn_id=TURN).text == "Hello, sir."
    assert _state(api) == {"state": "done", "text": "Hello, sir."}
    _until(lambda: api.ended)
    assert api.ended == [("done", "Hello, sir.", False)]


def test_a_failed_reply_is_not_told_as_finished(api, monkeypatch):
    def broken(*_a):
        yield "Let me see. "
        raise RuntimeError("no model")

    monkeypatch.setattr(ultron_brain, "reply_events", broken)
    _ask(api, turn_id=TURN)
    _until(lambda: api.ended)
    assert _state(api)["state"] == api.ended[0][0] == "failed"


def test_only_a_paired_phones_named_prompt_is_a_turn(api, monkeypatch):
    monkeypatch.setattr(ultron_brain, "reply_events", lambda *_a: iter_gen("Hi."))
    assert _ask(api).text == "Hi."  # the Android app: no turn_id
    assert _ask(api, turn_id="../../etc").status_code == 422
    del api.headers["x-ultron-phone"]
    assert _ask(api, turn_id=TURN).text == "Hi."  # the PC itself
    assert _state(api)["state"] == "unknown"
    assert api.ended == []


def test_the_exchange_is_in_the_history_once(api, monkeypatch):
    monkeypatch.setattr(ultron_brain, "reply_events", lambda *_a: iter_gen("Done."))
    _ask(api, turn_id=TURN)
    # The phone uploads what it showed.
    mine = {"id": f"phone-{TURN}-r", "role": "ultron", "text": "Done."}
    added = api.post("/v1/ultron/history", json={"entries": [mine]}).json()
    assert added == {"added": 0}
    entries = api.get("/v1/ultron/history").json()["entries"]
    assert [(e["role"], e["text"], e["from"]) for e in entries] == [
        ("user", "hi", "phone"),
        ("ultron", "Done.", "phone"),
    ]


def test_a_chat_kept_on_the_phone_stays_out_of_the_shared_history(api, monkeypatch):
    monkeypatch.setattr(ultron_brain, "reply_events", lambda *_a: iter_gen("Done."))
    _ask(api, turn_id=TURN, conversation_id="voice-5f0c")
    _until(lambda: api.ended)
    assert _state(api) == {"state": "done", "text": "Done."}
    assert api.get("/v1/ultron/history").json()["entries"] == []
