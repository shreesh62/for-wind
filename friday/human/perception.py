"""Perception: JARVIS's eyes on the human surface.

One snapshot type for every surface -- a browser page's DOM, a Windows
app's UI Automation tree, or OCR/vision fallback output. The operator
only ever acts on a *fresh* observation and re-observes after acting:
observation-bound actions, so a changed layout is noticed, not clicked
through blindly.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Dict, Optional, Sequence


def _norm(text: str) -> str:
    import unicodedata
    cleaned = "".join(
        c for c in unicodedata.normalize(
            "NFKC", str(text or ""))
        if unicodedata.category(c) != "Cf")
    return " ".join(cleaned.lower().split())


# Cyrillic/Greek lookalikes rendering as Latin: a homoglyph
# twin of the target is a different control that looks the
# same, so exact grounding must refuse the ambiguity.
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
    "\u03c7": "x", "\u03bd": "v", "\u03ba": "k",
})


def _fold(text: str) -> str:
    return _norm(text).translate(_CONFUSABLES)


# Secret shapes with no word-boundary requirement: a label like
# "button<sk-...>" glues the secret to a word character, which
# boundary-anchored redaction misses and then leaks verbatim.
_SECRET_SHAPE = re.compile(
    r"(?:sk|pk|ghp|gho|ghu|ghs|ghr|github_pat|xox[baprs]|"
    r"AKIA|ASIA)[-_][A-Za-z0-9_-]{8,}"
    r"|AKIA[A-Z0-9]{16}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")


# One-pass suspect screen: every shape the full redactor
# masks needs a credential/ID label, a long digit/alnum run,
# an @ handle, or a URL/assignment marker.  Ordinary labels
# and selectors ("Item 12", "#item-12") skip the full
# redaction pass that ran per element attr per snapshot.
_SECRET_SUSPECT = re.compile(
    r"password|passwd|passphrase|secret|token|otp|cvv|"
    r"aadhaar|aadhar|\bpan\b|iban|ssn|account|card|upi|"
    r"ifsc|credential|auth|bearer|session|cookie|api[_-]?key|"
    r"private|\bpin\b|@|://|-----|"
    r"(?:\d[ -]?){9,}\d|[A-Za-z0-9_-]{20,}|"
    r"[A-Za-z]{5}\d{4}[A-Za-z]|"
    r"['\"][^'\"]*['\"]\s*[:=]",
    re.IGNORECASE)


def contains_secret_shape(value) -> bool:
    if not isinstance(value, str):
        return False
    if _SECRET_SHAPE.search(value):
        return True
    if not _SECRET_SUSPECT.search(value):
        return False
    redacted = redact_secret_shapes(value)
    return redacted != value and "[redacted" in redacted


def redact_secret_shapes(value: str) -> str:
    """Redact labelled secrets plus glued secret shapes.

    One implementation: the conversation parser's redactor
    owns compound/glued/prose shapes, and a second copy here
    drifted behind it (quoted-key assignments, glued prose
    and alpha-only glued credentials leaked through the
    human surface while the chat surface masked them).
    Lazy import: the parser module is leaf-level, and this
    runs at call time, never during package import."""
    if not isinstance(value, str):
        return ""
    try:
        from friday.conversation.parser import (
            redact_secret_shapes as _parser_redact)
        return _parser_redact(value)
    except Exception:  # noqa: BLE001 - fail masked, not raw
        from friday.secrets_text import redact
        return redact(_SECRET_SHAPE.sub("[redacted]", value))


def _hidden_indicated(mapping) -> bool:
    """Hidden/disabled/occluded evidence in a row or attrs
    mapping, key-spelling normalised (ariaHidden,
    aria-hidden, is_hidden, off_screen, pointerEvents all
    name the same fact).  Corrupt values are unknown, and
    unknown visibility is not visible."""
    if not isinstance(mapping, dict):
        return False
    for key, value in list(mapping.items())[:64]:
        compact = re.sub(r"[^a-z0-9]", "", str(key).lower())
        if compact in (
                "hidden", "ishidden", "ariahidden", "offscreen",
                "isoffscreen", "occluded", "isoccluded",
                "covered", "iscovered", "disabled",
                "isdisabled", "inert", "isinert"):
            if value is not False:
                return True
        elif compact in ("visible", "isvisible"):
            if value is not True:
                return True
        elif compact == "display":
            if str(value).strip().lower() == "none":
                return True
        elif compact in ("visibility", "contentvisibility"):
            if str(value).strip().lower() in (
                    "hidden", "collapse"):
                return True
        elif compact == "opacity":
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) \
                    or not math.isfinite(float(value)) \
                    or float(value) <= 0.01:
                return True
        elif compact == "pointerevents":
            if str(value).strip().lower() == "none":
                return True
    return False


_REDACTED_CAP_CACHE: dict = {}


def redacted_cap(value, cap: int = 2000) -> str:
    """Redact before truncating, with a window past the cap so a
    secret straddling the cap is seen whole and masked, never
    sliced into a leaking prefix.

    Short labels repeat on every action (element names, decision
    reasons) and full secret-shape redaction dominated the
    vision fast path (~1.5ms/action).  Cache only results the
    redactor left unchanged -- by construction those keys carry
    no secret shape -- bounded, cleared when full."""
    if not isinstance(value, str):
        return ""
    window = value[:cap + 4096]
    cacheable = len(window) <= 1000
    if cacheable:
        hit = _REDACTED_CAP_CACHE.get((window, cap))
        if hit is not None:
            return hit
    try:
        out = redact_secret_shapes(window)[:cap]
    except Exception:
        return "[withheld]"
    if cacheable and out == window[:cap] and \
            "[redacted" not in out:
        if len(_REDACTED_CAP_CACHE) >= 512:
            _REDACTED_CAP_CACHE.clear()
        _REDACTED_CAP_CACHE[(window, cap)] = out
    return out


@dataclass(frozen=True)
class Element:
    """One thing a human could see and act on."""

    ref: str                       # stable within one observation
    role: str = ""                 # button|link|textbox|heading|...
    name: str = ""                 # accessible name / label
    text: str = ""                 # visible text
    value: str = ""                # current field value, if any
    enabled: bool = True
    bounds: Optional[tuple] = None  # (x, y, w, h) when known
    attrs: Dict[str, Any] = field(default_factory=dict)
    label_truncated: bool = False  # name/text hit the cap: the
    # stored label is a prefix, never an exact identity

    def __post_init__(self):
        object.__setattr__(
            self, "label_truncated",
            self.label_truncated is True or any(
                isinstance(v, str) and len(v) > cap
                for v, cap in ((self.name, 1000),
                               (self.text, 2000),
                               (self.value, 2000))))
        object.__setattr__(self, "ref", str(self.ref or "")[:256])
        object.__setattr__(self, "role", str(self.role or "")[:128])
        object.__setattr__(self, "name", str(self.name or "")[:1000])
        object.__setattr__(self, "text", str(self.text or "")[:2000])
        object.__setattr__(self, "value", str(self.value or "")[:2000])
        # "false"/1 never enables a control, and hidden/
        # occluded/disabled attrs evidence disables it
        # however the caller spelled the key.
        object.__setattr__(
            self, "enabled", self.enabled is True
            and not _hidden_indicated(
                self.attrs if isinstance(self.attrs, dict)
                else {}))
        bounds = self.bounds
        clean = None
        if isinstance(bounds, (list, tuple)) and len(bounds) == 4 \
                and not any(isinstance(v, bool) for v in bounds):
            try:
                nums = [float(v) for v in bounds]
            except (TypeError, ValueError, OverflowError):
                nums = []
            if len(nums) == 4 and all(math.isfinite(v) for v in nums) \
                    and abs(nums[0]) <= 100000 \
                    and abs(nums[1]) <= 100000 \
                    and 0 < nums[2] <= 16384 \
                    and 0 < nums[3] <= 16384:
                clean = tuple(nums)
        object.__setattr__(self, "bounds", clean)
        attrs = self.attrs if isinstance(self.attrs, dict) else {}
        object.__setattr__(self, "attrs", {
            str(k)[:128]: (v[:1000] if isinstance(v, str) else v)
            for k, v in list(attrs.items())[:32]
            if isinstance(v, (str, int, float, bool))
            and not (isinstance(v, int)
                     and not isinstance(v, bool)
                     and abs(v) > 10 ** 15)
            and not (str(k).lower() == "selector"
                     and isinstance(v, str) and len(v) > 1000)
            and not (isinstance(v, float)
                     and not math.isfinite(v))
            and not contains_secret_shape(str(k))
            and not contains_secret_shape(
                v if isinstance(v, str) else "")
            and not any(m in re.sub(
                r"[^a-z0-9]", "", str(k).lower()) for m in (
                "password", "passwd", "pwd", "secret", "token",
                "credential", "apikey", "auth", "otp", "cvv",
                "private", "session", "cookie", "bearer",
                "passphrase", "passcode"))})

    @property
    def label(self) -> str:
        return self.name or self.text

    def to_dict(self) -> dict:
        _secret = (self.attrs.get("type") == "password"
                   or "password" in self.label.lower())
        # A password field's name/text can carry the value
        # itself (accessible-name fallback): secret-shaped
        # content is masked, a generic "Password" label stays.
        def _t(v, cap):
            return redacted_cap(v, cap)
        _bounds = self.bounds if isinstance(
            self.bounds, (list, tuple)) and len(self.bounds) == 4 \
            and all(isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and math.isfinite(float(v))
                    and abs(v) <= 100000 for v in self.bounds) \
            else None
        return {"ref": _t(self.ref, 256), "role": _t(self.role, 128),
                "name": _t(self.name, 1000),
                "text": _t(self.text, 2000),
                "value": "[redacted]" if _secret and self.value
                else _t(self.value, 2000),
                "enabled": self.enabled is True,
                "bounds": tuple(_bounds) if _bounds else None,
                "label_truncated": self.label_truncated is not False}


@dataclass(frozen=True)
class Observation:
    surface: str                   # "browser" | "desktop" | "fake" ...
    title: str = ""
    url: str = ""                  # browser URL or app/window identity
    elements: tuple = ()           # tuple[Element, ...]
    text: str = ""                 # visible page/window text (bounded)
    screenshot_ref: str = ""       # path/id, never image bytes in memory
    taken_at: float = field(default_factory=time.time)
    source: str = "dom"            # dom|uia|ocr|vision|fake
    snap_id: str = ""              # snapshot scope for element refs
    # Coordinate anchoring for the virtual cursor (friday.overlay.
    # geometry): viewport/DPR/scroll/window/capture facts captured
    # with this observation.  Empty = target cannot be placed on
    # screen honestly, progress only.  Never contains page content.
    geometry: dict = field(default_factory=dict)
    # Honest completeness: True when the surface hit its element
    # cap and dropped controls (a missing target may be truncation,
    # not absence). total_seen counts raw descendants before capping.
    truncated: bool = False
    total_seen: int = 0
    process: str = ""              # e.g. capcut.exe when known
    # Visible-text completeness, separate from the element cap:
    # text past 20000 chars (or the DOM script's 8000) is dropped,
    # so absence of a phrase in .text may be truncation.
    text_truncated: bool = False
    _hash_cache: dict = field(default_factory=dict, repr=False,
                              compare=False)

    _counter = itertools.count(1)

    def __post_init__(self):
        _identity_overlong = any(
            isinstance(v, str) and len(v) > cap
            for v, cap in ((self.title, 1024), (self.url, 4096),
                           (self.process, 256),
                           (self.surface, 64), (self.source, 64),
                           (self.screenshot_ref, 1024)))
        object.__setattr__(
            self, "surface",
            self.surface[:64] if isinstance(self.surface, str)
            and self.surface else "unknown")
        object.__setattr__(self, "title", str(self.title or "")[:1024])
        object.__setattr__(self, "url", str(self.url or "")[:4096])
        _text_truncated = self.text_truncated is True or (
            isinstance(self.text, str) and len(self.text) > 20000) or (
            self.text is not None and not isinstance(self.text, str)
            and bool(self.text)) or (
            self.text_truncated is not True
            and self.text_truncated is not False)
        object.__setattr__(self, "text", str(self.text or "")[:20000])
        object.__setattr__(self, "text_truncated", _text_truncated)
        object.__setattr__(
            self, "screenshot_ref",
            self.screenshot_ref[:1024]
            if isinstance(self.screenshot_ref, str) else "")
        object.__setattr__(
            self, "source",
            self.source[:64] if isinstance(self.source, str)
            and self.source else "unknown")
        object.__setattr__(
            self, "process",
            self.process[:256] if isinstance(self.process, str)
            else "")
        object.__setattr__(
            self, "snap_id",
            self.snap_id if isinstance(self.snap_id, str)
            and len(self.snap_id) <= 64
            and self.snap_id.isalnum() else "")
        if isinstance(self.taken_at, bool) \
                or not isinstance(self.taken_at, (int, float)) \
                or not 0 <= self.taken_at <= 4102444800 \
                or not math.isfinite(float(self.taken_at)):
            object.__setattr__(self, "taken_at", 0.0)
        raw_elements = self.elements \
            if isinstance(self.elements, (list, tuple)) else ()
        valid_elements = [e for e in raw_elements[:1001]
                          if isinstance(e, Element)]
        dropped = len(raw_elements) > 1000 \
            or len(valid_elements) != min(len(raw_elements), 1001)
        object.__setattr__(self, "elements",
                           tuple(valid_elements[:1000]))
        # Pinned strict-bool: only exact True truncates
        # (human31/vision28); corrupt counts clamp, and
        # total > elements below still flags truncation.
        truncated = self.truncated is True or dropped \
            or _identity_overlong
        if isinstance(self.total_seen, bool) \
                or not isinstance(self.total_seen, int) \
                or self.total_seen < 0:
            total = len(self.elements)
        else:
            total = max(0, min(10 ** 7, self.total_seen))
        total = max(total, len(self.elements),
                    len(raw_elements) if dropped else 0)
        if total > len(self.elements):
            truncated = True
        object.__setattr__(self, "truncated", truncated)
        object.__setattr__(self, "total_seen", total)
        geometry = self.geometry \
            if isinstance(self.geometry, dict) else {}

        def _geo_ok(v):
            if isinstance(v, bool) or v is None:
                return True
            if isinstance(v, int):
                return abs(v) <= 10 ** 15
            if isinstance(v, float):
                return math.isfinite(v) and abs(v) <= 10 ** 15
            if isinstance(v, str):
                return len(v) <= 512
            if isinstance(v, (list, tuple)):
                return len(v) <= 16 and all(
                    _geo_ok(x) and not isinstance(x, (list, tuple))
                    for x in v)
            return False

        object.__setattr__(self, "geometry", {
            str(k)[:64]: v for k, v in list(geometry.items())[:32]
            if _geo_ok(v)
            and not contains_secret_shape(str(k))
            and not (isinstance(v, str)
                     and contains_secret_shape(v))
            and not any(m in re.sub(
                r"[^a-z0-9]", "", str(k).lower()) for m in (
                "password", "passwd", "secret", "token",
                "credential", "apikey", "auth", "otp", "cvv",
                "private", "session", "cookie", "bearer"))})
        # Snapshot-scoped refs (agent-desktop Apache-2.0 mechanism
        # shape, original code): every ref becomes @<snap>:e<n>, so
        # a ref from an older observation is grammatically stale
        # and resolve_ref() refuses it instead of acting blind.
        if not self.snap_id:
            raw = (f"{self.surface}|{self.url}|{self.title}|"
                   f"{self.taken_at:.6f}|{next(Observation._counter)}")
            object.__setattr__(
                self, "snap_id",
                hashlib.sha256(raw.encode()).hexdigest()[:8])
        scoped = []
        for e in self.elements:
            bare = e.ref.split(":", 1)[-1] if e.ref.startswith("@") \
                else e.ref
            ref = f"@{self.snap_id}:{bare}"
            if ref != e.ref:
                e = Element(ref=ref, role=e.role, name=e.name,
                            text=e.text, value=e.value,
                            enabled=e.enabled, bounds=e.bounds,
                            attrs=e.attrs,
                            label_truncated=e.label_truncated)
            scoped.append(e)
        object.__setattr__(self, "elements", tuple(scoped))

    def resolve_ref(self, ref: str) -> "Element":
        """Element for a snapshot-scoped ref, or hard refusal.

        STALE_REF: ref minted by another observation. Bare refs and
        unknown refs refuse too -- never guess which element a
        stale handle meant (agent-desktop STALE_REF shape)."""
        ref = str(ref or "")
        if not ref.startswith(f"@{self.snap_id}:"):
            raise LookupError(
                f"STALE_REF: {ref!r} is not from snapshot "
                f"@{self.snap_id}; re-observe before acting")
        matches = [e for e in self.elements if e.ref == ref]
        if len(matches) > 1:
            raise LookupError(
                f"AMBIGUOUS_TARGET: {ref!r} matches "
                f"{len(matches)} elements; refusing to guess")
        if not matches:
            raise LookupError(
                f"STALE_REF: {ref!r} not in snapshot "
                f"@{self.snap_id}; re-observe before acting")
        return matches[0]

    def assert_fresh(self, element: "Element") -> "Element":
        return self.resolve_ref(element.ref)

    def age_s(self, now: float = None) -> float:
        try:
            stamp = float(self.taken_at)
            current = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            return float("inf")
        if not math.isfinite(stamp) or not math.isfinite(current) \
                or stamp <= 0 or stamp > current:
            return float("inf")
        return current - stamp

    def is_fresh(self, ttl_s: float = 5.0,
                 now: float = None) -> bool:
        """Acting on a minutes-old snapshot is blind clicking;
        callers assert freshness before a grounded action."""
        if isinstance(ttl_s, bool):
            return False
        try:
            ttl = float(ttl_s)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(ttl) or ttl < 0:
            return False
        return self.age_s(now) <= ttl

    def candidates(self, query: str, *, role: str = "",
                   limit: int = 5) -> list:
        """Scored grounding candidates (localdive Apache-2.0
        confidence-floor shape): exact 1.0, prefix 0.9, substring
        0.75, else fuzzy ratio. Surfaced on ambiguity/low
        confidence so the caller can ask, never auto-click."""
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 5
        if limit <= 0:
            return []
        limit = min(100, limit)
        if not isinstance(query, str) or len(query) > 1000:
            return []  # a truncated query is a different target
        q = _norm(query)
        if not q:
            return []
        role = role if isinstance(role, str) else ""
        scored, rest = [], []
        for e in self.elements:
            if getattr(e, "enabled", False) is not True \
                    or (role and e.role != role):
                continue
            label = _norm(e.label)
            if not label:
                continue
            if label == q and getattr(
                    e, "label_truncated", False) is not False:
                continue  # truncated prefix is not identity
            if label == q and getattr(
                    e, "label_truncated", False) is False:
                score = 1.0
            elif label.startswith(q):
                score = 0.9
            elif q in label or q in _norm(e.text):
                score = 0.75
            else:
                rest.append((e, label))  # fuzzy is the expensive pass
                continue
            scored.append({"ref": e.ref,
                           "label": redacted_cap(e.label, 1000),
                           "role": e.role, "score": round(score, 3)})
        # Only pay SequenceMatcher over the whole snapshot when
        # cheap signals did not already fill the candidate list.
        if len(scored) < limit:
            for e, label in rest:
                score = SequenceMatcher(None, q, label).ratio()
                if score >= 0.4:
                    scored.append({"ref": e.ref,
                                   "label": redacted_cap(e.label, 1000),
                                   "role": e.role,
                                   "score": round(score, 3)})
        scored.sort(key=lambda c: (-c["score"], c["label"]))
        return scored[:limit]

    @property
    def layout_hash(self) -> str:
        """Hash of everything that changes meaning (B-H1): URL,
        labels, field values (hashed), bounds, enabled, selector.
        Cached: executor asks per step/retry, elements are frozen."""
        cached = self._hash_cache.get("layout")
        if cached:
            return cached
        parts = [self.surface, _norm(self.title), self.url]
        for e in self.elements:
            val = hashlib.sha256(
                (e.value or "").encode()).hexdigest()[:8] \
                if e.value else ""
            bounds = ",".join(str(int(v)) for v in e.bounds) \
                if e.bounds else ""
            parts.append(
                f"{e.role}:{_norm(e.label)}:{val}:{bounds}:"
                f"{int(e.enabled)}:"
                f"{str(e.attrs.get('selector', ''))[:1000]}")
        digest = hashlib.sha256(
            "|".join(parts).encode()).hexdigest()[:16]
        self._hash_cache["layout"] = digest
        return digest

    @property
    def content_hash(self) -> str:
        cached = self._hash_cache.get("content")
        if cached:
            return cached
        raw = self.layout_hash + "|" + _norm(self.text)
        digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
        self._hash_cache["content"] = digest
        return digest

    def find(self, query: str, *, role: str = "",
             fuzzy: bool = False,
             exact_only: bool = False) -> Optional[Element]:
        """Resolve a human description ('Compose', 'Search mail') to an
        element in *this* observation. Exact first, substring second,
        fuzzy only when asked (repair path). ``exact_only`` is for
        identity targets (a DM recipient, a Send button): a substring
        neighbour such as 'jasleen.k' is a different person, never a
        match for 'jasleen'."""
        fuzzy = fuzzy is True
        exact_only = exact_only is True
        role = role if isinstance(role, str) else ""
        if not isinstance(query, str) or len(query) > 1000:
            return None  # truncated identity never exact-matches
        q = _norm(query)
        if not q:
            return None
        pool = [e for e in self.elements
                if getattr(e, "enabled", False) is True
                and (not role or e.role == role)]
        exact = [e for e in pool if _norm(e.label) == q
                 and getattr(e, "label_truncated", False)
                 is False]
        if exact and any(
                _norm(e.label) != q
                and _fold(e.label) == _fold(query)
                for e in pool):
            raise LookupError(
                f"ambiguous: homoglyph twin of {query!r} "
                "present; refusing to guess")
        if len(exact) > 1:
            raise LookupError(
                f"ambiguous: {len(exact)} elements exactly named "
                f"{query!r}; refusing to guess")
        if exact:
            return exact[0]
        if exact_only:
            return None
        subs = [e for e in pool
                if (q in _norm(e.label) or q in _norm(e.text))
                and not (_norm(e.label) == q
                         and getattr(e, "label_truncated",
                                     False) is not False)]
        if len(subs) > 1 and len({_norm(e.label) for e in subs}) == 1:
            raise LookupError(
                f"ambiguous: {len(subs)} elements named "
                f"{subs[0].label!r}; refusing to guess")
        if len(subs) > 1 and len({_norm(e.label) for e in subs}) > 1:
            # Prefer shortest label only if it is a word-boundary
            # prefix and unique at that length; else ambiguous.
            subs_sorted = sorted(subs, key=lambda e: len(e.label))
            _shortest = _norm(subs_sorted[0].label)
            if not (_shortest.startswith(q + " ")
                    or (" " + q + " ") in (" " + _shortest + " ")):
                # Shortest substring neighbour is a different
                # word ("Sender" for "Send"), not a word-boundary
                # prefix of the target: ambiguity, never a guess.
                raise LookupError(
                    f"ambiguous: {str(query)[:200]!r} matches "
                    f"{[redacted_cap(e.label, 200) for e in subs[:10]]}; "
                    "refusing to guess")
            if len(subs_sorted[0].label) == len(subs_sorted[1].label):
                raise LookupError(
                    f"ambiguous: {str(query)[:200]!r} matches "
                    f"{[redacted_cap(e.label, 200) for e in subs[:10]]}; "
                    "refusing to guess")
            return subs_sorted[0]
        if subs:
            return subs[0]
        if fuzzy and pool:
            # A homoglyph twin or a truncated prefix is not
            # fuzzy identity evidence for the target.
            _fuzzy_pool = [
                e for e in pool
                if getattr(e, "label_truncated", False) is False
                and not (_norm(e.label) != q
                         and _fold(e.label) == _fold(query))]
            scored = sorted(
                ((SequenceMatcher(
                    None, q, _norm(e.label)).ratio(), e)
                 for e in _fuzzy_pool),
                key=lambda item: item[0], reverse=True)
            if scored and scored[0][0] >= 0.6:
                if len(scored) > 1 and scored[1][0] >= \
                        scored[0][0] - 1e-9:
                    # Equal fuzzy evidence for two controls is
                    # ambiguity, never a guessed first match.
                    raise LookupError(
                        "ambiguous: fuzzy target matches "
                        f"{len(scored)} elements equally; "
                        "refusing to guess")
                return scored[0][1]
        return None

    def contains(self, text: str) -> bool:
        if not isinstance(text, str):
            return False
        t = _norm(text)
        return bool(t) and (t in _norm(self.text) or
                            t in _norm(self.title) or
                            any(t in _norm(e.label) or t in _norm(e.text)
                                or t in _norm(e.value)
                                for e in self.elements))

    def summary(self, limit: int = 60) -> str:
        """Compact text form for a planner prompt: structure, not pixels."""
        cap = limit if isinstance(limit, int) \
            and not isinstance(limit, bool) else 60
        cap = max(0, min(500, cap))
        safe_url = re.split(r"[?#]", self.url or "")[0][:512]
        safe_url = re.sub(r"^(\w[\w+.-]*://)[^/@]*@",
                          r"\1", safe_url)
        lines = [f"[{redacted_cap(self.surface, 64)}] "
                 f"{redacted_cap(self.title, 256)} "
                 f"{redacted_cap(safe_url, 512)}".strip()]
        for e in self.elements[:cap]:
            _secret = (e.attrs.get("type") == "password"
                       or "password" in e.label.lower())
            _label = redacted_cap(e.label, 1000)
            lines.append(f"- {redacted_cap(e.role, 128) or 'element'}: {_label!r}"
                         + (f" value={'[redacted]' if _secret else redacted_cap(e.value, 2000)!r}"
                            if e.value else ""))
        return "\n".join(lines)


@dataclass(frozen=True)
class ObservationDiff:
    appeared: tuple = ()           # labels only in the new observation
    disappeared: tuple = ()
    title_changed: bool = False
    url_changed: bool = False
    value_changed: bool = False    # a field value changed in place
    # Bounds-aware: same labels, different geometry. A dragged
    # clip / moved slider / scrubbed playhead is a real change
    # editing verification must see (label-set diff missed it).
    moved: tuple = ()              # labels whose x/y moved > tol
    resized: tuple = ()            # labels whose w/h changed > tol
    enabled_changed: tuple = ()    # labels whose enabled flipped
    truncated: bool = False        # either inventory was capped:
    # appeared/disappeared may be truncation, not real change;
    # consumers must not read this diff as complete evidence.

    def __post_init__(self):
        for name in ("appeared", "disappeared", "moved",
                     "resized", "enabled_changed"):
            value = getattr(self, name)
            object.__setattr__(
                self, name,
                tuple(str(v)[:1000] for v in value[:1000]
                      if isinstance(v, str))
                if isinstance(value, (list, tuple)) else ())
        for name in ("title_changed", "url_changed",
                     "value_changed", "truncated"):
            object.__setattr__(self, name,
                               getattr(self, name) is True)

    @property
    def changed(self) -> bool:
        # Mutated corrupt flags ("false") are not evidence.
        return bool(
            (self.appeared if isinstance(
                self.appeared, (list, tuple)) else ())
            or (self.disappeared if isinstance(
                self.disappeared, (list, tuple)) else ())
            or self.title_changed is True
            or self.url_changed is True
            or self.value_changed is True
            or (self.moved if isinstance(
                self.moved, (list, tuple)) else ())
            or (self.resized if isinstance(
                self.resized, (list, tuple)) else ())
            or (self.enabled_changed if isinstance(
                self.enabled_changed, (list, tuple)) else ()))


def diff(before: Observation, after: Observation) -> ObservationDiff:
    from collections import Counter
    for _obs in (before, after):
        if not isinstance(getattr(_obs, "elements", None),
                          (list, tuple)) or not all(
                isinstance(e, Element) for e in _obs.elements) \
                or not isinstance(getattr(_obs, "title", None), str) \
                or not isinstance(getattr(_obs, "url", None), str):
            # Corrupt inventory is unknown, never a reliable
            # title/url/value change fabricated from bad types.
            return ObservationDiff(truncated=True)
    _bc = Counter(_norm(e.label) for e in before.elements if e.label)
    _ac = Counter(_norm(e.label) for e in after.elements if e.label)
    b = set(_bc)
    a = set(_ac)
    _dup_gone = {k for k in b & a if _ac[k] < _bc[k]}
    _dup_new = {k for k in b & a if _ac[k] > _bc[k]}

    def values(obs: Observation) -> list:
        # Values are compared hashed: a password field's value must
        # never need to sit in a diff/report to prove change. A
        # multiset, not label-keyed: editor controls are often
        # unlabeled, and typing/Enter changes only their value.
        return sorted(hashlib.sha256(
            (e.value or "").encode()).hexdigest()[:8]
            for e in obs.elements if e.value)
    # Match uniquely-labelled elements for geometry comparison;
    # ambiguous duplicates are skipped (never guess which moved).
    def unique(obs):
        seen, dup = {}, set()
        for e in obs.elements:
            key = (e.role, _norm(e.label))
            if not key[1]:
                continue
            if key in seen:
                dup.add(key)
            seen[key] = e
        return {k: v for k, v in seen.items() if k not in dup}
    ub, ua = unique(before), unique(after)
    moved, resized, flipped = [], [], []
    for key in ub.keys() & ua.keys():
        eb, ea = ub[key], ua[key]
        if eb.enabled != ea.enabled:
            flipped.append(key[1])
        if eb.bounds and ea.bounds and len(eb.bounds) >= 4 \
                and len(ea.bounds) >= 4:
            if abs(eb.bounds[0] - ea.bounds[0]) > 2 \
                    or abs(eb.bounds[1] - ea.bounds[1]) > 2:
                moved.append(key[1])
            if abs(eb.bounds[2] - ea.bounds[2]) > 2 \
                    or abs(eb.bounds[3] - ea.bounds[3]) > 2:
                resized.append(key[1])
    return ObservationDiff(
        appeared=tuple(sorted((a - b) | _dup_new)),
        disappeared=tuple(sorted((b - a) | _dup_gone)),
        title_changed=before.title != after.title,
        url_changed=before.url != after.url,
        value_changed=values(before) != values(after),
        moved=tuple(sorted(moved)),
        resized=tuple(sorted(resized)),
        enabled_changed=tuple(sorted(flipped)),
        truncated=(getattr(before, "truncated", False) is not False
                   or getattr(after, "truncated", False) is not False
                   or getattr(before, "text_truncated", False)
                   is not False
                   or getattr(after, "text_truncated", False)
                   is not False),
    )


# DOM extraction script for the browser adapter: visible interactive
# elements with accessible names, bounded so snapshots stay fast.
DOM_SNAPSHOT_JS = r"""
() => {
  const els = [];
  const sel = 'a,button,input,textarea,select,[role],h1,h2,h3,[contenteditable]';
  const nodes = document.querySelectorAll(sel);
  let i = 0;
  let total_seen = 0;
  let scanned = 0;
  let truncated = false;
  for (const n of nodes) {
    // Count eligible elements past the 300 cap (bounded scan)
    // so a missing target reads as truncation, not absence.
    if (++scanned > 5000) { truncated = true; break; }
    const r = n.getBoundingClientRect();
    const style = getComputedStyle(n);
    if (r.width === 0 || r.height === 0 || (style.visibility === 'hidden' || style.visibility === 'collapse')
        || style.display === 'none' || parseFloat(style.opacity || '1') <= 0.01
        || n.getAttribute('aria-hidden') === 'true'
        || r.bottom < 0 || r.right < 0
        || r.top > innerHeight * 3 || r.left > innerWidth * 3) continue;
    total_seen++;
    if (i >= 300) { truncated = true; continue; }
    const rawName = (n.getAttribute('aria-label') || n.placeholder
      || n.innerText
      || (n.type === 'password' ? '' : n.value)
      || n.title || '').trim();
    const name = rawName.slice(0, 120);
    const rawText = (n.innerText || '').trim();
    els.push({
      ref: 'e' + (i++),
      role: n.getAttribute('role') || n.tagName.toLowerCase(),
      name, label_truncated: rawName.length > 120
        || rawText.length > 200
        || (n.type !== 'password' && (n.value || '').length > 200),
      text: rawText.slice(0, 200),
      value: (n.type === 'password' ? '' : (n.value || '')).slice(0, 200),
      type: n.type || '',
      enabled: !n.disabled,
      bounds: [r.x, r.y, r.width, r.height],
      selector: n.id ? '#' + CSS.escape(n.id)
        : (n.getAttribute('data-testid')
           ? '[data-testid=' + JSON.stringify(
               n.getAttribute('data-testid')) + ']'
           : (n.name ? n.tagName.toLowerCase() + '[name='
               + JSON.stringify(n.name) + ']' : '')),
    });
  }
  const fullText = document.body ? document.body.innerText : '';
  return {title: document.title, url: location.href, elements: els,
          truncated, total_seen,
          text_truncated: fullText.length > 8000,
          text: fullText.slice(0, 8000),
          geometry: {
            viewport_css: [innerWidth, innerHeight],
            device_pixel_ratio: devicePixelRatio || 1,
            scroll_css: [scrollX || 0, scrollY || 0],
            screen_x: screenX, screen_y: screenY,
            outer_w: outerWidth, outer_h: outerHeight,
            page_visible: document.visibilityState === 'visible',
            page_focused: document.hasFocus(),
          }};
}
"""


def _row_text(row, key, cap=2000):
    value = row.get(key, "")
    return value[:cap] if isinstance(value, str) else ""


def _row_label_truncated(row) -> bool:
    if row.get("label_truncated") is True:
        return True
    return any(isinstance(row.get(k), str)
               and len(row[k]) > cap
               for k, cap in (("name", 1000), ("text", 2000),
                              ("value", 2000)))


def _row_bounds(row):
    bounds = row.get("bounds")
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        return tuple(bounds)
    return None


def _row_enabled(row) -> bool:
    """Enabled only when visible and enabled are proven: a
    hidden/offscreen/corrupt-visibility row is not a target."""
    if row.get("enabled", True) is not True:
        return False
    if _hidden_indicated(row):
        return False
    # UIA rows carry visibility inside attrs, not top-level.
    if _hidden_indicated(row.get("attrs")):
        return False
    return True


def _is_password_row(row):
    return str(row.get("type", "")).lower() == "password" \
        or "password" in _row_text(row, "name").lower()


def observation_from_dom(data: Dict[str, Any]) -> Observation:
    if not isinstance(data, dict):
        return Observation(surface="browser", source="dom",
                           truncated=True)
    raw_elements = data.get("elements")
    _inventory_unknown = not isinstance(raw_elements, (list, tuple))
    if _inventory_unknown:
        raw_elements = []
    _corrupt_rows = any(
        not isinstance(e, dict) for e in raw_elements[:1000])
    elements = tuple(
        Element(ref=_row_text(e, "ref", 256) or str(i),
                role=_row_text(e, "role", 128),
                name=_row_text(e, "name", 1000),
                text=_row_text(e, "text"),
                value=("" if _is_password_row(e)
                       else _row_text(e, "value")),
                enabled=_row_enabled(e),
                bounds=_row_bounds(e),
                attrs={"selector": _row_text(e, "selector", 1000),
                       "type": _row_text(e, "type", 128)},
                label_truncated=_row_label_truncated(e))
        for i, e in enumerate(raw_elements[:1000])
        if isinstance(e, dict))
    raw_geo = data.get("geometry")
    geometry = {}
    if isinstance(raw_geo, dict) and raw_geo:
        from friday.overlay.geometry import dom_content_origin

        def _num(value):
            if isinstance(value, bool) \
                    or not isinstance(value, (int, float)):
                raise ValueError("geometry value is not numeric")
            if abs(value) > 100000:
                raise ValueError("geometry value out of range")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("geometry value out of range")
            return number

        def _pair(value):
            if not isinstance(value, (list, tuple)) \
                    or len(value) != 2:
                raise ValueError("geometry pair malformed")
            return [_num(value[0]), _num(value[1])]

        try:
            dpr = _num(raw_geo.get("device_pixel_ratio", 1.0))
            if not 0 < dpr <= 8.0:
                raise ValueError("device pixel ratio out of range")
        except ValueError:
            # Unknown scale is unknown geometry: inventing
            # dpr=1 places clicks at wrong coordinates.
            return Observation(
                surface="browser",
                title=_row_text(data, "title", 1024),
                url=_row_text(data, "url", 4096),
                elements=elements,
                text=_row_text(data, "text", 20000), source="dom",
                geometry={"device_pixel_ratio": 1.0,
                          "page_visible": False,
                          "page_focused": False,
                          "geometry_error": "ValueError",
                          "window_minimized": True},
                truncated=True,
                total_seen=len(elements),
                text_truncated=True)
        geometry = {
            "device_pixel_ratio": dpr,
            # Unknown visibility is not visible.
            "page_visible": raw_geo.get("page_visible") is True,
            "page_focused": raw_geo.get("page_focused") is True,
        }
        try:
            viewport = _pair(raw_geo.get("viewport_css"))
            if viewport[0] <= 0 or viewport[1] <= 0:
                raise ValueError("viewport not positive")
            geometry["viewport_css"] = viewport
            geometry["scroll_css"] = _pair(
                raw_geo.get("scroll_css", [0, 0]))
            screen_x = _num(raw_geo["screen_x"])
            screen_y = _num(raw_geo["screen_y"])
            outer_w = _num(raw_geo["outer_w"])
            outer_h = _num(raw_geo["outer_h"])
            origin = dom_content_origin(
                screen_x, screen_y, outer_w, outer_h,
                viewport[0], viewport[1], dpr)
            if not all(math.isfinite(float(v)) for v in origin):
                raise ValueError("content origin non-finite")
            geometry["content_origin_screen"] = list(origin)
            geometry["window_rect_screen"] = [
                screen_x * dpr, screen_y * dpr,
                outer_w * dpr, outer_h * dpr]
            # Minimised Chrome reports a tiny/off-screen window.
            geometry["window_minimized"] = bool(
                outer_w <= 0 or outer_h <= 0
                or screen_x < -30000 or screen_y < -30000)
        except Exception as exc:
            geometry["geometry_error"] = type(exc).__name__
            geometry["window_minimized"] = True
    _reported_trunc = data.get("truncated", False)
    _reported_total = data.get("total_seen", len(raw_elements))
    _reported_text_trunc = data.get("text_truncated", False)
    _flags_corrupt = (
        not isinstance(_reported_trunc, bool)
        or not isinstance(_reported_text_trunc, bool)
        or isinstance(_reported_total, bool)
        or not isinstance(_reported_total, int)
        or _reported_total < 0)
    return Observation(
        surface="browser", title=_row_text(data, "title", 1024),
        url=_row_text(data, "url", 4096), elements=elements,
        text=_row_text(data, "text", 20000), source="dom",
        geometry=geometry,
        truncated=(_inventory_unknown or _corrupt_rows
                   or len(raw_elements) > 1000
                   or _reported_trunc is True or _flags_corrupt
                   or any(isinstance(data.get(k), str)
                          and len(data[k]) > cap
                          for k, cap in (("title", 1024),
                                         ("url", 4096)))),
        total_seen=(_reported_total
                    if isinstance(_reported_total, int)
                    and not isinstance(_reported_total, bool)
                    and _reported_total >= 0
                    else len(raw_elements)),
        text_truncated=(_reported_text_trunc is True
                        or not isinstance(
                            _reported_text_trunc, bool)
                        or (isinstance(data.get("text"), str)
                            and len(data["text"]) > 20000)))


def observation_from_uia(title: str, rows: Sequence[Dict[str, Any]],
                         geometry: Optional[Dict[str, Any]] = None,
                         *, truncated: bool = False,
                         total_seen: int = 0,
                         process: str = "") -> Observation:
    _inventory_unknown = not isinstance(rows, (list, tuple))
    raw_rows = rows if isinstance(rows, (list, tuple)) else ()
    _corrupt_rows = any(
        not isinstance(r, dict) for r in raw_rows[:1000])
    elements = tuple(
        Element(ref=_row_text(r, "ref", 256) or str(i),
                role=_row_text(r, "role", 128),
                name=_row_text(r, "name", 1000),
                text=_row_text(r, "text"),
                value=("" if _is_password_row(r)
                       else _row_text(r, "value")),
                enabled=_row_enabled(r),
                bounds=_row_bounds(r),
                attrs=r.get("attrs") if isinstance(
                    r.get("attrs"), dict) else {},
                label_truncated=_row_label_truncated(r))
        for i, r in enumerate(raw_rows[:1000])
        if isinstance(r, dict))
    return Observation(
        surface="desktop",
        title=title[:1024] if isinstance(title, str) else "",
        elements=elements,
        text=" ".join(e.label for e in elements)[:20000],
        source="uia",
        geometry=dict(geometry) if isinstance(geometry, dict)
        else {},
        truncated=truncated is True or _inventory_unknown
        or _corrupt_rows or len(raw_rows) > 1000
        or (isinstance(title, str) and len(title) > 1024)
        or (isinstance(process, str) and len(process) > 256),
        total_seen=total_seen,
        text_truncated=len(
            " ".join(e.label for e in elements)) > 20000,
        process=process[:256] if isinstance(process, str) else "")
