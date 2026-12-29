"""Phone notifications: optional, private, and never while the app is on screen."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron import phone_link  # noqa: E402
from ultron.server import assistant_tools, push_notify, ultron_brain  # noqa: E402
from ultron.server.ultron_safety import _lock, db  # noqa: E402

SUB = {
    "endpoint": "https://push.example.test/abc",
    "keys": {"p256dh": "key", "auth": "auth"},
}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    with _lock, db() as con:
        con.execute("DELETE FROM push_subscriptions")
    push_notify.show_text(False)
    push_notify._APP.update(at=0.0, visible=False)
    push_notify._NOTES.clear()
    monkeypatch.setattr(push_notify, "_WAIT_S", 0.3)


@pytest.fixture
def sent(monkeypatch):
    out: list[tuple[str, str]] = []
    monkeypatch.setattr(push_notify, "send", lambda t, b, tag: out.append((t, b)))
    push_notify.subscribe(SUB)
    return out


@pytest.fixture
def phone(tmp_path, monkeypatch):
    monkeypatch.setattr(phone_link, "KEY", tmp_path / "phone.key")
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    app.add_middleware(phone_link.guard_middleware)
    client = TestClient(app, base_url="https://pc.tail1234.ts.net")
    client.headers["x-ultron-phone"] = phone_link.pair()
    return client


def _settle() -> None:
    for t in threading.enumerate():
        if t.name == "ultron-push":
            t.join(5)


# -- the lock screen --------------------------------------------------------------


def test_the_answer_stays_off_the_lock_screen_by_default(sent):
    push_notify.turn_ended("done", "Your salary is 100.")
    push_notify.turn_ended("done", "Send this to Ana?", approval=True)
    push_notify.turn_ended("failed", "Let me see.")
    push_notify.turn_ended("stopped", "Let me")  # you did that yourself
    push_notify.notify("Ultron reminder", "see the doctor", "r")
    _settle()
    assert sorted(t for t, _ in sent) == [
        "Ultron couldn’t finish",
        "Ultron finished",
        "Ultron needs your approval",
        "Ultron reminder",
    ]
    assert {body for _, body in sent} == {"Open Ultron to see it."}


def test_the_text_is_shown_once_the_owner_asks_for_it(sent, phone):
    assert phone.get("/v1/ultron/push").json()["show_text"] is False
    said = phone.post("/v1/ultron/push", json={"show_text": True}).json()
    assert said["show_text"] is True
    push_notify.turn_ended("done", "It is 20 degrees.")
    _settle()
    assert sent == [("Ultron finished", "It is 20 degrees.")]
    # Anything but a plain true is off.
    said = phone.post("/v1/ultron/push", json={"show_text": "yes"}).json()
    assert said["show_text"] is False


# -- the app on screen --------------------------------------------------------------


def test_nothing_is_pushed_while_the_app_is_on_screen(sent, phone):
    phone.get("/v1/ultron/events?visible=1")
    push_notify.turn_ended("done", "Hi.")
    push_notify.notify("Ultron reminder", "tea", "r", note="Reminder: tea")
    time.sleep(0.05)
    assert phone.get("/v1/ultron/events?visible=1").json()["notes"] == []
    _settle()
    assert sent == []
    # The reminder is shown in the app instead, once.
    assert phone.get("/v1/ultron/events?visible=1").json()["notes"] == ["Reminder: tea"]
    assert phone.get("/v1/ultron/events?visible=1").json()["notes"] == []


def test_it_is_pushed_when_the_phone_was_locked_without_a_word(sent, phone):
    phone.get("/v1/ultron/events?visible=1")
    push_notify.turn_ended("done", "Hi.")  # and no poll after this
    _settle()
    assert len(sent) == 1


def test_it_is_pushed_at_once_when_the_app_leaves_the_screen(sent, phone, monkeypatch):
    monkeypatch.setattr(push_notify, "_WAIT_S", 30)
    phone.get("/v1/ultron/events?visible=1")
    push_notify.turn_ended("done", "Hi.")
    phone.get("/v1/ultron/events?visible=0")
    _settle()
    assert len(sent) == 1


def test_only_the_paired_web_app_counts_as_on_screen(phone):
    phone.get("/v1/ultron/events")  # the Android app says nothing about it
    assert push_notify._APP["visible"] is False
    del phone.headers["x-ultron-phone"]
    local = {"host": "localhost"}
    assert (
        phone.get("/v1/ultron/events?visible=1", headers=local).status_code == 200
    )  # the PC's own window
    assert push_notify._APP["visible"] is False


# -- optional packages --------------------------------------------------------------


def test_ultron_starts_and_pushes_nothing_without_the_packages():
    """In a process of its own, where importing them fails."""
    code = """
