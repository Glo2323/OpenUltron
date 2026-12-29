"""Ultron closes apps on Linux by the names it opens them by, and never the desktop."""

import sys
from types import SimpleNamespace

import pytest

from ultron.server import pc_control

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Linux paths need a POSIX system"
)

# Name, kind, command, extra lines
APPS = [
    ("KCalc", "Scientific Calculator", "kcalc", ""),
    ("Konsole", "Terminal", "/usr/bin/konsole", ""),
    ("Dolphin", "File Manager", "dolphin %u", ""),
    ("System Settings", "", "systemsettings", ""),
    ("Google Chrome", "Web Browser", "/usr/bin/google-chrome-stable %U", ""),
    ("Firefox", "Web Browser", "env MOZ_X=1 /usr/lib/firefox/firefox %u", ""),
    ("Loupe", "", "/usr/bin/flatpak run --command=loupe org.gnome.Loupe @@u %U @@", ""),
    ("My Tool", "", '"/opt/My Tool/mytool" --x', ""),
    ("Script Thing", "", "python3 /opt/thing.py", ""),
    ("Bad Quotes", "", '"/opt/bad', ""),
    ("Xwayland Bridge", "", "xwaylandbridge", ""),
    ("Plasma", "", "plasmashell", "NoDisplay=true"),
]
DESKTOP = ["plasmashell", "kwin_wayland", "systemd", "Xwayland", "xsettingsd", ""]
RUNNERS = ["python3", "python3.12", "bash", "flatpak", "node", "env"]
RUNNING = "kcalc konsole dolphin systemsettings chrome firefox loupe mytool".split()


@pytest.fixture
def linux(monkeypatch, tmp_path):
    """Pretend to be a KDE desktop with APPS installed and all of the above running."""
    monkeypatch.setattr(pc_control, "_MAC", False)
    monkeypatch.setattr(pc_control, "_LINUX", True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    (tmp_path / "applications").mkdir()
    for i, (name, kind, command, extra) in enumerate(APPS):
        (tmp_path / "applications" / f"{i}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={name}\n"
            f"GenericName={kind}\nExec={command}\n{extra}\n"
        )
    me = pc_control.psutil.Process().username()
    procs = [
        SimpleNamespace(info={"name": name, "username": user})
        for user in (me, "someone-else")
        for name in RUNNING + DESKTOP + RUNNERS
    ]
    monkeypatch.setattr(pc_control.psutil, "process_iter", lambda attrs: procs)
    return me


def _found(name):
    return [(p.info["name"], p.info["username"]) for p in _match(name)]


def _match(name):
    return pc_control._match_processes(name)


@pytest.mark.parametrize(
    ("said", "exe"),
    [
        ("Calculator", "kcalc"),
        ("KCalc", "kcalc"),
        ("Terminal", "konsole"),
        ("Files", "dolphin"),
        ("Settings", "systemsettings"),
        ("Chrome", "chrome"),
        ("Google Chrome", "chrome"),
        ("Firefox", "firefox"),
        ("Loupe", "loupe"),
        ("My Tool", "mytool"),
    ],
)
def test_finds_the_users_own_running_app(linux, said, exe):
    assert _found(said) == [(exe, linux)]


@pytest.mark.parametrize(
    "said",
    ["Plasma", "Xwayland", "Script Thing", "Bad Quotes", "Zork", ""]
    + DESKTOP
    + RUNNERS,
)
def test_never_closes_the_desktop_or_ultron_itself(linux, said):
    assert _found(said) == []


def test_closing_still_needs_a_yes(linux):
    out = pc_control.run("close_app", {"name": "Calculator"}, "close the calculator")

    assert out["action"] == "close_app" and "close kcalc (1 process)" in out["confirm"]
