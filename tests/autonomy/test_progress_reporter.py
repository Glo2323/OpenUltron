from __future__ import annotations

import os
import subprocess
import sys

import psutil

from ultron.autonomy.models import ExecutionState, TaskState
from ultron.autonomy.progress_reporter import ProgressReporter
from ultron.autonomy.task_manager import TaskManager
from ultron.autonomy.task_memory import TaskMemory


def _plan(workspace):
    return {
        "schema_version": 1,
        "objective": "Track a harmless test project from persisted evidence.",
        "workspace": str(workspace),
        "model": "ollama/qwen3:4b",
        "max_opencode_calls": 3,
        "max_runtime_seconds": 300,
        "tasks": [
            {
                "key": "first",
                "title": "First task",
                "milestone": "Foundation",
                "prompt": "Do harmless work.",
                "verification": [["python", "-c", "pass"]],
            },
            {
                "key": "second",
                "title": "Second task",
                "milestone": "Release check",
                "prompt": "Do another harmless task.",
                "depends_on": ["first"],
                "verification": [["python", "-c", "pass"]],
            },
        ],
    }


def test_status_is_queued_until_active_process_is_persisted(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        manager = TaskManager(memory)
        project = manager.create_project(_plan(tmp_path))
        reporter = ProgressReporter(memory, tmp_path / "reports")

        assert reporter.snapshot(project.id)["state"] == ExecutionState.IDLE
        manager.authorize_project(project.id)
        queued = memory.claim_next_task(project.id)
        assert queued and queued.state == TaskState.QUEUED
        before_start = reporter.status_payload(project.id, detailed=False)
        assert before_start["state"] == ExecutionState.QUEUED
        assert not before_start["worker_active"]
        assert memory.get_project(project.id).opencode_calls == 0

        memory.mark_task_running(
            queued.id,
            claim_id=queued.claim_id,
            worker_pid=os.getpid(),
            worker_started_at=psutil.Process().create_time(),
            process_id=os.getpid(),
        )
        active = reporter.status_payload(project.id, detailed=False)
        assert active["state"] == ExecutionState.RUNNING
        assert active["worker_active"]
        assert active["active_task"]["key"] == "first"

        memory.finish_task(
            queued.id,
            state=TaskState.COMPLETED,
            result="verified fixture output",
            detail={"verification": [{"returncode": 0}]},
        )
        after = reporter.status_payload(project.id, detailed=True)
        assert after["state"] == ExecutionState.QUEUED
        assert after["tasks"][0]["result"] == "verified fixture output"
        assert after["tasks"][1]["dependencies"] == ["first"]
        assert [item["name"] for item in after["milestones"]] == [
            "Foundation",
            "Release check",
        ]
    finally:
        memory.close()


def test_stale_running_record_is_never_reported_as_active(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        manager = TaskManager(memory)
        project = manager.create_project(
            {
                **_plan(tmp_path),
                "tasks": [_plan(tmp_path)["tasks"][0]],
            }
        )
        manager.authorize_project(project.id)
        queued = memory.claim_next_task(project.id)
        assert queued
        memory.mark_task_running(
            queued.id,
            claim_id=queued.claim_id,
            worker_pid=2_147_483_647,
            worker_started_at=1.0,
            process_id=2_147_483_647,
        )

        reporter = ProgressReporter(memory)
        status = reporter.status_payload(project.id, detailed=False)
        assert status["state"] == ExecutionState.BLOCKED
        assert not status["worker_active"]
        assert "not verifiably alive" in status["message"]
        assert "persisted as RUNNING" in status["message"]
    finally:
        memory.close()


def test_recovery_requires_review_and_does_not_replay_unknown_work(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        manager = TaskManager(memory)
        project = manager.create_project(
            {
                **_plan(tmp_path),
                "tasks": [_plan(tmp_path)["tasks"][0]],
            }
        )
        manager.authorize_project(project.id)
        queued = memory.claim_next_task(project.id)
        assert queued
        memory.mark_task_running(
            queued.id,
            claim_id=queued.claim_id,
            worker_pid=os.getpid(),
            worker_started_at=psutil.Process().create_time(),
            process_id=os.getpid(),
        )

        assert memory.recover_interrupted_tasks(project.id) == 1
        recovered = memory.get_task(queued.id)
        assert recovered.state == TaskState.WAITING_APPROVAL
        assert memory.claim_next_task(project.id) is None
        status = ProgressReporter(memory).status_payload(project.id, detailed=False)
        assert status["state"] == ExecutionState.BLOCKED
        assert "waiting for approval" in status["message"]
    finally:
        memory.close()


def test_recovery_terminates_only_the_matching_executor_process(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        manager = TaskManager(memory)
        project = manager.create_project(
            {**_plan(tmp_path), "tasks": [_plan(tmp_path)["tasks"][0]]}
        )
        manager.authorize_project(project.id)
        queued = memory.claim_next_task(project.id)
        assert queued
        executor_started_at = psutil.Process(process.pid).create_time()
        memory.mark_task_running(
            queued.id,
            claim_id=queued.claim_id,
            worker_pid=os.getpid(),
            worker_started_at=psutil.Process().create_time(),
            process_id=process.pid,
            process_started_at=executor_started_at,
        )

        assert memory.recover_interrupted_tasks(project.id) == 1

        assert process.wait(timeout=5) is not None
        recovered = memory.get_task(queued.id)
        assert recovered.state == TaskState.WAITING_APPROVAL
        assert recovered.executor_pid is None
        event = memory.get_events(project.id)[-1]
        assert event["detail"]["executor_cleanup"] == "terminated"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        memory.close()


def test_recovery_does_not_kill_a_reused_executor_pid(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        manager = TaskManager(memory)
        project = manager.create_project(
            {**_plan(tmp_path), "tasks": [_plan(tmp_path)["tasks"][0]]}
        )
        manager.authorize_project(project.id)
        queued = memory.claim_next_task(project.id)
        assert queued
        memory.mark_task_running(
            queued.id,
            claim_id=queued.claim_id,
            worker_pid=os.getpid(),
            worker_started_at=psutil.Process().create_time(),
            process_id=process.pid,
            process_started_at=psutil.Process(process.pid).create_time() - 10,
        )

        assert memory.recover_interrupted_tasks(project.id) == 1

        assert process.poll() is None
        event = memory.get_events(project.id)[-1]
        assert event["detail"]["executor_cleanup"] == "pid_reused"
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        memory.close()
