"""Repairs outside the code: packages, ports, settings and the project's database.

Each function returns ways to repair a failure as they fit the PC right now. A way
only touches what belongs to the project: its settings file, its Docker file and the
services in it, and programs that run in its folder. Other databases and programs on
the PC are never stopped or changed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote, unquote, urlsplit

import psutil

from ultron.autonomy import processes
from ultron.projects import commands, failures, files, git, policy, secrets


class Way(NamedTuple):
    key: str  # a way is tried once for each assignment
    plan: str  # what it will do, for the record
    do: Callable[[], str]  # does it, and says what was done


class CantRepair(RuntimeError):
    """A repair that didn't work out. The text says why."""


_DATABASE = {
    "postgres": 5432, "postgresql": 5432, "mysql": 3306, "mariadb": 3306,
    "redis": 6379, "rediss": 6379, "mongodb": 27017, "amqp": 5672,
}  # fmt: skip
_LOCAL = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
COMPOSE = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
_DOCKER_PROCESS = re.compile(r"docker|wslrelay|vpnkit|rootlessport|containerd", re.I)


# -- settings ------------------------------------------------------------------------


def change_setting(file: Path, name: str, value: str) -> None:
    """Change or add one setting. The old file is kept in Ultron's own history."""
    if not (policy.is_approved(file) and secrets.is_env(file)) or re.search(
        r"[\r\n]", value
    ):
        raise CantRepair("I can't change that settings file.")
    old = file.read_bytes().decode("utf-8") if file.exists() else ""
    line = re.compile(
        rf"^(\s*(?:export\s+)?{re.escape(name)}\s*=[ \t]*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s#]*)",
        re.M,
    )
    if match := line.search(old):
        quoted = match[2][:1] if match[2][:1] in ("'", '"') else ""
        new = old[: match.start(2)] + quoted + value + quoted + old[match.end(2) :]
    else:
        ending = "\r\n" if "\r\n" in old else "\n"
        gap = ending if old and not old.endswith("\n") else ""
        new = f"{old}{gap}{name}={value}{ending}"
    files.write(file, new, overwrite=True)


def _connections(folder: Path) -> list[dict[str, Any]]:
    """Addresses of databases on this PC in the project's settings. Holds secrets."""
    found = []
    for file in secrets.env_files(folder):
        for name, value in secrets.values(file).items():
            try:
                url = urlsplit(value) if "://" in value else None
                port = url.port if url else None
            except ValueError:
                continue
            kind = url.scheme.split("+")[0].lower() if url else ""
            if url and kind in _DATABASE and (url.hostname or "").lower() in _LOCAL:
                found.append({
                    "file": file, "name": name, "value": value, "kind": kind,
                    "port": port or _DATABASE[kind], "user": unquote(url.username or ""),
                    "password": unquote(url.password or ""),
                    "database": url.path.strip("/"),
                })  # fmt: skip
    return found


def _with(value: str, *, port: int = 0, user: str = "", password: str = "") -> str:
    """The same address with another port or login."""
    url = urlsplit(value)
    login, _, place = url.netloc.rpartition("@")
    if user:
        login = f"{quote(user, safe='')}:{quote(password, safe='')}"
    if port:
        host = place.rsplit(":", 1)[0] if re.search(r":\d+$", place) else place
        place = f"{host}:{port}"
    return url._replace(netloc=f"{login}@{place}" if login else place).geturl()


def _settings(folder: Path, failure: failures.Failure) -> list[Way]:
    example, target = secrets.sample(folder), folder / ".env"
    if example is None:
        return []
    if not target.exists():

        def copy() -> str:
            shutil.copyfile(example, target)
            if git.is_repo(folder) and not git.try_git(folder, "check-ignore", ".env"):
                # A settings file must never slip into a commit.
                target.unlink()
                raise CantRepair(
                    "The project has no .env, and Git doesn't ignore that name, so I "
                    "didn't make one."
                )
            return f"made the missing .env from {example.name}"

        return [Way("env-copy", f"make .env from {example.name}", copy)]
    name = failure.about
    value = secrets.values(example).get(name, "")
    from ultron.server.ultron_safety import _name_names_a_secret

    if name and value and not _name_names_a_secret(name):

        def add() -> str:
            change_setting(target, name, value)
            return f"added the missing setting {name}, as in {example.name}"

        return [Way(f"env-add:{name}", f"add {name} to .env", add)]
    return []


# -- packages --------------------------------------------------------------------------


