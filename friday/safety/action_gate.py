"""Ch 35 — ActionGate: the permission gate wired into the execution path.

The :class:`~friday.safety.permission.PermissionManager` decides whether an action
may proceed autonomously, but a decision nobody asks for withholds nothing. This
module is the missing caller: it classifies an execution capability into a
:class:`PermissionLevel` plus a reversibility flag, asks the real manager, and
returns a decision the executor must honor **before** dispatching the step.

Confirmation philosophy (matching ``friday.actions.delivery.DeliveryGate``, which
this generalizes from delivery-only to every capability):

* A ``CONFIRM`` decision requires explicit approval. With no approval handler and
  no ``FRIDAY_AUTOCONFIRM``, the action is **withheld** — nothing irreversible ever
  happens silently by accident.
* ``FRIDAY_AUTOCONFIRM=1`` grants approval for ordinary CONFIRM
  actions, but never clears the hard floor (send / post / delete /
  agentic website operation): those need an approval handler's exact
  yes, matching the profile gate's floor.
* ``DENY`` is never approvable.

On confidence: this layer has no independent confidence estimate for a plan step.
Rather than invent one, it passes the honest value — ``0.0`` for an irreversible
action whose confidence is genuinely unknown, which lets the policy's existing
``irreversible_confidence_floor`` rule escalate it to ``CONFIRM``. A step that
carries its own confidence is passed through unchanged.

Delivery capabilities (``SEND_MESSAGE`` / ``SEND_EMAIL``) sit on the
same hard floor: they evaluate to CONFIRM here and are withheld
without an approval handler. ``DeliveryGate`` still performs its own
preview-and-confirm further down the path; two exact gates for an
irreversible external send is the safe direction, and notify-only
must never be sufficient for a send.

Import boundary (Ch 52): imports only ``friday.safety`` and stdlib. The capability
enum arrives as a plain value, so this module never imports ``friday.tools``.
It contains no application or site names (Axiom 15).
"""

from __future__ import annotations

import logging
import math
import os
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple

from friday.safety.permission import (
    Decision,
    PermissionLevel,
    PermissionManager,
    PermissionRequest,
    TrustZone,
)
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

# Capability name -> (permission level, reversible). Keyed by the capability's
# STRING value so this module needs no import of the tool registry.
_CAPABILITY_POLICY: dict = {
    # Observation — read-only, autonomous.
    "read_screen": (PermissionLevel.OBSERVATION, True),
    "read_dom": (PermissionLevel.OBSERVATION, True),
    "read_ui_controls": (PermissionLevel.OBSERVATION, True),
    "read_file": (PermissionLevel.OBSERVATION, True),
    "search_web": (PermissionLevel.OBSERVATION, True),
    "extract_web_content": (PermissionLevel.OBSERVATION, True),
    "check_process": (PermissionLevel.OBSERVATION, True),
    "recall_memory": (PermissionLevel.OBSERVATION, True),
    "verify_result": (PermissionLevel.OBSERVATION, True),
    "verify_goal": (PermissionLevel.OBSERVATION, True),
    "generate_text": (PermissionLevel.OBSERVATION, True),
    "summarize": (PermissionLevel.OBSERVATION, True),
    # Interaction — reversible UI input, autonomous.
    "open_application": (PermissionLevel.INTERACTION, True),
    "switch_window": (PermissionLevel.INTERACTION, True),
    "navigate_url": (PermissionLevel.INTERACTION, True),
    "click_element": (PermissionLevel.INTERACTION, True),
    "type_text": (PermissionLevel.INTERACTION, True),
    "scroll": (PermissionLevel.INTERACTION, True),
    # Agentic website operation — a model-per-step lane that can
    # click/type/send/delete inside one run with no per-action gate
    # of its own. Irreversible modification, never autonomous
    # interaction. (The legacy lane is also retired fail-closed in
    # the executor; this classification keeps every caller honest.)
    "operate_website": (PermissionLevel.MODIFICATION, False),
    # Modification — creates/changes state; reversible enough to notify.
    "create_file": (PermissionLevel.MODIFICATION, True),
    "write_file": (PermissionLevel.MODIFICATION, False),
    "edit_file": (PermissionLevel.MODIFICATION, True),
    "create_document": (PermissionLevel.MODIFICATION, True),
    "move_file": (PermissionLevel.MODIFICATION, False),
    "store_memory": (PermissionLevel.MODIFICATION, True),
    "download_file": (PermissionLevel.MODIFICATION, True),
    # Irreversible external effects.
    "upload_file": (PermissionLevel.MODIFICATION, False),
    "send_message": (PermissionLevel.MODIFICATION, False),
    "send_email": (PermissionLevel.MODIFICATION, False),
    # Destructive / privileged.
    "delete_file": (PermissionLevel.DELETION, False),
    "run_command": (PermissionLevel.ADMINISTRATIVE, False),
}

