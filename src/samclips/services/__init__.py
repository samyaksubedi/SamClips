"""
services — the pipeline steps. Each sub-package does one job:

    ingest/      download the source video (YouTube, Drive, direct link, local file)
    transcribe/  speech → words with timestamps (faster-whisper on the GPU)
    moments/     pick the best clip-worthy ranges (Claude, with a heuristic fallback)
    styles/      Style Templates (how a clip should look)
    render/      cut + 9:16 reframe + captions + export (FFmpeg/NVENC)
    pipeline.py  runs all steps in order for one source
"""
