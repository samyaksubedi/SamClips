"""Campaign rules → post text: what the code enforces whatever the AI wrote (no AI calls)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from samclips.services.posting import submitter
from samclips.services.scout import campaign_clips
from samclips.services.scout.brief import disclosure_kind


def _pick(caption="Speed loses it", hashtags=("ishowspeed", "funny", "gaming", "viral"), title="Speed rage"):  # noqa: ANN001, ANN202
    """A stand-in for a MomentPick / Moment (only the posting-text fields matter)."""
    return SimpleNamespace(caption=caption, hashtags=list(hashtags), title=title)


def test_required_tags_mentions_creator_and_text_disclosure() -> None:
    p = _pick()
    campaign_clips.apply_to_pick(p, {"required_tags": ["#speedclips", "@speed"], "disclosure": "#ad"}, "IShowSpeed")
    assert p.hashtags[0] == "speedclips" and "funny" in p.hashtags
    assert "@speed" in p.caption and p.caption.endswith("#ad")
    assert p.caption.startswith("IShowSpeed: ")


def test_exact_caption_wins_word_for_word() -> None:
    p = _pick()
    campaign_clips.apply_to_pick(p, {"exact_caption": "Watch Speed live on Kick!", "required_tags": []}, "IShowSpeed")
    assert p.caption == "Watch Speed live on Kick!"  # no creator name prefixed onto an exact caption


def test_only_required_hashtags_drops_the_ais_own() -> None:
    p = _pick()
    campaign_clips.apply_to_pick(p, {"required_tags": ["#kick", "#speed"], "hashtag_policy": "only_required"}, None)
    assert p.hashtags == ["kick", "speed"]


def test_max_hashtags_keeps_required_first() -> None:
    p = _pick()
    campaign_clips.apply_to_pick(p, {"required_tags": ["#kick"], "max_hashtags": 3}, None)
    assert p.hashtags == ["kick", "ishowspeed", "funny"]


def test_title_tags_added_to_title() -> None:
    p = _pick()
    campaign_clips.apply_to_pick(p, {"required_tags": [], "title_tags": ["#KickStreaming"]}, None)
    assert p.title == "Speed rage #KickStreaming"


def test_label_disclosure_is_never_typed_into_the_caption() -> None:
    p = _pick()
    campaign_clips.apply_to_pick(p, {"required_tags": [], "disclosure": "Paid partnership label"}, None)
    assert "partnership" not in p.caption.lower()
    assert disclosure_kind("Paid partnership label") == "label"
    assert disclosure_kind("#ad") == "text"


def test_reapplying_is_stable() -> None:
    brief = {"required_tags": ["#kick", "@speed"], "disclosure": "#ad", "max_hashtags": 4}
    p = _pick()
    campaign_clips.apply_to_pick(p, brief, "IShowSpeed")
    once = (p.caption, list(p.hashtags), p.title)
    campaign_clips.apply_to_pick(p, brief, "IShowSpeed")  # rules re-read → applied again
    assert (p.caption, p.hashtags, p.title) == once


def test_rules_block_tells_the_ai_everything() -> None:
    block = campaign_clips.rules_block({
        "summary": "Clip Speed's Kick streams", "required_tags": ["#kick"], "exact_caption": "Go watch!",
        "hashtag_policy": "only_required", "title_tags": ["#Kick"], "disclosure": "#ad", "disclosure_type": "text",
        "language": "English", "min_clip_sec": 15, "max_clip_sec": 60, "must_do": ["show the chat"],
        "must_not": ["no other creators"],
    })  # fmt: skip
    for expected in ("#kick", "Go watch!", "no other hashtags", "TITLE", "#ad", "English", "15–60",
                     "show the chat", "no other creators"):  # fmt: skip
        assert expected in block


def test_submit_deadline_lateness() -> None:
    now = datetime.now(UTC)
    assert submitter._minutes_late(now - timedelta(minutes=10), 30) == 0
    assert submitter._minutes_late(now - timedelta(minutes=45), 30) in (14, 15)
    assert submitter._minutes_late(None, 30) == 0


def test_site_platform_list_wins_over_the_rules_text() -> None:
    from samclips.services.posting.scheduler import OUR_PLATFORMS, platform_names

    rules = platform_names("YouTube Shorts Instagram Reels TikTok")
    site = platform_names("X")
    assert site == {"x"} and not site & OUR_PLATFORMS  # X-only → unusable for us
    assert rules == {"youtube", "instagram", "tiktok"}


def test_specific_video_links_beat_the_channel(monkeypatch) -> None:  # noqa: ANN001
    """Rules linking one stream + the channel → only that stream (the channel's others are off-limits)."""
    monkeypatch.setattr(campaign_clips, "_newest_long_videos", lambda *_a: ["https://www.twitch.tv/videos/999"])
    links = ["https://www.twitch.tv/videos/2933247628", "https://twitch.tv/bendadonnn"]
    assert campaign_clips.footage_urls(links, 2) == ["https://www.twitch.tv/videos/2933247628"]
    assert campaign_clips.footage_urls(["https://twitch.tv/asianjeff"], 2) == ["https://www.twitch.tv/videos/999"]


def test_youtube_channel_links_map_to_the_channel(monkeypatch) -> None:  # noqa: ANN001
    """'…/@name/live' (Dylan Page's link) must list the channel's streams, not '…/live/streams'."""
    import contextlib

    seen = []

    @contextlib.contextmanager
    def fake_ydl(_opts):  # noqa: ANN001, ANN202
        class Y:
            def extract_info(self, url, download=False):  # noqa: ANN001, ANN202, ARG002
                seen.append(url)
                return {"entries": [{"url": "https://www.youtube.com/watch?v=a", "duration": 9000}]}

        yield Y()

    import samclips.services.indexer.collect as collect

    monkeypatch.setattr(collect, "_ydl", fake_ydl)
    assert campaign_clips.footage_urls(["https://www.youtube.com/@dylan.page./live"], 1) == [
        "https://www.youtube.com/watch?v=a"
    ]
    assert seen[0] == "https://www.youtube.com/@dylan.page./streams"


def test_upcoming_and_live_streams_are_skipped(monkeypatch) -> None:  # noqa: ANN001
    """Dylan Page's Live tab lists a SCHEDULED stream first ('begins in 4 hours') — never queue it."""
    import contextlib

    @contextlib.contextmanager
    def fake_ydl(_opts):  # noqa: ANN001, ANN202
        class Y:
            def extract_info(self, url, download=False):  # noqa: ANN001, ANN202, ARG002
                return {"entries": [
                    {"url": "https://www.youtube.com/watch?v=upcoming", "live_status": "is_upcoming"},
                    {"url": "https://www.youtube.com/watch?v=live", "live_status": "is_live"},
                    {"url": "https://www.youtube.com/watch?v=past", "live_status": "was_live", "duration": 42898},
                ]}  # fmt: skip

        yield Y()

    import samclips.services.indexer.collect as collect

    monkeypatch.setattr(collect, "_ydl", fake_ydl)
    assert campaign_clips.footage_urls(["https://www.youtube.com/@dylan.page./live"], 2) == [
        "https://www.youtube.com/watch?v=past"
    ]


def test_make_clips_twice_never_queues_the_same_video(monkeypatch) -> None:  # noqa: ANN001
    """Second tap: the videos already queued are skipped; the next older ones are taken, else 'already'."""
    import pytest

    from samclips.services import pipeline
    from samclips.services.posting import scheduler

    brief = {"source_videos": ["https://twitch.tv/asianjeff"], "language": "English"}
    fake = SimpleNamespace(brief=brief, creator_slug="asianjeff", title="AsianJeff", creator="AsianJeff",
                           platforms=["TikTok"])  # fmt: skip

    class S:
        def get(self, *_a):  # noqa: ANN002, ANN202
            return fake

    import contextlib

    @contextlib.contextmanager
    def fake_scope():  # noqa: ANN202
        yield S()

    queued = []
    monkeypatch.setattr(campaign_clips, "session_scope", fake_scope)
    monkeypatch.setattr(campaign_clips, "_creator_name", lambda *_a: "AsianJeff")
    monkeypatch.setattr(scheduler, "usable_campaign", lambda _cid: True)
    monkeypatch.setattr(campaign_clips, "footage_urls", lambda _links, n: ["v1", "v2", "v3", "v4"][:n])
    monkeypatch.setattr(pipeline, "queue_source", lambda url, *_a: queued.append(url) or (len(queued), 0))

    monkeypatch.setattr(campaign_clips, "_campaign_urls", lambda _cid: {"v1", "v2"})
    campaign_clips.start(74, videos=2)
    assert queued == ["v3", "v4"]  # not v1 / v2 again

    monkeypatch.setattr(campaign_clips, "footage_urls", lambda _links, n: ["v1", "v2"])
    with pytest.raises(campaign_clips.AlreadyQueued):
        campaign_clips.start(74, videos=2)
