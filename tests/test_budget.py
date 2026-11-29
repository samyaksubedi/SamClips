"""
tests/test_budget.py — render only what the accounts can post (posting/budget.py, PLAN D).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Source
from samclips.services import pipeline
from samclips.services.posting import budget

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def setup(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """One channel, two warming accounts (2/day each → capacity 2, budget 3)."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    with db.session_scope() as s:
        ch = Channel(slug="c", name="C")
        s.add(ch)
        s.flush()
        s.add_all([Account(channel_id=ch.id, platform="tiktok", handle="@t", status="warming"),
                   Account(channel_id=ch.id, platform="youtube", handle="@y", status="warming")])  # fmt: skip
    yield
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _waiting(creator: str | None, n: int, status: str = "pending_review", options: dict | None = None,
             age: timedelta = timedelta(0)) -> int:  # fmt: skip
    """Add a video with `n` clips in Review for `creator`; returns the source id."""
    _waiting.n = getattr(_waiting, "n", 0) + 1  # a fresh link each time (create_source reuses unfinished ones)
    sid = pipeline.create_source(f"v{_waiting.n}.mp4", 1, options or {})
    with db.session_scope() as s:
        s.get(Source, sid).creator_slug = creator
        for i in range(n):
            m = Moment(source_id=sid, start_sec=i * 60, end_sec=i * 60 + 30)
            s.add(m)
            s.flush()
            s.add(Clip(moment_id=m.id, status=status, created_at=(NOW - age).replace(tzinfo=None)))
    return sid


def test_capacity_and_budget(setup) -> None:  # noqa: ANN001
    """A clip goes to every account of the channel → capacity = the fastest account (2), budget 3."""
    assert budget.capacity() == 2 and budget.budget() == 3


def test_no_accounts_means_no_budget(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """Without channels the budget doesn't trim anything (first-run users still get clips)."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    assert budget.room() is None
    assert budget.render_count(8, typed=False, live=False, creator_slug=None) == 8
    db.get_engine().dispose()


def test_render_count_trims_auto_counts_only(setup) -> None:  # noqa: ANN001
    """Room 3: auto count 8 → 3; a typed number stays; a full stock → live 0, normal video still 1."""
    assert budget.render_count(8, typed=False, live=False, creator_slug="speed") == 3
    assert budget.render_count(8, typed=True, live=False, creator_slug="speed") == 8
    _waiting("speed", 3)
    assert budget.room() == 0
    assert budget.render_count(5, typed=False, live=True, creator_slug="speed") == 0
    assert budget.render_count(5, typed=False, live=False, creator_slug="speed") == 1


def test_fair_share_between_creators(setup) -> None:  # noqa: ANN001
    """
    Proven accounts (8/day → budget 12). Speed alone may use the free room; once kai has clips
    waiting too, each gets a share of 6: speed (6 waiting) gets no more, kai still gets 5.
    """
    with db.session_scope() as s:
        s.query(Channel).one().posts_per_day = 8  # the channel allows the proven tier's 8
        for a in s.query(Account).all():
            a.status, a.created_at = "active", (datetime.now(UTC) - timedelta(days=60)).replace(tzinfo=None)
    assert budget.budget() == 12
    _waiting("speed", 6)
    assert budget.room("speed") == 6  # the only creator waiting → all the free room
    _waiting("kai", 1)
    assert budget.room("speed") == 0
    assert budget.room("kai") == 5


def test_stale_review_clips_expire_campaign_ones_last(setup) -> None:  # noqa: ANN001
    """Older than 48 h → expired; a campaign clip stays until its campaign is gone."""
    old_plain = _waiting(None, 1, age=timedelta(hours=50))
    fresh = _waiting(None, 1, age=timedelta(hours=2))
    with db.session_scope() as s:
        camp = Campaign(site="contentrewards", key="k", title="x")
        s.add(camp)
        s.flush()
        cid = camp.id
    old_camp = _waiting("kai", 1, options={"campaign_id": cid}, age=timedelta(hours=100))
    assert budget.expire_stale(NOW) == 1

    def status(sid: int) -> str:
        with db.session_scope() as s:
            return s.query(Clip).join(Moment).filter(Moment.source_id == sid).one().status

    assert (status(old_plain), status(fresh), status(old_camp)) == ("expired", "pending_review", "pending_review")
    with db.session_scope() as s:
        s.get(Campaign, cid).status = "gone"
    assert budget.expire_stale(NOW) == 1 and status(old_camp) == "expired"
