"""read_screen looks at the monitor the user names, and only when asked."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
ImageGrab = pytest.importorskip("PIL.ImageGrab")

from PIL import Image  # noqa: E402

from ultron.server import assistant_tools  # noqa: E402

MAIN = (0, 0, 2560, 1440)
LEFT = (-1920, 0, 0, 1080)
RIGHT = (2560, 0, 4480, 1080)


@pytest.fixture
def screen(monkeypatch):
    """Fake screen grab and vision model; records what was captured and sent."""
    seen = SimpleNamespace(grabs=[], posts=0)

    def grab(*args, **kwargs):
        seen.grabs.append((args, kwargs))
        return Image.new("RGB", (8, 8))

    def post(url, **kwargs):
        seen.posts += 1
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"message": {"content": " a chart "}},
        )

    monkeypatch.setattr(ImageGrab, "grab", grab)
    monkeypatch.setattr(assistant_tools.httpx, "post", post)
    monkeypatch.setattr(assistant_tools, "_monitors", lambda: [MAIN, LEFT])
    return seen


def look(args, said="what is on my second monitor"):
    return assistant_tools.run("read_screen", args, said)


@pytest.mark.parametrize("args", [{}, {"monitor": 0}, {"monitor": None}])
def test_without_a_monitor_the_grab_is_as_before(screen, args):
    assert look(args) == {"final": "a chart"}
    assert screen.grabs == [((), {})]


@pytest.mark.parametrize("number, box", [(1, MAIN), (2, LEFT), ("2", LEFT)])
def test_the_named_monitor_is_grabbed(screen, number, box):
    assert look({"monitor": number}) == {"final": "a chart"}
    assert screen.grabs == [((), {"bbox": box, "all_screens": True})]


@pytest.mark.parametrize("number", [3, -1])
def test_an_unknown_monitor_is_named_and_nothing_is_captured(screen, number):
    assert look({"monitor": number}) == {
        "final": f"There is no monitor {number}; 2 connected."
    }
    assert screen.grabs == [] and screen.posts == 0


def test_a_monitor_argument_does_not_skip_the_privacy_check(screen, monkeypatch):
    monkeypatch.setattr(assistant_tools, "_monitors", lambda: pytest.fail("looked"))
    assert look({"monitor": 2}, said="send it").startswith("Only")
    assert screen.grabs == [] and screen.posts == 0


def test_monitor_is_an_optional_argument_of_the_tool():
    tool = next(
        t["function"]
        for t in assistant_tools.TOOLS
        if t["function"]["name"] == "read_screen"
    )
    assert tool["parameters"]["properties"]["monitor"]["type"] == "integer"
    assert "required" not in tool["parameters"]


def test_monitors_are_listed_main_first_then_left_to_right(monkeypatch):
    contexts = []

    def aware(context):
        contexts.append(getattr(context, "value", context))
        return 7

    def enum(_dc, _clip, callback, _data):
        for box in (RIGHT, LEFT, MAIN):
            assert callback(None, None, ctypes.pointer(wintypes.RECT(*box)), 0)

    user32 = SimpleNamespace(
        SetThreadDpiAwarenessContext=aware, EnumDisplayMonitors=enum
    )
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    # not there off Windows
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)

    assert assistant_tools._monitors() == [MAIN, LEFT, RIGHT]
    # per-monitor aware while listing, then back to what the thread had
    assert contexts == [ctypes.c_void_p(-4).value, 7]
