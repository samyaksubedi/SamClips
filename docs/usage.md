# Daily use

## Dashboard — http://127.0.0.1:8000

| Page | Use it to |
|---|---|
| Home | setup checklist, today's numbers, recent videos, **Make clips** |
| Review | play clips, approve / reject (with a reason) / re-render, copy captions |
| Videos | every source and where it is in the pipeline; more candidates per video |
| Live | watchlist, recordings, live-now discovery |
| Creators | per streamer: clips, campaigns, posts, videos. A pasted link is filed under the channel that uploaded it (new creator + picture if needed) |
| Campaigns | Campaign Scout's ranked list; rules, join, get footage |
| Posting | channels + accounts, scheduled and finished posts (with views) |
| **Stats** | views per day, posts by views, estimated pay, "what works", earnings + payouts |
| Jobs | the worker's queue |
| Styles | style layers and learned playbooks |
| **Settings** | every setting with switches / dropdowns: posting, Telegram, scout, live, clips, captions, downloads, keys — saved instantly, used within a minute (no restart) |

The sidebar card shows whether the worker is running and has a **Pause all / Resume** button.

## Telegram

Buttons arrive under clip previews (Approve / Reject / Re-render) and campaign alerts (Rules / Join / Clips).
Type a command to the bot (or tap it in the `/` menu):

| Command | Answer |
|---|---|
| **send a link** or `/clip <link> [n]` | clips that video, exactly like the dashboard's Make clips (creator found from the channel) |
| `/alerts` | live alerts per creator: tap 🔔 / 🔕 to switch one; ⏱ sets how often (or all off) |
| `/status` | worker + live watcher running?, queue, clips to review, scheduled posts, disk, RAM, paused? |
| `/review` | sends the next 5 clips waiting for review as previews |
| `/posts` | next scheduled posts + latest posted ones with views and links |
| `/campaigns` | top 5 open campaigns with Rules / Join buttons |
| `/creators` | creators with clip counts, approval rate, views |
| `/live` | what's recording now + the watchlist |
| `/earnings` | estimated earnings per campaign + paid out |
| `/summary` | the daily summary, right now |
| `/pause` · `/resume` | stop / restart all automation (running recordings finish) |
| `/settings` | change settings with buttons: switches flip on tap, numbers/choices show quick values; turning real posting on asks first; keys + text settings only on the dashboard |

Only your own chat (`SAMCLIPS_TELEGRAM_CHAT_ID`) gets answers.

## CLI cheat sheet

```powershell
uv run samclips clip <url> --queue           # make clips (worker does it)
uv run samclips clips                        # list clips
uv run samclips live add|list|remove|run     # live recorder
uv run samclips scout run|list|rules|join    # campaigns
uv run samclips channel add|account|list     # posting channels
uv run samclips post test <clip> [--real]    # try posting one clip
uv run samclips track run|show|summary       # tracker
uv run samclips earnings show                # estimated + paid
uv run samclips earnings add vyro 25 --note "first payout"
uv run samclips heal list|clear <script>     # self-healing repairs
uv run samclips pause | resume
uv run samclips --help                       # everything else
```
