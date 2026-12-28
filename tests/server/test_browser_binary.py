import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ultron.server import browser_control as bc


def _install(tmp_path, monkeypatch, relative):
    monkeypatch.setattr(bc.sys, "platform", "win32")
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(tmp_path))
    if relative:
        exe = tmp_path / relative
        exe.parent.mkdir(parents=True)
        exe.touch()
    return exe if relative else None


def test_edge_is_preferred(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, "Microsoft/Edge/Application/msedge.exe")
    assert bc._browser_binary() == {"channel": "msedge"}


def test_brave_when_edge_is_missing(tmp_path, monkeypatch):
    exe = _install(
        tmp_path, monkeypatch, "BraveSoftware/Brave-Browser/Application/brave.exe"
    )
    assert bc._browser_binary() == {"executable_path": str(exe)}


def test_nothing_installed_keeps_the_default(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, None)
    assert bc._browser_binary() == {"channel": "msedge"}


@pytest.mark.parametrize(
    ("installed", "used"),
    [
        (["google-chrome-stable"], "google-chrome-stable"),
        (["brave", "chromium"], "chromium"),
        (["brave", "chromium", "microsoft-edge-stable"], "microsoft-edge-stable"),
        ([], None),
    ],
)
def test_linux_uses_an_installed_browser(tmp_path, monkeypatch, installed, used):
    monkeypatch.setattr(bc.sys, "platform", "linux")
    paths = {name: str(tmp_path / name) for name in installed}
    monkeypatch.setattr(bc.shutil, "which", paths.get)
    want = {"executable_path": paths[used]} if used else {"channel": "msedge"}
    assert bc._browser_binary() == want


@pytest.mark.parametrize(
    ("installed", "used"),
    [
        (["firefox"], "firefox"),
        (["firefox-esr"], "firefox-esr"),
        (["firefox", "brave"], None),
    ],
)
def test_linux_uses_firefox_when_nothing_else_is_there(monkeypatch, installed, used):
    monkeypatch.setattr(bc.sys, "platform", "linux")
    monkeypatch.setattr(bc.shutil, "which", {n: n for n in installed}.get)
    got = bc._browser_binary()
    if used:
        assert got == {"channel": "moz-firefox", "executable_path": used}
    else:
        assert got == {"executable_path": "brave"}


@pytest.mark.parametrize("devtools", [False, True])
@pytest.mark.parametrize("engine", ["firefox", "chromium"])
def test_each_engine_gets_its_own_profile_and_options(
    tmp_path, monkeypatch, engine, devtools
):
    playwright = MagicMock()
    api = SimpleNamespace(
        sync_playwright=lambda: SimpleNamespace(start=lambda: playwright)
    )
    monkeypatch.setitem(sys.modules, "playwright", SimpleNamespace(sync_api=api))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    monkeypatch.setattr(bc, "PROFILE_DIR", tmp_path / "ultron-edge-profile")
    binary = {"executable_path": "x"}
    if engine == "firefox":
        binary["channel"] = "moz-firefox"
    monkeypatch.setattr(bc, "_browser_binary", lambda: binary)

    bc._Worker().call(lambda w: w._page(devtools=devtools))

    other = {"firefox": "chromium", "chromium": "firefox"}[engine]
    getattr(playwright, other).launch_persistent_context.assert_not_called()
    call = getattr(playwright, engine).launch_persistent_context.call_args
    if engine == "firefox":
        assert call.args == (str(tmp_path / "ultron-firefox-profile"),)
        assert call.kwargs["args"] == (["--devtools"] if devtools else [])
        prefs = call.kwargs["firefox_user_prefs"]
        assert prefs["browser.safebrowsing.phishing.enabled"] is True
    else:
        assert call.args == (str(tmp_path / "ultron-edge-profile"),)
        assert call.kwargs["chromium_sandbox"] is True
        assert ("--auto-open-devtools-for-tabs" in call.kwargs["args"]) is devtools


def test_reads_a_page_that_never_finishes_loading(monkeypatch):
    class PlaywrightTimeout(Exception):
        pass

    api = SimpleNamespace(TimeoutError=PlaywrightTimeout)
    monkeypatch.setitem(sys.modules, "playwright", SimpleNamespace(sync_api=api))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    page = MagicMock(url="https://example.com")
    page.wait_for_load_state.side_effect = PlaywrightTimeout
    page.inner_text.return_value = "Visible text"
    page.eval_on_selector_all.return_value = []
    page.title.return_value = "Slow page"
    worker = SimpleNamespace(call=lambda fn: fn(SimpleNamespace(_page=lambda: page)))
    monkeypatch.setattr(bc, "_w", lambda: worker)

    assert bc.run("browser_read", {}, "")["page"]["text"] == "Visible text"
    assert page.wait_for_load_state.call_args.kwargs["timeout"] == 5000
