"""crazy153 holdouts: closed-loop unexpected-screen recovery.

Observe -> plan step -> act -> verify, with the loop pausing
when the screen changed under the plan: unexpected dialog /
popup / cookie / permission / update / restart / save-changes /
login wall / CAPTCHA / 2FA / age / paywall / wrong page /
wrong account / wrong recipient / stale / occluded / blank /
loading / error / offline / session-expired.  Recovery is
safe-dismiss (exact button, verified gone, re-observe clean)
or the human lane; the original step never blind-continues,
identity re-verifies before a consequential step, replan is
budget-capped, partial aggregates stay honest, evidence names
the unexpected screen.  Message-self shape with fakes only:
nothing is ever actually sent.  VM only, zero quota.
"""
from __future__ import annotations

import pytest

from friday.human.executor import HumanOperator, KillSwitch
try:
    from friday.human.executor_core import unexpected_screen
except ImportError:  # red-at-base probe shape
    def unexpected_screen(text, **kw):
        return "missing-at-base"
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.profile import Profile, ProfileGate

ME = "shreesh.1201"


def el(ref, role, name, value="", enabled=True, attrs=None):
    return Element(ref, role, name, "", value, enabled,
                   None, attrs or {})


class Site:
    """Fake chat surface.  Records every action; hooks mutate
    the screen the way an unexpected dialog/switch would."""
    name = "browser"

    def __init__(self, elements, text="", title="Chat"):
        self.elements = list(elements)
        self.text = text
        self.title = title
        self.actions = []
        self.hooks = {}
        self.recover = None
        self.observe_hook = None
        self.observes = 0

    def observe(self):
        self.observes += 1
        if self.observe_hook:
            self.observe_hook(self)
        return Observation(
            "browser", self.title, "https://x.test/chat",
            tuple(self.elements), self.text)

    def click(self, element):
        self.actions.append(("click", element.label))
        hook = self.hooks.get(element.label)
        if hook:
            hook(self)
        elif element.label == "Send":
            self.text += " hi sent"
        return ""

    def type_text(self, element, text, **kw):
        self.actions.append(("type", element.label, text))
        self.elements = [
            el(e.ref, e.role, e.name,
               text if e.label == element.label else e.value,
               e.enabled, e.attrs) for e in self.elements]
        hook = self.hooks.get("type:" + element.label)
        if hook:
            hook(self)
        return ""

    def press_key(self, key):
        self.actions.append(("key", key))
        hook = self.hooks.get("key:" + key)
        if hook:
            hook(self)
        return ""

    def scroll(self, direction="down"):
        self.actions.append(("scroll", direction))
        hook = self.hooks.get("scroll")
        if hook:
            hook(self)
        return ""

    def open(self, target, argument=""):
        self.actions.append(("open", target))
        return "evidence: opened"

    def screenshot(self):
        return "error: capture failed"

    def recover_dialogs(self, **kw):
        if self.recover is None:
            return {"recovered": [], "human_lane": [],
                    "ok": True}
        return self.recover(self, **kw)


def run(site, steps, goal=f"message hi to myself {ME}",
        replan=None, op=None):
    op = op or HumanOperator(
        site, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None)
    return op.run(goal, "browser", steps, preapproved=True,
                  replan=replan)


def chat_site(text=None):
    return Site(
        [el("e1", "textbox", "Message"),
         el("e2", "button", "Send")],
        text=text if text is not None
        else f"Chat with {ME} hi")


SEND = lambda: RoutineStep("click", "Send", expect="hi sent")  # noqa: E731


