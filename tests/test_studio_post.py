"""
tests/test_studio_post.py — Studio export → normal clip → the shared queue (studio/post.py, PLAN I).
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from samclips import config
from samclips.core import db
from samclips.core.ffmpeg import run_ffmpeg
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Post, Source
from samclips.services.pipeline import load_options
from samclips.services.studio import post
from samclips.services.studio.schemas import Project


@pytest.fixture
def setup(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Temp DB: channel with TikTok + YouTube, a joined campaign with rules, and a 2-s exported mp4."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    old = datetime.now(UTC) - timedelta(days=40)
    with db.session_scope() as s:
        ch = Channel(slug="c", name="C")
        s.add(ch)
        s.flush()
        s.add_all([Account(channel_id=ch.id, platform="tiktok", handle="@t", status="active", created_at=old),
                   Account(channel_id=ch.id, platform="youtube", handle="@y", status="active", created_at=old)])  # noqa: E501
        camp = Campaign(site="contentrewards", key="k", title="Speed clips", joined_at=datetime.now(UTC),
                        brief={"required_tags": ["#speed", "@ishowspeed"], "disclosure": "#ad"})  # fmt: skip
        s.add(camp)
        s.flush()
        ids = {"channel": ch.id, "campaign": camp.id}
    video = tmp_path / "export.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=108x192:d=2", "-f", "lavfi", "-i", "anullsrc", "-shortest",
                "-c:v", "libx264", "-c:a", "aac", str(video)])  # fmt: skip
    yield {**ids, "video": video}
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_export_becomes_a_scheduled_studio_clip(setup) -> None:  # noqa: ANN001
    """Approved clip + TikTok post only (YouTube unticked), origin studio, campaign rules applied, file copied."""
    project = Project(id="p1", name="Speed jumps")
    out = post.add_to_queue(
        project, str(setup["video"]), channel_id=setup["channel"], platforms=["tiktok"],
        new_creator="IShowSpeed", campaign_id=setup["campaign"],
        title="Speed jumps the fence", caption="He actually did it", hashtags=["#gta6"],
    )  # fmt: skip
    assert out["status"] == "approved" and [p["platform"] for p in out["posts"]] == ["tiktok"]
    with db.session_scope() as s:
        clip = s.get(Clip, out["clip_id"])
        m = s.get(Moment, clip.moment_id)
        src = s.get(Source, m.source_id)
        p = s.query(Post).one()
        assert clip.status == "approved" and Path(clip.file_path).is_file()
        assert Path(clip.file_path) != setup["video"]  # a copy inside SamClips' clips folder
        assert src.kind == "studio" and src.creator_slug and p.origin == "studio"
        assert p.campaign_id == setup["campaign"]
        # Campaign rules: required tag first, @mention + #ad in the caption (the @mention already names
        # the creator, so the name isn't added a second time)
        assert m.hashtags[0] == "speed" and m.caption == "He actually did it @ishowspeed #ad"
        src_id = src.id
    assert load_options(src_id)["origin"] == "studio"


def test_review_first_keeps_it_out_of_the_queue(setup, monkeypatch) -> None:  # noqa: ANN001
    """'Send to Review first' → pending_review, no posts, a preview is sent."""
    sent = []
    monkeypatch.setattr("samclips.services.notify.review_bot.send_preview_async", lambda cid: sent.append(cid))
    out = post.add_to_queue(Project(id="p2", name="x"), str(setup["video"]), channel_id=None, review_first=True)
    assert out["status"] == "pending_review" and not out["posts"] and sent == [out["clip_id"]]
    with db.session_scope() as s:
        assert s.query(Post).count() == 0


def test_missing_export_or_channel_is_refused(setup) -> None:  # noqa: ANN001
    """No file → error; posting without a channel (and not to Review) → error."""
    with pytest.raises(ValueError):
        post.add_to_queue(Project(id="p3"), "nope.mp4", channel_id=setup["channel"])
    with pytest.raises(ValueError):
        post.add_to_queue(Project(id="p3"), str(setup["video"]), channel_id=None)


def test_options_list_channels_campaigns(setup) -> None:  # noqa: ANN001
    """The Post panel gets the channel's platforms and the joined campaign."""
    o = post.options()
    assert o["channels"][0]["platforms"] == ["tiktok", "youtube"]
    assert [c["title"] for c in o["campaigns"]] == ["Speed clips"]
