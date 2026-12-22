from __future__ import annotations

import os
from dataclasses import dataclass

import pytest

from ultron.autonomy.autonomy_engine import AutonomyEngine
from ultron.autonomy.models import TaskState
from ultron.autonomy.progress_reporter import ProgressReporter
from ultron.autonomy.recovery_manager import RecoveryManager
from ultron.autonomy.task_executor import ExecutionResult, VerificationResult
from ultron.autonomy.task_manager import TaskManager
from ultron.autonomy.task_memory import TaskMemory


def make_plan(workspace, *, max_calls=10, tasks=None):
    return {
        "schema_version": 1,
        "objective": "Create a harmless sample project.",
        "workspace": str(workspace),
        "model": "ollama/qwen3:4b",
        "max_opencode_calls": max_calls,
        "max_runtime_seconds": 300,
        "tasks": tasks
        or [
            {
                "key": "one",
                "title": "Task one",
                "milestone": "M1",
                "prompt": "Harmless task one.",
                "verification": [["python", "-c", "print('pass')"]],
            },
            {
                "key": "two",
                "title": "Task two",
                "milestone": "M1",
                "prompt": "Harmless task two.",
                "depends_on": ["one"],
                "verification": [["python", "-c", "print('pass')"]],
            },
            {
                "key": "three",
                "title": "Task three",
                "milestone": "M2",
                "prompt": "Harmless task three.",
                "depends_on": ["two"],
                "verification": [["python", "-c", "print('pass')"]],
            },
        ],
    }


@dataclass
class FakeExecutor:
    failures: int = 0
    verification_success: bool = True
    calls: int = 0

    @staticmethod
    def validate_model(model):
        assert model.startswith("ollama/")

    def execute(self, task, project, *, on_started=None):
        if on_started:
            on_started(os.getpid())
        self.calls += 1
        if self.failures:
            self.failures -= 1
            return ExecutionResult(False, error="temporary simulated error")
        return ExecutionResult(
            True,
            output=f"Completed {task.task_key}",
            session_id=f"session-{task.task_key}",
            reported_tokens=17,
        )

    def verify(self, task, project):
        return VerificationResult(
            self.verification_success,
            commands=tuple(
                {
                    "argv": list(argv),
                    "returncode": 0 if self.verification_success else 1,
                    "stdout": "verified",
                }
                for argv in task.verification
            ),
            error="" if self.verification_success else "verification failed",
        )

    @staticmethod
    def modified_files(workspace):
        return ["result.txt"]


@pytest.fixture
def store(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    yield memory
    memory.close()


def test_three_dependency_ordered_tasks_continue_without_another_prompt(
    store, tmp_path
):
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path))
    manager.authorize_project(project.id)
    executor = FakeExecutor()
    reporter = ProgressReporter(store, tmp_path / "reports")
    engine = AutonomyEngine(
        manager,
        executor,
        reporter=reporter,
        recovery=RecoveryManager(store, base_backoff_seconds=0, sleeper=lambda _: None),
    )

    result = engine.run(project.id, max_tasks=5, continuous=True)

    assert result.status == "completed"
    assert result.tasks_started == 3
    assert result.tasks_completed == 3
    assert executor.calls == 3
    assert [task.state for task in store.get_tasks(project.id)] == [
        TaskState.COMPLETED,
        TaskState.COMPLETED,
        TaskState.COMPLETED,
    ]
    report = (tmp_path / "reports" / f"{project.id}.md").read_text(encoding="utf-8")
    assert "verification" in report
    assert "session-one" in report
    assert "Execution state:** COMPLETED" in report
    assert "Worker-confirmed active task:** None" in report
    assert store.get_project(project.id).status == "completed"


def test_last_task_completes_project_at_per_run_task_limit(store, tmp_path):
    task = {
        "key": "only",
        "title": "Only task",
        "prompt": "Do one harmless operation.",
        "verification": [["python", "-c", "pass"]],
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=[task]))
    manager.authorize_project(project.id)
    engine = AutonomyEngine(
        manager,
        FakeExecutor(),
        reporter=ProgressReporter(store, tmp_path / "reports"),
    )

    result = engine.run(project.id, max_tasks=1)

    assert result.status == "completed"
    assert result.tasks_started == result.tasks_completed == 1
    assert store.get_project(project.id).status == "completed"


