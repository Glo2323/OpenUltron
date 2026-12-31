"""Ultron's own checks of an agent's work, run by the autonomy worker.

``python -m ultron.projects.verify changes|tests|review <delegation> <db>``.
The exit code is the verdict; what is printed goes back to the agent when it
gets another try.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any

from ultron.projects import commands, delegate, git
from ultron.projects.store import ProjectStore


def changes(d: dict[str, Any], store: ProjectStore) -> str:
    """Something changed, and what changed can be read by a computer."""
    folder = Path(d["workspace"])
    if d["branch"]:
        names = delegate.staged(folder, d["base"])
    elif git.fingerprint(folder) == d["fingerprint"]:
        names = []
    else:
        names = git.changed_files(folder) if git.is_repo(folder) else ["?"]
    if not names:
        raise ValueError("No file was changed, so the task isn't done.")
    for name in names:
        path = folder / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if any(line.startswith(("<<<<<<< ", ">>>>>>> ")) for line in text.splitlines()):
            raise ValueError(f"{name} still has merge conflict marks.")
        try:
            if path.suffix == ".py":
                ast.parse(text)
            elif path.name == "package.json":
                json.loads(text)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"{name} can't be read: {exc}") from exc
    return f"{len(names)} changed file(s)."


def tests(d: dict[str, Any], store: ProjectStore) -> str:
    """The project's own tests, on this work."""
    project = store.get("projects", d["project_id"]) or {}
    argv = (project.get("commands") or {}).get("test")
    if not argv:
        raise ValueError("The project has no test command.")
    folder = Path(d["workspace"])
    run = commands.start(
        argv,
        folder,
        project_id=d["project_id"],
        kind="test",
        timeout=540,
        head=git.head(folder),
        note=f"for {d['id']}",
        store=store,
    )
    run = commands.wait(run["id"], 560, store)
    text = commands.output(run, 1800)
    if run["state"] != commands.PASSED:
        raise ValueError(f"The tests did not pass ({run['state']}).\n{text}")
    return f"The tests passed.\n{text[-400:]}"


def review(d: dict[str, Any], store: ProjectStore) -> str:
    """The answer can be read, and says which places exist."""
    task = delegate.task_of(d)
    found = delegate.parse_review(task.result if task else "")
    if found is None:
        raise ValueError(
            "The answer has no readable JSON block with a findings list. "
            + delegate.REVIEW_FORMAT
        )
    delegate.locate_findings(Path(d["workspace"]), found["findings"])
    found["project_changed"] = git.fingerprint(Path(d["workspace"])) != d["fingerprint"]
    store.update("delegations", d["id"], result={**d["result"], **found})
    wrong = sum(not f["located"] for f in found["findings"])
    return f"{len(found['findings'])} finding(s), {wrong} at a place that isn't there."


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Windows' own code page has no check mark, and Node's tests print one.
        stream.reconfigure(encoding="utf-8", errors="replace")
    check, delegation_id, database = argv
    store = ProjectStore(database)
    d = store.get("delegations", delegation_id)
    if d is None:
        print("The task record is missing.", file=sys.stderr)
        return 2
    try:
        print({"changes": changes, "tests": tests, "review": review}[check](d, store))
        return 0
    except (ValueError, git.GitError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover - runs as its own process
    raise SystemExit(main(sys.argv[1:]))
