"""
tests/test_settings.py — the Settings page / Telegram /settings: checking, saving to .env, live
reload, the Telegram screens and the API. Uses a temp .env — the real one is never touched.
"""

import pytest
from fastapi.testclient import TestClient

from samclips import config
from samclips.core import db
from samclips.services import settings_ui as ui
from samclips.services.notify import settings_bot


@pytest.fixture
def env(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """A temp .env + data folder; settings read from there."""
    env_file = tmp_path / ".env"
    env_file.write_text("# test .env\nSAMCLIPS_POSTING_DRY_RUN=true\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_FILE", env_file)
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path / "data"))
    config.get_settings.cache_clear()
    yield env_file
    config.get_settings.cache_clear()


def test_catalog_keys_exist() -> None:
    """Every setting in the catalog is a real Settings field with matching choices/presets."""
    for g in ui.GROUPS:
        for it in g.items:
            assert it.key in config.Settings.model_fields, it.key
            if it.kind == "choice":
                assert len(it.options) == len(it.labels) and it.options
                assert any(ui._same(o, ui.default_of(it.key)) for o in it.options), f"default of {it.key}"


def test_save_and_reload(env) -> None:  # noqa: ANN001
    """A saved value lands in .env (line replaced, not duplicated) and get_settings sees it at once."""
    ui.set_value("posting_dry_run", False)
    assert config.get_settings().posting_dry_run is False
    text = env.read_text(encoding="utf-8")
    assert text.count("SAMCLIPS_POSTING_DRY_RUN=") == 1 and "SAMCLIPS_POSTING_DRY_RUN=false" in text
    ui.set_value("live_sweep_min", "15")  # strings from forms are converted
    assert config.get_settings().live_sweep_min == 15
    ui.reset("live_sweep_min")
    assert config.get_settings().live_sweep_min == ui.default_of("live_sweep_min")
    assert "LIVE_SWEEP_MIN" not in env.read_text(encoding="utf-8")


def test_reload_when_file_changes(env) -> None:  # noqa: ANN001
    """Another process editing .env → this process sees it (no restart)."""
    assert config.get_settings().daily_summary_hour == 21
    env.write_text("SAMCLIPS_DAILY_SUMMARY_HOUR=8\n", encoding="utf-8")
    assert config.get_settings().daily_summary_hour == 8


@pytest.mark.parametrize(
    ("key", "value", "words"),
    [
        ("live_sweep_min", 7, "Pick one of"),
        ("scout_alert_min_score", 150, "At most 100"),
        ("live_max_parallel", 0, "At least 1"),
        ("posting_dry_run", "maybe", "Not a valid"),
        ("api_port", 9000, "can't be changed"),
        ("hf_token", "hf_ab cd", "no spaces"),
    ],
)
def test_bad_values_refused(env, key, value, words) -> None:  # noqa: ANN001
    """Wrong values get a plain-words reason and nothing is saved."""
    before = env.read_text(encoding="utf-8")
    with pytest.raises(ui.SettingError, match=words):
        ui.set_value(key, value)
    assert env.read_text(encoding="utf-8") == before


def test_secrets_never_shown(env) -> None:  # noqa: ANN001
    """A saved key shows only as 'set'; an empty value removes it."""
    ui.set_value("hf_token", "hf_secret123")
    view = ui.item_view(ui.BY_KEY["hf_token"])
    assert view["value"] is None and view["display"] == "set" and "hf_secret123" not in str(view)
    ui.set_value("hf_token", "")
    assert config.get_settings().hf_token in (None, "")
    # …and the Telegram Keys screen never contains it either
    ui.set_value("hf_token", "hf_secret123")
    text, _rows = settings_bot.group("keys")
    assert "hf_secret123" not in text and "set" in text


def test_telegram_flip_and_pick(env) -> None:  # noqa: ANN001
    """Switch flips with one tap; a quick value is saved; reset goes back to the default."""
    (text, rows), toast = settings_bot.press("st:t:live_audio_spikes")
    assert config.get_settings().live_audio_spikes is False and "OFF" in toast
    idx = list(ui.BY_KEY["live_sweep_min"].options).index(20)
    (text, rows), toast = settings_bot.press(f"st:v:live_sweep_min:{idx}")
    assert config.get_settings().live_sweep_min == 20 and "✓ 20 min" in str(rows)
    settings_bot.press("st:r:live_sweep_min")
    assert config.get_settings().live_sweep_min == 10


def test_real_posting_needs_confirmation(env) -> None:  # noqa: ANN001
    """Dry run → off shows 'are you sure?' first; only 'Yes' changes it."""
    (text, rows), _ = settings_bot.press("st:t:posting_dry_run")
    assert "⚠️" in text and config.get_settings().posting_dry_run is True
    settings_bot.press("st:y:posting_dry_run")
    assert config.get_settings().posting_dry_run is False
    settings_bot.press("st:t:posting_dry_run")  # back ON needs no confirmation
    assert config.get_settings().posting_dry_run is True


def test_every_screen_fits_telegram(env) -> None:  # noqa: ANN001
    """All screens stay under Telegram's 4096-character limit and 64-byte button data."""
    screens = [settings_bot.home()] + [settings_bot.group(g.key) for g in ui.GROUPS]
    screens += [settings_bot.item(k) for k, it in ui.BY_KEY.items() if it.kind in ("choice", "int", "float")]
    for text, rows in screens:
        assert len(text) < 4096
        for row in rows:
            for b in row:
                assert len(b["callback_data"].encode()) <= 64


def test_stale_button_goes_home(env) -> None:  # noqa: ANN001
    """An old button for a setting that no longer exists doesn't crash."""
    (text, _rows), toast = settings_bot.press("st:t:no_such_setting")
    assert "Settings" in text and "Couldn't" in toast


def test_settings_api(env, monkeypatch, tmp_path) -> None:  # noqa: ANN001
    """GET lists groups; PUT saves or explains; reset works."""
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    from samclips.api.app import create_app

    with TestClient(create_app()) as c:
        groups = c.get("/api/settings").json()
        assert {g["key"] for g in groups} >= {"posting", "live", "keys"}
        r = c.put("/api/settings/live_max_parallel", json={"value": 2})
        assert r.status_code == 200 and r.json()["value"] == 2 and r.json()["changed"] is True
        bad = c.put("/api/settings/live_max_parallel", json={"value": 99})
        assert bad.status_code == 400 and "At most" in bad.json()["detail"]
        assert c.post("/api/settings/live_max_parallel/reset").json()["changed"] is False
    db.get_engine().dispose()
