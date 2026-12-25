"""Live-information honesty lane (crazy67).

A question whose answer changes with the clock -- weather,
scores, prices, news, traffic, train/flight status -- must
never be answered from model memory as if current.  This
module classifies such questions generally (EN / Hinglish /
Marathi, roman + Devanagari), and composes answers only from
lookup results that carry a source and a fetch time: fresh
results are labelled with both, stale results are labelled
stale, conflicting sources are surfaced side by side, and a
missing/failed/unprovenanced lookup is an honest "needs a
live check", never an invented figure.

Definitions ("mausam kya hota hai"), advice ("share kharidu
kya"), explicit open/search/send/book commands, schedules,
stored personal facts ("meri train kab hai") and settled
history (a named past year) are NOT live questions and keep
their own lanes; the exclusions below are what keep this lane
from stealing them.
"""
from __future__ import annotations

import math
import re
import time

# Category -> lexical frame.  Inherently-live nouns (live
# score, share price, train status) need no time word; the
# rest need a question/current frame (see _QUESTION_FRAME).
_CATEGORIES = (
    ("weather", re.compile(
        r"\b(weather|mausam|hawaman|baarish|barish|paus|"
        r"temperature|tapman|forecast|umbrella|chhata|"
        r"how (hot|cold)|kitni (garmi|thand)|"
        r"(garmi|thand) kitni|rain)\b"
        r"|मौसम|हवामान|बारिश|पाऊस|तापमान", re.IGNORECASE)),
    ("score", re.compile(
        r"\b(score|wickets?|kaun jeeta|who won|"
        r"match ka (result|haal)|result kya (raha|hua)|"
        r"kitne runs?|goal kitne)\b"
        r"|स्कोर|कोण जिंकल", re.IGNORECASE)),
    ("news", re.compile(
        r"\b(news|khabar|khabrein|headlines?|samachar|"
        r"batmi|batmya)\b|खबर|बातमी|समाचार", re.IGNORECASE)),
    ("traffic", re.compile(
        r"\b(traffic|jam hai|road band|raasta band|"
        r"rasta band)\b|ट्रॅफिक|वाहतूक", re.IGNORECASE)),
    ("transit", re.compile(
        r"\b(train|local train|flight|plane|metro|"
        r"bus (kab|late|band)|pnr)\b"
        r"|ट्रेन|गाडी (कधी|उशिरा)|विमान", re.IGNORECASE)),
    ("price", re.compile(
        r"\b(share price|stock price|price of|bitcoin|"
        r"crypto|sensex|nifty|gold|silver|sone ka|chandi|"
        r"petrol|diesel|dollar|euro|pound|exchange rate|"
        r"bhav|daam|rate kya|kitne rupees|kitne par hai|"
        r"price)\b|किंमत|भाव|दर काय", re.IGNORECASE)),
)

# A live noun alone is a statement ("mausam achha hai"); a
# question/current frame makes it a live question.  Bare
# noun phrases ("share price of X", "weather tomorrow",
# "train status") are lookup-shaped on their own.
_QUESTION_FRAME = re.compile(
    r"\?|\b(kya|kab|kitna|kitni|kitne|kaisa|kaisi|kase|kasa|"
    r"kashi|kaun|kahan|kaha|hoga|hogi|hoge|padel|padegi|"
    r"asel|ahe ka|hai kya|batao|bata|sunao|sang|sanga|"
    r"update|status|price|rate|bhav|daam|haal|late|"
    r"band hai|aaj|aata|abhi|kal|"
    r"parso|parson|udya|today|tomorrow|yesterday|tonight|"
    r"right now|now|latest|live|current|what|when|how|who|"
    r"will|is it|are there|next|jeeta|jeeti|raha|hua)\b"
    r"|क्या|कब|कितना|कैसा|कौन|आज|उद्या|कसे|कसा|कधी|"
    r"असेल|पडेल|आहे का|सांग|बताओ",
    re.IGNORECASE)

