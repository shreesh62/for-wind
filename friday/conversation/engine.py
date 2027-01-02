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
from friday.re_gate import GatedRe as _GatedRe

# Shared compiled-pattern cache + long-text gates (see
# friday/re_gate.py), same as parser/desktop/secrets:
# this lane's ~600 regex call sites ran plain re.*,
# thrashing the stdlib 512-entry cache against the
# other panel lanes' inventories on every command and
# rescanning long pastes ungated (run49-fix-c).
re = _GatedRe(re)  # type: ignore[assignment]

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
    r"ho kar|ho kara|barobar|barobar ahe|बरोबर|sahi|sahi hai|"
    r"thik ahe|pakka|haan ji|ji haan|okay do it|ok do it|"
    r"ji kar do|haan bilkul|karun tak|ho jaau de|"
    r"theek hai kar do|thik hai kar do|"
    r"ho nakki|nakki kar|nakki|chalega kar do|"
    # Crazy287: ho-chalel/chalel-kar (Devanagari canonical
    # chalel karo) and haan-pakka-kar-do are clear yes.
    r"ho chalel|chalel kar|chalel karo|"
    r"haan pakka kar do|pakka kar do|"
    r"please do|do it|yes,? do it|haan,? bhej do)"
    r"(?:\s+please)?[.!]?", re.IGNORECASE)
_CLEAR_NO = re.compile(
    r"(?:no|nahi|nahin|no thanks|no thank you|nahi thanks|"
    r"mat karo|nahi,? mat karo|no,? don'?t|don'?t|"
    r"nahi karo|nahin karo|nako|nako karu|nahi nako|nako re|"
    r"rehne do|chhodo|chhod do|deny|not now|abhi nahi|"
    # Crazy287: nahi-rehne-do/naka-karu/thamb-nako-karu
    # are clear no in confirm context.
    r"nahi rehne do|naka karu|naka|thamb nako karu|"
    r"thamb nako|"
    r"koi baat nahi|nahi chahiye|nahin chahiye|"
    r"nahi karna(?: hai)?|nahin karna|mat karna|"
    r"never ?mind|forget it|leave it)"
    r"(?:\s+(?:please|yaar|jarvis|bhai))?[.!]?", re.IGNORECASE)
# Answer-lane intents that are explicit new instructions, not
# read-only interruptions: they supersede a pending confirm
# instead of being answered beside it while it stays alive to
# hijack the next command (fix87).
_ACTION_ANSWER = {"negated_noop", "research", "draft"}

# --- secret-compound decomposition (suite24 fix B) ----------
# A compound whose one clause asks to remember a secret
# ("remember that my locker code is <value>") beside a benign
# clause ("remind me in 45 seconds to stretch", either order)
# must not lose the benign part to the whole-text secret
# refusal, and must never store/repeat/queue the secret part.
# The splitter below is deliberately conservative: explicit
# clause boundaries only, the secret clause must be a
# remember/store head or a plain secret statement (never a
# send/type/use action on the secret, never a multi-word
# phrase-family value that could span the conjunction), and
# every benign clause must parse as a clear standalone intent
# (never an anaphoric fragment like "note it" that could
# refer to the secret). Anything else keeps the whole-text
# refusal exactly as before.
_SECRET_CLAUSE_SEP = re.compile(
    r"\s*(?:;|(?<=[.!?])\s+"
    r"|,?\s+(?:and|aur|ani|aani|phir|then|mag|nantar|but|"
    r"lekin)\s+"
    r"|,\s*(?:and|aur|ani|aani|phir|then|mag|nantar|but|"
    r"lekin|pan)\s+"
    r"|,\s+)\s*", re.IGNORECASE)
_SECRET_REMEMBER_HEAD = re.compile(
    r"\b(?:remember|yaad\s+rakho|yaad\s+rakhna|"
    r"note\s+(?:kar|karo|kar\s+lo|my|that|this)|"
    r"save\s+(?:my|this|it|kar)|store\s+(?:my|this|it)|"
    r"likh\s+lo|dhyaan\s+me\s+rakho|dimag\s+me\s+rakho|"
    r"lakshat\s+thev)\b", re.IGNORECASE)
_SECRET_CLAUSE_ACTION = re.compile(
    r"\b(?:send|bhejo|bhej|share|forward|type|enter|"
    r"batao|bata\s+do|tell|post|upload|login|sign\s+in|"
    r"use\s+(?:karo|kar|it|this)|"
    r"write\s+(?:it|this|in|into)|likho)\b", re.IGNORECASE)
# Multi-word / multi-group values can span a conjunction, so
# a following clause might be the rest of the value rather
# than independent benign work: never decompose these.
_SECRET_PHRASE_FAMILY = re.compile(
    r"\b(?:seed|mnemonic|passphrase|recovery\s+phrase|"
    r"(?:backup|recovery)\s+codes)\b", re.IGNORECASE)
_BENIGN_ANAPHORIC = re.compile(
    r"^(?:(?:note|save|store|remember|yaad\s+rakho)\s+"
    r"(?:it|that|this|ye|yeh|wo|woh)"
    r"(?:\s+(?:please|karo|kar\s+do))?$"
    r"|(?:type|write|send|use|enter|paste|copy|bhejo|"
    r"likho)\s+(?:it|that|this|ye|yeh|wo|woh)\b)",
    re.IGNORECASE)
_BENIGN_CLAUSE_INTENTS = {
    "schedule_create", "schedule_list", "schedule_cancel",
    "schedule_edit", "memory_remember", "memory_ask",
    "memory_list", "operator_task", "answer", "status",
    "help", "toggle_status", "key_status", "ability_list",
    "ability_status", "briefing", "chrome_profile_status",
    "terminal"}
# Wording avoids label+value shapes so downstream redactors
# do not mangle the note itself.
SECRET_COMPOUND_NOTE = (
    "Lekin us hisse ko maine repeat, store ya queue nahi "
    "kiya. Codes credential broker (the Credentials & "
    "sign-in section) mein rakho; wahan se main bina "
    "dekhe use kar sakta hun.")


def split_secret_compound(text):
    """Benign-clause text of a secret+benign compound, or
    None when the whole text must keep the secret refusal.

    The returned text contains no secret clause and is safe
    to dispatch as a standalone command; the caller reports
    the secret part as refused beside its outcome."""
    if not isinstance(text, str) or not text.strip():
        return None
    from friday.secrets_text import contains_secret
    clauses = [c.strip(" .!?")
               for c in _SECRET_CLAUSE_SEP.split(text.strip())]
    clauses = [c for c in clauses if c]
    if len(clauses) < 2 or len(clauses) > 8:
        return None
    benign, secret_seen = [], False
    for clause in clauses:
        if contains_secret(clause) or \
                contains_secret_shape(clause):
            if _SECRET_PHRASE_FAMILY.search(clause) or \
                    _SECRET_CLAUSE_ACTION.search(clause):
                return None
            part = parse(clause)
            if not (_SECRET_REMEMBER_HEAD.search(clause)
                    or part.intent == "memory_remember"
                    or part.slots.get("answer_intent")
                    == "secret_refused"):
                return None
            secret_seen = True
            continue
        if _BENIGN_ANAPHORIC.search(clause):
            return None
        part = parse(clause)
        if part.intent not in _BENIGN_CLAUSE_INTENTS or \
                part.slots.get("answer_intent") in (
                    "secret_refused", "clarify_unknown"):
            return None
        benign.append(clause)
    if not secret_seen or not benign:
        return None
    joined = ", ".join(benign)
    if contains_secret(joined) or \
            contains_secret_shape(joined):
        return None
    return joined


def apply_secret_compound_refusal(out):
    """Aggregate a benign compound outcome with the refused
    secret part: a benign success/queue becomes honest
    ``partial`` (never full done), a clarify/confirm or a
    benign failure keeps its own status, and the answer
    names the refused secret part without repeating it."""
    if not isinstance(out, dict):
        out = {"intent": "answer", "status": "unknown",
               "answer": "Outcome unknown hai."}
    out = dict(out)
    answer = out.get("answer")
    answer = answer if isinstance(answer, str) else ""
    from friday.secrets_text import contains_secret
    if contains_secret(answer) or \
            contains_secret_shape(answer):
        answer = redact_secret_shapes(answer)
    out["answer"] = (answer.rstrip() + "\n"
                     + SECRET_COMPOUND_NOTE).strip()
    if out.get("status") in (
            "done", "queued", "running", "waiting_approval",
            "answered", "ok", "idle", "negated_noop",
            "health", "question", "research", "emergency",
            "scam_warning"):
        out["status"] = "partial"
        out["partial"] = True
    out["secret_refused"] = True
    return out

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
    "aajoba": "grandfather",
    # Chain-depth nouns (crazy152): behen ke pati is a
    # two-link chain and must never answer plain behen;
    # Marathi mulga/mulgi likewise.
    "pati": "husband", "patni": "wife", "mulga": "son",
    "mulgi": "daughter",
    # Spouse nouns in Marathi (crazy248): bayko/navra are
    # wife/husband like patni/pati.
    "bayko": "wife", "navra": "husband",
    "mummy": "mother",
    # In-law/aunt roles (crazy287): kaki is aunt like
    # mami, bhabhi/vahini and jija/mehuna are in-laws,
    # never plain behen/bhai.
    "kaki": "aunt", "bhabhi": "sister_in_law",
    "vahini": "sister_in_law", "jija": "brother_in_law",
    "jeeja": "brother_in_law",
    "mehuna": "brother_in_law",
    "sasur": "father_in_law", "saas": "mother_in_law",
    "sasu": "mother_in_law", "devar": "devar",
    "nanand": "nanand",
    # In-law/parent roles (crazy319): saali/sala are
    # in-laws like bhabhi/jija, aai is mother like maa.
    "saali": "sister_in_law", "sala": "brother_in_law",
    "aai": "mother"}


# Mandatory-literal prefilters for the preference frame
# parsers below (run49-fix-c): recall runs both over
# every candidate fact per command, and every frame
# pattern requires one of these literals, so a fact with
# none of them cannot match any frame and the regex
# battery is skipped whole.  Presence only falls through
# to the unchanged patterns -- a gate can skip work,
# never a verdict.
_PREF_TRIGGERS = (
    "pasand", "avdat", "avadta", "avadte", "avadto",
    "avadat", "avadtat", "lagta", "like", "love", "hate",
    "dislike", "prefer", "chalti", "chalta", "chalega",
    "chalegi", "chal jati", "chal jata")
_OTHER_PREF_TRIGGERS = (
    "pasand", "avdat", "avadta", "avadte", "avadto",
    "avadat", "avadtat", "likes", "loves", "hates",
    "dislikes", "prefers")


# Hash-keyed memo for the preference frame parsers
# (run50-fix-a): recall runs both over every candidate
# fact on every memory question although fact text is
# unchanged between commands.  Pure functions of text;
# hash keys retain no raw fact, bound clears whole.
_PREF_PARSE_CACHE = {}
_PREF_PARSE_CACHE_LOCK = threading.Lock()


def _pref_parse_memo(kind, text, compute):
    if isinstance(text, str) and len(text) <= 2000:
        import hashlib
        key = (kind, hashlib.sha256(
            text.encode("utf-8", "surrogatepass")).digest())
        with _PREF_PARSE_CACHE_LOCK:
            if key in _PREF_PARSE_CACHE:
                return _PREF_PARSE_CACHE[key]
        result = compute(text)
        with _PREF_PARSE_CACHE_LOCK:
            if len(_PREF_PARSE_CACHE) >= 8192:
                _PREF_PARSE_CACHE.clear()
            _PREF_PARSE_CACHE[key] = result
        return result
    return compute(text)


def _pref_parse(text):
    return _pref_parse_memo("pref", text, _pref_parse_compute)


def _pref_parse_compute(text):
    """(object, polarity, strength) for a preference fact.

    Polarity is like/dislike/occasional; strength words are
    stripped from the object so a change of mind about the
    same object supersedes instead of accumulating both.
    """
    low = " ".join(str(text or "").lower().split()).strip(" .?")
    if not any(t in low for t in _PREF_TRIGGERS):
        return None
    # Temporal scope is not part of the preference frame
    # (crazy105): "sirf aaj (25 Dec 2026) mujhe coffee
    # pasand hai" stored but open recall said nothing was
    # remembered, because the anchored prefix broke the
    # frame match.  Expiry is judged by the caller from
    # the anchored date in the stored text.
    # The anchor lands between the temporal word and its
    # ke-liye/se tail ("aaj (25 Dec 2026) ke liye mujhe
    # coffee pasand hai", crazy152), and bare aaj/is-mahine
    # scopes carry the same frame; strip scope + anchor in
    # either position or open recall sees no preference.
    low = re.sub(
        r"^(?:sirf\s+|only\s+(?:for\s+)?)?"
        # Recurring scopes (crazy248): weekend/subah/ratri/
        # sardi/weekday-ko prefixes scope the preference,
        # they are not part of its object.
        r"(?:weekend\s+par|subah|shaam|raat\s+ko|ratri|"
        r"sakali|sandhyakali|sardiyon\s+me|garmiyon\s+me|"
        r"baarish\s+me|(?:somvaar|mangalvaar|budhvaar|"
        r"guruvaar|shukravaar|shanivaar|ravivaar|monday|"
        r"tuesday|wednesday|thursday|friday|saturday|"
        r"sunday)\s+ko|har\s+(?:ravivaar|somvaar|weekend)|"
        r"aaj|kal|parso|today|tomorrow|is\s+hafte|"
        r"is\s+mahine|agle\s+hafte|agle\s+mahine|"
        r"agle\s+saal|this\s+week|next\s+week|next\s+month|"
        r"next\s+year|mudat)\s*"
        r"(?:\((?:week\s+of\s+|mahina:\s+)?"
        r"(?:\d{2}\s+)?[a-z]{3}\s+\d{4}\)\s*){0,2}"
        # Daypart until scope (crazy212): "aaj (date) raat
        # tak mujhe coffee pasand hai" stored but open
        # recall saw no preference, the daypart broke the
        # frame strip.
        r"(?:(?:subah|raat|shaam|dopahar|morning|night|"
        r"evening)\s+)?"
        r"(?:ke\s+liye\s+|se\s+|tak\s+)?",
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
        r"(.+?)\s+(?:pasand|avdat|avadta|avadte|avadto|avadat|avadtat)\s*"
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
    return _pref_parse_memo(
        "other", text, _other_pref_parse_compute)


def _other_pref_parse_compute(text):
    """(owner, object, polarity) for another person's
    preference, else None.  Attribution is part of the fact:
    a sister's/mom's/Rahul's like is never the user's, and
    owner recall answers from these only (crazy77)."""
    low = " ".join(str(text or "").lower().split()).strip(" .?")
    if not any(t in low for t in _OTHER_PREF_TRIGGERS):
        return None
    m = re.match(r"^(.+?)\s+ko\s+(.+?)\s+pasand\s*"
                 r"(nahi|nahin)?\s*(?:hai|ahe)?$", low)
    if m and m.group(1).strip() not in ("mujhe", "mala"):
        obj = " ".join(w for w in m.group(2).split()
                       if w not in _PREF_STRENGTH)
        if obj:
            return (m.group(1).strip(), obj,
                    "dislike" if m.group(3) else "like")
    m = re.match(r"^(.+?)\s+la\s+(.+?)\s+"
                 r"(?:avadto|avadte|avadta|avdat|avadat|avadtat)\s*"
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
        # Corrupt pending-store honesty, same contract as
        # routines.json: quarantine the only copy and
        # surface a degraded notice, never silently start
        # empty and let the next save overwrite it.
        self.pending_load_error: str = ""
        self.pending_quarantined: str = ""
        self._pending_quarantine_failed: bool = False
        # Kind ("a directory..." / "a link" / ...) whose
        # pre-save heal quarantine failed (suite67-b):
        # lets a later save tell "that blocker is gone,
        # judge what stands there now" apart from a
        # corrupt regular file that must never be
        # overwritten, instead of wedging forever.
        self._pending_heal_failed_kind: str = ""
        # Fingerprint of pending-conversation.json as last
        # loaded/saved by this process (prod2-a): a file
        # corrupted or replaced after load must not be
        # silently overwritten by the next save.
        self._pending_file_hash = None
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

    def _job_occurs_on(self, job, want) -> bool:
        """Whether a job's schedule includes profile-zone date
        ``want`` (run17).

        A day-scoped list ("aaj ka schedule") is about the
        recurrence pattern for that date, not only the next
        firing: a daily 22:00 job asked about at 22:30 has its
        next run tomorrow, but it is still today's daily job,
        and asked about before 22:00 it is also tomorrow's.
        Matching only ``next_run``'s date made recurring jobs
        vanish from day lists for half of every cycle.  One-shot
        and terminal jobs keep exact next/run date semantics;
        ends_at/max_runs bounds still exclude occurrences the
        scheduler would never fire.
        """
        profile_tz = self._tz()
        kind = getattr(job, "kind", "")
        next_run = getattr(job, "next_run", None)
        if getattr(job, "status", "") in ("cancelled", "done") \
                or kind in ("once", "watch_file"):
            stamp = next_run or getattr(job, "run_at", None)
            return bool(stamp) and datetime.fromtimestamp(
                stamp, profile_tz).date() == want
        ends_at = getattr(job, "ends_at", None)
        max_runs = getattr(job, "max_runs", None)
        runs_done = getattr(job, "runs_done", 0)
        if not isinstance(runs_done, int) \
                or isinstance(runs_done, bool) or runs_done < 0:
            runs_done = 0

        def _within_bounds(occurrence, steps_after_next):
            if isinstance(ends_at, (int, float)) \
                    and not isinstance(ends_at, bool) \
                    and occurrence > float(ends_at):
                return False
            # next_run is firing runs_done+1; an occurrence
            # ``steps`` firings later is runs_done+steps+1 and
            # must not exceed the cap.
            if isinstance(max_runs, int) \
                    and not isinstance(max_runs, bool) \
                    and steps_after_next > 0 \
                    and runs_done + steps_after_next >= max_runs:
                return False
            return True

        if kind == "interval":
            interval = getattr(job, "interval_seconds", None)
            if not next_run or not isinstance(
                    interval, (int, float)) \
                    or isinstance(interval, bool) \
                    or interval <= 0:
                return False
            day_start = datetime(
                want.year, want.month, want.day,
                tzinfo=profile_tz).timestamp()
            day_end = day_start + 86400
            # First phase occurrence at/after local midnight
            # (and creation: phase times before the job
            # existed never fired, but later ones that day
            # do): occurrences are next_run + k*interval.
            import math as _math
            created = getattr(job, "created_at", None)
            lower = day_start
            if isinstance(created, (int, float)) \
                    and not isinstance(created, bool):
                lower = max(lower, float(created))
            k = _math.ceil((lower - float(next_run))
                           / float(interval))
            occurrence = float(next_run) + k * float(interval)
            return day_start <= occurrence < day_end \
                and _within_bounds(occurrence, max(0, k))
        if kind not in ("daily", "weekly", "monthly", "yearly"):
            return bool(next_run) and datetime.fromtimestamp(
                next_run, profile_tz).date() == want
        match = re.fullmatch(
            r"([0-9]{1,2}):([0-9]{1,2})",
            getattr(job, "daily_time", "") or "")
        if not match:
            return bool(next_run) and datetime.fromtimestamp(
                next_run, profile_tz).date() == want
        hour, minute = int(match.group(1)), int(match.group(2))
        if hour > 23 or minute > 59:
            return False
        try:
            from friday.brain.scheduler import _tz as _job_tz
            job_tz = _job_tz(getattr(job, "tz_name", "") or None) \
                or profile_tz
        except Exception as exc:
            # Corrupt zone: never guess a shifted occurrence.
            logger.warning(
                "job timezone unreadable (%s); day scope "
                "falls back to next_run date",
                type(exc).__name__)
            return bool(next_run) and datetime.fromtimestamp(
                next_run, profile_tz).date() == want
        import calendar as _calendar
        created = getattr(job, "created_at", None)
        for shift in range(-2, 3):
            candidate = want + timedelta(days=shift)
            if kind == "weekly" and candidate.weekday() != \
                    getattr(job, "weekday", None):
                continue
            if kind == "monthly":
                month_day = getattr(job, "month_day", None)
                if not isinstance(month_day, int) \
                        or candidate.day != min(
                            month_day,
                            _calendar.monthrange(
                                candidate.year,
                                candidate.month)[1]):
                    continue
            if kind == "yearly":
                month_day = getattr(job, "month_day", None)
                if candidate.month != getattr(job, "month", None) \
                        or not isinstance(month_day, int) \
                        or candidate.day != min(
                            month_day,
                            _calendar.monthrange(
                                candidate.year,
                                candidate.month)[1]):
                    continue
            occurrence_dt = datetime(
                candidate.year, candidate.month, candidate.day,
                hour, minute, tzinfo=job_tz)
            if occurrence_dt.astimezone(profile_tz).date() != want:
                continue
            occurrence = occurrence_dt.timestamp()
            # A pattern created today still belongs to today's
            # schedule even if today's time already passed;
            # a date before the job existed does not.
            if isinstance(created, (int, float)) \
                    and occurrence < float(created) \
                    and want < datetime.fromtimestamp(
                        float(created), profile_tz).date():
                continue
            steps = 0
            if next_run and occurrence > float(next_run):
                delta = occurrence - float(next_run)
                period = {"daily": 86400, "weekly": 604800}.get(
                    kind)
                if period:
                    steps = round(delta / period)
                elif kind == "monthly":
                    nxt = datetime.fromtimestamp(
                        float(next_run), job_tz)
                    steps = (candidate.year - nxt.year) * 12 \
                        + candidate.month - nxt.month
                else:
                    nxt = datetime.fromtimestamp(
                        float(next_run), job_tz)
                    steps = candidate.year - nxt.year
            if _within_bounds(occurrence, max(0, steps)):
                return True
        return False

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

    def _pending_foreign_kind(self, path):
        """(detail, exc type) when the state path exists
        but is neither a regular file nor a symlink -- a
        directory left by a sync/backup restore, a FIFO,
        another special file. None when absent, regular,
        or a symlink (those keep their existing lanes).
        A directory used to read as "absent" at load and
        as "changed" on save, so every save then died
        replacing a temp file onto it (IsADirectoryError)
        and clarify state never persisted again (suite52).
        It is foreign state at our path, not absence: the
        caller quarantines it by rename, contents intact,
        or refuses honestly when the rename fails."""
        try:
            st = path.lstat()
        except (OSError, ValueError):
            return None
        import stat as _stat
        if _stat.S_ISREG(st.st_mode) \
                or _stat.S_ISLNK(st.st_mode):
            return None
        if _stat.S_ISDIR(st.st_mode):
            return ("a directory, not a file",
                    IsADirectoryError)
        return ("not a regular file", OSError)

    def _pending_heal_kind(self, path) -> str:
        """Detail naming the entry the pre-save linked/
        wrong-type heal would move aside, or "" when it
        would move nothing (absent, or a single-link
        regular file). The heal itself returns only the
        quarantine dest, so its caller used to report
        every shape as a bare "not a regular file" --
        a directory that appeared after load lost its
        kind in the notice (suite67-b) -- and a failed
        quarantine bubbled up as a generic save failure
        with no refusal recorded. Judging the dest
        after a successful move names what was actually
        preserved, never a pre-move guess a swap could
        falsify; a junction lstats as a directory, so
        link-like is judged before the foreign kind."""
        try:
            st = path.lstat()
        except (OSError, ValueError):
            return ""
        from friday.atomic_io import is_link_like
        if is_link_like(path, st):
            return "a link"
        import stat as _stat
        if _stat.S_ISREG(st.st_mode):
            return "a hard link" if st.st_nlink > 1 else ""
        _foreign = self._pending_foreign_kind(path)
        if _foreign is None:
            return ""
        return "a special file" \
            if _foreign[0] == "not a regular file" \
            else _foreign[0]

    def _quarantine_pending(self, path, exc,
                            keep_pending: bool = False,
                            expected_sig=None,
                            detail: str = "") -> bool:
        """False when the corrupt file is no longer on
        disk (peer instance quarantined it and may have
        saved fresh pending clarify): moving that fresh
        file aside erased it (prod11-a). Caller reloads /
        retries instead of wedging quarantine-failed.
        ``detail`` names a foreign kind (directory etc.)
        in the notice instead of the exception type; the
        exception text itself is never surfaced, it can
        carry file content snippets."""
        _what = detail or type(exc).__name__
        try:
            from friday.atomic_io import quarantine_move
            dest = quarantine_move(
                path, expected_sig, allow_symlink=True,
                allow_hardlink=True) \
                if expected_sig is not None else \
                quarantine_move(
                    path, allow_symlink=True,
                    allow_hardlink=True)
        except Exception as q_exc:  # noqa: BLE001
            if not keep_pending:
                self._pending = {}
            self._pending_quarantine_failed = True
            self.pending_load_error = (
                f"pending-conversation.json was corrupt "
                f"({_what}) and could not be "
                f"quarantined ({type(q_exc).__name__}); "
                + ("kept the in-memory pending clarify"
                   if keep_pending else
                   "started with no pending clarify")
                + " and refusing to overwrite the corrupt "
                "file")
            self.last_error = self.pending_load_error
            logger.warning("conversation %s", self.last_error)
            return True
        if dest is None:
            return False
        if not keep_pending:
            self._pending = {}
        self.pending_quarantined = dest.name
        self._pending_file_hash = None
        self.pending_load_error = (
            f"pending-conversation.json was corrupt "
            f"({_what}); quarantined to "
            f"{dest.name} and "
            + ("kept the in-memory pending clarify"
               if keep_pending else
               "started with no pending clarify")
            + "; other profile data untouched")
        self.last_error = self.pending_load_error
        logger.warning("conversation %s", self.last_error)
        return True

    def _pending_external_change(self, path, data):
        """Guard the save against post-load file changes.

        Returns None when the save must not overwrite the
        file, "unchanged" when the file on disk is exactly
        what this process last loaded/saved, and "changed"
        otherwise (missing, quarantined, or a valid external
        write that was merged). A file corrupted after load
        (torn external write, hand edit, sync) is quarantined
        first, the in-memory clarify kept, then the save
        proceeds. A valid file written by another process is
        merged: sessions this process does not hold are
        adopted instead of being overwritten away.
        """
        import hashlib
        from friday.atomic_io import file_signature
        _sig = file_signature(path)
        _foreign = None
        try:
            from friday.atomic_io import is_hardlinked_file
            if path.is_symlink() \
                    or is_hardlinked_file(path):
                raise OSError(
                    "pending-conversation.json is a link")
            _foreign = self._pending_foreign_kind(path)
            if _foreign is not None:
                # Directory/special file appeared at the
                # state path after load: quarantine it
                # whole (rename preserves its contents)
                # instead of treating it as absent and
                # dying on the atomic replace every save.
                raise _foreign[1](
                    "pending-conversation.json is "
                    + _foreign[0])
            if not path.is_file():
                return "changed"
            from friday.bounded_io import read_bytes_capped
            raw = read_bytes_capped(path, 16777216)
        except FileNotFoundError:
            return "changed"
        except Exception as exc:  # noqa: BLE001
            handled = self._quarantine_pending(
                path, exc, keep_pending=True,
                expected_sig=_sig,
                detail=_foreign[0] if _foreign else "")
            # Changed under us: refuse this save; the next
            # save re-reads and merges the fresh file
            # instead of overwriting it sight unseen.
            return "changed" if handled and not \
                self._pending_quarantine_failed else None
        digest = hashlib.sha256(raw).hexdigest()
        if digest == getattr(self, "_pending_file_hash",
                             None):
            return "unchanged"
        try:
            from friday.bounded_io import decode_state_text
            external = json.loads(decode_state_text(raw))
            if not isinstance(external, dict):
                raise ValueError(
                    "pending file is not an object")
        except Exception as exc:  # noqa: BLE001
            handled = self._quarantine_pending(
                path, exc, keep_pending=True,
                expected_sig=_sig)
            # Changed under us: refuse this save; the next
            # save re-reads and merges the fresh file
            # instead of overwriting it sight unseen.
            return "changed" if handled and not \
                self._pending_quarantine_failed else None
        # Valid external write: adopt unknown sessions
        # (same validation as load) rather than losing
        # another process's clarify to this save.
        try:
            from friday.conversation.parser import Parsed
            import math
            now = self.clock()
            merged = 0
            for sess, item in list(external.items())[:100]:
                if not isinstance(sess, str) \
                        or not isinstance(item, dict):
                    continue
                key = self._session_key(sess)
                if key in self._pending \
                        or redact_secret_shapes(sess) in data:
                    continue
                created = item.get("created")
                if isinstance(created, bool) \
                        or not isinstance(created,
                                          (int, float)):
                    continue
                try:
                    created = float(created)
                except OverflowError:
                    continue
                if not math.isfinite(created) \
                        or created > now \
                        or now - created > PENDING_TTL_S:
                    continue
                parsed = Parsed(
                    item.get("intent", ""),
                    slots=item.get("slots", {}),
                    needs=item.get("needs", []),
                    ambiguous=item.get("ambiguous", ""),
                    raw=item.get("raw", ""))
                if not parsed.intent:
                    continue
                question = item.get("question", "")
                self._pending[key] = Pending(
                    "clarify", parsed,
                    question[:4000]
                    if isinstance(question, str) else "",
                    created=created)
                merged += 1
            if merged:
                logger.warning(
                    "conversation pending-conversation.json "
                    "changed after load; merged %d external "
                    "clarify entr%s instead of overwriting",
                    merged, "y" if merged == 1 else "ies")
        except Exception as exc:  # noqa: BLE001
            # Merge failure must not lose the external
            # file: refuse this save, surface it, retry
            # on the next save.
            self.last_error = (
                "pending-conversation.json changed after "
                f"load and could not be merged "
                f"({type(exc).__name__}); refusing to "
                "overwrite it")
            logger.warning("conversation %s",
                           self.last_error)
            return None
        return "changed"

    def _save_pending(self):
        path = self._pending_path()
        if path is None:
            return
        # Merge-on-save is defeated cross-process without
        # serialising merge+write (prod6-a): two processes
        # merged from the same snapshot and the later write
        # erased the other's pending clarify session.
        try:
            # Heal a linked/wrong-type swap before the
            # per-file lock (prod30-a): the lock refuses
            # a hardlinked leaf, so a hardlinked pending
            # file imported foreign clarify state and
            # then wedged every save forever. In-memory
            # pending stands and re-persists at our path.
            from friday.atomic_io import (
                interprocess_lock,
                recover_linked_or_wrong_type_state_file)
            _kind_before = self._pending_heal_kind(path)
            try:
                _dest = \
                    recover_linked_or_wrong_type_state_file(
                        path)
            except Exception as heal_exc:  # noqa: BLE001
                # The blocker (directory/link/special file
                # that appeared after load) could not be
                # quarantined whole: refuse this save
                # instead of letting it die as a generic
                # failure -- or worse, proceed and
                # overwrite/destroy the only copy standing
                # at our path (suite67-b). The next save
                # retries the heal, so a released holder
                # recovers without a restart. A failure
                # with no blocker judged either side is
                # not this lane and keeps its own error.
                _kind = self._pending_heal_kind(path) \
                    or _kind_before
                if not _kind:
                    raise
                self._pending_quarantine_failed = True
                self._pending_heal_failed_kind = _kind
                self.pending_load_error = (
                    "pending-conversation.json was not "
                    f"a regular file ({_kind}) and could "
                    "not be quarantined "
                    f"({type(heal_exc).__name__}); kept "
                    "the in-memory pending clarify and "
                    "refusing to overwrite it")
                self.last_error = self.pending_load_error
                logger.warning(
                    "conversation %s", self.last_error)
                return
            if _dest is not None:
                self._pending_quarantine_failed = False
                self._pending_heal_failed_kind = ""
                self._pending_file_hash = None
                self.pending_quarantined = _dest.name
                # Name what was actually preserved (the
                # dest), so a directory reads as a
                # directory, not a bare wrong type.
                _kind = self._pending_heal_kind(_dest) \
                    or _kind_before
                self.pending_load_error = (
                    "pending-conversation.json was not "
                    "a regular file"
                    + (f" ({_kind})" if _kind else "")
                    + f"; quarantined to {_dest.name} "
                    "(contents preserved; a link's "
                    "target is untouched) and kept the "
                    "in-memory pending clarify")
                self.last_error = self.pending_load_error
                logger.warning(
                    "conversation %s", self.last_error)
            elif getattr(self,
                         "_pending_heal_failed_kind", "") \
                    and not self._pending_heal_kind(path):
                # The blocker whose quarantine failed is
                # gone (removed/replaced externally):
                # clear the refusal and let the locked
                # external-change check judge whatever
                # regular/absent state stands there now
                # (a corrupt regular file is quarantined
                # there, never overwritten blind), instead
                # of wedging every save until restart.
                self._pending_quarantine_failed = False
                _kind = self._pending_heal_failed_kind
                self._pending_heal_failed_kind = ""
                self.pending_load_error = (
                    "pending-conversation.json was not "
                    f"a regular file ({_kind}) and could "
                    "not be quarantined; it has since "
                    "been removed or replaced externally, "
                    "so saving resumes and the in-memory "
                    "pending clarify is kept")
                self.last_error = self.pending_load_error
                logger.warning(
                    "conversation %s", self.last_error)
            with interprocess_lock(path):
                self._save_pending_locked(path)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (
                f"pending save failed: {exc_note(exc)}")
            logger.warning("conversation %s", self.last_error)

    def _save_pending_locked(self, path):
        if getattr(self, "_pending_quarantine_failed", False):
            # The corrupt file is the only copy and could
            # not be quarantined: overwriting it would
            # destroy the evidence (routines.json contract).
            self.last_error = (
                "pending-conversation.json is corrupt and "
                "could not be quarantined; refusing to "
                "overwrite it")
            logger.warning("conversation %s", self.last_error)
            return
        try:
            def _entry(pend):
                return {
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
            data = {redact_secret_shapes(sess): _entry(pend)
                    for sess, pend in self._pending.items()
                    if pend.kind == "clarify"}
            file_state = self._pending_external_change(
                path, data)
            if file_state is None:
                return
            # Sessions adopted by the external-change merge
            # land in this same save, not a later one a
            # crash could pre-empt.
            for sess, pend in self._pending.items():
                if pend.kind == "clarify" and \
                        redact_secret_shapes(sess) not in data:
                    data[redact_secret_shapes(sess)] = \
                        _entry(pend)
            text = json.dumps(data)
            import hashlib
            digest = hashlib.sha256(
                text.encode("utf-8")).hexdigest()
            if file_state == "unchanged" and digest == \
                    getattr(self, "_pending_file_hash", None):
                # Identical bytes are already durable on
                # disk. _remember calls this on every engine
                # command (status/time/answer included), so
                # rewriting unchanged clarify state paid two
                # fsyncs (~16ms measured, suite37) per
                # command for no state change. The external
                # check above still ran, so a corrupted,
                # merged, or deleted file is never skipped:
                # those report "changed" and write below.
                return
            from friday.atomic_io import write_text_atomic
            write_text_atomic(path, text)
            self._pending_file_hash = digest
        except Exception as exc:  # noqa: BLE001
            # Clarify state will not survive restart; recorded
            # instead of silently promising continuity.
            self.last_error = (f"pending save failed: "
                               f"{exc_note(exc)}")
            logger.warning("conversation %s", self.last_error)

    def _load_pending(self, _attempt: int = 0):
        path = self._pending_path()
        if path is None:
            return
        # Linked pending file (prod30-a): a hardlink
        # imported another profile's clarify state and
        # wedged every save; quarantine the link aside
        # (target untouched) and start empty, visibly.
        try:
            from friday.atomic_io import (
                recover_linked_state_file)
            _dest = recover_linked_state_file(path)
        except Exception as exc:  # noqa: BLE001
            self._pending = {}
            self._pending_quarantine_failed = True
            self.pending_load_error = (
                "pending-conversation.json is a link "
                "and could not be quarantined "
                f"({type(exc).__name__}); started with "
                "no pending clarify and refusing to "
                "overwrite it")
            self.last_error = self.pending_load_error
            logger.warning(
                "conversation %s", self.last_error)
            return
        if _dest is not None:
            self._pending = {}
            self._pending_quarantine_failed = False
            self._pending_file_hash = None
            self.pending_quarantined = _dest.name
            self.pending_load_error = (
                "pending-conversation.json was not a "
                f"regular file; quarantined to "
                f"{_dest.name} (contents preserved; a "
                "link's target is untouched) and "
                "started with no pending clarify")
            self.last_error = self.pending_load_error
            logger.warning(
                "conversation %s", self.last_error)
            return
        _foreign = self._pending_foreign_kind(path)
        if _foreign is not None:
            # Directory/special file at the state path is
            # corrupt state, not an empty store: quarantine
            # it whole at boot (contents preserved by the
            # rename) and say so, instead of starting empty
            # silently and wedging every later save on an
            # atomic replace onto a directory (suite52).
            from friday.atomic_io import file_signature
            if not self._quarantine_pending(
                    path,
                    _foreign[1](
                        "pending-conversation.json is "
                        + _foreign[0]),
                    expected_sig=file_signature(path),
                    detail=_foreign[0]) \
                    and _attempt < 2:
                self._load_pending(_attempt + 1)
            return
        if not path.is_file() and not path.is_symlink():
            return
        from friday.atomic_io import file_signature
        _sig = file_signature(path)
        try:
            from friday.conversation.parser import Parsed
            from friday.bounded_io import read_bytes_capped
            raw = read_bytes_capped(path, 16777216)
            import hashlib
            self._pending_file_hash = hashlib.sha256(
                raw).hexdigest()
            from friday.bounded_io import decode_state_text
            data = json.loads(decode_state_text(raw))
            if not isinstance(data, dict):
                raise ValueError("pending file is not an object")
            now = self.clock()
            dropped = 0
            if len(data) > 100:
                dropped += len(data) - 100
            for sess, item in list(data.items())[:100]:
                # Per-item: one corrupt entry must not lose the
                # rest, and a NaN/future created must not make a
                # clarify immortal (NaN comparisons are False).
                # Expired entries are normal TTL cleanup, not
                # corruption; every other dropped entry is
                # counted so the next save cannot silently
                # rewrite the file without them.
                if not isinstance(sess, str) or not isinstance(item, dict):
                    dropped += 1
                    continue
                created = item.get("created")
                if isinstance(created, bool) or not isinstance(
                        created, (int, float)):
                    dropped += 1
                    continue
                try:
                    created = float(created)
                except OverflowError:
                    dropped += 1
                    continue
                import math
                if not math.isfinite(created) or created > now:
                    dropped += 1
                    continue
                if now - created > PENDING_TTL_S:
                    continue
                question = item.get("question", "")
                parsed = Parsed(item.get("intent", ""),
                                slots=item.get("slots", {}),
                                needs=item.get("needs", []),
                                ambiguous=item.get("ambiguous", ""),
                                raw=item.get("raw", ""))
                if not parsed.intent:
                    dropped += 1
                    continue
                self._pending[self._session_key(sess)] = Pending(
                    "clarify", parsed,
                    question[:4000] if isinstance(question, str) else "",
                    created=created)
            if dropped:
                self.pending_load_error = (
                    f"{dropped} corrupt pending-conversation "
                    f"entr{'y was' if dropped == 1 else 'ies were'} "
                    "dropped on load; the remaining "
                    f"{len(self._pending)} pending clarify "
                    "entr"
                    f"{'y was' if len(self._pending) == 1 else 'ies were'} "
                    "kept")
                self.last_error = self.pending_load_error
                logger.warning(
                    "conversation %s", self.last_error)
        except Exception as exc:  # noqa: BLE001
            # Whole-file corruption (bad JSON, not an object,
            # unreadable/oversize): quarantine the only copy
            # instead of starting empty and letting the next
            # _save_pending overwrite it.
            if not self._quarantine_pending(
                    path, exc, expected_sig=_sig) \
                    and _attempt < 2:
                self._load_pending(_attempt + 1)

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
        # redacts the text it keeps.  A secret+benign compound
        # ("remind me to stretch and remember my locker code
        # is <value>") still does its benign part: only the
        # secret-free benign clauses are dispatched, as a
        # standalone command, and the outcome aggregates to
        # partial with the secret part refused (suite24 B).
        from friday.secrets_text import contains_secret
        if contains_secret(text) or contains_secret_shape(text):
            _benign = split_secret_compound(text)
            if _benign is not None:
                _out = self._handle_impl(
                    _benign, session=session, source=source)
                return self._remember(
                    session, text,
                    apply_secret_compound_refusal(_out))
            return self._remember(session, text, self._out(
                "secret_refused",
                "Password chat mein mat bhejo. Ye secret lagta hai, "
                "isliye main use repeat, "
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
            # A memory correction ("nahi yaar, mera sheher
            # Mumbai hai", crazy152) is a fact supersede,
            # never a mid-task operator replacement.
            if _corr and parsed.intent != "memory_remember" \
                    and not re.search(
                        r"[,;]|\b(?:aur|and|ani|aani|phir|"
                        r"then|mag|nantar)\b",
                        _corr.group(1), flags=re.IGNORECASE):
                # A compound rest ("no chrome, no gaana,
                # sirf calculator kholo", crazy244) is
                # negation scope for _multi_intent, not a
                # mid-task correction dispatching the rest.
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
        # Crazy338: a read-only settings-state read stays
        # responsive behind kill/pause -- the frozen gate
        # holds work, never a read.
        _state_read = (
            parsed.intent == "operator_task"
            and not parsed.consequential
            and not parsed.needs
            and parsed.slots.get("state_read") is True)
        if self._killed() and parsed.intent not in _CONTROL \
                and not _state_read:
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
            # And-imperative escape (crazy154): "remind
            # me tomorrow gym and open spotify" scheduled
            # one job named "gym and open spotify"; a bare
            # noun list ("gym and dawai") and to-content
            # stay scoped via the guard below.
            r"|\s+(?:mag|nantar|phir|then|and|aur|ani|aani)"
            r"\s+(?:please\s+)?)"
            r"(?:open|close|play|pause|stop|start|send|call|"
            r"search|google|kholo|khol|chalao|bajao|lagao|"
            r"ughad|vajav|bhejo|pathav|"
            r"(?:gaana|song|music)\s+(?:bajao|vajav|chalao)|"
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
        if getattr(whole, "slots", {}).get("whole_scope"):
            return True
        if getattr(whole, "intent", "") != "memory_remember":
            return False
        # A correction-headed fact is one scoped fact
        # (crazy152): "nahi yaar, mera sheher Mumbai hai"
        # decomposed into a negation ack plus queued work.
        if getattr(whole, "slots", {}).get("correction_of"):
            return True
        _head = re.search(
            r"\b(?:remember|yaad rakho|yaad rakhna|note kar lo|"
            r"note karo|save this|save it|store this|"
            r"yaad rahe|dhyaan me rakho|dimag me rakho|"
            r"dimag me bitha lo|likh lo|save kar lo|"
            r"lakshat thev)\b", text, flags=re.IGNORECASE)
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
        # Marathi dependent forms (crazy208): "20 cha ardha
        # kar mag tyat 5 milav" queued as laptop work; the
        # Hindi aadha/usme shapes already computed.
        _mr208 = re.fullmatch(
            _num + r"\s+(?:cha|che|chi)\s+"
            r"(ardha|ardhe|ardhi|nimma|nimmi|nimme|duppat|tippat)"
            r"(?:\s+(?:kar|kara|karo))?", low)
        if _mr208:
            _base208 = float(_mr208.group(1).replace(",", ""))
            _word208 = _mr208.group(2)
            _val208 = (_base208 / 2 if _word208 in (
                "ardha", "ardhe", "ardhi", "nimma",
                "nimmi", "nimme") else
                _base208 * 2 if _word208 == "duppat" else
                _base208 * 3)
            _shown208 = f"{_val208:,.2f}".rstrip("0").rstrip(".")
            return (f"{_word208} of {_base208:g} = "
                    f"{_shown208}. (Deterministic "
                    "calculation, model guess nahi.)",
                    _val208)
        # Round11 dependent forms (crazy283): word-number
        # "tyat daha milav" and "tyala 5 ne bhag de" fell
        # to the model lane / queued as work.
        _word283 = {
            "ek": 1, "one": 1, "don": 2, "do": 2, "two": 2,
            "teen": 3, "tin": 3, "three": 3, "char": 4,
            "chaar": 4, "four": 4, "pach": 5, "paach": 5,
            "paanch": 5, "five": 5, "saha": 6, "chhe": 6,
            "six": 6, "saat": 7, "seven": 7, "aath": 8,
            "eight": 8, "nav": 9, "nau": 9, "nine": 9,
            "daha": 10, "das": 10, "ten": 10, "vees": 20,
            "vis": 20, "bees": 20, "tis": 30, "tees": 30,
            "chalis": 40, "chaalis": 40, "pannas": 50,
            "pachas": 50, "pachaas": 50, "sau": 100,
            "shambhar": 100,
            # Round13 (crazy317): teen words and the
            # sattar/ainshi/navvad tens in a dependent
            # tyat-milav tail ("athra bhagile teen kiti
            # tyat bara milav") fell to the model lane.
            "akra": 11, "bara": 12, "baara": 12,
            "barah": 12, "tera": 13, "chauda": 14,
            "pandhra": 15, "sola": 16, "satara": 17,
            "athra": 18, "athara": 18, "ekonis": 19,
            "sattar": 70, "ainshi": 80, "navvad": 90}
        # Round12 dependent forms (crazy300): tisra/
        # teesra/chautha hissa divides the prior result,
        # and answer-la-daha-milav adds to it; both fell
        # to the model lane beside the sibling.
        _hissa300 = re.fullmatch(
            r"(?:tyacha|tyachi|tyache|uska|iska|"
            r"bache hue ka|bacha hua|remaining ka)\s+"
            r"(dusra|doosra|tisra|teesra|chautha|"
            r"paanchva)\s+hissa"
            r"(?:\s+(?:kar|kara|karo|batao))?", low)
        if _hissa300:
            if prev is None:
                return ("clarify", None)
            _n300 = {"dusra": 2, "doosra": 2, "tisra": 3,
                     "teesra": 3, "chautha": 4,
                     "paanchva": 5}[_hissa300.group(1)]
            _val300 = prev / _n300
            _shown300 = f"{_val300:,.2f}".rstrip(
                "0").rstrip(".")
            return (f"{_hissa300.group(1)} hissa of "
                    f"{prev:g} = {_shown300}. "
                    "(Deterministic calculation, model "
                    "guess nahi.)", _val300)
        _wm283 = re.fullmatch(
            r"(?:tyat|tyamadhe|tyatun|usme|isme|usmein|"
            r"ismein|answer la|answer ko|result la|"
            r"result ko|jawab me|jawab mein)\s+("
            + "|".join(_word283) + r")\s+"
            r"(milav|milava|jodo|kami kar|ghatao|vaja kar)",
            low) or re.fullmatch(
            r"(?:tyala|usko|isko)\s+" + _num +
            r"\s+ne\s+(bhag|guna)(?:\s+(?:de|karo|kar|"
            r"kar do))?", low)
        if _wm283:
            if prev is None:
                return ("clarify", None)
            _w283 = _wm283.group(2)
            _n283 = (_word283[_wm283.group(1)]
                     if _wm283.group(1) in _word283
                     else float(_wm283.group(1)
                                .replace(",", "")))
            _op283 = ("+" if _w283.startswith(
                ("milav", "jod")) else
                "-" if _w283.startswith(
                    ("kami", "ghata", "vaja")) else
                "/" if _w283 == "bhag" else "*")
            if _op283 == "/" and _n283 == 0:
                return ("Zero se bhaag undefined hai.", None)
            _val283 = {"*": prev * _n283, "/": prev / _n283,
                       "+": prev + _n283,
                       "-": prev - _n283}[_op283]
            _shown283 = f"{_val283:,.2f}".rstrip(
                "0").rstrip(".")
            return (f"{prev:g} {_op283} {_n283:g} = "
                    f"{_shown283}. (Deterministic "
                    "calculation, model guess nahi.)",
                    _val283)
        m = re.fullmatch(
            r"(?:tyat|tyamadhe|tyatun|usme|isme|usmein|"
            r"ismein)\s+" + _num +
            r"\s+(milav|milava|add karo|jodo|kami kar|"
            r"kami karo|ghatao|vaja kar)", low) or \
            re.fullmatch(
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
                r"ghatao|ghata do|divide karo|divide kar do|"
                r"multiply karo|multiply kar do|add karo|"
                r"subtract karo)", low)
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
                _op = ("*" if _word.startswith(
                           ("guna", "multiply")) else
                       "/" if _word.startswith(
                           ("bhaag", "divide")) else
                       "+" if _word.startswith(
                           ("jod", "add", "milav")) else "-")
        else:
            # Unary dependent forms (crazy143): "triple
            # that", "uska double karo", "iska aadha karo"
            # queued as laptop work / model decline.
            m = re.fullmatch(
                r"(double|halve|half|square|cube|dugna|aadha|"
                r"triple|treble|tiguna)"
                r"\s+(?:that|it|this|karo|kar do)?", low) or \
                re.fullmatch(
                    r"(?:uska|iska|usko|isko|uski|iski|"
                    r"bache hue ka|bacha hua|remaining ka)\s+"
                    r"(double|halve|half|square|cube|dugna|"
                    r"aadha|triple|treble|tiguna)"
                    r"(?:\s+(?:karo|kar do|batao))?", low) or \
                re.fullmatch(
                    r"(?:tyacha|tyachi|tyache)\s+"
                    r"(duppat|ardha|ardhe|ardhi|nimma|nimmi|nimme|tippat)"
                    r"(?:\s+(?:kar|kara|karo))?", low)
            if not m:
                return None
            _word = m.group(1)
            if prev is None:
                return ("clarify", None)
            _val = {"double": prev * 2, "dugna": prev * 2,
                    "duppat": prev * 2,
                    "triple": prev * 3, "treble": prev * 3,
                    "tiguna": prev * 3, "tippat": prev * 3,
                    "halve": prev / 2, "half": prev / 2,
                    "aadha": prev / 2, "ardha": prev / 2,
                    "ardhe": prev / 2, "ardhi": prev / 2,
                    "nimma": prev / 2, "nimmi": prev / 2,
                    "nimme": prev / 2,
                    "square": prev ** 2,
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
                    if part.intent in (
                            "pause", "resume", "kill",
                            "kill_reset", "cancel"):
                        # This compound ordered the control
                        # itself; its epoch bump must not
                        # stop the sibling clauses it was
                        # joined to (pause+status, kill+
                        # reset confirm, crazy210).
                        with self._lock:
                            epoch = self._control_epoch.get(
                                session, 0)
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
        # Pause-first heads (crazy244): a bare ruko/thamba/
        # wait clause is the system pause, so its siblings
        # are held named and unqueued, never queued beside
        # it.  "pause the song" carries its object and
        # stays operator work.
        if re.fullmatch(
                r"(?:ruko|thamba|wait|hold on|रुको|थांबा|"
                r"थांब|pause karo|pause kar)"
                r"(?:\s+(?:pehle|pahile|please|jarvis))?",
                text.lower()):
            part = Parsed("pause", raw=text, confidence=0.97)
            part.consequential = False
            return text, part
        part = self._parse(text)
        # "no chrome" / "no gaana" verbless negation
        # fragments (crazy244) clarify-unknown alone and
        # blocked the compound split, queueing the whole
        # "no chrome, no gaana, sirf calculator kholo".
        if re.fullmatch(r"(?:no|not)\s+[a-z][a-z ]{0,30}",
                        text.lower()) and not re.search(
                r"\b(?:open|play|close|delete|send|"
                r"search|karo|kholo|bajao)\b",
                text.lower()):
            part = Parsed(
                "answer", raw=text, confidence=0.95,
                slots={"answer_intent": "negated_noop",
                       "negated": text})
            part.consequential = False
            return text, part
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
        "tisra": 2, "tisri": 2, "shevatcha": -1,
        "shevatchi": -1, "shevtacha": -1,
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
            "काम": "kaam", "कामं": "kame", "सगळी": "sagli",
            "सगळे": "sagle", "सगळा": "sagla",
            "बंद": "band", "रद्द": "radd",
            "थांबव": "thambav", "करो": "karo", "कर": "kar",
            "वाला": "wala", "वाली": "wali",
            "कैंसिल": "cancel", "कॅन्सल": "cancel",
            # Round12 (crazy300): Devanagari digit/ani
            # cancel lists queued as operator work.
            "१": "1", "२": "2", "३": "3", "४": "4",
            "आणि": "ani", "और": "aur",
            # Round13 (crazy317): Devanagari digit range
            # "१ ते ३ cancel kara" queued as work; te is
            # the same range word as roman te.
            "५": "5", "६": "6", "७": "7", "८": "8",
            "९": "9", "ते": "te", "शेवटचा": "shevatcha",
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
            r"|(?:dono|donhi|doghe|both|sabko|sab|all|kill all|"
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
        # Work clause + ordinal control compound ("open
        # chrome aur dusra task cancel karo"): the work
        # clause is not a cancel selector even when its
        # goal exactly names a live task.  Let compound
        # splitting dispatch each clause; ordinal then
        # binds against the pre-existing queue order.
        if re.fullmatch(
                r"(?:open|kholo|khol do|play|chalao|lagao|"
                r"download|search|write|likho|bajao)\s+.+?\s+"
                r"(?:aur|and|ani)\s+(?:pehla|pahila|first|"
                r"dusra|doosra|dusri|second|tisra|teesra|"
                r"third|chautha|fourth|aakhri|akhri|last)"
                r"(?:\s+wal[ai])?\s+(?:tasks?|kaam|jobs?)"
                r"(?:\s+ko)?\s+(?:cancel|band|pause|rok|"
                r"roko|stop|radd|skip|retry)"
                r"(?:\s+(?:karo|kar do|kara|kar|do))?"
                r"(?:\s+please)?", low):
            return None
        # Round14 cancel identity (crazy335): sagle-cancel
        # -fakt-X-nako, bakiche-cancel-X-sodun and
        # X-sodun-bakiche/sagle-cancel (no kara) cancelled
        # nothing; each is the same except-scope as
        # X-sodun-sagle-cancel-kara below.
        # Round15 cancel identity (crazy353): the same
        # except-scope without kara ("sagle cancel fakt
        # tisra nako") acked a negation and cancelled
        # nothing.
        _c335 = re.fullmatch(
            r"(?:sagle|sagla|sab|saare|sare|all)\s+cancel"
            r"(?:\s+(?:karo|kar do|kara|kar))?\s+"
            r"(?:fakt\s+)?(.+?)"
            r"\s+(?:nako|nahi)", low) or re.fullmatch(
            r"(?:bakiche|baaki|baki)\s+cancel"
            r"(?:\s+(?:karo|kar do|kara|kar))?\s+(.+?)"
            r"\s+sodun",
            low)
        if _c335:
            low = (_c335.group(1).strip()
                   + " sodun sagle cancel kara")
        low = re.sub(
            r"^(.+?\s+sodun\s+(?:bakiche|baaki|baki|sagle|"
            r"sab)\s+cancel)$", r"\1 kara", low)
        # Compound cancel identity (crazy244): "gaana cancel
        # karo chrome rehne do", "chrome aur calculator
        # cancel karo gaana rehne do" and "calculator sodun
        # sagle cancel kara" queued as operator work and
        # cancelled nothing.  Named selectors bind their own
        # live tasks; the rehne-do / sodun name is kept.
        _c244 = re.fullmatch(
            r"(.+?)\s+(?:cancel|band|radd)\s+"
            r"(?:karo|kar do|kara|kar)\s+(.+?)\s+"
            r"(?:rehne do|rahne do|thev|theva)", low) or \
            re.fullmatch(
                r"(.+?)\s+(?:sodun|ke alawa|ke siva|"
                r"except)\s+(?:sagle|sab|saare|sare|all|"
                # Round11 (crazy283): sodun-baki is the
                # same except-scope as sodun-sagle; it
                # confirm-gated as consequential work.
                # Round14 (crazy335): bakiche likewise.
                r"baki|baaki|bakiche)"
                r"(?:\s+(?:tasks?|kaam|kame))?\s+"
                r"(?:cancel|band|radd)\s+"
                r"(?:karo|kar do|kara|kar)", low) or \
            re.fullmatch(
                # "calculator nako baki thev": the named
                # one is cancelled, the rest kept; it only
                # acked a negation and cancelled nothing.
                r"(.+?)\s+(?:nako|nahi)\s+(?:baki|baaki)"
                r"\s+(?:thev|theva|rehne do|rahne do)",
                low) or \
            re.fullmatch(
                # Bare selector-list cancel: "fakt dusra
                # cancel kara", "chrome ani calculator
                # cancel kara", "pehle do cancel karo"
                # queued as operator work.  It binds only
                # when every selector names a live task
                # (checked below); otherwise the existing
                # lanes keep the utterance untouched.
                # Round15 (crazy353): the same list without
                # kara ("fakt dusra ani tisra cancel")
                # queued as work too.
                r"(.+?)\s+(?:cancel|radd)"
                r"(?:\s+(?:karo|kar do|kara|kar))?", low)
        if _c244:
            _except244 = _c244.re.pattern.startswith(
                "(.+?)\\s+(?:sodun")
            _bare283 = _c244.re.pattern.startswith(
                r"(.+?)\s+(?:cancel|radd)") and not \
                _except244 and "rehne" not in \
                _c244.re.pattern and "thev" not in \
                _c244.re.pattern
            _targets244 = list(reversed(
                self._task_control_targets(
                    "cancel", unfiltered=True)))

            def _match244(_sel):
                # Ordinal selectors and only-markers bind
                # the same tasks as names (crazy262):
                # "fakt chrome cancel kara baki rehne do",
                # "pehla aur dusra cancel karo tisra rehne
                # do", "shevatcha sodun sagle cancel kara"
                # clarified and cancelled nothing.
                _sel_toks = [t for t in re.findall(
                    r"[a-z0-9.]+", _sel) if t not in (
                        "wala", "wali", "task", "kaam",
                        "the", "ko", "la", "fakt", "sirf",
                        "keval", "only", "bas")]
                # Range selectors (crazy283): pehle-do /
                # aakhri-do pick that many from the
                # start/end of the live queue.
                _range283 = re.fullmatch(
                    r"(?:fakt |sirf |keval |only )?"
                    r"(pehle|pahile|first|aakhri|akhri|"
                    r"shevatche|shevatcha|last)\s+"
                    r"(do|don|teen|tin|char|2|3|4)",
                    _sel.strip())
                if _range283:
                    _n283 = {"do": 2, "don": 2, "2": 2,
                             "teen": 3, "tin": 3, "3": 3,
                             "char": 4, "4": 4}[
                                 _range283.group(2)]
                    if _n283 > len(_targets244):
                        return []
                    if _range283.group(1) in (
                            "pehle", "pahile", "first"):
                        return list(_targets244[:_n283])
                    return list(_targets244[-_n283:])
                # Round12 cancel ranges (crazy300):
                # "1 te 2", "pahila te dusra", "pehle se
                # dusre tak" and "dusre se aakhri tak"
                # queued as work; a range binds every
                # live task from its first selector to
                # its last, inclusive.
                def _sel_idx300(_tok300):
                    if _tok300.isdigit():
                        return int(_tok300) - 1
                    _oi300 = self._ORDINAL_WORDS.get(
                        _tok300)
                    if _oi300 is not None and _oi300 < 0:
                        return len(_targets244) + _oi300
                    return _oi300
                _span300 = re.fullmatch(
                    r"(?:fakt |sirf |keval |only )?"
                    r"(\S+)\s+(?:te|se)\s+(\S+)"
                    r"(?:\s+tak)?", _sel.strip())
                if _span300 and (
                        " te " in _sel
                        or _sel.strip().endswith(" tak")):
                    _a300 = _sel_idx300(_span300.group(1))
                    _b300 = _sel_idx300(_span300.group(2))
                    if _a300 is None or _b300 is None or \
                            not (0 <= _a300 < len(
                                _targets244)) or not (
                                0 <= _b300 < len(
                                    _targets244)) or \
                            _b300 < _a300:
                        return []
                    return list(
                        _targets244[_a300:_b300 + 1])
                if len(_sel_toks) == 1 and \
                        _sel_toks[0].isdigit():
                    _oi = int(_sel_toks[0]) - 1
                    return ([_targets244[_oi]]
                            if 0 <= _oi < len(_targets244)
                            else [])
                if len(_sel_toks) == 1 and \
                        _sel_toks[0] in self._ORDINAL_WORDS:
                    _oi = self._ORDINAL_WORDS[_sel_toks[0]]
                    return ([_targets244[_oi]]
                            if -len(_targets244) <= _oi
                            < len(_targets244) else [])
                _toks = set(_sel_toks)
                _hits = [t for t in _targets244
                         if _toks and _toks <= set(
                             re.findall(
                                 r"[a-z0-9.]+",
                                 str(t.get("goal") or "")
                                 .lower()))]
                return _hits if len(_hits) == 1 else []

            if _except244:
                _keep244 = _match244(_c244.group(1))
                _picked244 = ([t for t in _targets244
                               if t not in _keep244]
                              if len(_keep244) == 1
                              else [])
            else:
                _sels244 = re.split(
                    r"\s+(?:aur|and|ani|aani)\s+|\s*,\s*",
                    _c244.group(1))
                _picked244 = []
                for _sel in _sels244:
                    _hits244 = _match244(_sel)
                    if not _hits244:
                        _picked244 = []
                        break
                    for _t244 in _hits244:
                        if _t244 not in _picked244:
                            _picked244.append(_t244)
            if not _picked244 and _bare283:
                # Bare selector cancel that names no live
                # task is not task control at all; fall
                # through to the existing lanes.
                pass
            elif not _picked244:
                _names244 = "; ".join(
                    str(t.get("goal") or "")[:80]
                    for t in _targets244) or \
                    "koi live task nahi"
                return self._out(
                    "cancel",
                    "Wo naam wala live task nahi mila, "
                    "isliye kuch cancel nahi kiya. Live: "
                    + _names244 + ".",
                    status="clarify", task_scope=True)
            if not _picked244:
                # Bare selector cancel naming no live task:
                # not task control, existing lanes below.
                _c244 = None
            else:
                _answers244 = []
            for _t244 in _picked244:
                _p244 = Parsed("cancel", raw=text,
                               confidence=0.97)
                _p244.slots["task_scope"] = True
                _p244.slots["task_id"] = str(
                    _t244.get("id") or "")
                _answers244.append(self._dispatch(
                    _p244, session=session, source="chat",
                    original=text)["answer"])
            if _picked244:
                return self._out(
                    "cancel", "; ".join(_answers244),
                    status="done", task_scope=True)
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
            r"(dono|donhi|doghe|both|sabko|sab|all|sagle|sagli|sagla|"
            r"saare|sare)"
            r"(?:\s+(?:tasks?|kaam|kame|jobs?))?\s+" + _verb2
            + _tail + r"(?:\s+please)?(?:\s+jarvis)?", low)
        if _all:
            _action = _act[_all.group(2)]
            _targets = self._task_control_targets(_action)
            if _all.group(1) in ("dono", "donhi", "doghe",
                    "both") and \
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
            if not _targets and _action in (
                    "pause", "resume"):
                # "sab kaam roko" with nothing live still
                # holds scheduled/background work: global
                # control, not an idle shrug (crazy210).
                _p = Parsed(_action, raw=text,
                            confidence=0.97)
                return self._dispatch(
                    _p, session=session, source="chat",
                    original=text)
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
                             "wala", "wali", "wale", "please",
                             # Possessive/demonstrative
                             # particles are not task names
                             # (crazy246): "jarvis ka kaam
                             # pause" hunted a task named
                             # "ka" instead of pausing JARVIS.
                             "ka", "ki", "ke", "cha", "chi",
                             "che", "he", "ha", "hi")]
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
        # A whole secret refusal never decomposes: splitting
        # "mera pin yaad rakho 4321" stored the pin as a fact
        # beside a confirm for the label.
        _whole_secret = self._parse(text)
        if _whole_secret.slots.get("answer_intent") == \
                "secret_refused":
            return None
        # A whole single-fact memory store never decomposes:
        # splitting "mera pin code yaad rakho 400601" left a
        # confirm for the label beside the stored value.
        # Crazy359 whole-scoped memory shapes: forget-but-
        # remember / forget-with-replacement and multi-clause
        # corrections are one dispatch; splitting stored the
        # retained scope as junk or queued a fact clause.
        if _whole_secret.intent == "memory_forget" and (
                _whole_secret.slots.get("remember_scope")
                or _whole_secret.slots.get("replacement")):
            return None
        if _whole_secret.intent == "memory_remember" and \
                _whole_secret.slots.get("texts"):
            return None
        if _whole_secret.intent == "memory_remember" and \
                not re.search(
                    r"[,;]|\b(?:aur|and|ani|aani|phir|then|mag|"
                    r"nantar|but|lekin|magar|parantu|par|pan)\b",
                    text, flags=re.IGNORECASE):
            return None
        # No-comma negation head (crazy228): "chrome mat
        # kholo gaana bajao calculator kholo" acked the
        # negation and dropped both live imperatives.
        _mat228 = re.fullmatch(
            r"(?P<neg>\S+(?:\s+\S+)?\s+(?:mat|nako)\s+\S+"
            r"|don'?t\s+\S+\s+\S+|do not\s+\S+\s+\S+)"
            r"\s+(?P<rest>.+)", text.strip(),
            flags=re.IGNORECASE)
        if _mat228 and not re.search(
                r"[,;]|\b(?:aur|and|ani|aani|phir|then|"
                r"mag|lekin)\b", text, flags=re.IGNORECASE):
            _pairs228 = re.findall(
                r"\S+\s+(?:bajao|kholo|chalao|ughad|"
                r"vajav|open|play|close|band karo)",
                _mat228.group("rest"), flags=re.IGNORECASE)
            if len(_pairs228) >= 2 and " ".join(
                    _pairs228) == " ".join(
                    _mat228.group("rest").split()):
                text = (_mat228.group("neg") + ", "
                        + ", ".join(_pairs228))
        # Round10 surface normalisation (crazy262): new
        # sequencing/pause/correction/negation/alternative
        # heads canonicalise to the clause shapes the split
        # below already binds, instead of collapsing into
        # one goal, gating, or swallowing live siblings.
        _t262 = text.strip()
        _verb262 = (r"(?:kholo|ughad|bajao|vajav|chalao|"
                    r"band karo|open|play|close|delete|pay|"
                    r"bhejo|lagao|karo)")
        # Repeated pan-nako negation without commas
        # (crazy359): "chrome pan nako calculator pan
        # nako, fakt gaana vajav" bound a polluted
        # "nako calculator" constraint and lost chrome.
        # Each negated clause is its own clause.
        _force359 = False
        _pan359 = re.sub(
            r"(\S+\s+(?:pan|hi|bhi)\s+nako)\s+"
            r"(?=\S+\s+(?:pan|hi|bhi)\s+nako\b)",
            r"\1, ", _t262, flags=re.IGNORECASE)
        if _pan359 != _t262:
            _force359 = True
            _t262 = _pan359
        # Shared-object compound stays one planner goal
        # (crazy208/228): "chrome aur calculator kholo"
        # is one clause whose plan opens both apps with
        # read-back; distributing the verb here split a
        # dependent/shared-object clause into two goals
        # (cancel/partial scope names the whole shared
        # goal) and would split titles ("tom and jerry
        # chalao") the same way, so it is never split.
        # Mat-head beside an aur sibling: "gaana mat bajao
        # chrome kholo aur calculator kholo" acked the
        # negation and dropped the chrome.
        _t262 = re.sub(
            r"^(\S+\s+(?:mat|nako)\s+\S+)\s+"
            r"(\S+\s+" + _verb262 + r")\s+"
            r"(aur|and|ani|aani)\s+(.+)$",
            r"\1, \2 \3 \4", _t262, flags=re.IGNORECASE)
        # Pause-first heads hold siblings named/unqueued:
        # ek-minute/zara-ruko/hold-on/thamb-zara/pause-karo/
        # ruko-ruko queued every sibling as live work.
        _pause262 = re.match(
            # Round13 pause-first surfaces (crazy317):
            # zara-rukna/rukna-zara, wait-for-a-second,
            # bas-ruko, just-wait, minute-bhar-thamb and
            # Devanagari ek-sekand-thamb queued siblings;
            # ek-second-ruko/hold-on-a-minute held them
            # but named them polluted (longest first).
            # Round14 pause-first surfaces (crazy335):
            # wait-a-little/bit, thoda(-sa)-wait-karo,
            # do/paanch-minute-thamb, zara-thamba,
            # ruk-jao and Devanagari thoda-thamb queued
            # siblings; ek-minute/sekand-ruko and
            # hold-on-for-a-moment held them but named
            # them polluted (longest first).
            # Round15 pause-first surfaces (crazy353+356):
            # ek-minute-thamb-na, thoda(-sa)/zara-ruk-jao,
            # hold-on-(for)-a-second, wait-for-a-moment,
            # do/paanch-sekand-thamb, teen-minute-thamba,
            # bas-ek-minute-ruko, Devanagari ek-minute-thamb,
            # rest-ghe, hang-on-a-minute, thoda-aaram-kar,
            # break-le, ruk-ja-na and thambun-ghe-na queued
            # or name-polluted siblings (longest first).
            r"(ek minute thamb na|thoda sa ruk jao|"
            r"hang on a minute|thoda aaram kar|"
            r"thoda ruk jao|zara ruk jao|"
            r"hold on for a second|hold on a second|"
            r"wait for a moment|do sekand thamb|"
            r"paanch sekand thamb|teen minute thamba|"
            r"bas ek minute ruko|एक मिनिट थांब|"
            r"thambun ghe na|rest ghe|break le|ruk ja na|"
            r"wait a little|wait a bit|"
            r"thoda sa wait karo|thoda wait karo|"
            r"do minute thamb|paanch minute thamb|"
            r"ek minute ruko|ek sekand ruko|"
            r"ek minute thamba|hold on for a moment|"
            r"zara thamba|ruk jao|थोडं थांब|"
            r"ek second ruko|ek sekand thamb|"
            r"hold on a minute|wait for a second|"
            r"wait for a minute|zara rukna|rukna zara|"
            r"bas ruko|just wait|minute bhar thamb|"
            r"एक सेकंद थांब|एक सेकंद|"
            r"ek minute thahro|ek minute|one minute|"
            r"zara ruko|ruko zara|"
            r"hold on a sec|hold on|thamb zara|zara thamb|"
            r"thamba zara|"
            r"pause karo|pause kar|ruko ruko|thamba thamba|"
            # Round11 pause-first surfaces (crazy283):
            # thahro/sabr/ruk-ja/thamb-thamb, just-a-second,
            # give-me-a-minute, don-minute-thamb, ek-sekand,
            # bare pause, hold-it and Devanagari ek-minit
            # queued every sibling as live work.
            r"thoda thahro|thoda ruko|thoda thamb|thahro|"
            r"just a second|just a minute|give me a minute|"
            r"give me a second|don minute thamb|"
            r"do minute ruko|\d+ minute ruko|ek sekand|"
            r"ek second|ek min|sabr karo|sabr|ruk ja|"
            r"thamb thamb|jara thamb|hold it|pause|"
            # Round12 pause-first surfaces (crazy300):
            # thoda-ruk/zara-thahro/one-sec/hang-on/
            # wait-a-moment/bas-ek-minute/Devanagari
            # thamba/paanch-minute-ruko/ruka/hold-on-a-sec/
            # ek-minute-thahro/zara-sa-ruko/thodi-der-ruko/
            # wait-wait queued or name-polluted siblings.
            r"thoda ruk|zara thahro|zara sa ruko|"
            r"thodi der ruko|bas ek minute|"
            r"paanch minute ruko|ek minute thahro|"
            r"wait a moment|wait wait|one sec|"
            r"hang on a sec|hang on|ruka(?! hua)|"
            r"थांब जरा|जरा थांबा|रुको रुको|एक मिनट|एक मिनिट|"
            r"जरा थांब|थांब थांब|थांबा)"
            r"[, ]+(.+)$", _t262, flags=re.IGNORECASE)
        if _pause262 and not re.match(
                r"(?:me|mein|baad|nantar)\b",
                _pause262.group(2),
                flags=re.IGNORECASE) and not (
                _pause262.group(1).lower().startswith(
                    "pause") and re.match(
                    r"(?:the song|gaana|song)\b",
                    _pause262.group(2),
                    flags=re.IGNORECASE)) and re.search(
                _verb262 + r"|वाजव|उघड|खोलो|बजाओ",
                _pause262.group(2), flags=re.IGNORECASE):
            _rest262 = _pause262.group(2).strip()
            if not re.search(
                    r"[,;]|\b(?:aur|and|ani|aani|phir|"
                    r"then|mag|nantar)\b", _rest262,
                    flags=re.IGNORECASE):
                _pairs262 = re.findall(
                    r"\S+\s+(?:bajao|kholo|chalao|ughad|"
                    r"vajav|band karo)", _rest262,
                    flags=re.IGNORECASE)
                if len(_pairs262) >= 2 and " ".join(
                        _pairs262) == " ".join(
                        _rest262.split()):
                    _rest262 = ", ".join(_pairs262)
            _t262 = "ruko, " + _rest262
        # Sequencing surfaces: bullet separators, ordinal-
        # kaam lists, postposed kholne-ke-baad / ughadlyavar
        # / jhalyavar, ek-ek-karke and order-me heads.
        _t262 = re.sub(r"\s*[•·▪]\s*", ", ", _t262)
        _t262 = re.sub(
            r"\b(?:pehla|pahila|dusra|doosra|tisra|teesra|"
            r"chautha|paanchva|पहिला|दुसरा|तिसरा)\s+"
            r"(?:kaam|काम)\s+", ", ", _t262,
            flags=re.IGNORECASE).strip(" ,")
        _t262 = re.sub(
            r"\b(khol|bajav|chalav|ughad|vajav|lagav)"
            r"(?:ne|nyasathi)?\s+ke\s+baad\s+",
            lambda _m: {"khol": "kholo", "bajav": "bajao",
                        "chalav": "chalao"}.get(
                            _m.group(1).lower(),
                            _m.group(1)) + ", ",
            _t262, flags=re.IGNORECASE)
        _t262 = re.sub(
            r"\b(ughad|vajav|khol|bajav|chalav|lagav)"
            r"lyavar\s+",
            lambda _m: {"khol": "kholo",
                        "bajav": "bajao"}.get(
                            _m.group(1).lower(),
                            _m.group(1)) + ", ",
            _t262, flags=re.IGNORECASE)
        _t262 = re.sub(
            r"\b(\S+\s+" + _verb262 + r")\s+"
            r"(?:jhalyavar|zalyavar|jhalya var|"
            r"zalya var)\s+", r"\1, ", _t262,
            flags=re.IGNORECASE)
        _seq262 = re.match(
            r"(?:ek ek karke|one by one|order me|"
            r"order mein|sequence me|kram se|"
            # Round11 (crazy283): ek-ke-baad-ek /
            # ekamagun-ek / bari-bari-se heads collapsed
            # the whole chain into one goal.
            r"ek ke baad ek|ekamagun ek|eka magun ek|"
            r"bari bari se|baari baari se)[, ]+(.+)$",
            _t262, flags=re.IGNORECASE)
        if _seq262 and re.match(
                r"(?:\S+\s+(?:kholo|bajao|ughad|vajav|"
                r"chalao)|(?:open|play|close)\s+\S+)",
                _seq262.group(1), flags=re.IGNORECASE):
            _rest262 = _seq262.group(1).strip()
            if not re.search(
                    r"[,;]|\b(?:aur|and|ani|aani|phir|"
                    r"then|mag|nantar)\b", _rest262,
                    flags=re.IGNORECASE):
                _pairs262 = re.findall(
                    r"\S+\s+(?:bajao|kholo|chalao|ughad|"
                    r"vajav|band karo)", _rest262,
                    flags=re.IGNORECASE)
                if len(_pairs262) >= 2 and " ".join(
                        _pairs262) == " ".join(
                        _rest262.split()):
                    _rest262 = ", ".join(_pairs262)
            _t262 = _rest262
        # Correction heads supersede, never queue beside:
        # galti-se-bola / mera-matlab / scratch-that /
        # bhool-jao-X / actually-...-not-X kept the dead
        # clause inside the goal.
        _t262 = re.sub(
            r"^galti se\s+\S+(?:\s+\S+)?\s+"
            r"(?:bola|boli|kaha|kahaa|bollo)\s+",
            "", _t262, flags=re.IGNORECASE)
        _t262 = re.sub(
            r"^(?:scratch that|forget that)[, ]+", "",
            _t262, flags=re.IGNORECASE)
        _bhool262 = re.match(
            r"^bhool jao\s+\S+\s+(\S+\s+" + _verb262
            + r"\b.*)$", _t262, flags=re.IGNORECASE)
        if _bhool262:
            _t262 = _bhool262.group(1)
        _matlab262 = re.match(
            r"^mera matlab\s+(.+?)\s+\S+\s+nahi"
            r"(\s+(?:aur|and|ani)\s+.+)?$",
            _t262, flags=re.IGNORECASE)
        if _matlab262 and re.search(
                _verb262, _matlab262.group(1),
                flags=re.IGNORECASE):
            _t262 = (_matlab262.group(1)
                     + (_matlab262.group(2) or ""))
        if re.match(r"actually\s+", _t262,
                    flags=re.IGNORECASE):
            # Only the actually-correction drops its
            # rejected tail; "but not incognito" is a
            # constraint binding its clause, never a
            # correction (crazy143/171/189 neighbours).
            _t262 = re.sub(
                r"^actually\s+", "", _t262,
                flags=re.IGNORECASE)
            _t262 = re.sub(
                r"\s+not\s+\S+(?=\s+(?:and|aur|ani)\b"
                r"|,|$)", "", _t262, flags=re.IGNORECASE)
        # Exception heads name the excluded one and run
        # the rest: except-X / X-chhodke collapsed whole.
        _exc262 = re.match(
            r"^(?:except\s+(\S+)|(\S+)(?:\s+ko)?\s+"
            r"(?:chhodke|chhod ke|chodke|chhodkar))\s+"
            r"(.+)$", _t262, flags=re.IGNORECASE)
        if _exc262 and re.search(
                _verb262, _exc262.group(3),
                flags=re.IGNORECASE):
            _t262 = ((_exc262.group(1) or _exc262.group(2))
                     + " sodun sagle kholo, "
                     + _exc262.group(3))
        # Nahi-toh between imperatives is or-else, a
        # choice to ask, never a constraint on one side.
        _t262 = re.sub(
            r"^(\S+)\s+nahi toh\s+(\S+\s+" + _verb262
            + r"\b.*)$", r"\1 ya \2", _t262,
            flags=re.IGNORECASE)
        _t262 = re.sub(
            r"^(.+?\s+" + _verb262 + r")\s+nahi toh\s+",
            r"\1 ya ", _t262, flags=re.IGNORECASE)
        # Past ack head with siblings: "kal delete kiya
        # tha notes.txt, gaana bajao..." clarified the
        # day/time and dropped every live sibling.
        _past262 = re.match(
            r"^(?:kal|yesterday)\s+(.+?\b(?:tha|thi|the)\b"
            r"[^,;]*[,;]\s*.+)$", _t262,
            flags=re.IGNORECASE)
        if _past262 and re.search(
                _verb262, _past262.group(1),
                flags=re.IGNORECASE):
            # Keep the user's own past clause (it acks
            # inert); only the day word hijacked it into
            # a schedule-time clarify.
            _t262 = _past262.group(1)
        # Round11 surface normalisation (crazy283): the
        # same canonicalisation discipline as round10 --
        # new sequencing/conditional/correction/negation/
        # alternative/constraint/arithmetic surfaces map
        # onto clause shapes the split below already
        # binds, never onto one collapsed goal.
        _t283 = _t262
        # Comma-grouped digits are one number, not a clause
        # boundary: "1,000 + 500" computed 000+500 and
        # "1,00,000 me se 50,000 ghatao" queued as work.
        _t283 = re.sub(r"(?<=\d),(?=\d)", "", _t283)
        # Sequencing: magach / shuruaat-beech-aakhir /
        # suruvatila-madhyantari markers, plus-separated
        # imperatives (digit plus stays arithmetic) and
        # phir-to polluted the goal names.
        _t283 = re.sub(r"\s+magach\s+", ", ", _t283,
                       flags=re.IGNORECASE)
        _t283 = re.sub(
            r"^(?:shuruaat me|shuruaat mein|suruvatila|"
            r"suruwatila|suruvatila)\s+", "", _t283,
            flags=re.IGNORECASE)
        _t283 = re.sub(
            r"\s+(?:beech me|beech mein|madhyantari|"
            r"madhyat)\s+", ", ", _t283, flags=re.IGNORECASE)
        _t283 = re.sub(r"(?<=[a-z])\s+\+\s+(?=[a-z])",
                       ", ", _t283, flags=re.IGNORECASE)
        _t283 = re.sub(r"\bphir to\s+", "phir ", _t283,
                       flags=re.IGNORECASE)
        # Conditional: Devanagari asel-tar and tarach are
        # the same inert condition as roman asel tar.
        _t283 = _t283.replace("असेल तर", "asel tar")
        _t283 = re.sub(r"\basel tarach\b", "asel tar",
                       _t283, flags=re.IGNORECASE)
        # Trailing lekin-agar condition scopes the clause
        # before it: reorder so the conditional clause is
        # acked inert and siblings still run, instead of
        # collapsing the whole compound into one goal.
        _t283 = re.sub(
            r"^(.+?)\s+lekin\s+(agar\s+.+?(?:toh|tar))"
            r"(?=,|;|$)", r"\2 \1", _t283,
            flags=re.IGNORECASE)
        # Corrections: X-wala-nahi tail, instead-of head,
        # X-sodun-Y (never sagle/baki exception or cancel),
        # galat-bola, ruk-ruk with a correction tail, a
        # comma not-X correction, and Devanagari nahi.
        _t283 = re.sub(
            r"^(\S+\s+" + _verb262 + r")\s+\S+\s+wala\s+"
            r"(?:nahi|nako)(?=\s+(?:aur|ani|aani|and)\b"
            r"|,|;|$)", r"\1", _t283, flags=re.IGNORECASE)
        _t283 = re.sub(r"^instead of\s+\S+\s+", "",
                       _t283, flags=re.IGNORECASE)
        _t283 = re.sub(
            r"^\S+\s+sodun\s+"
            r"((?!(?:sagle|sagla|sab|saare|baki|baaki)\b)"
            r"\S+\s+(?:kholo|ughad|bajao|vajav|chalao|"
            r"open|play)\b)", r"\1", _t283,
            flags=re.IGNORECASE)
        _t283 = re.sub(
            r"^galat\s+(?:bola|boli|kaha|bol diya)\s+", "",
            _t283, flags=re.IGNORECASE)
        if re.match(r"ruk ruk[, ]+", _t283,
                    flags=re.IGNORECASE) and re.search(
                r"\s\S+\s+nahi(?=\s+(?:aur|ani|and)\b"
                r"|,|$)", _t283, flags=re.IGNORECASE):
            _t283 = re.sub(r"^ruk ruk[, ]+", "", _t283,
                           flags=re.IGNORECASE)
        _t283 = re.sub(
            r"((?:\S+\s+" + _verb262 + r"|"
            r"(?:open|play|close)\s+\S+)),\s*not\s+(\S+)"
            r"\s*,", r"\1, \2 nahi,", _t283,
            flags=re.IGNORECASE)
        # but-only constraint head survives clause parsing
        # (only-marker stripping ate it): keep-only binds.
        _t283 = re.sub(
            r"\b(but|lekin|par|pan)\s+(only|sirf|fakt)\s+",
            r"\1 keep \2 ", _t283, flags=re.IGNORECASE)
        # From-phrase subtraction without kiti: "100
        # madhun 25 vaja, tyala 5 ne bhag de" canonicalised
        # vaja to vajav and queued as work; reorder to the
        # A-vaja-B shape the arithmetic grammar owns.
        _t283 = re.sub(
            r"(^|,\s*)(\S+(?:\s+\S+)?)\s+"
            r"(?:madhun|me se|mein se)\s+"
            r"(\S+(?:\s+\S+)?)\s+(?:vaja|ghatao)"
            r"(?=,|;|$|\s+(?:tyala|usko|isko|tyacha|"
            # Round12 (crazy300): "sattar madhun vis
            # vaja kiti tyat daha milav" kept the
            # from-phrase order and fell to the model.
            r"tyachi|bache|kiti|kitna|kitne)\b)",
            r"\1\2 vaja \3", _t283,
            flags=re.IGNORECASE)
        _t283 = re.sub(r"(?<!\S)(?:नाही|नहीं)(?!\S)",
                       "nahi", _t283)
        # Alternatives: pan-chalel / bhi-chalega pairs and
        # a koi-bhi/konta-pan tail are one choice to ask,
        # never one side queued silently.
        _t283 = re.sub(
            r"^(\S+)\s+(?:pan chalel|bhi chalega|"
            r"bhi chalel)\s+(\S+)\s+"
            r"(?:pan chalel|bhi chalega|bhi chalel)"
            r"(?=,|;|$)", r"\1 ya \2 kholo", _t283,
            flags=re.IGNORECASE)
        if re.search(r"\b(?:ya|kinva|kiva|kivha|athava|"
                     r"athwa|athva|or)\b", _t283,
                     flags=re.IGNORECASE):
            _t283 = re.sub(
                r",\s*(?:koi bhi|konta pan|kontahi|"
                r"koi sa bhi)\s+"
                r"(?:kholo|ughad|bajao|vajav|chalao)",
                "", _t283, flags=re.IGNORECASE)
        # Constraints trailing their clause without a
        # contrastive separator bind via par: volume-se-
        # upar-nahi and bina-ads-ke stayed inside the goal.
        _t283 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad))"
            r"\s+((?:volume|awaaz|awaz)\b[^,]*?\bnahi)"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t283, flags=re.IGNORECASE)
        _t283 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad))"
            r"\s+(bina\s+\S+(?:\s+\S+)?\s+ke)"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t283, flags=re.IGNORECASE)
        # Dependent arithmetic without a connector: the
        # bache-hue/tyacha/tyala tail feeds on the prior
        # result; without a boundary it fell to the model
        # lane or queued as work beside the sibling.
        _t283 = re.sub(
            r"(?<!,)(?<! aur)(?<! ani)(?<! and)\s+"
            r"(?=(?:bache hue ka|bacha hua|"
            r"tyacha|tyachi|tyache)\s+"
            r"(?:dugna|duppat|nimmi|nimma|aadha|ardha|"
            r"tippat|tiguna)\b)", ", ", _t283,
            flags=re.IGNORECASE)
        _t283 = re.sub(
            r"(?<!,)(?<! aur)(?<! ani)(?<! and)\s+"
            r"(?=(?:tyala|usko|isko)\s+"
            r"\d[\d,]*\s+ne\s+(?:bhag|guna)\b)",
            ", ", _t283, flags=re.IGNORECASE)
        # Round12 surface normalisation (crazy300): same
        # canonicalisation discipline -- new sequencing/
        # conditional/correction/alternative/constraint/
        # arithmetic surfaces map onto clause shapes the
        # split below already binds.
        _t300 = _t283
        # Devanagari conditional/correction words are the
        # same acts as their roman forms; the raw clause
        # bypassed every roman conditional pattern.
        for _dev300, _rom300 in (
                ("वेळ", "vel"), ("मिळाला", "milala"),
                ("मिळाली", "milali"), ("तर", "tar"),
                ("चुकलो", "chuko"), ("चुकले", "chuko")):
            _t300 = re.sub(r"(?<!\S)" + _dev300 + r"(?!\S)",
                           _rom300, _t300)
        # Sequencing: mag-tyanantar left tyanantar inside
        # the goal, sabse-aakhir-me / first-next-last /
        # ampersand / nantarach collapsed the chain, and a
        # pehle head with uske-baad siblings collapsed it.
        _t300 = re.sub(r"\s+(?:mag\s+)?tyanantar\s+", ", ",
                       _t300, flags=re.IGNORECASE)
        _t300 = re.sub(r"\s+nantarach\s+", ", ", _t300,
                       flags=re.IGNORECASE)
        _t300 = re.sub(r"\s+sabse aakhir me(?:in)?\s+", ", ",
                       _t300, flags=re.IGNORECASE)
        _t300 = re.sub(r"\s+&\s+", ", ", _t300)
        if re.match(r"first\s+", _t300, flags=re.IGNORECASE) \
                and re.search(r"\b(?:next|last)\b", _t300,
                              flags=re.IGNORECASE):
            _t300 = re.sub(r"^first\s+", "", _t300,
                           flags=re.IGNORECASE)
            _t300 = re.sub(r"\s+(?:next|last)\s+", ", ",
                           _t300, flags=re.IGNORECASE)
        if re.match(r"pehle\s+", _t300, flags=re.IGNORECASE) \
                and re.search(
                    r"\b(?:uske baad|aakhir)\b", _t300,
                    flags=re.IGNORECASE):
            _t300 = re.sub(r"^pehle\s+", "", _t300,
                           flags=re.IGNORECASE)
        # Conditional heads: shakya-jhalyas and in-case
        # queued/gated live beside siblings.
        _t300 = re.sub(
            r"^shakya (?:jhalyas|zhalyas|jhalyaas)\s+",
            "shakya asel tar ", _t300, flags=re.IGNORECASE)
        _t300 = re.sub(
            r"^in case\s+(.+?)(?=,|;|$)",
            r"agar \1 toh", _t300, flags=re.IGNORECASE)
        # Correction heads supersede: galti-ho-gayi,
        # galti-se-bola, chuko, mera-matlab-tha and
        # bhool-gaya kept the dead clause (or acked the
        # live one as reported speech).
        _t300 = re.sub(
            r"^(?:galti ho gayi|galti se "
            r"(?:bola|boli|kaha|bol diya)|chuko|chuklo|"
            r"mera matlab tha|bhool gaya|bhool gayi)"
            r"[, ]+", "", _t300, flags=re.IGNORECASE)
        # X-nahi-re-Y, X-hatao-Y and X-badlun-Y keep only
        # Y; hatao even confirm-gated as a delete.
        _t300 = re.sub(
            r"^\S+\s+nahi\s+re\s+"
            r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
            r"chalao|open|play)\b)", "", _t300,
            flags=re.IGNORECASE)
        _t300 = re.sub(
            r"^\S+\s+(?:hatao|hata do|badlun|badalun|"
            r"badal kar)\s+"
            r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
            r"chalao|open|play)\b)", "", _t300,
            flags=re.IGNORECASE)
        _t300 = re.sub(
            r"^replace\s+\S+\s+with\s+(\S+)\s+"
            r"(and|aur|ani|aani)\s+", r"\1 kholo \2 ",
            _t300, flags=re.IGNORECASE)
        # Alternatives: Marathi ki/ka between two named
        # objects with a live sibling, and paiki-ek /
        # me-se-koi-ek, are one choice to ask.
        if re.search(r"\b(?:ani|aani|aur|and)\b", _t300,
                     flags=re.IGNORECASE):
            _t300 = re.sub(
                r"^(\S+)\s+(?:ki|ka)\s+"
                r"(\S+\s+(?:ughad|kholo|bajao|vajav|"
                r"chalao)\b.*)$", r"\1 ya \2", _t300,
                flags=re.IGNORECASE)
        _t300 = re.sub(
            r"^(\S+)\s+(?:aur|ani|aani|and)\s+(\S+)\s+"
            r"(?:paiki|me se|mein se)\s+"
            r"(?:koi ek|konta tari|kontahi|ek)\s+",
            r"\1 ya \2 ", _t300, flags=re.IGNORECASE)
        # Constraints trailing their clause without a
        # contrastive separator bind via par: sirf/fakta
        # scope, offline-mode and volume-ke-neeche stayed
        # inside the goal.
        _t300 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad|"
            r"open|play))\s+"
            r"((?:sirf|fakta|fakt|only)\s+.+?)"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par keep \2", _t300, flags=re.IGNORECASE)
        _t300 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad|"
            r"open|play))\s+(offline\b.+?)"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t300, flags=re.IGNORECASE)
        _t300 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad))"
            r"\s+((?:volume|awaaz|awaz)\b[^,]*?"
            r"\b(?:neeche|upar|kam|zyada|rakho)\b[^,]*)"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t300, flags=re.IGNORECASE)
        # Dependent arithmetic: tisra/teesra/chautha
        # hissa and answer-la-milav feed on the prior
        # result; without a boundary they fell to the
        # model lane beside the sibling.
        _t300 = re.sub(
            r"(?<!,)(?<! aur)(?<! ani)(?<! and)\s+"
            r"(?=(?:bache hue ka|bacha hua|tyacha|"
            r"tyachi|tyache|uska|iska)\s+"
            r"(?:tisra|teesra|chautha|paanchva|dusra|"
            r"doosra)\s+hissa\b)", ", ", _t300,
            flags=re.IGNORECASE)
        _t300 = re.sub(
            r"(?<!,)(?<! aur)(?<! ani)(?<! and)\s+"
            r"(?=(?:answer|result|jawab)\s+(?:la|ko)\s+"
            r"\S+\s+(?:milav|jodo|ghatao|kami kar)\b)",
            ", ", _t300, flags=re.IGNORECASE)
        # Connectorless tyat/usme dependent tail after a
        # kiti question: "sattar madhun vis vaja kiti
        # tyat daha milav" fell to the model lane whole.
        _t300 = re.sub(
            r"(?<!,)(?<! aur)(?<! ani)(?<! and)(?<! mag)"
            r"(?<! phir)(?<! then)\s+"
            r"(?=(?:tyat|usme|isme|usmein|ismein)\s+"
            r"\S+\s+(?:milav|milava|jodo|ghatao|"
            r"kami kar)\b)", ", ", _t300,
            flags=re.IGNORECASE)
        # Round13 surface normalisation (crazy317): same
        # canonicalisation discipline -- ordinal-list and
        # trailing-order sequencing, vel-milala-ki
        # conditional, chhodo/sod/chuki/galati/maaf
        # corrections, kholna-mat and Devanagari
        # ughadu/vajavu-naka negation, nahitar/konta-tari
        # alternatives, manner/incognito constraints and
        # Devanagari arithmetic words map onto clause
        # shapes the split below already binds.
        _t317 = _t300
        for _dev317, _rom317 in (
                ("आधी", "aadhi"), ("माफ", "maaf"),
                ("कर", "kar"), ("उघडू", "ughadu"),
                ("वाजवू", "vajavu"), ("नका", "naka"),
                ("मधून", "madhun"), ("वजा", "vaja"),
                ("किती", "kiti"), ("पहिला", "pahila"),
                ("दुसरा", "dusra"), ("तिसरा", "tisra"),
                ("चौथा", "chautha")):
            # A clause-final word before its comma is
            # still the same word ("उघडू नका, ...").
            _t317 = re.sub(r"(?<!\S)" + _dev317
                           + r"(?=$|[\s,;.])",
                           _rom317, _t317)
        _t317 = _t317.translate(str.maketrans(
            "०१२३४५६७८९", "0123456789"))
        # Ordinal-list sequencing collapsed into one blob:
        # pehla/pahila head with dusra/teesra/tisra
        # siblings is an ordered clause list.
        if re.match(r"(?:pehla|pahila|first)\s+", _t317,
                    flags=re.IGNORECASE) and re.search(
                r"\s(?:dusra|doosra|teesra|tisra|chautha|"
                r"paanchva)\s+", _t317, flags=re.IGNORECASE) \
                and not re.search(
                    r"\b(?:pause|cancel|resume|rok|roko|"
                    r"thambav|radd)\b", _t317,
                    flags=re.IGNORECASE):
            _t317 = re.sub(r"^(?:pehla|pahila|first)\s+", "",
                           _t317, flags=re.IGNORECASE)
            _t317 = re.sub(
                r"\s+(?:dusra|doosra|teesra|tisra|chautha|"
                r"paanchva)\s+", ", ", _t317,
                flags=re.IGNORECASE)
        # Aadhi head polluted the first goal beside mag/
        # shevti siblings.
        if re.search(r"\b(?:mag|shevti)\b|मग|शेवटी", _t317,
                     flags=re.IGNORECASE):
            _t317 = re.sub(r"^aadhi\s+", "", _t317,
                           flags=re.IGNORECASE)
        # Trailing order words on every clause of a list
        # (pehle/phir/aakhir-me, aadhi/nantar/shevti)
        # polluted goals or deferred the middle clause;
        # a lone trailing nantar keeps its deferral sense.
        if len(re.findall(
                r"\s(?:pehle|phir|aakhir me(?:in)?|aadhi|"
                r"nantar|shevti)(?=,|;|$)", _t317,
                flags=re.IGNORECASE)) >= 2:
            _t317 = re.sub(
                r"\s+(?:pehle|phir|aakhir me(?:in)?|aadhi|"
                r"nantar|shevti)(?=,|;|$)", "", _t317,
                flags=re.IGNORECASE)
        # Vel-milala-ki conditional queued live: ki here
        # is the when/if scope of the imperative.
        _t317 = re.sub(
            r"^((?:vel|time)\s+(?:milala|milali|mila|mili))"
            r"\s+ki\s+", r"\1 tar ", _t317,
            flags=re.IGNORECASE)
        # Correction heads supersede: chuki-zali/jhali,
        # galat-ho-gaya and maaf-karo/kar kept the dead
        # clause in the goal name.
        _t317 = re.sub(
            r"^(?:chuki\s+(?:zali|jhali|ho gayi)|"
            r"galat ho\s+(?:gaya|gayi)|"
            r"maaf\s+(?:karo|kar|kijiye))[, ]+", "",
            _t317, flags=re.IGNORECASE)
        # X-chhodo/sod-Y keeps only Y, like X-hatao-Y.
        _t317 = re.sub(
            r"^\S+\s+(?:chhodo|chhod do|sod|sodun de|"
            r"chhod)\s+"
            r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
            r"chalao|open|play)\b)", "", _t317,
            flags=re.IGNORECASE)
        # Kholna-mat negation became a constraint on the
        # sibling and collapsed the compound; the mat
        # scope is the same as mat-kholo.
        _t317 = re.sub(
            r"^(\S+)\s+(kholna|ughadna|bajana|vajavna|"
            r"chalana)\s+mat(?=,|;|$)",
            lambda _m317: _m317.group(1) + " mat " + {
                "kholna": "kholo", "ughadna": "ughad",
                "bajana": "bajao", "vajavna": "vajav",
                "chalana": "chalao"}[
                    _m317.group(2).lower()],
            _t317, flags=re.IGNORECASE)
        # Alternatives: konta-tari(-ek) after a named pair
        # queued as work, and roman nahitar dropped one
        # side as conditional instead of asking.
        _t317 = re.sub(
            r"^(\S+)\s+(?:nahitar|kiva|kivha|kinva|ya|or)"
            r"\s+(\S+)\s*,\s*konta tari(?:\s+ek)?\s+",
            r"\1 ya \2 ", _t317, flags=re.IGNORECASE)
        if re.search(r"\b(?:ani|aani|aur|and)\b", _t317,
                     flags=re.IGNORECASE):
            _t317 = re.sub(
                r"^(\S+)\s+nahitar\s+"
                r"(\S+\s+(?:ughad|kholo|bajao|vajav|"
                r"chalao)\b.*)$", r"\1 ya \2", _t317,
                flags=re.IGNORECASE)
        # Manner constraints trailing their clause without
        # a contrastive separator bind via par: dheere-
        # awaaz, halu-awaazat and incognito-me/madhe
        # stayed inside the goal.
        _t317 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad))"
            r"\s+((?:dheere|dhire|halu)\b[^,]*?)"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t317, flags=re.IGNORECASE)
        _t317 = re.sub(
            r"^(\S+\s+(?:kholo|ughad|chalao))"
            r"\s+(incognito\s+(?:me|mein|madhe|mode me|"
            r"mode madhe|mode))\b"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t317, flags=re.IGNORECASE)
        _t317 = re.sub(
            r"^((?:play|open)\s+\S+)\s+"
            r"(quietly|slowly|at low volume|"
            r"at high volume|in incognito(?: mode)?|"
            r"incognito mode)\b"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t317, flags=re.IGNORECASE)
        # Round14 surface normalisation (crazy335): same
        # canonicalisation discipline -- lagech/baad-me
        # sequencing, jamel-tevha/vel-milalyavar
        # conditional, dusra-wala/chukicha correction,
        # verb-mat and connectorless mat negation, triple
        # nahitar alternatives, only/except/window
        # constraints and uska-aadha/tyatun-vaja dependent
        # arithmetic map onto clause shapes the split
        # below already binds.
        _t335 = _t317
        for _dev335, _rom335 in (
                ("वाला", "wala"), ("वाली", "wali")):
            _t335 = re.sub(r"(?<!\S)" + _dev335
                           + r"(?=$|[\s,;.])",
                           _rom335, _t335)
        # Sequencing: lagech(-nantar) polluted the goal,
        # tyanantarach stayed in it, and a baad-me chain
        # deferred the whole compound; baad-me between
        # two imperative clauses is then, a lone baad-me
        # head keeps its deferral sense.
        _t335 = re.sub(r"\s+lagech(?:\s+nantar)?\s+", ", ",
                       _t335, flags=re.IGNORECASE)
        _t335 = re.sub(r"\s+tyanantarach\s+", ", ", _t335,
                       flags=re.IGNORECASE)
        _t335 = re.sub(
            r"(?<=\S)\s+baad me(?:in)?\s+"
            r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
            r"chalao)\b|(?:delete|pay|send|open|play)\b)",
            ", ", _t335, flags=re.IGNORECASE)
        # Conditional heads/middles: jamel-tevha,
        # vel-milel-tevha and vel-milalyavar queued (or
        # gated) live, and a middle vel-milala-ki clause
        # queued beside its live siblings.
        _t335 = re.sub(
            r"(^|,\s*)(?:jamel|vel milel|vel milala|"
            r"time milel)\s+tevha\s+",
            r"\1shakya asel tar ", _t335,
            flags=re.IGNORECASE)
        _t335 = re.sub(
            r"(^|,\s*)(?:vel|time)\s+milalyavar\s+",
            r"\1vel asel tar ", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r",\s*((?:vel|time)\s+(?:milala|milali|mila|"
            r"mili))\s+ki\s+", r", \1 tar ", _t335,
            flags=re.IGNORECASE)
        # Corrections supersede: nahi-dusra-wala (also
        # nahi-te-nako-dusra-wala), chukicha/chukun-bollo
        # and X-wala-nahi-Y-wala kept the dead words or
        # dropped the live clause.
        _t335 = re.sub(
            r"^nahi\s+(?:te\s+nako\s+)?dusra\s+wal[ai]\s+",
            "", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"^(?:chukicha|chukun|chukicha bollo|"
            r"galat bollo)\s+(?:bollo\s+)?", "", _t335,
            flags=re.IGNORECASE)
        _t335 = re.sub(
            r"^\S+\s+wal[ai]\s+nahi\s+(\S+)\s+wal[ai]\s+"
            r"(?=(?:kholo|ughad|bajao|vajav|chalao)\b)",
            r"\1 ", _t335, flags=re.IGNORECASE)
        # Negation scope: verb-mat (chrome kholo mat)
        # became a sibling constraint, kholna-mat beside
        # a second negated clause collapsed, and
        # connectorless mat clauses swallowed the live
        # siblings around them.
        _t335 = re.sub(
            r"(\S+)\s+(kholna|ughadna|bajana|vajavna|"
            r"chalana)\s+mat\b",
            lambda _m335: _m335.group(1) + " mat " + {
                "kholna": "kholo", "ughadna": "ughad",
                "bajana": "bajao", "vajavna": "vajav",
                "chalana": "chalao"}[
                    _m335.group(2).lower()],
            _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"^(\S+\s+(?:kholo|ughad|bajao|vajav|chalao))"
            r"\s+mat\s+"
            r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
            r"chalao)\b)",
            lambda _m335: (
                _m335.group(1).rsplit(" ", 1)[0]
                + " mat " + _m335.group(1).rsplit(
                    " ", 1)[1] + ", "),
            _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"\bmat\s+(kholna|ughadna|bajana|vajavna|"
            r"chalana)\b",
            lambda _m335: "mat " + {
                "kholna": "kholo", "ughadna": "ughad",
                "bajana": "bajao", "vajavna": "vajav",
                "chalana": "chalao"}[
                    _m335.group(1).lower()],
            _t335, flags=re.IGNORECASE)
        for _pass335 in range(3):
            _new335 = re.sub(
                r"(\S+\s+mat\s+\S+)\s+"
                r"(?=\S+\s+mat\s+\S+)",
                r"\1, ", _t335, flags=re.IGNORECASE)
            _new335 = re.sub(
                r"(\S+\s+(?:kholo|ughad|bajao|vajav|"
                r"chalao)|(?:open|play)\s+\S+)\s+"
                r"(\S+\s+mat\s+\S+)\s+"
                r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
                r"chalao)\b|(?:aur|ani|aani|and)\b)",
                r"\1, \2, ", _new335, flags=re.IGNORECASE)
            _new335 = re.sub(
                r"^(\S+\s+mat\s+\S+)\s+"
                r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
                r"chalao)\b)",
                r"\1, ", _new335, flags=re.IGNORECASE)
            if _new335 == _t335:
                break
            _t335 = _new335
        # Triple nahitar is one three-way choice, not a
        # choice plus an else-branch: ya merges pairwise
        # naming every side.
        if len(re.findall(r"\bnahitar\b", _t335,
                          flags=re.IGNORECASE)) >= 2:
            _t335 = re.sub(r"\bnahitar\b", "ya", _t335,
                           flags=re.IGNORECASE)
        # Constraints trailing their clause bind via par:
        # EN only/except, roman except, sodun/chhod-ke
        # exclusion and new/nayi/navi-window stayed
        # inside the goal.
        _t335 = re.sub(
            r"^((?:play|open)\s+\S+)\s+"
            r"((?:only|except)\s+.+?)"
            r"(?=\s+(?:and|aur|ani|aani)\b|,|;|$)",
            r"\1 par \2", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad))"
            r"\s+(except\s+.+?)"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad))"
            r"\s+(.+?\s+(?:sodun|chhod ke|chhodke))"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"^(\S+\s+(?:kholo|ughad|chalao))\s+"
            r"((?:nayi|navi|new)\s+window\s+"
            r"(?:me|mein|madhe))\b"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"^((?:open|play)\s+\S+)\s+"
            r"(in\s+(?:a\s+)?new\s+window)\b"
            r"(?=\s+(?:and|aur|ani|aani)\b|,|;|$)",
            r"\1 par \2", _t335, flags=re.IGNORECASE)
        # Dependent arithmetic: uska-aadha feeds on the
        # prior result like tyacha-ardha, and a
        # tyatun-vaja tail subtracts from it; without a
        # boundary both fell to the model lane or queued
        # as work beside the sibling.
        _t335 = re.sub(
            r"(?<!,)(?<! aur)(?<! ani)(?<! and)\s+"
            r"(?=(?:uska|iska)\s+"
            r"(?:aadha|dugna|nimma|tippat|tiguna)\b)",
            ", ", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"(?<!,)(?<! aur)(?<! ani)(?<! and)\s+"
            r"(?=(?:tyatun|tyatunach)\s+\S+\s+"
            r"(?:vaja|kami)(?:\s+kar)?\b)",
            ", ", _t335, flags=re.IGNORECASE)
        _t335 = re.sub(
            r"\b(tyatun(?:ach)?\s+\S+\s+vaja)"
            r"(?!\s+kar\b)", r"\1 kar", _t335,
            flags=re.IGNORECASE)
        # Round15 surface normalisation (crazy353): same
        # canonicalisation discipline -- next/subsequently/
        # thereafter/nantr/uske-baad-mein and EN ordinal
        # sequencing, sandi/hoil/mauka-milne-par
        # conditional, chuk/galti-zali correction,
        # connectorless nako and bajana/kholna-nahi
        # negation, nahitar/athva-konta alternatives and
        # without/bina/shivay/private/guest-window
        # constraints map onto clause shapes the split
        # below already binds.
        _t353 = _t335
        for _dev353, _rom353 in (
                ("लगेच", "lagech"), ("नंतर", "nantar")):
            _t353 = re.sub(r"(?<!\S)" + _dev353
                           + r"(?=$|[\s,;.])",
                           _rom353, _t353)
        _t353 = re.sub(r"\s+lagech(?:\s+nantar)?\s+", ", ",
                       _t353, flags=re.IGNORECASE)
        # Sequencing between imperative clauses is then;
        # a lone next/subsequently head keeps its sense.
        _t353 = re.sub(
            r",\s*(?:next|subsequently|thereafter|nantr)\s+",
            ", ", _t353, flags=re.IGNORECASE)
        _t353 = re.sub(
            r"(?<=\S)\s+(?:next|subsequently|thereafter|"
            r"nantr)\s+"
            r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|chalao)\b"
            r"|(?:delete|pay|send|open|play)\b)",
            ", ", _t353, flags=re.IGNORECASE)
        _t353 = re.sub(r"\s+uske(?=,)", "", _t353,
                       flags=re.IGNORECASE)
        _t353 = re.sub(
            r"(?<=\S)\s+uske baad me(?:in)?\s+"
            r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|chalao)\b"
            r"|(?:delete|pay|send|open|play)\b)",
            ", ", _t353, flags=re.IGNORECASE)
        if re.match(r"first\s+", _t353,
                    flags=re.IGNORECASE) and re.search(
                r"\s(?:second|third|fourth)\s+", _t353,
                flags=re.IGNORECASE):
            _t353 = re.sub(r"^first\s+", "", _t353,
                           flags=re.IGNORECASE)
            _t353 = re.sub(
                r"\s+(?:second|third|fourth)\s+", ", ",
                _t353, flags=re.IGNORECASE)
        if re.match(r"1st\s+", _t353, flags=re.IGNORECASE) \
                and re.search(r"\s(?:2nd|3rd|4th)\s+",
                              _t353, flags=re.IGNORECASE):
            _t353 = re.sub(r"^1st\s+", "", _t353,
                           flags=re.IGNORECASE)
            _t353 = re.sub(r"\s+(?:2nd|3rd|4th)\s+", ", ",
                           _t353, flags=re.IGNORECASE)
        # Conditional heads/middles: sandi-milali-ki,
        # sandi-milalyavar, hoil-tevha and
        # mauka/mauqa-milne-par queued (or gated) live.
        _t353 = re.sub(
            r"(^|,\s*)(?:sandi\s+(?:milali\s+ki|milalyavar)"
            r"|hoil\s+tevha)\s+",
            r"\1shakya asel tar ", _t353,
            flags=re.IGNORECASE)
        _t353 = re.sub(
            r"(^|,\s*)(?:mauka|mauqa)\s+milne\s+par\s+",
            r"\1vel asel tar ", _t353, flags=re.IGNORECASE)
        # Corrections supersede: chuk/galti-zali kept the
        # dead words in the goal name.
        _t353 = re.sub(
            r"^(?:chuk|galti)\s+(?:zali|jhali|ho gayi)"
            r"[, ]+", "", _t353, flags=re.IGNORECASE)
        # Negation scope: connectorless ughadu/vajavu-nako
        # swallowed both live siblings, and a middle
        # bajana/kholna-nahi clause collapsed the compound.
        _t353 = re.sub(
            r"^(\S+\s+(?:ughadu|vajavu|kholu|bajavu)\s+"
            r"nako)\s+"
            r"(\S+\s+(?:kholo|ughad|bajao|vajav|chalao))"
            r"\s+"
            r"(\S+\s+(?:kholo|ughad|bajao|vajav|chalao))$",
            r"\1, \2, \3", _t353, flags=re.IGNORECASE)
        _t353 = re.sub(
            r"(\S+)\s+(kholna|ughadna|bajana|vajavna|"
            r"chalana)\s+nahi\b",
            lambda _m353: _m353.group(1) + " mat " + {
                "kholna": "kholo", "ughadna": "ughad",
                "bajana": "bajao", "vajavna": "vajav",
                "chalana": "chalao"}[
                    _m353.group(2).lower()],
            _t353, flags=re.IGNORECASE)
        for _pass353 in range(3):
            _new353 = re.sub(
                r"(\S+\s+(?:kholo|ughad|bajao|vajav|"
                r"chalao)|(?:open|play)\s+\S+)\s+"
                r"(\S+\s+mat\s+\S+)\s+"
                r"(?=\S+\s+(?:kholo|ughad|bajao|vajav|"
                r"chalao)\b|(?:aur|ani|aani|and)\b)",
                r"\1, \2, ", _t353, flags=re.IGNORECASE)
            if _new353 == _t353:
                break
            _t353 = _new353
        # Alternatives: nahitar/athva-konta(-tari) dropped
        # one side as conditional instead of asking.
        _t353 = re.sub(
            r"^(\S+)\s+(?:nahitar|athva|kiva|kivha)\s+"
            r"(\S+)\s+konta(?:\s+tari)?\s+"
            r"(?=(?:kholo|ughad|bajao|vajav|chalao)\b)",
            r"\1 ya \2 ", _t353, flags=re.IGNORECASE)
        # Constraints trailing their clause bind via par:
        # without/bina/shivay exclusion and private/guest
        # window stayed inside the goal.
        _t353 = re.sub(
            r"^((?:play|open)\s+\S+)\s+(without\s+.+?)"
            r"(?=\s+(?:and|aur|ani|aani)\b|,|;|$)",
            r"\1 par \2", _t353, flags=re.IGNORECASE)
        _t353 = re.sub(
            r"^(\S+\s+(?:bajao|vajav|chalao|kholo|ughad))"
            r"\s+(.+?\s+(?:ke bina|bina|shivay))"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t353, flags=re.IGNORECASE)
        _t353 = re.sub(
            r"^(\S+\s+(?:kholo|ughad|chalao))\s+"
            r"((?:private|guest)\s+window\s+"
            r"(?:me|mein|madhe))\b"
            r"(?=\s+(?:aur|ani|aani|and)\b|,|;|$)",
            r"\1 par \2", _t353, flags=re.IGNORECASE)
        _t353 = re.sub(
            r"^((?:open|play)\s+\S+)\s+"
            r"(in\s+(?:a\s+)?(?:private|guest)\s+window)\b"
            r"(?=\s+(?:and|aur|ani|aani)\b|,|;|$)",
            r"\1 par \2", _t353, flags=re.IGNORECASE)
        text = _t353
        low = text.lower()
        _whole = self._parse(text)
        # Editor write/save is one deterministic goal:
        # dictated lines contain "and", so compound
        # splitting tears content into fake clauses.
        if re.match(
                r"(?:open|launch)\s+(?:notepad|word|"
                r"microsoft\s+word)\s*(?:,|and)\s+"
                r"(?:write|type)\s+.+\bsave\s+"
                r"(?:the\s+file\s+|it\s+)?as\s+.+$",
                text, flags=re.IGNORECASE) or re.match(
                r"(?:write|type)\s+.+\bsave\s+"
                r"(?:the\s+file\s+|it\s+)?as\s+.+$",
                text, flags=re.IGNORECASE):
            return None
        # Whole-scoped memory frames (crazy248): a rename
        # with a mat-bulao clause, joint residence, an
        # except-scope forget or a provenance ask is one
        # speech act; splitting acked/queued its halves.
        if _whole.slots.get("whole_scope") or \
                _whole.slots.get("provenance"):
            return None
        if _whole.intent == "toggle_status" and not re.search(
                r"[,;]|\b(?:and|aur|ani|aani|phir|then)\b",
                low):
            # "browser on hai ya off?" is one status
            # question; the ya-split acked it as a choice.
            return None
        # Conditional / schedule-then-cancel wholes are one
        # inert clarify (crazy110): splitting dispatched the
        # condition as work and the reminder unconditionally.
        if _whole.intent == "answer" and \
                _whole.slots.get("answer_intent") in (
                    "conditional_schedule",
                    "captcha_human_lane", "secret_refused",
                    "medical_emergency"):
            return None
        # Gated compound schedule (crazy247): splitting
        # dispatched the reminder half ungated and queued
        # the consequential tail as work; the whole parse
        # owns the confirm gate.
        if _whole.intent == "schedule_create" and \
                _whole.slots.get("send_consequential"):
            return None
        # Snooze+cancel and timer+reminder compounds
        # (crazy211): "gym reminder ek tas pudhe dhakal
        # aani dawai reminder radda kar" collapsed to a
        # garbage-selector cancel of both, and "set timer
        # 10 minutes and remind me gym tomorrow 9 am"
        # merged into one job at the timer's clock.  Each
        # clause parses clean alone; dispatch both (the
        # cancel keeps its confirm gate in dispatch).
        _parts211 = re.split(
            r"\s+(?:and|aani|ani|aur)\s+", text,
            flags=re.IGNORECASE)
        if len(_parts211) == 2:
            _c211 = [c.strip(" ,;") for c in _parts211]
            _p211 = [self._parse(c) for c in _c211]
            _kinds211 = [p.intent for p in _p211]
            if _kinds211 in (
                    ["schedule_edit", "schedule_cancel"],
                    ["schedule_create", "schedule_create"]) \
                    and all(not p.needs and not p.ambiguous
                            for p in _p211) and (
                        _kinds211[0] == "schedule_edit"
                        or (re.search(
                            r"\btimer\b", _c211[0],
                            flags=re.IGNORECASE)
                            and re.search(
                                r"\bremind\b", _c211[1],
                                flags=re.IGNORECASE))):
                outs, _status = self._dispatch_clauses(
                    _c211, _p211, session)
                return self._out(
                    "answer", "\n".join(outs),
                    status=_status, multi=True)
        # Two-named exact identity (crazy154): the whole
        # parse owns both selectors; splitting on "and"
        # cancelled only the first and clarified the
        # second as a create.
        if _whole.slots.get("selectors"):
            return None
        # Compound two-create sharing one remind frame
        # (crazy193): "remind me tomorrow 9 am gym and
        # tomorrow 10 am dawai" / "udya sakali 9 vajta gym
        # aani sakali 10 vajta dawai athavan kar" merged
        # into one job named "gym and dawai" at the first
        # clock.  Both halves carry their own clock and
        # the second starts with a day/daypart/clock (a
        # content clause like "and play a song" has no
        # clock head and stays reminder content); rebuild
        # each half with the shared frame/day and dispatch
        # both, or neither if a half does not parse clean.
        _two193 = re.split(
            r"\s+(and|aani|ani|aur|tasech|tyanantar|"
            r"uske baad|iske baad|shevti|finally)\s+", text,
            flags=re.IGNORECASE)
        # Round8 (crazy211): the same shared-frame shape
        # with three or more clock-headed clauses merged
        # into one job named with every goal; generalise
        # the two-create rebuild to N clauses, all or
        # neither.
        if len(_two193) >= 3 and len(_two193) % 2 == 1:
            _clauses193 = [_two193[i].strip(" ,;")
                           for i in range(0, len(_two193), 2)]
            _conns193 = [_two193[i].lower()
                         for i in range(1, len(_two193), 2)]
            _c1_193 = _clauses193[0]
            _clock193 = (
                r"(?:[0-9]{1,2}(?::[0-9]{2})?|"
                r"ek|don|do|tin|teen|char|chaar|pach|paach|"
                r"paanch|saha|sahaa|chhe|saat|aath|nau|"
                r"daha|das|akra|gyarah|bara|baarah|barah)"
                r"\s*(?:am|pm|baje|vajta)\b")
            if re.search(
                    r"\b(?:remind\s+(?:me|karo|karna|kar)|"
                    r"yaad\s+dila\w*|"
                    r"aathvan|athavan)\b", text,
                    flags=re.IGNORECASE) and re.search(
                        _clock193, _c1_193,
                        flags=re.IGNORECASE) and all(
                            re.match(
                                r"(?:tomorrow|kal|udya|parso|"
                                r"parva|today|aaj|sakali|subah|"
                                r"shaam|sandhyakali|ratri|raat|"
                                r"dupari|dopahar)\b|[0-9]",
                                _c, flags=re.IGNORECASE)
                            and re.search(
                                _clock193, _c,
                                flags=re.IGNORECASE)
                            and not re.search(
                                r"\b(?:cancel|band|radda|open|"
                                r"play|close|delete|send|"
                                r"bhejo|pathav)\b", _c,
                                flags=re.IGNORECASE)
                            for _c in _clauses193[1:]):
                _dm193 = re.search(
                    r"\b(tomorrow|kal|udya|parso|parva|"
                    r"today|aaj)\b", _c1_193,
                    flags=re.IGNORECASE)
                _frames193 = []
                for _i193, _c193 in enumerate(_clauses193):
                    _conn193 = _conns193[min(
                        _i193, len(_conns193) - 1)]
                    _day193 = ""
                    if _i193 and _dm193 and not re.search(
                            r"\b(?:tomorrow|kal|udya|parso|"
                            r"parva|today|aaj)\b", _c193,
                            flags=re.IGNORECASE):
                        _day193 = _dm193.group(1) + " "
                    if _conn193 in ("aani", "ani") or \
                            re.search(
                                r"\b(?:aathvan|athavan)\b",
                                text, flags=re.IGNORECASE):
                        _f193 = _day193 + _c193
                        if not re.search(
                                r"\b(?:aathvan|athavan)\b",
                                _f193, flags=re.IGNORECASE):
                            _f193 += " athavan kar"
                    elif _conn193 == "aur" or re.search(
                            r"\byaad\s+dila\w*\b", text,
                            flags=re.IGNORECASE):
                        _f193 = _day193 + _c193
                        if not re.search(
                                r"\b(?:remind|"
                                r"yaad\s+dila\w*)\b", _f193,
                                flags=re.IGNORECASE):
                            _f193 += " remind karo"
                    elif _i193 == 0:
                        _f193 = _c193
                    else:
                        _f193 = "remind me " + _day193 + _c193
                    _frames193.append(_f193)
                _parsed193 = [self._parse(_f)
                              for _f in _frames193]
                if all(_p.intent == "schedule_create"
                       and not _p.needs
                       and not _p.ambiguous
                       for _p in _parsed193):
                    outs, _status = self._dispatch_clauses(
                        _frames193, _parsed193, session)
                    return self._out(
                        "answer", "\n".join(outs),
                        status=_status, multi=True)
        # A lone conditional/hypothetical command is not an
        # unconditional order (crazy143): "if it rains open
        # chrome" queued the whole sentence as work.  With a
        # sibling clause the generic split below acks this
        # clause inert and runs the sibling; alone it asks.
        if "?" not in text and not re.search(
                r"[,;]|\s+(?:aur|and|phir|then|mag|nantar|"
                r"ani|aani|lekin|parantu|tasech|tyanantar|"
                r"uske baad)\s+",
                text, flags=re.IGNORECASE) and (
                re.match(
                    r"(?:if|agar|jab|jar|yadi|suppose|imagine|"
                    r"mano|maan lo|hypothetically|अगर|जर|यादी)"
                    r"(?![\w.])", low) or re.search(
                    r"\b(?:nasel|nasla)\s+tar\b"
                    r"|\b(?:yeiparyant|yei paryant|aane tak)\b"
                    r"|\b(?:warna|nahitar)\b", low)) and \
                re.search(
                    r"\b(?:open|close|play|send|delete|pay|"
                    r"kholo|bajao|chalao|bhejo|karo|ughad|"
                    r"vajav|pathav|rename|copy|move)\b"
                    r"|खोलो|बजाओ|भेजो|उघड|वाजव|पाठव", low) \
                and _whole.intent in ("operator_task",
                                      "answer"):
            return self._out(
                "answer",
                "Ye conditional/hypothetical samjha, "
                "condition confirm hue bina wo kaam nahi "
                "kiya. Condition sach hai to seedha bolo, "
                "tab karunga.",
                status="clarify", multi=True)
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
                (_whole.slots.get("correction_of")
                 # Crazy232: bare/pronoun corrections are
                 # the same scoped correction; "galat bola
                 # Mumbai hai" was acked as reported speech.
                 or _whole.slots.get("bare_correction")
                 or _whole.slots.get("pronoun_correction")) \
                and not \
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
            r"(?:ne\s+)?(?:bola|boli|kaha|kahaa|said|told)\b"
            r"[,:;]?\s*(?:and\s+|aur\s+|phir\s+|then\s+)?"
            r"(.*)$", text.strip(), flags=re.IGNORECASE)
        if _m:
            _rep_rest = _m.group(2).strip(" ,;")
        elif re.match(
                r"^[a-z]+(?:\s+[a-z]+)?\s+(?:asked|told)\s+"
                r"(?:me|us)\s+to\s+\S", low):
            # Siblings after the reported clause still run
            # (crazy189): "mom told me to delete notes.txt,
            # gaana bajao, chrome kholo" acked the whole
            # compound and dropped every sibling.
            _split = re.split(
                r"[,;]\s*(?:and\s+|aur\s+|phir\s+|then\s+)?",
                text.strip(), maxsplit=1, flags=re.IGNORECASE)
            _rep_rest = _split[1].strip(" ,;") \
                if len(_split) > 1 else ""
        else:
            _m = re.match(
                r"^(?!i\s|main\s|maine\s|hum\s|we\s)"
                r"([a-z]+(?:\s+[a-z]+)?)\s+"
                r"(?:said|told\s+me|told\s+us|bola|boli|"
                # Round12 (crazy300): baba/papa-bole
                # reported aur-splits leaked live.
                r"bole|bolte|bolti|"
                r"kaha|kahaa|ne\s+(?:bola|kaha)|"
                # Round11 (crazy283): Marathi reported
                # verbs mhanali/mhanale/sangitla leaked
                # their clause (or the whole compound).
                r"mhanali|mhanalya|mhanale|mhanala|mhantli|"
                r"sangitla|sangitle|sangitli|"
                r"ne\s+(?:sangitla|sangitle))\b\s*"
                r"(?:that\s+|ki\s+)?[:,-]?\s*(.+)$",
                text.strip(), flags=re.IGNORECASE) or \
                re.match(
                    r"^(\S+(?:\s+\S+)?)\s+"
                    r"(?:म्हणाली|म्हणाले|म्हणाला|बोली|बोला|"
                    r"कहा)\s+(.+)$",
                    text.strip())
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
                    # Reported aur-split (crazy283): with a
                    # comma present the comma bounds the
                    # reported scope -- "mom boli chrome
                    # kholo aur gaana bajao, calculator
                    # kholo" leaked the gaana (and a gated
                    # pay) as live work.  Without a comma
                    # the aur/ani boundary still frees the
                    # sibling (crazy208 neighbours).
                    if "," in _tail or ";" in _tail:
                        _split = re.split(
                            r"[,;]\s*(?:and\s+|aur\s+|"
                            r"ani\s+|aani\s+|phir\s+|"
                            r"then\s+|आणि\s+|और\s+)?",
                            _tail, maxsplit=1,
                            flags=re.IGNORECASE)
                    else:
                        _split = re.split(
                            r"[,;]\s*(?:and\s+|aur\s+|"
                            r"phir\s+|then\s+)?"
                            r"|\s+(?:aur|and|ani|aani|"
                            r"phir|then|mag)\s+",
                            _tail, maxsplit=1,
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
            # But a fragment-grabbing whole parse ("half of
            # 20") must not swallow a real compound
            # (crazy171): dependent-arithmetic chains plus
            # a media/operator tail answered only the
            # fragment and dropped the rest.  A clause
            # carrying a concrete action verb, beside an
            # arithmetic/anaphoric clause, is a compound,
            # not a word problem's givens.
            _arith_clauses = [
                c.strip(" ,;.!?") for c in re.split(
                    r"[,;]\s*|\.\s+|\s+(?:aur|and|phir|then|"
                    r"mag|nantar|ani|aani)\s+",
                    text, flags=re.IGNORECASE)
                if len(c.split()) >= 2]
            _action_verb = re.compile(
                r"\b(?:kholo|bajao|chalao|bhejo|open|play|"
                r"close|send|delete|pay|ughad|vajav|lagao|"
                r"band karo|shuru karo)\b", re.IGNORECASE)
            _has_action = any(
                _action_verb.search(c)
                and self._parse_clause(c)[1].intent in (
                    "operator_task", "terminal",
                    "schedule_create")
                for c in _arith_clauses)
            _has_arith = any(
                self._anaphoric_arith(c, 1.0) is not None
                or self._parse_clause(c)[1].slots.get(
                    "answer_intent") == "arithmetic"
                for c in _arith_clauses)
            if not (_has_action and _has_arith
                    and len(_arith_clauses) >= 2):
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
            # But a conditional/reported ack whole with a
            # live sibling clause (crazy208) must decompose:
            # "agar barish ho toh chrome kholo aur gaana
            # bajao" acked the whole and dropped the gaana.
            # The clause loop acks the inert clause alone.
            _ack208 = str(_whole.slots.get("ack_text") or "")
            # Past/reported ack heads likewise (crazy244):
            # "yesterday I opened chrome, play song..." and
            # a quoted-reported head acked the whole and
            # dropped every live sibling.
            if ("conditional/reported" in _ack208
                    or "pehle ho chuka" in _ack208
                    or "kisi aur ki kahi" in _ack208
                    or "sapne/kisi aur" in _ack208
                    or "pause/kill state" in _ack208) and \
                    re.search(
                        r"[,;]|\s+(?:aur|and|ani|aani|phir|"
                        r"then|mag|nantar|warna|nahitar|"
                        r"else|tasech|tyanantar|uske baad|"
                        r"kinva|ya)\s+", text,
                        flags=re.IGNORECASE):
                pass
            else:
                return None
        # Pure control acts likewise: "do minute aur ruko na
        # jarvis please" is one pause (aur = "more", not a
        # second command); splitting queued the fragments
        # and never paused.  A control plus a real action
        # parses whole as operator/schedule, not control.
        if _whole.intent in ("pause", "resume", "kill",
                             "kill_reset") and not re.search(
                r"[,;]|\s+(?:aur|and|ani|aani|phir|then|"
                r"mag|nantar)\s+|और|आणि|फिर|मग|नंतर",
                text, flags=re.IGNORECASE):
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
            # Quoted spans are content, not clause
            # boundaries (crazy228): mom ko "gaana bajao
            # aur chrome kholo" bhejo aur calculator
            # split inside the quote and swallowed the
            # live sibling into the confirm.
            _quoted228 = []

            def _stash228(_m):
                _quoted228.append(_m.group(0))
                return "\x00%d\x00" % (len(_quoted228) - 1)

            _split228 = re.sub(
                r'"[^"]+"|“[^”]+”', _stash228, text)
            # Sequencing surfaces (crazy244): numbered/step
            # lists and pipe/arrow chains are clause
            # boundaries like commas; a ", sorry, " between
            # clauses is a correction head superseding the
            # previous clause, not a dropped fragment.
            _split228 = re.sub(
                r",\s*(?:sorry|arre|oops)\s*,\s*",
                ", nahi ", _split228, flags=re.IGNORECASE)
            _split228 = re.sub(
                r"(?:^|\s)(?:step\s*)?\d+\s*[.)]\s+"
                r"|(?:^|\s)step\s+\d+\s+",
                ", ", _split228, flags=re.IGNORECASE)
            _split228 = re.sub(
                r"\s*(?:\||->)\s*", ", ", _split228)
            # "20 plus 30" is arithmetic, not a plus-joined
            # compound: the plus separator ate the first
            # given and the chain fell to the model lane.
            _split228 = re.sub(
                r"\b(\d[\d,]*)\s+plus\s+(\d[\d,]*)\b",
                r"\1 + \2", _split228, flags=re.IGNORECASE)
            _pieces = re.split(
                r"(,\s*(?:phir|then|mag|nantar|फिर|मग|नंतर)\s+"
                r"|[,;]\s*|\.\s+|\s+-\s+|\n+"
                r"|\s+/\s+"
                r"|\s+(?:uske turant baad|iske turant baad|"
                r"turant baad|uske baad|iske baad|"
                r"after that|afterwards|tyanantar|"
                r"tya nantar|aakhir me|aakhir mein|ant me|"
                r"ant mein|ya phir|"
                r"aur|and|phir|then|but|lekin|magar|"
                r"parantu|parant|par|pan|ani|aani|mag|"
                r"nantar|tasech|shevti|finally|va|evam|"
                r"tatha|plus|warna|nahitar|or else|else|"
                r"otherwise|ya|kinva|kiva|kivha|athava|athwa|athva|or|"
                r"और|फिर|मग|नंतर|आणि|पण|लेकिन|परंतु|"
                r"परन्तु|तसेच|उसके बाद|त्यानंतर|शेवटी|"
                r"एवं|तथा|किंवा|अथवा|नाहीतर|या)\s+)",
                _split228, flags=re.IGNORECASE)
            _clauses, _dependent, _seps = [], [], []
            for _i in range(0, len(_pieces), 2):
                # A leading nantar on the FIRST clause is
                # "later", not a sequence connector
                # (crazy189): stripping it turned "nantar
                # delete notes.txt, gaana vajav" into a live
                # gated delete now.
                _lead189 = _pieces[_i].strip(" ,;.!?")
                if _i == 0 and re.match(
                        r"(?:nantar|नंतर)\s+", _lead189,
                        flags=re.IGNORECASE):
                    _c = _lead189
                else:
                    _c = re.sub(
                        r"^(?:sabse pehle|pehle|pahile|"
                        r"first|second|"
                        r"third|aadhi|shevti|finally|"
                        r"aakhir me|aakhir mein|ant me|"
                        r"ant mein|after that|afterwards|"
                        r"tyanantarach|lagech|"
                        r"uske baad|turant baad|and|"
                        r"aur|phir|then|but|lekin|magar|"
                        r"parantu|parant|mag|nantar|ani|"
                        r"aani|uske saath|tyasobat|bhi|"
                        r"ya toh|ek tar|"
                        r"और|फिर|मग|नंतर|आणि|पण|लेकिन|"
                        r"परंतु|परन्तु|शेवटी|पहिले|पहिलं)\s+",
                        "", _lead189, flags=re.IGNORECASE)
                for _qi228, _q228 in enumerate(_quoted228):
                    _c = _c.replace(
                        "\x00%d\x00" % _qi228, _q228)
                # A 1-word fragment is kept only before
                # an and/aur/ani boundary (title/shared
                # object, merged below); a locative-par
                # fragment ("spotify par gaana bajao")
                # keeps the crazy208 clause identities.
                _next_sep228 = (_pieces[_i + 1]
                                if _i + 1 < len(_pieces)
                                else "")
                if len(_c.split()) >= 2 or (
                        len(_c.split()) == 1 and (
                            re.fullmatch(
                                r"[0-9][0-9.]*[-+*/x]"
                                r"[0-9][0-9.]*", _c)
                            or
                            re.search(
                                r"\b(?:and|aur|ani|aani|ya|"
                                r"kinva|kiva|kivha|athwa|athva|or)\b"
                                r"|/|और|आणि|(?<!\S)(?:या|किंवा|"
                                r"अथवा|नाहीतर)(?!\S)",
                                _next_sep228 or "",
                                flags=re.IGNORECASE)
                            # Pause-first head / shared-verb
                            # alternative tail (crazy244):
                            # "wait, open chrome..." dropped
                            # the wait; "open chrome or
                            # calculator" dropped the choice.
                            or _c.lower() in (
                                "ruko", "thamba", "wait",
                                "रुको", "थांबा")
                            or re.search(
                                r"\b(?:ya|kinva|kiva|or|"
                                r"or else)\b"
                                r"|(?<!\S)(?:या|किंवा)(?!\S)",
                                _pieces[_i - 1]
                                if _i else "",
                                flags=re.IGNORECASE))):
                    _sep = _pieces[_i - 1] if _i else ""
                    _clauses.append(_c)
                    _seps.append(_sep)
                    _dependent.append(bool(re.search(
                        r"\b(?:then|phir|mag|nantar|"
                        r"after that|turant baad|"
                        r"uske baad|tyanantar)\b"
                        r"|फिर|मग|नंतर",
                        _sep, flags=re.IGNORECASE)))
            # Title/shared-object fragment (crazy228):
            # "tom and jerry chalao aur gaana" split the
            # title, "chrome aur calculator kholo" is one
            # shared-object goal.  A verbless alphabetic
            # fragment joins the next clause; a numeric
            # fragment (arithmetic given) never does.
            _merged228 = True
            while _merged228 and len(_clauses) >= 2:
                _merged228 = False
                for _i228 in range(len(_clauses) - 1):
                    _frag228 = _clauses[_i228]
                    if len(_frag228.split()) == 1 and \
                            re.fullmatch(
                                r"[a-zA-Z ]+", _frag228) and \
                            not re.fullmatch(
                                # Round13 (crazy317): a
                                # manner-constraint fragment
                                # ("play song par quietly and
                                # open chrome") merged forward
                                # and swallowed the sibling;
                                # it binds the clause before.
                                r"(?:quietly|slowly|dheere|"
                                r"dhire|halu|halo|quiet|slow|"
                                r"incognito|offline)",
                                _frag228.lower()) and \
                            not re.search(
                                r"\b(?:kholo|bajao|chalao|"
                                r"open|play|close|band|karo|"
                                r"ughad|vajav|bhejo|send|"
                                r"delete|pay|lagao|search|"
                                r"lo|ghya)\b",
                                _frag228.lower()) and \
                            re.search(
                                r"\b(?:and|aur|ani|aani)\b"
                                r"|और|आणि",
                                _seps[_i228 + 1] or "",
                                flags=re.IGNORECASE) and not \
                            re.search(
                                r"\b(?:ya|kinva|kiva|kivha|"
                                r"athwa|athva|or)\b"
                                r"|(?<!\S)(?:या|किंवा|नाहीतर)"
                                r"(?!\S)",
                                _seps[_i228] or "",
                                flags=re.IGNORECASE):
                        _clauses[_i228:_i228 + 2] = [
                            _frag228 + " and "
                            + _clauses[_i228 + 1]]
                        _seps[_i228:_i228 + 2] = [
                            _seps[_i228]]
                        _dependent[_i228:_i228 + 2] = [
                            _dependent[_i228]]
                        _merged228 = True
                        break
            if len(_clauses) >= 2:
                _parsed_clauses = [self._parse_clause(c)
                                   for c in _clauses]
                _clauses = [c for c, _ in _parsed_clauses]
                _parts = [p for _, p in _parsed_clauses]
                # Conditional/hypothetical and correction
                # clauses (crazy143): "if it rains open
                # chrome, play song" queued the condition as
                # unconditional work, "suppose delete x"
                # confirm-gated a hypothetical, and "open
                # chrome, nahi calculator kholo, gaana"
                # folded the correction into a constraint on
                # the superseded clause.  A conditional clause
                # is acked inert (sibling still runs); a
                # correction clause supersedes the previous
                # operator clause, named, never beside it.
                _force_split = False
                # Alternative clause (crazy228): "chrome
                # kholo ya calculator kholo aur gaana"
                # queued the merged alternative (or both);
                # it is a choice to ask, never work, and
                # the live sibling still runs.
                _alt228 = True
                while _alt228 and len(_clauses) >= 2:
                    _alt228 = False
                    for _i228 in range(1, len(_clauses)):
                        # Warna/nahitar/else after a plain
                        # imperative is or-else, a choice
                        # (crazy262); after a conditional
                        # head it stays the else-branch
                        # inert clause below.
                        _warna262 = re.search(
                            r"\b(?:warna|nahitar|else|"
                            r"otherwise)\b",
                            _seps[_i228] or "",
                            flags=re.IGNORECASE) and not \
                            re.match(
                                r"(?:agar|if|jar|jab|samja|"
                                r"unless|when|jevha)\b"
                                r"|.+?\s+(?:toh|tar)\s+",
                                _clauses[_i228 - 1].lower())
                        if (_warna262 or re.search(
                                r"\b(?:ya|kinva|kiva|kivha|"
                                r"athava|athwa|athva|or|or else)\b|/"
                                r"|(?<!\S)(?:किंवा|अथवा|नाहीतर|"
                                r"या)(?!\S)",
                                _seps[_i228] or "",
                                flags=re.IGNORECASE)) and not any(
                                _p228.slots.get("answer_intent")
                                in ("captcha_human_lane",
                                    "secret_refused",
                                    "medical_emergency")
                                for _p228 in (
                                    _parts[_i228 - 1],
                                    _parts[_i228])):
                            _both228 = (
                                _clauses[_i228 - 1]
                                + " ya "
                                + _clauses[_i228])
                            _ack228 = Parsed(
                                "answer", raw=_both228,
                                confidence=0.95,
                                slots={
                                    "answer_intent":
                                        "clause_ack",
                                    "answer_text": (
                                        "Ye choice hai, "
                                        "dono nahi chalaya: "
                                        + _both228
                                        + ". Kaunsa wala? "
                                        "Naam bolo, wahi "
                                        "karunga.")})
                            _ack228.consequential = False
                            _clauses[_i228 - 1:_i228 + 1] = [
                                _both228]
                            _parts[_i228 - 1:_i228 + 1] = [
                                _ack228]
                            _seps[_i228 - 1:_i228 + 1] = [
                                _seps[_i228 - 1]]
                            _dependent[_i228 - 1:_i228 + 1] = [
                                _dependent[_i228 - 1]]
                            _force_split = True
                            _alt228 = True
                            break
                for _i in range(len(_clauses)):
                    _cl = _clauses[_i]
                    # Else/until/trailing conditional and
                    # no-need clauses are inert beside live
                    # siblings (crazy228): warna/nahitar/
                    # else branches, paus-nasel-tar,
                    # yeiparyant, "chrome kholo jab mom
                    # aaye", zaroorat/garaj-nahi queued as
                    # work or swallowed the siblings.
                    if re.search(
                            r"\b(?:warna|nahitar|else|"
                            r"otherwise)\b",
                            _seps[_i] or "",
                            flags=re.IGNORECASE) or re.match(
                            r"(?:warna|nahitar|else|"
                            r"otherwise)(?![\w.])",
                            _cl.lower()) or re.search(
                            r"\b(?:nasel|nasla)\s+tar\b"
                            r"|\b(?:yeiparyant|yei paryant|"
                            r"aane tak)\b"
                            r"|\s(?:jab|jevha|jenvha)\s+\w+"
                            r"|\b(?:zaroorat|jarurat|garaj)\b"
                            r"[^,]*\b(?:nahi|nako)\b"
                            r"|गरज[^,]*नाही",
                            _cl.lower()):
                        _parts[_i] = Parsed(
                            "answer", raw=_cl,
                            confidence=0.95,
                            slots={
                                "answer_intent": "clause_ack",
                                "answer_text": (
                                    "Ye conditional/"
                                    "no-need clause nahi "
                                    "chalaya: " + _cl)})
                        _parts[_i].consequential = False
                        _force_split = True
                        continue
                    # Conditional head/tail and exception-
                    # all clauses are inert beside live
                    # siblings (crazy244): ho-sake-toh /
                    # shakya-asel-tar / vel-asel-tar heads
                    # and trailing "chrome kholo agar time
                    # mile toh" queued (or confirm-gated a
                    # delete) as unconditional work, and
                    # "chrome sodun sagle kholo" queued an
                    # unbounded all-open goal.
                    if re.match(
                            r"(?:ho sake toh|shakya asel tar|"
                            r"vel asel tar|time mile toh|"
                            r"mood ho toh|शक्य असेल तर|"
                            r"हो सके तो)(?![\w.])",
                            _cl.lower()) or re.match(
                            # Bare condition+toh/tar head
                            # (crazy262): "time mila toh
                            # chrome kholo" / "mood hua toh
                            # gaana bajao" queued live.
                            r"(?!(?:nahi|nahin)\s+toh\b)"
                            r"(?:(?!(?:kholo|bajao|ughad|"
                            r"vajav|chalao|delete|pay|"
                            r"bhejo|open|play)\b)\S+\s+)"
                            r"{1,4}?(?:toh|tar)\s+"
                            r"(?:\S+\s+)?(?:kholo|ughad|"
                            r"bajao|vajav|chalao|delete|"
                            r"pay|bhejo|open|play|close|"
                            r"band karo|lagao|उघड|वाजव|"
                            r"खोलो|बजाओ)(?![\w.])",
                            _cl.lower()) or re.match(
                            r".+?\s+(?:agar|jar)\s+.+"
                            r"(?:toh|to|tar)(?:\s+hi)?\s*$"
                            # Round12 (crazy300): trailing
                            # bare condition scopes its
                            # imperative: "chrome kholo
                            # time mila toh" / "chrome ughad
                            # vel milali tar" queued live.
                            r"|(?:\S+\s+)?(?:kholo|ughad|"
                            r"bajao|vajav|chalao|delete|"
                            r"pay|bhejo|open|play)\s+"
                            r"(?:(?!(?:kholo|ughad|bajao|"
                            r"vajav|chalao)\b)\S+\s+)"
                            r"{1,3}?(?:toh|tar)"
                            r"(?:\s+hi)?\s*$",
                            _cl.lower()) or re.search(
                            r"\b(?:sodun|ke alawa|ke siva|"
                            r"except)\b[^,]*\b(?:sagle|sab|"
                            r"saare|sare|all)\b",
                            _cl.lower()):
                        _parts[_i] = Parsed(
                            "answer", raw=_cl,
                            confidence=0.95,
                            slots={
                                "answer_intent": "clause_ack",
                                "answer_text": (
                                    "Ye conditional/"
                                    "exception clause nahi "
                                    "chalaya: " + _cl
                                    + ". Pakka kaunsa wala "
                                    "hai, naam bolo to "
                                    "karunga.")})
                        _parts[_i].consequential = False
                        _force_split = True
                        continue
                    # Negated-action / no-need clause
                    # (crazy262): "chrome bilkul nahi
                    # kholna, gaana bajao aur calculator"
                    # bound as a constraint on a collapsed
                    # sibling goal; "no need to open
                    # chrome" queued as work.  A scoped no
                    # beside live siblings, never a task.
                    if re.fullmatch(
                            r".+?\s+(?:bilkul\s+)?"
                            r"(?:nahi|nahin|nako)\s+"
                            r"(?:kholna|bajana|chalana|"
                            r"karna|ughadaycha|vajavaycha|"
                            r"kholo|bajao|ughad|vajav)"
                            # Round11 (crazy283): mana-hai,
                            # ughadaycha/vajavaycha-nahi,
                            # kholna-hi-nahi-hai and ughadna-
                            # nahi-ahe orders collapsed into
                            # a constraint on the siblings.
                            r"|.+?\s+(?:kholna|bajana|"
                            r"chalana|karna|ughadaycha|"
                            r"vajavaycha|ughadna|vajavna)"
                            r"\s+mana hai"
                            r"|.+?\s+(?:kholna|bajana|"
                            r"chalana|karna|ughadaycha|"
                            r"vajavaycha|ughadna|vajavna)"
                            r"(?:\s+hi)?\s+(?:nahi|nako)"
                            r"(?:\s+(?:ahe|hai))?"
                            # Round12 (crazy300):
                            # ughadu-naka negation collapsed
                            # the whole compound into one
                            # goal beside its siblings.
                            r"|.+?\s+(?:ughadu|vajavu|"
                            r"kholu|bajavu|chalavu)\s+"
                            r"(?:naka|nako)"
                            r"|no need to\s+\w+(?:\s+\w+)?"
                            r"|not needed(?:\s+\w+)?",
                            _cl.lower()):
                        _parts[_i] = Parsed(
                            "answer", raw=_cl,
                            confidence=0.95,
                            slots={
                                "answer_intent":
                                    "negated_noop",
                                "negated": _cl})
                        _parts[_i].consequential = False
                        _force_split = True
                        continue
                    # Trailing mat/nako action clause
                    # (crazy244): "screenshot mat lo" as the
                    # last clause queued as live work; a
                    # negated action is a scoped no, never
                    # a task.  A contrastive same-verb one
                    # still folds as a constraint below.
                    if _parts[_i].intent == "operator_task" \
                            and re.fullmatch(
                                r".+?\s+(?:mat|nako)\s+"
                                r"(?:lo|ghe|gheya|karo|kar|"
                                r"kholo|bajao|chalao|ughad|"
                                r"vajav|open|play|close|"
                                r"bhejo|pathav)",
                                _cl.lower()):
                        _parts[_i] = Parsed(
                            "answer", raw=_cl,
                            confidence=0.95,
                            slots={
                                "answer_intent":
                                    "negated_noop",
                                "negated": _cl})
                        _parts[_i].consequential = False
                        _force_split = True
                    # Contrastive constraint clause
                    # (crazy244): "play song but keep
                    # volume low and open chrome" / "gaana
                    # bajao magar dheere bajao aur chrome"
                    # collapsed whole; the constraint binds
                    # the clause it follows, siblings run.
                    if _i > 0 and _parts[_i - 1].intent == \
                            "operator_task" and re.search(
                            r"\b(?:but|lekin|magar|parantu|"
                            r"parant|pan|par)\b|लेकिन|परंतु|पण",
                            _seps[_i] or "",
                            flags=re.IGNORECASE) and (
                            re.match(
                                r"(?:keep|rakho|dheere|dhire|"
                                r"slow|kam|volume|halo|awaz|"
                                r"sound|low|quiet|thev|theva|"
                                # Round11 (crazy283): but-only,
                                # bina-ads-ke and par-incognito-
                                # me-nahi constraints swallowed
                                # the sibling or stayed in goal.
                                r"only|sirf|fakt|fakta|bina|"
                                # Round12 (crazy300):
                                # pan-halu, lekin-purane-
                                # gaane-hi and offline-mode
                                # constraints split into
                                # their own goals.
                                r"halu|purane|june|old|"
                                r"offline|incognito|"
                                # Round13 (crazy317):
                                # par-quietly/slowly manner
                                # constraints collapsed whole.
                                r"quietly|slowly|"
                                # Round14 (crazy335):
                                # par-except/sad/dukkhi-sodun
                                # and par-new/nayi/navi-window
                                # constraints collapsed whole.
                                r"except|sad|dukkhi|nayi|"
                                # Round15 (crazy353):
                                # par-without/private/guest-
                                # window and bina/shivay-tail
                                # constraints collapsed whole.
                                r"navi|new|in|without|"
                                # Exclusion constraint
                                # ("delete notes.txt but
                                # not report.txt") binds
                                # its clause, never a
                                # standalone negation.
                                r"private|guest|not)\b",
                                _cl.lower())
                            or re.search(
                                r"\b(?:sodun|chhod ke|"
                                r"chhodke|ke bina|bina|"
                                r"shivay)$", _cl.lower())
                            or (len(_cl.split()) <= 5
                                and re.search(
                                    r"\b(?:nahi|nako)$",
                                    _cl.lower())
                                and not re.search(
                                    r"\b(?:kholo|ughad|"
                                    r"ughadu|bajao|vajav|"
                                    r"chalao|open|play)\b",
                                    _cl.lower()))
                            # Par/pan modifier clause
                            # (crazy262): "par volume kam
                            # rakho" / "pan halo vajav"
                            # split into their own goals.
                            or (len(_cl.split()) <= 4
                                and re.search(
                                    r"\b(?:kam|halo|halu|dheere|"
                                    r"dhire|volume|low|"
                                    r"quiet|slow|rakho|"
                                    r"thev)\b",
                                    _cl.lower()))
                            or (_parts[_i].slots.get(
                                "answer_intent")
                                == "clarify_unknown"
                                and re.search(
                                    r"\b(?:bajao|chalao|"
                                    r"karo|rakho)\b",
                                    _cl.lower()))):
                        _prev244 = _parts[_i - 1]
                        _prev244.slots = dict(
                            _prev244.slots)
                        _cons244 = list(
                            _prev244.slots.get(
                                "constraints") or [])
                        if _cl not in _cons244:
                            _cons244.append(_cl)
                        _prev244.slots["constraints"] = \
                            _cons244
                        _parts[_i] = Parsed(
                            "answer", raw=_cl,
                            confidence=0.95,
                            slots={
                                "answer_intent": "clause_ack",
                                "answer_text": (
                                    "Constraint bandha: "
                                    + _cl)})
                        _parts[_i].consequential = False
                        _force_split = True
                        continue
                    # Bare band-karo after an operator
                    # clause closes that clause's object
                    # (crazy244): "chrome kholo aur band
                    # karo aur gaana bajao" paused the whole
                    # system and held the gaana.
                    if _i > 0 and _parts[_i].intent == \
                            "pause" and re.fullmatch(
                            r"bandh?\s+(?:karo|kar do|kar)",
                            _cl.lower()) and \
                            _parts[_i - 1].intent == \
                            "operator_task":
                        _obj244 = _clauses[_i - 1].split()[0]
                        _new244 = _obj244 + " band karo"
                        _nt244, _np244 = \
                            self._parse_clause(_new244)
                        if _np244.intent == "operator_task":
                            _clauses[_i] = _nt244
                            _parts[_i] = _np244
                            _cl = _nt244
                            _force_split = True
                    # Bina/shivay constraint (crazy228):
                    # "bina chrome khole gaana bajao" /
                    # "chrome ughadlyashivay gaana vajav"
                    # queued the negated act inside the
                    # goal; the positive clause binds with
                    # the negation as its constraint.
                    _bina228 = re.match(
                        r"^bina\s+(.+?)\s+(\w+\s+"
                        r"(?:bajao|chalao|kholo|ughad|"
                        r"vajav|open|play|close))$",
                        _cl, flags=re.IGNORECASE) or                         re.match(
                            r"^(.+?shivay)\s+(.+)$", _cl,
                            flags=re.IGNORECASE)
                    if _bina228:
                        _pos228 = _bina228.group(2).strip()
                        _pt228, _pp228 = \
                            self._parse_clause(_pos228)
                        if _pp228.intent == "operator_task":
                            _pp228.slots = dict(_pp228.slots)
                            _cons228 = list(
                                _pp228.slots.get(
                                    "constraints") or [])
                            _cons228.append(
                                "bina " + _bina228.group(1)
                                if _cl.lower().startswith(
                                    "bina ")
                                else _bina228.group(1))
                            _pp228.slots["constraints"] = \
                                _cons228
                            _clauses[_i] = _pt228
                            _parts[_i] = _pp228
                            _cl = _pt228
                            _force_split = True
                    # Quoted head + live tail in one clause
                    # (crazy208): '"delete notes.txt" gaana
                    # bajao, chrome kholo' gated the quoted
                    # delete merged with the gaana.  The quote
                    # is inert; the tail is the live clause.
                    _qm208 = re.match(
                        r"^[\"'“].+?[\"'”]\s+(.+)$", _cl)
                    if _qm208 and len(
                            _qm208.group(1).split()) >= 2:
                        _qt208, _qp208 = self._parse_clause(
                            _qm208.group(1).strip())
                        if _qp208.intent == "operator_task":
                            _clauses[_i] = _qt208
                            _parts[_i] = _qp208
                            _cl = _qt208
                            _force_split = True
                    # No-comma correction inside one clause
                    # (crazy208): "pay 100 nahi 200 aur
                    # gaana" confirmed amount 100, "mom ko
                    # hi bhejo nahi dad ko bhejo" kept mom,
                    # "delete notes nahi report" kept notes.
                    # The replacement binds; the superseded
                    # value never reaches the confirm.
                    # Trailing rejected-one negation
                    # (crazy228): "mom ko hi bhejo dad ko
                    # nahi" / "delete report.txt notes.txt
                    # nahi" kept the rejected name in the
                    # confirm; the first binding stands.
                    _trail228 = re.match(
                        # Round11 (crazy283): "calculator
                        # kholo chrome nahi" kept the
                        # rejected name inside the goal.
                        r"^(.+?\s+(?:kholo|ughad|bajao|"
                        r"vajav|chalao|open|play))\s+\S+\s+"
                        r"(?:nahi|nako)$", _cl,
                        flags=re.IGNORECASE) or re.match(
                        r"^(.+?)\s+\S+\s+(?:ko|la)\s+"
                        r"(?:nahi|nako)$", _cl,
                        flags=re.IGNORECASE) or re.match(
                        r"^(.+?)\s+[\w.-]+\.[a-z0-9]{1,8}\s+"
                        r"(?:nahi|nako)$", _cl,
                        flags=re.IGNORECASE)
                    if _trail228 and (
                            re.search(r"\b(?:ko|la)\b",
                                      _trail228.group(1))
                            or re.search(
                                r"\b(?:kholo|ughad|bajao|"
                                r"vajav|chalao|open|play)$",
                                _trail228.group(1),
                                flags=re.IGNORECASE)
                            or re.search(
                                r"[\w.-]+\.[a-z0-9]{1,8}",
                                _trail228.group(1))):
                        _tt228, _tp228 = \
                            self._parse_clause(
                                _trail228.group(1).strip())
                        if _tp228.intent == "operator_task":
                            _clauses[_i] = _tt228
                            _parts[_i] = _tp228
                            _cl = _tt228
                            _force_split = True
                    _corr208 = re.match(
                        r"^(?P<rej>.+?)\s+"
                        r"(?:nahi\s+nahi|nahi|nahin|nako|"
                        r"no wait|wait|arre nahi|"
                        r"actually|balki|tya aivaji|"
                        r"chya aivaji|ke bajaye|ki jagah|"
                        r"rather)\s+"
                        r"(?P<pos>.+)$", _cl,
                        flags=re.IGNORECASE)
                    if _corr208 and not re.match(
                            r"(?:to|toh|chahiye)\b",
                            _corr208.group("pos").lower()):
                        _rej208 = _corr208.group("rej").strip()
                        _pos208 = _corr208.group("pos").strip()
                        _new208 = None
                        _amt_rej = re.search(
                            r"\b\d[\d,]*\.?\d*\b", _rej208)
                        _amt_pos = re.fullmatch(
                            r"(\d[\d,]*\.?\d*)\s*"
                            r"(?:rupees?|rupaye|rs\.?|inr)?",
                            _pos208, flags=re.IGNORECASE)
                        _val_pos244 = re.fullmatch(
                            r"(\d[\d,]*\.?\d*)\s+"
                            r"(karo|kar do|kar|lagao|set karo)",
                            _pos208, flags=re.IGNORECASE)
                        if _amt_rej and _val_pos244 and \
                                _val_pos244.group(2).lower() \
                                in _rej208.lower():
                            # "volume 50 karo nahi 30 karo":
                            # the noun binds, only the
                            # superseded value is replaced.
                            _new208 = (
                                _rej208[:_amt_rej.start()]
                                + _val_pos244.group(1)
                                + _rej208[_amt_rej.end():])
                        elif _amt_rej and _amt_pos and \
                                re.search(
                                    r"\b(?:pay|payment|"
                                    r"transfer|bhejo|send)\b",
                                    _rej208.lower()):
                            _new208 = (
                                _rej208[:_amt_rej.start()]
                                + _amt_pos.group(1)
                                + _rej208[_amt_rej.end():])
                        elif re.fullmatch(
                                r"[\w.-]+\.[a-z0-9]{1,8}",
                                _pos208) and re.search(
                                r"\b(?:delete|rename|copy|"
                                r"move|hatao)\b",
                                _rej208.lower()):
                            _new208 = re.sub(
                                r"[\w.-]+\.[a-z0-9]{1,8}",
                                _pos208, _rej208, count=1)
                        else:
                            _rec208 = re.match(
                                r"^(\S+)\s+(ko|la)\s+"
                                r"(?:.+?\s+)?"
                                r"(bhejo|pathav|send)$",
                                _pos208, flags=re.IGNORECASE)
                            _rec_rej = re.match(
                                r"^\S+\s+(?:ko|la)\s+(.+)$",
                                _rej208, flags=re.IGNORECASE)
                            if _rec208 and _rec_rej and \
                                    _rec208.group(3).lower() \
                                    in _rej208.lower():
                                _new208 = (
                                    _rec208.group(1) + " "
                                    + _rec208.group(2) + " "
                                    + _rec_rej.group(1))
                            else:
                                _pt208, _pp208 = \
                                    self._parse_clause(_pos208)
                                if _pp208.intent == \
                                        "operator_task" and \
                                        _parts[_i].intent == \
                                        "operator_task":
                                    _new208 = _pt208
                        if _new208 and _new208.lower() != \
                                _cl.lower():
                            _nt208, _np208 = \
                                self._parse_clause(_new208)
                            if _np208.intent == \
                                    "operator_task":
                                _clauses[_i] = _nt208
                                _parts[_i] = _np208
                                _cl = _nt208
                                _force_split = True
                    # Maybe/deferred clause beside live
                    # siblings (crazy189): the parser's
                    # clarify/deferred question for that one
                    # clause hijacked the whole compound's
                    # dialogue (or blocked the split), losing
                    # the siblings.  Ack it inert, named;
                    # the user can restate it pakka/with a
                    # time and it runs then.
                    if _parts[_i].slots.get(
                            "answer_intent") == "deferred" or (
                            _parts[_i].slots.get(
                                "answer_intent")
                            == "clarify_unknown"
                            and re.match(
                                r"(?:maybe|perhaps|shayad|"
                                r"shaayad|kadachit|शायद|कदाचित)"
                                r"(?![\w.])", _cl.lower())):
                        _parts[_i] = Parsed(
                            "answer", raw=_cl, confidence=0.95,
                            slots={
                                "answer_intent": "clause_ack",
                                "answer_text": (
                                    "Ye clause abhi nahi "
                                    "chalaya (maybe/deferred "
                                    "samjha): " + _cl
                                    + ". Pakka hai ya time "
                                    "ke saath bolo to "
                                    "karunga.")})
                        _parts[_i].consequential = False
                        _force_split = True
                        continue
                    if re.match(
                            r"(?:if|agar|jab|jar|yadi|suppose|"
                            r"imagine|mano|maan lo|samja|"
                            r"samajh lo|unless|when|"
                            r"jevha|jenvha|"
                            r"hypothetically|अगर|जर|यादी|जेव्हा)"
                            r"(?![\w.])",
                            _cl.lower()) and re.search(
                            r"\b(?:open|close|play|send|"
                            r"delete|pay|kholo|bajao|chalao|"
                            r"bhejo|karo|submit|ughad|vajav|"
                            r"pathav|rename|copy|move|read|"
                            r"padho)\b"
                            r"|खोलो|बजाओ|भेजो|उघड|वाजव|"
                            r"पाठव|चलाओ",
                            _cl.lower()) and not re.search(
                            # A fallback on the sibling's own
                            # outcome ("if that fails play
                            # song instead") is one dependent
                            # planner goal, not an external
                            # condition (crazy84).
                            r"\b(?:that|it|wo|woh|ye|yeh)\b"
                            r"[^,]*\b(?:fails?|instead|"
                            r"na ho|nahi hua)\b"
                            r"|\binstead\b"
                            # Checkable-state condition is
                            # planner work (crazy123/189).
                            r"|\b(?:khula hai|khuli hai|"
                            r"is open|open hai|chal raha|"
                            r"chal rahi|is playing|band hai|"
                            r"is closed|pass ho|ho jaye|"
                            r"ho gaya|succeed\w*|complete ho|"
                            r"ready hai|exists)\b",
                            _cl.lower()):
                        _parts[_i] = Parsed(
                            "answer", raw=_cl, confidence=0.95,
                            slots={
                                "answer_intent": "clause_ack",
                                "answer_text": (
                                    "Ye conditional/"
                                    "hypothetical clause "
                                    "nahi chalaya: " + _cl)})
                        _parts[_i].consequential = False
                        _force_split = True
                        continue
                    # Devanagari nahi is the same correction
                    # head as roman nahi (crazy189): "क्रोम
                    # खोलो, नहीं कैलकुलेटर खोलो" queued both
                    # plus a polluted "nahi कैलकुलेटर kholo"
                    # goal instead of superseding.
                    _cm = re.match(
                        r"(?:nahi|nahin|no|actually|नहीं|नाही)"
                        r"[, ]+(.+)$",
                        _cl, flags=re.IGNORECASE)
                    if _cm and _i > 0 and \
                            _parts[_i - 1].intent == \
                            "operator_task":
                        _rest = _cm.group(1).strip()
                        _rtext, _rpart = \
                            self._parse_clause(_rest)
                        if _rpart.intent == "operator_task":
                            _old = _clauses[_i - 1]
                            _parts[_i - 1] = Parsed(
                                "answer", raw=_old,
                                confidence=0.95,
                                slots={
                                    "answer_intent":
                                        "clause_ack",
                                    "answer_text": (
                                        "Correction se pichla "
                                        "clause supersede "
                                        "kiya, wo nahi "
                                        "chalaya: " + _old)})
                            _parts[_i - 1].consequential = False
                            _clauses[_i] = _rtext
                            _parts[_i] = _rpart
                            _force_split = True
                # Forget/cancel are compound lanes too:
                # "forget my address but remember my name"
                # dropped the forget half entirely (the whole
                # parse kept only the remember), and a
                # create+cancel compound collapsed to cancel.
                # Terminal is a compound lane too
                # (crazy171): excluding it collapsed
                # gated+terminal+media into one whole-
                # sentence confirm/goal and dropped the
                # siblings beside a read-only terminal
                # clause, because one clause's lane vetoed
                # the entire split.
                # Schedule-edit is a compound lane too
                # (crazy193): "snooze gym reminder 15
                # minutes and cancel dawai reminder" ran
                # only the snooze and dropped the cancel.
                _allowed = ("operator_task", "schedule_create",
                            "answer", "memory_remember",
                            "memory_forget", "schedule_cancel",
                            "schedule_edit",
                            "memory_ask", "status",
                            "schedule_list", "terminal")
                _kinds = [p.intent for p in _parts]
                def _scoped_schedule(c):
                    _cl = c.lower()
                    if re.search(
                            r"\b(?:alarm|reminder|remind|timer|"
                            r"yaad dila\w*|aathvan)\b", _cl):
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
                    # Round12 (crazy300): "no chrome
                    # please" is an independent no, not a
                    # modifier fragment; only not/no plus
                    # a manner modifier folds as one.
                    _fragment = bool(re.match(
                        r"(?:not|no)\s+(?:loud|ads|"
                        r"incognito|sound|volume|music|"
                        r"slow|fast|quiet)\b", _cl)) and not \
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
                    _contrast = bool(re.search(
                        r"\b(?:lekin|but|par|pan)\b"
                        r"|लेकिन|पण",
                        _seps[_i] if _i < len(_seps)
                        else "", flags=re.IGNORECASE))
                    # Two constraints in one compound made
                    # the whole parse an answer, so no bound
                    # constraint list existed and both were
                    # acked away (crazy143).  A contrastive
                    # negation sharing its verb with the
                    # clause it follows is that clause's
                    # constraint by construction; a different
                    # verb ("chrome kholo lekin gaana mat
                    # bajao") stays an independent no.
                    # A negated clause naming its own
                    # standalone target (an app or media
                    # object the live clause does not name,
                    # synonyms aside) is that independent
                    # no however it is joined: contrastive
                    # "chrome kholo lekin gaana mat bajao,
                    # what is 2+2" and same-verb "chrome
                    # kholo, calculator mat kholo" beside a
                    # sibling both smeared onto the live
                    # goal.  Manner/mode/sub-action negations
                    # (incognito/history/loud, volume, edit,
                    # git push) name no such target and keep
                    # folding; a lone operator+negation pair
                    # keeps the whole-parse constrained task.
                    _target_groups = (
                        {"gaana", "gana", "song", "music",
                         "track", "spotify", "youtube",
                         "video", "reel", "podcast", "album"},
                        {"chrome", "browser"},
                        {"calculator", "calc"},
                        {"gmail", "email", "mail"},
                        {"gallery", "photos", "photo"},
                    )
                    _neg_toks = set(re.findall(r"[a-z]+", _cl))
                    _distinct_target = any(
                        _neg_toks & _grp
                        and not (_prev_toks & _grp)
                        for _grp in _target_groups) or bool(
                        (_neg_toks & {
                            "whatsapp", "instagram", "notepad",
                            "terminal", "camera", "maps",
                            "calendar", "clock", "settings",
                            "telegram", "zoom", "teams",
                            "word", "excel", "powerpoint",
                            "vscode", "figma", "notion",
                            "twitter", "facebook", "reddit",
                            "netflix", "vlc", "firefox", "edge",
                            "brave", "opera", "slack",
                            "discord", "outlook"})
                        - _prev_toks)
                    # bajao") stays an independent no.  The
                    # contrastive connector alone must not
                    # smear a concrete, unrelated negated
                    # action onto its sibling when other
                    # clauses follow (suite3 shard1: "open
                    # chrome but do not play song, what is
                    # 2+2" queued a constrained chrome goal).
                    # Generic side-effect verbs (karo: "file
                    # open karo lekin edit mat karo, ..."),
                    # a shared object, a modifier-only
                    # negation ("incognito/history/loud mat
                    # kholo/bajao"), and a media app with a
                    # media negation ("spotify kholo lekin
                    # gaana mat bajao, ...") still bind as
                    # the sibling's constraint, as does any
                    # two-clause compound.  Same verb with a
                    # different concrete object ("chrome
                    # kholo, calculator mat kholo, what is
                    # 1+2", crazy171) is likewise an
                    # independent no, not a constraint.
                    _neg_toks = set(re.findall(r"[a-z]+", _cl))
                    _concrete = _verbs & {
                        "kholo", "bajao", "chalao", "open",
                        "play", "close", "lagao", "dikhao",
                        "padho", "likho", "search", "delete",
                        "send", "bhejo", "hatao"}
                    _content = _neg_toks - _verbs - {
                        "mat", "nahi", "nahin", "do", "not",
                        "dont", "don", "never", "bhi",
                        "bilkul", "please", "the", "a", "an"}
                    _shared_obj = bool(_content & _prev_toks)
                    _modifier_only = _content <= {
                        "incognito", "history", "loud",
                        "zyada", "bada", "badi", "chhota",
                        "chhoti", "big", "small", "slow",
                        "fast", "quiet", "ads", "ad", "sound",
                        "volume", "tab", "window", "page",
                        "it", "that", "this", "anything",
                        "nothing", "something", "usko",
                        "isko", "use", "ise", "file", "files"}
                    _media_related = bool(
                        _prev_toks & {
                            "spotify", "youtube", "music",
                            "gaana", "gana", "song", "video"}
                        and _neg_toks & {
                            "gaana", "gana", "song", "music",
                            "video", "play", "bajao",
                            "chalao", "lagao"})
                    _independent = bool(
                        len(_clauses) > 2
                        and _prev_ops[-1] < _i and _concrete
                        and not _shared_obj
                        and not _modifier_only
                        and not _media_related)
                    _manner = bool(re.findall(
                        r"[a-z]+", _cl)) and set(re.findall(
                        r"[a-z]+", _cl)) <= (
                        _verbs | {
                            "mat", "nako", "nahi", "nahin",
                            "do", "not", "never", "don", "t",
                            "please", "bhi", "pan", "hi",
                            "incognito", "history", "loud",
                            "ads", "volume", "sound",
                            "music", "slow", "fast", "quiet",
                            "bada", "badi", "big", "zyada",
                            "kam", "tez", "dheere", "dhire"})
                    _bound = not _independent and ((any(
                        c and (c in _cl or _cl in c)
                        for c in _whole_cons) and bool(
                        # Suite3: a contrastive connector
                        # alone does not bind a full
                        # different-verb prohibition
                        # ("chrome kholo lekin gaana mat
                        # bajao, what is 2+2" folded the
                        # gaana clause onto chrome); it
                        # binds only when it shares the
                        # live verb or is manner/bare
                        # ("lekin incognito mat kholo",
                        # "lekin mat bhejo").  A lone
                        # two-clause constraint still
                        # binds via the clause-count lane
                        # below ("notepad kholo lekin
                        # file save mat karo").
                        (_contrast
                         and (_verbs & _prev_toks
                              or _manner))
                        # Round14 (crazy335): a negation-
                        # first clause sharing its verb
                        # with the following live clause
                        # ("chrome mat kholo, calculator
                        # kholo") is an independent no.
                        # Suite3: several full negated
                        # clauses beside a live clause are
                        # an independent prohibition list
                        # ("chrome kholo, gaana mat bajao,
                        # calculator mat kholo, ..."), so
                        # sharing the live verb alone must
                        # not fold the same-verb one in as
                        # a constraint while its siblings
                        # ack independently; a lone or
                        # manner-only negation still binds.
                        or (_verbs & _prev_toks
                            and _prev_ops[-1] < _i
                            and (len(_neg_idx) == 1
                                 or _manner))
                        # Round14 (crazy335): two full
                        # negated actions beside one live
                        # clause are independent nos, not
                        # one constraint on it.
                        or (len(_neg_idx) == 1
                            and len(_clauses) == 2))) \
                        or (_contrast
                            and bool(_verbs & _prev_toks)))
                    if _independent or (_distinct_target and len(_clauses) > 2):
                        _bound = False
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
                        if _force359:
                            # The normalisation repaired
                            # the whole parse (polluted
                            # constraint / lost clause);
                            # returning None would dispatch
                            # the original polluted parse.
                            return self._dispatch(
                                _whole, session=session,
                                source="multi", original=text)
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
                # Independent short imperatives split even
                # same-lane (crazy208): "gaana bajao aur
                # chrome kholo aur calculator kholo" (no
                # comma, no arith tail) stayed one planner
                # goal, so terminal/media/files/settings
                # clauses swallowed siblings and no clause
                # had an identity to cancel/decline alone.
                # Anaphora, a shared object or a long clause
                # is one dependent planner goal and stays.
                _indep208 = (
                    all(k == "operator_task" for k in _kinds)
                    and (len(_clauses) >= 3 or any(
                        re.search(
                            r"\b(?:aur|and|ani|aani|phir|then|"
                            r"mag|nantar|lekin|magar|parantu|"
                            r"tasech|tyanantar|uske baad|after that|turant|"
                            r"va|evam|plus|finally|shevti|"
                            r"aakhir me)\b"
                            r"|और|आणि|फिर|मग|लेकिन|परंतु"
                            r"|तसेच|त्यानंतर|शेवटी|एवं"
                            r"|\s-\s|\n",
                            s or "", flags=re.IGNORECASE)
                        for s in _seps))
                    and all(len(c.split()) <= 7
                            for c in _clauses)
                    and all(re.search(
                        r"\b(?:kholo|ughad|bajao|vajav|"
                        r"chalao|open|play|close|band|"
                        r"lagao|bhejo|send|delete|pay|"
                        r"karo|kar|run|create|read|padho|"
                        r"vach|badhao|ghatao|ghatav|kam|"
                        r"kharido|order|buy|search|"
                        r"dikhao|sunao|pathav|rename|"
                        r"copy|move|hatao|lo|ghya|ghe|"
                        r"pause|resume|stop|start|keep|"
                        r"rakho)\b"
                        r"|खोलो|उघड|बजाओ|वाजव|चलाओ",
                        c.lower()) for c in _clauses)
                    and not any(re.search(
                        r"\b(?:that|it|result|usko|isko|"
                        r"usme|isme|wahi|uska|iski|uski|"
                        r"tyat|tyala|tyacha|same)\b",
                        c.lower()) for c in _clauses))
                # A demonstrative noun-phrase fragment is
                # not a clause: "is post par comment likho"
                # split on locative par into a model-lane
                # fragment plus the gated comment (suite95).
                _fragment_answer = any(
                    p.intent == "answer"
                    and p.slots.get("answer_intent") in (
                        "question", "clarify_unknown", None)
                    and self._anaphoric_arith(c, 1.0) is None
                    and len(c.split()) <= 3
                    and not re.search(
                        r"\?|\b(?:kya|kitna|kitni|kitne|kaun|"
                        r"kab|kyun|kaise|kaisa|kaisi|kiti|"
                        r"kadhi|kevha|kuthe|batao|bata|what|"
                        r"when|where|why|how|who|which)\b",
                        c.lower())
                    for c, p in zip(_clauses, _parts))
                # Task-control clause beside work splits:
                # whole-text parse queued the control phrase
                # as one operator goal (crazy124).
                _control_split = any(
                    self._is_task_control_clause(c)
                    for c in _clauses) or any(
                    k in ("pause", "resume", "kill",
                          "kill_reset", "cancel")
                    for k in _kinds)
                if _control_split:
                    _allowed = _allowed + (
                        "cancel", "pause", "resume", "kill",
                        "kill_reset")
                if not _dependent_report \
                        and not _fragment_answer \
                        and all(k in _allowed for k in _kinds) \
                        and (len(set(_kinds)) >= 2
                             or _same_lane or _gate_split
                             or _indep208
                             or _control_split or _force_split
                             or _force359
                             or (_folded
                                 and len(_clauses) >= 2)) \
                        and _schedule_scoped \
                        and all(p.confidence >= 0.8
                                or self._anaphoric_arith(
                                    c, 1.0) is not None
                                for c, p in zip(
                                    _clauses, _parts)) \
                        and all(
                            p.slots.get("answer_intent")
                            != "clarify_unknown"
                            or self._anaphoric_arith(
                                c, 1.0) is not None
                            for c, p in zip(
                                _clauses, _parts)):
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
        if _force359:
            # Crazy359 normalisation repaired the whole
            # parse (shared-verb distribution, pan-nako
            # clause boundaries); returning None would
            # dispatch the original polluted parse, so
            # dispatch the normalised whole instead.
            return self._dispatch(
                _whole, session=session, source="multi",
                original=text)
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
        "pahila": 0, "pahili": 0,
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
        if toks[0] in ("last", "aakhri", "akhri",
                        "shevtacha", "shevtachi"):
            return (jobs[-1] if jobs else None), True
        idx = cls._ORDINALS.get(toks[0])
        if idx is None:
            return None, False
        return (jobs[idx] if idx < len(jobs) else None), True

    # Light-verb / copula tail words carry no identity of
    # their own: a goal "gym jana hai" / "dawai leni hai" /
    # "call mom karna hai" IS the "gym" / "dawai" /
    # "call mom" reminder, while "gym bag" (a content
    # noun in the tail) is a different job (crazy247).
    _GOAL_AUX_TAIL = frozenset({
        "hai", "hain", "tha", "thi", "the", "hoga", "hogi",
        "jana", "jaana", "jayega", "jayegi", "aana", "aayega",
        "karna", "karni", "karne", "kar", "karo", "kara",
        "lena", "leni", "lene", "dena", "deni", "dene",
        "hona", "honi", "hone", "padega", "padegi",
        "chahiye", "ahe", "aahe", "ahet", "hota", "hoti",
        "karaycha", "karaychi", "karayche", "jaycha",
        "jaychi", "ghyaycha", "ghyaychi", "to", "go",
        "going", "do", "done", "wala", "wali", "wale",
    })

    @classmethod
    def _goal_is_selector(cls, goal, selector):
        """True when ``goal`` names exactly ``selector``:
        the goal itself, the selector plus a job-kind noun
        (timer/alarm/reminder), or the selector plus only
        light-verb/copula tail words (see _GOAL_AUX_TAIL).
        A content word in the tail ("gym bag") is a
        different identity, never an exact match."""
        _goal = str(goal or "").strip().lower().split()
        _sel = str(selector or "").strip().lower().split()
        if not _goal or not _sel:
            return False
        if _goal[:1] in (["to"], ["about"], ["for"]):
            _goal = _goal[1:]
        if _goal[:len(_sel)] != _sel:
            return False
        _tail = _goal[len(_sel):]
        if not _tail:
            return True
        if _tail in (["timer"], ["alarm"], ["reminder"]):
            return True
        return all(t in cls._GOAL_AUX_TAIL for t in _tail)

    @classmethod
    def _exact_goal_first(cls, cands, selector):
        """Exact identity wins (crazy247): "gym" naming
        both "gym" and "gym bag" clarified (or, alone,
        confirmed cancelling "gym bag"); an exact goal
        match is the target, substring kin are not."""
        _sel = " ".join(str(selector or "")
                        .strip().lower().split())
        if not _sel:
            return cands
        _exact = [j for j in cands
                  if cls._goal_is_selector(j.goal, _sel)]
        return _exact or cands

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
        _replaced = None
        with self._lock:
            _active = self._pending.get(session)
            if _active is not None and pending.kind == "confirm" \
                    and _active.kind == "confirm" \
                    and str(getattr(pending, "summary", "")) \
                    and str(getattr(_active, "summary", "")) \
                    == str(getattr(pending, "summary", "")):
                _replaced = _active
                self._pending[session] = pending
            elif session in self._pending:
                queue = self._pending_queue.setdefault(
                    session, [])
                if len(queue) < 16:
                    queue.append(pending)
                else:
                    _overflow = True
            else:
                self._pending[session] = pending
                return False
        if _replaced is not None:
            self._run_on_cancel(_replaced)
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
            # Round14 approval shapes (crazy335): a
            # question/hypothetical/reported approval
            # ("kya dusra ho?", "agar dusra ho toh",
            # "didi boli dusra ho") is inert -- it never
            # decides a confirm, and the pending confirm
            # is restated instead of vanishing into the
            # model lane.  A direct approval_decide reply
            # (saglyanna/manjuri/approve-all, kayam
            # standing, nakar saglyanna) answers the
            # pending confirms themselves; before, it
            # cancelled every one and decided nothing.
            _low335 = _reply.lower()
            if re.search(
                    r"\b(?:ho|haan|approve|manjuri|manjur|"
                    r"sagle|sab|nakar)\b", _low335) and (
                    "?" in _reply
                    or re.match(
                        r"(?:kya|agar|if|jar)\b", _low335)
                    or re.search(
                        r"\b(?:boli|bola|bole|mhanali|"
                        r"mhanale|mhanala|kaha|said|says)\b",
                        _low335)
                    or re.search(
                        r"\b(?:ho|haan)\s+(?:tar|toh)\b.*"
                        r"\b(?:chalel|chalega|ka|kya)\b",
                        _low335)):
                return self._out(
                    pending.parsed.intent,
                    "Ye sawal/shart/kisi aur ki baat samjha, "
                    "isliye kuch approve/cancel nahi kiya.\n"
                    f"Confirm karo: {pending.summary} "
                    "Haan ya nahi?", status="confirm")
            # Round15 approval identity (crazy353): an
            # except/range/fakt manjuri reply ("pahila
            # sodun sagle manjuri", "sagle manjuri fakt
            # pahila nahi") parsed as all-approval and the
            # rewrite below approved the excepted/dead
            # confirm too; only a pure all-reply rewrites,
            # scoped replies bind below by identity.
            if parsed.intent == "approval_decide" and not (
                    parsed.slots.get("selector")
                    or parsed.slots.get("index") is not None
                    or parsed.slots.get("amount") is not None
                    or parsed.slots.get("approval_id")
                    or re.search(
                        r"\b(?:sodun|fakt|sirf|keval|only|"
                        r"except|bakiche|baaki|baki|pehla|"
                        r"pahila|pahile|pehle|dusra|doosra|"
                        r"teesra|tisra|shevatcha|shevatche|"
                        r"aakhri|first|second|third|last|"
                        r"\d+)\b", _low335)):
                _yes335 = parsed.slots.get(
                    "decision") == "approve"
                _all335 = bool(
                    parsed.slots.get("all")
                    or parsed.slots.get("always")
                    or "saglyanna" in _low335
                    or "kayam" in _low335)
                _reply = (
                    ("sagle " if _all335 else "")
                    + ("haan" if _yes335 else "nahi"))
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
            # Approval head identity (crazy208): a reply
            # naming its confirm ("pay wala haan", "sirf
            # delete wala nahi", "dusra wala haan") or
            # quantifying over all of them ("dono haan",
            # "sab nahi", "koi nahi") binds THAT confirm.
            # Before, the named reply cancelled the active
            # confirm and invented a new confirm for the
            # reply text itself; dono/sab/koi clarified.
            # An unmatched/ambiguous name never supersedes:
            # the active confirm is re-asked untouched.
            # Approval surface forms (crazy228):
            # Devanagari named replies, keval/only
            # orders, donhi/sarva/doghe/kahi quantifiers
            # and repeated haan bind the same confirms as
            # their Hinglish forms; mixed named yes+no
            # and named-yes-plus-new-clause bind each
            # named confirm under its own identity.
            for _dev228, _rom228 in (
                    ("पे", "pay"), ("डिलीट", "delete"),
                    ("वाला", "wala"), ("वाली", "wali"),
                    ("हां", "haan"), ("हाँ", "haan"),
                    ("नहीं", "nahi"), ("नाही", "nahi"),
                    ("नको", "nako"), ("हो", "ho"),
                    # Round11 (crazy283): Devanagari
                    # ordinals/quantifiers clarified.
                    ("पहिला", "pahila"), ("दुसरा", "dusra"),
                    ("तिसरा", "tisra"),
                    ("शेवटचा", "shevatcha"),
                    ("सगळे", "sagle"), ("दोन्ही", "donhi"),
                    # Round12 (crazy300): Devanagari
                    # digit/ani approval lists clarified.
                    ("१", "1"), ("२", "2"), ("३", "3"),
                    ("४", "4"), ("आणि", "ani"),
                    ("और", "aur"),
                    ("एकही", "ekhi")):
                _reply = re.sub(
                    r"(?<!\S)" + _dev228 + r"(?!\S)",
                    _rom228, _reply)
            _only228 = re.fullmatch(
                r"only\s+(.+?)\s+(yes|no|haan|nahi)"
                r"|(.+?)\s+only\s+(yes|no|haan|nahi)",
                _reply, flags=re.IGNORECASE)
            if _only228:
                _reply = ((_only228.group(1)
                           or _only228.group(3)) + " wala "
                          + (_only228.group(2)
                             or _only228.group(4)))
            if re.fullmatch(
                    r"(haan|ho|yes)(\s+\1)+", _reply,
                    flags=re.IGNORECASE):
                _reply = "dono haan"
            elif re.fullmatch(
                    r"(nahi|nako|no)(\s+\1)+", _reply,
                    flags=re.IGNORECASE):
                _reply = "dono nahi"
            # Mixed approval segments (crazy244): "sirf pay
            # wala haan baaki nahi", "delete nako pay ho",
            # "pehla wala haan dusra nahi", "haan lekin pay
            # wala nahi", "nahi, sirf pay wala haan" and
            # "delete wala bhi haan" cancelled the active
            # confirm, invented a confirm for the reply, or
            # clarified.  Each segment binds its own
            # confirm (bare head = active, baaki = every
            # still-unresolved one); any segment that does
            # not name a live confirm falls through to the
            # existing lanes untouched.
            _reply244 = re.sub(
                r"\bbhi\s+(haan|nahi|ho|nako|yes|no)\b",
                r"\1", _reply, flags=re.IGNORECASE)
            # Round10 approval surfaces (crazy262): nakki/
            # approved and cancelled/rejected are yes/no,
            # yes-first order ("yes pay no delete") binds
            # the same names, and a bare fakt/sirf name
            # ("fakt delete ho") is the named confirm.
            _reply244 = re.sub(
                r"\b(?:nakki|pakka|approved|approve|"
                r"confirmed|confirm)\b", "haan", _reply244,
                flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"\b(?:cancelled|canceled|rejected|"
                r"reject)\b", "nahi", _reply244,
                flags=re.IGNORECASE)
            # Round11 approval surfaces (crazy283):
            # wala-cancel / dono-cancel-karo are no,
            # donhi-confirm-kara is all-yes, and
            # ekhi/kuch-bhi-nahi is none; each clarified,
            # cancelled the active confirm or invented a
            # confirm for the reply text itself.
            _reply244 = re.sub(
                r"\b(wal[ai])\s+cancel\b", r"\1 nahi",
                _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"\bcancel\s+(?:karo|kara|kar do|kar)\b",
                "nahi", _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"\b(haan|nahi|ho|nako|yes|no)\s+"
                r"(?:kara|karo|kar do|kar)$", r"\1",
                _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"^(?:ekhi|kuch bhi|koi bhi|kahich|kuch)"
                r"\s+(?:nahi|nako|no)$", "koi nahi",
                _reply244, flags=re.IGNORECASE)
            # Round12 approval identity over three gated
            # clauses (crazy300): a shared yes/no over an
            # aur/ani selector list ("pehla aur teesra ho
            # dusra nahi", "1 aur 3 confirm 2 cancel",
            # "pahila ani tisra ho dusra nako"), a fakt
            # list ("fakt pahila ani shevatcha ho" -- the
            # unmentioned one is declined, never left for
            # a later haan) and pehle-do ranges cancelled
            # the active confirm, clarified, or queued
            # the reply text itself.  Distribute the
            # shared decision to each selector so every
            # segment binds its own confirm below.
            _reply244 = re.sub(r"\bcancel\b", "nahi",
                               _reply244,
                               flags=re.IGNORECASE)
            # Round14 approval identity (crazy335):
            # saglyanna/kayam ho is all-yes, fakt-except
            # and bakiche except-scopes still ask the
            # excepted confirm, te-ranges and
            # shevatche-don bind their selectors,
            # trailing fakt scopes the list before it,
            # and sagle-ho-fakt-X-nahi declines X alone.
            # Round15 approval surfaces (crazy353):
            # manjuri/manjur is the same yes as ho and
            # nakar the same no, in except/range/fakt and
            # standing scopes ("dusra sodun sagle
            # manjuri", "1 te 2 manjuri", "kayam manjuri",
            # "hamesha ke liye ho", "sagle kayamcha ho")
            # that clarified, cancelled every confirm, or
            # approved the excepted one.
            _reply244 = re.sub(
                r"\b(?:manjuri|manjur)"
                r"(?:\s+(?:dya|do|kara|kar))?\b",
                "haan", _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"\bnakar(?:\s+(?:dya|do))?\b",
                "nahi", _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"^(?:saglyanna|kayam|kayamcha|"
                r"hamesha(?:\s+ke\s+liye)?|sagle kayam|"
                r"sagle kayamcha|kayam sagle|"
                r"kayamcha sagle)\s+(ho|haan|yes)$",
                "sagle haan", _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"^(?:saglyanna|kayam|kayamcha|"
                r"hamesha(?:\s+ke\s+liye)?|sagle kayam|"
                r"sagle kayamcha|kayam sagle|"
                r"kayamcha sagle)\s+(nahi|nako|no)$",
                "sagle nahi", _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"^(?:fakt\s+)?(.+?)\s+sodun\s+"
                r"(?:bakiche|baaki|baki)\s+"
                r"(haan|ho|yes|nahi|nako|no)$",
                r"\1 sodun sagle \2", _reply244,
                flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"^fakt\s+(.+?\s+sodun\s+sagle\s+"
                r"(?:haan|ho|yes|nahi|nako|no))$",
                r"\1", _reply244, flags=re.IGNORECASE)
            _reply244 = re.sub(
                r"^(?:sagle|bakiche|baaki|baki)\s+"
                r"(haan|ho|yes|nahi|nako|no)\s+(.+?)\s+"
                r"sodun$", r"\2 sodun sagle \1", _reply244,
                flags=re.IGNORECASE)
            _exc335 = re.fullmatch(
                r"sagle\s+(?:ho|haan|manjuri|manjur)\s+"
                r"fakt\s+(.+?)\s+(?:nahi|nako|no)",
                _reply244, flags=re.IGNORECASE)
            if _exc335:
                _reply244 = (_exc335.group(1).strip()
                             + " nahi, baaki haan")
            _exc335 = re.fullmatch(
                r"sagle\s+(?:nahi|nako|no)\s+fakt\s+"
                r"(.+?)\s+(?:ho|haan|yes)",
                _reply244, flags=re.IGNORECASE)
            if _exc335:
                _reply244 = (_exc335.group(1).strip()
                             + " haan, baaki nahi")
            _reply244 = re.sub(
                r"^(.+?\s+(?:ani|aur|aani|and)\s+.+?)\s+"
                r"fakt\s+(haan|ho|yes|nahi|nako|no)$",
                r"fakt \1 \2", _reply244,
                flags=re.IGNORECASE)
            with self._lock:
                _total335 = 1 + len(
                    self._pending_queue.get(session) or [])
            _ord335 = {
                "pehla": 1, "pahila": 1, "first": 1,
                "dusra": 2, "doosra": 2, "second": 2,
                "teesra": 3, "tisra": 3, "third": 3,
                "chautha": 4, "fourth": 4,
                "shevatcha": _total335,
                "aakhri": _total335, "last": _total335}
            _span335 = re.fullmatch(
                r"(\S+)\s+te\s+(\S+)\s+"
                r"(haan|ho|yes|nahi|nako|no)",
                _reply244, flags=re.IGNORECASE)
            if _span335:
                def _idx335(_tok335):
                    _tok335 = _tok335.lower()
                    return (int(_tok335)
                            if _tok335.isdigit()
                            else _ord335.get(_tok335))
                _a335 = _idx335(_span335.group(1))
                _b335 = _idx335(_span335.group(2))
                if _a335 and _b335 and \
                        1 <= _a335 <= _b335 <= _total335:
                    _reply244 = ", ".join(
                        f"{_i335} {_span335.group(3)}"
                        for _i335 in range(
                            _a335, _b335 + 1))
            _frange335 = re.fullmatch(
                r"fakt\s+(pehle|pahile|first|aakhri|"
                r"akhri|shevatche|shevatcha|last)\s+"
                r"(do|don|teen|tin|2|3)\s+"
                r"(haan|ho|yes|nahi|nako|no)",
                _reply244, flags=re.IGNORECASE)
            if _frange335:
                _n335 = {"do": 2, "don": 2, "2": 2,
                         "teen": 3, "tin": 3, "3": 3}[
                             _frange335.group(2).lower()]
                if _frange335.group(1).lower() in (
                        "pehle", "pahile", "first"):
                    _idxs335 = list(range(1, _n335 + 1))
                else:
                    _idxs335 = list(range(
                        _total335 - _n335 + 1,
                        _total335 + 1))
                _reply244 = ", ".join(
                    f"{_i335} {_frange335.group(3)}"
                    for _i335 in _idxs335) + ", baaki " + (
                        "nahi" if _frange335.group(
                            3).lower() in (
                                "haan", "ho", "yes")
                        else "haan")
            _fakt300 = re.fullmatch(
                r"(?:fakt|sirf|keval|only)\s+(.+?)\s+"
                r"(haan|ho|yes|nahi|nako|no)",
                _reply244, flags=re.IGNORECASE)
            # Round13 (crazy317): fakt-single ("fakt
            # dusra ho" / "fakt shevatcha ho") kept asking
            # the rest; fakt scopes the whole decision,
            # so the unmentioned ones decline like the
            # fakt-list baaki above.
            _fakt317 = _fakt300.group(1).lower().split() \
                if _fakt300 else []
            if _fakt300 and (re.search(
                    r"\b(?:aur|ani|aani|and)\b",
                    _fakt300.group(1), flags=re.IGNORECASE)
                    or (len(_fakt317) == 1 and (
                        _fakt317[0].isdigit()
                        or _fakt317[0] in (
                            "pehla", "pahila", "first",
                            "dusra", "doosra", "second",
                            "teesra", "tisra", "third",
                            "chautha", "fourth",
                            "shevatcha", "aakhri",
                            "last")))):
                _reply244 = (
                    _fakt300.group(1) + " "
                    + _fakt300.group(2) + ", baaki "
                    + ("nahi" if _fakt300.group(2).lower()
                       in ("haan", "ho", "yes") else "haan"))
            def _range300(_m300):
                _n300 = {"do": 2, "don": 2, "2": 2,
                         "teen": 3, "tin": 3, "3": 3}[
                             _m300.group(2).lower()]
                if _m300.group(1).lower() in (
                        "pehle", "pahile", "first"):
                    _idx300 = list(range(1, _n300 + 1))
                else:
                    with self._lock:
                        _total300 = 1 + len(
                            self._pending_queue.get(
                                session) or [])
                    _idx300 = list(range(
                        _total300 - _n300 + 1,
                        _total300 + 1))
                return ", ".join(
                    f"{_i300} {_m300.group(3)}"
                    for _i300 in _idx300)
            _reply244 = re.sub(
                r"\b(pehle|pahile|first|aakhri|akhri|"
                r"last|shevatcha|shevatche)\s+"
                r"(do|don|teen|tin|2|3)"
                r"\s+(haan|ho|yes|nahi|nako|no)\b",
                _range300, _reply244, flags=re.IGNORECASE)
            for _pass300 in range(4):
                _new300 = re.sub(
                    r"(\S+)\s+(?:aur|ani|aani|and)\s+"
                    r"(\S+)\s+(haan|ho|yes|nahi|nako|no)\b",
                    r"\1 \3, \2 \3", _reply244,
                    flags=re.IGNORECASE)
                # Only an ordinal/digit selector starts
                # the next segment: "yes pay no delete"
                # is yes-first order, not two segments
                # (crazy262 neighbour).
                _new300 = re.sub(
                    r"\b(haan|ho|yes|nahi|nako|no)\s+"
                    r"(pehla|pahila|first|dusra|doosra|"
                    r"second|teesra|tisra|third|chautha|"
                    r"fourth|shevatcha|aakhri|last|\d+)\s+"
                    r"(haan|ho|yes|nahi|nako|no)\b",
                    r"\1, \2 \3", _new300,
                    flags=re.IGNORECASE)
                if _new300 == _reply244:
                    break
                _reply244 = _new300
            _yf262 = re.fullmatch(
                r"(yes|haan|ho|no|nahi|nako)\s+(\S+)\s+"
                r"(yes|haan|ho|no|nahi|nako)\s+(\S+)",
                _reply244, flags=re.IGNORECASE)
            if _yf262:
                _reply244 = (
                    _yf262.group(2) + " wala "
                    + _yf262.group(1) + " "
                    + _yf262.group(4) + " wala "
                    + _yf262.group(3))
            _fakt262 = re.fullmatch(
                r"(?:fakt|sirf|keval|only)\s+(.+?)\s+"
                r"(haan|ho|yes|nahi|nako|no)",
                _reply244, flags=re.IGNORECASE)
            if _fakt262 and "wala" not in \
                    _fakt262.group(1).lower() and \
                    "baaki" not in _reply244.lower():
                _reply244 = (_fakt262.group(1) + " wala "
                             + _fakt262.group(2))
            # Except-quantified approval: "pay sodun sagle
            # nahi" / "delete sodun sagla haan" resolve
            # every confirm except the named one; the
            # excepted confirm still asks, untouched.
            _exc262 = re.fullmatch(
                r"(.+?)\s+(?:sodun|ke alawa|ke siva|"
                r"except)\s+(?:sagle|sagla|sagli|sab|"
                r"saare|sare|all)\s+"
                r"(haan|nahi|ho|nako|yes|no)",
                _reply244, flags=re.IGNORECASE)
            if _exc262:
                with self._lock:
                    _all262 = [pending] + list(
                        self._pending_queue.get(session)
                        or [])
                _name262 = _exc262.group(1).strip().lower()
                _toks262 = {
                    t for t in re.findall(
                        r"[a-z0-9.]+", _name262)
                    if t not in ("wala", "wali", "the")}
                _excepted262 = [
                    _p for _p in _all262
                    if _toks262 and _toks262 <= set(
                        re.findall(
                            r"[a-z0-9.]+",
                            str(getattr(_p, "summary", "")
                                or "").lower()))]
                # Round12 (crazy300): "dusra sodun sagle
                # ho" excepts by ordinal, not by name; it
                # clarified and resolved nothing.
                _ord300 = {
                    "pehla": 0, "pahila": 0, "first": 0,
                    "dusra": 1, "doosra": 1, "second": 1,
                    "teesra": 2, "tisra": 2, "third": 2,
                    "chautha": 3, "fourth": 3,
                    "shevatcha": -1, "aakhri": -1,
                    "last": -1}.get(_name262)
                if _ord300 is None and _name262.isdigit():
                    _ord300 = int(_name262) - 1
                if not _excepted262 and _ord300 is not None \
                        and -len(_all262) <= _ord300 \
                        < len(_all262):
                    _excepted262 = [_all262[_ord300]]
                if len(_excepted262) == 1 and \
                        len(_all262) >= 2:
                    _outs262 = []
                    for _p262 in list(_all262):
                        if _p262 is _excepted262[0]:
                            continue
                        with self._lock:
                            _cur262 = self._pending.get(
                                session)
                        if _cur262 is None:
                            break
                        _sum262 = str(getattr(
                            _p262, "summary", "") or "")
                        _qm262 = re.search(
                            r"'([^']+)'", _sum262)
                        _goal262 = (_qm262.group(1)
                                    if _qm262 else _sum262)
                        _canon262 = (_goal262 + " wala "
                                     + _exc262.group(2))
                        _out262 = self._resolve_pending(
                            session, _cur262, _canon262,
                            self._parse(_canon262))
                        _outs262.append(str(
                            _out262.get("answer") or ""))
                    with self._lock:
                        _left262 = self._pending.get(session)
                    _ans262 = "\n".join(_outs262)
                    if _left262 is not None and \
                            "Confirm karo" not in _ans262:
                        # The excepted confirm still asks
                        # under its own identity (crazy300).
                        _ans262 += (
                            "\nConfirm karo: "
                            + str(getattr(
                                _left262, "summary", "")
                                or "") + " Haan ya nahi?")
                    return self._out(
                        pending.parsed.intent, _ans262,
                        status=("confirm"
                                if _left262 is not None
                                else "done"))
            # Except-plus-named approval (crazy283):
            # "pay wala sodun delete ho" cancelled the
            # active confirm and invented a confirm for
            # the reply; the named confirm binds its own
            # decision, the excepted one still asks.
            _exn283 = re.fullmatch(
                r"(.+?)\s+(?:sodun|ke alawa|ke siva|"
                r"except)\s+(.+?)\s+"
                r"(haan|nahi|ho|nako|yes|no)",
                _reply244, flags=re.IGNORECASE)
            if _exn283 and not re.search(
                    r"\b(?:sagle|sagla|sab|saare|all)\b",
                    _exn283.group(2), flags=re.IGNORECASE):
                with self._lock:
                    _all283 = [pending] + list(
                        self._pending_queue.get(session)
                        or [])
                def _bind283(_name283):
                    _toks283 = {
                        t for t in re.findall(
                            r"[a-z0-9.]+", _name283.lower())
                        if t not in ("wala", "wali", "the")}
                    _hits283 = [
                        _p for _p in _all283
                        if _toks283 and _toks283 <= set(
                            re.findall(
                                r"[a-z0-9.]+",
                                str(getattr(
                                    _p, "summary", "")
                                    or "").lower()))]
                    return (_hits283[0]
                            if len(_hits283) == 1 else None)
                _exc283 = _bind283(_exn283.group(1))
                _named283 = _bind283(_exn283.group(2))
                if _exc283 is not None and \
                        _named283 is not None and \
                        _exc283 is not _named283:
                    with self._lock:
                        _cur283 = self._pending.get(session)
                    _canon283 = (_exn283.group(2).strip()
                                 + " wala "
                                 + _exn283.group(3))
                    _out283 = self._resolve_pending(
                        session, _cur283, _canon283,
                        self._parse(_canon283))
                    with self._lock:
                        _left283 = self._pending.get(session)
                    _ans283 = str(_out283.get("answer") or "")
                    if _left283 is not None and \
                            "Confirm karo" not in _ans283:
                        _ans283 += (
                            "\nConfirm karo: "
                            + str(getattr(
                                _left283, "summary", "")
                                or "") + " Haan ya nahi?")
                    return self._out(
                        pending.parsed.intent, _ans283,
                        status=("confirm"
                                if _left283 is not None
                                else "done"))
            _reply = _reply244
            _segs244 = [
                _seg.strip() for _seg in re.split(
                    r",|\s+(?:aur|ani|aani|and|lekin|"
                    r"magar|parantu|but)\s+",
                    _reply244, flags=re.IGNORECASE)
                if _seg.strip()]
            if len(_segs244) < 2:
                _found244 = re.findall(
                    r"(?:sirf\s+|keval\s+|fakt\s+)?[\w.]+\s+"
                    r"wal[ai]\s+(?:haan|nahi|ho|nako|"
                    r"yes|no)|baaki(?:\s+sab)?\s+"
                    r"(?:haan|nahi|ho|nako)|\w+\s+"
                    r"(?:nako|ho|nahi|haan|yes|no)\b",
                    _reply244, flags=re.IGNORECASE)
                if len(_found244) >= 2 and " ".join(
                        _found244).lower() == " ".join(
                        _reply244.split()).lower():
                    _segs244 = _found244
            if len(_segs244) >= 2:
                with self._lock:
                    _all244 = [pending] + list(
                        self._pending_queue.get(session)
                        or [])
                _sums244 = [
                    str(getattr(_p, "summary", "") or "")
                    .lower() for _p in _all244]
                _ords244 = (
                    "pehla", "pahila", "first", "dusra",
                    "doosra", "second", "teesra", "tisra",
                    "third", "chautha", "fourth",
                    "shevatcha", "aakhri", "last")
                _plan244 = []
                _valid244 = True
                for _seg244 in _segs244:
                    _low244 = _seg244.lower()
                    _m244 = re.fullmatch(
                        r"(haan|han|ha|yes|yeah|ho|ok|"
                        r"nahi|nahin|no|nako)", _low244)
                    if _m244:
                        _plan244.append(
                            ("__active__", _m244.group(1)))
                        continue
                    _m244 = re.fullmatch(
                        r"(?:baaki|baki|rest)(?:\s+sab)?\s+"
                        r"(haan|nahi|ho|nako|yes|no)",
                        _low244)
                    if _m244:
                        _plan244.append(
                            ("__baaki__", _m244.group(1)))
                        continue
                    _m244 = re.fullmatch(
                        r"(?:sirf\s+|keval\s+|only\s+|"
                        r"fakt\s+)?(.+?)\s+wal[ai]\s+"
                        r"(haan|han|ha|yes|yeah|ho|ok|"
                        r"nahi|nahin|no|nako)", _low244) or \
                        re.fullmatch(
                            r"(.+?)\s+"
                            r"(haan|nahi|ho|nako|yes|no)",
                            _low244)
                    if not _m244:
                        _valid244 = False
                        break
                    _name244 = _m244.group(1).strip()
                    _yn244 = _m244.group(2)
                    if _name244 in _ords244 or \
                            _name244.isdigit():
                        # Bind the ordinal to its confirm
                        # NOW: resolving pehla first shifts
                        # the queue, so a later dusra would
                        # point past the remaining confirms.
                        # Round12 (crazy300): digit
                        # selectors bind the same confirms.
                        _idx244 = {
                            "pehla": 0, "pahila": 0,
                            "first": 0, "dusra": 1,
                            "doosra": 1, "second": 1,
                            "teesra": 2, "tisra": 2,
                            "third": 2, "chautha": 3,
                            "fourth": 3}.get(_name244)
                        if _idx244 is None and \
                                _name244.isdigit():
                            _idx244 = int(_name244) - 1
                        if _idx244 is None:
                            _idx244 = len(_all244) - 1
                        if not 0 <= _idx244 < len(_all244):
                            _valid244 = False
                            break
                        _sum244 = str(getattr(
                            _all244[_idx244], "summary", "")
                            or "")
                        _qm244 = re.search(
                            r"'([^']+)'", _sum244)
                        _goal244 = (_qm244.group(1)
                                    if _qm244 else _sum244)
                        _plan244.append(
                            (_goal244 + " wala " + _yn244,
                             None))
                        continue
                    _toks244 = {
                        t for t in re.findall(
                            r"[a-z0-9.]+", _name244)
                        if t not in ("sirf", "keval",
                                     "only", "fakt", "the")}
                    if not _toks244 or not any(
                            _toks244 <= set(re.findall(
                                r"[a-z0-9.]+", _sum244))
                            for _sum244 in _sums244):
                        _valid244 = False
                        break
                    _plan244.append(
                        (_name244 + " wala " + _yn244,
                         None))
                if _valid244 and any(
                        _kind244 != "__active__"
                        for _kind244, _ in _plan244):
                    _outs244 = []
                    for _kind244, _yn244 in _plan244:
                        if _kind244 == "__baaki__":
                            # Every confirm still
                            # unresolved at this point,
                            # each under its own name.
                            while True:
                                with self._lock:
                                    _cur244 = \
                                        self._pending.get(
                                            session)
                                if _cur244 is None:
                                    break
                                _sum244 = str(getattr(
                                    _cur244, "summary", "")
                                    or "")
                                _qm244 = re.search(
                                    r"'([^']+)'", _sum244)
                                _goal244 = (
                                    _qm244.group(1)
                                    if _qm244 else _sum244)
                                _canon244 = (
                                    _goal244 + " wala "
                                    + _yn244)
                                _out244 = \
                                    self._resolve_pending(
                                        session, _cur244,
                                        _canon244,
                                        self._parse(
                                            _canon244))
                                _outs244.append(str(
                                    _out244.get("answer")
                                    or ""))
                            continue
                        with self._lock:
                            _cur244 = self._pending.get(
                                session)
                        if _cur244 is None:
                            break
                        _canon244 = (
                            _yn244 if _kind244
                            == "__active__" else _kind244)
                        _out244 = self._resolve_pending(
                            session, _cur244, _canon244,
                            self._parse(_canon244))
                        _outs244.append(str(
                            _out244.get("answer") or ""))
                    with self._lock:
                        _left244 = self._pending.get(
                            session)
                    return self._out(
                        pending.parsed.intent,
                        "\n".join(_outs244),
                        status=("confirm"
                                if _left244 is not None
                                else "done"))
            _segs228 = re.findall(
                r"([^,]+?)\s+wala\s+"
                r"(haan|nahi|nako|ho|yes|no)"
                r"(?=,|\s+\S+\s+wala\b|\s*$)",
                _reply, flags=re.IGNORECASE)
            if len(_segs228) >= 2:
                with self._lock:
                    _all228 = [pending] + list(
                        self._pending_queue.get(session)
                        or [])
                _sums228 = [
                    str(getattr(_p, "summary", "") or "")
                    .lower() for _p in _all228]
                _valid228 = True
                for _name228, _yn228 in _segs228:
                    _toks228 = {
                        t for t in re.findall(
                            r"[a-z0-9.]+",
                            _name228.lower())
                        if t not in ("sirf", "keval",
                                     "only", "fakt",
                                     "the", "wala")}
                    if not any(
                            _toks228 and _toks228 <= set(
                                re.findall(
                                    r"[a-z0-9.]+", _sum228))
                            for _sum228 in _sums228):
                        _valid228 = False
                if not _valid228:
                    return self._out(
                        pending.parsed.intent,
                        "Wo wala confirm nahi mila, kuch "
                        "approve/cancel nahi kiya.\n"
                        f"Confirm karo: {pending.summary} "
                        "Haan ya nahi?",
                        status="confirm")
                _outs228 = []
                _cur228 = pending
                for _name228, _yn228 in _segs228:
                    _seg228 = (_name228.strip()
                               + " wala " + _yn228)
                    _out228 = self._resolve_pending(
                        session, _cur228, _seg228,
                        self._parse(_seg228))
                    _outs228.append(str(
                        _out228.get("answer") or ""))
                    with self._lock:
                        _cur228 = self._pending.get(
                            session)
                    if _cur228 is None:
                        break
                return self._out(
                    pending.parsed.intent,
                    "\n".join(_outs228),
                    status=("confirm" if _cur228 is not None
                            else "done"))
            _tail228 = re.fullmatch(
                r"(.+?\s+wala\s+"
                r"(?:haan|nahi|nako|ho|yes|no))"
                r"\s+(?:aur|ani|aani|and|mag|phir|then)"
                r"\s+(.+)", _reply, flags=re.IGNORECASE)
            if _tail228:
                _name228 = _tail228.group(1)
                _toks228 = {
                    t for t in re.findall(
                        r"[a-z0-9.]+", _name228.lower())
                    if t not in ("sirf", "keval", "only",
                                 "fakt", "the", "wala",
                                 "haan", "nahi", "nako",
                                 "ho", "yes", "no")}
                with self._lock:
                    _all228 = [pending] + list(
                        self._pending_queue.get(session)
                        or [])
                if any(_toks228 and _toks228 <= set(
                        re.findall(
                            r"[a-z0-9.]+",
                            str(getattr(_p, "summary", "")
                                or "").lower()))
                        for _p in _all228):
                    # New clause first: a gated tail queues
                    # behind the existing confirms via
                    # _set_pending, never jumps them.
                    _rest228 = _tail228.group(2).strip()
                    _multi228 = self._multi_intent(
                        _rest228, session)
                    if _multi228 is not None:
                        _rest_out228 = _multi228
                    else:
                        _rp228 = self._parse(_rest228)
                        _rest_out228 = self._dispatch(
                            _rp228, session=session,
                            source="interruption",
                            original=_rest228)
                    _named_out228 = self._resolve_pending(
                        session, pending, _name228,
                        self._parse(_name228))
                    _agg228 = dict(_named_out228)
                    _agg228["answer"] = (
                        str(_rest_out228.get("answer")
                            or "") + "\n"
                        + str(_named_out228.get("answer")
                              or ""))
                    return _agg228
            _id208 = re.fullmatch(
                r"(?:sirf\s+|keval\s+|only\s+|fakt\s+)?"
                r"(.+?)\s+"
                r"(?:wala|wali|wale)\s+"
                r"(haan|han|ha|yes|yeah|ho|ok|nahi|nahin|"
                r"no|nako)",
                _reply, flags=re.IGNORECASE) or \
                re.fullmatch(
                    r"(dono|donhi|sarva|doghe|kahi|sab|"
                    r"sagle|sagla|sagli|both|all|koi|"
                    r"pehla|pahila|first|dusra|doosra|"
                    r"second|teesra|tisra|third|chautha|"
                    r"fourth)\s+"
                    r"(haan|han|ha|yes|yeah|ho|ok|nahi|"
                    r"nahin|no|nako)",
                    _reply, flags=re.IGNORECASE)
            if _id208:
                _sel208 = _id208.group(1).strip().lower()
                _yes208 = _id208.group(2).lower() in (
                    "haan", "han", "ha", "yes", "yeah",
                    "ho", "ok")
                with self._lock:
                    _queue208 = list(
                        self._pending_queue.get(session)
                        or [])
                _all208 = [pending] + _queue208
                _ord208 = {
                    "pehla": 0, "pahila": 0, "first": 0,
                    "dusra": 1, "doosra": 1, "second": 1,
                    "teesra": 2, "tisra": 2, "third": 2,
                    "chautha": 3, "fourth": 3}
                if _sel208 in ("shevatcha", "shevatchi",
                               "shevtacha", "aakhri",
                               "akhri", "last"):
                    _targets208 = [_all208[-1]]
                elif _sel208.isdigit():
                    _idx208 = int(_sel208) - 1
                    _targets208 = (
                        [_all208[_idx208]]
                        if 0 <= _idx208 < len(_all208)
                        else [])
                elif _sel208 in ("dono", "donhi", "sarva",
                                 "doghe", "sab", "sagle",
                                 "sagla", "sagli", "both",
                                 "all", "koi") or (
                        _sel208 == "kahi"
                        and not _yes208):
                    _targets208 = list(_all208)
                elif _sel208 in _ord208:
                    _idx208 = _ord208[_sel208]
                    _targets208 = (
                        [_all208[_idx208]]
                        if _idx208 < len(_all208) else [])
                else:
                    _toks208 = {
                        t for t in re.findall(
                            r"[a-z0-9.]+", _sel208)
                        if t not in ("wala", "wali", "sirf",
                                     "only", "fakt", "the")}
                    _targets208 = [
                        _p for _p in _all208
                        if _toks208 and _toks208 <= set(
                            re.findall(
                                r"[a-z0-9.]+",
                                str(getattr(
                                    _p, "summary", "")
                                    or "").lower()))]
                if len(_targets208) != 1 and not (
                        _sel208 in ("dono", "donhi",
                                    "sarva", "doghe",
                                    "kahi", "sab", "sagle",
                                    "sagla", "sagli", "both",
                                    "all", "koi")
                        and _targets208):
                    return self._out(
                        pending.parsed.intent,
                        f"'{_sel208} wala' confirm nahi "
                        "mila, kuch approve/cancel nahi "
                        f"kiya.\nConfirm karo: "
                        f"{pending.summary} Haan ya nahi?",
                        status="confirm")
                _answers208 = []
                _status208 = "cancelled"
                for _target208 in _targets208:
                    if _target208 is pending:
                        if not self._claim_pending(
                                session, pending):
                            return self._stale_pending_out(
                                pending)
                    else:
                        with self._lock:
                            _q208 = self._pending_queue.get(
                                session) or []
                            if _target208 in _q208:
                                _q208.remove(_target208)
                            if not _q208:
                                self._pending_queue.pop(
                                    session, None)
                    if _yes208:
                        if self._killed() and \
                                _target208.parsed.intent \
                                not in ("kill_reset",):
                            _answers208.append(
                                "Kill switch tripped "
                                "meanwhile; not done.")
                            _status208 = "killed"
                            continue
                        if not callable(getattr(
                                _target208, "action", None)):
                            _answers208.append(
                                "Confirm ka action missing "
                                "hai; kuch nahi kiya.")
                            _status208 = "error"
                            continue
                        _res208 = _target208.action()
                        if isinstance(_res208, dict):
                            _answers208.append(str(
                                _res208.get("answer") or ""))
                            if _res208.get("status") not in (
                                    None, "done"):
                                _status208 = _res208["status"]
                            elif _status208 == "cancelled":
                                _status208 = "done"
                        else:
                            _answers208.append(
                                "Action ka outcome unknown "
                                "hai.")
                            _status208 = "unknown"
                    else:
                        _answers208.append(
                            "Cancelled. Kuch nahi kiya."
                            + self._run_on_cancel(
                                _target208))
                if pending not in _targets208:
                    # Named a queued confirm: the active
                    # one still asks, untouched.
                    _answers208.append(
                        f"Confirm karo: {pending.summary} "
                        "Haan ya nahi?")
                    _status208 = "confirm"
                return self._out(
                    pending.parsed.intent,
                    "\n".join(_answers208),
                    status=_status208)
            # A yes/no head carrying its own new clause
            # (crazy189): "haan, calculator kholo" cancelled
            # the pending confirm, queued the whole reply as
            # a goal, and dropped any queued second confirm
            # with it; "nahi, calculator kholo" resolved the
            # first but likewise killed the second.  The
            # head binds only the pending confirm; the rest
            # is a fresh clause under its clean identity
            # (its own gate if gated), and queued confirms
            # survive to be asked next, each with its own
            # approval.  "instead" keeps the supersede lane:
            # that is a replacement, not an addition.
            _head189 = re.match(
                r"(?P<head>haan|han|ha|yes|yeah|yep|ok|okay|"
                r"ho|bilkul|sure|theek hai|thik hai|हाँ|हां|"
                r"हो|ठीक है|nahi|nahin|no|nako|नाही|नहीं|"
                r"नको|mat karo|rehne do)"
                r"(?:\s*[,;]\s*|\s+(?:aur|and|ani|aani|mag|"
                r"phir|then|lekin|parantu|parant|but|par|"
                r"pan|आणि|और|फिर|मग|लेकिन|परंतु)\s+|\s+)"
                r"(?P<rest>.+)$", _reply, flags=re.IGNORECASE)
            if _head189 and not re.search(
                    r"\binstead\b", _head189.group("rest"),
                    flags=re.IGNORECASE):
                _rest189 = _head189.group("rest").strip(
                    " ,;.!?")
                _yes189 = _head189.group("head").lower() in (
                    "haan", "han", "ha", "yes", "yeah", "yep",
                    "ok", "okay", "ho", "bilkul", "sure",
                    "theek hai", "thik hai", "हाँ", "हां",
                    "हो", "ठीक है")
                _rpart189 = self._parse(_rest189)
                _sub189 = _rpart189.intent not in (
                    "confirm_yes", "confirm_no", "cancel") \
                    and _rpart189.confidence >= 0.7 \
                    and _rpart189.slots.get(
                        "answer_intent") != "clarify_unknown"
                if _sub189 and len(_rest189.split()) >= 2:
                    if not self._claim_pending(
                            session, pending):
                        return self._stale_pending_out(pending)
                    if _yes189:
                        if self._killed() and \
                                pending.parsed.intent not in (
                                    "kill_reset",):
                            return self._out(
                                pending.parsed.intent,
                                "Kill switch tripped "
                                "meanwhile; not done.",
                                status="killed")
                        if not callable(getattr(
                                pending, "action", None)):
                            return self._out(
                                pending.parsed.intent,
                                "Confirm ka action missing "
                                "hai; kuch nahi kiya.",
                                status="error")
                        _first189 = pending.action()
                        if not isinstance(_first189, dict):
                            return self._out(
                                pending.parsed.intent,
                                "Action ka outcome unknown "
                                "hai.", status="unknown")
                    else:
                        _first189 = self._out(
                            pending.parsed.intent,
                            "Cancelled. Kuch nahi kiya."
                            + self._run_on_cancel(pending),
                            status="cancelled")
                    # Queued confirms keep their order
                    # (crazy228): "haan aur delete
                    # report.txt" installed the new gated
                    # clause as active, jumping the queued
                    # pay confirm.  Promote the queue head
                    # first so the new clause queues
                    # behind it.
                    _promoted189 = None
                    with self._lock:
                        _q189 = self._pending_queue.get(
                            session) or []
                        if _q189 and session not in \
                                self._pending:
                            _next189 = _q189.pop(0)
                            if not _q189:
                                self._pending_queue.pop(
                                    session, None)
                            _next189.created = self.clock()
                            self._pending[session] = \
                                _next189
                            _promoted189 = _next189
                    _multi189 = self._multi_intent(
                        _rest189, session)
                    if _multi189 is not None:
                        _rest_out189 = _multi189
                    elif _rpart189.needs or \
                            _rpart189.ambiguous:
                        self._set_pending(session, Pending(
                            "clarify", _rpart189,
                            _rpart189.ambiguous,
                            created=self.clock()))
                        _rest_out189 = self._out(
                            _rpart189.intent,
                            _rpart189.ambiguous,
                            status="clarify",
                            needs=_rpart189.needs)
                    else:
                        _rest_out189 = self._dispatch(
                            _rpart189, session=session,
                            source="interruption",
                            original=_rest189)
                    _agg189 = dict(_rest_out189)
                    if _rpart189.intent == "operator_task" or \
                            "Queued:" in str(
                                _rest_out189.get("answer")
                                or ""):
                        _agg189["intent"] = "operator_task"
                    _agg189["answer"] = (
                        str(_first189.get("answer") or "")
                        + "\n"
                        + str(_rest_out189.get("answer")
                              or ""))
                    if _promoted189 is not None:
                        _agg189["answer"] += (
                            "\nConfirm karo: "
                            + str(_promoted189.summary)
                            + " Haan ya nahi?")
                        _agg189["status"] = "confirm"
                    if _rest_out189.get("status") in (
                            "confirm", "clarify", "partial",
                            "failed", "error", "unknown"):
                        _agg189["status"] = \
                            _rest_out189["status"]
                    elif _promoted189 is not None:
                        _agg189["status"] = "confirm"
                    elif _first189.get("status") == \
                            "waiting_approval":
                        _agg189["status"] = "waiting_approval"
                    return _agg189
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
                # A correction reply ("nahi report.txt
                # delete karo") supersedes with its rest:
                # dispatching the whole text kept "nahi" in
                # the goal and, for delete, lost the
                # approval gate entirely (crazy143).
                _cm = re.match(
                    r"(?:nahi|nahin|no|actually|नहीं|नाही)"
                    r"[, ]+(.+)$",
                    text.strip(), flags=re.IGNORECASE)
                if _cm:
                    _rest = _cm.group(1).strip()
                    _rpart = self._parse(_rest)
                    if _rpart.intent not in _CONTROL and \
                            _rpart.confidence >= 0.75:
                        parsed, text = _rpart, _rest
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
            if parsed.slots.get("answer_intent") != \
                    "secret_refused":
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
                # Named zone survives the AM/PM answer
                # (crazy154): wall time in THAT zone, the
                # relative date still the profile date.
                _zone154 = tzinfo_for(when.get("tz_name")) \
                    or self._tz()
                base = datetime.fromtimestamp(
                    self.clock(), _zone154).replace(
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
                    _pdate154 = (datetime.fromtimestamp(
                        self.clock(), self._tz()).date()
                        + timedelta(days=when["day_offset"]))
                    _cand = datetime(
                        _pdate154.year, _pdate154.month,
                        _pdate154.day, hour, when["minute"],
                        tzinfo=_zone154)
                    slots["when"] = {"kind": "once",
                                     "run_at": _cand.timestamp()}
                else:
                    slots["when"] = {"kind": "once",
                                     "run_at": base.timestamp()}
                # Before-event offset survives the AM/PM
                # answer (crazy45): fire before the event,
                # not at it.
                if when.get("tz_name"):
                    slots["when"] = {
                        **slots["when"],
                        "tz_name": when["tz_name"]}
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
        # A sensitive-artefact transfer confirm carries
        # the secret warning with the gate: sharing the
        # card artefact is confirmable operator work,
        # never a silent queue, and the warning is part
        # of what the user confirms.
        _warn = ("Password chat mein mat bhejo; ye "
                 "sensitive hai, sirf sahi bande ko hi "
                 "share karna. "
                 if getattr(parsed, "slots", {}).get(
                     "sensitive_artefact") else "")
        return self._out(
            parsed.intent,
            _warn
            + f"Confirm karo: {summary} Haan ya nahi?"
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
        # Canonical strict reading (friday.kill_control):
        # corrupt/missing kill state (including kill=None on
        # a panel, which always wires a switch) is blocked,
        # never "not killed", matching the panel/daemon.
        from friday.kill_control import kill_blocked
        return kill_blocked(self.panel)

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
            if parsed.slots.get("scope") == "all" and \
                    action in ("pause", "resume") and \
                    parsed.slots.get("vague_scope") is not True:
                # All-work pause/resume with no live task is
                # global control (scheduled/background work
                # still holds), not an idle shrug (crazy210:
                # Devanagari all-work pause reported no task
                # and never paused).
                _p = Parsed(action, raw=parsed.raw,
                            confidence=0.97)
                return self._dispatch(
                    _p, session=session, source="chat",
                    original=parsed.raw)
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
        _durable_note = ""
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
            # No daemon: canonical kill, not the old partial
            # copy (trip + three task states, no progress /
            # persist / orb / cursor / voice / preview).
            from friday.kill_control import trip_kill
            verdict = trip_kill(self.panel)
            if verdict.get("detail"):
                _durable_note = " " + verdict["detail"] + "."
            if not verdict["tripped"]:
                return self._out(
                    "kill",
                    "Kill confirm nahi hua; state unknown hai.",
                    status="unknown", killed=None)
        # Kill-first compound (crazy359): "kill kar pan
        # gaana vajav" tripped the switch and silently
        # dropped the sibling.  Like pause-first, the
        # sibling is named and held unqueued, never run
        # behind the kill and never swallowed.
        _sibling = re.search(
            r"\b(?:pan|lekin|magar|but|ani|aani|aur|and)\b"
            r"[, ]+(.+)$", str(original or ""),
            flags=re.IGNORECASE)
        _note = ""
        if _sibling and re.search(
                r"\b(?:vajav|bajao|ughad|kholo|open|play|"
                r"chalao|chalav|band|close|bhejo|pathav)\b",
                _sibling.group(1), flags=re.IGNORECASE):
            _note = (" Kill switch tripped hai, isliye ye "
                     "task nahi chalaya: "
                     + _sibling.group(1).strip() + ".")
        return self._out("kill",
                         "Kill switch tripped. Everything stopped. "
                         "Say 'reset kill switch' when ready."
                         + _durable_note + _note,
                         killed=True)

    def _do_kill_reset(self, parsed, *, session, original):
        def action():
            daemon = getattr(self.panel, "daemon", None)
            if daemon is not None:
                daemon.reset_kill(source="conversation")
            else:
                from friday.kill_control import reset_kill
                reset_kill(self.panel)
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
                         answer_intent="status",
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
        # Help lists the registry's ready state, not a bare
        # capability catalogue: claiming "I can" for a
        # capability whose toggle/surface/model is absent (or
        # while the kill switch is tripped) fabricates
        # readiness.
        from friday.self_awareness import capability_registry
        try:
            _keyed = self.panel.router_adapter.keyed_providers()
        except Exception:  # noqa: BLE001 - unknown, not none
            _keyed = None
        try:
            _killed = self._killed()
        except Exception:  # noqa: BLE001
            _killed = True
        reg = capability_registry(
            getattr(self.panel, "profile", None),
            router_providers=(
                [{"id": k, "chat_available": True,
                  "local_present": True
                  if k.startswith("local-") else None,
                  "key": {"saved": True}} for k in _keyed]
                if _keyed is not None else None),
            surface_attached=getattr(
                self.panel, "operator", None) is not None,
            wiring={"kill_tripped": _killed is True})
        lines = []
        if reg.get("kill_tripped"):
            lines.append("Kill switch is tripped: nothing "
                         "below is ready until it is reset.")
        for c in reg["capabilities"]:
            state = "ready" if c.get("ready") is True \
                else "not ready yet"
            lines.append(
                f"- [{state}] {c['can']} "
                f"(needs: {c['needs']})")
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
            _scope154 = parsed.slots.get("scope")
            if _scope154 in ("alarm", "timer"):
                _cands = [j for j in _cands
                          if _scope154 in j.goal.lower()]
            elif _scope154 == "reminder":
                _cands = [j for j in _cands
                          if "alarm" not in j.goal.lower()
                          and "timer" not in j.goal.lower()]
            if parsed.slots.get("all"):
                # Skip-all in scope (crazy154): every
                # active job in noun scope skips one
                # occurrence; other scopes untouched.
                if not _cands:
                    return self._out(
                        "schedule_edit",
                        "Skip karne ke liye koi matching "
                        "reminder nahi hai.",
                        status="clarify")
                _done154 = []
                for _j154 in list(_cands):
                    _u154 = None
                    for _ in range(max(1, min(30, int(
                            parsed.slots.get(
                                "skip_count") or 1)))):
                        _u154 = self.panel.scheduler \
                            .skip_next(_j154.id)
                        if _u154 is None or \
                                _u154.status == "done":
                            break
                    if _u154 is not None:
                        _done154.append(
                            self._safe_goal(_j154))
                return self._out(
                    "schedule_edit",
                    f"Skipped next {len(_done154)} "
                    "job(s): " + ", ".join(
                        f"'{g}'" for g in _done154) + ".",
                    count=len(_done154))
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
            _pscope154 = parsed.slots.get("scope")
            if not parsed.slots.get("all") and \
                    _pscope154 in ("alarm", "timer",
                                   "reminder"):
                if _pscope154 in ("alarm", "timer"):
                    _cands = [j for j in _cands
                              if _pscope154
                              in j.goal.lower()]
                else:
                    _cands = [j for j in _cands
                              if "alarm"
                              not in j.goal.lower()
                              and "timer"
                              not in j.goal.lower()]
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
            if parsed.slots.get("selectors"):
                # Two named (crazy154): exact identity for
                # each; a missing/ambiguous name clarifies
                # with NO partial pause/resume.
                _targets154 = []
                for _sel154 in parsed.slots["selectors"]:
                    _m154 = self._exact_goal_first(
                        [j for j in _cands if all(
                            t in j.goal.lower()
                            for t in
                            _sel154.lower().split())],
                        _sel154)
                    if len(_m154) != 1:
                        return self._out(
                            "schedule_edit",
                            f"'{_sel154}' naam ka koi "
                            f"{_want} reminder nahi hai.",
                            status="clarify")
                    if _m154[0] not in _targets154:
                        _targets154.append(_m154[0])
                _done154 = []
                for _j154 in _targets154:
                    _u154 = (
                        self.panel.scheduler.pause(_j154.id)
                        if _action == "pause" else
                        self.panel.scheduler.resume(_j154.id))
                    if _u154 is not None:
                        _done154.append(
                            self._safe_goal(_j154))
                return self._out(
                    "schedule_edit",
                    f"{_action.capitalize()}d "
                    f"{len(_done154)} job(s): "
                    + ", ".join(f"'{g}'" for g in _done154)
                    + ".", count=len(_done154))
            if _jid:
                _cands = [j for j in _cands if j.id == _jid]
            elif _sel:
                _ord_job, _is_ord = self._ordinal_job(
                    _sel, _cands)
                if _is_ord:
                    _cands = [_ord_job] if _ord_job else []
                else:
                    _cands = self._exact_goal_first(
                        [j for j in _cands if all(
                            t in j.goal.lower()
                            for t in _sel.split())], _sel)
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
        if _action == "rename":
            # Rename in place (crazy231): goal identity
            # changes, time/recurrence untouched; a missing
            # or ambiguous selector clarifies, never a
            # duplicate job under the new name.
            _rsel = (parsed.slots.get("selector")
                     or "").strip().lower()
            _rnew = (parsed.slots.get("new_goal")
                     or "").strip()
            _alias231 = {
                "जिम": "gym", "gym": "जिम",
                "दवा": "dawa", "dawa": "दवा",
                "दवाई": "dawai", "dawai": "दवाई"}
            _rcands = self._exact_goal_first(
                [j for j in jobs if _rsel and all(
                    t in j.goal.lower()
                    or _alias231.get(t, t) in j.goal.lower()
                    for t in _rsel.split())], _rsel)
            if not _rnew or len(_rcands) != 1:
                return self._out(
                    "schedule_edit",
                    "Kaunsa reminder rename karun? Naam "
                    "clear bolo.", status="clarify")
            try:
                _rupd = self.panel.scheduler.update(
                    _rcands[0].id, goal=_rnew)
            except ValueError as exc:
                return self._out(
                    "schedule_edit",
                    f"Rename nahi hua: {exc}.",
                    status="clarify")
            if _rupd is None:
                return self._out(
                    "schedule_edit",
                    "Rename karne ke liye koi matching "
                    "reminder nahi hai.", status="clarify")
            return self._out(
                "schedule_edit",
                f"Renamed '{_rcands[0].goal}' to "
                f"'{_rupd.goal}' -- next run "
                + self._fmt_ts(_rupd.next_run) + ".",
                job=_rupd.to_dict())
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
                    _cands = self._exact_goal_first(
                        _cands, _sel)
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
                        _u134 = self.panel.scheduler \
                            .shift_next(_j134.id, int(_snooze))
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
                _updated = self.panel.scheduler.shift_next(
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
            _verb = ("Moved earlier" if int(_snooze) < 0
                     else "Extended" if _action == "extend"
                     else "Snoozed")
            if _updated.status == "paused":
                _remain = max(0, int(
                    (_updated.next_run or self.clock())
                    - (_updated.paused_at or self.clock())))
                return self._out(
                    "schedule_edit",
                    f"{_verb} '{_job.goal}' by "
                    f"{abs(int(_snooze)) // 60} minute -- "
                    f"paused hai, {_remain // 60} minute "
                    "bacha hai.",
                    job=_updated.to_dict())
            return self._out(
                "schedule_edit",
                f"{_verb} '{_job.goal}' by "
                f"{abs(int(_snooze)) // 60} minute -- next "
                "run " + self._fmt_ts(_updated.next_run)
                + ".", job=_updated.to_dict())
        selector = (parsed.slots.get("selector") or "").strip().lower()
        when = parsed.slots.get("when") or {}
        _job_id = parsed.slots.get("job_id")
        if _job_id:
            # Bound by a selector-clarify answer: exactly the
            # listed job the user picked.
            matches = [j for j in jobs if j.id == _job_id]
        else:
            # Ordinal move (crazy247): "move the second
            # reminder..." clarified instead of editing
            # the second job like ordinal cancel does.
            _ord_job, _is_ord = self._ordinal_job(
                selector, jobs)
            if _is_ord:
                matches = [_ord_job] if _ord_job else []
            else:
                matches = [j for j in jobs if selector and
                           all(t in j.goal.lower()
                               for t in selector.split())]
                matches = self._exact_goal_first(
                    matches, selector)
            if not matches and selector and not _is_ord:
                matches = [j for j in jobs
                           if selector.split()[0]
                           in j.goal.lower()]
                matches = self._exact_goal_first(
                    matches, selector)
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
                # Round13 (crazy303): midnight-tonight /
                # noon-tomorrow is a dated reschedule
                # (recurring becomes once), not a bare
                # time-of-day edit keeping the recurrence.
                r"sunday|tarikh|tonight|midnight|noon)\b",
                original.lower()):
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
        elif when.get("kind") == "once" and job.next_run \
                and not re.search(
                r"\b(kal|tomorrow|parso|parva|udya|today|aaj|"
                r"january|february|march|april|may|june|july|"
                r"august|september|october|november|december|"
                r"monday|tuesday|wednesday|thursday|friday|"
                r"saturday|sunday|somvar|mangalvar|budhvar|"
                r"guruvar|shukravar|shanivar|ravivar|tarikh|"
                r"roz|darroj|daily|every|har|next|agle)\b",
                original.lower()):
            # Bare new clock on a one-shot (crazy154):
            # "move gym reminder from 9 am to 11 am" moved
            # tomorrow's job to TODAY 11 am; the date is
            # the job's, only the clock changes.
            _newt154 = datetime.fromtimestamp(
                when["run_at"], self._tz())
            _cand154 = datetime.fromtimestamp(
                job.next_run, self._tz()).replace(
                    hour=_newt154.hour,
                    minute=_newt154.minute, second=0,
                    microsecond=0)
            if _cand154.timestamp() <= self.clock():
                return _clarify(
                    "Woh time us din beet chuka hai. "
                    "Kaunsi date aur time karun?")
            when = {"kind": "once",
                    "run_at": _cand154.timestamp(),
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
        # Cancelled scope (crazy211): cancelled rows are
        # retained with status='cancelled' but the live
        # list excludes them; listing them must read the
        # retained rows and cancel nothing.
        jobs = self.panel.scheduler.list(
            include_done=parsed.slots.get("status")
            in ("cancelled", "completed"))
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
        elif parsed.slots.get("status") == "active":
            jobs = [j for j in jobs if j.status == "active"]
        elif parsed.slots.get("status") == "cancelled":
            jobs = [j for j in jobs
                    if j.status == "cancelled"]
        elif parsed.slots.get("status") == "overdue":
            # Overdue scope (crazy339): live jobs whose
            # next run already passed, never every job.
            jobs = [j for j in jobs if j.status == "active"
                    and j.next_run
                    and j.next_run < self.clock()]
        elif parsed.slots.get("status") == "completed":
            # Completed scope (crazy303): retained done
            # rows only, never the live list.
            jobs = [j for j in jobs if j.status == "done"]
        if parsed.slots.get("kind"):
            # Kind scope (crazy303): daily/weekly lists
            # match that recurrence kind exactly.
            jobs = [j for j in jobs
                    if j.kind == parsed.slots["kind"]]
        if parsed.slots.get("weekday") is not None:
            # Weekday scope (crazy303): next run falls
            # on that weekday in the profile zone.
            jobs = [j for j in jobs if j.next_run
                    and datetime.fromtimestamp(
                        j.next_run, self._tz()).weekday()
                    == int(parsed.slots["weekday"])]
        if parsed.slots.get("clock"):
            # Clock scope (crazy303): next run at that
            # wall time, or a recurrence pinned to it.
            jobs = [j for j in jobs
                    if (j.next_run and datetime.fromtimestamp(
                        j.next_run, self._tz()).strftime(
                            "%H:%M")
                        == parsed.slots["clock"])
                    or getattr(j, "daily_time", None)
                    == parsed.slots["clock"]]
        if parsed.slots.get("week_offset"):
            # Next-week list (crazy211): exact window
            # (now+7d, now+14d], never every job.
            _from211 = self.clock() + 7 * 86400
            _until211 = self.clock() + 14 * 86400
            jobs = [j for j in jobs if j.next_run
                    and _from211 < j.next_run <= _until211]
        if parsed.slots.get("month_offset") is not None:
            # This-month list/count (crazy231): exact
            # calendar-month window in the profile zone,
            # never every job however far out.
            _now231 = datetime.fromtimestamp(
                self.clock(), self._tz())
            _mo231 = _now231.month + int(
                parsed.slots["month_offset"])
            _y231 = _now231.year + (_mo231 - 1) // 12
            _mo231 = (_mo231 - 1) % 12 + 1
            jobs = [j for j in jobs if j.next_run
                    and (lambda _d: _d.year == _y231
                         and _d.month == _mo231)(
                        datetime.fromtimestamp(
                            j.next_run, self._tz()))]
        if parsed.slots.get("year_offset") is not None:
            # Next-year list (crazy286): exact calendar
            # year in the profile zone, never every job.
            _y286 = datetime.fromtimestamp(
                self.clock(), self._tz()).year + int(
                    parsed.slots["year_offset"])
            jobs = [j for j in jobs if j.next_run
                    and datetime.fromtimestamp(
                        j.next_run, self._tz()).year
                    == _y286]
        if parsed.slots.get("weekend_offset") is not None:
            # This/next-weekend list (crazy286): the
            # Saturday-Sunday pair of the current week
            # (or the next), exact dates, never all jobs.
            _today286 = datetime.fromtimestamp(
                self.clock(), self._tz()).date()
            _sat286 = _today286 + timedelta(
                days=(-1 if _today286.weekday() == 6
                      else (5 - _today286.weekday()) % 7)
                + 7 * int(parsed.slots["weekend_offset"]))
            _days286 = {_sat286,
                        _sat286 + timedelta(days=1)}
            jobs = [j for j in jobs if j.next_run
                    and datetime.fromtimestamp(
                        j.next_run, self._tz()).date()
                    in _days286]
        if parsed.slots.get("within_days"):
            # Week-scoped list (crazy175): exact next_run
            # window, never every job however far out.
            _until175 = self.clock() + int(
                parsed.slots["within_days"]) * 86400
            jobs = [j for j in jobs if j.next_run
                    and self.clock() - 86400 <= j.next_run
                    <= _until175]
        if parsed.slots.get("day_part"):
            # Day-part list (crazy321): tomorrow-morning/
            # evening lists match that part of the day in
            # the profile zone, never every job that day.
            _ranges321 = {
                "morning": (5, 12), "afternoon": (12, 17),
                "evening": (17, 21), "night": (21, 29)}
            _lo321, _hi321 = _ranges321.get(
                parsed.slots["day_part"], (0, 24))

            def _in_part321(job):
                if not job.next_run:
                    return False
                _h321 = datetime.fromtimestamp(
                    job.next_run, self._tz()).hour
                if _hi321 > 24:
                    return _h321 >= _lo321 \
                        or _h321 < _hi321 - 24
                return _lo321 <= _h321 < _hi321

            jobs = [j for j in jobs if _in_part321(j)]
        if parsed.slots.get("day_offset") is not None:
            # Day-scoped list (crazy154, run17): jobs whose
            # schedule includes that profile-zone date.  For
            # recurring jobs that is the recurrence occurrence
            # on the date (daily 22:00 is today's job even
            # after 22:00, when next_run is tomorrow), never
            # every job.
            _want154 = (datetime.fromtimestamp(
                self.clock(), self._tz()).date()
                + timedelta(days=int(parsed.slots["day_offset"])))
            jobs = [j for j in jobs
                    if self._job_occurs_on(j, _want154)]
            if not jobs:
                _noun154 = {"alarm": "alarm",
                            "timer": "timer",
                            "reminder": "reminder"}.get(
                                _scope, "scheduled job")
                return self._out(
                    "schedule_list",
                    f"Us din koi {_noun154} nahi hai.",
                    jobs=[], count=0, scope=_scope)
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
            # Reminder scope is the non-alarm/timer rest
            # (crazy193), like schedule_list: "sagale
            # reminder radda kar" must not sweep alarms,
            # and gym/dawai goals carry no "reminder" noun.
            if _scope == "reminder":
                _targets = [j for j in jobs
                            if "alarm" not in j.goal.lower()
                            and "timer" not in j.goal.lower()]
            else:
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
        if parsed.slots.get("selectors"):
            # Two named cancel (crazy154): confirm both
            # exact jobs together; missing/ambiguous
            # clarifies and cancels nothing.
            _targets154 = []
            for _sel154 in parsed.slots["selectors"]:
                _m154 = [j for j in jobs if all(
                    t in j.goal.lower()
                    for t in _sel154.lower().split())]
                if len(_m154) != 1:
                    return self._out(
                        "schedule_cancel",
                        f"'{_sel154}' naam ka koi "
                        "scheduled job nahi hai.",
                        status="clarify")
                if _m154[0] not in _targets154:
                    _targets154.append(_m154[0])
            def _cancel_two(targets=tuple(_targets154)):
                _done = [self._safe_goal(j) for j in targets
                         if self.panel.scheduler.cancel(j.id)]
                return self._out(
                    "schedule_cancel",
                    f"Cancelled {len(_done)} job(s): "
                    + ", ".join(f"'{g}'" for g in _done)
                    + ".", cancelled=len(_done))
            return self._confirm(
                session, parsed,
                f"cancel {len(_targets154)} scheduled "
                "job(s) (" + ", ".join(
                    self._safe_goal(j)
                    for j in _targets154) + ")?",
                _cancel_two)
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
            # Ordinal noun scope (crazy154): "dusra
            # alarm" counts alarms only.
            _cscope154 = parsed.slots.get("scope")
            _ojobs154 = jobs
            if _cscope154 in ("alarm", "timer"):
                _ojobs154 = [j for j in jobs
                             if _cscope154
                             in j.goal.lower()]
            elif _cscope154 == "reminder":
                _ojobs154 = [j for j in jobs
                             if "alarm"
                             not in j.goal.lower()
                             and "timer"
                             not in j.goal.lower()]
            _ord_job, _is_ord = self._ordinal_job(
                selector, _ojobs154)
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
                _alias247 = {
                    "जिम": "gym", "gym": "जिम",
                    "दवा": "dawa", "dawa": "दवा",
                    "दवाई": "dawai", "dawai": "दवाई"}
                # Recurrence descriptor ("roz wala" /
                # "daily") describes schedule kind, not
                # goal text: match recurring jobs, or the
                # sole job when only one exists (still
                # confirm-gated below).
                _recur_words = {
                    "roz", "daily", "roj", "har", "din",
                    "every", "day", "weekly", "hafta",
                    "monthly", "mahina"}
                if _sel_tokens and all(
                        t in _recur_words
                        for t in _sel_tokens):
                    matches = [
                        j for j in jobs
                        if getattr(j, "kind", "") != "once"
                        or getattr(j, "interval_seconds",
                                   None)
                        or getattr(j, "daily_time", "")]
                    if not matches and len(jobs) == 1:
                        matches = list(jobs)
                else:
                    matches = [j for j in jobs
                               if _sel_tokens and
                               all(t in j.goal.lower()
                                   or _alias247.get(t, t)
                                   in j.goal.lower()
                                   for t in _sel_tokens)]
                    matches = self._exact_goal_first(
                        matches, " ".join(_sel_tokens))
            else:
                matches = [target] if target else []
            if matches and not _is_ord and not _time_m \
                    and not all(
                        t in {"roz", "daily", "roj", "har",
                              "din", "every", "day",
                              "weekly", "hafta", "monthly",
                              "mahina"}
                        for t in _sel_tokens):
                # Superset-only identity (crazy247):
                # "gym" vs only "gym bag" confirmed
                # cancelling a job never named exactly;
                # ask which, answerable, cancel nothing.
                _sel247 = " ".join(_sel_tokens)
                _alias247 = {
                    "जिम": "gym", "gym": "जिम",
                    "दवा": "dawa", "dawa": "दवा",
                    "दवाई": "dawai", "dawai": "दवाई"}
                if not any(
                        self._goal_is_selector(
                            j.goal, _sel247)
                        or self._goal_is_selector(
                            j.goal,
                            _alias247.get(_sel247, ""))
                        for j in matches):
                    return self._selector_clarify(
                        session, parsed,
                        f"'{_sel247}' naam ka exact "
                        "reminder nahi hai. Kaunsa wala?",
                        [(j.id, self._safe_goal(j))
                         for j in matches])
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
                and not _ordinal_miss and not selector:
            # No selector and only one job exists; a named
            # selector matching nothing (crazy247: "gym"
            # vs only "gym bag") never retargets to it.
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
    def _pronoun_candidates(self, attr):
        """Non-owner persons with a stored ``attr`` fact.

        Pronoun binding (crazy232): uska/usko/tila bind
        only when exactly one named other person carries
        that attribute/preference; two candidates clarify
        and none stays unknown -- never a guess, and the
        owner's own fact is never lent to the pronoun.
        """
        _syn = {"sheher": {"sheher", "shahar", "city"},
                "shahar": {"sheher", "shahar", "city"},
                "city": {"sheher", "shahar", "city"},
                "rang": {"rang", "colour", "color"},
                "colour": {"rang", "colour", "color"},
                "khana": {"khana", "food"},
                "gaon": {"gaon", "gaav", "village"},
                "naam": {"naam", "name", "naav"}}
        _want = _syn.get(attr, {attr})
        _owner_words = {
            "mera", "meri", "mere", "my", "maza", "mazi",
            "majha", "majhi", "mujhe", "mala", "main", "i",
            "rule", "tumhara", "uska", "uski"}
        _cands = {}
        for _kind in ("fact", "preference"):
            for _item in self.panel.memory.list_items(
                    _kind, limit=10000):
                _low = _item["text"].lower()
                _person = None
                if attr == "pasand":
                    _op = _other_pref_parse(_item["text"])
                    if _op:
                        _person = _op[0]
                elif attr in ("naam", "name", "naav"):
                    # "uska naam kya hai" (crazy266): the
                    # antecedent is any named non-owner
                    # person carrying a fact/preference.
                    _op = _other_pref_parse(_item["text"])
                    if _op:
                        _person = _op[0]
                    else:
                        _m = re.match(
                            r"^(\w+)\s+(?:ka|ki|ke|cha|chi|"
                            r"che)\s+(\w+)\b", _low)
                        if _m:
                            _person = _m.group(1)
                else:
                    _m = re.match(
                        r"^(\w+)\s+(?:ka|ki|ke|cha|chi|che)\s+"
                        r"(\w+)\b", _low)
                    if _m and _m.group(2) in _want:
                        _person = _m.group(1)
                if _person and _person.lower() \
                        not in _owner_words:
                    _cands.setdefault(
                        _person.lower(), []).append(
                            _item["text"])
        return _cands

    def _do_memory_remember(self, parsed, *, session, original):
        _texts = parsed.slots.get("texts")
        if _texts and len(_texts) >= 2:
            # Compound clauses (crazy131): store each with
            # its own owner/polarity, report all outcomes;
            # a refused clause never hides the stored ones.
            import copy as _copy131
            _outs, _bad = [], False
            for _idx131, _t in enumerate(_texts):
                _sub = _copy131.copy(parsed)
                _sub.slots = {k: v for k, v in
                              parsed.slots.items()
                              if k != "texts"}
                if _idx131:
                    # A correction scopes its first clause
                    # (crazy359): later clauses are added
                    # facts, not further corrections of the
                    # same attribute ("majhi bahin Sneha
                    # ahe, Priya majhi chulat bahin ahe"
                    # must not supersede Sneha).
                    _sub.slots.pop("correction_of", None)
                    _sub.slots.pop("whole_scope", None)
                _sub.slots["text"] = _t
                _r = self._do_memory_remember(
                    _sub, session=session, original=_t)
                _outs.append(str(_r.get("answer") or ""))
                _bad = _bad or _r.get("status") in (
                    "refused", "partial")
            return self._out(
                "memory_remember", "\n".join(_outs),
                status="partial" if _bad else "done")
        # Pronoun correction (crazy232): bind to the unique
        # non-owner antecedent or clarify storing nothing.
        _pcorr = parsed.slots.get("pronoun_correction")
        if _pcorr:
            _pattr, _pval = _pcorr
            _cands = self._pronoun_candidates(_pattr)
            if len(_cands) != 1:
                return self._out(
                    "memory_remember",
                    "Kiski baat kar rahe ho? Naam bata do, "
                    "phir unki baat unke naam se yaad rakh "
                    "lunga.", status="clarify")
            _person = next(iter(_cands))
            parsed.slots["text"] = (
                f"{_person.title()} ka {_pattr} {_pval} hai")
            parsed.slots["correction_of"] = (
                f"{_person} {_pattr}")
        # Bare correction (crazy232): "Pune nahi Mumbai"
        # replaces the unique stored fact carrying the old
        # value; "galat bola Mumbai hai" replaces the sole
        # stored fact's value.  No/ambiguous antecedent
        # clarifies and stores nothing.
        _bare = parsed.slots.get("bare_correction")
        if _bare:
            _bold, _bnew = _bare
            _bfacts = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if _item["text"].lower().startswith(
                            "rule:"):
                        continue
                    _bfacts.append(_item["text"])
            if _bold:
                _hits = [f for f in _bfacts
                         if _bold.lower() in set(re.findall(
                             r"[^\W_]+", f.lower(),
                             re.UNICODE))]
            else:
                _hits = _bfacts
            if len(_hits) != 1:
                return self._out(
                    "memory_remember",
                    "Kya sudharna hai, thoda saaf bata do -- "
                    "purani baat pakki nahi hai, isliye kuch "
                    "nahi badla.", status="clarify")
            _old_fact = _hits[0]
            if _bold:
                _new_fact = re.sub(
                    r"\b" + re.escape(_bold) + r"\b", _bnew,
                    _old_fact, count=1, flags=re.IGNORECASE)
                _corr_toks = [t for t in re.findall(
                    r"[^\W_]+", _old_fact.lower(), re.UNICODE)
                    if t not in ("mera", "meri", "mere", "my",
                                 "maza", "majha", "hai", "ahe",
                                 "is", _bold.lower())]
            else:
                _new_fact = re.sub(
                    r"(\S+)(\s+(?:hai|ahe|is))$", _bnew + r"\2",
                    _old_fact)
                if _new_fact == _old_fact:
                    _new_fact = f"{_old_fact} {_bnew}"
                _corr_toks = [t for t in re.findall(
                    r"[^\W_]+", _old_fact.lower(), re.UNICODE)
                    if t not in ("mera", "meri", "mere", "my",
                                 "maza", "majha", "hai", "ahe",
                                 "is")]
                _corr_toks = _corr_toks[:1]
            parsed.slots["text"] = _new_fact
            if _corr_toks:
                # Owner facts correct by attribute; a named
                # other person's fact by person+attribute.
                _own_m = re.match(
                    r"^(\w+)\s+(?:ka|ki|ke)\s+(\w+)\b",
                    _old_fact.lower())
                if _own_m and _own_m.group(1) not in (
                        "mera", "meri", "mere", "my"):
                    parsed.slots["correction_of"] = (
                        f"{_own_m.group(1)} "
                        f"{_own_m.group(2)}")
                else:
                    parsed.slots["correction_of"] = \
                        _corr_toks[0]
        text = parsed.slots["text"]
        from friday.secrets_text import contains_secret
        if contains_secret(text) or contains_secret(original) \
                or contains_secret_shape(text) \
                or contains_secret_shape(original):
            return self._out(
                "memory_remember",
                "Password chat mein mat bhejo. Ye secret lagta hai, "
                "isliye memory mein store nahi "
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
            ("is mahine", "mahina: " + _now_dt.strftime(
                "%b %Y")),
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
            # Already anchored with an exact date (crazy232
            # start scopes): a second month label broke the
            # start-scope frame.
            if re.search(r"\(\d{2} [A-Z][a-z]{2} \d{4}\)",
                         text):
                break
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
        # A standing rule is conditional by design
        # (crazy287: "rule: agar main code puchu to
        # example do"), never a hypothetical fact.
        hypothetical = bool(re.search(
            r"\b(agar|if|would|shayad|maybe|hoti|hota|hote|"
            r"suppose|imagine|kaash)\b", text.lower())) \
            and not text.lower().startswith("rule:")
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
        # Honest delete outcomes (suite7): a supersede/
        # retraction lane whose delete() misses must never
        # report the old fact gone.  Failures are counted
        # here and surface as partial/error at the return;
        # the brain copy is forgotten only when the profile
        # row actually deleted, so both stores stay
        # consistent and a retry can still find the fact.
        _delete_failures = 0

        def _delete_old(_kind, _item):
            nonlocal _delete_failures
            if self.panel.memory.delete(
                    _kind, _item["id"]) is not True:
                _delete_failures += 1
                self.last_memory_error = (
                    "memory delete missed listed id "
                    f"for {_kind}")
                return False
            try:
                self.panel.memory_brain.forget(
                    contains=_item["text"])
            except Exception as _exc:  # noqa: BLE001
                self.last_memory_error = (
                    f"memory_brain forget: "
                    f"{type(_exc).__name__}")
            return True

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
                r"(.+?)\s+(\S+)\s+nahi(?:\s+(?:hai|ahe))?,\s*(.+?)"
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
                    r"(.+?)\s+(\S+)\s+nahi(?:\s+(?:hai|ahe))?$", text,
                    re.IGNORECASE)
                if _m:
                    _neg_subj, _neg_old = (_m.group(1),
                                           _m.group(2))
        if _neg_subj and _pref_parse(text) is None and \
                _other_pref_parse(text) is None and \
                parsed.slots.get("correction_of") != "health":
            # A negated condition is itself the health fact
            # (crazy212), like a dislike: retracting it into
            # unknown made the bimari ask deny knowledge the
            # user had just stated.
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
                _retracted = sum(
                    1 for _kind, _item in _matched
                    if _delete_old(_kind, _item))
                if _delete_failures:
                    return self._out(
                        "memory_remember",
                        f"Purana hatana pura nahi hua: "
                        f"{_delete_failures} item abhi bhi "
                        f"memory mein hai "
                        f"({_matched[0][1]['text']}); dobara "
                        f"try karo.",
                        status="partial" if _retracted
                        else "error",
                        retracted=_retracted,
                        delete_failed=_delete_failures)
                return self._out(
                    "memory_remember",
                    f"Samajh gaya, purana hata diya: "
                    f"{_matched[0][1]['text']}. Naya value "
                    f"batao to yaad rakh lunga.",
                    retracted=_retracted)
            if _neg_new is not None:
                for _kind, _item in _matched:
                    if _item["text"].lower() == \
                            _neg_new.lower():
                        continue
                    _delete_old(_kind, _item)
                text = _neg_new
                _corrected = True
        # Relation-identity supersede (crazy194): "Rahul
        # mera bhai hai" after "Rahul mera dost hai" is the
        # same person's corrected relation, never both; a
        # different person's same relation survives.
        _rel194 = re.match(
            r"^(\S+)\s+(?:mera|meri|mere|majha|majhi|maza|"
            r"mazi|my)\s+(?:dost|mitra|maitrin|bhai|bhau|"
            r"behen|bahin|friend|sister|brother|papa|maa|"
            r"aai|baba)\s+(?:hai|ahe|is)$", text.lower()) or \
            re.match(
                r"^(\S+)\s+is\s+my\s+(?:friend|sister|"
                r"brother)$", text.lower())
        if _rel194:
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if _item["text"].lower() == text.lower():
                        continue
                    _old194 = re.match(
                        r"^(\S+)\s+(?:mera|meri|mere|majha|"
                        r"majhi|maza|mazi|my)\s+(?:dost|mitra|"
                        r"maitrin|bhai|bhau|behen|bahin|friend|"
                        r"sister|brother|papa|maa|aai|baba)\s+"
                        r"(?:hai|ahe|is)$",
                        _item["text"].lower()) or re.match(
                        r"^(\S+)\s+is\s+my\s+(?:friend|sister|"
                        r"brother)$", _item["text"].lower())
                    if _old194 and _old194.group(1) == \
                            _rel194.group(1):
                        _delete_old(_kind, _item)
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
                     r"sheher|shahar|city|"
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
                        _delete_old(_kind, _item)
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
                        _delete_old(_kind, _item)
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
                    # A self correction never deletes a
                    # named other person's same-attribute
                    # fact (crazy176).
                    _own176 = re.match(
                        r"^(\w+)\s+(?:ka|ki|ke|cha|chi|che)"
                        r"\s+", item["text"].lower())
                    if _own176 and _own176.group(1) not in (
                            "mera", "meri", "mere", "my",
                            "maza", "mazi", "majha", "majhi",
                            "behen", "bahin", "bhai", "bhau",
                            "papa", "maa", "aai", "dost",
                            "mitra", "exam", "rule") and \
                            re.match(
                                r"^(?:mera|meri|mere|my|maza|"
                                r"mazi|majha|majhi)\b",
                                text.lower()):
                        continue
                    # Scoped corrections (crazy194): a
                    # condition correction replaces the
                    # same owner's prior condition, an
                    # other-pref correction replaces that
                    # person's prior preferences, and a
                    # multi-token subject ("Priya sheher")
                    # must match every token -- any-token
                    # matching deleted the person's other
                    # facts sharing just the name.
                    _drop194 = False
                    if correction_of == "health":
                        _self194 = ("mujhe", "mala", "i")
                        _condset248 = {
                            "diabetes", "asthma", "thyroid",
                            "cancer", "hypertension", "bp",
                            "depression", "sugar", "dama"}
                        _newtoks248 = set(re.findall(
                            r"[^\W_]+", text.lower(),
                            re.UNICODE))
                        _oldtoks248 = set(re.findall(
                            r"[^\W_]+",
                            item["text"].lower(),
                            re.UNICODE))
                        _newcond248 = _newtoks248 & _condset248
                        _oldcond248 = _oldtoks248 & _condset248
                        # Exact condition scope (crazy248):
                        # negating diabetes keeps a sibling
                        # asthma fact; only the same
                        # condition (or a generic bimari
                        # statement) is replaced.  Allergy
                        # scope is the allergen object.
                        if _newcond248 and _newtoks248 & {
                                "nahi", "nahin", "not"}:
                            _same248 = bool(
                                _newcond248 & _oldcond248) \
                                or "bimari" in _oldtoks248
                        elif _newcond248:
                            # Positive correction-headed
                            # condition ("nahi mujhe
                            # thyroid hai") replaces the
                            # prior condition wholesale.
                            _same248 = True
                        elif "allergy" in _newtoks248 or \
                                "allergic" in _newtoks248:
                            _allergen248 = _newtoks248 - {
                                "mujhe", "mala", "se",
                                "allergy", "allergic",
                                "nahi", "hai", "ahe", "ab",
                                "i", "am", "to"}
                            _same248 = bool(
                                _allergen248 & _oldtoks248) \
                                and ("allergy" in _oldtoks248
                                     or "allergic"
                                     in _oldtoks248)
                        else:
                            _same248 = True
                        _drop194 = _same248 and bool(re.search(
                            r"\b(?:diabetes|asthma|thyroid|"
                            r"cancer|hypertension|bp|migraine|acidity|"
                            r"depression|sugar|dama|bimari)\b|"
                            r"allergy|allergic|मधुमेह|ऍलर्जी",
                            item["text"].lower())) and (
                            item["text"].lower().split()[0]
                            in _self194) == (
                            text.lower().split()[0]
                            in _self194)
                    elif correction_of.startswith(
                            "other_pref:"):
                        _op194 = _other_pref_parse(
                            item["text"])
                        _drop194 = bool(_op194) and \
                            _op194[0] == correction_of[11:]
                    elif len(_corr_toks) > 1:
                        _drop194 = all(
                            _corr_syn.get(_t, {_t})
                            & _item_toks
                            for _t in _corr_toks)
                    if (_drop194 or (
                            correction_of not in ("health",)
                            and not correction_of.startswith(
                                "other_pref:")
                            and len(_corr_toks) <= 1 and (
                                correction_of.lower() in
                                item["text"].lower() or (
                                    _corr_want & _item_toks
                                    and item["text"].lower()
                                    != text.lower())))) and \
                            item["text"].lower() != \
                            text.lower():
                        if self.panel.memory.delete(
                                kind, item["id"]) is not True:
                            _delete_failures += 1
                            self.last_memory_error = (
                                "memory delete missed "
                                f"listed id for {kind}")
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
        if _delete_failures:
            # New fact stored (or already present) but an old
            # row the lane meant to replace is still there:
            # never claim the correction/retraction landed.
            return self._out(
                "memory_remember",
                f"Naya yaad rakh liya, lekin purana hatana "
                f"fail hua ({_delete_failures} item abhi bhi "
                f"memory mein hai); dono reh sakte hain: "
                f"{text}",
                status="partial", id=ref,
                duplicate=ref is None, brain=brain,
                delete_failed=_delete_failures)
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
        # Pronoun ask (crazy232): unique antecedent answers,
        # ambiguous clarifies naming only the candidates,
        # none stays unknown -- never a guessed person.
        _pattr = parsed.slots.get("pronoun_attr")
        if _pattr:
            _cands = self._pronoun_candidates(_pattr)
            _pgender = parsed.slots.get("pronoun_gender")
            if _pgender:
                # Gendered pronoun (crazy266/287): bind by
                # explicit relation facts only (Priya meri
                # behen hai / Rahul majha bhau ahe).  An
                # explicit same-gender antecedent restricts
                # candidates to that person even when they
                # carry no such fact -- another person's
                # fact is never lent across.  An explicit
                # opposite-gender person is excluded.  With
                # no explicit relation at all, a unique
                # candidate still binds (crazy248).
                _fem = {
                    "behen", "bahin", "sister", "maa", "aai",
                    "mummy", "mom", "mother", "beti",
                    "daughter", "mulgi", "patni", "wife",
                    "bayko", "bua", "mausi", "mavshi",
                    "atya", "mami", "dadi", "nani", "aaji",
                    "girlfriend", "bhabhi", "vahini",
                    "kaki", "nanand", "saas", "sasu"}
                _masc = {
                    "bhai", "bhau", "brother", "papa",
                    "baba", "vadil", "dad", "father",
                    "beta", "son", "mulga", "pati",
                    "husband", "navra", "chacha", "mama",
                    "kaka", "dada", "nana", "aajoba",
                    "boyfriend", "jija", "jeeja",
                    "mehuna", "sasur", "devar"}
                _want_rel = _fem if _pgender == "f" else _masc
                _opp_rel = _masc if _pgender == "f" else _fem
                _same, _opp = set(), set()
                for _kind in ("fact", "preference"):
                    for _item in self.panel.memory.list_items(
                            _kind, limit=10000):
                        _low = _item["text"].lower()
                        _m = re.match(
                            r"^(\w+)\s+(?:mera|meri|mere|"
                            r"majha|majhi|majhe|maza|mazi)\s+"
                            r"(\w+)\s+"
                            r"(?:hai|hain|ahe|ahet|aahet)$",
                            _low) or re.match(
                            r"^(?:mera|meri|mere|majha|"
                            r"majhi|majhe|maza|mazi)\s+"
                            r"(\w+)\s+(\w+)\s+"
                            r"(?:hai|hain|ahe|ahet|aahet)$",
                            _low)
                        if not _m:
                            continue
                        for _relset, _bucket in (
                                (_want_rel, _same),
                                (_opp_rel, _opp)):
                            if _m.group(2) in _relset:
                                _bucket.add(_m.group(1))
                            elif _m.group(1) in _relset:
                                _bucket.add(_m.group(2))
                if _same:
                    _cands = {p: _cands[p] for p in _same
                              if p in _cands}
                elif _opp:
                    _cands = {p: v for p, v in
                              _cands.items()
                              if p not in _opp}
            if len(_cands) == 1:
                _facts = next(iter(_cands.values()))
                return self._out(
                    "memory_ask",
                    "Yaad hai: " + "; ".join(_facts[:3]),
                    results=[])
            if len(_cands) > 1:
                return self._out(
                    "memory_ask",
                    "Kiski baat kar rahe ho -- "
                    + " ya ".join(
                        n.title() for n in _cands)
                    + "? Naam bata do.",
                    status="clarify", results=[])
            return self._out(
                "memory_ask",
                "Kiski baat kar rahe ho? Naam bata do, phir "
                "unki baat unke naam se yaad rakh lunga.",
                status="clarify", results=[])
        # Owner/relation attribute asks (crazy248): the
        # owner's city answers only from owner facts
        # (residence/ghar forms included), a relation's
        # attribute only from that relation's fact, and a
        # chained relation only from the chain fact --
        # never lent across people.
        _oattr248 = parsed.slots.get("owner_attr")
        _rattr248 = parsed.slots.get("relation_attr_ask")
        _chain248 = parsed.slots.get("relation_chain_ask")
        if _oattr248 or _rattr248 or _chain248:
            _syn248 = {
                "sheher": {"sheher", "shahar", "city"},
                "shahar": {"sheher", "shahar", "city"},
                "city": {"sheher", "shahar", "city"},
                "naam": {"naam", "naav", "name"},
                "naav": {"naam", "naav", "name"},
                "gaon": {"gaon", "gaav", "village"},
                "gaav": {"gaon", "gaav", "village"},
                "papa": {"papa", "baba", "vadil", "father",
                         "dad"},
                "baba": {"papa", "baba", "vadil", "father",
                         "dad"},
                "vadil": {"papa", "baba", "vadil",
                          "father", "dad"},
                "father": {"papa", "baba", "vadil",
                           "father", "dad"},
                "dad": {"papa", "baba", "vadil", "father",
                        "dad"},
                "maa": {"maa", "aai", "mummy", "mom",
                        "mother"},
                "aai": {"maa", "aai", "mummy", "mom",
                        "mother"},
                "mummy": {"maa", "aai", "mummy", "mom",
                          "mother"},
                "mother": {"maa", "aai", "mummy", "mom",
                           "mother"},
                "mom": {"maa", "aai", "mummy", "mom",
                        "mother"},
                "behen": {"behen", "bahin", "sister"},
                "bahin": {"behen", "bahin", "sister"},
                "sister": {"behen", "bahin", "sister"},
                "bhai": {"bhai", "bhau", "brother"},
                "bhau": {"bhai", "bhau", "brother"},
                "brother": {"bhai", "bhau", "brother"},
                "dost": {"dost", "mitra", "friend"},
                "mitra": {"dost", "mitra", "friend"}}
            _hits248 = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _low248 = _item["text"].lower()
                    _toks248 = set(re.findall(
                        r"[^\W_]+", _low248, re.UNICODE))
                    if _oattr248:
                        _relwords248 = {
                            "papa", "baba", "vadil", "maa",
                            "aai", "mummy", "behen", "bahin",
                            "bhai", "bhau", "dost", "mitra",
                            "chacha", "mama", "kaka",
                            # EN/wider relations (crazy266):
                            # "my sister city is Nagpur"
                            # answered the owner's city.
                            "sister", "brother", "mother",
                            "father", "mom", "dad", "friend",
                            "uncle", "aunt", "aunty",
                            "cousin", "wife", "husband",
                            "mami", "kaki", "chachi", "bua",
                            "mausi", "mavshi", "atya", "dada",
                            "dadi", "nana", "nani", "aaji",
                            "aajoba", "patni", "pati",
                            "bayko", "navra", "beta", "beti",
                            "son", "daughter"}
                        _words248 = _low248.split()
                        _owner248 = bool(re.match(
                            r"^(?:(?:aaj|kal|parso|today|"
                            r"tomorrow|mudat|agle\s+\w+|"
                            r"is\s+\w+)\s*"
                            r"(?:\([^)]*\)\s*)?"
                            r"(?:tak\s+|se\s+)?)?"
                            r"(?:mera|meri|majha|majhi|"
                            r"maza|mazi|my)\b", _low248)) \
                            and not (
                                len(_words248) > 1
                                and _words248[1]
                                in _relwords248)
                        _reside248 = bool(re.match(
                            r"^(?:main|mi)\s+.+\s+"
                            r"(?:me|mein|madhe)\s+"
                            r"(?:rehta|rehti|rahto|rahte)\b",
                            _low248)) or bool(re.match(
                                r"^i\s+live\s+in\b", _low248))
                        _ghar248 = bool(re.match(
                            r"^(?:mera|majha|my)\s+ghar\b",
                            _low248))
                        if (_owner248 and (
                                _syn248["sheher"]
                                & _toks248)) or _reside248 \
                                or _ghar248:
                            # Anchored temporal fact is
                            # current only on its date
                            # (crazy248): "aaj (25 Dec)
                            # mera sheher Pune hai" must
                            # not answer as standing
                            # after that date.
                            _dm248 = re.search(
                                r"\((\d{2} [A-Z][a-z]{2} "
                                r"\d{4})\)", _item["text"])
                            if _dm248:
                                try:
                                    _d248 = datetime.strptime(
                                        _dm248.group(1),
                                        "%d %b %Y").date()
                                except ValueError:
                                    _d248 = None
                                _today248 = datetime.fromtimestamp(
                                    self.clock(),
                                    self._tz()).date()
                                if _d248 is not None and \
                                        _d248 != _today248 \
                                        and not re.search(
                                            r"\)\s+(?:tak|se)\b",
                                            _low248):
                                    continue
                                if _d248 is not None and \
                                        _d248 < _today248 and \
                                        re.search(
                                            r"\)\s+tak\b",
                                            _low248):
                                    continue
                                if _d248 is not None and \
                                        _d248 > _today248 and \
                                        re.search(
                                            r"\)\s+se\b",
                                            _low248):
                                    continue
                            _hits248.append(_item["text"])
                    elif _rattr248:
                        _who248, _what248 = _rattr248
                        # Glued possessive (crazy266):
                        # mamacha/atyache carries the
                        # relation plus cha/che in one
                        # token, never a different person.
                        def _tok248(want248, toks248):
                            syn248 = _syn248.get(
                                want248, {want248})
                            if syn248 & toks248:
                                return True
                            return any(
                                t[:len(s)] == s and
                                t[len(s):] in (
                                    "cha", "chi", "che",
                                    "ka", "ki", "ke")
                                for t in toks248
                                for s in syn248 if len(s) >= 3)
                        # Relation-name fact without the
                        # naam word ("majhe vadil Ramesh
                        # ahet" / "Ramesh majhe vadil
                        # ahet") answers a naam/who ask
                        # for that relation only.
                        _name_shape248 = _what248 in (
                            "naam", "naav", "name") and bool(
                            re.match(
                                r"^(?:mera|meri|mere|majha|"
                                r"majhi|majhe|majhya|maza|"
                                r"mazi|my)\s+\S+\s+\S+"
                                r"(?:\s+\S+)?\s+"
                                r"(?:hai|hain|ahe|ahet|"
                                r"aahet)$", _low248)
                            or re.match(
                                r"^\S+(?:\s+\S+)?\s+"
                                r"(?:mera|meri|mere|majha|"
                                r"majhi|majhe|majhya|maza|"
                                r"mazi|my)\s+\S+\s+"
                                r"(?:hai|hain|ahe|ahet|"
                                r"aahet)$", _low248))
                        if _tok248(_who248, _toks248) and (
                                _tok248(_what248, _toks248)
                                or _name_shape248):
                            _hits248.append(_item["text"])
                        elif _what248 in (
                                "naam", "naav", "name") and \
                                _tok248(_who248, _toks248) and \
                                re.match(
                                    # Who-the-relation-is ask:
                                    # the relation fact itself
                                    # carries the name ("Vijay
                                    # majhe vadil ahet" / "majhi
                                    # aai Sunita ahe"); requiring
                                    # a literal naam token
                                    # missed it.  Owner-scoped
                                    # shapes only, never a chain
                                    # about someone else.
                                    r"^(?:\S+(?:\s+\S+)?\s+"
                                    r"(?:mera|meri|mere|majha|"
                                    r"majhi|majhe|majhya|maza|"
                                    r"mazi)\s+\w+\s+"
                                    r"(?:hai|hain|ahe|ahet|"
                                    r"aahet)"
                                    r"|(?:mera|meri|mere|majha|"
                                    r"majhi|majhe|majhya|maza|"
                                    r"mazi)\s+\w+\s+\S+"
                                    r"(?:\s+\S+)?\s+"
                                    r"(?:hai|hain|ahe|ahet|"
                                    r"aahet))$",
                                    _low248):
                            _hits248.append(_item["text"])
                    else:
                        if all(t in _toks248
                               for t in _chain248):
                            _hits248.append(_item["text"])
            if _hits248:
                return self._out(
                    "memory_ask",
                    "Yaad hai: " + "; ".join(_hits248[:3]),
                    results=[])
            return self._out(
                "memory_ask",
                "Iske baare mein kuch yaad nahi hai. "
                "Bata do, yaad rakh lunga.", results=[])
        # Yes/no health and language-ability checks
        # (crazy232): haan only on a stored matching fact,
        # nahi with the stored other value, honest unknown
        # when nothing is stored for that person.
        _hcheck = parsed.slots.get("health_check")
        _lcheck = parsed.slots.get("language_check")
        if _hcheck or _lcheck:
            if _hcheck:
                _owner, _want = _hcheck
            else:
                _owner, _want = "self", _lcheck
            _mine, _hit = [], None
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _low = _item["text"].lower()
                    if _lcheck:
                        if not re.search(
                                r"\b(?:aati\s+hai|yete)\b",
                                _low):
                            continue
                    else:
                        if not re.search(
                                r"\b(?:diabetes|asthma|"
                                r"thyroid|cancer|"
                                r"hypertension|bp|depression|migraine|acidity|"
                                r"sugar|bimari)\b|allergy|"
                                r"allergic", _low):
                            continue
                        if _owner == "self":
                            if not re.match(
                                    r"^(?:mujhe|mala|i\s+have|"
                                    r"i\s+am\s+allergic)\b",
                                    _low):
                                continue
                        elif not _low.startswith(
                                _owner.lower() + " "):
                            continue
                    _mine.append(_item["text"])
                    if _want in set(re.findall(
                            r"[^\W_]+", _low, re.UNICODE)) \
                            and not re.search(
                                # Negation may carry an
                                # intensifier: "diabetes
                                # bilkul nahi hai" (crazy248)
                                # is a no, never a haan.
                                r"\b" + re.escape(_want)
                                + r"(?:\s+\w+){0,2}?\s+"
                                r"(?:nahi|nahin|not)\b", _low):
                        _hit = _item["text"]
            if _hit:
                return self._out(
                    "memory_ask", "Haan, yaad hai: " + _hit,
                    results=[])
            if _mine:
                return self._out(
                    "memory_ask",
                    "Nahi, yaad hai: " + _mine[0],
                    results=[])
            return self._out(
                "memory_ask",
                "Iske baare mein kuch yaad nahi hai, isliye "
                "pata nahi. Bata do, yaad rakh lunga.",
                results=[])
        # Relation ask scoping (crazy232): "meri behen kaun
        # hai" answered "Priya Rahul ki behen hai" -- a
        # relation chain about someone else is never the
        # owner's relation, and vice versa.
        _rel_ask = re.match(
            r"^(mera|meri|mere|majha|majhi|majhe|majhya|"
            r"maza|mazi)\s+(\w+)\s+"
            r"(?:kaun|kon)\s+(?:hai|hain|ahe|ahet|aahet)\??$",
            str(original or "").lower().strip()) or re.match(
            r"^(\w+)\s+(?:ki|ka|ke|chi|cha|che)\s+(\w+)\s+"
            r"(?:kaun|kon)\s+(?:hai|hain|ahe|ahet|aahet)\??$",
            str(original or "").lower().strip())
        if _rel_ask and _rel_ask.group(2) in _REL_NORM:
            _who, _rel = _rel_ask.group(1), _rel_ask.group(2)
            _rel_syn = {k for k, v in _REL_NORM.items()
                        if v == _REL_NORM[_rel]} | {_rel}
            _rhits = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _low = _item["text"].lower()
                    if _who in ("mera", "meri", "mere",
                                "majha", "majhi", "majhe",
                                "majhya", "maza", "mazi"):
                        _m = re.match(
                            r"^\S+(?:\s+\S+)?\s+(?:mera|meri|"
                            r"mere|majha|majhi|majhe|majhya|maza|mazi)\s+"
                            r"(\w+)\s+(?:hai|hain|ahe|ahet|aahet)$",
                            _low) or \
                            re.match(
                                r"^(?:mera|meri|mere|majha|"
                                r"majhi)\s+(\w+)\s+ka\s+naam\s+",
                                _low) or \
                            re.match(
                                # Possessive-first relation
                                # fact (crazy248): "meri
                                # behen Priya hai" / "maza
                                # kaka Suresh ahe" never
                                # answered the relation ask.
                                r"^(?:mera|meri|mere|majha|"
                                r"majhi|majhe|majhya|maza|mazi)\s+(\w+)\s+"
                                r"\S+(?:\s+\S+)?\s+"
                                r"(?:hai|hain|ahe|ahet|aahet)$",
                                _low) or \
                            re.match(
                                # Relation-name fact answers
                                # who the relation is:
                                # "maza baba cha naav Dilip
                                # ahe" / "meri mummy ka naam
                                # Kanchan hai".
                                r"^(?:majhya|majhe|maza|mazi|"
                                r"mere|meri|mera|majha|"
                                r"majhi)\s+(\w+)\s+"
                                r"(?:cha|chi|che|ka|ki|ke)\s+"
                                r"(?:naav|naam|name)\s+\S+"
                                r"(?:\s+\S+)?\s+(?:hai|ahe)$",
                                _low)
                    else:
                        _who_syn248 = "|".join(
                            re.escape(k) for k, v in
                            _REL_NORM.items()
                            if v == _REL_NORM.get(_who)) \
                            or re.escape(_who)
                        _m = re.match(
                            # Inverse relation (crazy287):
                            # "main Priya ka bhai hun"
                            # answers Priya-ka-bhai, never
                            # the owner's bhai.
                            r"^(?:main|mi)\s+(?:"
                            + _who_syn248
                            + r")\s+(?:ki|ka|ke|chi|cha|che)\s+"
                            r"(\w+)\s+(?:hun|hoon|ahe)$",
                            _low) or re.match(
                            r"^\S+\s+(?:"
                            + _who_syn248
                            + r")\s+(?:ki|ka|ke|chi|cha|che)\s+"
                            r"(\w+)\s+(?:hai|ahe)$", _low) or \
                            re.match(
                                # Chain fact (crazy248):
                                # "aai cha bhau Vikram ahe"
                                # answers aai-cha-bhau, never
                                # the owner's bhau.
                                r"^(?:" + _who_syn248 + r")\s+"
                                r"(?:ki|ka|ke|chi|cha|che)\s+"
                                r"(\w+)\s+\S+(?:\s+\S+)?\s+"
                                r"(?:hai|ahe)$", _low)
                    if _m and _m.group(1) in _rel_syn:
                        _rhits.append(_item["text"])
            if _rhits:
                return self._out(
                    "memory_ask",
                    "Yaad hai: " + "; ".join(_rhits[:3]),
                    results=[])
            return self._out(
                "memory_ask",
                "Iske baare mein kuch yaad nahi hai. "
                "Bata do, yaad rakh lunga.", results=[])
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
            _syn131 = {"city": ("city", "sheher", "shahar"),
                       "sheher": ("city", "sheher", "shahar"),
                       "shahar": ("city", "sheher", "shahar"),
                       "janamdin": ("janamdin", "birthday"),
                       "birthday": ("janamdin", "birthday"),
                       "rang": ("rang", "colour", "color"),
                       "colour": ("rang", "colour", "color"),
                       "khana": ("khana", "food"),
                       "food": ("khana", "food")}
            _want131 = set()
            for _t in re.findall(r"[^\W_]+", _q131, re.UNICODE):
                _want131 |= set(_syn131.get(_t, (_t,)))
            _cands131 = []
            _exact131 = []
            _qtoks131 = [t for t in re.findall(
                r"[^\W_]+", _q131, re.UNICODE)
                if t not in ("ka", "ki", "ke", "s")]
            # Rule provenance (crazy337): "ye rule kisne
            # banaya" names the rule itself, so rule facts
            # are candidates; bare provenance still skips
            # them and cites the plain fact.
            _wantrule131 = bool(
                set(_qtoks131) & {"rule", "niyam"})
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if _item["text"].lower().startswith("rule:") and \
                            not _wantrule131:
                        continue
                    _toks131 = set(re.findall(
                        r"[^\W_]+", _item["text"].lower(),
                        re.UNICODE))
                    # Other-person provenance (crazy194):
                    # "Priya sheher" cites Priya's city
                    # fact, never any fact sharing one token.
                    if _qtoks131 and all(
                            set(_syn131.get(_t, (_t,)))
                            & _toks131 for _t in _qtoks131):
                        _exact131.append(_item["text"])
                    if not _want131 or _want131 & _toks131:
                        _cands131.append(_item["text"])
            if _exact131:
                _cands131 = _exact131
            elif len(_qtoks131) > 1:
                # Unstored value beside a known attribute
                # (crazy319: "kisne bataya mera sheher
                # Paris hai" when Pune is stored): cite
                # the stored attribute fact honestly,
                # never claim the unstored value was told.
                # Only the trailing value token may drop;
                # owner/attribute tokens must all match.
                _cands131 = []
                for _kind in ("fact", "preference"):
                    for _item in self.panel.memory.list_items(
                            _kind, limit=10000):
                        if _item["text"].lower().startswith(
                                "rule:"):
                            continue
                        _toks131 = set(re.findall(
                            r"[^\W_]+",
                            _item["text"].lower(),
                            re.UNICODE))
                        if all(
                                set(_syn131.get(_t, (_t,)))
                                & _toks131
                                for _t in _qtoks131[:-1]):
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
        # Health recall (crazy194): answer only the asked
        # person's stored condition/allergy facts; the
        # owner's condition is never lent to another person
        # or the reverse, unknown stays unknown.
        if parsed.slots.get("health_owner"):
            _howner = parsed.slots["health_owner"].lower()
            _hkind = parsed.slots.get("health_kind", "bimari")
            _hhits = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _hlow = _item["text"].lower()
                    _is_allergy = bool(re.search(
                        r"allergy|allergic|ऍलर्जी|एलर्जी",
                        _hlow))
                    _is_cond = bool(re.search(
                        r"\b(?:diabetes|asthma|thyroid|"
                        r"cancer|hypertension|migraine|acidity|blood\s+"
                        r"pressure|bp|depression|sugar|"
                        # dama is asthma in roman Marathi
                        # (crazy287): the positive sibling
                        # was invisible to the bimari ask.
                        r"dama|bimari)\b|मधुमेह|दमा",
                        _hlow))
                    if _hkind == "allergy" and not _is_allergy:
                        continue
                    if _hkind != "allergy" and not (
                            _is_cond or _is_allergy):
                        continue
                    if _howner == "self":
                        if not re.match(
                                r"^(?:mujhe|mala|i\s+have|i\s+am"
                                r"\s+allergic)\b", _hlow):
                            continue
                    elif not _hlow.startswith(_howner + " "):
                        continue
                    _hhits.append(_item["text"])
            if _hhits:
                # Positive conditions answer the bimari/
                # allergy ask; negated siblings stay scoped
                # to their yes/no ask (crazy287: cured dama
                # named itself as a current condition).
                # Only-negated recall says so generically.
                # Polarity is per clause: a compound fact
                # ("peanut se allergy nahi, dust se allergy
                # hai") keeps its positive clause.
                _hpos = []
                for _h in _hhits:
                    for _clause in re.split(r"[,;]", _h):
                        _clause = _clause.strip()
                        if _clause and not re.search(
                                r"\b(?:nahi|nahin|not|"
                                r"never)\b",
                                _clause.lower()):
                            _hpos.append(_clause)
                if _hpos:
                    return self._out(
                        "memory_ask",
                        "Yaad hai: " + "; ".join(_hpos[:3]),
                        results=[])
                _hwho = ("mujhe" if _howner == "self"
                         else f"{_howner.title()} ko")
                _hwhat = ("koi allergy" if _hkind == "allergy"
                          else "koi bimari")
                return self._out(
                    "memory_ask",
                    f"Yaad hai: {_hwho} {_hwhat} nahi hai",
                    results=[])
            return self._out(
                "memory_ask",
                "Iske baare mein kuch yaad nahi hai. "
                "Bata do, yaad rakh lunga.", results=[])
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
        # Language-ability recall (crazy152): answer from
        # the stored aati-hai/yete fact only; unknown stays
        # unknown, never a guessed language list.
        if parsed.slots.get("language_ask"):
            _lang_hits = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    if re.search(
                            r"\b(?:aati\s+hai|yete|bolni\s+"
                            r"aati)\b", _item["text"].lower()):
                        _lang_hits.append(_item["text"])
            if _lang_hits:
                return self._out(
                    "memory_ask",
                    "Yaad hai: " + "; ".join(_lang_hits[:3]),
                    results=[])
            return self._out(
                "memory_ask",
                "Kaunsi bhasha aati hai, ye yaad nahi hai. "
                "Bata do, yaad rakh lunga.", results=[])
        # Value-confirmation ask (crazy152): haan only when
        # the stored subject fact carries that value, nahi
        # with the stored value when it carries another,
        # honest unknown when nothing is stored.
        _vc = parsed.slots.get("value_check")
        if _vc:
            _subj_vc, _val_vc = _vc
            _syn_vc = {"sheher": {"sheher", "shahar", "city"},
                       "city": {"sheher", "shahar", "city"},
                       "shahar": {"sheher", "shahar", "city"}}
            _want_vc = _syn_vc.get(_subj_vc.lower(),
                                   {_subj_vc.lower()})
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _toks_vc = set(re.findall(
                        r"[^\W_]+", _item["text"].lower(),
                        re.UNICODE))
                    if not (_want_vc & _toks_vc):
                        continue
                    if _val_vc.lower() in _toks_vc:
                        return self._out(
                            "memory_ask",
                            "Haan, yaad hai: "
                            + _item["text"], results=[])
                    return self._out(
                        "memory_ask",
                        "Nahi, yaad hai: " + _item["text"],
                        results=[])
            return self._out(
                "memory_ask",
                f"'{_subj_vc}' ke baare mein kuch yaad nahi "
                "hai. Bata do, yaad rakh lunga.", results=[])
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
                    r"^(?:sirf\s+|only\s+(?:for\s+)?)?"
                    r"(?:aaj|kal|parso|today|tomorrow|"
                    r"is\s+hafte|is\s+mahine|agle\s+hafte|"
                    r"agle\s+mahine|agle\s+saal|this\s+week|"
                    r"next\s+week|next\s+month|next\s+year|"
                    r"mudat)\b",
                    _item["text"].lower())
                if _scoped:
                    _low_item = _item["text"].lower()
                    _dm = re.search(
                        r"\((week of )?(\d{2} [A-Z][a-z]{2} "
                        r"\d{4})\)", _item["text"])
                    _mm = re.search(
                        r"\(mahina: ([A-Z][a-z]{2} \d{4})\)",
                        _item["text"])
                    _d = _end = None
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
                    elif _mm:
                        try:
                            _d = datetime.strptime(
                                _mm.group(1), "%b %Y").date()
                            _end = (_d + timedelta(days=32)
                                    ).replace(day=1) \
                                - timedelta(days=1)
                        except ValueError:
                            _d = _end = None
                    if _d is not None and _end is not None:
                        # "kal se ..." is a start scope: not
                        # current before its date, standing
                        # from then on (crazy152).  Every
                        # other scope is a window: not yet
                        # current before it, expired after.
                        # Crazy232: parso/agle-mahine/agle-
                        # saal "se" scopes are the same start
                        # scope; parso-se expired the day
                        # after it began.
                        _start_scope = bool(re.match(
                            r"^(?:sirf\s+)?.{0,30}?"
                            r"\([^)]*\)\s+se\b", _low_item))
                        # Until scope (crazy176): "kal tak
                        # ..." / "mudat (date) tak ..." is
                        # current from now through its end
                        # date, not a future-only window.
                        _until_scope = bool(re.match(
                            r"^(?:sirf\s+)?(?:aaj|kal|parso|"
                            r"today|tomorrow|mudat|agle\s+"
                            r"hafte|is\s+hafte|agle\s+mahine|"
                            r"is\s+mahine|next\s+week|this\s+"
                            r"week|next\s+month)\s*"
                            r"\([^)]*\)\s+"
                            r"(?:(?:subah|raat|shaam|dopahar|"
                            r"morning|night|evening)\s+)?"
                            r"(?:tak|until|till)"
                            r"\b", _low_item))
                        if _d > _today and not _until_scope:
                            continue
                        if not _start_scope and _end < _today:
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
                "sheher": ("city", "shahar"),
                "city": ("sheher", "shahar"),
                "shahar": ("sheher", "city"),
                "janamdin": ("birthday",),
                "birthday": ("janamdin",),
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
                {"dost", "mitra", "friend"},
                # Crazy359 cross-language scope: kutte/
                # naam and avadta-rang-nila queries must
                # find the English-stored fact.
                {"dog", "kutta", "kutte", "kutra"},
                {"blue", "nila", "neela", "nile"},
                {"avadta", "avadte", "favourite",
                 "favorite"},
                {"cat", "billi", "manjar"})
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
                # Negated relation (crazy212): "Rahul mera
                # dost nahi hai" must not answer "mera dost
                # kaun hai" with Rahul; asking about Rahul
                # himself still cites the negation.
                _neg_rel212 = re.match(
                    r"^(\w+)\s+(?:mera|meri|majha|majhi|maza|"
                    r"mazi)\s+(dost|mitra|friend|bhai|bhau|"
                    r"brother|behen|bahin|sister|papa|maa|aai|"
                    r"mother|father)\s+nahi\b",
                    h["text"].lower())
                if _neg_rel212 and _neg_rel212.group(1) \
                        not in q_tokens and _equiv(
                            _neg_rel212.group(2)) & set(q_tokens):
                    return False
                # Relation-chain scoping (crazy46): dost ka
                # bhai never answers mera bhai, and vice versa.
                _hit_chain = _relation_chain(h["text"])
                if _q_chain and _hit_chain and \
                        _q_chain != _hit_chain:
                    return False
                text_low = h["text"].lower()
                # Hinglish possessive owner scope (crazy152):
                # "mere dost Aman ka sheher Paris hai" /
                # "Priya ka sheher Paris hai" answered the
                # owner's city ask; the named owner must be
                # in the query for the fact to answer it.
                _own = re.match(
                    r"^(?:mere|meri|mera|maza|mazi|majha|"
                    r"majhi)\s+(?:dost|mitra|friend)\s+(\w+)\s+"
                    r"(?:ka|ki|ke|cha|chi|che)\s+", text_low) \
                    or re.match(
                        r"^(\w+)\s+(?:ka|ki|ke|cha|chi|che)\s+",
                        text_low)
                if _own and _own.group(1).lower() not in (
                        "mera", "meri", "mere", "my", "maza",
                        "mazi", "majha", "majhi", "rule",
                        # Attribute/relation heads are not a
                        # named owner ("exam ka date ...",
                        # "behen ka naam ..." chain-scoped).
                        "exam", "birthday", "janamdin", "sheher",
                        "shahar", "city", "college", "school",
                        "naam", "name", "naav", "rang", "khana",
                        "favourite", "favorite", "pet", "dog",
                        "cat", "ghar", "gaon", "vishay",
                        "subject", "budget", "number", "date",
                        "tarikh", "pata", "address", "kaam",
                        "behen", "bahin", "bhai", "bhau", "papa",
                        "maa", "aai", "mom", "dad", "dost",
                        "mitra", "friend", "sister", "brother",
                        "mother", "father", "wife", "husband",
                        "beta", "beti", "son", "daughter",
                        "chacha", "mama", "mami", "bua", "mausi",
                        "kaka", "mavshi", "baba", "aaji",
                        "shopping", "list") and \
                        _own.group(1).lower() not in q_tokens:
                    return False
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
            if not texts and _q_equiv & {"sheher", "shahar",
                                         "city"}:
                # Residence statements answer the city ask
                # (crazy152): "main Thane me rehta hun" /
                # "mera ghar Thane me hai" share no city
                # token with the question.
                for _kind in ("fact", "preference"):
                    for _item in self.panel.memory.list_items(
                            _kind, limit=10000):
                        if re.match(
                                r"^(?:main|mein)\s+\S+\s+"
                                r"(?:me|mein)\s+(?:rehta|rehti)"
                                r"\s+(?:hun|hoon)$",
                                _item["text"].lower()) or \
                                re.match(
                                    r"^mera\s+ghar\s+\S+\s+"
                                    r"(?:me|mein)\s+hai$",
                                    _item["text"].lower()) or \
                                re.match(
                                    r"^i\s+live\s+in\s+\S+$",
                                    _item["text"].lower()):
                            texts.append(_item["text"])
                            break
                    if texts:
                        break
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
                # Owner recall answer: credentials still
                # mask, a remembered code word is the answer
                # the owner asked for (history/model lanes
                # redact it by default).
                _prefix + _redact_hits(
                    "; ".join(_labelled),
                    keep_code_word_values=True),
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
        # Forget-but-remember compound: "remember Y"
        # beside a forget is retention scope, handled
        # below where hits are known (matching hits are
        # excluded and named as kept); the bare scope is
        # never stored as a new junk fact.  A remember
        # half carrying a value arrives as replacement.
        # Pronoun forget (crazy232): bind to the unique
        # non-owner antecedent (then the normal confirm
        # flow names the exact fact); ambiguous/none
        # deletes nothing.
        _pfor = parsed.slots.get("pronoun_forget")
        if _pfor:
            _cands = self._pronoun_candidates(_pfor)
            if len(_cands) != 1:
                return self._out(
                    "memory_forget",
                    "Kiski baat kar rahe ho? Naam bata do, "
                    "kuch delete nahi kiya.",
                    status="clarify")
            query = f"{next(iter(_cands))} {_pfor}"
            parsed.slots["query"] = query
        # Owner-scoped forget-all (crazy232): every owner
        # fact/rule, never a named other person's scoped
        # fact ("Priya ka sheher" survives), confirm-gated
        # through the normal flow below.
        if parsed.slots.get("owner_forget"):
            _owner_hits = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    _low = _item["text"].lower()
                    if re.match(
                            r"^\w+\s+(?:ka|ki|ke|ko|la|cha|"
                            r"chi|che)\b", _low) and not \
                            re.match(
                                r"^(?:mera|meri|mere|my|maza|"
                                r"majha|majhi|rule)\b", _low):
                        continue
                    if _low.startswith("rule:") or re.search(
                            r"\b(?:mera|meri|mere|my|mujhe|"
                            r"mala|main|maza|majha|majhi)\b",
                            _low):
                        _owner_hits.append(
                            {**_item, "kind": _kind})
            if not _owner_hits:
                return self._out(
                    "memory_forget",
                    "Tumhare baare me kuch yaad nahi hai, "
                    "kuch delete nahi kiya.", status="idle")
            _summary = (
                f"forget {len(_owner_hits)} item(s) about "
                "you: " + "; ".join(
                    h["text"][:60]
                    for h in _owner_hits[:3]) + "?")

            def _owner_action(hits=_owner_hits):
                _deleted = 0
                _failed = 0
                for _hit in hits:
                    if self.panel.memory.delete(
                            _hit["kind"], _hit["id"]):
                        _deleted += 1
                    else:
                        _failed += 1
                for _hit in hits:
                    _brain = self.panel.memory_brain.forget(
                        contains=_hit["text"])
                    _deleted += _brain.get("deleted", 0)
                if _failed:
                    return self._out(
                        "memory_forget",
                        f"Forget pura nahi hua: {_failed} "
                        f"item abhi bhi memory mein hai; "
                        f"{_deleted} item(s) deleted.",
                        status="partial", deleted=_deleted,
                        delete_failed=_failed)
                return self._out(
                    "memory_forget",
                    f"Forgotten. {_deleted} item(s) deleted "
                    "and tombstoned.", deleted=_deleted)
            return self._confirm(
                session, parsed, _summary, _owner_action)
        # Except-scope forget (crazy248): everything but
        # the named fact, confirm-gated naming the exact
        # set; the excepted fact is never in the hits.
        _except248 = parsed.slots.get("forget_except")
        if _except248:
            # Except scope names an attribute/object, not
            # its possessive spelling (crazy266): "except
            # my city" keeps "mera sheher Pune hai".
            _exnorm248 = {
                "city": "sheher", "shahar": "sheher",
                "colour": "rang", "color": "rang",
                "name": "naam", "naav": "naam",
                "village": "gaon", "gaav": "gaon",
                # Relation synonyms are one except scope
                # (crazy355): "except my sister" keeps
                # "Priya meri behen hai", "bahin sodun"
                # keeps it too, never deletes the kept
                # relation for its spelling.
                "sister": "behen", "bahin": "behen",
                "brother": "bhai", "bhau": "bhai",
                "mother": "maa", "aai": "maa",
                "mom": "maa", "father": "papa",
                "vadil": "papa", "dad": "papa",
                "friend": "dost", "mitra": "dost",
                "maitrin": "dost"}
            # Except scope may name two facts joined by
            # ani/aur/and (crazy287: "sheher ani coffee
            # sodun..."): each alternative keeps its own
            # fact, the joined token set keeps neither.
            _exalts248 = []
            for _alt248 in re.split(
                    r"\s*(?:,|\bani\b|\baur\b|\band\b)\s*",
                    str(_except248).lower()):
                _altoks248 = {
                    _exnorm248.get(t, t)
                    for t in re.findall(
                        r"[^\W_]+", _alt248, re.UNICODE)
                    if t not in ("my", "mera", "meri",
                                 "mere", "majha", "majhi",
                                 "maza", "mazi", "the")}
                if _altoks248:
                    _exalts248.append(_altoks248)
            _ehits248 = []
            for _kind in ("fact", "preference"):
                for _item in self.panel.memory.list_items(
                        _kind, limit=10000):
                    # Item tokens canonicalise the same
                    # way (crazy337): a fact stored as
                    # "majha shahar Pune ahe" is kept by
                    # excepting "sheher", not deleted for
                    # its spelling.
                    _toks248 = {
                        _exnorm248.get(t, t)
                        for t in re.findall(
                            r"[^\W_]+",
                            _item["text"].lower(),
                            re.UNICODE)}
                    if any(_a248 <= _toks248
                           for _a248 in _exalts248):
                        continue
                    _ehits248.append({**_item, "kind": _kind})
            if not _ehits248:
                return self._out(
                    "memory_forget",
                    "Uske alawa kuch yaad nahi hai, kuch "
                    "delete nahi kiya.", status="idle")
            _esummary248 = (
                f"forget {len(_ehits248)} item(s), "
                f"{_except248} ke alawa: " + "; ".join(
                    h["text"][:60]
                    for h in _ehits248[:3]) + "?")

            def _except_action(hits=_ehits248):
                _deleted = 0
                _failed = 0
                for _hit in hits:
                    if self.panel.memory.delete(
                            _hit["kind"], _hit["id"]):
                        _deleted += 1
                    else:
                        _failed += 1
                for _hit in hits:
                    _brain = self.panel.memory_brain.forget(
                        contains=_hit["text"])
                    _deleted += _brain.get("deleted", 0)
                if _failed:
                    return self._out(
                        "memory_forget",
                        f"Forget pura nahi hua: {_failed} "
                        f"item abhi bhi memory mein hai; "
                        f"{_deleted} item(s) deleted.",
                        status="partial", deleted=_deleted,
                        delete_failed=_failed)
                return self._out(
                    "memory_forget",
                    f"Forgotten. {_deleted} item(s) deleted "
                    "and tombstoned.", deleted=_deleted)
            return self._confirm(
                session, parsed, _esummary248,
                _except_action)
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
                    if self.panel.memory.delete(
                            _kind, _entry["id"]) is not True:
                        # Old list row still there: adding the
                        # shortened list beside it would keep
                        # the removed item recallable.
                        return self._out(
                            "memory_forget",
                            f"Shopping list se {_item} hatana "
                            f"fail hua; purani list abhi bhi "
                            f"memory mein hai, dobara try karo.",
                            status="error", delete_failed=1)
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
            f"{query} {original or ''}".lower())) or bool(
            re.fullmatch(
                r"(?:my\s+|mera\s+|meri\s+|mere\s+)?"
                r"(?:preferences?|pasand|rules?)",
                query.strip().lower()))
        _qtokens = [t.lower() for t in re.findall(
            r"[^\W_]+", query, re.UNICODE)
            if len(t) > 2 and t.lower() not in (
                "my","mera","meri","mere","maza","mazi",
                "majha","majhi","the","about","wala","wali",
                "wale","baat","cheez","thing","stuff",
                "everything","all","sab","sabhi","saara",
                "saari","kuch","baare","mein","ke","ki","ka",
                # Only/except markers scope the forget,
                # they are not content (crazy248).
                "sirf","fakt","only","bas","alawa","shivay")]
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
            {"dost", "mitra", "friend"},
            {"dog", "kutta", "kutte", "kutra"},
            {"blue", "nila", "neela", "nile"},
            {"avadta", "avadte", "favourite", "favorite"},
            {"cat", "billi", "manjar"})

        def _equiv(tok):
            for _g in _syn_groups:
                if tok in _g:
                    return _g
            return {tok}

        def _forget_match(text):
            # Category forget (crazy152): "forget my
            # preferences" / "mera rule bhool jao" name a
            # kind, not content tokens in the stored fact.
            # Preferences are the owner's only; another
            # person's named scope keeps token matching.
            if _qtokens and set(_qtokens) <= {
                    "preference", "preferences", "pasand",
                    "likes", "dislikes"}:
                return _pref_parse(text) is not None
            if _qtokens and set(_qtokens) <= {"rule", "rules"}:
                return text.lower().startswith("rule:")
            # Health category forget (crazy248): "meri
            # bimari bhool jao" names the owner's stored
            # condition/allergy facts, nothing else.
            if _qtokens and set(_qtokens) <= {
                    "bimari", "aajar", "health", "allergy"}:
                _hlow248 = text.lower()
                return bool(re.match(
                    r"^(?:mujhe|mala|i\s+have|i\s+am\s+"
                    r"allergic)\b", _hlow248)) and bool(
                    re.search(
                        r"\b(?:diabetes|asthma|thyroid|"
                        r"cancer|hypertension|bp|depression|migraine|acidity|"
                        r"sugar|dama|bimari)\b|allergy|"
                        r"allergic", _hlow248))
            _toks = set(re.findall(
                r"[^\W_]+", text.lower(), re.UNICODE))
            _need = [t for t in _qtokens if t not in (
                "favourite", "favorite", "date", "day",
                "time", "name", "mera", "meri",
                "hai", "ahe", "is", "are")]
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
        # Remember-scope retention (crazy359, run7
        # cluster B): "forget X but remember Y" names Y
        # as kept scope, not a new fact to store beside
        # the dead one.  Hits matching Y are excluded
        # from the forget set and named as kept.
        _scope359 = parsed.slots.get("remember_scope")
        if _scope359 and not everything:
            _scope_toks = [
                t.lower() for t in re.findall(
                    r"[^\W_]+", str(_scope359), re.UNICODE)
                if t.lower() not in (
                    "my", "mera", "meri", "mere", "maza",
                    "majha", "majhi", "the")]
            def _kept359(text):
                _toks = set(re.findall(
                    r"[^\W_]+", text.lower(), re.UNICODE))
                return bool(_scope_toks) and all(
                    _equiv(t) & _toks for t in _scope_toks)
            hits = [h for h in hits
                    if not _kept359(h["text"])]
            if not hits:
                return self._out(
                    "memory_forget",
                    f"'{query}' matching kuch mila nahi, "
                    f"{_scope359} yaad rakha hai, kuch "
                    "delete nahi kiya.", status="idle")
        summary = ("forget EVERYTHING in memory (all facts, "
                   "events, preferences and brain items)?"
                   if everything else
                   f"forget {len(hits)} item(s): " + "; ".join(
                       h["text"][:60] for h in hits[:3]) + "?")
        if parsed.slots.get("replacement") and not everything:
            summary = summary[:-1] + (
                f", and remember instead: "
                f"{parsed.slots['replacement']}?")
        if parsed.slots.get("remember_scope") \
                and not everything:
            summary = summary[:-1] + (
                f", and remember "
                f"{parsed.slots['remember_scope']} "
                "(kept, not deleted)?")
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
                # Final sweep: brain/import/people
                # propagation can re-materialise a profile
                # fact while it runs (sync/review paths),
                # resurrecting what the first sweep
                # deleted -- observed on the slower
                # Windows shard, where the fact was back
                # by assert time.  The wipe's end state
                # is judged after every store, so sweep
                # profile memory once more and verify.
                for kind in ("fact", "event", "preference"):
                    for item in self.panel.memory.list_items(
                            kind, limit=10000):
                        if self.panel.memory.delete(kind,
                                                    item["id"]):
                            deleted += 1
                _left = [
                    item for kind in ("fact", "event",
                                      "preference")
                    for item in self.panel.memory.list_items(
                        kind, limit=10000)]
                if _left:
                    return self._out(
                        "memory_forget",
                        f"Forget pura nahi hua: "
                        f"{len(_left)} item(s) abhi bhi "
                        "memory mein hain; dobara try karo.",
                        status="error", deleted=deleted)
            else:
                _failed = 0
                for hit in hits:
                    if self.panel.memory.delete(hit["kind"],
                                                hit["id"]):
                        deleted += 1
                    else:
                        _failed += 1
                for hit in hits:
                    brain = self.panel.memory_brain.forget(
                        contains=hit["text"])
                    deleted += brain.get("deleted", 0)
                if _failed:
                    return self._out(
                        "memory_forget",
                        f"Forget pura nahi hua: {_failed} "
                        f"item abhi bhi memory mein hai; "
                        f"{deleted} item(s) deleted.",
                        status="partial", deleted=deleted,
                        delete_failed=_failed)
            _answer = (f"Forgotten. {deleted} item(s) "
                       "deleted and tombstoned.")
            _replacement = parsed.slots.get("replacement")
            if _replacement and not everything:
                # Forget-that-plus-replacement (crazy359):
                # the replacement fact is stored only
                # after the confirmed forget lands, never
                # beside the dead fact.
                _rep = Parsed("memory_remember",
                              raw=str(_replacement),
                              confidence=0.94)
                _rep.slots = {"text": str(_replacement)}
                _rep_out = self._do_memory_remember(
                    _rep, session=session,
                    original=str(_replacement))
                _answer += " " + str(
                    _rep_out.get("answer") or "")
            if parsed.slots.get("remember_scope") \
                    and not everything:
                _answer += (
                    f" {parsed.slots['remember_scope']} "
                    "yaad rakha hai.")
            return self._out("memory_forget", _answer,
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
        # Crazy338: read-only reads are responsive behind
        # the frozen gate (see handle); consequential or
        # unmarked operator work is still held below.
        _state_read = (
            not getattr(parsed, "consequential", False)
            and not getattr(parsed, "needs", None)
            and parsed.slots.get("state_read") is True)
        if self._killed() and not _state_read:
            # Kill outranks pause (crazy246): a compound
            # sibling after a kill clause was told to say
            # resume, which cannot revive work under a
            # tripped kill switch. Name the held goal and
            # the real way back.
            from friday.kill_control import kill_state
            if kill_state(self.panel) is not True:
                # Blocked because the kill state is unreadable
                # (missing/corrupt switch), not verifiably
                # tripped: fail closed and queue nothing, but
                # report the outcome as unknown -- never
                # fabricate "killed" (or any success) from a
                # state we cannot read.
                return self._out(
                    "operator_task",
                    "Kill switch state unknown hai, isliye ye "
                    f"task queue nahi kiya: {str(goal)[:160]}. "
                    "Outcome confirm nahi hua.",
                    status="unknown", killed=None)
            return self._out(
                "operator_task",
                "Kill switch tripped hai, isliye ye task "
                f"queue nahi kiya: {str(goal)[:160]}. "
                "'reset kill switch' ke baad phir bolo.",
                status="killed")
        if self._paused() and not _state_read:
            # Name the held goal: in a compound the pause
            # clause ran first and a generic "ye task" hid
            # which sibling was held (crazy210).
            return self._out(
                "operator_task",
                "Paused hai. 'Resume' bolo, phir ye task "
                f"chalega: {str(goal)[:160]}; maine queue "
                "nahi kiya taaki surprise na ho.",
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
            # No status at all is unknown too -- never
            # default a missing outcome to "queued".
            status = task.get("status")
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
        # Preview-bound approval (crazy184): capture the
        # exact script content/digest being approved; if the
        # file changes before the user confirms, the run
        # refuses instead of executing the swapped script.
        _preview = None
        if getattr(cls, "level", None) == "approval" and \
                hasattr(runner, "preview"):
            try:
                _preview = runner.preview(
                    self._argv_or_none(command) or [command])
            except Exception:  # noqa: BLE001 - preview is
                _preview = None  # advisory; gate still holds
        def action(approved=False):
            _kwargs = {}
            if approved is True and _preview is not None:
                _kwargs["approved_preview"] = \
                    _preview.get("digest")
            result = runner.run_string(
                command, approved=approved is True, **_kwargs)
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
            _script = (_preview or {}).get("script") or {}
            _snippet = str(_script.get("preview") or "")[:800]
            return self._confirm(
                session, parsed,
                f"run terminal command exactly: `{command}` "
                f"({cls.reason})?"
                + (f"\nScript preview "
                   f"({_script.get('path', '')}, sha256 "
                   f"{str(_script.get('sha256', ''))[:12]}):\n"
                   f"{_snippet}" if _snippet else ""),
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
        if intent0 == "clause_ack":
            return self._out(
                "answer",
                parsed.slots.get("answer_text")
                or "Wo clause nahi chalaya.",
                answer_intent="clause_ack", status="done")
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
                _msg = ("Ye secret lagta hai: Password chat mein mat "
                        "bhejo aur main use "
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
            # Fallback matches the social act: a greeting with
            # no ack_text (speak-vs-act lane) answered "note
            # kar liya" to good evening/suprabhat (run32).
            _fallback = {
                "greeting": "Hello! Aaj kya karna hai?",
                "thanks": "Khushi hui madad karke. "
                          "Aur kuch chahiye to bolo.",
            }.get(intent0, "Theek hai, note kar liya.")
            return self._out(
                "answer",
                parsed.slots.get("ack_text") or _fallback,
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
                if prev_live is None or (
                        parsed.slots.get("pronoun_followup")
                        and prev_live["category"] != category):
                    # Bind across an intervening ack/thanks
                    # (crazy191): scan recent turns in this
                    # session only, nearest matching live
                    # turn wins; never another session.
                    _seen = 0
                    for _item in reversed(self.history):
                        if _item.get("session") != session:
                            continue
                        _seen += 1
                        if _seen > 8:
                            break
                        if not _item.get("answer") or not \
                                _item.get("text"):
                            continue
                        _cand = classify_live_info(
                            _item["text"])
                        if _cand and (
                                not parsed.slots.get(
                                    "pronoun_followup")
                                or _cand["category"]
                                == category):
                            found, prev_live = _item, _cand
                            break
                if parsed.slots.get("pronoun_followup") and (
                        prev_live is None
                        or prev_live["category"] != category):
                    # Pronoun follow-up with nothing (or the
                    # wrong category) to bind to (crazy173):
                    # clarify, never invent an entity or
                    # search "uski price" literally.
                    return self._out(
                        "answer",
                        "Kiski/kahan ki baat kar rahe ho? "
                        "Pehle naam ya jagah bolo (jaise kisi "
                        "share ka naam ya city), phir main "
                        "live check karke bata dunga.",
                        answer_intent="question",
                        status="clarify")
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
            if parsed.slots.get("answer_text"):
                return self._out(
                    "answer", parsed.slots["answer_text"],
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
            now=self.clock(),
            wiring={"kill_tripped": self._killed() is True})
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
            if suggestion and isinstance(suggestion, dict) \
                    and suggestion.get("intent") \
                    in _MODEL_CLASSIFIER_INTENTS:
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


# Intents a model suggestion may ever name: read-only status
# plus the two general lanes (operator task / answer) whose
# own gates re-validate the goal. Every mutating intent
# (settings/profile/toggle/schedule/memory/sign-in/terminal/
# pause/kill/confirm/...) needs deterministic parser evidence
# in the user's own words; a free model naming one is a
# guess, and live 2026-12-30 (prod5-c) lightning named
# chrome_profile_set for "chrome kholo aur kettle descaling
# search karo", which would have switched the Chrome profile
# instead of searching.
_MODEL_CLASSIFIER_INTENTS = frozenset((
    "operator_task", "answer", "status", "help", "briefing",
    "ability_list", "ability_status", "toggle_status",
    "key_status", "chrome_profile_status", "schedule_list",
    "memory_list", "approval_list"))


def model_classifier(router_adapter) -> Callable:
    """Strict-JSON intent suggestion via the real router.

    Fakes in tests inject transport; live use is opt-in by key
    presence. Sensitivity follows the command text (a public
    command must reach the free cloud classifier; hardcoding
    personal left no eligible NVIDIA/OpenRouter model, live
    2026-12-30 prod5-c), and the adapter's sensitivity
    upgrade re-scans the outbound prompt as a second layer.
    Only _MODEL_CLASSIFIER_INTENTS are ever returned.
    """
    def classify(text: str) -> Optional[dict]:
        if not isinstance(text, str) or not text.strip():
            return None
        # Deterministic action evidence beats a model guess
        # (live 2026-12-30 prod7-c: "brave kholo aur ...
        # search karo" classified "answer"; prod8-c: "opera
        # ughad ani udyacha havaaman shodha" classified
        # "status"). The model is still consulted
        # (strict-JSON/mutating-intent contract), but any
        # non-operator suggestion for an imperative
        # open/search/write compound with no question shape
        # is corrected to operator_task: status/help/list
        # intents are no more compatible with an ordered
        # compound action than "answer" is.
        _low = text.strip().lower()
        _action_compound = (
            not _low.endswith("?") and not re.search(
                r"\b(why|kyun|kyu|kaise|kasa|kashi|how)\b",
                _low) and bool(re.search(
                    r"\b(?:kholo|ughad|ughda|open|launch)\b"
                    r"[^.!?]{0,80}\b(?:aur|ani|and)\b"
                    r"[^.!?]{0,80}\b(?:search|shodha|shodh|"
                    r"khojo|likho|liha|write|type|save)\b"
                    r"|\b(?:search|shodha|khojo)\s+"
                    r"(?:karo|kara|kar)\b", _low)))
        from friday.conversation.answers import (
            contains_personal_content, is_personal_question)
        sensitivity = (
            "personal" if is_personal_question(text)
            or contains_personal_content(text) else "public")
        # Intent definitions ride along: bare intent names
        # made the live model call a Marathi weather
        # question "status" (prod11-c) -- status/help/list
        # intents are about JARVIS itself, external factual
        # questions (weather, news, scores, how things work,
        # in any language) are "answer".
        prompt = (
            "Classify this assistant command. Reply ONLY JSON "
            '{"intent": "<one of '
            + ", ".join(sorted(_MODEL_CLASSIFIER_INTENTS))
            + '>"}."\n'
            "operator_task: do something on the computer "
            "(open, search, write, click). answer: a factual "
            "or external question (weather, news, scores, "
            "how or why something works) in any language. "
            "status/help/briefing/ability_list/"
            "ability_status/toggle_status/key_status/"
            "chrome_profile_status/schedule_list/memory_list/"
            "approval_list: only when asking about this "
            "assistant, its settings, schedule, memory or "
            "pending approvals.\n"
            f"Command: {text[:500]}")
        result = router_adapter.complete_text(
            prompt, role="classifier", sensitivity=sensitivity)
        if getattr(result, "ok", None) is not True:
            return None
        match = re.search(r"\{.*\}", result.text or "", re.DOTALL)
        if not match:
            return None
        try:
            from friday.router.adapter import parse_strict_json
            data = parse_strict_json(match.group(0))
        except (ValueError, TypeError):
            return None
        if not isinstance(data, dict) \
                or set(data) != {"intent"} \
                or data.get("intent") \
                not in _MODEL_CLASSIFIER_INTENTS:
            return None
        if _action_compound and \
                data["intent"] != "operator_task":
            return {"intent": "operator_task"}
        return data
    return classify
