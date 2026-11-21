# Architecture

## Processes

```
 samclips api        FastAPI: JSON API + the React dashboard (web/dist) + the Telegram bot thread
 samclips worker     job queue in SQLite: clips, re-renders, campaign scans/briefs/joins, publishing,
                     submitting, tracking views, daily summary — one job at a time, priorities, retries
 samclips live run   live watcher: checks the watchlist, records streams, reads chat, finds spikes
                     → queues clip jobs for the worker
```

Settings live in `.env`; `get_settings()` re-reads it when it changes, so the Settings page / Telegram
`/settings` (services/settings_ui.py) reach every process within a minute.

They share state only through the SQLite database (WAL mode) and a few small files in the data
folder: `paused.json` (pause flag), `heartbeat_worker` / `heartbeat_live` (for `/status`),
`daily_summary.json`, `browser/selector_fixes.json` (self-healing repairs).

## Clip pipeline (`services/pipeline.py`)

```
ingest  → yt-dlp / gdown / httpx (long YouTube VODs ≤ 1080p; long Twitch VODs audio-first)
transcribe → faster-whisper large-v3-turbo on the GPU (words + timestamps)
moments → Claude round 1 per ~hour chunk + judge round over all candidates
          prompt includes: style playbooks, recent rejects, OUR OWN POSTS' best/worst hooks (tracker)
render  → precise word timing (Demucs + wav2vec2) → speaker filter (optional, pyannote)
          → per-shot layouts (face track / dual / facecam split / blurred) → captions (ASS) → NVENC
review  → dashboard + Telegram preview → approve → scheduler → publisher → submitter → tracker
```

## Code layout

```
src/samclips/
  api/            app.py (factory), routes/dashboard.py, routes/stats.py, routes/review.py (legacy page)
  core/           db, models, jobs (queue), claude (headless calls), ffmpeg, control (pause/heartbeat)
  services/
    ingest/ transcribe/ moments/ render/ vision/ audio/ styles/ indexer/   ← Clip Factory
    live/        watcher, recorder, chat (Twitch IRC, YouTube), kick_chat (Centrifugo), official_api,
                 campaign_watch (joined-campaign creators live? → Telegram Record; worker thread)
    scout/       campaign sites, extraction, scoring, briefs, pictures
    posting/     scheduler, publisher, youtube, instagram, tiktok, submitter, audiences
    browser/     session (bot browsers), healing (self-healing selectors), youtube_ask
    tracker/     stats (read numbers), service (schedule), earnings, learning, summary
    notify/      telegram (send), review_bot (buttons + commands loop), commands, messages, cards
web/src/          React dashboard: pages/, components/, hooks/queries.ts, lib/api.ts
tests/            pytest — no network, GPU or real Telegram needed
```

## Database tables (`core/models.py`)

| Table | Holds |
|---|---|
| sources, moments, clips | videos → picked moments → rendered clips (review status, reject reason) |
| jobs | the work queue |
| claude_calls | every Claude call (purpose, time, cost equivalent) |
| layout_profiles | remembered facecam position per channel |
| live_channels, live_sessions | watchlist + recordings |
| campaigns | everything Campaign Scout found (+ brief, score, joined) |
| creators | streamers we clip (groups clips / campaigns) |
| channels, accounts | our posting channels and their social accounts |
| posts | one clip on one account (schedule, status, link, latest views/likes/comments) |
| post_stats | every view reading (history → charts, "views today") |
| submissions | post links submitted to campaigns (+ the campaign's verdict) |
| payouts | money received, typed in by you |

New columns are added automatically on start (`core/db.py`, additive migrations only).
