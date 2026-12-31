"""An assignment from the user's words to its end, with real commands, files, Git
and processes. Only the coding agent and Docker are stand-ins."""

import json
import os
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from tests.projects.conftest import git, until
from ultron.autonomy import processes
from ultron.projects import (
    assign,
    commands,
    delegate,
    environment,
    failures,
    notify,
    policy,
    registry,
    secrets,
    services,
)

GOAL = "Find the error and fix it. Once fixed, try to rerun."
SERVER = """
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"up")
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def project(app, db, monkeypatch):
    monkeypatch.setattr(assign, "APP_SETTLES_S", 0.3)
    monkeypatch.setattr(environment, "_MISSING", {})
    made = registry.register(app)
    # The Python of these tests: another one on the PATH may have no pytest.
    registry.set_command(made, "test", [sys.executable, "-m", "pytest", "-q"], db)
    yield registry.find()
    for run in commands.live_runs(db):
        commands.stop(run, db)


def carry(a, db, *, seconds=60, each=None):
    """What the monitor does, until the assignment needs nobody any more."""

    def turn():
        for d in delegate.open_delegations("", db):
            delegate.settle(d, db)
        delegate.pump(db)
        assign.tick(db, wait=True)
        now = db.get("assignments", a["id"])
        if each:
            each(now)
        return now if now["state"] not in assign.OPEN else None

    return until(turn, seconds)


def states(a):
    return [h["state"] for h in a["history"]]


def dev(project, db, *argv):
    registry.set_command(project, "dev", list(argv), db)


# -- A: the user's words ---------------------------------------------------------------


@pytest.mark.parametrize("said", [
    "Yes, I authorize any steps. You don't have to ask me for each little item.",
    "I authorize you to take any steps necessary to get your task done.",
    "you have my permission", "stop asking me for permission", "do whatever it takes",
    "I allow everything", "you do not need to ask me every time",
])  # fmt: skip
def test_the_user_authorizes_a_task(said):
    assert assign.grants(said)


@pytest.mark.parametrize("said", [
    "I don't authorize that", "I never allow you to do that", "yes",
    "do I have to authorize you?", "you don't have permission",
    "stop asking about the weather", "if I authorize you, what happens",
    "I do not permit any of this",
])  # fmt: skip
def test_other_words_authorize_nothing(said):
    assert not assign.grants(said)


@pytest.mark.parametrize("said, project", [
    (GOAL, ""), ("Ultron, find the error, fix it, and rerun", ""),
    ("find out what's wrong with uptime-monitoring and fix it", "uptime-monitoring"),
    ("fix the errors in calc and run it again", "calc"),
    ("get my calc app running again", "calc"),
])  # fmt: skip
def test_a_repair_is_understood(said, project):
    assert assign.wants_repair(said) == {"project": project}


@pytest.mark.parametrize("said", [
    "find the error in my essay and fix the second paragraph to sound nicer",
    "fix the build errors", "find a good restaurant", "fix my calendar",
])  # fmt: skip
def test_other_requests_are_left_alone(said):
    assert assign.wants_repair(said) is None


# -- what one approval covers (G) ----------------------------------------------------------


def test_an_authorized_task_covers_ordinary_work_only(project, app, db):
    (app / "package.json").write_text(json.dumps({"scripts": {
        "lint:fix": "eslint --fix .", "deploy": "ssh server", "db:reset": "dropdb x",
        "ship": "git push origin main", "check": "node a.js", "postcheck": "npm publish",
    }}))  # fmt: skip
    git(app, "add", "-A")
    git(app, "commit", "-qm", "scripts")
    assert not assign.covers(project, ["npm", "run", "lint:fix"], db)  # no task yet
    assign.allow(project, "clean up the code", "I authorize any steps", db)

    def covered(line):
        try:
            return assign.covers(project, line.split(), db)
        except commands.CommandError:
            return False

    for line in ("npm run lint:fix", "npm ci", "git add -A", "git commit -m x",
                 "docker compose up -d postgres", "python calc.py", "eslint ."):  # fmt: skip
        assert covered(line), line
    for line in (
        "npm run deploy", "npm run db:reset", "npm run ship", "npm run check",
        "npm install left-pad", "npm install -g x", "git push", "git reset --hard",
        "git clean -fd", "git commit --amend", "npm publish", "gh pr create",
        "docker compose down -v", "docker system prune", "docker compose up --build -f /x",
        "rm -rf build", "del calc.py", "curl http://example.com", "ssh host", "sudo ls",
        "python -c print(1)", "node -e 1", "npx cowsay", "prettier --write ../other",
        "eslint /etc", "./tool", "powershell -Command Remove-Item x", "reg add x",
    ):  # fmt: skip
        assert not covered(line), line
    # A script that changed after the approval isn't what the user approved.
    package = json.loads((app / "package.json").read_text())
    package["scripts"]["lint:fix"] = "node somewhere-else.js"
    (app / "package.json").write_text(json.dumps(package))
    assert not covered("npm run lint:fix")
    (app / "calc.py").write_text("print('new')\n")
    assert not covered("python calc.py")


def test_an_approval_ends_and_belongs_to_one_project(project, tmp_path, app, db):
    other = app.parent / "other"
    shutil.copytree(app, other)
    second = registry.register(other)
    assign.allow(project, "tidy", "I authorize any steps", db)
    assert assign.covers(project, ["git", "add", "-A"], db)
    assert not assign.covers(second, ["git", "add", "-A"], db)
    db.update_where("assignments", "1", (), expires=time.time() - 1)
    assert not assign.covers(project, ["git", "add", "-A"], db)


# -- D, E: several steps, and going on after a failure -----------------------------------------


def test_a_bug_is_found_fixed_and_checked(project, app, db, claude):
    (app / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    git(app, "commit", "-qam", "Break it")
    claude({"say": "The sign was wrong.",
            "files": {"calc.py": "def add(a, b):\n    return a + b\n"}})  # fmt: skip
    where = port()
    (app / "serve.py").write_text(SERVER)
    git(app, "add", "-A")
    git(app, "commit", "-qm", "Server")
    dev(project, db, sys.executable, "serve.py", str(where))
    a = carry(assign.start(project, GOAL, db), db)
    assert a["state"] == assign.DONE, assign.words(a, db)
    assert "return a + b" in (app / "calc.py").read_text()
    kinds = states(a)
    for wanted in ("authorized", "planned", "failed", "diagnosed", "recovered",
                   "verified", "completed"):  # fmt: skip
        assert wanted in kinds
    assert kinds.index("failed") < kinds.index("recovered") < kinds.index("verified")
    # The claim has evidence: the tests ran again, and the app answers now.
    tests = db.rows(
        "runs", "kind='test' AND note=?", (f"for {a['id']}",), "ORDER BY created"
    )
    assert [r["state"] for r in tests] == [commands.FAILED, commands.PASSED]
    assert services.listening(where)
    assert f"localhost:{where}" in a["data"]["end"]
    assert not git(app, "status", "--porcelain")
    assert "Fix what kept" in git(app, "log", "-1", "--format=%s")
    assert any("works" in n["title"] for n in notify.recent(5, db))


def test_the_users_unsaved_work_stays(project, app, db, claude):
    (app / "calc.py").write_text("def add(a, b):\n    return a - b\n\n\nMINE = 1\n")
    claude({"say": "ok", "files": {
        "calc.py": "def add(a, b):\n    return a + b\n\n\nMINE = 1\n"}})  # fmt: skip
    a = carry(assign.start(project, GOAL, db), db)
    assert a["state"] == assign.DONE, assign.words(a, db)
    text = (app / "calc.py").read_text()
    assert "a + b" in text and "MINE = 1" in text
    assert git(app, "log", "--format=%s").splitlines() == ["First version"]


def test_a_failed_change_leads_to_another_try(project, app, db, claude):
    (app / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    git(app, "commit", "-qam", "Break it")
    claude(
        {
            "say": "Maybe this.",
            "files": {"calc.py": "def add(a, b):\n    return a * b\n"},
        },
        {
            "say": "Maybe this.",
            "files": {"calc.py": "def add(a, b):\n    return a * b\n"},
        },
        {
            "say": "Now it adds.",
            "files": {"calc.py": "def add(a, b):\n    return a + b\n"},
        },
    )
    a = carry(assign.start(project, GOAL, db), db, seconds=90)
    assert a["state"] == assign.DONE, assign.words(a, db)
    assert "a + b" in (app / "calc.py").read_text()


# -- F: an honest end ------------------------------------------------------------------------


def test_what_cannot_be_repaired_is_told_whole(project, app, db, claude):
    (app / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    git(app, "commit", "-qam", "Break it")
    claude({"say": "Hm.", "files": {"calc.py": "def add(a, b):\n    return 0\n"}})
    a = carry(assign.start(project, GOAL, db), db, seconds=120)
    assert a["state"] == assign.BLOCKED
    said = assign.words(a, db)
    assert "Find the error and fix it" in said  # the goal
    assert "Still to do: the tests" in said and "didn't pass my checks" in said
    assert "window" not in said and "works" not in said
    assert (
        a["data"]["agent_tries"] == assign.MAX_AGENT_TRIES
    )  # it doesn't go on for ever
    assert "return a - b" in (app / "calc.py").read_text()  # nothing half done stays
    assert "completed" not in states(a)
    # "Go on" starts another round from what is known.
    claude({"say": "ok", "files": {"calc.py": "def add(a, b):\n    return a + b\n"}})
    assign.resume(a, "go on", db)
    assert carry(a, db)["state"] == assign.DONE


def test_a_limit_means_waiting_and_not_giving_up(project, app, db, claude, monkeypatch):
    from ultron.projects import agents

    monkeypatch.setattr(agents, "local_model", lambda: "")
    real = agents.check
    monkeypatch.setattr(agents, "check", lambda n: real(n) if n == "claude" else {
        "ready": False, "why": "Not here."})  # fmt: skip
    (app / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    git(app, "commit", "-qam", "Break it")
    claude({"say": "You've hit your limit · resets 3am", "is_error": True})
    a = assign.start(project, GOAL, db)

    def waiting():
        carry_once(db)
        now = db.get("assignments", a["id"])
        return now if now["state"] == assign.WAITING else None

    now = until(waiting, 60)
    assert "try again at" in assign.words(now, db)
    claude({"say": "ok", "files": {"calc.py": "def add(a, b):\n    return a + b\n"}})
    db.update("assignments", a["id"], data={**now["data"], "until": 0})
    assert carry(a, db)["state"] == assign.DONE


def carry_once(db):
    for d in delegate.open_delegations("", db):
        delegate.settle(d, db)
    delegate.pump(db)
    assign.tick(db, wait=True)


def test_nothing_wrong_is_said_as_it_is(project, db):
    a = carry(assign.start(project, GOAL, db), db)
    assert a["state"] == assign.DONE
    assert "I found no error" in a["data"]["end"] and "tests passed" in a["data"]["end"]


# -- H: a restart -----------------------------------------------------------------------------


def test_an_assignment_survives_a_restart_at_any_moment(
    project, app, db, claude, monkeypatch
):
    from ultron.projects import store as store_module

    (app / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    git(app, "commit", "-qam", "Break it")
    claude({"say": "ok", "files": {"calc.py": "def add(a, b):\n    return a + b\n"}})
    a = assign.start(project, GOAL, db)
    assign.tick(db, wait=True)
    run = db.get("assignments", a["id"])["data"]["run"]
    # The server died right after it started the command, before it wrote that down.
    data = {**db.get("assignments", a["id"])["data"], "run": ""}
    before = db.get("runs", run)["created"] - 0.01
    db.update("assignments", a["id"], data=data, updated=before)
    fresh = store_module.ProjectStore(db.path)  # a new process reads the same file
    assign.tick(fresh, wait=True)
    assert fresh.get("assignments", a["id"])["data"]["run"] in (run, "")
    assert len(fresh.rows("runs", "kind='test'")) == 1  # taken over, not started twice
    done = carry(a, fresh)
    assert done["state"] == assign.DONE
    assert done["granted"].startswith("Find the error")
    assert done["objective"] == GOAL


def test_the_emergency_stop_ends_it(project, app, db):
    a = assign.start(project, GOAL, db)
    assign.tick(db, wait=True)
    policy.set_stopped(True, "stop")
    assign.tick(db, wait=True)
    assert db.get("assignments", a["id"])["state"] == assign.STOPPED
    assert not commands.live_runs(db)
    policy.set_stopped(False)
    assign.tick(db, wait=True)
    assert db.get("assignments", a["id"])["state"] == assign.STOPPED


# -- the real failure: the wrong database answers on the port ---------------------------------

WATCHED_APP = (
    """
