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
from concurrent.futures import Future
from typing import Any, Dict, List, Optional
from friday.dom_settle import settle_page
from friday.exc_note import exc_note
from friday.verdict import pixel_coord as _coord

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


def _stale_identity(controller, el, current_url):
    """Stale-element verdict or None.

    An element observed on another page, or in an observation
    superseded by a newer observe, is a stale identity: its
    index/selector/text may now name a different element.
    Unbound legacy elements (no observation stamp) return
    None here and rely on live re-location uniqueness.
    """
    if not isinstance(el, dict):
        return "stale element identity: not an observed element"
    obs = el.get("observation_id")
    if obs is not None:
        latest = getattr(controller, "_latest_observation_id", "")
        if not isinstance(obs, str) or not obs or obs != latest:
            return ("stale element identity: observation "
                    "superseded; re-observe before acting")
    page_url = el.get("page_url")
    if page_url is not None:
        if not isinstance(page_url, str) or not page_url \
                or not isinstance(current_url, str) \
                or _redact_url(page_url).rstrip("/") \
                != _redact_url(current_url).rstrip("/"):
            return ("stale element identity: page changed "
                    "since observation; re-observe before acting")
    return None


def _landed_echo(landed, el) -> str:
    """Observed landed value, withheld for secret fields."""
    if not isinstance(landed, str):
        return ""
    if _secret_label(el):
        return "[redacted]"
    from friday.browser_unknown import _bounded_note
    return _bounded_note(landed, 80)


def _fill_verified(landed, value) -> bool:
    """Exact read-back (crazy132): a superset/prefix landing
    ("hello123EXTRA" for "hello123", "1500" for "500") is a
    different value, never verified.  Only display grouping
    of the same number ("1,000" for "1000") is the same
    value.  An empty value verifies only on empty."""
    if not isinstance(landed, str) or not isinstance(value, str):
        return False
    if not value.strip():
        return landed.strip() == ""
    if landed.strip() == value.strip():
        return True
    import re as _re
    def _num(text):
        cleaned = _re.sub(r"[,\s]", "", text.strip())
        return cleaned if _re.fullmatch(
            r"-?\d+(?:\.\d+)?", cleaned) else None
    landed_num, value_num = _num(landed), _num(value)
    return landed_num is not None and value_num is not None \
        and float(landed_num) == float(value_num)


def _echo_len(value) -> int:
    return len(value) if isinstance(value, str) else 0


_SECRET_QUERY_KEYS = frozenset((
    "token", "access_token", "refresh_token", "id_token",
    "auth", "authorization", "password", "passwd", "pwd",
    "pass", "passphrase", "passcode", "secret",
    "api_key", "apikey", "session", "session_id", "sid",
    "code", "otp", "cvv", "pin", "signature", "sig", "key",
    "email", "phone", "mobile", "telephone", "aadhaar",
    "aadhar", "ssn", "iban"))
_SECRET_QUERY_PARTS = frozenset((
    "token", "password", "passwd", "pwd", "passphrase",
    "passcode", "secret", "otp", "cvv", "session", "auth",
    "signature", "aadhaar", "aadhar"))


def _secret_query_key(key) -> bool:
    """Secret/PII query-parameter identity, spelling-proof
    (crazy132): percent-encoded keys, ``token[]``, camelCase
    (``authToken``), kebab/snake compounds (``otp_code``,
    ``client-secret``) name the same credential as ``token``.
    Identity params (id/q/v/page) stay readable."""
    import re as _re
    from urllib.parse import unquote_plus
    if not isinstance(key, str) or not key:
        return False
    try:
        decoded = unquote_plus(key)
    except Exception:
        decoded = key
    decoded = decoded.strip().rstrip("[]")
    norm = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", decoded)
    norm = _re.sub(r"[^a-zA-Z0-9]+", "_", norm).lower()
    norm = norm.strip("_")
    if norm in _SECRET_QUERY_KEYS:
        return True
    parts = [part for part in norm.split("_") if part]
    if any(part in _SECRET_QUERY_PARTS for part in parts):
        return True
    return norm.endswith(("_key", "_code", "_pass"))


def _redact_url(url):
    """URL safe to echo: secret-named query values withheld,
    identity params (id/q/v) kept.  The raw URL stays the
    internal fence identity; only the report is redacted."""
    if not isinstance(url, str):
        return ""
    try:
        from urllib.parse import urlsplit, urlunsplit
        parts = urlsplit(url)

        def _scrub(raw):
            # Rewrite only secret values so every other param
            # keeps its exact encoding.  The key is judged
            # decoded: "%74oken=" is the token param.
            from urllib.parse import unquote_plus
            kept = []
            for pair in raw.split("&"):
                key, eq, _value = pair.partition("=")
                if eq and _secret_query_key(key):
                    pair = key + "=[redacted]"
                kept.append(pair)
            return "&".join(kept)

        def _scrub_path(path):
            # Matrix params (";token=...") carry credentials
            # exactly like query params (crazy129).
            out = []
            for segment in path.split("/"):
                head, sep, matrix = segment.partition(";")
                if sep:
                    kept = []
                    for pair in matrix.split(";"):
                        key, eq, _value = pair.partition("=")
                        if eq and _secret_query_key(key):
                            pair = key + "=[redacted]"
                        kept.append(pair)
                    segment = head + ";" + ";".join(kept)
                out.append(segment)
            return "/".join(out)

        # Userinfo is a credential, never report dressing.
        netloc = parts.netloc.rpartition("@")[2] \
            if "@" in parts.netloc else parts.netloc
        # Bare secret shapes anywhere else in the URL (a
        # path segment that IS a key, an encoded callback
        # carrying token=...) redact like any other text,
        # component by component so identity params and
        # path structure survive ("?token=x&id=7" keeps
        # id=7); benign components pass byte-identical.
        from friday.secrets_text import redact as _redact

        def _redact_pairs(raw):
            out = []
            for pair in raw.split("&"):
                key, eq, value = pair.partition("=")
                if eq and value != "[redacted]":
                    pair = key + "=" + _redact(value)
                out.append(pair)
            return "&".join(out)

        path = "/".join(
            _redact(segment)
            for segment in _scrub_path(parts.path).split("/"))
        return urlunsplit((
            parts.scheme, netloc, path,
            _redact_pairs(_scrub(parts.query)),
            _redact_pairs(_scrub(parts.fragment))))
    except Exception as exc:  # noqa: BLE001 - withhold, never raw
        # An unparseable URL may still carry a secret query;
        # echoing it raw would leak exactly what this scrubs.
        logger.warning("url redaction failed (%s); withheld",
                       type(exc).__name__)
        return ""


