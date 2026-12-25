"""Stream A holdouts: non-finite money must never widen approval.

Unseen variations around capped standing rules: NaN compares False
against everything, inf is an uncapped cap in disguise, and bool is
an int subclass. None may turn exact approval into standing allow.
"""
import math

import pytest

from friday.profile.autonomy import ProfileGate
from friday.profile.model import Profile, StandingRule

BAD = [math.nan, math.inf, -math.inf, True, "50", None, 0, -1]


def _gate(toggle, action, cap, **rule_kw):
    profile = Profile(user_name="Holdout", autonomy_preset="limitless")
    profile.standing_rules.append(StandingRule(
        toggle=toggle, action_pattern=action, cap=cap, **rule_kw))
    return profile, ProfileGate(profile)


@pytest.mark.parametrize("amount", BAD)
def test_payment_bad_amount_needs_exact_approval(amount):
    _, gate = _gate("shopping_payments", "buy train ticket", 250.0)
    d = gate.check("shopping_payments", "buy train ticket",
                   amount=amount)
    assert not d.allowed and d.needs_approval


@pytest.mark.parametrize("cap", BAD)
def test_payment_bad_cap_never_stands(cap):
    _, gate = _gate("shopping_payments", "renew domain", cap)
    d = gate.check("shopping_payments", "renew domain", amount=10.0)
    assert not d.allowed and d.needs_approval


@pytest.mark.parametrize("amount", [math.nan, math.inf, -5, "3"])
def test_capped_nonpayment_rule_bad_amount_not_allowed(amount):
    profile, gate = _gate("files", "export archive", 10.0)
    profile.set_level("files", 1)  # ASK: only the rule could allow
    d = gate.check("files", "export archive", amount=amount)
    assert not d.allowed


def test_legit_capped_rules_still_allow_at_and_under_cap():
    # Fresh gate per amount: the cap is a cumulative window
    # cap, so one allowed 40 spend exhausts it.
    for amount in (40, 0.01):
        _, gate = _gate("shopping_payments", "buy book", 40)
        assert gate.check("shopping_payments", "buy book",
                          amount=amount).allowed
    _, gate = _gate("shopping_payments", "buy book", 40)
    assert not gate.check("shopping_payments", "buy book",
                          amount=40.01).allowed
    # Cumulative: at-cap then anything more needs approval.
    _, gate = _gate("shopping_payments", "buy book", 40)
    assert gate.check("shopping_payments", "buy book",
                      amount=40).allowed
    assert not gate.check("shopping_payments", "buy book",
                          amount=0.01).allowed


@pytest.mark.parametrize("cap", [math.nan, math.inf, True, "9", 0])
def test_approve_once_refuses_bad_cap_and_unknown_toggle(cap):
    gate = ProfileGate(Profile(user_name="Holdout"))
    with pytest.raises(ValueError):
        gate.approve_once("shopping_payments", "pay rent",
                          always=True, cap=cap)
    with pytest.raises(ValueError):
        gate.approve_once("not_a_toggle", "anything",
                          always=True, cap=5)
    assert gate.profile.standing_rules == []


def test_validate_flags_nonfinite_cap_and_gate_survives_bad_expiry():
    profile, gate = _gate("shopping_payments", "pay fee", math.inf,
                          expires_at=12345)
    assert any("finite" in p for p in profile.validate())
    d = gate.check("shopping_payments", "pay fee", amount=1.0)
    assert not d.allowed and d.needs_approval
