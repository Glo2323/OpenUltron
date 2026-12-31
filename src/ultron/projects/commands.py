"""Which commands may run, and how they run.

A command is a list of words, never shell text. `classify` decides which
permission it needs; `start` hands it to a detached supervisor that records the
process, its log, its end and its exit code in the projects database. So a run
outlives the window and the server, and nothing is called running without a
live process behind it.
"""

from __future__ import annotations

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
_GIT_UNSAFE = re.compile(r"^(--output|--ext-diff|--textconv|--exec|-O|--open-files)")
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
    if project and argv in list((project.get("commands") or {}).values()):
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
        raise CommandError(f"“{first}” isn't installed, or isn't on the PATH.")
    # A .cmd file goes through cmd.exe, which reads these signs as commands.
    if found.lower().endswith((".cmd", ".bat")) and any(
        _BATCH_UNSAFE.search(a) for a in argv[1:]
    ):
        raise CommandError("That command has signs in it that Windows would run.")
    return [found, *argv[1:]]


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
    store: ProjectStore | None = None,
) -> dict[str, Any]:
    """Queue a command and start its supervisor. Returns the run at once."""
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
            env=os.environ.copy(),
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
    from ultron.server.ultron_safety import redact

    try:
        with open(run["log"], "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - limit * 4))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    return redact(text)[-limit:].strip()


__all__ = [
    "CommandError",
    "classify",
    "live_runs",
    "output",
    "parse",
    "refresh",
    "resolve",
    "safe_env",
    "start",
    "stop",
    "wait",
]
