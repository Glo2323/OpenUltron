"""Phone link: only the paired phone gets in from off the PC; shared history."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron import phone_link

LOCAL = {"origin": "http://localhost:5173", "host": "localhost"}
PHONE = {"origin": "http://tauri.localhost", "host": "pc.tail1234.ts.net"}
# Installable web app opened over Tailscale HTTPS. Tailscale Serve may preserve
# the tailnet Host or relay with a local Host plus forwarding headers.
PHONE_WEB = {
    "origin": "https://pc.tail1234.ts.net",
    "host": "pc.tail1234.ts.net",
    "x-forwarded-for": "100.64.0.7",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from ultron.server import ultron_brain

    monkeypatch.setattr(phone_link, "KEY", tmp_path / "phone.key")
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(ultron_brain, "_tailnet_address", lambda: None)
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)

    @app.get("/")
    def pwa_shell():
        return {"shell": True}

    @app.get("/assets/app.js")
    def pwa_asset():
        return {"asset": True}

    @app.get("/v1/models")  # stands in for the wider desktop API
    def models():
        return {"ok": True}

    @app.post("/v1/chat/completions")
    def chat():
        return {"ok": True}

    @app.post("/v1/speech/transcribe")
    def transcribe():
        return {"ok": True}

    @app.post("/v1/private")
    def private():
        return {"ok": True}

    @app.get("/{full_path:path}")
    def shell_file(full_path: str):
        return {"file": full_path}

    app.add_middleware(phone_link.guard_middleware)
    return TestClient(app)


def test_phone_gets_only_shell_without_key(client):
    # The installable web app must load its static shell so it can ask for the key.
    assert client.get("/", headers=PHONE).status_code == 200
    assert client.get("/assets/app.js", headers=PHONE).status_code == 200
    for path in (
        "/ultron",
        "/index.html",  # the service worker precaches this without a key
        "/manifest.webmanifest",
        "/sw.js",
        "/registerSW.js",
        "/workbox-abc123.js",
        "/pwa-192x192.png",
        "/apple-touch-icon.png",
        "/sentinel/index.html",
    ):
        assert client.get(path, headers=PHONE).status_code == 200, path
    # No API is public, including before pairing.
    for headers in (
        PHONE,
        {**LOCAL, "x-forwarded-for": "100.64.0.7"},  # tailscale serve relay
    ):
        assert client.get("/v1/ultron/history", headers=headers).status_code == 403
        assert client.get("/v1/models", headers=headers).status_code == 403
    # The phone cannot pair itself; only this PC can.
    assert client.post("/v1/ultron/phone", headers=PHONE).status_code == 403
    assert client.post("/", headers=PHONE).status_code == 403


def test_phone_key_is_scoped_to_ultron_routes(client):
    paired = client.post("/v1/ultron/phone", headers=LOCAL).json()
    assert paired["port"] > 0
    assert paired["serve_command"].endswith(str(paired["port"]))
    good = {**PHONE, "x-ultron-phone": paired["key"]}

    # Assistant, speech and plain chat work through the phone.
    assert client.get("/v1/ultron/history", headers=good).status_code == 200
    assert client.post("/v1/chat/completions", headers=good).status_code == 200
    assert client.post("/v1/speech/transcribe", headers=good).status_code == 200

    # The rest of the desktop API stays PC-only, even with a valid key.
    for path in ("/v1/models", "/v1/private"):
        assert client.get(path, headers=good).status_code == 403
        assert client.post(path, headers=good).status_code == 403
    wrong = {**PHONE, "x-ultron-phone": "x"}
    assert client.get("/v1/ultron/history", headers=wrong).status_code == 403
    # Still can't pair or unpair from the phone, even with the key.
    assert client.delete("/v1/ultron/phone", headers=good).status_code == 403

    client.delete("/v1/ultron/phone", headers=LOCAL)
    # Unpairing locks the phone out of every API, while the shell still installs.
    assert client.get("/v1/ultron/history", headers=good).status_code == 403
    assert client.get("/", headers=PHONE).status_code == 200


def test_web_app_origin_is_allowed_only_with_the_paired_key(client):
    from ultron.server import pilot_mode

    key = client.post("/v1/ultron/phone", headers=LOCAL).json()["key"]
    good = {**PHONE_WEB, "x-ultron-phone": key}
    # Same-origin POSTs from the Tailscale HTTPS PWA carry a tailnet Origin.
    assert client.post("/v1/ultron/pilot/stop", headers=good).status_code == 200
    relayed = {
        **LOCAL,
        "origin": "https://pc.tail1234.ts.net",
        "x-forwarded-for": "100.64.0.7",
    }
    assert client.get(
        "/v1/ultron/history", headers={**relayed, "x-ultron-phone": key}
    ).status_code == 200
    # Without the paired phone key, a foreign or tailnet Origin stays blocked.
    assert client.post("/v1/ultron/pilot/stop", headers=PHONE_WEB).status_code == 403
    assert client.post(
        "/v1/ultron/pilot/stop", headers={**LOCAL, "origin": "https://evil.example"}
    ).status_code == 403
    assert pilot_mode.STATE["on"] is False


def test_paired_phone_works_when_local_api_key_is_configured(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ultron.server import ultron_brain
    from ultron.server.auth_middleware import AuthMiddleware

    monkeypatch.setattr(phone_link, "KEY", tmp_path / "phone.key")
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    app.add_middleware(AuthMiddleware, api_key="oj_sk_test")
    app.add_middleware(phone_link.guard_middleware)
    c = TestClient(app)

    local = {**LOCAL, "Authorization": "Bearer oj_sk_test"}
    key = c.post("/v1/ultron/phone", headers=local).json()["key"]
    good = {**PHONE_WEB, "x-ultron-phone": key}
    # Phone key authorizes scoped Ultron routes instead of the PC API key.
    assert c.get("/v1/ultron/history", headers=good).status_code == 200
    # Local callers still need the desktop API key, even with a phone key.
    assert c.get("/v1/ultron/history", headers=LOCAL).status_code == 401
    assert c.get("/v1/ultron/phone", headers=good).status_code == 200
    no_phone_key = {**PHONE_WEB, "Authorization": "Bearer oj_sk_test"}
    assert c.get("/v1/ultron/history", headers=no_phone_key).status_code == 403


def test_history_dedups_by_id(client):
    e = [
        {"id": "a1", "role": "user", "text": "hi", "from": "phone", "ts": 1},
        {"id": "a2", "role": "ultron", "text": "Hello sir.", "from": "phone", "ts": 2},
        {"id": "bad", "role": "system", "text": "nope"},
    ]

    def add():
        r = client.post("/v1/ultron/history", json={"entries": e}, headers=LOCAL)
        return r.json()["added"]

    assert add() == 2
    assert add() == 0  # same ids again: nothing stored twice
    got = client.get("/v1/ultron/history", headers=LOCAL).json()["entries"]
    assert [x["text"] for x in got] == ["hi", "Hello sir."]
    assert got[0]["from"] == "phone"


def test_paired_phone_can_stop_pilot(client, monkeypatch):
    from ultron.server import pilot_mode, ultron_brain

    class StopSwitch:
        why = ""

    stop = StopSwitch()
    pilot_mode.set_on(True)
    ultron_brain._DRAFTS["phone-test"] = {"kind": "pc", "say": "Delete it?"}
    monkeypatch.setattr(pilot_mode, "_ACTIVE_STOP", stop)
    try:
        key = client.post("/v1/ultron/phone", headers=LOCAL).json()["key"]
        good = {**PHONE, "x-ultron-phone": key}
        # Unpaired or relayed requests cannot stop anything.
        assert client.post("/v1/ultron/pilot/stop", headers=PHONE).status_code == 403
        relay = {**LOCAL, "x-forwarded-for": "100.64.0.7"}
        assert client.post("/v1/ultron/pilot/stop", headers=relay).status_code == 403

        r = client.post("/v1/ultron/pilot/stop", headers=good)
        assert r.status_code == 200
        assert r.json()["on"] is False
        assert stop.why == "Stopped from your phone."
        assert pilot_mode.STATE["on"] is False
        assert ultron_brain._DRAFTS == {}
    finally:
        ultron_brain._DRAFTS.clear()
        pilot_mode.set_on(False)
        monkeypatch.setattr(pilot_mode, "_ACTIVE_STOP", None)
