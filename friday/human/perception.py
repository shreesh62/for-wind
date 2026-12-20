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
import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Sequence


def _norm(text: str) -> str:
    return " ".join(str(text or "").lower().split())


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

    @property
    def label(self) -> str:
        return self.name or self.text

    def to_dict(self) -> dict:
        _secret = (self.attrs.get("type") == "password"
                   or "password" in self.label.lower())
        return {"ref": self.ref, "role": self.role, "name": self.name,
                "text": self.text,
                "value": "[redacted]" if _secret and self.value
                else self.value,
                "enabled": self.enabled, "bounds": self.bounds}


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
    _hash_cache: dict = field(default_factory=dict, repr=False,
                              compare=False)

    _counter = itertools.count(1)

    def __post_init__(self):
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
                            attrs=e.attrs)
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

    def candidates(self, query: str, *, role: str = "",
                   limit: int = 5) -> list:
        """Scored grounding candidates (localdive Apache-2.0
        confidence-floor shape): exact 1.0, prefix 0.9, substring
        0.75, else fuzzy ratio. Surfaced on ambiguity/low
        confidence so the caller can ask, never auto-click."""
        q = _norm(query)
        if not q:
            return []
        scored, rest = [], []
        for e in self.elements:
            if not e.enabled or (role and e.role != role):
                continue
            label = _norm(e.label)
            if not label:
                continue
            if label == q:
                score = 1.0
            elif label.startswith(q):
                score = 0.9
            elif q in label or q in _norm(e.text):
                score = 0.75
            else:
                rest.append((e, label))  # fuzzy is the expensive pass
                continue
            scored.append({"ref": e.ref, "label": e.label,
                           "role": e.role, "score": round(score, 3)})
        # Only pay SequenceMatcher over the whole snapshot when
        # cheap signals did not already fill the candidate list.
        if len(scored) < limit:
            for e, label in rest:
                score = SequenceMatcher(None, q, label).ratio()
                if score >= 0.4:
                    scored.append({"ref": e.ref, "label": e.label,
                                   "role": e.role,
                                   "score": round(score, 3)})
        scored.sort(key=lambda c: (-c["score"], c["label"]))
        return scored[:max(1, limit)]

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
                f"{int(e.enabled)}:{e.attrs.get('selector','')}")
        digest = hashlib.sha256(
            "|".join(parts).encode()).hexdigest()[:16]
        self._hash_cache["layout"] = digest
        return digest

    @property
    def content_hash(self) -> str:
        cached = self._hash_cache.get("content")
        if cached:
            return cached
        raw = self.layout_hash + "|" + _norm(self.text)[:4000]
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
        q = _norm(query)
        if not q:
            return None
        pool = [e for e in self.elements
                if e.enabled and (not role or e.role == role)]
        exact = [e for e in pool if _norm(e.label) == q]
        if len(exact) > 1:
            raise LookupError(
                f"ambiguous: {len(exact)} elements exactly named "
                f"{query!r}; refusing to guess")
        if exact:
            return exact[0]
        if exact_only:
            return None
        subs = [e for e in pool
                if q in _norm(e.label) or q in _norm(e.text)]
        if len(subs) > 1 and len({_norm(e.label) for e in subs}) > 1:
            # Prefer shortest label only if it is a word-boundary
            # prefix and unique at that length; else ambiguous.
            subs_sorted = sorted(subs, key=lambda e: len(e.label))
            if len(subs_sorted[0].label) == len(subs_sorted[1].label):
                raise LookupError(
                    f"ambiguous: {query!r} matches "
                    f"{[e.label for e in subs]}; refusing to guess")
            return subs_sorted[0]
        if subs:
            return subs[0]
        if fuzzy and pool:
            best = max(pool, key=lambda e: SequenceMatcher(
                None, q, _norm(e.label)).ratio())
            if SequenceMatcher(None, q, _norm(best.label)).ratio() >= 0.6:
                return best
        return None

    def contains(self, text: str) -> bool:
        t = _norm(text)
        return bool(t) and (t in _norm(self.text) or
                            t in _norm(self.title) or
                            any(t in _norm(e.label) or t in _norm(e.text)
                                for e in self.elements))

    def summary(self, limit: int = 60) -> str:
        """Compact text form for a planner prompt: structure, not pixels."""
        lines = [f"[{self.surface}] {self.title} {self.url}".strip()]
        for e in self.elements[:limit]:
            _secret = (e.attrs.get("type") == "password"
                       or "password" in e.label.lower())
            lines.append(f"- {e.role or 'element'}: {e.label!r}"
                         + (f" value={'[redacted]' if _secret else e.value!r}"
                            if e.value else ""))
        return "\n".join(lines)


@dataclass(frozen=True)
class ObservationDiff:
    appeared: tuple = ()           # labels only in the new observation
    disappeared: tuple = ()
    title_changed: bool = False
    url_changed: bool = False
    value_changed: bool = False    # a field value changed in place

    @property
    def changed(self) -> bool:
        return bool(self.appeared or self.disappeared
                    or self.title_changed or self.url_changed
                    or self.value_changed)


