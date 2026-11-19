"""
samclips — local clipping automation.

Package layout (see PLAN.md §9):
    api/       → web routes (thin, no business logic)
    core/      → shared infrastructure (db, jobs, claude, ffmpeg, logging)
    services/  → the pipeline steps (ingest, transcribe, moments, render, ...)
    adapters/  → talking to outside websites/APIs (later phases)
"""

# Single place for the app version (shown in the CLI and the web UI)
__version__ = "0.1.0"
