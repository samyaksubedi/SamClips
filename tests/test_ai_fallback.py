"""Claude → Codex backup when Claude hits its plan limit (no real AI calls)."""

import pytest

from samclips import config
from samclips.core import claude, codex


@pytest.fixture
def ai(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Fresh settings in a temp data folder; fake Claude + Codex that record who answered."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SAMCLIPS_AI_PROVIDER", "claude")
    monkeypatch.setenv("SAMCLIPS_CODEX_FALLBACK", "true")
    config.get_settings.cache_clear()
    monkeypatch.setattr(claude, "_notify", lambda *_a, **_k: None)  # no Telegram in tests
    state = {"claude_limited": True, "calls": []}

    def fake_claude(_prompt, _schema, **_kw):  # noqa: ANN001, ANN202
        state["calls"].append("claude")
        if state["claude_limited"]:
            raise claude.ClaudeLimitError('{"result": "You\'ve hit your 5-hour limit"}')
        return {"by": "claude"}

    def fake_codex(_prompt, _schema, **_kw):  # noqa: ANN001, ANN202
        state["calls"].append("codex")
        return {"by": "codex"}

    monkeypatch.setattr(claude, "_ask_claude", fake_claude)
    monkeypatch.setattr(codex, "ask_json", fake_codex)
    yield state
    config.get_settings.cache_clear()


def test_limit_mid_job_switches_same_call_to_codex(ai) -> None:  # noqa: ANN001
    assert claude.ask_json("q", {}, purpose="t") == {"by": "codex"}
    assert ai["calls"] == ["claude", "codex"]
    assert claude.is_on_backup()


def test_while_limited_claude_is_skipped(ai) -> None:  # noqa: ANN001
    claude.ask_json("q", {}, purpose="t")
    ai["calls"].clear()
    assert claude.ask_json("q", {}, purpose="t") == {"by": "codex"}
    assert ai["calls"] == ["codex"]  # no wasted Claude call inside the window


def test_claude_comes_back_after_the_retry_window(ai, monkeypatch) -> None:  # noqa: ANN001
    claude.ask_json("q", {}, purpose="t")
    ai["claude_limited"] = False
    monkeypatch.setattr(claude.time, "time", lambda: 10**12)  # far past the 30-min window
    assert claude.ask_json("q", {}, purpose="t") == {"by": "claude"}
    assert not claude.is_on_backup()


def test_both_limited_pauses_the_job(ai, monkeypatch) -> None:  # noqa: ANN001
    def codex_limited(*_a, **_k):  # noqa: ANN202
        raise claude.ClaudeLimitError("codex usage limit")

    monkeypatch.setattr(codex, "ask_json", codex_limited)
    with pytest.raises(claude.ClaudeLimitError):
        claude.ask_json("q", {}, purpose="t")


def test_codex_missing_pauses_instead_of_failing(ai, monkeypatch) -> None:  # noqa: ANN001
    def missing(*_a, **_k):  # noqa: ANN202
        raise claude.ClaudeError("Codex CLI 'codex' not found (PATH or the Codex app)")

    monkeypatch.setattr(codex, "ask_json", missing)
    with pytest.raises(claude.ClaudeLimitError):
        claude.ask_json("q", {}, purpose="t")


def test_fallback_off_keeps_old_pause_behaviour(ai, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("SAMCLIPS_CODEX_FALLBACK", "false")
    config.get_settings.cache_clear()
    with pytest.raises(claude.ClaudeLimitError):
        claude.ask_json("q", {}, purpose="t")
    assert ai["calls"] == ["claude"]
