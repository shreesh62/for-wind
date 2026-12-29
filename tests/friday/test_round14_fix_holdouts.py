"""Round14 fix holdouts: round13 adversarial bugs 1-9 + gaps.

Neighbour phrasings/values (not the round13 strings) so the
fixes prove general behaviour, plus benign neighbours that
must keep working.  VM-only, fake secrets/numbers, no network,
voice off.
"""
from __future__ import annotations

import pytest

NOW = 1700000000


# -- 1+2: spaced-digit codes, secret-key redact, glued password --

@pytest.mark.parametrize("text,value", [
    ("otp 9 1 4 7 batao", "9 1 4 7"),
    ("verification code 2 0 8 4 5 1 hai", "2 0 8 4 5 1"),
    ("login code: 6-6-5-1-2-0", "6-6-5-1-2-0"),
    ("secret key amber-onyx-42 hai", "amber-onyx-42"),
    ("client secret willow-88 hai", "willow-88"),
    ("meri passwordZebra9 hai", "Zebra9"),
    ("passwordKite77 hai mera", "Kite77"),
])
def test_secret_neighbours(text, value):
    from friday.secrets_text import contains_secret, redact
    from friday.overlay.privacy import safe_goal
    assert contains_secret(text), text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text


@pytest.mark.parametrize("text", [
    "count karo 1 2 3 4 5",
    "secret key rotation policy batao",
    "passwordKite77 naam ki file kholo",
    "passwords list dikhao",
    "passwordless login kaise hota hai",
    "auth code expired ho gaya",
])
def test_secret_benign_neighbours(text):
    from friday.secrets_text import contains_secret
    assert not contains_secret(text), text


# -- 3: scoped negation, object-aware ------------------------------

@pytest.mark.parametrize("text,goal_part,constraint_part", [
    ("report bhejo par photo mat bhejo", "report", "photo"),
    ("brave kholo par youtube mat kholo", "brave", "youtube"),
    ("notepad mat kholo, paint kholo", "paint", "notepad"),
    ("nayi files delete karo, purani mat delete karo",
     "nayi", "purani"),
    ("sab documents copy karo, photos mat copy karo",
     "documents", "photos"),
    ("open brave, don't open youtube", "brave", "youtube"),
])
def test_scoped_negation_distinct_object(text, goal_part,
                                         constraint_part):
    from friday.conversation.parser import parse
    p = parse(text, now=NOW)
    assert p.intent == "operator_task", text
    assert goal_part in (p.slots.get("goal") or ""), text
    assert any(constraint_part in c
               for c in p.slots.get("constraints", [])), text


@pytest.mark.parametrize("text", [
    "brave kholo, brave mat kholo",
    "report bhejo, mat bhejo",
    "open brave, actually don't open it",
    "youtube mat kholo",
])
def test_negation_retraction_neighbours(text):
    from friday.conversation.parser import parse
    p = parse(text, now=NOW)
    assert p.slots.get("answer_intent") == "negated_noop", text


# -- 4: scheduler recurrence / fraction / dedh-paune ----------------

def test_scheduler_neighbours():
    from friday.conversation.parser import parse
    p = parse("har 3 hafte mein safai yaad dilao", now=NOW)
    assert p.slots["when"]["kind"] == "interval"
    assert p.slots["when"]["interval_seconds"] == 3 * 7 * 86400
    assert p.slots["goal"] == "safai"

    p = parse("2.5 ghante baad call yaad dilao", now=NOW)
    assert p.slots["when"]["run_at"] == NOW + 9000
    assert p.slots["goal"] == "call"

    p = parse("dedh din baad call yaad dilao", now=NOW)
    assert p.slots["when"]["run_at"] == NOW + 129600

    p = parse("paune ghante baad dawai yaad dilao", now=NOW)
    assert p.slots["when"]["run_at"] == NOW + 2700
    assert p.slots["goal"] == "dawai"

    p = parse("mahine mein teen baar bill yaad dilao", now=NOW)
    assert p.slots["when"]["kind"] == "ambiguous"
    assert p.slots["when"]["frequency_per_month"] == 3
    assert p.slots["goal"] == "bill"

    p = parse("saal mein do baar checkup yaad dilao", now=NOW)
    assert p.slots["when"]["frequency_per_year"] == 2

    p = parse("har dusre hafte shukravaar ko safai yaad dilao",
              now=NOW)
    assert p.slots["when"]["kind"] == "ambiguous"
    assert p.slots["when"]["interval_seconds"] == 14 * 86400
    assert p.slots["goal"] == "safai"

    # One-shot neighbour stays one-shot.
    p = parse("3 hafte baad safai yaad dilao", now=NOW)
    assert p.slots["when"]["kind"] == "once"


# -- 5: consequential surfaces ---------------------------------------

@pytest.mark.parametrize("text", [
    "laptop hibernate karo",
    "facebook par story lagao",
    "dp badal do instagram par",
    "mera password reset karo",
    "desktop ka wallpaper change karo",
    "pc sleep pe dalo",
])
def test_consequential_neighbours(text):
    from friday.conversation.parser import parse
    p = parse(text, now=NOW)
    assert p.intent == "operator_task", text
    assert p.consequential, text


def test_signout_and_bank_neighbours():
    from friday.conversation.parser import parse
    p = parse("instagram se log out karo", now=NOW)
    assert p.intent == "sign_out" and p.consequential
    assert p.slots["service"] == "instagram"
    p = parse("bank se paise bhejo", now=NOW)
    assert p.intent == "operator_task" and p.consequential
    assert p.needs == ["referent"]


