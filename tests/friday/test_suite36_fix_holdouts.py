"""Suite36 fix: credential word prefixing a longer DNS
label is a hostname, not a stated credential."""
from friday.secrets_text import contains_secret, redact


def test_glued_hostname_label_not_credential():
    for url in ("https://otpa.example.com/",
                "https://pina.example.com/x",
                "https://passworda.example.com/",
                "https://otpa1.example.co.in/path?q=1",
                "otpa.example.com",
                "mail a@otpa.example.com",
                "https://sub.otpa.example.com/"):
        assert redact(url) == url, url
        assert not contains_secret(url), url


def test_stated_values_still_mask():
    for text in ("otp a.example.com",
                 "pin: example.com",
                 "password is hunter.example.com",
                 "otp123456",
                 "pin4821"):
        assert "[redacted]" in redact(text), text
        assert contains_secret(text), text
