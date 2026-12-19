"""Natural-language command parser: English, Hinglish, Devanagari.

Deterministic first (fast, offline, testable): schedule/remind,
toggles, approvals, key status, memory, settings, pause/kill/
resume, status, escalation, operator tasks. Ambiguity is a
first-class result (``needs`` slots) so the engine can ask one
clarifying question instead of guessing. A model classifier may
only *suggest* an intent for low-confidence text; slots are
re-validated here before anything executes (engine enforces).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

INTENTS = (
    "schedule_create", "schedule_list", "schedule_cancel", "schedule_edit",
    "toggle_set", "toggle_status", "preset_set",
    "approval_list", "approval_decide", "key_status", "key_test",
    "memory_ask", "memory_remember", "memory_forget", "memory_list",
    "operator_task", "escalation", "settings_set",
    "pause", "resume", "kill", "kill_reset", "status",
    "answer", "help", "confirm_yes", "confirm_no", "cancel",
    "terminal", "ability_list", "ability_status", "briefing",
    "sign_in", "sign_out",
)

_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_WORD_NUM = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5,
    "panch": 5, "chhe": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10,
    "pandrah": 15, "bees": 20, "tees": 30, "chaalis": 40,
    "pachaas": 50, "saath": 60, "one": 1, "two": 2, "three": 3,
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5,
    "छह": 6, "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "पंद्रह": 15,
    "बीस": 20, "तीस": 30,
}
TOGGLE_ALIASES: Dict[str, str] = {}
for _toggle, _names in {
    "browser": ("browser", "chrome", "web", "internet", "ब्राउज़र",
                "क्रोम"),
    "email": ("email", "e-mail", "mail", "gmail", "inbox", "ईमेल",
              "मेल"),
    "files": ("files", "file", "folders", "folder", "documents",
              "फाइल", "फ़ाइल"),
    "messaging": ("messaging", "messages", "message", "whatsapp",
                  "instagram", "dms", "मैसेज", "व्हाट्सएप"),
    "coding": ("coding", "code", "programming", "terminal",
               "कोडिंग", "कोड"),
    "shopping_payments": ("shopping", "payments", "payment", "pay",
                          "buying", "orders", "पेमेंट", "शॉपिंग"),
    "voice_listening": ("voice", "listening", "mic", "microphone",
                        "wake word", "wake phrase", "आवाज़", "वॉइस",
                        "सुनना"),
    "proactive_scheduled": ("proactive", "scheduled", "scheduling",
                            "schedule", "background work",
                            "शेड्यूल"),
    "system_control": ("system", "system control", "apps",
                       "computer control", "सिस्टम"),
}.items():
    for _n in _names:
        TOGGLE_ALIASES[_n] = _toggle

PROVIDER_ALIASES = {
    "nvidia": "nvidia", "nim": "nvidia", "openrouter": "openrouter",
    "open router": "openrouter", "gemini": "gemini",
    "google": "gemini", "cloudflare": "cloudflare",
    "sambanova": "sambanova", "samba nova": "sambanova",
    "local": "local-llamacpp", "ollama": "local-ollama",
    "llama": "local-llamacpp", "llamacpp": "local-llamacpp",
}
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2,
             "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
             "somvar": 0, "mangalvar": 1, "budhvar": 2,
             "guruvar": 3, "shukravar": 4, "shanivar": 5,
             "ravivar": 6, "सोमवार": 0, "मंगलवार": 1, "बुधवार": 2,
             "गुरुवार": 3, "शुक्रवार": 4, "शनिवार": 5, "रविवार": 6}
_CONSEQUENTIAL = re.compile(
    r"\b(pay|payment|buy|order|book|purchase|delete|remove all|"
    r"send (a |the )?(message|email|mail)|transfer|submit|"
    r"checkout|paytm|upi|खरीद|भेजो|भेज|डिलीट)\b", re.IGNORECASE)
_AMOUNT = re.compile(
    r"(?:₹|rs\.?|inr|\$|usd)\s*([0-9][0-9,]*(?:\.[0-9]+)?)"
    r"|([0-9][0-9,]*)\s*(?:rupees|rupaye|rs|dollars|रुपये)",
    re.IGNORECASE)


@dataclass
class Parsed:
    intent: str
    slots: Dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.9
    needs: List[str] = field(default_factory=list)   # missing slots
    ambiguous: str = ""          # clarifying question to ask
    raw: str = ""
    language: str = "en"
    consequential: bool = False

    def to_dict(self) -> dict:
        return {"intent": self.intent, "slots": self.slots,
                "confidence": self.confidence, "needs": self.needs,
                "ambiguous": self.ambiguous, "language": self.language,
                "consequential": self.consequential}


def detect_language(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "hi-devanagari"
    hinglish = ("kar", "karo", "hai", "nahi", "mujhe", "baje",
                "baad", "yaad", "bhejo", "chalu", "band", "kal",
                "aaj", "mera", "tum", "kya", "rakho", "do", "lo")
    words = set(re.findall(r"[a-z]+", text.lower()))
    if len(words & set(hinglish)) >= 2:
        return "hinglish"
    return "en"


def normalise(text: str) -> str:
    text = (text or "").translate(_DEV_DIGITS).strip()
    text = re.sub(r"\s+", " ", text)
    # Strip wake address in any script.
    text = re.sub(
        r"^(hey|ok|okay|hi|hello|अरे)?\s*(jarvis|जार्विस|जर्विस)"
        r"[,:\s]+", "", text, flags=re.IGNORECASE)
    text = text.strip(" .")
    _typos = {"statuz":"status","staus":"status","rember":"remember",
      "remeber":"remember","remembr":"remember","shedule":"schedule",
      "schedul":"schedule","remindr":"reminder","remider":"reminder",
      "bataoo":"batao","dikhaoo":"dikhao","cancle":"cancel",
      "aproval":"approval","approvel":"approval","togle":"toggle",
      "brower":"browser","browsr":"browser","memori":"memory"}
    return " ".join(_typos.get(w.lower(), w) for w in text.split(" "))


def _num(token: str) -> Optional[float]:
    token = token.strip().lower()
    if token in _WORD_NUM:
        return float(_WORD_NUM[token])
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return None


def parse_when(text: str, *, now: Optional[float] = None) -> dict:
    """Extract schedule timing. Returns kind + fields or ambiguity.

    kind: once(run_at) | daily(daily_time) | interval(seconds) |
    ambiguous(question) | none
    """
    import time as _time
    now = now if now is not None else _time.time()
    low = text.translate(_DEV_DIGITS).lower()
    # Recurring interval: every 2 hours / har 30 minute / हर घंटे
    m = re.search(
        r"\b(?:every|har|हर)\s+([0-9]+|[a-z\-]+)?\s*"
        r"(minutes?|mins?|मिनट|hours?|hrs?|ghante|ghanta|घंटे|घंटा)\b",
        low)
    if m and ("every" in low or "har" in low or "हर" in low):
        n = _num(m.group(1)) if m.group(1) else 1
        if n:
            unit = m.group(2)
            secs = int(n * (3600 if unit.startswith(
                ("hour", "hr", "ghant", "घंट")) else 60))
            if secs < 60:
                return {"kind": "ambiguous",
                        "question": "Interval must be at least "
                                    "1 minute. Kitne minute mein?"}
            return {"kind": "interval", "interval_seconds": secs}
    weekly = bool(re.search(r"\b(har|every)\s+(" + "|".join(_WEEKDAYS) + r")\b", low))
    daily = bool(re.search(
        r"\b(every day|daily|roz|रोज़|रोज|har din|हर दिन|"
        r"every morning|every evening|every night)\b", low))
    # Relative: in 10 minutes / 10 minute baad / aadhe ghante mein
    m = re.search(
        r"\b(?:in|after)\s+([0-9]+|[a-z\-]+)\s*"
        r"(minutes?|mins?|hours?|hrs?|days?)\b", low) or re.search(
        r"\b([0-9]+|[a-z\-]+)\s*"
        r"(minutes?|mins?|मिनट|hours?|ghante|ghanta|घंटे|din|दिन)"
        r"\s+(?:baad|bad|mein|me|बाद|में)\b", low)
    if m:
        n = _num(m.group(1))
        if n:
            unit = m.group(2)
            mult = 86400 if unit.startswith(("day", "din", "दिन")) \
                else 3600 if unit.startswith(
                    ("hour", "hr", "ghant", "घंट")) else 60
            return {"kind": "once", "run_at": now + n * mult}
    if re.search(r"\b(aadhe ghante|aadha ghanta|half an hour|"
                 r"आधे घंटे)\b", low):
        return {"kind": "once", "run_at": now + 1800}
    if re.search(r"\b(ek ghante|one hour|1 hour|एक घंटे)\b", low) \
            and re.search(r"\b(baad|mein|in|after|बाद)\b", low):
        return {"kind": "once", "run_at": now + 3600}
    # Clock time: 5pm, 5:30 pm, 17:30, 5 baje, shaam 5 baje, सुबह 7 बजे
    hour = minute = None
    meridiem = None
    m = re.search(r"\b([0-9]{1,2})(?::([0-9]{2}))?\s*"
                  r"(am|pm|a\.m\.|p\.m\.)\b", low)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        meridiem = m.group(3).replace(".", "")
    if hour is None:
        m = re.search(r"\b([0-9]{1,2}):([0-9]{2})\b", low)
        if m:
            hour, minute = int(m.group(1)), int(m.group(2))
            if hour > 12:
                meridiem = "24h"
    if hour is None:
        m = re.search(
            r"(subah|सुबह|morning|dopahar|दोपहर|afternoon|shaam|"
            r"शाम|evening|raat|रात|night)?\s*"
            r"([0-9]{1,2}|[a-z]+)\s*(?:baje|बजे|bajkar|o'?clock)(?![a-z])",
            low)
        if m:
            n = _num(m.group(2))
            if n is not None and 0 <= n <= 23:
                hour, minute = int(n), 0
                part = m.group(1) or ""
                if part in ("shaam", "शाम", "evening", "raat",
                            "रात", "night", "dopahar", "दोपहर",
                            "afternoon"):
                    meridiem = "pm"
                elif part in ("subah", "सुबह", "morning"):
                    meridiem = "am"
    if hour is None:
        m = re.search(r"\b(?:at|par)\s+([0-9]{1,2})"
                      r"(?::([0-9]{2}))?\b", low)
        if m and 0 <= int(m.group(1)) <= 23:
            hour, minute = int(m.group(1)), int(m.group(2) or 0)
    day_offset = None
    if re.search(r"\b(day after tomorrow|parso|परसों|परसो)\b", low):
        day_offset = 2
    elif re.search(r"\b(tomorrow|kal|कल)\b", low):
        day_offset = 1
    elif re.search(r"\b(today|aaj|आज|tonight|aaj raat)\b", low):
        day_offset = 0
    explicit_date = None
    _months = {m:i+1 for i,m in enumerate(
        ("january","february","march","april","may","june","july",
         "august","september","october","november","december"))}
    _months.update({m[:3]:v for m,v in list(_months.items())})
    _dm = re.search(r"\b([0-9]{1,2})(?:st|nd|rd|th)?\s+(" +
                    "|".join(_months) + r")\b(?:\s+([0-9]{4}))?", low) or \
          re.search(r"\b(" + "|".join(_months) +
                    r")\s+([0-9]{1,2})(?:st|nd|rd|th)?\b(?:,?\s+([0-9]{4}))?", low)
    if _dm:
        if _dm.group(1).isdigit():
            _d,_mo,_y = int(_dm.group(1)), _months[_dm.group(2)], _dm.group(3)
        else:
            _mo,_d,_y = _months[_dm.group(1)], int(_dm.group(2)), _dm.group(3)
        explicit_date = (_d,_mo,int(_y) if _y else None)
    weekday = next((v for k, v in _WEEKDAYS.items()
                    if re.search(rf"\b{re.escape(k)}\b", low)), None)
    if hour is None:
        if daily:
            return {"kind": "ambiguous",
                    "question": "Roz kis time? What time every day?"}
        if day_offset is not None or weekday is not None:
            return {"kind": "ambiguous",
                    "question": "Us din kis time? What time that day?"}
        return {"kind": "none"}
    if minute is None:
        minute = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return {"kind": "ambiguous",
                "question": f"{hour}:{minute:02d} is not a valid "
                            "time. Sahi time batao?"}
    _part12 = re.search(r"\b(raat|रात|night)\s*12\s*(?:baje|बजे)", low)
    if _part12 and hour == 12:
        hour, meridiem = 0, "24h"
    elif meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    elif meridiem is None and 1 <= hour <= 12:
        # "remind me at 5" -- genuinely ambiguous.
        return {"kind": "ambiguous",
                "question": f"{hour}:{minute:02d} AM ya PM?",
                "hour": hour, "minute": minute}
    if weekly and weekday is not None:
        return {"kind": "weekly", "weekday": weekday,
                "daily_time": f"{hour:02d}:{minute:02d}"}
    if daily:
        return {"kind": "daily",
                "daily_time": f"{hour:02d}:{minute:02d}"}
    base = datetime.fromtimestamp(now)
    target = base.replace(hour=hour, minute=minute, second=0,
                          microsecond=0)
    if explicit_date is not None:
        _d,_mo,_y = explicit_date
        try:
            target = target.replace(day=_d, month=_mo,
                                    year=_y or base.year)
        except ValueError:
            return {"kind": "ambiguous",
                    "question": "That date does not exist. Sahi date batao?"}
        if target.timestamp() <= now and not _y:
            target = target.replace(year=base.year + 1)
        return {"kind": "once", "run_at": target.timestamp()}
    if weekday is not None:
        delta = (weekday - base.weekday()) % 7
        if re.search(r"\b(agle hafte|next week|agla hafta)\b", low):
            delta += 7
        target += timedelta(days=delta)
        if target.timestamp() <= now:
            target += timedelta(days=7)
    elif day_offset is not None:
        target += timedelta(days=day_offset)
        if target.timestamp() <= now:
            return {"kind": "ambiguous",
                    "question": "That time is already past today. "
                                "Kal same time kar dun?",
                    "past_run_at": target.timestamp() + 86400}
    else:
        if target.timestamp() <= now:
            target += timedelta(days=1)
    return {"kind": "once", "run_at": target.timestamp()}


def _goal_from_schedule(text: str) -> str:
    goal = text
    goal = re.sub(
        r"^(please\s+)?(remind me(\s+to\b)?|reminder( lagao| set karo)?|"
        r"schedule( karo)?|yaad dilana|yaad dila dena|"
        r"मुझे याद दिलाना|याद दिलाना)\s*[:,-]?\s*", "", goal,
        flags=re.IGNORECASE)
    goal = re.sub(
        r"\b(every day|daily|roz|रोज़|हर दिन|har din|tomorrow|kal|"
        r"कल|parso|परसों|today|aaj|आज|tonight)\b", "", goal,
        flags=re.IGNORECASE)
    goal = re.sub(
        r"\b(at|par|ko)?\s*[0-9]{1,2}(:[0-9]{2})?\s*"
        r"(am|pm|baje|बजे)\b", "", goal, flags=re.IGNORECASE)
    goal = re.sub(
        r"\b(in|after)\s+[0-9]+\s*(minutes?|mins?|hours?|days?)\b",
        "", goal, flags=re.IGNORECASE)
    goal = re.sub(
        r"\b[0-9]+\s*(minutes?|mins?|मिनट|ghante|घंटे)\s+"
        r"(baad|mein|बाद|में)\b", "", goal, flags=re.IGNORECASE)
    goal = re.sub(
        r"\b(every|har|हर)\s+([0-9]+\s*)?"
        r"(minutes?|hours?|ghante|मिनट|घंटे)\b", "", goal,
        flags=re.IGNORECASE)
    goal = re.sub(
        r"\b(shaam|subah|raat|dopahar|morning|evening|night|"
        r"remind karna|remind karo|yaad dilana|yaad dila dena|"
        r"schedule karna|schedule karo)\b", "", goal,
        flags=re.IGNORECASE)
    goal = re.sub(r"[0-9]{1,2}\s*बजे", "", goal)
    goal = re.sub(r"याद दिलाना|शाम|सुबह|रात|दोपहर|रोज़|रोज|कल|आज",
                  "", goal)
    goal = re.sub(r"\b(at|par)\s+[0-9]{1,2}(:[0-9]{2})?\b", "",
                  goal, flags=re.IGNORECASE)
    goal = re.sub(r"\b(remind me(\s+to\b)?|har|every)\b", "", goal,
                  flags=re.IGNORECASE)
    goal = re.sub(r"\b(day after tomorrow|agle hafte|next week|har|every|"
                  r"brooo+|bro|pls|please|actually|instead)\b", "", goal,
                  flags=re.IGNORECASE)
    goal = re.sub(r"\b[0-9]{1,2}(?:st|nd|rd|th)?\s+(january|february|march|"
                  r"april|may|june|july|august|september|october|november|"
                  r"december)(\s+[0-9]{4})?\s*(ko)?\b", "", goal,
                  flags=re.IGNORECASE)
    goal = re.sub(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|"
                  r"sunday)\b", "", goal, flags=re.IGNORECASE)
    goal = re.sub(r"^to\s+", "", goal.strip(),
                  flags=re.IGNORECASE)
    goal = re.sub(r"\s+", " ", goal).strip(" ,:-")
    goal = re.sub(r"\s+(karna|kar dena|karna hai)$", "", goal,
                  flags=re.IGNORECASE)
    return goal


def _toggle_in(low: str) -> Optional[str]:
    for alias in sorted(TOGGLE_ALIASES, key=len, reverse=True):
        if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", low):
            return TOGGLE_ALIASES[alias]
    return None


def parse(text: str, *, now: Optional[float] = None) -> Parsed:
    raw = text or ""
    clean = normalise(raw)
    low = clean.lower()
    lang = detect_language(clean)
    p = Parsed("answer", raw=raw, language=lang, confidence=0.5)
    if not clean:
        p.intent, p.ambiguous = "answer", "Kuch bolo? Say a command."
        p.needs = ["text"]
        return p
    p.consequential = bool(_CONSEQUENTIAL.search(low))
    amount = _AMOUNT.search(clean)
    if amount:
        p.slots["amount"] = float(
            (amount.group(1) or amount.group(2)).replace(",", ""))

    # --- dialogue control (engine checks pending first) ---
    if re.fullmatch(
            r"(yes|yeah|yep|haan|ha|han|ok|okay|confirm|confirmed|"
            r"kar do|kardo|theek hai|thik hai|bilkul|approve|"
            r"हाँ|हा|ठीक है|कर दो)", low):
        p.intent, p.confidence = "confirm_yes", 0.95
        return p
    if re.fullmatch(
            r"(no|nahi|nahin|mat karo|rehne do|chhodo|deny|"
            r"नहीं|मत करो|रहने दो)", low):
        p.intent, p.confidence = "confirm_no", 0.95
        return p
    if re.fullmatch(r"(cancel|stop that|never ?mind|रद्द करो)", low):
        p.intent, p.confidence = "cancel", 0.95
        return p


    # --- negation / ability-question guard (round2 A-C1/H9) ---
    # "mat karo / do not / don't / nahi" must never execute the
    # opposite toggle, create the negated reminder, or store the
    # negated fact. Ability questions are questions, not commands.
    _neg = bool(re.search(
        r"\b(do not|don't|dont|never|mat karo|mat karna|nahi karna|"
        r"nahin karna|mat rakho|mat lagao|band mat|chalu mat)\b", low)
        or "मत करो" in low or "मत रखो" in low)
    _toggle0 = _toggle_in(low)
    if _neg and (_toggle0 or re.search(
            r"\b(remind|reminder|remember|yaad rakho|schedule)\b", low)):
        p.intent, p.confidence = "answer", 0.97
        p.slots["answer_intent"] = "negated_noop"
        p.slots["negated"] = clean
        if _toggle0:
            p.slots["toggle"] = _toggle0
        return p
    if _toggle0 and re.search(
            r"^(can|could|will|would) you\b|kya tum .*sakta|"
            r"kya tum .*sakti|sakta hai kya|sakti hai kya", low):
        p.intent, p.confidence = "toggle_status", 0.95
        p.slots["toggle"] = _toggle0
        p.slots["ability_question"] = True
        return p
    if _toggle0 and re.search(
            r"(status kya hai|on hai ya off|off hai ya on|"
            r"is .* (on|off)|hai kya|chalu hai|band hai)", low) \
            and not re.search(r"\b(kar do|karo|turn|enable|disable)\b", low):
        p.intent, p.confidence = "toggle_status", 0.95
        p.slots["toggle"] = _toggle0
        return p

    # --- kill / pause / resume (safety first, exact-ish) ---
    if re.search(r"\b(reset (the )?kill|kill reset|un-?kill|"
                 r"kill switch (reset|off)( karo)?)\b", low):
        p.intent, p.confidence, p.consequential = \
            "kill_reset", 0.98, True
        return p
    if re.search(r"\b(kill switch|kill jarvis|stop everything|"
                 r"emergency stop|sab band karo|kill karo)\b", low) \
            or "सब बंद करो" in low or low in ("kill",):
        p.intent, p.confidence = "kill", 0.98
        return p
    if re.fullmatch(
            r"(pause|pause jarvis|ruk jao|rukja|thoda ruko|"
            r"pause karo)", low) or "रुक जाओ" in low or \
            re.search(r"\b(pause (everything|background|scheduled|"
                      r"work))\b", low):
        p.intent, p.confidence = "pause", 0.97
        return p
    if re.fullmatch(
            r"(resume|resume jarvis|wapas chalu karo|phir se chalu|"
            r"unpause|continue karo)", low) or \
            low in ("फिर से चालू करो", "चालू करो"):
        p.intent, p.confidence = "resume", 0.97
        return p

    # --- status / help / abilities ---
    if re.fullmatch(
            r"(status|status batao|report|kya chal raha hai|"
            r"what are you doing|how is everything|system status|"
            r"daemon status|jarvis status)", low) or \
            "क्या चल रहा" in low or low in (
                "स्टेटस", "स्थिति बताओ", "स्थिति", "हाल बताओ"):
        p.intent, p.confidence = "status", 0.95
        return p
    if re.search(r"\b(super ?abilities|abilities|capability "
                 r"registry|what (extra|special) can you|"
                 r"kaunsi abilities)\b", low):
        p.intent, p.confidence = "ability_list", 0.92
        return p
    m = re.search(r"\b(markitdown|docling|rapidocr|trafilatura|"
                  r"duckdb|polars|gitleaks|osv|trivy|omniparser|"
                  r"indictrans2?|ffmpeg|ocr)\b.*\b(status|installed|"
                  r"available|hai kya)\b", low) or re.search(
        r"\b(status|installed)\b.*\b(markitdown|docling|rapidocr|"
        r"trafilatura|duckdb|polars|gitleaks|osv|trivy|"
        r"omniparser|indictrans2?|ffmpeg|ocr)\b", low)
    if m:
        p.intent, p.confidence = "ability_status", 0.92
        p.slots["ability"] = next(
            w for w in ("markitdown", "docling", "rapidocr",
                        "trafilatura", "duckdb", "polars", "gitleaks",
                        "osv", "trivy", "omniparser", "indictrans",
                        "ffmpeg", "ocr") if w in low)
        return p

    # --- terminal (explicit) ---
    m = re.match(r"^(run|terminal|command|shell)\s*[:]\s*(.+)$",
                 clean, re.IGNORECASE) or re.match(
        r"^run command\s+(.+)$", clean, re.IGNORECASE)
    if m:
        p.intent, p.confidence = "terminal", 0.95
        p.slots["command"] = m.group(m.lastindex).strip()
        return p
    if re.search(r"\b(git status|git log|system info|"
                 r"disk space|kitni (ram|disk|battery)|battery "
                 r"(kitni|status|percent))\b", low):
        p.intent, p.confidence = "terminal", 0.9
        p.slots["command"] = (
            "git status" if "git status" in low else
            "git log --oneline -5" if "git log" in low else
            "__system_info__")
        return p

    # --- approvals ---
    if re.search(r"\b(approvals?|pending (approvals?|requests?)|"
                 r"approval (list|queue)|kya approve karna)\b", low) \
            and not re.search(r"\b(approve|deny|reject)\b", low):
        p.intent, p.confidence = "approval_list", 0.94
        return p
    m = re.search(
        r"\b(approve|allow|deny|reject|manzoor|नामंज़ूर|मंज़ूर)\b"
        r"(?:\s+(all|everything|sab|सब))?", low)
    if m and re.search(
            r"\b(approve|deny|reject|allow|manzoor)\b", low) and (
            "approval" in low or "approve" in low or "deny" in low
            or "reject" in low or re.search(
                r"\b(it|that|this|the|all|payment|request)\b", low)):
        p.intent, p.confidence = "approval_decide", 0.93
        p.slots["decision"] = (
            "deny" if m.group(1) in ("deny", "reject", "नामंज़ूर")
            else "approve")
        p.slots["all"] = bool(m.group(2))
        p.slots["always"] = bool(re.search(
            r"\b(always|hamesha|हमेशा)\b", low))
        idm = re.search(r"\b([0-9a-f]{12})\b", low)
        if idm:
            p.slots["approval_id"] = idm.group(1)
        idx = re.search(r"\b(first|second|third|pehla|dusra|"
                        r"teesra|1st|2nd|3rd|number ([0-9]+))\b", low)
        if idx:
            word = idx.group(1)
            p.slots["index"] = {
                "first": 0, "pehla": 0, "1st": 0, "second": 1,
                "dusra": 1, "2nd": 1, "third": 2, "teesra": 2,
                "3rd": 2}.get(word, int(idx.group(2)) - 1
                               if idx.group(2) else 0)
        # Selector words: "approve the payment one"
        sel = re.search(r"\b(?:the|that)\s+([a-z]+)\s+(?:one|"
                        r"approval|request)\b", low)
        if sel:
            p.slots["selector"] = sel.group(1)
        if p.slots["all"]:
            p.consequential = True
        return p

    # --- key status / test (never values) ---
    provider = next((v for k, v in PROVIDER_ALIASES.items()
                     if re.search(rf"\b{re.escape(k)}\b", low)), None)
    if re.search(r"\b(api key|keys?|provider)\b", low) and \
            re.search(r"\b(status|saved|set|configured|hai|"
                      r"lagi|check|test|working|chal rahi)\b", low):
        p.intent = "key_test" if re.search(
            r"\b(test|check karo|verify)\b", low) and provider \
            else "key_status"
        p.confidence = 0.94
        if provider:
            p.slots["provider"] = provider
        return p
    if re.search(r"\b(which|kaunse|kaun se) (models?|providers?)\b",
                 low):
        p.intent, p.confidence = "key_status", 0.9
        return p


    # --- natural questions answered from memory/clock (A-H1/D-H4) ---
    if re.search(r"^(tum kaun ho|तुम कौन हो|aap kaun ho|"
                 r"आप कौन हो)\??$", low):
        p.intent, p.confidence = "answer", 0.96
        p.slots["answer_intent"] = "identity"
        return p
    if re.search(r"(what time is it|abhi kitne baje|kitne baje hain|"
                 r"अभी कितने बजे|time kya hai|samay kya hai)", low):
        p.intent, p.confidence = "answer", 0.96
        p.slots["answer_intent"] = "time"
        return p
    if re.search(r"(aaj (ki )?date|today'?s date|aaj kya din|"
                 r"आज की तारीख|आज क्या दिन)", low):
        p.intent, p.confidence = "answer", 0.96
        p.slots["answer_intent"] = "date"
        return p
    _mq = None
    _m = re.match(r"^(?:who is|who's)\s+(.+?)\??$", clean, re.I)
    if _m and _m.group(1).lower() not in ("jarvis", "friday"):
        _mq = _m.group(1)
    _m = re.match(r"^(.+?)\s+(?:kaun hai|कौन है|kaun hain)\??$",
                  clean, re.I)
    if _m and _mq is None and "tum" not in low:
        _mq = _m.group(1)
    _m = re.match(
        r"^(?:what|when|where|which|mera|meri|मेरा|मेरी)\b.*\??$",
        clean, re.I)
    if _mq is None and _m and re.search(
            r"\b(my|mera|meri|मेरा|मेरी|मुझे)\b", low) and \
            not re.search(r"\b(open|send|delete|pay|book|download|"
                          r"remind|schedule|turn|browser|email)\b", low):
        _mq = clean.rstrip("?")
    # Stored-fact questions without "my": "when is the scholarship
    # deadline?", "what is the wifi name" -- personal-domain nouns
    # route to memory first; engine falls back honestly on no hits.
    if _mq is None and re.match(
            r"^(?:what|when|where|which)\b.*\??$", clean, re.I) and \
            re.search(r"\b(deadline|birthday|anniversary|address|"
                      r"password|wifi|favourite|favorite|meeting|"
                      r"appointment|exam|interview|flight|train|"
                      r"hotel|booking|phone number|email address)\b",
                      low) and not re.search(
            r"\b(open|send|delete|pay|book|download|remind|schedule|"
            r"search|google|check online)\b", low):
        _mq = clean.rstrip("?")
    if _mq is None and re.search(
            r"(का नाम क्या है|ka naam kya hai|name kya hai)", low):
        _mq = clean.rstrip("?")
    if _mq:
        p.intent, p.confidence = "memory_ask", 0.93
        p.slots["query"] = _mq.strip()
        p.slots["natural_question"] = True
        return p

    # --- memory ---
    m = re.match(
        r"^(?:please\s+)?(?:remember|yaad rakho|yaad rakhna|"
        r"note kar lo|note karo|याद रखो|नोट कर लो)\s*"
        r"(?:that|ki|कि)?\s*[:,-]?\s*(.+)$", clean, re.IGNORECASE)
    if m:
        p.intent, p.confidence = "memory_remember", 0.96
        p.slots["text"] = m.group(1).strip()
        if len(p.slots["text"]) < 3:
            p.needs = ["text"]
            p.ambiguous = "Kya yaad rakhun? What should I remember?"
        return p
    m = re.match(
        r"^(?:please\s+)?(?:forget|bhul jao|bhool jao|"
        r"yaad se hata do|भूल जाओ)\s*(?:that|ki)?\s*[:,-]?\s*(.+)$",
        clean, re.IGNORECASE)
    if m:
        p.intent, p.confidence, p.consequential = \
            "memory_forget", 0.96, True
        p.slots["query"] = m.group(1).strip()
        p.slots["everything"] = bool(re.search(
            r"\b(everything|all|sab|सब|poori memory)\b",
            p.slots["query"].lower()))
        return p
    if re.search(r"\b(what do you remember|kya yaad hai|"
                 r"memory (list|dikhao)|show (my )?memory)\b",
                 low) or "क्या याद है" in low:
        topic = re.sub(
            r".*?(?:about|baare mein|बारे में)\s+", "", clean,
            flags=re.IGNORECASE)
        p.intent, p.confidence = "memory_ask", 0.94
        p.slots["query"] = topic if topic != clean else ""
        return p
    m = re.search(
        r"\b(?:do you (?:know|remember)|tumhe yaad hai|"
        r"yaad hai kya)\b\s*(?:that\s+)?(.+?)\??$", clean,
        re.IGNORECASE)
    if m:
        p.intent, p.confidence = "memory_ask", 0.9
        p.slots["query"] = m.group(1).strip()
        return p


    # --- schedule edit / correction (A-H4) ---
    if re.search(r"\b(reminder|job)\b.*\b(kar do|change|badal|"
                 r"move|shift)\b", low) and re.search(
            r"([0-9]{1,2}\s*(baje|am|pm)|kal|parso|tomorrow)", low) \
            and not re.search(r"^\s*(remind|schedule)\b", low):
        p.intent, p.confidence = "schedule_edit", 0.93
        _sel = re.sub(r"\b(reminder|job|ko|kar do|change|badal do|"
                      r"move|shift|actually|instead|make|the)\b", "",
                      low)
        _sel = re.sub(r"\b(kal|parso|tomorrow|shaam|subah|raat|"
                      r"dopahar)\b", "", _sel)
        _sel = re.sub(r"[0-9]{1,2}(:[0-9]{2})?\s*(baje|am|pm)?", "",
                      _sel)
        p.slots["selector"] = " ".join(_sel.split())
        p.slots["when"] = parse_when(clean, now=now)
        return p

    # --- schedule list / cancel ---
    if re.search(r"\b(scheduled|jobs?|reminders?)\b", low) and \
            re.search(r"\b(list|show|dikhao|kya hai|batao|"
                      r"upcoming)\b", low):
        p.intent, p.confidence = "schedule_list", 0.94
        return p
    if re.search(r"\b(cancel|hata do|delete|band karo|रद्द)\b", low) \
            and re.search(r"\b(reminder|job|schedule|scheduled)\b",
                          low):
        p.intent, p.confidence, p.consequential = \
            "schedule_cancel", 0.93, True
        idm = re.search(r"\b([0-9a-f]{12})\b", low)
        if idm:
            p.slots["job_id"] = idm.group(1)
        sel = re.sub(
            r"\b(cancel|hata do|delete|band karo|reminder|job|"
            r"schedule|scheduled|the|wala|karo|kar do|वाला)\b", "", low).strip()
        p.slots["selector"] = sel
        return p

    # --- schedule / remind create ---
    if re.search(r"\b(remind|reminder|schedule|yaad dilana|"
                 r"yaad dila)\b", low) or "याद दिलाना" in low \
            or "शेड्यूल" in low or \
            re.search(r"\b(every day|daily|roz|हर दिन)\b.*\b"
                      r"(karna|karo|check|bhejo|open)\b", low):
        when = parse_when(clean, now=now)
        goal = _goal_from_schedule(clean)
        p.intent, p.confidence = "schedule_create", 0.95
        p.slots["goal"] = goal
        p.slots["when"] = when
        if when["kind"] == "ambiguous":
            p.needs.append("when")
            p.ambiguous = when["question"]
        elif when["kind"] == "none":
            p.needs.append("when")
            p.ambiguous = "Kab? When should I do this -- time batao?"
        if not goal or len(goal) < 3:
            p.needs.append("goal")
            p.ambiguous = (p.ambiguous + " " if p.ambiguous else "") \
                + "Kya remind/schedule karun?"
        toggle = _toggle_in(low)
        if "briefing" in low or "ब्रीफिंग" in low:
            # Briefing is composed from local state; it must not
            # inherit the browser toggle or a stripped goal.
            p.slots["goal"] = "morning briefing"
            p.slots["toggle"] = "proactive_scheduled"
        else:
            p.slots["toggle"] = toggle if toggle and toggle != \
                "proactive_scheduled" else "browser"
        return p

    # --- briefing (compose local state, never a GUI task) ---
    if re.search(r"\b(morning briefing|daily briefing|briefing|"
                 r"aaj ka (plan|summary)|din ka summary)\b", low) or \
            "ब्रीफिंग" in low:
        p.intent, p.confidence = "briefing", 0.94
        return p

    # --- preset / settings ---
    m = re.search(r"\b(cautious|balanced|limitless)\b", low)
    if m and re.search(r"\b(preset|autonomy|mode|kar do|set)\b", low):
        p.intent, p.confidence = "preset_set", 0.94
        p.slots["preset"] = m.group(1)
        if m.group(1) == "limitless":
            p.consequential = True
        return p
    m = re.match(r"^(?:call me|mera naam|मेरा नाम)\s+(.+?)(?:\s+"
                 r"(?:hai|rakho|kar do))?$", clean, re.IGNORECASE)
    if m and len(m.group(1).split()) <= 4:
        p.intent, p.confidence = "settings_set", 0.94
        p.slots.update(field="user_name",
                       value=m.group(1).strip().title())
        return p
    m = re.match(
        r"^(?:your name is|tumhara naam|assistant ka naam|"
        r"call yourself)\s+(.+?)(?:\s+(?:hai|rakho|kar do))?$",
        clean, re.IGNORECASE)
    if m:
        p.intent, p.confidence = "settings_set", 0.94
        p.slots.update(field="assistant_name",
                       value=m.group(1).strip().title())
        return p
    m = re.search(r"\bwake (?:phrase|word)\b.*?(?:to|rakho|kar do|"
                  r"hai)\s+['\"]?(.+?)['\"]?$", clean, re.IGNORECASE)
    if m:
        p.intent, p.confidence = "settings_set", 0.93
        p.slots.update(field="wake_phrase", value=m.group(1).strip())
        return p
    m = re.search(r"\b(?:language|bhasha|भाषा)\b.*?\b(english|hindi|"
                  r"marathi|hinglish)\b", low) or re.search(
        r"\b(hinglish|hindi|marathi|english)\s+(?:mein|me|"
        r"में)\s+(?:baat|bolo|jawab)", low)
    if m:
        p.intent, p.confidence = "settings_set", 0.93
        p.slots.update(field="language", value={
            "english": "en", "hindi": "hi", "marathi": "mr",
            "hinglish": "hinglish"}[m.group(1)])
        return p

    # --- toggles ---
    toggle = _toggle_in(low)
    on = re.search(r"\b(on|enable|chalu|chaalu|start karo|"
                   r"allow karo)\b", low) or \
        (re.search(r"चालू", low) and "फिर से" not in low)
    off = re.search(r"\b(off|disable|band|stop karo|"
                    r"mat use karo)\b", low) or re.search(
        r"बंद", low)
    level = re.search(r"\b(ask|notify|free|pooch|bata kar|"
                      r"bina pooche)\b", low)
    if toggle and (on or off or level) and re.search(
            r"\b(toggle|turn|kar do|karo|set|enable|disable|"
            r"chalu|band|चालू|बंद|on|off)\b", low):
        # Guard: "open gmail" is a task, not email toggle on.
        if not re.match(r"^(open|check|show|play)\b", low):
            p.intent, p.confidence = "toggle_set", 0.93
            p.slots["toggle"] = toggle
            if level and not (on or off):
                p.slots["level"] = {"ask": 1, "pooch": 1,
                                    "notify": 2, "bata kar": 2,
                                    "free": 3,
                                    "bina pooche": 3}[level.group(1)]
            else:
                p.slots["enabled"] = bool(on) and not bool(off)
                if on and off:
                    p.needs = ["enabled"]
                    p.ambiguous = (f"{toggle} on karun ya off? "
                                   "Both words mile.")
            if toggle == "shopping_payments" and \
                    p.slots.get("enabled"):
                p.consequential = True
            if toggle == "voice_listening" and \
                    p.slots.get("enabled"):
                p.consequential = True
            return p
    if (toggle and re.search(
            r"\b(is|hai kya|status|on hai|off hai)\b", low)) or \
            re.search(r"\b(toggles?|permissions?)\s+(status|list|"
                      r"dikhao|batao)\b", low):
        p.intent, p.confidence = "toggle_status", 0.92
        if toggle:
            p.slots["toggle"] = toggle
        return p

    # --- sign in / out (broker-backed, human lane for 2FA/CAPTCHA) ---
    m = re.search(
        r"\b(log ?in|sign ?in|login|signin)\b(?:\s+(?:to|into|on|me|"
        r"karo|kar do|karna))?\s*(?:to|into|on)?\s*"
        r"(gmail|google mail|google|instagram|insta|whatsapp|chatgpt|"
        r"github|[a-z0-9][a-z0-9 ._-]{1,40})?\s*$", low)
    if m and not re.search(r"\b(password|otp|code)\s*(is|hai|:)", low):
        service = (m.group(2) or "").strip()
        p.intent, p.confidence = "sign_in", 0.93
        p.slots["service"] = service
        if not service:
            p.needs = ["service"]
            p.ambiguous = "Kisme login karun? Gmail, Instagram, ya koi aur site?"
        return p
    m = re.search(
        r"\b(log ?out|sign ?out|logout|signout)\b(?:\s+(?:from|of|"
        r"karo|kar do))?\s*(?:from|of)?\s*"
        r"(gmail|google|instagram|insta|whatsapp|chatgpt|github)?\s*$",
        low)
    if m:
        p.intent, p.confidence = "sign_out", 0.93
        p.slots["service"] = (m.group(2) or "").strip()
        if not p.slots["service"]:
            p.needs = ["service"]
            p.ambiguous = "Kis se logout karun?"
        return p

    # --- escalation ---
    m = re.search(
        r"\b(ask|pooch|escalate|bhejo|send)\b.*\b(chatgpt|claude|"
        r"gemini|big ai|bade ai|gpt)\b\s*(?:ko|se|to)?\s*[:,-]?\s*"
        r"(.*)$", clean, re.IGNORECASE) or re.match(
        r"^escalate\s*[:,-]?\s*(.+)$", clean, re.IGNORECASE)
    if m:
        goal = (m.group(m.lastindex) or "").strip()
        p.intent, p.confidence = "escalation", 0.93
        p.slots["goal"] = goal
        p.slots["user_forced"] = True
        if not goal:
            p.needs = ["goal"]
            p.ambiguous = "Big AI se kya karwana hai?"
        return p
    if re.search(r"\b(generate|banao|make|create)\b.*\b(video|"
                 r"image|photo|tasveer)\b", low):
        p.intent, p.confidence = "escalation", 0.85
        p.slots["goal"] = clean
        p.slots["kind"] = "video_gen" if "video" in low \
            else "image_gen"
        return p

    # --- speak vs act fallback ---
    from friday.self_awareness import decide
    decision = decide(clean)
    if decision.mode == "answer":
        p.intent = "answer"
        p.confidence = 0.9
        p.slots["answer_intent"] = decision.intent
        return p
    if re.match(r"^(explain|describe|tell me about|samjhao|"
                r"batao)\b", low) and not re.search(
            r"\b(open|send|delete|pay|book|download)\b", low):
        p.intent, p.confidence = "answer", 0.85
        p.slots["answer_intent"] = "question"
        return p
    if clean.endswith("?") and not _CONSEQUENTIAL.search(low):
        p.intent, p.confidence = "answer", 0.75
        p.slots["answer_intent"] = "question"
        return p
    # Vague act commands need one clarification, not a blind task.
    if re.fullmatch(r"(do it|kar do|kuch karo|help karo|"
                    r"that thing|wo wala|वो वाला)", low):
        p.intent, p.confidence = "operator_task", 0.4
        p.needs = ["goal"]
        p.ambiguous = "Kya karun exactly? Thoda detail batao."
        return p
    _words = re.findall(r"[a-z\u0900-\u097f]+", low)
    _known = set("open close send email message book buy pay download "
                 "upload delete move rename create write code fix "
                 "search google play check organise organize install "
                 "run launch click type fill submit order gmail "
                 "whatsapp youtube maps file folder window volume "
                 "screenshot lock call show tell explain describe "
                 "karo karna hai mera meri mujhe tum aap please "
                 "the a an to in on for and or of with from at by "
                 "this that it is are was were be been have has "
                 "i you he she we they my your his her our their "
                 "me him them us what when where who why how".split())
    if not _words or (len(_words) <= 4 and
                      not any(w in _known or len(w) > 7
                              for w in _words)):
        p.intent, p.confidence = "answer", 0.6
        p.slots["answer_intent"] = "clarify_unknown"
        return p
    p.intent, p.confidence = "operator_task", 0.8
    p.slots["goal"] = clean
    return p
