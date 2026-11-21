# Runtime state machines

SamClips has several state machines implemented through database fields, JSON files, and worker memory. This inventory identifies their owners and the transitions that must remain consistent.

| Owner | State | Transitions and invariant |
| --- | --- | --- |
| `Job` | `queued`, `running`, `done`, `failed`; `run_after`, attempts | The worker claims a queued job, then marks it done only after the handler succeeds. Claude and YouTube limits return it to queued without consuming an attempt. Interrupted running jobs are requeued at startup. |
| Campaign Scout | `scout_state.json` digest and per-site chunk checkpoints | A digest is committed only after campaigns for that site are saved. A checkpoint belongs to one exact page digest. An empty database must be scanned even if an old digest matches. Any failed site keeps the job from reporting success. |
| `Campaign` | `open`, `locked`, `application`, `ended`, `gone`; `joined_at`, `brief_at`, `alerted` | A successful scan updates the listing. Only eligible open campaigns are alerted. `alerted` is set after Telegram delivery succeeds. Joining and brief reading have separate completion markers. |
| Telegram notifications | In-memory cooldown by key | A failed delivery does not start the cooldown. Campaign alerts stay pending after a failed photo and text send. |
| `Source` | `queued`, `downloading`, `transcribing`, `finding_moments`, `rendering`, `done`, `skipped`, `failed` | Download and transcript files are resumable checkpoints. Claude and YouTube limits return the source to queued while its job waits. |
| `Clip` | `rendering`, `pending_review`, `approved`, `rejected`, `skipped`, `failed` | Rendering creates a review candidate; review decisions control scheduling. |
| `Post` | `scheduled`, `posting`, `posted`, `failed`, `cancelled`, `blocked`, `dry_run`, `deleted` | Moving a due post to posting and creating its publish job happen in one transaction. |
| `Submission` | `pending`, `submitted`, `manual`, `failed`; separate `review_status` | Creating a submission and its job happen in one transaction. A manual submission is recorded only after its Telegram instruction is delivered. |
| `Account` | `warming`, `active`, `paused`, `logged_out` | Scheduling only considers eligible accounts; posting can mark an account logged out. |
| Live watch | `LiveChannel`: `idle`, `live`, `recording`, `error`; `LiveSession`: `recording`, `ended`, `error` | The watcher reconciles interrupted recordings on startup. A Record tap on a joined campaign's alert sets `campaign_id` on the channel for that stream; the session copies it, so every cut and the full video follow that campaign's rules. |
| Live campaign alerts | `campaign_watch.json` per-stream entry | An alert is remembered only after Telegram accepts it; Skip explicitly records the stream. Offline streams are forgotten. |
| AI provider backup | `claude_limit.json` `until` | A Claude plan limit writes the file and the same call is answered by Codex. Inside the window Codex answers directly; after `claude_retry_min` Claude is tried again and the file is removed once Claude answers. Only when Codex is also limited or missing does the job pause. |
| Global control | `paused.json`, heartbeat files | Pausing stops new jobs and recordings. Heartbeats describe process liveness and expire after three minutes. |
| Daily summary | `daily_summary.json` `last_sent` | The day is marked sent only after Telegram accepts the message. |
| Browser repair | `selector_fixes.json`: `trial`, `confirmed`; failed-repair cooldown in memory | A trial selector is confirmed after a successful dry run or discarded on failure. |

The most important cross-state rule is that a successful worker job must mean the requested effect completed. Catching an error inside a handler requires an explicit partial-result state or a rethrow so the job can retry.
