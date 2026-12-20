"""Web Push notifications to the paired phone (works when the app is closed).

The PWA subscribes with a standard Web Push subscription (free browser push
service; VAPID authenticates the PC, no paid gateway). The server stores
subscriptions in ``ultron.db`` and sends a notification when a phone-originated
request finishes while the phone app is not actively polling / in the
foreground. Tapping the notification opens ``/ultron``.

VAPID keys are generated once and kept locally in ``~/.openjarvis/push_vapid.pem``.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from ultron.core.paths import get_config_dir
from ultron.server.ultron_safety import _lock, db

logger = logging.getLogger(__name__)

_POLL_LOCK = threading.Lock()
_PHONE_POLL = {"at": 0.0, "visible": False}
_KEY_LOCK = threading.Lock()
_STEPS_LOCK = threading.Lock()
_CLIENT_STEPS: list[dict[str, Any]] = []
_LAST_LOCK = threading.Lock()
_LAST_PUSH: dict[str, Any] = {}


def _vapid_path() -> Path:
    return get_config_dir() / "push_vapid.pem"


def _ensure_vapid() -> Path:
    """Private VAPID key PEM; generate once locally on first use."""
    override = os.environ.get("ULTRON_VAPID_PRIVATE_KEY_PATH", "").strip()
    if override and Path(override).exists():
        return Path(override)
    path = _vapid_path()
    with _KEY_LOCK:
        if path.exists():
            return path
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pem)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path


def public_key() -> str:
    """URL-safe base64 uncompressed P-256 public key for PushManager.subscribe."""
    from cryptography.hazmat.primitives import serialization

    path = _ensure_vapid()
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    raw = key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


# -- subscriptions ------------------------------------------------------------


def _clean_sub(subscription: Any) -> tuple[str, str, str]:
    if not isinstance(subscription, dict):
        raise ValueError("subscription must be an object")
    endpoint = str(subscription.get("endpoint") or "").strip()
    keys = subscription.get("keys")
    if not isinstance(keys, dict):
        keys = {}
    p256dh = str(keys.get("p256dh") or "").strip()
    auth = str(keys.get("auth") or "").strip()
    if not endpoint.startswith("https://") or len(endpoint) > 2000:
        raise ValueError("bad push endpoint")
    if not p256dh or not auth or len(p256dh) > 400 or len(auth) > 200:
        raise ValueError("bad push subscription keys")
    return endpoint, p256dh, auth


def subscribe(subscription: Any, user_agent: str = "") -> int:
    endpoint, p256dh, auth = _clean_sub(subscription)
    now = time.time()
    with _lock, db() as con:
        con.execute(
            "INSERT INTO push_subscriptions (endpoint, p256dh, auth, user_agent, "
            "created, updated) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh, "
            "auth=excluded.auth, user_agent=excluded.user_agent, "
            "updated=excluded.updated",
            (endpoint, p256dh, auth, str(user_agent or "")[:300], now, now),
        )
        return int(
            con.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0]
        )


def subscriptions() -> list[dict[str, str]]:
    with _lock, db() as con:
        rows = con.execute(
            "SELECT endpoint, p256dh, auth, user_agent, created, updated "
            "FROM push_subscriptions ORDER BY updated DESC"
        ).fetchall()
    out = []
    for endpoint, p256dh, auth, ua, created, updated in rows:
        out.append(
            {
                "endpoint": endpoint,
                "keys": {"p256dh": p256dh, "auth": auth},
                "user_agent": ua,
                "created": created,
                "updated": updated,
            }
        )
    return out


def subscription_count() -> int:
    with _lock, db() as con:
        return int(
            con.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0]
        )


def unsubscribe(endpoint: str = "", *, all_devices: bool = False) -> int:
    with _lock, db() as con:
        if all_devices:
            return con.execute("DELETE FROM push_subscriptions").rowcount
        ep = str(endpoint or "").strip()
        if not ep:
            return 0
        return con.execute(
            "DELETE FROM push_subscriptions WHERE endpoint = ?", (ep,)
        ).rowcount


def _remove_endpoint(endpoint: str) -> None:
    with _lock, db() as con:
        con.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))


def send(
    title: str,
    body: str,
    *,
    url: str = "/ultron",
    tag: str = "ultron",
) -> dict[str, int]:
    """Push to every registered device; prunes gone endpoints (404/410)."""
    subs = subscriptions()
    result = {"sent": 0, "failed": 0, "removed": 0, "subscriptions": len(subs)}
    if not subs:
        return result
    try:
        from pywebpush import WebPushException, webpush
    except Exception as exc:  # pragma: no cover - optional install
        logger.warning("Push dependency unavailable: %s", exc)
        result["failed"] = len(subs)
        return result
    payload = json.dumps(
        {
            "title": str(title or "Ultron")[:80],
            "body": str(body or "")[:240],
            "url": str(url or "/ultron")[:200],
            "tag": str(tag or "ultron")[:60],
        }
    )
    try:
        key_path = str(_ensure_vapid())
    except Exception as exc:
        logger.warning("VAPID key unavailable: %s", exc)
        result["failed"] = len(subs)
        return result
    for sub in subs:
        info = {"endpoint": sub["endpoint"], "keys": sub["keys"]}
        try:
            webpush(
                subscription_info=info,
                data=payload,
                vapid_private_key=key_path,
                # Apple's push service rejects domains like "localhost" with
                # 403 BadJwtToken; the subject only needs a valid mailto form.
                vapid_claims={"sub": "mailto:ultron@openultron.com"},
                ttl=300,
                timeout=15,
            )
            result["sent"] += 1
        except WebPushException as exc:
            response = getattr(exc, "response", None)
            code = getattr(response, "status_code", None)
            if code in (404, 410):
                _remove_endpoint(sub["endpoint"])
                result["removed"] += 1
            else:
                result["failed"] += 1
            logger.warning(
                "Web push failed (%s): %s",
                code,
                (getattr(response, "text", "") or str(exc))[:300],
            )
        except Exception as exc:
            result["failed"] += 1
            logger.debug("Web push failed: %s", exc)
    return result


def client_step(step: str, detail: str = "") -> None:
    """Record a step from the phone's notification setup, for debugging."""
    entry = {"at": time.time(), "step": str(step)[:60], "detail": str(detail)[:200]}
    with _STEPS_LOCK:
        _CLIENT_STEPS.append(entry)
        del _CLIENT_STEPS[:-20]
    logger.info("Phone push setup: %s %s", entry["step"], entry["detail"])


