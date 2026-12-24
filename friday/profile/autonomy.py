"""Autonomy gateway: broad toggles + standing rules decide, fast.

Order of judgement for one action:
1. Toggle OFF            -> denied, no prompt can override a disabled
                            capability the user switched off.
2. Matching standing rule (one-time approval remembered, within cap
   and expiry)           -> allowed. This is how JARVIS asks less
                            over time and becomes more itself.
3. Hard floor            -> send / post / delete / account-change /
                            payment actions always need exact approval
                            unless an explicit standing rule with a
                            finite positive cap covers a known amount.
                            FREE and NOTIFY presets never clear the
                            floor; notify-only is not approval. The
                            floor is general (verb/capability shaped),
                            never per-app, per-person or per-task.
4. Preset level          -> FREE allow, NOTIFY allow+announce,
                            ASK needs one-time approval.
5. Existing ActionGate   -> if wired in, it still gets its say; a
                            denial there is final. Profile autonomy
                            widens *when we ask*, never overrides the
                            safety gate's hard denials.

An exact one-time approval granted by the user for this action is
handled by callers (the inbox ``preapproved`` path); it is not a
preset level and this gate never invents one.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from friday.profile.model import (
    TOGGLES, AutonomyLevel, Profile, StandingRule)


@dataclass(frozen=True)
class ProfileDecision:
    allowed: bool
    needs_approval: bool
    notify: bool
    reason: str
    toggle: str
    rule_id: str = ""

    def to_dict(self) -> dict:
        # Re-typed vs post-construction mutation: "false"/1
        # must never serialise as an allowed decision.
        def _text(value, limit=500):
            if not isinstance(value, str):
                return ""
            from friday.secrets_text import contains_secret
            if contains_secret(value):
                try:
                    from friday.escalation.core import redact
                    value = redact(value)
                except Exception:
                    value = "[redacted]"
            return value[:limit]
        return {
            "allowed": self.allowed is True,
            "needs_approval": self.needs_approval is True,
            "notify": self.notify is True,
            "reason": _text(self.reason),
            "toggle": _text(self.toggle, 64),
            "rule_id": _text(self.rule_id, 128),
        }


def _finite_number(value: Any) -> Optional[float]:
    """Finite real number or None. NaN/inf/bool/str never count:
    NaN comparisons are all False, so a NaN amount or cap would
    otherwise slip past every ``<=``/``>`` cap check and turn a
    capped standing rule into an uncapped approval."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _rule_live(rule: StandingRule, now: Optional[datetime] = None) -> bool:
    if rule.expires_at is None:
        return True
    # Corrupt falsy expiry (0/False/""/[]) is not "no expiry":
    # only None means the rule never expires.
    if not isinstance(rule.expires_at, str) or \
            not rule.expires_at:
        return False
    try:
        expiry = datetime.fromisoformat(rule.expires_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if not isinstance(current, datetime):
        return False
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current < expiry


# -- hard floor classification -------------------------------------------
# Capability names that commit an external/destructive effect by
# construction, whatever the surrounding goal text says.
_FLOOR_CAPABILITIES = {
    "send_message": "send", "send_email": "send", "send": "send",
    "post_message": "post", "publish": "post", "upload_file": "post",
    "delete_file": "delete", "delete": "delete",
    # Agentic website operation can click/type/send/delete inside the
    # run with no per-action gate of its own, so the whole capability
    # sits on the floor (the legacy lane itself is retired fail-closed
    # in the executor; this keeps any other caller honest too).
    "operate_website": "send",
}

# Commit verbs by floor kind. General action vocabulary only: no app,
# site, person or task names. Hinglish send forms included because
# goals arrive in Hinglish as often as in English.
_FLOOR_VERBS = {
    "send": ("send", "sending", "reply", "forward", "bhejo", "bhejdo",
             "bhej"),
    "post": ("post", "posting", "publish", "publishing", "upload",
             "uploading", "share", "submit", "submitting"),
    "delete": ("delete", "deleting", "remove", "removing", "erase",
               "wipe", "destroy", "trash", "rm", "del"),
    "payment": ("pay", "paying", "payment", "checkout", "purchase",
                "buy", "buying", "subscribe", "transfer",
                "donate", "donating", "charge", "redeem"),
}
# Verbs that are also common nouns ("message", "email", "text", "dm",
# "order", "book"): floor only in verb position -- clause-initial, or
# after "to"/"please" -- never as a bare task/label noun, so reading
# messages or opening order history stays free.
_POSITIONAL_VERBS = {
    "send": ("message", "dm", "text", "email", "mail"),
    "payment": ("order", "book"),
}
_ACCOUNT_PHRASES = (
    "delete account", "close account", "deactivate account",
    "change password", "reset password", "update password",
    "change email", "update email", "change phone", "update phone",
    "change security", "update security", "sign out all",
    "log out all", "logout all", "sign up", "register account",
    "create account", "revoke access", "grant access",
    "cancel subscription", "cancel my subscription",
    "unsubscribe", "activate account",
)
# Clause-initial verbs that only observe or draft. A commit verb in a
# later clause ("open mail and send the report") still floors; a
# commit noun inside the benign clause ("open the post", "read sent
# mail", "draft a post") does not.
_BENIGN_LEADS = frozenset((
    "read", "open", "view", "show", "check", "list", "search",
    "find", "play", "pause", "resume", "next", "previous", "look",
    "see", "tell", "what", "who", "when", "where", "why", "how",
    "is", "are", "do", "does", "draft", "compose", "write", "type",
    "draw", "create", "make", "edit", "copy", "rename", "download",
    "summarize", "summarise", "translate", "explain",
))
_NEGATIONS = frozenset(("not", "never", "no", "dont", "don't", "mat",
                        "nahi", "without"))
_LANE_PREFIX = re.compile(
    r"^(?:operator-step|operator|task|fast|scheduled|terminal|"
    r"routine|step)\s*:\s*")
_QUOTED = re.compile(r'"[^"]*"|\'[^\']*\s[^\']*\'')
_CLAUSE_SPLIT = re.compile(r"\s*(?:,|;|&|\band then\b|\bthen\b|\band\b)\s*")


def _floor_in_clause(clause: str) -> Optional[str]:
    tokens = [t for t in re.split(r"[^a-z0-9']+", clause) if t]
    if not tokens:
        return None
    text = " ".join(tokens)
    # Possessives/articles between verb and noun ("close my
    # account", "change my password") name the same commit.
    bare = " ".join(t for t in tokens if t not in (
        "my", "your", "the", "a", "an", "this", "that"))
    for phrase in _ACCOUNT_PHRASES:
        if phrase in text or phrase in bare:
            return "account"
    for phrase, kind in (
            ("wire money", "payment"),
            ("refund order", "payment"),
            ("refund payment", "payment"),
            ("place order", "payment"),
            ("confirm order", "payment"),
            ("sign contract", "account"),
            ("sign agreement", "account"),
            ("accept terms", "account"),
            ("format drive", "delete"),
            ("format disk", "delete")):
        if phrase in text or phrase in bare:
            return kind
    benign_lead = tokens[0] in _BENIGN_LEADS
    noun_guards = {"post": ("office", "code"),
                   "share": ("price", "prices", "market"),
                   "payment": ("history", "status", "details",
                               "receipt"),
                   "delete": ("key",)}
    for kind, verbs in _FLOOR_VERBS.items():
        for verb in verbs:
            for i, token in enumerate(tokens):
                if token != verb:
                    continue
                if verb in noun_guards and i + 1 < len(tokens) \
                        and tokens[i + 1] in noun_guards[verb]:
                    continue
                # "do not send" / "mat bhejo" instructs the opposite
                # of committing; it is not itself a commit.
                if any(t in _NEGATIONS for t in tokens[max(0, i - 3):i]):
                    continue
                if benign_lead:
                    # Only an infinitive commit inside a benign clause
                    # floors ("open mail to send the report"); commit
                    # nouns and labels being read/opened do not.
                    if i == 0 or tokens[i - 1] != "to":
                        continue
                return kind
    for kind, verbs in _POSITIONAL_VERBS.items():
        for i, token in enumerate(tokens):
            if token not in verbs or len(tokens) < 2:
                continue
            if any(t in _NEGATIONS for t in tokens[max(0, i - 3):i]):
                continue
            if i == 0 or tokens[i - 1] in ("to", "please"):
                # "order history" / "book club" are nouns, not verbs.
                if token == "order" and tokens[1] in (
                        "history", "status", "details", "id"):
                    continue
                return kind
            # Hinglish verb position: "message karo", "dm bhejo"
            # (bhejo already floors above; karo completes the verb).
            if token in ("message", "dm") and i + 1 < len(tokens) \
                    and tokens[i + 1] in ("karo", "kar"):
                return kind
    return None


def hard_floor_kind(toggle: str, action: str,
                    capability: Any = None) -> Optional[str]:
    """Floor kind for an action, or None if presets may decide it.

    General classification over the capability name and the action
    text callers already pass (``send_email``, ``operator:<goal>``,
    ``operator-step:click Send``, ``task:<goal>`` ...). Quoted content
    is data being typed/sent, never the verb: ``type "delete this"``
    does not floor, ``send "hi" to ...`` does.
    """
    if toggle == "shopping_payments":
        return "payment"
    raw_cap = getattr(capability, "value", capability)
    cap = raw_cap.strip().lower() \
        if isinstance(raw_cap, str) and len(raw_cap) <= 200 \
        else ""
    if cap in _FLOOR_CAPABILITIES:
        return _FLOOR_CAPABILITIES[cap]
    # Capability spellings count alike: sendMessage,
    # message.send, email_send, pay_now all name a commit
    # capability; only the exact snake_case form floored.
    if isinstance(raw_cap, str) and len(raw_cap) <= 200:
        import unicodedata as _ud
        _cap_confusable = str.maketrans({
            "а": "a", "е": "e", "о": "o", "р": "p",
            "с": "c", "у": "y", "х": "x", "і": "i",
            "ј": "j", "ѕ": "s", "һ": "h", "т": "t",
            "м": "m", "в": "b", "к": "k", "н": "h",
            "А": "A", "Е": "E", "О": "O", "Р": "P",
            "С": "C", "У": "Y", "Х": "X", "І": "I",
            "Ј": "J", "Ѕ": "S", "Һ": "H", "Т": "T",
            "М": "M", "В": "B", "К": "K", "Н": "H",
            "ο": "o", "α": "a", "ε": "e", "ι": "i",
            "κ": "k", "ν": "v", "ρ": "p", "τ": "t",
            "χ": "x", "υ": "u", "μ": "u", "η": "n",
            "Ο": "O", "Α": "A", "Ε": "E", "Ι": "I",
            "Κ": "K", "Ν": "V", "Ρ": "P", "Τ": "T",
            "Χ": "X", "Υ": "U", "Μ": "U", "Η": "N"})
        folded = "".join(
            ch for ch in _ud.normalize("NFKC", raw_cap)
            if _ud.category(ch) != "Cf").translate(
                _cap_confusable)
        split = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])",
            "_", folded)
        cap_tokens = re.findall(r"[a-z]+", split.lower())
        cap_kinds = {
            "send": "send", "reply": "send", "forward": "send",
            "post": "post", "publish": "post",
            "upload": "post", "share": "post",
            "submit": "post", "delete": "delete",
            "remove": "delete", "erase": "delete",
            "wipe": "delete", "destroy": "delete",
            "pay": "payment", "payment": "payment",
            "checkout": "payment", "purchase": "payment",
            "buy": "payment", "subscribe": "payment",
            "transfer": "payment", "donate": "payment",
            "charge": "payment",
        }
        # A commit token anywhere in a multi-token capability
        # name floors it; a bare noun capability ("message"
        # alone, reading) does not.
        if len(cap_tokens) >= 2:
            for token in cap_tokens:
                if token in cap_kinds:
                    return cap_kinds[token]
    if isinstance(raw_cap, str) and len(raw_cap) > 200:
        # An overlong capability name cannot be proven
        # benign by truncating it.
        lowered = unicodedata.normalize(
            "NFKC", raw_cap).casefold()
        if any(word in lowered for word in (
                "send", "delete", "pay", "post", "upload",
                "publish", "transfer", "checkout")):
            return "send"
    if not isinstance(action, str):
        return None
    if len(action) > 200000:
        # Scanning only a 20000-char prefix let a commit
        # verb past the cap ride a FREE preset.
        return "send"
    # NFKC folds fullwidth/homoglyph forms; strip
    # zero-width/format characters that split commit verbs
    # ("se\u200bnd") past token matching.
    # NFKD + drop combining marks folds accented forms
    # (send with an accented e) to the plain verb; a small
    # general confusable fold covers Cyrillic/Greek lookalikes
    # splitting a commit verb past token matching.
    _confusable = str.maketrans({
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
        "һ": "h", "ԁ": "d", "ɡ": "g", "т": "t", "м": "m",
        "в": "b", "к": "k", "н": "h", "л": "l", "г": "r",
        "д": "d", "з": "3", "ο": "o", "α": "a",
        "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p",
        "τ": "t", "χ": "x", "υ": "u", "μ": "u", "η": "n",
        "β": "b", "γ": "y", "δ": "d", "λ": "l", "π": "n",
        "σ": "o", "ς": "c", "ω": "w", "φ": "p"})
    raw = "".join(
        ch for ch in unicodedata.normalize("NFKD", action)
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
    ).strip().lower().translate(_confusable)

    # A bare capability-shaped action name ("send_email") floors by
    # construction even when no capability argument was passed.
    if raw in _FLOOR_CAPABILITIES:
        return _FLOOR_CAPABILITIES[raw]
    text = _QUOTED.sub(" ", raw)
    while True:
        stripped = _LANE_PREFIX.sub("", text, count=1)
        if stripped == text:
            break
        text = stripped
    # A DM routine key (dm:<app>:<person>, optionally :draft/:clear)
    # names the speculative-draft lane, not a send; the send form
    # carries a trailing :send and floors by its verb below.
    if re.fullmatch(r"dm:[^:\s]+:[^:\s]+(?::(?:draft|clear))?", text):
        return None
    text = text.replace("_", " ").replace("-", " ")
    for clause in _CLAUSE_SPLIT.split(text):
        kind = _floor_in_clause(clause.strip())
        if kind is not None:
            return kind
    return None


