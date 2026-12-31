"""What this PC can do, and another way when one way isn't there.

Reading, listing and searching are done by Ultron itself, so they work the same on
Windows, macOS and Linux whatever is installed. For other programs this module knows
which ones are here, which failed lately, and what can stand in for them.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ultron.projects import commands, files, policy, secrets

FORGET_S = 600.0  # a program that was missing may be installed later
_MISSING: dict[str, float] = {}
_SHELLS = ("pwsh", "powershell", "cmd", "bash", "zsh", "sh")
_KNOWN = (
    "git", "node", "npm", "npx", "pnpm", "yarn", "bun", "python", "python3", "py",
    "uv", "pip", "docker", "cargo", "go", "dotnet", "java", "mvn", "make", "rg",
)  # fmt: skip


class Unsupported(ValueError):
    """Ultron can't do this form of a command himself."""


# -- what is here ------------------------------------------------------------------


def available(name: str) -> str:
    """Where a program is, or ""."""
    if time.time() - _MISSING.get(name.lower(), 0) < FORGET_S:
        return ""
    return shutil.which(name) or ""


def note_missing(name: str) -> None:
    """Remember a program that isn't here, so it isn't tried again and again."""
    _MISSING[name.lower()] = time.time()


def look(folder: Path | None = None) -> dict[str, Any]:
    """The system, its shells and tools, and what the project's folder has."""
    found: dict[str, Any] = {
        "system": f"{platform.system()} {platform.release()}",
        "shells": [s for s in _SHELLS if available(s)],
        "tools": [t for t in _KNOWN if available(t)],
        "missing_lately": sorted(
            n for n, at in _MISSING.items() if time.time() - at < FORGET_S
        ),
        "built_in": sorted({c.__name__.strip("_") for c in _NATIVE.values()}),
    }
    if folder is not None and folder.is_dir():
        found["folder"] = str(folder)
        found["can_write"] = os.access(folder, os.W_OK)
        found["dependencies"] = dependencies(folder)
        found["settings"] = secrets.facts(folder)
    return found


def dependencies(folder: Path) -> str:
    """Whether the packages a project names seem to be installed."""
    if (folder / "package.json").is_file():
        return "installed" if (folder / "node_modules").is_dir() else "not installed"
    if (folder / "requirements.txt").is_file() or (folder / "uv.lock").is_file():
        there = any((folder / v).is_dir() for v in (".venv", "venv"))
        return "installed" if there else "no virtual environment"
    return "unknown"


def words(folder: Path | None = None) -> str:
    """One line for a model that is about to choose a command."""
    now = look(folder)
    text = (
        f"This PC runs {now['system']}. Installed: {', '.join(now['tools']) or 'none'}."
    )
    if now["missing_lately"]:
        text += f" Not here: {', '.join(now['missing_lately'])}."
    if "dependencies" in now:
        text += f" The project's packages: {now['dependencies']}."
    return text


# -- commands Ultron does himself ----------------------------------------------------


def place(value: str, folder: Path) -> Path:
    """A path in an approved folder. Env files are let through, to be described."""
    path = Path(value).expanduser()
    path = path if path.is_absolute() else folder / path
    real = path.resolve()
    if secrets.is_env(path) and secrets.is_env(real) and policy.is_approved(real):
        return real
    return files.locate(path)


def _split(args: list[str], takes: str = "") -> tuple[dict[str, str], list[str]]:
    """Options and the rest. *takes* are letters of options with a value."""
    options: dict[str, str] = {}
    rest: list[str] = []
    items = iter(args)
    for word in items:
        if word == "--":
            rest += list(items)
        elif re.fullmatch(r"-\d+", word):
            options["n"] = word[1:]
        elif word.startswith("--"):
            name, _, value = word[2:].partition("=")
            options[name.lower()] = value
        elif word.startswith("-") and len(word) > 1:
            letter = word[1]
            if letter in takes:
                options[letter] = word[2:] or next(items, "")
            else:
                options.update({c: "" for c in word[1:]})
        else:
            rest.append(word)
    return options, rest


def read_text(path: Path) -> str:
    """A text file, by whichever way works: another program may hold it open."""
    problems = []
    for way in (files.read, _read_with_program):
        try:
            return way(path)
        except files.FileError:
            raise  # not a text file, or not there: another way won't change that
        except OSError as exc:
            problems.append(exc.strerror or str(exc))
    raise files.FileError(f"I can't read {path.name}: {'; '.join(problems)}.")


