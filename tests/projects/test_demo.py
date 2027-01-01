"""A demo of a real little app that is started, asked and opened."""

import sys
from pathlib import Path

import pytest

from tests.projects.conftest import git
from tests.projects.test_monitor import project  # noqa: F401
from ultron.projects import commands, demo, preview, store
from ultron.server import project_tools

APP = """
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

# app.get("/api/monitors", list)   app.get("/api/monitors/:id", one)
# app.get("/secret", x)  app.get("/logout", x)  app.get("/broken", x)
PAGES = {
    "/": ("text/html", "<title>Up &amp; running</title>"),
    "/health": ("application/json", '{"status": "ok", "password": "hunter2-xyz"}'),
    "/api/monitors": ("application/json", json.dumps([1, 2, 3])),
}
if "--api" in sys.argv:
    del PAGES["/"]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        open("asked.txt", "a").write(self.path + "\\n")
        codes = {"/secret": 401, "/broken": 500}
        kind, body = PAGES.get(self.path, ("text/plain", "no"))
        self.send_response(200 if self.path in PAGES else codes.get(self.path, 404))
        self.send_header("Content-Type", kind)
        self.end_headers()
        if self.path == "/broken":
            body = '{"error": {"message": "No database."}}'
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
server.serve_forever()
"""


@pytest.fixture
def show(app, project, db, monkeypatch):  # noqa: F811
    (app / "server.js").write_text(
        'app.get("/api/monitors", a); app.get("/api/monitors/:id", b);\n'
        'app.get("/secret", c); app.get("/logout", d); app.get("/broken", e);\n'
    )
    (app / "server.py").write_text(APP)
    opened = []
    monkeypatch.setattr(demo.webbrowser, "open", lambda url: opened.append(url) or True)

    def start(*more):
        db.update("projects", project["id"],
                  commands={"dev": [sys.executable, "server.py", *more]})  # fmt: skip
        return str(
            project_tools.run("projects", {"action": "demo", "project": "calc"}, "")
        )

    yield start, opened, app
    for run in commands.live_runs(db):
        commands.stop(run, db)


def test_starts_it_opens_it_and_tells_what_it_saw(show):
    start, opened, app = show  # noqa: F811
    said = start()
    assert "live, I just started it" in said
    assert len(opened) == 1 and opened[0].endswith("/")
    assert "“Up & running”" in said and "/api/monitors gives 3 item(s)" in said
    assert "status: ok" in said and "hunter2" not in said
    assert "want a sign-in: /secret" in said
    assert "/broken (error 500: No database)" in said
    assert "logout" not in (app / "asked.txt").read_text()
    again = start()
    assert (
        "calc is live." in again and len(commands.live_runs(store.default_store())) == 1
    )


def test_an_app_without_screens(show):
    start, opened, _ = show
    said = start("--api")
    assert "no start page for customers" in said and opened[0].endswith("/api/monitors")


def test_says_why_it_cannot(show):
    start, opened, _ = show
    (show[2] / "server.py").write_text("raise SystemExit('no database')")
    said = start()
    assert "I can't show calc yet" in said and "no database" in said and not opened


@pytest.mark.parametrize(
    ("text", "yes"),
    [
        ("can you give me a live demo of the calc project", True),
        ("give me a live demo", True),
        ("show me calc running", True),
        ("give me a demo of the new iPhone", False),
        ("present me a demo of calc", True),
        ("present the news", False),
        ("show me the news live", False),
    ],
)
def test_the_words_for_it(project, text, yes):  # noqa: F811
    from ultron.server.ultron_brain import _FILLER

    found = project_tools.phrase(_FILLER.sub("", text))
    assert (found is not None and found[1]["action"] == "demo") is yes


@pytest.mark.parametrize(
    ("line", "looks"),
    [
        ("curl http://localhost:3000/health", True),
        ("curl -s 127.0.0.1:3000/api/items?x=1", True),
        ("curl https://example.com", False),
        ("curl http://localhost:3000@evil.com/", False),
        ("curl -X POST http://localhost:3000/items", False),
        ("curl -d a=b http://localhost:3000/items", False),
        ("curl -F http://localhost:3000/items", False),
        ("curl -o x http://localhost:3000/items", False),
        ("curl http://localhost:3000/admin/reset", False),
        ("curl http://localhost:3000/a http://localhost:3000/b", False),
    ],
)
def test_asking_the_own_app_needs_no_yes(line, looks):
    assert (commands.classify(commands.parse(line)) == "commands") is looks


def test_windows_line_ends_dont_hide_a_passage(app):  # noqa: F811
    from ultron.projects import files

    path = app / "win.js"
    path.write_bytes(b"a();\r\nb();\r\nc();\r\n")
    files.replace_text(path, "a();\nb();", "a();\nd();")
    assert path.read_bytes() == b"a();\r\nd();\r\nc();\r\n"


def test_it_tells_what_the_readme_says(tmp_path):
    (tmp_path / "README.md").write_text(
        "# Watcher\n\nWatches **websites** for you.\n\n## Features\n\n- Checks every "
        "minute\n- Sends [mail](x)\n\n## Install\n\n- npm install\n"
    )
    what, can = demo.about(tmp_path)
    assert what == "Watches websites for you."
    assert can == ["Checks every minute", "Sends mail"]


def test_a_long_point_ends_at_a_word(tmp_path):
    (tmp_path / "README.md").write_text(f"## API\n\n- `GET`, `POST` {'word ' * 40}\n")
    [point] = demo.about(tmp_path)[1]
    assert point.startswith("GET, POST word") and point.endswith("word…")


def test_an_error_names_its_problems():
    assert demo._why('{"status": "bad", "problems": ["no_worker", "x"]}') == (
        "no_worker, x"
    )


