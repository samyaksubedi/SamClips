# SamClips

**Local, always-on clipping automation.** Give it a long video, a VOD or a live stream, and
it makes vertical 9:16 clips with smart framing and word-synced captions. It also finds
clipping campaigns that pay per view, posts the clips you approve and tracks their views and
earnings. You can control all of it from a local dashboard or from Telegram.

Everything runs on your own computer. AI tasks use [Claude Code](https://claude.com/claude-code)
by default, or the Codex CLI when selected in Settings. Both use their logged-in CLI accounts.

> Status: personal project, in active use. Built and tested on Windows 11 + an RTX 4050 (6 GB).
> See [PLAN.md](PLAN.md) for the full roadmap and the current status.

## What it does

| Area | What you get |
|---|---|
| **Clip Factory** | Link (YouTube / Twitch / Kick / Drive / direct / local file) → download → Whisper transcript on the GPU → Claude picks the moments (judge round ranks all candidates) → 9:16 render with NVENC |
| **Smart framing** | Face tracking, two-speaker stacking, facecam-on-top split for gaming streams (facecam found automatically and remembered per channel), blurred full-frame for gameplay |
| **Captions** | Word-by-word captions with a hook box; every word re-timed by voice isolation (Demucs) + forced alignment (wav2vec2). Optional "who is speaking" filter drops game characters / other people (pyannote) |
| **Live recorder** | Watchlist of YouTube / Twitch / Kick channels; records live streams; chat spikes, audio spikes and a periodic Claude sweep turn moments into clips while the stream runs |
| **Styles** | Niche + creator style layers, learned from real viral Shorts (Viral Indexer) |
| **Campaign Scout** | Reads Content Rewards, Vyro, Promote.fun, Clipster and Clipstake every hour, scores campaigns 0–100 for your niche, alerts the good ones as picture cards, reads their rules, joins on one tap |
| **Posting** | Approved clips are scheduled into your audience's best hours; posted to YouTube (YouTube Studio; official API optional), Instagram and TikTok (bot browser); links submitted to the campaign. **Dry run by default** |
| **Self-healing scripts** | When a site changes a button, Claude finds the new one from a screenshot. The fix is tested on the page and proven by a dry run before a real post uses it |
| **Tracker** | Views / likes / comments of every post (30 min → 3 h → daily), estimated earnings per campaign, payouts, a daily Telegram summary, and a learning loop: your best and worst hooks feed back into clip picking |
| **Dashboard** | `http://127.0.0.1:8000` — Home, Review, Videos, Live, Creators, Campaigns, Posting, Stats, Jobs, Styles, Settings; pause / resume everything; settings change live without a restart |
| **Telegram** | Clip previews with Approve / Reject / Re-render, campaign alerts, and commands: `/status /review /posts /campaigns /creators /live /earnings /summary /settings /pause /resume` |

## Requirements

- Windows 10/11 (other systems may work but aren't tested; paths default to `C:\SamClipsData`)
- Python 3.11 and [uv](https://docs.astral.sh/uv/)
- FFmpeg on PATH (an NVENC build for GPU encoding), Node.js (yt-dlp uses it for YouTube)
- An NVIDIA GPU with ≥ 6 GB is strongly recommended (Whisper, Demucs, alignment); CPU works, slowly
- [Claude Code](https://claude.com/claude-code) installed and logged in (`claude` on PATH), or Codex CLI (`codex` on PATH)
- Brave browser, only for the bot-browser features (campaign sites, Instagram, TikTok, YouTube Studio)

## Quick start

```powershell
uv sync                          # install Python dependencies into .venv
copy .env.example .env           # optional: settings (all have defaults)
uv run samclips doctor           # check ffmpeg, NVENC, CUDA and the selected AI CLI

cd web; npm install; npm run build; cd ..   # build the dashboard once

uv run samclips api              # terminal 1: dashboard at http://127.0.0.1:8000
uv run samclips worker           # terminal 2: background jobs (clips, posting, scout, tracker)
uv run samclips live run         # terminal 3 (optional): live recorder
```

Make clips from a link (or use **Make clips** on the dashboard):

```powershell
uv run samclips clip "https://www.youtube.com/watch?v=..." --queue
```

The first run downloads the Whisper model (~1.6 GB) into `C:\SamClipsData\models`.

To switch AI providers, open **Settings → Clips → AI provider** and select **Codex**.
Install and log in to the Codex CLI first (`codex login status` checks the login). Leave
**Codex model** empty to use its configured default, or enter a model name. Select
**Claude Code** to switch back. The provider setting changes live; it does not require
an API key. Codex runs each JSON task in an isolated read-only CLI session.

**Codex backup** (Settings → Clips, on by default): with Claude selected, a Claude 5-hour or
weekly limit no longer pauses anything. The same AI call is answered by Codex, even in the
middle of a job, and Codex keeps answering until Claude responds again (retried every 30 min).
Telegram tells you when it switches and when Claude is back. Jobs only pause if Codex is limited
too. If `codex` isn't on PATH, the CLI bundled with the Codex desktop app is used, with the
`model` from `~/.codex/config.toml`. `samclips doctor` shows the backup's status.

**Full setup guide** (Telegram, YouTube upload, bot browsers, clipping sites, developer apps,
Hugging Face token): [docs/setup.md](docs/setup.md).

## Documentation

| Doc | About |
|---|---|
| [docs/setup.md](docs/setup.md) | Step-by-step local setup, from zero to posting |
| [docs/architecture.md](docs/architecture.md) | Processes, data flow, folders, database tables |
| [docs/usage.md](docs/usage.md) | Daily use: the dashboard, the CLI and Telegram commands |
| [docs/posting-and-tracking.md](docs/posting-and-tracking.md) | Channels, dry run, self-healing, auto-submit, tracker, earnings |
| [docs/live.md](docs/live.md) | Live recorder: YouTube / Twitch / Kick, chat, spikes, official APIs |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common problems and fixes |
| [.env.example](.env.example) | Every setting, with comments |
| [PLAN.md](PLAN.md) | Design notes, roadmap and status |

## Ground rules built in

- You approve every clip before it's posted; posting starts in **dry run**.
- Bot browsers act at human pace, one job per browser; logins are always typed by you, never
  by the app. No captcha solving, no rate-limit tricks, and no unofficial API keys.
- Gambling campaigns are hidden.
- AI usage is logged on every call and paused when the selected provider's limit is reached. Work resumes
  by itself when the limit resets.

## Development

```powershell
uv run pytest                    # tests (no network, GPU or real Telegram needed)
uv run ruff check . ; uv run ruff format .
cd web; npm run dev              # dashboard with live reload on :5173 (proxies /api to :8000)
```

Code lives in `src/samclips/` (`api/` thin routes, `core/` db/jobs/claude/ffmpeg, `services/` the
features). Every file, function and code block is commented — keep it that way.
