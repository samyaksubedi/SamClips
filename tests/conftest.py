"""
tests/conftest.py — shared test setup.

Tests must never reach the user's real Telegram (the token in .env is real): every test runs
with Telegram switched off. Environment variables beat .env, so empty values disable it.
"""

import pytest

from samclips import config


@pytest.fixture(autouse=True)
def no_real_telegram(monkeypatch):  # noqa: ANN001, ANN201
    """Blank Telegram token + chat id for every test, settings reloaded before and after."""
    monkeypatch.setenv("SAMCLIPS_TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("SAMCLIPS_TELEGRAM_CHAT_ID", "")
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()
