from __future__ import annotations

from click.testing import CliRunner

from ultron.autonomy.task_manager import TaskManager
from ultron.autonomy.task_memory import TaskMemory
from ultron.cli.autonomy_cmd import autonomy_authorize


def test_authorize_displays_full_plan_before_confirmation(tmp_path, monkeypatch):
    home = tmp_path / "ultron-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    memory = TaskMemory(home / "autonomy.db")
    project = TaskManager(memory).create_project(
        {
            "schema_version": 1,
            "objective": "A harmless authorization review.",
            "workspace": str(workspace),
            "model": "ollama/qwen3:4b",
            "tasks": [
                {
                    "key": "inspect",
                    "title": "Review visible plan",
                    "prompt": "Make only this harmless, explicitly scoped change.",
                    "depends_on": [],
                    "timeout_seconds": 75,
                    "max_attempts": 2,
                    "retry_safe": True,
                    "verification": [["python", "-c", "print('verified')"]],
                }
            ],
        }
    )
    memory.close()

    result = CliRunner().invoke(
        autonomy_authorize,
        [project.id],
        input="n\n",
    )

    assert result.exit_code == 0
    assert "Make only this harmless, explicitly scoped change." in result.output
    assert '"python", "-c", "print(\'verified\')"' in result.output
    assert "Timeout: 75s; attempts: 2; retry-safe: True" in result.output
    assert "Project remains a draft." in result.output

    memory = TaskMemory(home / "autonomy.db")
    assert memory.get_project(project.id).status == "draft"
    memory.close()
