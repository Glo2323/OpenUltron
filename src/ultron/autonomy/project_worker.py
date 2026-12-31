"""Background project worker controller and persisted worker lease.

The autonomy engine itself is synchronous and bounded. This module adds the
missing bridge between a user's "continue/start/stop the project" request and
an actual detached worker process:

* every worker records its live PID + process start time on the project row;
* a heartbeat keeps the lease fresh while the worker is running;
* a dead or reused PID is never reported as active;
* start/continue/pause/stop are safe to call from chat, tools, and HTTP.

The controller is deliberately injectable (``spawner`` and ``memory``) so
tests can verify the lifecycle without launching a model-backed task.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import psutil
from filelock import FileLock, Timeout

from ultron.autonomy import processes
from ultron.autonomy.autonomy_engine import AutonomyEngine, EngineResult
from ultron.autonomy.progress_reporter import ProgressReporter
from ultron.autonomy.task_manager import TaskManager
from ultron.autonomy.task_memory import TaskMemory
from ultron.core.paths import get_config_dir, get_data_dir

logger = logging.getLogger(__name__)
_PROJECT_ID = re.compile(r"prj_[0-9a-f]{12}")
HEARTBEAT_SECONDS = 10.0
STARTUP_WAIT_SECONDS = 0.35


def worker_lock_path(project_id: str) -> Path:
    return get_config_dir() / "autonomy-locks" / f"{project_id}.lock"


def worker_log_path(project_id: str) -> Path:
    return get_data_dir() / "autonomy-logs" / f"{project_id}.log"


def _process_identity() -> tuple[int, float]:
    process = psutil.Process(os.getpid())
    return process.pid, process.create_time()


def _allowed_roots() -> list[str] | None:
    configured = os.environ.get("ULTRON_AUTONOMY_ALLOWED_ROOTS", "").strip()
    if not configured:
        return None
    return [part for part in configured.split(os.pathsep) if part.strip()]


def _manager(memory: TaskMemory) -> TaskManager:
    return TaskManager(memory, allowed_roots=_allowed_roots())


class ProjectWorkerLease:
    """Persist and heartbeat a worker process identity for a project."""

    def __init__(
        self,
        memory: TaskMemory,
        project_id: str,
        *,
        heartbeat_seconds: float = HEARTBEAT_SECONDS,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.memory = memory
        self.project_id = project_id
        self.heartbeat_seconds = max(0.05, heartbeat_seconds)
        self.detail = detail or {}
        self.pid = 0
        self.started_at = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> ProjectWorkerLease:
        self.pid, self.started_at = _process_identity()
        self.memory.acquire_project_worker(
            self.project_id,
            worker_pid=self.pid,
            worker_started_at=self.started_at,
            through_launcher=True,
        )
        self._thread = threading.Thread(
            target=self._beat,
            daemon=True,
            name=f"autonomy-lease-{self.project_id}",
        )
        self._thread.start()
        return self

    def _beat(self) -> None:
        while not self._stop.wait(self.heartbeat_seconds):
            try:
                self.memory.heartbeat_project_worker(
                    self.project_id,
                    worker_pid=self.pid,
                    worker_started_at=self.started_at,
                )
            except Exception:
                logger.warning(
                    "Could not refresh project worker lease for %s",
                    self.project_id,
                    exc_info=True,
                )
                return

    def __exit__(self, exc_type, exc, tb) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        try:
            self.memory.release_project_worker(
                self.project_id,
                worker_pid=self.pid,
                worker_started_at=self.started_at,
                detail={
                    **self.detail,
                    "exit": "error" if exc_type is not None else "finished",
                },
            )
        except Exception:
            logger.warning(
                "Could not release project worker lease for %s",
                self.project_id,
                exc_info=True,
            )


def run_project_worker(
    project_id: str,
    *,
    max_tasks: int = 10,
    max_runtime_seconds: int | None = None,
    stop_event: threading.Event | None = None,
    memory: TaskMemory | None = None,
    engine_factory: Callable[[TaskManager, TaskMemory], Any] | None = None,
) -> EngineResult:
    """Own the project lease and run the sequential engine to a safe boundary."""
    if not _PROJECT_ID.fullmatch(project_id):
        raise ValueError("Invalid project ID.")
    owns_memory = memory is None
    memory = memory or TaskMemory()
    lock_path = worker_lock_path(project_id)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(lock_path), timeout=0)
    try:
        try:
            lock.acquire()
        except Timeout as exc:
            raise RuntimeError(
                f"Another worker is already active for project {project_id}."
            ) from exc
        project = memory.get_project(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")
        if project.status != "authorized":
            return EngineResult(
                project_id,
                project.status,
                0,
                0,
                f"Project is {project.status}; no work was started.",
            )
        with ProjectWorkerLease(memory, project_id):
            recovered = memory.recover_interrupted_tasks(project_id)
            if recovered:
                memory.record_event(
                    project_id,
                    "recovery",
                    "Recovered interrupted task(s) before starting the worker.",
                    detail={"recovered": recovered},
                )
            manager = _manager(memory)
            engine = (
                engine_factory(manager, memory)
                if engine_factory is not None
                else AutonomyEngine(manager)
            )
            return engine.run(
                project_id,
                max_tasks=max_tasks,
                max_runtime_seconds=max_runtime_seconds,
                continuous=True,
                stop_event=stop_event,
            )
    finally:
        try:
            lock.release()
        except Exception:
            pass
        if owns_memory:
            memory.close()


def _detached_popen(
    command: list[str], *, cwd: Path, log_path: Path
) -> subprocess.Popen[bytes]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = log_path.open("ab")
    try:
        kwargs: dict[str, Any] = {
            "cwd": str(cwd),
            "stdin": subprocess.DEVNULL,
            "stdout": log,
            "stderr": subprocess.STDOUT,
            "env": {**os.environ, "PYTHONUNBUFFERED": "1"},
        }
        if os.name == "nt":
            # Not DETACHED_PROCESS: a virtual environment's launcher would then open
            # a console window for the real Python.
            kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        return subprocess.Popen(command, **kwargs)
    finally:
        log.close()


class ProjectWorkerController:
    """Start, continue, pause, and stop project workers through one API."""

    def __init__(
        self,
        memory: TaskMemory,
        *,
        spawner: Callable[..., Any] | None = None,
        reporter: ProgressReporter | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        startup_wait_seconds: float = STARTUP_WAIT_SECONDS,
    ) -> None:
        self.memory = memory
        self._spawner = spawner or self._spawn_worker
        self.reporter = reporter or ProgressReporter(memory)
        self._sleeper = sleeper
        self.startup_wait_seconds = max(0.0, startup_wait_seconds)

    def _spawn_worker(
        self,
        project_id: str,
        *,
        max_tasks: int,
        max_runtime_seconds: int | None,
    ) -> subprocess.Popen[bytes]:
        command = [
            sys.executable,
            "-m",
            "ultron.autonomy.project_worker",
            project_id,
            "--max-tasks",
            str(int(max_tasks)),
        ]
        if max_runtime_seconds is not None:
            command.extend(["--max-runtime-seconds", str(int(max_runtime_seconds))])
        cwd = Path(__file__).resolve().parents[3]
        if not (cwd / "pyproject.toml").exists():
            cwd = Path.cwd()
        return _detached_popen(command, cwd=cwd, log_path=worker_log_path(project_id))

    def _resolve_project(self, project_id: str | None):
        if project_id:
            return self.memory.get_project(project_id)
        projects = self.memory.list_projects()
        if not projects:
            return None
        for status in ("authorized", "paused", "draft"):
            candidates = [item for item in projects if item.status == status]
            if candidates:
                return max(candidates, key=lambda item: item.updated_at)
        return max(projects, key=lambda item: item.updated_at)

    def _status(self, project_id: str) -> dict[str, Any]:
        return self.reporter.status_payload(project_id, detailed=False)

    @staticmethod
    def _lock_is_free(project_id: str) -> bool:
        lock_path = worker_lock_path(project_id)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(str(lock_path), timeout=0)
        try:
            lock.acquire()
        except Timeout:
            return False
        try:
            lock.release()
        except Exception:
            pass
        return True

    @staticmethod
    def _log_tail(project_id: str, limit: int = 400) -> str:
        try:
            text = worker_log_path(project_id).read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return ""
        tail = " ".join(text.split())[-limit:]
        return f" Worker log: {tail}" if tail else ""

    @staticmethod
    def _terminate(proc: Any) -> None:
        try:
            if getattr(proc, "poll", lambda: None)() is not None:
                return
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        except Exception:
            pass

    def _result(
        self,
        action: str,
        *,
        ok: bool,
        message: str,
        project_id: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        return {
            "ok": ok,
            "action": action,
            "project_id": project_id,
            "message": message,
            **extra,
        }

    def start(
        self,
        project_id: str | None = None,
        *,
        max_tasks: int = 10,
        max_runtime_seconds: int | None = None,
    ) -> dict[str, Any]:
        if not 1 <= int(max_tasks) <= 100:
            return self._result(
                "start",
                ok=False,
                message="max_tasks must be between 1 and 100.",
            )
        try:
            project = self._resolve_project(project_id)
        except Exception as exc:
            return self._result(
                "start",
                ok=False,
                project_id=project_id,
                message=f"Could not read the project store: {exc}",
            )
        if project is None:
            return self._result(
                "start",
                ok=False,
                project_id=project_id,
                message="No autonomy project is stored.",
            )
        if project.status != "authorized":
            return self._result(
                "start",
                ok=False,
                project_id=project.id,
                message=(
                    f"Project {project.id} is {project.status}; only an authorized "
                    "project can start a worker."
                ),
            )
        try:
            current = self._status(project.id)
        except Exception as exc:
            return self._result(
                "start",
                ok=False,
                project_id=project.id,
                message=f"Could not verify project status: {exc}",
            )
        if current.get("worker_active"):
            return self._result(
                "start",
                ok=True,
                already_active=True,
                project_id=project.id,
                worker_pid=current.get("worker_pid"),
                worker_alive=bool(current.get("worker_alive")),
                status=current,
                message=(
                    f"Project {project.id} already has a live worker; no duplicate "
                    "was started."
                ),
            )
        if not self._lock_is_free(project.id):
            return self._result(
                "start",
                ok=True,
                already_active=True,
                project_id=project.id,
                status=current,
                message=(
                    f"Project {project.id} already has a worker holding its lock; "
                    "no duplicate was started."
                ),
            )
        proc: Any = None
        lease_acquired = False
        pid: int | None = None
        started_at: float | None = None
        try:
            proc = self._spawner(
                project.id,
                max_tasks=int(max_tasks),
                max_runtime_seconds=max_runtime_seconds,
            )
            pid = int(proc.pid)
            process = psutil.Process(pid)
            started_at = process.create_time()
            self.memory.acquire_project_worker(
                project.id,
                worker_pid=pid,
                worker_started_at=started_at,
                through_launcher=True,
            )
            lease_acquired = True
            deadline = time.monotonic() + self.startup_wait_seconds
            while time.monotonic() < deadline:
                if getattr(proc, "poll", lambda: None)() is not None:
                    break
                self._sleeper(0.05)
            exit_code = getattr(proc, "poll", lambda: None)()
            if exit_code is not None:
                self.memory.release_project_worker(
                    project.id,
                    worker_pid=pid,
                    worker_started_at=started_at,
                    detail={
                        "reason": "worker_exited_during_startup",
                        "returncode": exit_code,
                    },
                )
                lease_acquired = False
                return self._result(
                    "start",
                    ok=False,
                    project_id=project.id,
                    message=(
                        f"Worker for project {project.id} exited immediately "
                        f"(code {exit_code}).{self._log_tail(project.id)}"
                    ),
                )
        except Exception as exc:
            if lease_acquired and pid is not None and started_at is not None:
                try:
                    self.memory.release_project_worker(
                        project.id,
                        worker_pid=pid,
                        worker_started_at=started_at,
                        detail={"reason": "startup_failed"},
                    )
                except Exception:
                    pass
            if proc is not None:
                self._terminate(proc)
            return self._result(
                "start",
                ok=False,
                project_id=project.id,
                message=f"Could not start a project worker: {exc}",
            )
        if isinstance(proc, subprocess.Popen):
            processes.reap(proc)
        status = self._status(project.id)
        if status.get("worker_pid"):  # the worker's own, when a launcher started it
            pid = int(status["worker_pid"])
            started_at = status.get("worker_started_at") or started_at
        return self._result(
            "start",
            ok=True,
            project_id=project.id,
            worker_pid=pid,
            worker_started_at=started_at,
            worker_alive=True,
            status=status,
            message=(
                f"Started project worker PID {pid} for {project.id}. "
                f"{status['message']}"
            ),
        )

    def continue_project(
        self,
        project_id: str | None = None,
        *,
        max_tasks: int = 10,
        max_runtime_seconds: int | None = None,
    ) -> dict[str, Any]:
        try:
            project = self._resolve_project(project_id)
        except Exception as exc:
            return self._result(
                "continue",
                ok=False,
                project_id=project_id,
                message=f"Could not read the project store: {exc}",
            )
        if project is None:
            return self._result(
                "continue",
                ok=False,
                project_id=project_id,
                message="No autonomy project is stored.",
            )
        if project.status == "paused":
            try:
                project = _manager(self.memory).resume(project.id)
            except Exception as exc:
                return self._result(
                    "continue",
                    ok=False,
                    project_id=project.id,
                    message=f"Could not resume project {project.id}: {exc}",
                )
        if project.status != "authorized":
            return self._result(
                "continue",
                ok=False,
                project_id=project.id,
                message=(
                    f"Project {project.id} is {project.status}; it cannot be "
                    "continued. Only paused or authorized projects can resume."
                ),
            )
        result = self.start(
            project.id,
            max_tasks=max_tasks,
            max_runtime_seconds=max_runtime_seconds,
        )
        result["action"] = "continue"
        if result.get("ok"):
            if result.get("already_active"):
                result["message"] = (
                    f"Project {project.id} is already being worked on; the live "
                    "worker was left in place."
                )
            else:
                result["message"] = (
                    f"Continuing project {project.id}. {result['message']}"
                )
        return result

    def pause(self, project_id: str | None = None) -> dict[str, Any]:
        try:
            project = self._resolve_project(project_id)
        except Exception as exc:
            return self._result(
                "pause",
                ok=False,
                project_id=project_id,
                message=f"Could not read the project store: {exc}",
            )
        if project is None:
            return self._result(
                "pause",
                ok=False,
                project_id=project_id,
                message="No autonomy project is stored.",
            )
        try:
            project = _manager(self.memory).pause(project.id)
            status = self._status(project.id)
        except Exception as exc:
            return self._result(
                "pause",
                ok=False,
                project_id=project.id,
                message=f"Could not pause project {project.id}: {exc}",
            )
        return self._result(
            "pause",
            ok=True,
            project_id=project.id,
            status=status,
            message=(
                f"Pause recorded for project {project.id}. An in-flight task may "
                "finish before the worker exits."
            ),
        )

    def stop(self, project_id: str | None = None) -> dict[str, Any]:
        try:
            project = self._resolve_project(project_id)
        except Exception as exc:
            return self._result(
                "stop",
                ok=False,
                project_id=project_id,
                message=f"Could not read the project store: {exc}",
            )
        if project is None:
            return self._result(
                "stop",
                ok=False,
                project_id=project_id,
                message="No autonomy project is stored.",
            )
        try:
            project = _manager(self.memory).stop(project.id)
            status = self._status(project.id)
        except Exception as exc:
            return self._result(
                "stop",
                ok=False,
                project_id=project.id,
                message=f"Could not stop project {project.id}: {exc}",
            )
        return self._result(
            "stop",
            ok=True,
            project_id=project.id,
            status=status,
            message=(
                f"Stop recorded for project {project.id}. An in-flight task may "
                "finish before the worker exits; stopped projects cannot resume."
            ),
        )

    def cancel(self, project_id: str) -> dict[str, Any]:
        """Stop now, in the middle of a task: the worker and what it started end.

        The interrupted task is left for review, never counted as done.
        """
        project = self.memory.get_project(project_id)
        if project is None:
            return self._result(
                "cancel",
                ok=False,
                project_id=project_id,
                message="That task isn't stored.",
            )
        if project.status in ("authorized", "paused"):
            project = _manager(self.memory).stop(project_id)
        worker = processes.stop_tree(project.worker_pid, project.worker_started_at)
        # The executor is a child of the worker, but a dead worker may have left it.
        try:
            self.memory.recover_interrupted_tasks(project_id)
        except RuntimeError as exc:
            return self._result(
                "cancel", ok=False, project_id=project_id, message=str(exc)
            )
        ok = worker not in ("access_denied", "still_running")
        return self._result(
            "cancel",
            ok=ok,
            project_id=project_id,
            worker=worker,
            message=(
                "Cancelled. Its worker is no longer running."
                if ok
                else "I recorded the cancel, but couldn't end its worker."
            ),
        )

    def inspect(self, project_id: str | None = None) -> dict[str, Any]:
        try:
            project = self._resolve_project(project_id)
            if project is None:
                return self._result(
                    "status",
                    ok=False,
                    project_id=project_id,
                    message="No autonomy project is stored.",
                )
            status = self._status(project.id)
            return self._result(
                "status",
                ok=True,
                project_id=project.id,
                status=status,
                worker_pid=status.get("worker_pid"),
                worker_alive=bool(status.get("worker_alive")),
                message=status["message"],
            )
        except Exception as exc:
            return self._result(
                "status",
                ok=False,
                project_id=project_id,
                message=f"Could not read project status: {exc}",
            )


_DEFAULT_LOCK = threading.Lock()
_DEFAULT_CONTROLLER: ProjectWorkerController | None = None


def default_controller() -> ProjectWorkerController:
    """Shared controller for chat tools and HTTP actions."""
    global _DEFAULT_CONTROLLER
    with _DEFAULT_LOCK:
        if _DEFAULT_CONTROLLER is None:
            _DEFAULT_CONTROLLER = ProjectWorkerController(TaskMemory())
        return _DEFAULT_CONTROLLER


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run one authorized autonomy project worker."
    )
    parser.add_argument("project_id")
    parser.add_argument("--max-tasks", type=int, default=10)
    parser.add_argument("--max-runtime-seconds", type=int, default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        result = run_project_worker(
            args.project_id,
            max_tasks=args.max_tasks,
            max_runtime_seconds=args.max_runtime_seconds,
        )
        print(f"{result.status}: {result.message}", flush=True)
        return 0
    except Exception as exc:
        logging.getLogger(__name__).exception("Project worker failed")
        print(f"Project worker failed: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":  # pragma: no cover - exercised as a subprocess
    raise SystemExit(main())


__all__ = [
    "ProjectWorkerController",
    "ProjectWorkerLease",
    "default_controller",
    "run_project_worker",
    "worker_lock_path",
    "worker_log_path",
]
