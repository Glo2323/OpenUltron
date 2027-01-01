from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ultron.autonomy import processes, project_worker
from ultron.projects import policy, store


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Ultron's own folder, apart from the projects."""
    # The real name: agents' copies live in it, and it is a private folder.
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / ".openjarvis"))
    # Never the real one of this PC: a test that needs it asks for its stand-in.
    monkeypatch.setenv("ULTRON_OPENCODE_BIN", str(tmp_path / "no-opencode"))
    return tmp_path / ".openjarvis"


@pytest.fixture
def work(tmp_path) -> Path:
    """An approved folder."""
    folder = tmp_path / "work"
    folder.mkdir()
    policy.approve_folder(folder)
    return folder


@pytest.fixture
def db(home) -> store.ProjectStore:
    return store.default_store()


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
            "-c", "commit.gpgsign=false", "-C", str(folder), *args,
        ],
        check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip


@pytest.fixture
def app(work) -> Path:
    """A small Python project with a passing test, in Git."""
    folder = work / "calc"
    folder.mkdir()
    (folder / "pyproject.toml").write_text(
        '[project]\nname = "calc"\nversion = "0"\n'
        'dependencies = ["fastapi"]\n[tool.pytest.ini_options]\n'
    )
    (folder / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (folder / "tests").mkdir()
    (folder / "tests" / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    )
    (folder / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "First version")
    return folder


@pytest.fixture
def claude(tmp_path, monkeypatch, home):
    """A stand-in Claude Code. Call it with what it should do each time."""
    yield from _stand_in(tmp_path, monkeypatch, "claude", "ULTRON_CLAUDE_BIN")


@pytest.fixture
def opencode(tmp_path, monkeypatch, home):
    """A stand-in OpenCode, called the same way."""
    yield from _stand_in(tmp_path, monkeypatch, "opencode", "ULTRON_OPENCODE_BIN")


def _stand_in(tmp_path, monkeypatch, name, variable):
    folder = tmp_path / f"fake-{name}"
    folder.mkdir()
    script = folder / f"fake_{name}.py"
    shutil.copy(Path(__file__).with_name(script.name), script)
    if os.name == "nt":
        cli = folder / f"{name}.cmd"
        cli.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        cli = folder / name
        cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        cli.chmod(0o755)
    monkeypatch.setenv(variable, str(cli))
    monkeypatch.setattr(project_worker, "_DEFAULT_CONTROLLER", None)

    def plan(*turns, **more):
        (folder / "plan.json").write_text(json.dumps({"turns": turns, **more}))

    def calls():
        path = folder / "calls.jsonl"
        lines = path.read_text().splitlines() if path.exists() else []
        return [json.loads(x) for x in lines]

    plan.calls = calls
    plan.cli = cli
    plan({"say": "Nothing to say."})
    yield plan
    for item in project_worker.default_controller().memory.list_projects():
        processes.stop_tree(item.worker_pid, item.worker_started_at)


def until(test, seconds=40):
    """Wait for something a separate process does."""
    end = time.time() + seconds
    while time.time() < end:
        value = test()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("It didn't happen in time.")
