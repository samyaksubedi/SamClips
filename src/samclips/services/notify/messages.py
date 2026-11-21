"""
notify/messages.py — every Telegram message SamClips sends, in ONE consistent, easy-to-read layout.

Layout (Telegram HTML):

    🎯 <b>Title line</b>              ← icon + bold title (what happened)

    <b>The main thing</b>             ← e.g. campaign name / clip hook (optional)

    💰  value                         ← short "icon  value" lines, one fact per line
    👤  value

    <i>small note</i>                 ← what to do next (optional)
    Open →                            ← link (optional)

Rules: one fact per line, blank lines between blocks, nothing long on one line,
all dynamic text HTML-escaped (titles from websites can contain < & >).
"""

import html
import re
from typing import Any

from samclips.core.timefmt import day_clock

# Facts: (icon, text) — falsy text is skipped, so callers can pass optional facts directly
Fact = tuple[str, Any]


def esc(value: Any) -> str:
    """Make any text safe inside Telegram HTML."""
    return html.escape(str(value), quote=False)


def build(
    icon: str,
    title: str,
    *,
    headline: str | None = None,
    facts: list[Fact] | None = None,
    sections: list[tuple[str, list[str]]] | None = None,
    note: str | None = None,
    link: tuple[str, str] | None = None,
) -> str:
    """Assemble one message in the standard layout (see module docstring).

    `sections` = titled bullet lists, e.g. [("✅ Do", ["Add #ad", "15–60 s"])] (empty ones skipped).
    """
    blocks = [f"{icon} <b>{esc(title)}</b>"]
    if headline:
        blocks.append(f"<b>{esc(headline)}</b>")
    lines = [f"{i}  {esc(t)}" for i, t in (facts or []) if t not in (None, "", [])]
    if lines:
        blocks.append("\n".join(lines))
    for heading, items in sections or []:
        if items:
            blocks.append(f"<b>{esc(heading)}</b>\n" + "\n".join(f"•  {esc(x)}" for x in items[:8]))
    tail = []
    if note:
        tail.append(f"<i>{esc(note)}</i>")
    if link and link[1].startswith(("http://", "https://")) and "127.0.0.1" not in link[1]:
        tail.append(f'<a href="{html.escape(link[1], quote=True)}">{esc(link[0])} →</a>')
    if tail:
        blocks.append("\n".join(tail))
    return "\n\n".join(blocks)


def _money(x: float | None) -> str:
    """$10,000 / $885 / $2.5."""
    if x is None:
        return ""
    return f"${x:,.0f}" if x >= 100 else f"${x:g}"


DASHBOARD = "Dashboard on the laptop: 127.0.0.1:8000"


# ---------------------------------------------------------------- clips


def clips_ready(count: int, video: str, hook: str | None, score: float | None, waiting: int) -> str:
    """A video you added finished."""
    return build(
        "🎬",
        f"{count} new clip{'s' if count != 1 else ''} ready",
        headline=video[:90],
        facts=[
            ("⭐", f"Best: “{hook}” · score {score:.0f}" if hook and score is not None else None),
            ("📥", f"{waiting} waiting for review"),
        ],
        note=DASHBOARD + "/review",
    )


def live_clips(streamer: str, hook: str | None, score: float | None, waiting: int) -> str:
    """Digest for live clips (only when clip previews are off)."""
    return build(
        "🔴",
        f"New live clips · {streamer}",
        facts=[
            ("⭐", f"Best: “{hook}” · score {score:.0f}" if hook and score is not None else None),
            ("📥", f"{waiting} waiting for review"),
        ],
        note=DASHBOARD + "/review",
    )


def clip_caption(info: dict, status: str | None = None) -> str:
    """Caption under a clip preview video (status added after a button press)."""
    tags = []
    if info.get("detector"):
        tags.append({"chat": "chat spike", "audio": "audio spike", "sweep": "Claude sweep"}.get(info["detector"], ""))
    if info.get("picked_by") == "gemini":
        tags.append("Gemini pick")
    text = build(
        "🎬",
        f"Clip #{info['id']} · score {info['score']:.0f} · {info['duration']:.0f}s",
        headline=f"“{info['hook']}”" if info.get("hook") else None,
        facts=[
            ("📝", info.get("title")),
            ("🏷", " · ".join(t for t in tags if t)),
            # Live sources are named "<streamer> live · chat 3.3x · …" → just the streamer part
            ("📺", str(info.get("source", "")).split(" · ")[0][:80]),
        ],
    )
    if status:
        text += f"\n\n<b>{esc(status)}</b>"
    return text[:1024]  # Telegram's caption limit


# ---------------------------------------------------------------- live


