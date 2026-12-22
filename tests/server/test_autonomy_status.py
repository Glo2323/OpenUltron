from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.autonomy import progress_reporter  # noqa: E402
from ultron.autonomy.task_manager import TaskManager  # noqa: E402
from ultron.autonomy.task_memory import TaskMemory  # noqa: E402
from ultron.server import self_dev, ultron_brain  # noqa: E402


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(ultron_brain.ultron_router)
    return TestClient(app, base_url="http://127.0.0.1")


def test_autonomy_route_reads_the_authoritative_status_snapshot(monkeypatch):
    seen = []
    snapshot = {
        "state": "RUNNING",
        "message": "Project is running on task one.",
        "project": {"id": "prj_test", "objective": "A harmless test"},
        "tasks": [
            {
                "key": "one",
                "state": "RUNNING",
                "dependencies": [],
                "result": "",
            }
        ],
    }

    def read_snapshot(project_id=None, *, detailed=True):
        seen.append((project_id, detailed))
        return snapshot

    monkeypatch.setattr(progress_reporter, "live_status_snapshot", read_snapshot)

    response = _client().get("/v1/ultron/autonomy?project_id=prj_test")

    assert response.status_code == 200
    assert response.json() == snapshot
    assert seen == [("prj_test", True)]


def test_stats_exposes_persisted_autonomy_separately_from_voice_activity(monkeypatch):
    autonomy = {
        "state": "QUEUED",
        "message": "One task is queued; no active worker is confirmed.",
        "project": {"id": "prj_test", "objective": "A harmless test"},
        "worker_active": False,
    }
    monkeypatch.setattr(ultron_brain, "machine_stats", lambda: {})
    monkeypatch.setattr(self_dev, "board", lambda: {})
    monkeypatch.setattr(self_dev, "activity", lambda: "")
    monkeypatch.setattr(ultron_brain, "recent_actions", lambda limit: [])
    monkeypatch.setattr(
        progress_reporter,
        "live_status_snapshot",
        lambda project_id=None, *, detailed=True: autonomy,
    )

    response = _client().get("/v1/ultron/stats")

    assert response.status_code == 200
    assert response.json()["autonomy"] == autonomy
    assert response.json()["activity"] == ""


def test_unavailable_autonomy_store_is_unknown_in_api_hud_and_conversation(
    monkeypatch,
):
    def unavailable(*_args, **_kwargs):
        raise OSError("database unavailable")

    monkeypatch.setattr(progress_reporter, "live_status_snapshot", unavailable)
    monkeypatch.setattr(ultron_brain, "machine_stats", lambda: {})
    monkeypatch.setattr(self_dev, "board", lambda: {})
    monkeypatch.setattr(self_dev, "activity", lambda: "")
    monkeypatch.setattr(ultron_brain, "recent_actions", lambda limit: [])

    stats = _client().get("/v1/ultron/stats").json()["autonomy"]
    detailed = _client().get("/v1/ultron/autonomy").json()
    awareness = ultron_brain._self_awareness()

    assert stats["state"] == "UNKNOWN"
    assert detailed["state"] == "UNKNOWN"
    assert "UNKNOWN" in stats["message"]
    assert "UNKNOWN" in awareness


def test_api_hud_and_conversation_share_one_persisted_project_snapshot(
    tmp_path, monkeypatch
):
    memory = TaskMemory(tmp_path / "autonomy.db")
    try:
        project = TaskManager(memory).create_project(
            {
                "schema_version": 1,
                "objective": "A harmless status consistency check.",
                "workspace": str(tmp_path),
                "model": "ollama/qwen3:4b",
                "max_opencode_calls": 1,
                "max_runtime_seconds": 300,
                "tasks": [
                    {
                        "key": "one",
                        "title": "Wait in queue",
                        "prompt": "Do harmless work.",
                        "verification": [["python", "-c", "pass"]],
                    }
                ],
            }
        )
        memory.authorize_project(project.id)
        monkeypatch.setattr(progress_reporter, "_STATUS_MEMORY", memory)
        monkeypatch.setattr(ultron_brain, "machine_stats", lambda: {})
        monkeypatch.setattr(self_dev, "board", lambda: {})
        monkeypatch.setattr(self_dev, "activity", lambda: "")
        monkeypatch.setattr(ultron_brain, "recent_actions", lambda limit: [])

        detailed = _client().get(f"/v1/ultron/autonomy?project_id={project.id}").json()
        hud = _client().get("/v1/ultron/stats").json()["autonomy"]
        awareness = ultron_brain._self_awareness()

        assert detailed["state"] == hud["state"] == "QUEUED"
        assert detailed["message"] == hud["message"]
        assert detailed["message"] in awareness
    finally:
        memory.close()
