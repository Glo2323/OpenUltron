"""Phone link: only the paired phone gets in from off the PC; shared history."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ultron import phone_link

LOCAL = {"origin": "http://localhost:5173", "host": "localhost"}
PHONE = {"origin": "http://tauri.localhost", "host": "pc.tail1234.ts.net"}
# The web app, opened at the PC's Tailscale address. `tailscale serve` keeps that
# Host, or relays with a local one plus forwarding headers.
WEB = {"origin": "https://pc.tail1234.ts.net", "host": "pc.tail1234.ts.net"}
RELAYED = {**WEB, "host": "localhost", "x-forwarded-for": "100.64.0.7"}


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
    @app.post("/v1/speech/transcribe")
    def for_phones():
        return {"ok": True}

    @app.get("/{path:path}")  # the web app's files
    def static(path: str):
        return {"file": path}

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
    assert paired["link"]["state"]
    good = {**PHONE, "x-ultron-phone": paired["key"]}

    # Assistant, speech and plain chat work through the phone.
    assert client.get("/v1/ultron/history", headers=good).status_code == 200
    for path in ("/v1/chat/completions", "/v1/speech/transcribe"):
        assert client.post(path, headers=good).status_code == 200
    # The rest of the desktop API stays on the PC, also with the key.
    assert client.get("/v1/models", headers=good).status_code == 403
    wrong = {**PHONE, "x-ultron-phone": "x"}
    assert client.get("/v1/ultron/history", headers=wrong).status_code == 403
    # Still can't pair or unpair from the phone, even with the key.
    assert client.delete("/v1/ultron/phone", headers=good).status_code == 403

    client.delete("/v1/ultron/phone", headers=LOCAL)
    # Unpairing locks the phone out.
    assert client.get("/v1/ultron/history", headers=good).status_code == 403


def test_only_the_web_apps_files_are_public(client):
    for path in (
        "/",
        "/ultron",
        "/index.html",
        "/assets/app.js",
        "/manifest.webmanifest",
        "/sw.js",
        "/registerSW.js",
        "/workbox-abc123.js",
        "/pwa-192x192.png",
        "/apple-touch-icon.png",
    ):
        assert client.get(path, headers=WEB).status_code == 200, path
    for path in ("/v1/models", "/docs", "/openapi.json", "/health", "/assets/../docs"):
        # Sent as written: the client would tidy "..", an attacker wouldn't.
        assert not phone_link._is_shell(
            {"type": "http", "method": "GET", "path": path}
        ), path
    for headers in (WEB, RELAYED):
        assert client.get("/v1/ultron/history", headers=headers).status_code == 403
        assert client.get("/docs", headers=headers).status_code == 403
    assert client.post("/", headers=WEB).status_code == 403


def test_every_file_the_service_worker_fetches_is_public():
    """One refused file stops the service worker, so the app can't be installed."""
    root = Path(__file__).parent.parent / "frontend" / "public"
    kinds = {".js", ".css", ".html", ".ico", ".png", ".svg"}  # as in vite.config.ts
    files = [p for p in root.rglob("*") if p.suffix in kinds]
    assert files
    for file in files:
        path = "/" + file.relative_to(root).as_posix()
        assert phone_link._is_shell({"type": "http", "method": "GET", "path": path}), (
            path
        )


def test_the_web_app_needs_its_own_address_and_the_key(client):
    key = client.post("/v1/ultron/phone", headers=LOCAL).json()["key"]

    def post(headers):
        body = {"entries": []}
        return client.post("/v1/ultron/history", json=body, headers=headers).status_code

    for headers in (WEB, RELAYED):
        assert post(headers) == 403
        assert post({**headers, "x-ultron-phone": key}) == 200
        for origin in ("https://evil.example", "http://pc.tail1234.ts.net", "null"):
            foreign = {**headers, "origin": origin, "x-ultron-phone": key}
            assert post(foreign) == 403
    # On the PC itself the key opens nothing for another site.
    assert post({**LOCAL, "origin": WEB["origin"], "x-ultron-phone": key}) == 403


