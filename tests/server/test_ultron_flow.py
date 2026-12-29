"""Conversation flow: natural approvals, app-first context, task framing, loops."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.desktop_fakes import fake_desktop_control
from ultron.server import assistant_tools, learning_memory, pc_control, ultron_brain

# -- approvals ----------------------------------------------------------------


def test_natural_approvals_of_a_pending_action():
    asked = (
        "I'm about to close CalculatorApp (1 process). Say yes to close it, or cancel."
    )
    for yes in (
        "close it",
        "yes close it",
        "bro close all calculator windows",
        "okay, close calculator",
        "Yes, close the calculator.",
    ):
        assert ultron_brain._approves(yes, asked), yes
    for no in (
        "no",
        "cancel",
        "don't close it",
        "yes but keep it open",
        "yes close notepad",
        "why did you close it",
        "open it",
    ):
        assert not ultron_brain._approves(no, asked), no


# -- app-first context --------------------------------------------------------


def test_task_detection():
    for task in (
        "open notepad",
        "when is my next meeting",
        "what's the weather",
        "remind me tomorrow",
        "close edge",
    ):
        assert ultron_brain._is_task(task), task
    for chat in ("how are you", "tell me a joke", "what is a monad", "thanks"):
        assert not ultron_brain._is_task(chat), chat


def test_prefetch_reads_the_named_app_not_the_browser(monkeypatch):
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(ultron_brain, "desktop_control_enabled", lambda: True)
    monkeypatch.setattr(
        ultron_brain,
        "_run_tool",
        lambda conv, name, args, said="": calls.append((name, args)) or "window list",
    )
    monkeypatch.delenv("GOOGLE_CALENDAR_ICS", raising=False)

    ultron_brain._prefetch("c", "open outlook")
    assert calls[-1] == ("desktop_elements", {"app": "Outlook"})

    ultron_brain._prefetch("c", "when is my next meeting")
    assert calls[-1] == ("desktop_elements", {"app": "Outlook"})

    ultron_brain._prefetch("c", "open github in edge")
    assert calls[-1] == ("desktop_elements", {"app": "Edge"})


# -- app resolution -----------------------------------------------------------


def test_shortcut_matching_handles_word_order_and_noise():
    shortcuts = {
        "outlook (new)": Path("outlook.lnk"),
        "outlook (classic)": Path("classic.lnk"),
        "visual studio code": Path("code.lnk"),
        "notepad": Path("notepad.lnk"),
    }
    assert pc_control._shortcut_match("new outlook", shortcuts) == Path("outlook.lnk")
    assert pc_control._shortcut_match("classic outlook", shortcuts) == Path(
        "classic.lnk"
    )
    assert pc_control._shortcut_match("vs code", shortcuts) == Path("code.lnk")
    assert pc_control._shortcut_match("notepad app", shortcuts) == Path("notepad.lnk")
    assert pc_control._shortcut_match("calculator", shortcuts) is None
    # "outlook calendar" must not fall through to the classic shortcut.
    assert pc_control._shortcut_match("outlook calendar", shortcuts) is None


def _on_windows(monkeypatch, opened: list[str]) -> None:
    """Take the Windows path on any system, and note what would be opened."""
    monkeypatch.setattr(pc_control, "_MAC", False)
    monkeypatch.setattr(pc_control, "_LINUX", False)
    monkeypatch.setattr(pc_control, "open_path", opened.append)
    monkeypatch.setattr(pc_control.os, "startfile", opened.append, raising=False)


def test_open_new_outlook_uses_the_new_app(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(pc_control, "_running", lambda app: None)
    _on_windows(monkeypatch, opened)
    out = pc_control.run(
        "open_app", {"name": "the new Outlook"}, "open the new Outlook"
    )
    assert opened == ["olk"]
    assert "Outlook" in out


def test_outlook_and_office_window_process_names():
    # Loads the Windows module on any system.
    from tests.test_desktop_risky_keys import d as desktop_control

    assert desktop_control._APPS["outlook"] == "olk"
    assert desktop_control._APPS["classic outlook"] == "outlook"
    assert desktop_control._APPS["excel"] == "excel"
    assert desktop_control._APPS["word"] == "winword"


def test_default_browser_follows_the_windows_association(monkeypatch):
    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    winreg = SimpleNamespace(
        HKEY_CURRENT_USER=1,
        OpenKey=lambda *a, **k: _Key(),
        QueryValueEx=lambda k, v: ("ChromeHTML", 1),
    )
    monkeypatch.setitem(sys.modules, "winreg", winreg)
    assert pc_control.default_browser() == "Chrome"

    monkeypatch.setattr(
        winreg, "OpenKey", lambda *a, **k: (_ for _ in ()).throw(OSError())
    )
    assert pc_control.default_browser() == "Edge"

    monkeypatch.setitem(sys.modules, "winreg", None)  # Linux and macOS
    assert pc_control.default_browser() == "Edge"


def test_open_classic_outlook_uses_its_shortcut(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(pc_control, "_running", lambda app: None)
    _on_windows(monkeypatch, opened)
    monkeypatch.setattr(
        pc_control,
        "_start_menu_shortcuts",
        lambda: {"outlook (classic)": Path("classic.lnk")},
    )
    pc_control.run("open_app", {"name": "classic outlook"}, "open classic outlook")
    assert opened == [str(Path("classic.lnk"))]


# -- prompt framing -----------------------------------------------------------


def _script(answer: str = "Fine."):
    seen: list[list[dict]] = []

    def chat_stream(convo, *_a, **_k):
        seen.append(convo)
        yield answer
        return {"content": answer}

    return chat_stream, seen


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setattr(ultron_brain, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(learning_memory, "observe", lambda *a, **k: None)
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    ultron_brain._DRAFTS.clear()
    ultron_brain._FINAL.clear()
    return ultron_brain


def _contents(convo: list[dict]) -> str:
    return "\n".join(str(m.get("content") or "") for m in convo)


def test_the_named_apps_playbook_is_added_for_tasks(brain, monkeypatch):
    monkeypatch.setattr(brain, "desktop_control_enabled", lambda: True)
    fake_desktop_control(monkeypatch, SimpleNamespace(NAMES=set(), TOOLS=[]))
    stream, seen = _script()
    monkeypatch.setattr(brain, "_chat_stream", stream)
    list(
        brain.reply_events(
            "t", [{"role": "user", "content": "open outlook and check my next meeting"}]
        )
    )
    body = _contents(seen[0])
    assert "Outlook playbook" in body
    assert "Excel playbook" not in body

    stream, seen = _script()
    monkeypatch.setattr(brain, "_chat_stream", stream)
    list(brain.reply_events("t", [{"role": "user", "content": "how are you"}]))
    assert "Desktop navigation method" not in _contents(seen[0])


def test_task_frame_is_added_only_for_tasks(brain, monkeypatch):
    stream, seen = _script()
    monkeypatch.setattr(brain, "_chat_stream", stream)
    list(brain.reply_events("t", [{"role": "user", "content": "how are you"}]))
    assert "The user's request now" not in _contents(seen[0])

    stream, seen = _script()
    monkeypatch.setattr(brain, "_chat_stream", stream)
    list(brain.reply_events("t", [{"role": "user", "content": "open notepad"}]))
    assert "The user's request now" in _contents(seen[0])


# -- plan + verify ------------------------------------------------------------


def test_planning_is_only_for_multi_step_tasks():
    assert ultron_brain._needs_plan("open Outlook and check my calendar")
    assert ultron_brain._needs_plan("close Edge and open Chrome")
    assert not ultron_brain._needs_plan("open notepad")
    assert not ultron_brain._needs_plan("when is my next meeting")
    assert not ultron_brain._needs_plan("how are you")


def test_make_plan_parses_steps(monkeypatch):
    monkeypatch.delenv("ULTRON_DISABLE_PLANNER", raising=False)
    monkeypatch.setattr(
        ultron_brain,
        "_chat",
        lambda messages, tools: {
            "content": '```json\n{"ask": "", "steps": ['
            '{"do": "Open Outlook", "with": "Outlook", "done_when": "window shows"}, '
            '"Click Calendar"]}\n```'
        },
    )
    plan = ultron_brain._make_plan("open outlook and check my calendar", [])
    assert plan is not None
    assert plan["steps"][0] == {
        "do": "Open Outlook",
        "with": "Outlook",
        "done_when": "window shows",
    }
    assert plan["steps"][1]["do"] == "Click Calendar"


def test_make_plan_can_ask_one_question(monkeypatch):
    monkeypatch.delenv("ULTRON_DISABLE_PLANNER", raising=False)
    monkeypatch.setattr(
        ultron_brain,
        "_chat",
        lambda messages, tools: {"content": '{"ask": "Which file?", "steps": []}'},
    )
    assert ultron_brain._make_plan("open the file and send it", []) == {
        "ask": "Which file?",
        "steps": [],
    }

    monkeypatch.setattr(
        ultron_brain, "_chat", lambda messages, tools: {"content": "not json"}
    )
    assert ultron_brain._make_plan("open the file and send it", []) is None


def test_a_planned_task_gets_the_plan_and_one_verification(brain, monkeypatch):
    plan = {
        "ask": "",
        "steps": [{"do": "Open Notepad", "with": "Notepad", "done_when": "it is open"}],
    }
    monkeypatch.setattr(brain, "_needs_plan", lambda said: True)
    monkeypatch.setattr(brain, "_make_plan", lambda last, before: plan)
    verdicts = iter(
        [
            {"done": False, "missing": "Type hello", "blocked": ""},
            {"done": True, "missing": "", "blocked": ""},
        ]
    )
    monkeypatch.setattr(brain, "_verify_plan", lambda *a: next(verdicts))
    seen: list[list[dict]] = []
    state = {"n": 0}

    def chat_stream(convo, *_a, **_k):
        state["n"] += 1
        seen.append(convo)
        if state["n"] == 1:
            call = {
                "id": "c1",
                "function": {"name": "desktop_type", "arguments": '{"text": "hi"}'},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover
        text = "Done." if state["n"] == 2 else "Typed hello."
        yield text
        return {"content": text}

    monkeypatch.setattr(brain, "_chat_stream", chat_stream)
    monkeypatch.setattr(brain, "_run_tool", lambda *a, **k: "ok")
    out = _text(
        brain.reply_events(
            "t", [{"role": "user", "content": "open notepad and type hi"}]
        )
    )
    assert out.strip() == "Typed hello."
    assert state["n"] == 3  # one extra act round after the failed check
    assert "Your plan for this request" in _contents(seen[0])


def test_a_plan_that_needs_a_detail_asks_one_question(brain, monkeypatch):
    monkeypatch.setattr(brain, "_needs_plan", lambda said: True)
    monkeypatch.setattr(
        brain, "_make_plan", lambda *a: {"ask": "Which file?", "steps": []}
    )
    called: list[int] = []
    monkeypatch.setattr(
        brain, "_chat_stream", lambda *a, **k: called.append(1) or iter(())
    )
    out = _text(
        brain.reply_events("t", [{"role": "user", "content": "open it and send it"}])
    )
    assert out == "Which file?"
    assert called == []


# -- loop guard ---------------------------------------------------------------


def _scripted(calls: list[tuple[str, dict]], answer: str = "Done."):
    state = {"n": 0}

    def chat_stream(_convo, *_a, **_k):
        n = state["n"]
        state["n"] += 1
        if n < len(calls):
            name, args = calls[n]
            call = {
                "id": f"c{n}",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover
        yield answer
        return {"content": answer}

    return chat_stream


def _text(items) -> str:
    return "".join(i for i in items if isinstance(i, str))


def test_a_missed_click_forces_a_fresh_read(brain, monkeypatch):
    runs: list[str] = []
    monkeypatch.setattr(
        brain,
        "_chat_stream",
        _scripted(
            [
                ("desktop_click", {"id": 9}),
                ("desktop_click", {"id": 9}),
                ("desktop_elements", {"app": "Outlook"}),
                ("desktop_click", {"id": 3}),
            ]
        ),
    )

    def run_tool(conv, name, args, said=""):
        runs.append(name)
        if name == "desktop_click" and args.get("id") == 9:
            return "There is no item #9. Call desktop_elements to see the list."
        return "ok"

    monkeypatch.setattr(brain, "_run_tool", run_tool)
    assert (
        _text(
            brain.reply_events("t", [{"role": "user", "content": "click it"}])
        ).strip()
        == "Done."
    )
    assert runs == ["desktop_click", "desktop_elements", "desktop_click"]


def test_a_blind_click_uses_the_window_just_read(brain, monkeypatch):
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        brain,
        "_chat_stream",
        _scripted(
            [
                ("desktop_elements", {"app": "Outlook"}),
                ("desktop_click", {"id": 3}),
            ]
        ),
    )
    monkeypatch.setattr(
        brain,
        "_run_tool",
        lambda conv, name, args, said="": seen.append((name, dict(args))) or "ok",
    )
    list(brain.reply_events("t", [{"role": "user", "content": "click it"}]))
    assert seen[1] == ("desktop_click", {"id": 3, "app": "Outlook"})


def test_a_connection_failure_is_not_retried(brain, monkeypatch):
    runs: list[str] = []
    monkeypatch.setattr(
        brain,
        "_chat_stream",
        _scripted(
            [
                ("calendar_events", {"day": "today"}),
                ("calendar_events", {"day": "tomorrow"}),
            ]
        ),
    )

    def run_tool(conv, name, args, said=""):
        runs.append(name)
        return "Tool failed: Calendar isn't connected yet: add GOOGLE_CALENDAR_ICS."

    monkeypatch.setattr(brain, "_run_tool", run_tool)
    assert (
        _text(
            brain.reply_events("t", [{"role": "user", "content": "my next meeting"}])
        ).strip()
        == "Done."
    )
    assert runs == ["calendar_events"]


def test_the_same_tool_call_three_times_is_refused(brain, monkeypatch):
    runs: list[str] = []
    state = {"n": 0}

    def chat_stream(_convo, *_a, **_k):
        state["n"] += 1
        if state["n"] <= 3:
            call = {
                "id": f"c{state['n']}",
                "function": {"name": "desktop_click", "arguments": '{"id": 4}'},
            }
            return {"content": "", "tool_calls": [call]}
            yield  # pragma: no cover
        yield "Done."
        return {"content": "Done."}

    monkeypatch.setattr(brain, "_chat_stream", chat_stream)
    monkeypatch.setattr(
        brain,
        "_run_tool",
        lambda conv, name, args, said="": runs.append(name) or "ok",
    )
    out = "".join(
        i
        for i in brain.reply_events("t", [{"role": "user", "content": "click it"}])
        if isinstance(i, str)
    )
    assert runs == ["desktop_click", "desktop_click"]
    assert out.strip() == "Done."
