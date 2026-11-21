# Setup guide

From a fresh Windows PC to clips being made, posted and tracked. Steps 1–4 are enough to make
clips. Every later step adds one feature and can be skipped.

## 1. Install the tools

| Tool | Why | Get it |
|---|---|---|
| Python 3.11 + uv | runs SamClips | `winget install astral-sh.uv` then `uv python install 3.11` |
| FFmpeg (with NVENC) | cutting, encoding | `winget install Gyan.FFmpeg` (full build) — check with `ffmpeg -encoders \| findstr nvenc` |
| Node.js LTS | yt-dlp needs a JS runtime for YouTube; builds the dashboard | `winget install OpenJS.NodeJS.LTS` |
| NVIDIA driver | GPU for Whisper / Demucs / alignment | latest Game Ready / Studio driver |
| Claude Code | picks the moments, reads campaigns, repairs scripts | install, then run `claude` once and log in |
| Brave | bot browsers (steps 7–9) | `winget install Brave.Brave` |

## 2. Install SamClips

```powershell
git clone https://github.com/<you>/SamClips.git
cd SamClips
uv sync                    # creates .venv with everything (PyTorch CUDA 12.6 wheels included)
copy .env.example .env     # settings; every value has a default
uv run samclips init       # data folders + database in C:\SamClipsData (SAMCLIPS_DATA_DIR)
uv run samclips doctor     # ✓ ffmpeg, NVENC, CUDA, Claude
```

Keep `SAMCLIPS_DATA_DIR` **outside** OneDrive/Dropbox: it holds big videos and the SQLite database.

## 3. Build the dashboard

```powershell
cd web
npm install
npm run build              # → web/dist, served by `samclips api`
cd ..
```

## 4. Run it

```powershell
uv run samclips api        # terminal 1 → http://127.0.0.1:8000 (+ the Telegram bot)
uv run samclips worker     # terminal 2 → does all background work
```

Open the dashboard and press **Make clips** with a YouTube link. The clips appear on **Review**.

> While the worker runs, `uv sync` can't replace `samclips.exe`. Stop the worker first, or use
> `uv run --no-sync …` for one-off commands.

## 5. Telegram (strongly recommended)

1. In Telegram, message **@BotFather** → `/newbot` → copy the token.
2. `.env`: `SAMCLIPS_TELEGRAM_BOT_TOKEN=123456:ABC…`
3. Send any message to your new bot, then run `uv run samclips telegram setup`, which finds and saves your chat id.
4. `uv run samclips telegram test` should arrive on your phone.
5. Restart `samclips api`. The bot runs inside it. Type `/help` to the bot.

You get clip previews with Approve / Reject / Re-render, campaign alerts, post results, a daily
summary at `SAMCLIPS_DAILY_SUMMARY_HOUR` (default 9 PM) and commands. See [usage.md](usage.md).

## 6. Live recorder (optional)

```powershell
uv run samclips live add https://www.twitch.tv/kaicenat
uv run samclips live add https://www.youtube.com/@IShowSpeed --creator ishowspeed
uv run samclips live run   # terminal 3
```

Optional, and free: official developer apps make the "is it live?" check use Twitch's and
Kick's own APIs:

- **Twitch:** <https://dev.twitch.tv/console/apps> → *Register Your Application* (name anything,
  OAuth redirect `http://localhost`, category *Application Integration*, client type
  *Confidential*). Then copy the **Client ID**, press **New Secret** and put both in `.env`:
  `SAMCLIPS_TWITCH_CLIENT_ID=…`, `SAMCLIPS_TWITCH_CLIENT_SECRET=…`.
- **Kick:** <https://kick.com/settings/developer> → *Create new app* (redirect
  `http://localhost`, no scopes needed) → `SAMCLIPS_KICK_CLIENT_ID=…`, `SAMCLIPS_KICK_CLIENT_SECRET=…`.

Restart `samclips live run` afterwards. See [live.md](live.md).

## 7. Bot browsers + clipping sites (Campaign Scout)

Bot browsers are separate Brave profiles under `C:\SamClipsData\browser\<name>`. They have their
own logins, and your normal Brave is never touched. You log in **by hand**, once:

```powershell
uv run samclips browser login hub --url https://contentrewards.com
```

In that window, log in to every clipping site you use (Content Rewards, Vyro, Promote.fun,
Clipster, Clipstake), then close it. The worker scans them every hour. Campaigns show on the
**Campaigns** page and good ones arrive on Telegram, with buttons to read the rules or join.

Connect your social accounts and payout method on each site's own website (e.g. Whop for
Content Rewards). SamClips never does that for you.

## 8. Channels + accounts (where clips get posted)

```powershell
uv run samclips channel add "GTA 6 Moments" --niche gta --audience tier1
uv run samclips channel account gta-6-moments youtube @yourhandle
uv run samclips channel account gta-6-moments instagram @yourhandle
uv run samclips browser login gta-6-moments --url https://www.instagram.com   # log in by hand
uv run samclips channel account gta-6-moments tiktok @yourhandle
uv run samclips browser login gta-6-moments --url https://www.tiktok.com/login  # same window: TikTok too
```

**YouTube upload through the official API** (recommended):

1. <https://console.cloud.google.com> → new project → enable **YouTube Data API v3**.
2. *OAuth consent screen* → External → add yourself as a test user.
3. *Credentials* → *Create OAuth client ID* → **Desktop app** → download the JSON and save it as
   `youtube_client_secret.json` in the project folder (it's git-ignored).
4. `uv run samclips youtube connect gta-6-moments` → sign in → allow.

The same login is used to read your Shorts' view counts for the tracker.

## 9. Turn real posting on

Posting starts in **dry run**: everything is filled in, the run stops before Share/Publish, and
you get a screenshot on Telegram. Try one first:

```powershell
uv run samclips post test 12 --platform instagram     # clip #12, dry run
```

When the screenshots look right, set `SAMCLIPS_POSTING_DRY_RUN=false` in `.env` and restart the
worker. See [posting-and-tracking.md](posting-and-tracking.md).

## 10. "Who is speaking" captions (optional)

Leaves game characters / other people out of the captions:

1. Free account on <https://huggingface.co>. Accept the terms on
   <https://huggingface.co/pyannote/speaker-diarization-community-1>.
2. <https://huggingface.co/settings/tokens> → new **Read** token.
3. `.env`: `SAMCLIPS_HF_TOKEN=hf_…` and `SAMCLIPS_CAPTION_SPEAKERS=streamer_only`.
4. Stop the worker, then `uv sync --extra speakers` (always add `--extra speakers` to later
   `uv sync` runs too, or it's removed again). Start the worker.

The first clip downloads the model (~30 MB). Without the token or the extra, captions show everyone,
as before.

## 11. YouTube "Ask" (Gemini) — on for every YouTube video

`uv run samclips browser login ask` once (log in to a Google account). From then on every YouTube
video (not live recordings) also asks YouTube's Gemini "Ask" panel for its best moments; they're
judged together with Claude's picks. Logged out / no Ask button → Claude alone (Telegram tells you once
a day). Max `SAMCLIPS_GEMINI_ASK_PER_DAY` (25) a day; `SAMCLIPS_GEMINI_ASK=false` is the off switch.
