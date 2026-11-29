"""
core/models.py — the database tables (overview: docs/architecture.md).

    Source / Moment / Clip     a long video → moments Claude picked → rendered 9:16 clips (review)
    Job · ClaudeCall           the work queue · a log of every Claude call
    LayoutProfile              remembered facecam position per channel
    LiveChannel / LiveSession  live watchlist + recordings
    Campaign · Creator         Campaign Scout's campaigns · the streamers we clip
    Channel / Account / Post   our posting channels, their social accounts, each clip on each account
    PostStat · Submission · Payout   view history · links sent to campaigns · money received

New columns are added automatically on start (core/db.py, additive only).
"""

from datetime import UTC, datetime

from sqlalchemy import JSON, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from samclips.core.db import Base


def utcnow() -> datetime:
    """Current time in UTC (used as the default for created/updated columns)."""
    return datetime.now(UTC)


class Source(Base):
    """A long video we cut clips from."""

    __tablename__ = "sources"

    # --- Identity + where it came from ---
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20), default="unknown")  # youtube | drive | direct | local
    title: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- Files on disk (inside C:\SamClipsData\sources\<id>\) ---
    video_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcript_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- Video facts filled in after download ---
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # --- Pipeline progress: queued → downloading → transcribing → finding_moments → rendering → done | failed
    status: Mapped[str] = mapped_column(String(30), default="queued")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    clips_wanted: Mapped[int] = mapped_column(Integer, default=5)
    # Which creator this video is of (Creator.slug) — for the Creators pages
    creator_slug: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    # --- One source has many moments ---
    moments: Mapped[list["Moment"]] = relationship(back_populates="source", cascade="all, delete-orphan")


class Moment(Base):
    """A clip-worthy time range inside a Source, plus the text Claude wrote for it."""

    __tablename__ = "moments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))

    # --- Time range in the source video (seconds) ---
    start_sec: Mapped[float] = mapped_column(Float)
    end_sec: Mapped[float] = mapped_column(Float)

    # --- Creative text: on-screen hook, post title, caption + hashtags ---
    hook: Mapped[str] = mapped_column(Text, default="")
    title: Mapped[str] = mapped_column(Text, default="")
    caption: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[list] = mapped_column(JSON, default=list)

    # --- Cold open: the payoff (punchline / big reaction) shown FIRST, then the clip plays from the start
    teaser_start: Mapped[float | None] = mapped_column(Float, nullable=True)
    teaser_end: Mapped[float | None] = mapped_column(Float, nullable=True)

    # --- Why it was picked + how good it looks (0–100) + who picked it (claude | heuristic)
    reason: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    picked_by: Mapped[str] = mapped_column(String(20), default="claude")

    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    source: Mapped[Source] = relationship(back_populates="moments")
    clips: Mapped[list["Clip"]] = relationship(back_populates="moment", cascade="all, delete-orphan")


class Clip(Base):
    """A rendered vertical video made from a Moment."""

    __tablename__ = "clips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    moment_id: Mapped[int] = mapped_column(ForeignKey("moments.id", ondelete="CASCADE"))

    # --- Output file + facts ---
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    template_name: Mapped[str] = mapped_column(String(100), default="default")
    # The Studio look it got from the look rotation ("preset:Bold" / "style:mrbeast"; None = the
    # clipper's own) — the Creator Playbook learns which looks do well per creator (PLAN E/F)
    look: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # A6 repost winners: when this clip was spread to its other platforms (tried once)
    reposted_at: Mapped[datetime | None] = mapped_column(nullable=True)

    # --- Review status: rendering → pending_review → approved | rejected  (or failed)
    status: Mapped[str] = mapped_column(String(30), default="rendering")
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    moment: Mapped[Moment] = relationship(back_populates="clips")


