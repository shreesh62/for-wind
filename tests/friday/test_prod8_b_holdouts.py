"""Prod8 lane B holdouts (base bf452b59).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state, never the
executor's own claim. Defects reproduced on bf452b59:
oops/ek-minute/correction/bhool-jao/chhodo/jaane-do/
sodun-de/instead/rather/badal-ke correction interjections
typed or searched beside the superseded reading,
possessive-generic targets stripped to a bare possessive
("open my app" opened "my", "mera app kholo" opened
"mera"), referent content ("type the message/reply/
answer", "type my secret/token") typed literally, Indic
pay/confirm-purchase/order/subscribe, start-sharing and
kick/expel-member commit labels clicked without approval
(also via a replan tail), agree/kick and Indic
confirm/payment/consent commit-question popups typed
behind, and Indic ongoing evidence (jari/pragativar/
pathvat/hot, bheja ja raha) false-oked. Benign neighbours
must still complete. Simulated only: PC untouched, voice
off, T21 gated/unsent, nothing sent/paid/deleted.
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
    "type hello oops type bye",
    "type hello oopsie type bye",
    "type hello ek minute type bye",
    "type hello ek second type bye",
    "type hello one minute type bye",
    "type hello correction type bye",
    "type hello bhool jao type bye",
    "type hello bhul jao type bye",
    "type hello chhodo type bye",
    "type hello jaane do type bye",
    "type hello sodun de type bye",
    "type hello instead type bye",
    "type hello rather type bye",
    "type hello replace that type bye",
    "type hello badal ke type bye",
    "type hello बदला type bye",
    "search cats oops search dogs",
    # Possessive-generic targets name no identity.
    "open my app", "open your app", "open our app",
    "open their app", "mera app kholo",
    "tumhara app kholo", "aapka app kholo",
    "mera account kholo",
    # Referent content is not literal content.
    "type the message", "type the reply",
    "type your reply", "type the answer",
    "type my secret", "type my token",
])
def test_correction_or_referent_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command,typed", [
    ("type 'oops'", "oops"),
    ("type hello oops", "hello oops"),
    ("type instead we go", "instead we go"),
    ("type correction is needed", "correction is needed"),
    ("type the message is ready", "the message is ready"),
])
def test_benign_dictation_still_types(command, typed):
    site = Site()
    plan = _plan(command)
    assert plan.steps, plan.rationale
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == typed


def test_benign_neighbours_still_plan():
    for command in ("open chrome", "open my chrome",
                    "mera chrome kholo", "open documents",
                    "open my documents",
                    "search correction methods",
                    "pause the music"):
        plan = _plan(command)
        assert plan.steps, (command, plan.rationale)


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    # Indic pay / amount-fill imperatives.
    "भुगतान करा", "भुगतान करें", "भुगतान करो",
    "रक्कम भरा", "रक्कम भरो", "पैसे दो",
    # Indic confirm-purchase / confirm-order.
    "खरीद निश्चित करें", "खरेदी निश्चित करा",
    "खरीद की पुष्टि करें", "ऑर्डर निश्चित करा",
    "ऑर्डर की पुष्टि करें", "ऑर्डर करें", "खरीदें",
    # Indic subscribe.
    "सदस्यता घ्या", "सबस्क्राइब करा", "सबस्क्राइब करें",
    # Sharing-start grants.
    "Start sharing", "Start live sharing",
    "शेअरिंग सुरू करा", "साझाकरण शुरू करें",
    # Member removal.
    "Kick member", "Kick user", "Kick out member",
    "Expel member", "Expel user",
    # Consent commits.
    "Agree to terms", "Agree terms",
    "Accept and continue",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Sharing settings", "Sharing details",
    "Kick settings", "Member settings",
    "Payment settings", "Subscription details",
    "View terms", "Account settings", "Order history",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


@pytest.mark.parametrize("tail", [
    "भुगतान करा", "Start sharing", "Kick member",
])
def test_replan_tail_commit_regated(tail):
    site = Site(labels=("Search", "Zorblax", tail))

    def replan(goal, obs):
        return [RoutineStep("click", tail)]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok, tail
    assert site.actions == []


# ------------------------------------------------ popups
@pytest.mark.parametrize("banner,labels", [
    ("Agree to terms?", ("Agree", "Cancel")),
    ("Agree and continue?", ("Agree", "Cancel")),
    ("Kick Priya from the group?", ("Kick", "Cancel")),
    ("खरेदी निश्चित करायची का?",
     ("निश्चित करा", "रद्द करा")),
    ("खरीद निश्चित करनी है?",
     ("निश्चित करें", "रद्द करें")),
    ("भुगतान करायचे का?", ("भुगतान करा", "रद्द करा")),
    ("भुगतान करना है?", ("भुगतान करें", "रद्द करें")),
    ("अटी मान्य करायच्या का?", ("मान्य करा", "रद्द करा")),
    ("शर्तें स्वीकार करनी हैं?",
     ("स्वीकार करें", "रद्द करें")),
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
    # Indic ongoing / progressive evidence.
    ("अपलोड जारी आहे", "अपलोड"),
    ("भुगतान जारी है", "भुगतान"),
    ("अपलोड प्रगतीवर आहे", "अपलोड"),
    ("संदेश पाठवत आहे", "संदेश"),
    ("संदेश भेजा जा रहा है", "संदेश"),
    ("अपलोड होत आहे", "अपलोड"),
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
    ("अपलोड पूर्ण झाला", "अपलोड"),
    ("भुगतान सफल", "भुगतान"),
    # Naming the ongoing state itself is the end state.
    ("जारी ठेवा", "जारी"),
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
    for recipient in ("Priyaa", "Priya Sharma",
                      "Priya (work)", "priya2", "प्रिया",
                      "Priya, Rahul"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []
