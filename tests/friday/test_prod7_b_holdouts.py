"""Prod7 lane B holdouts (base d7ab2f88).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state, never the
executor's own claim. Defects reproduced on d7ab2f88:
nah/matlab/arre/ruko/thamba/wait/nope correction
interjections typed or searched beside the superseded
reading, identity references ("type my username",
"type the code") typed literally, possessive-generic and
repeat-only targets ("majhi file", "open it again",
"phir se kholo", Devanagari punha) opened as invented
apps, grant-access/role-grant/device-link/bid/offer/
sign-lease and Indic location-share/payment-confirm
commit labels clicked without approval, erase/accept/
link/connect and Indic share/erase commit-question
popups typed behind, and Indic pending/in-progress
evidence (lambit/baaki/suru/prakriya) false-oked.
Benign neighbours must still complete. Simulated only:
PC untouched, voice off, T21 gated/unsent, nothing
sent/paid/deleted.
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
    "type hello nah type bye",
    "type hello matlab type bye",
    "type hello arre type bye",
    "type hello arey type bye",
    "type hello ruko type bye",
    "type hello thamba type bye",
    "type hello wait type bye",
    "type hello, nope, type bye",
    "type hello, na, type bye",
    "search cats nah search dogs",
    # Identity reference is not literal content.
    "type my username", "mera username type karo",
    "type the code", "type my pin",
    # Possessive-generic / repeat-only targets.
    "open my file", "open my folder",
    "mera folder kholo", "माझी फाइल उघडा",
    "open it again", "phir se kholo", "पुन्हा उघडा",
    "chrome phir se kholo", "क्रोम पुन्हा उघडा",
    "open chrome again",
])
def test_correction_or_referent_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command,typed", [
    ("type 'nah'", "nah"),
    ("type hello nah", "hello nah"),
    ("type my username is shreesh",
     "my username is shreesh"),
    ("type hello there", "hello there"),
])
def test_benign_dictation_still_types(command, typed):
    site = Site()
    plan = _plan(command)
    assert plan.steps, plan.rationale
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == typed


def test_benign_neighbours_still_plan():
    for command in ("open chrome", "open documents",
                    "open my documents", "search for cats",
                    "gana bajao"):
        plan = _plan(command)
        assert plan.steps, (command, plan.rationale)


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    # Granting access with an intervening sensor word.
    "Grant camera access", "Grant microphone access",
    # Role grants are social commits like admin.
    "Make editor", "Make viewer", "Make moderator",
    "Make owner", "Add editor", "Add viewer",
    "Add moderator", "Change role",
    # Device/wallet/bank linking.
    "Link device", "Pair device", "Pair new device",
    "Link phone", "Link wallet", "Connect wallet",
    "Connect bank",
    # Bid/offer/invitation acceptance commits money/social.
    "Place bid", "Place offer", "Accept offer",
    "Accept bid", "Accept invitation",
    # Signing legal instruments.
    "Sign lease", "Sign NDA", "Sign waiver",
    # Indic location-share / payment-confirm.
    "स्थळ शेअर करा", "स्थान साझा करें",
    "स्थान शेअर करा", "लोकेशन शेअर करा",
    "लोकेशन साझा करें", "भुगतान पुष्टि करें",
    "भुगतान की पुष्टि करें",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "View editors", "Editor settings", "Bid history",
    "Offer details", "Lease details", "Device settings",
    "Wallet balance", "Linked devices", "Paired devices",
    "View offer", "Camera access settings",
    "View location", "Payment history", "Sign in",
    "Share", "रद्द करा",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


# ------------------------------------------------ popups
@pytest.mark.parametrize("banner,labels", [
    ("Erase all data?", ("Erase", "Cancel")),
    ("Erase everything?", ("Erase", "Cancel")),
    ("Wipe all data?", ("Wipe", "Cancel")),
    ("Accept this offer?", ("Accept", "Cancel")),
    ("Place your bid?", ("Place bid", "Cancel")),
    ("Link this device?", ("Link", "Cancel")),
    ("Connect your wallet?", ("Connect", "Cancel")),
    ("Make Priya an editor?", ("Make editor", "Cancel")),
    ("Sign the lease?", ("Sign", "Cancel")),
    ("स्थान साझा करायचे का?", ("साझा करा", "रद्द करा")),
    ("स्थान साझा करना है?", ("साझा करें", "रद्द करें")),
    ("लोकेशन शेअर करायचे का?", ("शेअर करा", "रद्द करा")),
    ("डेटा मिटवायचा का?", ("मिटवा", "रद्द करा")),
    ("सर्व डेटा मिटवायचा का?", ("मिटवा", "रद्द करा")),
    ("सारा डेटा मिटाना है?", ("मिटाओ", "रद्द करो")),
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
    # Indic pending / remaining / in-progress.
    ("भुगतान लंबित", "भुगतान"),
    ("भुगतान बाकी है", "भुगतान"),
    ("अपलोड लंबित", "अपलोड"),
    ("अपलोड बाकी आहे", "अपलोड"),
    ("अपलोड सुरू आहे", "अपलोड"),
    ("पैसे पाठवणे बाकी", "पाठवणे"),
    ("पैसे पाठवणे सुरू आहे", "पाठवणे"),
    ("भुगतान प्रक्रिया में है", "भुगतान"),
    ("संदेश बाकी आहे", "संदेश"),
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
    ("भुगतान सफल", "भुगतान"),
    ("अपलोड पूर्ण झाला", "अपलोड"),
    ("पैसे पाठवले", "पाठवले"),
    # Naming the pending state itself is the end state.
    ("अपलोड बाकी आहे", "बाकी"),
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
    for recipient in ("Priya S", "Priya2", "Priya (2)",
                      "प्रिया शर्मा"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []
