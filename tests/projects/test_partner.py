"""OpenCode as the main partner, and switching between it and Claude. The real queue,
worker and checks run; only the two agents' programs are stand-ins."""

import os
from pathlib import Path

import pytest

from tests.projects.conftest import git, until
from tests.projects.test_delegate import MUL, review
from tests.projects.test_manage import TESTED, run, step
from tests.projects.test_monitor import channels, project, said  # noqa: F401
from ultron.autonomy import opencode_executor
from ultron.projects import agents, conversations, delegate, manage, policy
from ultron.server import project_tools, ultron_brain


def test_opencode_does_it_all_by_default(project, app, db, opencode, claude):  # noqa: F811
    opencode(
        {"say": review(step("Add mul"), step("Test mul"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        {"say": "Tested.", "files": {"tests/test_all.py": TESTED}},
        {"say": review()},
    )
    job = run(manage.start(project, "Multiply too", db), db)
    assert job["state"] == manage.DONE, job
    assert job["result"]["files"] == ["calc.py", "tests/test_all.py"]
    assert not claude.calls() and len(opencode.calls()) == 4
    assert git(app, "status", "--porcelain") == ""

    plan, build, *_, last = opencode.calls()
    assert "+def mul" in last["prompt"]
    assert plan["args"][:5] == ["run", "--format", "json", "--standalone", "--agent"]
    assert plan["args"][5] == "plan" and build["args"][5] == "build"
    assert "--auto" not in build["args"] and "Multiply too" in plan["prompt"]
    assert plan["rules"]["edit"] == "deny" and build["rules"]["edit"]["*"] == "deny"
    assert f"{build['cwd']}{os.sep}*" in build["rules"]["edit"]
    assert plan["rules"]["shell"] == {"*": "deny"}
    allowed = [k for k, v in build["rules"]["shell"].items() if v == "allow"]
    assert allowed and all("pytest" in x for x in allowed)
    assert build["rules"]["*"] == "deny" and build["rules"]["read"]["*.env"] == "deny"

    d = db.rows("delegations", tail="ORDER BY created")[1]
    chat = conversations.of_task(d, Path(project["path"]))
    assert chat["whole"] and chat["agent"] == "OpenCode"
    assert [s["who"] for s in chat["said"]] == ["ultron", "agent", "step", "agent"]
    assert chat["said"][2]["text"] == "Changes calc.py"
    assert "def mul" not in str(chat)


def test_the_user_switches(project, db, opencode, claude):  # noqa: F811
    opencode({"say": review(step("Add mul"), step("Test mul"))},
             {"say": "Added.", "files": {"calc.py": MUL}, "sleep": 3})  # fmt: skip
    claude({"say": "Tested.", "files": {"tests/test_all.py": TESTED}},
           {"say": review()})  # fmt: skip
    job = manage.start(project, "Multiply", db)
    until(lambda: manage.tick(db) or _settle(db) or len(opencode.calls()) == 2)
    told = ultron_brain._instant("t", "switch to Claude")
    assert "Claude is my main partner" in told and "next step" in told
    assert run(job, db)["state"] == manage.DONE
    assert len(opencode.calls()) == 2 and len(claude.calls()) == 2
    assert "OpenCode" in ultron_brain._instant("t", "switch back to OpenCode")
    assert agents.partner(db) == "opencode"


def _settle(db):
    for d in delegate.open_delegations("", db):
        delegate.settle(d, db)
    delegate.pump(db)


def test_one_job_with_the_other(project, db, opencode, claude):  # noqa: F811
    claude({"say": review()})
    told = project_tools.run(
        "manage_project", {"action": "start", "project": "calc", "goal": "x"},
        "manage calc with Claude",
    )  # fmt: skip
    assert "Claude is planning" in told["final"] and "your Claude plan" in told["final"]
    run(manage.find(store=db), db)
    assert claude.calls() and not opencode.calls()
    assert agents.partner(db) == "opencode"


def test_a_model_does_not_choose_the_agent(project, db, opencode, claude):  # noqa: F811
    args = {"action": "build", "project": "calc", "request": "Add mul",
            "agent": "claude"}  # fmt: skip
    project_tools.run("agent_task", dict(args), "add a mul function in calc")
    project_tools.run("agent_task", dict(args), "let claude add a mul function in calc")
    given = [d["agent"] for d in db.rows("delegations", tail="ORDER BY created")]
    assert given == ["opencode", "claude"]


def test_claude_stands_in_and_he_says_so(project, db, claude):  # noqa: F811
    claude({"say": review()})
    told = ultron_brain._instant("t", "manage calc by yourself: look around")
    assert "Claude is planning" in told and "OpenCode can't work now" in told
    run(manage.find(store=db), db)
    assert claude.calls()


def test_a_used_up_limit_hands_the_job_over(project, db, opencode, claude):  # noqa: F811
    opencode({"error": "Free usage exceeded, rate limit"})
    claude({"say": review()})
    job = run(manage.start(project, "Look", db), db)
    assert job["state"] == manage.DONE and claude.calls()
    assert any("Claude goes on with it" in x and "rate limit" in x for x in said())
    assert not any("needs you" in x for x in said())
    first = db.rows("delegations", tail="ORDER BY created")[0]
    assert delegate.state(first)["why"] == "Claude took it over."


def test_an_agent_the_user_named_is_not_replaced(project, db, claude):  # noqa: F811
    with pytest.raises(manage.ManageError, match="OpenCode isn't installed"):
        manage.start(project, "Look", db, "opencode")
    assert not claude.calls()


@pytest.mark.parametrize(
    ("text", "agent"),
    [
        ("switch to claude", "claude"),
        ("use opencode as my main partner", "opencode"),
        ("make Claude your main coding partner", "claude"),
        ("switch to open code for my projects", "opencode"),
        ("who is your main partner", ""),
        ("are you using claude or opencode", ""),
    ],
)
def test_words_to_switch(project, db, text, agent):  # noqa: F811
    tool, args = project_tools.phrase(text)
    assert (tool, args["action"]) == ("manage_project", "partner")
    told = project_tools.run(tool, args, text)["final"]
    assert agents.NAMES[agent or "opencode"] in told.split(".")[0]
    assert agents.partner(db) == (agent or "opencode")


def test_the_model_is_one_opencode_lists(project, db, opencode):  # noqa: F811
    agents._MODELS["ts"] = 0
    agents.set_opencode_model("ollama/qwen3.5:9b", db)
    with pytest.raises(ValueError, match="doesn't list"):
        agents.set_opencode_model("x/y", db)
    opencode({"say": "Added.", "files": {"calc.py": MUL}})
    d = delegate.start(project, "opencode", "build", "Add mul", store=db)
    until(lambda: delegate.settle(d, db))
    args = opencode.calls()[0]["args"]
    assert args[args.index("--model") + 1] == "ollama/qwen3.5:9b"


def test_what_a_run_says():
    events = (
        '{"type":"text","sessionID":"ses_1","part":{"text":"I look."}}\n'
        '{"type":"tool_use","part":{"tool":"shell","state":{"status":"error",'
        '"error":"a rule which prevents you from using this"}}}\n'
        'permission denied\n{"type":"text","part":{"text":"Done."}}\n'
    )
    seen = opencode_executor.parse_events(events)
    assert seen["text"] == "Done." and seen["session_id"] == "ses_1"
    assert seen["denied"] == [{"denied": "shell"}] and not seen["error"]


def test_windows_gets_a_spelling_powershell_runs(monkeypatch):
    monkeypatch.setattr(opencode_executor.os, "name", "nt")
    assert opencode_executor.spellings("npm run test") == [
        "npm.cmd run test", "npm run test",
    ]  # fmt: skip


def test_the_emergency_stop_holds_for_opencode(project, db, opencode):  # noqa: F811
    opencode({"say": "x", "sleep": 60})
    d = delegate.start(project, "opencode", "review", "Look", store=db)
    until(opencode.calls)
    project_tools.stop_everything()
    assert db.get("delegations", d["id"])["outcome"] == delegate.CANCELLED
    policy.set_stopped(False)


def test_finished_work_is_what_gets_reviewed(project, app, db, opencode):  # noqa: F811
    opencode(
        {"say": review(step("Add mul"))},
        {"say": "Added.", "files": {"calc.py": MUL}},
        {"say": review()},
    )
    job = run(manage.start(project, "Multiply", db), db)
    assert manage.unmerged(project["id"], db)["id"] == job["id"]
    project_tools.run("agent_task", {"action": "review_changes"}, "review the changes")
    d = until(lambda: db.rows("delegations", "title LIKE ?", ("Review the fin%",)))[0]
    assert (
        "+def mul" in d["request"]
        and "def mul" in Path(d["workspace"], "calc.py").read_text()
    )
    assert d["base"] == job["result"]["tip"]


def test_the_projects_own_rules_cant_widen_it():
    env = opencode_executor.environment(True, ["pytest"])
    config = opencode_executor.json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert config["agent"]["build"]["permission"] == config["permission"]
    assert config["agent"]["plan"]["permission"]["*"] == "deny"
    assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"


def test_only_the_tasks_own_folder_can_be_changed(tmp_path):
    # OpenCode 2's worktree tools count as changes, and can remove other copies.
    copy = str(tmp_path / "copy")
    env = opencode_executor.environment(True, ["pytest"], copy)
    config = opencode_executor.json.loads(env["OPENCODE_CONFIG_CONTENT"])
    for tool in ("edit", "write", "patch"):
        rule = config["agent"]["build"]["permission"][tool]
        assert next(iter(rule.items())) == ("*", "deny")
        allowed = [folder for folder, effect in rule.items() if effect == "allow"]
        assert allowed and all(
            Path(folder[:-2]) == Path(copy) and folder[-1] == "*" for folder in allowed
        )
    assert {"action": "mcp.use", "resource": "*", "effect": "deny"} in config[
        "policies"
    ]
    assert opencode_executor.limits(False, [], copy)["edit"] == "deny"


def test_going_on_names_the_partner(project, db, opencode):  # noqa: F811
    opencode({"say": "no plan"})
    job = run(manage.start(project, "Look", db), db)
    assert job["state"] == manage.STUCK
    told = project_tools.run("manage_project", {"action": "again"}, "go on")
    told = told["final"] if isinstance(told, dict) else told
    assert "OpenCode looks first why" in told and "{" not in told
