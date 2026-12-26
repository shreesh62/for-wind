"""Real live-lookup lane (crazy100): panel wiring for crazy67.

Production path is the sanctioned GUI search lane JARVIS
already uses on the user's machine -- the panel surface
(real Chrome profile, own tab) opening the same Google
search URL shape the planner's web-search routine builds,
then observing the results page.  No per-service API
connector, no paid API, no API key, and the fetch itself
burns no model quota (deterministic extraction only).

Contract: callable(query, category=, date_offset_days=,
place=) -> [{text, source, fetched_at}] where source is the
observed host identity and fetched_at the retrieval time.
Every failure (toggle off, no surface, blocked/CAPTCHA
wall, empty, timeout, secret-bearing query) raises
LiveLookupUnavailable with an honest user message; the
engine turns that into needs-live-check, never a model
guess.  Queries are minimised (no profile/memory/secrets/
personal identifiers typed into search), fetched text is
instruction-stripped and secret-scanned, and repeat
questions reuse the checked result only inside the
per-category freshness window.
"""
from __future__ import annotations

import re
import threading
import time
from urllib.parse import quote_plus, urlparse

from friday.conversation.live_info import (
    FRESHNESS_SECONDS, sanitise_fetched_text)

_SEARCH_URL = "https://www.google.com/search?q="
_SEARCH_HOSTS = {"www.google.com", "google.com",
                 "www.bing.com", "bing.com",
                 "duckduckgo.com", "html.duckduckgo.com"}

_CATEGORY_WORDS = {
    "weather": "weather",
    "score": "live score",
    "price": "price today",
    "news": "latest news",
    "traffic": "traffic",
    "transit": "status",
    "holiday": "holiday",
}
_DATE_WORDS = {0: "today", 1: "tomorrow", 2: "day after tomorrow",
               -1: "yesterday", -2: "two days ago"}

# Navigation/boilerplate lines on a results page are not
# evidence.  Small generic set, not per-site parsing.
_BOILERPLATE = {
    "sign in", "images", "videos", "maps", "news", "shopping",
    "more", "tools", "all", "about", "settings", "privacy",
    "terms", "advertising", "business", "search", "next",
    "previous", "people also ask", "related searches",
}


_CACHE_MAX = 128


class LiveLookupUnavailable(Exception):
    """Honest cannot-check: reason + user-facing message."""

    def __init__(self, reason: str, user_message: str):
        super().__init__(reason)
        self.reason = reason
        self.user_message = user_message


def _unavailable(reason, detail=""):
    messages = {
        "toggle_off": (
            "Browser band (off) hai, isliye live check nahi "
            "kar sakta aur guess karke number nahi bataunga. "
            "Browser toggle on karo, phir source aur time ke "
            "saath check karke bata dunga."),
        "no_surface": (
            "Live check ke liye browser surface available "
            "nahi hai, isliye guess karke number nahi "
            "bataunga. Browser available hote hi source aur "
            "time ke saath check kar dunga."),
        "blocked": (
            "Live check wali page par captcha/verify wall aa "
            "gaya; use main bypass nahi karunga aur guess "
            "karke number bhi nahi bataunga. Tum browser "
            "mein verify kar do, phir dobara poochho, source "
            "aur time ke saath bata dunga."),
        "privacy": (
            "Is sawal mein personal/secret jaankari hai, use "
            "search mein type karke live check nahi karunga. "
            "Bina us hisse ke sawal bolo, check karke bata "
            "dunga."),
        "wall": (
            "Live check wali page par sign-in/subscribe wall "
            "aa gaya; use main bypass nahi karunga aur guess "
            "karke number bhi nahi bataunga. Tum browser "
            "mein sign in kar do, phir dobara poochho, source "
            "aur time ke saath bata dunga."),
        "timeout": (
            "Live check time par pura nahi hua, isliye guess "
            "karke number nahi bataunga. Dobara poochho, "
            "source aur time ke saath check kar dunga."),
    }
    msg = messages.get(reason) or (
        "Live check abhi ho nahi paya (offline ya source "
        "nahi mila), isliye guess karke number nahi "
        "bataunga. Dobara poochho, source aur time ke saath "
        "check kar dunga.")
    return LiveLookupUnavailable(
        f"{reason}: {detail}" if detail else reason, msg)


