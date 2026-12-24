"""Browserless web search + gather — real information without a browser (M16).

The Playwright ``BrowserController`` is the only browser-based search path in the
codebase; when no controller is available (as in the capability benchmark) the
research path could gather nothing and every GATHER requirement went UNMET. This
module fills that gap with a plain-HTTP search + best-effort page read — no
browser, no new dependency. Every request (search providers AND untrusted
result pages, every redirect hop) goes through
``friday.safety.web_fetch.pinned_fetch``: DNS is resolved once per hop, every
resolved address must be globally routable, the connection is pinned to a
validated IP (TLS still verifies the hostname), and bodies are read in chunks
under a hard wire+decoded cap, so DNS rebinding and decompression bombs
cannot steer or exhaust the fetcher.

Design notes (see .kiro/specs/m16-research-competence/design.md):
- A general ``Search_Provider`` interface is expressed as an *ordered list of
  backend functions*; the DuckDuckGo hosts are module-level configuration DATA,
  never per-site conditional branching (Axiom 15).
- HTML is parsed with the standard library only (``html.parser`` / bounded regex);
  ``bs4``/``lxml`` are intentionally not used. ``uddg=`` redirects are decoded with
  the shared ``_decode_ddg_redirect`` helper from ``research.py`` (no duplication).
- All network I/O is gated by ``FRIDAY_DRY_RUN`` — under dry-run no client is
  constructed and no request is issued.
- Every error path degrades to a descriptive ``ResearchResult`` and never raises to
  the caller, so the Evidence Law remains the sole judge of a satisfied requirement.
- Gathered findings additionally become M15 World Model v2 beliefs (provenance from
  result URLs, freshness for recency), returned on ``ResearchResult.beliefs`` for a
  future kernel/world consumer to ingest.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Callable, List, Optional

from friday.capabilities.research import (
    ResearchResult, _canonical_url, _decode_ddg_redirect,
    _landed_url_ok)
from friday.safety.web_fetch import pinned_fetch
from friday.verification.evidence_law import ExecutionEvidence

logger = logging.getLogger(__name__)


def _clamp_timeout(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 10.0
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 10.0
    if number != number or number in (float("inf"), float("-inf")):
        return 10.0
    return max(0.1, min(number, 60.0))


def _clamp_int(value, default, lo, hi) -> int:
    if isinstance(value, bool):
        return default
    try:
        return max(lo, min(int(value), hi))
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_hit_url(url) -> str:
    """http(s) destination without embedded credentials, else ""."""
    if not isinstance(url, str) or len(url) > 8192:
        return ""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname \
            or parts.username or parts.password or port == 0:
        return ""
    # A search hit is recorded as a source and fetched: private/
    # loopback/encoded-IP destinations are never sources.
    if not _landed_url_ok(url):
        return ""
    return url


class SearchProviderError(RuntimeError):
    """Provider answered badly (non-200/unparseable): distinct
    from a genuine empty result set."""

# Hard body caps (wire + decoded) for every fetch in this module.
_SEARCH_MAX_BYTES = 1_000_000
_PAGE_MAX_BYTES = 2_000_000

# --- Search_Provider configuration DATA (NOT site-specific logic, Axiom 15) ---
_PRIMARY_HOST = "html.duckduckgo.com"   # POST form {"q": query}
_FALLBACK_HOST = "lite.duckduckgo.com"  # GET  ?q=query
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
# Research recency: findings are treated as fresh for ~6 hours (does not change the
# Belief default of 86400s).
RESEARCH_HALF_LIFE = 21600.0

# Upper bound on parsed hits regardless of body size (defensive).
_MAX_HITS = 25


@dataclass
class SearchHit:
    """One search result: a real destination URL, a snippet, and a title."""

    url: str
    snippet: str
    title: str = ""


@dataclass
class SearchOutcome:
    """Outcome of walking the provider list for a query."""

    hits: List[SearchHit]
    ok: bool
    error: str = ""
    host_used: str = ""


# --------------------------------------------------------------------------- #
# Parsing (stdlib only)
# --------------------------------------------------------------------------- #


class _DDGResultParser(HTMLParser):
    """Extract ``result__a`` links (+ text) and ``result__snippet`` text.

    Robust to malformed/adversarial markup: it only reads attributes and text, never
    executes anything, and never raises out of ``feed`` for well-formed-ish input.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hits: List[SearchHit] = []
        self._cur_href: Optional[str] = None
        self._in_anchor = False
        self._anchor_text_parts: List[str] = []
        self._in_snippet = False
        self._snippet_parts: List[str] = []
        self._pending_snippet = ""

    @staticmethod
    def _classes(attrs) -> str:
        for name, value in attrs:
            if name == "class" and value:
                return value
        return ""

    @staticmethod
    def _href(attrs) -> str:
        for name, value in attrs:
            if name == "href" and value:
                return value
        return ""

    def handle_starttag(self, tag: str, attrs) -> None:
        classes = self._classes(attrs).split()
        if tag == "a" and "result__a" in classes:
            self._in_anchor = True
            self._anchor_text_parts = []
            self._cur_href = _decode_ddg_redirect(self._href(attrs))
        elif "result__snippet" in classes:
            self._in_snippet = True
            self._snippet_parts = []

    def handle_data(self, data: str) -> None:
        # Bounded accumulation: adversarial markup must not grow
        # title/snippet parts without limit inside one anchor.
        if self._in_anchor and sum(
                len(p) for p in self._anchor_text_parts) < 2000:
            self._anchor_text_parts.append(data[:2000])
        if self._in_snippet and sum(
                len(p) for p in self._snippet_parts) < 4000:
            self._snippet_parts.append(data[:4000])

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_anchor:
            self._in_anchor = False
            title = "".join(self._anchor_text_parts).strip()[:300]
            url = _safe_hit_url(self._cur_href or "")
            # Attach the most recent snippet if one was seen just before/after.
            snippet = self._pending_snippet[:1000]
            self._pending_snippet = ""
            # Unsafe/empty destinations must not consume the
            # hit cap and starve later valid results.
            if url and len(self.hits) < _MAX_HITS:
                self.hits.append(SearchHit(
                    url=url, snippet=snippet, title=title))
            self._cur_href = None
        elif self._in_snippet:
            # A snippet may close before or after its anchor; buffer it and also
            # backfill the most recent hit that has no snippet yet.
            self._in_snippet = False
            text = "".join(self._snippet_parts).strip()[:1000]
            if text:
                backfilled = False
                for hit in reversed(self.hits):
                    if not hit.snippet:
                        hit.snippet = text
                        backfilled = True
                        break
                if not backfilled:
                    self._pending_snippet = text


