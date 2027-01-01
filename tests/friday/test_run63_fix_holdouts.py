"""Run63 merge holdouts: system artifact names survive
redaction (the user must be able to find preserved bytes),
while bare/labelled digit runs stay secret."""
from friday.escalation.core import redact as esc_redact
from friday.secrets_text import contains_secret, redact


def test_artifact_names_preserved():
    for name in (
            "profiles.corrupt-1798811695-99136050",
            "snapshot-1798811695-99136050",
            "db.quarantined-1798811695-99136050",
            "export_1798811695-99136050",
            "archive-1798811695-99136050.zip"):
        text = f"kept at {name} (bytes preserved)"
        assert not contains_secret(text), name
        assert name in redact(text), name
        assert name in esc_redact(text), name


def test_real_secret_beside_artifact_still_redacted():
    text = ("password is hunter2secret; kept at "
            "y.corrupt-1798811695-99136050")
    out = esc_redact(text)
    assert "hunter2secret" not in out
    assert "y.corrupt-1798811695-99136050" in out


def test_bare_and_labelled_digit_runs_stay_secret():
    for text in (
            "1798811695-99136050",
            "account-1798811695-99136050",
            "card-4111111111111111",
            "backup codes 1798811695-99136050",
            "phone-9876543210"):
        assert contains_secret(text), text
        assert "1798811695" not in esc_redact(text), text


def test_standalone_phone_still_redacted():
    for text in ("call 9876543210 now",
                 "call +91 9876543210",
                 "mobile: 9876543210"):
        assert "9876543210" not in esc_redact(text), text
