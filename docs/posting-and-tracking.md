# Posting, submitting and tracking

## From approval to money

```
approve (dashboard / Telegram)
  → scheduler: one post per account of the channel, in the audience's best hours,
    ≤ posts_per_day, ≥ min_gap apart, duplicate guard (same clip / same moment never twice)
  → publisher (worker, when the time comes): YouTube Studio · Instagram · TikTok Studio — all in the channel bot browser (YouTube API optional: Settings → Posting)
  → submitter: post link → the campaign's Submit form (Content Rewards wants it within 30 min)
  → tracker: views / likes / comments read on a schedule → earnings estimate → daily summary
  → learning loop: best + worst hooks go into the next clip-picking prompt
```

## Dry run

`SAMCLIPS_POSTING_DRY_RUN=true` (the default): every step is done, but the run stops before
Share/Publish. Telegram gets a screenshot. Nothing goes public. A dry run also checks that the
final button exists, so a passing dry run means a real post would work.

## Self-healing browser scripts (`services/browser/healing.py`)

Sites change their buttons. When an element isn't found:

1. a screenshot plus a compact list of the page's clickable elements go to Claude, which proposes selectors
2. each proposal is **tested on the live page** and must match a visible element
3. the first that works is saved as a **trial** fix (`C:\SamClipsData\browser\selector_fixes.json`)
4. during a **real** post the run stops, a dry run of the same post checks every step with the
   fix, and only if that passes is the fix **confirmed** and the real post retried, once. You
   get a "🩹 Fixed a changed page by itself" message.

Limits: `SAMCLIPS_HEAL_PER_DAY` (default 6) Claude repairs per day. A key that couldn't be
repaired waits an hour. Used by Instagram, TikTok, YouTube Studio and the Content Rewards submit form.
`samclips heal list` shows repairs; `samclips heal clear instagram` forgets them.

## Auto-submit

Only for campaigns you've **joined**. Content Rewards is automated (best-guess form until the first
joined campaign is inspected, with self-healing as a backup). For the other sites, or when anything
fails, you get a Telegram message with the post link and the campaign link, so you can submit by
hand within the time limit.

## Tracker (`services/tracker/`)

| Post age | Read every |
|---|---|
| first 6 h | 30 min |
| up to 3 days | 3 h |
| up to 30 days | 1 day |
| older | never |

How numbers are read: YouTube through the Data API with the channel's login (falls back to
yt-dlp). Instagram through yt-dlp, first as a guest, then with the channel bot browser's cookies.
A failed reading keeps the old numbers and shows "couldn't read" on the Stats page.

**Estimated earnings** for per-view (CPM) campaigns = views ÷ 1000 × rate × (1 − site fee),
capped at the brief's max pay per clip. It's zero below the brief's minimum views or when the
campaign rejected the submission. Pool campaigns aren't estimated (paid when the pool ends).
**Paid** = payouts you record on the Stats page or with `samclips earnings add`.

**Daily summary** at `SAMCLIPS_DAILY_SUMMARY_HOUR` (local): clips made / approved / rejected,
posts, views today, best post, earnings, new campaigns, Claude calls, failed jobs.
`samclips track summary --send` sends it now.

## Auto-approve and "Delete everywhere" (2026-11-22)

- **Auto-approve:** a clip whose moment score is at least `SAMCLIPS_AUTO_APPROVE_SCORE` (default 90,
  Settings → Posting) is approved and scheduled by itself — campaign and non-campaign clips alike. Its
  preview still arrives, plus "🤖 Auto-approved" with **↩️ Undo**. Rejecting it later cancels its posts.
  Lower scores wait for your review, as before.
- **🗑 Delete everywhere:** under each "✅ Posted" message of a clip that was NOT made for a campaign.
  It asks once more, then deletes the clip from Instagram, TikTok and YouTube (bot browser) and cancels
  its posts that haven't gone out yet. Campaign clips can't be deleted here (they were submitted).
