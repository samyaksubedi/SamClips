"""
posting/publisher.py — publish scheduled posts when their time comes (PLAN Phase 6d–f, 6e TikTok).

    queue_due()        (worker, every minute) scheduled posts whose time has come → `publish_post` jobs
    publish(post_id)   run the platform's poster: Instagram + TikTok (channel bot browser) · YouTube (API →
                       Studio fallback)

Results:
    posted     link saved, Telegram "✅ Posted"; campaign clips are then submitted (posting/submitter.py)
    dry_run    setting posting_dry_run=true: everything filled in, stopped before Share/Publish,
               screenshot to Telegram — nothing is published
    failed     reason saved + Telegram; a logged-out account is marked so nothing else posts to it

Self-healing: see publish() — a changed page is repaired, proven by a dry run, then retried.
"""

import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from samclips.config import get_settings
from samclips.core.db import session_scope
from samclips.core.jobs import job_handler
from samclips.core.models import Account, Campaign, Channel, Clip, Job, Moment, Post
from samclips.services.browser.session import BrowserBusy, NoRAM
from samclips.services.notify import messages
from samclips.services.notify.telegram import notify, notify_photo
from samclips.services.posting import instagram, limits, links, tiktok, youtube
from samclips.services.posting.instagram import DryRun, PostError
from samclips.services.posting.links import LinkPending

log = logging.getLogger(__name__)


OVERDUE_MIN = 15  # a post this late (paused / worker down / laptop asleep) → re-space, don't burst


def queue_due() -> int:
    """
    Due scheduled posts → publish jobs (status 'posting' so they're never queued twice).
    Posts that are LONG overdue (SamClips was paused, the worker was down, the laptop slept) would all
    go out back to back — so then every scheduled post is re-spaced from now first (10–15 min apart).
    """
    from samclips.services.posting import scheduler

    now = datetime.now(UTC).replace(tzinfo=None)
    with session_scope() as s:
        late = s.scalar(select(Post.id).where(
            Post.status == "scheduled", Post.scheduled_at <= now - timedelta(minutes=OVERDUE_MIN)
        ).limit(1))  # fmt: skip
    if late:
        moved = scheduler.reschedule_all()
        log.info("Posts were overdue (paused / worker down) → %d post(s) re-spaced from now", moved)
        return 0
    with session_scope() as s:
        due = s.scalars(select(Post).where(Post.status == "scheduled", Post.scheduled_at <= now)).all()
        for p in due:
            p.status = "posting"
            s.add(Job(type="publish_post", payload={"post_id": p.id}, priority=18, max_attempts=1))
        ids = [p.id for p in due]
    return len(ids)


@job_handler("publish_post")
def publish_job(payload: dict) -> None:
    publish(int(payload["post_id"]))


SCRIPT_OF = {
    "instagram": "instagram",
    "youtube": "youtube_studio",
    "tiktok": "tiktok",
}  # healing script names per platform


def publish(post_id: int, dry_run: bool | None = None, *, _healing_retry: bool = False) -> str | None:
    """
    Publish one post now. Returns its URL (None for a dry run / failure).

    Self-healing (browser/healing.py): if a REAL post hits a changed page and Claude repairs the
    missing element, the post stops before doing anything risky → a dry run of the same post checks
    every step with the repair → only if it passes, the fix is confirmed and the real post retried.
    """
    from samclips.services.browser import healing

    dry = get_settings().posting_dry_run if dry_run is None else dry_run
    try:
        return _publish(post_id, dry)
    except healing.Healed as h:
        if _healing_retry:  # a second repair during the retry → give up (don't loop)
            _fail_post(post_id, f"page changed again while retrying ({h})")
            return None
        log.warning("Post #%d: %s — checking with a dry run", post_id, h)
        ok = _check_repair(post_id, h)
        if not ok:
            _fail_post(post_id, f"repaired '{h.key}' but the dry-run check failed — see the screenshot")
            return None
        facts = [
            ("🔧", f"{h.script}: {h.key} → {h.selector}"),
            ("🧪", "Dry run passed with the fix"),
            ("📤", f"Retrying post #{post_id}"),
        ]
        notify(messages.build("🩹", "Fixed a changed page by itself", facts=facts))
        return publish(post_id, dry_run=False, _healing_retry=True)


