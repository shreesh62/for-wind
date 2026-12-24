"""GUI observation planner (slice 8): export-first is the default.

Reading WhatsApp/Instagram through the GUI is automated collection
under Meta's terms even when logged in, and opening a thread sends
seen/blue-tick state. So observation is behind an explicit
risk-acceptance toggle (default OFF), with hard caps, stop-on-first
-warning, and the seen-receipt warning shown before it can run.
This module only plans; it never opens anything and never sends.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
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
        # Re-typed vs mutation: allowed="false" must never
        # serialise as consent, and steps/caps are copies so
        # a consumer cannot widen the plan it was handed.
        from friday.memory.interfaces import (
            is_secret_key_name, redact_bounded)

        def _texts(value, limit=100):
            if not isinstance(value, (list, tuple)):
                return []
            return [redact_bounded(v)[:1000]
                    for v in list(value)[:limit]
                    if isinstance(v, str)]

        def _action(step):
            # "send_message "/"SEND"/"send-message"/
            # zero-width spellings are the same send step.
            import re as _re
            import unicodedata as _ud
            raw = step.get("action")
            if not isinstance(raw, str):
                return ""
            text = _ud.normalize("NFKC", raw)
            text = "".join(ch for ch in text
                           if _ud.category(ch) != "Cf")
            return _re.sub(r"[^a-z]+", "_",
                           text.lower()).strip("_")

        steps = []
        _refused = bool(_texts(self.refusals)) or (
            isinstance(self.steps, (list, tuple)) and any(
                isinstance(s, dict) and _action(s) in
                ("send", "send_message", "sendmessage", "reply")
                for s in self.steps))
        if isinstance(self.steps, (list, tuple)):
            for step in list(self.steps)[:1100]:
                if isinstance(step, dict):
                    steps.append({
                        str(k)[:100]: (
                            "[redacted]"
                            if is_secret_key_name(k)
                            else redact_bounded(v)[:500]
                            if isinstance(v, str) else v)
                        for k, v in list(step.items())[:16]
                        if isinstance(v, (str, int, float, bool))
                        or v is None})
        caps = self.caps if isinstance(
            self.caps, ObservationCaps) else ObservationCaps()
        return {
            # A refusal (or a send step) beside allowed=True
            # is not consent to observe.
            "allowed": self.allowed is True and not _refused
            and self.mode in ("preview_only", "open_changed"),
            "mode": self.mode if self.mode in (
                "export_first", "preview_only",
                "open_changed") else "export_first",
            "steps": steps, "refusals": _texts(self.refusals),
            "warnings": _texts(self.warnings),
            "caps": {
                name: (value if isinstance(value, int)
                       and not isinstance(value, bool)
                       and 0 <= value <= 100000 else 0)
                for name, value in vars(caps).items()}}


def plan_observation(*, messaging_enabled: bool, learning_enabled: bool,
                     risk_accepted: bool = False,
                     mode: str = "preview_only",
                     changed_chats: Sequence[str] = (),
                     excluded_chats: Sequence[str] = (),
                     caps: ObservationCaps = None,
                     runs_today: int = 0,
                     surface_state: str = "ok") -> ObservationPlan:
    """Plan one bounded run, or refuse honestly. Never sends."""
    # Fresh caps per call: a shared mutable default would let
    # one caller raise every later run's limits.
    caps = replace(caps) if isinstance(caps, ObservationCaps) \
        else ObservationCaps()
    refusals = []
    caps_valid = True
    for field_name in ("max_chats_per_run", "max_messages_per_run",
                       "max_minutes_per_run", "max_runs_per_day"):
        value = getattr(caps, field_name)
        if isinstance(value, bool) or not isinstance(value, int) \
                or value < 0:
            # A negative cap sliced [:-1] would plan almost
            # every chat instead of none.
            refusals.append(f"invalid observation cap: {field_name}")
            caps_valid = False
    # Hard ceilings: a huge cap must not plan an unbounded run.
    if caps_valid:
        caps.max_chats_per_run = min(caps.max_chats_per_run, 1000)
        caps.max_messages_per_run = min(
            caps.max_messages_per_run, 100000)
        caps.max_minutes_per_run = min(caps.max_minutes_per_run, 1440)
        caps.max_runs_per_day = min(caps.max_runs_per_day, 1000)
    runs_valid = not isinstance(runs_today, bool) and isinstance(
        runs_today, int) and runs_today >= 0
    if not runs_valid:
        refusals.append("invalid runs_today count")
    # Only a real True is consent: "false"/1 from a settings
    # round-trip must not switch observation on.
    if messaging_enabled is not True:
        refusals.append("Messaging toggle is off")
    if learning_enabled is not True:
        refusals.append("people learning is off")
    if risk_accepted is not True:
        refusals.append(
            "GUI observation risk not accepted (default off); "
            "use export-first import instead")
    if surface_state != "ok":
        # Fail closed: an unrecognised surface state is not
        # proof the surface is safe to observe.
        refusals.append(
            f"surface paused: {surface_state}; stop and ask the user, "
            "never retry-loop against a warning")
    if caps_valid and runs_valid and \
            runs_today >= caps.max_runs_per_day:
        refusals.append("daily observation cap reached")
    if mode not in ("preview_only", "open_changed"):
        refusals.append(f"unknown observation mode: {mode}")
    if refusals:
        return ObservationPlan(False, "export_first",
                               refusals=refusals, caps=caps)
    # A bare string is one chat name, not an iterable of chars.
    if isinstance(changed_chats, (str, bytes)):
        changed_chats = [changed_chats]
    if isinstance(excluded_chats, (str, bytes)):
        excluded_chats = [excluded_chats]
    try:
        from itertools import islice
        excluded_list = list(islice(excluded_chats, 10001))
        if len(excluded_list) > 10000:
            # Truncating the exclusion list could plan
            # observation of an excluded chat beyond the cap.
            return ObservationPlan(
                False, "export_first",
                refusals=["excluded chat list too large to "
                          "verify safely"], caps=caps)
        def _name(value):
            # Bytes are the same chat name encoded, not the
            # repr "b'Alice'" (which bypassed exclusions);
            # other non-strings are corrupt, not str()-able
            # identities. Overlong names are refused as
            # targets and cannot match an exclusion either.
            if isinstance(value, bytes):
                try:
                    value = value.decode("utf-8")
                except UnicodeDecodeError:
                    return ""
            if not isinstance(value, str):
                return ""
            # Zero-width/format chars and compatibility forms
            # must not disguise an excluded chat ("Alic\u200be"
            # planned observation of excluded "Alice").
            import unicodedata as _ud
            name = _ud.normalize("NFKC", value)
            name = "".join(
                ch for ch in name
                if _ud.category(ch) != "Cf").strip()
            return name if len(name) <= 200 else ""
        excluded = {_name(c).casefold() for c in excluded_list}
        excluded.discard("")
        changed = list(islice(changed_chats, 10001))
    except TypeError:
        return ObservationPlan(
            False, "export_first",
            refusals=["invalid chat list"], caps=caps)
    warnings = [SEEN_WARNING, RISK_COPY]
    if len(changed) > 10000:
        warnings.append(
            "changed chat list truncated at 10000; plan is "
            "partial, not a complete observation pass")
        changed = changed[:10000]
    seen = set()
    targets = []
    for chat in changed:
        name = _name(chat)
        if not name or name.casefold() in excluded \
                or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        targets.append(name)
    targets = targets[:caps.max_chats_per_run]
    steps = [{"action": "snapshot_chat_list", "lane": "background",
              "expect": "titles/previews/times only"}]
    # max_messages_per_run is a RUN budget: giving every chat
    # the full cap planned N x cap messages.
    remaining = caps.max_messages_per_run
    for index, chat in enumerate(targets):
        if mode == "preview_only":
            steps.append({"action": "read_preview", "chat": chat,
                          "lane": "background",
                          "expect": "preview text only; thread NOT "
                          "opened, no seen receipt"})
        elif remaining > 0:
            # Even split of the remaining run budget.
            budget = -(-remaining // (len(targets) - index))
            remaining -= budget
            steps.append({"action": "open_changed_chat", "chat": chat,
                          "lane": "background",
                          "expect": "bounded scroll to watermark; "
                          "seen/blue-tick WILL be sent",
                          "max_messages": budget})
    steps.append({"action": "stop_on_warning", "lane": "background",
                  "expect": "any warning/challenge/logout ends the run "
                  "and asks the user"})
    assert all(s["action"] not in ("send", "send_message", "reply")
               for s in steps), "observation must never send"
    return ObservationPlan(True, mode, steps=steps,
                           warnings=warnings, caps=caps)
