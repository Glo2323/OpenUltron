"""Try Ultron's projects, agents and window control for real on this PC.

    .venv/Scripts/python.exe scripts/live_check.py             (Windows, Git Bash)
    .venv/bin/python scripts/live_check.py                     (Linux, macOS)

It makes a small project with a bug in a temporary folder, has the real Claude Code
review and repair it, and checks the outcome. Your own Ultron data and projects are
not touched. It uses a little of your Claude plan. ``--no-claude`` leaves that part
out, ``--no-desktop`` the part that opens and closes Notepad. ``--opencode`` also
gives OpenCode a task, and ``--no-manage`` leaves out the goal Ultron manages himself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from pathlib import Path

ROOT = Path(tempfile.mkdtemp(prefix="ultron-live-")).resolve()
os.environ["OPENJARVIS_HOME"] = str(ROOT / "home")  # before Ultron is loaded

from ultron.projects import (  # noqa: E402
    agents,
    commands,
    delegate,
    manage,
    monitor,
    notify,
    policy,
    registry,
    status,
)
from ultron.projects.store import default_store  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []


def step(name: str) -> Callable[[Callable[[], str]], None]:
    """Run a part, and note whether it really worked."""

    def go(work: Callable[[], str]) -> None:
        print(f"... {name}", flush=True)
        try:
            RESULTS.append(("PASS", name, work()))
        except Exception as exc:
            traceback.print_exc()
            RESULTS.append(("FAIL", name, f"{type(exc).__name__}: {exc}"[:400]))
        print(f"    {RESULTS[-1][0]} {RESULTS[-1][2]}", flush=True)

    return go


def expect(true: object, text: str) -> None:
    if not true:
        raise AssertionError(text)


def finish(d: dict, minutes: float = 10) -> dict:
    """Let the monitor work as it does in the app, until the task has ended."""
    watcher, end = monitor.Monitor(), time.time() + minutes * 60
    shown = ""
    while time.time() < end:
        watcher.tick()
        now = delegate.state(d)
        if now["state"] != shown:
            shown = now["state"]
            print(f"    {shown}: {now['why'][:150]}", flush=True)
        row = default_store().get("delegations", d["id"]) or d
        if row["outcome"]:
            return row
        if now["state"] == delegate.BLOCKED:
            raise AssertionError(now["why"])
        time.sleep(2)
    delegate.cancel(d)
    raise AssertionError("It took too long, so I cancelled it.")


def make_project() -> str:
    folder = ROOT / "projects"
    folder.mkdir()
    policy.approve_folder(folder)
    project = registry.create("Live check")
    path = Path(project["path"])
    (path / "prices.py").write_text(
        "def total(prices, discount):\n"
        '    """The sum, less a discount in percent."""\n'
        "    return sum(prices) - discount\n"
    )
    (path / "test_prices.py").write_text(
        "import unittest\n\nfrom prices import total\n\n\n"
        "class Total(unittest.TestCase):\n    def test_discount(self):\n"
        "        self.assertEqual(total([100, 100], 10), 180)\n"
    )
    from ultron.projects import git

    git.git(path, "add", "-A")
    git.git(path, *git.identity(path), "commit", "-qm", "Prices with a bug")
    registry.set_command(project, "test", [sys.executable, "-m", "unittest", "-q"])
    return str(path)


def run_tests() -> dict:
    from ultron.server.project_tools import _start_run

    project = registry.find()
    return _start_run(project, project["commands"]["test"], "test", 60)


def failing_tests() -> str:
    run = run_tests()
    expect(run["state"] == commands.FAILED, f"expected a failure, got {run['state']}")
    expect("190 != 180" in commands.output(run), "the log has no reason")
    return "The failure was seen, with its reason."


def stopping() -> str:
    path = Path(registry.find()["path"])
    run = commands.start([sys.executable, "-c", "import time; time.sleep(60)"], path)
    while commands.refresh(run)["state"] == commands.QUEUED:
        time.sleep(0.1)
    run = commands.refresh(run)
    expect(run["state"] == commands.RUNNING, run["state"])
    run = commands.stop(run)
    alive = commands.processes.alive(run["pid"], run["pid_started"])
    expect(run["state"] == commands.STOPPED and not alive, "it is still alive")
    return f"Process {run['pid']} ran and was ended."


def ready(agent: str) -> Callable[[], str]:
    def work() -> str:
        found = agents.check(agent)
        expect(found["ready"], found["why"])
        return f"{found['name']} {found['version']} is ready."

    return work


def review(agent: str) -> Callable[[], str]:
    def work() -> str:
        d = finish(
            delegate.start(registry.find(), agent, "review", "Find bugs in prices.py.")
        )
        expect(d["outcome"] == delegate.COMPLETED, d["result"].get("why"))
        found = d["result"]["findings"]
        expect(found, "it found nothing, though there is a bug")
        good = [f for f in found if f["located"] and "prices" in f["file"]]
        expect(good, "no finding points at the file")
        return f"{len(found)} finding(s). First: {good[0]['problem'][:160]}"

    return work


def repair(agent: str) -> Callable[[], str]:
    def work() -> str:
        project = registry.find()
        d = finish(
            delegate.start(
                project, agent, "build",
                "The test in test_prices.py fails. Fix prices.py, not the test.",
            )
        )  # fmt: skip
        expect(d["outcome"] == delegate.VERIFIED, d["result"].get("why"))
        before = (Path(project["path"]) / "prices.py").read_text()
        expect("- discount\n" in before, "your project changed before the merge")
        commit = delegate.merge(d)
        run = run_tests()
        expect(run["state"] == commands.PASSED, "tests fail after the merge")
        session = d["result"].get("session", "")
        delegate.drop_copy(delegate.find(d["id"]))
        return f"Fixed, tested and merged as {commit}. Conversation {session}."

    return work


def managed() -> str:
    """Ultron runs a small goal by himself, from the plan to the last review."""
    project = registry.find()
    if "test" not in project["commands"]:
        raise AssertionError("the project has no tests to check with")
    job = manage.start(
        project, "Add a function average(prices) to prices.py, with a unittest for it."
    )
    watcher, end, shown = monitor.Monitor(), time.time() + 20 * 60, ""
    while job["state"] in manage.OPEN:
        if time.time() > end:
            manage.stop(job)
            raise AssertionError("It took too long, so I stopped it.")
        watcher.tick()
        job = manage.find()
        said = manage.words(job)
        if said != shown:
            shown = said
            print(f"    {said[:200]}", flush=True)
        time.sleep(2)
    expect(job["state"] == manage.DONE, manage.words(job))
    expect(job["steps"], "Claude gave no steps")
    code = Path(project["path"]) / "prices.py"
    expect("def average" not in code.read_text(), "your project changed before a merge")
    last = delegate.find(job["result"]["last"])
    delegate.merge(last)
    expect("def average" in code.read_text(), "the merge didn't bring the work")
    expect(run_tests()["state"] == commands.PASSED, "tests fail after the merge")
    manage.grade(job, "A", "This was the live check")
    delegate.drop_copy(delegate.find(last["id"]))
    return manage.words(manage.find())[:300]


def looking() -> str:
    """Reading and searching, without the Unix programs Windows doesn't have."""
    from ultron.server import project_tools

    def ask(command: str) -> str:
        got = project_tools.run(
            "run_command", {"action": "run", "command": command}, ""
        )
        expect(isinstance(got, dict) and "data" in got, f"{command}: {got}")
        return str(got["data"])

    folder = Path(registry.find()["path"])
    (folder / ".env").write_text("SAMPLE_PASSWORD=live-check-secret\nPORT=4000\n")
    try:
        expect("def total" in ask("cat prices.py"), "cat showed no code")
        expect("prices.py:" in ask("grep -rn total ."), "grep found nothing")
        shown = ask("cat .env")
        expect("SAMPLE_PASSWORD" in shown, "the setting's name is missing")
        expect("live-check-secret" not in shown, "a password was shown")
    finally:
        (folder / ".env").unlink()
    return "cat, grep and .env worked without a question, and no password was shown."


