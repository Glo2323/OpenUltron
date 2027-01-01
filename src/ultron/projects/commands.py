"""Which commands may run, and how they run.

A command is a list of words, never shell text. `classify` decides which
permission it needs; `start` hands it to a detached supervisor that records the
process, its log, its end and its exit code in the projects database. So a run
outlives the window and the server, and nothing is called running without a
live process behind it.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path, PurePath
from typing import Any

from ultron.autonomy import processes
from ultron.core.paths import get_data_dir
from ultron.projects import policy
from ultron.projects.store import ProjectStore, default_store, new_id

QUEUED, RUNNING, PASSED, FAILED = "queued", "running", "passed", "failed"
TIMED_OUT, STOPPED, LOST = "timed_out", "stopped", "lost"
LIVE = (QUEUED, RUNNING)
START_GRACE_S = 20.0  # how long a supervisor may take to say it is there

# These change who may do what on the PC, or can't be taken back. No approval
# in a chat is enough: the user does them by hand.
_NEVER = {
    "sudo", "su", "doas", "runas", "gsudo", "pkexec", "format", "diskpart", "mkfs",
    "fdisk",
    "bcdedit", "vssadmin", "wbadmin", "takeown", "icacls", "cacls", "reg", "regedit",
    "schtasks", "sc", "netsh", "secedit", "auditpol", "manage-bde", "cipher", "dd",
    "shutdown", "useradd", "usermod", "passwd", "visudo", "setx", "wmic", "mshta",
    "regsvr32", "rundll32", "certutil", "bitsadmin", "cmdkey", "security",
}  # fmt: skip
_PUBLISH = [
    ("git", "push"), ("npm", "publish"), ("pnpm", "publish"), ("yarn", "publish"),
    ("yarn", "npm"), ("cargo", "publish"), ("uv", "publish"), ("poetry", "publish"),
    ("docker", "push"), ("gh",), ("twine",), ("vercel",), ("netlify",), ("fly",),
    ("flyctl",), ("wrangler",), ("heroku",), ("firebase",), ("kubectl",), ("helm",),
    ("terraform",), ("aws",), ("az",), ("gcloud",), ("ssh",), ("scp",), ("rsync",),
]  # fmt: skip
_INSTALL = [
    ("npm", "install"), ("npm", "i"), ("npm", "ci"), ("npm", "add"),
    ("pnpm", "install"),
    ("pnpm", "add"), ("pnpm", "i"), ("yarn", "install"), ("yarn", "add"),
    ("pip", "install"), ("pip3", "install"), ("uv", "add"), ("uv", "sync"),
    ("uv", "pip"), ("poetry", "install"), ("poetry", "add"), ("cargo", "add"),
    ("cargo", "install"), ("bun", "install"), ("bun", "add"), ("composer", "install"),
    ("bundle", "install"), ("go", "get"),
]  # fmt: skip
_GIT_READ = {
    "status", "diff", "log", "show", "blame", "shortlog", "rev-parse", "ls-files",
    "describe",
}  # fmt: skip
# Options that make a reading Git command write a file or start a program.
# "--no-index" and "--contents" read files anywhere on the PC.
_GIT_UNSAFE = re.compile(
    r"^(--output|--ext-diff|--textconv|--exec|-O|--open-files|--no-index|--contents)"
)
_BATCH_UNSAFE = re.compile(r"[&|<>^%!\"\r\n]")


# Programs that run other programs: what they are given counts as well.
_WRAPPERS = {
    "cmd", "powershell", "pwsh", "bash", "sh", "zsh", "dash", "wsl", "env", "start",
    "nohup", "xargs", "nice", "timeout", "busybox", "conhost", "forfiles",
}  # fmt: skip
_NEVER_TEXT = re.compile(
    r"set-mppreference|add-mppreference|set-executionpolicy|disable-uac|"
    r"set-netfirewall|stop-service|set-service|remove-computer|clear-eventlog|"
    r"start-process\b.*-verb|-e(nc|ncodedcommand)?\s+[a-z0-9+/=]{16,}|enablelua",
    re.I,
)


class CommandError(ValueError):
    """A command that can't run. The text is shown to the user."""