def _check_repair(post_id: int, h) -> bool:  # noqa: ANN001 - healing.Healed
    """Dry-run the post with the trial fix: passes → confirm the fix; fails → discard it."""
    from samclips.services.browser import healing

    try:
        _publish(post_id, True, quiet=True)
    except healing.Healed:
        # More of the page changed: the next repair happened inside the dry run (live=False never
        # raises Healed, so this can't really happen — kept as a safety net)
        healing.discard_trials(h.script)
        return False
    with session_scope() as s:
        ok = s.get(Post, post_id).status == "dry_run"
    if ok:
        healing.confirm(h.script)
    else:
        healing.discard_trials(h.script)
    return ok


def _fail_post(post_id: int, reason: str) -> None:
    """Mark a post failed + tell the user."""
    _finish(post_id, "failed", error=reason[:500])
    notify(messages.build("❌", f"Post #{post_id} failed", facts=[("💬", reason[:250])]))


def _frame(video: Path) -> Path | None:
    """A still from the clip (at 1.5 s, when the hook text is on screen) as a PNG — None if it fails."""
    from samclips import paths
    from samclips.core.ffmpeg import run_ffmpeg

    out = paths.tmp_dir() / f"frame_{video.parent.name}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        run_ffmpeg(["-ss", "1.5", "-i", str(video), "-frames:v", "1", "-vf", "scale=540:-2", str(out)])
        return out if out.exists() else None
    except Exception:  # no frame → the message goes without a picture
        log.debug("Frame for %s failed", video, exc_info=True)
        return None