def live_started(streamer: str, stream_title: str) -> str:
    return build(
        "🔴",
        f"{streamer} is live",
        headline=stream_title[:100],
        facts=[("🎥", "Recording + clipping"), ("📲", "Clips arrive here as they're made")],
    )


def stream_ended(streamer: str, clip_jobs: int) -> str:
    return build("⏹", f"{streamer} stream ended", facts=[("✂️", f"{clip_jobs} clip job(s) from this stream")])


def disk_low(free_gb: float, streamer: str) -> str:
    return build(
        "💾",
        "Disk almost full",
        facts=[("📉", f"{free_gb:.0f} GB free"), ("⏹", f"Stopped recording {streamer}")],
        note="Free some space on C:, then recording restarts by itself.",
    )


# ---------------------------------------------------------------- system


def job_failed(job_id: int, job_type: str, reason: str) -> str:
    return build(
        "❌",
        f"Job #{job_id} failed",
        facts=[("⚙️", job_type.replace("_", " ")), ("💬", reason[:250])],
        note="It won't retry. Check the Jobs page.",
    )


def paused(what: str) -> str:
    """AI usage limit or YouTube rate limit."""
    if what == "codex":
        return build("⏸", "Codex limit reached", facts=[("⏳", "Jobs paused, retrying every 30 min")],
                     note="Nothing is lost — they continue automatically.")  # fmt: skip
    if what == "claude":
        return build("⏸", "Claude limit reached", facts=[("⏳", "Jobs paused, retrying every 30 min")],
                     note="Nothing is lost — they continue automatically.")  # fmt: skip
    if what == "both":
        return build("⏸", "Claude + Codex both limited", facts=[("⏳", "Jobs paused, retrying every 30 min")],
                     note="Nothing is lost — they continue automatically.")  # fmt: skip
    return build("⏸", "YouTube is rate-limiting", facts=[("⏳", "Downloads paused, retrying in 30 min")],
                 note="Normal after many downloads — it continues automatically.")  # fmt: skip


def ai_switched_to_codex(claude_says: str) -> str:
    """Claude hit its 5-hour / weekly limit → Codex took over."""
    facts = [("🤖", "Codex is answering for now"), ("🔁", "Claude is retried every 30 min")]
    if claude_says:
        facts.insert(0, ("⏳", claude_says))
    return build("🔀", "Claude limit — switched to Codex", facts=facts,
                 note="Jobs keep running, nothing paused.")  # fmt: skip


def ai_back_to_claude() -> str:
    """Claude answers again after a limit → Codex steps back."""
    return build("✅", "Claude is back", note="AI tasks run on Claude again.")


def low_ram(free_gb: float, total_gb: float, biggest: str, where: str = "") -> str:
    return build(
        "⚠️",
        "Low memory",
        facts=[
            ("📉", f"{free_gb:.1f} GB free of {total_gb:.0f} GB"),
            ("🔝", f"Biggest: {biggest}"),
            ("⚙️", f"While: {where}" if where else None),
        ],
        note="Close some browser tabs or apps. Optional jobs are waiting.",
    )


def connected() -> str:
    return build("✅", "SamClips is connected", facts=[("📲", "Alerts and clip previews will arrive here")])


def test(text: str) -> str:
    return build("🧪", "Test message", facts=[("💬", text)])


# ---------------------------------------------------------------- browser jobs


def ask_blocked() -> str:
    return build(
        "🛑",
        "Gemini Ask paused",
        facts=[("🤖", "Google shows “unusual traffic / I'm not a robot”")],
        note="Run `samclips browser login ask` and tick it yourself, or wait a few hours.",
    )


def ask_logged_out() -> str:
    """The `ask` bot browser lost its Google login → clips go on with Claude alone."""
    return build(
        "🔑",
        "Gemini Ask logged out",
        facts=[("🎬", "YouTube clips continue with Claude's picks only")],
        note="Run `samclips browser login ask` and sign in to Google again.",
    )


def scout_logged_out(site: str) -> str:
    return build(
        "🔑",
        f"Logged out of {site}",
        facts=[("🔍", "Campaign Scout can't read it")],
        note="Run `samclips browser login hub` and sign in again.",
    )


# ---------------------------------------------------------------- campaigns