class MissingProgram(CommandError):
    """The program isn't on this PC. Another one may do the same."""

    def __init__(self, name: str) -> None:
        super().__init__(f"“{name}” isn't installed, or isn't on the PATH.")
        self.name = name


def parse(command: str | list[str]) -> list[str]:
    if isinstance(command, list):
        words = [str(w) for w in command]
    else:
        if re.search(r"[\r\n]", command):
            raise CommandError("One command at a time, on one line.")
        try:
            # On Windows a backslash is part of a path, not an escape.
            words = shlex.split(command, posix=os.name != "nt")
        except ValueError as exc:
            raise CommandError(f"I can't read that command: {exc}.") from exc
        if os.name == "nt":
            words = [
                w[1:-1] if len(w) > 1 and w[0] == w[-1] and w[0] in "\"'" else w
                for w in words
            ]
    if not words or not words[0].strip():
        raise CommandError("There is no command to run.")
    if any("\0" in w for w in words) or len(words) > 200:
        raise CommandError("That command isn't valid.")
    if not isinstance(command, list) and any(
        w in {"|", "||", "&&", "&", ";", ">", ">>", "<", "2>", "2>&1"} for w in words
    ):
        raise CommandError(
            "I run single commands, without pipes, redirects or chains. Give me one "
            "at a time."
        )
    return words


def program(argv: list[str]) -> str:
    """The plain name of what would run: C:\\x\\npm.cmd -> npm."""
    name = PurePath(argv[0].replace("\\", "/")).name.lower()
    return re.sub(r"\.(exe|cmd|bat|com|ps1)$", "", name)


def _starts(words: list[str], prefix: tuple[str, ...]) -> bool:
    return tuple(words[: len(prefix)]) == prefix


def classify(argv: list[str], project: dict[str, Any] | None = None) -> str:
    """The permission this command needs. Raises CommandError when it may never run."""
    name = program(argv)
    # "python -m pip install" is pip, "git -C x push" is still a push.
    words = [name, *(a.lower() for a in argv[1:])]
    if re.fullmatch(r"(python|py)[\d.]*", name) and words[1:2] == ["-m"]:
        words = words[2:]
    inner = re.split(r"[\s;&|()\"'`]+", " ".join(argv[1:]).lower())
    if (
        name in _NEVER
        or (words and words[0] in _NEVER)
        or (name in _WRAPPERS and _NEVER & {program([w]) for w in inner if w})
        or _NEVER_TEXT.search(" ".join(argv))
    ):
        raise CommandError(
            f"“{name}” can change how this PC is protected or can't be undone, so "
            "I won't run it. Please do that yourself."
        )
    own = [_run_form(c) for c in ((project or {}).get("commands") or {}).values()]
    if _run_form(argv) in own or _only_looks(argv):
        return "commands"
    if name == "git":
        sub = next((w for w in words[1:] if not w.startswith("-")), "")
        if "push" in words[1:]:
            return "publish"
        if (
            words[1:2] == [sub]  # no global option before it, such as -c alias
            and sub in _GIT_READ
            and not any(_GIT_UNSAFE.match(a) for a in argv[2:])
        ):
            return "commands"
        return "other_commands"
    if any(_starts(words, p) for p in _PUBLISH) or {"deploy", "publish"} & {
        w.split(":")[0] for w in words[1:]
    }:
        return "publish"
    if any(_starts(words, p) for p in _INSTALL):
        return "dependencies"
    return "other_commands"


def _run_form(argv: list[str]) -> list[str]:
    """``npm test`` and ``npm start`` are short for ``npm run ...``."""
    if (
        argv
        and argv[0] in ("npm", "pnpm", "yarn")
        and argv[1:] in (["test"], ["start"])
    ):
        return [argv[0], "run", argv[1]]
    return argv


_VERSIONED = {
    "git", "node", "npm", "npx", "pnpm", "yarn", "bun", "python", "python3", "py", "uv",
    "pip", "docker", "cargo", "rustc", "go", "dotnet", "java", "mvn", "make", "tsc",
}  # fmt: skip


