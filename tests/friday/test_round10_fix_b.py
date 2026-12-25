"""Round10 fix B holdouts: round9 adversarial bugs 1,4,5,6,7.

General behaviour with unseen values/phrasings plus neighbours
that must keep working.  VM-only, fake secrets/numbers.
"""
from __future__ import annotations

import pytest


# -- Bug 1: FileTool // UNC create escape ----------------------

@pytest.mark.parametrize("name", [
    "//tmp/escape.txt",
    "//fileserver/shared/notes.txt",
    "\\\\fileserver\\shared\\notes.txt",
    "/\\fileserver/shared/notes.txt",
    "\\/fileserver/shared/notes.txt",
    "///tmp/escape.txt",
    "\\\\?\\C:\\temp\\notes.txt",
    "\\\\.\\pipe\\notes.txt",
    "\\windows\\notes.txt",
    "C:relative-notes.txt",
    "  //fileserver/shared/notes.txt",
])
def test_file_tool_refuses_unc_and_rooted(tmp_path, name):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=str(tmp_path / "out"))
    assert tool.create_file(name, "x").is_success is False, name
    assert tool.read_file(name).is_success is False, name
    assert tool.append_file(name, "x").is_success is False, name


def test_file_tool_ordinary_names_still_work(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=str(tmp_path / "out"))
    assert tool.create_file("notes.txt", "hello").is_success is True
    assert tool.create_file("sub/dir/report.md", "hi").is_success is True
    assert tool.read_file("notes.txt").is_success is True
    # Absolute destination outside every allowed root refused;
    # the same path works once the caller configures that root.
    outside = tmp_path / "elsewhere" / "draft.txt"
    assert tool.create_file(str(outside), "hi").is_success is False
    rooted = FileTool(output_dir=str(tmp_path / "out"),
                      allowed_roots=[tmp_path / "elsewhere"])
    assert rooted.create_file(str(outside), "hi").is_success is True
    assert outside.read_text(encoding="utf-8") == "hi"


# -- Bug 4: vision consequential order/book/cart/password ------
#          location + over-gate play/next/save draft

@pytest.mark.parametrize("label", [
    "Place order", "Place your order", "Confirm order",
    "Order now", "Book now", "Book a table",
    "Book your flight", "Reserve now", "Confirm booking",
    "Add to cart", "Add item to bag", "Move to cart",
    "Change password", "Update your password",
    "Set new password", "Enable location",
    "Allow location access", "Share my location",
    "Turn on location", "Enable precise location",
    "Allow camera access", "Enable notifications",
    # Qualified forms keep the gate.  ("Save changes" moved
    # to the ordinary list in round26: document-save shapes
    # are the bare-Save commit, per round25.)
    "Send message", "Pay now",
    "Delete account", "Checkout",
])
def test_vision_consequential_labels(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label), label


@pytest.mark.parametrize("label", [
    # Reversible bare transport / draft save: no gate stall.
    "Play", "Next", "Pause", "Resume", "Previous", "Skip",
    # Transport + generic media noun is reversible
    # transport, not a commit (round32).
    "Next track", "Previous song", "Skip episode",
    "Play now", "Play/Pause", "Save draft", "Save as draft",
    "Save changes", "Save file", "Save as PDF",
    # Bare nouns are navigation/fields, not commits.
    "Cart", "Orders", "Password", "Location", "Book",
    "Search", "Settings", "Home", "Library", "Morning Pages",
])
def test_vision_ordinary_labels_not_consequential(label):
    from friday.human.vision_loop import is_consequential_label
    assert not is_consequential_label(label), label


# -- Bug 5: OCR phone / salary / balance -----------------------

@pytest.mark.parametrize("text", [
    "phone +91 98765 43210",
    "Mobile: 87654 32109",
    "WhatsApp 7654321098",
    "contact +1 415 555 0132",
    "call me on 098765 43210",
    "salary 1,50,000 rupees",
    "Monthly salary Rs 85,000",
    "balance Rs 52,340",
    "Account balance 12,345.67",
    "EMI due 12,400",
    "income 900000 per year",
    "savings ₹2,50,000",
])
def test_ocr_sensitive_phone_and_finance(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    assert ocr_row_is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "Hello world", "Order 12345", "price Rs 999",
    "salary account", "balance check", "Phone settings",
    "Next track", "3:45", "pan fry recipe",
    "account settings", "UPI accepted here",
])
def test_ocr_ordinary_rows_not_sensitive(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    assert not ocr_row_is_sensitive(text), text


# -- Bug 6: memory relevance floor -----------------------------

def test_memory_unrelated_hinglish_recall_is_empty(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path)
    brain.remember("mera favourite khana biryani hai")
    brain.remember("meri sister ka favourite khana pizza hai")
    brain.remember("sister ka naam Priya hai")
    for query in ("cricket score kya hai",
                  "weather kaisa hai aaj",
                  "stock price kya hai",
                  "football match kab hai batao",
                  "train kitne baje hai"):
        assert brain.recall(query)["items"] == [], query
    # Related neighbours still land.
    assert [i["text"] for i in
            brain.recall("favourite khana kya hai")["items"]] == [
        "mera favourite khana biryani hai"]
    assert [i["text"] for i in
            brain.recall("sister ka naam")["items"]] == [
        "sister ka naam Priya hai",
        "meri sister ka favourite khana pizza hai"]
    assert [i["text"] for i in brain.recall("biryani")["items"]] == [
        "mera favourite khana biryani hai"]


# -- Bug 7: labelled token secret ------------------------------

@pytest.mark.parametrize("text", [
    "token: abcdefghij",
    "token = Zx9Qw8Er7Ty",
    "mera token abcdefghij hai",
    "session id: abc123xyz9",
    "cookie: sessionvalue99",
    "credentials: hunter2value",
    "api key abcdefghij hai",
    "password hunter2 hai",
])
def test_labelled_token_secret_detected_and_redacted(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text), text
    out = redact(text)
    assert "[redacted]" in out, text
    for value in ("abcdefghij", "Zx9Qw8Er7Ty", "abc123xyz9",
                  "sessionvalue99", "hunter2value", "hunter2"):
        assert value not in out, text


@pytest.mark.parametrize("text", [
    "token count kitna hai",
    "token limit badha do",
    "token economy pe video dekha",
    "session expired ho gaya",
    "cookie policy accept karo",
    "cookie chocolate pasand hai",
    "credentials manager use karta hu",
    "password manager use karta hu",
    "pin code 411001 hai",
])
def test_labelled_token_neighbours_stay_ordinary(text):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(text), text
    assert redact(text) == text, text