def _publish(post_id: int, dry: bool, *, quiet: bool = False) -> str | None:
    """One attempt (quiet = no Telegram for the dry-run result: used by the repair check)."""
    from samclips.services.browser import healing

    healing.take_repaired()  # start this attempt with an empty "repaired" list
    started = time.time()  # a post's link must be newer than this (posting/links.py)
    with session_scope() as s:
        post = s.get(Post, post_id)
        acc = s.get(Account, post.account_id)
        channel = s.get(Channel, acc.channel_id)
        clip = s.get(Clip, post.clip_id)
        m = s.get(Moment, clip.moment_id)
        job = {
            "platform": post.platform, "handle": acc.handle, "channel": channel.slug, "video": Path(clip.file_path),
            "caption": post.caption, "title": m.title or m.hook, "tags": list(m.hashtags or []), "clip_id": clip.id,
        }  # fmt: skip
        post.status = "posting"
        # A real attempt that was cut off last time (crash / restart mid-upload)? remember when it began
        interrupted = post.attempt_at if not dry else None
        if not dry:
            post.attempt_at = datetime.now(UTC)
    recovered = _already_live(job, interrupted) if interrupted else None
    try:
        if interrupted and not recovered and job["platform"] == "instagram":
            # Instagram can't be checked reliably → never risk a second copy of the same Reel
            raise PostError("an earlier Instagram upload was cut off — check the profile; not posting it twice")
        if recovered:
            url = recovered  # it went live last time — use that post instead of uploading again
        elif not job["video"].exists():
            raise PostError("the clip's video file is missing")
        elif job["platform"] == "instagram":
            url = instagram.post_reel(job["channel"], job["handle"], job["video"], job["caption"], dry_run=dry)
        elif job["platform"] == "tiktok":
            url = tiktok.post_video(job["channel"], job["handle"], job["video"], job["caption"], dry_run=dry)
        elif job["platform"] == "youtube":
            url = youtube.upload(job["channel"], job["video"], job["title"], job["caption"], job["tags"], dry_run=dry)
        else:
            raise PostError(f"posting to {job['platform']} isn't built yet")
    except DryRun as d:
        _finish(post_id, "dry_run", error="dry run — nothing published")
        # Repairs made during a passing dry run are proven → confirm them
        repaired = healing.take_repaired()
        if repaired:
            healing.confirm(SCRIPT_OF.get(job["platform"], job["platform"]))
        if quiet:
            return None
        # What WOULD be posted (YouTube's API dry run has no page to screenshot → the text is the proof)
        youtube_api = job["platform"] == "youtube" and d.screenshot.suffix != ".png"
        caption = messages.build(
            "🧪", f"Dry run · {job['platform']} {job['handle']}",
            headline=f"Title: {job['title']}" if job["platform"] == "youtube" else None,
            facts=[("🎬", f"Clip #{job['clip_id']}"),
                   ("📝", (job["caption"] or "⚠️ EMPTY caption")[:300]),
                   # YouTube tags are hidden search keywords (the #hashtags are in the description above)
                   ("🔎", f"Hidden tags: {', '.join(job['tags'][:15])}" if job["platform"] == "youtube" and job["tags"]
                    else None),
                   ("✋", "YouTube API: everything ready, upload not sent — nothing went public" if youtube_api
                    else "Stopped before the final Post/Share click — nothing went public"),
                   ("🩹", f"Fixed by itself: {', '.join(k for _s, k, _x in repaired)}" if repaired else None)],
            note="When this looks right: Settings → Posting → Dry run off (dashboard or Telegram /settings).",
        )  # fmt: skip
        # Picture: the browser screenshot; the YouTube API has no page → a frame of the clip instead
        picture = d.screenshot if d.screenshot.suffix == ".png" and d.screenshot.exists() else _frame(job["video"])
        if picture is None or not notify_photo(picture, caption):
            notify(caption)
        return None
    except healing.Healed:
        raise  # a real post needed a repair → publish() runs the dry-run check
    except LinkPending as exc:
        # It's LIVE, only its link wasn't seen yet → keep looking (~12 min), then carry on as posted
        _finish(post_id, "posted", error=f"link pending — {exc}")
        url = links.resolve(job["platform"], job["channel"], job["handle"], youtube._short_title(job["title"]),
                            since=started)  # fmt: skip
        if not url:
            _finish(post_id, "posted", error="posted, but its link was never found")
            profile = (f"https://www.tiktok.com/@{job['handle'].lstrip('@')}" if job["platform"] == "tiktok"
                       else f"https://www.youtube.com/@{job['handle'].lstrip('@')}/shorts")  # fmt: skip
            notify(messages.build(
                "⚠️", f"Posted, but no link · {job['platform']} {job['handle']}",
                facts=[("🎬", f"Clip #{job['clip_id']}"), ("💬", "It's live, but its link never showed up"),
                       ("📨", "A campaign clip? Submit it by hand from your profile (within 30 min of posting)")],
                link=("Open profile", profile),
            ))  # fmt: skip
            return None
    except youtube.UploadLimit as exc:
        _upload_limit(post_id, job, str(exc))
        return None
    except (NoRAM, BrowserBusy) as exc:
        # Not the post's fault: the laptop is short on RAM / the browser is busy → try again in 20 min
        with session_scope() as s:
            post = s.get(Post, post_id)
            post.status, post.error = "scheduled", f"retrying in 20 min: {exc}"[:500]
            post.attempt_at = None  # nothing was uploaded — the next try is a normal one
            post.scheduled_at = datetime.now(UTC) + timedelta(minutes=20)
        log.warning("Post #%d postponed 20 min: %s", post_id, exc)
        return None
    except Exception as exc:
        reason = str(exc)[:500]
        _finish(post_id, "failed", error=reason, logged_out="logged out" in reason)
        if quiet:  # the repair check reports its own result
            log.warning("Post #%d: dry-run check failed: %s", post_id, reason)
            return None
        # The platform pushing back (action block, "try again later", rate limit) → brake this account:
        # 48 h without posts + a halved daily limit (posting/limits.py) — its own message replaces ❌
        if not dry and limits.is_block_error(reason):
            with session_scope() as s:
                post = s.get(Post, post_id)
                # The upload was refused → the post goes back on the schedule; brake() re-spaces it
                # behind the brake together with the account's other posts
                post.status, post.error = "scheduled", f"platform pushed back: {reason}"[:500]
                account_id = post.account_id
            if not limits.brake(account_id, reason):
                from samclips.services.posting import scheduler

                scheduler.reschedule_all()  # brake already running → just re-space this post behind it
            return None
        notify(messages.build("❌", f"Post failed · {job['platform']} {job['handle']}",
                              facts=[("🎬", f"Clip #{job['clip_id']}"), ("💬", reason[:250])]))  # fmt: skip
        log.exception("Post #%d failed", post_id)
        return None
    _finish(post_id, "posted", url=url)
    # Made for a campaign → submit the link right away (Content Rewards: within 30 min)
    from samclips.services.posting import submitter

    submitter.queue(post_id)
    # Clips not made for a campaign can be taken down everywhere with one tap (+ a confirm step)
    from samclips.services.posting import deleter

    buttons = None
    if not deleter.campaign_linked(job["clip_id"]):
        buttons = [[{"text": "🗑 Delete everywhere", "callback_data": f"dx:{job['clip_id']}"}]]
    # A campaign whose disclosure is a platform toggle ("paid partnership label") → we can't tick it,
    # so the "Posted" message says to switch it on for this post (it's never typed into the caption)
    label = _label_disclosure(post_id)
    notify(messages.build("✅", f"Posted · {job['platform']} {job['handle']}",
                          facts=[("🎬", f"Clip #{job['clip_id']}"),
                                 ("⚠️", f"Turn on the {label} on this post (campaign rule)" if label else None)],
                          link=("Open post", url)),
           buttons=buttons)  # fmt: skip
    return url