class ProfileGate:
    def __init__(self, profile: Profile, action_gate: Any = None) -> None:
        self.profile = profile
        self._action_gate = action_gate

    def _matching_rule(self, toggle: str, action: str,
                       amount: Optional[float],
                       floor_kind: Optional[str] = None
                       ) -> Optional[StandingRule]:
        rules = self.profile.standing_rules
        if not isinstance(rules, list):
            return None
        for rule in rules[:256]:
            if not isinstance(rule, StandingRule):
                continue
            if rule.toggle != toggle or not _rule_live(rule):
                continue
            # Literal match only: a remembered approval is for that
            # exact action, never a glob the action text can widen.
            if action != rule.action_pattern:
                continue
            cap = _finite_number(rule.cap)
            known = _finite_number(amount)
            if floor_kind is not None:
                # Hard floor: only an explicit standing rule with a
                # finite positive cap covering a known finite
                # positive amount may bypass exact approval. An
                # uncapped remembered rule (however it was stored)
                # never clears send/post/delete/account/payment.
                if cap is None or cap <= 0:
                    continue
                if known is None or known <= 0 or known > cap:
                    continue
            elif rule.cap is not None:
                if cap is None or cap <= 0:
                    continue
                if known is None or known < 0 or known > cap:
                    continue
            return rule
        return None

    def check(self, toggle: str, action: str, *, target: str = "",
              amount: Optional[float] = None,
              capability: Any = None) -> ProfileDecision:
        level = self.profile.level(toggle)  # raises on unknown toggle
        if not isinstance(action, str) or not action.strip():
            return ProfileDecision(
                False, True, False,
                "corrupt action cannot be proven benign", toggle)

        if level == AutonomyLevel.OFF:
            return ProfileDecision(
                False, False, False,
                f"{toggle} is switched off in your profile", toggle)

        floor_kind = hard_floor_kind(toggle, action, capability)
        rule = self._matching_rule(toggle, action, amount, floor_kind)
        if rule is not None:
            decision = ProfileDecision(
                True, False, False,
                f"standing rule: always allow ({toggle})",
                toggle, rule_id=rule.id)
        elif floor_kind is not None:
            decision = ProfileDecision(
                False, True, False,
                f"{floor_kind} actions always need exact approval "
                "unless an explicit capped standing rule covers "
                "them; preset free/notify does not clear this floor",
                toggle)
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
            # Only a real True is an allow: "false"/1/unknown
            # from a duck-typed gate is a denial, never a pass.
            if getattr(gate, "allowed", None) is not True:
                raw = getattr(gate, "decision", None)
                value = getattr(raw, "value", raw)
                reason = getattr(gate, "reason", "")
                return ProfileDecision(
                    False, value == "confirm", False,
                    "safety gate: " + (
                        reason[:500] if isinstance(reason, str)
                        else "denied"), toggle,
                    rule_id=decision.rule_id)
        return decision

    def approve_once(self, toggle: str, action: str, *,
                     always: bool = False, cap: Optional[float] = None,
                     expires_at: Optional[str] = None) -> Optional[StandingRule]:
        """Record a one-time approval; with always=True it becomes a
        standing rule so JARVIS never asks for this again (within cap)."""
        if not isinstance(always, bool):
            raise ValueError("always must be a boolean")
        if not always:
            return None
        if not isinstance(toggle, str) or toggle not in TOGGLES:
            raise ValueError("unknown toggle")
        if not isinstance(action, str) or not action.strip() \
                or len(action) > 2000:
            raise ValueError(
                "standing rule action must be 1..2000 chars")
        if expires_at is not None:
            # Past expiry = dead rule (harmless, ignored by
            # _rule_live); malformed expiry is refused.
            try:
                if not isinstance(expires_at, str) \
                        or len(expires_at) > 64:
                    raise ValueError
                datetime.fromisoformat(
                    expires_at.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError(
                    "standing rule expiry must be an ISO time"
                ) from None
        if not isinstance(self.profile.standing_rules, list) \
                or len(self.profile.standing_rules) >= 256:
            raise ValueError("too many standing rules")
        finite_cap = _finite_number(cap)
        floor_kind = hard_floor_kind(toggle, action)
        if floor_kind is not None and (
                finite_cap is None or finite_cap <= 0):
            raise ValueError(
                f"always-allow for {floor_kind} actions needs a "
                "finite positive cap; uncapped hard-floor rules "
                "are refused")
        if cap is not None and (finite_cap is None or finite_cap <= 0):
            raise ValueError(
                "standing rule cap must be finite and positive")
        cap = finite_cap
        for existing in list(self.profile.standing_rules):
            if isinstance(existing, StandingRule) \
                    and existing.toggle == toggle \
                    and existing.action_pattern == action \
                    and _finite_number(existing.cap) == cap \
                    and existing.expires_at == expires_at:
                if _rule_live(existing):
                    return existing
                # An expired duplicate is dead: returning it
                # claimed a standing rule that never allows.
                self.profile.standing_rules.remove(existing)
        rule = StandingRule(toggle=toggle, action_pattern=action,
                            cap=cap, expires_at=expires_at)
        self.profile.standing_rules.append(rule)
        return rule
