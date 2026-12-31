"""Small, careful Git calls: never a hook, a prompt or a pager."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from ultron.core.paths import get_data_dir

# What running a program leaves behind. It is nobody's work, also where a project
# forgot to ignore it.
_CACHES = ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache")
NOT_CACHES = [f":(exclude,top,glob)**/{name}/**" for name in _CACHES]


class GitError(RuntimeError):
    """Git refused or failed. The text is Git's own."""


def git(folder: Path | str, *args: str, timeout: float = 60, check: bool = True) -> str:
    from ultron.projects.commands import safe_env

    # An empty folder for hooks: a repository's own scripts don't run on our account.
    hooks = get_data_dir() / "no-hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-c",
                f"core.hooksPath={hooks}",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.longpaths=true",  # Windows stops at 260 characters otherwise
                "-c",
                "core.quotePath=false",
                "-c",
                "commit.gpgsign=false",
                "-C",
                str(folder),
                *args,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=safe_env({"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"}),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise GitError("Git isn't installed.") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"Git took longer than {timeout:.0f} seconds.") from exc
    if check and proc.returncode != 0:
        raise GitError(
            (proc.stderr or proc.stdout).strip()[-600:] or "Git reported an error."
        )
    return proc.stdout.rstrip()


def try_git(folder: Path | str, *args: str) -> str:
    """Like `git`, with "" for any failure."""
    try:
        return git(folder, *args, timeout=20)
    except GitError:
        return ""


def identity(folder: Path) -> list[str]:
    """Options that name an author when the user hasn't set one up."""
    if try_git(folder, "config", "user.email"):
        return []
    return ["-c", "user.name=Ultron", "-c", "user.email=ultron@localhost"]


def is_repo(folder: Path) -> bool:
    """Whether *folder* itself is the top of a repository."""
    top = try_git(folder, "rev-parse", "--show-toplevel")
    return bool(top) and Path(top).resolve() == folder.resolve()


def head(folder: Path) -> str:
    return try_git(folder, "rev-parse", "--verify", "-q", "HEAD")


def remote(folder: Path) -> str:
    """Where it is on the web, without a name or token in the address."""
    url = try_git(folder, "remote", "get-url", "origin")
    return re.sub(r"(?<=://)[^/@]+@", "", url)


def changed_files(folder: Path) -> list[str]:
    """Uncommitted files, new ones included."""
    out = try_git(folder, "status", "--porcelain", "-uall", "--", ":(top)", *NOT_CACHES)
    return [line[3:].split(" -> ")[-1].strip('"') for line in out.splitlines()]


def fingerprint(folder: Path) -> str:
    """Changes when any file of the project does. Says which code a check saw."""
    digest = hashlib.sha256()
    if is_repo(folder):
        digest.update(head(folder).encode())
        names = changed_files(folder)
        paths = [folder / n for n in names]
        digest.update("\n".join(names).encode())
    else:
        from ultron.projects.files import walk

        paths = list(walk(folder, depth=20))
    for path in paths:
        try:
            info = os.stat(path)
        except OSError:
            continue
        digest.update(f"{path}:{info.st_size}:{info.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:24]


def unmerged(folder: Path) -> list[str]:
    """Files an unfinished merge left in conflict."""
    return try_git(folder, "diff", "--name-only", "--diff-filter=U").splitlines()


def facts(folder: Path, commits: int = 5) -> dict[str, Any]:
    """What the repository itself shows, now."""
    if not is_repo(folder):
        return {"git": False}
    log = try_git(folder, "log", f"-{commits}", "--format=%h%x1f%an%x1f%ct%x1f%s")
    ahead = try_git(
        folder, "rev-list", "--left-right", "--count", "@{upstream}...HEAD"
    ).split()
    changed = changed_files(folder)
    return {
        "git": True,
        "branch": try_git(folder, "branch", "--show-current"),
        "head": head(folder)[:12],
        "remote": remote(folder),
        "commits": [
            {"id": p[0], "author": p[1], "ts": float(p[2]), "text": p[3]}
            for p in (line.split("\x1f") for line in log.splitlines())
            if len(p) == 4
        ],
        "changed": changed[:50],
        "changed_count": len(changed),
        "not_pushed": int(ahead[1]) if len(ahead) == 2 else None,
        "behind": int(ahead[0]) if len(ahead) == 2 else None,
        "conflicts": unmerged(folder),
    }


__all__ = [
    "NOT_CACHES",
    "GitError",
    "changed_files",
    "facts",
    "fingerprint",
    "git",
    "head",
    "identity",
    "is_repo",
    "remote",
    "try_git",
    "unmerged",
]
