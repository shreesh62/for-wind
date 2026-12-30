"""Suite41 fix B holdouts: positive-text failure diagnostics.

Both fail-closed fallbacks (privacy classification in
brain/providers, sensitivity upgrade in wiring) logged the bare
exception as their sole diagnostic: an empty-message exception
erased its type, and a secret/URL-bearing message leaked raw
into the log.  They now route through exc_note like every
neighbouring handler.  These holdouts pin the production
semantics, not the spelling: fail-closed outcome preserved,
type always named, secrets never logged, hostile exceptions
cannot break the fallback.
"""
import logging

import friday.planner._constraints as constraints
from friday.brain.providers import PrivacyClass, classify_privacy
from friday.wiring import upgrade_sensitivity


class BareProbeError(Exception):
    pass


class HostileProbeError(Exception):
    def __str__(self):
        raise RuntimeError("nope")


def _raise(exc):
    def _fn(_text):
        raise exc
    return _fn


def test_providers_bare_failure_typed_and_fail_closed(
        monkeypatch, caplog):
    monkeypatch.setattr(constraints, "positive_text",
                        _raise(BareProbeError()))
    with caplog.at_level(logging.WARNING, logger="jarvis.providers"):
        # Whole-goal scan still decides: public research stays
        # public, a personal surface stays personal.
        assert classify_privacy(
            "research the history of Rome") is PrivacyClass.PUBLIC
        assert classify_privacy(
            "what is my wifi password") is PrivacyClass.PERSONAL
    assert "BareProbeError (empty message)" in caplog.text
    assert "goal: \n" not in caplog.text


def test_providers_secret_failure_redacted_in_log(
        monkeypatch, caplog):
    monkeypatch.setattr(constraints, "positive_text", _raise(
        RuntimeError(
            "api_key=sk-1234567890abcdef via "
            "https://example.test/cb?token=abc123secret")))
    with caplog.at_level(logging.WARNING, logger="jarvis.providers"):
        assert classify_privacy(
            "research the history of Rome") is PrivacyClass.PUBLIC
    assert "RuntimeError:" in caplog.text
    assert "sk-1234567890abcdef" not in caplog.text
    assert "abc123secret" not in caplog.text


def test_wiring_bare_failure_typed_and_fail_closed(
        monkeypatch, caplog):
    monkeypatch.setattr(constraints, "prohibited_text",
                        _raise(BareProbeError()))
    with caplog.at_level(logging.WARNING, logger="jarvis.wiring"):
        assert upgrade_sensitivity(
            "public", ["my exam is on 15 March"]) == "personal"
    assert "BareProbeError (empty message)" in caplog.text


def test_wiring_secret_failure_redacted_in_log(
        monkeypatch, caplog):
    monkeypatch.setattr(constraints, "prohibited_text", _raise(
        RuntimeError(
            "password is hunter2secret at "
            r"C:\Users\someone\private\file.txt")))
    with caplog.at_level(logging.WARNING, logger="jarvis.wiring"):
        assert upgrade_sensitivity(
            "public", ["my exam is on 15 March"]) == "personal"
    assert "RuntimeError:" in caplog.text
    assert "hunter2secret" not in caplog.text
    assert "someone" not in caplog.text


def test_hostile_exception_cannot_break_either_fallback(
        monkeypatch, caplog):
    monkeypatch.setattr(constraints, "positive_text",
                        _raise(HostileProbeError()))
    monkeypatch.setattr(constraints, "prohibited_text",
                        _raise(HostileProbeError()))
    with caplog.at_level(logging.WARNING):
        assert classify_privacy(
            "what is my wifi password") is PrivacyClass.PERSONAL
        assert upgrade_sensitivity(
            "public", ["my exam is on 15 March"]) == "personal"
    assert caplog.text.count(
        "HostileProbeError (empty message)") == 2
