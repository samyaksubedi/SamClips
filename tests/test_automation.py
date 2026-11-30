"""
tests/test_automation.py — More automation: budget guard (A4), repost winners (A6), upload alerts
(A2), backups / yt-dlp / weekly report (A7), autostart (A1).
"""

from datetime import UTC, datetime, timedelta

import pytest

from samclips import config, paths
from samclips.core import db
from samclips.core.models import Account, Campaign, Channel, Clip, Creator, Moment, Post
from samclips.services import automation, pipeline, upkeep
from samclips.services.posting import scheduler

NOW = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)


@pytest.fixture
def temp(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Throw-away data folder + DB, one channel with TikTok + YouTube (40 days old), Telegram captured."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    sent: list[str] = []
    monkeypatch.setattr("samclips.services.notify.telegram.notify", lambda text, **_kw: sent.append(text) or True)
    with db.session_scope() as s:
        ch = Channel(slug="c", name="C")
        s.add(ch)
        s.flush()
        old = NOW - timedelta(days=40)
        s.add_all(
            [
                Account(channel_id=ch.id, platform="tiktok", handle="@t", status="active", created_at=old),
                Account(channel_id=ch.id, platform="youtube", handle="@y", status="active", created_at=old),
            ]
        )
    yield sent
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def _clip(options: dict | None = None) -> int:
    """An approved clip of its own video."""
    _clip.n = getattr(_clip, "n", 0) + 1
    sid = pipeline.create_source(f"v{_clip.n}.mp4", 1, options or {})
    with db.session_scope() as s:
        m = Moment(source_id=sid, start_sec=0, end_sec=30, hook=f"hook {_clip.n}")
        s.add(m)
        s.flush()
        c = Clip(moment_id=m.id, status="approved")
        s.add(c)
        s.flush()
        return c.id


def test_spent_campaign_is_stopped_once(temp) -> None:  # noqa: ANN001
    """92 % spent → scheduled posts cancelled, new posts blocked, one message with a similar campaign."""
    with db.session_scope() as s:
        spent = Campaign(site="contentrewards", key="a", title="Kai pool", joined_at=NOW, budget_usd=1000,
                         spent_usd=920, creator_slug="kai")  # fmt: skip
        alt = Campaign(site="contentrewards", key="b", title="Kai clips 2", status="open", creator_slug="kai", score=80)
        s.add_all([spent, alt])
        s.flush()
        cid = spent.id
    clip = _clip({"campaign_id": cid})
    with db.session_scope() as s:
        acc = s.query(Account).first()
        s.add(Post(clip_id=clip, account_id=acc.id, platform="tiktok", campaign_id=cid, status="scheduled",
                   scheduled_at=NOW + timedelta(hours=2)))  # fmt: skip
    assert automation.guard_budgets() == 1
    assert automation.guard_budgets() == 0  # told once
    with db.session_scope() as s:
        assert s.query(Post).one().status == "cancelled"
    assert len(temp) == 1 and "Kai clips 2" in temp[0]
    blocked = scheduler.schedule_clip(_clip({"campaign_id": cid}), 1, now=NOW)
    assert {p.status for p in blocked} == {"blocked"} and "budget" in blocked[0].error


def test_winner_goes_to_the_missing_platform(temp) -> None:  # noqa: ANN001
    """A 80K-view TikTok post → the same clip scheduled on YouTube, once."""
    clip = _clip()
    with db.session_scope() as s:
        tt = s.query(Account).filter(Account.platform == "tiktok").one()
        at = (NOW - timedelta(days=2)).replace(tzinfo=None)
        s.add(Post(clip_id=clip, account_id=tt.id, platform="tiktok", status="posted", scheduled_at=at,
                   posted_at=at, views=80_000, post_url="https://t/1"))  # fmt: skip
    assert automation.winners(NOW) == [clip]
    assert automation.repost_winners(NOW) == 1
    with db.session_scope() as s:
        assert {p.platform for p in s.query(Post).all()} == {"tiktok", "youtube"}
    assert automation.repost_winners(NOW) == 0  # never twice


def test_upload_alerts_first_look_remembers_then_alerts(temp, monkeypatch) -> None:  # noqa: ANN001
    """First check of a channel only remembers its videos; a later long upload alerts; Clip it queues it."""
    with db.session_scope() as s:
        s.add(Creator(slug="kai", name="Kai Cenat", stream_channels=["https://www.youtube.com/@kaicenat"]))
    monkeypatch.setattr("samclips.services.live.campaign_watch.candidates", lambda: [{"slug": "kai", "on": True}])
    videos = [{"id": "a", "title": "old", "duration": 5000, "url": "https://youtu.be/a"}]
    monkeypatch.setattr(automation, "_latest", lambda url: list(videos))
    assert automation.check_uploads(NOW) == 0
    videos.insert(0, {"id": "s", "title": "short", "duration": 40, "url": "https://youtu.be/s"})
    videos.insert(0, {"id": "b", "title": "NEW STREAM", "duration": 9000, "url": "https://youtu.be/b"})
    assert automation.check_uploads(NOW + timedelta(minutes=10)) == 0  # throttled (45 min)
    assert automation.check_uploads(NOW + timedelta(hours=1)) == 1  # the short is ignored
    assert "NEW STREAM" in temp[-1]
    key = next(iter(automation._state(automation.UPLOADS_STATE)["pending"]))
    queued = []
    fake_queue = lambda url, n, opts: queued.append((url, opts)) or (7, 1)  # noqa: E731
    monkeypatch.setattr("samclips.services.pipeline.queue_source", fake_queue)
    assert automation.press("ul", key) == "Clipping video #7"
    assert queued == [("https://youtu.be/b", {"creator": "kai", "origin": "telegram"})]
    assert automation.press("ul", key) == "Already handled"


def test_nightly_backup_keeps_seven(temp) -> None:  # noqa: ANN001
    """One backup a night, the oldest dropped after 7."""
    day = 86400.0
    start = NOW.timestamp()
    for i in range(9):
        assert upkeep.backup_db(start + i * day) is not None
    assert upkeep.backup_db(start + 8 * day + 3600) is None  # same night
    assert len(list((paths.db_path().parent / "backups").glob("samclips-nightly-*.db"))) == 7


def test_weekly_report_and_ytdlp_run_once_a_week(temp, monkeypatch) -> None:  # noqa: ANN001
    """Report sent, not again the next day; yt-dlp update tried once a week."""
    assert upkeep.weekly_report(NOW.timestamp()) is not None and "Your week" in temp[-1]
    assert upkeep.weekly_report(NOW.timestamp() + 86400) is None
    calls = []
    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: calls.append(cmd) or type("R", (), {"returncode": 0,
                        "stdout": "ok", "stderr": ""})())  # fmt: skip
    assert upkeep.update_ytdlp(NOW.timestamp()) is True
    assert upkeep.update_ytdlp(NOW.timestamp() + 3600) is False and len(calls) == 1


