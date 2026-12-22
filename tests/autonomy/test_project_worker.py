from __future__ import annotations

import os
import subprocess
import sys
import time

import psutil
import pytest

from ultron.autonomy.autonomy_engine import EngineResult
from ultron.autonomy.project_worker import (
    ProjectWorkerController,
    run_project_worker,
)
from ultron.autonomy.task_manager import TaskManager
from ultron.autonomy.task_memory import TaskMemory


def _plan(workspace):
    return {
        "schema_version": 1,
        "objective": "Exercise a harmless worker lease.",
        "workspace": str(workspace),
        "model": "ollama/qwen3:4b",
        "max_opencode_calls": 2,
        "max_runtime_seconds": 300,
        "tasks": [
            {
                "key": "first",
                "title": "First task",
                "milestone": "Foundation",
                "prompt": "Do harmless work.",
                "verification": [["python", "-c", "pass"]],
            }
        ],
    }


def _authorized_project(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    manager = TaskManager(memory)
    project = manager.create_project(_plan(tmp_path))
    manager.authorize_project(project.id)
    return memory, manager, project


def _sleeper(seconds: float) -> None:
    time.sleep(min(seconds, 0.01))


def test_project_worker_lease_is_idempotent_and_excludes_other_live_workers(
    tmp_path,
):
    memory, _manager, project = _authorized_project(tmp_path)
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    try:
        child_started = psutil.Process(child.pid).create_time()
        first = memory.acquire_project_worker(
            project.id,
            worker_pid=child.pid,
            worker_started_at=child_started,
        )
        assert first.worker_pid == child.pid
        assert first.worker_heartbeat_at

        # The same process identity confirms the lease without conflict.
        same = memory.acquire_project_worker(
            project.id,
            worker_pid=child.pid,
            worker_started_at=child_started,
        )
        assert same.worker_pid == child.pid

        # A different live worker is refused while the lease is held.
        with pytest.raises(RuntimeError, match="Another worker is already active"):
            memory.acquire_project_worker(
                project.id,
                worker_pid=os.getpid(),
                worker_started_at=psutil.Process().create_time(),
            )

        # Only the owning process identity may heartbeat or release.
        with pytest.raises(ValueError, match="no longer held"):
            memory.heartbeat_project_worker(
                project.id,
                worker_pid=os.getpid(),
                worker_started_at=psutil.Process().create_time(),
            )
        assert not memory.release_project_worker(
            project.id,
            worker_pid=os.getpid(),
            worker_started_at=psutil.Process().create_time(),
        )
        assert memory.heartbeat_project_worker(
            project.id,
            worker_pid=child.pid,
            worker_started_at=child_started,
        ) is None
        assert memory.release_project_worker(
            project.id,
            worker_pid=child.pid,
            worker_started_at=child_started,
        )
        cleared = memory.get_project(project.id)
        assert cleared is not None and cleared.worker_pid is None
    finally:
        child.terminate()
        try:
            child.wait(timeout=5)
        except Exception:
            child.kill()
        memory.close()


def test_run_project_worker_records_and_releases_its_lease(tmp_path):
    memory, _manager, project = _authorized_project(tmp_path)
    seen = {}

    class FakeEngine:
        def run(self, project_id, **kwargs):
            current = memory.get_project(project_id)
            seen["project"] = current
            seen["kwargs"] = kwargs
            return EngineResult(project_id, "completed", 1, 1, "ok")

    def factory(manager, mem):
        assert manager.memory is memory
        assert mem is memory
        return FakeEngine()

    try:
        result = run_project_worker(
            project.id,
            max_tasks=2,
            memory=memory,
            engine_factory=factory,
        )
        assert result.status == "completed"
        assert seen["project"] is not None
        assert seen["project"].worker_pid == os.getpid()
        assert seen["kwargs"]["continuous"] is True
        assert seen["kwargs"]["max_tasks"] == 2
        after = memory.get_project(project.id)
        assert after is not None and after.worker_pid is None
    finally:
        memory.close()


def test_run_project_worker_refuses_unauthorized_project_without_lease(tmp_path):
    memory, _manager, project = _authorized_project(tmp_path)
    memory.set_project_status(project.id, "paused")
    called = []
    try:
        result = run_project_worker(
            project.id,
            memory=memory,
            engine_factory=lambda *_a: called.append(1),
        )
        assert result.status == "paused"
        assert "no work was started" in result.message
        assert not called
        current = memory.get_project(project.id)
        assert current is not None and current.worker_pid is None
    finally:
        memory.close()


def test_controller_starts_one_worker_verifies_it_and_detects_death(tmp_path):
    memory, _manager, project = _authorized_project(tmp_path)
    spawned = []

    def spawner(project_id, *, max_tasks, max_runtime_seconds):
        assert project_id == project.id
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"]
        )
        spawned.append(proc)
        return proc

    controller = ProjectWorkerController(
        memory,
        spawner=spawner,
        sleeper=_sleeper,
        startup_wait_seconds=0.02,
    )
    try:
        started = controller.start(project.id, max_tasks=2)
        assert started["ok"]
        assert started["worker_pid"] == spawned[0].pid
        assert started["status"]["state"] == "RUNNING"
        assert started["status"]["worker_alive"] is True
        assert started["status"]["worker_pid"] == spawned[0].pid
        assert started["status"]["worker_heartbeat_at_utc"]

        duplicate = controller.start(project.id, max_tasks=2)
        assert duplicate["ok"] and duplicate.get("already_active")
        assert len(spawned) == 1

        inspected = controller.inspect(project.id)
        assert inspected["ok"] and inspected["worker_alive"]

        spawned[0].terminate()
        spawned[0].wait(timeout=5)
        dead = controller.inspect(project.id)
        assert dead["ok"]
        assert dead["status"]["worker_alive"] is False
        assert dead["status"]["state"] != "RUNNING"
        assert dead["status"]["worker_active"] is False
    finally:
        for proc in spawned:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
        memory.close()