# Some apps change things on a GET. Addresses that sound like it aren't just looking.
ACTS = re.compile(
    r"log-?out|sign-?out|delete|remove|reset|clear|purge|cron|trigger|send|run|stop|"
    r"start|shutdown|callback|unsubscribe|confirm|approve|pay|checkout",
    re.I,
)
_CURL_LOOKS = {
    "-s", "-S", "-sS", "-i", "-I", "-v", "-f", "-fsS", "--silent", "--include",
    "--head",
}  # fmt: skip
_OWN_PAGE = re.compile(
    r"(?:http://)?(?:localhost|127\.0\.0\.1|\[::1\]):\d{1,5}(?:/[\w./?=&%~+,-]*)?", re.I
)


def _only_looks(argv: list[str]) -> bool:
    """A command that can only tell something, whatever the project holds."""
    first, rest = argv[0].lower(), [a.lower() for a in argv[1:]]
    if "/" in first or "\\" in first:
        return False
    name = program(argv)
    if name in _VERSIONED and rest in (["--version"], ["-v"], ["version"]):
        return True
    if name == "docker":
        return rest[:1] in (["ps"], ["images"]) or rest[:2] == ["compose", "ps"]
    if name in ("npm", "pnpm", "yarn"):
        return rest[:1] in (["ls"], ["list"], ["outdated"])
    if name in ("pip", "pip3"):
        return rest[:1] in (["list"], ["show"], ["freeze"])
    if name == "curl":
        # Asking an app on this PC for a page. Nothing is sent, saved or followed.
        asked = [w for w in argv[1:] if w not in _CURL_LOOKS]
        return (
            len(asked) == 1
            and bool(_OWN_PAGE.fullmatch(asked[0]))
            and not ACTS.search(asked[0])
        )
    if name == "git":
        return (
            rest in (["branch"], ["remote", "-v"], ["stash", "list"])
            or rest[:1] == ["branch"]
            and all(a in ("-a", "-v", "-vv", "-r", "--show-current") for a in rest[1:])
        )
    return False


# Names and contents of scripts that reach beyond the project, or throw things away.
_FAR = re.compile(
    r"deploy|publish|release|\bpush\b|\bprod(uction)?\b(?!\w*=)|reset|drop|destroy|wipe|purge|"
    r"\bssh\b|\bscp\b|rsync|\bcurl\b|\bwget\b|invoke-webrequest|\brm\b|rimraf|rmdir|"
    r"remove-item|\bdel\b|down -v|force|sudo|kubectl|terraform|vercel|netlify|\baws\b",
    re.I,
)
_DEV_TOOLS = {
    "tsc", "eslint", "prettier", "vitest", "jest", "mocha", "ruff", "mypy", "pytest",
    "black", "vite", "playwright",
}  # fmt: skip


def scripts(folder: Path) -> dict[str, str]:
    """The scripts a package.json names."""
    import json

    try:
        data = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        found = data.get("scripts") if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in (found or {}).items() if isinstance(v, str)}


def safe_script(folder: Path, name: str, before: dict[str, str] | None = None) -> bool:
    """Whether a script stays in the project. *before* are the scripts as they were
    when the user gave the task: one that has changed since isn't theirs."""
    now = scripts(folder)
    if name not in now:
        return False
    for part in (name, f"pre{name}", f"post{name}"):
        text = now.get(part, "")
        if _FAR.search(part) or _FAR.search(text):
            return False
        if before is not None and before.get(part, "") != text:
            return False
    return True