def test_autostart_on_off(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """'on' writes the Startup entry, 'off' removes it (APPDATA pointed at a temp folder)."""
    from typer.testing import CliRunner

    from samclips.cli import app

    monkeypatch.setenv("APPDATA", str(tmp_path))
    link = tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "SamClips.cmd"
    runner = CliRunner()
    assert runner.invoke(app, ["autostart", "on"]).exit_code == 0 and "samclips desktop" in link.read_text()
    assert runner.invoke(app, ["autostart", "off"]).exit_code == 0 and not link.exists()


def test_start_with_windows_setting_is_the_startup_entry(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """Settings → Desktop app → Start with Windows creates / removes the Startup entry (tray start)."""
    from samclips import desktop
    from samclips.services import settings_ui

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(settings_ui, "write_env", lambda *a: None)
    monkeypatch.setattr(settings_ui, "unset_env", lambda *a: None)
    entry = tmp_path / "appdata" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "SamClips.cmd"
    assert settings_ui.current("start_with_windows") is False
    assert settings_ui.set_value("start_with_windows", True) is True
    assert entry.is_file() and "samclips desktop --tray" in entry.read_text()
    old_lnk = entry.with_suffix(".lnk")
    old_lnk.write_text("old install")  # an older shortcut counts as ON and is removed by OFF too
    assert settings_ui.set_value("start_with_windows", False) is False
    assert not entry.exists() and not old_lnk.exists() and not desktop.autostart_enabled()


def test_app_size_auto_undoes_windows_scaling() -> None:
    """Auto zoom = 1 / display scaling (125 % → 0.8, never bigger than 100 %); a chosen size wins."""
    from samclips.desktop import zoom_for

    assert zoom_for(0, 1.25) == 0.8
    assert zoom_for(0, 1.5) == 0.67
    assert zoom_for(0, 1.0) == 1.0 and zoom_for(0, 0.9) == 1.0 and zoom_for(0, 0) == 1.0
    assert zoom_for(0.9, 1.25) == 0.9 and zoom_for(5, 1.0) == 1.5


def test_desktop_settings_are_listed() -> None:
    """The Desktop app group shows on the Settings page with sensible defaults."""
    from samclips.services import settings_ui

    group = next(g for g in settings_ui.groups_view() if g["key"] == "desktop")
    keys = {it["key"]: it for it in group["items"]}
    assert set(keys) == {"start_with_windows", "close_to_tray", "app_zoom"}
    assert keys["close_to_tray"]["default"] is True and keys["app_zoom"]["display"] in (
        "Auto",
        "70%",
        "80%",
        "90%",
        "100%",
        "110%",
        "125%",
    )
