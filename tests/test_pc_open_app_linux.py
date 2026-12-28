"""Ultron opens installed apps by name on Linux, from their .desktop files. It used to
look in the Windows Start Menu only, so "open Firefox" found nothing there."""

import subprocess
import sys
from pathlib import Path

import pytest

from ultron.server import pc_control

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Linux paths and links need a POSIX system"
)


@pytest.fixture
def linux(monkeypatch, tmp_path):
    """Pretend to be a KDE desktop. Returns (add an app, what was launched)."""
    monkeypatch.setattr(pc_control, "_MAC", False)
    monkeypatch.setattr(pc_control, "_LINUX", True)
    monkeypatch.setattr(pc_control, "_running", lambda app: None)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "user"))
    monkeypatch.setenv("XDG_DATA_DIRS", f"{tmp_path / 'system'}:{tmp_path / 'none'}")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")

    def add(file, name, extra="", where="system"):
        path = tmp_path / where / "applications" / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"# a comment\n[Desktop Entry]\nType=Application\nName[cs]=Jiné\n"
            f"Name={name}\nExec=true\n{extra}\n"
            "[Desktop Action new]\nName=New Window\nNoDisplay=true\n",
            encoding="utf-8",
        )
        return path

    launched = []
    monkeypatch.setattr(
        pc_control.subprocess, "run", lambda cmd, **kw: launched.append(cmd)
    )
    return add, launched


def _open(name):
    return pc_control.run("open_app", {"name": name}, f"open {name}")


def test_launches_the_installed_app(linux):
    add, launched = linux
    firefox = add("org.mozilla.firefox.desktop", "Firefox")

    assert _open("Firefox") == "Opened Firefox."
    assert launched == [["gio", "launch", str(firefox)]]


@pytest.mark.parametrize(
    ("said", "opened"),
    [
        ("Chrome", "Google Chrome"),  # not the Windows target of the same name
        ("the Edge browser", "Microsoft Edge"),
        ("Calculator", "KCalc"),  # by kind
        ("terminal", "Konsole"),
        ("Settings", "System Settings"),  # not the shorter "Print Settings"
        ("VS Code", "Code - OSS"),  # not the shorter "My Code"
        ("Notepad++", "Notepad++"),
    ],
)
def test_finds_apps_by_the_name_people_say(linux, said, opened):
    add, launched = linux
    add("google-chrome.desktop", "Google Chrome", "GenericName=Web Browser")
    add("microsoft-edge.desktop", "Microsoft Edge", "GenericName=Web Browser")
    add("org.kde.kcalc.desktop", "KCalc", "GenericName=Scientific Calculator")
    add("org.kde.konsole.desktop", "Konsole", "GenericName=Terminal")
    add("print.desktop", "Print Settings")
    add("systemsettings.desktop", "System Settings")
    add("code-oss.desktop", "Code - OSS")
    add("my-code.desktop", "My Code")
    add("notepadpp.desktop", "Notepad++")

    assert _open(said) == f"Opened {opened}."
    assert len(launched) == 1


@pytest.mark.parametrize("said", ["Word", "Zork", "New Window", "Jiné", ""])
def test_does_not_open_something_else(linux, said):
    add, launched = linux
    add("keepass.desktop", "KeePass", "GenericName=Password Manager")

    assert _open(said).startswith("I couldn't find an app called")
    assert launched == []


@pytest.mark.parametrize(
    ("extra", "shown"),
    [
        ("NoDisplay=true", False),
        ("Hidden = true", False),
        ("Type=Link", False),
        ("OnlyShowIn=GNOME;Unity;", False),
        ("OnlyShowIn=GNOME;KDE;", True),
        ("NotShowIn=KDE;", False),
        ("NotShowIn=GNOME;", True),
        ("NoDisplay=false", True),
    ],
)
def test_only_apps_from_the_desktop_menu(linux, extra, shown):
    add, _launched = linux
    add("app.desktop", "App One", extra)

    assert ("app one" in pc_control._start_menu_shortcuts()) is shown


def test_the_users_own_file_replaces_the_systems(linux):
    add, _launched = linux
    add("vlc.desktop", "VLC")
    add("kde/kate.desktop", "Kate")
    mine = add("vlc.desktop", "VLC", where="user")
    add("kde-kate.desktop", "Kate", "Hidden=true", where="user")  # the same app id

    assert pc_control._start_menu_shortcuts() == {"vlc": mine}


def test_a_leftover_link_does_not_hide_the_other_apps(linux):
    add, _launched = linux
    path = add("vlc.desktop", "VLC")
    path.with_name("gone.desktop").symlink_to(path.with_name("missing"))

    assert pc_control._start_menu_shortcuts() == {"vlc": path}


def test_files_opens_the_default_file_manager(linux, monkeypatch):
    opened = []
    monkeypatch.setattr(pc_control, "open_path", opened.append)

    assert _open("File Explorer") == "Opened File Explorer."
    assert opened == [str(Path.home())]


def test_a_failed_launch_is_not_reported_as_opened(linux, monkeypatch):
    add, _launched = linux
    add("broken.desktop", "Broken")

    def fail(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(pc_control.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        _open("Broken")


def test_relative_data_dirs_are_ignored(linux, monkeypatch):
    monkeypatch.setenv("XDG_DATA_DIRS", ":relative:/abs")

    assert pc_control._desktop_dirs()[1:] == [Path("/abs/applications")]
