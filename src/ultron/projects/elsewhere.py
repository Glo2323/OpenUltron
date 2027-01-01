"""What the user works on with Claude on claude.ai, from a status note.

Chats on claude.ai can't be read from this PC. Instead Claude keeps a short note, one
file in a private GitHub repository of the user's: which jobs there are, how each one
stands, and what waits for the user. It holds no conversation. Ultron only reads it.

The note is somebody else's text: it is data, cut short, and never an order.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime
from typing import Any

from ultron.core.paths import get_data_dir
from ultron.projects import git, notify
from ultron.projects.store import ProjectStore, default_store

logger = logging.getLogger(__name__)
FILE = "status.json"
EVERY_S = 600.0
OLD_S = 36 * 3600.0
MOST_BYTES = 100_000
_STATES = {
    "working": "in progress",
    "needs_you": "waiting for you",
    "review": "ready for you to look at",
    "done": "done",
    "failed": "failed",
    "paused": "paused",
}
_SETUP, _NOTE = "elsewhere:setup", "elsewhere:note"
_BUSY = threading.Lock()


def setup(store: ProjectStore | None = None) -> dict[str, Any]:
    """{"repo": "owner/name" or "", "aloud": may its text go into the chat}."""
    try:
        kept = json.loads((store or default_store()).meta(_SETUP) or "")
        return {"repo": str(kept["repo"]), "aloud": kept["aloud"] is True}
    except (ValueError, KeyError, TypeError):
        return {"repo": "", "aloud": False}


def connect(
    repo: str, aloud: bool, store: ProjectStore | None = None
) -> dict[str, Any]:
    """Follow the note in this repository; "" stops following it."""
    store = store or default_store()
    repo = repo.strip()
    if repo and not re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", repo):
        raise ValueError("Name the repository as owner/name.")
    if repo != setup(store)["repo"]:
        store.meta(_NOTE, "{}")
    store.meta(_SETUP, json.dumps({"repo": repo, "aloud": aloud is True}))
    return setup(store)


def _fetch(repo: str) -> str:
    """The note's text. The user's own Git sign-in is used, and nothing asks for one."""
    folder = get_data_dir() / "claude-note.git"
    folder.mkdir(parents=True, exist_ok=True)
    git.git(folder, "init", "--bare", "--quiet", timeout=20)
    git.git(
        folder, "-c", "credential.interactive=never", "fetch", "--quiet", "--depth=1",
        "--no-tags", f"https://github.com/{repo}.git", "HEAD", timeout=20,
    )  # fmt: skip
    if int(git.git(folder, "cat-file", "-s", f"FETCH_HEAD:{FILE}")) > MOST_BYTES:
        raise ValueError("The note is too long.")
    return git.git(folder, "show", f"FETCH_HEAD:{FILE}")


def _line(value: Any, most: int) -> str:
    from ultron.server.ultron_safety import redact

    return redact(" ".join(str(value or "").split()))[:most]


def _time(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def parse(text: str) -> dict[str, Any]:
    """Only the fields that are known, each on one short line."""
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("projects"), list):
        raise ValueError("The note isn't in the form I know.")
    projects = []
    for p in data["projects"][:20]:
        if not isinstance(p, dict) or not _line(p.get("name"), 80):
            continue
        jobs = p.get("jobs") if isinstance(p.get("jobs"), list) else []
        projects.append(
            {
                "name": _line(p["name"], 80),
                "jobs": [
                    {
                        "title": _line(j.get("title"), 120),
                        "state": j["state"] if j.get("state") in _STATES else "",
                        "now": _line(j.get("now"), 300),
                        "needs": _line(j.get("needs"), 200),
                        "updated": _time(j.get("updated")),
                    }
                    for j in jobs[:20]
                    if isinstance(j, dict) and _line(j.get("title"), 120)
                ],
            }
        )
    return {"written": _time(data.get("updated")), "projects": projects}


def known(store: ProjectStore | None = None) -> dict[str, Any] | None:
    """The last note, without asking again. None when no note is followed."""
    store = store or default_store()
    if not setup(store)["repo"]:
        return None
    empty = {"ts": 0.0, "written": 0.0, "projects": [], "why": ""}
    try:
        return {**empty, **json.loads(store.meta(_NOTE) or "{}")}
    except (ValueError, TypeError):
        return empty


def look(
    store: ProjectStore | None = None, max_age: float = 60
) -> dict[str, Any] | None:
    """Get the note again, and say what newly waits for the user."""
    store = store or default_store()
    before = known(store)
    if before is None or time.time() - before["ts"] < max_age:
        return before
    repo = setup(store)["repo"]
    try:
        now = {**parse(_fetch(repo)), "ts": time.time(), "why": ""}
    except (git.GitError, ValueError, OSError) as exc:
        logger.info("No status note from Claude: %s", exc)
        why = "I couldn't get a newer note from GitHub."
        now = {**before, "ts": time.time(), "why": why}
    if setup(store)["repo"] != repo:  # changed meanwhile
        return known(store)
    store.meta(_NOTE, json.dumps(now))
    if before["written"] and not now["why"]:
        _news(before, now, store)
    return now


def _news(before: dict, now: dict, store: ProjectStore) -> None:
    def waiting(note: dict) -> dict[tuple[str, str], str]:
        return {
            (p["name"], j["title"]): j["needs"]
            for p in note["projects"]
            for j in p["jobs"]
            if j["state"] in ("needs_you", "review")
        }

    old, aloud = waiting(before), setup(store)["aloud"]
    for (project, title), needs in waiting(now).items():
        if old.get((project, title)) == needs:
            continue
        text = f"{project}, “{title}”, waits for you on claude.ai. {needs}".strip()
        if not aloud:
            text = "A job on claude.ai waits for you. The Projects page has it."
        notify.alert(
            "project_blocked", "Claude waits for you", text, store=store,
            dedupe=f"elsewhere:{project}:{title}:{needs}",
        )  # fmt: skip


def look_soon(store: ProjectStore | None = None) -> None:
    """In the background: GitHub may be slow, and the monitor must not wait."""
    store = store or default_store()
    note = known(store)
    if note is None or time.time() - note["ts"] < EVERY_S:
        return
    if not _BUSY.acquire(blocking=False):
        return

    def work() -> None:
        try:
            look(store, EVERY_S)
        except Exception:
            logger.warning("Reading Claude's status note failed", exc_info=True)
        finally:
            _BUSY.release()

    threading.Thread(target=work, daemon=True, name="ultron-elsewhere").start()


# -- in words -----------------------------------------------------------------------


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def has(name: str, store: ProjectStore | None = None) -> bool:
    """Whether the note has a project of this name."""
    note = known(store)
    return bool(_plain(name) and note) and any(
        _plain(p["name"]) == _plain(name) for p in note["projects"]
    )


def named_in(text: str, store: ProjectStore | None = None) -> str:
    """The note's one project that these words name, or ""."""
    note = known(store)
    names = [p["name"] for p in note["projects"]] if note else []
    found = [n for n in names if _plain(n) and _plain(n) in _plain(text)]
    return found[0] if len(found) == 1 else ""


