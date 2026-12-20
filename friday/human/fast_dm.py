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

    @property
    def routine_key(self) -> str:
        """Stable across message text: muscle memory per app+person."""
        return f"dm:{self.app}:{self.recipient.strip().lower()}"

    @property
    def clear_steps(self) -> List[RoutineStep]:
        """Decline cleanup: empty the speculative draft. Only run
        when the pre-confirm draft actually landed (preserve_draft
        refusal means the composer holds the user's own draft,
        which must never be cleared)."""
        cfg = APPS[self.app]
        return [RoutineStep("type", cfg["composer_label"], text="",
                            exact=True,
                            only_if_value=self.message)]

    @property
    def confirm_prompt(self) -> str:
        return (f"Send on {self.app} to {self.recipient}: "
                f"{self.message!r}? (yes/no)")


def parse_dm_command(text: str) -> Optional[DmPlan]:
    """Exact-shape parse only. Anything fuzzier returns None and
    the general planner handles it -- the fast path never guesses."""
    cleaned = " ".join((text or "").strip().split())
    for pattern in _PATTERNS:
        m = pattern.match(cleaned)
        if not m:
            continue
        app = m.group("app").lower()
        who = m.group("who").strip(" @'\"")
        msg = m.group("msg").strip(" '\"")
        if not who or not msg or len(who) > 60:
            return None
        return build_dm_plan(app, who, msg)
    return None


def build_dm_plan(app: str, recipient: str, message: str) -> DmPlan:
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
                    expect=message[:40], exact=True,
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


def resolve_recipient(candidates: List[str],
                      recipient: str) -> Optional[str]:
    """Exact (case-insensitive) unique match or None. Substring
    matches are ambiguity, not permission to guess a person."""
    exact = [c for c in candidates
             if c.strip().lower() == recipient.strip().lower()]
    return exact[0] if len(exact) == 1 else None


def instagram_thread_url(username: str) -> str:
    """Deep link when the handle is known: skips inbox+search."""
    return "https://www.instagram.com/direct/t/" + quote(
        username.strip().lstrip("@")) + "/"
