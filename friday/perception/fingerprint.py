"""Environment fingerprinting (M15 — Environment Intelligence).

A pure, deterministic library that derives a stable *fingerprint* of the current
environment from generic ``WorldState`` signals. It exists so FRIDAY can tell when an
environment's identity, version, or interactive layout has changed and therefore needs
re-exploration rather than silently reusing stale affordances (FAS §A2.2).

Design tenets (see design.md, components C1–C4):

* **Pure / total / deterministic.** Every public function is a pure function of its
  inputs. Identical inputs always produce an identical digest; any incorporated signal
  changing produces a different digest. Nothing here performs I/O or touches a kernel.
* **Sparse-safe.** A missing sensor simply omits its signal (empty string). Partial,
  ``None``-ish, or malformed inputs never raise — every attribute access is guarded.
* **Axiom 15 (no special-casing).** Fingerprints are built ONLY from generic
  structural/version signals. We never branch on a specific application, site, or window
  *title*. Window titles are volatile/site-specific identity and are deliberately excluded
  from fingerprint identity.

The concrete generic signals used:

* ``platform``           — supplied override, else ``sys.platform``.
* ``window_kind``        — ``WindowInfo.class_name`` (window class) combined with
  ``WindowInfo.process_name`` (process kind). Both are generic, opaque structural
  descriptors; the window TITLE text is never used.
* ``a11y_signature``     — sha256 over the sorted multiset of ``UIElement.control_type``
  values (accessibility roles/kinds). Structure only — never element text/values/coords.
* ``visual_hash``        — the existing ``WorldState.screenshot_hash`` (may be "").
* ``capability_version`` / ``layout_version`` — supplied version strings (default "").
"""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

__all__ = [
    "EnvironmentFingerprint",
    "compute_fingerprint",
    "compute_ui_fingerprint",

]

# --------------------------------------------------------------------------------------
# Policy constants
# --------------------------------------------------------------------------------------

# Confidence floor for a fully-diverged environment (version_confidence_factor).
_CONFIDENCE_FLOOR: float = 0.5

# Neutral penalty applied when a capability has no recorded validated fingerprint.
# Documented policy: an un-validated capability is neither fully trusted (1.0) nor
# treated as fully stale (floor); it sits in between so it is used cautiously.
_NEUTRAL_PENALTY: float = 0.75

# Generic, application-agnostic set of interactive/actionable control-type kinds.
# Selection is by GENERIC role/kind only — never by application, site, or window title
# (Axiom 15). Values are compared case-insensitively.
_INTERACTIVE_KINDS: frozenset[str] = frozenset(
    {
        "button",
        "splitbutton",
        "togglebutton",
        "radiobutton",
        "checkbox",
        "edit",
        "textbox",
        "input",
        "textarea",
        "combobox",
        "listitem",
        "menuitem",
        "menu",
        "hyperlink",
        "link",
        "tab",
        "tabitem",
        "slider",
        "spinner",
        "scrollbar",
        "treeitem",
        "cell",
        "dataitem",
        "switch",
    }
)

# Stable ordering of the component keys that feed the digest.
_COMPONENT_KEYS: tuple[str, ...] = (
    "platform",
    "window_kind",
    "a11y_signature",
    "visual_hash",
    "capability_version",
    "layout_version",
)


def _coerce_str(value: Any) -> str:
    """Coerce any value to a string defensively; ``None``/failure -> ""."""
    if value is None:
        return ""
    try:
        return str(value)
    except Exception:  # pragma: no cover - str() on exotic objects; stay total.
        # Deliberate: coercion must be total. A value whose __str__ raises yields the
        # empty (missing) signal rather than propagating into a pure function.
        return ""