import os, re, socket, sys, time
text = open(".env").read()
url = re.search(r"DATABASE_URL=\\S*?:(\\d+)/", text)
port = int(url[1])
with socket.create_connection(("127.0.0.1", port), 5) as s:
    said = s.recv(20)
if said != b"RIGHT\\n":
    print('error: password authentication failed for user "calc_app"', flush=True)
    print("Failed running 'server'. Waiting for file changes before restarting...", flush=True)
    time.sleep(600)
"""
    + SERVER
)


@pytest.fixture
def docker(tmp_path, monkeypatch):
    folder = tmp_path / "fake-docker"
    folder.mkdir()
    script = folder / "fake_docker.py"
    shutil.copy(Path(__file__).with_name("fake_docker.py"), script)
    if os.name == "nt":
        (folder / "docker.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        cli = folder / "docker"
        cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        cli.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    yield folder
    state = folder / "running.json"
    if state.exists():
        pid = json.loads(state.read_text())["pid"]
        processes.stop_tree(*processes.identity(pid))


def test_another_database_on_the_port_is_found_and_left_alone(project, app, db, docker):
    foreign = socket.create_server(("127.0.0.1", 0))
    taken, asked = foreign.getsockname()[1], []

    def answer():
        while True:
            try:
                client, _ = foreign.accept()
            except OSError:
                return
            asked.append(1)
            try:
                client.sendall(b"WRONG\n")
            except OSError:
                pass
            client.close()

    threading.Thread(target=answer, daemon=True).start()
    where = port()
    (app / "docker-compose.yml").write_text(
        "services:\n  postgres:\n    image: postgres:17\n    environment:\n"
        "      POSTGRES_USER: calc_app\n      POSTGRES_PASSWORD: s3cret-word\n"
        f'    ports:\n      - "{taken}:5432"\n  other:\n    image: x\n'
    )
    (app / "README.md").write_text(f"The database is on port {taken}.\n")
    (app / ".env.example").write_text(
        f"DATABASE_URL=postgres://me:change-me@127.0.0.1:{taken}/calc\n"
    )
    (app / ".gitignore").write_text(".env\n__pycache__/\n.pytest_cache/\n")
    (app / "server.py").write_text(WATCHED_APP)
    git(app, "add", "-A")
    git(app, "commit", "-qm", "App with a database")
    (app / ".env").write_text(
        f"# mine\nDATABASE_URL=postgres://calc_app:s3cret-word@127.0.0.1:{taken}/calc\n"
        "KEEP=this\n"
    )
    dev(project, db, sys.executable, "server.py", str(where))
    try:
        a = carry(assign.start(project, GOAL, db), db, seconds=90)
    finally:
        still_there = services.listening(taken)
        foreign.close()
    assert a["state"] == assign.DONE, assign.words(a, db)
    assert still_there and asked  # the other database was reached and never stopped
    env = secrets.values(app / ".env")
    assert f":{taken}/" not in env["DATABASE_URL"] and env["KEEP"] == "this"
    assert "s3cret-word" in env["DATABASE_URL"]
    compose = (app / "docker-compose.yml").read_text()
    assert f'"{taken}:5432"' not in compose and "  other:\n    image: x" in compose
    assert services.listening(where)
    everything = json.dumps([a, db.rows("activity"), db.rows("alerts")])
    assert "s3cret-word" not in everything
    kept = git(app, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert kept == [".env.example", "docker-compose.yml"]
    assert f":{taken}/" not in (app / ".env.example").read_text()
    assert "README.md still names" in a["data"]["end"]


def test_a_moved_service_keeps_off_the_projects_own_ports(app):
    near = port()
    (app / ".env").write_text(f"PORT={near + 1}\nAPI_URL=http://localhost:{near + 2}\n")
    own = services._own_ports(app, f"serve --port {near + 3}")
    assert {near + 1, near + 2, near + 3} <= own
    start = near + 10_000 if near < 20_000 else near + 1
    assert services.free_port(near, {start}) != start


def test_no_tool_lets_a_password_out(project, app, db):
    from ultron.server import project_tools

    (app / "docker-compose.yml").write_text(
        "      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-hunter2-word}\n"
    )
    (app / ".env").write_text("SECRET_KEY=zebra-zebra\n")
    (app / "notes.txt").write_text("the password is in use: zebra-zebra\n")
    for text in ("password", "POSTGRES", "zebra"):
        args = {"action": "search", "text": text}
        got = str(project_tools.run("project_files", args, ""))
        assert "hunter2" not in got and "zebra-zebra" not in got
        got = str(project_tools.run("run_command", {
            "action": "run", "command": f"grep -rn {text} ."}, ""))  # fmt: skip
        assert "hunter2" not in got and "zebra-zebra" not in got


def test_a_python_error_is_told_by_its_reason():
    log = (
        "Traceback (most recent call last):\n  File 'x', line 1\nValueError: bad day\n"
    )
    assert failures.find(log).detail == "ValueError: bad day"


def test_another_programs_port_is_no_proof(project, app, db):
    run = commands.start([sys.executable, "-c", "import time; time.sleep(30)"], app,
                         project_id=project["id"], kind="dev", timeout=0)  # fmt: skip
    run = until(lambda: (r := db.get("runs", run["id"]))["pid"] and r)
    with socket.create_server(("127.0.0.1", 0)) as mine:
        # The number of a process that has ended can go to another program: this one.
        reused = {**run, "pid": os.getpid()}
        assert mine.getsockname()[1] and assign.ports_of(reused) == []
        me = {**run, "pid": os.getpid(), "pid_started": processes.identity()[1]}
        assert mine.getsockname()[1] in assign.ports_of(me)


def test_a_living_process_is_no_proof(project, app, db):
    (app / "loop.py").write_text(
        "import time\nprint('Failed running x. Waiting for file changes before "
        "restarting...', flush=True)\ntime.sleep(600)\n"
    )
    dev(project, db, sys.executable, "loop.py")
    a = assign.start(project, GOAL, db)
    now = until(lambda: (carry_once(db), next(
        (h for h in db.get("assignments", a["id"])["history"]
         if h["state"] == "failed" and "didn't come up" in h["text"]), None))[1], 40)  # fmt: skip
    assert "Failed running" in now["text"]
    assign.stop(a, store=db)


# -- B, C: other ways to do the same ------------------------------------------------------------


def test_a_missing_program_is_replaced(app, monkeypatch):
    monkeypatch.setattr(environment, "_MISSING", {})
    real = shutil.which
    monkeypatch.setattr(shutil, "which",
                        lambda n, *a, **k: None if n == "py" else real(n, *a, **k))  # fmt: skip
    argv, note = environment.runnable(["py", "calc.py"], app)
    assert commands.program(argv).startswith("python") and "isn't here" in note
    with pytest.raises(commands.MissingProgram):
        environment.runnable(["no-such-program"], app)
    assert "no-such-program" in environment.look()["missing_lately"]


def test_a_file_the_first_way_cannot_read_is_read_another_way(
    project, app, monkeypatch
):
    from ultron.projects import files
    from ultron.server import project_tools

    def locked(path):
        raise PermissionError(13, "The file is in use")

    monkeypatch.setattr(files, "read", locked)
    got = project_tools.run("project_files", {"action": "read", "path": "calc.py"}, "")
    assert "return a + b" in got["data"]


def test_reading_stays_in_approved_folders(project, app, tmp_path):
    outside = tmp_path / "private.txt"
    outside.write_text("x")
    with pytest.raises(ValueError, match="approved"):
        environment.native(["cat", str(outside)], app)
    with pytest.raises(ValueError):
        environment.native(["cat", "../../private.txt"], app)
    (app / "id_rsa").write_text("key")
    with pytest.raises(ValueError, match="secrets"):
        environment.native(["cat", "id_rsa"], app)
    assert environment.native(["find", ".", "-delete"], app) is None
    assert environment.native(["cmd", "/c", "del calc.py"], app) is None


# -- secrets ---------------------------------------------------------------------------------------


def test_settings_are_described_without_values(app):
    (app / ".env").write_text(
        "API_KEY=abcdef123456\nDATABASE_URL=postgres://u:pa%20ss-word@localhost:5432/d\n"
        'PORT=3000\nEMPTY=\nNAME="Some One"\n'
    )
    (app / ".env.example").write_text("API_KEY=\nMORE=1\n")
    said = secrets.describe(app / ".env")
    assert "abcdef" not in said and "ss-word" not in said and "Some One" not in said
    assert "PORT: 3000" in said and "port 5432" in said and "EMPTY: empty" in said
    assert "not here: MORE" in said
    text = "login pa ss-word, key abcdef123456, url postgres://x:other@db/1"
    hidden = secrets.hide(text, app)
    assert not any(w in hidden for w in ("ss-word", "abcdef123456", "other"))


def test_passwords_in_a_docker_file_are_hidden():
    text = "  POSTGRES_PASSWORD: s3cret-word\n  API_TOKEN=x1y2\n  DB_PASSWORD: ${DB_PASSWORD}\n"
    hidden = secrets.hide(text)
    assert (
        "s3cret" not in hidden and "x1y2" not in hidden and "${DB_PASSWORD}" in hidden
    )


def test_changing_one_setting_leaves_the_rest(project, app):
    file = app / ".env"
    file.write_bytes(b'# note\r\nA="one"  # why\r\nB=2')
    services.change_setting(file, "A", "three")
    services.change_setting(file, "C", "4")
    assert file.read_bytes() == b'# note\r\nA="three"  # why\r\nB=2\r\nC=4\r\n'


@pytest.mark.parametrize("line, kind, about", [
    ('error: password authentication failed for user "uptime_app"', "login_refused", "uptime_app"),
    ("Error: connect ECONNREFUSED 127.0.0.1:5432", "service_down", "127.0.0.1:5432"),
    ("Error: listen EADDRINUSE: address already in use :::3000", "port_in_use", "3000"),
    ("Error: Cannot find module 'express'", "missing_package", "express"),
    ("Error: Cannot find module './util'", "code_error", ""),
    ("'vite' is not recognized as an internal or external command", "missing_program", "vite"),
    ('relation "monitors" does not exist', "database_not_set_up", "monitors"),
    ("Error: listen EACCES: permission denied 0.0.0.0:3000", "port_in_use", "3000"),
    ("OSError: [WinError 10013] An attempt was made to access a socket", "port_in_use", ""),
    ("C:/Python/python.exe: No module named pytest", "missing_package", "pytest"),
    ("DATABASE_URL is required", "missing_setting", "DATABASE_URL"),
    ("TypeError: x is not a function", "code_error", ""),
])  # fmt: skip
def test_failures_are_told_apart(line, kind, about):
    found = failures.find(f"starting\n{line}\nmore")
    assert (found.kind, found.about) == (kind, about)
