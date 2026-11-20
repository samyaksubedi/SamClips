"""
tests/test_stats_api.py — the Stats page's JSON routes + pause/resume answer on a temp DB.
"""

import pytest
from fastapi.testclient import TestClient

from samclips import config
from samclips.core import db


@pytest.fixture
def client(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """The real app on an empty temp data folder (Telegram off via conftest)."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    from samclips.api.app import create_app

    with TestClient(create_app()) as c:
        yield c
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_stats_routes_answer(client) -> None:  # noqa: ANN001
    """Every GET route answers 200 with the expected shape on an empty DB."""
    assert client.get("/api/stats/summary").json()["clips_made"] == 0
    views = client.get("/api/stats/views?days=7").json()
    assert len(views) == 7 and all(d["views"] == 0 for d in views)
    assert client.get("/api/stats/posts").json() == []
    assert "approval_rate" in client.get("/api/stats/insights").json()
    assert client.get("/api/stats/heal").json() == {}


def test_payout_add_and_delete(client) -> None:  # noqa: ANN001
    """A payout shows in the earnings and can be removed."""
    pid = client.post("/api/stats/payouts", json={"site": "vyro", "amount_usd": 12.5, "note": "test"}).json()["id"]
    e = client.get("/api/stats/earnings").json()
    assert e["paid_usd"] == 12.5 and e["payouts"][0]["note"] == "test"
    assert client.delete(f"/api/stats/payouts/{pid}").json() == {"ok": True}
    assert client.get("/api/stats/earnings").json()["paid_usd"] == 0
    assert client.post("/api/stats/payouts", json={"site": "vyro", "amount_usd": -1}).status_code == 422


def test_pause_resume_routes(client) -> None:  # noqa: ANN001
    """POST /api/control/pause → paused; resume → not."""
    assert client.post("/api/control/pause").json()["paused"]["by"] == "dashboard"
    assert client.post("/api/control/resume").json()["paused"] is None
    assert client.post("/api/control/explode").status_code == 404