def routine(
    argv: list[str],
    project: dict[str, Any],
    before: dict[str, str] | None = None,
) -> bool:
    """Whether a command is ordinary work inside this project, which one approval of
    the whole task covers. What reaches further is always asked for by itself."""
    folder = Path(project["path"])
    if classify(argv, project) in ("commands",):
        return True
    if classify(argv, project) == "publish":
        return False
    name, rest = program(argv), argv[1:]
    if "/" in argv[0] or "\\" in argv[0]:
        return False  # a program somebody put there
    for word in rest:
        value = word.split("=", 1)[-1]
        if re.match(r"[a-z]:[\\/]|[\\/~]", value, re.I) or ".." in value:
            inside = (folder / Path(value).expanduser()).resolve()
            if not inside.is_relative_to(folder.resolve()):
                return False
    if name in ("python", "python3", "py") and rest[:1] == ["-m"] and len(rest) > 1:
        name, rest = rest[1], rest[2:]
        if name == "pip":
            return rest == ["install", "-r", "requirements.txt"]
    if name == "npx" and rest:
        name, rest = rest[0], rest[1:]
        if not (folder / "node_modules" / ".bin" / name).exists():
            return False  # npx would download it
    if name in _DEV_TOOLS:
        return True
    if name in ("npm", "pnpm", "yarn"):
        plain = [w for w in rest if not w.startswith("-")]
        if plain[:1] == ["run"] and len(plain) > 1:
            return safe_script(folder, plain[1], before)
        if plain in (["ci"], ["install"], ["i"]):  # what the project itself lists
            return not any(w in ("-g", "--global", "--force") for w in rest)
        return rest in (["test"], ["start"]) and safe_script(folder, rest[0], before)
    if name == "uv":
        return rest in (["sync"], ["sync", "--frozen"])
    if name == "docker":
        sub = [w for w in rest if w not in ("-d", "--wait", "--no-deps")]
        return sub[:2] in (["compose", "up"], ["compose", "start"], ["compose", "stop"],
                           ["compose", "logs"], ["compose", "restart"]) and not any(
            w.startswith("-") for w in sub[2:]
        )  # fmt: skip
    if name == "git":
        return rest[:1] in (["add"], ["commit"]) and "--amend" not in rest
    if name in ("node", "python", "python3", "py") and rest:
        from ultron.projects import git

        # Only the project's own file, as it was committed.
        known = git.try_git(folder, "ls-files", "--", rest[0])
        return bool(known) and not git.try_git(
            folder, "status", "--porcelain", "--", rest[0]
        )
    return False


def resolve(argv: list[str], cwd: Path) -> list[str]:
    """The program's real path, so that nothing in *cwd* can stand in for it."""
    first = argv[0]
    if PurePath(first).is_absolute():
        found = first if Path(first).is_file() else None
    elif "/" in first or "\\" in first:
        # Not resolved: a virtual environment's python is a link that must stay one.
        candidate = os.path.abspath(cwd / first)
        found = candidate if os.path.isfile(candidate) else None
    else:
        found = shutil.which(first)
        if found and Path(found).resolve().parent == cwd.resolve():
            found = None  # Windows looks in the current folder first
    if not found:
        raise MissingProgram(first)
    # A .cmd file goes through cmd.exe, which reads these signs as commands.
    if found.lower().endswith((".cmd", ".bat")) and any(
        _BATCH_UNSAFE.search(a) for a in argv[1:]
    ):
        raise CommandError("That command has signs in it that Windows would run.")
    return [found, *argv[1:]]


EXTRA = "ULTRON_RUN_ENV"


def safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """This environment without keys, tokens and passwords."""
    from ultron.server.ultron_safety import _name_names_a_secret

    # GIT_CONFIG_* is one set (count, keys, values): dropping part of it breaks Git.
    env = {
        k: v
        for k, v in os.environ.items()
        if not _name_names_a_secret(k) and not k.startswith("GIT_CONFIG")
    }
    env.pop("PYTHONPATH", None)
    env.pop("VIRTUAL_ENV", None)
    env.pop(EXTRA, None)
    return {**env, "PYTHONUNBUFFERED": "1", **(extra or {})}


# -- runs ------------------------------------------------------------------------


