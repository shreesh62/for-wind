"""Suite24 fix lane A holdouts: negation/correction unseen
variations.  Deep-gaps2 A made wholly negated imperatives
answer-not-act, but it also swallowed stop/cancel/pause
imperatives and correction clauses whose negation only
discards a superseded alternative ("open paint no wait
open notepad", "mom ko nahi dad ko hi bhejo", Marathi
"पेंट नाही नोटपॅड उघड"), losing the corrected positive
goal in compounds.  Pure negation and hypothetical /
capability questions must still answer, never act, and a
gated corrected recipient must still reach confirm.

Fakes/tmp only; voice off, T21 gated, no sends executed.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_DRY_RUN", "1")


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")


def make_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    try:
        store.create(profile)
    except FileExistsError:
        pass
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


def base_goals(panel):
    return [t["goal"].split(" (constraint")[0]
            for t in panel.progress.snapshot()["tasks"]]


# ---- stop / pause / cancel imperatives are actions --------
@pytest.mark.parametrize("text", [
    # English
    "stop the timer", "pause the video", "cancel the reminder",
    "turn off bluetooth", "stop the alarm",
    # Hinglish
    "gaana pause karo", "video band karo", "download rok do",
    "music stop karo", "timer cancel karo",
    # Hindi (Devanagari)
    "गाना बंद करो", "वीडियो रोको", "डाउनलोड रद्द करो",
    # Marathi (Devanagari)
    "गाणे बंद कर", "व्हिडिओ थांबव", "डाउनलोड थांबव",
])
def test_stop_pause_cancel_imperatives_act(text):
    from friday.conversation.parser import parse
    from friday.self_awareness import decide
    assert decide(text).mode == "act", text
    p = parse(text)
    assert p.intent != "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") != "negated_noop", text


@pytest.mark.parametrize("text,want", [
    ("gaana band karo aur calculator kholo",
     ["gaana band karo", "calculator kholo"]),
    ("गाणे बंद कर आणि कॅल्क्युलेटर उघड",
     ["gaane band karo", "कॅल्क्युलेटर kholo"]),
])
def test_stop_imperative_compound_queues_both(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, base_goals(panel))


# ---- corrections keep the corrected positive goal ---------
@pytest.mark.parametrize("text,want", [
    # no-wait / wait / sorry / instead (English)
    ("open paint no wait open notepad and play song",
     ["open notepad", "play song"]),
    ("instead of paint open notepad and play song",
     ["open notepad", "play song"]),
    # nahi correction, verb-final (Hinglish)
    ("paint kholo nahi notepad kholo aur gaana bajao",
     ["notepad kholo", "gaana bajao"]),
    ("paint nahi notepad kholo aur gaana bajao",
     ["notepad kholo", "gaana bajao"]),
    ("sorry paint kholo nahi notepad kholo aur gaana bajao",
     ["notepad kholo", "gaana bajao"]),
    ("galat bola notepad kholo aur gaana bajao",
     ["notepad kholo", "gaana bajao"]),
    ("volume 80 karo nahi 40 karo aur gaana bajao",
     ["volume 40 karo", "gaana bajao"]),
    # Marathi: नाही / sodun corrections
    ("पेंट नाही नोटपॅड उघड आणि गाणे वाजव",
     ["नोटपॅड kholo", "gaane bajao"]),
    ("paint sodun notepad ughad ani gaana vajav",
     ["notepad kholo", "gaana vajav"]),
])
def test_correction_supersedes_unseen(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, base_goals(panel))
    assert "nahi karunga" not in out["answer"], out


@pytest.mark.parametrize("text", [
    "no wait, open notepad",
    "arre nahi notepad kholo",
    "sorry open notepad not paint",
    "not paint, notepad kholo",
    "paint mat kholo notepad kholo",
    "पेंट नको नोटपॅड उघड",
    "क्रोम नको कॅल्क्युलेटर उघड",
    "ruko notepad kholo",
    "wait open notepad",
])
def test_correction_single_clause_acts(text):
    from friday.conversation.parser import parse
    from friday.self_awareness import decide
    assert decide(text).mode == "act", text
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ---- gated corrected recipient still confirms -------------
@pytest.mark.parametrize("text,recipient,sibling", [
    ("priya ko nahi rahul ko hi bhejo aur gaana bajao",
     "rahul", "gaana bajao"),
    ("dad ko nahi mom ko hi bhejo aur calculator kholo",
     "mom", "calculator kholo"),
    ("don't send to mom, send to dad and play song",
     "dad", "play song"),
])
def test_correction_gated_recipient_confirms(
        tmp_path, text, recipient, sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert recipient in out["answer"].lower(), out
    assert sibling in base_goals(panel), base_goals(panel)


# ---- pure negation still answers, never acts --------------
@pytest.mark.parametrize("text", [
    "don't open paint",
    "paint mat kholo",
    "पेंट उघडू नको",
    "गाणे वाजवू नको",
    "never send that file",
    "stop opening paint",
    "open paint, actually don't open it",
    "mom ko nahi bhejo",
    "chrome nako kholo",
    "voice chalu karu nako",
    "stop, don't open paint",
    "sorry, don't send that",
])
def test_pure_negation_still_noop(text):
    from friday.conversation.parser import parse
    from friday.self_awareness import decide
    d = decide(text)
    assert d.mode == "answer" and d.intent == "negated_noop", \
        (text, d)
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "negated_noop", text


@pytest.mark.parametrize("text", [
    # No surviving alternative: the negation prohibits the
    # verb itself, in every word order.
    "paint nahi kholo",
    "nahi notepad kholo",
    "not now open paint",
    "do not open delete or mark anything",
])
def test_negation_without_survivor_decide_noop(text):
    from friday.self_awareness import decide
    d = decide(text)
    assert d.mode == "answer" and d.intent == "negated_noop", \
        (text, d)


# ---- hypothetical / capability questions still answer -----
@pytest.mark.parametrize("text", [
    "what happens if you delete that file?",
    "what would happen if you sent that email?",
    "are you able to send an email?",
    "do you know how to open paint?",
])
def test_hypothetical_capability_still_answers(text):
    from friday.self_awareness import decide
    assert decide(text).mode == "answer", text


# ---- scoped prohibition beside a positive still acts ------
def test_scoped_prohibition_compound(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "notepad kholo, paint mat kholo, gaana bajao")
    assert base_goals(panel) == ["notepad kholo", "gaana bajao"], \
        (out, base_goals(panel))


@pytest.mark.parametrize("text", [
    "open notepad but don't delete anything",
    "check my inbox, do not open anything",
    "don't open paint, open notepad",
])
def test_scoped_prohibition_decide_acts(text):
    from friday.self_awareness import decide
    assert decide(text).mode == "act", text
