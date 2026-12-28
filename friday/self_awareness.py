"""JARVIS self-awareness: what it can do, cannot do, and when to
just answer instead of acting on the laptop.

One singular JARVIS. This registry is the honest capability/limit
map the speak-vs-act decision uses: identity, capability, greeting,
time/date and memory questions are answered directly from profile /
memory / clock; laptop tasks act through the operator; things JARVIS
cannot do are said plainly with the nearest real alternative.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

CAPABILITIES: List[Dict[str, str]] = [
    {"id": "browser", "can": "Use your real Chrome like a human: "
     "Gmail, sites, research, forms (no per-service connectors)",
     "needs": "browser toggle on; sign-in help for CAPTCHA/2FA"},
    {"id": "signin", "can": "Sign in to Gmail, Instagram and other "
     "sites like a human: existing Chrome session first, then Google "
     "one-click/account chooser, then your saved login injected by "
     "the credential broker on the site's real origin only",
     "needs": "login saved once in Settings > Credentials (Windows "
     "Credential Manager, write-only) or an existing Chrome session; "
     "CAPTCHA/2FA/passkey pauses for you (WhatsApp flag)"},
    {"id": "desktop", "can": "Open/control Windows apps, files and "
     "system settings via UIA/Win32/shortcuts/terminal allowlist",
     "needs": "system_control/files toggles; Windows PC attached"},
    {"id": "memory", "can": "Remember facts, preferences, people and "
     "events in your profile; recall relevant context fast",
     "needs": "nothing; visible/editable/deletable in the panel"},
    {"id": "schedule", "can": "Run scheduled/proactive jobs and "
     "notify you in the panel/orb",
     "needs": "proactive_scheduled toggle"},
    {"id": "voice", "can": "Wake phrase, listen and speak",
     "needs": "voice_listening toggle + voice models installed"},
    {"id": "models", "can": "Think with free-tier/local models, "
     "routed per task with privacy and quota rules",
     "needs": "a free provider key tested green in the Model "
     "providers section, or a detected local chat model "
     "(embedding/reranker-only does not count)"},
    {"id": "escalation", "can": "Hand off to a big AI via its "
     "sanctioned CLI only when own models realistically cannot",
     "needs": "vendor CLI installed/signed in; never secret data"},
    {"id": "self_repair", "can": "Diagnose and patch itself behind "
     "tests in an isolated copy, promote only on proof",
     "needs": "approval for consequential patches"},
    {"id": "background", "can": "Work in background tabs/lanes "
     "and any unfocused window without stealing focus or cursor",
     "needs": "background-safe surface (CDP/UIA patterns)"},
    {"id": "realtime", "can": "Keep up with a changing screen "
     "for a bounded time: watch, predict where things will "
     "be, hold/release keys, time clicks, and yield the "
     "moment you grab control; success only when the screen "
     "itself shows the goal reached",
     "needs": "a goal naming the target, hazard or timing to "
     "react to; foreground lane (never background); "
     "perception fast enough for the screen (UIA/OCR/vision); "
     "occluded or purely visual surfaces are bounded by "
     "frame rate and vision quality"},
    {"id": "cloud_queue", "can": "Queue prepare/research work while "
     "the laptop is off; GUI work waits for the laptop",
     "needs": "cloud queue enabled + configured"},
]

LIMITS: List[str] = [
    "I cannot bypass CAPTCHA, 2FA, passkeys or UAC: I pause and ask "
    "you, then continue.",
    "Payments always need your exact approval unless you set a "
    "capped standing rule.",
    "Secret data never leaves this machine: no cloud model, no "
    "big-AI escalation.",
    "With no green cloud key and no detected local chat "
    "model I can still answer from "
    "memory/profile and run known routines, but I cannot reason "
    "about novel tasks.",
    "While the laptop is off, only queued prepare/research work "
    "runs; real desktop/Chrome actions wait until it is on.",
    "I do not invent results: if a step cannot be verified, I say "
    "so instead of claiming success.",
    "Realtime control is foreground and yields to your input; "
    "if perception is slower than the screen changes, I say so "
    "instead of acting blind.",
]

_ANSWER_PATTERNS = [
    (r"^(hi|hello|hey|namaste|नमस्ते|yo|good (morning|afternoon|evening|"
     r"night)|suprabhat|shubh (prabhat|ratri)|bye|alvida|"
     r"see you)( jarvis| bhai| dost| yaar)?[!. ]*$", "greeting"),
    (r"who are you|what are you|your name|tum kaun ho|तुम कौन हो|"
     r"aap kaun ho|आप कौन हो|tu kon aahes|tu kon ahes|"
     r"तू कोण आहेस|tumhi kon aahat|तुम्ही कोण आहात|"
     r"are you (jarvis|friday|self.?aware|alive|conscious)|"
     r"tumhe kisne banaya|who (made|created|built) you|"
     r"kisne banaya (tumhe|tujhe)",
     "identity"),
    (r"what can you do|what do you do|your (capabilities|abilities|"
     r"powers|features)|help me$|^help$|madad karo$|"
     r"tum kya( kya)? kar sakte ho|"
     r"तुम क्या कर सकते हो|tu kay karu shaktos|तू काय करू शकतोस",
     "capabilities"),
    (r"what (can'?t|cannot) you do|your limits|limitations", "limits"),
    (r"what(?:'s| is) the time|current time|time now|"
     r"what time is it|abhi kitne baje|kitne baje hain|"
     r"अभी कितने बजे|time kya hai|aata kiti vajle|kiti vajle|"
     r"आता किती वाजले|किती वाजले", "time"),
    (r"what(?:'s| is) (the )?date|what day is (it|today)|"
     r"aaj (ki )?date|aaj kya din|आज की तारीख", "date"),
    (r"what do you (remember|know) about me|my name|who am i",
     "memory_self"),
    (r"how are you|how do you feel|kaise ho|कैसे हो|"
     r"kya kar rahe ho|what are you doing|"
     r"kasa aahes|कसा आहेस", "status"),
    (r"^(thank(s| you)|shukriya|dhanyavaad|dhanyavad|"
     r"धन्यवाद|शुक्रिया|bahut shukriya|thanks a lot)"
     r"( jarvis| bhai| dost| yaar| so much)?[!. ]*$", "thanks"),
]
_ACT_HINTS = re.compile(
    r"\b(open|close|send|email|message|book|buy|pay|download|"
    r"upload|delete|move|rename|create|write|code|fix|search|"
    r"google|play|schedule|remind|check my|organise|organize|"
    r"install|run|launch|click|type|fill|submit|order|kholo|"
    r"khol do|bhejo|bhej do|band karo|chalu karo|dikhao|"
    r"check karo|check karke|show (me )?my|open my)\b|"
    r"\b(gmail|inbox|whatsapp|instagram|chrome)\b[^.]*"
    r"\b(check|khol|open|dikha|batao)\b|खोलो|भेजो|बंद करो|चालू करो")
_QUESTION_MARKERS = re.compile(
    r"\b(why|what|how|when|where|who|which|kyun|kaise|kya|"
    r"kitna|kitni|kab|kaun|kahan|kay|kasa|kiti|kevha|kon|"
    r"asta|aste|mhanje|sunao|sang|batao|samjhao)\b|"
    r"\b(tell me|give me|show me|explain|describe)\b|"
    r"(क्यों|कैसे|क्या|कितना|कब|कौन|कहाँ|काय|कसे|किती|केव्हा|"
    r"कोण|म्हणजे|सांग|बताओ|सुनाओ|असतं)")


@dataclass
class Decision:
    mode: str            # answer | act | clarify
    intent: str
    answer: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        # Unknown mode is clarify, never a fabricated act/answer;
        # text fields are redacted/bounded so repr/to_dict leak
        # no secret riding in a decision.
        if self.mode not in ("answer", "act", "clarify"):
            self.mode = "clarify"
        for name, limit in (("intent", 100), ("answer", 4000),
                            ("reason", 1000)):
            value = getattr(self, name)
            if not isinstance(value, str):
                value = ""
            try:
                from friday.secrets_text import redact
                value = redact(value)[:limit]
            except Exception:  # noqa: BLE001
                value = "[withheld]"
            setattr(self, name, value)

    def to_dict(self) -> dict:
        # Re-sanitise: fields are mutable after construction.
        clean = Decision(self.mode, self.intent, self.answer, self.reason)
        return {"mode": clean.mode, "intent": clean.intent,
                "answer": clean.answer, "reason": clean.reason}


def _clean_wiring_key(key: str) -> str:
    """Wiring keys: overlong/secret keys hash, never truncate into
    an alias that overwrites a different wiring fact."""
    try:
        from friday.secrets_text import redact
        clean = redact(key)
    except Exception:  # noqa: BLE001
        clean = ""
    if len(key) <= 50 and clean == key:
        return key
    import hashlib
    return "id-sha256:" + hashlib.sha256(
        key.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def _clean_wiring_value(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        # A huge int is corrupt wiring, not a JSON-safe fact.
        return value if value.bit_length() <= 127 else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and len(value) <= 100:
        try:
            from friday.secrets_text import redact
            return redact(value)[:100]
        except Exception:  # noqa: BLE001
            return None
    return None


def capability_registry(profile: Any = None,
                        router_providers: Optional[List[dict]] = None,
                        surface_attached: bool = False,
                        wiring: Optional[dict] = None) -> dict:
    """Derived from actual wiring when provided: unavailable
    capabilities are marked ready=False with the exact gap."""
    toggles = {}
    toggles_error = ""
    profile_supplied = profile is not None
    if profile is not None:
        try:
            from friday.profile.model import TOGGLES
            toggles = {k: profile.is_enabled(k) is True for k in TOGGLES}
        except Exception as exc:
            toggles = {}
            toggles_error = type(exc).__name__
    providers = router_providers if isinstance(
        router_providers, list) else []
    # Keyed CHAT providers only: a seeded state="local", an
    # unprobed local endpoint, or an embed/rerank-only local
    # model is not a ready chat model.
    from friday.router.providers import row_keyed_chat
    def _clean_name(value):
        try:
            from friday.secrets_text import redact
            return redact(str(value or "")[:4000])[:50]
        except Exception:  # noqa: BLE001
            return "[withheld]"

    # Duplicate provider rows are one provider, counted once.
    keyed = list(dict.fromkeys(
        _clean_name(p.get("id")) for p in providers[:100]
        if isinstance(p, dict) and row_keyed_chat(p)
        and not p.get("config_error")
        and (p.get("key") if isinstance(p.get("key"), dict)
             else {}).get("state") != "not_ready"
        and p.get("id")))
    wiring = wiring if isinstance(wiring, dict) else {}
    surface_attached = surface_attached is True
    # Kill switch tripped (any spelling the wiring layer
    # uses): nothing that acts is ready, whatever toggles,
    # surface or models say.  Only an exact True trips it;
    # corrupt values are handled by the kill layer itself,
    # which reports tripped/unknown explicitly.
    kill_tripped = any(wiring.get(k) is True for k in (
        "kill_tripped", "killed", "kill_switch_tripped",
        "kill_switch"))
    # Toggle-gated capabilities need a profile whose toggle
    # is proven on: no profile (or an unreadable one) is not
    # ready, surface or not.  Wiring-only facts (memory local
    # by design, a keyed model) keep their own reading.
    def _toggle_ready(name):
        return profile_supplied and not toggles_error \
            and toggles.get(name) is True

    ready_map = {
        "browser": surface_attached and _toggle_ready("browser"),
        "desktop": surface_attached
        and _toggle_ready("system_control"),
        "signin": surface_attached and _toggle_ready("browser"),
        # Memory is local by design (needs nothing): missing
        # wiring keeps it ready, but a present corrupt/False
        # value is not ready.
        "memory": "memory_ready" not in wiring
        or wiring.get("memory_ready") is True,
        # Toggle on alone is not a scheduler: when wiring
        # reports schedule_ready it decides; only a caller
        # with no wiring at all falls back to the toggle.
        "schedule": _toggle_ready("proactive_scheduled") and (
            wiring.get("schedule_ready") is True
            if "schedule_ready" in wiring
            else toggles.get("proactive_scheduled") is True),
        # Models installed is not listening: voice also needs
        # the explicit voice_listening opt-in toggle.
        "voice": wiring.get("voice_ready") is True
        and _toggle_ready("voice_listening"),
        "models": bool(keyed),
        # A lane label is not a lane: when wiring reports
        # escalation_ready (setting on + a vendor CLI actually
        # present) it decides over the descriptive label.
        "escalation": wiring.get("escalation_ready") is True
        if "escalation_ready" in wiring else (
            wiring.get("escalation_lane") is True or
            wiring.get("escalation_lane") in (
                "cli", "gui", "background",
                "sanctioned CLI handoff")),
        "self_repair": wiring.get("repair") is True,
        # Background work still needs a surface it may drive:
        # with browser and system_control both off there is no
        # CDP/UIA lane to be ready on, profile or not.
        "background": surface_attached and (
            _toggle_ready("browser")
            or _toggle_ready("system_control")),
        "realtime": surface_attached
        and _toggle_ready("system_control"),
        "cloud_queue": wiring.get("cloud_configured") is True,
    }
    if kill_tripped:
        ready_map = {k: False for k in ready_map}
    capabilities = [{**c, "ready": ready_map.get(c["id"], False)}
                    for c in CAPABILITIES]
    return {
        "assistant": _clean_name(getattr(
            profile, "assistant_name", "Jarvis") or "Jarvis"),
        "user": _clean_name(getattr(profile, "user_name", "")),
        "capabilities": capabilities,
        "wiring": {_clean_wiring_key(k): _clean_wiring_value(v)
                   for k, v in list(wiring.items())[:20]
                   if isinstance(k, str)
                   and _clean_wiring_value(v) is not None},
        "limits": list(LIMITS),
        "toggles": toggles,
        "toggles_error": toggles_error,
        "surface_attached": surface_attached,
        "model_providers_ready": keyed,
        "kill_tripped": kill_tripped,
        "honest_state": (
            "kill switch tripped; nothing acts until it is reset"
            if kill_tripped else
            "desktop surface attached" if surface_attached else
            "no desktop surface attached on this machine yet; "
            "laptop actions queue honestly"),
    }


_ACT_VERBS = re.compile(
    r"\b(open|close|send|email|message|book|buy|pay|download|"
    r"upload|delete|move|rename|create|write|code|fix|search|"
    r"play|schedule|remind|organise|organize|install|run|"
    r"launch|click|type|fill|submit|order|kholo|bhejo|"
    r"check|show|call|turn|start|stop)(?:ing|ed|s)?\b")
_NEGATION = re.compile(
    r"\b(don'?t|do not|never|not|no|mat|nako|nahi|nahin|"
    r"band mat|ruk|ruko|stop)\b")


def _negated_only(low: str) -> bool:
    """True when every action clause is negated (or retracted
    by a later negation of the same verb) and no positive
    action clause survives after the last negation."""
    if re.fullmatch(
            r"(please |kindly )?(don'?t|do not|never|"
            r"mat karo|nahi|no|wait|hold on|cancel that|"
            r"stop)[!. ]*", low):
        return True
    clauses = [c.strip() for c in re.split(
        r"[,;]|\b(?:and|but|then)\b", low) if c.strip()]
    act = []
    neg_carry = False
    for c in clauses:
        if not (_ACT_HINTS.search(c) or _ACT_VERBS.search(c)):
            continue
        neg = bool(_NEGATION.search(c))
        if not neg and neg_carry:
            # Verb-list continuation of a negated clause:
            # "do not open, reply to, delete or mark
            # anything" negates every listed verb; a clause
            # naming its own object ("open notepad") is a
            # fresh positive instruction.
            words = re.findall(r"[a-z']+", c)
            filler = {"or", "to", "anything", "everything",
                      "it", "them", "that", "this", "reply",
                      "mark", "archive", "accept", "decline",
                      "anything."}
            if words and all(
                    w in filler or _ACT_VERBS.fullmatch(w)
                    for w in words):
                neg = True
        neg_carry = neg
        act.append((c, set(_ACT_VERBS.findall(c)), neg))
    if not act:
        return False
    if all(neg for _c, _v, neg in act):
        return True
    # Bare trailing negation retracts ("open chrome, don't").
    if clauses and re.fullmatch(
            r"(actually |no wait |wait )?"
            r"(don'?t|do not|no|never|mat karo)[!. ]*",
            clauses[-1]) and any(not neg for _c, _v, neg in act):
        return True
    # Retraction: a later negated clause repeating an earlier
    # positive verb cancels it ("open chrome, actually don't
    # open it"), unless a positive clause follows.  A scoped
    # prohibition naming its own object ("open Notes, do not
    # open any note") is not a retraction: the negated clause
    # must be anaphoric (pronoun object / retraction marker),
    # carrying no new object of its own.
    last_neg = max(i for i, (_c, _v, neg) in enumerate(act) if neg) \
        if any(neg for _c, _v, neg in act) else -1
    if last_neg < 0:
        return False

    def _anaphoric(clause):
        if re.search(r"\b(actually|no wait|scratch that|"
                     r"forget it|never mind)\b", clause):
            return True
        words = re.findall(r"[a-z']+", clause)
        filler = {"don", "don't", "do", "not", "never", "no",
                  "please", "it", "that", "this", "them",
                  "anything", "any", "mat", "nako", "karo"}
        return all(w in filler or _ACT_VERBS.fullmatch(w)
                   for w in words)

    if not all(_anaphoric(c) for c, _v, neg in act if neg):
        return False
    neg_verbs = set().union(
        *(v for _c, v, neg in act if neg)) if act else set()
    positive = [(i, v) for i, (_c, v, neg) in enumerate(act)
                if not neg]
    return bool(positive) and all(
        i < last_neg and v and v <= neg_verbs
        for i, v in positive)


def decide(text: str, *, profile: Any = None, memory: Any = None,
           router_providers: Optional[List[dict]] = None,
           surface_attached: bool = False,
           now: Optional[float] = None,
           wiring: Optional[dict] = None) -> Decision:
    """Speak vs act. Answering is the default for questions about
    JARVIS itself, time, greetings and memory; acting is for tasks
    that change or fetch something on the laptop/web."""
    raw = text.strip()[:4000] if isinstance(text, str) else ""
    # Keep the question mark: stripping it first made the
    # general-question branch below dead code, so every
    # question without a canned pattern became a laptop task.
    low = " ".join(raw.lower().split()).rstrip(".!")
    # Strip wake address: "hey jarvis, who are you"
    low = re.sub(r"^(hey |ok )?(jarvis|friday)[, ]+", "", low)
    if not low:
        return Decision("clarify", "empty", "",
                        "empty command: nothing to answer or do")
    # Profile names ride into spoken/displayed answers:
    # redact like every other name surface.
    def _safe_name(value, fallback=""):
        try:
            from friday.secrets_text import redact
            return redact(str(value or "")[:4000])[:50] \
                or fallback
        except Exception:  # noqa: BLE001
            return fallback
    name = _safe_name(
        getattr(profile, "assistant_name", "Jarvis"), "Jarvis")
    user = _safe_name(getattr(profile, "user_name", ""))
    # How-to questions ask for instructions, not execution:
    # "how do I open chrome?" / "how to send an email" must
    # answer, never act, however many action verbs they name.
    # An explicit delegation ("do it for me", "just open it")
    # in the same command is still an order.
    if re.match(
            r"^(how (do|can|could|should|to)\b|"
            r"what(?:'s| is) the way to\b|"
            r"(explain|tell me|show me) how\b|"
            r"kaise\b.*\?|kasa\b.*\?)", low) and not re.search(
            r"\b(for me|do it|just do|go ahead|please do)\b",
            low):
        return Decision("answer", "question", "",
                        "how-to question: answer with "
                        "instructions, do not act")
    # "remember ..." is a memory WRITE, not recall: it must
    # never route to the memory_self answer (or a laptop
    # task).  Recall shapes ("do you remember", "remember
    # when...?") stay questions below.
    if re.match(r"^(remember|yaad rakho|yaad rakhna|"
                r"lakshat thev)\b", low) and not re.match(
            r"^remember (when|what|if|whether)\b", low) \
            and not low.endswith("?"):
        return Decision("act", "memory_remember", "",
                        "memory-write intent: store the fact, "
                        "not recall and not a laptop task")
    # Hypothetical / capability questions name an action to
    # ask about it, not to order it: "what happens if you
    # open chrome?", "are you able to open chrome?", "do you
    # know how to send an email?" answer, never act.  A plain
    # "can you open chrome?" stays a request (act below).
    if re.match(
            r"^(what (happens|would happen|if)\b|"
            r"are you able to\b|do you know how to\b|"
            r"is it possible for you to\b)", low) \
            and not re.search(
                r"\b(for me|do it|just do|go ahead|please do)\b",
                low):
        return Decision("answer", "question", "",
                        "hypothetical/capability question: "
                        "answer, do not act")
    # A wholly negated imperative is an instruction NOT to
    # act: "don't open chrome" / "never delete my files" /
    # "open chrome, actually don't open it" must never route
    # to the operator as a task.  A positive clause that
    # survives the negation ("don't open chrome, open
    # notepad"; "open chrome but don't send anything") is
    # still a task with a scoped prohibition.
    if _negated_only(low):
        return Decision("answer", "negated_noop",
                        "Okay, I won't do that.",
                        "negated imperative: nothing to do")
    # An explicit laptop action wins over a greeting/thanks/identity
    # phrase riding along in the same command ("thanks, open chrome").
    if _ACT_HINTS.search(low):
        return Decision("act", "task", "",
                        "explicit laptop action in command")
    for pattern, intent in _ANSWER_PATTERNS:
        if re.search(pattern, low):
            return Decision(
                "answer", intent,
                _answer(intent, name, user, profile, memory,
                        router_providers, surface_attached, now,
                        wiring),
                "question JARVIS can answer directly; no laptop "
                "action needed")
    if (low.endswith("?") or _QUESTION_MARKERS.search(low)) \
            and not _ACT_HINTS.search(low):
        # A general question with no action verb: answer path
        # (model/memory), never a blind operator task. Subject-
        # first Indic questions often have no "?" at all (voice
        # transcripts), so interrogative markers count too.
        return Decision("answer", "question", "",
                        "general question: answer, do not act")
    return Decision("act", "task", "",
                    "task for the laptop/operator")


def _answer(intent, name, user, profile, memory, providers,
            surface_attached, now, wiring=None) -> str:
    reg = capability_registry(profile, providers, surface_attached,
                              wiring=wiring)
    if intent == "greeting":
        return (f"Hello{', ' + user if user and user != 'default' else ''}. "
                f"I'm {name}. Ask me something, or tell me a task "
                "and I'll do it on your laptop.")
    if intent == "identity":
        return (f"I'm {name}, your personal JARVIS: one assistant "
                "that answers directly when I know, and acts on "
                "your laptop like a human when a task needs it. "
                f"Right now: {reg['honest_state']}.")
    if intent == "capabilities":
        # Ready state is part of the claim: listing every
        # capability as "I can" while its toggle/surface/model
        # is absent fabricates readiness.
        lines = []
        if reg.get("kill_tripped"):
            lines.append("Kill switch is tripped: nothing "
                         "below is ready until it is reset.")
        for c in reg["capabilities"]:
            state = "ready" if c.get("ready") is True \
                else "not ready yet"
            lines.append(
                f"[{state}] {c['can']} (needs: {c['needs']})")
        return "\n".join(lines)
    if intent == "limits":
        return "\n".join("- " + item for item in LIMITS)
    try:
        now_value = float(now) if now is not None else None
    except (TypeError, ValueError, OverflowError):
        now_value = None
    stamp = now_value if isinstance(now, (int, float)) \
        and not isinstance(now, bool) and now_value is not None \
        and math.isfinite(now_value) \
        and 0 < now_value < 4102444800 else time.time()
    if intent == "time":
        dt = datetime.fromtimestamp(stamp)
        return dt.strftime("It's %I:%M %p.")
    if intent == "date":
        dt = datetime.fromtimestamp(stamp)
        return dt.strftime("Today is %A, %d %B %Y.")
    if intent == "memory_self":
        facts: List[str] = []
        facts_error = ""
        if memory is not None:
            try:
                facts = []
                for item in list(memory.list_items(
                        "fact", limit=10))[:10]:
                    if isinstance(item, dict) and isinstance(
                            item.get("text"), str):
                        try:
                            from friday.secrets_text import redact
                            facts.append(redact(item["text"])[:200])
                        except Exception:  # noqa: BLE001
                            pass
            except Exception as exc:
                facts = []
                facts_error = type(exc).__name__
        who = (f"You're {user}. " if user and user != "default"
               else "")
        if facts:
            return who + "Here's what I remember: " + "; ".join(facts)
        if facts_error:
            return (who + "I could not read my stored facts "
                    f"just now ({facts_error}), so I do not "
                    "know whether any are saved.")
        return (who + "I don't have stored facts about you yet. "
                "Tell me something to remember, or import your "
                "memory from another AI in the panel.")
    if intent == "status":
        ready = reg["model_providers_ready"]
        return (f"Running. {reg['honest_state']}. Models ready: "
                f"{', '.join(ready) if ready else 'none yet - paste a provider key in Settings'}.")
    if intent == "thanks":
        return "Anytime."
    return ""
