"""Integration holdouts: glued label identifiers are not secret
disclosures, while separated label+value and glued numeric
codes still are.  Plus fresh neighbours of the two fix lanes.
General behaviour only."""
import pytest

from friday.secrets_text import contains_secret, mentions_secret_label, redact


@pytest.mark.parametrize("text", [
    "first line TOKEN123 and second line beta",
    "note mein TOKEN999 likho",
    "secretary se meeting hai kal",
    "cookie123 recipe save karo",
    "session2026 ka plan banao",
    "tokenizer notes kholo",
    "credentials2026 folder kholo",
    "pinpoint location bhejo",
    "password123 naam ki file hai",
])
def test_glued_identifier_is_not_a_secret_disclosure(text):
    assert not contains_secret(text), text
    assert redact(text) == text, text
    assert not mentions_secret_label(text), text


@pytest.mark.parametrize("text,value", [
    ("token: abcdefghij", "abcdefghij"),
    ("token abcdefghij hai", "abcdefghij"),
    ("session id: abc123xyz9", "abc123xyz9"),
    ("cookie: sessionvalue99", "sessionvalue99"),
    ("otp123456 aaya hai", "123456"),
    ("pin4821 hai", "4821"),
    ("cvv123 hai", "123"),
    ("note TOKEN123 likho, token: abcdefghij nahi",
     "abcdefghij"),
])
def test_separated_or_numeric_code_still_secret(text, value):
    assert contains_secret(text), text
    out = redact(text)
    assert "[redacted]" in out, text
    assert value not in out, text


def test_glued_marker_survives_beside_real_secret():
    out = redact("TOKEN123 aur token: abcdefghij")
    assert "TOKEN123" in out
    assert "abcdefghij" not in out


def test_fresh_neighbours_desktop_and_vision():
    from friday.human.desktop_routines import match_desktop_command
    from friday.human.vision_loop import is_consequential_label, ocr_row_is_sensitive
    plan = match_desktop_command("firefox mein youtube kholo")
    assert plan is not None
    assert "youtube.com" in " ".join(
        s.target + s.text for s in plan.steps)
    plan = match_desktop_command(
        "file manager kholo",
        preferred_apps={"file_manager": "totalcmd"})
    assert [s.target for s in plan.steps] == ["totalcmd"]
    assert is_consequential_label("Book a cab")
    assert is_consequential_label("Share location")
    assert not is_consequential_label("Save draft")
    assert ocr_row_is_sensitive("salary Rs 90,000")
    assert not ocr_row_is_sensitive("price Rs 999")
