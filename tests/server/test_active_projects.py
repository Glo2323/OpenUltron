from __future__ import annotations

import os

import psutil
import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.autonomy import active_projects, progress_reporter  # noqa: E402
from ultron.autonomy.task_manager import TaskManager  # noqa: E402
from ultron.autonomy.task_memory import TaskMemory  # noqa: E402
from ultron.server import (  # noqa: E402
    assistant_tools,
    opencode_bridge,
    self_dev,
    ultron_brain,
)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def _plan(workspace):
    return {
        "schema_version": 1,
        "objective": "Verify unified active-project status.",
        "workspace": str(workspace),
        "model": "ollama/qwen3:4b",
        "max_opencode_calls": 1,
        "max_runtime_seconds": 300,
        "tasks": [
            {
                "key": "one",
                "title": "Wait for a worker",
                "milestone": "Foundation",
                "prompt": "Do harmless work.",
                "verification": [["python", "-c", "pass"]],
            }
        ],
    }


def _idle_status():
    return {
        "state": "IDLE",
        "project": None,
        "message": "No autonomy project is stored.",
        "worker_active": False,
        "worker_alive": False,
        "worker_pid": None,
        "counts": {},
        "milestones": [],
        "tasks": [],
        "events": [],
    }


def _route(text):
    for pat, act in ultron_brain._INSTANT:
        if (m := pat.fullmatch(text)) and (out := act(m)) is not None:
            return out
    return None


def test_active_projects_aggregates_verified_sources_with_timestamps(monkeypatch):
    pid = os.getpid()
    started = psutil.Process().create_time()
    autonomy = {
        "state": "RUNNING",
        "project": {"id": "prj_test", "objective": "Harmless autonomy project"},
        "message": "Project prj_test is RUNNING on one: Wait.",
        "worker_active": True,
        "worker_alive": True,
        "worker_pid": pid,
        "worker_started_at_utc": "2026-01-01T00:00:00+00:00",
        "worker_heartbeat_at_utc": "2026-01-01T00:00:10+00:00",
        "last_event_at_utc": "2026-01-01T00:00:05+00:00",
        "active_task": {"key": "one", "title": "Wait"},
    }
    monkeypatch.setattr(
        progress_reporter,
        "live_status_snapshot",
        lambda project_id=None, *, detailed=True: autonomy,
    )
    monkeypatch.setattr(
        self_dev,
        "active_project",
        lambda: {
            "source": "self_dev",
            "id": "self-dev-1",
            "title": "A harmless self-dev change",
            "state": "RUNNING",
            "worker_active": True,
            "worker_alive": True,
            "worker_pid": pid,
            "worker_started_at": started,
            "last_event_at": 1767225600.0,
            "message": "Self-dev project is RUNNING with a live worker.",
        },
    )
    monkeypatch.setattr(
        opencode_bridge,
        "active_work_items",
        lambda: [
            {
                "source": "opencode_bridge",
                "id": "session-1",
                "title": "OpenCode workflow (build)",
                "state": "RUNNING",
                "worker_active": True,
                "worker_alive": True,
                "worker_pid": pid,
                "worker_started_at": started,
                "last_event_at": 1767225600.0,
                "message": "OpenCode workflow is RUNNING with a live worker.",
            }
        ],
    )

    items = active_projects.active_projects_snapshot()

    assert {item["source"] for item in items} == {
        "autonomy",
        "self_dev",
        "opencode_bridge",
    }
    for item in items:
        assert item["state"] == "RUNNING"
        assert item["worker_alive"] is True
        assert item["worker_active"] is True
        assert item["worker_pid"] == pid
        assert item["last_event_at_utc"]
        assert item["last_event_at_local"]
    context = active_projects.active_projects_context(items)
    assert "RUNNING" in context
    assert f"worker PID {pid} alive" in context


def test_running_label_without_a_verified_worker_is_never_reported_running(
    monkeypatch,
):
    autonomy = {
        "state": "RUNNING",
        "project": {"id": "prj_stale", "objective": "Stale project"},
        "message": "Project prj_stale is RUNNING on one.",
        "worker_active": False,
        "worker_alive": False,
        "worker_pid": 999999,
    }
    monkeypatch.setattr(
        progress_reporter,
        "live_status_snapshot",
        lambda project_id=None, *, detailed=True: autonomy,
    )
    monkeypatch.setattr(self_dev, "active_project", lambda: None)
    monkeypatch.setattr(opencode_bridge, "active_work_items", lambda: [])

    items = active_projects.active_projects_snapshot()

    assert len(items) == 1
    assert items[0]["state"] == "UNKNOWN"
    assert items[0]["worker_alive"] is False
    assert "no live worker process" in items[0]["message"]