def seen_through() -> str:
    """ "Find the error, fix it and rerun", from the words to the proof."""
    from ultron.projects import assign, git
    from ultron.server import project_tools

    path = Path(registry.find()["path"])
    code = path / "prices.py"
    good = code.read_text()
    code.write_text(good.replace("def total(", "def total_(", 1))
    git.git(path, "commit", "-qam", "Break it for the check")
    said = "Find the error and fix it. Once fixed, try to rerun."
    wanted = project_tools.phrase(said)
    expect(wanted and wanted[1]["action"] == "solve", f"understood as {wanted}")
    print(f"    {project_tools.run(*wanted, said)}", flush=True)
    watcher, end, shown = monitor.Monitor(), time.time() + 20 * 60, ""
    while (a := assign.latest())["state"] in assign.OPEN:
        if time.time() > end:
            assign.stop(a)
            raise AssertionError("It took too long, so I stopped it.")
        watcher.tick()
        now = assign.words(a)
        if now != shown:
            shown = now
            print(f"    {now[:200]}", flush=True)
        time.sleep(2)
    expect(a["state"] == assign.DONE, assign.words(a))
    expect(run_tests()["state"] == commands.PASSED, "the tests still fail")
    return assign.words(a)[:400]


def told() -> str:
    alerts = notify.recent()
    expect(alerts, "no alert was made")
    return f"{len(alerts)} alert(s). Newest: {alerts[0]['text'][:160]}"