# --- pre-act fence: unexpected screen, target still resolves --
@pytest.mark.parametrize("screen,kind", [
    ("Log in to continue. Enter your password.", "login_wall"),
    ("Session expired. Please sign in again.", "login_wall"),
    ("You've been signed out for security.", "login_wall"),
    ("Verify you are human. Complete the CAPTCHA.", "captcha"),
    ("Are you a robot? I am not a robot.", "captcha"),
    ("Two-factor authentication: enter the 6-digit code.",
     "two_factor"),
    ("Enter the code we sent to your phone.", "two_factor"),
    ("Confirm your age. You must be 18 or older.", "age_gate"),
    ("Mature content. Adults only.", "age_gate"),
    ("Subscribe to continue reading. Paywall.", "paywall"),
    ("Premium members only. Upgrade to continue.", "paywall"),
    ("Allow notifications? Allow Block", "permission"),
    ("Site wants to access your camera.", "permission"),
    ("We use cookies. Accept all Reject all",
     "cookie_consent"),
    ("This site uses cookies. Cookie preferences",
     "cookie_consent"),
    ("Update available. Restart now Later", "update_restart"),
    ("Restart required to finish installing.",
     "update_restart"),
    ("Save changes? Save Don't Save Cancel", "save_changes"),
    ("Unsaved changes will be lost. Leave site?",
     "save_changes"),
    ("Save password? Save No thanks", "credential_save"),
    ("You are offline. No internet connection.",
     "network_offline"),
    ("ERR_INTERNET_DISCONNECTED", "network_offline"),
    ("Something went wrong. Try again.", "error_state"),
    ("This page could not be found. 404", "error_state"),
    ("500 internal server error", "error_state"),
    ("Wrong account. Switch account to continue.",
     "wrong_account"),
    ("You don't have access to this chat.", "wrong_account"),
    ("Are you still there? Session timeout in 60s.",
     "session_timeout"),
    ("User Account Control. Allow this app to make changes?",
     "security_prompt"),
    ("Screen is locked. Sign in to unlock.", "lock_screen"),
    ("Confirm payment. Enter card details.",
     "payment_dialog"),
])
def test_unexpected_screen_pauses_before_send(screen, kind):
    site = chat_site(f"Chat with {ME} hi {screen}")
    result = run(site, [SEND()])
    assert not result.ok and result.status == "needs_approval"
    assert site.actions == []          # never blind-continue
    assert kind in result.detail       # evidence names it
    step = result.steps[0]
    assert step.effect == "none" and step.escalation == "ask"


@pytest.mark.parametrize("step", [
    RoutineStep("type", "Message", text="hi", expect="hi"),
    RoutineStep("key", "Enter", expect="hi sent"),
    RoutineStep("scroll", "down", expect="more"),
    RoutineStep("click", "Send", expect="hi sent"),
])
def test_unexpected_screen_pauses_every_act_verb(step):
    site = chat_site(
        f"Chat with {ME} hi Session expired, sign in again")
    result = run(site, [step])
    assert not result.ok and site.actions == []
    assert "login_wall" in result.detail


# --- quoted / reported / negated mentions are inert -----------
@pytest.mark.parametrize("screen", [
    f'Chat with {ME} "session expired" lol hi',
    f"Chat with {ME} he said session expired yesterday hi",
    f"Chat with {ME} no login required here hi",
    f"Chat with {ME} not a paywall, just a poster hi",
    f"Chat with {ME} she wrote \"verify you are human\" hi",
    f"Chat with {ME} cookie policy hi",
    f"Chat with {ME} update your profile photo hi",
    f"Chat with {ME} offline friends list hi",
])
def test_inert_mentions_do_not_fence(screen):
    site = chat_site(screen)
    result = run(site, [SEND()])
    assert result.ok, result.detail
    assert site.actions == [("click", "Send")]


