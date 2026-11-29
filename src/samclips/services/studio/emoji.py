"""
studio/emoji.py — 3D emoji for headlines, texts, cards and captions.

The pictures are Microsoft's Fluent 3D emoji (MIT licence, free for any use), downloaded one by
one the first time an emoji is used and kept in <data>/assets/emoji/. FFmpeg's subtitle renderer
can't draw colour emoji, so emoji are always drawn as pictures:
    headlines / texts / cards   inline in the Pillow-drawn text (overlays.py)
    captions                    a picture above the caption line while that line is on screen

    PICKER          146 emoji offered in the editor's emoji picker
    KEYWORDS        word → emoji for "auto emoji" captions (fire → 🔥, money → 💰, …)
    split()         text → pieces of plain text and single emoji
    image()         an emoji's picture at a size (None if it can't be found / downloaded)
"""

# Data tables below keep one entry per line, even when long
# ruff: noqa: E501

import logging
import re
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import httpx
from PIL import Image

from samclips import paths

log = logging.getLogger(__name__)

_BASE = "https://raw.githubusercontent.com/microsoft/fluentui-emoji/main/assets/"

# The editor's picker: faces, hands, hearts, reactions, objects, symbols (146 emoji)
PICKER = list(
    "😂🤣😭😍🥰😘😎🤩🥳😅😆😁😀😊🙂😉😇🤔🤨😐😑😶🙄😏😬🤥😌😔😪🤤😴😷🤒🤕🤢🤮🥵🥶🥴😵🤯🤠🥸😳🥺😢😥😰😱😨😤😡🤬😈👿💀☠"
    "🤡👻👽🤖💩🙈🙉🙊👀👁👄🧠🫡🤫🤭🫢🫣👍👎👏🙌🙏🤝💪👊✊🤞✌🤟🤘👌🤌👈👉👆👇☝✋🖐👋🫶"
    "❤🧡💛💚💙💜🖤🤍💔💯💢💥💫💦💨🕳💬🔥✨⭐🌟⚡🌈☀🎉🎊🎁🏆🥇🎯🎮🎧🎤📸🎬📈📉💰💸💎🚀⏰⌛🔔📢❗❓✅❌⚠🚫🆕🔴"
)

# Words that get an emoji with "auto emoji" captions (lower-case, matched on the start of a word)
KEYWORDS = {
    "fire": "🔥", "lit": "🔥", "hot": "🔥", "money": "💰", "cash": "💸", "rich": "💰", "dollar": "💸",
    "laugh": "😂", "funny": "😂", "lol": "🤣", "haha": "😂", "crazy": "🤯", "insane": "🤯", "mind": "🤯",
    "love": "❤", "heart": "❤", "dead": "💀", "died": "💀", "kill": "💀", "skull": "💀", "scared": "😱",
    "wow": "😮", "omg": "😱", "shock": "😱", "win": "🏆", "won": "🏆", "winner": "🏆", "champion": "🏆",
    "goal": "🎯", "target": "🎯", "game": "🎮", "gaming": "🎮", "music": "🎧", "song": "🎤", "sing": "🎤",
    "rocket": "🚀", "fast": "⚡", "speed": "⚡", "time": "⏰", "clock": "⏰", "think": "🤔", "idea": "💡",
    "smart": "🧠", "brain": "🧠", "strong": "💪", "gym": "💪", "pray": "🙏", "please": "🙏", "thanks": "🙏",
    "yes": "✅", "no": "❌", "never": "🚫", "stop": "🛑", "wait": "⏳", "look": "👀", "watch": "👀", "see": "👀",
    "secret": "🤫", "quiet": "🤫", "angry": "😡", "mad": "😡", "sad": "😢", "cry": "😭", "crying": "😭",
    "party": "🎉", "birthday": "🎂", "gift": "🎁", "star": "⭐", "best": "💯", "perfect": "💯", "hundred": "💯",
    "boom": "💥", "explode": "💥", "cool": "😎", "eyes": "👀", "car": "🚗", "police": "🚓", "cops": "🚓",
    "phone": "📱", "camera": "📸", "news": "📢", "growth": "📈", "up": "📈", "down": "📉", "diamond": "💎",
}  # fmt: skip

