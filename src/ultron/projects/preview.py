"""Run finished work that isn't merged yet, next to the user's own version.

The app starts in a copy of its own, on a free port. Nothing of the project's ``.env``
goes into it, so it can't reach the user's data, mail or accounts. When the project
needs PostgreSQL, it gets an empty one that exists only for the demo. All of it ends by
itself after an hour.
"""

from __future__ import annotations

import json
import logging
import re
import secrets as random
import socket
import threading
import time
from pathlib import Path
from typing import Any

from ultron.projects import commands, environment, secrets, services
from ultron.projects.store import ProjectStore, default_store, new_id

logger = logging.getLogger(__name__)
LASTS_S = 3600
STARTS_IN_S = 40.0
DATABASE_IN_S = 40.0
# For sign-ins of the demo only. Not secret: it opens an empty app on this PC.
CODE = "ultron-demo-ultron-demo-ultron-demo"
_OWN_CODE = re.compile(
    r"(?:OPS|ADMIN|APP|AUTH|SESSION|JWT|COOKIE|INTERNAL|API)_?(?:ACCESS_)?"
    r"(?:TOKEN|SECRET|PASSWORD|KEY|SECRET_KEY)|SECRET_KEY(?:_BASE)?|SECRET"
)
_POSTGRES_NAMES = re.compile(r"(?:PG|POSTGRES_|DB_|DATABASE_)HOST")
_OTHER_STORES = ("mysql", "mariadb", "mongodb", "redis", "rediss", "amqp", "mssql")
_OFFERED = re.compile(r"^#[ \t]*([A-Z][A-Z0-9_]*)=", re.M)
_LOCK = threading.Lock()


class PreviewError(ValueError):
    """Why the new version can't be shown. The text is for the user."""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _open(store: ProjectStore) -> list[dict[str, Any]]:
    return json.loads(store.meta("previews") or "[]")


def _keep(entry: dict[str, Any], store: ProjectStore) -> None:
    with _LOCK:
        rest = [e for e in _open(store) if e["id"] != entry["id"]]
        store.meta("previews", json.dumps([*rest, entry]))


def _forget(entry: dict[str, Any], store: ProjectStore) -> None:
    with _LOCK:
        rest = [e for e in _open(store) if e["id"] != entry["id"]]
        store.meta("previews", json.dumps(rest))


# -- what it needs ------------------------------------------------------------------


def _settings(project: Path, copy: Path) -> tuple[dict[str, str], list[str], bool]:
    """(codes for its own sign-ins, names of its database address, needs PostgreSQL).
    Of the user's ``.env`` only the names count, and the kind of an address."""
    named: dict[str, str] = {}
    for path in [secrets.sample(copy), project / ".env"]:
        if path is not None:
            named.update(secrets.values(path))
    addresses, other = [], []
    for name, value in named.items():
        scheme = value.partition("://")[0].lower() if "://" in value else ""
        if scheme.startswith("postgres"):
            addresses.append(name)
        elif scheme.partition("+")[0] in _OTHER_STORES:
            other.append(name)
    if other:
        raise PreviewError(
            f"It needs {', '.join(other)}, and I can only make an empty PostgreSQL "
            "database for a demo."
        )
    # A sign-in the app can do without is often only a comment in the sample.
    optional: list[str] = []
    if path := secrets.sample(copy):
        text = path.read_text(encoding="utf-8", errors="replace")
        optional = _OFFERED.findall(text)
    codes = {name: CODE for name in [*named, *optional] if _OWN_CODE.fullmatch(name)}
    needs = bool(addresses) or any(_POSTGRES_NAMES.fullmatch(n) for n in named)
    return codes, addresses, needs


def _docker(folder: Path, *args: str, timeout: float = 60) -> str:
    try:
        return services._docker(folder, *args, timeout=timeout).strip()
    except (ValueError, OSError, RuntimeError) as exc:
        raise PreviewError(f"Docker said no: {str(exc)[:200]}") from exc


def _image(copy: Path) -> str:
    """The PostgreSQL the project names, or one that is on this PC already."""
    for name in services.COMPOSE:
        path = copy / name
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if found := re.search(r"image:\s*['\"]?(postgres:[\w.\-]+)", text):
                return found[1]
    here = _docker(copy, "images", "postgres", "--format", "{{.Repository}}:{{.Tag}}")
    for line in here.splitlines():
        if re.fullmatch(r"postgres:[\w.\-]+", line.strip()) and "<" not in line:
            return line.strip()
    raise PreviewError("It needs a PostgreSQL database, and Docker has none here.")


