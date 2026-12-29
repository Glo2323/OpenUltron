"""Tests for security middleware -- HTTP security headers."""

from __future__ import annotations

import json
import pathlib
from unittest.mock import patch

import pytest

from ultron.server.middleware import (
    SECURITY_HEADERS,
    WEB_APP_HOSTS,
    create_security_middleware,
)


@pytest.fixture
def client():
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    app = fastapi.FastAPI()
    app.add_middleware(create_security_middleware())

    @app.get("/{path:path}")
    def page(path: str) -> dict:
        return {"path": path}

    return TestClient(app)


class TestSecurityHeaders:
    """Tests for security headers middleware."""

    def test_headers_dict(self) -> None:
        """Verify SECURITY_HEADERS has all expected keys."""
        expected_keys = {
            "X-Content-Type-Options",
            "X-Frame-Options",
            "X-XSS-Protection",
            "Strict-Transport-Security",
            "Referrer-Policy",
            "Permissions-Policy",
            "Content-Security-Policy",
        }
        assert set(SECURITY_HEADERS.keys()) == expected_keys

    def test_create_middleware_without_starlette(self) -> None:
        """When starlette is not available, returns None."""
        import importlib

        import ultron.server.middleware as mod

        blocked = {
            "starlette": None,
            "starlette.middleware": None,
            "starlette.middleware.base": None,
            "starlette.requests": None,
            "starlette.responses": None,
        }
        with patch.dict("sys.modules", blocked):
            importlib.reload(mod)
            result = mod.create_security_middleware()
            assert result is None
            # Reload again to restore normal state
            importlib.reload(mod)

    def test_create_middleware_with_starlette(self) -> None:
        """When starlette is available, returns a class."""
        middleware_cls = create_security_middleware()
        if middleware_cls is None:
            # starlette not installed -- skip
            import pytest

            pytest.skip("starlette not available")
        assert middleware_cls is not None
        assert callable(middleware_cls)

    def test_middleware_adds_headers(self) -> None:
        """Middleware adds all security headers to responses."""
        import pytest

        fastapi = pytest.importorskip("fastapi")
        from fastapi.testclient import TestClient

        app = fastapi.FastAPI()

        middleware_cls = create_security_middleware()
        assert middleware_cls is not None
        app.add_middleware(middleware_cls)

        @app.get("/test")
        def test_endpoint() -> dict:
            return {"ok": True}

        client = TestClient(app)
        resp = client.get("/test")
        assert resp.status_code == 200

        for header_name, header_value in SECURITY_HEADERS.items():
            assert resp.headers.get(header_name) == header_value, (
                f"Missing or wrong header: {header_name}"
            )

    def test_middleware_skips_options(self) -> None:
        """OPTIONS requests pass through without security headers."""
        import pytest

        fastapi = pytest.importorskip("fastapi")
        from fastapi.middleware.cors import CORSMiddleware
        from fastapi.testclient import TestClient

        app = fastapi.FastAPI()

        # Add CORS first, then security (reverse execution order)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )
        middleware_cls = create_security_middleware()
        assert middleware_cls is not None
        app.add_middleware(middleware_cls)

        @app.post("/test")
        def test_endpoint() -> dict:
            return {"ok": True}

        client = TestClient(app)
        resp = client.options(
            "/test",
            headers={
                "Origin": "https://tauri.localhost",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert resp.status_code == 200
        assert "access-control-allow-origin" in resp.headers
        # Security headers should NOT be present on preflight
        assert "X-Frame-Options" not in resp.headers


class TestSpeechHeaders:
    """The security headers must not block the web UI's own speech features."""

    def test_csp_allows_blob_media(self):
        """Synthesized speech reaches the player as a blob URL."""
        csp = SECURITY_HEADERS["Content-Security-Policy"]
        assert "media-src 'self' blob:" in csp

    def test_microphone_allowed_for_same_origin(self):
        """An empty allowlist would block the chat UI's own voice input."""
        policy = SECURITY_HEADERS["Permissions-Policy"]
        assert "microphone=(self)" in policy
        assert "microphone=()" not in policy

    def test_camera_only_for_same_origin_and_geolocation_blocked(self):
        """The phone's web app shows its camera; no other origin may."""
        policy = SECURITY_HEADERS["Permissions-Policy"]
        assert "camera=(self)" in policy
        assert "geolocation=()" in policy


class TestPhoneWebAppHeaders:
    """The phone web app is a page of this server, so these headers bind it."""

    def test_connects_only_to_the_listed_hosts(self):
        csp = SECURITY_HEADERS["Content-Security-Policy"]
        connect = next(p for p in csp.split("; ") if p.startswith("connect-src "))
        assert connect.split()[1:] == ["'self'", *WEB_APP_HOSTS]
        assert all(h.startswith("https://") and "*" not in h for h in WEB_APP_HOSTS)

    def test_same_hosts_as_the_frontend(self):
        path = pathlib.Path(__file__).parents[2] / "frontend/src/lib/webHosts.json"
        assert json.loads(path.read_text(encoding="utf-8")) == list(WEB_APP_HOSTS)

    def test_only_the_humanoid_may_be_framed(self, client):
        page = client.get("/test").headers
        assert page["X-Frame-Options"] == "DENY"
        humanoid = client.get("/sentinel/index.html").headers
        assert humanoid["X-Frame-Options"] == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in humanoid["Content-Security-Policy"]
        # It runs code from a CDN: it must not be able to reach this server.
        assert "'self'" not in humanoid["Content-Security-Policy"].split("frame-anc")[0]
