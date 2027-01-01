"""Show a project working: start it, open it, and tell what it really answers.

Only the app on this PC is asked, only by reading (GET), and only pages that take no
input. Everything told comes from an answer seen just now.
"""

from __future__ import annotations

import html
import json
import re
import textwrap
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ultron.projects import (
    assign,
    commands,
    environment,
    files,
    manage,
    preview,
    secrets,
    status,
)
from ultron.projects.store import ProjectStore, default_store

STARTS_IN_S = 25.0
_MOST_ASKED = 24
_MOST_SHOWN = 6
_CODE = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py"}
_JS_ROUTE = re.compile(r"\.get\(\s*['\"`](/[^'\"`\s]*)['\"`]")
_PY_ROUTE = re.compile(r"@\w+\.(?:get|route)\(\s*['\"](/[^'\"\s]*)['\"]")
_MOUNT = re.compile(
    r"\.use\(\s*['\"`](/[^'\"`\s*:]+)['\"`]|prefix\s*=\s*['\"](/[^'\"\s]+)['\"]"
)
_NEEDS_A_VALUE = re.compile(r"[:{<*(\[$]")
_FIRST = ["/", "/health", "/healthz", "/api/health", "/docs"]


def pages_of(folder: Path) -> list[str]:
    """Addresses the project's own code answers, without the ones that need a value."""
    routes: dict[str, None] = {}
    mounts: dict[str, None] = {}
    for path in files.walk(folder, limit=5000):
        if path.suffix.lower() not in _CODE or re.search(r"test|spec", path.name, re.I):
            continue
        try:
            if path.stat().st_size > 500_000:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        routes |= dict.fromkeys(
            (_PY_ROUTE if path.suffix == ".py" else _JS_ROUTE).findall(text)
        )
        mounts |= dict.fromkeys(a or b for a, b in _MOUNT.findall(text))
    found = dict.fromkeys(_FIRST)
    readme = folder / "README.md"
    if readme.is_file():
        text = readme.read_text(encoding="utf-8", errors="replace")[:60_000]
        for page in re.findall(r"\bGET\W{1,3}(/[\w./\-]*[\w/:{])", text):
            if not (_NEEDS_A_VALUE.search(page) or commands.ACTS.search(page)):
                found[page] = None
    for mount in ["", *mounts]:
        for route in routes:
            page = (mount.rstrip("/") + route).rstrip("/") or "/"
            if not (_NEEDS_A_VALUE.search(page) or commands.ACTS.search(page)):
                found[page] = None
    return list(found)[:_MOST_ASKED]


