"""Phone link: lets the owner's paired phone reach this Ultron from off the PC.

Ultron only answers API requests addressed to this PC (localhost). A phone
reaches it through Tailscale (`tailscale serve`), so requests name another
host. API requests are refused unless they carry the pairing key from
~/.openjarvis/phone.key in the X-Ultron-Phone header. The key is made on the PC
(Settings > Phone), shown once to pair the phone, and never committed.
Unpairing deletes it, which locks every phone out at once.

The installable phone web app needs its static shell (HTML, JS, icons and PWA
manifest) before it can ask for that key, so safe GET/HEAD shell files are
served without it. No API route is public. A paired phone can only call the
Ultron assistant, speech and plain chat routes, not the wider desktop API.
"""

from __future__ import annotations

import secrets
from urllib.parse import urlsplit

from ultron.core.paths import get_config_dir

KEY = get_config_dir() / "phone.key"
HEADER = "x-ultron-phone"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}

# Public shell paths needed to render and install the phone web app. Keep this
# narrow: any new backend route must remain unavailable without the pairing key.
_PWA_PATHS = {
    "/",
    "/index.html",  # Workbox precaches it without the phone key; a 403 here
    # prevents the service worker from installing, which breaks Web Push.
    "/ultron",
    "/ultron/",
    "/manifest.webmanifest",
    "/sw.js",
    "/sw-push.js",  # imported by the generated service worker itself
    "/registerSW.js",
    "/favicon.ico",
    "/apple-touch-icon.png",
}
_PWA_PREFIXES = ("/assets/", "/sentinel/", "/support/", "/vision-tracker/")
# A paired phone is a remote control for the Ultron assistant, not a second
# desktop API credential. Generic models, managed agents, settings and tools
# outside these prefixes stay PC-only.
_PHONE_API_PREFIXES = ("/v1/ultron/", "/v1/speech/")
_PHONE_API_EXACT = {"/v1/chat/completions"}


def paired() -> bool:
    return KEY.exists()


def pair() -> str:
    """Make the pairing key if missing (idempotent) and return it."""
    if not KEY.exists():
        KEY.parent.mkdir(parents=True, exist_ok=True)
        KEY.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    return KEY.read_text(encoding="utf-8").strip()


def unpair() -> None:
    KEY.unlink(missing_ok=True)


def verify(token: str | None) -> bool:
    if not token or not KEY.exists():
        return False
    return secrets.compare_digest(
        token.strip(), KEY.read_text(encoding="utf-8").strip()
    )


def host_of(header: str | None) -> str:
    """Host header without its port ("[::1]:8001" -> "[::1]")."""
    host = (header or "").lower()
    return host[: host.find("]") + 1] if host.startswith("[") else host.split(":")[0]


def is_local(headers) -> bool:  # noqa: ANN001  (any mapping with lowercase .get)
    """Addressed to this PC and not relayed. `tailscale serve` may forward with a
    local Host; its X-Forwarded-For / Tailscale-User-Login still mark it remote."""
    return (
        host_of(headers.get("host")) in LOCAL_HOSTS
        and not headers.get("x-forwarded-for")
        and not headers.get("tailscale-user-login")
    )


def phone_origin_allowed(
    origin: str | None, host: str | None, *, relayed: bool = False
) -> bool:
    """Whether a paired phone's Origin is its own Tailscale HTTPS app.

    The installable web app is served from ``https://<pc>.<tailnet>.ts.net``, so
    its Origin is the tailnet host -- unless ``tailscale serve`` relays with a
    local Host, in which case forwarding headers mark the request as remote.
    Any other Origin is refused even with a valid pairing key.
    """
    if not origin:
        return False
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    if parsed.hostname == host_of(host):
        return True
    return relayed and parsed.hostname.endswith(".ts.net")


def _is_pwa_shell(scope) -> bool:  # noqa: ANN001
    """True only for safe static reads needed by the installable phone app."""
    if scope.get("type") != "http" or scope.get("method") not in ("GET", "HEAD"):
        return False
    path = scope.get("path", "")
    if path in _PWA_PATHS or path.startswith(_PWA_PREFIXES):
        return True
    # Vite's generated icon and service-worker runtime files live at the root.
    return (path.startswith("/pwa-") and path.endswith(".png")) or (
        path.startswith("/workbox-") and path.endswith(".js")
    )


def phone_route_allowed(path: str) -> bool:
    """Whether a paired phone may call this backend path."""
    return path in _PHONE_API_EXACT or path.startswith(_PHONE_API_PREFIXES)


def guard_middleware(app):  # noqa: ANN001, ANN201
    """ASGI guard: a remote API request needs the pairing key and a phone route.

    The static PWA shell is readable so a phone can load the pairing screen.
    Everything else--including non-Ultron API routes--is refused off this PC.
    CORS preflights never reach here: CORSMiddleware sits outside and answers
    them itself.
    """

    async def guarded(scope, receive, send):  # noqa: ANN001
        if scope["type"] in ("http", "websocket"):
            raw = scope["headers"]
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in raw}
            if not is_local(headers):
                path = scope.get("path", "")
                if _is_pwa_shell(scope):
                    await app(scope, receive, send)
                    return
                if not verify(headers.get(HEADER)):
                    detail = "Phone not paired"
                elif not phone_route_allowed(path):
                    detail = "This route is not available to a paired phone"
                else:
                    await app(scope, receive, send)
                    return
                if scope["type"] == "websocket":
                    await receive()  # the connect message
                    await send({"type": "websocket.close", "code": 1008})
                    return
                from starlette.responses import JSONResponse

                await JSONResponse({"detail": detail}, status_code=403)(
                    scope, receive, send
                )
                return
        await app(scope, receive, send)

    return guarded
