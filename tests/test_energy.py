"""
tests/test_energy.py — audio energy ("Claude's ears"): sustained loud stretches rank on top.
"""

from samclips.services.audio.energy import Energy, Hype


def _energy_with_scream(n: int = 600, scream_at: int = 300, scream_len: int = 20) -> Energy:
    """10 minutes of normal talking (-25 dB) with one 10-second high-pitched scream (-8 dB)."""
    db = [-25.0 + (i % 7) * 0.5 for i in range(n)]  # normal talking with small variation
    cen = [900.0] * n
    for i in range(scream_at, scream_at + scream_len):
        db[i], cen[i] = -8.0, 2500.0  # very loud and bright
    return Energy(hop=0.5, db=db, centroid=cen)


def test_scream_is_extreme_and_bright() -> None:
    """The sustained scream ranks in the top of the video and is recognised as screaming."""
    hype = Hype(_energy_with_scream())
    rank, bright = hype.peak(150, 160)  # the scream: half-seconds 300–320 = 150–160 s
    assert rank >= 98 and bright
    assert "EXTREME ENERGY" in hype.tag(150, 160)


def test_normal_talk_has_no_tag() -> None:
    """Ordinary talking far from the scream gets no tag."""
    hype = Hype(_energy_with_scream())
    assert hype.tag(20, 28) == ""


def test_wordless_scream_is_reported() -> None:
    """A loud stretch with no transcribed words becomes its own 'no words' burst."""
    hype = Hype(_energy_with_scream())
    bursts = hype.wordless_bursts(words_spans=[(0, 100), (200, 300)])  # nobody talks 100–200 s
    assert any(a <= 155 <= b and bright for a, b, bright in bursts)
