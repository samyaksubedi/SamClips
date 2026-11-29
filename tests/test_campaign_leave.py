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


def test_campaign_at_clip_limit_still_posts(temp_db) -> None:  # noqa: ANN001
    """A full campaign's posts still go out (socials only — the submit step skips them); never held."""
    from samclips.services.posting import publisher

    now = datetime.now(UTC)
    with db.session_scope() as s:
        held = Campaign(site="contentrewards", key="k-held", title="Dylan", url="u1", status="open", score=80,
                        joined_at=now, first_seen=now, last_seen=now, submit_limit_at=now)  # fmt: skip
        free = Campaign(site="contentrewards", key="k-free", title="Ben", url="u2", status="open", score=80,
                        joined_at=now, first_seen=now, last_seen=now)  # fmt: skip
        ch = Channel(slug="c", name="C")
        s.add_all([held, free, ch])
        s.flush()
        acc = Account(channel_id=ch.id, platform="youtube", handle="@c", status="active")
        src = Source(url="x", kind="local")
        s.add_all([acc, src])
        s.flush()
        m = Moment(source_id=src.id, start_sec=0, end_sec=30, hook="h", score=90)
        s.add(m)
        s.flush()
        clip = Clip(moment_id=m.id, status="approved", file_path="a.mp4")
        s.add(clip)
        s.flush()
        past = datetime.now(UTC).replace(tzinfo=None)  # due now, not long overdue
        s.add_all([Post(clip_id=clip.id, account_id=acc.id, platform="youtube", campaign_id=held.id,
                        status="scheduled", scheduled_at=past),
                   Post(clip_id=clip.id, account_id=acc.id, platform="youtube", campaign_id=free.id,
                        status="scheduled", scheduled_at=past)])  # fmt: skip
        held_id = held.id
    assert publisher.queue_due() == 2
    with db.session_scope() as s:
        assert s.query(Post).filter(Post.campaign_id == held_id).one().status == "posting"  # not held



def test_long_overdue_posts_are_respaced_not_burst(temp_db) -> None:  # noqa: ANN001
    """After a pause / downtime, overdue posts get new slots (a safe gap apart) instead of all going out at once."""
    from samclips.services.posting import limits, publisher

    with db.session_scope() as s:
        ch = Channel(slug="c", name="C", min_gap_min=10, posts_per_day=500, audience="always")
        s.add(ch)
        s.flush()
        acc = Account(channel_id=ch.id, platform="tiktok", handle="@c", status="active")
        src = Source(url="x", kind="local")
        s.add_all([acc, src])
        s.flush()
        m = Moment(source_id=src.id, start_sec=0, end_sec=30, hook="h", score=90)
        s.add(m)
        s.flush()
        clip = Clip(moment_id=m.id, status="approved", file_path="a.mp4")
        s.add(clip)
        s.flush()
        old = datetime(2026, 1, 1)
        for i in range(4):
            s.add(Post(clip_id=clip.id, account_id=acc.id, platform="tiktok", status="scheduled",
                       scheduled_at=old.replace(minute=i * 12)))  # fmt: skip
    assert publisher.queue_due() == 0  # nothing fires right now …
    with db.session_scope() as s:
        times = sorted(p.scheduled_at for p in s.query(Post).all())
    assert all(t > datetime.now(UTC).replace(tzinfo=None) for t in times)  # … all moved to the future
    gaps = [(b - a).total_seconds() / 60 for a, b in zip(times, times[1:], strict=False)]
    # A new account is warming: the channel's "10 min" is overridden by the safe 4 h gap
    assert all(g >= limits.TIERS["warming"][1] for g in gaps), gaps


def test_check_repairs_stuck_and_orphan_posts(temp_db) -> None:  # noqa: ANN001
    """`samclips check --fix`: a post left 'posting' goes back to the schedule (marked as cut off),
    a scheduled post of a rejected clip is cancelled."""
    from samclips.services import integrity

    with db.session_scope() as s:
        ch = Channel(slug="c", name="C", min_gap_min=10, posts_per_day=500, audience="always")
        s.add(ch)
        s.flush()
        acc = Account(channel_id=ch.id, platform="tiktok", handle="@c", status="active")
        src = Source(url="x", kind="local", status="done")
        s.add_all([acc, src])
        s.flush()
        m = Moment(source_id=src.id, start_sec=0, end_sec=30, hook="h", score=90)
        s.add(m)
        s.flush()
        ok = Clip(moment_id=m.id, status="approved", file_path="a.mp4")
        bad = Clip(moment_id=m.id, status="rejected", file_path="b.mp4")
        s.add_all([ok, bad])
        s.flush()
        stuck = Post(clip_id=ok.id, account_id=acc.id, platform="tiktok", status="posting",
                     scheduled_at=datetime.now(UTC))  # fmt: skip
        orphan = Post(clip_id=bad.id, account_id=acc.id, platform="tiktok", status="scheduled",
                      scheduled_at=datetime.now(UTC))  # fmt: skip
        s.add_all([stuck, orphan])
        s.flush()
        stuck_id, orphan_id = stuck.id, orphan.id
    found = integrity.check(fix=True)
    assert {f["what"].split(" →")[0] for f in found} >= {
        "posts stuck 'posting' / 'rescheduling' with no job", "scheduled posts of clips that aren't approved"
    }
    with db.session_scope() as s:
        p = s.get(Post, stuck_id)
        assert p.status == "scheduled" and p.attempt_at is not None  # re-post only after checking it's not live
        assert s.get(Post, orphan_id).status == "cancelled"
    assert integrity.check(fix=False) == []  # consistent afterwards
