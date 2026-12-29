"""Shared strict validation for desktop/vision adapters.

Dispatched input is not measured effect: success here means the
input was sent, evidence stays empty, and a repeat could duplicate
it -- hence landed/do-not-retry metadata, never a retry hint.
"""
from __future__ import annotations

import math

from friday.actions.result import ActionEvidence, ActionResult
from friday.exc_note import exc_note

DIRECTIONS = ("up", "down", "left", "right", "u", "d", "l", "r")


def text_of(element) -> str:
    # Only exactly False is not-a-password; a corrupt flag must
    # not leak a password field's text into matching/logs.
    if getattr(element, "is_password", False) is not False:
        return ""
    t = getattr(element, "text", "")
    return t[:500] if isinstance(t, str) else ""


def valid_point(bbox):
    if not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
        return None
    vals = []
    for v in bbox:
        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                or abs(v) > 100_000 or (isinstance(v, float)
                                        and not math.isfinite(v)):
            return None
        vals.append(int(v))
    x, y, w, h = bbox
    if w <= 0 or h <= 0:
        return None
    # Centre of the measured box, floored to a pixel: int()
    # truncation toward zero shifted fractional/negative
    # geometry onto a neighbouring element.
    cx = math.floor(float(x) + float(w) / 2)
    cy = math.floor(float(y) + float(h) / 2)
    if abs(cx) > 100_000 or abs(cy) > 100_000:
        return None
    return (cx, cy)


def valid_scroll(direction, amount):
    if not isinstance(direction, str) \
            or direction.strip().lower() not in DIRECTIONS:
        return None
    if isinstance(amount, bool) or not isinstance(amount, int) \
            or not (1 <= amount <= 10_000):
        return None
    return direction.strip().lower(), amount


def valid_key(key):
    return key.strip() if isinstance(key, str) \
        and 0 < len(key.strip()) <= 100 \
        and not any(ord(c) < 0x20 or ord(c) == 0x7f
                    or 0xD800 <= ord(c) <= 0xDFFF for c in key) \
        else None


def valid_keys(keys):
    if not isinstance(keys, (list, tuple)) or not (1 <= len(keys) <= 10):
        return None
    out = [valid_key(k) for k in keys]
    return out if all(out) else None


def valid_text(text, limit=100_000):
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit <= 0:
        return False
    return isinstance(text, str) and 0 < len(text) <= limit \
        and not any(0xD800 <= ord(c) <= 0xDFFF for c in text)


def valid_typed_text(text, *, ascii_only=False):
    """Text safe for keystroke injection: no newline/tab/control
    (Enter submits, Tab moves focus) and, for pyautogui.write
    lanes, no non-ASCII it would silently mangle/drop."""
    return valid_text(text) and not any(
        ord(c) < 0x20 or ord(c) == 0x7f
        or (ascii_only and ord(c) > 127) for c in text)


def valid_index(index, count):
    """Exact non-negative index into ``count`` matches, else None.
    A mutated negative index must never select the last match."""
    if isinstance(index, bool) or not isinstance(index, int) \
            or not 0 <= index <= 10000 or index >= count:
        return None
    return index


def bounded_items(value, cap=5000):
    """A real list/tuple within ``cap``; corrupt containers
    (str/dict/generator) are unknown, never iterated whole.

    Over-cap inventory is truncated, hence unknown: returning
    the first ``cap`` as if complete could present a match as
    unique while its duplicate sits past the cap (ambiguous
    click/focus), or absence as proven.  Refuse the inventory
    instead -- callers cascade/refuse pre-dispatch."""
    if not isinstance(value, (list, tuple)):
        return []
    if isinstance(cap, bool) or not isinstance(cap, int) \
            or cap <= 0 or len(value) > cap:
        return []
    return list(value)


def inventory_truncated(value, cap=5000):
    """True when a real inventory exceeds ``cap`` (named
    truncation for focus lanes, vs fabricated absence)."""
    return isinstance(value, (list, tuple)) \
        and isinstance(cap, int) and not isinstance(cap, bool) \
        and len(value) > cap


def valid_coordinates(coords):
    if not isinstance(coords, (tuple, list)) or len(coords) != 2:
        return None
    out = []
    for v in coords:
        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                or abs(v) > 100_000 or (isinstance(v, float)
                                        and (not math.isfinite(v)
                                             or v != int(v))):
            return None
        out.append(int(v))
    return tuple(out)


def target_text(target, field):
    v = getattr(target, field, "")
    return v if isinstance(v, str) and len(v) <= 2000 else ""


def invalid(action, target, what):
    return ActionResult.failed(
        action=action, target=target,
        error=f"invalid {what}: refusing to dispatch",
        error_category="invalid_input",
        repair_hints=["re_observe", "re_resolve_target"])


def geometry_invalid(action, target):
    """Pre-dispatch geometry failure: nothing was sent, so
    no landed/do-not-retry metadata -- the cascade may try
    the next adapter.  Category stays adapter_failed."""
    return ActionResult.failed(
        action=action, target=target,
        error="element geometry unknown: refusing to dispatch",
        error_category="adapter_failed",
        repair_hints=["re_observe", "re_resolve_target"])


def dispatched(action, target):
    """Input sent, effect unmeasured: success, never verified."""
    return ActionResult.success(
        action=action, target=target,
        message=f"{action} dispatched (effect not measured)",
        evidence=ActionEvidence(),
        metadata={"landed": True, "do_not_retry": True,
                  "unknown_notes": ["effect not measured"]})


def landed_unknown(action, target, exc):
    return ActionResult.failed(
        action=action, target=target,
        error=f"outcome unknown: {exc_note(exc)}",
        error_category="adapter_failed",
        repair_hints=["re_observe", "re_resolve_target"],
        metadata={"landed_unknown": True, "do_not_retry": True})


def safe_text(element) -> str:
    """Element label for results; a corrupt/None element must
    not crash the failure path that reports it, and a
    password field's text is never a label."""
    if getattr(element, "is_password", False) is not False:
        return ""
    t = getattr(element, "text", "")
    return t[:500] if isinstance(t, str) else ""
