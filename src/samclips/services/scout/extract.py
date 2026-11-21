"""
scout/extract.py — page content → clean campaign records (Claude), plus scoring.

Claude reads the cards (robust to the sites changing their layout); our own code scores them,
so the ranking is predictable and tunable in settings.
"""

import hashlib
import json
import logging
import re

from samclips import paths
from samclips.core import claude
from samclips.services.scout.sites import Site

log = logging.getLogger(__name__)

CHUNK_CHARS = 18_000  # one Claude call per chunk of page content

SCHEMA = {
    "type": "object",
    "properties": {
        "campaigns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "creator": {"type": ["string", "null"], "description": "who gets clipped / the brand"},
                    "organizer": {"type": ["string", "null"], "description": "agency running it, e.g. Reach"},
                    "kind": {"type": "string", "enum": ["clipping", "logo", "music", "ugc", "other"]},
                    "pay_model": {"type": "string", "enum": ["cpm", "pool", "per_post", "other"]},
                    "rate_per_1k": {"type": ["number", "null"], "description": "USD per 1,000 views"},
                    "pool_usd": {"type": ["number", "null"]},
                    "budget_usd": {"type": ["number", "null"]},
                    "spent_usd": {"type": ["number", "null"]},
                    "clippers": {"type": ["integer", "null"], "description": "clippers who joined"},
                    "platforms": {"type": "array", "items": {"type": "string"}},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "gambling": {"type": "boolean"},
                    "status": {"type": "string", "enum": ["open", "locked", "application", "ended"]},
                    "url": {"type": ["string", "null"]},
                    "age_text": {"type": ["string", "null"]},
                },
                "required": ["title", "kind", "pay_model", "gambling", "status"],
            },
        }
    },
    "required": ["campaigns"],
}

PROMPT = """Below is the campaign list of the clipping site {site} (where clippers earn per view by
posting short clips). Extract EVERY campaign card as one object.

Rules:
- rate_per_1k: USD per 1,000 views. "$2/1K" → 2; "$2,000 PER 1M VIEWS" or "$2,000 / per 1M" → 2.
  "$0.50–$2/1K" → the higher number. A pool campaign usually has no rate (null).
- pool_usd: a "pool" amount ("$10K pool" → 10000). budget_usd / spent_usd from "$885 /$6.8K" →
  spent 885, budget 6800. "43% / of $10,000" paid out → budget 10000, spent 4300.
- kind: clipping (clips of a creator/show/stream/game), logo (wear/show a brand logo), music
  (use a song/sound), ugc (make your own content), other.
- tags: short lower-case niche tags from the title/creator: e.g. "gta 6", "ishowspeed", "kai cenat",
  "streamer", "podcast", "movie", "anime", "music", "sports", "crypto".
- gambling: true for casinos, betting, slots, poker, gambling brands.
- status: "locked" if it says locked for new posts, "application" if you must apply first, else open.
- url: the full link when given (lines start with the URL), else null.
- age_text: how old as shown ("2d", "1w"), else null.
- clippers: how many clippers joined, from "clippers: 832" → 832, "clippers: 1.3K" → 1300,
  "3,094 creators" → 3094; else null.
- Some lines are short labels like "7. $9,000 Jason Pool Campaign, 3,094 creators" (the "7." is a
  rank on the site, not part of the title): still a campaign — title "$9,000 Jason Pool Campaign",
  "$9,000 … Pool" → pool_usd 9000.
Skip menus, footers and anything that isn't a campaign card.

PAGE CONTENT:
{content}
"""


