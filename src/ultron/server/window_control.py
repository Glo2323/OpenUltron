"""List, switch, minimise, maximise, restore and close the user's windows.

Closing asks the window to close, like clicking its X: the app can still say
"save your changes?". Nothing is ended by force here.
"""

from __future__ import annotations

import sys
import time
from typing import Any, NamedTuple

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "windows",
            "description": (
                "The user's open windows. action=list says what is open and which is "
                "in front; switch, minimize, maximize, restore or close one of them "
                "by app name or title. close lets the app ask to save first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list", "switch", "minimize", "maximize", "restore", "close",
                        ],
                    },
                    "window": {
                        "type": "string",
                        "description": "App name or part of the title.",
                    },
                },
                "required": ["action"],
            },
        },
    }
]  # fmt: skip
NAMES = {"windows"}
_SHOW = {"minimize": 6, "maximize": 3, "restore": 9}
_WM_CLOSE = 0x0010


class Window(NamedTuple):
    hwnd: int
    app: str
    title: str
    front: bool
    minimized: bool


class Win32:
    """The few Windows calls this needs. Tests put their own in its place."""

    def windows(self) -> list[Window]:
        import ctypes
        import ctypes.wintypes as w

        import psutil

        from ultron.server.desktop_control import _ours

        user32 = ctypes.windll.user32
        front = user32.GetForegroundWindow()
        found: list[Window] = []

        @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        def each(hwnd: int, _lp: int) -> bool:
            length = user32.GetWindowTextLengthW(hwnd)
            if (
                not length
                or not user32.IsWindowVisible(hwnd)
                or user32.GetWindowLongW(hwnd, -20) & 0x80  # a tool window
                or _ours(hwnd)
            ):
                return True
            cloaked = w.DWORD()  # store apps leave invisible windows behind
            ctypes.windll.dwmapi.DwmGetWindowAttribute(
                w.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            )
            if cloaked.value:
                return True
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            pid = w.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                app = psutil.Process(pid.value).name().removesuffix(".exe")
            except psutil.Error:
                app = ""
            if title.value != "Program Manager":  # the desktop itself
                found.append(
                    Window(
                        hwnd,
                        app,
                        title.value,
                        hwnd == front,
                        bool(user32.IsIconic(hwnd)),
                    )
                )
            return True

        user32.EnumWindows(each, 0)
        return found

    def show(self, hwnd: int, how: int) -> None:
        import ctypes

        ctypes.windll.user32.ShowWindow(hwnd, how)

    def focus(self, hwnd: int) -> bool:
        from ultron.server.desktop_control import focus

        return focus(hwnd)

    def close(self, hwnd: int) -> None:
        import ctypes

        ctypes.windll.user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)


API: Any = Win32()


def _find(words: str) -> Window | str:
    """The window the user means, or what to say when that isn't clear."""
    want = words.lower().strip().removesuffix(".exe")
    if not want:
        return "Which window? Give the app's name or part of the title."
    windows = API.windows()
    names = {want, _aliases().get(want, want)}
    for test in (
        lambda x: x.app.lower() in names,
        lambda x: x.title.lower() == want,
        lambda x: want in x.title.lower() or want in x.app.lower(),
    ):
        hits = [x for x in windows if test(x)]
        if hits:
            return hits[0]  # the topmost one
    return f"No open window matches “{words}”."


def _aliases() -> dict[str, str]:
    try:
        from ultron.server.desktop_control import _APPS

        return _APPS
    except (ImportError, AttributeError):  # not on Windows
        return {}


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if sys.platform != "win32" and isinstance(API, Win32):
        return "Window control only works on Windows."
    action = str(args.get("action") or "list").lower()
    if action == "list":
        found = API.windows()
        if not found:
            return "No windows are open."
        return {
            "untrusted": "window titles",
            "data": [
                {
                    "app": x.app, "title": x.title[:120], "in_front": x.front,
                    "minimized": x.minimized,
                }
                for x in found[:40]
            ],
        }  # fmt: skip
    window = _find(str(args.get("window") or ""))
    if isinstance(window, str):
        return window
    label = f"{window.app or 'the window'} (“{window.title[:80]}”)"
    if action == "switch":
        return f"{label} is in front." if API.focus(window.hwnd) else (
            f"Windows didn't let me bring {label} to the front."
        )  # fmt: skip
    if action in _SHOW:
        API.show(window.hwnd, _SHOW[action])
        time.sleep(0.2)
        now = next((x for x in API.windows() if x.hwnd == window.hwnd), None)
        if action == "minimize" and (now is None or not now.minimized):
            return f"{label} didn't minimize."
        if action != "minimize" and now is not None and now.minimized:
            return f"{label} stayed minimized."
        return f"Done: {action} {label}."
    if action == "close":
        API.close(window.hwnd)
        for _ in range(20):
            time.sleep(0.1)
            if all(x.hwnd != window.hwnd for x in API.windows()):
                return f"Closed {label}."
        return (
            f"I asked {label} to close, but it is still open. It may be asking whether "
            "to save."
        )
    return f"Unknown window action: {action}"


def execute(action: str, args: dict[str, Any]) -> str:
    return "Unknown action."
