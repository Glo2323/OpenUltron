"""Tests that ensure_services launches the HUD via python -m ultron.cli (#46)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.clock_fakes import own_clock

ultron_desktop = pytest.importorskip("ultron.ultron_desktop")


@pytest.fixture(autouse=True)
def _no_hud_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no HUD browser of ours open (Linux tracks it)."""
    monkeypatch.setattr(ultron_desktop, "_HUD_PROC", [])


def test_ensure_services_starts_hud_with_python_module_not_ultron_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    class _FakeProc:
        pass

    def fake_popen(cmd, **_kwargs):
        calls.append(list(cmd))
        return _FakeProc()

    monkeypatch.setattr(ultron_desktop, "HOME_DIR", tmp_path)
    monkeypatch.setattr(ultron_desktop, "ROOT", tmp_path)
    monkeypatch.setattr(ultron_desktop, "_CHILDREN", [])
    monkeypatch.setattr(ultron_desktop, "_uses_local_omniroute", lambda: False)
    monkeypatch.setattr(ultron_desktop, "_api_port", lambda: 8123)
    monkeypatch.setattr(ultron_desktop, "_pick_port", lambda *_a, **_k: 5273)
    monkeypatch.setattr(ultron_desktop, "_is_hud", lambda _port: False)
    monkeypatch.setattr(ultron_desktop, "_port_open", lambda _port: True)
    monkeypatch.setattr(ultron_desktop.subprocess, "Popen", fake_popen)

    ultron_desktop.ensure_services()

    assert len(calls) == 1
    cmd = calls[0]
    expected_py = (
        str(tmp_path / ".venv" / "Scripts" / "python.exe")
        if sys.platform == "win32"
        else sys.executable
    )
    assert cmd[:4] == [expected_py, "-m", "ultron.cli", "gui"]
    assert cmd[4:] == [
        "--no-browser",
        "--no-server",
        "--api-port",
        "8123",
        "--frontend-port",
        "5273",
    ]
    assert not any("ultron.exe" in part.lower() for part in cmd)


def _join_hud_threads() -> None:
    import threading

    for t in threading.enumerate():
        if t.name == "ultron-open-hud":
            t.join(timeout=5)


def test_open_hud_deduplicates_rapid_clicks(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    gate = threading.Event()
    calls: list[list[str]] = []

    monkeypatch.setattr(ultron_desktop, "_hud_window", lambda: 0)
    monkeypatch.setattr(ultron_desktop, "EDGE", Path("msedge.exe"))
    monkeypatch.setattr(ultron_desktop, "_is_hud", lambda p: gate.wait(2) and p == 5173)
    own_clock(monkeypatch, ultron_desktop, sleep=lambda _s: None)
    monkeypatch.setattr(
        ultron_desktop.subprocess, "Popen", lambda cmd, **_k: calls.append(list(cmd))
    )

    for _ in range(5):
        ultron_desktop.open_hud()
    gate.set()
    _join_hud_threads()

    assert len(calls) == 1


def test_open_hud_rechecks_window_before_launching_edge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []
    focus_checks = iter([False, True])
    focus_count = 0

    def fake_focus() -> bool:
        nonlocal focus_count
        focus_count += 1
        return next(focus_checks, True)

    monkeypatch.setattr(ultron_desktop, "_focus_hud", fake_focus)
    monkeypatch.setattr(ultron_desktop, "EDGE", Path("msedge.exe"))
    monkeypatch.setattr(ultron_desktop, "_is_hud", lambda p: p == 5173)
    monkeypatch.setattr(
        ultron_desktop.subprocess, "Popen", lambda cmd, **_k: calls.append(list(cmd))
    )

    ultron_desktop.open_hud()
    _join_hud_threads()

    assert focus_count == 2
    assert calls == []


def test_shortcut_opens_running_hud_on_configured_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = tmp_path / "cloud-keys.env"
    keys.write_text("ULTRON_HUD_PORT=5273\n", encoding="utf-8")
    opened: list[str] = []
    monkeypatch.setattr(sys, "argv", ["ultron_desktop", "--child", "--open"])
    monkeypatch.setattr(ultron_desktop, "already_running", lambda: True)
    monkeypatch.setattr(ultron_desktop, "HOME_DIR", tmp_path)
    monkeypatch.setattr(ultron_desktop, "KEYS", keys)
    monkeypatch.setattr(
        ultron_desktop, "os", SimpleNamespace(environ={"PATH": ""}, pathsep=os.pathsep)
    )
    monkeypatch.setattr(ultron_desktop, "_focus_hud", lambda: False)
    monkeypatch.setattr(ultron_desktop, "_hud_window", lambda: 1)
    monkeypatch.setattr(ultron_desktop, "_acquire_hud_launch_guard", object)
    monkeypatch.setattr(
        ultron_desktop, "_release_hud_launch_guard", lambda _guard: None
    )
    monkeypatch.setattr(ultron_desktop, "_is_hud", lambda port: port == 5273)
    monkeypatch.setattr(ultron_desktop, "EDGE", None)
    monkeypatch.setattr(
        ultron_desktop, "webbrowser", SimpleNamespace(open=opened.append)
    )
    own_clock(monkeypatch, ultron_desktop, sleep=lambda _seconds: None)

    try:
        ultron_desktop.main()
        assert opened == ["http://localhost:5273/ultron?app=1"]
    finally:
        _join_hud_threads()
