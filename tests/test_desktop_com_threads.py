"""Desktop tools run on many server threads that share one COM client (issue #304)."""

import subprocess
import sys

import pytest

pytest.importorskip("uiautomation")

# In its own process: conftest.py sets the COM mode for the other tests.
_TOOLS = """
import ctypes, threading
from ultron.server import desktop_control

def apartment():
    kind, qualifier = ctypes.c_int(-1), ctypes.c_int(-1)
    ctypes.windll.ole32.CoGetApartmentType(ctypes.byref(kind), ctypes.byref(qualifier))
    print(kind.value)

def tool():
    import uiautomation as auto  # first loaded on a thread that ends, as in the server
    with auto.UIAutomationInitializerInThread():
        apartment()
    apartment()  # still open after this thread closed COM

for _ in range(2):
    t = threading.Thread(target=tool)
    t.start()
    t.join()
"""


def test_every_thread_shares_one_apartment_that_stays_open():
    out = subprocess.run(
        [sys.executable, "-c", _TOOLS], capture_output=True, text=True, timeout=60
    )
    assert out.stdout.split() == ["1"] * 4, out.stderr  # 1 = APTTYPE_MTA


def test_the_devtools_prompt_is_answered_with_clicks(monkeypatch):
    import uiautomation as auto

    from ultron.server import browser_control
    from ultron.server import desktop_control as d

    items = [
        d._El("Remember my decision", "CheckBox", 10, 20, False),
        d._El("Open DevTools", "Button", 30, 40, False),
    ]
    clicks = []
    monkeypatch.setattr(auto, "ControlFromHandle", lambda hwnd: object())
    monkeypatch.setattr(d, "_snapshot", lambda win, fresh=False: items)
    monkeypatch.setattr(d, "click_at", lambda x, y: clicks.append((x, y)))
    browser_control._confirm_f12_prompt()
    assert clicks == [(10, 20), (30, 40)]
