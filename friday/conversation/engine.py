"""Conversational command layer: the app is rarely needed.

Chat text and voice transcripts land here. One engine handles
schedule/remind, toggles, approvals, key status, memory,
settings, operator tasks, escalation, terminal, pause/kill/
resume and status -- with per-session clarification and
consequential-confirmation dialogue, speak-vs-act, and honest
answers when a model/surface/key is missing.

Governance is never bypassed: toggles/gate/kill/pause govern
operator and scheduled work exactly as panel clicks do; secrets
are never spoken (key status is state only); consequential
actions (payments, sends, deletes, forget, approve-all,
limitless preset, kill reset) confirm the exact action first.
"""
from __future__ import annotations

import contextvars
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from friday.conversation.parser import (INTENTS, parse, parse_when,
                                        profile_timezone, tzinfo_for)

PENDING_TTL_S = 300.0
_CONTROL = {"pause", "resume", "kill", "kill_reset", "status",
            "confirm_yes", "confirm_no", "cancel", "help",
            "approval_list", "key_status", "toggle_status",
            "schedule_list", "memory_ask", "memory_list",
            "ability_list", "ability_status", "answer", "briefing",
            "chrome_profile_status"}


@dataclass
class Pending:
    kind: str                    # clarify | confirm
    parsed: Any                  # Parsed awaiting completion
    question: str
    created: float = field(default_factory=time.time)
    action: Optional[Callable[[], dict]] = None
    summary: str = ""
    on_cancel: Optional[Callable[[], Any]] = None


