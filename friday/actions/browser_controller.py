"""Browser Controller — persistent session on the user's REAL Chrome.

Never Chromium: this controller attaches to the running real Chrome
(auto-connect / verified CDP endpoint) or launches the installed
Google Chrome (channel="chrome") on the primary/selected profile.
The dedicated JARVIS profile is used only when explicitly opted in
and is labelled as such. A failure is a loud refusal, never a fresh
Chromium faking the user's logged-in session.

THE FIX for cross-step browser failures: Playwright objects are bound to
the event loop that created them. Spawning a new asyncio loop per step
(via asyncio.run in a thread pool) kills the connection from prior steps.

This controller runs ONE event loop in ONE background thread for the
ENTIRE session. The Playwright browser + page stay alive across all steps.
Every browser operation is submitted to that single loop.

This makes multi-step browser tasks actually work end-to-end.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from concurrent.futures import Future
from typing import Any, Dict, List, Optional
from friday.dom_settle import settle_page
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


def _typed(exc: BaseException) -> str:
    """Type-qualified error; str(exc) alone erases empty-message failures."""
    return exc_note(exc)


def _valid_port(value) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1024 <= value <= 65535 else None


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(number, hi))


def _coord(value) -> Optional[int]:
    """Finite, bounded pixel coordinate or None (never JS text)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    import math
    if abs(value) > 100_000 or (isinstance(value, float)
            and not math.isfinite(value)):
        return None
    return int(value)


def _typed_text(value) -> str:
    from friday.browser_unknown import _bounded_note
    return _bounded_note(value, 500) if value else \
        "unknown launch failure"


def _index_label(index) -> str:
    """Bounded index for errors: a huge int must not hang or
    raise on string conversion."""
    return str(index) if type(index) is int and \
        abs(index) <= 1_000_000_000 else "<index>"


_SECRET_LABEL_WORDS = (
    "password", "passwd", "pwd", "passphrase", "passcode",
    "otp", "secret", "token", "api key", "apikey", "cvv",
    "one time", "verification", "auth code", "card number",
    "security code", "ssn", "aadhaar", "iban", "routing",
    "security answer", "private key", "seed phrase",
    "recovery code", "mnemonic", "cc number", "cc csc",
    "current password", "new password")


def _secret_label(el) -> bool:
    """Secret-field identity from label fields, normalised:
    camelCase/snake/kebab spellings and a secret word past an
    arbitrary prefix cap are the same field."""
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
        # Chunked scan with overlap bounds the copy while a
        # secret word anywhere in the label still counts.
        for start in range(0, len(value), 4000):
            chunk = value[start:start + 4000 + 64]
            norm = _re.sub(
                r"(?<=[a-z0-9])(?=[A-Z])", " ", chunk)
            norm = _re.sub(r"[^a-zA-Z0-9]+", " ", norm).lower()
            if any(w in norm for w in _SECRET_LABEL_WORDS) or \
                    _re.search(r"(?<![a-z])pin(?![a-z])", norm):
                return True
    return False


def _landed_failure(error, **extra):
    """Mutating-op failure: dispatch may have landed before
    the exception, so a blind retry could duplicate it."""
    out = {"ok": False, "error": error,
           "landed_unknown": True, "do_not_retry": True}
    out.update(extra)
    return out


def _find_element(index, elements):
    """Unique element for exact int index, else None.

    Duplicate indexes, bool/float identity, and non-list
    containers are ambiguous/unknown, never first-match.
    """
    if isinstance(index, bool) or not isinstance(index, int) \
            or index < 0 or not isinstance(elements, list) \
            or len(elements) > 500:
        # Duplicate past the scan cap = unknown identity.
        return None
    matches = [e for e in elements[:500]
               if isinstance(e, dict)
               and type(e.get("index")) is int
               and e.get("index") == index]
    return matches[0] if len(matches) == 1 else None


def _element_blocked(el) -> bool:
    """Explicitly disabled/hidden: coordinate fallback must
    not click what the locator refused as unactionable."""
    return ("disabled" in el and el.get("disabled") is not False) \
        or ("aria-disabled" in el and el.get("aria-disabled")
            not in (False, "false")) \
        or ("hidden" in el and el.get("hidden")
            not in (False, "false")) \
        or ("aria-hidden" in el and el.get("aria-hidden")
            not in (False, "false")) \
        or ("inert" in el and el.get("inert")
            not in (False, "false")) \
        or ("visible" in el and el.get("visible") is not True)


def _landed_echo(landed, el) -> str:
    """Observed landed value, withheld for secret fields."""
    if not isinstance(landed, str):
        return ""
    if _secret_label(el):
        return "[redacted]"
    from friday.browser_unknown import _bounded_note
    return _bounded_note(landed, 80)


def _echo_len(value) -> int:
    return len(value) if isinstance(value, str) else 0


async def _locator_count(base):
    """(locator, count) counting the BASE locator.

    Playwright's ``.first`` narrows count() to <=1, defeating
    ambiguity checks; count the un-narrowed locator first.
    Legacy fakes exposing count only on ``.first`` keep working.
    """
    count_fn = getattr(base, "count", None)
    if callable(count_fn):
        count = await count_fn()
        first = getattr(base, "first", base)
        return first, count
    first = getattr(base, "first", base)
    count = await first.count()
    return first, count


