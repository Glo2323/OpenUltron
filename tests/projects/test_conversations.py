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


@pytest.mark.parametrize("chunk", [1, 7, 64, 100_000])
def test_a_long_one_is_read_from_its_end(talk, monkeypatch, chunk):
    folder = conversations.Path(talk["path"])
    whole = conversations.recent(folder)
    monkeypatch.setattr(conversations, "CHUNK_BYTES", chunk)
    assert conversations.recent(folder) == whole
    path = conversations._files(folder)[0]
    lines = list(conversations._lines_from_end(path))
    assert lines == path.read_bytes().split(b"\n")[::-1]
    assert [s["who"] for s in conversations.recent(folder, 1)["said"]] == ["claude"]


def test_words_after_a_huge_line_and_passed_on_from_a_chat(talk):
    path = conversations._files(conversations.Path(talk["path"]))[0]
    wake = (
        '<wake reason="mention"><message from="human" trust="principal" id="1">Is it '
        'done &amp; tested?</message><message from="agent" trust="relay">no</message>'
        "</wake>"
    )
    records = [
        wake,
        "<relay>another program</relay>",
        '<pasted_content id="x">my error</pasted_content>',
        '@"C:\\a b\\x.png" <wake><message from="human" trust="principal"></message></wake>',
        [{"type": "image", "source": "A" * 4_000_000}],
    ]
    with path.open("a", encoding="utf-8") as f:
        for content in records:
            item = {"type": "user", "message": {"content": content}}
            f.write("\n" + json.dumps(item))
    said = conversations.recent(conversations.Path(talk["path"]))["said"]
    assert [s["text"] for s in said[-3:]] == [
        "Is it done & tested?", "my error", "(sent a file)",
    ]  # fmt: skip
