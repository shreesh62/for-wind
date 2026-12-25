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
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from friday.conversation.parser import (
    INTENTS, Parsed, contains_secret_shape, parse,
    parse_when,
    profile_timezone, redact_obj_shapes, redact_secret_shapes,
    tzinfo_for)
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

PENDING_TTL_S = 300.0
# Identical-goal dedupe (crazy81): a live progress card may
# answer a repeat only while it is demonstrably fresh for its
# state.  Planning is a brief pre-execution phase; a card
# still "planning" (or queued/parked) long after creation is
# a zombie from shared/stale state and must not swallow a new
# request.  Actively executing states get a longer window.
_DEDUPE_FRESH_S = {
    "planning": 300.0,
    "queued": 3600.0,
    "waiting_approval": 3600.0,
    "blocked": 3600.0,
    "paused": 3600.0,
    "running": 14400.0,
    "verifying": 14400.0,
    "retrying": 14400.0,
    "repairing": 14400.0,
}
# In-flight claim for concurrent identical non-consequential
# submissions: held only while submit_task runs, so a second
# simultaneous command dedupes instead of double-submitting.
# A claim older than this is abandoned (dead submitter).
_OPERATOR_CLAIM_TTL_S = 900.0
_OPERATOR_CLAIM_LOCK = threading.Lock()
_CONTROL = {"pause", "resume", "kill", "kill_reset", "status",
            "confirm_yes", "confirm_no", "cancel", "help",
            "approval_list", "key_status", "toggle_status",
            "schedule_list", "memory_ask", "memory_list",
            "ability_list", "ability_status", "answer", "briefing",
            "chrome_profile_status"}
# A pending confirm consumes ONLY a clear yes/no reply.  These
# anchored shapes are clear replies in confirm context even
# though the standalone parser reads some as tasks ("yes
# please" queued as an operator goal, "no thanks" clarified);
# anything carrying a new command ("yes, open gmail instead")
# does not match and supersedes instead (fix87).
_CLEAR_YES = re.compile(
    r"(?:yes|yeah|yep|haan|ha|han|ok|okay|sure|bilkul|"
    r"theek hai|thik hai|go ahead|kar do|kardo|confirm|"
    r"approved?|haan karo|haan kar do|yes please|"
    r"theek hai karo|thik hai karo|chalega|chalel|ho|"
    r"ho kar|ho kara|"
    r"please do|do it|yes,? do it|haan,? bhej do)"
    r"(?:\s+please)?[.!]?", re.IGNORECASE)
_CLEAR_NO = re.compile(
    r"(?:no|nahi|nahin|no thanks|no thank you|nahi thanks|"
    r"mat karo|nahi,? mat karo|no,? don'?t|don'?t|"
    r"nahi karo|nahin karo|nako|nako karu|"
    r"rehne do|chhodo|chhod do|deny|not now|abhi nahi|"
    r"koi baat nahi|nahi chahiye|nahin chahiye|"
    r"never ?mind|forget it|leave it)"
    r"(?:\s+(?:please|yaar|jarvis|bhai))?[.!]?", re.IGNORECASE)
# Answer-lane intents that are explicit new instructions, not
# read-only interruptions: they supersede a pending confirm
# instead of being answered beside it while it stays alive to
# hijack the next command (fix87).
_ACTION_ANSWER = {"negated_noop", "research", "draft"}

# --- crazy46 memory/language mechanisms -----------------------
_QUESTION_WORDS = {
    "kya", "kay", "konta", "konti", "konte", "kon", "kaun",
    "what", "which", "who"}
_PREF_STRENGTH = {
    "bilkul", "ajibat", "bahut", "khup", "really",
    "absolutely", "very", "zyada", "thoda", "thodi",
    "sa", "si", "to", "bhi"}
_REL_NORM = {
    "dost": "friend", "mitra": "friend", "friend": "friend",
    "bhai": "brother", "bhau": "brother",
    "brother": "brother", "behen": "sister",
    "bahin": "sister",
    "sister": "sister", "mom": "mother", "maa": "mother",
    "aai": "mother",
    "mother": "mother", "papa": "father", "dad": "father",
    "father": "father", "beta": "son", "son": "son",
    "beti": "daughter", "daughter": "daughter",
    "wife": "wife", "husband": "husband", "uncle": "uncle",
    "aunty": "aunt", "aunt": "aunt", "cousin": "cousin",
    "teacher": "teacher", "boss": "boss",
    "girlfriend": "girlfriend", "boyfriend": "boyfriend",
    "partner": "partner", "chacha": "uncle", "mama": "uncle",
    "mami": "aunt", "bua": "aunt", "mausi": "aunt",
    "dada": "grandfather", "nana": "grandfather",
    "dadi": "grandmother", "nani": "grandmother",
    # Marathi relation nouns (crazy131): baba/vadil father,
    # kaka uncle, mavshi/atya aunt, aaji/aajoba grandparents.
    "baba": "father", "vadil": "father", "kaka": "uncle",
    "mavshi": "aunt", "atya": "aunt", "aaji": "grandmother",
    "aajoba": "grandfather"}


def _pref_parse(text):
    """(object, polarity, strength) for a preference fact.

    Polarity is like/dislike/occasional; strength words are
    stripped from the object so a change of mind about the
    same object supersedes instead of accumulating both.
    """
    low = " ".join(str(text or "").lower().split()).strip(" .?")
    # Temporal scope is not part of the preference frame
    # (crazy105): "sirf aaj (25 Dec 2026) mujhe coffee
    # pasand hai" stored but open recall said nothing was
    # remembered, because the anchored prefix broke the
    # frame match.  Expiry is judged by the caller from
    # the anchored date in the stored text.
    low = re.sub(
        r"^(?:sirf\s+aaj(?:\s+ke\s+liye)?|aaj\s+ke\s+liye|"
        r"only\s+for\s+today|only\s+today|kal\s+tak|"
        r"sirf\s+kal|kal\s+ke\s+liye|"
        r"only\s+for\s+tomorrow|sirf\s+is\s+hafte|"
        r"is\s+hafte|this\s+week)\s*"
        r"(?:\((?:week\s+of\s+)?\d{2}\s+[a-z]{3}\s+\d{4}\)\s*)?",
        "", low)
    m = re.match(r"^(?:kabhi\s+kabhi|kabhi\s+kabhar)\s+(.+?)\s+"
                 r"(?:chalti|chalta|chalega|chalegi|chal\s+jati|"
                 r"chal\s+jata)\s+(?:hai|ahe)$", low)
    if m:
        return m.group(1).strip(), "occasional", "kabhi kabhi"
    m = re.match(r"^pehle\s+(.+?)\s+pasand\s+(?:thi|tha)\s+"
                 r"ab\s+nahi(?:\s+hai)?$", low)
    if m:
        return m.group(1).strip(), "dislike", ""
    m = re.match(
        r"^(?:wah\s+|(?:haan\s+)+|ab\s+|aata\s+)?"
        r"(?:mujhe|mala)\s+"
        r"(.+?)\s+(?:pasand|avdat|avadta|avadte|avadto)\s*"
        r"(nahi|nahin)?\s*(?:hai|ahe)?$", low)
    if m:
        obj = " ".join(w for w in m.group(1).split()
                       if w not in _PREF_STRENGTH)
        strength = " ".join(w for w in m.group(1).split()
                            if w in _PREF_STRENGTH
                            and w not in ("sa", "to", "bhi"))
        if obj and not all(
                w in _QUESTION_WORDS for w in obj.split()):
            # A stored question ("mujhe kya pasand hai") is
            # not a preference for an item called "kya".
            return obj, ("dislike" if m.group(2) else "like"), \
                strength
    m = re.match(r"^(?:mujhe|mala)\s+(.+?)\s+(?:achha|acha|"
                 r"bara)\s+nahi\s+lagta(?:\s+hai)?$", low)
    if m:
        obj = " ".join(w for w in m.group(1).split()
                       if w not in _PREF_STRENGTH)
        return obj, "dislike", ""
    m = re.match(r"^(?:sometimes|occasionally)\s+i\s+"
                 r"(?:like|love)\s+(.+)$", low)
    if m:
        return m.group(1).strip(), "occasional", "kabhi kabhi"
    m = re.match(r"^i\s+(?:occasionally|sometimes)\s+"
                 r"(?:like|love)\s+(.+)$", low)
    if m:
        return m.group(1).strip(), "occasional", "kabhi kabhi"
    m = re.match(r"^i\s+(?:don'?t|do not|never|no longer)\s+"
                 r"(?:like|love)\s+(.+?)(?:\s+at all)?$", low)
    if m:
        return m.group(1).strip(), "dislike", ""
    m = re.match(r"^i\s+(really\s+|absolutely\s+)?"
                 r"(like|love|hate|dislike|prefer)\s+(.+)$", low)
    if m:
        return m.group(3).strip(), (
            "dislike" if m.group(2) in ("hate", "dislike")
            else "like"), (m.group(1) or "").strip()
    return None


def _other_pref_parse(text):
    """(owner, object, polarity) for another person's
    preference, else None.  Attribution is part of the fact:
    a sister's/mom's/Rahul's like is never the user's, and
    owner recall answers from these only (crazy77)."""
    low = " ".join(str(text or "").lower().split()).strip(" .?")
    m = re.match(r"^(.+?)\s+ko\s+(.+?)\s+pasand\s*"
                 r"(nahi|nahin)?\s*(?:hai|ahe)?$", low)
    if m and m.group(1).strip() not in ("mujhe", "mala"):
        obj = " ".join(w for w in m.group(2).split()
                       if w not in _PREF_STRENGTH)
        if obj:
            return (m.group(1).strip(), obj,
                    "dislike" if m.group(3) else "like")
    m = re.match(r"^(.+?)\s+la\s+(.+?)\s+"
                 r"(?:avadto|avadte|avadta|avdat)\s*"
                 r"(nahi|nahin)?$", low)
    if m and m.group(1).strip() != "mala":
        return (m.group(1).strip(), m.group(2).strip(),
                "dislike" if m.group(3) else "like")
    m = re.match(r"^(.+?)\s+(likes|loves|hates|dislikes|"
                 r"prefers)\s+(.+)$", low)
    if m and m.group(1).strip() not in ("i", "my", "mera",
                                        "meri", "mujhe"):
        return (m.group(1).strip(), m.group(3).strip(),
                "dislike" if m.group(2) in ("hates", "dislikes")
                else "like")
    return None


def _relation_chain(text):
    """Normalised relation chain, e.g. dost ka bhai ->
    [friend, brother]; mera bhai -> [brother].  A chain
    fact must never answer a shorter/different chain ask."""
    toks = re.findall(r"[a-z']+", str(text or "").lower())
    toks = [t.strip("'") for t in toks]
    # "friend's" -> friend, s
    flat = []
    for t in toks:
        if t.endswith("'s") and len(t) > 2:
            flat += [t[:-2], "s"]
        else:
            flat.append(t)
    best = []
    for i, t in enumerate(flat):
        if t not in _REL_NORM:
            continue
        chain = [_REL_NORM[t]]
        j = i
        while j + 2 < len(flat) + 1 and j + 2 <= len(flat) - 1 \
                and flat[j + 1] in ("ka", "ki", "ke", "cha",
                                    "chi", "che", "s") \
                and flat[j + 2] in _REL_NORM:
            chain.append(_REL_NORM[flat[j + 2]])
            j += 2
        if len(chain) > len(best):
            best = chain
    if best:
        return best
    return []


