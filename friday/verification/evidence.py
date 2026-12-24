"""Evidence collection — builds ActionEvidence from WorldState diffs.

Compares before/after WorldState snapshots to determine what changed
and whether the change matches what was expected for a given action.
"""

from __future__ import annotations

from itertools import islice
from typing import Optional

from friday.actions.result import ActionEvidence
from friday.perception.world_state import WorldState


def collect_evidence(before: WorldState, after: WorldState) -> ActionEvidence:
    """Build ActionEvidence by comparing two WorldState snapshots.

    Args:
        before: WorldState captured before the action
        after: WorldState captured after the action

    Returns:
        ActionEvidence with all detected changes
    """
    if not isinstance(before, WorldState) or not isinstance(
            after, WorldState):
        # Unknown snapshots prove no change.
        return ActionEvidence(raw={"unknown_snapshot": True})
    diff = after.diff_from(before)
    if not isinstance(diff, dict):
        diff = {}

    # Detect text that appeared
    text_appeared = _find_new_text(before, after)
    text_disappeared = _find_removed_text(before, after)

    # Detect new elements
    element_appeared = _find_new_element(before, after)

    return ActionEvidence(
        before_hash=before.state_hash[:128] if isinstance(before.state_hash, str) else "",
        after_hash=after.state_hash[:128] if isinstance(after.state_hash, str) else "",
        state_changed=diff.get("hash_changed") is True,
        window_changed=diff.get("window_changed") is True,
        url_changed=diff.get("url_changed") is True,
        focus_changed=diff.get("focus_changed") is True,
        text_appeared=text_appeared,
        text_disappeared=text_disappeared,
        element_appeared=element_appeared,
        screenshot_changed=diff.get("screenshot_changed") is True,
        raw={
            "before_window": _bounded(
                before.active_window.title
                if before.active_window else None),
            "after_window": _bounded(
                after.active_window.title
                if after.active_window else None),
            "before_url": _bounded_url(before.browser_url),
            "after_url": _bounded_url(after.browser_url),
            "before_elements": len(_bounded_items(before.ui_elements, 10000)),
            "after_elements": len(_bounded_items(after.ui_elements, 10000)),
            # Text/element evidence extraction caps at 5000, so
            # anything beyond that is truncated evidence.
            "before_elements_truncated": _is_truncated(
                before.ui_elements, 5000),
            "after_elements_truncated": _is_truncated(
                after.ui_elements, 5000),
        },
    )


def _bounded_items(value, limit):
    if isinstance(value, (list, tuple)):
        return list(value)[:limit]
    if value is None or isinstance(value, (str, bytes, dict)):
        return []
    try:
        return list(islice(iter(value), limit))
    except TypeError:
        return []


def _is_truncated(value, limit):
    if isinstance(value, (list, tuple)):
        return len(value) > limit
    return False


def _bounded(value):
    if not isinstance(value, str):
        return None
    try:
        from friday.secrets_text import redact
        return redact(value)[:200]
    except Exception:  # noqa: BLE001
        return "[withheld]"


def _bounded_url(value):
    if not isinstance(value, str):
        return None
    stripped = value.split("?")[0].split("#")[0][:500]
    try:
        from friday.secrets_text import redact
        return redact(stripped)[:500]
    except Exception:
        return "[withheld]"


def _find_new_text(before: WorldState, after: WorldState) -> Optional[str]:
    """Find significant text that appeared in the after state."""
    before_text = set(_extract_text_fragments(before))
    after_text = set(_extract_text_fragments(after))

    new_texts = after_text - before_text
    if not new_texts:
        return None

    # Return the longest new text fragment (most informative)
    return max(new_texts, key=len)


def _find_removed_text(before: WorldState, after: WorldState) -> Optional[str]:
    """Find significant text that disappeared from the before state."""
    before_text = set(_extract_text_fragments(before))
    after_text = set(_extract_text_fragments(after))

    removed_texts = before_text - after_text
    if not removed_texts:
        return None

    return max(removed_texts, key=len)


def _find_new_element(before: WorldState, after: WorldState) -> Optional[str]:
    """Find a UI element that appeared after the action."""
    before_elements = {e.text.lower()[:200]
                       for e in _bounded_items(before.ui_elements, 5000)
                       if isinstance(getattr(e, "text", None), str) and e.text}
    after_elements = {e.text.lower()[:200]
                      for e in _bounded_items(after.ui_elements, 5000)
                      if isinstance(getattr(e, "text", None), str) and e.text}

    new_elements = after_elements - before_elements
    if new_elements:
        return _bounded(max(new_elements, key=len))

    # Check browser elements too
    before_browser = {e.text.lower()[:200]
                      for e in _bounded_items(before.browser_elements, 5000)
                      if isinstance(getattr(e, "text", None), str) and e.text}
    after_browser = {e.text.lower()[:200]
                     for e in _bounded_items(after.browser_elements, 5000)
                     if isinstance(getattr(e, "text", None), str) and e.text}

    new_browser = after_browser - before_browser
    if new_browser:
        return _bounded(max(new_browser, key=len))

    return None


def _extract_text_fragments(state: WorldState) -> list:
    """Extract all meaningful text fragments from a WorldState."""
    fragments = []

    for elem in _bounded_items(state.ui_elements, 5000):
        if isinstance(getattr(elem, "text", None), str) and \
                len(elem.text.strip()) > 2:
            fragments.append(_bounded(elem.text.strip()) or "")

    for region in _bounded_items(state.ocr_regions, 5000):
        if isinstance(getattr(region, "text", None), str) and \
                len(region.text.strip()) > 2:
            fragments.append(_bounded(region.text.strip()) or "")

    for elem in _bounded_items(state.browser_elements, 5000):
        if isinstance(getattr(elem, "text", None), str) and \
                len(elem.text.strip()) > 2:
            fragments.append(_bounded(elem.text.strip()) or "")

    return [f for f in fragments if f]