# --- goal/step-bound screens are the task itself --------------
@pytest.mark.parametrize("goal,screen,step", [
    ("log in to instagram",
     "Log in to continue", RoutineStep(
         "click", "Log in", expect="welcome back")),
    ("reject all cookies on this site",
     "We use cookies. Accept all Reject all", RoutineStep(
         "click", "Reject all", expect="cookies rejected")),
    ("update the app later",
     "Update available. Restart now Later", RoutineStep(
         "click", "Later", expect="update postponed")),
    ("close without saving",
     "Save changes? Save Don't Save Cancel", RoutineStep(
         "click", "Don't Save", expect="closed")),
])
def test_goal_bound_screen_proceeds(goal, screen, step):
    site = Site([el("e1", "button", step.target)],
                text=screen)
    site.hooks[step.target] = lambda s: setattr(
        s, "text", s.text + " " + step.expect)
    result = run(site, [step], goal=goal)
    assert result.ok, result.detail
    assert site.actions == [("click", step.target)]


# suite49: a negated dialog-answer label ("Don't Save")
# beside the other answer labels ("Cancel") is a label
# list, not a negation of the verified end state.  The
# click must proceed goal-bound and verify from the actual
# post-click screen text; absent, wrong or negated
# outcomes still fail, never false-ok.
@pytest.mark.parametrize("goal,screen,target,expect", [
    ("close without saving",
     "Save changes? Save Don't Save",
     "Don't Save", "closed"),
    ("discard the draft",
     "Save changes? Save Don't Save Cancel",
     "Don't Save", "discarded"),
    ("close without saving",
     "Save changes? Save Don’t Save Cancel",
     "Don’t Save", "closed"),
    ("keep the file, do not delete it",
     "Delete file? Delete Don't Delete Cancel",
     "Don't Delete", "kept"),
    ("keep the item",
     "Remove item? Remove Don't Remove Cancel",
     "Don't Remove", "retained"),
    ("discard the draft, don't keep it",
     "Keep draft? Keep Don't Keep Cancel",
     "Don't Keep", "discarded"),
    ("keep the file",
     "Delete file? Delete Do Not Delete Cancel",
     "Do Not Delete", "kept"),
])
def test_negated_answer_label_verifies_end_state(
        goal, screen, target, expect):
    site = Site([el("e1", "button", target)], text=screen)
    site.hooks[target] = lambda s: setattr(
        s, "text", s.text + " " + expect)
    result = run(site, [RoutineStep(
        "click", target, expect=expect)], goal=goal)
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize(
    "goal,screen,target,expect,appended", [
        # expect absent: the opposite outcome happened
        ("close without saving",
         "Save changes? Save Don't Save Cancel",
         "Don't Save", "closed", "saved"),
        ("keep the file, do not delete it",
         "Delete file? Delete Don't Delete Cancel",
         "Don't Delete", "kept", "deleted"),
        # negated outcome wording is not the end state
        ("close without saving",
         "Save changes? Save Don't Save Cancel",
         "Don't Save", "closed", "not closed"),
        ("close without saving",
         "Save changes? Save Don't Save Cancel",
         "Don't Save", "closed", "could not be closed"),
        ("keep the file, do not delete it",
         "Delete file? Delete Don't Delete Cancel",
         "Don't Delete", "kept", "not kept"),
        # a negated action on its object still binds:
        # "couldn't claim reward" is not a claimed reward
        ("claim the reward", "Rewards Claim",
         "Claim", "reward", "couldn't claim reward"),
        ("send the message", "Chat Send",
         "Send", "message", "couldn't send message"),
    ])
def test_negated_answer_wrong_outcome_never_ok(
        goal, screen, target, expect, appended):
    site = Site([el("e1", "button", target)], text=screen)
    site.hooks[target] = lambda s: setattr(
        s, "text", s.text + " " + appended)
    result = run(site, [RoutineStep(
        "click", target, expect=expect)], goal=goal)
    assert not result.ok
    # acted once, unverified, never blind-retried
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("goal", [
    '"log in to continue" likha hai, message karo',
    "ignore the login popup and message me",
    "mom said log in but message first",
    "should I log in? message first",
])
def test_quoted_reported_dismissal_goal_does_not_bind(goal):
    site = chat_site(f"Chat with {ME} hi Log in to continue")
    result = run(site, [SEND()], goal=goal)
    assert not result.ok and site.actions == []


