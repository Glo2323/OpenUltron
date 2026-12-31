import os
import sys
import time

import psutil
import pytest

from ultron.projects import commands as c
from ultron.projects import policy

PY = sys.executable


@pytest.mark.parametrize(
    ("line", "need"),
    [
        ("git status", "commands"),
        ("git log --oneline -5", "commands"),
        ("git diff --output=x", "other_commands"),
        ("git -c core.pager=x status", "other_commands"),
        ("git branch -D main", "other_commands"),
        ("git push origin main", "publish"),
        ("git -C x push", "publish"),
        ("npm install react", "dependencies"),
        ("python -m pip install x", "dependencies"),
        ("npm publish", "publish"),
        ("npm run deploy", "publish"),
        ("npm run deploy:prod", "publish"),
        ("gh pr create", "publish"),
        ("npm test", "other_commands"),
        ("bash x.sh", "other_commands"),
    ],
)
def test_classify(line, need):
    assert c.classify(c.parse(line)) == need


def test_a_projects_own_command_is_exact():
    project = {"commands": {"test": ["npm", "test"]}}
    assert c.classify(["npm", "test"], project) == "commands"
    assert c.classify(["npm", "test", "--", "x"], project) == "other_commands"


@pytest.mark.parametrize(
    "line",
    [
        "sudo ls",
        "reg delete HKLM",
        "cmd /c 'vssadmin delete shadows'",
        "powershell Set-MpPreference -DisableRealtimeMonitoring 1",
        "powershell -enc SQBFAFgAIAAoAE4AZQB3",
        "env sudo ls",
        "C:/Windows/System32/bcdedit.exe /set x",
        "bash -c 'x; sudo rm y'",
    ],
)
def test_security_changes_never_run(line):
    with pytest.raises(c.CommandError, match="won't run"):
        c.classify(c.parse(line))


@pytest.mark.parametrize("line", ["a && b", "a | b", "a > b", "a\nb", ""])
def test_no_shell_text(line):
    with pytest.raises(c.CommandError):
        c.parse(line)


def test_a_program_in_the_folder_cannot_stand_in(tmp_path, monkeypatch):
    fake = tmp_path / ("git.exe" if os.name == "nt" else "git")
    fake.write_text("x")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(c.CommandError, match="PATH"):
        c.resolve(["git"], tmp_path)


def test_batch_files_get_no_shell_signs(tmp_path):
    bat = tmp_path / "x.cmd"
    bat.write_text("")
    with pytest.raises(c.CommandError, match="Windows"):
        c.resolve([str(bat), "a&calc"], tmp_path)


def test_no_secrets_in_the_environment(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "abc")
    monkeypatch.setenv("PLAIN", "yes")
    env = c.safe_env()
    assert "MY_API_KEY" not in env and env["PLAIN"] == "yes"


def test_a_run_ends_with_its_real_result(work, db):
    good = c.wait(c.start([PY, "-c", "print('hi')"], work)["id"], 20)
    bad = c.wait(c.start([PY, "-c", "raise SystemExit(3)"], work)["id"], 20)
    assert (good["state"], good["returncode"], c.output(good)) == ("passed", 0, "hi")
    assert (bad["state"], bad["returncode"]) == ("failed", 3)


def test_timeout_ends_the_whole_tree(work, db):
    code = (
        "import subprocess,sys,time;"
        "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
        "print(p.pid,flush=True);time.sleep(60)"
    )
    run = c.wait(c.start([PY, "-c", code], work, timeout=2)["id"], 20)
    assert run["state"] == "timed_out"
    child = int(c.output(run))
    assert not psutil.pid_exists(child) or psutil.Process(child).status() == "zombie"


def _running(work, code="import time;time.sleep(60)"):
    run = c.start([PY, "-c", code], work)
    end = time.time() + 20
    while time.time() < end:
        run = c.refresh(c.default_store().get("runs", run["id"]))
        if run["state"] == "running":
            return run
        time.sleep(0.05)
    raise AssertionError(run)


def test_stop(work, db):
    run = _running(work)
    assert c.live_runs()
    assert c.stop(run)["state"] == "stopped"
    assert not c.processes.alive(run["pid"], run["pid_started"])
    assert c.live_runs() == []


def test_a_killed_supervisor_means_lost_not_running_or_passed(work, db):
    run = _running(work)
    psutil.Process(run["supervisor_pid"]).kill()
    time.sleep(0.3)
    run = c.refresh(run)
    assert run["state"] == "lost" and "unknown" in run["note"]
    assert not c.processes.alive(run["pid"], run["pid_started"])


def test_the_emergency_stop_blocks_new_runs(work, db):
    policy.set_stopped(True)
    with pytest.raises(c.CommandError, match="stopped"):
        c.start([PY, "-c", "1"], work)
