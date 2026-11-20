"""
tests/test_ask_notify.py — Gemini Ask parsing + merging, Telegram cooldown, RAM alert, browser lock.
No browser, no network, no Claude: those parts are faked.
"""

from types import SimpleNamespace

import pytest

from samclips.services.browser import session, youtube_ask
from samclips.services.moments.service import MomentPick, clean_moments
from samclips.services.notify import telegram
from samclips.services.transcribe.schemas import Word


def test_parse_answer_keeps_valid_moments_in_order(monkeypatch) -> None:  # noqa: ANN001
    """Claude's JSON → gemini picks, strongest first; impossible timestamps dropped."""
    fake = {
        "moments": [
            {
                "start_sec": 180,
                "end_sec": 220,
                "type": "Big Reaction",
                "reason": "hype start",
                "hook": "He finally started",
            },
            {"start_sec": 9000, "end_sec": 9040, "reason": "past the end", "hook": "x"},
            {"start_sec": 975, "end_sec": 1020, "type": "Shocking", "reason": "cinematic", "hook": "Looks too real"},
        ]
    }
    monkeypatch.setattr(youtube_ask.claude, "ask_json", lambda *a, **k: fake)
    picks = youtube_ask.parse_answer("1. (0:03:00 - 0:03:40) ...", duration=3600)
    assert [p.start for p in picks] == [180, 975]
    assert all(p.picked_by == "gemini" for p in picks) and picks[0].score > picks[1].score
    assert picks[0].reason.startswith("GEMINI PICK #1 (Big Reaction)")


def test_same_moment_from_claude_and_gemini_is_marked_both() -> None:
    """Overlapping Claude + Gemini picks → one moment, flagged 'BOTH PICKED' for the judge."""
    words = [Word(text=f"w{i}", start=i * 1.0, end=i * 1.0 + 0.8) for i in range(120)]
    claude_pick = MomentPick(start=10, end=40, score=80, reason="funny", picked_by="claude")
    gemini_pick = MomentPick(start=15, end=45, score=78, reason="GEMINI PICK #1", picked_by="gemini")
    kept = clean_moments([claude_pick, gemini_pick], words, min_sec=15, max_sec=60)
    assert len(kept) == 1 and "BOTH PICKED" in kept[0].reason


def test_is_youtube() -> None:
    """Ask only runs for YouTube videos."""
    assert youtube_ask.is_youtube("https://www.youtube.com/watch?v=abc")
    assert youtube_ask.is_youtube("https://youtu.be/abc")
    assert not youtube_ask.is_youtube("https://www.twitch.tv/videos/1")
    assert not youtube_ask.is_youtube(r"C:\videos\a.mp4")


def test_notify_without_token_only_logs_and_respects_cooldown(monkeypatch) -> None:  # noqa: ANN001
    """No Telegram set up → nothing sent, no crash; a cooldown key blocks repeats."""
    monkeypatch.setattr(
        telegram, "get_settings", lambda: SimpleNamespace(telegram_bot_token=None, telegram_chat_id=None)
    )
    telegram._last_sent.clear()
    assert telegram.notify("x", key="k", cooldown_sec=60) is False
    sent = []
    monkeypatch.setattr(telegram.httpx, "post", lambda *a, **k: sent.append(1))
    assert telegram.notify("again", key="k", cooldown_sec=60) is False and sent == []  # still cooling down


def test_low_ram_sends_one_alert(monkeypatch) -> None:  # noqa: ANN001
    """Free RAM below the limit → one alert (with the biggest programs named)."""
    from samclips.core import resources

    alerts = []
    monkeypatch.setattr(resources, "free_ram_gb", lambda: 0.8)
    monkeypatch.setattr(resources, "get_settings", lambda: SimpleNamespace(low_ram_alert_gb=1.5))
    monkeypatch.setattr(resources, "notify", lambda text, **k: alerts.append(text))
    monkeypatch.setattr(resources, "_top_processes", lambda n=3: "brave 6.0 GB")
    assert resources.check_ram("test") == 0.8
    assert len(alerts) == 1 and "brave 6.0 GB" in alerts[0]


def test_browser_lock_blocks_a_second_job_but_not_a_dead_one(tmp_path) -> None:  # noqa: ANN001
    """One job per bot browser; a lock from a crashed (dead) process is taken over."""
    lock = tmp_path / "samclips.lock"
    lock.write_text("999999")  # a pid that doesn't exist → stale lock
    with session._lock(lock):
        assert lock.exists()
    assert not lock.exists()

    import subprocess
    import sys

    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        lock.write_text(str(other.pid))  # held by a live process
        with pytest.raises(session.BrowserBusy), session._lock(lock):
            pass
    finally:
        other.kill()
