"""Residuals lane A holdouts (2026-12-29).

(1) redact() code-word / word-credential value leak: values
following code-word, passphrase, locker/backup/recovery and
their Hinglish/Hindi/Marathi roman+Devanagari phrasings must
not survive redact() into logs/prompts/exports, while benign
concept frames stay verbatim and the remember/recall code
word feature (contains_secret deliberately does not fire)
keeps working.
(2) Pending-conversation corruption: a corrupt
pending-conversation.json must be quarantined with a
degraded notice, never silently emptied and overwritten by
the next save; quarantine failure refuses the overwrite;
per-item corruption salvages good entries with a notice.

Fakes only; no network/browser/PC, voice off.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

VALUE = "BlueFalcon99"
CODE = "4829"


# -- (1) redact(): values must not survive --------------------

@pytest.mark.parametrize("text", [
    f"the code word is {VALUE} remember it",
    f"codeword: {VALUE}",
    f"code-word hai {VALUE}",
    f"mera code word {VALUE} hai",
    f"code word mera hai {VALUE}",
    f"{VALUE} is the code word",
    f"{VALUE} hai mera code word",
    f"{VALUE} mera code word hai",
    f"code_word={VALUE}",
    f'"code_word": "{VALUE}"',
    "code word is blue falcon nine",
    f"sanket shabd {VALUE} hai",
    f"code shabd {VALUE} hai",
    f"संकेत शब्द {VALUE} है",
    f"कोड शब्द {VALUE} है",
    f"मेरा कोड शब्द {VALUE} है",
    f"secret word is {VALUE}",
    f"secret phrase is {VALUE}",
    f"magic word is {VALUE}",
    f"safe word is {VALUE}",
    f"hidden word is {VALUE}",
    f"watchword is {VALUE}",
    f"countersign is {VALUE}",
    f"rahasya shabd {VALUE} hai",
    f"रहस्य शब्द {VALUE} है",
    f"passphrase is {VALUE}",
    f"पासफ्रेज़ {VALUE} है",
    f"locker code is {CODE}10",
    f"locker ka code {CODE} hai",
    f"bank locker ka code {CODE}",
    f"tijori ka code {CODE} hai",
    f"लॉकर कोड {CODE} है",
    f"लॉकर का कोड {CODE}10 है",
    f"तिजोरी का कोड {CODE} है",
    f"ताला कोड {CODE} है",
    f"locker ka combination {CODE}10",
    f"backup code is {CODE}10",
    f"recovery code hai {CODE}10",
    f"backup codes are {CODE}10 and 112233",
    f"बैकअप कोड {CODE}10 है",
    f"रिकवरी कोड {CODE}10 है",
])
def test_redact_masks_labelled_values(text):
    from friday.secrets_text import redact
    out = redact(text)
    assert VALUE not in out, (text, out)
    assert CODE not in out, (text, out)
    assert "112233" not in out, (text, out)
    assert "[redacted]" in out, (text, out)
    # Idempotent: redacting the redaction changes nothing
    # and does not resurrect a value.
    assert redact(out) == out, (text, out)


@pytest.mark.parametrize("text", [
    "code word game khelte hain",
    "code word puzzle solve karo",
    "what is my code word?",
    "code word ka matlab kya hai",
    "code word list dikhao",
    "this is a code word",
    "what is the code word for entry",
    "संकेत शब्द का मतलब क्या है",
    "secret word puzzle solve karo",
    "magic word please bolna chahiye",
    "safe word discussion in class",
    "locker code guide padho",
    "backup code pending hai",
    "passphrase pending hai",
    "passphrase manager open karo",
    "recovery code guide dikhao",
    "code review tomorrow hai",
    "secret plan banana hai",
])
def test_redact_keeps_benign_frames(text):
    from friday.secrets_text import contains_secret, redact
    assert redact(text) == text, text
    assert contains_secret(text) is False, text


def test_code_word_remember_recall_feature_intact():
    # The code word is a user-owned memorable token:
    # contains_secret must not fire (remember/recall would
    # be refused/blocked, suite24/memory20 neighbours),
    # while redact() still masks it for logs/prompts.
    from friday.secrets_text import (
        contains_secret, is_secret_key, redact, redact_obj)
    assert contains_secret("my code word is mango") is False
    assert "mango" not in redact("my code word is mango")
    assert is_secret_key("code_word") is False
    assert redact_obj({"code_word": "mango"}) == {
        "code_word": "mango"}
    # Word-credentials are real credentials in object lanes.
    for key in ("magic_word", "safe_word", "secret_word",
                "watchword", "locker_combination"):
        assert is_secret_key(key) is True, key
        assert redact_obj({key: VALUE})[key] == "[redacted]"


def test_redact_encoded_and_fullwidth_code_word():
    from friday.secrets_text import redact
    assert "mango" not in redact("code word&#58; mango")
    assert "mango" not in redact("ｃｏｄｅ ｗｏｒｄ is mango")


# -- (2) pending-conversation corruption ----------------------

def _engine(tmp_path):
    from friday.conversation.engine import ConversationEngine
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless",
                      language="hinglish")
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile),
        operator=None, kill=SimpleNamespace(tripped=False),
        paused=False, profile_dir=tmp_path,
        surface_status="attached",
        memory=SimpleNamespace(
            add_event=lambda *a, **k: None))
    return ConversationEngine(panel)


@pytest.mark.parametrize("blob", [
    '{"chat": {"kind": "clarify", BROKEN',
    "not json at all {{{",
    '["a", "list", "not", "an", "object"]',
    '"just a string"',
    "",
])
def test_corrupt_pending_quarantined_not_overwritten(
        tmp_path, blob):
    path = tmp_path / "pending-conversation.json"
    path.write_text(blob, encoding="utf-8")
    engine = _engine(tmp_path)
    assert engine._pending == {}
    assert engine.pending_load_error
    assert "corrupt" in engine.pending_load_error
    assert engine.pending_quarantined
    kept = tmp_path / engine.pending_quarantined
    assert kept.read_text(encoding="utf-8") == blob
    assert not path.exists()
    # Next save creates a fresh file; the quarantined only
    # copy survives untouched.
    engine._save_pending()
    assert json.loads(path.read_text(encoding="utf-8")) == {}
    assert kept.read_text(encoding="utf-8") == blob


def test_pending_quarantine_failure_refuses_overwrite(
        tmp_path, monkeypatch):
    path = tmp_path / "pending-conversation.json"
    blob = '{"chat": BROKEN'
    path.write_text(blob, encoding="utf-8")
    import friday.atomic_io as atomic_io

    def _boom(src, dst):
        raise OSError("rename refused")

    monkeypatch.setattr(atomic_io, "replace_atomic", _boom)
    engine = _engine(tmp_path)
    assert engine.pending_load_error
    assert "refusing to overwrite" in \
        engine.pending_load_error
    engine._save_pending()
    assert path.read_text(encoding="utf-8") == blob
    assert "refusing to overwrite" in engine.last_error


def test_pending_per_item_corrupt_salvages_good_with_notice(
        tmp_path):
    now = time.time()
    data = {
        "bad-shape": "not-a-dict",
        "bad-created": {"kind": "clarify", "question": "q",
                        "created": "soon", "intent": "answer"},
        "expired": {"kind": "clarify", "question": "q",
                    "created": now - 10 ** 7,
                    "intent": "answer", "slots": {},
                    "needs": [], "ambiguous": "", "raw": ""},
        "good": {"kind": "clarify", "question": "which?",
                 "created": now, "intent": "answer",
                 "slots": {}, "needs": ["goal"],
                 "ambiguous": "", "raw": "hi"},
    }
    (tmp_path / "pending-conversation.json").write_text(
        json.dumps(data), encoding="utf-8")
    engine = _engine(tmp_path)
    assert "good" in engine._pending
    assert "bad-shape" not in engine._pending
    # Two corrupt entries dropped with a notice; the expired
    # entry is normal TTL cleanup, not corruption.
    assert "2 corrupt" in engine.pending_load_error
    assert engine.pending_quarantined == ""


def test_panel_boot_surfaces_pending_degraded_notice(
        tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)

    def _panel():
        return PanelState(
            profile=profile, store=store,
            broker=CredentialBroker(
                profile, InMemoryBackend()))

    panel = _panel()
    blob = '{"chat": BROKEN'
    (panel.profile_dir
     / "pending-conversation.json").write_text(
         blob, encoding="utf-8")
    panel2 = _panel()
    assert any("pending-conversation.json was corrupt" in n
               for n in panel2.degraded_notices)
    kept = (panel2.profile_dir
            / panel2.conversation.pending_quarantined)
    assert kept.read_text(encoding="utf-8") == blob
    panel2.conversation._save_pending()
    assert kept.read_text(encoding="utf-8") == blob


def test_pending_clean_roundtrip_no_notice(tmp_path):
    now = time.time()
    data = {"chat": {"kind": "clarify", "question": "which?",
                     "created": now, "intent": "answer",
                     "slots": {}, "needs": ["goal"],
                     "ambiguous": "", "raw": "hi"}}
    (tmp_path / "pending-conversation.json").write_text(
        json.dumps(data), encoding="utf-8")
    engine = _engine(tmp_path)
    assert "chat" in engine._pending
    assert engine.pending_load_error == ""
    engine._save_pending()
    saved = json.loads(
        (tmp_path / "pending-conversation.json")
        .read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "which?"
