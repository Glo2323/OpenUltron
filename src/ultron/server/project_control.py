"""Chat tool for inspecting and continuing active projects."""

from __future__ import annotations

from typing import Any

from ultron.autonomy.active_projects import active_projects_snapshot
from ultron.autonomy.project_worker import default_controller

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "project_control",
            "description": (
                "Inspect or control an authorized Ultron project worker. "
                "action=status reports verified live active projects across "
                "autonomy, self-dev, and OpenCode bridge work. action=start "
                "starts an authorized project, action=continue resumes a paused "
                "project or keeps an authorized project running, action=pause "
                "pauses at the next task boundary, and action=stop stops a project. "
                "Never claim a project is running unless status shows RUNNING "
                "with a live worker."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "start", "continue", "pause", "stop"],
                    },
                    "project_id": {
                        "type": "string",
                        "description": (
                            "Optional project id (prj_...). Omit for the current "
                            "project."
                        ),
                    },
                    "max_tasks": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "description": (
                            "Optional per-worker task limit for start/continue."
                        ),
                    },
                },
                "required": ["action"],
            },
        },
    }
]
NAMES = {"project_control"}


def _status_text() -> str:
    items = active_projects_snapshot()
    if not items:
        return (
            "No active project is running right now; no project worker is "
            "verified alive."
        )
    lines = []
    for item in items:
        pid = item.get("worker_pid")
        if pid is not None:
            worker = (
                f"worker PID {pid} "
                f"{'alive' if item.get('worker_alive') else 'not verifiably alive'}"
            )
        else:
            worker = "no live worker"
        lines.append(
            f"{item['source']} {item['id']} is {item['state']} ({worker}): "
            f"{item['message']}"
        )
    return " ".join(lines)


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if name not in NAMES:
        return f"Unknown tool {name}"
    action = str(args.get("action") or "status").strip().lower()
    if action == "status":
        return _status_text()
    controller = default_controller()
    project_id = str(args.get("project_id") or "").strip() or None
    if action == "start":
        raw_tasks = args.get("max_tasks", 10)
        try:
            max_tasks = int(raw_tasks)
        except (TypeError, ValueError):
            max_tasks = 10
        return controller.start(project_id, max_tasks=max_tasks)["message"]
    if action == "continue":
        raw_tasks = args.get("max_tasks", 10)
        try:
            max_tasks = int(raw_tasks)
        except (TypeError, ValueError):
            max_tasks = 10
        return controller.continue_project(project_id, max_tasks=max_tasks)["message"]
    if action == "pause":
        return controller.pause(project_id)["message"]
    if action == "stop":
        return controller.stop(project_id)["message"]
    return f"Unknown project_control action: {action}"
