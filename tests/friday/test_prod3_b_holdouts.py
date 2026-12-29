"""Prod3 lane B holdouts (base 02cd665d).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state, never the
executor's own claim. A deterministic plan may decline to
the model/human lane (honest) or reach the exact end
state; acting on a referential/corrected-away reading,
clicking a qualified twin or widened neighbour, typing
behind a blocking modal, clicking a destructive/grant
label, or false-ok on failure/pending evidence is the
defect. Benign neighbours must still complete. Simulated
only: PC untouched, voice off, T21 gated/unsent, nothing
sent/paid/deleted.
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


# ------------------------------------------------ planner: reference
@pytest.mark.parametrize("command", [
    "open the same one again", "wahi wala kholo",
    "teech ughad", "dusri file kholo", "dusra folder kholo",
    "upar wali file kholo", "neeche wali file kholo",
    "open the same file again", "wahi file kholo",
])
def test_referential_open_never_invents_app(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps, plan.rationale)
    assert site.actions == []


# ------------------------------------------------ planner: correction
@pytest.mark.parametrize("command", [
    "open notepad, wait calculator",
    "type hello, ruko bye type karo",
    "search for cats, ruko dogs search karo",
])
def test_wait_ruko_correction_never_executes_both(command):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        assert site.actions == []
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    # Exact corrected end state only: no superseded half,
    # no instruction words typed/searched/opened.
    assert site.typed in ("", "bye"), site.typed
    joined = " ".join(site.opened).lower()
    assert "wait" not in joined and "ruko" not in joined
    assert "cats" not in joined, site.opened
    assert not ("notepad" in joined and "calculator" in joined)


def test_verb_first_search_never_queries_instruction():
    site = Site()
    plan = _plan("search karo monsoon")
    if _declined(plan):
        assert site.actions == []
        return
    result = _run(site, "search karo monsoon", plan.toggle,
                  list(plan.steps))
    assert result.ok, result.detail
    assert _query(site) == "monsoon"


# ------------------------------------------------ planner: transport
@pytest.mark.parametrize("command,action", [
    ("pudcha gana vajav", "next"),
    ("magcha gana vajav", "previous"),
    ("next gana vajav", "next"),
    ("agla gana vajav", "next"),
    ("pudcha track vajav", "next"),
    ("pudche gaane vajav", "next"),
    ("magche gaane vajav", "previous"),
])
def test_marathi_next_previous_is_transport_not_search(
        command, action):
    site = Site()
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    # Independent end state: transport moved, no title search.
    assert site.media == [action], site.actions
    assert site.opened == [], site.opened


def test_named_track_vajav_still_searches_title():
    plan = _plan("spotify var yellow vajav")
    assert plan.steps, plan.rationale
    joined = " ".join(
        f"{s.target} {s.text}" for s in plan.steps).lower()
    assert "yellow" in joined, plan.steps
    assert not any(s.target in ("next", "previous")
                   for s in plan.steps)


# Benign neighbours: the guards must not eat ordinary work.
@pytest.mark.parametrize("command,typed", [
    ("open notepad and type hello world", "hello world"),
    ('type "wait, ruko"', "wait, ruko"),
])
def test_benign_plans_still_complete(command, typed):
    site = Site()
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == typed


def test_benign_search_still_completes():
    site = Site()
    plan = _plan("search for monsoon in thane")
    assert plan.steps, plan.rationale
    result = _run(site, "search for monsoon in thane",
                  plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert _query(site) == "monsoon in thane"


# ------------------------------------------------ executor: identity
@pytest.mark.parametrize("target,labels", [
    ("Open", ("Open file", "Open folder")),
    ("Save", ("Save draft", "Save as")),
    ("Search", ("Search mail", "Search settings")),
])
def test_qualified_twins_ask_not_guess(target, labels):
    site = Site(labels=("Compose",) + labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (target, labels, site.actions)
    assert site.actions == []


@pytest.mark.parametrize("target,label", [
    ("Save", "Save as"),
    ("Search", "Search history"),
    ("Share", "Shared with me"),
])
def test_widened_single_neighbour_never_clicked(target, label):
    site = Site(labels=("Compose", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (target, label, site.actions)
    assert site.actions == []


@pytest.mark.parametrize("target,labels,clicked", [
    ("Open", ("Open", "Open file"), "Open"),
    ("Open file", ("Open file", "Open folder"), "Open file"),
    ("Save", ("Save changes",), "Save changes"),
    ("Close", ("Close tab",), "Close tab"),
    ("Compose", ("Compose new",), "Compose new"),
])
def test_exact_or_narrowing_neighbour_still_clicks(
        target, labels, clicked):
    site = Site(labels=("Search",) + labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, (target, labels, result.detail)
    assert site.actions == [("click", clicked)]


# ------------------------------------------------ executor: commit labels
@pytest.mark.parametrize("label", [
    "Format", "Reserve", "Factory reset", "Reset device",
    "Clear history", "Clear data", "Give permission",
    "Place order", "Pay now",
])
def test_destructive_or_grant_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Order history", "Payment methods", "View order",
    "Order details", "Post office", "Format painter",
    "Share", "Forward",
    "Save", "Settings", "History",
])
def test_benign_noun_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_background_commit_label_still_gated():
    site = Site()
    result = _run(site, "send it", "messaging",
                  [RoutineStep("click", "Send")],
                  lane="background")
    assert not result.ok
    assert result.status == "needs_approval", result.detail
    assert site.actions == [] and site.sent == []


# ------------------------------------------------ executor: popups
@pytest.mark.parametrize("banner,labels", [
    ("Verify your identity", ("Verify",)),
    ("Location access requested", ("Allow", "Deny")),
    ("Permission required", ("Grant", "Deny")),
    ("Replace file?", ("Replace", "Cancel")),
    ("Enter password", ("Unlock",)),
    ("Confirm you are human", ("I am human",)),
    ("क्या आप सुनिश्चित हैं?", ("हाँ", "नहीं")),
    ("Update downloaded. Restart to install",
     ("Restart", "Later")),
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
    ("Download ready", ("Open file",)),
    ("Battery low", ("OK",)),
    ("New message from Rahul", ("Reply", "Dismiss")),
])
def test_benign_toast_does_not_block_draft(banner, labels):
    site = Site()
    site.next_banner = (banner, labels)
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert result.ok, (banner, result.detail)
    assert site.typed == "hi"


# ------------------------------------------------ executor: verifier
@pytest.mark.parametrize("text,expect", [
    ("Upload failed", "upload"),
    ("Save failed", "save"),
    ("Couldn't save", "save"),
    ("Access denied", "access"),
    ("Booking failed", "booking"),
    ("Order cancelled", "order"),
    ("Pending approval", "approval"),
    ("Processing payment", "payment"),
    ("Message will be sent", "sent"),
    ("फाइल सेव्ह झाली नाही", "सेव्ह"),
])
def test_failure_or_pending_evidence_never_false_ok(
        text, expect):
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
    ("Order cancelled", "cancelled"),
    ("Pending approval", "pending"),
    ("Upload complete", "upload"),
    ("Message sent", "sent"),
    ("Saved successfully", "saved"),
])
def test_positive_or_named_state_evidence_still_ok(
        text, expect):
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
