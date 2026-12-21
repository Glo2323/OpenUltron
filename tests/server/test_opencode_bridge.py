"""Ultron <-> OpenCode bridge: ask returns text, keeps a helper session, mode gating."""

from __future__ import annotations

import json
import subprocess

import pytest

from ultron.server import opencode_bridge


@pytest.fixture(autouse=True)
def _fresh_bridge_state(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))


def _event(kind: str, **kwargs) -> str:
    return json.dumps({"type": kind, "sessionID": "ses_test123", **kwargs})


def _proc(stdout: str = "", stderr: str = "", code: int = 0):
    return subprocess.CompletedProcess(
        args=["oc"], returncode=code, stdout=stdout, stderr=stderr
    )


def test_extract_reply_reads_text_parts_once():
    stdout = "\n".join(
        [
            _event("step_start"),
            _event("text", part={"id": "p1", "text": "first line"}),
            _event("text", part={"id": "p1", "text": "first line"}),
            _event("text", part={"id": "p2", "text": "second line"}),
            _event("step_finish"),
        ]
    )
    text, sid = opencode_bridge._extract_reply(stdout)
    assert text == "first line\nsecond line"
    assert sid == "ses_test123"


def test_ask_reuses_the_helper_session(monkeypatch):
    calls: list[list[str]] = []
    stdout = _event("text", part={"id": "p1", "text": "Use the parser module."})

    def fake_cli(args, *, timeout):
        calls.append(args)
        return _proc(stdout=stdout)

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(opencode_bridge, "_run_cli", fake_cli)

    first = opencode_bridge.ask("Where is the parser?")
    assert first == "Use the parser module."
    assert "--session" not in calls[0]
    assert "--title" in calls[0] and "Ultron bridge" in calls[0]
    assert opencode_bridge._load_session() == "ses_test123"

    opencode_bridge.ask("And the tests?")
    assert calls[1][calls[1].index("--session") + 1] == "ses_test123"
    assert "--agent" in calls[1]
    assert calls[1][calls[1].index("--agent") + 1] == "plan"


def test_fresh_starts_a_new_session(monkeypatch):
    calls: list[list[str]] = []
    opencode_bridge._save_session("ses_old")

    def fake_cli(args, *, timeout):
        calls.append(args)
        return _proc(
            stdout=_event(
                "text",
                sessionID="ses_new",
                part={"id": "p1", "text": "ok"},
            )
        )

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(opencode_bridge, "_run_cli", fake_cli)
    assert opencode_bridge.ask("hello", fresh=True) == "ok"
    assert "--session" not in calls[0]
    assert opencode_bridge._load_session() == "ses_new"


def test_ask_errors_and_timeout(monkeypatch):
    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(
        opencode_bridge,
        "_run_cli",
        lambda args, *, timeout: _proc(stderr="boom", code=2),
    )
    assert "OpenCode failed (exit 2): boom" in opencode_bridge.ask("hi")

    interrupted: list[str] = []
    monkeypatch.setattr(opencode_bridge, "_interrupt_session", interrupted.append)

    def slow(args, *, timeout):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(opencode_bridge, "_run_cli", slow)
    assert "took longer" in opencode_bridge.ask("hi", timeout=5)

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "")
    assert "CLI wasn't found" in opencode_bridge.ask("hi")


def test_timeout_interrupts_the_running_session(monkeypatch):
    interrupted: list[str] = []
    opencode_bridge._save_session("ses_running")
    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(opencode_bridge, "_interrupt_session", interrupted.append)

    def slow(args, *, timeout):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(opencode_bridge, "_run_cli", slow)
    assert "took longer" in opencode_bridge.ask("a long task", timeout=5)
    assert interrupted == ["ses_running"]

    def slow_new(args, *, timeout):
        raise subprocess.TimeoutExpired(
            args, timeout, output=_event("step_start", sessionID="ses_new")
        )

    monkeypatch.setattr(opencode_bridge, "_run_cli", slow_new)
    assert "took longer" in opencode_bridge.ask("another task", fresh=True, timeout=5)
    assert interrupted[-1] == "ses_new"


