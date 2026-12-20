"""Learning from the user's own prompts and Ultron's turn outcomes."""

from __future__ import annotations

import pytest

from ultron.server import assistant_tools, learning_memory, ultron_brain
from ultron.server.ultron_safety import db


@pytest.fixture(autouse=True)
def clean_learned():
    """Each test starts and ends with an empty learned table."""
    with db() as con:
        con.execute("DELETE FROM learned")
    yield
    with db() as con:
        con.execute("DELETE FROM learned")


def _texts() -> list[str]:
    return learning_memory.learned_texts(200)


# -- deterministic extraction -------------------------------------------------


def test_preference_and_fact_are_extracted():
    items = learning_memory.extract_deterministic(
        "From now on, answer in short sentences. My name is Nitish."
    )
    kinds = {kind: text for kind, text, _ in items}
    assert kinds["preference"] == "From now on, answer in short sentences."
    assert kinds["fact"] == "My name is Nitish."


def test_questions_are_not_learned():
    assert learning_memory.extract_deterministic("What do I like?") == []


def test_conversational_fragments_are_not_learned():
    for text in (
        "I want you to open my Outlook and tell me my next meeting.",
        "OK, Never.",
        "don't worry.",
        "I like that, I like that.",
        "OK, so if I ask you to open.",
        "Remember that.",
        "Never mind.",
        "You're good man, don't even worry about it.",
    ):
        assert learning_memory.extract_deterministic(text) == [], text


def test_durable_rules_are_learned():
    cases = {
        "Don't open Edge.": ("preference", "Don't open Edge."),
        "Never open Microsoft Edge on my PC.": (
            "preference",
            "Never open Microsoft Edge on my PC.",
        ),
        "From now on, answer in Hindi.": (
            "preference",
            "From now on, answer in Hindi.",
        ),
        "when I say banana protocol, answer plantain": (
            "preference",
            "when I say banana protocol, answer plantain",
        ),
        "I want you to be more responsive.": (
            "preference",
            "I want you to be more responsive.",
        ),
        "Call me Sir.": ("fact", "Call me Sir."),
    }
    for text, want in cases.items():
        items = learning_memory.extract_deterministic(text)
        assert items and (items[0][0], items[0][1]) == want, (text, items)


def test_correction_becomes_a_lesson():
    items = learning_memory.extract_deterministic("No, I meant the second window.")
    assert items == [
        ("lesson", "User corrected you: No, I meant the second window.", "correction")
    ]


def test_plain_statement_is_not_a_correction():
    items = learning_memory.extract_deterministic("Actually, I like tea.")
    assert all(not text.startswith("User corrected") for _, text, _ in items)


def test_turn_outcome_lessons():
    items = learning_memory.extract_deterministic(
        "open the calculator", meta={"nudged": True, "text_call": True}
    )
    texts = [text for _, text, _ in items]
    assert any("call the tool immediately" in t for t in texts)
    assert any("Never write tool names" in t for t in texts)


# -- storage ------------------------------------------------------------------


def test_secrets_are_never_saved():
    assert not learning_memory.save_learning("fact", "my password is hunter2")
    assert not learning_memory.save_learning("fact", "api key: sk-live-123456")
    assert _texts() == []


def test_saving_dedupes_and_skips_one_word_items():
    assert learning_memory.save_learning("preference", "Answer in Hindi")
    assert not learning_memory.save_learning("preference", "answer in hindi")
    assert not learning_memory.save_learning("preference", "Hindi")
    assert _texts() == ["Answer in Hindi"]


def test_saving_dedupes_against_explicit_memory():
    with db() as con:
        con.execute(
            "INSERT INTO memory (fact, ts) VALUES (?, 0)", ("Calls me sir",)
        )
    try:
        assert not learning_memory.save_learning("preference", "Calls me sir")
    finally:
        with db() as con:
            con.execute("DELETE FROM memory WHERE fact = ?", ("Calls me sir",))


def test_items_are_capped(monkeypatch):
    monkeypatch.setattr(learning_memory, "MAX_ITEMS", 3)
    for i in range(6):
        learning_memory.save_learning("fact", f"Fact number {i}")
    assert len(_texts()) == 3


def test_forget_by_id_and_query():
    learning_memory.save_learning("preference", "Answer in Hindi")
    learning_memory.save_learning("fact", "Lives in Pune")
    first = learning_memory.learned_items()[-1]
    assert learning_memory.forget_items(item_id=first["id"]) == 1
    assert learning_memory.forget_items(query="Pune") == 1
    assert _texts() == []


def test_context_groups_items_and_respects_budget():
    learning_memory.save_learning("preference", "Answer in Hindi")
    learning_memory.save_learning("fact", "Lives in Pune")
    learning_memory.save_learning("lesson", "Click by element id, not coordinates")
    block = learning_memory.context()
    assert "User preferences: Answer in Hindi" in block
    assert "Facts about the user: Lives in Pune" in block
    assert "Lessons from your own past turns: Click by element id" in block
    assert learning_memory.context(max_chars=10).count("Lives in Pune") == 0


# -- LLM extraction -----------------------------------------------------------


