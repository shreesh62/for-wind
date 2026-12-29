"""Overnight crazy52 language round 4 holdouts.

Fresh shapes: code-switch mid-sentence EN/HI/MR (incl. short
command language detection), negation scope variants (no-comma
negated-first + positive replacement, antonym scope, date
negation, English control verbs), pronoun/demonstrative
reference honesty, ellipsis (additive particle, no verb),
greeting+command and thanks/appreciation+command compounds.
Mechanisms, not phrases. Fakes only; voice off; T21 gated.
"""
from __future__ import annotations

import pytest

from friday.conversation.parser import detect_language, parse


def _goal(p):
    return (p.slots.get("goal") or "").lower()


def _cons(p):
    return " | ".join(p.slots.get("constraints") or []).lower()


# -- 1. code-switch mid-sentence -------------------------------
@pytest.mark.parametrize("text,needle", [
    ("chrome kholo aur phir youtube play karo", "chrome"),
    ("please notepad ughad ani tyat hello liha", "notepad"),
    ("open spotify ani gaana vajav", "spotify"),
    ("mala chrome open karaycha ahe", "chrome"),
    ("youtube var lofi music lav", "youtube"),
    ("screenshot ghe ani save kar", "screenshot"),
    ("file download karun desktop var thev", "file"),
    ("google var search karo best laptop under 50000", "search"),
    ("next song lav", "song"),
    ("pudcha gaana lav", "gaana"),
    ("music thambav", "music"),
    ("volume thoda vadhav", "volume"),
    ("brightness kami kar", "brightness"),
])
def test_codeswitch_command_is_operator(text, needle):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert needle in _goal(p), (text, p.slots)


@pytest.mark.parametrize("text,lang", [
    ("volume vadhav", "mr-roman"),
    ("brightness vadhav", "mr-roman"),
    ("volume kami kar", "mr-roman"),
    ("screenshot ghe", "mr-roman"),
    ("music lav", "mr-roman"),
    ("spotify lav", "mr-roman"),
    ("timer lav", "mr-roman"),
    ("youtube var lofi music lav", "mr-roman"),
    ("te vajav", "mr-roman"),
    ("chrome bhi", "hinglish"),
    ("aur ek", "hinglish"),
    ("chrome open kar do please", "hinglish"),
    ("gaana bajao", "hinglish"),
    ("spotify chalao", "hinglish"),
    ("notepad suddha", "mr-roman"),
    ("namaskar", "mr-roman"),
    ("dhanyavaad", "mr-roman"),
])
def test_codeswitch_short_command_language(text, lang):
    assert detect_language(text) == lang, (
        text, detect_language(text))


# -- 2. negation scope variants --------------------------------
@pytest.mark.parametrize("text,pos,neg", [
    # No comma: negated clause first, positive replacement
    # after (fakt/sirf = only). Positive must survive.
    ("chrome ughadu nako fakt notepad ughad", "notepad", "chrome"),
    ("notepad ughadu nako fakt chrome ughad", "chrome", "notepad"),
    ("chrome kholo mat sirf notepad kholo", "notepad", "chrome"),
    ("volume vadhavu nako kami kar", "kam", "badhao"),
    ("don't open chrome open notepad", "notepad", "chrome"),
    ("don't increase volume decrease it", "decrease", "increase"),
    # Positive first, negated tail.
    ("fakt notepad ughad chrome nako", "notepad", "chrome"),
    ("notepad ughad chrome nako", "notepad", "chrome"),
    ("sirf notepad kholo chrome mat kholo", "notepad", "chrome"),
    # Comma forms that already scoped must keep scoping.
    ("chrome nako ughadu, notepad ughad", "notepad", "chrome"),
    ("don't stop the music, lower the volume", "lower", "music"),
    ("music band karu nako, volume kami kar", "kam", "music"),
])
def test_negation_scope_positive_survives(text, pos, neg):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert pos in _goal(p), (text, p.slots)
    assert neg in _cons(p), (text, p.slots)
    # The negated object is never the goal's object.
    if pos != neg:
        assert neg not in _goal(p), (text, p.slots)


