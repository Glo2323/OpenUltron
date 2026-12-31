"""Work handed to an agent, through the real queue, worker and checks.
Only the Claude Code program itself is a stand-in."""

import json
import os
import subprocess
import sys

import psutil
import pytest

from tests.projects.conftest import git, until
from ultron.autonomy import processes, project_worker
from ultron.autonomy.project_worker import default_controller
from ultron.projects import agents, commands, delegate, policy, registry

MUL = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"
BROKEN = "def add(a, b):\n    return a - b\n"


@pytest.fixture
def project(app, db):
    project = registry.register(app)
    import sys

    registry.set_command(project, "test", [sys.executable, "-m", "pytest", "-q"])
    return registry.find("calc")


def finished(d, db):
    return until(lambda: delegate.settle(d, db))


def review(*findings):
    body = json.dumps({"summary": "Short.", "findings": findings})
    return f"I looked.\n```json\n{body}\n```"


def test_a_build_is_done_apart_tested_and_merged_on_request(project, app, db, claude):
    claude({"say": "Added mul.", "files": {"calc.py": MUL}})
    d = delegate.start(project, "claude", "build", "Add a mul function")
    done = finished(d, db)
    assert done["outcome"] == delegate.VERIFIED, done["result"]
    assert [c["check"] for c in done["result"]["checks"]] == ["changes", "tests"]
    assert done["result"]["files"] == ["calc.py"]
    assert "mul" not in (app / "calc.py").read_text()  # still only on its branch

    call = claude.calls()[0]
    assert call["cwd"] == done["workspace"] != str(app)
    assert (
        call["args"][call["args"].index("--session-id") + 1]
        == (done["result"]["session"])
    )
    assert "Add a mul function" in call["prompt"]
    assert "Add a mul function" not in " ".join(call["args"])

    delegate.merge(done, db)
    assert "mul" in (app / "calc.py").read_text()
    assert "Merge Add a mul" in git(app, "log", "-1", "--format=%s")
    with pytest.raises(delegate.DelegationError, match="already in"):
        delegate.merge(delegate.find(d["id"]), db)
    delegate.drop_copy(delegate.find(d["id"]), db)
    assert "ultron/" not in git(app, "branch", "-a")


def test_failing_tests_go_back_to_claude_in_the_same_conversation(project, db, claude):
    claude(
        {"say": "Done!", "files": {"calc.py": BROKEN}},
        {"say": "Fixed.", "files": {"calc.py": MUL}},
    )
    done = finished(delegate.start(project, "claude", "build", "Add mul"), db)
    assert done["outcome"] == delegate.VERIFIED
    first, second = claude.calls()
    assert "--resume" in second["args"] and "did not pass" in second["prompt"]


def test_claude_saying_done_is_not_enough(project, db, claude):
    claude({"say": "All done, everything works!"})
    done = finished(delegate.start(project, "claude", "build", "Add mul"), db)
    assert done["outcome"] == delegate.FAILED
    assert "No file was changed" in done["result"]["why"]


def test_a_review_only_reads_and_its_places_are_checked(project, db, claude):
    claude(
        {
            "say": review(
                {"file": "calc.py", "line": 2, "severity": "low", "problem": "a"},
                {"file": "nope.py", "line": 1, "severity": "high", "problem": "b"},
                {"file": "../../etc/passwd", "line": 1, "problem": "c"},
            )
        }
    )
    done = finished(delegate.start(project, "claude", "review", "Review it"), db)
    assert done["outcome"] == delegate.COMPLETED
    assert [f["located"] for f in done["result"]["findings"]] == [True, False, False]
    args = claude.calls()[0]["args"]
    assert args[args.index("--permission-mode") + 1] == "plan"
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob"
    assert args[args.index("--setting-sources") + 1] == "user"


