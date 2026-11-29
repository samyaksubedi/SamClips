"""Scout retries and delivery bookkeeping use only a temporary database."""

from contextlib import nullcontext
from datetime import UTC, datetime
from hashlib import sha1
from types import SimpleNamespace

import pytest

from samclips import config
from samclips.core import db, jobs
from samclips.core.claude import ClaudeLimitError
from samclips.core.models import Account, Campaign, Channel, Clip, Moment, Post, Source, Submission
from samclips.services.notify import telegram
from samclips.services.posting import publisher, submitter
from samclips.services.scout import extract, service
from samclips.services.scout.sites import BY_KEY
from samclips.services.tracker import summary


@pytest.fixture
def temp_db(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_SessionLocal", None)
    db.init_db()
    yield tmp_path
    db.get_engine().dispose()
    config.get_settings.cache_clear()


def test_chunk_checkpoint_survives_limit(temp_db, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(extract, "CHUNK_CHARS", 4)
    calls = []

    def ask(_prompt, _schema, *, purpose):  # noqa: ANN001
        calls.append(purpose)
        if purpose.endswith("2/2") and calls.count(purpose) == 1:
            raise ClaudeLimitError("usage limit")
        return {"campaigns": [{"title": purpose}]}

    monkeypatch.setattr(extract.claude, "ask_json", ask)
    site = BY_KEY["vyro"]
    with pytest.raises(ClaudeLimitError):
        extract.extract(site, "abcdefgh")
    assert (temp_db / "scout_chunks_vyro.json").exists()
    result = extract.extract(site, "abcdefgh")
    assert len(result) == 2
    assert calls == ["scout vyro 1/2", "scout vyro 2/2", "scout vyro 2/2"]
    assert not (temp_db / "scout_chunks_vyro.json").exists()


def test_limit_requeues_job_and_notifies(temp_db, monkeypatch) -> None:  # noqa: ANN001
    site = BY_KEY["vyro"]
    monkeypatch.setattr(service, "open_browser", lambda _name: nullcontext(SimpleNamespace(pages=[object()])))
    monkeypatch.setattr(service, "_collect", lambda _page, _site: "a campaign")
    monkeypatch.setattr(service, "pause", lambda *_args: None)
    monkeypatch.setattr(service.extract, "extract", lambda *_args: (_ for _ in ()).throw(ClaudeLimitError("limit")))
    monkeypatch.setattr(service, "_send_alerts", lambda: 0)
    sent = []
    monkeypatch.setattr(jobs, "_alert", lambda message, key=None: sent.append(message))
    jobs._HANDLERS["test_scout"] = lambda _payload: service.scan([site])
    jid = jobs.enqueue("test_scout", {})
    jobs.run_job(jobs._claim_next_job())
    with db.session_scope() as s:
        row = s.get(jobs.Job, jid)
        assert row.status == "queued" and row.attempts == 0
    # The message names the AI provider set in .env (Claude or its Codex backup) → check the limit part only
    assert len(sent) == 1 and "limit reached" in sent[0]


def test_failed_campaign_alert_stays_pending(temp_db, monkeypatch) -> None:  # noqa: ANN001
    with db.session_scope() as s:
        row = Campaign(
            site="vyro",
            key="test",
            title="Test",
            kind="clipping",
            pay_model="cpm",
            gambling=False,
            status="open",
            score=99,
            score_why="",
            alerted=False,
            url="https://vyro.com/campaigns/test",
        )
        s.add(row)
        s.flush()
        cid = row.id
    from samclips.services.notify import cards

    monkeypatch.setattr(cards, "campaign_card", lambda *_args: (_ for _ in ()).throw(RuntimeError("card")))
    monkeypatch.setattr(service, "notify", lambda *_args, **_kwargs: False)
    assert service._send_alerts() == 0
    with db.session_scope() as s:
        assert not s.get(Campaign, cid).alerted
    monkeypatch.setattr(service, "notify", lambda *_args, **_kwargs: True)
    assert service._send_alerts() == 1
    with db.session_scope() as s:
        assert s.get(Campaign, cid).alerted


def test_photo_failure_falls_back_to_text(temp_db, monkeypatch) -> None:  # noqa: ANN001
    with db.session_scope() as s:
        row = Campaign(
            site="vyro",
            key="photo",
            title="Test",
            kind="clipping",
            pay_model="cpm",
            gambling=False,
            status="open",
            score=99,
            score_why="",
            alerted=False,
            url="https://vyro.com/campaigns/photo",
        )
        s.add(row)
        s.flush()
        cid = row.id
    from samclips.services.notify import cards
    from samclips.services.notify import telegram as send

    monkeypatch.setattr(cards, "campaign_card", lambda *_args: temp_db / "card.png")
    monkeypatch.setattr(send, "notify_photo", lambda *_args, **_kwargs: False)
    messages = []
    monkeypatch.setattr(service, "notify", lambda message, **_kwargs: messages.append(message) or True)
    assert service._send_alerts() == 1
    assert len(messages) == 1
    with db.session_scope() as s:
        assert s.get(Campaign, cid).alerted


def test_matching_digest_does_not_hide_empty_database(temp_db, monkeypatch) -> None:  # noqa: ANN001
    site = BY_KEY["vyro"]
    content = "a campaign"
    monkeypatch.setattr(service, "open_browser", lambda _name: nullcontext(SimpleNamespace(pages=[object()])))
    monkeypatch.setattr(service, "_collect", lambda _page, _site: content)
    monkeypatch.setattr(service, "pause", lambda *_args: None)
    monkeypatch.setattr(service, "_load_state", lambda: {site.key: sha1(content.encode()).hexdigest()})
    called = []
    monkeypatch.setattr(service.extract, "extract", lambda *_args: called.append(True) or [])
    monkeypatch.setattr(service, "_send_alerts", lambda: 0)
    with pytest.raises(RuntimeError, match="incomplete"):
        service.scan([site])
    assert called


def test_failed_telegram_send_does_not_start_cooldown(monkeypatch) -> None:  # noqa: ANN001
    telegram._last_sent.clear()
    monkeypatch.setattr(telegram, "get_settings", lambda: SimpleNamespace(telegram_bot_token="", telegram_chat_id=""))
    assert not telegram.notify("test", key="limit", cooldown_sec=3600)
    assert "limit" not in telegram._last_sent


def test_failed_daily_summary_remains_due(temp_db, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(summary, "day_numbers", lambda: object())
    monkeypatch.setattr(summary, "build_text", lambda _numbers: "summary")
    monkeypatch.setattr(telegram, "notify", lambda _text: False)
    monkeypatch.setenv("SAMCLIPS_DAILY_SUMMARY_HOUR", "0")
    config.get_settings.cache_clear()
    assert summary.send_if_due() is False
    assert not (temp_db / "daily_summary.json").exists()


def test_due_post_and_job_are_committed_together(temp_db) -> None:  # noqa: ANN001
    with db.session_scope() as s:
        source = Source(url="https://example.com/video")
        s.add(source)
        s.flush()
        moment = Moment(source_id=source.id, start_sec=0, end_sec=10)
        s.add(moment)
        s.flush()
        clip = Clip(moment_id=moment.id)
        channel = Channel(slug="test", name="Test")
        s.add_all([clip, channel])
        s.flush()
        account = Account(channel_id=channel.id, platform="youtube", handle="test")
        s.add(account)
        s.flush()
        post = Post(
            clip_id=clip.id,
            account_id=account.id,
            platform="youtube",
            scheduled_at=datetime.now(UTC).replace(tzinfo=None),
        )
        s.add(post)
        s.flush()
        pid = post.id
    assert publisher.queue_due() == 1
    with db.session_scope() as s:
        assert s.get(Post, pid).status == "posting"
        queued = s.query(jobs.Job).filter(jobs.Job.type == "publish_post").all()
        assert len(queued) == 1 and queued[0].payload == {"post_id": pid}


def test_submission_and_job_are_committed_together(temp_db) -> None:  # noqa: ANN001
    with db.session_scope() as s:
        source = Source(url="https://example.com/video")
        campaign = Campaign(
            site="vyro",
            key="submit",
            title="Test",
            kind="clipping",
            pay_model="cpm",
            gambling=False,
            status="open",
            score=50,
            score_why="",
            alerted=False,
        )
        channel = Channel(slug="submit", name="Test")
        s.add_all([source, campaign, channel])
        s.flush()
        moment = Moment(source_id=source.id, start_sec=0, end_sec=10)
        account = Account(channel_id=channel.id, platform="youtube", handle="test")
        s.add_all([moment, account])
        s.flush()
        clip = Clip(moment_id=moment.id)
        s.add(clip)
        s.flush()
        post = Post(
            clip_id=clip.id,
            account_id=account.id,
            platform="youtube",
            campaign_id=campaign.id,
            scheduled_at=datetime.now(UTC).replace(tzinfo=None),
            post_url="https://example.com/post",
        )
        s.add(post)
        s.flush()
        pid = post.id
    sid = submitter.queue(pid)
    with db.session_scope() as s:
        assert s.get(Submission, sid).post_id == pid
        queued = s.query(jobs.Job).filter(jobs.Job.type == "submit_post").all()
        assert len(queued) == 1 and queued[0].payload == {"submission_id": sid}
