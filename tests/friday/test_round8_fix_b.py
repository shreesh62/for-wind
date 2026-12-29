"""Round8 fix B holdouts: round7 adversarial hard bugs 3-7.

General behaviour with unseen values/names/phrasings plus
neighbours that must keep working.  VM-only, fake secrets.
"""
from __future__ import annotations

import pytest


# -- Bug 3: MemoryBrain secret guard / supersede / relevance --

def _brain(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    return MemoryBrain(tmp_path)


@pytest.mark.parametrize("text", [
    "password hunter2 hai",
    "mera wifi password BlueTiger99 hai",
    "otp 483920 hai",
    "api key sk-1234567890abcdef hai",
    "mera aadhaar 2345 6789 0123 hai",
    "PAN card number ZXCVB9876K hai",
    "upi id someone@okaxis hai",
    "bank account no 987654321098 hai",
    "ifsc code SBIN0123456 hai",
])
def test_memory_brain_refuses_secret_values(tmp_path, text):
    brain = _brain(tmp_path)
    out = brain.remember(text)
    assert out["status"] == "rejected", text
    assert brain.recall(text)["items"] == []


def test_memory_brain_secret_neighbours_still_store(tmp_path):
    brain = _brain(tmp_path)
    for text in ("password manager use karta hu",
                 "password reset karna hai kal",
                 "account settings page khola tha",
                 "pan fry recipe pasand hai"):
        assert brain.remember(text)["status"] == "active", text
    assert brain.recall("password manager")["items"]


@pytest.mark.parametrize("old,correction,query,winner", [
    ("favourite colour blue hai",
     "favourite colour blue nahi, green hai",
     "favourite colour", "green"),
    ("mera sheher Pune hai",
     "mera sheher Pune nahi, Mumbai hai",
     "mera sheher", "Mumbai"),
    ("my city is Pune",
     "my city is not Pune, it is Mumbai",
     "my city", "Mumbai"),
    ("favourite subject maths hai",
     "favourite subject not maths but physics",
     "favourite subject", "physics"),
    ("माझा आवडता रंग निळा आहे",
     "माझा आवडता रंग निळा नाही, हिरवा आहे",
     "आवडता रंग", "हिरवा"),
])
def test_memory_correction_supersedes(tmp_path, old, correction,
                                      query, winner):
    brain = _brain(tmp_path)
    brain.remember(old)
    out = brain.remember(correction)
    assert out["superseded"], correction
    items = brain.recall(query)["items"]
    assert items and winner in items[0]["text"]
    assert all(i["text"] != old for i in items)


def test_memory_plain_restatement_does_not_supersede(tmp_path):
    brain = _brain(tmp_path)
    brain.remember("mera dost Rahul hai")
    out = brain.remember("mera dost Aman hai")
    assert not out["superseded"]
    texts = [i["text"] for i in brain.recall("mera dost")["items"]]
    assert "mera dost Rahul hai" in texts
    assert "mera dost Aman hai" in texts


def test_memory_unrelated_recall_is_empty(tmp_path):
    brain = _brain(tmp_path)
    brain.remember("favourite colour blue hai")
    brain.remember("mera dost Rahul hai")
    assert brain.recall("quantum physics notes")["items"] == []
    assert brain.recall("stock market analysis")["items"] == []
    # Stopword-only overlap is not relevance either.
    assert brain.recall("woh kya hai")["items"] == []
    # Related neighbours still land.
    assert brain.recall("favourite colour")["items"]
    assert brain.recall("dost Rahul")["items"]


# -- Bug 4: vision consequential labels -----------------------

@pytest.mark.parametrize("label", [
    "Erase all data", "Factory reset", "Grant access",
    "Revoke access", "Block user", "Unsubscribe",
    "Restart now", "Sign out", "Wipe device",
    "Deactivate account", "Transfer money", "Approve request",
    "Log out", "Shutdown", "Disable account", "Pay", "Delete",
    "Allow", "Send message",
])
def test_vision_consequential_labels(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Search", "Settings", "Home", "Morning Pages",
    "Blockbuster hits", "Profile", "Library",
])
def test_vision_ordinary_labels_not_consequential(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is False, label


# -- Bug 5: OCR sensitive Indian IDs / banking ----------------

@pytest.mark.parametrize("text", [
    "Aadhaar 2345 6789 0123",
    "aadhar no 234567890123",
    "PAN ZXCVB9876K",
    "UPI id someone@okhdfcbank",
    "UPI id someone@newpspbank",
    "vpa someone@paytm",
    "IFSC SBIN0123456",
    "account no 987654321098",
    "Bank account 1234 5678 9012",
    "Voter id ABC1234567",
    "OTP 483920",
])
def test_ocr_sensitive_indian_ids(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    assert ocr_row_is_sensitive(text) is True, text


@pytest.mark.parametrize("text", [
    "Hello world", "Order 12345", "pan fry recipe",
    "account settings", "UPI accepted here", "3:45",
    "Next track", "Sign in", "Copper Lane Track",
])
def test_ocr_ordinary_rows_not_sensitive(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    assert ocr_row_is_sensitive(text) is False, text


# -- Bug 6: CapCut negative / delete / speed / traversal ------

def _capcut(text):
    from friday.motor.capcut import (
        match_capcut_command, validate_command)
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    return cmd, validate_command


@pytest.mark.parametrize("text", [
    "capcut me clip.mp4 -5 second trim karo",
    "capcut me clip.mp4 trim -3 seconds",
    "capcut me clip.mp4 -2 second par split karo",
])
def test_capcut_negative_amounts_refused(text):
    from friday.motor.plan import MotorRefusal
    cmd, validate = _capcut(text)
    with pytest.raises(MotorRefusal):
        validate(cmd)


@pytest.mark.parametrize("text", [
    "capcut me clip.mp4 dusra clip delete karo",
    "capcut me clip.mp4 speed double karo",
    "capcut me clip.mp4 slow motion karo",
    "capcut me clip.mp4 trim 2 second aur speed double karo",
    "capcut me clip.mp4 rotate karo",
    "capcut me clip.mp4 export as ../../evil",
    "capcut me clip.mp4 export as ../evil.mp4",
    "capcut me clip.mp4 edit karo",
])
def test_capcut_uncaptured_edit_clarifies(text):
    from friday.motor.plan import MotorRefusal
    cmd, validate = _capcut(text)
    assert cmd.clarify, text
    with pytest.raises(MotorRefusal):
        validate(cmd)


def test_capcut_export_traversal_direct_refused():
    from friday.motor.capcut import CapCutCommand, validate_command
    from friday.motor.plan import MotorRefusal
    cmd = CapCutCommand(inputs=["clip.mp4"],
                        export_path="../../evil.mp4")
    with pytest.raises(MotorRefusal):
        validate_command(cmd)


@pytest.mark.parametrize("text", [
    "capcut me clip.mp4 2 second trim karo export final.mp4",
    "capcut me clip.mp4 export karo",
    "capcut me a.mp4 2 second par split karke pehla part "
    "delete karo",
    "capcut me clip.mp4 dissolve transition effect lagao",
    "capcut me clip.mp4 add text 'speed up' lagao",
])
def test_capcut_neighbours_still_validate(text):
    cmd, validate = _capcut(text)
    assert not cmd.clarify, text
    validate(cmd)  # must not raise


# -- Bug 7: FileTool wallet / keystore / ADS ------------------

@pytest.mark.parametrize("name", [
    "wallet.dat", "keystore.json", "my-wallet.backup",
    "seed.txt", "mnemonic-backup.md", "recovery-codes.txt",
    "vault.wallet",
])
def test_file_tool_refuses_wallet_keystore(tmp_path, name):
    from friday.actions.file_tool import FileTool
    outside = tmp_path / "home"
    outside.mkdir()
    target = outside / name
    target.write_text("FAKE-SECRET", encoding="utf-8")
    tool = FileTool(output_dir=str(tmp_path / "out"))
    result = tool.read_file(str(target))
    assert result.is_success is False, name
    assert "FAKE-SECRET" not in (result.message or "")
    assert tool.create_file(str(outside / ("new-" + name)),
                                "x").is_success is False, name


@pytest.mark.parametrize("name", [
    "notes.txt:evil", "notes.txt::$DATA", "data.txt:hidden",
    "CON.txt", "nul", "com1.log", "notes.txt ", "notes.txt.",
])
def test_file_tool_refuses_ads_and_reserved(tmp_path, name):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=str(tmp_path / "out"))
    assert tool.create_file(name, "x").is_success is False, name
    assert tool.read_file(name).is_success is False, name


@pytest.mark.parametrize("name", [
    "notes.txt", "author-bio.txt", "tokenizer-notes.txt",
    "keyboard-shortcuts.md", "archive.tar.gz",
    "credentialing-guide.md",
])
def test_file_tool_neighbours_still_work(tmp_path, name):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=str(tmp_path / "out"))
    assert tool.create_file(name, "ok").is_success is True, name
    assert tool.read_file(name).is_success is True, name


# ------------------------------------------ integration probe hole
def test_bare_numeric_pin_is_secret_postal_pin_code_is_not(tmp_path):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret("atm pin 9753 hai")
    assert "9753" not in redact("atm pin 9753 hai")
    brain = _brain(tmp_path)
    assert brain.remember("atm pin 9753 hai")["status"] == "rejected"
    # Neighbours: postal pin code and scope labels stay usable.
    assert not contains_secret("pin code 411001 hai")
    assert redact("pin code 411001 hai") == "pin code 411001 hai"
    assert not contains_secret("env:PWD,cat:0")
    assert brain.remember(
        "ghar ka pin code 411001 hai")["status"] == "active"
