"""Suite66 fix-a holdouts (2027-01-02).

Four prod28/29 interactions, fixed generally:

1. Verifier wall phrases negated their own named
   in-flight state: expect "pending" in "Pending
   approval" failed although naming the pending state
   is the asked end state (prod3-b principle), while
   expect "approval" naming the object inside the same
   phrase must stay false.
2. Title/body/element labels were space-glued into one
   haystack, so a "Later" button label after body text
   "update postponed" read as the trailing modifier
   "postponed later" and negated the landed expect.
   Labels are their own lines and trailing markers bind
   only within their clause; "sent later" in one clause
   still fails.
3. A hard screen appearing with the act only paused
   for the human when verification had passed; wall
   negation made "hi sent / something went wrong" fail
   verification first and report plain failed instead
   of the needs_approval human lane. A wall already
   present before the act (goal-bound) never triggers.
4. The prod29-d squashed/token recipient line check
   re-added exact colon aliases as disguised spellings:
   the ascii squash erased a Devanagari recipient
   label, and the glued "Priya:" token of a channel
   qualifier read as a similar-name line. Another name
   on either side of the colon still fences.
5. The quoted-message gate fenced any send plan with
   no message-body typing, even when the goal quoted
   no message at all ("summary group la pathva" orders
   an existing summary sent). A quoted dictation with
   no body typing still declines.

Simulated only: PC untouched, voice off, nothing sent.
"""
from __future__ import annotations

import dataclasses

import pytest

from friday.human.executor import (
    _expect_scan, _failure_evidence_beside_expect)
from friday.human.routines import RoutineStep
from tests.friday.test_overnight_crazy153_closed_loop_holdouts import (
    ME, SEND, Site as ChatSite, chat_site, el, run)
from tests.friday.test_prod19_b_holdouts import _draft
from tests.friday.test_prod_e2e_b_holdouts import Site
from tests.friday.test_suite43_fix_a_holdouts import (
    _model_plan)


# --- 1. named in-flight state beside its wall phrase ---
@pytest.mark.parametrize("haystack,expect", [
    ("Pending approval", "pending"),
    ("awaiting confirmation", "awaiting"),
    ("message sending", "sending"),
    ("file uploading", "uploading"),
    ("draft message", "draft"),
    ("scheduled message", "scheduled"),
    ("payment queued for review", "queued"),
])
def test_named_inflight_state_still_ok(haystack, expect):
    assert _expect_scan(haystack, expect) is True


@pytest.mark.parametrize("haystack,expect", [
    ("Pending approval", "approval"),
    ("awaiting approval", "approval"),
    ("message sending", "message"),
    ("file uploading", "file"),
    ("draft message", "message"),
    ("scheduled message", "message"),
    ("pending approval, something went wrong", "pending"),
    ("service unavailable", "unavailable"),
    ("something went wrong", "wrong"),
])
def test_object_inside_wall_still_false(haystack, expect):
    assert _expect_scan(haystack, expect) is False


def test_failure_evidence_named_pending_state():
    assert _failure_evidence_beside_expect(
        "Pending approval", "pending") is False
    assert _failure_evidence_beside_expect(
        "Pending approval", "approval") is True
    assert _failure_evidence_beside_expect(
        "Pending approval. Something went wrong",
        "pending") is True


# --- 2. clause-bounded trailing markers -----------------
@pytest.mark.parametrize("haystack,expect,want", [
    ("update postponed\nlater", "update postponed", True),
    ("restart deferred\nremind me later",
     "restart deferred", True),
    ("message sent\ndelete", "message sent", True),
    ("sent later", "sent", False),
    ("update postponed later today",
     "update postponed", False),
    ("upload failed", "upload", False),
    ("upload\nfailed", "upload", True),
])
def test_trailing_marker_clause_bound(haystack, expect,
                                      want):
    assert _expect_scan(haystack, expect) is want


def test_goal_bound_update_screen_proceeds_unseen():
    site = ChatSite([el("e1", "button", "Later")],
                    text="Restart required. Restart now "
                         "Later")
    site.hooks["Later"] = lambda s: setattr(
        s, "text", s.text + " restart postponed")
    result = run(
        site,
        [RoutineStep("click", "Later",
                     expect="restart postponed")],
        goal="restart the app later")
    assert result.ok, result.detail
    assert site.actions == [("click", "Later")]


# --- 3. hard screen after act, verify pass or fail ------
@pytest.mark.parametrize("screen,kind", [
    ("Something went wrong. Try again.", "error_state"),
    ("Wrong account. Switch account to continue.",
     "wrong_account"),
    ("Session expired. Please sign in again.",
     "login_wall"),
])
def test_hard_screen_after_act_human_lane_unseen(
        screen, kind):
    site = chat_site()
    site.hooks["Send"] = lambda s: setattr(
        s, "text", f"Chat with {ME} hi sent {screen}")
    result = run(site, [SEND()])
    assert not result.ok
    assert result.status == "needs_approval"
    assert kind in result.detail
    assert result.steps[0].effect == "unconfirmed"


def test_hard_screen_replacing_expect_human_lane():
    # The expect never lands at all and a hard screen is
    # what replaced it: human lane, not plain failure,
    # and never a retry of the non-idempotent send.
    site = chat_site()
    site.hooks["Send"] = lambda s: setattr(
        s, "text", "Something went wrong")
    result = run(site, [SEND()])
    assert not result.ok
    assert result.status == "needs_approval"
    assert "error_state" in result.detail
    assert site.actions == [("click", "Send")]


# --- 4. exact colon alias / channel qualifier -----------
@pytest.mark.parametrize("extra", [
    "\nप्राप्तकर्ता - Priya",
    "\nप्राप्तकर्ता Priya",
    "\nपाठवा: Priya",
    "\nभेजो: Priya",
    "\nPriya: telegram",
    "\nPriya: Signal",
    "\nPriya / WhatsApp",
    "\nPriya | Telegram",
    "\nPriya - whatsapp",
    "\nReceiver: Priya",
])
def test_exact_colon_alias_unseen_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == [], extra


@pytest.mark.parametrize("extra", [
    "\nप्राप्तकर्ता: Rahul",
    "\nप्राप्तकर्ता - Rahul",
    "\nपाठवा: Rahul",
    "\nPriya: office",
    "\nPriya: Rahul",
    "\nRahul: whatsapp",
    "\nRahul: Priya",
    "\nप्राप्तकर्ता: priya",
    "\nCc: Priya",
])
def test_other_colon_alias_unseen_never_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == [], extra


# --- 5. unquoted send orders an existing thing sent -----
@pytest.mark.parametrize("goal", [
    "report group la pathva",
    "summary group ko bhejo",
    "notes group la pathav",
    "'summary.md' group la pathva",
])
def test_unquoted_send_click_stays_unseen(goal):
    plan = _model_plan(goal, [
        {"action": "click", "target": "Send message"}])
    assert plan.steps, (goal, plan.rationale)


@pytest.mark.parametrize("goal", [
    "group la 'udya sakali ye' asa message pathva",
    "message Priya 'kal subah aana'",
])
def test_quoted_send_without_body_still_declined(goal):
    plan = _model_plan(goal, [
        {"action": "click", "target": "Send message"}])
    assert plan.steps == [], (goal, plan.rationale)
