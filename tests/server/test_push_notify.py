"""Free Web Push notifications to the paired phone."""

from __future__ import annotations

import base64

import pytest

from ultron.server import push_notify
from ultron.server.ultron_safety import _lock, db


@pytest.fixture(autouse=True)
def _clean_push_state():
    with _lock, db() as con:
        con.execute("DELETE FROM push_subscriptions")
    with push_notify._POLL_LOCK:
        push_notify._PHONE_POLL.update(at=0.0, visible=False)
    yield


_SUB = {
    "endpoint": "https://push.example.test/v1/abc",
    "keys": {"p256dh": "p256dh-value", "auth": "auth-value"},
}


def test_public_key_is_a_p256_point():
    key = push_notify.public_key()
    raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    assert len(raw) == 65
    assert raw[0] == 4


def test_subscribe_and_validate():
    assert push_notify.subscribe(_SUB, "Phone Browser") == 1
    subs = push_notify.subscriptions()
    assert subs[0]["endpoint"] == _SUB["endpoint"]
    assert subs[0]["keys"] == _SUB["keys"]
    # Re-subscribing the same endpoint updates it, never duplicates it.
    assert push_notify.subscribe(_SUB, "Phone Browser 2") == 1
    assert push_notify.subscription_count() == 1
    with pytest.raises(ValueError):
        push_notify.subscribe({"endpoint": "http://insecure", "keys": _SUB["keys"]})
    with pytest.raises(ValueError):
        push_notify.subscribe({"endpoint": _SUB["endpoint"], "keys": {}})


def test_unsubscribe_one_and_all():
    push_notify.subscribe(_SUB)
    other = {**_SUB, "endpoint": "https://push.example.test/v1/def"}
    push_notify.subscribe(other)
    assert push_notify.unsubscribe(_SUB["endpoint"]) == 1
    assert push_notify.subscription_count() == 1
    assert push_notify.unsubscribe(all_devices=True) == 1
    assert push_notify.subscription_count() == 0


def test_notification_is_delivered_and_titled(monkeypatch):
    push_notify.subscribe(_SUB)
    calls = []
    monkeypatch.setattr(
        push_notify, "_send_finished", lambda *a, **k: calls.append((a, k))
    )

    # Even a recent visible poll must not suppress delivery: phone timers stop
    # on lock, so the last poll is often stale by the time the reply finishes.
    push_notify.note_phone_poll(visible=True)
    assert push_notify.phone_recently_active()
    assert push_notify.notify_phone_done("All done") is True
    assert calls[0][0][0] == "Ultron finished"

    # Waiting for an approval gets a different, attention-grabbing title.
    assert push_notify.notify_phone_done(
        "Approve sending this email?", needs_attention=True
    )
    assert calls[1][0][0] == "Ultron needs your approval"


def test_visibility_state_tracks_foreground():
    push_notify.note_phone_poll(visible=True)
    assert push_notify.phone_recently_active()
    push_notify.note_phone_poll(visible=False)
    assert not push_notify.phone_recently_active()


def test_send_uses_a_valid_vapid_subject(monkeypatch):
    push_notify.subscribe(_SUB)
    seen = {}

    def fake(subscription_info, data, **kwargs):
        seen.update(kwargs)
        return "ok"

    monkeypatch.setattr("pywebpush.webpush", fake)
    result = push_notify.send("Ultron", "Done")
    assert result == {
        "sent": 1,
        "failed": 0,
        "removed": 0,
        "subscriptions": 1,
    }
    assert seen["vapid_claims"]["sub"] == "mailto:ultron@openultron.com"


def test_generic_notify_pushes_and_truncates(monkeypatch):
    push_notify.subscribe(_SUB)
    calls = []
    monkeypatch.setattr(
        push_notify, "_send_finished", lambda *a, **k: calls.append((a, k))
    )
    long_text = "word " * 80
    started = push_notify.notify("Ultron reminder", long_text, tag="ultron-reminder")
    assert started is True
    title, body = calls[0][0]
    assert title == "Ultron reminder"
    assert len(body) <= 200
    assert calls[0][1]["tag"] == "ultron-reminder"


def test_fired_reminder_pushes_the_phone(monkeypatch):
    from ultron.server import assistant_tools

    events, pushed = [], []
    monkeypatch.setattr(
        assistant_tools, "push_event", lambda k, t: events.append((k, t))
    )
    monkeypatch.setattr(assistant_tools, "_telegram", lambda _t: None)
    monkeypatch.setattr(push_notify, "notify", lambda *a, **k: pushed.append((a, k)))
    assistant_tools._fire_reminder("call the dentist")
    assert events == [("reminder", "Reminder: call the dentist")]
    assert pushed[0][0] == ("Ultron reminder", "call the dentist")


def test_morning_brief_pushes_the_phone(monkeypatch):
    from ultron.server import assistant_tools

    events, pushed = [], []
    monkeypatch.setattr(
        assistant_tools, "push_event", lambda k, t: events.append((k, t))
    )
    monkeypatch.setattr(assistant_tools, "_telegram", lambda _t: None)
    monkeypatch.setattr(push_notify, "notify", lambda *a, **k: pushed.append((a, k)))
    assistant_tools._fire_brief("Good morning: 12 C, 2 meetings.")
    assert events == [("brief", "Good morning: 12 C, 2 meetings.")]
    assert pushed[0][0][0] == "Ultron morning brief"
    assert pushed[0][1]["tag"] == "ultron-brief"


def test_no_subscription_means_no_push(monkeypatch):
    monkeypatch.setattr(push_notify, "_send_finished", lambda *a, **k: None)
    assert push_notify.notify_phone_done("All done") is False


def test_last_push_records_the_result(monkeypatch):
    monkeypatch.setattr(
        push_notify,
        "send",
        lambda *a, **k: {"sent": 1, "failed": 0, "removed": 0, "subscriptions": 1},
    )
    push_notify._send_finished("Ultron reminder", "stretch", tag="ultron-reminder")
    last = push_notify.last_push()
    assert last["title"] == "Ultron reminder"
    assert last["tag"] == "ultron-reminder"
    assert (last["sent"], last["failed"]) == (1, 0)


def test_phone_request_checks_pairing_key(monkeypatch):
    class Req:
        headers = {}

    from ultron import phone_link

    monkeypatch.setattr(phone_link, "verify", lambda value: value == "key")
    Req.headers = {"x-ultron-phone": "key"}
    assert push_notify.is_phone_request(Req())
    Req.headers = {}
    assert not push_notify.is_phone_request(Req())