class _StayHere(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        if urlsplit(newurl).netloc != urlsplit(req.full_url).netloc:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, code: str = "") -> tuple[int, str, str]:
    """(HTTP status, kind of answer, text); status 0 when nothing answers. *code* is
    the sign-in of a demo."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _StayHere)
    try:
        asked = urllib.request.Request(url)
        if code:
            asked.add_unredirected_header("Authorization", f"Bearer {code}")
        with opener.open(asked, timeout=4) as reply:
            kind = reply.headers.get_content_type()
            if kind == "text/event-stream":
                return reply.status, kind, ""
            return reply.status, kind, reply.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, "", exc.read(20_000).decode("utf-8", "replace")
    except Exception:  # no answer, half an answer or another protocol
        return 0, "", ""


def _short(value: Any) -> str:
    if isinstance(value, list):
        return f"{len(value)} item(s)"
    if isinstance(value, dict):
        return "details"
    if isinstance(value, bool) or value is None:
        return {True: "yes", False: "no", None: "nothing"}[value]
    text = " ".join(str(value).split())
    return text if len(text) <= 40 else f"{text[:40]}…"


def _says(kind: str, text: str) -> str:
    """What an answer holds, in a few words."""
    if kind == "text/html":
        title = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
        name = " ".join(html.unescape(title[1]).split())[:80] if title else ""
        return f"a page called “{name}”" if name else "a page"
    try:
        data = json.loads(text)
    except ValueError:
        return " ".join(text.split())[:80] or "an empty answer"
    if isinstance(data, dict):
        return (
            ", ".join(f"{k}: {_short(v)}" for k, v in list(data.items())[:5])
            or "an empty answer"
        )
    return _short(data)


def _why(text: str) -> str:
    """The reason an error answer gives, when it gives one."""
    try:
        data = json.loads(text)
    except ValueError:
        return ""
    while isinstance(data, dict):
        data = next(
            (
                data[k] for k in ("message", "error", "detail", "problems")
                if data.get(k)
            ),
            "",
        )  # fmt: skip
    if isinstance(data, list) and all(isinstance(x, str) for x in data):
        data = ", ".join(data)
    return " ".join(data.split())[:120].rstrip(".") if isinstance(data, str) else ""


def _ports(project: dict[str, Any], store: ProjectStore) -> list[int]:
    found = {p for x in status.processes_in(Path(project["path"])) for p in x["ports"]}
    for run in commands.live_runs(store, project["id"]):
        if run["kind"] == "dev":
            found |= set(assign.ports_of(run))
    return sorted(found)


def _host(port: int) -> str:
    """Where to ask it. Windows needs two seconds to give up on the other one, for
    every page."""
    return "127.0.0.1" if _get(f"http://127.0.0.1:{port}/")[0] else "localhost"


def _speaks(ports: list[int]) -> list[int]:
    return [p for p in ports if _get(f"http://localhost:{p}/")[0]]


def _start(project: dict[str, Any], store: ProjectStore) -> tuple[list[int], str]:
    """(ports that answer, why there are none)."""
    argv = project["commands"].get("dev")
    if not argv:
        return [], "It isn't running, and I found no command that starts it."
    argv, _ = environment.runnable(argv, Path(project["path"]))
    run = commands.start(
        argv, Path(project["path"]), project_id=project["id"], kind="dev", timeout=0
    )
    end = time.time() + STARTS_IN_S
    while time.time() < end:
        time.sleep(0.5)
        run = commands.refresh(run, store)
        if run["state"] not in commands.LIVE:
            break
        if ports := _speaks(_ports(project, store)):
            return ports, ""
    last = [x for x in commands.output(run, 2000).splitlines() if x.strip()][-1:]
    why = f" Its last line: {last[0][:200]}" if last else ""
    return [], f"I started it, but it doesn't answer.{why}"


_FEATURES = re.compile(
    r"features?|what (?:it|this) does|overview|about|capabilit|functionality|usage|"
    r"how it works|endpoints?|api",
    re.I,
)


def about(folder: Path) -> tuple[str, list[str]]:
    """(what the project says it is, what it says it can do), from its README."""
    path = next((p for p in folder.glob("*") if p.name.lower() == "readme.md"), None)
    if path is None:
        return "", []
    text = path.read_text(encoding="utf-8", errors="replace")[:60_000]
    text = re.sub(r"```.*?(?:```|\Z)|<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)

    def plain(line: str) -> str:
        text = " ".join(re.sub(r"[*`_|]+", " ", line).split())
        return re.sub(r" (?=[,.;:])", "", text)

    what, can, wanted = "", [], False
    for block in re.split(r"\n\s*\n|\n(?=#)|(?<=\n)(?=\s*[-*] )", text):
        block = block.strip()
        if block.startswith("#"):
            title, _, block = block.partition("\n")
            wanted = bool(_FEATURES.search(title))
            block = block.strip()
        if point := re.match(r"[-*] +(.+)", block, re.S):
            if wanted and len(can) < 8:
                point = plain(point[1]).rstrip(". ")
                can.append(textwrap.shorten(point, 140, placeholder="…"))
        elif block and not what and block[0].isalnum():
            what = plain(block)[:300]
    return what, can


_NOT_SET_UP = re.compile(r"not (?:been )?(?:configured|enabled|set)|disabled", re.I)


def _whats_new(
    project: dict[str, Any], job: dict[str, Any], new: dict[str, Any]
) -> list[str]:
    """What the waiting work adds, from its checked steps and its pages."""
    said = [
        f"This is the NEW version of {project['name']}, which isn't merged "
        f"yet. It runs in a copy of its own on port {new['ports'][0]}"
        + (
            ", with an empty database made for this demo, so it starts at zero"
            if new["container"]
            else ""
        )
        + ". Your own version keeps its files, and the demo got none of your settings."
    ]
    if judged := job["result"].get("judgement"):
        said.append(f"The last review said: {judged[:400].rstrip('. ')}.")
    steps = [
        s["title"].rstrip(".") for s in job["steps"]
        if s["state"] == "done" and not s["title"].startswith("Repair ")
    ]  # fmt: skip
    if steps:
        more = f"; and {len(steps) - 5} more" if len(steps) > 5 else ""
        said.append(
            f"What was done, step by step: {'; '.join(steps[:5])}{more}. "
            f"{len(job['result']['files'])} file(s) changed."
        )
    before = set(pages_of(Path(project["path"])))
    added = [p for p in pages_of(Path(new["folder"])) if p not in before]
    if added:
        said.append(f"New addresses in it: {', '.join(added[:5])}.")
    return said


def show(
    project: dict[str, Any],
    store: ProjectStore | None = None,
    *,
    look: bool = True,
    current: bool = False,
) -> str:
    """Give a demo. *look*: open it in the browser on this PC. Finished work that waits
    for a merge is what gets shown, unless *current* asks for the project as it is."""
    store = store or default_store()
    name, folder = project["name"], Path(project["path"])
    job = manage.unmerged(project["id"], store)
    new, why_old = None, ""
    if job and not current:
        try:
            new = preview.start(project, job, store)
            folder = Path(new["folder"])
        except preview.PreviewError as exc:
            why_old = f"I couldn't start the new version: {str(exc).rstrip('. ')}. "
    ports, started = new["ports"] if new else _speaks(_ports(project, store)), False
    if not ports:
        ports, why = _start(project, store)
        started = True
        if not ports:
            return (
                f"{why_old}I can't show {name} yet. {why} Say find the error in "
                f"{name} and fix it, and I'll get it running first."
            )
    seen: list[tuple[str, str, str]] = []  # address, kind, what it says
    locked: list[str] = []
    broken: list[str] = []
    off: list[str] = []
    waits: list[str] = []
    pages = pages_of(folder)
    for port in ports[:3]:
        host = _host(port)
        for page in pages:
            code, kind, text = _get(f"http://{host}:{port}{page}")
            if code in (401, 403) and new and new["code"]:
                again = _get(f"http://{host}:{port}{page}", new["code"])
                if again[0] not in (0, 401, 403):
                    code, kind, text = again
            address = f"http://localhost:{port}{page}"
            if 200 <= code < 300 and kind:
                seen.append((address, kind, _says(kind, text)))
            elif code in (401, 403):
                locked.append(page)
            elif code >= 500:
                why = _why(text)
                if code == 503 and _NOT_SET_UP.search(why):
                    off.append(f"{page} ({why})")
                    continue
                if code == 503 and new:
                    waits.append(page)
                    continue
                broken.append(f"{page} (error {code}{f': {why}' if why else ''})")
    said = [f"{name} is live{', I just started it' if started else ''}."]
    if new and job:
        said = _whats_new(project, job, new)
    elif job:
        said.append(
            f"{why_old}This is the version WITHOUT my finished work on "
            f"“{job['goal'][:120]}”: "
            f"{len(job['result']['files'])} changed file(s) wait on a separate branch. "
            "Ask for a demo of the new version to see them."
        )
    what, can = ("", []) if new else about(folder)  # then the news is what counts
    if what:
        said.append(f"Its README says: {what.rstrip('.')}.")
    if can:
        said.append(f"What it can do, as written there: {'; '.join(can)}.")
    # A page made for people first, then the richest answer.
    screens = [s for s in seen if s[1] == "text/html"]
    best = (screens or [s for s in seen if "health" not in s[0]] or seen)[:1]
    if best and look:
        opened = False
        try:
            opened = webbrowser.open(best[0][0])
        except webbrowser.Error:
            pass
        said.append(
            f"I opened {best[0][0]} in the browser on this PC."
            if opened
            else f"Open {best[0][0]} to see it."
        )
    if seen and not [s for s in screens if urlsplit(s[0]).path in ("", "/")]:
        said.append(
            "It has no start page for customers yet, so there is little to look at. "
            f"Say build a web interface for {name}, and I get it built."
        )
    if seen:
        parts = [
            f"{urlsplit(a).path} gives {what}" for a, _, what in seen[:_MOST_SHOWN]
        ]
        said.append(f"What I saw just now: {'; '.join(parts)}.")
    else:
        said.append(f"It answers on port {ports[0]}, but I found no page to show.")
    if locked:
        said.append(f"These want a sign-in: {', '.join(locked[:4])}.")
    if off:
        said.append(
            "Switched off until you set it up, which is no fault: "
            f"{', '.join(off[:4])}."
        )
    if waits:
        said.append(
            f"{', '.join(waits[:4])} says that parts aren't running. A demo starts "
            "only the main program, so that can be why."
        )
    if broken:
        said.append(f"These fail: {', '.join(broken[:4])}. I can find out why.")
    if new:
        if new["code"]:
            said.append(f"If a page asks you to sign in, type {preview.CODE}.")
        said.append(
            "It closes by itself within an hour, or say stop the demo. Say merge it "
            "when you like it, or tell me what to change."
        )
    return secrets.hide(" ".join(said))


__all__ = ["pages_of", "show"]
