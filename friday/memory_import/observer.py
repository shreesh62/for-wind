"""GUI observation planner (slice 8): export-first is the default.

Reading WhatsApp/Instagram through the GUI is automated collection
under Meta's terms even when logged in, and opening a thread sends
seen/blue-tick state. So observation is behind an explicit
risk-acceptance toggle (default OFF), with hard caps, stop-on-first
-warning, and the seen-receipt warning shown before it can run.
This module only plans; it never opens anything and never sends.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Sequence

SEEN_WARNING = (
    "Opening a WhatsApp/Instagram chat marks it read/seen, exactly "
    "as if you opened it. Automated reading can also break Meta's "
    "terms and risk your account. Export-first import avoids both. "
    "Only enable this if you accept that risk.")
RISK_COPY = (
    "GUI observation is automated collection under WhatsApp/"
    "Instagram terms even in your own logged-in Chrome. JARVIS uses "
    "no stealth, no unofficial clients and no internal APIs, reads "
    "only changed chats you did not exclude, stops on any warning/"
    "challenge/logout, and never sends while observing. Nobody can "
    "promise your account is safe.")


@dataclass
class ObservationCaps:
    max_chats_per_run: int = 10
    max_messages_per_run: int = 300
    max_minutes_per_run: int = 10
    max_runs_per_day: int = 6


@dataclass
class ObservationPlan:
    allowed: bool
    mode: str = "export_first"     # export_first|preview_only|open_changed
    steps: List[dict] = field(default_factory=list)
    refusals: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=lambda: [SEEN_WARNING,
                                                         RISK_COPY])
    caps: ObservationCaps = field(default_factory=ObservationCaps)

    def to_dict(self) -> dict:
        return {"allowed": self.allowed, "mode": self.mode,
                "steps": self.steps, "refusals": self.refusals,
                "warnings": self.warnings, "caps": vars(self.caps)}


def plan_observation(*, messaging_enabled: bool, learning_enabled: bool,
                     risk_accepted: bool = False,
                     mode: str = "preview_only",
                     changed_chats: Sequence[str] = (),
                     excluded_chats: Sequence[str] = (),
                     caps: ObservationCaps = ObservationCaps(),
                     runs_today: int = 0,
                     surface_state: str = "ok") -> ObservationPlan:
    """Plan one bounded run, or refuse honestly. Never sends."""
    refusals = []
    if not messaging_enabled:
        refusals.append("Messaging toggle is off")
    if not learning_enabled:
        refusals.append("people learning is off")
    if not risk_accepted:
        refusals.append(
            "GUI observation risk not accepted (default off); "
            "use export-first import instead")
    if surface_state in ("warning", "challenge", "logged_out",
                         "rate_limited", "layout_changed"):
        refusals.append(
            f"surface paused: {surface_state}; stop and ask the user, "
            "never retry-loop against a warning")
    if runs_today >= caps.max_runs_per_day:
        refusals.append("daily observation cap reached")
    if mode not in ("preview_only", "open_changed"):
        refusals.append(f"unknown observation mode: {mode}")
    if refusals:
        return ObservationPlan(False, "export_first",
                               refusals=refusals, caps=caps)
    excluded = {c.lower() for c in excluded_chats}
    targets = [c for c in changed_chats
               if c.lower() not in excluded][:caps.max_chats_per_run]
    steps = [{"action": "snapshot_chat_list", "lane": "background",
              "expect": "titles/previews/times only"}]
    for chat in targets:
        if mode == "preview_only":
            steps.append({"action": "read_preview", "chat": chat,
                          "lane": "background",
                          "expect": "preview text only; thread NOT "
                          "opened, no seen receipt"})
        else:
            steps.append({"action": "open_changed_chat", "chat": chat,
                          "lane": "background",
                          "expect": "bounded scroll to watermark; "
                          "seen/blue-tick WILL be sent",
                          "max_messages": caps.max_messages_per_run})
    steps.append({"action": "stop_on_warning", "lane": "background",
                  "expect": "any warning/challenge/logout ends the run "
                  "and asks the user"})
    assert all(s["action"] not in ("send", "send_message", "reply")
               for s in steps), "observation must never send"
    return ObservationPlan(True, mode, steps=steps, caps=caps)
