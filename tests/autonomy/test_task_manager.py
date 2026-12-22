from __future__ import annotations

import json
import os

import psutil
import pytest

from ultron.autonomy.models import TaskState
from ultron.autonomy.task_manager import PlanValidationError, TaskManager
from ultron.autonomy.task_memory import TaskMemory


@pytest.fixture
def memory(tmp_path):
    store = TaskMemory(tmp_path / "autonomy.db")
    yield store
    store.close()


def plan(workspace, tasks=None, **overrides):
    result = {
        "schema_version": 1,
        "objective": "Add a harmless generated text file and test it.",
        "workspace": str(workspace),
        "model": "ollama/qwen3:4b",
        "max_opencode_calls": 5,
        "max_runtime_seconds": 300,
        "tasks": tasks
        or [
            {
                "key": "write",
                "title": "Write fixture",
                "milestone": "One",
                "prompt": "Create a harmless fixture.",
                "verification": [["python", "-c", "print('verified')"]],
            }
        ],
    }
    result.update(overrides)
    return result


def test_project_requires_explicit_authorization_and_task_approval(memory, tmp_path):
    content = plan(
        tmp_path,
        [
            {
                "key": "sensitive",
                "title": "Gated task",
                "prompt": "Do the explicitly scoped work.",
                "requires_approval": True,
                "verification": [["python", "-c", "print('ok')"]],
            }
        ],
    )
    manager = TaskManager(memory)
    project = manager.create_project(content)
    task = memory.get_tasks(project.id)[0]
    assert project.status == "draft"
    assert task.state == TaskState.WAITING_APPROVAL

    manager.authorize_project(project.id)
    assert memory.get_project(project.id).status == "authorized"
    assert memory.get_task(task.id).state == TaskState.WAITING_APPROVAL

    manager.approve_task(project.id, task.id)
    assert memory.get_task(task.id).state == TaskState.QUEUED


def test_identical_project_plan_cannot_be_imported_twice(memory, tmp_path):
    manager = TaskManager(memory)
    project_plan = plan(tmp_path)
    manager.create_project(project_plan)
    with pytest.raises(PlanValidationError, match="already imported"):
        manager.create_project(project_plan)


def test_plan_rejects_cycles_unknown_dependencies_and_missing_verification(
    memory, tmp_path
):
    manager = TaskManager(memory)
    cyclic = plan(
        tmp_path,
        [
            {
                "key": "a",
                "title": "A",
                "prompt": "A",
                "depends_on": ["b"],
                "verification": [["python", "-c", "pass"]],
            },
            {
                "key": "b",
                "title": "B",
                "prompt": "B",
                "depends_on": ["a"],
                "verification": [["python", "-c", "pass"]],
            },
        ],
    )
    with pytest.raises(PlanValidationError, match="cycle"):
        manager.create_project(cyclic)

    missing = plan(tmp_path)
    missing["tasks"][0]["verification"] = []
    with pytest.raises(PlanValidationError, match="verification"):
        manager.create_project(missing)


def test_task_dependencies_are_claimed_only_after_prerequisite_completes(
    memory, tmp_path
):
    manager = TaskManager(memory)
    project = manager.create_project(
        plan(
            tmp_path,
            [
                {
                    "key": "first",
                    "title": "First",
                    "prompt": "first",
                    "verification": [["python", "-c", "pass"]],
                },
                {
                    "key": "second",
                    "title": "Second",
                    "prompt": "second",
                    "depends_on": ["first"],
                    "verification": [["python", "-c", "pass"]],
                },
            ],
        )
    )
    manager.authorize_project(project.id)
    first = memory.claim_next_task(project.id)
    assert first and first.task_key == "first"
    assert first.state == TaskState.QUEUED
    assert first.attempts == 0
    assert memory.get_project(project.id).opencode_calls == 0
    assert memory.claim_next_task(project.id) is None
    assert memory.recover_interrupted_tasks(project.id) == 0
    first = memory.claim_next_task(project.id)
    assert first and first.state == TaskState.QUEUED

    memory.mark_task_running(
        first.id,
        claim_id=first.claim_id,
        worker_pid=os.getpid(),
        worker_started_at=psutil.Process().create_time(),
        process_id=os.getpid(),
    )
    memory.finish_task(
        first.id,
        state=TaskState.COMPLETED,
        result="ok",
        detail={"verification": [{"argv": ["python", "-c", "pass"], "returncode": 0}]},
    )
    second = memory.claim_next_task(project.id)
    assert second and second.task_key == "second"
    assert second.state == TaskState.QUEUED


