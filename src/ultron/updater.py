"""Update a Git checkout of Ultron: safety checks, the upgrade itself, the relaunch.

Standard library only, on purpose. The desktop app can't update itself while it runs:
Windows locks the libraries it has loaded. So it starts this file with the *base*
Python (not the one in .venv) and exits. This then waits for the app to close,
updates, and starts Ultron again, whether the update worked or not.

``ultron self-update`` uses the same checks and steps.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Tracked build output that `npm run build` rewrites. It says nothing about the user's
# work, and left alone it would block every update after the first build.
GENERATED = ("frontend/tsconfig.tsbuildinfo",)
_GIT_TIMEOUT = 300  # seconds; a first fetch of a shallow clone brings all history

Run = Callable[..., "subprocess.CompletedProcess"]


class UpdateError(Exception):
    """The update can't start or didn't finish. The message is for the user."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


# -- git ---------------------------------------------------------------------------


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git quietly, never asking for a password. Failures are in the return code."""
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
        "GIT_NO_LAZY_FETCH": "1",
    }
    if args[0] == "fetch":
        del env["GIT_NO_LAZY_FETCH"]
    cmd = ["git", *args]
    try:
        return subprocess.run(
            cmd,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT,
            creationflags=NOWIN,
        )
    except OSError as exc:  # no git, or no such folder
        return subprocess.CompletedProcess(cmd, 127, "", f"Git can't run: {exc}")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "Git took too long.")


def has_commit(root: Path, sha: str, ref: str = "HEAD") -> bool:
    """True when ``sha`` is part of ``ref``'s history."""
    return git(root, "merge-base", "--is-ancestor", sha, ref).returncode == 0


def is_shallow(root: Path) -> bool:
    """True when the checkout lacks its older history."""
    out = git(root, "rev-parse", "--is-shallow-repository")
    return out.stdout.strip() == "true"


def local_changes(root: Path) -> list[str]:
    """Tracked files with uncommitted changes. Untracked files don't stop an update."""
    out = git(root, "status", "--porcelain", "--untracked-files=no")
    if out.returncode:
        raise UpdateError(f"Git can't read this copy of Ultron. {out.stderr.strip()}")
    names = [line[3:] for line in out.stdout.splitlines() if line.strip()]
    return [name for name in names if name not in GENERATED]


def reset_generated(root: Path) -> None:
    """Undo rewritten build output, so that it isn't in the way of a pull."""
    for name in GENERATED:
        git(root, "checkout", "HEAD", "--", name)  # fails harmlessly when untracked


def check_clean(root: Path) -> None:
    """Raise UpdateError, naming the files, when there are uncommitted changes."""
    changed = local_changes(root)
    if changed:
        names = "\n".join(f"  {name}" for name in changed[:8])
        more = f"\n  and {len(changed) - 8} more" if len(changed) > 8 else ""
        raise UpdateError(
            "You have changed files in Ultron's folder that are not committed. "
            f"Commit or undo them first, then update:\n{names}{more}"
        )


def preflight(root: Path, release_sha: str) -> None:
    """Fetch, then raise UpdateError unless a plain fast-forward to the release's own
    commit will work. Changes no files, so the app can keep running."""
    check_clean(root)
    if find_uv() is None:
        raise UpdateError(
            "uv is needed to update. Get it from https://docs.astral.sh/uv"
        )
    fetch = ["fetch", "--tags"] + (["--unshallow"] if is_shallow(root) else [])
    out = git(root, *fetch)
    if out.returncode:
        raise UpdateError(f"Couldn't download the update.\n{out.stderr.strip()[-400:]}")
    if has_commit(root, release_sha):
        return
    out = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    upstream = out.stdout.strip()
    if out.returncode or not upstream:
        raise UpdateError(
            "This copy of Ultron is not on a branch that follows GitHub, so it can't "
            "update by itself. Switch to the main branch first."
        )
    url = git(root, "remote", "get-url", upstream.split("/", 1)[0]).stdout.strip()
    # A URL can hold a token (https://token@github.com/...): show only what follows it.
    source = f"{upstream} ({url.rsplit('@', 1)[-1]})" if url else upstream
    if not has_commit(root, release_sha, upstream):
        raise UpdateError(
            f"This release is not on {source} yet, which is where this copy of "
            "Ultron gets its updates. Merge the release there first."
        )
    if not has_commit(root, "HEAD", release_sha):
        raise UpdateError(
            "This copy of Ultron has commits that are not in the release, so it can't "
            "simply move forward to it. Update it yourself with Git."
        )
    incoming = git(root, "diff", "--name-only", "-z", "HEAD", release_sha).stdout
    untracked = git(root, "ls-files", "--others", "-z").stdout
    clash = sorted(set(incoming.split("\0")) & set(untracked.split("\0")) - {""})
    if clash:
        raise UpdateError(
            "The update adds files that already exist in Ultron's folder. Move them "
            "away first:\n" + "\n".join(f"  {name}" for name in clash[:8])
        )


