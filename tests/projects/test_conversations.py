"""The user's conversations with Claude Code: shown to them, and to no model."""

import json

import pytest

from tests.projects.test_monitor import project  # noqa: F401
from ultron.projects import conversations, policy
from ultron.server import ultron_brain


@pytest.fixture
def talk(project, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(conversations.Path, "home", lambda: tmp_path / "me")
    folder = conversations.folder_of(conversations.Path(project["path"]))
    folder.mkdir(parents=True)

    def line(kind, content, **more):
        message = {"role": kind, "content": content}
        when = "2026-12-31T04:00:00.000Z"
        return json.dumps({"type": kind, "timestamp": when, "message": message, **more})

    text = [{"type": "text", "text": "We chose SQLite."}]
    (folder / "one.jsonl").write_text(
        "\n".join([
            line("user", "Which database do we use?"),
            line("assistant", [{"type": "thinking", "thinking": "hidden thought"}]),
            line("assistant", [{"type": "tool_use", "name": "Read", "input": {}}]),
            line("user", [{"type": "tool_result", "content": "file contents"}]),
            line("assistant", text),
            line("user", "<system-reminder>not me</system-reminder>"),
            line("user", "a summary", isMeta=True),
            line("assistant", [{"type": "text", "text": "side"}], isSidechain=True),
            line("assistant", "The key is sk-ant-api03-" + "a1B2" * 12),
            "{broken",
        ]),
        encoding="utf-8",
    )  # fmt: skip
    return project


def test_only_the_words_of_both_sides(talk):
    said = conversations.recent(conversations.Path(talk["path"]))["said"]
    assert [s["who"] for s in said] == ["you", "claude"]
    assert said[0]["text"] == "Which database do we use?"
    assert "SQLite" in said[1]["text"]
    shown = json.dumps(said)
    for hidden in ("sk-ant", "hidden thought", "file contents", "not me", "side"):
        assert hidden not in shown


def test_only_in_approved_folders(talk):
    policy.revoke_folder(policy.folders()[0])
    with pytest.raises(policy.Refused):
        conversations.recent(conversations.Path(talk["path"]))


def test_the_chat_never_carries_the_words(talk):
    """From the chat they would reach the model, and an online voice."""
    for told in (
        ultron_brain._instant("t", "what did claude say in calc"),
        ultron_brain._instant("t", "read my last conversation with claude"),
        ultron_brain._run_tool("t", "projects", {"action": "conversation"}, ""),
    ):
        assert "last talked in calc" in told and "Show the conversation" in told
        assert "SQLite" not in told and "database" not in told
    assert "t" not in ultron_brain._FINAL


def test_a_long_one_is_read_from_its_end(talk, monkeypatch):
    monkeypatch.setattr(conversations, "TAIL_BYTES", 400)
    found = conversations.recent(conversations.Path(talk["path"]))
    assert "Which database" not in json.dumps(found)
