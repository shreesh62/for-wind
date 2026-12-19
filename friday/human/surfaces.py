"""Surfaces: the hands. One protocol, real adapters lazy-loaded.

A surface is anything a human uses: the real Chrome profile, a Windows
app. No service connectors anywhere -- Gmail is a website JARVIS opens,
Maps is a website JARVIS opens, exactly like its user does.

Adapters import their heavy dependencies only when constructed, so the
core stays light and tests run with fakes. Windows-only code is guarded
and raises a clear error elsewhere instead of crashing import.
"""

from __future__ import annotations

import platform
import sys
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from friday.human.perception import (
    DOM_SNAPSHOT_JS, Element, Observation, observation_from_dom,
    observation_from_uia,
)


class SurfaceUnavailable(RuntimeError):
    """Adapter cannot run here (wrong OS / dependency not installed)."""


@runtime_checkable
class Surface(Protocol):
    name: str

    def observe(self) -> Observation: ...
    def open(self, target: str) -> None: ...        # URL or app name
    def click(self, element: Element) -> None: ...
    def type_text(self, element: Optional[Element], text: str) -> None: ...
    def press_key(self, key: str) -> None: ...
    def scroll(self, direction: str = "down", amount: int = 3) -> None: ...
    def screenshot(self) -> str: ...                # returns a ref/path


# ---------------------------------------------------------------- browser
class BrowserSurface:
    """Real Chrome profile via Playwright/CDP, attached -- not a fresh
    Chromium every time. Construct with an already-connected page, or
    use connect() with a CDP endpoint from Chrome's auto-connect flow.
    Playwright is imported lazily; constructing with a page object
    (real or fake) needs no dependency at all.
    """

    name = "browser"

    def __init__(self, page: Any = None) -> None:
        self._page = page

    @classmethod
    def connect_cdp(cls, endpoint: str) -> "BrowserSurface":
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise SurfaceUnavailable(
                "playwright not installed; browser surface unavailable"
            ) from exc
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(endpoint)
        contexts = browser.contexts
        page = (contexts[0].pages[0] if contexts and contexts[0].pages
                else browser.new_context().new_page())
        surface = cls(page)
        surface._pw = pw  # keep alive
        return surface

    def _require_page(self) -> Any:
        if self._page is None:
            raise SurfaceUnavailable(
                "browser not connected; enable Chrome auto-connect "
                "(chrome://inspect/#remote-debugging) and connect first")
        return self._page

    def observe(self) -> Observation:
        page = self._require_page()
        return observation_from_dom(page.evaluate(DOM_SNAPSHOT_JS))

    def open(self, target: str) -> None:
        self._require_page().goto(target, wait_until="domcontentloaded")

    def _locator(self, element: Element) -> Any:
        page = self._require_page()
        selector = element.attrs.get("selector")
        if selector:
            return page.locator(selector).first
        if element.label:
            return page.get_by_text(element.label, exact=False).first
        raise SurfaceUnavailable(f"cannot locate element {element.ref!r}")

    def click(self, element: Element) -> None:
        self._locator(element).click()

    def type_text(self, element: Optional[Element], text: str) -> None:
        page = self._require_page()
        if element is not None:
            loc = self._locator(element)
            loc.click()
            loc.fill(text)
        else:
            page.keyboard.type(text)

    def press_key(self, key: str) -> None:
        self._require_page().keyboard.press(key)

    def scroll(self, direction: str = "down", amount: int = 3) -> None:
        dy = 600 * amount * (1 if direction == "down" else -1)
        self._require_page().mouse.wheel(0, dy)

    def screenshot(self) -> str:
        page = self._require_page()
        shot = getattr(page, "screenshot", None)
        if shot is None:
            return ""
        data = shot()
        return f"browser-screenshot:{len(data)}bytes"


# ---------------------------------------------------------------- desktop
class DesktopSurface:
    """Windows UI Automation via pywinauto, lazy and Windows-guarded."""

    name = "desktop"

    def __init__(self, window_title: str = "") -> None:
        if sys.platform != "win32":
            raise SurfaceUnavailable(
                "desktop UIA surface needs Windows "
                f"(this is {platform.system()})")
        try:
            from pywinauto import Desktop  # noqa: F401
        except ImportError as exc:
            raise SurfaceUnavailable(
                "pywinauto not installed; desktop surface unavailable"
            ) from exc
        self._title = window_title
        self._window = None

    def _win(self) -> Any:
        from pywinauto import Desktop
        if self._window is None:
            desktop = Desktop(backend="uia")
            self._window = (desktop.window(title_re=f".*{self._title}.*")
                            if self._title else desktop.active())
        return self._window

    def observe(self) -> Observation:
        win = self._win()
        rows: List[Dict[str, Any]] = []
        for i, ctrl in enumerate(win.descendants()[:300]):
            try:
                info = ctrl.element_info
                rect = info.rectangle
                rows.append({
                    "ref": f"d{i}", "role": info.control_type or "",
                    "name": info.name or "",
                    "enabled": bool(info.enabled),
                    "bounds": (rect.left, rect.top,
                               rect.width(), rect.height()),
                })
            except Exception:
                continue
        return observation_from_uia(win.window_text(), rows)

    def open(self, target: str) -> None:
        from pywinauto import Application
        Application(backend="uia").start(target)
        self._window = None

    def click(self, element: Element) -> None:
        ctrl = self._win().child_window(title=element.label)
        ctrl.click_input()

    def type_text(self, element: Optional[Element], text: str) -> None:
        if element is not None:
            self.click(element)
        self._win().type_keys(text, with_spaces=True)

    def press_key(self, key: str) -> None:
        self._win().type_keys("{%s}" % key.upper())

    def scroll(self, direction: str = "down", amount: int = 3) -> None:
        self._win().scroll(direction, "line", amount)

    def screenshot(self) -> str:
        return ""  # captured via panel/OS layer when needed


# ------------------------------------------------------- OCR/vision fallback
class OcrFallback:
    """OCR interface for surfaces with no structure. RapidOCR lazy;
    used only when DOM/UIA give nothing -- structure first, pixels last.
    """

    def __init__(self, engine: Any = None) -> None:
        self._engine = engine

    def read(self, image_path: str) -> Observation:
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as exc:
                raise SurfaceUnavailable(
                    "rapidocr-onnxruntime not installed; OCR fallback "
                    "unavailable") from exc
            self._engine = RapidOCR()
        result, _ = self._engine(image_path)
        rows = [{"ref": f"o{i}", "role": "text", "name": line[1],
                 "bounds": (line[0][0][0], line[0][0][1], 0, 0)}
                for i, line in enumerate(result or [])]
        obs = observation_from_uia("ocr", rows)
        return Observation(surface=obs.surface, title=obs.title,
                           elements=obs.elements, text=obs.text,
                           source="ocr")


class VisionFallback:
    """Vision grounding interface: screenshot + description -> element.
    Model is injected (local Qwen-VL / free vision); no model is loaded
    by default and nothing downloads in tests.
    """

    def __init__(self, grounder: Any = None) -> None:
        self._grounder = grounder

    def ground(self, screenshot_ref: str, description: str) -> Element:
        if self._grounder is None:
            raise SurfaceUnavailable(
                "no vision grounder configured; structure/OCR first")
        x, y = self._grounder(screenshot_ref, description)
        return Element(ref="vision", role="vision", name=description,
                       bounds=(x, y, 0, 0))