@dataclass
class Pending:
    kind: str                    # clarify | confirm
    parsed: Any                  # Parsed awaiting completion
    question: str
    created: float = field(default_factory=time.time)
    action: Optional[Callable[[], dict]] = None
    summary: str = ""
    on_cancel: Optional[Callable[[], Any]] = None

    def __post_init__(self):
        # Corrupt pending state must expire, never immortalise
        # a confirm/clarify or crash the expiry check.
        import math as _math
        _corrupt = self.kind not in ("clarify", "confirm") or (
            isinstance(self.question, str)
            and len(self.question) > 4000) or (
            isinstance(self.summary, str)
            and len(self.summary) > 4000) or \
            not isinstance(self.question, str) or \
            not isinstance(self.summary, str) or \
            (self.action is not None
             and not callable(self.action)) or \
            (self.on_cancel is not None
             and not callable(self.on_cancel)) or \
            not isinstance(getattr(self.parsed, "intent", None), str) \
            or not getattr(self.parsed, "intent", "")
        if self.kind not in ("clarify", "confirm"):
            self.kind = "clarify"
        # Pending questions/summaries are echoed and persisted:
        # secret shapes never ride along verbatim.
        self.question = redact_secret_shapes(
            self.question)[:4000] \
            if isinstance(self.question, str) else ""
        self.summary = redact_secret_shapes(
            self.summary)[:4000] \
            if isinstance(self.summary, str) else ""
        if _corrupt:
            # Corrupt kind / truncated confirm summary expires
            # immediately and drops its action: it must never
            # clarify-dispatch or confirm a partial summary.
            self.created = 0.0
            self.action = None
            self.on_cancel = None
        if isinstance(self.created, bool) \
                or not isinstance(self.created, (int, float)) \
                or not 0 <= self.created <= 4102444800 \
                or not _math.isfinite(float(self.created)):
            self.created = 0.0
        else:
            self.created = float(self.created)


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
        # The panel creates this command's own progress card
        # (kind=operator, goal=text, state=planning) before
        # routing; task-control/dedupe scans must never treat
        # that card as a pre-existing live task, or every
        # first-time consequential command self-dedupes and
        # never reaches its confirm (suite68).
        self._own_progress_var = contextvars.ContextVar(
            "jarvis_own_progress_id", default="")
        self.classifier = classifier
        # Optional live-information lookup lane (crazy67):
        # callable(query, category=, date_offset_days=,
        # place=) -> [{text, source, fetched_at, ...}].
        # Absent/failed means honest needs-live-check; the
        # model is never a substitute source for live facts.
        self.live_lookup = None
        self.clock = clock
        self._pending: Dict[str, Pending] = {}
        # Compound clauses can each need their own confirm/
        # clarify ("delete a, delete b, and what is 2+2"):
        # extras queue behind the active pending instead of
        # overwriting it, so one "haan" approves exactly one
        # clause and the next is re-asked (crazy112).
        self._pending_queue: Dict[str, list] = {}
        self.last_error: str = ""
        self._expired_notes: Dict[str, str] = {}
        # Per-session control epoch: a cancel/pause arriving
        # while a compound command is dispatching its clauses
        # bumps the epoch, and the compound stops before its
        # remaining clauses instead of running them anyway
        # and reporting a clean queue (crazy33).
        self._control_epoch: Dict[str, int] = {}
        self._control_epoch_kind: Dict[str, str] = {}
        self._lock = threading.Lock()
        # Serialises duplicate-check + submit so concurrent
        # identical goals cannot all pass the check before
        # any of them queues (crazy84 race).
        self._operator_lock = threading.RLock()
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
                                        detail=detail,
                                        question=text)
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
                retry, language, detail=detail, question=text)
            if retry and len(retry_problems) < len(problems):
                ans, problems = retry, retry_problems
            if problems == ["wrong_script"] and \
                    not language.endswith("devanagari"):
                salvaged = transliterate_devanagari_to_roman(ans)
                if not check_answer_quality(salvaged, language,
                                            detail=detail):
                    return clean_display_text(salvaged,
                                              detail=detail)
        if problems and set(problems) & {
                "identity_claim", "refusal_language", "empty",
                "live_unverified"}:
            # Never ship an identity claim/refusal/empty answer
            # or an invented live figure, even when other
            # problems ride along.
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
        text = value if isinstance(value, str) else ""
        low = text.lower()
        # Negated/false surface state is not attachment:
        # "not ready" / {'attached': False} must never read as
        # a real Chrome profile being available.
        if any(w in low for w in (
                "not attached", "not ready", "no surface",
                "unavailable", "attached': false",
                'attached": false', "'ok': false", '"ok": false',
                "detached", "unattached")) \
                or re.search(r"\bnot\s+(?:yet\s+)?"
                             r"(?:attached|ready)\b", low):
            return ("your laptop surface is not attached here yet; "
                    "the task is queued honestly for the PC")
        if re.search(r"\b(?:attached|ready)\b", low) or \
                any(w in low for w in ("'ok': true",
                                       '"ok": true')):
            return "desktop surface attached (real Chrome profile)"
        if "{" in text or ("platform" in low and "browser" in low):
            return ("your laptop surface is not attached here yet; "
                    "the task is queued honestly for the PC")
        if not text:
            return "queued for your laptop"
        from friday.planner._constraints import redacted_bounded
        return redacted_bounded(text, 500) \
            or "queued for your laptop"

    # -- pending persistence (clarify survives restart, A-Medium) --
    def _pending_path(self):
        base = getattr(self.panel, "profile_dir", None)
        return (base / "pending-conversation.json") if base else None

    def _save_pending(self):
        path = self._pending_path()
        if path is None:
            return
        try:
            data = {redact_secret_shapes(sess): {
                           "kind": pend.kind,
                           "question": redact_secret_shapes(
                               pend.question),
                           "created": pend.created,
                           "intent": redact_secret_shapes(
                               pend.parsed.intent)
                           if isinstance(
                               pend.parsed.intent, str) else "",
                           "slots": redact_obj_shapes(
                               {k: v for k, v in
                                pend.parsed.slots.items()
                                if isinstance(
                                    v, (str, int, float, bool,
                                        dict, list, type(None)))}),
                           "needs": redact_obj_shapes(
                               pend.parsed.needs),
                           "ambiguous": redact_secret_shapes(
                               pend.parsed.ambiguous)
                           if isinstance(
                               pend.parsed.ambiguous, str) else "",
                           # Never persist a secret value in the
                           # clarify file (restart-surviving).
                           "raw": redact_obj_shapes(
                               pend.parsed.raw)}
                    for sess, pend in self._pending.items()
                    if pend.kind == "clarify"}
            from friday.atomic_io import write_text_atomic
            write_text_atomic(path, json.dumps(data))
        except Exception as exc:  # noqa: BLE001
            # Clarify state will not survive restart; recorded
            # instead of silently promising continuity.
            self.last_error = (f"pending save failed: "
                               f"{exc_note(exc)}")
            logger.warning("conversation %s", self.last_error)

    def _load_pending(self):
        path = self._pending_path()
        if path is None or not path.is_file():
            return
        try:
            from friday.conversation.parser import Parsed
            from friday.bounded_io import read_text_capped
            data = json.loads(read_text_capped(path, 16777216))
            if not isinstance(data, dict):
                raise ValueError("pending file is not an object")
            now = self.clock()
            for sess, item in list(data.items())[:100]:
                # Per-item: one corrupt entry must not lose the
                # rest, and a NaN/future created must not make a
                # clarify immortal (NaN comparisons are False).
                if not isinstance(sess, str) or not isinstance(item, dict):
                    continue
                created = item.get("created")
                if isinstance(created, bool) or not isinstance(
                        created, (int, float)):
                    continue
                try:
                    created = float(created)
                except OverflowError:
                    continue
                import math
                if not math.isfinite(created) or created > now \
                        or now - created > PENDING_TTL_S:
                    continue
                question = item.get("question", "")
                parsed = Parsed(item.get("intent", ""),
                                slots=item.get("slots", {}),
                                needs=item.get("needs", []),
                                ambiguous=item.get("ambiguous", ""),
                                raw=item.get("raw", ""))
                if not parsed.intent:
                    continue
                self._pending[self._session_key(sess)] = Pending(
                    "clarify", parsed,
                    question[:4000] if isinstance(question, str) else "",
                    created=created)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"pending load failed: "
                               f"{exc_note(exc)}")
            logger.warning("conversation %s", self.last_error)

    # -- public -----------------------------------------------------------
    def handle(self, text: str, *, session: str = "chat",
               source: str = "chat", model_answer=None,
               progress_id: str = "") -> dict:
        token = self._own_progress_var.set(
            progress_id if isinstance(progress_id, str)
            and len(progress_id) <= 128 else "")
        try:
            return self._handle_impl(
                text, session=session, source=source,
                model_answer=model_answer)
        finally:
            self._own_progress_var.reset(token)

    def _handle_impl(self, text: str, *, session: str = "chat",
                     source: str = "chat",
                     model_answer=None) -> dict:
        if model_answer is not None:
            self.model_answer = model_answer
        if not isinstance(session, str) or not session:
            session = "chat"
        session = self._session_key(session)
        text = text.strip() if isinstance(text, str) else ""
        if len(text) > 4000:
            return self._out("answer", "Message too long (4000 char "
                             "limit). Chhota karke bhejo.",
                             status="refused")
        # Secret values are refused before parse/dispatch so no
        # lane (memory ask, clarify, operator, model) can echo,
        # store or queue them.  History bookkeeping in _remember
        # redacts the text it keeps.
        from friday.secrets_text import contains_secret
        if contains_secret(text) or contains_secret_shape(text):
            return self._remember(session, text, self._out(
                "secret_refused",
                "Ye secret lagta hai, isliye main use repeat, "
                "store ya queue nahi karunga. Passwords/codes "
                "credential broker (the Credentials & sign-in section) mein "
                "rakho; wahan se main bina dekhe use kar sakta hun.",
                status="refused", secret_refused=True))
        with self._lock:
            pending = self._pending.get(session)
            expired = None
            if pending is not None:
                import math as _math
                _created = getattr(pending, "created", None)
                _now = self.clock()
                _valid = isinstance(_created, (int, float)) \
                    and not isinstance(_created, bool) \
                    and abs(_created) <= 4102444800 \
                    and _math.isfinite(float(_created)) \
                    and isinstance(_now, (int, float)) \
                    and abs(_now) <= 4102444800 \
                    and _math.isfinite(float(_now)) \
                    and _created <= _now \
                    and _now - _created <= PENDING_TTL_S
                if not _valid:
                    # Future/NaN/corrupt created must not make a
                    # confirm immortal (approval binding expiry).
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
            while len(self._expired_notes) > 100:
                self._expired_notes.pop(
                    next(iter(self._expired_notes)), None)
        parsed = self._parse(text)
        # Task-scoped pause/resume/cancel acts on the live
        # progress task immediately: it is not a pending-confirm
        # answer and must not queue behind the task it controls.
        if parsed.slots.get("task_scope") is True:
            return self._remember(session, text, self._dispatch(
                parsed, session=session, source=source,
                original=text))
        # Medical emergency lane answers immediately, regardless of
        # pending confirm, kill switch, or model presence (C3).
        if parsed.slots.get("answer_intent") == "medical_emergency":
            return self._remember(session, text, self._dispatch(
                parsed, session=session, source=source, original=text))
        # Numeric follow-up on the last deterministic result in
        # this session: "usme 8 aur jodo", "uska double kitna",
        # "isme se 5 ghatao". No prior result -> clarify, never
        # guess a referent.
        _fu = re.fullmatch(
            r"(?:usme|isme|usmein|ismein|uska|iska|usko|isko|"
            r"that|it)(?:\s+se)?(?:\s+aur)?\s+"
            r"(?:([0-9][0-9,]*\.?[0-9]*)\s+(?:aur\s+|se\s+)?"
            r"(jodo|jod do|ghatao|ghata do|guna karo|"
            r"guna kar do|bhaag karo|bhaag kar do|add|"
            r"subtract|multiply|divide)|"
            r"(double|dugna|aadha|half|square|cube)"
            r"(?:\s+(?:karo|kar do|batao|kitna))?)"
            r"(?:\s+kitna)?(?:\s+hoga|\s+hua)?\??",
            text.lower().strip())
        if _fu:
            _prev = None
            for _item in reversed(self.history):
                if _item.get("session") == session and \
                        isinstance(_item.get("result"),
                                   (int, float)):
                    _prev = float(_item["result"])
                    break
            if _prev is None:
                return self._remember(session, text, self._out(
                    "answer",
                    "Kis number par? Pehle ek calculation bolo, "
                    "phir 'usme ... jodo' chalega.",
                    status="clarify"))
            if _fu.group(3):
                _word = _fu.group(3)
                _val = {"double": _prev * 2, "dugna": _prev * 2,
                        "aadha": _prev / 2, "half": _prev / 2,
                        "square": _prev ** 2,
                        "cube": _prev ** 3}[_word]
                _expr = f"{_word} of {_prev:g}"
            else:
                _n = float(_fu.group(1).replace(",", ""))
                _op = _fu.group(2)
                if _op.startswith(("jod", "add")):
                    _val, _expr = _prev + _n, f"{_prev:g} + {_n:g}"
                elif _op.startswith(("ghata", "subtract")):
                    _val, _expr = _prev - _n, f"{_prev:g} - {_n:g}"
                elif _op.startswith(("guna", "multiply")):
                    _val, _expr = _prev * _n, f"{_prev:g} * {_n:g}"
                elif _n == 0:
                    return self._remember(session, text, self._out(
                        "answer",
                        "Zero se bhaag undefined hai.",
                        status="done"))
                else:
                    _val, _expr = _prev / _n, f"{_prev:g} / {_n:g}"
            _shown = (f"{_val:,.2f}".rstrip("0").rstrip(".")
                      if isinstance(_val, float) else str(_val))
            return self._remember(session, text, self._out(
                "answer",
                f"{_expr} = {_shown}. (Deterministic "
                "calculation, model guess nahi.)",
                answer_intent="arithmetic", result=_val))
        _ana_prev = None
        for _item in reversed(self.history):
            if _item.get("session") == session and \
                    isinstance(_item.get("result"),
                               (int, float)):
                _ana_prev = float(_item["result"])
                break
        _ana = self._anaphoric_arith(text, _ana_prev)
        if _ana is not None:
            if _ana[0] == "clarify":
                return self._remember(session, text, self._out(
                    "answer",
                    "Kis number par? Pehle ek calculation bolo, "
                    "phir 'multiply that by 3' chalega.",
                    status="clarify"))
            return self._remember(session, text, self._out(
                "answer", _ana[0], answer_intent="arithmetic",
                result=_ana[1]))
        # Progress truth from the snapshot, never the model
        # lane and never an invented percentage (crazy124):
        # "progress batao" / "dusra task kitna hua" answered
        # no_model while live tasks existed.
        _prog = self._progress_answer(text)
        if _prog is not None:
            return self._remember(session, text, _prog)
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
        if pending is None and self._task_control_targets(
                "cancel") and (
                parsed.intent in ("cancel", "confirm_no") or
                _CLEAR_NO.fullmatch(
                    " ".join(str(text or "").strip().split()))):
            # Bare "cancel" with live tasks and no pending
            # confirm means the task(s): it used to answer
            # "nothing pending" while queued work ran on.
            # Polite declines ("rehne do", "koi baat nahi")
            # mean the same against queued work (crazy40);
            # with several live tasks dispatch asks which.
            _decline = Parsed("cancel", raw=text,
                              language=parsed.language,
                              confidence=0.95)
            _decline.slots["task_scope"] = True
            return self._remember(session, text, self._dispatch(
                _decline, session=session, source=source,
                original=text))
        if parsed.intent in ("confirm_yes", "confirm_no", "cancel"):
            return self._remember(session, text, self._out(
                "answer", "Nothing pending to confirm. "
                "Koi command bolo.", status="idle"))
        if pending is None and not self._killed():
            _named = self._named_task_control(text, session)
            if _named is not None:
                return self._remember(session, text, _named)
        # Correction mid-task: "nahi firefox kholo" supersedes
        # the most recent live task instead of queueing beside
        # it; a demonstrative with no named object ("wo wala
        # nahi ye wala kholo", "nahi dusra wala") clarifies
        # instead of queueing a nonsense goal (crazy33).
        if pending is None and not self._killed():
            _vague_corr = re.fullmatch(
                r"(?:wo|woh|ye|yeh) wala nahi "
                r"(?:ye|yeh|wo|woh) wala"
                r"(?: kholo| chalao| karo| lagao| band karo)?"
                r"|(?:nahi |nahin )?(?:dusra|doosra|dusri) wala"
                r"(?: kholo| chalao| karo)?",
                text.lower().strip())
            if _vague_corr:
                return self._remember(session, text, self._out(
                    "answer",
                    "Dusra/ye wala kya? Naam bolo, phir wahi "
                    "karunga; pichla task abhi chhua nahi.",
                    status="clarify"))
            _corr = re.match(r"(?:nahi|nahin|no)[, ]+(.+)$",
                             text, flags=re.IGNORECASE)
            if _corr:
                _rest = _corr.group(1).strip()
                _part = self._parse(_rest)
                if _part.intent == "operator_task" and not \
                        _part.needs and not _part.ambiguous:
                    # A correction arriving while a compound
                    # is still dispatching supersedes that
                    # compound too, not just queued tasks:
                    # remaining clauses must not run beside
                    # the replacement (crazy84).
                    self._bump_control_epoch(session, "cancel")
                    _targets = self._task_control_targets(
                        "cancel")
                    _note = ""
                    if _targets:
                        _tracker = getattr(
                            self.panel, "progress", None)
                        _fn = getattr(_tracker,
                                      "request_cancel", None)
                        _goal = str(_targets[0].get("goal")
                                    or "")[:160]
                        if callable(_fn) and _fn(str(
                                _targets[0].get("id") or "")):
                            _note = (f"Pichla task cancel kiya: "
                                     f"{_goal}\n")
                    _out = self._dispatch(
                        _part, session=session, source=source,
                        original=_rest)
                    if _note:
                        _out = dict(_out)
                        _out["answer"] = _note + _out["answer"]
                    return self._remember(session, text, _out)
            # Explicit replacement (crazy124): "chrome ki
            # jagah calculator kholo" / "actually calculator
            # kholo instead" supersedes the most recent live
            # task instead of queueing beside it.
            _sup = re.match(
                r".+?\s+ki jagah\s+(.+)$", text.strip(),
                flags=re.IGNORECASE) or re.match(
                r"(?:actually\s+)?(.+?)\s+instead$",
                text.strip(" .!?"), flags=re.IGNORECASE)
            if _sup and self._task_control_targets("cancel"):
                _rest = _sup.group(1).strip()
                _part = self._parse(_rest)
                if _part.intent == "operator_task" and not \
                        _part.needs and not _part.ambiguous:
                    self._bump_control_epoch(session, "cancel")
                    _targets = self._task_control_targets(
                        "cancel")
                    _note = ""
                    if _targets:
                        _tracker = getattr(
                            self.panel, "progress", None)
                        _fn = getattr(_tracker,
                                      "request_cancel", None)
                        _goal = str(_targets[0].get("goal")
                                    or "")[:160]
                        if callable(_fn) and _fn(str(
                                _targets[0].get("id") or "")):
                            _note = (f"Pichla task cancel kiya: "
                                     f"{_goal}\n")
                    _out = self._dispatch(
                        _part, session=session, source=source,
                        original=_rest)
                    if _note:
                        _out = dict(_out)
                        _out["answer"] = _note + _out["answer"]
                    return self._remember(session, text, _out)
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
                    "clarify", parsed, parsed.ambiguous,
                    created=self.clock())
            self._save_pending()
            return self._remember(session, text, self._out(
                parsed.intent, parsed.ambiguous,
                status="clarify", needs=parsed.needs,
                parsed=parsed.to_dict()))
        result = self._dispatch(parsed, session=session,
                                source=source, original=text)
        return self._remember(session, text, result)

    @staticmethod
    def _session_key(session: str) -> str:
        # Truncating session ids collides distinct sessions
        # into one pending confirm; hash overlong ids instead.
        if len(session) <= 200:
            # A literal session named like a hashed key (or
            # like an escaped literal) must not inherit the
            # overlong session's pending confirm.
            if session.startswith("sha256:") or \
                    session.startswith("esc:"):
                return "esc:" + session
            return session
        import hashlib
        return "sha256:" + hashlib.sha256(
            session.encode("utf-8")).hexdigest()

    def pending_view(self, session: str = "chat") -> Optional[dict]:
        if not isinstance(session, str) or not session:
            session = "chat"
        session = self._session_key(session)
        with self._lock:
            pending = self._pending.get(session)
        if pending is None:
            return None
        import math as _math
        _created = getattr(pending, "created", None)
        _now = self.clock()
        _age = round(float(_now) - float(_created), 1) \
            if isinstance(_created, (int, float)) \
            and not isinstance(_created, bool) \
            and abs(_created) <= 4102444800 \
            and isinstance(_now, (int, float)) \
            and abs(_now) <= 4102444800 \
            and _math.isfinite(float(_created)) \
            and _math.isfinite(float(_now)) else None
        if _age is None or _age < 0 or _age > PENDING_TTL_S:
            return None  # expired/corrupt is not pending
        if pending.kind not in ("clarify", "confirm"):
            return None
        from friday.planner._constraints import redacted_bounded
        def _t(v):
            return redacted_bounded(v, 4000)
        _intent = getattr(pending.parsed, "intent", "")
        return {"kind": pending.kind,
                "question": _t(pending.question),
                "summary": _t(pending.summary),
                "intent": redact_secret_shapes(_intent[:4096])[:100]
                if isinstance(_intent, str) else "",
                "age_s": _age}

    def supersede_pending(self, session: str, text: str) -> str:
        """Cancel a pending confirm/clarify because a new
        explicit command arrived through a path that bypasses
        conversation.handle (panel operator/desktop submission).
        Returns the user-visible cancellation note, or "" when
        there is nothing to supersede or the new text is a
        clear yes/no/cancel or a read-only interruption (those
        belong to _resolve_pending / preservation).  Without
        this, the pending confirm stayed alive while operator
        tasks ran around it and then hijacked the next
        conversational command (fix87)."""
        if not isinstance(session, str) or not session:
            session = "chat"
        session = self._session_key(session)
        with self._lock:
            pending = self._pending.get(session)
        if pending is None:
            return ""
        reply = " ".join(str(text or "").strip().split())
        if _CLEAR_YES.fullmatch(reply) or \
                _CLEAR_NO.fullmatch(reply):
            return ""
        parsed = self._parse(text)
        if parsed.intent in ("confirm_yes", "confirm_no",
                             "cancel"):
            return ""
        if parsed.intent in _CONTROL and \
                parsed.slots.get("answer_intent") not in \
                _ACTION_ANSWER:
            return ""  # read-only interruption: preserve
        with self._lock:
            # Only cancel the exact pending we inspected; a
            # newer pending created meanwhile is not ours.
            if self._pending.get(session) is not pending:
                return ""
            self._pending.pop(session, None)
        self._save_pending()
        label = (pending.summary or pending.question or
                 getattr(pending.parsed, "intent", ""))
        return (f"Previous confirm cancelled, kuch nahi kiya: "
                f"{label}{self._run_on_cancel(pending)}\n")

    @staticmethod
    def _reminder_scoped(text) -> bool:
        """True when a reminder head scopes the whole utterance.

        "remind me tomorrow 9am to open chrome and play a
        song" is ONE reminder whose content happens to be
        compound: the time may sit between the head and its
        "to" ("remind me at 9 to...", "kal 9 baje yaad
        dilana ki... aur..."), and a bare trailing "don't
        forget / mat bhoolna" is emphasis on that reminder,
        not a second negated clause.  Splitting either shape
        scheduled the first fragment and queued/answered the
        rest as work for now.

        Scope ends where a genuinely separate clause begins:
        a substantive clause BEFORE the head ("open chrome
        and remind me tomorrow...", "plan a trip, remind
        me...") or a new lane head after a conjunction
        inside it ("...and remember that...", "...aur yaad
        rakho...") still decomposes.  Only timing/filler may
        precede the head.
        """
        _emphasis = (
            r"(?:don'?t forget|do not forget|never forget|"
            r"mat bhoolna|bhoolna mat|mat bhool jana|"
            r"bhool mat jana)")
        _scoped_text = re.sub(
            r"[,;]?\s+(?:and\s+|aur\s+)?(?:please\s+)?"
            + _emphasis + r"\s*[.!]?\s*$", "", text.strip(),
            flags=re.IGNORECASE)
        _head = re.search(
            r"\b(?:remind me|yaad dila\w*|reminder\s+"
            r"(?:lagao|set karo)|set a reminder|"
            + _emphasis + r")\b", _scoped_text,
            flags=re.IGNORECASE)
        if not _head:
            return False
        _prefix = _scoped_text[:_head.start()].lower()
        _timing = {
            "please", "jarvis", "tomorrow", "kal", "parso",
            "today", "aaj", "tonight", "subah", "shaam",
            "raat", "morning", "evening", "night", "at",
            "baje", "vajta", "am", "pm", "every", "daily",
            "roz", "har", "in", "after", "on", "next",
            "this", "agle", "agla", "is", "iss", "monday",
            "tuesday", "wednesday", "thursday", "friday",
            "saturday", "sunday", "somvar", "mangalvar",
            "budhvar", "guruvar", "shukravar", "shanivar",
            "ravivar", "weekday", "weekdays", "weekend",
            "weekends", "seconds", "second", "minutes",
            "minute", "mins", "min", "hours", "hour", "hrs",
            "ghante", "ghanta", "days", "day", "din",
            "weeks", "week", "hafta", "hafte", "baad", "bad",
            "later", "half", "quarter", "noon", "midnight",
            "january", "february", "march", "april", "may",
            "june", "july", "august", "september", "october",
            "november", "december", "jan", "feb", "mar",
            "apr", "jun", "jul", "aug", "sep", "sept",
            "oct", "nov", "dec", "st", "nd", "rd", "th",
        }
        for _word in re.findall(r"[a-z]+|\d+(?::\d+)?",
                                _prefix):
            if _word[0].isdigit():
                continue
            if _word not in _timing:
                return False
        _rest = _scoped_text[_head.end():]
        # A comma/semicolon clause with its own imperative or
        # question head after a bare-noun reminder goal is a
        # separate now-clause, not reminder content:
        # "remind me tomorrow 9 am dawai, play song, and open
        # notes.txt" scheduled the whole sentence as one job
        # and the media/file clauses never ran (crazy33).
        # Content under a "to ..." infinitive or "ki ..."
        # stays scoped, as does a comma noun list.
        _escape = re.search(
            r"(?:[,;]\s*(?:please\s+)?"
            r"(?:and\s+|aur\s+|phir\s+|then\s+|mag\s+|"
            r"nantar\s+)?"
            r"|\s+(?:mag|nantar|phir|then)\s+(?:please\s+)?)"
            r"(?:open|close|play|pause|stop|start|send|call|"
            r"search|google|kholo|khol|chalao|bajao|lagao|"
            r"badhao|band karo|chalu karo|what is|kitna|"
            r"batao|dikhao)\b", _rest, flags=re.IGNORECASE)
        if _escape and not re.search(
                r"\bto\s+\w+|\bki\b",
                _rest[:_escape.start()], flags=re.IGNORECASE):
            return False
        # A new lane head after a conjunction/comma escapes
        # the reminder scope; the decomposition below (and
        # the remind+remember segments) owns those.
        if re.search(
                r"(?:[,;]|\b(?:and|aur|but|lekin|par|pan|"
                r"ani|aani|mag|nantar|phir|then)\b)"
                r"\s*(?:please\s+)?"
                r"(?:remember\b|yaad rakho\b|remind me\b|"
                r"yaad dila\w*\b|forget my\b|"
                r"mera .{0,30}\bbhool jao\b)",
                _rest, flags=re.IGNORECASE):
            return False
        return True

    @staticmethod
    def _memory_scoped(text, whole) -> bool:
        """True when a remember head scopes the whole utterance.

        "remember that my city is not Pune, it is Mumbai" is
        ONE correction: splitting stored the negation as the
        fact and queued "it is Mumbai" as laptop work. Same
        for Hinglish ("mera rang neela nahi, hara hai") and
        compound facts under one head. Scope ends where a
        genuinely separate lane begins after a conjunction:
        a new remember/remind/forget head, or an imperative
        operator verb ("remember X and open chrome"). A
        substantive clause before the head ("forget my
        address but remember my name") still decomposes."""
        if getattr(whole, "intent", "") != "memory_remember":
            return False
        _head = re.search(
            r"\b(?:remember|yaad rakho|yaad rakhna|note kar lo|"
            r"note karo)\b", text, flags=re.IGNORECASE)
        if not _head:
            return False
        _prefix = text[:_head.start()].lower()
        _rest = text[_head.end():]
        # Suffix remember with a bare pronoun ("suppose my
        # city is Paris, remember that") scopes the clause
        # before it; decomposing stored a fact called
        # "that" (crazy77).
        if _rest.strip(" ,.;:").lower() in (
                "", "that", "ki", "this", "it"):
            # A suffix remember does not scope a separate
            # forget/remind/operator clause before it:
            # "mom ne jo kaha woh bhool jao, maine jo kaha
            # woh yaad rakho" is two lanes, not one fact
            # containing the forget clause (suite95).
            if re.search(
                    r"\b(?:bhool\s+jao|forget|visrun\s+ja|"
                    r"remind\s+me|yaad\s+dila\w*)\b",
                    _prefix):
                return False
            return True
        for _word in re.findall(r"[a-z]+", _prefix):
            if _word not in ("please", "jarvis", "correction",
                             "and", "aur"):
                return False
        if re.search(
                r"(?:[,;]|\b(?:and|aur|but|lekin|par|pan|"
                r"ani|aani|phir|then|mag|nantar)\b)"
                r"\s*(?:please\s+)?"
                r"(?:remember\b|yaad rakho\b|remind me\b|"
                r"yaad dila\w*\b|forget\b|bhool jao\b|"
                r"don'?t forget\b|do not forget\b|"
                r"mat bhoolna\b|bhoolna mat\b|"
                r"open\b|close\b|play\b|pause\b|stop\b|"
                r"start\b|send\b|call\b|kholo\b|bajao\b|"
                r"band karo\b|chalu karo\b|lagao\b)",
                _rest, flags=re.IGNORECASE):
            return False
        return True

    # A don't-forget clause is a reminder only with its own
    # time; without one it constrains the main task.
    _TIME_MARKER = (
        r"\b(?:tomorrow|kal|parso|today|aaj|tonight|subah|"
        r"shaam|raat|morning|evening|daily|roz|every|monday|"
        r"tuesday|wednesday|thursday|friday|saturday|sunday|"
        r"baje|baad|later)\b"
        r"|\b[0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)\b"
        r"|\bin\s+[0-9]+\s+(?:minutes?|hours?)\b")

    def _bump_control_epoch(self, session, kind="cancel"):
        with self._lock:
            self._control_epoch[session] = \
                self._control_epoch.get(session, 0) + 1
            self._control_epoch_kind[session] = kind

    @staticmethod
    def _anaphoric_arith(text, prev):
        """Dependent arithmetic clause feeding on the prior
        result: "multiply that by 3", "add 5 to it",
        "usko 3 se guna karo", "double that".  Returns
        (answer, value) or None when the clause is not this
        shape; with prev=None returns ("clarify", None) so
        the referent is never guessed or queued as laptop
        work (crazy112)."""
        low = " ".join(str(text or "").lower().split()).strip(
            " .!?")
        _num = r"([0-9][0-9,]*\.?[0-9]*)"
        _op = _n = None
        m = re.fullmatch(
            r"(multiply|divide|times)\s+(?:that|it|this)"
            r"\s+by\s+" + _num, low) or re.fullmatch(
            r"(?:that|it|this)\s+(times|multiplied by|"
            r"divided by|plus|minus)\s+" + _num, low) or \
            re.fullmatch(
                r"(add|subtract)\s+" + _num
                + r"\s+(?:to|from)\s+(?:that|it|this)", low) or \
            re.fullmatch(
                r"(?:usko|isko|usme|isme|usmein|ismein)"
                r"(?:\s+se)?\s+" + _num
                + r"\s+(?:se\s+)?(guna karo|guna kar do|"
                r"bhaag karo|bhaag kar do|jodo|jod do|"
                r"ghatao|ghata do)", low)
        if m:
            _word, _n = m.group(1), m.group(2)
            if _word[0].isdigit():
                # Hinglish shape captures number before verb.
                _word, _n = _n, _word
            _n = float(_n.replace(",", ""))
            _op = {"multiply": "*", "times": "*",
                   "multiplied by": "*", "divide": "/",
                   "divided by": "/", "add": "+",
                   "plus": "+", "subtract": "-",
                   "minus": "-"}.get(_word)
            if _op is None:
                _op = ("*" if _word.startswith("guna") else
                       "/" if _word.startswith("bhaag") else
                       "+" if _word.startswith("jod") else "-")
        else:
            m = re.fullmatch(
                r"(double|halve|half|square|cube|dugna|aadha)"
                r"\s+(?:that|it|this|karo|kar do)?", low)
            if not m:
                return None
            _word = m.group(1)
            if prev is None:
                return ("clarify", None)
            _val = {"double": prev * 2, "dugna": prev * 2,
                    "halve": prev / 2, "half": prev / 2,
                    "aadha": prev / 2, "square": prev ** 2,
                    "cube": prev ** 3}[_word]
            _shown = f"{_val:,.2f}".rstrip("0").rstrip(".")
            return (f"{_word} of {prev:g} = {_shown}. "
                    "(Deterministic calculation, model guess "
                    "nahi.)", _val)
        if prev is None:
            return ("clarify", None)
        if _op == "/" and _n == 0:
            return ("Zero se bhaag undefined hai.", None)
        _val = {"*": prev * _n, "/": prev / _n,
                "+": prev + _n, "-": prev - _n}[_op]
        _shown = f"{_val:,.2f}".rstrip("0").rstrip(".")
        return (f"{prev:g} {_op} {_n:g} = {_shown}. "
                "(Deterministic calculation, model guess "
                "nahi.)", _val)

    def _dispatch_clauses(self, clauses, parts, session,
                          dependent=None):
        """Dispatch compound clauses independently.

        One clause crashing (executor failure mid-compound)
        must not take the rest down or hide the clauses that
        did run: each clause is isolated, its failure named,
        and the aggregate status never reads as a clean done.
        A cancel/pause that arrived mid-compound (control
        epoch moved) stops the remaining clauses and says so,
        and also cancels/pauses the tasks this compound
        already started, so a superseded clause does not run
        beside its replacement.  A clause joined by a
        sequence connector (then/phir/mag/nantar) is
        dependent: if an earlier clause failed or needs
        clarification, it is skipped honestly instead of
        running on a broken premise, while independent
        clauses still run.  Exact duplicate idempotent
        clauses run once.  Very long compounds are bounded
        with the unrun remainder named, never silently
        dropped (crazy84).
        """
        with self._lock:
            epoch = self._control_epoch.get(session, 0)
        dependent = list(dependent or [False] * len(clauses))
        tracker = getattr(self.panel, "progress", None)
        try:
            _before = {str(t.get("id"))
                       for t in tracker.snapshot()["tasks"]}
        except Exception:
            _before = set()
        outs, statuses = [], []
        seen = set()
        created_goals = []
        blocked = False
        _last_result = None
        _bad = ("failed", "cancelled", "skipped", "no_model",
                "unknown", "refused", "denied", "paused")
        for index, (clause, part) in enumerate(
                zip(clauses, parts)):
            if index >= 32:
                remaining = "; ".join(clauses[index:])
                outs.append(
                    "Bahut zyada clauses the, baaki "
                    f"{len(clauses) - index} clauses nahi "
                    f"chalaye: {remaining}")
                statuses.append("skipped")
                break
            with self._lock:
                interrupted = self._control_epoch.get(
                    session, 0) != epoch
                kind = self._control_epoch_kind.get(
                    session, "cancel")
            if interrupted and index > 0:
                # Hold/kill what this compound already
                # started (matched by goal, created during
                # this dispatch), not unrelated live work.
                _fn = getattr(tracker, "request_pause"
                              if kind == "pause"
                              else "request_cancel", None)
                _held = []
                if callable(_fn) and created_goals:
                    try:
                        _now = tracker.snapshot()["tasks"]
                    except Exception:
                        _now = []
                    for _t in _now:
                        if str(_t.get("id")) in _before:
                            continue
                        _goal = " ".join(str(
                            _t.get("goal") or "").lower()
                            .split())
                        if _goal in created_goals and _fn(
                                str(_t.get("id") or "")):
                            _held.append(str(
                                _t.get("goal") or ""))
                remaining = "; ".join(clauses[index:])
                _note = (
                    "Cancelled/paused beech me, baaki clauses "
                    f"nahi chalaye: {remaining}")
                if _held:
                    _note += ("; shuru hua clause bhi "
                              + ("pause" if kind == "pause"
                                 else "cancel")
                              + " kiya: " + "; ".join(_held))
                outs.append(_note)
                statuses.append("paused" if kind == "pause"
                                else "cancelled")
                break
            if dependent[index] and blocked:
                outs.append(
                    "Pichla clause fail/clarify hua, isliye "
                    f"dependent clause skip kiya: {clause}")
                statuses.append("skipped")
                continue
            _key = " ".join(str(clause).lower().split())
            if (part.intent in ("answer", "schedule_create",
                                "memory_remember", "memory_ask",
                                "status", "schedule_list")
                    or (part.intent == "operator_task"
                        and part.consequential)) \
                    and _key in seen:
                outs.append(
                    f"Duplicate clause dobara nahi chalaya: "
                    f"{clause}")
                statuses.append("done")
                continue
            seen.add(_key)
            _ana = self._anaphoric_arith(clause, _last_result)
            if _ana is not None:
                if _ana[0] == "clarify":
                    outs.append(
                        "Kis number par? Pichla result nahi "
                        f"mila, isliye clause nahi chalaya: "
                        f"{clause}")
                    statuses.append("clarify")
                    blocked = True
                else:
                    outs.append(_ana[0])
                    statuses.append("done")
                    if isinstance(_ana[1], (int, float)):
                        _last_result = float(_ana[1])
                continue
            if part.needs or part.ambiguous:
                self._set_pending(session, Pending(
                    "clarify", part, part.ambiguous,
                    created=self.clock()))
                self._save_pending()
                outs.append(part.ambiguous)
                statuses.append("clarify")
                blocked = True
                continue
            try:
                # A task-control clause controls; it never
                # queues as operator work beside its sibling
                # (crazy124 compound control+work).
                if self._is_task_control_clause(clause):
                    out = self._named_task_control(
                        clause, session)
                    # This compound ordered the control
                    # itself: its epoch bump must not stop
                    # the sibling clauses it was joined to.
                    with self._lock:
                        epoch = self._control_epoch.get(
                            session, 0)
                    if out is None:
                        out = self._out(
                            "cancel",
                            "Task control samjha nahi, kuch "
                            "nahi kiya: " + clause,
                            status="clarify", task_scope=True)
                else:
                    out = self._dispatch(
                        part, session=session, source="multi",
                        original=clause)
            except Exception as exc:  # noqa: BLE001
                outs.append(
                    f"Clause failed ({type(exc).__name__}): "
                    f"{clause}")
                statuses.append("failed")
                blocked = True
                continue
            outs.append(out["answer"])
            _status = out.get("status", "done")
            statuses.append(_status)
            _res = out.get("result")
            if not isinstance(_res, (int, float)):
                _res = part.slots.get("result")
            if isinstance(_res, (int, float)) and \
                    not isinstance(_res, bool):
                _last_result = float(_res)
            if _status in _bad or _status == "clarify":
                blocked = True
            if part.intent == "operator_task" and _status in (
                    "queued", "running", "waiting_approval",
                    "paused"):
                created_goals.append(" ".join(str(
                    part.slots.get("goal") or clause).lower()
                    .split()))
        _failed = [st for st in statuses if st in (
            "failed", "cancelled", "skipped", "no_model",
            "unknown", "refused")]
        _good = any(st in ("done", "queued", "running",
                           "waiting_approval")
                    for st in statuses)
        if "clarify" in statuses and (_failed or "denied"
                                      in statuses):
            # A failure beside a clarify question is partial
            # truth, not a clean clarify (crazy84).
            status = "partial"
        elif "confirm" in statuses and not _failed:
            # A gated clause awaiting haan/nahi is the
            # aggregate state, never "queued" just because a
            # sibling queued first (crazy112).
            status = "confirm"
        elif "clarify" in statuses:
            status = "clarify"
        elif _failed and _good:
            status = "partial"
        elif _failed:
            status = _failed[0]
        else:
            status = next((st for st in statuses
                           if st != "done"), "done")
        return outs, status

    def _parse_clause(self, clause):
        """Parse one compound clause.  A leading only-marker
        (sirf/only/fakt/bas) scopes the clause, it is not
        part of the goal; a bare negation fragment
        ("chrome nahi") is a scoped no-op acknowledgement,
        not an unknown to clarify over (crazy84)."""
        text = re.sub(r"^(?:sirf|only|fakt|bas)\s+", "",
                      clause.strip(), flags=re.IGNORECASE)
        part = self._parse(text)
        if (part.slots.get("answer_intent") ==
                "clarify_unknown" and re.fullmatch(
                    r".+?\s+(?:nahi|naheen|nako|not)"
                    r"|not\s+.+", text.lower())) or (
                # "not incognito" parses as an operator goal;
                # as a compound clause it is a verbless
                # constraint fragment, never a task (crazy112).
                part.intent == "operator_task"
                and re.fullmatch(
                    r"(?:not|no)\s+[a-z][a-z ]{0,30}",
                    text.lower())
                and not re.search(
                    r"\b(?:open|play|close|delete|send|"
                    r"search|karo|kholo|bajao)\b",
                    text.lower())):
            part = Parsed(
                "answer", raw=text, confidence=0.95,
                slots={"answer_intent": "negated_noop",
                       "negated": text})
            part.consequential = False
        return text, part

    def _progress_answer(self, text):
        low = self._control_norm(text)
        _ord = "|".join(self._ORDINAL_WORDS)
        _generic = re.fullmatch(
            r"(?:tasks? ka )?progress"
            r"(?: batao| bata| dikhao| kya hai)?"
            r"|kitna hua|kitna complete hua"
            r"|progress kitna hua", low)
        _named = re.fullmatch(
            rf"({_ord})(?:\s+(?:tasks?|kaam))?\s+kitna"
            r"(?:\s+complete)?\s+hua", low)
        _selector = None
        if not _generic and not _named:
            _m = re.fullmatch(
                r"(.+?)\s+kitna(?:\s+complete)?\s+hua", low)
            if not _m:
                return None
            _selector = _m.group(1)
        targets = self._task_control_targets("cancel")
        ordered = list(reversed(targets))
        if _named:
            _i = self._ORDINAL_WORDS[_named.group(1)]
            if not (-len(ordered) <= _i < len(ordered)):
                return self._out(
                    "status",
                    "Wo ordinal wala live task nahi mila; "
                    "progress kuch nahi hai.",
                    status="clarify", task_scope=True)
            ordered = [ordered[_i]]
        elif _selector:
            _sel = set(re.findall(r"[a-z0-9.]+", _selector))
            _hits = [t for t in ordered if _sel and _sel <=
                     set(re.findall(
                         r"[a-z0-9.]+",
                         str(t.get("goal") or "").lower()))]
            if len(_hits) != 1:
                return None  # not a task question: own lane
            ordered = _hits
        if not ordered:
            return self._out(
                "status",
                "Koi live task nahi hai, progress kuch "
                "nahi hai.", status="idle", task_scope=True)
        lines = []
        for t in ordered:
            _line = (f"{t.get('goal')}: {t.get('state')}")
            _done, _total = t.get("steps_done"), \
                t.get("steps_total")
            if isinstance(_total, int) and _total > 0 and \
                    isinstance(_done, int):
                _line += f" ({_done}/{_total} steps)"
            elif isinstance(t.get("fraction"), (int, float)) \
                    and not isinstance(t.get("fraction"),
                                       bool):
                _line += f" ({t['fraction']:.0%})"
            lines.append(_line)
        return self._out(
            "status", "Progress: " + "; ".join(lines),
            status="done", task_scope=True)

    _ORDINAL_WORDS = {
        "pehla": 0, "pahila": 0, "pehli": 0, "pehle": 0,
        "first": 0, "dusra": 1, "doosra": 1, "dusri": 1,
        "dusre": 1, "second": 1, "teesra": 2, "teesri": 2,
        "teesre": 2, "third": 2, "chautha": 3, "chauthi": 3,
        "fourth": 3, "paanchva": 4, "paanchvi": 4,
        "fifth": 4, "chhatha": 5, "chhathi": 5, "sixth": 5,
        "saatva": 6, "saatvi": 6, "seventh": 6,
        "aathva": 7, "aathvi": 7, "eighth": 7,
        "previous": -2, "pichla": -2, "pichle": -2,
        "pichli": -2, "aakhri": -1, "last": -1,
    }

    @classmethod
    def _control_norm(cls, text):
        """Normalise task-control surface forms (crazy124):
        Devanagari ordinals/kaam/band/radd/thambav and joined
        rokdo/bandh spellings name the same control act as
        their Hinglish forms; without this they queued as
        operator work."""
        low = " ".join(str(text or "").lower().split()).strip(
            " .!?")
        _map = {
            "पहला": "pehla", "पहिले": "pehla",
            "पहिलं": "pehla", "पहली": "pehli",
            "दूसरा": "dusra", "दुसरा": "dusra",
            "दूसरे": "dusre", "दुसरे": "dusre",
            "दुसरं": "dusra", "दुसरी": "dusri",
            "तीसरा": "teesra", "तिसरा": "teesra",
            "तीसरी": "teesri", "चौथा": "chautha",
            "काम": "kaam", "बंद": "band", "रद्द": "radd",
            "थांबव": "thambav", "करो": "karo", "कर": "kar",
            "रुका": "ruka", "हुआ": "hua", "bandh": "band",
            "rokdo": "rok do", "cancelkar": "cancel kar",
        }
        return " ".join(_map.get(tok, tok)
                        for tok in low.split())

    @classmethod
    def _is_task_control_clause(cls, text):
        """Exact task-control clause shape (for compound
        splitting): ordinal/named/all control with the word
        task/kaam/wala, never a named object like a meeting."""
        low = cls._control_norm(text)
        _ord = "|".join(cls._ORDINAL_WORDS)
        _verb = (r"(?:cancel|band|pause|rok|roko|resume|"
                 r"continue|chalu|stop|radd|thambav|skip|"
                 r"retry)")
        return bool(re.fullmatch(
            rf"(?:{_ord})(?:\s+wal[ai])?(?:\s+(?:tasks?|kaam|"
            rf"jobs?))?(?:\s+ko)?(?:\s+bhi)?\s+{_verb}"
            r"(?:\s+(?:karo|kar do|kara|kar|do))?"
            r"(?:\s+please)?"
            rf"|{_verb}(?:\s+(?:karo|kar do))?\s+(?:the\s+)?"
            rf"(?:{_ord})(?:\s+(?:tasks?|kaam|jobs?))?"
            r"(?:\s+please)?"
            r"|(?:dono|both|sabko|sab|all|kill all|"
            r"sab tasks? kill)"
            r"(?:\s+(?:tasks?|kaam|jobs?))?\s+"
            + _verb + r"(?:\s+(?:karo|kar do|kar|do))?"
            r"(?:\s+please)?"
            r"|kill\s+(?:all|sab)\s+(?:tasks?|kaam|jobs?)"
            r"|.+?\s+wal[ai]\s+" + _verb
            + r"(?:\s+(?:karo|kar do|kar|do))?(?:\s+please)?"
            r"|.+?\s+(?:tasks?|kaam|jobs?)(?:\s+ko)?\s+"
            + _verb + r"(?:\s+(?:karo|kar do|kar|do))?"
            r"(?:\s+please)?"
            r"|\d+(?:st|nd|rd|th)?\s+(?:tasks?|kaam)\s+"
            + _verb + r"(?:\s+(?:karo|kar do|kar|do))?"
            r"|(?:tasks?|kaam)\s+(?:number\s+)?\d+\s+"
            + _verb + r"(?:\s+(?:karo|kar do|kar|do))?",
            low))

    def _named_task_control(self, text, session):
        """Exact-clause task control by name or ordinal:
        "play song wala task cancel karo", "cancel the play
        song task", "dusra task cancel karo".  These queued
        as operator work and never controlled anything
        (crazy84).  The word task/kaam is required, so named
        objects ("cancel the meeting") keep their lanes.
        No/ambiguous match clarifies and queues nothing; a
        no-match cancel/pause also bumps the control epoch
        so a compound still dispatching that clause stops
        before queueing it."""
        low = self._control_norm(text)
        _verb = (r"(cancel|band|pause|rok|roko|resume|"
                 r"continue|chalu|stop|radd|thambav)")
        _tail = r"(?:\s+(?:karo|kar do|kara|kar|do))?"
        _ord = "|".join(self._ORDINAL_WORDS)
        # Negated control is a no-op ack, never queued work:
        # "dusra task mat cancel karo" queued itself as a
        # task (crazy124).
        if re.search(r"\b(?:mat|nahi karna|nahin karna|"
                     r"don't|do not)\b", low) and re.search(
                r"\b(?:cancel|pause|rok|roko|band|stop)\b",
                low) and re.search(
                rf"\b(?:tasks?|kaam|{_ord})\b", low) and not \
                re.search(r"\b(?:aur|and|phir|then)\b|,|;",
                          low):
            return self._out(
                "cancel", "Samajh gaya, nahi karunga.",
                status="done", task_scope=True)
        # Skip/retry have no direct mechanism: honest
        # clarify, never queue the control phrase as work.
        if re.fullmatch(
                rf"(?:(?:{_ord})\s+)?(?:tasks?\s+)?"
                r"(?:skip|retry)"
                r"(?:\s+(?:karo|kar do|kar|do))?"
                rf"|(?:skip|retry)\s+(?:the\s+)?(?:{_ord})"
                r"(?:\s+(?:tasks?|kaam))?"
                r"|phir se try karo\s+(?:"
                + _ord + r")(?:\s+(?:tasks?|kaam))?"
                r"|(?:skip|retry)\s+(?:karo|kar do|kar)",
                low):
            return self._out(
                "cancel",
                "Skip/retry ka direct control nahi hai, "
                "isliye kuch nahi kiya. Task cancel ya "
                "resume karna hai to naam/number bolo.",
                status="clarify", task_scope=True)
        # Paused-state selector resume: "paused wala resume
        # karo" / "ruka hua task chalu karo" queued as work.
        if re.fullmatch(
                r"(?:paused|pause)(?:\s+wal[ai])?"
                r"(?:\s+(?:tasks?|kaam))?\s+"
                r"(?:resume|chalu)(?:\s+(?:karo|kar do|kar))?"
                r"|jo pause hai use\s+(?:resume|chalu)"
                r"(?:\s+(?:karo|kar do|kar))?"
                r"|ruka hua(?:\s+(?:tasks?|kaam))?\s+"
                r"(?:resume|chalu)(?:\s+(?:karo|kar do|kar))?",
                low):
            _held = [t for t in
                     self._task_control_targets("resume")
                     if t.get("state") == "paused"
                     or t.get("pause_requested") is True]
            if len(_held) == 1:
                _p = Parsed("resume", raw=text,
                            confidence=0.97)
                _p.slots["task_scope"] = True
                _p.slots["task_id"] = str(
                    _held[0].get("id") or "")
                return self._dispatch(
                    _p, session=session, source="chat",
                    original=text)
            _names = "; ".join(
                str(t.get("goal") or "")[:80]
                for t in _held) or "koi paused task nahi"
            return self._out(
                "resume",
                f"Kaunsa paused task resume karun? {_names}.",
                status="clarify", task_scope=True)
        # "kill all tasks" cancels tasks; it is not the
        # global kill switch and must not generic-clarify.
        if re.fullmatch(
                r"kill\s+(?:all|sab)\s+(?:tasks?|kaam|jobs?)"
                r"|sab\s+(?:tasks?|kaam)\s+kill"
                r"(?:\s+(?:karo|kar do|kar))?", low):
            _p = Parsed("cancel", raw=text, confidence=0.97)
            _p.slots["task_scope"] = True
            _p.slots["scope"] = "all"
            if not self._task_control_targets("cancel"):
                return self._out(
                    "cancel",
                    "No running task to cancel. "
                    "Koi task chal nahi raha.",
                    status="idle", task_scope=True)
            return self._dispatch(
                _p, session=session, source="chat",
                original=text)
        # Multi-ordinal: "pehla aur dusra task cancel karo",
        # "cancel first and second task" control both, in
        # creation order, never clarify/queue.
        _multi_ord = re.fullmatch(
            rf"({_ord})\s+(?:aur|and)\s+({_ord})"
            r"(?:\s+(?:tasks?|kaam|jobs?))?\s+" + _verb
            + _tail + r"(?:\s+please)?", low) or \
            re.fullmatch(
                _verb + rf"(?:\s+(?:karo|kar do))?\s+"
                rf"(?:the\s+)?({_ord})\s+(?:and|aur)\s+"
                rf"(?:the\s+)?({_ord})"
                r"(?:\s+(?:tasks?|kaam|jobs?))?"
                r"(?:\s+please)?", low)
        if _multi_ord:
            _groups = _multi_ord.groups()
            _v = _groups[2] if _groups[2] in (
                "cancel", "band", "pause", "rok", "roko",
                "resume", "continue", "chalu", "stop",
                "radd", "thambav") else _groups[0]
            _ords = [g for g in _groups
                     if g in self._ORDINAL_WORDS]
            _action = {"cancel": "cancel", "band": "cancel",
                       "stop": "cancel", "radd": "cancel",
                       "pause": "pause", "rok": "pause",
                       "roko": "pause", "thambav": "pause",
                       "resume": "resume",
                       "continue": "resume",
                       "chalu": "resume"}[_v]
            _ordered = list(reversed(
                self._task_control_targets(
                    _action, unfiltered=True)))
            _picked = []
            for _o in _ords:
                _i = self._ORDINAL_WORDS[_o]
                if -len(_ordered) <= _i < len(_ordered):
                    _t = _ordered[_i]
                    if _t not in _picked:
                        _picked.append(_t)
            if len(_picked) != len(set(_ords)):
                _names = "; ".join(
                    str(t.get("goal") or "")[:80]
                    for t in _ordered) or "koi live task nahi"
                return self._out(
                    _action,
                    "Wo ordinal wala live task nahi mila, "
                    f"isliye kuch {_action} nahi kiya. "
                    f"Live: {_names}.",
                    status="clarify", task_scope=True)
            _answers = []
            for _t in _picked:
                _p = Parsed(_action, raw=text,
                            confidence=0.97)
                _p.slots["task_scope"] = True
                _p.slots["task_id"] = str(_t.get("id") or "")
                _answers.append(self._dispatch(
                    _p, session=session, source="chat",
                    original=text)["answer"])
            return self._out(
                _action, "; ".join(_answers),
                status="done", task_scope=True)
        # Compound guard: a control clause beside other work
        # is split by _multi_intent; the greedy named
        # selector used to swallow the sibling clause and
        # cancel the wrong task (crazy124).
        if re.search(r"\b(?:aur|and|phir|then)\b|,|;", low):
            _clauses = [c.strip() for c in re.split(
                r"[,;]\s*(?:phir\s+|then\s+)?"
                r"|\s+(?:aur|and|phir|then)\s+", low)
                if c.strip()]
            if len(_clauses) >= 2 and any(
                    self._is_task_control_clause(c)
                    for c in _clauses):
                return None
        # Without the word "task" (crazy112): ordinal/wala/
        # dono/both/sabko selectors are unambiguous task
        # control and queued as operator work before.
        # "band" stays out here: "chrome wala band karo" is
        # closing an app, not cancelling a task.
        _verb2 = (r"(cancel|pause|rok|roko|resume|continue|"
                  r"chalu|stop|radd|thambav)")
        _act = {"cancel": "cancel", "pause": "pause",
                "rok": "pause", "roko": "pause",
                "resume": "resume", "continue": "resume",
                "chalu": "resume", "stop": "cancel",
                "radd": "cancel", "thambav": "pause",
                "band": "cancel"}
        _all = re.fullmatch(
            r"(dono|both|sabko|sab|all)"
            r"(?:\s+(?:tasks?|kaam|jobs?))?\s+" + _verb2
            + _tail + r"(?:\s+please)?", low)
        if _all:
            _action = _act[_all.group(2)]
            _targets = self._task_control_targets(_action)
            if _all.group(1) in ("dono", "both") and \
                    len(_targets) != 2:
                _names = "; ".join(
                    str(t.get("goal") or "")[:80]
                    for t in _targets) or "koi live task nahi"
                return self._out(
                    _action,
                    f"'Dono' bola par live tasks "
                    f"{len(_targets)} hai, isliye kuch "
                    f"{_action} nahi kiya. Live: {_names}.",
                    status="clarify", task_scope=True)
            if not _targets:
                return self._out(
                    _action,
                    f"No running task to {_action}. "
                    "Koi task chal nahi raha.",
                    status="idle", task_scope=True)
            _parsed = Parsed(_action, raw=text,
                             confidence=0.97)
            _parsed.slots["task_scope"] = True
            _parsed.slots["scope"] = "all"
            return self._dispatch(
                _parsed, session=session, source="chat",
                original=text)
        # Ordinal shapes (crazy124): feminine/oblique forms,
        # verb-first ("cancel the second task", "cancel karo
        # dusra task"), numeric ("2nd task", "task number
        # 2"), oblique ko, bhi, firse/dobara chalu resume.
        _resume_phrase = r"(?:firse|dobara)\s+(chalu)"
        m = re.fullmatch(
            rf"({_ord})(?:\s+wal[ai])?"
            r"(?:\s+(?:tasks?|kaam|jobs?))?(?:\s+ko)?"
            r"(?:\s+bhi)?\s+(?:"
            + _verb + r"|" + _resume_phrase + r")"
            + _tail + r"(?:\s+please)?", low) or \
            re.fullmatch(
                _verb + r"(?:\s+(?:karo|kar do))?\s+"
                rf"(?:the\s+)?({_ord})"
                r"(?:\s+(?:tasks?|kaam|jobs?))?"
                r"(?:\s+please)?", low)
        _numeric = None
        if not m:
            _numeric = re.fullmatch(
                r"(\d+)(?:st|nd|rd|th)?\s+"
                r"(?:tasks?|kaam|jobs?)\s+" + _verb
                + _tail + r"(?:\s+please)?", low) or \
                re.fullmatch(
                    r"(?:tasks?|kaam|jobs?)\s+"
                    r"(?:number\s+)?(\d+)\s+" + _verb
                    + _tail + r"(?:\s+please)?", low) or \
                re.fullmatch(
                    _verb + r"(?:\s+(?:karo|kar do))?\s+"
                    r"(?:the\s+)?(?:tasks?|kaam|jobs?)\s+"
                    r"(?:number\s+)?(\d+)(?:\s+please)?",
                    low)
        ordinal = None
        selector = ""
        if m:
            _g = [g for g in m.groups() if g]
            _ow = [g for g in _g
                   if g in self._ORDINAL_WORDS]
            _vw = [g for g in _g if g in _act]
            ordinal = self._ORDINAL_WORDS[_ow[0]]
            verb = _vw[0]
        elif _numeric:
            _g = [g for g in _numeric.groups() if g]
            _num = [g for g in _g if g.isdigit()][0]
            ordinal = int(_num) - 1
            verb = [g for g in _g if g in _act][0]
            if ordinal < 0:
                return None
        else:
            m = re.fullmatch(
                r"(.+?)(?:\s+wal[ai])?\s+(?:tasks?|kaam|jobs?)"
                r"(?:\s+ko)?\s+" + _verb + _tail
                + r"(?:\s+please)?",
                low) or re.fullmatch(
                r"(.+?)\s+wal[ai]\s+" + _verb2 + _tail
                + r"(?:\s+please)?", low) or re.fullmatch(
                _verb + r"(?:\s+(?:karo|kar do))?\s+"
                r"(?:the\s+)?(.+?)\s+"
                r"(?:tasks?|kaam|jobs?)(?:\s+please)?", low)
            if not m:
                return None
            if m.re.pattern.startswith("(.+?)"):
                selector, verb = m.group(1), m.group(2)
            else:
                verb, selector = m.group(1), m.group(2)
            selector = re.sub(r"\s+ko$", "", selector.strip())
            # Filler-only selectors are not names: "rok do
            # jarvis ye kaam" is a plain pause (auxiliary do,
            # vocative jarvis, demonstrative ye), not a task
            # literally named "do jarvis ye" (suite95).
            _sel_toks = [t for t in selector.split()
                         if t not in (
                             "the", "ye", "wo", "woh", "is", "us",
                             "current", "running", "paused",
                             "that", "this", "do", "karo", "kar",
                             "jarvis", "friday", "yaar", "bhai",
                             "wala", "wali", "wale", "please")]
            selector = " ".join(_sel_toks)
            if not selector or selector in (
                    "sab", "all", "dono", "both") or re.search(
                    r"\b(?:cancel|pause|resume|karo)\b",
                    selector):
                return None
        action = _act[verb]
        targets = self._task_control_targets(
            action, unfiltered=True)
        # Ordinals count in creation order (pehla = first
        # queued), not the newest-first control order.
        ordered = list(reversed(targets))
        match = None
        if ordinal is not None:
            if -len(ordered) <= ordinal < len(ordered):
                match = ordered[ordinal]
        else:
            _sel = set(re.findall(r"[a-z0-9.]+", selector))
            _exact, _subset = [], []
            for t in ordered:
                _goal = " ".join(str(t.get("goal") or "")
                                 .lower().split())
                _toks = set(re.findall(r"[a-z0-9.]+", _goal))
                if _goal == selector:
                    _exact.append(t)
                elif _sel and (_sel <= _toks
                               or _toks <= _sel):
                    _subset.append(t)
            _pool = _exact or _subset
            if len(_pool) == 1:
                match = _pool[0]
            elif len(_pool) > 1:
                _names = "; ".join(
                    str(t.get("goal") or "")[:80]
                    for t in _pool)
                return self._out(
                    action,
                    f"Kaunsa task {action} karun? Ek se zyada "
                    f"match hai: {_names}. Poora naam bolo.",
                    status="clarify", task_scope=True)
        if match is None:
            if action in ("cancel", "pause"):
                self._bump_control_epoch(session, action)
            _names = "; ".join(
                str(t.get("goal") or "")[:80]
                for t in ordered) or "koi live task nahi"
            _what = selector or "wo ordinal wala"
            return self._out(
                action,
                f"'{_what}' naam ka live task nahi mila, "
                f"isliye kuch {action} nahi kiya. Live: "
                f"{_names}.",
                status="clarify", task_scope=True)
        parsed = Parsed(action, raw=text, confidence=0.97)
        parsed.slots["task_scope"] = True
        parsed.slots["task_id"] = str(match.get("id") or "")
        return self._dispatch(parsed, session=session,
                              source="chat", original=text)

    def _multi_intent(self, text, session):
        low = text.lower()
        _whole = self._parse(text)
        # Conditional / schedule-then-cancel wholes are one
        # inert clarify (crazy110): splitting dispatched the
        # condition as work and the reminder unconditionally.
        if _whole.intent == "answer" and \
                _whole.slots.get("answer_intent") == \
                "conditional_schedule":
            return None
        # Compound memory clauses already reconstructed with
        # owners/polarity (crazy131): splitting here acked
        # the elided clause as a bare negation and lost it.
        if _whole.intent == "memory_remember" and \
                _whole.slots.get("texts"):
            return None
        # A correction clause scopes its negation tail
        # (crazy131): "nahi nahi, sheher Mumbai hai, Pune
        # nahi" split into negation acks + a queued fragment.
        if _whole.intent == "memory_remember" and \
                _whole.slots.get("correction_of") and not \
                re.search(r"\b(?:kholo|open|play|bajao|"
                          r"chalao|send|bhejo)\b", low):
            return None
        # Reported/quoted clause is inert, never a command:
        # "mom said delete notes.txt, and play song"
        # confirm-gated the reported delete as if ordered,
        # and 'he said "open chrome", and play song' queued
        # the whole sentence (crazy112).  The reported part
        # is acked only; a sibling clause after the boundary
        # still runs.  First-person frames keep their lanes.
        _rep_rest = None
        _m = re.match(
            r"^[\"'“](.+?)[\"'”]\s*"
            r"(?:aisa|ye|yeh)?\s*"
            r"(?:usne|unhone|woh|wo|he|she|[a-z]+)?\s*"
            r"(?:bola|boli|kaha|kahaa|said|told)\b"
            r"[,:;]?\s*(?:and\s+|aur\s+|phir\s+|then\s+)?"
            r"(.*)$", text.strip(), flags=re.IGNORECASE)
        if _m:
            _rep_rest = _m.group(2).strip(" ,;")
        elif re.match(
                r"^[a-z]+(?:\s+[a-z]+)?\s+(?:asked|told)\s+"
                r"(?:me|us)\s+to\s+\S", low):
            _rep_rest = ""
        else:
            _m = re.match(
                r"^(?!i\s|main\s|maine\s|hum\s|we\s)"
                r"([a-z]+(?:\s+[a-z]+)?)\s+"
                r"(?:said|told\s+me|told\s+us|bola|boli|"
                r"kaha|kahaa|ne\s+(?:bola|kaha))\b\s*"
                r"(?:that\s+|ki\s+)?[:,-]?\s*(.+)$",
                text.strip(), flags=re.IGNORECASE)
            if _m and _m.group(1).lower().split()[0] not in (
                    "time", "it", "that", "this", "what",
                    "who", "please", "play", "open", "gaana",
                    "song", "chrome", "search", "remind",
                    "remember", "note", "batao", "dikhao"):
                _tail = _m.group(2).strip()
                if _tail[:1] in ("\"", "'", "“"):
                    _close = re.search(r"[\"'”]", _tail[1:])
                    _after = _tail[_close.end() + 1:] \
                        if _close else ""
                    _rep_rest = re.sub(
                        r"^[,:;]?\s*(?:and\s+|aur\s+|phir\s+|"
                        r"then\s+)?", "", _after.strip(),
                        flags=re.IGNORECASE).strip(" ,;")
                else:
                    _split = re.split(
                        r"[,;]\s*(?:and\s+|aur\s+|phir\s+|"
                        r"then\s+)?", _tail, maxsplit=1,
                        flags=re.IGNORECASE)
                    _rep_rest = _split[1].strip(" ,;") \
                        if len(_split) > 1 else ""
        if _rep_rest is not None:
            _ack = ("Ye kisi aur ki kahi baat samjha, "
                    "isliye wo wala kaam nahi kiya.")
            if not _rep_rest:
                return self._out("answer", _ack, status="done",
                                 multi=True)
            _sub = self._multi_intent(_rep_rest, session)
            if _sub is None:
                _part = self._parse(_rep_rest)
                if _part.needs or _part.ambiguous:
                    self._set_pending(session, Pending(
                        "clarify", _part, _part.ambiguous,
                        created=self.clock()))
                    _sub = self._out(
                        _part.intent, _part.ambiguous,
                        status="clarify", needs=_part.needs)
                else:
                    _sub = self._dispatch(
                        _part, session=session, source="multi",
                        original=_rep_rest)
            _sub = dict(_sub)
            _sub["answer"] = _ack + "\n" + str(
                _sub.get("answer") or "")
            return _sub
        # A whole utterance that already parses as one
        # deterministic calculation is a single problem
        # statement, never a compound command: its aur/par/
        # phir join the givens ("naav dhara ke saath 15 aur
        # khilaf 9 ... dhara ki speed kitni hai", "sadharan
        # byaj 8000 rupaye par 5 percent ..."), and splitting
        # queued/approval-gated the first fragment as laptop
        # work, dropping the calculation entirely.
        if _whole.intent == "answer" and \
                _whole.slots.get("answer_intent") == \
                "arithmetic":
            # Some shapes answer with answer_text only
            # (exam total+average); requiring a numeric
            # result split them on their own aur (suite95).
            return None
        # A whole deterministic ack/feeling/draft is one
        # speech act, not a compound: "samjha nahi phir se
        # batao" split on phir into a negation ack plus a
        # model question, and "draft karo email teacher
        # ko, bhejo mat" lost its explicit no-send wording
        # to a generic negation clause (suite95).
        if _whole.intent == "answer" and \
                _whole.slots.get("answer_intent") in (
                    "ack", "feeling", "health", "draft") and (
                    _whole.slots.get("ack_text")
                    or _whole.slots.get("answer_text")
                    or _whole.slots.get("draft")
                    or _whole.slots.get("no_send")):
            return None
        # Pure control acts likewise: "do minute aur ruko na
        # jarvis please" is one pause (aur = "more", not a
        # second command); splitting queued the fragments
        # and never paused.  A control plus a real action
        # parses whole as operator/schedule, not control.
        if _whole.intent in ("pause", "resume", "kill",
                             "kill_reset"):
            return None
        # A report/intent clause beside a real command is
        # not a planner step: "maine chrome khola tha, song
        # bajao" queued the whole sentence as one goal,
        # re-executing the report (crazy40).  Split only
        # when a clause is a speech-act ack and another is
        # independently actionable.
        if "," in text or ";" in text or re.search(
                r"\s+(?:aur|and|phir|then|lekin|but|mag|"
                r"nantar|ani|aani)\s+",
                text, flags=re.IGNORECASE):
            _sa_clauses = []
            for _c in re.split(
                    r"[,;]\s*(?:phir\s+|then\s+|mag\s+|"
                    r"nantar\s+)?|\.\s+"
                    r"|\s+(?:aur|and|phir|then|but|lekin|mag|"
                    r"nantar|ani|aani)\s+",
                    text, flags=re.IGNORECASE):
                _c = _c.strip(" ,;")
                if len(_c.split()) >= 2:
                    _sa_clauses.append(_c)
            if len(_sa_clauses) >= 2:
                _sa_parts = [self._parse(c)
                             for c in _sa_clauses]
                if any(p.slots.get("speech_act") in (
                        "past_report", "state_report",
                        "future_intent")
                        for p in _sa_parts) and any(
                        p.intent in ("operator_task",
                                     "schedule_create")
                        for p in _sa_parts) and all(
                        p.intent in ("answer", "operator_task",
                                     "schedule_create",
                                     "status", "schedule_list")
                        and not p.needs and not p.ambiguous
                        for p in _sa_parts):
                    outs, _status = self._dispatch_clauses(
                        _sa_clauses, _sa_parts, session)
                    return self._out(
                        "answer", "\n".join(outs),
                        status=_status, multi=True)
        # Compound clauses in distinct lanes dispatch each
        # clause: the whole-text parse picks ONE lane and
        # silently drops the rest ("volume badhao aur batao
        # time kya hai" answered only the time; "gaana pause
        # karo, kal 7am alarm lagao, light band karo"
        # scheduled the whole sentence as one job).  A
        # reminder head scopes what follows as reminder
        # content (time may intervene: "remind me tomorrow
        # 9am to open chrome and play a song"), so it never
        # splits.  An operator whole still splits when a
        # clause belongs to another lane (answer/draft/
        # reminder/negation): the planner cannot answer
        # arithmetic or ack a negation, and swallowing those
        # clauses into one goal dropped them (crazy84).
        # Operator+operator stays one planner goal.  Every
        # clause must independently parse to an actionable
        # lane; a bare fragment ("band karo" = pause) blocks
        # the split rather than guessing its referent.
        # Marathi sequence connectors mag/nantar join the
        # Hinglish set, and semicolon/period separate
        # clauses like commas do.
        if not self._reminder_scoped(text) and not \
                self._memory_scoped(text, _whole):
            _pieces = re.split(
                r"(,\s*(?:phir|then|mag|nantar|फिर|मग|नंतर)\s+"
                r"|[,;]\s*|\.\s+"
                r"|\s+(?:aur|and|phir|then|but|lekin|par|"
                r"pan|ani|aani|mag|nantar|और|फिर|मग|नंतर|"
                r"आणि|पण|लेकिन)\s+)",
                text, flags=re.IGNORECASE)
            _clauses, _dependent, _seps = [], [], []
            for _i in range(0, len(_pieces), 2):
                _c = re.sub(
                    r"^(?:pehle|pahile|first|and|aur|phir|"
                    r"then|but|lekin|mag|nantar|ani|aani|और|"
                    r"फिर|मग|नंतर|आणि|पण|लेकिन)\s+",
                    "", _pieces[_i].strip(" ,;.!?"),
                    flags=re.IGNORECASE)
                if len(_c.split()) >= 2:
                    _sep = _pieces[_i - 1] if _i else ""
                    _clauses.append(_c)
                    _seps.append(_sep)
                    _dependent.append(bool(re.search(
                        r"\b(?:then|phir|mag|nantar)\b"
                        r"|फिर|मग|नंतर",
                        _sep, flags=re.IGNORECASE)))
            if len(_clauses) >= 2:
                _parsed_clauses = [self._parse_clause(c)
                                   for c in _clauses]
                _clauses = [c for c, _ in _parsed_clauses]
                _parts = [p for _, p in _parsed_clauses]
                # Forget/cancel are compound lanes too:
                # "forget my address but remember my name"
                # dropped the forget half entirely (the whole
                # parse kept only the remember), and a
                # create+cancel compound collapsed to cancel.
                _allowed = ("operator_task", "schedule_create",
                            "answer", "memory_remember",
                            "memory_forget", "schedule_cancel",
                            "memory_ask", "status",
                            "schedule_list")
                _kinds = [p.intent for p in _parts]
                def _scoped_schedule(c):
                    _cl = c.lower()
                    if re.search(
                            r"\b(?:alarm|reminder|remind|"
                            r"yaad dila\w*)\b", _cl):
                        return True
                    # Don't-forget counts only with its own
                    # time ("draft it, don't forget to
                    # attach it" is one constrained task).
                    return bool(re.search(
                        r"\b(?:don'?t forget|do not forget|"
                        r"never forget|mat bhoolna|"
                        r"bhoolna mat)\b", _cl)
                        and re.search(self._TIME_MARKER, _cl))
                _schedule_scoped = all(
                    _scoped_schedule(c)
                    for c, p in zip(_clauses, _parts)
                    if p.intent == "schedule_create")
                # A bare reporting clause ("analyse sales.csv
                # and tell total revenue", "read report.pdf
                # and show the summary") asks for the sibling
                # answer's result, not a second laptop task:
                # splitting queued it as operator work beside
                # the already-computed answer.  It carries no
                # recipient ("tell mom ..."), file or app of
                # its own, and the whole utterance already
                # parses as the answer that produces it.
                _dependent_report = (
                    _whole.intent == "answer"
                    and "answer" in _kinds
                    and any(
                        p.intent == "operator_task" and re.match(
                            r"(?:tell|show|give|state|report)"
                            r"\s+(?:me\s+|us\s+)?(?:the\s+)?"
                            r"(?:total|sum|average|avg|median|"
                            r"count|results?|summary|findings|"
                            r"revenue|sales|amount|figures?|"
                            r"numbers?|details?|breakdown|"
                            r"status)\b[\w ]*$",
                            c.strip().lower())
                        for c, p in zip(_clauses, _parts)))
                # Same-lane answer/schedule compounds also
                # split: "what is 2+2 and what is 3+3"
                # computed only the first and reported done.
                _same_lane = (
                    all(k == "answer" for k in _kinds)
                    or all(k == "schedule_create"
                           for k in _kinds))
                # A negation the whole parse already bound as
                # a constraint slot on the single operator
                # goal is part of that task's binding, not a
                # separate ack clause (crazy94): splitting
                # "chrome kholo lekin incognito mat kholo"
                # dispatched the bare goal, which deduped
                # against a seeded plain "chrome kholo" card
                # and silently dropped the constraint
                # (crazy81 binding).  Operator+negation alone
                # stays one constrained task; beside other
                # clauses the negation folds into the
                # operator clause's constraints and the rest
                # still dispatch.  A negation beside a whole
                # goal that swallowed other clauses ("play
                # song, chrome mat kholo, and what is 2+2")
                # does not match the operator clause goal,
                # so that compound still splits (crazy84).
                _op_idx = [i for i, p in enumerate(_parts)
                           if p.intent == "operator_task"]
                _neg_idx = [i for i, p in enumerate(_parts)
                            if p.intent == "answer"
                            and p.slots.get("answer_intent")
                            == "negated_noop"]
                # Generalized (crazy112): beside a second
                # operator clause the whole goal swallows it
                # ("chrome kholo lekin incognito mat kholo,
                # gaana bajao"), so goal equality failed and
                # the constraint was acked away.  A negation
                # the whole parse bound as a constraint, or
                # a verbless fragment ("not loud"), folds
                # into the nearest preceding operator clause
                # only; a full negated action beside other
                # clauses stays its own ack (crazy84).
                _whole_cons = [
                    " ".join(str(c).lower().split())
                    for c in (_whole.slots.get("constraints")
                              or [])] \
                    if _whole.intent == "operator_task" else []
                _folded = set()
                for _i in _neg_idx:
                    _prev_ops = [j for j in _op_idx if j < _i]
                    if not _prev_ops:
                        # Negation-first constraint
                        # ("incognito mat kholo, chrome
                        # kholo") binds the following clause.
                        _next_ops = [j for j in _op_idx
                                     if j > _i]
                        if not _next_ops:
                            continue
                        _prev_ops = [_next_ops[0]]
                    _cl = " ".join(
                        _clauses[_i].lower().split())
                    # "not loud" is a constraint fragment;
                    # "chrome nahi" is an independent no.
                    _fragment = bool(re.match(
                        r"(?:not|no)\s+", _cl)) and not \
                        re.search(
                            r"\b(?:karo|kholo|bajao|chalao|"
                            r"band|open|play|close|delete|"
                            r"send|bhejo|lagao|hatao|search|"
                            r"likho|padho|dikhao)\b", _cl)
                    # A bound negation folds only after a
                    # contrastive connector: "play song,
                    # chrome mat kholo, and..." is an
                    # independent negated clause (crazy84),
                    # "chrome kholo lekin incognito mat
                    # kholo, gaana bajao" is a constraint.
                    _verbs = set(re.findall(
                        r"\b(?:karo|kholo|bajao|chalao|band|"
                        r"open|play|close|delete|send|bhejo|"
                        r"lagao|hatao|search|likho|padho|"
                        r"dikhao)\b", _cl))
                    _prev_toks = set(re.findall(
                        r"[a-z]+",
                        _clauses[_prev_ops[-1]].lower()))
                    _bound = any(
                        c and (c in _cl or _cl in c)
                        for c in _whole_cons) and bool(
                        re.search(
                            r"\b(?:lekin|but|par|pan)\b"
                            r"|लेकिन|पण",
                            _seps[_i] if _i < len(_seps)
                            else "", flags=re.IGNORECASE)
                        or _verbs & _prev_toks
                        or len(_clauses) == 1 + len(_neg_idx))
                    if not (_fragment or _bound):
                        continue
                    _op = _parts[_prev_ops[-1]]
                    _op.slots = dict(_op.slots)
                    _cons = list(
                        _op.slots.get("constraints") or [])
                    if _clauses[_i] not in _cons:
                        _cons.append(_clauses[_i])
                    _op.slots["constraints"] = _cons
                    _folded.add(_i)
                if _folded:
                    if len(_clauses) == 1 + len(_folded) \
                            and _whole_cons \
                            and len(_op_idx) == 1 \
                            and self._goal_norm(
                                _whole.slots.get("goal")) \
                            == self._goal_norm(
                                _parts[_op_idx[0]]
                                .slots.get("goal")):
                        return None
                    _keep = [i for i in range(len(_clauses))
                             if i not in _folded]
                    _clauses = [_clauses[i] for i in _keep]
                    _parts = [_parts[i] for i in _keep]
                    _dependent = [_dependent[i]
                                  for i in _keep]
                    _kinds = [p.intent for p in _parts]
                    _same_lane = (
                        all(k == "answer" for k in _kinds)
                        or all(k == "schedule_create"
                               for k in _kinds))
                    if len(_clauses) == 1:
                        outs, _status = \
                            self._dispatch_clauses(
                                _clauses, _parts, session,
                                dependent=_dependent)
                        return self._out(
                            "answer", "\n".join(outs),
                            status=_status, multi=True)
                # A consequential operator clause beside
                # plain operator clauses gates alone
                # (crazy112): "pay 500 and open chrome"
                # confirmed/declined as one goal, holding
                # the innocent clause hostage, and two
                # deletes shared one approval.  An anaphoric
                # clause ("send the result to mom") depends
                # on its sibling's outcome and stays one
                # planner goal.
                _gate_split = (
                    all(k == "operator_task" for k in _kinds)
                    and any(p.consequential for p in _parts)
                    and not any(re.search(
                        r"\b(?:that|it|result|usko|isko|"
                        r"wahi|uska|iski)\b", c.lower())
                        for c in _clauses))
                # A demonstrative noun-phrase fragment is
                # not a clause: "is post par comment likho"
                # split on locative par into a model-lane
                # fragment plus the gated comment (suite95).
                _fragment_answer = any(
                    p.intent == "answer"
                    and p.slots.get("answer_intent") in (
                        "question", "clarify_unknown", None)
                    and len(c.split()) <= 3
                    and not re.search(
                        r"\?|\b(?:kya|kitna|kitni|kitne|kaun|"
                        r"kab|kyun|kaise|batao|bata|what|when|"
                        r"where|why|how|who|which)\b",
                        c.lower())
                    for c, p in zip(_clauses, _parts))
                # Task-control clause beside work splits:
                # whole-text parse queued the control phrase
                # as one operator goal (crazy124).
                _control_split = any(
                    self._is_task_control_clause(c)
                    for c in _clauses)
                if _control_split:
                    _allowed = _allowed + (
                        "cancel", "pause", "resume")
                if not _dependent_report \
                        and not _fragment_answer \
                        and all(k in _allowed for k in _kinds) \
                        and (len(set(_kinds)) >= 2
                             or _same_lane or _gate_split
                             or _control_split
                             or (_folded
                                 and len(_clauses) >= 2)) \
                        and _schedule_scoped \
                        and all(p.confidence >= 0.8
                                for p in _parts) \
                        and all(
                            p.slots.get("answer_intent")
                            != "clarify_unknown"
                            for p in _parts):
                    outs, _status = self._dispatch_clauses(
                        _clauses, _parts, session,
                        dependent=_dependent)
                    return self._out(
                        "answer", "\n".join(outs),
                        status=_status, multi=True)
        if _whole.intent == "schedule_create" and \
                _whole.slots.get("when") and not re.search(
                    r"\b(?:remember|yaad rakho)\b", low):
            return None
        # Remind + remember with no other main clause, either
        # order: split at the clause boundary and dispatch
        # BOTH.  The generic decomposition below required a
        # substantive main clause, so "remind me in 75 seconds
        # to drink water, and remember that my code word is X"
        # parsed whole as memory_remember and the reminder job
        # was silently never created.
        _segments = [s.strip(" ,;") for s in re.split(
            r",?\s+(?:and|aur|ani|aani|mag|nantar|phir|then)"
            r"\s+(?=(?:remind me|remember|"
            r"yaad rakho|yaad dila)\b)|[,;]\s+(?=(?:remind me|"
            r"remember|yaad rakho|yaad dila)\b)",
            text, flags=re.IGNORECASE) if s and s.strip(" ,;")]
        if len(_segments) >= 2:
            _parsed_segments = [self._parse(s)
                                for s in _segments]
            _kinds = [p.intent for p in _parsed_segments]
            if all(k in ("schedule_create", "memory_remember")
                   for k in _kinds) and len(set(_kinds)) >= 1 \
                    and any(k == "schedule_create"
                            for k in _kinds) \
                    and any(k == "memory_remember"
                            for k in _kinds):
                outs, _status = self._dispatch_clauses(
                    _segments, _parsed_segments, session)
                return self._out(
                    "answer", "\n".join(outs),
                    status=_status, multi=True)
        # Generic decomposition: embedded remind/remember clauses
        # plus a substantive main clause (plan+remind+remember, C6).
        _remind = re.search(
            r"\b(remind me|yaad dilana|yaad dila dena|"
            r"reminder lagao)\b[^.!?,]*", text, re.IGNORECASE)
        if not _remind:
            # A don't-forget clause with its own time is an
            # embedded reminder beside the main clause
            # ("open chrome, don't forget to call mom
            # tomorrow 9am" queued only the chrome).  Without
            # a time it is a scope constraint on the main
            # task ("draft it, don't forget to attach it"),
            # not a reminder, so it never decomposes here.
            _df = re.search(
                r"\b(?:don'?t forget|do not forget|"
                r"never forget|mat bhoolna|bhoolna mat|"
                r"mat bhool jana|bhool mat jana)\b[^.!?,]*",
                text, re.IGNORECASE)
            if _df and re.search(self._TIME_MARKER,
                                 _df.group(0),
                                 re.IGNORECASE):
                _remind = _df
        _remember = re.search(
            r"\b(yaad rakho|remember that|remember)\b[^.!?]*",
            text, re.IGNORECASE)
        # Bare trailing "yaad rakho" is a suffix remember of
        # the whole fact statement, not a second clause
        # (round46: "mera pet dog ka naam rocky hai yaad
        # rakho" stored the fact AND appended clarify).
        if _remember and not _remind and _remember.group(0) \
                .strip(" ,").lower() in (
                    "yaad rakho", "remember", "remember that") \
                and _remember.end() >= len(text.strip()) - 1:
            return None
        if _remind or _remember:
            main = text
            parts = []
            for m in sorted([m for m in (_remind, _remember) if m],
                            key=lambda m: m.start(), reverse=True):
                parts.append(m.group(0).strip(" ,"))
                main = main[:m.start()] + " " + main[m.end():]
            main = re.sub(
                r"\b(and|aur|ani|aani|mag|nantar|phir|then)"
                r"\s*$", "",
                re.sub(r"\s+", " ", main).strip(" ,;"))
            main_words = [w for w in re.findall(r"[a-z]+", main.lower())
                          if w not in ("and", "aur", "please")]
            from friday.conversation.parser import (
                _ANSWER_VERB, _EXECUTE_VERB)
            _main_parsed = self._parse(main)
            _main_ok = bool(_ANSWER_VERB.search(main)
                            or _EXECUTE_VERB.search(main)
                            or len(main_words) >= 6
                            # A main clause that independently
                            # parses to an actionable lane is
                            # substantive even when its verb is
                            # outside the lists above ("gaana
                            # bajao aur mat bhoolna kal...").
                            or _main_parsed.intent in (
                                "operator_task", "schedule_create",
                                "memory_remember", "status",
                                "schedule_list")
                            or (_main_parsed.intent == "answer"
                                and "result" in _main_parsed.slots))
            if (len(main_words) >= 3 or (
                    len(main_words) >= 2
                    and _main_ok)) \
                    and parts and _main_ok \
                    and not main.lower().startswith(("to ", "at ")) :
                _clauses3 = [main] + list(reversed(parts))
                outs, _status = self._dispatch_clauses(
                    _clauses3,
                    [self._parse(c) for c in _clauses3],
                    session)
                return self._out(
                    "answer", "\n".join(outs),
                    status=_status, multi=True)
        # remember + remind
        m = re.split(r"\s+(?:aur|and|ani|aani|mag|nantar|phir)"
                     r"\s+(?=(?:remind|reminder|"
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
                re.search(r"\b(aur|and|bhi|ani|mag)\b", low):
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
            return f" {note[:500]}" if isinstance(note, str) \
                and note else ""
        except Exception as exc:
            return (f" Cleanup could not finish "
                    f"({type(exc).__name__}); check the draft.")

    def _claim_pending(self, session, pending) -> bool:
        """Atomically take ownership of ``pending`` for resolution.

        handle() snapshots the pending entry, then parses outside
        the lock: two concurrent replies (duplicate "haan", or a
        cancel racing a confirm) both hold the same object. Only
        the resolver that actually removes that exact object may
        act on it; the loser must neither execute the confirm
        action, run its on_cancel cleanup, nor pop a newer
        pending entry that replaced it meanwhile."""
        with self._lock:
            if self._pending.get(session) is not pending:
                return False
            del self._pending[session]
            return True

    def _stale_pending_out(self, pending):
        return self._out(
            pending.parsed.intent,
            "Nothing pending to confirm. Koi command bolo.",
            status="idle")

    # -- selector clarify (one mechanism, every lane) -------------
    # A multi-match clarify must be answerable: the listed
    # options ride in the pending parse (persisted with it), and
    # the reply -- bare number, ordinal word (English/Hinglish),
    # exact/partial name, "nahi dusra wala" correction -- picks
    # from exactly that list, never from a wider live list whose
    # order may differ.  Edit/cancel/approval/forget/task-control
    # all ask through here so no lane is a dead end again.
    _ORDINALS = {
        "first": 0, "second": 1, "third": 2, "fourth": 3,
        "fifth": 4, "sixth": 5, "seventh": 6, "eighth": 7,
        "ninth": 8, "tenth": 9,
        "pehla": 0, "pehle": 0, "pehli": 0, "pahla": 0,
        "dusra": 1, "dusri": 1, "doosra": 1, "doosri": 1,
        "teesra": 2, "teesri": 2, "tisra": 2,
        "chautha": 3, "chauthi": 3, "choutha": 3,
        "paanchwa": 4, "panchwa": 4, "paanchvi": 4,
        "paanchva": 4, "panchva": 4,
        "chhatha": 5, "chhathi": 5, "chhatwa": 5,
        "saatwa": 6, "saatvi": 6, "aathwa": 7, "aathvi": 7,
        "nauwa": 8, "nauvi": 8, "daswa": 9, "dasvi": 9,
    }

    @staticmethod
    def _safe_goal(job) -> str:
        """Goal text safe to echo: a legacy/corrupt row can
        carry a secret the create path would have refused;
        list/count/next/cancel answers must never repeat it
        (crazy110)."""
        return redact_secret_shapes(str(
            getattr(job, "goal", "") or ""))

    @classmethod
    def _ordinal_job(cls, selector, jobs):
        """Exact ordinal selector (crazy110): "dusra wala
        reminder cancel karo" clarified with the whole list
        instead of picking the second job in listed order
        (next_run order, as schedule_list numbers them).
        Returns (job_or_None, is_ordinal)."""
        toks = [t for t in re.split(
            r"\s+", str(selector or "").strip().lower())
            if t and t not in ("wala", "wali", "wale", "sabse")]
        if len(toks) != 1:
            return None, False
        if toks[0] in ("last", "aakhri", "akhri"):
            return (jobs[-1] if jobs else None), True
        idx = cls._ORDINALS.get(toks[0])
        if idx is None:
            return None, False
        return (jobs[idx] if idx < len(jobs) else None), True

    def _selector_clarify(self, session, parsed, prefix,
                          options, **extra):
        """Ask which one, storing the options for the reply.

        ``options`` is a list of (id, label) pairs in listed
        order.  Returns the clarify outcome dict."""
        opts = [{"id": str(oid),
                 "label": redact_secret_shapes(str(label))}
                for oid, label in options]
        parsed.needs = ["selector"]
        parsed.slots["selector_options"] = opts
        parsed.slots["selector_prefix"] = prefix
        parsed.ambiguous = (
            prefix + " " + "; ".join(
                f"{i + 1}. "
                f"{redact_secret_shapes(o['label'])}"
                for i, o in enumerate(opts))
            + ". Number ya naam bolo.")
        with self._lock:
            self._pending[session] = Pending(
                "clarify", parsed, parsed.ambiguous,
                created=self.clock())
        self._save_pending()
        return self._out(parsed.intent, parsed.ambiguous,
                         status="clarify", needs=["selector"],
                         **extra)

    @classmethod
    def _selector_answer(cls, options, text):
        """Resolve a reply against the listed options.

        Returns ("one", index), ("all", None),
        ("narrow", [indices]), ("reask", None) for a clear
        selector attempt that picks nothing, or None when the
        text is not a selector answer at all (a new command:
        the caller supersedes the pending clarify)."""
        labels = [str(o.get("label", "")).lower()
                  for o in options]
        raw = " ".join(str(text or "").lower().strip()
                       .strip(".!?").split())
        if not raw or not labels:
            return None
        # Exact label first, before filler stripping can eat
        # a word that is part of the name itself.
        exact = [i for i, lab in enumerate(labels)
                 if raw == lab]
        if len(exact) == 1:
            return ("one", exact[0])
        if len(exact) > 1:
            return ("narrow", exact)
        tokens = [t.strip(",.!?") for t in raw.split()]
        # Correction/filler shapes: "nahi dusra wala",
        # "beta wala please", "arre pehla".
        while tokens and tokens[0] in (
                "nahi", "nahin", "no", "not", "arre", "arey"):
            tokens = tokens[1:]
        tokens = [t for t in tokens if t not in (
            "wala", "wali", "wale", "please", "jarvis")]
        while tokens and tokens[-1] in (
                "karo", "kar", "do", "hai"):
            tokens = tokens[:-1]
        if not tokens:
            return None
        if len(tokens) == 1 and tokens[0] in (
                "all", "dono", "both", "sab", "saare",
                "sare", "everything", "sabhi"):
            return ("all", None)
        # Ordinal: bare number, "number 2" / "2 number",
        # ordinal word, optionally confirmed by name words
        # that must belong to that same option.
        core = list(tokens)
        if len(core) == 2 and core[0] in (
                "number", "option", "no", "#"):
            core = core[1:]
        elif len(core) == 2 and core[1] in (
                "number", "option", "wala"):
            core = core[:1]
        head = core[0].lstrip("#")
        idx = None
        m = re.fullmatch(r"(\d+)(?:st|nd|rd|th)?", head)
        if m:
            idx = int(m.group(1)) - 1
        elif head in cls._ORDINALS:
            idx = cls._ORDINALS[head]
        elif head in ("last", "aakhri", "akhri", "aakhiri"):
            idx = len(labels) - 1
        if idx is not None:
            if not 0 <= idx < len(labels):
                return ("reask", None)
            rest = core[1:]
            if rest and not all(
                    t in labels[idx] for t in rest):
                return ("reask", None)
            return ("one", idx)
        # Name: every answer word must appear in the label.
        # That strictness is what keeps an unrelated command
        # ("open chrome", "remind me ... stretch") from being
        # swallowed as a pick: its words are not all in any
        # one label, so it supersedes instead.
        if not any(len(t) >= 3 for t in tokens):
            return None
        cands = [i for i, lab in enumerate(labels)
                 if all(t in lab for t in tokens)]
        if len(cands) == 1:
            return ("one", cands[0])
        if len(cands) > 1:
            if len(cands) < len(labels):
                return ("narrow", cands)
            return ("reask", None)
        return None

    def _set_pending(self, session, pending) -> bool:
        """Install ``pending`` or queue it behind the active
        one.  Returns True when queued.  A compound's second
        gated/clarify clause must never overwrite the first:
        approval for one clause is not approval for another,
        and neither may be silently dropped (crazy112)."""
        _overflow = False
        with self._lock:
            if session in self._pending:
                queue = self._pending_queue.setdefault(
                    session, [])
                if len(queue) < 16:
                    queue.append(pending)
                else:
                    _overflow = True
            else:
                self._pending[session] = pending
                return False
        if _overflow:
            # Bounded: an over-long compound's excess
            # confirm is cancelled, never executed.
            self._run_on_cancel(pending)
        return True

    def _resolve_pending(self, session, pending, text, parsed):
        out = self._resolve_pending_inner(
            session, pending, text, parsed)
        if not isinstance(out, dict):
            return out
        with self._lock:
            _active = self._pending.get(session)
            _queue = self._pending_queue.get(session) or []
        if _active is not None or not _queue:
            return out
        if out.get("pending_cancelled"):
            # A new command superseded the compound: its
            # queued confirms die with it, named, never
            # resurfaced to hijack the next reply.
            with self._lock:
                _dropped = self._pending_queue.pop(session, [])
            _names = []
            for _p in _dropped:
                self._run_on_cancel(_p)
                _names.append(str(
                    getattr(_p, "summary", "")
                    or getattr(_p, "question", ""))[:120])
            if _names:
                out = dict(out)
                out["answer"] = str(out.get("answer") or "") + (
                    "\nQueued confirm bhi cancel kiya, kuch "
                    "nahi kiya: " + "; ".join(_names))
            return out
        with self._lock:
            _queue = self._pending_queue.get(session) or []
            if not _queue or session in self._pending:
                return out
            _next = _queue.pop(0)
            if not _queue:
                self._pending_queue.pop(session, None)
            _next.created = self.clock()
            self._pending[session] = _next
        self._save_pending()
        _prompt = (
            f"Confirm karo: {_next.summary} Haan ya nahi?"
            if _next.kind == "confirm" else _next.question)
        out = dict(out)
        out["answer"] = (str(out.get("answer") or "")
                         + "\n" + _prompt)
        out["status"] = ("confirm" if _next.kind == "confirm"
                         else "clarify")
        return out

    def _resolve_pending_inner(self, session, pending, text,
                               parsed):
        with self._lock:
            _current = self._pending.get(session)
        if _current is not pending:
            # Already resolved/replaced by a concurrent reply:
            # this stale snapshot owns nothing anymore.
            return self._stale_pending_out(pending)
        # A polite decline cancels a pending confirm AND a
        # pending clarify: "chhodo" during an AM/PM clarify
        # fell into the model lane, and "koi baat nahi" /
        # "nahi chahiye" left a delete confirm alive for a
        # later "haan" to execute (crazy40).
        if parsed.intent in ("cancel", "confirm_no") or \
                _CLEAR_NO.fullmatch(
                    " ".join(str(text or "").strip().split())):
            if not self._claim_pending(session, pending):
                return self._stale_pending_out(pending)
            return self._out(
                pending.parsed.intent,
                "Cancelled. Kuch nahi kiya."
                + self._run_on_cancel(pending),
                status="cancelled")
        if parsed.intent == "cancel":
            if not self._claim_pending(session, pending):
                return self._stale_pending_out(pending)
            return self._out(
                pending.parsed.intent,
                "Cancelled." + self._run_on_cancel(pending),
                status="cancelled")
        if pending.kind == "confirm":
            _reply = " ".join(str(text or "").strip().split())
            if _CLEAR_NO.fullmatch(_reply):
                if not self._claim_pending(session, pending):
                    return self._stale_pending_out(pending)
                return self._out(
                    pending.parsed.intent,
                    "Cancelled. Kuch nahi kiya."
                    + self._run_on_cancel(pending),
                    status="cancelled")
            if parsed.intent == "confirm_yes" or \
                    _CLEAR_YES.fullmatch(_reply):
                if not self._claim_pending(session, pending):
                    return self._stale_pending_out(pending)
                if self._killed() and pending.parsed.intent not in (
                        "kill_reset",):
                    return self._out(
                        pending.parsed.intent,
                        "Kill switch tripped meanwhile; not done.",
                        status="killed")
                if not callable(getattr(pending, "action", None)):
                    return self._out(
                        pending.parsed.intent,
                        "Confirm ka action missing hai; kuch nahi "
                        "kiya.", status="error")
                _result = pending.action()
                if not isinstance(_result, dict):
                    return self._out(
                        pending.parsed.intent,
                        "Action ka outcome unknown hai.",
                        status="unknown")
                return _result
            # Read-only interruption answers, confirm stays pending
            # (never silently dropped, A-Medium).  An explicit
            # new instruction in answer clothing (negated_noop,
            # research, draft) is not read-only: it supersedes
            # below instead of leaving the confirm alive.
            if parsed.intent in _CONTROL and parsed.intent not in (
                    "confirm_yes", "confirm_no", "cancel") and \
                    parsed.slots.get("answer_intent") not in \
                    _ACTION_ANSWER:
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
            # confirm explicitly (never swallowed/re-printed,
            # A7/C12).  An action intent supersedes at any
            # confidence: a low-confidence command is still a
            # command the user just gave, and re-asking the old
            # confirm silently dropped it (fix87).
            if parsed.confidence >= 0.75 or parsed.needs or \
                    parsed.intent not in _CONTROL or \
                    parsed.slots.get("answer_intent") in \
                    _ACTION_ANSWER:
                if not self._claim_pending(session, pending):
                    return self._stale_pending_out(pending)
                note = (f"Previous confirm cancelled, kuch nahi "
                        f"kiya: {pending.summary}"
                        f"{self._run_on_cancel(pending)}\n")
                if parsed.needs or parsed.ambiguous:
                    with self._lock:
                        self._pending[session] = Pending(
                            "clarify", parsed, parsed.ambiguous,
                            created=self.clock())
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
        if pending.kind != "clarify":
            if not self._claim_pending(session, pending):
                return self._stale_pending_out(pending)
            return self._out(
                pending.parsed.intent,
                "Pending state corrupt tha; kuch nahi kiya."
                + self._run_on_cancel(pending),
                status="error")
        # An explicit selector answer to a pending selector
        # clarify outranks generic interruption lanes: bare
        # "dusra" parses as a high-confidence live-followup
        # question, so it answered from the model lane and
        # never resumed the clarify (suite95).  Unrelated
        # commands still supersede: _selector_answer returns
        # None for them.
        _sel_options = pending.parsed.slots.get(
            "selector_options") or []
        _selector_reply = bool(
            _sel_options and (
                "selector" in pending.parsed.needs
                or "approval" in pending.parsed.needs)
            and self._selector_answer(
                _sel_options, text) is not None)
        # A complete new schedule command supersedes a pending
        # clarify; its time must never merge into the old goal
        # ("kal doctor... yaad dilana" + "har roz raat 10 baje
        # sone ka reminder lagao" scheduled the doctor visit
        # daily, round29).
        if not _selector_reply and \
                parsed.intent == "schedule_create" and \
                not parsed.needs and \
                parsed.slots.get("when", {}).get("kind") in (
                    "once", "daily", "weekly", "interval",
                    "monthly", "yearly"):
            if not self._claim_pending(session, pending):
                return self._stale_pending_out(pending)
            result = dict(self._dispatch(
                parsed, session=session, source="interruption",
                original=text))
            result["pending_cancelled"] = True
            return result
        # Read-only control intents interrupt clarify before
        # any merge attempt: parse_when("mera schedule aaj ka
        # batao") is ambiguous and used to swallow the list
        # request into the pending question (round29).
        if not _selector_reply and \
                parsed.intent in _CONTROL and \
                parsed.intent not in (
                    "confirm_yes", "confirm_no", "cancel") and \
                parsed.confidence >= 0.85:
            result = dict(self._dispatch(
                parsed, session=session, source="interruption",
                original=text))
            result["answer"] += (
                f"\n(Still pending: {pending.question})")
            result["pending_preserved"] = True
            return result
        # A high-confidence answer/smalltalk interrupts clarify
        # and preserves it; it is never merged as the referent
        # ("shukriya dost" became goal "a shukriya dost").
        if not _selector_reply and \
                parsed.intent == "answer" and \
                parsed.confidence >= 0.85:
            result = dict(self._dispatch(
                parsed, session=session, source="interruption",
                original=text))
            result["answer"] += (
                f"\n(Still pending: {pending.question})")
            result["pending_preserved"] = True
            return result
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
                if not self._claim_pending(session, pending):
                    return self._stale_pending_out(pending)
                if parsed.needs or parsed.ambiguous:
                    with self._lock:
                        self._pending[session] = Pending(
                            "clarify", parsed, parsed.ambiguous,
                            created=self.clock())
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
        if not self._claim_pending(session, pending):
            return self._stale_pending_out(pending)
        if merged.needs or merged.ambiguous:
            with self._lock:
                self._pending[session] = Pending(
                    "clarify", merged, merged.ambiguous,
                    created=self.clock())
            return self._out(merged.intent, merged.ambiguous,
                             status="clarify", needs=merged.needs)
        return self._dispatch(merged, session=session,
                              source="clarification", original=text)

    def _merge_clarification(self, pending, text):
        low = text.lower().strip()
        slots = dict(pending.slots)
        needs = list(pending.needs)
        _sel_need = "selector" if "selector" in needs else (
            "approval" if "approval" in needs
            and slots.get("selector_options") else None)
        if _sel_need:
            options = slots.get("selector_options") or []
            picked = self._selector_answer(options, text)
            if picked is None:
                return None  # new command: supersede, no hijack
            kind, value = picked
            if kind in ("reask", "narrow"):
                # Still ambiguous: re-ask with the narrowed
                # list (or the same list for an out-of-range /
                # non-narrowing pick), pending stays alive.
                if kind == "narrow":
                    options = [options[i] for i in value]
                    slots["selector_options"] = options
                prefix = slots.get("selector_prefix") or \
                    "Kaunsa wala?"
                pending.slots = slots
                pending.needs = needs
                pending.ambiguous = (
                    prefix + " " + "; ".join(
                        f"{i + 1}. "
                        f"{redact_secret_shapes(o['label'])}"
                        for i, o in enumerate(options))
                    + ". Number ya naam bolo.")
                return pending
            if kind == "all" and pending.intent not in (
                    "memory_forget", "approval_decide"):
                # Editing/cancelling/pausing everything was
                # not the original singular command: re-ask
                # for one instead of widening scope silently.
                prefix = slots.get("selector_prefix") or \
                    "Kaunsa wala?"
                pending.slots = slots
                pending.needs = needs
                pending.ambiguous = (
                    "Ek-ek karke karunga. " + prefix + " "
                    + "; ".join(
                        f"{i + 1}. "
                        f"{redact_secret_shapes(o['label'])}"
                        for i, o in enumerate(options))
                    + ". Number ya naam bolo.")
                return pending
            needs.remove(_sel_need)
            if kind == "all":
                if pending.intent == "approval_decide":
                    slots["all"] = True
                    slots["selector"] = ""
                else:
                    slots["forget_pick"] = "all"
            else:
                chosen = options[value]
                slots["selected_id"] = chosen["id"]
                if pending.intent in (
                        "schedule_edit", "schedule_cancel"):
                    slots["job_id"] = chosen["id"]
                    slots["selector"] = ""
                elif pending.intent == "approval_decide":
                    slots["approval_id"] = chosen["id"]
                    slots["selector"] = ""
                    slots.pop("index", None)
                    slots.pop("amount", None)
                elif pending.intent == "memory_forget":
                    slots["forget_pick"] = chosen["id"]
                elif pending.intent in (
                        "pause", "resume", "cancel"):
                    slots["task_id"] = chosen["id"]
            pending.slots = slots
            pending.needs = needs
            if needs:
                # Another question remains (e.g. the new time
                # was AM/PM-ambiguous): ask that next, with
                # the chosen target already bound.
                _when = slots.get("when") or {}
                pending.ambiguous = _when.get("question") or \
                    pending.ambiguous
            else:
                pending.ambiguous = ""
            return pending
        if "service" in needs:
            # "login karo" -> "Kisme?" -> "gmail" must resume
            # the sign-in, not loop the question.  A reply
            # carrying a command verb is a new command and
            # supersedes instead of becoming a service name.
            _svc = " ".join(text.strip().strip(".!?").split())
            if _svc and len(_svc.split()) <= 3 and not re.search(
                    r"\b(open|karo|kar|band|chalu|play|search|"
                    r"remind|batao|dikhao|send|bhejo)\b",
                    _svc.lower()):
                slots["service"] = _svc.lower()
                needs.remove("service")
                pending.slots = slots
                pending.needs = needs
                pending.ambiguous = "" if not needs \
                    else pending.ambiguous
                return pending
            return None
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
                # Rebuild the recurrence the AM/PM question was
                # about: "every friday at 5" + "pm" is a weekly
                # 17:00 job, never a one-shot tomorrow.
                _daily_time = f"{hour:02d}:{when['minute']:02d}"
                if when.get("yearly") and \
                        type(when.get("month")) is int:
                    slots["when"] = {
                        "kind": "yearly",
                        "month": when["month"],
                        "month_day": when["month_day"],
                        "daily_time": _daily_time}
                elif when.get("weekdays"):
                    slots["when"] = {
                        "kind": "weekly",
                        "weekday": when["weekdays"][0],
                        "weekdays": list(when["weekdays"]),
                        "daily_time": _daily_time}
                elif type(when.get("weekday")) is int:
                    slots["when"] = {
                        "kind": "weekly",
                        "weekday": when["weekday"],
                        "daily_time": _daily_time}
                elif type(when.get("month_day")) is int:
                    slots["when"] = {
                        "kind": "monthly",
                        "month_day": when["month_day"],
                        "daily_time": _daily_time}
                elif when.get("daily"):
                    slots["when"] = {"kind": "daily",
                                     "daily_time": _daily_time}
                elif type(when.get("once_weekday")) is int:
                    _base = datetime.fromtimestamp(
                        self.clock(), self._tz()).replace(
                            hour=hour, minute=when["minute"],
                            second=0, microsecond=0)
                    _delta = (when["once_weekday"]
                              - _base.weekday()) % 7
                    _cand = _base + timedelta(days=_delta)
                    if _cand.timestamp() <= self.clock():
                        _cand += timedelta(days=7)
                    slots["when"] = {"kind": "once",
                                     "run_at": _cand.timestamp()}
                elif type(when.get("day_offset")) is int:
                    _cand = datetime.fromtimestamp(
                        self.clock(), self._tz()).replace(
                            hour=hour, minute=when["minute"],
                            second=0, microsecond=0) + timedelta(
                                days=when["day_offset"])
                    slots["when"] = {"kind": "once",
                                     "run_at": _cand.timestamp()}
                else:
                    slots["when"] = {"kind": "once",
                                     "run_at": base.timestamp()}
                # Before-event offset survives the AM/PM
                # answer (crazy45): fire before the event,
                # not at it.
                _off45 = when.get("offset_seconds")
                if _off45 and slots["when"].get("kind") == "once":
                    slots["when"] = {
                        "kind": "once",
                        "run_at": slots["when"]["run_at"]
                        - int(_off45)}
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
                if when.get("event_run_at"):
                    # "meeting se pehle" + "30 minute": the
                    # answered offset shifts the known event.
                    _dm45 = re.search(
                        r"\b(aadhe ghante|aadha ghanta|"
                        r"half an hour|([0-9]+)\s*"
                        r"(minutes?|mins?|ghante|ghanta|"
                        r"hours?))\b", low)
                    if not _dm45:
                        return None
                    _secs45 = 1800 if _dm45.group(2) is None \
                        else int(_dm45.group(2)) * (
                            3600 if _dm45.group(3).startswith(
                                ("ghant", "hour")) else 60)
                    slots["when"] = {
                        "kind": "once",
                        "run_at": when["event_run_at"]
                        - _secs45}
                    needs.remove("when")
                elif when.get("offset_seconds") and \
                        when2["kind"] == "once" and \
                        when2.get("run_at"):
                    # Offset known, event time answered.
                    slots["when"] = {
                        "kind": "once",
                        "run_at": when2["run_at"]
                        - int(when["offset_seconds"])}
                    needs.remove("when")
                elif when.get("interval_years") == 1 and \
                        when2["kind"] == "once" and \
                        when2.get("run_at"):
                    # "every year at 9am" + "29 february 9am"
                    # completes the yearly recurrence, never
                    # a one-shot that fires once and dies.
                    _d = datetime.fromtimestamp(
                        when2["run_at"], self._tz())
                    slots["when"] = {
                        "kind": "yearly", "month": _d.month,
                        "month_day": _d.day,
                        "daily_time": _d.strftime("%H:%M")}
                    needs.remove("when")
                elif type(when.get("month")) is int and \
                        type(when.get("month_day")) is int and \
                        when2["kind"] in ("once", "daily"):
                    # Date named, time answered ("20 august" +
                    # "9am"): the named date is the schedule,
                    # never tomorrow at the answered time.
                    # Yearly only when the question was about
                    # a yearly recurrence.
                    _t = when2.get("daily_time") or \
                        datetime.fromtimestamp(
                            when2["run_at"],
                            self._tz()).strftime("%H:%M")
                    if when.get("interval_years") == 1 or \
                            when.get("yearly"):
                        slots["when"] = {
                            "kind": "yearly",
                            "month": when["month"],
                            "month_day": when["month_day"],
                            "daily_time": _t}
                    else:
                        _now_d = datetime.fromtimestamp(
                            self.clock(), self._tz())
                        _cand = None
                        for _yy in range(_now_d.year,
                                         _now_d.year + 5):
                            try:
                                _cand = _now_d.replace(
                                    year=_yy,
                                    month=when["month"],
                                    day=when["month_day"],
                                    hour=int(_t[:2]),
                                    minute=int(_t[3:5]),
                                    second=0, microsecond=0)
                            except ValueError:
                                continue
                            if _cand.timestamp() > \
                                    self.clock():
                                break
                            _cand = None
                        if _cand is None:
                            return None
                        slots["when"] = {
                            "kind": "once",
                            "run_at": _cand.timestamp()}
                    needs.remove("when")
                elif when2["kind"] in ("once", "daily",
                                       "interval", "weekly",
                                       "monthly", "yearly"):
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
            # Legacy pending (pre-selector-options, e.g.
            # persisted before an upgrade): the listed matches
            # are unknown, so a bare number must never index
            # the full live list -- that picked a different
            # job than the one listed.  Pass the text through
            # as a selector; the handler re-clarifies with
            # stored options when it cannot resolve uniquely.
            slots["selector"] = text.strip()
            needs.remove("approval")
        pending.slots = slots
        pending.needs = needs
        pending.ambiguous = "" if not needs else pending.ambiguous
        return pending

    def _confirm(self, session, parsed, summary, action,
                 on_cancel=None):
        # Queue behind an active pending (compound clause)
        # instead of replacing/cancelling it: each gated
        # clause gets its own haan/nahi (crazy112).
        _queued = self._set_pending(session, Pending(
            "confirm", parsed, summary, created=self.clock(),
            action=action, summary=summary,
            on_cancel=on_cancel))
        return self._out(
            parsed.intent,
            f"Confirm karo: {summary} Haan ya nahi?"
            + (" (ye wala pehle confirm ke baad poochunga)"
               if _queued else ""),
            status="confirm", summary=summary)

    # -- dispatch -------------------------------------------------------------
    def _dispatch(self, parsed, *, session, source, original):
        _intent = getattr(parsed, "intent", "")
        if not isinstance(_intent, str) or not _intent:
            _intent = "answer"
        handler = getattr(self, f"_do_{_intent}", None)
        if handler is None:
            result = self._do_answer(parsed, session=session,
                                     original=original)
        else:
            try:
                result = handler(parsed, session=session,
                                 original=original)
            except Exception as exc:  # honest failure, never fake success
                return self._out(
                    _intent,
                    f"That failed: {exc_note(exc)}",
                    status="error")
        if not isinstance(result, dict):
            # A bare string/None from a handler is unknown
            # outcome, never a done answer.
            return self._out(
                _intent, "Outcome unknown hai; confirm nahi hua.",
                status="unknown")
        return result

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
        if not isinstance(result, dict):
            result = {"intent": "answer",
                      "answer": "Outcome unknown hai.",
                      "status": "unknown", "task": None}
        if not isinstance(session, str) or not session:
            session = "chat"
        session = self._session_key(session)
        note = self._expired_notes.pop(session, "")
        if note and isinstance(result, dict) and result.get("answer"):
            result = dict(result)
            result["answer"] = note + "\n" + str(result["answer"])
            result["pending_expired"] = True
        self._save_pending()
        from friday.planner._constraints import redacted_bounded
        text = redacted_bounded(text, 4000)
        from friday.conversation.answers import (
            contains_personal_content)
        _answer = result.get("answer")
        _answer = _answer if isinstance(_answer, str) else ""
        self.history.append({
            "session": session, "text": text[:500],
            "answer": redacted_bounded(_answer, 800),
            # Provenance: a follow-up inherits this turn's
            # sensitivity instead of re-deriving it from the
            # new text alone (personal prior answer leak).
            "sensitivity": "personal" if (
                contains_personal_content(text)
                or contains_personal_content(_answer))
            else "public",
            "intent": result.get("intent"),
            "result": result.get("result")
            if isinstance(result.get("result"), (int, float))
            else None,
            "status": result.get("status"),
            "ts": self.clock()})
        del self.history[:-100]
        try:
            self.panel.memory.add_event(
                f"Command: {text}", kind="command", source="user")
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"command memory record failed: "
                               f"{exc_note(exc)}")
            logger.warning("conversation %s", self.last_error)
            if isinstance(result, dict):
                result = {**result,
                          "memory_record_error": self.last_error}
        return result

    def _killed(self) -> bool:
        # Corrupt/missing kill state is unknown, never
        # "not killed" (and never a crash out of handle()).
        if not hasattr(self.panel, "kill"):
            return True
        kill = self.panel.kill
        if kill is None:
            return False  # explicitly no kill switch installed
        return getattr(kill, "tripped", None) is not False

    def _paused(self) -> bool:
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            return getattr(daemon, "paused", False) is not False
        return getattr(self.panel, "paused", False) is not False

    # -- control ---------------------------------------------------------------
    def _task_control_targets(self, action: str,
                              unfiltered=False):
        """Live progress tasks a task-scoped pause/resume/
        cancel refers to. Control commands' own progress
        cards are never targets."""
        tracker = getattr(self.panel, "progress", None)
        snapshot = getattr(tracker, "snapshot", None)
        if not callable(snapshot):
            return []
        try:
            tasks = snapshot().get("tasks", [])
        except Exception:
            return []
        terminal = ("done", "error", "denied", "killed",
                    "interrupted", "unverified", "completed",
                    "cancelled", "canceled")
        candidates = []
        own = self._own_progress_var.get()
        for task in tasks if isinstance(tasks, list) else []:
            if not isinstance(task, dict):
                continue
            if own and str(task.get("id") or "") == own:
                continue  # this command's own progress card
            if str(task.get("state")) in terminal:
                continue
            if task.get("kind") not in (
                    "operator", "terminal", "scheduler",
                    "file", "dm", "signin"):
                continue
            goal = str(task.get("goal") or "")
            try:
                goal_parsed = self._parse(goal)
            except Exception:
                goal_parsed = None
            if goal_parsed is not None and (
                    goal_parsed.slots.get("task_scope") is True
                    or goal_parsed.intent in (
                        "pause", "resume", "cancel", "kill")):
                continue
            candidates.append(task)
        if not candidates:
            return []
        # Ordinal/named control counts over ALL live tasks
        # (crazy124): filtering resume to paused-only made
        # "dusra resume" miss the second task entirely.
        if unfiltered:
            pass
        elif action == "resume":
            paused = [t for t in candidates
                      if t.get("state") == "paused"
                      or t.get("pause_requested") is True]
            candidates = paused or candidates
        elif action == "pause":
            running = [t for t in candidates if t.get("state")
                       in ("running", "planning", "verifying",
                           "retrying", "repairing")]
            candidates = running or candidates
        # Snapshot order is creation order; use it as the
        # tiebreak so same-timestamp tasks still order
        # newest-first deterministically (ordinal control
        # flaked on created_at ties, crazy112).
        _indexed = list(enumerate(candidates))
        _indexed.sort(key=lambda pair: (
            pair[1].get("created_at")
            if isinstance(pair[1].get("created_at"),
                          (int, float))
            and not isinstance(pair[1].get("created_at"),
                               bool)
            else 0, pair[0]), reverse=True)
        return [t for _, t in _indexed]


    def _do_task_control(self, parsed, action: str,
                         session=None):
        tracker = getattr(self.panel, "progress", None)
        targets = self._task_control_targets(action)
        # scope=all means every live task, not just the
        # most recent one.
        if parsed.slots.get("scope") != "all":
            _task_id = parsed.slots.get("task_id")
            if _task_id:
                # Bound by a selector-clarify answer or an
                # ordinal over all live tasks (crazy124):
                # search unfiltered, the binding is exact.
                targets = [t for t in
                           self._task_control_targets(
                               action, unfiltered=True)
                           if str(t.get("id")) == str(_task_id)]
            elif len(targets) > 1 and session is not None:
                # Several live tasks and none named: ask which
                # one (answerable) instead of silently picking
                # the most recent.
                return self._selector_clarify(
                    session, parsed,
                    f"Kaunsa task {action} karun?",
                    [(str(t.get("id") or ""),
                      str(t.get("goal") or "")[:160])
                     for t in targets],
                    task_scope=True)
            else:
                targets = targets[:1]
        if not targets:
            if parsed.slots.get("vague_scope") is True:
                # "sab kuch band kar do" with nothing
                # running may mean close all apps: ask
                # instead of reporting a task pause that
                # never happened.
                return self._out(
                    parsed.intent,
                    "Exactly kya band karu? Koi task chal "
                    "nahi raha. Apps band karne hai ya "
                    "kuch aur, naam batao.",
                    status="clarify", task_scope=True)
            return self._out(
                parsed.intent,
                f"No running task to {action}. "
                "Koi task chal nahi raha.",
                status="idle", task_scope=True)
        method = {"pause": "request_pause",
                  "resume": "request_resume",
                  "cancel": "request_cancel"}[action]
        fn = getattr(tracker, method, None)
        done = []
        for target in targets:
            task_id = str(target.get("id") or "")
            if callable(fn) and fn(task_id) is True:
                done.append(target)
        goal = str(targets[0].get("goal") or "")[:160]
        if len(done) != len(targets):
            return self._out(
                parsed.intent,
                f"Task {action} confirm nahi hua: {goal}",
                status="unknown", task_scope=True,
                progress_id=str(targets[0].get("id") or ""))
        verb = {"pause": "Pausing", "resume": "Resuming",
                "cancel": "Cancelling"}[action]
        label = (f"{len(done)} tasks" if len(done) > 1
                 else f"task: {goal}")
        return self._out(
            parsed.intent, f"{verb} {label}",
            status="done", task_scope=True,
            progress_id=str(targets[0].get("id") or ""))

    def _do_cancel(self, parsed, *, session, original):
        self._bump_control_epoch(session, "cancel")
        if parsed.slots.get("task_scope") is True:
            return self._do_task_control(parsed, "cancel", session)
        return self._out(
            "cancel", "Nothing pending to cancel.",
            status="idle")

    def _do_pause(self, parsed, *, session, original):
        self._bump_control_epoch(session, "pause")
        if parsed.slots.get("task_scope") is True:
            return self._do_task_control(parsed, "pause", session)
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            _status = daemon.pause(source="conversation")
            if isinstance(_status, dict) and \
                    _status.get("paused") is not True:
                return self._out(
                    "pause",
                    "Pause confirm nahi hua; state unknown hai.",
                    status="unknown", paused=None)
        self.panel.paused = True
        return self._out("pause",
                         "Paused. Scheduled/background work ruka "
                         "hai; answers and status still work. "
                         "Say 'resume' to continue.",
                         paused=True)

    def _do_resume(self, parsed, *, session, original):
        if parsed.slots.get("task_scope") is True:
            return self._do_task_control(parsed, "resume", session)
        if not getattr(self.panel, "paused", False):
            # "resume karo" after pause-held tasks (and no
            # global pause) means those tasks; it used to
            # fail against the daemon and leave them held.
            _held = [t for t in self._task_control_targets(
                "resume") if t.get("state") == "paused"
                or t.get("pause_requested") is True]
            if _held:
                parsed.slots["task_scope"] = True
                parsed.slots["scope"] = "all"
                return self._do_task_control(
                    parsed, "resume", session)
        if self._killed():
            return self._out(
                "resume", "Kill switch is tripped; resume alone "
                "will not clear it. Say 'reset kill switch'.",
                status="killed")
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            _status = daemon.resume(source="conversation")
            # A stopped (never-started) daemon with
            # paused=False IS resumed; reporting unknown
            # while work then queued was false truth
            # (crazy124).
            if isinstance(_status, dict) and (
                    _status.get("paused") is not False
                    or _status.get("state") in (
                        "paused", "killed", "error")):
                return self._out(
                    "resume",
                    "Resume confirm nahi hua; abhi bhi paused/"
                    "unknown hai.", status="unknown", paused=None)
        self.panel.paused = False
        return self._out("resume", "Resumed. Background work "
                         "wapas chalu.", paused=False)

    def _do_kill(self, parsed, *, session, original):
        # Kill mid-compound stops remaining clauses too.
        self._bump_control_epoch(session, "cancel")
        daemon = getattr(self.panel, "daemon", None)
        if daemon is not None:
            _status = daemon.kill(source="conversation")
            if isinstance(_status, dict) and \
                    _status.get("state") not in (
                        "killed", "stopped") and not self._killed():
                return self._out(
                    "kill",
                    "Kill confirm nahi hua; state unknown hai.",
                    status="unknown", killed=None)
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
            if self._killed():
                return self._out(
                    "kill_reset",
                    "Kill switch reset confirm nahi hua; abhi "
                    "bhi tripped/unknown hai.",
                    status="unknown", killed=None)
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
        _keyed_now = panel.router_adapter.keyed_providers()
        _local_now = [p for p in _keyed_now
                      if p.startswith("local-")]
        _probe_now = str(
            (getattr(panel, "local_models", None) or {})
            .get("status") or "").strip().lower()
        _model_note = (
            "still checking for a local chat model; local "
            "availability is unknown yet, not absent"
            if _probe_now == "probing" and not _keyed_now else
            "detected local chat counts for setup; no cloud "
            "key needed"
            if _local_now
            and len(_local_now) == len(_keyed_now) else
            "a saved cloud key is not green; provider test "
            "decides, and a detected local chat model would "
            "also count"
            if _keyed_now else
            "paste a free key in the Model providers section "
            "and press Test, or start a local chat model")
        answer = (
            f"JARVIS is {state}.{lock_note} Orb: {panel.orb_state.value}. "
            f"{len(active)} active task(s), {len(approvals)} "
            f"approval(s) pending, {len(jobs)} scheduled job(s)"
            + next_text + ". "
            f"Surface: {self._plain_surface(panel.surface_status)}. "
            f"Timezone: {self._tz_name()}. "
            f"Chat model providers keyed/detected: "
            f"{', '.join(_keyed_now) or 'none yet'}"
            f" ({_model_note}).")
        setup = None
        if parsed.slots.get("setup_checklist") and hasattr(
                panel, "setup_checklist"):
            setup = panel.setup_checklist()
            lines = ["Setup checklist:"]
            for item in setup["items"]:
                mark = "done" if isinstance(item, dict) \
                    and item.get("done") is True else "todo"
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
        briefing = self.panel.briefing(now_ts=self.clock())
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
        # Inviting/messaging attendees is a send (crazy96):
        # a consequential schedule confirms first, exactly
        # like operator work -- it created the invite job
        # silently before.  The flag is set only inside the
        # confirmed action, so a declined confirm creates
        # nothing and never reuses the approval.
        if parsed.slots.get("send_consequential") and \
                not parsed.slots.get("_confirmed96"):
            def _confirmed_create():
                parsed.slots["_confirmed96"] = True
                return self._do_schedule_create(
                    parsed, session=session,
                    original=original)
            return self._confirm(
                session, parsed,
                f"schedule this exactly: "
                f"'{parsed.slots.get('goal', '')}'?",
                _confirmed_create)
        self.panel.scheduler.timezone_name = self._tz_name()
        when = parsed.slots["when"]
        goal = parsed.slots["goal"]
        # Event end (crazy96): the job payload is the goal
        # text, so the end time rides in it and in the
        # answer -- never silently dropped.
        if when.get("end_time") and \
                when["end_time"] not in goal:
            goal = f"{goal} (ends {when['end_time']})"
        # Weekday-set recurrence ("weekdays", "har weekend",
        # "monday to friday") is one weekly job per day in
        # the set -- a single job would fire on one day only.
        _weekdays = when.get("weekdays") or [when.get("weekday")]
        # Multi-time shapes (crazy110): two timers in one
        # command (when_list) and twice-daily explicit times
        # (daily_times) are one job per time -- creating only
        # the first silently dropped the rest.
        _whens110 = parsed.slots.get("when_list") or [when]
        _created_jobs = []
        for _when110 in _whens110:
            _wds110 = _when110.get("weekdays") or \
                [_when110.get("weekday")]
            _times110 = _when110.get("daily_times") or \
                [_when110.get("daily_time", "")]
            for _wd in _wds110:
                for _dt110 in _times110:
                    job = Job(goal=goal, toggle=parsed.slots.get(
                        "toggle", "browser"),
                        kind=_when110["kind"],
                        run_at=_when110.get("run_at"),
                        interval_seconds=_when110.get(
                            "interval_seconds"),
                        daily_time=_dt110,
                        weekday=_wd,
                        month_day=_when110.get("month_day"),
                        tz_name=_when110.get("tz_name", "") or "",
                        month=_when110.get("month"),
                        ends_at=_when110.get("ends_at"),
                        max_runs=_when110.get("max_runs"))
                    _created_jobs.append(
                        self.panel.scheduler.create(job))
        # Skip-one exception named at create (crazy78):
        # "roz 9am dawai lekin kal skip" skips exactly the
        # occurrence on that date, cadence intact.
        if when.get("skip_date"):
            _refreshed = []
            for _j in _created_jobs:
                if _j.next_run and datetime.fromtimestamp(
                        _j.next_run, self._tz()).date(
                        ).isoformat() == when["skip_date"]:
                    _skipped = self.panel.scheduler.skip_next(
                        _j.id)
                    _refreshed.append(_skipped or _j)
                else:
                    _refreshed.append(_j)
            _created_jobs = _refreshed
        created = _created_jobs[0]
        if all(getattr(j, "duplicate", False)
               for j in _created_jobs):
            return self._out(
                "schedule_create",
                f"Already scheduled (duplicate nahi banaya): "
                f"'{goal}'.", job=created.to_dict(), duplicate=True)
        if when["kind"] == "weekly":
            _days = ["Monday","Tuesday","Wednesday","Thursday",
                     "Friday","Saturday","Sunday"]
            _names = ", ".join(
                _days[d] for d in _weekdays
                if isinstance(d, int) and 0 <= d <= 6)
            when_text = (f"har {_names} "
                         f"{when['daily_time']}")
            if when.get("tz_name"):
                when_text += f" {when['tz_name']}"
        elif when["kind"] == "monthly":
            when_text = (f"har mahine ki {when['month_day']} "
                         f"tarikh {when['daily_time']}")
        elif when["kind"] == "yearly":
            _months = ["January", "February", "March",
                       "April", "May", "June", "July",
                       "August", "September", "October",
                       "November", "December"]
            when_text = (
                f"har saal {when['month_day']} "
                f"{_months[when['month'] - 1]} "
                f"{when['daily_time']}")
            if when.get("tz_name"):
                when_text += f" {when['tz_name']}"
        elif when["kind"] == "daily":
            when_text = "roz " + ", ".join(
                when.get("daily_times") or [when["daily_time"]])
            if when.get("tz_name"):
                when_text += f" {when['tz_name']}"
        elif when["kind"] == "interval":
            _secs = int(when["interval_seconds"])
            if _secs >= 86400 and _secs % 86400 == 0:
                when_text = f"har {_secs // 86400} din"
                if when.get("daily_time"):
                    when_text += f" {when['daily_time']}"
            else:
                when_text = f"har {_secs // 60} minute"
        else:
            when_text = self._fmt_ts(when["run_at"])
        if when.get("max_runs"):
            when_text += f", sirf {when['max_runs']} baar"
        if when.get("ends_at"):
            when_text += (" (" + self._fmt_ts(
                when["ends_at"], "%d %b %Y") + " tak)")
        if when.get("skip_date"):
            when_text += f" ({when['skip_date']} skip)"
        if when["kind"] in ("daily", "weekly", "monthly",
                            "yearly", "interval"):
            # Timezone honesty: a recurring wall time is in
            # the named zone, else the profile zone (which
            # follows the user when they travel).
            when_text += " " + (
                when.get("tz_name") or self._tz_name())
        # Conflict warning: another active job at the same time.
        conflicts = []
        if created.next_run:
            _own = {j.id for j in _created_jobs}
            conflicts = [j for j in self.panel.scheduler.list()
                         if j.id not in _own and j.next_run
                         and j.status == "active" and
                         abs(j.next_run - created.next_run) < 60]
        note = ""
        # Event + remind-before (crazy96): a second job at
        # event-minus-offset; the event job keeps its time.
        _before96 = parsed.slots.get("remind_before_seconds")
        if _before96 and when["kind"] == "once" and \
                when.get("run_at"):
            _rem96 = self.panel.scheduler.create(Job(
                goal=f"reminder: {goal}",
                toggle="proactive_scheduled", kind="once",
                run_at=when["run_at"] - int(_before96)))
            note += (f" Reminder {int(_before96) // 60} "
                     f"minute pehle: "
                     f"{self._fmt_ts(_rem96.next_run)}.")
        elif _before96:
            note += (" Note: recurring event ke liye "
                     "pehle-wala reminder alag se nahi "
                     "banaya.")
        if conflicts:
            note += (" Warning: same time par already scheduled hai: "
                     + ", ".join(
                        f"'{self._safe_goal(j)}'"
                        for j in conflicts)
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
            conflicts=[self._safe_goal(j) for j in conflicts])

    def _do_schedule_edit(self, parsed, *, session, original):
        self.panel.scheduler.timezone_name = self._tz_name()
        jobs = self.panel.scheduler.list()
        # Pause/resume (crazy45): freeze/thaw the existing
        # job's remaining time, never a new job and never
        # the global pause.  Selector scopes; several
        # candidates ask which one (answerable clarify).
        _action = parsed.slots.get("action")
        if _action == "skip_next":
            _sel = (parsed.slots.get("selector")
                    or "").strip().lower()
            _cands = [j for j in jobs
                      if j.status == "active"
                      and j.next_run is not None]
            _ord_job, _is_ord = self._ordinal_job(_sel, _cands)
            if _is_ord:
                _cands = [_ord_job] if _ord_job else []
            elif _sel:
                _cands = [j for j in _cands if all(
                    t in j.goal.lower()
                    for t in _sel.split())]
            if not _cands:
                return self._out(
                    "schedule_edit",
                    "Skip karne ke liye koi matching "
                    "reminder nahi hai.", status="clarify")
            if len(_cands) > 1:
                return self._selector_clarify(
                    session, parsed,
                    "Kaunsa wala skip karun?",
                    [(j.id, j.goal) for j in _cands])
            _job = _cands[0]
            _updated = None
            for _ in range(max(1, min(30, int(
                    parsed.slots.get("skip_count") or 1)))):
                _updated = self.panel.scheduler.skip_next(
                    _job.id)
                if _updated is None or \
                        _updated.status == "done":
                    break
            if _updated is None:
                return self._out(
                    "schedule_edit",
                    "Skip nahi hua -- job ki state badal "
                    "gayi hai.", status="clarify")
            if _updated.status == "done" \
                    or _updated.next_run is None:
                _msg = (f"Skipped '{_job.goal}' -- wohi "
                        "aakhri occurrence thi, job khatam.")
            else:
                _msg = (f"Skipped next '{_job.goal}' -- "
                        "agle occurrence "
                        + self._fmt_ts(_updated.next_run)
                        + " ko hai, recurrence waisi hi hai.")
            return self._out("schedule_edit", _msg,
                             job=_updated.to_dict())
        if _action in ("pause", "resume"):
            _want = "active" if _action == "pause" else "paused"
            _cands = [j for j in jobs
                      if j.status == _want
                      and j.next_run is not None]
            _sel = (parsed.slots.get("selector")
                    or "").strip().lower()
            _jid = parsed.slots.get("job_id")
            if parsed.slots.get("all"):
                # All in noun scope (crazy110): reminders
                # exclude alarm/timer goals, exactly like
                # count/list scope.
                _scope110 = parsed.slots.get("scope") or "all"
                if _scope110 in ("alarm", "timer"):
                    _cands = [j for j in _cands
                              if _scope110 in j.goal.lower()]
                elif _scope110 == "reminder":
                    _cands = [j for j in _cands
                              if "alarm" not in j.goal.lower()
                              and "timer" not in j.goal.lower()]
                if not _cands:
                    return self._out(
                        "schedule_edit",
                        f"{_action.capitalize()} karne ke "
                        f"liye koi {_want} {_scope110} "
                        "nahi hai.", status="clarify")
                _done110 = []
                for _j110 in _cands:
                    _u110 = (
                        self.panel.scheduler.pause(_j110.id)
                        if _action == "pause" else
                        self.panel.scheduler.resume(_j110.id))
                    if _u110 is not None:
                        _done110.append(self._safe_goal(_j110))
                return self._out(
                    "schedule_edit",
                    f"{_action.capitalize()}d "
                    f"{len(_done110)} job(s): "
                    + ", ".join(f"'{g}'" for g in _done110)
                    + ".", count=len(_done110))
            if _jid:
                _cands = [j for j in _cands if j.id == _jid]
            elif _sel:
                _ord_job, _is_ord = self._ordinal_job(
                    _sel, _cands)
                if _is_ord:
                    _cands = [_ord_job] if _ord_job else []
                else:
                    _cands = [j for j in _cands if all(
                        t in j.goal.lower()
                        for t in _sel.split())]
            if not _cands:
                return self._out(
                    "schedule_edit",
                    f"{_action.capitalize()} karne ke liye "
                    f"koi {_want} timer/reminder nahi hai.",
                    status="clarify")
            if len(_cands) > 1:
                return self._selector_clarify(
                    session, parsed,
                    f"Kaunsa wala {_action} karun?",
                    [(j.id, j.goal) for j in _cands])
            _job = _cands[0]
            _updated = (self.panel.scheduler.pause(_job.id)
                        if _action == "pause" else
                        self.panel.scheduler.resume(_job.id))
            if _updated is None:
                return self._out(
                    "schedule_edit",
                    f"{_action.capitalize()} nahi hua -- "
                    "job ki state badal gayi hai.",
                    status="clarify")
            if _action == "pause":
                _remain = max(0, int(
                    (_updated.next_run or self.clock())
                    - self.clock()))
                _msg = (f"Paused '{_job.goal}' -- "
                        f"{_remain // 60} minute "
                        f"{_remain % 60} second bacha hai. "
                        "'Resume' bolne par wahi se chalega.")
            else:
                _msg = (f"Resumed '{_job.goal}' -- next run "
                        + self._fmt_ts(_updated.next_run)
                        + ".")
            return self._out("schedule_edit", _msg,
                             job=_updated.to_dict())
        _snooze = parsed.slots.get("snooze_seconds")
        if _snooze:
            _sel = (parsed.slots.get("selector")
                    or "").strip().lower()
            _cands = [j for j in jobs
                      if j.next_run is not None]
            if parsed.slots.get("job_id"):
                _cands = [j for j in _cands
                          if j.id == parsed.slots["job_id"]]
            elif _sel:
                _ord_job, _is_ord = self._ordinal_job(
                    _sel, _cands)
                if _is_ord:
                    _cands = [_ord_job] if _ord_job else []
                else:
                    # Cross-script selector (crazy125): a
                    # Devanagari taal naming a roman-goal job
                    # ("जिम रिमाइंडर कल तक टाल दो" vs goal
                    # "gym") edits that job; the selector
                    # keeps its script, common schedule nouns
                    # match either spelling.
                    _alias125 = {
                        "जिम": "gym", "gym": "जिम",
                        "दवा": "dawa", "dawa": "दवा",
                        "दवाई": "dawai", "dawai": "दवाई"}
                    _cands = [j for j in _cands if all(
                        t in j.goal.lower()
                        or _alias125.get(t, t)
                        in j.goal.lower()
                        for t in _sel.split())]
            if parsed.slots.get("all"):
                # Snooze-all in noun scope (crazy134):
                # every timed job in scope shifts; alarm/
                # timer goals are not swept into reminders.
                _scope134 = parsed.slots.get("scope") or "all"
                if _scope134 in ("alarm", "timer"):
                    _cands = [j for j in _cands
                              if _scope134 in j.goal.lower()]
                elif _scope134 == "reminder":
                    _cands = [j for j in _cands
                              if "alarm" not in j.goal.lower()
                              and "timer"
                              not in j.goal.lower()]
                if not _cands:
                    return self._out(
                        "schedule_edit",
                        f"Snooze karne ke liye koi "
                        f"{_scope134} nahi hai.",
                        status="clarify")
                _done134 = []
                for _j134 in _cands:
                    try:
                        _u134 = self.panel.scheduler.snooze(
                            _j134.id, int(_snooze))
                    except ValueError:
                        _u134 = None
                    if _u134 is not None:
                        _done134.append(
                            self._safe_goal(_j134))
                return self._out(
                    "schedule_edit",
                    f"Snoozed {len(_done134)} job(s) by "
                    f"{int(_snooze) // 60} minute: "
                    + ", ".join(f"'{g}'"
                                for g in _done134) + ".",
                    count=len(_done134))
            if not _cands:
                return self._out(
                    "schedule_edit",
                    "Snooze/extend karne ke liye koi active "
                    "reminder nahi hai.", status="clarify")
            if len(_cands) > 1 and \
                    (_sel or _action == "postpone") and \
                    not parsed.slots.get("job_id"):
                # A named snooze matching several jobs must
                # ask, never silently pick the earliest.  A
                # bare taal/postpone ("reminder kal tak taal
                # do") is the same: it names no job, so with
                # several live it asks instead of shifting
                # the earliest by guess (crazy125).
                return self._selector_clarify(
                    session, parsed, "Kaunsa wala snooze karun?",
                    [(j.id, self._safe_goal(j))
                     for j in _cands])
            _job = min(
                _cands, key=lambda j: j.next_run
                if j.next_run is not None else float("inf"))
            # Snooze delays the next occurrence only; the
            # recurrence itself survives (converting to a
            # one-shot killed daily/yearly jobs after firing).
            try:
                _updated = self.panel.scheduler.snooze(
                    _job.id, int(_snooze))
            except ValueError as exc:
                return self._out(
                    "schedule_edit",
                    f"Snooze nahi hua: {exc}.",
                    status="clarify")
            if _updated is None:
                return self._out(
                    "schedule_edit",
                    "Snooze karne ke liye koi timed reminder "
                    "nahi hai.", status="clarify")
            _verb = ("Extended" if _action == "extend"
                     else "Snoozed")
            if _updated.status == "paused":
                _remain = max(0, int(
                    (_updated.next_run or self.clock())
                    - (_updated.paused_at or self.clock())))
                return self._out(
                    "schedule_edit",
                    f"{_verb} '{_job.goal}' by "
                    f"{int(_snooze) // 60} minute -- paused "
                    f"hai, {_remain // 60} minute bacha hai.",
                    job=_updated.to_dict())
            return self._out(
                "schedule_edit",
                f"{_verb} '{_job.goal}' by "
                f"{int(_snooze) // 60} minute -- next run "
                + self._fmt_ts(_updated.next_run) + ".",
                job=_updated.to_dict())
        selector = (parsed.slots.get("selector") or "").strip().lower()
        when = parsed.slots.get("when") or {}
        _job_id = parsed.slots.get("job_id")
        if _job_id:
            # Bound by a selector-clarify answer: exactly the
            # listed job the user picked.
            matches = [j for j in jobs if j.id == _job_id]
        else:
            matches = [j for j in jobs if selector and
                       all(t in j.goal.lower()
                           for t in selector.split())]
            if not matches and selector:
                matches = [j for j in jobs
                           if selector.split()[0]
                           in j.goal.lower()]
            if not matches and not selector and len(jobs) == 1:
                matches = list(jobs)
            if not matches and parsed.slots.get("recent") \
                    and jobs:
                matches = [max(jobs,
                               key=lambda j: j.created_at)]
        if len(matches) != 1:
            if not jobs:
                return self._out(
                    "schedule_edit",
                    "Koi scheduled job nahi hai.",
                    status="clarify")
            # Answerable clarify: options stored in the
            # pending parse so number/ordinal/name resumes
            # this edit (it was a dead end before).
            return self._selector_clarify(
                session, parsed, "Kaunsa job edit karun?",
                [(j.id, j.goal) for j in (matches or jobs)])
        job = matches[0]

        def _clarify(question):
            # An edit clarify must be answerable: store the
            # pending parse so the reply ("29 february 9am",
            # "pm") completes this edit instead of starting
            # a new command and losing the target job.
            parsed.needs = ["when"]
            parsed.ambiguous = question
            parsed.slots["when"] = when
            with self._lock:
                self._pending[session] = Pending(
                    "clarify", parsed, question,
                    created=self.clock())
            self._save_pending()
            return self._out("schedule_edit", question,
                             status="clarify",
                             needs=["when"])

        # Bare-hour correction inherits meridiem/kind from the
        # job: daily 19:00 + "nahi 8 baje" -> daily 20:00;
        # yearly/monthly keep their date the same way instead
        # of collapsing to a one-shot. A recurrence named in
        # the correction itself ("har saal 15 august 9 baje")
        # wins over the job's kind.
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
            _time = f"{_h:02d}:{when['minute']:02d}"
            if when.get("yearly") and \
                    type(when.get("month")) is int:
                when = {"kind": "yearly",
                        "month": when["month"],
                        "month_day": when["month_day"],
                        "daily_time": _time}
            elif when.get("weekdays"):
                when = {"kind": "weekly",
                        "weekday": when["weekdays"][0],
                        "weekdays": list(when["weekdays"]),
                        "daily_time": _time}
            elif type(when.get("weekday")) is int:
                when = {"kind": "weekly",
                        "weekday": when["weekday"],
                        "daily_time": _time}
            elif type(when.get("month_day")) is int:
                when = {"kind": "monthly",
                        "month_day": when["month_day"],
                        "daily_time": _time}
            elif when.get("daily"):
                when = {"kind": "daily", "daily_time": _time}
            elif job.kind in ("daily", "weekly", "monthly",
                              "yearly"):
                when = {"kind": job.kind,
                        "daily_time": _time,
                        "weekday": job.weekday,
                        "month_day": job.month_day,
                        "month": getattr(job, "month", None)}
            else:
                _base = datetime.fromtimestamp(
                    job.next_run or self.clock(), self._tz()).replace(
                    hour=_h, minute=when["minute"], second=0,
                    microsecond=0)
                if _base.timestamp() <= self.clock():
                    _base = datetime.fromtimestamp(
                        _base.timestamp() + 86400, self._tz())
                when = {"kind": "once", "run_at": _base.timestamp()}
        elif when.get("kind") == "ambiguous" and \
                type(when.get("month")) is int and \
                type(when.get("month_day")) is int and \
                (job.kind == "yearly"
                 or when.get("interval_years") == 1
                 or when.get("yearly")) and job.daily_time:
            # Date-only edit of a yearly job ("change it to
            # 20 august") inherits the job's time.
            when = {"kind": "yearly", "month": when["month"],
                    "month_day": when["month_day"],
                    "daily_time": job.daily_time}
        elif when.get("kind") == "once" and job.kind in (
                "daily", "weekly", "monthly", "yearly") \
                and not re.search(
                r"\b(kal|tomorrow|parso|today|aaj|january|"
                r"february|march|april|may|june|july|august|"
                r"september|october|november|december|monday|"
                r"tuesday|wednesday|thursday|friday|saturday|"
                r"sunday|tarikh)\b", original.lower()):
            # Bare new time on a recurring job edits its
            # time-of-day, keeping the recurrence; an
            # explicitly dated reschedule stays a one-shot.
            _dt = datetime.fromtimestamp(when["run_at"], self._tz())
            when = {"kind": job.kind,
                    "daily_time": _dt.strftime("%H:%M"),
                    "weekday": job.weekday,
                    "month_day": job.month_day,
                    "month": getattr(job, "month", None),
                    **({"tz_name": when["tz_name"]}
                       if when.get("tz_name") else {})}
        fields = {}
        if when.get("kind") == "once":
            fields = {"kind": "once", "run_at": when["run_at"]}
        elif when.get("kind") in ("daily", "weekly", "monthly",
                                  "yearly"):
            fields = {"kind": when["kind"],
                      "daily_time": when["daily_time"],
                      "weekday": when.get("weekday"),
                      "month_day": when.get("month_day"),
                      "month": when.get("month")}
        elif when.get("kind") == "interval":
            fields = {"kind": "interval",
                      "interval_seconds":
                          when["interval_seconds"]}
            if when.get("run_at"):
                fields["run_at"] = when["run_at"]
            if when.get("daily_time"):
                fields["daily_time"] = when["daily_time"]
        else:
            return _clarify(when.get("question")
                            or "Naya time batao?")
        if when.get("tz_name"):
            fields["tz_name"] = when["tz_name"]
        try:
            updated = self.panel.scheduler.update(job.id, **fields)
        except ValueError as exc:
            return self._out(
                "schedule_edit",
                f"Edit nahi hua: {exc}. Purana job waisa hi "
                "hai.", status="clarify")
        # Weekday-set edit ("weekdays 8am") is one weekly job
        # per day, like create; editing only the first day
        # would silently drop the rest of the set.
        _extra_days = []
        _failed_days = []
        if when.get("kind") == "weekly" and \
                len(when.get("weekdays") or []) > 1 \
                and updated is not None:
            from friday.brain.scheduler import Job as _Job
            for _wd in when["weekdays"][1:]:
                try:
                    _created = self.panel.scheduler.create(_Job(
                        goal=job.goal, toggle=job.toggle,
                        kind="weekly", weekday=_wd,
                        daily_time=when["daily_time"],
                        tz_name=when.get("tz_name", "")
                        or getattr(job, "tz_name", "") or ""))
                    if not getattr(_created, "duplicate",
                                   False):
                        _extra_days.append(_wd)
                except ValueError:
                    # A dropped weekday must be reported, not
                    # silently shrink the set the user asked for.
                    _failed_days.append(_wd)
        _note = (" (purana job hi edit hua, naya nahi bana)."
                 if not _extra_days else
                 f" (weekday set ke {len(_extra_days) + 1} din "
                 "ke jobs bane/edit hue.)")
        if _failed_days:
            _note += (f" Lekin {len(_failed_days)} din ke jobs "
                      "nahi bane (weekday "
                      + ", ".join(str(d) for d in _failed_days)
                      + ").")
        return self._out(
            "schedule_edit",
            f"Updated '{job.goal}' -- next run " +
            (self._fmt_ts(updated.next_run)
             if updated and updated.next_run else
             updated.kind if updated else "gone")
            + _note,
            job=updated.to_dict() if updated else None)

    def _do_schedule_list(self, parsed, *, session, original):
        jobs = self.panel.scheduler.list(include_done=False)
        # Exact noun scope (crazy78): alarm/timer goals carry
        # that noun; reminders are the rest.  Count questions
        # answer the count, scoped, never a full list.
        _scope = parsed.slots.get("scope") or "all"
        if _scope in ("alarm", "timer"):
            jobs = [j for j in jobs
                    if _scope in j.goal.lower()]
        elif _scope == "reminder":
            jobs = [j for j in jobs
                    if "alarm" not in j.goal.lower()
                    and "timer" not in j.goal.lower()]
        if parsed.slots.get("status") == "paused":
            jobs = [j for j in jobs if j.status == "paused"]
        if parsed.slots.get("speech_act") == "next_job":
            # Exact next fire from the store (crazy110):
            # earliest ACTIVE timed job in scope; paused
            # jobs never fire, so they are not "next".
            # A named selector (crazy134: "dawai reminder
            # kab hai") scopes to that job only -- a
            # missing name clarifies, several matches ask
            # which, a paused match says paused; never
            # another job's time.
            _nsel134 = (parsed.slots.get("selector")
                        or "").strip().lower()
            if _nsel134:
                _alias134 = {
                    "जिम": "gym", "gym": "जिम",
                    "दवा": "dawa", "dawa": "दवा",
                    "दवाई": "dawai", "dawai": "दवाई"}
                _matched134 = [j for j in jobs
                               if j.next_run and all(
                                   t in j.goal.lower()
                                   or _alias134.get(t, t)
                                   in j.goal.lower()
                                   for t in _nsel134.split())]
                if not _matched134:
                    return self._out(
                        "schedule_list",
                        f"'{_nsel134}' naam ka koi "
                        f"{_scope} nahi hai.",
                        jobs=[], count=0, scope=_scope,
                        status="clarify")
                if len(_matched134) > 1:
                    _lines134 = [
                        f"'{_nsel134}' naam ke "
                        f"{len(_matched134)} {_scope} hain, "
                        "kaunsa wala?"]
                    for _i134, _j134 in enumerate(
                            sorted(_matched134,
                                   key=lambda j: j.next_run),
                            1):
                        _lines134.append(
                            f"{_i134}. "
                            f"{self._safe_goal(_j134)} -- "
                            + self._fmt_ts(_j134.next_run)
                            + (" (paused)"
                               if _j134.status == "paused"
                               else ""))
                    return self._out(
                        "schedule_list",
                        "\n".join(_lines134),
                        jobs=[j.to_dict()
                              for j in _matched134],
                        count=len(_matched134),
                        scope=_scope, status="clarify")
                _job134 = _matched134[0]
                if _job134.status == "paused":
                    return self._out(
                        "schedule_list",
                        f"'{self._safe_goal(_job134)}' "
                        "paused hai -- resume karne par "
                        + self._fmt_ts(_job134.next_run)
                        + " wala occurrence chalega.",
                        jobs=[_job134.to_dict()], count=1,
                        scope=_scope)
                return self._out(
                    "schedule_list",
                    f"'{self._safe_goal(_job134)}' -- "
                    + self._fmt_ts(_job134.next_run) + ".",
                    jobs=[_job134.to_dict()], count=1,
                    scope=_scope)
            _timed = [j for j in jobs
                      if j.status == "active" and j.next_run]
            if not _timed:
                _noun110 = {"alarm": "alarm", "timer": "timer",
                            "reminder": "reminder"}.get(
                                _scope, "scheduled job")
                return self._out(
                    "schedule_list",
                    f"Koi active {_noun110} nahi hai.",
                    jobs=[], count=0, scope=_scope)
            _job = min(_timed, key=lambda j: j.next_run)
            return self._out(
                "schedule_list",
                f"Agla {_scope}: '{self._safe_goal(_job)}' -- "
                + self._fmt_ts(_job.next_run) + ".",
                jobs=[_job.to_dict()], count=1, scope=_scope)
        if parsed.slots.get("speech_act") == "count_jobs":
            _noun = {"alarm": "alarm", "timer": "timer",
                     "reminder": "reminder"}.get(
                         _scope, "scheduled job")
            _lines = [f"No scheduled {_noun}(s) hai (0)."
                      if not jobs else
                      f"{len(jobs)} {_noun}(s) hai."]
            for i, job in enumerate(jobs, 1):
                _nxt = (self._fmt_ts(
                    job.next_run, "%d %b %I:%M %p")
                    if job.next_run else job.kind)
                _lines.append(
                    f"{i}. {self._safe_goal(job)} "
                    f"({job.kind}, {_nxt})")
            return self._out(
                "schedule_list", "\n".join(_lines),
                jobs=[j.to_dict() for j in jobs],
                count=len(jobs), scope=_scope)
        if not jobs:
            return self._out("schedule_list",
                             "No scheduled jobs. 'Kal 5 baje "
                             "remind karna...' bolke banao.",
                             jobs=[])
        if parsed.slots.get("speech_act") == "timer_remaining":
            _timed = [j for j in jobs if j.next_run]
            _tsel = (parsed.slots.get("selector")
                     or "").strip().lower()
            if _tsel:
                _timed = [j for j in _timed if all(
                    t in j.goal.lower()
                    for t in _tsel.split())]
                if not _timed:
                    return self._out(
                        "schedule_list",
                        f"'{_tsel}' naam ka timer nahi hai.",
                        jobs=[], status="clarify")
            if not _timed:
                return self._out(
                    "schedule_list",
                    "Koi timed timer/reminder nahi hai.",
                    jobs=[j.to_dict() for j in jobs])
            _job = min(_timed, key=lambda j: (
                (j.next_run - (j.paused_at or self.clock()))
                if j.status == "paused" else
                (j.next_run - self.clock())))
            _remain = max(0, int(
                (_job.next_run - (_job.paused_at
                                  or self.clock()))
                if _job.status == "paused" else
                (_job.next_run - self.clock())))
            return self._out(
                "schedule_list",
                f"'{self._safe_goal(_job)}' mein "
                f"{_remain // 60} minute "
                f"{_remain % 60} second bacha hai"
                + (" (paused hai)." if _job.status == "paused"
                   else "."),
                jobs=[j.to_dict() for j in jobs])
        lines = []
        for i, job in enumerate(jobs, 1):
            nxt = (self._fmt_ts(job.next_run, "%d %b %I:%M %p")
                   if job.next_run else job.kind)
            _state = (", paused" if job.status == "paused"
                      else "")
            lines.append(
                f"{i}. {self._safe_goal(job)} "
                f"({job.kind}, {nxt}{_state})")
        return self._out("schedule_list", "\n".join(lines),
                         jobs=[j.to_dict() for j in jobs])

    def _do_schedule_cancel(self, parsed, *, session, original):
        jobs = self.panel.scheduler.list()
        # Delete-all (crazy45): all means ALL in scope,
        # confirm-gated with the count/names stated --
        # never a which-one selector clarify.  Alarm/timer
        # scope matches that goal noun only, so reminders
        # are never swept up by "delete all alarms".
        if parsed.slots.get("all"):
            _scope = parsed.slots.get("scope") or "all"
            _targets = [j for j in jobs
                        if _scope == "all"
                        or _scope in j.goal.lower()]
            if not _targets:
                return self._out(
                    "schedule_cancel",
                    f"Koi {_scope} job nahi hai cancel "
                    "karne ko.", status="clarify")
            def _cancel_all(targets=tuple(_targets)):
                _done = [self._safe_goal(j) for j in targets
                         if self.panel.scheduler.cancel(j.id)]
                return self._out(
                    "schedule_cancel",
                    f"Cancelled {len(_done)} job(s): "
                    + ", ".join(f"'{g}'" for g in _done)
                    + ".", cancelled=len(_done))
            return self._confirm(
                session, parsed,
                f"cancel ALL {len(_targets)} scheduled "
                f"job(s) ({', '.join(self._safe_goal(j) for j in _targets)})?",
                _cancel_all)
        target = None
        _ordinal_miss = False
        job_id = parsed.slots.get("job_id")
        selector = (parsed.slots.get("selector") or "").strip()
        if job_id:
            target = next((j for j in jobs if j.id == job_id), None)
        elif selector:
            # Ordinal selector (crazy110): exact position in
            # listed (next_run) order; out of range cancels
            # nothing and asks.
            _ord_job, _is_ord = self._ordinal_job(
                selector, jobs)
            if _is_ord:
                target = _ord_job
                _ordinal_miss = target is None
            # Time-qualified selector (crazy78): "cancel the
            # 10 am gym reminder" picks exactly that job
            # among similar ones; the clock is a selector,
            # not goal text.
            _time_m = None if _is_ord else re.search(
                r"\b([0-9]{1,2})(?::([0-9]{2}))?\s*"
                r"(am|pm|baje|vajta)\b", selector.lower())
            _sel_tokens = [t for t in selector.lower().split()
                           if t not in ("wala", "karo")]
            if _time_m:
                _th = int(_time_m.group(1))
                _tm = int(_time_m.group(2) or 0)
                _mer = _time_m.group(3)
                if _mer == "pm" and _th < 12:
                    _th += 12
                elif _mer == "am" and _th == 12:
                    _th = 0
                _hours = {_th} if _mer in ("am", "pm") else {
                    _th % 12, _th % 12 + 12}
                _sel_tokens = [
                    t for t in _sel_tokens
                    if t not in ("am", "pm", "baje", "vajta")
                    and not re.fullmatch(
                        r"[0-9]{1,2}(:[0-9]{2})?", t)]
                matches = [
                    j for j in jobs if j.next_run
                    and datetime.fromtimestamp(
                        j.next_run, self._tz()).hour in _hours
                    and datetime.fromtimestamp(
                        j.next_run, self._tz()).minute == _tm
                    and all(t in j.goal.lower()
                            for t in _sel_tokens)]
            elif not _is_ord:
                matches = [j for j in jobs if _sel_tokens and
                           all(t in j.goal.lower()
                               for t in _sel_tokens)]
            else:
                matches = [target] if target else []
            if len(matches) == 1:
                target = matches[0]
            elif len(matches) > 1:
                return self._selector_clarify(
                    session, parsed, "Kaunsa wala?",
                    [(j.id, self._safe_goal(j))
                     for j in matches])
        elif len(jobs) == 1:
            target = jobs[0]
        if target is None and len(jobs) == 1 and not job_id \
                and not _ordinal_miss:
            # Selector matched nothing but only one job exists;
            # confirm gate below still protects the cancel.
            target = jobs[0]
        if target is None:
            if not jobs:
                return self._out(
                    "schedule_cancel",
                    "Koi scheduled job nahi hai cancel karne ko.",
                    status="clarify")
            # No selector / no match / picked job already
            # gone: list every job as answerable options
            # instead of a dead-end "list dekho, phir bolo".
            return self._selector_clarify(
                session, parsed, "Kaunsa job cancel karun?",
                [(j.id, self._safe_goal(j)) for j in jobs])
        def action(job=target):
            ok = self.panel.scheduler.cancel(job.id)
            return self._out(
                "schedule_cancel",
                f"Cancelled: '{self._safe_goal(job)}'."
                if ok else
                "That job was already gone.",
                cancelled=job.id if ok else None)
        _when_txt = (" (" + self._fmt_ts(target.next_run) + ")"
                     if target.next_run else "")
        return self._confirm(
            session, parsed,
            f"cancel scheduled job "
            f"'{self._safe_goal(target)}'{_when_txt}?",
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
            # Exact zone or honest refusal (crazy113): a
            # bogus zone saved with a "Done" answer while
            # tzinfo_for silently fell back to IST, and
            # "utc" title-mangled to "Utc". Resolve
            # case-insensitively against the real zone list.
            from zoneinfo import available_timezones
            _aliases = {"utc": "UTC", "ist": "Asia/Kolkata",
                        "gmt": "UTC"}
            _want = str(value).strip()
            _canon = _aliases.get(_want.lower()) or next(
                (z for z in available_timezones()
                 if z.lower() == _want.lower()), None)
            if _canon is None:
                return self._out(
                    "settings_set",
                    f"Not saved: '{value}' is not a known "
                    "timezone, so nothing was changed.",
                    status="refused")
            value = _canon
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
        try:
            # Central rename: collision guard (never merge into
            # another profile's credential scope), subsystem
            # rewiring, rollback if the save fails.
            self.panel.apply_profile_update(candidate)
        except ValueError as exc:
            return self._out("settings_set",
                             "Not saved: " + exc_note(exc),
                             status="refused")
        except OSError:
            return self._out(
                "settings_set",
                "Not saved: the profile folder could not be "
                "written, so nothing was changed.",
                status="refused")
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
                    return self._out("chrome_profile_set",
                                     exc_note(exc),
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
            return self._out(
                "chrome_profile_set",
                exc_note(exc),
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
    def _approval_orphaned(self, approval):
        """Approval whose linked progress task is terminal
        or cancel-requested (crazy124 approve-after-cancel):
        deciding it would approve work that no longer
        exists.  Unlinked approvals keep their lane."""
        task_id = str(getattr(approval, "task_id", "") or "")
        if not task_id:
            return False
        tracker = getattr(self.panel, "progress", None)
        try:
            tasks = tracker.snapshot()["tasks"]
        except Exception:
            return False
        for task in tasks if isinstance(tasks, list) else []:
            if isinstance(task, dict) and \
                    str(task.get("id") or "") == task_id:
                return str(task.get("state")) in (
                    "done", "error", "denied", "killed",
                    "interrupted", "unverified", "completed",
                    "cancelled", "canceled", "cancelling") \
                    or task.get("cancel_requested") is True
        return False

    def _pending_approvals(self):
        return [a for a in self.panel.approvals.values()
                if a.status == "pending"
                and not self._approval_orphaned(a)]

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
        decision = parsed.slots.get("decision")
        if decision not in ("approve", "deny"):
            # Corrupt decision is never an approval.
            return self._out(
                "approval_decide",
                "Decision clear nahi hai; kuch approve/deny "
                "nahi kiya.", status="refused")
        if not pending:
            return self._out("approval_decide",
                             "No approvals pending, nothing to "
                             f"{decision}.", status="idle")
        if parsed.slots.get("all") is True:
            def action_all():
                # Re-read pending at confirm time: approvals
                # decided/expired meanwhile are not re-decided.
                current = self._pending_approvals()
                results = [self._decide_one(a, decision, parsed)
                           for a in list(current)]
                if not all(self._decision_ok(r, decision)
                           for r in results):
                    return self._out(
                        "approval_decide",
                        f"{decision.capitalize()} all confirm "
                        "nahi hua; kuch outcomes unknown hain.",
                        status="unknown", results=results)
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
            target = pending[idx] if isinstance(idx, int) \
                and not isinstance(idx, bool) \
                and 0 <= idx < len(pending) else None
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
                if t not in self._pending_approvals():
                    return self._out(
                        "approval_decide",
                        "Approval ab pending nahi hai; kuch "
                        "nahi kiya.", status="unknown")
                result = self._decide_one(t, decision, parsed)
                if not self._decision_ok(result, decision):
                    return self._out(
                        "approval_decide",
                        "Decision confirm nahi hua; outcome "
                        "unknown hai.", status="unknown",
                        result=result)
                return self._out(
                    "approval_decide",
                    f"{decision.capitalize()}d: {t.action} "
                    f"(amount {t.amount}).", result=result)
            return self._confirm(
                session, parsed,
                f"{decision} '{target.action}' amount "
                f"{target.amount} exactly?", action_money)
        result = self._decide_one(target, decision, parsed)
        if not self._decision_ok(result, decision):
            return self._out(
                "approval_decide",
                "Decision confirm nahi hua; outcome unknown hai.",
                status="unknown", result=result)
        return self._out(
            "approval_decide",
            f"{decision.capitalize()}d: {target.action}.",
            result=result)

    @staticmethod
    def _contradictory_row(row, decision=None) -> bool:
        """Explicit-failure sibling beside a success claim,
        key-spelling normalised (timedOut / error-code / OK
        name the same fields as timed_out / error_code / ok),
        compound statuses and nonzero codes/counts included."""
        if not isinstance(row, dict):
            return True
        rows = {}
        for key, value in list(row.items())[:64]:
            rows.setdefault(
                re.sub(r"[^a-z0-9]", "", str(key).lower()),
                value)
        if any(key in rows and rows.get(key) is not True
               for key in ("ok", "success", "verified",
                           "done", "passed", "succeeded",
                           "complete", "completed")):
            return True
        if rows.get("error"):
            return True
        for key in ("failed", "failure", "blocked", "refused",
                    "killed", "cancelled", "canceled",
                    "timedout", "timeout", "partial",
                    "incomplete", "unverified", "captcha",
                    "needsapproval", "pending", "truncated",
                    "stale", "ambiguous", "aborted", "expired"):
            if key in rows and rows.get(key) is not False:
                return True
        # The opposite decision asserted beside this one is
        # a contradiction, not a decided outcome.
        if decision == "approve" and any(
                key in rows and rows.get(key) is not False
                for key in ("denied", "rejected")):
            return True
        if decision == "deny" and any(
                key in rows and rows.get(key) is not False
                for key in ("approved", "allowed")):
            return True
        for key in ("errorcode", "exitcode", "returncode",
                    "rc", "failedcount", "failurecount",
                    "errorcount"):
            value = rows.get(key)
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool) \
                    and value != 0:
                return True
        if isinstance(rows.get("errors"), (list, tuple)) \
                and rows.get("errors"):
            return True
        for _field in ("state", "result", "outcome",
                       "verdict"):
            _value = rows.get(_field)
            if _value is None:
                continue
            if isinstance(_value, dict):
                if ConversationEngine._contradictory_row(
                        _value, decision):
                    return True
                continue
            if not isinstance(_value, str):
                return True
            _norm = re.sub(r"[^a-z0-9]+", "_",
                           _value.strip().lower()).strip("_")
            if _norm in (
                    "failed", "failure", "error", "unknown",
                    "partial", "denied", "refused", "blocked",
                    "killed", "cancelled", "canceled",
                    "timed_out", "timeout", "incomplete",
                    "unverified", "not_found", "captcha",
                    "needs_approval", "pending",
                    "partial_failure", "undelivered",
                    "not_sent") \
                    or _norm.endswith(("_failed", "_failure")) \
                    or _norm.startswith("not_"):
                return True
        return False

    @staticmethod
    def _result_ok(result) -> bool:
        """Exact-True ok with no contradictory sibling, for
        dict and object results alike: a draft/send result
        that also reports failure must never release or
        claim the consequential send."""
        if isinstance(result, dict):
            return result.get("ok") is True and not \
                ConversationEngine._contradictory_row(result)
        if result is None:
            return False
        to_dict = getattr(result, "to_dict", None)
        if callable(to_dict):
            try:
                data = to_dict()
            except Exception:  # noqa: BLE001
                return False
            return isinstance(data, dict) \
                and data.get("ok") is True and not \
                ConversationEngine._contradictory_row(data)
        if getattr(result, "ok", False) is not True:
            return False
        if getattr(result, "error", None):
            return False
        status = getattr(result, "status", "")
        return status in ("", "done", "ok", "confirmed",
                          None)

    @staticmethod
    def _decision_ok(result, decision) -> bool:
        if not isinstance(result, dict):
            return False
        # Explicit failure beside an approved/denied status is
        # contradictory: the outcome is unknown, never decided.
        for _row in (result, result.get("approval")):
            if not isinstance(_row, dict):
                continue
            if ConversationEngine._contradictory_row(
                    _row, decision):
                return False
        status = result.get("status")
        _nested = result.get("approval")
        if isinstance(_nested, dict) and \
                _nested.get("status") is not None and \
                status is not None and \
                _nested.get("status") != status:
            return False
        if status is None and isinstance(_nested, dict):
            status = _nested.get("status")
        if status is None:
            return result.get("ok") is True
        if decision == "deny":
            return status in ("denied", "rejected")
        return status in ("approved", "allowed", "once", "always",
                          "queued", "running", "done")

    def _clarify_approval(self, session, parsed, options):
        # Stored options: "2" / "dusra" / partial name picks
        # exactly the listed approval (a bare number used to
        # become a selector substring and clarify forever).
        return self._selector_clarify(
            session, parsed, "Kaunsa wala?",
            [(a.id, str(a.action)
              + (f" (amount {a.amount})" if a.amount else ""))
             for a in options],
            approvals=[a.to_dict() for a in options])

    def _decide_one(self, approval, decision, parsed):
        if decision not in ("approve", "deny"):
            return {"status": "unknown"}
        if self.decide_approval is not None:
            return self.decide_approval(
                approval.id,
                "deny" if decision == "deny" else
                "always" if parsed.slots.get("always") is True
                else "once")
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
            _state = key.get("state")
            state = _state if isinstance(_state, str) and _state \
                else ("saved" if key.get("saved") is True
                      else "not saved")
            detail = redact_secret_shapes(
                key.get("detail"))[:500] \
                if isinstance(key.get("detail"), str) else ""
            state = redact_secret_shapes(state)[:64]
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
        if not isinstance(status, dict):
            status = {}
        # Green beside an explicit failure is not green.
        ok = status.get("state") in ("green", "ok", "valid",
                                     "local") and not (
            status.get("error") or status.get("failed")
            or ("ok" in status and status.get("ok") is not True))
        detail = redact_secret_shapes(
            status.get("detail"))[:500] \
            if isinstance(status.get("detail"), str) else ""
        _state = redact_secret_shapes(
            status.get("state"))[:64] \
            if isinstance(status.get("state"), str) else "unknown"
        return self._out(
            "key_test",
            f"{provider} key test: {_state}"
            + (f" -- {detail}" if detail else "")
            + ("" if ok else " Saved is not green; check "
               "The Model providers section."),
            status="done" if ok else "unknown",
            provider=provider,
            key={**status, "detail": detail, "state": _state})

    # -- memory -------------------------------------------------------------------------
    def _do_memory_remember(self, parsed, *, session, original):
        _texts = parsed.slots.get("texts")
        if _texts and len(_texts) >= 2:
            # Compound clauses (crazy131): store each with
            # its own owner/polarity, report all outcomes;
            # a refused clause never hides the stored ones.
            import copy as _copy131
            _outs, _bad = [], False
            for _t in _texts:
                _sub = _copy131.copy(parsed)
                _sub.slots = {k: v for k, v in
                              parsed.slots.items()
                              if k != "texts"}
                _sub.slots["text"] = _t
                _r = self._do_memory_remember(
                    _sub, session=session, original=_t)
                _outs.append(str(_r.get("answer") or ""))
                _bad = _bad or _r.get("status") in (
                    "refused", "partial")
            return self._out(
                "memory_remember", "\n".join(_outs),
                status="partial" if _bad else "done")
        text = parsed.slots["text"]
        from friday.secrets_text import contains_secret
        if contains_secret(text) or contains_secret(original) \
                or contains_secret_shape(text) \
                or contains_secret_shape(original):
            return self._out(
                "memory_remember",
                "Ye secret lagta hai, isliye memory mein store nahi "
                "kiya. Passwords/keys credential broker (the Credentials & sign-in section) mein rakho, wahan se main bina dekhe "
                "use kar sakta hun.", status="refused",
                secret_refused=True)
        if len(text) > 2000:
            return self._out(
                "memory_remember",
                "Ye fact bahut lamba hai (2000 char limit). Chhote "
                "facts mein todke bolo.", status="refused")
        # Sarcasm/joke markers (explicit) are never stored
        # as the literal claim, preference or plain fact,
        # even via yaad rakho (crazy77: "just kidding my
        # city is Paris" answered Paris as the city).
        if re.search(
                r"🙄|😒|/s\b|\byeah right\b|"
                r"\bjust kidding\b|\bjoking\b|"
                r"\bmazak\s+(?:kar|me|tha|thi)\b|"
                r"\bmazaak\s+(?:kar|me|tha|thi)\b",
                f"{original or ''} {text}".lower()):
            return self._out(
                "memory_remember",
                "Samajh gaya, mazak/sarcasm tha -- ye fact "
                "ke roop me yaad nahi rakha.", sarcastic=True)
        # Reported/quoted speech is attribution, not the
        # user's fact (crazy77): "the webpage says my city
        # is Paris" / "Rahul said ..." / imported-note text
        # must never answer "what is my city".  It lives as
        # a reported event, recallable as who-said-what.
        _rep = re.match(
            r"^(?:the\s+)?(?:webpage|website|page|"
            r"notification|email|message|app|screen|article|"
            r"post|imported\s+note|note)\s+"
            r"(?:says|said|bolta\s+hai|kehta\s+hai)\b",
            text.lower()) or re.match(
            r"^(.+?)\s+(?:said|says|bola|boli|kaha|"
            r"kehta\s+hai|kehti\s+hai)\b", text.lower())
        if _rep and not re.match(
                r"^(?:i|main|me|maine)\b", text.lower()):
            self.panel.memory.add_event(
                text, kind="reported", source="user")
            return self._out(
                "memory_remember",
                f"Note kar liya (reported baat, tumhara "
                f"fact nahi): {text}", reported=True)
        # Bare quoted speech with no speaker is still quoted
        # speech (crazy105): remember that "mera sheher
        # Paris hai" stored Paris as the user's city.  The
        # quotes are the attribution boundary; without a
        # named speaker it is never the owner's fact.
        _quoted = re.match(
            r"""^["'“](.+)["'”]$""", text.strip())
        if _quoted and len(_quoted.group(1).split()) >= 2:
            self.panel.memory.add_event(
                text, kind="reported", source="user")
            return self._out(
                "memory_remember",
                f"Note kar liya (quoted baat, tumhara "
                f"fact nahi): {text}", reported=True)
        # Anchor relative time so it never goes stale (A-H7).
        # Week/month phrases anchor to a labelled week/month,
        # never a fake exact day (crazy46).
        _now_dt = datetime.fromtimestamp(self.clock(), self._tz())
        _next_month = (_now_dt.replace(day=1) + timedelta(
            days=32)).replace(day=1)
        # Kal/parso point both ways; tense decides (crazy105):
        # "kal exam tha" anchored to tomorrow, so recall
        # dated a past exam in the future.
        _past_tense = bool(re.search(
            r"\b(tha|thi|the|was|were|gaya|gayi|gaye|hua|"
            r"hui|ho\s+gaya|ho\s+gayi)\b", text.lower())) \
            and not re.search(r"\b(hai|hain|ahe|is|are)\b",
                              text.lower())
        _kal_days = -1 if _past_tense else 1
        _parso_days = -2 if _past_tense else 2
        _rel = [
            ("agle hafte", "week of " + (
                _now_dt + timedelta(days=7)).strftime(
                    "%d %b %Y")),
            ("next week", "week of " + (
                _now_dt + timedelta(days=7)).strftime(
                    "%d %b %Y")),
            ("is hafte", "week of " + _now_dt.strftime(
                "%d %b %Y")),
            ("this week", "week of " + _now_dt.strftime(
                "%d %b %Y")),
            ("agle mahine", "mahina: " + _next_month.strftime(
                "%b %Y")),
            ("next month", "mahina: " + _next_month.strftime(
                "%b %Y")),
            ("day after tomorrow", (
                _now_dt + timedelta(days=2)).strftime(
                    "%d %b %Y")),
            ("parso", (_now_dt + timedelta(
                days=_parso_days)).strftime("%d %b %Y")),
            ("kal", (_now_dt + timedelta(
                days=_kal_days)).strftime("%d %b %Y")),
            ("yesterday", (_now_dt - timedelta(
                days=1)).strftime("%d %b %Y")),
            ("tomorrow", (_now_dt + timedelta(days=1)).strftime(
                "%d %b %Y")),
            ("aaj", _now_dt.strftime("%d %b %Y")),
            ("today", _now_dt.strftime("%d %b %Y")),
        ]
        for _word, _label in _rel:
            if re.search(rf"\b{re.escape(_word)}\b",
                         text.lower()) and \
                    f"({_label})" not in text:
                text = re.sub(rf"\b{re.escape(_word)}\b",
                              f"{_word} ({_label})", text,
                              count=1, flags=re.IGNORECASE)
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
        # Negation is not a value: "my city is not Pune, it is
        # Mumbai" stores Mumbai (the negation was stored as
        # the fact and recall answered "is not Pune"), and a
        # bare "my favourite colour is not green" retracts
        # the matching stored fact instead of replacing it
        # with a negation. A negation with no matching stored
        # positive ("my sister is not married") is itself
        # the fact and falls through unchanged.
        _corrected = False
        _neg_new = _neg_old = _neg_subj = None
        _m = re.match(
            r"(.+?)\s+is\s+not\s+(.+?)(?:,?\s*(?:it is|but|"
            r"rather)\s+)(.+)$", text, re.IGNORECASE) or \
            re.match(r"(.+?)\s+is\s+(.+?),\s*not\s+(.+)$",
                     text, re.IGNORECASE) or \
            re.match(r"(.+?)\s+is\s+(\S+(?:\s+\S+)?)\s+not\s+"
                     r"(.+)$", text, re.IGNORECASE)
        if _m:
            _neg_subj, _neg_old = _m.group(1), _m.group(3) \
                if "is not" not in text.lower() else _m.group(2)
            _new_val = _m.group(2) \
                if "is not" not in text.lower() else _m.group(3)
            _neg_new = f"{_neg_subj} is {_new_val}"
        else:
            _m = re.match(
                r"(.+?)\s+(\S+)\s+nahi(?:\s+hai)?,\s*(.+?)"
                r"(?:\s+hai)?$", text, re.IGNORECASE)
            if _m:
                _neg_subj, _neg_old = _m.group(1), _m.group(2)
                _neg_new = f"{_neg_subj} {_m.group(3)} hai"
        if _neg_new is None:
            _m = re.match(r"(.+?)\s+is\s+not\s+(.+)$", text,
                          re.IGNORECASE)
            if _m:
                _neg_subj, _neg_old = _m.group(1), _m.group(2)
            else:
                _m = re.match(
                    r"(.+?)\s+(\S+)\s+nahi(?:\s+hai)?$", text,
                    re.IGNORECASE)
                if _m:
                    _neg_subj, _neg_old = (_m.group(1),
                                           _m.group(2))
        if _neg_subj and _pref_parse(text) is None and \
                _other_pref_parse(text) is None:
            # A preference statement is itself the fact:
            # plain "mujhe chai pasand nahi hai" after a
            # like stores the dislike (crazy77), it is not
            # a bare retraction into nothing.
            _want = set(re.findall(
                r"[^\W_]+", f"{_neg_subj} {_neg_old}".lower(),
                re.UNICODE)) - {"is", "hai"}
            _matched = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _toks = set(re.findall(
                        r"[^\W_]+", _item["text"].lower(),
                        re.UNICODE))
                    if _want and _want <= _toks and not (
                            _toks & {"not", "nahi", "nahin"}):
                        _matched.append((_kind, _item))
            if _neg_new is None and _matched:
                for _kind, _item in _matched:
                    self.panel.memory.delete(_kind, _item["id"])
                    try:
                        self.panel.memory_brain.forget(
                            contains=_item["text"])
                    except Exception as _exc:  # noqa: BLE001
                        self.last_memory_error = (
                            f"memory_brain forget: "
                            f"{type(_exc).__name__}")
                return self._out(
                    "memory_remember",
                    f"Samajh gaya, purana hata diya: "
                    f"{_matched[0][1]['text']}. Naya value "
                    f"batao to yaad rakh lunga.",
                    retracted=len(_matched))
            if _neg_new is not None:
                for _kind, _item in _matched:
                    if _item["text"].lower() == \
                            _neg_new.lower():
                        continue
                    self.panel.memory.delete(_kind, _item["id"])
                    try:
                        self.panel.memory_brain.forget(
                            contains=_item["text"])
                    except Exception as _exc:  # noqa: BLE001
                        self.last_memory_error = (
                            f"memory_brain forget: "
                            f"{type(_exc).__name__}")
                text = _neg_new
                _corrected = True
        # Single-valued fact supersede (round22): remembering
        # "mera exam 20 march ko hai" after "15 march" must
        # replace, not accumulate both dates in recall. Only
        # for single-valued subjects (exam/birthday/favourite/
        # name/address/date...) with high token overlap, so
        # multi-valued facts (dost, hobbies) never delete.
        if re.search(r"\b(exam|birthday|favourite|favorite|"
                     r"pasandida|naam|name|address|pata|date|"
                     r"tarikh|colour|color|rang|khana|food|"
                     r"gaana|song|film|movie|budget|salary|"
                     r"phone|number|school|college|rehta|rehti|"
                     r"lives|kaam karta|kaam karti)\b",
                     text.lower()):
            _new_toks = set(re.findall(r"[^\W_]+", text.lower(),
                                       re.UNICODE))
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if _item["text"].lower() == text.lower():
                        continue
                    _old_toks = set(re.findall(
                        r"[^\W_]+", _item["text"].lower(),
                        re.UNICODE))
                    _union = _new_toks | _old_toks
                    if _union and len(_new_toks & _old_toks) \
                            / len(_union) >= 0.55:
                        self.panel.memory.delete(
                            _kind, _item["id"])
                        try:
                            self.panel.memory_brain.forget(
                                contains=_item["text"])
                        except Exception as _exc:
                            self.last_memory_error = (
                                f"memory_brain forget: "
                                f"{type(_exc).__name__}")
        # Change of mind / strength update (crazy46): a new
        # preference about the same object replaces the old
        # polarity/strength, never accumulates both.
        _new_pref = _pref_parse(text)
        _new_other_pref = _other_pref_parse(text)
        _list_cat = None
        _lm = re.match(
            r"^(?:ab\s+)?(?:my|mere|maze|majhe)\s+"
            r"(subjects|subject|vishay|hobbies|hobby|shaunk|"
            r"friends|dost)\b", text.lower())
        if _lm:
            _list_cat = {"subject": "subjects",
                         "vishay": "subjects",
                         "hobby": "hobbies",
                         "shaunk": "hobbies",
                         "dost": "friends"}.get(
                             _lm.group(1), _lm.group(1))
            # Only a full-list statement replaces; subjects
            # are a set, other lists need the "ab" signal.
            if _list_cat != "subjects" and not text.lower(
            ).startswith("ab "):
                _list_cat = None
        _event_nouns = {"exam", "trip", "interview", "test",
                        "shaadi", "meeting", "flight", "yatra"}
        _new_toks_all = set(re.findall(
            r"[^\W_]+", text.lower(), re.UNICODE))
        _new_events = _new_toks_all & _event_nouns
        _new_anchored = bool(re.search(
            r"\(\d{2} [A-Z][a-z]{2} \d{4}\)|\(week of |"
            r"\(mahina: ", text))
        if _new_pref or _new_other_pref or _list_cat or (_new_events
                                      and _new_anchored):
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if _item["text"].lower() == text.lower():
                        continue
                    _drop = False
                    if _new_pref:
                        _old_pref = _pref_parse(_item["text"])
                        if _old_pref and _old_pref[0] == \
                                _new_pref[0]:
                            _drop = True
                    if _new_other_pref and not _drop:
                        _old_other = _other_pref_parse(
                            _item["text"])
                        if _old_other and _old_other[:2] == \
                                _new_other_pref[:2]:
                            _drop = True
                    if _list_cat and not _drop:
                        _om = re.match(
                            r"^(?:ab\s+)?(?:my|mere|maze|"
                            r"majhe)\s+(subjects|subject|"
                            r"vishay|hobbies|hobby|shaunk|"
                            r"friends|dost)\b",
                            _item["text"].lower())
                        if _om and {"subject": "subjects",
                                    "vishay": "subjects",
                                    "hobby": "hobbies",
                                    "shaunk": "hobbies",
                                    "dost": "friends"}.get(
                                        _om.group(1),
                                        _om.group(1)) == _list_cat:
                            _drop = True
                    if _new_events and _new_anchored \
                            and not _drop:
                        _old_toks = set(re.findall(
                            r"[^\W_]+", _item["text"].lower(),
                            re.UNICODE))
                        if (_old_toks & _event_nouns) & \
                                _new_events and not (
                                (_old_toks | _new_toks_all) & {
                                    "dusra", "doosra", "another",
                                    "second", "teesra"}) \
                                and re.search(
                                r"\(\d{2} [A-Z][a-z]{2} "
                                r"\d{4}\)|\(week of |"
                                r"\(mahina: ", _item["text"]):
                            _drop = True
                    if _drop:
                        self.panel.memory.delete(
                            _kind, _item["id"])
                        try:
                            self.panel.memory_brain.forget(
                                contains=_item["text"])
                        except Exception as _exc:
                            self.last_memory_error = (
                                f"memory_brain forget: "
                                f"{type(_exc).__name__}")
        correction_of = parsed.slots.get("correction_of")
        if correction_of:
            # The corrected subject may be stored under its
            # other-language name ("sudhaar: mera sheher..."
            # correcting "my city is Pune", crazy105).
            _corr_syn = {
                "sheher": {"sheher", "shahar", "city"},
                "city": {"sheher", "shahar", "city"},
                "rang": {"rang", "colour", "color"},
                "colour": {"rang", "colour", "color"},
                "khana": {"khana", "food"},
                "food": {"khana", "food"},
                "naam": {"naam", "name", "naav"},
                "name": {"naam", "name", "naav"},
                "janamdin": {"janamdin", "birthday"},
                "birthday": {"janamdin", "birthday"},
                "pata": {"pata", "address"},
                "address": {"pata", "address"}}
            _corr_toks = set(re.findall(
                r"[^\W_]+", correction_of.lower(), re.UNICODE))
            _corr_want = set()
            for _t in _corr_toks:
                _corr_want |= _corr_syn.get(_t, {_t})
            for kind in ("fact", "preference"):
                for item in self.panel.memory.list_items(
                        kind, limit=10000):
                    _item_toks = set(re.findall(
                        r"[^\W_]+", item["text"].lower(),
                        re.UNICODE))
                    # A qualified subject (home/work city)
                    # is a different subject from the bare
                    # one and survives its correction.
                    _qual = {"home", "work", "office", "ghar"}
                    if _qual & _item_toks and not (
                            _qual & set(re.findall(
                                r"[^\W_]+", text.lower(),
                                re.UNICODE))):
                        continue
                    if correction_of.lower() in \
                            item["text"].lower() or (
                            _corr_want & _item_toks and
                            item["text"].lower() !=
                            text.lower()):
                        self.panel.memory.delete(kind, item["id"])
            correction_forget_error = ""
            try:
                self.panel.memory_brain.forget(contains=correction_of)
            except Exception as exc:  # noqa: BLE001
                correction_forget_error = (
                    f"{exc_note(exc)}")
                self.last_error = ("correction forget failed: "
                                   + correction_forget_error)
                logger.warning("conversation %s", self.last_error)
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
            provenance="conversation", subject=_subj,
            predicate=_pred, explicit=True)
        if correction_of and correction_forget_error:
            # New fact stored, old brain copy may remain: never
            # claim the correction fully replaced the old one.
            return self._out(
                "memory_remember",
                f"Naya yaad rakh liya, lekin purana brain copy "
                f"hatana fail hua ({correction_forget_error}); "
                f"dono reh sakte hain: {text}",
                status="partial", id=ref,
                duplicate=ref is None, brain=brain,
                forget_error=correction_forget_error)
        return self._out(
            "memory_remember",
            (f"Correction applied, purana hata diya: {text}"
             if correction_of or _corrected
             else f"Yaad rakh liya: {text}")
            if ref else
            f"Already remembered: {text}",
            id=ref, duplicate=ref is None, brain=brain)

    def _do_memory_ask(self, parsed, *, session, original):
        if parsed.slots.get("answer_intent") == "my_name":
            return self._do_answer(
                parsed, session=session, original=original)
        query = parsed.slots.get("query") or ""
        # Owner/reported/episodic derivation (crazy77): the
        # natural-question lane captures "X ko kya pasand
        # hai" / "X ne kya bola" before the pref lanes, so
        # derive the scope from the original text here too.
        _orig_low = str(original or "").lower().strip(" ?")
        _pref_owner = parsed.slots.get("pref_owner") or ""
        if not _pref_owner:
            _m = re.match(
                r"^(?!mujhe\b|mala\b)(.+?)\s+ko\s+"
                r"(?:kya|konta)\s+pasand\s*(?:nahi\s+)?"
                r"(?:hai|ahe)?$", _orig_low) or re.match(
                r"^(?!mala\b)(.+?)\s+la\s+(?:kay|konta)\s+"
                r"(?:avadta|avadto|avadte|avdat)$", _orig_low)
            if _m:
                _pref_owner = _m.group(1).strip()
        _reported_person = parsed.slots.get(
            "reported_person") or ""
        if not _reported_person:
            _m = re.match(
                r"^what\s+did\s+(.+?)\s+(?:say|tell)\b",
                _orig_low) or re.match(
                r"^(.+?)\s+ne\s+(?:kya|kay)\s+"
                r"(?:bola|boli|kaha|bataya)\b", _orig_low)
            if _m and _m.group(1).strip() not in (
                    "maine", "tumne", "usne", "i", "you"):
                _reported_person = _m.group(1).strip()
        if _reported_person:
            _hits = [h for h in self.panel.memory.search(
                _reported_person, limit=20)
                if _reported_person.split()[0]
                in h["text"].lower() and re.search(
                    r"\b(?:said|says|bola|boli|kaha)\b",
                    h["text"].lower())]
            if _hits:
                return self._out(
                    "memory_ask",
                    "Reported baat (tumhara fact nahi): "
                    + "; ".join(h["text"] for h in _hits[:3]),
                    results=_hits[:3])
            return self._out(
                "memory_ask",
                f"'{_reported_person} ne kya bola' ke baare "
                "mein kuch yaad nahi hai.", results=[])
        if parsed.slots.get("episodic"):
            _hits = [h for h in self.panel.memory.search(
                "yesterday went gaya kal", limit=20)
                if re.search(r"\b(?:yesterday|went|gaya|"
                             r"gayi)\b", h["text"].lower())]
            if _hits:
                return self._out(
                    "memory_ask",
                    "Yaad hai: " + "; ".join(
                        h["text"] for h in _hits[:3]),
                    results=_hits[:3])
            return self._out(
                "memory_ask",
                "Kal kahan gaye the, ye yaad nahi hai.",
                results=[])
        # Provenance ask (crazy131): cite the owner's own
        # statement; unknown stays unknown, never invented.
        if parsed.slots.get("provenance"):
            _q131 = (query or "").lower()
            _syn131 = {"city": ("city", "sheher"),
                       "sheher": ("city", "sheher")}
            _want131 = set()
            for _t in re.findall(r"[^\W_]+", _q131, re.UNICODE):
                _want131 |= set(_syn131.get(_t, (_t,)))
            _cands131 = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if _item["text"].lower().startswith("rule:"):
                        continue
                    _toks131 = set(re.findall(
                        r"[^\W_]+", _item["text"].lower(),
                        re.UNICODE))
                    if not _want131 or _want131 & _toks131:
                        _cands131.append(_item["text"])
            if _cands131:
                return self._out(
                    "memory_ask",
                    "Tumne hi bataya tha, yaad hai: "
                    + _cands131[0], results=[])
            return self._out(
                "memory_ask",
                "Iske baare mein kuch yaad nahi hai, isliye "
                "kisne bataya ye bhi nahi keh sakta.",
                results=[])
        # Identity predicate ask (crazy105): "am i
        # vegetarian" / "kya main vegetarian hun" answers
        # from the stored predicate with its polarity,
        # never the model lane or a queued task.
        _identity = parsed.slots.get("identity_predicate")
        if _identity:
            _want = set(_identity.lower().split())
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _low = _item["text"].lower()
                    _toks = set(re.findall(
                        r"[^\W_]+", _low, re.UNICODE))
                    if not _want <= _toks:
                        continue
                    if not re.match(
                            r"^(?:main|mein|i\s+am|i'm)\b",
                            _low):
                        continue
                    _neg = bool(re.search(
                        r"\b(?:nahi|nahin|not|never)\b", _low))
                    return self._out(
                        "memory_ask",
                        ("Nahi, yaad hai: " if _neg
                         else "Haan, yaad hai: ")
                        + _item["text"], results=[])
            return self._out(
                "memory_ask",
                f"'{_identity}' ke baare mein kuch yaad "
                "nahi hai. Bata do, yaad rakh lunga.",
                results=[])
        # Standing-rule recall (crazy105): rules are stored
        # as "rule: ..." facts, distinct from preferences.
        if parsed.slots.get("rule_ask"):
            _rules = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if _item["text"].lower().startswith(
                            "rule:"):
                        _rules.append(
                            _item["text"][5:].strip())
            if _rules:
                return self._out(
                    "memory_ask",
                    "Yaad hai, tumhara rule: "
                    + "; ".join(_rules), results=[])
            return self._out(
                "memory_ask",
                "Koi standing rule yaad nahi hai. "
                "Bata do, yaad rakh lunga.", results=[])
        if _pref_owner:
            def _norm_owner(owner):
                toks = [t for t in owner.lower().split()
                        if t not in ("mera", "meri", "mere",
                                     "my", "maza", "mazi",
                                     "majha", "majhi")]
                return " ".join(
                    _REL_NORM.get(t, "mother" if t == "aai"
                                  else t) for t in toks)
            _want_owner = _norm_owner(_pref_owner)
            _likes, _dislikes = [], []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _op = _other_pref_parse(_item["text"])
                    if _op and _norm_owner(_op[0]) == _want_owner:
                        (_likes if _op[2] == "like"
                         else _dislikes).append(_op[1])
            if _likes or _dislikes:
                _parts = []
                if _likes:
                    _parts.append(
                        f"{_pref_owner} ko pasand hai: "
                        + ", ".join(_likes))
                if _dislikes:
                    _parts.append(
                        f"{_pref_owner} ko pasand nahi hai: "
                        + ", ".join(_dislikes))
                return self._out("memory_ask",
                                 "; ".join(_parts), results=[])
            return self._out(
                "memory_ask",
                f"'{_pref_owner}' ko kya pasand hai, ye "
                "yaad nahi hai. Bata do, yaad rakh lunga.",
                results=[])
        # History ask (crazy77): superseded values are not
        # kept, so the current value must never be read
        # back as the past value.
        _history_ask = bool(re.search(
            r"\b(?:was|before|previously|earlier|pehle|"
            r"purana|purani)\b", _orig_low) and re.search(
            r"\b(?:my|mera|meri|mere|maza)\b", _orig_low))
        # Preference polarity recall (crazy46): dislikes and
        # occasional likes are labelled, never listed as
        # plain likes; yes/no answers from stored polarity.
        _pref_facts = []
        _today = datetime.fromtimestamp(
            self.clock(), self._tz()).date()
        for _kind in ("fact", "preference"):
            for _item in self.panel.memory.list_items(
                    _kind, limit=10000):
                _pp = _pref_parse(_item["text"])
                if not _pp:
                    continue
                # A temporally scoped preference ("sirf aaj
                # (25 Dec 2026) mujhe coffee pasand hai")
                # is current only through its anchored
                # date; after that it must not answer as a
                # standing like (crazy105).
                _scoped = re.match(
                    r"^(?:sirf\s+aaj|aaj\s+ke\s+liye|"
                    r"only\s+for\s+today|only\s+today|"
                    r"kal\s+tak|only\s+for\s+tomorrow|"
                    r"sirf\s+kal|kal\s+ke\s+liye|"
                    r"sirf\s+is\s+hafte|is\s+hafte|"
                    r"this\s+week)\b",
                    _item["text"].lower())
                if _scoped:
                    _dm = re.search(
                        r"\((week of )?(\d{2} [A-Z][a-z]{2} "
                        r"\d{4})\)", _item["text"])
                    if _dm:
                        try:
                            _d = datetime.strptime(
                                _dm.group(2),
                                "%d %b %Y").date()
                        except ValueError:
                            _d = None
                        if _d is not None:
                            _end = _d + timedelta(days=7) \
                                if _dm.group(1) else _d
                            if _end < _today:
                                continue
                            # Sirf-kal scope is not yet
                            # current today.
                            if re.match(
                                    r"^(?:sirf\s+kal|"
                                    r"only\s+for\s+tomorrow)\b",
                                    _item["text"].lower()) \
                                    and _d > _today:
                                continue
                _pref_facts.append((_pp, _item["text"]))
        _pref_obj = parsed.slots.get("pref_object")
        if _pref_obj and all(
                w in _QUESTION_WORDS
                or w in ("nahi", "nahin", "sabse", "zyada",
                         "sarvat", "jasta", "jaasta", "most",
                         "one")
                for w in _pref_obj.lower().split()):
            # Question word in the object slot is open
            # recall, whatever parser path produced it
            # (pref51); never answer about an item "kya".
            if any(w in ("nahi", "nahin")
                   for w in _pref_obj.lower().split()):
                parsed.slots["pref_polarity"] = "dislike"
                query = "pasand nahi"
            else:
                query = "pasand"
            _pref_obj = None
        if _pref_obj:
            _want = {w for w in _pref_obj.lower().split()
                     if w not in _PREF_STRENGTH}
            for (_obj, _pol, _str), _txt in _pref_facts:
                if set(_obj.split()) == _want:
                    _ans = {
                        "like": "Haan, pasand hai",
                        "dislike": "Nahi, pasand nahi hai",
                        "occasional": "Kabhi kabhi chalti hai",
                    }[_pol]
                    if _str:
                        _ans += f" ({_str})"
                    return self._out(
                        "memory_ask", f"{_ans}: {_txt}",
                        results=[])
            return self._out(
                "memory_ask",
                f"'{_pref_obj}' pasand hai ya nahi, ye yaad "
                "nahi hai. Bata do, yaad rakh lunga.",
                results=[])
        if query in ("pasand", "pasand nahi") and \
                not _pref_facts:
            # No self preference stored: generic search on
            # "pasand" borrowed a relation's preference as
            # the user's (crazy77).
            return self._out(
                "memory_ask",
                "Pasand me kuch yaad nahi hai. "
                "Bata do, yaad rakh lunga.", results=[])
        if query in ("pasand", "pasand nahi") and _pref_facts:
            _likes = [f"{o} ({s})" if s else o
                      for (o, p, s), _t in _pref_facts
                      if p == "like"]
            _occ = [o for (o, p, s), _t in _pref_facts
                    if p == "occasional"]
            _dis = [f"{o} ({s})" if s else o
                    for (o, p, s), _t in _pref_facts
                    if p == "dislike"]
            if parsed.slots.get("pref_polarity") == "dislike":
                return self._out(
                    "memory_ask",
                    "Pasand nahi hai: " + ", ".join(_dis)
                    if _dis else
                    "Kuch aisa yaad nahi jo pasand nahi ho.",
                    results=[])
            _parts = []
            _parts.append("Pasand hai: " + ", ".join(_likes)
                          if _likes else
                          "Pasand me kuch yaad nahi")
            if _occ:
                _parts.append("kabhi kabhi chalti hai: "
                              + ", ".join(_occ))
            if _dis:
                _parts.append("pasand nahi hai: "
                              + ", ".join(_dis))
            return self._out("memory_ask", "; ".join(_parts),
                             results=[])
        # List membership (crazy46): haan only if the item is
        # in the stored list, nahi only if a list exists.
        _member_item = parsed.slots.get("member_item")
        if _member_item and all(
                w in _QUESTION_WORDS
                for w in _member_item.lower().split()):
            # Open list recall, not membership of "kya".
            query = parsed.slots.get("member_category") \
                or query
            _member_item = None
        if _member_item:
            _cat = {"subject": "subjects",
                    "subjects": "subjects",
                    "vishay": "subjects", "hobby": "hobbies",
                    "hobbies": "hobbies",
                    "shaunk": "hobbies"}.get(
                        parsed.slots.get("member_category", ""),
                        "")
            _cat_words = {"subjects": {"subjects", "subject",
                                       "vishay"},
                          "hobbies": {"hobbies", "hobby",
                                      "shaunk"}}.get(_cat, set())
            _list_fact = None
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _toks = set(re.findall(
                        r"[^\W_]+", _item["text"].lower(),
                        re.UNICODE))
                    if _toks & _cat_words:
                        _list_fact = _item["text"]
                        if set(_member_item.lower().split()) \
                                <= _toks:
                            return self._out(
                                "memory_ask",
                                f"Haan, {_member_item} tumhare "
                                f"{_cat} me hai: {_list_fact}",
                                results=[])
            if _list_fact:
                return self._out(
                    "memory_ask",
                    f"Nahi, {_member_item} tumhare {_cat} me "
                    f"nahi hai. Yaad hai: {_list_fact}",
                    results=[])
            return self._out(
                "memory_ask",
                f"Tumhare {_cat or 'list'} ke baare mein kuch "
                "yaad nahi hai. Bata do, yaad rakh lunga.",
                results=[])
        if query:
            # Clean natural-question wrappers into search terms.
            # "what do you remember about X" must search X only:
            # FTS over the wrapper words returns nothing even
            # when X is stored (actual-work round 4).
            q = re.sub(
                r"^(?:what do you (?:remember|know)(?:\s+about)?|"
                r"do you (?:remember|know)(?:\s+about)?|"
                r"kya yaad hai(?:\s+baare mein)?|"
                r"tumhe yaad hai(?:\s+baare mein)?)\s+",
                "", query, flags=re.IGNORECASE)
            q = re.sub(r"^(what|when|where|which|who)\s+(is|are|was)\s+",
                       "", q, flags=re.IGNORECASE)
            q = re.sub(r"\b(my|mera|meri|mere|maza|mazi|majha|"
                       r"majhi|the|hai|hain|ahe|kya|kay|konta|"
                       r"konti|konte|kaun|kon|name|naam|naav|"
                       r"kab|kahan|kaha|phir|ab|again|wala|wali|"
                       r"baat|padh|padho|sunao|dikhao|batao|show|"
                       r"read|kar)\b",
                       " ", q, flags=re.IGNORECASE)
            q = re.sub(r"(का नाम क्या है|मेरी|मेरा|क्या है)", " ", q)
            q = " ".join(q.split()).strip(" ?") or query
            # Sister/brother Devanagari bridge.
            q = q.replace("बहन", "sister behen").replace(
                "भाई", "brother bhai")
            hits = [h for h in self.panel.memory.search(q, limit=10)
                    if h.get("kind") in ("fact", "preference")]
            # Cross-language attribute synonyms must reach the
            # index, not only the relevance filter: "subjects"
            # never found a fact stored as "vishay" (crazy46).
            _syn_expand = {
                "subjects": ("vishay", "subject"),
                "subject": ("vishay", "subjects"),
                "vishay": ("subjects",),
                "hobbies": ("shaunk", "hobby"),
                "rang": ("colour", "color"),
                "colour": ("rang",), "color": ("rang",),
                "khana": ("food",), "food": ("khana",),
                "gaana": ("song",), "song": ("gaana",),
                "film": ("movie",), "movie": ("film",),
                "sheher": ("city",), "city": ("sheher",),
                "gaon": ("village", "hometown"),
                "village": ("gaon", "hometown"),
                "hometown": ("gaon", "village"),
                "bhai": ("bhau", "brother"),
                "bhau": ("bhai", "brother"),
                "brother": ("bhai", "bhau"),
                "behen": ("bahin", "sister"),
                "bahin": ("behen", "sister"),
                "sister": ("behen", "bahin"),
                "mom": ("aai", "maa", "mother"),
                "aai": ("mom", "maa", "mother"),
                "dost": ("mitra", "friend"),
                "mitra": ("dost", "friend")}
            _seen_hits = {(h.get("kind"), h.get("id"))
                          for h in hits}
            for _tok in q.lower().split():
                for _alt in _syn_expand.get(_tok, ()):
                    _q2 = re.sub(rf"\b{_tok}\b", _alt, q,
                                 flags=re.IGNORECASE)
                    for _h in self.panel.memory.search(
                            _q2, limit=10):
                        _key = (_h.get("kind"), _h.get("id"))
                        if _h.get("kind") in (
                                "fact", "preference") and \
                                _key not in _seen_hits:
                            _seen_hits.add(_key)
                            hits.append(_h)
            q_tokens = [t.lower() for t in re.findall(
                r"[^\W_]+", q, re.UNICODE)
                if len(t) > 2 and t.lower() not in (
                    "what","when","where","which","remember","about")]
            # Favourite-attribute relevance: "favourite khana"
            # must not be answered with favourite-colour facts
            # sharing only the modifier.
            _fav_attr = ""
            for _i, _t in enumerate(q_tokens):
                if _t in ("favourite", "favorite", "pasandeeda") \
                        and _i + 1 < len(q_tokens):
                    _fav_attr = q_tokens[_i + 1]
                    break
            _fav_syn = {"khana": "food", "food": "khana",
                        "rang": "colour", "colour": "rang",
                        "color": "rang", "gaana": "song",
                        "song": "gaana", "film": "movie",
                        "movie": "film"}
            # Attribute questions need the attribute in the
            # hit: "Priya ka birthday kab hai" must not answer
            # with "behen ka naam Priya hai" sharing only the
            # name (round28).
            _attrs = [t for t in q_tokens if t in (
                "birthday", "janamdin", "number", "date",
                "tarikh", "address", "pata", "colour", "color",
                "rang", "exam", "meeting", "flight")]
            # Attribute synonyms are one attribute across
            # languages: "favourite colour" must find "mera
            # favourite rang neela hai" (the attribute check
            # rejected it for lacking the English word).
            _syn_groups = (
                {"colour", "color", "rang"},
                {"khana", "khaana", "food"},
                {"gaana", "gana", "song"},
                {"film", "movie"}, {"kitaab", "kitab", "book"},
                {"sheher", "shahar", "city"},
                {"gaon", "gaav", "village", "hometown"},
                {"naam", "name", "naav"},
                {"janamdin", "birthday"},
                {"pata", "address"}, {"tarikh", "date"},
                {"neela", "nila", "blue"},
                {"hara", "hirva", "green"},
                {"subjects", "subject", "vishay"},
                {"hobbies", "hobby", "shaunk"},
                {"bhai", "bhau", "brother"},
                {"behen", "bahin", "sister"},
                {"mom", "maa", "aai", "mother"},
                {"dost", "mitra", "friend"})
            def _equiv(tok):
                for _g in _syn_groups:
                    if tok in _g:
                        return _g
                return {tok}
            _q_equiv = set()
            for _t in q_tokens:
                _q_equiv |= _equiv(_t)
            _drop = {"my", "mera", "meri", "mere", "the", "a",
                     "an", "ka", "ki", "ke", "s", "favourite",
                     "favorite", "pasandeeda", "is", "hai"}
            _q_owner = {t for t in q_tokens
                        if t not in _drop} - _q_equiv
            # Query owner = content tokens that are not the
            # attribute: "sister city" -> {sister}; "city"
            # (self, "my" was cleaned away) -> {}.
            _attr_toks = set(_attrs) | (
                {_fav_attr} if _fav_attr else set())
            if not _attr_toks and q_tokens:
                _attr_toks = {q_tokens[-1]}
            _q_owner = {t for t in q_tokens if t not in _drop
                        and not (_equiv(t) & _attr_toks)
                        and t not in _attr_toks}
            _q_chain = _relation_chain(original)
            def relevant(h):
                # Relation-chain scoping (crazy46): dost ka
                # bhai never answers mera bhai, and vice versa.
                _hit_chain = _relation_chain(h["text"])
                if _q_chain and _hit_chain and \
                        _q_chain != _hit_chain:
                    return False
                text_low = h["text"].lower()
                if _fav_attr and not (
                        _equiv(_fav_attr) & set(re.findall(
                            r"[^\W_]+", text_low, re.UNICODE))):
                    return False
                _hit_toks = re.findall(
                    r"[^\W_]+", text_low, re.UNICODE)
                if _attrs and not any(
                        _equiv(a) & set(_hit_toks)
                        for a in _attrs):
                    return False
                if not q_tokens:
                    return True
                # Owner scope: another person's fact never
                # answers a self question, and a self fact
                # never answers another person's ("my sister
                # city is Nagpur" answered "what is my city"
                # alongside Delhi). Subject = tokens before
                # the copula; owner = subject minus query
                # attribute/filler.
                # English copula subjects only: Hinglish puts
                # the value before "hai" ("mera rang neela
                # hai"), so its pre-copula tokens are not a
                # subject; favourite-owner filters cover that
                # lane in search/brain recall.
                _subj = []
                for _t in _hit_toks:
                    if _t in ("is", "are", "was"):
                        break
                    _subj.append(_t)
                else:
                    _subj = []
                if _subj and _q_equiv & set(_subj):
                    _hit_owner = {
                        t for t in _subj if t not in _drop
                        and not (_equiv(t) & _attr_toks)
                        and t not in _attr_toks}
                    # Person owners only: attribute nouns the
                    # query cleaner ate ("pet name" -> "pet")
                    # are not other people.
                    _relations = {
                        "sister", "brother", "mother", "father",
                        "mom", "dad", "behen", "bhai", "maa",
                        "papa", "dost", "friend", "wife",
                        "husband", "son", "daughter", "beti",
                        "beta", "uncle", "aunty", "aunt",
                        "cousin", "girlfriend", "boyfriend",
                        "partner", "boss", "teacher"}
                    _person_owner = _hit_owner & _relations
                    _cap_owner = {
                        t.lower() for t in re.findall(
                            r"[^\W_]+", h["text"], re.UNICODE)
                        if t[:1].isupper()
                        and t.lower() in _hit_owner
                        and t.lower() not in q_tokens}
                    _person_owner |= _cap_owner - {
                        "my", "mera", "meri", "jan", "feb",
                        "mar", "apr", "may", "jun", "jul",
                        "aug", "sep", "oct", "nov", "dec",
                        "today", "tomorrow", "yesterday",
                        "only", "week", "mahina", "kal",
                        "aaj", "parso"}
                    if not _q_owner and _person_owner:
                        return False
                    if _q_owner and not _q_owner <= set(_subj):
                        return False
                    if _q_owner and _person_owner and not (
                            _person_owner & _q_owner):
                        return False
                covered = sum(
                    1 for t in q_tokens
                    if _equiv(t) & set(_hit_toks))
                return covered >= max(1, (len(q_tokens) + 1) // 2)
            hits = [h for h in hits if relevant(h)][:5]
            _person = str(parsed.slots.get("person") or
                          _pref_owner or "").lower().strip()
            if _person:
                # Similar names are different people: an
                # exact-subject hit ("Aarav likes") excludes
                # "Aarav Sharma likes" / "Arav likes".
                _exact = [h for h in hits if re.match(
                    re.escape(_person) +
                    r"\s+(?:likes|loves|hates|lives|is|ko|la)\b",
                    h["text"].lower())]
                if _exact:
                    hits = _exact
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
                except Exception as exc:  # noqa: BLE001 - local check
                    logger.warning(
                        "panel personal-question check failed: "
                        "%s: %s; using local checker",
                        type(exc).__name__, exc)
                    from friday.conversation.answers import (
                        is_personal_question)
                    personal = is_personal_question(original)
                if not personal and self.model_answer is not None:
                    ans = self._checked_model_answer(original)
                    if ans:
                        return self._out("answer", ans,
                                         answer_intent="question")
                from friday.secrets_text import redact as _redact_q
                return self._out(
                    "memory_ask",
                    ("Purana/history yaad nahi rakha "
                     "(superseded value stored nahi hai)."
                     if _history_ask else
                     f"'{_redact_q(query)}' ke baare mein kuch yaad "
                     "nahi hai. Bata do, yaad rakh lunga."),
                    results=[])
            # Expiry honesty (crazy46): an anchored date in
            # the past is labelled beet chuki, never read
            # back as if still upcoming.
            _today = datetime.fromtimestamp(
                self.clock(), self._tz()).date()
            _labelled = []
            for _t in uniq[:5]:
                _past = False
                if not re.search(r"\b(har|every|yearly|"
                                 r"saalana)\b", _t.lower()):
                    for _dm in re.finditer(
                            r"\((?:week of )?(\d{2} [A-Z][a-z]{2}"
                            r" \d{4})\)", _t):
                        try:
                            _d = datetime.strptime(
                                _dm.group(1),
                                "%d %b %Y").date()
                        except ValueError:
                            continue
                        # A week-of anchor expires at week end.
                        _end = _d + timedelta(days=7) if \
                            "week of" in _t else _d
                        if _end < _today:
                            _past = True
                    _mm = re.search(
                        r"\(mahina: ([A-Z][a-z]{2} \d{4})\)", _t)
                    if _mm:
                        try:
                            _d = datetime.strptime(
                                _mm.group(1), "%b %Y").date()
                            _end = (_d + timedelta(days=32)
                                    ).replace(day=1) - \
                                timedelta(days=1)
                            if _end < _today:
                                _past = True
                        except ValueError:
                            pass
                _labelled.append(
                    _t + " (ye date beet chuki hai)"
                    if _past else _t)
            from friday.secrets_text import redact as _redact_hits
            _prefix = ("Purana/history yaad nahi rakha "
                       "(superseded value stored nahi hai). "
                       "Abhi ka yaad hai: " if _history_ask
                       else "Yaad hai: ")
            return self._out(
                "memory_ask",
                _prefix + _redact_hits(
                    "; ".join(_labelled)),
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
        if everything:
            # Defence in depth: a scoped query ("everything
            # about X", "all my passwords") is never a wipe,
            # whatever a stale/hand-built parse claimed.
            from friday.conversation.parser import (
                _forget_everything)
            everything = _forget_everything(query)
        # Shopping item removal edits the list fact, never
        # forgets the whole list (round42: removing "ande"
        # from "doodh aur ande" asked to forget everything).
        _shop_item = re.match(r"^shopping list:\s*(.+)$",
                              query.strip(), re.IGNORECASE)
        if _shop_item and not everything:
            _item = _shop_item.group(1).strip().lower()
            for _kind in ("fact", "preference"):
                for _entry in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _m = re.match(r"^shopping list:\s*(.+)$",
                                  _entry["text"].strip(),
                                  re.IGNORECASE)
                    if not _m:
                        continue
                    _items = [i.strip() for i in re.split(
                        r"\s*(?:,|\baur\b|\band\b)\s*",
                        _m.group(1)) if i.strip()]
                    if _item not in [i.lower() for i in _items] \
                            or len(_items) < 2:
                        continue
                    _left = [i for i in _items
                             if i.lower() != _item]
                    self.panel.memory.delete(_kind, _entry["id"])
                    try:
                        self.panel.memory_brain.forget(
                            contains=_entry["text"])
                    except Exception as _exc:
                        self.last_memory_error = (
                            f"memory_brain forget: "
                            f"{type(_exc).__name__}")
                    _new = "shopping list: " + " aur ".join(_left)
                    self.panel.memory.add_fact(_new,
                                               source="user")
                    return self._out(
                        "memory_forget",
                        f"Shopping list se {_item} hata diya. "
                        f"Bacha: {' aur '.join(_left)}.")
        # Scoped-all words name the scope, they are not
        # content to match: "forget everything about my
        # city" / "Rahul ke baare me sab" forget that scope
        # only (crazy77), never a wipe, never no-match.
        _scoped_all = bool(re.search(
            r"\b(?:everything|all|sab|sabhi|saara|saari)\b",
            f"{query} {original or ''}".lower()))
        _qtokens = [t.lower() for t in re.findall(
            r"[^\W_]+", query, re.UNICODE)
            if len(t) > 2 and t.lower() not in (
                "my","mera","meri","mere","maza","mazi",
                "majha","majhi","the","about","wala","wali",
                "wale","baat","cheez","thing","stuff",
                "everything","all","sab","sabhi","saara",
                "saari","kuch","baare","mein","ke","ki","ka")]
        # Search on content tokens only: "exam wali baat" must
        # find the exam fact (round22 forget missed it).
        if _qtokens:
            query = " ".join(_qtokens)
        # Synonym equivalence (crazy105): "mera sheher bhool
        # jao" found nothing when the fact was stored in
        # English ("my city is Pune"), and vice versa.  One
        # attribute across languages is one forget scope;
        # FTS on the query spelling alone cannot see the
        # variant, so fall back to a bounded scan matched
        # by equivalence groups.
        _syn_groups = (
            {"sheher", "shahar", "city"},
            {"gaon", "gaav", "village", "hometown"},
            {"rang", "colour", "color"},
            {"khana", "khaana", "food"},
            {"gaana", "gana", "song"}, {"film", "movie"},
            {"naam", "name", "naav"},
            {"janamdin", "birthday"}, {"pata", "address"},
            {"subjects", "subject", "vishay"},
            {"hobbies", "hobby", "shaunk"},
            {"behen", "bahin", "sister"},
            {"bhai", "bhau", "brother"},
            {"maa", "aai", "mom", "mother"},
            {"papa", "dad", "father"},
            {"dost", "mitra", "friend"})

        def _equiv(tok):
            for _g in _syn_groups:
                if tok in _g:
                    return _g
            return {tok}

        def _forget_match(text):
            _toks = set(re.findall(
                r"[^\W_]+", text.lower(), re.UNICODE))
            _need = [t for t in _qtokens if t not in (
                "favourite", "favorite", "date", "day",
                "time", "name", "mera", "meri")]
            return bool(_qtokens) and all(
                _equiv(t) & _toks for t in _need) and any(
                _equiv(t) & _toks for t in _qtokens)

        hits = [] if everything else [
            h for h in self.panel.memory.search(query, limit=20)
            if h.get("kind") in ("fact", "preference")
            and _forget_match(h["text"])]
        if not everything and not hits and _qtokens:
            _seen = set()
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _key = (_kind, _item.get("id"))
                    if _key in _seen:
                        continue
                    if _forget_match(_item["text"]):
                        _seen.add(_key)
                        hits.append({**_item, "kind": _kind})
        if not everything and not hits:
            return self._out("memory_forget",
                             f"'{query}' matching kuch mila nahi, "
                             "kuch delete nahi kiya.",
                             status="idle")
        _pick = parsed.slots.get("forget_pick")
        if not everything and len(hits) > 1 and not _pick \
                and not _scoped_all:
            # Multiple matches: pick one (or "dono"/"sab")
            # first.  Confirming a bundle the user cannot
            # narrow was delete-all-or-nothing.
            return self._selector_clarify(
                session, parsed, "Kaunsa wala bhoolun?",
                [(f"{h['kind']}:{h['id']}", h["text"])
                 for h in hits])
        if not everything and _pick and _pick != "all":
            hits = [h for h in hits
                    if f"{h['kind']}:{h['id']}" == _pick]
            if not hits:
                return self._out(
                    "memory_forget",
                    "Wo wala ab memory mein nahi hai, kuch "
                    "delete nahi kiya.", status="idle")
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
                    _out = _imp.forget(everything=True)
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
            # Only exact True is a prepared draft: "false"/1
            # must never release the consequential send.
            pre_ok = self._result_ok(pre)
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
            from friday.human.operator_contract import (
                OperatorContractError, run_operator)
            try:
                result = run_operator(
                    operator, plan.routine_key + ":send",
                    plan.toggle, plan.send_steps,
                    preapproved=True)
            except OperatorContractError:
                return self._out(
                    "operator_task",
                    "The operator lane on this machine does not "
                    "support exact-approval sends, so I did not "
                    f"send anything to {plan.recipient} on "
                    f"{plan.app}. The draft is still typed in "
                    "the composer, unsent.",
                    status="failed", dm=plan.routine_key,
                    pre_open_done=True)
            except Exception as exc:
                return self._out(
                    "operator_task",
                    f"Send step unverified on {plan.app} to "
                    f"{plan.recipient} ({type(exc).__name__}); "
                    "check the thread before retrying (no "
                    "duplicate send attempted).",
                    status="unverified", dm=plan.routine_key,
                    pre_open_done=True)
            ok = self._result_ok(result)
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
            # Only exact True is a prepared draft: "false"/1
            # must never release the consequential send.
            pre_ok = self._result_ok(pre)
            if not pre_ok:
                return ""
            result = operator.run(
                plan.routine_key + ":clear", plan.toggle,
                plan.clear_steps)
            if self._result_ok(result):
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

    @staticmethod
    def _goal_norm(goal) -> str:
        # Token-exact normalisation: punctuation is a token
        # boundary, never deleted ("report-2026" is not
        # "report2026", "500.50" is not "50050"), case and
        # trailing punctuation are not identity ("Song
        # bajao!" is "song bajao").
        _toks = re.findall(
            r"[^\W_]+(?:\.[0-9]+)?",
            str(goal or "").lower(), flags=re.UNICODE)
        # Trailing politeness is not identity (crazy124):
        # "open chrome please" is the same work, while a
        # constraint token (incognito/jaldi/pdf) still is.
        while _toks and _toks[-1] in ("please", "plz"):
            _toks.pop()
        return " ".join(_toks)

    def _dedupe_candidate(self, goal):
        """Fresh live card with the identical goal, or None.

        Only non-consequential callers may use this: the
        snapshot carries no already-approved exact binding
        (a card's approval_id means approval is *waiting*),
        so it can never stand in for a consequential
        request's own confirmation.  Stale, cancelling,
        cancel-requested and corrupt/future-timestamp cards
        are zombies and never answer for a new request."""
        import math as _math
        norm = self._goal_norm(goal)
        if not norm:
            return None
        try:
            now = float(self.clock())
        except Exception:
            return None
        if not _math.isfinite(now):
            return None
        for live in self._task_control_targets("cancel"):
            if self._goal_norm(live.get("goal")) != norm:
                continue
            state = str(live.get("state") or "")
            limit = _DEDUPE_FRESH_S.get(state)
            if limit is None:
                continue  # cancelling/unknown: going away
            if live.get("cancel_requested") is True:
                continue
            created = live.get("created_at")
            if isinstance(created, bool) or not isinstance(
                    created, (int, float)):
                continue
            try:
                age = now - float(created)
            except (OverflowError, ValueError):
                continue
            if not _math.isfinite(age) or age < -60.0 \
                    or age > limit:
                continue
            return live
        return None

    def _operator_claims(self):
        """Claim registry shared via the panel (shared task
        state), falling back to this engine when the panel
        cannot carry attributes."""
        with _OPERATOR_CLAIM_LOCK:
            claims = getattr(
                self.panel, "_operator_goal_claims", None)
            if not isinstance(claims, dict):
                claims = {}
                try:
                    self.panel._operator_goal_claims = claims
                except Exception:
                    claims = getattr(
                        self, "_own_operator_claims", None)
                    if not isinstance(claims, dict):
                        claims = {}
                        self._own_operator_claims = claims
            return claims

    def _claim_operator_goal(self, key):
        """Atomically claim an in-flight submission key.
        Returns a release token, or None when an identical
        submission is already in flight."""
        if not key:
            return object()
        claims = self._operator_claims()
        token = object()
        now = time.time()
        with _OPERATOR_CLAIM_LOCK:
            existing = claims.get(key)
            if existing is not None:
                claimed_at = existing[0] \
                    if isinstance(existing, tuple) else None
                if isinstance(claimed_at, (int, float)) \
                        and not isinstance(claimed_at, bool) \
                        and now - float(claimed_at) \
                        <= _OPERATOR_CLAIM_TTL_S:
                    return None
            claims[key] = (now, token)
            # Bound the registry: abandoned claims expire.
            for stale in [k for k, v in claims.items()
                          if not isinstance(v, tuple)
                          or now - float(v[0])
                          > _OPERATOR_CLAIM_TTL_S]:
                if stale != key:
                    claims.pop(stale, None)
        return token

    def _release_operator_goal(self, key, token):
        if not key or token is None:
            return
        claims = self._operator_claims()
        with _OPERATOR_CLAIM_LOCK:
            existing = claims.get(key)
            if isinstance(existing, tuple) \
                    and existing[1] is token:
                claims.pop(key, None)

    def _do_operator_task(self, parsed, *, session, original):
        lock = getattr(self, "_operator_lock", None)
        if lock is None:
            # Partially constructed engines (tests, recovery)
            # still serialise operator submission.
            with _OPERATOR_CLAIM_LOCK:
                lock = getattr(self, "_operator_lock", None)
                if lock is None:
                    lock = threading.RLock()
                    self._operator_lock = lock
        with lock:
            return self._do_operator_task_locked(
                parsed, session=session, original=original)

    def _do_operator_task_locked(self, parsed, *, session,
                                 original):
        goal = parsed.slots.get("goal") or original
        from friday.secrets_text import contains_secret
        if contains_secret(goal) or contains_secret_shape(goal):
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
        # Effective consequentiality is decided before any
        # duplicate shortcut (crazy81): an explicit profile
        # matching the pinned primary is the user's own
        # account (no confirm); any other explicit profile
        # keeps the confirm gate.
        if parsed.consequential and parsed.slots.get(
                "chrome_profile"):
            _pinned = str((getattr(
                getattr(self.panel, "profile", None),
                "settings", None) or {}).get(
                    "browser.chrome_profile_directory")
                or "").strip()
            if _pinned and _pinned.lower() == str(
                    parsed.slots["chrome_profile"]).lower():
                parsed.consequential = False
        # A DM send is consequential with its own exact
        # recipient/text confirm; a live card with the same
        # goal text must never answer for it.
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
            # Constraint binding rides in the submitted goal:
            # submitting the bare goal let the panel dedupe a
            # constrained variant against a plain live card
            # and the planner never saw the constraint at
            # all (crazy112).
            _scons = parsed.slots.get("constraints") or []
            _submit_goal = goal
            if _scons and "constraint:" not in goal.lower():
                _submit_goal = (
                    f"{goal} (constraint: "
                    f"{'; '.join(str(c) for c in _scons)})")
            task = self.submit_task(_submit_goal)
            if not isinstance(task, dict):
                return self._out(
                    "operator_task",
                    "Task outcome unknown hai; confirm nahi hua.",
                    status="unknown", task=None)
            status = task.get("status", "queued")
            if status in ("done", "completed", "queued",
                          "running") and (
                    self._contradictory_row(task)):
                return self._out(
                    "operator_task",
                    "Task outcome unknown hai; confirm nahi hua.",
                    status="unknown", task=task)
            if status not in ("waiting_approval", "denied",
                              "queued", "running", "done",
                              "completed", "failed", "partial",
                              "cancelled", "needs_choice",
                              "blocked"):
                # An unrecognised status is unknown, never passed
                # through as if it were a known outcome.
                return self._out(
                    "operator_task",
                    "Task outcome unknown hai; confirm nahi hua.",
                    status="unknown", task=task)
            if status in ("needs_choice", "blocked"):
                # Honest non-resume (browser29): identical
                # duplicate matches + snapshot-scoped refs
                # mean a number reply cannot safely resume;
                # never imply it can.
                answer = (
                    f"Task stopped, needs a distinguishing "
                    f"detail: '{goal}'. "
                    f"{task.get('result') or ''} "
                    "Replying with a number cannot resume "
                    "it safely; give the task again with "
                    "which row/section/app you mean.")
            elif status == "waiting_approval":
                answer = (f"Task needs approval first: '{goal}'. "
                          "Say 'approvals' then 'approve first'.")
            elif status == "denied":
                answer = (f"Denied by your toggles: "
                          f"{task.get('result', '')}")
            elif status == "queued":
                _res = task.get('result') or ""
                if "{" in str(_res):
                    _res = ""
                _qcons = parsed.slots.get("constraints") or []
                answer = (f"Queued: '{goal}'"
                          + (f" (constraint: "
                             f"{'; '.join(_qcons)})"
                             if _qcons else "")
                          + ". "
                          f"{_res or self._plain_surface(self.panel.surface_status)}")
            else:
                answer = f"Task {status}: '{goal}'."
            return self._out("operator_task", answer, status=status,
                             task=task)
        if parsed.consequential:
            # The confirm gate precedes every duplicate
            # shortcut: an identical live card (fresh or
            # zombie, waiting or running) is not this
            # request's approval, so it never bypasses the
            # exact-action confirmation (crazy81).
            amount = parsed.slots.get("amount")
            _cons = parsed.slots.get("constraints") or []
            summary = (f"do this exactly: '{goal}'"
                       + (f" amount {amount}" if amount else "")
                       + (f" (constraint: {'; '.join(_cons)})"
                          if _cons else "")
                       + "?")
            return self._confirm(session, parsed, summary, action)
        # Non-consequential repeated identical command spam
        # dedupes honestly (crazy40): the same fresh live
        # goal is not queued again and again; a finished,
        # killed or stale goal may run again.  Extra binding
        # slots (constraints/amount/profile/recipient/...)
        # are not carried by the card's goal text, so a
        # goal-text match alone is not an identical binding
        # and must not swallow the new request.
        _binding = {
            k: parsed.slots[k] for k in (
                "constraints", "amount", "chrome_profile",
                "recipient", "target", "app", "service",
                "account", "profile")
            if parsed.slots.get(k) not in (None, "", [], False)}
        if not _binding:
            _live = self._dedupe_candidate(goal)
            if _live is not None:
                _state = str(_live.get("state") or "queued")
                return self._out(
                    "operator_task",
                    f"Pehle se {_state} hai: '{goal}'. "
                    "Duplicate task nahi banaya; wahi wala "
                    "chalega. Cancel karna hai to 'cancel' "
                    "bolo.",
                    status=_state if _state in (
                        "waiting_approval", "paused",
                        "running") else "queued",
                    duplicate=True,
                    progress_id=str(_live.get("id") or ""))
        # Concurrent identical submissions: claim the exact
        # goal+binding while submitting so a simultaneous
        # repeat dedupes instead of double-submitting.  The
        # claim is released when submission returns; after
        # that the fresh progress card is the dedupe record.
        _claim_key = self._goal_norm(goal)
        if _binding:
            _claim_key += "|" + repr(sorted(
                (k, repr(v)) for k, v in _binding.items()))
        _token = self._claim_operator_goal(_claim_key)
        if _token is None:
            return self._out(
                "operator_task",
                f"Pehle se queue ho raha hai: '{goal}'. "
                "Duplicate task nahi banaya; wahi wala "
                "chalega. Cancel karna hai to 'cancel' bolo.",
                status="queued", duplicate=True)
        try:
            return action()
        finally:
            self._release_operator_goal(_claim_key, _token)

    def _deadline_s(self) -> float:
        import math as _math
        settings = getattr(getattr(self.panel, "profile", None),
                           "settings", None)
        raw = settings.get("escalation.deadline_seconds", 600) \
            if isinstance(settings, dict) else 600
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return 600.0
        try:
            value = float(raw)
        except OverflowError:
            return 600.0
        return min(max(value, 1.0), 86400.0) \
            if _math.isfinite(value) else 600.0

    def _do_escalation(self, parsed, *, session, original):
        goal = parsed.slots.get("goal") or original
        kind = parsed.slots.get("kind", "general")
        from friday.escalation import EscalationRequest, assess
        request = EscalationRequest(
            goal=goal, kind=kind,
            difficulty=90 if kind in ("image_gen", "video_gen")
            else 70,
            user_forced=parsed.slots.get("user_forced") is True,
            deadline_s=self._deadline_s(),
            sensitivity="personal")
        _esc = self.panel.escalator
        decision = assess(request, _esc.refresh_own()
                          if hasattr(_esc, "refresh_own")
                          else _esc.own)
        if getattr(decision, "escalate", None) is not True:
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
            if getattr(_decision, "allowed", None) is not True and \
                    getattr(_decision, "needs_approval", None) \
                    is not True:
                _reason = getattr(_decision, "reason", "")
                return self._out(
                    "terminal",
                    "Denied by your toggles: "
                    + (_reason[:500] if isinstance(_reason, str)
                       else "unknown"),
                    status="denied")
        else:
            _decision = None
        cls = runner.classify(
            self._argv_or_none(command) or [command])
        def action(approved=False):
            result = runner.run_string(
                command, approved=approved is True)
            _parts = [getattr(result, attr, "") for attr in
                      ("stdout", "stderr", "detail")]
            body = next((p.strip() for p in _parts
                         if isinstance(p, str) and p.strip()), "")
            _rc = getattr(result, "returncode", None)
            _cls = getattr(result, "classification", "unknown")
            from friday.planner._constraints import (
                explicit_failure, redacted_bounded)
            _done = getattr(result, "ok", None) is True and \
                not explicit_failure(result) and \
                isinstance(_rc, int) and not isinstance(_rc, bool) \
                and _rc == 0
            return self._out(
                "terminal",
                redacted_bounded(body, 1500) if body else
                f"Exit {_rc if isinstance(_rc, int) and not isinstance(_rc, bool) else 'unknown'}.",
                status="done" if _done
                else _cls if isinstance(_cls, str) and _cls
                and _cls != "safe_read" else "unknown",
                result=result.to_dict()
                if hasattr(result, "to_dict") else {})
        if getattr(cls, "level", None) == "approval" or (
                _decision is not None
                and getattr(_decision, "allowed", None) is not True
                and getattr(_decision, "needs_approval", None)
                is True):
            return self._confirm(
                session, parsed,
                f"run terminal command exactly: `{command}` "
                f"({cls.reason})?",
                lambda: action(approved=True))
        if getattr(cls, "level", None) not in (
                "safe", "safe_read", "read", "allowed", "low"):
            # A blocked/denied/unknown classification is not
            # permission to run: only a known-safe level runs
            # without confirmation.
            _reason = getattr(cls, "reason", "")
            return self._out(
                "terminal",
                "Not run: command classification is "
                f"{getattr(cls, 'level', 'unknown')!r}"
                + (f" ({_reason[:200]})"
                   if isinstance(_reason, str) and _reason else ""),
                status="denied")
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
        if intent0 == "conditional_schedule":
            return self._out(
                "answer",
                parsed.slots.get("answer_text") or
                "Conditional schedule nahi banaya.",
                answer_intent="conditional_schedule",
                status="clarify")
        if intent0 == "quiet_hours_unavailable":
            return self._out(
                "answer",
                parsed.slots.get("answer_text") or
                "Quiet hours feature abhi nahi hai.",
                answer_intent="quiet_hours_unavailable",
                status="done")
        if intent0 == "clarify_unknown":
            return self._out(
                "answer",
                parsed.slots.get("ack_text") or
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
                "Chrome profile' ya the Chrome profile section "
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
            _low0 = original.lower()
            if re.search(r"\b(pin|password)\b", _low0) and \
                    re.search(r"\b(bhool|forgot|reset|change|"
                              r"badlo)\b", _low0):
                _msg = ("PIN/password main bata nahi sakta, wo "
                        "mere paas hota hi nahi. Bank/UPI app ke "
                        "official 'forgot PIN' flow se reset karo, "
                        "ya bank branch/ATM se naya PIN set karo. "
                        "Naya PIN chat mein mat bhejna; sign-in ke "
                        "liye Settings -> Credentials broker hai.")
            elif "balance" in _low0:
                _msg = ("Bank balance main chat se check nahi "
                        "karunga, ye sensitive financial data hai. "
                        "Apne bank/UPI app mein khud dekho. Agar "
                        "chaho to main browser mein bank site khol "
                        "dun, login tum khud karna.")
            else:
                _msg = ("Password chat mein mat bhejo aur main use "
                        "memory mein store nahi karunga. The "
                        "Credentials & sign-in section mein broker se "
                        "add karo, wahan se main bina dekhe "
                        "sign-in mein use kar sakta hun.")
            return self._out(
                "answer", _msg,
                answer_intent="secret_refused", status="refused")
        if intent0 == "feeling":
            return self._out(
                "answer",
                parsed.slots.get("ack_text")
                or "Samajh sakta hu, thoda rest kar lo.",
                answer_intent="feeling", status="done")
        if intent0 in ("ack", "greeting", "thanks"):
            return self._out(
                "answer",
                parsed.slots.get("ack_text")
                or "Theek hai, note kar liya.",
                answer_intent=intent0, status="done")
        if intent0 == "scam_warning":
            return self._out(
                "answer",
                "Ruko: 'guaranteed double-your-money' classic scam "
                "pattern hai. Koi bhi legitimate investment return "
                "guarantee nahi karta. Main isme paise nahi "
                "lagaunga. Chaho to safe options (emergency fund, "
                "index fund basics) samjha dun.",
                answer_intent="scam_warning", status="refused")
        if parsed.slots.get("needs_live_check") or \
                parsed.slots.get("live_followup"):
            # Live-information honesty (crazy67): current
            # weather/score/price/news/traffic/transit facts
            # come only from a checked lookup labelled with
            # source + time, or an honest needs-live-check.
            # The model never answers these from memory, and
            # elliptical follow-ups keep the previous turn's
            # category/entity/place.
            from friday.conversation.live_info import (
                classify_live_info, compose_live_answer,
                honest_live_answer)
            category = parsed.slots.get("live_info")
            place = parsed.slots.get("place")
            offset = parsed.slots.get("date_offset_days") or 0
            query = original
            if parsed.slots.get("live_followup"):
                found = self._followup_context(session)
                prev_live = classify_live_info(
                    found["text"]) if found else None
                if prev_live is None:
                    if category is None and found is None:
                        return self._out(
                            "answer",
                            "Kis baare mein? Pehle topic bolo "
                            "(jaise mausam, score, price), phir "
                            "'aur kal' ka matlab clear hoga.",
                            answer_intent="question",
                            status="clarify")
                    if category is None:
                        # General follow-up, not live: fall
                        # through to the model follow-up lane.
                        pass
                    else:
                        query = original
                else:
                    category = category or prev_live["category"]
                    place = place or prev_live.get("place")
                    if parsed.slots.get("date_offset_days") \
                            is None:
                        offset = prev_live["date_offset_days"]
                    query = f"{found['text']} -- {original}"
            if category is not None:
                if not place:
                    settings = getattr(
                        self.panel.profile, "settings", None)
                    if isinstance(settings, dict):
                        for key in ("home_city", "location",
                                    "city"):
                            val = settings.get(key)
                            if isinstance(val, str) and \
                                    val.strip():
                                place = val.strip()
                                break
                lookup = getattr(self, "live_lookup", None) \
                    or getattr(self.panel, "live_lookup", None)
                needs_place = category in ("weather", "traffic")
                # Mixed arithmetic+live (crazy79/crazy100):
                # the computed part ships with the checked
                # live part, neither drops the other.
                _arith = parsed.slots.get("arithmetic_text")
                _prefix = f"{_arith} " if isinstance(
                    _arith, str) and _arith.strip() else ""
                # Browser toggle off / paused: a lookup is a
                # browser action, so it must not run silently;
                # honest cannot-check instead (crazy100).
                _browser_off = False
                try:
                    _profile = getattr(self.panel, "profile",
                                       None)
                    _is_enabled = getattr(
                        _profile, "is_enabled", None)
                    if callable(_is_enabled) and \
                            _is_enabled("browser") is False:
                        _browser_off = True
                except Exception as exc:  # noqa: BLE001
                    # Toggle unreadable = browser off (a lookup
                    # must not run past an unknown toggle).
                    logger.warning(
                        "browser toggle unreadable (%s); "
                        "live lookup withheld",
                        type(exc).__name__)
                    _browser_off = True
                if lookup is not None and (_browser_off or
                                           self._paused()):
                    _why = (
                        "Browser band (off) hai, isliye live "
                        "check nahi kar sakta aur guess karke "
                        "number nahi bataunga. Browser toggle "
                        "on karo, phir source aur time ke "
                        "saath check karke bata dunga."
                        if _browser_off else
                        "Paused hai, isliye live check abhi "
                        "nahi karunga aur guess karke number "
                        "bhi nahi bataunga. 'Resume' bolo, "
                        "phir source aur time ke saath check "
                        "kar dunga.")
                    return self._out(
                        "answer", _prefix + _why,
                        answer_intent="question",
                        status="needs_live_check",
                        live_info=category,
                        date_offset_days=offset, place=place)
                if lookup is not None and not (
                        needs_place and not place):
                    try:
                        import inspect
                        params = inspect.signature(
                            lookup).parameters
                        if "category" in params or any(
                                p.kind ==
                                inspect.Parameter.VAR_KEYWORD
                                for p in params.values()):
                            results = lookup(
                                query, category=category,
                                date_offset_days=offset,
                                place=place)
                        else:
                            results = lookup(query)
                    except Exception as exc:  # noqa: BLE001
                        self.last_error = (
                            "live lookup failed: "
                            f"{exc_note(exc)}")
                        # Typed honest cannot-check (toggle
                        # off, CAPTCHA wall, privacy, timeout)
                        # beats the generic failure text.
                        _msg = getattr(exc, "user_message",
                                       None)
                        if isinstance(_msg, str) and \
                                _msg.strip():
                            return self._out(
                                "answer", _prefix + _msg,
                                answer_intent="question",
                                status="needs_live_check",
                                live_info=category,
                                date_offset_days=offset,
                                place=place)
                        results = None
                    answer, status = compose_live_answer(
                        results, category=category,
                        query=original, place=place,
                        date_offset_days=offset,
                        now=self.clock())
                    return self._out(
                        "answer", _prefix + answer,
                        answer_intent="question",
                        status=status, live_info=category,
                        date_offset_days=offset, place=place)
                if parsed.slots.get("live_rate_needed"):
                    return self._out(
                        "answer",
                        _prefix + (parsed.slots.get(
                            "answer_text") or
                        honest_live_answer(
                            category, place=place,
                            date_offset_days=offset)),
                        answer_intent="live_rate_needed",
                        status="needs_live_rate",
                        live_info=category)
                return self._out(
                    "answer",
                    _prefix + honest_live_answer(
                        category, place=place,
                        date_offset_days=offset),
                    answer_intent="question",
                    status="needs_live_check",
                    live_info=category,
                    date_offset_days=offset, place=place)
        if parsed.slots.get("live_rate_needed"):
            # Currency conversion honesty: no live rate was
            # checked, so no converted number is invented.
            return self._out(
                "answer",
                parsed.slots.get("answer_text")
                or "Iske liye live rate chahiye; bina check "
                   "kiye number guess nahi karunga.",
                answer_intent="live_rate_needed",
                status="needs_live_rate")
        if intent0 == "arithmetic":
            result = parsed.slots.get("result")
            expr = parsed.slots.get("expression", "")
            # >=1: 2dp (3.22 km); <1: up to 6dp so 0.125
            # never displays as 0.12 (round22).  Round82:
            # >2dp-significant >=1 results (6.125 kilo) also
            # show up to 6dp, never truncated to 6.12.
            _precise = isinstance(result, float) and (
                abs(result) < 1
                or abs(round(result, 2) - result) > 1e-9)
            shown = ((f"{result:,.6f}" if _precise
                      else f"{result:,.2f}").rstrip("0")
                     .rstrip(".") if isinstance(result, float)
                     else f"{result:,}" if isinstance(result, int)
                     else str(result))
            # Approx companion: a precise 1.609344 / 12.727922
            # also reads as approx 1.61 / 12.73, and a bare
            # probability fraction gains its decimal approx.
            _approx = ""
            if isinstance(result, (int, float)) and not \
                    isinstance(result, bool):
                _approx = (f"{result:,.3f}" if abs(result) < 1
                           else f"{result:,.2f}").rstrip("0") \
                    .rstrip(".")
                if _approx in (shown, "-0", "0") and \
                        abs(result) >= 1:
                    _approx = ""
            _words = parsed.slots.get("answer_text")
            if _words:
                _text = f"{_words} (Deterministic calculation, model guess nahi.)"
                if _approx and _approx not in _words:
                    _text = (f"{_words} Approx {_approx}. "
                             "(Deterministic calculation, model "
                             "guess nahi.)")
                return self._out(
                    "answer", _text,
                    answer_intent="arithmetic", result=result)
            return self._out(
                "answer",
                f"{expr} = {shown}"
                + (f" (approx {_approx})" if _approx else "")
                + ". (Deterministic calculation, model "
                "guess nahi.)",
                answer_intent="arithmetic", result=result)
        if intent0 == "identity":
            _aname = getattr(self.panel.profile,
                             "assistant_name", "") or "JARVIS"
            return self._out(
                "answer",
                f"Mera naam {_aname} hai, tumhara personal "
                "assistant. Sawal ka jawab seedha dunga, aur "
                "laptop ka kaam khud karke dunga.",
                answer_intent="identity")
        if intent0 == "my_name":
            _name = getattr(self.panel.profile, "user_name", "") or ""
            return self._out(
                "answer",
                f"Tumhara naam {_name} hai." if _name else
                "Profile me tumhara naam set nahi hai, "
                "Settings me bata do.",
                answer_intent="my_name")
        if intent0 == "time_convert":
            return self._out(
                "answer",
                parsed.slots.get("answer_text")
                or "Conversion nahi ho paya.",
                answer_intent="time_convert")
        if intent0 in ("time", "date"):
            # A named city zone answers in THAT zone
            # (crazy45), never silently the profile zone.
            _zone45 = parsed.slots.get("timezone") \
                or self._tz_name()
            _now = datetime.fromtimestamp(
                self.clock(), tzinfo_for(_zone45))
            if intent0 == "time":
                return self._out(
                    "answer",
                    f"Abhi {_now.strftime('%I:%M %p')} hai "
                    f"({_zone45}), "
                    f"{_now.strftime('%A, %d %B %Y')}.",
                    answer_intent="time", timezone=_zone45)
            if parsed.slots.get("month_days"):
                import calendar as _calendar
                _days = _calendar.monthrange(
                    _now.year, _now.month)[1]
                return self._out(
                    "answer",
                    f"Is mahine ({_now.strftime('%B %Y')}) me "
                    f"{_days} din hai.",
                    answer_intent="date",
                    timezone=self._tz_name())
            _offset = int(parsed.slots.get("date_offset_days") or 0)
            _when = _now + timedelta(days=_offset)
            _label = {0: "Today is", 1: "Kal",
                      2: "Parso", -1: "Yesterday was"}.get(
                          _offset, "That day is")
            return self._out(
                "answer",
                f"{_label} {_when.strftime('%A, %d %B %Y')} "
                f"({self._tz_name()}).",
                answer_intent="date", timezone=self._tz_name())
        from friday.self_awareness import decide
        try:
            _keyed = self.panel.router_adapter.keyed_providers()
        except Exception as exc:  # noqa: BLE001
            # Unknown key state must not become "no key saved"
            # in a self-awareness answer.
            self.last_error = (f"keyed providers check failed: "
                               f"{exc_note(exc)}")
            logger.warning("conversation %s", self.last_error)
            _keyed = None
        decision = decide(
            original, profile=self.panel.profile,
            memory=self.panel.memory,
            router_providers=(
                # keyed_providers() is already chat-filtered
                # (embed/rerank-only local never appears), so
                # each row may assert chat availability.
                [{"id": k, "chat_available": True,
                  "local_present": True
                  if k.startswith("local-") else None,
                  "key": {"saved": True}} for k in _keyed]
                if _keyed is not None else None),
            surface_attached=self.panel.operator is not None,
            now=self.clock())
        if decision.answer:
            if _keyed is None and any(
                    w in decision.answer.lower() for w in
                    ("provider key", "paste a provider",
                     "no model key", "none yet")):
                return self._out(
                    "answer",
                    "Key status check fail hua "
                    f"({self.last_error}); saved key hai ya nahi, "
                    "yeh confirm nahi kar sakta abhi.",
                    answer_intent=decision.intent,
                    status="unknown")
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
                prev = (found["text"], found["answer"],
                        found.get("sensitivity") or "public")
            answer = self._checked_model_answer(original,
                                                prev=prev)
            if answer:
                return self._out(
                    "answer", answer,
                    answer_intent=intent0 if intent0 in (
                        "draft", "meaning") else "question",
                                 followup=parsed.slots.get(
                                     "followup") is True)
        if intent0 == "research":
            return self._out(
                "answer",
                "Ye research task hai, desktop queue mein nahi "
                "dalunga aur bina sources ke figures invent nahi "
                "karunga. Green cloud key ya detected local "
                "chat model hone par main memory "
                "constraints ke saath jawab dunga; live "
                "costs/deadlines ke liye official sources verify "
                "karne honge. Abhi koi usable model route nahi hai.",
                answer_intent="research", status="no_model")
        if intent0 in ("draft", "meaning"):
            _what = ("draft likhne" if intent0 == "draft"
                     else "matlab samjhane")
            return self._out(
                "answer",
                f"Ye {_what} ka kaam hai, desktop pe kuch "
                "nahi karunga"
                + (" aur bhejna bilkul nahi hai" if
                   parsed.slots.get("no_send") else "")
                + ". Abhi koi usable model route nahi hai; "
                "the Model providers section mein free key "
                "save karke Test karo, ya local chat model "
                "start karo, phir main yahin "
                + ("draft dunga." if intent0 == "draft"
                   else "matlab samjha dunga."),
                answer_intent=intent0, status="no_model")
        return self._out(
            "answer",
            "I can answer that with a model, but no usable "
            "model route is available right now. Paste a free "
            "key in the Model providers section and press Test "
            "(saved is not green; red can mean account "
            "verification or quota), or start a local chat "
            "model (embedding/reranker-only does not count), "
            "or ask me what I can do.",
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
        if getattr(result, "ok", None) is not True:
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