def campaign(site_name: str, fee: float, c: Any) -> str:
    """A strong new campaign found by Campaign Scout (`c` = Campaign row). Sent as the caption of its card."""
    if c.pay_model == "pool" and c.pool_usd:
        pay = f"{_money(c.pool_usd)} pool, split by views"
    elif c.rate_per_1k:
        # what 100K views would pay after the site's fee — the number that matters
        pay = f"{_money(c.rate_per_1k)} per 1K views → 100K views ≈ {_money(c.rate_per_1k * 100 * (1 - fee))}"
    else:
        pay = "see campaign page"
    left = ""
    brief = getattr(c, "brief", None) or {}
    if c.budget_usd:
        remaining = max(0.0, c.budget_usd - (c.spent_usd or 0))
        left = f"{_money(remaining)} of {_money(c.budget_usd)} left ({remaining / c.budget_usd:.0%})"
    elif c.pay_model == "pool" and c.pool_usd:
        # pools have no "spent" counter: the whole pot is split by views when the campaign ends
        left = f"All {_money(c.pool_usd)} still to share · paid out when it ends"
        if brief.get("qualify_total_views"):
            left += f" · needs {brief['qualify_total_views']:,.0f} total views to qualify"
    who = " · ".join(x for x in (c.creator, c.organizer) if x)
    # Competition: how many clippers joined (+ for a pool, what that is per clipper)
    crowd = ""
    if getattr(c, "clippers", None):
        crowd = f"{c.clippers:,} clippers joined"
        if c.pay_model == "pool" and c.pool_usd:
            crowd += f" · ≈ {_money(c.pool_usd / c.clippers)} each if split evenly"
    kind = {"clipping": "Clipping", "logo": "Logo / brand", "music": "Music", "ugc": "UGC"}.get(c.kind, "Other")
    return build(
        "🎯",
        f"New campaign · fit {c.score:.0f}/100",
        headline=c.title[:120],
        facts=[
            ("💰", pay),
            ("📊", left),
            ("👥", crowd),
            ("👤", who),
            ("🎬", kind),
            ("📱", ", ".join(c.platforms or [])),
            ("🌐", f"{site_name} · {f'{fee:.0%} fee' if fee else 'no fee'}"),
            ("🕒", f"launched {c.age_text} ago" if c.age_text else None),
        ],
        sections=[(f"✨ Why fit {c.score:.0f}/100", fit_lines(c.score_why or "", budget_known=bool(c.budget_usd)))],
        note="Tap Read rules and I'll send the Do / Don't list.",
    )


_WHY = re.compile(
    r"fit (?P<fit>\d+) \((?P<words>[^)]*)\) · (?P<kind>\w+) (?P<kpts>[+-]\d+) · pay (?P<pay>\d+)"
    r" · left (?P<left>\d+) · fresh (?P<fresh>\d+)"
)


def fit_lines(why: str, budget_known: bool = True) -> list[str]:
    """
    The fit score's parts in plain words (scout/extract.py `score`):
    'fit 45 (gta, kai cenat) · clipping +15 · pay 20 · left 5 · fresh 10' →
    ['Your niche: gta, kai cenat — 45/45', 'Clipping campaign — +15', 'Pay — 20/20', …]
    """
    m = _WHY.match(why)
    if not m:
        return [why] if why else []
    left = int(m["left"])
    return [
        f"Your niche: {m['words']} — {m['fit']}/45" if m["words"] != "none" else "Not your niche — 0/45",
        f"{m['kind'].capitalize()} campaign — {m['kpts']}",
        f"Pay (after the site's fee) — {m['pay']}/20",
        f"Budget left — {left}/10" if budget_known else "Budget left — 5/10 (the site doesn't show it)",
        "New (launched ≤ 2 days ago) — 10/10" if m["fresh"] == "10" else "Older than 2 days — 0/10",
    ]


def campaigns_more(count: int, site_name: str) -> str:
    return build("🎯", f"{count} more good campaigns on {site_name}", note="See the Campaigns page on the dashboard.")


