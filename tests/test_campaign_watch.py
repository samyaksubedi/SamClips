"""
tests/test_campaign_watch.py — the three changes of 2026-11-21 (throw-away DB, no network):
    * a pasted video is linked to the creator of the channel that uploaded it
    * creators of JOINED campaigns are watched: one Telegram alert per stream, Record / Skip
    * a Record tap watches the channel for that stream only (switched off when it ends)
    * Gemini Ask is on by default
"""

import json
from datetime import UTC, datetime

import pytest

from samclips import config, paths
from samclips.core import db
from samclips.core.models import Campaign, Creator, LiveChannel, Source
from samclips.services import creators, pipeline
from samclips.services.live import campaign_watch, watcher
from samclips.services.live.platforms import LiveInfo


@pytest.fixture
def temp_db(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """An empty data folder + database for this test only."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _write_meta(source_id: int, **meta) -> None:  # noqa: ANN003
    folder = paths.source_dir(source_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


# ---------------------------------------------------------------- creator from a pasted link


def test_pasted_video_creates_creator_from_its_channel(temp_db, monkeypatch) -> None:  # noqa: ANN001
    """No creator chosen → the uploader 'IShowSpeed' becomes a creator, picture from that channel."""
    pictures = []
    monkeypatch.setattr("samclips.services.avatars.from_channel", lambda slug, url: pictures.append((slug, url)))
    sid = pipeline.create_source("https://www.youtube.com/watch?v=abc", 1)
    _write_meta(sid, channel_name="IShowSpeed", channel_url="https://www.youtube.com/@IShowSpeed")
    assert pipeline.link_creator_from_channel(sid) == "ishowspeed"
    with db.session_scope() as s:
        assert s.get(Source, sid).creator_slug == "ishowspeed"
        assert s.query(Creator).one().name == "IShowSpeed"
    assert pictures == [("ishowspeed", "https://www.youtube.com/@IShowSpeed")]


def test_channel_name_with_extra_words_finds_existing_creator(temp_db, monkeypatch) -> None:  # noqa: ANN001
    """'Kai Cenat Live' → the Kai Cenat we already have (no second creator)."""
    monkeypatch.setattr("samclips.services.avatars.from_channel", lambda slug, url: None)
    creators.ensure("Kai Cenat")
    sid = pipeline.create_source("https://www.youtube.com/watch?v=k", 1)
    _write_meta(sid, channel_name="Kai Cenat Live", channel_url="https://www.youtube.com/@KaiCenatLive")
    assert pipeline.link_creator_from_channel(sid) == "kai-cenat"
    with db.session_scope() as s:
        assert s.query(Creator).count() == 1


def test_chosen_creator_wins_over_the_channel(temp_db) -> None:  # noqa: ANN001
    """A creator picked by hand is never replaced by the uploader."""
    sid = pipeline.create_source("https://www.youtube.com/watch?v=x", 1, {"creator": "Kai Cenat"})
    _write_meta(sid, channel_name="IShowSpeed")
    assert pipeline.link_creator_from_channel(sid) == "kai-cenat"
    with db.session_scope() as s:
        assert s.get(Source, sid).creator_slug == "kai-cenat"


# ---------------------------------------------------------------- channels of a creator


def test_links_in_campaign_rules() -> None:
    """Stream links are read out of rules text; non-channel paths are ignored."""
    text = "Clip https://www.twitch.tv/KaiCenat and https://kick.com/kaicenat/ — not https://www.twitch.tv/videos"
    assert campaign_watch.links_in(text) == ["https://www.twitch.tv/kaicenat", "https://kick.com/kaicenat"]


def test_guesses_from_the_name() -> None:
    assert campaign_watch.guesses("Kai Cenat") == [
        "https://www.twitch.tv/kaicenat",
        "https://kick.com/kaicenat",
        "https://www.youtube.com/@kaicenat",
    ]


def test_channels_known_then_guessed_youtube_checked(temp_db, monkeypatch) -> None:  # noqa: ANN001
    """Known Twitch channel kept, Kick guessed, a YouTube guess with someone else's name dropped."""
    creators.ensure("Kai Cenat")
    monkeypatch.setattr("samclips.services.avatars._youtube_channel", lambda url: ("pic", "Some Other Guy"))
    found = campaign_watch.channels_for("kai-cenat")
    assert found == ["https://www.twitch.tv/kaicenat", "https://kick.com/kaicenat"]
    with db.session_scope() as s:  # saved on the creator (looked up once)
        assert s.query(Creator).one().stream_channels == found


# ---------------------------------------------------------------- the live check + buttons


def _joined_campaign(slug: str, status: str = "open") -> None:
    with db.session_scope() as s:
        s.add(Campaign(site="contentrewards", key=f"k-{slug}-{status}", title=f"{slug} $10K", creator_slug=slug,
                       status=status, joined_at=datetime.now(UTC)))  # fmt: skip


def test_only_joined_running_campaigns_are_watched(temp_db) -> None:  # noqa: ANN001
    creators.ensure("Kai Cenat")
    creators.ensure("IShowSpeed")
    _joined_campaign("ishowspeed", status="gone")  # ended → not watched
    with db.session_scope() as s:  # open but NOT joined → not watched
        s.add(Campaign(site="vyro", key="v1", title="Speed pool", creator_slug="ishowspeed", status="open"))
    _joined_campaign("kai-cenat")
    assert [w[0] for w in campaign_watch.watched()] == ["kai-cenat"]


def test_one_alert_per_stream_then_again_next_stream(temp_db, monkeypatch) -> None:  # noqa: ANN001
    """Live → 1 alert; still live → none; offline → forgotten; live again → a new alert."""
    creators.ensure("Kai Cenat")
    _joined_campaign("kai-cenat")
    with db.session_scope() as s:
        s.query(Creator).one().stream_channels = ["https://www.twitch.tv/kaicenat"]
    alerts = []
    monkeypatch.setattr(campaign_watch, "_alert", lambda ch, *rest: alerts.append(ch.url) or True)
    live = {"on": True}
    info = LiveInfo(title="GTA 6 day 1", stream_urls=["u"], webpage_url="w", video_id="1")
    monkeypatch.setattr("samclips.services.live.platforms.check_live", lambda ch, h=1080: info if live["on"] else None)
    assert campaign_watch.check_once() == 1
    assert campaign_watch.check_once() == 0  # same stream
    live["on"] = False
    campaign_watch.check_once()
    live["on"] = True
    assert campaign_watch.check_once() == 1  # next stream
    assert alerts == ["https://www.twitch.tv/kaicenat"] * 2


def test_record_watches_this_stream_only(temp_db, monkeypatch) -> None:  # noqa: ANN001
    """Record → on the watchlist (once) + live recorder started; the stream ends → switched off."""
    started = []
    monkeypatch.setattr(campaign_watch, "start_live_recorder", lambda: started.append(1))
    monkeypatch.setattr("samclips.core.control.alive", lambda name: False)
    toast = campaign_watch.record("twitch:kaicenat")
    assert "Starting the live recorder" in toast and started == [1]
    with db.session_scope() as s:
        row = s.query(LiveChannel).one()
        assert row.enabled and row.once
        row_id = row.id

    class _Rec:  # just enough of a Recorder for Watcher._finish
        class channel:  # noqa: N801
            handle = "kaicenat"

        folder = temp_db

    act = type("A", (), {"channel_row_id": row_id, "session_id": 0, "recorder": _Rec, "clips_made": 0})()
    monkeypatch.setattr(watcher, "notify", lambda *a, **k: True)
    watcher.Watcher()._finish(act, stream_ended=True)
    with db.session_scope() as s:
        row = s.get(LiveChannel, row_id)
        assert not row.enabled and row.once is None


def test_record_keeps_a_channel_you_watch_for_good(temp_db, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(campaign_watch, "start_live_recorder", lambda: None)
    monkeypatch.setattr("samclips.core.control.alive", lambda name: True)
    watcher.add_channel("https://www.twitch.tv/kaicenat", creator="kai-cenat")
    assert campaign_watch.record("twitch:kaicenat") == "Recording starts within ~3 min"
    with db.session_scope() as s:
        row = s.query(LiveChannel).one()
        assert row.enabled and not row.once and row.creator == "kai-cenat"


def test_skip_marks_the_stream(temp_db) -> None:  # noqa: ANN001
    campaign_watch.skip("kick:kaicenat")
    state = json.loads((temp_db / "campaign_watch.json").read_text(encoding="utf-8"))
    assert state["https://kick.com/kaicenat"]["skipped"] is True


def test_gemini_ask_is_on_by_default(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.delenv("SAMCLIPS_GEMINI_ASK", raising=False)
    assert config.Settings(_env_file=None).gemini_ask is True


# ---------------------------------------------------------------- creators you clipped + switches


def test_clipped_creator_is_watched_and_can_be_switched_off(temp_db) -> None:  # noqa: ANN001
    """Speed has no campaign, but we clipped his video → alerts on by default; off → not watched."""
    pipeline.create_source("https://www.youtube.com/watch?v=s", 1, {"creator": "IShowSpeed"})
    rows = campaign_watch.candidates()
    assert [(r["slug"], r["reason"], r["on"]) for r in rows] == [("ishowspeed", campaign_watch.CLIPPED_BEFORE, True)]
    assert campaign_watch.set_alerts("ishowspeed", False)
    assert campaign_watch.watched() == []
    assert campaign_watch.candidates()[0]["on"] is False  # still listed in /alerts, just off
    assert not campaign_watch.set_alerts("nobody", True)


def test_joined_campaign_creators_come_first(temp_db) -> None:  # noqa: ANN001
    pipeline.create_source("https://www.youtube.com/watch?v=s", 1, {"creator": "IShowSpeed"})
    creators.ensure("Kai Cenat")
    _joined_campaign("kai-cenat")
    assert [r["slug"] for r in campaign_watch.candidates()] == ["kai-cenat", "ishowspeed"]


def test_alerts_screen_buttons_flip_the_state(temp_db) -> None:  # noqa: ANN001
    from samclips.services.notify import commands

    pipeline.create_source("https://www.youtube.com/watch?v=s", 1, {"creator": "IShowSpeed"})
    text, buttons = commands.alerts_screen()
    assert "Live alerts" in text and "IShowSpeed" in text
    assert buttons[0][0]["callback_data"] == "wt:ishowspeed:0"  # on now → a tap turns it off
    campaign_watch.set_alerts("ishowspeed", False)
    assert commands.alerts_screen()[1][0][0]["callback_data"] == "wt:ishowspeed:1"
    assert buttons[-1][0]["callback_data"] == "st:i:campaign_watch_sec"


# ---------------------------------------------------------------- clip a link from Telegram


def test_link_message_is_clipped(monkeypatch) -> None:  # noqa: ANN001
    """A pasted link (or /clip <link> 5) queues the video; plain chat doesn't."""
    from samclips.services.notify import commands

    queued = []
    monkeypatch.setattr(
        "samclips.services.pipeline.queue_source", lambda url, n, opts: queued.append((url, n)) or (7, 1)
    )
    monkeypatch.setattr("samclips.core.control.alive", lambda name: True)
    reply = commands.answer("check this https://youtu.be/abc123")
    assert "Clipping video #7" in reply.text
    commands.answer("/clip https://www.youtube.com/watch?v=xyz 5")
    assert queued == [("https://youtu.be/abc123", None), ("https://www.youtube.com/watch?v=xyz", 5)]
    assert "Send me a video link" in commands.answer("/clip").text
