"""Ultron <-> OpenCode bridge: ask returns text, keeps a helper session, mode gating."""

from __future__ import annotations

import json
import subprocess

from ultron.server import opencode_bridge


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

    def slow(args, *, timeout):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(opencode_bridge, "_run_cli", slow)
    assert "took longer" in opencode_bridge.ask("hi", timeout=5)

    monkeypatch.setattr(opencode_bridge, "_find_cli", lambda: "")
    assert "CLI wasn't found" in opencode_bridge.ask("hi")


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


def test_bridge_tool_is_wired_into_the_brain():
    from ultron.server import ultron_brain

    names = {t["function"]["name"] for t in ultron_brain._tools()}
    assert "ask_opencode" in names
    assert "ask_opencode" in ultron_brain._guard_prompt()
