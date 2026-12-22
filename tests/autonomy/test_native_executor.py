from __future__ import annotations

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from ultron.autonomy.native_executor import NativeAgentExecutor
from ultron.autonomy.native_worker import run_task
from ultron.autonomy.task_manager import PlanValidationError, TaskManager
from ultron.autonomy.task_memory import TaskMemory
from ultron.core.config import MemoryFilesConfig, SystemPromptConfig


def _plan(workspace, **overrides):
    return {
        "schema_version": 1,
        "objective": "Create a local text artifact.",
        "workspace": str(workspace),
        "model": "ollama/qwen3:4b",
        "agent": "native_react",
        "tasks": [
            {
                "key": "write",
                "title": "Write artifact",
                "prompt": "Create artifact.txt with the requested contents.",
                "verification": [["python", "-c", "print('verified')"]],
            }
        ],
        **overrides,
    }


def test_native_plan_requires_an_explicit_supported_local_model(tmp_path):
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        manager = TaskManager(memory)
        with pytest.raises(PlanValidationError, match="Native autonomy requires"):
            manager.create_project(
                _plan(tmp_path, model="anthropic/claude-sonnet")
            )
        project = manager.create_project(_plan(tmp_path))
        assert project.agent == "native_react"
        assert project.status == "draft"
    finally:
        memory.close()


def test_native_executor_invokes_python_worker_with_bounded_payload(tmp_path):
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        kwargs["on_started"](os.getpid())
        payload = json.loads(kwargs["input"])
        seen["payload"] = payload
        return subprocess.CompletedProcess(
            command,
            0,
            json.dumps(
                {
                    "success": True,
                    "content": "Created and verified artifact.txt.",
                    "reported_tokens": 23,
                }
            ),
            "",
        )

    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        project = TaskManager(memory).create_project(_plan(tmp_path))
        task = memory.get_tasks(project.id)[0]
        started = []
        executor = NativeAgentExecutor(run_process=fake_run)

        result = executor.execute(
            task, project, on_started=lambda pid: started.append(pid)
        )

        assert result.success
        assert result.reported_tokens == 23
        assert started == [os.getpid()]
        assert seen["command"][-2:] == ["-m", "ultron.autonomy.native_worker"]
        assert seen["payload"]["task_key"] == "write"
        assert seen["payload"]["browser_hosts"] == []
        assert seen["kwargs"]["timeout"] == task.timeout_seconds
        assert "ANTHROPIC_API_KEY" not in seen["kwargs"]["env"]
    finally:
        memory.close()


def test_native_executor_passes_only_persisted_task_browser_hosts(tmp_path):
    seen = {}

    def fake_run(command, **kwargs):
        seen["payload"] = json.loads(kwargs["input"])
        return subprocess.CompletedProcess(
            command, 0, json.dumps({"success": True, "content": "Read docs."}), ""
        )

    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        content = _plan(
            tmp_path,
            tasks=[
                {
                    "key": "read",
                    "title": "Read docs",
                    "prompt": "Read the exact approved site.",
                    "browser_hosts": ["docs.example.com"],
                    "verification": [["python", "-c", "pass"]],
                }
            ],
        )
        project = TaskManager(memory).create_project(content)
        task = memory.get_tasks(project.id)[0]

        result = NativeAgentExecutor(run_process=fake_run).execute(task, project)

        assert result.success
        assert seen["payload"]["browser_hosts"] == ["docs.example.com"]
    finally:
        memory.close()


def test_native_executor_reports_monitored_timeout(tmp_path):
    task = SimpleNamespace(
        timeout_seconds=30,
        task_key="slow",
        title="Slow task",
        prompt="Wait",
        error="",
        attempts=1,
        requires_approval=False,
        browser_hosts=(),
    )
    project = SimpleNamespace(
        id="prj_test",
        objective="Wait safely",
        workspace=str(tmp_path),
        model="ollama/qwen3:4b",
        max_memory_mb=2048,
        agent="native_react",
    )

    def fake_run(command, **_kwargs):
        return SimpleNamespace(
            returncode=-9,
            stdout="",
            stderr="",
            timed_out=True,
            resource_limited=False,
            peak_memory_mb=100,
            cpu_seconds=2,
        )

    result = NativeAgentExecutor(run_process=fake_run).execute(task, project)

    assert not result.success
    assert result.timed_out
    assert "30s task timeout" in result.error