def words(
    note: dict[str, Any] | None,
    name: str = "",
    store: ProjectStore | None = None,
    *,
    finished: int = 1,
) -> str:
    """What to say, about one project or all of them; "" when there is nothing.
    `finished` is how many finished jobs to name."""
    from ultron.projects.status import ago

    if note is None:
        return ""
    if not note["written"]:
        if name:
            return ""
        return f"I have no status note from claude.ai yet. {note['why']}".strip()
    projects = [
        p for p in note["projects"] if not name or _plain(p["name"]) == _plain(name)
    ]
    if not projects:
        return ""
    if not setup(store)["aloud"]:
        return (
            f"Claude's status note about your work on claude.ai is from "
            f"{ago(note['written'])}. You chose to keep its text on this PC, so read "
            "it on the Projects page."
        )
    parts = []
    for p in projects:
        first = ("needs_you", "review")
        jobs = sorted(p["jobs"], key=lambda j: j["state"] not in first)
        open_jobs = [j for j in jobs if j["state"] != "done"]
        done = sorted(
            (j for j in jobs if j["state"] == "done"), key=lambda j: -j["updated"]
        )
        said = [
            f"“{j['title']}” is {_STATES.get(j['state'], 'open')}"
            + (f": {j['now'].rstrip('.')}" if j["now"] else "")
            + (f". It needs you: {j['needs'].rstrip('.')}" if j["needs"] else "")
            for j in open_jobs[:5]
        ]
        if len(open_jobs) > 5:
            said.append(f"{len(open_jobs) - 5} more are open")
        if done:
            names = ", ".join(f"“{j['title']}”" for j in done[:finished])
            rest = len(done) - finished
            if finished > 1 and rest > 0:
                names += f" and {rest} more"
            said.append(f"Last finished: {names}")
        parts.append(f"{p['name']}: {'. '.join(said) or 'no jobs'}.")
    old = time.time() - note["written"] > OLD_S
    text = f"With Claude on claude.ai, {' '.join(parts)}"
    text += f" That note is from {ago(note['written'])}"
    text += ", so it may be out of date." if old else "."
    return f"{text} {note['why']}".strip()


__all__ = [
    "connect",
    "has",
    "known",
    "look",
    "look_soon",
    "named_in",
    "parse",
    "setup",
    "words",
]