import sys
for name in ("pywebpush", "py_vapid", "cryptography"):
    sys.modules[name] = None
from ultron.server import push_notify, ultron_brain
assert push_notify.notify("a", "b", "c") is False
try:
    push_notify.public_key()
except push_notify.PushUnavailable as exc:
    assert "phone-push" in str(exc)
else:
    raise SystemExit("no error")
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_packages_are_not_loaded_before_a_phone_asks():
    code = """
import sys
from ultron.server import push_notify, ultron_brain
push_notify.notify("a", "b", "c")
print([m for m in ("pywebpush", "py_vapid") if m in sys.modules])
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.stdout.strip().endswith("[]"), done.stderr


def test_the_phone_is_told_what_to_install(phone, monkeypatch):
    monkeypatch.setitem(sys.modules, "pywebpush", None)
    r = phone.get("/v1/ultron/push/key")
    assert r.status_code == 503
    assert "--extra phone-push" in r.json()["detail"]


# -- sending ----------------------------------------------------------------------


def test_subscribe_checks_what_it_gets(phone):
    def post(sub):
        return phone.post("/v1/ultron/push", json={"subscribe": sub})

    assert post(SUB).json()["phones"] == 1
    assert post(SUB).json()["phones"] == 1  # the same phone again
    for bad in (None, {}, {**SUB, "endpoint": "http://x"}, {**SUB, "keys": {}}):
        assert post(bad).status_code == 422
    gone = phone.post("/v1/ultron/push", json={"unsubscribe": SUB["endpoint"]})
    assert gone.json()["phones"] == 0
    del phone.headers["x-ultron-phone"]
    assert post(SUB).status_code == 403


def test_public_key_is_a_p256_point(tmp_path, monkeypatch):
    pytest.importorskip("pywebpush")
    monkeypatch.setattr(push_notify, "get_config_dir", lambda: tmp_path)
    key = push_notify.public_key()
    raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    assert (len(raw), raw[0]) == (65, 4)
    assert push_notify.public_key() == key
    if sys.platform != "win32":
        assert (tmp_path / "push_vapid.pem").stat().st_mode & 0o077 == 0


def test_send_forgets_a_phone_that_is_gone(tmp_path, monkeypatch):
    pywebpush = pytest.importorskip("pywebpush")
    monkeypatch.setattr(push_notify, "get_config_dir", lambda: tmp_path)
    for name in ("ok", "gone", "busy"):
        push_notify.subscribe({**SUB, "endpoint": f"https://push.example.test/{name}"})
    seen = []

    def fake(info, data, **kwargs):
        seen.append((json.loads(data), kwargs["vapid_claims"]["sub"]))
        code = {"gone": 410, "busy": 503}.get(info["endpoint"].rsplit("/", 1)[1])
        if code:
            raise pywebpush.WebPushException(
                "no", response=SimpleNamespace(status_code=code, text="")
            )

    monkeypatch.setattr(pywebpush, "webpush", fake)
    result = push_notify.send("Ultron", "word " * 80)
    assert result == {"sent": 1, "failed": 1, "removed": 1}
    assert push_notify.count() == 2
    assert len(seen[0][0]["body"]) <= 200
    assert seen[0][1].startswith("mailto:")  # Apple refuses "localhost"
    assert push_notify.last()["sent"] == 1


# -- reminders and the morning brief ----------------------------------------------


@pytest.mark.parametrize(
    "fire, kind, said, push",
    [
        (
            lambda: assistant_tools._fire_reminder("call the dentist", 7),
            "reminder",
            "Reminder: call the dentist",
            ("Ultron reminder", "call the dentist", "ultron-reminder-7"),
        ),
        (
            lambda: assistant_tools._fire_brief("12 C, 2 meetings."),
            "brief",
            "12 C, 2 meetings.",
            ("Your morning brief", "12 C, 2 meetings.", "ultron-brief"),
        ),
    ],
)
def test_reminders_and_the_brief_reach_the_phone(monkeypatch, fire, kind, said, push):
    events, pushed = [], []
    monkeypatch.setattr(
        assistant_tools, "push_event", lambda k, t: events.append((k, t))
    )
    monkeypatch.setattr(assistant_tools, "_telegram", lambda _t: None)
    monkeypatch.setattr(
        push_notify, "notify", lambda *a, note: pushed.append((a, note))
    )
    fire()
    assert events == [(kind, said)]
    assert pushed == [(push, said)]
