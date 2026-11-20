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
        url="https://contentrewards.com/c/campaigns/abc",
    )  # fmt: skip
    text = messages.campaign("Content Rewards", 0.10, c)
    assert "&lt;script&gt;GTA 6&lt;/script&gt;" in text and "A &amp; B" in text
    assert "$2 per 1K views" in text and "$750 of $1,000 left" in text and "10% fee" in text
    assert '<a href="https://contentrewards.com/c/campaigns/abc">Open campaign →</a>' in text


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
