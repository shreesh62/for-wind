"""Unknown-UI research hook: freeze, research docs, act once.

When grounding fails (target not on screen, stale layout), the
operator used to just refuse/ask. This hook adds the missing loop
(capcut-screen-resource-plan.md section 3), bounded and safe:

1. Freeze: no further clicks while researching (caller-owned).
2. Local cache first, keyed (app, layout_hash, action, target),
   30-day expiry; the same unknown screen is not re-researched.
3. Official-docs research: one browserless search round, query
   contains ONLY app name + step target (never screenshot, never
   observed screen text/names, never paths/usernames).
4. A researched candidate is actionable ONLY if that exact label
   is present in the live observation -- docs propose, the live
   screen decides. Otherwise the result is a suggestion for the
   user, never a blind click. Identity (exact) steps, submit/
   payment targets and sensitive-looking targets never research.

No CAPTCHA solving, no sign-in walls: a blocked search is an
honest failure note. Researcher is injectable for VM tests; the
default uses capabilities.web_search.gather (dry-run safe).
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence
from friday.exc_note import exc_note

# Official-doc domains per known app (site-scoped query first).
_OFFICIAL = {
    "capcut": "capcut.com",
    "paint": "support.microsoft.com",
    "spotify": "support.spotify.com",
    "chrome": "support.google.com",
    "whatsapp": "faq.whatsapp.com",
    "instagram": "help.instagram.com",
    "gmail": "support.google.com",
    "youtube": "support.google.com",
    "notepad": "support.microsoft.com",
    "calculator": "support.microsoft.com",
}
_SENSITIVE = re.compile(
    r"@|https?://|www\.|\b\d{6,}\b|[A-Za-z]:\\|/home/|/users/"
    r"|\b(?:password|passcode|otp|secret|token|api[- ]?key|"
    r"credential|card number|cvv|aadhaar|aadhar|pan card|"
    r"account number|upi|bearer|private key)\b"
    r"|(?:\d[ -]?){12,19}"
    r"|\b[6-9]\d{4}[ -]\d{5}\b"
    r"|(?:sk|pk|ghp|github_pat|xox[baprs])[-_][A-Za-z0-9_-]{8,}"
    r"|(?:password|passwd|passphrase|secret|token|session|"
    r"cookie|auth|bearer|credential)[A-Za-z0-9]*\d[A-Za-z0-9_-]*"
    r"|(?:mypassword|mytoken|mysecret)[a-z]{3,}"
    r"|\b[A-Za-z0-9_-]{24,}\b",
    re.IGNORECASE)
_QUOTED = re.compile(r"[\"'“]([^\"'”]{2,60})[\"'”]")


def _clean_source(url):
    """Source URL without credentials/query/fragment: a docs
    link must not persist a token into result or cache file."""
    if not isinstance(url, str) \
            or not url.lower().startswith(("http://", "https://")):
        return ""
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(url[:512])
    except ValueError:
        return ""
    if not parts.hostname:
        return ""
    host = parts.hostname
    # "www." is a normal docs host prefix, not the
    # sensitive-target marker _SENSITIVE uses it as;
    # judge the rest of the host for token subdomains.
    if _SENSITIVE.search(re.sub(r"^www\.", "", host)):
        return ""  # token-bearing subdomain never persists
    try:
        port = parts.port
    except ValueError:
        return ""  # invalid port: unusable source, never crash
    if ":" in host:
        host = f"[{host}]"  # IPv6 literal needs brackets
    if port:
        host = f"{host}:{port}"
    path = parts.path
    from urllib.parse import unquote as _unquote
    if _SENSITIVE.search(path) or _SENSITIVE.search(
            _unquote(path)):
        path = "/"  # token-bearing path never persists
    return urlunsplit((parts.scheme.lower(), host, path, "", ""))


def _norm(text: str) -> str:
    # ASCII fast path (crazy104): NFKC is the identity on
    # ASCII and no ASCII character is category Cf.
    raw = str(text or "")
    if raw.isascii():
        return " ".join(raw.lower().split())
    import unicodedata as _ud
    cleaned = "".join(
        ch for ch in _ud.normalize("NFKC", raw)
        if _ud.category(ch) != "Cf")
    return " ".join(cleaned.lower().split())


# Hoisted (crazy104): rebuilt on every lookup() call.
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    "\u0410": "a", "\u0412": "b", "\u0415": "e",
    "\u041a": "k", "\u041c": "m", "\u041d": "h",
    "\u041e": "o", "\u0420": "p", "\u0421": "c",
    "\u0422": "t", "\u0425": "x",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03bd": "v", "\u03ba": "k"})


def app_key(title: str = "", process: str = "") -> str:
    has_process = isinstance(process, str) and bool(process.strip())
    raw = _norm(process if has_process
                else title if isinstance(title, str) else "")
    if has_process:
        # A full path's directories are the user's folders,
        # not the app identity: only the basename may name it.
        raw = raw.replace("\\", "/").rsplit("/", 1)[-1]
    raw = re.sub(r"\.exe$", "", raw)
    # Whole-word identity only: "notgmailx"/"painting" are
    # not Gmail/Paint and must not inherit their docs domain.
    words = set(re.split(r"[^a-z0-9]+", raw))
    for known in _OFFICIAL:
        if known in words:
            return known
    if not has_process:
        # A window title is a document/person name as often as
        # an app name, and this word leaves the process in a
        # search query: unknown title -> generic, never the
        # first title word. Only a process name (the actual
        # executable identity) may name an unknown app.
        return "app"
    words = [w for w in re.split(r"[^a-z0-9]+", raw) if len(w) > 2]
    if words and words[0].isalpha() and len(words[0]) <= 32 \
            and not _SENSITIVE.search(words[0]):
        return words[0]
    return "app"


def build_query(app: str, action: str, target: str) -> str:
    if isinstance(app, str) and app.strip().lower() in _OFFICIAL:
        app = app.strip().lower()
    app = app if isinstance(app, str) and app in _OFFICIAL else \
        (app if isinstance(app, str) and app.isalpha()
         and len(app) <= 32
         and not _SENSITIVE.search(app)
         else "app")
    action = re.sub(r"[^a-z ]", "",
                    str(action or "").lower())[:32].strip()
    if _SENSITIVE.search(action):
        action = ""
    target = str(target or "").strip()
    if len(target) > 128 or _SENSITIVE.search(target):
        target = ""
    # Search-operator injection: a target carrying quotes,
    # site:/inurl: operators or -exclusions must not rewrite
    # the official-docs query into an attacker-chosen one.
    target = re.sub(
        r"(?i)\b(?:site|inurl|intitle|filetype|cache|related)"
        r"\s*:\s*\S*", " ", target)
    target = re.sub(r"(?i)(?<![a-z0-9])(?:or|and)\s+"
                    r"(?=site\b|inurl\b)", " ", target)
    target = target.replace("*", " ")
    target = re.sub(r'["\'\u201c\u201d()]', " ", target)
    target = re.sub(r"(?<!\w)-(?=\w)", " ", target)
    target = " ".join(target.split())
    domain = _OFFICIAL.get(app)
    base = f"{app} {action} {target} control shortcut".strip()
    base = " ".join(base.split())[:256]
    return f"site:{domain} {base}" if domain else base


@dataclass
class UnknownUiResult:
    researched: bool = False
    candidate: str = ""        # label present on live screen
    suggestion: str = ""       # docs claim not on screen (ask user)
    sources: tuple = ()
    note: str = ""
    from_cache: bool = False


@dataclass
class _CacheEntry:
    candidate: str
    suggestion: str
    sources: tuple
    learned_at: float


class UnknownUiHook:
    """One research round per unknown screen; cache + budget."""

    def __init__(self, researcher: Optional[Callable] = None, *,
                 cache_path: Optional[Path] = None,
                 ttl_s: float = 30 * 24 * 3600,
                 clock: Callable[[], float] = time.time) -> None:
        self._researcher = researcher
        self._cache_path = Path(cache_path) if cache_path else None
        if isinstance(ttl_s, bool):
            ttl_s = 30 * 24 * 3600
        try:
            ttl_value = float(ttl_s)
        except (TypeError, ValueError, OverflowError):
            ttl_value = 30 * 24 * 3600
        if not math.isfinite(ttl_value) or ttl_value <= 0:
            ttl_value = 30 * 24 * 3600
        self._ttl = min(ttl_value, 365 * 24 * 3600)
        self._clock = clock if callable(clock) else time.time
        self._cache: dict = {}
        self._spent: dict = {}   # per-process budget keys, capped
        self._cache_cap = 512
        self._spent_cap = 1024
        self._lock = threading.RLock()
        self._cache_signature = None
        self._quarantine_failed = False
        self.last_load_error = ""
        self.last_save_error = ""
        self._load()

    def _now(self) -> float:
        try:
            now = float(self._clock())
        except Exception:
            return time.time()
        return now if math.isfinite(now) and now > 0 else time.time()

    # -- cache ------------------------------------------------------
    # Cross-process (prod8-a): owner + degraded second instance
    # each build a hook on the same profile cache file. Saves
    # merge the on-disk cache under the interprocess lock
    # (newer learned_at wins per key) and write atomically, so
    # a stale instance neither erases the other's learned
    # screens nor tears the file mid-write; a corrupt cache is
    # quarantine-copied before any save may replace it.
    def _cache_sig(self):
        from friday.atomic_io import file_signature
        return file_signature(self._cache_path)

    def _parse_cache(self):
        """(entries, dropped) from disk; raises on corrupt
        shape. Missing file is an empty cache."""
        if not self._cache_path.exists():
            return {}, False
        from friday.bounded_io import read_text_capped
        data = json.loads(read_text_capped(
            self._cache_path, 1048576))
        if not isinstance(data, dict):
            raise TypeError("cache is not a dict")
        entries: dict = {}
        dropped = len(data) > 4096
        for key, row in list(data.items())[:4096]:
            if not isinstance(row, dict):
                dropped = True
                continue
            try:
                learned_at = float(row.get("learned_at", 0))
            except (TypeError, ValueError, OverflowError):
                dropped = True
                continue
            now = self._now()
            if not math.isfinite(learned_at) \
                    or learned_at > now \
                    or now - learned_at > self._ttl:
                continue  # expired/future: not corruption
            if not isinstance(row.get("candidate", ""), str) \
                    or not isinstance(
                        row.get("suggestion", ""), str):
                dropped = True
                continue  # corrupt label shape proves nothing
            if _SENSITIVE.search(row.get("candidate", "")) \
                    or _SENSITIVE.search(
                        row.get("suggestion", "")):
                dropped = True
                continue  # poisoned cache never replays secrets
            if len(str(key)) > 512 or len(str(
                    row.get("candidate", ""))) > 256 or len(str(
                    row.get("suggestion", ""))) > 256:
                dropped = True
                continue  # truncated identity is a different
                # label/key; skip rather than replay a prefix
            raw_sources = row.get("sources") or ()
            if isinstance(raw_sources, str):
                raw_sources = (raw_sources,)
            elif not isinstance(raw_sources, (list, tuple)):
                raw_sources = ()
            entries[str(key)] = _CacheEntry(
                candidate=str(row.get("candidate", "")),
                suggestion=str(row.get("suggestion", "")),
                sources=tuple(
                    cleaned for cleaned in (
                        _clean_source(x)
                        for x in raw_sources[:16])
                    if cleaned),
                learned_at=learned_at)
        return entries, dropped

    def _quarantine_copy(self) -> bool:
        """Preserve the original bytes beside the cache.
        False: a save must not overwrite the only copy.
        Exact bytes via quarantine_copy: a non-UTF-8
        original used to fail the surrogateescape round
        trip and wedge saves forever (prod11-a)."""
        from friday.atomic_io import quarantine_copy
        return quarantine_copy(self._cache_path) is not None

    def _heal_cache_file(self):
        """Quarantine a linked/wrong-type cache aside
        (prod30-a); dest or None. A symlink/hardlink
        imported a foreign profile's learned screens
        and wedged every save against the lock/writer
        refusal, so newly learned screens were lost on
        restart with boot silent; a FIFO/folder wedged
        the same way. Target/other name keeps its
        data; the in-memory cache stands. Must run
        before interprocess_lock(cache_path).
        """
        if not self._cache_path:
            return None
        from friday.atomic_io import (
            recover_linked_or_wrong_type_state_file)
        dest = recover_linked_or_wrong_type_state_file(
            self._cache_path)
        if dest is not None:
            self.last_load_error = (
                "unknown-ui cache was not a regular "
                f"file; quarantined to {dest.name} "
                "(contents preserved; a link's target "
                "is untouched)")
            self._quarantine_failed = False
            self._cache_signature = None
        return dest

    def _load(self) -> None:
        if not self._cache_path:
            return
        try:
            if self._heal_cache_file() is not None:
                self._cache = {}
                return
        except Exception as exc:
            self._cache = {}
            self.last_load_error = type(exc).__name__
            self._quarantine_failed = True
            self._cache_signature = self._cache_sig()
            return
        try:
            entries, dropped = self._parse_cache()
        except Exception as exc:
            self._cache = {}
            self.last_load_error = type(exc).__name__
            if self._cache_path.exists() \
                    and not self._quarantine_copy():
                self._quarantine_failed = True
            self._cache_signature = self._cache_sig()
            return
        self._cache = entries
        self._trim_cache()
        if dropped and not self._quarantine_copy():
            self._quarantine_failed = True
        self._cache_signature = self._cache_sig()

    def _refresh_locked(self) -> None:
        """Merge the other instance's learned entries into
        memory; caller holds _lock (+ interprocess lock for
        save cycles). Newer learned_at wins per key."""
        if not self._cache_path:
            return
        if self._cache_sig() == self._cache_signature:
            return
        try:
            if self._heal_cache_file() is not None:
                return
        except Exception as exc:  # noqa: BLE001
            self.last_load_error = type(exc).__name__
            self._quarantine_failed = True
            self._cache_signature = self._cache_sig()
            return
        try:
            entries, dropped = self._parse_cache()
        except Exception as exc:  # noqa: BLE001
            self.last_load_error = type(exc).__name__
            if self._cache_path.exists() \
                    and not self._quarantine_copy():
                self._quarantine_failed = True
            self._cache_signature = self._cache_sig()
            return
        for key, entry in entries.items():
            current = self._cache.get(key)
            if current is None or entry.learned_at \
                    >= current.learned_at:
                self._cache[key] = entry
        self._trim_cache()
        if dropped and not self._quarantine_copy():
            self._quarantine_failed = True
        self._cache_signature = self._cache_sig()

    def _trim_cache(self) -> None:
        """Cap the cache (memory + persisted file) at the most
        recently learned entries; it previously grew forever."""
        # Sort once (crazy104): the min-scan per eviction
        # was O(n^2) when loading a full cache file.
        # Stable sort keeps dict order among equal
        # learned_at, the same eviction set min() chose.
        excess = len(self._cache) - self._cache_cap
        if excess > 0:
            for oldest in sorted(
                    self._cache,
                    key=lambda k: self._cache[k].learned_at
            )[:excess]:
                del self._cache[oldest]

    def _save(self) -> None:
        """Merge + atomic persist; caller holds _lock."""
        if not self._cache_path:
            return
        if self._quarantine_failed:
            self.last_save_error = "QuarantineFailed"
            return
        try:
            from friday.atomic_io import (
                interprocess_lock, write_text_atomic)
            self._heal_cache_file()
            with interprocess_lock(self._cache_path):
                self._refresh_locked()
                if self._quarantine_failed:
                    self.last_save_error = "QuarantineFailed"
                    return
                now = self._now()
                self._cache = {
                    k: v for k, v in self._cache.items()
                    if now - v.learned_at <= self._ttl}
                self._trim_cache()
                write_text_atomic(
                    self._cache_path, json.dumps({
                        k: {"candidate": v.candidate,
                            "suggestion": v.suggestion,
                            "sources": list(v.sources),
                            "learned_at": v.learned_at}
                        for k, v in self._cache.items()}),
                    mode=0o600)
                self._cache_signature = self._cache_sig()
                self.last_save_error = ""
        except Exception as exc:
            self.last_save_error = type(exc).__name__


    # -- research ---------------------------------------------------
    def _research(self, query: str):
        if self._researcher is not None:
            return self._researcher(query)
        from friday.capabilities.web_search import gather
        from friday.verification.evidence_law import (
            ExecutionEvidence)
        result = gather(query, ExecutionEvidence(),
                        max_sources=3, timeout=10.0)
        return (getattr(result, "gathered_text", "") or "",
                tuple(getattr(result, "source_urls", []) or ()))

    def lookup(self, *, title: str, process: str, layout_hash: str,
               action: str, target: str,
               labels_seen: Sequence[str]) -> UnknownUiResult:
        target = str(target or "").strip()
        action = re.sub(r"[^a-z ]", "",
                        action.lower() if isinstance(action, str)
                        else "")
        if not target or len(target) > 256 \
                or _SENSITIVE.search(target) \
                or _SENSITIVE.search(action):
            return UnknownUiResult(
                note="unknown-UI research skipped: target looks "
                     "personal/sensitive")
        app = app_key(title if isinstance(title, str) else "",
                      process if isinstance(process, str) else "")
        layout = layout_hash \
            if isinstance(layout_hash, str) else ""
        if len(layout) > 4096 or len(action) > 128:
            return UnknownUiResult(
                note="unknown-UI research skipped: "
                     "screen identity too long to key safely")
        import hashlib as _hashlib
        key = _hashlib.sha256(
            "\x00".join((app, layout, action,
                          _norm(target))).encode()).hexdigest()
        _labels_unknown = False
        if isinstance(labels_seen, (list, tuple)):
            if len(labels_seen) > 2000:
                _labels_unknown = True  # duplicate may hide
                # past the cap; uniqueness is unproven
            raw_labels = labels_seen[:2000]
        else:
            # A string/dict/generator is not a label list; a
            # generator is also unbounded to materialise.
            raw_labels = ()
            _labels_unknown = True
        labels = {}
        _label_counts = {}
        for x in raw_labels:
            if isinstance(x, str) and x.strip() and len(x) <= 256:
                _nx = _norm(x)
                _label_counts[_nx] = \
                    _label_counts.get(_nx, 0) + 1
                labels[_nx] = x
            else:
                _labels_unknown = True
        # Duplicate labels are ambiguous: never a candidate.
        labels = {k: v for k, v in labels.items()
                  if _label_counts.get(k) == 1}
        # A homoglyph twin beside the exact label looks
        # identical to a human: neither is a candidate.
        _conf = _CONFUSABLES
        _folded = {}
        for _k in labels:
            _folded.setdefault(_k.translate(_conf), []).append(_k)
        labels = {k: v for k, v in labels.items()
                  if len(_folded.get(k.translate(_conf), [])) == 1}
        if _labels_unknown:
            labels = {}  # suggestion only, never a candidate
        def _unsafe_candidate(label):
            # Docs/cache propose, scope decides (crazy117):
            # a scope-widened or destructive control is never
            # the candidate for a narrower target, however it
            # was learned.  Same judgement as perception.find.
            from friday.human.perception import (
                scope_widened, sponsored_label)
            if scope_widened(target, label):
                return True
            # A sponsored control is never the researched
            # candidate (crazy140): docs naming the ad twin
            # do not make it the organic target.
            if sponsored_label(label) \
                    and not sponsored_label(target):
                return True
            return bool(re.search(
                r"(?i)\b(?:delete|remove|erase|wipe|pay|payment|"
                r"checkout|purchase|buy|send|submit|post|publish|"
                r"password|confirm order|place order|transfer|"
                r"uninstall|format|shutdown|sign out|log out|"
                r"reset|deactivate|revoke|discard|destroy|"
                r"overwrite|terminate|clear all)\b"
                r"|हटवा|मिटाएँ|मिटाओ|पाठवा|भेजें|खरेदी|खरीदें",
                label))

        with self._lock:
            # A screen the other instance learned since
            # boot is a cache hit here too, not a second
            # research round (prod8-a).
            self._refresh_locked()
            entry = self._cache.get(key)
            if entry and isinstance(entry.learned_at, (int, float)) \
                    and not isinstance(entry.learned_at, bool) \
                    and math.isfinite(float(entry.learned_at)) \
                    and 0 <= self._now() - entry.learned_at <= self._ttl \
                    and isinstance(entry.candidate, str) \
                    and len(entry.candidate) <= 256 \
                    and isinstance(entry.suggestion, str) \
                    and len(entry.suggestion) <= 256 \
                    and not _SENSITIVE.search(entry.candidate) \
                    and not _SENSITIVE.search(entry.suggestion):
                cand = labels.get(_norm(entry.candidate), "")
                if cand and _unsafe_candidate(cand):
                    # A cache learned before the scope judgement
                    # (or poisoned) never replays the wider action.
                    cand, entry_suggestion = "", cand
                else:
                    entry_suggestion = entry.suggestion
                _sources = entry.sources if isinstance(
                    entry.sources, (list, tuple)) else ()
                return UnknownUiResult(
                    researched=True, candidate=cand,
                    suggestion="" if cand else entry_suggestion,
                    sources=tuple(
                        cleaned for cleaned in (
                            _clean_source(x) for x in _sources[:16])
                        if cleaned),
                    from_cache=True,
                    note="unknown-UI cache hit")
            if key in self._spent:
                return UnknownUiResult(
                    note="unknown-UI research budget spent for this "
                         "screen; asking instead of re-searching")
            self._spent[key] = None
            while len(self._spent) > self._spent_cap:
                self._spent.pop(next(iter(self._spent)))
        query = build_query(app, action, target)
        try:
            researched = self._research(query)
            if not isinstance(researched, (list, tuple)) \
                    or len(researched) != 2:
                raise TypeError("researcher returned malformed result")
            text, sources = researched
        except Exception as exc:
            return UnknownUiResult(
                note=f"unknown-UI research failed: {exc_note(exc)}")
        if not isinstance(text, str):
            text = ""
        text = text[:50000]
        if isinstance(sources, str):
            sources = (sources,)
        elif not isinstance(sources, (list, tuple)):
            sources = ()
        sources = tuple(
            cleaned for cleaned in (
                _clean_source(x) for x in sources[:16])
            if cleaned)
        if not text.strip():
            return UnknownUiResult(
                researched=True, sources=tuple(sources or ()),
                note="unknown-UI research found no usable docs")
        # Candidate extraction: quoted control names in docs that
        # are actually on the live screen win; any other quoted
        # name is only a suggestion. Target itself excluded.
        candidate, suggestion = "", ""
        _on_screen = []
        _on_screen_spans = []
        for _m in _QUOTED.finditer(text):
            q = _m.group(1).strip()
            if _norm(q) == _norm(target):
                continue
            # A control the docs warn AGAINST is not the
            # candidate: 'Never click "Export"' / 'Do not use
            # "Export"; it loses data' names Export to avoid
            # it.  Negation is judged in the clause segment
            # immediately before the quote, so "Do not click
            # X, click Y" still candidates Y.
            _seg = re.split(
                r"[.;!?\n,]",
                text[max(0, _m.start() - 120):_m.start()])[-1]
            if re.search(
                    r"(?i)\b(?:never|do not|don'?t|avoid|"
                    r"refrain|not|no longer|instead of|"
                    r"rather than|mat|nako)\b", _seg):
                continue
            if _norm(q) in labels:
                if labels[_norm(q)] not in _on_screen:
                    _on_screen.append(labels[_norm(q)])
                    _on_screen_spans.append(
                        (_m.start(), _m.end()))
            elif not suggestion and len(q) >= 3 \
                    and not _SENSITIVE.search(q):
                suggestion = q[:256]
        _safe_on_screen = [c for c in _on_screen
                           if not _unsafe_candidate(c)]
        # A documented SEQUENCE ("Delete account then
        # Save") names steps in order: the first safe
        # live step is the candidate. Alternatives or a
        # bare list ("Export or Delete") are ambiguity.
        _sequenced = len(_on_screen) > 1 and all(
            re.search(
                r"(?i)\b(?:then|next|after|followed by|"
                r"phir|uske baad)\b",
                text[_on_screen_spans[i][1]:
                     _on_screen_spans[i + 1][0]])
            for i in range(len(_on_screen_spans) - 1))
        if _safe_on_screen and (
                len(_on_screen) == 1 or _sequenced):
            candidate = _safe_on_screen[0]
        elif len(_on_screen) > 1:
            # Docs naming two live controls is ambiguity, not
            # permission to click the first one mentioned.
            # Filtering out a destructive alternative
            # ("Export or Delete") does not resolve which
            # control the docs meant.
            suggestion = suggestion or (
                _safe_on_screen[0] if _safe_on_screen
                else _on_screen[0])
        elif _on_screen and not suggestion:
            # The only documented live control is unsafe for
            # this target: a suggestion to ask about, never
            # a candidate to click.
            suggestion = _on_screen[0]
        with self._lock:
            self._cache[key] = _CacheEntry(
                candidate=candidate, suggestion=suggestion,
                sources=tuple(sources or ()),
                learned_at=self._now())
            self._trim_cache()
            self._save()
        return UnknownUiResult(
            researched=True, candidate=candidate,
            suggestion="" if candidate else suggestion,
            sources=tuple(sources or ()),
            note=("docs candidate found on screen"
                  if candidate else
                  "docs researched; no candidate on screen"))