def minimise_query(query, *, category=None, place=None,
                   date_offset_days=0, private_terms=()):
    """Search query with personal bits removed, or None.

    The user's words carry the entity (reliance, india
    match); profile/memory is never added beyond the
    city-level place the engine already resolved.  A query
    bearing a secret is refused outright (None) rather than
    typed in redacted form."""
    if not isinstance(query, str) or not query.strip():
        return None
    # Follow-up shape "previous question -- aur kal": the
    # entity lives in the previous part.
    text = query.split(" -- ")[0].strip()
    # A refused clause is not a search term (crazy229):
    # "score batao news mat batao" searches the score only.
    text = re.sub(
        r"\b\w+\s+(?:mat|nahi|nako)\s+"
        r"(?:batao|bata|sunao|dikhao|sanga)\b", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:lekin|par|but)\s+\w+\s+(?:nahi|nako)\b",
        " ", text, flags=re.IGNORECASE)
    # A sodun (except) clause is refused, not searched
    # (crazy263): "mausam sodun score sanga".
    # Whole token (crazy318): \w does not span
    # Devanagari vowel signs, so "ट्रॅफिक sodun" left a
    # partial refused noun in the search query.
    text = re.sub(r"\S+\s+sodun(?=\s|$)", " ", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\S+\s+सोडून", " ", text)
    text = re.sub(
        r"\S+\s+(?:sangu|sangoo|सांगू|सांगु)\s+"
        r"(?:nako|naka|नको|नका)(?=\s|$)", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(r"\S+\s+(?:nako|नको)(?=\s|$)", " ", text,
                  flags=re.IGNORECASE)
    # vagalun/chhodke/except (crazy336): refused noun is
    # a whole token in either script/order, never searched.
    text = re.sub(
        r"\S+\s+(?:vagalun|वगळून|chhodke|chhodkar|"
        r"chhod\s+kar|chhod\s+ke|except)(?=[\s,;.!?]|$)",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bexcept\s+(?!for\b)\S+", " ", text,
                  flags=re.IGNORECASE)
    # vagalta/ke-alawa/ke-siva/vyatirikt/except-for/
    # other-than/aside (crazy354): same refused clause,
    # whole token in either script, never searched.
    text = re.sub(
        r"\bleaving\s+\S+\s+aside\b", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:except\s+for|other\s+than)\s+\S+", " ",
        text, flags=re.IGNORECASE)
    text = re.sub(
        r"\S+\s+(?:vagalta|vagalata|वगळता|vyatirikt)"
        r"(?=[\s,;.!?]|$)", " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\S+\s+(?:ke|के)\s+(?:alawa|alava|siva|siwa|"
        r"अलावा)(?=[\s,;.!?]|$)", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(r"\S+\s+aside(?=[\s,;.!?]|$)", " ",
                  text, flags=re.IGNORECASE)
    try:
        from friday.secrets_text import contains_secret
        if contains_secret(text):
            return None
    except Exception:  # noqa: BLE001 - scan failure = refuse
        return None
    text = re.sub(r"\S+@\S+", " ", text)  # email
    # URLs, handles, vehicle plates and plus-codes are
    # personal identifiers, never search terms (crazy191).
    text = re.sub(r"https?://\S+|www\.\S+", " ", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"@[\w.]+", " ", text)
    text = re.sub(r"\b[a-z]{2}\d{1,2}[a-z]{1,2}\d{4}\b",
                  " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?=[0-9a-z]*\d)[0-9a-z]{4,}\+[0-9a-z]{2,}\b",
        " ", text, flags=re.IGNORECASE)
    # Labelled salary/income and a personal health frame
    # never go to search; a public health topic ("diabetes
    # news") without the personal frame stays searchable.
    text = re.sub(
        r"\b(?:meri|mera|my)?\s*(salary|income|tankhwah|"
        r"vetan)\b\s*(?:is|hai|:)?\s*[\d,]*", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b(mujhe|muze|mala|meri|mera|my|i have)\s+"
        r"(diabetes|asthma|hypertension|blood pressure|"
        r"thyroid|cancer|pregnancy|depression|anxiety|"
        r"bimari|bimaari)\b\s*(hai|ahe|is)?", " ", text,
        flags=re.IGNORECASE)
    # Devanagari labelled address (crazy191).
    text = re.sub(
        r"(?:मेरा|मेरी|माझा|माझी)?\s*(?:पता|पत्ता)[^,]*?"
        r"(?=,|मौसम|हवामान|ट्रैफिक|ट्रॅफिक|weather|mausam|$)",
        " ", text)
    # A relative's home is a precise location too.
    text = re.sub(
        r"\b(mom|mumma|mummy|dad|papa|bhai|behen|dost|"
        r"chacha|chachi|mausi|mausa|nana|nani|mama|mami|"
        r"bua|fufa|tau|tai|dada|dadi|saas|sasur|girlfriend|"
        r"boyfriend|partner)\s+"
        r"ke\s+(ghar|makan|flat|college|school|office|"
        r"hostel|pg|kamra|kamre|room|plot|khet|academy)\b"
        r"(?:\s+ke\s+(?:paas|pass))?", " ", text,
        flags=re.IGNORECASE)
    # Own coaching is a precise personal locality too
    # (crazy284), like home/school/hostel.
    text = re.sub(
        r"\b(?:mere|meri|mera|my|hamare|hamari|apne)?\s*"
        r"(?:coaching|tuition|gym|clinic|society|pg|"
        r"paying guest|kamra|kamre|room|plot|khet|academy)\b"
        r"(?:\s+ke\s+(?:paas|pass))?", " ", text,
        flags=re.IGNORECASE)
    # Own activity class/academy and medicine shop are
    # precise personal localities too (crazy336).
    text = re.sub(
        r"\b(?:mere|meri|mera|my)\s+(?:\w+\s+)?"
        r"(?:class|academy|centre|center)\b"
        r"(?:\s+ke\s+(?:paas|pass))?"
        r"|\b(?:dance|music|art|karate|yoga|cricket|"
        r"football|swimming)\s+"
        r"(?:class|academy|centre|center)\b"
        r"(?:\s+ke\s+(?:paas|pass))?", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:meri|mera|mere|my)?\s*"
        r"(?:dawai|medicine)\s+ki\s+dukan\b"
        r"(?:\s+ke\s+(?:paas|pass))?", " ", text,
        flags=re.IGNORECASE)
    # Own mess/canteen/library/studio/centre/court/gaon/
    # mohalla/area/basti and a roman javal frame are
    # precise personal localities too (crazy354); the
    # ke-paas/javal frame keeps a public entity ask
    # ("library band hai kya") searchable.
    text = re.sub(
        r"\b(?:mere|meri|mera|my|hamare|hamari|apne|"
        r"apni)?\s*(?:\w+\s+)?"
        r"(?:mess|canteen|library|studio|centre|center|"
        r"court|gaon|mohalla|mohalle|area|basti)\b"
        r"\s+ke\s+(?:paas|pass)", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:majhya|majha|majhi|maza|mazi|mere|meri|"
        r"mera|hamare|hamari|apne|apni)\s+\S+\s+javal\b",
        " ", text, flags=re.IGNORECASE)
    # Devanagari possessive + javal (near) is a precise
    # personal locality, whole token (crazy336).
    text = re.sub(
        r"(?:माझ्या|माझी|माझा|मेरी|मेरा|मेरे)\s+\S*जवळ\S*",
        " ", text)
    # Precise location / identity shapes (crazy144): GPS
    # coordinates, a labelled date of birth, a standalone
    # 6-digit pin/OTP shape, a flat/address chunk and a
    # labelled booking id never go to search.
    text = re.sub(
        r"-?\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}",
        " ", text)
    text = re.sub(
        r"\b(date of birth|dob|janm tithi|birth date)\b"
        r"[^0-9]{0,12}\d{1,2}[/-]\d{1,2}[/-]\d{2,4}",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(flat|house|plot|room)\s*(no\.?|number)?\s*\d+\b"
        r"[^,]*?(?=,|\bweather\b|\bmausam\b|\bhawaman\b|"
        r"\btraffic\b|$)",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(booking|reservation)\s*(id|no\.?|number)\s*"
        r"[:#]?\s*[A-Za-z0-9]{4,}\b",
        " ", text, flags=re.IGNORECASE)
    # Labelled home address and street-address shapes
    # (crazy173): "home address 12 Rosewood Heights Thane"
    # / "near 12 Rosewood Heights" never go to search; the
    # resolved city-level place is added back separately.
    text = re.sub(
        r"\b(home\s+)?address\b[^,]*?(?=,|\bweather\b|"
        r"\bmausam\b|\bhawaman\b|\btraffic\b|$)",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b\d{1,4}\s+[A-Za-z]+(?:\s+[A-Za-z]+){0,2}\s+"
        r"(heights|road|street|nagar|colony|society|"
        r"apartments?|building|lane|marg)\b",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(otp|verification code)\b\s*(is|hai|:)?\s*\d{4,8}\b",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d{6}\b", " ", text)
    # Labelled identifiers: pnr/phone/pin + value.
    text = re.sub(
        r"\b(pnr|phone|mobile|number|pin ?code|aadhaar|"
        r"aadhar|account)\b\s*(no\.?|number|hai|is|:)?\s*"
        r"[\d][\d -]{3,}\d", " ", text, flags=re.IGNORECASE)
    # Long digit runs (phone/PNR/card) never go to search;
    # short numbers (train/flight/score) stay.
    text = re.sub(r"\b\d[\d -]{6,}\d\b", " ", text)
    # Bare home/office locality and residence/age/class
    # frames are personal context, never search terms
    # (crazy209); the resolved city is added back below.
    text = re.sub(
        r"\b(near|at|paas|pass)\s+(home|office|daftar|"
        r"ghar|school|college|hostel)\b", " ", text,
        flags=re.IGNORECASE)
    # A relative's school/office and the user's own lane
    # are precise personal locations too (crazy229).
    text = re.sub(
        r"\b(bachche|bacche|wife|husband|mom|mumma|dad|"
        r"papa|bhai|behen|beta|beti|dost)\s+ke\s+"
        r"(school|college|office|ghar|hostel|daftar)\b"
        r"(?:\s+ke\s+(?:paas|pass))?", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:samne|saamne)\s+wali\s+gali\b"
        r"|\b(?:meri|hamari|wali)\s+gali\b", " ", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\s+"
        r"(Heights|Road|Street|Nagar|Colony|Society|"
        r"Apartments?|Building|Lane|Marg)\b", " ", text)
    text = re.sub(
        r"\b(?:main|mein|mi)\b[^,]*?\b(rehta hu|rehti hu|"
        r"rahto|rahte)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:meri|mera|mere|my)?\s*(umar|age|class|"
        r"standard)\b\s*(?:is|hai|:)?\s*[\d\w]*", " ", text,
        flags=re.IGNORECASE)
    # Family/school names, a loan and a landmark-home
    # frame are personal context too (crazy245): the
    # public figure never needs who/where exactly.
    text = re.sub(
        r"\b(?:wife|husband|beti|beta|bachche|bacche|mom|"
        r"mumma|dad|papa|bhai|behen|dost|girlfriend|"
        r"boyfriend|partner)\s+(?:ka|ki|ke)\s+"
        r"(?:naam|name)\s+\w+",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:school|college|office|daftar)\s+(?:ka|ki)\s+"
        r"(?:naam|name)\s+\w+",
        " ", text, flags=re.IGNORECASE)
    # The relative-strip above can orphan "ka naam DAV":
    # a capitalised name after ka/ki naam is personal.
    text = re.sub(
        r"\b(?:ka|ki|ke)\s+(?:naam|name)\s+[A-Z][\w]*",
        " ", text)
    text = re.sub(
        r"\b(?:mera|meri|my)?\s*(?:loan|karz|karza|udhaar)\b"
        r"\s*(?:is|hai|:)?\s*[\d,]*\s*"
        r"(?:lakh|crore|hazaar|rupees|rupaye)?",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\blandmark\b[^,]*?\b(?:ghar|home|flat|makan)\b"
        r"(?:\s+par)?",
        " ", text, flags=re.IGNORECASE)
    # A named person's home and a labelled pata are
    # precise personal locations (crazy263).
    text = re.sub(
        r"\b(?:mera|meri|my)?\s*(?:dost|bhai|behen|"
        r"girlfriend|boyfriend|partner)\s+[A-Z]\w+\s+"
        r"(?:ke|ki)\s+(?:ghar|flat|makan|school|office)"
        r"(?:\s+ke\s+(?:paas|pass))?",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:ghar\s+ka\s+)?pata\b[^,]*?"
        r"(?=,|\bweather\b|\bmausam\b|\bhawaman\b|"
        r"\btraffic\b|$)",
        " ", text, flags=re.IGNORECASE)
    # Devanagari labelled phone (crazy245): the label
    # itself is personal context once the number is gone.
    text = re.sub(
        r"(?:मेरा|मेरी|माझा|माझी)?\s*(?:मोबाइल|फोन)\s*"
        r"(?:नंबर|नम्बर)?\s*[\d\s-]*",
        " ", text)
    # Personal-context phrases: the lookup is about the
    # public figure, not the user's home/self.
    text = re.sub(
        r"\b(mera|meri|mere|my|hamara|hamari)\s+"
        r"(?:(ghar|home|address|flat|house|makan|mohalla|"
        r"area|office|daftar|school|college|hostel|train|"
        r"ticket|flight|bus|score|exam|phone|"
        r"number|email)\s+){1,3}"
        r"(\s*(ke paas|ke pass|near|par|mein)\b)?",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(my|mera|meri|mere)\b", " ", text,
                  flags=re.IGNORECASE)
    for term in private_terms or ():
        if isinstance(term, str) and len(term.strip()) >= 3:
            text = re.sub(re.escape(term.strip()), " ", text,
                          flags=re.IGNORECASE)
    text = " ".join(text.split()).strip(" ,?")
    low = text.lower()
    additions = []
    words = _CATEGORY_WORDS.get(category or "", "")
    if words and not any(w in low for w in words.split()):
        additions.append(words)
    if place and isinstance(place, str) and \
            place.lower() not in low:
        additions.append(place)
    date_word = _DATE_WORDS.get(date_offset_days or 0, "")
    if date_offset_days:
        # Follow-up "aur kal" inherits today's wording;
        # the searched date must move, not cache-hit today.
        text = re.sub(
            r"\b(aaj|abhi|aata|today|tonight|kal|parso|"
            r"udya|tomorrow|yesterday)\b", " ", text,
            flags=re.IGNORECASE)
        text = " ".join(text.split())
        low = text.lower()
    if date_word and date_word not in low and not re.search(
            r"\b(aaj|kal|parso|udya|abhi|today|tomorrow|"
            r"yesterday)\b", low):
        additions.append(date_word)
    if not text and not additions:
        return None
    # Truncation must never eat the resolved place/date:
    # they are what makes the search the right search.
    suffix = " ".join(additions)
    budget = 160 - (len(suffix) + 1 if suffix else 0)
    if len(text) > budget:
        text = text[:max(0, budget)].rsplit(" ", 1)[0]
    full = " ".join(part for part in (text, suffix)
                    if part).strip()
    return full[:160] or None


