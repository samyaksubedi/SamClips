"""
core/ytdlp.py — shared handling of YouTube's "Sign in to confirm you're not a bot" wall.

When YouTube rate-limits this PC we RESPECT it: nothing tries to get around the block.
    * source downloads → RateLimitedError: the job pauses ~30 min and retries (doesn't count as
      a failed attempt), the same way a Claude usage limit is handled
    * Viral Indexer → stops cleanly and saves nothing (see indexer/service.py)
Observed 2026-11-20: after one burst of ~80 requests the block lasted 2+ hours.
The supported fix is a logged-in browser profile (SAMCLIPS_YTDLP_COOKIES_BROWSER, opt-in),
which yt-dlp documents for exactly this message, plus keeping request volume low.
"""


class RateLimitedError(RuntimeError):
    """YouTube is rate-limiting this PC — the job queue pauses and retries later (not a failure)."""


# Messages yt-dlp shows when YouTube blocks/rate-limits us
_BLOCK_HINTS = ("not a bot", "try again later", "http error 429", "too many requests")


def is_bot_block(exc: BaseException) -> bool:
    """True if a yt-dlp error is YouTube's bot/rate-limit wall (not a problem with one video)."""
    msg = str(exc).lower()
    return any(h in msg for h in _BLOCK_HINTS)
