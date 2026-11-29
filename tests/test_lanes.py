"""
tests/test_lanes.py — clipping / posting / background lanes (core/lanes.py, core/jobs.py, PLAN A).
"""

import pytest

from samclips import config
from samclips.core import db, jobs, lanes
from samclips.core.models import Job, Source
from samclips.services import pipeline


@pytest.fixture
def temp(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Throw-away data folder + DB; fair-turn memory cleared."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    monkeypatch.setattr(jobs, "_last_turn", {})
    db.init_db()
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_every_job_type_has_a_lane() -> None:
    """Clipping / posting types map to their lane; anything else is background work."""
    assert lanes.lane_of("process_source") == "clipping"
    assert lanes.lane_of("publish_post") == "posting" and lanes.lane_of("submit_post") == "posting"
    assert lanes.lane_of("scout_campaigns") == "background" and lanes.lane_of("something_new") == "background"
    only, exclude = lanes.types_for("background")
    assert only is None and "process_source" in exclude and "publish_post" in exclude
    assert lanes.runs_periodic("background") and not lanes.runs_periodic("clipping")
    with pytest.raises(ValueError):
        lanes.types_for("nope")


def test_lanes_only_take_their_own_jobs(temp) -> None:  # noqa: ANN001
    """A render job, a post and a scan queued → each lane claims exactly its own."""
    for t in ("process_source", "publish_post", "scout_campaigns"):
        jobs.enqueue(t, {})
    got = {}
    for lane in ("posting", "clipping", "background"):
        only, exclude = lanes.types_for(lane)
        got[lane] = jobs._claim_next_job(only, exclude, lane=lane).type
    assert got == {"posting": "publish_post", "clipping": "process_source", "background": "scout_campaigns"}
    assert jobs._claim_next_job(lane="all") is None  # nothing left


def test_claim_is_atomic(temp) -> None:  # noqa: ANN001
    """A job another process already took is never handed out twice."""
    jid = jobs.enqueue("publish_post", {})
    first = jobs._claim_next_job(("publish_post",))
    assert first.id == jid and first.status == "running" and first.attempts == 1
    assert jobs._claim_next_job(("publish_post",)) is None


def test_clipping_takes_turns_between_campaigns(temp) -> None:  # noqa: ANN001
    """Three videos of campaign A queued before one of B → A, B, A, A (B doesn't wait for all of A)."""
    ids = {}
    for name, camp in (("a1", 1), ("a2", 1), ("a3", 1), ("b1", 2)):
        sid = pipeline.create_source(f"{name}.mp4", 1, {"campaign_id": camp})
        ids[jobs.enqueue("process_source", {"source_id": sid}, priority=10)] = name
    order = []
    for _ in range(4):
        job = jobs._claim_next_job(("process_source",), lane="clipping")
        order.append(ids[job.id])
    assert order == ["a1", "b1", "a2", "a3"]


def test_requeue_only_touches_its_own_lane(temp) -> None:  # noqa: ANN001
    """A restarting clipping lane re-queues its cut-off render, not the post another lane is running."""
    render = jobs.enqueue("process_source", {})
    post = jobs.enqueue("publish_post", {})
    with db.session_scope() as s:
        for j in s.query(Job).all():
            j.status = "running"
    assert jobs.requeue_interrupted("clipping") == 1
    with db.session_scope() as s:
        assert s.get(Job, render).status == "queued" and s.get(Job, post).status == "running"


def test_paused_lane_only_finishes_follow_ups(temp, monkeypatch) -> None:  # noqa: ANN001
    """Paused: the posting lane still submits a live post; the clipping lane takes nothing."""
    from samclips.core import control

    jobs.enqueue("process_source", {})
    jobs.enqueue("submit_post", {"post_id": 1})
    ran: list[str] = []
    monkeypatch.setattr(jobs, "run_job", lambda job: ran.append(job.type))
    monkeypatch.setattr(control, "is_paused", lambda: True)
    jobs.run_worker(once=True, lane="clipping")
    jobs.run_worker(once=True, lane="posting")
    assert ran == ["submit_post"]
    with db.session_scope() as s:
        assert s.query(Source).count() == 0  # (no source rows were needed for this)
