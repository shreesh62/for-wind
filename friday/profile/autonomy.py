"""Autonomy gateway: broad toggles + standing rules decide, fast.

Order of judgement for one action:
1. Toggle OFF            -> denied, no prompt can override a disabled
                            capability the user switched off.
2. Matching standing rule (one-time approval remembered, within cap
   and expiry)           -> allowed. This is how JARVIS asks less
                            over time and becomes more itself.
3. Payments              -> always needs exact approval unless a
                            standing rule with a cap covers the amount.
                            Hard floor in every preset.
4. Preset level          -> FREE allow, NOTIFY allow+announce,
                            ASK needs one-time approval.
5. Existing ActionGate   -> if wired in, it still gets its say; a
                            denial there is final. Profile autonomy
                            widens *when we ask*, never overrides the
                            safety gate's hard denials.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from friday.profile.model import AutonomyLevel, Profile, StandingRule


@dataclass(frozen=True)
class ProfileDecision:
    allowed: bool
    needs_approval: bool
    notify: bool
    reason: str
    toggle: str
    rule_id: str = ""

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "needs_approval": self.needs_approval,
            "notify": self.notify,
            "reason": self.reason,
            "toggle": self.toggle,
            "rule_id": self.rule_id,
        }


def _rule_live(rule: StandingRule, now: Optional[datetime] = None) -> bool:
    if not rule.expires_at:
        return True
    try:
        expiry = datetime.fromisoformat(rule.expires_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) < expiry


class ProfileGate:
    def __init__(self, profile: Profile, action_gate: Any = None) -> None:
        self.profile = profile
        self._action_gate = action_gate

    def _matching_rule(self, toggle: str, action: str,
                       amount: Optional[float]) -> Optional[StandingRule]:
        for rule in self.profile.standing_rules:
            if rule.toggle != toggle or not _rule_live(rule):
                continue
            # Literal match only: a remembered approval is for that
            # exact action, never a glob the action text can widen.
            if action != rule.action_pattern:
                continue
            if toggle == "shopping_payments":
                # Payments: only a positive capped rule covering a
                # known positive amount may bypass exact approval.
                if rule.cap is None or rule.cap <= 0:
                    continue
                if amount is None or amount <= 0 or amount > rule.cap:
                    continue
            elif rule.cap is not None:
                if amount is None or amount > rule.cap:
                    continue
            return rule
        return None

    def check(self, toggle: str, action: str, *, target: str = "",
              amount: Optional[float] = None,
              capability: Any = None) -> ProfileDecision:
        level = self.profile.level(toggle)  # raises on unknown toggle

        if level == AutonomyLevel.OFF:
            return ProfileDecision(
                False, False, False,
                f"{toggle} is switched off in your profile", toggle)

        rule = self._matching_rule(toggle, action, amount)
        if rule is not None:
            decision = ProfileDecision(
                True, False, False,
                f"standing rule: always allow {action} ({toggle})",
                toggle, rule_id=rule.id)
        elif toggle == "shopping_payments":
            decision = ProfileDecision(
                False, True, False,
                "payments always need exact approval unless a capped "
                "standing rule covers them", toggle)
        elif level == AutonomyLevel.FREE:
            decision = ProfileDecision(
                True, False, False, f"{toggle} is set to free", toggle)
        elif level == AutonomyLevel.NOTIFY:
            decision = ProfileDecision(
                True, False, True, f"{toggle} is set to act and announce",
                toggle)
        else:  # ASK
            decision = ProfileDecision(
                False, True, False,
                f"{toggle} is set to ask first", toggle)

        if decision.allowed and self._action_gate is not None:
            # Omitting capability must not skip the safety gate:
            # derive it from toggle/action so denial stays final.
            gate = self._action_gate.authorize(
                capability if capability is not None
                else f"{toggle}:{action}", target)
            if not gate.allowed:
                return ProfileDecision(
                    False, gate.decision.value == "confirm", False,
                    f"safety gate: {gate.reason}", toggle,
                    rule_id=decision.rule_id)
        return decision

    def approve_once(self, toggle: str, action: str, *,
                     always: bool = False, cap: Optional[float] = None,
                     expires_at: Optional[str] = None) -> Optional[StandingRule]:
        """Record a one-time approval; with always=True it becomes a
        standing rule so JARVIS never asks for this again (within cap)."""
        if not always:
            return None
        if toggle == "shopping_payments" and (cap is None or cap <= 0):
            raise ValueError(
                "always-allow for payments needs a positive cap; "
                "uncapped payment rules are refused")
        if cap is not None and cap <= 0:
            raise ValueError("standing rule cap must be positive")
        rule = StandingRule(toggle=toggle, action_pattern=action,
                            cap=cap, expires_at=expires_at)
        self.profile.standing_rules.append(rule)
        return rule
