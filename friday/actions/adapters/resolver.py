"""AdapterResolver — Selects the best adapter for a target at runtime.

The resolver evaluates registered adapters in priority order (highest first)
and returns the first adapter that can handle the target AND successfully
resolves the element. On re-routing after failure, callers pass an `exclude`
list to skip previously-failed adapters.

Resolution order (Resolution_Preference) — this IS the M23 Motor Preference
order "least-invasive reliable interaction first" (Keyboard → Accessibility →
Mouse → Pixel): keyboard primitives (type/press/hotkey) are available on every
adapter and are chosen for text/shortcut actions; for element actuation the
priority tiers rank Accessibility above raw Mouse above Pixel:
  1. BrowserAdapter         (priority 100)  # DOM (CDP plugin only, when enabled)
  2. DesktopAdapter         (priority 80)   # Accessibility / UI Automation
  3. DesktopActionsAdapter  (priority 60)   # Mouse / OS-level coordinates
  4. VisionAdapter          (priority 30)   # Pixel / OCR fallback (last resort)
"""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

from friday.actions.adapters.base import AdapterProtocol
from friday.actions.result import canonical_key
from friday.actions.target import Target
from friday.perception.priority import ResolvedElement
from friday.perception.world_state import WorldState


class AdapterResolver:
    """Selects the best adapter for a target based on WorldState and priority.

    Resolution order (Resolution_Preference):
      1. BrowserAdapter   (priority 100)
      2. DesktopAdapter   (priority 80)
      3. DesktopActionsAdapter (priority 60)
      4. VisionAdapter    (priority 30)

    On failure, the resolver can be asked to re-resolve excluding
    previously failed adapters.
    """

    def __init__(self, adapters: List[AdapterProtocol]) -> None:
        """Initialize with a list of adapters, sorted by priority descending.

        Args:
            adapters: List of adapters implementing AdapterProtocol.
                      Will be sorted internally by priority (highest first).
        """
        def _prio(a):
            v = getattr(a, "priority", None)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return float("-inf")
            if isinstance(v, float) and not math.isfinite(v):
                return float("-inf")
            # Huge ints clamp instead of overflowing float().
            return max(-1e18, min(float(v), 1e18)) \
                if abs(v) <= 10 ** 18 else (
                    1e18 if v > 0 else -1e18)
        items = list(adapters) if isinstance(
            adapters, (list, tuple)) else []
        # Sort before capping: truncating input order first could
        # silently drop the highest-priority adapter.
        self._adapters = sorted(
            items, key=_prio, reverse=True)[:32]

    def resolve(
        self,
        target: Target,
        world_state: WorldState,
        exclude: Optional[List[str]] = None,
    ) -> Optional[Tuple[AdapterProtocol, ResolvedElement]]:
        """Find the best adapter + resolved element for the target.

        Iterates adapters in priority order. For each eligible adapter
        (not in the exclude set), checks if it can handle the target
        and attempts to resolve the element. Returns the first successful
        (adapter, resolved_element) pair.

        Args:
            target: What to act on (semantic description).
            world_state: Current perception snapshot.
            exclude: Adapter names to skip (for re-routing after failure).

        Returns:
            Tuple of (adapter, resolved_element) if an adapter can handle
            and resolve the target, or None if no adapter succeeds.
        """
        if isinstance(exclude, str):
            excluded = {canonical_key(exclude).replace("_", "")}
        elif isinstance(exclude, (list, tuple, set, frozenset)):
            entries = list(exclude)
            if len(entries) > 1024 or not all(
                    isinstance(e, str) for e in entries):
                # Cannot honour every exclusion within bound:
                # refuse rather than re-route to a failed adapter.
                return None
            # Spelling is not a loophole: "Desktop" /
            # "desktop-actions" / "desktopActions" / a
            # zero-width respelling all exclude the adapter
            # that already failed.
            excluded = {canonical_key(e).replace("_", "")
                        for e in entries}
        elif exclude is None:
            excluded = set()
        else:
            # Corrupt exclude (dict/generator/scalar): ignoring it
            # could re-route to an adapter that already failed.
            return None
        for adapter in self._adapters:
            name = getattr(adapter, "name", None)
            if not isinstance(name, str) \
                    or canonical_key(name).replace("_", "") \
                    in excluded:
                continue
            try:
                if adapter.can_handle(target, world_state) is not True:
                    continue
                element = adapter.resolve_element(target, world_state)
            except Exception:
                continue  # one corrupt adapter must not kill cascade
            if element is not None:
                return (adapter, element)
        return None