def _sha256_hex(text: str) -> str:
    """sha256 hex digest of a UTF-8 string."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _safe_get(obj: Any, name: str) -> Any:
    """getattr that stays total even for raising properties."""
    try:
        return getattr(obj, name, None)
    except Exception:
        return None


def _get_state(obj: Any, name: str):
    """(value, error_type): a raising property is UNKNOWN,
    distinguishable from a genuinely missing/empty signal."""
    try:
        return getattr(obj, name, None), None
    except Exception as exc:
        return None, type(exc).__name__


def _unknown(error_type: str) -> str:
    return f"unknown:{error_type}"


def _canonical(parts) -> str:
    """Length-prefixed join: separator characters inside a
    value can never forge a different tuple's serialization
    (the old "|"/"=" join let platform="x|window_kind=y"
    collide with a genuinely different environment)."""
    return "|".join(f"{len(part)}:{part}" for part in parts)


# Bound the element scan: a pathological/hostile element list
# must not make a pure fingerprint call unbounded work.
_MAX_ELEMENTS = 10000


# --------------------------------------------------------------------------------------
# C1 — EnvironmentFingerprint
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EnvironmentFingerprint:
    """A stable, JSON-projectable digest of an environment's identity/layout.

    Fields
    ------
    digest:
        Hex sha256 over the canonical serialization of ``components``. This is the
        environment identity used for equality/change-detection.
    components:
        The generic signals that fed the digest (platform, window_kind, a11y_signature,
        visual_hash, capability_version, layout_version). Kept for events/logging and for
        computing how many signals diverge between two fingerprints.
    ui_fingerprint:
        Hex digest of the interactive-surface structure (see ``compute_ui_fingerprint``).

    Equality is effectively by ``digest``: identical inputs produce identical fields, and
    since ``digest`` is derived deterministically from ``components``, dataclass equality
    over all fields coincides with digest equality for fingerprints of the same shape.
    """

    digest: str
    components: Dict[str, str]
    ui_fingerprint: str

    def to_dict(self) -> Dict[str, Any]:
        """Return a plain JSON-safe dict (Requirement 1.4)."""
        try:
            items = list(dict(self.components or {}).items())
            from friday.browser_unknown import _bounded_note
            components = {}
            truncated = len(items) > 32
            for k, v in items[:32]:
                name = _bounded_note(_coerce_str(k), 128)
                if name in components:
                    truncated = True
                    continue
                components[name] = _bounded_note(
                    _coerce_str(v), 1024)
            def _bind(value):
                text = _coerce_str(value)
                if len(text) <= 128:
                    return text
                return "sha256:" + _sha256_hex(text)
            out = {
                "digest": _bind(self.digest),
                "components": components,
                "ui_fingerprint": _bind(self.ui_fingerprint),
            }
            if truncated:
                out["truncated"] = True
                out["components_error"] = "components truncated"
            return out
        except Exception as exc:  # noqa: BLE001
            return {
                "digest": "",
                "components": {},
                "components_error": type(exc).__name__,
                "ui_fingerprint": "",
            }


# --------------------------------------------------------------------------------------
# C3 — compute_ui_fingerprint
# --------------------------------------------------------------------------------------


def _element_kind_state(element: Any):
    kind, err = _get_state(element, "control_type")
    if err:
        return "", err
    if kind is None and isinstance(element, dict):
        kind = element.get("control_type")
    try:
        from friday.perception.types import _canonical_kind
        return _canonical_kind(_coerce_str(kind)), None
    except Exception as exc:  # pragma: no cover
        return "", type(exc).__name__


def _element_kind(element: Any) -> str:
    """Extract a generic role/kind from a UI element, defensively.

    Uses ``control_type`` (the generic accessibility role/kind). Never uses element text,
    values, or coordinates. Returns "" if unavailable.
    """
    kind = _safe_get(element, "control_type")
    if kind is None and isinstance(element, dict):
        kind = element.get("control_type")
    from friday.perception.types import _canonical_kind
    return _canonical_kind(_coerce_str(kind))


def _element_enabled_state(element: Any):
    """(enabled, error_type); raising enabled is unknown,
    not proof the element is interactive."""
    enabled, err = _get_state(element, "enabled")
    if err:
        return False, err
    if enabled is None and isinstance(element, dict):
        enabled = element.get("enabled")
    if enabled is None:
        return True, None
    # Only a real True (or explicit "true") is interactive;
    # "garbage"/1 is unknown, never proof of enabled.
    if enabled is True:
        return True, None
    if isinstance(enabled, str) and enabled.strip().lower() == "true":
        return True, None
    if isinstance(enabled, (str, bool)) or enabled is None:
        return False, None
    # Non-bool object: unknown, not a disabled element that
    # fingerprints as an empty surface.
    return False, "TypeError"


def _element_enabled(element: Any) -> bool:
    """Whether an element is enabled, defaulting to True when unknown (total)."""
    enabled = _safe_get(element, "enabled")
    if enabled is None and isinstance(element, dict):
        enabled = element.get("enabled")
    if enabled is None:
        return True
    if enabled is True:
        return True
    return isinstance(enabled, str) and \
        enabled.strip().lower() == "true"


def _iter_ui_elements_state(world_state: Any):
    """(elements, error_type). A raising ui_elements property
    or a mid-iteration failure is UNKNOWN/partial, never the
    same fingerprint as a genuinely empty surface."""
    elements, err = _get_state(world_state, "ui_elements")
    if err:
        return [], err
    if elements is None and isinstance(world_state, dict):
        elements = world_state.get("ui_elements")
    if not elements:
        return [], None
    if isinstance(elements, (str, bytes)):
        return [], "TypeError"
    out = []
    try:
        for element in elements:
            out.append(element)
            if len(out) > _MAX_ELEMENTS:
                # Truncation is unknown-beyond-cap, not identity
                # with the capped prefix.
                return out[:_MAX_ELEMENTS], "Truncated"
            if len(out) >= _MAX_ELEMENTS:
                continue
    except Exception as exc:
        return out, type(exc).__name__
    return out, None


def _iter_ui_elements(world_state: Any) -> List[Any]:
    """Return the ui_elements list from a WorldState defensively (never raises)."""
    return _iter_ui_elements_state(world_state)[0]


def compute_ui_fingerprint(world_state: Any,
                           _elements: Any = None) -> str:
    """Digest the interactive-surface structure of a ``WorldState`` (Requirement 2).

    Computes a sha256 over the sorted multiset of *interactive* World-Object roles/kinds
    together with a stable per-role count (the "shape"), independent of any volatile
    element text/values/coordinates. Interactive elements are selected generically via
    ``_INTERACTIVE_KINDS`` (editable/actionable roles) — never by application or site.

    Sparse/empty input yields a stable empty string. Never raises.
    """
    counts: Dict[str, int] = {}
    if _elements is None:
        elements, iter_err = _iter_ui_elements_state(world_state)
    elif isinstance(_elements, tuple):
        elements, iter_err = _elements
    else:
        elements, iter_err = _elements, None
    unknown = [iter_err] if iter_err else []
    for element in elements:
        kind, kind_err = _element_kind_state(element)
        if kind_err:
            unknown.append(kind_err)
            continue
        if not kind or kind not in _INTERACTIVE_KINDS:
            continue
        enabled, en_err = _element_enabled_state(element)
        if en_err:
            unknown.append(en_err)
            continue
        if not enabled:
            continue
        counts[kind] = counts.get(kind, 0) + 1

    if not counts and not unknown:
        # Stable empty fingerprint for a sparse/empty interactive surface.
        return ""
    if unknown:
        counts["__unknown__"] = len(unknown)

    # Canonical, order-stable serialization: sorted "role:count" pairs.
    canonical = _canonical(
        [f"{role}:{counts[role]}" for role in sorted(counts)])
    return _sha256_hex(canonical)


# --------------------------------------------------------------------------------------
# C2 — compute_fingerprint
# --------------------------------------------------------------------------------------


def _window_kind(world_state: Any) -> str:
    """Derive a GENERIC window descriptor from the active window (Axiom 15).

    Uses ``WindowInfo.class_name`` (the window class) combined with
    ``WindowInfo.process_name`` (the process kind). Both are generic, opaque structural
    signals. The window TITLE text is deliberately NOT used: titles are volatile and
    site-/document-specific identity, which Axiom 15 forbids as fingerprint identity.

    Returns "" when no window info is available.
    """
    window, win_err = _get_state(world_state, "active_window")
    if win_err:
        return _unknown(win_err)
    if window is None and isinstance(world_state, dict):
        window = world_state.get("active_window")
    if window is None:
        return ""

    class_name, class_err = _get_state(window, "class_name")
    process_name, proc_err = _get_state(window, "process_name")
    if class_err or proc_err:
        # Raising descriptor is UNKNOWN, not an empty window
        # that could fingerprint-match a genuinely bare one.
        return _unknown(class_err or proc_err)
    if isinstance(window, dict):
        class_name = class_name if class_name is not None else window.get("class_name")
        process_name = (
            process_name if process_name is not None else window.get("process_name")
        )

    def _part(value):
        raw = _coerce_str(value).strip()
        try:
            from friday.perception.types import _redact_label
            clean = _redact_label(raw, 512)
        except Exception:
            clean = "[withheld]"
        if clean != raw:
            clean = clean[:200] + " sha256:" + _sha256_hex(raw)
        return clean
    class_part = _part(class_name)
    process_part = _part(process_name)

    if not class_part and not process_part:
        return ""
    # Canonical join of the two generic descriptors (order-stable).
    # Human-readable component; ambiguity here is
    # neutralised by the length-prefixed digest
    # canonicalisation in compute_fingerprint.
    def _esc(part):
        return part.replace("\\", "\\\\").replace("|", "\\|")
    return f"{_esc(class_part)}|{_esc(process_part)}"


def _a11y_signature(world_state: Any, _elements: Any = None) -> str:
    """sha256 over the sorted multiset of accessibility roles/kinds (Requirement 1.1).

    Uses ``UIElement.control_type`` only (structure), never element text/values/coords.
    Empty/sparse -> "". Never raises.
    """
    kinds: List[str] = []
    if _elements is None:
        elements, iter_err = _iter_ui_elements_state(world_state)
    elif isinstance(_elements, tuple):
        elements, iter_err = _elements
    else:
        elements, iter_err = _elements, None
    if iter_err:
        kinds.append(_unknown(iter_err))
    for element in elements:
        kind, kind_err = _element_kind_state(element)
        if kind_err:
            kinds.append(_unknown(kind_err))
        elif kind:
            kinds.append(kind)
    if not kinds:
        return ""
    # Sorting the full list preserves the multiset (per-kind counts).
    return _sha256_hex(_canonical(sorted(kinds)))


def _visual_hash(world_state: Any) -> str:
    """The existing screenshot hash, coerced defensively; missing -> ""."""
    value, err = _get_state(world_state, "screenshot_hash")
    if err:
        return _unknown(err)
    if value is None and isinstance(world_state, dict):
        value = world_state.get("screenshot_hash")
    from friday.perception.types import _bind_hash
    return _bind_hash(_coerce_str(value))


def compute_fingerprint(
    world_state: Any,
    *,
    platform: Optional[str] = None,
    capability_version: str = "",
    layout_version: str = "",
) -> EnvironmentFingerprint:
    """Compute a deterministic ``EnvironmentFingerprint`` from a ``WorldState``.

    Pure / total / deterministic (Requirements 1.1–1.4). Builds the generic component
    signals defensively (a missing signal becomes ""), computes a canonical sha256
    ``digest`` over them, and attaches the interactive ``ui_fingerprint``.

    Parameters
    ----------
    world_state:
        The perception snapshot. May be sparse/partial/None — never raises.
    platform:
        Optional platform override; falls back to ``sys.platform``.
    capability_version, layout_version:
        Optional version strings incorporated into identity (default "").
    """
    # Materialise once: a one-shot iterable must feed both
    # signatures the same elements.
    elements = _iter_ui_elements_state(world_state)
    def _component(value):
        # Corrupt non-string version/platform is unknown,
        # never its repr (secret-bearing) or empty identity.
        # A credential-shaped string component is withheld
        # and digest-bound so identity stays distinct.
        if not isinstance(value, str):
            return f"unknown:{type(value).__name__}"
        try:
            from friday.perception.types import _redact_label
            clean = _redact_label(value, 1024)
        except Exception:
            clean = "[withheld]"
        if clean != value:
            clean = clean[:200] + " sha256:" + _sha256_hex(value)
        return clean
    components: Dict[str, str] = {
        "platform": _component(platform) if platform is not None else _coerce_str(sys.platform),
        "window_kind": _window_kind(world_state),
        "a11y_signature": _a11y_signature(world_state, elements),
        "visual_hash": _visual_hash(world_state),
        "capability_version": _component(capability_version),
        "layout_version": _component(layout_version),
    }

    # Canonical, order-stable serialization: fixed key order.
    # Over-long components are digest-bound, never truncated:
    # truncation made distinct versions fingerprint-identical.
    components = {
        k: (v if len(v) <= 1024 else
            "sha256:" + _sha256_hex(v))
        for k, v in components.items()}
    ui_fingerprint = compute_ui_fingerprint(world_state, elements)
    # The interactive surface is part of identity: an
    # enabled/disabled change with the same a11y multiset
    # must change the digest, not read as unchanged.
    canonical = _canonical(
        [f"{key}={components[key]}" for key in _COMPONENT_KEYS]
        + [f"ui_fingerprint={ui_fingerprint}"])
    digest = _sha256_hex(canonical)

    return EnvironmentFingerprint(
        digest=digest,
        components=components,
        ui_fingerprint=ui_fingerprint,
    )


# --------------------------------------------------------------------------------------
# C4 — version_confidence_factor
# --------------------------------------------------------------------------------------


def _fingerprint_components(fingerprint: Any) -> Dict[str, str]:
    """Extract a components dict from a fingerprint defensively (never raises)."""
    components, comp_err = _get_state(fingerprint, "components")
    if comp_err:
        return {"__components_unknown__": comp_err}
    if components is None and isinstance(fingerprint, dict):
        components = fingerprint.get("components")
    if not components:
        return {}
    try:
        return {
            _coerce_str(k): _coerce_str(v) for k, v in dict(components).items()
        }
    except Exception as exc:
        # Malformed components are unknown, not an empty
        # component set that could compare as no divergence.
        return {"__components_unknown__": type(exc).__name__}


def _fingerprint_digest(fingerprint: Any) -> str:
    """Extract a digest from a fingerprint defensively (never raises)."""
    digest, digest_err = _get_state(fingerprint, "digest")
    if digest_err:
        return _unknown(digest_err)
    if digest is None and isinstance(fingerprint, dict):
        digest = fingerprint.get("digest")
    return _coerce_str(digest)


