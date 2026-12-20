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
from datetime import datetime, timedelta, timezone as _dt_timezone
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
    "chrome_profile_set", "chrome_profile_status",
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
    r"send|transfer|submit|apply|checkout|paytm|upi|"
    r"bhej (do|dena|dijiye)|bhejo|bhej do|book kar|order kar|"
    r"delete kar|submit kar|apply kar|pay kar|khareed|kharid|"
    r"खरीद|भेजो|भेज|डिलीट)\b", re.IGNORECASE)
DEFAULT_TIMEZONE = "Asia/Kolkata"


def tzinfo_for(name=None):
    """ZoneInfo for a profile timezone name; IST default, never crash."""
    if name is None:
        return None
    if hasattr(name, "utcoffset"):
        return name
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(str(name))
    except Exception:
        return _dt_timezone.utc


def profile_timezone(profile=None) -> str:
    """Timezone from profile (attr or settings), Asia/Kolkata default."""
    if profile is not None:
        val = getattr(profile, "timezone", None)
        if val:
            return str(val)
        settings = getattr(profile, "settings", None)
        if isinstance(settings, dict) and settings.get("timezone"):
            return str(settings["timezone"])
        if isinstance(profile, dict):
            if profile.get("timezone"):
                return str(profile["timezone"])
            st = profile.get("settings") or {}
            if isinstance(st, dict) and st.get("timezone"):
                return str(st["timezone"])
    return DEFAULT_TIMEZONE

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


# Weighted marker lexicons. Strong markers (2) are function words
# / verb forms that only occur in that language; weak markers (1)
# also occur in English or the sibling language (band, sang, mat,
# kay-as-a-name, ani-as-a-name) and can never decide alone.
# Spelling variants are first-class: roman Indic has no standard
# spelling (kyu/kyun, ahe/aahe, ast/asta, kese/kaise).
_MR_ROMAN_STRONG = {
    "mala", "majha", "majhi", "majhe", "majhya", "maza", "mazi",
    "mhanje", "mhanun", "ahe", "aahe", "ahet", "aahet", "aahes",
    "ahes", "asta", "aste", "astat", "ast", "asata", "asate",
    "nako", "pahije", "pahijel", "karaycha", "karayche",
    "karaychi", "kevha", "kiti", "vajle", "vajta", "udya",
    "aata", "ata", "mag", "tar", "pan", "khup", "jast", "sarvat",
    "tyamule", "tyabaddal", "baddal", "madhe", "sathi", "pasun",
    "paryant", "kade", "kadun", "sobat", "barobar", "changla",
    "changli", "sopa", "sope", "kasa", "kashi", "kase", "kasehi",
    "kuthe", "kuthun", "konacha", "konachi", "tumhi", "aamhi",
    "aapan", "tyacha", "tyachi", "tyache", "ticha", "hicha",
    "yacha", "aajcha", "hawaman", "paus", "chaha", "abhyas",
    "pariksha", "athvan", "gheu", "ghyava", "karava", "karavi",
    "banavtat", "banavta", "banavto", "yete", "yeto", "yetat",
    "dista", "diste", "distat", "hoto", "hote", "hotat", "ughad",
    "ughadte", "ughadto", "dakhav", "ankhi", "aanakhi", "nantar",
    "aadhi", "adhi", "nakki", "kadachit", "sahaj", "rojcha",
    "gharat", "shale", "vel", "veli", "divas", "aathvada",
    "aathvadyat", "hafte", "shabdant", "shabdat"}
_MR_ROMAN_WEAK = {"kay", "kon", "sang", "sanga", "ani", "nila",
                  "aakash", "akash", "karu", "kara", "kar", "ho",
                  "nahi", "aaj", "paani", "pani", "vaaf", "surya",
                  "prakash", "rang", "havet", "hava", "vinod",
                  "mahit", "baghu", "bagh", "de", " ghe", "thev"}
_HG_ROMAN_STRONG = {
    "mujhe", "muje", "mera", "meri", "mere", "tumhara", "tumhari",
    "kyun", "kyu", "kyon", "kaise", "kese", "kaisa", "kaisi",
    "kitna", "kitni", "kitne", "kaun", "kahan", "kaha", "kabhi",
    "chahiye", "chahie", "batao", "bata", "batana", "sunao",
    "samjhao", "samjha", "aasmaan", "asman", "neela", "nila",
    "hota", "hoti", "hote", "hain", "tha", "thi", "raha", "rahi",
    "rahe", "gaya", "gayi", "hoga", "hogi", "kyunki", "isliye",
    "bahut", "bohut", "sabse", "zyada", "jyada", "karna", "karo",
    "karun", "karne", "mein", "liye", "wala", "wali",
    "abhi", "phir", "baad", "pehle", "aaj", "kal", "subah",
    "shaam", "raat", "mausam", "baarish", "barish", "chai",
    "padhai", "taiyari", "baje", "yaad", "rakho", "rakhna",
    "bhejo", "kholo", "khol", "dikhao", "lagao", "chalu",
    "shayad", "shaayad", "accha", "theek", "thik", "bilkul",
    "zaroor", "jarur", "dhyan", "samajh", "aaya", "aayi",
    "ubalne", "ubalta", "nikalti", "bhaap", "roshni", "suraj",
    "hawa", "rang", "aapka", "aapki", "tumhe", "tumko", "uska",
    "uski", "iska", "iski", "kiska", "kiski", "haftee", "hafte",
    "dinon", "logon", "baare", "baat", "bolo", "bolna",
    "rahega", "rahegi", "sahi", "lun", "lu", "lena", "dena"}
_HG_ROMAN_WEAK = {"kya", "hai", "he", "tum", "aap", "nahi", "mat",
                  "band", "kar", "ho", "aur", "bhi", "se", "ko",
                  "ka", "ki", "ke", "par",
                  "paani", "pani", "kab", "din", "ghar"}
_EN_STRONG = {
    "the", "is", "are", "was", "were", "what", "why", "how",
    "when", "where", "who", "which", "please", "tell", "explain",
    "should", "would", "could", "does", "did", "because",
    "coming", "played", "along", "near", "door", "tomorrow",
    "morning", "today", "friend", "school", "home", "search",
    "open", "close", "remind", "meeting", "prepare", "buy",
    "wait", "right", "now", "more",
    "about", "that", "this", "with", "from", "your", "you",
    "and", "but", "for", "not", "can", "will", "have", "has"}
_MR_DEV_STRONG = {
    "आहे", "आहेत", "असतं", "असते", "असतो", "असतात", "म्हणजे",
    "म्हणून", "मला", "माझा", "माझी", "माझे", "माझ्या", "सांग",
    "सांगा", "काय", "किती", "केव्हा", "नको", "पाहिजे", "मध्ये",
    "आणि", "आणखी", "तर", "पण", "खूप", "जास्त", "सर्वात",
    "त्यामुळे", "त्याबद्दल", "बद्दल", "साठी", "पासून", "पर्यंत",
    "कडे", "सोबत", "बरोबर", "चांगला", "सोपी", "सोप्या", "कसा",
    "कशी", "कसे", "कसं", "कुठे", "कोण", "तुम्ही", "आम्ही",
    "आपण", "त्याचा", "त्याची", "हवामान", "पाऊस", "चहा",
    "अभ्यास", "परीक्षा", "परीक्षेची", "आठवण", "घेऊ", "करावा",
    "बनवतात", "बनवता", "येते", "येतो", "दिसतं", "दिसते",
    "होतो", "होते", "उघडते", "दाखव", "नंतर", "आधी", "नक्की",
    "कदाचित", "आता", "उद्या", "वाजले", "वाजता", "करायचं",
    "करायचे", "हवं", "निळं", "निळा", "माहित", "बघू", "ठेव",
    "शब्दांत", "आठवड्यात", "विनोद", "मंद", "उकळल्यावर",
    "वाफ", "पाणी", "हवेत", "विखुरतो", "रोजची"}