def test_retry_is_bounded_and_only_for_explicitly_retry_safe_task(store, tmp_path):
    task = {
        "key": "retry",
        "title": "Retry-safe test task",
        "prompt": "Run a harmless idempotent development operation.",
        "verification": [["python", "-c", "pass"]],
        "retry_safe": True,
        "max_attempts": 2,
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, max_calls=2, tasks=[task]))
    manager.authorize_project(project.id)
    executor = FakeExecutor(failures=1)
    engine = AutonomyEngine(
        manager,
        executor,
        recovery=RecoveryManager(store, base_backoff_seconds=0, sleeper=lambda _: None),
        reporter=ProgressReporter(store, tmp_path / "reports"),
    )

    result = engine.run(project.id, max_tasks=3)

    assert result.status == "completed"
    assert executor.calls == 2
    assert store.get_tasks(project.id)[0].attempts == 2


def test_permission_request_requires_review_even_for_retry_safe_tasks(store, tmp_path):
    task_data = {
        "key": "permission",
        "title": "Permission-gated task",
        "prompt": "Do harmless local work.",
        "retry_safe": True,
        "max_attempts": 3,
        "verification": [["python", "-c", "pass"]],
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=[task_data]))
    task = store.get_tasks(project.id)[0]

    decision = RecoveryManager(store).decide(
        task,
        execution=ExecutionResult(
            False,
            error="OpenCode permission rejected",
            permission_required=True,
        ),
    )

    assert decision.state == TaskState.WAITING_APPROVAL


def test_failed_prerequisite_blocks_dependents_and_does_not_retry_by_default(
    store, tmp_path
):
    tasks = [
        {
            "key": "first",
            "title": "First",
            "prompt": "May fail.",
            "verification": [["python", "-c", "pass"]],
        },
        {
            "key": "second",
            "title": "Second",
            "prompt": "Depends on first.",
            "depends_on": ["first"],
            "verification": [["python", "-c", "pass"]],
        },
    ]
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=tasks))
    manager.authorize_project(project.id)
    executor = FakeExecutor(failures=1)
    result = AutonomyEngine(
        manager,
        executor,
        reporter=ProgressReporter(store, tmp_path / "reports"),
    ).run(project.id)

    assert result.status == "blocked"
    assert executor.calls == 1
    assert [task.state for task in store.get_tasks(project.id)] == [
        TaskState.FAILED,
        TaskState.BLOCKED,
    ]


def test_pause_takes_effect_after_the_in_flight_task_boundary(store, tmp_path):
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path))
    manager.authorize_project(project.id)

    class PauseAfterFirstTask(FakeExecutor):
        def execute(self, task, project, *, on_started=None):
            result = super().execute(task, project, on_started=on_started)
            manager.pause(project.id)
            return result

    executor = PauseAfterFirstTask()
    result = AutonomyEngine(
        manager,
        executor,
        reporter=ProgressReporter(store, tmp_path / "reports"),
    ).run(project.id, max_tasks=3)

    tasks = store.get_tasks(project.id)
    assert result.status == "paused"
    assert executor.calls == 1
    assert tasks[0].state == TaskState.COMPLETED
    assert all(task.state == TaskState.QUEUED for task in tasks[1:])
    assert store.get_project(project.id).status == "paused"


def test_unverified_work_never_completes_task(store, tmp_path):
    task = {
        "key": "bad-test",
        "title": "Must verify",
        "prompt": "Do harmless work.",
        "verification": [["python", "-c", "fail"]],
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=[task]))
    manager.authorize_project(project.id)
    executor = FakeExecutor(verification_success=False)
    result = AutonomyEngine(
        manager,
        executor,
        reporter=ProgressReporter(store, tmp_path / "reports"),
    ).run(project.id)

    assert result.status == "blocked"
    assert store.get_tasks(project.id)[0].state == TaskState.FAILED


def test_interrupted_task_is_escalated_not_replayed(store, tmp_path):
    manager = TaskManager(store)
    project = manager.create_project(
        make_plan(tmp_path, tasks=[make_plan(tmp_path)["tasks"][0]])
    )
    manager.authorize_project(project.id)
    running = store.claim_next_task(project.id)
    assert running and running.state == TaskState.QUEUED
    store.mark_task_running(
        running.id,
        claim_id=running.claim_id,
        worker_pid=2_147_483_647,
        worker_started_at=1.0,
        process_id=2_147_483_647,
    )

    assert store.recover_interrupted_tasks(project.id) == 1
    recovered = store.get_task(running.id)
    assert recovered.state == TaskState.WAITING_APPROVAL
    assert store.claim_next_task(project.id) is None
    assert "unknown" in recovered.error.lower()


