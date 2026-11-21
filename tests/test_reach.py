"""
tests/test_reach.py — finding a campaign's Reach Clipping page (scout/reach.py), no network.
"""

from samclips.services.scout import reach

# Card texts as reachclipping.com/campaigns shows them (2026-11-21)
CARDS = [
    ("LACYGTA", "Live LACY $12,500 LACY GTA VI Marathon Pool Campaign 750,000 MVR · $12,500 budget"),
    ("yourRAGE", "Live yourRAGE YourRAGE $5,000 GTA 6 Pool Campaign 250,000 MVR · $5,000 budget"),
    ("Sisters", "Live Lauren Hamden $5,000 Lauren Hamden GTA 6 Clipping Campaign 10,000 MVR · $5,000 budget"),
    ("DedicatedDoubleCoverage", "Live Double Coverage $5,000 Weekly Double Coverage Dedicated Pool Campaign"),
    ("DoubleCoveragePool", "Live Double Coverage $10,000 Double Coverage Dedicated campaign"),
]


def test_titles_match_their_page() -> None:
    """Content Rewards titles find their Reach page even when the slug looks different."""
    assert reach.best_card("LACY GTA VI Marathon Pool Campaign", CARDS, 12500) == "LACYGTA"
    assert reach.best_card("$5,000 Lauren Hamden GTA 6 Clipping Campaign", CARDS, 5000) == "Sisters"


def test_amount_picks_between_same_creator() -> None:
    """Two Double Coverage campaigns: the dollar amount decides."""
    assert reach.best_card("Double Coverage Podcast", CARDS, 5000) == "DedicatedDoubleCoverage"
    assert reach.best_card("Double Coverage Podcast", CARDS, 10000) == "DoubleCoveragePool"


def test_generic_titles_match_nothing() -> None:
    """'GTA 6' alone is on every card → no guess."""
    assert reach.best_card("GTA 6", CARDS, 30000) is None


def test_only_reach_campaigns() -> None:
    """Other organisers are skipped without any request."""
    assert reach.rules_page("Some campaign", "Clipify", "no reach link here") is None
    assert reach.is_reach(None, "rules: https://reachclipping.com/LACYGTA")


def test_html_text() -> None:
    """Scripts dropped, tags removed, lines kept."""
    raw = "<html><script>x=1</script><h1>Rules</h1><p>Use #LACY&amp;more</p><li>No logos</li></html>"
    assert reach.html_text(raw) == "Rules\nUse #LACY&more\nNo logos"