def test_approved_findings_go_to_the_next_agent(project, app, db, claude):
    claude(
        {"say": review({"file": "calc.py", "line": 1, "problem": "no mul"},
                       {"file": "calc.py", "line": 2, "problem": "unwanted"})},
        {"say": "ok", "files": {"calc.py": MUL}},
    )  # fmt: skip
    first = finished(
        delegate.start(project, "claude", "review", "Review", next_agent="claude"), db
    )
    with pytest.raises(delegate.DelegationError, match="1 to 2"):
        delegate.hand_on(first, [5], store=db)
    second = finished(delegate.hand_on(first, [1], store=db), db)
    assert second["outcome"] == delegate.VERIFIED and second["parent_id"] == first["id"]
    prompt = claude.calls()[1]["prompt"]
    assert "no mul" in prompt and "unwanted" not in prompt


def test_not_signed_in_is_said_and_nothing_is_started(project, db, claude):
    claude({"say": "x"}, signed_in=False)
    with pytest.raises(delegate.DelegationError, match="isn't signed in"):
        delegate.start(project, "claude", "review", "Review")
    assert claude.calls() == []


def test_a_sign_in_that_ran_out_waits_for_the_user(project, db, claude):
    claude({"auth_failed": True}, {"say": review()})
    d = delegate.start(project, "claude", "review", "Review")
    state = until(lambda: (s := delegate.state(d))["state"] == "Blocked" and s)
    assert "sign in" in state["why"]
    assert delegate.settle(d, db) is None
    until(lambda: not default_controller()._status(d["autonomy_id"])["worker_active"])
    delegate.retry(d, db)
    assert finished(d, db)["outcome"] == delegate.COMPLETED


def test_a_killed_worker_is_unknown_then_retried_only_when_asked(project, db, claude):
    claude({"say": "x", "sleep": 60}, {"say": "ok", "files": {"calc.py": MUL}})
    d = delegate.start(project, "claude", "build", "Add mul")
    until(lambda: delegate.state(d)["state"] == "Running" and claude.calls())
    task = delegate.task_of(d)
    psutil.Process(task.worker_pid).kill()
    until(lambda: not processes.alive(task.worker_pid, task.worker_started_at))
    state = delegate.state(d)
    assert state["state"] == "Unknown" and "gone" in state["why"]
    assert delegate.pump(db) == 0  # nothing restarts interrupted work by itself
    delegate.retry(d, db)
    assert not processes.alive(task.executor_pid, task.executor_started_at)
    assert finished(d, db)["outcome"] == delegate.VERIFIED


def test_cancel_ends_the_agent_at_once(project, db, claude):
    claude({"say": "x", "sleep": 60})
    d = delegate.start(project, "claude", "build", "Add mul")
    until(lambda: delegate.state(d)["state"] == "Running" and claude.calls())
    task = delegate.task_of(d)
    assert delegate.cancel(d, db)["state"] == delegate.CANCELLED
    assert not processes.alive(task.worker_pid, task.worker_started_at)
    assert not processes.alive(task.executor_pid, task.executor_started_at)


def test_emergency_stop_ends_agents_and_commands(project, app, db, claude):
    import sys

    claude({"say": "x", "sleep": 60})
    d = delegate.start(project, "claude", "build", "Add mul")
    run = commands.start([sys.executable, "-c", "import time;time.sleep(60)"], app)
    until(lambda: delegate.state(d)["state"] == "Running")
    ended = delegate.stop_everything("test", db)
    assert ended == {"commands": 1, "agents": 1}
    assert db.get("runs", run["id"])["state"] == "stopped"
    assert db.get("delegations", d["id"])["outcome"] == delegate.CANCELLED
    with pytest.raises(policy.Refused):
        delegate.start(project, "claude", "build", "More")


def test_conflicting_work_leaves_the_project_alone(project, app, db, claude):
    claude({"say": "ok", "files": {"calc.py": MUL}})
    done = finished(delegate.start(project, "claude", "build", "Add mul"), db)
    (app / "calc.py").write_text("def add(a, b):\n    return b + a\n\n\nX = 1\n")
    with pytest.raises(delegate.DelegationError, match="uncommitted"):
        delegate.merge(done, db)
    git(app, "commit", "-qam", "Mine")
    before = git(app, "rev-parse", "HEAD")
    with pytest.raises(delegate.DelegationError, match="conflicts.*calc.py"):
        delegate.merge(done, db)
    assert git(app, "rev-parse", "HEAD") == before
    assert git(app, "status", "--porcelain") == ""