def test_interrupt_session_posts_to_local_service(tmp_path, monkeypatch):
    home = tmp_path / "home"
    service_file = home / ".local" / "state" / "opencode" / "service.json"
    service_file.parent.mkdir(parents=True)
    service_file.write_text(
        json.dumps({"url": "http://127.0.0.1:9/", "password": "secret"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(opencode_bridge.Path, "home", lambda: home)
    captured: dict[str, object] = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["auth"] = request.get_header("Authorization")
        captured["body"] = request.data
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(opencode_bridge.urllib.request, "urlopen", fake_urlopen)
    assert opencode_bridge._interrupt_session("ses_test123")
    assert captured["url"] == (
        "http://127.0.0.1:9/api/session/ses_test123/interrupt"
    )
    assert captured["method"] == "POST"
    assert str(captured["auth"]).startswith("Basic ")
    assert json.loads(captured["body"]) == {}
    assert captured["timeout"] == 5


def test_interrupt_session_without_service_is_a_noop(tmp_path, monkeypatch):
    monkeypatch.setattr(opencode_bridge.Path, "home", lambda: tmp_path)
    assert not opencode_bridge._interrupt_session("ses_test123")
    assert not opencode_bridge._interrupt_session("")


def test_stale_session_is_retried_without_it(monkeypatch):
    calls: list[list[str]] = []
    opencode_bridge._save_session("ses_gone")

    def fake_cli(args, *, timeout):
        calls.append(args)
        if "--session" in args:
            return _proc(stderr="session not found", code=1)
        return _proc(
            stdout=_event(
                "text", sessionID="ses_fresh", part={"id": "p1", "text": "hi"}
            )
        )

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(opencode_bridge, "_run_cli", fake_cli)
    assert opencode_bridge.ask("hello") == "hi"
    assert len(calls) == 2
    assert opencode_bridge._load_session() == "ses_fresh"


def test_build_mode_needs_explicit_user_edit_request(monkeypatch):
    monkeypatch.setattr(opencode_bridge, "ask", lambda *a, **k: "done")
    refused = opencode_bridge.run(
        opencode_bridge.NAME, {"prompt": "fix it", "mode": "build"}, "what is this?"
    )
    assert "explicitly asks" in refused
    allowed = opencode_bridge.run(
        opencode_bridge.NAME,
        {"prompt": "fix it", "mode": "build"},
        "ask OpenCode to fix the bug",
    )
    assert allowed == "done"


@pytest.mark.parametrize(
    "said",
    [
        "yes",
        "yes, go ahead",
        "ok, do it",
        "proceed",
        "continue",
        "finish it",
        "start working",
        "keep going",
        "switch to build",
        "switched",
    ],
)
def test_approvals_allow_build_mode(monkeypatch, said):
    monkeypatch.setattr(opencode_bridge, "ask", lambda *a, **k: "done")
    allowed = opencode_bridge.run(
        opencode_bridge.NAME, {"prompt": "keep going", "mode": "build"}, said
    )
    assert allowed == "done"


@pytest.mark.parametrize(
    "said",
    [
        "what is this?",
        "explain the parser",
        "tell me a joke",
        "Use ask_opencode in plan mode. Reply with one short clarifying question.",
    ],
)
def test_unrelated_messages_still_refuse_build_mode(monkeypatch, said):
    monkeypatch.setattr(opencode_bridge, "ask", lambda *a, **k: "done")
    refused = opencode_bridge.run(
        opencode_bridge.NAME, {"prompt": "fix it", "mode": "build"}, said
    )
    assert "explicitly asks" in refused


def test_mode_sticks_to_the_workflow_and_can_switch(monkeypatch):
    calls: list[list[str]] = []

    def fake_cli(args, *, timeout):
        calls.append(args)
        return _proc(
            stdout=_event(
                "text", part={"id": f"p{len(calls)}", "text": "next"}
            )
        )

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(opencode_bridge, "_run_cli", fake_cli)

    opencode_bridge.ask("fix the bug", mode="build")
    assert calls[0][calls[0].index("--agent") + 1] == "build"
    assert "--auto" in calls[0]

    opencode_bridge.ask("use src/parser.py")
    assert calls[1][calls[1].index("--agent") + 1] == "build"
    assert "--auto" in calls[1]
    assert calls[1][calls[1].index("--session") + 1] == "ses_test123"

    opencode_bridge.ask("just advise", mode="plan")
    assert calls[2][calls[2].index("--agent") + 1] == "plan"
    assert "--auto" not in calls[2]

    opencode_bridge.ask("still advise?")
    assert calls[3][calls[3].index("--agent") + 1] == "plan"


def test_fresh_session_ignores_saved_build_mode(monkeypatch):
    opencode_bridge._save_session("ses_old", mode="build")
    calls: list[list[str]] = []

    def fake_cli(args, *, timeout):
        calls.append(args)
        return _proc(
            stdout=_event(
                "text",
                sessionID="ses_new",
                part={"id": "p1", "text": "ok"},
            )
        )

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(opencode_bridge, "_run_cli", fake_cli)
    assert opencode_bridge.ask("read only question", fresh=True) == "ok"
    assert "--session" not in calls[0]
    assert calls[0][calls[0].index("--agent") + 1] == "plan"
    assert "--auto" not in calls[0]


def test_continuation_after_approval_allows_build_answer(monkeypatch):
    opencode_bridge._save_state(
        session_id="ses_wait",
        mode="build",
        waiting=True,
        last_reply="Which file should I change?",
    )
    monkeypatch.setattr(opencode_bridge, "ask", lambda *a, **k: "done")
    assert (
        opencode_bridge.run(
            opencode_bridge.NAME,
            {"prompt": "use src/parser.py"},
            "use src/parser.py",
        )
        == "done"
    )

    opencode_bridge._save_state(waiting=False)
    refused = opencode_bridge.run(
        opencode_bridge.NAME,
        {"prompt": "tell me about the parser"},
        "tell me about the parser",
    )
    assert "explicitly asks" in refused


@pytest.mark.parametrize(
    "reply",
    [
        "Should I edit src/app.py?",
        "Reply with 'switched' to continue.",
        "I'm still in plan mode and cannot edit files.",
        "Please confirm whether to proceed.",
    ],
)
def test_replies_waiting_for_an_answer_are_detected(reply):
    assert opencode_bridge.needs_reply(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Done. The parser is in src/parser.py.",
        "The function returns the answer.",
        "OpenCode failed (exit 2): boom",
        "I need a prompt for OpenCode.",
    ],
)
def test_plain_replies_and_errors_are_not_waiting(reply):
    assert not opencode_bridge.needs_reply(reply)


def test_ask_records_pending_question_until_answered(monkeypatch):
    replies = iter(
        [
            "Should I use branch A or B?",
            "Done on branch A.",
        ]
    )

    def fake_cli(args, *, timeout):
        return _proc(
            stdout=_event(
                "text",
                part={"id": f"p{len(args)}", "text": next(replies)},
            )
        )

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "opencode-cli")
    monkeypatch.setattr(opencode_bridge, "_run_cli", fake_cli)

    assert "branch A or B?" in opencode_bridge.ask(
        "fix the parser", mode="build"
    )
    context = opencode_bridge.workflow_context()
    assert "ses_test123" in context
    assert "branch A or B?" in context
    assert "plan mode" in context

    assert opencode_bridge.ask("use branch A") == "Done on branch A."
    assert opencode_bridge.workflow_context() == ""


def test_bridge_tool_is_wired_into_the_brain():
    from ultron.server import ultron_brain

    names = {t["function"]["name"] for t in ultron_brain._tools()}
    assert "ask_opencode" in names
    assert "ask_opencode" in ultron_brain._guard_prompt()
