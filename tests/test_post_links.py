"""posting/links.py — finding a live post's link without ever taking the wrong video."""

from samclips.services.posting import links


class FakePage:
    """A profile page with these /video/ links."""

    def __init__(self, hrefs: list[str]) -> None:
        self.hrefs = hrefs

    def evaluate(self, _js: str) -> list[str]:
        return self.hrefs

    def content(self) -> str:
        return " ".join(self.hrefs)


def _tiktok_id(unix: int, low: int = 12345) -> int:
    """A TikTok-style id created at `unix` (creation time = top 32 bits)."""
    return (unix << 32) | low


def test_tiktok_takes_the_new_video_never_an_older_or_pinned_one() -> None:
    posted_at = 1_790_000_000
    pinned_old = _tiktok_id(posted_at - 86_400 * 30)
    newer = _tiktok_id(posted_at + 40)
    page = FakePage([f"https://www.tiktok.com/@c/video/{pinned_old}", f"https://www.tiktok.com/@c/video/{newer}"])
    assert links.tiktok_newest(page, "c", posted_at) == f"https://www.tiktok.com/@c/video/{newer}"
    # Only the old (pinned) video listed yet → nothing, rather than the wrong link
    assert links.tiktok_newest(FakePage([f"https://www.tiktok.com/@c/video/{pinned_old}"]), "c", posted_at) is None


def test_youtube_link_found_anywhere_in_the_page() -> None:
    page = FakePage(['<a href="https://youtube.com/shorts/AbC_dEf-123">'])
    assert links.youtube_link_in_page(page) == "https://youtube.com/shorts/AbC_dEf-123"
    assert links.youtube_link_in_page(FakePage(["nothing here"])) is None


def test_titles_compare_loosely() -> None:
    assert links._norm_title("Dylan Page Finds a Deer Leg! #Shorts") == links._norm_title("dylan page finds a deer leg")
