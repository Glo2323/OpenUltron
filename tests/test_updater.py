"""The desktop update, against real Git repositories (uv, npm and Ultron are fakes)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ultron import updater

# Stands in for uv and npm: notes the call, and fails when told to.
FAKE = """
import pathlib, sys
tmp, name, *args = sys.argv[1:]
with open(pathlib.Path(tmp, "calls"), "a") as f:
    print(name, *args, file=f)
sys.exit(pathlib.Path(tmp, name + "-fails").exists())
"""


def _git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(
        cmd, cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, **files: str) -> str:
    for name, text in files.items():
        path = repo / name.replace("__", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """(published, installed): a source repository and a clone one commit behind."""
    published = tmp_path / "published"
    published.mkdir()
    _git(published, "init", "-q", "-b", "main")
    _commit(published, app="old", **{"frontend__package-lock.json": "old"})
    installed = tmp_path / "installed"
    _git(tmp_path, "clone", "-q", str(published), str(installed))
    (installed / "frontend" / "node_modules").mkdir()

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "fake.py"
    fake.write_text(FAKE)
    for name in ("uv", "npm"):
        call = f'"{sys.executable}" "{fake}" "{tmp_path}" {name}'
        if os.name == "nt":
            (bin_dir / f"{name}.cmd").write_text(f"@{call} %*\n")
        else:
            (bin_dir / name).write_text(f'#!/bin/sh\nexec {call} "$@"\n')
            (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return published, installed


def _release(published: Path, installed: Path, **files: str) -> str:
    """Publish a release and check it, as the desktop app does before it closes."""
    sha = _commit(published, **files)
    updater.preflight(installed, sha)
    return sha


def _update(tmp_path: Path, installed: Path, sha: str, *extra: str) -> dict:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    back = tmp_path / "relaunched"
    proc = subprocess.run(
        [sys.executable, "-I", updater.__file__, "--root", str(installed)]
        + ["--prefix", "venv", "--python", "venv-python", "--home", str(home)]
        + ["--version", "1.2.0", "--sha", sha, f"--relaunch={sys.executable}"]
        + ["--relaunch=-c", f"--relaunch=open({str(back)!r}, 'w').close()", *extra],
        capture_output=True,
        text=True,
    )
    assert _appears(back), proc.stdout + proc.stderr
    return json.loads((home / "update-status.json").read_text())


def _appears(path: Path) -> bool:
    for _ in range(100):
        if path.exists():
            return True
        time.sleep(0.1)
    return False


def _calls(tmp_path: Path) -> list[str]:
    path = tmp_path / "calls"
    return path.read_text().splitlines() if path.exists() else []


# -- preflight ---------------------------------------------------------------------


def test_ready_to_update(repos):
    published, installed = repos
    before = _git(installed, "rev-parse", "HEAD")
    sha = _commit(published, app="new")
    (installed / "my notes.txt").write_text("untracked files are fine")
    updater.preflight(installed, sha)
    assert _git(installed, "rev-parse", "HEAD") == before


def test_uncommitted_changes_are_named(repos):
    _, installed = repos
    (installed / "app").write_text("mine")
    with pytest.raises(updater.UpdateError, match="not committed(.|\n)*app"):
        updater.preflight(installed, "a" * 40)


def test_own_commits_block_the_update(repos):
    published, installed = repos
    sha = _commit(published, app="new")
    _commit(installed, other="mine")
    with pytest.raises(updater.UpdateError, match="not in the release"):
        updater.preflight(installed, sha)


def test_release_missing_from_the_followed_repository(repos):
    """A fork that hasn't merged the release: pulling would not bring it."""
    _, installed = repos
    with pytest.raises(updater.UpdateError, match="not on origin/main"):
        updater.preflight(installed, "a" * 40)


def test_a_token_in_the_remote_address_is_not_shown(repos, monkeypatch):
    _, installed = repos
    real = updater.git

    def git(root, *args):
        if args[0] == "remote":
            out = "https://user:secret@github.com/me/fork\n"
            return subprocess.CompletedProcess([], 0, out, "")
        return real(root, *args)

    monkeypatch.setattr(updater, "git", git)
    with pytest.raises(updater.UpdateError) as exc:
        updater.preflight(installed, "a" * 40)
    assert "github.com/me/fork" in str(exc.value)
    assert "secret" not in str(exc.value)


def test_already_past_the_release_but_without_it(repos):
    """A release made from a side branch can't be reached by moving forward."""
    published, installed = repos
    _git(published, "checkout", "-q", "-b", "side")
    sha = _commit(published, side="release")
    _git(published, "checkout", "-q", "main")
    _commit(published, app="newer")
    _git(installed, "pull", "-q")
    _git(published, "merge", "-q", "--no-edit", "side")
    with pytest.raises(updater.UpdateError, match="not in the release"):
        updater.preflight(installed, sha)


def test_untracked_file_in_the_way(repos):
    published, installed = repos
    sha = _commit(published, added="theirs")
    (installed / "added").write_text("mine")
    with pytest.raises(updater.UpdateError, match="already exist(.|\n)*added"):
        updater.preflight(installed, sha)


def test_not_on_a_branch(repos):
    published, installed = repos
    sha = _commit(published, app="new")
    _git(installed, "checkout", "-q", "--detach")
    with pytest.raises(updater.UpdateError, match="not on a branch"):
        updater.preflight(installed, sha)


# -- the update --------------------------------------------------------------------


