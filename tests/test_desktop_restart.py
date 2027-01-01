"""A restart of Ultron must not end the user's apps or a coding agent's work."""

import subprocess
import sys
import textwrap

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
def server(monkeypatch):
    proc = subprocess.Popen(
        [sys.executable, "-c", SERVER], stdout=subprocess.PIPE, text=True
    )
    proc.stdout.readline()
    me = psutil.Process(proc.pid)
    while len(family := me.children(recursive=True)) < 3:
        pass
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
    ultron_desktop.stop_services(keep_work=True)
    left = _left(server)
    assert len(left) == len(server) - 1
    assert not any("helper" in p.cmdline() for p in left)


def test_quitting_ends_everything(server):
    ultron_desktop.stop_services()
    assert not _left(server)
