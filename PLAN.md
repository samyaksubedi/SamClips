# SamClips — Master Plan

> Local, always-on clipping automation for one operator (me). Runs on my laptop
> (RTX 4050, 6 GB VRAM). Python does the heavy work, Claude Code (`claude -p`)
> makes the creative decisions, I approve clips before anything goes public.

Last updated: 2026-11-19

---

## 1. Goal

Turn the full clipper workflow into a mostly automatic pipeline:

1. Find the most profitable campaigns across all clipping websites.
2. Get the allowed source footage (VODs, Drive, YouTube, **live streams**).
3. Find the best moments (transcript + live-chat spikes + audio energy).
4. Edit them in the **currently viral style** for that creator/niche (captions,
   zooms, beat-sync, SFX).
5. I approve in a review queue.
6. Post from the right account, submit to the right campaign within 30 minutes.
7. Track views + earnings for every account and every clipping site.
8. Learn from results so clips get better every week.

My daily job: ~10–15 min — join campaigns, approve/reject clips, re-login when asked.

---

## 2. Ground rules (non-negotiable)

| Rule | Why |
|---|---|
| No fake / bought views, no engagement pods, no throwaway-account farms | Platforms run bot scores; bans + earnings clawed back |
| One account per clipping website (one Content Rewards, one Clipster, one Vyro...) | Platform terms: one marketplace account per person |
| One post → one campaign, once, ever | Content Rewards / Clipster rule |
| Same clip never posted twice on the same app (not even on two of my accounts) | Vyro rule + TikTok hides reused content |
| Same clip on TikTok + IG + Shorts is OK (one post per app) | Allowed |
| Same *source footage* for campaigns on different sites is OK **if each brief allows it** — but every campaign gets a **new cut** | Reused-content rules |
| Only footage the brief authorizes (correct source + dates) | #1 rejection reason |
| `#ad` / disclosure visible at the start of every clip + campaign tags | FTC + campaign rules |
| No copyrighted music unless provided/cleared by campaign | Clipper is responsible for music rights |
| Human approves every clip before posting | Quality + account safety |
| Claude never solves captchas / logins / 2FA — I do | Account safety |
| Human-like posting pace (~3–6 posts / account / day, random offsets) | Avoid throttling / shadowbans |

---

## 3. Architecture

```
┌──────────────────────── Claude Code via `claude -p` (the brain) ─────────────────────────┐
│ read briefs · write Style Templates · pick moments · hooks/captions · score · fix scripts │
└───────────────────────────────────────────▲──────────────────────────────────────────────┘
                                            │ small text + few frames only
┌───────────────────────────────────────────┴──────────────────────────────────────────────┐
│                         Python backend (FastAPI + job workers)                            │
│                                                                                           │
│  0 Viral Indexer ─► Style Templates                                                       │
│  1 Campaign Scout ─► 2 Source Ingest / 2b Live Recorder + Chat Spike Detector             │
│        ─► 3 Moment Finder ─► 4 Scorer ─► 5 Renderer (FFmpeg/NVENC + HyperFrames)          │
│        ─► 6 Review Queue ─► 7 Poster + Auto-Submit ─► 8 Tracker ─► 9 Learning Loop        │
│                                                                                           │
│  Shared: Job Queue · SQLite DB · Source Library · Uniqueness Ledger · Browser Manager     │
└───────────▲───────────────────────────────▲───────────────────────────────▲──────────────┘
            │                               │                               │
   Web UI (localhost:3000)          Telegram bot (alerts,           Brave profiles via
   dashboard / review               quick approve)                  Playwright
```

### Tech stack

| Area | Tool |
|---|---|
| Backend / API | Python 3.11+, FastAPI |
| Jobs | Job queue with priorities, retries, pause-on-Claude-limit (start: SQLite-backed queue or Huey; Redis+RQ if needed) |
| Database | SQLite (WAL mode) → Postgres later if needed |
| Download | `yt-dlp` (YouTube/Twitch/Kick/TikTok), `streamlink` (live), `gdown` / Drive API, plain HTTP |
| Live chat | `pytchat` / `chat-downloader` (YouTube), Twitch IRC, Kick websocket |
| Speech | `faster-whisper` large-v3-turbo int8 on CUDA (word timestamps) |
| Audio analysis | `librosa` (beats, onsets, loudness), PANNs/YAMNet (SFX/music/laughter classifier) |
| Video analysis | PySceneDetect (cuts), OpenCV, MediaPipe (face tracking for 9:16 crop), OCR for on-screen text |
| Rendering | FFmpeg with NVENC (main), ASS subtitles for captions, **HyperFrames** (Node 22, `npx hyperframes render`) for fancy animated captions/overlays only |
| Fingerprints | perceptual video hash + audio fingerprint |
| Browser automation | Playwright (Python) driving **Brave** with persistent profile folders |
| Official APIs | YouTube Data API v3 (upload + stats), YouTube Analytics API, Instagram Graph API (stats) |
| AI | Claude Code headless: `claude -p "<prompt>" --output-format json` on my Pro plan |
| UI | Next.js (or lightweight React) at `localhost:3000`, reachable from phone on same WiFi |
| Alerts | Telegram bot |

---

### Infrastructure (checked on the laptop 2026-11-19)

Machine: i5-13420H · 16 GB RAM · RTX 4050 Laptop 6 GB (driver 595.97) · C: 202 GB free ·
Python 3.11.9 · Node 24.20 · FFmpeg 8.1.1 full build · Docker 29.9 (Docker Desktop, WSL2).

**Decision: run SamClips natively on Windows, no Docker for the core.**
- Playwright must drive the Windows Brave profiles (manual logins) → native.
- GPU (CUDA Whisper + NVENC) is simplest and fastest natively; no WSL file-I/O overhead on big videos.
- Docker Desktop idles at ~2–4 GB RAM — too much on 16 GB with Whisper + recorders + Brave.
- Core stays simple: Python venv (`uv`), SQLite (no DB server), SQLite-backed job queue, Node only for UI + HyperFrames.
- Docker used only where it helps: optional services later (e.g. Postgres/Redis if we outgrow SQLite) and the optional VPS side.
- Runs as background services on login (Windows Task Scheduler / NSSM), watchdog restarts.

**Data folder outside OneDrive:** the project lives in a OneDrive-synced folder → all heavy data
goes to `C:\SamClipsData\` (sources, recordings, clips, models, profiles, db). Code stays in the repo.

**Disk budget (202 GB free):**

| Item | Size | Policy |
|---|---|---|
| Live recordings | ~1–1.5 GB/stream/h at 720p (~3 GB at 1080p); 4 streams × 8 h ≈ 40–100 GB/day | Rolling chunks; chunks without spikes deleted after processing; keep ±2 min around spikes; raw ≤ 48 h |
| Source VODs | 1–4 GB each | Delete after 7 days or campaign end (analysis kept) |
| Rendered clips | 20–50 MB each | Keep 30 days after posting |
| Viral index reference clips | ~100 × 10 MB per niche | Deleted right after analysis |
| Models (Whisper turbo, audio classifier, MediaPipe) | ~3 GB | Permanent |
| Brave profiles, DB, logs | ~2–5 GB | Permanent, logs rotated |

Hard cap: SamClips data ≤ 120 GB; always keep ≥ 50 GB free for Windows. Disk guard pauses
recording/ingest and sends Telegram alert when limits are hit.

## 4. Core concepts

### 4.1 Channel (persona)
A themed group of my social accounts. Campaigns are assigned to a Channel.

```
Channel "GTA Clips"
  ├─ TikTok     @gta.moments.x      (browser profile SC-GTA)
  ├─ Instagram  @gta.moments.x      (browser profile SC-GTA, Business account)
  ├─ YouTube    "GTA Moments X"     (OAuth token, no browser needed)
  ├─ Niche: gta  · default templates: gta
  └─ Limits: 4 posts/day/account, posting windows 10:00–23:00
```

### 4.2 Bot browsers (one per account) — clarified 2026-11-20
Brave is ONE program (`brave.exe`) that can be opened many times at once, each time with a
different **data folder**. Each folder = a fully separate browser (own window, cookies, logins).
Chromium locks a data folder while it's open, so sharing one folder (or the user's own Brave,
whose profiles all live in one folder) would make the bot wait — separate folders = no lock fights.

```
brave.exe (installed once)
   ├── C:\Users\Acer\...\Brave            → the user's own Brave — NEVER touched by the app
   ├── C:\SamClipsData\browser\ask        → bot browser: Ask-only Google account (Gemini Ask)
   ├── C:\SamClipsData\browser\hub        → bot browser: campaign sites
   ├── C:\SamClipsData\browser\speed      → bot browser: Speed channel TikTok + IG
   └── C:\SamClipsData\browser\gta        → bot browser: GTA channel TikTok + IG
