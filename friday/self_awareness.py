"""JARVIS self-awareness: what it can do, cannot do, and when to
just answer instead of acting on the laptop.

One singular JARVIS. This registry is the honest capability/limit
map the speak-vs-act decision uses: identity, capability, greeting,
time/date and memory questions are answered directly from profile /
memory / clock; laptop tasks act through the operator; things JARVIS
cannot do are said plainly with the nearest real alternative.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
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
     "needs": "a provider key pasted in Settings, or a local model"},
    {"id": "escalation", "can": "Hand off to a big AI via its "
     "sanctioned CLI only when own models realistically cannot",
     "needs": "vendor CLI installed/signed in; never secret data"},
    {"id": "self_repair", "can": "Diagnose and patch itself behind "
     "tests in an isolated copy, promote only on proof",
     "needs": "approval for consequential patches"},
    {"id": "background", "can": "Work in background tabs/lanes "
     "without stealing focus or cursor",
     "needs": "background-safe surface (CDP/UIA patterns)"},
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
    "With no model key and no local model I can still answer from "
    "memory/profile and run known routines, but I cannot reason "
    "about novel tasks.",
    "While the laptop is off, only queued prepare/research work "
    "runs; real desktop/Chrome actions wait until it is on.",
    "I do not invent results: if a step cannot be verified, I say "
    "so instead of claiming success.",
]

_ANSWER_PATTERNS = [
    (r"^(hi|hello|hey|namaste|yo)\b", "greeting"),
    (r"who are you|what are you|your name|tum kaun ho|तुम कौन हो|"
     r"aap kaun ho|आप कौन हो|tu kon aahes|tu kon ahes|"
     r"तू कोण आहेस|tumhi kon aahat|तुम्ही कोण आहात|"
     r"are you (jarvis|friday|self.?aware|alive|conscious)",
     "identity"),
    (r"what can you do|what do you do|your (capabilities|abilities|"
     r"powers|features)|help me$|^help$|tum kya kar sakte ho|"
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
     r"kasa aahes|कसा आहेस", "status"),
    (r"thank(s| you)", "thanks"),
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

    def to_dict(self) -> dict:
        return {"mode": self.mode, "intent": self.intent,
                "answer": self.answer, "reason": self.reason}


def capability_registry(profile: Any = None,
                        router_providers: Optional[List[dict]] = None,
                        surface_attached: bool = False,
                        wiring: Optional[dict] = None) -> dict:
    """Derived from actual wiring when provided: unavailable
    capabilities are marked ready=False with the exact gap."""
    toggles = {}
    if profile is not None:
        try:
            from friday.profile.model import TOGGLES
            toggles = {k: bool(profile.is_enabled(k)) for k in TOGGLES}
        except Exception:
            toggles = {}
    providers = router_providers or []
    keyed = [p.get("id") for p in providers
             if (p.get("key") or {}).get("saved")
             or (p.get("key") or {}).get("state") == "local"]
    wiring = wiring or {}
    ready_map = {
        "browser": surface_attached,
        "desktop": surface_attached,
        "memory": True,
        "schedule": True,
        "voice": bool(wiring.get("voice_ready")),
        "models": bool(keyed),
        "escalation": wiring.get("escalation_lane") is not None,
        "self_repair": bool(wiring.get("repair", True)),
        "background": surface_attached,
        "cloud_queue": bool(wiring.get("cloud_configured")),
    }
    capabilities = [{**c, "ready": ready_map.get(c["id"], False)}
                    for c in CAPABILITIES]
    return {
        "assistant": getattr(profile, "assistant_name", "Jarvis"),
        "user": getattr(profile, "user_name", ""),
        "capabilities": capabilities,
        "wiring": wiring,
        "limits": LIMITS,
        "toggles": toggles,
        "surface_attached": surface_attached,
        "model_providers_ready": keyed,
        "honest_state": (
            "desktop surface attached" if surface_attached else
            "no desktop surface attached on this machine yet; "
            "laptop actions queue honestly"),
    }


def decide(text: str, *, profile: Any = None, memory: Any = None,
           router_providers: Optional[List[dict]] = None,
           surface_attached: bool = False,
           now: Optional[float] = None) -> Decision:
    """Speak vs act. Answering is the default for questions about
    JARVIS itself, time, greetings and memory; acting is for tasks
    that change or fetch something on the laptop/web."""
    raw = (text or "").strip()
    # Keep the question mark: stripping it first made the
    # general-question branch below dead code, so every
    # question without a canned pattern became a laptop task.
    low = " ".join(raw.lower().split()).rstrip(".!")
    # Strip wake address: "hey jarvis, who are you"
    low = re.sub(r"^(hey |ok )?(jarvis|friday)[, ]+", "", low)
    if not low:
        return Decision("clarify", "empty", "",
                        "empty command: nothing to answer or do")
    name = getattr(profile, "assistant_name", "Jarvis") or "Jarvis"
    user = getattr(profile, "user_name", "") or ""
    for pattern, intent in _ANSWER_PATTERNS:
        if re.search(pattern, low):
            return Decision(
                "answer", intent,
                _answer(intent, name, user, profile, memory,
                        router_providers, surface_attached, now),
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
            surface_attached, now) -> str:
    reg = capability_registry(profile, providers, surface_attached)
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
        lines = [f"I can: {c['can']} (needs: {c['needs']})"
                 for c in CAPABILITIES]
        return "\n".join(lines)
    if intent == "limits":
        return "\n".join("- " + item for item in LIMITS)
    if intent == "time":
        dt = datetime.fromtimestamp(now or time.time())
        return dt.strftime("It's %I:%M %p.")
    if intent == "date":
        dt = datetime.fromtimestamp(now or time.time())
        return dt.strftime("Today is %A, %d %B %Y.")
    if intent == "memory_self":
        facts: List[str] = []
        if memory is not None:
            try:
                facts = [i["text"] for i in
                         memory.list_items("fact", limit=10)]
            except Exception:
                facts = []
        who = (f"You're {user}. " if user and user != "default"
               else "")
        if facts:
            return who + "Here's what I remember: " + "; ".join(facts)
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