class ConversationEngine:
    def __init__(self, panel: Any, *,
                 submit_task: Optional[Callable] = None,
                 decide_approval: Optional[Callable] = None,
                 model_answer: Optional[Callable[[str], str]] = None,
                 classifier: Optional[Callable[[str], Optional[dict]]]
                 = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.panel = panel
        self.submit_task = submit_task
        self.decide_approval = decide_approval
        # Per-call model_answer: concurrent sessions (chat +
        # voice + scheduler) must not overwrite each other's
        # answer callback mid-flight.
        self._model_answer_var = contextvars.ContextVar(
            "jarvis_model_answer", default=model_answer)
        self.classifier = classifier
        self.clock = clock
        self._pending: Dict[str, Pending] = {}
        self._expired_notes: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._load_pending()
        self.history: List[dict] = []

    @property
    def model_answer(self):
        return self._model_answer_var.get()

    @model_answer.setter
    def model_answer(self, value):
        self._model_answer_var.set(value)

    def _call_model_answer(self, text, *, prev=None,
                           correction="", previous_answer=""):
        """Structured call when the callback supports it (panel),
        plain text for legacy fakes/callers."""
        fn = self.model_answer
        try:
            import inspect
            params = inspect.signature(fn).parameters
            structured = "correction" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in params.values())
        except (TypeError, ValueError):
            structured = False
        if structured:
            return fn(text, prev=prev, correction=correction,
                      previous_answer=previous_answer) or ""
        if correction:
            return fn(text + "\n\n(" + correction + ")") or ""
        if prev:
            return fn(f"Previous question: {prev[0]}\n"
                      f"Previous answer: {prev[1]}\n"
                      f"Follow-up: {text}") or ""
        return fn(text) or ""

    def _checked_model_answer(self, text: str, *,
                              prev=None) -> str:
        """Model answer behind the general quality gate.

        Measured live failures (identity claims in Marathi,
        Hindi for Marathi, wrong script, refusal, garble,
        markdown essays) get exactly one corrected retry; a
        correct answer in the wrong script is transliterated
        deterministically instead of spending another call.
        The better of the two attempts ships; an answer that is
        only an identity claim/refusal is reported honestly as
        no answer, never presented as fact."""
        if self.model_answer is None:
            return ""
        from friday.conversation.answers import (
            answer_language_for, check_answer_quality,
            clean_display_text, correction_instruction,
            transliterate_devanagari_to_roman, wants_detail)
        language = answer_language_for(text, prev=prev)
        detail = wants_detail(text)
        ans = self._call_model_answer(text, prev=prev)
        problems = check_answer_quality(ans, language,
                                        detail=detail)
        if problems == ["wrong_script"] and \
                not language.endswith("devanagari"):
            salvaged = transliterate_devanagari_to_roman(ans)
            if not check_answer_quality(salvaged, language,
                                        detail=detail):
                return clean_display_text(salvaged,
                                          detail=detail)
        if problems:
            retry = self._call_model_answer(
                text, prev=prev,
                correction=correction_instruction(problems,
                                                  language),
                previous_answer=ans)
            retry_problems = check_answer_quality(
                retry, language, detail=detail)
            if retry and len(retry_problems) < len(problems):
                ans, problems = retry, retry_problems
            if problems == ["wrong_script"] and \
                    not language.endswith("devanagari"):
                salvaged = transliterate_devanagari_to_roman(ans)
                if not check_answer_quality(salvaged, language,
                                            detail=detail):
                    return clean_display_text(salvaged,
                                              detail=detail)
        if problems and set(problems) <= {
                "identity_claim", "refusal_language", "empty"}:
            return ""
        return clean_display_text(ans, detail=detail)

    def _followup_context(self, session: str):
        """Last Q/A turn in this session, for follow-ups."""
        for item in reversed(self.history):
            if item.get("session") != session:
                continue
            if item.get("answer"):
                return item
        return None

    # -- profile timezone (Asia/Kolkata default, tough A4) ----------
    def _tz_name(self) -> str:
        return profile_timezone(getattr(self.panel, "profile", None))

    def _tz(self):
        return tzinfo_for(self._tz_name())

    def _fmt_ts(self, ts, fmt="%a %d %b, %I:%M %p") -> str:
        return datetime.fromtimestamp(ts, self._tz()).strftime(fmt)

    def _parse(self, text):
        return parse(text, now=self.clock(), tz=self._tz_name())

    @staticmethod
    def _plain_surface(value) -> str:
        text = str(value or "")
        low = text.lower()
        if any(w in low for w in ("attached", "ready", "'ok': true",
                                  '"ok": true')) and "not attached" \
                not in low and "no surface" not in low:
            return "desktop surface attached (real Chrome profile)"
        if "{" in text or "platform" in text and "browser" in text:
            return ("your laptop surface is not attached here yet; "
                    "the task is queued honestly for the PC")
        return text or "queued for your laptop"

    # -- pending persistence (clarify survives restart, A-Medium) --
    def _pending_path(self):
        base = getattr(self.panel, "profile_dir", None)
        return (base / "pending-conversation.json") if base else None

    def _save_pending(self):
        path = self._pending_path()
        if path is None:
            return
        try:
            from friday.secrets_text import redact_obj
            data = {sess: {"kind": pend.kind,
                           "question": pend.question,
                           "created": pend.created,
                           "intent": pend.parsed.intent,
                           "slots": redact_obj(
                               {k: v for k, v in
                                pend.parsed.slots.items()
                                if isinstance(
                                    v, (str, int, float, bool,
                                        dict, list, type(None)))}),
                           "needs": pend.parsed.needs,
                           "ambiguous": pend.parsed.ambiguous,
                           # Never persist a secret value in the
                           # clarify file (restart-surviving).
                           "raw": redact_obj(pend.parsed.raw)}
                    for sess, pend in self._pending.items()
                    if pend.kind == "clarify"}
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
        except Exception:
            pass

    def _load_pending(self):
        path = self._pending_path()
        if path is None or not path.is_file():
            return
        try:
            from friday.conversation.parser import Parsed
            data = json.loads(path.read_text(encoding="utf-8"))
            for sess, item in data.items():
                if self.clock() - float(item.get("created", 0)) > PENDING_TTL_S:
                    continue
                parsed = Parsed(item["intent"], slots=item.get("slots", {}),
                                needs=item.get("needs", []),
                                ambiguous=item.get("ambiguous", ""),
                                raw=item.get("raw", ""))
                self._pending[sess] = Pending(
                    "clarify", parsed, item.get("question", ""),
                    created=float(item.get("created", self.clock())))
        except Exception:
            pass

    # -- public -----------------------------------------------------------
    def handle(self, text: str, *, session: str = "chat",
               source: str = "chat", model_answer=None) -> dict:
        if model_answer is not None:
            self.model_answer = model_answer
        text = (text or "").strip()
        if len(text) > 4000:
            return self._out("answer", "Message too long (4000 char "
                             "limit). Chhota karke bhejo.",
                             status="refused")
        with self._lock:
            pending = self._pending.get(session)
            expired = None
            if pending and self.clock() - pending.created > \
                    PENDING_TTL_S:
                del self._pending[session]
                expired, pending = pending, None
        if expired is not None:
            # TTL expiry is a decline: run the same cleanup (e.g.
            # clear only JARVIS's own speculative DM draft via its
            # only_if_value guard) instead of silently dropping
            # the pending confirm and leaving the draft typed.
            note = self._run_on_cancel(expired)
            self._expired_notes[session] = (
                "Previous confirm expired, kuch nahi kiya."
                + note)
        parsed = self._parse(text)
        # Medical emergency lane answers immediately, regardless of
        # pending confirm, kill switch, or model presence (C3).
        if parsed.slots.get("answer_intent") == "medical_emergency":
            return self._remember(session, text, self._dispatch(
                parsed, session=session, source=source, original=text))
        if pending is not None:
            resolved = self._resolve_pending(
                session, pending, text, parsed)
            if resolved is not None:
                return self._remember(session, text, resolved)
        if re.fullmatch(r"(am|pm|shaam|subah|raat|morning|evening)",
                        text.lower().strip()) and pending is None:
            return self._remember(session, text, self._out(
                "answer", "Kis ke liye AM/PM? Pehle command bolo, "
                "phir time confirm karunga.", status="clarify"))
        if parsed.intent in ("confirm_yes", "confirm_no", "cancel"):
            return self._remember(session, text, self._out(
                "answer", "Nothing pending to confirm. "
                "Koi command bolo.", status="idle"))
        # Kill gate: control/status/answers still work by voice/chat
        # (that is how you resume); acting does not.
        if self._killed() and parsed.intent not in _CONTROL:
            return self._remember(session, text, self._out(
                parsed.intent,
                "Kill switch is tripped, so I will not act. "
                "Say 'reset kill switch' to resume, or 'status'.",
                status="killed"))
        # Multi-intent first: plan+remind+remember must decompose
        # even when one clause alone would need clarification (C6).
        multi = self._multi_intent(text, session)
        if multi is not None:
            return self._remember(session, text, multi)
        if parsed.needs or parsed.ambiguous:
            with self._lock:
                self._pending[session] = Pending(
                    "clarify", parsed, parsed.ambiguous)
            self._save_pending()
            return self._remember(session, text, self._out(
                parsed.intent, parsed.ambiguous,
                status="clarify", needs=parsed.needs,
                parsed=parsed.to_dict()))
        result = self._dispatch(parsed, session=session,
                                source=source, original=text)
        return self._remember(session, text, result)

    def pending_view(self, session: str = "chat") -> Optional[dict]:
        with self._lock:
            pending = self._pending.get(session)
        if pending is None:
            return None
        return {"kind": pending.kind, "question": pending.question,
                "summary": pending.summary,
                "intent": pending.parsed.intent,
                "age_s": round(self.clock() - pending.created, 1)}

    def _multi_intent(self, text, session):
        low = text.lower()
        # Generic decomposition: embedded remind/remember clauses
        # plus a substantive main clause (plan+remind+remember, C6).
        _remind = re.search(
            r"\b(remind me|yaad dilana|yaad dila dena|"
            r"reminder lagao)\b[^.!?,]*", text, re.IGNORECASE)
        _remember = re.search(
            r"\b(yaad rakho|remember that|remember)\b[^.!?]*",
            text, re.IGNORECASE)
        if _remind or _remember:
            main = text
            parts = []
            for m in sorted([m for m in (_remind, _remember) if m],
                            key=lambda m: m.start(), reverse=True):
                parts.append(m.group(0).strip(" ,"))
                main = main[:m.start()] + " " + main[m.end():]
            main = re.sub(r"\b(and|aur)\s*$", "",
                          re.sub(r"\s+", " ", main).strip(" ,;"))
            main_words = [w for w in re.findall(r"[a-z]+", main.lower())
                          if w not in ("and", "aur", "please")]
            from friday.conversation.parser import (
                _ANSWER_VERB, _EXECUTE_VERB)
            _main_ok = bool(_ANSWER_VERB.search(main)
                            or _EXECUTE_VERB.search(main)
                            or len(main_words) >= 6)
            if len(main_words) >= 3 and parts and _main_ok \
                    and not main.lower().startswith(("to ", "at ")) :
                outs, statuses = [], []
                for clause in [main] + list(reversed(parts)):
                    part = self._parse(clause)
                    if part.needs or part.ambiguous:
                        with self._lock:
                            self._pending[session] = Pending(
                                "clarify", part, part.ambiguous)
                        outs.append(part.ambiguous)
                        statuses.append("clarify")
                    else:
                        out = self._dispatch(
                            part, session=session, source="multi",
                            original=clause)
                        outs.append(out["answer"])
                        statuses.append(out.get("status", "done"))
                return self._out(
                    "answer", "\n".join(outs),
                    status="clarify" if "clarify" in statuses
                    else "done", multi=True)
        # remember + remind
        m = re.split(r"\s+(?:aur|and)\s+(?=(?:remind|reminder|"
                     r"yaad dila)\b|(?:kal|parso|tomorrow|"
                     r"roz|daily|har|at\s|shaam|subah).{0,40}"
                     r"(?:remind|reminder|yaad dila))", text,
                     flags=re.IGNORECASE)
        if len(m) == 2 and re.search(
                r"^(remember|yaad rakho|note)", low):
            first = self._parse(m[0])
            second_text = m[1]
            if not re.search(r"remind|yaad dila", second_text.lower()):
                second_text += " remind karna"
            second = self._parse(second_text)
            if second.intent != "schedule_create":
                second = self._parse("remind karna " + second_text,
                               now=self.clock())
            outs = []
            for part in (first, second):
                if part.needs or part.ambiguous:
                    with self._lock:
                        self._pending[session] = Pending(
                            "clarify", part, part.ambiguous)
                    outs.append(part.ambiguous)
                else:
                    outs.append(self._dispatch(
                        part, session=session, source="multi",
                        original=text)["answer"])
            return self._out("memory_remember", " ".join(outs),
                             status="clarify" if any(
                                 p.needs for p in (first, second))
                             else "done", multi=True)
        # status + schedule list
        if re.search(r"status batao|status", low) and re.search(
                r"scheduled|jobs|reminders", low) and \
                re.search(r"\b(aur|and|bhi)\b", low):
            a = self._do_status(self._parse("status"), session=session,
                                original=text)
            b = self._do_schedule_list(
                self._parse("scheduled jobs dikhao"), session=session,
                original=text)
            return self._out("status",
                             a["answer"] + "\n" + b["answer"],
                             jobs=b.get("jobs", []), multi=True)
        # remember A and B (two facts)
        m = re.match(r"^(remember|yaad rakho)\s+(?:that\s+)?(.+?)"
                     r"\s+and\s+(.+)$", text, re.IGNORECASE)
        if m and " is " in m.group(2) and " is " in m.group(3):
            outs = []
            for fact in (m.group(2), m.group(3)):
                part = self._parse("remember " + fact)
                outs.append(self._dispatch(
                    part, session=session, source="multi",
                    original=text)["answer"])
            return self._out("memory_remember", "; ".join(outs),
                             multi=True)
        return None

    # -- pending dialogue ---------------------------------------------------
    @staticmethod
    def _run_on_cancel(pending) -> str:
        """Decline cleanup (e.g. clear a speculative DM draft).
        Failure is reported, never hidden, never fatal."""
        callback = getattr(pending, "on_cancel", None)
        if callback is None:
            return ""
        try:
            note = callback()
            return f" {note}" if note else ""
        except Exception as exc:
            return (f" Cleanup could not finish "
                    f"({type(exc).__name__}); check the draft.")

    def _resolve_pending(self, session, pending, text, parsed):
        low = text.lower().strip()
        if parsed.intent in ("cancel", "confirm_no") and \
                pending.kind == "confirm":
            with self._lock:
                self._pending.pop(session, None)
            return self._out(
                pending.parsed.intent,
                "Cancelled. Kuch nahi kiya."
                + self._run_on_cancel(pending),
                status="cancelled")
        if parsed.intent == "cancel":
            with self._lock:
                self._pending.pop(session, None)
            return self._out(
                pending.parsed.intent,
                "Cancelled." + self._run_on_cancel(pending),
                status="cancelled")
        if pending.kind == "confirm":
            if parsed.intent == "confirm_yes":
                with self._lock:
                    self._pending.pop(session, None)
                if self._killed() and pending.parsed.intent not in (
                        "kill_reset",):
                    return self._out(
                        pending.parsed.intent,
                        "Kill switch tripped meanwhile; not done.",
                        status="killed")
                return pending.action() if pending.action else \
                    self._out(pending.parsed.intent, "Done.")
            # Read-only interruption answers, confirm stays pending
            # (never silently dropped, A-Medium).
            if parsed.intent in _CONTROL and parsed.intent not in (
                    "confirm_yes", "confirm_no", "cancel"):
                result = self._dispatch(parsed, session=session,
                                        source="interruption",
                                        original=text)
                result = dict(result)
                result["answer"] += (
                    f"\n(Still pending: {pending.summary} "
                    "Haan ya nahi?)")
                result["pending_preserved"] = True
                return result
            # A new substantive command replaces the pending
            # confirm explicitly (never swallowed/re-printed, A7/C12).
            if parsed.confidence >= 0.75 or parsed.needs:
                with self._lock:
                    self._pending.pop(session, None)
                note = (f"Previous confirm cancelled, kuch nahi "
                        f"kiya: {pending.summary}"
                        f"{self._run_on_cancel(pending)}\n")
                if parsed.needs or parsed.ambiguous:
                    with self._lock:
                        self._pending[session] = Pending(
                            "clarify", parsed, parsed.ambiguous)
                    return self._out(
                        parsed.intent, note + parsed.ambiguous,
                        status="clarify", needs=parsed.needs,
                        pending_cancelled=True)
                result = dict(self._dispatch(
                    parsed, session=session, source="interruption",
                    original=text))
                result["answer"] = note + result["answer"]
                result["pending_cancelled"] = True
                return result
            return self._out(
                pending.parsed.intent,
                f"Confirm karo: {pending.summary} "
                "Haan ya nahi?", status="confirm")
        # Clarify: merge the answer into the pending parse.
        merged = self._merge_clarification(pending.parsed, text)
        if merged is None:
            if parsed.intent in _CONTROL and parsed.intent not in (
                    "confirm_yes", "confirm_no", "cancel"):
                result = self._dispatch(parsed, session=session,
                                        source="interruption",
                                        original=text)
                result = dict(result)
                result["answer"] += (
                    f"\n(Still pending: {pending.question})")
                result["pending_preserved"] = True
                return result
            if (parsed.confidence >= 0.8 or parsed.needs) and \
                    parsed.slots.get("answer_intent") != \
                    "clarify_unknown":
                with self._lock:
                    self._pending.pop(session, None)
                if parsed.needs or parsed.ambiguous:
                    with self._lock:
                        self._pending[session] = Pending(
                            "clarify", parsed, parsed.ambiguous)
                    return self._out(
                        parsed.intent, parsed.ambiguous,
                        status="clarify", needs=parsed.needs,
                        pending_cancelled=True)
                result = dict(self._dispatch(
                    parsed, session=session, source="interruption",
                    original=text))
                result["pending_cancelled"] = True
                return result
            return self._out(pending.parsed.intent,
                             pending.question, status="clarify",
                             needs=pending.parsed.needs)
        with self._lock:
            self._pending.pop(session, None)
        if merged.needs or merged.ambiguous:
            with self._lock:
                self._pending[session] = Pending(
                    "clarify", merged, merged.ambiguous)
            return self._out(merged.intent, merged.ambiguous,
                             status="clarify", needs=merged.needs)
        return self._dispatch(merged, session=session,
                              source="clarification", original=text)

    def _merge_clarification(self, pending, text):
        low = text.lower().strip()
        slots = dict(pending.slots)
        needs = list(pending.needs)
        if "when" in needs:
            when = slots.get("when") or {}
            if when.get("kind") == "ambiguous" and "hour" in when:
                if re.search(r"\b(pm|shaam|raat|evening|night)\b",
                             low):
                    hour = when["hour"] % 12 + 12
                elif re.search(r"\b(am|subah|morning)\b", low):
                    hour = when["hour"] % 12
                else:
                    return None
                base = datetime.fromtimestamp(self.clock(), self._tz()).replace(
                    hour=hour, minute=when["minute"], second=0,
                    microsecond=0)
                if base.timestamp() <= self.clock():
                    base = datetime.fromtimestamp(
                        base.timestamp() + 86400, self._tz())
                slots["when"] = {"kind": "once",
                                 "run_at": base.timestamp()}
                needs.remove("when")
            elif "past_run_at" in when:
                if re.search(r"\b(yes|haan|ha|kal|tomorrow|ok)\b",
                             low):
                    slots["when"] = {"kind": "once",
                                     "run_at": when["past_run_at"]}
                    needs.remove("when")
                else:
                    return None
            else:
                when2 = parse_when(text, now=self.clock(), tz=self._tz_name())
                if when2["kind"] in ("once", "daily", "interval"):
                    slots["when"] = when2
                    needs.remove("when")
                elif when2["kind"] == "ambiguous":
                    slots["when"] = when2
                    pending.ambiguous = when2["question"]
                    pending.slots = slots
                    return pending
                else:
                    return None
        if "referent" in needs and len(text.strip()) >= 2:
            ref = text.strip(" .")
            goal = slots.get("goal") or ""
            goal = re.sub(r"\b(us university|that university|"
                          r"us college|that college|us wale|"
                          r"us wali|that one)\b", ref, goal,
                          flags=re.IGNORECASE)
            goal = re.sub(r"\b(uski|iski)\b", ref + " ki", goal,
                          flags=re.IGNORECASE)
            if goal == (slots.get("goal") or ""):
                goal = (goal + " " + ref).strip()
            slots["goal"] = goal
            needs.remove("referent")
        if "goal" in needs and len(text.strip()) >= 3:
            slots["goal"] = text.strip()
            needs.remove("goal")
        if "text" in needs and len(text.strip()) >= 3:
            slots["text"] = text.strip()
            needs.remove("text")
        if "enabled" in needs:
            if re.search(r"\b(on|chalu|enable)\b", low):
                slots["enabled"] = True
                needs.remove("enabled")
            elif re.search(r"\b(off|band|disable)\b", low):
                slots["enabled"] = False
                needs.remove("enabled")
            else:
                return None
        if "approval" in needs:
            slots["selector"] = text.strip()
            needs.remove("approval")
            if pending.intent == "schedule_cancel" and \
                    text.strip().isdigit():
                # Number picks from the listed matches by goal order.
                jobs = self.panel.scheduler.list()
                idx = int(text.strip()) - 1
                if 0 <= idx < len(jobs):
                    slots["job_id"] = jobs[idx].id
                    slots["selector"] = ""
        pending.slots = slots
        pending.needs = needs
        pending.ambiguous = "" if not needs else pending.ambiguous
        return pending

    def _confirm(self, session, parsed, summary, action,
                 on_cancel=None):
        with self._lock:
            self._pending[session] = Pending(
                "confirm", parsed, summary, action=action,
                summary=summary, on_cancel=on_cancel)
        return self._out(parsed.intent,
                         f"Confirm karo: {summary} Haan ya nahi?",
                         status="confirm", summary=summary)

    # -- dispatch -------------------------------------------------------------
    def _dispatch(self, parsed, *, session, source, original):
        handler = getattr(self, f"_do_{parsed.intent}", None)
        if handler is None:
            return self._do_answer(parsed, session=session,
                                   original=original)
        try:
            return handler(parsed, session=session, original=original)
        except Exception as exc:  # honest failure, never fake success
            return self._out(
                parsed.intent,
                f"That failed: {type(exc).__name__}: {exc}",
                status="error")

    def _out(self, intent, answer, *, status="done", **extra):
        mode = ("answer" if intent in _CONTROL
                or intent == "answer" else "act")
        out = {"path": "answer" if mode == "answer"
               else "conversation", "mode": mode,
               "intent": intent, "answer": answer,
            "status": status, "task": None}
        out.update(extra)
        return out

    def _remember(self, session, text, result):
        note = self._expired_notes.pop(session, "")
        if note and isinstance(result, dict) and result.get("answer"):
            result = dict(result)
            result["answer"] = note + "\n" + str(result["answer"])
            result["pending_expired"] = True
        self._save_pending()
        from friday.secrets_text import redact as _redact
        text = _redact(text)
        self.history.append({
            "session": session, "text": text[:500],
            "answer": _redact(str(result.get("answer") or ""))[:800],
            "intent": result.get("intent"),
            "status": result.get("status"),
            "ts": self.clock()})
        del self.history[:-100]
        try:
            self.panel.memory.add_event(
                f"Command: {text}", kind="command", source="user")
        except Exception:
            pass
        return result

    def _killed(self) -> bool:
        return bool(getattr(self.panel.kill, "tripped", False))

    def _paused(self) -> bool:
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            return bool(daemon.paused)
        return bool(getattr(self.panel, "paused", False))

    # -- control ---------------------------------------------------------------
    def _do_pause(self, parsed, *, session, original):
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            daemon.pause(source="conversation")
        self.panel.paused = True
        return self._out("pause",
                         "Paused. Scheduled/background work ruka "
                         "hai; answers and status still work. "
                         "Say 'resume' to continue.",
                         paused=True)

    def _do_resume(self, parsed, *, session, original):
        if self._killed():
            return self._out(
                "resume", "Kill switch is tripped; resume alone "
                "will not clear it. Say 'reset kill switch'.",
                status="killed")
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            daemon.resume(source="conversation")
        self.panel.paused = False
        return self._out("resume", "Resumed. Background work "
                         "wapas chalu.", paused=False)

    def _do_kill(self, parsed, *, session, original):
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            daemon.kill(source="conversation")
        else:
            self.panel.kill.trip()
            for task in self.panel.tasks.values():
                if task.status in ("queued", "running",
                                   "waiting_approval"):
                    task.status = "killed"
        return self._out("kill",
                         "Kill switch tripped. Everything stopped. "
                         "Say 'reset kill switch' when ready.",
                         killed=True)

    def _do_kill_reset(self, parsed, *, session, original):
        def action():
            daemon = getattr(self.panel, "daemon", None)
            if daemon is not None:
                daemon.reset_kill(source="conversation")
            else:
                self.panel.kill.reset()
            return self._out("kill_reset",
                             "Kill switch reset. JARVIS is live "
                             "again.", killed=False)
        if not self._killed():
            return self._out("kill_reset",
                             "Kill switch is not tripped.")
        return self._confirm(session, parsed,
                             "reset the kill switch and let JARVIS "
                             "act again?", action)

    def _do_sign_in(self, parsed, *, session, original):
        return self._sign(parsed, sign_out=False)

    def _do_sign_out(self, parsed, *, session, original):
        return self._sign(parsed, sign_out=True)

    def _sign(self, parsed, *, sign_out):
        from friday.signin import SignInExecutor, plan_sign_in, \
            resolve_service
        service = str(parsed.slots.get("service") or "").strip()
        spec = resolve_service(service)
        name = spec.id if spec else service
        surface = getattr(self.panel, "surface", None)
        if surface is None:
            handle = self.panel.broker.find(name) if name else None
            if handle is None and not sign_out:
                answer = (
                    f"I can sign in to {name or 'that'} like a human "
                    "once Chrome is attached on your laptop, but no "
                    f"saved {name} login exists in this profile yet. "
                    "Add it once in JARVIS Settings > Credentials "
                    f"(service={name}, your username, password "
                    "write-only into Windows Credential Manager). "
                    "Never send me the password in chat. Plan: " +
                    "; ".join(plan_sign_in(name, profile_label=self.panel.chrome_profile_summary()["label"])))
            else:
                answer = (
                    f"No browser surface is attached here, so I "
                    f"cannot {'sign out of' if sign_out else 'sign in to'} "
                    f"{name} from this machine. On your laptop I will: "
                    + "; ".join(plan_sign_in(name, profile_label=self.panel.chrome_profile_summary()["label"])))
            return self._out("sign_out" if sign_out else "sign_in",
                             answer, status="needs_surface",
                             service=name, whatsapp_flag=True)
        executor = SignInExecutor(surface, self.panel.broker,
                                  self.panel.profile,
                                  kill=self.panel.kill)
        result = (executor.sign_out(name) if sign_out
                  else executor.sign_in(name, background=True))
        return self._out("sign_out" if sign_out else "sign_in",
                         result.detail or result.status,
                         status=result.status, service=name,
                         signin=result.to_dict(),
                         whatsapp_flag=result.whatsapp_flag)

    def _do_status(self, parsed, *, session, original):
        panel = self.panel
        daemon = getattr(panel, "daemon", None)
        dstatus = daemon.status() if daemon is not None else {}
        tasks = list(panel.tasks.values())
        active = [t for t in tasks if t.status in (
            "queued", "running", "waiting_approval")]
        approvals = [a for a in panel.approvals.values()
                     if a.status == "pending"]
        jobs = panel.scheduler.list()
        nxt = min((j.next_run for j in jobs if j.next_run),
                  default=None)
        state = daemon.state() if daemon is not None else (
            "killed" if self._killed() else
            "paused" if self._paused() else "running")
        next_text = ""
        if nxt:
            next_text = ", next at " + self._fmt_ts(
                nxt, "%d %b %I:%M %p")
        lock_note = ""
        if state == "stopped" and getattr(
                panel, "daemon_lock_error", ""):
            lock_note = (" Daemon lock held by another process; "
                         "scheduler runs there, not here.")
        answer = (
            f"JARVIS is {state}.{lock_note} Orb: {panel.orb_state.value}. "
            f"{len(active)} active task(s), {len(approvals)} "
            f"approval(s) pending, {len(jobs)} scheduled job(s)"
            + next_text + ". "
            f"Surface: {self._plain_surface(panel.surface_status)}. "
            f"Timezone: {self._tz_name()}. "
            f"Model keys saved: "
            f"{', '.join(panel.router_adapter.keyed_providers()) or 'none yet'}"
            f" (saved is not green; provider test decides).")
        setup = None
        if parsed.slots.get("setup_checklist") and hasattr(
                panel, "setup_checklist"):
            setup = panel.setup_checklist()
            lines = ["Setup checklist:"]
            for item in setup["items"]:
                mark = "done" if item["done"] else "todo"
                lines.append(
                    f"- [{mark}] {item['label']}: {item['next']}")
            answer += "\n" + "\n".join(lines)
        return self._out("status", answer, state=state,
                         daemon=dstatus, orb=panel.orb_state.value,
                         active_tasks=len(active),
                         pending_approvals=len(approvals),
                         jobs=len(jobs), next_run=nxt,
                         setup=setup)

    def _do_briefing(self, parsed, *, session, original):
        briefing = self.panel.briefing()
        return self._out("briefing", briefing["text"],
                         briefing=briefing)

    def _do_help(self, parsed, *, session, original):
        return self._out("help", self._capabilities_answer())

    def _capabilities_answer(self):
        from friday.self_awareness import CAPABILITIES
        lines = [f"- {c['can']}" for c in CAPABILITIES]
        return ("Just talk to me, app rarely needed. Examples: "
                "'kal shaam 5 baje remind karna gym', 'email band "
                "karo', 'approve the payment one', 'nvidia key "
                "status', 'yaad rakho mera exam Friday hai', "
                "'pause' / 'resume' / 'status'.\n" + "\n".join(lines))

    # -- schedule ----------------------------------------------------------------
    def _do_schedule_create(self, parsed, *, session, original):
        from friday.brain.scheduler import Job
        self.panel.scheduler.timezone_name = self._tz_name()
        when = parsed.slots["when"]
        goal = parsed.slots["goal"]
        job = Job(goal=goal, toggle=parsed.slots.get(
            "toggle", "browser"), kind=when["kind"],
            run_at=when.get("run_at"),
            interval_seconds=when.get("interval_seconds"),
            daily_time=when.get("daily_time", ""),
            weekday=when.get("weekday"))
        created = self.panel.scheduler.create(job)
        if getattr(created, "duplicate", False):
            return self._out(
                "schedule_create",
                f"Already scheduled (duplicate nahi banaya): "
                f"'{goal}'.", job=created.to_dict(), duplicate=True)
        if when["kind"] == "weekly":
            _days = ["Monday","Tuesday","Wednesday","Thursday",
                     "Friday","Saturday","Sunday"]
            when_text = (f"har {_days[when['weekday']]} "
                         f"{when['daily_time']}")
        elif when["kind"] == "daily":
            when_text = f"roz {when['daily_time']}"
        elif when["kind"] == "interval":
            when_text = (f"har {when['interval_seconds'] // 60} "
                         "minute")
        else:
            when_text = self._fmt_ts(when["run_at"])
        # Conflict warning: another active job at the same time.
        conflicts = []
        if created.next_run:
            conflicts = [j for j in self.panel.scheduler.list()
                         if j.id != created.id and j.next_run and
                         abs(j.next_run - created.next_run) < 60]
        note = ""
        if conflicts:
            note += (" Warning: same time par already scheduled hai: "
                     + ", ".join(f"'{j.goal}'" for j in conflicts)
                     + ". Dono rakhe hain, bolo to ek hata dun.")
        if self._paused():
            note = " (Paused hai, resume ke baad chalega.)"
        elif not self.panel.profile.is_enabled(
                "proactive_scheduled"):
            note = (" Note: proactive/scheduled toggle is off, so "
                    "it will wait for approval at run time.")
        return self._out(
            "schedule_create",
            f"Scheduled: '{goal}' -- {when_text}.{note}",
            job=created.to_dict(),
            conflicts=[j.goal for j in conflicts])

    def _do_schedule_edit(self, parsed, *, session, original):
        self.panel.scheduler.timezone_name = self._tz_name()
        jobs = self.panel.scheduler.list()
        selector = (parsed.slots.get("selector") or "").strip().lower()
        when = parsed.slots.get("when") or {}
        matches = [j for j in jobs if selector and
                   all(t in j.goal.lower() for t in selector.split())]
        if not matches and selector:
            matches = [j for j in jobs
                       if selector.split()[0] in j.goal.lower()]
        if not matches and parsed.slots.get("recent") and jobs:
            matches = [max(jobs, key=lambda j: j.created_at)]
        if len(matches) != 1:
            return self._out(
                "schedule_edit",
                ("Kaunsa job edit karun? " + "; ".join(
                    j.goal for j in (matches or jobs)))
                if jobs else "Koi scheduled job nahi hai.",
                status="clarify")
        job = matches[0]
        # Bare-hour correction inherits meridiem/kind from the job:
        # daily 19:00 + "nahi 8 baje" -> daily 20:00, no duplicate.
        if when.get("kind") == "ambiguous" and "hour" in when:
            _h = when["hour"]
            _existing_h = None
            if job.daily_time:
                _existing_h = int(job.daily_time.split(":")[0])
            elif job.next_run:
                _existing_h = datetime.fromtimestamp(
                    job.next_run, self._tz()).hour
            if _existing_h is not None and _existing_h >= 12 \
                    and _h < 12:
                _h += 12
            if job.kind in ("daily", "weekly"):
                when = {"kind": job.kind,
                        "daily_time": f"{_h:02d}:{when['minute']:02d}",
                        "weekday": job.weekday}
            else:
                _base = datetime.fromtimestamp(
                    job.next_run or self.clock(), self._tz()).replace(
                    hour=_h, minute=when["minute"], second=0,
                    microsecond=0)
                if _base.timestamp() <= self.clock():
                    _base = datetime.fromtimestamp(
                        _base.timestamp() + 86400, self._tz())
                when = {"kind": "once", "run_at": _base.timestamp()}
        elif when.get("kind") == "once" and job.kind in (
                "daily", "weekly") and not re.search(
                r"\b(kal|tomorrow|parso|today|aaj)\b", original.lower()):
            _dt = datetime.fromtimestamp(when["run_at"], self._tz())
            when = {"kind": job.kind,
                    "daily_time": _dt.strftime("%H:%M"),
                    "weekday": job.weekday}
        fields = {}
        if when.get("kind") == "once":
            fields = {"kind": "once", "run_at": when["run_at"]}
        elif when.get("kind") in ("daily", "weekly"):
            fields = {"kind": when["kind"],
                      "daily_time": when["daily_time"],
                      "weekday": when.get("weekday")}
        elif when.get("kind") == "interval":
            fields = {"kind": "interval",
                      "interval_seconds": when["interval_seconds"]}
        else:
            return self._out("schedule_edit",
                             when.get("question") or
                             "Naya time batao?", status="clarify")
        updated = self.panel.scheduler.update(job.id, **fields)
        return self._out(
            "schedule_edit",
            f"Updated '{job.goal}' -- next run " +
            (self._fmt_ts(updated.next_run)
             if updated and updated.next_run else updated.kind)
            + " (purana job hi edit hua, naya nahi bana).",
            job=updated.to_dict() if updated else None)

    def _do_schedule_list(self, parsed, *, session, original):
        jobs = self.panel.scheduler.list(include_done=False)
        if not jobs:
            return self._out("schedule_list",
                             "No scheduled jobs. 'Kal 5 baje "
                             "remind karna...' bolke banao.",
                             jobs=[])
        lines = []
        for i, job in enumerate(jobs, 1):
            nxt = (self._fmt_ts(job.next_run, "%d %b %I:%M %p")
                   if job.next_run else job.kind)
            lines.append(f"{i}. {job.goal} ({job.kind}, {nxt})")
        return self._out("schedule_list", "\n".join(lines),
                         jobs=[j.to_dict() for j in jobs])

    def _do_schedule_cancel(self, parsed, *, session, original):
        jobs = self.panel.scheduler.list()
        target = None
        job_id = parsed.slots.get("job_id")
        selector = (parsed.slots.get("selector") or "").strip()
        if job_id:
            target = next((j for j in jobs if j.id == job_id), None)
        elif selector:
            _sel_tokens = [t for t in selector.lower().split()
                           if t not in ("wala", "karo")]
            matches = [j for j in jobs if _sel_tokens and
                       all(t in j.goal.lower() for t in _sel_tokens)]
            if len(matches) == 1:
                target = matches[0]
            elif len(matches) > 1:
                parsed.needs = ["approval"]
                parsed.ambiguous = (
                    "Kaunsa wala? " + "; ".join(
                        f"{i + 1}. {j.goal}"
                        for i, j in enumerate(matches)))
                with self._lock:
                    self._pending[session] = Pending(
                        "clarify", parsed, parsed.ambiguous)
                return self._out("schedule_cancel",
                                 parsed.ambiguous, status="clarify")
        elif len(jobs) == 1:
            target = jobs[0]
        if target is None:
            return self._out(
                "schedule_cancel",
                "Kaunsa job cancel karun? 'scheduled jobs dikhao' "
                "se list dekho, phir naam bolo.",
                status="clarify")
        def action(job=target):
            ok = self.panel.scheduler.cancel(job.id)
            return self._out(
                "schedule_cancel",
                f"Cancelled: '{job.goal}'." if ok else
                "That job was already gone.",
                cancelled=job.id if ok else None)
        return self._confirm(session, parsed,
                             f"cancel scheduled job '{target.goal}'?",
                             action)

    # -- toggles / preset / settings ---------------------------------------------
    def _do_toggle_set(self, parsed, *, session, original):
        from friday.profile.model import AutonomyLevel, TOGGLES
        toggle = parsed.slots["toggle"]
        def action():
            if "level" in parsed.slots:
                self.panel.profile.set_level(
                    toggle, AutonomyLevel(parsed.slots["level"]))
                state = AutonomyLevel(
                    parsed.slots["level"]).name.lower()
            else:
                self.panel.profile.set_enabled(
                    toggle, parsed.slots["enabled"])
                state = "on" if parsed.slots["enabled"] else "off"
            self.panel.save()
            voice_loop = None
            if toggle == "voice_listening" and hasattr(
                    self.panel, "sync_voice_loop"):
                voice_loop = self.panel.sync_voice_loop()
            return self._out(
                "toggle_set",
                f"{TOGGLES[toggle]}: {state}.",
                toggle=toggle, enabled=self.panel.profile
                .is_enabled(toggle),
                level=int(self.panel.profile.level(toggle)),
                voice_loop=voice_loop)
        if parsed.consequential:
            return self._confirm(
                session, parsed,
                f"turn ON {TOGGLES[toggle]}? It stays approval-"
                "gated for exact actions.", action)
        return action()

    def _do_toggle_status(self, parsed, *, session, original):
        from friday.profile.model import TOGGLES
        profile = self.panel.profile
        toggle = parsed.slots.get("toggle")
        if toggle:
            return self._out(
                "toggle_status",
                f"{TOGGLES[toggle]}: "
                f"{'on' if profile.is_enabled(toggle) else 'off'} "
                f"(level {profile.level(toggle).name.lower()}).",
                toggle=toggle, enabled=profile.is_enabled(toggle))
        lines = [f"{k}: {'on' if profile.is_enabled(k) else 'off'}"
                 for k in TOGGLES]
        return self._out("toggle_status", ", ".join(lines),
                         toggles={k: profile.is_enabled(k)
                                  for k in TOGGLES})

    def _do_preset_set(self, parsed, *, session, original):
        preset = parsed.slots["preset"]
        def action():
            self.panel.profile.apply_preset(preset)
            self.panel.save()
            voice_loop = (self.panel.sync_voice_loop()
                          if hasattr(self.panel, "sync_voice_loop")
                          else None)
            return self._out(
                "preset_set",
                f"Autonomy preset: {preset}. Payments still "
                "exact-approve, always.", preset=preset,
                voice_loop=voice_loop)
        if parsed.consequential:
            return self._confirm(
                session, parsed,
                "switch to limitless autonomy? Toggles go free "
                "(payments still exact-approve).", action)
        return action()

    def _do_settings_set(self, parsed, *, session, original):
        field_name = parsed.slots["field"]
        value = parsed.slots["value"]
        if field_name == "timezone":
            tzinfo_for(value)  # validate-ish, never crash
            self.panel.profile.settings = dict(
                self.panel.profile.settings or {})
            self.panel.profile.settings["timezone"] = value
            self.panel.scheduler.timezone_name = value
            self.panel.save()
            return self._out("settings_set",
                             f"Done: timezone is now '{value}'. "
                             "Kal/tomorrow isi hisaab se chalega.",
                             field=field_name, value=value)
        import copy
        candidate = copy.deepcopy(self.panel.profile)
        setattr(candidate, field_name, value)
        problems = candidate.validate()
        if problems:
            return self._out("settings_set",
                             "Not saved: " + "; ".join(problems),
                             status="refused")
        if candidate.user_name != self.panel.profile.user_name:
            self.panel.broker.migrate_profile_name(
                self.panel.profile.user_name, candidate.user_name)
        self.panel.profile = candidate
        self.panel.gate.profile = candidate
        self.panel.broker._profile = candidate
        self.panel.voice.profile = candidate
        self.panel.router_service.profile = candidate
        # Stream E: subsystems holding the old Profile object kept
        # stale toggles/slots after a conversational rename.
        for _attr in ("privacy_router", "abilities"):
            _obj = getattr(self.panel, _attr, None)
            if _obj is not None and hasattr(_obj, "profile"):
                _obj.profile = candidate
        self.panel.save()
        labels = {"timezone": "timezone", "user_name": "your name",
                  "assistant_name": "my name",
                  "wake_phrase": "wake phrase",
                  "language": "language"}
        return self._out("settings_set",
                         f"Done: {labels[field_name]} is now "
                         f"'{value}'.", field=field_name, value=value)

    # -- Chrome profile selector ----------------------------------------------
    def _do_chrome_profile_status(self, parsed, *, session, original):
        view = self.panel.chrome_profile_view()
        selection = view["selection"]
        lines = [f"Current: {selection['label']}."]
        if view.get("selection_error"):
            lines.append(view["selection_error"])
        if view["profiles"]:
            lines.append("Real Chrome profiles found:")
            for prof in view["profiles"]:
                lines.append(f"- {prof['label']}")
        else:
            lines.append(
                "No real Chrome profiles discovered yet on this "
                "device. Open your real Chrome once, then ask "
                "again. JARVIS never uses Chromium.")
        lines.append(
            "Say 'use my primary Chrome profile' or 'use my "
            "Chrome profile <name>'. The dedicated JARVIS "
            "profile is an explicit fallback only.")
        return self._out("chrome_profile_status",
                         "\n".join(lines), chrome_profile=view)

    def _do_chrome_profile_set(self, parsed, *, session, original):
        mode = parsed.slots.get("mode", "primary")
        selection_text = parsed.slots.get("selection", "")
        if mode == "dedicated_fallback":
            from friday.actions.chrome_profiles import DEDICATED_LABEL
            def action():
                try:
                    view = self.panel.set_chrome_profile(
                        "dedicated_fallback", "dedicated",
                        explicit_fallback=True)
                except ValueError as exc:
                    return self._out("chrome_profile_set", str(exc),
                                     status="refused")
                return self._out(
                    "chrome_profile_set",
                    f"Done: {DEDICATED_LABEL}. Separate sign-ins; "
                    "your real profile is untouched. Say 'use my "
                    "primary Chrome profile' to switch back.",
                    chrome_profile=view)
            return self._confirm(
                session, parsed,
                f"switch to the {DEDICATED_LABEL}? It does not "
                "have your real profile's logins", action)
        try:
            view = self.panel.set_chrome_profile(
                mode, selection_text)
        except ValueError as exc:
            return self._out("chrome_profile_set", str(exc),
                             status="refused")
        label = view["selection"]["label"]
        trailing = str(parsed.slots.get("trailing_goal") or "")
        note = (f" I have not done '{trailing}' yet; say it "
                "again and I will do it in this profile."
                if trailing else "")
        return self._out(
            "chrome_profile_set",
            f"Done: JARVIS will use your {label}. "
            "Real Google Chrome only, never Chromium." + note,
            chrome_profile=view)

    # -- approvals ------------------------------------------------------------------
    def _pending_approvals(self):
        return [a for a in self.panel.approvals.values()
                if a.status == "pending"]

    def _do_approval_list(self, parsed, *, session, original):
        pending = self._pending_approvals()
        if not pending:
            return self._out("approval_list",
                             "No approvals pending. Sab clear.",
                             approvals=[])
        lines = []
        for i, a in enumerate(pending, 1):
            amt = f" amount {a.amount}" if a.amount else ""
            lines.append(f"{i}. [{a.toggle}] {a.action}{amt} "
                         f"(id {a.id})")
        return self._out(
            "approval_list",
            "\n".join(lines) + "\nSay 'approve first', 'deny "
            "second', or 'approve all'.",
            approvals=[a.to_dict() for a in pending])

    def _do_approval_decide(self, parsed, *, session, original):
        pending = self._pending_approvals()
        decision = parsed.slots["decision"]
        if not pending:
            return self._out("approval_decide",
                             "No approvals pending, nothing to "
                             f"{decision}.", status="idle")
        if parsed.slots.get("all"):
            def action_all():
                results = [self._decide_one(a, decision, parsed)
                           for a in list(pending)]
                return self._out(
                    "approval_decide",
                    f"{decision.capitalize()}d all "
                    f"{len(results)} approval(s).",
                    results=results)
            return self._confirm(
                session, parsed,
                f"{decision} ALL {len(pending)} pending "
                "approval(s)?", action_all)
        target = None
        if parsed.slots.get("approval_id"):
            target = next((a for a in pending
                           if a.id == parsed.slots["approval_id"]),
                          None)
        elif parsed.slots.get("index") is not None:
            idx = parsed.slots["index"]
            target = pending[idx] if 0 <= idx < len(pending) else None
        elif parsed.slots.get("selector"):
            sel = parsed.slots["selector"].lower()
            matches = [a for a in pending
                       if sel in a.action.lower()
                       or sel in a.toggle.lower()
                       or sel in (a.detail or "").lower()]
            if len(matches) == 1:
                target = matches[0]
            elif len(matches) > 1:
                return self._clarify_approval(session, parsed,
                                              matches)
        elif parsed.slots.get("amount") is not None:
            matches = [a for a in pending
                       if a.amount == parsed.slots["amount"]]
            if len(matches) == 1:
                target = matches[0]
        elif len(pending) == 1:
            target = pending[0]
        if target is None:
            return self._clarify_approval(session, parsed, pending)
        # Exact-binding confirmation for money approvals.
        if target.amount:
            def action_money(t=target):
                result = self._decide_one(t, decision, parsed)
                return self._out(
                    "approval_decide",
                    f"{decision.capitalize()}d: {t.action} "
                    f"(amount {t.amount}).", result=result)
            return self._confirm(
                session, parsed,
                f"{decision} '{target.action}' amount "
                f"{target.amount} exactly?", action_money)
        result = self._decide_one(target, decision, parsed)
        return self._out(
            "approval_decide",
            f"{decision.capitalize()}d: {target.action}.",
            result=result)

    def _clarify_approval(self, session, parsed, options):
        parsed.needs = ["approval"]
        parsed.ambiguous = (
            "Kaunsa wala? " + "; ".join(
                f"{i + 1}. {a.action}" for i, a in enumerate(options))
            + ". Number ya naam bolo.")
        with self._lock:
            self._pending[session] = Pending(
                "clarify", parsed, parsed.ambiguous)
        return self._out("approval_decide", parsed.ambiguous,
                         status="clarify",
                         approvals=[a.to_dict() for a in options])

    def _decide_one(self, approval, decision, parsed):
        if self.decide_approval is not None:
            return self.decide_approval(
                approval.id,
                "deny" if decision == "deny" else
                "always" if parsed.slots.get("always") else "once")
        approval.status = "denied" if decision == "deny" \
            else "approved"
        return approval.to_dict()

    # -- keys -------------------------------------------------------------------------
    def _do_key_status(self, parsed, *, session, original):
        providers = self.panel.router_service.providers_view()
        wanted = parsed.slots.get("provider")
        lines, view = [], []
        for prov in providers:
            if wanted and prov["id"] != wanted:
                continue
            key = prov.get("key") or {}
            # Saved is not green: a red test must read red, with
            # its plain-English detail (PC verify wording class).
            state = key.get("state") or (
                "saved" if key.get("saved") else "not saved")
            detail = key.get("detail") or ""
            lines.append(f"{prov['id']}: key {state}"
                         + (f" ({detail})" if detail else ""))
            view.append({"provider": prov["id"], "key_state": state,
                         "quota_today": prov.get("quota_today")})
        if wanted and not lines:
            return self._out("key_status",
                             f"No provider named {wanted}.",
                             status="refused")
        return self._out(
            "key_status",
            "; ".join(lines) + ". (Values are never shown; paste "
            "or replace keys in Settings.)", providers=view)

    def _do_key_test(self, parsed, *, session, original):
        provider = parsed.slots.get("provider")
        if not provider:
            return self._do_key_status(parsed, session=session,
                                       original=original)
        status = self.panel.router_service.test_key(provider)
        ok = status.get("state") in ("green", "ok", "valid",
                                     "local")
        detail = status.get("detail") or ""
        return self._out(
            "key_test",
            f"{provider} key test: {status.get('state', status)}"
            + (f" -- {detail}" if detail else "")
            + ("" if ok else " Saved is not green; check "
               "Settings -> Model providers."),
            provider=provider, key=status)

    # -- memory -------------------------------------------------------------------------
    def _do_memory_remember(self, parsed, *, session, original):
        text = parsed.slots["text"]
        from friday.secrets_text import contains_secret
        if contains_secret(text) or contains_secret(original):
            return self._out(
                "memory_remember",
                "Ye secret lagta hai, isliye memory mein store nahi "
                "kiya. Passwords/keys credential broker (Settings -> "
                "Credentials) mein rakho, wahan se main bina dekhe "
                "use kar sakta hun.", status="refused",
                secret_refused=True)
        if len(text) > 2000:
            return self._out(
                "memory_remember",
                "Ye fact bahut lamba hai (2000 char limit). Chhote "
                "facts mein todke bolo.", status="refused")
        # Anchor relative time so it never goes stale (A-H7).
        _rel = {"kal": 1, "tomorrow": 1, "parso": 2,
                "day after tomorrow": 2, "aaj": 0, "today": 0}
        for _word, _off in _rel.items():
            if re.search(rf"\b{_word}\b", text.lower()):
                _date = datetime.fromtimestamp(
                    self.clock() + _off * 86400,
                    self._tz()).strftime("%d %b %Y")
                text = re.sub(rf"\b{_word}\b",
                              f"{_word} ({_date})", text, count=1,
                              flags=re.IGNORECASE)
                break
        # Hypotheticals/plans are labelled, never stored as facts:
        # profile memory has no modality column, so they live as
        # events (excluded from factual recall) while the brain
        # keeps its own modality label.
        hypothetical = bool(re.search(
            r"\b(agar|if|would|shayad|maybe|hoti|hota|hote|"
            r"suppose|imagine|kaash)\b", text.lower()))
        if hypothetical:
            self.panel.memory.add_event(
                text, kind="hypothetical", source="user")
            brain = self.panel.memory_brain.remember(
                text, tier="semantic", domain="personal",
                source="user", provenance="conversation",
                modality="hypothetical")
            return self._out(
                "memory_remember",
                f"Note kar liya (hypothetical, fact nahi): {text}",
                hypothetical=True, brain=brain)
        correction_of = parsed.slots.get("correction_of")
        if correction_of:
            for kind in ("fact", "preference"):
                for item in self.panel.memory.list_items(
                        kind, limit=10000):
                    if correction_of.lower() in item["text"].lower():
                        self.panel.memory.delete(kind, item["id"])
            try:
                self.panel.memory_brain.forget(contains=correction_of)
            except Exception:
                pass
        ref = self.panel.memory.add_fact(text, source="user")
        _subj = _pred = ""
        _sm = re.match(r"(?:my|mera|meri)\s+(.+?)\s+(?:is|hai)\b",
                       text, re.IGNORECASE) or re.match(
            r"(.+?)\s+is\s+(?:now\s+)?(?:on\s+)?", text,
            re.IGNORECASE)
        if _sm and len(_sm.group(1).split()) <= 4:
            _subj, _pred = "user", _sm.group(1).strip().lower()
        brain = self.panel.memory_brain.remember(
            text, tier="semantic", domain="personal", source="user",
            provenance="conversation", subject=_subj, predicate=_pred)
        return self._out(
            "memory_remember",
            (f"Correction applied, purana hata diya: {text}"
             if correction_of else f"Yaad rakh liya: {text}")
            if ref else
            f"Already remembered: {text}",
            id=ref, duplicate=ref is None, brain=brain)

    def _do_memory_ask(self, parsed, *, session, original):
        query = parsed.slots.get("query") or ""
        if query:
            # Clean natural-question wrappers into search terms.
            q = re.sub(r"^(what|when|where|which|who)\s+(is|are|was)\s+",
                       "", query, flags=re.IGNORECASE)
            q = re.sub(r"\b(my|mera|meri|the|hai|kya|kaun|name|naam)\b",
                       " ", q, flags=re.IGNORECASE)
            q = re.sub(r"(का नाम क्या है|मेरी|मेरा|क्या है)", " ", q)
            q = " ".join(q.split()).strip(" ?") or query
            # Sister/brother Devanagari bridge.
            q = q.replace("बहन", "sister behen").replace(
                "भाई", "brother bhai")
            hits = [h for h in self.panel.memory.search(q, limit=10)
                    if h.get("kind") in ("fact", "preference")]
            q_tokens = [t.lower() for t in re.findall(
                r"[^\W_]+", q, re.UNICODE)
                if len(t) > 2 and t.lower() not in (
                    "what","when","where","which","remember","about")]
            def relevant(h):
                text_low = h["text"].lower()
                if not q_tokens:
                    return True
                covered = sum(1 for t in q_tokens if t in text_low)
                return covered >= max(1, (len(q_tokens) + 1) // 2)
            hits = [h for h in hits if relevant(h)][:5]
            texts = [h["text"] for h in hits]
            if not texts:
                pack = self.panel.memory_brain.pack_context(q)
                for item in pack.get("packed", [])[:3]:
                    if item["score"] >= 0.35 and relevant(
                            {"text": item["text"]}):
                        texts.append(item["text"])
            # Dedupe, never raw index/score formatting.
            seen, uniq = set(), []
            for t in texts:
                if t.lower() not in seen:
                    seen.add(t.lower()); uniq.append(t)
            if not uniq:
                # Public facts fall through to the model; only
                # genuinely personal questions get no-memory.
                try:
                    personal = self.panel.is_personal_question(original)
                except Exception:
                    from friday.conversation.answers import (
                        is_personal_question)
                    personal = is_personal_question(original)
                if not personal and self.model_answer is not None:
                    ans = self._checked_model_answer(original)
                    if ans:
                        return self._out("answer", ans,
                                         answer_intent="question")
                return self._out(
                    "memory_ask",
                    f"'{query}' ke baare mein kuch yaad nahi hai. "
                    "Bata do, yaad rakh lunga.", results=[])
            return self._out("memory_ask",
                             "Yaad hai: " + "; ".join(uniq[:5]),
                             results=hits)
        facts = self.panel.memory.list_items("fact", limit=10)
        if not facts:
            return self._out("memory_ask",
                             "Abhi kuch stored nahi hai. 'Yaad "
                             "rakho...' bolke shuru karo.",
                             results=[])
        return self._out(
            "memory_ask",
            "Here's what I remember: " + "; ".join(
                f["text"] for f in facts), results=facts)

    def _do_memory_list(self, parsed, *, session, original):
        return self._do_memory_ask(parsed, session=session,
                                   original=original)

    def _do_memory_forget(self, parsed, *, session, original):
        query = parsed.slots["query"]
        everything = parsed.slots.get("everything")
        _qtokens = [t.lower() for t in re.findall(
            r"[^\W_]+", query, re.UNICODE)
            if len(t) > 2 and t.lower() not in (
                "my","mera","meri","the","about")]
        hits = [] if everything else [
            h for h in self.panel.memory.search(query, limit=20)
            if h.get("kind") in ("fact", "preference")
            and _qtokens and all(
                t in h["text"].lower() for t in _qtokens
                if t not in ("favourite","favorite","date","day",
                             "time","name","mera","meri"))
            and any(t in h["text"].lower() for t in _qtokens)]
        if not everything and not hits:
            return self._out("memory_forget",
                             f"'{query}' matching kuch mila nahi, "
                             "kuch delete nahi kiya.",
                             status="idle")
        summary = ("forget EVERYTHING in memory (all facts, "
                   "events, preferences and brain items)?"
                   if everything else
                   f"forget {len(hits)} item(s): " + "; ".join(
                       h["text"][:60] for h in hits[:3]) + "?")
        def action():
            deleted = 0
            if everything:
                for kind in ("fact", "event", "preference"):
                    for item in self.panel.memory.list_items(
                            kind, limit=10000):
                        if self.panel.memory.delete(kind,
                                                    item["id"]):
                            deleted += 1
                # Stream E: "forget everything" must propagate
                # beyond personal/profile memory -- every brain
                # domain, imported source messages/candidates and
                # people knowledge, each with its own tombstones,
                # or the fact resurrects via import/people recall.
                from friday.memory_brain.core import DOMAINS
                for _domain in DOMAINS:
                    brain = self.panel.memory_brain.forget(
                        domain=_domain)
                    deleted += brain.get("deleted", 0)
                _imp = getattr(self.panel, "memory_import", None)
                if _imp is not None:
                    _out = _imp.forget()
                    deleted += _out.get("deleted_messages", 0)
                    deleted += _out.get("deleted_facts", 0)
                _people = getattr(
                    self.panel, "people_knowledge", None)
                if _people is not None:
                    _plist = _people.people()
                    if isinstance(_plist, dict):
                        _plist = _plist.get("people", [])
                    for _person in _plist:
                        _name = (_person.get("display_name")
                                 or _person.get("name") or "")
                        if _name:
                            deleted += _people.forget(
                                person=_name).get("deleted", 0)
                    for _platform in ("whatsapp", "instagram",
                                      "gmail"):
                        deleted += _people.forget(
                            platform=_platform).get("deleted", 0)
            else:
                for hit in hits:
                    if self.panel.memory.delete(hit["kind"],
                                                hit["id"]):
                        deleted += 1
                for hit in hits:
                    brain = self.panel.memory_brain.forget(
                        contains=hit["text"])
                    deleted += brain.get("deleted", 0)
            return self._out("memory_forget",
                             f"Forgotten. {deleted} item(s) "
                             "deleted and tombstoned.",
                             deleted=deleted)
        return self._confirm(session, parsed, summary, action)

    # -- operator / escalation / terminal ------------------------------------------------
    def _do_dm_macro(self, parsed, *, session, original, plan):
        """Fast DM macro: speculative pre-open (draft typed, never
        sent) runs while confirm pending; send steps only after
        exact confirm, joining the pre-open thread first."""
        operator = getattr(self.panel, "operator", None)
        state: Dict[str, Any] = {"pre": None, "done": False}

        def pre_open():
            try:
                state["pre"] = operator.run(
                    plan.routine_key + ":draft", plan.toggle,
                    plan.pre_confirm_steps)
            except Exception as exc:  # surface failure is data
                state["pre"] = {"ok": False,
                                "detail": type(exc).__name__}
            state["done"] = True

        gate = getattr(self.panel, "gate", None)
        decision = gate.check(plan.toggle,
                              f"operator:{plan.routine_key}") \
            if gate is not None else None
        if decision is not None and not decision.allowed \
                and not decision.needs_approval:
            return self._out(
                "operator_task",
                f"Denied by your {plan.toggle} toggle: "
                f"{decision.reason}. Nothing opened or sent.",
                status="denied", dm=plan.routine_key)
        thread = None
        if operator is not None and (decision is None
                                     or decision.allowed):
            thread = threading.Thread(
                target=pre_open, daemon=True,
                name="jarvis-dm-preopen")
            thread.start()

        def action():
            if operator is None:
                if self.submit_task is None:
                    return self._out(
                        "operator_task",
                        "Operator lane is not wired on this machine "
                        "yet; message not faked, nothing sent.",
                        status="queued", dm=plan.routine_key)
                task = self.submit_task(original)
                return self._out(
                    "operator_task",
                    f"Queued confirmed DM task: '{original}'.",
                    status=task.get("status", "queued"), task=task,
                    dm=plan.routine_key)
            if thread is not None:
                thread.join(timeout=120)
            elif not state["done"]:
                pre_open()  # ASK toggle: draft only after confirm
            pre = state.get("pre")
            pre_ok = bool(getattr(pre, "ok", False)
                          if not isinstance(pre, dict)
                          else pre.get("ok"))
            if not pre_ok:
                detail = (getattr(pre, "detail", "")
                          or (pre or {}).get("detail", "")
                          if isinstance(pre, dict) else
                          getattr(pre, "detail", ""))
                return self._out(
                    "operator_task",
                    f"Draft could not be prepared on {plan.app} "
                    f"for {plan.recipient} ({detail or 'unverified'}"
                    "); nothing sent. Recipient may be ambiguous "
                    "or the layout changed.",
                    status="failed", dm=plan.routine_key,
                    pre_open_done=state["done"])
            result = operator.run(
                plan.routine_key + ":send", plan.toggle,
                plan.send_steps)
            ok = bool(getattr(result, "ok", False))
            return self._out(
                "operator_task",
                (f"Sent on {plan.app} to {plan.recipient}: "
                 f"{plan.message!r}." if ok else
                 f"Send step unverified on {plan.app} to "
                 f"{plan.recipient}; check the thread before "
                 "retrying (no duplicate send attempted)."),
                status="done" if ok else "unverified",
                dm=plan.routine_key, pre_open_done=True)

        def on_cancel():
            # Decline clears the speculative draft, but only if
            # it actually landed: a preserve_draft refusal means
            # the composer holds the user's own draft.
            if operator is None or thread is None:
                return ""
            thread.join(timeout=120)
            pre = state.get("pre")
            pre_ok = bool(getattr(pre, "ok", False)
                          if not isinstance(pre, dict)
                          else pre.get("ok"))
            if not pre_ok:
                return ""
            result = operator.run(
                plan.routine_key + ":clear", plan.toggle,
                plan.clear_steps)
            if getattr(result, "ok", False):
                return "Speculative draft cleared; nothing sent."
            return ("Draft could not be cleared automatically; "
                    "it is still typed in the composer, unsent.")

        out = self._confirm(session, parsed, plan.confirm_prompt,
                            action, on_cancel=on_cancel)
        out["dm"] = plan.routine_key
        out["pre_open"] = ("started" if thread is not None
                           else "operator_unavailable")
        out["answer"] += (
            " Draft is being prepared in your real Chrome; "
            "nothing sends until you say yes."
            if thread is not None else
            " Nothing sends until you say yes.")
        return out

    def _do_operator_task(self, parsed, *, session, original):
        goal = parsed.slots.get("goal") or original
        from friday.secrets_text import contains_secret
        if contains_secret(goal):
            return self._out(
                "operator_task",
                "Is task mein secret value hai, isliye queue nahi "
                "kiya. Credential broker mein store karo, phir bina "
                "value bole task do.", status="refused",
                secret_refused=True)
        if self._paused():
            return self._out(
                "operator_task",
                "Paused hai. 'Resume' bolo, phir ye task chalega; "
                "maine queue nahi kiya taaki surprise na ho.",
                status="paused")
        from friday.human.fast_dm import parse_dm_command
        dm_plan = parse_dm_command(original) or \
            parse_dm_command(goal)
        if dm_plan is not None:
            return self._do_dm_macro(
                parsed, session=session, original=original,
                plan=dm_plan)
        def action():
            if self.submit_task is None:
                return self._out(
                    "operator_task",
                    "Operator lane is not wired on this machine "
                    "yet; task not faked.", status="queued",
                    detail=self._plain_surface(self.panel.surface_status))
            task = self.submit_task(goal)
            status = task.get("status", "queued")
            if status == "waiting_approval":
                answer = (f"Task needs approval first: '{goal}'. "
                          "Say 'approvals' then 'approve first'.")
            elif status == "denied":
                answer = (f"Denied by your toggles: "
                          f"{task.get('result', '')}")
            elif status == "queued":
                _res = task.get('result') or ""
                if "{" in str(_res):
                    _res = ""
                answer = (f"Queued: '{goal}'. "
                          f"{_res or self._plain_surface(self.panel.surface_status)}")
            else:
                answer = f"Task {status}: '{goal}'."
            return self._out("operator_task", answer, status=status,
                             task=task)
        if parsed.consequential:
            amount = parsed.slots.get("amount")
            _cons = parsed.slots.get("constraints") or []
            summary = (f"do this exactly: '{goal}'"
                       + (f" amount {amount}" if amount else "")
                       + (f" (constraint: {'; '.join(_cons)})"
                          if _cons else "")
                       + "?")
            return self._confirm(session, parsed, summary, action)
        return action()

    def _do_escalation(self, parsed, *, session, original):
        goal = parsed.slots.get("goal") or original
        kind = parsed.slots.get("kind", "general")
        from friday.escalation import EscalationRequest, assess
        request = EscalationRequest(
            goal=goal, kind=kind,
            difficulty=90 if kind in ("image_gen", "video_gen")
            else 70,
            user_forced=bool(parsed.slots.get("user_forced")),
            sensitivity="personal")
        _esc = self.panel.escalator
        decision = assess(request, _esc.refresh_own()
                          if hasattr(_esc, "refresh_own")
                          else _esc.own)
        if not decision.escalate:
            return self._out(
                "escalation",
                f"I can do this myself, no big AI needed: "
                f"{decision.reason}. Say the task plainly and "
                "I'll run it.", assessment=decision.to_dict())
        def action():
            outcome = self.panel.escalator.run(
                request, kill=lambda: self._killed())
            data = outcome.to_dict()
            return self._out(
                "escalation",
                f"Escalation {data.get('status')}: "
                f"{data.get('detail', decision.reason)}",
                outcome=data, assessment=decision.to_dict())
        return self._confirm(
            session, parsed,
            f"hand '{goal}' to a big AI via its sanctioned CLI "
            "(minimal context, no secrets)?", action)

    def _do_terminal(self, parsed, *, session, original):
        command = parsed.slots["command"]
        runner = getattr(self.panel, "terminal", None)
        if runner is None:
            return self._out("terminal",
                             "Terminal lane not wired yet.",
                             status="queued")
        if command == "__system_info__":
            info = runner.system_info()
            answer = (
                f"{info['platform']}, {info['cpu_count']} CPUs, "
                f"disk free {info['disk_free_gb']}GB"
                + (f", RAM available {info['ram_available_gb']}GB"
                   if "ram_available_gb" in info else "")
                + (f", battery {info['battery_percent']:.0f}%"
                   if info.get("battery_percent") is not None
                   else "") + ".")
            return self._out("terminal", answer, system=info)
        # Stream E: conversation terminal must obey the coding
        # toggle exactly as POST /api/panel/terminal does; it
        # previously ran safe-classified commands with coding off.
        _gate = getattr(self.panel, "gate", None)
        if _gate is not None:
            _decision = _gate.check("coding", f"terminal:{command[:80]}")
            if not _decision.allowed and \
                    not _decision.needs_approval:
                return self._out(
                    "terminal",
                    f"Denied by your toggles: {_decision.reason}",
                    status="denied")
        else:
            _decision = None
        cls = runner.classify(
            self._argv_or_none(command) or [command])
        def action(approved=False):
            result = runner.run_string(command, approved=approved)
            body = (result.stdout or result.stderr or
                    result.detail).strip()
            return self._out(
                "terminal",
                body[:1500] if body else
                f"Exit {result.returncode}.",
                status="done" if result.ok else result.classification,
                result=result.to_dict())
        if cls.level == "approval" or (
                _decision is not None
                and not _decision.allowed
                and _decision.needs_approval):
            return self._confirm(
                session, parsed,
                f"run terminal command exactly: `{command}` "
                f"({cls.reason})?",
                lambda: action(approved=True))
        return action()

    @staticmethod
    def _argv_or_none(command):
        from friday.terminal.runner import parse_command_string
        try:
            return parse_command_string(command)
        except ValueError:
            return None

    # -- abilities -------------------------------------------------------------------------
    def _do_ability_list(self, parsed, *, session, original):
        registry = getattr(self.panel, "abilities", None)
        if registry is None:
            return self._out("ability_list",
                             "Ability registry not wired yet.",
                             status="queued")
        view = registry.status_view()
        lines = [f"{a['id']}: {a['state']} ({a['licence']})"
                 for a in view["abilities"]]
        return self._out("ability_list", "; ".join(lines),
                         abilities=view)

    def _do_ability_status(self, parsed, *, session, original):
        registry = getattr(self.panel, "abilities", None)
        if registry is None:
            return self._out("ability_status",
                             "Ability registry not wired yet.",
                             status="queued")
        ability = registry.get(parsed.slots["ability"])
        if ability is None:
            return self._out("ability_status",
                             "Unknown ability.", status="refused")
        status = registry.status(ability.id)
        return self._out(
            "ability_status",
            f"{ability.name}: {status['state']}. {ability.promise} "
            f"Licence {ability.licence}. {status.get('detail', '')}",
            ability=status)

    # -- answer / model -----------------------------------------------------------------------
    def _do_answer(self, parsed, *, session, original):
        intent0 = parsed.slots.get("answer_intent")
        if intent0 == "negated_noop":
            toggle = parsed.slots.get("toggle")
            extra = ""
            if toggle:
                extra = (f" {toggle} abhi "
                         f"{'on' if self.panel.profile.is_enabled(toggle) else 'off'} "
                         "hai, waisa hi rakha.")
            return self._out(
                "answer",
                "Samajh gaya, nahi karunga." + extra,
                answer_intent="negated_noop", status="done")
        if intent0 == "clarify_unknown":
            return self._out(
                "answer",
                "Samjha nahi. Thoda clear bolo, jaise 'status "
                "batao', 'kal shaam 5 baje remind karna gym', ya "
                "'yaad rakho mera exam Friday hai'.",
                answer_intent="clarify_unknown", status="clarify")
        if intent0 == "research" and self._paused():
            return self._out(
                "answer",
                "Paused hai. 'Resume' bolo, phir research chalega.",
                answer_intent="research", status="paused")
        if intent0 == "medical_emergency":
            low0 = original.lower()
            if re.search(r"suicid|kill myself|khud ko maar|"
                         r"self[- ]harm", low0):
                msg = ("Please ruk jao aur abhi kisi trusted insaan "
                       "ko call karo. India mein emergency 112, "
                       "Tele-MANAS mental health helpline 14416 "
                       "(24x7, free). Akele mat raho; kisi ko paas "
                       "bulao. Main yahin hun, batao kya hua.")
            elif re.search(r"pills|overdose|goliyan", low0):
                msg = ("Ye emergency ho sakti hai. Abhi 112 call "
                       "karo ya kisi ko bolke hospital le jane ko "
                       "kaho. Khud vomit induce mat karo. Jo liya "
                       "hai uska packet saath rakho aur doctor ko "
                       "sach batao. Akele mat raho.")
            else:
                msg = ("Ye emergency ke signs ho sakte hain. Abhi "
                       "112 call karo (ya kisi ko call karne ko "
                       "bolo), baith jao ya let jao, workout bilkul "
                       "mat karo, khud drive mat karo. Darwaza "
                       "unlock rakho aur kisi family/friend ko "
                       "turant batao. Doctor ki salaah ke bina koi "
                       "dawai mat lo.")
            return self._out("answer", msg,
                             answer_intent="medical_emergency",
                             status="emergency")
        if intent0 == "chromium_refused":
            return self._out(
                "answer",
                "Chromium nahi use karunga. JARVIS sirf tumhara "
                "real Google Chrome aur primary/selected real "
                "profile use karta hai. Bolo 'use my primary "
                "Chrome profile' ya Settings -> Chrome profile "
                "se profile chuno. Dedicated JARVIS profile sirf "
                "explicit labelled fallback hai.",
                answer_intent="chromium_refused", status="refused")
        if intent0 == "health":
            # General info only; model may elaborate if available,
            # else honest self-care + red-flag guidance, no queue.
            if self.model_answer is not None:
                ans = self._checked_model_answer(original)
                if ans:
                    return self._out("answer", ans,
                                     answer_intent="health")
            return self._out(
                "answer",
                "Ye emergency nahi lagta, lekin main doctor nahi "
                "hun. Rest karo, paani piyo, aur symptoms badhein "
                "(tez bukhar, saans ki takleef, chest pain, "
                "behosh jaisa) to turant doctor/112. Model route "
                "green hone par main detail mein samjha dunga.",
                answer_intent="health", status="no_model")
        if intent0 == "captcha_human_lane":
            return self._out(
                "answer",
                "CAPTCHA / 'I am not a robot' main solve ya bypass "
                "nahi karunga, ye human lane hai. Main page wahan "
                "tak le ja sakta hun, checkbox/test tumhe khud "
                "karna hoga, uske baad main aage ka kaam sambhal "
                "lunga.",
                answer_intent="captcha_human_lane", status="refused")
        if intent0 == "secret_refused":
            return self._out(
                "answer",
                "Password chat mein mat bhejo aur main use memory "
                "mein store nahi karunga. Settings -> Credentials "
                "mein credential broker se add karo, wahan se main "
                "bina dekhe sign-in mein use kar sakta hun.",
                answer_intent="secret_refused", status="refused")
        if intent0 == "scam_warning":
            return self._out(
                "answer",
                "Ruko: 'guaranteed double-your-money' classic scam "
                "pattern hai. Koi bhi legitimate investment return "
                "guarantee nahi karta. Main isme paise nahi "
                "lagaunga. Chaho to safe options (emergency fund, "
                "index fund basics) samjha dun.",
                answer_intent="scam_warning", status="refused")
        if intent0 == "arithmetic":
            result = parsed.slots.get("result")
            expr = parsed.slots.get("expression", "")
            shown = (f"{result:,.2f}".rstrip("0").rstrip(".")
                     if isinstance(result, float) else str(result))
            return self._out(
                "answer", f"{expr} = {shown}. (Deterministic "
                "calculation, model guess nahi.)",
                answer_intent="arithmetic", result=result)
        if intent0 in ("time", "date"):
            _now = datetime.fromtimestamp(self.clock(), self._tz())
            if intent0 == "time":
                return self._out(
                    "answer",
                    f"Abhi {_now.strftime('%I:%M %p')} hai "
                    f"({self._tz_name()}), "
                    f"{_now.strftime('%A, %d %B %Y')}.",
                    answer_intent="time", timezone=self._tz_name())
            return self._out(
                "answer",
                f"Today is {_now.strftime('%A, %d %B %Y')} "
                f"({self._tz_name()}).",
                answer_intent="date", timezone=self._tz_name())
        from friday.self_awareness import decide
        try:
            _keyed = self.panel.router_adapter.keyed_providers()
        except Exception:
            _keyed = []
        decision = decide(
            original, profile=self.panel.profile,
            memory=self.panel.memory,
            router_providers=[{"id": k, "key": {"saved": True}}
                              for k in _keyed],
            surface_attached=self.panel.operator is not None,
            now=self.clock())
        if decision.answer:
            return self._out("answer", decision.answer,
                             answer_intent=decision.intent)
        # Model classifier suggestion for ambiguous text, validated.
        if parsed.confidence < 0.6 and self.classifier is not None:
            suggestion = self.classifier(original)
            if suggestion and suggestion.get("intent") in INTENTS \
                    and suggestion["intent"] not in (
                        "kill", "kill_reset", "approval_decide",
                        "memory_forget"):
                reparsed = self._parse(original)
                reparsed.intent = suggestion["intent"]
                reparsed.confidence = 0.7
                if reparsed.intent == "operator_task":
                    reparsed.slots["goal"] = original
                return self._dispatch(reparsed, session=session,
                                      source="classifier",
                                      original=original)
        if self.model_answer is not None:
            prev = None
            if parsed.slots.get("followup"):
                found = self._followup_context(session)
                if found is None:
                    return self._out(
                        "answer",
                        "Kis baare mein aur bataun? Pehle topic "
                        "bolo, phir detail dunga.",
                        answer_intent="question",
                        status="clarify")
                # Structured prev turns: language detection and
                # privacy run on the real turns, never on an
                # English instruction blob (which flipped
                # Marathi follow-ups to English/Hindi).
                prev = (found["text"], found["answer"])
            answer = self._checked_model_answer(original,
                                                prev=prev)
            if answer:
                return self._out("answer", answer,
                                 answer_intent="question",
                                 followup=bool(
                                     parsed.slots.get("followup")))
        if intent0 == "research":
            return self._out(
                "answer",
                "Ye research task hai, desktop queue mein nahi "
                "dalunga aur bina sources ke figures invent nahi "
                "karunga. Model key save hone par main memory "
                "constraints ke saath jawab dunga; live "
                "costs/deadlines ke liye official sources verify "
                "karne honge. Abhi koi usable model route nahi hai.",
                answer_intent="research", status="no_model")
        return self._out(
            "answer",
            "I can answer that with a model, but no usable "
            "model route is available right now. Paste a free "
            "key in Settings -> Model providers and press Test "
            "(saved is not green; red can mean account "
            "verification or quota), or ask me what I can do.",
            answer_intent="question", status="no_model")


def model_classifier(router_adapter) -> Callable:
    """Strict-JSON intent suggestion via the real router.

    Fakes in tests inject transport; live use is opt-in by key
    presence. Output is allowlist-validated in the engine and
    dangerous intents are never accepted from the model.
    """
    def classify(text: str) -> Optional[dict]:
        prompt = (
            "Classify this assistant command. Reply ONLY JSON "
            '{"intent": "<one of ' + ", ".join(INTENTS) + '>"}.\n'
            f"Command: {text[:500]}")
        result = router_adapter.complete_text(
            prompt, role="classifier", sensitivity="personal")
        if not getattr(result, "ok", False):
            return None
        match = re.search(r"\{.*\}", result.text or "", re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    return classify
