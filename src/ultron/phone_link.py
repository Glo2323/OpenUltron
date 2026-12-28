"""Phone link: lets the owner's paired phone reach this Ultron from off the PC.

Ultron only answers requests addressed to this PC (localhost). The Android app
reaches it through Tailscale (`tailscale serve`), so its requests name another
host. Those are refused unless they carry the pairing key from
~/.openjarvis/phone.key in the X-Ultron-Phone header. The key is made on the PC
(Settings > Phone), shown once to type into the phone, and never committed.
Unpairing deletes it, which locks every phone out at once.

Ultron's port can differ on every PC and change when another app takes it, so
Ultron points Tailscale at its own port: when you press Pair, and at each start.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import socket
import subprocess
from typing import Any

from ultron.core.paths import get_config_dir

KEY = get_config_dir() / "phone.key"
HEADER = "x-ultron-phone"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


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
    port = _served_port()
    KEY.with_name("phone.port").unlink(missing_ok=True)
    try:
        handlers = _tailscale_handlers()
        if port and list(handlers) == ["/"] and _local_port(handlers) == port:
            tailscale("serve", "--https=443", "off")
    except (OSError, ValueError):
        pass  # no Tailscale: without the key the phones are locked out anyway


def tailscale(*args: str, timeout: float = 5) -> str:
    """What Tailscale's command line prints. OSError when it isn't installed."""
    exe = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    try:
        out = subprocess.run(
            [exe, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if args[-1] != "--json" else subprocess.DEVNULL,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except subprocess.TimeoutExpired as e:  # it waits for a click on its website
        out = e.stdout or b""
    return out.decode("utf-8", "replace")


def _tailscale_handlers() -> dict[str, Any]:
    """What this PC's https://<name>.ts.net address leads to now, by path."""
    status = json.loads(tailscale("serve", "status", "--json") or "{}") or {}
    for host, web in (status.get("Web") or {}).items():
        if host.endswith(":443"):
            return web.get("Handlers") or {}
    return {"tcp": {}} if "443" in (status.get("TCP") or {}) else {}


def _local_port(handlers: dict[str, Any]) -> int | None:
    proxy = (handlers.get("/") or {}).get("Proxy", "")
    found = re.search(r"(?:127\.0\.0\.1|localhost):(\d+)/?$", proxy)
    return int(found[1]) if found else None


def _served_port() -> int | None:
    """The port Ultron itself last gave to Tailscale."""
    try:
        return int(KEY.with_name("phone.port").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _in_use(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


def serve(port: int) -> dict[str, Any]:
    """Point Tailscale at this Ultron's port. Another app's address is left alone.

    state: "ready"; "allow" (Tailscale wants a click on `url` first); "taken" (another
    app has the address); or "manual" (it failed: the user runs the command)."""
    try:
        handlers = _tailscale_handlers()
        now = _local_port(handlers)
        if now != port:
            stale = now is not None and (now == _served_port() or not _in_use(now))
            if handlers and not stale:
                return {"state": "taken"}
            said = tailscale("serve", "--bg", str(port), timeout=10)
            if _local_port(_tailscale_handlers()) != port:
                url = re.search(r"https://login\.tailscale\.com/[\w./?=&%-]+", said)
                return {"state": "allow", "url": url[0]} if url else {"state": "manual"}
        KEY.with_name("phone.port").write_text(str(port), encoding="utf-8")
        return {"state": "ready"}
    except (OSError, ValueError, AttributeError):
        return {"state": "manual"}


def follow_port(port: int) -> None:
    """At start: Ultron may have another port than when the phone was paired. A second
    Ultron leaves the address to the one that is still running."""
    before = _served_port()
    if paired() and before not in (None, port) and not _is_ultron(before):
        serve(port)


def _is_ultron(port: int) -> bool:
    import httpx

    try:
        url = f"http://127.0.0.1:{port}/v1/speech/health"
        return "available" in httpx.get(url, timeout=2).json()
    except (httpx.HTTPError, ValueError, TypeError):
        return False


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


def guard_middleware(app):  # noqa: ANN001, ANN201
    """ASGI guard: a request addressed to another host needs the pairing key.

    Covers every route (not only /v1/ultron), so `tailscale serve` exposes
    nothing to the tailnet without the key. CORS preflights never reach here:
    CORSMiddleware sits outside and answers them itself.
    """

    async def guarded(scope, receive, send):  # noqa: ANN001
        if scope["type"] in ("http", "websocket"):
            raw = scope["headers"]
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in raw}
            if not is_local(headers) and not verify(headers.get(HEADER)):
                if scope["type"] == "websocket":
                    await receive()  # the connect message
                    await send({"type": "websocket.close", "code": 1008})
                    return
                from starlette.responses import JSONResponse

                await JSONResponse({"detail": "Phone not paired"}, status_code=403)(
                    scope, receive, send
                )
                return
        await app(scope, receive, send)

    return guarded
