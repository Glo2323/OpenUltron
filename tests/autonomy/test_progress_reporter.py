from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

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
            detail={
                "verification": [
                    {
                        "argv": ["python", "-c", "pass"],
                        "returncode": 0,
                    }
                ]
            },
        )
        after = reporter.status_payload(project.id, detailed=True)
        assert after["state"] == ExecutionState.QUEUED
        assert after["tasks"][0]["result"] == "verified fixture output"
        assert after["tasks"][1]["dependencies"] == ["first"]
        completed = memory.get_task(queued.id)
        assert completed.verified
        assert completed.started_at and completed.finished_at
        assert datetime.fromisoformat(completed.started_at).utcoffset() == timedelta(0)
        assert datetime.fromisoformat(completed.finished_at).utcoffset() == timedelta(0)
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
            worker_pid=2_147_483_647,
            worker_started_at=1.0,
            process_id=2_147_483_647,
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
            worker_pid=2_147_483_647,
            worker_started_at=1.0,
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
            worker_pid=2_147_483_647,
            worker_started_at=1.0,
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


def test_recovery_leaves_a_verified_live_worker_and_its_executor_alone(tmp_path):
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
            process_started_at=psutil.Process(process.pid).create_time(),
        )

        assert memory.recover_interrupted_tasks(project.id) == 0
        assert memory.get_task(queued.id).state == TaskState.RUNNING
        assert process.poll() is None
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        memory.close()


def test_unverified_legacy_completion_is_migrated_to_unknown(tmp_path):
    db_path = tmp_path / "legacy.db"
    memory = TaskMemory(db_path)
    manager = TaskManager(memory)
    project = manager.create_project(
        {**_plan(tmp_path), "tasks": [_plan(tmp_path)["tasks"][0]]}
    )
    manager.authorize_project(project.id)
    task = memory.get_tasks(project.id)[0]
    with memory._conn:
        memory._conn.execute(
            """UPDATE autonomy_tasks
               SET state=?, result=?, finished_at=?
               WHERE id=?""",
            (
                TaskState.COMPLETED.value,
                "legacy assistant claim",
                "2025-01-15T12:00:00+00:00",
                task.id,
            ),
        )
        memory._event_locked(
            project.id, task.id, "task_completed", "malformed legacy audit detail", {}
        )
        memory._conn.execute(
            """UPDATE autonomy_events SET detail='[]'
               WHERE task_id=? AND kind='task_completed'""",
            (task.id,),
        )
    memory.close()

    migrated = TaskMemory(db_path)
    try:
        task = migrated.get_task(task.id)
        assert task.state == TaskState.UNKNOWN
        assert not task.verified
        status = ProgressReporter(migrated).status_payload(project.id)
        assert status["state"] == ExecutionState.UNKNOWN
        assert status["tasks"][0]["state"] == TaskState.UNKNOWN
        assert status["counts"][TaskState.UNKNOWN.value] == 1
        assert migrated.claim_next_task(project.id) is None
    finally:
        migrated.close()


def test_legacy_completion_migration_preserves_audited_verifier_evidence(tmp_path):
    db_path = tmp_path / "legacy-verified.db"
    memory = TaskMemory(db_path)
    project = TaskManager(memory).create_project(
        {**_plan(tmp_path), "tasks": [_plan(tmp_path)["tasks"][0]]}
    )
    memory.authorize_project(project.id)
    task = memory.get_tasks(project.id)[0]
    evidence = [
        {
            "argv": ["python", "-c", "pass"],
            "returncode": 0,
            "timed_out": False,
            "resource_limited": False,
        }
    ]
    with memory._conn:
        memory._conn.execute(
            """UPDATE autonomy_tasks
               SET state=?, result=?, finished_at=?
               WHERE id=?""",
            (
                TaskState.COMPLETED.value,
                "legacy verified result",
                "2025-01-15T12:00:00+00:00",
                task.id,
            ),
        )
        memory._event_locked(
            project.id,
            task.id,
            "task_completed",
            "legacy completion with verifier evidence",
            {"verification": evidence},
        )
    memory.close()

    migrated = TaskMemory(db_path)
    try:
        task = migrated.get_task(task.id)
        assert task.state == TaskState.COMPLETED
        assert task.verified
        status = ProgressReporter(migrated).status_payload(project.id, detailed=False)
        assert status["state"] == ExecutionState.COMPLETED
        assert status["completed_count"] == 1
    finally:
        migrated.close()


def test_completed_project_with_incomplete_tasks_reports_unknown(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        manager = TaskManager(memory)
        project = manager.create_project(
            {**_plan(tmp_path), "tasks": [_plan(tmp_path)["tasks"][0]]}
        )
        with memory._conn:
            memory._conn.execute(
                "UPDATE autonomy_projects SET status='completed' WHERE id=?",
                (project.id,),
            )

        status = ProgressReporter(memory).status_payload(project.id, detailed=False)
        assert status["state"] == ExecutionState.UNKNOWN
        assert "not every task" in status["message"]
        assert not status["worker_active"]
    finally:
        memory.close()


def test_lifecycle_timestamps_remain_utc_and_render_in_request_timezone(
    tmp_path, monkeypatch
):
    from ultron.core import config as config_module
    from ultron.prompt.time_context import reset_request_timezone, set_request_timezone

    monkeypatch.setattr(
        config_module,
        "load_config",
        lambda: SimpleNamespace(
            system_prompt=SimpleNamespace(timezone="America/Los_Angeles")
        ),
    )
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        manager = TaskManager(memory)
        project = manager.create_project(
            {**_plan(tmp_path), "tasks": [_plan(tmp_path)["tasks"][0]]}
        )
        manager.authorize_project(project.id)
        task = memory.claim_next_task(project.id)
        assert task
        memory.mark_task_running(
            task.id,
            claim_id=task.claim_id,
            worker_pid=os.getpid(),
            worker_started_at=psutil.Process().create_time(),
            process_id=os.getpid(),
        )
        fixed_utc = "2025-01-15T12:00:00+00:00"
        with memory._conn:
            memory._conn.execute(
                """UPDATE autonomy_projects
                   SET created_at=?, authorized_at=?, updated_at=? WHERE id=?""",
                (fixed_utc, fixed_utc, fixed_utc, project.id),
            )
            memory._conn.execute(
                "UPDATE autonomy_tasks SET started_at=? WHERE id=?",
                (fixed_utc, task.id),
            )

        token = set_request_timezone("Asia/Kolkata")
        try:
            reporter = ProgressReporter(memory)
            status = reporter.status_payload(project.id)
            repeated = reporter.status_payload(project.id)
            assert status["timezone"] == "Asia/Kolkata"
            assert status["updated_at_utc"] == fixed_utc
            assert status["updated_at_local"] == "2025-01-15T17:30:00+05:30"
            assert status["project"]["created_at_local"] == (
                "2025-01-15T17:30:00+05:30"
            )
            assert status["tasks"][0]["started_at_utc"] == fixed_utc
            assert status["tasks"][0]["started_at_local"] == (
                "2025-01-15T17:30:00+05:30"
            )
            assert repeated["updated_at_utc"] == fixed_utc
            markdown = reporter.render_markdown(project.id)
            assert "Asia/Kolkata" in markdown
            assert "UTC 2025-01-15T12:00:00+00:00" in markdown
        finally:
            reset_request_timezone(token)
    finally:
        memory.close()