def _label_disclosure(post_id: int) -> str | None:
    """The campaign's toggle-type disclosure ("paid partnership label") for this post, else None."""
    from samclips.services.scout.brief import disclosure_kind

    with session_scope() as s:
        post = s.get(Post, post_id)
        camp = s.get(Campaign, post.campaign_id) if post and post.campaign_id else None
        brief = (camp.brief or {}) if camp else {}
    disclosure = (brief.get("disclosure") or "").strip()
    if not disclosure:
        return None
    kind = brief.get("disclosure_type") or disclosure_kind(disclosure)
    return disclosure if kind == "label" else None


UPLOAD_LIMIT_RECHECK_H = 3  # YouTube's cap resets within 24 h; verifying the channel can lift it sooner


def _upload_limit(post_id: int, job: dict, why: str) -> None:
    """
    The platform's daily upload cap (YouTube): this account gets no posts for UPLOAD_LIMIT_RECHECK_H —
    then the next post tries again (a refused upload leaves nothing behind), so a lifted cap (verified
    channel, new day) is noticed within hours. Instagram / TikTok go on. Told once.
    """
    from samclips.services.posting import scheduler

    with session_scope() as s:
        post = s.get(Post, post_id)
        acc = s.get(Account, post.account_id)
        # Told once per episode: a re-check that's refused again (block just ran out) stays quiet
        last = acc.blocked_until.replace(tzinfo=UTC) if acc.blocked_until else None
        first = last is None or last < datetime.now(UTC) - timedelta(hours=24)
        acc.blocked_until = datetime.now(UTC) + timedelta(hours=UPLOAD_LIMIT_RECHECK_H)
        post.status, post.error, post.attempt_at = "scheduled", why, None
        until = acc.blocked_until
    scheduler.reschedule_all()  # this account's posts land after `until` (scheduler honours blocked_until)
    if first:
        from samclips.core.timefmt import day_clock

        notify(messages.build(
            "⏸", f"{job['platform'].title()} daily upload limit · {job['handle']}",
            facts=[("💬", why),
                   ("🗓", f"{job['platform'].title()} posts wait — trying again {day_clock(until)}, "
                         f"then every {UPLOAD_LIMIT_RECHECK_H} h until it's lifted"),
                   ("✅", "Instagram and TikTok keep posting"),
                   ("🔓", "Lift it for good: verify the channel by phone (youtube.com/verify)")],
        ))  # fmt: skip


def _already_live(job: dict, since: datetime) -> str | None:
    """After a cut-off upload: did it go live anyway? TikTok (Studio's post list) / YouTube (by title)."""
    started = (since.replace(tzinfo=UTC) if since.tzinfo is None else since).timestamp()
    try:
        if job["platform"] == "tiktok":
            return links.find_tiktok(job["channel"], job["handle"], started)
        if job["platform"] == "youtube":
            return links.youtube_by_title(job["handle"], youtube._short_title(job["title"]))
    except Exception:  # noqa: BLE001 - can't tell → upload normally (TikTok / YouTube only)
        log.warning("Couldn't check whether the cut-off %s upload went live", job["platform"], exc_info=True)
    return None


def _finish(
    post_id: int, status: str, *, url: str | None = None, error: str | None = None, logged_out: bool = False
) -> None:
    with session_scope() as s:
        post = s.get(Post, post_id)
        post.status, post.post_url, post.error = status, url, error
        post.attempt_at = None  # this attempt is over (an interrupted one never gets here)
        if status == "posted":
            post.posted_at = datetime.now(UTC)
        if logged_out:
            s.get(Account, post.account_id).status = "logged_out"
