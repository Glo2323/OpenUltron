from pathlib import Path

import pytest

from ultron.projects import policy


def test_defaults_ask_for_what_matters():
    assert policy.mode("commands") == "allow"
    for name in ("files_delete", "dependencies", "publish", "email", "merge"):
        assert policy.mode(name) == "ask"


def test_high_impact_can_never_be_pre_approved():
    with pytest.raises(ValueError):
        policy.set_mode("publish", "allow")
    policy._save({"modes": {"publish": "allow", "desktop": "ask"}})  # edited by hand
    assert policy.mode("publish") == "ask" and policy.mode("desktop") == "allow"


def test_a_switched_off_permission_is_refused():
    policy.set_mode("claude", "deny")
    with pytest.raises(policy.Refused, match="switched off"):
        policy.require("claude")
    policy.set_mode("desktop", "deny")
    assert "switched" in policy.tool_refusal("desktop_click")


def test_a_broken_file_never_means_allow(work):
    policy._file().write_text("{oops")
    assert policy.mode("commands") == "ask"
    assert policy.folders() == []


def test_emergency_stop_persists_and_blocks():
    policy.set_stopped(True, "test")
    with pytest.raises(policy.Refused, match="stopped"):
        policy.require("files_read")
    assert policy.tool_refusal("desktop_click")
    assert not policy.tool_refusal("get_weather")
    policy.set_stopped(False)
    assert policy.require("files_read") == "allow"


@pytest.mark.parametrize("bad", ["/", "/etc", "relative"])
def test_too_broad_folders(bad):
    with pytest.raises(ValueError):
        policy.approve_folder(bad)


def test_home_itself_is_too_broad():
    with pytest.raises(ValueError, match="too broad"):
        policy.approve_folder(Path.home())


def test_a_sibling_with_the_same_start_is_not_approved(work):
    (work.parent / "work-private").mkdir()
    assert not policy.is_approved(work.parent / "work-private")


def test_asking_first_covers_the_older_tools_too():
    policy.set_mode("opencode", "ask")
    assert "agent_task" in policy.tool_refusal("ask_opencode")
    with pytest.raises(ValueError, match="allow or deny"):
        policy.set_mode("desktop", "ask")