```

| Bot browser | Logged in to | Used by | Phase |
|---|---|---|---|
| `ask` | a separate Google account made only for Ask (linked to nothing else) | Gemini Ask job | next |
| `hub` | Content Rewards, Clipster, Vyro, Promote.fun, Clipstake… (1 account each) | Campaign Scout, auto-submit (< 30 min), earnings tracker | 4 |
| `speed`, `gta`, `podcast`, … | that channel's TikTok + Instagram | Poster, stats tracker | 6 |

Not needing a browser: downloads (yt-dlp/gdown), live recording + chat, Viral Indexer, Whisper /
Claude / FFmpeg, YouTube uploads (official API), Telegram (bot API).

- Playwright `launch_persistent_context(user_data_dir=<folder>, executable_path=brave.exe)`.
- Accounts never mix → platforms can't link them; the user's personal Brave is never touched.
- Different bot browsers run **in parallel**; one browser = one job at a time (two posts to the same
  account go one after the other, which also looks more natural).
- First login: `samclips browser login <name>` (or UI → "Open browser to log in") → the user logs in
  once, closes the window; the login stays in that folder. The app never types passwords.
- Logged out / captcha / 2FA → stop that browser's jobs, alert (Telegram), never auto-solve.
- Human pace in every script (random waits, typing speed); normal automation only, no stealth tricks.

### 4.2b RAM / GPU budget (16 GB RAM, 6 GB VRAM)
| Consumer | RAM | Notes |
|---|---|---|
| Whisper large-v3-turbo (GPU) | ~2–3 GB RAM + ~3 GB VRAM | only while a job transcribes |
| Render (FFmpeg NVENC) | ~0.5–1 GB | short bursts |
| Live recording (per stream) | ~0.1–0.2 GB | ffmpeg stream copy + chat reader |
| Bot browser (each) | ~0.3–0.5 GB | open only for the 1–2 min of its task |
| API + dashboard | ~0.2 GB | always |
| User's own Brave/apps | rest | the laptop is still used normally |

Rules (resource guard, built with the first bot browser):
- Heavy GPU work (Whisper, render) currently runs one job at a time (single worker); the
  planned three-lane queue below keeps one clipping worker and adds separate posting and
  background workers.
- Max **2 bot browsers open at once** (`BROWSER_MAX_PARALLEL`); a browser job waits if free RAM
  < 2 GB (psutil check) and retries in a minute — never crashes the laptop.
- Bot browsers run with background tabs/extensions off and close right after their task.
- If RAM stays low (user's own Brave with many tabs), jobs simply wait; live recording keeps
  priority (it can't be redone later).

### 4.3 Source Library
Every VOD/stream/Drive file is downloaded + transcribed **once** and shared by all campaigns
that are allowed to use it. Stores: file, transcript (word timings), audio features, scene
cuts, chat log, which campaigns authorize it, and date ranges. Raw video auto-deleted after
N days / disk limit; analysis data kept.

### 4.4 Uniqueness Ledger
Every rendered clip gets a fingerprint. Before posting the app blocks:
- same/near-same clip already on **this app** from **any** of my accounts,
- a post URL already submitted to any campaign,
- footage not authorized by the target campaign's brief,
- missing disclosure/tags per brief checklist.
Offers "make a new cut" (different moment/hook) with one click.

### 4.5 Style Templates (layered)
A JSON recipe the renderer follows. Layers from general → specific; specific wins:

```
Niche (gta) → Creator (speed) → Campaign (brief rules) → Platform (tiktok) → Account (learned)
```

Example:
```json
{
  "name": "speed_irl_2026-11",
  "layout": "facecam_top_40_gameplay_bottom_60",
  "captions": { "mode": "word_by_word", "font": "Montserrat ExtraBold", "size": 90,
                "color": "#FFFFFF", "highlight": "#FFE600", "outline": 6,
                "position": "center", "max_words": 3, "emoji": true },
  "hook": { "text_box_first_2s": true, "starts_with": "loud reaction" },
  "editing": { "cut_silence_over": 0.4, "cuts_per_5s": 2, "zoom_on_loud_words": 1.25 },
  "beat_sync": { "enabled": false, "cut_every_n_beats": 2,
                 "on_drop": ["flash", "shake", "zoom_1.3"], "speed_ramp": true },
  "audio": { "sfx": ["vine_boom_on_reaction"], "music": "none", "loudness_lufs": -14 },
  "length_sec": [18, 30],
  "variants": ["A", "B", "C"]
}
```
Fallbacks: creator missing → niche; niche missing → generic "viral shorts" default.
Campaign rules always win. Manual mode: paste any reference clip → template in ~2 min.

---

## 5. Modules in detail

### 0. Viral Indexer
**When:** automatically when a campaign introduces a new creator/niche; full refresh every
~2 months; weekly mini-refresh (top 20) for hot niches (e.g. GTA 6 launch); manual anytime.

**Steps**
1. **Targets (Claude):** from the brief → creator handles, keywords, hashtags, platforms, date range.
2. **Candidates (Python, metadata only):** creator's own Shorts/TikToks, fan clip channels,
   keyword/hashtag search — via `yt-dlp`, slow & polite.
3. **Classify:** `viral_score = views_per_day / channel_median_views_per_day`
   - Viral: ≥5× → top 50 · Normal: 0.5–1.5× → 50 (baseline, avoids survivorship bias).
4. **Download ~100 clips & extract a "style fingerprint" each:**
   - Python: transcript + first-3s hook (Whisper), cuts/sec & zooms (PySceneDetect/OpenCV),
     beats + % cuts on beat, SFX/music/loudness (librosa + classifier), length, OCR text.
   - Claude: 6–10 sampled frames → caption style/colour/position, layout, overlays, emojis.
5. **Compare viral vs normal** (Python stats) → **Claude writes** main template + 2 variants
   + a short playbook ("what makes Speed clips go viral").
6. Delete downloaded reference videos, keep the data. We copy **style only**, never re-upload.

### 1. Campaign Scout
- Platform **adapters** (one plugin per website, same interface):
  ```python
  class ClippingPlatform:
      list_campaigns(); get_campaign(id); join(id)
      submit(id, post_url); get_submissions(); get_balance()
  ```
- Order: **Content Rewards** (814 live) → **Clipster** (147) → Vyro, Promote.fun, Clipstake →
  others (Clipping.net, Reach.cat, …). Whop = payout processor only.
- Scrape every 2–4 h via `SC-Hub` profile.
- **Claude parses each brief** → structured rules: platforms + per-platform rate/min/cap,
  source links + allowed dates, live-clipping channels, required tags/handles/disclosure,
  length, language, banned items, pre-approval, audience requirements.
- **Score:** `rate × P(hit cap) × budget_left × niche_fit − competition − strictness`.
- Telegram: "🔥 New GTA campaign $2/1K, $15k left, live clipping allowed → [Join]".
- Detect footage updates on joined campaigns.

### 2. Source Ingest
- Handles YouTube videos/playlists, Twitch/Kick VODs (`yt-dlp`), Google Drive files/folders
  (`gdown`/Drive API), Dropbox, direct MP4, uploaded files.
- Respects brief date windows (e.g. "only the Oct 14 stream").
- Writes to Source Library; triggers transcription + analysis jobs.

### 2b. Live Recorder + Chat Spike Detector
- **Watchlist (auto):** channels from campaigns that allow live clipping; checked every
  2–3 min (YouTube / Twitch / Kick). Goes live → auto record + chat capture.
- **Discovery (suggest):** live now in a category (e.g. "GTA 6") sorted by viewers
  (Twitch API, YouTube live search) → "🔴 X playing GTA 6, 80k viewers [Record]".
  Auto-record only if a campaign authorizes that channel.
- Recording in rolling 10-min chunks (`streamlink`/`yt-dlp`); limits: max concurrent
  streams (default 4), min free disk space; ~2–4 GB/stream/hour at 1080p.
- **Spike detection:** messages per 10 s vs rolling baseline (z-score / ≥3×) + keyword/emote
  weights ("LMAO", "💀", "W", "CLIP IT", "no way") + audio loudness spikes.
- Spike → cut −45 s / +15 s → Moment Finder confirms + refines.

### 3. Moment Finder
- Whisper (GPU) word-level transcript.
- Python pre-filter: chat spikes, loudness, laughter, scene energy → top-N windows.
- Claude picks best 15–60 s moments (stand-alone, strong first second, cut on whole sentences),
  writes hook text, title, caption, hashtags per brief.

### 4. Scorer
- Claude rates candidates vs niche/creator playbook + learned account data → 0–100.
- Only top candidates rendered (saves GPU + Claude usage).

### 5. Renderer
- FFmpeg + NVENC: cut, 9:16 reframe (MediaPipe face tracking; facecam-top / gameplay-bottom
  stacks for streams), silence removal, loudness normalize (-14 LUFS).
- Captions: Whisper word timings → ASS subtitles in template style; platform safe zones.
- **Beat-sync editing:** librosa beats/onsets/drops + energy curve → edit plan (high-action
  shots on drops) → cuts / punch-in zoom / flash / shake / speed ramp / RGB split on beats.
  Talking clips: zoom + SFX on loud/emphasized words instead.
  (Reference: open-source `beat-synced-edit`, MIT.)
- HyperFrames only for animated kinetic captions, overlays, fancy transitions.
- Auto disclosure at start, campaign tags, no watermarks/logos except brand's.
- Outputs per platform (TikTok/Shorts/Reels variants) + fingerprint into Ledger.

### 6. Review Queue (UI + Telegram)
- Card: preview, score, hook, caption, brief checklist (✅ #ad ✅ length ✅ tags ✅ music),
  target campaign + Channel + platforms.
- Actions: Approve & Schedule · Edit caption · Re-render (other variant) · Reject (reason
  feeds learning).

### 7. Poster + Auto-Submit
- **YouTube:** Data API upload per channel (OAuth), sets paid-promotion flag.
- **TikTok / Instagram:** Playwright scripts in the Channel's Brave profile: upload, caption,
  attach campaign sound if required (sound campaigns), post, capture post URL.
- Immediately submit URL to the campaign via `SC-Hub` adapter (**< 30 min** window).
- Scheduler: per-account posting windows, random offsets, spreads campaigns across the day,
  respects platform limits (e.g. Vyro 5 posts/account/campaign/24h).
- **Self-healing scripts:**
  ```
  failure → save screenshot + HTML + error + script version
    ├─ logged out / captcha / 2FA → stop, Telegram me (Claude never touches these)
    └─ page changed → claude -p fixes selectors/script → dry-run (stop before Post)
           ├─ pass → save new version, retry
           └─ fail → keep old version, Telegram me
  ```
  Selectors live in config files; every script version saved for rollback.

### 8. Tracker
- **Social stats** per post: YouTube Data/Analytics API; Instagram Graph API (fallback:
  dashboard scrape); TikTok via `yt-dlp` public counts (fallback: TikTok Studio scrape);
  X via scrape.
- Schedule: every 30 min (first 24 h) → every 3 h (days 2–7) → daily (days 8–30) → stop.
- Every check stored as a snapshot → view curves.
- **Clipping sites** (adapters, every 1–2 h): status (pending/approved/rejected+reason/flagged),
  counted views, earned, pending, withdrawable.
- Alerts: approved / rejected (Claude suggests fix + appeal text) / view mismatch between app
  and platform / clip hit cap / campaign budget ≥90% spent / payout ready / account logged out.
- Own earnings calculator: rate × counted views with min, cap, 10%/5% fee, 30-day window.

### 9. Learning Loop
- Per clip: template + variant, hook type, length, moment source (chat spike / transcript),
  posting time, account → views at 24 h / 7 d, approval result, earnings.
- Updates: scorer weights, winning template variant per account/platform, best posting times.
- After ~100–200 own clips, predictions are tuned to **my** accounts.

---

## 6. Claude usage budget (Pro plan, 5-hour + weekly limits)

- Claude = decisions only. Never send whole videos; send transcripts (trimmed), stats
  summaries and ≤10 frames.
- Templates written once per niche/creator and reused.
- Python pre-filters candidates before Claude sees them.
- Job queue tracks Claude calls; on limit → jobs pause and resume after reset.
- Priority: submit-window jobs > review-queue clips > scouting > indexing.
- Dashboard shows "Claude usage today" estimate.

---

## 7. Web UI (127.0.0.1:8000, served by the API)

Look (redesigned 2026-11-21, inspired by Content Rewards' dashboard): Inter, light-grey canvas + white
rounded cards, ONE orange accent, pill buttons/tabs, soft tinted chips, matching dark mode.
Sidebar groups: **Clips** (Home, Review, Videos, Live) · **Grow** (Creators, Campaigns, Posting) ·
**System** (Jobs, Styles) + a status card (posting dry-run/live, recordings, disk).

| Page | Content (built) |
|---|---|
| 🏠 Home | Greeting, "Finish setting up" checklist from the real state (`/api/setup`: Telegram, channel, YouTube API, IG login, hub login, joined campaign, dry run off), tiles (to review, approved, posted, processing), charts, recent videos |
| ✂️ Review | Tabs by status, clip cards, approve / reject-with-reason / re-render, big player |
| 🎞 Videos | Sources + all found moments (render saved candidates) |
| 🔴 Live | Live now in GTA 6 (YouTube discovery, Record button), watchlist, recordings (latest 5 + show all; stale ones = stopped) |
| 👤 Creators | Cards (banner + real YouTube picture, clips / approval % / campaigns, best pay); creator page with banner header, KPIs, tabs Campaigns / Clips / Posts / Videos |
| 🎯 Campaigns | Discover feed: hero carousel (top 3), theme rows (GTA 6 · Streamer clipping · Music · Brand & UGC), image cards with fit score + pay chips; campaign page `/campaigns/:id` (hero, chips, Read rules / Join → Make clips, pay + budget bar, fit, brief, Do / Don't, footage) |
| 📤 Posting | Channels + accounts (platform icons, warming), upcoming / done posts, cancel |
| ⚙️ Jobs, 🎨 Styles | Worker queue; style layers |
| 📈 Stats / ⚙️ Settings | **Not built** — Stats comes with the Tracker (6h); settings are CLI + `.env` for now |

---

## 7b. Telegram notifications

- Bot created with @BotFather → token in `.env`; my chat ID whitelisted (bot ignores everyone else).
- `python-telegram-bot` with **long polling** (laptop calls Telegram; no public URL/webhook needed).
- Campaign alerts (2026-11-21) = a **picture card** (notify/cards.py, Pillow: campaign banner + creator
  picture + pay chips + budget bar) with caption (pay per 100K views after fee, $ left or pool rules,
  creator, type, platforms, site fee, fit score in plain words) + buttons Read rules · Join · Open on site.
  Only NEW campaigns with fit ≥ 60, once each, max 5 per site per hourly scan.
- Message types: campaign alerts, "N clips waiting review", clip preview (low-bitrate MP4,
  under the 50 MB Bot API upload limit) with inline buttons **[✅ Approve] [🔁 Re-render] [❌ Reject]**,
  approved/rejected/flagged, cap hit, budget low, payout ready, logged out, script broken, job errors.
- Commands: `/status`, `/queue`, `/earnings`, `/live`, `/pause`, `/resume`.
- Settings: quiet hours, digest mode (one summary every N hours), per-type on/off.

## 7c. Remote dashboard access — OPTIONAL, build last (only if needed)

> Not part of the core build. Decide after Phase 6 whether it's needed; until then use
> `localhost` + Telegram. Hostinger KVM 2 (2 vCPU, 8 GB RAM, 100 GB NVMe) already owned.

Heavy work stays on the laptop (GPU, Brave profiles). The VPS is only the secure front door.

```
Phone (anywhere) ──HTTPS──► VPS: Caddy (TLS + login) ──WireGuard tunnel──► Laptop: UI :3000 / API :8000
                                 + heartbeat watchdog ("laptop offline" → Telegram)
```
- Laptop opens an **outgoing** WireGuard tunnel to the VPS → no ports opened on home router.
- Caddy on VPS: automatic HTTPS (domain/subdomain), login in front of the dashboard; app also has its own login.
- Dashboard bound to the tunnel only, never directly to the internet.
- Remote previews use low-bitrate proxies (home upload speed).
- VPS watchdog: if the laptop heartbeat stops → Telegram "SamClips laptop offline".
- Quick start alternative: Tailscale (free Personal plan is non-commercial use only) — fine for testing.

## 8. Data model (first draft)

```
platforms(id, name, adapter, fee_pct)
campaigns(id, platform_id, ext_id, title, creator, niche, pay_model, rates_json,
          budget_total, budget_left, rules_json, source_links_json, live_channels_json,
          status, score, channel_id, joined_at)
