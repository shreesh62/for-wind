"""Deterministic fast path for "message X on Instagram/Gmail/WhatsApp".

Adopted mechanisms (licence-clean reimplementation, 2026-12-20
Gemini-claims research): Opensky/localdive exact-command fast path
(zero model calls for known shapes), openSkydive checked batching
(never batch through send), DeskDive confirm gate that synthetic
input cannot approve. JARVIS already had the confirm gate and
observation-bound operator; what was missing was a slot-parsed
macro, so every DM paid an LLM round-trip and a blind plan.

Shape: parse slots -> speculative pre-open steps (safe, reversible:
open inbox, search recipient, open thread, type draft) run while
the confirm turn is pending -> send step only after exact confirm,
fresh re-grounding, submit-guard idempotency in the operator.
Ambiguous recipient (multiple exact matches) refuses and asks;
never guesses a person. Message text is a slot, so the routine
key is stable across messages (slot-parameterised muscle memory).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import quote

from friday.human.routines import RoutineStep

APPS = {
    "instagram": {
        "inbox": "https://www.instagram.com/direct/inbox/",
        "search_label": "Search",
        "composer_label": "Message...",
        "send_label": "Send",
        "toggle": "messaging",
    },
    "whatsapp": {
        "inbox": "https://web.whatsapp.com/",
        "search_label": "Search or start new chat",
        "composer_label": "Type a message",
        "send_label": "Send",
        "toggle": "messaging",
    },
    "gmail": {
        "inbox": "https://mail.google.com/mail/u/0/#inbox",
        "search_label": "Search mail",
        "composer_label": "Message Body",
        "send_label": "Send",
        "toggle": "email",
    },
}

# "message jasleen on instagram saying hi" / "instagram pe jasleen
# ko message karo: hi" / "send 'hi' to jasleen on whatsapp"
_PATTERNS = [
    # Quoted message first: send 'meet at 5 to discuss' to <person> on
    # whatsapp -- the unquoted pattern would split at the "to" inside
    # the quotes and invent a recipient out of the message tail.
    re.compile(
        r"^send\s+(?P<q>['\"])(?P<msg>.+?)(?P=q)\s+to\s+"
        r"(?P<who>.+?)\s+on\s+"
        r"(?P<app>instagram|whatsapp|gmail)$", re.IGNORECASE),
    re.compile(
        r"^(?:message|dm|text)\s+(?P<who>.+?)\s+on\s+"
        r"(?P<app>instagram|whatsapp|gmail)(?:\s+"
        r"(?:saying|that)|\s*:)\s*(?P<msg>.+)$", re.IGNORECASE),
    re.compile(
        r"^send\s+(?P<msg>.+?)\s+to\s+(?P<who>.+?)\s+on\s+"
        r"(?P<app>instagram|whatsapp|gmail)$", re.IGNORECASE),
    re.compile(
        r"^(?P<app>instagram|whatsapp|gmail)\s+(?:pe|par)\s+"
        r"(?P<who>.+?)\s+ko\s+(?:message|dm)\s+"
        r"(?:karo|kar|bhejo|bhej)\s*(?:saying|:)?\s*(?P<msg>.+)$",
        re.IGNORECASE),
    re.compile(
        r"^(?P<who>.+?)\s+ko\s+(?P<app>instagram|whatsapp|gmail)\s+"
        r"(?:pe|par)\s+(?:message|dm)\s+(?:karo|kar|bhejo|bhej)\s*"
        r"(?:saying|:)?\s*(?P<msg>.+)$", re.IGNORECASE),
]


@dataclass
class DmPlan:
    app: str
    recipient: str
    message: str
    toggle: str
    pre_confirm_steps: List[RoutineStep] = field(default_factory=list)
    send_steps: List[RoutineStep] = field(default_factory=list)

    def __post_init__(self):
        if not isinstance(self.app, str) or self.app not in APPS \
                or not isinstance(self.recipient, str) \
                or not self.recipient.strip() \
                or len(self.recipient) > 60 \
                or "@" in self.recipient or "/" in self.recipient \
                or "\\" in self.recipient \
                or any(ord(c) < 32 or ord(c) == 127
                       for c in self.recipient) \
                or not isinstance(self.message, str) \
                or not self.message.strip() \
                or len(self.message) > 4000:
            raise ValueError("invalid DM plan")
        self.recipient = self.recipient.strip()
        self.toggle = APPS[self.app]["toggle"]
        for name in ("pre_confirm_steps", "send_steps"):
            steps = getattr(self, name)
            if steps is None:
                steps = []
            if not isinstance(steps, (list, tuple)) \
                    or len(steps) > 50 or not all(
                        isinstance(s, RoutineStep) for s in steps):
                raise ValueError("invalid DM plan steps")
            setattr(self, name, list(steps))


    def _valid_identity(self) -> bool:
        if not (self.app in APPS
                and self.toggle == APPS[self.app]["toggle"]
                and isinstance(self.recipient, str)
                and bool(self.recipient.strip())
                and len(self.recipient) <= 60
                and not any(ord(c) < 32 or ord(c) == 127
                            for c in self.recipient)
                and not any(c in self.recipient
                            for c in "@/\\")
                and isinstance(self.message, str)
                and bool(self.message.strip())
                and len(self.message) <= 4000):
            return False
        # Steps are bound to the identity: a mutated step
        # list (recipient click swapped, send target
        # changed, draft text altered) is not the plan the
        # confirm prompt names, however valid the identity
        # fields still read.  Runtime layout hashes and the
        # selector-heal flag are execution state, not
        # identity, and are ignored.
        try:
            expected = build_dm_plan(
                self.app, self.recipient.strip(),
                self.message)
        except ValueError:
            return False

        def _shape(steps):
            if not isinstance(steps, (list, tuple)):
                return None
            out = []
            for step in steps:
                if not isinstance(step, RoutineStep):
                    return None
                out.append((
                    step.action, step.target, step.text,
                    step.expect, step.exact is True,
                    step.preserve_draft is True,
                    step.allow_submit_keys is True,
                    step.optional is True, step.selector,
                    step.aria_label, step.only_if_value))
            return out

        return _shape(self.pre_confirm_steps) == \
            _shape(expected.pre_confirm_steps) \
            and _shape(self.send_steps) == \
            _shape(expected.send_steps)

    @property
    def routine_key(self) -> str:
        """Stable across message text: muscle memory per app+person."""
        if not self._valid_identity():
            return "dm:invalid"
        return f"dm:{self.app}:{self.recipient.strip().lower()}"

    @property
    def clear_steps(self) -> List[RoutineStep]:
        """Decline cleanup: empty the speculative draft. Only run
        when the pre-confirm draft actually landed (preserve_draft
        refusal means the composer holds the user's own draft,
        which must never be cleared)."""
        if not self._valid_identity():
            return []  # mutated plan clears nothing
        cfg = APPS[self.app]
        return [RoutineStep("type", cfg["composer_label"], text="",
                            exact=True,
                            only_if_value=self.message)]

    @property
    def confirm_prompt(self) -> str:
        if not self._valid_identity():
            return "Invalid message plan; nothing to confirm."
        return (f"Send on {self.app} to {self.recipient}: "
                f"{self.message!r}? (yes/no)")


# Unquoted instruction tails that are NOT message content:
# negation ("don't send", "bhejo mat"), deferral ("later",
# "at 9pm"), draft-only and a second send instruction.  The
# fast lane used to swallow these into the message text and
# would have sent them; refusing sends the shape to the
# general lane, which honours the constraint.  Quoted message
# content is literal and exempt.
_TAIL_REFUSAL = re.compile(
    r"(?:^|[,;]\s*|\s+but\s+|\s+par\s+|\s+pan\s+|\s+and\s+also\s+)"
    r"(?:don'?t|do\s+not|never|mat|nahi|nahin|nako)\b"
    r"[^.!?]*\b(?:send|bhej\w*|pathav\w*|press|enter)\b"
    r"|\b(?:bhejo|bhej\w*|send|pathav\w*)\s+"
    r"(?:mat|nako|nahi|nahin)\b"
    r"|\b(?:abhi\s+)?mat\s+(?:bhejo|bhej\w*|pathav\w*)\b"
    r"|(?:^|[,;]\s*|\s+but\s+)(?:wait|ruko|thamba|hold\s+on)\b"
    r"|\b(?:draft\s+only|just\s+draft|only\s+draft|"
    r"draft\s+rakho|draft\s+kar\s*(?:do|karo)?\s*$|"
    r"likh\s*(?:ke|kar)?\s+rakho)\b"
    r"|\band\s+also\s+(?:message|dm|text|send|email)\b"
    r"|(?:^|[,;.]\s*|\s+but\s+)(?:cancel\s+that|"
    r"cancel\s+kar\s+do|cancel\s+karo|never\s+mind|"
    r"actually\s+don'?t|forget\s+it|rehne\s+do)\s*\.?$"
    r"|\b(?:ask\s+me\s+first|show\s+me\s+first|"
    r"preview\s+dikhao)\b"
    r"|\b(?:unless|when)\s+(?:he|she|they|it)\b",
    re.IGNORECASE)
# Deferral/scheduling words trailing an unquoted message or
# sitting in the recipient slot ("Aarav later", "hi tomorrow"):
# a scheduled send is not an immediate send.
_DEFER_TAIL = re.compile(
    r"\b(?:later|tomorrow|tonight|kal|udya|parso|"
    r"kal\s+(?:subah|shaam|raat)|"
    r"in\s+\d+\s+(?:minutes?|hours?|mins?)|"
    r"after\s+(?:lunch|dinner|class|meeting|breakfast)|"
    r"at\s+\d{1,2}(?::\d{2}\s*(?:am|pm|baje)?|"
    r"\s*(?:am|pm|baje))|"
    r"\d{1,2}\s*(?:am|pm|baje))\s*$", re.IGNORECASE)
_BROADCAST = frozenset({
    "everyone", "everybody", "all", "all contacts",
    "all chats", "sabko", "sab", "saglyanna", "broadcast"})
# Attachment nouns are file identity, not message text.
_ATTACHMENT_MSG = re.compile(
    r"^(?:the|a|an|ye|yeh|woh|wo)?\s*"
    r"(?:photo|picture|image|file|document|doc|pdf|video|"
    r"audio|voice\s+note|attachment|screenshot)\b"
    r"|\.\w{2,5}\s*$", re.IGNORECASE)


def parse_dm_command(text: str) -> Optional[DmPlan]:
    """Exact-shape parse only. Anything fuzzier returns None and
    the general planner handles it -- the fast path never guesses."""
    if not isinstance(text, str) or len(text) > 10000:
        return None
    # Strip only: collapsing internal whitespace would alter
    # the exact message the user asked to send.
    cleaned = text.strip()
    for pattern in _PATTERNS:
        m = pattern.match(cleaned)
        if not m:
            continue
        app = m.group("app").lower()
        raw_who = " ".join(m.group("who").split())
        # @handle is exact identity only on instagram; on
        # whatsapp/gmail stripping it invents a display name.
        if raw_who.startswith("@") and app != "instagram":
            return None
        who = raw_who.strip(" @'\"")
        msg = m.group("msg").strip()
        # Strip one matching quote pair only, never characters
        # that are part of the message itself.
        quoted = "q" in m.groupdict() and bool(m.group("q"))
        if len(msg) >= 2 and msg[0] == msg[-1] \
                and msg[0] in "'\"":
            quoted = True
            msg = msg[1:-1]
        if not who or not msg or len(who) > 60 or len(msg) > 4000 \
                or "@" in who or "/" in who or "\\" in who \
                or any(ord(c) < 32 or ord(c) == 127 for c in who):
            return None
        # Ambiguous identity: broadcast, a list of people, or a
        # deferral swallowed into the recipient slot.  A group
        # name is one exact thread; "X and Y" is two people.
        if who.lower() in _BROADCAST or "," in who \
                or re.search(r"\s+(?:and|aur|ani)\s+", who,
                             re.IGNORECASE) \
                or _DEFER_TAIL.search(who):
            return None
        if not quoted and (_TAIL_REFUSAL.search(msg)
                           or _DEFER_TAIL.search(msg)
                           or _ATTACHMENT_MSG.search(msg)):
            return None
        # Secret-shaped content never enters a speculative
        # draft or a confirm prompt in this lane (the send
        # lane refuses it too); fail closed if unsure.
        try:
            from friday.secrets_text import contains_secret
            if contains_secret(msg):
                return None
        except Exception:  # noqa: BLE001
            return None
        return build_dm_plan(app, who, msg)
    return None


def build_dm_plan(app: str, recipient: str, message: str) -> DmPlan:
    if not isinstance(app, str) or app not in APPS:
        raise ValueError("unknown messaging app")
    if not isinstance(recipient, str) or not recipient.strip() \
            or len(recipient) > 60 \
            or any(ord(c) < 32 or ord(c) == 127 for c in recipient) \
            or "@" in recipient or "/" in recipient \
            or "\\" in recipient:
        raise ValueError("recipient must be a non-empty name")
    if not isinstance(message, str) or not message.strip() \
            or len(message) > 4000:
        raise ValueError("message must be non-empty text")
    recipient = recipient.strip()
    cfg = APPS[app]
    pre = [
        RoutineStep("open", cfg["inbox"],
                    expect="Messages" if app == "instagram" else ""),
        # Type straight into search: a focus click produces no
        # observable change and would fail verification.
        RoutineStep("type", cfg["search_label"], text=recipient,
                    exact=True),
        # Exact-recipient click: operator find() is exact-first;
        # ambiguity surfaces as repair/ask, never a guessed person.
        # exact=True: 'jasleen.k' is not 'jasleen'. A substring
        # neighbour must fail the draft (ask), never open the wrong
        # person's thread.
        RoutineStep("click", recipient, exact=True),
        # preserve_draft: speculative draft must never overwrite
        # an existing unsent composer draft (Stream C residual).
        RoutineStep("type", cfg["composer_label"], text=message,
                    expect=message, exact=True,
                    preserve_draft=True),
    ]
    send = [
        # Fresh observation + confirm gate + submit guard in the
        # operator govern this step; it is never batched or replayed
        # without a new exact confirm.
        # Layout change (draft bubble -> sent bubble, composer
        # clears) is the evidence; expect=message would be
        # "already present" as the draft and prove nothing.
        RoutineStep("click", cfg["send_label"], exact=True),
        RoutineStep("read", ""),
    ]
    return DmPlan(app=app, recipient=recipient, message=message,
                  toggle=cfg["toggle"], pre_confirm_steps=pre,
                  send_steps=send)


def instagram_thread_url(username: str) -> str:
    """Deep link when the handle is known: skips inbox+search."""
    if not isinstance(username, str):
        return ""
    handle = username.strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9._]+", handle or ""):
        return ""
    if not handle or len(handle) > 60 \
            or handle.strip(".") == "" \
            or handle.startswith(".") or handle.endswith(".") \
            or ".." in handle \
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127
                   for c in handle):
        return ""
    return "https://www.instagram.com/direct/t/" + quote(
        handle, safe="") + "/"
