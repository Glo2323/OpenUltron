"""Process identity shared by every status report.

A PID alone proves nothing: it may belong to a new process, or to one that has
ended and only waits to be collected. "Alive" here means the same process that
was recorded, still able to do work.
"""

from __future__ import annotations

import os
import subprocess
from typing import Any

import psutil


def _usable(process: psutil.Process) -> bool:
    return process.is_running() and process.status() not in {
        psutil.STATUS_ZOMBIE,
        psutil.STATUS_DEAD,
    }


def identity(pid: int | None = None) -> tuple[int, float]:
    """(pid, start time) of a process; this one when no pid is given."""
    process = psutil.Process(os.getpid() if pid is None else int(pid))
    return process.pid, process.create_time()


def matches(pid: Any, started_at: Any) -> bool:
    """Whether the recorded process is still working.

    Raises ``psutil.AccessDenied`` when the system won't say, so a caller that
    must not start a second worker can tell "gone" from "can't tell".
    """
    if pid is None or started_at is None:
        return False
    try:
        process = psutil.Process(int(pid))
        return (abs(process.create_time() - float(started_at)) < 1.0) and _usable(
            process
        )
    except psutil.NoSuchProcess:
        return False


def launched(launcher: Any, child: Any) -> bool:
    """Whether *launcher* is the direct parent of *child*.

    On Windows a virtual environment's ``python.exe`` only starts the real Python,
    so whoever starts a worker sees one PID and the worker itself another.
    """
    try:
        parent = psutil.Process(int(child)).parent()
    except (psutil.Error, TypeError, ValueError):
        return False
    return parent is not None and parent.pid == int(launcher)


def alive(pid: Any, started_at: Any) -> bool:
    """`matches`, with "can't tell" reported as not confirmed alive."""
    try:
        return matches(pid, started_at)
    except (psutil.Error, OSError, TypeError, ValueError):
        return False


def stop_tree(pid: Any, started_at: Any, *, timeout: float = 3.0) -> str:
    """End a recorded process and everything it started. Never a reused PID."""
    if pid is None or started_at is None:
        return "no_identity"
    try:
        process = psutil.Process(int(pid))
        if abs(process.create_time() - float(started_at)) >= 1.0:
            return "pid_reused"
        family = [*process.children(recursive=True), process]
    except psutil.NoSuchProcess:
        return "already_exited"
    except psutil.AccessDenied:
        return "access_denied"
    try:
        ended = process.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:  # it ended just now; what it started may not have
        ended = True
    except psutil.Error:
        ended = False
    if ended and len(family) == 1:
        return "already_exited"
    for member in family:
        try:
            member.terminate()
        except psutil.Error:
            pass
    _, left = psutil.wait_procs(family, timeout=timeout)
    for member in left:
        try:
            member.kill()
        except psutil.Error:
            pass
    _, left = psutil.wait_procs(left, timeout=timeout)
    return "still_running" if any(_safe_usable(p) for p in left) else "stopped"


def _safe_usable(process: psutil.Process) -> bool:
    try:
        return _usable(process)
    except psutil.Error:
        return False


def reap(proc: subprocess.Popen[Any]) -> None:
    """Collect a detached child when it ends, so it never lingers as a zombie."""
    import threading

    threading.Thread(target=proc.wait, daemon=True, name="ultron-reap").start()


__all__ = ["alive", "identity", "launched", "matches", "reap", "stop_tree"]