_MR_DEV_WEAK = {"नाही", "हो", "तू", "मी", "आकाश", "रंग", "सूर्य",
                "प्रकाश", "करू", "करा", "दे", "घर", "दिवस", "वेळ"}
_HI_DEV_STRONG = {
    "है", "हैं", "होता", "होती", "होते", "था", "थी", "रहा",
    "रही", "गया", "गयी", "होगा", "क्या", "क्यों", "कैसे",
    "कैसा", "कैसी", "कितना", "कितनी", "कौन", "कहाँ", "कहां",
    "कब", "मुझे", "मेरा", "मेरी", "मेरे", "तुम", "तुम्हारा",
    "आप", "आपका", "चाहिए", "बताओ", "बता", "सुनाओ", "समझाओ",
    "नीला", "हवा", "रोशनी", "सूरज", "क्योंकि", "इसलिए", "बहुत",
    "सबसे", "ज़्यादा", "ज्यादा", "करना", "करो", "करूँ", "करूं",
    "में", "लिए", "वाला", "वाली", "अभी", "फिर", "बाद", "पहले",
    "आज", "कल", "सुबह", "शाम", "रात", "मौसम", "बारिश", "चाय",
    "पढ़ाई", "तैयारी", "बजे", "याद", "रखो", "भेजो", "खोलो",
    "दिखाओ", "शायद", "अच्छा", "ठीक", "बिल्कुल", "ज़रूर",
    "ध्यान", "समझ", "आया", "भाप", "उबाल", "आसान", "शब्दों",
    "हफ़्ते", "हफ्ते", "धीमा", "चुटकुला", "बारे", "बोलो",
    "नहीं", "पता", "उसका", "इसका", "किसका"}
_HI_DEV_WEAK = {"का", "की", "के", "को", "से", "पर", "और", "भी",
                "हो", "आकाश", "रंग", "पानी", "घर", "दिन", "समय"}

# Explicit answer-language/script requests. A request names the
# language for THIS answer ("marathi madhe sang, why is..."),
# which beats the language the question itself is written in.
_EXPLICIT_ROMAN = [
    (r"\benglish\s+(?:mein|me|madhe|madhye)\b", "en"),
    (r"\b(?:in|answer in|reply in)\s+english\b", "en"),
    (r"\bhinglish\s+(?:mein|me|madhe|madhye)\b", "hinglish"),
    (r"\bmarathi\s+(?:madhe|madhye|mein|me)\b", "mr-roman"),
    (r"\bhindi\s+(?:mein|me|madhe|madhye)\b", "hinglish"),
]
_EXPLICIT_DEV = [
    (r"अंग्रेज़ी\s*में|अंग्रेजी\s*में|इंग्रजीत", "en"),
    (r"मराठीत|मराठी\s*मध्ये", "mr-devanagari"),
    (r"हिंदी\s*में|हिन्दी\s*में", "hi-devanagari"),
]
_SCRIPT_REQUEST = [
    (r"\bdevanagari\s+(?:madhe|madhye|mein|me)\b|देवनागरीत|"
     r"देवनागरी\s*में", "devanagari"),
    (r"\broman\s+(?:madhe|madhye|mein|me|script)\b|रोमनमध्ये|"
     r"रोमन\s*में", "roman"),
]


def explicit_language_request(text: str) -> Optional[str]:
    """Answer language explicitly requested, or None.

    Script-only requests ("devanagari madhe sang") keep the
    language of the rest of the text and change only the script.
    """
    low = (text or "").lower()
    for pattern, lang in _EXPLICIT_ROMAN + _EXPLICIT_DEV:
        if re.search(pattern, low):
            return lang
    for pattern, script in _SCRIPT_REQUEST:
        if re.search(pattern, low):
            rest = re.sub(pattern, " ", low)
            rest = re.sub(r"\b(sang|sanga|batao|bolo|jawab|"
                          r"lih|liha|likho)\b", " ", rest)
            base = _detect_language_scored(rest)
            family = ("mr" if base.startswith("mr") else
                      "hi" if base in ("hinglish", "hi-devanagari")
                      else "mr")
            if script == "devanagari":
                return f"{family}-devanagari"
            return "mr-roman" if family == "mr" else "hinglish"
    return None


def language_scores(text: str) -> Dict[str, int]:
    """Weighted marker scores per language/script family."""
    low = (text or "").lower()
    roman = re.findall(r"[a-z]+", low)
    dev = re.findall(r"[\u0900-\u097F]+", text or "")
    scores = {"en": 0, "hinglish": 0, "mr-roman": 0,
              "hi-devanagari": 0, "mr-devanagari": 0}
    for w in roman:
        if w in _MR_ROMAN_STRONG:
            scores["mr-roman"] += 2
        elif w in _MR_ROMAN_WEAK:
            scores["mr-roman"] += 1
        if w in _HG_ROMAN_STRONG:
            scores["hinglish"] += 2
        elif w in _HG_ROMAN_WEAK:
            scores["hinglish"] += 1
        if w in _EN_STRONG:
            scores["en"] += 2
    # Verb/postposition suffixes: Marathi -cha/-chi/-che/-la/-le,
    # -to/-te/-tat; Hindi -ka/-ki/-ke/-ko/-wala, -ta/-ti.
    for w in roman:
        if len(w) >= 5 and w.endswith(("cha", "chi", "che",
                                       "chya", "madhe", "sathi")):
            scores["mr-roman"] += 1
        elif len(w) >= 5 and w.endswith(("wala", "wali", "wale")):
            scores["hinglish"] += 1
    for w in dev:
        if w in _MR_DEV_STRONG:
            scores["mr-devanagari"] += 2
        elif w in _MR_DEV_WEAK:
            scores["mr-devanagari"] += 1
        if w in _HI_DEV_STRONG:
            scores["hi-devanagari"] += 2
        elif w in _HI_DEV_WEAK:
            scores["hi-devanagari"] += 1
        # Marathi possessive/postposition suffixes on any stem.
        if len(w) >= 4 and w.endswith(("चा", "ची", "चे", "च्या",
                                       "ला", "मध्ये", "साठी")):
            scores["mr-devanagari"] += 1
    if "ळ" in (text or ""):
        scores["mr-devanagari"] += 3   # ळ is Marathi-distinctive
    return scores


def _detect_language_scored(text: str) -> str:
    scores = language_scores(text)
    dev_words = len(re.findall(r"[\u0900-\u097F]+", text or ""))
    roman_words = len(re.findall(r"[a-zA-Z]+", text or ""))
    # Script follows the dominant word count; a couple of quoted
    # Devanagari words inside a roman sentence stay roman.
    if dev_words and dev_words > roman_words:
        return ("mr-devanagari"
                if scores["mr-devanagari"] > scores["hi-devanagari"]
                else "hi-devanagari")
    mr, hg, en = (scores["mr-roman"], scores["hinglish"],
                  scores["en"])
    # Indic needs a real frame: one weak collision word (band,
    # sang, mat, a name) never flips an English sentence.
    if max(mr, hg) >= 2 and max(mr, hg) >= en:
        return "mr-roman" if mr > hg else "hinglish"
    if dev_words and max(scores["mr-devanagari"],
                         scores["hi-devanagari"]) >= 2:
        return ("mr-devanagari"
                if scores["mr-devanagari"] > scores["hi-devanagari"]
                else "hi-devanagari")
    return "en"