def test_stats_and_autonomy_overview_expose_unified_active_projects(
    tmp_path, monkeypatch
):
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        manager = TaskManager(memory)
        project = manager.create_project(_plan(tmp_path))
        manager.authorize_project(project.id)
        monkeypatch.setattr(progress_reporter, "_STATUS_MEMORY", memory)
        monkeypatch.setattr(ultron_brain, "machine_stats", lambda: {})
        monkeypatch.setattr(self_dev, "board", lambda: {})
        monkeypatch.setattr(self_dev, "activity", lambda: "")
        monkeypatch.setattr(self_dev, "active_project", lambda: None)
        monkeypatch.setattr(opencode_bridge, "active_work_items", lambda: [])
        monkeypatch.setattr(ultron_brain, "recent_actions", lambda limit: [])

        stats = _client().get("/v1/ultron/stats").json()
        overview = _client().get("/v1/ultron/autonomy").json()
        detail = _client().get(f"/v1/ultron/autonomy?project_id={project.id}").json()
        active = _client().get("/v1/ultron/active-projects").json()

        assert stats["autonomy"]["state"] == "QUEUED"
        assert stats["active_projects"][0]["source"] == "autonomy"
        assert stats["active_projects"][0]["state"] == "QUEUED"
        assert stats["active_projects"][0]["id"] == project.id
        assert overview["state"] == "QUEUED"
        assert overview["active_projects"][0]["state"] == "QUEUED"
        assert "active_projects" not in detail
        assert detail["state"] == "QUEUED"
        assert active["active_projects"] == stats["active_projects"]
        assert "queued task" in ultron_brain._self_awareness()
        route_answer = _route("what are you working on?")
        assert route_answer == stats["active_projects"][0]["message"]
        assert "queued task" in route_answer
    finally:
        memory.close()


def test_conversation_uses_unified_status_for_self_dev_and_bridge(monkeypatch):
    monkeypatch.setattr(
        progress_reporter,
        "live_status_snapshot",
        lambda project_id=None, *, detailed=True: _idle_status(),
    )
    monkeypatch.setattr(
        self_dev,
        "active_project",
        lambda: {
            "source": "self_dev",
            "id": "self-dev-2",
            "title": "HUD change",
            "state": "RUNNING",
            "worker_active": True,
            "worker_alive": True,
            "worker_pid": 1234,
            "worker_started_at": 1767225600.0,
            "last_event_at": 1767225600.0,
            "message": "Self-dev project self-dev-2 is RUNNING with a live worker.",
        },
    )
    monkeypatch.setattr(opencode_bridge, "active_work_items", lambda: [])

    answer = _route("what are you working on?")
    assert "Self-dev project self-dev-2 is RUNNING" in answer
    assert "PID 1234" in ultron_brain._self_awareness()


def _fake_stream(text: str):
    def stream(*_args, **_kwargs):
        yield text
        return {"content": text}

    return stream


@pytest.fixture
def reply_env(monkeypatch):
    monkeypatch.setattr(ultron_brain, "_instant", lambda *a, **k: None)
    monkeypatch.setattr(ultron_brain, "_prefetch", lambda *a, **k: None)
    monkeypatch.setattr(
        ultron_brain, "_run_tool", lambda conv, name, args, said="": "ok"
    )
    monkeypatch.setattr(assistant_tools, "memory_facts", lambda: [])
    monkeypatch.setattr(
        progress_reporter,
        "live_status_snapshot",
        lambda project_id=None, *, detailed=True: _idle_status(),
    )
    monkeypatch.setattr(self_dev, "active_project", lambda: None)
    monkeypatch.setattr(opencode_bridge, "active_work_items", lambda: [])
    ultron_brain._DRAFTS.clear()
    ultron_brain._FINAL.clear()
    return ultron_brain


def test_false_working_claim_is_replaced_when_no_live_worker_exists(
    reply_env, monkeypatch
):
    monkeypatch.setattr(
        reply_env,
        "_chat_stream",
        _fake_stream("Yes, I'm working on the project right now."),
    )
    messages = [{"role": "user", "content": "Are you working on the project?"}]
    output = "".join(
        item
        for item in reply_env.reply_events("claim-test", messages)
        if isinstance(item, str)
    )
    assert "I'm working on the project" not in output
    assert "not working on an active project" in output
    assert "no project worker is verifiably running" in output


def test_truthful_working_claim_is_kept_when_a_verified_worker_is_live(
    reply_env, monkeypatch
):
    live = {
        "source": "autonomy",
        "id": "prj_live",
        "title": "Harmless project",
        "state": "RUNNING",
        "worker_active": True,
        "worker_alive": True,
        "worker_pid": 4242,
        "worker_started_at_utc": "2026-01-01T00:00:00+00:00",
        "worker_started_at_local": "2026-01-01T00:00:00+00:00",
        "worker_heartbeat_at_utc": None,
        "worker_heartbeat_at_local": None,
        "last_event_at_utc": None,
        "last_event_at_local": None,
        "active_task": None,
        "message": "Project prj_live is RUNNING with a live worker.",
    }
    monkeypatch.setattr(
        active_projects,
        "active_projects_snapshot",
        lambda autonomy=None: [live],
    )
    monkeypatch.setattr(
        reply_env,
        "_chat_stream",
        _fake_stream("Yes, I'm working on the project right now."),
    )
    messages = [{"role": "user", "content": "Are you working on the project?"}]
    output = "".join(
        item
        for item in reply_env.reply_events("claim-live", messages)
        if isinstance(item, str)
    )
    assert "I'm working on the project" in output
    assert "not working on an active project" not in output


def test_negated_work_statement_is_not_rewritten(reply_env, monkeypatch):
    text = "No project is running right now."
    monkeypatch.setattr(reply_env, "_chat_stream", _fake_stream(text))
    messages = [{"role": "user", "content": "What is the project status?"}]
    output = "".join(
        item
        for item in reply_env.reply_events("claim-negated", messages)
        if isinstance(item, str)
    )
    assert output.strip() == text
