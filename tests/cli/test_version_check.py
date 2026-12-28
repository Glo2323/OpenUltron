"""Tests for the CLI's "new version available" hint."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from ultron import update_check
from ultron.cli import _version_check
from ultron.cli._install_detect import InstallInfo
from ultron.cli._version_check import check_for_updates

RELEASE = update_check.Release("1.2.0", "a" * 40)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for v in ("OPENJARVIS_NO_UPDATE_CHECK", "CI"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(tmp_path / "no-config.toml"))


@pytest.mark.parametrize("command", ["ask", "doctor"])
def test_runs_for_interactive_commands(command):
    with patch.object(_version_check, "_do_check") as do:
        check_for_updates(command)
    do.assert_called_once()


def test_skips_other_commands():
    with patch.object(_version_check, "_do_check") as do:
        check_for_updates("_bootstrap")
    do.assert_not_called()


@pytest.mark.parametrize("name", ["CI", "OPENJARVIS_NO_UPDATE_CHECK"])
def test_opt_outs(monkeypatch, name):
    monkeypatch.setenv(name, "1")
    with patch.object(_version_check, "_do_check") as do:
        check_for_updates("ask")
    do.assert_not_called()


def test_a_broken_check_never_breaks_the_command():
    with patch.object(_version_check, "_do_check", side_effect=Exception("boom")):
        check_for_updates("ask")


@pytest.mark.parametrize(
    ("root", "command"),
    [(Path("/repo"), "ultron self-update"), (None, RELEASE.url)],
)
def test_hint_names_the_way_to_update(monkeypatch, capsys, root, command):
    info = InstallInfo("editable-git" if root else "pypi", "pip install x", root)
    monkeypatch.setattr("ultron.cli._install_detect.detect_install", lambda: info)
    monkeypatch.setattr(update_check, "available_update", lambda _root: RELEASE)
    monkeypatch.setattr(update_check, "installed_version", lambda _root: "1.1.0")
    check_for_updates("ask")
    err = capsys.readouterr().err
    assert "v1.1.0 → v1.2.0" in err
    assert f"Update: {command}" in err


def test_silent_when_up_to_date(monkeypatch, capsys):
    monkeypatch.setattr(update_check, "available_update", lambda _root: None)
    check_for_updates("ask")
    assert capsys.readouterr().err == ""
