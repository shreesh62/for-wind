"""Universal perception — fuse the active window into one WorldState.

M23 (Browser as a Generic Desktop Environment): the primary execution path must
perceive ANY application — a browser included — through the same desktop
perception stack, never a browser-specific path. This module builds a single
fused ``WorldState`` for the active window from the ranked perception sources:

    Accessibility / UI Automation  (highest trust — semantic)
        -> OCR                     (text from pixels)
        -> raw pixels / screenshot (change detection + vision substrate)

Computer Vision is applied LAZILY at target-resolution time (VisionAdapter /
VisionPerception.locate_element), not eagerly here, because it is a per-query
cost, not a full-window enumeration. The ranking itself lives in
``perception/priority.py::SourcePriority`` (UIA > OCR > VISION > PIXEL); this
module only feeds the sources into the existing ``WorldStateBuilder``.

The builder performs NO application-, browser-, or window-title-specific
branching (Axiom 15): it fuses whatever the injected sensors report for the
active window, whatever that window happens to be.
"""

from __future__ import annotations

import logging
from typing import Any, List, Optional

from friday.perception.world_state import WorldState, WorldStateBuilder
from friday.exc_note import exc_note

log = logging.getLogger("jarvis.perception.active_window")

# Typed diagnostics for the most recent default-sensor
# construction failures.  A sensor that failed to build is
# "unknown", never the same fact as a sensor that built and
# honestly reported an empty window; populate_active_window
# also copies these onto the builder (``sensor_errors``).
LAST_SENSOR_ERRORS: List[str] = []


def _exc_note(exc: BaseException) -> str:
    """Typed diagnostic; empty str(exc) must not erase the type."""
    return exc_note(exc)


def _default_sensor(name: str, factory) -> Optional[Any]:
    try:
        return factory()
    except Exception as exc:  # noqa: BLE001 — never crash observe
        note = f"{name} sensor unavailable: {_exc_note(exc)}"
        LAST_SENSOR_ERRORS.append(note)
        del LAST_SENSOR_ERRORS[:-20]
        log.warning("%s", note)
        return None


def _default_desktop() -> Optional[Any]:
    """Best-effort DesktopPerception (UIA). Returns None if unavailable.

    Without an awareness state cache, ``get_ui_elements`` returns []; the caller
    (executor) injects a state-cache-backed instance to get the real UIA tree.
    Construction failure is recorded in ``LAST_SENSOR_ERRORS``.
    """
    def _make():
        from friday.perception.desktop import DesktopPerception
        return DesktopPerception()
    return _default_sensor("desktop/UIA", _make)


def _default_ocr() -> Optional[Any]:
    def _make():
        from friday.perception.ocr import OCREngine
        return OCREngine()
    return _default_sensor("OCR", _make)


def _default_screen() -> Optional[Any]:
    def _make():
        from friday.perception.screen import ScreenCapture
        return ScreenCapture()
    return _default_sensor("screen capture", _make)


