"""Perception: JARVIS's eyes on the human surface.

One snapshot type for every surface -- a browser page's DOM, a Windows
app's UI Automation tree, or OCR/vision fallback output. The operator
only ever acts on a *fresh* observation and re-observes after acting:
observation-bound actions, so a changed layout is noticed, not clicked
through blindly.
"""

from __future__ import annotations

import hashlib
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

    @property
    def layout_hash(self) -> str:
        """Hash of everything that changes meaning (B-H1): URL,
        labels, field values (hashed), bounds, enabled, selector."""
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
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]

    @property
    def content_hash(self) -> str:
        raw = self.layout_hash + "|" + _norm(self.text)[:4000]
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def find(self, query: str, *, role: str = "",
             fuzzy: bool = False) -> Optional[Element]:
        """Resolve a human description ('Compose', 'Search mail') to an
        element in *this* observation. Exact first, substring second,
        fuzzy only when asked (repair path)."""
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

    @property
    def changed(self) -> bool:
        return bool(self.appeared or self.disappeared
                    or self.title_changed or self.url_changed)


def diff(before: Observation, after: Observation) -> ObservationDiff:
    b = {_norm(e.label) for e in before.elements if e.label}
    a = {_norm(e.label) for e in after.elements if e.label}
    return ObservationDiff(
        appeared=tuple(sorted(a - b)),
        disappeared=tuple(sorted(b - a)),
        title_changed=before.title != after.title,
        url_changed=before.url != after.url,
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
      selector: n.id ? '#' + CSS.escape(n.id) : '',
    });
  }
  return {title: document.title, url: location.href, elements: els,
          text: (document.body ? document.body.innerText : '').slice(0, 8000)};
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
    return Observation(surface="browser", title=str(data.get("title", "")),
                       url=str(data.get("url", "")), elements=elements,
                       text=str(data.get("text", "")), source="dom")


def observation_from_uia(title: str, rows: Sequence[Dict[str, Any]]) -> Observation:
    elements = tuple(
        Element(ref=str(r.get("ref", i)), role=str(r.get("role", "")),
                name=str(r.get("name", "")), text=str(r.get("text", "")),
                value=str(r.get("value", "")),
                enabled=bool(r.get("enabled", True)),
                bounds=tuple(r["bounds"]) if r.get("bounds") else None)
        for i, r in enumerate(rows))
    return Observation(surface="desktop", title=title, elements=elements,
                       text=" ".join(e.label for e in elements),
                       source="uia")