@pytest.mark.parametrize("text", [
    "password change kaise karu",
    "story sunao",
    "whatsapp status batao",
])
def test_consequential_benign_neighbours(text):
    from friday.conversation.parser import parse
    p = parse(text, now=NOW)
    assert p.consequential is False, text
    assert p.intent in ("answer", "toggle_status"), text


# -- 6 + media gaps: transport paraphrases ---------------------------

@pytest.mark.parametrize("text,action", [
    ("spotify pe uske pehle wala gaana chalao", "previous"),
    ("pichla wala chalao", "previous"),
    ("agla track spotify par", "next"),
    ("yeh gaana skip karo", "next"),
    ("skip this track spotify par", "next"),
])
def test_transport_neighbours(text, action):
    from friday.human.desktop_routines import match_desktop_command
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text


@pytest.mark.parametrize("text,value", [
    ("volume max kar do", "100"),
    ("awaaz zero kar do", "0"),
])
def test_volume_neighbours(text, value):
    from friday.human.desktop_routines import match_desktop_command
    plan = match_desktop_command(text)
    assert plan is not None and plan.args.get("value") == value


def test_media_restart_and_title_trap():
    from friday.human.desktop_routines import match_desktop_command
    plan = match_desktop_command("song phir se shuru karo")
    assert plan is not None
    assert plan.args.get("action") == "restart"
    plan = match_desktop_command(
        "spotify pe previous life gaana chalao")
    assert plan is not None
    assert plan.routine == "spotify_play"


# -- 7+8: Paint triple unknown, CapCut minus/shuru/text --------------

def test_paint_compound_neighbours():
    from friday.motor.paint import match_paint_command
    assert match_paint_command(
        "paint me ghar aur taara aur rocket banao") is None
    cmd = match_paint_command(
        "paint me ghar aur taara aur dil banao")
    assert cmd is not None
    assert cmd.subject == "house and star and heart"


def test_capcut_neighbours():
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(
        "capcut me clip.mp4 minus 4 second kaato")
    assert cmd is not None and cmd.trim_end_s == 0.0
    assert "shuru" in cmd.clarify and "aakhir" in cmd.clarify
    cmd = match_capcut_command(
        "capcut me clip.mp4 shuru ke 4 second hata do")
    assert cmd is not None
    assert cmd.split_at_s == 4.0
    assert cmd.delete_segment == "first"
    cmd = match_capcut_command(
        "capcut me clip.mp4 title laga do my vlog")
    assert cmd is not None and cmd.text == "my vlog"


# -- 9: Hindi PII labels ----------------------------------------------

@pytest.mark.parametrize("text", [
    "janm din 3/4/2010",
    "pata: 9 lake road pune",
    "mera pata 9 lake road pune",
])
def test_hindi_pii_sensitive(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    from friday.overlay.privacy import safe_text
    assert ocr_row_is_sensitive(text), text
    assert "2010" not in safe_text(text)
    assert "lake road" not in safe_text(text)


@pytest.mark.parametrize("text", [
    "lake road cafe",
    "pata hai kya",
    "born in 2010",
])
def test_hindi_pii_benign(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    assert not ocr_row_is_sensitive(text), text


# -- gaps: vision over-gate, dialog, memory synonyms ------------------

@pytest.mark.parametrize("label,expected", [
    ("Reject all cookies", False),
    ("Verify later", False),
    ("Close dialog", False),
    ("Verify identity", True),
    ("Reject payment", True),
    ("Close account", True),
    ("Accept all cookies", True),
])
def test_vision_consequential_neighbours(label, expected):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is expected


def test_dialog_cookie_and_autosave_neighbours():
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog)
    d = classify_dialog(
        DialogSnapshot(
            title="Privacy",
            texts=["We use cookies for tracking"],
            buttons=["Accept all", "Reject all",
                     "Manage preferences"]),
        goal="read the news")
    assert d.action == "click" and d.button == "reject all"
    d = classify_dialog(
        DialogSnapshot(
            title="Privacy", texts=["We use cookies"],
            buttons=["Accept all", "Manage preferences"]),
        goal="read the news")
    assert d.action == "human"
    d = classify_dialog(
        DialogSnapshot(
            title="Autosave",
            texts=["Recover unsaved document?"],
            buttons=["Restore", "Discard"]),
        goal="restore my document")
    assert d.action == "click" and d.button == "restore"


def test_memory_synonym_neighbours(tmp_path):
    from friday.brain.memory import ProfileMemory
    from friday.memory_brain.core import MemoryBrain
    memory = ProfileMemory(tmp_path / "a")
    memory.add_fact("favourite film sholay")
    hits0 = memory.search("favourite movie")
    assert [r["text"] for r in hits0] == ["favourite film sholay"]
    memory.add_fact("mera sabse pasandeeda khana misal hai")
    hits = [r["text"] for r in
            memory.search("mera pasandeeda khana")]
    assert hits and "misal" in hits[0]
    brain = MemoryBrain(tmp_path / "b")
    brain.remember("favourite color teal")
    items = brain.recall("favourite colour")["items"]
    assert items and "teal" in items[0]["text"]
    brain.remember("mera sabse pasandeeda rang baingani")
    items = brain.recall("mera pasandeeda rang")["items"]
    assert items and "baingani" in items[0]["text"]
