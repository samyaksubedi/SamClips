"""
tests/test_styles_v2.py — Phase 2b: template layering, loud-word picking, zoom expression.
"""

import pytest

from samclips import config
from samclips.services.render import emphasis
from samclips.services.styles import store
from samclips.services.styles.schemas import PunchStyle
from samclips.services.transcribe.schemas import Word


def test_deep_merge_only_overrides_given_fields() -> None:
    """A layer changes only the keys it lists; nested dicts merge key by key."""
    merged = store.deep_merge({"captions": {"font": "Anton", "size": 96}}, {"captions": {"font": "Bangers"}})
    assert merged == {"captions": {"font": "Bangers", "size": 96}}


@pytest.fixture
def empty_data_dir(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Hide the real learned layers (C:\SamClipsData\templates) so only built-in layers count."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def test_builtin_layers_apply_in_order(empty_data_dir) -> None:  # noqa: ANN001
    """niche:gta sets the green highlight, creator:ishowspeed overrides it back to yellow."""
    gta = store.get_template("gta")
    speed = store.get_template("gta", "ishowspeed")
    assert gta.captions.highlight == "#7CFF4F" and gta.captions.font == "Luckiest Guy"
    assert speed.captions.highlight == "#FFE600" and speed.captions.font == "Luckiest Guy"
    assert speed.name == "default+niche:gta+creator:ishowspeed"


def test_missing_layer_is_skipped(empty_data_dir) -> None:  # noqa: ANN001
    """Unknown creator → just the niche + defaults."""
    assert store.get_template("gta", "someone_unknown").name == "default+niche:gta"


def test_pick_loud_words_respects_gap_and_threshold() -> None:
    """Only words well above the median level are picked, and never closer than min_gap."""
    words = [Word(text=f"w{i}", start=i * 0.5, end=i * 0.5 + 0.4) for i in range(40)]
    levels = [-30.0] * 40
    levels[10], levels[11], levels[30] = -15.0, -14.0, -16.0  # three loud words, two close together
    picked = emphasis.pick_loud_words(words, levels, PunchStyle(loud_db=6, min_gap_sec=3))
    assert [w.text for w in picked] == ["w11", "w30"]  # w10 dropped: too close to the louder w11


def test_output_times_follow_play_order() -> None:
    """A punch inside the cold-open teaser happens twice: in the teaser and in context."""
    times = emphasis.to_output_times([11.0], [(10.0, 12.0), (0.0, 20.0)])
    assert times == [1.0, 13.0]


def test_zoom_expression_uses_given_variable() -> None:
    """zoompan needs `it` as its time variable; the word 'between' must stay intact."""
    expr = emphasis.zoom_expression([2.0], 1.12, var="it")
    assert "between(it," in expr and "(t-" not in expr
