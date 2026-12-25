"""Ch 35 — PermissionManager: classify every action by permission level and
trust zone, then decide whether it may proceed autonomously, requires
notification, or requires explicit confirmation.

The PermissionManager is the runtime guardian that consults the constitutional
:class:`~friday.safety.policy.SafetyPolicy` (Constitution Article IX). It maps a
:class:`PermissionLevel` to a base :class:`Decision`, escalates that decision
toward safety for untrusted/hostile environments, and fails safe for
irreversible low-confidence actions. It never de-escalates a decision and never
returns ALLOW/NOTIFY for a forbidden level.

Import boundary (Ch 52): this module imports only stdlib, ``friday.events``
(for kernel event emission), and ``friday.safety.policy`` (a sibling within
``friday.safety``). It MUST NOT import memory/competence/learning/resources/
identity modules. Kernel wiring (``attach`` and event emissions) subscribes to
``action.requested`` and publishes ``permission.granted``/``permission.denied``.
"""

from __future__ import annotations

import math
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Optional

from friday.events.event import make_event
from friday.exc_note import exc_note
from friday.safety.policy import SafetyPolicy


class PermissionLevel(IntEnum):
    """Ch 35 — nine ascending permission levels; higher = more dangerous."""

    OBSERVATION = 0     # read/inspect/hover — autonomous
    INTERACTION = 1     # click/type/navigate — autonomous
    MODIFICATION = 2    # create files, send messages — notify
    DELETION = 3        # delete files, close apps — confirm
    FINANCIAL = 4       # purchases, transfers — always confirm
    IDENTITY = 5        # passwords, auth tokens — always confirm + vault
    ADMINISTRATIVE = 6  # system settings — always confirm
    KERNEL = 7          # kernel/self-modification — forbidden autonomously
    HARDWARE = 8        # device/hardware control — always confirm


class TrustZone(str, Enum):
    """Ch 35.3 — environment trust classification."""

    TRUSTED = "trusted"
    VERIFIED = "verified"
    RESTRICTED = "restricted"
    UNTRUSTED = "untrusted"
    HOSTILE = "hostile"


class Decision(str, Enum):
    """Ch 35 — the four possible verdicts, ordered from permissive to safe."""

    ALLOW = "allow"      # proceed autonomously
    NOTIFY = "notify"    # proceed but announce
    CONFIRM = "confirm"  # require explicit user approval
    DENY = "deny"        # never allowed


# Safety ordering: a larger index is strictly "more toward safety". Used to keep
# every escalation monotonic — the manager never de-escalates a decision.
_SAFETY_ORDER: dict[Decision, int] = {
    Decision.ALLOW: 0,
    Decision.NOTIFY: 1,
    Decision.CONFIRM: 2,
    Decision.DENY: 3,
}


def _safer(a: Decision, b: Decision) -> Decision:
    """Return whichever of ``a``/``b`` is further toward safety (never de-escalates)."""
    return a if _SAFETY_ORDER[a] >= _SAFETY_ORDER[b] else b


def _strict_level(value: Any) -> Optional[PermissionLevel]:
    if isinstance(value, PermissionLevel):
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    try:
        return PermissionLevel(value)
    except ValueError:
        return None


def _strict_zone(value: Any) -> Optional[TrustZone]:
    return value if isinstance(value, TrustZone) else None