def restore_command(folder: Path) -> list[str]:
    """The command that installs exactly what the project lists."""
    if (folder / "package.json").is_file():
        if (folder / "pnpm-lock.yaml").exists():
            return ["pnpm", "install", "--frozen-lockfile"]
        if (folder / "yarn.lock").exists():
            return ["yarn", "install", "--frozen-lockfile"]
        lock = (folder / "package-lock.json").exists()
        return ["npm", "ci" if lock else "install"]
    if (folder / "uv.lock").exists():
        return ["uv", "sync", "--frozen"]
    if (folder / "requirements.txt").is_file():
        from ultron.projects.registry import _python

        return [*_python(folder), "-m", "pip", "install", "-r", "requirements.txt"]
    return []


def _listed(folder: Path, package: str) -> bool:
    """Whether the project itself asks for a package."""
    if not package:
        return True
    texts = []
    for name in ("package.json", "requirements.txt", "pyproject.toml"):
        try:
            texts.append((folder / name).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    parts = package.split("/")
    name = "/".join(parts[: 2 if package.startswith("@") else 1]).split(".")[0]
    return bool(
        re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", "\n".join(texts), re.I)
    )


# -- ports -----------------------------------------------------------------------------


def listening(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except OSError:
            continue
    return False


def holders(port: int) -> list[psutil.Process]:
    """Programs that listen on a port."""
    found = {}
    try:
        for c in psutil.net_connections(kind="inet"):
            if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port:
                if c.pid:
                    found[c.pid] = psutil.Process(c.pid)
    except psutil.Error:
        pass
    return list(found.values())


def _name(process: psutil.Process) -> str:
    try:
        return process.name()
    except psutil.Error:
        return "a program"


def _of_project(process: psutil.Process, folder: Path) -> bool:
    try:
        return Path(process.cwd()).resolve().is_relative_to(folder.resolve())
    except (psutil.Error, OSError, ValueError):
        return False


def _own_ports(folder: Path, commands_: str = "") -> set[int]:
    """Ports the project means to use itself, also while nothing listens there."""
    texts = [commands_, *commands.scripts(folder).values()]
    for file in secrets.env_files(folder):
        for name, value in secrets.values(file).items():
            if "://" in value or "PORT" in name.upper():
                texts.append(value.rpartition("@")[2])
    compose = _compose_file(folder)
    if compose:
        texts.append(compose.read_text(encoding="utf-8", errors="replace"))
    return {int(n) for t in texts for n in re.findall(r"(?<!\d)\d{2,5}(?!\d)", t)}


def free_port(near: int, avoid: set[int] | None = None) -> int:
    start = near + 10_000 if near < 20_000 else near + 1
    for port in range(start, min(start + 300, 65_000)):
        if port in (avoid or ()) or listening(port):
            continue
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("0.0.0.0", port))  # noqa: S104 -- only to see if it is free
            return port
        except OSError:
            continue
    raise CantRepair("I found no free port.")


def _port(folder: Path, failure: failures.Failure, avoid: set[int]) -> list[Way]:
    named = failure.about or secrets.values(folder / ".env").get("PORT", "")
    port = int(named) if named.isdigit() else 0
    if not port:
        return []
    held = holders(port)
    mine = [p for p in held if _of_project(p, folder)]
    if mine:

        def stop() -> str:
            for p in mine:
                processes.stop_tree(p.pid, p.create_time())
            if listening(port):
                raise CantRepair(f"Port {port} is still in use.")
            return f"stopped an older copy of the app that held port {port}"

        return [Way(f"port-stop:{port}", f"stop the older copy on port {port}", stop)]
    file = folder / ".env"
    if secrets.values(file).get("PORT") == str(port):

        def move() -> str:
            new = free_port(port, avoid)
            change_setting(file, "PORT", str(new))
            return (
                f"moved the app from port {port}, which another program uses, to {new}"
            )

        return [Way(f"port-move:{port}", "give the app another port", move)]
    return []


# -- the project's own database, in Docker --------------------------------------------


def _docker(folder: Path, *args: str, timeout: float = 60) -> str:
    argv = commands.resolve(["docker", *args], folder)
    try:
        done = subprocess.run(
            argv, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
            env=commands.safe_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise CantRepair(f"Docker took longer than {timeout:.0f} seconds.") from exc
    if done.returncode != 0:
        said = secrets.hide((done.stderr or done.stdout).strip()[-400:], folder)
        raise CantRepair(f"Docker says: {said}")
    return done.stdout


def _compose_file(folder: Path) -> Path | None:
    return next((folder / n for n in COMPOSE if (folder / n).is_file()), None)


def _service(folder: Path, kind: str) -> dict[str, Any] | None:
    """The project's own service for this kind of database. Holds secrets."""
    config = json.loads(_docker(folder, "compose", "config", "--format", "json"))
    for name, service in (config.get("services") or {}).items():
        for port in service.get("ports") or []:
            if port.get("target") == _DATABASE[kind] and port.get("published"):
                env = service.get("environment") or {}
                return {"name": name, "port": int(port["published"]),
                        "target": port["target"], "env": env}  # fmt: skip
    return None


def _running(folder: Path, service: str) -> bool:
    out = _docker(folder, "compose", "ps", "-a", "--format", "json").strip()
    rows = json.loads(out) if out.startswith("[") else [
        json.loads(x) for x in out.splitlines() if x.strip()
    ]  # fmt: skip
    return any(
        r.get("Service") == service and r.get("State") == "running" for r in rows
    )


def _up(folder: Path, service: str, port: int) -> None:
    _docker(folder, "compose", "up", "-d", service, timeout=900)
    end = time.monotonic() + 60
    while time.monotonic() < end:
        if _running(folder, service) and listening(port):
            time.sleep(3)  # a new database takes connections before it is set up
            return
        time.sleep(1)
    raise CantRepair(f"The project's {service} service didn't come up.")


def _move_service(folder: Path, service: dict[str, Any], new: int) -> None:
    """Give a service another port on this PC, and prove that nothing else changed."""
    path = _compose_file(folder)
    if path is None:
        raise CantRepair("There is no Docker file to change.")
    old, target = service["port"], service["target"]
    text = path.read_bytes().decode("utf-8")
    before = json.loads(_docker(folder, "compose", "config", "--format", "json"))
    by_name = re.search(rf"\$\{{(\w+):?-{old}\}}:{target}\b", text)
    if by_name:
        change_setting(folder / ".env", by_name[1], str(new))
    else:
        block = re.search(
            rf"^([ \t]+){re.escape(service['name'])}:[ \t]*\r?\n(?:(?:\1[ \t]+.*|[ \t]*)\r?\n?)*",
            text, re.M,
        )  # fmt: skip
        if not block:
            raise CantRepair(f"I couldn't find {service['name']} in {path.name}.")
        inside, count = re.subn(
            rf"(?<![\d.]){old}(?=:{target}\b)|(?<=published: ){old}\b"
            rf"|(?<=published: [\"']){old}\b",
            str(new), block[0],
        )  # fmt: skip
        if count != 1:
            raise CantRepair(f"I couldn't tell where {path.name} sets port {old}.")
        files.write(
            path, text[: block.start()] + inside + text[block.end() :], overwrite=True
        )
    after = json.loads(_docker(folder, "compose", "config", "--format", "json"))
    for port in after["services"][service["name"]].get("ports") or []:
        if port.get("target") == target and str(port.get("published")) == str(new):
            port["published"] = str(old)
    if after != before:
        files.undo()
        raise CantRepair(f"Changing {path.name} would have changed more than the port.")


def _follow_sample(folder: Path, main: dict[str, Any], new: int) -> str:
    """The example file gets the same port, or a fresh copy would fail again. Says
    where else the old one is written."""
    example = secrets.sample(folder)
    for name, value in secrets.values(example).items() if example else ():
        try:
            url = urlsplit(value)
            if url.scheme.split("+")[0] == main["kind"] and url.port == main["port"]:
                change_setting(example, name, _with(value, port=new))
        except ValueError:
            continue
    try:
        readme = (folder / "README.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if re.search(rf"(?<!\d){main['port']}(?!\d)", readme):
        return f" (README.md still names port {main['port']})"
    return ""


def _database(folder: Path, failure: failures.Failure, avoid: set[int]) -> list[Way]:
    known = _connections(folder)
    fits = [
        c for c in known
        if (failure.kind == failures.LOGIN and c["user"] == failure.about)
        or (failure.about and failure.about.endswith(f":{c['port']}"))
    ]  # fmt: skip
    if not (fits or known) or _compose_file(folder) is None:
        return []
    main = (fits or known)[0]
    same = [c for c in known if (c["kind"], c["port"]) == (main["kind"], main["port"])]
    try:
        _docker(folder, "info", "--format", "{{.ServerVersion}}", timeout=30)
    except commands.CommandError:
        return []
    except CantRepair:
        return [Way("docker-start", "start Docker", lambda: _start_docker(folder))]
    try:
        service = _service(folder, main["kind"])
        running = service is not None and _running(folder, service["name"])
    except (CantRepair, ValueError, KeyError):
        return []
    if service is None:
        return []
    name, port = service["name"], service["port"]

    def follow(new: int) -> None:
        for c in same:
            if c["port"] != new:
                change_setting(c["file"], c["name"], _with(c["value"], port=new))

    def start() -> str:
        follow(port)
        _up(folder, name, port)
        return f"started the project's own {name} service on port {port}"

    def move() -> str:
        new = free_port(port, avoid)
        _move_service(folder, service, new)
        follow(new)
        left = _follow_sample(folder, main, new)
        _up(folder, name, new)
        return (
            f"found that another program uses port {port}, so the app reached the wrong "
            f"database. I moved the project's own {name} to port {new} in "
            f"{_compose_file(folder).name} and .env, and started it{left}"  # type: ignore[union-attr]
        )

    def point() -> str:
        follow(port)
        return f"pointed the settings to port {port}, where the project's {name} runs"

    foreign = [p for p in holders(port) if not _DOCKER_PROCESS.search(_name(p))]
    if foreign or (not running and listening(port)):
        return [Way(f"db-move:{name}", f"give {name} a port of its own", move)]
    if not running:
        return [Way(f"db-start:{name}", f"start the project's {name}", start)]
    if main["port"] != port:
        return [Way(f"db-port:{name}", f"use port {port} for {name}", point)]
    ways = []
    env = service["env"]
    user = env.get("POSTGRES_USER") or env.get("MYSQL_USER") or ""
    password = env.get("POSTGRES_PASSWORD") or env.get("MYSQL_PASSWORD") or ""
    if (
        failure.kind == failures.LOGIN and user and password
        and (user, password) != (main["user"], main["password"])
    ):  # fmt: skip

        def login() -> str:
            for c in same:
                new = _with(c["value"], user=user, password=password)
                change_setting(c["file"], c["name"], new)
            return f"gave the app the login that its own {name} service is set up with"

        ways.append(Way(f"db-login:{name}", f"use the login of {name}", login))
    if failure.kind == failures.SERVICE:

        def wait() -> str:
            _up(folder, name, port)
            return f"waited until the project's {name} answered"

        ways.append(Way(f"db-wait:{name}", f"wait for {name}", wait))
    return ways


def _start_docker(folder: Path) -> str:
    try:
        _docker(folder, "desktop", "start", timeout=180)
    except CantRepair:
        program = (
            Path(os.environ.get("ProgramFiles", ""))
            / "Docker/Docker/Docker Desktop.exe"
        )
        if not program.is_file():
            raise
        subprocess.Popen(
            [str(program)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )  # fmt: skip
    end = time.monotonic() + 120
    while time.monotonic() < end:
        try:
            _docker(folder, "info", "--format", "{{.ServerVersion}}", timeout=20)
            return "started Docker"
        except CantRepair:
            time.sleep(3)
    raise CantRepair("Docker didn't start.")


# -- the choice --------------------------------------------------------------------------


def ways(
    folder: Path,
    failure: failures.Failure,
    run: Callable[[list[str], str], str],
    before: dict[str, str] | None = None,
    declared: str = "",
) -> list[Way]:
    """What could repair this without changing code, best first. *run* runs one of the
    project's commands to its end and raises CantRepair when it fails."""
    found: list[Way] = []
    kind = failure.kind
    avoid = _own_ports(folder, declared)
    if kind in (failures.MISSING_PACKAGE, failures.MISSING_PROGRAM):
        restore = restore_command(folder)
        if restore and policy.mode("dependencies") != policy.DENY and (
            kind == failures.MISSING_PROGRAM or _listed(folder, failure.about)
        ):  # fmt: skip
            found.append(Way(
                "packages", "install the packages the project lists",
                lambda: run(restore, "installed the packages the project lists"),
            ))  # fmt: skip
    if kind == failures.PORT:
        found += _port(folder, failure, avoid)
    if kind in (failures.SERVICE, failures.LOGIN):
        found += _database(folder, failure, avoid)
    if kind == failures.NO_TABLES and _connections(folder):
        names = [
            n for n in commands.scripts(folder)
            if re.fullmatch(r"(db[:-])?migrat(e|ions?)([:-](run|up|latest|dev))?", n)
            and commands.safe_script(folder, n, before)
        ]  # fmt: skip
        found += [
            Way(f"migrate:{n}", f"run the project's own {n} script",
                lambda n=n: run(["npm", "run", n], f"set up the tables with {n}"))
            for n in names[:2]
        ]  # fmt: skip
    if kind in (failures.SETTING, failures.LOGIN, failures.SERVICE):
        found += _settings(folder, failure)
    return found


__all__ = [
    "COMPOSE",
    "CantRepair",
    "Way",
    "change_setting",
    "free_port",
    "holders",
    "listening",
    "restore_command",
    "ways",
]