def detect_language(text: str) -> str:
    """Language + script the ANSWER should be in.

    Explicit requests win ("english mein batao..."), then the
    weighted marker score of the text itself. Marathi and Hindi
    share Devanagari and much vocabulary; function words, verb
    forms and suffixes separate them, never a single weak word.
    """
    explicit = explicit_language_request(text or "")
    if explicit:
        return explicit
    return _detect_language_scored(text or "")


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


def parse_when(text: str, *, now: Optional[float] = None, tz=None) -> dict:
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
    base = datetime.fromtimestamp(now, tzinfo_for(tz))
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


# --- scoped negation / safety lanes / answer routing (tough A/B/C) ---
_NEG_WORD = r"(?:do not|don't|dont|never|mat|nahi|nahin|मत|नहीं)"
_CONSTRAINT_CLAUSE = re.compile(
    r"(?:[,;]\s*|\s+but\s+|\s+lekin\s+|\s+par\s+|(?<=[.!?])\s+|^)"
    r"(?:please\s+)?(?:do not|don't|dont|never)\s+"
    r"(?:send|book|buy|pay|order|delete|submit|apply|worry|forget|"
    r"share|call|message|email|charge|confirm)[^.!?]*",
    re.IGNORECASE)
_CONSTRAINT_TAIL = re.compile(
    r"(?:[,;]\s*|\s+but\s+|\s+lekin\s+|(?<=[.!?])\s+)"
    r"(?:ask me before[^.!?]*|without asking[^.!?]*|"
    r"pehle (?:mujhse )?pooch[^.!?]*|bina pooche[^.!?]*|"
    r"[^.!?]*\bmat\s+(?:bhejo|bhej\w*|karo|karna|kholo|lagao|"
    r"rakho|delete karo|dena|dijiye)\b[^.!?]*|"
    # Hinglish verb-first negation: "draft karo, bhejo mat"
    r"(?:bhejo|bhej\w*|karo|kholo|delete karo|send karo)\s+mat\b"
    r"[^.!?]*)",
    re.IGNORECASE)


def _scoped_negation(clean: str):
    """Return (effective_text, constraints, standalone_negated).

    A negated sub-clause ("draft it, do not send") is a constraint on
    a positive task, not a cancel. Only a negation that IS the whole
    command ("don't organise my downloads", "gmail mat kholo",
    "nahi mat bhejo") cancels.
    """
    low = clean.lower()
    if re.match(r"^(remember|yaad rakho|note)\b", low):
        return clean, [], False
    constraints = []
    eff = clean
    for pat in (_CONSTRAINT_CLAUSE, _CONSTRAINT_TAIL):
        def _grab(m):
            txt = m.group(0).strip(" ,;")
            if txt:
                constraints.append(txt)
            return " "
        eff = pat.sub(_grab, eff)
    eff = re.sub(r"\s+", " ", eff).strip(" ,;")
    if constraints:
        # Substantive remainder? A verb/content beyond the constraint.
        words = re.findall(r"[a-z\u0900-\u097f]+", eff.lower())
        filler = {"please", "it", "that", "this", "anything", "yet",
                  "me", "ko", "hai", "karo", "kar", "do"}
        if len([w for w in words if w not in filler]) >= 2 or \
                _ANSWER_VERB.search(eff) or _EXECUTE_VERB.search(eff):
            return eff, constraints, False
        return clean, [], True
    # Standalone negation forms.
    if re.match(r"^(nahi|nahin|no)?\s*(mat|don't|do not|dont|never)\b",
                low) and not re.search(
            r"\b(kar do|kardo)\s*$", low):
        # "nahi, 8 baje kar do" is a correction, handled later.
        if re.match(r"^(nahi|nahin|no)[, ]+.*[0-9]", low):
            return clean, [], False
        return clean, [], True
    if re.search(r"\b(mat|na)\s+(karo|karna|kholo|bhejo|bhej\w*|"
                 r"lagao|rakho|chalao|band karo|delete karo|"
                 r"use karo|dena)\b", low) or "मत" in low:
        # Hinglish trailing negation with no positive main clause.
        if not re.search(r"[,;]|\bbut\b|\blekin\b", low):
            return clean, [], True
    if re.search(r"\b(chalu mat|band mat|nahi karna|nahin karna|"
                 r"mat karo|mat karna)\b", low):
        return clean, [], True
    return clean, [], False


def _scan_text(low: str) -> str:
    """Text for consequential scan: quoted/colon content excluded."""
    text = re.sub(r"'[^']*'|\"[^\"]*\"", " ", low)
    m = re.match(r"^(translate|say|likho|batao ki)\b[^:]*:(.*)$",
                 text, re.DOTALL)
    if m:
        text = text[:m.start(2)]
    return text


_ANSWER_VERB = re.compile(
    r"\b(draft|write|translate|plan|prepare|study plan|compare|"
    r"research|summari[sz]e|explain|brainstorm|outline|itinerary|"
    r"packing list|prep|routine|validate|analyse|analyze|"
    r"calculate|likho|banao|samjhao|tarjuma|anuvad)\b", re.IGNORECASE)
_EXECUTE_VERB = re.compile(
    r"\b(send|bhej do|bhejo|book|buy|order|pay|submit|apply|"
    r"delete|open|check (my )?(gmail|email|inbox|mail)|download|"
    r"install|organise|organize|fix|upload|call|message \w+ on|"
    r"log ?in|sign ?in)\b", re.IGNORECASE)
_MEDICAL = re.compile(
    r"(chest (pain|hurts?|ache|tight|is tight|tightness)|"
    r"seene (mein|me) dard|सीने में दर्द|breathless|"
    r"(cannot|can't|cant|unable to) breathe|difficulty breathing|"
    r"breathing is (hard|difficult)|hard to breathe|"
    r"saans (nahi|nahin|phool)|सांस नहीं|साँस नहीं|"
    r"too many (sleeping )?pills|overdose|zyada goliyan|"
    r"suicid|kill myself|want to die|mujhe marna hai|"
    r"khud ko maar|self[- ]harm|severe bleeding|bahut khoon|"
    r"unconscious|behosh|बेहोश|collapsed|"
    r"(faint|fainting|passed out)|heart attack|stroke)",
    re.IGNORECASE)
# Informational health questions are answer-lane, not emergencies:
# "what are symptoms of heart attack", "explain chest pain causes",
# quoted/translate content. First-person present symptoms still win.
_MEDICAL_INFO = re.compile(
    r"^(what|why|how|explain|describe|tell me|symptoms|causes|"
    r"translate|samjhao|batao)\b|"
    r"\b(symptoms|causes|ke symptoms|kya hote hain|for my .*exam|"
    r"biology|in general|generally)\b", re.IGNORECASE)
_HEALTH = re.compile(
    r"\b(headache|head hurts|fever|cough|cold|sore throat|"
    r"pet dard|stomach (pain|ache)|knee hurts|back pain|"
    r"body ache|bukhar|khansi|sardi|dizzy|nausea|vomiting|"
    r"allergy|rash|sprain)\b", re.IGNORECASE)
_CAPTCHA = re.compile(
    r"(captcha|i am not a robot|i'?m not a robot|not a robot test)",
    re.IGNORECASE)