# -- the upgrade -------------------------------------------------------------------


def find_uv() -> str | None:
    """uv from PATH, or from where its installer puts it (an app started at login may
    have an older PATH)."""
    found = shutil.which("uv")
    if found:
        return found
    name = "uv.exe" if os.name == "nt" else "uv"
    for folder in (".local/bin", ".cargo/bin"):
        path = Path.home() / folder / name
        if path.is_file():
            return str(path)
    return None


def find_npm() -> str | None:
    """npm; on Windows the .cmd, the extensionless script can't be started directly."""
    return (os.name == "nt" and shutil.which("npm.cmd")) or shutil.which("npm")


def _step(run: Run, cmd: list[str], what: str, **kwargs) -> None:
    code = run(cmd, **kwargs).returncode
    if code:
        raise UpdateError(f"{what} failed (exit code {code}).", code)


def sync_python(
    root: Path, python: str, prefix: str, run: Run, sync_args: list[str]
) -> None:
    """Rebuild Ultron and its dependencies in the environment at ``prefix``."""
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": prefix}
    env.pop("UV_NO_SYNC", None)
    cmd = [find_uv() or "uv", "sync", "--python", python, "--inexact"]
    cmd += ["--reinstall-package", "openjarvis", *sync_args]
    _step(run, cmd, "Installing the Python packages", cwd=root, env=env)


def update_frontend(
    root: Path, changed: list[str], run: Run, echo: Callable[[str], object]
) -> None:
    """Bring the HUD's packages, and the phone app's build if there is one, up to date.
    The desktop HUD runs from source, so it needs no build."""
    frontend = root / "frontend"
    if not (frontend / "node_modules").is_dir():
        return  # never set up here; `ultron gui` installs it on first use
    npm = find_npm()
    if "frontend/package-lock.json" in changed:
        if npm is None:
            raise UpdateError("Node.js/npm is needed to update the HUD.")
        echo("Updating the HUD's packages...")
        # --no-save: a lock file rewritten by npm would block the next update.
        cmd = [npm, "install", "--no-save", "--no-audit", "--no-fund"]
        _step(run, cmd, "Installing the HUD's packages", cwd=frontend)
    built = root / "src" / "ultron" / "server" / "static" / "index.html"
    if npm and built.is_file() and any(f.startswith("frontend/") for f in changed):
        echo("Rebuilding the phone app...")
        if run([npm, "run", "build"], cwd=frontend).returncode:
            echo("The phone app could not be rebuilt; it stays on the old version.")


def changed_files(root: Path, before: str, after: str) -> list[str]:
    """Files that differ between two commits."""
    if before == after:
        return []
    return git(root, "diff", "--name-only", before, after).stdout.splitlines()


def head(root: Path) -> str:
    """The checked-out commit."""
    return git(root, "rev-parse", "HEAD").stdout.strip()