def test_two_agents_on_the_same_file_are_pointed_out(project, db, claude):
    claude({"say": "ok", "files": {"calc.py": MUL}})
    one = delegate.start(project, "claude", "build", "First")
    two = delegate.start(project, "claude", "build", "Second")
    assert one["workspace"] != two["workspace"]
    finished(one, db)
    assert delegate.overlaps(finished(two, db), db) == {"First": ["calc.py"]}


def test_only_a_few_workers_at_once(project, db, claude):
    claude({"say": review(), "sleep": 3})
    made = [delegate.start(project, "claude", "review", f"R{n}") for n in range(4)]
    states = [delegate.state(d)["state"] for d in made]
    assert states[3] == "Queued"
    for d in made[:3]:
        finished(d, db)
    until(lambda: delegate.pump(db) or delegate.state(made[3])["state"] == "Running")
    assert finished(made[3], db)["outcome"] == delegate.COMPLETED


def test_no_key_reaches_claude(project, db, claude, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    claude({"say": review()})
    finished(delegate.start(project, "claude", "review", "Review"), db)
    env = claude.calls()[0]["env"]
    assert "ANTHROPIC_API_KEY" not in env and "GITHUB_TOKEN" not in env


def test_a_project_without_git_is_backed_up_first(work, db, claude, home):
    folder = work / "plain"
    folder.mkdir()
    (folder / "a.txt").write_text("one")
    project = registry.register(folder)
    claude({"say": "ok", "files": {"a.txt": "two"}})
    done = finished(delegate.start(project, "claude", "build", "Change it"), db)
    assert done["outcome"] == delegate.COMPLETED  # no tests, so not "verified"
    assert list((home / "backups").glob("plain-*.zip"))


@pytest.mark.parametrize("text", ["no json", '{"findings": "x"}', "```json\n{]\n```"])
def test_unreadable_reviews(text):
    assert delegate.parse_review(text) is None


def test_dropping_a_copy_never_touches_what_it_shares(project, app, db, claude):
    (app / "node_modules" / "lib").mkdir(parents=True)
    (app / "node_modules" / "lib" / "x.js").write_text("keep")
    claude({"say": "ok", "files": {"calc.py": MUL}})
    done = finished(delegate.start(project, "claude", "build", "Add mul"), db)
    assert done["result"]["files"] == ["calc.py"]  # the link isn't part of the work
    delegate.drop_copy(done, db)
    assert (app / "node_modules" / "lib" / "x.js").read_text() == "keep"


def test_a_test_output_with_signs_is_no_failure(project, app, db, claude):
    """Node's tests print a check mark, which Windows' own code page doesn't have."""
    tick = "import sys; sys.stdout.buffer.write('\\u2714 all fine'.encode())"
    registry.set_command(project, "test", [sys.executable, "-c", tick])
    claude({"say": "Added mul.", "files": {"calc.py": MUL}})
    done = finished(delegate.start(registry.find("calc"), "claude", "build", "x"), db)
    assert done["outcome"] == delegate.VERIFIED, done["result"]
    assert "\u2714 all fine" in done["result"]["checks"][1]["output"]


def test_ignored_packages_do_not_fail_the_work(project, app, db, claude):
    """As in nearly every JavaScript project. Git reports an error when it is told to
    leave out a folder that the project ignores already."""
    (app / ".gitignore").write_text("__pycache__/\n.pytest_cache/\nnode_modules/\n")
    git(app, "commit", "-qam", "Ignore the packages")
    (app / "node_modules" / "left-pad").mkdir(parents=True)
    (app / "node_modules" / "left-pad" / "index.js").write_text("")
    claude({"say": "Added mul.", "files": {"calc.py": MUL}})
    done = finished(delegate.start(project, "claude", "build", "Add mul"), db)
    assert done["outcome"] == delegate.VERIFIED, done["result"]
    assert done["result"]["files"] == ["calc.py"]
    delegate.merge(done, db)
    assert "mul" in (app / "calc.py").read_text()
    assert (app / "node_modules" / "left-pad" / "index.js").exists()


def test_caches_are_not_an_agents_work_and_do_not_block_a_merge(
    project, app, db, claude
):
    claude({"say": "ok", "files": {"calc.py": MUL, "__pycache__/calc.x.pyc": "new"}})
    done = finished(delegate.start(project, "claude", "build", "Add mul"), db)
    assert done["result"]["files"] == ["calc.py"]
    (app / "__pycache__").mkdir(exist_ok=True)
    (app / "__pycache__" / "calc.x.pyc").write_text("mine")
    delegate.merge(done, db)
    assert (app / "calc.py").read_text() == MUL
    assert (app / "__pycache__" / "calc.x.pyc").read_text() == "mine"


def test_a_claude_code_that_crashes_is_not_ready(claude):
    assert agents.check("claude")["ready"]
    claude.cli.with_name("fake_claude.py").write_text("raise SystemExit('TypeError')")
    found = agents.check("claude")
    assert found["installed"] and not found["ready"]
    assert "doesn't start" in found["why"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has the real launcher")
def test_a_worker_behind_a_launcher(project, db, claude, monkeypatch, tmp_path):
    """Python in a Windows virtual environment runs as a child of ``python.exe``."""
    launcher = tmp_path / "python"
    launcher.write_text(f'#!/bin/sh\n"{sys.executable}" "$@"\nexit $?\n')
    launcher.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(launcher))
    claude({"say": "ok", "files": {"calc.py": MUL}}, {"say": "x", "sleep": 60})
    done = finished(delegate.start(project, "claude", "build", "Add mul"), db)
    assert done["outcome"] == "Verified"

    second = delegate.start(project, "claude", "build", "Add more")
    until(lambda: len(claude.calls()) == 2)
    worker = psutil.Process(
        default_controller().memory.get_project(second["autonomy_id"]).worker_pid
    )
    shell = worker.parent()
    assert "project_worker" in " ".join(shell.cmdline())
    delegate.cancel(second)
    until(lambda: not worker.is_running() and not shell.is_running())
    assert delegate.state(second)["state"] == "Cancelled"


def test_the_worker_may_register_before_whoever_started_it(project, db, claude):
    memory = default_controller().memory
    d = delegate.start(project, "claude", "review", "Look")
    finished(d, db)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        for pid in (child.pid, None):  # first the child, then the one that started it
            pid, started = processes.identity(pid)
            memory.acquire_project_worker(
                d["autonomy_id"], worker_pid=pid, worker_started_at=started,
                through_launcher=True,
            )  # fmt: skip
        assert memory.get_project(d["autonomy_id"]).worker_pid == child.pid
    finally:
        child.kill()
        child.wait()


def test_work_in_ultrons_real_folder_counts(project, db, claude, tmp_path, monkeypatch):
    """Its name is on the list of private places, and the copies are in it."""
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / ".openjarvis"))
    monkeypatch.setattr(project_worker, "_DEFAULT_CONTROLLER", None)
    policy.approve_folder(tmp_path / "work")
    own = registry.register(tmp_path / "work" / "calc")
    registry.set_command(own, "test", [sys.executable, "-m", "pytest", "-q"])
    claude({"say": "Added mul.", "files": {"calc.py": MUL, "secret.pem": "x"}})
    d = delegate.start(registry.find("calc"), "claude", "build", "Add mul")
    done = until(lambda: delegate.settle(d))
    assert done["outcome"] == delegate.VERIFIED, done["result"]
    assert done["result"]["files"] == ["calc.py"]  # and a key stays out


def test_a_long_step_of_a_plan_is_not_cut_off():
    """A plan's steps are findings, and each is the whole instruction for one."""
    long = "Do this. " * 200 + "The end."
    found = delegate.parse_review(review({"file": "a", "problem": long}))
    assert found["findings"][0]["problem"] == long
