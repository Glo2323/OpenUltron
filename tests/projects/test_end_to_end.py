"""The four runs from the brief, from a sentence to a checked result.

Everything here is Ultron's real code and real processes. Only the Claude Code
program is a stand-in; the same path with the real one is run by hand, see
docs/development/projects-report.md.
"""

import sys

import psutil
import pytest

from tests.projects.conftest import git, until
from tests.projects.test_monitor import channels, said  # noqa: F401
from ultron.projects import delegate, monitor, notify, policy, registry, status
from ultron.server import ultron_brain

APP = {
    "pyproject.toml": "[project]\nname = 'todo'\nversion = '0'\n",
    "todo.py": "def add(items, item):\n    return items\n",  # wrong
    "test_todo.py": (
        "from todo import add\n\n\ndef test_add():\n    assert add([], 'x') == ['x']\n"
    ),
}


def tool(called, **args):
    return ultron_brain._run_tool("t", called, args, "")


def ended(db, watcher):
    d = delegate.find()
    return until(lambda: watcher.tick() or db.get("delegations", d["id"])["outcome"])


def test_autonomy_from_nothing_to_a_tested_documented_app(work, db, claude):
    claude(
        {"say": "Done, all tests pass!", "files": APP},
        {
            "say": "Fixed add.",
            "files": {
                "todo.py": "def add(items, item):\n    return [*items, item]\n",
                "README.md": "# Todo\n\n`add(items, item)` returns a new list.\n",
            },
        },
    )
    assert "Made Todo" in tool("projects", action="create", project="Todo")
    project = registry.find("todo")
    # The tests the agent is about to write decide, not its word.
    registry.set_command(project, "test", [sys.executable, "-m", "pytest", "-q"])
    tool("agent_task", action="build", request="A todo list with tests", agent="claude")
    assert ended(db, monitor.Monitor(db)) == delegate.VERIFIED
    assert len(claude.calls()) == 2  # the false "all tests pass" was sent back
    assert "did not pass" in claude.calls()[1]["prompt"]
    assert "tests passed on this work" in said()[0]
    tool("agent_task", action="merge")
    ultron_brain._approved("t", ultron_brain._DRAFTS.pop("t"), "yes")
    assert "succeeded" in tool("projects", action="test")
    text = tool("projects", action="status")
    assert "Verified" in text and "The last tests passed just now" in text
    assert "returns a new list" in (work / "Todo" / "README.md").read_text()


def test_claude_review_is_real_tracked_and_told(app, db, claude):
    registry.register(app)
    claude(
        {
            "say": '```json\n{"summary": "Fine.", "findings": [{"file": "calc.py", '
            '"line": 1, "severity": "low", "problem": "No types"}]}\n```'
        }
    )
    # In these words to the user, so that no model can tell it differently.
    tool("agent_task", action="review", agent="claude")
    assert "Claude has" in ultron_brain._FINAL.pop("t")
    assert ended(db, monitor.Monitor(db)) == delegate.COMPLETED
    details = tool("agent_task", action="details")
    assert "No types" in details and details.startswith("UNTRUSTED")
    d = delegate.find()
    call = claude.calls()[0]
    assert d["result"]["session"] in call["args"]  # the id Claude Code itself used
    assert "1 finding(s)" in said()[0]
    assert git(app, "status", "--porcelain") == ""


def test_monitoring_a_running_program_to_its_end(app, db, tmp_path):
    project = registry.register(app)
    go = tmp_path / "go"
    script = (
        f"import os,time\nwhile not os.path.exists({str(go)!r}): time.sleep(.05)\n1/0"
    )
    registry.set_command(project, "build", [sys.executable, "-c", script])
    from ultron.projects import commands
    from ultron.server.project_tools import _start_run

    run = _start_run(registry.find(), registry.find()["commands"]["build"], "build", 0)
    until(lambda: db.get("runs", run["id"])["state"] == "running")
    now = status.report(registry.find())
    assert now["runs"][0]["pid"] in [p["pid"] for p in now["processes"]]
    assert psutil.pid_exists(now["runs"][0]["pid"])
    go.touch()
    assert commands.wait(run["id"], 20)["state"] == "failed"
    monitor.Monitor(db).tick()
    assert "failed with code 1" in said()[0]
    after = status.report(registry.find())
    assert after["runs"] == [] and "did not pass" in after["blockers"][0]


@pytest.mark.parametrize("victim", ["worker", "agent"])
def test_a_crash_never_looks_like_success(app, db, claude, victim):
    registry.register(app)
    claude({"say": "x", "sleep": 60}, {"say": "still nothing"})
    tool("agent_task", action="build", request="Add mul", agent="claude")
    d = delegate.find()
    until(lambda: delegate.state(d)["state"] == "Running" and claude.calls())
    task = delegate.task_of(d)
    psutil.Process(task.worker_pid if victim == "worker" else task.executor_pid).kill()
    watcher = monitor.Monitor(db)
    state = until(
        lambda: watcher.tick()
        or (s := delegate.state(d)["state"]) not in ("Running", "Queued") and s
    )  # fmt: skip
    watcher.tick()
    # Without its worker nobody knows. Without the agent, a second try changed nothing.
    assert state == ("Unknown" if victim == "worker" else "Failed")
    assert notify.recent()[0]["kind"] in ("agent_disconnected", "task_failed")
    assert git(app, "status", "--porcelain") == ""
    assert not policy.stopped()