def parse_ddg_html(body: str) -> List[SearchHit]:
    """Parse a DuckDuckGo HTML results body into a bounded list of ``SearchHit``.

    Uses the standard-library HTML parser. A body with no result markers yields an
    empty list. Adversarial/malformed markup is handled as text only and never
    raises. The total number of hits is bounded by ``_MAX_HITS``.
    """
    if not isinstance(body, str) or not body:
        return []
    body = body[:2_000_000]
    parser = _DDGResultParser()
    try:
        parser.feed(body)
        parser.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("search HTML parse failed (%s); "
                       "regex fallback used", type(exc).__name__)
        return _regex_fallback(body)
    hits = [h for h in parser.hits if h.url]
    if not hits:
        hits = _regex_fallback(body)
    return hits[:_MAX_HITS]


_ANCHOR_RE = re.compile(
    r'<a[^>]*class="[^"]*(?<![\w-])result__a(?![\w-])[^"]*"'
    r'[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _regex_fallback(body: str) -> List[SearchHit]:
    """Bounded regex extraction of result anchors — a defensive parser fallback."""
    hits: List[SearchHit] = []
    for match in _ANCHOR_RE.finditer(body):
        if len(hits) >= _MAX_HITS:
            break
        href = _safe_hit_url(_decode_ddg_redirect(match.group(1) or ""))
        if not href:
            continue
        title = _TAG_RE.sub("", match.group(2) or "").strip()[:300]
        hits.append(SearchHit(url=href, snippet="", title=title))
    return hits


# --------------------------------------------------------------------------- #
# Search_Provider backends (ordered) + http_search
# --------------------------------------------------------------------------- #


def _search_html_ddg(
    query: str, *, timeout: float, max_results: int, fetch
) -> List[SearchHit]:
    """Primary backend: POST form ``{"q": query}`` to the HTML endpoint."""
    resp = fetch(
        "POST", f"https://{_PRIMARY_HOST}/html/",
        data={"q": query},
        headers={"User-Agent": _USER_AGENT},
        timeout=timeout, max_bytes=_SEARCH_MAX_BYTES,
    )
    if type(getattr(resp, 'status', None)) is not int \
            or resp.status != 200:
        raise SearchProviderError(f"HTTP {resp.status}")
    if not isinstance(getattr(resp, "text", None), str):
        raise SearchProviderError("response body is not text")
    return parse_ddg_html(resp.text)[:max_results]


def _search_lite_ddg(
    query: str, *, timeout: float, max_results: int, fetch
) -> List[SearchHit]:
    """Fallback backend: GET the lite endpoint with ``?q=query``."""
    resp = fetch(
        "GET", f"https://{_FALLBACK_HOST}/lite/",
        params={"q": query},
        headers={"User-Agent": _USER_AGENT},
        timeout=timeout, max_bytes=_SEARCH_MAX_BYTES,
    )
    if type(getattr(resp, 'status', None)) is not int \
            or resp.status != 200:
        raise SearchProviderError(f"HTTP {resp.status}")
    if not isinstance(getattr(resp, "text", None), str):
        raise SearchProviderError("response body is not text")
    return parse_ddg_html(resp.text)[:max_results]


_WIKIPEDIA_HOST = "en.wikipedia.org"  # OpenSearch API — resilient, no scrape-throttle
# Wikimedia's robot policy requires a descriptive User-Agent with contact info;
# a generic browser UA is 403'd. Overridable via FRIDAY_CONTACT for real deploys.
_WIKI_USER_AGENT = "FRIDAY-Operator/1.0 (https://example.com/friday; contact: friday@example.com)"


def _search_wikipedia(
    query: str, *, timeout: float, max_results: int, fetch
) -> List[SearchHit]:
    """Resilient fallback: the Wikipedia OpenSearch API (a general public-information
    source). Returns real article URLs with titles. Not scraper-throttled and needs
    no API key, so it keeps research working when HTML search engines rate-limit.

    This is a DATA-driven provider entry, not task-specific logic (Axiom 15).
    """
    resp = fetch(
        "GET", f"https://{_WIKIPEDIA_HOST}/w/api.php",
        params={
            "action": "opensearch", "search": query,
            "limit": str(max_results), "namespace": "0", "format": "json",
        },
        headers={"User-Agent": _WIKI_USER_AGENT, "Accept": "application/json"},
        timeout=timeout, max_bytes=_SEARCH_MAX_BYTES,
    )
    if type(getattr(resp, 'status', None)) is not int \
            or resp.status != 200:
        raise SearchProviderError(f"HTTP {resp.status}")
    if not isinstance(getattr(resp, "text", None), str) \
            or len(resp.text) > _SEARCH_MAX_BYTES:
        raise SearchProviderError("response body oversized/not text")
    try:
        import json as _json
        data = _json.loads(resp.text)  # [query, [titles], [descs], [urls]]
    except Exception as exc:  # noqa: BLE001
        raise SearchProviderError(
            f"unparseable response: {type(exc).__name__}") from exc
    if not isinstance(data, list):
        raise SearchProviderError("response is not a list")
    titles = data[1] if len(data) > 1 and isinstance(data[1], list) else []
    descs = data[2] if len(data) > 2 and isinstance(data[2], list) else []
    urls = data[3] if len(data) > 3 and isinstance(data[3], list) else []
    hits: List[SearchHit] = []
    for i, url in enumerate(urls[:100]):
        safe = _safe_hit_url(url)
        if not safe:
            continue
        hits.append(SearchHit(
            url=safe,
            snippet=(descs[i][:1000] if i < len(descs)
                     and isinstance(descs[i], str) else ""),
            title=(titles[i][:300] if i < len(titles)
                   and isinstance(titles[i], str) else ""),
        ))
    return hits[:max_results]


# Ordered provider list — general interface, hosts are DATA not branching. The
# Wikipedia OpenSearch API is the resilient fallback when HTML engines throttle.
_PROVIDERS: List[Callable[..., List[SearchHit]]] = [
    _search_html_ddg, _search_lite_ddg, _search_wikipedia,
]

# Backend -> host label, for reporting host_used without per-site branching.
_PROVIDER_HOSTS = {
    _search_html_ddg: _PRIMARY_HOST,
    _search_lite_ddg: _FALLBACK_HOST,
    _search_wikipedia: _WIKIPEDIA_HOST,
}


def http_search(
    query: str, *, timeout: float = 10.0, max_results: int = 10,
    fetch=None,
) -> SearchOutcome:
    """Walk the provider list in order; first provider with >=1 hit wins.

    A provider returning non-200 or raising a transport error is skipped and the
    next is tried. If every provider fails, ``ok=False`` with a descriptive error.
    Never raises to the caller. ``fetch`` is injectable for hermetic tests;
    production uses the pinned/capped fetcher.
    """
    if ((os.environ.get("FRIDAY_DRY_RUN", "0") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")
            or (os.environ.get("JARVIS_DRY_RUN", "0") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        return SearchOutcome(
            hits=[], ok=False, error="dry-run: no network")
    if not isinstance(query, str) or not query.strip():
        return SearchOutcome(hits=[], ok=False, error="empty query")
    query = query[:2000]
    timeout = _clamp_timeout(timeout)
    max_results = _clamp_int(max_results, 10, 0, _MAX_HITS)
    if max_results == 0:
        return SearchOutcome(hits=[], ok=False, error="no results requested")
    fetch = fetch if callable(fetch) else pinned_fetch
    errors: List[str] = []
    for provider in _PROVIDERS:
        host = _PROVIDER_HOSTS.get(provider, "")
        try:
            hits = provider(
                query, timeout=timeout, max_results=max_results,
                fetch=fetch)
        except Exception as exc:  # transport / SSRF / parse -> next
            from friday.exc_note import exc_note
            errors.append(f"{host}: {exc_note(exc)}")
            continue
        if isinstance(hits, list):
            hits = [h for h in hits[:_MAX_HITS]
                    if isinstance(h, SearchHit) and _safe_hit_url(h.url)]
        else:
            hits = []
        if hits:
            return SearchOutcome(hits=hits, ok=True, host_used=host)
        errors.append(f"{host}: no results")
    return SearchOutcome(
        hits=[], ok=False,
        error="all search providers failed: " + "; ".join(errors) if errors
        else "all search providers failed",
    )


# --------------------------------------------------------------------------- #
# Belief production (M15)
# --------------------------------------------------------------------------- #


def _build_beliefs(query: str, findings, source_urls, *, max_sources: int):
    """Build up to ``max_sources`` beliefs from recorded findings.

    Each belief carries research recency (``observed_at=now``,
    ``half_life_seconds=RESEARCH_HALF_LIFE``) and provenance from the supporting
    result URLs. Empty findings yield an empty list.
    """
    from friday.world.belief import Belief

    beliefs = []
    now = time.time()
    max_sources = _clamp_int(max_sources, 3, 0, 20)
    for text in list(findings or [])[:max_sources]:
        if not isinstance(text, str) or not text.strip():
            continue
        belief = Belief(
            description=f"Research finding for '{query}': {text[:200]}",
            confidence=0.5,  # unverified web finding
            source="browserless_gather",
            observed_at=now,
            half_life_seconds=RESEARCH_HALF_LIFE,
        )
        for url in list(source_urls or [])[:20]:
            if isinstance(url, str):
                belief = belief.add_supporting_observation(url)
        beliefs.append(belief)
    return beliefs


# --------------------------------------------------------------------------- #
# gather
# --------------------------------------------------------------------------- #


def gather(
    query: str,
    evidence: ExecutionEvidence,
    *,
    max_sources: int = 3,
    max_chars_per_source: int = 2500,
    timeout: float = 10.0,
    allow_loopback: bool = False,
    fetch=None,
) -> ResearchResult:
    """Browserless search + best-effort page read + evidence + belief production.

    Behavior:
    1. Dry-run: if ``FRIDAY_DRY_RUN == "1"`` return a blocked/empty result with NO
       client construction and NO network call.
    2. Search via ``http_search``; on total failure return a descriptive result.
    3. Record each non-empty snippet (bounded) and each result URL as evidence.
    4. Best-effort GET up to ``max_sources`` result pages; record 200 body text
       (bounded); skip non-200/403/errors.
    5. Build M15 beliefs from findings and attach to ``ResearchResult.beliefs``.

    Never raises to the caller.
    """
    max_sources = _clamp_int(max_sources, 3, 0, 20)
    max_chars_per_source = _clamp_int(
        max_chars_per_source, 2500, 0, 50_000)
    timeout = _clamp_timeout(timeout)
    allow_loopback = allow_loopback is True
    query = query[:2000] if isinstance(query, str) else ""
    result = ResearchResult(query=query)
    if evidence is None:
        result.error = "no evidence bundle"
        return result

    # Argument validation first: a zero budget / empty query
    # is refused as such even under dry-run, with no work.
    if max_sources == 0:
        result.error = "no sources requested"
        return result
    if max_chars_per_source == 0:
        result.error = "no read budget requested"
        return result
    if not query.strip():
        result.error = "empty query"
        result.blocked = True
        return result

    # 1. Dry-run: no client, no network.
    if ((os.environ.get("FRIDAY_DRY_RUN", "0") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")
            or (os.environ.get("JARVIS_DRY_RUN", "0") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        result.error = "dry-run: no network"
        result.blocked = True
        return result
    # 2. Search.
    search_kw = {"fetch": fetch} if fetch is not None else {}
    outcome = http_search(query, timeout=timeout,
                          max_results=max(max_sources * 2, 6),
                          **search_kw)
    if outcome.ok is not True or not outcome.hits:
        result.error = outcome.error or "no results"
        return result

    findings: List[str] = []

    # 3. Record snippets + source URLs from the search results page.
    # Canonical duplicates are one source: dedupe hits before
    # counting snippets, recording URLs or fetching pages, so
    # one page cannot inflate sources_read.
    _seen_hit_urls = set()
    _unique_hits = []
    for _hit in outcome.hits:
        _canon = _canonical_url(_hit.url)
        if _canon in _seen_hit_urls:
            continue
        _seen_hit_urls.add(_canon)
        _unique_hits.append(_hit)
    _seen_snippet_urls = set()
    for hit in _unique_hits[:max_sources]:
        snippet = hit.snippet.strip() if isinstance(
            hit.snippet, str) else ""
        bounded = snippet[:max_chars_per_source]
        if bounded and hit.url not in _seen_snippet_urls:
            _seen_snippet_urls.add(hit.url)
            source = hit.url or f"search:{query}"
            evidence.add_gathered_info(bounded, source=source)
            result.gathered_text += f"[{source}]\n{bounded}\n\n"
            result.sources_read += 1
            findings.append(bounded)
        if hit.url and max_chars_per_source > 0:
            evidence.add_source_url(hit.url)
            if hit.url not in result.source_urls:
                result.source_urls.append(hit.url)

    # 4. Best-effort page fetch (bounded count). Untrusted -> text
    # only, never exec. Search-result URLs are attacker-controlled:
    # pinned_fetch resolves+validates+pins every redirect hop
    # (loopback/private/link-local/metadata refused, DNS rebinding
    # included) and caps the body while streaming.
    # allow_loopback exists only for hermetic real-socket tests.
    fetch_urls = [h.url for h in _unique_hits if h.url][:max_sources]
    do_fetch = fetch if callable(fetch) else pinned_fetch
    page_errors = []
    for url in fetch_urls:
        try:
            resp = do_fetch(
                "GET", url,
                headers={"User-Agent": _USER_AGENT},
                timeout=timeout, max_bytes=_PAGE_MAX_BYTES,
                allow_loopback=allow_loopback)
        except Exception as exc:  # noqa: BLE001
            from friday.exc_note import exc_note
            from friday.browser_unknown import _bounded_note
            page_errors.append(
                f"{_bounded_note(url, 200)}: {exc_note(exc)}")
            continue
        if type(getattr(resp, 'status', None)) is not int \
            or resp.status != 200:
            page_errors.append(f"page: HTTP {resp.status}")
            continue
        page_text = _extract_text(resp.text)
        if not page_text:
            page_errors.append("page: no extractable text")
            continue
        bounded = page_text[:max_chars_per_source]
        if not bounded:
            continue
        evidence.add_gathered_info(bounded, source=url)
        result.gathered_text += f"[Source: {url}]\n{bounded}\n\n"
        result.sources_read += 1
        findings.append(bounded)

    if page_errors:
        # Snippets may still ground an answer, but unread
        # pages are named rather than silently skipped.
        result.error = ("some result pages could not be read: "
                        + "; ".join(page_errors[:5]))
        logger.warning("web_search %s", result.error)

    # 5. Beliefs from findings (provenance + freshness).
    if findings:
        result.beliefs = _build_beliefs(
            query, findings, result.source_urls, max_sources=max_sources
        )

    return result


_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style|template|noscript)[^>]*>.*?(?:</\1>|$)"
    r"|<!--.*?(?:-->|$)",
    re.IGNORECASE | re.DOTALL
)


def _extract_text(body: str) -> str:
    """Extract visible text from an untrusted HTML body — data only, never executed.

    Strips script/style blocks and tags with bounded regex, collapses whitespace.
    Never raises.
    """
    if not isinstance(body, str) or not body:
        return ""
    try:
        stripped = _SCRIPT_STYLE_RE.sub(" ", body[:2_000_000])
        text = _TAG_RE.sub(" ", stripped)
        return re.sub(r"\s+", " ", text).strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("web_search text extract failed (%s)",
                       type(exc).__name__)
        return ""