# Hard-floor capabilities: send/post/delete and the agentic lane.
# FRIDAY_AUTOCONFIRM never releases these; only an approval handler's
# exact yes does. (Post has no dedicated capability name yet;
# upload_file is its closest commit-shaped neighbour.)
_HARD_FLOOR_CAPABILITIES = frozenset({
    "send_message", "send_email", "delete_file", "upload_file",
    "operate_website",
})

# An unknown capability is treated as a modification rather than as observation:
# defaulting to the safer classification means a newly added capability cannot
# quietly acquire more authority than it was reviewed for.
_UNKNOWN_POLICY: Tuple[PermissionLevel, bool] = (PermissionLevel.MODIFICATION, False)


def _autoconfirm_enabled() -> bool:
    return os.environ.get("FRIDAY_AUTOCONFIRM", "0").strip().lower() in ("1", "true", "yes")


def capability_name(capability: Any) -> str:
    """The string name of a capability, whether enum or plain string.

    Never raises and never echoes an unbounded/hostile repr: an
    unnameable capability is "" (unknown policy, fail-safe)."""
    try:
        raw = getattr(capability, "value", capability)
        if not isinstance(raw, str) or len(raw) > 200:
            return ""
        name = raw.strip().lower()
        # Capability names are plain identifiers; anything else
        # (a pasted secret, control spoofing) is unnameable and
        # must not echo into decisions/audits.
        if not name or any(not (c.isascii() and (
                c.isalnum() or c in "_.-")) for c in name):
            return ""
        return name[:100]
    except Exception:  # noqa: BLE001 - naming must not break the gate
        return ""


def classify_capability(capability: Any) -> Tuple[PermissionLevel, bool]:
    """Return ``(level, reversible)`` for ``capability`` (safe default if unknown)."""
    return _CAPABILITY_POLICY.get(capability_name(capability), _UNKNOWN_POLICY)


@dataclass(frozen=True)
class GateDecision:
    """The gate's answer for one action, with the reason it can be audited by."""

    allowed: bool
    decision: Decision
    level: PermissionLevel
    reason: str
    approved_by: str = ""       # "autoconfirm" | "approval_handler" | ""
    capability: str = ""

    def __post_init__(self) -> None:
        # A constructed decision cannot fabricate release, and
        # release is bound to the capability: only a real True
        # on an allow/notify verdict for a reviewed non-hard-floor
        # capability, or on a confirm verdict with a known
        # approver (hard-floor/unknown capabilities: the exact
        # approval handler only, never autoconfirm), is allowed.
        # Anything else (deny, unknown decision, unapproved
        # confirm, "false"/1) is withheld.
        decision = self.decision if isinstance(
            self.decision, Decision) else Decision.DENY
        approved_by = self.approved_by if self.approved_by in (
            "autoconfirm", "approval_handler") else ""
        name = capability_name(self.capability)
        reviewed = name in _CAPABILITY_POLICY and \
            name not in _HARD_FLOOR_CAPABILITIES
        # Release is bound to the classified level too: an ALLOW
        # for read_file at KERNEL level (or a handler-approved
        # delete_file downgraded to OBSERVATION) is not a verdict
        # about that capability, however it was constructed.
        level_ok = isinstance(self.level, PermissionLevel) and \
            self.level is classify_capability(name)[0]
        allowed = self.allowed is True and level_ok and (
            (reviewed and decision in (Decision.ALLOW,
                                       Decision.NOTIFY))
            or (decision is Decision.CONFIRM and (
                approved_by == "approval_handler"
                or (reviewed and approved_by == "autoconfirm"))))
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "allowed", allowed)
        object.__setattr__(
            self, "approved_by", approved_by if allowed else "")
        object.__setattr__(
            self, "level", self.level if isinstance(
                self.level, PermissionLevel)
            else PermissionLevel.KERNEL)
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
        # Stored capability is the normalised name only: a raw
        # spelling must not echo control/secret text into audits.
        object.__setattr__(self, "capability", name)

    def to_dict(self) -> dict:
        # Serialisation must not fabricate: unknown decision reads
        # as deny, non-True allowed is False, an approval claim
        # only survives on an actually-allowed known approver, and
        # reason text is redacted + bounded.
        decision = self.decision.value if isinstance(
            self.decision, Decision) else Decision.DENY.value
        name = capability_name(self.capability)
        reviewed = name in _CAPABILITY_POLICY and \
            name not in _HARD_FLOOR_CAPABILITIES
        approver_ok = self.approved_by == "approval_handler" or (
            reviewed and self.approved_by == "autoconfirm")
        level_ok = isinstance(self.level, PermissionLevel) and \
            self.level is classify_capability(name)[0]
        allowed = self.allowed is True and level_ok and (
            (reviewed and decision in ("allow", "notify"))
            or (decision == "confirm" and approver_ok))
        if not allowed and decision in ("allow", "notify"):
            decision = Decision.DENY.value
        level = int(self.level) if isinstance(
            self.level, PermissionLevel) else int(PermissionLevel.KERNEL)
        reason = self.reason if isinstance(self.reason, str) else ""
        reason = "".join(
            c for c in reason[:5000]
            if ord(c) >= 32 and ord(c) != 127
            and unicodedata.category(c) != "Cf")
        try:
            from friday.secrets_text import redact as _redact
            reason = _redact(reason)
        except Exception:  # noqa: BLE001 - withhold, never raw
            reason = "[reason withheld]"
        approved_by = self.approved_by if allowed and approver_ok \
            and decision == "confirm" else ""
        capability = name
        return {
            "allowed": allowed,
            "decision": decision,
            "level": level,
            "reason": reason[:500],
            "approved_by": approved_by,
            "capability": capability,
        }