class Job(Base):
    """One piece of background work, picked up by `samclips worker`."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(50))  # e.g. "process_source"
    payload: Mapped[dict] = mapped_column(JSON, default=dict)

    # --- Scheduling: higher priority runs first; run_after delays retries ---
    priority: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    run_after: Mapped[datetime] = mapped_column(default=utcnow)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class LayoutProfile(Base):
    """
    Remembered screen layout of a channel (e.g. where a streamer's facecam sits).

    Streamers almost never move their webcam, so it's detected once and reused for every VOD.
    """

    __tablename__ = "layout_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_key: Mapped[str] = mapped_column(String(200), unique=True)  # e.g. "youtube:UCxxxx"
    channel_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Facecam box {"x","y","w","h","confidence","method"} or None = channel has no facecam
    facecam: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source_width: Mapped[int] = mapped_column(Integer, default=0)  # resolution the box was measured at
    source_height: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class LiveChannel(Base):
    """A channel on the live watchlist (checked every few minutes; recorded when it goes live)."""

    __tablename__ = "live_channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(Text, unique=True)  # e.g. https://www.twitch.tv/kaicenat
    platform: Mapped[str] = mapped_column(String(20))  # youtube | twitch | kick
    handle: Mapped[str] = mapped_column(String(200))
    # Style/language options passed on to every clip made from this channel
    niche: Mapped[str | None] = mapped_column(String(100), nullable=True)
    creator: Mapped[str | None] = mapped_column(String(100), nullable=True)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    # True = added by a [🔴 Record] tap for ONE stream: switched off again when that stream ends
    once: Mapped[bool | None] = mapped_column(nullable=True)
    # Joined campaign this stream is recorded for (Record tap on a campaign's live alert) → its clips
    # follow the campaign's rules, post only where it allows, and are submitted to it
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="idle")  # idle | live | recording | error
    last_checked: Mapped[datetime | None] = mapped_column(nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class LiveSession(Base):
    """One recording of one live stream."""

    __tablename__ = "live_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("live_channels.id", ondelete="CASCADE"))
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    folder: Mapped[str] = mapped_column(Text)  # C:\SamClipsData\recordings\<id>\
    status: Mapped[str] = mapped_column(String(20), default="recording")  # recording | ended | error
    # Campaign the recording was made for (copied from the channel when it starts; None = no campaign)
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)
    chat_messages: Mapped[int] = mapped_column(Integer, default=0)
    spikes: Mapped[int] = mapped_column(Integer, default=0)
    clips_queued: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ClaudeCall(Base):
    """Log of each headless Claude call, so we can see how much of the plan we use."""

    __tablename__ = "claude_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    purpose: Mapped[str] = mapped_column(String(100))  # e.g. "find_moments"
    model: Mapped[str] = mapped_column(String(50))
    ok: Mapped[bool] = mapped_column(default=True)
    duration_sec: Mapped[float] = mapped_column(Float, default=0.0)
    input_chars: Mapped[int] = mapped_column(Integer, default=0)
    # Claude reports an equivalent API cost even on a subscription — useful as a "usage" number
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Campaign(Base):
    """
    A clipping campaign found by Campaign Scout on one of the clipping sites (PLAN Phase 4).
    One row per campaign; refreshed on every scan (last_seen), "gone" once it's no longer listed.
    """

    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site: Mapped[str] = mapped_column(String(30))  # contentrewards | vyro | clipster | promotefun | clipstake
    key: Mapped[str] = mapped_column(String(300), unique=True)  # site + url or title (dedupe key)
    title: Mapped[str] = mapped_column(Text)
    creator: Mapped[str | None] = mapped_column(Text, nullable=True)  # who gets clipped / the brand
    organizer: Mapped[str | None] = mapped_column(Text, nullable=True)  # agency that runs it (Reach, ...)
    kind: Mapped[str] = mapped_column(String(20), default="clipping")  # clipping | logo | music | ugc | other
    pay_model: Mapped[str] = mapped_column(String(20), default="cpm")  # cpm | pool | per_post | other
    rate_per_1k: Mapped[float | None] = mapped_column(Float, nullable=True)  # advertised, before the site fee
    pool_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    spent_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # How many clippers joined (as the site shows it; Content Rewards cards) — the competition
    clippers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # What the campaign is about (site text) and when it launched (exact on Content Rewards)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    launched_at: Mapped[datetime | None] = mapped_column(nullable=True)
    platforms: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)  # niche tags: gta, ishowspeed, podcast, ...
    gambling: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | locked | application | gone
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    age_text: Mapped[str | None] = mapped_column(String(40), nullable=True)  # "2d", "1w" as the site shows it
    score: Mapped[float] = mapped_column(Float, default=0.0)  # 0–100 fit for us (scout/score.py)
    score_why: Mapped[str] = mapped_column(Text, default="")
    alerted: Mapped[bool] = mapped_column(default=False)  # Telegram alert already sent
    creator_slug: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)  # Creator it's about
    # The campaign's rules, read from its page + linked rules doc by Claude (scout/brief.py)
    brief: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    brief_at: Mapped[datetime | None] = mapped_column(nullable=True)
    joined_at: Mapped[datetime | None] = mapped_column(nullable=True)  # when we joined it on the site
    # When you LEFT it (🚪 Leave): hidden from Campaigns, Discover and alerts for good, even if listed again
    left_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # Content Rewards "Clip limit reached" (too many clips waiting for the brand's approval): set when a
    # submit hits it → its posts are HELD (a post submitted later than 30 min can never count); checked
    # again every hour (submitter.check_limit_job), cleared when "Submit clip" is back
    submit_limit_at: Mapped[datetime | None] = mapped_column(nullable=True)
    submit_limit_checked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # the card's picture on the site
    # Channels this campaign's clips go to (Channel.slug list; empty = by niche, the one with most room)
    channel_slugs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Budget guard (services/automation.py, A4): when it was stopped (budget used / ended / locked)
    budget_stop_at: Mapped[datetime | None] = mapped_column(nullable=True)
    first_seen: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(default=utcnow)


class Creator(Base):
    """
    A creator/streamer we clip (Kai Cenat, IShowSpeed, ...) — groups their videos, clips and
    campaigns on the dashboard's Creators pages.
    """

    __tablename__ = "creators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)  # "kai-cenat"
    name: Mapped[str] = mapped_column(String(120))  # "Kai Cenat"
    # Other ways the name is written (matched in campaign titles / channel handles): "kaicenat", "kai"
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    niche: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # Profile picture cached in <data>/avatars/<slug>.jpg (YouTube avatar, else a campaign picture)
    avatar_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Their stream channel URLs (Twitch / Kick / YouTube), found by live/campaign_watch.py; editable
    stream_channels: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Live alerts for this creator ("is live → Record?"): empty = on (default), False = switched off
    live_alerts: Mapped[bool | None] = mapped_column(nullable=True)
    # Creator Playbook (services/playbook.py, PLAN F): what works for them, rebuilt weekly from our
    # posts + reviews; your own notes go to Claude with every video of this creator
    playbook: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    playbook_at: Mapped[datetime | None] = mapped_column(nullable=True)
    playbook_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Viral signature (services/viral.py, PLAN H): what the viral clips you handed in have in common
    viral_signature: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Channel(Base):
    """
    A themed group of our social accounts (PLAN 4.1), e.g. "GTA 6 Moments" on TikTok + YouTube + IG.
    Clips are posted to a channel's accounts; campaigns of its niche go to it.
    """

    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)  # also its bot browser folder: browser/<slug>
    name: Mapped[str] = mapped_column(String(120))
    niche: Mapped[str | None] = mapped_column(String(60), nullable=True)  # "gta"
    posts_per_day: Mapped[int] = mapped_column(Integer, default=4)  # per account
    min_gap_min: Mapped[int] = mapped_column(Integer, default=90)  # between two posts on one account
    window_start: Mapped[int] = mapped_column(Integer, default=10)  # posting hours (local), 10:00 …
    window_end: Mapped[int] = mapped_column(Integer, default=23)  # … 23:00 (only for audience "local")
    # Who we post for → posting windows in THEIR time zones (posting/audiences.py): tier1 | us | uk | au | local
    audience: Mapped[str | None] = mapped_column(String(20), nullable=True, default="tier1")
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Account(Base):
    """One social account of a channel (TikTok / YouTube / Instagram / X)."""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"))
    platform: Mapped[str] = mapped_column(String(20))  # tiktok | youtube | instagram | x
    handle: Mapped[str] = mapped_column(String(120))  # "@gta6moments"
    # tiktok/instagram/x post through the channel's bot browser; youtube through the official API
    status: Mapped[str] = mapped_column(String(20), default="warming")  # warming | active | paused | logged_out
    # The platform refuses uploads until then (YouTube "Daily upload limit reached" on an unverified
    # channel → 24 h): no post of this account is scheduled before it
    blocked_until: Mapped[datetime | None] = mapped_column(nullable=True)
    # --- Auto-brake (posting/limits.py): the platform pushed back → our own pause + a halved limit ---
    braked_until: Mapped[datetime | None] = mapped_column(nullable=True)  # no posts before this
    braked_at: Mapped[datetime | None] = mapped_column(nullable=True)  # when the last brake started
    brake_reason: Mapped[str | None] = mapped_column(Text, nullable=True)  # why (shown on the Accounts page)
    daily_cap: Mapped[int | None] = mapped_column(Integer, nullable=True)  # halved limit; None = the tier's
    cap_raised_at: Mapped[datetime | None] = mapped_column(nullable=True)  # last weekly +1
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Post(Base):
    """
    One clip going out on one account (PLAN Phase 6c): scheduled → posting → posted (or failed /
    cancelled / blocked by the duplicate guard). Its link is what gets submitted to the campaign.
    """

    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clip_id: Mapped[int] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    # When a REAL upload attempt started; cleared when it ends. Still set on the next attempt = the
    # last one was cut off (crash / restart) → check the platform before uploading again (no doubles)
    attempt_at: Mapped[datetime | None] = mapped_column(nullable=True)
    platform: Mapped[str] = mapped_column(String(20))
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # campaign it's made for
    status: Mapped[str] = mapped_column(String(20), default="scheduled")
    scheduled_at: Mapped[datetime] = mapped_column()  # UTC
    posted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    post_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    caption: Mapped[str] = mapped_column(Text, default="")  # post text incl. hashtags
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Where the clip came from: ai | live | telegram | studio (posting/accounts.py) — the per-account
    # daily counter splits AI vs manual on it; every origin shares the same limits
    origin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # --- Latest numbers from the tracker (PLAN 6h, tracker/service.py); history in PostStat ---
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    likes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stats_at: Mapped[datetime | None] = mapped_column(nullable=True)  # when they were last read
    stats_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # why the last read failed


class PostStat(Base):
    """One reading of a post's numbers (views over time → charts, '24 h gain' in the daily summary)."""

    __tablename__ = "post_stats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    taken_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class Payout(Base):
    """
    Money actually received from a clipping site (typed in by the user: dashboard or
    `samclips earnings add`). Estimated earnings come from views × campaign rate (tracker/earnings.py).
    """

    __tablename__ = "payouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site: Mapped[str] = mapped_column(String(30))  # contentrewards | vyro | …
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amount_usd: Mapped[float] = mapped_column(Float)
    note: Mapped[str] = mapped_column(Text, default="")
    paid_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Submission(Base):
    """A posted clip's link submitted to its campaign on the clipping site (PLAN Phase 6g)."""

    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"))
    campaign_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | submitted | failed | manual
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # Filled by the tracker later: the site's verdict on the clip
    review_status: Mapped[str | None] = mapped_column(String(20), nullable=True)  # approved | rejected | …