def extract(site: Site, content: str) -> list[dict]:
    """Campaign dicts from one site's list content (split into chunks for long pages)."""
    chunks = [content[i : i + CHUNK_CHARS] for i in range(0, len(content), CHUNK_CHARS)] or [""]
    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()
    checkpoint = paths.data_dir() / f"scout_chunks_{site.key}.json"
    try:
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        completed = saved["chunks"] if saved.get("digest") == digest and isinstance(saved["chunks"], dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        completed = {}
    out: list[dict] = []
    for i, chunk in enumerate(chunks, start=1):
        answer = completed.get(str(i))
        if answer is None:
            answer = claude.ask_json(
                PROMPT.format(site=site.name, content=chunk), SCHEMA, purpose=f"scout {site.key} {i}/{len(chunks)}"
            )
            completed[str(i)] = answer
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            temporary = checkpoint.with_suffix(".tmp")
            temporary.write_text(json.dumps({"digest": digest, "chunks": completed}), encoding="utf-8")
            temporary.replace(checkpoint)
        out += answer.get("campaigns", [])
    log.info("Scout %s: %d campaigns read", site.name, len(out))
    checkpoint.unlink(missing_ok=True)
    return out


# ---------------------------------------------------------------- scoring


def _words(csv: str) -> list[str]:
    return [w.strip().lower() for w in csv.split(",") if w.strip()]


def is_excluded(c: dict, exclude_csv: str) -> bool:
    """Gambling (by Claude's flag or a banned word in title/brand) → never shown or alerted."""
    if c.get("gambling"):
        return True
    text = f"{c.get('title', '')} {c.get('creator') or ''}".lower()
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in _words(exclude_csv))


def score(c: dict, site: Site, niches_csv: str) -> tuple[float, str]:
    """
    0–100 "worth clipping for us":
        fit with our niches  up to 45 (first match 35, +5 per extra)
        kind                 clipping 15 · ugc 5 · logo 0 · music −5 · other 0
        pay after site fee   up to 20 ($3/1K or more after fee = full)
                             pools: by the even share per clipper ($20+ each = full; clippers unknown:
                             $5K+ pool = full) → a $10K pool with 832 clippers ≈ $12 each = 12
        budget left          up to 10 (unknown = 5), less when the money left per clipper is under $100
        fresh (≤ 2 days)     10 (launch date when the site gives it, else its "2d" text)
    Locked / application-only / ended → halved (still listed, but not urgent).
    Rules SamClips can't follow (brief "blockers", e.g. a watermark) → ×0.7.
    """
    text = " ".join([c.get("title", ""), c.get("creator") or "", " ".join(c.get("tags") or [])]).lower()
    hits = [n for n in _words(niches_csv) if re.search(rf"\b{re.escape(n)}\b", text)]
    fit = (35 + 5 * min(2, len(hits) - 1)) if hits else 0
    kind = {"clipping": 15, "ugc": 5, "music": -5}.get(c.get("kind", ""), 0)
    clippers = c.get("clippers") or 0
    if c.get("pay_model") == "pool" and c.get("pool_usd"):
        # Crowded pools pay less per person: score the even share per clipper when we know it
        share = c["pool_usd"] / clippers if clippers else None
        pay = min(1.0, share / 20) * 20 if share is not None else min(1.0, c["pool_usd"] / 5000) * 20
    elif c.get("rate_per_1k"):
        pay = min(1.0, c["rate_per_1k"] * (1 - site.fee) / 3) * 20
    else:
        pay = 5
    budget, spent = c.get("budget_usd"), c.get("spent_usd")
    left = 5.0 if not budget else max(0.0, 1 - (spent or 0) / budget) * 10
    if budget and clippers:  # money still to earn per clipper: under $100 each → less room for us
        left = min(left, min(1.0, max(0.0, budget - (spent or 0)) / clippers / 100) * 10)
    launched = c.get("launched_at")
    if launched is not None:
        from datetime import UTC, datetime

        days = (datetime.now(UTC) - (launched if launched.tzinfo else launched.replace(tzinfo=UTC))).days
        fresh = 10 if days <= 2 else 0
    else:
        age = (c.get("age_text") or "").strip().lower()
        fresh = 10 if re.fullmatch(r"(today|now|\d+\s*[mh]|[12]\s*d)", age) else 0
    total = max(0.0, fit + kind + pay + left + fresh)
    if c.get("status") in ("locked", "application", "ended"):
        total /= 2
    if c.get("blockers"):
        total *= 0.7
    why = f"fit {fit} ({', '.join(hits) or 'none'}) · {c.get('kind')} {kind:+} · pay {pay:.0f} · left {left:.0f}"
    why += f" · fresh {fresh}" + (f" · {c.get('status')} ÷2" if c.get("status") != "open" else "")
    if clippers:
        why += f" · {clippers:,} clippers"
    if c.get("blockers"):
        why += f" · {c['blockers']} rule(s) we can't do ×0.7"
    return round(min(100.0, total), 1), why
