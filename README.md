# SamClips

Local clipping automation. **Phase 1 — Clip Factory:** paste a long video link →
get vertical 9:16 clips with face-centred framing, word-by-word captions, a hook box,
silences removed and normalised audio, ready to review in your browser.

Full roadmap: [PLAN.md](PLAN.md).

## Setup (once)

```powershell
# 1. Install Python dependencies into .venv (uv reads pyproject.toml)
uv sync

# 2. Optional: copy the settings template and edit it
copy .env.example .env

# 3. Check that ffmpeg, NVENC, CUDA and Claude are all found
uv run samclips doctor
```

Needs: Python 3.11, FFmpeg on PATH, Node (for YouTube downloads via yt-dlp), Claude Code
logged in (`claude` on PATH). Heavy data goes to `C:\SamClipsData` (change with
`SAMCLIPS_DATA_DIR`).

## Make clips

```powershell
# Run everything now (download → transcribe → Claude picks moments → render)
uv run samclips clip "https://www.youtube.com/watch?v=..." -n 5

# Or queue it and let the background worker do it
uv run samclips clip "https://..." --queue
uv run samclips worker
```

The first run downloads the Whisper model (~1.6 GB) into `C:\SamClipsData\models`.

## Dashboard

```powershell
uv run samclips api       # dashboard + API at http://127.0.0.1:8000
uv run samclips worker    # second terminal: processes videos/re-renders added from the dashboard
```

Pages: Overview (numbers + charts), Review (play / approve / reject / re-render / copy caption),
Videos (add links, pipeline status), Jobs (background queue), Styles (layers + playbooks).
The old Phase 1 page is still at `/legacy/`.

The dashboard lives in `web/` (Vite + React + TypeScript, Tailwind v4, shadcn/ui, Recharts,
TanStack Query). After changing it, rebuild once — FastAPI serves `web/dist`:

```powershell
cd web
npm install      # first time only
npm run build    # → web/dist, served by `samclips api`
npm run dev      # optional: live-reload dev server on :5173 (proxies /api to :8000)
```

## Live streams (Phase 5)

```powershell
uv run samclips live add https://www.twitch.tv/kaicenat --lang en      # watchlist
uv run samclips live add https://www.youtube.com/@IShowSpeed --creator ishowspeed
uv run samclips live run          # terminal 1: check channels, record live ones, clip chat spikes
uv run samclips worker            # terminal 2: turns the spike cuts into clips
uv run samclips live list         # watchlist + recordings
uv run samclips live to-source 3  # after a stream: process the whole recording like a long VOD
```

- Twitch: recorded with Streamlink (skips ad breaks) + live chat via anonymous IRC.
- YouTube: recorded with ffmpeg (separate video + audio) + live chat followed with yt-dlp.
- Kick: recorded, but chat is not supported yet (Kick moved chat to Centrifugo in Oct 2026).
- A chat spike (≥3× the last 10 minutes, lots of LMAO/💀/W) → 45 s before … 12 s after is cut →
  normal pipeline (Whisper + Claude with CHAT EXPLODED + audio-energy tags) → Review page.
- Settings: `SAMCLIPS_LIVE_*` in `.env.example` / `config.py` (parallel recordings, quality,
  disk guard, spike threshold, max clips per hour).

## Other commands

| Command | What it does |
|---|---|
| `samclips clips` | List clips and their status |
| `samclips worker --once` | Process the queue, then exit |
| `uv run pytest` | Run the tests |
| `uv run ruff check .` | Lint |

## Project layout

See PLAN.md §9. Code lives in `src/samclips/` (`api/`, `core/`, `services/`).
Every file, function and code block is commented — keep it that way.
