"""Web Push notifications to the paired phone's web app, also when it is closed.

The browser's own push service delivers them; a VAPID key made on this PC signs
them, so there is no account or paid gateway. The packages for that are the
optional extra ``phone-push``, imported only once a phone turns notifications on.

Nothing is pushed while the app is on the phone's screen. What Ultron said stays
out of the notification unless the owner turns ``show_text`` on, because a phone
shows notifications on its lock screen.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from ultron.core.paths import get_config_dir
from ultron.server.ultron_safety import _lock, db

logger = logging.getLogger(__name__)

INSTALL = (
    "Notifications need an extra package on your PC. In the OpenUltron folder, run "
    "“uv sync --extra desktop --extra voice --extra ultron-desktop --extra browser "
    "--extra phone-push”, then restart Ultron."
)
# The app reports in every 4 s while it is on screen, and at once when it leaves.
_FRESH_S = 8.0
_WAIT_S = 6.0

_KEY_LOCK = threading.Lock()
_SCREEN = threading.Condition()
_APP: dict[str, Any] = {"at": 0.0, "visible": False}
_NOTES: deque[str] = deque(maxlen=20)  # fired while the app was on screen
_LAST: dict[str, Any] = {}


class PushUnavailable(RuntimeError):
    """The optional packages are not installed."""


def _vapid_path() -> Path:
    """The PC's private signing key; made on first use."""
    path = get_config_dir() / "push_vapid.pem"
    with _KEY_LOCK:
        if path.exists():
            return path
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        # Never readable by others, not even for a moment.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(pem)
        return path


def public_key() -> str:
    """The key a browser subscribes with. PushUnavailable without the extra."""
    try:
        import pywebpush  # noqa: F401
        from cryptography.hazmat.primitives import serialization
    except ImportError as exc:
        raise PushUnavailable(INSTALL) from exc

    pem = _vapid_path().read_bytes()
    key = serialization.load_pem_private_key(pem, password=None)
    raw = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


# -- subscriptions and the setting ----------------------------------------------


def subscribe(subscription: Any) -> int:
    """Save a browser's subscription. Returns how many phones there are now."""
    sub = subscription if isinstance(subscription, dict) else {}
    keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else {}
    endpoint = str(sub.get("endpoint") or "")
    p256dh, auth = str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
    if not endpoint.startswith("https://") or len(endpoint) > 2000:
        raise ValueError("bad push endpoint")
    if not (0 < len(p256dh) <= 400 and 0 < len(auth) <= 200):
        raise ValueError("bad push subscription keys")
    with _lock, db() as con:
        con.execute(
            "INSERT OR REPLACE INTO push_subscriptions (endpoint, p256dh, auth) "
            "VALUES (?,?,?)",
            (endpoint, p256dh, auth),
        )
    return count()


def count() -> int:
    with _lock, db() as con:
        return int(con.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0])


def unsubscribe(endpoint: str) -> int:
    with _lock, db() as con:
        return con.execute(
            "DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,)
        ).rowcount


def show_text(on: bool | None = None) -> bool:
    """Whether notifications may say what Ultron said. Off until switched on."""
    from ultron.server.assistant_tools import _kv

    if on is not None:
        _kv("push_show_text", "1" if on else "0")
    return _kv("push_show_text") == "1"


# -- is the app on the phone's screen? --------------------------------------------


def app_poll(visible: bool) -> None:
    """The phone's web app says whether it is on screen."""
    with _SCREEN:
        _APP.update(at=time.time(), visible=visible)
        _SCREEN.notify_all()


def _on_screen() -> bool:
    """Whether the owner is looking at the app, as far as this PC can tell.

    A phone that is locked may never send its last word, so an old report is not
    enough: the app has to report in once more. Without that it counts as gone,
    and the notification comes a few seconds later instead of never.
    """
    asked = time.time()
    with _SCREEN:
        if not _APP["visible"] or asked - _APP["at"] > _FRESH_S:
            return False
        _SCREEN.wait_for(
            lambda: not _APP["visible"] or _APP["at"] > asked, timeout=_WAIT_S
        )
        return bool(_APP["visible"] and _APP["at"] > asked)


def take_notes() -> list[str]:
    """Reminders that fired while the app was on screen, for the app to show."""
    with _SCREEN:
        notes = list(_NOTES)
        _NOTES.clear()
        return notes


# -- sending --------------------------------------------------------------------


def _short(text: str, limit: int) -> str:
    out = " ".join(str(text or "").split())
    return out if len(out) <= limit else out[: limit - 1].rsplit(" ", 1)[0] + "…"


def send(title: str, body: str, tag: str = "ultron") -> dict[str, Any]:
    """Push to every phone now. Forgets phones that are gone (404 or 410)."""
    with _lock, db() as con:
        subs = con.execute(
            "SELECT endpoint, p256dh, auth FROM push_subscriptions"
        ).fetchall()
    result: dict[str, Any] = {"sent": 0, "failed": 0, "removed": 0}
    if not subs:
        return result
    try:
        from pywebpush import WebPushException, webpush

        key = str(_vapid_path())
    except ImportError:
        logger.warning("Phone notification not sent: %s", INSTALL)
        return {**result, "failed": len(subs), "error": INSTALL}
    data = json.dumps({"title": title, "body": _short(body, 200), "tag": tag})
    for endpoint, p256dh, auth in subs:
        try:
            webpush(
                {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
                data=data,
                vapid_private_key=key,
                # Apple refuses a subject on "localhost" (403 BadJwtToken).
                vapid_claims={"sub": "mailto:ultron@openultron.com"},
                headers={"Urgency": "high"},
                ttl=3600,
                timeout=15,
            )
            result["sent"] += 1
        except WebPushException as exc:
            code = getattr(exc.response, "status_code", None)
            if code in (404, 410):
                unsubscribe(endpoint)
                result["removed"] += 1
            else:
                result["failed"] += 1
                logger.warning("Phone notification refused (%s)", code or exc)
        except Exception as exc:
            result["failed"] += 1
            logger.warning("Phone notification failed: %s", type(exc).__name__)
    _LAST.clear()
    _LAST.update(result, at=time.time())
    return result


def last() -> dict[str, Any]:
    """How the most recent notification went."""
    return dict(_LAST)


def notify(title: str, text: str, tag: str, *, note: str = "") -> bool:
    """Tell the phone, unless the app is on its screen. False: no phone wants it.

    *note* is shown in the app instead when it is on screen.
    """
    if not count():
        return False

    def tell() -> None:
        try:
            if _on_screen():
                if note:
                    with _SCREEN:
                        _NOTES.append(note)
                return
            send(title, text if show_text() else "Open Ultron to see it.", tag)
        except Exception:
            logger.warning("Phone notification failed", exc_info=True)

    threading.Thread(target=tell, daemon=True, name="ultron-push").start()
    return True


def turn_ended(state: str, text: str, *, approval: bool = False) -> bool:
    """A prompt from the phone ended. *state* is phone_turns' own finding."""
    if state == "done" and approval:
        return notify("Ultron needs your approval", text, "ultron-turn")
    if state == "done":
        return notify("Ultron finished", text, "ultron-turn")
    if state == "failed":
        return notify("Ultron couldn’t finish", text, "ultron-turn")
    return False  # you stopped it yourself