def test_task_cannot_complete_without_matching_successful_verifier_evidence(
    memory, tmp_path
):
    manager = TaskManager(memory)
    project = manager.create_project(plan(tmp_path))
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

    with pytest.raises(ValueError, match="successful evidence"):
        memory.finish_task(task.id, state=TaskState.COMPLETED, result="claimed done")

    assert memory.get_task(task.id).state == TaskState.RUNNING
    assert memory.claim_next_task(project.id) is None


def test_retry_claim_preserves_failure_feedback(memory, tmp_path):
    manager = TaskManager(memory)
    project = manager.create_project(plan(tmp_path))
    manager.authorize_project(project.id)
    first = memory.claim_next_task(project.id)
    assert first
    memory.mark_task_running(
        first.id,
        claim_id=first.claim_id,
        worker_pid=os.getpid(),
        worker_started_at=psutil.Process().create_time(),
        process_id=os.getpid(),
    )
    memory.finish_task(
        first.id,
        state=TaskState.QUEUED,
        error="Verifier output: missing format_greeting",
    )

    retry = memory.claim_next_task(project.id)

    assert retry
    assert retry.attempts == 1
    assert "missing format_greeting" in retry.error
    memory.mark_task_running(
        retry.id,
        claim_id=retry.claim_id,
        worker_pid=os.getpid(),
        worker_started_at=psutil.Process().create_time(),
        process_id=os.getpid(),
    )
    assert memory.get_task(retry.id).attempts == 2
    assert memory.get_project(project.id).opencode_calls == 2


def test_legacy_pending_rows_are_migrated_to_queued(tmp_path):
    database = tmp_path / "legacy-pending.db"
    memory = TaskMemory(database)
    project = TaskManager(memory).create_project(plan(tmp_path))
    TaskManager(memory).authorize_project(project.id)
    memory._conn.execute(
        "UPDATE autonomy_tasks SET state=? WHERE project_id=?",
        (TaskState.PENDING.value, project.id),
    )
    memory._conn.commit()
    memory.close()

    upgraded = TaskMemory(database)
    try:
        assert upgraded.get_tasks(project.id)[0].state == TaskState.QUEUED
        claimed = upgraded.claim_next_task(project.id)
        assert claimed and claimed.state == TaskState.QUEUED
    finally:
        upgraded.close()


def test_plan_import_reads_json_and_applies_workspace_allowlist(memory, tmp_path):
    workspace = tmp_path / "allowed"
    workspace.mkdir()
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan(workspace)), encoding="utf-8")
    manager = TaskManager(memory, allowed_roots=[workspace])
    assert manager.import_plan(plan_path).workspace == str(workspace.resolve())

    denied = TaskManager(memory, allowed_roots=[tmp_path / "other"])
    with pytest.raises(PlanValidationError, match="allow-listed"):
        denied.import_plan(plan_path)


def test_execution_call_limit_has_a_generic_plan_name(memory, tmp_path):
    project = TaskManager(memory).create_project(
        plan(tmp_path, max_execution_calls=2, max_opencode_calls=2)
    )
    assert project.max_opencode_calls == 2

    mismatched_aliases = plan(
        tmp_path,
        max_execution_calls=2,
        max_opencode_calls=3,
    )
    with pytest.raises(PlanValidationError, match="must have the same value"):
        TaskManager(memory).create_project(mismatched_aliases)


