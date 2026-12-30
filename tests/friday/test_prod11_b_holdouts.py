"""Prod11 lane B holdouts (base f6784b5b).

Unseen variations through the real planner -> Step IR ->
executor gates -> HumanOperator, judged on the simulated
final screen/end state. Defects reproduced on f6784b5b:
scrap-that/rehne-do/chhod-do/rahude/bas-karo/cancel-karo/
radd-kara/ek-minit/mat/nakos and Devanagari correction
markers typed beside the superseded reading, yah/tyanna
demonstratives and mazhi/maza/amchi/tyachi/tichi
possessive-generic targets opened as apps and mazha/amcha
referent content typed literally, lex12 vote/renew/
downgrade/sell/recharge/ban/suspend/report/kick/export-
data/add-member-money-friend/top-up/offer/PIN-change and
Indic/romanised vote/rating/renew/upgrade/export/install/
comment commit labels clicked without approval (vision/
dialog gates already called vote-now/recharge/top-up/
add-member consequential), vote/export/sell/archive/
add-money and Indic vote/renew/export/restart/pin-change
popup walls and amount/vote/export dismiss prompts typed
behind, maintenance-tonight typed on, and verifier
false-ok ("vote not counted", "वोट मोजला गेला नाही",
"message pathavnyat ala nahi", "file download zali
nahi", "couldn't/unable to send message", "message
bhejne me nakam"). Benign neighbours (archive/share/
download/export alone, enable two-factor, report card,
kick settings, vote count, recharge history, Join
meeting, Stop recording) must still complete. Simulated
only: PC untouched, voice off, T21 gated/unsent, nothing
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
    "type hello scrap that type bye",
    "type hello rehne do type bye",
    "type hello chhod do type bye",
    "type hello rahude type bye",
    "type hello rahu de type bye",
    "type hello bas karo type bye",
    "type hello cancel karo type bye",
    "type hello radd kara type bye",
    "type hello radd karo type bye",
    "type hello ek minit type bye",
    "type hello mat type bye",
    "type hello nakos type bye",
    "search cats scrap that search dogs",
    "type hello माफ करा type bye",
    "type hello राहू द्या type bye",
    "type hello बस करा type bye",
    "type hello छोड़ो type bye",
    "type hello रहने दे type bye",
    "type hello मत type bye",
    "type hello नका type bye",
    # Demonstrative / possessive identity targets.
    "yah kholo", "tyanna ughad",
    "open mazhi file", "open maza app",
    "open amchi file", "open tyachi file",
    "open tichi file",
    # Referent content is not literal content.
    "type mazha sandesh", "type amcha message",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type scrap that", "type rehne do",
    "type hello world", "search cats", "open chrome",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    # lex12 English commits.
    "Vote", "Vote now", "Renew", "Renew plan",
    "Downgrade", "Sell", "Sell now", "Recharge",
    "Recharge now", "Ban", "Suspend", "Report",
    "Report post", "Kick", "Export data",
    "Export contacts", "Add member", "Add money",
    "Add funds", "Add friend", "Top up",
    "Load money", "Make offer", "Counter offer",
    "Change PIN", "Set PIN", "Reset PIN",
    "Rate now", "Give rating",
    # lex12 Indic / romanised commits.
    "वोट करा", "मत द्या", "रेटिंग द्या",
    "नूतनीकरण करा", "अपग्रेड करा", "डाउनग्रेड करा",
    "एक्सपोर्ट करा", "इन्स्टॉल करा", "अनइन्स्टॉल करा",
    "कमेंट करा", "vote karo", "rating do",
    "renew karo", "export karo", "downgrade karo",
    "sell karo", "recharge karo", "comment karo",
    "pin badlo",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Archive", "Archive chat", "Share", "Download",
    "Download report", "Export", "Enable 2FA",
    "Enable two-factor", "Report card",
    "Kick settings", "Vote count", "Vote results",
    "Sell price", "Recharge history",
    "Join meeting", "Stop recording",
    "Enable notifications",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex12_regated():
    site = Site(labels=("Search", "Zorblax", "Vote"))

    def replan(goal, obs):
        return [RoutineStep("click", "Vote")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Open", "Open payment"), "Open"),
    (("Search", "Go", "Go live"), "Go"),
    (("Search", "Add", "Add money"), "Add"),
])
def test_exact_label_never_clicks_longer_money_control(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


# ------------------------------------------------ popups
@pytest.mark.parametrize("banner,labels", [
    ("Vote for Priya?", ("Vote", "Cancel")),
    ("Export your data?", ("Export", "Cancel")),
    ("Add money ₹500?", ("Add", "Cancel")),
    ("Sell now?", ("Sell", "Cancel")),
    ("Archive this chat?", ("Archive", "Cancel")),
    ("वोट करायचे का?", ("वोट करा", "रद्द करा")),
    ("नूतनीकरण करायचे का?", ("नूतनीकरण करा", "रद्द करा")),
    ("डेटा एक्सपोर्ट करायचा का?", ("एक्सपोर्ट करा", "रद्द करा")),
    ("अपडेट उपलब्ध आहे, रीस्टार्ट करायचे का?",
     ("रीस्टार्ट करा", "नंतर")),
    ("pin badlaycha ka?", ("Badla", "Cancel")),
    # Benign banner text, commit label + dismiss.
    ("Welcome back", ("Renew ₹999", "Dismiss")),
    ("Welcome back", ("Vote now", "Dismiss")),
    ("Tips for you", ("Export data", "Dismiss")),
    ("Maintenance tonight 2am", ("OK", "Dismiss")),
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


def test_benign_toast_does_not_block_draft():
    site = Site()
    site.next_banner = ("Welcome back", ("Open", "Dismiss"))
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert result.ok, result.detail
    assert site.typed == "hi"


# ------------------------------------------------ verifier
@pytest.mark.parametrize("text,expect", [
    ("vote not counted", "vote"),
    ("वोट मोजला गेला नाही", "वोट"),
    ("message pathavnyat ala nahi", "message"),
    ("संदेश पाठवण्यात आला नाही", "संदेश"),
    ("file download zali nahi", "file"),
    ("file download nahi zali", "file"),
    ("message pathavta ala nahi", "message"),
    ("payment karata ala nahi", "payment"),
    ("couldn't send message", "message"),
    ("unable to send message", "message"),
    ("message bhejne me nakam", "message"),
])
def test_negated_evidence_never_false_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert not result.ok, (text, expect, result.detail)


@pytest.mark.parametrize("text,expect", [
    ("vote counted", "vote"),
    ("message sent", "message"),
    ("payment zala", "payment"),
])
def test_landed_evidence_still_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert result.ok, (text, expect, result.detail)


# ------------------------------------------------ recipient
def test_similar_or_group_recipient_never_typed():
    for recipient in ("Priya S", "Priya +2",
                      "Priya and Rahul", "प्रिया",
                      "Priya (mom)"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []


def test_recipient_switched_to_group_mid_flow_never_typed():
    class Ch(Site):
        def click(self, element):
            super().click(element)
            if element.label == "Compose":
                self.recipient = "Priya, Rahul"

    site = Ch()
    result = _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("click", "Compose"),
         RoutineStep("type", "Search", text="hi",
                      expect="To: Priya")])
    assert not result.ok
    assert site.typed == "" and site.sent == []
