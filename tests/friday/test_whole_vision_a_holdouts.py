"""Whole-vision lane A holdouts: self-awareness routing and
exact end-state evidence verdicts.

Reproduced on 783dbfa2 before fix:
- "what are you doing right now" answered as identity (the
  identity pattern "what are you" shadowed the status pattern).
- Capability-scope questions ("can you control any app",
  "do you work in the background", "can you hear me") routed
  to the operator as laptop tasks instead of being answered
  from the capability registry.
- "what's on my screen" answered with an empty answer instead
  of acting (perception fetch).
- EvidenceVerdict.ok was True for negated/inconclusive
  evidence ("not actually sent", "delivery not confirmed",
  "cannot verify result", "login wall appeared", ...).
"""
from friday.self_awareness import decide
from friday.human.executor_core import EvidenceVerdict


# -- status vs identity -------------------------------------------

def test_what_are_you_doing_is_status_not_identity():
    for text in ("what are you doing",
                 "what are you doing right now",
                 "what are you doing?"):
        d = decide(text)
        assert d.mode == "answer" and d.intent == "status", text


def test_identity_still_identity():
    for text in ("what are you", "who are you"):
        d = decide(text)
        assert d.mode == "answer" and d.intent == "identity", text


# -- capability-scope questions answer, concrete requests act -----

def test_capability_scope_questions_answer():
    for text in ("can you control any app on my pc",
                 "can you do anything on my laptop",
                 "can you work in the background while i work",
                 "do you work in background",
                 "can you work anywhere on my screen",
                 "are you able to control any window"):
        d = decide(text)
        assert d.mode == "answer", (text, d)


def test_self_faculty_questions_answer():
    for text in ("can you hear me", "can you speak",
                 "are you listening", "can you see"):
        d = decide(text)
        assert d.mode == "answer", (text, d)


def test_concrete_requests_still_act():
    for text in ("can you open chrome",
                 "please play a game for me",
                 "can you play chess with me",
                 "open notepad and type hi",
                 "can you send this email for me"):
        d = decide(text)
        assert d.mode == "act", (text, d)


def test_screen_contents_question_acts():
    for text in ("what's on my screen",
                 "what is on my screen right now",
                 "can you see what's on my screen"):
        d = decide(text)
        assert d.mode == "act", (text, d)


# -- exact end-state evidence -------------------------------------

def _ok(evidence):
    return EvidenceVerdict(
        action="click", effect="confirmed",
        evidence=evidence, status="done").ok


def test_negated_or_inconclusive_evidence_never_ok():
    for ev in ("not actually sent",
               "delivery not confirmed by app",
               "recipient did not receive it",
               "message stuck in outbox",
               "still in drafts",
               "send button greyed",
               "target window was wrong one",
               "file saved to wrong folder",
               "old version still shown",
               "spinner still going",
               "login wall appeared",
               "captcha appeared",
               "no response from app",
               "cannot verify result",
               "verification inconclusive",
               "half the items done",
               "queued, will send later",
               "will be sent shortly"):
        assert _ok(ev) is False, ev


def test_real_success_evidence_still_ok():
    for ev in ("sent and verified in thread",
               "message delivered",
               "clicked save; file written and read back",
               "window closed verified",
               "playback started, title matches",
               "typed text present in field",
               "value set to 42 read back",
               "opened app, window foreground",
               "no error; sent and verified"):
        assert _ok(ev) is True, ev
