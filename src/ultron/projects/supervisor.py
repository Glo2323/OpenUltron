"""Runs one queued command and records how it ended. Started by `commands.start`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from typing import Any

import psutil

from ultron.autonomy import processes
from ultron.projects.commands import (
    EXTRA,
    FAILED,
    PASSED,
    RUNNING,
    TIMED_OUT,
    safe_env,
)
from ultron.projects.store import ProjectStore

MAX_LOG = 20_000_000
HEARTBEAT_S = 5.0


def _copy_output(proc: subprocess.Popen[bytes], log_path: str) -> None:
    written = 0
    with open(log_path, "ab", buffering=0) as log:
        while chunk := proc.stdout.read1(65536):  # type: ignore[union-attr]
            if written < MAX_LOG:
                log.write(chunk[: MAX_LOG - written])
            written += len(chunk)
        if written > MAX_LOG:
            log.write(b"\n[the log stops here: 20 MB]\n")


def run(run_id: str, store: ProjectStore) -> int:
    row = store.get("runs", run_id)
    if row is None or row["state"] != "queued":
        return 1
    pid, started = processes.identity()
    now = time.time()
    if not store.update_where(
        "runs",
        "id=? AND state='queued'",
        (run_id,),
        supervisor_pid=pid,
        supervisor_started=started,
        heartbeat=now,
    ):
        return 1

    def end(state: str, **values: Any) -> None:
        # Only from a live state: "stopped" by the user stays "stopped".
        store.update_where(
            "runs",
            "id=? AND state IN ('queued','running')",
            (run_id,),
            state=state,
            ended=time.time(),
            **values,
        )

    from pathlib import Path

    extra: dict[str, str] = {}
    if row["kind"] in ("test", "build", "lint", "dev", "demo"):
        extra = _python_path(Path(row["cwd"]))
    extra |= json.loads(os.environ.pop(EXTRA, "") or "{}")
    try:
        proc = subprocess.Popen(
            row["argv"],
            cwd=row["cwd"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=safe_env(extra),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        end(FAILED, note=f"It didn't start: {exc}")
        return 1
    try:
        child_pid, child_started = processes.identity(proc.pid)
    except psutil.Error:
        child_pid, child_started = proc.pid, time.time()
    if not store.update_where(
        "runs",
        "id=? AND state='queued'",
        (run_id,),
        state=RUNNING,
        pid=child_pid,
        pid_started=child_started,
        started=time.time(),
    ):  # stopped in the meantime
        processes.stop_tree(child_pid, child_started)
        proc.wait()
        return 1
    reader = threading.Thread(target=_copy_output, args=(proc, row["log"]), daemon=True)
    reader.start()
    deadline = time.monotonic() + row["timeout"] if row["timeout"] > 0 else None
    while True:
        wait = HEARTBEAT_S
        if deadline is not None:
            wait = max(0.05, min(wait, deadline - time.monotonic()))
        try:
            code = proc.wait(timeout=wait)
            break
        except subprocess.TimeoutExpired:
            pass
        if deadline is not None and time.monotonic() >= deadline:
            processes.stop_tree(child_pid, child_started)
            proc.wait()
            reader.join(timeout=3)
            end(TIMED_OUT, note=f"Stopped after {row['timeout']:.0f} seconds.")
            return 1
        store.update("runs", run_id, heartbeat=time.time())
    reader.join(timeout=3)
    end(PASSED if code == 0 else FAILED, returncode=code)
    return 0


def _python_path(cwd: Any) -> dict[str, str]:
    """A Python project's own copy comes before an installed one: an agent's
    separate copy must test its own code, not the original's."""
    if not any((cwd / f).exists() for f in ("pyproject.toml", "setup.py", "setup.cfg")):
        return {}
    # Tests can run twice within a second of an edit: Python would then take its
    # cached copy of the old file for the new one.
    places = [cwd / "src", cwd] if (cwd / "src").is_dir() else [cwd]
    return {
        "PYTHONPATH": os.pathsep.join(str(p) for p in places),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def main(argv: list[str]) -> int:
    return run(argv[0], ProjectStore(argv[1]))


if __name__ == "__main__":  # pragma: no cover - runs as its own process
    raise SystemExit(main(sys.argv[1:]))