class ActionGate:
    """Consults the real PermissionManager before an action is executed.

    ``approval_fn(preview: str) -> bool`` asks the human when a decision is
    ``CONFIRM``. Absent a handler (and absent ``FRIDAY_AUTOCONFIRM``) a ``CONFIRM``
    is withheld — the fail-safe direction.
    """

    def __init__(
        self,
        *,
        manager: Optional[PermissionManager] = None,
        approval_fn: Optional[Callable[[str], bool]] = None,
        trust_zone: TrustZone = TrustZone.RESTRICTED,
    ) -> None:
        self._manager = manager or PermissionManager()
        self._approval_fn = approval_fn
        self._trust_zone = trust_zone

    @property
    def manager(self) -> PermissionManager:
        return self._manager

    def authorize(
        self,
        capability: Any,
        target: str = "",
        *,
        confidence: Optional[float] = None,
        trust_zone: Optional[TrustZone] = None,
    ) -> GateDecision:
        """Judge one action. Never raises — an internal error fails safe to withheld."""
        if not isinstance(target, str):
            # A non-string target cannot be previewed or bound
            # to an approval: it is unknown, never an empty
            # target a handler/autoconfirm can release blind.
            return GateDecision(
                allowed=False, decision=Decision.CONFIRM,
                level=classify_capability(capability)[0],
                reason="action target is not text; withheld "
                       "fail-closed",
                capability=capability_name(capability))
        target_truncated = len(target) > 500
        target = target[:500]
        name = capability_name(capability)
        level, reversible = classify_capability(capability)
        # Capability alone is not the action: clicking
        # "Delete account" / typing into a password field is
        # consequential however reversible a generic click is.
        if name in ("click_element", "type_text",
                    "navigate_url", "open_application",
                    "run_command") and \
                __import__("re").search(
                    r"(?i)\b(?:delete|remove|erase|wipe|pay|"
                    r"checkout|purchase|buy now|place order|"
                    r"send|submit|post|publish|password|"
                    r"transfer|uninstall|format|shutdown|"
                    r"sign out|log out|confirm payment|rm|del|format|shutdown)\b",
                    target):
            level, reversible = PermissionLevel.DELETION, False
            name = "delete_file" if name in (
                "click_element", "run_command") \
                else name

        if name in _HARD_FLOOR_CAPABILITIES:
            # Hard floor: no confidence claim, however high, turns a
            # send/post/delete into a notify. Confidence 0.0 lets the
            # policy's irreversible floor escalate to CONFIRM, where
            # only an approval handler can release it.
            confidence = 0.0
        elif confidence is None:
            # No independent confidence signal at this layer. For an irreversible
            # action that genuinely-unknown confidence is 0.0, which lets the
            # policy's irreversible-confidence floor escalate to CONFIRM.
            confidence = 1.0 if reversible else 0.0

        if isinstance(confidence, bool) or not isinstance(
                confidence, (int, float)):
            confidence = 0.0
        elif isinstance(confidence, int):
            # Clamp by comparison: float(huge) raises OverflowError,
            # and authorize() must never raise.
            confidence = 1.0 if confidence >= 1 else 0.0
        elif not math.isfinite(confidence):
            confidence = 0.0
        confidence = min(1.0, max(0.0, float(confidence)))
        if trust_zone is not None and not isinstance(
                trust_zone, TrustZone):
            # An explicitly supplied unknown zone ("hostile" as a
            # string, 1, ...) must not silently fall back to a
            # trusted default zone.
            zone = TrustZone.HOSTILE
        else:
            zone = trust_zone if isinstance(trust_zone, TrustZone) else (
                self._trust_zone if isinstance(self._trust_zone, TrustZone)
                else TrustZone.HOSTILE)
        try:
            verdict = self._manager.evaluate(
                PermissionRequest(
                    action=f"{name}:{target}"[:200],
                    level=level,
                    trust_zone=zone,
                    reversible=reversible,
                    confidence=confidence,
                )
            )
        except Exception as exc:  # noqa: BLE001 — fail safe, never fail open
            logger.warning("permission evaluation failed for %s: %s", name, exc_note(exc))
            return GateDecision(
                allowed=False, decision=Decision.DENY, level=level,
                reason=f"permission evaluation failed: {exc_note(exc)}", capability=name,
            )

        if not isinstance(getattr(verdict, "decision", None), Decision):
            # An unknown verdict is not an approval path.
            return GateDecision(
                allowed=False, decision=Decision.DENY, level=level,
                reason="permission verdict unknown; withheld fail-closed",
                capability=name)
        # Sanitise the verdict's level/reason: a duck-typed manager
        # must not smuggle an unbounded or non-string reason, or a
        # bogus level, into the audited decision.
        if getattr(verdict, "level", None) is not level:
            # A verdict about a different level is not a verdict
            # about this action (downgraded audit/release).
            return GateDecision(
                allowed=False, decision=Decision.DENY, level=level,
                reason="permission verdict level mismatch; "
                       "withheld fail-closed",
                capability=name)
        vlevel = level
        vreason = verdict.reason if isinstance(
            getattr(verdict, "reason", None), str) else ""
        vreason = vreason[:500]

        if verdict.decision in (Decision.ALLOW, Decision.NOTIFY) \
                and name in _CAPABILITY_POLICY \
                and name not in _HARD_FLOOR_CAPABILITIES:
            return GateDecision(
                allowed=True, decision=verdict.decision, level=vlevel,
                reason=vreason, capability=name,
            )

        if verdict.decision == Decision.DENY:
            return GateDecision(
                allowed=False, decision=Decision.DENY, level=vlevel,
                reason=vreason, capability=name,
            )
        # Hard-floor or unknown capability with an ALLOW/NOTIFY
        # verdict (custom policy floor, duck-typed manager) still
        # needs the exact approval path below: send/post/delete
        # and unreviewed capabilities never release on a manager
        # verdict alone. It is treated as CONFIRM.

        # CONFIRM — approval required. Autoconfirm is an explicit
        # opt-in for ordinary confirms only; it never clears the
        # hard floor.
        if _autoconfirm_enabled() \
                and name in _CAPABILITY_POLICY \
                and name not in _HARD_FLOOR_CAPABILITIES:
            # Autoconfirm is for reviewed ordinary capabilities
            # only: an unknown capability is not ordinary.
            return GateDecision(
                allowed=True, decision=Decision.CONFIRM, level=vlevel,
                reason=f"{vreason}; approved via FRIDAY_AUTOCONFIRM",
                approved_by="autoconfirm", capability=name,
            )
        if self._approval_fn is not None:
            if target_truncated:
                # Approval binds to the previewed target: a tail
                # past the preview cap was never shown, so a yes
                # would approve a different action than displayed.
                return GateDecision(
                    allowed=False, decision=Decision.CONFIRM,
                    level=vlevel,
                    reason=(f"{vreason}; target too long to preview "
                            "exactly, so the action was withheld"),
                    capability=name)
            # The preview is what the human approves: control/
            # format characters must not spoof extra approval
            # lines, and a secret in the target must not leak
            # into the prompt/log.
            clean_target = "".join(
                c for c in target
                if ord(c) >= 32 and ord(c) != 127
                and unicodedata.category(c) != "Cf")
            try:
                from friday.secrets_text import redact as _redact
                clean_target = _redact(clean_target[:1000])
            except Exception:  # noqa: BLE001 - withhold, never raw
                clean_target = "[target withheld]"
            # Cap above the 500-char target cap so the whole
            # (cleaned) target is always inside the preview.
            preview = (f"{name} -> {clean_target}"
                       if clean_target else name)[:1000]
            try:
                approved = self._approval_fn(preview) is True
            except Exception as exc:  # noqa: BLE001 — an error is not an approval
                logger.warning("approval handler failed for %s: %s", name, exc_note(exc))
                return GateDecision(
                    allowed=False, decision=Decision.CONFIRM, level=vlevel,
                    reason=f"approval handler error: {exc_note(exc)}", capability=name,
                )
            if approved:
                return GateDecision(
                    allowed=True, decision=Decision.CONFIRM, level=vlevel,
                    reason=f"{vreason}; approved by handler",
                    approved_by="approval_handler", capability=name,
                )
            return GateDecision(
                allowed=False, decision=Decision.CONFIRM, level=vlevel,
                reason=f"{vreason}; approval declined", capability=name,
            )

        return GateDecision(
            allowed=False, decision=Decision.CONFIRM, level=vlevel,
            reason=(f"{vreason}; no approval handler and FRIDAY_AUTOCONFIRM "
                    "is off, so the action was withheld"),
            capability=name,
        )
