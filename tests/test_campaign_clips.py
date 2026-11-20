"""
tests/test_campaign_clips.py — clips made to a campaign's rules (no network, no Claude).
"""

from samclips.services.moments.service import MomentPick
from samclips.services.scout import campaign_clips

BRIEF = {
    "summary": "Clip Kai Cenat's GTA 6 marathon",
    "required_tags": ["#KAICENAT", "@kaicenat"],
    "disclosure": "#ad",
    "must_do": ["Make Kai the focus"],
    "must_not": ["Use logos"],
    "min_clip_sec": 20,
    "max_clip_sec": 45,
}


def test_post_text_always_follows_the_rules() -> None:
    """Required #tag, @mention, creator name and disclosure are added if Claude left them out."""
    p = MomentPick(start=0, end=30, caption="This GTA heist went wrong", hashtags=["gta6"])
    campaign_clips.apply_to_pick(p, BRIEF, "Kai Cenat")
    assert p.hashtags[0] == "KAICENAT" and "gta6" in p.hashtags
    assert p.caption.startswith("Kai Cenat: ") and "@kaicenat" in p.caption and p.caption.endswith("#ad")


def test_nothing_doubled_when_already_there() -> None:
    """Tags / name already present aren't added twice."""
    p = MomentPick(start=0, end=30, caption="Kai Cenat loses it @kaicenat #ad", hashtags=["kaicenat"])
    campaign_clips.apply_to_pick(p, BRIEF, "Kai Cenat")
    assert p.hashtags == ["kaicenat"] and p.caption == "Kai Cenat loses it @kaicenat #ad"


def test_clip_length_and_rules_block() -> None:
    """The brief's length limits win; its do/don't rules go into Claude's prompt."""
    assert campaign_clips.clip_length(BRIEF, 15, 60) == (20.0, 45.0)
    assert campaign_clips.clip_length({}, 15, 60) == (15, 60)
    block = campaign_clips.rules_block(BRIEF)
    assert "DO: Make Kai the focus" in block and "DON'T: Use logos" in block


def test_single_video_vs_channel_links() -> None:
    """Direct videos are used as is; channel pages are listed for their newest long videos."""
    assert campaign_clips._is_single_video("https://www.youtube.com/watch?v=abc")
    assert campaign_clips._is_single_video("https://www.twitch.tv/videos/123")
    assert not campaign_clips._is_single_video("https://youtube.com/@KaiCenatLive")
    assert not campaign_clips._is_single_video("https://twitch.tv/kaicenat")