def test_pages_only_the_readme_names(tmp_path):
    (tmp_path / "README.md").write_text(
        "- `GET /ops`: page\n- GET /users/:id\n- POST /monitors\n- GET /logout\n"
    )
    found = demo.pages_of(tmp_path)
    assert "/ops" in found
    assert not {"/users/:id", "/users/", "/monitors", "/logout"} & set(found)


@pytest.fixture
def waiting(show, app, project, db, monkeypatch):  # noqa: F811
    """Finished work on a branch: a new page, a sign-in and a database."""
    start, opened, _ = show
    (app / ".env.example").write_text("DATABASE_URL=postgres://a:b@h/x\n# OPS_TOKEN=\n")
    git(app, "add", "-A")
    git(app, "commit", "-qm", "the app")
    (app / ".env").write_text("DATABASE_URL=postgres://me:hunter2@localhost/mine\n")
    base = git(app, "rev-parse", "HEAD")
    new = (
        APP.replace("import json, sys", "import json, os, sys")
        .replace(
            '"/health":', '"/reports": ("text/plain", "All is well"),\n    "/health":'
        )
        .replace('("127.0.0.1", 0)', "(\"127.0.0.1\", int(os.environ['PORT']))")
        .replace(
            "        kind, body = PAGES",
            "        signed = self.headers.get('Authorization') == "
            "'Bearer ' + os.environ['OPS_TOKEN']\n"
            "        if self.path == '/secret' and signed:\n"
            "            PAGES[self.path] = ('text/plain', 'inside, ' "
            "+ os.environ['DATABASE_URL'][-4:])\n"
            "        kind, body = PAGES",
        )
    )
    git(app, "checkout", "-qb", "ultron/new")
    (app / "server.py").write_text(new)
    (app / "more.js").write_text('app.get("/reports", a);')
    git(app, "add", "server.py", "more.js")
    git(app, "commit", "-qm", "reports")
    tip = git(app, "rev-parse", "HEAD")
    git(app, "checkout", "-q", "-")
    assert git(app, "rev-parse", "HEAD") == base
    job = {
        "goal": "Reports",
        "steps": [{"title": "Add reports.", "state": "done"}],
        "result": {"files": ["server.py"], "tip": tip, "judgement": "Goal reached."},
    }
    monkeypatch.setattr(demo.manage, "unmerged", lambda *a: job)
    dev = {"dev": [sys.executable, "server.py"]}
    db.update("projects", project["id"], commands=dev)
    asked = []

    def docker(folder, *args, timeout=60):
        asked.append(args)
        if args[0] == "images":
            return "postgres:17-alpine"
        return "127.0.0.1:5999" if args[0] == "port" else "ok"

    monkeypatch.setattr(preview, "_docker", docker)
    yield start, opened, asked
    preview.close_all(db)


def test_finished_work_is_shown_before_the_merge(waiting, app, project, db):  # noqa: F811
    start, opened, asked = waiting
    said = start()
    assert "NEW version of calc" in said and "empty database" in said
    assert "Add reports" in said and "New addresses in it: /reports" in said
    assert "/reports gives All is well" in said and "Goal reached" in said
    # It is signed in with the demo's code, and has the demo's database.
    assert "/secret gives inside, gres" in said and preview.CODE in said
    assert "hunter2" not in said + str(asked)
    assert git(app, "status", "--porcelain") == "?? .env"
    [entry] = preview._open(db)
    copy = Path(entry["folder"])
    assert copy.is_dir() and not (copy / ".env").exists()
    run_log = next(a for a in asked if a[0] == "run")
    assert "127.0.0.1::5432" in run_log and "never" in run_log

    assert demo._ports(project, db) == []  # it isn't taken for the user's version
    start()  # the same one goes on
    assert [e["id"] for e in preview._open(db)] == [entry["id"]]

    told = project_tools.run("projects", {"action": "stop_demo"}, "stop the demo")
    assert "closed" in str(told) and not copy.exists() and not preview._open(db)
    assert not commands.live_runs(db)
    assert ("rm", "-f", "-v", entry["container"]) in asked


def test_the_current_version_on_request(waiting, db):
    args = {"action": "demo", "project": "calc"}
    said = str(project_tools.run("projects", args, "demo of the current version"))
    assert "WITHOUT my finished work on “Reports”" in said and "NEW" not in said
    assert not preview._open(db)


def test_says_why_the_new_version_cannot_start(waiting, app, db):  # noqa: F811
    (app / ".env").write_text("CACHE_URL=redis://localhost\n")
    said = waiting[0]()
    assert "couldn't start the new version: It needs CACHE_URL" in said
    assert "WITHOUT my finished work" in said and not preview._open(db)
    assert not list((app.parent / ".openjarvis" / "worktrees").glob("demo*"))


def test_a_demo_that_ended_is_cleaned_up(waiting, db):
    waiting[0]()
    [entry] = preview._open(db)
    preview.tidy(db)
    assert preview._open(db)
    commands.stop(db.get("runs", entry["run"]), db)
    preview.tidy(db)
    assert not preview._open(db) and not Path(entry["folder"]).exists()


@pytest.mark.parametrize(
    "text",
    [
        "give me a live demo of the changes and how they work",
        "demo the new version",
        "present to me a live demo of the changes and how they work",
        "i want to see a demo of the changes",
        "show me a demo of the new work in calc",
    ],
)
def test_the_words_for_new_work(project, text):  # noqa: F811
    from ultron.server.ultron_brain import _FILLER

    tool, args = project_tools.phrase(_FILLER.sub("", text))
    assert args["action"] == "demo" and args.get("project", "calc") == "calc"
