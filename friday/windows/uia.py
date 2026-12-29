"""UIA / MSAA adapter: structured tree before pixels, always.

Lazy bindings (pywinauto BSD-3, uiautomation Apache-2.0, comtypes
MIT). Pattern allowlist only; password fields refuse Value by
design and JARVIS never works around that. Fake backend for tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from friday.errors import SurfaceUnavailable

__all__ = ["SurfaceUnavailable", "UiaElement", "PATTERNS",
           "BOUND_PATTERNS", "UNBOUND_PATTERNS",
           "MUTATING_PATTERNS", "pattern_status"]


PATTERNS = ("Invoke", "Value", "Toggle", "Selection", "ExpandCollapse",
            "RangeValue", "Scroll", "Text", "Grid", "Window",
            "Transform")
# Patterns with a real binding in the pywinauto backend. Text/
# Grid/Transform are recognised but unbound; status says so and
# they are never advertised as available on an element.
BOUND_PATTERNS = ("Invoke", "Value", "Toggle", "Selection",
                  "ExpandCollapse", "RangeValue", "Scroll", "Window")
UNBOUND_PATTERNS = ("Text", "Grid", "Transform")
MUTATING_PATTERNS = frozenset(BOUND_PATTERNS)


def pattern_status() -> dict:
    return {"bound": list(BOUND_PATTERNS),
            "unbound": list(UNBOUND_PATTERNS),
            "detail": "Text/Grid/Transform recognised, no binding; "
                      "Window requires the announced foreground "
                      "lane; password Value is refused by design"}


@dataclass
class UiaElement:
    name: str = field(repr=False)
    role: str = ""
    hwnd: int = 0
    runtime_id: tuple = ()
    bounds: tuple = ()          # physical px, one coordinate space
    patterns: tuple = ()
    value: Optional[str] = field(default=None, repr=False)
    is_password: bool = False

    def fingerprint(self) -> str:
        # Hash the FULL name/role: a truncated prefix fingerprint
        # collides for elements differing only past the cut, and
        # the raw name (possibly secret) never enters the token.
        import hashlib
        name = hashlib.sha256(
            (self.name if isinstance(self.name, str) else "")
            .encode("utf-8", "replace")).hexdigest()[:32]
        role = hashlib.sha256(
            (self.role if isinstance(self.role, str) else "")
            .encode("utf-8", "replace")).hexdigest()[:16]
        hwnd = self.hwnd if isinstance(self.hwnd, int) \
            and not isinstance(self.hwnd, bool) \
            and 0 <= self.hwnd <= 2 ** 63 - 1 else -1
        rid = self.runtime_id if isinstance(
            self.runtime_id, (tuple, list)) \
            and len(self.runtime_id) <= 32 and all(
                isinstance(v, int) and not isinstance(v, bool)
                and abs(v) <= 2 ** 63 - 1
                for v in self.runtime_id) else ()
        bounds = tuple(self.bounds) if isinstance(
            self.bounds, (tuple, list)) and len(self.bounds) == 4 \
            and all(isinstance(v, int) and not isinstance(v, bool)
                    and abs(v) <= 100000 for v in self.bounds) \
            else ()
        patterns = tuple(sorted(
            p for p in self.patterns if p in BOUND_PATTERNS)) \
            if isinstance(self.patterns, (tuple, list)) else ()
        return (f"{hwnd}:{tuple(rid)}:{name}:{role}:{bounds}:"
                f"{patterns}:{self.is_password is not False}")


def _scrub_password(element: UiaElement) -> UiaElement:
    """Bounded, typed copy: a password element's value never
    leaves the adapter, unbound/bogus patterns are never
    advertised, and corrupt fields never pass through raw."""
    # Bounded scan + dedupe below: advertising fewer patterns
    # than claimed is fail-closed, duplicates are not evidence.
    patterns = element.patterns[:64] if isinstance(
        element.patterns, (tuple, list)) else ()
    value = element.value if isinstance(element.value, str) \
        else None
    if value is not None and len(value) > 10000:
        # Truncated value presented as whole could verify a
        # wrong field; oversized is unknown (None).
        value = None
    # Only exactly False is "not a password field": a corrupt
    # flag scrubs the value instead of leaking it.
    is_pw = element.is_password is not False
    bounds = tuple(element.bounds) if isinstance(
        element.bounds, (tuple, list)) and len(element.bounds) == 4 \
        and all(isinstance(v, int) and not isinstance(v, bool)
                and abs(v) <= 100000 for v in element.bounds) else ()
    rid = tuple(element.runtime_id) if isinstance(
        element.runtime_id, (tuple, list)) \
        and len(element.runtime_id) <= 32 and all(
            isinstance(v, int) and not isinstance(v, bool)
            and abs(v) <= 2 ** 63 - 1
            for v in element.runtime_id) else ()
    cleaned = UiaElement(
        name=element.name[:500] if isinstance(
            element.name, str) else "",
        role=element.role[:80] if isinstance(
            element.role, str) else "",
        hwnd=element.hwnd if isinstance(element.hwnd, int)
        and not isinstance(element.hwnd, bool)
        and 0 <= element.hwnd <= 2 ** 63 - 1 else 0,
        runtime_id=rid, bounds=bounds,
        patterns=tuple(dict.fromkeys(
            p for p in patterns if p in BOUND_PATTERNS)),
        value=None if is_pw else value,
        is_password=True if is_pw else False)
    # Identity preserved when nothing needed scrubbing (callers
    # bind observations to the element object they saw).
    if cleaned == element and element.is_password is False:
        return element
    return cleaned