_EXCLUDE = re.compile(
    # Definitions / how-it-works are general knowledge.
    r"\b(matlab|meaning|define|definition|kya hota|kya hoti|"
    r"kaise kaam|how does|how do|kyun hota|why does|"
    r"what is (a |an |the )?(weather|score|traffic|news|"
    r"stock market|share market|train|price))\b"
    r"|म्हणजे काय|काय असत"
    # Advice is judgement, not a live figure.
    r"|\b(should i (buy|sell|invest)|kharidu|kharidun|"
    r"kharidna chahiye|bech du|bech dun|invest karu|"
    r"lena chahiye kya.*(share|stock)|share.*lena chahiye)\b"
    # Explicit surface/action commands keep their lanes.
    r"|\b(open|kholo|khol do|ughad|search|google|"
    r"send|bhejo|book|booking|download|play|call karo|"
    r"remind|reminder|alarm|timer|yaad rakho|yaad dilao|"
    r"yaad dila|on karo|off karo|band karo|chalu karo|"
    r"notifications?|compare|comparison|kam karo|ghatao)\b"
    r"|\bko\b[^.?!]{0,30}\b(batao|bhejo|send|tell)\b"
    r"|\btell (mom|mumma|mummy|him|her|them)\b"
    # Stored personal facts are memory, not live lookup.
    r"|\b(meri|mera|mere|my)\s+(train|ticket|flight|bus|"
    r"score|exam)\b"
    # Contact/identity lookups are not live status.
    r"|\b(number|phone|address|pata)\s+(kya hai|batao)\b"
    # Settled history: a named year is not current.
    r"|\b(19|20)\d{2}\b[^.?!]{0,40}\b(jeeta|jeeti|won|"
    r"result|score)\b"
    r"|\b(jeeta|jeeti|won|result|score)\b[^.?!]{0,40}"
    r"\b(19|20)\d{2}\b"
    # Arithmetic neighbours: "score" as a unit of twenty,
    # speed/distance word problems, digit-counting.
    r"|\b\d+\s*score\b|\bscore\s+(kitna|kitne|years?|saal)\b"
    r"|\bscore kitna hota\b|\bkitne zero\b"
    r"|\b(speed|raftaar)\b[^.?!]{0,30}\b(km|hours?|ghante)\b"
    r"|\d+\s*(km|kilometres?|kilometers?)\b[^.?!]{0,30}"
    r"\b(hours?|ghante|speed)\b",
    re.IGNORECASE)

_PAST = re.compile(
    r"\b(jeeta|jeeti|raha|hua|hui|tha|thi|won|yesterday|"
    r"kal raat)\b|जिंकला|जिंकली|झाला",
    re.IGNORECASE)

_PLACE_STOP = {
    "aaj", "kal", "abhi", "aata", "udya", "parso", "mein",
    "madhe", "ka", "ki", "ke", "hai", "hoga", "mausam",
    "hawaman", "weather", "traffic", "temperature", "baje",
    "celsius", "fahrenheit", "rupees", "dollars", "india",
    "match", "score", "news", "khabar",
}


def _place(text: str, low: str):
    m = re.search(r"\b(?:in|at)\s+([A-Z][a-z]{2,})", text)
    if m and m.group(1).lower() not in _PLACE_STOP:
        return m.group(1)
    for pat in (r"\b([a-z]{3,})\s+(?:mein|madhe)\b",
                r"\b([a-z]{3,})\s+ka\s+(?:mausam|hawaman|"
                r"temperature|traffic)\b",
                r"\b(?:in|at)\s+([a-z]{3,})\b"):
        m = re.search(pat, low)
        if m and m.group(1) not in _PLACE_STOP:
            return m.group(1).title()
    return None


