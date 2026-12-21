from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace

import pytest

from ultron.autonomy.models import Project, Task, TaskState
from ultron.autonomy.task_executor import OpenCodeExecutor


def sample_task(tmp_path):
    return Task(
        id="tsk_test",
        project_id="prj_test",
        task_key="one",
        title="Harmless test",
        milestone="M1",
        prompt="Write one harmless fixture.",
        dependencies=(),
        priority=50,
        state=TaskState.RUNNING,
        requires_approval=False,
        retry_safe=False,
        attempts=1,
        max_attempts=1,
        timeout_seconds=30,
        verification=(("python", "-c", "print('ok')"),),
        browser_hosts=(),
        opencode_session=None,
        result="",
        error="",
        files_modified=(),
        created_at="",
        updated_at="",
        started_at=None,
        finished_at=None,
    )


def sample_project(tmp_path, model="ollama/qwen3:4b"):
    return Project(
        id="prj_test",
        plan_hash="test-hash",
        objective="Harmless local test.",
        workspace=str(tmp_path),
        model=model,
        agent="build",
        status="authorized",
        authorized_at="",
        max_opencode_calls=1,
        opencode_calls=1,
        max_runtime_seconds=30,
        max_memory_mb=2048,
        created_at="",
        updated_at="",
    )


def test_opencode_invocation_does_not_bypass_permission_prompts(tmp_path):
    seen = {}
    stdout = "\n".join(
        [
            json.dumps(
                {"type": "text", "sessionID": "ses_local", "part": {"text": "Done."}}
            ),
            json.dumps(
                {
                    "type": "step_finish",
                    "part": {
                        "cost": 0,
                        "tokens": {"input": 10, "output": 5, "reasoning": 1},
                    },
                }
            ),
        ]
    )

    def fake_run(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        return subprocess.CompletedProcess(command, 0, stdout, "")

    executor = OpenCodeExecutor(cli="opencode", run_process=fake_run)
    result = executor.execute(sample_task(tmp_path), sample_project(tmp_path))

    assert result.success
    assert result.session_id == "ses_local"
    assert result.reported_tokens == 16
    assert result.reported_cost_usd == 0
    assert "--auto" not in seen["command"]
    assert seen["kwargs"]["cwd"] == str(tmp_path)
    assert seen["kwargs"]["timeout"] == 30
    assert seen["command"][seen["command"].index("--model") + 1] == "ollama/qwen3:4b"


def test_rejected_opencode_permission_is_reported_for_human_review(tmp_path):
    event = {
        "type": "tool_use",
        "part": {
            "type": "tool",
            "tool": "edit",
            "state": {
                "status": "error",
                "output": "Permission was not granted; the request was rejected.",
            },
        },
    }

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command, 1, json.dumps(event), "tool execution failed"
        )

    result = OpenCodeExecutor(cli="opencode", run_process=fake_run).execute(
        sample_task(tmp_path), sample_project(tmp_path)
    )

    assert not result.success
    assert result.permission_required


def test_retry_prompt_includes_the_previous_failure_evidence(tmp_path):
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        return subprocess.CompletedProcess(command, 0, "fixed", "")

    task = replace(
        sample_task(tmp_path),
        attempts=2,
        error="Verifier output: cannot import name 'format_greeting'",
    )
    result = OpenCodeExecutor(cli="opencode", run_process=fake_run).execute(
        task, sample_project(tmp_path)
    )

    assert result.success
    assert "cannot import name 'format_greeting'" in seen["command"][-1]
    assert "apply it with the available file tools" in seen["command"][-1]


def test_paid_or_unknown_provider_is_rejected_by_default(tmp_path):
    executor = OpenCodeExecutor(cli="opencode", run_process=lambda *a, **k: None)
    with pytest.raises(ValueError, match="not on the local/free"):
        executor.execute(
            sample_task(tmp_path),
            sample_project(tmp_path, model="anthropic/claude-sonnet"),
        )


def test_timeout_records_unknown_outcome_and_attempts_session_interrupt(
    tmp_path, monkeypatch
):
    session_line = json.dumps(
        {"type": "text", "sessionID": "ses_timed", "part": {"text": "Partial"}}
    )
    interrupted = []
    monkeypatch.setattr(
        "ultron.server.opencode_bridge._interrupt_session",
        lambda session_id: interrupted.append(session_id) or True,
    )

    def fake_run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"], output=session_line)

    result = OpenCodeExecutor(cli="opencode", run_process=fake_run).execute(
        sample_task(tmp_path), sample_project(tmp_path)
    )
    assert result.timed_out
    assert result.session_id == "ses_timed"
    assert interrupted == ["ses_timed"]


def test_monitored_process_obeys_memory_limit(tmp_path):
    proc, timed_out, resource_limited, peak_memory_mb, _ = (
        OpenCodeExecutor._run_monitored(
            [sys.executable, "-c", "import time; time.sleep(2)"],
            workspace=str(tmp_path),
            timeout=10,
            max_memory_mb=1,
        )
    )
    assert not timed_out
    assert resource_limited
    assert peak_memory_mb > 1
    assert proc.returncode != 0


def test_monitored_process_reports_start_only_after_process_exists(tmp_path):
    import psutil

    started = []
    proc, timed_out, resource_limited, _, _ = OpenCodeExecutor._run_monitored(
        [sys.executable, "-c", "import time; time.sleep(.2)"],
        workspace=str(tmp_path),
        timeout=10,
        max_memory_mb=2048,
        on_started=lambda pid: started.append((pid, psutil.Process(pid).is_running())),
    )

    assert started and started[0][1]
    assert not timed_out and not resource_limited
    assert proc.returncode == 0


def test_monitored_input_is_not_released_before_start_is_persisted(tmp_path):
    marker = tmp_path / "input-consumed.txt"
    command = [
        sys.executable,
        "-c",
        (
            "import pathlib, sys; sys.stdin.read(); "
            f"pathlib.Path({str(marker)!r}).write_text('started')"
        ),
    ]
    marker_seen_during_start = []

    proc, timed_out, resource_limited, _, _ = OpenCodeExecutor._run_monitored(
        command,
        workspace=str(tmp_path),
        timeout=10,
        max_memory_mb=2048,
        input_text="authorized task payload",
        on_started=lambda _pid: marker_seen_during_start.append(marker.exists()),
    )

    assert marker_seen_during_start == [False]
    assert marker.read_text(encoding="utf-8") == "started"
    assert not timed_out and not resource_limited
    assert proc.returncode == 0


def test_verification_runs_real_argv_and_records_result(tmp_path):
    task = sample_task(tmp_path)
    project = sample_project(tmp_path)

    result = OpenCodeExecutor.verify(task, project)

    assert result.success
    assert result.commands[0]["returncode"] == 0
    assert result.commands[0]["stdout"].strip() == "ok"


def test_verification_timeout_terminates_the_process_tree(tmp_path):
    task = replace(
        sample_task(tmp_path),
        timeout_seconds=1,
        verification=((sys.executable, "-c", "import time; time.sleep(10)"),),
    )
    result = OpenCodeExecutor.verify(task, sample_project(tmp_path))

    assert not result.success
    assert result.commands[0]["timed_out"]
    assert "timed out" in result.error.lower()
