"""What GitHub says, with its answers as they look but without the network."""

import time

import pytest

from tests.projects.test_monitor import channels, project, said  # noqa: F401
from ultron.projects import github, status
from ultron.server import assistant_tools, project_tools, ultron_brain


def pull(number, title="Fix it", state="open", merged=None, own=True, body=""):
    return {
        "number": number, "title": title, "state": state, "merged_at": merged,
        "created_at": "2026-12-30T10:00:00Z", "draft": False, "body": body,
        "user": {"login": "someone"}, "html_url": f"https://github.com/me/calc/pull/{number}",
        "head": {"sha": "abc", "repo": {"full_name": "Me/Calc" if own else "x/calc"}},
    }  # fmt: skip


@pytest.fixture
def hub(project, db, monkeypatch):  # noqa: F811
    db.update("projects", project["id"], repository="https://github.com/me/calc.git")
    answers = {"pulls": [], "checks": "success", "asked": 0}

    def ask(path):
        answers["asked"] += 1
        if isinstance(answers["pulls"], Exception):
            raise answers["pulls"]
        if "/check-runs" in path:
            return {"check_runs": [{"status": "completed",
                                    "conclusion": answers["checks"]}]}  # fmt: skip
        return answers["pulls"]

    monkeypatch.setattr(github, "_ask", ask)
    return answers


def look(db):
    return github.look(db.rows("projects")[0], db, max_age=0)


@pytest.mark.parametrize(
    ("remote", "want"),
    [
        ("https://github.com/me/calc.git", "me/calc"),
        ("git@github.com:me/my.app.git", "me/my.app"),
        ("ssh://git@github.com/me/calc", "me/calc"),
        ("https://gitlab.com/me/calc", ""),
        ("https://evilgithub.com/me/calc", ""),
        ("", ""),
    ],
)
def test_only_github_addresses(remote, want):
    assert github.slug(remote) == want


def test_news_is_told_once_and_the_past_is_not(hub, db):
    hub["pulls"] = [pull(1)]
    look(db)
    assert said() == []
    by_claude = "Generated with [Claude Code](https://claude.com/claude-code)"
    hub["pulls"] = [pull(2, "Add mul", body=by_claude), pull(1)]
    look(db)
    look(db)
    assert len(said()) == 1
    assert "pull request 2, “Add mul”, made with Claude, is waiting" in said()[0]
    hub["checks"] = "failure"
    look(db)
    assert "checks on GitHub failed" in said()[1]
    hub["pulls"] = [pull(2, "Add mul", "closed", "2026-12-31T00:00:00Z"), pull(1)]
    look(db)
    assert "is merged" in said()[-1]


def test_a_stranger_cannot_pass_for_claude(hub, db):
    hub["pulls"] = [pull(3, own=False, body="Made with Claude Code")]
    text = github.words(look(db))
    assert "made with Claude" not in text and "not one of your own" in text


def test_asked_and_in_the_report_and_the_brief(hub, db):
    hub["pulls"] = [pull(4, "Add mul")]
    assert "“Add mul”" in ultron_brain._instant("t", "what's new on github")
    assert "checks passed" in status.words(status.report(db.rows("projects")[0]))
    waiting = assistant_tools._projects_since_yesterday()["waiting_on_github"]
    assert len(waiting) == 1 and "Add mul" in waiting[0]
    before = hub["asked"]
    project_tools.run("projects", {"action": "github"}, "")
    assert hub["asked"] == before  # a minute old is new enough


def test_no_answer_is_said_and_keeps_what_was_known(hub, db):
    hub["pulls"] = [pull(1)]
    look(db)
    hub["pulls"] = github.GitHubError("I can't reach GitHub right now.")
    found = look(db)
    assert "I can't reach GitHub" in github.words(found) and found["pulls"]
    hub["pulls"] = [pull(5, "New")]
    look(db)
    assert "“New”" in said()[0]


def test_the_monitor_asks_in_the_background(hub, db):
    hub["pulls"] = [pull(1)]
    github.look_at_all(db)
    end = time.time() + 5
    while time.time() < end and not github.known(db.rows("projects")[0], db)["ts"]:
        time.sleep(0.02)
    asked = hub["asked"]
    github.look_at_all(db)
    time.sleep(0.05)
    assert asked == hub["asked"] == 2
