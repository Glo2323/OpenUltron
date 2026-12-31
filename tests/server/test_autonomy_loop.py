"""The conversation that went wrong on 2026-12-30, through the real reply loop.
Only the AI model is a script; commands, files and approvals are real."""

import json

import pytest

from tests.projects.conftest import app, claude, db, home, until, work  # noqa: F401
from ultron.server import ultron_brain

GOAL = "Find the error and fix it. Once fixed, try to rerun."


@pytest.fixture
def chat(app, db, monkeypatch):  # noqa: F811
    """Talk to Ultron with a scripted model. ``chat.seen`` is what the model got."""
    from ultron.projects import registry

    registry.register(app)
    (app / ".env").write_text("DB_PASSWORD=hunter2-very-secret\nPORT=4000\n")
    for name in ("_DRAFTS", "_FINAL"):
        getattr(ultron_brain, name).clear()
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(ultron_brain, "_make_plan", lambda *a, **k: None)
    turns, seen, history = [], [], []

    def model(convo, *_a, **_k):
        seen.append([dict(m) for m in convo])
        turn = turns.pop(0) if turns else "I have nothing to add."
        if isinstance(turn, str):
            yield turn
            return {"content": turn}
        name, args = turn
        call = {"id": f"c{len(seen)}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)}}  # fmt: skip
        return {"content": "", "tool_calls": [call]}

    monkeypatch.setattr(ultron_brain, "_chat_stream", model)
    monkeypatch.setattr(ultron_brain, "_chat", lambda *a, **k: {"content": ""})

    def say(text, *script):
        turns[:] = script
        history.append({"role": "user", "content": text})
        out = "".join(
            x for x in ultron_brain.reply_events("loop", history) if isinstance(x, str)
        )
        history.append({"role": "assistant", "content": out})
        return out

    say.seen = seen
    return say


def run(command):
    return ("run_command", {"action": "run", "command": command})


def test_reading_and_searching_never_ask_and_work_without_unix_tools(chat, monkeypatch):
    monkeypatch.setenv("PATH", "")  # no cat, no grep, as on Windows
    said = chat(
        "look in calc for the word add",
        run("cat calc.py"), run("grep -rn add ."), run("cat .env"), "It is in calc.py.",
    )  # fmt: skip
    assert said.strip() == "It is in calc.py."
    results = [m["content"] for m in chat.seen[-1] if m["role"] == "tool"]
    assert "return a + b" in results[0] and "calc.py:1:" in results[1]
    assert "DB_PASSWORD" in results[2]
    assert "hunter2" not in json.dumps(chat.seen)


def test_the_failed_conversation_now_needs_no_yes(chat, app, monkeypatch):  # noqa: F811
    from ultron.projects import assign

    monkeypatch.setattr(assign, "tick", lambda *a, **k: None)
    said = chat(GOAL)
    assert "I'm on it" in said and "Say yes" not in said
    assert not chat.seen  # the task doesn't hang on what a model makes of it
    a = assign.latest()
    assert a["objective"] == GOAL and a["state"] == assign.WORKING
    said = chat(
        "Yes, I authorize any steps. You don't have to ask me for each little item."
    )
    assert "don't need more" in said and "window" not in said


def test_one_yes_goes_on_with_the_request(chat):
    asked = chat("make the project tidy", run("git add -A"))
    assert "Say yes" in asked
    said = chat("Yes.", "Everything is staged.")
    assert said.strip() == "Everything is staged."
    told = json.dumps(chat.seen[-1])
    assert "make the project tidy" in told and "succeeded" in told


def test_a_broad_yes_covers_the_rest_of_the_task(chat):
    chat("make the project tidy and commit it", run("git add -A"))
    said = chat(
        "I authorize you to take any steps necessary to get your task done.",
        run("git commit -m Tidy --allow-empty"), "Committed.",
    )  # fmt: skip
    assert said.strip() == "Committed."
    # But not what leaves the PC, whoever asks for it.
    asked = chat("now put the project commits online", run("git push"))
    assert "git push" in asked and "Say yes" in asked
    asked = chat("I authorize any steps")
    assert "yes for it alone" in asked and "git push" in asked
    assert "cancelled" in chat("no").lower()


def test_a_failed_step_is_followed_by_another_way(chat):
    said = chat(
        "which python files does the project have, list the code",
        run("eza --long"),
        "I couldn't do it.",  # it wants to give up
        run("find . -name *.py"),
        "calc.py and test_calc.py.",
    )
    assert said.strip() == "calc.py and test_calc.py."


def test_out_of_rounds_it_tells_what_happened(chat):
    said = chat(
        "find the slow code in the project", *[run(f"cat no{n}.py") for n in range(40)]
    )
    assert "find the slow code" in said and "What failed last" in said
    assert "window" not in said and "Say go on" in said
    assert chat("go on", "It is in calc.py.").strip() == "It is in calc.py."


def test_a_voice_nobody_checked_authorizes_nothing(chat, monkeypatch):
    from ultron import voice_id

    monkeypatch.setattr(voice_id, "active", lambda: True)
    chat("make the project tidy", run("git add -A"))
    messages = [{"role": "user", "content": "I authorize any steps"}]
    assert ultron_brain._unverified_spoken_reply("loop", True, messages)
    ultron_brain._DRAFTS.clear()
    assert ultron_brain._unverified_spoken_reply("loop", True, messages)
    assert not ultron_brain._unverified_spoken_reply("loop", False, messages)


def test_the_same_question_is_never_asked_twice(chat):
    """2026-12-31: four times "I'd run this ... Say yes", with a yes after each."""
    step = run("git add -A")
    assert "Say yes" in chat("get the project ready to save", step)
    said = chat("yes", step, "All of it is ready to save.")
    assert said.strip() == "All of it is ready to save."
    told = [m["content"] for m in chat.seen[-1] if m["role"] == "tool"][-1]
    assert "already said yes to exactly this" in told and "succeeded" in told


def test_i_already_answered_goes_on_with_the_request(chat):
    step = run("git add -A")
    chat("get the project ready to save", step)
    chat("yes", step, "Hm.")
    said = chat("your asking the same thing but i already answered", step, "Ready.")
    assert said.strip() == "Ready."
    assert "get the project ready to save" in json.dumps(chat.seen[-1][-3:])


def test_asked_to_do_it_again_he_asks_again(chat):
    step = run("git add -A")
    chat("get the project ready to save", step)
    chat("yes", "Done.")
    assert "Say yes" in chat("run that git command again", step)


def test_another_step_still_needs_its_own_yes(chat):
    chat("get the project ready to save", run("git add -A"))
    assert "git commit" in chat("yes", run("git commit -m x --allow-empty"))


def test_after_a_change_the_same_step_is_a_new_question(chat):
    step = run("git add -A")
    chat("get the project ready to save", step)
    write = {"action": "write", "path": "notes.txt", "text": "hello"}
    assert "Say yes" in chat("yes", ("project_files", write), step)


def test_a_later_request_runs_the_step_again(chat):
    step = run("git add -A")
    chat("get the project ready to save", step)
    chat("yes", "Done.")
    assert "Say yes" in chat("get the project ready to save", step)
