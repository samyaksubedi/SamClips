"""
studio/templates.py — built-in whole-video templates (SamClips' own designs).

A template is a bundle of settings: clicking one in the editor sets the card, the framing and
where the captions / headline sit, so they don't collide with the card. Texts are placeholders
the user edits afterwards. Categories match the editor's filter chips.
"""

from samclips.services.studio.schemas import Project

# key → {name, category, description, settings (dotted path → value)}
TEMPLATES: dict[str, dict] = {
    "clean": {
        "name": "Clean (no card)",
        "category": "Basics",
        "description": "Just the video, big captions in the lower third.",
        "settings": {
            "card.kind": "none",
            "frame.radius": 0,
            "frame.padding": 0,
            "captions.y_pct": 72,
            "headline.y_pct": 14,
        },
    },
    "post_dark": {
        "name": "Social post (dark)",
        "category": "Social Posts",
        "description": "Avatar, name, tick and post text above the video.",
        "settings": {
            "card.kind": "post",
            "card.theme": "dark",
            "frame.radius": 28,
            "captions.y_pct": 66,
            "headline.text": "",
            "card.text": "The #1 thing nobody tells you about this:",
        },  # fmt: skip
    },
    "post_light": {
        "name": "Social post (light)",
        "category": "Social Posts",
        "description": "Same post card on a light background.",
        "settings": {
            "card.kind": "post",
            "card.theme": "light",
            "frame.radius": 28,
            "captions.y_pct": 66,
            "headline.text": "",
        },
    },
    "comment": {
        "name": "Reply to comment",
        "category": "Social Posts",
        "description": "A comment bubble on top, your answer (the video) below.",
        "settings": {
            "card.kind": "comment",
            "card.theme": "dark",
            "frame.radius": 0,
            "captions.y_pct": 80,
            "headline.text": "",
            "card.text": "Can you explain how this actually works?",
        },  # fmt: skip
    },
    "hook_top": {
        "name": "Hook on top",
        "category": "Viral Hooks",
        "description": "Bold boxed headline at the top, captions low.",
        "settings": {
            "card.kind": "none",
            "headline.text": "WAIT FOR IT…",
            "headline.y_pct": 12,
            "headline.banner.style": "fitted",
            "headline.banner.color": "#FFFFFF",
            "headline.color": "#000000",
            "captions.y_pct": 74,
        },  # fmt: skip
    },
    "notification": {
        "name": "Phone notification",
        "category": "Viral Hooks",
        "description": "A notification slides over the video — feels like a message just came in.",
        "settings": {
            "card.kind": "notification",
            "card.theme": "light",
            "card.name": "Messages",
            "captions.y_pct": 74,
            "card.text": "Watch what happens next…",
            "headline.text": "",
        },  # fmt: skip
    },
    "podcast": {
        "name": "Podcast show bar",
        "category": "Podcasts",
        "description": "Video on top, show name and episode in a bar below.",
        "settings": {
            "card.kind": "podcast",
            "card.name": "The Show",
            "card.secondary": "EPISODE #1",
            "frame.radius": 0,
            "card.text": "How we did it without any funding",
            "captions.y_pct": 62,
            "headline.text": "",
        },  # fmt: skip
    },
    "podcast_split": {
        "name": "Podcast split (2 people)",
        "category": "Podcasts",
        "description": "Two speakers stacked, captions on the seam.",
        "settings": {"card.kind": "none", "framing.layout": "split", "captions.y_pct": 50, "headline.text": ""},
    },
    "news": {
        "name": "Breaking news",
        "category": "Broadcast",
        "description": "Red BREAKING NEWS label, LIVE pill, headline strip and ticker.",
        "settings": {
            "card.kind": "news",
            "card.name": "BREAKING NEWS",
            "card.text": "Major announcement live today",
            "card.secondary": "Special report • developing story",
            "frame.radius": 0,
            "captions.y_pct": 60,
            "headline.text": "",
        },  # fmt: skip
    },
    "quote": {
        "name": "Quote card",
        "category": "Aesthetic & Tech",
        "description": "Big serif quote with the author, framed video below.",
        "settings": {
            "card.kind": "quote",
            "card.text": "You have power over your mind, not outside events.",
            "card.secondary": "Marcus Aurelius",
            "frame.radius": 24,
            "captions.y_pct": 76,
            "headline.text": "",
        },  # fmt: skip
    },
    "terminal": {
        "name": "Terminal",
        "category": "Aesthetic & Tech",
        "description": "Code-editor window with a prompt line; video inside the window.",
        "settings": {
            "card.kind": "terminal",
            "card.handle": "~/dev/insights.sh",
            "card.text": "run --viral-mode",
            "card.secondary": "100% automated workflow complete.",
            "frame.radius": 0,
            "captions.y_pct": 66,
            "headline.text": "",
        },  # fmt: skip
    },
    "insight": {
        "name": "Creator insight",
        "category": "Aesthetic & Tech",
        "description": "Label pill, bold title, video, and a note under it.",
        "settings": {
            "card.kind": "insight",
            "card.name": "CREATOR INSIGHTS",
            "card.text": "Design is how it makes people feel.",
            "card.theme": "dark",
            "frame.radius": 26,
            "captions.y_pct": 70,
            "headline.text": "",
        },  # fmt: skip
    },
    "centered_blur": {
        "name": "Centered on blur",
        "category": "Basics",
        "description": "Whole picture in the middle, blurred copy behind, rounded corners.",
        "settings": {
            "card.kind": "none",
            "framing.layout": "centered",
            "backdrop.kind": "blur",
            "frame.radius": 28,
            "captions.y_pct": 74,
            "headline.y_pct": 22,
        },  # fmt: skip
    },
    "poll": {
        "name": "Poll",
        "category": "Social Posts",
        "description": "Video on top, a poll with answer bars below.",
        "settings": {
            "card.kind": "poll",
            "card.mode": "frame",
            "card.theme": "dark",
            "card.text": "Who won this round?",
            "card.options": ["Him|62", "Her|38"],
            "frame.radius": 0,
            "captions.y_pct": 46,
            "headline.text": "",
        },
    },
    "story_reply": {
        "name": "Story reply",
        "category": "Social Posts",
        "description": "Story-shaped video with a reply bubble under it.",
        "settings": {
            "card.kind": "story_reply",
            "card.mode": "frame",
            "card.theme": "dark",
            "card.text": "No way this is real 😭",
            "frame.radius": 36,
            "captions.y_pct": 60,
            "headline.text": "",
        },
    },
    "yt_reaction": {
        "name": "Video reaction",
        "category": "Social Posts",
        "description": "Video-site title, channel and subscribe button above, top comment below.",
        "settings": {
            "card.kind": "yt_reaction",
            "card.mode": "frame",
            "card.theme": "dark",
            "card.name": "Your Channel",
            "card.text": "I can't believe he actually did this",
            "card.options": ["This is the funniest thing I've seen all year 😂"],
            "frame.radius": 0,
            "captions.y_pct": 64,
            "headline.text": "",
        },
    },
    "tiktok_hook": {
        "name": "Hook text",
        "category": "Viral Hooks",
        "description": "Huge outlined hook text over the full video, with a watch-till-the-end pill.",
        "settings": {
            "card.kind": "tiktok_hook",
            "card.mode": "frame",
            "card.text": "He didn't expect this…",
            "card.secondary": "Watch till the end ⏳",
            "frame.radius": 0,
            "captions.y_pct": 74,
            "headline.text": "",
        },
    },
    "chat": {
        "name": "Chat messages",
        "category": "Social Posts",
        "description": "Text-message bubbles above the video.",
        "settings": {
            "card.kind": "chat",
            "card.mode": "frame",
            "card.theme": "dark",
            "card.options": ["them: did you see what happened??", "me: bro I'm watching it right now 💀"],
            "frame.radius": 0,
            "captions.y_pct": 80,
            "headline.text": "",
        },
    },
    "reddit": {
        "name": "Forum post",
        "category": "Social Posts",
        "description": "Community, user and bold title above the video, votes under it.",
        "settings": {
            "card.kind": "reddit",
            "card.mode": "frame",
            "card.theme": "dark",
            "card.handle": "r/LivestreamFail",
            "card.text": "Streamer reacts to the craziest moment of the year",
            "frame.radius": 24,
            "captions.y_pct": 66,
            "headline.text": "",
        },
    },
}


def list_templates() -> list[dict]:
    """Templates for the editor's gallery (without the raw settings)."""
    return [{"key": k, **{f: v[f] for f in ("name", "category", "description")}} for k, v in TEMPLATES.items()]


def apply_template(project: Project, key: str) -> Project:
    """Apply a template's settings to the project (dotted paths like 'card.kind')."""
    tpl = TEMPLATES[key]
    for path, value in tpl["settings"].items():
        obj = project
        *parents, last = path.split(".")
        for part in parents:
            obj = getattr(obj, part)
        setattr(obj, last, value)
    # Validate again so a template can never leave the project in a broken state
    return Project.model_validate(project.model_dump())