def diff(before: Observation, after: Observation) -> ObservationDiff:
    b = {_norm(e.label) for e in before.elements if e.label}
    a = {_norm(e.label) for e in after.elements if e.label}

    def values(obs: Observation) -> dict:
        # Values are compared hashed: a password field's value must
        # never need to sit in a diff/report to prove change.
        return {_norm(e.label): hashlib.sha256(
                    (e.value or "").encode()).hexdigest()[:8]
                for e in obs.elements if e.label}
    bv, av = values(before), values(after)
    return ObservationDiff(
        appeared=tuple(sorted(a - b)),
        disappeared=tuple(sorted(b - a)),
        title_changed=before.title != after.title,
        url_changed=before.url != after.url,
        value_changed=any(bv.get(k) != av.get(k)
                          for k in bv.keys() & av.keys()),
    )


# DOM extraction script for the browser adapter: visible interactive
# elements with accessible names, bounded so snapshots stay fast.
DOM_SNAPSHOT_JS = r"""
() => {
  const els = [];
  const sel = 'a,button,input,textarea,select,[role],h1,h2,h3,[contenteditable]';
  const nodes = document.querySelectorAll(sel);
  let i = 0;
  for (const n of nodes) {
    if (i >= 300) break;
    const r = n.getBoundingClientRect();
    const style = getComputedStyle(n);
    if (r.width === 0 || r.height === 0 || style.visibility === 'hidden'
        || style.display === 'none' || style.opacity === '0'
        || n.getAttribute('aria-hidden') === 'true'
        || r.bottom < 0 || r.right < 0
        || r.top > innerHeight * 3 || r.left > innerWidth * 3) continue;
    const name = (n.getAttribute('aria-label') || n.placeholder
      || n.innerText || n.value || n.title || '').trim().slice(0, 120);
    els.push({
      ref: 'e' + (i++),
      role: n.getAttribute('role') || n.tagName.toLowerCase(),
      name, text: (n.innerText || '').trim().slice(0, 200),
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
  return {title: document.title, url: location.href, elements: els,
          text: (document.body ? document.body.innerText : '').slice(0, 8000),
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


def observation_from_dom(data: Dict[str, Any]) -> Observation:
    elements = tuple(
        Element(ref=str(e.get("ref", i)), role=str(e.get("role", "")),
                name=str(e.get("name", "")), text=str(e.get("text", "")),
                value=("" if e.get("type") == "password"
                       or "password" in str(e.get("name","")).lower()
                       else str(e.get("value", ""))),
                enabled=bool(e.get("enabled", True)),
                bounds=tuple(e["bounds"]) if e.get("bounds") else None,
                attrs={"selector": e.get("selector", ""),
                       "type": e.get("type", "")})
        for i, e in enumerate(data.get("elements", [])))
    raw_geo = data.get("geometry") or {}
    geometry = {}
    if raw_geo:
        from friday.overlay.geometry import dom_content_origin
        dpr = float(raw_geo.get("device_pixel_ratio") or 1.0)
        geometry = {
            "viewport_css": raw_geo.get("viewport_css"),
            "device_pixel_ratio": dpr,
            "scroll_css": raw_geo.get("scroll_css") or [0, 0],
            "page_visible": bool(raw_geo.get("page_visible", True)),
            "page_focused": bool(raw_geo.get("page_focused", False)),
        }
        try:
            origin = dom_content_origin(
                float(raw_geo["screen_x"]), float(raw_geo["screen_y"]),
                float(raw_geo["outer_w"]), float(raw_geo["outer_h"]),
                float(raw_geo["viewport_css"][0]),
                float(raw_geo["viewport_css"][1]), dpr)
            geometry["content_origin_screen"] = list(origin)
            geometry["window_rect_screen"] = [
                float(raw_geo["screen_x"]) * dpr,
                float(raw_geo["screen_y"]) * dpr,
                float(raw_geo["outer_w"]) * dpr,
                float(raw_geo["outer_h"]) * dpr]
            # Minimised Chrome reports a tiny/off-screen window.
            geometry["window_minimized"] = bool(
                float(raw_geo["outer_w"]) <= 0
                or float(raw_geo["screen_x"]) < -30000)
        except Exception:
            pass  # no origin: cursor refuses, action unaffected
    return Observation(surface="browser", title=str(data.get("title", "")),
                       url=str(data.get("url", "")), elements=elements,
                       text=str(data.get("text", "")), source="dom",
                       geometry=geometry)


def observation_from_uia(title: str, rows: Sequence[Dict[str, Any]],
                         geometry: Optional[Dict[str, Any]] = None
                         ) -> Observation:
    elements = tuple(
        Element(ref=str(r.get("ref", i)), role=str(r.get("role", "")),
                name=str(r.get("name", "")), text=str(r.get("text", "")),
                value=str(r.get("value", "")),
                enabled=bool(r.get("enabled", True)),
                bounds=tuple(r["bounds"]) if r.get("bounds") else None)
        for i, r in enumerate(rows))
    return Observation(surface="desktop", title=title, elements=elements,
                       text=" ".join(e.label for e in elements),
                       source="uia", geometry=dict(geometry or {}))