def client_steps() -> list[dict[str, Any]]:
    with _STEPS_LOCK:
        return list(_CLIENT_STEPS)


def send_test() -> dict[str, int]:
    return send(
        "Ultron notifications work",
        "Ultron will notify you here when a phone request finishes.",
        tag="ultron-test",
    )


# -- when to notify -----------------------------------------------------------


def note_phone_poll(visible: bool = True) -> None:
    """Record the phone app's foreground/background state from its poll.

    The PWA polls `/v1/ultron/events` every 4 seconds and reports
    ``document.visibilityState``. Only a *visible* poll means the user is
    looking at the app; a hidden poll (screen locked, another app) clears it
    immediately so a finished reply can be pushed.
    """
    with _POLL_LOCK:
        _PHONE_POLL["at"] = time.time()
        _PHONE_POLL["visible"] = bool(visible)


def phone_recently_active(window_s: float = 8.0) -> bool:
    with _POLL_LOCK:
        if not _PHONE_POLL["visible"]:
            return False
        return time.time() - _PHONE_POLL["at"] < window_s


def is_phone_request(request: Any) -> bool:
    """True when the request carries a valid paired-phone key."""
    try:
        from ultron import phone_link

        return phone_link.verify(request.headers.get(phone_link.HEADER))
    except Exception:
        return False


def _short(text: Any, limit: int = 200) -> str:
    out = " ".join(str(text or "").split()).strip()
    return out if len(out) <= limit else out[: limit - 3].rsplit(" ", 1)[0] + "..."


def _send_finished(title: str, body: str, *, tag: str = "ultron-done") -> None:
    try:
        result = send(title, body, tag=tag)
        with _LAST_LOCK:
            _LAST_PUSH.clear()
            _LAST_PUSH.update(
                at=time.time(),
                title=title,
                tag=tag,
                sent=result["sent"],
                failed=result["failed"],
                removed=result["removed"],
            )
        if result["sent"] or result["failed"]:
            logger.info(
                "Push notification: sent=%s failed=%s removed=%s",
                result["sent"],
                result["failed"],
                result["removed"],
            )
    except Exception:
        logger.debug("Push notification failed", exc_info=True)


def last_push() -> dict[str, Any]:
    """The most recent push attempt (title, sent, failed), for /push/status."""
    with _LAST_LOCK:
        return dict(_LAST_PUSH)


def _push(title: str, body: str, tag: str) -> bool:
    """Start a background push if there is a body and at least one device."""
    text = _short(body)
    if not text or not subscriptions():
        return False
    threading.Thread(
        target=_send_finished,
        args=(_short(title, 80) or "Ultron", text),
        kwargs={"tag": _short(tag, 60) or "ultron"},
        daemon=True,
        name="ultron-push",
    ).start()
    return True


def notify(title: str, body: str, *, tag: str = "ultron") -> bool:
    """Push any notification in the background (e.g. a fired reminder)."""
    return _push(title, body, tag)


def notify_phone_done(
    reply: str,
    *,
    needs_attention: bool = False,
    started_at: float | None = None,
) -> bool:
    """Notify the phone after a phone-originated reply.

    Always delivered: a poll-based "app is open" check was unreliable because
    phone timers throttle/stop when the screen locks, so the last poll looked
    visible just as the user walked away. A push while the app happens to be
    open is a small redundancy; missing the notification is not.
    Runs the network send in a daemon thread so the reply is never delayed.
    Returns True if a notification send was started.
    """
    if needs_attention:
        return _push("Ultron needs your approval", reply, "ultron-approval")
    return _push("Ultron finished", reply, "ultron-done")