def _is_search_host(host):
    return host in _SEARCH_HOSTS or bool(re.fullmatch(
        r"(www\.)?google\.[a-z]{2,3}(\.[a-z]{2})?", host))


def _host_label(url):
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""
    # Only a real web page is provenance: chrome://settings
    # or about:blank observed instead of the search tab is
    # not a source (crazy144 own-tab identity).
    if not host or parsed.scheme not in ("http", "https"):
        return ""
    if _is_search_host(host):
        # Snippets on a results page: name the page we
        # actually read, never pretend a publisher.
        return f"{host} search results"
    return host


def extract_results(text, *, url="", title="", category=None,
                    query="", fetched_at=None):
    """Evidence lines from an observed page, or raise.

    Deterministic: lines carrying a figure (news headlines
    exempt) with query-token overlap, boilerplate/query-echo
    dropped, instruction/secret sanitised.  Up to three
    distinct-figure lines so conflicting snippets surface
    side by side instead of one being picked silently."""
    from friday.verification.screenshot_evidence import (
        is_blocked_page)
    if is_blocked_page(text if isinstance(text, str) else "",
                       url or "", title or ""):
        raise _unavailable("blocked")
    source = _host_label(url)
    if not source:
        raise _unavailable("unprovenanced", "no source host")
    if not isinstance(text, str) or not text.strip():
        raise _unavailable("empty")
    def _tokens(s):
        # Latin + Devanagari words: Hindi/Marathi evidence
        # lines are evidence too (crazy144).
        return set(re.findall(
            r"[a-z]{3,}|[ऀ-ॿ]{2,}", s.lower()))

    raw_query_tokens = _tokens(query)
    query_tokens = set(raw_query_tokens)
    # Category synonyms count as overlap ("latest news" ->
    # a "headlines" line is on-topic evidence).
    category_words = {
        "weather": {"weather", "mausam", "hawaman", "rain",
                    "temperature", "degree", "degrees",
                    "मौसम", "हवामान", "डिग्री", "पाऊस",
                    "बारिश"},
        "score": {"score", "wicket", "wickets", "overs",
                  "runs", "match", "स्कोर"},
        "price": {"price", "rate", "rupees", "dollars",
                  "points", "bhav", "भाव", "किंमत"},
        "news": {"news", "headlines", "headline", "khabar",
                 "samachar", "batmi", "खबर", "बातमी",
                 "समाचार"},
        "traffic": {"traffic", "jam", "delay", "road",
                    "वाहतूक", "ट्रॅफिक"},
        "transit": {"train", "flight", "late", "delay",
                    "status", "running", "ट्रेन", "विमान"},
        "holiday": {"holiday", "chhutti", "chutti", "sutti",
                    "छुट्टी", "सुट्टी"},
    }.get(category or "", set())
    query_tokens |= category_words
    # Entity tokens (crazy144): the named thing/city in the
    # query.  A line about a different entity (Australia
    # for an India score, Delhi for Thane weather, TCS for
    # Reliance) is not evidence for this question, however
    # on-category it is.  Synonyms count (sone=gold).
    _generic = category_words | {
        "today", "tomorrow", "yesterday", "latest", "live",
        "current", "kya", "hai", "batao", "bata", "mein",
        "par", "aur", "bhi", "kitna", "kitni", "kitne",
        "kaisa", "kaisi", "abhi", "aaj", "kal", "udya",
        "the", "for", "and", "what", "how", "chal", "raha",
        "rahi", "hoga", "hogi", "price", "rate", "share",
        "stock", "status", "update", "news", "weather",
        "score", "match", "train", "flight", "traffic",
        "mat", "nahi", "nako", "lekin", "kab", "holiday",
        # Ask verbs are not entities (crazy263):
        # "score sanga" searches the score.
        "sanga", "sang", "sunao", "dikhao", "sodun",
    }
    _synonyms = [
        {"sone", "sona", "gold", "सोने", "सोन्याचा"},
        {"chandi", "silver"},
        {"dollar", "dollars", "usd"},
        {"euro", "eur"}, {"pound", "gbp"},
        {"baarish", "barish", "rain", "paus", "पाऊस"},
        {"mausam", "weather", "hawaman", "मौसम", "हवामान"},
        {"khabar", "news", "samachar", "batmi", "खबर"},
        {"thane", "ठाणे"}, {"pune", "पुणे"},
        {"mumbai", "मुंबई"}, {"india", "bharat", "भारत"},
        {"petrol", "पेट्रोल"}, {"diesel", "डिझेल"},
        {"chhutti", "chutti", "sutti", "holiday",
         "छुट्टी", "सुट्टी"},
        {"score", "स्कोर", "स्कोअर"},
        {"traffic", "ट्रॅफिक", "ट्रैफिक", "वाहतूक"},
    ]
    # Synonyms count as overlap too (crazy354): a
    # "sone cha dar aaj" ask must match a "Gold price
    # today" line, not die on token overlap before the
    # kind/entity logic ever runs.
    for _group in _synonyms:
        if raw_query_tokens & _group:
            query_tokens |= _group
    if raw_query_tokens & {"aaj", "abhi", "aata"}:
        query_tokens.add("today")
    if "udya" in raw_query_tokens:
        query_tokens.add("tomorrow")
    entities = []
    for tok in raw_query_tokens - _generic:
        group = next((g for g in _synonyms if tok in g),
                     {tok})
        entities.append(group)
    # Past evidence is not current evidence: a yesterday /
    # last-year / old-year line never answers a today /
    # latest / live question.
    asks_past = bool(re.search(
        r"\b(yesterday|kal raat|last week|last year)\b",
        query.lower()))
    try:
        fetched_year = time.localtime(
            fetched_at).tm_year if isinstance(
                fetched_at, (int, float)) else \
            time.localtime().tm_year
    except (OverflowError, OSError, ValueError):
        fetched_year = time.localtime().tm_year
    # Same-name qualifier identity (crazy173): when the
    # query names a region qualifier (Cambridge UK,
    # Hyderabad India), evidence without that qualifier is
    # a different place, however on-category it is.
    _qualifiers = {
        "uk", "usa", "uae", "india", "pakistan", "canada",
        "australia", "massachusetts", "illinois", "bihar",
        "maharashtra", "england", "scotland", "wales",
        "france", "ontario", "texas", "missouri", "ohio",
        "california", "florida", "georgia", "virginia",
        "colorado", "washington", "oregon", "arizona",
        "pennsylvania", "michigan", "telangana", "karnataka",
        "gujarat", "rajasthan", "kerala", "punjab", "haryana",
        "assam", "odisha", "pradesh", "nadu", "bengal",
        # Currency/place identity (crazy245): a Singapore
        # dollar is not a US dollar and Dubai gold is not
        # India gold; the qualifier must be in evidence.
        "dubai", "singapore", "canadian", "australian",
        "zealand", "hong", "kong", "swiss", "japanese",
    } & set(re.findall(r"[a-z]+", query.lower()))
    # Numeric/alphanumeric identity (crazy173, widened
    # crazy191): a named train/flight number (12951,
    # AI202, spaced "AI 202", 4-digit train 5621) must
    # appear in the evidence; a neighbouring number is a
    # different service, not evidence for this one.
    def _service_ids(s):
        low_s = s.lower()
        ids = set(re.findall(
            r"\b[a-z]{1,3}\d{2,}\b|\b\d[a-z]\d{2,}\b", low_s))
        ids |= {a + b for a, b in re.findall(
            r"\b([a-z]{2}|\d[a-z])\s+(\d{3,4})\b", low_s)}
        if category == "transit":
            ids |= set(re.findall(r"\b\d{4,6}\b", low_s))
        return ids

    _ids = _service_ids(query)
    # Versus identity (crazy191): both named sides must be
    # in the evidence; Mumbai vs Delhi is not Mumbai vs
    # Chennai however on-category the score is.
    _vs = re.search(
        r"\b([a-z]{3,})\s+(?:vs|versus)\s+([a-z]{3,})\b",
        query.lower())
    # Distinguishing corporate suffix (crazy191): Reliance
    # Power is not Reliance Industries.
    _distinguishers = {
        "industries", "power", "motors", "bank", "pharma",
        "steel", "cement", "finance", "financial", "energy",
        "petroleum", "chemicals", "textiles", "airlines",
        "hotels", "hospital", "hospitals", "university",
        "college", "ports", "life", "insurance", "capital",
        "securities", "airports",
    } & set(re.findall(r"[a-z]+", query.lower()))
    # Karat identity (crazy245): 22-karat gold is a
    # different figure from 24-karat gold.
    _karat = set(re.findall(
        r"\b(\d{1,2})\s*(?:karat|carat|k)\b", query.lower()))
    # Hallmark purity identity (crazy284): 916 gold is a
    # different figure from 999 gold.
    _purity = set(re.findall(
        r"\b(916|999|750|585)\b", query.lower()))
    # Date-word identity (crazy191): tomorrow's figure is
    # not today's evidence and vice versa.
    _q_low = query.lower()
    _date_syn = {"aaj": "today", "abhi": "today",
                 "aata": "today", "udya": "tomorrow"}
    _q_date_words = {
        _date_syn.get(w, w) for w in
        re.findall(r"[a-z]+", _q_low)} & {
            "today", "tomorrow", "yesterday"}
    seen_figures = set()
    results = []
    saw_wall = False
    for raw in re.split(r"\n+|(?<=[.?!])\s+", text):
        line = " ".join(raw.split()).strip(" -|")
        if len(line) < 10 or len(line) > 240:
            continue
        if line.lower() in _BOILERPLATE:
            continue
        if line.lower() == query.lower():
            continue
        # Sign-in/subscribe wall lines are not evidence
        # (crazy173): the figure behind a wall was not
        # actually read; remember the wall for the honest
        # read-back if nothing else survives.
        if re.search(
                r"\b(sign in|log in|subscribe|paywall)\b"
                r"[^.?!]{0,30}\b(to view|to read|to continue|"
                r"required)\b"
                r"|\b(members only|premium content|"
                r"subscribers only|for subscribers)\b"
                r"|\b(create (free )?account|register|sign up)"
                r"\b[^.?!]{0,20}\b(to view|to read|to continue)\b"
                r"|साइन इन|लॉग इन", line, re.IGNORECASE):
            saw_wall = True
            continue
        # No-results boilerplate is not a headline.
        if re.search(
                r"\bno results?\b|\bnot found\b|\b0 results?\b"
                r"|\bdid not match\b|\bno matching\b"
                r"|\btry (different|other) keywords\b"
                r"|कोई परिणाम नहीं|परिणाम नहीं मिला|निकाल नाही",
                line, re.IGNORECASE):
            continue
        # SEO/listicle and prediction/target lines are not
        # current evidence (crazy173): a price target or
        # "top 10 places" figure is not the live figure.
        if re.search(
                r"\b(top\s*\d+|best\b[^.?!]{0,30}\b(app|places|"
                r"hotels|things)|places to visit|download\b"
                r"[^.?!]{0,20}\bapp)\b", line, re.IGNORECASE):
            continue
        if category in ("price", "score") and re.search(
                r"\b(prediction|predicted|price target|"
                r"target price|target\s+\d|forecast price|"
                r"expected to (reach|hit|score|rise|fall)|"
                r"could (hit|reach|rise|fall)|"
                r"may (rise|fall) to|analysts? (expect|say)|"
                r"experts? say|will (reach|score|hit|rise|"
                r"fall)|forecast|"
                r"likely to (reach|hit|rise|fall|score)|"
                r"set to (score|reach|hit|rise|fall)|"
                r"unconfirmed|rumours?|rumors?)\b",
                line, re.IGNORECASE):
            continue
        # Sponsored/ad/commerce lines are demoted out of
        # evidence: an ad's figure is not a checked live
        # fact (crazy191: affiliate/buy-now/Devanagari ad).
        if re.match(r"(sponsored|advertisement|promoted|"
                    r"partner content|paid post|advertorial|"
                    r"brand studio|press release|"
                    r"in association with|content partner|"
                    r"ads?|affiliate)\b", line,
                    re.IGNORECASE) or \
                re.match(r"(buy now|shop now|order now)\b",
                         line, re.IGNORECASE) or \
                re.match(r"(प्रायोजित|जाहिरात)\b", line) or \
                re.search(r"\bsponsored\b|\baffiliate\b|"
                          r"\badvertisement\b|^\[ad\]|"
                          r"[-–—]\s*ad$",
                          line, re.IGNORECASE):
            continue
        # Rumour/unconfirmed is not evidence in any lane,
        # news included (crazy245): a rumoured resignation
        # is not a headline fact.
        if re.search(
                r"\b(unconfirmed|rumours?|rumors?)\b", line,
                re.IGNORECASE):
            continue
        # Hearsay is not evidence in any lane (crazy263):
        # "sources say", afwah, suna hai and a WhatsApp
        # forward never carry a checked figure.
        if re.search(
                r"\b(sources say|afwah|afwaah|suna hai|"
                r"whatsapp forward|forwarded message|"
                r"log keh rahe|charcha hai|viral post|"
                r"dost ke hisaab se|instagram (reel|post)|"
                r"whatsapp status|telegram|snapchat|"
                r"reddit|discord|signal group|quora|"
                r"twitter post|tweet|"
                r"(bhai|behen|dost|mummy|mom|papa|kisi|"
                r"padosi|dukandaar|rishtedaar|watchman|"
                r"\w+ (?:wala|wale|wali)) ne "
                r"(bola|kaha|bataya)|"
                r"threads post|linkedin post|"
                r"instagram (?:reel|post|story)|"
                r"group chat|viral (?:post|video)|"
                r"(?:mein|me) suna|"
                r"youtube video|facebook post)\b",
                line, re.IGNORECASE):
            continue
        # Currency-qualifier identity (crazy263): an
        # Australian/Canadian/Hong Kong dollar is not a
        # US dollar, however on-category the rate is.
        _curr_q = (r"(australian|canadian|singapore|"
                   r"hong kong|new zealand|us|american|"
                   r"taiwan|fiji|egyptian|lebanese|syrian|"
                   r"british|pakistani|indian|nepalese|"
                   r"sri lankan|bangladeshi|swiss|french|cfa|"
                   r"brunei|bahamian|barbadian|belize|"
                   r"bermudian|cayman|fijian|guyanese|"
                   r"jamaican|liberian|namibian|solomon|"
                   r"surinamese|trinidad|zimbabwean|"
                   r"ghanaian|kenyan|nigerian|sudanese)\s+"
                   r"(dollars?|pounds?|rupees?|francs?)\b")
        _line_q = re.search(_curr_q, line, re.IGNORECASE)
        _query_q = re.search(_curr_q, query, re.IGNORECASE)
        if _line_q:
            _norm = lambda q: "us" if q in (
                "us", "american") else q
            _line_cur = _line_q.group(2).lower().rstrip("s")
            if _query_q and _line_cur == \
                    _query_q.group(2).lower().rstrip("s"):
                if _norm(_line_q.group(1).lower()) != _norm(
                        _query_q.group(1).lower()):
                    continue
            elif not _query_q and re.search(
                    r"\b" + _line_cur + r"s?\b",
                    query, re.IGNORECASE):
                # A qualified currency never answers a
                # generic ask (crazy354): Brunei dollar
                # is not "the dollar rate".  The default
                # qualifier (US dollar, British pound,
                # Indian rupee, Swiss franc) still does.
                _default = {"dollar": "us", "pound": "british",
                            "rupee": "indian",
                            "franc": "swiss"}.get(_line_cur)
                if _norm(_line_q.group(1).lower()) != _default:
                    continue
        # Forecast-as-current (crazy245): an expected/
        # forecast figure never answers a today ask,
        # whatever the category; it is exactly the right
        # evidence for a tomorrow ask, and a current
        # figure with a figureless forecast tail survives.
        if "tomorrow" not in _q_date_words:
            _fc = re.search(
                r"\b(expected|forecast|predicted)\b",
                line, re.IGNORECASE)
            if _fc and re.search(r"\d", line[_fc.start():]):
                continue
        if not asks_past and re.search(
                r"\b(yesterday|last year|last week|"
                r"last month|purani|purana|juna|juni)\b"
                r"|\b\d+\s+days?\s+ago\b"
                r"|\b(weeks?|months?|fortnight)\s+old\b"
                r"|\b(one|two|three|four|five|six|seven|"
                r"eight|nine|ten|eleven|twelve|\d+)\s+"
                r"(days?|weeks?|months?)\s+old\b"
                r"|\ba day old\b"
                r"|दिवस (जुना|जुनी)", line,
                re.IGNORECASE):
            continue
        if not asks_past and any(
                int(y) < fetched_year for y in re.findall(
                    r"\b((?:19|20)\d{2})\b", line)):
            continue
        figures = tuple(re.findall(r"\d[\d,]*(?:\.\d+)?", line))
        if category not in ("news", "holiday") and not figures:
            continue
        tokens = _tokens(line)
        if query_tokens and not (tokens & query_tokens):
            continue
        # Wrong-kind evidence (crazy245): a weather figure
        # line is not score evidence however fresh, e.g.
        # when the user refused the weather clause.  A
        # line naming both kinds keeps its own category.
        _kind_words = {
            "weather": {"weather", "mausam", "hawaman",
                        "temperature", "paus", "baarish"},
            "score": {"score", "wicket", "wickets", "overs",
                      "dhawa", "dhavsankhya"},
            "price": {"price", "rate", "bhav", "dar",
                      "kimmat", "daam", "sone", "gold"},
            "news": {"news", "headline", "headlines",
                     "khabar", "batmi", "samachar",
                     "vrutt"},
            "traffic": {"traffic", "jam", "jaam",
                        "wahatuk", "vahatuk"},
            "transit": {"train", "flight", "metro",
                        "local", "bus", "ferry"},
            "holiday": {"holiday", "chhutti", "sutti"},
        }
        _line_kinds = {k for k, words in _kind_words.items()
                       if tokens & words}
        # Only a kind the query never named is refused
        # evidence; a query naming that kind (cache-key
        # probes aside) keeps its line.
        _query_kinds = {k for k, words in _kind_words.items()
                        if raw_query_tokens & words}
        if category in _kind_words and _line_kinds and \
                category not in _line_kinds and \
                not (_line_kinds & _query_kinds):
            continue
        # A compound ask naming two kinds (crazy354:
        # weather+batmi, score+sone-dar) keeps a line
        # for either named kind; its entity belongs to
        # the other clause, not this line.
        _compound_kind = bool(
            (_line_kinds & _query_kinds) - {category}
            or (len(_query_kinds) > 1
                and _line_kinds & _query_kinds))
        if entities and not _compound_kind and not any(
                tokens & group for group in entities):
            continue
        if _qualifiers and not _qualifiers <= set(
                re.findall(r"[a-z]+", line.lower())):
            continue
        if _ids and not _ids <= _service_ids(line):
            continue
        if _vs and not {_vs.group(1), _vs.group(2)} <= \
                set(re.findall(r"[a-z]+", line.lower())):
            continue
        if _distinguishers and not _distinguishers <= \
                set(re.findall(r"[a-z]+", line.lower())):
            continue
        if _karat and not _karat <= set(re.findall(
                r"\b(\d{1,2})\s*(?:karat|carat|k)\b",
                line.lower())):
            continue
        if _purity and not _purity <= set(re.findall(
                r"\b(916|999|750|585)\b", line.lower())):
            continue
        _line_date_words = {
            _date_syn.get(w, w) for w in
            re.findall(r"[a-z]+", line.lower())} & {
                "today", "tomorrow", "yesterday"}
        # Future-dated evidence never answers a today /
        # yesterday ask.  A tomorrow ask may still surface
        # a today-labelled snippet from the tomorrow
        # search; compose labels that stale instead of
        # dropping the only checked line (crazy100 lane).
        if _q_date_words in ({"today"}, {"yesterday"}) \
                and _line_date_words and not (
                    _q_date_words & _line_date_words):
            continue
        clean = sanitise_fetched_text(line)
        if not clean:
            continue
        if category not in ("news", "holiday") and \
                not re.search(r"\d", clean):
            continue
        if figures in seen_figures and results:
            continue
        seen_figures.add(figures)
        results.append({"text": clean, "source": source,
                        "fetched_at": fetched_at})
        if len(results) >= 3:
            break
    if not results:
        if saw_wall:
            raise _unavailable("wall")
        raise _unavailable("empty", "no evidence line")
    return results