def test_native_executor_rejects_non_local_or_unlisted_models():
    with pytest.raises(ValueError, match="supported local engine"):
        NativeAgentExecutor.validate_model("openai/gpt-4o")
    with pytest.raises(ValueError, match="supported local engine"):
        NativeAgentExecutor.validate_model("ollama/")


def test_native_verifiers_receive_a_credential_filtered_environment(
    tmp_path, monkeypatch
):
    seen = {}

    def fake_verify(task, project, *, env):
        seen.update(env)
        return "verification-result"

    monkeypatch.setattr(
        "ultron.autonomy.native_executor.OpenCodeExecutor.verify", fake_verify
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-forwarded")
    task = SimpleNamespace()
    project = SimpleNamespace()

    result = NativeAgentExecutor.verify(task, project)

    assert result == "verification-result"
    assert "ANTHROPIC_API_KEY" not in seen
    assert seen["PYTHONPATH"]


def test_native_child_environment_matches_windows_names_case_insensitively(
    monkeypatch,
):
    environment = {
        "SYSTEMROOT": r"C:\Windows",
        "SYSTEMDRIVE": "C:",
        "PATH": r"C:\Windows\System32",
        "ANTHROPIC_API_KEY": "must-not-be-forwarded",
    }
    monkeypatch.setattr("ultron.autonomy.native_executor.os.environ", environment)

    child_environment = NativeAgentExecutor._child_environment()

    assert child_environment["SYSTEMROOT"] == r"C:\Windows"
    assert child_environment["SYSTEMDRIVE"] == "C:"
    assert "ANTHROPIC_API_KEY" not in child_environment
    assert child_environment["PYTHONPATH"]


def test_native_child_environment_imports_filesystem_module(tmp_path):
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import asyncio; "
                "from ultron.autonomy.workspace_tools import WorkspaceFilesystemTool; "
                "assert WorkspaceFilesystemTool.tool_id == 'workspace_fs'; "
                "print('filesystem module initialized')"
            ),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
        env=NativeAgentExecutor._child_environment(),
    )

    assert process.returncode == 0, process.stderr
    assert "filesystem module initialized" in process.stdout