def test_controller_reports_immediate_exit_and_clears_the_lease(tmp_path):
    memory, _manager, project = _authorized_project(tmp_path)

    class DeadProcess:
        pid = os.getpid()

        def poll(self):
            return 1

        def terminate(self):
            pass

    controller = ProjectWorkerController(
        memory,
        spawner=lambda *_a, **_k: DeadProcess(),
        sleeper=_sleeper,
        startup_wait_seconds=0.01,
    )
    try:
        result = controller.start(project.id)
        assert not result["ok"]
        assert "exited immediately" in result["message"]
        current = memory.get_project(project.id)
        assert current is not None and current.worker_pid is None
    finally:
        memory.close()


def test_controller_continue_resumes_paused_project_and_pause_stops_resume(
    tmp_path,
):
    memory, manager, project = _authorized_project(tmp_path)
    manager.pause(project.id)
    spawned = []

    def spawner(_project_id, *, max_tasks, max_runtime_seconds):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"]
        )
        spawned.append(proc)
        return proc

    controller = ProjectWorkerController(
        memory,
        spawner=spawner,
        sleeper=_sleeper,
        startup_wait_seconds=0.02,
    )
    try:
        resumed = controller.continue_project(project.id, max_tasks=1)
        assert resumed["ok"]
        assert resumed["project_id"] == project.id
        current = memory.get_project(project.id)
        assert current is not None and current.status == "authorized"
        assert current.worker_pid == spawned[0].pid

        paused = controller.pause(project.id)
        assert paused["ok"]
        current = memory.get_project(project.id)
        assert current is not None and current.status == "paused"
        refused = controller.continue_project(project.id)
        assert refused["ok"] and refused.get("already_active")
    finally:
        for proc in spawned:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
        memory.close()


def test_controller_stop_is_terminal(tmp_path):
    memory, _manager, project = _authorized_project(tmp_path)
    controller = ProjectWorkerController(memory, spawner=lambda *_a, **_k: None)
    try:
        stopped = controller.stop(project.id)
        assert stopped["ok"]
        assert stopped["status"]["state"] == "IDLE"
        assert "stopped" in stopped["message"]
        current = memory.get_project(project.id)
        assert current is not None and current.status == "stopped"
        assert not controller.continue_project(project.id)["ok"]
    finally:
        memory.close()