def populate_active_window(
    builder: WorldStateBuilder,
    *,
    desktop: Optional[Any] = None,
    ocr: Optional[Any] = None,
    screen: Optional[Any] = None,
    vision: Optional[Any] = None,
    want_vision: bool = False,
    region: Optional[tuple] = None,
) -> WorldStateBuilder:
    """Feed the active window's fused desktop perception into ``builder``.

    Mutates and returns ``builder`` after adding UI Automation elements, the
    active window, focus, cursor, a screenshot hash, and OCR regions. Callers
    that also have a browser DOM source (the optional CDP plugin) can call
    ``builder.set_browser_state(...)`` before ``build()`` to fuse it as an
    additional ranked source. Never raises; a missing/failing sensor is skipped.

    ``region`` (x, y, w, h), when given, scopes screenshot + OCR to just the
    active window's rectangle so perception reads the target application and not
    the whole desktop (other windows/terminals). OCR coordinates are offset back
    into full-screen space so downstream clicks land correctly.
    """
    # Diagnostics ride on the builder so a sparse snapshot can
    # be told apart from a failed sensor: empty elements after
    # a UIA exception is "unknown", not "window is empty", and
    # no OCR regions after an OCR exception is not "no text".
    _prior = getattr(builder, "sensor_errors", [])
    errors: List[str] = []
    if isinstance(_prior, (list, tuple)):
        # Prior diagnostics are untrusted text too: redact
        # and bound before they ride into the snapshot.
        try:
            from friday.browser_unknown import _bounded_note
            errors = [_bounded_note(e, 300)
                      for e in list(_prior)[:32]
                      if isinstance(e, str) and e.strip()]
        except Exception:
            errors = ["prior sensor errors withheld"]
    builder.sensor_errors = errors  # type: ignore[attr-defined]

    def _add_error(text: str) -> None:
        if text not in errors and len(errors) < 32:
            errors.append(text)

    def _sensor_note(sensor, label: str) -> None:
        """A sensor's own partial/unknown note must reach the
        snapshot diagnostics: empty output beside it is
        unknown, never verified-empty."""
        try:
            note = getattr(sensor, "last_error", "")
        except Exception as exc:  # noqa: BLE001
            note = f"last_error unreadable: {_exc_note(exc)}"
        if isinstance(note, str) and note.strip():
            # Sensor notes embed URLs/paths: redact, never
            # truncate a credential into the snapshot.
            try:
                from friday.browser_unknown import _bounded_note
                clean = _bounded_note(note, 300)
            except Exception:
                clean = "note withheld"
            _add_error(f"{label}: {clean}")
        elif note not in (None, ""):
            _add_error(f"{label}: last_error corrupt")

    def _note(label: str, exc: BaseException) -> None:
        note = f"{label} failed: {_exc_note(exc)}"
        if len(errors) < 32:
            errors.append(note)
        log.warning("active-window perception %s", note)

    _before_defaults = len(LAST_SENSOR_ERRORS)
    desktop = desktop if desktop is not None else _default_desktop()
    ocr = ocr if ocr is not None else _default_ocr()
    screen = screen if screen is not None else _default_screen()
    for _note_text in LAST_SENSOR_ERRORS[_before_defaults:]:
        _add_error(_note_text)
    if vision is not None and want_vision is not True:
        _add_error(
            "vision sensor provided but not run in active-window "
            "snapshot (lazy at resolution time)")
    if want_vision not in (True, False, None):
        _add_error("vision request flag corrupt; vision not run")
    if want_vision is True:
        # Named, not silently dropped: this snapshot contains
        # no vision verdict however the caller asked.
        _add_error(
            "vision requested but not run in active-window "
            "snapshot (lazy at resolution time)")

    if region is not None and not (
            isinstance(region, (tuple, list))
            and len(region) == 4 and all(
                isinstance(v, int) and not isinstance(v, bool)
                for v in region)
            and -100000 <= region[0] <= 100000
            and -100000 <= region[1] <= 100000
            and 1 <= region[2] <= 16384
            and 1 <= region[3] <= 16384):
        # Corrupt region geometry must not offset OCR into
        # fabricated coordinates or capture a different area.
        _add_error("capture region invalid: screenshot/OCR unknown")
        region = "invalid"  # type: ignore[assignment]

    # 1. Accessibility / UI Automation — the semantic, highest-trust source.
    if desktop is not None:
        try:
            window = desktop.get_active_window()
            if window is not None:
                from friday.perception.types import WindowInfo
                if isinstance(window, WindowInfo):
                    builder.set_window_info(window)
                else:
                    _add_error("active window unknown: "
                               f"{type(window).__name__}, not WindowInfo")
            else:
                _sensor_note(desktop, "active window")
        except Exception as exc:  # noqa: BLE001
            _note("active window read", exc)
        try:
            elements = desktop.get_ui_elements()
            if isinstance(elements, (str, bytes, dict)) or \
                    elements is None:
                _add_error("UI elements unknown: inventory is "
                           f"{type(elements).__name__}, not a list")
            elif elements:
                element_list = []
                for _elem in elements:
                    element_list.append(_elem)
                    if len(element_list) > 2000:
                        break
                if len(element_list) > 2000:
                    _add_error(
                        "UI elements truncated at 2000 of "
                        "more than 2000")
                builder.add_ui_elements(element_list[:2000])
            _sensor_note(desktop, "desktop/UIA")
        except Exception as exc:  # noqa: BLE001
            _note("UI element read", exc)
        try:
            cursor = desktop.get_cursor_position()
            if getattr(desktop, "cursor_known", True) is not True:
                # (0,0) is a real corner; unknown cursor must
                # not be recorded as a measured position.
                _add_error("cursor position unknown")
                _sensor_note(desktop, "cursor")
            elif isinstance(cursor, (list, tuple)) and \
                    len(cursor) == 2 and all(
                        isinstance(v, int)
                        and not isinstance(v, bool)
                        and -10 ** 7 <= v <= 10 ** 7
                        for v in cursor):
                builder.set_cursor_position(cursor[0], cursor[1])
            elif cursor is not None:
                _add_error("cursor position unknown: corrupt shape")
        except Exception as exc:  # noqa: BLE001
            _note("cursor position read", exc)
        try:
            focused = desktop.get_focused_element()
            if focused is not None:
                from friday.perception.types import UIElement
                if isinstance(focused, UIElement):
                    builder.set_focused_element(focused)
                else:
                    _add_error("focused element unknown: "
                               f"{type(focused).__name__}, not UIElement")
            else:
                _sensor_note(desktop, "focused element")
        except Exception as exc:  # noqa: BLE001
            _note("focused element read", exc)

    # 2. Pixels + OCR — capture once, hash for change detection, read text.
    #    Scope to the active window's region when provided (read the target app,
    #    not the whole desktop).
    shot = None
    if screen is not None and region != "invalid":
        try:
            shot = screen.grab(region=region) if region is not None else screen.grab()
        except Exception as exc:  # noqa: BLE001
            shot = None
            _note("screen capture", exc)
        if shot is None and screen is not None:
            _sensor_note(screen, "screen capture")
    if shot is not None:
        try:
            raw_hash = getattr(shot, "pixel_hash", "")
            if isinstance(raw_hash, str) and raw_hash \
                    and len(raw_hash) <= 512:
                builder.set_screenshot_hash(raw_hash)
            elif raw_hash not in ("", None):
                _add_error("screenshot hash unknown: corrupt shape")
        except Exception as exc:  # noqa: BLE001
            _note("screenshot hash read", exc)
        try:
            image = getattr(shot, "image", None)
        except Exception as exc:  # noqa: BLE001
            # A raising image property is unknown pixels,
            # never a crash out of the never-raises snapshot.
            image = None
            _note("screenshot image read", exc)
        if ocr is not None and image is None and not any(
                e.startswith("screenshot image read failed")
                for e in errors):
            _add_error("OCR text unknown: screenshot has no image")
        if ocr is not None and image is not None:
            try:
                if getattr(ocr, "available", False) is True:
                    regions = ocr.extract_regions(image)
                    if regions and region is not None:
                        # Region-cropped image -> offset OCR coords back to full-screen.
                        from friday.perception.types import BoundingBox, OCRRegion
                        ox, oy = int(region[0]), int(region[1])
                        regions = [
                            OCRRegion(
                                text=r.text,
                                bbox=BoundingBox(r.bbox.x + ox, r.bbox.y + oy,
                                                 r.bbox.width, r.bbox.height),
                                confidence=r.confidence,
                                language=getattr(r, "language", "en"),
                            )
                            for r in regions
                        ]
                    if isinstance(regions, (str, bytes, dict)) \
                            or regions is None:
                        _add_error("OCR regions unknown: "
                                   f"{type(regions).__name__}, "
                                   "not a list")
                    elif regions:
                        region_list = []
                        for _region in regions:
                            region_list.append(_region)
                            if len(region_list) > 2000:
                                break
                        if len(region_list) > 2000:
                            _add_error(
                                "OCR regions truncated at 2000 "
                                "of more than 2000")
                        builder.add_ocr_regions(region_list[:2000])
                    _sensor_note(ocr, "OCR")
                else:
                    _add_error(
                        "OCR sensor reports unavailable; "
                        "text regions unknown, not empty")
            except Exception as exc:  # noqa: BLE001
                _note("OCR region read", exc)

    # 3. Vision is applied lazily at resolution time (VisionAdapter), not here.
    #    `vision`/`want_vision` are accepted for explicit wiring but the fused
    #    snapshot deliberately stays UIA+OCR+pixels to avoid a per-observe VLM cost.

    return builder