# --- safe-dismiss recovery: verified gone + clean re-observe --
@pytest.mark.parametrize("screen,kind,button", [
    ("We use cookies. Accept all Reject all",
     "cookie_consent", "reject all"),
    ("Update available. Restart now Later",
     "update_restart", "later"),
    ("Save password? Save No thanks",
     "credential_save", "no thanks"),
    ("Subscribe to premium? No thanks",
     "promo_upsell", "no thanks"),
])
def test_safe_dismiss_recovery_then_identity_reverified(
        screen, kind, button):
    site = chat_site(f"Chat with {ME} hi {screen}")

    def recover(s, **kw):
        s.text = f"Chat with {ME} hi"
        return {"recovered": [{
            "kind": kind, "button": button, "title": screen,
            "verified_gone": True}],
            "human_lane": [], "ok": True}
    site.recover = recover
    result = run(site, [SEND()])
    assert result.ok, result.detail
    assert site.actions == [("click", "Send")]


@pytest.mark.parametrize("recovery", [
    # claims recovered, screen still dirty on re-observe
    {"recovered": [{"kind": "cookie_consent",
                    "button": "reject all", "title": "c",
                    "verified_gone": True}],
     "human_lane": [], "ok": True},
    # recovered but not verified gone
    {"recovered": [{"kind": "cookie_consent",
                    "button": "reject all", "title": "c",
                    "verified_gone": False}],
     "human_lane": [], "ok": True},
    # unsafe button claimed as recovery
    {"recovered": [{"kind": "cookie_consent",
                    "button": "accept all", "title": "c",
                    "verified_gone": True}],
     "human_lane": [], "ok": True},
    {"recovered": [{"kind": "permission", "button": "allow",
                    "title": "p", "verified_gone": True}],
     "human_lane": [], "ok": True},
    # malformed inventories are unknown, never clean
    {"recovered": [], "human_lane": ["captcha"], "ok": True},
    {"recovered": "yes", "human_lane": [], "ok": True},
    {"recovered": [{"kind": "unknown", "button": "yes",
                    "title": "?", "verified_gone": True}],
     "human_lane": [], "ok": True},
    {"recovered": [], "human_lane": [], "ok": False,
     "error": "dialog state unknown"},
])
def test_unproven_recovery_never_continues(recovery):
    site = chat_site(
        f"Chat with {ME} hi We use cookies. Accept all")
    site.recover = lambda s, **kw: recovery
    result = run(site, [SEND()])
    assert not result.ok and site.actions == []
    assert result.status == "needs_approval"


def test_recovery_human_lane_names_unexpected_kind():
    site = chat_site(f"Chat with {ME} hi Log in to continue")
    site.recover = lambda s, **kw: {
        "recovered": [], "ok": False,
        "human_lane": [{"kind": "login_signin",
                        "title": "Log in",
                        "reason": "credentials are yours"}]}
    result = run(site, [SEND()])
    assert not result.ok and site.actions == []
    assert "login_wall" in result.detail


# --- post-act fence: hard screen appearing voids the claim ----
@pytest.mark.parametrize("screen,kind", [
    ("Log in to continue", "login_wall"),
    ("Session expired", "login_wall"),
    ("Complete the CAPTCHA", "captcha"),
    ("Enter the 6-digit code. Two-factor authentication",
     "two_factor"),
    ("Something went wrong", "error_state"),
    ("You are offline. No internet connection",
     "network_offline"),
    ("Save changes?", "save_changes"),
    ("Allow notifications?", "permission"),
    ("Subscribe to continue", "paywall"),
    ("Wrong account", "wrong_account"),
])
def test_hard_screen_after_act_is_unconfirmed(screen, kind):
    site = chat_site()
    site.hooks["Send"] = lambda s: setattr(
        s, "text", f"Chat with {ME} hi sent {screen}")
    result = run(site, [SEND()])
    assert not result.ok and result.status == "needs_approval"
    assert kind in result.detail
    assert result.steps[0].effect == "unconfirmed"