def _read_with_program(path: Path) -> str:
    if os.name == "nt":
        shell = available("powershell") or available("pwsh")
        argv = [
            shell, "-NoProfile", "-NonInteractive", "-Command",
            "Get-Content -Raw -Encoding UTF8 -LiteralPath $env:ULTRON_READ",
        ]  # fmt: skip
    else:
        shell = available("cat")
        argv = [shell, str(path)]
    if not shell:
        raise OSError("no other way to read it here")
    try:
        done = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
            check=False,
            env=commands.safe_env({"ULTRON_READ": str(path)}),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise OSError("it took too long") from exc
    if done.returncode != 0:
        raise OSError(done.stderr.decode("utf-8", "replace").strip()[:200] or "failed")
    return done.stdout[: files.MAX_READ].decode("utf-8", "replace")


def _show(path: Path) -> str:
    return secrets.describe(path) if secrets.is_env(path) else read_text(path)


def _read(name: str, args: list[str], folder: Path) -> str:
    lower = [a.lower() for a in args]
    count = 0
    for flag in ("-totalcount", "-head", "-first", "-tail", "-last"):
        if flag in lower:  # PowerShell's way to write it
            at = lower.index(flag)
            count = int(args[at + 1]) if args[at + 1 : at + 2] else 0
            name = "tail" if flag in ("-tail", "-last") else "head"
            args = args[:at] + args[at + 2 :]
            break
    args = [a for a in args if a.lower() not in ("-path", "-literalpath", "-raw")]
    options, rest = _split(args, takes="n" if name in ("head", "tail") else "")
    if name in ("head", "tail"):
        wanted = options.get("n") or options.get("lines") or "10"
        count = count or int(re.sub(r"\D", "", wanted) or 10)
    if not rest:
        raise Unsupported("Say which file.")
    parts = []
    for value in rest[:10]:
        text = _show(place(value, folder))
        if count:
            lines = text.splitlines()
            text = "\n".join(lines[-count:] if name == "tail" else lines[:count])
        parts.append(f"{value}:\n{text}" if len(rest) > 1 else text)
    return "\n\n".join(parts)


def _list(name: str, args: list[str], folder: Path) -> str:
    lower = {a.lower() for a in args}
    deep = name == "tree" or bool(lower & {"-r", "-recurse", "/s", "-lr", "-ral"})
    rest = [
        a for a in args
        if not a.startswith("-") and not re.fullmatch(r"/[a-z](:\w+)?", a, re.I)
    ]  # fmt: skip
    path = place(rest[0] if rest else ".", folder)
    if path.is_file():
        return f"{path.name}, {path.stat().st_size} bytes"
    if deep:
        found = [p.relative_to(path).as_posix() for p in files.walk(path, limit=2000)]
        return "\n".join(found[:400]) or "It is empty."
    return "\n".join(files.listing(path)) or "It is empty."


def _pattern(text: str, plain: bool, ignore_case: bool) -> re.Pattern[str]:
    flags = re.I if ignore_case else 0
    # Repeats inside repeats can take for ever: those are searched as plain text.
    if plain or re.search(r"[+*}]\)*[+*{]|\([^)]*[+*{][^)]*\)[+*{?]", text):
        return re.compile(re.escape(text), flags)
    try:
        return re.compile(text.replace(r"\|", "|"), flags)
    except re.error:
        return re.compile(re.escape(text), flags)