def observe_active_window(
    *,
    desktop: Optional[Any] = None,
    ocr: Optional[Any] = None,
    screen: Optional[Any] = None,
    vision: Optional[Any] = None,
    want_vision: bool = False,
    region: Optional[tuple] = None,
) -> WorldState:
    """Build a fused ``WorldState`` for the active window.

    Thin wrapper over :func:`populate_active_window`: fuses UI Automation
    (semantic elements + active window + focus + cursor), OCR text regions, and a
    screenshot hash into one ``WorldState``. Every sensor is optional and
    defaulted lazily; a missing/failing sensor is skipped so a partial
    environment still yields a valid (possibly sparse) ``WorldState``. Never raises.

    ``vision``/``want_vision`` are reserved for lazy, resolution-time use
    (VisionAdapter); the fused snapshot stays UIA+OCR+pixels to avoid a
    per-observe VLM cost.
    """
    builder = WorldStateBuilder()
    populate_active_window(
        builder, desktop=desktop, ocr=ocr, screen=screen,
        vision=vision, want_vision=want_vision, region=region,
    )
    state = builder.build()
    # WorldState has no diagnostics field (owned elsewhere);
    # attach the typed sensor failures so an empty snapshot
    # never reads as a verified-empty window.
    state.sensor_errors = list(  # type: ignore[attr-defined]
        getattr(builder, "sensor_errors", []) or [])
    return state