# Emoji whose Fluent folder name differs from the Unicode name
_NAMES = {
    "❤": "Red heart", "👍": "Thumbs up", "👎": "Thumbs down", "💯": "Hundred points", "🤯": "Exploding head",
    "🙏": "Folded hands", "☠": "Skull and crossbones", "✌": "Victory hand", "☝": "Index pointing up",
    "🖐": "Hand with fingers splayed", "⭐": "Star", "☀": "Sun", "⚡": "High voltage", "⏰": "Alarm clock",
    "⌛": "Hourglass done", "⏳": "Hourglass not done", "❗": "Red exclamation mark", "❓": "Red question mark",
    "✅": "Check mark button", "❌": "Cross mark", "⚠": "Warning", "🚫": "Prohibited", "🆕": "New button",
    "🔴": "Red circle", "😮": "Face with open mouth", "🛑": "Stop sign", "💡": "Light bulb", "🎂": "Birthday cake",
    "🚗": "Automobile", "🚓": "Police car", "📱": "Mobile phone", "📸": "Camera with flash", "📢": "Loudspeaker",
    "📈": "Chart increasing", "📉": "Chart decreasing", "💎": "Gem stone", "💸": "Money with wings",
    "👁": "Eye", "🕳": "Hole", "🫶": "Heart hands", "🫡": "Saluting face", "🫢": "Face with open eyes and hand over mouth",
    "🫣": "Face with peeking eye", "🤌": "Pinched fingers", "🥸": "Disguised face", "😶": "Face without mouth",
    "🤬": "Face with symbols on mouth", "🤮": "Face vomiting", "😵": "Face with crossed-out eyes", "💩": "Pile of poo",
    "💢": "Anger symbol", "💥": "Collision", "💫": "Dizzy", "💦": "Sweat droplets", "💨": "Dashing away",
    "💬": "Speech balloon", "🌟": "Glowing star", "🎯": "Bullseye", "🎮": "Video game", "🎧": "Headphone",
    "🎤": "Microphone", "🎬": "Clapper board", "🥇": "1st place medal", "🎊": "Confetti ball", "🎉": "Party popper",
    "🎁": "Wrapped gift", "🏆": "Trophy", "🚀": "Rocket", "💰": "Money bag", "🔔": "Bell", "🧠": "Brain",
}  # fmt: skip

# Every emoji-ish character (pictographs, symbols, dingbats) + the variation selector / ZWJ that follow
_EMOJI_RE = re.compile("([\U0001f000-\U0001faff☀-➿⬀-⯿⌀-⏿←-⇿][️‍\U0001f3fb-\U0001f3ff]*)")


def is_emoji(ch: str) -> bool:
    """True for a single emoji (with or without its variation selector)."""
    return bool(_EMOJI_RE.fullmatch(ch))


def split(text: str) -> list[tuple[bool, str]]:
    """Text → [(is_emoji, piece), …] keeping the order."""
    out: list[tuple[bool, str]] = []
    pos = 0
    for m in _EMOJI_RE.finditer(text):
        if m.start() > pos:
            out.append((False, text[pos : m.start()]))
        out.append((True, m.group(1)))
        pos = m.end()
    if pos < len(text):
        out.append((False, text[pos:]))
    return out


def strip(text: str) -> str:
    """Text without emoji (what the subtitle renderer gets)."""
    return " ".join(_EMOJI_RE.sub(" ", text).split())


def for_word(word: str) -> str:
    """The auto-emoji for a caption word ("" = none)."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    for key, emo in KEYWORDS.items():
        if w == key or (len(key) > 3 and w.startswith(key)):
            return emo
    return ""


def _folder_names(ch: str) -> list[str]:
    """Possible Fluent folder names for an emoji (override first, then from the Unicode name)."""
    base = ch.replace("️", "")
    names = []
    if base in _NAMES:
        names.append(_NAMES[base])
    try:
        uni = unicodedata.name(base[0]).lower()
        for suffix in (" sign", " symbol"):
            uni = uni.removesuffix(suffix)
        names.append(uni[0].upper() + uni[1:])
    except (ValueError, IndexError):
        pass
    return names


def emoji_dir() -> Path:
    """Where downloaded emoji pictures are kept."""
    return paths.data_dir() / "assets" / "emoji"


def file_for(ch: str) -> Path | None:
    """The emoji's picture on disk, downloading it the first time (None = not available)."""
    key = "-".join(f"{ord(c):x}" for c in ch.replace("️", ""))
    folder = emoji_dir()
    target = folder / f"{key}.png"
    if target.is_file():
        return target
    miss = folder / f"{key}.miss"
    if miss.exists():
        return None  # tried before and not found — don't ask GitHub again every time
    folder.mkdir(parents=True, exist_ok=True)
    for name in _folder_names(ch):
        file = name.lower().replace(" ", "_").replace("-", "_").replace(":", "")
        for rel in (f"{name}/3D/{file}_3d.png", f"{name}/Default/3D/{file}_3d_default.png"):
            try:
                resp = httpx.get(_BASE + quote(rel), timeout=15, follow_redirects=True)
            except httpx.HTTPError as exc:  # offline → try again next time
                log.warning("Emoji download failed (%s): %s", ch, exc)
                return None
            if resp.status_code == 200 and resp.content[:4] == b"\x89PNG":
                target.write_bytes(resp.content)
                return target
    miss.write_text("not found", encoding="utf-8")
    return None


@lru_cache(maxsize=256)
def image(ch: str, size: int) -> Image.Image | None:
    """The emoji as a square RGBA picture of `size` px (None = not available)."""
    path = file_for(ch)
    if path is None:
        return None
    return Image.open(path).convert("RGBA").resize((max(4, size), max(4, size)), Image.LANCZOS)


_PREFETCH = threading.Event()


def prefetch_picker() -> None:
    """Download all picker emoji in a background thread (once per run), so the picker fills in fast."""
    if _PREFETCH.is_set():
        return
    _PREFETCH.set()

    def run() -> None:
        # 8 at a time: quick, but gentle with GitHub
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(file_for, PICKER))

    threading.Thread(target=run, daemon=True, name="emoji-prefetch").start()
