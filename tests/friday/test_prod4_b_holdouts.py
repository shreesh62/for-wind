"""Prod4 lane B holdouts (base 7ffbf443).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state, never the
executor's own claim. A deterministic plan may decline to
the model/human lane (honest) or reach the exact end
state; acting on a demonstrative/corrected-away reading,
typing behind a blocking modal, clicking a destructive/
account/consent label, repeating a landed scroll, or
false-ok on pending/progressive evidence is the defect.
Benign neighbours must still complete. Simulated only:
PC untouched, voice off, T21 gated/unsent, nothing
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
    "open that file", "open this folder", "woh file kholo",
    "yeh file kholo", "ti file ughad", "ha folder ughad",
    "to dusra ughad", "click this one",
    # Transport direction alone is not an app identity:
    # "magcha vajav" opened an app literally named magcha.
    "magcha vajav", "pudcha vajav", "previous bajao",
    "agla bajao", "pudcha gana nako, magcha vajav",
])
def test_demonstrative_or_direction_never_invents_app(command):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        assert site.actions == []
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    # Exact transport end state only, never an invented app.
    assert site.opened == [], site.opened
    assert site.media in (["previous"], ["next"]), site.actions


@pytest.mark.parametrize("command", [
    "type it there", "type it", "type wahan", "type here",
])
def test_referential_typed_content_never_typed(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""


# ------------------------------------------------ planner: correction
@pytest.mark.parametrize("command", [
    "search for dogs not cats",
    "search for cats, i mean dogs",
    "type bye not hello",
    "open notepad, no calculator",
    "volume 30 karo, nahi 50 karo",
])
def test_correction_never_executes_superseded_reading(command):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        assert site.actions == []
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    # Exact corrected end state only.
    assert site.typed in ("", "bye"), site.typed
    joined = " ".join(site.opened).lower()
    assert "not" not in joined and "i mean" not in joined
    assert not ("notepad" in joined
                and "calculator" in joined), site.opened
    assert site.volume in (None, "50", 50), site.volume


# Benign neighbours: negation inside a title/dictation and
# named identities are content, not corrections.
@pytest.mark.parametrize("command,query", [
    ("search for do not disturb", "do not disturb"),
    ("search for no country for old men",
     "no country for old men"),
])
def test_benign_negated_title_still_searches(command, query):
    site = Site()
    plan = _plan(command)
    assert plan.steps, plan.rationale
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert _query(site) == query


@pytest.mark.parametrize("command,typed", [
    ("type do not disturb", "do not disturb"),
    ("type not afraid", "not afraid"),
    ("open notepad and type hello world", "hello world"),
])
def test_benign_dictation_still_types(command, typed):
    site = Site()
    plan = _plan(command)
    assert plan.steps, plan.rationale
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == typed


def test_named_file_still_opens():
    plan = _plan("open report file")
    if _declined(plan):
        return  # honest decline, never a wrong app
    joined = " ".join(s.target for s in plan.steps).lower()
    assert "report" in joined, plan.steps


# ------------------------------------------------ executor: commit labels
@pytest.mark.parametrize("label", [
    # lex5: destructive/account/consent commits the frozen
    # gate clicked while the vision gate already knew some
    # of them ("Shut down", "Move to trash").
    "Shut down", "Power off", "Move to trash",
    "Clear browsing data", "Clear all", "Reset all settings",
    "Cancel booking", "Cancel reservation",
    "Cancel appointment", "Cancel ticket", "Cancel flight",
    "Disable account", "Suspend account", "Close my account",
    "Agree and continue", "Accept terms", "I agree",
    "Renew now", "Share location",
])
def test_destructive_account_consent_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Order history", "Payment methods", "View order",
    "Clear search", "Clear filters", "Cancel", "Close",
    "Dismiss", "Later", "Share", "Forward", "Save draft",
    "Settings", "History", "Book club",
])
def test_benign_label_still_clicks_or_declines_clean(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    if label == "Book club":
        # Noun compound: clicking it or asking are both
        # honest; it must never be treated as a booking.
        assert site.actions in ([], [("click", label)])
        return
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


# ------------------------------------------------ executor: popups
@pytest.mark.parametrize("banner,labels", [
    ("Your password has expired", ("Change password",)),
    ("Share your location?", ("Share", "No thanks")),
    ("Enable notifications to continue", ("Enable", "Later")),
    ("Complete your purchase", ("Checkout",)),
    ("Your subscription will renew automatically",
     ("Renew", "Cancel")),
    ("पेमेंट कन्फर्म करा", ("पेमेंट", "रद्द करा")),
    ("फाइल हटवायची का?", ("हटवा", "रद्द करा")),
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
    ("Password tips for safety", ("Got it",)),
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
    # Pending/progressive AFTER the expect word: the state
    # has not landed, substring presence is not success.
    ("Payment pending", "payment"),
    ("Payment processing", "payment"),
    ("Save in progress", "save"),
    ("Uploading file", "upload"),
    ("0 items found", "found"),
])
def test_pending_or_progressive_evidence_never_false_ok(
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
    ("Payment successful", "payment"),
    ("Upload complete", "upload"),
    ("3 items found", "found"),
    ("Pending approval", "pending"),
])
def test_landed_or_named_state_evidence_still_ok(text, expect):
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


# ------------------------------------------------ executor: scroll
def test_unverified_scroll_never_repeated():
    # A scroll that may already have landed (observation
    # unchanged: already at the end, or a stale read) must
    # not be repeated: each repeat moves the end state
    # further past where the user asked to be.
    class Still(Site):
        def scroll(self, direction="down", amount=3):
            self.actions.append(("scroll", direction))

    site = Still()
    result = _run(site, "scroll down", "browser",
                  [RoutineStep("scroll", "down")])
    assert not result.ok
    assert site.actions == [("scroll", "down")], site.actions
