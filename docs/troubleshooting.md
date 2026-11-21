# Troubleshooting

| Problem | Fix |
|---|---|
| `uv sync` fails: "samclips.exe is being used" | the worker (or api) is running → stop it first, or use `uv run --no-sync …` |
| `doctor`: no NVENC | install a full FFmpeg build; set `SAMCLIPS_VIDEO_ENCODER=libx264` to use the CPU |
| Whisper runs on the CPU | update the NVIDIA driver; check `samclips doctor` for CUDA |
| YouTube: "confirm you're not a bot" | wait (jobs pause and retry by themselves), or set `SAMCLIPS_YTDLP_COOKIES_BROWSER` |
| Jobs stuck "paused: Claude limit" | normal — the plan limit; they resume after it resets (`/status` shows the queue) |
| `/status` says worker not running | start `uv run samclips worker` (the heartbeat is written about once a minute) |
| Telegram commands don't answer | the bot runs inside `samclips api`: restart it; only your chat id gets answers; `SAMCLIPS_TELEGRAM_CLIP_PREVIEWS` must be true |
| Two `samclips api` running | Telegram allows one poller per bot — stop the extra one (or run it with `SAMCLIPS_TELEGRAM_CLIP_PREVIEWS=false`) |
| "bot browser … is in use" | another job or a login window has that Brave profile open; close it and the job retries |
| Post failed: "logged out" | `uv run samclips browser login <channel> --url https://www.instagram.com` and log in by hand |
| TikTok post failed: "logged out" / captcha | `uv run samclips browser login <channel> --url https://www.tiktok.com/login`, log in (solve the puzzle) by hand, close the window |
| TikTok sound / music campaign | TikTok's website can't add a sound from its library — post that one from the phone |
| A site changed and posting fails | self-healing repairs it (up to `SAMCLIPS_HEAL_PER_DAY`); `samclips heal list` to see; screenshots in `C:\SamClipsData\logs\browser` |
| Stats show "couldn't read" | Instagram hides numbers from guests: make sure the channel's bot browser is logged in; YouTube: `samclips youtube connect <channel>` |
| Kick chat stops | Kick refused the guest (too many reconnects) — it waits 5–30 min and retries by itself; recording continues |
| Speaker captions do nothing | needs `SAMCLIPS_HF_TOKEN`, `SAMCLIPS_CAPTION_SPEAKERS=streamer_only` and `uv sync --extra speakers`; accept both pyannote model terms |
| Dashboard shows an old version | `cd web; npm run build`, then reload |

Logs: `C:\SamClipsData\logs\` (app log + browser screenshots).
