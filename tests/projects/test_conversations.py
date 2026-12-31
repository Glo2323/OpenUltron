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
        '@"C:\\a b\\x.png" <wake reason="mention"></wake>',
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


# -- what Ultron and an agent say to each other -----------------------------------


@pytest.fixture
def task(project, tmp_path, monkeypatch):  # noqa: F811
    """A job for Claude that needed a second try, with the files Claude Code keeps."""
    from ultron.autonomy.claude_executor import RULES, session_id_for
    from ultron.autonomy.models import Task
    from ultron.projects import delegate, store

    monkeypatch.setattr(conversations.Path, "home", lambda: tmp_path / "me")
    copy = str(tmp_path / "worktrees" / "add-mul")
    empty = dict.fromkeys(Task.__dataclass_fields__, "")
    job = Task(**{**empty, "id": "t_1", "attempts": 2})
    monkeypatch.setattr(delegate, "task_of", lambda d: job)
    db = store.default_store()
    db.insert(
        "delegations", id="d_1", project_id=project["id"], agent="claude",
        kind="build", title="Add mul", request="Add mul to calc", workspace=copy,
        created=1.0, updated=2.0, autonomy_id="a",
    )  # fmt: skip
    # Found by the id, so a short name will do: the real one is too long for Windows.
    folder = tmp_path / "me" / ".claude" / "projects" / "add-mul"
    folder.mkdir(parents=True)

    def write(attempt, *lines):
        from dataclasses import replace

        name = session_id_for(replace(job, attempts=attempt))
        (folder / f"{name}.jsonl").write_text(
            "\n".join(
                json.dumps({"type": kind, "message": {"content": content}})
                for kind, content in lines
            ),
            encoding="utf-8",
        )

    def uses(name, **given):
        return {"type": "tool_use", "name": name, "input": given}

    def fill():
        write(
            0,
            ("user", f"{RULES}\n\nGoal: calc: Add mul\n\nAdd mul to calc"),
            ("assistant", [
                {"type": "text", "text": "I look first."},
                uses("Read", file_path=f"{copy}/calc.py"),
                uses("Edit", file_path=f"{copy}/calc.py", new_string="SECRET CODE"),
            ]),
            ("user", [{"type": "tool_result", "content": "file contents"}]),
            ("assistant", [{"type": "text", "text": "Done."}]),
        )  # fmt: skip
        write(
            1,
            ("user", f"{RULES}\n\nThe earlier attempt did not pass: 1 failed"),
            ("assistant", "Fixed. The key is sk-ant-api03-" + "a1B2" * 12),
        )

    return db.get("delegations", "d_1"), conversations.Path(project["path"]), fill


def test_the_chat_of_a_task_has_both_sides_and_each_step(task):
    d, folder, fill = task
    fill()
    chat = conversations.of_task(d, folder)
    assert chat["whole"] and chat["agent"] == "Claude"
    assert [(s["who"], s["text"]) for s in chat["said"][:5]] == [
        ("ultron", "Goal: calc: Add mul\n\nAdd mul to calc"),
        ("agent", "I look first."),
        ("step", "Reads calc.py"),
        ("step", "Changes calc.py"),
        ("agent", "Done."),
    ]
    assert "did not pass: 1 failed" in chat["said"][5]["text"]
    shown = json.dumps(chat)
    for hidden in ("sk-ant-api03", "SECRET CODE", "file contents"):
        assert hidden not in shown


def test_without_a_saved_chat_it_says_so(task):
    d, folder, _ = task
    chat = conversations.of_task(d, folder)
    assert not chat["whole"]
    assert [s["text"] for s in chat["said"]] == ["Add mul to calc"]


def test_the_chat_of_a_task_only_in_approved_folders(task):
    d, folder, fill = task
    fill()
    policy.revoke_folder(policy.folders()[0])
    with pytest.raises(policy.Refused):
        conversations.of_task(d, folder)


@pytest.mark.parametrize(
    "asked",
    [
        "show me your chat with claude",
        "what are you and claude saying to each other",
        "show me what you and claude are saying in calc",
    ],
)
def test_asking_for_the_chat_tells_where_it_is(task, asked):
    d, _, fill = task
    fill()
    told = ultron_brain._instant("t", asked)
    assert "Show the chat" in told and "I look first" not in told


def test_a_step_never_shows_what_a_command_writes():
    def step(command):
        return conversations._step(
            {"name": "Bash", "input": {"command": command}}, "/w"
        )

    assert step("npm test") == "Runs npm test"
    assert step("cat > a.js <<'EOF'\nSECRET CODE\nEOF") == "Runs cat > a.js <<'EOF' …"
    assert len(step("x" * 900)) < 220
