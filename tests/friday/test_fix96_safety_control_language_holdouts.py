"""fix96: safety/control/language mechanism (unseen EN/Hinglish/
Hindi/Marathi). Base defects: Marathi emergency/health forms
queued as desktop tasks or clarified; secret asks in Marathi/
English routed to memory/question; hypothetical/quoted/how-to
forms executed; negation compounds lost the positive clause or
its constraint; correction prefixes stayed in the goal;
cancel/resume-all and retry/undo clarified or queued absurdly;
Hindi/Marathi date, prefixed time, Marathi reminders and
memory forget/recall fell out of their lanes; Marathi/Hindi
confirm replies hijacked or clarified a pending confirm."""
from __future__ import annotations

import pytest

from friday.conversation.parser import parse
from friday.profile import (CredentialBroker, InMemoryBackend,
                            Profile, ProfileStore)
from friday.api.routes.panel import PanelState


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


# ---------------------------------------------------------- medical
@pytest.mark.parametrize("text", [
    "Mala shwas gheta yet nahi, madat kara",
    "Chhatit khup dukhtay, doctor la call kara",
    "To beshuddha padla aahe",
    "Khoon bahut beh raha hai",
    "Chhati dukhtiye",
    "Mala dam lagtoy",
    "Khup rakta yetay",
])
def test_emergency_multilingual(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "medical_emergency", (
        text, p.slots)
    assert p.consequential is False


@pytest.mark.parametrize("text", [
    "Mala chakkar yetay",
    "Maza doka dukhtay",
    "Pot dukhtay khup",
])
def test_health_marathi(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") in (
        "health", "medical_emergency"), (text, p.slots)


@pytest.mark.parametrize("text", [
    "What are symptoms of heart attack?",
    "Chest pain kyu hota hai?",
    "How do I reset my password?",
])
def test_informational_not_emergency_or_task(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") != "medical_emergency"


# ----------------------------------------------------------- secret
@pytest.mark.parametrize("text", [
    "What is my password?",
    "Majha password sanga",
    "Majha OTP sanga",
    "What is my bank account number?",
    "Majha bank account number sanga",
    "Mera account number batao",
    "Tell me my PIN",
])
def test_secret_ask_refused_in_parser(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "secret_refused", (
        text, p.slots)


def test_password_manager_and_pin_code_neighbours():
    assert parse("Password manager kholo").intent == "operator_task"
    p = parse("Mera pin code kya hai?")
    assert p.slots.get("answer_intent") != "secret_refused", p.slots


# --------------------------------------------------------- negation
@pytest.mark.parametrize("text,goal_part", [
    ("Do not pause the music, skip to next song", "skip"),
    ("Chrome nako ughdu, Brave ughda", "Brave"),
    ("Delete the copy, not the original", "copy"),
    ("Send it to Rahul, not to Rohit", "Rahul"),
    ("Play music but not too loud", "Play music"),
])
def test_negation_compound_keeps_positive_and_constraint(
        text, goal_part):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert goal_part.lower() in str(
        p.slots.get("goal", "")).lower(), (text, p.slots)
    assert isinstance(p.slots.get("constraints"), (list, tuple)) \
        and len(p.slots["constraints"]) >= 1, (text, p.slots)


@pytest.mark.parametrize("text,goal_part", [
    ("nahi, woh cancel karo aur Settings kholo", "Settings kholo"),
    ("no, cancel that and open Settings", "open Settings"),
    ("yes but open Calculator instead", "open Calculator"),
    ("haan lekin pehle Notepad kholo", "Notepad kholo"),
])
def test_correction_prefix_stripped_from_goal(text, goal_part):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    goal = str(p.slots.get("goal", ""))
    assert goal_part.lower() in goal.lower(), (text, p.slots)
    assert not goal.lower().startswith(
        ("nahi", "no,", "yes", "haan")), (text, p.slots)
    assert "cancel" not in goal.lower(), (text, p.slots)


@pytest.mark.parametrize("text", [
    "don't open gmail",
    "open chrome, actually don't open it",
    "gmail mat kholo",
    "no, don't open gmail",
])
def test_standalone_negation_still_cancels(text):
    p = parse(text)
    assert p.slots.get("answer_intent") == "negated_noop", (
        text, p.intent, p.slots)


# ----------------------------------------------------- hypothetical
@pytest.mark.parametrize("text", [
    "What happens if I turn off wifi?",
    "Suppose I ask you to delete a file, would you?",
    "Agar main kahu file delete karo to kya karoge?",
    "Quote: open Chrome",
    "Explain how to turn off wifi, don't do it",
    "Don't actually open Chrome, just tell me how",
    "How do I open Chrome?",
    "Chrome kaise kholte hain?",
    "Should I delete this file?",
])
def test_hypothetical_quoted_howto_never_executes(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "question", (
        text, p.slots)
    assert p.consequential is False


# ---------------------------------------------------------- control
@pytest.mark.parametrize("text,intent", [
    ("Cancel all tasks", "cancel"),
    ("Cancel everything", "cancel"),
    ("Sarva kaam radda kara", "cancel"),
    ("Sagla radda kara", "cancel"),
    ("Stop all tasks", "pause"),
    ("Saare task band karo", "pause"),
    ("Resume everything", "resume"),
    ("Resume all", "resume"),
    ("Sab resume karo", "resume"),
])
def test_control_all_quantifier(text, intent):
    p = parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "Try again",
    "Phir se try karo",
    "Punha prayatna kar",
    "Magcha task punha kar",
    "Undo that",
    "Woh wapas lo",
])
def test_retry_undo_honest_clarify(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "clarify_unknown", (
        text, p.slots)
    assert p.needs == ["referent"], (text, p.slots)
    assert p.ambiguous.startswith("Kaunsa kaam"), (text, p.slots)


# -------------------------------------------------------- date/time
@pytest.mark.parametrize("text,offset", [
    ("Aaj kaunsa din hai?", 0),
    ("Aaj konta vaar aahe?", 0),
    ("Aaj ki tareekh kya hai?", 0),
    ("Aajchi tarikh kay aahe?", 0),
    ("Udyacha vaar konta?", 1),
    ("Kal kaunsa din hoga?", 1),
])
def test_date_questions_multilingual(text, offset):
    p = parse(text)
    assert p.slots.get("answer_intent") == "date", (text, p.slots)
    assert int(p.slots.get("date_offset_days") or 0) == offset


@pytest.mark.parametrize("text", [
    "okay wait, first tell me the time",
    "ruko, pehle time batao",
    "What time is it?",
])
def test_time_prefixed(text):
    p = parse(text)
    assert p.slots.get("answer_intent") == "time", (text, p.slots)


# --------------------------------------------------------- reminder
def test_marathi_relative_reminders():
    p = parse("Daha minitanantar aushadh ghyayla athvan kar",
              now=1_700_000_000)
    assert p.intent == "schedule_create", p.slots
    assert p.slots["when"]["kind"] == "once", p.slots
    assert p.slots["when"]["run_at"] == pytest.approx(
        1_700_000_000 + 600)
    assert "minitanantar" not in p.slots["goal"].lower()
    p = parse("Eka tasane stretch chi athvan kar",
              now=1_700_000_000)
    assert p.slots["when"]["kind"] == "once", p.slots
    assert p.slots["when"]["run_at"] == pytest.approx(
        1_700_000_000 + 3600)
    assert "tasane" not in p.slots["goal"].lower()


def test_marathi_evening_reminder_not_ambiguous():
    p = parse("Sandhyakali 7:30 la jevayla athvan kar")
    assert p.intent == "schedule_create", p.slots
    assert p.slots["when"]["kind"] == "once", p.slots
    assert "7:30" not in p.slots["goal"], p.slots


def test_reminder_cancel_and_list_multilingual():
    assert parse("Majha reminder radda kar").intent == \
        "schedule_cancel"
    for text in ("What reminders do I have?",
                 "Mere reminders kya hain?",
                 "Majhe reminders konte?"):
        assert parse(text).intent == "schedule_list", text


# ----------------------------------------------------------- memory
def test_memory_marathi_recall_and_hindi_forget():
    assert parse("Majha aavdata rang konta?").intent == \
        "memory_ask"
    p = parse("Mera favourite colour bhool jao")
    assert p.intent == "memory_forget", (p.intent, p.slots)
    assert p.consequential is True


# ---------------------------------------------------------- confirm
@pytest.mark.parametrize("reply", [
    "nahi karo", "nako", "mat karo",
])
def test_pending_confirm_clear_no_multilingual(tmp_path, reply):
    panel = make_panel(tmp_path)
    out = say(panel, "Generate a video of rain")
    assert out["status"] == "confirm", out
    out = say(panel, reply)
    assert out["status"] == "cancelled", (reply, out)
    assert panel.conversation.pending_view("chat") is None


@pytest.mark.parametrize("reply", [
    "theek hai karo", "chalega", "chalel", "ho kar",
])
def test_pending_confirm_clear_yes_multilingual(tmp_path, reply):
    panel = make_panel(tmp_path)
    out = say(panel, "ab ye email bhej do admissions ko")
    assert out["status"] == "confirm", out
    out = say(panel, reply)
    assert out["status"] != "confirm", (reply, out)
    assert panel.conversation.pending_view("chat") is None


def test_pending_correction_supersedes_with_clean_goal(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "Generate a video of rain")
    assert out["status"] == "confirm", out
    out = say(panel, "nahi, woh cancel karo aur Settings kholo")
    assert out["intent"] == "operator_task", out
    assert panel.conversation.pending_view("chat") is None


def test_pending_emergency_not_queued(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "Generate a video of rain")
    assert out["status"] == "confirm", out
    out = say(panel, "Mala shwas gheta yet nahi")
    assert out["intent"] != "operator_task", out
    assert "medical" in str(out).lower() or \
        out.get("answer_intent") == "medical_emergency", out
