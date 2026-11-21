"""Shared campaign files / links: which SamClips uses, which the user is told to check."""

from samclips.services.scout import resources
from samclips.services.scout.brief import page_links


def test_page_links_round_trip() -> None:
    text = "Body\n\nLINKS ON THE PAGE:\nDiscord — https://discord.gg/abc\nhttps://www.twitch.tv/lacy"
    assert page_links(text) == [("Discord", "https://discord.gg/abc"), ("", "https://www.twitch.tv/lacy")]


def test_lacy_reference_materials_sorted_into_used_and_check() -> None:
    """The Lacy page's 'Reference materials': rules page + footage are used, Discord is for the user."""
    brief = {"source_videos": ["https://www.twitch.tv/lacy", "https://www.youtube.com/@LacyHimself"]}
    links = [
        ("RULES AND REQUIREMENTS", "https://reachclipping.com/Lacy"),
        ("TWITCH", "https://www.twitch.tv/lacy"),
        ("YOUTUBE", "https://www.youtube.com/@LacyHimself"),
        ("Discord", "https://discord.gg/JHgSADQQS"),
    ]
    out = {r["what"]: r for r in resources.collect(brief, links)}
    assert out["RULES AND REQUIREMENTS"]["handled"] and out["TWITCH"]["handled"] and out["YOUTUBE"]["handled"]
    assert not out["Discord"]["handled"] and out["Discord"]["kind"] == "community"
    assert [r["what"] for r in resources.to_check(list(out.values()))] == ["Discord"]


def test_ai_described_resources_keep_their_purpose_and_unlinked_ones_count() -> None:
    brief = {
        "source_videos": [],
        "resources": [
            {"what": "Example clip", "url": "https://www.tiktok.com/@x/video/1", "kind": "reference_clip",
             "purpose": "the editing style they want"},
            {"what": "4 files", "url": None, "kind": "files", "purpose": "unlock after joining"},
        ],
    }  # fmt: skip
    out = resources.collect(brief, [("", "https://www.tiktok.com/@x/video/1")])  # same link on the page → once
    assert len(out) == 2
    clip, files = out
    assert not clip["handled"] and clip["purpose"] == "the editing style they want"
    assert not files["handled"] and files["url"] is None


def test_guess_kind() -> None:
    assert resources.guess_kind("https://drive.google.com/drive/folders/abc") == "files"
    assert resources.guess_kind("https://cdn.site.com/logo.png") == "asset"
    assert resources.guess_kind("https://forms.gle/xyz") == "form"
    assert resources.guess_kind("https://www.instagram.com/reel/abc/") == "reference_clip"


def test_site_features_and_the_page_itself_are_not_listed() -> None:
    brief = {"source_videos": [], "resources": [
        {"what": "Discord connection on Content Rewards", "url": None, "kind": "community", "purpose": "alerts"},
        {"what": "Whop Content Rewards app", "url": None, "kind": "form", "purpose": "submit links"},
        {"what": "Campaign brief", "url": None, "kind": "rules_doc", "purpose": "rules on the page"},
        {"what": "Reach Discord", "url": None, "kind": "community", "purpose": "support tickets"},
    ]}  # fmt: skip
    assert [r["what"] for r in resources.collect(brief, [])] == ["Reach Discord"]
