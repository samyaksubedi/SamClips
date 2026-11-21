"""tests/test_tiktok.py — TikTok poster wiring (no browser): selectors, publisher route, caption typing."""

from samclips.services.posting import publisher, tiktok


def test_tiktok_is_routed_and_self_healing() -> None:
    assert publisher.SCRIPT_OF["tiktok"] == "tiktok" == tiktok.SCRIPT
    for key in ("file_input", "uploaded", "caption", "post", "discard", "logged_out", "captcha"):
        assert tiktok.SELECTORS[key], key


def test_caption_typed_line_by_line_with_tags(monkeypatch) -> None:  # noqa: ANN001
    """Enter between lines, every word typed, a closing space after the last #tag."""
    typed, pressed = [], []

    class Keys:
        def type(self, text: str, delay: int = 0) -> None:
            typed.append(text)

        def press(self, key: str) -> None:
            pressed.append(key)

    page = type("P", (), {"keyboard": Keys()})()
    monkeypatch.setattr(tiktok, "pause", lambda *a: None)  # no waiting in tests
    tiktok._type_caption(page, "Speed is wild 😭\n#ishowspeed #gta6")
    assert "".join(typed) == "Speed is wild 😭#ishowspeed #gta6 "
    assert pressed == ["Enter"]
