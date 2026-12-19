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

import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from friday.conversation.parser import INTENTS, parse, parse_when

PENDING_TTL_S = 300.0
_CONTROL = {"pause", "resume", "kill", "kill_reset", "status",
            "confirm_yes", "confirm_no", "cancel", "help",
            "approval_list", "key_status", "toggle_status",
            "schedule_list", "memory_ask", "memory_list",
            "ability_list", "ability_status", "answer", "briefing"}


@dataclass
class Pending:
    kind: str                    # clarify | confirm
    parsed: Any                  # Parsed awaiting completion
    question: str
    created: float = field(default_factory=time.time)
    action: Optional[Callable[[], dict]] = None
    summary: str = ""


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
        self.model_answer = model_answer
        self.classifier = classifier
        self.clock = clock
        self._pending: Dict[str, Pending] = {}
        self._lock = threading.Lock()
        self._load_pending()
        self.history: List[dict] = []

    # -- pending persistence (clarify survives restart, A-Medium) --
    def _pending_path(self):
        base = getattr(self.panel, "profile_dir", None)
        return (base / "pending-conversation.json") if base else None

    def _save_pending(self):
        path = self._pending_path()
        if path is None:
            return
        try:
            data = {sess: {"kind": pend.kind, "question": pend.question,
                           "created": pend.created,
                           "intent": pend.parsed.intent,
                           "slots": {k: v for k, v in
                                     pend.parsed.slots.items()
                                     if isinstance(v, (str, int, float,
                                                       bool, dict, list,
                                                       type(None)))},
                           "needs": pend.parsed.needs,
                           "ambiguous": pend.parsed.ambiguous,
                           "raw": pend.parsed.raw}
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
            if pending and self.clock() - pending.created > \
                    PENDING_TTL_S:
                del self._pending[session]
                pending = None
        parsed = parse(text, now=self.clock())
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
        if parsed.needs or parsed.ambiguous:
            with self._lock:
                self._pending[session] = Pending(
                    "clarify", parsed, parsed.ambiguous)
            return self._remember(session, text, self._out(
                parsed.intent, parsed.ambiguous,
                status="clarify", needs=parsed.needs,
                parsed=parsed.to_dict()))
        # Multi-intent: "yaad rakho X aur kal 5 baje Y remind karna"
        # and "remember A and B" must not drop/pollute (A-H3).
        multi = self._multi_intent(text, session)
        if multi is not None:
            return self._remember(session, text, multi)
        # Correction in context: "nahi, 8 baje kar do" edits the most
        # recent job (A-H4).
        if re.match(r"^(nahi|nahin|no|actually)[, ]+", text.lower()) \
                and re.search(r"[0-9]{1,2}\s*(baje|am|pm)", text.lower()):
            jobs = self.panel.scheduler.list()
            if jobs:
                when = parse_when(text, now=self.clock())
                if when.get("kind") == "once":
                    job = max(jobs, key=lambda j: j.created_at)
                    updated = self.panel.scheduler.update(
                        job.id, run_at=when["run_at"], kind="once")
                    return self._remember(session, text, self._out(
                        "schedule_edit",
                        f"Updated '{job.goal}' to " +
                        datetime.fromtimestamp(when["run_at"])
                        .strftime("%a %d %b, %I:%M %p") + ".",
                        job=updated.to_dict() if updated else None))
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
        # remember + remind
        m = re.split(r"\s+(?:aur|and)\s+(?=(?:remind|reminder|"
                     r"yaad dila)\b|(?:kal|parso|tomorrow|"
                     r"roz|daily|har|at\s|shaam|subah).{0,40}"
                     r"(?:remind|reminder|yaad dila))", text,
                     flags=re.IGNORECASE)
        if len(m) == 2 and re.search(
                r"^(remember|yaad rakho|note)", low):
            first = parse(m[0], now=self.clock())
            second_text = m[1]
            if not re.search(r"remind|yaad dila", second_text.lower()):
                second_text += " remind karna"
            second = parse(second_text, now=self.clock())
            if second.intent != "schedule_create":
                second = parse("remind karna " + second_text,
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
            a = self._do_status(parse("status"), session=session,
                                original=text)
            b = self._do_schedule_list(
                parse("scheduled jobs dikhao"), session=session,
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
                part = parse("remember " + fact, now=self.clock())
                outs.append(self._dispatch(
                    part, session=session, source="multi",
                    original=text)["answer"])
            return self._out("memory_remember", "; ".join(outs),
                             multi=True)
        return None

    # -- pending dialogue ---------------------------------------------------
    def _resolve_pending(self, session, pending, text, parsed):
        low = text.lower().strip()
        if parsed.intent in ("cancel", "confirm_no") and \
                pending.kind == "confirm":
            with self._lock:
                self._pending.pop(session, None)
            return self._out(pending.parsed.intent,
                             "Cancelled. Kuch nahi kiya.",
                             status="cancelled")
        if parsed.intent == "cancel":
            with self._lock:
                self._pending.pop(session, None)
            return self._out(pending.parsed.intent,
                             "Cancelled.", status="cancelled")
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
            if parsed.confidence >= 0.9 and parsed.intent not in (
                    "answer",):
                with self._lock:
                    self._pending.pop(session, None)
                return None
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
            if parsed.confidence >= 0.93 and parsed.intent != \
                    pending.parsed.intent:
                with self._lock:
                    self._pending.pop(session, None)
                return None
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
                base = datetime.fromtimestamp(self.clock()).replace(
                    hour=hour, minute=when["minute"], second=0,
                    microsecond=0)
                if base.timestamp() <= self.clock():
                    base = base.fromtimestamp(
                        base.timestamp() + 86400)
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
                when2 = parse_when(text, now=self.clock())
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

    def _confirm(self, session, parsed, summary, action):
        with self._lock:
            self._pending[session] = Pending(
                "confirm", parsed, summary, action=action,
                summary=summary)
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
        self._save_pending()
        from friday.secrets_text import redact as _redact
        text = _redact(text)
        self.history.append({"session": session, "text": text[:200],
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
                    "; ".join(plan_sign_in(name)))
            else:
                answer = (
                    f"No browser surface is attached here, so I "
                    f"cannot {'sign out of' if sign_out else 'sign in to'} "
                    f"{name} from this machine. On your laptop I will: "
                    + "; ".join(plan_sign_in(name)))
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
            next_text = ", next at " + datetime.fromtimestamp(
                nxt).strftime("%d %b %I:%M %p")
        answer = (
            f"JARVIS is {state}. Orb: {panel.orb_state.value}. "
            f"{len(active)} active task(s), {len(approvals)} "
            f"approval(s) pending, {len(jobs)} scheduled job(s)"
            + next_text + ". "
            f"Surface: {panel.surface_status}. "
            f"Models ready: "
            f"{', '.join(panel.router_adapter.keyed_providers()) or 'none yet'}.")
        return self._out("status", answer, state=state,
                         daemon=dstatus, orb=panel.orb_state.value,
                         active_tasks=len(active),
                         pending_approvals=len(approvals),
                         jobs=len(jobs), next_run=nxt)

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
            when_text = datetime.fromtimestamp(
                when["run_at"]).strftime("%a %d %b, %I:%M %p")
        note = ""
        if self._paused():
            note = " (Paused hai, resume ke baad chalega.)"
        elif not self.panel.profile.is_enabled(
                "proactive_scheduled"):
            note = (" Note: proactive/scheduled toggle is off, so "
                    "it will wait for approval at run time.")
        return self._out(
            "schedule_create",
            f"Scheduled: '{goal}' -- {when_text}.{note}",
            job=created.to_dict())

    def _do_schedule_edit(self, parsed, *, session, original):
        jobs = self.panel.scheduler.list()
        selector = (parsed.slots.get("selector") or "").strip().lower()
        when = parsed.slots.get("when") or {}
        matches = [j for j in jobs if selector and
                   all(t in j.goal.lower() for t in selector.split())]
        if not matches and selector:
            matches = [j for j in jobs
                       if selector.split()[0] in j.goal.lower()]
        if len(matches) != 1:
            return self._out(
                "schedule_edit",
                ("Kaunsa job edit karun? " + "; ".join(
                    j.goal for j in (matches or jobs)))
                if jobs else "Koi scheduled job nahi hai.",
                status="clarify")
        job = matches[0]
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
            (datetime.fromtimestamp(updated.next_run)
             .strftime("%a %d %b, %I:%M %p")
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
            nxt = (datetime.fromtimestamp(job.next_run)
                   .strftime("%d %b %I:%M %p")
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
            return self._out(
                "toggle_set",
                f"{TOGGLES[toggle]}: {state}.",
                toggle=toggle, enabled=self.panel.profile
                .is_enabled(toggle),
                level=int(self.panel.profile.level(toggle)))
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
            return self._out(
                "preset_set",
                f"Autonomy preset: {preset}. Payments still "
                "exact-approve, always.", preset=preset)
        if parsed.consequential:
            return self._confirm(
                session, parsed,
                "switch to limitless autonomy? Toggles go free "
                "(payments still exact-approve).", action)
        return action()

    def _do_settings_set(self, parsed, *, session, original):
        field_name = parsed.slots["field"]
        value = parsed.slots["value"]
        import copy
        candidate = copy.deepcopy(self.panel.profile)
        setattr(candidate, field_name, value)
        problems = candidate.validate()
        if problems:
            return self._out("settings_set",
                             "Not saved: " + "; ".join(problems),
                             status="refused")
        self.panel.profile = candidate
        self.panel.gate.profile = candidate
        self.panel.broker._profile = candidate
        self.panel.voice.profile = candidate
        self.panel.router_service.profile = candidate
        self.panel.save()
        labels = {"user_name": "your name",
                  "assistant_name": "my name",
                  "wake_phrase": "wake phrase",
                  "language": "language"}
        return self._out("settings_set",
                         f"Done: {labels[field_name]} is now "
                         f"'{value}'.", field=field_name, value=value)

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
            state = ("saved" if key.get("saved") else
                     key.get("state", "not saved"))
            lines.append(f"{prov['id']}: key {state}")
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
        ok = bool(status.get("ok") or status.get("saved")
                  and status.get("state") in ("ok", "valid",
                                              "local"))
        return self._out(
            "key_test",
            f"{provider} key test: {status.get('state', status)}"
            + ("" if ok else " -- check the key in Settings."),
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
                    self.clock() + _off * 86400).strftime("%d %b %Y")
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
            f"Yaad rakh liya: {text}" if ref else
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
                brain = self.panel.memory_brain.forget(
                    domain="personal")
                deleted += brain.get("deleted", 0)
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
        def action():
            if self.submit_task is None:
                return self._out(
                    "operator_task",
                    "Operator lane is not wired on this machine "
                    "yet; task not faked.", status="queued",
                    detail=self.panel.surface_status)
            task = self.submit_task(goal)
            status = task.get("status", "queued")
            if status == "waiting_approval":
                answer = (f"Task needs approval first: '{goal}'. "
                          "Say 'approvals' then 'approve first'.")
            elif status == "denied":
                answer = (f"Denied by your toggles: "
                          f"{task.get('result', '')}")
            elif status == "queued":
                answer = (f"Queued: '{goal}'. "
                          f"{task.get('result') or self.panel.surface_status}")
            else:
                answer = f"Task {status}: '{goal}'."
            return self._out("operator_task", answer, status=status,
                             task=task)
        if parsed.consequential:
            amount = parsed.slots.get("amount")
            summary = (f"do this exactly: '{goal}'"
                       + (f" amount {amount}" if amount else "")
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
        decision = assess(request, self.panel.escalator.own)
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
        if cls.level == "approval":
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
        from friday.self_awareness import decide
        decision = decide(
            original, profile=self.panel.profile,
            memory=self.panel.memory,
            router_providers=self.panel.router_service
            .providers_view(),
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
                reparsed = parse(original, now=self.clock())
                reparsed.intent = suggestion["intent"]
                reparsed.confidence = 0.7
                if reparsed.intent == "operator_task":
                    reparsed.slots["goal"] = original
                return self._dispatch(reparsed, session=session,
                                      source="classifier",
                                      original=original)
        if self.model_answer is not None:
            answer = self.model_answer(original)
            if answer:
                return self._out("answer", answer,
                                 answer_intent="question")
        return self._out(
            "answer",
            "I can answer that with a model, but no provider key "
            "is saved yet. Paste one in Settings -> Model "
            "providers, or ask me what I can do.",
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
