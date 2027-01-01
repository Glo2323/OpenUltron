"""A restart of Ultron must not end the user's apps or a coding agent's work."""

import subprocess
import sys
import textwrap
import time
from pathlib import Path

import psutil
import pytest

ultron_desktop = pytest.importorskip("ultron.ultron_desktop")

SLEEP = "import time; time.sleep(60)"
# A server with a helper of its own and a supervisor that runs the user's app.
SERVER = textwrap.dedent(
    f"""
    import subprocess, sys, time
    app = "import subprocess, sys; subprocess.run([sys.executable, '-c', {SLEEP!r}])"
    subprocess.Popen([sys.executable, "-c", {SLEEP!r}, "helper"])
    subprocess.Popen([sys.executable, "-c", app, "ultron.projects.supervisor", "run_1"])
    print("up", flush=True)
    time.sleep(60)
    """
)


@pytest.fixture
def server(monkeypatch, tmp_path):
    proc = subprocess.Popen(
        [sys.executable, "-c", SERVER], stdout=subprocess.PIPE, text=True, cwd=tmp_path
    )
    proc.stdout.readline()
    me = psutil.Process(proc.pid)
    # Both sleepers are up. On Windows a venv's Python is two processes: a launcher
    # and the real one, so the family has no fixed size.
    while sum(SLEEP in p.cmdline() and not p.children() for p in me.children(True)) < 2:
        time.sleep(0.05)
    time.sleep(0.5)
    family = me.children(recursive=True)
    monkeypatch.setattr(ultron_desktop, "_CHILDREN", [proc])
    yield family
    for p in [*family, me]:
        if p.is_running():
            p.kill()
    proc.wait()


def _left(family):
    _, alive = psutil.wait_procs(family, timeout=3)
    return [p for p in alive if p.status() != psutil.STATUS_ZOMBIE]


def test_a_restart_keeps_the_users_work(server):
    top = next(p for p in server if "ultron.projects.supervisor" in p.cmdline())
    work = {top.pid, *(p.pid for p in top.children(recursive=True))}
    assert len(work) >= 2
    ultron_desktop.stop_services(keep_work=True)
    assert {p.pid for p in _left(server)} == work


def test_quitting_ends_everything(server):
    ultron_desktop.stop_services()
    assert not _left(server)


def test_quitting_after_a_restart_ends_the_kept_work_too(server, monkeypatch, tmp_path):
    # Only work in this copy's own folders counts, so nothing else can be hit.
    monkeypatch.setattr(ultron_desktop, "ROOT", tmp_path / "ultron")
    monkeypatch.setattr(ultron_desktop, "HOME_DIR", tmp_path / "home")
    ultron_desktop.stop_services(keep_work=True)
    kept = _left(server)
    ultron_desktop.stop_kept_work()
    assert len(_left(kept)) == len(kept)  # another copy's work
    monkeypatch.setattr(ultron_desktop, "HOME_DIR", Path(kept[0].cwd()))
    ultron_desktop.stop_kept_work()
    assert kept and not _left(kept)
