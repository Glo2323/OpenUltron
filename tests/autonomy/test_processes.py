"""A PID counts as alive only for the same, still working process."""

from __future__ import annotations

import subprocess
import sys
import time

import psutil
import pytest

from ultron.autonomy import processes

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


def test_alive_then_stopped_with_its_children():
    parent = subprocess.Popen(
        [
            sys.executable,
            "-c",
            f"import subprocess,sys,time;subprocess.Popen({SLEEP!r}); time.sleep(60)",
        ]
    )
    pid, started = processes.identity(parent.pid)
    assert processes.alive(pid, started)
    children: list[psutil.Process] = []
    for _ in range(100):
        if children := psutil.Process(pid).children():
            break
        time.sleep(0.05)
    assert children
    assert processes.stop_tree(pid, started) == "stopped"
    parent.wait(timeout=5)
    assert not processes.alive(pid, started)
    assert not any(c.is_running() and c.status() != "zombie" for c in children)


def test_a_reused_pid_is_neither_alive_nor_killed():
    child = subprocess.Popen(SLEEP)
    try:
        pid, started = processes.identity(child.pid)
        assert not processes.alive(pid, started - 100)
        assert processes.stop_tree(pid, started - 100) == "pid_reused"
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no zombies")
def test_a_killed_process_nobody_collected_is_not_alive():
    child = subprocess.Popen(SLEEP)
    pid, started = processes.identity(child.pid)
    psutil.Process(pid).kill()
    for _ in range(100):  # not child.poll(): that would collect it
        if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            break
        time.sleep(0.02)
    assert psutil.Process(pid).is_running()  # what the old check relied on
    assert not processes.alive(pid, started)
    assert processes.stop_tree(pid, started) == "already_exited"
    child.wait()


def test_no_identity_is_never_alive():
    assert not processes.alive(None, None)
    assert not processes.alive(psutil.Process().pid, None)
    assert processes.stop_tree(None, 1.0) == "no_identity"