def _search(name: str, args: list[str], folder: Path) -> str:
    if name == "findstr":
        flags = {a.lower() for a in args if a.startswith("/")}
        exact = next((a[3:] for a in args if a.lower().startswith("/c:")), "")
        rest = [a for a in args if not a.startswith("/")]
        text = exact or (rest.pop(0) if rest else "")
        plain, case, only = True, "/i" in flags, ""
        rest = [r for r in rest if "*" not in r]
        found = [text] if exact else text.split()
    elif name == "select-string":
        named = {"-pattern": "", "-path": ""}
        rest = []
        items = iter(args)
        for word in items:
            if word.lower() in named:
                named[word.lower()] = next(items, "")
            elif not word.startswith("-"):
                rest.append(word)
        text = named["-pattern"] or (rest.pop(0) if rest else "")
        rest = [r for r in [named["-path"], *rest] if r and "*" not in r]
        plain, case, only, found = False, True, "", [text]
    else:
        options, rest = _split(args, takes="eABCmg")
        text = options.get("e") or (rest.pop(0) if rest else "")
        plain, case = "F" in options, "i" in options or "ignore-case" in options
        only = options.get("include") or options.get("g") or ""
        found = [text]
    found = [f.strip("\"'") for f in found if f.strip("\"'")]
    if not found:
        raise Unsupported("Say what to search for.")
    if plain:
        found = [re.escape(f) for f in found]
        pattern = re.compile("|".join(found), re.I if case else 0)
    else:
        pattern = _pattern(found[0], False, case)
    hits: list[str] = []
    end = time.monotonic() + 20
    for value in rest or ["."]:
        root = place(value, folder)
        if root.is_file() and secrets.is_env(root):
            hits.append(secrets.describe(root))
            continue
        for path in [root] if root.is_file() else files.walk(root, depth=12):
            if only and not path.match(only.strip("\"'")):
                continue
            if time.monotonic() > end:
                return "\n".join([*hits, "[stopped after 20 seconds]"])
            try:
                if path.stat().st_size > 1_000_000:
                    continue
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            shown = path.relative_to(folder) if path.is_relative_to(folder) else path
            hits += [
                f"{shown.as_posix()}:{n}: {line.strip()[:200]}"
                for n, line in enumerate(lines, 1)
                if pattern.search(line[:500])
            ]
            if len(hits) >= 80:
                return "\n".join([*hits[:80], "[more: search for something narrower]"])
    return "\n".join(hits) or "Nothing found."


def _find(name: str, args: list[str], folder: Path) -> str:
    if any(a.startswith("-") and a in ("-exec", "-delete", "-ok", "-execdir", "-fprint")
           for a in args):  # fmt: skip
        raise Unsupported("I only find files with it.")
    if args and args[0][:1] == '"' or (args and args[0].startswith("/")):
        raise Unsupported("Windows' find searches text.")
    wanted = "*"
    for flag in ("-name", "-iname"):
        if flag in args[:-1]:
            wanted = args[args.index(flag) + 1].strip("\"'")
    root = place(args[0] if args and not args[0].startswith("-") else ".", folder)
    found = [
        p.relative_to(root).as_posix() for p in files.walk(root, depth=12)
        if p.match(wanted)
    ]  # fmt: skip
    return "\n".join(found[:300]) or "Nothing found."


def _where(name: str, args: list[str], folder: Path) -> str:
    names = [a for a in args if not a.startswith("-")]
    return "\n".join(f"{n}: {available(n) or 'not installed'}" for n in names[:20])


def _folder(name: str, args: list[str], folder: Path) -> str:
    return str(folder)


def _ports(name: str, args: list[str], folder: Path) -> str:
    """Who listens where. Only programs and ports, no connections."""
    import psutil

    try:
        found = psutil.net_connections(kind="inet")
    except psutil.Error as exc:
        raise Unsupported("The system doesn't show its ports to me.") from exc
    seen = set()
    for c in found:
        if c.status == psutil.CONN_LISTEN and c.laddr:
            try:
                who = psutil.Process(c.pid).name() if c.pid else "unknown"
            except psutil.Error:
                who = "unknown"
            seen.add((c.laddr.port, who, c.pid or 0))
    lines = [f"port {port}: {who} (process {pid})" for port, who, pid in sorted(seen)]
    return "\n".join(lines[:80]) or "Nothing listens."


def _processes(name: str, args: list[str], folder: Path) -> str:
    from ultron.projects.status import processes_in

    found = processes_in(folder)
    return "\n".join(
        f"{p['pid']} {p['name']}" + (f" on port {p['ports'][0]}" if p["ports"] else "")
        for p in found
    ) or "No program works in the project's folder."  # fmt: skip


_NATIVE: dict[str, Callable[[str, list[str], Path], str]] = {
    **dict.fromkeys(("cat", "type", "get-content", "gc", "head", "tail", "more",
                     "less", "bat"), _read),
    **dict.fromkeys(("ls", "dir", "get-childitem", "gci", "tree"), _list),
    **dict.fromkeys(("grep", "egrep", "rg", "ag", "findstr", "select-string", "sls"),
                    _search),
    "find": _find,
    **dict.fromkeys(("which", "where", "get-command"), _where),
    **dict.fromkeys(("pwd", "get-location"), _folder),
    **dict.fromkeys(("netstat", "ss", "lsof", "get-nettcpconnection"), _ports),
    **dict.fromkeys(("ps", "tasklist", "get-process"), _processes),
}  # fmt: skip
_SHELL_FLAGS = {
    "powershell": ("-command", "-c"), "pwsh": ("-command", "-c"), "cmd": ("/c",),
    "bash": ("-c", "-lc"), "sh": ("-c",), "zsh": ("-c",),
}  # fmt: skip