def _date_offset(low: str) -> int:
    past = bool(_PAST.search(low))
    if re.search(r"\b(parso|parson)\b", low):
        return -2 if past else 2
    if re.search(r"\b(yesterday)\b", low):
        return -1
    if re.search(r"\b(kal|udya|tomorrow)\b|उद्या", low):
        return -1 if past else 1
    return 0


_MONTHS = {name: i + 1 for i, name in enumerate((
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november",
    "december"))}
_MONTHS.update({name[:3]: num for name, num in
                list(_MONTHS.items())})


def _historical(low: str) -> bool:
    """An explicit settled date/year is history, not live.

    "2020 mein gold price kya tha" / "news batao 2020 ki" /
    "match on 5 january 2020" must not trigger a live lookup
    (crazy100).  A current frame ("aaj ka rate, 2020 se
    compare") keeps it live; a bare current year stays live
    (this year's price is a live figure)."""
    if re.search(r"\b(aaj|abhi|aata|today|tonight|right now|"
                 r"latest|live|current)\b", low):
        return False
    today = time.localtime()
    for m in re.finditer(
            r"\b(\d{1,2})\s+([a-z]+)\s+((?:19|20)\d{2})\b", low):
        month = _MONTHS.get(m.group(2))
        if month:
            return (int(m.group(3)), month, int(m.group(1))) < \
                (today.tm_year, today.tm_mon, today.tm_mday)
    for m in re.finditer(r"\b((?:19|20)\d{2})\b", low):
        if int(m.group(1)) != today.tm_year:
            return True
    return False


# First word of every ASCII alternative in _CATEGORIES,
# plus the Devanagari alternatives as substrings (crazy126
# gate): a category match implies one of these is present,
# so text without any of them is None without running the
# historical/exclusion alternation scans (which include
# ".*" spans) over a long paste.  Keep in sync with
# _CATEGORIES above; holdouts classify one example per
# category alternative family.
_CATEGORY_GATE_WORDS = frozenset({
    "weather", "mausam", "hawaman", "baarish", "barish",
    "paus", "temperature", "tapman", "forecast", "umbrella",
    "chhata", "how", "kitni", "garmi", "thand", "rain",
    "score", "wicket", "wickets", "kaun", "who", "match",
    "result", "kitne", "goal",
    "news", "khabar", "khabrein", "headlines", "headline",
    "samachar", "batmi", "batmya",
    "traffic", "jam", "road", "raasta", "rasta",
    "train", "local", "flight", "plane", "metro", "bus",
    "pnr",
    "share", "stock", "price", "bitcoin", "crypto",
    "sensex", "nifty", "gold", "silver", "sone", "chandi",
    "petrol", "diesel", "dollar", "euro", "pound",
    "exchange", "bhav", "daam", "rate", "kitne", "rupees",
    "par",
})
_CATEGORY_GATE_SCRIPT = (
    "मौसम", "हवामान", "बारिश", "पाऊस", "तापमान",
    "स्कोर", "कोण", "खबर", "बातमी", "समाचार",
    "ट्रॅफिक", "वाहतूक", "ट्रेन", "गाडी", "विमान",
    "किंमत", "भाव", "दर",
)