def test_the_phones_key_stands_in_for_the_api_key(client):
    from ultron.server.auth_middleware import AuthMiddleware

    key = client.post("/v1/ultron/phone", headers=LOCAL).json()["key"]
    app = FastAPI()
    app.mount("/", client.app)
    app.add_middleware(AuthMiddleware, api_key="oj_sk_test")
    app.add_middleware(phone_link.guard_middleware)
    c = TestClient(app)

    def get(headers, path="/v1/ultron/history"):
        return c.get(path, headers=headers).status_code

    assert get({**WEB, "x-ultron-phone": key}) == 200
    assert get({**WEB, "Authorization": "Bearer oj_sk_test"}) == 403
    # On the PC the API key is still needed, whatever the phone's key says.
    assert get({**LOCAL, "x-ultron-phone": key}) == 401
    assert get({**LOCAL, "Authorization": "Bearer oj_sk_test"}) == 200


def test_the_web_app_can_stop_pilot(client):
    from ultron.server import pilot_mode

    key = client.post("/v1/ultron/phone", headers=LOCAL).json()["key"]
    pilot_mode.set_on(True)
    try:
        for headers in (WEB, RELAYED):
            stop = "/v1/ultron/pilot/stop"
            assert client.post(stop, headers=headers).status_code == 403
            assert pilot_mode.STATE["on"] is True
            good = {**headers, "x-ultron-phone": key}
            assert client.post(stop, headers=good).status_code == 200
            assert pilot_mode.STATE["on"] is False
            pilot_mode.set_on(True)
    finally:
        pilot_mode.set_on(False)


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


