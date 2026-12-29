"""DesktopBrowserController — operate ANY browser as a generic desktop app.

M23 (Browser as a Generic Desktop Environment): FRIDAY treats Chrome, Edge,
Firefox, Brave, Arc, Electron apps, and future browsers as ordinary desktop
applications. This controller operates whatever window is in the FOREGROUND
through the shared perception stack (Accessibility/UIA -> OCR -> pixels, via
``observe_active_window``) and the Motor System (keyboard + mouse). It contains:

  * NO browser-name checks,
  * NO window-title assumptions (it acts on the active window),
  * NO OCR-only perception (it fuses UIA + OCR),

so the SAME code drives every browser; only measured performance differs, never
correctness (Axiom 15). It exposes the same duck-typed surface as
``BrowserController`` so ``GoalExecutor`` / ``WebAgent`` use it unchanged; the
difference is purely HOW each action is performed (OS-level, not CDP/Playwright).

Navigation uses the universal address-bar focus shortcut (Ctrl+L, standard across
Chromium browsers and Firefox) then types the URL and commits — an affordance
every browser exposes, selected by capability rather than application identity.
Confirmation is honest: results report what was observed, never assumed.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional
from friday.exc_note import exc_note
from friday.verdict import pixel_coord as _coord
from friday.verdict import clamp_int as _clamp_int

logger = logging.getLogger(__name__)


def _typed(exc: BaseException) -> str:
    """Type-qualified error; str(exc) alone erases empty-message failures."""
    return exc_note(exc)


def _typeable(text, limit):
    """Text safe to typewrite: bounded, no newline/control that
    would submit early and type the remainder into the page."""
    # pyautogui typewrite silently drops characters outside its
    # ASCII key map: typing would mangle the text/URL/query and
    # still report success.  Refuse instead of corrupting.
    return isinstance(text, str) and len(text) <= limit and not any(
        ord(ch) < 0x20 or ord(ch) == 0x7f or ord(ch) > 0x7e
        for ch in text)


def _index_label(index) -> str:
    return str(index) if type(index) is int and \
        abs(index) <= 1_000_000_000 else "<index>"


_SECRET_WORDS = (
    "password", "passwd", "pwd", "passphrase", "passcode",
    "otp", "secret", "token", "api key", "apikey", "cvv",
    "one time", "verification", "auth code", "card number",
    "security code", "ssn", "aadhaar", "iban", "private key",
    "seed phrase", "recovery code", "mnemonic", "cc number")


def _secret_label(el) -> bool:
    if not isinstance(el, dict):
        return False
    if isinstance(el.get("type"), str) and \
            el["type"].strip().lower() == "password":
        return True
    import re as _re
    for key in ("text", "role", "selector", "type", "name",
                "id", "placeholder", "aria-label",
                "autocomplete"):
        value = el.get(key)
        if not isinstance(value, str) or not value:
            continue
        for start in range(0, len(value), 4000):
            chunk = value[start:start + 4000 + 64]
            norm = _re.sub(
                r"(?<=[a-z0-9])(?=[A-Z])", " ", chunk)
            norm = _re.sub(r"[^a-zA-Z0-9]+", " ", norm).lower()
            if any(w in norm for w in _SECRET_WORDS) or \
                    _re.search(r"(?<![a-z])pin(?![a-z])", norm):
                return True
    return False


def _find_element(index, elements):
    """Unique element dict for an exact int index, else None.

    String/dict/generator element containers, bool/float index
    identity, and duplicate indexes are ambiguous/unknown --
    never first-match on a guess.  Disabled/hidden/off-view
    elements are not coordinate-clickable on this lane (there
    is no scroll-into-view), so they refuse here.
    """
    if isinstance(index, bool) or not isinstance(index, int) \
            or index < 0 or not isinstance(elements, (list, tuple)):
        return None
    if len(elements) > 500:
        # A duplicate past the scan cap would be invisible:
        # identity is unknown, never unique-by-truncation.
        return None
    matches = [e for e in elements[:500]
               if isinstance(e, dict)
               and type(e.get("index")) is int
               and e.get("index") == index]
    if len(matches) != 1:
        return None
    el = matches[0]
    if ("disabled" in el and el.get("disabled") is not False) or \
            ("aria-disabled" in el and el.get("aria-disabled")
             not in (False, "false")) or \
            ("hidden" in el and el.get("hidden")
             not in (False, "false")) or \
            ("aria-hidden" in el and el.get("aria-hidden")
             not in (False, "false")) or \
            ("inert" in el and el.get("inert")
             not in (False, "false")) or \
            ("visible" in el and el.get("visible") is not True) or \
            ("in_view" in el and el.get("in_view") is not True):
        return None
    if _coord(el.get("x")) is None or _coord(el.get("y")) is None \
            or _coord(el.get("x")) < 0 or _coord(el.get("y")) < 0:
        return None
    return el


class DesktopBrowserController:
    """Operate the active browser window via fused perception + keyboard/mouse.

    Not CDP; there is no DOM. Perception is the fused ``WorldState`` (UIA + OCR +
    pixels) for the foreground window; interaction is keyboard/mouse via pyautogui.
    """

    def __init__(self, adopt_existing_tab: bool = False) -> None:
        self._started = False
        self._last_url = ""
        # The window that was in the foreground when we started — i.e. the target
        # browser (launched/focused by the caller). Re-asserted before each action
        # so keystrokes and screen reads land on the right window. Generic: this is
        # NOT matched by title/name, it is simply "the window we were given".
        self._window = None
        # Lazy, cached perception components (shared across observe calls).
        self._screen = None
        self._ocr = None
        self._desktop = None
        # Distinguishes "unknown/unreadable" from legitimately empty
        # for the str/list/None-shaped methods (read_text, get_links,
        # screenshot_image) whose shapes existing callers depend on.
        self._last_error: Optional[str] = None
        self._foreground_verified = False
        self._read_unknown = False
        # _last_url is the last navigated url.  Before any
        # navigation (and after stop) the current url is unknown,
        # never a known empty url; a navigation typed into an
        # unverified window is recorded but flagged unverified.
        self._url_known = False
        self._url_verified = False
        # Own-tab default: first navigation opens JARVIS's own
        # tab (Ctrl+T); the user's focused tab is overwritten
        # only on explicit adopt_existing_tab=True.
        self._adopt_existing_tab = adopt_existing_tab is True
        self._own_tab_open = False
        self._latest_observation_id = ""
        self._observation_counter = 0

    @property
    def last_error(self) -> Optional[str]:
        """Failure/partial-unknown of the most recent operation.

        Each public operation clears it on entry; sub-steps only
        record partial reasons, so a clean success ends with None,
        a partial success retains its typed reason, and a failure
        sets a typed reason.  No-op stop does not clear it.
        """
        return self._last_error

    def _begin(self) -> None:
        self._last_error = None

    def _note_partial(self, note: str) -> None:
        from friday.browser_unknown import _bounded_note
        note = _bounded_note(note, 300)
        if self._last_error and note not in self._last_error:
            if len(self._last_error) < 1200:
                self._last_error = \
                    f"{self._last_error}; {note}"[:1500]
        elif not self._last_error:
            self._last_error = note

    def _landed_failure(self, exc, extra=None):
        """Mutating-op exception: dispatch may have landed and
        the recorded URL is stale either way."""
        self._url_known = False
        self._url_verified = False
        out = {"ok": False, "error": _typed(exc),
               "landed_unknown": True, "do_not_retry": True}
        if extra:
            out.update(extra)
        return out

    # ------------------------------------------------------------------
    # Lifecycle / availability
    # ------------------------------------------------------------------

    @property
    def available(self) -> bool:
        """Available when desktop motor control (pyautogui) is importable.

        Generic: does not require any specific application/window to exist —
        the controller acts on whatever window is in the foreground.
        """
        try:
            import pyautogui  # noqa: F401  availability probe only
            # A probe addressed nothing: never erase a prior
            # diagnostic by merely reading availability.
            return True
        except Exception as exc:
            self._last_error = f"desktop control unavailable: {_typed(exc)}"
            logger.warning("%s", self._last_error)
            return False

    def start(self) -> bool:
        """Begin operating the current foreground window (the target browser).

        Captures the active window so it can be re-focused before each action —
        essential for reliable desktop control (keystrokes/OCR must hit the right
        window). No app-specific focusing / no title match.
        """
        if self._started is True and self._window is not None:
            # Already operating a captured window: re-starting
            # must not swap identity to whatever is foreground
            # now or erase a prior diagnostic.
            return True
        if not self.available:
            return False
        self._started = True
        _probe_error = None
        try:
            import pyautogui
            self._window = pyautogui.getActiveWindow()
        except Exception as exc:
            self._window = None
            _probe_error = f"active window unknown: {_typed(exc)}"
            logger.warning("%s", _probe_error)
        if self._window is None:
            # Kept True for the existing duck-typed contract (callers
            # act on the foreground window), but foreground identity is
            # unverified and results say so.  The current reason
            # always overwrites any stale one.
            self._foreground_verified = False
            self._last_error = _probe_error or \
                "active window unknown: none captured"
        else:
            self._foreground_verified = True
            self._last_error = None
        return True

    def stop(self) -> Dict[str, Any]:
        if not self._started and self._window is None:
            # No-op: retain last_error rather than erasing a
            # diagnostic this call never addressed.
            self._foreground_verified = False
            return {"ok": True, "error": None}
        self._started = False
        self._window = None
        self._last_url = ""
        self._foreground_verified = False
        self._read_unknown = False
        self._url_known = False
        self._url_verified = False
        self._own_tab_open = False
        self._latest_observation_id = ""
        self._last_error = None
        return {"ok": True, "error": None}

    def _ensure_foreground(self) -> bool:
        """Re-assert focus on the target window before an action.

        Reliability, not identity: brings back the window we were given so an
        intervening focus change (IDE/terminal) doesn't send our keystrokes or OCR
        to the wrong place. Returns False only when a captured window
        refused activation -- consequential callers must then NOT type or
        click, since input would land in whatever is foreground. When no
        window was captured (legacy foreground mode) returns True with
        foreground_verified False on results.
        """
        win = self._window
        if win is None:
            self._foreground_verified = False
            self._note_partial(
                "foreground unverified: no window captured")
            return True
        activate = getattr(win, "activate", None)
        if not callable(activate):
            # Window object exposes no activation capability: foreground
            # is unverified (results say so), not a refusal.
            self._foreground_verified = False
            self._note_partial(
                "foreground unverified: window has no activate()")
            return True
        try:
            if getattr(win, "isMinimized", False) is True:
                win.restore()
            activate()
            # Poll the window's own active flag within the old
            # fixed 0.3s settle when it exposes one; windows
            # without it keep the previous activate()-only
            # contract.  Known-not-active at the deadline is a
            # refusal (keystrokes would land elsewhere), an
            # unreadable flag is unverified, never verified.
            is_active = getattr(win, "isActive", None)
            if is_active is None:
                # activate() returning is not foreground proof.
                self._foreground_verified = False
                self._note_partial(
                    "foreground unverified: window exposes no "
                    "isActive flag")
                return True
            from friday.polling import poll_until

            def _active():
                return getattr(win, "isActive", None) is True, None

            outcome = poll_until(
                _active, timeout_s=0.3, interval_s=0.02,
                sleep=lambda s: time.sleep(s))
            if outcome.met:
                self._foreground_verified = True
                return True
            self._foreground_verified = False
            self._note_partial(
                "foreground activation timed out: window not "
                "active within 0.3s")
            return False
        except Exception as exc:
            self._foreground_verified = False
            self._note_partial(
                f"foreground activation refused: {_typed(exc)}")
            logger.warning("%s", self._last_error)
            return False

    def _foreground_refusal(self, extra: Dict[str, Any]) -> Dict[str, Any]:
        out = {"ok": False, "foreground_verified": False,
               "error": self._last_error or "foreground window unverified"}
        out.update(extra)
        return out

    def _poll_text(self, condition, timeout_s, interval_s=0.1):
        """Poll read_text until condition(text) or deadline.

        Returns (PollOutcome, last_text).  Read partials from
        intermediate polls are the caller's to interpret; the
        final read's _read_unknown/_last_error stand.
        """
        from friday.polling import poll_until
        last = [""]

        def _check():
            last[0] = self._read_text_impl(1500)
            return bool(condition(last[0])), last[0]

        outcome = poll_until(
            _check, timeout_s=timeout_s, interval_s=interval_s,
            sleep=lambda s: time.sleep(s))
        return outcome, last[0]

    def _poll_text_changed_stable(self, before, timeout_s,
                                  interval_s=0.1):
        """Wait until text changed from ``before`` AND is stable.

        A single changed snapshot can be a spinner/half-render
        (dom15): settle means two consecutive identical known
        samples that differ from ``before``, within the same
        timeout the old change-only poll used -- worst case
        unchanged, a change seen once at the deadline reports
        ``settle_timed_out`` honestly instead of settled.
        Returns (StabilityOutcome, last_text).
        """
        from friday.stability import wait_for_stable
        last = [""]

        def _signature():
            last[0] = self._read_text_impl(1500)
            import hashlib
            # Full-content digest: a change past an 800-char
            # prefix is still a change, never stable-by-
            # truncation.
            return (self._read_unknown, hashlib.sha256(
                last[0].encode("utf-8", "surrogatepass")
            ).hexdigest(), len(last[0]))

        import hashlib
        _before_sig = (hashlib.sha256(
            before.encode("utf-8", "surrogatepass")
        ).hexdigest(), len(before)) \
            if isinstance(before, str) else (None, -1)
        outcome = wait_for_stable(
            _signature, timeout_s=timeout_s,
            interval_s=interval_s, stable_samples=2,
            accept=lambda sig: not sig[0]
            and (sig[1], sig[2]) != _before_sig,
            sleep=lambda s: time.sleep(s))
        return outcome, last[0]

    # ------------------------------------------------------------------
    # Perception (fused UIA + OCR + pixels for the active window)
    # ------------------------------------------------------------------

    def _window_region(self):
        """(x, y, w, h) of the target window, or None — scopes perception to it."""
        win = self._window
        if win is None:
            return None
        try:
            left = _coord(getattr(win, "left"))
            top = _coord(getattr(win, "top"))
            width = _coord(getattr(win, "width"))
            height = _coord(getattr(win, "height"))
            if None not in (left, top, width, height) \
                    and 0 < width <= 20000 and 0 < height <= 20000:
                return (left, top, width, height)
            self._note_partial("window region unknown")
        except Exception as exc:
            self._note_partial(
                f"window region unknown: {_typed(exc)}")
            logger.warning("%s", self._last_error)
        return None

    def _observe_world(self):
        """Return a fused WorldState for the active window, or None on failure."""
        from friday.perception.active_window import observe_active_window
        if not self._ensure_foreground():
            return None  # would observe whatever stole focus
        region = self._window_region()
        if self._window is not None and region is None:
            # Captured window but unknown bounds: an unscoped read could
            # resolve/click elements in a different app. Fail closed.
            return None
        try:
            ws = observe_active_window(
                desktop=self._desktop, ocr=self._ocr, screen=self._screen,
                region=region,
            )
        except Exception as exc:
            note = f"perception failed: {_typed(exc)}"
            logger.warning("%s", note)
            self._note_partial(note)
            return None
        if ws is None:
            self._note_partial(
                "perception failed: observe returned None")
            return None
        # observe_active_window never raises: sensor failures ride
        # on ws.sensor_errors.  Ignoring them made a failed sensor
        # read as a verified-empty window.
        sensor_errors = getattr(ws, "sensor_errors", None)
        if sensor_errors:
            if isinstance(sensor_errors, (list, tuple)):
                for err in list(sensor_errors)[:10]:
                    self._note_partial(
                        f"perception partial: {err}")
            else:
                self._note_partial(
                    "perception partial: sensor_errors is "
                    f"{type(sensor_errors).__name__}, not list")
        return ws

    # ------------------------------------------------------------------
    # Browser-like operations (duck-typed to match BrowserController)
    # ------------------------------------------------------------------

    def navigate(self, url: str) -> Dict[str, Any]:
        """Navigate by driving the address bar: Ctrl+L, type URL, Enter.

        Ctrl+L focuses the address bar in every mainstream browser (Chromium
        family and Firefox), so this path is browser-agnostic.
        """
        self._begin()
        try:
            if not _typeable(url, 8192) or not url.strip():
                raise TypeError(f"url is {type(url).__name__}, not str")
            # Same origin rules as the CDP controller: http/https
            # only, no embedded credentials, no literal private /
            # metadata host. The desktop lane must not be the
            # SSRF/scheme bypass around BrowserController.navigate.
            from friday.safety.web_fetch import literal_ssrf_refusal
            refusal = literal_ssrf_refusal(url)
            if refusal:
                self._last_error = refusal
                return {"url": "", "ok": False, "error": refusal}
            import pyautogui
            if self._started is not True and not self.start():
                return {"url": "", "ok": False,
                        "error": self._last_error
                        or "desktop control unavailable"}
            if not self._ensure_foreground():
                return self._foreground_refusal({"url": ""})
            if not self._own_tab_open and \
                    not self._adopt_existing_tab:
                pyautogui.hotkey("ctrl", "t")  # own tab first
                time.sleep(0.4)
                self._own_tab_open = True
            pyautogui.hotkey("ctrl", "l")   # focus address bar (universal)
            time.sleep(0.2)  # focus pacing: no observable condition
            pyautogui.typewrite(url, interval=0.01)
            pyautogui.press("enter")
            # Poll for the host to become visible (address bar /
            # page) within the old fixed 2.0s load sleep; early
            # exit when seen, typed settle timeout otherwise.
            # Text presence is not landing proof: verified stays
            # False either way.  Poll-read partials do not
            # pollute last_error; the settle outcome is reported
            # in the result instead.
            from urllib.parse import urlparse
            host = (urlparse(url).hostname or "").lower()
            saved_error, saved_unknown = (self._last_error,
                                          self._read_unknown)
            outcome, _seen = self._poll_text(
                lambda text: bool(text) and (
                    not host or host in text.lower()),
                timeout_s=2.0, interval_s=0.25)
            self._last_error, self._read_unknown = (saved_error,
                                                    saved_unknown)
            self._last_url = url
            self._url_known = True
            self._url_verified = self._foreground_verified is True
            result = {"url": url, "title": "", "ok": True,
                      "mode": "desktop",
                      "foreground_verified": self._foreground_verified,
                      "verified": False,
                      "settled": outcome.met,
                      "partial": bool(self._last_error)}
            if not outcome.met:
                result["settle_error"] = (
                    "load not observed within 2.0s: unknown")
            if self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"navigate failed: {_typed(exc)}")
            return self._landed_failure(exc, {"url": ""})

    def search_web(self, query: str) -> Dict[str, Any]:
        """Open a new tab and search via the address bar (omnibox)."""
        self._begin()
        try:
            if not _typeable(query, 2000) or not query.strip():
                raise TypeError(
                    f"query is {type(query).__name__}, not str")
            import pyautogui
            if self._started is not True and not self.start():
                return {"query": query, "text": "", "links": [], "ok": False,
                        "error": self._last_error
                        or "desktop control unavailable"}
            if not self._ensure_foreground():
                return self._foreground_refusal(
                    {"query": query, "text": "", "links": []})
            pyautogui.hotkey("ctrl", "t")    # new tab (universal)
            self._own_tab_open = True
            time.sleep(0.4)  # new-tab focus pacing, no condition
            pyautogui.typewrite(query, interval=0.01)
            pyautogui.press("enter")
            self._url_known = False  # omnibox result url not observed
            self._url_verified = False
            # Poll for known results text (more than the typed
            # query echoing in the omnibox) within the old fixed
            # 2.5s load sleep; timeout returns the last read
            # with its unknown/partial typing intact.
            outcome, text = self._poll_text(
                lambda t: (not self._read_unknown
                           and len(t.strip()) > len(query.strip())),
                timeout_s=2.5, interval_s=0.25)
            text = text[:5000]
            from friday.browser_unknown import _bounded_note
            result = {"query": _bounded_note(query, 2000),
                      "text": text, "links": [],
                      "links_error": "links unsupported by this "
                                     "controller (no DOM access)",
                      "ok": True, "engine": "omnibox", "mode": "desktop",
                      "settled": outcome.met,
                      "foreground_verified": self._foreground_verified,
                      "text_unknown": self._read_unknown,
                      "partial": True}
            if not outcome.met:
                # Landed search, unmeasured results: partial,
                # never clean empty/blocked research.
                result["settle_error"] = (
                    "search results not observed within 2.5s")
                result["partial"] = True
            if self._read_unknown:
                result["text_error"] = self._last_error
            elif self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"search_web failed: {_typed(exc)}")
            return self._landed_failure(exc, {
                "query": query if isinstance(query, str) else "",
                "text": "", "links": []})

    def read_text(self, max_chars: int = 4000) -> str:
        """Read the visible window via fused perception (UIA text + OCR)."""
        self._begin()
        return self._read_text_impl(max_chars)

    def _read_text_impl(self, max_chars: int = 4000) -> str:
        """read_text without clearing: composite ops keep partials."""
        cap = _clamp_int(max_chars, 4000, 0, 200_000)
        override = self.__dict__.get("read_text")
        if callable(override):
            try:
                text = override(cap)
            except Exception as exc:
                self._read_unknown = True
                self._note_partial(
                    f"read_text failed: {_typed(exc)}")
                return ""
            if not isinstance(text, str):
                self._read_unknown = True
                self._note_partial(
                    "read_text failed: override returned "
                    f"{type(text).__name__}, not str")
                return ""
            if len(text) > cap:
                self._note_partial(
                    f"read_text truncated at {cap} chars")
            self._read_unknown = bool(
                not text[:cap] and self._last_error)
            return text[:cap]
        ws = self._observe_world()
        if ws is None:
            # "" shape kept; _read_unknown/last_error distinguish an
            # unreadable window from a genuinely blank one.
            self._read_unknown = True
            if not self._last_error:
                self._last_error = "read_text failed: perception unavailable"
            return ""
        try:
            from friday.perception.priority import PerceptionResolver
            text = PerceptionResolver().read_text(ws)
            if not isinstance(text, str):
                raise TypeError(
                    f"resolver text is {type(text).__name__}, not str")
        except Exception as exc:
            note = f"read_text resolver failed: {_typed(exc)}"
            logger.warning("%s", note)
            self._note_partial(note)
            try:
                text = ws.all_text
                if not isinstance(text, str):
                    raise TypeError(
                        f"all_text is {type(text).__name__}, not str")
            except Exception as exc2:
                self._note_partial(
                    f"read_text fallback failed: {_typed(exc2)}")
                text = ""
        if isinstance(text, str) and not text.strip():
            # The resolver only reads typed element lists; a
            # fused snapshot whose all_text was observed is
            # known text even when its elements are untyped.
            _all = getattr(ws, "all_text", "")
            if isinstance(_all, str) and _all.strip():
                text = _all
        # Empty text with any partial reason (sensor failure,
        # unverified foreground, resolver failure) is unknown, not
        # a verified-blank window.  Observed text is known text
        # with the partial reason retained on last_error.
        if isinstance(text, str) and len(text) > cap:
            self._note_partial(
                f"read_text truncated at {cap} chars")
        self._read_unknown = bool(
            not (text or "")[:cap] and self._last_error)
        return (text or "")[:cap]

    def current_url(self) -> str:
        """Last verified-foreground navigated URL, else unknown.

        "" with last_error set is unknown (never navigated, stopped,
        or navigated in an unverified window), never a known
        empty current url.
        """
        if self._url_known is True and isinstance(
                self._last_url, str) and self._last_url:
            if self._url_verified is True:
                self._last_error = None
            else:
                self._last_error = (
                    "current_url unverified: navigation foreground "
                    "was unverified")
            return self._last_url
        self._last_error = (
            "current_url unknown: no navigation recorded")
        return ""

    def click(self, text: str) -> Dict[str, Any]:
        """Click an element by visible text, resolved semantic-first (UIA>OCR).

        Uses the fused WorldState + PerceptionResolver so a UI-Automation element
        wins over an OCR region when both match — better than OCR-only. Honest:
        only succeeds if the target is found in perception.
        """
        self._begin()
        try:
            if not isinstance(text, str) or not text.strip() \
                    or len(text) > 500:
                raise TypeError(
                    f"text is {type(text).__name__}, not str")
            import pyautogui
            ws = self._observe_world()
            if ws is None:
                return {"clicked": text, "ok": False,
                        "error": self._last_error or "perception unavailable"}
            from friday.perception.priority import PerceptionResolver
            resolved = PerceptionResolver().find_element(ws, text)
            if resolved is None or resolved.bbox is None:
                error = f"text '{text}' not found in perception"
                if self._last_error:
                    # Absence in a partial snapshot is unknown,
                    # not proof the element is not there.
                    error = f"{error}; {self._last_error}"
                self._last_error = error
                return {"clicked": text, "ok": False, "error": error}
            if getattr(resolved, "enabled", True) is not True \
                    or getattr(resolved, "visible", True) is not True \
                    or getattr(resolved, "is_offscreen", False) \
                    is not False:
                return {"clicked": text, "ok": False,
                        "error": "element disabled/hidden; "
                                 "not clicking"}
            x, y, w, h = resolved.bbox
            if any(_coord(v) is None for v in (x, y, w, h)) \
                    or w <= 0 or h <= 0 or w > 20000 or h > 20000:
                return {"clicked": text, "ok": False,
                        "error": "element geometry unknown"}
            cx, cy = int(x + w // 2), int(y + h // 2)
            if cx < 0 or cy < 0:
                return {"clicked": text, "ok": False,
                        "error": "element geometry unknown"}
            from friday.human.pointer_layout import (
                pyautogui_pointer_return)
            with pyautogui_pointer_return(pyautogui) as _guard:
                _guard.expect((cx, cy))
                pyautogui.click(cx, cy)
                # No settle sleep: dispatch is synchronous and
                # the effect is unverified here; the caller's
                # next observe/verify polls the end state.
            self._url_known = False
            self._url_verified = False
            result = {"clicked": text, "ok": True, "mode": "desktop",
                      "verified": False,
                      "source": resolved.source.value,
                      "coords": [cx, cy],
                      "foreground_verified": self._foreground_verified,
                      "partial": bool(self._last_error)}
            if self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"click failed: {_typed(exc)}")
            return self._landed_failure(exc, {
                "clicked": text if isinstance(text, str) else ""})

    def type_text(self, text: str, selector: Optional[str] = None) -> Dict[str, Any]:
        """Type text into whatever is focused in the active window."""
        self._begin()
        try:
            if not _typeable(text, 100_000):
                raise TypeError(
                    f"text is {type(text).__name__}, not str")
            import pyautogui
            if self._started is not True and not self.start():
                return {"typed": "", "typed_len": len(text), "ok": False,
                        "error": self._last_error
                        or "desktop control unavailable"}
            if not self._ensure_foreground():
                return self._foreground_refusal({"typed": "", "typed_len": len(text)})
            pyautogui.typewrite(text, interval=0.01)
            # No DOM here: a selector cannot be honoured, only
            # disclosed -- never silently claim targeted typing.
            selector_ignored = bool(selector)
            if selector_ignored:
                self._note_partial(
                    "selector ignored: desktop typing goes to the "
                    "focused element")
            result = {"typed": "", "typed_len": len(text), "ok": True, "mode": "desktop",
                      "foreground_verified": self._foreground_verified,
                      "verified": False,
                      "selector_ignored": selector_ignored,
                      "partial": bool(self._last_error)}
            if self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"type_text failed: {_typed(exc)}")
            return self._landed_failure(exc, {
                "typed": "",
                "typed_len": len(text)
                if isinstance(text, str) else 0})

    links_supported = False

    def get_links(self, limit: int = 30) -> List[Dict[str, str]]:
        """No DOM access — cannot enumerate hyperlinks in desktop mode.

        [] here means "unsupported" (links_supported False), never
        "the page has no links".
        """
        self._last_error = (
            "links unsupported by this controller (no DOM access)")
        return []

    # ------------------------------------------------------------------
    # Agentic surface (duck-typed to BrowserController) — lets the generic
    # WebAgent operate the active window over fused perception, no app-specific
    # code. "elements" are fused World Objects (UIA elements ranked above OCR
    # regions) with absolute SCREEN coordinates usable by pyautogui.
    # ------------------------------------------------------------------

    _EDITABLE_CONTROLS = frozenset(
        {"edit", "textbox", "document", "combobox", "input", "textarea"}
    )

    def observe_interactive(self, limit: int = 60) -> Dict[str, Any]:
        """Observe the active window's interactive World Objects (UIA + OCR).

        Returns the same shape as ``BrowserController.observe_interactive`` so the
        WebAgent can reason over it. UI-Automation elements come first (higher
        trust), then OCR regions. Editability is derived from the UIA control type
        (generic), never from application identity.
        """
        self._begin()
        from friday.browser_unknown import _bounded_note
        limit = _clamp_int(limit, 60, 0, 500)
        ws = self._observe_world()
        if ws is None:
            return {"url": self._last_url if self._url_known else "",
                    "title": "", "elements": [],
                    "ok": False,
                    "error": self._last_error or "perception unavailable"}
        elements: List[Dict[str, Any]] = []
        dropped = 0

        def _convert_ui(el):
            if el.bbox is None:
                return None
            cx, cy = el.bbox.center
            if isinstance(cx, bool) or isinstance(cy, bool) \
                    or not isinstance(cx, (int, float)) \
                    or not isinstance(cy, (int, float)):
                # Corrupt centre types are a malformed
                # element, not unknown geometry: dropped and
                # counted, never listed as clickable.
                raise TypeError(
                    "element centre is "
                    f"({type(cx).__name__}, "
                    f"{type(cy).__name__}), not numeric")
            ctype_raw = el.control_type or ""
            if not isinstance(ctype_raw, str):
                raise TypeError(
                    f"control_type is {type(ctype_raw).__name__}, not str")
            text_raw = el.text or ""
            if not isinstance(text_raw, str):
                raise TypeError(
                    f"element text is {type(text_raw).__name__}, not str")
            width = getattr(el.bbox, "width", None)
            height = getattr(el.bbox, "height", None)
            geometry_ok = (
                _coord(cx) is not None and _coord(cy) is not None
                and isinstance(width, (int, float))
                and not isinstance(width, bool)
                and 0 < width <= 20000
                and isinstance(height, (int, float))
                and not isinstance(height, bool)
                and 0 < height <= 20000)
            visible = geometry_ok and cx >= 0 and cy >= 0
            if getattr(el, "visible", None) is not None:
                visible = visible and el.visible is True
            if getattr(el, "is_offscreen", None) is not None:
                visible = visible and el.is_offscreen is False
            selector_raw = el.automation_id or ""
            if not isinstance(selector_raw, str):
                raise TypeError(
                    "automation_id is "
                    f"{type(selector_raw).__name__}, not str")
            from friday.browser_unknown import _bounded_note
            return {
                "index": len(elements),
                "role": ctype_raw or "element",
                "tag": "uia",
                "text": _bounded_note(text_raw, 80),
                "truncated_label": len(text_raw) > 80
                or len(selector_raw) > 300,
                "editable": ctype_raw.lower() in self._EDITABLE_CONTROLS,
                "selector": selector_raw
                if len(selector_raw) <= 300 else "",
                "in_view": visible,
                "x": _coord(cx),
                "y": _coord(cy),
                "confidence": round(float(el.confidence), 2) if isinstance(el.confidence, (int, float)) and not isinstance(el.confidence, bool) and el.confidence == el.confidence and 0 <= el.confidence <= 1 else 0.0,
                "disabled": getattr(el, "enabled", True) is not True,
                "visible": visible,
            }

        try:
            ui_elements = ws.ui_elements
            ocr_regions = ws.ocr_regions
            if not isinstance(ui_elements, (list, tuple)) or \
                    not isinstance(ocr_regions, (list, tuple)):
                raise TypeError(
                    "world state elements unknown: ui_elements is "
                    f"{type(ui_elements).__name__}, ocr_regions is "
                    f"{type(ocr_regions).__name__}")
        except Exception as exc:
            self._note_partial(f"observe failed: {_typed(exc)}")
            return {"url": self._last_url if self._url_known else "",
                    "title": "", "elements": [], "ok": False,
                    "error": self._last_error}
        truncated = len(ui_elements) + len(ocr_regions) > 2000
        if truncated:
            self._note_partial(
                "observe truncated: element scan capped")
        for el in ui_elements[:2000]:
            if len(elements) >= limit:
                truncated = True
                break
            try:
                converted = _convert_ui(el)
            except Exception as exc:
                dropped += 1
                self._note_partial(
                    f"dropped malformed ui element: {_typed(exc)}")
                continue
            if converted is None:
                # No geometry: cannot be clicked, so the element
                # list is partial, not complete.
                dropped += 1
                self._note_partial(
                    "dropped ui element with unknown geometry")
                continue
            elements.append(converted)

        if len(elements) >= limit and ocr_regions:
            truncated = True
        if len(elements) < limit:
            for r in ocr_regions[:2000]:
                if len(elements) >= limit:
                    truncated = True
                    break
                try:
                    text_raw = r.text or ""
                    if not isinstance(text_raw, str):
                        raise TypeError(
                            f"ocr text is {type(text_raw).__name__}, "
                            "not str")
                    text = text_raw.strip()
                    if not text:
                        continue
                    cx, cy = r.bbox.center
                    width = getattr(r.bbox, "width", None)
                    height = getattr(r.bbox, "height", None)
                    visible = (
                        _coord(cx) is not None
                        and _coord(cy) is not None
                        and cx >= 0 and cy >= 0
                        and isinstance(width, (int, float))
                        and not isinstance(width, bool)
                        and 0 < width <= 20000
                        and isinstance(height, (int, float))
                        and not isinstance(height, bool)
                        and 0 < height <= 20000)
                    elements.append({
                        "index": len(elements),
                        "role": "text",
                        "tag": "ocr",
                        "text": _bounded_note(text, 80),
                        "truncated_label": len(text) > 80,
                        "editable": False,
                        "selector": "",
                        "in_view": visible,
                        "visible": visible,
                        "disabled": False,
                        "x": _coord(cx),
                        "y": _coord(cy),
                        "confidence": round(float(r.confidence), 2) if isinstance(r.confidence, (int, float)) and not isinstance(r.confidence, bool) and r.confidence == r.confidence and 0 <= r.confidence <= 1 else 0.0,
                    })
                except Exception as exc:
                    dropped += 1
                    self._note_partial(
                        f"dropped malformed ocr region: {_typed(exc)}")

        title = ""
        if ws.active_window:
            title_raw = getattr(ws.active_window, "title", "")
            if isinstance(title_raw, str):
                if len(title_raw) > 500:
                    self._note_partial("window title truncated")
                from friday.browser_unknown import _bounded_note
                title = _bounded_note(title_raw, 500)
            elif title_raw:
                self._note_partial(
                    "window title unknown: "
                    f"{type(title_raw).__name__}, not str")
        self._observation_counter += 1
        _obs_id = f"obs-{self._observation_counter}"
        self._latest_observation_id = _obs_id
        for _el in elements:
            _el["observation_id"] = _obs_id
            _el["page_url"] = self._last_url if self._url_known else ""
        result = {"observation_id": _obs_id,
                  "url": self._last_url if self._url_known else "",
                  "title": title, "elements": elements,
                  "ok": True, "mode": "desktop",
                  "foreground_verified": self._foreground_verified,
                  "partial": bool(self._last_error or dropped
                                  or truncated),
                  "truncated": truncated,
                  "dropped_elements": dropped}
        if not self._url_known:
            result["url_error"] = (
                "current_url unknown: no navigation recorded")
            result["partial"] = True
        elif not self._url_verified:
            result["url_error"] = (
                "current_url unverified: navigation foreground "
                "was unverified")
            result["partial"] = True
        if self._last_error:
            result["perception_error"] = self._last_error
        return result

    def _stale_identity(self, el):
        obs = el.get("observation_id") if isinstance(el, dict) else None
        if obs is not None and obs != self._latest_observation_id:
            return ("stale element identity: observation "
                    "superseded; re-observe before acting")
        return None

    def click_index(self, index: int, elements: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Click the element at `index` by its screen coordinates."""
        self._begin()
        el = _find_element(index, elements)
        if not el:
            self._last_error = f"no element index {_index_label(index)}"
            return {"ok": False, "error": self._last_error}
        _stale = self._stale_identity(el)
        if _stale:
            self._last_error = _stale
            return {"ok": False, "error": _stale, "stale": True,
                    "clicked_index": index}
        try:
            import pyautogui
            if not self._ensure_foreground():
                return self._foreground_refusal({"clicked_index": index})
            before = self._read_text_impl(1500)
            before_unknown = self._read_unknown
            from friday.human.pointer_layout import (
                pyautogui_pointer_return)
            with pyautogui_pointer_return(pyautogui) as _guard:
                _guard.expect((el["x"], el["y"]))
                pyautogui.click(el["x"], el["y"])
            outcome, after = self._poll_text_changed_stable(
                before, timeout_s=0.6, interval_s=0.1)
            unknown = before_unknown or self._read_unknown
            if unknown and not self._last_error:
                self._last_error = (
                    "changed unknown: perception unavailable")
            self._url_known = False
            self._url_verified = False
            result = {"ok": True, "clicked_index": index,
                      "text": el.get("text", "")[:200]
                      if isinstance(el.get("text"), str) else "",
                      "method": "coords",
                      "changed": (after != before) if not unknown else False,
                      "changed_unknown": unknown,
                      "settle_timed_out": not outcome.stable and not unknown,
                      "stable": outcome.stable,
                      "foreground_verified": self._foreground_verified,
                      "partial": bool(self._last_error)}
            if self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"click_index failed: {_typed(exc)}")
            return self._landed_failure(exc)

    def fill_index(self, index: int, value: str,
                   elements: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Click the field at `index`, clear it, and type `value`."""
        self._begin()
        el = _find_element(index, elements)
        if not el:
            self._last_error = f"no element index {_index_label(index)}"
            return {"ok": False, "error": self._last_error}
        if "editable" in el and el.get("editable") is not True:
            self._last_error = "element not editable; not filling"
            return {"ok": False, "error": self._last_error}
        _stale = self._stale_identity(el)
        if _stale:
            self._last_error = _stale
            return {"ok": False, "error": _stale, "stale": True,
                    "filled_index": index}
        try:
            if not _typeable(value, 100_000):
                raise TypeError(
                    f"value is {type(value).__name__}, not str")
            import pyautogui
            if not self._ensure_foreground():
                return self._foreground_refusal({"filled_index": index})
            from friday.human.pointer_layout import (
                pyautogui_pointer_return)
            with pyautogui_pointer_return(pyautogui) as _guard:
                _guard.expect((el["x"], el["y"]))
                pyautogui.click(el["x"], el["y"])
                time.sleep(0.3)  # focus pacing before select-all
                pyautogui.hotkey("ctrl", "a")
                pyautogui.press("delete")
                pyautogui.typewrite(value, interval=0.02)
            # Poll for the landed value within the old 0.3s
            # settle; verified below is from observed text only.
            outcome, landed = self._poll_text(
                lambda t: (not value.strip()
                           or value[:20].lower() in t.lower()),
                timeout_s=0.3, interval_s=0.05)
            # Empty value: page text cannot prove the field was
            # cleared, so verified stays False (poll14) instead
            # of fabricating success from an empty substring.
            # Case-sensitive: a case-mangled password/code is
            # not the value that was typed.
            verified = (
                landed.strip() == value.strip()
                or (len(value.strip()) >= 4
                    and value[:20] in landed)
                if value.strip() else False)
            # landed is observed text around the match, never the
            # intended value echoed back as if observed.
            excerpt = ""
            if verified and value.strip():
                pos = landed.find(value[:20])
                excerpt = landed[max(0, pos - 10):pos + 70] if pos >= 0 else ""
                if _secret_label(el):
                    excerpt = "[redacted]"
                else:
                    from friday.browser_unknown import _bounded_note
                    excerpt = _bounded_note(excerpt, 80)
            if not verified and not self._read_unknown:
                self._note_partial(
                    "fill unverified: landed value not observed"
                    if value.strip() else
                    "fill unverified: cleared state not "
                    "observable in page text")
            result = {"ok": True, "filled_index": index,
                      "value": "", "value_len": len(value), "method": "coords",
                      "verified": verified, "landed": excerpt,
                      # Poll timeout is typed, never read as a
                      # settled fill (poll14).
                      "settle_timed_out": outcome.timed_out,
                      "foreground_verified": self._foreground_verified,
                      "partial": bool(self._last_error)}
            if self._read_unknown:
                result["verify_error"] = self._last_error
            elif self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"fill_index failed: {_typed(exc)}")
            return self._landed_failure(exc)

    def scroll(self, direction: str = "down", amount: int = 600) -> Dict[str, Any]:
        """Scroll the active window via the mouse wheel / Home-End keys."""
        self._begin()
        try:
            if direction not in ("down", "up", "top", "bottom"):
                raise ValueError(
                    "scroll direction unknown: " + (
                        direction[:50]
                        if isinstance(direction, str)
                        else type(direction).__name__))
            if isinstance(amount, bool) or not isinstance(
                    amount, (int, float)) or amount != amount or \
                    amount in (float("inf"), float("-inf")) or amount < 0:
                raise ValueError("scroll amount unknown")
            amount = int(min(amount, 100_000))
            import pyautogui
            if not self._ensure_foreground():
                return self._foreground_refusal({"direction": direction})
            before = self._read_text_impl(1500)
            before_unknown = self._read_unknown
            if direction in ("top", "bottom"):
                pyautogui.press("end" if direction == "bottom" else "home")
            else:
                pyautogui.scroll(-amount if direction == "down" else amount)
            outcome, after = self._poll_text_changed_stable(
                before, timeout_s=0.5, interval_s=0.1)
            unknown = before_unknown or self._read_unknown
            if unknown and not self._last_error:
                self._last_error = (
                    "scrolled unknown: perception unavailable")
            result = {"ok": True, "direction": direction,
                      "scrolled": (after != before) if not unknown else False,
                      "scrolled_unknown": unknown,
                      "settle_timed_out": not outcome.stable and not unknown,
                      "stable": outcome.stable,
                      "foreground_verified": self._foreground_verified,
                      "partial": bool(self._last_error)}
            if self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"scroll failed: {_typed(exc)}")
            return self._landed_failure(exc)

    def press(self, key: str) -> Dict[str, Any]:
        """Press a key or combo (e.g. 'enter', 'ctrl+l') in the active window."""
        self._begin()
        try:
            if not _typeable(key, 100) or not key.strip() or any(
                    not part.strip() for part in key.split("+")):
                raise TypeError(f"key is {type(key).__name__}, not str")
            import pyautogui
            if self._started is not True and not self.start():
                return {"ok": False, "key": key,
                        "error": self._last_error
                        or "desktop control unavailable"}
            if not self._ensure_foreground():
                return self._foreground_refusal({"key": key})
            if "+" in key:
                pyautogui.hotkey(*[k.strip() for k in key.split("+")])
            else:
                pyautogui.press(key)
            # No settle sleep: dispatch synchronous, effect
            # unverified here, caller verify polls end state.
            self._url_known = False
            self._url_verified = False
            result = {"ok": True, "key": key, "verified": False,
                      "foreground_verified": self._foreground_verified,
                      "partial": bool(self._last_error)}
            if self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"press failed: {_typed(exc)}")
            return self._landed_failure(exc)

    def screenshot_image(self):
        """Return a Screenshot (PIL image) for the vision fallback."""
        self._begin()
        try:
            if self._screen is None:
                from friday.perception.screen import ScreenCapture
                self._screen = ScreenCapture()
            shot = self._screen.grab()
            # Explicit image=None / corrupt dimensions are
            # unknown; a bare legacy handle is preserved.
            bad = not shot or (hasattr(shot, "image")
                               and shot.image is None) or \
                (hasattr(shot, "image") and not hasattr(
                    shot.image, "size"))
            for dim in ("width", "height"):
                if shot and hasattr(shot, dim):
                    value = getattr(shot, dim)
                    if type(value) is not int or \
                            not (0 < value <= 16384):
                        bad = True
            if bad:
                self._last_error = (
                    "screenshot failed: capture returned no image")
                return None
            return shot
        except Exception as exc:
            self._last_error = f"screenshot failed: {_typed(exc)}"
            logger.warning("%s", self._last_error)
            return None

    def viewport_size(self) -> Dict[str, int]:
        """Return the active window's pixel size (for vision coord scaling)."""
        self._begin()
        try:
            import pyautogui
            # Measure the window that is active NOW: a captured
            # window's stale size must not scale vision clicks
            # after focus moved, and a raising probe is
            # unknown, never the captured size by default.
            _probe = getattr(pyautogui, "getActiveWindow", None)
            win = _probe() if callable(_probe) else self._window
            if win is None:
                win = self._window
            if win is None:
                raise ValueError("no active window")
            raw_w = getattr(win, "width", 0) or 0
            raw_h = getattr(win, "height", 0) or 0
            if isinstance(raw_w, bool) or isinstance(raw_h, bool):
                raise ValueError(
                    f"window size unknown: {raw_w!r}x{raw_h!r}")
            width = _coord(raw_w)
            height = _coord(raw_h)
            if width is None or height is None or width <= 0 \
                    or height <= 0 or width > 20000 \
                    or height > 20000:
                raise ValueError("window size unknown")
            return {"width": width, "height": height,
                    "device_pixel_ratio": 1.0, "ok": True,
                    "estimated": False, "partial": True,
                    "perception_error":
                        "device_pixel_ratio unknown"}
        except Exception as exc:
            # 1280x800 kept for shape compatibility only; flagged so it
            # is not silently used to scale click coordinates.
            self._last_error = f"viewport_size unknown: {_typed(exc)}"
            logger.warning("%s", self._last_error)
            return {"width": 1280, "height": 800,
                    "device_pixel_ratio": 1.0, "ok": False,
                    "estimated": True, "error": self._last_error}

    def click_xy(self, x: int, y: int) -> Dict[str, Any]:
        """Click at absolute screen coordinates (vision fallback target)."""
        self._begin()
        if _coord(x) is None or _coord(y) is None \
                or _coord(x) < 0 or _coord(y) < 0:
            self._last_error = "click coordinates unknown"
            return {"ok": False, "error": self._last_error}
        x, y = _coord(x), _coord(y)
        try:
            import pyautogui
            if not self._ensure_foreground():
                return self._foreground_refusal({"x": int(x), "y": int(y)})
            before = self._read_text_impl(1500)
            before_unknown = self._read_unknown
            from friday.human.pointer_layout import (
                pyautogui_pointer_return)
            with pyautogui_pointer_return(pyautogui) as _guard:
                _guard.expect((int(x), int(y)))
                pyautogui.click(int(x), int(y))
            outcome, after = self._poll_text_changed_stable(
                before, timeout_s=0.5, interval_s=0.1)
            unknown = before_unknown or self._read_unknown
            if unknown and not self._last_error:
                self._last_error = (
                    "changed unknown: perception unavailable")
            self._url_known = False
            self._url_verified = False
            result = {"ok": True, "x": int(x), "y": int(y),
                      "changed": (after != before) if not unknown else False,
                      "changed_unknown": unknown,
                      "settle_timed_out": not outcome.stable and not unknown,
                      "stable": outcome.stable,
                      "foreground_verified": self._foreground_verified,
                      "partial": bool(self._last_error)}
            if self._last_error:
                result["perception_error"] = self._last_error
            return result
        except Exception as exc:
            self._note_partial(f"click_xy failed: {_typed(exc)}")
            return self._landed_failure(exc)
