"""
tests/test_messages.py — Telegram message layout (notify/messages.py).
"""

from types import SimpleNamespace

from samclips.services.notify import messages


def test_layout_title_blocks_and_facts() -> None:
    """Bold title, blank line between blocks, one 'icon  fact' per line, empty facts skipped."""
    text = messages.build("🎯", "Title", headline="Main", facts=[("💰", "$5"), ("👤", None)], note="Do this")
    assert text == "🎯 <b>Title</b>\n\n<b>Main</b>\n\n💰  $5\n\n<i>Do this</i>"


def test_website_text_is_escaped() -> None:
    """Titles from websites can contain < > & — they must not break Telegram's HTML."""
    c = SimpleNamespace(
        pay_model="cpm", pool_usd=None, rate_per_1k=2.0, budget_usd=1000.0, spent_usd=250.0,
        creator="A & B", organizer=None, title="<script>GTA 6</script>", score=91.0, age_text="1d",
        url="https://contentrewards.com/c/campaigns/abc", kind="clipping", platforms=["TikTok", "YouTube Shorts"],
        score_why="fit 45 (gta)", id=1,
    )  # fmt: skip
    text = messages.campaign("Content Rewards", 0.10, c)
    assert "&lt;script&gt;GTA 6&lt;/script&gt;" in text and "A &amp; B" in text
    # pay after the site's 10 % fee: 100K views × $2/1K × 0.9 = $180
    assert "$2 per 1K views → 100K views ≈ $180" in text and "$750 of $1,000 left (75%)" in text
    assert "10% fee" in text and "TikTok, YouTube Shorts" in text and "fit 45 (gta)" in text  # unparsed → shown as is


def test_campaign_card_draws_without_pictures(tmp_path) -> None:  # noqa: ANN001
    """No banner / creator picture saved yet → gradient + initials, still a full-size card."""
    from PIL import Image

    from samclips.services.notify import cards

    c = SimpleNamespace(
        id=99, title="Kai Cenat - $10,000 GTA 6 Pool Campaign " * 3, creator="Kai Cenat", organizer=None,
        score=95.0, pay_model="pool", pool_usd=10000.0, rate_per_1k=None, budget_usd=10000.0, spent_usd=2500.0,
        platforms=["TikTok", "Instagram Reels", "YouTube Shorts", "X"],
    )  # fmt: skip
    out = cards.campaign_card(c, "Content Rewards", None, tmp_path / "missing.jpg")
    with Image.open(out) as im:
        assert im.size == (cards.W, cards.BANNER_H + cards.PANEL_H)  # budget known → full card with its bar
    out.unlink()


def test_local_dashboard_links_are_text_not_links() -> None:
    """127.0.0.1 only works on the laptop → shown as a note, never as a (broken) phone link."""
    text = messages.build("🎬", "x", link=("Open", "http://127.0.0.1:8000/review"))
    assert "href" not in text


def test_every_line_stays_short() -> None:
    """Easy to read on a phone: no fact line longer than ~110 characters."""
    texts = [
        messages.low_ram(0.9, 17, "brave 6.1 GB, python 2.0 GB, code 1.1 GB", "worker"),
        messages.job_failed(12, "process_source", "x" * 400),
        messages.live_started("@IShowSpeed", "🔴PLAYING GTA 6 RIGHT NOW GET IN HERE! " * 5),
        messages.paused("claude"),
    ]
    for t in texts:
        assert all(len(line) <= 260 for line in t.splitlines())  # job reason is capped at 250
        assert "\n\n" in t


def test_fit_score_in_plain_words() -> None:
    """The score breakdown reads as sentences, and a pool without a budget says so."""
    why = "fit 45 (gta, gta 6, kai cenat, streamer) · clipping +15 · pay 20 · left 5 · fresh 10"
    lines = messages.fit_lines(why, budget_known=False)
    assert lines[0] == "Your niche: gta, gta 6, kai cenat, streamer — 45/45"
    assert lines[2] == "Pay (after the site's fee) — 20/20" and "doesn't show it" in lines[3]
    assert lines[4] == "New (launched ≤ 2 days ago) — 10/10"
    c = SimpleNamespace(
        pay_model="pool", pool_usd=10000.0, rate_per_1k=None, budget_usd=None, spent_usd=None, creator="Kai Cenat",
        organizer=None, title="Kai", score=95.0, age_text="1d", url=None, kind="clipping", platforms=[],
        score_why=why, brief={"qualify_total_views": 750000},
    )  # fmt: skip
    text = messages.campaign("Content Rewards", 0.10, c)
    assert "All $10,000 still to share · paid out when it ends · needs 750,000 total views to qualify" in text