def test_task_approval_is_a_hard_gate(store, tmp_path):
    task = {
        "key": "gated",
        "title": "Needs approval",
        "prompt": "Do scoped work after review.",
        "requires_approval": True,
        "verification": [["python", "-c", "pass"]],
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=[task]))
    manager.authorize_project(project.id)
    executor = FakeExecutor()
    engine = AutonomyEngine(
        manager,
        executor,
        reporter=ProgressReporter(store, tmp_path / "reports"),
    )

    result = engine.run(project.id)
    assert result.status == "waiting_approval"
    assert executor.calls == 0

    manager.approve_task(project.id, store.get_tasks(project.id)[0].id)
    assert engine.run(project.id).status == "completed"
    assert executor.calls == 1


def test_project_call_limit_is_persistent(store, tmp_path):
    tasks = make_plan(tmp_path)["tasks"]
    project = TaskManager(store).create_project(
        make_plan(tmp_path, max_calls=1, tasks=tasks)
    )
    TaskManager(store).authorize_project(project.id)
    executor = FakeExecutor()
    result = AutonomyEngine(
        TaskManager(store),
        executor,
        reporter=ProgressReporter(store, tmp_path / "reports"),
    ).run(project.id)
    assert result.status == "execution_limit"
    assert executor.calls == 1
    assert store.get_project(project.id).opencode_calls == 1


def test_executor_without_verified_start_never_claims_running(store, tmp_path):
    task = {
        "key": "no-start",
        "title": "OpenCode does not launch",
        "prompt": "Do harmless local work.",
        "verification": [["python", "-c", "pass"]],
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=[task]))
    manager.authorize_project(project.id)

    class NoStartExecutor:
        @staticmethod
        def validate_model(model):
            return None

        @staticmethod
        def execute(task, project, *, on_started=None):
            return ExecutionResult(False, error="Could not start OpenCode.")

        @staticmethod
        def verify(task, project):
            raise AssertionError("A task that never started must not be verified.")

        @staticmethod
        def modified_files(workspace):
            return []

    result = AutonomyEngine(
        manager,
        NoStartExecutor(),
        reporter=ProgressReporter(store, tmp_path / "reports"),
    ).run(project.id)

    task_state = store.get_tasks(project.id)[0]
    assert result.status == "blocked"
    assert task_state.state == TaskState.FAILED
    assert task_state.attempts == 0
    assert store.get_project(project.id).opencode_calls == 0


def test_failed_running_transition_escalates_possible_process_to_review(
    store, tmp_path, monkeypatch
):
    task = {
        "key": "uncertain-start",
        "title": "OpenCode starts before a persistence error",
        "prompt": "Do harmless local work.",
        "verification": [["python", "-c", "pass"]],
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=[task]))
    manager.authorize_project(project.id)

    def fail_running_transition(*args, **kwargs):
        raise OSError("simulated SQLite write failure")

    monkeypatch.setattr(store, "mark_task_running", fail_running_transition)

    class StartReportedExecutor:
        @staticmethod
        def validate_model(model):
            return None

        @staticmethod
        def execute(task, project, *, on_started=None):
            on_started(os.getpid())
            raise AssertionError("The failed transition should abort execution.")

        @staticmethod
        def verify(task, project):
            raise AssertionError("Unknown partial work requires review.")

        @staticmethod
        def modified_files(workspace):
            return []

    result = AutonomyEngine(
        manager,
        StartReportedExecutor(),
        reporter=ProgressReporter(store, tmp_path / "reports"),
    ).run(project.id)

    task_state = store.get_tasks(project.id)[0]
    assert result.status == "waiting_approval"
    assert task_state.state == TaskState.WAITING_APPROVAL
    assert task_state.attempts == 1
    assert store.get_project(project.id).opencode_calls == 1


def test_verifier_success_without_command_evidence_is_not_task_completion(
    store, tmp_path
):
    task = {
        "key": "missing-evidence",
        "title": "Verifier omitted evidence",
        "prompt": "Do harmless local work.",
        "verification": [["python", "-c", "pass"]],
    }
    manager = TaskManager(store)
    project = manager.create_project(make_plan(tmp_path, tasks=[task]))
    manager.authorize_project(project.id)

    class EvidenceFreeExecutor(FakeExecutor):
        def verify(self, _task, _project):
            return VerificationResult(True)

    result = AutonomyEngine(
        manager,
        EvidenceFreeExecutor(),
        reporter=ProgressReporter(store, tmp_path / "reports"),
        recovery=RecoveryManager(store, base_backoff_seconds=0),
    ).run(project.id)

    assert result.status == "blocked"
    assert store.get_tasks(project.id)[0].state == TaskState.FAILED
    status = ProgressReporter(store).status_payload(project.id, detailed=False)
    assert status["state"] == "FAILED"
    assert "without matching successful evidence" in status["message"]
