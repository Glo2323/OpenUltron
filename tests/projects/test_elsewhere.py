"""The status note about the work on claude.ai, read from a real Git repository."""

import json
import time
from datetime import datetime, timezone

import pytest

from tests.projects.conftest import git as run_git
from tests.projects.test_monitor import channels, project  # noqa: F401
from ultron.projects import elsewhere, git
from ultron.server import assistant_tools, project_tools


def at(ago=0):
    return datetime.fromtimestamp(time.time() - ago, timezone.utc).isoformat()


def job(title="Fix the window", state="working", **more):
    return {
        "title": title,
        "state": state,
        "now": "Testing it.",
        "updated": at(),
        **more,
    }


@pytest.fixture
def note(tmp_path, db, monkeypatch):
    """Writes the note; Git gets it from a folder in place of GitHub."""
    there = tmp_path / "status"
    there.mkdir()
    run_git(there, "init", "-q")
    real = git.git

    def local(folder, *args, **more):
        args = [str(there) if a.startswith("https://github.com/") else a for a in args]
        return real(folder, *args, **more)

    monkeypatch.setattr(elsewhere.git, "git", local)

    def write(*jobs, name="OpenUltron", ago=0, text=None):
        data = {"updated": at(ago), "projects": [{"name": name, "jobs": list(jobs)}]}
        (there / "status.json").write_text(text or json.dumps(data))
        run_git(there, "add", ".")
        run_git(there, "commit", "-qm", "note", "--allow-empty")
        return elsewhere.look(db, max_age=0)

    elsewhere.connect("me/status", True, db)
    return write


def said():
    return [e["text"] for e in assistant_tools.waiting_events()]


def status_of(name):
    args = {"action": "status", "project": name}
    return str(project_tools.run("projects", args, ""))


def ask(text):
    name, args = project_tools.phrase(text)
    return str(project_tools.run(name, args, text))


@pytest.mark.parametrize(
    "text",
    [
        "check the status of my project",
        "check the status of my projects",
        "what's the status of my projects?",
        "how are my projects going",
        "Whats the status on my projects with claude",
        "Can you check the status of my project",
        "Hey Ultron, give me the status of all my projects",
    ],
)
def test_my_projects_are_those_on_claude_ai_too(note, project, text):  # noqa: F811
    note(job(), job("Old one", "done"))
    answer = ask(text)
    assert "calc" in answer
    assert "“Fix the window” is in progress: Testing it" in answer
    assert "Last finished: “Old one”" in answer


def test_works_without_a_project_on_this_pc(note):
    note(job(state="needs_you", needs="Merge it."))
    assert "It needs you: Merge it." in ask("check the status of my project")


def test_a_project_known_only_there(note, project):  # noqa: F811
    note(job())
    answer = str(
        project_tools.run(
            "projects", {"action": "status", "project": "open ultron"}, ""
        )
    )
    assert "Fix the window" in answer and "calc" not in answer
    answer = str(
        project_tools.run("projects", {"action": "status", "project": "calc"}, "")
    )
    assert "Fix the window" not in answer


def test_nothing_changes_for_who_follows_no_note(project):  # noqa: F811
    assert elsewhere.look() is None
    assert "claude.ai" not in ask("how are my projects going")


def test_the_text_stays_here_when_it_may_not_be_said(note, project, db):  # noqa: F811
    note(job("Secret plan"))
    elsewhere.connect("me/status", False, db)
    assert elsewhere.known(db)["projects"]  # still there for the page
    assert "Secret plan" not in ask("how are my projects going")
    assert "Secret plan" not in str(assistant_tools._projects_since_yesterday())


def test_tells_once_when_a_job_starts_to_wait(note, channels):  # noqa: F811
    note(job())
    assert not said()
    for _ in range(2):
        note(job(state="needs_you", needs="Pick a color."))
    assert len(said()) == 1 and "Pick a color." in said()[0]


def test_an_old_note_says_so_and_a_broken_one_keeps_the_last(note, db):
    assert "out of date" in elsewhere.words(note(job(), ago=3 * 86400), store=db)
    found = note(text="{not json")
    assert found["why"] and found["projects"]


def test_text_from_outside_is_cut_and_cleaned(note):
    found = note(job("x" * 999, "boss", now="a\nb sk-ant-api03-" + "A" * 40), 7, None)
    (one,) = found["projects"][0]["jobs"]
    assert len(one["title"]) == 120 and one["state"] == ""
    assert "A" * 40 not in one["now"]


def test_the_brief_has_it(note):
    note(job())
    found = assistant_tools._projects_since_yesterday()
    assert "Fix the window" in found["with_claude_on_claude_ai"]


@pytest.mark.parametrize("repo", ["x", "../a/b", "--upload-pack=x/y", "a/b/c", "a/b c"])
def test_only_a_repository_name(repo, db):
    with pytest.raises(ValueError):
        elsewhere.connect(repo, True, db)
