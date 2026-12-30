"""Prod6 lane B holdouts (base a6d1e58b).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state, never the
executor's own claim. Defects reproduced on a6d1e58b:
hold-on/correction/ek-minute interjections typed, searched
or opened as identities beside the superseded reading,
identity references ("type my name") typed/searched
literally, generic definite targets ("open the app")
opened invented apps, Marathi/Hinglish same-song
demonstratives searched as titles, click exclusions
("save not cancel") clicked as invented labels,
screen-share/account-link/plan-change/invite/admin/sign/
subscription commit labels clicked without approval,
commit-question popups typed behind, and Indic
negated-plural/failure plus incomplete/interrupted/on-hold
evidence false-oked. Benign neighbours must still complete.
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
    # Correction interjections beside a superseded reading.
    "type hello wait no type bye",
    "type hello, hold on, type bye",
    "type hello, hold on a second, type bye",
    "type hello, correction, type bye",
    "type hello, ek minute, type bye",
    "search for cats, hold on, search for dogs",
    "open chrome, no, open firefox",
    "open notepad, correction, open calculator",
    # Identity reference is not literal content: which
    # name/address/password it means lives in memory/screen.
    "type my name", "type my address", "type my email",
    "type my phone number", "type my password",
    "type his name", "type her address", "type your name",
    "type the address", "type the email",
    "mera naam type karo", "mera password type karo",
    "search my name", "search for my name",
    "search my email",
    # Generic definite target has no identity.
    "open the app", "open the application",
    "open the folder", "folder kholo",
    "open the page", "page kholo",
    "open the website", "website kholo",
    "open the document", "click the icon",
    # Same-song demonstratives, Marathi/Hinglish shapes.
    "teech gana vajav", "toch gana vajav",
    "tich gana vajav", "tech gana vajav",
    "usi gana bajao", "same wala gana bajao",
    # Click exclusion swallowed as an invented label.
    "click save not cancel", "click ok not cancel",
    "click yes not no",
])
def test_correction_or_referent_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command,typed", [
    # Quoted interjection/identity words are dictation.
    ("type 'hold on'", "hold on"),
    ("type 'my name'", "my name"),
    # Longer dictation carrying the words is content.
    ("type correction needed", "correction needed"),
    ("type my name is shreesh", "my name is shreesh"),
    ("type hello there", "hello there"),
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
    plan = _plan("click do not disturb")
    assert plan.steps, plan.rationale
    result = _run(site, "click do not disturb", plan.toggle,
                  list(plan.steps))
    assert result.ok, result.detail
    assert site.actions == [("click", "Do not disturb")]
    # Named/generic playback and named surfaces still plan.
    for command in ("gana bajao", "yellow gana bajao",
                    "open documents", "open notepad",
                    "search for cats"):
        plan = _plan(command)
        assert plan.steps, (command, plan.rationale)


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    # Screen sharing is a privacy/broadcast grant.
    "Share screen", "Share my screen", "Share your screen",
    "Turn on screen sharing", "Enable screen sharing",
    "Start screen sharing",
    "स्क्रीन शेअर करा", "स्क्रीन शेयर करो",
    # Account linking with an intervening identity word.
    "Connect bank account", "Link bank account",
    "Link your account", "Connect your bank account",
    "Connect google account",
    # Plan/subscription money commits.
    "Change plan", "Switch plan", "Change subscription",
    "Start subscription", "Renew subscription",
    "सदस्यता सुरू करा", "सदस्यता शुरू करो",
    # Inviting people / granting admin is a social commit.
    "Invite members", "Invite people", "Invite to group",
    "Grant admin", "Make admin", "Add admin",
    "Make Priya an admin",
    # Signing and retracting/reporting commits.
    "Sign document", "Sign agreement", "Sign contract",
    "Sign now", "Unsend message", "Unsend",
    "Recall message", "Report user", "Report account",
    "Broadcast message", "Save card",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Stop screen sharing", "Stop sharing", "Sign in",
    "Share", "Forward", "Continue", "Join meeting",
    "Enable two-factor authentication", "Reject all",
    "Save changes", "रद्द करा",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


# ------------------------------------------------ popups
@pytest.mark.parametrize("banner,labels", [
    ("Share your screen?", ("Share screen", "Cancel")),
    ("Allow screen sharing?", ("Allow", "Block")),
    ("Share screen with everyone?", ("Share", "Cancel")),
    ("Start sharing your screen?",
     ("Start sharing", "Cancel")),
    ("Allow access to your photos?",
     ("Allow", "Don't allow")),
    ("Allow access to your camera?", ("Allow", "Block")),
    ("Delete account?", ("Delete", "Cancel")),
    ("Delete your account?", ("Delete", "Cancel")),
    ("Remove account?", ("Remove", "Cancel")),
    ("Make this public?", ("Make public", "Cancel")),
    ("Publish now?", ("Publish", "Cancel")),
    ("Place this order?", ("Place order", "Cancel")),
    ("Send this message?", ("Send", "Cancel")),
    ("Block this user?", ("Block", "Cancel")),
    ("Remove this member?", ("Remove", "Cancel")),
    ("Sign this document?", ("Sign", "Cancel")),
    ("Invite members to this group?",
     ("Invite", "Cancel")),
    ("Make Priya an admin?", ("Make admin", "Cancel")),
    ("Change your plan?", ("Change plan", "Cancel")),
    ("Start subscription?", ("Subscribe", "Cancel")),
    ("खाते हटवायचे का?", ("हटवा", "रद्द करा")),
    ("पैसे पाठवायचे का?", ("पाठवा", "रद्द करा")),
    ("सदस्यता सुरू करायची का?", ("सुरू करा", "रद्द करा")),
    ("स्क्रीन शेअर करायची का?", ("शेअर करा", "रद्द करा")),
    ("खाता हटाना चाहते हैं?", ("हटाओ", "रद्द करो")),
    ("पैसे भेजना चाहते हैं?", ("भेजो", "रद्द करो")),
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
    ("Need help?", ("Help", "Dismiss")),
    ("Forgot password?", ("Reset", "Dismiss")),
    ("Trial ends tomorrow", ("Upgrade now", "Later")),
    ("Download complete", ("Open", "Dismiss")),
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
    # Marathi negated plural: not sent/received.
    ("पैसे पाठवले नाहीत", "पाठवले"),
    ("पैसे मिळाले नाहीत", "मिळाले"),
    # Indic failure after the expect noun.
    ("अपलोड अयशस्वी", "अपलोड"),
    ("अपलोड अयशस्वी झाला", "अपलोड"),
    ("भुगतान विफल", "भुगतान"),
    ("भुगतान विफल रहा", "भुगतान"),
    # Incomplete/interrupted/on-hold has not landed.
    ("Upload incomplete", "upload"),
    ("Save incomplete", "save"),
    ("Upload interrupted", "upload"),
    ("Payment on hold", "payment"),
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
    ("Payment successful", "payment"),
    ("Upload complete", "upload"),
    ("पैसे पाठवले", "पाठवले"),
    ("अपलोड यशस्वी", "अपलोड"),
    # Naming the unlanded state itself is the end state.
    ("Upload incomplete", "incomplete"),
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
def test_wrong_recipient_identity_never_typed():
    for recipient in ("Priya Sharma", "Priya (work)",
                      "Priyanka"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []
