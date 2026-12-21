"""Validation helpers for explicitly scoped native-autonomy browser access."""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit

_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")


def normalize_browser_hosts(value: Any) -> tuple[str, ...]:
    """Validate a list of exact public DNS hostnames and return canonical names."""
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError("browser_hosts must be a list of at most 20 hostnames.")

    hosts: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("browser_hosts entries must be non-empty hostnames.")
        raw = item.strip()
        try:
            host = raw.rstrip(".").encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError(f"Invalid browser hostname: {raw!r}") from exc
        if (
            len(host) > 253
            or "." not in host
            or host == "localhost"
            or host.endswith(_BLOCKED_SUFFIXES)
            or any(not _HOST_LABEL.fullmatch(label) for label in host.split("."))
        ):
            raise ValueError(
                f"browser_hosts entries must be exact public DNS hostnames: {raw!r}"
            )
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("browser_hosts does not accept IP addresses.")
        if host in hosts:
            raise ValueError(f"Duplicate browser hostname: {host}")
        hosts.append(host)
    return tuple(hosts)


def browser_url_allowed(url: str, allowed_hosts: tuple[str, ...]) -> bool:
    """Allow only credential-free HTTP(S) URLs on an exact approved host."""
    try:
        parsed = urlsplit(url)
        hostname = (
            (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        )
        port = parsed.port
    except (UnicodeError, ValueError):
        return False
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or hostname not in allowed_hosts
    ):
        return False
    return port is None or port == (443 if parsed.scheme.lower() == "https" else 80)


__all__ = ["browser_url_allowed", "normalize_browser_hosts"]
