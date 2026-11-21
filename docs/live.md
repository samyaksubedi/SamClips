# Live recorder

```powershell
uv run samclips live add https://www.twitch.tv/kaicenat --lang en
uv run samclips live add https://kick.com/adinross
uv run samclips live add https://www.youtube.com/@IShowSpeed --creator ishowspeed
uv run samclips live run          # keep running next to `samclips worker`
uv run samclips live list
uv run samclips live to-source 3  # after a stream: process the whole recording like a VOD
```

## Per platform

| | "Is it live?" | Recording | Chat |
|---|---|---|---|
| YouTube | yt-dlp | ffmpeg (separate video + audio, merged) | yt-dlp follows live chat |
| Twitch | **Helix API** if `SAMCLIPS_TWITCH_CLIENT_*` set, else yt-dlp | Streamlink (skips ad breaks) | anonymous IRC, read-only |
| Kick | **public API** if `SAMCLIPS_KICK_CLIENT_*` set, else yt-dlp | ffmpeg (HLS) | Centrifugo websocket as a guest |

With the official APIs set up, offline channels cost no yt-dlp request at all. If an API call fails,
yt-dlp decides, so recording never depends on it.

### Kick chat (since Oct 2026)

Kick moved its chat from Pusher to Centrifugo. SamClips reads it the way kick.com does for a
visitor who isn't logged in:

1. get a guest token (`web.kick.com/api/v1/realtime/auth/connection`, ~45 min)
2. ask for the server (`…/realtime/connection`)
3. open the websocket with Origin `https://kick.com`, connect, subscribe to `chatrooms.<id>.v2`
4. answer pings, refresh the token before it runs out

Kick blocks IPs that reconnect too often. After a refusal it waits 5 → 10 → 20 → 30 minutes.
Code: `services/live/kick_chat.py`. Tested 2026-11-21: 126 messages in 40 s from a 145K-viewer stream.

## How moments are found live

- **Chat spikes**: ≥ 3× the last 10 minutes' rate, lots of LMAO / 💀 / W. The cut runs from 45 s
  before to 12 s after.
- **Audio spikes**: sustained screaming / laughing against the stream's own baseline. No Claude cost.
- **Claude sweep**: every `SAMCLIPS_LIVE_SWEEP_MIN` minutes, the newest minutes go through the
  full Whisper + Claude flow.
- **Discovery**: every `SAMCLIPS_LIVE_DISCOVER_MIN` minutes, YouTube live streams matching
  `SAMCLIPS_LIVE_DISCOVER_QUERY` by creators with an open campaign are sent to Telegram as an
  alert with a Record button (runs inside `samclips live run`).

## Live alerts: creators you care about (runs in the worker)

Every `SAMCLIPS_CAMPAIGN_WATCH_SEC` seconds (default 120, 0 = off), the worker checks whether one of
these creators is live on Twitch, Kick or YouTube:

- creators of a campaign you **joined** (still running)
- creators you **clipped before** (a pasted video or a recording), even without a campaign

Each has an on/off switch, on by default: Telegram `/alerts`, the creator's page on the dashboard
(**Live alerts on/off**), or **🔕 No more alerts** under an alert.

```
Kai Cenat goes live → Telegram "🔴 Kai Cenat is live on Twitch"  [🔴 Record] [Skip]
  Record → watchlist for THIS stream (+ starts `samclips live run` if it isn't running)
         → spikes + Claude sweeps → clips → Review; the stream ends → switched off again
  Skip   → no more alerts for this stream; the next stream asks again
```

One alert per stream. The creator's channels are found once and saved on the creator
(`creators.stream_channels`): watchlist channels, links in the campaign rules, known channels, then a
guess from the name (twitch.tv/kaicenat, kick.com/kaicenat; a guessed YouTube channel only if its
name matches). A channel you already watch for good stays watched for good.

Disk: 1080p60 ≈ 4.7 GB per stream-hour. By default only a rolling 30-minute buffer is kept, and
spike clips are saved separately. New recordings stop below `SAMCLIPS_LIVE_MIN_FREE_GB`.
`/pause` stops new recordings; running ones finish.