def test_ai_keys_go_only_to_the_paired_phone(client, tmp_path, monkeypatch):
    from ultron.server import cloud_router

    env = tmp_path / "cloud-keys.env"
    env.write_text(
        "NVIDIA_API_KEY=nv-1\nOPENROUTER_API_KEY=or-1\nGEMINI_API_KEY=gem-1\n"
        "ANTHROPIC_API_KEY=cl-1\n"
        "TELEGRAM_BOT_TOKEN=tg-secret\nGMAIL_APP_PASSWORD=mail-secret\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cloud_router, "_CLOUD_ENV_FILE", env)
    for ai in ("NVIDIA", "OPENROUTER", "GEMINI", "ANTHROPIC", "OPENAI"):
        monkeypatch.delenv(f"{ai}_API_KEY", raising=False)
    for name in ("ULTRON_PROVIDER", "ULTRON_API_BASE"):
        monkeypatch.delenv(name, raising=False)
    url = "/v1/ultron/phone/keys"

    assert client.get(url, headers=PHONE).status_code == 403  # not paired
    key = client.post("/v1/ultron/phone", headers=LOCAL).json()["key"]
    assert client.get(url, headers=LOCAL).status_code == 403  # a page on this PC
    good = {**PHONE, "x-ultron-phone": key}
    assert client.get(url, headers={**good, "x-ultron-phone": "x"}).status_code == 403
    evil = {**good, "origin": "https://evil.example"}
    assert client.get(url, headers=evil).status_code == 403

    r = client.get(url, headers=good)
    free = {"nvidia": "nv-1", "openrouter": "or-1", "google": "gem-1"}
    # Paid keys stay off the phone by default until requested with paid=1.
    assert r.json() == {**free, "paid_available": ["claude"]}
    assert r.headers["cache-control"] == "no-store"
    assert "secret" not in r.text
    assert "cl-1" not in r.text

    r_paid = client.get(f"{url}?paid=1", headers=good)
    assert r_paid.json() == {
        **free,
        "claude": "cl-1",
        "openai": "",
        "paid_available": ["claude"],
    }

    # Custom providers need paid=1 too; local-only servers never leave.
    monkeypatch.setenv("ULTRON_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-1")
    default_other = client.get(url, headers=good).json()
    assert "other" not in default_other
    assert default_other["paid_available"] == ["claude", "other"]
    other = client.get(f"{url}?paid=1", headers=good).json()["other"]
    assert other["key"] == "ds-1" and other["base"].startswith("https://")
    assert other["model"]
    monkeypatch.setenv("ULTRON_API_BASE", "http://localhost:1234/v1")
    local_res = client.get(f"{url}?paid=1", headers=good).json()
    assert "other" not in local_res
    assert "other" not in local_res["paid_available"]

    client.delete("/v1/ultron/phone", headers=LOCAL)
    assert client.get(url, headers=good).status_code == 403  # unpaired


class FakeTailscale:
    """Answers like the real command line; `serve --bg` works unless `says` is set."""

    def __init__(self, monkeypatch, tmp_path, proxy=None, says=""):
        self.proxy, self.says, self.ran = proxy, says, []
        monkeypatch.setattr(phone_link, "KEY", tmp_path / "phone.key")
        monkeypatch.setattr(phone_link, "tailscale", self)
        monkeypatch.setattr(phone_link, "_in_use", lambda port: True)
        monkeypatch.setattr(phone_link, "_is_ultron", lambda port: False)

    def __call__(self, *args, timeout=5):
        if args == ("serve", "status", "--json"):
            web = {"pc.tail1.ts.net:443": {"Handlers": {"/": {"Proxy": self.proxy}}}}
            return json.dumps({"Web": web} if self.proxy else {})
        self.ran.append(args)
        if args[-1] == "off":
            self.proxy = None
        elif not self.says:
            self.proxy = f"http://127.0.0.1:{args[-1]}"
        return self.says


def test_pairing_uses_the_port_ultron_runs_on(client, monkeypatch, tmp_path):
    from ultron.server import ultron_brain

    ts = FakeTailscale(monkeypatch, tmp_path)
    monkeypatch.setattr(ultron_brain, "_tailnet_address", lambda: "https://pc.ts.net")
    client.base_url = "http://localhost:8179"
    said = client.post("/v1/ultron/phone", headers=LOCAL).json()
    assert (said["port"], said["link"]) == (8179, {"state": "ready"})
    assert ts.proxy == "http://127.0.0.1:8179"
    client.delete("/v1/ultron/phone", headers=LOCAL)
    assert ts.proxy is None  # unpairing closes the way in again


def test_the_address_follows_a_new_port(monkeypatch, tmp_path):
    ts = FakeTailscale(monkeypatch, tmp_path)
    phone_link.follow_port(8000)
    assert ts.ran == []  # never paired: Tailscale is left alone
    phone_link.pair()
    phone_link.serve(8000)
    phone_link.follow_port(8000)
    assert len(ts.ran) == 1
    monkeypatch.setattr(phone_link, "_is_ultron", lambda port: True)
    phone_link.follow_port(8001)  # a second Ultron while the first still runs
    assert ts.proxy.endswith(":8000")
    monkeypatch.setattr(phone_link, "_is_ultron", lambda port: False)
    phone_link.follow_port(8001)
    assert ts.proxy.endswith(":8001")


def test_another_apps_address_is_left_alone(monkeypatch, tmp_path):
    ts = FakeTailscale(monkeypatch, tmp_path, proxy="http://127.0.0.1:3000")
    assert phone_link.serve(8000) == {"state": "taken"} and ts.ran == []
    phone_link.pair()
    phone_link.unpair()
    assert ts.proxy.endswith(":3000")
    monkeypatch.setattr(phone_link, "_in_use", lambda port: False)
    assert phone_link.serve(8000) == {"state": "ready"}  # nothing runs there any more


def test_tailscale_wants_a_click_or_is_missing(monkeypatch, tmp_path):
    url = "https://login.tailscale.com/f/serve?node=abc123"
    FakeTailscale(monkeypatch, tmp_path, says=f"To enable, visit:\n\n  {url}\n")
    assert phone_link.serve(8000) == {"state": "allow", "url": url}

    def missing(*args, timeout=5):
        raise FileNotFoundError

    monkeypatch.setattr(phone_link, "tailscale", missing)
    assert phone_link.serve(8000) == {"state": "manual"}
    phone_link.pair()
    phone_link.unpair()