class BrowserController:
    """Persistent browser session running on a dedicated event loop thread.

    Usage:
        controller = BrowserController()
        controller.start()  # spawns the loop thread + connects Playwright

        controller.navigate("https://instagram.com")   # blocking, returns dict
        text = controller.read_text()                   # same live page
        controller.click("Messages")                    # same live page
        links = controller.get_links()

        controller.stop()
    """

    def __init__(
        self,
        chrome_user_data_dir: Optional[str] = None,
        remote_debug_port: Optional[int] = None,
        require_real_chrome: bool = True,
        *,
        profile_directory: Optional[str] = None,
        profile_selection=None,
        profile_settings: Optional[Dict[str, Any]] = None,
        dedicated_fallback_explicit: bool = False,
        launch_real_profile_if_needed: bool = True,
        verify_fn=None,
        trusted_cdp_port: Optional[int] = None,
    ) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._started = False
        self._chrome_user_data_dir = chrome_user_data_dir
        self._remote_debug_port = remote_debug_port
        self._profile_directory = profile_directory
        self._profile_selection = profile_selection
        self._profile_settings = profile_settings
        # Real Chrome is mandatory. require_real_chrome=False is a
        # legacy spelling that no longer means "fresh Chromium": it
        # still refuses Chromium and only the explicit dedicated
        # fallback flag may substitute the profile.
        self._require_real_chrome = True
        # Only True opts in; "false"/1 from corrupt settings never
        # substitutes the dedicated profile or launches blind.
        self._dedicated_fallback_explicit = \
            dedicated_fallback_explicit is True
        self._launch_real_profile_if_needed = \
            launch_real_profile_if_needed is True
        self._verify_fn = verify_fn
        self._lifecycle_lock = threading.Lock()
        self._dialog_pages: list = []
        # Provenance proved by ensure_chrome_debug (it launched
        # that Chrome or auto-connect matched the profile).
        # A string port ("9222@evil") must never be interpolated
        # into an endpoint URL; invalid provenance is dropped.
        self._trusted_cdp_port = _valid_port(trusted_cdp_port)
        self._remote_debug_port = _valid_port(remote_debug_port)
        # cdp_real_profile | autoconnect_real_profile |
        # launch_real_profile | cdp_dedicated_fallback | None
        self._connection_mode: Optional[str] = None
        self._profile_label: str = ""
        self._last_dialog: Optional[dict] = None
        self._error: Optional[str] = None
        # Tab adoption provenance: True when the active page is a
        # tab the user already had open in their real profile.
        self._adopted_existing_tab = False
        self._adopted_url = ""
        self._resolver = None  # injectable for hermetic tests
        self._read_truncated = False

    @property
    def available(self) -> bool:
        return self._started is True and self._page is not None

    @property
    def connection_mode(self) -> Optional[str]:
        """cdp/autoconnect/launch on the real profile, or the
        explicitly labelled cdp_dedicated_fallback."""
        return self._connection_mode

    @property
    def profile_label(self) -> str:
        return self._profile_label

    @property
    def is_dedicated_fallback(self) -> bool:
        return self._connection_mode == "cdp_dedicated_fallback"

    @property
    def is_real_chrome(self) -> bool:
        """True when attached to real Google Chrome (never Chromium),
        including the labelled dedicated fallback profile."""
        return self._connection_mode in (
            "cdp_real_profile", "autoconnect_real_profile",
            "launch_real_profile", "cdp_dedicated_fallback")

    @property
    def is_real_chrome_profile(self) -> bool:
        """True only on the user's primary/selected real profile."""
        return self._connection_mode in (
            "cdp_real_profile", "autoconnect_real_profile",
            "launch_real_profile")

    def status_view(self) -> Dict[str, Any]:
        from friday.browser_unknown import _bounded_note
        return {
            "connection_mode": self._connection_mode
            if self.is_real_chrome else None,
            "profile_label": _bounded_note(
                self._profile_label, 500),
            "is_real_chrome": self.is_real_chrome,
            "is_real_chrome_profile": self.is_real_chrome_profile,
            "is_dedicated_fallback": self.is_dedicated_fallback,
            "adopted_existing_tab": self._adopted_existing_tab is True,
            "adopted_url": _bounded_note(self._adopted_url, 500),
            "never_chromium": self.is_real_chrome,
            "error": _bounded_note(self._error, 1000)
            if self._error else None,
        }

    @property
    def last_error(self) -> Optional[str]:
        """Failure/partial-unknown of the most recent operation.

        Clean success clears it, a failure sets a typed reason, and a
        partial success (landed but settle/verify/title/... unknown)
        retains a typed partial reason.  No-op start/stop do not
        clear it: they addressed nothing, so erasing the diagnostic
        would make an unaddressed failure look clean.
        """
        return self._error

    def start(self) -> bool:
        """Start the dedicated event loop thread and connect Playwright."""
        # Single-flight: two concurrent starts must not spawn two
        # loop threads / two attaches racing for the same profile.
        with self._lifecycle_lock:
            return self._start_locked()

    def _start_locked(self) -> bool:
        if self._started is True:
            return True  # no-op: last_error is left as recorded

        # HARD SAFETY: never launch/connect a browser in dry-run mode (tests).
        import os
        if os.environ.get("FRIDAY_DRY_RUN", "0").strip().lower() \
                in ("1", "true", "yes", "on"):
            self._error = "dry-run: browser launch suppressed"
            return False

        if self._loop is not None or self._thread is not None:
            # A stale loop from a failed/corrupt prior start
            # must not be orphaned by overwriting the refs.
            self._shutdown_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

        # Wait for loop to be ready
        for _attempt in range(50):
            if self._loop is not None:
                break
            if _attempt + 1 < 50:
                time.sleep(0.05)  # poll interval

        if self._loop is None:
            self._error = "Event loop failed to start"
            cleanup = self._shutdown_loop()
            if cleanup:
                self._error = f"{self._error}; {cleanup}"
            return False

        # Connect Playwright on the loop.  Clear any stale error
        # first so a clean connect ends clean, while a partial
        # recorded during connect (dialog attach, tab adoption)
        # is retained instead of being erased by the success.
        self._error = None
        try:
            fut = asyncio.run_coroutine_threadsafe(self._connect(), self._loop)
            fut.result(timeout=30)
            self._started = True
            return True
        except Exception as exc:
            self._error = f"Playwright connection failed: {_typed(exc)}"
            # A failed connect must not leak the loop thread (a retry
            # would overwrite _loop/_thread and orphan this one) nor a
            # half-attached Playwright driver.
            cleanup = self._shutdown_loop()
            if cleanup:
                self._error = f"{self._error}; {cleanup}"
            return False

    def _shutdown_loop(self) -> Optional[str]:
        """Stop Playwright driver + loop thread; return typed error or None.

        Never closes the browser/context: on the real profile that would
        close the user's own Chrome. playwright.stop() only disconnects
        the driver. References are cleared even on failure so a later
        start() cannot reuse a dead page/loop.
        """
        error: Optional[str] = None
        loop, thread = self._loop, self._thread
        if loop is not None and self._playwright is not None:
            async def _cleanup():
                await self._playwright.stop()
            try:
                fut = asyncio.run_coroutine_threadsafe(_cleanup(), loop)
                fut.result(timeout=10)
            except Exception as exc:
                error = f"playwright stop failed: {_typed(exc)}"
                logger.warning("browser cleanup: %s", exc_note(error))
        if loop is not None:
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception as exc:
                error = error or f"loop stop failed: {_typed(exc)}"
                logger.warning("browser cleanup: %s", exc_note(error))
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
            if thread.is_alive():
                error = error or "browser loop thread did not stop"
                logger.warning("browser cleanup: %s", exc_note(error))
        self._started = False
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self._loop = None
        self._thread = None
        self._connection_mode = None
        # Stale identity must not survive shutdown: a later
        # status read would label a dead session with the old
        # profile/tab/dialog.
        self._profile_label = ""
        self._adopted_existing_tab = False
        self._adopted_url = ""
        self._last_dialog = None
        self._dialog_pages = []
        self._read_truncated = False
        return error

    def _run_loop(self) -> None:
        """Run the dedicated event loop forever in this thread."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _resolve_selection(self):
        from friday.actions.chrome_profiles import (
            ChromeProfileSelection, discover_profiles,
            primary_profile, resolve_profile,
            selection_from_settings)
        if self._profile_selection is not None:
            return self._profile_selection
        if self._profile_settings is not None:
            return selection_from_settings(
                self._profile_settings,
                user_data_dir=self._chrome_user_data_dir)
        if self._dedicated_fallback_explicit:
            from friday.actions.chrome_launcher import \
                _debug_profile_dir
            udd_is_dedicated = bool(
                self._chrome_user_data_dir) and (
                os.path.normcase(os.path.abspath(
                    self._chrome_user_data_dir)) ==
                os.path.normcase(os.path.abspath(
                    _debug_profile_dir())))
            if not self._profile_directory or udd_is_dedicated:
                # "Default" inside the dedicated dir is the
                # dedicated profile, never a real profile.
                return ChromeProfileSelection(
                    mode="dedicated_fallback",
                    explicit_fallback=True)
        profiles = discover_profiles(self._chrome_user_data_dir)
        udd = self._chrome_user_data_dir or (
            profiles[0].user_data_dir if profiles else None)
        if self._profile_directory:
            profile = resolve_profile(
                self._profile_directory, profiles=profiles)
            if profile is None:
                from friday.actions.chrome_profiles import (
                    ChromeProfileError)
                raise ChromeProfileError(
                    f"Chrome profile {self._profile_directory!r} "
                    "was not found in your real Chrome; refusing "
                    "to substitute another profile or Chromium.")
            return ChromeProfileSelection(
                mode="primary" if profile.is_primary else "selected",
                profile=profile, user_data_dir=udd)
        return ChromeProfileSelection(
            mode="primary", profile=primary_profile(profiles=profiles),
            user_data_dir=udd)

    async def _attach_cdp(self, endpoint: str, mode: str,
                          label: str) -> None:
        """Attach via Playwright's connect_over_cdp API naming; the
        endpoint is verified real Chrome first, never Chromium."""
        from friday.actions.chrome_profiles import (
            ChromeProfileError, verify_cdp_is_real_chrome)
        # Exact loopback shape regardless of verifier: an
        # injected/corrupt verifier must not authorise an
        # evil endpoint.
        import re as _re
        if not isinstance(endpoint, str) or not _re.fullmatch(
                r"http://(127\.0\.0\.1|\[::1\]):"
                r"([0-9]{4,5})/?", endpoint) or not (
                1024 <= int(endpoint.rstrip("/").rsplit(":", 1)[1])
                <= 65535):
            raise ChromeProfileError(
                "CDP endpoint is not an exact loopback endpoint; "
                "not attaching.")
        verify = self._verify_fn or verify_cdp_is_real_chrome
        verdict = verify(endpoint)
        # Only an explicit is_real_chrome:True verdict (the real
        # verifier's shape) authorises attach: 1/"false"/None/
        # {}/{"ok": True} are unknown identity, never proof.
        if not (isinstance(verdict, dict)
                and verdict.get("is_real_chrome") is True
                and ("ok" not in verdict
                     or verdict.get("ok") is True)
                and ("never_chromium" not in verdict
                     or verdict.get("never_chromium") is True)
                and ("success" not in verdict
                     or verdict.get("success") is True)
                and ("truncated" not in verdict
                     or verdict.get("truncated") is False)
                and verdict.get("error") in (None, "")
                and not verdict.get("errors")
                and verdict.get("failed") in (None, False)
                and verdict.get("failure") in (None, False)
                and verdict.get("complete") in (None, True)
                and verdict.get("error_code") in (None, 0, "0", "")
                and verdict.get("exit_code") in (None, 0, "0", "")
                and not (isinstance(verdict.get("status"), str)
                         and verdict.get("status").strip().lower()
                         in ("failed", "failure", "error",
                             "unknown", "partial", "refused",
                             "blocked"))
                and not ("status" in verdict and not isinstance(
                    verdict.get("status"), str))):
            from friday.actions.chrome_profiles import ChromeProfileError
            raise ChromeProfileError(
                "CDP endpoint verification refused the endpoint; "
                "not attaching.")
        self._browser = await \
            self._playwright.chromium.connect_over_cdp(endpoint)
        contexts = getattr(self._browser, "contexts", None)
        if isinstance(contexts, (list, tuple)) and len(contexts) > 1:
            # Multiple contexts: first-match could be another
            # profile's session mislabelled as the selected one.
            from friday.actions.chrome_profiles import \
                ChromeProfileError
            raise ChromeProfileError(
                "Verified Chrome endpoint exposes multiple "
                "browser contexts; refusing to guess which is "
                "your selected profile.")
        if not isinstance(contexts, (list, tuple)) or not contexts:
            # A fresh new_context() is NOT the user's logged-in
            # profile context; creating one and labelling it the
            # real profile is exactly the fake-session failure
            # this controller exists to prevent. Refuse loudly.
            from friday.actions.chrome_profiles import \
                ChromeProfileError
            raise ChromeProfileError(
                "Verified Chrome endpoint exposes no browser "
                "context; refusing to create a fresh context and "
                "label it as your real profile.")
        self._context = contexts[0]
        self._page = await self._adopt_user_tab(self._context)
        self._connection_mode = mode
        self._profile_label = label
        logger.info("Browser attached: %s via %s", label, mode)
        # No webdriver/stealth patching: real profile + human
        # lane for challenges is the legitimate path.

    async def _connect(self) -> None:
        """Attach to real Chrome: auto-connect, verified CDP, launch
        the installed Chrome on the selected profile, or (only when
        explicitly opted in) the labelled dedicated fallback.
        Anything else raises; Chromium is never launched."""
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            # Playwright is bundled in the frozen sidecar
            # (packaging/jarvis-daemon.spec collect_all), so a
            # missing import means a broken install; say so
            # plainly instead of a bare ModuleNotFoundError.
            raise RuntimeError(
                "playwright not installed; CDP browser lane "
                "unavailable, desktop GUI lane unaffected") from exc
        from friday.actions.chrome_profiles import (
            DEDICATED_LABEL, ChromeProfileError,
            devtools_active_port, playwright_real_chrome_kwargs)

        selection = self._resolve_selection()
        self._profile_label = selection.label
        self._playwright = await async_playwright().start()
        errors: List[str] = []

        if selection.is_dedicated_fallback:
            if not (selection.explicit_fallback is True
                    or self._dedicated_fallback_explicit):
                raise ChromeProfileError(
                    f"{DEDICATED_LABEL} requires explicit opt-in; "
                    "refusing.")
            await self._connect_dedicated()
        else:
            # 1. Auto-connect to the running real Chrome.
            auto = devtools_active_port(selection.user_data_dir) \
                if selection.user_data_dir else None
            endpoints = []
            if auto:
                endpoints.append(
                    (auto["endpoint"], "autoconnect_real_profile"))
            if self._trusted_cdp_port:
                endpoints.append(
                    (f"http://127.0.0.1:{self._trusted_cdp_port}",
                     "cdp_real_profile"))
            attached = False
            for endpoint, mode in endpoints:
                try:
                    await self._attach_cdp(
                        endpoint, mode, selection.label)
                    attached = True
                    break
                except Exception as exc:
                    errors.append(f"{endpoint}: {_typed(exc)}")
            # 2. Launch installed real Chrome on the selected
            #    profile (channel="chrome", never bundled Chromium).
            if not attached and self._launch_real_profile_if_needed:
                try:
                    kwargs = playwright_real_chrome_kwargs(selection)
                    self._context = await self._playwright.chromium \
                        .launch_persistent_context(**kwargs)
                    self._browser = self._context.browser
                    self._page = await self._adopt_user_tab(
                        self._context)
                    self._connection_mode = "launch_real_profile"
                    self._profile_label = selection.label
                    logger.info("Browser launched: %s",
                                selection.label)
                    attached = True
                except Exception as exc:
                    errors.append(f"launch real Chrome: {_typed(exc)}")
            # 3. Dedicated fallback only on explicit opt-in.
            if not attached and self._dedicated_fallback_explicit:
                await self._connect_dedicated()
                attached = True
            if not attached:
                raise ChromeProfileError(
                    "Cannot connect to your real Chrome "
                    f"({selection.label}). " + " | ".join(errors)
                    + " Allow remote debugging at "
                    "chrome://inspect/#remote-debugging for "
                    "auto-connect, select your primary profile in "
                    "Settings, or explicitly choose the dedicated "
                    "JARVIS profile fallback. JARVIS will not "
                    "launch Chromium instead.")

        self._context.on("page", self._on_new_page)
        self._attach_dialog_handler(self._page)

    async def _connect_dedicated(self) -> None:
        from friday.actions.chrome_launcher import (
            ensure_chrome_debug)
        from friday.actions.chrome_profiles import DEDICATED_LABEL
        logger.warning("Using %s (explicit fallback)",
                       DEDICATED_LABEL)
        launch = ensure_chrome_debug(
            port=self._remote_debug_port, force_dedicated=True,
            explicit_dedicated_fallback=True,
            verify_fn=self._verify_fn)
        if getattr(launch, "ok", None) is not True:
            raise RuntimeError(
                f"{DEDICATED_LABEL} could not start: "
                f"{_typed_text(getattr(launch, 'error', None))}")
        port = _valid_port(getattr(launch, "port", None))
        if port is None:
            raise RuntimeError(
                f"{DEDICATED_LABEL} launch port unknown; refusing")
        await self._attach_cdp(
            f"http://127.0.0.1:{port}",
            "cdp_dedicated_fallback", DEDICATED_LABEL)

    async def _adopt_user_tab(self, context):
        """Adopt the user's existing tab in their real profile.

        Preference: focused+visible real page, then any visible
        real page, then the most recent real page, then a blank
        tab. Only when the profile has NO tab at all is a new tab
        opened -- inside the same real-profile context, never a
        fresh context/browser. Internal chrome:// pages are
        never adopted as the working tab.
        """
        raw_pages = getattr(context, "pages", None)
        pages = list(raw_pages)[:100] \
            if isinstance(raw_pages, (list, tuple)) else []
        _pages_truncated = isinstance(raw_pages, (list, tuple)) \
            and len(raw_pages) > 100

        def _page_url(pg):
            try:
                url = pg.url
            except Exception:
                return ""
            return url if isinstance(url, str) else ""

        def _is_internal(url):
            u = url.strip().lower()
            return u.startswith((
                "chrome://", "chrome-extension://", "devtools://",
                "chrome-untrusted://", "view-source:", "about:",
                "data:", "javascript:", "file:")) \
                and u != "about:blank"

        real = [pg for pg in pages
                if _page_url(pg) and _page_url(pg) != "about:blank"
                and not _is_internal(_page_url(pg))]
        chosen = None
        visibility_unknown = []
        if _pages_truncated:
            visibility_unknown.append(
                "tab list truncated at 100; adoption partial")
        for want_focus in (True, False):
            for page in reversed(real):
                try:
                    state = await page.evaluate(
                        "() => ({vis: document.visibilityState,"
                        " focus: document.hasFocus()})")
                except Exception as exc:
                    note = f"tab visibility unknown: {_typed(exc)}"
                    visibility_unknown.append(note)
                    logger.warning("%s", note)
                    continue
                if not isinstance(state, dict):
                    visibility_unknown.append(
                        "tab visibility unknown: state is "
                        f"{type(state).__name__}, not dict")
                    continue
                if state.get("vis") != "visible":
                    continue
                if want_focus and state.get("focus") is not True:
                    continue
                chosen = page
                break
            if chosen is not None:
                break
        if chosen is None and real:
            chosen = real[-1]
        if chosen is None and pages:
            # A blank tab may be adopted; an internal page
            # (chrome://settings etc.) never becomes the
            # working tab -- open a fresh tab in-profile.
            blanks = [pg for pg in pages
                      if _page_url(pg) in ("", "about:blank")]
            chosen = blanks[-1] if blanks else None
        self._adopted_existing_tab = chosen is not None
        if chosen is None:
            chosen = await context.new_page()
        try:
            self._adopted_url = getattr(chosen, "url", "") or ""
        except Exception as exc:
            self._adopted_url = ""
            visibility_unknown.append(
                f"adopted tab url unknown: {_typed(exc)}")
        if visibility_unknown:
            # A tab was adopted, but the preference scan could not
            # measure every tab: partial, not a clean adoption.
            # Sub-step: set only; start() retains it, the next
            # clean top-level operation clears it.
            from friday.browser_unknown import _bounded_note
            self._error = _bounded_note(
                "partial: " + "; ".join(
                    dict.fromkeys(visibility_unknown)), 1500)
            logger.warning("%s", self._error)
        return chosen

    def _on_new_page(self, page) -> None:
        """A new tab/popup opened. Adopt it ONLY when it was
        opened by our active page (target=_blank flow) or our
        page is gone; a tab the user opened themselves must not
        hijack the agent's working tab mid-task."""
        self._attach_dialog_handler(page)
        current = self._page
        if current is None:
            self._page = page
            return
        try:
            import asyncio as _asyncio
            loop = _asyncio.get_running_loop()
        except RuntimeError as exc:
            # Cannot schedule adoption check: keep current tab (fail-closed,
            # no hijack) but make the unknown observable.
            self._error = f"new-tab adoption check unscheduled: {_typed(exc)}"
            logger.warning("%s", self._error)
            return
        async def _maybe_adopt():
            unknown = []
            try:
                opener = await page.opener()
            except Exception as exc:
                opener = None
                unknown.append(f"new-tab opener unknown: {_typed(exc)}")
            try:
                current_gone = current.is_closed()
            except Exception as exc:
                current_gone = False
                unknown.append(
                    f"current-tab closed-state unknown: {_typed(exc)}")
            if unknown:
                # Fail-closed (no hijack on unknown provenance),
                # but the unknown is recorded, never clean.
                self._error = "partial: " + "; ".join(unknown)
                logger.warning("%s", self._error)
            if opener is current or current_gone is True:
                self._page = page
        loop.create_task(_maybe_adopt())

    def _attach_dialog_handler(self, page) -> None:
        """Auto-handle native dialogs (alert/confirm/beforeunload) so they don't
        block automation. Accepts by default; records the message."""
        async def _on_dialog(dialog):
            from friday.browser_unknown import _bounded_note
            try:
                dtype = getattr(dialog, "type", "")
                dmsg = getattr(dialog, "message", "")
            except Exception as exc:  # noqa: BLE001
                dtype, dmsg = "", _typed(exc)
            record = {"type": _bounded_note(dtype, 50),
                      "message": _bounded_note(dmsg, 500),
                      "handled": False}
            self._last_dialog = record
            try:
                await dialog.accept()
                record["handled"] = True
                # Do not clear an unrelated prior error: a
                # handled dialog addressed only itself.  It
                # does clear its own earlier partial, though:
                # that reason has now been superseded by a
                # cleanly handled dialog.
                if isinstance(self._error, str) and \
                        self._error.startswith(
                            "partial: native dialog"):
                    self._error = None
            except Exception as exc:
                record["accept_error"] = _typed(exc)
                try:
                    await dialog.dismiss()
                    record["handled"] = True
                    # Handled, but only via the fallback: partial.
                    self._error = ("partial: native dialog accept "
                                   f"failed: {_typed(exc)}")
                    logger.warning("%s", self._error)
                except Exception as exc2:
                    # Unhandled dialog may block the page; never claim handled.
                    record["dismiss_error"] = _typed(exc2)
                    self._error = ("native dialog unhandled: "
                                   f"{_typed(exc)} / {_typed(exc2)}")
                    logger.warning("%s", self._error)
        if any(page is seen for seen in self._dialog_pages):
            return True  # already attached: no duplicate listeners
        try:
            page.on("dialog", _on_dialog)
            self._dialog_pages.append(page)
            if len(self._dialog_pages) > 50:
                del self._dialog_pages[:-50]
            return True
        except Exception as exc:
            self._error = f"dialog handler attach failed: {_typed(exc)}"
            logger.warning("%s", self._error)
            return False

    def _record_result(self, result: Any, before: Optional[str]) -> None:
        """Set ``last_error`` from a completed operation's result.

        Clean success clears a stale error.  A result dict with
        ``ok: False`` is a failure even though the coroutine did not
        raise, and ``ok: True`` with settle/verify/title/text/links/
        locator/hydration/dialog/settled/verified notes is a partial
        success: both must be recorded, never cleared to clean.  A
        sub-step error recorded during the operation (dialog, tab
        adoption) is preserved/combined rather than erased.
        """
        during = self._error if self._error != before else None
        notes: List[str] = []
        failure: Optional[str] = None
        from friday.browser_unknown import _bounded_note
        if isinstance(result, dict) and "ok" in result:
            if result.get("ok") is True:
                from friday.browser_unknown import result_notes
                notes = result_notes(result)
                if result.get("dialog_handler") is False:
                    notes.append("dialog_handler: False "
                                 "(native dialogs unhandled)")
            else:
                failure = _bounded_note(
                    result.get("error") or
                    "operation failed: no error recorded", 1000)
        elif isinstance(result, dict):
            # No verdict key but error/unknown fields: partial,
            # never a clean success that erases a stale error.
            from friday.browser_unknown import result_notes
            notes = result_notes({**result, "ok": True})
        elif result is False or (isinstance(result, (int, float))
                                 and result == 0) or (
                isinstance(result, str) and result.strip().lower()
                in ("failed", "failure", "error", "unknown",
                    "partial", "landed_unknown", "not_ok")):
            failure = "operation returned a failure shape"
        elif isinstance(result, list):
            if len(result) > 100:
                notes.append(
                    f"result list truncated at 100 of {len(result)}")
            for entry in result[:100]:
                if isinstance(entry, dict):
                    if ("ok" in entry
                            and entry.get("ok") is not True) or \
                            entry.get("error") not in (None, ""):
                        notes.append(
                            "entry failed: " + _bounded_note(
                                entry.get("error")
                                or "ok not true", 300))
                    if entry.get("error_code") not in (
                            None, 0, "0", "") or \
                            entry.get("failed") not in (
                                None, False) or (
                            isinstance(entry.get("status"), str)
                            and entry["status"].strip().lower()
                            in ("failed", "failure", "error",
                                "unknown", "partial")):
                        notes.append("entry reported failure")
                    for key in ("url_error", "title_error",
                                "perception_error", "settle_error"):
                        if entry.get(key):
                            notes.append(
                                f"{key}: "
                                f"{_bounded_note(entry[key], 300)}")
                    if entry.get("partial") not in (
                            False, "false", "no", "0", "", None) \
                            and "partial" in entry:
                        notes.append("entry partial")
        if during and during not in (failure or "") and \
                not any(during in note for note in notes):
            notes.append(during)
        if failure:
            self._error = _bounded_note(failure + (
                f"; {'; '.join(notes)}" if notes else ""), 1500)
        elif notes:
            self._error = _bounded_note(
                "partial: " + "; ".join(dict.fromkeys(notes)),
                1500)
        else:
            self._error = None

    def _submit(self, coro) -> Any:
        """Submit a coroutine to the dedicated loop and wait for result.

        Every synchronous operation funnels through here, so this is
        also where the outcome is recorded on ``last_error`` (see
        ``_record_result``): exceptions, ``ok: False`` dicts and
        partial successes set a typed reason; only a clean success
        clears a stale one.  The exception is still raised; this
        only makes the failure observable to callers that ignore
        return values.
        """
        if not self._loop:
            coro.close()
            self._error = "Browser controller not started"
            raise RuntimeError(self._error)
        before = self._error
        fut: Future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            result = fut.result(timeout=30)
        except Exception as exc:
            # A timed-out operation may still land; cancel the
            # future so it cannot complete later and duplicate a
            # retry the caller makes after this failure.
            fut.cancel()
            during = self._error if self._error != before else None
            self._error = _typed(exc) + (
                f"; {during}" if during and during not in _typed(exc)
                else "")
            raise
        self._record_result(result, before)
        return result

    # --- Public synchronous operations (run on the persistent loop) ---

    def navigate(self, url: str) -> Dict[str, Any]:
        """Navigate to a URL. Returns {url, title, ok}.

        Waits for DOM content loaded, then waits for interactive elements to
        actually appear (SPAs like Instagram/React take 2-4s to hydrate after
        domcontentloaded fires). Without this, observe_interactive() returns
        empty on any modern React/Angular/Vue app.
        """
        from friday.safety.web_fetch import (
            resolved_private_refusal)
        try:
            refusal = resolved_private_refusal(
                url, resolver=self._resolver)
        except Exception as exc:
            self._error = f"navigate refusal check failed: {_typed(exc)}"
            logger.warning("%s", self._error)
            return {"url": "", "title": "", "ok": False,
                    "error": self._error}
        if refusal:
            self._error = refusal
            return {"url": "", "title": "", "ok": False,
                    "error": refusal}
        async def _nav():
            await self._page.goto(url, wait_until="domcontentloaded", timeout=15000)
            # Wait for the page to become interactive — SPAs hydrate AFTER
            # domcontentloaded. Poll for clickable elements to appear.
            # Check-first bounded poll (browser15): same 4s
            # ceiling as the old 8x500ms wait-first loop, but
            # an already-hydrated page costs no sleep.  An
            # unreadable sample (context destroyed by a
            # redirect) is not-met with the typed last error
            # kept, so it can recover inside the deadline;
            # only a sleeper failure ends the poll early.
            # Timeout with readable samples is NOT an error:
            # a legitimately sparse page has <3 interactives.
            from friday.polling import async_poll_until
            hydration = {"error": None}

            async def _hydrated():
                try:
                    count = await self._page.evaluate(
                        "document.querySelectorAll('a,button,input,textarea,[role=button]').length"
                    )
                    if not isinstance(count, (int, float)) or \
                            isinstance(count, bool) or \
                            not (0 <= count <= 1000000):
                        raise TypeError(
                            f"hydration count is "
                            f"{type(count).__name__}, not a number")
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    hydration["error"] = _typed(exc)
                    return False, None
                hydration["error"] = None
                return count >= 3, count

            hydration_error = None
            hydration_timed_out = False
            try:
                outcome = await async_poll_until(
                    _hydrated, timeout_s=4.0, interval_s=0.1,
                    sleep=lambda secs: self._page
                    .wait_for_timeout(secs * 1000))
                hydration_timed_out = outcome.timed_out
                if not outcome.met and hydration["error"]:
                    # goto already landed; hydration state is
                    # unknown, not proof the page is empty.
                    hydration_error = hydration["error"]
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - sleeper
                hydration_error = _typed(exc)
            if hydration_error:
                logger.warning("navigate hydration poll failed: %s",
                               hydration_error)
            result = {"url": "", "title": "", "ok": True,
                      "hydration_timed_out": hydration_timed_out}
            if hydration_error:
                result["hydration_error"] = hydration_error
                result["partial"] = True
            try:
                landed_url = self._page.url
                if not isinstance(landed_url, str):
                    raise TypeError(
                        f"url is {type(landed_url).__name__}, not str")
                result["url"] = landed_url[:4096]
                if len(landed_url) > 4096:
                    result["url_error"] = "url truncated"
                    result["partial"] = True
            except Exception as exc:
                result["url_error"] = _typed(exc)
                result["partial"] = True
            try:
                title = await self._page.title()
                if not isinstance(title, str):
                    raise TypeError(
                        f"title is {type(title).__name__}, not str")
                result["title"] = title[:1000]
                if len(title) > 1000:
                    result["title_error"] = "title truncated"
                    result["partial"] = True
            except Exception as exc:
                # Navigation happened; reporting ok:false would invite a
                # duplicate navigation. Title is unknown, say so.
                result["title_error"] = _typed(exc)
                result["partial"] = True
            return result
        try:
            return self._submit(_nav())
        except Exception as exc:
            return _landed_failure(_typed(exc), url="", title="")

    def read_text(self, max_chars: int = 4000) -> str:
        """Read visible text from the current page."""
        cap = _clamp_int(max_chars, 4000, 0, 200_000)
        self._read_truncated = False
        async def _read():
            # Cap inside the page: inner_text("body") would
            # transfer the whole DOM text before slicing.
            # Failures propagate: "" must mean an empty page, while an
            # unreadable page is distinguishable via last_error (the
            # str return shape is kept for existing callers).
            raw = await self._page.evaluate(
                "(cap) => { const t = document.body ? "
                "document.body.innerText : ''; "
                "return {text: t.slice(0, cap), total: t.length}; }",
                cap)
            if isinstance(raw, dict):
                if raw.get("error") not in (None, "") or \
                        ("ok" in raw and raw.get("ok") is not True):
                    raise TypeError(
                        "page text read reported failure")
                text, total = raw.get("text"), raw.get("total")
                if type(total) is int and isinstance(text, str) \
                        and (total < 0 or total < len(text)):
                    self._read_truncated = True
                elif type(total) is int and total > cap:
                    self._read_truncated = True
                elif isinstance(text, str) and len(text) >= cap \
                        and cap > 0 and not (
                            type(total) is int and total == len(text)):
                    # At-cap text with a corrupt/missing total may
                    # be truncated: unknown, never complete-clean.
                    self._read_truncated = True
            else:
                text = raw
                if isinstance(text, str) and len(text) > cap:
                    self._read_truncated = True
            if not isinstance(text, str):
                raise TypeError(f"page text is {type(text).__name__}, not str")
            return text[:cap]
        try:
            result = self._submit(_read())
            if getattr(self, "_read_truncated", False):
                self._error = (
                    f"partial: read_text truncated at {cap} chars")
                self._read_truncated = False
            return result
        except Exception as exc:
            self._error = f"read_text failed: {_typed(exc)}"
            logger.warning("%s", self._error)
            return ""

    def get_links(self, limit: int = 30) -> List[Dict[str, str]]:
        """Get links from the current page."""
        async def _links():
            return await self._page.eval_on_selector_all(
                "a[href]",
                """(els) => { const kept = []; let total = 0;
                for (const e of els) {
                    const full = e.innerText.trim();
                    const text = full.substring(0,100);
                    if (!text) continue;
                    total++;
                    if (kept.length < 50)
                        kept.push({text, href: e.href,
                                   text_truncated: full.length > 100});
                }
                return {links: kept, total}; }"""
            )
        try:
            raw_links = self._submit(_links())
            total_links = None
            links_error = None
            if isinstance(raw_links, dict):
                if raw_links.get("error") not in (None, "") or \
                        ("ok" in raw_links
                         and raw_links.get("ok") is not True):
                    links_error = "links read reported failure"
                links = raw_links.get("links")
                total = raw_links.get("total")
                if type(total) is int and total >= 0:
                    total_links = total
            else:
                links = raw_links
            if not isinstance(links, list):
                raise TypeError(f"links is {type(links).__name__}, not list")
            kept, malformed, text_truncated = [], 0, 0
            for entry in links[:500]:
                if isinstance(entry, dict) and \
                        isinstance(entry.get("text"), str) and \
                        isinstance(entry.get("href"), str):
                    if entry.get("text_truncated") is True or \
                            len(entry["text"]) > 200 or \
                            len(entry["href"]) > 4096:
                        text_truncated += 1
                    href = entry["href"][:4096]
                    # Userinfo in a link is a credential, not
                    # navigation identity: strip it, keep query.
                    try:
                        from urllib.parse import (
                            urlsplit, urlunsplit)
                        _hp = urlsplit(href)
                        if _hp.username or _hp.password:
                            _host = _hp.hostname or ""
                            if ":" in _host:
                                _host = f"[{_host}]"
                            _netloc = _host + (
                                f":{_hp.port}" if _hp.port else "")
                            href = urlunsplit((
                                _hp.scheme, _netloc, _hp.path,
                                _hp.query, _hp.fragment))
                    except Exception:
                        href = ""
                        text_truncated += 1
                    kept.append({
                        "text": entry["text"][:200],
                        "href": href})
                else:
                    malformed += 1
            if len(links) > 500:
                malformed += len(links) - 500
            cap = _clamp_int(limit, 30, 0, 50)
            result = kept[:cap]
            notes = []
            if links_error:
                notes.append(links_error)
            if total_links is not None and \
                    total_links < len(kept):
                notes.append("links total contradicts kept links")
            if malformed:
                notes.append(f"dropped {malformed} malformed "
                             "link(s)")
            if text_truncated:
                notes.append(
                    f"{text_truncated} link text/href truncated")
            if len(kept) > cap:
                notes.append(
                    f"links truncated at {cap} of {len(kept)}")
            if total_links is None and len(kept) >= 50:
                notes.append("links truncated: total unknown at cap")
            if total_links is not None and total_links > len(kept):
                notes.append(
                    f"links truncated at {len(kept)} of "
                    f"{total_links}")
            if notes:
                # Valid links are known; dropped/truncated ones
                # make the list partial, never complete-clean.
                self._error = "partial: get_links " + "; ".join(notes)
                logger.warning("%s", self._error)
            return result
        except Exception as exc:
            # [] keeps the list shape; last_error distinguishes
            # "unreadable" from "page has no links".
            self._error = f"get_links failed: {_typed(exc)}"
            logger.warning("%s", self._error)
            return []

    def click(self, text: str) -> Dict[str, Any]:
        """Click an element by visible text."""
        if not isinstance(text, str) or not text.strip() \
                or len(text) > 500:
            self._error = "click text missing or too long"
            return {"clicked": "", "ok": False, "error": self._error}
        async def _click():
            try:
                before = self._page.url
                if not isinstance(before, str):
                    raise TypeError(
                        f"url is {type(before).__name__}, not str")
                url_error = None
            except Exception as exc:
                before, url_error = "", _typed(exc)
            loc, count = await _locator_count(
                self._page.get_by_text(text, exact=False))
            if type(count) is not int or count < 0:
                raise TypeError("click target count unknown")
            if count != 1:
                return {"clicked": text, "ok": False,
                        "error": (f"click target ambiguous: "
                                  f"{count} matches"
                                  if count > 1 else
                                  "click target not found")}
            await loc.click(timeout=10000)
            result = {"clicked": text, "url_before": before, "ok": True}
            if url_error:
                result["url_error"] = url_error
                result["partial"] = True
            # DOM-stability settle, old 800ms as deadline.
            # Click landed; ok:false would invite a double
            # click, so a settle timeout is typed fields only.
            result.update(
                (await settle_page(self._page, 0.8)).fields())
            try:
                after = self._page.url
                if not isinstance(after, str):
                    raise TypeError(
                        f"url is {type(after).__name__}, not str")
                result["url_after"] = after
            except Exception as exc:
                result["url_after"] = ""
                result["url_error"] = _typed(exc)
                result["partial"] = True
            return result
        try:
            return self._submit(_click())
        except Exception as exc:
            return _landed_failure(_typed(exc), clicked=text)

    def type_text(self, text: str, selector: Optional[str] = None) -> Dict[str, Any]:
        """Type text into a field (or focused element)."""
        if not isinstance(text, str) or len(text) > 100_000 or (
                selector is not None and (
                    not isinstance(selector, str) or len(selector) > 1000)):
            self._error = "type text/selector missing or too long"
            return {"typed": "", "ok": False, "error": self._error}
        async def _type():
            if isinstance(selector, str) and selector.strip():
                await self._page.fill(selector, text, timeout=10000)
                ignored = False
            else:
                await self._page.keyboard.type(text)
                ignored = selector is not None
            return {"typed": "", "typed_len": len(text),
                    "ok": True, "verified": False,
                    "selector_ignored": ignored}
        try:
            return self._submit(_type())
        except Exception as exc:
            return _landed_failure(
                _typed(exc), typed="", typed_len=_echo_len(text))

    def observe_interactive(self, limit: int = 60) -> Dict[str, Any]:
        """Read the live page's INTERACTIVE elements for agentic reasoning.

        Returns a structured snapshot the LLM can reason over to pick the next
        action — generic across ANY site (no hardcoding). Each element has an
        index, role, text/label, and editable flag. The index is used to act
        precisely (click_index / fill_index).

        Waits for the page to settle and retries once if a navigation destroys
        the execution context mid-read.
        """
        async def _observe():
            # Let any in-flight navigation settle before reading.
            settled = True
            settle_error = None
            settle_timed_out = False
            try:
                await self._page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception as exc:
                settled = False
                settle_error = _typed(exc)
                logger.warning("observe settle unknown: %s", settle_error)
            if settled:
                # DOM-stability settle, old 400ms as deadline.
                outcome = await settle_page(self._page, 0.4)
                settled = outcome.settled
                settle_error = outcome.error
                settle_timed_out = outcome.timed_out
                if settle_error:
                    logger.warning("observe settle unknown: %s",
                                   settle_error)
            url, url_error = "", None
            try:
                url = self._page.url
                if not isinstance(url, str):
                    raise TypeError(
                        f"url is {type(url).__name__}, not str")
            except Exception as exc:
                url, url_error = "", _typed(exc)
            title, title_error = "", None
            try:
                title = await self._page.title()
                if not isinstance(title, str):
                    raise TypeError(
                        f"title is {type(title).__name__}, not str")
            except Exception as exc:
                title, title_error = "", _typed(exc)
            elements = await self._page.evaluate(
                """() => {
                    const out = [];
                    const vh = window.innerHeight || 800;
                    const sel = 'a,button,input,textarea,select,[role=button],[role=link],[role=textbox],[role=menuitem],[contenteditable=true]';
                    let i = 0;
                    // Walk a root (document or shadowRoot), descending into open
                    // shadow DOM and same-origin iframes. frameOff offsets coords
                    // so nested-frame elements get correct page positions.
                    const walk = (root, frameOff) => {
                        if (!root || i >= 150) return;
                        let nodes = [];
                        try { nodes = Array.from(root.querySelectorAll(sel)); } catch (e) {}
                        for (const el of nodes) {
                            if (i >= 150) break;
                            const r = el.getBoundingClientRect();
                            if (r.width === 0 || r.height === 0) continue;
                            const style = window.getComputedStyle(el);
                            if (style.visibility === 'hidden' || style.display === 'none'
                                || style.opacity === '0') continue;
                            if (el.closest && el.closest('[aria-hidden="true"],[inert]')) continue;
                            const tag = el.tagName.toLowerCase();
                            const role = el.getAttribute('role') || tag;
                            const inputType = (el.getAttribute('type') || '').toLowerCase();
                            const ident = ((el.getAttribute('name') || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('placeholder') || '') + ' ' + (el.getAttribute('autocomplete') || '')).toLowerCase();
                            const sensitive = inputType === 'password' || /(password|passwd|pwd|passphrase|otp|secret|token|passcode|cvv|one[-_ ]?time|\bpin\b|api[-_ ]?key|verification|auth|card|security|seed|recovery|private|mnemonic|ssn|iban|aadhaar|cc[-_ ]?(number|csc))/.test(ident);
                            const fullLabel = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || (sensitive ? '' : el.value) ||
                                           el.getAttribute('placeholder') || el.getAttribute('name') || '').trim();
                            const label = fullLabel.substring(0,80);
                            const editable = (tag === 'input' || tag === 'textarea' ||
                                              el.getAttribute('contenteditable') === 'true' ||
                                              role === 'textbox');
                            if (!label && !editable) continue;
                            let selector = '';
                            if (el.id) selector = '#' + CSS.escape(el.id);
                            else if (el.getAttribute('name')) selector = tag + '[name=' + JSON.stringify(el.getAttribute('name')) + ']';
                            const ax = r.x + frameOff.x;
                            const ay = r.y + frameOff.y;
                            const vw = window.innerWidth || 0;
                            const inView = (ay >= 0 && ay < vh
                                            && ax >= 0 && ax < vw);
                            out.push({ index: i++, role, tag, text: label, editable, selector,
                                       type: inputType,
                                       name: el.getAttribute('name') || '',
                                       truncated_label: fullLabel.length > 80,
                                       disabled: !!(el.disabled || el.getAttribute('aria-disabled') === 'true'),
                                       visible: true,
                                       in_view: inView,
                                       x: Math.round(ax + r.width/2),
                                       y: Math.round(ay + r.height/2 + window.scrollY) });
                        }
                        // Descend into open shadow roots.
                        let hosts = [];
                        try { hosts = Array.from(root.querySelectorAll('*')).filter(e => e.shadowRoot); } catch (e) {}
                        for (const h of hosts) { if (i >= 150) break; walk(h.shadowRoot, frameOff); }
                        // Descend into same-origin iframes.
                        let frames = [];
                        try { frames = Array.from(root.querySelectorAll('iframe')); } catch (e) {}
                        for (const f of frames) {
                            if (i >= 150) break;
                            let doc = null;
                            try { doc = f.contentDocument; } catch (e) { doc = null; }
                            if (!doc) continue;  // cross-origin: skip safely
                            const fr = f.getBoundingClientRect();
                            walk(doc, { x: frameOff.x + fr.x, y: frameOff.y + fr.y });
                        }
                    };
                    walk(document, { x: 0, y: 0 });
                    return out;
                }"""
            )
            if not isinstance(elements, list):
                raise TypeError(
                    f"elements is {type(elements).__name__}, not list")
            kept = []
            seen_indexes = set()
            for e in elements[:500]:
                if not isinstance(e, dict) \
                        or type(e.get("index")) is not int:
                    continue
                if e["index"] in seen_indexes:
                    # Duplicate index = ambiguous identity;
                    # dropped and counted, never two targets.
                    continue
                seen_indexes.add(e["index"])
                clean = {"index": e["index"]}
                for key in ("text", "role", "tag"):
                    clean[key] = e[key][:300] \
                        if isinstance(e.get(key), str) else ""
                    if isinstance(e.get(key), str) and \
                            len(e[key]) > 300:
                        e = {**e, "truncated_label": True}
                selector = e.get("selector")
                if isinstance(selector, str) and len(selector) <= 300:
                    clean["selector"] = selector
                else:
                    # A truncated selector is a different identity.
                    clean["selector"] = ""
                    if selector:
                        e = {**e, "truncated_label": True}
                for key in ("editable", "in_view", "disabled",
                            "visible", "truncated_label"):
                    clean[key] = e.get(key) is True
                clean["x"] = _coord(e.get("x"))
                clean["y"] = _coord(e.get("y"))
                for key in ("type", "name"):
                    if isinstance(e.get(key), str):
                        clean[key] = e[key][:200]
                if _secret_label({**e, "text": ""}):
                    # A secret field's observed value is not a
                    # label to hand to reasoning/logs.
                    clean["text"] = "[redacted]"
                else:
                    from friday.browser_unknown import _bounded_note
                    clean["text"] = _bounded_note(clean["text"], 300)
                kept.append(clean)
            dropped = len(elements) - len(kept)
            cap = _clamp_int(limit, 60, 0, 150)
            truncated = len(kept) > cap or len(elements) >= 150
            if len(url) > 4096 and not url_error:
                url_error = "url truncated"
            if len(title) > 1000 and not title_error:
                title_error = "title truncated"
            from friday.browser_unknown import _bounded_note as _bn
            result = {"url": url[:4096],
                      "title": _bn(title, 1000),
                      "elements": kept[:cap],
                      "ok": True, "settled": settled,
                      "truncated": truncated}
            result["settle_timed_out"] = settle_timed_out
            if settle_error:
                result["settle_error"] = settle_error
            if url_error:
                result["url_error"] = url_error
            if title_error:
                result["title_error"] = title_error
            if dropped:
                result["dropped_elements"] = dropped
                result["perception_error"] = (
                    f"dropped {dropped} malformed element(s)")
            if truncated:
                result["perception_error"] = (
                    (result.get("perception_error") + "; "
                     if result.get("perception_error") else "")
                    + "elements truncated")
            if settle_error or url_error or title_error \
                    or dropped or truncated:
                result["partial"] = True
            return result
        # Retry once if a navigation destroyed the context mid-read.
        for _attempt in range(2):
            try:
                return self._submit(_observe())
            except Exception as exc:
                if "context was destroyed" in str(exc) or "navigation" in str(exc).lower():
                    try:
                        self._submit(self._settle())
                    except Exception as settle_exc:
                        logger.warning("observe re-settle failed: %s",
                                       _typed(settle_exc))
                    continue
                return {"url": "", "title": "", "elements": [], "ok": False, "error": _typed(exc)}
        error = "context unstable after navigation"
        if self._error and error not in self._error:
            error = f"{error}: {self._error}"
        self._error = error
        return {"url": "", "title": "", "elements": [], "ok": False,
                "error": error}

    async def _settle(self):
        """Wait for the page to reach a stable state after navigation.

        Raises on failure (typed by ``_submit``) instead of returning
        False, which ``_submit`` would record as a clean success and
        erase the context-destroyed error it was recovering from.
        """
        await self._page.wait_for_load_state("domcontentloaded", timeout=8000)
        outcome = await settle_page(self._page, 0.6)
        if not outcome.settled:
            raise RuntimeError(
                outcome.error or "page did not settle")
        return True

    def click_index(self, index: int, elements: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Click element at the given observe index, scrolling it into view first.

        Re-locates the element live by its stable signature (tag/text/role) and
        uses a real Playwright locator click (auto scroll-into-view, actionability
        checks) instead of stale frozen coordinates. Falls back to coordinate
        click only if live re-location fails.
        """
        async def _click():
            el = _find_element(index, elements)
            if not el:
                return {"ok": False, "error": f"no element index {_index_label(index)}"}
            if _element_blocked(el):
                return {"ok": False, "clicked_index": index,
                        "error": "element disabled/hidden; "
                                 "not clicking"}
            try:
                before = self._page.url
                if not isinstance(before, str):
                    raise TypeError(
                        f"url is {type(before).__name__}, not str")
                url_error = None
            except Exception as exc:
                before, url_error = "", _typed(exc)
            loc, locator_error = await self._locate(el)
            if loc is not None:
                click_attempted = False
                try:
                    await loc.scroll_into_view_if_needed(timeout=4000)
                    click_attempted = True
                    await loc.click(timeout=8000)
                    result = {"ok": True, "clicked_index": index,
                              "text": el.get("text", "")[:200]
                              if isinstance(el.get("text"), str)
                              else "", "method": "locator",
                              "url_before": before}
                    if locator_error:
                        result["locator_error"] = locator_error
                    if url_error:
                        result["url_error"] = url_error
                        result["partial"] = True
                    result.update((await settle_page(
                        self._page, 0.7)).fields())
                    try:
                        after = self._page.url
                        if not isinstance(after, str):
                            raise TypeError(
                                f"url is {type(after).__name__}, not str")
                    except Exception as exc:
                        after = ""
                        result["url_error"] = _typed(exc)
                        result["partial"] = True
                        result["changed_unknown"] = True
                    result.update({"url_after": after,
                                   "changed": (after != before
                                               if not result.get(
                                                   "changed_unknown")
                                               else False)})
                    return result
                except Exception as exc:
                    if click_attempted:
                        # The click may have landed before raising:
                        # a coordinate fallback would be a second
                        # click (duplicate send/submit risk). Report
                        # landed-unknown, never re-click.
                        result = {"ok": True, "clicked_index": index,
                                  "text": str(el.get("text", ""))[:200],
                                  "method": "locator",
                                  "url_before": before, "url_after": "",
                                  "changed": False,
                                  "changed_unknown": True,
                                  "partial": True,
                                  "locator_error": _typed(exc)}
                        if url_error:
                            result["url_error"] = url_error
                        return result
                    # Failure before dispatch (scroll/actionability):
                    # coordinate fallback has not clicked yet.
                    locator_error = _typed(exc) + (
                        f"; {locator_error}" if locator_error else "")
                    logger.warning("locator click failed, coords fallback: %s",
                                   locator_error)
            # Fallback: scroll so the element's page-y is near viewport center,
            # then click at its viewport position.
            try:
                el_y = _coord(el.get("y"))
                el_x = _coord(el.get("x"))
                if el_y is None or el_x is None or el_x < 0:
                    raise ValueError(
                        "element coordinates unknown; not clicking")
                await self._page.evaluate(
                    f"window.scrollTo(0, Math.max(0, {el_y} - 300))")
                # Scroll-position stability, old 250ms as
                # deadline; proceed at the deadline as before,
                # but a never-readable page fails closed here
                # instead of clicking at guessed coordinates.
                pacing = await settle_page(
                    self._page, 0.25, kind="scroll")
                if pacing.error and (pacing.samples == 0
                                     or not pacing.timed_out):
                    raise RuntimeError(pacing.error)
                scroll_y = await self._page.evaluate("window.scrollY")
                if _coord(scroll_y) is None:
                    raise ValueError("scroll position unknown")
                vy = el_y - _coord(scroll_y)
                if _coord(vy) is None or vy < 0 or vy > 20000:
                    raise ValueError(
                        "element viewport position unknown")
                await self._page.mouse.click(el_x, vy)
                result = {"ok": True, "clicked_index": index,
                          "text": el.get("text", "")[:200]
                          if isinstance(el.get("text"), str)
                          else "", "method": "coords",
                          "url_before": before}
                if locator_error:
                    result["locator_error"] = locator_error
                if url_error:
                    result["url_error"] = url_error
                    result["partial"] = True
                result.update((await settle_page(
                    self._page, 0.7)).fields())
                try:
                    after = self._page.url
                    if not isinstance(after, str):
                        raise TypeError(
                            f"url is {type(after).__name__}, not str")
                except Exception as exc:
                    after = ""
                    result["url_error"] = _typed(exc)
                    result["partial"] = True
                    result["changed_unknown"] = True
                result.update({"url_after": after,
                               "changed": (after != before
                                           if not result.get(
                                               "changed_unknown")
                                           else False)})
                return result
            except Exception as exc:
                # Mouse click may have dispatched before the
                # failure: landed-unknown, never a blind retry.
                out = {"ok": False, "error": _typed(exc),
                       "landed_unknown": True,
                       "do_not_retry": True}
                if locator_error:
                    out["locator_error"] = locator_error
                return out
        try:
            return self._submit(_click())
        except Exception as exc:
            return _landed_failure(_typed(exc))

    async def _locate(self, el: Dict[str, Any]):
        """Best-effort live locator: ``(locator, locate_error)``.

        A locate failure is unknown provenance for the fallback
        that follows, so it is returned for the result's
        ``locator_error`` instead of only being logged while the
        fallback success reads as clean.  ``locate_error`` is None
        only when every attempted strategy answered cleanly.
        """
        raw_text = el.get("text") or ""
        text = raw_text.strip() if isinstance(raw_text, str) else ""
        tag = el.get("tag", "")
        errors: List[str] = []
        if raw_text and not isinstance(raw_text, str):
            errors.append(
                f"element text is {type(raw_text).__name__}, not str")
        async def _count(base):
            loc, count = await _locator_count(base)
            if type(count) is not int or count < 0:
                raise TypeError(
                    f"locator count is {type(count).__name__}, "
                    "not a count")
            if count > 1:
                # First-match is a different element guess:
                # ambiguous identity must not be clicked/filled.
                raise ValueError(
                    f"locator ambiguous: {count} matches")
            return loc if count else None

        selector = el.get("selector")
        try:
            if isinstance(selector, str) and selector \
                    and len(selector) <= 1000:
                loc = await _count(self._page.locator(selector))
                if loc is not None:
                    return loc, "; ".join(errors) or None
            elif selector:
                errors.append("element selector malformed")
        except Exception as exc:
            errors.append(f"selector locate failed: {_typed(exc)}")
            logger.warning("%s", errors[-1])
            if "ambiguous" in str(exc):
                # A weaker text/role match could be a
                # different element entirely.
                return None, "; ".join(errors)
        if text and el.get("truncated_label") is True:
            errors.append(
                "element label truncated; text identity unproven")
            return None, "; ".join(errors)
        if text:
            try:
                loc = await _count(
                    self._page.get_by_text(text, exact=True))
                if loc is not None:
                    return loc, "; ".join(errors) or None
            except Exception as exc:
                errors.append(f"text locate failed: {_typed(exc)}")
                logger.warning("%s", errors[-1])
                if "ambiguous" in str(exc):
                    return None, "; ".join(errors)
            # role-based for buttons/links
            try:
                role = "button" if tag == "button" else ("link" if tag == "a" else None)
                if role:
                    loc = await _count(
                        self._page.get_by_role(role, name=text, exact=True))
                    if loc is not None:
                        return loc, "; ".join(errors) or None
            except Exception as exc:
                errors.append(f"role locate failed: {_typed(exc)}")
                logger.warning("%s", errors[-1])
        return None, "; ".join(errors) or None

    def scroll(self, direction: str = "down", amount: int = 600) -> Dict[str, Any]:
        """Scroll the page (down/up/top/bottom) to reveal off-screen content."""
        if direction not in ("down", "up", "top", "bottom"):
            self._error = "scroll direction unknown: " + (
                direction[:50] if isinstance(direction, str)
                else type(direction).__name__)
            return {"ok": False, "error": self._error}
        if isinstance(amount, bool) or not isinstance(
                amount, (int, float)) or amount != amount or \
                amount in (float("inf"), float("-inf")) or amount < 0:
            self._error = "scroll amount unknown"
            return {"ok": False, "error": self._error}
        amount = int(min(amount, 100_000))
        async def _scroll():
            before = await self._page.evaluate("window.scrollY")
            if direction == "top":
                await self._page.evaluate("window.scrollTo(0, 0)")
            elif direction == "bottom":
                await self._page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            elif direction == "up":
                await self._page.evaluate(f"window.scrollBy(0, -{abs(amount)})")
            else:  # down
                await self._page.evaluate(f"window.scrollBy(0, {abs(amount)})")
            settle = await settle_page(self._page, 0.5)
            after = await self._page.evaluate("window.scrollY")
            known = all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and _coord(v) is not None
                for v in (before, after))
            result = {"ok": True, "direction": direction,
                      "scrolled": (after != before) if known
                      else False,
                      "scrolled_unknown": not known,
                      "y": _coord(after) if known else None}
            if not known:
                result["partial"] = True
            result.update(settle.fields())
            if settle.error:
                result["partial"] = True
            return result
        try:
            return self._submit(_scroll())
        except Exception as exc:
            return _landed_failure(_typed(exc))

    def upload_file(self, paths, index: int = None,
                    elements: List[Dict[str, Any]] = None,
                    selector: str = None) -> Dict[str, Any]:
        """Upload file(s) to a file input.

        Accepts a single path or a list. Targets the input either by observe
        index (preferred, via live re-location), an explicit selector, or the
        first <input type=file> on the page. Generic across any site.
        """
        import os as _os
        if index is not None and selector is not None:
            # Two explicit targets: honouring one silently
            # could upload to the wrong input.
            self._error = "upload target ambiguous: index and selector"
            return {"ok": False, "error": self._error}
        try:
            from itertools import islice as _islice
            files = [paths] if isinstance(paths, str) else \
                list(_islice(paths, 21))
        except Exception as exc:
            self._error = f"upload paths unknown: {_typed(exc)}"
            return {"ok": False, "error": self._error}
        if not files or len(files) > 20 or any(
                not isinstance(p, str) or not p or len(p) > 4096
                for p in files):
            self._error = "upload paths missing or too many"
            return {"ok": False, "error": self._error}
        for p in files:
            if not _os.path.isfile(p):
                self._error = "file not found: " + \
                    p.replace("\\", "/").rsplit("/", 1)[-1][:200]
                return {"ok": False, "error": self._error}

        async def _upload():
            loc = None
            locator_error = None
            if index is not None:
                el = _find_element(index, elements) \
                    if elements else None
                if not el:
                    return {"ok": False,
                            "error": f"no element index {_index_label(index)}"}
                if _element_blocked(el):
                    return {"ok": False,
                            "error": "element disabled/hidden"}
                loc, locator_error = await self._locate(el)
                if loc is None:
                    out = {"ok": False,
                           "error": "upload target not located"}
                    if locator_error:
                        out["locator_error"] = locator_error
                    return out
            elif selector is not None:
                if not isinstance(selector, str) or not selector \
                        or len(selector) > 1000:
                    return {"ok": False,
                            "error": "upload selector unknown"}
                loc = self._page.locator(selector)
            if loc is None:
                loc = self._page.locator("input[type=file]")
            try:
                loc, count = await _locator_count(loc)
                if type(count) is not int or count < 0:
                    raise TypeError("file input count unknown")
                if count > 1:
                    out = {"ok": False,
                           "error": f"file input ambiguous: {count}"}
                    if locator_error:
                        out["locator_error"] = locator_error
                    return out
                if count == 0:
                    out = {"ok": False, "error": "no file input found"}
                    if locator_error:
                        out["locator_error"] = locator_error
                    return out
            except Exception as exc:
                # Unknown whether a file input exists: fail closed
                # instead of blindly setting files on a guessed node.
                out = {"ok": False,
                       "error": f"file input check failed: {_typed(exc)}"}
                if locator_error:
                    out["locator_error"] = locator_error
                return out
            await loc.set_input_files(files, timeout=10000)
            result = {"ok": True,
                      "uploaded": [_os.path.basename(f) for f in files]}
            if locator_error:
                result["locator_error"] = locator_error
            result.update(
                (await settle_page(self._page, 0.3)).fields())
            return result
        try:
            return self._submit(_upload())
        except Exception as exc:
            return _landed_failure(_typed(exc))

    def download_file(self, trigger_index: int, elements: List[Dict[str, Any]],
                      dest_dir: str = None) -> Dict[str, Any]:
        """Click the element at trigger_index and capture the resulting download.

        Saves to dest_dir (default ~/.friday/downloads) and returns the saved
        path. Generic — the trigger is any observed element (link/button).
        """
        import os as _os
        dest_dir = dest_dir or _os.path.join(
            _os.path.expanduser("~"), ".friday", "downloads")
        try:
            _os.makedirs(dest_dir, exist_ok=True)
        except Exception as exc:
            self._error = f"download dir unavailable: {_typed(exc)}"
            return {"ok": False, "error": self._error}
        el = _find_element(trigger_index, elements)
        if not el:
            self._error = f"no element index {trigger_index}"
            return {"ok": False, "error": self._error}
        if _element_blocked(el):
            self._error = "element disabled/hidden; not clicking"
            return {"ok": False, "error": self._error}

        async def _download():
            loc, locator_error = await self._locate(el)
            try:
                async with self._page.expect_download(timeout=30000) as dl_info:
                    if loc is not None:
                        await loc.click(timeout=8000)
                    else:
                        el_y, el_x = _coord(el.get("y")), _coord(el.get("x"))
                        scroll_y = await self._page.evaluate(
                            "window.scrollY")
                        if el_y is None or el_x is None or \
                                _coord(scroll_y) is None:
                            raise ValueError(
                                "element coordinates unknown")
                        vy = el_y - scroll_y
                        if el_x < 0 or vy < 0 or vy > 20000:
                            raise ValueError(
                                "element coordinates unknown")
                        await self._page.mouse.click(el_x, vy)
                download = await dl_info.value
                raw_name = download.suggested_filename or "download"
                # Suggested names are server-controlled: basename
                # only, never a path that escapes dest_dir.
                suggested = _os.path.basename(
                    str(raw_name).replace("\\", "/")) or "download"
                suggested = "".join(
                    c for c in suggested[:200]
                    if ord(c) >= 0x20 and ord(c) != 0x7f
                    and c not in '<>:"/\\|?*') \
                    .strip(" .") or "download"
                if suggested.split(".")[0].strip().upper() in (
                        "CON", "PRN", "AUX", "NUL",
                        *(f"COM{i}" for i in range(1, 10)),
                        *(f"LPT{i}" for i in range(1, 10))):
                    suggested = "_" + suggested
                path = _os.path.join(dest_dir, suggested)
                if _os.path.lexists(path):
                    stem, ext = _os.path.splitext(suggested)
                    for n in range(1, 100):
                        cand = f"{stem} ({n}){ext}"
                        cand_path = _os.path.join(dest_dir, cand)
                        if not _os.path.lexists(cand_path):
                            suggested, path = cand, cand_path
                            break
                    else:
                        return {"ok": False,
                                "error": "download filename "
                                         "collision; refused"}
                if _os.path.commonpath(
                        [_os.path.abspath(path),
                         _os.path.abspath(dest_dir)]) != \
                        _os.path.abspath(dest_dir):
                    return {"ok": False,
                            "error": "download filename escapes "
                                     "destination; refused"}
                await download.save_as(path)
                result = {"ok": True, "path": path,
                          "filename": suggested}
                if isinstance(raw_name, str) and \
                        len(raw_name) > 200:
                    result["partial"] = True
                    result["perception_error"] = \
                        "download filename truncated"
                if locator_error:
                    result["locator_error"] = locator_error
                return result
            except Exception as exc:
                out = {"ok": False, "error": _typed(exc)}
                if locator_error:
                    out["locator_error"] = locator_error
                return out
        try:
            return self._submit(_download())
        except Exception as exc:
            return _landed_failure(_typed(exc))

    def fill_index(self, index: int, value: str, elements: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Focus the element at the given index, clear it, type, and VERIFY.

        Uses click-to-focus then keyboard typing (works with most widgets), and
        confirms the value actually landed in an input/textarea. Returns the
        observed value so the agent knows whether typing worked.
        """
        if not isinstance(value, str) or len(value) > 100_000:
            self._error = "fill value missing or too long"
            return {"ok": False, "error": self._error}

        async def _fill():
            el = _find_element(index, elements)
            if not el:
                return {"ok": False, "error": f"no element index {_index_label(index)}"}
            if _element_blocked(el):
                return {"ok": False, "filled_index": index,
                        "verified": False,
                        "error": "element disabled/hidden; "
                                 "not filling"}
            if "editable" in el and el.get("editable") is not True:
                # Filling a button/link would click it and
                # Ctrl+A/Delete into the page.
                return {"ok": False, "filled_index": index,
                        "verified": False,
                        "error": "element not editable; "
                                 "not filling"}
            # Prefer a live locator: scroll into view + fill (handles off-screen,
            # actionability, and most input widgets reliably).
            loc, locator_error = await self._locate(el)
            if loc is not None:
                fill_attempted = False
                try:
                    await loc.scroll_into_view_if_needed(timeout=4000)
                    fill_attempted = True
                    await loc.fill(value, timeout=6000)
                except Exception as exc:
                    if fill_attempted:
                        # Value may have landed before raising;
                        # clearing/retyping would fire input events
                        # twice. Landed-unknown, verify by observing.
                        return {"ok": True, "filled_index": index,
                                "value": "", "value_len": len(value), "method": "locator",
                                "verified": False, "landed": "",
                                "verify_error": _typed(exc),
                                "partial": True}
                    locator_error = _typed(exc) + (
                        f"; {locator_error}" if locator_error else "")
                    logger.warning("locator fill failed, coords fallback: %s",
                                   locator_error)
                else:
                    # Verify for real: fill() returning is not proof the
                    # value landed (frameworks can revert it).
                    result = {"ok": True, "filled_index": index,
                              "value": "", "value_len": len(value), "method": "locator",
                              "verified": False, "landed": ""}
                    if locator_error:
                        result["locator_error"] = locator_error
                    try:
                        # Poll the landed value within the old
                        # 200ms settle (poll14): early exit when
                        # observed, typed timeout otherwise.  An
                        # empty value verifies only on an
                        # observed empty field, never by default.
                        from friday.polling import async_poll_until

                        async def _landed():
                            landed = await loc.input_value(
                                timeout=2000)
                            if landed is not None and \
                                    not isinstance(landed, str):
                                raise TypeError(
                                    f"landed value is "
                                    f"{type(landed).__name__}, "
                                    "not str")
                            landed = landed or ""
                            met = (
                                landed.strip() == value.strip()
                                or (len(value.strip()) >= 4
                                    and value.strip()[:20] in landed)) \
                                if value.strip() else landed == ""
                            return met, landed

                        outcome = await async_poll_until(
                            _landed, timeout_s=0.2,
                            interval_s=0.05,
                            sleep=lambda s: self._page
                            .wait_for_timeout(s * 1000))
                        result["landed"] = _landed_echo(
                            outcome.value, el)
                        result["verified"] = outcome.met
                        result["settle_timed_out"] = \
                            outcome.timed_out
                    except Exception as exc:
                        result["verify_error"] = _typed(exc)
                    return result
            # Fallback: scroll element into view, click at corrected viewport y, type.
            el_y = _coord(el.get("y"))
            el_x = _coord(el.get("x"))
            if el_y is None or el_x is None or el_x < 0:
                return {"ok": False, "filled_index": index,
                        "verified": False,
                        "error": "element coordinates unknown"}
            await self._page.evaluate(
                f"window.scrollTo(0, Math.max(0, {el_y} - 300))")
            # Scroll/focus stability pacing, old 200ms waits
            # as deadlines; proceed at the deadline as before
            # (the landed-value verify below is the proof),
            # but a never-readable page fails closed before
            # any click/key is sent.
            pacing = await settle_page(
                self._page, 0.2, kind="scroll")
            if pacing.error and (pacing.samples == 0
                                 or not pacing.timed_out):
                raise RuntimeError(pacing.error)
            scroll_y = await self._page.evaluate("window.scrollY")
            if _coord(scroll_y) is None:
                return {"ok": False, "filled_index": index,
                        "verified": False,
                        "error": "scroll position unknown"}
            vy = el_y - scroll_y
            if vy < 0 or vy > 20000:
                return {"ok": False, "filled_index": index,
                        "verified": False,
                        "error": "element viewport position unknown"}
            await self._page.mouse.click(el_x, vy)
            pacing = await settle_page(
                self._page, 0.2, kind="focus")
            if pacing.error and (pacing.samples == 0
                                 or not pacing.timed_out):
                raise RuntimeError(pacing.error)
            try:
                await self._page.keyboard.press("Control+A")
                await self._page.keyboard.press("Delete")
            except Exception as exc:
                # Clearing failed: typing now would append to existing
                # content and a substring check could still pass.
                out = {"ok": False, "filled_index": index,
                       "verified": False,
                       "error": f"clear before fill failed: {_typed(exc)}"}
                if locator_error:
                    out["locator_error"] = locator_error
                return out
            await self._page.keyboard.type(value, delay=25)
            # Poll what the focused element actually contains
            # within the old 250ms settle (poll14); empty value
            # verifies only on observed empty, timeout typed.
            from friday.polling import async_poll_until
            verify_error = None

            async def _focused():
                landed = await self._page.evaluate(
                    "() => { const a=document.activeElement; "
                    "return a ? (a.value || a.innerText || '') : ''; }"
                )
                if landed is not None and \
                        not isinstance(landed, str):
                    raise TypeError(
                        f"landed value is "
                        f"{type(landed).__name__}, not str")
                landed = landed or ""
                met = (
                    landed.strip() == value.strip()
                    or (len(value.strip()) >= 4
                        and value.strip()[:20] in landed)) \
                    if value.strip() else landed.strip() == ""
                return met, landed

            try:
                outcome = await async_poll_until(
                    _focused, timeout_s=0.25, interval_s=0.05,
                    sleep=lambda s: self._page
                    .wait_for_timeout(s * 1000))
                landed, ok = outcome.value, outcome.met
                settle_timed_out = outcome.timed_out
            except Exception as exc:
                landed, ok = "", False
                settle_timed_out = False
                verify_error = _typed(exc)
            result = {"ok": True, "filled_index": index, "value": "", "value_len": len(value),
                      "landed": _landed_echo(landed, el),
                      "verified": ok,
                      "settle_timed_out": settle_timed_out}
            if verify_error:
                result["verify_error"] = verify_error
            if locator_error:
                result["locator_error"] = locator_error
            return result
        try:
            return self._submit(_fill())
        except Exception as exc:
            return _landed_failure(
                _typed(exc), filled_index=index,
                verified=False)

    def press(self, key: str) -> Dict[str, Any]:
        """Press a keyboard key (e.g. 'Enter', 'Escape', 'Tab')."""
        if not isinstance(key, str) or not key.strip() or len(key) > 100:
            self._error = "key missing or too long"
            return {"ok": False, "error": self._error}
        async def _press():
            await self._page.keyboard.press(key)
            # Allow a possible navigation/results load to settle.
            settled = True
            settle_error = None
            settle_timed_out = False
            try:
                await self._page.wait_for_load_state("domcontentloaded", timeout=6000)
            except Exception as exc:
                settled = False
                settle_error = _typed(exc)
                logger.warning("press settle unknown: %s", settle_error)
            if settled:
                outcome = await settle_page(self._page, 0.6)
                settled = outcome.settled
                settle_error = outcome.error
                settle_timed_out = outcome.timed_out
                if settle_error:
                    logger.warning("press settle unknown: %s",
                                   settle_error)
            result = {"ok": True, "key": key, "url": "",
                      "settled": settled,
                      "settle_timed_out": settle_timed_out}
            if settle_error:
                result["settle_error"] = settle_error
            try:
                url = self._page.url
                if not isinstance(url, str):
                    raise TypeError(
                        f"url is {type(url).__name__}, not str")
                result["url"] = url[:4096]
                if len(url) > 4096:
                    result["url_error"] = "url truncated"
                    result["partial"] = True
            except Exception as exc:
                result["url_error"] = _typed(exc)
                result["partial"] = True
            return result
        try:
            return self._submit(_press())
        except Exception as exc:
            return _landed_failure(_typed(exc))

    def screenshot_image(self):
        """Capture the current page as a PIL Image (for vision fallback).

        Returns a Screenshot-like object with an `.image` PIL attribute, or
        None on failure. Used when DOM observation can't resolve a target and
        vision must locate it (ADR-014 fallback).
        """
        async def _shot():
            return await self._page.screenshot(type="png")
        try:
            png_bytes = self._submit(_shot())
            if not isinstance(png_bytes, (bytes, bytearray)) or \
                    not png_bytes or len(png_bytes) > 50_000_000:
                raise ValueError("screenshot bytes unknown or oversized")
            from PIL import Image
            import io as _io
            _opened = Image.open(_io.BytesIO(png_bytes))
            if _opened.format != "PNG" or _opened.size[0] <= 0 \
                    or _opened.size[1] <= 0:
                raise ValueError("screenshot is not a PNG image")
            if _opened.size[0] > 16384 or _opened.size[1] > 16384 \
                    or _opened.size[0] * _opened.size[1] > 40000000:
                raise ValueError("screenshot dimensions oversized")
            img = _opened.convert("RGB")
            from friday.perception.screen import Screenshot
            import hashlib
            import time as _t
            return Screenshot(
                image=img, width=img.width, height=img.height,
                pixel_hash=hashlib.sha256(png_bytes).hexdigest(),
                timestamp=_t.time(),
            )
        except Exception as exc:
            self._error = f"screenshot failed: {_typed(exc)}"
            logger.warning("%s", self._error)
            return None

    def viewport_size(self) -> Dict[str, int]:
        """Return the current viewport pixel size {width, height}.

        Over CDP `page.viewport_size` is often None (Playwright didn't create
        the context), which previously made vision-click coordinate scaling use
        a wrong 1280x800 default. Fall back to the live window dimensions and
        device pixel ratio so vision clicks land correctly on HiDPI/real Chrome.
        """
        async def _vs():
            vs = self._page.viewport_size
            if isinstance(vs, dict) and _coord(vs.get("width")) \
                    and _coord(vs.get("height")) \
                    and _coord(vs.get("width")) > 0 \
                    and _coord(vs.get("height")) > 0:
                return {"width": _coord(vs["width"]),
                        "height": _coord(vs["height"]),
                        "device_pixel_ratio": 1.0, "ok": True,
                        "estimated": False, "partial": True,
                        "perception_error":
                            "device_pixel_ratio unknown"}
            dims = await self._page.evaluate(
                "() => ({ w: window.innerWidth, h: window.innerHeight,"
                " dpr: window.devicePixelRatio || 1 })"
            )
            if not isinstance(dims, dict) or not dims.get("w") \
                    or not dims.get("h") or \
                    isinstance(dims.get("w"), bool) or \
                    isinstance(dims.get("h"), bool) or \
                    not isinstance(dims.get("w"), (int, float)) or \
                    not isinstance(dims.get("h"), (int, float)):
                raise ValueError("window dimensions unknown")
            if _coord(dims["w"]) is None or _coord(dims["h"]) is None \
                    or _coord(dims["w"]) <= 0 or _coord(dims["h"]) <= 0:
                raise ValueError("window dimensions unknown")
            dpr = dims.get("dpr")
            dpr_known = not isinstance(dpr, bool) and isinstance(
                dpr, (int, float)) and dpr == dpr \
                and abs(dpr) != float("inf") and 0 < dpr <= 10
            out = {"width": _coord(dims["w"]),
                   "height": _coord(dims["h"]),
                   "device_pixel_ratio":
                       float(dpr) if dpr_known else 1.0,
                   "ok": True, "estimated": False}
            if not dpr_known:
                out["partial"] = True
                out["perception_error"] = \
                    "device_pixel_ratio unknown"
            return out
        try:
            return self._submit(_vs())
        except Exception as exc:
            # 1280x800 is kept only for shape compatibility; it is NOT a
            # measured size and must not silently scale coordinates.
            self._error = f"viewport_size unknown: {_typed(exc)}"
            logger.warning("%s", self._error)
            return {"width": 1280, "height": 800,
                    "device_pixel_ratio": 1.0, "ok": False,
                    "estimated": True, "error": self._error}

    def click_xy(self, x: int, y: int) -> Dict[str, Any]:
        """Click at absolute viewport pixel coordinates (vision fallback)."""
        if _coord(x) is None or _coord(y) is None \
                or _coord(x) < 0 or _coord(y) < 0:
            self._error = "click coordinates unknown"
            return {"ok": False, "error": self._error}
        x, y = _coord(x), _coord(y)
        async def _c():
            try:
                before = self._page.url
                if not isinstance(before, str):
                    raise TypeError(
                        f"url is {type(before).__name__}, not str")
                url_error = None
            except Exception as exc:
                before, url_error = "", _typed(exc)
            await self._page.mouse.click(x, y)
            result = {"ok": True, "x": x, "y": y, "url_before": before}
            if url_error:
                result["url_error"] = url_error
                result["partial"] = True
            result.update(
                (await settle_page(self._page, 0.8)).fields())
            try:
                after = self._page.url
                if not isinstance(after, str):
                    raise TypeError(
                        f"url is {type(after).__name__}, not str")
                result["url_after"] = after
            except Exception as exc:
                result["url_after"] = ""
                result["url_error"] = _typed(exc)
                result["partial"] = True
            return result
        try:
            return self._submit(_c())
        except Exception as exc:
            return _landed_failure(_typed(exc))

    def search_web(self, query: str) -> Dict[str, Any]:
        """Perform a web search and return result text + links.

        Uses a configurable search engine. Defaults to DuckDuckGo's HTML
        endpoint, which does NOT throw the "unusual traffic" captcha wall that
        Google shows to automated sessions (the cause of the captcha tab-loop).
        Override with FRIDAY_SEARCH_ENGINE=google|duckduckgo|bing.
        """
        if not isinstance(query, str) or not query.strip() \
                or len(query) > 2000:
            self._error = "search query missing or too long"
            return {"query": "", "text": "", "links": [],
                    "ok": False, "error": self._error}
        import os as _os
        engine = _os.environ.get(
            "FRIDAY_SEARCH_ENGINE", "duckduckgo").strip().lower()
        if engine not in ("google", "bing", "duckduckgo"):
            engine = "duckduckgo"
        from urllib.parse import quote_plus
        q = quote_plus(query)
        if engine == "google":
            search_url = f"https://www.google.com/search?q={q}"
        elif engine == "bing":
            search_url = f"https://www.bing.com/search?q={q}"
        else:  # duckduckgo (default — captcha-resistant HTML endpoint)
            search_url = f"https://duckduckgo.com/html/?q={q}"

        async def _search():
            await self._page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            # DOM-stability settle, old 1500ms as deadline.
            # Landed on the search page; reads below may still
            # work, but a settle timeout makes them partial.
            settle = await settle_page(self._page, 1.5)
            if settle.error:
                logger.warning("search settle unknown: %s",
                               settle.error)
            text, text_error = "", None
            try:
                text = await self._page.evaluate(
                    "() => (document.body ? "
                    "document.body.innerText : '').slice(0, 5000)")
                if not isinstance(text, str):
                    raise TypeError(f"search text is {type(text).__name__}")
            except Exception as exc:
                text, text_error = "", _typed(exc)
            links, links_error = [], None
            try:
                links = await self._page.eval_on_selector_all(
                    "a[href]",
                    """(els) => els.slice(0,30).map(e => ({
                        text: e.innerText.trim().substring(0,120), href: e.href
                    })).filter(l => l.text.length > 5 && l.href.startsWith('http'))"""
                )
                if not isinstance(links, list):
                    raise TypeError(f"search links is {type(links).__name__}")
                kept = [{"text": entry["text"][:200],
                         "href": entry["href"][:4096]}
                        for entry in links[:100]
                        if isinstance(entry, dict)
                        and isinstance(entry.get("text"), str)
                        and isinstance(entry.get("href"), str)]
                if len(kept) != len(links):
                    links_error = (
                        f"dropped {len(links) - len(kept)} "
                        "malformed search link(s)")
                    links = kept
            except Exception as exc:
                links, links_error = [], _typed(exc)
            if text_error and links_error and not links:
                # Both reads unknown: ok:true with empty text/links would
                # read upstream as "no results / not blocked".
                return {"query": query, "text": "", "links": [],
                        "ok": False, "engine": engine,
                        "error": f"text: {text_error}; links: {links_error}"}
            if not text.strip() and not links \
                    and not text_error and not links_error:
                # Empty/blocked research is unknown, not a
                # clean "no results" page.
                text_error = ("search returned no text or links "
                              "(empty/blocked unknown)")
            truncated = len(text) >= 5000 or len(links) > 15
            from friday.browser_unknown import _bounded_note as _bn2
            result = {"query": _bn2(query, 2000),
                      "text": text[:5000],
                      "links": links[:15], "ok": True, "engine": engine,
                      "truncated": truncated,
                      "partial": bool(text_error or links_error
                                      or settle.error or truncated)}
            result.update(settle.fields())
            if text_error:
                result["text_error"] = text_error
            if links_error:
                result["links_error"] = links_error
            return result
        try:
            return self._submit(_search())
        except Exception as exc:
            return _landed_failure(
                _typed(exc), query=query, text="", links=[])

    def current_url(self) -> str:
        async def _url():
            return self._page.url
        try:
            url = self._submit(_url())
            if not isinstance(url, str) or not url.strip():
                raise TypeError("url is blank, not a current url")
            if len(url) > 4096:
                self._error = "partial: current_url truncated"
            return url[:4096]
        except Exception as exc:
            self._error = f"current_url unknown: {_typed(exc)}"
            logger.warning("%s", self._error)
            return ""

    def list_tabs(self) -> List[Dict[str, Any]]:
        """List open tabs as [{index, url, title, active}].

        Lets the agent reason over multiple tabs (e.g. a target=_blank link
        opened a new tab) instead of being stuck on one page.
        """
        async def _list():
            if self._context is None:
                raise RuntimeError(
                    "tab list unknown: no browser context")
            raw_pages = self._context.pages
            if raw_pages is None or not isinstance(
                    raw_pages, (list, tuple)):
                raise RuntimeError(
                    "tab list unknown: context pages malformed")
            if len(raw_pages) > 100:
                self._error = (
                    f"partial: tab list truncated at 100 of "
                    f"{len(raw_pages)}")
            out = []
            for i, pg in enumerate(list(raw_pages)[:100]):
                entry = {"index": i, "url": "", "title": "",
                         "active": pg is self._page}
                try:
                    url = pg.url
                    if not isinstance(url, str):
                        raise TypeError(
                            f"url is {type(url).__name__}, not str")
                    entry["url"] = url[:4096]
                    if len(url) > 4096:
                        entry["url_error"] = "url truncated"
                except Exception as exc:
                    entry["url_error"] = _typed(exc)
                try:
                    title = await pg.title()
                    if not isinstance(title, str):
                        raise TypeError(
                            f"title is {type(title).__name__}, not str")
                    entry["title"] = title[:1000]
                    if len(title) > 1000:
                        entry["title_error"] = "title truncated"
                except Exception as exc:
                    entry["title_error"] = _typed(exc)
                out.append(entry)
            return out
        try:
            return self._submit(_list())
        except Exception as exc:
            # [] keeps the list shape; last_error distinguishes
            # "unreadable" from "no tabs" (a closed browser).
            self._error = f"list_tabs failed: {_typed(exc)}"
            logger.warning("%s", self._error)
            return []

    def switch_tab(self, index: int) -> Dict[str, Any]:
        """Make tab `index` the active page and bring it to the front."""
        async def _switch():
            if self._context is None:
                return {"ok": False,
                        "error": "tab list unknown: no browser context"}
            raw_pages = self._context.pages
            if raw_pages is None or not isinstance(
                    raw_pages, (list, tuple)):
                return {"ok": False,
                        "error": "tab list unknown: context pages malformed"}
            pages = list(raw_pages)[:100]
            if isinstance(index, bool) or not isinstance(index, int) \
                    or index < 0 or index >= len(pages):
                return {"ok": False, "error": f"tab {_index_label(index)} out of range (have {len(pages)})"}
            pg = pages[index]
            self._page = pg
            dialog_ok = self._attach_dialog_handler(pg)
            result = {"ok": True, "index": index, "url": "",
                      "switched": True, "brought_to_front": True,
                      "dialog_handler": dialog_ok}
            try:
                url = pg.url
                if not isinstance(url, str):
                    raise TypeError(
                        f"url is {type(url).__name__}, not str")
                result["url"] = url[:4096]
                if len(url) > 4096:
                    result["url_error"] = "url truncated"
                    result["partial"] = True
            except Exception as exc:
                result["url_error"] = _typed(exc)
                result["partial"] = True
            try:
                brought = await pg.bring_to_front()
                if brought is not None and brought is not True:
                    raise RuntimeError(
                        "bring_to_front did not confirm")
            except Exception as exc:
                # Controller page switched but the visible tab
                # did not (pinned switched semantics): ok
                # False + brought_to_front False say so.
                result.update({"ok": False, "brought_to_front": False,
                               "error": f"bring_to_front failed: {_typed(exc)}"})
            return result
        try:
            return self._submit(_switch())
        except Exception as exc:
            return _landed_failure(_typed(exc))

    def last_dialog(self) -> Optional[dict]:
        """Return the most recent auto-handled native dialog, if any."""
        return dict(self._last_dialog) \
            if isinstance(self._last_dialog, dict) \
            and self._last_dialog else None

    def stop(self) -> Dict[str, Any]:
        """Stop the controller and clean up.

        Returns {ok, error}; existing callers ignoring the return are
        unaffected. Cleanup failures are recorded on last_error and
        references are cleared regardless, so nothing half-dead is
        reused. The user's Chrome/context is never closed here.
        """
        if self._loop is None and not self._started:
            # No-op: retain last_error (e.g. a cleanup failure the
            # caller has not read yet) instead of erasing it.
            self._page = None
            return {"ok": True, "error": None}
        error = self._shutdown_loop()
        if error:
            self._error = error
            return {"ok": False, "error": error}
        self._error = None  # actual clean shutdown supersedes stale
        return {"ok": True, "error": None}
