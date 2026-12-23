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

needs_fakes = pytest.mark.skipif(os.name == "nt", reason="the fakes are shell scripts")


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

    if os.name == "nt":  # the fakes below are shell scripts; preflight needs none
        monkeypatch.setattr(updater, "find_uv", lambda: "uv")
        return published, installed
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("uv", "npm"):
        script = bin_dir / name
        script.write_text(
            f'#!/bin/sh\necho "{name} $*" >> "{tmp_path}/calls"\n'
            f'[ ! -e "{tmp_path}/{name}-fails" ]\n'
        )
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return published, installed


def _update(tmp_path: Path, installed: Path, *extra: str) -> dict:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-I", updater.__file__, "--root", str(installed)]
        + ["--prefix", "/venv", "--python", "/venv/python", "--home", str(home)]
        + ["--version", "1.2.0", "--relaunch=touch"]
        + [f"--relaunch={tmp_path}/relaunched", *extra],
        capture_output=True,
        text=True,
    )
    for _ in range(50):
        if (tmp_path / "relaunched").exists():
            break
        time.sleep(0.1)
    assert (tmp_path / "relaunched").exists(), proc.stderr
    return json.loads((home / "update-status.json").read_text())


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
        updater.preflight(installed)


def test_own_commits_block_the_update(repos):
    published, installed = repos
    sha = _commit(published, app="new")
    _commit(installed, other="mine")
    with pytest.raises(updater.UpdateError, match="has commits that are not on"):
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


@needs_fakes
def test_updates_and_starts_ultron_again(tmp_path, repos):
    published, installed = repos
    sha = _commit(published, app="new")
    status = _update(tmp_path, installed, "--sync-arg=--extra", "--sync-arg=desktop")
    assert status["ok"] is True and status["seen"] is False
    assert _git(installed, "rev-parse", "HEAD") == sha
    assert _calls(tmp_path) == [
        "uv sync --python /venv/python --inexact --reinstall-package openjarvis "
        "--extra desktop"
    ]


@needs_fakes
def test_hud_packages_follow_the_lock_file(tmp_path, repos):
    published, installed = repos
    _commit(published, **{"frontend__package-lock.json": "new"})
    assert _update(tmp_path, installed)["ok"]
    assert _calls(tmp_path)[1:] == ["npm install --no-save --no-audit --no-fund"]


@needs_fakes
def test_phone_app_is_rebuilt_only_where_it_was_built(tmp_path, repos):
    published, installed = repos
    static = installed / "src/ultron/server/static"
    static.mkdir(parents=True)
    (static / "index.html").write_text("built")
    _commit(published, frontend__page="new")
    assert _update(tmp_path, installed)["ok"]
    assert _calls(tmp_path)[1:] == ["npm run build"]


@needs_fakes
@pytest.mark.parametrize("broken", ["uv", "npm"])
def test_a_failed_step_goes_back_to_the_old_version(tmp_path, repos, broken):
    published, installed = repos
    before = _git(installed, "rev-parse", "HEAD")
    _commit(published, app="new", **{"frontend__package-lock.json": "new"})
    (tmp_path / f"{broken}-fails").touch()
    status = _update(tmp_path, installed)
    assert status["ok"] is False and "failed" in status["message"]
    assert _git(installed, "rev-parse", "HEAD") == before
    assert (installed / "app").read_text() == "old"


@needs_fakes
def test_changes_made_meanwhile_are_kept(tmp_path, repos):
    published, installed = repos
    _commit(published, app="new")
    (installed / "app").write_text("mine")
    status = _update(tmp_path, installed)
    assert status["ok"] is False
    assert (installed / "app").read_text() == "mine"
    assert _calls(tmp_path) == []


@needs_fakes
def test_build_output_does_not_block_updates(tmp_path, repos):
    published, installed = repos
    info = "frontend__tsconfig.tsbuildinfo"
    _commit(published, **{info: "one"})
    _git(installed, "pull", "-q")
    (installed / info.replace("__", "/")).write_text("rewritten by npm run build")
    sha = _commit(published, **{info: "two"})
    updater.preflight(installed, sha)
    assert _update(tmp_path, installed)["ok"]
    assert _git(installed, "rev-parse", "HEAD") == sha


@needs_fakes
def test_waits_for_the_app_to_close(tmp_path, repos):
    published, installed = repos
    _commit(published, app="new")
    app = subprocess.Popen(["sleep", "1"])
    threading.Thread(target=app.wait, daemon=True).start()
    start = time.time()
    assert _update(tmp_path, installed, f"--wait-pid={app.pid}")["ok"]
    assert time.time() - start >= 0.8


@pytest.mark.skipif(not shutil.which("uv"), reason="needs uv")
def test_with_the_real_uv(tmp_path):
    """Also on Windows: wait for the app, pull, sync its environment, start it again."""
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
    sha = _commit(published, app="new")

    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
    threading.Thread(target=app.wait, daemon=True).start()
    back = tmp_path / "relaunched"
    start = time.time()
    proc = subprocess.run(
        [sys.executable, "-I", updater.__file__, "--root", str(installed)]
        + ["--prefix", str(venv), "--python", str(python), "--home", str(tmp_path)]
        + ["--version", "1.2.0", f"--wait-pid={app.pid}"]
        + ["--sync-arg=--extra", "--sync-arg=desktop", f"--relaunch={python}"]
        + ["--relaunch=-c", f"--relaunch=open({str(back)!r}, 'w').close()"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert time.time() - start > 1
    assert _git(installed, "rev-parse", "HEAD") == sha
    for _ in range(100):
        if back.exists():
            break
        time.sleep(0.1)
    assert back.exists()


def test_status_file_that_cannot_be_read(tmp_path):
    assert updater.read_status(tmp_path / "none.json") == {}
