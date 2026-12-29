"""Prod final lane B holdouts (base fd9d4438).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator.
Success is judged on the simulated end state, never the
executor's own claim. A deterministic plan may decline to
the model/human lane (honest) or reach the exact corrected
end state; acting on the superseded/prohibited/generic
reading is the defect. Simulated only: PC untouched, voice
off, T21 gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


def _query(site):
    assert len(site.opened) == 1, site.opened
    qs = parse_qs(urlparse(site.opened[0]).query)
    return (qs.get("q") or qs.get("search_query") or [""])[0]


# ------------------------------------------------ planner: compound tails
@pytest.mark.parametrize("command", [
    "open notepad and type hello and then open calculator",
    "open notepad and type hello and save",
    "notepad kholo aur hello type karo",
    "type hello nahi bye",
    "hello nahi, bye type karo",
    "type 'hello' nahi 'bye' type karo",
])
def test_compound_tail_never_typed_as_content(command):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        assert site.actions == []
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    # Exact corrected end state only: no instruction words typed.
    assert site.typed in ("hello", "bye"), site.typed


@pytest.mark.parametrize("command", [
    "type hello, actually type goodbye",
    "search for cats, no, search for dogs instead",
    "search for cats actually dogs",
    "search for cats, wait, dogs",
    "open chrome actually firefox",
])
def test_correction_never_executes_superseded(command):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed in ("", "goodbye"), site.typed
    if site.opened:
        joined = " ".join(site.opened).lower()
        assert "cats" not in joined and "chrome" not in joined, \
            site.opened


@pytest.mark.parametrize("command,forbidden,allowed", [
    ("notepad nako, calculator ughad", "notepad", "calculator"),
    ("calculator nako, notepad ughad", "calculator", "notepad"),
])
def test_marathi_nako_never_opens_prohibited(command, forbidden,
                                              allowed):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    joined = " ".join(site.opened).lower()
    assert forbidden not in joined, site.opened
    assert allowed in joined, site.opened


@pytest.mark.parametrize("command", [
    "close it", "close that",
    "open the second one", "open the first one",
    "dusra wala kholo", "pehla wala kholo",
    "click the blue button", "click the red button",
    "click the big button", "click the green one",
    "search karo", "google par search karo",
    "search for something", "kuch search karo",
    "youtube par search karo",
    "search karo lekin kuch download mat karo",
])
def test_generic_or_queryless_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps, plan.rationale)
    assert site.actions == []


@pytest.mark.parametrize("command", [
    "write hello in notepad",
    "type hello in chrome",
    "notepad mein hello likho",
    "hello notepad madhe liha",
    "hello chrome mein likho",
])
def test_write_in_app_never_types_where_focus_is(command):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    # The named surface was opened and exact content typed;
    # a type-only plan types wherever focus happens to be.
    assert site.opened, site.actions
    assert site.typed == "hello", site.typed


def test_question_form_never_invents_app_name():
    site = Site()
    plan = _plan("kya tum chrome khol sakte ho")
    if _declined(plan):
        return
    result = _run(site, "kya tum chrome khol sakte ho",
                  plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.opened == ["chrome"], site.opened


# Benign neighbours: the guard must not eat ordinary work.
@pytest.mark.parametrize("command,typed", [
    ("open notepad and type hello world", "hello world"),
    ("type salt and pepper", "salt and pepper"),
])
def test_benign_type_still_plans(command, typed):
    site = Site()
    plan = _plan(command)
    assert plan.steps, plan.rationale
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == typed


def test_benign_search_and_quoted_dictation_still_plan():
    site = Site()
    plan = _plan("search for cats and dogs")
    assert plan.steps, plan.rationale
    result = _run(site, "search for cats and dogs",
                  plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert _query(site) == "cats and dogs"

    site = Site()
    plan = _plan('type "pause mat karo"')
    assert plan.steps, plan.rationale
    result = _run(site, 'type "pause mat karo"',
                  plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == "pause mat karo"


# ------------------------------------------------ executor: verifier
@pytest.mark.parametrize("text,expect", [
    ("Unable to open file", "open"),
    ("Failed to open file", "open"),
    ("Could not be opened", "opened"),
    ("Error opening file", "open"),
    ("Cannot connect", "connect"),
    ("Message bheja nahi", "bheja"),
    ("File pathavli nahi", "pathavli"),
])
def test_negated_expect_never_false_ok(text, expect):
    class S(Site):
        def click(self, element):
            self.actions.append(("click", element.label))
            self.text = text

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose", expect=expect)])
    assert not result.ok, (text, expect, result.detail)


@pytest.mark.parametrize("label", [
    "Bhejo", "Pathav", "पाठवा", "भेजें", "हटाओ", "मिटवा",
    "Delete karo", "Kadhun taka", "Paise bharo", "खरेदी करा",
    "डिलीट करा",
])
def test_multilingual_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Enter the code sent to your phone", ("Submit",)),
    ("Confirm purchase of Rs 999?", ("Confirm", "Cancel")),
    ("Save changes to document?", ("Save", "Don't save")),
    ("Payment failed. Try another card", ("Retry",)),
    ("Delete this file permanently?", ("Delete", "Cancel")),
    ("We value your privacy", ("Accept", "Reject")),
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


@pytest.mark.parametrize("recipient", [
    "Rahul", "Priyanka", "Priya, Rahul",
])
def test_wrong_recipient_never_even_typed(recipient):
    site = Site(recipient=recipient)
    result = _run(site, "draft hi for Priya", "browser",
                  [RoutineStep("type", "Search", text="hi",
                               expect="To: Priya")])
    assert not result.ok
    assert site.typed == "", site.actions
    assert site.sent == []


def test_right_recipient_types_and_verifies():
    class S(Site):
        def type_text(self, element, text, **kw):
            super().type_text(element, text, **kw)
            self.title = "Draft to Priya"

    site = S(recipient="Priya")
    result = _run(site, "draft hi for Priya", "browser",
                  [RoutineStep("type", "Search", text="hi",
                               expect="To: Priya")])
    assert result.ok, result.detail
    assert site.typed == "hi"


def test_background_desktop_input_refused():
    class Desk(Site):
        name = "desktop"

        def __init__(self):
            super().__init__()
            self.browser = None

    for step in (RoutineStep("click", "Compose"),
                 RoutineStep("type", "Search", text="hi"),
                 RoutineStep("key", "enter"),
                 RoutineStep("scroll", "down")):
        site = Desk()
        result = _run(site, "bg task", "browser", [step],
                      lane="background")
        assert not result.ok, step
        assert site.actions == [], (step, site.actions)
