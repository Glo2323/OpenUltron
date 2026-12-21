from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ultron.autonomy import progress_reporter  # noqa: E402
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