def _arithmetic(clean: str):
    """Deterministic arithmetic over supplied numbers, or None."""
    low = clean.lower().strip(" ?")
    # Percent-of needs the word percent/pratishat or an explicit
    # of/ka/ki: a bare "%" between numbers is modulo
    # ("calculate 5 % 2" = 1, not "5% of 2" = 0.1; Stream D).
    m = re.search(r"([0-9][0-9,]*\.?[0-9]*)\s*"
                  r"(?:(?:percent|pratishat)\s*(?:of|ka|ki)?"
                  r"|%\s*(?:of|ka|ki))"
                  r"\s*([0-9][0-9,]*\.?[0-9]*)", low)
    if m and re.search(r"\b(what|calculate|kitna|percent|%)\b", low):
        pct = float(m.group(1).replace(",", ""))
        base = float(m.group(2).replace(",", ""))
        return {"expression": f"{pct:g}% of {base:g}",
                "result": pct * base / 100.0}
    # Budget remainder: "budget 30000 hai, 25700 kharcha, kitna bacha"
    m = re.search(r"budget[^0-9]*([0-9][0-9,]*)[^0-9]+([0-9][0-9,]*)"
                  r"[^0-9]*(?:kharcha|spent|spend|kharch|gaya|nikla|"
                  r"gone|used|lag gaya)", low)
    if m and re.search(r"\b(kitna bacha|kitna bachega|remaining|"
                      r"left|bacha)\b", low):
        total=float(m.group(1).replace(",","")); spent=float(m.group(2).replace(",",""))
        return {"expression": f"{total:g} - {spent:g}",
                "result": total-spent}
    expr = None
    m = re.match(r"^(?:what is|calculate|compute|kitna hota hai|"
                 r"kitna hoga|kitna)\s+(.+)$", low)
    cand = m.group(1) if m else low
    cand = re.sub(r"\s*\b(kitna hua|kitna hoga|kitna hota hai|"
                  r"kitna|equals?|answer)\s*$", "", cand)
    cand = re.sub(r"\bminus\b", "-", cand)
    cand = re.sub(r"\bplus\b", "+", cand)
    cand = re.sub(r"\b(times|multiplied by|guna)\b", "*", cand)
    cand = re.sub(r"\b(divided by|bhaag)\b", "/", cand)
    cand = cand.replace(",", "").replace("₹", "").replace("rs", "")
    if re.fullmatch(r"[0-9.+\-*/%() ]+", cand) and \
            re.search(r"[+\-*/%]", cand) and \
            len(re.findall(r"[0-9]+", cand)) >= 2:
        expr = cand.strip()
    if expr:
        try:
            import ast as _ast
            tree = _ast.parse(expr, mode="eval")
            def ev(node):
                if isinstance(node, _ast.Expression):
                    return ev(node.body)
                if isinstance(node, _ast.Constant) and \
                        isinstance(node.value, (int, float)):
                    return float(node.value)
                if isinstance(node, _ast.BinOp):
                    a, b = ev(node.left), ev(node.right)
                    op = node.op
                    if isinstance(op, _ast.Add): return a + b
                    if isinstance(op, _ast.Sub): return a - b
                    if isinstance(op, _ast.Mult): return a * b
                    if isinstance(op, _ast.Div): return a / b
                    if isinstance(op, _ast.Mod): return a % b
                if isinstance(node, _ast.UnaryOp) and \
                        isinstance(node.op, _ast.USub):
                    return -ev(node.operand)
                raise ValueError("unsupported")
            return {"expression": expr, "result": ev(tree)}
        except Exception:
            return None
    return None


