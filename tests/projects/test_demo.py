"""A demo of a real little app that is started, asked and opened."""

import sys

import pytest

from tests.projects.test_monitor import project  # noqa: F401
from ultron.projects import commands, demo, store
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


def test_pages_only_the_readme_names(tmp_path):
    (tmp_path / "README.md").write_text(
        "- `GET /ops`: page\n- GET /users/:id\n- POST /monitors\n- GET /logout\n"
    )
    found = demo.pages_of(tmp_path)
    assert "/ops" in found
    assert not {"/users/:id", "/users/", "/monitors", "/logout"} & set(found)


def test_says_that_finished_work_is_not_in_it(show, db, project, monkeypatch):  # noqa: F811
    job = {"goal": "Multiply", "result": {"files": ["calc.py"]}}
    monkeypatch.setattr(demo.manage, "unmerged", lambda *a: job)
    said = show[0]()
    assert "WITHOUT my finished work on “Multiply”" in said and "merge it" in said