def windows() -> str:
    from ultron.server import window_control

    def ask(action: str) -> str:
        return str(
            window_control.run("windows", {"action": action, "window": name}, "")
        )

    import psutil

    # A new note can open as a tab, and closing the window would close them all.
    expect(
        not any(
            "notepad" in str(p.info["name"]).lower()
            for p in psutil.process_iter(["name"])
        ),
        "Notepad is open. Close it yourself, then run this again.",
    )
    name = "ultron-live-check"
    note = ROOT / f"{name}.txt"
    note.write_text("Ultron opens and closes this window as a test.\n")
    subprocess.Popen(["notepad.exe", str(note)])
    end = time.time() + 15
    while time.time() < end and name not in str(
        window_control.run("windows", {"action": "list"}, "")
    ):
        time.sleep(0.3)
    said = [ask(a) for a in ("switch", "minimize", "restore", "maximize", "close")]
    good = ("is in front", "Done", "Done", "Done", "Closed")
    for text, want in zip(said, good, strict=True):
        expect(want in text, text)
    return "Switched to, minimized, restored, maximized and closed Notepad."


def main() -> int:
    wants = set(sys.argv[1:])
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(f"Working in {ROOT}\n")
    step("Make and register a project")(make_project)
    step("Run its tests and see them fail")(failing_tests)
    step("Start and stop a program")(stopping)
    step("Read and search without Unix programs")(looking)
    for agent in ("claude", "opencode"):
        if (f"--no-{agent}" in wants) or (
            agent == "opencode" and f"--{agent}" not in wants
        ):
            continue
        name = agents.NAMES[agent]
        step(f"{name} is installed and signed in")(ready(agent))
        if RESULTS[-1][0] == "FAIL":
            continue
        step(f"{name} reviews the project")(review(agent))
        if (
            agent == "opencode"
            and RESULTS
            and any(
                r[1].endswith("repairs the bug") and r[0] == "PASS" for r in RESULTS
            )
        ):
            continue  # there is no bug left to repair
        step(f"{name} repairs the bug")(repair(agent))
        step(f"Ultron told about {name}'s work")(told)
        if agent == "claude" and "--no-manage" not in wants:
            step("Ultron manages a goal by himself")(managed)
            step("Ultron finds an error, fixes it and reruns")(seen_through)
    if sys.platform == "win32" and "--no-desktop" not in wants:
        step("Control a window")(windows)
    if registry.projects():
        print(f"\nStatus in words: {status.words(status.report(registry.find()))}")
    print("\nResult\n" + "\n".join(f"{r[0]}  {r[1]}: {r[2]}" for r in RESULTS))
    failed = sum(r[0] == "FAIL" for r in RESULTS)
    if failed:
        print(f"\nThe logs are in {ROOT}")
    else:
        shutil.rmtree(ROOT, ignore_errors=True)
        if ROOT.exists():  # Windows keeps files that are still open
            print(f"\nSome test files are left. You can delete {ROOT}")
    print(f"\n{len(RESULTS) - failed} passed, {failed} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