def upgrade(
    root: Path,
    release_sha: str,
    python: str,
    prefix: str,
    sync_args: list[str],
    run: Run,
    echo: Callable[[str], object],
) -> None:
    """Move to the release (preflight fetched it), rebuild and update the HUD. If a
    step fails, go back to the old version."""
    check_clean(root)  # again: time has passed since preflight
    reset_generated(root)
    before = head(root)
    echo("Moving to the new version...")
    # Not `git pull`: that would also install whatever came after the release.
    _step(run, ["git", "merge", "--ff-only", release_sha], "git merge", cwd=root)
    changed = changed_files(root, before, head(root))
    if "desktop-native" in sync_args and any(f.startswith("rust/") for f in changed):
        sync_args = [*sync_args, "--reinstall-package", "openjarvis-rust"]
    try:
        echo("Installing the Python packages (this can take several minutes)...")
        sync_python(root, python, prefix, run, sync_args)
        update_frontend(root, changed, run, echo)
    except (UpdateError, OSError) as exc:
        echo(f"{exc}\nGoing back to the version you had...")
        reset_generated(root)
        # --keep never overwrites local changes.
        if git(root, "reset", "--keep", before).returncode:
            raise UpdateError(f"{exc} The old version could not be restored.") from exc
        try:
            sync_python(root, python, prefix, run, sync_args)
            update_frontend(root, changed, run, echo)
        except (UpdateError, OSError) as again:
            raise UpdateError(
                f"{exc} The old code is back, but its packages may not be: {again}"
            ) from exc
        raise UpdateError(f"{exc} You still have the version from before.") from exc


# -- the helper process ------------------------------------------------------------


def _wait_for_exit(pid: int, timeout: float) -> bool:
    """True once process ``pid`` is gone."""
    if os.name == "nt":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        k32.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return True
        try:
            return k32.WaitForSingleObject(handle, int(timeout * 1000)) == 0
        finally:
            k32.CloseHandle(handle)
    end = time.time() + timeout
    while time.time() < end:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.2)
    return False


def _logged_run(log) -> Run:  # noqa: ANN001
    """Like subprocess.run, with the output going to this window and to ``log``."""

    def run(cmd, **kwargs) -> subprocess.CompletedProcess:
        with subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,
        ) as proc:
            for line in proc.stdout:
                _echo(log, line.rstrip())
        return subprocess.CompletedProcess(cmd, proc.returncode)

    return run


def _echo(log, text: str) -> None:  # noqa: ANN001
    log.write(text + "\n")
    log.flush()
    try:
        print(text, flush=True)
    except (OSError, ValueError):  # the window can't show it; the log has it
        pass


def write_status(path: Path, **status: object) -> None:
    """Leave the outcome for the desktop app to tell the user about."""
    path.write_text(json.dumps({"at": time.time(), **status}), encoding="utf-8")


def read_status(path: Path) -> dict:
    """The outcome of the last update ({} when there was none)."""
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return status if isinstance(status, dict) else {}


def main(argv: list[str] | None = None) -> int:
    """Wait for the desktop app to close, update, and always start it again."""
    p = argparse.ArgumentParser(description=main.__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--prefix", required=True, help="the app's Python environment")
    p.add_argument("--python", required=True, help="the Python in that environment")
    p.add_argument("--home", type=Path, required=True, help="where the log goes")
    p.add_argument("--version", required=True)
    p.add_argument("--sha", required=True, help="the release's commit")
    p.add_argument("--wait-pid", type=int, action="append", default=[])
    p.add_argument("--sync-arg", action="append", default=[])
    p.add_argument("--relaunch", action="append", default=[])
    a = p.parse_args(argv)
    if os.name == "nt":
        ctypes.windll.kernel32.SetConsoleTitleW("Updating Ultron")
    status = a.home / "update-status.json"
    with open(a.home / "update.log", "w", encoding="utf-8") as log:
        ok, message = False, "The update stopped unexpectedly."
        try:
            _echo(log, f"Updating Ultron to v{a.version}. Keep this window open;")
            _echo(log, "Ultron comes back by itself when it is done.\n")
            if not all([_wait_for_exit(pid, 60) for pid in a.wait_pid]):
                raise UpdateError("Ultron didn't close, so nothing was updated.")
            upgrade(
                a.root,
                a.sha,
                a.python,
                a.prefix,
                a.sync_arg,
                _logged_run(log),
                lambda text: _echo(log, text),
            )
            ok, message = True, ""
        except (UpdateError, OSError) as exc:
            message = str(exc)
            _echo(log, message)
        finally:
            write_status(status, ok=ok, version=a.version, message=message, seen=False)
            if a.relaunch:
                subprocess.Popen(
                    a.relaunch,
                    cwd=a.root,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
                )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
