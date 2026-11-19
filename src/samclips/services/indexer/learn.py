"""
indexer/learn.py — turn fingerprints into knowledge.

    aggregate()      numbers per group (viral vs normal): medians and percentages
    write_outputs()  Claude reads the comparison + real viral titles/hooks and writes
                       * a template LAYER (only fields the renderer supports, validated)
                       * a PLAYBOOK: short notes on what goes viral, used when picking moments
"""

import json
import logging
import statistics
from collections import Counter

from samclips.core import claude
from samclips.services.indexer.analyze import Fingerprint
from samclips.services.render.assets import FONTS

log = logging.getLogger(__name__)


def _median(values: list[float]) -> float:
    """Median that returns 0 for empty lists."""
    return round(statistics.median(values), 2) if values else 0.0


def _share(items: list[bool]) -> float:
    """Percentage of True values (0–100)."""
    return round(100 * sum(items) / len(items), 1) if items else 0.0


def _top(values: list[str], n: int = 3) -> list[tuple[str, int]]:
    """Most common values with counts."""
    return Counter(v for v in values if v).most_common(n)


def aggregate(fps: list[Fingerprint]) -> dict:
    """Summary numbers for each group, side by side."""
    result = {}
    for group in ("viral", "normal"):
        g = [f for f in fps if f.group == group]
        vis = [f.visual for f in g if f.visual]
        result[group] = {
            "count": len(g),
            "median_duration_sec": _median([f.duration for f in g]),
            "median_cuts_per_10s": _median([f.cuts_per_10s for f in g]),
            "median_words_per_sec": _median([f.words_per_sec for f in g]),
            "median_speech_ratio": _median([f.speech_ratio for f in g]),
            "median_first_word_sec": _median([f.first_word_sec for f in g]),
            "pct_with_captions": _share([v.get("has_captions", False) for v in vis]),
            "pct_hook_text_overlay": _share([v.get("hook_text_overlay", False) for v in vis]),
            "pct_uppercase": _share([v.get("uppercase", False) for v in vis if v.get("has_captions")]),
            "pct_emojis": _share([v.get("emojis", False) for v in vis]),
            "caption_styles": _top([v.get("caption_style", "") for v in vis]),
            "caption_positions": _top([v.get("caption_position", "") for v in vis if v.get("has_captions")]),
            "caption_fonts": _top([v.get("caption_font", "") for v in vis if v.get("has_captions")]),
            "caption_colors": _top([v.get("caption_color", "").upper() for v in vis if v.get("has_captions")]),
            "highlight_colors": _top([v.get("highlight_color", "").upper() for v in vis if v.get("has_captions")]),
            "median_words_on_screen": _median([v.get("words_on_screen", 0) for v in vis if v.get("has_captions")]),
            "layouts": _top([v.get("layout", "") for v in vis], 4),
        }
    return result


# What Claude may put into the template layer (mirrors styles/schemas.py, renderer-supported fields only)
_LAYER_SCHEMA = {
    "type": "object",
    "properties": {
        "captions": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["word_by_word", "off"]},
                "font": {"type": "string", "enum": list(FONTS.keys())},
                "size": {"type": "integer", "minimum": 60, "maximum": 130},
                "color": {"type": "string"},
                "highlight": {"type": "string"},
                "position": {"type": "string", "enum": ["upper", "center", "lower"]},
                "max_words": {"type": "integer", "minimum": 1, "maximum": 6},
                "uppercase": {"type": "boolean"},
            },
            "required": ["mode", "font", "size", "color", "highlight", "position", "max_words", "uppercase"],
        },
        "hook": {
            "type": "object",
            "properties": {"show": {"type": "boolean"}, "seconds": {"type": "number", "minimum": 1, "maximum": 5}},
            "required": ["show", "seconds"],
        },
    },
    "required": ["captions", "hook"],
}
_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "layer": _LAYER_SCHEMA,
        "playbook": {"type": "string", "description": "markdown, max ~250 words"},
        "target_clip_seconds": {"type": "array", "items": {"type": "number"}, "description": "[min, max]"},
    },
    "required": ["layer", "playbook", "target_clip_seconds"],
}


def write_outputs(kind: str, name: str, stats: dict, fps: list[Fingerprint]) -> dict:
    """Ask Claude for the template layer + playbook. Returns {"layer", "playbook", "target_clip_seconds"}."""

    # Real examples help Claude far more than numbers alone
    def examples(group: str, n: int) -> str:
        rows = sorted((f for f in fps if f.group == group), key=lambda f: f.viral_score, reverse=True)[:n]
        return "\n".join(f'- ({f.viral_score:.1f}x) title: "{f.title}" | first 3s said: "{f.hook_words}"' for f in rows)

    prompt = f"""You analysed recent short-form clips for the {kind} "{name}".
"viral" = performed far above their channel's normal; "normal" = performed as usual.

COMPARISON (viral vs normal):
{json.dumps(stats, indent=1)}

TOP VIRAL EXAMPLES:
{examples("viral", 15)}

NORMAL EXAMPLES:
{examples("normal", 8)}

1. layer: caption + hook settings that copy the style of the VIRAL group (where viral and normal look
   the same, use the most common style). Colours as #RRGGBB.
2. playbook: practical notes for an editor cutting NEW clips of this {kind}: what kind of moments,
   topics and openings go viral, how the first 3 seconds sound, ideal length and pace, hook/title
   patterns (with 3-5 example hook lines in that style). Max ~250 words, markdown bullets.
3. target_clip_seconds: [min, max] length range that performs best.
Base everything on the data above, don't invent facts."""
    answer = claude.ask_json(prompt, _OUTPUT_SCHEMA, purpose=f"index_learn {kind}:{name}")
    return answer
