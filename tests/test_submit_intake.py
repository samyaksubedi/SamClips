"""Content Rewards' intake status (read from the campaign page) → submit or 'socials only'."""

from samclips.services.posting import submitter

# The shape found on a real campaign page (Next.js data, quotes escaped inside a JS string)
DYLAN = (r'self.__next_f.push([1,"{\"almostFull\":false,\"campaignId\":\"39753a1a\",'
         r'\"clipLimitOpensAt\":\"2026-12-22T02:16:55.000Z\",\"clipLimitReached\":true,'
         r'\"clipLimitScope\":\"campaign\",\"creatorMaxReached\":false,\"held\":false,'
         r'\"intake\":\"open\",\"joinRequired\":false}"])')
BEN = ('{"almostFull":false,"campaignId":"bb66f9eb","clipLimitReached":false,"creatorMaxReached":false,'
       '"held":false,"intake":"open","joinRequired":false}')


def test_limit_reached_is_read_with_its_opening_date() -> None:
    status = submitter.intake_status(DYLAN)
    assert status["clipLimitReached"] is True
    why = submitter.blocked_reason(status)
    assert "clip limit reached" in why and "2026-12-22" in why


def test_open_campaign_can_be_submitted() -> None:
    assert submitter.blocked_reason(submitter.intake_status(BEN)) is None
    assert submitter.intake_status("<html>nothing</html>") == {}


def test_other_blocks() -> None:
    assert "maximum" in submitter.blocked_reason({"creatorMaxReached": True})
    assert "on hold" in submitter.blocked_reason({"held": True})
    assert "isn't taking" in submitter.blocked_reason({"intake": "closed"})