def test_updates_and_starts_ultron_again(tmp_path, repos):
    published, installed = repos
    sha = _release(published, installed, app="new")
    status = _update(
        tmp_path, installed, sha, "--sync-arg=--extra", "--sync-arg=desktop"
    )
    assert status["ok"] is True and status["seen"] is False
    assert _git(installed, "rev-parse", "HEAD") == sha
    assert _calls(tmp_path) == [
        "uv sync --python venv-python --inexact --reinstall-package openjarvis "
        "--extra desktop"
    ]


def test_hud_packages_follow_the_lock_file(tmp_path, repos):
    published, installed = repos
    sha = _release(published, installed, **{"frontend__package-lock.json": "new"})
    assert _update(tmp_path, installed, sha)["ok"]
    assert _calls(tmp_path)[1:] == ["npm install --no-save --no-audit --no-fund"]


def test_phone_app_is_rebuilt_only_where_it_was_built(tmp_path, repos):
    published, installed = repos
    static = installed / "src/ultron/server/static"
    static.mkdir(parents=True)
    (static / "index.html").write_text("built")
    sha = _release(published, installed, frontend__page="new")
    assert _update(tmp_path, installed, sha)["ok"]
    assert _calls(tmp_path)[1:] == ["npm run build"]


def test_installs_the_release_and_nothing_newer(tmp_path, repos):
    published, installed = repos
    sha = _commit(published, app="new")
    _commit(published, app="unreleased")
    updater.preflight(installed, sha)
    assert _update(tmp_path, installed, sha)["ok"]
    assert _git(installed, "rev-parse", "HEAD") == sha
    assert (installed / "app").read_text() == "new"
    # The next release still installs from there.
    later = _release(published, installed, app="newer")
    assert _update(tmp_path, installed, later)["ok"]
    assert _git(installed, "rev-parse", "HEAD") == later


@pytest.mark.parametrize("broken", ["uv", "npm"])
def test_a_failed_step_goes_back_to_the_old_version(tmp_path, repos, broken):
    published, installed = repos
    before = _git(installed, "rev-parse", "HEAD")
    sha = _release(
        published, installed, app="new", **{"frontend__package-lock.json": "new"}
    )
    (tmp_path / f"{broken}-fails").touch()
    status = _update(tmp_path, installed, sha)
    assert status["ok"] is False and "failed" in status["message"]
    assert _git(installed, "rev-parse", "HEAD") == before
    assert (installed / "app").read_text() == "old"


def test_changes_made_meanwhile_are_kept(tmp_path, repos):
    published, installed = repos
    sha = _release(published, installed, app="new")
    (installed / "app").write_text("mine")
    status = _update(tmp_path, installed, sha)
    assert status["ok"] is False
    assert (installed / "app").read_text() == "mine"
    assert _calls(tmp_path) == []


def test_build_output_does_not_block_updates(tmp_path, repos):
    published, installed = repos
    info = "frontend__tsconfig.tsbuildinfo"
    _commit(published, **{info: "one"})
    _git(installed, "pull", "-q")
    (installed / info.replace("__", "/")).write_text("rewritten by npm run build")
    sha = _release(published, installed, **{info: "two"})
    assert _update(tmp_path, installed, sha)["ok"]
    assert _git(installed, "rev-parse", "HEAD") == sha


def test_waits_for_the_app_to_close(tmp_path, repos):
    published, installed = repos
    sha = _release(published, installed, app="new")
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
    threading.Thread(target=app.wait, daemon=True).start()
    start = time.time()
    assert _update(tmp_path, installed, sha, f"--wait-pid={app.pid}")["ok"]
    assert time.time() - start >= 0.8


@pytest.mark.skipif(not shutil.which("uv"), reason="needs uv")
def test_with_the_real_uv(tmp_path):
    """Wait for the app, move to the release, sync its environment, start again."""
    published = tmp_path / "published"
    published.mkdir()
    _git(published, "init", "-q", "-b", "main")
    (published / "pyproject.toml").write_text(
        '[project]\nname = "openjarvis"\nversion = "1"\nrequires-python = ">=3.10"\n'
        "[project.optional-dependencies]\ndesktop = []\n[tool.uv]\npackage = false\n"
    )
    subprocess.run(["uv", "lock", "--offline"], cwd=published, check=True)
    _commit(published, app="old", **{".gitignore": ".venv"})
    installed = tmp_path / "installed"
    _git(tmp_path, "clone", "-q", str(published), str(installed))
    venv = installed / ".venv"
    subprocess.run(["uv", "venv", "-q", "-p", sys.executable, str(venv)], check=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    sha = _release(published, installed, app="new")

    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
    threading.Thread(target=app.wait, daemon=True).start()
    back = tmp_path / "relaunched"
    start = time.time()
    proc = subprocess.run(
        [sys.executable, "-I", updater.__file__, "--root", str(installed)]
        + ["--prefix", str(venv), "--python", str(python), "--home", str(tmp_path)]
        + ["--version", "1.2.0", "--sha", sha, f"--wait-pid={app.pid}"]
        + ["--sync-arg=--extra", "--sync-arg=desktop", f"--relaunch={python}"]
        + ["--relaunch=-c", f"--relaunch=open({str(back)!r}, 'w').close()"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert time.time() - start > 1
    assert _git(installed, "rev-parse", "HEAD") == sha
    assert _appears(back)


def test_status_file_that_cannot_be_read(tmp_path):
    assert updater.read_status(tmp_path / "none.json") == {}