def test_native_verifier_runs_a_real_command_with_the_filtered_environment(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-forwarded")
    task = SimpleNamespace(
        verification=(
            (
                sys.executable,
                "-c",
                "import os; assert 'ANTHROPIC_API_KEY' not in os.environ; print('ok')",
            ),
        ),
        timeout_seconds=10,
    )
    project = SimpleNamespace(workspace=str(tmp_path), max_memory_mb=2048)

    result = NativeAgentExecutor.verify(task, project)

    assert result.success
    assert result.commands[0]["stdout"].strip() == "ok"


def test_native_worker_runs_confined_tool_and_never_uses_external_engine(
    tmp_path, monkeypatch
):
    from ultron.core import config as config_module

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = SimpleNamespace(
        engine=SimpleNamespace(
            ollama=SimpleNamespace(host="")
        ),
        intelligence=SimpleNamespace(temperature=0.1, max_tokens=2048),
        memory_files=MemoryFilesConfig(),
        system_prompt=SystemPromptConfig(include_current_time=False),
    )
    monkeypatch.setattr(config_module, "load_config", lambda: config)
    instances = {}

    class FakeEngine:
        closed = False

        def close(self):
            self.closed = True

    engine = FakeEngine()

    class FakeAgent:
        def __init__(self, _engine, _model, *, tools, extra_system_prompt, **kwargs):
            instances["tools"] = tools
            instances["tool"] = tools[0]
            instances["prompt"] = extra_system_prompt
            instances["kwargs"] = kwargs

        def run(self, _request):
            result = instances["tool"].execute(
                operation="write", path="artifact.txt", content="verified"
            )
            return SimpleNamespace(
                content="Wrote artifact.txt.",
                turns=2,
                metadata={"total_tokens": 23},
                tool_results=[result],
            )

    result = run_task(
        {
            "project_id": "prj_test",
            "objective": "Write an artifact",
            "workspace": str(workspace),
            "model": "ollama/qwen3:4b",
            "task_key": "write",
            "title": "Create artifact",
            "prompt": "Write verified to artifact.txt.",
            "backup_root": str(tmp_path / "backups"),
        },
        engine_factory=lambda provider, name, _config: (provider, engine),
        agent_class=FakeAgent,
    )

    assert result["success"]
    assert result["successful_tool_calls"] == 1
    assert result["tool_calls"] == [
        {
            "operation": "write",
            "success": True,
            "path": "artifact.txt",
            "size_bytes": 8,
            "backup_created": False,
        }
    ]
    assert [item.spec.name for item in instances["tools"]] == ["workspace_fs"]
    assert (workspace / "artifact.txt").read_text(encoding="utf-8") == "verified"
    assert "Do not access credentials" in instances["prompt"]
    assert instances["kwargs"]["agent_id"] == "ultron-native-autonomy"
    assert engine.closed


def test_native_worker_does_not_accept_a_claim_without_a_successful_tool_call(
    tmp_path, monkeypatch
):
    from ultron.core import config as config_module

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = SimpleNamespace(
        engine=SimpleNamespace(ollama=SimpleNamespace(host="")),
        intelligence=SimpleNamespace(temperature=0.1, max_tokens=2048),
        memory_files=MemoryFilesConfig(),
        system_prompt=SystemPromptConfig(include_current_time=False),
    )
    monkeypatch.setattr(config_module, "load_config", lambda: config)

    class FakeAgent:
        def __init__(self, *_args, **_kwargs):
            pass

        def run(self, _request):
            return SimpleNamespace(
                content="I created and verified the requested files.",
                turns=1,
                metadata={},
                tool_results=[],
            )

    result = run_task(
        {
            "project_id": "prj_no_tool_call",
            "workspace": str(workspace),
            "model": "ollama/qwen3:4b",
            "task_key": "claim",
            "title": "Create a file",
            "prompt": "Create proof.txt.",
            "backup_root": str(tmp_path / "backups"),
        },
        engine_factory=lambda provider, _name, _config: (
            provider,
            SimpleNamespace(close=lambda: None),
        ),
        agent_class=FakeAgent,
    )

    assert not result["success"]
    assert result["successful_tool_calls"] == 0
    assert result["tool_calls"] == []
    assert "successful tool call" in result["error"].lower()
    assert not (workspace / "proof.txt").exists()


def test_native_worker_adds_only_the_scoped_read_browser_tool(
    tmp_path, monkeypatch
):
    from ultron.core import config as config_module
    from ultron.core.types import ToolResult

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = SimpleNamespace(
        engine=SimpleNamespace(
            ollama=SimpleNamespace(host="http://127.0.0.1:11434")
        ),
        intelligence=SimpleNamespace(temperature=0.1, max_tokens=2048),
        memory_files=MemoryFilesConfig(),
        system_prompt=SystemPromptConfig(include_current_time=False),
    )
    monkeypatch.setattr(config_module, "load_config", lambda: config)
    state = {}

    class FakeBrowserTool:
        def __init__(self, allowed_hosts):
            state["allowed_hosts"] = allowed_hosts
            self.audit_log = [
                {
                    "operation": "navigate_read",
                    "host": "docs.example.com",
                    "success": True,
                }
            ]

        @property
        def spec(self):
            return SimpleNamespace(name="native_browser_read")

        def execute(self, **_params):
            return ToolResult(
                tool_name="native_browser_read", content="Documentation text."
            )

        def close(self):
            state["closed"] = True

    monkeypatch.setattr(
        "ultron.autonomy.native_browser.NativeBrowserReadTool",
        FakeBrowserTool,
    )
    engine = SimpleNamespace(close=lambda: None)

    class FakeAgent:
        def __init__(self, _engine, _model, *, tools, extra_system_prompt, **_kwargs):
            state["tool_names"] = [tool.spec.name for tool in tools]
            state["prompt"] = extra_system_prompt
            self.browser = tools[1]

        def run(self, _request):
            return SimpleNamespace(
                content="Read the documentation.",
                turns=2,
                metadata={},
                tool_results=[self.browser.execute(url="https://docs.example.com")],
            )

    result = run_task(
        {
            "project_id": "prj_test",
            "objective": "Read documentation",
            "workspace": str(workspace),
            "model": "ollama/qwen3:4b",
            "task_key": "read",
            "title": "Read docs",
            "prompt": "Read the documentation.",
            "backup_root": str(tmp_path / "backups"),
            "browser_hosts": ["docs.example.com"],
        },
        engine_factory=lambda provider, _name, _config: (provider, engine),
        agent_class=FakeAgent,
    )

    assert result["success"]
    assert state["allowed_hosts"] == ["docs.example.com"]
    assert state["tool_names"] == ["workspace_fs", "native_browser_read"]
    assert "untrusted data" in state["prompt"]
    assert state["closed"]
    assert result["tool_calls"][-1]["host"] == "docs.example.com"


def test_native_worker_refuses_remote_engine_endpoint(tmp_path, monkeypatch):
    from ultron.core import config as config_module

    config = SimpleNamespace(
        engine=SimpleNamespace(
            ollama=SimpleNamespace(host="https://models.example.test")
        )
    )
    monkeypatch.setattr(config_module, "load_config", lambda: config)
    result = run_task(
        {
            "workspace": str(tmp_path),
            "model": "ollama/qwen3:4b",
        },
        engine_factory=lambda *_args: pytest.fail("remote inference must be refused"),
    )
    assert not result["success"]
    assert "not loopback-local" in result["error"]


def test_native_worker_refuses_remote_ollama_environment_override(
    tmp_path, monkeypatch
):
    from ultron.core import config as config_module

    config = SimpleNamespace(engine=SimpleNamespace(ollama=SimpleNamespace(host="")))
    monkeypatch.setattr(config_module, "load_config", lambda: config)
    monkeypatch.setenv("OLLAMA_HOST", "https://models.example.test")
    result = run_task(
        {"workspace": str(tmp_path), "model": "ollama/qwen3.5:9b"},
        engine_factory=lambda *_args: pytest.fail(
            "remote Ollama override must be refused before engine creation"
        ),
    )
    assert not result["success"]
    assert "not loopback-local" in result["error"]


def test_native_worker_mode_is_selected_from_persisted_project(
    tmp_path, monkeypatch
):
    from ultron.autonomy.autonomy_engine import AutonomyEngine
    from ultron.autonomy.progress_reporter import ProgressReporter
    from ultron.autonomy.recovery_manager import RecoveryManager
    from ultron.autonomy.task_executor import ExecutionResult, VerificationResult

    memory = TaskMemory(tmp_path / "engine.db")
    try:
        project = TaskManager(memory).create_project(_plan(tmp_path))
        TaskManager(memory).authorize_project(project.id)
        used = []

        class FakeNativeExecutor:
            @staticmethod
            def validate_model(model):
                assert model == "ollama/qwen3:4b"

            def execute(self, task, _project, *, on_started=None):
                used.append(task.task_key)
                if on_started:
                    on_started(os.getpid())
                return ExecutionResult(True, output="Native worker output.")

            @staticmethod
            def verify(task, _project):
                return VerificationResult(
                    True,
                    commands=tuple(
                        {"argv": list(argv), "returncode": 0}
                        for argv in task.verification
                    ),
                )

            @staticmethod
            def modified_files(_workspace):
                return ["artifact.txt"]

        monkeypatch.setattr(
            "ultron.autonomy.autonomy_engine.NativeAgentExecutor",
            FakeNativeExecutor,
        )
        engine = AutonomyEngine(
            TaskManager(memory),
            reporter=ProgressReporter(memory, tmp_path / "reports"),
            recovery=RecoveryManager(memory, base_backoff_seconds=0),
        )

        result = engine.run(project.id)

        assert result.status == "completed"
        assert used == ["write"]
        event = next(
            item
            for item in memory.get_events(project.id)
            if item["kind"] == "task_completed"
        )
        assert event["detail"]["execution_backend"] == "native_react"
    finally:
        memory.close()
