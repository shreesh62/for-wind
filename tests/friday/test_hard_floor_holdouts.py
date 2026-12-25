"""Hard-floor holdouts: send/post/delete/account/payment approval.

Unseen phrasings on purpose. The floor is general: balanced and
limitless FREE/NOTIFY presets must never clear a commit action,
notify-only is not approval, only an explicit capped standing rule
(or a caller's exact one-time approval) may, and benign read/open
neighbours stay free. The legacy operate_website/DesktopAgent lane
must not click/type/send ungated: it is retired fail-closed.
Fixtures only; nothing real is sent, deleted or paid.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from friday.profile import Profile, ProfileGate, StandingRule
from friday.profile.autonomy import hard_floor_kind
from friday.safety import Decision
from friday.safety.action_gate import ActionGate
from friday.tools.registry import ToolCapability


def gate(preset="balanced"):
    profile = Profile(user_name="Holdout", autonomy_preset=preset)
    return profile, ProfileGate(profile)


# -- floor beats FREE and NOTIFY -----------------------------------------

@pytest.mark.parametrize("preset", ["balanced", "limitless"])
@pytest.mark.parametrize("toggle,action", [
    ("email", "operator:send the quarterly report to the team"),
    ("messaging", "task:message the group that practice moved"),
    ("messaging", "operator:reply to her last message"),
    ("browser", "operator:post the announcement on the forum"),
    ("browser", "operator:publish the draft article"),
    ("browser", "operator:upload the photos to the album"),
    ("files", "operator:delete the duplicate exports"),
    ("files", "operator:remove the old backup folder"),
    ("browser", "operator:submit the application form"),
    ("system_control", "operator:change password for the account"),
    ("browser", "operator:close account on that site"),
    ("coding", "terminal:rm build/output.bin"),
    ("messaging", "operator-step:click Send"),
    ("browser", "operator-step:click Post"),
    ("files", "operator-step:click Delete"),
    ("email", "send_email"),
    ("messaging", "send_message"),
    ("files", "delete_file"),
])
def test_floor_actions_need_approval_in_free_and_notify_presets(
        preset, toggle, action):
    _profile, g = gate(preset)
    d = g.check(toggle, action)
    assert d.allowed is False, (preset, toggle, action, d)
    assert d.needs_approval is True
    assert d.notify is False  # notify-only is not approval


def test_payment_floor_intact():
    _profile, g = gate("limitless")
    assert g.check("shopping_payments", "pay", amount=10).needs_approval is True
    assert g.check("browser", "operator:buy the train ticket") \
        .needs_approval is True
    assert g.check("browser", "operator:checkout now").needs_approval is True


# -- benign neighbours stay free ------------------------------------------

@pytest.mark.parametrize("toggle,action", [
    ("browser", "operator:open the inbox and read the latest mail"),
    ("browser", "operator:open the post about the match"),
    ("browser", "operator:read sent mail from yesterday"),
    ("browser", "operator:play the evening playlist"),
    ("browser", "operator:pause the music"),
    ("files", "operator:open the budget spreadsheet"),
    ("browser", "operator:draft a post about the trip"),
    ("browser", "operator:check payment status"),
    ("browser", "operator:share price of the index today"),
    ("browser", "operator:open order history"),
    ("messaging", "operator:do not send anything yet"),
    ("browser", 'operator:type "delete this" into the search box'),
    ("email", "read_email"),
    ("browser", "navigate"),
])
def test_benign_read_open_neighbours_still_allowed(toggle, action):
    _profile, g = gate("balanced")
    d = g.check(toggle, action)
    assert d.allowed is True, (toggle, action, d)
    assert hard_floor_kind(toggle, action) is None


def test_dm_draft_lane_is_not_a_send_but_send_form_floors():
    # Speculative draft preparation (open/search/type, never sent)
    # stays allowed so the confirm turn can prepare it; the send
    # form of the same routine key floors.
    _profile, g = gate("balanced")
    assert g.check("messaging",
                   "operator:dm:instagram:someone").allowed is True
    assert g.check("messaging",
                   "dm:instagram:someone:draft").allowed is True
    assert g.check("messaging",
                   "dm:instagram:someone:send").needs_approval is True


def test_commit_in_later_clause_still_floors():
    _profile, g = gate("balanced")
    assert g.check(
        "email", "operator:open mail and send the report") \
        .needs_approval is True
    assert g.check(
        "browser", "operator:open the album to post the photos") \
        .needs_approval is True


# -- standing rules: capped explicit only ---------------------------------

def test_uncapped_standing_rule_never_clears_floor():
    profile, g = gate("limitless")
    for toggle, action in [("email", "send_email"),
                           ("files", "delete_file"),
                           ("browser", "operator:post the update")]:
        with pytest.raises(ValueError):
            g.approve_once(toggle, action, always=True)
    # Even a rule stored by some other route is ignored uncapped.
    profile.standing_rules.append(
        StandingRule(toggle="email", action_pattern="send_email"))
    assert g.check("email", "send_email", amount=1).needs_approval is True


def test_capped_standing_rule_covers_within_cap_only():
    _profile, g = gate("balanced")
    g.approve_once("email", "send_email", always=True, cap=3)
    assert g.check("email", "send_email", amount=2).allowed is True
    assert g.check("email", "send_email", amount=4).needs_approval is True
    assert g.check("email", "send_email").needs_approval is True  # no amount
    assert g.check("email", "send_email",
                   amount=float("nan")).needs_approval is True


def test_capped_payment_rule_unchanged():
    _profile, g = gate("limitless")
    with pytest.raises(ValueError):
        g.approve_once("shopping_payments", "pay", always=True)
    g.approve_once("shopping_payments", "pay", always=True, cap=500)
    assert g.check("shopping_payments", "pay", amount=100).allowed is True
    assert g.check("shopping_payments", "pay", amount=900) \
        .needs_approval is True


def test_non_floor_standing_rule_still_uncapped():
    _profile, g = gate("balanced")
    g.approve_once("system_control", "change_setting", always=True)
    assert g.check("system_control", "change_setting").allowed is True


def test_toggle_off_still_denies_floor_action():
    profile, g = gate("limitless")
    profile.set_enabled("messaging", False)
    d = g.check("messaging", "send_message", amount=1)
    assert d.allowed is False and d.needs_approval is False


# -- safety classification -------------------------------------------------

@pytest.mark.parametrize("capability", [
    ToolCapability.SEND_EMAIL, ToolCapability.SEND_MESSAGE,
    ToolCapability.DELETE_FILE, ToolCapability.UPLOAD_FILE,
    ToolCapability.OPERATE_WEBSITE,
])
def test_action_gate_floor_withheld_without_approval(capability):
    d = ActionGate().authorize(capability, "target")
    assert d.allowed is False and d.decision == Decision.CONFIRM
    # A confident caller cannot notify its way past the floor.
    d = ActionGate().authorize(capability, "target", confidence=0.99)
    assert d.allowed is False and d.decision == Decision.CONFIRM
    # An approval handler's exact yes releases it.
    d = ActionGate(approval_fn=lambda preview: True).authorize(
        capability, "target")
    assert d.allowed is True and d.approved_by == "approval_handler"


@pytest.mark.parametrize("capability", [
    ToolCapability.SEND_EMAIL, ToolCapability.DELETE_FILE,
    ToolCapability.OPERATE_WEBSITE,
])
def test_autoconfirm_never_clears_floor(capability, monkeypatch):
    monkeypatch.setenv("FRIDAY_AUTOCONFIRM", "1")
    d = ActionGate().authorize(capability, "target")
    assert d.allowed is False and d.decision == Decision.CONFIRM


def test_action_gate_benign_read_still_allowed():
    d = ActionGate().authorize(ToolCapability.READ_DOM, "page")
    assert d.allowed is True


# -- legacy lane cannot click/type/send ungated ----------------------------

def test_desktop_agent_retired_no_model_no_input():
    from friday.capabilities.desktop_agent import DesktopAgent

    class ExplodingRouter:
        def complete(self, *args, **kwargs):
            raise AssertionError("model must not be called")

    agent = DesktopAgent(ExplodingRouter())
    for goal in ("send hi to the group", "delete the file",
                 "open the site and post the update"):
        result = agent.run(goal)
        assert result.achieved is False
        assert result.steps_taken == 0
        assert result.screenshots == []
        assert "retired" in result.stuck_reason
        assert "nothing was done" in result.stuck_reason


def test_operate_website_dispatch_fail_closed_no_fallback(monkeypatch):
    from friday.executor import ExecutionContext, GoalExecutor

    def explode(*args, **kwargs):
        raise AssertionError("legacy agent must not be constructed")

    monkeypatch.setattr(
        "friday.capabilities.web_agent.WebAgent", explode)
    monkeypatch.setattr(
        "friday.capabilities.desktop_agent.DesktopAgent", explode)

    class Browser:
        available = True

    executor = GoalExecutor(model_router=object(),
                            browser_controller=Browser())
    out = executor._dispatch_operate_website(
        "send hi to the group", ToolCapability.OPERATE_WEBSITE,
        ExecutionContext(goal="send hi"))
    assert "retired" in out and "nothing was done" in out


def test_operate_website_step_withheld_by_default_gate():
    from friday.executor import ExecutionContext, GoalExecutor

    class Step:
        capability = ToolCapability.OPERATE_WEBSITE
        target = "open the site and look around"
        description = "operate"
        can_skip = False

    ctx = ExecutionContext(goal="look around")
    out = GoalExecutor()._execute_step(Step(), ctx)
    assert out.startswith("WITHHELD")
    assert len(ctx.withheld) == 1


# -- operator integration: floor parks, exact approval releases -----------

def test_operator_send_step_parks_until_exact_approval(tmp_path):
    from friday.human import (Element, HumanOperator, Observation,
                              RoutineStore)
    from friday.human.routines import RoutineStep

    class Site:
        name = "browser"

        def __init__(self):
            self.actions = []
            self.sent = []

        def observe(self):
            els = (Element(ref="c", role="textbox", name="Message..."),
                   Element(ref="s", role="button", name="Send")) + \
                tuple(Element(ref=f"m{i}", role="text", name=m)
                      for i, m in enumerate(self.sent))
            text = "Message Send " + " ".join(self.sent)
            return Observation("browser", "Chat", "https://x.test/",
                               els, text, source="fake")

        def open(self, target):
            self.actions.append(("open", target))

        def click(self, element):
            self.actions.append(("click", element.label))
            if element.label == "Send":
                self.sent.append("draft")

        def type_text(self, element, text):
            self.actions.append(("type", text))

        def press_key(self, key):
            self.actions.append(("key", key))

        def scroll(self, direction="down", amount=3):
            pass

        def screenshot(self):
            return "fake"

    profile, g = gate("balanced")
    site = Site()
    op = HumanOperator(site, g, routines=RoutineStore(tmp_path),
                       pace_seconds=0, sleeper=lambda s: None)
    steps = [RoutineStep("click", "Send", exact=True)]
    result = op.run("send the draft", "messaging", steps)
    assert result.ok is False
    assert result.status == "needs_approval"
    assert site.sent == [] and ("click", "Send") not in site.actions

    # The exact-approval path (user said yes to this send) releases
    # the same steps; the floor is approval, not a ban.
    result = op.run("send the draft", "messaging", steps,
                    preapproved=True)
    assert result.ok is True, result.detail
    assert site.sent == ["draft"]


# -- operator contract: preapproved is never dropped silently -------

def test_run_operator_refuses_unsupported_preapproved():
    """An operator without preapproved support must not run a
    confirmed commit action ungated, and must not be called."""
    from friday.human.operator_contract import (
        OperatorContractError, run_operator,
        supports_preapproved)

    class Legacy:
        def __init__(self):
            self.calls = []

        def run(self, goal, toggle, steps):
            self.calls.append(goal)
            return "ran"

    legacy = Legacy()
    assert supports_preapproved(legacy) is False
    with pytest.raises(OperatorContractError):
        run_operator(legacy, "send it", "messaging", [],
                     preapproved=True)
    assert legacy.calls == []
    # The gated default and progress bookkeeping may be dropped:
    # the operator's own gate still applies to this run.
    assert run_operator(legacy, "read it", "messaging", [],
                        preapproved=False,
                        task_id="t1") == "ran"
    assert legacy.calls == ["read it"]
    # Lane is a safety property (foreground/background): an
    # operator that cannot honour it is refused, not downgraded.
    with pytest.raises(OperatorContractError):
        run_operator(legacy, "read it", "messaging", [],
                     lane="background")
    assert legacy.calls == ["read it"]


def test_run_operator_passes_supported_keywords():
    from functools import partial

    from friday.human.operator_contract import (
        OperatorContractError, run_operator,
        supports_preapproved)

    class Modern:
        def __init__(self):
            self.seen = None

        def run(self, goal, toggle, steps, *, lane="foreground",
                task_id="", preapproved=False):
            self.seen = (lane, task_id, preapproved)
            return "ok"

    modern = Modern()
    assert supports_preapproved(modern) is True
    assert run_operator(modern, "send", "messaging", [],
                        lane="background", task_id="t9",
                        preapproved=True) == "ok"
    assert modern.seen == ("background", "t9", True)

    class Kwargs:
        def run(self, goal, toggle, steps, **kwargs):
            return kwargs

    assert run_operator(Kwargs(), "send", "messaging", [],
                        preapproved=True) == {"preapproved": True}

    # A partial that already bound preapproved=True honours a
    # matching request; a conflicting one is refused.
    class Bound:
        pass

    bound = Bound()
    bound.run = partial(modern.run, preapproved=True)
    assert supports_preapproved(bound) is True
    assert run_operator(bound, "send", "messaging", [],
                        preapproved=True) == "ok"
    with pytest.raises(OperatorContractError):
        run_operator(bound, "send", "messaging", [],
                     preapproved=False)