def test_llm_response_is_parsed_and_screened():
    raw = (
        "```json\n"
        '{"preferences": ["Use short answers"], "facts": ["Lives in Pune", '
        '"my password is hunter2"], "lessons": ["Use Edge for this site"]}'
        "\n```"
    )
    assert learning_memory._parse_llm_response(raw) == [
        ("preference", "Use short answers"),
        ("fact", "Lives in Pune"),
        ("lesson", "Use Edge for this site"),
    ]


def test_llm_response_rejects_junk():
    assert learning_memory._parse_llm_response("not json") == []
    assert learning_memory._parse_llm_response('["a list"]') == []


def test_llm_worker_saves_distilled_items(monkeypatch):
    monkeypatch.setattr(
        learning_memory,
        "_llm_distill",
        lambda *a, **k: [("preference", "Prefers metric units")],
    )
    learning_memory._llm_worker("prompt", "reply", {})
    assert _texts() == ["Prefers metric units"]


# -- observe ------------------------------------------------------------------


def test_observe_skips_instant_replies():
    learning_memory.observe(
        "From now on answer in Hindi", "Okay.", {"instant": True}
    )
    assert _texts() == []


def test_observe_saves_deterministic_items(monkeypatch):
    monkeypatch.setenv("ULTRON_DISABLE_AUTO_LEARN", "1")
    learning_memory.observe("From now on, answer in Hindi.", "Theek hai.")
    assert _texts() == ["From now on, answer in Hindi."]


def test_observe_asks_the_llm_after_a_correction(monkeypatch):
    monkeypatch.delenv("ULTRON_DISABLE_AUTO_LEARN", raising=False)
    calls: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(
        learning_memory,
        "_spawn_llm",
        lambda user, reply, meta: calls.append((user, reply, meta)),
    )
    learning_memory.observe("No, I meant the other file.", "Sorry about that.")
    assert calls and calls[0][0].startswith("No, I meant")
    assert calls[0][2] == {}


def test_observe_does_not_learn_from_ordinary_chat(monkeypatch):
    monkeypatch.delenv("ULTRON_DISABLE_AUTO_LEARN", raising=False)
    calls: list[object] = []
    monkeypatch.setattr(
        learning_memory, "_spawn_llm", lambda *args: calls.append(args)
    )
    learning_memory.observe("What is the weather?", "It is sunny.")
    assert calls == []
    assert _texts() == []


# -- brain integration --------------------------------------------------------


def _script(rounds: int, answer: str = "Here you go, sir."):
    state = {"n": 0}

    def chat_stream(_convo, *_a, **_k):
        state["n"] += 1
        if state["n"] <= rounds:
            call = {
                "id": f"c{state['n']}",
                "function": {"name": "desktop_click", "arguments": '{"id": 4}'},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover - makes this a generator
        yield answer
        return {"content": answer}

    return chat_stream


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setattr(ultron_brain, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    ultron_brain._DRAFTS.clear()
    ultron_brain._FINAL.clear()
    return ultron_brain


def test_finished_exchange_is_handed_to_learning(brain, monkeypatch):
    seen: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(
        learning_memory,
        "observe",
        lambda user, reply, meta=None: seen.append((user, reply, dict(meta or {}))),
    )
    monkeypatch.setattr(brain, "_chat_stream", _script(0, "Understood."))
    out = "".join(
        i
        for i in brain.reply_events(
            "t", [{"role": "user", "content": "From now on answer in Hindi."}]
        )
        if isinstance(i, str)
    )
    assert out.strip() == "Understood."
    assert seen == [
        ("From now on answer in Hindi.", "Understood.", {})
    ]


def test_failed_tool_round_is_noted_for_learning(brain, monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(
        learning_memory,
        "observe",
        lambda user, reply, meta=None: seen.append(dict(meta or {})),
    )
    monkeypatch.setattr(
        brain, "_run_tool", lambda *a, **k: "nothing on the page changed"
    )
    monkeypatch.setattr(brain, "_chat_stream", _script(1))
    list(brain.reply_events("t", [{"role": "user", "content": "click the button"}]))
    assert seen and seen[0].get("no_change") is True


def test_partial_stream_learns_nothing(brain, monkeypatch):
    seen: list[object] = []
    monkeypatch.setattr(learning_memory, "observe", lambda *a, **k: seen.append(a))
    monkeypatch.setattr(brain, "_chat_stream", _script(0, "A longer answer."))
    gen = brain.reply_events("t", [{"role": "user", "content": "hello"}])
    next(gen)  # the caller disconnects after the first chunk
    gen.close()
    assert seen == []


# -- HTTP review endpoints ----------------------------------------------------


def test_learned_endpoints_list_and_forget():
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    client = TestClient(app, base_url="http://127.0.0.1")
    learning_memory.save_learning("fact", "Lives in Pune")

    listed = client.get("/v1/ultron/learned")
    assert listed.status_code == 200
    item = listed.json()["items"][0]
    assert item["text"] == "Lives in Pune"

    gone = client.post("/v1/ultron/learned/forget", json={"id": item["id"]})
    assert gone.status_code == 200
    assert gone.json() == {"forgotten": 1}
    assert _texts() == []