channels(id, name, niche, browser_profile, limits_json)
accounts(id, channel_id, app[tiktok|instagram|youtube|x], handle, auth_type, status)
sources(id, url, kind[vod|live|drive|upload], creator, recorded_at, path,
        transcript_path, analysis_json, expires_at)
source_campaigns(source_id, campaign_id)
chat_spikes(id, source_id, t_start, t_end, score)
templates(id, scope[niche|creator|campaign|platform|account], key, version, json, playbook)
index_runs(id, scope_key, started_at, clips_viral, clips_normal, template_id)
candidates(id, source_id, campaign_id, t_start, t_end, origin, hook, score)
clips(id, candidate_id, template_id, variant, file_path, fingerprint, status, reject_reason)
posts(id, clip_id, account_id, app, post_url, posted_at)
submissions(id, post_id, campaign_id, submitted_at, status, reason, counted_views, earned)
stat_snapshots(id, post_id, taken_at, views, likes, comments, shares)
balances(id, platform_id, taken_at, pending, withdrawable)
jobs(id, type, payload_json, priority, status, attempts, run_after, error)
script_versions(id, name, version, path, status, created_at)
claude_calls(id, job_id, purpose, at, ok)
```

---

## 9. Folder structure & code conventions

Modern Python "src layout", managed with `uv` (`pyproject.toml` + `uv.lock`).

```
SamClips/                         # code only (this folder is OneDrive-synced → no heavy data here)
├─ PLAN.md                        # this plan
├─ README.md                      # how to install / run
├─ pyproject.toml                 # Python project, dependencies, tool config (ruff, pytest)
├─ uv.lock                        # exact dependency versions
├─ .env.example                   # template for secrets (.env itself is gitignored)
├─ .gitignore
├─ migrations/                    # Alembic DB migrations
├─ src/
│  └─ samclips/
│     ├─ __init__.py
│     ├─ __main__.py              # `python -m samclips ...` entry point
│     ├─ cli.py                   # CLI commands (run api, run worker, clip <url>, ...)
│     ├─ config.py                # settings from .env (pydantic-settings)
│     ├─ paths.py                 # all data paths → C:\SamClipsData\...
│     ├─ api/                     # FastAPI layer (HTTP only, no business logic)
│     │  ├─ app.py                # app factory
│     │  ├─ deps.py               # shared dependencies (db session, auth)
│     │  └─ routes/               # campaigns.py, clips.py, review.py, stats.py, live.py ...
│     ├─ core/                    # shared infrastructure
│     │  ├─ db.py                 # SQLite engine/session (WAL)
│     │  ├─ models.py             # SQLAlchemy tables
│     │  ├─ jobs.py               # job queue (priorities, retries, pause on Claude limit)
│     │  ├─ claude.py             # `claude -p` wrapper + usage tracking
│     │  ├─ browser.py            # Brave profile manager + per-profile locks
│     │  ├─ ledger.py             # Uniqueness Ledger (fingerprints, duplicate checks)
│     │  ├─ disk_guard.py         # disk limits + cleanup
│     │  ├─ notify.py             # Telegram bot
│     │  └─ logging.py
│     ├─ services/                # one package per module of the pipeline
│     │  ├─ ingest/  live/  transcribe/  moments/  scorer/
│     │  ├─ render/  indexer/  styles/  scout/  review/
│     │  └─ poster/  tracker/  learning/
│     │     (each: service.py = logic, tasks.py = job handlers, schemas.py = data shapes)
│     ├─ adapters/                # talking to outside websites/APIs
│     │  ├─ clipping/             # base.py, content_rewards.py, clipster.py, vyro.py ...
│     │  └─ social/               # base.py, youtube.py, tiktok.py, instagram.py, x.py
│     ├─ automation/              # Playwright scripts + selectors/*.json (versioned, self-healing)
│     └─ assets/                  # caption styles (ASS), fonts, SFX, HyperFrames templates
├─ tests/                         # pytest, mirrors src/samclips/
└─ web/                           # Next.js dashboard

C:\SamClipsData\                  # heavy data, NOT synced (see Infrastructure)
   db\  sources\  recordings\  clips\  models\  profiles\  logs\  tmp\
