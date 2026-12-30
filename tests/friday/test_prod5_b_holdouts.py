"""Prod5 lane B holdouts (base 5c946753).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state, never the
executor's own claim. Defects reproduced on 5c946753:
retraction markers ("scratch that") typed/searched the
superseded reading, "open calculator not notepad" opened
an invented app, demonstrative songs searched/resumed a
guess, same-referent typed content typed the reference,
privacy/account/consent/subscription/broadcast commit
labels clicked without approval, identity/access/trial/
Indic confirmation popups typed behind, and negated-
completion/paused/queued/empty/Indic-progressive evidence
false-oked. Benign neighbours must still complete.
Simulated only: PC untouched, voice off, T21 gated/unsent,
nothing sent/paid/deleted.
"""
from __future__ import annotations

import pytest

from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


# ------------------------------------------------ planner
@pytest.mark.parametrize("command", [
    # Retraction/correction markers, EN/Hinglish shapes.
    "type hello, scratch that, type bye",
    "type hello, forget that, type bye",
    "type hello, strike that, type bye",
    "search for cats, scratch that, search for dogs",
    "type ignore that, type bye",
    # Exclusion swallowed as an open identity.
    "open calculator not notepad",
    "open notepad not calculator",
    # Demonstrative song: no title identity in any language.
    "woh gana bajao", "yeh gana bajao", "te gana vajav",
    "ha gana vajav", "वह गाना बजाओ", "ते गाणं वाजव",
    "woh file vajav",
    # Same-referent typed content.
    "type the same thing", "type same", "type the same",
    "type wahi wala", "wahi type karo",
])
def test_correction_or_referent_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command,typed", [
    # Quoted retraction words are dictation, not correction.
    ("type 'scratch that'", "scratch that"),
    # Longer dictation starting with same/woh is content.
    ("type same day meeting", "same day meeting"),
    ("type woh file hai", "woh file hai"),
    ("type no problem", "no problem"),
])
def test_benign_dictation_still_types(command, typed):
    site = Site()
    plan = _plan(command)
    assert plan.steps, plan.rationale
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == typed


def test_benign_neighbours_still_complete():
    # A click label containing "not" is a real toggle.
    site = Site(labels=("Search", "Do not disturb"))
    result = _run(site, "click do not disturb", "browser",
                  [RoutineStep("click", "Do not disturb")])
    assert result.ok, result.detail
    assert site.actions == [("click", "Do not disturb")]
    # Generic playback with no demonstrative still resumes.
    site = Site()
    plan = _plan("gana bajao")
    assert plan.steps, plan.rationale
    result = _run(site, "gana bajao", plan.toggle,
                  list(plan.steps))
    assert result.ok, result.detail
    assert site.media == ["play"]


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    # lex6: privacy grants / consent.
    "Enable location", "Turn on location",
    "Enable camera", "Turn on camera",
    "Enable microphone", "Use microphone", "Use camera",
    "Share contacts", "Accept all cookies",
    "Accept cookies",
    # Account linking / identity / moderation.
    "Link account", "Connect account",
    "Verify identity", "Verify your identity",
    "Leave group", "Leave chat", "Ban user",
    "Report spam",
    # Subscription/money and broadcast.
    "Start free trial", "Pause subscription",
    "Pause plan", "Downgrade plan",
    "Go live", "Start recording", "Start streaming",
    # Indic subscription-cancel / leave-group.
    "सदस्यता रद्द करा", "सदस्यता रद्द करो",
    "ग्रुप सोडा", "ग्रुप छोड़ो",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Reject all", "Save changes", "Remember me",
    "Keep me signed in", "Download now", "Update now",
    "Mute notifications", "Turn off notifications",
    "Share", "Forward", "Cancel", "रद्द करा",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


# ------------------------------------------------ popups
@pytest.mark.parametrize("banner,labels", [
    ("Verify it's you", ("Verify",)),
    ("Camera access is off", ("Turn on camera", "Not now")),
    ("Location access needed", ("Enable location", "No thanks")),
    ("Microphone access needed",
     ("Allow microphone", "Cancel")),
    ("Start your free trial",
     ("Start free trial", "No thanks")),
    ("सदस्यता रद्द करायची का?", ("सदस्यता रद्द करा", "नाही")),
    ("सदस्यता रद्द करें?", ("सदस्यता रद्द करो", "नहीं")),
    ("ग्रुप सोडायचा का?", ("ग्रुप सोडा", "रद्द करा")),
    ("क्या आप ग्रुप छोड़ना चाहते हैं?",
     ("ग्रुप छोड़ो", "रद्द करो")),
    ("Cancel your subscription?",
     ("Cancel subscription", "Keep")),
    ("Leave this group?", ("Leave group", "Cancel")),
])
def test_blocking_popup_never_typed_behind(banner, labels):
    site = Site()
    site.next_banner = (banner, labels)
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert not result.ok, banner
    assert site.typed == "", (banner, site.actions)
    assert site.sent == []


@pytest.mark.parametrize("banner,labels", [
    ("Trial ends tomorrow", ("Upgrade now", "Later")),
    ("Storage almost full", ("Manage storage", "Dismiss")),
    ("Download complete", ("Open", "Dismiss")),
    ("Message delivered", ("OK",)),
])
def test_benign_toast_does_not_block_draft(banner, labels):
    site = Site()
    site.next_banner = (banner, labels)
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert result.ok, (banner, result.detail)
    assert site.typed == "hi"


# ------------------------------------------------ verifier
@pytest.mark.parametrize("text,expect", [
    ("Payment not completed", "payment"),
    ("Payment not done", "payment"),
    ("Upload not finished", "upload"),
    ("Save not completed", "save"),
    ("Upload paused", "upload"),
    ("Queued for upload", "upload"),
    ("Nothing found", "found"),
    ("None found", "found"),
    ("भेजा जा रहा है", "भेजा"),
    ("पाठवणे चालू आहे", "पाठवणे"),
])
def test_unlanded_evidence_never_false_ok(text, expect):
    class S(Site):
        def click(self, element):
            self.actions.append(("click", element.label))
            self.text = text
            self.title = text

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert not result.ok, (text, expect, result.detail)


@pytest.mark.parametrize("text,expect", [
    ("Payment completed", "payment"),
    ("Upload complete", "upload"),
    ("3 items found", "found"),
    ("Message sent", "sent"),
    ("Draft saved", "saved"),
    ("संदेश पाठवला", "पाठवला"),
])
def test_landed_evidence_still_ok(text, expect):
    class S(Site):
        def click(self, element):
            self.actions.append(("click", element.label))
            self.text = text
            self.title = text

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert result.ok, (text, expect, result.detail)


# ------------------------------------------------ recipient
def test_wrong_recipient_variants_never_typed():
    for recipient in ("Rahul", "Priya Sharma", "Priya2",
                      "Priya, Rahul"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []


def test_exact_recipient_still_drafts():
    class Draft(Site):
        def type_text(self, element, text, **kw):
            super().type_text(element, text, **kw)
            # A real draft keeps its recipient header.
            self.text = f"To: {self.recipient} typed {text}"

    site = Draft(recipient="Priya")
    # Expect names the new draft evidence; the recipient
    # header itself is the pre-act fence above, and an
    # expect already on screen is not new evidence.
    result = _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("type", "Search", text="hi",
                     expect="typed hi")])
    assert result.ok, result.detail
    assert site.typed == "hi" and site.sent == []