def unwrap(argv: list[str]) -> list[str]:
    """``cmd /c type x`` is ``type x``, when there is one plain command inside."""
    flags = _SHELL_FLAGS.get(commands.program(argv))
    if not flags:
        return argv
    at = next((n for n, a in enumerate(argv) if a.lower() in flags), 0)
    inner = argv[at + 1 :] if at else []
    if not inner:
        return argv
    try:
        found = commands.parse(inner[0] if len(inner) == 1 else inner)
    except commands.CommandError:
        return argv
    if any(re.search(r"[|;&<>`$]", word) for word in found):
        return argv
    return unwrap(found)


def native(argv: list[str], folder: Path) -> str | None:
    """Do a reading command without any program. None when it isn't one of those."""
    argv = unwrap(argv)
    does = _NATIVE.get(commands.program(argv))
    if does is None or any(a in ("-f", "--follow", "-Wait") for a in argv[1:]):
        return None
    name = {"sls": "select-string"}.get(commands.program(argv), commands.program(argv))
    policy.require("files_read")
    try:
        return secrets.hide(does(name, argv[1:], folder), folder)
    except Unsupported:
        return None
    except (IndexError, ValueError) as exc:
        if isinstance(exc, files.FileError):
            raise
        return None


# -- another program instead --------------------------------------------------------


def instead(argv: list[str], folder: Path) -> list[list[str]]:
    """Other ways to run the same thing when its program isn't here, best first."""
    name, rest = commands.program(argv), argv[1:]
    ways: list[list[str]] = []
    if re.fullmatch(r"(python|py)[\d.]*", name):
        ways += [[p, *rest] for p in _pythons(folder)]
    elif name in ("pip", "pip3"):
        ways += [[p, "-m", "pip", *rest] for p in _pythons(folder)]
    elif name == "docker-compose":
        ways.append(["docker", "compose", *rest])
    elif name == "npx" and rest and not rest[0].startswith("-"):
        ways += _local_tool(rest[0], rest[1:], folder)
    else:
        ways += _local_tool(name, rest, folder)
        if name in ("pytest", "ruff", "mypy", "black", "uvicorn", "flask", "alembic"):
            ways += [[p, "-m", name, *rest] for p in _pythons(folder)]
    good = []
    for way in ways:
        try:
            commands.resolve(way, folder)
        except commands.CommandError:
            continue
        if commands.program(way) != name or len(way) != len(argv) or "/" in way[0]:
            good.append(way)
    return good


def runnable(argv: list[str], folder: Path) -> tuple[list[str], str]:
    """A command that can start here, and what was changed about it, in words. Raises
    `commands.MissingProgram` when nothing here can do it."""
    try:
        if time.time() - _MISSING.get(argv[0].lower(), 0) >= FORGET_S:
            commands.resolve(argv, folder)
            return argv, ""
    except commands.MissingProgram:
        note_missing(argv[0])
    for way in instead(argv, folder):
        return way, f"{argv[0]} isn't here, so I used {' '.join(way[:3])}."
    raise commands.MissingProgram(argv[0])


def _pythons(folder: Path) -> list[str]:
    own = [".venv/Scripts/python.exe", "venv/Scripts/python.exe", ".venv/bin/python",
           "venv/bin/python"]  # fmt: skip
    found = [p for p in own if (folder / p).is_file()]
    return found + [p for p in ("python", "python3", "py") if available(p)]


def _local_tool(name: str, rest: list[str], folder: Path) -> list[list[str]]:
    ends = (".cmd", ".exe", "") if os.name == "nt" else ("",)
    return [
        [f"node_modules/.bin/{name}{end}", *rest] for end in ends
        if re.fullmatch(r"[\w.\-]+", name)
        and (folder / "node_modules" / ".bin" / f"{name}{end}").is_file()
    ][:1]  # fmt: skip


__all__ = [
    "available",
    "instead",
    "look",
    "native",
    "place",
    "note_missing",
    "read_text",
    "runnable",
    "unwrap",
    "words",
]
