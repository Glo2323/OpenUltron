"""A project's settings without their secrets.

What Ultron reads from a project goes to an AI model, often an online one. So an
``.env`` file is described and never shown, and its secret values are hidden in
every log and file that is passed on.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

HIDDEN = "[hidden]"
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][\w.\-]*)\s*=\s*(.*?)\s*$")
SAMPLES = (".env.example", ".env.sample", ".env.template", "env.example")
_URL_LOGIN = re.compile(r"(?<=://)[^\s/@:'\"]*:[^\s@'\"]+(?=@)")
# "POSTGRES_PASSWORD: x" in a Docker file. "${NAME}" only says where it comes from.
_NAMED = re.compile(
    r"(?P<name>\b[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_KEY)[A-Z0-9_]*"
    r"[\"']?\s*[:=]\s*[\"']?)(?!\$\{\w+\}|\[hidden\])[^\s\"',]+"
)
_LOCAL = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"}


def is_env(path: Path) -> bool:
    name = path.name.lower()
    return name == ".env" or name.startswith(".env.") or name.endswith(".env")


def is_sample(path: Path) -> bool:
    return path.name.lower() in SAMPLES


def values(path: Path) -> dict[str, str]:
    """The settings in an env file. For Ultron's own checks, never to pass on."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    found = {}
    for line in text[:200_000].splitlines():
        match = _LINE.match(line)
        if match:
            value = match[2]
            if value[:1] in "\"'" and value[-1:] == value[:1] and len(value) > 1:
                value = value[1:-1]
            else:
                value = re.split(r"\s+#", value)[0].strip()
            found[match[1]] = value
    return found


def env_files(folder: Path) -> list[Path]:
    """Env files of a project and of the parts in it, samples left out."""
    from ultron.projects.files import SKIP

    places = [folder]
    try:
        for child in folder.iterdir():
            if child.is_dir() and child.name not in SKIP and not child.is_symlink():
                places.append(child)
                if child.name in ("apps", "packages", "services"):
                    places += [c for c in child.iterdir() if c.is_dir()]
        return [
            f for place in places[:60] for f in sorted(place.glob("*.env*"))
            if f.is_file() and is_env(f) and not is_sample(f)
        ]  # fmt: skip
    except OSError:
        return []


def _kind(name: str, value: str) -> str:
    from ultron.server.ultron_safety import _name_names_a_secret, looks_secret

    if not value:
        return "empty"
    if "://" in value:
        try:
            url = urlsplit(value)
            host, port = url.hostname or "", url.port
        except ValueError:
            return "set, but not a readable address"
        where = host if host.lower() in _LOCAL or "." not in host else "another machine"
        said = f"{url.scheme} address, host {where}{f', port {port}' if port else ''}"
        said += ", with a user name" if url.username else ""
        return said + (", with a password" if url.password else "")
    if _name_names_a_secret(name) or looks_secret(value):
        odd = " (has spaces around it)" if value != value.strip() else ""
        return f"secret, set, {len(value)} characters{odd}"
    if re.fullmatch(r"-?\d{1,6}", value) or value.lower() in ("true", "false"):
        return value
    if value.lower() in _LOCAL | {"development", "production", "test", "info", "debug"}:
        return value
    return f"set, {len(value)} characters"


def describe(path: Path) -> str:
    """An env file in words: which settings there are and what kind, no secrets."""
    known = values(path)
    if is_sample(path) and not known:
        return f"{path.name} has no settings."
    lines = [f"{n}: {_kind(n, v)}" for n, v in list(known.items())[:200]]
    text = (
        f"{path.name} has {len(known)} setting(s). Their values stay on this PC:\n"
        + "\n".join(lines)
    )
    missing = missing_names(path.parent) if path.name == ".env" else []
    if missing:
        text += f"\nIn the example file but not here: {', '.join(missing)}"
    return text


def sample(folder: Path) -> Path | None:
    return next((folder / n for n in SAMPLES if (folder / n).is_file()), None)


def missing_names(folder: Path) -> list[str]:
    """Settings the example file has and ``.env`` hasn't."""
    example = sample(folder)
    if example is None:
        return []
    there = values(folder / ".env")
    return [n for n in values(example) if n not in there]


def _secret_values(folder: Path) -> list[str]:
    from ultron.server.ultron_safety import _name_names_a_secret

    found: set[str] = set()
    for file in env_files(folder):
        for name, value in values(file).items():
            if "://" in value:
                try:
                    url = urlsplit(value)
                except ValueError:
                    continue
                # The same word as user or database name isn't a secret by itself.
                open_words = {url.username, url.path.strip("/"), url.hostname}
                if url.password and url.password not in open_words:
                    found |= {url.password, unquote(url.password)}
            elif _name_names_a_secret(name) and len(value) >= 6:
                found.add(value)
    return sorted(found, key=len, reverse=True)


def hide(text: str, folder: Path | None = None) -> str:
    """*text* without passwords, keys, and the secrets of the project in *folder*."""
    from ultron.server.ultron_safety import redact

    for value in _secret_values(folder) if folder else []:
        text = text.replace(value, HIDDEN)
    text = _NAMED.sub(lambda m: m["name"] + HIDDEN, text)
    return redact(_URL_LOGIN.sub(HIDDEN, text))


def facts(folder: Path) -> dict[str, Any]:
    """What a diagnosis needs to know about the settings."""
    return {
        "env": (folder / ".env").is_file(),
        "sample": bool(sample(folder)),
        "missing": missing_names(folder),
    }


__all__ = [
    "SAMPLES",
    "describe",
    "env_files",
    "facts",
    "hide",
    "is_env",
    "is_sample",
    "missing_names",
    "sample",
    "values",
]
