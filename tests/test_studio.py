"""
tests/test_studio.py — the Studio editor's backend (PLAN "Studio — manual editor").

Covers: canvas sizes, crop boxes keeping the tile shape, every layout, rich headline tags,
casing, .srt reading, every caption animation, the overlay pictures, templates, presets,
and one real end-to-end export of a generated test video (needs ffmpeg on PATH).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from samclips import config
from samclips.services.studio import (
    caption_styles,
    captions,
    emoji,
    export,
    geometry,
    kits,
    overlays,
    sfx,
    store,
    templates,
)
from samclips.services.studio.schemas import (
    Headline,
    Project,
    SfxEvent,
    SourceVideo,
    TextBlock,
    Trim,
    WordStyle,
    to_output,
)
from samclips.services.transcribe.schemas import Word


@pytest.fixture
def data_dir(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Point SamClips' data folder at a temporary folder for the test."""
    monkeypatch.setenv("SAMCLIPS_DATA_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    # Tests never download emoji pictures from the internet
    monkeypatch.setattr(emoji, "file_for", lambda _ch: None)
    emoji.image.cache_clear()
    yield tmp_path
    config.get_settings.cache_clear()


def _project(**kw) -> Project:  # noqa: ANN003
    """A project on an imaginary 1920x1080, 60 s video."""
    p = Project(id="abc123def456", source=SourceVideo(path="x.mp4", width=1920, height=1080, duration=60))
    for k, v in kw.items():
        setattr(p, k, v)
    return p


# --------------------------------------------------------------------------- geometry


def test_canvas_size_per_aspect_and_resolution() -> None:
    """The resolution is the canvas' SHORT side; the long side follows the aspect ratio."""
    p = _project()
    assert geometry.canvas_size(p) == (1080, 1920)
    p.framing.aspect = "16:9"
    assert geometry.canvas_size(p) == (1920, 1080)
    p.framing.aspect, p.export.resolution = "4:5", "720"
    assert geometry.canvas_size(p) == (720, 900)


def test_crop_keeps_the_tile_shape_and_stays_inside() -> None:
    """A crop box never stretches the picture and never leaves the frame."""
    sx, sy, sw, sh = geometry.crop_for(0.9, 0.0, 0.5, 1920, 1080, 9 / 16)
    assert abs(sw / sh - 9 / 16) < 0.01
    assert sx + sw <= 1920 and sy + sh <= 1080


@pytest.mark.parametrize(
    "layout,count", [("solo", 1), ("split", 2), ("trio", 3), ("quad", 4), ("pip", 2), ("centered", 1)]
)
def test_layouts_make_the_right_tiles(layout: str, count: int) -> None:
    """Solo = 1 tile, split = 2, trio = 3, centered = 1 (whole picture); bands fill the height."""
    p = _project()
    p.framing.layout = layout
    plan = geometry.plan(p)
    assert len(plan.tiles) == count
    if layout in ("split", "trio"):
        assert sum(t.rect.h for t in plan.tiles) == plan.content.h
    if layout == "centered":
        assert plan.needs_background and plan.tiles[0].crop == (0, 0, 1920, 1080)
    if layout == "pip":
        # The window is round (radius = half its width) and has a ring
        assert plan.tiles[1].radius == plan.tiles[1].rect.w // 2 and plan.tiles[1].border > 0


@pytest.mark.parametrize("arrangement", ["stack", "wide_top", "wide_bottom", "columns", "cards"])
def test_split_arrangements_and_broll(arrangement: str) -> None:
    """Every split arrangement gives two tiles inside the canvas; a media slot becomes B-roll."""
    p = _project()
    p.framing.layout, p.framing.arrangement = "split", arrangement
    p.framing.slots[1].kind, p.framing.slots[1].media = "media", "broll.mp4"
    plan = geometry.plan(p)
    assert len(plan.tiles) == 2 and plan.tiles[1].media == "broll.mp4"
    for t in plan.tiles:
        assert 0 <= t.rect.x and t.rect.x + t.rect.w <= plan.width and t.rect.y + t.rect.h <= plan.height
    if arrangement == "wide_top":
        assert abs(plan.tiles[0].rect.w / plan.tiles[0].rect.h - 16 / 9) < 0.05


def test_pieces_map_to_one_timeline() -> None:
    """Pieces play one after another; speed shrinks the timeline."""
    p = _project()
    p.pieces = [Trim(start=10, end=12), Trim(start=30, end=33)]
    p.speed = 2.0
    assert to_output(p, 11) == 0.5 and to_output(p, 31) == 1.5 and to_output(p, 20) is None


def test_card_sets_the_video_window_and_padding_shrinks_it() -> None:
    """A card's window becomes the video area; padding leaves room for the backdrop."""
    p = _project()
    p.card.kind = "podcast"
    assert geometry.plan(p).content.h < 1920
    p.card.kind, p.frame.padding = "none", 40
    plan = geometry.plan(p)
    assert plan.content.x == 40 and plan.needs_background


# --------------------------------------------------------------------------- text


def test_rich_headline_tags() -> None:
    """[c=..] colours words, [s=..] sizes them, [b] makes bold, tags close properly."""
    words = overlays.parse_rich("Hello [c=#FF0000]red [s=150]big[/s][/c] end", Headline(color="#FFFFFF", bold=False))
    by_text = {w.text: w for w in words if w}
    assert by_text["red"].color == "#FF0000" and by_text["big"].scale == 1.5
    assert by_text["end"].color == "#FFFFFF" and by_text["end"].scale == 1.0
    assert overlays.plain_text("a [b]b[/b] c") == "a b c"
    # A tag inside a word keeps the pieces together ("IT…" stays one word, no space before "…")
    glued = [w for w in overlays.parse_rich("FOR [c=#F00]IT[/c]… now", Headline()) if w]
    assert [(w.text, w.glue) for w in glued] == [("FOR", False), ("IT", False), ("…", True), ("now", False)]


def test_casing_options() -> None:
    """All six casing choices."""
    assert overlays.apply_casing("hello world. bye", "upper") == "HELLO WORLD. BYE"
    assert overlays.apply_casing("hello WORLD", "title") == "Hello World"
    assert overlays.apply_casing("hello WORLD", "camel") == "Hello WORLD"
    assert overlays.apply_casing("HELLO. WORLD", "sentence") == "Hello. World"


def test_srt_words_share_the_line_time() -> None:
    """Each .srt line's time is shared out over its words, in order."""
    words = captions.srt_words(
        "1\n00:00:01,000 --> 00:00:03,000\nhello <i>big</i> world\n\n2\n00:00:04,000 --> 00:00:05,000\nbye\n"
    )
    assert [w.text for w in words] == ["hello", "big", "world", "bye"]
    assert words[0].start == 1.0 and abs(words[2].end - 3.0) < 0.01 and words[3].start == 4.0


@pytest.mark.parametrize(
    "animation",
    ["pop_in", "pop_in_full", "one_by_one", "build_up", "highlight", "static",
     "bounce", "karaoke", "letters", "box_pop", "slide_up", "fade_in"],
)  # fmt: skip
def test_every_caption_animation_builds(animation: str) -> None:
    """Each animation produces caption events; glow / shadow / banner add their layers."""
    p = _project()
    p.captions.animation = animation
    p.captions.glow.on = p.captions.shadow.on = True
    p.captions.banner.style = "fitted"
    words = [
        captions.KeyedWord(text=t, start=i * 0.4, end=i * 0.4 + 0.35, key=f"{i * 0.4:.2f}")
        for i, t in enumerate("one two three four".split())
    ]
    p.captions.word_styles["0.40"] = WordStyle(color="#00FF00", box=True)
    ass = captions.build_ass(words, p, geometry.plan(p), 3.0)
    # The picked word ("two") gets its own colour
    assert "&H0000FF00" in ass
    events = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    assert events and any(",Box," in e for e in events) and any("\\blur" in e for e in events)
    if animation == "build_up":
        # Words not spoken yet are hidden in the main line AND in its glow copy
        assert any("\\alpha&HFF&" in e for e in events if e.startswith("Dialogue: 3"))


# --------------------------------------------------------------------------- pictures + templates


def test_overlays_draw_for_every_card(data_dir) -> None:  # noqa: ANN001
    """Every card, the headline and the watermark draw a full-canvas picture."""
    p = _project()
    p.headline.text = "Big [c=#FF0000]news[/c]"
    p.watermark.on = p.watermark.second_on = True
    media = data_dir / "media"
    for kind in geometry.CARD_WINDOWS:
        p.card.kind = kind
        plan = geometry.plan(p)
        back, _over = overlays.card_layers(p, plan, media)
        assert back is not None and back.size == (plan.width, plan.height)
    img, box = overlays.headline_image(p, plan)
    assert img is not None and box is not None and box.w > 0
    assert overlays.watermark_image(p, plan, media) is not None


def test_templates_apply_cleanly() -> None:
    """Every built-in template applies without breaking the project."""
    for t in templates.list_templates():
        p = templates.apply_template(_project(), t["key"])
        assert isinstance(p, Project)
    assert templates.apply_template(_project(), "podcast").card.kind == "podcast"


# --------------------------------------------------------------------------- store + export


def _make_video(path: Path) -> None:
    """A 4 s 1280x720 test video with a beep (ffmpeg's built-in test sources)."""
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=4",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-c:v", "libx264", "-preset", "ultrafast",
         "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )  # fmt: skip


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_project_store_presets_and_full_export(data_dir, monkeypatch) -> None:  # noqa: ANN001
    """Create → save preset → apply → export a split layout with card, headline, captions, outro and music."""
    video = data_dir / "in.mp4"
    _make_video(video)
    music = data_dir / "song.mp4"
    _make_video(music)
    # No font downloads in tests: an empty fonts folder is enough (libass falls back)
    fonts = data_dir / "fonts"
    fonts.mkdir()
    monkeypatch.setattr(export.assets, "ensure_fonts", lambda: fonts)

    p = store.create(video, "Test clip", start=0.5, end=3.5, hook="Hello [c=#FF0000]world[/c]")
    assert store.load(p.id).trim.end == 3.5 and store.list_projects()[0]["name"] == "Test clip"

    # Preset round trip: save the look, change it, apply it back
    p.captions.font = "Bangers"
    store.save_preset("Mine", p)
    p.captions.font = "Anton"
    store.apply_preset(p, "Mine")
    assert p.captions.font == "Bangers" and store.list_presets()[0]["name"] == "Mine"

    # A busy project: split layout, podcast card, srt captions with glow, outro, ducked music
    p.framing.layout = "split"
    p.card.kind = "podcast"
    p.speed = 1.25
    folder = store.project_dir(p.id)
    (folder / "media" / "subs.srt").write_text(
        "1\n00:00:00,500 --> 00:00:02,500\nhello there friend\n", encoding="utf-8"
    )
    p.captions.source, p.captions.srt, p.captions.glow.on = "srt", "subs.srt", True
    shutil.copy(music, folder / "media" / "song.mp4")
    p.music.file = "song.mp4"
    p.outro.on, p.outro.duration = True, 1.0
    p.watermark.on = True
    p.export.resolution, p.export.encoder = "720", "cpu"
    store.save(p)

    out = export.export(p, folder)
    info = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(out)],
            capture_output=True, text=True, check=True,
        ).stdout
    )  # fmt: skip
    video_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video_stream["width"], video_stream["height"]) == (720, 1280)
    # 3 s of source at 1.25× = 2.4 s, plus the 1 s outro
    assert abs(float(info["format"]["duration"]) - 3.4) < 0.3
    assert any(s["codec_type"] == "audio" for s in info["streams"])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_studio_api_flow(data_dir) -> None:  # noqa: ANN001
    """The editor's calls: create from a path, preview, template, save, media upload, presets."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from samclips.api.routes import studio as studio_routes

    app = FastAPI()
    app.include_router(studio_routes.router)
    client = TestClient(app)
    video = data_dir / "in.mp4"
    _make_video(video)

    # Create from a local path (quotes around a pasted path are fine)
    r = client.post("/api/studio/projects", json={"path": f'"{video}"', "name": "API"})
    assert r.status_code == 200, r.text
    project = r.json()
    pid = project["id"]
    assert client.get("/api/studio/projects").json()[0]["id"] == pid

    # Live preview of unsaved settings: geometry + overlay picture URLs that really load
    project["headline"]["text"] = "Hi [b]there[/b]"
    r = client.post(f"/api/studio/projects/{pid}/preview", json=project)
    body = r.json()
    assert body["plan"]["width"] == 1080 and body["layers"]["headline"]
    assert client.get(body["layers"]["headline"]).status_code == 200

    # Template → save → load back
    project = client.post("/api/studio/templates/apply", json={"key": "news", "project": project}).json()
    assert project["card"]["kind"] == "news"
    assert client.put(f"/api/studio/projects/{pid}", json=project).status_code == 200
    assert client.get(f"/api/studio/projects/{pid}").json()["project"]["card"]["kind"] == "news"

    # Upload an .srt and read its words through the API
    r = client.post(
        f"/api/studio/projects/{pid}/media",
        files={"file": ("my subs.srt", b"1\n00:00:00,000 --> 00:00:01,000\nhey you\n")},
    )
    name = r.json()["name"]
    project["captions"]["source"], project["captions"]["srt"] = "srt", name
    words = client.post(f"/api/studio/projects/{pid}/words", json=project).json()
    assert [w["text"] for w in words] == ["hey", "you"]

    # Video streams with seeking (Range) and bad file names can't escape the project folder
    assert client.get(f"/api/studio/projects/{pid}/video", headers={"Range": "bytes=0-99"}).status_code == 206
    assert client.get(f"/api/studio/projects/{pid}/media/..%2F..%2Fproject.json").status_code == 404


# --------------------------------------------------------------------------- YIZERGE 1.4 extras


def test_66_caption_styles_apply_and_keep_the_source() -> None:
    """Every caption style applies; the caption source / picked words / auto emoji stay."""
    styles = caption_styles.all_styles()
    assert len(styles) == 66 and len(caption_styles.list_styles()) == 66
    p = _project()
    p.captions.source, p.captions.auto_emoji = "srt", True
    p.captions.word_styles["1.00"] = WordStyle(color="#FF0000")
    for key in styles:
        c = caption_styles.apply_style(p.captions, key)
        assert c.source == "srt" and c.auto_emoji and "1.00" in c.word_styles and c.style_name


def test_emoji_helpers_and_caption_emoji_events() -> None:
    """Emoji are split off text, removed for the subtitle renderer, and placed above caption lines."""
    assert emoji.split("hi 🔥 x") == [(False, "hi "), (True, "🔥"), (False, " x")]
    assert emoji.strip("so 🔥 hot") == "so hot"  # noqa: B005 - emoji.strip removes emoji, not characters and emoji.for_word("Money!") == "💰"
    p = _project()
    p.captions.auto_emoji = True
    words = [
        captions.KeyedWord(text=t, start=i * 0.5, end=i * 0.5 + 0.4, key=str(i))
        for i, t in enumerate(["this", "is", "fire"])
    ]
    events = captions.emoji_events(words, p, 3.0)
    assert events and events[0][2] == "🔥"


def test_templates_and_sticker_mode(data_dir) -> None:  # noqa: ANN001
    """19 templates; a card as a sticker floats over a full-frame video with nothing behind it."""
    assert len(templates.TEMPLATES) == 19
    p = templates.apply_template(_project(), "post_dark")
    p.card.mode = "sticker"
    plan = geometry.plan(p)
    back, over = overlays.card_layers(p, plan, data_dir)
    assert back is None and over is not None and plan.content.h == plan.height
    for kind in ("poll", "story_reply", "yt_reaction", "tiktok_hook", "chat", "reddit"):
        p.card.kind, p.card.mode = kind, "frame"
        assert overlays.card_layers(p, geometry.plan(p), data_dir)[0] is not None


def test_brand_kit_round_trip(data_dir) -> None:  # noqa: ANN001
    """A kit saves the branding of one project and puts it on another."""
    a = store.Project(id="aaaaaaaaaaaa", name="A")
    a.card.handle, a.watermark.on, a.outro.text = "@brand", True, "Sub now"
    store.save(a)
    key = kits.save_kit("Client X", a)
    b = store.Project(id="bbbbbbbbbbbb", name="B")
    store.save(b)
    kits.apply_kit(b, key)
    assert b.card.handle == "@brand" and b.watermark.on and b.outro.text == "Sub now"
    assert kits.list_kits()[0]["name"] == "Client X"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_builtin_sounds_are_generated(data_dir) -> None:  # noqa: ANN001
    """Every built-in sound effect can be generated."""
    for name in sfx.NAMES:
        assert sfx.builtin(name).stat().st_size > 1000


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_export_pieces_pip_broll_texts_and_sfx(data_dir, monkeypatch) -> None:  # noqa: ANN001
    """Joined pieces + PiP with a B-roll picture + text track + sound effects + sticker; then separate pieces."""
    video = data_dir / "in.mp4"
    _make_video(video)
    fonts = data_dir / "fonts"
    fonts.mkdir()
    monkeypatch.setattr(export.assets, "ensure_fonts", lambda: fonts)
    p = store.create(video, "Pieces")
    folder = store.project_dir(p.id)
    # A B-roll picture for the PiP window
    from PIL import Image

    Image.new("RGB", (320, 240), (200, 30, 30)).save(folder / "media" / "pic.png")
    p.framing.layout = "pip"
    p.framing.slots[1].kind, p.framing.slots[1].media = "media", "pic.png"
    p.pieces = [Trim(start=0.2, end=1.2), Trim(start=2.0, end=3.5)]
    p.texts = [TextBlock(id="t1", text="Hello", start=0.0, end=1.0)]
    p.sfx = [SfxEvent(id="s1", t=0.5, sound="pop")]
    p.card.kind, p.card.mode, p.card.sticker_end = "post", "sticker", 1.5
    p.captions.source = "none"
    p.export.resolution, p.export.encoder, p.export.fps = "720", "cpu", "30"
    store.save(p)

    out = export.export(p, folder)
    dur = float(
        json.loads(
            subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(out)],
                           capture_output=True, text=True, check=True).stdout
        )["format"]["duration"]
    )  # fmt: skip
    assert abs(dur - 2.5) < 0.3  # 1.0 s + 1.5 s of pieces

    # Separate pieces → one file per piece
    p.pieces_mode = "separate"
    outs = export.export_all(p, folder)
    assert len(outs) == 2 and all(o.is_file() for o in outs)


def test_auto_clipper_uses_a_studio_look(data_dir, monkeypatch) -> None:  # noqa: ANN001
    """With a caption style + preset chosen in Settings, automatic clips get Studio captions, hook and watermark."""
    from samclips.services.studio import bridge

    assert not bridge.active()  # default: the clipper's own look
    p = store.Project(id="cccccccccccc", name="Look")
    p.watermark.on, p.headline.banner.style = True, "fitted"
    store.save(p)
    store.save_preset("Channel look", p)
    monkeypatch.setenv("SAMCLIPS_AUTO_CAPTION_STYLE", "beast_red")
    monkeypatch.setenv("SAMCLIPS_AUTO_STUDIO_PRESET", "Channel look")
    config.get_settings.cache_clear()
    assert bridge.active()
    out = data_dir / "clip"
    out.mkdir()
    words = [Word(text="no", start=0.1, end=0.3), Word(text="way", start=0.35, end=0.6)]
    layers = bridge.clip_layers(words, "He did WHAT", 2.5, 3.0, out)
    assert layers.captions_ass and "Luckiest Guy" in (out / layers.captions_ass).read_text(encoding="utf-8")
    assert layers.hook_png and (out / layers.hook_png).is_file() and layers.watermark_png


def test_desktop_icon_and_url(data_dir) -> None:  # noqa: ANN001
    """The desktop app draws its icon once and opens the configured dashboard address."""
    from samclips import desktop

    ico = desktop.icon_path()
    assert ico.is_file() and ico.suffix == ".ico" and desktop.icon_path() == ico
    assert desktop._url().startswith("http://127.0.0.1:")