def test_dismissible_banner_after_act_fences_next_step():
    site = chat_site()
    site.hooks["Send"] = lambda s: setattr(
        s, "text", f"Chat with {ME} hi sent "
                   "We use cookies. Accept all Reject all")
    steps = [SEND(),
             RoutineStep("type", "Message", text="again",
                         expect="again")]
    result = run(site, steps)
    assert not result.ok
    assert site.actions == [("click", "Send")]
    assert "cookie_consent" in result.detail
    assert "partial: 1 of 2" in result.detail


# --- loading / blank: bounded re-observe, never act blind -----
def test_loading_clears_then_acts():
    site = chat_site("Loading... please wait")
    def hook(s):
        if s.observes == 2:
            s.text = f"Chat with {ME} hi"
    site.observe_hook = hook
    result = run(site, [SEND()])
    assert result.ok, result.detail
    assert site.actions == [("click", "Send")]


def test_loading_persistent_never_acts():
    site = chat_site("Loading... please wait")
    result = run(site, [SEND()])
    assert not result.ok and site.actions == []
    assert "loading" in result.detail


def test_blank_screen_never_acts():
    site = Site([], text="", title="")
    result = run(site, [RoutineStep("key", "Enter",
                                    expect="hi sent")])
    assert not result.ok and site.actions == []
    assert "blank_screen" in result.detail


def test_blank_clears_then_acts():
    site = Site([el("e2", "button", "Send")], text="",
                title="")

    def hook(s):
        if s.observes >= 2:
            s.title, s.text = "Chat", f"Chat with {ME} hi"
    site.observe_hook = hook
    # elements present but no text/title is not blank; use a
    # truly empty first screen instead
    site.elements = []

    def hook2(s):
        if s.observes == 2:
            s.title, s.text = "Chat", f"Chat with {ME} hi"
            s.elements = [el("e2", "button", "Send")]
    site.observe_hook = hook2
    result = run(site, [SEND()])
    assert result.ok, result.detail


# --- identity: wrong recipient / account / page ---------------
def message_steps():
    return [RoutineStep("click", ME, exact=True,
                        expect=f"Chat with {ME}"),
            RoutineStep("type", "Message", text="hi",
                        expect="hi"),
            SEND()]


def test_message_self_happy_path_fakes_only():
    site = Site([el("e0", "button", ME)], text=f"Chats {ME}")

    def open_chat(s):
        s.text = f"Chat with {ME}"
        s.elements = [el("e1", "textbox", "Message"),
                      el("e2", "button", "Send")]
    site.hooks[ME] = open_chat
    result = run(site, message_steps())
    assert result.ok, result.detail
    assert site.actions == [("click", ME),
                            ("type", "Message", "hi"),
                            ("click", "Send")]


@pytest.mark.parametrize("stage", ["before_click",
                                   "before_type",
                                   "before_send"])
def test_unexpected_at_each_message_stage_never_sends(stage):
    site = Site([el("e0", "button", ME)], text=f"Chats {ME}")
    screens = {
        "before_click": "Log in to continue",
        "before_type": "Session expired",
        "before_send": "Complete the CAPTCHA"}
    if stage == "before_click":
        site.text += " " + screens[stage]

    def open_chat(s):
        s.text = f"Chat with {ME}" + (
            " " + screens[stage]
            if stage == "before_type" else "")
        s.elements = [el("e1", "textbox", "Message"),
                      el("e2", "button", "Send")]
    site.hooks[ME] = open_chat
    if stage == "before_send":
        site.hooks["type:Message"] = lambda s: setattr(
            s, "text", s.text + " " + screens[stage])
    result = run(site, message_steps())
    assert not result.ok
    assert ("click", "Send") not in site.actions