def _database(copy: Path, name: str) -> dict[str, str]:
    """An empty PostgreSQL for this demo, as settings."""
    password = random.token_hex(16)
    # It ends itself, also when Ultron isn't there any more to end it.
    _docker(
        copy, "run", "--rm", "-d", "--pull", "never", "--name", name,
        "-e", f"POSTGRES_PASSWORD={password}", "-p", "127.0.0.1::5432", _image(copy),
        "timeout", str(LASTS_S + 300), "docker-entrypoint.sh", "postgres",
    )  # fmt: skip
    end = time.time() + DATABASE_IN_S
    while True:
        try:
            # By address: while it sets itself up it only answers on its socket.
            _docker(copy, "exec", name, "pg_isready", "-h", "127.0.0.1", timeout=10)
            break
        except PreviewError:
            if time.time() > end:
                raise PreviewError("Its own database didn't start in time.") from None
            time.sleep(0.5)
    port = _docker(copy, "port", name, "5432").splitlines()[0].rpartition(":")[2]
    return {
        "PGHOST": "127.0.0.1", "PGPORT": port, "PGUSER": "postgres",
        "PGPASSWORD": password, "PGDATABASE": "postgres",
        "url": f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres",
    }  # fmt: skip


# -- opening and closing --------------------------------------------------------------


def start(
    project: dict[str, Any], job: dict[str, Any], store: ProjectStore | None = None
) -> dict[str, Any]:
    """Start the finished work of *job*, or go on with the demo that is open.
    Returns its folder, its ports and the code for its sign-ins."""
    from ultron.projects import assign, delegate

    store = store or default_store()
    argv = project["commands"].get("dev")
    if not argv:
        raise PreviewError("I found no command that starts it.")
    tip = job["result"]["tip"]
    for entry in _open(store):
        run = store.get("runs", entry["run"]) if entry["run"] else None
        if entry["tip"] == tip and run:
            run = commands.refresh(run, store)
            ports = assign.ports_of(run) if run["state"] in commands.LIVE else []
            if ports:
                return {**entry, "ports": ports, "new": False}
        if entry["project_id"] == project["id"] and entry["run"]:
            close(entry, store)
    ident = new_id("demo")
    entry = {
        "id": ident, "project_id": project["id"], "tip": tip, "run": "",
        "folder": "", "container": "", "code": "", "at": time.time(),
    }  # fmt: skip
    folder = Path(project["path"])
    _keep(entry, store)
    try:
        copy = delegate.make_copy(folder, ident.replace("_", "-"), "", tip)
        entry["folder"] = str(copy)
        _keep(entry, store)
        codes, addresses, needs = _settings(folder, copy)
        # PORT is what most apps listen to. NODE_ENV stays as the command sets it.
        given = {**codes, "PORT": str(_free_port())}
        if needs:
            entry["container"] = f"ultron-{ident.replace('_', '-')}"
            _keep(entry, store)
            database = _database(copy, entry["container"])
            url = database.pop("url")
            given |= {**database, **{name: url for name in addresses}}
        entry["code"] = CODE if codes else ""
        argv, _ = environment.runnable(argv, copy)
        run = commands.start(
            argv, copy, project_id=project["id"], kind="demo", timeout=LASTS_S,
            note="a demo of work that isn't merged", extra=given, store=store,
        )  # fmt: skip
        entry["run"] = run["id"]
        _keep(entry, store)
        end = time.time() + STARTS_IN_S
        while time.time() < end:
            time.sleep(0.4)
            run = commands.refresh(run, store)
            if run["state"] not in commands.LIVE:
                break
            ports = assign.ports_of(run)
            if ports and assign.answers(ports[0]):
                return {**entry, "ports": ports, "new": True}
        said = [x for x in commands.output(run, 2000).splitlines() if x.strip()][-1:]
        last = f" Its last line: {said[0].strip()[:200]}" if said else ""
        raise PreviewError(f"I started it, but it doesn't answer.{last}")
    except (PreviewError, commands.CommandError, OSError, RuntimeError) as exc:
        close(entry, store)
        raise PreviewError(str(exc)) from exc


def close(entry: dict[str, Any], store: ProjectStore | None = None) -> None:
    """End a demo and remove what was made for it."""
    from ultron.projects import delegate

    store = store or default_store()
    if run := store.get("runs", entry["run"]) if entry["run"] else None:
        commands.stop(run, store)
    project = store.get("projects", entry["project_id"])
    folder = Path(entry["folder"]) if entry["folder"] else None
    if entry["container"]:
        try:
            _docker(
                Path.home(), "rm", "-f", "-v", entry["container"], timeout=30
            )  # with the volume its image makes
        except PreviewError:
            logger.info("The demo's database ends by itself", exc_info=True)
    if folder is not None:
        try:
            delegate.remove_copy(folder, Path(project["path"]) if project else None)
        except (ValueError, OSError):
            logger.warning("Couldn't remove %s", folder, exc_info=True)
    _forget(entry, store)


def close_all(store: ProjectStore | None = None) -> int:
    store = store or default_store()
    found = _open(store)
    for entry in found:
        close(entry, store)
    return len(found)


def tidy(store: ProjectStore | None = None) -> None:
    """Clean up after demos that ended, by the hour, a stop or a crash."""
    store = store or default_store()
    for entry in _open(store):
        run = store.get("runs", entry["run"]) if entry["run"] else None
        if run is None:
            if time.time() - entry["at"] > 600:
                close(entry, store)
        elif commands.refresh(run, store)["state"] not in commands.LIVE:
            close(entry, store)


__all__ = ["CODE", "PreviewError", "close", "close_all", "start", "tidy"]