def test_native_task_browser_hosts_are_scoped_normalized_and_persisted(
    memory, tmp_path
):
    content = plan(
        tmp_path,
        agent="native_react",
        tasks=[
            {
                "key": "research",
                "title": "Read documentation",
                "prompt": "Read only the approved documentation.",
                "browser_hosts": ["Docs.Example.com."],
                "verification": [["python", "-c", "print('reviewed')"]],
            }
        ],
    )

    project = TaskManager(memory).create_project(content)
    task = memory.get_tasks(project.id)[0]

    assert task.browser_hosts == ("docs.example.com",)
    assert json.loads(
        memory._conn.execute(
            "SELECT browser_hosts FROM autonomy_tasks WHERE id=?", (task.id,)
        ).fetchone()["browser_hosts"]
    ) == ["docs.example.com"]

    from ultron.autonomy.progress_reporter import ProgressReporter

    report = ProgressReporter(memory, tmp_path / "reports")
    payload = report.status_payload(project.id, detailed=True)
    assert payload["tasks"][0]["browser_hosts"] == ["docs.example.com"]
    assert "docs.example.com" in report.render_markdown(project.id)


def test_browser_hosts_are_rejected_for_opencode_tasks_and_private_hosts(
    memory, tmp_path
):
    with pytest.raises(PlanValidationError, match="only for native_react"):
        TaskManager(memory).create_project(
            plan(
                tmp_path,
                tasks=[
                    {
                        "key": "research",
                        "title": "Read documentation",
                        "prompt": "Read the documentation.",
                        "browser_hosts": ["docs.example.com"],
                        "verification": [["python", "-c", "pass"]],
                    }
                ],
            )
        )

    with pytest.raises(PlanValidationError, match="Invalid browser_hosts"):
        TaskManager(memory).create_project(
            plan(
                tmp_path,
                agent="native_react",
                tasks=[
                    {
                        "key": "research",
                        "title": "Read local service",
                        "prompt": "Read a local service.",
                        "browser_hosts": ["127.0.0.1"],
                        "verification": [["python", "-c", "pass"]],
                    }
                ],
            )
        )


def test_legacy_project_and_task_schema_add_worker_configuration(tmp_path):
    import sqlite3

    database = tmp_path / "legacy.db"
    connection = sqlite3.connect(database)
    connection.execute(
        """CREATE TABLE autonomy_projects (
            id TEXT PRIMARY KEY,
            plan_hash TEXT NOT NULL UNIQUE,
            objective TEXT NOT NULL,
            workspace TEXT NOT NULL,
            model TEXT NOT NULL,
            status TEXT NOT NULL,
            authorized_at TEXT,
            max_opencode_calls INTEGER NOT NULL,
            opencode_calls INTEGER NOT NULL DEFAULT 0,
            max_runtime_seconds INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    connection.execute(
        """CREATE TABLE autonomy_tasks (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES autonomy_projects(id),
            task_key TEXT NOT NULL,
            title TEXT NOT NULL,
            milestone TEXT NOT NULL,
            prompt TEXT NOT NULL,
            dependencies TEXT NOT NULL,
            priority INTEGER NOT NULL,
            state TEXT NOT NULL,
            requires_approval INTEGER NOT NULL,
            retry_safe INTEGER NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL,
            timeout_seconds INTEGER NOT NULL,
            verification TEXT NOT NULL,
            opencode_session TEXT,
            result TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            files_modified TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            claim_id TEXT,
            worker_pid INTEGER,
            worker_started_at REAL,
            executor_pid INTEGER,
            executor_started_at REAL,
            UNIQUE(project_id, task_key)
        )"""
    )
    connection.close()

    upgraded = TaskMemory(database)

    project_columns = {
        row["name"]
        for row in upgraded._conn.execute(
            "PRAGMA table_info(autonomy_projects)"
        ).fetchall()
    }
    task_columns = {
        row["name"]
        for row in upgraded._conn.execute(
            "PRAGMA table_info(autonomy_tasks)"
        ).fetchall()
    }
    assert {
        "agent",
        "max_memory_mb",
    } <= project_columns
    assert {
        "executor_pid",
        "executor_started_at",
        "browser_hosts",
    } <= task_columns
    upgraded.close()
