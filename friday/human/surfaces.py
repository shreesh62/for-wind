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


def _is_loopback_host(host: str) -> bool:
    """Loopback in every spelling a URL parser accepts: localhost.,
    127.1, 0.0.0.0, ::1, and the integer form 2130706433. The
    operator must not be aimed at JARVIS's own local API."""
    import ipaddress
    host = (host or "").strip().lower().rstrip(".")
    if host in ("localhost",) or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback or \
            ipaddress.ip_address(host).is_unspecified
    except ValueError:
        pass
    if host.isdigit():                     # inet_aton integer form
        try:
            return ipaddress.ip_address(int(host)).is_loopback
        except ValueError:
            return False
    parts = host.split(".")                # 127.1 short form
    if len(parts) == 2 and parts[0] == "127" and parts[1].isdigit():
        return True
    return False


def ssrf_refusal(target: str) -> Optional[str]:
    """Operator-open SSRF guard (Stream D): the browser hand must
    never be aimed at loopback (JARVIS's own API), link-local
    cloud-metadata (169.254.0.0/16, fe80::/10), unspecified, or
    metadata hostnames, in any spelling a URL parser accepts.
    Returns a refusal reason or None. Non-URL targets (app
    names) return None; scheme policy lives in the surfaces."""
    from urllib.parse import urlparse
    import ipaddress
    if not isinstance(target, str):
        return "empty open target"
    parsed = urlparse(target.strip())
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return "URL has no host"
    if host in ("metadata.google.internal", "metadata") or \
            host.endswith(".metadata.google.internal"):
        return (f"refusing to open cloud-metadata host {host} "
                "from the operator (SSRF guard)")
    if _is_loopback_host(host):
        return ("refusing to open localhost/loopback from the "
                "operator (own API protection, SSRF guard)")
    candidates = [host]
    if host.isdigit():
        try:
            candidates.append(str(ipaddress.ip_address(int(host))))
        except ValueError:
            pass
    for cand in candidates:
        try:
            ip = ipaddress.ip_address(cand)
        except ValueError:
            continue
        if ip.is_link_local or ip.is_unspecified or ip.is_loopback:
            return (f"refusing to open link-local/metadata "
                    f"address {host} from the operator "
                    "(SSRF guard)")
    return None