def _confidence(value: Any) -> float:
    """Finite confidence in [0,1]; anything else is unknown = 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    if isinstance(value, int):
        # Clamp by comparison: float(huge) raises OverflowError.
        return 1.0 if value >= 1 else 0.0 if value <= 0 else float(value)
    return min(1.0, max(0.0, value)) if math.isfinite(value) else 0.0


def _floor(policy) -> float:
    """Policy floor re-sanitised at use time (a floor mutated to
    NaN/a string after construction must not disable the gate)."""
    floor = getattr(policy, "irreversible_confidence_floor", None)
    if isinstance(floor, bool) or not isinstance(floor, (int, float)):
        return 0.85
    if isinstance(floor, int):
        return 1.0 if floor >= 1 else 0.0 if floor <= 0 else float(floor)
    return min(1.0, max(0.0, floor)) if math.isfinite(floor) else 0.85


@dataclass(frozen=True)
class PermissionRequest:
    """Ch 35 — an immutable classified request for the manager to judge."""

    # Action text can embed a pasted secret: never in repr.
    action: str = field(repr=False)
    level: PermissionLevel
    trust_zone: TrustZone
    reversible: bool
    confidence: float


@dataclass(frozen=True)
class PermissionVerdict:
    """Ch 35 — an immutable decision plus the level judged and a short reason."""

    decision: Decision
    level: PermissionLevel
    # Reason can embed a pasted secret (mutated past
    # construction): never in repr/log output.
    reason: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        # A string "allow" compares equal to Decision.ALLOW (str
        # Enum): only a real Decision member is a verdict, and an
        # unknown level/reason never serialises as benign.
        if not isinstance(self.decision, Decision):
            object.__setattr__(self, "decision", Decision.DENY)
        if not isinstance(self.level, PermissionLevel):
            object.__setattr__(self, "level", PermissionLevel.KERNEL)
        # The manager never ALLOWs/NOTIFYs DELETION or above
        # (base decision is CONFIRM there, forbidden is DENY):
        # such a verdict is fabricated, whatever policy was used.
        if self.decision in (Decision.ALLOW, Decision.NOTIFY) \
                and self.level >= PermissionLevel.DELETION:
            object.__setattr__(self, "decision", Decision.DENY)
        reason = self.reason[:5000] if isinstance(
            self.reason, str) else ""
        reason = "".join(
            c for c in reason
            if ord(c) >= 32 and ord(c) != 127
            and unicodedata.category(c) != "Cf")
        try:
            from friday.secrets_text import redact as _redact
            reason = _redact(reason)
        except Exception:  # noqa: BLE001 - withhold, never raw
            reason = "[reason withheld]"
        object.__setattr__(self, "reason", reason[:500])


class PermissionManager:
    """Ch 35 — decide autonomy vs confirmation for every action."""

    def __init__(self, *, policy: SafetyPolicy = None) -> None:
        # A non-policy object is not a policy: its missing/duck-typed
        # methods must never loosen the gate.
        self.policy: SafetyPolicy = policy if isinstance(
            policy, SafetyPolicy) else SafetyPolicy.default()
        self._kernel: Any = None
        self._attach_lock = threading.Lock()
        self.last_error = ""

    def evaluate(self, request: PermissionRequest) -> PermissionVerdict:
        """Judge ``request`` and return a :class:`PermissionVerdict`.

        The order of checks is deliberate and fails safe:

        1. Forbidden levels are always DENY (Property 1: never ALLOW/NOTIFY for a
           forbidden level).
        2. Irreversible actions below the confidence floor are CONFIRM
           (Property 3: never ALLOW when irreversible + low-confidence).
        3. Levels the policy always confirms are CONFIRM (Property 2).
        4. Otherwise a base decision by level: OBSERVATION/INTERACTION → ALLOW,
           MODIFICATION → NOTIFY, everything else → CONFIRM.
        5. Trust-zone escalation nudges the decision one step toward safety for
           UNTRUSTED/HOSTILE zones (HOSTILE may reach DENY for MODIFICATION+).
           Escalation is monotonic — it never de-escalates.
        6. Requirement 1.4: OBSERVATION/INTERACTION in a TRUSTED/VERIFIED zone is
           always ALLOW.
        """
        level = _strict_level(getattr(request, "level", None))
        if level is None:
            # Unknown level is never observation: fail closed.
            return PermissionVerdict(
                Decision.DENY, PermissionLevel.KERNEL,
                "unknown permission level; denied fail-closed")
        zone = _strict_zone(getattr(request, "trust_zone", None))
        reversible = getattr(request, "reversible", None) is True
        confidence = _confidence(getattr(request, "confidence", None))

        # 1. Hard boundary — forbidden levels can never be granted autonomously.
        if not isinstance(self.policy, SafetyPolicy):
            return PermissionVerdict(
                Decision.DENY, level,
                "permission policy corrupt; denied fail-closed")
        try:
            forbidden = self.policy.is_forbidden(level) is not False
            confirm = self.policy.requires_confirmation(level) is not False
        except Exception:  # noqa: BLE001 - corrupt policy fails closed
            return PermissionVerdict(
                Decision.DENY, level,
                "permission policy unreadable; denied fail-closed")
        if forbidden:
            return PermissionVerdict(
                Decision.DENY,
                level,
                f"level {level.name} is forbidden autonomously",
            )

        # 2/3/4. Candidate decision: irreversible+low-confidence,
        # policy-confirm levels and unknown zone are CONFIRM; safe
        # levels in a trusted/verified zone are ALLOW; otherwise
        # the base decision by level. No early return here: the
        # trust-zone escalation below must apply on top of every
        # candidate, or a HOSTILE zone's DENY for MODIFICATION+
        # would be bypassed by an earlier CONFIRM reason.
        floor = _floor(self.policy)
        if not reversible and confidence < floor:
            decision, reason = Decision.CONFIRM, (
                f"irreversible action below confidence floor "
                f"({confidence:.2f} < {floor:.2f})")
        elif confirm:
            decision, reason = Decision.CONFIRM, (
                f"level {level.name} always requires confirmation")
        elif zone is None:
            decision, reason = Decision.CONFIRM, (
                "unknown trust zone; confirmation required")
        elif level <= PermissionLevel.INTERACTION and zone in (
                TrustZone.TRUSTED, TrustZone.VERIFIED):
            decision, reason = Decision.ALLOW, (
                f"{level.name} in {zone.value} zone is autonomous")
        elif level <= PermissionLevel.INTERACTION:
            decision = Decision.ALLOW
            reason = f"base decision for {level.name}"
        elif level == PermissionLevel.MODIFICATION:
            decision = Decision.NOTIFY
            reason = f"base decision for {level.name}"
        else:
            decision = Decision.CONFIRM
            reason = f"base decision for {level.name}"

        # 5. Trust-zone escalation, monotonic toward safety.
        if zone == TrustZone.UNTRUSTED:
            escalated = _safer(decision, Decision.CONFIRM)
            if escalated != decision:
                decision = escalated
                reason = f"{level.name} escalated for untrusted zone"
        elif zone == TrustZone.HOSTILE:
            target = (Decision.DENY
                      if level >= PermissionLevel.MODIFICATION
                      else Decision.CONFIRM)
            escalated = _safer(decision, target)
            if escalated != decision:
                decision = escalated
                reason = f"{level.name} escalated for hostile zone"

        return PermissionVerdict(decision, level, reason)

    # --- kernel wiring (Ch 52 — kernel-driven; never raises into the tick loop) ---
    def attach(self, kernel: Any) -> bool:
        # Serialised: two concurrent attaches to different
        # kernels both passed the unattached check and both
        # subscribed, double-judging while verdicts emitted to
        # only the last-stored kernel.
        lock = getattr(self, "_attach_lock", None)
        if lock is None:
            lock = self._attach_lock = threading.Lock()
        with lock:
            return self._attach_locked(kernel)

    def _attach_locked(self, kernel: Any) -> bool:
        """Subscribe to ``action.requested`` so every action is judged (Req 1.5).

        Returns False (and stays unattached) when the kernel cannot
        be subscribed: a half-attached manager that emits into a
        kernel that never subscribed it would fabricate coverage.
        """
        if self._kernel is kernel:
            return True  # already subscribed; never double-judge
        if self._kernel is not None:
            # Already judging another kernel: subscribing a second
            # would double-judge while verdicts emit to only one,
            # and clearing _kernel on a failed re-attach would
            # strand the live first subscription. Refuse, keep
            # the proven attachment.
            self.last_error = ("permission attach refused: already "
                               "attached to another kernel")
            return False
        try:
            subscribed = kernel.subscribe(
                "action.requested", self._on_action_requested)
        except Exception as exc:  # noqa: BLE001 - visible, not fatal
            self._kernel = None
            self.last_error = f"permission attach failed: {exc_note(exc)}"
            return False
        _sub_id = subscribed.strip() if isinstance(
            subscribed, str) else ""
        if subscribed is not True and not (
                _sub_id and len(_sub_id) <= 200
                and re.fullmatch(
                    r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?",
                    _sub_id)
                and not re.search(
                    r"(?i)(fail|denied|refus|error|not[-_ ]|"
                    r"^(?:false|none|null|no|not|unsubscrib|"
                    r"nosubscrib)|^0$)",
                    _sub_id)):
            # Only a real subscription id (the kernel contract)
            # or exact True proves coverage: "false"/0/None/""
            # from a corrupt kernel is unproven, never attached.
            self._kernel = None
            self.last_error = "permission attach failed: subscribe refused"
            return False
        self._kernel = kernel
        return True

    def _on_action_requested(self, event: Any) -> None:
        """Judge an ``action.requested`` event and emit granted/denied (Req 1.5, 1.6).

        Reads the payload defensively. ``level`` may arrive as an int or a
        :class:`PermissionLevel`; ``trust_zone`` may arrive as a string. Missing
        required fields cause a skip. Wrapped in try/except so a malformed event
        can never raise into the kernel tick loop (Req 1.6).
        """
        try:
            payload = getattr(event, "payload", {}) or {}
            if not isinstance(payload, dict):
                payload = {}

            action = payload.get("action")
            if not isinstance(action, str) or not action.strip():
                self.last_error = "permission event skipped: no action"
                return
            # The emitted action is log-bound: control/format
            # characters spoof log lines and a token in the
            # action text must not ride into the event stream.
            # Redact a wider window BEFORE truncating, so a
            # secret straddling the emit cap is recognised whole
            # instead of leaking its prefix.
            action = "".join(
                c for c in action[:5000]
                if ord(c) >= 32 and ord(c) != 127
                and unicodedata.category(c) != "Cf")
            try:
                from friday.secrets_text import redact as _redact
                action = _redact(action)
            except Exception:  # noqa: BLE001 - withhold, never raw
                action = "[action withheld]"
            if not action.strip():
                self.last_error = ("permission event skipped: "
                                   "no action")
                return
            if len(action) > 200:
                # Truncation must be visible: two actions differing
                # only past the cap must not emit as one identity.
                action = action[:197] + "..."

            # Missing/invalid level is unknown, never OBSERVATION.
            level = _strict_level(payload.get("level"))
            if level is None:
                self.last_error = ("permission event failed: "
                                   "ValueError: unknown level")
                self._emit("permission.denied", {
                    "action": action, "level": int(PermissionLevel.KERNEL),
                    "reason": "unknown permission level; denied",
                    "decision": Decision.DENY.value})
                return

            try:
                trust_zone = TrustZone(payload.get("trust_zone"))
            except Exception:  # noqa: BLE001 — unknown zone stays unknown
                trust_zone = None

            reversible = payload.get("reversible") is True
            confidence = _confidence(payload.get("confidence"))

            request = PermissionRequest(
                action=action,
                level=level,
                trust_zone=trust_zone,
                reversible=reversible,
                confidence=confidence,
            )
            verdict = self.evaluate(request)

            if verdict.decision in (Decision.ALLOW, Decision.NOTIFY):
                self._emit(
                    "permission.granted",
                    {
                        "action": action,
                        "level": int(level),
                        "reason": verdict.reason,
                    },
                )
            else:
                self._emit(
                    "permission.denied",
                    {
                        "action": action,
                        "level": int(level),
                        "reason": verdict.reason,
                        "decision": verdict.decision.value,
                    },
                )
        except Exception as exc:  # noqa: BLE001 - never break loop
            # A permission evaluation that died emitted no
            # verdict; that must be visible, not read as handled.
            self.last_error = f"permission event failed: {exc_note(exc)}"
            return

    def _next_tick(self) -> int:
        """Best-effort next logical time from kernel health; defaults to 1."""
        try:
            tick = self._kernel.health().get("tick", 0)
            if isinstance(tick, bool) or not isinstance(tick, int) \
                    or tick < 0 or tick > 2 ** 53:
                return 1
            return tick + 1
        except Exception:  # noqa: BLE001 — health must never break emission
            return 1

    def _emit(self, event_type: str, payload: dict) -> None:
        """Publish a kernel event; no-op when no kernel is attached."""
        if self._kernel is None:
            return
        event = make_event(
            event_type,
            source="safety",
            logical_time=self._next_tick(),
            payload=payload,
        )
        self._kernel.publish_event(event)