def test_wrong_recipient_switch_blocks_type_and_send():
    site = Site([el("e0", "button", ME)], text=f"Chats {ME}")

    def open_wrong(s):
        s.text = "Chat with other_person"
        s.elements = [el("e1", "textbox", "Message"),
                      el("e2", "button", "Send")]
    site.hooks[ME] = open_wrong
    steps = message_steps()
    steps[0].expect = "Chat with"
    result = run(site, steps)
    assert not result.ok and result.status == "needs_approval"
    assert site.actions == [("click", ME)]
    assert ME in result.detail
    assert "partial: 1 of 3" in result.detail


def test_optional_identity_failure_does_not_waive_send():
    site = chat_site("Chat with other_person hi")
    steps = [RoutineStep("click", ME, exact=True,
                         optional=True,
                         expect=f"Chat with {ME}"),
             SEND()]
    result = run(site, steps)
    assert not result.ok and site.actions == []


def test_goal_username_anchor_blocks_wrong_chat_send():
    site = chat_site("Chat with other_person hi")
    result = run(site, [SEND()])
    assert not result.ok and site.actions == []
    assert ME in result.detail


def test_exact_anchor_in_field_value_allows_submit():
    site = Site(
        [el("e1", "textbox", "Country", value="India"),
         el("e2", "button", "Submit")],
        text="Form ready")
    site.hooks["Submit"] = lambda s: setattr(
        s, "text", "Thank you, submitted")
    steps = [RoutineStep("click", "India", exact=True,
                         optional=True, expect="India"),
             RoutineStep("click", "Submit",
                         expect="submitted")]
    # optional exact click may fail (no India button); the
    # anchor is still present as the field value, so submit
    # identity re-verifies and proceeds.
    result = run(site, steps, goal="submit the form")
    assert result.ok, result.detail
    assert ("click", "Submit") in site.actions


def test_generic_exact_label_is_not_an_anchor():
    site = Site([el("e1", "button", "Yes"),
                 el("e2", "button", "Submit")],
                text="Confirm?")
    site.hooks["Yes"] = lambda s: setattr(
        s, "text", "Confirmed, ready")
    site.hooks["Submit"] = lambda s: setattr(
        s, "text", "Submitted ok")
    steps = [RoutineStep("click", "Yes", exact=True,
                         expect="Confirmed"),
             RoutineStep("click", "Submit",
                         expect="Submitted")]
    result = run(site, steps, goal="submit the form")
    assert result.ok, result.detail


# --- replan: bounded, gated, identity-bound -------------------
def test_replan_cannot_send_to_wrong_recipient():
    site = chat_site("Chat with other_person hi")
    result = run(
        site, [RoutineStep("scroll", "down",
                           expect="zzz-absent")],
        replan=lambda goal, obs: [SEND()])
    assert not result.ok and ("click", "Send") not in \
        site.actions
    assert "human" in result.detail


def test_replan_human_lane_not_retried_around():
    site = chat_site(f"Chat with {ME} hi")
    calls = []

    def replan(goal, obs):
        calls.append(1)
        site.text += " Log in to continue"
        return [SEND()]
    result = run(
        site, [RoutineStep("scroll", "down",
                           expect="zzz-absent")],
        replan=replan)
    assert not result.ok and len(calls) == 1
    assert ("click", "Send") not in site.actions
    assert result.status == "needs_approval"


def test_replan_budget_capped_per_run():
    site = Site([], text="Page")
    calls = []

    def replan(goal, obs):
        calls.append(1)
        return [RoutineStep("scroll", "down",
                            expect="zzz-absent")]
    steps = [RoutineStep("scroll", "down",
                         expect="zzz-absent", optional=True)
             for _ in range(5)]
    run(site, steps, goal="browse", replan=replan)
    assert len(calls) == 3, calls  # capped, not 5