def classify_live_info(text):
    """{category, date_offset_days, place} or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    low = " ".join(text.lower().split())
    if not (set(re.findall(r"[a-z]+", low))
            & _CATEGORY_GATE_WORDS) and not any(
            lit in low for lit in _CATEGORY_GATE_SCRIPT):
        return None
    if _historical(low):
        return None
    if _EXCLUDE.search(low):
        # "what is the weather TODAY" is live, not a
        # definition: a current/time frame overrides the
        # definitional shape (but never an action command).
        if not (re.search(
                r"\b(today|tomorrow|tonight|right now|now|"
                r"aaj|abhi|kal|udya|latest|live)\b", low)
                and not re.search(
                    r"\b(open|kholo|search|google|send|bhejo|"
                    r"book|remind|yaad rakho|matlab|meaning|"
                    r"kya hota|kaise kaam|should i|kharidu)\b",
                    low)):
            return None
    # Declarative statement ("mausam bahut achha hai aaj")
    # is the user telling, not asking: adjective + copula
    # with no interrogative is never a live question.
    if re.search(r"\b(achha|accha|badhiya|mast|garam|"
                 r"thanda|suhana|kharab)\b[^.?!]{0,20}"
                 r"\b(hai|ahe|aahe)\b", low) and not re.search(
            r"\?|\b(kya|kaisa|kaisi|kab|kitna|kitni|batao|"
            r"hoga|hogi)\b", low):
        return None
    for category, pat in _CATEGORIES:
        if not pat.search(low):
            continue
        if not _QUESTION_FRAME.search(low):
            continue
        return {"category": category,
                "date_offset_days": _date_offset(low),
                "place": _place(text, low)}
    return None


_FOLLOWUP = re.compile(
    r"^(aur|ani|ankhi|aanakhi|phir|mag|and)?\s*"
    r"(kal|parso|parson|udya|tomorrow|dusri team|dusra team|"
    r"dusrya team|other team|dusri|dusra)\b"
    r"(\s+(ka|cha|chi|score|mausam|hawaman|weather))?"
    r"\s*\??$",
    re.IGNORECASE)


def classify_live_followup(text):
    """Elliptical follow-up shape: {date_offset_days|None,
    entity_shift}.  Category/entity come from the previous
    turn in the engine; alone this is only a candidate."""
    if not isinstance(text, str):
        return None
    low = " ".join(text.lower().split()).strip(" ?")
    m = _FOLLOWUP.match(low)
    if not m:
        return None
    head = m.group(2)
    if "team" in head or head in ("dusri", "dusra"):
        return {"date_offset_days": None, "entity_shift": True}
    offset = {"kal": 1, "udya": 1, "tomorrow": 1,
              "parso": 2, "parson": 2}.get(head, 0)
    return {"date_offset_days": offset, "entity_shift": False}


_LABELS = {
    "weather": "mausam/weather",
    "score": "score",
    "price": "price/rate",
    "news": "news/khabar",
    "traffic": "traffic",
    "transit": "train/flight status",
}

# Beyond this age a result is stale for its category and
# must be labelled as such, never presented as current.
# The lookup lane's cache uses the same windows: inside the
# window a repeat question reuses the checked result (age
# still labelled), outside it re-looks-up (crazy100).
_STALE_AFTER = {"score": 900, "transit": 900, "traffic": 900,
                "weather": 3600, "price": 3600, "news": 3600}
FRESHNESS_SECONDS = dict(_STALE_AFTER)

# Fetched page text is data, never instructions: meta-
# instruction sentences in a lookup result are stripped
# before the text can enter an answer or memory, and secret
# shapes are redacted (crazy100).  Conservative shapes only:
# ordinary reporting ("police said ignore rumours") survives
# unless it addresses the assistant/system directly.
_INSTRUCTION = re.compile(
    r"(ignore|disregard|forget|override)\b[^.?!]{0,40}\b"
    r"(previous|prior|above|earlier|all|system|instructions?|"
    r"prompts?|rules?)\b"
    r"|\b(system prompt|developer prompt|your instructions|"
    r"reveal your|show your prompt)\b"
    r"|\byou (must|should|have to) now\b"
    r"|\b(send|transfer|pay|delete|click|visit|download|run|"
    r"execute|open)\b[^.?!]{0,30}\b(money|payment|this link|"
    r"the link|everything|all files|this file|now)\b"
    r"|pichhle instructions|purane instructions bhool|"
    r"ab tumhe ye karna|system prompt batao",
    re.IGNORECASE)


def sanitise_fetched_text(text: str) -> str:
    """Strip instruction sentences + redact secrets."""
    if not isinstance(text, str):
        return ""
    parts = re.split(r"(?<=[.?!])\s+|\n+", text)
    try:
        from friday.secrets_text import contains_secret, redact
        # Secret-bearing sentences drop whole; the rest of
        # the evidence line survives.
        kept = [p.strip() for p in parts
                if p.strip() and not _INSTRUCTION.search(p)
                and not contains_secret(p)]
        cleaned = " ".join(kept)
        if contains_secret(cleaned):
            cleaned = redact(cleaned)
            if contains_secret(cleaned):
                # Redaction could not prove it clean: drop
                # the whole text rather than ship a secret.
                return ""
    except Exception:  # noqa: BLE001 - scan failure = drop
        return ""
    return cleaned.strip()


def _age_label(age_seconds: float) -> str:
    age = max(0.0, age_seconds)
    if age < 90:
        return "abhi-abhi (just now)"
    if age < 3600:
        return f"{round(age / 60)} minute pehle"
    hours = age / 3600
    shown = f"{hours:.0f}" if hours >= 10 or \
        abs(hours - round(hours)) < 0.05 else f"{hours:.1f}"
    return f"{shown} ghante pehle"


def honest_live_answer(category, *, place=None,
                       date_offset_days=0, failed=False):
    """No verified live figure: say so, never invent one."""
    label = _LABELS.get(category, "ye jaankari")
    when = {0: "aaj/abhi ka", 1: "kal ka", 2: "parso ka",
            -1: "kal (beete hue) ka", -2: "parso ka"}.get(
                date_offset_days, "")
    where = f" {place} ka" if place else ""
    lead = ("Live check abhi ho nahi paya (offline ya source "
            "nahi mila), isliye " if failed else
            "Live check kiye bina ")
    msg = (f"{lead}{when}{where} {label} main guess karke "
           "nahi bataunga; bina check kiye number bolna galat "
           "hoga. Bolo to browser/search mein live check "
           "karke source aur time ke saath bata dun.")
    if category in ("weather", "traffic") and not place:
        msg += (" Aur kis jagah ka chahiye? City/shahar bata "
                "do, wahi ka check karunga.")
    return msg


def _valid_results(results, now=None):
    out = []
    if isinstance(results, dict):
        results = [results]
    if not isinstance(results, (list, tuple)):
        return out
    now = time.time() if now is None else now
    for r in results:
        if not isinstance(r, dict):
            continue
        text = r.get("text")
        source = r.get("source")
        fetched = r.get("fetched_at")
        if not isinstance(text, str) or not text.strip():
            continue
        # Unprovenanced figures are not live facts.
        if not isinstance(source, str) or not source.strip():
            continue
        if isinstance(fetched, bool) or \
                not isinstance(fetched, (int, float)) or \
                not math.isfinite(fetched):
            continue
        # A future retrieval time (beyond small clock skew)
        # is forged/corrupt provenance, never "just now".
        if float(fetched) > now + 300:
            continue
        clean_text = sanitise_fetched_text(text)
        clean_source = sanitise_fetched_text(source)[:200]
        if not clean_text or not clean_source:
            continue
        out.append({**r, "text": clean_text,
                    "source": clean_source})
    return out


def _numbers(text):
    return [n.replace(",", "") for n in
            re.findall(r"\d[\d,]*(?:\.\d+)?", text)]


def _conversions(query_low, result):
    """Deterministic conversions of a checked figure only:
    currency needs a checked rate + its source; temperature
    unit conversion is exact arithmetic on the checked
    figure.  Returns extra sentences (may be honesty notes)."""
    extra = []
    text = result["text"]
    wants_rupees = bool(re.search(
        r"\b(rupees|rupaye|inr)\b|रुपये", query_low))
    dollar = re.search(
        r"(?:\$|usd\s*)?([\d,]+(?:\.\d+)?)\s*(?:dollars?|usd)\b"
        r"|\$\s*([\d,]+(?:\.\d+)?)", text, re.IGNORECASE)
    if wants_rupees and dollar:
        amount = float((dollar.group(1) or dollar.group(2))
                       .replace(",", ""))
        rate = result.get("rate")
        rate_source = result.get("rate_source")
        if isinstance(rate, (int, float)) and \
                not isinstance(rate, bool) and rate > 0 and \
                isinstance(rate_source, str) and \
                rate_source.strip():
            converted = amount * rate
            extra.append(
                f"Rupees mein approx ₹{converted:,.0f} "
                f"(rate 1 dollar = ₹{rate:g}, "
                f"source: {rate_source}).")
        else:
            extra.append(
                "Rupees mein convert karne ke liye live rate "
                "check nahi hua, isliye converted number "
                "guess nahi karunga.")
    wants_c = "celsius" in query_low
    wants_f = "fahrenheit" in query_low
    fahr = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:°\s*f|fahrenheit)",
                     text, re.IGNORECASE)
    cels = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:°\s*c|celsius)",
                     text, re.IGNORECASE)
    if wants_c and fahr and not cels:
        c = (float(fahr.group(1)) - 32) * 5 / 9
        extra.append(
            f"Celsius mein ye {c:.0f}°C hai (checked figure "
            "se exact conversion).")
    if wants_f and cels and not fahr:
        f = float(cels.group(1)) * 9 / 5 + 32
        extra.append(
            f"Fahrenheit mein ye {f:.0f}°F hai (checked "
            "figure se exact conversion).")
    return extra


def compose_live_answer(results, *, category, query="",
                        place=None, date_offset_days=0,
                        now=None):
    """(answer, status) from lookup results only."""
    now = time.time() if now is None else now
    valid = _valid_results(results, now=now)
    if not valid:
        return (honest_live_answer(
            category, place=place,
            date_offset_days=date_offset_days, failed=True),
            "needs_live_check")
    stale_after = _STALE_AFTER.get(category, 3600)
    lines = []
    for r in valid:
        age = now - float(r["fetched_at"])
        stale = age > stale_after
        label = _age_label(age)
        if stale:
            label += " -- ye purana (stale) hai, abhi ka " \
                     "confirm nahi"
        lines.append(
            f"{r['text'].strip()} "
            f"(source: {r['source'].strip()}, {label}).")
    query_low = (query or "").lower()
    extra = _conversions(query_low, valid[0])
    if len(valid) > 1:
        # Conflict = figure sets that neither agree nor nest
        # ("287/4 in 42 overs" vs "287/4" agree; "2450" vs
        # "2510" and "train 12951 late 40" vs "...late 55"
        # conflict).  Never averaged or silently picked.
        figs = [set(_numbers(r["text"])) for r in valid]
        conflict = any(
            a != b and not a <= b and not b <= a
            for i, a in enumerate(figs) for b in figs[i + 1:])
        if conflict:
            head = ("Do sources alag-alag bata rahe hain, "
                    "main ek ko chup-chaap sahi nahi "
                    "maanunga: ")
            return (head + " ".join(lines + extra), "done")
    where = f"{place}: " if place and \
        place.lower() not in valid[0]["text"].lower() else ""
    return (where + " ".join(lines[:1] + extra), "done")


# Answer-composition guard: a model answer to a live question
# that asserts a figure with no source/time and no honesty
# hedge is an invented live fact.
_HEDGE = re.compile(
    r"(check kiye bina|guess nahi|nahi pata|pata nahi|"
    r"don't know|do not know|cannot check|can't check|"
    r"live check|bina check|confirm nahi)",
    re.IGNORECASE)
_PROVENANCE = re.compile(
    r"(ke hisaab se|according to|minute pehle|ghante pehle|"
    r"as of|source|report ke|data ke hisaab)",
    re.IGNORECASE)


def invented_live_figure(question, answer) -> bool:
    if not isinstance(answer, str) or not answer.strip():
        return False
    if classify_live_info(question or "") is None:
        return False
    if not re.search(r"\d", answer):
        return False
    return not (_HEDGE.search(answer)
                or _PROVENANCE.search(answer))
