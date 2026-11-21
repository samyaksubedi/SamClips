"""
scout/resources.py — the files and links a campaign shares ("Reference materials", example clips,
sounds, logos, Drive folders, Discord, forms …) and whether SamClips uses each one by itself.

    collect(brief, links)   merge the AI's list of shared resources (brief["resources"]) with every
                            external link on the campaign page →
                            [{what, url, kind, purpose (what it's for), handled, status (how / why not)}]
    to_check(resources)     the ones SamClips can NOT use → sent to the user with the rules, so
                            nothing useful (a reference clip, a required sound) is silently ignored

"Handled" means: footage SamClips downloads and clips (it's in the brief's source_videos and a link
type ingest understands), or a rules page / doc the rules reader already read. Everything else —
reference clips to copy the style of, assets, sounds, Discord, folders, forms — needs a human look.
"""

import re
from urllib.parse import urlparse

# Kinds the AI may give (and we guess from the link when it gives none)
KINDS = ("footage", "reference_clip", "rules_doc", "asset", "sound", "community", "form", "files", "other")

# Footage links ingest can download (same patterns as campaign_clips.footage_urls)
_DOWNLOADABLE = re.compile(
    r"youtube\.com/(watch|live/|@|channel/|c/|user/)|youtu\.be/|twitch\.tv/|drive\.google\.com/file|\.mp4($|\?)"
)
# Rules pages / docs the rules reader reads by itself (brief.py: _rules_docs + reach.rules_page)
_READ_BY_US = re.compile(r"docs\.google\.com/document/|reachclipping\.com")


# Names of the clipping sites themselves: their own app / Discord / submit page are not campaign files
_SITE_ITSELF = ("content rewards", "whop", "contentrewards", "vyro", "clipster", "promote.fun", "clipstake")
_IMAGE = re.compile(r"\.(png|jpe?g|webp|svg|gif|psd|zip)($|\?)")
_DOC_WORDS = ("rule", "brief", "guide")
# A single short post on a social app = an example of what they want (not footage to cut)
_SHORT_POST = re.compile(
    r"tiktok\.com/@[^/]+/video|instagram\.com/(reel|p)/|youtube\.com/shorts|x\.com/.+/status|twitter\.com/"
)


def guess_kind(url: str, label: str = "") -> str:
    """A kind for a link nobody described (from its address and its label on the page)."""
    u, text = url.lower(), label.lower()
    if "discord" in u or "t.me/" in u or "whatsapp" in u:
        return "community"
    if "docs.google.com/forms" in u or "typeform" in u or "forms.gle" in u:
        return "form"
    if re.search(r"drive\.google\.com/(drive/)?folders|dropbox\.com|mega\.nz|wetransfer|box\.com", u):
        return "files"
    if re.search(r"\.(mp3|wav|m4a|aac)($|\?)", u) or "sound" in text or "audio" in text or "/music/" in u:
        return "sound"
    if _IMAGE.search(u) or any(w in text for w in ("logo", "overlay", "asset")):
        return "asset"
    if _READ_BY_US.search(u) or "notion." in u or "docs.google" in u or any(w in text for w in _DOC_WORDS):
        return "rules_doc"
    if _SHORT_POST.search(u):
        return "reference_clip"
    if _DOWNLOADABLE.search(u):
        return "footage"
    return "other"


def _handled(url: str | None, kind: str, footage: set[str]) -> tuple[bool, str]:
    """(used by SamClips?, how / why not) for one resource."""
    if not url:
        return False, "no link — on the campaign page / unlocked after joining"
    if _READ_BY_US.search(url):
        return True, "read with the rules"
    if url.rstrip("/") in footage and _DOWNLOADABLE.search(url):
        return True, "used as footage for Make clips"
    if kind == "footage" and _DOWNLOADABLE.search(url):
        # A footage link the rules reader didn't pick as source video (e.g. a 2nd channel)
        return False, "footage link not used by Make clips"
    return False, {
        "reference_clip": "example clip — SamClips doesn't copy styles from examples yet",
        "asset": "logo / overlay / image — SamClips can't put it on the video",
        "sound": "sound / music — SamClips can't add audio tracks",
        "community": "chat / Discord — join it yourself for updates",
        "form": "form — fill it in yourself",
        "files": "shared folder — SamClips can't open folders yet",
        "rules_doc": "rules page SamClips can't read (not a public Google Doc)",
    }.get(kind, "link SamClips doesn't use")


def collect(brief: dict, links: list[tuple[str, str]]) -> list[dict]:
    """
    Every resource the campaign shares: the AI's list (with what each is for) + any other external
    link on the page. One entry per URL; resources without a URL (e.g. "4 files unlock after joining")
    are kept too.
    """
    footage = {u.rstrip("/") for u in brief.get("source_videos") or []}
    out: list[dict] = []
    seen: set[str] = set()
    for r in brief.get("resources") or []:
        url = (r.get("url") or "").strip() or None
        if url and url.rstrip("/") in seen:
            continue
        what = f"{r.get('what') or ''} {r.get('purpose') or ''}".lower()
        if not url and any(site in what for site in _SITE_ITSELF):
            continue  # the clipping site's own features ("Link your Discord", "Whop app") — not campaign files
        kind = r.get("kind") if r.get("kind") in KINDS else guess_kind(url or "", r.get("what") or "")
        if not url and kind == "rules_doc":
            continue  # "the brief on the campaign page" — that page IS what the rules reader read
        handled, how = _handled(url, kind, footage)
        out.append({"what": (r.get("what") or kind).strip()[:120], "url": url, "kind": kind,
                    "purpose": (r.get("purpose") or "").strip()[:160], "handled": handled, "status": how})
        if url:
            seen.add(url.rstrip("/"))
    # Links on the page the AI didn't describe
    for label, url in links:
        if url.rstrip("/") in seen:
            continue
        seen.add(url.rstrip("/"))
        kind = guess_kind(url, label)
        handled, how = _handled(url, kind, footage)
        out.append({"what": (label or urlparse(url).netloc).strip()[:120], "url": url, "kind": kind,
                    "purpose": "", "handled": handled, "status": how})
    return out


def to_check(resources: list[dict]) -> list[dict]:
    """The resources SamClips can't use — the user should look at them."""
    return [r for r in resources if not r.get("handled")]