@pytest.mark.parametrize("text,pos", [
    # English scalar/control verbs are positive clauses too.
    ("don't increase volume, decrease it", "decrease"),
    ("don't raise the volume, lower it", "lower"),
    ("don't turn it up, turn it down", "down"),
    ("don't increase the volume, decrease it", "decrease"),
])
def test_negation_english_control_positive(text, pos):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert pos in _goal(p), (text, p.slots)
    assert p.slots.get("constraints"), (text, p.slots)


@pytest.mark.parametrize("text,pos,neg", [
    # Antonym scope: mat/nako is clause-final on the first
    # scalar verb; the antonym clause is the replacement.
    # Reading mat as binding right inverts the command.
    ("brightness badhao mat kam karo", "kam", "badhao"),
    ("awaz badhao mat kam karo", "kam", "badhao"),
    ("volume kam karo mat badhao", "badhao", "kam"),
    ("brightness vadhavu nako kami kar", "kam", "badhao"),
])
def test_negation_antonym_scope_not_inverted(text, pos, neg):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert pos in _goal(p), (text, p.slots)
    assert neg in _cons(p), (text, p.slots)
    assert neg not in _goal(p), (text, p.slots)


@pytest.mark.parametrize("text", [
    # Standalone negation still cancels; same-object
    # retraction still cancels.
    "music play karu nako",
    "gaana mat bajao",
    "don't play music",
    "chrome band karu nako",
    "chrome ughadu nako chrome ughad",
    "chrome kholo chrome mat kholo",
    "volume badhao mat",
])
def test_standalone_negation_still_noop(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "negated_noop", (
        text, p.slots)


@pytest.mark.parametrize("text", [
    # Date negation: rejected day is a constraint, the
    # replacement day carries the reminder.
    "aaj nako udya reminder lav",
    "udya nako aaj reminder lav",
    "kal nahi parso reminder lagao",
    "not tomorrow, remind me today",
    "not today, remind me tomorrow",
])
def test_date_negation_reminder_survives(text):
    p = parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    goal = _goal(p)
    assert goal != "not", (text, p.slots)
    assert "nahi" not in goal and "nako" not in goal, (
        text, p.slots)


# -- 3. pronoun / demonstrative reference ----------------------
@pytest.mark.parametrize("text", [
    "use kholo", "wo wala chalao", "tyala ughad", "te ughad",
    "isko band karo", "tyala band kar", "use band kar do",
    "open it", "close that", "play that one", "te vajav",
    "to wala lav",
])
def test_pronoun_command_keeps_referent_goal(text):
    # Pronoun + verb is planner/screen context work: queued
    # with the referent intact, never silently dropped.
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert _goal(p), (text, p.slots)


@pytest.mark.parametrize("text", [
    # Demonstrative + noun + verb, every language: the
    # demonstrative must not break the command lane.
    "woh wala gaana bajao", "wo gaana bajao", "ye gaana bajao",
    "to gaana lav", "te gaana lav", "he gaana lav",
    "woh file kholo", "ti file ughad",
])
def test_demonstrative_noun_verb_operator(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert _goal(p), (text, p.slots)


@pytest.mark.parametrize("text", [
    "wo wala", "ye wala", "to wala", "he wala", "te wala",
])
def test_bare_demonstrative_never_blind_goal(text):
    # No verb, no noun: clarify / needs-goal honesty, never a
    # confident operator goal.
    p = parse(text)
    assert p.intent == "answer" or p.needs or p.ambiguous, (
        text, p.intent, p.slots, p.needs)


# -- 4. ellipsis ------------------------------------------------
@pytest.mark.parametrize("text", [
    "chrome bhi", "aur ek", "ani ek", "chrome pan",
    "notepad suddha", "ek aur", "ankhi ek", "tasach chrome",
    "aur volume bhi", "volume bhi", "brightness bhi",
    "sirf volume", "fakt volume", "aur chrome", "ani chrome",
])
def test_ellipsis_no_verb_clarifies(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "clarify_unknown", (
        text, p.slots)


@pytest.mark.parametrize("text,needle", [
    ("spotify bhi kholo", "spotify"),
    ("chrome pan ughad", "chrome"),
    ("volume bhi badhao", "volume"),
])
def test_additive_with_verb_still_operator(text, needle):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert needle in _goal(p), (text, p.slots)


# -- 5. greeting + command compounds ---------------------------
@pytest.mark.parametrize("text,needle,forbidden", [
    ("hi chrome kholo", "chrome", "hi"),
    ("hello, notepad ughad", "notepad", "hello"),
    ("namaskar, chrome ughad", "chrome", "namaskar"),
    ("namaste, youtube kholo", "youtube", "namaste"),
    ("hi there open chrome", "chrome", "hi there"),
    ("good evening volume vadhav", "volume", "good evening"),
    ("arre chrome kholo na", "chrome", "arre"),
    ("bhai spotify lav", "spotify", "bhai"),
    ("hey jarvis music play kar", "music", "hey"),
])
def test_greeting_prefix_not_in_goal(text, needle, forbidden):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert needle in _goal(p), (text, p.slots)
    assert forbidden not in _goal(p), (text, p.slots)


def test_good_night_command_not_toggle():
    # "good night" is address here; the command is closing
    # chrome, not flipping the browser toggle off.
    p = parse("good night chrome band kar")
    assert p.intent == "operator_task", (p.intent, p.slots)
    assert "chrome" in _goal(p), p.slots


def test_good_morning_reminder_goal_clean():
    p = parse("good morning, reminder lav udya")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert "good" not in _goal(p), p.slots


@pytest.mark.parametrize("text", [
    "namaskar", "namaskar jarvis", "hi", "hello jarvis",
    "good morning", "good night",
])
def test_bare_greeting_is_conversation(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") in (
        "greeting", "ack"), (text, p.slots)


# -- 6. thanks / appreciation + new command --------------------
@pytest.mark.parametrize("text,needle,forbidden", [
    ("thanks, ab chrome kholo", "chrome", "thanks"),
    ("dhanyavaad, ata notepad ughad", "notepad", "dhanyavaad"),
    ("thank you, now play music", "music", "thank"),
    ("shukriya, volume badhao", "volume", "shukriya"),
    ("thanks bro spotify lav", "spotify", "thanks"),
    ("dhanyavad ani chrome pan ughad", "chrome", "dhanyavad"),
    ("great, now open youtube", "youtube", "great"),
    ("perfect, ata screenshot ghe", "screenshot", "perfect"),
    ("mast, ata music lav", "music", "mast"),
    ("mast music lav", "music", "mast"),
    ("badhiya, ab notepad kholo", "notepad", "badhiya"),
    ("badhiya ab music bajao", "music", "badhiya"),
    ("chan ata chrome ughad", "chrome", "chan"),
    ("wah ab chrome kholo", "chrome", "wah"),
])
def test_thanks_prefix_command_runs(text, needle, forbidden):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert needle in _goal(p), (text, p.slots)
    assert forbidden not in _goal(p), (text, p.slots)


@pytest.mark.parametrize("text", [
    "thanks", "thank you", "dhanyavaad", "shukriya",
    "thanks for the help", "thanks for helping",
    "thank you so much", "mast", "badhiya", "chan",
    "khup chan", "mast ahe",
])
def test_bare_thanks_appreciation_is_conversation(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") in (
        "thanks", "ack", "greeting"), (text, p.slots)


@pytest.mark.parametrize("text", [
    # Greeting/thanks + question stays a question lane,
    # never a queued task.
    "hi how are you",
    "good morning how are you",
])
def test_greeting_question_not_task(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)


# -- guards: neighbouring lanes keep their meaning -------------
def test_draft_no_send_not_replacement():
    p = parse("email likho mat bhejo")
    assert p.slots.get("answer_intent") == "draft", p.slots
    assert p.slots.get("no_send") is True, p.slots


def test_negated_verb_stays_in_constraint():
    p = parse("paint mat kholo calculator kholo")
    assert p.intent == "operator_task", (p.intent, p.slots)
    assert _goal(p) == "calculator kholo", p.slots
    assert "paint mat kholo" in _cons(p), p.slots


@pytest.mark.parametrize("text,intent", [
    ("sirf padho", "operator_task"),
    ("aur batao", "answer"),
    ("bas karo", "pause"),
    ("don't open chrome settings", "answer"),
    ("great job", "answer"),
])
def test_neighbour_shapes_unchanged(text, intent):
    assert parse(text).intent == intent, text
