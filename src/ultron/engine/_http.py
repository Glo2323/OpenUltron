"""TLS defaults for synchronous inference clients."""

from __future__ import annotations

import os
import ssl
from threading import Lock

import httpx

_default_context: ssl.SSLContext | None = None
_context_lock = Lock()


def shared_ssl_context() -> ssl.SSLContext:
    """Load HTTPX's default CA bundle once, even during parallel discovery."""
    # A custom trust store may change in place. Never retain it or a debug
    # key log across clients when the environment changes.
    if any(
        os.environ.get(k) for k in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE")
    ):
        return httpx.create_ssl_context()

    global _default_context
    with _context_lock:
        if _default_context is None:
            _default_context = httpx.create_ssl_context()
        return _default_context
