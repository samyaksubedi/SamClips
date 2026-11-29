"""
studio — the manual 9:16 editor (PLAN "Studio — manual editor").

    schemas.py    the project file format (everything the user sets in the editor)
    store.py      create / load / save / list projects, uploads, presets
    geometry.py   where every piece goes on the canvas (shared by preview and export)
    overlays.py   Pillow pictures: backdrops, cards, headline, watermark, rounded-corner masks
    captions.py   caption words (Whisper / .srt) → styled, animated .ass subtitles
    outro.py      animated template outro → short .mp4
    templates.py  built-in whole-video templates (our own designs)
    export.py     one ffmpeg command → the finished video, with progress + cancel
"""
