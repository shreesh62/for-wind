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
    try:
        from friday.secrets_text import contains_secret
        if contains_secret(text):
            return None
    except Exception:  # noqa: BLE001 - scan failure = refuse
        return None
    text = re.sub(r"\S+@\S+", " ", text)  # email
    # Labelled identifiers: pnr/phone/pin + value.
    text = re.sub(
        r"\b(pnr|phone|mobile|number|pin ?code|aadhaar|"
        r"aadhar|account)\b\s*(no\.?|number|hai|is|:)?\s*"
        r"[\d][\d -]{3,}\d", " ", text, flags=re.IGNORECASE)
    # Long digit runs (phone/PNR/card) never go to search;
    # short numbers (train/flight/score) stay.
    text = re.sub(r"\b\d[\d -]{6,}\d\b", " ", text)
    # Personal-context phrases: the lookup is about the
    # public figure, not the user's home/self.
    text = re.sub(
        r"\b(mera|meri|mere|my|hamara|hamari)\s+"
        r"(?:(ghar|home|address|flat|house|makan|mohalla|"
        r"area|train|ticket|flight|bus|score|exam|phone|"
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
    full = " ".join([text] + additions).strip()
    if not full:
        return None
    return full[:160]


def _host_label(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        host = ""
    if not host:
        return ""
    if host in _SEARCH_HOSTS:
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
    query_tokens = {t for t in re.findall(r"[a-z]{3,}",
                                          query.lower())}
    # Category synonyms count as overlap ("latest news" ->
    # a "headlines" line is on-topic evidence).
    query_tokens |= {
        "weather": {"weather", "mausam", "hawaman", "rain",
                    "temperature", "degree", "degrees"},
        "score": {"score", "wicket", "wickets", "overs",
                  "runs", "match"},
        "price": {"price", "rate", "rupees", "dollars",
                  "points", "bhav"},
        "news": {"news", "headlines", "headline", "khabar",
                 "samachar", "batmi"},
        "traffic": {"traffic", "jam", "delay", "road"},
        "transit": {"train", "flight", "late", "delay",
                    "status", "running"},
    }.get(category or "", set())
    seen_figures = set()
    results = []
    for raw in re.split(r"\n+|(?<=[.?!])\s+", text):
        line = " ".join(raw.split()).strip(" -|")
        if len(line) < 10 or len(line) > 240:
            continue
        if line.lower() in _BOILERPLATE:
            continue
        if line.lower() == query.lower():
            continue
        figures = tuple(re.findall(r"\d[\d,]*(?:\.\d+)?", line))
        if category != "news" and not figures:
            continue
        tokens = set(re.findall(r"[a-z]{3,}", line.lower()))
        if query_tokens and not (tokens & query_tokens):
            continue
        clean = sanitise_fetched_text(line)
        if not clean:
            continue
        if category != "news" and not re.search(r"\d", clean):
            continue
        if figures in seen_figures and results:
            continue
        seen_figures.add(figures)
        results.append({"text": clean, "source": source,
                        "fetched_at": fetched_at})
        if len(results) >= 3:
            break
    if not results:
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
            return self._enabled_provider() is not False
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
            if cached and \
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
                raise _unavailable("fetch_failed", error[:80])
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
