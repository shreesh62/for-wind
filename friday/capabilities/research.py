"""Research capability — gather real information from real sources.

NOT a ResearchPipeline. This is a reusable capability that:
1. Searches for the topic (via browser controller or desktop)
2. Opens actual result pages (not just the search results page)
3. Reads real content from those pages
4. Records source URLs + gathered text as evidence artifacts
5. Returns the gathered material so later steps can synthesize from it

The Evidence Law (ADR-023) requires that a "gather/research" requirement is
satisfied ONLY by real gathered info + source URLs. Generated text from an
LLM (without reading any page) can NEVER satisfy it. This capability is what
makes research requirements satisfiable honestly.

This is NOT an application-specific pipeline. The same capability works for:
- "research laptops" (consumer products)
- "France's position on X" (geopolitics)  
- "latest AI papers" (academic)
- "best restaurants nearby" (local)

It composes from: browser.search_web + browser.navigate + browser.read_text
+ evidence recording. Any goal that triggers a GATHER requirement runs this.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List

from friday.verification.evidence_law import ExecutionEvidence
from friday.verification.screenshot_evidence import (
    capture_browser_screenshot, is_blocked_page)

if TYPE_CHECKING:
    from friday.world.belief import Belief


def _canonical_url(url) -> str:
    """Canonical spelling for duplicate-source detection."""
    if not isinstance(url, str):
        return ""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return url
    host = (parts.hostname or "").lower().rstrip(".")
    if (parts.scheme.lower(), port) in (("http", 80),
                                        ("https", 443)):
        port = None
    # Dot segments, doubled slashes, percent-encoded
    # unreserved characters and query-parameter order are
    # spellings of one page, not distinct sources.
    import posixpath
    import re as _re
    from urllib.parse import parse_qsl, quote, urlencode

    def _unreserved(text):
        def _sub(match):
            char = chr(int(match.group(1), 16))
            return char if char.isalnum() or char in "-._~" \
                else "%" + match.group(1).upper()
        return _re.sub(r"%([0-9a-fA-F]{2})", _sub, text)

    path = posixpath.normpath(_re.sub(
        r"/+", "/", _unreserved(parts.path or "/")))
    if not path.startswith("/"):
        path = "/" + path
    path = path.rstrip("/") or "/"
    query = urlencode(sorted(
        parse_qsl(parts.query, keep_blank_values=True)),
        quote_via=quote)
    shown_host = f"[{host}]" if ":" in host else host
    return (f"{parts.scheme.lower()}://{shown_host}"
            f"{':' + str(port) if port else ''}{path}"
            f"{'?' + query if query else ''}")


@dataclass
class ResearchResult:
    """What the research capability actually gathered."""

    query: str
    sources_read: int = 0
    source_urls: List[str] = field(default_factory=list)
    gathered_text: str = ""
    blocked: bool = False
    error: str = ""
    # Reads/navigations whose outcome was UNKNOWN (empty shape with
    # last_error/partial flags set), as opposed to known-empty.
    # Unknown never counts as "no content" success or a clean page.
    unknown: List[str] = field(default_factory=list)
    # M16 additive — beliefs produced from gathered findings, for kernel/world ingest.
    beliefs: List["Belief"] = field(default_factory=list)

    @property
    def success(self) -> bool:
        # Canonical duplicates (case/default-port/fragment/
        # trailing-slash spellings of one page) are one source.
        _canon = [_canonical_url(u) for u in self.source_urls] \
            if isinstance(self.source_urls, list) else []
        return (isinstance(self.sources_read, int)
                and not isinstance(self.sources_read, bool)
                and self.sources_read > 0
                and isinstance(self.source_urls, list)
                and len(self.source_urls) >= 1
                and len(set(_canon)) == len(_canon)
                and self.sources_read <= len(set(_canon))
                and all(_landed_url_ok(u)
                        for u in self.source_urls)
                and isinstance(self.gathered_text, str)
                and bool(self.gathered_text.strip())
                and self.blocked is False)


def research(
    query: str,
    browser_controller,
    evidence: ExecutionEvidence,
    *,
    max_sources: int = 3,
    max_chars_per_source: int = 2500,
) -> ResearchResult:
    """Execute real research: search → open pages → read → record evidence.

    Args:
        query: focused search query (already extracted from the goal)
        browser_controller: any object with search_web/navigate/read_text
                            (BrowserController or DesktopChromeController)
        evidence: the execution evidence bundle to populate
        max_sources: how many result links to actually open and read
        max_chars_per_source: text limit per page read

    Returns:
        ResearchResult describing what was actually gathered.
    """
    if isinstance(max_sources, bool) or not isinstance(max_sources, int):
        max_sources = 3
    max_sources = max(0, min(max_sources, 20))
    if isinstance(max_chars_per_source, bool) or not isinstance(
            max_chars_per_source, int):
        max_chars_per_source = 2500
    max_chars_per_source = max(0, min(max_chars_per_source, 50_000))
    query = query[:2000] if isinstance(query, str) else ""
    result = ResearchResult(query=query)
    if evidence is None:
        result.error = "no evidence bundle"
        return result
    if not query.strip():
        result.error = "empty query"
        return result
    if max_sources == 0:
        result.error = "no sources requested"
        return result
    if max_chars_per_source == 0:
        result.error = "no read budget requested"
        return result

    if browser_controller is None or getattr(
            browser_controller, "available", False) is not True:
        # M16: no browser -> browserless gather (dry-run safe inside gather()).
        from friday.capabilities.web_search import gather
        return gather(
            query,
            evidence,
            max_sources=max_sources,
            max_chars_per_source=max_chars_per_source,
        )

    from friday.browser_unknown import (
        read_text_unknown, result_notes, typed, url_unknown)

    def _note_unknown(note: str) -> None:
        # Notes travel into errors/history: strip URL query/
        # fragment (tokens) and bound every note.
        import re as _re
        note = _re.sub(r"(https?://)[^\s/@'\"]+@",
                       r"\1[redacted]@", str(note))
        note = _re.sub(r"(https?://[^\s?#'\"]+)[?#][^\s'\"]*",
                       r"\1?[redacted]", note)[:500]
        if note and note not in result.unknown \
                and len(result.unknown) < 50:
            result.unknown.append(note)

    # 1. SEARCH
    try:
        search_result = browser_controller.search_web(query)
    except Exception as exc:  # noqa: BLE001 - typed, not "no results"
        result.error = f"Search failed: {typed(exc)}"
        _note_unknown(result.error)
        return result
    if not isinstance(search_result, dict):
        result.error = (f"Search failed: result is "
                        f"{type(search_result).__name__}, not dict")
        _note_unknown(result.error)
        return result
    if search_result.get("ok") is not True:
        from friday.browser_unknown import _bounded_note as _bn
        result.error = f"Search failed: {_bn(search_result.get('error', 'unknown'), 500)}"
        return result
    # ok+partial: one of text/links is unknown, not empty.  Keep the
    # known half as evidence, but never present the unknown half as
    # "no results / no links / not blocked".
    for note in result_notes(search_result):
        _note_unknown(f"search {note}")
    if search_result.get("text_unknown") is True:
        _note_unknown("search text_unknown: outcome not measured")

    search_text = search_result.get("text", "")
    if not isinstance(search_text, str):
        _note_unknown(
            f"search text unknown: {type(search_text).__name__}, not str")
        search_text = ""
    search_url = ""
    if hasattr(browser_controller, "current_url"):
        try:
            search_url = browser_controller.current_url() or ""
        except Exception as exc:  # noqa: BLE001
            _note_unknown(f"search url unknown: {typed(exc)}")
        else:
            note = url_unknown(browser_controller, search_url)
            if note:
                _note_unknown(f"search {note}")

    # Block detection on search results page
    if is_blocked_page(search_text, search_url):
        result.blocked = True
        result.error = "Search page is blocked (captcha/verification)"
        shot = capture_browser_screenshot(
            browser_controller, label="research_search_blocked")
        if (getattr(shot, 'is_real', False) is True
                and isinstance(getattr(shot, 'path', None), str)
                and bool(shot.path.strip())
                and isinstance(getattr(shot, 'size', None), int)
                and not isinstance(shot.size, bool)
                and shot.size > 0):
            evidence.add_screenshot(shot.path, shot.size, "research_search_blocked")
        return result

    # Record the search results themselves as gathered info
    if search_text.strip():
        evidence.add_gathered_info(search_text[:max_chars_per_source], source=f"search:{query}")
        result.gathered_text += f"[Search results for '{query}']\n{search_text[:max_chars_per_source]}\n\n"

    # 2. FOLLOW LINKS — open actual source pages
    links = search_result.get("links", [])
    if not isinstance(links, list):
        _note_unknown(f"search links unknown: {type(links).__name__}, not list")
        links = []
    elif not links and (search_result.get("links_error")
                         or getattr(browser_controller,
                                    "links_supported", True) is False):
        # [] here is unsupported/unreadable, never "page has no links".
        _note_unknown("search links unknown: "
                      + str(search_result.get("links_error")
                            or "links unsupported by this controller"))
    urls_to_read = _select_best_links(links, max_sources)

    # DOM-less controllers (desktop/OCR) return no usable result links. Discover
    # real source URLs via the reliable browserless search, then operate the real
    # browser to open+read them. Generic (Axiom 15): no per-site logic.
    if not urls_to_read:
        urls_to_read, discover_err = _discover_urls_browserless(
            query, max_sources)
        if discover_err:
            _note_unknown(f"link discovery unknown: {discover_err}")

    for url in urls_to_read:
        if not url or _canonical_url(url) in {
                _canonical_url(u) for u in result.source_urls}:
            continue

        try:
            nav = browser_controller.navigate(url)
        except Exception as exc:  # noqa: BLE001
            _note_unknown(f"navigate {url} unknown: {typed(exc)}")
            continue
        if not isinstance(nav, dict) or nav.get("ok") is not True:
            err = nav.get("error") if isinstance(nav, dict) else (
                f"result is {type(nav).__name__}, not dict")
            _note_unknown(f"navigate {url} failed: {err or 'unknown'}")
            continue
        for note in result_notes(nav):
            _note_unknown(f"navigate {url} {note}")

        landed_url = nav.get("url") if isinstance(
            nav.get("url"), str) and nav.get("url") else url
        if not _landed_url_ok(landed_url):
            # Credential-bearing / private / non-http landed URL:
            # never record it as a source or echo it in evidence.
            _note_unknown(
                "navigate landed on a non-recordable URL "
                "(credentials/private/non-http); source skipped")
            continue

        # Read the page.  Empty + last_error/_read_unknown is an
        # UNKNOWN page: not clean, not empty, not a source.
        try:
            page_text = browser_controller.read_text(
                max_chars=max_chars_per_source)
        except Exception as exc:  # noqa: BLE001
            _note_unknown(f"read {landed_url} unknown: {typed(exc)}")
            continue
        note = read_text_unknown(browser_controller, page_text)
        if note:
            _note_unknown(f"read {landed_url} {note}")
            continue
        if not isinstance(page_text, str) or not page_text.strip():
            continue

        # Block detection on this page
        if is_blocked_page(page_text, landed_url):
            _note_unknown(f"read {landed_url} blocked "
                          "(captcha/verification wall)")
            continue  # skip blocked pages, try the next one

        if max_chars_per_source <= 0:
            _note_unknown("read budget is zero chars; "
                          "source not counted as read")
            continue
        # Record as REAL evidence — a real navigation to a content page happened.
        result.source_urls.append(landed_url)
        result.sources_read += 1
        bounded_page = page_text.strip()[:max_chars_per_source]
        result.gathered_text += f"[Source: {landed_url}]\n{bounded_page}\n\n"
        evidence.add_gathered_info(bounded_page, source=landed_url)
        evidence.add_source_url(landed_url)
        evidence.add_navigation(landed_url)

    if result.unknown and not result.error:
        # Surface unknown reads even when other sources succeeded;
        # with zero sources this is the honest failure reason, not
        # "no content" / "no browser available".
        result.error = "unknown: " + "; ".join(result.unknown[:4])

    # Screenshot after research
    shot = capture_browser_screenshot(
        browser_controller, label="research_complete")
    if (getattr(shot, 'is_real', False) is True
                and isinstance(getattr(shot, 'path', None), str)
                and bool(shot.path.strip())
                and isinstance(getattr(shot, 'size', None), int)
                and not isinstance(shot.size, bool)
                and shot.size > 0):
        evidence.add_screenshot(shot.path, shot.size, "research_complete")

    return result


def _decode_ddg_redirect(href: str) -> str:
    """DuckDuckGo HTML results wrap targets in /l/?uddg=<encoded-url>.

    Decode them to the real destination so research can actually follow links
    (the old filter dropped every ddg redirect -> zero sources opened).
    Only a genuine duckduckgo host/path decodes, and only to an
    http(s) URL without embedded credentials: a lookalike host or a
    javascript:/file: payload is returned undecoded (and then
    filtered by link selection), never laundered into a target.
    """
    import urllib.parse as _up
    if not isinstance(href, str) or len(href) > 8192:
        return ""
    try:
        parsed = _up.urlsplit(
            href if href.startswith(
                ("http://", "https://", "//", "/l/"))
            else "")
        if href.startswith("/l/"):
            # Relative DDG redirect: same host/path proof as the
            # absolute form, target still validated below.
            params = _up.parse_qs(parsed.query)
            if "uddg" not in params or not params["uddg"]:
                return href
            decoded = _up.unquote(params["uddg"][0])[:8192]
            target = _up.urlsplit(decoded)
            if target.scheme not in ("http", "https") \
                    or not target.hostname or target.username \
                    or target.password or "@" in target.netloc:
                return href
            return decoded
        host = (parsed.hostname or "").lower()
        if host not in ("duckduckgo.com", "html.duckduckgo.com",
                        "lite.duckduckgo.com") \
                or "@" in parsed.netloc \
                or not parsed.path.startswith("/l/"):
            return href
        params = _up.parse_qs(parsed.query)
        if "uddg" not in params or not params["uddg"]:
            return href
        decoded = _up.unquote(params["uddg"][0])[:8192]
        target = _up.urlsplit(decoded)
        if target.scheme not in ("http", "https") \
                or not target.hostname or target.username \
                or target.password:
            return href
        return decoded
    except (ValueError, AttributeError):
        return href


def _discover_urls_browserless(query: str, limit: int):
    """Discover real source URLs via the browserless HTTP search.

    Used when the live browser controller cannot extract result links (a DOM-less
    desktop/OCR controller). Returns concrete http(s) URLs (dry-run safe: the
    browserless search is the injectable-fetch unit; gather() is the dry-run gate). Never raises.
    A failed search is unknown, never "no sources exist".
    """
    try:
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 3
        limit = max(0, min(limit, 20))
        from friday.capabilities.web_search import http_search
        outcome = http_search(query, max_results=max(limit * 3, 6))
        # Real SearchOutcome always carries ok; a legacy duck-type
        # without it but with hits keeps working, while an explicit
        # non-True verdict is unknown, never "no sources".
        if getattr(outcome, "ok", True) is not True:
            return [], str(getattr(outcome, "error", "")
                           or "browserless search failed")[:500]
        hits = getattr(outcome, "hits", None) or []
        if not isinstance(hits, list):
            return [], "browserless search hits unknown: not a list"
        links = [{"href": getattr(h, "url", "")} for h in hits[:100]]
        return _select_best_links(links, limit), None
    except Exception as exc:  # noqa: BLE001 — best-effort, but typed:
        # [] from a failed discovery is unknown, not "no sources exist".
        from friday.browser_unknown import typed
        return [], typed(exc)


def _looks_like_encoded_ip(domain: str) -> bool:
    parts = domain.split(".")
    if not 1 <= len(parts) <= 4:
        return False
    for part in parts:
        low = part.lower()
        if low.startswith("0x"):
            if not low[2:] or any(c not in "0123456789abcdef"
                                  for c in low[2:]):
                return False
        elif not part.isdigit():
            return False
    return True


def _landed_url_ok(url) -> bool:
    """A landed URL is recorded as evidence only when it is a
    plain http(s) URL: no credentials, no private/loopback/
    encoded-IP host, no other scheme."""
    import ipaddress
    from urllib.parse import urlsplit
    if not isinstance(url, str) or not url or len(url) > 8192:
        return False
    # Whitespace/control/backslash spellings are parsed
    # differently by browsers and urlsplit (tab/newline are
    # stripped by urlsplit, backslash is a path separator to a
    # browser): the recorded URL must be the fetched URL.
    if any(ord(c) <= 32 or ord(c) == 127 for c in url) \
            or "\\" in url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    domain = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme not in ("http", "https") or not domain \
            or parts.username or parts.password or port == 0 \
            or "@" in parts.netloc:
        return False
    # Percent-encoded / non-ASCII hosts decode in browsers to a
    # different host than urlsplit reports (%31%32%37.0.0.1,
    # fullwidth digits, ideographic full stops): only plain
    # ASCII (punycode for IDN) hostnames are recordable.
    if "%" in domain or not domain.isascii() \
            or "_" in domain:
        return False
    if domain == "localhost" or domain == "home.arpa" \
            or domain == "metadata.google.com" \
            or domain.endswith(
                (".localhost", ".local", ".internal",
                 ".home.arpa", ".lan", ".home", ".corp",
                 ".intranet", ".private", ".localdomain")):
        return False
    # Wildcard-DNS spellings embed the target address in the
    # name itself (127.0.0.1.nip.io, 10-0-0-1.sslip.io): a
    # non-global IPv4 quad among the labels is that address,
    # however public the suffix looks.
    _labels = domain.split(".")
    for _i in range(len(_labels) - 3):
        _quad = _labels[_i:_i + 4]
        if all(part.isdigit() and len(part) <= 3
               for part in _quad):
            try:
                if not ipaddress.IPv4Address(
                        ".".join(_quad)).is_global:
                    return False
            except ValueError:
                return False
    for _label in _labels:
        _dashed = _label.split("-")
        if len(_dashed) == 4 and all(
                part.isdigit() and len(part) <= 3
                for part in _dashed):
            try:
                if not ipaddress.IPv4Address(
                        ".".join(_dashed)).is_global:
                    return False
            except ValueError:
                return False
    try:
        ip = ipaddress.ip_address(domain)
    except ValueError:
        ip = None
    if ip is not None:
        if not ip.is_global:
            return False
        # NAT64 well-known prefix embeds an IPv4 target:
        # 64:ff9b::a9fe:a9fe is 169.254.169.254 to a resolver
        # even though is_global is True for the prefix.
        if isinstance(ip, ipaddress.IPv6Address) \
                and ip in ipaddress.ip_network("64:ff9b::/96"):
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
            return embedded.is_global
        if isinstance(ip, ipaddress.IPv6Address) \
                and int(ip) >> 32 == 0:
            # IPv4-compatible ::a.b.c.d embeds the IPv4 target
            # (::a9fe:a9fe is 169.254.169.254) however global
            # the IPv6 spelling looks.
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
            return embedded.is_global
        if isinstance(ip, ipaddress.IPv6Address):
            # IPv4-translated ::ffff:0:a.b.c.d embeds its IPv4
            # target the same way; SRv6 SIDs, documentation and
            # deprecated site-local space are not public sources
            # even where is_global reports True.
            if ip in ipaddress.ip_network("::ffff:0:0:0/96"):
                embedded = ipaddress.IPv4Address(
                    int(ip) & 0xFFFFFFFF)
                return embedded.is_global
            for _special in ("5f00::/16", "3fff::/20",
                             "fec0::/10"):
                if ip in ipaddress.ip_network(_special):
                    return False
        return True
    if _looks_like_encoded_ip(domain):
        return False
    # A public source is a well-formed FQDN: single-label
    # intranet names, empty/hyphen-edge labels and numeric
    # TLDs are not recordable public hosts.
    labels = domain.split(".")
    if len(labels) < 2 or len(domain) > 253 \
            or labels[-1].isdigit():
        return False
    return all(1 <= len(label) <= 63
               and not label.startswith("-")
               and not label.endswith("-")
               and all(c.isalnum() or c == "-" for c in label)
               for label in labels)

def _select_best_links(links: List[Dict[str, str]], limit: int) -> List[str]:
    """Pick the most relevant/authoritative real source URLs to read.

    - Decodes DuckDuckGo redirect links to their true destinations.
    - Prefers official/primary domains, skips search-engine/social/ad domains.
    - Deduplicates by domain so we read diverse sources.
    Origin rules are exact: http/https only, no embedded
    credentials, no literal private/loopback/metadata host, skip
    domains match the domain or a subdomain of it (not a substring
    of a lookalike), preference suffixes match the real suffix.
    """
    from urllib.parse import urlsplit
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        return []
    limit = min(limit, 50)
    skip_domains = {"duckduckgo.com", "google.com", "bing.com",
                    "facebook.com", "twitter.com", "x.com", "tiktok.com",
                    "youtube.com", "pinterest.com"}
    prefer_suffixes = (".gov", ".edu", ".org", ".ac.uk", ".ac.in")

    scored: List[tuple] = []
    seen_domains = set()
    if not isinstance(links, (list, tuple)):
        return []
    for link in links[:1000]:
        if not isinstance(link, dict):
            continue
        href = link.get("href", "")
        if not isinstance(href, str) or len(href) > 8192:
            continue
        href = _decode_ddg_redirect(href)
        try:
            parts = urlsplit(href)
            parts.port  # access validates port range
        except ValueError:
            continue
        domain = (parts.hostname or "").lower().rstrip(".")
        if not domain or not _landed_url_ok(href):
            continue
        if any(domain == skip or domain.endswith("." + skip)
               for skip in skip_domains):
            continue
        if domain in seen_domains:
            continue  # one source per domain for diversity
        seen_domains.add(domain)
        score = 3 if domain.endswith(prefer_suffixes) else 1
        scored.append((score, href))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [url for _, url in scored[:limit]]
