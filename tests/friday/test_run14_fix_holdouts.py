"""Run14 holdouts: hostname labels are not credentials,
stated values still mask; gate charset prefilter verdicts
match plain regex on long text."""
import re

from friday.re_gate import GatedRe
from friday.secrets_text import contains_secret, redact


def test_hostname_label_not_credential():
    for url in ("https://pin.example.com/",
                "https://otp.example.org/x",
                "https://password.example.com/",
                "pin.example.com"):
        assert redact(url) == url
        assert not contains_secret(url)


def test_stated_value_still_masks():
    for text in ("pin: example.com", "my pin is 4821",
                 "password is hunter.example.com",
                 "https://example.com/?pin=4821"):
        assert "[redacted]" in redact(text)
        assert contains_secret(text)


def test_gate_charset_verdicts_match_plain():
    gated = GatedRe()
    text = "lorem ipsum " * 200
    for pattern in (r"chrome", r"lorem\s+ipsum", r"zebra",
                    r"(?i)LOREM", r"(?i)kholo|bajao",
                    r"ipsum.*zebra", r"lorem.*ipsum"):
        plain = re.search(pattern, text)
        fast = gated.search(pattern, text)
        assert (plain is None) == (fast is None), pattern
        if plain is not None:
            assert plain.span() == fast.span()