def _wall_kind(url, title="", text=""):
    """Gated-content wall kind or None (crazy107).

    Challenge-shaped evidence only: an article ABOUT captchas
    (``/captcha-history``, "history of the captcha") is
    content, not a wall.  A login/paywall/age/region/CAPTCHA
    landing is gated content the human clears; reporting it
    as a clean landing invites the caller to claim the
    requested content was reached.
    """
    import re as _re
    from urllib.parse import unquote, urlsplit
    hay = " ".join(str(v or "") for v in (title, text))
    hay = " ".join(hay.replace("\u2019", "'").split()).lower()
    segments = []
    if isinstance(url, str) and url:
        try:
            segments = [unquote(s).lower().split(".")[0]
                        for s in urlsplit(url).path.split("/")
                        if s]
        except Exception as exc:  # noqa: BLE001
            # Unparseable URL: scan the raw path textually so
            # a /login or /paywall segment is not lost.
            logger.warning("wall url parse failed (%s)",
                           type(exc).__name__)
            segments = [s.lower().split(".")[0].split("?")[0]
                        for s in url.split("/") if s]
    try:
        from friday.capabilities.verification_wall import (
            _WALL_TEXT_RE, _url_is_wall)
        if (isinstance(url, str) and _url_is_wall(url)) or \
                _WALL_TEXT_RE.search(hay):
            return "captcha"
    except Exception as exc:  # noqa: BLE001 - unknown wall
        # The CAPTCHA check itself failed: unknown is gated,
        # never a clean landing (verification_wall law).
        logger.warning("captcha wall check failed (%s)",
                       type(exc).__name__)
        return "captcha"
    if any(s in ("age-check", "age-gate", "age-verification",
                 "verify-age") for s in segments) or _re.search(
            r"are you (18|21) or older|verify your age|"
            r"age verification|confirm your age", hay):
        return "age gate"
    if _re.search(
            r"not available in your (country|region|market|"
            r"area)|unavailable in your (country|region)", hay):
        return "region block"
    if any(s in ("paywall",) for s in segments) or _re.search(
            r"subscribe to (continue|read|keep reading)|"
            r"subscription required|paywall|"
            r"this article is for subscribers", hay):
        return "paywall"
    if any(s in ("login", "signin", "sign-in", "log-in",
                 "sign_in") for s in segments) or _re.search(
            r"^(sign in|log in)\b|sign in to continue|"
            r"log in to continue|login required", hay):
        return "login"
    return None


def _pii_query(query) -> bool:
    """Email / Indian-mobile shaped query (crazy132): PII
    never leaves in a search URL, however it was routed."""
    import re as _re
    if not isinstance(query, str):
        return False
    if _re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", query):
        return True
    digits = _re.sub(r"[\s-]", "", query)
    return bool(_re.search(
        r"(?<!\d)(?:\+?91)?[6-9]\d{9}(?!\d)", digits))


def _private_host(host) -> bool:
    """Private/loopback/link-local IP or .local mDNS host."""
    if not isinstance(host, str) or not host:
        return False
    host = host.strip().lower().rstrip(".")
    if host == "localhost" or host.endswith(".local"):
        return True
    import ipaddress
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(ip.is_private or ip.is_loopback
                or ip.is_link_local or ip.is_reserved
                or ip.is_unspecified)


def _sponsored_text(text) -> bool:
    """Ad identity from link text, every common shape
    (crazy132): prefix, bracketed, or suffix sponsored/ad/
    promoted markers.  An ad neighbour is never presented as
    an organic result of equal standing."""
    if not isinstance(text, str):
        return False
    low = " ".join(text.strip().lower().split())
    return low.startswith((
        "sponsored", "ad ·", "ad -", "ad:", "ad ",
        "[ad]", "(ad)", "promoted", "advertisement")) \
        or low.endswith(("- sponsored", "· sponsored",
                         "(sponsored)", "[sponsored]"))