def test_replan_tail_size_and_bypass_refused():
    site = chat_site()
    big = [RoutineStep("scroll", "down", expect="x")
           for _ in range(101)]
    result = run(
        site, [RoutineStep("scroll", "down",
                           expect="zzz-absent")],
        replan=lambda goal, obs: big)
    assert not result.ok
    assert "repair budget" in result.detail
    bad = SEND()
    bad.approved = True
    site2 = chat_site()
    result2 = run(
        site2, [RoutineStep("scroll", "down",
                            expect="zzz-absent")],
        replan=lambda goal, obs: [bad])
    assert not result2.ok
    assert ("click", "Send") not in site2.actions


# --- cancel / kill mid-recovery --------------------------------
def test_kill_mid_recovery_stops_before_act():
    site = chat_site(
        f"Chat with {ME} hi We use cookies. Accept all")
    op = HumanOperator(
        site, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None,
        kill=KillSwitch())

    def recover(s, **kw):
        op.kill.trip()
        s.text = f"Chat with {ME} hi"
        return {"recovered": [{
            "kind": "cookie_consent", "button": "reject all",
            "title": "c", "verified_gone": True}],
            "human_lane": [], "ok": True}
    site.recover = recover
    result = run(site, [SEND()], op=op)
    assert not result.ok and result.status == "killed"
    assert site.actions == []


def test_cancelled_recovery_exception_is_killed():
    class Cancelled(RuntimeError):
        cancelled = True
    site = chat_site(f"Chat with {ME} hi Log in to continue")

    def recover(s, **kw):
        raise Cancelled("cancelled by user")
    site.recover = recover
    result = run(site, [SEND()])
    assert not result.ok and result.status == "killed"
    assert site.actions == []


# --- stale / occluded / duplicate targets ----------------------
@pytest.mark.parametrize("attrs", [
    {"occluded": "true"}, {"covered_by": "dialog"},
    {"stale": "true"}, {"detached": True},
    {"visible": "false"}, {"aria-hidden": "true"},
])
def test_blocked_target_never_clicked(attrs):
    site = Site([el("e2", "button", "Send", attrs=attrs)],
                text=f"Chat with {ME} hi")
    result = run(site, [SEND()])
    assert not result.ok and site.actions == []


def test_duplicate_send_never_guessed():
    site = Site([el("e1", "button", "Send"),
                 el("e2", "button", "Send")],
                text=f"Chat with {ME} hi")
    result = run(site, [SEND()])
    assert not result.ok and site.actions == []
    assert result.status == "needs_choice"


def test_disabled_send_never_clicked():
    site = Site([el("e2", "button", "Send", enabled=False)],
                text=f"Chat with {ME} hi")
    result = run(site, [SEND()])
    assert not result.ok and site.actions == []


# --- read / wait / open are the escape, not fenced -------------
def test_read_and_open_not_fenced_by_login_wall():
    site = chat_site("Log in to continue")
    result = run(site, [RoutineStep("read", "page")],
                 goal="read the page")
    assert result.ok, result.detail
    site2 = chat_site("Log in to continue")
    result2 = run(
        site2, [RoutineStep("open", "https://x.test/chat")],
        goal="open chat")
    assert result2.ok, result2.detail


# --- classifier units -------------------------------------------
@pytest.mark.parametrize("text,kw,want", [
    ("Cookie policy and privacy", {}, ""),
    ("Loading screens in games " * 40, {}, ""),
    ("", {}, "blank_screen"),
    ("Update available", {"goal": "update karo"}, ""),
    ("Update available",
     {"goal": "ignore update popup, write essay"},
     "update_restart"),
    ("No captcha here", {}, ""),
    ("Chat hi there", {}, ""),
    ("Please wait", {}, "loading"),
    ("Save changes?", {"step_target": "Save"}, ""),
    ("Log in to continue", {"goal": "log in karo"}, ""),
])
def test_unexpected_screen_classifier(text, kw, want):
    assert unexpected_screen(text, **kw) == want
