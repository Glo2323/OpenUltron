"""What GitHub shows about the user's projects: pull requests and their checks.

It only reads. With the GitHub CLI signed in, private repositories work too;
without it, GitHub answers for public ones, some sixty times an hour.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

from ultron.projects import notify, registry
from ultron.projects.store import ProjectStore, default_store

logger = logging.getLogger(__name__)
EVERY_S = 1800.0
_BUSY = threading.Lock()


class GitHubError(ValueError):
    """GitHub couldn't be asked. The text is for the user."""


def slug(remote: str) -> str:
    """owner/name of a GitHub address, or "" for any other place."""
    match = re.search(
        r"(?:^|[/@.])github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", remote, re.I
    )
    return f"{match[1]}/{match[2]}" if match else ""


def _with_cli(cli: str, path: str) -> Any:
    try:
        done = subprocess.run(
            [cli, "api", path],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        return json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _ask(path: str) -> Any:
    cli = shutil.which("gh")
    if cli and (found := _with_cli(cli, path)) is not None:
        return found
    request = urllib.request.Request(
        f"https://api.github.com/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Ultron"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise GitHubError(
                "GitHub doesn't show it without a sign-in, so it is private or gone. "
                "Install the GitHub CLI and run gh auth login once."
            ) from exc
        if exc.code in (403, 429):
            raise GitHubError(
                "GitHub wants a pause: too many questions without a sign-in."
            ) from exc
        raise GitHubError(f"GitHub answered {exc.code}.") from exc
    except (OSError, ValueError) as exc:
        raise GitHubError("I can't reach GitHub right now.") from exc


def _time(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _checks(repo: str, commit: str) -> str:
    """passed, failed, running or none, for one commit."""
    try:
        found = _ask(f"repos/{repo}/commits/{commit}/check-runs?per_page=100")
    except GitHubError:
        return "unknown"
    runs = found.get("check_runs") if isinstance(found, dict) else None
    if not runs:
        return "none"
    if any(r.get("status") != "completed" for r in runs):
        return "running"
    good = ("success", "neutral", "skipped")
    return "passed" if all(r.get("conclusion") in good for r in runs) else "failed"


def fetch(repo: str) -> dict[str, Any]:
    """The pull requests that changed last."""
    found = _ask(
        f"repos/{repo}/pulls?state=all&sort=updated&direction=desc&per_page=20"
    )
    if not isinstance(found, list):
        raise GitHubError("GitHub gave an answer I can't read.")
    pulls = []
    for p in found:
        head = p.get("head") or {}
        own = ((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower()
        merged = _time(p.get("merged_at")) if p.get("merged_at") else None
        pulls.append(
            {
                "number": int(p["number"]),
                "title": str(p.get("title") or "")[:120],
                "author": str((p.get("user") or {}).get("login") or "")[:40],
                # Anyone can write "Claude" in a pull request from their own copy.
                "claude": own and "claude code" in str(p.get("body") or "").lower(),
                "outside": not own,
                "state": "merged" if merged else str(p.get("state") or ""),
                "draft": bool(p.get("draft")),
                "url": str(p.get("html_url") or ""),
                "merged": merged,
                "created": _time(p.get("created_at")),
                "commit": str(head.get("sha") or ""),
            }
        )
    waiting = [p for p in pulls if p["state"] == "open"]
    for p in waiting[:3]:
        p["checks"] = _checks(repo, p["commit"])
    return {"repo": repo, "ts": time.time(), "pulls": pulls, "why": ""}


# -- kept per project -----------------------------------------------------------------


def known(project: dict[str, Any], store: ProjectStore | None = None) -> dict | None:
    """The last answer, without asking again. None when it isn't on GitHub."""
    repo = slug(project["repository"])
    if not repo:
        return None
    try:
        kept = json.loads(
            (store or default_store()).meta(f"github:{project['id']}") or ""
        )
        if kept["repo"] == repo:
            return kept
    except (ValueError, KeyError, TypeError):
        pass
    return {"repo": repo, "ts": 0, "pulls": [], "why": "I haven't asked GitHub yet."}


def look(
    project: dict[str, Any], store: ProjectStore | None = None, max_age: float = 60
) -> dict[str, Any] | None:
    """Ask GitHub, and tell the user what is new since the last time."""
    store = store or default_store()
    before = known(project, store)
    if before is None or time.time() - before["ts"] < max_age:
        return before
    try:
        now = fetch(before["repo"])
    except GitHubError as exc:
        # Kept with its time, so a private or missing one isn't asked all the time.
        now = {**before, "ts": time.time(), "why": str(exc)}
        store.meta(f"github:{project['id']}", json.dumps(now))
        return now
    now["seen"] = True
    store.meta(f"github:{project['id']}", json.dumps(now))
    if before.get("seen"):
        _news(project, before, now, store)
    return now


def _news(project: dict, before: dict, now: dict, store: ProjectStore) -> None:
    old = {p["number"]: p for p in before["pulls"]}
    newest = max(old, default=0)
    for p in now["pulls"]:
        was = old.get(p["number"])
        name = f"{project['name']}: pull request {p['number']}, “{p['title']}”"
        if p["state"] == "open" and was is None and p["number"] > newest:
            title, text = "A new pull request", f"{name}, {_from(p)}, is waiting."
        elif p["state"] == "merged" and was and was["state"] == "open":
            title, text = "A pull request is merged", f"{name}, is merged."
        elif p.get("checks") == "failed" and was and was.get("checks") != "failed":
            title, text = "Checks failed", f"{name}: its checks on GitHub failed."
        else:
            continue
        store.record(project["id"], "repository", "github", text, {"url": p["url"]})
        notify.alert(
            "pull_request", title, text, project_id=project["id"], store=store,
            dedupe=f"{project['id']}:pr{p['number']}:{title}",
            evidence={"url": p["url"]},
        )  # fmt: skip


def look_at_all(store: ProjectStore | None = None) -> None:
    """In the background: GitHub may be slow, and the monitor must not wait."""
    store = store or default_store()
    due = [
        p for p in registry.projects(store)
        if p["watch"] and (k := known(p, store)) and time.time() - k["ts"] >= EVERY_S
    ]  # fmt: skip
    if not due or not _BUSY.acquire(blocking=False):
        return

    def work() -> None:
        try:
            for project in due:
                look(project, store, EVERY_S)
        except Exception:
            logger.warning("Looking at GitHub failed", exc_info=True)
        finally:
            _BUSY.release()

    threading.Thread(target=work, daemon=True, name="ultron-github").start()


# -- in words -----------------------------------------------------------------------


def _from(p: dict[str, Any]) -> str:
    if p["claude"]:
        return "made with Claude"
    return f"from {p['author'] or 'someone'}{' (not one of your own branches)' if p['outside'] else ''}"  # noqa: E501


def waiting(found: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [p for p in (found or {}).get("pulls", []) if p["state"] == "open"]


def words(found: dict[str, Any] | None) -> str:
    """One or two sentences, or "" for a project that isn't on GitHub."""
    from ultron.projects.status import ago

    if found is None:
        return ""
    if not found["pulls"] and found["why"]:
        return f"GitHub: {found['why']}"
    parts = []
    for p in waiting(found)[:3]:
        checks = {
            "passed": ", checks passed", "failed": ", checks failed",
            "running": ", checks still running",
        }.get(p.get("checks", ""), "")  # fmt: skip
        kind = "a draft" if p["draft"] else "waiting"
        parts.append(f"{p['number']} “{p['title']}”, {_from(p)}, is {kind}{checks}")
    count = len(waiting(found))
    text = "On GitHub, no pull request is open."
    if parts:
        text = f"On GitHub, {count} open pull request(s): {'; '.join(parts)}."
    merged = [p for p in found["pulls"] if p["merged"]]
    if merged:
        last = max(merged, key=lambda p: p["merged"])
        when = ago(last["merged"])
        text += f" Last merged: {last['number']} “{last['title']}”, {when}."
    if found["why"]:
        text += f" That is from {ago(found['ts'])}: {found['why']}"
    return text


__all__ = [
    "GitHubError",
    "fetch",
    "known",
    "look",
    "look_at_all",
    "slug",
    "waiting",
    "words",
]