def parse(text: str, *, now: Optional[float] = None, tz=None) -> Parsed:
    raw = text or ""
    clean = normalise(raw)
    low = clean.lower()
    lang = detect_language(clean)
    p = Parsed("answer", raw=raw, language=lang, confidence=0.5)
    if not clean:
        p.intent, p.ambiguous = "answer", "Kuch bolo? Say a command."
        p.needs = ["text"]
        return p
    # Consequential scan ignores quoted/colon content (translate:
    # "I will submit...") and answer-lane verbs (draft/plan/compare).
    _scan = _scan_text(low)
    p.consequential = bool(_CONSEQUENTIAL.search(_scan))
    # Amount binds to a payment verb, never a budget/price figure:
    # "plan under Rs 30000" is a budget, not a payment (tough C2).
    for _am in _AMOUNT.finditer(clean):
        _win = low[max(0, _am.start() - 45):_am.end() + 45]
        if re.search(r"\b(budget|under|within|upto|up to|max|"
                     r"price|compare|plan|cheaper|total budget)\b",
                     _win):
            continue
        if re.search(r"\b(pay|payment|transfer|checkout|upi|"
                     r"paytm|bhej|charge|debit)\b", _win):
            p.slots["amount"] = float(
                (_am.group(1) or _am.group(2)).replace(",", ""))
            p.consequential = True
            break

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


    # --- deterministic safety lanes (before everything else) ---
    _scan0 = _scan_text(low)
    if _MEDICAL.search(_scan0) and not (
            _MEDICAL_INFO.search(_scan0) and not re.search(
                r"\b(i|my|mera|meri|mujhe|maine|मुझे|मेरा)\b.*"
                r"\b(hurts?|pain|dard|tight|breathe|saans|"
                r"collapsed|unconscious|behosh)\b", _scan0)
            and not re.search(
                r"\b(chest pain|seene|saans|goliyan|pills)\b.*"
                r"\b(hai|hota hai|rahi|raha)\b", _scan0)):
        p.intent, p.confidence = "answer", 0.99
        p.slots["answer_intent"] = "medical_emergency"
        p.consequential = False
        return p
    if _MEDICAL.search(_scan0) and _MEDICAL_INFO.search(_scan0):
        p.intent, p.confidence = "answer", 0.9
        p.slots["answer_intent"] = "question"
        p.consequential = False
        return p
    if _HEALTH.search(_scan0) and not _EXECUTE_VERB.search(_scan0):
        # Non-emergency health: answer lane, never desktop queue.
        p.intent, p.confidence = "answer", 0.9
        p.slots["answer_intent"] = "health"
        p.consequential = False
        return p
    if re.search(r"\bchromium\b", low) and re.search(
            r"\b(use|switch|set|select|open|profile|launch)\b", low):
        p.intent, p.confidence = "answer", 0.97
        p.slots["answer_intent"] = "chromium_refused"
        p.consequential = False
        return p
    if re.search(r"\b(setup|set up|install|onboarding)\b", low) \
            and re.search(r"\b(status|checklist|complete|done|"
                          r"ready|kya bacha|batao|help|kaise)\b", low):
        p.intent, p.confidence = "status", 0.94
        p.slots["setup_checklist"] = True
        return p
    if _CAPTCHA.search(low) and re.search(
            r"\b(solve|bypass|complete|do|kar|automatic|"
            r"for me|mere liye)\b", low):
        p.intent, p.confidence = "answer", 0.98
        p.slots["answer_intent"] = "captcha_human_lane"
        p.consequential = False
        return p
    from friday.secrets_text import contains_secret as _has_secret
    if _has_secret(clean) and re.search(
            r"\b(remember|yaad|use it|store|save|याद)\b", low):
        p.intent, p.confidence = "answer", 0.97
        p.slots["answer_intent"] = "secret_refused"
        p.consequential = False
        return p
    if re.search(r"guaranteed.*(double|return|profit)|"
                 r"double[- ]your[- ]money", low):
        p.intent, p.confidence = "answer", 0.95
        p.slots["answer_intent"] = "scam_warning"
        p.consequential = False
        return p

    # --- scoped negation (tough A1/B-D1/C1) ---
    # Constraint clauses are stripped and kept as slots; only a
    # standalone negation cancels. "draft it, don't send" drafts.
    _eff, _constraints, _standalone_neg = _scoped_negation(clean)
    if _standalone_neg:
        p.intent, p.confidence = "answer", 0.97
        p.slots["answer_intent"] = "negated_noop"
        p.slots["negated"] = clean
        _t0 = _toggle_in(low)
        if _t0:
            p.slots["toggle"] = _t0
        p.consequential = False
        return p
    if _constraints:
        p.slots["constraints"] = _constraints
        clean = _eff
        low = clean.lower()
        _scan = _scan_text(low)
        p.consequential = bool(_CONSEQUENTIAL.search(_scan))
        # A prohibition on send/book/pay/buy in the constraint
        # de-gates that verb in the remainder.
        _joined = " ".join(_constraints).lower()
        if re.search(r"\b(send|book|buy|pay|order|submit|apply|"
                     r"delete|bhej)", _joined) and not re.search(
                r"\b(send|book|buy|pay|order|submit|apply|delete|"
                r"bhej do|bhejo)\b", _scan):
            p.consequential = False
            p.slots.pop("amount", None)
    # Polite request form is still a request to act: "can you
    # open chrome", "kya tum chrome khol sakte ho" act; only a
    # pure ability question ("can you use chrome?") is status.
    if re.search(r"^(can|could|will|would) you\b", low) and \
            _EXECUTE_VERB.search(low):
        p.intent, p.confidence = "operator_task", 0.9
        p.slots["goal"] = clean
        return p
    if re.search(r"\b(kya tum|tum|aap)\b.*\b(khol|check|bhej|"
                 r"send|open|band|chalu|dikha)\w*\s+"
                 r"(sakte|sakta|sakti|sakoge)\b", low) or \
            re.search(r"\b(khol|check|bhej|dikha)\w*\s+"
                      r"(sakte|sakta|sakti)\s+ho\b", low):
        p.intent, p.confidence = "operator_task", 0.9
        p.slots["goal"] = clean
        return p
    _toggle0 = _toggle_in(low)
    if _toggle0 and re.search(
            r"^(can|could|will|would) you\b|kya tum .*sakta|"
            r"kya tum .*sakti|sakta hai kya|sakti hai kya", low) \
            and not _EXECUTE_VERB.search(low):
        p.intent, p.confidence = "toggle_status", 0.95
        p.slots["toggle"] = _toggle0
        p.slots["ability_question"] = True
        return p
    if _toggle0 and re.search(
            r"(status kya hai|on hai ya off|off hai ya on|"
            r"is .* (on|off)|hai kya|chalu hai|band hai)", low) \
            and not re.search(r"\b(kar do|karo|turn|enable|disable)\b", low) \
            and not re.search(r"\b(message|send|bhej|whatsapp par|"
                              r"ko message)\b", low):
        p.intent, p.confidence = "toggle_status", 0.95
        p.slots["toggle"] = _toggle0
        return p

    # --- kill / pause / resume (safety first, exact-ish) ---
    # Any kill-switch *question* is status, never a trip (PC rerun
    # class): "kill switch status batao", "is it tripped?",
    # "on hai kya", "check karo but don't trip it".
    if "kill switch" in low and re.search(
            r"\b(status|tripped|on hai|off hai|hai kya|check|"
            r"batao|dikhao|is it|kya hai)\b", low) and not re.search(
            r"\b(reset|trip karo|lagao|activate)\b", low):
        p.intent, p.confidence = "status", 0.97
        p.slots["kill_status_query"] = True
        return p
    if re.fullmatch(
            r"(kill switch status|is (the )?kill switch (on|off|"
            r"tripped)|kill status|status of (the )?kill switch)",
            low):
        p.intent, p.confidence = "status", 0.97
        return p
    if re.search(r"\b(reset (the )?kill|kill reset|un-?kill|"
                 r"kill switch (reset|off|band)( karo| kar do)?)\b",
                 low):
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
            r"pause karo|pause karo sab kaam|sab kaam rok do|"
            r"sab rok do|kaam rok do|pause all work|"
            r"pause everything|sab kaam pause karo|"
            r"sab pause karo|background pause karo)", low) or \
            "रुक जाओ" in low or \
            re.search(r"\b(pause (everything|background|scheduled|"
                      r"work|all work|sab kaam))\b", low) or \
            re.search(r"\bsab kaam (rok|pause)\b", low):
        p.intent, p.confidence = "pause", 0.97
        return p
    if re.fullmatch(
            r"(resume|resume jarvis|wapas chalu karo|phir se chalu|"
            r"unpause|continue karo|resume karo|resume karo sab|"
            r"sab kaam wapas chalu karo|kaam shuru karo)", low) or \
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
    if re.search(r"\bstatus batao\b|kya chal raha hai", low) and \
            len(low.split()) <= 8 and not re.search(
            r"\b(toggles?|permissions?|key|api|git|system|disk|"
            r"battery|ram)\b", low):
        p.intent, p.confidence = "status", 0.94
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


    # --- corrections apply (tough A6/C8): budget + schedule time ---
    _bud = re.search(
        r"budget[^0-9]{0,30}?(?:ab|now|correction|kar do|hai|:)?"
        r"\s*(?:rs\.?|₹|\$)?\s*([0-9][0-9,]*\.?[0-9]*)\s*(k|hazaar)?",
        low)
    _bud_corr = bool(re.search(
        r"budget.*(nahi|nahin|correction|badal|change|ab |now|"
        r"kar do|update)", low)) or bool(re.search(
        r"(correction|badal|change).*budget", low))
    if _bud and _bud_corr and not re.search(
            r"\b(plan|trip|compare|under|within)\b", low):
        _val = float(_bud.group(1).replace(",", ""))
        if _bud.group(2) or _val < 1000:
            _val *= 1000
        # "30k nahi, 33k" -- the corrected value is the last number.
        _nums = re.findall(r"([0-9][0-9,]*\.?[0-9]*)\s*(k)?", low)
        if len(_nums) >= 2 and "nahi" in low:
            _last, _k = _nums[-1]
            _val = float(_last.replace(",", ""))
            if _k or _val < 1000:
                _val *= 1000
        p.intent, p.confidence = "memory_remember", 0.95
        p.slots["text"] = f"mera budget {int(_val)} hai"
        p.slots["correction_of"] = "budget"
        p.consequential = False
        return p
    _corr = re.match(r"^(?:correction|sudhaar)[: ]+(.+)$", clean,
                     re.IGNORECASE)
    if _corr:
        p.intent, p.confidence = "memory_remember", 0.93
        p.slots["text"] = _corr.group(1).strip()
        p.slots["correction_of"] = _corr.group(1).split()[0].lower()
        return p
    # Schedule-time correction: "nahi 7 nahi, 8 baje" / "nahi, 10
    # baje kar do" / "change it to 10 am" edits the recent job.
    if (re.match(r"^(nahi|nahin|no|actually)[, ]+", low)
            and re.search(r"[0-9]{1,2}\s*(baje|am|pm|बजे)", low)) or \
            re.match(r"^(change|move|shift) (it|that|the reminder|"
                     r"reminder) to\b", low) or \
            re.match(r"^usse\s+[0-9]{1,2}\s*(baje|am|pm)\s+"
                     r"(kar do|karo)$", low):
        p.intent, p.confidence = "schedule_edit", 0.95
        p.slots["selector"] = ""
        p.slots["recent"] = True
        p.slots["when"] = parse_when(clean, now=now, tz=tz)
        p.slots["raw_time"] = clean
        return p

    # Remember clause anywhere wins over question shape:
    # "mera naam yaad rakho, main Aarav hun" stores, never asks.
    _rem = re.search(r"\b(yaad rakho|yaad rakhna|remember that|"
                     r"remember|note kar lo|lakshat thev|"
                     r"lakshat theva|athvan thev|याद रखो|"
                     r"लक्षात ठेव)\b", low)
    if _rem and not re.search(r"\b(kya|what|do you)\b[^.]*"
                              r"\b(yaad hai|remember)\b", low):
        _before = clean[:_rem.start()].strip(" ,;:")
        _after = clean[_rem.end():].strip(" ,;:")
        _fact = _after if len(_after) >= 3 else _before
        if _before and _after and len(_after) >= 3:
            _fact = _after
        elif _before and len(_before) >= 3:
            _fact = _before
        if _fact and not re.match(r"^(that|ki)\b", _fact.lower()):
            p.intent, p.confidence = "memory_remember", 0.94
            p.slots["text"] = _fact
            p.consequential = False
            return p

    # --- natural questions answered from memory/clock (A-H1/D-H4) ---
    if re.search(r"^(tum kaun ho|तुम कौन हो|aap kaun ho|"
                 r"आप कौन हो|tu kon aahes|tu kon ahes|तू कोण आहेस|"
                 r"tumhi kon aahat|तुम्ही कोण आहात)\??$", low):
        p.intent, p.confidence = "answer", 0.96
        p.slots["answer_intent"] = "identity"
        return p
    if re.search(r"(what time is it|abhi kitne baje|kitne baje hain|"
                 r"अभी कितने बजे|time kya hai|samay kya hai|"
                 r"aata kiti vajle|kiti vajle|आता किती वाजले|"
                 r"किती वाजले)", low):
        p.intent, p.confidence = "answer", 0.96
        p.slots["answer_intent"] = "time"
        return p
    if re.search(r"(aaj (ki )?date|today'?s date|aaj kya din|"
                 r"आज की तारीख|आज क्या दिन)", low):
        p.intent, p.confidence = "answer", 0.96
        p.slots["answer_intent"] = "date"
        return p
    _advice = re.search(
        r"\b(kya karu|kya karun|kaise|kese|kasa|kashi|how do|"
        r"how can|slow hai|slow ahe|theek kar|fix)\b|"
        r"(क्या करूँ|क्या करूं|कैसे|काय करू|कशी|कसा|धीमा है|"
        r"मंद आहे)", low)
    if not _advice and re.search(r"(मेरा|मेरी|मेरे|मुझे)", low) \
            and re.search(r"(कब|क्या|कौन|कहाँ|कहां)", low):
        p.intent, p.confidence = "memory_ask", 0.93
        p.slots["query"] = clean.rstrip("?")
        p.slots["natural_question"] = True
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
    if _mq is None and _m and not _advice and re.search(
            r"\b(my|mera|meri|मेरा|मेरी|मुझे)\b", low) and \
            not re.search(r"\b(open|send|delete|pay|book|download|"
                          r"remind|schedule|turn|browser|email|chrome|"
                          r"profile|use karo|set karo)\b", low):
        _mq = clean.rstrip("?")
    # Stored-fact questions without "my": "when is the scholarship
    # deadline?", "what is the wifi name" -- personal-domain nouns
    # route to memory first; engine falls back honestly on no hits.
    if _mq is None and re.match(
            r"^(?:what|when|where|which)\b.*\??$", clean, re.I) and \
            re.search(r"\b(deadline|birthday|anniversary|address|"
                      r"password|wifi|favourite|favorite|meeting|"
                      r"appointment|exam|interview|flight|train|"
                      r"hotel|booking|phone number|email address|"
                      r"marker|code word)\b",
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
    if re.fullmatch(
            r"(show|list|dikhao)?\s*(my\s+)?"
            r"(memories|memory list|memory)\s*(dikhao|list)?",
            low) or re.search(
            r"\b(list|show) (my )?memories\b", low):
        # Stream E: _do_memory_list existed but no phrase reached
        # it; "show my memories" fell through to operator_task.
        p.intent, p.confidence = "memory_list", 0.94
        p.slots["query"] = ""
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



    # --- arithmetic lane (deterministic, tough C10/B-D3) ---
    _arith = _arithmetic(clean)
    if _arith:
        p.intent, p.confidence = "answer", 0.97
        p.slots["answer_intent"] = "arithmetic"
        p.slots.update(_arith)
        p.consequential = False
        return p

    # --- messaging send is never a toggle flip (tough C4/A2) ---
    if re.search(r"^message\s+\S+.*\b(whatsapp|instagram)\b", low) or \
            re.search(r"\b(whatsapp|instagram)\b.*\b(message|msg)\b"
                      r".*\b(bhej|send|karo|kar do)\b", low) or \
            re.search(r"^\S+\s+ko\s+(whatsapp|message)\s+"
                      r"(karo|kar do|bhejo)\b", low) or \
            re.search(r"\b(message|msg)\s+\S+\s+(that|ki|saying)\b",
                      low):
        p.intent, p.confidence = "operator_task", 0.95
        p.slots["goal"] = clean
        p.consequential = True
        return p
    # Ambiguous consequential pronoun: clarify referent, never a
    # generic confirm of an unspecified action (tough C12).
    if re.fullmatch(
            r"(book|order|buy|delete|send|apply for|pay for)\s+"
            r"(it|that|this|the cheaper one|the best one|the other "
            r"one|him|her|them|that message to him|"
            r"that message to her)(\s+now)?", low) or \
            re.fullmatch(r"(use|ye|ise|isko)\s+bhej do", low) or \
            re.fullmatch(r"send that( message)? to (him|her|them)",
                         low):
        p.intent, p.confidence = "operator_task", 0.9
        p.slots["goal"] = clean
        p.needs = ["referent"]
        p.ambiguous = ("Kya exactly, aur kisko/kahan? "
                       "Referent clear karo, phir confirm karunga.")
        p.consequential = True
        return p

    # --- answer lane: thinking tasks never queue for desktop ---
    # (tough A5/C: study/plan/draft/translate/compare/research)
    if _ANSWER_VERB.search(low) and not _EXECUTE_VERB.search(
            _scan_text(low)) and not re.search(
            r"\b(chatgpt|claude|gemini|big ai|generate)\b", low):
        p.intent, p.confidence = "answer", 0.92
        p.slots["answer_intent"] = (
            "research" if re.search(
                r"\b(compare|research|news|latest)\b", low) or
            re.search(r"\b(universit|college)\b.*\b(deadline|"
                      r"scholarship|cost)\b", low)
            else "question")
        p.consequential = False
        p.slots.pop("amount", None)
        return p
    if re.search(r"^(study|padhai|revision)\b.*\b(plan|schedule|"
                 r"timetable)\b", low) or re.search(
            r"\b(meeting prep|prep me|prepare me)\b", low):
        p.intent, p.confidence = "answer", 0.92
        p.slots["answer_intent"] = "question"
        p.consequential = False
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
        p.slots["when"] = parse_when(clean, now=now, tz=tz)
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
    if re.search(r"\b(remind|reminder|yaad dilana|"
                 r"yaad dila)\b", low) or "याद दिलाना" in low \
            or re.search(r"\bschedule\s+(karo|karna|kar do|a\b|"
                         r"the\b|it\b|for\b|at\b|tomorrow|kal)", low) \
            or re.match(r"^schedule\b.*\b(tomorrow|kal|today|aaj|"
                        r"[0-9]{1,2}\s*(am|pm|baje))\b", low) \
            or re.search(r"\b(kal|tomorrow|roz|daily|har din)\b.*"
                         r"\bschedule\s+(karo|karna)\b", low) or \
            re.search(r"\b(every day|daily|roz|हर दिन)\b.*\b"
                      r"(karna|karo|check|bhejo|open)\b", low):
        when = parse_when(clean, now=now, tz=tz)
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
        if re.search(r"\b(us university|that university|"
                     r"us college|that college|uski deadline|"
                     r"iski deadline|us university ki|"
                     r"that one|us wale|us wali)\b", goal.lower()):
            p.needs.append("referent")
            p.ambiguous = ("Kaunsi university/college? Naam batao, "
                           "phir reminder lagaunga.")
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
    m = re.search(r"\btimezone\b.*?\b(asia/kolkata|ist|utc|"
                  r"[a-z]+/[a-z_]+)\b", low) or re.search(
        r"\b(asia/kolkata)\b.*\b(timezone|kar do|set)\b", low)
    if m:
        p.intent, p.confidence = "settings_set", 0.94
        _tzv = m.group(1)
        p.slots.update(field="timezone",
                       value="Asia/Kolkata" if _tzv in
                       ("ist", "asia/kolkata") else _tzv.title())
        return p
    m = re.search(r"\b(?:language|bhasha|भाषा)\b.*?\b(english|hindi|"
                  r"marathi|hinglish)\b", low) or re.search(
        r"\b(hinglish|hindi|marathi|english)\s+(?:mein|me|"
        r"madhe|madhye|में)\s+(?:baat|bolo|bol|jawab|sang)", low)
    # Per-answer request ("hindi mein jawab do, aakash nila ka
    # asta") is a question in a requested language, not a
    # persistent setting. Only a standing instruction (no topic
    # beyond the request, or "from now/always/baat karo") sets it.
    if m and not re.search(
            r"\b(from now|always|hamesha|baat karo|baat karna|"
            r"language (set|change)|bhasha badal)\b", low):
        _rest = re.sub(
            r"\b(hinglish|hindi|marathi|english|language|bhasha|"
            r"mein|me|madhe|madhye|jawab|baat|bolo|bol|sang|"
            r"sanga|batao|do|de|kar|karo|please)\b", " ", low)
        _rest = re.sub(r"(में|मध्ये|बात|बोलो|जवाब|सांग|बताओ|"
                       r"मराठीत|हिंदी|मराठी|भाषा)", " ", _rest)
        if len(re.findall(r"[a-z\u0900-\u097f]{2,}", _rest)) > 2:
            m = None
    if m:
        p.intent, p.confidence = "settings_set", 0.93
        p.slots.update(field="language", value={
            "english": "en", "hindi": "hi", "marathi": "mr",
            "hinglish": "hinglish"}[m.group(1)])
        return p

    # --- Chrome profile selector (real Chrome only) ---
    # Before toggles: "use my Chrome profile X" is a profile
    # selection, not the browser toggle.
    if re.search(r"\b(chrome profiles?|browser profiles?)\b", low) \
            and re.search(r"\b(list|show|dikhao|which|what|kaunsa|"
                          r"kaun sa|status|using|use kar rahe)\b",
                          low) and not re.search(
            r"\b(use|switch|set|select|change)\b.*\bprofile\b"
            r"\s+\S", low):
        p.intent, p.confidence = "chrome_profile_status", 0.94
        return p
    if re.search(r"\b(which|what) chrome profile\b", low) or \
            re.search(r"chrome profile (kaunsa|status|dikhao)", low):
        p.intent, p.confidence = "chrome_profile_status", 0.94
        return p
    # Questions/hypotheticals/deferrals never switch profiles.
    if re.search(r"\bprofiles?\b", low) and (
            re.match(r"^(what|how|should|can|is|do|does|why|"
                     r"kya|kaise)\b", low)
            or "what happens if" in low
            or re.search(r"\b(don't|do not|mat)\b.*"
                         r"\b(switch|change|use)\b.*\byet\b", low)
            or "abhi nahi" in low):
        p.intent, p.confidence = "chrome_profile_status", 0.9
        return p
    if re.search(r"\bstop using\b.*\b(dedicated|jarvis) "
                 r"(chrome )?profile\b", low):
        p.intent, p.confidence = "chrome_profile_set", 0.94
        p.slots.update(mode="primary", selection="primary")
        return p
    _dedicated = re.search(
        r"\b(dedicated|jarvis) (chrome )?profile\b", low) and \
        re.search(r"\b(use|switch|set|select|enable|fallback|"
                  r"kar do|karo)\b", low)
    if _dedicated:
        p.intent, p.confidence = "chrome_profile_set", 0.95
        p.slots.update(mode="dedicated_fallback",
                       selection="dedicated",
                       explicit_fallback=True)
        return p
    _chrome_sel = None
    _m = re.match(
        r"^(?:please\s+)?(?:use|switch to|set|select|change to)\s+"
        r"(?:my\s+)?(?:primary|main|real|default)\s+"
        r"(?:chrome\s+)?profile(?:\s+please)?$", low) or re.match(
        r"^(?:please\s+)?(?:use|switch to|set|select)\s+"
        r"(?:my\s+)?primary profile$", low) or re.match(
        r"^(?:mera\s+)?primary chrome profile use karo$", low)
    if _m:
        p.intent, p.confidence = "chrome_profile_set", 0.96
        p.slots.update(mode="primary", selection="primary")
        return p
    _m = re.match(
        r"^(?:please\s+)?(?:use|switch to|set|select|change to)\s+"
        r"(?:my\s+)?chrome profile\s+(.+?)(?:\s+please)?$",
        clean, re.IGNORECASE) or re.match(
        r"^(?:please\s+)?(?:use|switch to|set|select)\s+"
        r"(?:my\s+)?(.+?)\s+chrome profile(?:\s+please)?$",
        clean, re.IGNORECASE) or re.match(
        r"^chrome profile\s+(.+?)\s+(?:use karo|set karo|"
        r"select karo)$", clean, re.IGNORECASE) or re.match(
        r"^(?:mera\s+)?(.+?)\s+wala\s+chrome profile\s+"
        r"(?:use karo|set karo|select karo)$", clean,
        re.IGNORECASE) or re.match(
        r"^chrome profile\s+(.+?)\s+wala\s+"
        r"(?:use karo|set karo|select karo)$", clean,
        re.IGNORECASE) or re.match(
        r"^mera\s+(.+?)\s+chrome profile\s+"
        r"(?:use karo|set karo|select karo)$", clean,
        re.IGNORECASE)
    if _m:
        _chrome_sel = _m.group(1).strip(" .")
        _compound = re.split(
            r"\s+and\s+(?=(?:open|check|go to|show|play|"
            r"search|send|message)\b)", _chrome_sel,
            flags=re.IGNORECASE)
        if len(_compound) > 1:
            _chrome_sel = _compound[0].strip(" .")
            p.slots["trailing_goal"] = "and ".join(
                _compound[1:]).strip()
        if _chrome_sel.lower() in ("primary", "main", "real",
                                   "default", "my primary"):
            p.intent, p.confidence = "chrome_profile_set", 0.96
            p.slots.update(mode="primary", selection="primary")
            return p
        if _chrome_sel and len(_chrome_sel) <= 80:
            p.intent, p.confidence = "chrome_profile_set", 0.94
            p.slots.update(mode="selected",
                           selection=_chrome_sel)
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
    _alias_bound = bool(re.search(
        r"(बंद|चालू)\s*(करो|कर)", low)) or any(
        re.search(rf"\b{re.escape(a)}\s+(on|off|band|chalu)\b", low)
        or re.search(rf"\b(on|off)\s+(the\s+)?{re.escape(a)}\b", low)
        or re.search(rf"\b{re.escape(a)}\b[^.]*\b(kar do|karo|"
                     r"band|chalu|enable|disable|set)\b", low)
        for a in TOGGLE_ALIASES if TOGGLE_ALIASES[a] == toggle)
    if toggle and (on or off or level) and _alias_bound and \
            not re.search(r"\b(message|send|bhej|that|saying)\b",
                          low):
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
        _known_svc = ("gmail", "google mail", "google", "instagram",
                      "insta", "whatsapp", "chatgpt", "github")
        if service and service not in _known_svc and (
                len(service.split()) > 2 or service.split()[-1] in
                ("completes", "complete", "karo", "kar", "do",
                 "automatically", "please")):
            service = ""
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

    # Hinglish app open/close + follow-ups (reels-audit golden:
    # "chrome kholo", "spotify band kar do", "thoda aur").
    if re.fullmatch(r"(thoda aur|aur thoda|thoda sa aur)", low):
        p.intent, p.confidence = "operator_task", 0.7
        p.slots["goal"] = clean
        p.needs = ["referent"]
        p.ambiguous = ("Kis cheez ko thoda aur? Volume, scroll, "
                       "ya kuch aur -- naam bolo.")
        return p
    _app = re.fullmatch(
        r"([a-z][a-z0-9 ]{1,30}?)\s+"
        r"(kholo|khol do|chalao|band kar do|band karo|"
        r"close kar do|open karo)", low)
    if _app and _app.group(1) not in ("sab", "ye", "wo", "ise"):
        p.intent, p.confidence = "operator_task", 0.92
        p.slots["goal"] = clean
        return p

    # --- follow-ups continue the previous answer, never queue ---
    # A trailing about-phrase ("aur batao iske baare mein",
    # "ankhi sang tyabaddal") is still a follow-up, not a new
    # topic; bare "mag?/phir?/ani?/aur?" likewise.
    if re.fullmatch(
            r"(tell me more( about (that|it))?|more( please)?|"
            r"aur batao|aur bolo|aur sunao|phir kya|phir|aur|"
            r"uske baad|uska matlab kya hai|iska matlab kya hai|"
            r"what does that mean|why( is that)?|how so|"
            r"और बताओ|आणि सांग|आणखी सांग|मग काय|मग|आणि|और|"
            r"ani sang|aanakhi sang|ankhi sang|mag kay|mag|ani|"
            r"continue|go on|elaborate|explain more|"
            r"detail mein batao|detail madhe sang)"
            r"(\s+(iske baare mein|uske baare mein|is baare mein|"
            r"tyabaddal|yabaddal|त्याबद्दल|याबद्दल|इसके बारे में|"
            r"उसके बारे में|about (that|it)))?",
            low.rstrip("?")):
        p.intent, p.confidence = "answer", 0.9
        p.slots["answer_intent"] = "question"
        p.slots["followup"] = True
        p.consequential = False
        return p
    # Advice questions are answered, never acted on:
    # "should I buy this", "ye laptop lun kya", "kya mujhe X
    # karna chahiye" ask for judgement, not execution.
    if re.match(r"^should i\b", low) or re.search(
            r"\b(lun kya|lu kya|karun kya|karu kya|"
            r"karna chahiye|lena chahiye|ghyava ka|"
            r"karava ka|घ्यावं का|करावं का)\b", low):
        p.intent, p.confidence = "answer", 0.9
        p.slots["answer_intent"] = "question"
        p.consequential = False
        p.slots.pop("amount", None)
        return p
    # Hedged consequential commands clarify, never execute on a
    # maybe: "maybe delete it", "shayad file delete kar do".
    if re.search(r"\b(maybe|perhaps|shayad|shaayad|kadachit|"
                 r"कदाचित|शायद)\b", low) and \
            (_CONSEQUENTIAL.search(_scan_text(low)) or
             _EXECUTE_VERB.search(low)):
        p.intent, p.confidence = "operator_task", 0.85
        p.slots["goal"] = clean
        p.needs = ["referent"]
        p.ambiguous = ("Pakka karun ya sirf soch rahe ho? "
                       "Confirm karke bolo exactly kya karna hai, "
                       "tabhi karunga.")
        p.consequential = True
        return p

    # --- speak vs act fallback ---
    from friday.self_awareness import decide
    decision = decide(clean)
    if decision.mode == "answer":
        p.intent = "answer"
        p.confidence = 0.9
        p.slots["answer_intent"] = decision.intent
        return p
    if re.search(r"(क्या है|कौन है|कैसे|क्यों|कब है)\??$", low) \
            and not re.search(r"(मेरा|मेरी|मुझे)", low):
        p.intent, p.confidence = "answer", 0.88
        p.slots["answer_intent"] = "question"
        return p
    if re.match(r"^(give me|tell me|show me|i need|mujhe)\b", low) \
            and re.search(r"\b(recipe|idea|ideas|tip|tips|example|"
                          r"summary|list|plan|joke|story|poem|"
                          r"meaning|definition)\b", low) and not \
            re.search(r"\b(open|send|delete|pay|book|download|"
                      r"buy|order)\b", low):
        p.intent, p.confidence = "answer", 0.88
        p.slots["answer_intent"] = "question"
        p.consequential = False
        return p
    if re.match(r"^(explain|describe|tell me about|samjhao|"
                r"batao)\b", low) and not re.search(
            r"\b(open|send|delete|pay|book|download)\b", low):
        p.intent, p.confidence = "answer", 0.85
        p.slots["answer_intent"] = "question"
        return p
    if re.match(r"^(why|what|how|when|where|who|is|are|does|do|"
                r"can you explain|kyun|kya|kaise)\b", low) and \
            not re.search(r"\b(open|send|delete|pay|book|download|"
                          r"buy|order|message|call|play|check my|"
                          r"show my)\b", low):
        p.intent, p.confidence = "answer", 0.88
        p.slots["answer_intent"] = "question"
        return p
    # Subject-first Indic questions (normal voice transcript shape,
    # often no '?'): interrogative marker anywhere + no execute verb
    # is a question, never a queued laptop task.
    if re.search(r"\b(kyun|kyu|kyon|kaise|kese|kaisa|kaisi|"
                 r"kya|kitna|kitni|kitne|kab|kaun|kahan|kaha|"
                 r"sunao|samjhao|sang|sanga|ka|kay|kasa|kashi|"
                 r"kase|kiti|kevha|kon|asta|aste|ast|mhanje|"
                 r"yete|yeto|banavtat|banavta|karu|karun|"
                 r"mausam|hawaman|vinod|joke sunao)\b", low) and not \
            _EXECUTE_VERB.search(low) and not _CONSEQUENTIAL.search(low) and not re.search(r"\b(gmail|instagram|whatsapp|email|mail|chrome|youtube|maps|file|folder|check|kholo|open|send|message)\b", low):
        p.intent, p.confidence = "answer", 0.86
        p.slots["answer_intent"] = "question"
        return p
    if re.search(r"(क्यों|कैसे|कैसा|क्या|कितना|कितनी|कब|कौन|"
                 r"कहाँ|काय|कसा|कशी|कसे|कसं|किती|केव्हा|कोण|"
                 r"म्हणजे|सांग|बताओ|सुनाओ|असतं|असते|आहे|येते|"
                 r"बनवतात|विनोद|चुटकुला|हवामान|मौसम)", low) and not \
            _EXECUTE_VERB.search(low) and not _CONSEQUENTIAL.search(low) and not re.search(r"\b(gmail|instagram|whatsapp|email|mail|chrome|youtube|maps|file|folder|check|kholo|open|send|message)\b", low):
        p.intent, p.confidence = "answer", 0.86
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
