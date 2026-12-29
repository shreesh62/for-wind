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
        # Observation plans may only contain observation
        # actions: any other step (send/delete/pay/unknown)
        # refuses the whole plan, however it is spelled.
        _allowed_actions = {"snapshot_chat_list", "read_preview",
                            "open_changed_chat", "stop_on_warning"}
        _refused = bool(_texts(self.refusals)) or (
            isinstance(self.steps, (list, tuple)) and any(
                not isinstance(s, dict)
                or _action(s) not in _allowed_actions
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


# ------------------------------------------------------------------ #
# Live-read executor (observer41)
#
# The planner above decides whether a run may happen; this
# executor is the only code that touches a surface, and it is
# structurally read-only: it calls snapshot()/read_preview()/
# open_chat() on an injected surface and nothing else -- there
# is no send path to reach, whatever the surface also offers.
# Consent is re-checked before the snapshot, before every chat
# read, and before every sink write, so flipping any toggle
# mid-run stops the run. Observed text is redacted before it
# reaches the sink, and the sink is the candidate store (review
# decides truth), never direct memory.
# ------------------------------------------------------------------ #

_PLATFORMS = ("whatsapp", "instagram")
_WARNING_MARKERS = (
    "log in", "login", "verify it's you", "verify its you",
    "suspicious", "temporarily blocked", "checkpoint",
    "security check", "confirm it's you", "account restricted",
    "unusual activity", "captcha")


def _norm_name(value) -> str:
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return ""
    if not isinstance(value, str):
        return ""
    import unicodedata as _ud
    name = _ud.normalize("NFKC", value)
    name = "".join(ch for ch in name
                   if _ud.category(ch) != "Cf").strip()
    return name if len(name) <= 200 else ""


def _redact_text(value, cap=2000) -> str:
    if not isinstance(value, str):
        return ""
    from friday.memory.interfaces import redact_bounded
    return redact_bounded(value[:20000])[:cap]


def run_observation(*, surface, sink, consent,
                    mode: str = "preview_only",
                    excluded_chats: Sequence[str] = (),
                    caps: ObservationCaps = None,
                    runs_today: int = 0,
                    clock=None) -> dict:
    """Run one bounded, consent-gated, read-only observation.

    ``consent(platform)`` must return a real True (platform is
    "" before the snapshot identifies the surface, then the
    verified platform). ``sink(record)`` receives one redacted
    record per chat read. Returns a typed result; a warning/
    challenge/logout state, a consent flip, an identity
    mismatch, or a cap stops the run and is reported, never
    retried against the surface."""
    import time as _time
    clock = clock if callable(clock) else _time.monotonic
    started = clock()

    def _consented(platform=""):
        try:
            return consent(platform) is True
        except Exception:
            return False

    def _result(status, detail, chats=0, messages=0, platform=""):
        return {"status": status, "detail": detail,
                "chats_read": chats, "messages_read": messages,
                "platform": platform, "mode": mode,
                "seen_receipts_sent": mode == "open_changed"
                and chats > 0}

    if surface is None or not callable(
            getattr(surface, "snapshot", None)):
        return _result("no_surface",
                       "no observation surface attached; "
                       "nothing was read")
    if not callable(sink) or not callable(consent):
        return _result("refused",
                       "observation sink/consent missing; "
                       "nothing was read")
    if mode not in ("preview_only", "open_changed"):
        return _result("refused",
                       f"unknown observation mode: {mode}")
    if not _consented(""):
        return _result("refused",
                       "observation consent is off; "
                       "nothing was read")
    try:
        snap = surface.snapshot()
    except Exception as exc:
        return _result("error",
                       f"surface snapshot failed: "
                       f"{type(exc).__name__}; nothing stored")
    if not isinstance(snap, dict):
        return _result("error",
                       "surface snapshot malformed; nothing stored")
    state = snap.get("state")
    platform = snap.get("platform")
    if state != "ok":
        return _result(
            "stopped",
            f"surface state {str(state)[:64]!r} is not ok; "
            "stopped before reading, nothing stored, "
            "ask the user -- never retry against a warning")
    if platform not in _PLATFORMS:
        return _result(
            "refused",
            "surface identity is not a verified messaging "
            "platform; nothing read or stored")
    if not _consented(platform):
        return _result("refused",
                       f"{platform} observation consent/domain "
                       "is off; nothing was read",
                       platform=platform)
    raw_chats = snap.get("chats")
    if not isinstance(raw_chats, (list, tuple)):
        return _result("error",
                       "surface chat list malformed; "
                       "nothing stored", platform=platform)
    previews = {}
    names = []
    for entry in list(raw_chats)[:10000]:
        if not isinstance(entry, dict):
            continue
        name = _norm_name(entry.get("name"))
        if not name or name.casefold() in previews:
            continue
        previews[name.casefold()] = _redact_text(
            entry.get("preview"), 1000)
        names.append(name)
    # The planner is the gate for caps/exclusions/dedupe; the
    # executor never widens it. Consent booleans are already
    # verified above, so the planner sees the same truth.
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, mode=mode, changed_chats=names,
        excluded_chats=excluded_chats, caps=caps,
        runs_today=runs_today, surface_state="ok")
    if not plan.allowed:
        return _result("refused", "; ".join(plan.refusals),
                       platform=platform)
    targets = [s for s in plan.steps
               if s.get("action") in ("read_preview",
                                      "open_changed_chat")]
    if not targets:
        return _result("no_chats",
                       "no changed, non-excluded chats were "
                       "visible; nothing stored",
                       platform=platform)
    deadline_s = plan.caps.max_minutes_per_run * 60
    chats_read = messages_read = 0
    for step in targets:
        chat = step["chat"]
        if deadline_s <= 0 or clock() - started > deadline_s:
            return _result(
                "partial" if chats_read else "stopped",
                "observation time cap reached; stopped",
                chats_read, messages_read, platform)
        if not _consented(platform):
            return _result(
                "partial" if chats_read else "stopped",
                "observation consent turned off mid-run; "
                "stopped before reading more",
                chats_read, messages_read, platform)
        if step["action"] == "read_preview":
            preview = previews.get(chat.casefold(), "")
            read_preview = getattr(surface, "read_preview", None)
            if callable(read_preview):
                try:
                    got = read_preview(chat)
                except Exception as exc:
                    return _result(
                        "partial" if chats_read else "error",
                        f"preview read failed: "
                        f"{type(exc).__name__}; stopped",
                        chats_read, messages_read, platform)
                refusal = _read_refusal(got, platform, chat)
                if refusal:
                    return _result(
                        "partial" if chats_read else "stopped",
                        refusal, chats_read, messages_read,
                        platform)
                preview = _redact_text(got.get("preview"), 1000)
            record = {"platform": platform, "chat": chat,
                      "kind": "preview", "preview": preview,
                      "messages": []}
            count = 1 if preview else 0
        else:
            open_chat = getattr(surface, "open_chat", None)
            if not callable(open_chat):
                return _result(
                    "refused",
                    "open_changed mode needs a surface that can "
                    "open a thread; this surface is preview-only "
                    "(opening sends seen receipts and is not "
                    "wired here)", chats_read, messages_read,
                    platform)
            budget = step.get("max_messages")
            budget = budget if isinstance(budget, int) \
                and not isinstance(budget, bool) \
                and budget > 0 else 0
            if budget <= 0:
                continue
            try:
                got = open_chat(chat, budget)
            except Exception as exc:
                return _result(
                    "partial" if chats_read else "error",
                    f"thread read failed: {type(exc).__name__}; "
                    "stopped", chats_read, messages_read, platform)
            refusal = _read_refusal(got, platform, chat)
            if refusal:
                return _result(
                    "partial" if chats_read else "stopped",
                    refusal, chats_read, messages_read, platform)
            raw_messages = got.get("messages")
            if not isinstance(raw_messages, (list, tuple)):
                return _result(
                    "partial" if chats_read else "error",
                    "thread read returned malformed messages; "
                    "discarded", chats_read, messages_read,
                    platform)
            messages = []
            for msg in list(raw_messages)[:budget]:
                if not isinstance(msg, dict):
                    continue
                text = _redact_text(msg.get("text"), 4000)
                if not text:
                    continue
                ts = msg.get("ts")
                messages.append({
                    "sender": _redact_text(
                        msg.get("sender"), 200),
                    "role": msg.get("role") if msg.get("role")
                    in ("user", "other") else "other",
                    "text": text,
                    "ts": float(ts) if isinstance(
                        ts, (int, float))
                    and not isinstance(ts, bool) else 0.0})
            record = {"platform": platform, "chat": chat,
                      "kind": "messages", "preview": "",
                      "messages": messages}
            count = len(messages)
        if not _consented(platform):
            return _result(
                "partial" if chats_read else "stopped",
                "observation consent turned off mid-run; "
                "read result discarded, not stored",
                chats_read, messages_read, platform)
        try:
            sink(record)
        except Exception as exc:
            return _result(
                "partial" if chats_read else "error",
                f"candidate sink failed: {type(exc).__name__}; "
                "stopped, this chat not stored",
                chats_read, messages_read, platform)
        chats_read += 1
        messages_read += count
        if messages_read > plan.caps.max_messages_per_run \
                and mode == "open_changed":
            # Surface returned more than its budget was capped
            # above, so this is unreachable by construction;
            # kept as a hard stop if caps semantics change.
            return _result("partial", "message cap reached",
                           chats_read, messages_read, platform)
    return _result("observed",
                   f"read {chats_read} chat(s) on {platform} "
                   f"({mode}); candidates stored for review, "
                   "nothing sent",
                   chats_read, messages_read, platform)


def _read_refusal(got, platform, chat) -> str:
    """Identity/state re-verification for one chat read."""
    if not isinstance(got, dict):
        return "chat read returned malformed result; discarded"
    if got.get("state", "ok") != "ok":
        return (f"surface state {str(got.get('state'))[:64]!r} "
                "mid-run; stopped, this chat discarded, "
                "ask the user")
    if got.get("platform", platform) != platform:
        return ("surface platform changed mid-run; stopped, "
                "this chat discarded")
    returned = _norm_name(got.get("chat", chat))
    if returned.casefold() != _norm_name(chat).casefold():
        return ("surface returned a different chat than "
                "requested; stopped, discarded")
    return ""


class ObservationSurfaceAdapter:
    """Read-only adapter over the operator's GUI surface.

    Snapshot only: it observes the page/window that is already
    open, verifies the host is exactly a messaging platform,
    and extracts chat rows from list-role elements. It never
    navigates, clicks, types, or opens a thread -- preview_only
    semantics, so no seen receipt is sent by observing. Rows
    that do not parse as name+preview are skipped, and a page
    with no parseable rows reports zero chats honestly rather
    than inventing attribution from raw page text."""

    _HOSTS = {"web.whatsapp.com": "whatsapp",
              "www.instagram.com": "instagram",
              "instagram.com": "instagram"}
    _ROW_ROLES = ("listitem", "option", "row", "treeitem")
    _GENERIC = {"chats", "new chat", "search", "status", "calls",
                "communities", "settings", "profile", "messages",
                "direct", "inbox", "home", "explore", "reels"}

    def __init__(self, surface) -> None:
        self._surface = surface

    def snapshot(self) -> dict:
        observe = getattr(self._surface, "observe", None)
        if not callable(observe):
            return {"state": "no_surface", "platform": "",
                    "chats": []}
        obs = observe()
        from urllib.parse import urlparse
        url = getattr(obs, "url", "")
        host = (urlparse(url).hostname or "").lower().rstrip(".") \
            if isinstance(url, str) else ""
        platform = self._HOSTS.get(host, "")
        if not platform:
            return {"state": "wrong_surface", "platform": "",
                    "chats": []}
        title = getattr(obs, "title", "")
        haystack = title.lower() if isinstance(title, str) else ""
        elements = getattr(obs, "elements", ()) or ()
        for element in list(elements)[:1000]:
            role = getattr(element, "role", "")
            if role in ("heading", "alert", "alertdialog"):
                label = getattr(element, "label", "")
                if isinstance(label, str):
                    haystack += " " + label.lower()[:500]
        if any(marker in haystack for marker in _WARNING_MARKERS):
            return {"state": "warning", "platform": platform,
                    "chats": []}
        chats, seen = [], set()
        for element in list(elements)[:1000]:
            if getattr(element, "role", "") not in self._ROW_ROLES:
                continue
            label = getattr(element, "text", "") \
                or getattr(element, "name", "")
            if not isinstance(label, str):
                continue
            lines = [line.strip() for line in label.splitlines()
                     if line.strip()]
            if len(lines) < 2:
                continue
            name = _norm_name(lines[0])
            if not name or name.casefold() in seen \
                    or name.casefold() in self._GENERIC:
                continue
            seen.add(name.casefold())
            chats.append({"name": name,
                          "preview": " ".join(lines[1:])[:1000]})
        return {"state": "ok", "platform": platform,
                "chats": chats}

    def open_chat(self, name, max_messages):
        # Deliberately not wired: clicking a thread open sends
        # seen/blue-tick state and thread attribution cannot be
        # verified from a snapshot alone. open_changed stays
        # honest-off on the production surface until a PC proof
        # verifies identity end-state; preview_only is live.
        raise RuntimeError(
            "open_changed is not wired on the production "
            "surface (seen-receipt + attribution proof pending "
            "on the real surface); preview_only only")


def candidate_sink(store):
    """Sink writing observed records into the candidate store.

    Observed text becomes import candidates (review decides
    truth, exclusions/tombstones apply), never direct memory
    facts. Returns the sink callable; it raises on a malformed
    record so the executor stops instead of claiming stored."""
    def sink(record):
        from friday.memory_import.parsers import (
            CanonicalConversation, CanonicalMessage, ParseResult)
        if not isinstance(record, dict):
            raise ValueError("observation record malformed")
        platform = record.get("platform")
        chat = _norm_name(record.get("chat"))
        if platform not in _PLATFORMS or not chat:
            raise ValueError("observation record identity invalid")
        messages = []
        if record.get("kind") == "preview":
            preview = record.get("preview")
            if isinstance(preview, str) and preview.strip():
                messages.append(CanonicalMessage(
                    provider_msg_id="", role="other",
                    text=preview, sender=chat))
        else:
            for msg in record.get("messages") or []:
                if isinstance(msg, dict) and msg.get("text"):
                    messages.append(CanonicalMessage(
                        provider_msg_id="", role=msg.get(
                            "role", "other"),
                        text=str(msg["text"]),
                        ts=msg.get("ts", 0.0),
                        sender=str(msg.get("sender") or chat)))
        if not messages:
            return {"status": "empty", "imported": 0}
        parsed = ParseResult(
            source=platform,
            fingerprint=f"gui-observation:{platform}",
            conversations=[CanonicalConversation(
                provider_conv_id=f"gui:{platform}:{chat.casefold()}",
                title=chat, messages=messages, kind="dm")])
        return store.import_parsed(
            parsed, account_label="gui-observation")
    return sink