```

**Code conventions (compulsory, always):**
- Every file starts with a docstring explaining what the file is for.
- Every function/class has a docstring (what it does, inputs, outputs).
- **Every code block gets a comment explaining what it does and why.**
- Type hints everywhere; `ruff` for lint + format; `pytest` for tests.
- API routes stay thin → logic lives in `services/`, outside-world calls live in `adapters/`.
- No hard-coded paths or secrets → `config.py` / `paths.py` / `.env`.

---

## 10. Build phases

### ▶ Update 2026-11-29 (after `samclips reset`, everything below the scaling plan built)
Built today, 375 tests passing: scaling **B** safe posting limits + auto-brake · **J** one queue +
account counter (Posting page cards, /accounts) · **I** Studio → post · **D** clip budget · **K** less
memory/disk · **E** look rotation + compilations · **F** Creator Playbook · **G** body / speaker
framing + Studio Auto-frame · **H** viral signatures · **A** 3 worker lanes + supervisor · **C** channel
picking · **L** logo campaigns · automation A1 A2 A4 A6 A7 · Drive folders / Kick / X / TikTok / IG links.
Data was reset (clips, videos, campaigns gone; logins, accounts, settings kept). The channel is now
5/day · 120 min · Tier 1, and the accounts are 9 days old → warming (2/day, 4 h apart) until 14 days.

**Still open:** real campaign run (make clips → post → submit) · A3 / campaign verdicts (need real
submissions) · A8 X (needs an X account) · A9 (discuss) · Studio per-box Track keyframes · GPU pose /
facial-expression models · clipping split into download/transcribe/think/render stages · NVDEC ·
music campaigns' in-app sound · Kick channel VOD listing · Hinglish in Latin letters · gameplay crop
that follows the action · before going public: scrub personal paths + pick a licence.

### ▶ Status + what's left (updated 2026-11-21 evening)
Running: API (dashboard + Telegram bot) + worker (jobs, hourly Campaign Scout, posting queue, tracker,
daily summary). Posting is in **dry run**.

**Built overnight 2026-11-21** (all tested: 155 pytest tests, live checks noted):
- 6h Tracker + Stats page + daily Telegram summary + earnings/payouts + Learning Loop (our best/worst
  hooks by real views go into the moment prompt) — `services/tracker/`, `api/routes/stats.py`, `/stats`
- Telegram mini dashboard: /status /review /posts /campaigns /creators /live /earnings /summary /pause
  /resume /help (+ "/" menu); pause flag + worker/live heartbeats (`core/control.py`); dashboard Pause all
- Self-healing browser scripts (`browser/healing.py`) — tested end-to-end with Brave + real Claude
- Kick chat on Centrifugo (`live/kick_chat.py`) — tested live: 126 messages in 40 s
- Twitch Helix + Kick public API live checks (`live/official_api.py`) — need the user's dev apps
- Caption Part B "who is speaking" (`transcribe/speakers.py`, pyannote) — needs HF token + extra
- Long YouTube VODs (≥ 60 min) download ≤ 1080p
- README rewritten + docs/ (setup, architecture, usage, posting-and-tracking, live, troubleshooting)

**Built 2026-11-21 (day)**: 12-hour clock everywhere · Settings page + Telegram /settings · creator
found from a pasted link's channel · live alerts for creators of JOINED campaigns + creators clipped
before (per-creator on/off: Telegram /alerts, creator page) with 🔴 Record (one stream, starts the
live recorder) · clip any link from Telegram (send a link / `/clip <link> [n]`) · Gemini Ask on for
every YouTube video · pyannote 4 (community-1) speaker split — tried on clip #136, not good enough →
captions for ALL speakers again (voice prints parked) · versioned clip URLs (re-render shows) ·
Campaign Scout: Content Rewards' own JSON (exact pay/budget/spent/pool/clippers/platforms/launch/
description/picture, 121 campaigns, was 74), clipper counts, crowding in the fit score, sorting
(dashboard menu + Telegram buttons), rules reader lists "blockers" (rules SamClips can't do → ⛔, ×0.7).

**Accounts (2026-11-21)**: Content Rewards has @clippedinvix YouTube + Instagram (Business) + TikTok
connected, Whop connected. SamClips channel `clipped-in-vice`: YouTube + Instagram (warming), TikTok
(paused until 6e is built; TikTok must be logged into the clipped-in-vice bot browser).

**Agreed plan (2026-11-21 evening)**
1. ✅ 6e TikTok web upload built + dry run passed (2026-11-21); TikTok account set to warming.
2. Posting STAYS in dry run until the user says so. Then: first upload all approved clips that were never
   posted — EXCEPT IShowSpeed clips (wait until the accounts are warmed up).
3. User joins a campaign from Telegram, tells us BEFORE tapping "Make clips" → we inspect its submit
   form and finish 6g Content Rewards auto-submit. Then other things.

**Waiting on the user**
2. Join a campaign (Telegram /campaigns → Rules → Join), say so before "Make clips".
3. Vyro / Promote.fun / Clipster accounts + payouts (Nepal).
4. Check NAO / Tokyo Girl pictures. Optional: Twitch + Kick developer apps.

**Update 2026-11-22**: dry run OFF, auto-approve ≥ 90 on, Claude → Codex backup, campaign rules
enforced in code (exact caption, tags, hashtag policy, title tags, label vs text disclosure, per-day
limit, submit deadline), Record-from-alert links the stream to its campaign. Content Rewards auto-submit
rebuilt on the REAL form (dry run passes on 3 joined campaigns: Dylan Page, AsianJeff, BenDaDonnn x
Puffco). The site's platform list wins over the rules doc (Lacy = X only → un-joined in the app).
Next: first real "Make clips" → post → submit.

**To build next**
- **Studio** — a manual 9:16 editor inside SamClips with every YIZERGE feature, then bundle the
  whole app as a desktop app. See "Studio — manual editor" below (user 2026-11-29: build first,
  user tests, then asks for changes).
- Three-lane worker queue so live/campaign/Telegram clipping can proceed while approved clips
  post and submit; see "Concurrent clipping and posting" below. Live recording already runs
  separately, but the current shared worker serializes clipping, posting, and scans.
- X (Twitter) posting — A8 below (user links an X account first).
- Campaign "reference materials": read Google Drive folders / Notion / PDF rules and the campaign's
  "files" (unlocked after joining). ✅ 2026-11-22: every shared file / link is listed and the ones
  SamClips can't use are sent to the user ("📎 Files & links to check yourself", scout/resources.py).
- Reference-clip agent — see A9 below (to discuss with the user first).
- Footage links: ✅ 2026-11-29 Google Drive FOLDERS (every video queued on its own, campaign footage
  packs too), Kick VODs, X / TikTok / Instagram post links (yt-dlp). Still not: listing a Kick
  CHANNEL's newest VODs (its API needs a browser-like client; not done on purpose).
- More automation A1–A7 (see "More automation" below): start on boot, new upload alerts, campaign
  results + earnings, budget guard, auto-approve, repost winners, upkeep.
- Read campaign verdicts (approved / rejected per submission) from the clipping sites into the tracker
  (needs a joined campaign with submissions to see the page).
- Caption Part B steps 5–7: facecam lip check, `all_styled` policy, speaker tags in Claude's transcript.
- Voice print per creator (instead of "most talking time = streamer").
- Before going public: scrub personal paths / names from PLAN.md + the dashboard greeting; choose a licence.

### Concurrent clipping and posting (planned 2026-11-22; not built)

**Goal:** accept a live stream, a campaign video source, and a Telegram link (including one with
no campaign) at the same time while approved posts and their submissions continue. Accepting
multiple clip requests means they can queue together; the single clipping lane processes one
video at a time to fit the 6 GB GPU. The live recorder remains its own process and can capture
streams while the workers run. Today one worker handles clipping, posting, and campaign work,
so a long transcript or render can delay a post or a fresh live cut.

| Lane (one worker process each) | Jobs | Main resources |
|---|---|---|
| Posting | Upload, find post URL, submit, delete everywhere | Channel browser; hub browser briefly for submissions |
| Clipping | Live cuts, campaign videos, Telegram links, renders and re-renders | GPU, CPU, disk, AI |
| Background | Campaign scan, rules, join/leave, view and earnings tracking | Hub browser, AI |

**Queue policy:** start/restart all three lanes together (plus the live recorder when enabled).
Within clipping, take fresh live cuts first, then user-requested Telegram links, then other
campaign/long videos. Within posting, respect each post's due time and submission deadline
first; among otherwise eligible posts prefer earning campaign clips, then fresh live clips,
then other non-campaign clips. Never bypass per-account pacing, warming, platform caps,
campaign limits, approval, or posting windows. A campaign clip follows its brief and is
submitted; a non-campaign clip is posted without a campaign submission. Posting must be able
to progress during clipping and scans. A submission already started must finish even if the
user pauses new work.

**Build and verify:**
1. Make job claims atomic in SQLite so two workers cannot take the same job. Store lane,
   worker identity, claim time and heartbeat/lease; on restart, recover only expired claims
   from dead workers, preserving attempts and idempotency for external actions.
2. Route existing job types to lanes, keep one transcript/render job active on the GPU, and
   give each browser profile a shared lock across lanes. A submit has deadline priority on
   the hub browser; scans, rules, and join/leave jobs wait and retry when it is busy.
3. Apply the global pause to new jobs in all lanes and to new recordings. Preserve the
   existing rule that an in-flight post finishes its required submission. Resume queued work
   without duplicate posts or submissions.
4. Gate Whisper and browser launches on available RAM; postpone non-urgent jobs and send one
   Telegram alert if low memory persists. Keep the Codex backup for AI limits, including
   mid-job failures; rate-limit concurrent AI calls across lanes.
5. Recognize a later VOD of a recorded stream by creator and stream time, warn about overlap,
   and skip already clipped moment ranges. Keep the Uniqueness Ledger as the final post guard.
6. Show per-lane heartbeat, current job and backlog in `/status` and the dashboard. Telegram
   "clips queued" counts only videos ahead in the clipping lane. Alert when the posting
   backlog exceeds roughly one day of eligible capacity.
7. Test concurrent live capture, campaign clipping, Telegram non-campaign clipping, posting
   and submitting; worker crashes/restarts; shared hub contention; pause/resume; memory and
   AI limits; duplicate VOD moments; and missed posting windows. Cut over by pausing new
   work, starting the three workers, checking their heartbeats, then resuming.

### Campaign types on our clipping sites (research 2026-11-29, from 359 scouted campaigns, before the reset)

| Type | Count (gambling hidden) | Pay (median / max per 1k views) | What you post | Fits SamClips? |
|---|---|---|---|---|
| **Clipping** | 140 (12) | $1.25 / $10 | Clips of ONE creator's streams / videos (often a hashtag + tag), CPM or a pool | ✅ core flow (auto clipper) |
| **Logo** | 45 (**31**) | $0.35 / $1.75 | ANY clips of a topic (e.g. any GTA 6 streamer) with the brand's logo in a fixed corner (e.g. bottom-right); some: Discord join, only US/UK/CA/AU views, cap per video | ✅✅ any footage works → huge supply; logo = Studio watermark (own logo image) |
| **Music** | 134 (0) | $1.0 / $2.0 | Edits over the official sound (sometimes from an exact second), TikTok + IG only, "official audio only" | 🟡 needs the song as TikTok/IG sound (in-app), not mixed in — browser poster would have to pick the sound |
| **UGC** | 34 (0) | $1.9 / $250 | Your own face / voice: scripts on camera, app demos, slideshows, reactions | ❌ needs a real person (some allow clipping their provided footage) |
| **Other** | 6 (0) | $1.9 / $3 | Edits of supplied footage + a link / #Ad (e.g. pack openings) | 🟡 case by case |

Sites: Clipster 151 (mostly music: 103), Content Rewards 146 (mostly clipping: 86), Clipstake 34
(mostly logo, mostly gambling), Promote.fun 21, Vyro 7. Most logo campaigns are gambling brands
(hidden by our rules); the non-gambling ones (e.g. "GTA Clipper Logo", "Clipup Logo", "LuxDrop
Logo") pay less per view but accept ANY streamer's clips of the topic.

**Plan L — logo campaigns (user likes them):** ✅ built 2026-11-29 — brief reads `logo` {url, corner,
size_pct} + `max_views_per_video` + `countries`; `scout/logo.py` fetches the file (Drive links too);
`render/logo.py` burns it in and checks a frame (template match) — no logo = the clip fails, never
posts bare; applied to renders, re-renders, compilations and Studio posts; "For campaign" picker in
Make clips (any footage); earnings stop at the per-video cap. Not yet: geo share of views (the
platforms' country split isn't read).
- Campaign Scout reads the logo file + required corner / size from the brief (Drive links) and
  stores it as the campaign's "logo overlay".
- Clips made for a logo campaign get that logo burned in (Studio watermark-image code), in the
  required corner, sized as the brief says; check frame proves it before posting.
- Footage: any matching stream / VOD of the topic (live watchlist + Viral Indexer finds), not one
  creator → many more clips, but still under the posting limits (B) and the clip budget (D).
- One clip can't carry two logos; one clip = one logo campaign (Uniqueness Ledger).
- Studio: "Logo campaign" picker in the Post panel (I) adds the logo for you.
- Respect geo / per-video caps from the brief (tracker stops counting past the cap).

### Scaling safely: many campaigns at once, posting limits, more accounts (planned 2026-11-29 · ⬜)

**Why (user, 2026-11-29):** clip several campaigns at the same time; Instagram banned the account
and TikTok shadow-banned it after too many posts in one day; YouTube has a daily upload cap.
Found in the data: channel `clipped-in-vice` was at **500 posts/account/day, 10 min apart,
audience "always"** (was 6/day, 90 min). That pace is what triggered the bans.

**A. Run many campaigns at once — sized for this laptop** (RTX 4050 **6 GB**, 16 GB RAM).
✅ part built 2026-11-29 — `core/lanes.py`: `samclips worker` = a supervisor running 3 lane
processes (clipping · posting · background), restarted with back-off when one crashes (Telegram
🔁), lanes exit when the supervisor is gone; atomic job claims; fair turns between campaigns /
creators in the clipping lane; periodic checks in the background lane only; `worker_mode=single`
keeps the old worker. Smoke-tested on this PC. Not yet: splitting clipping itself into
download ×3 / transcribe ×1 / think ×2 / render ×2 stages (needs process_source cut into stage jobs).
The work is split into stages; each stage has its own lane and its own limit, so campaign A can
render while B transcribes and C downloads. This replaces the single worker (extends the
"three-lane queue" above):

| Lane | Work | At once | Why that number |
|---|---|---|---|
| Download | yt-dlp, recordings → sources | 3 | network only |
| Transcribe | Whisper (+ voice alignment) | **1** | Whisper uses ~3 GB of the 6 GB VRAM |
| Think | Claude / Codex moment picking, rules | 2 | API limits, not the laptop |
| Render | ffmpeg filters (CPU) + NVENC encode | **2** | CPU-heavy filters; the 4050 runs several NVENC sessions; 2 keeps RAM < ~10 GB |
| Post | one bot browser per account, uploads + submits | 1 per account, max 2 browsers | RAM (Brave ≈ 1 GB each), PLAN 4.2 |
| Background | scans, tracking, earnings | 1 | light |

- **Fair between campaigns:** clipping takes jobs round-robin per campaign (fresh live cuts and
  campaigns with the nearest deadline first), so one big VOD never blocks the others.
- **Guards:** RAM / VRAM checked before Whisper or a render starts (wait, don't crash); Studio
  exports count as a render; pause stops new work in every lane.
- Expected: roughly 2–3× more clips per hour than one worker, without overheating the GPU.

**B. Posting limits that keep accounts alive** (our own safe numbers — the platforms don't
publish theirs): ✅ built 2026-11-29 — `posting/limits.py` (tiers by account age, hard ceiling,
auto-brake on block errors + shadow-ban reach check after each tracker run, weekly +1), used by
the scheduler; "always" audience removed; `clipped-in-vice` set to 5/day · 120 min · Tier 1.

| Account age / state | Posts per account per day | Gap between posts |
|---|---|---|
| Warming (first 14 days) | 1–2 | ≥ 4 h |
| Normal | 3–5 | ≥ 2 h |
| Proven (30+ days, steady reach) | up to 8 | ≥ 90 min |

- Hard ceiling in code (e.g. 10/day, 60 min) — the settings can't go above it any more.
- Posting hours = the audience's waking hours only (no "always").
- **Auto-brake:** an action-block, "try again later", upload cap or a sudden drop to ~0 views
  (shadow-ban sign) → that account pauses 48 h, its limit is halved, one Telegram message.
  Limits rise again slowly (+1/week) only while reach stays healthy.
- YouTube daily cap: already detected (posts move 24 h later); keep it.
- Same clip never on two accounts of one platform (Uniqueness Ledger), captions/titles varied,
  campaign rules (per-day limits, required tags) still win.

**C. More connected accounts (channels) — done the honest way.** ✅ scheduler part built
2026-11-29 — `scheduler.pick_channel`: campaign pinned channels (campaign page "Post on") → niche
match → most free room today; one channel per clip; asks only when nothing fits. Creating the
accounts themselves is yours to do (rules below). Yes: more volume should come
from more accounts, not from pushing one account. Each **channel** = one real identity with its
own niche or creator (e.g. GTA clips, IShowSpeed clips, podcast clips), its own YouTube +
Instagram + TikTok accounts and its own bot browser. The scheduler spreads approved clips over
every account that still has room today; a campaign can be pinned to the channels that fit it.
Rules we keep: each account follows its platform's rules (Instagram allows up to 5 accounts per
login, YouTube several channels per Google account, TikTok several accounts); no fingerprint
spoofing / proxy farms; a banned account is appealed, never replaced to dodge the ban; the same
clip is not spread over several accounts.

**D. Clip budget (stop polluting the queue).** ✅ built 2026-11-29 — `posting/budget.py`
(capacity × 1.5 minus waiting stock, fair share per creator, typed counts kept, live cuts may
render 0, hourly expiry of 48 h-old Review clips / ended campaigns). Was: 1 clip per 6 min of video (2–25 per video)
+ up to 8/hour per live stream → 100–200 clips/day, but 3 accounts can safely post ~9–15/day.
- Daily budget = what all accounts can post today × 1.5; render only that many.
- Claude still finds every moment; only the best-scoring are rendered (min score, e.g. 80), the
  rest stay as saved moments (render later with one click).
- Unposted clips expire after ~48 h (stream clips go stale); campaign clips keep their deadline.
- Each campaign / creator gets a fair share of the budget; the queue posts best score first.

**E. Clearly edited automatic clips (TikTok "unoriginal content").** ✅ built 2026-11-29 —
look rotation (`auto_look_rotation`, studio/bridge.py; Clip.look saved), context-headline hook rule,
"best moments" compilations every N-th video (`services/compilation.py`, `compilation_every` 5).
Was: every automatic clip
is the same light edit (vertical crop + captions + 2.5 s hook box + silence cuts), and the look
comes only from the layered Style Template (default → niche → creator); Studio looks are off.
- Each channel gets 3–5 Studio looks (caption style, styled hook, card / PiP / emoji, watermark),
  rotated so no two clips in a row look the same (no zoom punches / synthetic SFX).
- Claude writes a context headline per clip (what's happening), not a generic hook.
- Sometimes a compilation (2–3 moments of one stream, joined with pieces).
- Captions / titles always varied. Campaign rules (exact caption, no edits) still win.

**F. Creator Playbook — what works for each creator, learned and used.** ✅ built 2026-11-29 —
`services/playbook.py` (length / look / hour / platform medians, approval + reject reasons, your
notes; weekly rebuild), fed to moment picking + look weights; creator page "Playbook" tab.
Not yet used for: clip budget order, posting hours per creator. Was: the pieces existed
separately: a creator style layer (`assets/templates/creator/ishowspeed.json`), the Viral
Indexer's playbook (from OTHER people's viral clips), reject reasons per creator (Creators page,
fed to Claude as "avoid similar"), and the learning loop (our best / worst hooks by views).
New: ONE playbook per creator, rebuilt weekly and shown / editable on the creator page:
- From our own posts: views per clip length, hook type, layout, look, posting hour, platform.
- From the Viral Indexer: what goes viral for that creator elsewhere.
- From Review: what you approve / reject and why.
- Used by: moment picking (what to look for), the clip budget (which creator's clips first),
  look rotation (looks that win get picked more, new ones still tried sometimes), scheduling
  (best hours / platform for that creator). New creators start from their niche's playbook.

**G. Better tracking (face → body → speaker).** ✅ part built 2026-11-29 — body fallback
(`vision/bodies.py`, OpenCV HOG, no download) instead of fit_blur; active speaker with 3+ people
(mouth-area motion while words are spoken, 1.5 s hold); shared camera-operator smoothing
(`_smooth`); Studio "Auto-frame" button (`studio/autoframe.py`). Not yet: per-box "Track" with
editable keyframes on the Studio timeline; a GPU pose model (HOG is CPU + upright people only).
Needs a check on real footage (videos were reset). Was: (`services/vision/`): frames sampled 3×/s,
YuNet face detection, camera-cut detection; per shot: one face → smooth face-follow window, two
faces → stacked, facecam → cam on top + gameplay, nobody → full picture on blur. Studio crop boxes
are fixed (no tracking).
- Body / person tracking (small person + pose model on the GPU, run in the Whisper lane so it
  never fights Whisper for the 6 GB): keeps following someone whose face is turned away, small or
  far (IRL streams, walking, sport) instead of falling back to the blurred full picture.
- Active speaker: with 3+ people, frame whoever is talking (mouth movement + the voice-split we
  already have), with smooth switches and a minimum hold time so it doesn't flicker.
- Camera-operator motion: hold still inside a dead zone, then ease to the new spot (no constant
  sliding, no jitter).
- Studio: "Auto-frame" button (places each crop box on a detected person / face) and "Track"
  per crop box (the box follows that person through the selected part; keyframes shown on the
  timeline, editable by dragging).

**H. Why a clip went viral — per creator, from clips you hand in.** ✅ built 2026-11-29 —
`services/viral.py` (link / upload → loudness jump, screaming, silence before, movement, face size,
peak words + timing → Creator.viral_signature, in the playbook prompt), `vision/motion.py`
("BIG MOVEMENT" transcript tags for creators whose signature has movement), creator page →
Playbook → Viral examples. Not measured yet: facial expression (needs a model). Was: the Viral Indexer only
measures STYLE (length, cuts, words/s, captions, layout, hook words) of Shorts it collects itself.
New: on a creator's page → "Viral examples" you add clips by hand (upload or paste links); each is
analysed for the MOMENT signals, second by second:
- Face: expression (shocked, laughing, angry, crying), how big / close the face is.
- Body: movement energy (jumping, running, falling, throwing hands up) from the pose model (G).
- Voice: loudness jumps, screaming / shouting, pitch, laughter, sudden silence.
- Words: what is said right before / at the peak (keywords, a question, a reveal).
- Chat (lives / VODs with chat): spikes and the words people spam.
- Timing: how long the build-up is before the peak, where the peak sits in the clip.
Result: that creator's "viral signature" (e.g. IShowSpeed: jump + scream + shocked face, peak at
~3 s, short build-up). It goes into the Creator Playbook (F) and into moment picking: new footage
is scanned for the same signals, so Claude sees "jump + scream + shocked face at 12:03" instead of
only the transcript. Scores of picked moments learn from which ones then do well (F).

**I. Studio → post, the same flow as automatic clips.** ✅ built 2026-11-29 — `studio/post.py`,
Post panel under a finished export (Export dialog), `/api/studio/post-options|…/post|…/post/suggest`.
In the Studio editor a "Post" panel:
- Creator: pick one, or add a new creator right there (same Creator records as everywhere).
- Campaign (optional): its rules are applied (exact caption, tags, per-day limit, deadline).
- Accounts: the channel(s) / platforms to post on (default: the channel that fits the creator).
- Caption, title, hashtags: AI suggestion from the clip, editable.
- "Add to queue" → the export becomes a normal Clip + Posts: same scheduler, same limits, same
  campaign submit, same tracking and Creator Playbook learning. Optional "send to Review first".

**J. One shared queue and a live counter per account (AI + manual in sync).** ✅ built 2026-11-29 —
`posting/accounts.py` (Post.origin, shared counter, "full today" message with deadline check),
/api/accounts, account cards on the Posting page, Telegram /accounts.
- Every post — automatic or from Studio — goes through the ONE scheduler and is tagged with
  where it came from (AI / Studio / Telegram link / live).
- Per account, one counter for today: posted + scheduled, split AI / manual, against its limit
  (from B). Both flows read and write the same counter, so they can never overbook an account.
- Day already full → the clip takes the next free slot (e.g. tomorrow 10:30) and you get a
  message: "TikTok @x is full today (3/3) — scheduled for tomorrow 10:30". Campaign deadlines are
  checked: if the next free slot is past the deadline you're told (pick another account / skip).
  No "post now anyway" above the hard cap.
- Accounts page (dashboard + Telegram /accounts): per account status (warming / active / braked /
  blocked / logged out), today X / Y used (AI n · manual m), next free slot, last post + link,
  health (recent views vs normal, last block), and the queue for the next days.

**K. Use less memory (16 GB RAM, 6 GB VRAM).** ✅ part built 2026-11-29 — Whisper unloads after
`whisper_idle_unload_min` (5) idle min; `services/upkeep.py` frees finished videos' files after
`source_keep_days` (3, transcript kept) and old Studio preview copies (`studio_proxy_keep_days`);
all three on the Settings page. Not done: NVDEC decoding (risky for the render filters — test on
its own first), low-memory mode (comes with the lanes, A).
- Whisper: today the model stays loaded in the worker forever → unload it after ~5 idle minutes;
  load the speaker / pose / expression models only while needed, one at a time (GPU lane).
- Whisper size: keep large-v3-turbo in int8 for quality; a distil / smaller model as a setting for
  long-VOD sweeps when the GPU is busy.
- Video decoding on the GPU (NVDEC) for renders and analysis: less CPU and RAM per render.
- Renders: shrink the picture before splitting it into tiles / blur copies (fewer full-size frames
  in memory); one working copy per render, deleted right after (already).
- Bot browsers: at most 2 open, closed after each task (already), images / extras off where the
  site still works, one shared browser per channel instead of one per platform where possible.
- Analysis at 3 frames/s on small frames (already); live recorder keeps only rolling segments.
- Disk (not RAM, but fills up): delete sources once their clips are done (keep the transcript),
  old Studio work / preview files, rejected clips after 7 days, smooth-scrub copies of old projects.
- Desktop app: API inside the app (one process less, done); a "low-memory mode" setting that
  lowers parallel renders / browsers when RAM is tight (ties into the lanes in A).

**Build order:** B (safe limits + auto-brake) → J (one queue + account counter, the base for
everything else) → I (Studio → post) → D (clip budget) → K (memory) → E + F (looks, playbooks) →
G (tracking) → H (viral signatures) → A (lanes) → C (multi-channel scheduler + accounts page
extras).

### Studio — manual editor (planned 2026-11-29 · ✅ v1 built 2026-11-29, waiting for the user's test)

**Status v1:** features 1–16 built (backend `services/studio/` + `api/routes/studio.py`, 20 tests in
`tests/test_studio.py` incl. a real export; editor `web/src/pages/Studio*.tsx` +
`web/src/components/studio/`; "Edit in Studio" button on Review clips). Tested in Chrome on an
11-hour GTA stream: crop boxes, split, live captions from the SamClips transcript, headline tags,
post-card template, 60 s export in ~15 s on NVENC. Not done yet: iOS emoji font in captions,
YIZERGE Pro's dual-camera B-roll slots, item 17 (reuse in the auto clipper), the desktop bundle.
Exports run in an API thread (one at a time) — move to the clipping lane with the three-lane queue.
New projects on videos > 3 min start with a 60 s selection.

**Status v2 (2026-11-29, waiting for the user's test) — everything above + YIZERGE 1.4 (paid) features,**
checked on yizerge.in/explore: layouts (split stacked / 16:9 top / 16:9 bottom / side by side /
cards, trio 16:9 + 2, quad 2×2, PiP circle / rounded / square with ring, gap, swap cameras),
B-roll (video or picture) in any slot, 66 caption styles (22 looks × 3 colours, gallery) and
6 new animations (bounce, karaoke, letters, box pop, slide up, fade in), style one word (colour /
bold / italic / box / size / emoji), 3D emoji (Microsoft Fluent 3D, MIT, downloaded on first use)
in headline / texts / cards / above captions + auto emoji, 19 templates (+ poll, story reply,
video reaction, hook text, chat, forum post) usable as whole frame or sticker, text track,
sound-effects track (8 generated sounds or own files), music auto level, brand kits, cut many
pieces (join or export separately), smooth-scrub 540p copy for big videos, AMD AMF / Intel
QuickSync encoders, 30 / 60 / source fps. Item 17 done: Settings → Captions "Auto-clip caption
style" + "Auto-clip Studio preset" put a Studio look on automatic clips (services/studio/bridge.py).
Desktop app done: `samclips desktop` (WebView2 window + tray, API in-process, worker hidden),
`samclips install-desktop [--startup] [--remove]` (Start Menu + Desktop shortcuts made 2026-11-29;
start-with-Windows NOT switched on). A one-file .exe installer (PyInstaller / Inno Setup) is not
built — only needed if SamClips is ever given to other people. 307 tests pass.

**Why:** the user wants to clip by hand too, like the YIZERGE app (1.2.10, installed on the laptop),
and wants every YIZERGE feature in SamClips. YIZERGE was studied with REA (morluto/rea): its UI text
and its Python engine's function names / strings (`export_pipeline`, `subtitles`, `headline`,
`assets_prep`, `outro_generator`). We learn WHAT it does and build our own — no YIZERGE code, icons
or template art is copied. YIZERGE has no AI (manual crop boxes, imported .srt); SamClips adds its
own Whisper captions on top.

**Where:** dashboard page `/studio` (project list) + `/studio/:id` (editor). Backend
`services/studio/` + `api/routes/studio.py`. Projects are JSON files in
`<data>/studio/<id>/project.json` (+ `media/` uploads, `exports/` finished videos) — like
YIZERGE's `.yizerge` files. One plan function computes the geometry for BOTH the live preview and
the export, and the overlays (cards, headline, watermark) are rendered by the SAME Pillow code for
preview and export → what you see is what you get.

**Features (all from YIZERGE unless marked ★ = SamClips extra):**
1. Projects: new / open / save / save as / recent list / delete / missing-file "locate", import
   settings from the last project (everything / styling only / music only / start from scratch),
   style presets (save + apply), reset all / reset crop boxes.
2. Open video: upload a file, a local file path, ★ any downloaded source video, ★ "Edit in Studio"
   from a Review clip (same moment, same captions).
3. Timeline: scrub, play/pause, frame step (Shift = 5 frames), in/out points, clear, loop the
   in/out range, zoom/fit, tracks shown (video, captions, headline, music, outro).
4. Framing: aspect ratio 9:16 / 1:1 / 4:5 / 16:9 / 4:3; layouts Solo (1 crop box), Split (2 boxes,
   adjustable split line), Trio (3 boxes), Centered (whole frame on a backdrop); crop boxes dragged
   and resized on the source video; scale + X/Y position for Centered.
5. Backdrop behind Centered/padded video: blur (subtle / medium / heavy / custom), solid colour,
   gradient (vertical / horizontal / diagonal / radial + presets), own image (blur + dim), black bars.
6. Frame & corners: rounded corners (0–60 px), padding (0–64 px), outer margin colour.
7. Playback speed 1.0× – 2.0×.
8. Headline (hook) overlay: rich text tags `[c=#hex]` `[b]` `[s=125]` `[f=Font]` per word,
   font / size / colour, casing (as-is / UPPER / lower / Title / camel / Sentence), box style
   full / fitted / per line / none, box colour + opacity + radius + padding, position presets
   (top / centre / bottom / custom %), alignment, show from–to; warning when headline and captions
   overlap.
9. Captions: ★ automatic from Whisper (or import .srt, or none); font (bundled Google fonts),
   size, text colour, highlight colour, casing, letter spacing; stroke (colour / width),
   drop shadow (x / y / blur / colour / opacity), glow (colour / intensity); banner behind text
   (full / fitted / per line / none, colour, opacity); position presets; animations: pop-in word,
   pop-in full line, one word at a time, word-by-word build-up, active-word highlight, static line.
10. Whole-video templates (our own designs): post card (light / dark: avatar, name, handle,
    verified tick, post text), comment reply card, podcast show bar, breaking-news bar,
    quote card, terminal, creator-insight card, phone notification. Click = framing + text +
    caption position set for you.
11. Watermark: handle with a platform badge (YouTube, TikTok, Instagram, X, Twitch, Kick, Discord,
    …; drawn by us, not official logo files), or own image; size, opacity, position + corner snap;
    second watermark (hashtag).
12. Music: own track, volume, loops when shorter, ★ ducks under speech; optional volume rise into
    the outro (OFF by default — no synthetic effects, see feedback).
13. Outro: own video / image, or an animated template outro (picture + "Follow for more" text,
    colours, duration, animation time).
14. Export: resolution 720p / 1080p / 1440p / 4K / match source, encoder auto / NVENC / CPU,
    folder + file name, progress bar, cancel, open file / show in folder, quick export (Ctrl+M).
15. Keyboard shortcuts sheet (Space, I / O, Alt+X, ← / →, Shift+L, Ctrl+S, Ctrl+M, Ctrl+Z / Y).
16. Undo / redo.
17. ★ Use the same new caption animations / backdrops / cards in the automatic clipper's Style
    Templates (later step, after the user has tested Studio).

**Build order:** backend models + plan + overlays + captions + export (tested with a generated
test video) → API → editor page → user tests → changes.

**Last step — bundle as a desktop app:** one Windows installer that starts the API + worker
in the background and opens the dashboard in its own window (pywebview, like YIZERGE, or Tauri),
with FFmpeg included, a tray icon, start-on-boot (A1). Decide pywebview vs Tauri when we get there;
blockers from the "sell it later" notes (FFmpeg GPL build, size, NVIDIA need) apply only if it is
ever sold.


| Phase | Deliverable | Done when |
|---|---|---|
| **1. Clip Factory** ✅ built 2026-11-19 (tested: 14-min TED talk → 2 clips; transcribe 26s on GPU, Claude 11s, render ~7s/clip) | Backend skeleton, DB, job queue, Claude client; Ingest (YouTube/Drive/direct); Whisper; Moment Finder; Renderer (9:16, face crop, captions, silence cut); basic Review page | Paste a YouTube link → 5–10 captioned 9:16 clips appear in Review |
| **2a. Smart Cropping + Layouts** ✅ built + tested 2026-11-19 (TED: track + fit_blur per shot; GTA stream: facecam bottom-left found via Claude, split layout; edited Hinglish video: per-shot switching between split / face_track / fit_blur; language fix `--lang`) | YuNet face detector, per-shot analysis (PySceneDetect), smooth face tracking, auto layout per shot: `face_track`, `dual` (2 speakers stacked), `facecam_split` (facecam top + gameplay bottom), `fit_blur` (no face → full frame on blurred bg); facecam auto-detect (static face + persistent border edges, Claude vision fallback) cached per channel; 1440p downloads; captions on the seam | TED: faces tracked + slides shown fully; GTA facecam stream: cam on top, gameplay below |
| **2. Viral Index + Styles** | Indexer, style fingerprints, template generation + layering, beat-sync engine, HyperFrames captions, manual "reference clip → template" | Speed + GTA templates generated and applied to new clips |
| **3a. Dashboard UI** ✅ built 2026-11-19, redesigned 2026-11-21 (see §7) | `web/`: Vite + React + TS, Tailwind v4, **shadcn/ui** (radix-nova) + shadcn charts (Recharts), TanStack Query, React Router; served by FastAPI from `web/dist`. Pages: Overview (hero number + stat tiles, clips/day + Claude calls/day column charts, layout screen-time segmented bar — dataviz-validated palette, tooltips, table twins, dark mode), Review (thumbnails, approve/reject-with-reason/re-render/copy caption), Videos (add link dialog with lang/niche/creator), Jobs, Styles. JSON API in `api/routes/dashboard.py` | Done |
| **3. Review + Tracker** (rest) | Full Review UI, Telegram bot (alerts + approve buttons), Channels/accounts, social stats tracking, snapshots, Stats page | Posted clips (posted manually) are tracked per account |
| **4. Campaign Scout** ✅ scout built + tested 2026-11-20 (5 sites in the `hub` bot browser: Content Rewards 71, Clipster 140, Clipstake 34, Promote.fun 20, Vyro 7 campaigns; Claude reads the cards, our code scores 0–100 by niche fit / type / pay after fee / budget left / freshness; 47 gambling hidden; Telegram alert for new ones ≥ 60 as picture cards; every hour (was 3 h, changed 2026-11-21); dashboard Campaigns page; card pictures for all 5 sites saved locally (scout/pictures.py — Vyro/Promote.fun/Clipstake read per card link = real campaign URLs, Clipster pictures matched by title); brief reading + Join built (6b)). Still todo: earnings (6h) | SC-Hub profile, Content Rewards + Clipster adapters, brief parsing, scoring, alerts, submission/balance tracking | Ranked campaign list + Telegram alerts + earnings view |
| **5. Live Recorder** ✅ built 2026-11-20 (see "Phase 5 details") | Watchlist, multi-stream recording, chat capture, spike detection → clips; chat replay tags for VODs; dashboard Live page | A live stream produces clips in Review automatically |
| **6. Poster + Learning** | YouTube API upload, TikTok/IG Playwright posting, auto-submit <30 min, scheduler, Uniqueness Ledger enforcement, self-healing scripts, learning loop | Approve → posted on all apps → submitted → tracked → scores update |
| 7. Later (optional) | **Remote dashboard via Hostinger VPS (WireGuard + Caddy + heartbeat watchdog) — only if needed**, more clipping adapters, Tauri desktop wrapper, more ideas | Decided after Phase 6 |

---

### Clip count & long streams (built 2026-11-19)
- Auto count when no number is typed: 1 clip per 6 min of video, min 2, max 25 (settings
  `CLIPS_EVERY_MIN/MIN/MAX`); a typed number always wins.
- Quality cutoff: moments scored < 65 (`MIN_CLIP_SCORE`) are never rendered (if none pass, the single best is).
- Round 1: Claude proposes candidates in EVERY ~hour chunk (≈1 per 4 min) — long streams searched fully.
- Round 2 "judge" (`CLAUDE_JUDGE_MODEL`, default opus): all candidates of the video ranked together on
  one scale, near-duplicates dropped, playbook applied.
- All candidates are saved as moments; only the top ones get clips → "render more" later (UI: todo).
- Why: per-clip payout caps ($200–500) mean money = many solid clips across campaigns/platforms, and
  posting is limited (~3–6 posts/account/day, Vyro 5/campaign/day) → ~25 rendered per stream is plenty.
- Next for 6–10 h lives: chat-replay spikes as a signal (Phase 5), audio-first download (fetch only
  the needed video parts).

### Phase 5 details (built 2026-11-20)
| Piece | How | Status |
|---|---|---|
| Twitch live chat | anonymous IRC (justinfan), read-only | ✅ tested (Kai Cenat ~15 msg/5 s) |
| YouTube live chat | yt-dlp follows `live_chat` live, file tailed | ✅ tested (~2 msg/s) — chat-downloader 0.2.8 is broken |
| YouTube chat replay (VODs) | yt-dlp `live_chat` subtitle → CHAT EXPLODED tags in the transcript + judge | ⚠️ code ready, but as of 2026-11-20 YouTube hides VOD chat replays from yt-dlp (tested Speed, Ludwig, NASA, SpaceX: none; web client needs a PO token). Falls back gracefully. Our own live recordings always have chat. |
| Kick chat | Kick moved Pusher → Centrifugo on 2026-10-13 → guest token + Centrifugo websocket (`live/kick_chat.py`) | ✅ 2026-11-21 (126 msgs / 40 s live) |
| Twitch recording | Streamlink → ffmpeg segments (Streamlink skips ad breaks; plain HLS recorded "Commercial break in progress") | ✅ |
| YouTube recording | ffmpeg, separate video + audio HLS (YouTube live no longer offers muxed formats) | ✅ |
| Timeline | segments anchored on file last-write time → stays right across skipped ads/reconnect gaps | ✅ unit-tested |
| Spike detector | 5 s bins, hype words ×1.5, ≥3× median of previous 10 min, merge within 10 s, score = ratio × log(msgs) × (1+hype) | ✅ unit-tested |
| Spike → clip | cut −45 s/+12 s (chat lags) → Source + chat slice → process_source (Claude sees CHAT EXPLODED tags) | ✅ |
| Guards | max parallel recordings, min free disk, min spike score, max clips/hour/stream | ✅ |
| Full VOD after stream | `samclips live to-source <session>` joins pieces + chat → long-video flow | ✅ tested: 30-min Jynxzi recording, 4,744 chat msgs → 3 spikes → 2 clips (42 s, 32 s) + 3 candidates |
| Live test 1 (old code) | 3 Twitch streams × 30 min: 14.7k chat msgs, 14 spikes, 13 jobs; clips 8–25 s, one scored 55; 5.8 GB raw | found: short clips, weak clip, no-moment retries, disk use |
| Live test 2 (fixes) | 3 streams × 15 min, 1-min pieces, 3-min buffer: 9 clips 19–48 s, scores 78–92; rolling buffer deleting pieces every scan; facecam reused per channel; <1 MB left per session after end | ✅ |
| Rolling buffer | keep last `LIVE_BUFFER_MIN` (30) min of raw pieces while recording unless `LIVE_KEEP_RECORDINGS=true`; emergency stop below half the min free disk | ✅ |
| Discovery | ✅ 2026-11-20: YouTube live search "gta 6" every 30 min → creators with an open campaign we don't record → Telegram [🔴 Record]; Live page "Live now" card; `samclips live discover`. Twitch needs the official Twitch API (user registers a free dev app) — using Twitch's website keys was refused as unauthorized | ✅ (YouTube) |
| Still open | Kick chat (Centrifugo), multi-detector live (Phase 5b), discovery ("who's live in GTA 6"), Twitch VOD chat replay, auto-delete old recordings by age | todo |

### Phase 5b — Multi-detector live (built + tested 2026-11-20 on Speed's YouTube GTA 6 live)
Problem: on live, only CHAT spikes started a clip. Moments chat doesn't react to (a funny line, a story
payoff, a scream while chat is slow, YouTube's capped "Top chat") were missed.

```
                 ┌─ 1. Chat spikes        (built)                 instant
recording ──────►├─ 2. Audio spikes       (new, cheap, no Claude) ~1 min delay
 (rolling 30 min)└─ 3. Claude sweep       (new, smart)            ~10 min delay
                          │
                          ▼
     merge overlapping windows → cut → normal clip pipeline (score ≥ 65 gate, max clips/hour)
```

| Step | What | Status |
|---|---|---|
| 1. Audio spikes | every scan, measure loudness of new recording pieces; trigger on SUSTAINED scream/laugh vs the last 10 min of that stream (re-uses the VOD "Hype" energy code). Calibrated: ≥ 60 % of a 10-s window in the loudest 10 % of the previous 10 min, after 3 min of history → on Speed's GTA 6 VOD it fires ONLY on the tiger scream (the best clip, score 92); 2–10 per hour on live streams | ✅ |
| 2. Claude sweep | every `LIVE_SWEEP_MIN` (10) min: cut the newest 10 min (+1 min overlap) → normal process_source flow (Whisper + Claude + judge) with the chat slice → finds funny lines / setups + payoffs / stories. Tested: first sweep found a new clip (airport wine heist, 74) and dropped a moment a spike had already clipped | ✅ |
| 3. Merge + source | a window already cut (any detector) is not cut again; each clip records which detector found it (chat / audio / sweep) → shown as a badge in Review. Also: picks are compared in STREAM time across all cuts of the session (two spikes 50 s apart had produced the same clip twice) | ✅ |
| 4. Replay test | `samclips live replay <session>`: detectors on a saved recording vs Claude's full-video picks (`live to-source`). Result on 3 Twitch recordings (Kai/Speed/Jynxzi, 8 good moments): chat alone 5/8 (Speed 0/2), audio alone 4/8 (Speed 2/2), **chat + audio 8/8**; 12 of 29 cuts held a good moment → thresholds kept (lower = only more weak cuts) | ✅ |
| 5. End-of-stream pass | optional: full VOD pass over the whole stream after it ends (needs `LIVE_KEEP_RECORDINGS` or the VOD) | partly (`live to-source`) |
| Crash safety | watcher closes sessions left "recording"; worker re-queues jobs left "running" (laptop crash, killed process) | ✅ |
| YouTube chat cap | YouTube sends only a ~5 msg/s "Top chat" sample → extra trigger: hype MESSAGES ≥ 3× normal (needs 2 min history; "bro" no longer a hype word) | ✅ |
| 6. Visual signals | gameplay events (explosions, crashes, police) from scene change/motion; big facecam reactions | later |

Claude budget: sweep ≈ 6 calls/hour/stream (+ judge) → fine for 1–2 streams on Pro; with 3 streams,
sweep every 15 min.

### Idea — YouTube "Ask" (Gemini) as a second opinion for uploaded videos (planned 2026-11-20)
Seen on TikTok ("Clipper Destination"): YouTube's built-in **Ask about this video** (Gemini) can be given
a prompt like *"Find the 10 moments most likely to go viral as a 30–60 s short; start–end timestamp,
one-line reason (funny / shocking / emotional / big reaction), 5-word hook, strongest first"* and
returns a ranked timestamp list. Gemini watches the **video frames**, which our transcript + audio flow
can't fully see (e.g. a plane crash or an alligator with nobody talking).

Decision (user, 2026-11-20): use the YouTube **Ask** button itself via Playwright (no separate
Gemini API). Does NOT replace our flow; adds candidates.

```
VOD link added (YouTube)
   ├─► normal flow (transcript + audio + chat) ───────────────────┐
   └─► gemini_ask job (Playwright, SamClips Brave profile)         │
         1. open the video, let it load + play a few seconds       │
         2. click "Ask", wait                                       │
         3. type the prompt at typing speed, send                   │
         4. wait until the answer stops growing, copy the text      │
         5. close the tab                                           │
              ▼                                                     │
        Claude turns the text into JSON (start, end, type,          │
        reason, hook) — checked against video length                │
              ▼                                                     ▼
          "GEMINI PICK" candidates ─────────► Claude judge ranks everything → render
```

| Piece | How |
|---|---|
| Browser | Playwright `launch_persistent_context` on a dedicated **SamClips Brave profile** (user logs in to YouTube once; the everyday Brave profile can't be shared while Brave is open — profile lock). Same browser layer as Phase 6 posting. |
| Human pace | random waits, human typing speed, video plays briefly first, ~1 min between videos. Normal automation only — no fingerprint/stealth tricks. |
| Limits | max ~10 videos/day (`GEMINI_ASK_PER_DAY`), one at a time, YouTube VODs only, opt-in per video or by default (setting). |
| Prompt | "Find the 10 moments in this video most likely to go viral as a 30–60 s short. For each: start–end timestamp, one-line reason (funny / shocking / emotional / big reaction), 5-word hook. Strongest first." (+ creator playbook hints) |
| Parsing | Claude `ask_json` → [{start, end, type, reason, hook}]; drop out-of-range times; our sentence/silence snapping trims each clip. |
| Merge | picks saved as moments `picked_by = "gemini"`; shown to the judge as "GEMINI PICK (visual)" so visual moments (plane crash, alligator, nobody talking) can win. |
| Failure | Ask button missing / UI changed → skip (normal flow still runs), screenshot + error saved; selectors in one config file (+ Claude self-heal later). |
| Dashboard | "Gemini pick" badge; later: compare Gemini vs own picks (approval rate, views). |

Risks: automating a logged-in UI is against YouTube's terms → small account-flag risk on the
SamClips profile's account; kept low by volume/pace limits. Ask isn't on every video/account/country.

### Phase 2e — Caption sync + "who is speaking" (planned 2026-11-20)
**User report:** in most clips Speed's voice and the captions are out of sync; in GTA story mode the
game's characters talk too, which makes captions glitchy.

**Measured (2026-11-20, Whisper on each FINISHED clip vs its captions.ass, 6 live clips):**
- Not a steady delay and not drift from cutting: a single-segment clip (#44) is off as much as a
  15-segment one. Per caption group the error jumps around: many groups at ~0.0 s, others
  0.5–1.5 s off (e.g. clip #41: 0.0, −0.8, −1.1, −1.4, +1.75 …).
- Cause: **Whisper's word timestamps are imprecise** (±0.2 s normally, up to 1–1.5 s with loud game
  audio / music / overlapping voices). Captions inherit that error.
- Game voices (NPC dialogue) get transcribed and captioned as if the streamer said them, and their
  overlap with the streamer's voice makes the timestamps worse.

**Fix plan:**
| Step | What | Why |
|---|---|---|
| 1. Voice isolation | Demucs (htdemucs, GPU) splits each clip's audio into vocals vs music/effects before timing | game music/explosions are what throws the word timing off |
| 2. Forced alignment | keep Whisper's TEXT, but re-time every word with a wav2vec2 aligner (torchaudio MMS forced-align, multilingual, GPU) on the isolated vocals | aligners place words to ~20–50 ms vs Whisper's ±200 ms–1.5 s |
| 3. Time on the final clip | render video → align on the clip's OWN audio → burn captions (two-pass) | whatever happens in cutting / cold open / concat, captions follow the audio actually heard |
| 4. Who is speaking | speaker diarization (pyannote 3.x, GPU; needs a free Hugging Face token) → speaker turns; the streamer = the voice matching a stored **voice print** per creator (ECAPA embedding, learned from the first clips / facecam-active parts) | separates Speed from GTA characters / other people |
| 5. Facecam lip check | when a facecam exists: mouth movement (face-mesh lip distance) confirms the streamer is the one talking | cross-check for step 4; works without the voice print |
| 6. Caption policy (template) | `speakers: streamer_only` (default for gaming) / `all` / `all_styled` (game/NPC lines smaller + different colour) | no more NPC lines captioned as Speed's |
| 7. Claude sees speakers | transcript lines tagged [SPEED] / [GAME] / [OTHER] in moment finding + judge | it won't pick a "funny line" an NPC said, and understands the scene |
| 8. Sync check tool + test | `samclips check-sync <clip>`: re-measures caption vs voice; target ≤ 0.1 s on 95 % of words; run on every new style change | so it stays fixed |

**Part A built + measured (2026-11-20)** — `samclips check-sync` (force-aligns the HIGHLIGHTED caption
word on the finished clip's own audio). Words lighting up within 0.1 s of being spoken:
Speed #47 60 % → 98 %, Speed #48 56 % → 99 %, Kai Cenat #40 57 % → 90 %, #41 47 % → 85 %; median offset
0.08–0.11 s → 0.01–0.03 s. Before, captions mostly came EARLY (the "voice is delayed" report). Also fixed:
clip/teaser edges re-snapped to the precise times (a cold open had cut off its last words). What's left
is multi-speaker audio (Kai's streams, GTA characters) → Part B.

Cost per 30-s clip on the RTX 4050: Demucs ~2–4 s, alignment ~1 s, diarization ~2–3 s, second
encode ~5 s → ≈ +10–15 s per clip. Build order: 1–3 (sync, biggest visible win) → 6–7 → 4–5.

### Phase 3b — Creators pages + learning from rejects (planned 2026-11-20, building)
**Creators section** (dashboard): today all clips are mixed in one Review list.
```
/creators                      grid of creator cards (search)
  ┌──────────────────────────┐   name · niche tags
  │ Kai Cenat        gta 6   │   clips · approved % · posted · views
  │ 12 clips · 75% approved  │   active campaigns + best one ("$10K pool")
  │ 3 campaigns · $10K pool  │
  └──────────────────────────┘
/creators/<slug>?tab=…         header (name, aliases) + KPI tiles (clips, approval rate, posted,
                               total views, earnings later)
   tabs: Campaigns  — this creator's campaigns from the Scout (pay, budget left, link)
         Clips      — clips of this creator (same cards/player as Review, filterable)
         Posts      — posted videos per platform + reach (line chart once ≥ 4 data points)  [Phase 6]
         Videos     — source videos + live sessions of this creator
```
How things link to a creator: `Creator` (slug, name, aliases). Sources get `creator_slug` (from the
creator style option / live channel); campaigns get `creator_slug` when the creator's name or an
alias appears in their creator/title. Creators are created automatically from live channels,
creator styles and strong clipping campaigns (Kai Cenat, Lacy, Clix…), and can be edited.

**What a reject does** (today: only status + reason saved, nothing learns):
1. Hidden from Review, never posted (as now).
2. Learning: the last ~10 rejected moments of the same creator/niche (hook + reason) go into Claude's
   moment-finding prompt as "the reviewer rejected these — avoid similar"; reasons like "bad crop"
   or "captions" are counted per creator (shown on the creator page) to spot systematic problems.
3. Disk: rejected clip files are deleted after 7 days (the moment + reason stay for learning).

### Phase 6 — Post + Submit + Track: detailed plan (2026-11-20)
Goal: an approved clip goes out on the right accounts, its link is submitted to the campaign within
30 min, and views / approval / earnings are tracked — with the user approving every post at first.

**The full flow**
```
Campaign Scout finds "Kai Cenat GTA 6 pool"  ──►  Telegram: [Join] [Skip]
        │ Join (user taps)
        ▼
Brief reader (hub browser + Claude): rules → Brief
   platforms, required tags/@handles, #ad disclosure, min/max length, min views, cap,
   source videos (Drive / YouTube / Twitch VOD links), sound required?, deadline, posts/day limit
        │
        ▼
Sources from the brief → normal clip flow, rendered TO THE BRIEF (length, captions, required text)
        │
        ▼
Telegram preview: [✅ Approve] → pick channel (default: the campaign's niche channel)
        │
        ▼
Scheduler: posting windows, ≤ N posts/account/day, human spacing, Uniqueness Ledger checks
        │
        ▼
Poster (channel bot browser / official API) → post URL
        │  < 30 min
        ▼
Auto-submit on the campaign site (hub browser) → submission id
        │
        ▼
Tracker: views (30 min → 3 h → daily), approval / rejection (+ reason), earnings → Telegram
```

**Posting per platform**
| Platform | How | Notes |
|---|---|---|
| YouTube Shorts | official YouTube Data API upload (OAuth per channel, no browser) | quota ≈ 6 uploads/day per Google Cloud project (1,600 units each of 10,000) → one project per 1–2 channels; "contains paid promotion" flag set via API |
| TikTok | Playwright in the channel's bot browser: TikTok Studio web upload | caption, hashtags, branded-content disclosure toggle on web; **adding a campaign SOUND isn't possible on web** → sound/music campaigns are marked "post from phone" (the app sends the file to Telegram) |
| Instagram Reels | first choice: Instagram API (professional account) content publishing — 50 posts / 24 h; fallback: Playwright web upload | needs a Creator/Business account; API avoids browser automation |
| X | later (Playwright) | few campaigns need it |

**When to post (audience presets, posting/audiences.py — 2026-11-20)**: windows in the VIEWERS' local
time, from 2026 studies (Buffer 7.1M TikTok posts / 1.8M YouTube videos, Sprout Social, SocialPilot):
evenings ~6–11 pm strongest; morning ~7–10 am and lunch ~12–2 pm second; Shorts peak Friday evening,
TikTok weekends. Presets: **tier1** (default: US Eastern 7–10, 12–14, 18–23 · UK 18–23 · Sydney 18–22),
us, uk, au, local. Daily limits count per day in the preset's main zone. `samclips channel audience <slug> <preset>`.

**Safety rules**
- Nothing posts without approval at first (Telegram Approve → channel). Later per campaign: "auto-post approved style" switch.
- Human pace: random waits/typing, posting windows (e.g. 10:00–23:00 local), max 3–6 posts/account/day, ≥ 45 min between posts on one account, never the same clip on two accounts at the same time.
- New accounts warm up: first week ≤ 1–2 posts/day.
- Dry-run mode for every new script: fills everything, stops before "Post", screenshot to Telegram.
- Logged out / captcha / 2FA → stop that account, Telegram alert, never auto-solve.
- Uniqueness Ledger (4.4) before every post + each campaign's reuse rules.

**Build order**
| Step | What | Needs from the user |
|---|---|---|
| 6a | ✅ Channel + Account + Post + Submission tables, `samclips channel add/account/list/audience`, `browser login <channel>`, Posting page | channel names + niches (start with ONE: e.g. "GTA 6 / streamer clips") |
| 6b | ✅ (part) Brief reader (page + linked Google Docs rules → Claude checklist; tested on the Kai Cenat pool: #KAICENAT, no logos, 1K views/clip, 750K to qualify, footage links) + Join (clicks Join only on the user's tap); Telegram [📋 Read rules] [✅ Join] on campaign alerts; dashboard campaign page buttons (Read rules / Join / Make clips → footage from the brief, clips made to its rules) | — |
| 6c | ✅ Post table; scheduler (posting hours, per-day limit, warming accounts 2/day, ≥ min gap, random 0–15 min offset, campaign's platforms only); duplicate guard (same clip / same moment per platform, one clip = one campaign, approved only); approve on Telegram or dashboard → scheduled (several channels → Telegram channel picker) | posting windows + daily limits |
| 6d | ✅ YouTube Shorts upload: official API (connected to Clipped Invix) + YouTube Studio browser fallback; dry runs pass | YouTube channel + Google Cloud project OAuth client (guided) |
| 6e | ✅ TikTok web upload (posting/tiktok.py): TikTok Studio upload page → file → "Uploaded" → pop-ups closed (never turns settings on) → description cleared + typed → Post → link from the profile; dry run discards the upload (no draft left). Dry run passed 2026-11-21 on @clippedinvix | — |
| 6f | ✅ Instagram Reels via instagram.com in the channel browser (Create → Original crop → caption → Share); dry run passes | IG professional account (+ Facebook page for the API) |
| 6g | 🟡 Auto-submit: Submission table, posted campaign clips queued, Telegram 'submit by hand' fallback with 30-min deadline; Content Rewards form = best guess until a JOINED campaign's submit form is inspected | — (hub already logged in) |
| 6h | ✅ Tracker: views (YouTube API / yt-dlp), approvals, estimated earnings + payouts, daily Telegram summary, Stats page; feeds the Learning Loop (2026-11-21) | — |

### Self-healing browser scripts (planned 2026-11-21 · ✅ built: browser/healing.py, fixes in <data>/browser/selector_fixes.json)
Today: a failing script (Instagram / YouTube Studio / clipping sites) saves a screenshot + reason,
the post is marked failed, Telegram alerts — a human (or Claude in a chat) fixes the selector.
Plan:
```
script fails at a step ──► save screenshot + page HTML (that step only) + the selector that missed
        │
        ▼
claude -p (vision): "here's the page, the step wants <Share button>; give a new selector"
        │
        ▼
try it in DRY RUN (never presses the final Post/Share/Submit) ──► works?
        ├─ yes → save as a new selector version (old kept for rollback) → re-run the real post once
        └─ no  → keep old version, Telegram: "Instagram changed — needs a look" + screenshot
```
Rules: never touches login / captcha / 2FA / payment pages; max 1 self-fix per script per hour;
every change logged + Telegram "🔧 Fixed the Instagram Share button (new selector)"; selectors move
to versioned JSON files (`assets/selectors/*.json`) so fixes are data, not code edits.

### More automation (approved by the user 2026-11-21 · ✅ A1 A2 A4 A5 A6 A7 built 2026-11-29; A3 waits for submissions, A8 for an X account, A9 to discuss)

Built: A1 `samclips autostart on|off` (Startup folder; lanes restart themselves), A2 `automation.check_uploads`,
A4 `automation.guard_budgets` (+ scheduler refuses spent campaigns), A6 `automation.repost_winners`,
A7 `upkeep.backup_db` / `update_ytdlp` / `weekly_report`.
Order: **A1 → A3 (with Content Rewards auto-submit, once a campaign is joined) → A2 → A4 → A5–A7**.

| # | What | How (short) | Notes |
|---|---|---|---|
| A1 | **Start on boot + restart after crashes** | Windows Task Scheduler task at log-on starts `samclips api` + `worker` (+ `live run` if channels are on); a small watchdog (or the API) checks the heartbeats every minute and restarts a dead process; Telegram "🔁 worker restarted" | small; no more manual restarts |
| A2 | **New upload alerts** | every 30–60 min check the YouTube / Twitch / Kick channels of watched creators (joined campaigns + clipped before, same list + on/off as live alerts) for new videos/VODs → Telegram "📺 Kai Cenat uploaded '…' (3 h) [🎬 Clip it] [Skip]"; later an optional per-creator "clip automatically" switch | one alert per video; Shorts / clips ignored |
| A3 | **Campaign results + earnings, read automatically** | a few times a day the hub browser reads Content Rewards' Submissions + Earnings pages (other sites later) → Submission verdicts (approved / rejected + reason), money earned per post → Stats + Payouts filled in by themselves; rejection reasons go into Claude's "avoid similar" notes | needs a joined campaign with submissions (build together with 6g auto-submit) |
| A4 | **Budget guard for joined campaigns** | budget ≥ 90 % used / ended / locked → stop scheduling clips for it, cancel not-yet-posted ones for that campaign, Telegram warning + the next best similar campaign | uses Campaign Scout's exact numbers |
| A5 | **Auto-approve (opt-in, off by default)** | per creator: approval rate ≥ 90 % over ≥ 10 reviewed clips AND clip score ≥ 90 → approved + scheduled automatically, Telegram note with Undo | setting + creator-page switch |
| A6 | **Repost winners** | a post with strong views (e.g. ≥ 50K or top 10 %) → schedule the same clip on the apps it isn't on yet (never twice on one app — Uniqueness rule) | uses the tracker |
| A8 | **X (Twitter) as a 4th platform** (asked 2026-11-22) | user creates + links an X account for `clipped-in-vice` (logged into the channel bot browser, connected in Content Rewards) → `posting/x.py`: x.com compose → attach video → caption (+ tags) → Post, read the post URL, dry run like the others; scheduler + "allowed platforms" already know `x`; self-healing selectors; tracker reads X views | unlocks X-only campaigns (e.g. Lacy $5K pool, skipped 2026-11-22); X limits video length/size by account tier — check before building |
| A9 | **Reference-clip agent** (asked 2026-11-22, discuss before building) | when a campaign shares example / reference clips (scout/resources.py `reference_clip`): download them (yt-dlp: TikTok / Reels / Shorts / X), transcribe + sample frames, AI (vision) describes the format — hook style, length, layout (facecam / gameplay split), caption look, text overlays, pacing, music, what moments they pick → saved as the campaign's **style notes**, shown on the campaign page + Telegram, and fed into moment picking / posting text / render options (closest Style Template) for that campaign's clips; later: compare our clip to the references before posting ("does it match?") | uses the existing Viral Indexer pieces (style fingerprints); only the campaign's own examples, never re-uploaded; one AI pass per campaign (cheap) |
| A7 | **Upkeep** | weekly `yt-dlp` update (it breaks when YouTube changes); nightly database backup (keep 7); weekly Telegram report (views, earnings, best clip, best campaign) | small |

**Not automated, on purpose:** fake engagement to "warm up" accounts (likes / follows / watch bots — gets
accounts banned); joining campaigns or accepting terms without the user's tap; captchas and logins.

### Telegram as a mini dashboard (planned 2026-11-21 · ✅ built: notify/commands.py)
Bot commands (only the user's chat), answers in the same message layout as the alerts:
| Command | Shows |
|---|---|
| /status | today: clips made / waiting / approved, posts done / scheduled, disk, RAM, worker + live state |
| /review | the next 5 clips waiting (previews with Approve / Reject / Re-render) |
| /posts | upcoming + today's posts (time, platform, clip) with Cancel buttons |
| /campaigns | top 5 open campaigns (Rules / Join / Make clips buttons) |
| /creators | creators with clips + campaigns; tap → that creator's numbers |
| /live | who's live in GTA 6 now (Record buttons) + what's recording |
| /earnings | (after tracking) views + earnings per campaign |
| /pause · /resume | stop / restart posting (e.g. when travelling) |
Plus a daily summary (9 pm Nepal): clips made, approved, posted, views, best clip, problems.
The bot already runs inside `samclips api` (button handling) → commands are added there.

### Phase 2 breakdown
| Step | Solves | Approach |
|---|---|---|
| **2a Smart cropping + layouts** | Centre-crop fallback on TED, static crop, camera cuts, 2-person podcasts, **facecam + gameplay** | See 2a row above |
| **2a+ Cold open + hook v2** ✅ | Weak hooks/titles; viewers leave before the payoff | Claude marks a 2–5 s payoff inside each moment; render plays payoff first (hook text over it) → white flash → full moment from the start. Prompt v2: hook rules + good/bad examples, 3 hook options → best, banned clichés, searchable titles |
| **2b Style Templates v2** ✅ built 2026-11-19 | Fixed look | Layers default → niche → creator (JSON files: built-in `src/samclips/assets/templates/`, yours/generated `C:\SamClipsData\templates\`; campaign + platform layers come with Phase 4); 5 bundled free fonts (Anton, Bebas Neue, Luckiest Guy, Bangers, Archivo Black); caption pop animation; zoom punches on loud words (global + sudden-loudness prominence, min gap, ≥1 per ~8 s); generated SFX (boom on punches, rewind on cold-open jump; no copyright); censored captions. CLI: `--niche/--creator`, `samclips style`, `samclips templates` |
| 2c Beat sync + effects | No music-driven edits | librosa beats/drops → cuts, punch-in, flash, shake, speed ramps; HyperFrames for animated text |
| 2d Viral Indexer — built, first real run blocked | Templates written by hand | `samclips index --creator X --channel @X --query "..."`: collect (channel Shorts + search) → viral score vs channel median → download viral + normal → measure (length, cuts/10s, words/s, first-3s hook) → contact sheets → Claude judges captions/layout (8 per call) → compare → Claude writes layer + playbook (playbook is injected into moment picking). Safety: needs ≥6 per group, otherwise saves nothing. **Rate budget (yt-dlp wiki, Nov 2026: guest ≈300 videos/h, logged-in ≈2000/h; bursts flagged; block lasts ≤~1 h):** 2 flat list requests (give view counts) → ≤45 detail lookups, one at a time, 4–8 s random pause → downloads reuse those details (no 2nd lookup) → stop at the first bot-wall answer. ≈50 lookups, ~10–15 min per run. Optional `SAMCLIPS_YTDLP_COOKIES_BROWSER` (separate Brave profile) |

**Facecam detection (2a) in detail**
1. Sample ~60 frames across the whole source (1 per ~10 s), detect faces (YuNet).
2. Facecam = a *small* face that stays in the *same place* in many frames (game characters move, the cam doesn't).
3. Find the cam rectangle: average edge map over all samples → persistent straight lines around that face = cam border;
   no border → frame edge or a face-proportional box.
4. Low confidence → ask Claude to look at 2 frames and give the box; snap it to the nearest persistent edges.
5. Save as a layout profile for the channel (reused for every VOD of that streamer); manual override via CLI.

**Facecam problems & fixes**: tiny cam gets blurry when enlarged (download 1440p, light sharpen, cam ≤ ~35% of height);
NPC faces (static rule); scenes without cam / "just chatting" (per-shot layout switch); no cam at all (`fit_blur`);
cam appearing twice (gameplay crop avoids the cam corner); HUD cut off (`fit_blur` option).

## 11. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Platform UI changes break scripts | Selector configs, self-healing via Claude, versioned rollback |
| Account flags from automation | Separate profiles, human pace, real accounts, I approve each post |
| Claude Pro limits | Decisions only, caching templates, queue pauses on limit |
| Laptop running 24/7 | No-sleep power plan, plugged in, cooling pad, watchdog restarts, disk auto-cleanup |
| Rejections | Claude-parsed brief checklist + pre-post validation + learning from reject reasons |
| Copyright (music/footage) | Only brief-authorized footage, mute/replace music, campaign sounds attached in-app |
| Virality can't be predicted exactly | Rank + A/B variants + learn from own results |

---

## 12. Open questions / next ideas
- Phase 1 weak spots (static crop, Haar detector, no per-shot crop, no facecam layout) → fixed in 2a.
- Still open after 2a: active-speaker switching in wide 2-person shots (dual layout stacks both instead),
  gameplay crop is centred (doesn't follow the action yet), green-screen cams, Hinglish captions in
  Latin script (currently Devanagari when language=hi), section downloads via yt-dlp stall (avoid
  `--download-sections`), Instagram reels can't be fetched for viewing.
- Blurry small facecams (e.g. Speed 318×243 px in a 1080p VOD, enlarged 3.4×): FFmpeg denoise + lanczos + CAS
  added (small gain). Real-ESRGAN tested on RTX 4050 (2026-11-19): realesr-animevideov3 = 0.15 s/frame
  but makes faces waxy/cartoonish; realesrgan-x4plus = 4.3 s/frame (~85 min per 40 s clip) → neither
  is worth it. Best real fix = better sources (original VODs at 1440p/4K, Twitch source quality) and
  a smaller cam area on screen. Face-restoration (GFPGAN/CodeFormer) is a possible later experiment.
- Removed by user request: zoom punches, generated boom/rewind SFX, white flash (defaults off).
- Cold open only on clips ≥ 25 s with a teaser ≤ 20 % of the clip (user: short clips felt repeated).
- YouTube bot wall (2026-11-20): one burst blocked this PC for ~3–5 h. We respect it: downloads pause
  + retry (RateLimitedError), the indexer stops cleanly. No client-switching workarounds. Supported
  fix = opt-in browser login (`SAMCLIPS_YTDLP_COOKIES_BROWSER`) + low request volume.
- Edge cases tested (2026-11-20): vertical source, unicode/space file names, silent audio, 10-s video,
  no audio track, missing file, unavailable YouTube video → all handled (clips / skipped / permanent fail).
- Campaign pictures (2026-11-21): all 5 sites have card pictures; saved locally because Promote.fun's links
  expire. Promote.fun cards have no names → titles from the link ("the-weeknd" → "The Weeknd", random id →
  "Movie campaign"). Clipstake = all gambling → hidden.
- Creator pictures: YouTube channel picture when the channel name matches (16/27 creators), else the best
  campaign's picture (refreshed each scan). Tried once per creator.
- "Live" campaign data isn't possible (no site API/feed; constant page loads look like a bot) → hourly scan.
- (add new ideas here)
