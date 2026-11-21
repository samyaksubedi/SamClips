"""
tests/test_campaign_leave.py — 🚪 Leave: the campaign is hidden for good and nothing more is made or
posted for it; posts already live stay. Throw-away DB, no browser / Telegram.
"""

from datetime import UTC, datetime

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel, Clip, Job, Moment, Post, Source
from samclips.services import pipeline
from samclips.services.scout import brief, service


@pytest.fixture
def temp_db(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_forget_cleans_up_and_hides(temp_db) -> None:  # noqa: ANN001
    now = datetime.now(UTC)
    with db.session_scope() as s:
        camp = Campaign(site="contentrewards", key="k1", title="Ben x Puffco", url="https://x/c/1", status="open",
                        score=80, joined_at=now, first_seen=now, last_seen=now)  # fmt: skip
        s.add(camp)
        ch = Channel(slug="clipped-in-vice", name="C")
        s.add(ch)
        s.flush()
        acc = Account(channel_id=ch.id, platform="youtube", handle="@c", status="active")
        s.add(acc)
        queued = Source(url="q", kind="local", status="queued")
        done = Source(url="d", kind="local", status="done")
        s.add_all([queued, done])
        s.flush()
        cid, qid, did, acc_id = camp.id, queued.id, done.id, acc.id
        s.add(Job(type="process_source", payload={"source_id": qid}, status="queued"))
        m = Moment(source_id=did, start_sec=0, end_sec=30, hook="h", score=70)
        s.add(m)
        s.flush()
        waiting = Clip(moment_id=m.id, status="pending_review", file_path="a.mp4")
        live = Clip(moment_id=m.id, status="approved", file_path="b.mp4")
        sched = Clip(moment_id=m.id, status="approved", file_path="c.mp4")
        s.add_all([waiting, live, sched])
        s.flush()
        s.add(Post(clip_id=live.id, account_id=acc_id, platform="youtube", campaign_id=cid, status="posted",
                   scheduled_at=now))  # fmt: skip
        s.add(Post(clip_id=sched.id, account_id=acc_id, platform="youtube", campaign_id=cid, status="scheduled",
                   scheduled_at=now))  # fmt: skip
        ids = (waiting.id, live.id, sched.id)
    for sid in (qid, did):
        pipeline.save_options(sid, {"campaign_id": cid})

    done_counts = brief._forget(cid)

    assert done_counts == {"posts": 1, "videos": 1, "clips": 2}
    with db.session_scope() as s:
        c = s.get(Campaign, cid)
        assert c.joined_at is None and c.left_at is not None
        assert s.get(Source, qid).status == "skipped"
        assert [s.get(Clip, i).status for i in ids] == ["skipped", "approved", "skipped"]  # live one untouched
        statuses = sorted(p.status for p in s.query(Post).all())
        assert statuses == ["cancelled", "posted"]
        assert s.query(Job).one().status == "failed"
    assert service.top(50) == []  # gone from Discover for good