def campaign_brief(campaign_id: int, title: str, site_name: str, b: dict, joined: bool) -> str:
    """A campaign's rules as a checklist (scout/brief.py)."""
    length = ""
    if b.get("min_clip_sec") or b.get("max_clip_sec"):
        length = f"{b.get('min_clip_sec') or '?'}–{b.get('max_clip_sec') or '?'} s clips"
    views = []
    if b.get("min_views_per_clip"):
        views.append(f"{b['min_views_per_clip']:,.0f} views per clip to count")
    if b.get("qualify_total_views"):
        views.append(f"{b['qualify_total_views']:,.0f} total to qualify")
    return build(
        "📋",
        f"Campaign rules · #{campaign_id}",
        headline=title[:120],
        facts=[
            ("📝", b.get("summary")),
            ("🌐", f"{site_name} · {'joined ✓' if joined else 'not joined yet'}"),
            ("📱", ", ".join(b.get("platforms") or [])),
            ("⏱", length),
            ("👁", " · ".join(views)),
            ("🏷", " ".join(b.get("required_tags") or [])
                   + (" (only these hashtags)" if b.get("hashtag_policy") == "only_required" else "")
                   + (f" (max {int(b['max_hashtags'])} hashtags)" if b.get("max_hashtags") else "")),
            ("💬", f'Caption: "{b["exact_caption"]}"' if b.get("exact_caption") else None),
            ("🔤", f"In the title: {' '.join(b['title_tags'])}" if b.get("title_tags") else None),
            # Label disclosures are a platform toggle we can't tick → the user switches it on per post
            ("⚠️", (f"Disclosure: {b['disclosure']} — a toggle, you switch it on per post"
                    if b.get("disclosure_type") == "label" else f"Disclosure: {b['disclosure']}")
             if b.get("disclosure") else None),
            ("📅", f"Max {b['posts_per_day_limit']:.0f} posts a day" if b.get("posts_per_day_limit") else None),
            (
                "⏰",
                f"Submit within {b['submit_within_min']:.0f} min of posting" if b.get("submit_within_min") else None,
            ),
            ("🎬", f"{len(b.get('source_videos') or [])} footage link(s)" if b.get("source_videos") else None),
        ],
        sections=[
            ("✅ Do", b.get("must_do") or []),
            ("🚫 Don't", b.get("must_not") or []),
            # Rules SamClips can't follow by itself — clips made anyway won't meet them
            (
                "⛔ SamClips can't do this — clips would break these rules",
                [
                    f"{x.get('rule')} — {x.get('why')}" + (f" (you: {x['you_can']})" if x.get("you_can") else "")
                    for x in b.get("blockers") or []
                ],
            ),
            # Shared files / links SamClips can't use by itself (scout/resources.py) — worth a human look
            ("📎 Files & links to check yourself", _resource_lines(b.get("resources") or [])),
        ],
        note=_brief_note(b, joined),
    )


_RESOURCE_ICONS = {"reference_clip": "🎞", "asset": "🖼", "sound": "🎵", "community": "💬", "form": "📝",
                   "files": "📁", "rules_doc": "📄", "footage": "🎬"}  # fmt: skip


def _resource_lines(resources: list[dict]) -> list[str]:
    """'🎞 Example clip — tiktok.com/… · what it's for' for each resource SamClips doesn't use (max 10)."""
    lines = []
    for r in [x for x in resources if not x.get("handled")][:10]:
        url = (r.get("url") or "").removeprefix("https://").removeprefix("www.")
        why = r.get("purpose") or r.get("status") or ""
        lines.append(f"{_RESOURCE_ICONS.get(r.get('kind'), '🔗')} {r.get('what')}"
                     + (f" — {url}" if url else "") + (f" · {why}" if why else ""))  # fmt: skip
    return lines


def _brief_note(b: dict, joined: bool) -> str:
    """The verdict under a campaign's rules: blockers, rules still hidden until joining, or all good."""
    notes = []
    if b.get("blockers"):
        notes.append("⛔ Joining is your call: you'd have to do the ⛔ part by hand, or skip this one.")
    hidden = [f"{b[k]} {w}" for k, w in (("hidden_rules", "rules"), ("hidden_files", "files")) if b.get(k)]
    if hidden and not joined:
        notes.append(
            f"🔒 {' and '.join(hidden)} are only visible after joining — this list is incomplete. "
            "After you join, the rules are read again with them."
        )
    if not notes:
        notes.append("✅ SamClips can follow every rule here.")
    return "\n".join(notes)


def _posting_note() -> str:
    """What happens at those times: dry run (screenshot only) or a real post."""
    from samclips.config import get_settings

    if get_settings().posting_dry_run:
        return (
            "🧪 Dry run: at each time it fills the post in, stops before Post and sends you a screenshot. "
            "Nothing goes public until you turn dry run off (Settings → Posting)."
        )
    return "🚀 Real posts: they go live at these times — you get each link here."


def scheduled(clip_id: int, posts: list) -> str:
    """Where and when an approved clip will be posted (posts = Post rows)."""
    lines = []
    for p in posts:
        if p.status == "blocked":
            lines.append(("⛔", f"{p.platform}: not posted — {p.error}"))
        else:
            when = p.scheduled_at
            when = when if when.tzinfo else when.replace(tzinfo=__import__("datetime").UTC)
            lines.append(("📅", f"{p.platform}: {day_clock(when)}"))
    return build(
        "🗓",
        f"Clip #{clip_id} scheduled"
        if any(p.status == "scheduled" for p in posts)
        else f"Clip #{clip_id} not scheduled",
        facts=lines or [("ℹ️", "No accounts on this channel yet")],
        note=_posting_note(),
    )
