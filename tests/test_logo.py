"""
tests/test_logo.py — logo campaigns (PLAN L): logo rule from the brief, burn + frame check, caps.
"""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from samclips import config
from samclips.core import db
from samclips.core.ffmpeg import run_ffmpeg
from samclips.core.models import Campaign
from samclips.services import pipeline
from samclips.services.render import logo as logo_render
from samclips.services.scout import logo as logo_scout
from samclips.services.tracker.earnings import estimate_post


@pytest.fixture
def temp(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Throw-away data folder + DB."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _logo(path: Path) -> Path:
    """A recognisable test logo: a white ring and a cross on transparent."""
    img = Image.new("RGBA", (200, 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([4, 4, 196, 116], outline=(255, 255, 255, 255), width=10)
    d.line([20, 20, 180, 100], fill=(255, 220, 0, 255), width=12)
    d.line([20, 100, 180, 20], fill=(255, 220, 0, 255), width=12)
    img.save(path)
    return path


def _clip(path: Path) -> Path:
    """A 3-s vertical test clip (dark blue, sound included)."""
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=0x102040:s=540x960:d=3:r=30", "-f", "lavfi", "-i", "anullsrc",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)])  # fmt: skip
    return path


def test_logo_rule_comes_from_the_brief_or_its_files() -> None:
    """No logo rule → None; a rule without a link takes the 'logo' file from the shared resources."""
    assert logo_scout.spec({"summary": "x"}) is None
    s = logo_scout.spec({"logo": {"corner": "top_left"},
                         "resources": [{"what": "Brand logo", "url": "https://x/logo.png", "kind": "asset",
                                        "purpose": "put on video"}]})  # fmt: skip
    assert s == {"corner": "top_left", "url": "https://x/logo.png"}
    assert logo_scout._direct("https://drive.google.com/file/d/AbCdEfGhIjKlMn/view?usp=sharing") == (
        "https://drive.google.com/uc?export=download&id=AbCdEfGhIjKlMn"
    )


def test_burn_then_check_finds_it_in_the_right_corner(tmp_path) -> None:  # noqa: ANN001
    """Burned bottom-right → found bottom-right, not top-left; a clip without it fails the check."""
    logo = _logo(tmp_path / "logo.png")
    plain = _clip(tmp_path / "plain.mp4")
    marked = _clip(tmp_path / "marked.mp4")
    assert not logo_render.check(plain, logo, "bottom_right", 20)
    logo_render.burn(marked, logo, "bottom_right", 20)
    assert logo_render.check(marked, logo, "bottom_right", 20)
    assert not logo_render.check(marked, logo, "top_left", 20)


def test_pipeline_applies_the_campaign_logo(temp, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """A video made for a logo campaign gets the logo (and the proof); other videos are untouched."""
    with db.session_scope() as s:
        rule = {"url": "https://x/l.png", "corner": "bottom_right", "size_pct": 20}
        camp = Campaign(site="clipstake", key="k", title="GTA Clipper Logo", kind="logo", brief={"logo": rule})
        s.add(camp)
        s.flush()
        cid = camp.id
    logo = _logo(tmp_path / "l.png")
    target = logo_scout.logo_path(cid)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(logo.read_bytes())  # already fetched (no network in tests)
    sid = pipeline.create_source("v.mp4", 1, {"campaign_id": cid})
    other = pipeline.create_source("w.mp4", 1, {})
    clip = _clip(tmp_path / "c.mp4")
    assert pipeline.apply_logo(sid, clip) is True
    assert logo_render.check(clip, logo, "bottom_right", 20)
    assert pipeline.apply_logo(other, _clip(tmp_path / "d.mp4")) is False


def test_logo_campaign_without_its_logo_fails_loudly(temp) -> None:  # noqa: ANN001
    """The rules need a logo but there's no file → LogoMissing (the clip fails, never posts bare)."""
    with db.session_scope() as s:
        camp = Campaign(site="clipstake", key="k2", title="x", brief={"logo": {"corner": "bottom_right"}})
        s.add(camp)
        s.flush()
        cid = camp.id
    with pytest.raises(logo_scout.LogoMissing):
        logo_scout.for_source({"campaign_id": cid})


def test_views_past_the_per_video_cap_dont_count() -> None:
    """$1/1K, cap 50K views: 200K views pay like 50K."""
    assert estimate_post(200_000, 1.0, 0.0, {"max_views_per_video": 50_000}, False) == 50.0
    assert estimate_post(200_000, 1.0, 0.0, {}, False) == 200.0
