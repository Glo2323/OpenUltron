"""Status frames for the HUD orb: thinking effort and tool use in the reply stream."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.server import assistant_tools, push_notify, ultron_brain  # noqa: E402


def _script(rounds: int):
    """A fake model that calls one tool for `rounds` rounds, then answers."""
    state = {"n": 0}

    def chat_stream(_convo, *_a, **_k):
        state["n"] += 1
        if state["n"] <= rounds:
            call = {
                "id": f"c{state['n']}",
                "function": {"name": "open_app", "arguments": '{"name": "calc"}'},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover - makes this a generator
        yield "Here you go, "
        yield "sir."
        return {"content": "Here you go, sir."}

    return chat_stream


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setattr(ultron_brain, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(
        ultron_brain, "_run_tool", lambda conv, name, args, said="": "ok"
    )
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    ultron_brain._DRAFTS.clear()
    ultron_brain._FINAL.clear()
    return ultron_brain


MSGS = [{"role": "user", "content": "open the calculator"}]


@pytest.mark.parametrize(
    ("rounds", "levels"),
    [(0, ["easy"]), (1, ["easy", "normal"]), (3, ["easy", "normal", "normal", "hard"])],
)
def test_effort_grows_with_tool_rounds(brain, monkeypatch, rounds, levels):
    monkeypatch.setattr(brain, "_chat_stream", _script(rounds))
    items = list(brain.reply_events("t", MSGS))
    efforts = [
        i["level"] for i in items if isinstance(i, dict) and i["type"] == "effort"
    ]
    assert efforts == levels
    tools = [
        (i["name"], i["phase"])
        for i in items
        if isinstance(i, dict) and i["type"] == "tool"
    ]
    assert tools == [("open_app", "start"), ("open_app", "end")] * rounds
    assert (
        "".join(i for i in items if isinstance(i, str)).strip() == "Here you go, sir."
    )


def test_reply_stream_is_text_only(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(2))
    parts = list(brain.reply_stream("t", MSGS))
    assert all(isinstance(p, str) for p in parts)
    assert "".join(parts).strip() == "Here you go, sir."


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_route_sends_frames_only_when_asked(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(1))
    client = _client()
    plain = client.post("/v1/ultron/reply/stream", json={"messages": MSGS})
    assert plain.status_code == 200
    assert brain.EVENT_MARK not in plain.text
    assert plain.text.strip() == "Here you go, sir."

    monkeypatch.setattr(brain, "_chat_stream", _script(1))
    rich = client.post(
        "/v1/ultron/reply/stream", json={"messages": MSGS, "events": True}
    )
    text, frames = _split(rich.text, brain.EVENT_MARK)
    assert {"type": "tool", "name": "open_app", "phase": "start"} in frames
    assert {"type": "effort", "level": "normal", "round": 1} in frames
    assert text.strip() == "Here you go, sir."


def test_phone_reply_notifies_when_done(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(0))
    calls = []
    monkeypatch.setattr(push_notify, "is_phone_request", lambda _req: True)
    monkeypatch.setattr(
        push_notify,
        "notify_phone_done",
        lambda reply, **kw: calls.append((reply, kw)),
    )
    client = _client()
    r = client.post(
        "/v1/ultron/reply/stream",
        json={"messages": MSGS, "conversation_id": "phone-1"},
    )
    assert r.status_code == 200
    assert len(calls) == 1
    assert "Here you go, sir." in calls[0][0]
    assert calls[0][1]["needs_attention"] is False


def test_pc_reply_does_not_notify(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(0))
    calls = []
    monkeypatch.setattr(push_notify, "is_phone_request", lambda _req: False)
    monkeypatch.setattr(
        push_notify,
        "notify_phone_done",
        lambda reply, **kw: calls.append(reply),
    )
    client = _client()
    r = client.post("/v1/ultron/reply/stream", json={"messages": MSGS})
    assert r.status_code == 200
    assert calls == []


def test_phone_reply_endpoint_notifies_too(brain, monkeypatch):
    monkeypatch.setattr(brain, "_chat_stream", _script(0))
    calls = []
    monkeypatch.setattr(push_notify, "is_phone_request", lambda _req: True)
    monkeypatch.setattr(
        push_notify,
        "notify_phone_done",
        lambda reply, **kw: calls.append((reply, kw)),
    )
    r = _client().post("/v1/ultron/reply", json={"messages": MSGS})
    assert r.status_code == 200
    assert r.json()["text"].strip() == "Here you go, sir."
    assert calls and "Here you go, sir." in calls[0][0]


def test_events_report_phone_visibility(brain, monkeypatch):
    seen = []
    monkeypatch.setattr(push_notify, "is_phone_request", lambda _req: True)
    monkeypatch.setattr(
        push_notify, "note_phone_poll", lambda visible: seen.append(visible)
    )
    client = _client()
    assert client.get("/v1/ultron/events?visible=0").status_code == 200
    assert client.get("/v1/ultron/events?visible=1").status_code == 200
    assert seen == [False, True]


def _ask_script(steps):
    """A fake model that plays scripted rounds; each step is a tool call or text."""
    seen: list[list[dict]] = []
    state = {"n": 0}

    def chat_stream(convo, *_a, **_k):
        seen.append([dict(m) for m in convo])
        step = steps[state["n"]]
        state["n"] += 1
        yield ""
        if "tool" in step:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{state['n']}",
                        "function": {
                            "name": "ask_opencode",
                            "arguments": json.dumps(step["tool"]),
                        },
                    }
                ],
            }
        return {"content": step["text"]}

    return chat_stream, seen


def _opencode_brain(brain, monkeypatch, replies):
    pending = iter(replies)
    calls: list[tuple[str, dict]] = []

    def run_tool(conv, name, args, said=""):
        calls.append((name, args))
        return next(pending)

    monkeypatch.setattr(brain, "_run_tool", run_tool)
    return calls


def test_ask_opencode_question_nudges_ultron_to_answer_or_ask(brain, monkeypatch):
    script, seen = _ask_script(
        [
            {"tool": {"prompt": "start fixing the parser", "mode": "build"}},
            {"text": "I'll handle that shortly."},
            {"tool": {"prompt": "use branch A"}},
            {"text": "Finished on branch A."},
        ]
    )
    calls = _opencode_brain(
        brain, monkeypatch, ["Should I use branch A or B?", "Done on branch A."]
    )
    monkeypatch.setattr(brain, "_chat_stream", script)

    items = list(
        brain.reply_events(
            "oc1", [{"role": "user", "content": "fix the parser with OpenCode"}]
        )
    )
    assert [c[1]["prompt"] for c in calls] == [
        "start fixing the parser",
        "use branch A",
    ]
    assert "OpenCode is waiting for your reply" in seen[1][-1]["content"]
    nudges = [m["content"] for m in seen[2] if m.get("role") == "user"]
    assert any("OpenCode replied and is waiting" in m for m in nudges)
    text = "".join(i for i in items if isinstance(i, str)).strip()
    assert text == "Finished on branch A."
    assert "handle that shortly" not in text


def test_ask_opencode_question_can_be_asked_to_the_user(brain, monkeypatch):
    script, seen = _ask_script(
        [
            {"tool": {"prompt": "start fixing the parser", "mode": "build"}},
            {"text": "OpenCode wants to know which branch to use?"},
        ]
    )
    calls = _opencode_brain(brain, monkeypatch, ["Should I use branch A or B?"])
    monkeypatch.setattr(brain, "_chat_stream", script)

    items = list(
        brain.reply_events(
            "oc2", [{"role": "user", "content": "fix the parser with OpenCode"}]
        )
    )
    assert len(calls) == 1
    assert len(seen) == 2  # no extra nudge: Ultron asked the user
    text = "".join(i for i in items if isinstance(i, str)).strip()
    assert "which branch to use?" in text


def test_ask_opencode_pending_question_is_surfaced_if_model_stalls(brain, monkeypatch):
    script, _ = _ask_script(
        [
            {"tool": {"prompt": "start fixing the parser", "mode": "build"}},
            {"text": "I'll handle that shortly."},
            {"text": "Okay."},
        ]
    )
    calls = _opencode_brain(brain, monkeypatch, ["Should I use branch A or B?"])
    monkeypatch.setattr(brain, "_chat_stream", script)

    items = list(
        brain.reply_events(
            "oc3", [{"role": "user", "content": "fix the parser with OpenCode"}]
        )
    )
    assert len(calls) == 1
    text = "".join(i for i in items if isinstance(i, str))
    assert "Should I use branch A or B?" in text
    assert "What should I tell it?" in text


def test_failed_followup_keeps_pending_question_and_surfaces_it(brain, monkeypatch):
    script, seen = _ask_script(
        [
            {"tool": {"prompt": "start in plan mode", "mode": "plan"}},
            {"tool": {"prompt": "go fix it", "mode": "build"}},
            {"text": "I couldn't do that."},
            {"text": "Sorry."},
        ]
    )
    calls = _opencode_brain(
        brain,
        monkeypatch,
        [
            "Should I edit app.js?",
            "I only let OpenCode edit or run things when the user explicitly "
            "asks for edits or approves proceeding. Use mode 'plan' for "
            "read-only advice.",
        ],
    )
    monkeypatch.setattr(brain, "_chat_stream", script)

    items = list(
        brain.reply_events(
            "oc4",
            [
                {
                    "role": "user",
                    "content": "Ask OpenCode in plan mode to review the code",
                }
            ],
        )
    )
    assert len(calls) == 2
    assert len(seen) == 4
    text = "".join(i for i in items if isinstance(i, str))
    assert "Should I edit app.js?" in text
    assert "What should I tell it?" in text


def _split(body: str, mark: str) -> tuple[str, list[dict]]:
    """Separate answer text from status frames (mark + one JSON line)."""
    head, *rest = body.split(mark)
    text, frames = [head], []
    for chunk in rest:
        line, _, tail = chunk.partition("\n")
        frames.append(json.loads(line))
        text.append(tail)
    return "".join(text), frames
