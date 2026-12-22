"""Security middleware -- HTTP security headers and request guards."""

from __future__ import annotations

from typing import Any

__all__ = [
    "SECURITY_HEADERS",
    "SENTINEL_HEADERS",
    "WEB_APP_HOSTS",
    "create_security_middleware",
]

# Where the phone web app may connect besides this PC, for when the PC is off:
# the AI services that accept web pages (with the user's own key), the weather
# and Wikipedia. Exact hosts, so injected code could not send data elsewhere.
# The same list as frontend/src/lib/webHosts.json; a test keeps them equal.
WEB_APP_HOSTS = (
    "https://openrouter.ai",
    "https://generativelanguage.googleapis.com",
    "https://api.anthropic.com",
    "https://api.openai.com",
    "https://api.open-meteo.com",
    "https://geocoding-api.open-meteo.com",
    "https://en.wikipedia.org",
)

_CSP = (
    "default-src 'self' 'unsafe-inline' 'unsafe-eval'; "
    f"connect-src 'self' {' '.join(WEB_APP_HOSTS)}; "
    # media-src blob: lets the UI play synthesized speech, which arrives as a
    # blob URL; default-src alone refused it.
    "media-src 'self' blob:"
)
# (self) for both: the UI records voice and shows the camera (Vision mode, the
# QR scanner) from this same origin. An empty allowlist blocked its own features.
_PERMISSIONS = "camera=(self), microphone=(self), geolocation=()"

# The humanoid is a page inside the HUD: a sandboxed frame with an origin of its
# own, so it can't call this server. DENY kept the HUD itself from showing it.
# It loads one pinned three.js and one model from jsDelivr, nothing else.
SENTINEL_PATH = "/sentinel/"
SENTINEL_HEADERS = {
    "X-Frame-Options": "SAMEORIGIN",
    "Content-Security-Policy": (
        "default-src 'none'; "
        "script-src 'unsafe-inline' https://cdn.jsdelivr.net/npm/three@0.170.0/; "
        "connect-src blob: data: "
        "https://cdn.jsdelivr.net/gh/mrdoob/three.js@r170/examples/models/; "
        "img-src blob: data:; style-src 'unsafe-inline'; frame-ancestors 'self'"
    ),
}


def create_security_middleware() -> Any:
    """Create a FastAPI middleware that adds security headers.

    Returns a middleware class/callable, or None if FastAPI is not available.

    Headers added:
    - X-Content-Type-Options: nosniff
    - X-Frame-Options: DENY
    - X-XSS-Protection: 1; mode=block
    - Strict-Transport-Security: max-age=31536000; includeSubDomains
    - Referrer-Policy: strict-origin-when-cross-origin
    - Permissions-Policy: camera=(self), microphone=(self), geolocation=()

    OPTIONS requests are passed through without headers so that
    CORS preflight is not blocked.
    """
    try:
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.requests import Request
        from starlette.responses import Response
    except ImportError:
        return None

    class SecurityHeadersMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next: Any) -> Response:
            # Let CORS preflight requests pass through without
            # security headers that would conflict with CORS.
            if request.method == "OPTIONS":
                return await call_next(request)

            response = await call_next(request)
            for name, value in SECURITY_HEADERS.items():
                response.headers[name] = value
            if request.url.path.startswith(SENTINEL_PATH):
                for name, value in SENTINEL_HEADERS.items():
                    response.headers[name] = value
            return response

    return SecurityHeadersMiddleware


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-XSS-Protection": "1; mode=block",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": _PERMISSIONS,
    "Content-Security-Policy": _CSP,
}