def start(
    argv: list[str],
    cwd: Path,
    *,
    project_id: str = "",
    kind: str = "command",
    timeout: float = 600,
    head: str = "",
    dirty: str = "",
    note: str = "",
    extra: dict[str, str] | None = None,
    store: ProjectStore | None = None,
) -> dict[str, Any]:
    """Queue a command and start its supervisor. Returns the run at once. *extra* are
    environment variables for it, which are written nowhere."""
    if policy.stopped():
        raise CommandError("Everything is stopped. Release the emergency stop first.")
    store = store or default_store()
    if not cwd.is_dir():
        raise CommandError(f"There is no folder {cwd}.")
    real = resolve(argv, cwd)
    run_id = new_id("run")
    log = get_data_dir() / "run-logs" / f"{run_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    store.insert(
        "runs",
        id=run_id,
        project_id=project_id,
        kind=kind,
        argv=real,
        cwd=str(cwd),
        state=QUEUED,
        timeout=float(timeout),
        head=head,
        dirty=dirty,
        note=note,
        log=str(log),
        created=time.time(),
    )
    flags: dict[str, Any] = {}
    if os.name == "nt":
        flags["creationflags"] = (
            subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        flags["start_new_session"] = True
    try:
        # -P: the project's folder must not be able to replace Ultron's modules.
        proc = subprocess.Popen(
            [
                sys.executable,
                "-P",
                "-m",
                "ultron.projects.supervisor",
                run_id,
                str(store.path),
            ],
            cwd=str(get_data_dir()),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**os.environ, EXTRA: json.dumps(extra or {})},
            **flags,
        )
    except OSError as exc:
        store.update("runs", run_id, state=FAILED, note=str(exc), ended=time.time())
        raise CommandError(f"I couldn't start it: {exc}") from exc
    processes.reap(proc)
    return store.get("runs", run_id) or {}


def refresh(run: dict[str, Any], store: ProjectStore | None = None) -> dict[str, Any]:
    """The run as it really is now. A run whose supervisor is gone is LOST."""
    if run["state"] not in LIVE:
        return run
    store = store or default_store()
    run = store.get("runs", run["id"]) or run
    if run["state"] not in LIVE:
        return run
    if run["supervisor_pid"] is None:
        gone = time.time() - run["created"] > START_GRACE_S
    else:
        gone = not processes.alive(run["supervisor_pid"], run["supervisor_started"])
    if gone:
        # The command itself may have been left behind without its supervisor.
        processes.stop_tree(run["pid"], run["pid_started"])
        store.update_where(
            "runs",
            "id=? AND state IN ('queued','running')",
            (run["id"],),
            state=LOST,
            ended=time.time(),
            note="Its supervisor ended without a result, so the outcome is unknown.",
        )
        run = store.get("runs", run["id"]) or run
    return run


def wait(
    run_id: str, seconds: float, store: ProjectStore | None = None
) -> dict[str, Any]:
    """Wait a while for a run to end; it carries on if it doesn't."""
    store = store or default_store()
    end = time.monotonic() + seconds
    while True:
        run = refresh(store.get("runs", run_id) or {}, store)
        if run["state"] not in LIVE or time.monotonic() >= end:
            return run
        time.sleep(0.1)


def stop(run: dict[str, Any], store: ProjectStore | None = None) -> dict[str, Any]:
    """End a run now, with everything it started."""
    store = store or default_store()
    run = store.get("runs", run["id"]) or run
    if run["state"] not in LIVE:
        return run
    store.update_where(
        "runs",
        "id=? AND state IN ('queued','running')",
        (run["id"],),
        state=STOPPED,
        ended=time.time(),
    )
    processes.stop_tree(run["pid"], run["pid_started"])
    processes.stop_tree(run["supervisor_pid"], run["supervisor_started"])
    # The command may have started between those two lines.
    run = store.get("runs", run["id"]) or run
    processes.stop_tree(run["pid"], run["pid_started"])
    return run


def live_runs(
    store: ProjectStore | None = None, project_id: str = ""
) -> list[dict[str, Any]]:
    store = store or default_store()
    where, params = "state IN ('queued','running')", ()
    if project_id:
        where, params = f"{where} AND project_id=?", (project_id,)
    found = [refresh(r, store) for r in store.rows("runs", where, params)]
    return [r for r in found if r["state"] in LIVE]


def output(run: dict[str, Any], limit: int = 4000) -> str:
    """The end of a run's log, with secrets hidden."""
    from ultron.projects import secrets

    try:
        with open(run["log"], "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - limit * 4))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    return secrets.hide(text, Path(run["cwd"]))[-limit:].strip()


__all__ = [
    "CommandError",
    "MissingProgram",
    "classify",
    "live_runs",
    "output",
    "parse",
    "refresh",
    "resolve",
    "routine",
    "safe_env",
    "safe_script",
    "scripts",
    "start",
    "stop",
    "wait",
]