# ---------------------------------------------------------------- browser
class BrowserSurface:
    """Real Chrome profile via Playwright/CDP, attached -- never a
    fresh Chromium. Construct with an already-connected page, or use
    connect_cdp()/connect_autoconnect(): the endpoint is verified
    as real Google Chrome before Playwright's connect_over_cdp
    (API naming only) attaches. Playwright is imported lazily.
    """

    name = "browser"

    def __init__(self, page: Any = None,
                 allow_localhost: bool = False,
                 profile_label: str = "",
                 is_dedicated_fallback: bool = False) -> None:
        self._page = page
        self.profile_label = profile_label
        self.is_dedicated_fallback = is_dedicated_fallback
        # Fixture/test origins only; production surfaces never set this,
        # so the operator still cannot be aimed at JARVIS's own API.
        self._allow_localhost = allow_localhost

    @classmethod
    def connect_cdp(cls, endpoint: str, *,
                    profile_label: str = "",
                    is_dedicated_fallback: bool = False,
                    verify_fn=None) -> "BrowserSurface":
        from friday.actions.chrome_profiles import (
            ChromeProfileError, verify_cdp_is_real_chrome)
        verify = verify_fn or verify_cdp_is_real_chrome
        try:
            verify(endpoint)
        except ChromeProfileError as exc:
            raise SurfaceUnavailable(str(exc)) from exc
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise SurfaceUnavailable(
                "playwright not installed; browser surface unavailable"
            ) from exc
        pw = sync_playwright().start()
        # Playwright API naming only; endpoint verified real Chrome.
        browser = pw.chromium.connect_over_cdp(endpoint)
        contexts = browser.contexts
        page = (contexts[0].pages[0] if contexts and contexts[0].pages
                else browser.new_context().new_page())
        surface = cls(page, profile_label=profile_label or
                      "Real Chrome profile (verified CDP endpoint)",
                      is_dedicated_fallback=is_dedicated_fallback)
        surface._pw = pw  # keep alive
        return surface

    @classmethod
    def connect_autoconnect(cls, selection=None, settings=None,
                            user_data_dir=None,
                            verify_fn=None) -> "BrowserSurface":
        """Attach to the running real Chrome via DevToolsActivePort
        (chrome://inspect remote debugging -> Allow)."""
        from friday.actions.chrome_profiles import (
            ChromeProfileError, devtools_active_port,
            selection_from_settings)
        if selection is None:
            try:
                selection = selection_from_settings(
                    settings, user_data_dir=user_data_dir)
            except ChromeProfileError as exc:
                raise SurfaceUnavailable(str(exc)) from exc
        if selection.is_dedicated_fallback:
            raise SurfaceUnavailable(
                "Auto-connect is for your real Chrome profile; the "
                "dedicated JARVIS fallback must be chosen "
                "explicitly and launched as such.")
        auto = devtools_active_port(
            user_data_dir or selection.user_data_dir)
        if not auto:
            raise SurfaceUnavailable(
                f"No auto-connect endpoint for {selection.label}. "
                "Open your real Chrome, allow remote debugging at "
                "chrome://inspect/#remote-debugging, and retry. "
                "JARVIS will not launch Chromium instead.")
        return cls.connect_cdp(
            auto["endpoint"], profile_label=selection.label,
            verify_fn=verify_fn)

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
        from urllib.parse import urlparse
        parsed = urlparse(target)
        if target != "about:blank" and parsed.scheme not in (
                "http", "https"):
            raise SurfaceUnavailable(
                f"refusing to open {parsed.scheme or 'schemeless'}: "
                "target; http/https only")
        if not self._allow_localhost:
            refusal = ssrf_refusal(target)
            if refusal:
                raise SurfaceUnavailable(refusal)
        self._require_page().goto(target, wait_until="domcontentloaded")

    def _locator(self, element: Element) -> Any:
        page = self._require_page()
        selector = element.attrs.get("selector")
        if selector:
            loc = page.locator(selector)
            try:
                count = loc.count()
            except Exception:
                count = 1
            if count > 1 and element.label:
                # Shared selector, distinct identity (account
                # chooser buttons): narrow by exact visible
                # text; only a unique narrowing may proceed.
                try:
                    narrowed = loc.filter(
                        has_text=element.label)
                    if narrowed.count() == 1:
                        return narrowed.first
                except Exception:
                    pass
            if count != 1:
                # Duplicate ids happen; .first would click a guess.
                raise SurfaceUnavailable(
                    f"ambiguous/stale selector {selector!r}: "
                    f"{count} matches at click time")
            return loc.first
        if element.label:
            loc = page.get_by_text(element.label, exact=True)
            try:
                count = loc.count()
            except Exception:
                count = 1
            if count != 1:
                raise SurfaceUnavailable(
                    f"ambiguous/stale element {element.label!r}: "
                    f"{count} matches at click time")
            return loc.first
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
        allowed = {"Enter","Tab","Escape","Space","Backspace",
                   "Delete","Home","End","PageUp","PageDown",
                   "ArrowUp","ArrowDown","ArrowLeft","ArrowRight"}
        if key not in allowed and not (
                len(key) == 1 and key.isalnum()):
            raise SurfaceUnavailable(
                f"key {key!r} not on the browser allowlist")
        self._require_page().keyboard.press(key)

    def scroll(self, direction: str = "down", amount: int = 3) -> None:
        if direction not in ("down", "up"):
            raise SurfaceUnavailable(
                f"scroll direction {direction!r} not understood")
        dy = 600 * amount * (1 if direction == "down" else -1)
        self._require_page().mouse.wheel(0, dy)

    def screenshot(self) -> str:
        page = self._require_page()
        shot = getattr(page, "screenshot", None)
        if shot is None:
            raise SurfaceUnavailable(
                "browser page has no screenshot capability")
        import tempfile, time
        from pathlib import Path
        path = Path(tempfile.gettempdir()) / \
            f"jarvis-browser-{int(time.time()*1000)}.png"
        data = shot(path=str(path))
        if not path.is_file() and data:
            path.write_bytes(data)
        if not path.is_file() or path.stat().st_size == 0:
            raise SurfaceUnavailable("browser screenshot empty")
        return str(path)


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
        refusal = ssrf_refusal(target)
        if refusal:
            raise SurfaceUnavailable(refusal)
        if target.startswith(("http://", "https://", "ms-settings:")) \
                or "\\" in target or target.endswith(
                    (".exe", ".lnk", ".pdf", ".docx", ".xlsx")):
            from friday.windows.real_backends import shell_launch
            shell_launch(target)
        else:
            from pywinauto import Application
            Application(backend="uia").start(target)
        self._window = None

    def click(self, element: Element) -> None:
        # Exact title + uniqueness: never first-duplicate guessing.
        matches = [c for c in self._win().descendants()
                   if (c.element_info.name or "") == element.label]
        if len(matches) != 1:
            raise SurfaceUnavailable(
                f"ambiguous/stale desktop element "
                f"{element.label!r}: {len(matches)} matches")
        # Pointer-return: a foreground click must not strand the
        # user's cursor (reels-audit mechanism, original code).
        from friday.human.pointer_layout import PointerReturn

        def _get():
            import ctypes
            class _Pt(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long),
                            ("y", ctypes.c_long)]
            pt = _Pt()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            return (pt.x, pt.y)

        def _set(point):
            import ctypes
            ctypes.windll.user32.SetCursorPos(point[0], point[1])

        with PointerReturn(_get, _set):
            matches[0].click_input()

    def type_text(self, element: Optional[Element], text: str) -> None:
        if element is not None:
            self.click(element)
        escaped = "".join(
            "{" + ch + "}" if ch in "{}^%~+()[]" else ch
            for ch in text)
        self._win().type_keys(escaped, with_spaces=True)

    def press_key(self, key: str) -> None:
        allowed = {"ENTER","TAB","ESC","ESCAPE","SPACE","BACKSPACE",
                   "DELETE","HOME","END","PAGEUP","PAGEDOWN","UP",
                   "DOWN","LEFT","RIGHT","F1","F2","F3","F4","F5",
                   "F6","F7","F8","F9","F10","F11","F12"}
        if key.upper() not in allowed:
            raise SurfaceUnavailable(
                f"key {key!r} not on the desktop allowlist")
        self._win().type_keys("{%s}" % key.upper())

    def scroll(self, direction: str = "down", amount: int = 3) -> None:
        self._win().scroll(direction, "line", amount)

    def screenshot(self) -> str:
        from friday.windows.real_backends import bitblt_capture
        import tempfile, time
        from pathlib import Path
        path = Path(tempfile.gettempdir()) / \
            f"jarvis-desktop-{int(time.time()*1000)}.png"
        frame = bitblt_capture(out_path=str(path))
        if not path.is_file() or path.stat().st_size == 0:
            raise SurfaceUnavailable(
                f"desktop capture empty ({frame.source})")
        return str(path)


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
                self._engine = RapidOCR()
            except ImportError:
                return self._tesseract(image_path)
        result, _ = self._engine(image_path)
        rows = [{"ref": f"o{i}", "role": "text", "name": line[1],
                 "bounds": (line[0][0][0], line[0][0][1], 0, 0)}
                for i, line in enumerate(result or [])]
        obs = observation_from_uia("ocr", rows)
        return Observation(surface=obs.surface, title=obs.title,
                           elements=obs.elements, text=obs.text,
                           source="ocr")


    def _tesseract(self, image_path: str) -> Observation:
        """Real OCR fallback #2: pytesseract + Tesseract binary."""
        try:
            import pytesseract
            from PIL import Image
        except ImportError as exc:
            raise SurfaceUnavailable(
                "no OCR backend: install rapidocr-onnxruntime or "
                "pytesseract+Tesseract; structure-first surfaces "
                "remain primary") from exc
        try:
            data = pytesseract.image_to_data(
                Image.open(image_path),
                output_type=pytesseract.Output.DICT)
        except Exception as exc:
            raise SurfaceUnavailable(f"tesseract OCR failed: {exc}")
        rows = []
        for i, text in enumerate(data.get("text", [])):
            if str(text).strip():
                rows.append({
                    "ref": f"o{i}", "role": "text", "name": text,
                    "bounds": (data["left"][i], data["top"][i],
                               data["width"][i], data["height"][i])})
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
