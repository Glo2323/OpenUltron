"""The desktop app's side of an update: what it offers, asks and hands over."""

from __future__ import annotations

import subprocess
import threading

import pytest

desktop = pytest.importorskip("ultron.ultron_desktop")

from ultron import update_check, updater  # noqa: E402

RELEASE = update_check.Release("1.2.0", "a" * 40)


@pytest.fixture
def app(monkeypatch, tmp_path):
    app = desktop.UltronApp.__new__(desktop.UltronApp)
    app.s = dict(desktop._DEFAULTS)
    app.update, app.icon, app.updating = None, None, threading.Lock()
    app.installed, app.asked, app.answer = [], [], True

    def ask(text, question=False):
        app.asked.append(text)
        return question and app.answer

    monkeypatch.setattr(desktop, "ask", ask)
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop, "UPDATE_STATUS", tmp_path / "status.json")
    monkeypatch.setattr(desktop, "_base_python", lambda: "python")
    monkeypatch.setattr(desktop, "check_no_terminals", lambda: None)
    monkeypatch.setattr(desktop.httpx, "post", lambda *_a, **_k: None)
    monkeypatch.setattr(app, "_install", app.installed.append, raising=False)
    monkeypatch.setattr(update_check, "check_disabled", lambda: False)
    monkeypatch.setattr(
        update_check, "available_update", lambda _root, force=False: RELEASE
    )
    monkeypatch.setattr(updater, "preflight", lambda _root, _sha: None)
    monkeypatch.setattr(updater, "has_commit", lambda _root, _sha: False)
    return app


def _blocked(_root, _sha):
    raise updater.UpdateError("You have changed files")


def test_installs_only_after_a_yes(app):
    app.check_updates()
    assert app.installed == [RELEASE]
    assert RELEASE.url in app.asked[0]


def test_a_no_changes_nothing(app):
    app.answer = False
    app.check_updates()
    assert app.installed == []
    assert app.update == RELEASE  # still offered in the menu


def test_a_blocked_update_is_explained_and_nothing_stops(app, monkeypatch):
    monkeypatch.setattr(updater, "preflight", _blocked)
    app.check_updates()
    assert app.installed == []
    assert "You have changed files" in app.asked[0]


def test_up_to_date_and_offline_say_so(app, monkeypatch):
    monkeypatch.setattr(update_check, "available_update", lambda *_a, **_k: None)
    monkeypatch.setattr(update_check, "installed_version", lambda _root: "1.1.0")
    app.check_updates()
    assert app.asked[-1] == "Ultron is up to date (v1.1.0)."

    def offline(*_a, **_k):
        raise OSError("offline")

    monkeypatch.setattr(update_check, "available_update", offline)
    app.check_updates()
    assert "Couldn't reach GitHub" in app.asked[-1]
    assert not app.updating.locked()


def test_automatic_install_is_off_by_default(app):
    app._auto_update()
    assert app.installed == []


def test_automatic_install_when_turned_on(app):
    app.s["auto_install_updates"] = True
    app._auto_update()
    assert app.installed == [RELEASE]
    assert app.asked == []


def test_linux_says_what_to_run_and_installs_nothing(app, monkeypatch):
    """There is no message box to ask with, and the helper is made for Windows."""
    monkeypatch.setattr(desktop, "IS_WIN", False)
    said = []
    monkeypatch.setattr(app, "notify", said.append, raising=False)
    app.s["auto_install_updates"] = True
    app._auto_update()
    app.check_updates()
    assert app.installed == [] and app.asked == []
    assert "v1.2.0 is out" in said[-1] and "ultron self-update" in said[-1]


@pytest.mark.parametrize("why", ["opted out", "blocked", "failed before"])
def test_automatic_install_holds_back(app, monkeypatch, why):
    app.s["auto_install_updates"] = True
    if why == "opted out":
        monkeypatch.setattr(update_check, "check_disabled", lambda: True)
    elif why == "blocked":
        monkeypatch.setattr(updater, "preflight", _blocked)
    else:  # or a broken release would be tried at every start
        updater.write_status(desktop.UPDATE_STATUS, ok=False, version="1.2.0")
    app._auto_update()
    assert app.installed == []


def test_helper_gets_no_api_keys_and_runs_outside_the_venv(monkeypatch):
    started = {}

    def popen(cmd, **kwargs):
        started.update(cmd=cmd, **kwargs)

    monkeypatch.setattr(desktop.subprocess, "Popen", popen)
    monkeypatch.setattr(desktop, "_base_python", lambda: "/base/python")
    monkeypatch.setattr(desktop, "_KEY_NAMES", {"NVIDIA_API_KEY"})
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-secret")
    desktop.start_updater(RELEASE)
    assert started["cmd"][:3] == ["/base/python", "-I", updater.__file__]
    assert started["cmd"][started["cmd"].index("--sha") + 1] == RELEASE.sha
    assert "NVIDIA_API_KEY" not in started["env"]
    assert "PATH" in started["env"]


def test_helper_runs_on_the_standard_library_alone():
    code = f"import runpy; runpy.run_path({updater.__file__!r})"
    subprocess.run([desktop.sys.executable, "-I", "-S", "-c", code], check=True)


def test_hud_hears_about_the_release():
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from ultron.server import ultron_brain

    server = fastapi.FastAPI()
    server.include_router(ultron_brain.ultron_router)
    client = TestClient(server, base_url="http://127.0.0.1")

    def told():
        return client.get("/v1/ultron/events").json()["update"]

    assert told() is None
    client.post("/v1/ultron/update", json={"version": "1.2.0"})
    assert told() == {"version": "1.2.0", "url": RELEASE.url}
    bad = client.post("/v1/ultron/update", json={"version": "1.2.0/../../evil"})
    assert bad.status_code == 422
    client.post("/v1/ultron/update", json={"version": ""})
    assert told() is None