def _viewport_wh(page):
    """Measured viewport (w, h) from the page, else None.

    Only a real dict viewport counts; an unknown viewport is
    not a licence to click anywhere, it just cannot prove
    the bound (callers keep their other guards)."""
    try:
        vs = getattr(page, "viewport_size", None)
    except Exception:
        return None
    if isinstance(vs, dict):
        w, h = _coord(vs.get("width")), _coord(vs.get("height"))
        if w and h and w > 0 and h > 0:
            return w, h
    return None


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
        adopt_existing_tab: bool = False,
    ) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        # Event, not poll: start() wakes the instant the loop
        # exists instead of up to one 50ms poll tick later.
        self._loop_ready = threading.Event()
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
        # Own-tab default: JARVIS works in a tab it opened and
        # never overwrites the user's focused tab.  Adopting an
        # existing user tab is explicit opt-in only (constructor
        # flag or profile setting browser.adopt_existing_tab,
        # exact True in both cases).
        _settings_adopt = None
        if isinstance(profile_settings, dict):
            _settings_adopt = profile_settings.get(
                "browser.adopt_existing_tab")
            _browser_cfg = profile_settings.get("browser")
            if _settings_adopt is None and isinstance(
                    _browser_cfg, dict):
                _settings_adopt = _browser_cfg.get(
                    "adopt_existing_tab")
        self._adopt_existing_tab_explicit = (
            adopt_existing_tab is True
            or _settings_adopt is True)
        self._own_tab = False
        self._latest_observation_id = ""
        self._observation_counter = 0
        # Tab identity (browser29): the URL this controller
        # last navigated to / observed / switched to.  A
        # mutating op finding a different page there means
        # the user (or a redirect) took the tab meanwhile;
        # acting anyway could click/type on their page.
        self._expected_url = ""
        self._page_crashed = False
        self._previous_page = None
        self._resolver = None  # injectable for hermetic tests
        self._read_truncated = False

    def _page_closed(self, page=None) -> bool:
        page = self._page if page is None else page
        if page is None:
            return True
        try:
            return page.is_closed() is True
        except Exception:
            return False  # unknown, ops surface the typed error

    @property
    def available(self) -> bool:
        # A closed working tab is not available (browser29):
        # claiming available sent every op into a dead page.
        return self._started is True and self._page is not None \
            and not self._page_closed() \
            and getattr(self, "_page_crashed", False) is not True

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
            "own_tab": getattr(self, "_own_tab", False) is True,
            "adopted_url": _bounded_note(self._adopted_url, 500),
            "page_closed": self._page_closed()
            if self._page is not None else None,
            "page_crashed": getattr(
                self, "_page_crashed", False) is True,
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
        # Fail-safe spelling rule (same as SystemActions): only an
        # explicit off spelling enables a real launch; a respelled
        # or corrupt value is dry-run, never a launch.
        from friday.actions.system import _is_dry_run
        if _is_dry_run():
            self._error = "dry-run: browser launch suppressed"
            return False

        if self._loop is not None or self._thread is not None:
            # A stale loop from a failed/corrupt prior start
            # must not be orphaned by overwriting the refs.
            self._shutdown_loop()
        self._loop_ready.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

        # Wait for loop to be ready (same 2.5s bound as the
        # old 50x50ms poll, without the poll granularity).
        self._loop_ready.wait(timeout=2.5)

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
        self._own_tab = False
        self._latest_observation_id = ""
        self._expected_url = ""
        self._page_crashed = False
        self._previous_page = None
        self._last_dialog = None
        self._dialog_pages = []
        self._read_truncated = False
        return error

    def _run_loop(self) -> None:
        """Run the dedicated event loop forever in this thread."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        ready = getattr(self, "_loop_ready", None)
        if ready is not None:
            ready.set()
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
        """Open JARVIS's working tab in the real profile.

        Default (own-tab): always a NEW tab in the same
        real-profile context; the user's focused/existing tabs
        are never adopted or overwritten.  Only explicit
        opt-in (adopt_existing_tab=True / profile setting)
        adopts an existing tab, preferring focused+visible.
        Internal chrome:// pages are never adopted.
        """
        if getattr(self, "_adopt_existing_tab_explicit",
                   False) is not True:
            chosen = await context.new_page()
            self._adopted_existing_tab = False
            self._own_tab = True
            try:
                self._adopted_url = getattr(chosen, "url", "") or ""
            except Exception:
                self._adopted_url = ""
            self._note_expected(self._adopted_url)
            self._page_crashed = False
            return chosen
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
        self._own_tab = chosen is None
        if chosen is None:
            chosen = await context.new_page()
        try:
            self._adopted_url = getattr(chosen, "url", "") or ""
        except Exception as exc:
            self._adopted_url = ""
            visibility_unknown.append(
                f"adopted tab url unknown: {_typed(exc)}")
        self._note_expected(self._adopted_url)
        self._page_crashed = False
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
        opened by our active page (target=_blank flow); a tab
        the user opened themselves must not hijack the
        agent's working tab mid-task.  Adoption re-verifies
        identity at decision time (browser29): a switch or
        earlier popup adoption that landed meanwhile wins,
        and internal chrome:// popups are never adopted."""
        self._attach_dialog_handler(page)
        current = self._page
        if current is None:
            # No working tab yet: a tab appearing now may be the
            # user's; adopting it would overwrite their tab.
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
            if self._page is not current:
                # Identity moved on (explicit switch / earlier
                # popup): this stale adoption owns nothing.
                return
            try:
                popup_url = page.url
            except Exception:
                popup_url = ""
            _internal = isinstance(popup_url, str) and \
                popup_url.strip().lower().startswith((
                    "chrome://", "chrome-extension://",
                    "devtools://", "chrome-untrusted://",
                    "view-source:"))
            try:
                popup_closed = page.is_closed()
            except Exception:
                popup_closed = True
            if opener is current and not _internal \
                    and popup_closed is not True:
                # Popup opened by our working tab: part of
                # our flow, adopt it; the opener stays reachable
                # via list_tabs/switch_tab.  A popup already
                # closed is a dead identity, never adopted
                # (crazy132), and a popup from an explicitly
                # adopted user tab stays adopted: it is the
                # user's flow, not a tab we opened.
                self._previous_page = current
                self._page = page
                self._own_tab = getattr(
                    self, "_own_tab", False) is True
                self._adopted_existing_tab = \
                    not self._own_tab
                self._page_crashed = False
                # Bind the fence at adoption (crazy107): an
                # empty expectation disables it, so a user
                # navigating the adopted popup would be
                # acted on as if it were still our flow.
                self._expected_url = popup_url \
                    if isinstance(popup_url, str) \
                    and popup_url else "about:blank"
                self._latest_observation_id = ""
            elif current_gone is True and self._context is not None:
                # Our tab closed: open a fresh own tab instead
                # of hijacking whatever tab appeared.
                try:
                    fresh = await self._context.new_page()
                    if self._page is not current:
                        return  # moved on meanwhile; keep newer
                    self._previous_page = current
                    self._page = fresh
                    self._own_tab = True
                    self._adopted_existing_tab = False
                    self._page_crashed = False
                    self._expected_url = ""
                    self._latest_observation_id = ""
                    self._attach_dialog_handler(self._page)
                except Exception as exc:
                    unknown.append(
                        f"own-tab reopen failed: {_typed(exc)}")
                    self._error = "partial: " + "; ".join(unknown)
        try:
            import asyncio as _asyncio
            loop = _asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            loop.create_task(_maybe_adopt())
        elif self._loop is not None:
            # Event delivered off the controller loop: schedule
            # on it instead of dropping the adoption check.
            _asyncio.run_coroutine_threadsafe(
                _maybe_adopt(), self._loop)
        else:
            self._error = ("new-tab adoption check unscheduled: "
                           "no controller loop")
            logger.warning("%s", self._error)

    def _attach_dialog_handler(self, page) -> None:
        """Auto-handle native dialogs so they don't block automation.

        Safe default, never a blind Yes: alert is accepted (its
        only button); confirm/prompt/beforeunload are dismissed
        (No / Cancel / Stay) because accepting can delete, submit
        or discard unsaved work nobody approved. The message and
        the action taken are recorded for the caller."""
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
            _accept = isinstance(dtype, str) and \
                dtype.strip().lower() == "alert"
            record["action"] = "accept" if _accept else "dismiss"
            try:
                if _accept:
                    await dialog.accept()
                else:
                    await dialog.dismiss()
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
                    # Fallback is the other verb only for alert;
                    # a failed dismiss must never become accept.
                    if not _accept:
                        raise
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
            # Crash identity (browser29): a crashed tab is not
            # a live page; navigate reopens a fresh own tab
            # instead of goto-ing the crash page forever.
            def _on_crash(_page=page):
                if self._page is _page:
                    self._page_crashed = True
                    self._error = "working tab crashed"
            page.on("crash", _on_crash)
        except Exception:
            pass  # dialog handling below is the critical lane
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

    # -- tab identity (browser29) ----------------------------------
    def _note_expected(self, url) -> None:
        if isinstance(url, str) and url and len(url) <= 4096:
            self._expected_url = url

    def _fence_error(self, current) -> Optional[str]:
        """Stale-tab verdict for mutating ops, or None.

        The page identity this controller last navigated to /
        observed / switched to is compared by scheme+host+
        path+query: the query is often the item identity
        (?id=1 vs ?id=2, ?v=...), so a query change is a
        different page.  Only tracking-parameter and fragment
        churn is the same page.  A different page means the
        user navigated the working tab meanwhile:
        clicking/typing there would act on their page, so
        refuse stale and let the caller re-observe to rebind
        identity."""
        expected = getattr(self, "_expected_url", "")
        if not expected:
            return None
        if not isinstance(current, str) or not current:
            # Identity was bound but the current page cannot
            # be read: acting would be blind, refuse stale.
            return ("stale tab identity: current page "
                    "unreadable since last navigation/"
                    "observation; re-observe before acting")
        from urllib.parse import parse_qsl, urlsplit
        try:
            e, c = urlsplit(expected), urlsplit(current)
        except Exception:
            return ("stale tab identity: current page "
                    "unparseable since last navigation/"
                    "observation; re-observe before acting")
        _tracking = ("gclid", "fbclid", "msclkid", "yclid",
                     "_ga", "mc_cid", "mc_eid")
        def _key(parts):
            query = tuple(sorted(
                (k, v) for k, v in parse_qsl(
                    parts.query, keep_blank_values=True)
                if not k.lower().startswith("utm_")
                and k.lower() not in _tracking))
            # Port is origin identity (crazy132): the same
            # host on :8443 is a different service from the
            # default port; an explicit default port is not.
            try:
                port = parts.port
            except ValueError:
                port = -1
            if port is None:
                port = {"https": 443, "http": 80}.get(
                    parts.scheme.lower())
            return (parts.scheme.lower(),
                    (parts.hostname or "").lower(), port,
                    parts.path.rstrip("/") or "/",
                    query)
        if _key(e) != _key(c):
            return ("stale tab identity: page changed since "
                    "last navigation/observation (user may "
                    "have taken the tab); re-observe before "
                    "acting")
        return None

    async def _ensure_live_page(self):
        """(reopened, error) for navigate-style recovery.

        A closed/crashed working tab is replaced by a FRESH
        own tab in the same context -- never by adopting
        whatever user tab is now focused.  Read ops do not
        call this: reading a fresh blank would fake an empty
        page where the real content is simply gone."""
        page = self._page
        if page is not None and not self._page_closed(page) \
                and getattr(self, "_page_crashed", False) \
                is not True:
            return False, None
        if self._context is None:
            return False, ("working tab closed/crashed and no "
                           "browser context to reopen in")
        try:
            fresh = await self._context.new_page()
        except Exception as exc:
            return False, f"own-tab reopen failed: {_typed(exc)}"
        self._previous_page = page
        self._page = fresh
        self._own_tab = True
        self._adopted_existing_tab = False
        self._adopted_url = ""
        self._expected_url = ""
        self._page_crashed = False
        self._latest_observation_id = ""
        self._attach_dialog_handler(fresh)
        return True, None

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
            # Closed/crashed working tab (user closed it
            # mid-task): reopen a fresh OWN tab, never hijack
            # the user's now-focused tab (browser29).
            reopened, reopen_error = \
                await self._ensure_live_page()
            if reopen_error:
                return {"url": "", "title": "", "ok": False,
                        "error": reopen_error}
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
            if reopened:
                result["tab_reopened"] = True
                result["partial"] = True
            if hydration_error:
                result["hydration_error"] = hydration_error
                result["partial"] = True
            try:
                landed_url = self._page.url
                if not isinstance(landed_url, str):
                    raise TypeError(
                        f"url is {type(landed_url).__name__}, not str")
                result["url"] = _redact_url(landed_url)[:4096]
                self._note_expected(landed_url)
                from urllib.parse import urlsplit as _split
                # Redirect identity (crazy74): claim only the
                # exact landed URL.  A redirect is named with
                # the requested URL beside it; an origin change
                # (login wall, SSO, parked domain) is partial,
                # never a clean "opened what was asked".
                result["requested_url"] = \
                    _redact_url(url)[:4096]
                result["redirected"] = \
                    landed_url.rstrip("/") != url.rstrip("/")
                if result["redirected"]:
                    _req, _land = _split(url), _split(landed_url)
                    if _land.scheme.lower() in (
                            "chrome", "chrome-extension",
                            "devtools", "chrome-untrusted",
                            "view-source", "file", "data",
                            "javascript"):
                        # A web navigation that lands on an
                        # internal page did not reach the web
                        # content; human lane, never clean.
                        result["partial"] = True
                        result["human_required"] = True
                        result["perception_error"] = (
                            "redirected to an internal page: "
                            f"{_land.scheme.lower()}://")
                    elif (_req.scheme.lower() == "https"
                            and _land.scheme.lower() == "http"
                            and not _private_host(
                                _land.hostname)):
                        result["partial"] = True
                        result["perception_error"] = (
                            "redirected with https downgrade "
                            f"to http://{_land.hostname or ''}")
                    elif _private_host(_land.hostname):
                        # A public navigation landing on a
                        # private/loopback/.local address is
                        # an SSRF-shaped redirect, not the
                        # requested content (crazy132).
                        result["partial"] = True
                        result["human_required"] = True
                        result["perception_error"] = (
                            "redirected to a private/loopback "
                            "address; not the requested "
                            "public page")
                    elif (_req.scheme.lower(),
                            (_req.hostname or "").lower()) != (
                            _land.scheme.lower(),
                            (_land.hostname or "").lower()):
                        result["partial"] = True
                        result["perception_error"] = (
                            "redirected to a different origin: "
                            f"{_land.hostname or 'unknown'}")
                if _split(landed_url).path.lower().endswith(
                        ".pdf"):
                    # PDF viewer tab: content is not DOM;
                    # observe/read will be partial, say so now.
                    result["pdf_viewer"] = True
                    result["partial"] = True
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
            # Gated-content wall (crazy107): a redirect into a
            # login/CAPTCHA/paywall/age/region wall is partial
            # human work, not the requested content.  Landing
            # exactly where asked is flagged for the next step
            # but is the landing that was requested.
            _wall = _wall_kind(result.get("url", ""),
                               result.get("title", ""))
            if _wall:
                result["wall"] = _wall
                if result.get("redirected") and \
                        _wall_kind(url) != _wall:
                    result["partial"] = True
                    result["human_required"] = True
                    result["perception_error"] = (
                        (result.get("perception_error") + "; "
                         if result.get("perception_error")
                         else "")
                        + f"redirected to a {_wall} wall; "
                        "the requested content is gated and "
                        "clearing it is the user's lane")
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
                    _link = {
                        "text": entry["text"][:200],
                        "href": _redact_url(href)}
                    # Sponsored identity (crazy107): an ad
                    # neighbour is marked, never presented as
                    # an organic result of equal standing.
                    if _sponsored_text(entry["text"]):
                        _link["sponsored"] = True
                    kept.append(_link)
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
            _fence = self._fence_error(before)
            if _fence:
                return {"clicked": text, "ok": False,
                        "stale": True, "error": _fence}
            # Exact identity first: "Play" beside "Playlists"
            # is one exact target, not an ambiguous substring.
            loc, count = await _locator_count(
                self._page.get_by_text(text, exact=True))
            if type(count) is int and count == 0:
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
            result = {"clicked": text, "url_before": _redact_url(before), "ok": True}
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
                result["url_after"] = _redact_url(after)
                self._note_expected(after)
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
            try:
                _cur = self._page.url
            except Exception:
                _cur = ""
            _fence = self._fence_error(_cur)
            if _fence:
                return {"typed": "", "typed_len": 0,
                        "ok": False, "stale": True,
                        "error": _fence}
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
            if self._page_closed() or getattr(
                    self, "_page_crashed", False) is True:
                # Reading a fresh blank would fake an empty
                # page; the content is gone, say so (browser29).
                raise RuntimeError(
                    "working tab closed/crashed; "
                    "navigate to reopen a fresh own tab")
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
                    const out = []; const partial = [];
                    const vh = window.innerHeight || 800;
                    const sel = 'a,button,input,textarea,select,[role=button],[role=link],[role=textbox],[role=menuitem],[role=option],[role=tab],[role=switch],[role=checkbox],[role=radio],[role=menuitemradio],[role=menuitemcheckbox],[role=treeitem],[role=combobox],[role=searchbox],[role=slider],[contenteditable=true]';
                    let i = 0;
                    // Walk a root (document or shadowRoot), descending into open
                    // shadow DOM and same-origin iframes. frameOff offsets coords
                    // so nested-frame elements get correct page positions.
                    const walk = (root, frameOff, frameUrl) => {
                        if (!root || i >= 150) return;
                        let nodes = [];
                        try { nodes = Array.from(root.querySelectorAll(sel)); } catch (e) {}
                        for (const el of nodes) {
                            if (i >= 150) break;
                            const r = el.getBoundingClientRect();
                            if (r.width === 0 || r.height === 0) continue;
                            const style = window.getComputedStyle(el);
                            if (style.visibility === 'hidden' || style.visibility === 'collapse'
                                || style.display === 'none'
                                || style.pointerEvents === 'none'
                                || parseFloat(style.opacity || '1') <= 0.01) continue;
                            if (el.closest && el.closest('[aria-hidden="true"],[inert]')) continue;
                            const tag = el.tagName.toLowerCase();
                            const role = el.getAttribute('role') || tag;
                            const inputType = (el.getAttribute('type') || '').toLowerCase();
                            const ident = ((el.getAttribute('name') || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('placeholder') || '') + ' ' + (el.getAttribute('autocomplete') || '')).toLowerCase();
                            const sensitive = inputType === 'password' || /(password|passwd|pwd|passphrase|otp|secret|token|passcode|cvv|one[-_ ]?time|\bpin\b|api[-_ ]?key|verification|auth|card|security|seed|recovery|private|mnemonic|ssn|iban|aadhaar|cc[-_ ]?(number|csc))/.test(ident);
                            // Accessible name (crazy88):
                            // aria-labelledby, then aria-label,
                            // then visible text; icon-only
                            // buttons may be named only by img
                            // alt / svg title / title attr.
                            const byId = (el.getAttribute('aria-labelledby') || '').split(/\\s+/).map(id => {
                                const ref = id && document.getElementById(id);
                                return ref ? (ref.innerText || '').trim() : '';
                            }).filter(Boolean).join(' ');
                            let iconName = '';
                            try {
                                const img = el.querySelector && el.querySelector('img[alt]');
                                const svgTitle = el.querySelector && el.querySelector('svg title');
                                iconName = (img && img.getAttribute('alt')) || (svgTitle && svgTitle.textContent) || '';
                            } catch (e) {}
                            const fullLabel = (byId || el.getAttribute('aria-label') || el.innerText || iconName || el.getAttribute('placeholder') || el.getAttribute('name') || (sensitive ? '' : el.value) ||
                                           el.getAttribute('title') || '').trim();
                            const label = fullLabel.substring(0,80);
                            const editable = (tag === 'input' || tag === 'textarea' ||
                                              el.getAttribute('contenteditable') === 'true' ||
                                              role === 'textbox' || role === 'combobox' ||
                                              role === 'searchbox');
                            if (!label && !editable) continue;
                            let selector = '';
                            if (el.id) selector = '#' + CSS.escape(el.id);
                            else if (el.getAttribute('name')) selector = tag + '[name=' + JSON.stringify(el.getAttribute('name')) + ']';
                            const ax = r.x + frameOff.x;
                            const ay = r.y + frameOff.y;
                            const vw = window.innerWidth || 0;
                            const inView = (ay >= 0 && ay < vh
                                            && ax >= 0 && ax < vw);
                            // Sticky-header occlusion: centre
                            // hit-test on the main document.
                            let occluded = false;
                            if (!frameUrl && inView) {
                                try {
                                    const hit = document.elementFromPoint(
                                        ax + r.width/2, ay + r.height/2);
                                    occluded = !!hit && hit !== el
                                        && !el.contains(hit)
                                        && !hit.contains(el);
                                } catch (e) {}
                            }
                            const state = {};
                            for (const k of ['aria-pressed', 'aria-checked',
                                'aria-selected', 'aria-expanded', 'aria-current',
                                'aria-invalid', 'aria-busy', 'aria-sort',
                                'aria-posinset', 'aria-setsize', 'aria-valuenow',
                                'aria-valuetext', 'aria-haspopup',
                                'aria-rowindex', 'aria-colindex',
                                'aria-level']) {
                                const v = el.getAttribute(k);
                                if (v !== null) state[k] = v;
                            }
                            if ((inputType === 'checkbox' || inputType === 'radio')
                                && typeof el.checked === 'boolean')
                                state.checked = el.checked ? 'true' : 'false';
                            out.push({ index: i++, role, tag, text: label, editable, selector, ...state,
                                       frame_url: frameUrl || '', occluded,
                                       type: inputType,
                                       name: el.getAttribute('name') || '',
                                       truncated_label: fullLabel.length > 80,
                                       disabled: !!(el.disabled || el.getAttribute('aria-disabled') === 'true'),
                                       visible: true,
                                       in_view: inView,
                                       x: Math.round(ax + r.width/2),
                                       y: Math.round(ay + r.height/2) });
                        }
                        // Descend into open shadow roots.
                        let hosts = [];
                        try { hosts = Array.from(root.querySelectorAll('*')).filter(e => e.shadowRoot); } catch (e) {}
                        for (const h of hosts) {
                            if (i >= 150) break;
                            const hr = h.getBoundingClientRect();
                            const hs = window.getComputedStyle(h);
                            if (hr.width === 0 || hr.height === 0
                                || hs.visibility === 'hidden' || hs.display === 'none') continue;
                            walk(h.shadowRoot, frameOff, frameUrl);
                        }
                        // Descend into same-origin iframes.
                        let frames = [];
                        try { frames = Array.from(root.querySelectorAll('iframe')); } catch (e) {}
                        for (const f of frames) {
                            if (i >= 150) break;
                            const fr = f.getBoundingClientRect();
                            const fs = window.getComputedStyle(f);
                            if (fr.width === 0 || fr.height === 0
                                || fs.visibility === 'hidden' || fs.display === 'none') continue;
                            let doc = null;
                            try { doc = f.contentDocument; } catch (e) { doc = null; }
                            if (!doc) {
                                // Cross-origin frame content is
                                // unobserved: partial, never clean.
                                if (!partial.includes('cross-origin iframe skipped'))
                                    partial.push('cross-origin iframe skipped');
                                continue;
                            }
                            walk(doc, { x: frameOff.x + fr.x + (f.clientLeft || 0),
                                        y: frameOff.y + fr.y + (f.clientTop || 0) },
                                 f.src || frameUrl || '');
                        }
                    };
                    walk(document, { x: 0, y: 0 }, '');
                    // Partial-inventory detectors (browser29):
                    // skeleton/spinner, canvas-only, closed
                    // shadow, virtualised list, PDF viewer and
                    // still-loading pages are not clean-empty.
                    try {
                        if (document.readyState !== 'complete')
                            partial.push('page still loading (readyState '
                                + document.readyState + ')');
                        if (document.contentType === 'application/pdf')
                            partial.push('pdf viewer tab: content not in DOM');
                        if (document.querySelector('[aria-busy="true"]')
                            || document.querySelector(
                                '[role="progressbar"]:not([aria-valuenow])'))
                            partial.push('loading indicators present; '
                                + 'DOM may be partial');
                        let bigCanvas = false;
                        for (const cv of document.querySelectorAll('canvas')) {
                            const cr = cv.getBoundingClientRect();
                            if (cr.width * cr.height
                                > window.innerWidth * vh * 0.25)
                                bigCanvas = true;
                        }
                        if (bigCanvas && out.length < 5)
                            partial.push('canvas-only content not in DOM');
                        let virtualTotal = 0;
                        for (const v of document.querySelectorAll(
                                '[aria-setsize],[aria-rowcount]')) {
                            const n = parseInt(
                                v.getAttribute('aria-setsize')
                                || v.getAttribute('aria-rowcount')
                                || '0', 10);
                            if (n > virtualTotal) virtualTotal = n;
                        }
                        if (virtualTotal > out.length + 5)
                            partial.push('virtualised list: only '
                                + 'rendered rows observed of '
                                + virtualTotal);
                        let closedShadow = 0;
                        for (const h of document.querySelectorAll('*')) {
                            if (h.tagName && h.tagName.includes('-')
                                && !h.shadowRoot
                                && h.childElementCount === 0) {
                                const hr = h.getBoundingClientRect();
                                if (hr.width > 40 && hr.height > 20)
                                    closedShadow++;
                            }
                            if (closedShadow > 3) break;
                        }
                        if (closedShadow)
                            partial.push('possible closed shadow DOM '
                                + 'content not walked');
                    } catch (e) {}
                    return { elements: out, partial_reasons: partial };
                }"""
            )
            partial_reasons = []
            if isinstance(elements, dict):
                raw_reasons = elements.get("partial_reasons")
                if isinstance(raw_reasons, list):
                    partial_reasons = [
                        r[:200] for r in raw_reasons[:10]
                        if isinstance(r, str) and r]
                elements = elements.get("elements")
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
                            "visible", "truncated_label",
                            "occluded"):
                    clean[key] = e.get(key) is True
                _fu = e.get("frame_url")
                clean["frame_url"] = _redact_url(_fu)[:4096] \
                    if isinstance(_fu, str) else ""
                clean["x"] = _coord(e.get("x"))
                clean["y"] = _coord(e.get("y"))
                for key in ("type", "name"):
                    if isinstance(e.get(key), str):
                        clean[key] = e[key][:200]
                # Toggle/selection/current state (crazy42),
                # judged by the one shared vocabulary: an
                # already-on shuffle/captions/filter must be
                # visible as on, or reasoning clicks it off.
                # aria-disabled evidence (crazy88) disables
                # the clean row by the same shared judgement,
                # even when a legacy row's disabled flag
                # disagrees.
                from friday.human.perception import (
                    clean_element_state,
                    element_blocked_evidence)
                clean["state"] = clean_element_state(e)
                if element_blocked_evidence({
                        k: v for k, v in e.items()
                        if str(k).replace("-", "").replace(
                            "_", "").lower()
                        in ("ariadisabled", "isariadisabled")}):
                    clean["disabled"] = True
                if _secret_label({**e, "text": ""}):
                    # A secret field's observed value is not a
                    # label to hand to reasoning/logs.
                    clean["text"] = "[redacted]"
                else:
                    from friday.browser_unknown import _bounded_note
                    clean["text"] = _bounded_note(clean["text"], 300)
                kept.append(clean)
            # Identity binding: every element is bound to this
            # observation + page, so a later click/fill on a
            # superseded list or another page is refused stale
            # instead of acting on a same-labelled element.
            self._observation_counter = getattr(
                self, "_observation_counter", 0) + 1
            _obs_id = f"obs-{self._observation_counter}"
            self._latest_observation_id = _obs_id
            for _el in kept:
                _el["observation_id"] = _obs_id
                _el["page_url"] = _redact_url(url)[:4096]
            dropped = len(elements) - len(kept)
            cap = _clamp_int(limit, 60, 0, 150)
            truncated = len(kept) > cap or len(elements) >= 150
            if len(url) > 4096 and not url_error:
                url_error = "url truncated"
            if len(title) > 1000 and not title_error:
                title_error = "title truncated"
            from friday.browser_unknown import _bounded_note as _bn
            result = {"observation_id": _obs_id,
                      "url": _redact_url(url)[:4096],
                      "title": _bn(title, 1000),
                      "elements": kept[:cap],
                      "ok": True, "settled": settled,
                      "truncated": truncated}
            result["settle_timed_out"] = settle_timed_out
            # Observing rebinds tab identity (browser29).
            self._note_expected(url)
            # Gated-content wall (crazy107): the observed
            # elements are the wall's, not the requested
            # content's; partial + human, never clean.
            _wall = _wall_kind(url, title)
            if _wall:
                result["wall"] = _wall
                result["human_required"] = True
                partial_reasons = partial_reasons + [
                    f"{_wall} wall: content gated, "
                    "human lane"]
            from urllib.parse import urlsplit as _osplit
            if _osplit(url).path.lower().endswith(".pdf") or \
                    any("pdf viewer" in r
                        for r in partial_reasons):
                result["pdf_viewer"] = True
                result["partial"] = True
                if not any("pdf viewer" in r
                           for r in partial_reasons):
                    partial_reasons = partial_reasons + [
                        "pdf viewer tab: content not in DOM"]
                    result["partial_reasons"] = partial_reasons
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
            if partial_reasons:
                result["partial_reasons"] = partial_reasons
                result["perception_error"] = (
                    (result.get("perception_error") + "; "
                     if result.get("perception_error") else "")
                    + "partial: " + "; ".join(partial_reasons))
            if settle_error or url_error or title_error \
                    or dropped or truncated or partial_reasons:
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
            _stale = _stale_identity(self, el, before)
            if _stale:
                return {"ok": False, "clicked_index": index,
                        "error": _stale, "stale": True}
            # Index ops share the stale-tab fence (crazy107):
            # an unbound legacy element carries no observation
            # stamp, so without this a user-navigated tab
            # would be clicked as if it were still ours.
            _fence = self._fence_error(before)
            if _fence:
                return {"ok": False, "clicked_index": index,
                        "error": _fence, "stale": True}
            loc, locator_error = await self._locate(el)
            if loc is None and locator_error and \
                    locator_error.startswith(
                        ("stale:", "ambiguous:")):
                # Live re-location cleanly found nothing, or
                # found duplicates: the frozen coordinates are
                # a stale/ambiguous identity, not a fallback
                # target (crazy132).
                return {"ok": False, "clicked_index": index,
                        "error": locator_error, "stale": True}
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
                              "url_before": _redact_url(before)}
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
                    # Our own click navigated: rebind
                    # identity (crazy107), else the next
                    # op is false-stale on our own landing.
                    self._note_expected(after)
                    result.update({"url_after": _redact_url(after),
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
                                  "url_before": _redact_url(before), "url_after": "",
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
            if el.get("occluded") is True:
                # Coordinate click would hit the sticky header
                # covering the target, not the target.
                return {"ok": False, "clicked_index": index,
                        "error": "element occluded (sticky "
                                 "header/overlay); coordinate "
                                 "click refused",
                        "occluded": True}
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
                _vp = _viewport_wh(self._page)
                if _coord(vy) is None or vy < 0 or vy > 20000 \
                        or (_vp and (el_x >= _vp[0]
                                     or vy >= _vp[1])):
                    # Outside the measured viewport (zoom/DPI
                    # mismatch) a coordinate click lands on
                    # whatever is actually there (crazy107).
                    raise ValueError(
                        "element viewport position unknown")
                await self._page.mouse.click(el_x, vy)
                result = {"ok": True, "clicked_index": index,
                          "text": el.get("text", "")[:200]
                          if isinstance(el.get("text"), str)
                          else "", "method": "coords",
                          "url_before": _redact_url(before)}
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
                # Our own click navigated: rebind
                # identity (crazy107), else the next
                # op is false-stale on our own landing.
                self._note_expected(after)
                result.update({"url_after": _redact_url(after),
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
                # ambiguous identity must not be clicked/filled,
                # and must not fall back to frozen coordinates
                # either (crazy132): the coords name whichever
                # duplicate happens to sit there now.
                raise ValueError(
                    f"ambiguous: locator ambiguous: "
                    f"{count} matches")
            return loc if count else None

        # Iframe-nested target (browser29): locate inside the
        # exact frame it was observed in.  Duplicate frame
        # URLs are ambiguous identity, never first-match.
        base_page = self._page
        frame_url = el.get("frame_url")
        if isinstance(frame_url, str) and frame_url:
            frames = getattr(self._page, "frames", None)
            matches = []
            if isinstance(frames, (list, tuple)):
                for fr in frames[:100]:
                    try:
                        if _redact_url(
                                getattr(fr, "url", None)
                                or "") == _redact_url(
                                frame_url):
                            matches.append(fr)
                    except Exception:
                        continue
            if len(matches) != 1:
                return None, (
                    "stale: iframe identity ambiguous/gone "
                    f"({len(matches)} frames match); "
                    "re-observe before acting")
            base_page = matches[0]
        selector = el.get("selector")
        try:
            if isinstance(selector, str) and selector \
                    and len(selector) <= 1000:
                loc = await _count(base_page.locator(selector))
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
                return None, "ambiguous: " + "; ".join(errors)
        if text and el.get("truncated_label") is True:
            errors.append(
                "element label truncated; text identity unproven")
            return None, "; ".join(errors)
        if text:
            try:
                loc = await _count(
                    base_page.get_by_text(text, exact=True))
                if loc is not None:
                    return loc, "; ".join(errors) or None
            except Exception as exc:
                errors.append(f"text locate failed: {_typed(exc)}")
                logger.warning("%s", errors[-1])
                if "ambiguous" in str(exc):
                    return None, "ambiguous: " + "; ".join(errors)
            # role-based for buttons/links
            try:
                role = "button" if tag == "button" else ("link" if tag == "a" else None)
                if role:
                    loc = await _count(
                        base_page.get_by_role(role, name=text, exact=True))
                    if loc is not None:
                        return loc, "; ".join(errors) or None
            except Exception as exc:
                errors.append(f"role locate failed: {_typed(exc)}")
                logger.warning("%s", errors[-1])
        if not errors and (selector or text):
            # Every live strategy answered cleanly with zero
            # matches: element is gone, identity is stale.
            return None, ("stale: element not found live; "
                          "re-observe before acting")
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
            # Scrolling is a mutation of the visible page:
            # share the stale-tab fence (crazy74).
            try:
                _cur = self._page.url
            except Exception:
                _cur = ""
            _fence = self._fence_error(_cur)
            if _fence:
                return {"ok": False, "stale": True,
                        "error": _fence}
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
            # Uploading into a tab the user has since taken
            # over sends the file to their page (crazy74).
            try:
                _cur = self._page.url
            except Exception:
                _cur = ""
            _fence = self._fence_error(_cur)
            if _fence:
                return {"ok": False, "stale": True,
                        "error": _fence}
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
                _stale = _stale_identity(
                    self, el,
                    _cur if isinstance(_cur, str) else "")
                if _stale:
                    return {"ok": False, "stale": True,
                            "error": _stale}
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
            # Clicking a download trigger on a tab the user
            # has since taken over acts on their page.
            try:
                _cur = self._page.url
            except Exception:
                _cur = ""
            _fence = self._fence_error(_cur)
            if _fence:
                return {"ok": False, "stale": True,
                        "error": _fence}
            _stale = _stale_identity(
                self, el, _cur if isinstance(_cur, str) else "")
            if _stale:
                return {"ok": False, "stale": True,
                        "error": _stale}
            loc, locator_error = await self._locate(el)
            if loc is None and locator_error and \
                    locator_error.startswith(
                        ("stale:", "ambiguous:")):
                # Gone/duplicate trigger: coordinate-clicking
                # the frozen spot downloads whatever sits
                # there now (crazy132).
                return {"ok": False, "stale": True,
                        "error": locator_error}
            try:
                async with self._page.expect_download(timeout=30000) as dl_info:
                    if loc is not None:
                        await loc.click(timeout=8000)
                    else:
                        if el.get("occluded") is True:
                            raise ValueError(
                                "element occluded (sticky "
                                "header/overlay); coordinate "
                                "click refused")
                        el_y, el_x = _coord(el.get("y")), _coord(el.get("x"))
                        scroll_y = await self._page.evaluate(
                            "window.scrollY")
                        if el_y is None or el_x is None or \
                                _coord(scroll_y) is None:
                            raise ValueError(
                                "element coordinates unknown")
                        vy = el_y - scroll_y
                        _vp = _viewport_wh(self._page)
                        if el_x < 0 or vy < 0 or vy > 20000 \
                                or (_vp and (el_x >= _vp[0]
                                             or vy >= _vp[1])):
                            raise ValueError(
                                "element coordinates unknown")
                        await self._page.mouse.click(el_x, vy)
                download = await dl_info.value
                # A download the browser reports as failed/
                # canceled/blocked is a failure however the
                # click landed (crazy74): never save-and-claim.
                _failure = None
                _failure_fn = getattr(download, "failure", None)
                if callable(_failure_fn):
                    try:
                        _failure = await _failure_fn()
                    except Exception as exc:
                        _failure = None
                        locator_error = locator_error or (
                            "download failure state unknown: "
                            f"{_typed(exc)}")
                if _failure:
                    out = {"ok": False,
                           "error": "download failed: "
                                    f"{str(_failure)[:300]}"}
                    if locator_error:
                        out["locator_error"] = locator_error
                    return out
                raw_name = download.suggested_filename or "download"
                # Suggested names are server-controlled: basename
                # only, never a path that escapes dest_dir.
                suggested = _os.path.basename(
                    str(raw_name).replace("\\", "/")) or "download"
                suggested = "".join(
                    c for c in suggested[:200]
                    if ord(c) >= 0x20 and ord(c) != 0x7f
                    and c not in '<>:"/\\|?*'
                    # Bidi/zero-width spoofing (crazy132):
                    # invoice<U+202E>fdp.exe renders as a PDF.
                    and not (0x200b <= ord(c) <= 0x200f
                             or 0x202a <= ord(c) <= 0x202e
                             or 0x2066 <= ord(c) <= 0x2069
                             or ord(c) == 0xfeff)) \
                    .strip(" .") or "download"
                if suggested.split(".")[0].strip().upper() in (
                        "CON", "PRN", "AUX", "NUL",
                        *(f"COM{i}" for i in range(1, 10)),
                        *(f"LPT{i}" for i in range(1, 10))):
                    suggested = "_" + suggested
                path = _os.path.join(dest_dir, suggested)
                # Keep both, case-insensitively: the target
                # filesystem (Windows) folds case, so
                # REPORT.pdf and report.pdf are one name there
                # and saving over it would destroy the old
                # file (crazy74).
                try:
                    _taken = {name.casefold() for name in
                              _os.listdir(dest_dir)}
                except Exception:
                    _taken = set()
                if suggested.casefold() in _taken or \
                        _os.path.lexists(path):
                    stem, ext = _os.path.splitext(suggested)
                    for n in range(1, 100):
                        cand = f"{stem} ({n}){ext}"
                        cand_path = _os.path.join(dest_dir, cand)
                        if cand.casefold() not in _taken and \
                                not _os.path.lexists(cand_path):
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
                # Exact read-back: the saved file and its size,
                # or partial-unknown.  save_as returning is not
                # proof the bytes are on disk (crazy74).
                try:
                    result["size_bytes"] = \
                        _os.path.getsize(path) \
                        if _os.path.isfile(path) else None
                except Exception:
                    result["size_bytes"] = None
                if result["size_bytes"] is None:
                    result["partial"] = True
                    result["perception_error"] = (
                        "saved download not found on disk; "
                        "size unknown")
                elif result["size_bytes"] == 0:
                    # Zero bytes is a failed/empty payload,
                    # not a clean download (crazy132).
                    result["partial"] = True
                    result["perception_error"] = (
                        "saved download is empty (0 bytes)")
                # An executable/script payload (including the
                # double-extension shape invoice.pdf.exe) is
                # saved only as a flagged partial: opening it
                # is a security decision, never implied clean.
                _ext = _os.path.splitext(suggested)[1] \
                    .lower().lstrip(".")
                if _ext in ("exe", "msi", "bat", "cmd", "com",
                            "scr", "ps1", "psm1", "vbs", "vbe",
                            "js", "jse", "jar", "dll", "sys",
                            "reg", "cpl", "hta", "lnk", "msp",
                            "sh", "apk", "dmg", "pkg", "deb",
                            "rpm", "appimage",
                            # Script-bearing / shortcut /
                            # installer shapes (crazy132).
                            "html", "htm", "svg", "msix",
                            "appx", "msixbundle", "url",
                            "scf", "wsf", "wsh", "gadget",
                            "application", "iso", "img"):
                    result["dangerous_extension"] = True
                    result["partial"] = True
                    result.setdefault(
                        "perception_error",
                        "download is an executable/installer "
                        f"(.{_ext}); opening it needs the user")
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
            try:
                _cur_url = self._page.url
            except Exception:
                _cur_url = ""
            _stale = _stale_identity(
                self, el, _cur_url if isinstance(_cur_url, str)
                else "")
            if _stale:
                return {"ok": False, "filled_index": index,
                        "verified": False, "error": _stale,
                        "stale": True}
            _fence = self._fence_error(
                _cur_url if isinstance(_cur_url, str) else "")
            if _fence:
                return {"ok": False, "filled_index": index,
                        "verified": False, "error": _fence,
                        "stale": True}
            # Prefer a live locator: scroll into view + fill (handles off-screen,
            # actionability, and most input widgets reliably).
            loc, locator_error = await self._locate(el)
            if loc is None and locator_error and \
                    locator_error.startswith(
                        ("stale:", "ambiguous:")):
                return {"ok": False, "filled_index": index,
                        "verified": False,
                        "error": locator_error, "stale": True}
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
                            met = _fill_verified(landed, value)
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
            if el.get("occluded") is True:
                return {"ok": False, "filled_index": index,
                        "verified": False, "occluded": True,
                        "error": "element occluded (sticky "
                                 "header/overlay); coordinate "
                                 "click refused"}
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
            _vp = _viewport_wh(self._page)
            if vy < 0 or vy > 20000 or (
                    _vp and (el_x >= _vp[0] or vy >= _vp[1])):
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
                met = _fill_verified(landed, value)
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
            try:
                _cur = self._page.url
            except Exception:
                _cur = ""
            _fence = self._fence_error(_cur)
            if _fence:
                return {"ok": False, "key": key, "stale": True,
                        "error": _fence}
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
                result["url"] = _redact_url(url)[:4096]
                self._note_expected(url)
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
            _fence = self._fence_error(before)
            if _fence:
                return {"ok": False, "x": x, "y": y,
                        "stale": True, "error": _fence}
            _vp = _viewport_wh(self._page)
            if _vp and (x >= _vp[0] or y >= _vp[1]):
                # Outside the measured viewport the click
                # cannot land on the intended element
                # (zoom/DPI mismatch, crazy107).
                return {"ok": False, "x": x, "y": y,
                        "error": "click coordinates outside "
                                 f"viewport {_vp[0]}x{_vp[1]}; "
                                 "not clicking"}
            await self._page.mouse.click(x, y)
            result = {"ok": True, "x": x, "y": y, "url_before": _redact_url(before)}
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
                result["url_after"] = _redact_url(after)
                self._note_expected(after)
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
        # Query fence (crazy107): a secret-bearing query must
        # never leave in a search URL, however it was routed
        # here.  The planner refuses these too; the lane that
        # actually sends enforces it last.
        from friday.secrets_text import contains_secret
        if contains_secret(query) or _pii_query(query):
            self._error = ("search query refused: it carries "
                           "a secret/PII value")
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
            reopened, reopen_error = \
                await self._ensure_live_page()
            if reopen_error:
                return {"query": query, "text": "", "links": [],
                        "ok": False, "engine": engine,
                        "error": reopen_error}
            await self._page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            try:
                self._note_expected(self._page.url)
            except Exception as exc:
                # Expected-URL tracking lost: later fence
                # checks judge against the stale expectation,
                # so the loss must be visible, not silent.
                logger.warning(
                    "search expected-url note failed: %s",
                    _typed(exc))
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
                kept = []
                for entry in links[:100]:
                    if not (isinstance(entry, dict)
                            and isinstance(
                                entry.get("text"), str)
                            and isinstance(
                                entry.get("href"), str)):
                        continue
                    _link = {
                        "text": entry["text"][:200],
                        "href": _redact_url(
                            entry["href"])[:4096]}
                    if _sponsored_text(entry["text"]):
                        _link["sponsored"] = True
                    kept.append(_link)
                if len(kept) != len(links):
                    links_error = (
                        f"dropped {len(links) - len(kept)} "
                        "malformed search link(s)")
                # Redacted/sponsored-marked shape always
                # (crazy132), not only when a link dropped.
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
            # CAPTCHA/verification wall (crazy107): blocked
            # search text is not results; human lane exactly
            # once, never a retry/bypass loop.
            if _wall_kind("", "", text) == "captcha":
                result["partial"] = True
                result["human_required"] = True
                result["captcha"] = True
                result["wall"] = "captcha"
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
            return _redact_url(url)[:4096]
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
                         "active": pg is self._page,
                         "closed": self._page_closed(pg),
                         "internal": False,
                         # Own-tab identity is ours to state;
                         # pinned/muted/audible are not exposed
                         # by the CDP page: unknown (None),
                         # never a fabricated False (crazy107).
                         "own_tab": pg is self._page and
                         getattr(self, "_own_tab", False) is True,
                         "pinned": None, "muted": None,
                         "audible": None, "incognito": None}
                try:
                    url = pg.url
                    if not isinstance(url, str):
                        raise TypeError(
                            f"url is {type(url).__name__}, not str")
                    entry["url"] = _redact_url(url)[:4096]
                    entry["internal"] = url.strip().lower(
                        ).startswith((
                            "chrome://", "chrome-extension://",
                            "devtools://",
                            "chrome-untrusted://",
                            "view-source:"))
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
            if self._page_closed(pg):
                # Switching to a dead tab would strand every
                # later op; keep the current working tab.
                return {"ok": False, "index": index,
                        "error": f"tab {index} is closed; "
                                 "working tab unchanged"}
            _same_tab = pg is self._page
            self._previous_page = self._page
            self._page = pg
            self._page_crashed = False
            self._expected_url = ""
            if not _same_tab:
                # Explicit switch = explicit adoption of
                # that tab.  Switching to the tab already
                # ours changes no identity (crazy107).
                self._adopted_existing_tab = True
                self._own_tab = False
            self._latest_observation_id = ""
            dialog_ok = self._attach_dialog_handler(pg)
            result = {"ok": True, "index": index, "url": "",
                      "switched": True, "brought_to_front": True,
                      "own_tab": getattr(
                          self, "_own_tab", False) is True,
                      "dialog_handler": dialog_ok}
            try:
                url = pg.url
                if not isinstance(url, str):
                    raise TypeError(
                        f"url is {type(url).__name__}, not str")
                result["url"] = _redact_url(url)[:4096]
                self._note_expected(url)
                result["internal"] = url.strip().lower(
                    ).startswith((
                        "chrome://", "chrome-extension://",
                        "devtools://", "chrome-untrusted://",
                        "view-source:"))
                if result["internal"]:
                    # An extension popup / internal page is
                    # not the web page its title may mimic:
                    # switched, but partial identity.
                    result["partial"] = True
                    result["perception_error"] = (
                        "switched to an internal/extension "
                        "page, not a web page")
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