class LiveLookupLane:
    """Surface-backed live lookup with freshness cache."""

    def __init__(self, *, surface_provider, enabled_provider=None,
                 clock=time.time, private_terms_provider=None,
                 timeout_s=25.0):
        self._surface_provider = surface_provider
        self._enabled_provider = enabled_provider
        self._clock = clock
        self._private_terms_provider = private_terms_provider
        self._timeout_s = timeout_s
        self._cache = {}
        self._lock = threading.Lock()
        # Diagnostics without query text (privacy).
        self.last_status = {"state": "never_run"}

    def _enabled(self):
        if self._enabled_provider is None:
            return True
        try:
            # Only an explicit True enables a lookup: 0,
            # "off" or None from a broken provider is off.
            return self._enabled_provider() is True
        except Exception:  # noqa: BLE001 - unknown = cannot check
            return False

    def __call__(self, query, *, category=None,
                 date_offset_days=0, place=None):
        if not self._enabled():
            self.last_status = {"state": "toggle_off"}
            raise _unavailable("toggle_off")
        private = ()
        if self._private_terms_provider is not None:
            try:
                private = self._private_terms_provider() or ()
            except Exception as exc:  # noqa: BLE001
                # Private terms unknown: searching anyway could
                # type the user's name into the query. Refuse.
                self.last_status = {"state": "privacy_refused"}
                raise _unavailable(
                    "privacy", type(exc).__name__) from exc
            if isinstance(private, str):
                private = (private,)
        search_query = minimise_query(
            query, category=category, place=place,
            date_offset_days=date_offset_days,
            private_terms=private)
        if search_query is None:
            self.last_status = {"state": "privacy_refused"}
            raise _unavailable("privacy")
        key = (category, date_offset_days or 0,
               search_query.lower())
        window = FRESHNESS_SECONDS.get(category or "", 3600)
        with self._lock:
            cached = self._cache.get(key)
            if cached and 0 <= \
                    self._clock() - cached[0] <= window:
                self.last_status = {"state": "cache_hit",
                                    "category": category}
                return [dict(r) for r in cached[1]]
            results = self._fetch(search_query, category)
            # Bounded cache (crazy104): distinct queries
            # grew this dict forever and expired entries
            # were never evicted.  Purge entries past the
            # longest freshness window, then cap by
            # oldest fetch; a fresh hit is unaffected.
            _now = self._clock()
            _max_window = max(
                FRESHNESS_SECONDS.values(), default=3600)
            for _stale in [k for k, v in self._cache.items()
                           if _now - v[0] > _max_window]:
                del self._cache[_stale]
            self._cache[key] = (results[0]["fetched_at"],
                                [dict(r) for r in results])
            while len(self._cache) > _CACHE_MAX:
                _oldest = min(self._cache,
                              key=lambda k: self._cache[k][0])
                del self._cache[_oldest]
            self.last_status = {"state": "fetched",
                                "category": category}
            return results

    def _fetch(self, search_query, category):
        try:
            surface = self._surface_provider()
        except Exception as exc:  # noqa: BLE001
            raise _unavailable("no_surface", type(exc).__name__)
        if surface is None:
            raise _unavailable("no_surface")
        box = {}

        def run():
            try:
                box["results"] = self._transport(
                    surface, search_query, category)
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        worker = threading.Thread(
            target=run, name="jarvis-live-lookup", daemon=True)
        worker.start()
        worker.join(self._timeout_s)
        if worker.is_alive():
            # Late result is discarded, never cached/shipped.
            self.last_status = {"state": "timeout",
                                "category": category}
            raise _unavailable("timeout")
        if "error" in box:
            raise box["error"]
        return box["results"]

    def _transport(self, surface, search_query, category):
        open_fn = getattr(surface, "open", None)
        observe_fn = getattr(surface, "observe", None)
        if callable(open_fn) and callable(observe_fn):
            url = _SEARCH_URL + quote_plus(search_query)
            try:
                open_fn(url)
                obs = observe_fn()
            except LiveLookupUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001
                raise _unavailable(
                    "fetch_failed", type(exc).__name__)
            text = getattr(obs, "text", None)
            obs_url = getattr(obs, "url", None)
            title = getattr(obs, "title", None)
            if isinstance(obs, dict):
                text = obs.get("text")
                obs_url = obs.get("url")
                title = obs.get("title")
            # Own-tab identity: we opened a search URL, so
            # the observed page must be that search page.
            # Mail/settings/another site means the surface
            # showed a different tab; its text is not
            # evidence and may be private.
            if isinstance(obs_url, str) and obs_url:
                try:
                    _obs_host = (urlparse(obs_url).hostname
                                 or "").lower()
                except Exception as exc:  # noqa: BLE001
                    raise _unavailable(
                        "wrong_tab",
                        type(exc).__name__) from exc
                if not _is_search_host(_obs_host):
                    raise _unavailable(
                        "wrong_tab", _obs_host or "no host")
            return extract_results(
                text if isinstance(text, str) else "",
                url=obs_url if isinstance(obs_url, str) and
                obs_url else url,
                title=title if isinstance(title, str) else "",
                category=category, query=search_query,
                fetched_at=self._clock())
        search_fn = getattr(surface, "search_web", None)
        if callable(search_fn):
            try:
                result = search_fn(search_query)
            except Exception as exc:  # noqa: BLE001
                raise _unavailable(
                    "fetch_failed", type(exc).__name__)
            if not isinstance(result, dict) or \
                    result.get("ok") is not True:
                error = ""
                if isinstance(result, dict):
                    error = str(result.get("error") or "")
                if re.search(r"captcha|verify|blocked", error,
                             re.IGNORECASE):
                    raise _unavailable("blocked")
                # Never echo the transport's error text: it
                # can carry addresses/keys into logs/reasons.
                raise _unavailable("fetch_failed",
                                   "search lane failed")
            url = result.get("url")
            if not isinstance(url, str) or not url:
                # Omnibox search in the real Chrome tab: the
                # lane identity is the provenance we have.
                url = "https://www.google.com/search"
            return extract_results(
                result.get("text") if isinstance(
                    result.get("text"), str) else "",
                url=url, category=category,
                query=search_query, fetched_at=self._clock())
        raise _unavailable("no_surface", "no search lane")
