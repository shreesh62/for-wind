"""Surfaces: the hands. One protocol, real adapters lazy-loaded.

A surface is anything a human uses: the real Chrome profile, a Windows
app. No service connectors anywhere -- Gmail is a website JARVIS opens,
Maps is a website JARVIS opens, exactly like its user does.

Adapters import their heavy dependencies only when constructed, so the
core stays light and tests run with fakes. Windows-only code is guarded
and raises a clear error elsewhere instead of crashing import.
"""

from __future__ import annotations

import logging
import platform
import re
import sys
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from friday.human.perception import (
    DOM_SNAPSHOT_JS, Element, Observation, observation_from_dom,
    observation_from_uia,
)
from friday.exc_note import exc_note

log = logging.getLogger("jarvis.surfaces")


class SurfaceUnavailable(RuntimeError):
    """Adapter cannot run here (wrong OS / dependency not installed)."""


class TaskCancelled(SurfaceUnavailable):
    """The user cancelled while a surface routine was mid-step.

    Raised from inside long routines (dialog scans, tab close,
    open polls) so cancel confirms in seconds instead of only
    between steps -- a stuck reopen previously sat in
    "cancelling" for the whole harness timeout.  Never retryable:
    retrying a cancelled action is the opposite of stopping."""

    retryable = False
    cancelled = True


def _safe_iface(ctrl, name):
    """UIA pattern interface or None, never raising.

    pywinauto pattern properties (iface_selection_item,
    iface_value, ...) are lazy properties that RAISE a bare
    NoPatternInterfaceError -- empty str(exc) -- when the
    element lacks the pattern, instead of returning None.
    getattr's default only suppresses AttributeError, so an
    unguarded getattr on a pattern-less CEF row killed every
    activation mode identically before any click (overlay77
    PC smoke: exact rows visible, invoke/auto/open all
    "raised: ;").  Pattern access is best-effort everywhere:
    unreadable means absent, never fatal."""
    try:
        return getattr(ctrl, name, None)
    except Exception as exc:
        if isinstance(exc, TaskCancelled):
            raise
        log.debug("UIA pattern %s unreadable: %s",
                  name, _exc_note(exc))
        return None


def _exc_note(exc) -> str:
    """Exception diagnostic that always names the type.

    Bare TimeoutError / queue.Empty / StopIteration and some
    COM/UIA errors stringify to "" -- formatting only
    ``{exc}`` turned every activation failure on the
    overlay77 PC smoke into "raised: ;", hiding which layer
    failed and making the next fix blind.  Type first, then
    the message when there is one."""
    return exc_note(exc, limit=2000)


# Delivery dispositions (overlay79, Skydive-alternative
# discipline adapted licence-clean: Freefall/Cua/agent-desktop
# pattern ladder + agent-desktop disposition names).  A click
# method returning is delivery, not proof: callers verify the
# end state and only then mark delivered_verified.  Retry is
# safe only for not_delivered; an uncertain dispatch (method
# raised after it may have acted) must never be repeated to
# "test" whether it landed.
DELIVERY_NOT_DELIVERED = "not_delivered"
DELIVERY_UNVERIFIED = "delivered_unverified"
DELIVERY_VERIFIED = "delivered_verified"
DELIVERY_UNCERTAIN = "delivery_uncertain"

_PATTERN_IFACES = {
    "invoke": "iface_invoke",
    "select": "iface_selection_item",
    "toggle": "iface_toggle",
    "expand": "iface_expand_collapse",
    "collapse": "iface_expand_collapse",
}

# Exception type names that prove the dispatch never happened
# (pattern absent / element not actionable / wrong call shape),
# so the next ladder rung may safely be tried.  Anything else
# raised by a dispatch method is delivery_uncertain.
_NOT_DELIVERED_EXC = frozenset({
    "NoPatternInterfaceError", "AttributeError",
    "NotImplementedError", "TypeError",
    "ElementNotVisible", "ElementNotEnabled",
    "ElementNotFound", "InvalidElementState",
})


def _record_error(owner, attr, context, exc) -> str:
    """Typed diagnostic for a best-effort handler.

    A swallowed failure must never read as clean, empty,
    verified or successful: the exception type is named on
    the owner's ``last_*_error`` attribute (and the shared
    ``last_surface_error``) even when the handler's own
    fail-closed default (False / None / unknown / a later
    downstream proof) is what keeps the routine honest.
    Recording never raises and never logs at warning level:
    these handlers sit inside per-element scans, so the
    attribute is the evidence, not a log storm."""
    note = f"{context} failed: {_exc_note(exc)}"
    try:
        setattr(owner, attr, note)
        setattr(owner, "last_surface_error", note)
    except Exception:
        try:
            log.debug("%s", note)
        except Exception:
            return note
    return note

def _private_capture_path(prefix: str) -> str:
    """Unguessable 0600 temp PNG path (mkstemp), fd closed.

    Timestamp/uuid names in the shared temp dir were
    predictable or world-readable by default umask: another
    local process could pre-plant or read a screenshot of
    the user's screen.  mkstemp creates O_EXCL 0600."""
    import os
    import tempfile
    fd, path = tempfile.mkstemp(prefix=prefix, suffix=".png")
    os.close(fd)
    return path


def _discard_capture(path) -> bool:
    """Delete a temp capture we own; never raises.

    A failed unlink leaks a screenshot of the user's screen
    in the shared temp dir: retry once, then log the type
    (never the path/content) instead of erasing it.
    Returns whether the capture is gone."""
    if not path:
        return True
    from pathlib import Path
    for _attempt in range(2):
        try:
            Path(str(path)).unlink(missing_ok=True)
            return True
        except Exception as exc:
            last = exc
    import logging
    logging.getLogger("jarvis.surfaces").warning(
        "temp capture discard failed: %s", _exc_note(last))
    return False


def _vision_evidence_command(fn):
    """Append per-command vision counters to evidence/errors.

    Counters (captures/ocr_calls/vision_calls/latency/withheld)
    must appear in the command evidence or error itself: an
    observer reading only the answer must be able to verify
    JARVIS saw (or honestly did not need to).  Nested surface
    calls (write_file -> open) count once, at the outermost
    command, so the delta is the whole command's.
    """
    import functools

    def assemble(vision, pointer_note, aware, diag, body,
                 evidence_prefix=False):
        """Order evidence so truncation cannot hide the key
        counters: vision counters first, then the producer's
        lead segment (its headline outcome counters, e.g. a
        media skip count), then diagnostics (pointer, desktop
        awareness, modal recovery -- all kept, none dropped),
        then the remaining detail.  Diagnostics vary in length
        with the real desktop (a real pointer note alone is
        ~70 chars and is empty off Windows), so bundling any
        of them ahead of the lead segment pushes those counters
        past where a harness truncates the answer, on the real
        machine only.  An unsegmented body has no delineated
        headline, so diagnostics keep their place ahead of it.
        """
        diags = " ".join(d for d in (aware, diag) if d)
        diagnostics = [d for d in (pointer_note, diags) if d]
        if " | " in body:
            first, rest = body.split(" | ", 1)
            parts = [vision, first, *diagnostics, rest]
        else:
            parts = [vision, *diagnostics, body]
        text = " | ".join(p for p in parts if p)
        return "evidence: " + text if evidence_prefix else text

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        loop = getattr(self, "_vision_loop", None)
        depth = int(getattr(self, "_vision_command_depth", 0))
        if loop is None or depth:
            self._vision_command_depth = depth + 1
            try:
                return fn(self, *args, **kwargs)
            finally:
                self._vision_command_depth = depth
        before = loop.stats_snapshot()
        self._vision_command_depth = 1
        self._modal_recovery_diag = ""
        self._desktop_awareness_diag = ""
        # Whole-command pointer guarantee: an app/OS warp or a
        # missed inner return must not strand the real pointer;
        # a gradual human trajectory is attributed user-moved
        # and left alone. Landing is cleared so a stale landing
        # from a previous command cannot claim this move.
        self._pointer_landing = None
        guard = None
        guard_error = ""
        try:
            guard = self._pointer_command_guard()
            guard.__enter__()
        except Exception as exc:
            # Proceeding unguarded must never read as the
            # pointer guarantee holding: name it in the
            # command evidence (same contract as
            # _click_control's unguarded lane).
            guard = None
            guard_error = ("pointer-guard unavailable: "
                           + _exc_note(exc))
            self.last_pointer_error = guard_error
        # Live guard: every JARVIS landing is recorded on it
        # as it happens (intermediate clicks included), and
        # coordinate actions can yield to a human glide.
        self._active_pointer_guard = guard
        if guard is not None and hasattr(
                guard, "note_pre_move"):
            rest = getattr(self, "_pointer_rest", None)
            rest_at = getattr(
                self, "_pointer_rest_at", None)
            try:
                fresh = rest is not None and (
                    rest_at is None
                    or (self._finite_number(rest_at) is not None
                        and self._clock()
                        - float(rest_at) < 300.0))
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_pointer_error",
                              "_vision_evidence_command.wrapper", exc)
                fresh = False
            if fresh:
                try:
                    guard.note_pre_move(rest)
                except Exception as exc:
                    guard_error = (
                        "pointer-guard pre-move note failed: "
                        + _exc_note(exc))
                    self.last_pointer_error = guard_error
        pointer_note = guard_error

        def finish_pointer():
            nonlocal pointer_note
            self._active_pointer_guard = None
            if guard is None:
                return
            try:
                landing = getattr(
                    self, "_pointer_landing", None)
                if landing is not None:
                    guard.expect(landing)
                guard.__exit__(None, None, None)
                pointer_note = "; ".join(
                    n for n in (guard_error,
                                getattr(guard, "evidence", ""))
                    if n)
                self.last_pointer_evidence = pointer_note
                # Resting point for the next command's
                # pre-move check: the user's final point when
                # they took the pointer, else the restored
                # origin.  Unknown final/origin records
                # nothing rather than guessing.
                # Rest only from verified post-restore
                # readback; unknown/restore-failed clears it
                # instead of poisoning the next pre-move
                # check with an assumed origin.
                post = getattr(guard, "post", None)
                if post is not None:
                    self._pointer_rest = post
                    try:
                        self._pointer_rest_at = self._clock()
                    except Exception as exc:
                        if isinstance(exc, TaskCancelled):
                            raise
                        _record_error(self, "last_pointer_error",
                                      "_vision_evidence_command.wrapper.finish_pointer", exc)
                        self._pointer_rest_at = None
                else:
                    self._pointer_rest = None
                    self._pointer_rest_at = None
            except Exception as exc:
                # Restore/exit failure: the pointer may be
                # stranded.  Erasing it (pointer_note="") made
                # a stranded cursor indistinguishable from a
                # clean return; name it in evidence instead.
                pointer_note = (
                    "pointer-guard restore failed: "
                    + _exc_note(exc))
                self.last_pointer_error = pointer_note
                self._pointer_rest = None
                self._pointer_rest_at = None

        try:
            result = fn(self, *args, **kwargs)
        except BaseException as exc:
            finish_pointer()
            self._vision_command_depth = 0
            vision = loop.evidence_suffix(before)
            suffix = vision
            if pointer_note:
                suffix = f"{suffix} | {pointer_note}"
            self.last_vision_counters = suffix
            if isinstance(exc, SurfaceUnavailable) and \
                    "vision-counters[" not in str(exc):
                # Vision + lead counters FIRST: harness /
                # answer truncation must not hide them (smoke
                # T02/T10 counters were appended past the cut).
                diag = getattr(
                    self, "_modal_recovery_diag", "") or ""
                aware = getattr(
                    self, "_desktop_awareness_diag", "") or ""
                exc.args = (assemble(
                    vision, pointer_note, aware, diag,
                    str(exc)),)
            raise
        finish_pointer()
        self._vision_command_depth = 0
        vision = loop.evidence_suffix(before)
        suffix = vision
        if pointer_note:
            suffix = f"{suffix} | {pointer_note}"
        self.last_vision_counters = suffix
        if isinstance(result, str) and result and \
                "vision-counters[" not in result:
            diag = getattr(self, "_modal_recovery_diag", "") or ""
            aware = getattr(
                self, "_desktop_awareness_diag", "") or ""
            if result.startswith("evidence:"):
                body = result[len("evidence:"):].strip()
                return assemble(
                    vision, pointer_note, aware, diag, body,
                    evidence_prefix=True)
            return assemble(
                vision, pointer_note, aware, diag, result)
        return result

    return wrapper


@runtime_checkable
class Surface(Protocol):
    name: str

    def observe(self) -> Observation: ...
    def open(self, target: str) -> None: ...        # URL or app name
    def click(self, element: Element) -> None: ...
    def type_text(self, element: Optional[Element], text: str,
                  *, allow_submit_keys: bool = False) -> None: ...
    def press_key(self, key: str) -> None: ...
    def scroll(self, direction: str = "down", amount: int = 3) -> None: ...
    def screenshot(self) -> str: ...                # returns a ref/path


def _parse_inet_aton(host: str):
    """Parse every IPv4 spelling inet_aton/Chrome accepts: dotted
    decimal, short forms (127.1), single integer, and hex (0x7f.1,
    0x7f000001) / octal (0177.0.0.1, 127.000.0.1) parts. Returns
    an IPv4Address or None if the host is not a numeric form."""
    import ipaddress
    host = (host or "").strip().lower().rstrip(".")
    if not host or ":" in host:
        return None
    parts = host.split(".")
    if len(parts) > 4:
        return None
    values = []
    for part in parts:
        if not part:
            return None
        try:
            if part.startswith("0x"):
                value = int(part, 16)
            elif len(part) > 1 and part.startswith("0") \
                    and part.isdigit():
                value = int(part, 8)
            elif part.isdigit():
                value = int(part, 10)
            else:
                return None
        except ValueError:
            return None
        values.append(value)
    for value in values[:-1]:
        if value > 255:
            return None
    last_bits = 8 * (5 - len(values))
    if values[-1] >= (1 << last_bits):
        return None
    addr = values[-1]
    for i, value in enumerate(values[:-1]):
        addr |= value << (24 - 8 * i)
    return ipaddress.IPv4Address(addr)


def _numeric_looking(host: str) -> bool:
    parts = host.rstrip(".").split(".")
    return all(p and (p.isdigit() or p.startswith("0x"))
               for p in parts)


def _is_loopback_host(host: str) -> bool:
    """Loopback in every spelling a URL parser accepts: localhost.,
    127.1, 0.0.0.0, ::1, 2130706433, 0x7f000001, 0177.0.0.1. The
    operator must not be aimed at JARVIS's own local API."""
    import ipaddress
    host = (host or "").strip().lower().rstrip(".")
    if host in ("localhost",) or host.endswith(".localhost"):
        return True
    ip = _parse_inet_aton(host)
    if ip is not None:
        return ip.is_loopback or ip.is_unspecified
    try:
        parsed = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return parsed.is_loopback or parsed.is_unspecified


def ssrf_refusal(target: str) -> Optional[str]:
    """Operator-open SSRF guard: the browser/desktop hand must
    never be aimed at a non-global address -- loopback (JARVIS's
    own API), private LAN (10/8, 172.16/12, 192.168/16, CGNAT),
    link-local cloud-metadata (169.254.0.0/16, fe80::/10),
    unspecified/reserved -- in any inet_aton spelling, nor at
    metadata/mDNS/intranet hostnames. Returns a refusal reason or
    None. Non-URL targets (app names) return None; scheme policy
    lives in the surfaces/composite.

    This literal check alone does not cover a public hostname
    whose DNS resolves (or rebinds) to a private address.
    Server-side fetches close that fully via resolve+validate+pin
    (friday.safety.web_fetch.pinned_fetch). Browser navigation
    adds a resolve-and-validate pre-check
    (resolved_private_refusal) but Chrome re-resolves itself, so
    a TOCTOU window remains there; it is documented in
    web_fetch, not claimed fixed."""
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
            host.endswith((".metadata.google.internal",
                           ".local", ".internal", ".home.arpa")):
        return (f"refusing to open metadata/intranet host {host} "
                "from the operator (SSRF guard)")
    if _is_loopback_host(host):
        return ("refusing to open localhost/loopback from the "
                "operator (own API protection, SSRF guard)")
    ip = _parse_inet_aton(host)
    if ip is None and _numeric_looking(host):
        return (f"refusing to open malformed numeric host {host} "
                "from the operator (SSRF guard)")
    if ip is None:
        try:
            ip = ipaddress.ip_address(host.split("%")[0])
        except ValueError:
            ip = None
    if ip is not None and not ip.is_global:
        return (f"refusing to open non-global address {host} "
                f"({ip}) from the operator: private/LAN/metadata "
                "targets are not operator destinations (SSRF guard)")
    return None


def submit_keys_in(text: str) -> str:
    """Newline/tab/control characters that act as Enter/Tab (or
    worse) when typed into a focused app. Typing them raw can
    submit a draft/form mid-type; callers must opt in explicitly
    with allow_submit_keys tied to a confirm gate, or segment."""
    return "".join(sorted({ch for ch in (text or "")
                           if ch in "\n\r\t" or ord(ch) < 0x20}))


def _refuse_submit_keys(text: str, allow: bool, where: str) -> None:
    bad = submit_keys_in(text)
    if bad and not allow:
        names = ", ".join(
            {"\n": "newline", "\r": "carriage-return",
             "\t": "tab"}.get(ch, f"control U+{ord(ch):04X}")
            for ch in bad)
        raise SurfaceUnavailable(
            f"refusing to type {names} into {where}: it would act "
            "as Enter/Tab and can submit mid-type. Segment the "
            "text or pass allow_submit_keys behind a confirm gate.")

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
        self._resolver = None  # injectable for hermetic tests
        self.last_locator_error = ""
        self.last_surface_error = ""

    @classmethod
    def connect_cdp(cls, endpoint: str, *,
                    profile_label: str = "",
                    is_dedicated_fallback: bool = False,
                    verify_fn=None,
                    playwright_factory=None) -> "BrowserSurface":
        from friday.actions.chrome_profiles import (
            ChromeProfileError, verify_cdp_is_real_chrome)
        verify = verify_fn or verify_cdp_is_real_chrome
        try:
            verify(endpoint)
        except ChromeProfileError as exc:
            raise SurfaceUnavailable(_exc_note(exc)) from exc
        if playwright_factory is not None:
            pw = playwright_factory()
        else:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise SurfaceUnavailable(
                    "playwright not installed; browser surface "
                    "unavailable") from exc
            pw = sync_playwright().start()
        # Playwright API naming only; endpoint verified real Chrome.
        browser = pw.chromium.connect_over_cdp(endpoint)
        contexts = list(getattr(browser, "contexts", None) or [])
        if not contexts:
            raise SurfaceUnavailable(
                "verified Chrome endpoint exposes no browser "
                "context; refusing to create a fresh context and "
                "label it as the real profile")
        # JARVIS works in its OWN new tab inside the real profile's
        # existing default context (same logins). It never reuses
        # the user's existing tab (open() would navigate it away)
        # and never new_context(), which is not the logged-in
        # profile context.
        context = contexts[0]
        page = context.new_page()
        surface = cls(page, profile_label=profile_label or
                      "Real Chrome profile (verified CDP endpoint)",
                      is_dedicated_fallback=is_dedicated_fallback)
        surface._pw = pw  # keep alive
        surface._browser = browser
        surface._context = context
        surface._own_tab = True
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
                raise SurfaceUnavailable(_exc_note(exc)) from exc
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
            # DNS-rebinding pre-check: a public-looking hostname
            # resolving to private/metadata is refused before
            # Chrome navigates. Chrome re-resolves, so a TOCTOU
            # window remains (documented in web_fetch); positive
            # private answers are still caught here.
            from friday.safety.web_fetch import (
                resolved_private_refusal)
            refusal = resolved_private_refusal(
                target, resolver=self._resolver)
            if refusal:
                raise SurfaceUnavailable(refusal)
        self._require_page().goto(target, wait_until="domcontentloaded")
        return f"evidence: browser navigated to {target}"

    def _locator(self, element: Element) -> Any:
        self.last_locator_error = ""
        page = self._require_page()
        selector = element.attrs.get("selector")
        if selector:
            loc = page.locator(selector)
            try:
                count = loc.count()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_locator_error",
                              "BrowserSurface._locator", exc)
                # Unknown match count is not exactly one:
                # .first would click a guess.
                raise SurfaceUnavailable(
                    f"selector {selector!r} match count "
                    f"unknown at click time: "
                    f"{_exc_note(exc)}") from exc
            if count > 1 and element.label:
                # Shared selector, distinct identity (account
                # chooser buttons): narrow by exact visible
                # text; only a unique narrowing may proceed.
                try:
                    narrowed = loc.filter(
                        has_text=element.label)
                    if narrowed.count() == 1:
                        return narrowed.first
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_locator_error",
                                  "BrowserSurface._locator", exc)
            if count != 1:
                # Duplicate ids happen; .first would click a guess.
                raise SurfaceUnavailable(
                    f"ambiguous/stale selector {selector!r}: "
                    f"{count} matches at click time"
                    + (f"; narrowing by label failed: "
                       f"{self.last_locator_error}"
                       if self.last_locator_error else ""))
            return loc.first
        if element.label:
            loc = page.get_by_text(element.label, exact=True)
            try:
                count = loc.count()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_locator_error",
                              "BrowserSurface._locator", exc)
                raise SurfaceUnavailable(
                    f"element {element.label!r} match count "
                    f"unknown at click time: "
                    f"{_exc_note(exc)}") from exc
            if count != 1:
                raise SurfaceUnavailable(
                    f"ambiguous/stale element {element.label!r}: "
                    f"{count} matches at click time")
            return loc.first
        raise SurfaceUnavailable(f"cannot locate element {element.ref!r}")

    def click(self, element: Element) -> None:
        self._locator(element).click()

    def type_text(self, element: Optional[Element], text: str,
                  *, allow_submit_keys: bool = False) -> None:
        page = self._require_page()
        if element is not None:
            # fill() sets the field value; no Enter is synthesised,
            # so multi-line textarea/composer text is safe here.
            loc = self._locator(element)
            loc.click()
            loc.fill(text)
        else:
            _refuse_submit_keys(text, allow_submit_keys,
                                "the focused browser page")
            page.keyboard.type(text)

    def press_key(self, key: str) -> str:
        # Media keys have no chord spelling; press them directly.
        media = {"media_play_pause": "MediaPlayPause",
                 "mediaplaypause": "MediaPlayPause",
                 "media_next": "MediaNextTrack",
                 "medianexttrack": "MediaNextTrack",
                 "media_previous": "MediaPreviousTrack",
                 "mediaprevioustrack": "MediaPreviousTrack",
                 "media_stop": "MediaStop",
                 "mediastop": "MediaStop"}
        named = media.get(str(key).strip().lower())
        if named:
            self._require_page().keyboard.press(named)
            return f"key {key} sent to the browser page"
        # Combos included (ctrl+l, ctrl+a, alt+f4): the desktop
        # allowlist parser is shared so both hands accept the
        # same key language.
        modifiers, main = parse_key_combo(key)
        names = {"ENTER": "Enter", "TAB": "Tab", "ESC": "Escape",
                 "SPACE": "Space", "BACKSPACE": "Backspace",
                 "DELETE": "Delete", "HOME": "Home", "END": "End",
                 "PAGEUP": "PageUp", "PAGEDOWN": "PageDown",
                 "UP": "ArrowUp", "DOWN": "ArrowDown",
                 "LEFT": "ArrowLeft", "RIGHT": "ArrowRight"}
        main = names.get(main, main)
        mods = {"ctrl": "Control", "alt": "Alt",
                "shift": "Shift", "win": "Meta"}
        combo = "+".join([mods[m] for m in modifiers] + [main])
        self._require_page().keyboard.press(combo)
        return f"key {key} sent to the browser page"

    def scroll(self, direction: str = "down", amount: int = 3) -> None:
        if direction not in ("down", "up"):
            raise SurfaceUnavailable(
                f"scroll direction {direction!r} not understood")
        amount = DesktopSurface._finite_int(amount, 3, 0, 100)
        dy = 600 * amount * (1 if direction == "down" else -1)
        self._require_page().mouse.wheel(0, dy)

    def screenshot(self) -> str:
        page = self._require_page()
        shot = getattr(page, "screenshot", None)
        if shot is None:
            raise SurfaceUnavailable(
                "browser page has no screenshot capability")
        from pathlib import Path
        path = Path(_private_capture_path("jarvis-browser-"))
        try:
            data = shot(path=str(path))
            if (not path.is_file()
                    or path.stat().st_size == 0) and data:
                path.write_bytes(data)
            if not path.is_file() \
                    or path.stat().st_size == 0:
                raise SurfaceUnavailable(
                    "browser screenshot empty")
        except Exception:
            # A failed/empty capture is not evidence; the
            # partial frame must not linger in temp.
            _discard_capture(path)
            raise
        return str(path)


# ---------------------------------------------------------------- desktop
_KEY_NAMES = {
    "enter": "ENTER", "return": "ENTER", "tab": "TAB",
    "esc": "ESC", "escape": "ESC", "space": "SPACE",
    "backspace": "BACKSPACE", "delete": "DELETE", "del": "DELETE",
    "home": "HOME", "end": "END", "pageup": "PAGEUP",
    "pagedown": "PAGEDOWN", "up": "UP", "down": "DOWN",
    "left": "LEFT", "right": "RIGHT",
    "arrowup": "UP", "arrowdown": "DOWN",
    "arrowleft": "LEFT", "arrowright": "RIGHT",
}
_MODIFIERS = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt",
              "shift": "shift", "win": "win", "windows": "win",
              "meta": "win", "cmd": "win", "super": "win"}


def parse_key_combo(key: str):
    """'ctrl+k' / 'win+l' / 'alt+f4' / 'Enter' -> (modifiers, key).

    Raises SurfaceUnavailable for anything outside the allowlist
    (named keys, F1-F12, single alphanumerics, with ctrl/alt/
    shift/win modifiers).  The old surface rejected every combo,
    so lock-screen (win+l) and app shortcuts could never run."""
    parts = [p.strip().lower() for p in str(key or "").split("+")
             if p.strip()]
    if not parts:
        raise SurfaceUnavailable("empty key")
    modifiers = []
    for part in parts[:-1]:
        if part not in _MODIFIERS:
            raise SurfaceUnavailable(
                f"key modifier {part!r} not on the allowlist")
        modifiers.append(_MODIFIERS[part])
    main = parts[-1]
    if main in _KEY_NAMES:
        main = _KEY_NAMES[main]
    elif re.fullmatch(r"f(?:[1-9]|1[0-2])", main):
        main = main.upper()
    elif len(main) == 1 and main.isalnum():
        main = main.upper() if modifiers else main
    else:
        raise SurfaceUnavailable(
            f"key {key!r} not on the desktop allowlist")
    return modifiers, main


def _pywinauto_keys(modifiers, main: str) -> str:
    """pywinauto send_keys syntax for a parsed combo."""
    if not modifiers:
        if len(main) == 1:
            return main
        return "{%s}" % main
    prefix = ""
    for mod in modifiers:
        prefix += {"ctrl": "^", "alt": "%", "shift": "+"}.get(mod, "")
    body = main if len(main) == 1 else "{%s}" % main
    if "win" in modifiers:
        # No ^/%/+ spelling for the Windows key in send_keys.
        return "{LWIN down}" + prefix + body + "{LWIN up}"
    return prefix + body


# ------------------------------------------------- file dialog identity
_STALE_FILE_PHRASES = (
    "cannot find", "could not find", "can't find", "can not find",
    "couldn't find", "cannot locate", "could not locate",
    "unable to find", "unable to open", "no such file",
    "file is missing",
    "does not exist", "doesn't exist", "no longer exists",
    "file not found", "cannot open", "could not open",
    "no longer available", "has been moved or deleted",
    "moved, renamed, or deleted",
    "check the spelling", "verify that the file exists",
)
# Broad dialog-family keywords: a subtree carrying one of these
# plus buttons is dialog-shaped; an app window whose toolbar
# merely has buttons is not.
_DIALOG_KEYWORDS = _STALE_FILE_PHRASES + (
    "do you want to save", "save changes", "unsaved changes",
    "update available", "new version", "software update",
    "permission", "would like to access", "sign in", "log in",
    "password", "session expired", "error", "failed",
    "something went wrong", "unable to", "payment", "purchase",
    "delete", "permanently", "are you sure", "allow access",
    "create a new file", "do you want to create",
    # Promo / upsell modals (in-app message offers): a subtree
    # carrying one of these plus a dismiss/purchase button pair
    # is a modal to dismiss, not app content.
    "premium", "upgrade to", "limited time", "special offer",
    "exclusive offer", "offer ends", "last chance",
    "months free", "free trial", "ad-free", "subscription",
    "in-app message", "in app message", "welcome back offer",
    "don't miss out",
)
_DIALOG_BUTTONS = frozenset({
    "ok", "okay", "cancel", "close", "yes", "no", "save",
    "don't save", "do not save", "discard", "retry", "later",
    "skip", "not now", "allow", "deny", "block", "create",
    "don't create", "do not create", "update now", "update",
    "remind me later", "dismiss", "got it", "delete",
    "pay now", "run anyway", "don't run",
})
_SAVE_PHRASES = (
    "do you want to save", "save changes", "save your changes",
    "unsaved changes", "changes will be lost",
)


_CREATE_NEW_PHRASES = (
    "create a new file", "create the file", "create it",
    "create a new one", "create a new", "create new file",
    "would you like to create", "do you want to create",
    "want to create", "like to create",
)


def _norm_button(name) -> str:
    # One normalisation everywhere: visible text and internal
    # ids ("tertiaryCtaDismiss") must key identically in the
    # candidate map and the classifier's decision, or the
    # chosen dismiss button cannot be found to click.
    from friday.human.dialogs import norm_button
    return norm_button(name)


def stale_dialog_dismiss_button(title: str, texts, buttons):
    """Safe dismiss button name for a stale cannot-find dialog,
    or None.  Covers the classic editor shapes generally:

    - "Cannot find <path>" with OK/Close (session-restore modal)
    - "Cannot find <path>. Do you want to create a new file?"
      with Yes/No -- the safe answer is No; Yes would create a
      file the user never asked for, so it is never chosen
    - Create / Don't create variants -- never Create

    A Save/Don't Save choice is never stale-dismissible, and a
    bare Yes/No naming no file is ambiguous (it may be "try
    again?"), so it is left for the user.  A Yes/No that names
    the gone file is the session-restore shape even when the
    create wording is split or phrased differently: No declines."""
    hay = " ".join([str(title or "")] +
                   [str(t or "") for t in texts or []]).lower()
    btns = {_norm_button(b) for b in buttons or []}
    if any("save" in b for b in btns):
        return None
    if any(phrase in hay for phrase in _SAVE_PHRASES):
        return None
    if not any(phrase in hay for phrase in _STALE_FILE_PHRASES):
        return None
    if any(phrase in hay for phrase in _CREATE_NEW_PHRASES):
        for safe in ("no", "don't create", "do not create",
                     "cancel", "close"):
            if safe in btns:
                return safe
        return None
    for safe in ("ok", "okay", "close", "cancel",
                 "don't create", "do not create"):
        if safe in btns:
            return safe
    if "no" in btns and "yes" in btns and \
            stale_dialog_missing_path(title, texts) and \
            not any(word in hay for word in (
                "try again", "retry", "attempt again")):
        return "no"
    return None


def is_stale_file_dialog(title: str, texts, buttons) -> bool:
    """A modal "cannot find <old file>" dialog: stale-tab/session
    restore complaining about a file that is gone, dismissible
    with a safe button (see stale_dialog_dismiss_button).
    General over editors (Notepad, Word, VS Code style wording),
    not one app's exact string."""
    return stale_dialog_dismiss_button(
        title, texts, buttons) is not None


def stale_dialog_missing_path(title: str, texts) -> str:
    """Path/file named in a cannot-find dialog, or "".
    Delegates to the classifier's extractor so paths with
    spaces and bare file names keep their full identity."""
    from friday.human.dialogs import missing_path_in
    hay = " ".join([str(title or "")] +
                   [str(t or "") for t in texts or []])
    return missing_path_in(hay)


def is_save_changes_dialog(title: str, texts, buttons) -> bool:
    """Unsaved-changes prompt. Closing a tab must never answer
    this by discarding: the caller raises and the user decides."""
    hay = " ".join([str(title or "")] +
                   [str(t or "") for t in texts or []]).lower()
    btns = {_norm_button(b) for b in buttons or []}
    if any(phrase in hay for phrase in _SAVE_PHRASES):
        return True
    return (any(b.startswith("save") for b in btns)
            and any("don" in b or "discard" in b for b in btns))


class DesktopSurface:
    """Windows desktop hand: UIA (pywinauto) + resolved app
    launching + GSMTC/WASAPI media.

    Production construction is Windows-guarded as before; every
    backend is injectable so VM tests drive the same code with
    fakes (simulated installs, windows, media sessions).

    ``observe()`` never raises for a missing/slow active window:
    it returns a title-only or empty observation and the executor
    decides honestly from that.  The old behaviour -- an
    exception escaping before the step's try block -- turned a
    desktop hiccup into an HTTP 500 with stuck progress.
    ``open()`` resolves the app, launches it, then polls the
    window list for proof it is actually open and returns that
    evidence; a launch with no window/process appearing fails
    with the reason instead of pretending."""

    name = "desktop"

    @staticmethod
    def _finite_number(value):
        """Finite float for a media field, or None.

        GSMTC-shaped data can carry strings, NaN or infinity
        after a session glitch; identity checks must treat
        those as unknown, never crash or let an infinite
        elapsed/duration window prove a transition."""
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        import math
        return number if math.isfinite(number) else None

    @classmethod
    def _finite_budget(cls, value, default, floor, cap):
        """Budget/timeout seconds: non-finite -> default, else
        clamped [floor, cap].  inf budget = unbounded loop;
        NaN budget silently floors or poisons deadlines."""
        number = cls._finite_number(value)
        if number is None:
            number = float(default)
        return max(float(floor), min(float(cap), number))

    @classmethod
    def _finite_int(cls, value, default, floor, cap):
        number = cls._finite_number(value)
        if number is None:
            number = float(default)
        return int(max(float(floor), min(float(cap), number)))

    @classmethod
    def _finite_rect(cls, rect):
        """4 finite floats or None (inf rect area = inf/inf =
        NaN exposed fraction clamped to perfect 1.0)."""
        try:
            values = tuple(cls._finite_number(v) for v in rect)
        except TypeError:
            return None
        if len(values) != 4 or any(v is None for v in values):
            return None
        return values

    def __init__(self, window_title: str = "", *,
                 desktop_factory=None, launcher=None,
                 window_lister=None, audio=None,
                 app_resolver=None, sleeper=None, file_manager: str = "",
                 preferred_apps=None,
                 open_timeout_s: float = 10.0,
                 poll_s: float = 0.12,
                 element_cap: int = 800,
                 ocr_fallback=None, vision_fallback=None,
                 screenshot_fn=None, pointer_clicker=None,
                 vision_loop=None, vision_enabled: bool = True,
                 vision_max_calls: int = 2,
                 vision_provider=None, vision_capture_fn=None,
                 pointer_guard_factory=None,
                 window_focuser=None,
                 jarvis_registry_path=None,
                 desktop_awareness_enabled: bool = True,
                 cleanup_ledger_path=None,
                 window_closer=None, window_minimizer=None,
                 window_mover=None, window_maximizer=None,
                 clock=None,
                 chrome_profile_directory: str = "",
                 chrome_profile_discoverer=None,
                 spotify_budget_s: float = 18.0) -> None:
        injected = any(x is not None for x in (
            desktop_factory, launcher, window_lister, audio,
            app_resolver))
        if not injected:
            if sys.platform != "win32":
                raise SurfaceUnavailable(
                    "desktop UIA surface needs Windows "
                    f"(this is {platform.system()})")
            try:
                from pywinauto import Desktop  # noqa: F401  availability probe only
            except ImportError as exc:
                raise SurfaceUnavailable(
                    "pywinauto not installed; desktop surface "
                    "unavailable") from exc
        self._title = window_title
        self._window = None
        self._desktop_factory = desktop_factory
        self._launcher = launcher
        self._window_lister = window_lister
        self._audio = audio
        self._app_resolver = app_resolver
        self._file_manager = str(file_manager or "").strip()
        # Profile preferred apps by role (apps.file_manager /
        # apps.browser / ...): one map drives both the launch
        # redirect and the cursor/progress label, so the label
        # can never name a different app than the one opening.
        from friday.windows.app_launch import (
            normalize_preferred_apps)
        self.preferred_apps = normalize_preferred_apps(
            preferred_apps)
        if self._file_manager:
            self.preferred_apps.setdefault(
                "file_manager", self._file_manager)
        self._file_manager = self.preferred_apps.get(
            "file_manager", "")
        self._sleep = sleeper or __import__("time").sleep
        # Monotonic clock for routine deadlines; injectable so
        # bounded-time behaviour is testable without real waits.
        self._clock = clock or __import__("time").monotonic
        # Whole Spotify search-and-play budget: strategies,
        # candidate retries and polls all share it, so a modal
        # or slow accessibility tree cannot stretch one song
        # request past ~20s (PC smoke T02 took 111.67s).
        self._spotify_budget_s = self._finite_budget(
            spotify_budget_s, 18.0, 1.0, 120.0)
        # Configured Chrome profile directory (selected mode);
        # empty = primary (last-used) profile decides.  An
        # explicit --profile-directory launch argument is
        # checked against this lane in _launch_plan.
        self._chrome_profile_directory = str(
            chrome_profile_directory or "").strip()
        self._chrome_profile_discoverer = \
            chrome_profile_discoverer
        # Where the last foreground click actually left the
        # real pointer, so a routine-level guard can tell its
        # own landing from a later user grab.
        self._pointer_landing = None
        self._active_pointer_guard = None
        self.last_pointer_evidence = ""
        # Where the last guarded command left the real pointer
        # (restored origin, or the user's own final point) and
        # when.  A later command whose guard origin is far
        # from this rest point saw an external move between
        # commands; it is labelled, never read as no-move.
        self._pointer_rest = None
        self._pointer_rest_at = None
        # Cooperative cancel predicate for the running task,
        # installed by the executor; None = nothing cancels.
        self._cancel_check = None
        self._open_timeout_s = self._finite_budget(
            open_timeout_s, 10.0, 0.5, 120.0)
        self._poll_s = self._finite_budget(
            poll_s, 0.12, 0.01, 5.0)
        self.last_open_spec = None
        # Whether the audio backend was injected (tests) is fixed
        # at construction.  It must NOT be re-derived from
        # ``self._audio is not None`` later: the real backend is
        # cached into ``self._audio`` on first use, and treating
        # that cache as an injected fake disabled the media-key
        # fallback after the first media command (PC smoke T03:
        # pause/next surfaced the raw GSMTC error instead).
        self._audio_injected = audio is not None
        self._window_pinned = False
        # UIA cap: 300 silently truncated editor-class windows
        # (CapCut bin+inspector+timeline). 800 with named-first
        # prioritisation + truncation reported on the observation.
        self._element_cap = self._finite_int(
            element_cap, 800, 50, 20000)
        # OCR/vision fallback (structure first, pixels last):
        # only consulted when UIA yields almost no named controls.
        # Injected in production wiring; None = honestly absent.
        self._ocr_fallback = ocr_fallback
        self._vision_fallback = vision_fallback
        self._screenshot_fn = screenshot_fn
        # Vision closed loop: JARVIS itself sees the target crop
        # before/after consequential activation whenever the
        # structured evidence is ambiguous.  Conclusive structure
        # costs zero captures/vision calls.  The vision provider
        # (free/local model via the router) is attached by panel
        # wiring once the router exists; capture is always a
        # target-window/region crop, never the full desktop.
        self._vision_capture_fn = vision_capture_fn
        self.last_vision_evidence = ""
        self.last_vision_decision = None
        self.last_vision_counters = ""
        self._vision_command_depth = 0
        if vision_loop is not None:
            self._vision_loop = vision_loop
        else:
            from friday.human.vision_loop import VisionClosedLoop
            self._vision_loop = VisionClosedLoop(
                capture=self._capture_region_crop,
                ocr=self._ocr_for_vision
                if ocr_fallback is not None else None,
                vision=vision_provider,
                enabled=bool(vision_enabled),
                max_vision_calls=self._finite_int(
                    vision_max_calls, 2, 0, 20))
        self._pointer_clicker = pointer_clicker
        # Every foreground real-pointer action runs inside this
        # guard and returns the pointer to where the user left
        # it (smoke T02: Spotify click_input stranded it).
        # Injectable so VM tests observe the return; production
        # is the Win32 guard, a no-op off Windows.
        self._pointer_guard_factory = pointer_guard_factory
        # Foreground an already-open window by hwnd (open-existing
        # -app must refocus attributable, smoke T01). Injectable;
        # production is foreground_window_ctypes.
        self._window_focuser = window_focuser
        self._ocr_cache = None   # (key, monotonic_ts, elements)
        # Rect of the window the last open/write/reopen actually
        # produced, for truthful virtual-cursor anchoring.  The
        # executor reads it after the step; it never moves the
        # real pointer.
        self.last_target_rect = None
        self.last_target_title = ""
        self._closing_stale_tabs = False
        self._jarvis_files = {}
        # Persisted JARVIS-created file registry (path+hash only,
        # never content) so stale-tab cleanup can prove a tab is
        # JARVIS's own across restarts.  None = session-only
        # (tests / injected fakes never write to the real home).
        self._jarvis_registry_path = jarvis_registry_path
        self._jarvis_registry_loaded = False
        self._dialog_recovery_counts = {}
        # Persistent desktop awareness (overlay21): inventory +
        # cleanup ledger so session-restore clutter JARVIS
        # caused is recognised and safely tidied, while user /
        # Untitled / modified / sensitive tabs are preserved.
        self._desktop_awareness_enabled = bool(
            desktop_awareness_enabled)
        self._cleanup_ledger_path = cleanup_ledger_path
        if self._cleanup_ledger_path is None and \
                jarvis_registry_path:
            from pathlib import Path as _LP
            self._cleanup_ledger_path = str(
                _LP(jarvis_registry_path).expanduser().parent
                / "desktop-cleanup-ledger.json")
        self._cleanup_ledger = None
        self._window_closer = window_closer
        self._window_minimizer = window_minimizer
        self._window_mover = window_mover
        self._window_maximizer = window_maximizer
        self._awareness_running = False
        self._awareness_last = None
        self._awareness_last_at = None
        self._awareness_last_signature = None
        self._desktop_awareness_diag = ""
        self.last_desktop_awareness = None
        # Cooperative cancel for the task currently driving this
        # surface, installed by the executor per step.  Long
        # routines poll it between phases/scans; None = no task
        # context (direct calls, tests) and nothing cancels.
        self._cancel_check = None
        self._last_dialog_recovery = None
        self.last_fallback_error = ""
        # Typed diagnostics for best-effort handlers whose
        # failure must never read as clean/empty/verified/
        # successful (audit surf12).  Each area keeps its
        # own last_*_error; last_surface_error is the most
        # recent of any of them.
        self.last_surface_error = ""
        self.last_observe_error = ""
        self.last_scan_error = ""
        self.last_focus_error = ""
        self.last_open_error = ""
        self.last_recovery_error = ""
        self.last_awareness_error = ""
        self.last_cleanup_error = ""
        self.last_media_surface_error = ""
        self.last_vision_error = ""
        self.last_paint_error = ""
        self.last_capcut_error = ""
        self.last_settings_error = ""
        self.last_cancel_check_error = ""
        self.last_click_error = ""
        self.last_overlay_error = ""
        self.last_pointer_error = ""
        self.last_window_list_error = ""
        self._last_media_error = ""
        # Spotify ad-episode state for the running search-play
        # routine (reset per routine): how many distinct ads
        # intervened, whether the last candidate poll was
        # blocked by one, and the deadline extension an ad wait
        # legitimately earned.  An ad is waited out / resumed /
        # skipped only through controls the app itself offers,
        # inside a hard cumulative cap -- never bypassed.
        self._spotify_ad_episodes = 0
        self._spotify_ad_intervened = False
        self._spotify_ad_timed_out = False
        self._spotify_ad_note = ""
        self._spotify_deadline_extended = None
        self._last_spotify_gui_error = ""
        # Foreground/visibility state of the media window the
        # search routine is driving.  ``background`` is a known
        # fact (another window is foreground in the OS list),
        # ``unknown`` means enumeration carried no foreground
        # information to judge by -- the two must never collapse:
        # typing into a known-background app sends the query to
        # whatever app is actually in front.
        self._spotify_hwnd = 0
        self._spotify_foreground_state = "unknown"
        self._spotify_modal_recovery_tried = False
        self._spotify_last_bring_at = None
        # True while the app's quick-search overlay (the
        # Ctrl+K surface whose advertised keys are Enter=open,
        # Shift+Enter=play) is the surface being driven.
        # Activation semantics differ there: Enter and a row
        # click open the item, they do not play it.
        self._spotify_quick_search_open = False
        self._spotify_scan_truncated = False
        self._spotify_last_scan_truncated = False
        # Advertised length of the candidate most recently
        # activated (trailing m:ss in its row label), and why
        # the last identity verification failed.  A session
        # whose duration contradicts the candidate's own
        # length is a different recording/episode, however
        # well its title/artist fields spell the request.
        self._spotify_expected_duration_s = None
        self._spotify_identity_note = ""
        self._spotify_overlay_stuck = False
        # Promo dismiss controls (identity = name + rect) that
        # already survived invoke + click in this routine.
        # Re-clicking the same stuck control on every poll /
        # strategy only burns the budget; a different modal
        # (different identity) is still dismissed normally.
        self._spotify_promo_dismiss_failed = set()
        # Last titled media identity observed (snapshot copy +
        # clock). A skip whose pre-press read-back is blank
        # (track just ended / session in transition) compares
        # against this instead of treating any landing title
        # as a change -- that false pass accepted a same-song
        # short version as the next track (PC smoke T03).
        self._last_media_state = None
        self._last_media_at = None

    # -- plumbing ---------------------------------------------------
    def _desktop(self) -> Any:
        if self._desktop_factory is not None:
            return self._desktop_factory()
        from pywinauto import Desktop
        return Desktop(backend="uia")

    def _set_window(self, window, *, pinned: bool = False):
        self._window = window
        self._window_pinned = bool(pinned and window is not None)
        return window

    @staticmethod
    def _window_exists(window) -> bool:
        try:
            exists = getattr(window, "exists", None)
        except Exception as exc:
            log.debug("_window_exists failed: %s",
                      _exc_note(exc))
            return False
        if not callable(exists):
            return True  # fakes/older wrappers have no exists()
        try:
            return bool(exists(timeout=0))
        except (AttributeError, TypeError) as exc:
            # Wrapper without a usable exists() signature.
            log.debug("_window_exists failed: %s",
                      _exc_note(exc))
            return True
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_window_exists failed: %s",
                      _exc_note(exc))
            # Unknown existence is not existence: drop the
            # cached wrapper and re-resolve instead of
            # acting on a possibly-gone window.
            return False

    def _win(self) -> Any:
        desktop = self._desktop()
        if self._title:
            # Pinned title: keep the cached wrapper while it
            # still exists, re-resolve when it is gone.
            if self._window is not None:
                if self._window_exists(self._window):
                    return self._window
                self._set_window(None)
            return self._set_window(desktop.window(
                title_re=f".*{self._title}.*"))
        if self._window_pinned and self._window is not None:
            # Explicitly resolved window (e.g. Spotify by handle):
            # keep it instead of re-asking for the foreground
            # window, whose specification may resolve to JARVIS's
            # own overlay or fail with a pywinauto wrapper error
            # after focus moves.
            if self._window_exists(self._window):
                return self._window
            self._set_window(None)
        # No pinned title/window: the foreground window is the
        # surface.  Caching the first active window forever meant
        # later steps observed/typed into a stale app after focus
        # moved (multi-app open, save dialogs, media apps).
        return self._set_window(desktop.active())

    def _windows(self):
        if self._window_lister is not None:
            try:
                rows = list(self._window_lister() or [])
                self.last_window_list_error = ""
                return rows
            except Exception as exc:
                # [] here is "enumeration failed", not "no
                # windows": callers that launch/close on
                # absence must be able to tell (recorded,
                # fail-closed direction unchanged).
                self.last_window_list_error = _exc_note(exc)
                return []
        from friday.windows.app_launch import list_windows_ctypes
        errors = []
        rows = list_windows_ctypes(errors=errors)
        # [] / partial rows from a failed enumeration must
        # not read as a proven empty desktop.
        self.last_window_list_error = "; ".join(errors)
        return rows

    def _audio_backend(self):
        if self._audio is None:
            from friday.windows.audio import AudioAdapter
            self._audio = AudioAdapter()
        return self._audio

    def _launch(self, target: str, *, argument: str = "",
                approved_target: str = "") -> str:
        if self._launcher is not None:
            return self._launcher(
                target, argument=argument,
                approved_target=approved_target or None)
        from friday.windows.real_backends import shell_launch
        return shell_launch(
            target, argument=argument,
            approved_target=approved_target or None)

    def _pointer_guard(self, **kwargs):
        """Context manager returning the real pointer after a
        foreground GUI action. ``restore_focus=True`` also undoes
        a focus change the action caused (click/type inside an
        already-foreground app); actions that intentionally bring
        an app forward leave focus where they put it."""
        if self._pointer_guard_factory is not None:
            return self._pointer_guard_factory(**kwargs)
        from friday.human.pointer_layout import real_pointer_return
        return real_pointer_return(**kwargs)

    def _pointer_command_guard(self):
        """Outermost-command pointer guard (no-move/return
        guarantee + user-move attribution). Injected factories
        in tests return their fake guard; production is the
        Win32 command guard, a no-op off Windows."""
        if self._pointer_guard_factory is not None:
            return self._pointer_guard_factory()
        from friday.human.pointer_layout import (
            real_pointer_command_guard)
        return real_pointer_command_guard()

    def _note_pointer_landing(self, point) -> None:
        """Record a JARVIS pointer aim/landing on the live
        command guard immediately, so intermediate clicks in
        a multi-step command are attributed to JARVIS, never
        misread as a human glide at command end."""
        if point is None:
            return
        self._pointer_landing = point
        guard = getattr(self, "_active_pointer_guard", None)
        if guard is not None and hasattr(guard, "expect"):
            try:
                guard.expect(point)
            except Exception as exc:
                # Unrecorded landing can be misread as a
                # human glide at command end (wrong restore
                # / false yield): keep the diagnostic.
                self.last_pointer_error = (
                    "pointer landing note failed: "
                    + _exc_note(exc))

    def _pointer_user_active(self) -> bool:
        """True while a gradual human pointer trajectory is
        in progress: coordinate actions yield (pointer-free
        routes only) instead of seizing the mouse."""
        guard = getattr(self, "_active_pointer_guard", None)
        check = getattr(guard, "user_moved_now", None)
        if not callable(check):
            return False
        try:
            active = bool(check())
        except Exception as exc:
            # Unknown is not "user idle": seizing the mouse
            # on a failed check is the exact harm this guard
            # exists to prevent.  Yield coordinate actions
            # (pointer-free routes still run) and name it.
            self.last_pointer_error = (
                "pointer user-activity check failed: "
                + _exc_note(exc))
            return True
        if active:
            try:
                guard.yielded = True
            except Exception as exc:
                self.last_pointer_error = (
                    "pointer yield note failed: "
                    + _exc_note(exc))
        return active

    def _pointer_click_at(self, x, y) -> bool:
        """Real pointer click at screen (x, y), pointer-guarded
        by the caller.  Injected clicker in tests; production
        Win32 pointer backend.  (Click-outside overlay recovery
        previously required an injected clicker production
        wiring never supplied, so it silently never clicked.)"""
        if self._pointer_clicker is not None:
            self._pointer_clicker(x, y)
            return True
        from friday.motor.executor import Win32PointerBackend
        backend = Win32PointerBackend()
        backend.move(x, y)
        backend.click()
        return True

    def set_cancel_check(self, check) -> None:
        """Install (or clear with None) the running task's
        cancel predicate, so long routines stop promptly."""
        self._cancel_check = check

    def _check_cancelled(self) -> None:
        check = getattr(self, "_cancel_check", None)
        if check is None:
            return
        try:
            cancelled = bool(check())
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_cancel_check_error",
                          "_check_cancelled", exc)
            # Unknown cancel state is not "not cancelled":
            # stop the routine instead of acting on after a
            # possible user cancel.
            raise TaskCancelled(
                "cancel state unknown; stopping: "
                + _exc_note(exc)) from exc
        if cancelled:
            raise TaskCancelled("cancelled by user")

    def _poll_until(self, check, *, timeout_s, interval_s=0.05):
        """Bounded poll replacing a fixed settle sleep (surf14).

        ``check`` returns ``(met, value)``.  Worst-case total
        sleep is ``timeout_s`` (the old fixed sleep), an
        already-met condition costs no sleep, timeout is a
        typed ``PollOutcome`` (never success; kept on
        ``_last_poll_outcome`` as evidence), and cancellation
        keeps ``_check_cancelled`` semantics exactly (unknown
        cancel state still stops the routine).  The attempt
        cap in ``poll_until`` stops a fake/no-op sleeper from
        busy-spinning.

        Sleep inventory (63 ``self._sleep(...)`` calls at
        audit): 41 are poll-interval / keystroke pacing /
        stability-or-advancing dwell / settle before an
        already-bounded verify (kept: shortening a dwell
        would weaken the proof it exists for, and polling a
        deep CEF/dialog scan would multiply its cost past
        the old worst case); 8 settle-then-act sites have no
        cheap page-loaded/overlay-open observable and their
        downstream scan/verify, not the sleep, decides
        success; 14 were sleep-then-recheck-once, of which
        the 7 with a cheap observable (OS window list,
        GSMTC now-playing, foreground fraction) now poll
        here and the rest recheck via an expensive scan or
        a deadline identity grace that early exit could
        weaken.  No kept sleep alone claims verified
        success."""
        from friday.polling import poll_until

        def _cancelled():
            self._check_cancelled()
            return False

        outcome = poll_until(
            check, timeout_s=timeout_s,
            interval_s=interval_s,
            clock=getattr(self, "_clock", None),
            sleep=getattr(self, "_sleep", None),
            cancelled=_cancelled)
        self._last_poll_outcome = outcome
        return outcome

    # -- observation --------------------------------------------------
    def observe(self) -> Observation:
        try:
            win = self._win()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_observe_error",
                          "observe", exc)
            self._set_window(None)
            return Observation(
                "desktop", "", "", (),
                "", source="uia-unavailable",
                truncated=True)
        title = ""
        incomplete = False
        try:
            title = win.window_text() or ""
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_observe_error",
                          "observe", exc)
            title = ""
            incomplete = True
        rows: List[Dict[str, Any]] = []
        # Bounded DFS, never descendants(): that materialises
        # the whole tree (editor with dozens of tabs, Explorer,
        # CapCut) before any cap can apply, and was a multi-
        # second tax on every observation.  Scan beyond the
        # element cap so prioritisation can keep named/enabled
        # controls; deadline bounds a pathological tree.
        import time as _time
        scan_rows, scan_truncated = self._collect_controls_ex(
            win, cap=max(self._element_cap * 3, 1500),
            prune_content=False,
            deadline=_time.monotonic() + 4.0)
        total_seen = len(scan_rows)
        truncated = scan_truncated or \
            total_seen > self._element_cap
        for i, scan_row in enumerate(scan_rows):
            ctrl = scan_row["ctrl"]
            try:
                info = ctrl.element_info
                rect = info.rectangle
                value = ""
                try:
                    # Typed text lives in the Value pattern, not
                    # the accessible name; without it typing can
                    # never verify. Password fields stay unread.
                    if not getattr(info, "is_password", False):
                        iface = ctrl.iface_value
                        value = str(iface.CurrentValue or "")[:500] \
                            if iface is not None else ""
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    if "NoPattern" not in type(exc).__name__:
                        _record_error(
                            self, "last_observe_error",
                            "DesktopSurface.observe", exc)
                    value = ""
                rows.append({
                    "ref": f"d{i}", "role": info.control_type or "",
                    "name": info.name or "",
                    "value": value,
                    "enabled": bool(info.enabled),
                    "bounds": (rect.left, rect.top,
                               rect.width(), rect.height()),
                })
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_observe_error",
                              "observe", exc)
                # A dropped control may be the target: the
                # observation is incomplete, not conclusive
                # absence.
                incomplete = True
                continue
        truncated = truncated or incomplete
        if truncated and len(rows) > self._element_cap:
            def _prio(r):
                named = bool(str(r.get("name") or "").strip())
                return (0 if named and r.get("enabled") else
                        1 if named else 2)
            rows = sorted(rows, key=_prio)[:self._element_cap]
        geometry = {}
        try:
            rect = win.rectangle()
            geometry["window_rect_screen"] = [
                rect.left, rect.top, rect.width(), rect.height()]
            geometry["window_minimized"] = bool(
                rect.left <= -30000 or rect.top <= -30000)
            # Foreground desktop window with a real rect:
            # visible unless minimised/off-screen.  Without
            # this the cursor anchor treated every desktop
            # observation as unknown-visibility and never
            # showed the virtual cursor.
            geometry["page_visible"] = not \
                geometry["window_minimized"]
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_observe_error",
                          "observe", exc)
        obs = observation_from_uia(
            title, rows, geometry=geometry, truncated=truncated,
            total_seen=total_seen)
        return self._maybe_ocr_merge(obs)

    def _maybe_ocr_merge(self, obs: Observation) -> Observation:
        """OCR fallback wiring: when UIA gives <3 named controls
        (custom-drawn editor/canvas), merge OCR text elements with
        real bounds so grounding can still find labels. Failure is
        recorded, never fatal; structure stays primary. Cached 2s
        per (title, layout) so polling cannot OCR-storm."""
        named = sum(1 for e in obs.elements if e.label.strip())
        if self._ocr_fallback is None or named >= 3:
            return obs
        import time as _time
        key = (obs.title, obs.layout_hash)
        now = _time.monotonic()
        cached = self._ocr_cache
        if cached and cached[0] == key and now - cached[1] < 2.0:
            ocr_elements = cached[2]
        else:
            shot = None
            try:
                shot = (self._screenshot_fn()
                        if self._screenshot_fn else self.screenshot())
                ocr_obs = self._ocr_fallback.read(shot)
                ocr_elements = tuple(
                    e for e in ocr_obs.elements
                    if e.label.strip() and e.bounds
                    and e.bounds[2] > 0 and e.bounds[3] > 0)
                self.last_fallback_error = ""
            except Exception as exc:
                self.last_fallback_error = (
                    f"OCR fallback unavailable: {_exc_note(exc)}")
                return obs
            finally:
                # Our own capture is consumed by OCR; only an
                # injected screenshot_fn's file stays its
                # owner's to manage.
                if shot and not self._screenshot_fn:
                    _discard_capture(shot)
            self._ocr_cache = (key, now, ocr_elements)
        if not ocr_elements:
            return obs
        have = {" ".join(e.label.lower().split())
                for e in obs.elements if e.label}
        merged = list(obs.elements) + [
            e for e in ocr_elements
            if " ".join(e.label.lower().split()) not in have]
        return Observation(
            surface=obs.surface, title=obs.title, url=obs.url,
            elements=tuple(merged),
            text=(obs.text + " " + " ".join(
                e.label for e in ocr_elements)).strip(),
            screenshot_ref=obs.screenshot_ref, source="uia+ocr",
            geometry=obs.geometry, truncated=obs.truncated,
            total_seen=obs.total_seen, process=obs.process)

    def ground_vision(self, description: str):
        """Vision grounding fallback for a named target UIA+OCR
        could not find. Returns an Element with bounds or raises
        SurfaceUnavailable honestly (no grounder configured)."""
        if self._vision_fallback is None:
            raise SurfaceUnavailable(
                "no vision grounder configured; structure/OCR first")
        shot = (self._screenshot_fn()
                if self._screenshot_fn else self.screenshot())
        try:
            return self._vision_fallback.ground(
                shot, description)
        finally:
            if not self._screenshot_fn:
                _discard_capture(shot)

    def apply_settings(self, settings) -> dict:
        """Live-apply profile settings (preferred apps, vision
        closed loop, OCR fallback, desktop awareness) without
        rebuilding the surface or restarting JARVIS."""
        settings = dict(settings or {})
        from friday.windows.app_launch import \
            normalize_preferred_apps
        self.preferred_apps = normalize_preferred_apps({
            role: str(settings.get(f"apps.{role}") or "")
            for role in ("file_manager", "browser",
                         "media_player", "text_editor")})
        self._file_manager = self.preferred_apps.get(
            "file_manager", "")
        loop = getattr(self, "_vision_loop", None)
        if loop is not None:
            loop.enabled = settings.get(
                "perception.vision_closed_loop") is not False
            try:
                loop.max_vision_calls = self._finite_int(
                    settings.get(
                        "perception.vision_max_calls", 2),
                    2, 0, 20)
            except (TypeError, ValueError) as exc:
                _record_error(self, "last_settings_error",
                              "apply_settings", exc)
        if settings.get("perception.ocr_fallback") is False:
            self._ocr_fallback = None
            if loop is not None:
                loop.attach_ocr(None)
        elif self._ocr_fallback is None:
            self._ocr_fallback = OcrFallback()
            if loop is not None:
                loop.attach_ocr(self._ocr_for_vision)
        self._desktop_awareness_enabled = settings.get(
            "desktop.awareness_enabled") is not False
        return {"preferred_apps": dict(self.preferred_apps),
                "desktop_awareness_enabled":
                    self._desktop_awareness_enabled,
                "vision_enabled": bool(
                    getattr(loop, "enabled", False)),
                "vision_max_calls": getattr(
                    loop, "max_vision_calls", None),
                "ocr_fallback": self._ocr_fallback is not None}

    # -- vision closed loop ------------------------------------------
    def attach_vision_provider(self, provider) -> None:
        """Panel wiring attaches the free/local router-backed
        vision provider once the model router exists."""
        loop = getattr(self, "_vision_loop", None)
        if loop is not None:
            loop.attach_vision(provider)
            if self._ocr_fallback is not None:
                loop.attach_ocr(self._ocr_for_vision)

    def _capture_region_crop(self, region):
        """Capture ONLY the requested target region.  An injected
        screenshot_fn that cannot take a region is never used
        here: a full-desktop frame could contain unrelated
        windows/tabs and must not reach OCR/vision."""
        if self._vision_capture_fn is not None:
            return self._vision_capture_fn(region)
        from friday.windows.real_backends import bitblt_capture
        from pathlib import Path
        path = Path(_private_capture_path("jarvis-vision-"))
        try:
            frame = bitblt_capture(
                tuple(region), out_path=str(path))
            if not path.is_file() \
                    or path.stat().st_size == 0:
                raise SurfaceUnavailable(
                    "target-region capture empty "
                    f"({frame.source})")
        except Exception:
            _discard_capture(path)
            raise
        from friday.human.vision_loop import FrameCapture
        return FrameCapture(
            path=str(path), region=tuple(region),
            width=int(frame.width), height=int(frame.height),
            _owned=True)

    def _ocr_for_vision(self, image_path, region):
        obs = self._ocr_fallback.read(image_path)
        return [(e.label, e.bounds) for e in obs.elements
                if e.label and e.label.strip()]

    def _window_rect_tuple(self, window=None):
        try:
            rect = (window or self._win()).rectangle()
            return (int(rect.left), int(rect.top),
                    int(rect.width()), int(rect.height()))
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_focus_error",
                          "_window_rect_tuple", exc)
            return None

    def _ctrl_bounds(self, ctrl):
        rect = self._element_rect(ctrl)
        if rect is None:
            return None
        return (rect[0], rect[1], rect[2] - rect[0],
                rect[3] - rect[1])

    def _vision_candidate(self, ctrl, *, kind=""):
        from friday.human.vision_loop import Candidate
        name = self._element_name(ctrl)
        try:
            highlighted = self._element_selected(ctrl)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_vision_error",
                          "_vision_candidate", exc)
            highlighted = False
        return Candidate(
            label=name, kind=kind,
            role=self._element_role(ctrl),
            bounds=self._ctrl_bounds(ctrl),
            highlighted=highlighted)

    def _media_vision_candidates(self, ranked):
        """Ranked media candidates as vision-loop candidates,
        kind read from each row's own label."""
        from friday.human.vision_loop import Candidate, kind_of
        out = []
        for entry in ranked or []:
            try:
                _score, _neg, ctrl, _is_play, name, _key = entry
            except (TypeError, ValueError):
                continue
            # One unreadable element degrades its own
            # highlighted flag; it must never abort
            # activation for every candidate (overlay77).
            try:
                highlighted = self._element_selected(ctrl)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_vision_error",
                              "_media_vision_candidates", exc)
                highlighted = False
            out.append(Candidate(
                label=name, kind=kind_of(name),
                role=self._element_role(ctrl),
                bounds=self._ctrl_bounds(ctrl),
                highlighted=highlighted))
        return out

    def _media_uncertainty(self, ranked, chosen_name, query):
        """General same-title traps: another kind (episode /
        playlist / ad / cover) naming the requested title makes
        activation ambiguous unless the chosen candidate's own
        kind is named and it is the verified highlight."""
        from friday.human.vision_loop import (
            Reason, ReasonCode, kind_of)
        chosen_kind = kind_of(chosen_name)
        cores = [self._title_parts(t)[0]
                 for t, _a in self._parse_track_request(query)]
        traps = []
        for entry in ranked or []:
            try:
                _score, _neg, _ctrl, _is_play, name, _key = entry
            except (TypeError, ValueError):
                continue
            if name == chosen_name:
                continue
            kind = kind_of(name)
            if kind and kind != "track":
                words = self._norm_words(name)
                if any(core and self._contains_run(words, core)
                       for core in cores):
                    traps.append(kind)
        if traps and chosen_kind != "track":
            # Typed hard reason: wording alone can never make
            # this soft (see vision_loop.ReasonCode).
            return (Reason(
                ReasonCode.SAME_TITLE_TRAP,
                "same title also present as "
                + "/".join(sorted(set(traps)))
                + " and chosen kind is unnamed"),)
        return ()

    def _vision_context(self, bounds=None, owner_hwnd=0):
        """(foreground, occluded) from window enumeration; None
        when enumeration carries no facts to judge by."""
        foreground = None
        occluded = None
        centre = None
        if bounds:
            centre = (bounds[0] + bounds[2] / 2,
                      bounds[1] + bounds[3] / 2)
        if owner_hwnd and centre is not None:
            occluded = self._point_occluded_for_owner(
                centre, owner_hwnd)
        try:
            wins = self._windows()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_vision_error",
                          "_vision_context", exc)
            wins = []
        for info in wins or []:
            if owner_hwnd and int(
                    getattr(info, "hwnd", 0) or 0) == \
                    int(owner_hwnd):
                foreground = bool(getattr(info, "foreground",
                                          False))
                break
        if foreground is None and centre is not None:
            # Owner unknown: the topmost window covering the
            # centre is the one a pointer click would hit.
            for info in wins or []:
                if getattr(info, "minimized", False):
                    continue
                rect = self._info_rect_xyxy(info)
                if rect and rect[0] <= centre[0] < rect[2] \
                        and rect[1] <= centre[1] < rect[3]:
                    foreground = bool(getattr(
                        info, "foreground", False))
                    break
        return foreground, occluded

    def _vision_gate_before(self, expect, candidates, **ctx):
        loop = getattr(self, "_vision_loop", None)
        if loop is None:
            return None
        try:
            decision = loop.verify_before(
                expect, candidates, **ctx)
        except Exception as exc:
            # A gate that raises (capture/OCR/provider layer,
            # possibly with an empty message) is not evidence
            # the target is wrong, and it must not kill every
            # activation mode identically.  With declared
            # after-state proof the end state decides, so
            # proceed and name the failure in evidence;
            # without it, refuse -- never click blind on a
            # crashed gate.
            if getattr(exc, "cancelled", False):
                raise
            self.last_vision_evidence = (
                f"vision gate raised {_exc_note(exc)}; "
                + ("after-state proof declared, proceeding"
                   if getattr(expect, "after_proof", False)
                   else "no after-state proof, refusing"))
            if getattr(expect, "after_proof", False):
                return None
            from friday.human.vision_loop import Decision
            decision = Decision(
                "refuse",
                f"vision gate raised {_exc_note(exc)} and no "
                "after-state proof is declared; refusing a "
                "blind consequential action",
                evidence="vision gate exception",
                cacheable=False)
            self.last_vision_decision = decision
            return decision
        self.last_vision_decision = decision
        self.last_vision_evidence = (
            f"{decision.evidence} verdict={decision.verdict} "
            f"captures={decision.captures} "
            f"vision_calls={decision.vision_calls} "
            f"ocr_calls={decision.ocr_calls} "
            f"withheld={int(bool(decision.withheld))} "
            f"blank={int(bool(decision.blank))} "
            f"latency_ms={decision.latency_ms:.1f}: "
            f"{decision.reason}")
        return decision

    def _vision_gate_after(self, expect, **kwargs):
        loop = getattr(self, "_vision_loop", None)
        if loop is None:
            return None
        try:
            decision = loop.verify_after(expect, **kwargs)
        except Exception as exc:
            if getattr(exc, "cancelled", False):
                raise
            # After-state gate crash = unverified, never a
            # crash of the whole command and never a pass.
            self.last_vision_evidence = (
                f"vision after-gate raised {_exc_note(exc)}; "
                "end state visually unverified")
            from friday.human.vision_loop import Decision
            decision = Decision(
                "unverified",
                f"vision after-gate raised {_exc_note(exc)}",
                evidence="vision gate exception",
                cacheable=False)
            self.last_vision_decision = decision
            return decision
        self.last_vision_decision = decision
        self.last_vision_evidence = (
            f"{decision.evidence} verdict={decision.verdict} "
            f"captures={decision.captures} "
            f"vision_calls={decision.vision_calls} "
            f"ocr_calls={decision.ocr_calls} "
            f"withheld={int(bool(decision.withheld))} "
            f"blank={int(bool(decision.blank))} "
            f"latency_ms={decision.latency_ms:.1f}: "
            f"{decision.reason}")
        return decision

    def _vision_begin(self):
        loop = getattr(self, "_vision_loop", None)
        if loop is not None:
            loop.begin_action()

    # -- open / launch --------------------------------------------------
    _TEXT_EXTS = frozenset({
        ".txt", ".md", ".markdown", ".log", ".csv", ".tsv",
        ".json", ".ini", ".cfg", ".py", ".js", ".ts", ".html",
        ".css", ".xml", ".yaml", ".yml", ".toml", ".rst",
    })

    def _resolve_named(self, target: str):
        """App/folder resolution with the planner launch-id retry
        (calc/mspaint/msedge/... through the alias table)."""
        from friday.windows.app_launch import (
            protocol_allowed, resolve_app, resolve_folder,
            spec_for_protocol)
        spec = resolve_folder(target)
        if spec is not None:
            return spec
        resolver = self._app_resolver or resolve_app
        try:
            return resolver(target)
        except Exception:
            from friday.human.fast_steps import canonical_app
            resolved = canonical_app(target)
            if resolved is None or \
                    resolved[0].lower() == target.lower():
                raise
            launch = resolved[0]
            if protocol_allowed(launch):
                return spec_for_protocol(launch)
            return resolve_folder(launch) or resolver(launch)

    def _launch_plan(self, spec, argument: str):
        """(launch_target, launch_argument, approved, strict_new).

        Explorer and folders launch explorer.exe *with* an explicit
        folder/shell argument: bare explorer.exe is the running
        shell and may open no window (text20 T01), and
        ShellExecute on a folder goes to the default file manager,
        which on the text20 PC is not Explorer.  Text documents
        open in Notepad with the path as argument, so reopening a
        saved note deterministically shows it in Notepad instead
        of whatever app owns .txt.  ``strict_new`` demands a new
        window hwnd as proof (Explorer/folder only: an old folder
        window or the shell process proves nothing)."""
        from friday.windows.app_launch import LaunchSpec
        # Explicit Chrome profile argument: only the configured
        # (selected) or primary profile may launch.  A request
        # for any other profile is refused with the lane named,
        # never silently operated in the wrong account and
        # never launched as a bogus app.
        import re as _re_profile
        _pm = _re_profile.fullmatch(
            r"--profile-directory=(Default|Profile \d+)",
            str(argument or "").strip())
        if _pm:
            requested = _pm.group(1)
            if "chrome" not in str(spec.name).lower():
                exc = SurfaceUnavailable(
                    "profile-directory argument on a non-Chrome "
                    f"launch ({spec.name}); refusing")
                exc.retryable = False
                raise exc
            allowed = self._chrome_profile_directory
            discovery_error = ""
            if not allowed:
                try:
                    discover = self._chrome_profile_discoverer
                    if discover is None:
                        from friday.actions.chrome_profiles \
                            import discover_profiles as discover
                    profiles = discover() or []
                    primary = next(
                        (p for p in profiles
                         if getattr(p, "is_primary", False)),
                        profiles[0] if profiles else None)
                    allowed = str(getattr(
                        primary, "directory", "") or "")
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_open_error",
                                  "_launch_plan", exc)
                    discovery_error = _exc_note(exc)
                    allowed = ""
            if not allowed or requested != allowed:
                exc = SurfaceUnavailable(
                    f"Chrome {requested} is not the configured/"
                    f"primary profile"
                    + (f" ({allowed})" if allowed else
                       f" (profile discovery failed: "
                       f"{discovery_error})"
                       if discovery_error else
                       " (none discovered)")
                    + "; refusing to operate another profile. "
                    "Select it in Settings first if you want "
                    "JARVIS to use it.")
                exc.retryable = False
                raise exc
            approved = spec.target if spec.kind in (
                "exe", "shortcut") else ""
            return spec, spec.target, argument, approved, False
        # Profile-preferred file manager (apps.file_manager): folder
        # and file-manager tasks go to the user's chosen app, not
        # forced Explorer. Empty setting = OS default behaviour.
        _is_dir_path = False
        if spec.kind == "path":
            from pathlib import Path as _P
            try:
                _is_dir_path = _P(spec.target).expanduser().is_dir()
            except OSError as exc:
                _record_error(self, "last_open_error",
                              "_launch_plan", exc)
                _is_dir_path = False
        if self._file_manager and (
                (spec.name == "File Explorer" and spec.kind == "exe")
                or spec.kind == "folder" or _is_dir_path):
            try:
                pref = self._resolve_named(self._file_manager)
            except Exception as exc:
                err = SurfaceUnavailable(
                    f"preferred file manager {self._file_manager!r} "
                    f"not found: {_exc_note(exc)}")
                err.retryable = False
                raise err
            if pref is not None and pref.kind in ("exe", "shortcut"):
                import os as _os
                folder_arg = spec.target if spec.kind in (
                    "folder", "path") else (
                    argument if argument and not argument.startswith(
                        "shell:") else _os.path.expanduser("~"))
                return (pref, pref.target, folder_arg,
                        pref.target, False)
        if spec.name == "File Explorer" and spec.kind == "exe":
            return (spec, spec.target,
                    argument or spec.argument
                    or "shell:MyComputerFolder",
                    spec.target, True)
        if spec.kind == "folder":
            try:
                explorer = self._resolve_named("explorer")
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_open_error",
                              "_launch_plan", exc)
                explorer = None
            if explorer is not None and explorer.kind == "exe":
                return (spec, explorer.target, spec.target,
                        explorer.target, True)
            return spec, spec.target, argument, "", True
        if spec.kind == "path":
            from pathlib import Path as _Path
            path = _Path(spec.target.replace("\\", "/"))
            try:
                is_dir = _Path(spec.target).expanduser().is_dir()
            except OSError as exc:
                _record_error(self, "last_open_error",
                              "_launch_plan", exc)
                is_dir = False
            if is_dir:
                folder_spec = LaunchSpec(
                    spec.name, spec.target, "folder",
                    ("explorer.exe",),
                    (spec.name.lower(), "file explorer"),
                    "local folder", spec.target)
                try:
                    explorer = self._resolve_named("explorer")
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_open_error",
                                  "_launch_plan", exc)
                    explorer = None
                if explorer is not None and \
                        explorer.kind == "exe":
                    return (folder_spec, explorer.target,
                            spec.target, explorer.target, True)
                return folder_spec, spec.target, argument, "", True
            if path.suffix.lower() in self._TEXT_EXTS:
                try:
                    notepad = self._resolve_named("notepad")
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_open_error",
                                  "_launch_plan", exc)
                    notepad = None
                if notepad is not None and notepad.kind == "exe":
                    return (spec, notepad.target, spec.target,
                            notepad.target, False)
            return spec, spec.target, argument, "", False
        approved = spec.target if spec.kind in (
            "exe", "shortcut") else ""
        return (spec, spec.target, argument or spec.argument,
                approved, False)

    def display_name_for(self, target: str,
                         argument: str = "") -> str:
        """Label phrase for what ``open(target)`` will actually
        open under this profile's preferred apps -- the same
        redirect _launch_plan applies, computed without
        launching: "RustyFiles" for an Explorer task when the
        profile prefers RustyFiles, "Downloads in RustyFiles"
        for a folder, canonical display names otherwise
        (calc -> Calculator).  Cursor/progress labels use this
        so they never name a stale generic app."""
        from friday.windows.app_launch import (
            resolved_display_name)
        text = str(target or "").strip()
        if not text:
            return ""
        if text.lower().startswith(("http://", "https://")):
            from urllib.parse import urlparse
            return urlparse(text).hostname or "a website"
        pref_manager = self.preferred_apps.get("file_manager", "")
        if pref_manager and ("\\" in text or "/" in text):
            from pathlib import Path as _Path
            try:
                if _Path(text).expanduser().is_dir():
                    name = _Path(
                        text.replace("\\", "/")).name or text
                    return (f"{name} in "
                            f"{resolved_display_name(pref_manager)}")
            except OSError as exc:
                _record_error(self, "last_open_error",
                              "display_name_for", exc)
        return resolved_display_name(text, self.preferred_apps)

    def _record_target(self, win) -> None:
        # A failed/unusable read must not leave the previous
        # command's rect/title standing as this window's.
        self.last_target_rect = None
        self.last_target_title = ""
        try:
            rect = getattr(win, "rect", None)
            finite = self._finite_rect(rect) \
                if rect and len(rect) == 4 else None
            if finite is not None and finite[2] > 0 \
                    and finite[3] > 0 and finite[0] > -30000:
                self.last_target_rect = finite
                self.last_target_title = str(
                    getattr(win, "title", "") or "")
                return
            rectangle = getattr(win, "rectangle", None)
            if callable(rectangle):
                r = rectangle()
                finite = self._finite_rect(
                    (r.left, r.top, r.width(), r.height()))
                if finite is not None and finite[2] > 0 \
                        and finite[3] > 0 and finite[0] > -30000:
                    self.last_target_rect = finite
                    self.last_target_title = str(
                        win.window_text() or "")
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_open_error",
                          "_record_target", exc)

    @staticmethod
    def _usable_rect(win):
        """(x, y, w, h) of a listed window, or None when the
        rect is missing/degenerate/minimised (Win32 parks
        minimised windows near -32000)."""
        rect = getattr(win, "rect", None)
        try:
            if rect and len(rect) == 4:
                finite = DesktopSurface._finite_rect(rect)
                if finite is None:
                    return None
                x, y, w, h = finite
                if w > 0 and h > 0 and x > -30000 and y > -30000:
                    return (x, y, w, h)
        except (TypeError, ValueError):
            # Unreadable rect is unknown geometry, not a
            # usable window position.
            return None
        return None

    def window_rect_for_title(self, fragment: str):
        """Rect of the real window whose title contains
        ``fragment`` (foreground match first), or None.  This is
        the truthful virtual-cursor anchor for file steps: the
        editor window actually showing that file, never a
        fabricated screen-centre point."""
        needle = str(fragment or "").strip().lower()
        if not needle:
            return None
        matches = []
        for win in self._windows():
            title = str(getattr(win, "title", "") or "")
            if needle not in title.lower():
                continue
            rect = self._usable_rect(win)
            if rect is not None:
                matches.append(
                    (bool(getattr(win, "foreground", False)), rect))
        if not matches:
            return None
        matches.sort(key=lambda item: not item[0])
        return matches[0][1]

    def foreground_window_rect(self):
        """Rect of the current foreground window, or None."""
        for win in self._windows():
            if getattr(win, "foreground", False):
                return self._usable_rect(win)
        return None

    def editor_window_rect(self, filename: str = ""):
        """Rect of the editor window showing ``filename``, or of
        an editor showing only a generic/untitled document.

        Privacy bound: an editor window whose title names some
        *other* document is never used as the pre-step anchor.
        Pointing the overlay (and any evidence screenshot) at
        an unrelated tab the user happened to leave open --
        which may hold credentials or private notes -- exposes
        content the task never asked to touch.  No safe editor
        window means no anchor here; the executor shows an
        immediate status label instead."""
        needle = str(filename or "").strip().lower()
        best = None
        generic = ("untitled", "new tab", "new document",
                   "notepad", "wordpad", "text editor",
                   "editor", "document")
        for win in self._windows():
            rect = self._usable_rect(win)
            if rect is None:
                continue
            title = str(getattr(win, "title", "") or "").lower()
            process = str(
                getattr(win, "app_process", "")
                or getattr(win, "process", "") or "").lower()
            foreground = bool(getattr(win, "foreground", False))
            if needle and needle in title:
                rank = 0 if foreground else 1
            elif process in self._EDITOR_PROCESSES and (
                    not title or title.strip(" -") in generic
                    or any(title.startswith(g + " -")
                           or title.endswith("- " + g)
                           and title.split(" - ")[0].strip()
                           in generic for g in generic)):
                rank = 2 if foreground else 3
            else:
                continue
            if best is None or rank < best[0]:
                best = (rank, rect)
        return best[1] if best is not None else None

    def _focus_existing(self, win) -> bool:
        """Foreground an already-open window by handle and
        verify: focuser claims success, or the window list now
        shows it foreground. False when focus was refused."""
        hwnd = int(getattr(win, "hwnd", 0) or 0)
        if not hwnd:
            return False
        focuser = self._window_focuser
        if focuser is None:
            from friday.windows.app_launch import (
                foreground_window_ctypes)
            focuser = foreground_window_ctypes
        try:
            if focuser(hwnd):
                return True
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_focus_error",
                          "_focus_existing", exc)
            return False
        for info in self._windows():
            if int(getattr(info, "hwnd", 0) or 0) == hwnd:
                return bool(getattr(info, "foreground", False))
        return False

    @staticmethod
    def _info_rect_xyxy(win):
        """(x0, y0, x1, y1) for a listed window, or None.
        Listed rects are (x, y, w, h); minimised windows are
        parked far off-screen and have no usable rect."""
        rect = DesktopSurface._usable_rect(win)
        if rect is None:
            return None
        x, y, w, h = rect
        return (x, y, x + w, y + h)

    @staticmethod
    def _exposed_fraction(rect, occluders) -> float:
        """Fraction of ``rect`` (xyxy) not covered by any
        occluder rect (xyxy).  Pure geometry, used to judge
        whether a target window is actually visible on screen
        or merely present in the window list behind others."""
        rect = DesktopSurface._finite_rect(rect) \
            if rect is not None else None
        if rect is None:
            return 0.0
        area = max(0.0, rect[2] - rect[0]) * \
            max(0.0, rect[3] - rect[1])
        if area <= 0:
            return 0.0
        exposed = [tuple(rect)]
        for cut in occluders or []:
            if cut is None:
                continue
            cut = DesktopSurface._finite_rect(cut)
            if cut is None:
                return 0.0  # unknown coverage: fail closed
            nxt = []
            for piece in exposed:
                ix0 = max(piece[0], cut[0])
                iy0 = max(piece[1], cut[1])
                ix1 = min(piece[2], cut[2])
                iy1 = min(piece[3], cut[3])
                if ix1 <= ix0 or iy1 <= iy0:
                    nxt.append(piece)
                    continue
                if piece[1] < iy0:
                    nxt.append((piece[0], piece[1],
                                piece[2], iy0))
                if iy1 < piece[3]:
                    nxt.append((piece[0], iy1,
                                piece[2], piece[3]))
                if piece[0] < ix0:
                    nxt.append((piece[0], iy0, ix0, iy1))
                if ix1 < piece[2]:
                    nxt.append((ix1, iy0, piece[2], iy1))
            exposed = nxt
            if not exposed:
                break
        visible = sum(
            max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])
            for r in exposed)
        return max(0.0, min(1.0, visible / area))

    def _foreground_state_for(self, hwnd):
        """(state, info, exposed_fraction) for a window handle.

        state is "foreground" (the OS list shows it in front),
        "background" (a different window is foreground, so
        keystrokes and coordinate clicks would land elsewhere),
        or "unknown" (no handle, window not listed, or the
        enumeration carries no foreground flag at all -- fakes
        and degraded enumeration, where proceeding is the only
        option and verification falls to end-state read-back).
        exposed_fraction is the share of its rect not covered
        by windows above it in z-order, or None when no rect
        is known."""
        hwnd = int(hwnd or 0)
        if not hwnd:
            return "unknown", None, None
        wins = self._windows()
        target = None
        index = -1
        any_foreground = False
        for i, info in enumerate(wins):
            if getattr(info, "foreground", False):
                any_foreground = True
            if int(getattr(info, "hwnd", 0) or 0) == hwnd:
                target, index = info, i
        if target is None:
            return "unknown", None, None
        rect = self._info_rect_xyxy(target)
        fraction = None
        if rect is not None:
            occluders = []
            for info in wins[:index]:
                if getattr(info, "minimized", False):
                    continue
                if getattr(info, "transparent", False):
                    continue  # click-through: hides nothing
                if str(getattr(info, "title", "") or "") \
                        .strip() == "JARVIS overlay" or \
                        str(getattr(info, "class_name", "")
                            or "").lower() in (
                                "jarvisvirtualcursor",
                                "jarvisprogresscard"):
                    continue  # own click-through cursor/card
                other = self._info_rect_xyxy(info)
                if other is not None:
                    occluders.append(other)
            fraction = self._exposed_fraction(rect, occluders)
        if getattr(target, "foreground", False):
            return "foreground", target, fraction
        if any_foreground:
            return "background", target, fraction
        return "unknown", target, fraction

    def _bring_hwnd_foreground(self, hwnd, attempts: int = 2,
                               deadline=None,
                               force: bool = False) -> str:
        """Bring a window to the foreground and verify it.

        Tries the OS focuser (restore + BringWindowToTop +
        SetForegroundWindow, itself verified) and, on a second
        attempt, the UIA wrapper's set_focus -- Windows focus
        rules refuse one path in situations the other survives.
        Returns the verified state afterwards; a focuser claim
        with no enumeration to contradict it counts as
        "unknown", never as proven foreground."""
        hwnd = int(hwnd or 0)
        if not hwnd:
            return "unknown"
        state, _info, _frac = self._foreground_state_for(hwnd)
        if state == "foreground" and not force:
            return state
        # force: foreground yet covered by a topmost window --
        # raising z-order is still required; the foreground
        # flag alone is not a visible end state.
        claimed = False
        for attempt in range(max(1, attempts)):
            self._check_cancelled()
            if deadline is not None and attempt and \
                    self._clock() > deadline:
                break
            if attempt == 1:
                # Alternate path: UIA set_focus on the wrapper.
                try:
                    window = self._desktop().window(handle=hwnd)
                    window = self._materialise(window)
                    if window is not None:
                        self._focus_window(window)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_focus_error",
                                  "_bring_hwnd_foreground", exc)
            else:
                try:
                    import types as _types
                    if self._focus_existing(
                            _types.SimpleNamespace(hwnd=hwnd)):
                        claimed = True
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_focus_error",
                                  "_bring_hwnd_foreground", exc)
            state, _info, _frac = \
                self._foreground_state_for(hwnd)
            if state == "foreground":
                return state
            if attempt + 1 < attempts:
                self._sleep(0.15)
        state, _info, _frac = self._foreground_state_for(hwnd)
        if state == "background" and claimed:
            # The focuser claimed success but a fresh OS list
            # still shows another window in front: believe the
            # list -- keystrokes would go to that other window.
            return "background"
        return state

    def _minimize_owned_occluders(self, target_hwnd) -> int:
        """Minimise windows above ``target_hwnd`` that JARVIS
        owns: its overlay cursor/card identity, or a window
        the cleanup ledger proves JARVIS launched with
        hwnd+pid+process all matching the live window (a
        reused handle alone proves nothing).  Returns count.
        User windows are never minimised here."""
        wins = self._windows()
        target_index = None
        for i, info in enumerate(wins):
            if int(getattr(info, "hwnd", 0) or 0) == \
                    int(target_hwnd or 0):
                target_index = i
                break
        if target_index is None:
            return 0
        ledger_windows = {}
        try:
            for entry in self._ledger().entries:
                if entry.get("kind") in ("window", "launch") \
                        and entry.get("state") == "open" \
                        and entry.get("hwnd"):
                    ledger_windows[int(entry["hwnd"])] = entry
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_focus_error",
                          "_minimize_owned_occluders", exc)
            ledger_windows = {}
        minimized = 0
        for info in wins[:target_index]:
            if getattr(info, "minimized", False):
                continue
            hwnd = int(getattr(info, "hwnd", 0) or 0)
            if not hwnd:
                continue
            own_overlay = str(
                getattr(info, "title", "") or "").strip() == \
                "JARVIS overlay" or str(
                getattr(info, "class_name", "") or "").lower() \
                in ("jarvisvirtualcursor",
                    "jarvisprogresscard")
            entry = ledger_windows.get(hwnd)
            ledger_proven = False
            if entry is not None:
                pid = int(getattr(info, "pid", 0) or 0)
                process = str(
                    getattr(info, "app_process", "")
                    or getattr(info, "process", "")
                    or "").lower()
                entry_pid = int(entry.get("pid") or 0)
                entry_process = str(
                    entry.get("process") or "").lower()
                ledger_proven = bool(
                    entry_pid and pid == entry_pid
                    and entry_process
                    and process == entry_process)
            if own_overlay or ledger_proven:
                if self._minimize_window_hwnd(hwnd):
                    minimized += 1
        return minimized


    def _maximize_window_hwnd(self, hwnd) -> bool:
        """Maximise a foreground target window (reversible
        OS window state, no other window touched).  A
        half-covered window maximised to the work area is
        mostly exposed even under a small always-on-top
        sibling -- the human recovery when bring-to-front
        cannot uncover it."""
        try:
            if getattr(self, "_window_maximizer",
                       None) is not None:
                return bool(self._window_maximizer(int(hwnd)))
            if sys.platform != "win32":
                return False
            import ctypes
            return bool(ctypes.windll.user32.ShowWindow(
                int(hwnd), 3))  # SW_MAXIMIZE
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_focus_error",
                          "_maximize_window_hwnd", exc)
            return False

    def _relocate_window_for_visibility(self, hwnd, info,
                                          fraction) -> bool:
        """Shift a foreground-but-half-covered target window
        the minimum distance that exposes most of it.

        Bringing to front cannot uncover a window when an
        always-on-top / later-raised sibling covers half of
        it (PC smoke T01: foreground, exposed 0.4928, crop
        unjudged).  A human drags the window aside; this does
        the same geometrically: candidate shifts that clear
        each occluder (plus a small margin) are scored with
        the same exposed-fraction geometry, the smallest
        shift predicted to expose >=65% wins, size is kept,
        and no other window is minimised or closed.  Only a
        window already foreground is moved, once per final-
        visual recovery, and the caller re-verifies settled
        foreground+exposed afterwards -- a move that does
        not uncover it stays honestly unverified."""
        if info is None or fraction is None or \
                fraction >= 0.55:
            return False
        rect = self._info_rect_xyxy(info)
        if rect is None:
            return False
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        if width < 120 or height < 80:
            return False
        wins = self._windows()
        index = None
        for i, win in enumerate(wins):
            if int(getattr(win, "hwnd", 0) or 0) == int(hwnd):
                index = i
                break
        if index is None:
            return False
        occluders = []
        for win in wins[:index]:
            if getattr(win, "minimized", False) or \
                    getattr(win, "transparent", False):
                continue
            if str(getattr(win, "title", "") or "").strip() \
                    == "JARVIS overlay" or str(
                        getattr(win, "class_name", "")
                        or "").lower() in (
                            "jarvisvirtualcursor",
                            "jarvisprogresscard"):
                continue
            other = self._info_rect_xyxy(win)
            if other is not None and \
                    other[0] < rect[2] and other[2] > rect[0] \
                    and other[1] < rect[3] \
                    and other[3] > rect[1]:
                occluders.append(other)
        if not occluders:
            return False
        # Screen bounds when the OS will say; otherwise the
        # union of listed windows bounds the shift so the
        # target is never pushed into unseen space.
        bounds = None
        if getattr(self, "_window_mover", None) is None \
                and sys.platform == "win32":
            try:
                import ctypes
                user32 = ctypes.windll.user32
                bounds = (
                    user32.GetSystemMetrics(76),
                    user32.GetSystemMetrics(77),
                    user32.GetSystemMetrics(76)
                    + user32.GetSystemMetrics(78),
                    user32.GetSystemMetrics(77)
                    + user32.GetSystemMetrics(79))
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_focus_error",
                              "_relocate_window_for_visibility", exc)
                bounds = None
        if bounds is None:
            # No OS bounds (injected mover / degraded): the
            # union of listed windows bounds recovery, so a
            # shift never pushes the target into unseen
            # space.  A clearing shift that would leave the
            # union falls through to resize-placement inside
            # it instead of not firing at all.  Production
            # Windows supplies real metrics above.
            rects = [r for r in (
                self._info_rect_xyxy(w) for w in wins)
                if r is not None]
            if rects:
                bounds = (
                    min(r[0] for r in rects),
                    min(r[1] for r in rects),
                    max(r[2] for r in rects),
                    max(r[3] for r in rects))
        shifts = {(0, 0)}
        for occ in occluders:
            shifts.add((occ[2] - rect[0] + 16, 0))
            shifts.add((occ[0] - rect[2] - 16, 0))
            shifts.add((0, occ[3] - rect[1] + 16))
            shifts.add((0, occ[1] - rect[3] - 16))
            shifts.add((occ[2] - rect[0] + 16,
                        occ[3] - rect[1] + 16))
            shifts.add((occ[0] - rect[2] - 16,
                        occ[1] - rect[3] - 16))
        best = None
        for dx, dy in shifts:
            if not dx and not dy:
                continue
            moved = (rect[0] + dx, rect[1] + dy,
                     rect[2] + dx, rect[3] + dy)
            if bounds is not None and (
                    moved[0] < bounds[0] - 8
                    or moved[1] < bounds[1] - 8
                    or moved[2] > bounds[2] + 8
                    or moved[3] > bounds[3] + 8):
                continue
            exposed = self._exposed_fraction(
                moved, occluders)
            if exposed < 0.65:
                continue
            cost = abs(dx) + abs(dy)
            if best is None or cost < best[0]:
                best = (cost, moved, exposed)
        if best is None:
            # No same-size shift fits: a large / maximised
            # target half-covered by a sibling cannot be
            # shifted clear inside the screen at its current
            # size, so shifting alone never fired and the
            # exposed fraction never changed.  Place the
            # target itself, resized to fit, inside the
            # largest uncovered region of the screen bounds
            # (user windows still untouched; the move is a
            # reversible window state and the caller
            # re-verifies settled foreground+exposed).
            if bounds is None:
                return False
            place_bounds = bounds
            free = [tuple(place_bounds)]
            for cut in occluders:
                nxt = []
                for piece in free:
                    ix0, iy0 = max(piece[0], cut[0]), \
                        max(piece[1], cut[1])
                    ix1, iy1 = min(piece[2], cut[2]), \
                        min(piece[3], cut[3])
                    if ix1 <= ix0 or iy1 <= iy0:
                        nxt.append(piece)
                        continue
                    if piece[1] < iy0:
                        nxt.append((piece[0], piece[1],
                                    piece[2], iy0))
                    if iy1 < piece[3]:
                        nxt.append((piece[0], iy1,
                                    piece[2], piece[3]))
                    if piece[0] < ix0:
                        nxt.append((piece[0], iy0,
                                    ix0, iy1))
                    if ix1 < piece[2]:
                        nxt.append((ix1, iy0,
                                    piece[2], iy1))
                free = nxt
                if not free:
                    break
            placement = None
            for region in free:
                w = min(width, region[2] - region[0])
                h = min(height, region[3] - region[1])
                if w < 320 or h < 240:
                    continue
                x = min(max(rect[0], region[0]),
                        region[2] - w)
                y = min(max(rect[1], region[1]),
                        region[3] - h)
                moved = (x, y, x + w, y + h)
                if self._exposed_fraction(
                        moved, occluders) < 0.9:
                    continue
                # Prefer keeping the most area, then the
                # smallest move from where the user had it.
                cost = (-(w * h), abs(x - rect[0])
                        + abs(y - rect[1]))
                if placement is None or cost < placement[0]:
                    placement = (cost, moved, w, h)
            if placement is None:
                return False
            _cost, moved, width, height = placement
            try:
                if getattr(self, "_window_mover",
                           None) is not None:
                    return bool(self._window_mover(
                        int(hwnd), int(moved[0]),
                        int(moved[1]), int(width),
                        int(height)))
                if sys.platform != "win32":
                    return False
                import ctypes
                # A maximised window ignores SetWindowPos
                # sizing; restore first, then place.
                ctypes.windll.user32.ShowWindow(
                    int(hwnd), 9)  # SW_RESTORE
                return bool(
                    ctypes.windll.user32.SetWindowPos(
                        int(hwnd), 0, int(moved[0]),
                        int(moved[1]), int(width),
                        int(height), 0x0014))
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_focus_error",
                              "_relocate_window_for_visibility", exc)
                return False
        _cost, moved, _exposed = best
        try:
            if getattr(self, "_window_mover", None) is not None:
                return bool(self._window_mover(
                    int(hwnd), int(moved[0]), int(moved[1]),
                    int(width), int(height)))
            if sys.platform != "win32":
                return False
            import ctypes
            # SWP_NOZORDER | SWP_NOACTIVATE: move only, the
            # caller re-brings and re-verifies foreground.
            return bool(ctypes.windll.user32.SetWindowPos(
                int(hwnd), 0, int(moved[0]), int(moved[1]),
                int(width), int(height), 0x0014))
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_focus_error",
                          "_relocate_window_for_visibility", exc)
            return False

    def _ensure_final_visual_target(self, candidates, action,
                                    label="", max_rounds=4):
        """Leave the command's final visual target actually
        visible: foreground AND at least half its rect exposed,
        verified on a settled re-read, with bounded recovery.

        ``candidates`` is an hwnd, a window info, or a list of
        them (duplicate windows of one app are normal: a
        minimised/cloaked twin must not be the one judged
        while its sibling is the surface in use).  Each round
        tries every candidate: OS focuser, UIA set_focus, and
        a visual retake (pixels consulted, never a substitute
        for geometry -- a crop that reads fine while the
        window is covered still is not an exposed end state).
        Returns (ok, note, info): ok only on settled
        foreground+exposed proof; otherwise the note says
        exactly what was observed after the bounded retakes.
        Nothing here minimises or closes user windows to
        manufacture visibility."""
        if candidates is None:
            return False, "final visual target unknown", None
        if not isinstance(candidates, (list, tuple)):
            candidates = [candidates]
        hwnds = []
        for cand in candidates:
            hwnd = int(cand or 0) if isinstance(
                cand, (int, float)) else int(
                    getattr(cand, "hwnd", 0) or 0)
            if hwnd and hwnd not in hwnds:
                hwnds.append(hwnd)
        if not hwnds:
            return False, ("final visual target unverified "
                           "(no window handle)"), None
        best = None  # (fraction, state, info)
        vision_retakes = 0
        own_occluders_minimized = 0
        occluder_recovery_tried = set()
        relocation_tried = {}
        maximize_tried = set()
        for round_no in range(max(1, int(max_rounds))):
            self._check_cancelled()
            round_unknown = True
            for hwnd in hwnds[:4]:
                state, info, fraction = \
                    self._foreground_state_for(hwnd)
                if state != "foreground" or (
                        fraction is not None
                        and fraction < 0.55):
                    state = self._bring_hwnd_foreground(
                        hwnd, attempts=2,
                        force=(state == "foreground"))
                    state, info, fraction = \
                        self._foreground_state_for(hwnd)
                if state != "unknown" or fraction is not None:
                    round_unknown = False
                if fraction is not None and (
                        best is None or fraction > best[0]):
                    best = (fraction, state, info)
                if state == "foreground" and (
                        fraction is None or fraction >= 0.55):
                    # Settled retake: still foreground/exposed
                    # after a beat, not a transient flicker
                    # another window immediately covers.  The
                    # dwell also makes the transition
                    # observable in a multi-app sequence.
                    self._sleep(0.3)
                    state2, info2, fraction2 = \
                        self._foreground_state_for(hwnd)
                    if state2 == "foreground" and (
                            fraction2 is None
                            or fraction2 >= 0.5):
                        self._record_target(info2 or info)
                        exposed = (
                            f" exposed={fraction2:.2f}"
                            if fraction2 is not None else
                            " exposed=unknown")
                        return True, (
                            f"final visual target foreground"
                            f"{exposed} hwnd={hwnd} "
                            f"retakes={round_no}"), \
                            (info2 or info)
                    if fraction2 is not None and (
                            best is None
                            or fraction2 > best[0]):
                        best = (fraction2, state2, info2)
                    # Settled retake just under threshold is
                    # the state recovery must act on this
                    # round: judging recovery by the earlier
                    # (higher) fraction meant maximise /
                    # relocate never triggered at all.
                    if fraction2 is not None:
                        state, info, fraction = \
                            state2, info2 or info, fraction2
                if state == "foreground" and \
                        fraction is not None and \
                        fraction < 0.55 and \
                        hwnd not in occluder_recovery_tried:
                    # Foreground yet covered after bring
                    # attempts: bounded recovery minimises
                    # only occluders JARVIS itself owns --
                    # its overlay identity, or a window the
                    # cleanup ledger proves JARVIS launched
                    # (hwnd+pid+process match).  User windows
                    # are preserved; the target is brought
                    # above them or the result stays honestly
                    # unverified.
                    occluder_recovery_tried.add(hwnd)
                    own_occluders_minimized = \
                        self._minimize_owned_occluders(hwnd)
                    if own_occluders_minimized:
                        self._bring_hwnd_foreground(
                            hwnd, attempts=2, force=True)
                if state == "foreground" and \
                        fraction is not None and \
                        fraction < 0.55 and \
                        hwnd not in maximize_tried:
                    maximize_tried.add(hwnd)
                    if self._maximize_window_hwnd(hwnd):
                        # Poll the exposed fraction (cheap OS
                        # list) instead of a fixed settle; the
                        # bring + recheck below still decide.
                        def _maximised():
                            st, _i, fr = \
                                self._foreground_state_for(hwnd)
                            return (st == "foreground" and
                                    (fr is None or fr >= 0.55)), fr
                        self._poll_until(
                            _maximised, timeout_s=0.25,
                            interval_s=0.125)
                        self._bring_hwnd_foreground(
                            hwnd, attempts=2, force=True)
                        state, info, fraction = \
                            self._foreground_state_for(hwnd)
                        if fraction is not None and (
                                best is None
                                or fraction > best[0]):
                            best = (fraction, state, info)
                        if state == "foreground" and (
                                fraction is None
                                or fraction >= 0.55):
                            continue
                if state == "foreground" and \
                        fraction is not None and \
                        fraction < 0.55 and \
                        relocation_tried.get(hwnd, 0) < 2:
                    # Foreground yet half-covered after bring
                    # + owned-occluder recovery: shift the
                    # target itself aside (minimum geometric
                    # move, size kept, user windows untouched)
                    # and re-verify; never lower the exposed
                    # threshold to manufacture a pass.
                    relocation_tried[hwnd] = \
                        relocation_tried.get(hwnd, 0) + 1
                    if self._relocate_window_for_visibility(
                            hwnd, info, fraction):
                        self._bring_hwnd_foreground(
                            hwnd, attempts=2, force=True)
                        state, info, fraction = \
                            self._foreground_state_for(hwnd)
                        if fraction is not None and (
                                best is None
                                or fraction > best[0]):
                            best = (fraction, state, info)
                        if state == "foreground" and (
                                fraction is None
                                or fraction >= 0.55):
                            continue
                if state == "foreground" and \
                        fraction is not None and \
                        fraction < 0.55 and \
                        vision_retakes < 2:
                    # Foreground yet covered: consult pixels
                    # once per round (the crop may show the
                    # covering surface/modal to recover from),
                    # then keep recovering geometrically.
                    vision_retakes += 1
                    try:
                        rect = self._info_rect_xyxy(info) \
                            if info is not None else None
                        crop = None
                        if rect and rect[2] > rect[0] \
                                and rect[3] > rect[1]:
                            crop = (int(rect[0]), int(rect[1]),
                                    int(rect[2] - rect[0]),
                                    int(rect[3] - rect[1]))
                        self._vision_ambiguity(
                            action, label or "",
                            "final visual target foreground "
                            "but exposed fraction "
                            f"{fraction if fraction is None else round(fraction, 2)}; "
                            "visual retake during bounded "
                            "recovery", rect=crop)
                    except Exception as exc:
                        if isinstance(exc, TaskCancelled):
                            raise
                        _record_error(self, "last_focus_error",
                                      "_ensure_final_visual_target", exc)
            if round_unknown:
                # Enumeration carries neither a foreground
                # flag nor rects (degraded/fake listing):
                # retakes cannot manufacture proof, and
                # claiming exposed would be a fake.  One
                # bounded round, honest unknown.
                return False, (
                    "final visual target NOT verified exposed "
                    "(foreground/exposed unknown in window "
                    "enumeration; visual unverified)"), None
            if round_no + 1 < max_rounds:
                self._sleep(0.25)
        if best is not None:
            fraction, state, info = best
            return False, (
                f"final visual target NOT verified exposed "
                f"(state={state} exposed={fraction:.2f} "
                f"after {max_rounds} bounded retakes; "
                "visual unverified)"), info
        return False, (
            "final visual target NOT verified exposed "
            "(window not in OS list after bounded retakes; "
            "visual unverified)"), None

    def _matching_window_candidates(self, spec, windows):
        """Every window matching ``spec``, best first.

        Duplicate windows of one app are normal (two frame-host
        Calculator windows, a minimised twin): judging only
        the first match leaves the real surface covered while
        a dead twin is chased.  Ranking: usable rect and
        non-minimised first, then foreground, then largest --
        a foreground-but-covered window still gets its chance
        in the bounded final-visual rounds."""
        from friday.windows.app_launch import match_window
        remaining = list(windows or [])
        out = []
        seen = set()
        while remaining and len(out) < 6:
            win = match_window(spec, remaining)
            if win is None:
                break
            hwnd = int(getattr(win, "hwnd", 0) or 0)
            if hwnd and hwnd in seen:
                break
            seen.add(hwnd)
            out.append(win)
            remaining = [w for w in remaining if w is not win]
        def rank(win):
            rect = self._info_rect_xyxy(win)
            area = ((rect[2] - rect[0]) * (rect[3] - rect[1])
                    if rect else 0)
            return (rect is not None,
                    not bool(getattr(win, "minimized", False)),
                    bool(getattr(win, "foreground", False)),
                    area)
        out.sort(key=rank, reverse=True)
        return out

    @_vision_evidence_command
    def open(self, target: str, argument: str = "",
             *, _recover_dialogs: bool = True) -> str:
        """Open an app/folder/protocol/document and prove it.

        Returns an ``evidence: ...`` string naming the window (or
        process) observed after launch.  Raises
        SurfaceUnavailable/AppNotFound with the reason when the
        app is not installed or no window appears.  Explorer/
        folder opens are proved by a *new* explorer.exe window;
        if the first launch produces none, one relaunch with the
        alternate folder argument is tried inside the same
        timeout instead of failing on the shell's no-op."""
        refusal = ssrf_refusal(target)
        if refusal:
            raise SurfaceUnavailable(refusal)
        from friday.windows.app_launch import (
            LaunchSpec, match_new_window, match_window,
            protocol_allowed)
        target = str(target or "").strip()
        if not target:
            raise SurfaceUnavailable("empty open target")
        # Generic role target ("browser", "music app", "text
        # editor") with a profile preference: open the chosen
        # app, matching display_name_for's label.  Explicitly
        # named apps are never substituted here (the file-
        # manager redirect in _launch_plan is the one exception,
        # and its label mirrors it).
        from friday.windows.app_launch import (
            app_role, is_generic_role_target)
        if is_generic_role_target(target):
            preferred = self.preferred_apps.get(
                app_role(target) or "", "")
            if preferred:
                target = preferred
        low = target.lower()
        if low.startswith(("http://", "https://")):
            # A URL on the desktop hand (no browser attached):
            # ShellExecute opens the default browser.
            spec = LaunchSpec("Browser", target, "url",
                              (), (), "url")
        elif protocol_allowed(target) or \
                low in ("ms-settings:",):
            from friday.windows.app_launch import spec_for_protocol
            spec = spec_for_protocol(target)
        elif "\\" in target or "/" in target:
            # Local document/folder path: validated in shell_launch.
            if target.startswith("~"):
                import os as _os
                target = _os.path.expanduser(target)
            from pathlib import Path as _Path
            name = _Path(target.replace("\\", "/")).name or target
            spec = LaunchSpec(name, target, "path",
                              (), (name.lower(),),
                              "local path")
        else:
            spec = self._resolve_named(target)
        self.last_open_spec = spec
        # Desktop awareness at open-app/editor task start:
        # inventory + proven-stale tidy before launching into
        # clutter (cached inside one command, bounded).
        try:
            self.desktop_awareness_pass(
                reason="open",
                keep_path=target if spec.kind == "path"
                else "", budget_s=5.0)
        except TaskCancelled:
            raise
        except Exception as exc:
            _record_error(self, "last_open_error",
                          "open", exc)
        spec, launch_target, launch_arg, approved, strict_new = \
            self._launch_plan(spec, argument)
        self.last_open_spec = spec
        before = self._windows()
        existing = match_window(spec, before) if before else None
        was_open = existing is not None
        # Text document into a tabbed editor: the exact tab is
        # the target, never the editor window as a whole.  A
        # launch into a running editor may add the tab without
        # activating it (window title keeps naming the previous
        # document) or be swallowed entirely, while the OS
        # foregrounds the editor showing that other document.
        _is_text_path = False
        _file_name = ""
        _editor_running = False
        if spec.kind == "path":
            from pathlib import Path as _P2
            _pp = _P2(target.replace("\\", "/"))
            _file_name = _pp.name
            _is_text_path = _pp.suffix.lower() in self._TEXT_EXTS
            _editor_running = any(
                str(getattr(w, "app_process", "")
                    or getattr(w, "process", "") or "").lower()
                in self._EDITOR_PROCESSES for w in before)
        if _is_text_path and _editor_running:
            _win, _tab, _selected = \
                self._select_exact_file_tab(_file_name,
                                            budget_s=2.5)
            if _win is not None and not _selected:
                # A stale modal may be eating the selection:
                # one bounded dismissal, one re-select, then an
                # honest error -- never foreground the host
                # while it shows another document.
                try:
                    self.dismiss_stale_file_dialogs(
                        keep_path=target, budget_s=1.5)
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(self, "last_open_error",
                                  "open", exc)
                _win, _tab, _selected = \
                    self._select_exact_file_tab(_file_name,
                                                budget_s=2.0)
            if _win is not None and _selected:
                if _recover_dialogs:
                    # Exact tab selected is not proof no modal
                    # sits over it (session-restore cannot-find
                    # beside the selected exact tab): recover
                    # in the host before claiming the open.
                    try:
                        self._editor_modal_recovery(
                            keep_path=target,
                            phase="open-exact-tab",
                            budget_s=3.5)
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        _record_error(self, "last_open_error",
                                      "open", exc)
                for _info in self._windows():
                    if _file_name.lower() in str(
                            getattr(_info, "title", "")
                            or "").lower():
                        _ok, _visual, _verified = \
                            self._ensure_final_visual_target(
                                _info, "open",
                                label=_file_name)
                        self._record_target(
                            _verified or _info)
                        return (
                            f"evidence: {_file_name} tab "
                            f"selected in editor window "
                            f"{_info.title!r} (pid {_info.pid}; "
                            "exact tab verified, no relaunch; "
                            f"{_visual})")
                return (f"evidence: {_file_name} tab selected "
                        "and verified in its editor")
            if _win is not None and not _selected:
                exc = SurfaceUnavailable(
                    f"{_file_name} tab exists but could not "
                    "be selected; not foregrounding the editor "
                    "while it shows another document")
                exc.retryable = False
                raise exc
        # No pre-launch dialog scan: a stale modal does not stop
        # the launch adding its tab, and one post-open recovery
        # pass handles modals that were already there plus any
        # session-restore modal the launch raises.  Scanning
        # before AND after (and again in the caller) was the
        # 128s stall.
        # Open-existing-app: foreground/refocus the window that
        # is already there instead of launching a second copy
        # that may do nothing attributable (smoke T01: Calculator
        # pre-existing in its UWP frame, never brought forward).
        # Only when the launch carries no extra argument to
        # honour (a folder/search argument must still launch).
        # A generic launch argument (the home folder a file
        # manager opens by default, a shell folder) does not
        # need a fresh window: launching one every time is how
        # repeated open commands stack duplicate windows of
        # the same app across the desktop.  A specific folder
        # argument is honoured by reuse only when the existing
        # window already shows that folder (its title names
        # it); any other specific argument still launches.
        # A folder/path spec's own argument IS the specific
        # folder/document, never generic: treating it as
        # generic reused whatever file-manager window was
        # open instead of opening the requested folder.
        # For folder/path specs the specific folder/document
        # may ride in spec.target with an empty launch
        # argument; that is still a specific request.
        _effective_arg = launch_arg or (
            spec.target if spec.kind in ("folder", "path")
            else "")
        _arg_generic = not _effective_arg or \
            (_effective_arg == spec.argument
             and spec.kind not in ("folder", "path")) or \
            str(_effective_arg).lower().startswith("shell:")
        if not _arg_generic and _effective_arg:
            try:
                from pathlib import Path as _HP
                _arg_generic = _HP(str(_effective_arg)) \
                    .expanduser() == _HP.home()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_open_error",
                              "open", exc)
        _arg_named = False
        if existing is not None and _effective_arg:
            try:
                from pathlib import Path as _NP
                _leaf = _NP(str(_effective_arg).replace(
                    "\\", "/")).name.strip().lower()
                _arg_named = len(_leaf) >= 3 and _leaf in str(
                    getattr(existing, "title", "") or "").lower()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_open_error",
                              "open", exc)
        # Reuse-first, generally: an existing matching window
        # is the app already open.  Launching another copy
        # because the proof wanted a "new" window (generic
        # file-manager open) or because focus was refused is
        # how duplicate Calculator/Paint/editor windows stack
        # up and memory climbs.  A specific folder/document
        # argument the existing window does not already show
        # still launches (it must open that folder/document).
        can_refocus = (
            existing is not None
            and (not strict_new or _arg_named or _arg_generic)
            and spec.kind in ("exe", "protocol", "shortcut",
                              "path", "folder")
            and (_arg_generic or _arg_named
                 or spec.kind == "path"))
        if can_refocus:
            if spec.kind == "path" and _recover_dialogs:
                try:
                    self.dismiss_stale_file_dialogs(
                        keep_path=target, budget_s=1.5)
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(self, "last_open_error",
                                  "open", exc)
            # Identity delta: which exact window (hwnd/pid)
            # existed before, whether it was foreground, and
            # what this command changed.  A pre-existing app
            # is attributed by bringing that identity to
            # foreground+exposed -- never by claiming a new
            # window, and never by a stale already-open note
            # while it sits covered (smoke T01 Calculator).
            before_fg = {
                int(getattr(w, "hwnd", 0) or 0):
                bool(getattr(w, "foreground", False))
                for w in before}
            candidates = self._matching_window_candidates(
                spec, before) or [existing]
            ok, visual_note, verified = \
                self._ensure_final_visual_target(
                    candidates, "open", label=spec.name)
            chosen = verified or existing
            chosen_hwnd = int(
                getattr(chosen, "hwnd", 0) or 0)
            was_fg = before_fg.get(chosen_hwnd, False)
            delta = (
                f"identity delta: hwnd={chosen_hwnd} "
                f"pid={getattr(chosen, 'pid', 0)} "
                f"preexisting=1 new_window=0 "
                f"foreground {int(was_fg)}->"
                f"{int(bool(getattr(chosen, 'foreground', False)) or ok)}; "
                f"{visual_note}")
            self._record_target(chosen)
            self._set_window(None)
            if ok and was_fg:
                return (f"evidence: {spec.name} window "
                        f"{chosen.title!r} is already open "
                        f"and foreground (pid {chosen.pid}; "
                        f"{delta}; resolved via "
                        f"{spec.source or spec.kind})")
            if ok:
                return (f"evidence: {spec.name} window "
                        f"{chosen.title!r} was already open; "
                        f"brought to foreground (pid "
                        f"{chosen.pid}; {delta}; resolved via "
                        f"{spec.source or spec.kind})")
            if strict_new:
                # File-manager generic open with focus refused:
                # an old folder window behind other apps does
                # not prove this open; launch the attributable
                # new window (strict-new proof below).
                pass
            else:
                # Focus refused after bounded recovery across
                # every matching window: the app is still
                # already open.  Launching a second copy to
                # chase foreground is how duplicates
                # accumulate; done with the failure explicit
                # instead of a fake visible claim.  (A
                # specific document/folder argument never
                # reaches here: can_refocus is False for it
                # and the launch below honours it.)
                return (f"evidence: {spec.name} window "
                        f"{chosen.title!r} was already open "
                        f"(pid {chosen.pid}; foreground not "
                        "verified, existing window reused "
                        "instead of launching a duplicate; "
                        f"{delta}; resolved via "
                        f"{spec.source or spec.kind})")
        self._launch(launch_target, argument=launch_arg,
                     approved_target=approved)
        self._set_window(None)
        # Poll for the window/process.  Cold app starts (Spotify,
        # Brave) take seconds; the old 0.15s verify window marked
        # them failed and relaunched them twice more.
        import time as _time
        _poll_budget = max(0.0, self._open_timeout_s)
        if _is_text_path and _editor_running:
            # Warm editor: the tab appears in well under a
            # second when the launch lands.  Polling the full
            # cold-start budget for a swallowed launch only
            # delays the honest error (and the relaunch below).
            _poll_budget = min(_poll_budget, 7.0)
        _started = _time.monotonic()
        deadline = _started + _poll_budget
        relaunched = False
        extended = False
        _tab_checks = 0
        _next_tab_check = _started + 0.4
        while True:
            self._check_cancelled()
            windows = self._windows()
            win = None
            if windows:
                win = match_new_window(spec, windows, before) \
                    if strict_new else match_window(spec, windows)
            if win is None and _is_text_path and \
                    _time.monotonic() >= _next_tab_check and \
                    _time.monotonic() < deadline:
                # Title does not name the file yet: the tab may
                # exist unselected behind another document.
                # Select the exact tab (bounded, editor hosts
                # only) instead of polling the title in vain.
                _tab_checks += 1
                _next_tab_check = _time.monotonic() + 1.2
                _win, _tab, _selected = \
                    self._select_exact_file_tab(
                        _file_name, budget_s=1.5)
                if _selected:
                    for _info in self._windows():
                        if _file_name.lower() in str(
                                getattr(_info, "title", "")
                                or "").lower():
                            win = _info
                            break
                    if win is None:
                        return (
                            f"evidence: {_file_name} tab "
                            "selected and verified in its "
                            "editor after launch")
                elif _win is not None and _tab_checks >= 2:
                    exc = SurfaceUnavailable(
                        f"launched {_file_name} but its tab "
                        "could not be selected; not "
                        "foregrounding the editor while it "
                        "shows another document")
                    exc.retryable = False
                    raise exc
            if win is not None:
                self._record_target(win)
                # Ledger: only a window that was not there
                # before is JARVIS-launched proof; refocusing
                # the user's window claims no ownership.
                try:
                    if int(getattr(win, "hwnd", 0) or 0) \
                            not in {
                                int(getattr(w, "hwnd", 0)
                                    or 0) for w in before}:
                        self._ledger().record_launch(
                            spec.name,
                            process=str(getattr(
                                win, "app_process", "")
                                or getattr(
                                    win, "process", "")
                                or ""),
                            hwnd=int(getattr(
                                win, "hwnd", 0) or 0),
                            pid=int(getattr(
                                win, "pid", 0) or 0))
                    if _is_text_path and _file_name.lower() \
                            not in " ".join(
                                str(getattr(w, "title", "")
                                    or "").lower()
                                for w in before):
                        self._ledger().record_tab(
                            target,
                            process=str(getattr(
                                win, "app_process", "")
                                or getattr(
                                    win, "process", "")
                                or ""))
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_open_error",
                                  "open", exc)
                if spec.kind == "path" and _recover_dialogs:
                    try:
                        self.dismiss_stale_file_dialogs(
                            keep_path=target, budget_s=1.5)
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        _record_error(self, "last_open_error",
                                      "open", exc)
                # Final visual target + identity delta: the
                # opened window (new hwnd, or the pre-existing
                # identity a launch reactivated) must end
                # foreground+exposed on a settled re-read,
                # trying duplicate matching windows boundedly,
                # or the evidence says visual unverified.
                before_hwnds = {
                    int(getattr(w, "hwnd", 0) or 0)
                    for w in before}
                before_fg = {
                    int(getattr(w, "hwnd", 0) or 0):
                    bool(getattr(w, "foreground", False))
                    for w in before}
                candidates = [win] + [
                    w for w in self._matching_window_candidates(
                        spec, windows)
                    if int(getattr(w, "hwnd", 0) or 0)
                    != int(getattr(win, "hwnd", 0) or 0)]
                visual_ok, visual_note, verified = \
                    self._ensure_final_visual_target(
                        candidates, "open", label=spec.name)
                chosen = verified or win
                chosen_hwnd = int(
                    getattr(chosen, "hwnd", 0) or 0)
                is_new = chosen_hwnd not in before_hwnds
                delta = (
                    f"identity delta: hwnd={chosen_hwnd} "
                    f"pid={getattr(chosen, 'pid', 0)} "
                    f"preexisting={int(not is_new)} "
                    f"new_window={int(is_new)} "
                    f"foreground "
                    f"{int(before_fg.get(chosen_hwnd, False))}->"
                    f"{int(visual_ok)}; {visual_note}")
                return (
                    f"evidence: {spec.name} window "
                    f"{chosen.title!r} "
                    f"is open (pid {chosen.pid}"
                    f"{', new window' if strict_new else ''}"
                    f"{', already open' if was_open and not strict_new else ''}; "
                    f"{delta}; "
                    f"resolved via {spec.source or spec.kind})")
            if spec.kind == "url":
                return (f"evidence: {target} handed to the "
                        "default browser via ShellExecute")
            if not windows and spec.kind in ("protocol", "path"):
                # No window enumeration available (off-Windows
                # fake / enumeration failed): ShellExecute itself
                # succeeded, which is the available evidence.
                return (f"evidence: {spec.name} launched via "
                        f"{launch_target} (window list "
                        "unavailable"
                        + (f": {self.last_window_list_error}"
                           if getattr(
                               self,
                               "last_window_list_error", "")
                           else "")
                        + "; open not window-verified)")
            now = _time.monotonic()
            if _is_text_path and _editor_running and \
                    not relaunched and \
                    now >= _started + 2.5 and now < deadline:
                # Warm editor swallowed the first launch (no
                # tab, no title): one relaunch, same exact
                # path, inside the same bounded budget.
                relaunched = True
                try:
                    self._launch(launch_target,
                                 argument=launch_arg,
                                 approved_target=approved)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_open_error",
                                  "open", exc)
            if strict_new and not relaunched and \
                    now >= deadline - max(
                        0.0, self._open_timeout_s) / 2.0 and \
                    now < deadline:
                # Half the budget gone, no new Explorer window:
                # the shell swallowed the first launch.  Relaunch
                # once with the alternate argument (home folder
                # path instead of the shell folder, or the shell
                # folder instead of a folder path).
                relaunched = True
                import os as _os
                alt = _os.path.expanduser("~") \
                    if launch_arg.startswith("shell:") \
                    else "shell:MyComputerFolder"
                try:
                    self._launch(launch_target, argument=alt,
                                 approved_target=approved)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_open_error",
                                  "open", exc)
            if now >= deadline:
                # Progress extension, once bounded: a new
                # window/pid/foreground delta means a slow
                # first-run/update start is still arriving;
                # one fixed budget false-failed present apps.
                # No signal -> no extension, honest failures
                # stay fast.
                if not extended and _poll_budget > 0:
                    before_hwnds = {
                        int(getattr(w, "hwnd", 0) or 0)
                        for w in before}
                    fresh = self._windows()
                    progress = any(
                        int(getattr(w, "hwnd", 0) or 0)
                        not in before_hwnds for w in fresh)
                    if progress:
                        extended = True
                        deadline = now + min(
                            _poll_budget / 2.0, 10.0)
                        continue
                break
            self._sleep(self._poll_s)
        # Deadline settle + re-match + identity rescue: a
        # window appearing in the final poll interval, an
        # untitled main window, or a same-pid what's-new dialog
        # pair is present-app proof, not a launch failure.
        # Claim only with an identity link (spec process or
        # same pid as such a window); a foreign dialog alone
        # never proves the open.
        self._sleep(0.3)
        final_windows = self._windows()
        if not final_windows:
            return (f"evidence: {spec.name} launched via "
                    f"{launch_target} (window list unavailable"
                    + (f": {self.last_window_list_error}"
                       if getattr(
                           self, "last_window_list_error", "")
                       else "")
                    + "; open not window-verified)")
        win = match_new_window(spec, final_windows, before) \
            if strict_new else match_window(
                spec, final_windows)
        if win is None:
            procs = {str(p).lower()
                     for p in (spec.process_names or ())}
            identity_pids = {
                int(getattr(w, "pid", 0) or 0)
                for w in final_windows
                if str(getattr(w, "app_process", "")
                       or "").lower() in procs}
            identity_pids.discard(0)
            for cand in final_windows:
                if int(getattr(cand, "pid", 0) or 0) \
                        in identity_pids and (
                        getattr(cand, "foreground", False)
                        or not str(getattr(
                            cand, "title", "") or "").strip()):
                    win = cand
                    break
        if win is not None:
            self._record_target(win)
            title = str(getattr(win, "title", "") or "")
            dialog_note = (
                f"dialog {title!r} foreground, main window "
                "unverified" if title and any(
                    phrase in title.lower() for phrase in (
                        "what's new", "whats new", "welcome",
                        "update", "getting started"))
                else f"window {title!r} present at deadline "
                     "re-match")
            return (
                f"evidence: {spec.name} is open (pid "
                f"{getattr(win, 'pid', 0)}; {dialog_note}; "
                f"identity delta: hwnd="
                f"{int(getattr(win, 'hwnd', 0) or 0)} "
                f"process={getattr(win, 'app_process', '') or getattr(win, 'process', '')}; "
                f"resolved via {spec.source or spec.kind})")
        before_hwnds = {int(getattr(w, "hwnd", 0) or 0)
                        for w in before}
        delta = "; ".join(
            f"hwnd={int(getattr(w, 'hwnd', 0) or 0)} "
            f"title={str(getattr(w, 'title', '') or '')[:60]!r} "
            f"process={getattr(w, 'app_process', '') or getattr(w, 'process', '')} "
            f"fg={int(bool(getattr(w, 'foreground', False)))}"
            for w in final_windows
            if int(getattr(w, "hwnd", 0) or 0)
            not in before_hwnds) or "no new windows"
        exc = SurfaceUnavailable(
            f"launched {spec.name} ({launch_target}"
            f"{' ' + launch_arg if launch_arg else ''}) but no "
            f"{'new ' if strict_new else ''}{spec.name} window "
            f"appeared within {_poll_budget:g}s"
            f"{' (+progress extension)' if extended else ''}; "
            "it may have failed to start or opened "
            f"minimised/to the tray; observed delta: {delta}")
        exc.retryable = False
        raise exc

    # -- deterministic file write ---------------------------------------
    @_vision_evidence_command
    def write_file(self, path: str, content: str) -> str:
        """Create parent folders, write ``content`` exactly to
        ``path``, read it back, then open it in Notepad and prove
        the Notepad window shows it.

        This replaces the GUI Save-As dance for dictated notes:
        on the text20 PC the parent folder did not exist, Save As
        stalled on its error dialog, the file was never created
        and the command was still 'running' at check time.  The
        write is deterministic and idempotent (same content), so
        a retry can never duplicate or corrupt the note."""
        from pathlib import Path as _Path
        raw = str(path or "").strip().strip("\"'")
        if not raw or any(ch in raw for ch in '\n\r"<>|&;`'):
            raise SurfaceUnavailable(
                f"refusing file path {path!r}")
        if raw.startswith("\\\\") or raw.startswith("//"):
            raise SurfaceUnavailable(
                f"refusing UNC file path {path!r}")
        if ":" in raw[2:]:
            raise SurfaceUnavailable(
                f"refusing alternate-data-stream path {path!r}")
        target = _Path(raw).expanduser()
        raw = str(target)
        # Modal recovery at the START of the write: a stale
        # cannot-find modal already up in the editor host
        # (session restore of a deleted earlier note) blocks
        # tab selection/open before any post-open check runs.
        try:
            self.desktop_awareness_pass(
                reason="write", keep_path=raw,
                budget_s=5.5)
        except TaskCancelled:
            raise
        except Exception as exc:
            self.last_write_recovery_error = (
                "pre-write awareness failed: "
                + _exc_note(exc))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8",
                              newline="")
            # Exact read-back from bytes: text-mode reads
            # translate line endings, masking/faking a
            # match (and Path.read_text has no newline=
            # before Python 3.13).
            written = target.read_bytes().decode("utf-8")
        except OSError as exc:
            err = SurfaceUnavailable(
                f"could not write {raw}: {_exc_note(exc)}")
            err.retryable = False
            raise err
        if written != str(content):
            err = SurfaceUnavailable(
                f"write to {raw} did not read back exactly")
            err.retryable = False
            raise err
        self._record_jarvis_file(raw, str(content))
        name = _Path(raw.replace("\\", "/")).name or raw
        self._check_cancelled()
        # A pre-existing stale modal in the foreground editor
        # can block the new tab from appearing at all, turning
        # open() into a full timeout poll.  Dismiss safe
        # blocking dialogs first (targeted, bounded); a human
        # dialog is left for the post-open check to report.
        # Cancel is never swallowed here.
        try:
            self.dismiss_stale_file_dialogs(
                keep_path=raw, budget_s=3.0)
        except TaskCancelled:
            raise
        except Exception as exc:
            self.last_write_recovery_error = (
                "pre-open dialog dismissal failed: "
                + _exc_note(exc))
        self._check_cancelled()
        # Show it in Notepad (the editor the user asked for);
        # open() polls for the window titled with the file name.
        try:
            evidence = self.open(raw, _recover_dialogs=False)
        except TaskCancelled:
            raise
        except Exception as exc:
            err = SurfaceUnavailable(
                f"wrote {name} exactly "
                f"({len(str(content))} chars) but opening it in "
                f"Notepad failed: {_exc_note(exc)}")
            err.retryable = False
            raise err
        # Conclusive post-open check (complete scan + settle
        # for async session-restore modals).  A modal still
        # showing over the exact new file, or a check that
        # could not conclude, is not a successful show however
        # exact the bytes are.
        blocking = self._blocking_dialog_after(raw)
        modal_note = ""
        if blocking and blocking.startswith("could not verify") \
                and int(getattr(
                    self, "_last_blocking_recovered", 0)) > 0:
            modal_note = ("; stale dialog dismissed and "
                          "verified gone, final modal scan "
                          "inconclusive")
            blocking = ""
        if blocking:
            err = SurfaceUnavailable(
                f"wrote {name} exactly but {blocking}"
                if blocking.startswith("could not verify")
                else f"wrote {name} exactly but a stale file "
                     f"dialog is still showing over it: "
                     f"{blocking}")
            err.retryable = False
            raise err
        return (f"evidence: wrote {name} exactly "
                f"({len(str(content))} chars, parent folder "
                f"ensured, read back verified){modal_note}; "
                f"{evidence}")

    # -- file tabs / stale dialogs / close+reopen ---------------------
    _DIALOG_SKIP_PROCESSES = frozenset({
        "chrome.exe", "brave.exe", "msedge.exe", "firefox.exe",
        "spotify.exe"})
    # Document/editor hosts whose embedded modal can block a
    # file task.  Their windows are scanned first (and are the
    # targeted tier); every other top-level window is only
    # scanned with leftover budget.  Scanning all 16 windows'
    # UIA trees on every recovery pass was the multi-10s stall:
    # each children()/name/role is a cross-process COM call.
    _EDITOR_PROCESSES = frozenset({
        "notepad.exe", "wordpad.exe", "write.exe", "code.exe",
        "code - insiders.exe", "devenv.exe", "notepad++.exe",
        "sublime_text.exe", "atom.exe", "winword.exe",
        "excel.exe", "powerpnt.exe", "acrobat.exe",
        "acrord32.exe", "soffice.bin", "obsidian.exe",
        "typora.exe", "texteditor.exe"})

    @staticmethod
    def _info_identity(info):
        process = str(
            getattr(info, "app_process", "")
            or getattr(info, "process", "")
            or "").lower()
        title = str(getattr(info, "title", "") or "")
        foreground = bool(getattr(info, "foreground", False))
        hwnd = int(getattr(info, "hwnd", 0) or 0)
        return process, title, foreground, hwnd

    def _info_tier(self, info, keep_name: str = "") -> int:
        """Modal-host tier from the cheap OS window list alone
        (no UIA call): 0 = likely host (foreground, editor /
        document process, dialog-titled, showing the keep
        file), 1 = process identity unknown, 2 = known other
        app, 9 = browser/media process a dialog scan must
        never walk."""
        process, title, foreground, _hwnd = \
            self._info_identity(info)
        if process in self._DIALOG_SKIP_PROCESSES:
            return 9
        low = title.lower()
        if foreground or process in self._EDITOR_PROCESSES:
            return 0
        if keep_name and keep_name in low:
            return 0
        if any(phrase in low for phrase in _DIALOG_KEYWORDS):
            return 0
        if any(word in low for word in (
                "notepad", "wordpad", "text editor", "untitled")):
            return 0
        if re.search(r"\.[a-z0-9]{1,8}(\s|-|$)", low):
            return 0
        if not process:
            return 1
        return 2

    def _tag_window(self, win, info) -> None:
        process, title, foreground, _hwnd = \
            self._info_identity(info) if info is not None \
            else ("", "", False, 0)
        try:
            win._jarvis_process = process
            win._jarvis_title = title
            win._jarvis_foreground = foreground
            win._jarvis_known = info is not None
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_focus_error",
                          "_tag_window", exc)

    @staticmethod
    def _wrapper_handle(win) -> int:
        try:
            return int(win.element_info.handle or 0)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_wrapper_handle failed: %s",
                      _exc_note(exc))
            try:
                return int(getattr(win, "hwnd", 0) or 0)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_wrapper_handle failed: %s",
                          _exc_note(exc))
                return 0

    def _uia_windows(self, cap: int = 24, deadline=None,
                     targeted: bool = False,
                     keep_name: str = "", stats=None):
        """Top-level UIA windows for dialog/tab work, host-
        targeted and deadline-bounded.

        The cheap OS window list (ctypes EnumWindows) decides
        which windows could host the modal -- foreground,
        editor/document processes, dialog-titled, showing the
        keep file -- and only those are materialised, by
        handle.  The old shape called pywinauto
        ``Desktop.windows()`` on every pass, enumerating and
        wrapping every top-level UIA element on the desktop
        with no deadline at all: one enumeration could eat
        the whole recovery budget before a single window was
        scanned, and the retry loop paid it again (smoke T10:
        "0 windows truncated, 0 scanned" after 76s, no stale
        modal actually showing).

        ``targeted`` materialises at most 6 likely hosts.
        ``stats`` (when given) records host_candidates /
        materialised / materialise_failed / enumeration /
        deadline_exceeded so callers can distinguish "no host
        window exists, so no dialog" (conclusive) from "a
        host exists but could not be scanned" (inconclusive).
        Full UIA enumeration remains only as a bounded
        fallback when the OS list is unavailable or handle
        materialisation is incompatible -- never as the
        routine path, and never after the deadline."""
        import time as _time

        def note(**kw):
            if stats is not None:
                stats.update(kw)

        infos = self._windows()
        ranked = []
        for info in infos:
            tier = self._info_tier(info, keep_name)
            if tier >= 9:
                continue
            process, title, foreground, _hwnd = \
                self._info_identity(info)
            exact = bool(keep_name
                         and keep_name in title.lower())
            ranked.append(((tier, 0 if exact else 1,
                            0 if foreground else 1,
                            0 if process in
                            self._EDITOR_PROCESSES else 1),
                           info))
        ranked.sort(key=lambda item: item[0])
        hosts = [info for key, info in ranked if key[0] <= 1]
        if targeted:
            selected = hosts[:min(max(1, cap), 6)]
        else:
            selected = [info for _key, info in
                        ranked[:max(1, cap)]]
        note(enumeration="os_list" if infos else "none",
             host_candidates=len(hosts),
             selected=len(selected),
             materialised=0, materialise_failed=0,
             deadline_exceeded=False,
             dialog_titled=sum(
                 1 for info in infos
                 if any(phrase in
                        self._info_identity(info)[1].lower()
                        for phrase in _DIALOG_KEYWORDS)))
        if not infos:
            return self._uia_windows_enumerated(
                cap, deadline, targeted, keep_name, stats)
        try:
            desktop = self._desktop()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_scan_error",
                          "_uia_windows", exc)
            note(materialise_failed=len(selected),
                 enumeration="uia_unavailable")
            return []
        if desktop is None or (
                not callable(getattr(desktop, "window", None))
                and not callable(
                    getattr(desktop, "windows", None))):
            # No UIA at all (injected fake / off-Windows):
            # distinct from a host that exists but could not
            # be scanned.  The caller judges from the OS list
            # (a dialog-titled window would still show there).
            note(materialise_failed=len(selected),
                 enumeration="uia_unavailable")
            return []
        windows, seen_ids, seen_handles = [], set(), set()
        failed = 0
        wrong_handle_hwnds = set()
        handle_incompatible = False
        for info in selected:
            self._check_cancelled()
            if deadline is not None and \
                    _time.monotonic() > deadline:
                note(deadline_exceeded=True)
                break
            _process, _title, _fg, hwnd = \
                self._info_identity(info)
            if not hwnd:
                failed += 1
                continue
            try:
                win = self._materialise(
                    desktop.window(handle=hwnd))
            except TaskCancelled:
                raise
            except (TypeError, AttributeError) as exc:
                _record_error(self, "last_scan_error",
                              "_uia_windows", exc)
                # Desktop object does not accept handle lookup
                # at all: enumeration is the only route.
                failed += 1
                handle_incompatible = True
                continue
            except Exception as exc:
                _record_error(self, "last_scan_error",
                              "_uia_windows", exc)
                # Window closed between OS list and lookup, or
                # a COM error on that host: enumerating the
                # whole desktop will not resurrect it and must
                # not be paid on a routine race.
                failed += 1
                continue
            if win is None:
                failed += 1
                continue
            handle = self._wrapper_handle(win)
            if handle and handle != hwnd:
                # A wrapper for a different window than the
                # host asked for proves nothing about the
                # host; never scan it in the host's place.
                failed += 1
                wrong_handle_hwnds.add(hwnd)
                continue
            if id(win) in seen_ids or \
                    (handle and handle in seen_handles):
                continue
            seen_ids.add(id(win))
            if handle:
                seen_handles.add(handle)
            self._tag_window(win, info)
            windows.append(win)
        note(materialised=len(windows),
             materialise_failed=failed)
        if wrong_handle_hwnds and \
                (deadline is None or
                 _time.monotonic() < deadline - 0.3):
            # Handle lookup returned another window: this
            # desktop object does not honour handles, so the
            # affected hosts are recovered by one bounded
            # enumeration filtered to exactly those hwnds.
            extra = self._uia_windows_enumerated(
                cap, deadline, targeted, keep_name, stats,
                host_hwnds=wrong_handle_hwnds)
            for win in extra:
                handle = self._wrapper_handle(win)
                if id(win) in seen_ids or \
                        (handle and handle in seen_handles):
                    continue
                seen_ids.add(id(win))
                if handle:
                    seen_handles.add(handle)
                windows.append(win)
            note(materialised=len(windows))
            return windows
        if windows or not selected:
            return windows
        if stats is not None and stats.get("deadline_exceeded"):
            # Deadline already gone: enumerating the whole
            # desktop now is exactly the unbounded retry that
            # stalled T10.  The caller decides the bounded
            # fallback (host retry / OCR) or reports
            # inconclusive promptly.
            return windows
        if deadline is not None and \
                _time.monotonic() > deadline - 0.2:
            note(deadline_exceeded=True)
            return windows
        if not handle_incompatible:
            return windows
        # Handle lookup is incompatible with this desktop
        # object while hosts exist: one bounded enumeration
        # fallback, filtered to the same hosts.
        return self._uia_windows_enumerated(
            cap, deadline, targeted, keep_name, stats,
            host_hwnds={self._info_identity(info)[3]
                        for info in selected})

    def _uia_windows_enumerated(self, cap, deadline, targeted,
                                keep_name, stats,
                                host_hwnds=None):
        """Bounded full-enumeration fallback for
        ``_uia_windows`` (OS list unavailable / handle lookup
        incompatible).  The enumeration call itself cannot be
        interrupted, so it runs at most once per scan and
        only with deadline headroom; tagging/filtering after
        it is deadline-checked per window."""
        import time as _time
        if stats is not None:
            stats["enumeration"] = "uia_enumeration"
        try:
            desktop = self._desktop()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_scan_error",
                          "_uia_windows_enumerated", exc)
            if stats is not None:
                stats["enumeration"] = "uia_unavailable"
                stats["materialise_failed"] = max(
                    1, int(stats.get(
                        "materialise_failed") or 0))
            return []
        windows_fn = getattr(desktop, "windows", None)
        if not callable(windows_fn):
            if stats is not None:
                stats["enumeration"] = "uia_unavailable"
            return []
        if deadline is not None and \
                _time.monotonic() > deadline:
            if stats is not None:
                stats["deadline_exceeded"] = True
            return []
        info_by_hwnd = {}
        for info in self._windows():
            _p, _t, _f, hwnd = self._info_identity(info)
            if hwnd:
                info_by_hwnd[hwnd] = info
        try:
            enumerated = list(windows_fn())
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_scan_error",
                          "_uia_windows_enumerated", exc)
            if stats is not None:
                # Empty here is enumeration failure, not
                # "no host window exists".
                stats["enumeration"] = "uia_unavailable"
                stats["materialise_failed"] = max(
                    1, int(stats.get(
                        "materialise_failed") or 0))
            return []
        kept = []
        for win in enumerated:
            if deadline is not None and \
                    _time.monotonic() > deadline:
                if stats is not None:
                    stats["deadline_exceeded"] = True
                break
            handle = self._wrapper_handle(win)
            if host_hwnds and handle and \
                    handle not in host_hwnds:
                continue
            info = info_by_hwnd.get(handle)
            process = self._info_identity(info)[0] \
                if info is not None else ""
            if process in self._DIALOG_SKIP_PROCESSES:
                continue
            self._tag_window(win, info)
            tier = self._window_tier(win, keep_name)
            if targeted and tier > 1:
                continue
            kept.append((tier, win))
        kept.sort(key=lambda item: item[0])
        limit = min(max(1, cap), 6) if targeted \
            else max(1, cap)
        out = [win for _tier, win in kept[:limit]]
        if stats is not None:
            stats["materialised"] = len(out)
            if not stats.get("host_candidates"):
                stats["host_candidates"] = len(
                    [1 for tier, _w in kept if tier <= 1])
        return out

    def _window_tier(self, win, keep_name: str = "") -> int:
        """0 = likely modal host (foreground / editor /
        dialog-titled / showing the keep file), 1 = identity
        unknown (cannot prove irrelevant, still targeted),
        2 = known other app (leftover-budget only)."""
        if getattr(win, "_jarvis_foreground", False):
            return 0
        process = str(getattr(win, "_jarvis_process", "")
                      or "").lower()
        if process in self._EDITOR_PROCESSES:
            return 0
        title = str(getattr(win, "_jarvis_title", "")
                    or "").lower()
        if not title:
            try:
                title = str(win.window_text() or "").lower()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_window_tier", exc)
                title = ""
        if keep_name and keep_name in title:
            return 0
        if any(phrase in title for phrase in _DIALOG_KEYWORDS):
            return 0
        # Document-titled window (identity unresolved behind a
        # frame host): "note.txt - Notepad", "Untitled - Editor".
        if any(word in title for word in (
                "notepad", "wordpad", "text editor", "untitled")):
            return 0
        import re as _re
        if _re.search(r"\.[a-z0-9]{1,8}(\s|-|$)", title):
            return 0
        if not getattr(win, "_jarvis_known", False):
            return 1
        return 2

    @staticmethod
    def _ctrl_name_role(ctrl):
        try:
            info = ctrl.element_info
            return (str(info.name or ""),
                    str(info.control_type or ""))
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_ctrl_name_role failed: %s",
                      _exc_note(exc))
            try:
                return str(ctrl.window_text() or ""), ""
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_ctrl_name_role failed: %s",
                          _exc_note(exc))
                return "", ""

    # Subtrees a dialog scan never descends into: document/edit
    # content, lists, trees and menus are app content, not modal
    # chrome.  Descending into them (the old descendants() walk)
    # made every scan pay for the whole editor/explorer tree and
    # let note content contaminate dialog classification.
    _SCAN_PRUNE_ROLES = frozenset({
        "document", "edit", "list", "listitem", "tree",
        "treeitem", "datagrid", "dataitem", "menubar", "menu",
        "menuitem", "table", "row", "cell", "header",
        "scrollbar", "slider", "progressbar", "image",
    })

    # Chrome subtrees a dialog scan never descends into: tabs
    # (each tab carries close/icon children; dozens of stale
    # tabs pushed the modal past the row cap), toolbars, title
    # and status bars.  The row itself is kept (tab names prove
    # content presence); only its children are skipped.
    _DIALOG_PRUNE_ROLES = frozenset({
        "tabitem", "tab item", "toolbar", "titlebar",
        "statusbar", "status bar", "ribbon", "appbar",
    })

    def _collect_controls(self, win, cap: int = 300, *,
                          prune_content: bool = True,
                          deadline=None, prune_roles=None,
                          priority_mode: str = "dialog"):
        rows, _truncated = self._collect_controls_ex(
            win, cap=cap, prune_content=prune_content,
            deadline=deadline, prune_roles=prune_roles,
            priority_mode=priority_mode)
        return rows

    def _collect_controls_ex(self, win, cap: int = 300, *,
                             prune_content: bool = True,
                             deadline=None, prune_roles=None,
                             priority_mode: str = "dialog"):
        """Bounded DFS of a window's controls.

        Returns ([{ctrl, name, role, depth}], truncated) in DFS
        order (a subtree is a contiguous segment).  Uses
        children() so the cap, pruning and deadline actually
        bound the UIA work -- descendants() materialises the
        whole tree before any slice can apply, and a deadline
        checked only between windows let one huge window eat
        the whole recovery budget.  Fakes without children()
        fall back to descendants().

        Children are visited dialog-first: an embedded modal is
        typically the LAST subtree in an editor's tree (popup
        layer after tab strip, toolbar and document), so plain
        document order spent the whole cap/deadline on app
        chrome and never reached it -- and the truncated scan
        was then read as "no modal", claiming Done over a
        showing cannot-find dialog.  Container subtrees (and
        dialog-named ones first of all) go before tabs,
        toolbars and document content at every level.

        ``truncated`` means dialog-relevant nodes were left
        unvisited (cap/deadline), so absence of a dialog in
        ``rows`` proves nothing.  Unvisited pruned chrome
        (tabs/toolbars/document) does not truncate: it cannot
        host the modal the scan is looking for."""
        rows = []
        extra_prune = prune_roles or frozenset()
        prune = set(extra_prune)
        if prune_content:
            prune |= self._SCAN_PRUNE_ROLES

        def priority(name, role):
            if priority_mode == "tabs":
                # Tab lookup must not starve behind the dialog
                # ordering: tabs first, their containers next.
                if role in ("tabitem", "tab item"):
                    return 0
                if role in ("window", "dialog", "pane",
                            "group", "custom", "tab"):
                    return 1
                return 4
            if priority_mode == "media":
                if role in ("edit", "combobox", "searchbox"):
                    return 0
                if role in ("listitem", "list item", "row",
                            "option", "treeitem", "tree item"):
                    return 1
                if role in ("button", "splitbutton",
                            "split button", "hyperlink", "link"):
                    return 2
                if role in ("text", "static", "heading",
                            "header"):
                    return 3
                return 4
            low = name.lower()
            if role in ("window", "dialog", "pane", "group",
                        "custom"):
                if "tab" in low or "toolbar" in low or \
                        "navigation" in low or "ribbon" in low:
                    return 4
                if any(phrase in low
                       for phrase in _DIALOG_KEYWORDS) or \
                        low in ("pop-up", "popup", "pop up",
                                "dialog", "modal",
                                "content dialog", "message",
                                "message box", "alert"):
                    return 0
                return 1
            if role in ("button", "splitbutton", "split button",
                        "text", "static", "hyperlink"):
                return 2
            if role in prune:
                return 4
            return 3

        def entry(ctrl, depth):
            name, role = self._ctrl_name_role(ctrl)
            role = role.lower()
            return (priority(name, role), ctrl, depth,
                    name, role)

        def relevant(stack):
            if priority_mode == "tabs":
                return any(role in ("tabitem", "tab item",
                                    "window", "pane", "group",
                                    "custom", "tab")
                           for _p, _c, _d, _n, role in stack)
            return any(role not in prune
                       for _p, _c, _d, _n, role in stack)

        children_fn = getattr(win, "children", None)
        if priority_mode == "media" and callable(children_fn):
            # Media surfaces (CEF music apps): the search box
            # and the quick-search overlay portal are shallow,
            # while the page behind them is a huge deep subtree
            # that document-order DFS spends the whole cap on
            # before ever reaching the portal -- the scan then
            # reads as "no search box / no exact result" while
            # both are on screen (overlay14 smoke).  Walk
            # shallow-first (depth, then role priority), keep
            # only roles a media routine can act on (plus named
            # containers for modal context), and bound total
            # node visits separately from the kept-row cap so
            # unnamed container chrome cannot starve edits,
            # rows and buttons out of the result.
            import heapq
            keep_roles = frozenset({
                "edit", "combobox", "searchbox", "listitem",
                "list item", "row", "option", "treeitem",
                "tree item", "button", "splitbutton",
                "split button", "hyperlink", "link", "text",
                "static", "heading", "header", "dialog",
                "window", "menuitem", "menu item", "tabitem",
                "tab item", "checkbox", "radiobutton"})
            leaf_roles = frozenset({
                "text", "static", "edit", "searchbox",
                "heading", "header"})
            visit_cap = max(2500, cap * 8)
            heap = []
            seq = 0
            try:
                for child in list(children_fn()):
                    prio, ctrl, depth, name, role = entry(child, 1)
                    heapq.heappush(
                        heap, (depth, prio, seq, ctrl, name, role))
                    seq += 1
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(self, "last_scan_error",
                              "_collect_controls_ex", exc)
                # Enumeration failed: absence in rows proves
                # nothing, so the scan is truncated/incomplete,
                # never conclusively clean.
                return rows, True
            visits = 0
            truncated = False
            while heap:
                if len(rows) >= cap or visits >= visit_cap:
                    truncated = True
                    break
                if deadline is not None and visits % 32 == 0 \
                        and self._clock() > deadline:
                    truncated = True
                    break
                if visits % 32 == 0:
                    self._check_cancelled()
                depth, _prio, _seq, ctrl, name, role = \
                    heapq.heappop(heap)
                visits += 1
                if role in prune:
                    continue
                if role in keep_roles or (
                        name and role in (
                            "pane", "group", "custom", "list",
                            "document")):
                    rows.append({"ctrl": ctrl, "name": name,
                                 "role": role, "depth": depth})
                if role in leaf_roles or depth >= 20:
                    continue
                child_fn = getattr(ctrl, "children", None)
                if not callable(child_fn):
                    continue
                try:
                    kids = list(child_fn())
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(self, "last_scan_error",
                                  "_collect_controls_ex", exc)
                    truncated = True
                    continue
                for child in kids:
                    prio, kctrl, kdepth, kname, krole = entry(
                        child, depth + 1)
                    heapq.heappush(
                        heap, (kdepth, prio, seq, kctrl,
                               kname, krole))
                    seq += 1
            return rows, truncated
        if not callable(children_fn):
            try:
                flat = list(win.descendants())
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_collect_controls_ex", exc)
                return rows, True
            entries = [entry(ctrl, 1) for ctrl in flat]
            entries.sort(key=lambda item: item[0])
            truncated = relevant(entries[cap:])
            for _p, ctrl, depth, name, role in entries[:cap]:
                rows.append({"ctrl": ctrl, "name": name,
                             "role": role, "depth": depth})
            return rows, truncated
        try:
            stack = [entry(child, 1)
                     for child in list(children_fn())]
        except TaskCancelled:
            raise
        except Exception as exc:
            _record_error(self, "last_scan_error",
                          "_collect_controls_ex", exc)
            return rows, True
        # Stack is LIFO: sort ascending, pop from the end would
        # invert it -- keep the stack sorted with the next node
        # last by pushing children in reverse priority order.
        stack.sort(key=lambda item: item[0], reverse=True)
        truncated = False
        while stack:
            if len(rows) >= cap:
                truncated = relevant(stack)
                break
            # Deadline checked every row (modal-cancel: prompt
            # expiry) against the injectable clock (spotify
            # promo: routine deadlines live in _clock domain,
            # which is monotonic in production); only unvisited
            # dialog-relevant nodes count as truncation.
            if deadline is not None and \
                    self._clock() > deadline:
                truncated = relevant(stack)
                break
            if len(rows) % 32 == 0:
                self._check_cancelled()
            _prio, ctrl, depth, name, role = stack.pop()
            rows.append({"ctrl": ctrl, "name": name,
                         "role": role, "depth": depth})
            if role in prune or depth >= 16:
                continue
            child_fn = getattr(ctrl, "children", None)
            if not callable(child_fn):
                continue
            try:
                kids = [entry(child, depth + 1)
                        for child in list(child_fn())]
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(self, "last_scan_error",
                              "_collect_controls_ex", exc)
                # Unvisited subtree of a non-pruned node:
                # absence below it proves nothing.
                truncated = True
                continue
            kids.sort(key=lambda item: item[0], reverse=True)
            stack.extend(kids)
        return rows, truncated

    def _window_controls(self, win, cap: int = 400):
        return [row["ctrl"] for row in
                self._collect_controls(
                    win, cap=cap, prune_content=False)]

    @staticmethod
    def _candidate_from_rows(root, root_name, rows, top_win):
        """Dialog candidate from a subtree's rows, or None.
        Texts are dialog text only (Text-role or phrase-bearing,
        generic container labels dropped); editor content, tab
        names and toolbar labels never enter the snapshot."""
        from friday.human.dialogs import GENERIC_DIALOG_LABELS
        texts, buttons = [], {}
        for row in rows:
            name = row["name"].strip()
            if not name:
                continue
            if row["role"] in ("button", "splitbutton",
                               "split button", "togglebutton",
                               "hyperlink") and \
                    _norm_button(name) in _DIALOG_BUTTONS | {
                        "save", "don't save", "do not save"}:
                buttons.setdefault(_norm_button(name),
                                   row["ctrl"])
                continue
            if row["role"] == "button":
                buttons.setdefault(_norm_button(name),
                                   row["ctrl"])
                continue
            if name.lower() in GENERIC_DIALOG_LABELS:
                continue
            if row["role"] in ("document", "edit", "tabitem",
                               "tab item", "menuitem", "listitem",
                               "treeitem", "toolbar", "titlebar",
                               "statusbar"):
                continue
            low = name.lower()
            # Dialog text may be split across elements and
            # hosted in Custom/Group rows: keep Text rows,
            # phrase-bearing rows, and rows naming a file/path
            # (the missing file's identity lives there).
            if row["role"] in ("text", "static", "") or any(
                    phrase in low
                    for phrase in _DIALOG_KEYWORDS) or \
                    stale_dialog_missing_path("", [name]):
                if name not in texts:
                    texts.append(name)
        if not buttons:
            return None
        title = root_name.strip()
        if title.lower() in GENERIC_DIALOG_LABELS:
            title = ""
        return {"win": root, "top_win": top_win, "title": title,
                "texts": texts, "buttons": buttons,
                "control_count": len(rows)}

    def _dialog_candidates(self, deadline=None, top_win=None,
                           targeted: bool = False,
                           keep_name: str = "",
                           stop_early: bool = True,
                           stats=None, deep: bool = False,
                           top_wins=None):
        """Dialog-shaped subtrees, bounded.

        A modal may be a top-level window, an embedded
        Window/Dialog, or a generic container (Pane/Group named
        e.g. "Pop-up") inside an editor window -- all three are
        found from one pruned DFS per window, with no extra UIA
        walks per subtree.  A whole app window (document/tabs
        present) is never itself a candidate; when a dialog
        phrase sits flat in such a window with no container, a
        phrase-cluster candidate (phrase texts + dialog-named
        buttons) is synthesised.  Each candidate:
        {win, top_win, title, texts, buttons, control_count}.

        ``targeted`` scans only likely modal hosts (foreground,
        editor processes, dialog-titled, showing the keep file).
        The full scan remains for leftover-budget rounds, with
        a per-window deadline slice so one huge window cannot
        eat the whole budget.

        ``stats``, when given, is filled with scan completeness:
        {complete, scanned, skipped, truncated,
        host_candidates, materialised, enumeration, reason}.
        ``complete`` is False when the deadline/cap left
        dialog-relevant nodes or selected windows unvisited --
        callers must not read an incomplete scan's silence as
        "no modal" (that is how Done was claimed over a
        showing dialog).  A targeted scan that found no host
        window at all in the OS list is complete with
        scanned=0: no host, no dialog -- a different fact
        from a host that exists but could not be scanned,
        which is incomplete with scanned=0 and a reason.
        ``deep`` raises caps/slices for a conclusive re-scan
        of likely hosts after an incomplete targeted pass.
        ``top_wins`` scans exactly the caller's host windows
        (the editor showing the keep file, a dialog-titled
        window) and nothing else."""
        import time as _time
        candidates = []
        if stats is not None:
            stats.update({"complete": True, "scanned": 0,
                          "skipped": 0, "truncated": 0,
                          "host_candidates": 0,
                          "materialised": 0,
                          "enumeration": "",
                          "reason": ""})
        hosts = list(top_wins or [])
        if top_win is not None and top_win not in hosts:
            hosts.insert(0, top_win)
        if hosts:
            windows = hosts
            if stats is not None:
                stats["host_candidates"] = len(hosts)
                stats["materialised"] = len(hosts)
                stats["enumeration"] = "caller_host"
        else:
            enum_stats = {}
            windows = self._uia_windows(
                cap=16, deadline=deadline, targeted=targeted,
                keep_name=keep_name, stats=enum_stats)
            windows.sort(key=lambda w: self._window_tier(
                w, keep_name))
            if stats is not None:
                for key in ("host_candidates", "materialised",
                            "enumeration"):
                    stats[key] = enum_stats.get(key, stats[key])
                stats["selected"] = enum_stats.get("selected", 0)
                if targeted and windows and \
                        len(windows) < stats["selected"]:
                    stats["complete"] = False
                    stats["reason"] = (
                        "some host window(s) could not be "
                        "materialised for scanning")
                stats["skipped"] = max(
                    0, enum_stats.get("host_candidates", 0)
                    - len(windows)) if targeted else 0
                if targeted and not windows:
                    if enum_stats.get("host_candidates", 0) == 0 \
                            and enum_stats.get(
                                "enumeration") == "os_list":
                        stats["complete"] = True
                        stats["reason"] = (
                            "no dialog host window present")
                    elif enum_stats.get("enumeration") == \
                            "uia_unavailable" and not \
                            enum_stats.get("dialog_titled", 0):
                        stats["complete"] = True
                        stats["reason"] = (
                            "UIA unavailable and no "
                            "dialog-titled window in OS list")
                    else:
                        stats["complete"] = False
                        stats["reason"] = (
                            "host window(s) present but none "
                            "could be materialised for scanning"
                            + (" (deadline exceeded)"
                               if enum_stats.get(
                                   "deadline_exceeded")
                               else ""))
                elif enum_stats.get("deadline_exceeded") \
                        and targeted and \
                        len(windows) < enum_stats.get(
                            "selected", 0):
                    stats["complete"] = False
                    stats["reason"] = (
                        "deadline exceeded while materialising "
                        "host windows")
        for win in windows:
            self._check_cancelled()
            if deadline is not None and \
                    _time.monotonic() > deadline:
                if stats is not None:
                    stats["complete"] = False
                    stats["reason"] = (
                        "deadline exceeded before scanning "
                        "every host window")
                break
            tier = 0 if hosts else \
                self._window_tier(win, keep_name)
            window_deadline = deadline
            if deadline is not None and not hosts:
                slice_s = (3.5 if deep else 2.0) if tier == 0 \
                    else (1.5 if deep else 0.8)
                window_deadline = min(
                    deadline, _time.monotonic() + slice_s)
            cap = (1200 if deep else 600) if tier == 0 \
                else (600 if deep else 200)
            rows, truncated = self._collect_controls_ex(
                win, cap=cap, deadline=window_deadline,
                prune_roles=self._DIALOG_PRUNE_ROLES)
            if stats is not None:
                stats["scanned"] += 1
                if truncated:
                    stats["truncated"] += 1
                    stats["complete"] = False
            if not rows:
                continue
            win_title = ""
            try:
                win_title = str(win.window_text() or "")
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_dialog_candidates", exc)
                win_title = ""
            has_content = any(
                row["role"] in ("document", "edit", "tabitem",
                                "tab item")
                for row in rows)
            found_here = []
            # Container subtrees (smallest first via dedupe).
            for index, row in enumerate(rows):
                if row["role"] not in ("window", "dialog",
                                       "pane", "group",
                                       "custom"):
                    continue
                depth = row["depth"]
                end = index + 1
                while end < len(rows) and \
                        rows[end]["depth"] > depth:
                    end += 1
                subtree = rows[index + 1:end]
                if not (1 <= len(subtree) <= 200):
                    continue
                cand = self._candidate_from_rows(
                    row["ctrl"], row["name"], subtree, win)
                if cand is not None:
                    found_here.append(cand)
            # Whole window only when it is itself dialog-like.
            if not has_content and len(rows) <= 120:
                cand = self._candidate_from_rows(
                    win, win_title, rows, win)
                if cand is not None:
                    found_here.append(cand)
            # Phrase cluster: dialog text flat in a content
            # window, no container covered it.
            phrase_texts = [
                row["name"].strip() for row in rows
                if row["name"].strip()
                and row["role"] not in ("button", "document",
                                        "edit", "tabitem",
                                        "tab item", "toolbar",
                                        "titlebar", "statusbar")
                and any(phrase in row["name"].lower()
                        for phrase in _DIALOG_KEYWORDS)]
            if phrase_texts:
                # Split dialog text: the file identity may be
                # its own row next to the phrase row.
                for row in rows:
                    name = row["name"].strip()
                    if name and name not in phrase_texts and \
                            row["role"] not in (
                                "button", "document", "edit",
                                "tabitem", "tab item") and \
                            stale_dialog_missing_path(
                                "", [name]):
                        phrase_texts.append(name)
            covered = any(
                any(text in cand["texts"]
                    for text in phrase_texts)
                for cand in found_here)
            if phrase_texts and not covered:
                from friday.human.dialogs import (
                    is_purchase_cta, safe_dismiss_button)
                buttons = {}
                for row in rows:
                    if row["role"] in (
                            "button", "splitbutton",
                            "split button") and (
                            _norm_button(row["name"]) in
                            _DIALOG_BUTTONS
                            or safe_dismiss_button([row["name"]])
                            or is_purchase_cta(row["name"])):
                        buttons.setdefault(
                            _norm_button(row["name"]),
                            row["ctrl"])
                if buttons:
                    found_here.append({
                        "win": win, "top_win": win, "title": "",
                        "texts": phrase_texts,
                        "buttons": buttons,
                        "control_count": len(phrase_texts)
                        + len(buttons)})
            # Keep only dialog-like candidates: phrase-bearing,
            # or a small container whose buttons are dialog
            # buttons.  App toolbars never qualify.
            for cand in found_here:
                hay = " ".join([cand["title"]]
                               + cand["texts"]).lower()
                phrase = any(word in hay
                             for word in _DIALOG_KEYWORDS)
                dialog_buttons = bool(cand["buttons"]) and \
                    set(cand["buttons"]) <= _DIALOG_BUTTONS
                if phrase or (dialog_buttons
                              and cand["control_count"] <= 25):
                    candidates.append(cand)
            if targeted and stop_early and candidates:
                # Remaining likely hosts were not checked: a
                # second modal there is still possible.
                if stats is not None and \
                        stats["scanned"] < len(windows):
                    stats["complete"] = False
                break
        # Dedupe same modal seen at several container levels:
        # same button controls + same texts, smallest wins.
        candidates.sort(key=lambda c: c["control_count"])
        out, seen = [], set()
        for cand in candidates:
            key = (tuple(sorted(id(ctrl) for ctrl in
                                cand["buttons"].values())),
                   tuple(cand["texts"]))
            if key in seen:
                continue
            seen.add(key)
            out.append(cand)
        return out

    def _stale_dialog_candidates(self, keep_path: str = ""):
        """Stale cannot-find candidates with their safe dismiss
        button and missing path.  A dialog about ``keep_path``
        itself is only included when that file exists on disk
        (then the dialog is about an old location); a genuinely
        missing target's error is never swallowed."""
        from pathlib import Path as _Path
        keep_name = ""
        keep_exists = False
        if keep_path:
            keep = _Path(str(keep_path).replace("\\", "/"))
            keep_name = keep.name.lower()
            try:
                keep_exists = _Path(keep_path).expanduser().is_file()
            except OSError as exc:
                _record_error(self, "last_scan_error",
                              "_stale_dialog_candidates", exc)
                keep_exists = False
        out = []
        for cand in self._dialog_candidates():
            # A whole editor window is not a dialog: its toolbar
            # buttons (Save/Close tab/...) must never be treated
            # as a modal's buttons.  Embedded modals appear as
            # their own Window/Dialog candidate above; a real
            # top-level modal has few controls.
            if cand["control_count"] > 60:
                continue
            button_name = stale_dialog_dismiss_button(
                cand["title"], cand["texts"],
                list(cand["buttons"]))
            if button_name is None:
                continue
            hay = " ".join([cand["title"]] + cand["texts"]).lower()
            if keep_name and keep_name in hay and not keep_exists:
                continue
            cand = dict(cand)
            cand["dismiss_button"] = button_name
            cand["missing_path"] = stale_dialog_missing_path(
                cand["title"], cand["texts"])
            cand["key"] = (cand["title"],
                           cand["missing_path"].lower(),
                           button_name)
            # Same modal seen as both a small top-level window
            # and an embedded dialog subtree: one candidate,
            # one click (double-clicking No/OK is a loop risk).
            button_ctrl = cand["buttons"].get(button_name)
            dedupe = (cand["missing_path"].lower(), button_name,
                      id(button_ctrl))
            if any(existing.get("_dedupe") == dedupe
                   for existing in out):
                continue
            cand["_dedupe"] = dedupe
            out.append(cand)
        return out

    # -- general dialog recovery ------------------------------------
    def _load_jarvis_registry(self) -> None:
        if getattr(self, "_jarvis_registry_loaded", True):
            return
        self._jarvis_registry_loaded = True
        path = getattr(self, "_jarvis_registry_path", None)
        if not path:
            return
        try:
            import json as _json
            from pathlib import Path as _Path
            data = _json.loads(
                _Path(path).expanduser().read_text(
                    encoding="utf-8"))
            for entry in data.get("files", []):
                key = str(entry.get("path", "")).replace(
                    "\\", "/").lower()
                if key and key not in self._jarvis_files:
                    self._jarvis_files[key] = {
                        "path": entry.get("path", ""),
                        "content": None,
                        "sha256": entry.get("sha256", ""),
                    }
        except Exception as exc:
            # Corrupt/absent registry: session-only proof
            # (fail-closed: no ownership is invented), but
            # the reason is kept, not erased.
            self.last_registry_error = (
                "registry load failed: " + _exc_note(exc))

    def _ledger(self):
        ledger = getattr(self, "_cleanup_ledger", None)
        if ledger is None:
            from friday.human.desktop_awareness import (
                CleanupLedger)
            ledger = CleanupLedger(
                getattr(self, "_cleanup_ledger_path", None))
            ledger.load()
            self._cleanup_ledger = ledger
            # Ledger file entries are ownership proof too:
            # merge into the session registry (path+hash only).
            registry = getattr(self, "_jarvis_files", None)
            if registry is not None:
                for entry in ledger.entries:
                    if entry.get("kind") == "file" and \
                            entry.get("state") in (
                                "open", "tombstone"):
                        key = str(entry.get(
                            "path", "")).replace(
                                "\\", "/").lower()
                        if key and key not in registry:
                            registry[key] = {
                                "path": entry.get("path", ""),
                                "content": None,
                                "sha256": entry.get(
                                    "sha256", "")}
        return ledger

    def _save_jarvis_registry(self) -> None:
        path = getattr(self, "_jarvis_registry_path", None)
        if not path:
            return
        try:
            import json as _json
            from pathlib import Path as _Path
            target = _Path(path).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            entries = [{
                "path": record["path"],
                "sha256": record.get("sha256", ""),
            } for record in self._jarvis_files.values()]
            from friday.atomic_io import write_text_atomic
            write_text_atomic(target, _json.dumps(
                {"files": entries}))
            self.last_registry_error = ""
        except Exception as exc:
            # Ownership proof did not persist: a later
            # session cannot clean/recreate this file.
            # Fail-closed, but named.
            self.last_registry_error = (
                "registry save failed: " + _exc_note(exc))

    def _record_jarvis_file(self, path: str, content: str) -> None:
        """Remember a file JARVIS itself wrote, so a later
        missing-file modal for it can be recovered (recreated
        exactly this session; stale tab cleaned up in any
        session via the persisted path+hash registry) -- and
        only such files are ever recreated or cleaned up.
        User files and Untitled tabs are never touched.  The
        stored hash is line-ending-normalised, so an editor
        re-save with CRLF/CR endings still proves unmodified."""
        from friday.human.desktop_awareness import (
            content_sha256)
        self._load_jarvis_registry()
        registry = getattr(self, "_jarvis_files", None)
        if registry is None:
            registry = self._jarvis_files = {}
        key = str(path).replace("\\", "/").lower()
        registry[key] = {
            "path": str(path),
            "content": str(content)[:200_000],
            "sha256": content_sha256(str(content)),
        }
        while len(registry) > 50:
            registry.pop(next(iter(registry)))
        self._save_jarvis_registry()
        try:
            self._ledger().record_file(
                str(path), sha256=registry[key]["sha256"])
        except Exception as exc:
            self.last_registry_error = (
                "ledger record failed: " + _exc_note(exc))

    def _jarvis_file(self, path: str):
        self._load_jarvis_registry()
        registry = getattr(self, "_jarvis_files", {}) or {}
        key = str(path or "").replace("\\", "/").lower()
        record = registry.get(key)
        if record is not None:
            return record
        # Dialogs sometimes name only the bare file: a unique
        # registry basename match still proves provenance.
        name = key.rsplit("/", 1)[-1]
        if name and "/" not in key:
            matches = [rec for rec in registry.values()
                       if str(rec.get("path", "")).replace(
                           "\\", "/").lower()
                       .rsplit("/", 1)[-1] == name]
            if len(matches) == 1:
                return matches[0]
        return None

    def _dialog_snapshots(self, deadline=None, top_win=None,
                          targeted: bool = False,
                          keep_name: str = "", stats=None,
                          deep: bool = False,
                          stop_early: bool = True,
                          top_wins=None):
        """(candidate, snapshot) pairs for dialog-shaped UIA
        subtrees, deduped by button control identity."""
        from friday.human.dialogs import DialogSnapshot
        out = []
        seen_button_ids = set()
        candidates = sorted(
            self._dialog_candidates(
                deadline=deadline, top_win=top_win,
                targeted=targeted, keep_name=keep_name,
                stats=stats, deep=deep, stop_early=stop_early,
                top_wins=top_wins),
            key=lambda c: c["control_count"])
        for cand in candidates:
            button_ids = {id(ctrl)
                          for ctrl in cand["buttons"].values()}
            if button_ids & seen_button_ids:
                continue
            host_title = ""
            try:
                host_title = str(
                    cand["top_win"].window_text() or "")
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_dialog_snapshots", exc)
                host_title = ""
            snapshot = DialogSnapshot(
                title=cand["title"], texts=list(cand["texts"]),
                buttons=list(cand["buttons"]), app=host_title,
                source="uia")
            seen_button_ids |= button_ids
            out.append((cand, snapshot))
        return out

    def _dialog_still_present(self, cand, decision, snapshot,
                              goal, purpose,
                              deadline=None) -> bool:
        """Targeted verify: rescan only the window that hosted
        the dialog, never the whole desktop again.  An
        incomplete verify scan proves nothing either way, so it
        reports still-present: reading truncation as "gone"
        verified dismissals that never happened and left the
        modal showing over a Done claim."""
        import time as _time
        from friday.human.dialogs import classify_dialog
        top = cand.get("top_win") if cand else None
        if deadline is None:
            deadline = _time.monotonic() + 1.5
        if top is not None and cand.get("win") is top:
            # A top-level modal that closed is gone even though
            # its stale UIA wrapper still enumerates controls.
            # The cheap OS window list is conclusive here (it
            # is not capped): the modal's hwnd absent from it
            # means the window is gone.  No UIA enumeration.
            handle = self._wrapper_handle(top)
            infos = self._windows()
            if handle and infos and not any(
                    self._info_identity(info)[3] == handle
                    for info in infos):
                return False
        stats = {}
        pairs = self._dialog_snapshots(
            top_win=top, deadline=deadline, stats=stats,
            deep=True, stop_early=False) \
            if top is not None else self._dialog_snapshots(
                deadline=deadline, targeted=True, stats=stats,
                deep=True, stop_early=False)
        for _c, snap in pairs:
            other = classify_dialog(snap, goal=goal,
                                    purpose=purpose)
            if other.kind != decision.kind:
                continue
            if decision.missing_path:
                body = snap.body.lower()
                missing = decision.missing_path.lower()
                base = missing.replace("\\", "/") \
                    .rsplit("/", 1)[-1]
                if missing in body or (base and base in body):
                    return True
            elif snap.body == snapshot.body or \
                    (snap.title and
                     snap.title == snapshot.title):
                return True
        return not stats.get("complete", True)

    def _activate_dialog_button(self, cand, decision, snapshot,
                                goal, purpose, deadline=None):
        """Activate the chosen button, verifying after each
        method.  The host window is brought foreground first
        (a coordinate click / key into a background modal is
        eaten, and invoke alone silently no-ops on some
        hosted dialogs).  Methods: invoke, real click,
        coordinate click at the button centre, select,
        focus+Space (verified focus only), Escape for
        ok/close/cancel dialogs, Enter only when the safe
        button is the sole committing choice (never when
        Yes/Create/Save alternatives exist -- Enter would
        take the default, which may be the unsafe one).
        Returns (gone, methods_tried); a method that returns
        without dismissing is not success."""
        import time as _time
        button = cand["buttons"].get(decision.button) \
            if cand else None
        if button is None:
            return False, []
        from friday.human.vision_loop import Expectation
        self._vision_begin()
        _bounds = self._ctrl_bounds(button)
        # Foreground the modal host before any pointer/key
        # method; invoke does not need it, the rest do.
        host = cand.get("top_win") or cand.get("win")
        host_hwnd = self._wrapper_handle(host) if host else 0
        host_foreground = False
        if host_hwnd:
            host_foreground = self._bring_hwnd_foreground(
                host_hwnd, attempts=3) == "foreground"
        if host is not None:
            self._focus_window(host)
        _decision = self._vision_gate_before(
            Expectation(
                action="dismiss", label=decision.button,
                kind="button", consequential=True,
                window_rect=self._window_rect_tuple(host)
                if host is not None else
                self._window_rect_tuple(),
                target_bounds=_bounds,
                after="the dialog is dismissed",
                # Proof: dialog-gone structured scan after
                # every activation method below.
                after_proof=True),
            [type(self._vision_candidate(ctrl, kind="button"))(
                label=name, kind="button", role="button",
                bounds=self._ctrl_bounds(ctrl))
             for name, ctrl in
             (cand.get("buttons") or {}).items()],
            foreground=True if host_foreground else None,
            occluded=None)
        if _decision is not None and not _decision.ok:
            return False, []
        button_names = {_norm_button(name) for name in
                        (cand.get("buttons") or {})}
        safe = _norm_button(decision.button)
        escape_safe = safe in ("ok", "okay", "close", "cancel",
                               "no", "don't create",
                               "do not create")
        enter_safe = safe in ("ok", "okay", "close") and not (
            button_names & {"yes", "create", "save",
                            "don't save", "discard", "delete"})
        tried = []
        for method in ("invoke", "click_input",
                       "coordinate_click", "select",
                       "focus_space", "escape", "enter"):
            self._check_cancelled()
            if deadline is not None and tried and \
                    _time.monotonic() > deadline:
                break
            if method == "escape" and not escape_safe:
                continue
            if method == "enter" and not enter_safe:
                continue
            if method in ("escape", "enter", "focus_space",
                          "coordinate_click") and host_hwnd:
                # Keys/pointer need the host foreground; retry
                # the bring, and skip the method rather than
                # sending it into another app.
                if self._bring_hwnd_foreground(
                        host_hwnd, attempts=2) == "background":
                    continue
            try:
                if method == "focus_space":
                    focus = getattr(button, "set_focus", None)
                    if not callable(focus):
                        continue
                    focus()
                    has_focus = getattr(
                        button, "has_focus", None)
                    if not callable(has_focus) or \
                            not has_focus():
                        continue
                    self.press_key("space")
                elif method == "escape":
                    self.press_key("Escape")
                elif method == "enter":
                    self.press_key("Enter")
                elif method == "coordinate_click":
                    rect = self._element_rect(button)
                    if rect is None:
                        continue
                    point = (int((rect[0] + rect[2]) / 2),
                             int((rect[1] + rect[3]) / 2))
                    with self._pointer_guard() as guard:
                        if hasattr(guard, "expect"):
                            guard.expect(point)
                        self._pointer_click_at(*point)
                        if hasattr(guard, "note_landing"):
                            self._note_pointer_landing(guard.note_landing() or point)
                elif method == "click_input":
                    if not self._click_control(button):
                        continue
                else:
                    fn = getattr(button, method, None)
                    if not callable(fn):
                        continue
                    fn()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_activate_dialog_button", exc)
                continue
            tried.append(method)
            self._sleep(0.15)
            verify_deadline = _time.monotonic() + 1.8
            if deadline is not None:
                verify_deadline = min(verify_deadline, deadline)
            if not self._dialog_still_present(
                    cand, decision, snapshot, goal, purpose,
                    deadline=verify_deadline):
                self._vision_gate_after(
                    Expectation(
                        action="dismiss", label=decision.button,
                        kind="button", consequential=True,
                        after="the dialog is dismissed"),
                    structured_ok=True,
                    structured_reason="dialog verified gone in "
                    "structured scan")
                return True, tried
        # Structured scan still sees the dialog after every
        # method.  Pixels get one say (stale UIA tree): OCR
        # counts as a reader, not only the vision model.
        _loop = getattr(self, "_vision_loop", None)
        if _loop is not None and _loop.reader_available:
            _after = self._vision_gate_after(
                Expectation(
                    action="dismiss", label=decision.button,
                    kind="button", consequential=True,
                    window_rect=self._window_rect_tuple(host)
                    if host is not None else
                    self._window_rect_tuple(),
                    target_bounds=_bounds,
                    after="the dialog is dismissed"),
                structured_ok=None,
                structured_reason="structured scan still sees "
                "the dialog after activation")
            if _after is not None and _after.ok:
                return True, tried
        return False, tried

    def recover_dialogs(self, *, goal: str = "",
                        purpose: str = "", keep_path: str = "",
                        allow_screenshot: bool = False,
                        allow_retry: bool = False,
                        budget_s: float = 8.0,
                        targeted_only: bool = False,
                        deep: bool = False,
                        top_win=None, top_wins=None) -> dict:
        """Classify modal dialogs blocking the task and recover
        the safe ones, verifying each is gone; consequential /
        security / ambiguous dialogs return a human-lane record
        and are never clicked.  Bounded: targeted scan of likely
        modal hosts first (foreground/editor), full scan only
        with leftover budget when targeted found nothing,
        targeted verify, a wall-clock budget after which it
        reports instead of stalling.  Missing-file recovery:
        the target file itself is recreated exactly when
        JARVIS created it this session; another proven
        JARVIS-created file's stale tab is cleaned up; user
        and Untitled tabs are preserved."""
        import time as _time
        from pathlib import Path as _Path

        from friday.human.dialogs import (
            classify_dialog, dialog_from_ocr_elements)
        deadline = _time.monotonic() + max(0.5, float(budget_s))
        recovered, human = [], []
        counts = getattr(self, "_dialog_recovery_counts", None)
        if counts is None:
            counts = self._dialog_recovery_counts = {}
        keep_name = _Path(str(keep_path).replace(
            "\\", "/")).name.lower() if keep_path else ""
        keep_exists = False
        if keep_path:
            try:
                keep_exists = _Path(keep_path).expanduser().is_file()
            except OSError as exc:
                _record_error(self, "last_scan_error",
                              "recover_dialogs", exc)
                keep_exists = False

        scan_targeted = True
        recovered_button_ids = set()
        scan_stats = {"complete": True, "scanned": 0,
                      "skipped": 0, "truncated": 0,
                      "host_candidates": 0, "materialised": 0,
                      "enumeration": "", "reason": "",
                      "ocr_checked": False}
        ocr_tried = False
        for _round in range(3):
            self._check_cancelled()
            if _time.monotonic() > deadline:
                scan_stats["complete"] = False
                break
            # Never stop at the first window with a candidate:
            # an unknown/human dialog in another app used to end
            # the scan before the editor host carrying the stale
            # modal was ever looked at.  Per-window slices plus
            # the overall budget bound the full targeted pass.
            # top_win: caller knows the host window (the app
            # it is driving); scan only it.  That reaches apps
            # on the general skip list -- too big to scan
            # speculatively, but a targeted scan of the one
            # window blocking this task is the point.
            if top_wins:
                # A dismissed top-level modal's stale wrapper
                # still enumerates its controls; rescanning it
                # "recovers" the same dialog every round.
                # Hosts absent from the OS window list are
                # gone -- drop them before rescanning.
                infos = self._windows()
                if infos:
                    live = {int(getattr(i, "hwnd", 0) or 0)
                            for i in infos}
                    top_wins = [
                        w for w in top_wins
                        if not self._wrapper_handle(w)
                        or self._wrapper_handle(w) in live]
                    if not top_wins:
                        break
            pairs = self._dialog_snapshots(
                deadline=deadline, targeted=scan_targeted,
                keep_name=keep_name, stats=scan_stats,
                deep=deep, stop_early=False, top_win=top_win,
                top_wins=top_wins)
            if not pairs and scan_targeted and not recovered \
                    and not targeted_only and top_win is None \
                    and not top_wins \
                    and scan_stats.get("complete", True) \
                    and _time.monotonic() < deadline:
                # Nothing in the likely hosts, conclusively:
                # one broader pass with the leftover budget,
                # then stop.  An *inconclusive* targeted scan
                # (host present, 0 scanned) must not widen
                # into a full-desktop scan -- that widening,
                # repeated, was the multi-10s stall.  It gets
                # the bounded OCR fallback below instead.
                scan_targeted = False
                continue
            inconclusive_zero = (
                not pairs
                and not scan_stats.get("complete", True)
                and scan_stats.get("scanned", 0) == 0
                and scan_stats.get("host_candidates", 0) > 0)
            if not pairs and not ocr_tried \
                    and (allow_screenshot or inconclusive_zero) \
                    and self._ocr_fallback is not None \
                    and _time.monotonic() < deadline:
                ocr_tried = True
                pairs, ocr_checked = self._ocr_dialog_pair(
                    dialog_from_ocr_elements)
                if ocr_checked:
                    scan_stats["ocr_checked"] = True
                    if not pairs:
                        # OCR read the screen and found no
                        # dialog-shaped text: that distinguishes
                        # "no dialog" from the UIA scan's
                        # inconclusive silence.
                        scan_stats["complete"] = True
                        scan_stats["reason"] = (
                            "no dialog found by OCR fallback "
                            "after inconclusive UIA scan")
            if not pairs:
                break
            progressed = False
            for cand, snapshot in pairs:
                self._check_cancelled()
                if _time.monotonic() > deadline:
                    scan_stats["complete"] = False
                    break
                decision = classify_dialog(
                    snapshot, goal=goal, purpose=purpose,
                    allow_retry=allow_retry)
                # A genuinely missing target's own error is
                # surfaced, never swallowed as "stale".
                if decision.kind == "missing_file" and keep_name \
                        and keep_name in snapshot.body.lower() \
                        and not keep_exists \
                        and not self._jarvis_file(keep_path):
                    record = decision.to_dict()
                    record.update(snapshot.to_dict())
                    record["action"] = "human"
                    record["reason"] = (
                        "the requested file itself is missing; "
                        "not dismissing its error as stale")
                    if record not in human:
                        human.append(record)
                    continue
                if decision.action == "human":
                    record = decision.to_dict()
                    record.update(snapshot.to_dict())
                    if record not in human:
                        human.append(record)
                    continue
                if not decision.is_safe_click:
                    continue
                key = (decision.kind,
                       decision.missing_path.lower()
                       or snapshot.body.lower()[:120],
                       decision.button)
                # Anti-loop, except missing-file: a stale
                # cannot-find modal resurfacing on a later
                # command (its tab still there) is not a loop,
                # and refusing to dismiss it again left it
                # showing over the next file task.  Per-call
                # rounds + verified-gone bound that path; other
                # dialogs returning repeatedly go human.
                now = _time.monotonic()
                stamps = [t for t in counts.get(key, [])
                          if now - t < 120.0]
                counts[key] = stamps
                if len(stamps) >= 3 and \
                        decision.kind != "missing_file":
                    record = decision.to_dict()
                    record.update(snapshot.to_dict())
                    record["action"] = "human"
                    record["reason"] = (
                        "same dialog returned after recovery; "
                        "stopping instead of looping")
                    if record not in human:
                        human.append(record)
                    continue
                button_ctrl = (cand.get("buttons") or {}).get(
                    decision.button) if cand else None
                if button_ctrl is not None and \
                        id(button_ctrl) in recovered_button_ids:
                    continue
                if cand is not None:
                    gone, tried = self._activate_dialog_button(
                        cand, decision, snapshot, goal, purpose,
                        deadline=deadline)
                else:
                    clicked = self._click_ocr_button(
                        snapshot, decision.button)
                    tried = ["ocr_click"] if clicked else []
                    gone = bool(clicked) and not \
                        self._dialog_still_present(
                            None, decision, snapshot, goal,
                            purpose, deadline=deadline)
                if not gone:
                    record = decision.to_dict()
                    record.update(snapshot.to_dict())
                    record["action"] = "human"
                    record["reason"] = (
                        f"dialog did not dismiss via "
                        f"{', '.join(tried) or 'no method'} "
                        f"on '{decision.button}'; needs the "
                        f"user instead of repeated scanning")
                    if record not in human:
                        human.append(record)
                    continue
                counts[key] = stamps + [now]
                if button_ctrl is not None:
                    recovered_button_ids.add(id(button_ctrl))
                progressed = True
                entry = decision.to_dict()
                entry.update(snapshot.to_dict())
                entry["verified_gone"] = True
                entry["methods_tried"] = tried
                recovered.append(entry)
                if decision.kind == "missing_file" and \
                        decision.missing_path:
                    self._recover_missing_file(
                        decision.missing_path, keep_path,
                        keep_name)
            if not progressed:
                break
            scan_targeted = True
        result = {"recovered": recovered, "human_lane": human,
                  "ok": not human, "scan": dict(scan_stats)}
        self._last_dialog_recovery = result
        return result

    def _ocr_dialog_pair(self, dialog_from_ocr_elements):
        """Screenshot/OCR dialog detection when UIA exposes no
        dialog tree.  Returns (pairs, checked): ``checked``
        means OCR actually read text off the screen, so an
        empty pairs list distinguishes "no dialog" from
        "could not tell".  Only a warm OCR engine is used --
        cold-loading a model inside a dialog check could
        stall longer than the scan it replaces; a cold engine
        reports unchecked and the caller stays honestly
        inconclusive, promptly."""
        ocr = self._ocr_fallback
        if ocr is None:
            return [], False
        # Only a warm OCR engine is used -- cold-loading a
        # model inside a dialog check could stall longer than
        # the scan it replaces.  Warm includes the Tesseract
        # subprocess backend (pytesseract + binary located
        # generally): treating every unloaded engine as cold
        # reported OCR unavailable on PCs where Tesseract is
        # fully installed, and the modal check stayed
        # inconclusive.  A cold engine reports unchecked and
        # the caller stays honestly inconclusive, promptly.
        warm = getattr(ocr, "warm", None)
        if warm is None:
            warm = getattr(ocr, "_engine", None) is not None
        if not warm and self._screenshot_fn is None:
            return [], False
        shot = None
        try:
            shot = (self._screenshot_fn()
                    if self._screenshot_fn else self.screenshot())
            ocr_obs = ocr.read(shot)
            elements = list(
                getattr(ocr_obs, "elements", []) or [])
            snapshot = dialog_from_ocr_elements(elements)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_scan_error",
                          "_ocr_dialog_pair", exc)
            return [], False
        finally:
            # Our own temp capture never lingers on disk; an
            # injected screenshot_fn's file is its owner's,
            # whatever its name happens to contain.
            if shot and not self._screenshot_fn:
                _discard_capture(shot)
        checked = bool(elements)
        return ([(None, snapshot)]
                if snapshot is not None else []), checked

    def _click_ocr_button(self, snapshot, button_name: str) -> bool:
        bounds = (snapshot.button_rects or {}).get(button_name)
        if not bounds:
            return False
        try:
            self.click(Element(
                ref="ocr-dialog", role="button",
                name=button_name, bounds=tuple(bounds),
                attrs={"source": "ocr"}))
            return True
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_recovery_error",
                          "_click_ocr_button", exc)
            return False

    def _recover_missing_file(self, missing_path: str,
                              keep_path: str,
                              keep_name: str) -> None:
        """Filesystem side of missing-file recovery.

        Only the task's own target file is recreated (exactly,
        when JARVIS created it this session).  An unrelated
        proven JARVIS-created file that is gone has its stale
        tab closed instead of being resurrected and reopened
        over the current task -- recreating a deleted test
        note and stealing the editor focus was its own stall.
        Anything not in the JARVIS registry is a user tab and
        is preserved; Untitled tabs are never touched."""
        from pathlib import Path as _Path
        record = self._jarvis_file(missing_path)
        if record is None:
            return
        record_path = str(record.get("path") or missing_path)
        missing = _Path(record_path).expanduser()
        try:
            if missing.is_file():
                return
        except OSError as exc:
            _record_error(self, "last_cleanup_error",
                          "_recover_missing_file", exc)
            return
        name = _Path(record_path.replace("\\", "/")).name
        is_target = bool(keep_name) and \
            name.lower() == keep_name
        if is_target and record.get("content") is not None:
            try:
                missing.parent.mkdir(parents=True, exist_ok=True)
                missing.write_text(record["content"],
                                   encoding="utf-8", newline="")
                if missing.read_bytes().decode(
                        "utf-8") == record["content"]:
                    self.open(str(missing),
                              _recover_dialogs=False)
                    return
            except Exception as exc:
                self.last_recovery_error = (
                    "missing-file recreate failed: "
                    + _exc_note(exc))
        if not name or is_target:
            return
        if getattr(self, "_closing_stale_tabs", False):
            return
        self._closing_stale_tabs = True
        try:
            self._close_tab_by_name(name, keep_path=keep_path)
        except TaskCancelled:
            raise
        except Exception as exc:
            # Save prompt etc.: user's call, modal gone --
            # but a stale tab left behind is named.
            self.last_recovery_error = (
                "stale tab close failed: " + _exc_note(exc))
        finally:
            self._closing_stale_tabs = False

    def cleanup_jarvis_test_tabs(self) -> list:
        """Close stale tabs only for JARVIS-created files that
        are gone from disk.  User tabs and existing files are
        preserved untouched."""
        from pathlib import Path as _Path
        self._load_jarvis_registry()
        closed = []
        for record in list(
                (getattr(self, "_jarvis_files", {}) or {})
                .values()):
            path = _Path(record["path"]).expanduser()
            try:
                if path.is_file():
                    continue
            except OSError as exc:
                _record_error(self, "last_cleanup_error",
                              "cleanup_jarvis_test_tabs", exc)
                continue
            name = _Path(record["path"].replace(
                "\\", "/")).name
            try:
                if self._close_tab_by_name(name):
                    closed.append(name)
                    try:
                        self._ledger().mark_tab_closed(name)
                    except Exception as exc:
                        # Tab is closed but ledger still
                        # claims it open: later cleanup
                        # would re-aim at it.  Named.
                        self.last_cleanup_error = (
                            "ledger mark-closed failed: "
                            + _exc_note(exc))
            except Exception as exc:
                self.last_cleanup_error = (
                    f"stale tab {name!r} close failed: "
                    + _exc_note(exc))
        return closed

    # -- direct editor-host modal recovery ---------------------------
    # The plain session-restore shape (host window flatly
    # containing "Cannot find <old path> file." text + an OK
    # button, beside the tab strip) must not depend on the
    # general candidate pipeline: host ranking capped at 4
    # windows, container-subtree candidate generation, scan
    # truncation and classifier round-trips each had a chance
    # to lose it, and on the PC the modal simply stayed up
    # while recovery reported inconclusive.  This path scans
    # EVERY editor-process host from the OS list, reads the
    # host flatly (phrase text + safe button, no container
    # required), invokes the button, and verifies the phrase
    # is gone from that same host.  Neighbour tabs are never
    # selected, foregrounded or captured: their rects are
    # redaction bounds and the crop is local-OCR only.
    def _editor_host_windows_direct(self, keep_name="",
                                    deadline=None):
        """[(info_or_None, win)] for editor hosts, exact-title
        first, then foreground, then other editors.  At most
        8; materialised by handle from the OS list."""
        infos = []
        for info in self._windows():
            process, title, foreground, hwnd = \
                self._info_identity(info)
            if process in self._DIALOG_SKIP_PROCESSES:
                continue
            is_editor = process in self._EDITOR_PROCESSES or \
                any(word in title.lower() for word in (
                    "notepad", "wordpad", "text editor"))
            if not is_editor:
                continue
            exact = bool(keep_name
                         and keep_name in title.lower())
            infos.append(((0 if exact else 1,
                           0 if foreground else 1), info))
        infos.sort(key=lambda item: item[0])
        self._last_editor_host_expected = min(len(infos), 8)
        out, seen = [], set()
        if infos:
            try:
                desktop = self._desktop()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_editor_host_windows_direct", exc)
                desktop = None
            for _rank, info in infos[:8]:
                self._check_cancelled()
                if deadline is not None and \
                        self._clock() > deadline:
                    break
                _p, _t, _f, hwnd = self._info_identity(info)
                if not hwnd or hwnd in seen:
                    continue
                seen.add(hwnd)
                win = None
                if desktop is not None and callable(
                        getattr(desktop, "window", None)):
                    try:
                        win = self._materialise(
                            desktop.window(handle=hwnd))
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        _record_error(self, "last_scan_error",
                                      "_editor_host_windows_direct", exc)
                        win = None
                if win is None:
                    continue
                handle = self._wrapper_handle(win)
                if handle and handle != hwnd:
                    continue  # wrong window: proves nothing
                self._tag_window(win, info)
                out.append((info, win))
            if out:
                return out
        # No OS-list editor host materialised (fakes / UIA
        # enumeration only): targeted hosts, editor-filtered
        # when identity is known.
        try:
            wins = self._uia_windows(
                cap=8, deadline=deadline, targeted=True,
                keep_name=keep_name, stats={})
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_scan_error",
                          "_editor_host_windows_direct", exc)
            wins = []
        for win in wins:
            process = str(getattr(win, "_jarvis_process", "")
                          or "").lower()
            if process and process not in \
                    self._EDITOR_PROCESSES and \
                    process in self._DIALOG_SKIP_PROCESSES:
                continue
            out.append((None, win))
        return out

    def _scan_editor_host_modal(self, win, keep_name="",
                                keep_exists=False, deadline=None):
        """One host, flat: ({modal}|None, truncated).
        Modal = missing-file phrase text + safe dismiss button
        anywhere in the host (container or not).  Tab/document/
        menu rows never contribute text or buttons."""
        rows, truncated = self._collect_controls_ex(
            win, cap=900, deadline=deadline,
            prune_roles=self._DIALOG_PRUNE_ROLES)
        texts, buttons, tab_rects = [], {}, []
        selected_tab = ""
        for row in rows:
            name = row["name"].strip()
            role = row["role"]
            if role in ("tabitem", "tab item"):
                rect = self._element_rect(row["ctrl"])
                if rect:
                    tab_rects.append(
                        (rect[0], rect[1],
                         rect[2] - rect[0], rect[3] - rect[1]))
                if name and self._element_selected(row["ctrl"]):
                    selected_tab = name
                continue
            if not name:
                continue
            if role in ("button", "splitbutton",
                        "split button"):
                norm = _norm_button(name)
                if norm in _DIALOG_BUTTONS:
                    buttons.setdefault(norm, []).append(
                        row["ctrl"])
                continue
            if role in ("document", "edit", "menuitem",
                        "listitem", "treeitem", "toolbar",
                        "titlebar", "statusbar", "menu",
                        "menubar"):
                continue
            low = name.lower()
            if any(phrase in low
                   for phrase in _STALE_FILE_PHRASES):
                texts.append(name)
            elif stale_dialog_missing_path("", [name]) or \
                    any(phrase in low for phrase in
                        _CREATE_NEW_PHRASES):
                # Split modal text: phrase, path and create
                # question as separate rows.  Keep the identity
                # rows beside the phrase row.
                texts.append(name)
        if not any(any(phrase in t.lower()
                       for phrase in _STALE_FILE_PHRASES)
                   for t in texts):
            return None, truncated
        hay = " ".join(texts).lower()
        # Never answer a save/payment/credential dialog here.
        if any(word in hay for word in (
                "save changes", "do you want to save",
                "password", "payment", "checkout")):
            return None, truncated
        # The keep file's own genuinely-missing error is the
        # user's fact, not stale clutter to swallow.
        if keep_name and keep_name in hay and not keep_exists:
            return None, truncated
        button_name = stale_dialog_dismiss_button(
            "", texts, list(buttons))
        if button_name is None or button_name not in buttons:
            return None, truncated
        # Nearest safe button to the phrase text wins when a
        # host carries several (toolbar OK vs modal OK).
        phrase_rect = None
        for row in rows:
            if row["name"].strip() in texts:
                phrase_rect = self._element_rect(row["ctrl"])
                if phrase_rect:
                    break
        cands = buttons[button_name]
        if phrase_rect and len(cands) > 1:
            def dist(ctrl):
                rect = self._element_rect(ctrl)
                if rect is None:
                    return 1e18
                return (abs((rect[0] + rect[2]) / 2
                            - (phrase_rect[0]
                               + phrase_rect[2]) / 2)
                        + abs((rect[1] + rect[3]) / 2
                              - (phrase_rect[1]
                                 + phrase_rect[3]) / 2))
            cands = sorted(cands, key=dist)
        return {
            "texts": texts, "button_name": button_name,
            "button": cands[0], "tab_rects": tab_rects,
            "selected_tab": selected_tab,
        }, truncated

    def _vision_trigger_ambiguity(self, *, reason, label,
                                  kind="", rect=None,
                                  target_bounds=None,
                                  observed_label="",
                                  sensitive_bounds=(),
                                  local_only=False):
        """Ambiguity (open overlay / modal present) must cost
        at least one target-crop capture + OCR read when a
        reader exists: counters=0 over a consequential action
        taken beside an open overlay/modal means the loop
        never actually looked.  Returns the decision or None;
        callers treat it as evidence, structured proof of the
        end state still decides done vs error."""
        loop = getattr(self, "_vision_loop", None)
        if loop is None or not loop.reader_available or \
                not loop.capture_available or not rect:
            return None
        from friday.human.vision_loop import Expectation
        return self._vision_gate_after(
            Expectation(
                action="dismiss" if kind == "dialog"
                else "play",
                label=label, kind=kind, consequential=True,
                window_rect=rect, target_bounds=target_bounds,
                sensitive_bounds=tuple(sensitive_bounds or ()),
                after=reason,
                local_only=bool(local_only
                                and loop.ocr_available)),
            structured_ok=None, structured_reason=reason,
            observed_label=observed_label)

    def _editor_modal_recovery(self, keep_path="",
                               phase="editor",
                               budget_s=6.0):
        """Dismiss stale cannot-find modal(s) in editor hosts,
        stacked-bounded, verifying each gone from its host.
        Returns {found, gone, methods, hosts, complete,
        vision} and records modal-recovery[...] diagnostic
        evidence (surfaced early by the command decorator)."""
        from pathlib import Path as _Path
        keep_name = _Path(str(keep_path).replace(
            "\\", "/")).name.lower() if keep_path else ""
        keep_exists = False
        if keep_path:
            try:
                keep_exists = _Path(keep_path).expanduser() \
                    .is_file()
            except OSError as exc:
                _record_error(self, "last_recovery_error",
                              "_editor_modal_recovery", exc)
                keep_exists = False
        deadline = self._clock() + max(0.5, float(budget_s))
        found = 0
        methods = []
        hosts_scanned = 0
        complete = True
        vision_seen = False
        gone_all = True
        last_texts = []
        for _stack in range(4):
            self._check_cancelled()
            hosts = self._editor_host_windows_direct(
                keep_name, deadline=deadline)
            modal = None
            modal_host = None
            modal_info = None
            scanned_this = 0
            truncated_any = False
            for info, win in hosts:
                if self._clock() > deadline:
                    complete = False
                    break
                slice_deadline = min(
                    deadline, self._clock() + 2.5)
                found_here, truncated = \
                    self._scan_editor_host_modal(
                        win, keep_name, keep_exists,
                        deadline=slice_deadline)
                scanned_this += 1
                truncated_any = truncated_any or truncated
                if found_here is not None:
                    modal, modal_host, modal_info = \
                        found_here, win, info
                    break
            hosts_scanned = max(hosts_scanned, scanned_this)
            expected = int(getattr(
                self, "_last_editor_host_expected", 0) or 0)
            if expected and scanned_this < expected and \
                    modal is None:
                # Editor host(s) in the OS list could not be
                # materialised/scanned: silence is inconclusive,
                # never clean (general/OCR fallback decides).
                complete = False
            if modal is None:
                if truncated_any:
                    # A truncated host scan's silence is not
                    # proof of no modal (chrome containers can
                    # bury it past the cap): inconclusive, the
                    # general/OCR fallback decides.
                    complete = False
                break
            found += 1
            button = modal["button"]
            button_name = modal["button_name"]
            host_rect = self._window_rect_tuple(modal_host)
            if host_rect is None and modal_info is not None:
                rect = self._info_rect_xyxy(modal_info)
                if rect:
                    host_rect = (int(rect[0]), int(rect[1]),
                                 int(rect[2] - rect[0]),
                                 int(rect[3] - rect[1]))
            # Modal present = ambiguity: look at the modal
            # crop (local OCR only, neighbour tabs redacted)
            # before acting on it.
            decision = self._vision_trigger_ambiguity(
                reason="stale missing-file modal present in "
                       "editor host; dismissing its safe "
                       "button",
                label=button_name, kind="dialog",
                rect=host_rect,
                target_bounds=self._ctrl_bounds(button),
                sensitive_bounds=modal["tab_rects"],
                local_only=True)
            if decision is not None and decision.captures:
                vision_seen = True
            host_hwnd = self._wrapper_handle(modal_host)
            if not host_hwnd and modal_info is not None:
                host_hwnd = int(getattr(
                    modal_info, "hwnd", 0) or 0)
            host_foreground = bool(
                modal_info is not None and getattr(
                    modal_info, "foreground", False))
            # Foregrounding the host exposes its selected tab;
            # only do it when that tab is the keep file (or
            # unknown with no keep file).  Invoke/UIA methods
            # need no foreground at all.
            selected = modal["selected_tab"].lower()
            may_foreground = (
                not keep_name or not selected
                or keep_name in selected)
            gone = False
            tried = []
            for method in ("invoke", "click_input",
                           "coordinate_click", "focus_space"):
                self._check_cancelled()
                if self._clock() > deadline and tried:
                    break
                try:
                    if method == "invoke":
                        fn = getattr(button, "invoke", None)
                        if not callable(fn):
                            continue
                        fn()
                    elif method == "click_input":
                        fn = getattr(
                            button, "click_input", None)
                        if not callable(fn):
                            continue
                        with self._pointer_guard() as guard:
                            rect = self._element_rect(button)
                            if rect and hasattr(
                                    guard, "expect"):
                                guard.expect((
                                    int((rect[0] + rect[2])
                                        / 2),
                                    int((rect[1] + rect[3])
                                        / 2)))
                            fn()
                            if hasattr(guard, "note_landing"):
                                self._note_pointer_landing(guard.note_landing())
                    elif method == "coordinate_click":
                        rect = self._element_rect(button)
                        if rect is None:
                            continue
                        if not host_foreground:
                            if not may_foreground:
                                continue
                            if host_hwnd and \
                                    self._bring_hwnd_foreground(
                                        host_hwnd,
                                        attempts=2) == \
                                    "background":
                                continue
                            host_foreground = True
                        point = (int((rect[0] + rect[2]) / 2),
                                 int((rect[1] + rect[3]) / 2))
                        with self._pointer_guard() as guard:
                            if hasattr(guard, "expect"):
                                guard.expect(point)
                            self._pointer_click_at(*point)
                            if hasattr(guard, "note_landing"):
                                self._note_pointer_landing(guard.note_landing() \
                                    or point)
                    else:  # focus_space
                        focus = getattr(
                            button, "set_focus", None)
                        if not callable(focus):
                            continue
                        if not host_foreground and \
                                not may_foreground:
                            continue
                        focus()
                        has_focus = getattr(
                            button, "has_focus", None)
                        if callable(has_focus) and \
                                not has_focus():
                            continue
                        self._set_window(modal_host,
                                         pinned=True)
                        self.press_key("space")
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(self, "last_recovery_error",
                                  "_editor_modal_recovery", exc)
                    continue
                tried.append(method)
                # A top-level modal that closed is gone even
                # though its stale wrapper still enumerates:
                # poll the cheap OS list for its absence
                # (non-empty list required; an empty/failed
                # enumeration proves nothing) instead of a
                # fixed settle, then fall through to the
                # original rescan verify on timeout.
                if host_hwnd:
                    def _host_gone():
                        infos = self._windows()
                        return (bool(infos) and not any(
                            int(getattr(i, "hwnd", 0) or 0)
                            == host_hwnd for i in infos)), infos
                    if self._poll_until(
                            _host_gone, timeout_s=0.2,
                            interval_s=0.1).met:
                        gone = True
                        break
                else:
                    # No host hwnd: no cheap observable, keep
                    # the settle before the rescan verify.
                    self._sleep(0.2)
                # Verify from the same host, flat rescan.
                verify_deadline = min(
                    deadline + 1.5, self._clock() + 2.0)
                again, _trunc = self._scan_editor_host_modal(
                    modal_host, keep_name, keep_exists,
                    deadline=verify_deadline)
                if again is None:
                    gone = True
                    break
                # A different stacked modal now showing counts
                # as this one gone; the outer loop handles it.
                if again["texts"] != modal["texts"]:
                    gone = True
                    break
            methods.extend(tried)
            if gone:
                last_texts = modal["texts"]
                # Same filesystem side effect as general
                # recovery: proven JARVIS stale tab closed,
                # target recreated only when it is the task's
                # own file; user tabs preserved.
                try:
                    missing = stale_dialog_missing_path(
                        "", modal["texts"])
                    if missing:
                        self._recover_missing_file(
                            missing, keep_path, keep_name)
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(self, "last_recovery_error",
                                  "_editor_modal_recovery", exc)
            else:
                last_texts = modal["texts"]
            if not gone:
                gone_all = False
                break
        result = {
            "found": found, "gone": bool(gone_all and found)
            if found else True,
            "methods": methods, "hosts": hosts_scanned,
            "complete": complete, "vision": vision_seen,
            "texts": last_texts,
        }
        diag = (
            f"modal-recovery[phase={phase} found={found} "
            f"method={','.join(methods) or 'none'} "
            f"gone={1 if result['gone'] else 0} "
            f"hosts={hosts_scanned} "
            f"complete={1 if complete else 0} "
            f"vision={1 if vision_seen else 0}]")
        prior = getattr(self, "_modal_recovery_diag", "") or ""
        self._modal_recovery_diag = (
            prior + " " + diag).strip()
        result["diag"] = diag
        self._last_editor_modal_recovery = result
        return result


    # -- persistent desktop awareness ------------------------------
    def _close_window_hwnd(self, hwnd: int) -> bool:
        if self._window_closer is not None:
            return bool(self._window_closer(hwnd))
        if sys.platform != "win32":
            return False
        import ctypes
        # WM_CLOSE: the app's own close path (save prompts in a
        # proven duplicate therefore surface, never forced).
        return bool(ctypes.windll.user32.PostMessageW(
            int(hwnd), 0x0010, 0, 0))

    def _minimize_window_hwnd(self, hwnd: int) -> bool:
        if self._window_minimizer is not None:
            return bool(self._window_minimizer(hwnd))
        if sys.platform != "win32":
            return False
        import ctypes
        return bool(ctypes.windll.user32.ShowWindow(
            int(hwnd), 6))  # SW_MINIMIZE, reversible

    def desktop_awareness_pass(self, reason: str = "task",
                               keep_path: str = "",
                               budget_s: float = 6.0,
                               force: bool = False,
                               target_hwnd: int = 0) -> dict:
        """Inventory -> diff -> safe recovery -> tidy verify.

        Bounded and cached: task-start passes inside one command
        (write -> open) reuse the last pass while the window
        signature is unchanged, so awareness never becomes a
        full-desktop capture/scan storm.  Startup/wake force a
        full reconcile.  Only ledger-proven stale tabs/windows
        are closed; everything else is counted preserved.
        Neighbour tabs are never selected, foregrounded or
        captured (tab rects are redaction bounds, local OCR).
        """
        from pathlib import Path as _Path
        from friday.human.desktop_awareness import (
            awareness_evidence, classify_tab,
            inventory_snapshot, occlusion_ratio,
            plan_duplicate_windows, snapshot_diff,
            tab_display_name)
        if not getattr(self, "_desktop_awareness_enabled",
                       True) or getattr(
                           self, "_awareness_running", False):
            return dict(getattr(
                self, "last_desktop_awareness", None) or {})
        loop = getattr(self, "_vision_loop", None)
        before_stats = loop.stats_snapshot() \
            if loop is not None else None
        infos = self._windows()
        inventory = inventory_snapshot(
            infos, ts=self._clock())
        signature = inventory.signature()
        now = self._clock()
        if not force and self._awareness_last is not None \
                and self._awareness_last_at is not None \
                and now - self._awareness_last_at < 10.0 \
                and signature == \
                self._awareness_last_signature:
            self._desktop_awareness_diag = \
                self._awareness_last.get("diag", "")
            return dict(self._awareness_last)
        self._awareness_running = True
        self.last_awareness_error = ""
        try:
            ledger = self._ledger()
            diff = snapshot_diff(
                getattr(self, "_awareness_inventory", None),
                inventory)
            if reason in ("startup", "wake") or force:
                existing = []
                for entry in ledger.entries:
                    if entry.get("kind") == "file":
                        try:
                            if _Path(entry.get(
                                    "path", "")).expanduser(
                                    ).is_file():
                                existing.append(
                                    entry.get("path", ""))
                        except OSError as exc:
                            _record_error(self, "last_awareness_error",
                                          "desktop_awareness_pass", exc)
                ledger.reconcile(
                    existing, inventory.windows)
            keep_name = _Path(str(keep_path).replace(
                "\\", "/")).name if keep_path else ""
            deadline = now + max(1.0, float(budget_s))
            modals = dismissed = stale_closed = 0
            preserved = minimized = closed_windows = 0
            duplicates = 0
            tab_rects = []
            editor_present = any(
                w["process"] in self._EDITOR_PROCESSES
                or any(word in w["title"].lower()
                       for word in ("notepad", "wordpad",
                                    "text editor"))
                for w in inventory.windows)
            modal_gone = True
            if editor_present and self._clock() < deadline:
                phase = {
                    "write": "write-start",
                    "reopen": "reopen-start",
                    "media": "media-start",
                    "open": "open-start",
                }.get(reason, reason)
                try:
                    recovery = self._editor_modal_recovery(
                        keep_path=keep_path, phase=phase,
                        budget_s=min(
                            4.5, max(0.5, deadline
                                     - self._clock())))
                    modals = int(recovery.get("found") or 0)
                    modal_gone = bool(recovery.get("gone"))
                    dismissed = modals if modal_gone else \
                        max(0, modals - 1)
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(self, "last_awareness_error",
                                  "desktop_awareness_pass", exc)
                    modal_gone = False
            # Stale tabs: classify every tab in bounded editor
            # hosts; close only proven stale, preserve the rest.
            if editor_present and modal_gone \
                    and self._clock() < deadline:
                hosts = []
                try:
                    hosts = self._editor_host_windows_direct(
                        keep_name.lower(),
                        deadline=min(
                            deadline, self._clock() + 2.0))
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_awareness_error",
                                  "desktop_awareness_pass", exc)
                    hosts = []
                for _info, host in hosts[:4]:
                    if self._clock() >= deadline:
                        break
                    try:
                        tabs = self._file_tabs(
                            host, deadline=min(
                                deadline,
                                self._clock() + 1.5))
                    except Exception as exc:
                        if isinstance(exc, TaskCancelled):
                            raise
                        _record_error(self, "last_awareness_error",
                                      "desktop_awareness_pass", exc)
                        continue
                    for tab_name, tab_ctrl in tabs[:60]:
                        rect = self._element_rect(tab_ctrl)
                        if rect:
                            tab_rects.append((
                                rect[0], rect[1],
                                rect[2] - rect[0],
                                rect[3] - rect[1]))
                        verdict = classify_tab(
                            tab_name, ledger,
                            file_exists=lambda path: _Path(
                                path).expanduser().is_file(),
                            keep_name=keep_name)
                        if verdict["action"] != "close":
                            preserved += 1
                            continue
                        display = tab_display_name(tab_name)
                        try:
                            closed = self._close_tab_by_name(
                                display, keep_path=keep_path,
                                budget_s=min(
                                    4.0, max(
                                        0.5, deadline
                                        - self._clock())),
                                known=(host, tab_ctrl))
                        except TaskCancelled:
                            raise
                        except Exception as exc:
                            _record_error(self, "last_awareness_error",
                                          "desktop_awareness_pass", exc)
                            closed = False
                        if closed:
                            stale_closed += 1
                            entry = verdict.get("entry") or {}
                            ledger.mark_tab_closed(display)
                            if verdict["reason"] == \
                                    "tombstone" and entry.get(
                                        "path"):
                                # Tab gone first, placeholder
                                # second: restore can never
                                # resurrect a missing file.
                                try:
                                    _Path(entry["path"]) \
                                        .expanduser().unlink(
                                            missing_ok=True)
                                except OSError as exc:
                                    _record_error(self, "last_awareness_error",
                                                  "desktop_awareness_pass", exc)
                                    # Placeholder still on
                                    # disk: ledger must not
                                    # claim it deleted.
                                else:
                                    ledger.mark_file_state(
                                        entry["path"],
                                        "deleted")
                        else:
                            preserved += 1
            # Duplicate windows: proven extras close (generic)
            # or minimize (document-carrying); unproven extras
            # are preserved however cluttered the desktop is.
            plan = plan_duplicate_windows(
                inventory, ledger, keep_hwnd=target_hwnd)
            duplicates = len(plan)
            for item in plan:
                win = item["window"]
                if item["action"] == "preserve":
                    preserved += 1
                elif item["action"] == "close":
                    done = False
                    try:
                        if self._close_window_hwnd(
                                win["hwnd"]):
                            # Poll for the hwnd to leave the
                            # OS list; an empty/failed
                            # enumeration is not proof of
                            # closure (previously read as
                            # done), so timeout stays honest
                            # and the minimise fallback runs.
                            def _closed():
                                infos = self._windows()
                                return (bool(infos) and not any(
                                    int(getattr(i, "hwnd", 0)
                                        or 0) == win["hwnd"]
                                    for i in infos)), infos
                            done = self._poll_until(
                                _closed, timeout_s=0.15,
                                interval_s=0.075).met
                    except Exception as exc:
                        if isinstance(exc, TaskCancelled):
                            raise
                        _record_error(self, "last_awareness_error",
                                      "desktop_awareness_pass", exc)
                        done = False
                    if done:
                        closed_windows += 1
                        ledger.mark_window_closed(
                            win["hwnd"], win["pid"])
                    elif self._minimize_window_hwnd(
                            win["hwnd"]):
                        minimized += 1
                    else:
                        preserved += 1
                else:  # minimize
                    if self._minimize_window_hwnd(
                            win["hwnd"]):
                        minimized += 1
                    else:
                        preserved += 1
            # Vision/OCR when structure is ambiguous: modal
            # survived, clutter occludes the editor, or actions
            # were taken and the tidy end state needs a look.
            # Target crop only, neighbour tabs redacted, local
            # OCR only for editor hosts.
            actions = dismissed + stale_closed \
                + closed_windows + minimized
            foreground = next(
                (w for w in inventory.windows
                 if w["foreground"]), None)
            editor_win = next(
                (w for w in inventory.windows
                 if w["process"] in self._EDITOR_PROCESSES),
                None)
            occluded = bool(
                foreground and editor_win
                and foreground["hwnd"] != editor_win["hwnd"]
                and occlusion_ratio(
                    editor_win["rect"],
                    foreground["rect"]) > 0.8)
            if (modals and not modal_gone) or occluded \
                    or actions:
                target_win = editor_win or foreground
                if target_win and target_win["rect"]:
                    self._vision_trigger_ambiguity(
                        reason=(
                            "desktop awareness tidy "
                            "verification"
                            if actions else
                            "clutter occludes editor / "
                            "modal ambiguous"),
                        label=keep_name or "desktop",
                        kind="dialog" if modals else "",
                        rect=tuple(target_win["rect"]),
                        sensitive_bounds=tuple(tab_rects),
                        local_only=True)
            if target_hwnd:
                self._bring_hwnd_foreground(
                    int(target_hwnd), attempts=2)
            counters = loop.evidence_suffix(before_stats) \
                if loop is not None \
                and before_stats is not None else ""
            diag = awareness_evidence(
                inventory=inventory.count, modals=modals,
                dismissed=dismissed,
                stale_closed=stale_closed,
                preserved=preserved,
                duplicates=duplicates,
                minimized=minimized,
                closed_windows=closed_windows, diff=diff,
                vision_counters=counters)
            if self.last_awareness_error:
                diag = (diag + " awareness-error: "
                        + self.last_awareness_error)
            result = {
                "reason": reason,
                "inventory": inventory.count,
                "modals": modals, "dismissed": dismissed,
                "stale_closed": stale_closed,
                "preserved": preserved,
                "duplicates": duplicates,
                "minimized": minimized,
                "closed_windows": closed_windows,
                "diff": diff, "diag": diag,
                "ledger_corrupt": ledger.corrupt,
            }
            if self.last_awareness_error:
                result["error"] = self.last_awareness_error
            self._awareness_inventory = inventory
            self._awareness_last = result
            self._awareness_last_at = self._clock()
            self._awareness_last_signature = signature
            self._desktop_awareness_diag = diag
            self.last_desktop_awareness = result
            if reason in ("startup", "wake") or actions:
                self._persist_inventory(inventory)
            return result
        finally:
            self._awareness_running = False

    def _persist_inventory(self, inventory) -> None:
        path = getattr(self, "_cleanup_ledger_path", None)
        if not path:
            return
        try:
            import json as _json
            from pathlib import Path as _Path
            target = _Path(path).expanduser().parent \
                / "desktop-inventory.json"
            from friday.atomic_io import write_text_atomic
            write_text_atomic(target, _json.dumps(
                inventory.persisted()))
        except Exception as exc:
            self.last_inventory_error = (
                "inventory persist failed: "
                + _exc_note(exc))

    def desktop_awareness_startup(
            self, reason: str = "startup") -> dict:
        """Panel startup / wake-from-sleep reconcile+tidy."""
        return self.desktop_awareness_pass(
            reason=reason, budget_s=8.0, force=True)

    def delete_jarvis_file(self, path: str) -> dict:
        """Delete a JARVIS-created file without resurrecting it.

        Order is the whole point: close its ledger tab BEFORE
        deleting the file, so editor session-restore has no
        missing file to modal about.  If the tab cannot close
        (unsaved edits) and the on-disk content still matches
        the ledger hash (line endings alone may differ: an
        editor re-save with CRLF/CR is still unmodified, any
        other byte change is a user edit), a tombstone
        placeholder keeps restore quiet until awareness closes
        the tab and removes it.  Unproven files are refused,
        never deleted here."""
        from pathlib import Path as _Path

        from friday.human.desktop_awareness import (
            content_matches_sha256)
        ledger = self._ledger()
        entry = ledger.file_entry(path)
        if entry is None:
            return {"deleted": False,
                    "reason": "unproven-ownership"}
        target = _Path(path).expanduser()
        win, tab = (None, None)
        try:
            win, tab = self._find_file_tab(
                target.name, budget_s=1.5)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_cleanup_error",
                          "delete_jarvis_file", exc)
            # Unknown tab state is not "no tab open":
            # deleting now is exactly the session-restore
            # modal this order exists to prevent.
            return {"deleted": False,
                    "reason": "tab-state-unknown: "
                    + _exc_note(exc),
                    "path": str(target)}
        if win is not None:
            try:
                closed = self._close_tab_by_name(
                    target.name, keep_path=str(target),
                    budget_s=4.0, known=(win, tab))
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(self, "last_cleanup_error",
                              "delete_jarvis_file", exc)
                closed = False
            if not closed:
                try:
                    on_disk = target.read_bytes()
                except OSError as exc:
                    _record_error(self, "last_cleanup_error",
                                  "delete_jarvis_file", exc)
                    on_disk = None
                if on_disk is not None and \
                        content_matches_sha256(
                            on_disk, entry.get("sha256", "")):
                    target.write_text(
                        "This temporary file was cleaned up "
                        "by JARVIS.\n", encoding="utf-8",
                        newline="")
                    ledger.mark_file_state(
                        str(target), "tombstone")
                    return {"deleted": False,
                            "reason": "tombstone",
                            "path": str(target)}
                return {"deleted": False,
                        "reason": "tab-blocked-preserved"}
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            return {"deleted": False, "reason": _exc_note(exc)}
        ledger.mark_file_state(str(target), "deleted")
        registry = getattr(self, "_jarvis_files", {}) or {}
        registry.pop(str(target).replace(
            "\\", "/").lower(), None)
        self._save_jarvis_registry()
        return {"deleted": True, "reason": "tab-closed-first",
                "path": str(target)}

    def dismiss_stale_file_dialogs(self, keep_path: str = "",
                                   budget_s: float = 6.0):
        """Dismiss stale missing-file modals (and other safe
        blocking dialogs) via general dialog recovery.  Returns
        the titles dismissed, verified gone.  A dialog about a
        genuinely missing keep-target is left in place."""
        # Direct editor-host recovery first: the flat
        # cannot-find + OK shape in the editor host is the
        # common case and must not depend on host ranking /
        # candidate generation.  A complete direct scan with
        # no modal is conclusive for editor hosts; only an
        # incomplete scan or an undismissed modal falls
        # through to the general pipeline.
        try:
            direct = self._editor_modal_recovery(
                keep_path=keep_path, phase="dismiss",
                budget_s=min(max(float(budget_s), 1.0), 4.5))
        except TaskCancelled:
            raise
        except Exception as exc:
            _record_error(self, "last_scan_error",
                          "dismiss_stale_file_dialogs", exc)
            direct = None
        if direct is not None:
            if direct["found"] and direct["gone"]:
                return ["stale file dialog"] * direct["found"]
            if direct["complete"] and not direct["found"]:
                return []
        # Host-targeted when the keep file's editor window is
        # known: scanning every likely host on a crowded
        # desktop (dozens of windows) eats the budget before
        # the modal host is reached.
        host_wins = []
        if keep_path:
            from pathlib import Path as _P
            keep_name = _P(str(keep_path).replace(
                "\\", "/")).name.lower()
            try:
                host_wins = self._dialog_host_windows(
                    keep_name)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "dismiss_stale_file_dialogs", exc)
                host_wins = []
        result = self.recover_dialogs(
            purpose="dismiss_stale", keep_path=keep_path,
            budget_s=budget_s, targeted_only=True,
            top_wins=host_wins or None)
        return [entry.get("title") or entry.get("kind", "")
                for entry in result.get("recovered", [])]

    def _dialog_host_windows(self, keep_name: str = "",
                             deadline=None):
        """The exact host window(s) a file task's modal could
        live in: the editor showing ``keep_name`` first, then
        foreground/editor/dialog-titled hosts.  Materialised
        by handle from the OS list, at most 4, deadline-
        bounded.  [] when no host exists or none could be
        materialised (the caller's targeted scan then
        distinguishes those two from the OS list)."""
        stats = {}
        return self._uia_windows(
            cap=4, deadline=deadline, targeted=True,
            keep_name=keep_name, stats=stats)

    def _blocking_dialog_after(self, keep_path: str,
                               budget_s: float = 6.0,
                               settle_s: float = 0.8) -> str:
        """Conclusive blocking-dialog check after showing a file.

        Returns "" only when a complete host-targeted scan
        found nothing blocking after a short settle window;
        otherwise a description of the blocking dialog, or an
        explicit "could not verify ... (inconclusive: ...)"
        when the check itself could not conclude.  The two
        are never conflated: an inconclusive scan is not a
        dialog still showing, and a showing dialog is not
        clean.  Failure shapes closed here:

        - the scan never reached the host (enumeration ate
          the budget, 0 windows scanned) and its silence was
          retried in a loop for over a minute (now: scan only
          the exact host window(s), one bounded deep+OCR
          fallback, then prompt inconclusive);
        - no host window exists at all, which the OS list
          proves conclusively -- clean, not inconclusive;
        - the modal appeared asynchronously after the check
          (session-restore queue) or a second stale tab's
          modal followed the first dismissal (settle window,
          reset after every dismissal, bounded overall);
        - recovery itself raised and was swallowed as clean
          (now: inconclusive, never clean)."""
        import time as _time
        from pathlib import Path as _Path
        keep_name = _Path(str(keep_path).replace(
            "\\", "/")).name.lower()
        # Direct editor-host check first, with a settle rescan
        # for async/stacked session-restore modals.  Conclusive
        # direct results (modal dismissed+gone, or complete
        # scan clean after settle) never degrade into the
        # general pipeline's inconclusive.
        self._last_blocking_recovered = 0
        budget_s = self._finite_budget(
            budget_s, 6.0, 1.0, 60.0)
        settle_s = self._finite_budget(
            settle_s, 0.8, 0.0, 10.0)
        direct_deadline = _time.monotonic() + budget_s
        while True:
            self._check_cancelled()
            remaining = direct_deadline - _time.monotonic()
            if remaining <= 0:
                break
            direct = self._editor_modal_recovery(
                keep_path=keep_path, phase="after-open",
                budget_s=min(remaining, 4.5))
            if direct["found"] and not direct["gone"]:
                return (" ".join(direct.get("texts") or [])
                        + " (dialog did not dismiss via "
                        + (", ".join(direct["methods"])
                           or "no method")
                        + f"; {direct['diag']})")
            if direct["found"] and direct["gone"]:
                self._last_blocking_recovered = int(
                    getattr(self, "_last_blocking_recovered", 0)
                ) + direct["found"]
                # Settle: a second stale tab's modal may
                # follow the first dismissal.
                self._sleep(min(
                    max(0.0, float(settle_s)),
                    max(0.0, direct_deadline
                        - _time.monotonic())))
                continue
            if direct["complete"]:
                # Clean now; one settle rescan for an async
                # modal, then conclusively clean.
                if _time.monotonic() + settle_s < \
                        direct_deadline:
                    self._sleep(max(0.0, float(settle_s)))
                    again = self._editor_modal_recovery(
                        keep_path=keep_path,
                        phase="after-open-settle",
                        budget_s=min(
                            4.5, max(0.5, direct_deadline
                                     - _time.monotonic())))
                    if again["found"] and not again["gone"]:
                        return (" ".join(
                                    again.get("texts") or [])
                                + " (dialog did not dismiss "
                                  "via "
                                + (", ".join(again["methods"])
                                   or "no method")
                                + f"; {again['diag']})")
                    if again["found"]:
                        self._last_blocking_recovered = int(
                            getattr(
                                self,
                                "_last_blocking_recovered", 0)
                        ) + again["found"]
                        continue
                return ""
            break  # incomplete direct scan: general fallback
        deadline = _time.monotonic() + max(1.0, float(budget_s))
        settle_deadline = _time.monotonic() + max(
            0.0, float(settle_s))
        fallback_tried = False
        scans = 0
        host_wins = self._dialog_host_windows(
            keep_name,
            deadline=min(deadline, _time.monotonic() + 1.5))
        while True:
            self._check_cancelled()
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                return ("could not verify no stale dialog is "
                        "showing (inconclusive: blocking-dialog "
                        "check ran out of its time budget)")
            try:
                result = self.recover_dialogs(
                    purpose="dismiss_stale", keep_path=keep_path,
                    budget_s=min(remaining, 3.5),
                    targeted_only=True, deep=fallback_tried,
                    top_wins=host_wins or None,
                    allow_screenshot=fallback_tried)
            except TaskCancelled:
                raise
            except Exception as exc:
                return ("could not verify no stale dialog is "
                        "showing (inconclusive: dialog check "
                        f"failed: {_exc_note(exc)})")
            scans += 1
            human = result.get("human_lane") or []
            blocking = [
                entry for entry in human
                if entry.get("kind") in ("missing_file",
                                         "save_changes")
                or "did not dismiss" in str(
                    entry.get("reason") or "")
                or (keep_name and keep_name in str(
                    entry.get("app") or "").lower())]
            if blocking:
                entry = blocking[0]
                body = " ".join(
                    [str(entry.get("title") or "")]
                    + [str(t) for t in
                       entry.get("texts", [])]).strip()
                reason = str(entry.get("reason") or "")
                return (f"{body[:240]}"
                        + (f" ({reason})" if reason else ""))
            scan = result.get("scan") or {}
            if not scan.get("complete", True):
                if not fallback_tried and \
                        _time.monotonic() < deadline - 0.3:
                    # One bounded fallback: refresh the exact
                    # host window(s), deep-scan only them, and
                    # allow the warm-OCR check.  Never a loop
                    # of full scans.
                    fallback_tried = True
                    host_wins = self._dialog_host_windows(
                        keep_name,
                        deadline=min(
                            deadline,
                            _time.monotonic() + 1.5))
                    continue
                return ("could not verify no stale dialog is "
                        "showing (inconclusive: scanned "
                        f"{scan.get('scanned', 0)} of "
                        f"{scan.get('host_candidates', 0)} host "
                        "window(s)"
                        + (f", {scan.get('truncated', 0)} "
                           "truncated"
                           if scan.get("truncated") else "")
                        + (f"; {scan.get('reason')}"
                           if scan.get("reason") else "")
                        + ("; OCR checked"
                           if scan.get("ocr_checked")
                           else "; OCR unavailable/unchecked")
                        + ")")
            if result.get("recovered"):
                self._last_blocking_recovered = int(
                    getattr(self, "_last_blocking_recovered", 0)
                ) + len(result["recovered"])
                # A dismissal can reveal the next stale tab's
                # modal: settle again from here.
                settle_deadline = _time.monotonic() + max(
                    0.0, float(settle_s))
                fallback_tried = False
                host_wins = self._dialog_host_windows(
                    keep_name,
                    deadline=min(deadline,
                                 _time.monotonic() + 1.5))
            if _time.monotonic() >= settle_deadline or \
                    scans >= 4:
                return ""
            self._sleep(min(
                0.4, max(0.0, settle_deadline
                         - _time.monotonic())))

    def _close_stale_tabs(self, dismissed, missing_paths,
                          keep_name, keep_path):
        from pathlib import Path as _Path
        for missing in missing_paths:
            if self._jarvis_file(missing) is None:
                continue  # user tab: preserved
            name = _Path(missing.replace("\\", "/")).name
            if not name or name.lower() == keep_name:
                continue
            try:
                if _Path(missing).expanduser().is_file():
                    continue
            except OSError as exc:
                _record_error(self, "last_cleanup_error",
                              "_close_stale_tabs", exc)
                continue
            try:
                self._close_tab_by_name(name, keep_path=keep_path)
            except Exception as exc:
                self.last_recovery_error = (
                    "stale tab close failed: "
                    + _exc_note(exc))
        return dismissed

    def _find_save_dialog(self, top_win=None,
                          keep_name: str = ""):
        import time as _time
        deadline = _time.monotonic() + 1.2
        hosts = []
        if top_win is not None:
            hosts.append(top_win)
            # A save prompt may be a separate top-level window
            # from the same editor process, not embedded in
            # the host: include the other dialog hosts.
            for win in self._dialog_host_windows(
                    keep_name, deadline=deadline):
                if win is not top_win and \
                        self._wrapper_handle(win) != \
                        self._wrapper_handle(top_win):
                    hosts.append(win)
        for cand in self._dialog_candidates(
                top_wins=hosts or None,
                targeted=not hosts,
                keep_name=keep_name,
                stop_early=False,
                deadline=deadline):
            if cand["control_count"] > 200:
                continue
            if is_save_changes_dialog(
                    cand["title"], cand["texts"],
                    list(cand["buttons"])):
                return cand["title"] or "save changes dialog"
        return None

    def _file_tabs(self, win, deadline=None):
        import time as _time
        if deadline is None:
            deadline = _time.monotonic() + 1.0
        tabs = []
        for row in self._collect_controls(
                win, cap=400, deadline=deadline,
                priority_mode="tabs",
                prune_roles=frozenset(
                    {"tabitem", "tab item", "toolbar",
                     "titlebar", "statusbar"})):
            if row["role"] in ("tabitem", "tab item") \
                    and row["name"].strip():
                tabs.append((row["name"].strip(), row["ctrl"]))
        return tabs

    def _find_file_tab(self, filename: str, host_win=None,
                       budget_s: float = 2.0):
        """(window, tab_ctrl_or_None) for the tab/window showing
        ``filename``: exact tab name first, then a window title
        carrying the name. (None, None) when not open.

        One overall deadline bounds the whole lookup.  The old
        shape gave *each* of up to 16 top-level windows its own
        2s tab scan, and close/reopen called it repeatedly --
        that stacking, not the editor, was the ~100s reopen.
        When editor hosts exist only they are scanned (a file
        tab cannot live in a known non-editor window); the
        cheap OS title list remains the fallback proof."""
        import time as _time
        wanted = filename.lower()
        deadline = _time.monotonic() + max(0.2, float(budget_s))
        if host_win is not None:
            windows = [host_win]
        else:
            # Only likely editor hosts are materialised, by
            # handle, inside the same deadline: a file tab
            # cannot live in a known non-editor window, and
            # enumerating every top-level UIA window per
            # lookup was the reopen stall.
            windows = self._uia_windows(
                cap=6, deadline=deadline, targeted=True,
                keep_name=wanted)
            windows.sort(key=lambda w: self._window_tier(
                w, wanted))
        title_hit = (None, None)
        for win in windows:
            self._check_cancelled()
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                break
            slice_deadline = _time.monotonic() + min(
                1.0, remaining)
            for name, ctrl in self._file_tabs(
                    win, deadline=slice_deadline):
                if name.lower() == wanted or \
                        name.lower().startswith(wanted + " "):
                    return win, ctrl
            title = str(getattr(win, "_jarvis_title", "")
                        or getattr(win, "title", "") or "")
            if not title:
                try:
                    title = str(win.window_text() or "")
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_scan_error",
                                  "_find_file_tab", exc)
                    title = ""
            if wanted in title.lower() and title_hit[0] is None:
                title_hit = (win, None)
        # OS window list fallback (UIA tree unavailable): title
        # identity still proves the file window exists.
        if title_hit[0] is None and host_win is None:
            for info in self._windows():
                if wanted in str(getattr(info, "title", "")
                                 or "").lower():
                    return info, None
        return title_hit

    def _select_exact_file_tab(self, filename: str,
                               budget_s: float = 2.0):
        """Select the exact tab for ``filename`` and prove it.

        Returns (window, tab, selected).  A tabbed editor that
        receives a file launch does not always activate the
        new tab: the window title keeps naming the previously
        active document, which may be private.  The host is
        therefore only foregrounded *after* selection is
        verified by the window title naming this file (or the
        tab reporting itself selected); an unverified host is
        never brought forward, so an unrelated tab is never
        exposed to the user or to evidence capture."""
        import time as _time
        wanted = filename.lower()
        win, tab = self._find_file_tab(
            filename, budget_s=budget_s)
        if win is None:
            return None, None, False
        if tab is None:
            # Title already names the file: safe to foreground.
            self._record_target(win)
            return win, None, True
        self._click_control(tab, prefer_select=True)
        deadline = _time.monotonic() + max(
            0.3, min(2.0, float(budget_s)))
        while True:
            self._check_cancelled()
            for info in self._windows():
                if wanted in str(getattr(info, "title", "")
                                 or "").lower():
                    self._record_target(info)
                    return win, tab, True
            try:
                title = str(win.window_text() or "")
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_select_exact_file_tab", exc)
                title = ""
            if wanted in title.lower():
                self._record_target(win)
                return win, tab, True
            # UIA selection state, when exposed, is proof even
            # if the title has not repainted yet.
            try:
                iface = _safe_iface(
                    tab, "iface_selection_item")
                if iface is not None and \
                        iface.CurrentIsSelected:
                    self._record_target(win)
                    return win, tab, True
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_scan_error",
                              "_select_exact_file_tab", exc)
            if _time.monotonic() >= deadline:
                return win, tab, False
            self._sleep(0.08)

    def _close_tab_by_name(self, filename: str,
                           keep_path: str = "",
                           budget_s: float = 8.0,
                           known=None) -> bool:
        """Close the tab showing ``filename`` and verify it is
        gone, inside one wall-clock budget.  Raises
        (non-retryable) when unsaved changes block the close or
        the close cannot be verified in budget -- retrying the
        identical routine at the executor layer multiplied a
        modal-blocked close into a 180s stall.

        A modal can swallow the first close click entirely;
        dismissing it in the verify loop and then merely
        polling (the old loop) never re-issued the close, so
        the tab stayed and every poll paid another scan.  After
        a dismissal the close is re-attempted, bounded."""
        import time as _time
        deadline = _time.monotonic() + max(1.0, float(budget_s))
        if known is not None:
            win, tab = known
        else:
            win, tab = self._find_file_tab(
                filename,
                budget_s=min(2.0, float(budget_s)))
        if win is None:
            return False

        def attempt_close(win, tab):
            self._check_cancelled()
            if tab is not None:
                # Select the exact tab first so ctrl+w / its
                # close button acts on this file, never a
                # neighbour.
                self._click_control(tab)
                close_btn = None
                for ctrl in self._window_controls(tab, cap=50):
                    name, role = self._ctrl_name_role(ctrl)
                    if role.lower() == "button" and \
                            _norm_button(name) == "close":
                        close_btn = ctrl
                        break
                if close_btn is not None:
                    self._click_control(close_btn)
                else:
                    self._set_window(win, pinned=True)
                    self._focus_window(win)
                    self.press_key("ctrl+w")
            else:
                # No tab structure exposed: focus that window
                # and close its current document tab.
                if hasattr(win, "descendants"):
                    self._set_window(win, pinned=True)
                    self._focus_window(win)
                self.press_key("ctrl+w")

        def tab_gone():
            if tab is not None:
                # Host-only tab scan with a short slice: the
                # verify poll must not pay a full lookup
                # budget on every iteration.
                gone_win, _tab = self._find_file_tab(
                    filename, host_win=win, budget_s=0.8)
                return gone_win is None
            # Title-only identity: the cheap OS window list is
            # the verify, not another full UIA tab scan of
            # every top-level window per poll.
            wanted = filename.lower()
            return not any(
                wanted in str(getattr(info, "title", "")
                              or "").lower()
                for info in self._windows())

        attempt_close(win, tab)
        dismissals = 0
        recloses = 0
        for attempt in range(10):
            self._check_cancelled()
            if tab_gone():
                try:
                    self._ledger().mark_tab_closed(filename)
                except Exception as exc:
                    self.last_cleanup_error = (
                        "ledger mark-closed failed: "
                        + _exc_note(exc))
                return True
            if _time.monotonic() > deadline:
                break
            # Save prompt may be embedded in the host or a
            # separate top-level dialog window: targeted hosts
            # cover both without a full-desktop scan.  It
            # appears immediately after the close, so only the
            # first few polls pay for the check.
            save = self._find_save_dialog(
                top_win=win if tab is not None else None,
                keep_name=filename.lower()) \
                if attempt < 3 else None
            if save:
                exc = SurfaceUnavailable(
                    f"closing {filename} is blocked by an "
                    f"unsaved-changes dialog ({save}); not "
                    "discarding edits without the user")
                exc.retryable = False
                raise exc
            if dismissals < 2 and \
                    _time.monotonic() < deadline:
                dismissals += 1
                dismissed = self.dismiss_stale_file_dialogs(
                    keep_path=keep_path, budget_s=1.5)
                if dismissed and recloses < 2 and \
                        not tab_gone():
                    # The modal ate the first close; now that
                    # it is gone, actually close again.
                    recloses += 1
                    win2, tab2 = self._find_file_tab(
                        filename,
                        host_win=win if tab is not None
                        else None, budget_s=1.0)
                    if win2 is None:
                        return True
                    win, tab = win2, tab2
                    attempt_close(win, tab)
                    continue
            if attempt + 1 < 10:
                self._sleep(0.12)
        if tab_gone():
            return True
        exc = SurfaceUnavailable(
            f"closed the {filename} tab but it is still "
            "showing; close could not be verified within "
            f"{budget_s:g}s")
        exc.retryable = False
        raise exc

    def close_file_tab(self, path: str, *,
                       _dismiss_first: bool = True) -> bool:
        """Close the specific tab showing ``path`` (not the whole
        editor, not another tab), handling stale modals first.
        True when a tab/window was closed and verified gone,
        False when it was not open. Raises when unsaved changes
        block the close -- discarding is the user's call."""
        from pathlib import Path as _Path
        filename = _Path(str(path).replace("\\", "/")).name
        if _dismiss_first:
            self.dismiss_stale_file_dialogs(
                keep_path=path, budget_s=1.5)
        return self._close_tab_by_name(filename, keep_path=path)

    @_vision_evidence_command
    def close_and_reopen_file(self, path: str) -> str:
        """Close+reopen with end-state rescue: an error after
        the reopen was attempted (budget exceeded in a later
        phase, inconclusive modal scan, visual proof hiccup)
        must not be reported as failure when the exact file
        is in fact selected, foreground and unblocked --
        verify the end state first, consult pixels on the
        ambiguity, and only then error/recover."""
        from pathlib import Path as _Path
        raw = str(path or "").strip().strip("\"'")
        filename = _Path(raw.replace("\\", "/")).name
        self._reopen_attempted = False
        try:
            return self._close_and_reopen_file_inner(path)
        except TaskCancelled:
            raise
        except Exception as exc:
            if not getattr(self, "_reopen_attempted", False):
                raise
            verified, note = self._reopen_end_state(
                filename, raw)
            # Error + ambiguity: capture/OCR must run, not
            # counters=0 beside a rescued/errored reopen.
            rect = None
            for info in self._windows():
                if filename.lower() in str(
                        getattr(info, "title", "")
                        or "").lower():
                    r = self._info_rect_xyxy(info)
                    if r and r[2] > r[0] and r[0] > -30000:
                        rect = (int(r[0]), int(r[1]),
                                int(r[2] - r[0]),
                                int(r[3] - r[1]))
                    break
            self._vision_ambiguity(
                "open", filename,
                "reopen errored; verifying exact file end "
                f"state: {_exc_note(exc)}", rect=rect,
                local_only=bool(
                    getattr(self, "_vision_loop", None)
                    is not None
                    and self._vision_loop.ocr_available))
            if not verified:
                raise
            # The transient error is attempt history, not the
            # final read-back: it rides in the [attempts: ...]
            # bracket the verifier strips, so failure wording
            # from a hiccup that the conclusive end state
            # superseded cannot overturn the claim (recurring
            # T10 advisory: reopen end-state PASS, JARVIS
            # claimed error).
            diag = _exc_note(exc).replace("[", "(") \
                .replace("]", ")")
            return (f"evidence: reopened {filename} from "
                    f"{raw}; end state verified; {note} "
                    f"[attempts: transient verify error: "
                    f"{diag}]")

    def _editor_content_exact(self, win, raw) -> bool:
        """True only when a readable editor document/edit
        value equals the file on disk exactly (line-ending
        and final-newline normalisation only).  Unreadable
        value, unreadable disk, or different content are all
        not proof -- a same-named tab from another folder
        must never pass as this file."""
        from pathlib import Path as _Path
        try:
            disk = _Path(str(raw)).expanduser() \
                .read_bytes().decode("utf-8")
        except Exception:
            return False

        def norm(text):
            return str(text).replace("\r\n", "\n") \
                .replace("\r", "\n").rstrip("\n")

        if win is None or not hasattr(win, "descendants") \
                and not hasattr(win, "children"):
            return False
        import time as _time
        try:
            rows = self._collect_controls(
                win, cap=120,
                deadline=_time.monotonic() + 1.5)
        except Exception:
            return False
        for row in rows:
            _name, role = self._ctrl_name_role(row["ctrl"])
            if role.lower() not in ("document", "edit"):
                continue
            try:
                iface = row["ctrl"].iface_value
                value = str(iface.CurrentValue or "") \
                    if iface is not None else ""
            except Exception:
                continue
            if value and norm(value) == norm(disk):
                return True
            if not disk.strip() and not value.strip():
                return True
        return False

    def _reopen_end_state(self, filename, raw):
        """(verified, note): the conclusive bundle that may
        supersede a transient verify error -- exact tab
        selected, editor content exact against disk, and no
        blocking dialog found.  Anything less (tab not
        selected, content different/unreadable, a dialog
        actually showing) is not proven and never claimed.
        An inconclusive modal scan that found no dialog,
        beside exact selected content, is noted: a modal
        over this editor would block the selection/content
        read that just succeeded."""
        try:
            win, _tab, selected = self._select_exact_file_tab(
                filename, budget_s=2.0)
        except Exception as exc:
            return False, ("exact tab check failed: "
                           + _exc_note(exc))
        if win is None or not selected:
            return False, "exact tab not selected"
        if not self._editor_content_exact(win, raw):
            return False, ("editor content not proven exact "
                           "against disk")
        foreground = ""
        for info in self._windows():
            if filename.lower() in str(
                    getattr(info, "title", "") or "").lower():
                state = self._bring_hwnd_foreground(
                    int(getattr(info, "hwnd", 0) or 0),
                    attempts=3)
                if state == "foreground" or getattr(
                        info, "foreground", False):
                    foreground = "exact tab selected, foreground"
                    self._record_target(info)
                break
        if not foreground:
            foreground = "exact tab selected"
        try:
            blocking = self._blocking_dialog_after(
                raw, budget_s=3.0)
        except Exception as exc:
            blocking = ("could not verify (check raised: "
                        + _exc_note(exc) + ")")
        if blocking and not blocking.startswith(
                "could not verify"):
            return False, f"blocking dialog: {blocking}"
        note = (foreground + ", editor content exact "
                "against disk, no blocking dialog")
        if blocking:
            note = (foreground + ", editor content exact "
                    "against disk; modal scan inconclusive, "
                    "no dialog found")
        return True, note

    def _close_and_reopen_file_inner(self, path: str) -> str:
        """Close the file's tab, reopen the exact path, and prove
        the new tab/window shows it -- the general close+reopen
        routine.  Stale cannot-find modals from other tabs are
        dismissed (and their stale tabs closed) before and
        after; a modal still showing at the end is a failure,
        not evidence.  Content is checked against the file on
        disk and, when UIA exposes it, the editor value."""
        from pathlib import Path as _Path
        raw = str(path or "").strip().strip("\"'")
        target = _Path(raw).expanduser()
        if not target.is_file():
            record = self._jarvis_file(raw)
            if record is None or record.get("content") is None:
                exc = SurfaceUnavailable(
                    f"cannot reopen {raw}: file does not exist")
                exc.retryable = False
                raise exc
            # JARVIS created it this session: recreate the
            # exact content, never an empty placeholder.
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(record["content"],
                              encoding="utf-8", newline="")
            if target.read_bytes().decode("utf-8") != \
                    record["content"]:
                exc = SurfaceUnavailable(
                    f"recreated {raw} did not verify exactly")
                exc.retryable = False
                raise exc
        filename = target.name
        # Whole-routine bound: each phase is budgeted, and the
        # phase boundaries check the total so stacked budgets
        # cannot sum into a multi-minute stall.  Exceeding it
        # is an honest non-retryable error, never a hang.
        import time as _time
        routine_deadline = _time.monotonic() + 18.0

        def check_phase(phase):
            self._check_cancelled()
            if _time.monotonic() > routine_deadline:
                exc = SurfaceUnavailable(
                    f"close/reopen of {filename} exceeded its "
                    f"time budget before {phase}; stopping "
                    "instead of stalling")
                exc.retryable = False
                raise exc

        # Modal recovery at the START of reopen (direct
        # editor-host path inside dismiss), before tab close
        # can be eaten by a stale cannot-find modal.
        awareness_dismissed = 0
        recovery_notes = []
        try:
            awareness = self.desktop_awareness_pass(
                reason="reopen", keep_path=raw,
                budget_s=5.5)
            awareness_dismissed = int(
                (awareness or {}).get("dismissed") or 0)
        except TaskCancelled:
            raise
        except Exception as exc:
            recovery_notes.append(
                "pre-reopen awareness failed: "
                + _exc_note(exc))
        dismissed = self.dismiss_stale_file_dialogs(
            keep_path=raw, budget_s=4.5)
        # Awareness may have dismissed the stale modal before
        # this routine's own pass; evidence counts both.
        dismissed = list(dismissed) + \
            ["stale file dialog"] * awareness_dismissed
        check_phase("closing the tab")
        known_win, known_tab = self._find_file_tab(
            filename, budget_s=1.5)
        # Attribution identity before: which window/tab showed
        # the file, so the reopen delta is attributable to
        # this routine (tab verified gone, then exact tab
        # verified selected again), not a stale window that
        # was there all along.
        before_hwnd = self._wrapper_handle(known_win) \
            if known_win is not None else 0
        was_open = known_win is not None
        closed = self._close_tab_by_name(
            filename, keep_path=raw, budget_s=6.0,
            known=(known_win, known_tab)) \
            if known_win is not None else False
        if closed:
            # A perceptible, observable close before the reopen:
            # close+reopen in one blink is indistinguishable from
            # never closing, for the user watching and for any
            # independent observer attributing the delta.
            self._sleep(0.3)
        check_phase("reopening the file")
        # Again immediately before reopen: closing the tab can
        # surface the next stale tab's modal.
        try:
            self._editor_modal_recovery(
                keep_path=raw, phase="reopen-before-open",
                budget_s=3.5)
        except TaskCancelled:
            raise
        except Exception as exc:
            recovery_notes.append(
                "pre-open modal recovery failed: "
                + _exc_note(exc))
        self._reopen_attempted = True
        evidence = self.open(raw, _recover_dialogs=False)
        check_phase("verifying no modal blocks it")
        blocking = self._blocking_dialog_after(
            raw, budget_s=5.5)
        modal_note = ""
        if blocking and blocking.startswith("could not verify") \
                and int(getattr(
                    self, "_last_blocking_recovered", 0)) > 0:
            # The stale modal was dismissed and verified gone
            # during this check; only the final completeness
            # scan was inconclusive.  Exact file + handled
            # modal is done with that note, not an error.
            modal_note = ("; stale dialog dismissed and "
                          "verified gone, final modal scan "
                          "inconclusive")
            blocking = ""
        if blocking:
            exc = SurfaceUnavailable(
                f"reopened {filename} but {blocking}"
                if blocking.startswith("could not verify")
                else f"reopened {filename} but a stale file "
                     f"dialog is still showing over it: "
                     f"{blocking}")
            exc.retryable = False
            raise exc
        win, tab, selected = self._select_exact_file_tab(
            filename, budget_s=2.0)
        if win is None:
            exc = SurfaceUnavailable(
                f"reopened {filename} but no tab/window shows "
                "it afterwards")
            exc.retryable = False
            raise exc
        if not selected:
            exc = SurfaceUnavailable(
                f"reopened {filename} but its tab could not "
                "be selected; not foregrounding the editor "
                "while it shows another document")
            exc.retryable = False
            raise exc
        self._record_target(win)
        # The user asked to see it: bring the exact editor
        # window (tab already verified selected, so no other
        # document is exposed) to the foreground and verify.
        # A window left behind another app reads as "not
        # reopened" and makes visual evidence impossible.
        foreground_note = ""
        for _info in self._windows():
            if filename.lower() in str(
                    getattr(_info, "title", "") or "").lower():
                state = self._bring_hwnd_foreground(
                    int(getattr(_info, "hwnd", 0) or 0),
                    attempts=3)
                if state == "foreground" or getattr(
                        _info, "foreground", False):
                    foreground_note = "; brought to foreground"
                    self._record_target(_info)
                elif state == "background":
                    foreground_note = (
                        "; foreground not verified (another "
                        "window stayed in front)")
                break
        # Claimed only after the read below succeeds: the
        # old default asserted verified disk content even
        # when the read raised OSError and was swallowed.
        content_note = "disk content check unverified"
        try:
            disk = target.read_text(encoding="utf-8",
                                    errors="replace")
            content_note = "disk content verified"
            first = next((ln.strip() for ln in disk.splitlines()
                          if ln.strip()), "")
            if first and hasattr(win, "descendants"):
                for ctrl in [row["ctrl"] for row in
                             self._collect_controls(
                                 win, cap=120,
                                 deadline=_time.monotonic()
                                 + 1.5)]:
                    _name, role = self._ctrl_name_role(ctrl)
                    if role.lower() not in ("document", "edit"):
                        continue
                    value = ""
                    try:
                        iface = ctrl.iface_value
                        value = str(iface.CurrentValue or "") \
                            if iface is not None else ""
                    except Exception as exc:
                        if isinstance(exc, TaskCancelled):
                            raise
                        _record_error(self, "last_open_error",
                                      "_close_and_reopen_file_inner", exc)
                        value = ""
                    if first in value:
                        content_note = ("editor content verified "
                                        "against disk")
                        break
        except OSError as exc:
            content_note = ("disk content check failed: "
                            + _exc_note(exc))
        visual_note = self._vision_verify_editor(filename, win)
        attribution = (
            "close verified (exact tab gone), reopen "
            "verified (exact tab selected"
            + (f", window hwnd {before_hwnd}"
               if before_hwnd else "") + ")"
            if closed else
            "file was not open before; opened exact tab "
            "verified" if not was_open else
            "tab close not verified; exact tab selected "
            "after reopen")
        # Main segment = proven final state only.  Auxiliary
        # notes (visual proof hiccup, recovery failures,
        # inconclusive scans, the open step's own wording)
        # are attempt history in the bracket the verifier
        # strips: their failure wording must not overturn a
        # conclusive reopen (exact tab selected, no blocking
        # dialog) into a claimed error, and equally must not
        # dress an unproven state as done -- the main
        # segment above is what carries the claim.
        main_notes = []
        diag_notes = []
        if foreground_note == "; brought to foreground":
            main_notes.append("brought to foreground")
        elif foreground_note:
            diag_notes.append(foreground_note.strip("; "))
        if content_note in ("disk content verified",
                            "editor content verified "
                            "against disk"):
            main_notes.append(content_note)
        else:
            diag_notes.append(content_note)
        if modal_note:
            diag_notes.append(modal_note.strip("; "))
        if visual_note and ("visually verified" in visual_note
                            or "non-blank" in visual_note):
            main_notes.append(visual_note.strip("; "))
        elif visual_note:
            diag_notes.append(visual_note.strip("; "))
        if dismissed:
            main_notes.append(
                f"dismissed {len(dismissed)} stale "
                "file dialog(s)")
        diag_notes.extend(recovery_notes)
        if evidence:
            diag_notes.append(str(evidence))
        diag = "; ".join(
            d.replace("[", "(").replace("]", ")")
            for d in diag_notes if d)
        return (f"evidence: {'closed tab and ' if closed else ''}"
                f"reopened {filename} from {raw}; {attribution}"
                + (", " + ", ".join(main_notes)
                   if main_notes else "")
                + (f" [attempts: {diag}]" if diag else ""))


    def _vision_verify_editor(self, filename, win) -> str:
        """Visual proof the exact editor window is actually
        visible (non-blank crop), with bounded foreground
        retakes.  The exact editor is brought foreground
        BEFORE the first capture and the crop rect is
        refreshed from the OS window list on every retake:
        capturing a background/minimised editor's stale rect
        yields a black crop that proves nothing and reads as
        failure.  Structured exact-file proof already stands;
        this adds/qualifies visual evidence.  OCR counts as a
        reader; capture alone still distinguishes blank from
        non-blank.  Privacy: crop is the editor window only."""
        loop = getattr(self, "_vision_loop", None)
        if loop is None or not (
                loop.reader_available
                or loop.capture_available):
            return ""
        from friday.human.vision_loop import Expectation
        self._vision_begin()
        # Foreground the EXACT tab before any capture: select
        # it (verified) first, so the crop can never be a
        # neighbour document the host happened to show.
        try:
            _w, _t, _sel = self._select_exact_file_tab(
                filename, budget_s=2.0)
            if _w is not None and not _sel:
                return ("; editor visual proof skipped: exact "
                        "tab not verified selected, not "
                        "capturing a neighbour document "
                        "(structured exact-file proof stands)")
        except TaskCancelled:
            raise
        except Exception as exc:
            # Selection unverified: capturing now could
            # expose a neighbour document.  Skip visual
            # proof (structured proof stands), named.
            return ("; editor visual proof skipped: exact "
                    "tab selection check failed ("
                    + _exc_note(exc) + "), not capturing a "
                    "neighbour document (structured "
                    "exact-file proof stands)")
        # Neighbour tab rects are redaction bounds.  With a
        # local OCR reader the crop is local-only (document
        # content never leaves); without one, the vision
        # fallback below declares neighbour responsibility
        # explicitly (exact tab verified selected above,
        # crop bounded to that editor window, tab rects
        # redacted, OCR secret rows still blacked by the
        # vision loop) instead of relying on the old
        # implicit whole-window send.
        tab_bounds = []
        try:
            if win is not None and hasattr(win, "children"):
                for row in self._collect_controls(
                        win, cap=200,
                        prune_roles=self._DIALOG_PRUNE_ROLES):
                    if row["role"] in ("tabitem", "tab item"):
                        rect = self._element_rect(row["ctrl"])
                        if rect:
                            tab_bounds.append((
                                rect[0], rect[1],
                                rect[2] - rect[0],
                                rect[3] - rect[1]))
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_vision_error",
                          "_vision_verify_editor", exc)
            tab_bounds = []

        def bring_forward():
            for info in self._windows():
                if filename.lower() in str(
                        getattr(info, "title", "")
                        or "").lower():
                    state = self._bring_hwnd_foreground(
                        int(getattr(info, "hwnd", 0) or 0),
                        attempts=3)
                    brought = state == "foreground" or bool(
                        getattr(info, "foreground", False))
                    if brought:
                        self._record_target(info)
                    rect = self._info_rect_xyxy(info)
                    if rect and rect[2] > rect[0] and \
                            rect[3] > rect[1] and \
                            rect[0] > -30000:
                        return brought, (
                            int(rect[0]), int(rect[1]),
                            int(rect[2] - rect[0]),
                            int(rect[3] - rect[1]))
                    return brought, None
            return False, None

        last_reason = ""
        for attempt in range(4):
            _brought, rect = bring_forward()
            if rect is None:
                rect = self._window_rect_tuple(win)
            if rect is not None and (rect[0] <= -30000
                                     or rect[1] <= -30000):
                rect = None  # minimised sentinel, not a crop
            if attempt:
                self._sleep(0.4)
            decision = self._vision_gate_after(
                Expectation(
                    action="open", label=filename,
                    consequential=True, window_rect=rect,
                    target_bounds=rect,
                    after=f"the editor showing {filename} is "
                          "visible and not blank",
                    sensitive_bounds=tuple(tab_bounds),
                    local_only=bool(loop.ocr_available),
                    neighbours_safe=not loop.ocr_available),
                structured_ok=None,
                structured_reason="editor reopened; visual "
                "foreground proof requested",
                observed_label=filename)
            if decision is not None and decision.ok:
                return ("; editor visually verified visible "
                        f"({decision.reason})")
            if decision is not None:
                last_reason = decision.reason
                if not decision.blank and \
                        decision.captures and \
                        not loop.reader_available:
                    return ("; editor crop non-blank; no "
                            "OCR/vision reader to confirm "
                            "content (structured exact-file "
                            "proof stands)")
        return ("; editor visual proof unverified after "
                "bounded foreground retakes"
                + (f" ({last_reason})" if last_reason else "")
                + " (structured exact-file proof stands)")

    # -- media / volume -------------------------------------------------
    @_vision_evidence_command
    def media_control(self, action: str, text: str = "") -> str:
        """GSMTC transport with playback read-back; Spotify
        search-and-play by query; media keys as fallback when no
        GSMTC session manager is available on the real desktop
        (the fallback verifies via GSMTC when it can and says
        ``unverified`` when it cannot, so the operator then
        demands an observable surface change instead)."""
        audio = self._audio_backend()
        if action != "now_playing":
            self._vision_begin()
            try:
                self.desktop_awareness_pass(
                    reason="media", budget_s=4.0)
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(self, "last_media_surface_error",
                              "media_control", exc)
        if action == "spotify_search_play":
            return self._spotify_search_play(audio, text)
        if action not in ("play", "pause", "next", "previous",
                          "now_playing", "seek_back",
                          "seek_forward", "seek_to"):
            raise SurfaceUnavailable(
                f"unknown media action {action!r}")
        if action in ("seek_back", "seek_forward", "seek_to"):
            # GSMTC relative seek with timeline read-back in
            # the audio backend; text carries the seconds.
            return audio.media(action, prefer_app="", text=text)
        before = self._safe_now_playing(audio, prefer_app="")
        if action in ("next", "previous", "play", "pause"):
            # Leftover overlay from an earlier command (flag
            # lost across commands): detect+close before the
            # transport action so the settled surface, not a
            # stale search overlay, is what verifies visually.
            # Only when the media app window exists; a stuck
            # overlay does not block GSMTC transport.
            overlay_note = ""
            try:
                if self._spotify_window_candidates():
                    self._last_overlay_detected = False
                    was_open = bool(getattr(
                        self, "_spotify_quick_search_open",
                        False))
                    closed = self._ensure_quick_search_closed(
                        detect=True)
                    if was_open or getattr(
                            self, "_last_overlay_detected",
                            False) or not closed:
                        overlay_note = (
                            "; quick-search overlay closed"
                            if closed else
                            "; quick-search overlay remained "
                            "open after bounded close recovery "
                            "(overlay close not verified)")
            except TaskCancelled:
                raise
            except Exception as exc:
                overlay_note = (
                    "; quick-search overlay check failed ("
                    + _exc_note(exc)
                    + "); overlay state unverified")
                self.last_overlay_error = overlay_note
            if overlay_note:
                # Close may have disturbed playback: the
                # before-identity must be the settled one.
                before = self._safe_now_playing(
                    audio, prefer_app="") or before
            # Settled-claim anchor is captured pre-command:
            # remembered/genuine state is overwritten by the
            # command's own read-backs, so computing it after
            # would anchor on the landing (or another
            # session) instead of the track meant.
            claim_anchor = self._claim_anchor(action, before) \
                if action in ("next", "previous", "play") \
                else None
            try:
                if action in ("next", "previous"):
                    result = self._media_skip(
                        audio, action, before)
                else:
                    result = self._media_transport(
                        audio, action, before)
            except TaskCancelled:
                # Cleanup still runs; cancellation itself is
                # never converted into a result or an error
                # about the overlay.
                self._ensure_quick_search_closed(detect=True)
                raise
            except SurfaceUnavailable as exc:
                # An errored media command must not leave a
                # quick-search overlay covering the surface
                # for the next command / visual check --
                # detect included, the flag alone missed the
                # leftover that failed overlay74 T03 visually.
                try:
                    self._last_overlay_detected = False
                    closed = self._ensure_quick_search_closed(
                        detect=True)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_media_surface_error",
                                  "media_control", exc)
                    closed = False
                if getattr(self, "_spotify_quick_search_open",
                           False) or getattr(
                               self, "_last_overlay_detected",
                               False) or not closed:
                    note = ("; quick-search overlay closed"
                            if closed else
                            "; quick-search overlay remained "
                            "open after bounded close recovery")
                    if note.strip("; ") not in str(exc):
                        wrapped = SurfaceUnavailable(
                            f"{_exc_note(exc)}{note}")
                        wrapped.retryable = getattr(
                            exc, "retryable", True)
                        raise wrapped from exc
                raise
            try:
                self._last_overlay_detected = False
                closed = self._ensure_quick_search_closed(
                    detect=True)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "media_control", exc)
                closed = False
            if getattr(self, "_spotify_quick_search_open",
                       False) or getattr(
                           self, "_last_overlay_detected",
                           False) or not closed:
                if closed:
                    result = result + \
                        "; quick-search overlay closed"
                elif action == "pause":
                    # Paused proof stands on its own; an
                    # overlay cosmetic must not read as a
                    # failure report beside it.
                    result = result + (
                        "; quick-search overlay remained "
                        "open after bounded close recovery")
                else:
                    result = result + (
                        "; quick-search overlay remained "
                        "open after bounded close recovery "
                        "(overlay close not verified)")
            elif overlay_note and (
                    "remained open" in overlay_note
                    or "unverified" in overlay_note):
                result = result + (
                    overlay_note.replace(
                        "unverified", "unconfirmed")
                    if action == "pause" else overlay_note)
            if action in ("next", "previous", "play"):
                result = self._settled_claim_gate(
                    audio, action, before, result,
                    anchor=claim_anchor)
            return result
        # now_playing: read-only, current session.
        try:
            return audio.media(action, prefer_app="")
        except Exception:
            if self._audio_injected:
                raise
            raise

    def _claim_anchor(self, action, before):
        """Genuine track a next/resume claim is measured
        from, captured before the command runs (see
        _settled_claim_gate).  None when no genuine anchor
        exists -- resuming non-track content the user was
        hearing is not gated."""
        if action == "play":
            # Mirror resume target selection: a remembered
            # paused genuine track is the target even when
            # the generic pre-command read named another
            # session -- gating on that other session would
            # sample (and nudge) the wrong playback.
            anchor = before if self._media_genuine_track(
                before) else None
            remembered = self._remembered_media()
            if self._media_genuine_track(remembered) and \
                    not remembered.playing and (
                        anchor is None or
                        (remembered.title,
                         remembered.artist or "") !=
                        (anchor.title, anchor.artist or "")):
                anchor = remembered
            return anchor
        anchor = before if self._media_genuine_track(
            before) else None
        if anchor is None and before is not None and (
                getattr(before, "title", "") or "").strip():
            anchor = self._genuine_anchor_for(before)
        if anchor is None:
            remembered = self._remembered_media()
            if self._media_genuine_track(remembered):
                anchor = remembered
        return anchor

    def _settled_claim_gate(self, audio, action, before,
                            result, anchor=None) -> str:
        """Last gate before a next/resume claim leaves.

        The skip/resume proof samples can be honestly genuine
        and still not be the end state: an insertion break is
        often inserted *after* the successor track first
        reports (identity flip-flop while the break loads, or
        a delayed break interrupting the new track), and the
        foreground/overlay work after the proof takes seconds
        of its own.  Claiming done then leaves a placeholder
        advertisement (dash title, no artist, ad-length,
        playing) as the visible end state -- PC smoke T03
        claimed skips=1 over exactly that, and the real track
        only surfaced after the break finished by itself.

        So the claim is settled on fresh samples: spaced
        genuine acceptable samples, or -- when an insertion /
        non-track / same-song version is what is actually
        playing -- a bounded escape (wait the break out
        through the app's own controls for its known length,
        else change context through the app UI, else skip
        past it) until a real changed track is playing AND
        advancing.  Exhaustion pauses the insertion and
        errors honestly; it never returns the earlier proof
        over a placeholder.  Resuming non-track content the
        user was hearing (no genuine anchor) is not gated:
        that playback is the requested end state."""
        if anchor is None:
            anchor = self._claim_anchor(action, before)
        if anchor is None:
            return result
        prefer = str(getattr(anchor, "source_app", "")
                     or "").lower()
        # Changed-track judgement at the gate needs the
        # pre-command genuine identity itself: a remembered /
        # genuine anchor read after the skip may already have
        # been updated to the landing, and same-song version
        # escape upstream is not re-litigated here.  Only a
        # post-escape landing is re-judged for change, and
        # only against that trustworthy anchor.
        anchor_trustworthy = bool(
            action in ("next", "previous")
            and self._media_genuine_track(before)
            and anchor is before)
        notes = []
        escaped = False
        ad_waits = 0
        presses = 0
        nudges = 0
        context_tried = False
        ad_counters_reset = False
        deadline = self._clock() + 180.0
        last = None

        def acceptable(media):
            if media is None or not (
                    getattr(media, "title", "") or "").strip():
                return False
            if self._media_insertion_reason(
                    media, previous=anchor):
                return False
            if escaped and anchor_trustworthy and \
                    self._same_base_song(anchor, media):
                return False
            return self._media_genuine_track(media)

        def fail(media, why):
            self._pause_insertion_landing(
                audio, prefer_app=prefer, previous=anchor,
                notes=notes)
            state = "no playback reported"
            if media is not None and (
                    getattr(media, "title", "") or "").strip():
                state = (
                    f"still {media.title} by {media.artist} "
                    f"({'playing' if media.playing else 'paused'})")
            raise SurfaceUnavailable(
                f"{action} landed on insertion/non-track "
                f"playback and no real track was verified "
                f"after bounded escape ({why}); {state}; "
                f"not claiming "
                f"{'next track' if action != 'play' else 'resume'}"
                f"; attempts: {'; '.join(notes)}")

        def success(media):
            # Escape history is diagnostics in the attempts
            # bracket (stripped before downstream judging);
            # the final segment itself is only the proven
            # end state.
            return (result + "; final playback playing: "
                    f"{media.title} by {media.artist} "
                    "(settled read-back after insertion "
                    "escape)"
                    + self._attempts_diagnostic(notes))

        while self._clock() < deadline:
            self._check_cancelled()
            media = None
            for _poll in range(8):
                media = self._safe_now_playing(
                    audio, prefer_app=prefer)
                if media is not None and (
                        media.title or "").strip():
                    break
                self._sleep(0.25)
            if media is None or not (media.title or "").strip():
                if not escaped:
                    # Blank transient read-back contradicts
                    # nothing; the structured proof stands.
                    return result
                fail(last, "playback disappeared during "
                           "insertion escape")
            last = media
            if acceptable(media) and media.playing:
                # Settled second sample: the insertion that
                # replaces a transient genuine report lands
                # inside this window, not after the claim.
                first_pos = self._finite_number(
                    getattr(media, "position_s", None))
                # Spaced settled samples, not one: a delayed
                # break can replace the successor a second
                # or more after it first reports, and a
                # single quick re-read claims over it.
                again = media
                settled = True
                for _settle in range(2 if not escaped else 1):
                    self._sleep(0.55)
                    again = self._safe_now_playing(
                        audio, prefer_app=prefer)
                    if again is None or not (
                            again.title or "").strip():
                        if not escaped:
                            return result
                        settled = False
                        break
                    last = again
                    if not acceptable(again) or \
                            not again.playing:
                        settled = False
                        break
                if not settled:
                    continue
                if not escaped:
                    return result
                # After an escape the end state is proven
                # fresh: playing AND advancing (wrap / end /
                # no-timeline two-sample shapes count), never
                # the pre-insertion proof recycled.
                pos = self._finite_number(
                    getattr(again, "position_s", None))
                if first_pos is None or pos is None:
                    return success(again)
                duration = self._finite_number(
                    getattr(again, "duration_s", None))
                if pos > first_pos + 0.15 or \
                        pos < first_pos - 2 or (
                            duration and pos >=
                            float(duration) - 1.5):
                    return success(again)
                # Genuine but frozen after the escape: poll
                # boundedly for movement (coarse timelines
                # move in steps), nudge once, then error --
                # a frozen flag is not advancing proof.
                frozen_deadline = self._clock() + 4.0
                moved = None
                while self._clock() < frozen_deadline:
                    self._sleep(0.4)
                    current = self._safe_now_playing(
                        audio, prefer_app=prefer)
                    if current is None or not (
                            current.title or "").strip():
                        continue
                    last = current
                    if not acceptable(current) or \
                            not current.playing:
                        moved = current
                        break
                    now_pos = self._finite_number(
                        getattr(current, "position_s", None))
                    if now_pos is not None and (
                            now_pos > first_pos + 0.15 or
                            now_pos < first_pos - 2):
                        moved = current
                        break
                if moved is not None and acceptable(moved) \
                        and moved.playing:
                    return success(moved)
                if moved is not None:
                    continue
                if nudges < 1:
                    nudges += 1
                    notes.append(
                        "genuine track frozen after escape; "
                        "resume nudge")
                    try:
                        audio.media("play", prefer_app=prefer)
                    except Exception as exc:
                        notes.append(
                            "resume nudge: "
                            + _exc_note(exc))
                    continue
                fail(last, "genuine track position frozen "
                           "after insertion escape")
            if acceptable(media) and not media.playing:
                if nudges < 2:
                    nudges += 1
                    escaped = True
                    notes.append(
                        f"genuine track paused at final "
                        f"read-back ({media.title} by "
                        f"{media.artist}); resuming it")
                    try:
                        audio.media("play", prefer_app=prefer)
                    except Exception as exc:
                        notes.append(
                            "resume: " + _exc_note(exc))
                    self._sleep(0.4)
                    continue
                fail(media, "genuine track stayed paused")
            # Insertion / non-track / same-song version is
            # the real end state: escape it, bounded.
            escaped = True
            reason = self._media_insertion_reason(
                media, previous=anchor) or (
                    "same-song version" if action in (
                        "next", "previous") else "non-track")
            notes.append(
                f"final read-back landed on {reason} "
                f"({media.title} by {media.artist}); "
                "escaping before claiming done")
            ad_reason = self._media_ad_reason(
                media, previous=anchor)
            if ad_reason and ad_waits < 3:
                ad_waits += 1
                if not ad_counters_reset:
                    ad_counters_reset = True
                    self._spotify_ad_episodes = 0
                    self._spotify_ad_intervened = False
                    self._spotify_ad_timed_out = False
                    self._spotify_ad_note = ""
                    self._spotify_deadline_extended = None
                # Wait through its known length via the
                # app's own controls; a frozen placeholder
                # timeline is waited out, not re-pressed.
                self._wait_out_ad(
                    audio, "", media, self._clock() + 75.0,
                    previous=anchor)
                continue
            if action == "next" and not context_tried and (
                    not prefer or "spotify" in prefer):
                context_tried = True
                try:
                    jumped, jump_note = \
                        self._spotify_queue_jump(
                            audio, action, anchor,
                            self._clock() + 45.0, phase=1)
                except TaskCancelled:
                    raise
                except Exception as exc:
                    jumped, jump_note = None, _exc_note(exc)
                notes.append(
                    f"context escape: {jump_note}")
                if jumped is not None:
                    continue
                # Context proved nothing: fall through to
                # a bounded skip past the landing.
            if presses < 3:
                presses += 1
                try:
                    audio.media(
                        action if action in (
                            "next", "previous") else "next",
                        prefer_app=prefer)
                except Exception as exc:
                    notes.append(
                        "escape skip: " + _exc_note(exc))
                self._sleep(0.5)
                continue
            if ad_reason and ad_waits < 4:
                ad_waits += 1
                self._wait_out_ad(
                    audio, "", media, self._clock() + 75.0,
                    previous=anchor)
                continue
            fail(media, reason)
        fail(last, "settled-claim bound exhausted")

    @classmethod
    def _transport_identity_ok(cls, before, media, action,
                               elapsed_s: float = 0.0):
        """Read-back is the track the command meant: same
        title+artist, or (resume at end-of-track) the queue
        legitimately advanced/wrapped while playing.  A
        different mid-track identity playing after "resume"
        is a different session that got resumed -- never
        proof the paused track resumed.  ``elapsed_s`` is
        time since the pre-command sample was taken: a track
        with 45s left at sampling legitimately ends during a
        slow verification ladder, and judging that transition
        against a fixed near-end window rejected the resume,
        then kept pressing transport controls at the new
        track.  The transition must still be a real track,
        never an advertisement landing."""
        if media is None or not (
                getattr(media, "title", "") or "").strip():
            return False
        if before is None or not (
                getattr(before, "title", "") or "").strip():
            return True
        def key(m):
            return (" ".join(cls._norm_words(m.title)),
                    " ".join(cls._norm_words(
                        getattr(m, "artist", "") or "")))
        if key(before) == key(media):
            return True
        if action == "pause":
            # A different paused identity is not proof the
            # intended track paused; another session may have
            # been paused, or the queue moved on.
            return False
        if cls._media_ad_reason(media, previous=before):
            return False
        if cls._media_non_track_reason(media) and not \
                cls._media_non_track_reason(before):
            # Queue advanced from a genuine track onto an
            # episode/show item: not the resumed track and
            # not its legitimate successor.
            return False
        pos = cls._finite_number(
            getattr(before, "position_s", None))
        dur = cls._finite_number(
            getattr(before, "duration_s", None))
        elapsed = cls._finite_number(elapsed_s)
        elapsed = min(600.0, max(0.0, elapsed)) \
            if elapsed is not None else 0.0
        return bool(media.playing and pos is not None
                    and dur is not None and dur > 0
                    and 0 <= pos <= dur + 5
                    and dur - pos <= 20 + elapsed)

    @staticmethod
    def _attempts_diagnostic(notes) -> str:
        """Earlier ladder rungs as history, not as a second
        verdict beside the verified end state.

        The raw notes quote states that no longer hold
        ("still playing", "playback paused", an exception
        naming the opposite state); left verbatim beside
        "evidence: playback paused: X (verified)" they were
        re-read downstream as the final state and turned a
        verified pause/resume into a non-idempotent error.
        Past-tense them and drop failure-report wording,
        keeping what was tried and why it did not land."""
        summary = "; ".join(str(n) for n in notes or [])[:1600]
        replacements = {
            "playback playing": "playback was playing then",
            "playback paused": "playback was paused then",
            "still playing": "remained playing then",
            "still paused": "remained paused then",
            "unverified": "unconfirmed",
            "error:": "cause:",
            "failed": "did not land",
            "failure": "non-landing",
        }
        # Single pass, longest first: replacement text must
        # never be rescanned for the phrase it replaced.
        pattern = re.compile(
            "|".join(re.escape(old) for old in sorted(
                replacements, key=len, reverse=True)),
            re.IGNORECASE)
        summary = pattern.sub(
            lambda match: replacements[
                match.group(0).lower()], summary)
        return f" [attempts: {summary}]" if summary else ""

    def _final_transport_proof(self, audio, action, media,
                               prefer_app="",
                               reject_insertion=False):
        """(proven, note, final_media): the last read-back
        decides pause/resume, not the attempt history.

        Proven means the requested flag AND its timeline
        shape: paused with the position frozen across
        samples, or playing with the position advancing
        (wrap/restart, queue successor, or at end-of-track
        all count).  No reported timeline leaves the flag
        proof standing (proven, note says so).  A wrong
        flag, a frozen playing position, or a paused flag
        whose position keeps advancing is not proven --
        the caller errors honestly instead of claiming the
        end state, however many earlier rungs were tried.
        ``media`` may be the just-verified sample; fresh
        samples are read here so the proof is final."""
        want_playing = action == "play"
        first = self._safe_now_playing(
            audio, prefer_app=prefer_app)
        if first is None or not (
                getattr(first, "title", "") or "").strip():
            # No titled final sample: the caller's own
            # verified sample / backend proof stands; this
            # check neither confirms nor contradicts it.
            return True, "", media
        if bool(first.playing) != want_playing:
            return False, (
                f"final read-back still "
                f"{'playing' if first.playing else 'paused'}: "
                f"{self._pause_label(first)}"), first
        if want_playing and reject_insertion and \
                self._media_insertion_reason(
                    first, previous=media):
            # A placeholder/non-track insertion advancing
            # under its own identity is not the resumed
            # track, however clean its timeline shape is:
            # same-identity samples never reached the
            # identity-change insertion check below.
            return False, (
                "final read-back landed on insertion "
                f"playback: {self._pause_label(first)}"), first
        first_pos = self._finite_number(
            getattr(first, "position_s", None))
        if first_pos is None:
            return True, (
                f"{'playing' if want_playing else 'paused'} "
                "state verified in final read-back "
                "(no timeline reported)"), first
        last = first
        for _attempt in range(10):
            self._sleep(0.35)
            current = self._safe_now_playing(
                audio, prefer_app=prefer_app)
            if current is None or not (
                    getattr(current, "title", "")
                    or "").strip():
                continue
            last = current
            if bool(current.playing) != want_playing:
                return False, (
                    f"final read-back still "
                    f"{'playing' if current.playing else 'paused'}"
                    f": {self._pause_label(current)}"), current
            if want_playing and reject_insertion and \
                    self._media_insertion_reason(
                        current, previous=media):
                return False, (
                    "final read-back landed on insertion "
                    f"playback: {self._pause_label(current)}"
                ), current
            pos = self._finite_number(
                getattr(current, "position_s", None))
            if pos is None:
                continue
            same = self._media_key(current) == \
                self._media_key(first)
            if not want_playing:
                if same and pos > first_pos + 0.5:
                    return False, (
                        "final read-back paused flag but "
                        f"position advancing ({first_pos:.0f}s "
                        f"-> {pos:.0f}s): "
                        f"{self._pause_label(current)}"), current
                if same:
                    return True, (
                        "paused and position frozen in final "
                        f"read-back ({pos:.0f}s)"), current
                # Identity changed to another paused item:
                # pause-any is still satisfied, judged on
                # the new item's own frozen sample next.
                first, first_pos = current, pos
                continue
            if not same:
                if self._media_insertion_reason(
                        current, previous=first):
                    return False, (
                        "final read-back landed on insertion "
                        f"playback: {self._pause_label(current)}"
                    ), current
                return True, (
                    "playing and queue advanced in final "
                    f"read-back to {self._pause_label(current)}"
                ), current
            if pos > first_pos + 0.15:
                return True, (
                    "playing and advancing in final read-back "
                    f"({first_pos:.0f}s -> {pos:.0f}s)"), current
            if pos < first_pos - 2:
                return True, (
                    "playing, position wrapped/restarted in "
                    f"final read-back ({first_pos:.0f}s -> "
                    f"{pos:.0f}s)"), current
            duration = self._finite_number(
                getattr(current, "duration_s", None))
            if duration and pos >= float(duration) - 1.5:
                return True, (
                    "playing at end of track in final "
                    f"read-back ({pos:.0f}s/"
                    f"{float(duration):.0f}s)"), current
        if want_playing:
            return False, (
                "final read-back playing flag but position "
                f"frozen at {first_pos:.0f}s across bounded "
                f"samples: {self._pause_label(last)}"), last
        # Paused samples never produced a comparable second
        # position (identity kept changing / timeline
        # glitches) and never showed advancement: the flag
        # proof stands, unconfirmed by timeline.
        return True, (
            "paused state verified in final read-back "
            "(timeline unconfirmed)"), last

    @staticmethod
    def _pause_label(media) -> str:
        if media is None:
            return "no media session playing"
        title = str(getattr(media, "title", "") or "").strip()
        artist = str(getattr(media, "artist", "") or "").strip()
        source = str(
            getattr(media, "source_app", "") or "").strip()
        kind = str(
            getattr(media, "playback_type", "") or "").strip()
        if title and artist:
            return f"{title} by {artist}"
        if title:
            return title
        detail = ", ".join(
            part for part in (kind, source) if part)
        return ("untitled session"
                + (f" ({detail})" if detail else ""))

    @classmethod
    def _pause_key(cls, media):
        if media is None:
            return None
        duration = cls._finite_number(
            getattr(media, "duration_s", None))
        return (
            str(getattr(media, "source_app", "") or "")
            .strip().lower(),
            str(getattr(media, "title", "") or "").strip().lower(),
            str(getattr(media, "artist", "") or "").strip().lower(),
            str(getattr(media, "album", "") or "").strip().lower(),
            str(getattr(media, "playback_type", "") or "")
            .strip().lower(),
            round(duration, 1) if duration is not None else None)

    def _poll_pause_state(self, audio, target):
        """(media, kind): kind is paused / changed / same /
        unknown.  Generic read-back on purpose: the backend
        surfaces a playing session first, so a paused generic
        read is proof nothing enumerated is still playing,
        whatever its title, source or playback type.  A
        different playing identity is not failure and not
        success -- it is the next item pause-any must pause.
        """
        last = None
        for attempt in range(6):
            if attempt:
                self._sleep(0.2)
            media = self._safe_now_playing(
                audio, prefer_app="")
            if media is None:
                continue
            last = media
            if not media.playing:
                return media, "paused"
            if target is None or not getattr(
                    target, "playing", False):
                return media, "same"
            if self._pause_key(media) != self._pause_key(target):
                return media, "changed"
        if last is None:
            return None, "unknown"
        return last, "same"

    def _media_pause_any(self, audio, before) -> str:
        """Pause whatever is playing, verified generically.

        Bounded rounds cover several sessions and identity
        changes (an advertisement ending onto a track, a
        second app still playing behind the first).  Each
        round's ladder is GSMTC pause on the playing
        session's own source -> that app's own exact Pause
        control (foreground, pointer-free invoke first) ->
        GSMTC retry once foreground -> the play/pause media
        key, sent only after a fresh read proves something
        is still playing (title or no title), so it can
        never restart an already-paused session.  A paused
        or empty read-back at any point is success; a
        still-playing read-back after the ladder is an
        honest error naming the item and every attempt.
        """
        notes = []
        paused_labels = []
        current = before
        fallback_safe_cause = None
        app_clicked_unknown = False

        def finish(media, how):
            # Final read-back decides: paused + frozen is
            # success however earlier rungs read; a final
            # playing / advancing sample is an honest error,
            # never evidence beside attempt diagnostics.
            # Proven-no-session endings have no final sample
            # to judge and keep their own proof.
            final_note = ""
            if media is not None and "no media session" \
                    not in how and "session ended" not in how:
                proven, final_note, final_media = \
                    self._final_transport_proof(
                        audio, "pause", media, prefer_app="")
                if not proven:
                    raise SurfaceUnavailable(
                        "pause could not be verified: "
                        f"{final_note}; attempts: "
                        f"{'; '.join(notes)}")
                if final_media is not None and (
                        getattr(final_media, "title", "")
                        or "").strip():
                    media = final_media
            label = self._pause_label(media)
            foreground = ""
            if media is not None and (
                    (getattr(media, "title", "") or "").strip()
                    or (getattr(media, "source_app", "")
                        or "").strip()):
                try:
                    foreground = self._foreground_media_final(
                        media, "pause")
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(
                        self, "last_media_surface_error",
                        "_media_pause_any", exc)
                    foreground = (
                        "; media window foreground check did "
                        "not complete (structured playback "
                        "proof stands)")
            result = (f"evidence: playback paused: {label} "
                      f"({how}"
                      + (f"; {final_note}" if final_note
                         else "") + ")")
            extra = [item for item in paused_labels
                     if item != label]
            if extra:
                result += "; also paused: " + ", ".join(extra)
            if foreground:
                result += foreground
            result += self._attempts_diagnostic(notes)
            return result

        for _round in range(5):
            self._check_cancelled()
            if current is not None and not current.playing:
                how = ("already in requested state, verified "
                       "on current session"
                       if not paused_labels else
                       "media session verified")
                return finish(current, how)
            target = current
            if target is not None and target.playing:
                # Confirm the playing item on its own
                # session: the generic read may name a
                # session Windows has since moved away from,
                # and every attempt must aim at the source
                # that is actually playing.
                source = str(
                    getattr(target, "source_app", "")
                    or "").strip().lower()
                if source:
                    pinned = self._safe_now_playing(
                        audio, prefer_app=source)
                    if pinned is not None and pinned.playing:
                        target = pinned
            progressed = False
            for stage in ("media session", "app pause control",
                          "media session retry after foreground",
                          "media key"):
                self._check_cancelled()
                if stage == "media key":
                    # A toggle is only ever sent against a
                    # fresh playing proof, titled or not.
                    fresh = self._safe_now_playing(
                        audio, prefer_app="")
                    if fresh is not None and not fresh.playing:
                        current = fresh
                        progressed = True
                        break
                    if fresh is None and \
                            fallback_safe_cause is not None and \
                            not app_clicked_unknown:
                        # GSMTC manager itself unavailable
                        # (marked fallback-safe): the media
                        # key is the established route, and
                        # its result is reported unverified
                        # for the operator to judge by surface
                        # change -- never claimed paused.
                        pass
                    elif fresh is None or not fresh.playing:
                        notes.append(
                            "media key: toggle was not sent "
                            "blind, playing state unconfirmed")
                        continue
                    else:
                        target = fresh
                source = str(
                    getattr(target, "source_app", "")
                    or "").strip().lower()
                result_text = ""
                try:
                    if stage == "app pause control":
                        if not self._click_pause_control(target):
                            notes.append(
                                "app pause control: no exact "
                                "pause control exposed")
                            continue
                    elif stage == "media key":
                        self.press_key("media_play_pause")
                    else:
                        result_text = audio.media(
                            "pause", prefer_app=source)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    if getattr(exc, "media_no_session",
                               False) or "no media session" \
                            in str(exc).lower():
                        # Proven no session: nothing is
                        # playing (a session that was playing
                        # has ended), which is the requested
                        # end state, not an error and never a
                        # reason to toggle something on.
                        if target is not None and getattr(
                                target, "playing", False):
                            return finish(
                                target,
                                "GSMTC verified: session "
                                "ended, no media session "
                                "found")
                        return finish(
                            None,
                            "already in requested state, no "
                            "media session found")
                    if getattr(exc, "media_fallback_safe",
                               False):
                        # Session manager unavailable: not
                        # proof nothing is playing.  Keep
                        # the cause for the media-key stage.
                        fallback_safe_cause = exc
                    notes.append(f"{stage}: {_exc_note(exc)}")
                    continue
                after, kind = self._poll_pause_state(
                    audio, target)
                if kind == "paused":
                    paused_labels.append(
                        self._pause_label(target)
                        if target is not None
                        and getattr(target, "playing", False)
                        else self._pause_label(after))
                    current = after
                    progressed = True
                    break
                if kind == "changed":
                    notes.append(
                        "identity changed while pausing to "
                        + self._pause_label(after)
                        + "; pausing that too")
                    current = after
                    progressed = True
                    break
                if kind == "unknown":
                    # The GSMTC call itself polls its session
                    # before returning evidence; that proof
                    # stands even if a surface re-read then
                    # fails.  A click/key with no read-back
                    # proves nothing and the ladder goes on
                    # (the key stage re-proves playing first).
                    text = str(result_text or "").lower()
                    if stage.startswith("media session") and \
                            "playback paused" in text and \
                            "playback playing" not in text:
                        paused_labels.append(
                            self._pause_label(target))
                        return finish(
                            target, "media session verified")
                    if stage == "app pause control":
                        # A directional Pause click already
                        # landed; a toggle on top could
                        # restart playback, so the key stage
                        # must not follow it blind.
                        app_clicked_unknown = True
                    if stage == "media key" and \
                            fallback_safe_cause is not None:
                        return (
                            "media key sent: pause (GSMTC "
                            "unavailable: "
                            f"{_exc_note(fallback_safe_cause)}"
                            "; playback unverified)")
                    notes.append(
                        f"{stage}: read-back unavailable")
                    continue
                notes.append(
                    f"{stage}: still playing "
                    + self._pause_label(after))
                target = after
            if progressed:
                continue
            state_media = self._safe_now_playing(
                audio, prefer_app="") or target
            if state_media is not None and \
                    not state_media.playing:
                return finish(state_media,
                              "verified read-back")
            if state_media is not None and \
                    state_media.playing:
                self._vision_ambiguity(
                    "pause",
                    getattr(state_media, "title", "") or "",
                    "pause end state contradicted by "
                    "structured read-back after bounded "
                    "attempts",
                    media=state_media)
                raise SurfaceUnavailable(
                    "pause could not be verified: still "
                    f"playing: {self._pause_label(state_media)}"
                    f"; attempts: {'; '.join(notes)}")
            cause = getattr(self, "_last_media_error", "") or \
                "media session read-back unavailable"
            raise SurfaceUnavailable(
                "pause could not be verified: playback state "
                f"unknown ({cause}); attempts: "
                f"{'; '.join(notes)}")
        raise SurfaceUnavailable(
            "pause could not be verified: playback kept "
            "changing to a new playing item after bounded "
            f"rounds (last: {self._pause_label(current)}); "
            f"attempts: {'; '.join(notes)}")

    def _click_pause_control(self, media) -> bool:
        """The playing app's own exact Pause control.

        General over apps: the session's source identity
        picks the window (a browser video, a podcast app, a
        media player), never a hard-coded app; an unknown
        source falls back to the foreground window, where
        the playing surface ordinarily is.  Only exact
        transport names count -- "Pause sync", "Pause
        downloads" and friends are never this control --
        and a play/pause toggle counts only because the
        caller has just proved playback is playing, so
        invoking it pauses.  Pointer-free invoke first;
        the caller verifies by GSMTC read-back, so a click
        that did nothing is a ladder step, not a success.
        """
        source = str(
            getattr(media, "source_app", "") or "").lower()
        if not source or "spotify" in source:
            try:
                if self._click_transport_button("pause"):
                    return True
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_click_pause_control", exc)
            if "spotify" in source:
                return False
        candidates = []
        try:
            candidates = self._media_window_candidates(media)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_click_pause_control", exc)
        if not candidates and not source:
            for info in self._windows():
                if not getattr(info, "foreground", False):
                    continue
                if str(getattr(info, "title", "") or "") \
                        .strip() == "JARVIS overlay" or str(
                        getattr(info, "class_name", "")
                        or "").lower() in (
                        "jarvisvirtualcursor",
                        "jarvisprogresscard"):
                    continue
                candidates = [info]
                break
        names = re.compile(
            r"^(?:pause(?: (?:video|track|playback|episode|"
            r"music|song|media|button|k|space))?|"
            r"play pause|pause play|play or pause)$")
        for info in candidates[:3]:
            self._check_cancelled()
            hwnd = int(getattr(info, "hwnd", 0) or 0)
            try:
                if hwnd:
                    self._bring_hwnd_foreground(
                        hwnd, attempts=2)
                window = self._desktop().window(
                    handle=hwnd) if hwnd else None
                window = self._materialise(window) \
                    if window is not None else None
                if window is None:
                    continue
                rows, _truncated = self._collect_controls_ex(
                    window, cap=1200, prune_content=False,
                    priority_mode="media",
                    prune_roles=frozenset({
                        "image", "scrollbar", "slider",
                        "progressbar"}))
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_click_pause_control", exc)
                continue
            try:
                rect = window.rectangle()
                bottom = rect.top + rect.height()
            except Exception:
                bottom = None
            found = []
            for row in rows or []:
                ctrl = row.get("ctrl") if isinstance(
                    row, dict) else row
                if ctrl is None or \
                        self._element_explicitly_hidden(ctrl):
                    continue
                if self._element_role(ctrl).lower() not in (
                        "button", "splitbutton", "split button",
                        "hyperlink", "custom", ""):
                    continue
                name = " ".join(self._norm_words(
                    self._element_name(ctrl)))
                if not names.match(name):
                    continue
                crect = self._element_rect(ctrl)
                in_band = bool(
                    bottom is not None and crect is not None
                    and crect[1] >= bottom - 220)
                # Exact Pause before a toggle, transport
                # band before page chrome.
                found.append((
                    name != "pause"
                    and not name.startswith("pause "),
                    not in_band, ctrl))
            if not found:
                continue
            found.sort(key=lambda item: (item[0], item[1]))
            self._record_target(info)
            return bool(self._click_control(
                found[0][2], prefer_invoke=True,
                owner_hwnd=hwnd, consequential=True,
                after_proof=True, expect_kind="button",
                vision_candidates=[
                    self._vision_candidate(c, kind="button")
                    for _toggle, _band, c in found]))
        return False

    def _media_transport(self, audio, action, before) -> str:
        """Play/pause (resume) the exact session, verified.

        "Resume" means the paused track the user was hearing,
        not whatever session Windows currently points at:
        pausing can drop the player from current, and a
        generic TryPlay then resumes another app's session
        (or nothing) while the track stays paused at
        249/266 (smoke T03).  So the target identity/source
        is pinned from the pre-command read-back (or the
        remembered paused track when the generic read-back
        names a different session), every attempt is aimed
        at that source, and every verification reads that
        source back.  Ladder, each bounded and verified
        before the next: targeted GSMTC session -> the app's
        own Play/Pause transport button (foreground,
        pointer-free invoke first, yields to a user glide)
        -> targeted GSMTC retry once foreground -> media
        key toggle only when read-back proves the opposite
        state.  Failure is an honest error with attempts,
        never an "unverified" success beside a paused
        read-back."""
        if action == "pause":
            # Pause-any is not resume: identity preservation
            # is the wrong proof.  Whatever is playing -- a
            # track, an advertisement, an episode, a video,
            # or a session with no title/source/type at all --
            # must end paused, an identity change mid-pause
            # means the new item is paused too, and an
            # already-paused session is success without any
            # toggle that could restart it.
            return self._media_pause_any(audio, before)
        want_playing = action == "play"
        remembered = self._remembered_media()
        target = before
        if remembered is not None and (
                getattr(remembered, "title", "") or "").strip():
            before_key = (
                (getattr(before, "title", "") or ""),
                (getattr(before, "artist", "") or ""))
            remembered_key = (remembered.title,
                              remembered.artist or "")
            if before is None or not before_key[0].strip() or (
                    action == "play"
                    and not remembered.playing
                    and before_key != remembered_key):
                target = remembered
        source = str(getattr(target, "source_app", "")
                     or "").strip().lower()
        prefer = source
        target_sampled_at = self._clock()
        # Already-in-state is judged on the pre-command
        # target, never on a later re-read: a state that
        # flipped between reads was not JARVIS's doing and
        # must not be claimed as "already" (or as done).
        target_was_want = bool(
            target is not None
            and (getattr(target, "title", "") or "").strip()
            and bool(target.playing) == want_playing)
        # Confirm the target on its own session when pinned:
        # the generic read-back may name another app entirely.
        if prefer:
            pinned = self._safe_now_playing(
                audio, prefer_app=prefer)
            if pinned is not None and (
                    pinned.title or "").strip():
                if self._transport_identity_ok(
                        target, pinned, action) or \
                        (pinned.title, pinned.artist or "") == \
                        (target.title, target.artist or ""):
                    target = pinned
                    before = pinned
        notes = []
        last_cause = None

        def verified(polls=5):
            current = None
            for attempt in range(max(1, polls)):
                if attempt:
                    self._sleep(0.2)
                current = self._safe_now_playing(
                    audio, prefer_app=prefer)
                if current is not None and (
                        current.title or "").strip() and \
                        bool(current.playing) == want_playing \
                        and self._transport_identity_ok(
                            target, current, action,
                            elapsed_s=self._clock()
                            - target_sampled_at):
                    return current
            return None

        episode_escape_ref = [None]
        finish_escape_tried = [False]

        def finish(current, how):
            note = self._verify_transport(
                audio, action, target, prefer_app=prefer)
            if not (note.startswith("resume verified")
                    or note.startswith(
                        "playing state verified")):
                # Final read-back decides, with a longer
                # bounded advancing window than the first
                # check: playing + advancing (or wrap /
                # successor / end / no timeline) is success
                # however earlier rungs read; frozen playing
                # or a wrong-flag final sample is an honest
                # error, never evidence beside diagnostics.
                proven, final_note, final_media = \
                    self._final_transport_proof(
                        audio, action, current,
                        prefer_app=prefer,
                        reject_insertion=bool(
                            action == "play" and target
                            is not None and
                            self._media_genuine_track(
                                target)))
                if not proven:
                    # An insertion final is escaped, not
                    # merely errored over: wait/skip past it
                    # boundedly to a genuine track, then
                    # finish on that.  Once only; exhaustion
                    # inside the escape pauses the insertion
                    # before this honest error.
                    escape = episode_escape_ref[0]
                    if escape is not None and not \
                            finish_escape_tried[0] and \
                            "insertion" in final_note:
                        finish_escape_tried[0] = True
                        escaped_media = escape()
                        if escaped_media is not None:
                            return finish(
                                escaped_media,
                                "escaped insertion landing "
                                "to genuine track")
                    raise SurfaceUnavailable(
                        f"{action} could not be verified: "
                        f"{final_note}; attempts: "
                        f"{'; '.join(notes)}")
                if final_note:
                    note = final_note
                if final_media is not None and (
                        getattr(final_media, "title", "")
                        or "").strip():
                    current = final_media
            self._vision_after_transport(
                audio, action, prefer_app=prefer)
            foreground = self._foreground_media_final(
                current, action)
            state = "playing" if want_playing else "paused"
            result = (f"evidence: playback {state}: "
                      f"{current.title} by {current.artist} "
                      f"({how})")
            if note or foreground:
                result += (f" ({note}{foreground})"
                           if note else foreground)
            result += self._attempts_diagnostic(notes)
            return result

        # Already in the requested state on the target track.
        if target_was_want:
            current = verified(polls=1)
            if current is not None:
                return finish(
                    current, "already in requested state, "
                    "verified on target session")

        def gsmtc_attempt(label):
            nonlocal last_cause
            try:
                audio.media(action, prefer_app=prefer)
            except Exception as exc:
                last_cause = exc
                notes.append(f"{label}: {_exc_note(exc)}")
                return None
            current = verified()
            if current is None:
                notes.append(
                    f"{label}: read-back still "
                    f"{'paused' if want_playing else 'playing'}"
                    " on target session")
            return current

        insertion_escape_exhausted = [False]

        def episode_escape():
            """Resume landed on an insertion instead of the
            genuine target track: an episode/show item, a
            placeholder or other advertisement, or a short
            fragment (queue advanced past end-of-track, or
            the wrong session started).  Escape boundedly to
            a genuine track playing+advancing: advertisements
            are waited out through the app's own controls
            (offered skip, else play through their length --
            pressing next into an unskippable placeholder
            does nothing), episodes/fragments are skipped
            past.  Exhaustion pauses the insertion rather
            than leaving it playing behind the honest error.
            Only when the target itself is a genuine track --
            resuming a podcast the user was hearing is never
            escaped."""
            if action != "play" or target is None or \
                    not self._media_genuine_track(target):
                return None
            current = self._safe_now_playing(
                audio, prefer_app=prefer)
            if current is None or not \
                    self._media_insertion_reason(
                        current, previous=target) or \
                    self._media_key(current) == \
                    self._media_key(target):
                return None
            if before is not None and before.playing and \
                    self._media_key(before) == \
                    self._media_key(current):
                # This insertion was already playing before
                # the command; resume did not land on it.
                return None
            if insertion_escape_exhausted[0]:
                # Already escaped boundedly once in this
                # command: do not resume/wait the same
                # insertion again behind the ladder; just
                # keep it paused for the honest error.
                self._pause_insertion_landing(
                    audio, prefer_app=prefer,
                    previous=target, notes=notes)
                return None
            notes.append(
                f"resume landed on insertion "
                f"({current.title} by {current.artist}: "
                f"{self._media_insertion_reason(current, previous=target)}); "
                "escaping past it")
            self._spotify_ad_episodes = 0
            self._spotify_ad_intervened = False
            self._spotify_ad_timed_out = False
            self._spotify_ad_note = ""
            self._spotify_deadline_extended = None
            presses = 0
            ad_waits = 0
            genuine_stalls = 0
            deadline = self._clock() + 110.0
            while self._clock() < deadline:
                self._check_cancelled()
                current = self._safe_now_playing(
                    audio, prefer_app=prefer)
                if current is None or not (
                        current.title or "").strip():
                    self._sleep(0.25)
                    continue
                if self._media_genuine_track(current):
                    genuine_stalls += 1
                    if genuine_stalls > 10:
                        break
                    if not current.playing:
                        try:
                            audio.media(
                                "play", prefer_app=prefer)
                        except Exception as exc:
                            self._last_media_error = \
                                _exc_note(exc)
                        self._sleep(0.3)
                        continue
                    pos = self._finite_number(getattr(
                        current, "position_s", None))
                    if pos is None:
                        return current
                    self._sleep(0.45)
                    again = self._safe_now_playing(
                        audio, prefer_app=prefer)
                    if again is not None and again.playing \
                            and self._media_key(again) == \
                            self._media_key(current) and \
                            self._media_genuine_track(again):
                        now_pos = self._finite_number(
                            getattr(again, "position_s", None))
                        dur = self._finite_number(getattr(
                            again, "duration_s", None))
                        if now_pos is None or \
                                now_pos > pos + 0.15 or \
                                now_pos < pos - 2 or (
                                dur and now_pos >=
                                float(dur) - 1.5):
                            return again
                    # Genuine but frozen: not proof; keep
                    # bounded polling until the deadline.
                    self._sleep(0.25)
                    continue
                genuine_stalls = 0
                if self._media_ad_reason(
                        current, previous=target):
                    if ad_waits >= 4:
                        break
                    ad_waits += 1
                    self._wait_out_ad(
                        audio, "", current,
                        self._clock() + 75.0,
                        previous=target)
                    continue
                # Episode/fragment: skip past it, bounded.
                if presses >= 3:
                    break
                presses += 1
                try:
                    audio.media("next", prefer_app=prefer)
                except Exception as exc:
                    notes.append(
                        f"insertion escape next: "
                        f"{_exc_note(exc)}")
                    break
                for _poll in range(8):
                    self._sleep(0.25)
                    landed = self._safe_now_playing(
                        audio, prefer_app=prefer)
                    if landed is not None and (
                            landed.title or "").strip() and \
                            self._media_key(landed) != \
                            self._media_key(current):
                        break
            insertion_escape_exhausted[0] = True
            self._pause_insertion_landing(
                audio, prefer_app=prefer,
                previous=target, notes=notes)
            return None

        episode_escape_ref[0] = episode_escape
        current = gsmtc_attempt("media session")
        if current is not None:
            return finish(current, "media session verified")
        current = episode_escape()
        if current is not None:
            return finish(
                current,
                "escaped non-track landing to genuine track")
        # The app's own transport button, foreground.  Only
        # for the media app this surface can pin (Spotify /
        # unknown source); another app's button is never
        # clicked for a Chrome/video session.
        if not source or "spotify" in source:
            try:
                clicked = self._click_transport_button(action)
            except Exception as exc:
                clicked = False
                notes.append(f"app transport button: {_exc_note(exc)}")
            if clicked:
                current = verified(polls=8)
                if current is not None:
                    return finish(
                        current,
                        "app transport button verified")
                notes.append(
                    "app transport button: clicked, read-back "
                    "unchanged")
            else:
                notes.append(
                    "app transport button: no exact "
                    f"{action} control exposed")
            # Foreground now (button scan pinned/raised the
            # window): a session that refused while covered
            # may accept once its app is in front.
            current = gsmtc_attempt(
                "media session retry after foreground")
            if current is not None:
                return finish(
                    current,
                    "media session verified after foreground")
        current = episode_escape()
        if current is not None:
            return finish(
                current,
                "escaped non-track landing to genuine track")
        if self._audio_injected and last_cause is not None \
                and not notes:
            raise last_cause
        # Media key last: a toggle, sent only under the
        # fallback's own opposite-state / safe-cause rules,
        # and its result is re-verified on the target.
        try:
            result = self._media_key_fallback(
                audio, action, target,
                last_cause or SurfaceUnavailable(
                    "media session did not reach requested "
                    "state"),
                prefer_app=prefer)
        except SurfaceUnavailable as exc:
            notes.append(f"media key: {_exc_note(exc)}")
            current = verified(polls=1)
            if current is not None:
                return finish(current, "verified read-back")
            if action == "play" and target is not None \
                    and self._media_genuine_track(target):
                self._pause_insertion_landing(
                    audio, prefer_app=prefer,
                    previous=target, notes=notes)
            state_media = self._safe_now_playing(
                audio, prefer_app=prefer) or target
            self._vision_ambiguity(
                action,
                getattr(state_media, "title", "") or "",
                f"{action} end state contradicted by "
                "structured read-back after bounded attempts",
                media=state_media)
            state = "no playback reported"
            if state_media is not None and (
                    getattr(state_media, "title", "")
                    or "").strip():
                state = (
                    f"still {state_media.title} by "
                    f"{state_media.artist} "
                    f"({'playing' if state_media.playing else 'paused'})")
            raise SurfaceUnavailable(
                f"{action} could not be verified: {state}; "
                f"attempts: {'; '.join(notes)}")
        current = verified(polls=3)
        if current is not None:
            return finish(current, "media key, GSMTC verified")
        # Fallback returned an unverified string only when no
        # titled read-back exists to contradict it; keep that
        # contract (operator demands a surface change), but
        # never beside a titled wrong-state read-back.
        if action == "play" and target is not None \
                and self._media_genuine_track(target):
            self._pause_insertion_landing(
                audio, prefer_app=prefer,
                previous=target, notes=notes)
        state_media = self._safe_now_playing(
            audio, prefer_app=prefer)
        if state_media is not None and (
                state_media.title or "").strip():
            raise SurfaceUnavailable(
                f"{action} could not be verified: still "
                f"{state_media.title} by {state_media.artist} "
                f"({'playing' if state_media.playing else 'paused'}); "
                f"attempts: {'; '.join(notes)}")
        return result

    def _verify_transport(self, audio, action, before,
                          prefer_app="") -> str:
        """Play/pause end-state proof beyond the playing flag.

        Resume near the end of a track: the position wraps /
        the track restarts / the queue advances to the next
        item while playing -- all are resume success, and a
        naive position-must-increase check reads the wrap as
        failure.  Proof is playing + (advancing second sample
        OR wrap/restart OR identity change after end-of-track
        OR position at duration).  A frozen mid-track position
        across bounded samples is not proof.  Returns an
        evidence note ("" when the plain flag suffices, e.g.
        no timeline reported)."""
        want_playing = action == "play"
        media = self._safe_now_playing(audio, prefer_app=prefer_app)
        if media is None or not (media.title or "").strip():
            return ""
        if bool(media.playing) != want_playing:
            return ""  # vision/transport layer judges mismatch
        if action == "pause":
            return "paused state verified in GSMTC read-back"
        if self._media_genuine_track(before) and \
                self._media_insertion_reason(
                    media, previous=before):
            # An insertion that replaced the genuine target
            # between the ladder's verified sample and this
            # read is not resume proof, whatever its
            # position does against the paused sample: a
            # placeholder at 14s "advanced past" a track
            # paused at 10s and was claimed as the resume.
            # "" sends the caller to final proof / escape.
            return ""
        position = self._finite_number(
            getattr(media, "position_s", None))
        if position is None:
            return "playing state verified in GSMTC read-back"
        before_pos = self._finite_number(
            getattr(before, "position_s", None)) \
            if before is not None else None
        duration = self._finite_number(
            getattr(media, "duration_s", None))
        # Wrap already visible against the pre-resume sample.
        if before_pos is not None and \
                position < before_pos - 2 and media.playing:
            return ("resume verified: position wrapped/"
                    f"restarted ({before_pos:.0f}s -> "
                    f"{position:.0f}s) and playing")
        # Already advanced past the paused position at the
        # first read: that movement is the proof.  Waiting
        # for a second sample near end-of-track only lets
        # the track wrap under the check.
        if before_pos is not None and \
                position > before_pos + 0.25 and media.playing:
            return ("resume verified: playing and advancing "
                    f"past paused position ({before_pos:.0f}s "
                    f"-> {position:.0f}s)")
        first = media
        for _attempt in range(8):
            self._sleep(0.25)
            current = self._safe_now_playing(
                audio, prefer_app=prefer_app)
            if current is None or not current.title:
                continue
            if not current.playing:
                continue
            now_pos = self._finite_number(
                getattr(current, "position_s", None))
            if now_pos is None:
                continue  # glitch sample, not advancing proof
            if self._media_genuine_track(before) and \
                    self._media_insertion_reason(
                        current, previous=before):
                # Identity change onto an insertion is not
                # the queue advancing to a successor track.
                return ""
            if (current.title, current.artist) != \
                    (first.title, first.artist):
                return ("resume verified: track ended and "
                        f"queue advanced to {current.title} "
                        "by " f"{current.artist}, playing")
            if now_pos > position + 0.15:
                return ("resume verified: playing and "
                        f"advancing ({position:.0f}s -> "
                        f"{now_pos:.0f}s)")
            if now_pos < position - 2:
                return ("resume verified: position wrapped/"
                        f"restarted ({position:.0f}s -> "
                        f"{now_pos:.0f}s) and playing")
            cur_duration = self._finite_number(getattr(
                current, "duration_s", None)) or duration
            if cur_duration and \
                    now_pos >= float(cur_duration) - 1.5:
                return ("resume verified: playing at end of "
                        f"track ({now_pos:.0f}s/"
                        f"{float(cur_duration):.0f}s)")
        # Frozen mid-track: playing flag alone is weak; say so
        # in evidence rather than claiming advancing proof.
        return ("playing flag verified; position did not "
                "advance in bounded samples")

    def _vision_after_transport(self, audio, action,
                                prefer_app="") -> None:
        """After-state check for play/pause: structured read-back
        conclusive = zero vision calls; contradicted/unknown
        read-back consults the media window crop when a reader
        is available; a visual mismatch is an honest error,
        never a claimed transport success."""
        from friday.human.vision_loop import Expectation
        media = self._safe_now_playing(audio, prefer_app=prefer_app)
        want_playing = action == "play"
        structured_ok = None
        reason = "transport read-back unavailable"
        if media is not None and (media.title or "").strip():
            if bool(media.playing) == want_playing:
                structured_ok = True
                reason = ("structured transport state matches "
                          f"{action}")
            else:
                reason = (f"structured read-back still shows "
                          f"{'playing' if media.playing else 'paused'} "
                          f"after {action}")
        loop = getattr(self, "_vision_loop", None)
        if structured_ok is not True and not (
                loop is not None and loop.reader_available):
            # No pixel reader: keep the existing evidence
            # contract (audio.media already verified or said
            # unverified); do not invent a mismatch.
            if structured_ok is True:
                self._vision_gate_after(
                    Expectation(action=action, consequential=True),
                    structured_ok=True, structured_reason=reason)
            return
        decision = self._vision_gate_after(
            Expectation(
                action=action, consequential=True,
                window_rect=self._window_rect_tuple(),
                after=f"media is {'playing' if want_playing else 'paused'} "
                      "in the now-playing bar",
                # Media app window: no credential fields on
                # this surface; neighbours declared safe.
                neighbours_safe=True),
            structured_ok=structured_ok,
            structured_reason=reason,
            observed_label=getattr(media, "title", "") or "")
        if decision is not None and \
                decision.verdict == "mismatch":
            raise SurfaceUnavailable(
                f"vision closed loop: {action} end state "
                "contradicted: " + decision.reason)

    def _media_window_candidates(self, media=None):
        """All OS windows for the playing app, best first
        (identity first).  Duplicate/helper windows of one
        media app are normal; final visual verification tries
        each instead of judging a covered twin."""
        source = str(getattr(media, "source_app", "")
                     or "").lower()
        if not source or "spotify" in source:
            candidates = self._spotify_window_candidates()
            if candidates:
                return candidates
            if source:
                return []
        stem = source.replace("\\", "/").rsplit("/", 1)[-1]
        stem = stem.split("!")[0]
        out = []
        for info in self._windows():
            process = str(
                getattr(info, "app_process", "")
                or getattr(info, "process", "") or "").lower()
            if stem and stem in process:
                out.append(info)
        return out

    def _media_window_info(self, media=None):
        """OS window for the playing app (identity first)."""
        candidates = self._media_window_candidates(media)
        return candidates[0] if candidates else None

    def _vision_ambiguity(self, action, label, reason,
                          media=None, rect=None,
                          local_only=False):
        """Capture/OCR trigger on identity ambiguity or error.

        Structured evidence that cannot decide identity must
        consult pixels (target-window crop only) instead of
        reporting counters=0 beside an ambiguous outcome.
        Returns the decision or None when no capture exists;
        counters in the command evidence show what ran."""
        loop = getattr(self, "_vision_loop", None)
        if loop is None or not loop.capture_available:
            return None
        if rect is None:
            info = self._media_window_info(media)
            if info is not None:
                r = self._info_rect_xyxy(info)
                if r and r[2] > r[0] and r[3] > r[1] \
                        and r[0] > -30000:
                    rect = (int(r[0]), int(r[1]),
                            int(r[2] - r[0]),
                            int(r[3] - r[1]))
            if rect is None:
                rect = self._window_rect_tuple()
        if rect is None:
            return None
        from friday.human.vision_loop import Expectation
        try:
            return self._vision_gate_after(
                Expectation(
                    action=action, label=label or "",
                    kind="track" if action in (
                        "next", "previous") else "",
                    consequential=True, window_rect=rect,
                    after=reason, local_only=bool(local_only),
                    neighbours_safe=not local_only),
                structured_ok=None,
                structured_reason=reason,
                observed_label=label or "")
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_vision_error",
                          "_vision_ambiguity", exc)
            return None

    def _foreground_media_final(self, media, action) -> str:
        """Leave the media window visibly in front at the end
        of a media command, with bounded visual retakes.

        GSMTC proof with the app half-occluded behind another
        window (PC smoke T03 final exposed fraction 0.4817)
        is not a visible end state. Bring it forward and
        verify foreground + exposed fraction; only when that
        cannot be verified do pixels get consulted (retake
        after each bring-forward), never a blind claim."""
        candidates = self._media_window_candidates(media)
        if not candidates:
            return ""
        ok, note, _info = self._ensure_final_visual_target(
            candidates, action,
            label=getattr(media, "title", "") or "")
        if ok:
            # note: "final visual target foreground exposed=.."
            return "; media window foreground" + note[len(
                "final visual target foreground"):]
        return ("; media window foreground not verified "
                f"({note}; structured playback proof stands)")

    @classmethod
    def _skip_landing_reject_reason(cls, media, before):
        """Why a skip landing is not the next track, or "".

        One predicate for every acceptance route (direct
        press, late landing, queue/context/quick/collection
        jump, media-key fallback): advertisement identity
        (combined evidence -- advertiser name as title and
        artist, no album metadata, ad-length or stale
        duration; explicit ad wording; app-branded promo),
        a non-track episode/show transition, or a short
        insertion fragment with no album metadata.  A
        genuine short track carrying its album, and a
        self-titled long track, are not rejected."""
        if media is None or not (
                getattr(media, "title", "") or "").strip():
            return ""
        if cls._media_ad_reason(media, previous=before):
            return "ad"
        if cls._media_non_track_reason(media) and not \
                cls._media_non_track_reason(before):
            return "non_track"
        if cls._media_insertion_like(media):
            return "insertion"
        return ""

    def _vision_after_skip(self, action, media,
                           before=None) -> bool:
        """After-state check for next/previous.  Structured proof
        (identity changed + playing + advancing, kind not an
        ad/episode transition) is conclusive with zero vision
        calls; anything weaker consults the crop and a visual
        mismatch sends the caller back to bounded recovery."""
        from friday.human.vision_loop import Expectation
        # Advertisement / episode / insertion landings are
        # rejected outright: pixels (or their absence) must
        # never override the structured identity into an
        # acceptance -- that is how an ad landing was
        # claimed done while the harness caught it.
        reject = self._skip_landing_reject_reason(
            media, before)
        if reject:
            return False
        kind = ""
        structured_ok = True if not kind else None
        decision = self._vision_gate_after(
            Expectation(
                action=action, kind="track", consequential=True,
                window_rect=self._window_rect_tuple(),
                after="a different track is playing and "
                      "advancing in the now-playing bar",
                neighbours_safe=True),
            structured_ok=structured_ok,
            structured_reason="identity changed, playing and "
            "advancing" if structured_ok else
            f"end state kind may be {kind}",
            observed_label=getattr(media, "title", "") or "",
            observed_kind=kind)
        return decision is None or decision.ok

    # Trailing words/phrases that denote a version of a song,
    # never a different song: stripping them (repeatedly, so
    # "sped up version" / "piano cover" / "live remix" all
    # reduce) yields the base title a next-track landing must
    # actually change.  Bracketed / dash segments (a parenthetical
    # artist, "[Slowed Down & Sped Up Versions]", "- Karaoke
    # Version") are already separated by _title_parts.
    _BASE_QUALIFIER_PHRASES = (
        "slowed down and sped up versions",
        "slowed down sped up versions",
        "slowed and sped up", "sped up version",
        "slowed down version", "speed up version",
        "originally performed", "in the style of",
        "made famous", "backing track", "re recorded",
        "rerecording", "re recording", "radio edit",
        "extended mix", "club mix", "dance mix", "dub mix",
        "album version", "single version", "clean version",
        "piano version", "guitar version", "acoustic version",
        "live version", "cover version", "karaoke version",
        "instrumental version", "remix version",
        "sped up", "slowed down", "speed up", "bass boosted",
        "8d audio", "a cappella", "lo fi",
        "nightcore", "remix", "remixed", "cover", "karaoke",
        "tribute", "instrumental", "acoustic", "unplugged",
        "live", "demo", "mashup", "bootleg", "acapella",
        "lofi", "reverb", "boosted", "sped", "slowed",
        "remaster", "remastered", "mono", "stereo", "explicit",
        "clean", "original", "version", "versions", "edit",
        "mix", "single", "ep", "deluxe", "anniversary",
        "edition", "album", "piano", "guitar", "extended",
        "8d",
    )

    @classmethod
    def _strip_base_qualifiers(cls, words):
        """Drop trailing version-qualifier phrases / years,
        always keeping at least one word: a song actually
        called "Live" or "Remix" keeps its whole title."""
        core = list(words or [])
        phrases = sorted(
            (tuple(p.split())
             for p in cls._BASE_QUALIFIER_PHRASES),
            key=len, reverse=True)
        changed = True
        while changed and len(core) > 1:
            changed = False
            if len(core[-1]) == 4 and core[-1].isdigit() and \
                    1900 <= int(core[-1]) <= 2099:
                core = core[:-1]
                changed = True
                continue
            for phrase in phrases:
                if len(phrase) < len(core) and \
                        tuple(core[-len(phrase):]) == phrase:
                    core = core[:-len(phrase)]
                    changed = True
                    break
        return core

    @classmethod
    def _base_title_key(cls, title, artist="") -> str:
        """Base-song identity of a track title.

        Version qualifiers do not make a new song: bracketed
        and dash segments (parenthetical artist, sped-up /
        slowed / remix / cover / live / karaoke /
        instrumental wording), trailing qualifier phrases
        written without a separator, featuring credits and
        an artist name embedded at either end of the title
        all strip away.  What remains must change for a
        landing to count as the next track, whatever artist
        or album the version carries -- a sped-up upload by
        a compilation artist is the same song (PC smoke T03
        false pass), and so is a same-titled cover.  A
        genuinely different song that merely shares words,
        or a remix of a different base, keeps a different
        key and passes."""
        core, quals = cls._title_parts(title)
        core = cls._strip_base_qualifiers(core)
        artist_words = cls._norm_words(artist)
        for marker in cls._FEAT_MARKERS:
            if marker in artist_words[1:]:
                artist_words = artist_words[
                    :artist_words.index(marker, 1)]
                break
        qualifier_words = {
            w for phrase in cls._BASE_QUALIFIER_PHRASES
            for w in phrase.split()}
        # "Sped Up - <song>" / "<artist> - <song>": the core
        # is only a qualifier or the artist, so the song is
        # the first segment that is neither.
        if core and (all(w in qualifier_words for w in core)
                     or core == artist_words):
            for segment in quals:
                seg = cls._strip_base_qualifiers(segment)
                if seg and seg != artist_words and not all(
                        w in qualifier_words for w in seg):
                    core = seg
                    break
        # Artist embedded in the title field itself
        # ("<artist> <song>", "<song> by <artist>").
        if artist_words and len(core) > len(artist_words):
            if core[:len(artist_words)] == artist_words:
                core = core[len(artist_words):]
            elif core[-len(artist_words):] == artist_words:
                core = core[:-len(artist_words)]
                if core[-1:] == ["by"] and len(core) > 1:
                    core = core[:-1]
        core = cls._strip_base_qualifiers(core)
        if core:
            return " ".join(core)
        # Symbol-titled track ("—" by a real artist, long
        # duration): no title words, but the symbol itself
        # is the identity -- different from any worded base,
        # and a placeholder advertisement with the same
        # symbol still reaches the ad check as a change.
        return " ".join(str(title or "").split()).lower()

    @classmethod
    def _media_base_key(cls, media) -> str:
        if media is None:
            return ""
        return cls._base_title_key(
            getattr(media, "title", "") or "",
            getattr(media, "artist", "") or "")

    @classmethod
    def _same_base_song(cls, before, after) -> bool:
        before_key = cls._media_base_key(before)
        return bool(before_key) and \
            before_key == cls._media_base_key(after)

    @classmethod
    def _skip_identity_changed(cls, before, after) -> bool:
        """Track identity actually changed: the BASE song
        title changed.  Same base title is the same song
        however the version is labelled and whoever the
        artist/album fields name (sped-up/slowed/remix/
        cover/live/karaoke/instrumental uploads, parenthetical
        artist, compilation artist) -- never the next track.
        A combined-title episode replacing a track has a
        different base, but _media_skip still rejects it as
        a non-track transition, not a next track."""
        if after is None or not (
                getattr(after, "title", "") or "").strip():
            return False
        if before is None or not (
                getattr(before, "title", "") or "").strip():
            # Unknown before-identity proves nothing: any
            # landing title could be a version of the track
            # that was playing. Callers use the remembered
            # identity or report unverified, never a pass.
            return False
        before_key = cls._media_base_key(before)
        after_key = cls._media_base_key(after)
        return bool(before_key and after_key
                    and before_key != after_key)

    @classmethod
    def _same_song_version_transition(cls, before, after) -> bool:
        """Same base song, but a different release/version
        started: title/artist/album/duration identity moved,
        or position reset near zero on an identical identity."""
        if before is None or after is None:
            return False
        if not cls._same_base_song(before, after):
            return False
        def identity(media):
            duration = cls._finite_number(
                getattr(media, "duration_s", None))
            return (
                " ".join(cls._norm_words(
                    getattr(media, "title", "") or "")),
                " ".join(cls._norm_words(
                    getattr(media, "artist", "") or "")),
                " ".join(cls._norm_words(
                    getattr(media, "album", "") or "")),
                round(duration, 1)
                if duration else None)
        if identity(before) != identity(after):
            return True
        before_pos = cls._finite_number(
            getattr(before, "position_s", None))
        after_pos = cls._finite_number(
            getattr(after, "position_s", None))
        return bool(before_pos is not None
                    and after_pos is not None
                    and before_pos > 20 and after_pos < 5)

    def _click_transport_skip(self, action) -> bool:
        return self._click_transport_button(action)

    def _click_transport_button(self, action) -> bool:
        """The app's own transport button (Next/Previous/
        Play/Pause), pointer-free invoke first.  Only exact
        transport names in a button role, bottom transport
        band preferred; a Skip-ad control, a row action or
        a "Play <title> by <artist>" row button is never
        this button -- resuming via a row would restart the
        track instead of resuming the paused position."""
        names = {
            "next": ("next", "next track", "skip to next",
                     "skip next"),
            "previous": ("previous", "previous track",
                         "skip to previous", "skip previous",
                         "prev"),
            "play": ("play", "resume", "play track"),
            "pause": ("pause", "pause track"),
        }[action]
        try:
            window, elements = self._spotify_elements()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_click_transport_button", exc)
            return False
        try:
            rect = window.rectangle()
            bottom = rect.top + rect.height()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_click_transport_button", exc)
            bottom = None
        candidates = []
        for ctrl in elements or []:
            if self._element_role(ctrl).lower() not in (
                    "button", "splitbutton", "split button",
                    "hyperlink", "custom", ""):
                continue
            name = " ".join(self._norm_words(
                self._element_name(ctrl)))
            if name not in names:
                continue
            crect = self._element_rect(ctrl)
            in_band = bool(
                bottom is not None and crect is not None
                and crect[1] >= bottom - 200)
            candidates.append((not in_band, ctrl))
        if not candidates:
            return False
        candidates.sort(key=lambda item: item[0])
        return bool(self._click_control(
            candidates[0][1], prefer_invoke=True,
            owner_hwnd=self._spotify_hwnd, consequential=True,
            after_proof=True, expect_kind="button",
            vision_candidates=[
                self._vision_candidate(c, kind="button")
                for _band, c in candidates]))

    def _verify_skip(self, audio, action, before, polls=None,
                     budget_s: float = 8.0):
        """(status, media): "ok" only when identity changed
        AND playing AND advancing (position proof when the
        session reports one).  Polling is deadline-based and
        generous: GSMTC identity change can lag the skip by
        seconds on a loaded PC (sleep/resume, huge CEF tree),
        and giving up early both errors over a change that
        then arrives and -- worse -- presses next again,
        skipping past the track that was landing.  Changed-
        but-paused is resumed once through the session; ad /
        episode transitions are reported for the caller's
        bounded retry, never accepted as the next track.  A
        short item (interlude/ad-length but a real identity
        change, playing+advancing) is ok; the caller notes
        its length."""
        prefer = str(getattr(before, "source_app", "")
                     or "").lower()
        if polls is not None:
            budget_s = min(
                self._finite_budget(budget_s, 8.0, 1.0, 60.0),
                max(1.0, self._finite_budget(
                    polls, 0, 0, 1000) * 0.7))
        deadline = self._clock() + self._finite_budget(
            budget_s, 8.0, 1.0, 60.0)
        last = None
        resumed = False
        first_changed_at = None
        while True:
            self._check_cancelled()
            media = self._safe_now_playing(audio, prefer_app=prefer)
            if media is not None and (media.title or "").strip():
                last = media
                if self._skip_identity_changed(before, media):
                    if first_changed_at is None:
                        first_changed_at = self._clock()
                    reject = \
                        self._skip_landing_reject_reason(
                            media, before)
                    if reject:
                        # Advertisement / episode / short
                        # insertion fragment: never the next
                        # track; the caller handles it bounded.
                        return reject, media
                    if not media.playing:
                        if not resumed:
                            resumed = True
                            try:
                                audio.media(
                                    "play", prefer_app=prefer)
                            except Exception as exc:
                                self._last_media_error = _exc_note(exc)
                    else:
                        position = self._finite_number(getattr(
                            media, "position_s", None))
                        if position is None:
                            # No timeline on the first changed
                            # sample is not instant proof: an
                            # insertion identity often replaces
                            # a transient genuine report a beat
                            # later.  A second genuine changed
                            # playing sample, spaced, is the
                            # no-timeline proof.
                            self._sleep(0.6)
                            current = self._safe_now_playing(
                                audio, prefer_app=prefer)
                            if current is not None and \
                                    current.playing and \
                                    self._skip_identity_changed(
                                        before, current):
                                reject = \
                                    self._skip_landing_reject_reason(
                                        current, before)
                                if reject:
                                    return reject, current
                                return "ok", current
                            if current is not None and (
                                    current.title or "").strip():
                                last = current
                            if self._clock() >= deadline:
                                break
                            continue
                        self._sleep(0.6)
                        current = self._safe_now_playing(
                            audio, prefer_app=prefer)
                        if current is not None and \
                                current.playing and \
                                self._skip_identity_changed(
                                    before, current):
                            # The advancing second sample is
                            # judged by the same identity
                            # rules as the first: an
                            # advertisement inserted between
                            # the two samples (title=artist,
                            # no album, ad-length) was
                            # accepted here unchecked.
                            reject = \
                                self._skip_landing_reject_reason(
                                    current, before)
                            if reject:
                                return reject, current
                            now_pos = self._finite_number(getattr(
                                current, "position_s", None))
                            duration = self._finite_number(getattr(
                                current, "duration_s", None))
                            if now_pos is None or \
                                    now_pos > position + 0.2 or \
                                    now_pos < position - 2 or \
                                    (duration and now_pos >=
                                     float(duration) - 1.5):
                                return "ok", current
                            last = current
                            # Coarse GSMTC timeline: one frozen
                            # pair is not a stall.  Only resume-
                            # nudge after the changed identity
                            # has had time to advance.
                            if not resumed and \
                                    self._clock() - \
                                    first_changed_at > 2.5:
                                resumed = True
                                try:
                                    audio.media(
                                        "play", prefer_app=prefer)
                                except Exception as exc:
                                    self._last_media_error = \
                                        _exc_note(exc)
                        elif current is not None:
                            last = current
            if self._clock() >= deadline:
                break
            self._sleep(0.25)
        if last is not None and \
                self._skip_identity_changed(before, last):
            reject = self._skip_landing_reject_reason(
                last, before)
            if reject:
                return reject, last
            return "paused", last
        return "unchanged", last

    @staticmethod
    def _short_item_note(media) -> str:
        duration = DesktopSurface._finite_number(
            getattr(media, "duration_s", None))
        if duration and float(duration) < 60:
            return (f"; short item ({float(duration):.0f}s), "
                    "identity change verified")
        return ""

    @classmethod
    def _version_transition_vs(cls, pre, media,
                               elapsed_s: float = 0.0) -> bool:
        """Same base song, but a different version/release
        started since ``pre`` (the sample just before this
        press): the version labelling, artist, album or
        duration moved, or position reset on an identical
        identity.  A sped-up/cover/remix upload under another
        artist is a version landing, classified fast so the
        bounded escape keeps moving instead of reading it as
        an unchanged press.  Compared against the pre-press
        sample and the original track -- comparing against
        the original alone missed every later version whose
        album matched the first, and the queue was abandoned
        mid-versions."""
        if pre is None or media is None:
            return False
        if not cls._same_base_song(pre, media):
            return False
        def identity(m):
            duration = cls._finite_number(
                getattr(m, "duration_s", None))
            return (
                " ".join(cls._norm_words(
                    getattr(m, "title", "") or "")),
                " ".join(cls._norm_words(
                    getattr(m, "artist", "") or "")),
                " ".join(cls._norm_words(
                    getattr(m, "album", "") or "")),
                round(float(duration), 1)
                if duration else None)
        if identity(pre) != identity(media):
            return True
        pre_pos0 = cls._finite_number(
            getattr(pre, "position_s", None))
        pos0 = cls._finite_number(
            getattr(media, "position_s", None))
        pre_pos, pos = pre_pos0, pos0
        if pre_pos is None or pos is None:
            return False
        # Restart proof against where the pre-press track
        # would be by now: an ineffective press leaves the
        # position advancing on schedule, a duplicate/version
        # landing restarts it far behind schedule -- even
        # when album and duration are identical and the
        # pre-press position was only a few seconds in.
        expected = float(pre_pos) + (
            cls._finite_budget(elapsed_s, 0.0, 0.0, 3600.0)
            if getattr(pre, "playing", False) else 0.0)
        if pos < expected - 4.0 and pos < float(pre_pos) - 1.0:
            return True
        return bool(pre_pos > 10
                    and pos < min(15.0, pre_pos - 5))

    def _poll_skip_fast(self, audio, before, pre, budget_s):
        """Fast GSMTC poll after one skip press:
        ("changed"|"version"|"unchanged", media).  Version
        transitions are caught near position zero instead of
        after a full unchanged-verify wait (which let the
        version play to 41s and exhausted the skip bound)."""
        prefer = str(getattr(before, "source_app", "")
                     or "").lower()
        started = self._clock()
        deadline = started + self._finite_budget(
            budget_s, 1.0, 0.3, 60.0)
        last = pre
        while True:
            self._check_cancelled()
            media = self._safe_now_playing(audio, prefer_app=prefer)
            if media is not None and (media.title or "").strip():
                last = media
                if self._skip_identity_changed(before, media):
                    return "changed", media
                elapsed = self._clock() - started
                if self._version_transition_vs(
                        pre, media, elapsed_s=elapsed) or \
                        self._version_transition_vs(
                            before, media, elapsed_s=elapsed):
                    return "version", media
                # Same base song as the genuine before-track
                # surfacing after an insertion/version was
                # the pre-press state: a version landing,
                # whatever its duration/album/artist, even
                # when its identity matches the anchor's.
                if self._same_base_song(before, media) and \
                        self._media_key(media) != \
                        self._media_key(pre):
                    return "version", media
            if self._clock() >= deadline:
                return "unchanged", last
            self._sleep(0.25)

    def _queue_track_rows(self, elements, before):
        """Track rows visible in a queue/context surface,
        in visual order: [(ctrl, title, artist, confidence,
        double_click)].

        A row is a genuinely different track only when its
        base title differs from ``before`` -- the same base
        title under any version label, artist or album is a
        version of the same song and is never a queue-jump
        target.
        Confidence 3 = explicit Play-by control, 2 = title+
        artist fields, 1 = bare title with duration (pixels
        must confirm before activation).  Headings, row
        actions and collection cards are rejected generally,
        with no song/app-specific knowledge."""
        before_base = self._media_base_key(before)
        headings = {
            "now playing", "next up", "queue", "your queue",
            "playing next", "next in queue", "recently played",
            "autoplay", "recommended", "popular", "discography",
            "more by", "fans also like", "about the artist",
            "credits", "lyrics", "tour dates", "merch"}
        actions = (
            "add to queue", "add to playlist", "more options",
            "more actions", "remove from", "save to",
            "like", "unlike", "share", "go to album",
            "go to artist", "show credits", "open queue",
            "close queue", "queue", "play", "pause", "next",
            "previous", "shuffle", "repeat", "connect",
            "lyrics", "miniplayer", "full screen", "volume")
        duration_re = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")

        def clean(value):
            return " ".join(str(value or "").split()).strip(
                " \u2022\u00b7-")

        def usable(title, artist):
            title_n = " ".join(self._norm_words(title))
            if not title_n or title_n in headings:
                return False
            if any(title_n == a or title_n.startswith(a + " ")
                   for a in actions):
                return False
            if duration_re.match(title.strip()):
                return False
            # Same song (any version/release): same base
            # title never counts as next, whatever artist
            # the row names -- a sped-up/cover/remix row by
            # another artist is a version trap, not a jump
            # target.
            if before_base and self._base_title_key(
                    title, artist) == before_base:
                return False
            return True

        rows = []
        seen = set()
        elements = list(elements or [])
        for index, ctrl in enumerate(elements):
            if self._element_explicitly_hidden(ctrl):
                continue
            name = clean(self._element_name(ctrl))
            if not name:
                continue
            role = self._element_role(ctrl).lower()
            title = artist = ""
            confidence = 0
            match = re.match(
                r"(?i)^play\s+(.+?)\s+by\s+(.+)$", name)
            if match:
                title, artist = clean(match.group(1)), \
                    clean(match.group(2))
                confidence = 3
            elif role in ("listitem", "row", "treeitem",
                          "custom", "button", "hyperlink",
                          "link", ""):
                match = re.match(
                    r"^(.+?)\s+by\s+(.+)$", name)
                if match and role != "button":
                    title, artist = clean(match.group(1)), \
                        clean(match.group(2))
                    confidence = 2
            if not confidence or not usable(title, artist):
                continue
            key = (" ".join(self._norm_words(title)),
                   " ".join(self._norm_words(artist)))
            if key in seen:
                continue
            seen.add(key)
            rect = self._element_rect(ctrl)
            order = rect[1] if rect else index * 1000.0
            rows.append((order, index, ctrl, title, artist,
                         confidence, False))
        # Split-field rows: title / artist / duration as
        # separate elements in one visual band.
        try:
            bands = self._row_bands(elements)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_queue_track_rows", exc)
            bands = []
        for band in bands:
            ordered = sorted(
                band["items"],
                key=lambda it: (round(it[3][0] / 60.0),
                                it[3][1], it[3][0]))
            names = []  # (text, ctrl) in band order
            play_ctrl = None
            has_duration = False
            for ctrl, name, role, _rect in ordered:
                name = clean(name)
                if not name:
                    continue
                if duration_re.match(name):
                    has_duration = True
                    continue
                # Numbered/context rows are
                # index | title | artist | plays/date |
                # duration: index, play-count and date fields
                # are not title/artist.  Keeping them made
                # title="1", artist=<real title> bogus rows
                # that burned the tried cap and clicked the
                # number element.
                if re.fullmatch(
                        r"#?\d{1,4}", name) or re.fullmatch(
                        r"[\d,]+(\.\d+)?\s*[kmb]?", name,
                        re.IGNORECASE) or re.fullmatch(
                        r"\d{4}(-\d{2}-\d{2})?", name) or \
                        re.fullmatch(
                            r"(jan|feb|mar|apr|may|jun|jul|aug|"
                            r"sep|oct|nov|dec)[a-z]* \d{1,2},? "
                            r"\d{4}", name, re.IGNORECASE) or \
                        re.fullmatch(
                            r"\d+ (day|week|month|year)s? ago",
                            name, re.IGNORECASE):
                    continue
                match = re.match(
                    r"(?i)^play\s+(.+?)\s+by\s+(.+)$", name)
                if match:
                    play_ctrl = ctrl
                    for part in (clean(match.group(1)),
                                 clean(match.group(2))):
                        if part and part not in [
                                n for n, _c in names]:
                            names.append((part, ctrl))
                    continue
                if " ".join(self._norm_words(name)) in (
                        "song", "track", "single", "album",
                        "playlist", "explicit", "e"):
                    continue
                if name not in [n for n, _c in names]:
                    names.append((name, ctrl))
            if not names:
                continue
            title = names[0][0]
            artist = names[1][0] if len(names) > 1 else ""
            # A band whose second field is an album/duration
            # label still names title+artist when a Play-by
            # control supplied both fields above.
            if not usable(title, artist):
                continue
            confidence = 3 if play_ctrl is not None else (
                2 if artist else (1 if has_duration else 0))
            if not confidence:
                continue
            key = (" ".join(self._norm_words(title)),
                   " ".join(self._norm_words(artist)))
            if key in seen:
                continue
            seen.add(key)
            # Click the title element, never ordered[0]
            # (the row index on numbered rows).
            ctrl = play_ctrl or names[0][1]
            rows.append((band["top"], len(rows), ctrl, title,
                         artist, confidence,
                         play_ctrl is None))
        rows.sort(key=lambda row: (row[0], row[1]))
        return [(ctrl, title, artist, confidence, double)
                for _order, _index, ctrl, title, artist,
                confidence, double in rows]

    def _escape_state(self):
        """Per-skip escape exploration state: rows/cards/
        queries already tried and landed version anchors.
        Repeated context phases must explore new territory,
        not repeat phase 1 identically (overlay70 T03:
        queue_jump=4, same escape four times)."""
        state = getattr(self, "_media_escape_state", None)
        if state is None:
            state = {"rows": set(), "cards": set(),
                     "queries": set(), "artists": [],
                     "albums": [], "scrolls": {},
                     "quick_queries": set(),
                     "play_clicked": 0,
                     "collection_tried": False}
            self._media_escape_state = state
        return state

    def _activate_queue_rows(self, audio, before, rows,
                             action, deadline, how):
        """Activate the first genuinely different row,
        bounded; verify identity changed + playing +
        advancing.  Ambiguous (bare-title) rows consult
        pixels/OCR first and are skipped when unconfirmed."""
        prefer = str(getattr(before, "source_app", "")
                     or "").lower()
        tried = 0
        state = self._escape_state()
        rows = list(rows or [])
        row_index = 0
        while row_index < len(rows):
            ctrl, title, artist, confidence, double = \
                rows[row_index]
            row_index += 1
            if tried >= 3 or self._clock() > deadline:
                break
            row_key = (" ".join(self._norm_words(title)),
                       " ".join(self._norm_words(artist)))
            if row_key in state["rows"]:
                continue
            state["rows"].add(row_key)
            if confidence < 2:
                decision = self._vision_ambiguity(
                    action, title,
                    "queue row identity ambiguous "
                    "(bare title); visual/OCR confirmation "
                    "required before queue jump",
                    media=before)
                if decision is None or not decision.ok:
                    # Refused before delivery: the row is
                    # not burned; a later phase (foreground
                    # repaired, vision budget fresh) may
                    # still try it.
                    state["rows"].discard(row_key)
                    continue
            tried += 1
            try:
                clicked = self._click_control(
                    ctrl, double=double,
                    prefer_invoke=not double,
                    owner_hwnd=self._spotify_hwnd,
                    consequential=True, after_proof=True,
                    expect_kind="button",
                    expect_label=self._element_name(ctrl),
                    vision_candidates=[
                        self._vision_candidate(
                            ctrl, kind="button")])
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(self, "last_media_surface_error",
                              "_activate_queue_rows", exc)
                # One row's click raising (UIA errors can
                # carry empty messages) must not kill the
                # whole escape; try the next row.  Nothing
                # was delivered, so the row stays retryable.
                state["rows"].discard(row_key)
                continue
            if not clicked:
                # Gate refusal / no method delivered: not
                # a tried row, keep it for a later phase.
                state["rows"].discard(row_key)
                continue
            self._sleep(0.4)
            status, media = self._verify_skip(
                audio, action, before, budget_s=5.0)
            if status == "ok" and media is not None and \
                    self._vision_after_skip(
                        action, media, before=before):
                return media, (
                    f"{how} jump to first genuinely "
                    f"different track {media.title} by "
                    f"{media.artist} (row {title!r} by "
                    f"{artist or 'unknown artist'})")
            if status == "unchanged" and \
                    self._clock() <= deadline:
                # A double-click on a split-field text element
                # can merely select the row (or select text)
                # in CEF tracklists: the human then presses
                # Enter on the selected row.  Bounded once per
                # row, foreground re-verified so the key can
                # never land in another app, and acceptance
                # still requires a verified different track.
                try:
                    self._ensure_spotify_foreground(
                        deadline=deadline, force=True)
                    if getattr(self,
                               "_spotify_foreground_state",
                               "") != "background":
                        self.press_key("Enter")
                        self._sleep(0.4)
                        status, media = self._verify_skip(
                            audio, action, before,
                            budget_s=4.0)
                        if status == "ok" and \
                                media is not None and \
                                self._vision_after_skip(
                                    action, media,
                                    before=before):
                            return media, (
                                f"{how} jump selected then "
                                f"Enter played different "
                                f"track {media.title} by "
                                f"{media.artist} "
                                f"(row {title!r})")
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(self, "last_media_surface_error",
                                  "_activate_queue_rows", exc)
            if status != "ok":
                # Row activation in this class of app can
                # merely OPEN the track/album page (identity
                # unchanged) instead of playing it.  A human
                # then presses that page's Play control.
                # Bounded once per row, exact Play names only,
                # and the landing identity must still verify
                # as a genuinely different track.
                followed = self._play_button_followup(
                    audio, before, action, deadline,
                    title, artist)
                if followed is not None:
                    return followed, (
                        f"{how} jump opened then played "
                        f"different track {followed.title} "
                        f"by {followed.artist} (row {title!r})")
            if status == "paused" and media is not None:
                try:
                    audio.media("play", prefer_app=prefer)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_media_surface_error",
                                  "_activate_queue_rows", exc)
                status, media = self._verify_skip(
                    audio, action, before, budget_s=4.0)
                if status == "ok" and media is not None:
                    return media, (
                        f"{how} jump resumed on different "
                        f"track {media.title} by "
                        f"{media.artist}")
            # A failed row may have opened a detail page:
            # the remaining rows are then stale controls
            # from the previous surface, and clicking them
            # dies on the detail page instead of escaping.
            # Rescan and replace them with the live
            # surface's different-track rows (bounded by
            # the same tried cap); an incomplete scan with
            # no detail shape keeps the remaining rows.
            if tried < 3 and self._clock() <= deadline:
                try:
                    _win, fresh_elements = \
                        self._spotify_elements(
                            deadline=deadline, cap=2000)
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(
                        self, "last_media_surface_error",
                        "_activate_queue_rows", exc)
                    fresh_elements = []
                detail = self._non_track_detail_shape(
                    fresh_elements,
                    f"{title} by {artist}" if artist
                    else title)
                fresh_rows = self._queue_track_rows(
                    fresh_elements, before) \
                    if fresh_elements else []
                remaining_keys = {
                    (" ".join(self._norm_words(r[1])),
                     " ".join(self._norm_words(r[2])))
                    for r in rows[row_index:]}
                fresh_keys = {
                    (" ".join(self._norm_words(r[1])),
                     " ".join(self._norm_words(r[2])))
                    for r in fresh_rows}
                if detail or (fresh_rows and
                              not remaining_keys
                              <= fresh_keys):
                    rows = rows[:row_index] + [
                        r for r in fresh_rows
                        if (" ".join(
                            self._norm_words(r[1])),
                            " ".join(
                                self._norm_words(r[2])))
                        not in state["rows"]]
                    if detail and not fresh_rows:
                        break
        return None, f"{how} rows tried={tried} none verified"

    def _play_button_followup(self, audio, before, action,
                              deadline, title, artist):
        """Play control on a page a row click merely opened.
        Exact "Play" / "Play <title> by <artist>" button
        names only; verified different identity or None."""
        self._last_play_followup_clicked = False
        if self._clock() > deadline:
            return None
        try:
            _window, elements = self._spotify_elements(
                deadline=deadline, cap=2000)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_play_button_followup", exc)
            return None
        if self._non_track_detail_shape(
                elements,
                f"{title} by {artist}" if artist else title):
            # Episode/show detail page: its Play resumes
            # the non-track item, never the different
            # track this escape is trying to reach.
            return None
        want = {"play", "resume"}
        if title:
            want.add(" ".join(self._norm_words(
                f"play {title} by {artist}")))
            want.add(" ".join(self._norm_words(
                f"play {title}")))
        candidates = []
        for ctrl in elements or []:
            if self._element_explicitly_hidden(ctrl):
                continue
            if self._element_role(ctrl).lower() not in (
                    "button", "splitbutton", "split button",
                    "hyperlink", "custom", ""):
                continue
            name = " ".join(self._norm_words(
                self._element_name(ctrl)))
            if name in want:
                # Page Play (large, upper area) before the
                # bottom transport Play, which would merely
                # resume the same-song version.
                rect = self._element_rect(ctrl)
                area = ((rect[2] - rect[0])
                        * (rect[3] - rect[1])
                        if rect else 0)
                candidates.append((-area, ctrl))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        try:
            clicked = self._click_control(
                candidates[0][1], prefer_invoke=True,
                owner_hwnd=self._spotify_hwnd,
                consequential=True, after_proof=True,
                expect_kind="button",
                expect_label=self._element_name(
                    candidates[0][1]),
                vision_candidates=[self._vision_candidate(
                    candidates[0][1], kind="button")])
        except TaskCancelled:
            raise
        except Exception as exc:
            _record_error(self, "last_media_surface_error",
                          "_play_button_followup", exc)
            return None
        if not clicked:
            return None
        self._last_play_followup_clicked = True
        # Remember across escape phases: once a page Play
        # has been clicked the context has changed even if
        # it landed the trapped song first, and that button
        # now reads Pause -- a later phase must still press
        # Next in the new context instead of concluding
        # "no page play" and abandoning the escape.
        _state = self._escape_state()
        _state["play_clicked"] = int(
            _state.get("play_clicked") or 0) + 1
        self._sleep(0.4)
        status, media = self._verify_skip(
            audio, action, before, budget_s=5.0)
        if status == "ok" and media is not None and \
                self._vision_after_skip(
                    action, media, before=before):
            return media
        if status == "paused" and media is not None:
            try:
                audio.media(
                    "play",
                    prefer_app=str(getattr(
                        before, "source_app", "")
                        or "").lower())
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_play_button_followup", exc)
            status, media = self._verify_skip(
                audio, action, before, budget_s=4.0)
            if status == "ok" and media is not None:
                return media
        return None

    def _collection_card_jump(self, audio, before, deadline,
                              how, elements):
        """Context surface with no track rows (Home/library
        grids): open the first safe different collection
        card -- liked songs, playlist, album, artist --
        then jump to its first genuinely different track.
        Same-song titled cards are version traps and promo /
        purchase cards are never opened."""
        before_base = self._media_base_key(before)
        banned = ("premium", "upgrade", "advertisement",
                  "purchase", "buy", "subscribe", "offer",
                  "add to", "more options", "more actions")
        nav = {"home", "search", "your library", "library",
               "queue", "settings", "profile",
               "notifications", "now playing", "lyrics",
               "connect", "miniplayer", "full screen"}
        candidates = []
        for index, ctrl in enumerate(elements or []):
            if self._element_explicitly_hidden(ctrl):
                continue
            if self._element_role(ctrl).lower() not in (
                    "button", "hyperlink", "link", "custom",
                    "listitem", ""):
                continue
            name = " ".join(str(
                self._element_name(ctrl) or "").split())
            norm = " ".join(self._norm_words(name))
            if not norm or norm in nav:
                continue
            if any(word in norm for word in banned):
                continue
            if norm.startswith("play "):
                continue
            if len(before_base) >= 3 and (
                    f" {before_base} " in f" {norm} "):
                # Same-song titled card (any version label
                # or parenthetical artist) is a version trap.
                continue
            rect = self._element_rect(ctrl)
            area = ((rect[2] - rect[0]) * (rect[3] - rect[1])
                    if rect else 0)
            if norm == "liked songs":
                rank = 0
            elif "playlist" in norm or "album" in norm:
                rank = 1
            elif area >= 8000:
                rank = 2
            else:
                continue
            candidates.append((rank, index, ctrl, name))
        candidates.sort(key=lambda item: (item[0], item[1]))
        notes = []
        state = self._escape_state()
        fresh_cards = [
            c for c in candidates
            if " ".join(self._norm_words(c[3]))
            not in state["cards"]]
        for _rank, _index, ctrl, name in fresh_cards[:2]:
            state["cards"].add(
                " ".join(self._norm_words(name)))
            if self._clock() > deadline:
                break
            try:
                clicked = self._click_control(
                    ctrl, prefer_invoke=True,
                    owner_hwnd=self._spotify_hwnd,
                    consequential=True, after_proof=True,
                    expect_kind="button",
                    expect_label=name,
                    vision_candidates=[
                        self._vision_candidate(
                            ctrl, kind="button")])
            except TaskCancelled:
                raise
            except Exception as exc:
                notes.append(
                    f"collection {name!r} click failed: "
                    f"{_exc_note(exc)}")
                continue
            if not clicked:
                notes.append(
                    f"collection {name!r} not activated")
                continue
            self._sleep(0.9)
            try:
                _window, fresh = self._spotify_elements(
                    deadline=deadline, cap=2000)
            except Exception as exc:
                notes.append(
                    f"collection {name!r} rescan failed: "
                    f"{_exc_note(exc)}")
                continue
            rows = self._queue_track_rows(fresh, before)
            notes.append(
                f"collection {name!r} rows "
                f"different={len(rows)}")
            if rows:
                media, note = self._activate_queue_rows(
                    audio, before, rows, "next", deadline,
                    f"{how}-collection")
                notes.append(note)
                if media is not None:
                    return media, "; ".join(notes)
            try:
                self.press_key("Alt+Left")
                self._sleep(0.5)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_collection_card_jump", exc)
                break
        return None, "; ".join(notes) or \
            f"{how} no safe collection card"

    def _context_play_then_next(self, audio, before,
                                deadline, how):
        """Page Play, then Next in the new context.

        Opening an artist/album/playlist and pressing Play
        often lands the trapped song first (popular #1 /
        track 1) with a *new queue* behind it.  Discarding
        that because identity did not change immediately
        throws away the human escape; press Next boundedly
        in the new context, verifying a different base song
        each time.  Same-base landings are never accepted."""
        if self._clock() > deadline:
            return None, f"{how} play-then-next: deadline"
        media = self._play_button_followup(
            audio, before, "next", deadline, "", "")
        if media is not None:
            return media, f"{how} page play landed different"
        if not getattr(
                self, "_last_play_followup_clicked", False) \
                and not int(self._escape_state().get(
                    "play_clicked") or 0):
            # No page Play was ever clicked in this escape:
            # no new context was entered, pressing Next here
            # is just blind version skipping under another
            # name.  But a page Play clicked in an earlier
            # phase DID change the context; its button now
            # reads Pause, so this call finds no Play -- that
            # must not abandon the new context.
            return None, f"{how} play-then-next: no page play"
        # Play may have landed the same song in a new
        # context (followup returns None then).  Only press
        # Next when a page Play control actually existed --
        # _play_button_followup already clicked it; check
        # current identity is same-base (context changed
        # cannot be proven from GSMTC alone, but bounded
        # Next presses are the same action the caller is
        # already performing, and acceptance still requires
        # a verified different base song).
        prefer = str(getattr(before, "source_app", "")
                     or "").lower()
        for _press in range(3):
            if self._clock() > deadline:
                break
            try:
                audio.media("next", prefer_app=prefer)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_context_play_then_next", exc)
                break
            self._sleep(0.4)
            status, landed = self._verify_skip(
                audio, "next", before, budget_s=4.0)
            if status == "ok" and landed is not None and \
                    self._vision_after_skip(
                        "next", landed, before=before):
                return landed, (
                    f"{how} context play then next landed "
                    f"different {landed.title} by "
                    f"{landed.artist}")
            if status not in ("version", "unchanged"):
                break
        return None, f"{how} play-then-next none verified"

    def _context_rows_jump(self, audio, before, deadline,
                           how, elements=None):
        """Scan a context surface and jump to its first
        genuinely different track; (media, note).

        Exploration, not repetition: rows already tried in
        earlier phases are skipped, a truncated scan widens
        once, virtualised lists are scrolled (bounded pages,
        deeper each phase), rows that all fail fall through
        to context-play-then-next and collection cards."""
        notes = []
        state = self._escape_state()
        for page in range(3):
            if elements is None or page:
                try:
                    cap = 4200 if getattr(
                        self, "_spotify_last_scan_truncated",
                        False) else 2000
                    _window, elements = \
                        self._spotify_elements(
                            deadline=deadline, cap=cap)
                except Exception as exc:
                    return None, (
                        f"{how} rescan failed: "
                        f"{_exc_note(exc)}")
            rows = self._queue_track_rows(elements, before)
            fresh_rows = [
                r for r in rows
                if (" ".join(self._norm_words(r[1])),
                    " ".join(self._norm_words(r[2])))
                not in state["rows"]]
            notes.append(
                f"{how} page{page} rows different="
                f"{len(rows)} fresh={len(fresh_rows)}")
            if fresh_rows:
                media, note = self._activate_queue_rows(
                    audio, before, fresh_rows, "next",
                    deadline, how)
                notes.append(note)
                if media is not None:
                    return media, "; ".join(notes)
            if page >= 2 or self._clock() > deadline:
                break
            # Below-the-fold territory: scroll and rescan.
            # Depth is remembered per surface so later phases
            # go deeper instead of re-reading page one.
            depth = state["scrolls"].get(how, 0)
            if depth >= 6:
                break
            state["scrolls"][how] = depth + 1
            try:
                self.scroll("down", 4)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_context_rows_jump", exc)
                break
            self._sleep(0.6)
        media, note = self._context_play_then_next(
            audio, before, deadline, how)
        notes.append(note)
        if media is not None:
            return media, "; ".join(notes)
        media, note = self._collection_card_jump(
            audio, before, deadline, how, elements)
        notes.append(note)
        return media, "; ".join(notes)

    def _spotify_search_context_jump(self, audio, before,
                                     deadline):
        """Change context by searching the artist (never the
        trapped song title, whose results are the versions
        themselves) and playing a different track from the
        artist/search surface.  This is the escape a human
        uses when queue, album and artist links all lead
        back to versions of the same song."""
        # Anchor candidates: before artist (split multi-
        # artist/feat fields) plus artists of landed
        # versions -- after version skips the now-playing
        # artist may be a compilation/uploader, and the
        # original artist may only appear in a landed
        # version.  Each phase tries an untried query.
        state = self._escape_state()
        candidates = []
        raw_artists = [str(getattr(before, "artist", "")
                           or "")] + list(state["artists"])
        for raw in raw_artists:
            for part in re.split(
                    r"\s*(?:,|&|/| feat\.? | ft\.? |"
                    r" featuring )\s*", raw,
                    flags=re.IGNORECASE):
                part = part.strip()
                if part and part.lower() not in [
                        c.lower() for c in candidates]:
                    candidates.append(part)
        artist = next(
            (c for c in candidates
             if c.lower() not in state["queries"]), "")
        if not artist:
            return None, (
                "search-context: no untried artist anchor "
                f"({candidates})")
        state["queries"].add(artist.lower())
        if self._clock() > deadline:
            return None, "search-context: deadline"
        # Focused typing with read-back first; "search text
        # did not land" / empty placeholder with no results
        # shape moves to alternate navigation (search URI,
        # then quick-search overlay) with the same anchor
        # instead of consuming it on one failed route.
        nav_notes = []

        def search_landed(elements):
            if self._queue_track_rows(elements, before):
                return True
            norm_artist = " ".join(
                self._norm_words(artist))
            return any(
                " ".join(self._norm_words(
                    self._element_name(ctrl)))
                .startswith(norm_artist)
                for ctrl in elements or []
                if self._element_name(ctrl))

        method = self._navigate_search_alternates(
            artist, deadline, nav_notes,
            ("search_box", "search_uri", "ctrl_k"),
            success=search_landed)
        self._sleep(0.9)
        media, note = self._context_rows_jump(
            audio, before, deadline, "search-artist")
        note = "; ".join(
            nav_notes + [note] if nav_notes else [note])
        if media is None and method == "ctrl_k":
            self._ensure_quick_search_closed()
        if media is not None:
            return media, note
        # Search surface may show only the artist card:
        # open it, then its popular/track rows are context.
        try:
            _window, elements = self._spotify_elements(
                deadline=deadline, cap=2000)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_spotify_search_context_jump", exc)
            return None, note
        card = None
        for ctrl in elements or []:
            if self._element_explicitly_hidden(ctrl):
                continue
            if self._element_role(ctrl).lower() not in (
                    "button", "hyperlink", "link",
                    "custom", "listitem", ""):
                continue
            name = " ".join(str(
                self._element_name(ctrl) or "").split())
            # Composite cards: "Artist • N listeners",
            # "Artist, Artist" -- exact-name only missed
            # the real card.
            norm_name = " ".join(self._norm_words(name))
            norm_artist = " ".join(
                self._norm_words(artist))
            if norm_name == norm_artist or \
                    norm_name.startswith(norm_artist + " "):
                card = ctrl
                break
        if card is None or self._clock() > deadline:
            return None, note + "; no artist card"
        try:
            card_clicked = self._click_control(
                card, prefer_invoke=True,
                owner_hwnd=self._spotify_hwnd,
                consequential=True, after_proof=True,
                expect_kind="button",
                expect_label=self._element_name(card),
                vision_candidates=[self._vision_candidate(
                    card, kind="button")])
        except TaskCancelled:
            raise
        except Exception as exc:
            return None, note + (
                "; artist card click failed: "
                f"{_exc_note(exc)}")
        if not card_clicked:
            return None, note + "; artist card not activated"
        self._sleep(0.9)
        media, card_note = self._context_rows_jump(
            audio, before, deadline, "search-artist-page")
        return media, note + "; " + card_note

    def _spotify_home_context_jump(self, audio, before,
                                   deadline):
        """Last context change: Home / library surface and
        its first genuinely different track row.  Bounded,
        verified; never a purchase/promo control."""
        if self._clock() > deadline:
            return None, "home-context: deadline"
        try:
            _window, elements = self._spotify_elements(
                deadline=deadline, cap=1600)
        except Exception as exc:
            return None, f"home-context scan failed: {_exc_note(exc)}"
        nav = None
        for wanted in ("home", "your library", "library",
                       "liked songs"):
            for ctrl in elements or []:
                if self._element_explicitly_hidden(ctrl):
                    continue
                if self._element_role(ctrl).lower() not in (
                        "button", "hyperlink", "link",
                        "custom", "listitem", ""):
                    continue
                name = " ".join(self._norm_words(
                    self._element_name(ctrl)))
                if name == wanted:
                    nav = ctrl
                    break
            if nav is not None:
                break
        if nav is None:
            return None, "home-context: no home/library nav"
        try:
            nav_clicked = self._click_control(
                nav, prefer_invoke=True,
                owner_hwnd=self._spotify_hwnd,
                consequential=True, after_proof=True,
                expect_kind="button",
                expect_label=self._element_name(nav),
                vision_candidates=[self._vision_candidate(
                    nav, kind="button")])
        except TaskCancelled:
            raise
        except Exception as exc:
            return None, (
                "home-context: nav click failed: "
                f"{_exc_note(exc)}")
        if not nav_clicked:
            return None, "home-context: nav not activated"
        self._sleep(0.9)
        return self._context_rows_jump(
            audio, before, deadline, "home-context")

    def _quick_band_identity(self, band):
        """(title, artist, kind) from one quick-search band.

        Overlay rows read title, then "Song - Artist" (or a
        bare artist), with a kind badge.  Only a row whose
        kind is a song/track -- or unnamed with an artist
        field -- is a playable track identity; playlist /
        album / artist / episode rows return kind set so
        the caller never plays them as tracks."""
        ordered = sorted(
            band["items"],
            key=lambda it: (round(it[3][0] / 60.0),
                            it[3][1], it[3][0]))
        names = []
        for _ctrl, name, _role, _rect in ordered:
            if name not in names:
                names.append(name)
        if not names:
            return "", "", ""
        title = names[0]
        artist = ""
        kind = ""
        for name in names[1:]:
            words = self._norm_words(name)
            if not words:
                continue
            head = words[0]
            if head in ("song", "track") and len(words) > 1:
                kind = "track"
                if not artist:
                    artist = " ".join(words[1:])
            elif head in ("playlist", "album", "artist",
                          "episode", "podcast", "single",
                          "profile", "show"):
                kind = head
                if len(words) > 1 and not artist:
                    artist = " ".join(words[1:])
            elif head in ("song", "track"):
                kind = "track"
            elif not artist and not re.fullmatch(
                    r"\d{1,3}:\d{2}(:\d{2})?", name.strip()):
                artist = name
        return title, artist, kind

    def _spotify_quick_search_context_jump(
            self, audio, before, deadline):
        """Escape via the app's own quick-search overlay.

        The overlay is the one surface that reliably lists
        genuinely different tracks by the same artist with
        kind labels, and it advertises its own activation
        (Down to highlight, Shift+Enter to play).  Search
        an untried landed-artist anchor, pick the first
        band that is a track with a different base title,
        navigate the highlight onto it, play it, and accept
        only a verified different playing identity.  The
        overlay is closed again on every failure path."""
        state = self._escape_state()
        anchors = list(state.get("artists") or [])
        if before is not None and before.artist:
            anchors.append(before.artist)
        tried = state.setdefault("quick_queries", set())
        query = ""
        for anchor in anchors:
            key = " ".join(self._norm_words(anchor))
            if key and key not in tried:
                query = anchor
                tried.add(key)
                break
        if not query:
            return None, "quick-context: anchors exhausted"
        if self._clock() > deadline:
            return None, "quick-context: deadline"
        self._ensure_spotify_foreground(
            deadline=deadline, force=True)
        if getattr(self, "_spotify_foreground_state",
                   "") == "background":
            return None, "quick-context: app not foreground"
        try:
            if not self._quick_search_already_open(deadline):
                self.press_key("ctrl+k")
        except Exception as exc:
            return None, f"quick-context: open failed {_exc_note(exc)}"
        self._spotify_quick_search_open = True
        self._sleep(0.5)
        # Focus the overlay box and replace any leftover
        # query, with typed read-back: typing at whatever
        # page sits behind the overlay (an episode detail
        # page, focus elsewhere) is how the anchor query
        # silently never landed and the bands/highlight
        # belonged to an earlier search.
        box = self._wait_for_spotify_search_box(
            timeout_polls=6, deadline=deadline)
        try:
            typed_state = self._focus_and_type_search(
                box, query, deadline)
        except TaskCancelled:
            self._ensure_quick_search_closed()
            raise
        except Exception as exc:
            # Typing proved wrong: alternate navigation
            # (page search box, then search URI) with the
            # same anchor instead of dying on this route.
            self._ensure_quick_search_closed()
            notes = [
                f"quick-context type did not land: "
                f"{_exc_note(exc)}"]
            method = self._navigate_search_alternates(
                query, deadline, notes,
                ("search_box", "search_uri"),
                success=lambda els: bool(
                    self._queue_track_rows(els, before)))
            if method:
                media, note = self._context_rows_jump(
                    audio, before, deadline,
                    "search-artist")
                return media, "; ".join(notes + [note])
            return None, "; ".join(notes)
        self._sleep(0.9)
        try:
            _window, elements = self._spotify_elements(
                deadline=deadline, cap=2600)
        except Exception as exc:
            self._ensure_quick_search_closed()
            return None, f"quick-context scan failed: {_exc_note(exc)}"
        bands = self._overlay_bands(elements)
        chosen = None
        for index, band in enumerate(bands[:14]):
            title, artist, kind = self._quick_band_identity(
                band)
            if not title or kind not in ("", "track"):
                continue
            if kind == "" and not artist:
                continue
            if self._base_title_key(title, artist) == \
                    self._base_title_key(
                        before.title, before.artist):
                continue
            row_key = (" ".join(self._norm_words(title)),
                       " ".join(self._norm_words(artist)))
            if row_key in state["rows"]:
                continue
            chosen = (index, title, artist)
            state["rows"].add(row_key)
            break
        if chosen is None:
            self._ensure_quick_search_closed()
            if typed_state != "match":
                # No different band and the typed query was
                # never read back: the typing may not have
                # landed at all.  Alternate navigation with
                # the same anchor before giving up on it.
                notes = [
                    f"quick-context {query!r}: no different "
                    f"track band in {len(bands)} bands, "
                    "typed query unconfirmed"]
                method = self._navigate_search_alternates(
                    query, deadline, notes,
                    ("search_box", "search_uri"),
                    success=lambda els: bool(
                        self._queue_track_rows(els, before)))
                if method:
                    media, note = self._context_rows_jump(
                        audio, before, deadline,
                        "search-artist")
                    return media, "; ".join(notes + [note])
                return None, "; ".join(notes)
            return None, (
                f"quick-context {query!r}: no different "
                f"track band in {len(bands)} bands")
        index, title, artist = chosen
        # Highlight starts on the first result; Down moves
        # it.  Re-scan selection when readable.  A mismatch
        # is corrected, not died on: navigate Up/Down from
        # the band selection actually sits on, bounded,
        # and if the highlight ends on a different
        # genuinely-different track band, play that band
        # (the goal is a different track, not this row).
        # Only a highlight stuck on a same-base / non-track
        # band refuses -- never play whatever is highlighted
        # blind.
        def selected_band(elements_):
            bands_ = self._overlay_bands(elements_)
            for pos, band in enumerate(bands_):
                if any(self._element_selected(it[0])
                       for it in band["items"]):
                    return pos, band, [
                        it[1] for it in band["items"]
                        if self._element_selected(it[0])]
            names_ = [
                self._element_name(ctrl)
                for ctrl in elements_ or []
                if self._element_selected(ctrl)
                and self._element_name(ctrl)]
            for pos, band in enumerate(bands_):
                band_title, _a, _k = \
                    self._quick_band_identity(band)
                if any(
                        " ".join(self._norm_words(band_title))
                        in " ".join(self._norm_words(name))
                        for name in names_):
                    return pos, band, names_
            return None, None, names_

        try:
            for _step in range(index):
                if self._clock() > deadline:
                    break
                self.press_key("Down")
                self._sleep(0.12)
            for _correction in range(3):
                _window, elements = self._spotify_elements(
                    deadline=deadline, cap=2600)
                pos, band, selected_names = \
                    selected_band(elements)
                if pos is None or pos == index:
                    break
                delta = index - pos
                key = "Down" if delta > 0 else "Up"
                for _step in range(min(abs(delta), 14)):
                    if self._clock() > deadline:
                        break
                    self.press_key(key)
                    self._sleep(0.12)
            else:
                _window, elements = self._spotify_elements(
                    deadline=deadline, cap=2600)
                pos, band, selected_names = \
                    selected_band(elements)
        except TaskCancelled:
            self._ensure_quick_search_closed()
            raise
        except Exception as exc:
            self._ensure_quick_search_closed()
            return None, (
                f"quick-context: highlight failed {_exc_note(exc)}")
        if pos is not None and pos != index and \
                band is not None:
            band_title, band_artist, band_kind = \
                self._quick_band_identity(band)
            if band_title and band_kind in ("", "track") \
                    and not (band_kind == ""
                             and not band_artist) \
                    and self._base_title_key(
                        band_title, band_artist) != \
                    self._base_title_key(
                        before.title, before.artist):
                # Highlight is verifiably on another
                # different track: adopt it.
                title, artist, index = \
                    band_title, band_artist, pos
                state["rows"].add((
                    " ".join(self._norm_words(title)),
                    " ".join(self._norm_words(artist))))
            else:
                self._ensure_quick_search_closed()
                return None, (
                    "quick-context: highlight not on chosen "
                    f"row {title!r} after correction "
                    f"(selected {selected_names[:2]!r})")
        elif selected_names and pos is None and not any(
                self._base_title_key(name) ==
                self._base_title_key(title, artist)
                or " ".join(self._norm_words(title)) in
                " ".join(self._norm_words(name))
                for name in selected_names):
            self._ensure_quick_search_closed()
            return None, (
                "quick-context: highlight not on chosen "
                f"row {title!r} (selected "
                f"{selected_names[:2]!r})")
        self._vision_trigger_ambiguity(
            reason="quick-search context escape plays a "
                   "different track row",
            label=title, kind="track",
            rect=self._spotify_rect_tuple(),
            observed_label=title)
        try:
            self.press_key("shift+enter")
        except Exception as exc:
            self._ensure_quick_search_closed()
            return None, f"quick-context: play failed {_exc_note(exc)}"
        self._sleep(0.5)
        # Identity change can lag the activation by seconds
        # on a loaded machine; the verify budget is a grace
        # budget of its own, not whatever the phase deadline
        # had left.  If it still misses, close the overlay
        # (settling the surface, and time passes) and
        # re-verify once: a different-base track playing and
        # advancing after the escape is the end state, while
        # same-base / ad / episode / paused / frozen
        # landings keep their non-ok status and reject.
        status, media = self._verify_skip(
            audio, "next", before, budget_s=10.0)
        if status == "ok" and media is not None and \
                self._vision_after_skip(
                    "next", media, before=before):
            closed = self._ensure_quick_search_closed()
            return media, (
                f"quick-context jump to different track "
                f"{media.title} by {media.artist} "
                f"(row {title!r} by {artist or 'unknown'}; "
                f"overlay {'closed' if closed else 'remained open after bounded close recovery'})")
        closed = self._ensure_quick_search_closed()
        late = self._late_skip_acceptance(
            audio, "next", before, budget_s=8.0)
        if late is not None:
            return late, (
                f"quick-context jump to different track "
                f"{late.title} by {late.artist} "
                f"(row {title!r} by {artist or 'unknown'}; "
                f"late landing after overlay "
                f"{'close' if closed else 'close recovery'})")
        return None, (
            f"quick-context {query!r} row {title!r} "
            f"landed status={status}; overlay "
            f"{'closed' if closed else 'remained open after bounded close recovery'}")

    def _spotify_collection_context_jump(
            self, audio, before, deadline):
        """Escape into the user's own collection surface
        (liked songs) via the app's URI route, then its
        first genuinely different track row.  Once per
        escape; bounded and verified like every phase."""
        state = self._escape_state()
        if state.get("collection_tried"):
            return None, "collection-context: already tried"
        state["collection_tried"] = True
        if self._clock() > deadline:
            return None, "collection-context: deadline"
        launch = getattr(self, "_launch", None)
        if not callable(launch):
            return None, "collection-context: no URI route"
        try:
            if launch("spotify:collection:tracks") is False:
                return None, "collection-context: launch refused"
        except TaskCancelled:
            raise
        except Exception as exc:
            return None, (
                f"collection-context launch failed: {_exc_note(exc)}")
        self._sleep(1.0)
        self._ensure_spotify_foreground(
            deadline=deadline, force=True)
        return self._context_rows_jump(
            audio, before, deadline, "collection-context")

    def _spotify_queue_jump(self, audio, action, before,
                            deadline, phase=0):
        """Escape a same-song version queue generally.

        Inspect the app's own queue/context UI and jump to
        the first genuinely different track; if the queue
        holds only versions (or no queue surface exists),
        change context via the album/artist surface and
        play its first different track.  Bounded by
        ``deadline``; returns (media, note), media None when
        no verified different track could be started -- the
        caller then continues bounded skipping and errors
        honestly, never claiming a version as next."""
        if action != "next":
            return None, "queue jump is next-only"
        notes = []
        try:
            self._ensure_spotify_foreground(
                deadline=deadline, force=True)
            _window, elements = self._spotify_elements(
                deadline=deadline, cap=1600)
        except Exception as exc:
            return None, f"queue inspection unavailable: {_exc_note(exc)}"
        names = [" ".join(self._norm_words(
            self._element_name(ctrl)))
            for ctrl in elements or []]
        # "now playing" is the transport bar, not queue-open
        # proof: counting it meant the queue button was
        # never clicked.
        queue_open = any(name in (
            "next up", "your queue", "playing next",
            "next in queue")
            for name in names)
        if not queue_open:
            queue_button = None
            for ctrl in elements or []:
                if self._element_explicitly_hidden(ctrl):
                    continue
                role = self._element_role(ctrl).lower()
                if role not in ("button", "hyperlink",
                                "link", "custom", ""):
                    continue
                name = " ".join(self._norm_words(
                    self._element_name(ctrl)))
                if name in ("queue", "open queue",
                            "show queue", "view queue",
                            "play queue"):
                    queue_button = ctrl
                    break
            if queue_button is not None:
                # Invoke first, coordinate click on retry;
                # a pattern returning True is not proof the
                # queue surface opened -- verify by rescan
                # (heading or track rows) before judging rows.
                for attempt in range(2):
                    try:
                        self._click_control(
                            queue_button,
                            prefer_invoke=(attempt == 0),
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True,
                            after_proof=True,
                            expect_kind="button",
                            expect_label=self._element_name(
                                queue_button),
                            vision_candidates=[
                                self._vision_candidate(
                                    queue_button,
                                    kind="button")])
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        # A raising click (empty-message
                        # UIA errors included) must not
                        # kill the whole context escape.
                        notes.append(
                            "queue click failed: "
                            f"{_exc_note(exc)}")
                        break
                    self._sleep(0.7)
                    try:
                        _window, elements = \
                            self._spotify_elements(
                                deadline=deadline, cap=2000)
                    except Exception as exc:
                        notes.append(
                            f"queue rescan failed: {_exc_note(exc)}")
                        break
                    fresh_names = [
                        " ".join(self._norm_words(
                            self._element_name(ctrl)))
                        for ctrl in elements or []]
                    if any(name in (
                            "next up", "your queue",
                            "playing next", "next in queue")
                            for name in fresh_names) or \
                            self._queue_track_rows(
                                elements, before):
                        queue_open = True
                        break
                    notes.append(
                        "queue surface did not open on "
                        f"attempt {attempt + 1}")
                    # Re-resolve the button from fresh scan.
                    queue_button = next(
                        (ctrl for ctrl in elements or []
                         if " ".join(self._norm_words(
                             self._element_name(ctrl)))
                         in ("queue", "open queue",
                             "show queue", "view queue",
                             "play queue")), queue_button)
            else:
                notes.append("no queue control exposed")
        # Reserve the tail of the phase budget for the
        # strong escapes: queue/album/artist surfaces can
        # burn a whole phase on repeated large scans and
        # verifies, leaving search/home/quick-search --
        # the surfaces that actually change context --
        # never reached before the deadline.
        early_deadline = deadline
        if deadline - self._clock() > 24.0:
            early_deadline = deadline - 18.0
        if queue_open:
            try:
                media, note = self._context_rows_jump(
                    audio, before, early_deadline, "queue",
                    elements=elements)
            except TaskCancelled:
                raise
            except Exception as exc:
                media, note = None, (
                    "queue activate failed: "
                    f"{_exc_note(exc)}")
            notes.append(note)
            if media is not None:
                return media, "; ".join(notes)
        # Change context: album/artist surface of the current
        # track, then its first genuinely different track.
        if self._clock() > deadline:
            return None, "; ".join(notes)
        targets = []
        state = self._escape_state()
        albums = [str(getattr(before, "album", "")
                      or "").strip()] + list(state["albums"])
        artists = [str(getattr(before, "artist", "")
                       or "").strip()] + list(state["artists"])
        albums = [a.lower() for a in albums if a]
        artists = [a.lower() for a in artists if a]
        for ctrl in elements or []:
            if self._element_explicitly_hidden(ctrl):
                continue
            role = self._element_role(ctrl).lower()
            if role not in ("button", "hyperlink", "link",
                            "custom", "listitem", ""):
                continue
            name = " ".join(str(
                self._element_name(ctrl) or "").split())
            norm = " ".join(self._norm_words(name))
            if norm in ("go to album", "go to artist"):
                targets.append((0, ctrl, norm))
            elif name.lower() in albums:
                targets.append((1, ctrl, "album"))
            elif name.lower() in artists:
                targets.append((2, ctrl, "artist"))
        targets.sort(key=lambda item: item[0])
        # Dedupe by kind: duplicate album links filled the
        # two slots and artist was never tried.
        deduped = []
        seen_kinds = set()
        for item in targets:
            if item[2] in seen_kinds:
                continue
            seen_kinds.add(item[2])
            deduped.append(item)
        for _rank, ctrl, kind in deduped[:3]:
            if self._clock() > early_deadline:
                break
            try:
                clicked = self._click_control(
                    ctrl, prefer_invoke=True,
                    owner_hwnd=self._spotify_hwnd,
                    consequential=True, after_proof=True,
                    expect_kind="button",
                    expect_label=self._element_name(ctrl)
                    or kind,
                    vision_candidates=[
                        self._vision_candidate(
                            ctrl, kind="button")])
            except TaskCancelled:
                raise
            except Exception as exc:
                notes.append(
                    f"context {kind} click failed: "
                    f"{_exc_note(exc)}")
                continue
            if not clicked:
                continue
            self._sleep(0.9)
            try:
                _window, fresh = self._spotify_elements(
                    deadline=deadline, cap=2000)
            except Exception as exc:
                notes.append(
                    f"context {kind} rescan failed: {_exc_note(exc)}")
                continue
            try:
                media, note = self._context_rows_jump(
                    audio, before, early_deadline,
                    f"context-{kind}", elements=fresh)
            except TaskCancelled:
                raise
            except Exception as exc:
                media, note = None, (
                    f"context-{kind} activate failed: "
                    f"{_exc_note(exc)}")
            notes.append(note)
            if media is not None:
                return media, "; ".join(notes)
            # Back to the previous surface for any next
            # context candidate / continued skipping.
            try:
                self.press_key("Alt+Left")
                self._sleep(0.5)
                _window, elements = self._spotify_elements(
                    deadline=deadline, cap=1600)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_spotify_queue_jump", exc)
                break
        # Stronger context escapes, in human order: search
        # the artist for a different track, then Home /
        # library.  Queue+album+artist-link surfaces can all
        # be version traps (smoke T03 queue_jump=1, still
        # the same song after 14 skips); stopping there and
        # blind-skipping is the failure, not the bound.
        strong = [self._spotify_quick_search_context_jump,
                  self._spotify_search_context_jump,
                  self._spotify_home_context_jump,
                  self._spotify_collection_context_jump]
        rotate = phase % len(strong)
        strong = strong[rotate:] + strong[:rotate]
        for phase_fn in strong:
            if self._clock() > deadline:
                break
            # A previous phase's activation may have landed
            # after its own verify window: accept the proven
            # different track instead of driving another
            # surface over it.
            late = self._late_skip_acceptance(
                audio, action, before, budget_s=6.0)
            if late is not None:
                notes.append(
                    "late landing accepted between context "
                    f"phases: {late.title} by {late.artist}")
                return late, "; ".join(notes)
            try:
                media, note = phase_fn(audio, before, deadline)
            except TaskCancelled:
                raise
            except Exception as exc:
                media, note = None, f"context phase failed: {_exc_note(exc)}"
            notes.append(note)
            if media is not None:
                return media, "; ".join(notes)
        return None, "; ".join(notes) or "queue jump no-op"

    def _ensure_quick_search_closed(self, budget_s=12.0,
                                    detect=False) -> bool:
        """Guaranteed bounded close of a leftover quick-search
        overlay, on success, error and follow-up paths alike.

        With ``detect`` the surface is scanned once even when
        this routine did not open the overlay (flag reset /
        fresh surface / earlier command errored): hints
        present means close it, a complete hint-free scan
        means already closed, a truncated scan is unknown --
        Escape is still tried on the verified-foreground
        media window and the result is only claimed when a
        later scan proves absence.  Returns verified-closed.
        """
        if getattr(self, "_spotify_quick_search_open", False):
            closed = self._close_quick_search_overlay(
                self._clock() + max(6.0, float(budget_s)))
            self._spotify_overlay_stuck = not closed
            return closed
        if not detect:
            return True
        try:
            if not self._spotify_window_candidates():
                return True
        except Exception as exc:
            # Enumeration failed: "verified closed" would
            # be fabricated.  Unknown stays not-closed.
            self.last_overlay_error = (
                "overlay window check failed: "
                + _exc_note(exc))
            self._spotify_overlay_stuck = True
            return False
        try:
            _win, elements = self._spotify_elements(
                deadline=self._clock() + 4.0, cap=2600)
            state = self._overlay_state(elements)
        except TaskCancelled:
            raise
        except Exception as exc:
            self.last_overlay_error = (
                "overlay detect scan failed: "
                + _exc_note(exc))
            return False
        if state == "absent":
            return True
        self._last_overlay_detected = True
        # Present, or unknown from a truncated scan: drive
        # the close ladder; it only claims success on a
        # verified-absent rescan.
        self._spotify_quick_search_open = True
        closed = self._close_quick_search_overlay(
            self._clock() + max(6.0, float(budget_s)))
        self._spotify_overlay_stuck = not closed
        return closed

    def _late_skip_acceptance(self, audio, action, before,
                              budget_s=8.0):
        """Accept a landing that arrived after an escape's
        own verification window (identity lag, overlay-close
        scans, a queued activation starting late).

        Acceptance is the same proof as any skip, never
        weaker: a first read must already show a different
        BASE title (same-song versions never accept), then
        _verify_skip must prove that identity playing AND
        advancing across samples -- advertisements,
        episodes, insertion fragments, paused and frozen /
        stale-position landings all return their non-ok
        status and are rejected here.  One cheap read when
        nothing changed, so callers can poll between escape
        phases without burning a verify budget each time.
        """
        prefer = str(getattr(before, "source_app", "")
                     or "").lower()
        current = self._safe_now_playing(
            audio, prefer_app=prefer)
        if current is None or not \
                self._skip_identity_changed(before, current):
            return None
        status, media = self._verify_skip(
            audio, action, before, budget_s=budget_s)
        if status == "ok" and media is not None and \
                self._vision_after_skip(
                    action, media, before=before):
            return media
        return None

    def _media_skip(self, audio, action, before) -> str:
        """Next/previous, verified end to end.

        A queue full of same-base-title versions (the
        natural result of playing a track from search) is
        skipped past version by version, fast-polled per
        press -- but blind skipping through a version trap
        (smoke T03: 15 skips, still the same song) is what a
        human stops doing: after a few proven versions the
        queue/context UI is inspected and the first genuinely
        different track is jumped to (or context changed),
        bounded; only a queue that is truly all versions
        after every bound ends in an honest error.
        Identity change must still verify playing+advancing;
        ads/episodes are handled bounded, never accepted."""
        # Effective before-identity: a blank pre-press
        # read-back (track ended / session transitioning)
        # falls back to the remembered identity; with neither,
        # identity change can never be proven, so press once,
        # consult pixels, and report unverified -- never pass
        # a landing title (possibly a same-song version) as
        # the next track.
        before_known = before is not None and bool(
            (getattr(before, "title", "") or "").strip())
        remembered = False
        insertion_before = None
        if before_known and self._media_insertion_like(before):
            # An advertisement / short fragment is playing:
            # the identity to move on from is the last
            # genuine track, not the insertion.  Measuring
            # from the insertion accepted a same-base-song
            # version landing after it as the next track
            # (smoke 20261222-040916 T03).  With no genuine
            # anchor the pre-insertion track is unknown and
            # identity change cannot be proven.
            insertion_before = before
            anchor = self._genuine_anchor_for(before)
            if anchor is not None and \
                    self._media_key(anchor) != \
                    self._media_key(before):
                before = anchor
                remembered = True
            else:
                before_known = False
        if not before_known and insertion_before is None:
            memory = self._remembered_media()
            if memory is not None and \
                    self._media_genuine_track(memory):
                before = memory
                before_known = True
                remembered = True
        if not before_known:
            self._vision_ambiguity(
                action, "",
                "now-playing identity unknown before skip; "
                "cannot prove identity change", media=before)
            pressed = False
            # Directional skip is safe through every method
            # (session, app transport, media key); only the
            # identity-change claim is unverified.
            for attempt in (
                    lambda: audio.media(action, prefer_app=""),
                    lambda: self._click_transport_skip(action),
                    lambda: self.press_key(
                        "media_next" if action == "next"
                        else "media_previous")):
                try:
                    if attempt() is not False:
                        pressed = True
                        break
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_media_surface_error",
                                  "_media_skip", exc)
                    continue
            landed = None
            for _ in range(12):
                self._sleep(0.25)
                landed = self._safe_now_playing(
                    audio, prefer_app="")
                if landed is not None and \
                        (landed.title or "").strip():
                    break
            if landed is not None and \
                    (landed.title or "").strip():
                self._vision_ambiguity(
                    action, landed.title,
                    "skip landed but before-identity was "
                    "unknown; identity change unverified",
                    media=landed)
                self._foreground_media_final(landed, action)
            exc = SurfaceUnavailable(
                "skips=1 version_skips=0 | "
                f"{action} pressed={int(pressed)} but "
                "before-identity unknown and no remembered "
                "identity; identity change could not be "
                "verified (unverified) "
                "(not claiming next track)")
            exc.retryable = False
            raise exc
        source = str(getattr(before, "source_app", "")
                     or "").lower()
        attempts = [("media session",
                     lambda: audio.media(
                         action,
                         prefer_app=str(getattr(
                             before, "source_app", "")
                             or "").lower()))]
        if not source or "spotify" in source:
            attempts.append(
                ("app transport control",
                 lambda: self._click_transport_skip(action)))
        attempts.append(
            ("media key",
             lambda: self.press_key(
                 "media_next" if action == "next"
                 else "media_previous")))
        notes = []
        if insertion_before is not None:
            notes.append(
                f"insertion playing before skip "
                f"({insertion_before.title} by "
                f"{insertion_before.artist}); measuring from "
                f"last genuine track {before.title} by "
                f"{before.artist}")
        last = insertion_before or before
        pre = insertion_before or before
        presses = 0
        version_skips = 0
        method_index = 0
        session_worked = False
        total_deadline = self._clock() + 60.0
        max_presses = 28
        queue_tried = False
        # Fresh escape exploration per skip command.
        self._media_escape_state = None
        queue_jumps = 0
        queue_note = ""
        non_track_landings = 0

        def evidence(media, how):
            # Last gate on every route into evidence: an
            # advertisement / episode / insertion identity
            # is never claimed as the next track, however
            # it was verified upstream.
            reject = self._skip_landing_reject_reason(
                media, before)
            if reject:
                raise SurfaceUnavailable(
                    f"skips={presses} "
                    f"version_skips={version_skips} "
                    f"queue_jump={queue_jumps} | {action} "
                    f"landed on {reject} playback "
                    f"({media.title} by {media.artist}); "
                    "not claiming next track")
            overlay_note = ""
            if getattr(self, "_spotify_quick_search_open",
                       False):
                closed = self._ensure_quick_search_closed()
                overlay_note = (
                    "; quick-search overlay closed" if closed
                    else "; quick-search overlay remained open "
                    "after bounded close recovery (overlay "
                    "close not verified)")
                # The close itself must not silently undo
                # the proven landing (edge click pausing /
                # navigating): a titled post-close read-back
                # that contradicts the landing is an honest
                # error, never evidence over it.  A blank
                # transient read-back proves nothing either
                # way and keeps the structured proof.
                after = self._safe_now_playing(
                    audio, prefer_app=source)
                if after is not None and \
                        (after.title or "").strip() and (
                        not after.playing
                        or self._same_base_song(before, after)
                        or self._skip_landing_reject_reason(
                            after, before)):
                    raise SurfaceUnavailable(
                        f"skips={presses} "
                        f"version_skips={version_skips} "
                        f"queue_jump={queue_jumps} | {action} "
                        "landing disturbed by overlay close: "
                        f"still {after.title} by "
                        f"{after.artist} "
                        f"({'playing' if after.playing else 'paused'})"
                        f"{overlay_note}")
            foreground = self._foreground_media_final(
                media, action)
            return (
                f"evidence: skips={presses} "
                f"version_skips={version_skips} "
                f"queue_jump={queue_jumps} | playback "
                f"playing: {media.title} by {media.artist} "
                f"({action} verified {how}: identity changed "
                f"and advancing (from {before.title} by "
                f"{before.artist}"
                f"{', remembered identity' if remembered else ''})"
                f"{self._short_item_note(media)}"
                f"{overlay_note}"
                f"{foreground})"
                # Escape/vision history is diagnostics beside
                # the verified landing, not a second verdict:
                # earlier phases quote failures and opposite
                # states that no longer hold.
                + self._attempts_diagnostic(
                    [n for n in (queue_note,
                                 self.last_vision_evidence)
                     if n]))

        def try_queue_jump(force=False):
            """Bounded queue/context escape once versions are
            proven; returns verified media or None.

            ``force`` engages one phase below the version
            threshold when pressing next can no longer make
            progress on its own (an advertisement still
            playing after its bounded waits): changing
            context through the app UI is what a human does
            instead of pressing next into the ad again.  The
            phase bound is unchanged."""
            nonlocal queue_tried, queue_jumps, queue_note
            nonlocal total_deadline
            # Repeated bounded context phases, not one shot:
            # a version queue that survives the first escape
            # (queue/album/artist/search/home all version
            # traps at that moment) gets fresh escapes at
            # escalating version thresholds with rotated
            # phase order, instead of blind-skipping to the
            # cap.  Bounded: at most 4 escapes, each with
            # its own deadline, identity still verified.
            thresholds = (3, 6, 10, 15)
            if action != "next" or \
                    queue_jumps >= len(thresholds) or \
                    (version_skips < thresholds[queue_jumps]
                     and not force) or \
                    (source and "spotify" not in source):
                return None
            queue_tried = True
            phase = queue_jumps
            queue_jumps += 1
            total_deadline = max(
                total_deadline, self._clock() + 55.0)
            try:
                media, queue_note = \
                    self._spotify_queue_jump(
                        audio, action, before,
                        min(total_deadline,
                            self._clock() + 45.0),
                        phase=phase)
                queue_note = (
                    f"context phase {phase + 1}: "
                    f"{queue_note}")
            except TaskCancelled:
                raise
            except Exception as exc:
                media, queue_note = None, (
                    "queue jump failed: "
                    f"{_exc_note(exc)}")
            notes.append(queue_note)
            return media

        def note_version(media, label):
            """Count one same-base-song landing, remember its
            artist/album as escape anchors, and engage the
            bounded context escape at its thresholds.
            Returns verified jumped media or None; the caller
            keeps pressing (bounded) or errors at the cap.
            Every route that lands on a version -- direct
            press, after an advertisement, after a transient
            changed identity -- goes through here, so no
            route abandons the escape mid-versions."""
            nonlocal version_skips, pre, session_worked
            nonlocal method_index
            if not version_skips:
                # Same title+artist landing is identity
                # ambiguity: pixels get consulted once,
                # not counters=0 beside version skipping.
                self._vision_ambiguity(
                    action,
                    getattr(media, "title", "") or "",
                    "same base-title version landed; "
                    "skipping past it", media=media)
            version_skips += 1
            # Landed version anchors for escape queries/
            # targets (original artist may only appear
            # here, not in the trapped before identity).
            _state = self._escape_state()
            for _key, _val in (
                    ("artists", getattr(
                        media, "artist", "")),
                    ("albums", getattr(
                        media, "album", ""))):
                _val = str(_val or "").strip()
                if _val and _val not in _state[_key]:
                    _state[_key].append(_val)
            if label == "media session":
                session_worked = True
                method_index = 0
            pre = media
            return try_queue_jump()

        def note_non_track(media):
            """Count an episode/show landing.  One is skipped
            past by pressing again; repeated landings mean
            the queue/context itself is show content, so
            pressing next only walks episodes -- engage the
            bounded context escape instead.  Returns verified
            jumped media or None."""
            nonlocal non_track_landings, pre
            non_track_landings += 1
            pre = media or last
            notes.append(
                f"non-track landing {non_track_landings} "
                f"({getattr(media, 'title', '')} by "
                f"{getattr(media, 'artist', '')}); "
                "skipping past it")
            if non_track_landings >= 3:
                return try_queue_jump(force=True)
            return None

        while presses < max_presses and \
                self._clock() < total_deadline:
            if method_index >= len(attempts):
                break
            label, attempt_fn = attempts[method_index]
            presses += 1
            try:
                result = attempt_fn()
                if result is False:
                    notes.append(f"{label}: no control found")
                    method_index += 1
                    continue
            except Exception as exc:
                if getattr(exc, "cancelled", False):
                    raise
                notes.append(f"{label}: {_exc_note(exc)}")
            if presses == 1 and not version_skips:
                budget = 8.0  # late GSMTC identity change
            elif version_skips:
                budget = 1.5  # versions land fast or not at all
            else:
                budget = 4.0
            status, media = self._poll_skip_fast(
                audio, before, pre, budget)
            last = media or last
            if status == "version":
                jumped = note_version(media, label)
                if jumped is not None:
                    return evidence(
                        jumped,
                        "via queue/context jump past "
                        "same-song versions")
                if version_skips > 25:
                    notes.append(
                        "queue still same base title after "
                        "25 version skips")
                    break
                continue
            if status == "changed":
                vstatus, vmedia = self._verify_skip(
                    audio, action, before, budget_s=5.0)
                last = vmedia or last
                if vstatus == "ok" and vmedia is not None and \
                        self._vision_after_skip(action, vmedia, before=before):
                    return evidence(vmedia, f"via {label}")
                notes.append(f"{label}: {vstatus}")
                if vstatus == "ad":
                    # Advertisement pod: bounded skip/wait
                    # per ad through the app's own controls,
                    # then verify a real changed track
                    # playing+advancing.  Episodes accumulate
                    # across the pod (never reset per ad, so
                    # the bound is real); only ads after the
                    # bound is an honest error below, never
                    # an accepted landing.
                    self._spotify_ad_episodes = 0
                    self._spotify_ad_intervened = False
                    self._spotify_ad_timed_out = False
                    self._spotify_ad_note = ""
                    self._spotify_deadline_extended = None
                    ad_waits = 0
                    while vstatus == "ad" and ad_waits < 4:
                        ad_waits += 1
                        total_deadline = max(
                            total_deadline,
                            self._clock() + 75.0)
                        self._wait_out_ad(
                            audio, "", vmedia,
                            self._clock() + 75.0,
                            previous=before)
                        vstatus, vmedia = self._verify_skip(
                            audio, action, before)
                        last = vmedia or last
                        notes.append(
                            f"after advertisement "
                            f"{ad_waits}: {vstatus}")
                        if vstatus == "ok" and \
                                vmedia is not None and \
                                self._vision_after_skip(
                                    action, vmedia, before=before):
                            return evidence(
                                vmedia,
                                "after advertisement")
                    if vstatus == "non_track":
                        jumped = note_non_track(vmedia)
                        if jumped is not None:
                            return evidence(
                                jumped,
                                "via queue/context jump "
                                "past non-track landings")
                        method_index += 1
                        if method_index >= len(attempts):
                            method_index = 0
                        continue
                    if vstatus == "insertion":
                        # Fragment after the ad: skip past
                        # it like any insertion landing,
                        # bounded by presses/deadline; the
                        # genuine anchor is unchanged.
                        notes.append(
                            "insertion fragment after "
                            "advertisement; skipping past it")
                        pre = vmedia or last
                        if label == "media session":
                            session_worked = True
                            method_index = 0
                        continue
                    if vmedia is not None and \
                            vstatus in ("unchanged",
                                        "paused") and \
                            self._same_base_song(
                                before, vmedia):
                        # The ad cleared onto another version
                        # of the same song (smoke T03:
                        # version, placeholder ad, version
                        # again -- skips=2 version_skips=1
                        # queue_jump=0, honest error with
                        # the escape never engaged).  That
                        # is a version landing, not the end
                        # of the skip: count it, anchor it,
                        # engage the context escape at its
                        # thresholds and keep pressing,
                        # bounded as always.
                        notes.append(
                            "same-song version after "
                            "advertisement; continuing "
                            "escape")
                        jumped = note_version(vmedia, label)
                        if jumped is not None:
                            return evidence(
                                jumped,
                                "via queue/context jump "
                                "past same-song versions "
                                "after advertisement")
                        if version_skips > 25:
                            notes.append(
                                "queue still same base "
                                "title after 25 version "
                                "skips")
                            break
                        continue
                    if vstatus == "ad":
                        notes.append(
                            "only advertisements after "
                            "bounded ad waits; no real track "
                            "verified")
                        # Pressing next into the ad again
                        # is not progress (its one offered
                        # skip was already tried per ad);
                        # change context through the app
                        # UI instead, one bounded phase,
                        # before the honest error.
                        jumped = try_queue_jump(force=True)
                        if jumped is not None:
                            return evidence(
                                jumped,
                                "via queue/context jump "
                                "after advertisement")
                    break
                if vstatus == "non_track":
                    # Episode/show transition: skip past it via
                    # the next method (session next may simply
                    # re-land the episode); cycle only when
                    # every method has had its press.  Repeated
                    # episode landings engage context escape.
                    jumped = note_non_track(vmedia)
                    if jumped is not None:
                        return evidence(
                            jumped,
                            "via queue/context jump past "
                            "non-track landings")
                    method_index += 1
                    if method_index >= len(attempts):
                        method_index = 0
                    continue
                if vstatus == "insertion":
                    # Short advertisement-shaped fragment
                    # landed: skip past it with the same
                    # method, bounded by presses/deadline.
                    # It never updates the genuine anchor, so
                    # a same-base version after it is still
                    # rejected against the original track.
                    notes.append(
                        "insertion fragment landed "
                        f"({getattr(vmedia, 'title', '')} by "
                        f"{getattr(vmedia, 'artist', '')}); "
                        "skipping past it")
                    pre = vmedia or last
                    if label == "media session":
                        session_worked = True
                        method_index = 0
                    continue
                if vmedia is not None and \
                        vstatus in ("unchanged", "paused") and \
                        self._same_base_song(before, vmedia):
                    # Transient changed identity settled
                    # onto a same-song version: a version
                    # landing, not a dead end.  Count it
                    # and keep escaping, bounded.
                    notes.append(
                        "same-song version after transient "
                        "change; continuing escape")
                    jumped = note_version(vmedia, label)
                    if jumped is not None:
                        return evidence(
                            jumped,
                            "via queue/context jump past "
                            "same-song versions")
                    if version_skips > 25:
                        notes.append(
                            "queue still same base title "
                            "after 25 version skips")
                        break
                    continue
                if vstatus == "paused":
                    try:
                        self.press_key("media_play_pause")
                    except Exception as exc:
                        if isinstance(exc, TaskCancelled):
                            raise
                        _record_error(self, "last_media_surface_error",
                                      "_media_skip", exc)
                    vstatus, vmedia = self._verify_skip(
                        audio, action, before, budget_s=5.0)
                    last = vmedia or last
                    if vstatus == "ok" and \
                            vmedia is not None and \
                            self._vision_after_skip(
                                action, vmedia, before=before):
                        return evidence(
                            vmedia, "resumed after skip")
                    notes.append(f"resume toggle: {vstatus}")
                    if vmedia is not None and \
                            self._same_base_song(
                                before, vmedia):
                        jumped = note_version(vmedia, label)
                        if jumped is not None:
                            return evidence(
                                jumped,
                                "via queue/context jump "
                                "past same-song versions")
                        if version_skips <= 25:
                            continue
                    if vstatus == "insertion":
                        pre = vmedia or last
                        if label == "media session":
                            session_worked = True
                            method_index = 0
                        continue
                break
            # unchanged
            notes.append(f"{label}: unchanged")
            if version_skips and session_worked and \
                    label == "media session":
                # Identical-album/duration version whose reset
                # was missed, in a queue already proven to be
                # versions: press again, bounded by the same
                # version cap and total deadline.
                jumped = note_version(last, label)
                if jumped is not None:
                    return evidence(
                        jumped,
                        "via queue/context jump past "
                        "same-song versions")
                if version_skips > 25:
                    notes.append(
                        "queue still same base title after "
                        "25 version skips")
                    break
                continue
            method_index += 1
        # Final grace poll: a late identity change must not
        # be errored over (and must not trigger another skip).
        status, media = self._verify_skip(
            audio, action, before, budget_s=4.0)
        if status == "ok" and media is not None and \
                self._vision_after_skip(
                    action, media, before=before):
            return evidence(media, "on late read-back")
        last = media or last
        notes.append(f"late read-back: {status}")
        # Escape activations can land after every verify
        # window above (queued start, identity lag, time
        # spent in overlay-close scans): close any leftover
        # quick-search overlay first -- the surface must be
        # settled either way -- then re-verify once on a
        # grace budget.  A different-base track playing and
        # advancing now IS the requested end state; a
        # same-base version, advertisement, episode,
        # paused or frozen landing still errors honestly
        # below, with the overlay already closed.
        overlay_closed = None
        if getattr(self, "_spotify_quick_search_open", False):
            overlay_closed = \
                self._ensure_quick_search_closed()
            notes.append(
                "quick-search overlay closed before final "
                "read-back" if overlay_closed else
                "quick-search overlay remained open after "
                "bounded close recovery")
        late = self._late_skip_acceptance(
            audio, action, before, budget_s=8.0)
        if late is not None:
            return evidence(
                late, "on late read-back after escape"
                + ("; quick-search overlay closed"
                   if overlay_closed else
                   "; quick-search overlay remained open "
                   "after bounded close recovery"
                   if overlay_closed is False else ""))
        if version_skips:
            notes.append(
                f"skipped past {version_skips} same "
                "title+artist version(s)")
        # Bounded escape exhausted on an insertion landing:
        # pause it so the honest error does not leave an
        # advertisement/episode playing.  A genuine (even
        # same-song version) landing is left as found.
        if self._pause_insertion_landing(
                audio, prefer_app=source, previous=before,
                notes=notes):
            last = self._safe_now_playing(
                audio, prefer_app=source) or last
        state = "no playback reported"
        if last is not None and (last.title or "").strip():
            state = (f"still {last.title} by {last.artist} "
                     f"({'playing' if last.playing else 'paused'})")
        # Escape diagnostics first, compact: panel/evidence
        # truncation must not hide WHY context escape failed
        # (which surfaces ran, rows found, what landed).
        escape_notes = [n for n in notes if any(
            tag in n for tag in (
                "queue", "context", "quick-", "search-",
                "home-", "collection-", "rows different",
                "play-then-next"))]
        escape_summary = "; ".join(escape_notes)[:700]
        raise SurfaceUnavailable(
            f"skips={presses} version_skips={version_skips} "
            f"queue_jump={queue_jumps} | "
            f"escape: {escape_summary} | "
            f"{action} track could not be verified: {state}; "
            f"attempts: {'; '.join(notes)}")


    def _media_key_fallback(self, audio, action, before, cause,
                            prefer_app=""):
        """Directional media keys when GSMTC cannot act.

        next/previous keys are directional and always safe to
        try.  The play/pause key is a toggle: it is only sent
        when GSMTC is unavailable/no session exists (marked
        ``media_fallback_safe``) or the last known state is the
        opposite of the requested one -- never blindly after a
        session refused, where toggling could invert playback."""
        keys = {"play": "media_play_pause",
                "pause": "media_play_pause",
                "next": "media_next",
                "previous": "media_previous"}
        if action in ("play", "pause") and not getattr(
                cause, "media_fallback_safe", False):
            want_playing = action == "play"
            if before is not None and before.title \
                    and before.playing == want_playing:
                state = "playing" if before.playing else "paused"
                return (f"evidence: playback {state}: "
                        f"{before.title} by {before.artist} "
                        "(already in the requested state)")
            if before is None or not before.title:
                raise SurfaceUnavailable(
                    f"media {action} failed and the play/pause "
                    f"toggle was not sent blind: {cause}")
        self.press_key(keys[action])
        # Verify through GSMTC if it answers at all now.
        before_key = (before.title, before.artist) \
            if before is not None else None
        for attempt in range(8):
            if attempt:
                self._sleep(0.2)
            media = self._safe_now_playing(audio, prefer_app=prefer_app)
            if media is None or not media.title:
                continue
            if action == "pause" and not media.playing:
                return (f"evidence: playback paused: "
                        f"{media.title} by {media.artist} "
                        "(media key, GSMTC verified)")
            if action == "play" and media.playing and not (
                    self._media_genuine_track(before) and
                    self._media_insertion_reason(
                        media, previous=before)):
                return (f"evidence: playback playing: "
                        f"{media.title} by {media.artist} "
                        "(media key, GSMTC verified)")
            if action in ("next", "previous") and before_key \
                    and self._skip_identity_changed(
                        before, media) \
                    and media.playing \
                    and not self._media_ad_reason(media, previous=before) \
                    and not self._media_non_track_reason(media) \
                    and not self._media_insertion_like(media):
                # Real changed track playing only: an
                # advertisement/episode/placeholder landing,
                # or a changed-but-paused identity, is never
                # verified next-track evidence.
                return (f"evidence: playback playing: "
                        f"{media.title} by {media.artist} "
                        "(media key, GSMTC verified)")
        # A titled read-back in the wrong state contradicts
        # the toggle: that is failure, not "unverified"
        # success.  The unverified string survives only when
        # no titled session can be read at all.
        media = self._safe_now_playing(
            audio, prefer_app=prefer_app)
        if media is not None and (media.title or "").strip() \
                and action in ("next", "previous") and (
                    self._media_ad_reason(media, previous=before)
                    or self._media_non_track_reason(media)):
            # Bounded wait through the insertion via the
            # app's own controls, then one re-check for a
            # real changed track; only ads is honest error.
            self._spotify_ad_episodes = 0
            self._spotify_ad_intervened = False
            self._spotify_ad_timed_out = False
            self._spotify_ad_note = ""
            self._spotify_deadline_extended = None
            for _wait in range(4):
                self._wait_out_ad(
                    audio, "", media, self._clock() + 75.0,
                    previous=before)
                media = self._safe_now_playing(
                    audio, prefer_app=prefer_app)
                if media is None or not (
                        media.title or "").strip():
                    break
                if not self._media_ad_reason(media, previous=before) and \
                        not self._media_non_track_reason(
                            media):
                    break
            if media is not None and \
                    (media.title or "").strip() and \
                    before_key and \
                    self._skip_identity_changed(
                        before, media) \
                    and media.playing and \
                    not self._skip_landing_reject_reason(
                        media, before):
                return (f"evidence: playback playing: "
                        f"{media.title} by {media.artist} "
                        "(media key, after advertisement, "
                        "GSMTC verified)")
            self._pause_insertion_landing(
                audio, prefer_app=prefer_app,
                previous=before)
            raise SurfaceUnavailable(
                f"media key sent but {action} landed on "
                f"advertisement/non-track playback "
                f"({getattr(media, 'title', '')!r} by "
                f"{getattr(media, 'artist', '')!r}); no real "
                "track verified after bounded ad waits")
        if media is not None and (media.title or "").strip() \
                and action in ("play", "pause"):
            raise SurfaceUnavailable(
                f"media key sent but playback is still "
                f"{'playing' if media.playing else 'paused'}: "
                f"{media.title} by {media.artist}")
        return (f"media key sent: {action} (GSMTC unavailable: "
                f"{cause}; playback unverified)")

    @_vision_evidence_command
    def volume_control(self, action: str, value: str = "") -> str:
        backend = self._audio_backend()
        volume_control = getattr(backend, "volume_control", None)
        if volume_control is not None:
            result = volume_control(action, value)
        elif action == "set":
            # Backend with only a level setter.
            result = backend.set_volume(
                float(value or 0) / 100.0)
        else:
            result = self.set_volume(action)
        # Volume is often the last media command: leave the
        # playing app visibly foreground (visual retake when
        # foreground cannot be verified) instead of ending
        # half-occluded behind another window.
        try:
            media = self._safe_now_playing(
                backend, prefer_app="")
            if media is not None and (media.title or "").strip():
                foreground = self._foreground_media_final(
                    media, "volume")
                if foreground and isinstance(result, str):
                    result = f"{result}{foreground}"
        except Exception as exc:
            if isinstance(result, str):
                result = (result + "; media foreground "
                          "check failed (" + _exc_note(exc)
                          + "); foreground unverified")
        # Volume is often the command right after a media
        # command that opened (or errored over) the
        # quick-search overlay: detect and close any
        # leftover so the settled surface is what the user
        # and the visual check actually see.  Volume itself
        # already succeeded; a stuck overlay is noted, not
        # converted into a volume failure.
        try:
            was_open = bool(getattr(
                self, "_spotify_quick_search_open", False))
            self._last_overlay_detected = False
            closed = self._ensure_quick_search_closed(
                detect=True)
            if isinstance(result, str) and (was_open
                    or self._last_overlay_detected
                    or not closed):
                result = result + (
                    "; quick-search overlay closed"
                    if closed else
                    "; quick-search overlay remained open "
                    "after bounded close recovery (overlay "
                    "close not verified)")
        except TaskCancelled:
            raise
        except Exception as exc:
            if isinstance(result, str):
                result = (result + "; quick-search overlay "
                          "close check failed ("
                          + _exc_note(exc)
                          + "); overlay state unverified")
        return result

    # -- Spotify search-and-play -------------------------------------
    def _spotify_search_play(self, audio, query: str) -> str:
        """Search Spotify's own GUI for ``query`` and play the
        exact requested track, verified by GSMTC playback state
        (title AND artist + playing), never by assuming clicks
        landed or that the top result is the right recording.

        The whole routine runs inside one pointer-return guard
        and one wall-clock budget: the real pointer goes back
        to where the user left it on success, failure and
        cancel alike, and no combination of slow accessibility
        scans, promo modals or candidate retries stretches one
        song request past the budget (PC smoke T02: 111.67s,
        pointer stranded, Premium modal never dismissed)."""
        self._pointer_landing = None
        self._vision_begin()
        self._spotify_ad_episodes = 0
        self._spotify_ad_intervened = False
        self._spotify_ad_timed_out = False
        self._spotify_ad_note = ""
        self._spotify_deadline_extended = None
        self._spotify_modal_recovery_tried = False
        self._spotify_last_bring_at = None
        self._spotify_quick_search_open = False
        self._spotify_scan_truncated = False
        self._spotify_last_scan_truncated = False
        self._spotify_expected_duration_s = None
        self._spotify_identity_note = ""
        self._spotify_overlay_stuck = False
        self._spotify_promo_dismiss_failed = set()
        guard = self._pointer_guard()
        guard.__enter__()
        try:
            try:
                result = self._spotify_search_play_inner(
                    audio, query)
            except BaseException as exc:
                # An errored/cancelled search must not leave
                # the quick-search overlay covering the
                # surface for the next command and its visual
                # check (overlay74 T02 error -> T03 crop
                # still showed the overlay).  Bounded close,
                # detect included (flag may have been reset);
                # cancellation itself is never converted.
                try:
                    closed = self._ensure_quick_search_closed(
                        detect=bool(
                            getattr(
                                self, "_spotify_overlay_stuck",
                                False)
                            or getattr(
                                self, "_last_overlay_detected",
                                False)))
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_media_surface_error",
                                  "_spotify_search_play", exc)
                    closed = False
                if isinstance(exc, SurfaceUnavailable) and \
                        not getattr(exc, "cancelled", False):
                    note = ("; quick-search overlay closed"
                            if closed else
                            "; quick-search overlay remained "
                            "open after bounded close recovery")
                    if note.strip("; ") not in str(exc):
                        wrapped = SurfaceUnavailable(
                            f"{_exc_note(exc)}{note}")
                        wrapped.retryable = getattr(
                            exc, "retryable", True)
                        raise wrapped from exc
                raise
            # Success beside a leftover overlay is settled
            # only once the overlay is verified closed (or
            # honestly noted stuck): one bounded detect+close
            # before the final visual, whatever path proved
            # playback.
            try:
                suspected = bool(
                    getattr(self, "_spotify_overlay_stuck",
                            False)
                    or getattr(self, "_last_overlay_detected",
                               False))
                self._last_overlay_detected = False
                closed = self._ensure_quick_search_closed(
                    detect=suspected)
                if closed:
                    self._spotify_overlay_stuck = False
                elif getattr(self, "_spotify_quick_search_open",
                             False) or getattr(
                                 self,
                                 "_last_overlay_detected",
                                 False):
                    self._spotify_overlay_stuck = True
            except TaskCancelled:
                raise
            except Exception as exc:
                # Unknown overlay state must not be reported
                # as "overlay closed" in the proof below.
                self._spotify_overlay_stuck = True
                self.last_overlay_error = (
                    "post-play overlay close check failed: "
                    + _exc_note(exc))
            # Settled-playback structured proof inside the
            # routine is the end-state check; record it through
            # the loop (zero vision calls when conclusive) so
            # evidence shows JARVIS verified what is playing.
            from friday.human.vision_loop import Expectation
            self._vision_gate_after(
                Expectation(
                    action="play", label=query, kind="track",
                    consequential=True,
                    window_rect=self._spotify_rect_tuple(),
                    after="the requested track is playing in "
                          "the now-playing bar"),
                structured_ok=True,
                structured_reason="settled playback identity "
                "verified (split title+artist, kind, duration"
                + (", overlay remained open after bounded "
                   "recovery)" if getattr(
                       self, "_spotify_overlay_stuck", False)
                   else ", overlay closed)"))
            # Final visual target: exact playback behind
            # another window is not a visible end state
            # (smoke T02: exact track playing+advancing, final
            # exposed fraction 0).  Bring the media window
            # forward and verify exposed, bounded retakes,
            # before claiming done.
            try:
                current = self._safe_now_playing(
                    audio, prefer_app="")
                if current is not None and (
                        current.title or "").strip():
                    result = result + \
                        self._foreground_media_final(
                            current, "play")
            except TaskCancelled:
                raise
            except Exception as exc:
                result = (result + "; final foreground "
                          "check failed (" + _exc_note(exc)
                          + "); foreground unverified")
            notes = [n for n in (
                getattr(self, "_spotify_identity_note", ""),
                self.last_vision_evidence) if n]
            # Identity/vision history (an earlier non-track
            # landing, a refused gate) is diagnostics beside
            # the verified exact playback, never a prefix
            # that re-reads as the final state.
            return result + self._attempts_diagnostic(notes)
        finally:
            # Tell the guard where our clicks actually landed
            # so it restores our landing, yet still respects a
            # user grab after the last click.
            if self._pointer_landing is not None and \
                    hasattr(guard, "expect"):
                guard.expect(self._pointer_landing)
            guard.__exit__(None, None, None)

    def _spotify_deadline(self):
        return self._clock() + self._spotify_budget_s

    def _spotify_time_left(self, deadline) -> float:
        # An advertisement the app is playing legitimately
        # extends the routine deadline (bounded in
        # _wait_out_ad): the 18s search budget was sized for
        # navigation, not for sitting through a 30s ad the
        # free tier inserted before the requested track.
        extended = self._finite_number(
            self._spotify_deadline_extended)
        deadline = self._finite_number(deadline)
        if deadline is None:
            return 0.0  # unknown deadline = expired, fail closed
        if extended is not None:
            deadline = max(deadline, extended)
        return deadline - self._clock()

    def _spotify_search_play_inner(self, audio,
                                   query: str) -> str:
        """``query`` is "<title> by <artist>" when the artist
        is known (the boundary matters: a cover titled
        "<title> (<artist>) - Slowed Down Version" by Various
        Artists must never satisfy "<title> by <artist>"), or
        a flat "<title> <artist>" / bare title from older
        callers.

        The target window is brought to the foreground and
        verified first: typed search into a window another app
        is covering sends the query to that other app, and a
        coordinate click on an occluded row clicks the
        covering window -- both look exactly like "the exact
        track would not start" while the queue sits paused on
        some earlier track.  When the window is known to be
        in the background and will not come forward, typed
        strategies are skipped in favour of the search URI
        plus pointer-free (invoke) candidate activation.

        Navigation strategies, each inside its own slice of
        the budget so one slow surface cannot starve the
        rest; each lands on a results surface once, then
        ranked candidates are clicked one at a time from that
        same surface (exact title+artist first, cover /
        slowed / sped-up / remix / karaoke / tribute /
        Various Artists rejected unless requested):
        1. Search box, typed with real spaces, value read
           back.  (The ``spotify:search:`` URI percent-encodes
           spaces and the client then shows/searches a literal
           "Title+by+Artist", degrading results.)
        2. Search box with the flat "<title> <artist>" form:
           a different relevance ranking when the first form
           surfaces the track but starting it does nothing.
        3. Ctrl+K quick search -> dropdown candidates; Enter
           (top result) only when no candidate is exposed,
           still guarded by the strict GSMTC check.
        4. ``spotify:search:`` URI, with the search-box value
           read back and repaired if the client turned the
           encoding into literal '+'/'%20' text.
        Candidate outcomes are distinguished: playback
        changing to a different track verifies that candidate
        wrong (excluded everywhere); playback not changing at
        all verifies nothing -- the click may have been
        intercepted, occluded or swallowed -- so the same
        candidate is escalated (re-foreground, modal recovery,
        pointer-free activation) and stays eligible under the
        next strategy instead of being excluded as wrong.
        A promo/upsell modal is dismissed before navigation
        and before every candidate scan.  A matching-but-
        paused track is resumed via GSMTC.  All strategies
        failing raises honestly with the last GSMTC state; a
        wrong track this search started is paused rather than
        left playing under a failure report."""
        query = " ".join(str(query or "").split())
        if not query:
            raise SurfaceUnavailable("no song named to play")
        deadline = self._spotify_deadline()
        initial = self._safe_now_playing(audio)
        if initial is not None and \
                self._exact_media(initial, query):
            # Exact title+artist+kind already loaded: playing
            # + advancing (resuming it if paused) IS the end
            # state.  No identity change, no search, no overlay
            # opened over it.  Only when exact advancing
            # playback cannot be proven does search proceed.
            media = self._exact_advancing_rescue(
                audio, query,
                note="resumed existing exact track"
                if not initial.playing
                else "already playing exact track")
            if media is not None:
                return (f"evidence: playback playing: "
                        f"{media.title} by {media.artist}")
        if initial is not None and \
                self._media_ad_reason(initial, query):
            # Advertisement already playing/paused before the
            # search (overlay74 T02 ended on a paused ad,
            # exact track never started): sit through / resume
            # / app-offered-skip it first, legitimately, then
            # search on a fresh budget.  Activating a candidate
            # underneath a paused ad queues behind it or is
            # swallowed, and every strategy then fails over a
            # track that was never given its turn.  A frozen
            # ad that will not resume still proceeds to search:
            # candidate activation may replace it, and failure
            # stays honest with the ad named.
            media = self._wait_out_ad(
                audio, query, initial, deadline)
            if media is not None:
                return (f"evidence: playback playing: "
                        f"{media.title} by {media.artist}")
            initial = self._safe_now_playing(audio)
            deadline = self._spotify_deadline()
            self._spotify_deadline_extended = None
            self._spotify_ad_intervened = False
            self._spotify_ad_timed_out = False
        initial_key = self._media_key(initial)
        initial_playing = bool(
            initial is not None and initial.playing)
        started_at = deadline - self._spotify_budget_s
        # Learn the window's foreground state before choosing
        # an order: no window at all means the URI strategy
        # (which launches the app) goes first; a known-
        # background window that will not come forward means
        # typed strategies would type into another app, so the
        # URI + invoke path goes first and typed forms retry
        # the foreground bring afterwards.
        window_present = any(
            "spotify" in str(
                getattr(w, "app_process", "")
                or getattr(w, "process", "") or "").lower()
            for w in self._windows())
        foreground_state = "unknown"
        if window_present:
            try:
                self._focus_spotify_window()
                foreground_state = \
                    self._spotify_foreground_state
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_spotify_search_play_inner", exc)
                foreground_state = "unknown"
        # Quick search first when the window can be typed
        # into: its overlay highlights the top result and
        # advertises Shift+Enter to play it, which is the
        # fastest reliable activation there is -- the search
        # page, by contrast, can land on a same-named playlist
        # whose rows are other artists' tracks, and burning
        # most of the budget there leaves the overlay's exact
        # highlighted candidate unplayed at the deadline.
        if window_present:
            # Leftover overlay from an earlier command/error:
            # close it before choosing surfaces, so the
            # toggle chord is never sent at an already-open
            # overlay and page strategies are not driven
            # blind underneath it.  A stuck overlay is reused
            # by the quick-search strategy instead.
            try:
                self._ensure_quick_search_closed(
                    detect=bool(
                        getattr(self, "_spotify_overlay_stuck",
                                False)
                        or getattr(
                            self, "_last_overlay_detected",
                            False)))
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(self, "last_media_surface_error",
                              "_spotify_search_play_inner", exc)
        typed = (
            ("Ctrl+K quick search",
             self._spotify_navigate_ctrl_k, True),
            ("search box + track result",
             self._spotify_navigate_search_box, False),
            ("search box flat title artist",
             self._spotify_navigate_search_flat, False),
        )
        uri = ("search URI + track result",
               self._spotify_navigate_search_uri, False)
        if not window_present or foreground_state == "background":
            strategies = (uri,) + typed
        else:
            strategies = typed + (uri,)
        # Per-strategy deadline slices (fraction of the whole
        # budget): one slow accessibility tree or a surface
        # full of unchanged candidates cannot consume the time
        # the remaining strategies need.  An advertisement
        # extension still extends every slice (see
        # _spotify_time_left).  Navigation gets its slice
        # minus an activation reserve, so arriving at an exact
        # candidate always leaves time to activate it and
        # verify playback instead of expiring on arrival.
        slice_fracs = (0.45, 0.70, 0.88, 1.0)
        errors = []
        tried = set()  # candidates verified wrong (changed)
        unchanged = set()  # candidates that never started
        # Non-track landings per candidate: the first may be
        # background content the activation landed on (the
        # candidate stays eligible); a second from the same
        # candidate proves the row itself is the episode/
        # show item, so it is excluded and another row is
        # chosen instead of re-clicking it every strategy.
        non_track_landings = {}
        budget_hit = False
        candidate_attempts = 0
        extensions = 0
        starved = False  # prev strategy died truncated/starved
        strategies_tried = []
        for strat_index, (name, navigate, enter_fallback) \
                in enumerate(strategies):
            self._check_cancelled()
            # A slow/truncated accessibility scan can overrun
            # its slice by seconds on a loaded PC and starve
            # every later strategy before any candidate was
            # even attempted (smoke 20261222-040916 T02: the
            # whole 18s budget died inside quick search with
            # a truncated scan, playback never moved).  Each
            # strategy is guaranteed a real slice: bounded
            # extensions (at most three, one per remaining
            # strategy) when the budget is exhausted before
            # this strategy starts, so the search-box and
            # URI surfaces always get their chance; total
            # stays bounded and a candidate that starts
            # playback still ends it at once.
            if self._spotify_time_left(deadline) <= 0.5:
                # Extension only for genuine starvation (prev
                # navigation raised / scan truncated with no
                # candidate attempted).  Slow-but-successful
                # strategies that simply found no exact row
                # stay inside the original budget bound.
                if extensions < 3 and strat_index > 0 and starved:
                    extensions += 1
                    deadline = self._clock() + \
                        self._spotify_budget_s * 0.45
                    self._spotify_deadline_extended = deadline
                    errors.append(
                        f"budget extended for {name} after "
                        "earlier strategy overran its slice")
                else:
                    budget_hit = True
                    break
            strategies_tried.append(name)
            frac = slice_fracs[min(strat_index,
                                   len(slice_fracs) - 1)]
            effective_deadline = max(
                deadline,
                self._spotify_deadline_extended or deadline)
            slice_deadline = min(
                effective_deadline,
                started_at + self._spotify_budget_s * frac)
            if strat_index > 0:
                # Guarantee this strategy a usable slice from
                # now, not whatever an overrunning predecessor
                # left of its nominal fraction.  An ad-wait
                # extension counts: capping slices at the
                # pre-ad deadline starved every later strategy
                # after a legitimate ad.
                slice_deadline = max(
                    slice_deadline,
                    min(effective_deadline, self._clock() +
                        self._spotify_budget_s * 0.4))
            if self._spotify_time_left(slice_deadline) <= 0.3 \
                    and strat_index < len(strategies) - 1:
                continue  # slice already spent; keep the rest
            reserve = min(4.0, max(
                1.5, self._spotify_budget_s * 0.22))
            navigate_deadline = max(
                self._clock() + 0.5, slice_deadline - reserve)
            try:
                navigate(query, deadline=navigate_deadline)
            except Exception as exc:
                if getattr(exc, "cancelled", False):
                    raise
                starved = True
                errors.append(f"{name}: {_exc_note(exc)}")
                continue
            starved = bool(getattr(
                self, "_spotify_scan_truncated", False))
            # Several distinct candidates from this one
            # results surface: the best row can still be the
            # wrong recording (bare-title rows carry no artist
            # evidence), so a GSMTC mismatch retries the next
            # candidate immediately instead of re-navigating.
            ad_retries = 0
            recovery_attempts = 0
            attempted_here = set()
            activation = "auto"
            for _attempt in range(8):
                self._check_cancelled()
                if self._spotify_time_left(deadline) <= 0.3:
                    budget_hit = True
                    break
                if self._spotify_time_left(slice_deadline) \
                        <= 0.2 and activation == "auto" and \
                        strat_index < len(strategies) - 1:
                    # Slice spent with nothing mid-escalation:
                    # keep the remaining strategies.  An exact
                    # candidate whose activation started
                    # nothing is mid-escalation (activation
                    # != auto) and finishes its escalation on
                    # the overall budget instead of being
                    # abandoned for a fresh navigation.
                    break
                current = self._safe_now_playing(audio)
                if current is not None and current.playing and \
                        self._exact_media(current, query):
                    # Already the exact track (started during
                    # navigation or a previous strategy):
                    # advancing proof decides, never click a
                    # candidate again (toggle risk), and an
                    # open overlay is done-with-note.
                    media = self._exact_advancing_rescue(
                        audio, query)
                    if media is not None:
                        return (f"evidence: playback playing: "
                                f"{media.title} by "
                                f"{media.artist}")
                    errors.append(
                        f"{name}: exact track present but "
                        "advancing playback not proven: "
                        f"{self._spotify_identity_note}")
                    break
                before_key = self._media_key(current)
                before_playing = bool(
                    current is not None and current.playing)
                try:
                    clicked = self._click_track_row(
                        query,
                        exclude=tried | attempted_here,
                        deadline=max(slice_deadline, min(
                            deadline,
                            self._clock() + reserve))
                        if activation != "auto"
                        else slice_deadline,
                        activation=activation)
                except Exception as exc:
                    if getattr(exc, "cancelled", False):
                        raise
                    errors.append(f"{name}: {_exc_note(exc)}")
                    break
                if clicked is None:
                    # No exact candidate exposed.  On the
                    # quick-search overlay Enter only OPENS
                    # the highlighted item (its own hint says
                    # so) and Shift+Enter would play it
                    # unverified -- a same-named playlist or
                    # single could be highlighted.  Neither
                    # blind key is sent; the next strategy's
                    # surface gets its chance instead.
                    errors.append(
                        f"{name}: no exact track result "
                        "appeared")
                    break
                kind, cand_name = clicked
                candidate_attempts += 1
                starved = False
                self._spotify_expected_duration_s = \
                    self._parse_duration_text(cand_name)
                if kind in ("excluded", "rejected"):
                    errors.append(
                        f"{name}: only wrong-version or "
                        "already-tried results")
                    break
                if kind == "row" and \
                        not getattr(
                            self,
                            "_spotify_quick_search_open",
                            False) and \
                        self._spotify_foreground_state \
                        != "background":
                    # Results-page row: Enter confirms the
                    # double-clicked row.  On the overlay
                    # Enter would open instead of play, so it
                    # is never sent there.
                    self.press_key("Enter")
                self._spotify_ad_intervened = False
                # Activation already happened: verification
                # runs on the overall budget (bounded by the
                # poll's own fail-fast), never starved by the
                # strategy slice that found the candidate.
                media = self._poll_spotify_playback(
                    audio, query, before_key=before_key,
                    deadline=deadline)
                if media is not None:
                    return (f"evidence: playback playing: "
                            f"{media.title} by {media.artist}")
                if self._spotify_ad_intervened and \
                        not self._spotify_ad_timed_out and \
                        ad_retries < 2 and kind != "enter":
                    # An advertisement sat between the click and
                    # playback, then cleared without the exact
                    # track starting (the click queued behind
                    # the ad or was swallowed by it).  The
                    # candidate was never verified wrong, so it
                    # is retried, not excluded; a post-ad
                    # upsell modal is dismissed by the next
                    # candidate scan.  Bounded retries.
                    ad_retries += 1
                    continue
                current = self._safe_now_playing(audio)
                if current is not None and \
                        self._exact_media(current, query):
                    # Started late, after the poll gave up:
                    # resume/confirm advancing instead of
                    # re-clicking (toggle risk) or erroring
                    # over achieved playback.
                    media = self._exact_advancing_rescue(
                        audio, query)
                    if media is not None:
                        return (
                            f"evidence: playback playing: "
                            f"{media.title} by {media.artist}")
                changed = self._media_key(current) != before_key
                cand_key = " ".join(
                    self._norm_words(cand_name)) \
                    if cand_name else ""
                if kind == "enter":
                    break  # no candidate identity to skip
                if current is not None and current.playing and \
                        self._exact_media(current, query):
                    # Identity is right; only the settled
                    # surface failed (overlay open / frozen
                    # sample / expired budget).  Advancing
                    # proof on a grace deadline decides:
                    # done, done-with-note, never error over
                    # proven exact playback.
                    media = self._exact_advancing_rescue(
                        audio, query)
                    if media is not None:
                        return (
                            f"evidence: playback playing: "
                            f"{media.title} by {media.artist}")
                    if recovery_attempts < 2:
                        recovery_attempts += 1
                        self._ensure_spotify_foreground(
                            deadline=deadline, force=True)
                        self._close_quick_search_overlay(
                            deadline)
                        media = self._poll_spotify_playback(
                            audio, query, polls=4,
                            deadline=deadline)
                        if media is not None:
                            return (
                                f"evidence: playback playing: "
                                f"{media.title} by "
                                f"{media.artist}")
                    errors.append(
                        f"{name}: exact track playing but "
                        "surface not settled: "
                        f"{self._spotify_identity_note}")
                    break
                non_track = self._media_non_track_reason(
                    current, query) if current is not None \
                    else ""
                identity_reason = self._identity_reason(
                    current, query) if current is not None \
                    else ""
                # A non-track (re)started by this activation:
                # identity changed, or the same paused episode
                # was restarted (identity unchanged, so a
                # changed-only check read it as "nothing
                # started" and escalated the episode row).
                restarted = bool(
                    current is not None and current.playing
                    and not before_playing)
                if (changed or restarted) and (non_track or
                                identity_reason.startswith(
                                    "duration mismatch")):
                    # Background episode/podcast/show content
                    # started instead of the candidate: the
                    # activation landed behind/around the
                    # overlay, so the exact candidate was
                    # never verified wrong.  Pause the wrong
                    # content this search started, keep the
                    # candidate eligible, and recover bounded:
                    # re-observe the exact row on the still-
                    # open overlay (Shift+Enter only with a
                    # verified highlight, or an exact Play
                    # invoke), else close/verify the overlay
                    # and let the next strategy re-search.
                    self._spotify_identity_note = \
                        non_track or identity_reason
                    if current is not None and \
                            current.playing and (
                            self._media_key(current)
                            != initial_key
                            or not initial_playing):
                        # Wrong content this search started
                        # (including re-starting a paused
                        # episode that was already loaded):
                        # never leave it playing.
                        try:
                            audio.media(
                                "pause", prefer_app="spotify")
                        except Exception as exc:
                            self._last_media_error = _exc_note(exc)
                    landing_key = cand_key or str(
                        self._media_key(current))
                    non_track_landings[landing_key] = \
                        non_track_landings.get(
                            landing_key, 0) + 1
                    if cand_key and \
                            non_track_landings[landing_key] >= 2:
                        # Same candidate landed non-track
                        # twice: the row itself is the
                        # episode/show item (combined title,
                        # empty artist, long-form), not
                        # background content.  Exclude it
                        # everywhere and choose another exact
                        # row/context on this surface, bounded
                        # by the attempt loop; exhaustion is
                        # the honest error below with the
                        # wrong item paused.
                        tried.add(cand_key)
                        activation = "auto"
                        errors.append(
                            f"{name}: candidate landed "
                            f"non-track twice "
                            f"({self._spotify_identity_note}); "
                            "excluded, choosing another row")
                        continue
                    overlay_open = getattr(
                        self, "_spotify_quick_search_open",
                        False) or getattr(
                            self, "_spotify_overlay_stuck",
                            False)
                    if overlay_open and \
                            recovery_attempts < 2:
                        recovery_attempts += 1
                        activation = "auto"
                        self._ensure_spotify_foreground(
                            deadline=deadline, force=True)
                        continue
                    if overlay_open:
                        self._close_quick_search_overlay(
                            deadline)
                    errors.append(
                        f"{name}: background non-track "
                        f"started ({self._spotify_identity_note})"
                        "; exact candidate kept eligible")
                    break
                if not changed and kind == "overlay_play" and \
                        recovery_attempts < 1:
                    # Shift+Enter on the verified highlight
                    # started nothing (focus lost / key eaten):
                    # re-foreground, re-observe the highlight,
                    # and press it once more before escalating
                    # to pointer-free or page strategies.
                    recovery_attempts += 1
                    activation = "auto"
                    self._ensure_spotify_foreground(
                        deadline=deadline, force=True)
                    continue
                if changed:
                    # Playback moved to a different track:
                    # this candidate is verified wrong and is
                    # excluded under every later strategy.
                    if cand_key:
                        tried.add(cand_key)
                    activation = "auto"
                    continue
                # Nothing started.  That verifies nothing about
                # the candidate: the click may have landed on
                # a covering window, a promo/modal may have
                # eaten it, or the row activation may need the
                # pointer-free pattern.  Escalate the SAME
                # candidate once before moving on, and never
                # exclude it as wrong on this evidence.
                if cand_key:
                    unchanged.add(cand_key)
                if activation == "auto":
                    activation = "invoke"
                    self._ensure_spotify_foreground(
                        deadline=deadline, force=True)
                    if self._dismiss_spotify_promo(
                            deadline):
                        pass  # modal ate the click; retry
                    else:
                        self._recover_spotify_modal(
                            deadline)
                    continue
                # Pointer-free activation also started nothing
                # on this surface.  Track-page shape: its main
                # Play button is the next affordance, but only
                # with exact-title evidence on the page -- a
                # bare page Play could resume the paused queue
                # track this search is trying to replace.
                try:
                    # A still-open quick-search overlay covers
                    # the page Play button; close it so the
                    # click lands on the page, not the overlay.
                    # Unverified close = no page activation at
                    # all: invoking background controls while
                    # the overlay is open is how background
                    # episodes start under an exact highlight.
                    overlay_closed = \
                        self._close_quick_search_overlay(
                            deadline)
                    if overlay_closed and \
                            self._click_main_play_button(
                            deadline=deadline,
                            query=query):
                        media = self._poll_spotify_playback(
                            audio, query, polls=6,
                            before_key=before_key,
                            deadline=deadline)
                        if media is not None:
                            return (
                                f"evidence: playback "
                                f"playing: {media.title} "
                                f"by {media.artist}")
                        current = self._safe_now_playing(audio)
                        if self._media_key(current) \
                                != before_key and cand_key:
                            tried.add(cand_key)
                except Exception as exc:
                    if getattr(exc, "cancelled", False):
                        raise
                    errors.append(
                        f"{name} play button: {_exc_note(exc)}")
                if cand_key:
                    attempted_here.add(cand_key)
                activation = "auto"
            if budget_hit:
                break
        # Last word belongs to the end state itself: exact
        # playing+advancing at budget expiry is done (with
        # overlay note if needed), never an error.
        media = self._exact_advancing_rescue(audio, query)
        if media is not None:
            return (f"evidence: playback playing: "
                    f"{media.title} by {media.artist}")
        # Strategies exhausted / errored / budget spent, yet
        # the surface in front of us may already be a search
        # page showing exact rows that were never activated
        # (navigation raised after landing, click raised,
        # slice expired on arrival, stale overlay flag over
        # a page).  One bounded recovery on that live
        # surface before the honest error.
        media = self._search_page_exact_recovery(
            audio, query, tried)
        if media is not None:
            return (f"evidence: playback playing: "
                    f"{media.title} by {media.artist}")
        media = self._safe_now_playing(audio)
        if media is not None and media.title:
            state = (f"now playing: {media.title} by "
                     f"{media.artist} "
                     f"({'playing' if media.playing else 'paused'})")
            if self._media_ad_reason(media, query):
                state = (f"advertisement still in the way: "
                         f"{media.title} by {media.artist} "
                         f"({'playing' if media.playing else 'paused'})")
            # Do not leave a wrong track this search started
            # playing behind an honest failure.  An ad is left
            # playing to finish: pausing it strands the next
            # pause/resume command on a paused advertisement.
            if media.playing and (
                    self._media_key(media) != initial_key
                    or not initial_playing) and \
                    not self._exact_media(media, query) and \
                    not self._media_ad_reason(media, query):
                try:
                    audio.media("pause", prefer_app="spotify")
                    state += "; paused the mismatched track"
                except Exception as exc:
                    state += ("; pausing the mismatched "
                              "track failed: "
                              + _exc_note(exc))
        elif self._last_media_error:
            state = (f"GSMTC read-back failed: "
                     f"{self._last_media_error}")
        else:
            state = "no playback reported"
        if getattr(self, "_spotify_identity_note", ""):
            state += ("; identity check: "
                      f"{self._spotify_identity_note}")
        if self._spotify_ad_note:
            state += f"; {self._spotify_ad_note}"
        if getattr(self, "_spotify_search_recovery_note", ""):
            state += ("; "
                      + self._spotify_search_recovery_note)
        _elapsed = self._clock() - started_at
        if budget_hit or extensions or \
                _elapsed >= self._spotify_budget_s:
            state += (f"; {self._spotify_budget_s:.0f}s budget "
                      f"exhausted (elapsed {_elapsed:.0f}s)")
        # Diagnostics first and each error bounded: the
        # panel truncates long answers, and the root cause
        # (which strategies ran, whether any candidate was
        # attempted, why each surface failed) must survive
        # that truncation instead of sitting at the end.
        short_errors = [e[:140] for e in errors]
        exc = SurfaceUnavailable(
            f"searched Spotify for {query!r} but playback of "
            f"that exact track could not be verified ({state}); "
            f"strategies={strategies_tried} "
            f"candidate_attempts={candidate_attempts} "
            f"extensions={extensions}"
            + (f"; candidates verified wrong: {len(tried)}"
               if tried else "")
            + (f"; candidates that did not start playback: "
               f"{len(unchanged)}" if unchanged else "")
            + (f"; Spotify window "
               f"{self._spotify_foreground_state}"
               if self._spotify_foreground_state
               == "background" else "")
            + ("; accessibility scan truncated"
               if getattr(self, "_spotify_scan_truncated",
                          False) else "")
            + (f"; GUI errors: {'; '.join(short_errors)}"
               if short_errors else ""))
        exc.retryable = False
        raise exc

    def _exact_rows_present(self, elements, query, excluded):
        """True when a scan shows an exact title+artist
        candidate (score >= 140) not verified wrong.  Bare
        title, wrong-version and advertisement rows score
        below that / zero and never count."""
        seen = set()
        for ctrl in elements or []:
            name = self._element_name(ctrl)
            score, _is_play = self._candidate_parse(
                name, self._element_role(ctrl), query)
            key = " ".join(self._norm_words(name))
            if key:
                seen.add(key)
            if score >= 140 and key not in excluded:
                return True
        return any(
            c[0] >= 140 and c[5] not in excluded
            for c in self._synthesized_candidates(
                elements, query, seen))

    def _open_exact_row_page_play(self, audio, query,
                                  excluded, deadline):
        """Last activation rung: select the exact row, open
        its track page with Enter, then click the page main
        Play (never the transport bar) with exact-title
        evidence on the page, and verify settled playback.
        Returns verified media or None."""
        try:
            _window, elements = self._spotify_elements(
                deadline=deadline, cap=2600)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_open_error",
                          "_open_exact_row_page_play", exc)
            return None
        if self._overlay_hints_present(elements):
            return None  # page rows behind overlay: no blind open
        ranked, seen = [], set()
        for index, ctrl in enumerate(elements):
            name = self._element_name(ctrl)
            score, is_play = self._candidate_parse(
                name, self._element_role(ctrl), query)
            key = " ".join(self._norm_words(name))
            if score < 140 or is_play or not key \
                    or key in seen or key in excluded:
                continue
            seen.add(key)
            ranked.append((score, -index, ctrl, is_play,
                           name, key))
        ranked.extend(
            c for c in self._synthesized_candidates(
                elements, query, seen)
            if c[5] not in excluded)
        if not ranked:
            return None
        ranked.sort(key=lambda c: c[:2], reverse=True)
        _score, _neg, ctrl, _is_play, name, _key = ranked[0]
        before_key = self._media_key(
            self._safe_now_playing(audio))
        self._ensure_spotify_foreground(
            deadline=deadline, force=True)
        if not self._click_control(
                ctrl, prefer_invoke=True,
                owner_hwnd=self._spotify_hwnd,
                consequential=True, after_proof=True,
                expect_kind="track",
                expect_label=self._element_name(ctrl),
                vision_candidates=
                self._media_vision_candidates(ranked),
                vision_uncertainty=
                self._media_uncertainty(ranked, name, query)):
            return None
        if self._spotify_foreground_state == "background":
            return None  # Enter would go to another app
        self.press_key("Enter")
        self._sleep(0.4)
        # Opening may itself start playback on some surfaces.
        media = self._poll_spotify_playback(
            audio, query, polls=3, before_key=before_key,
            deadline=deadline)
        if media is not None:
            return media
        # Opening landed on an episode/show item: its page
        # Play would only resume that item, playing or
        # paused.  Pause it if it started and let the
        # caller re-enter search / choose another row.
        landed = self._safe_now_playing(audio)
        if landed is not None and \
                self._media_key(landed) != before_key and \
                self._media_non_track_reason(landed, query):
            self._pause_wrong_non_track(
                audio, landed, before_key)
            return None
        if self._pause_wrong_non_track(
                audio, landed, before_key):
            return None
        try:
            if not self._click_main_play_button(
                    deadline=deadline, query=query):
                return None
        except Exception as exc:
            if getattr(exc, "cancelled", False):
                raise
            return None
        return self._poll_spotify_playback(
            audio, query, before_key=before_key,
            deadline=deadline)

    def _direct_exact_activation(self, audio, query,
                                 elements, excluded,
                                 deadline, notes):
        """Activate an exact candidate from a scan already
        paid for, without rescanning.

        The click-scan layer (fresh scan, promo ranking,
        candidate synthesis) can raise identically in every
        activation mode -- overlay77 PC smoke: invoke, auto
        and open+page-play all raised an empty-message
        exception while exact rows sat visible in the
        presence scan.  Re-entering that layer three rounds
        cannot fix it.  The presence scan already proved
        exact title+artist rows; activate those controls
        directly (Play-control invoke, else row double-click
        -> invoke -> open+Enter: invoking a plain row merely
        opens its detail page), verified by the same settled
        playback poll.  Exact
        candidates only, verified-wrong excluded, overlay
        hints mean no blind page activation."""
        if self._overlay_hints_present(elements):
            return None
        ranked, seen = [], set()
        for index, ctrl in enumerate(elements or []):
            name = self._element_name(ctrl)
            score, is_play = self._candidate_parse(
                name, self._element_role(ctrl), query)
            key = " ".join(self._norm_words(name))
            if score < 140 or not key or key in seen \
                    or key in excluded:
                continue
            seen.add(key)
            ranked.append((score, -index, ctrl, is_play,
                           name, key))
        ranked.extend(
            c for c in self._synthesized_candidates(
                elements, query, seen)
            if c[0] >= 140 and c[5] not in excluded)
        if not ranked:
            return None
        ranked.sort(key=lambda c: c[:2], reverse=True)
        for _score, _neg, ctrl, is_play, name, _key in \
                ranked[:3]:
            modes = ("invoke",) if is_play else \
                ("double", "invoke", "open")
            for mode in modes:
                self._check_cancelled()
                if self._clock() >= deadline:
                    return None
                before_key = self._media_key(
                    self._safe_now_playing(audio))
                try:
                    if mode == "invoke":
                        clicked = self._click_control(
                            ctrl, prefer_invoke=True,
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True,
                            after_proof=True,
                            expect_kind="track",
                            expect_label=
                            self._element_name(ctrl),
                            vision_candidates=
                            self._media_vision_candidates(
                                ranked),
                            vision_uncertainty=
                            self._media_uncertainty(
                                ranked, name, query))
                    elif mode == "double":
                        if is_play:
                            continue
                        clicked = self._click_control(
                            ctrl, double=True,
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True,
                            after_proof=True,
                            expect_kind="track",
                            expect_label=
                            self._element_name(ctrl),
                            vision_candidates=
                            self._media_vision_candidates(
                                ranked),
                            vision_uncertainty=
                            self._media_uncertainty(
                                ranked, name, query))
                    else:
                        if is_play or \
                                self._spotify_foreground_state \
                                == "background":
                            continue
                        clicked = self._click_control(
                            ctrl, prefer_invoke=True,
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True,
                            after_proof=True,
                            expect_kind="track",
                            expect_label=
                            self._element_name(ctrl),
                            vision_candidates=
                            self._media_vision_candidates(
                                ranked),
                            vision_uncertainty=
                            self._media_uncertainty(
                                ranked, name, query))
                        if clicked:
                            self.press_key("Enter")
                            self._sleep(0.4)
                except Exception as exc:
                    if getattr(exc, "cancelled", False):
                        raise
                    notes.append(
                        f"direct {mode} raised: "
                        f"{_exc_note(exc)}")
                    continue
                if not clicked:
                    notes.append(
                        f"direct {mode}: activation "
                        "refused/failed")
                    continue
                if mode == "double" and \
                        self._spotify_foreground_state \
                        != "background":
                    try:
                        self.press_key("Enter")
                    except Exception as exc:
                        notes.append(
                            "direct double Enter raised: "
                            f"{_exc_note(exc)}")
                media = self._poll_spotify_playback(
                    audio, query, before_key=before_key,
                    deadline=deadline)
                if media is not None:
                    return media
                current = self._safe_now_playing(audio)
                if current is not None and \
                        self._exact_media(current, query):
                    media = self._exact_advancing_rescue(
                        audio, query)
                    if media is not None:
                        return media
                if self._media_key(current) != before_key:
                    self._pause_wrong_non_track(
                        audio, current, before_key)
                    break  # verified wrong; next candidate
                notes.append(
                    f"direct {mode}: started nothing")
                # Started nothing may mean the activation
                # merely opened a detail page: the controls
                # in this scan are then stale, and further
                # modes/candidates from it activate the
                # detail page, not the search results.  Bail
                # to the caller, which re-enters search.
                try:
                    _win, fresh = self._spotify_elements(
                        deadline=deadline, cap=2600)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    fresh = []
                detail = self._non_track_detail_shape(
                    fresh, query, current)
                if detail or (fresh and not
                               self._exact_rows_present(
                                   fresh, query, excluded)):
                    notes.append(
                        "direct activation left the search "
                        f"surface ({detail or 'exact rows gone'}"
                        "); re-entering search")
                    return None
            # next distinct exact candidate
        return None

    def _search_page_exact_recovery(self, audio, query,
                                    exclude=()):
        """Activate exact rows already visible on the live
        media search/results surface; verified media or None.

        Bounded surface rounds, because every single-scan
        verdict in this state has lied at least once: a
        cached scan may be from an earlier surface (it can
        prove exact rows present, never absent -- absence
        needs a live widened rescan), overlay hints may
        appear only in the click scan after the presence
        scan saw none (close verified, then rescan and
        retry), a click may raise on a vision-gate/modal
        refusal that the next round clears, and slow scans
        may eat the grace budget before activation starts
        (the deadline is topped up so activation+poll
        always get their bounded slice).  Activation ladder
        per round: auto (exact Play control / double-click /
        overlay Shift+Enter) -> invoke -> open exact row +
        page main Play; invoking a plain row first merely
        opens its detail page.  A surface that is a
        non-track detail page, or an activation that opened
        one and started nothing, re-enters search by
        alternate routes (focused search box with typed
        read-back, quick-search overlay, search URI),
        bounded, instead of activating the detail page.
        Exact title+artist
        candidates only (score >= 140; bare title, wrong
        version and advertisement rows refused), candidates
        verified wrong stay excluded, playback verified by
        the same settled poll as every other route, and a
        diagnostics note records why recovery gave up."""
        self._spotify_search_recovery_note = ""
        try:
            if not self._spotify_window_candidates():
                return None
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_search_page_exact_recovery", exc)
            return None
        started = self._clock()
        deadline = started + 24.0
        self._spotify_deadline_extended = deadline
        excluded = set(exclude)
        notes = []
        researches = [0]
        overlay_research = [False]

        def reenter_search(reason):
            """Bounded re-entry from a detail / non-search
            surface; landed method or "".  Each re-entry
            rotates the route order so a route that did not
            land is not simply repeated."""
            if researches[0] >= 2:
                notes.append(
                    "re-search bound reached "
                    f"({reason})")
                return ""
            nonlocal deadline
            deadline = min(
                max(deadline, self._clock() + 20.0),
                started + 65.0)
            self._spotify_deadline_extended = deadline
            methods = ("search_box", "ctrl_k",
                       "search_uri")
            rotate = researches[0] % len(methods)
            methods = methods[rotate:] + methods[:rotate]
            researches[0] += 1
            notes.append(
                f"re-entering search ({reason})")
            method = self._navigate_search_alternates(
                query, deadline, notes, methods,
                success=lambda els: self._exact_rows_present(
                    els, query, excluded))
            overlay_research[0] = method == "ctrl_k"
            return method

        def surface_left_search(current=None):
            """Detail shape / exact rows gone on a fresh
            scan: activation opened a page instead of
            playing, so the search surface is gone."""
            try:
                _win, fresh = self._spotify_elements(
                    deadline=deadline, cap=2600)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                return ""
            detail = self._non_track_detail_shape(
                fresh, query,
                current or self._safe_now_playing(audio))
            if detail:
                return detail
            if fresh and not self._exact_rows_present(
                    fresh, query, excluded):
                return "exact rows gone after activation"
            return ""

        for round_no in range(6):
            self._check_cancelled()
            # Activation+poll always get a bounded slice,
            # however much foreground/promo/slow scans ate;
            # total recovery stays capped.
            if deadline - self._clock() < 10.0:
                deadline = min(
                    self._clock() + 10.0,
                    started + (65.0 if researches[0]
                               else 45.0))
                self._spotify_deadline_extended = deadline
            try:
                self._ensure_spotify_foreground(
                    deadline=deadline, force=True)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_search_page_exact_recovery", exc)
            elements = None
            if round_no == 0:
                cached = getattr(
                    self, "_spotify_last_elements", None)
                cached_at = getattr(
                    self, "_spotify_last_elements_at", None)
                if cached is not None \
                        and cached_at is not None \
                        and self._clock() - cached_at <= 6.0 \
                        and not getattr(
                            self,
                            "_spotify_last_scan_truncated",
                            False) \
                        and not self._overlay_hints_present(
                            cached) \
                        and self._exact_rows_present(
                            cached, query, excluded):
                    # Fresh complete scan proving presence:
                    # activation re-scans before clicking.
                    elements = cached
            if elements is None:
                # Absence is only ever judged live: a cached
                # scan from another/earlier surface must not
                # prove exact rows absent here.
                try:
                    _window, elements = \
                        self._spotify_elements(
                            deadline=deadline, cap=2600)
                except Exception as exc:
                    notes.append(
                        f"round {round_no} scan raised: {_exc_note(exc)}")
                    continue
            # Promo judged from the scan already paid for:
            # dismissing must not cost a second slow scan
            # before exact-row presence is even known.
            try:
                if self._promo_dismiss_control(elements) \
                        is not None and \
                        self._dismiss_spotify_promo(
                            deadline, elements=elements):
                    _window, elements = \
                        self._spotify_elements(
                            deadline=deadline, cap=2600)
            except Exception as exc:
                if getattr(exc, "cancelled", False):
                    raise
                notes.append(
                    f"round {round_no} promo: {_exc_note(exc)}")
            if self._overlay_hints_present(elements) and \
                    overlay_research[0] and \
                    self._exact_rows_present(
                        elements, query, excluded):
                # This overlay is the re-entered search
                # surface itself, exact rows highlighted:
                # activate it (Shift+Enter) instead of
                # closing it back onto the detail page.
                self._spotify_quick_search_open = True
                overlay_research[0] = False
            elif self._overlay_hints_present(elements):
                self._spotify_quick_search_open = True
                if not self._ensure_quick_search_closed(
                        budget_s=6.0):
                    notes.append(
                        f"round {round_no}: overlay still "
                        "open over exact rows")
                    continue
                try:
                    _window, elements = \
                        self._spotify_elements(
                            deadline=deadline, cap=2600)
                except Exception as exc:
                    notes.append(
                        f"round {round_no} rescan raised: "
                        f"{_exc_note(exc)}")
                    continue
                if self._overlay_hints_present(elements):
                    notes.append(
                        f"round {round_no}: overlay hints "
                        "persist after verified close")
                    continue
            elif getattr(self, "_spotify_quick_search_open",
                         False) and not getattr(
                             self,
                             "_spotify_last_scan_truncated",
                             False):
                self._spotify_quick_search_open = False
            if not self._exact_rows_present(
                    elements, query, excluded):
                notes.append(
                    f"round {round_no}: no exact rows on "
                    "live widened scan")
                # Live absence on a search surface is proof;
                # absence on a non-track detail page is not
                # -- the search was never re-entered, its
                # box sits at the empty placeholder, and
                # stopping here strands recovery on the
                # episode page.  Re-enter search boundedly.
                current = self._safe_now_playing(audio)
                detail = self._non_track_detail_shape(
                    elements, query, current)
                if detail and reenter_search(detail):
                    continue
                break
            if deadline - self._clock() < 8.0:
                deadline = min(
                    self._clock() + 8.0,
                    started + (65.0 if researches[0]
                               else 45.0))
                self._spotify_deadline_extended = deadline
            attempted = set()
            round_blocked = False
            direct_tried = False
            research_needed = ""
            for activation in ("auto", "invoke", "open"):
                for _try in range(3):
                    self._check_cancelled()
                    if self._clock() >= deadline:
                        round_blocked = True
                        break
                    before_key = self._media_key(
                        self._safe_now_playing(audio))
                    if activation == "open":
                        try:
                            media = \
                                self._open_exact_row_page_play(
                                    audio, query,
                                    excluded | attempted,
                                    deadline)
                        except Exception as exc:
                            if getattr(exc, "cancelled",
                                       False):
                                raise
                            notes.append(
                                f"round {round_no} open+"
                                f"page-play raised: {_exc_note(exc)}")
                            media = None
                            if not direct_tried:
                                direct_tried = True
                                media = \
                                    self._direct_exact_activation(
                                        audio, query, elements,
                                        excluded | attempted,
                                        deadline, notes)
                        if media is not None:
                            self._spotify_search_recovery_note = (
                                "search-page recovery: exact "
                                "rows activated via open+"
                                "page-play")
                            return media
                        round_blocked = True
                        break
                    try:
                        clicked = self._click_track_row(
                            query,
                            exclude=excluded | attempted,
                            wait_polls=3, deadline=deadline,
                            activation=activation, wide=True)
                    except Exception as exc:
                        if getattr(exc, "cancelled", False):
                            raise
                        notes.append(
                            f"round {round_no} {activation} "
                            f"raised: {_exc_note(exc)}")
                        left = surface_left_search()
                        if left:
                            # Raising on a detail page:
                            # direct activation from the
                            # stale search scan would drive
                            # the detail page.  Re-enter
                            # search instead.
                            research_needed = left
                            round_blocked = True
                            break
                        # The click-scan layer raising in
                        # every mode cannot be fixed by
                        # re-entering it: activate the exact
                        # rows the presence scan already
                        # proved, directly.
                        if not direct_tried:
                            direct_tried = True
                            media = \
                                self._direct_exact_activation(
                                    audio, query, elements,
                                    excluded | attempted,
                                    deadline, notes)
                            if media is not None:
                                self._spotify_search_recovery_note = (
                                    "search-page recovery: "
                                    "exact rows activated "
                                    "directly after click-scan "
                                    "exception")
                                return media
                        round_blocked = True
                        break
                    if clicked is None or clicked[0] in (
                            "excluded", "rejected"):
                        # The click scan disagreed with the
                        # presence scan (overlay hints only
                        # there, rows moved, modal): rescan
                        # in a fresh round instead of giving
                        # up on visible exact rows.
                        notes.append(
                            f"round {round_no} {activation}: "
                            "click scan found no activatable "
                            "exact row")
                        round_blocked = True
                        break
                    kind, cand_name = clicked
                    self._spotify_expected_duration_s = \
                        self._parse_duration_text(cand_name)
                    if kind == "row" and \
                            self._spotify_foreground_state \
                            != "background":
                        self.press_key("Enter")
                    media = self._poll_spotify_playback(
                        audio, query, before_key=before_key,
                        deadline=deadline)
                    if media is not None:
                        self._spotify_search_recovery_note = (
                            "search-page recovery: exact rows "
                            f"activated via {activation}")
                        return media
                    current = self._safe_now_playing(audio)
                    if current is not None and \
                            self._exact_media(current, query):
                        media = self._exact_advancing_rescue(
                            audio, query)
                        if media is not None:
                            return media
                    cand_key = " ".join(
                        self._norm_words(cand_name))
                    if self._media_key(current) != before_key:
                        self._pause_wrong_non_track(
                            audio, current, before_key)
                        if cand_key:
                            excluded.add(cand_key)
                        continue  # verified wrong; next row
                    notes.append(
                        f"round {round_no} {activation}: "
                        "activation started nothing")
                    left = surface_left_search(current)
                    if left:
                        # Activation only opened a detail
                        # page: escalating modes here drives
                        # that page (its Play resumes the
                        # episode).  The candidate is not
                        # verified wrong; re-enter search
                        # and retry it there.
                        research_needed = left
                        round_blocked = True
                    break  # escalate mode, same candidate
                if research_needed:
                    reenter_search(research_needed)
                    break
                if self._clock() >= started + 65.0:
                    break
            if not round_blocked:
                break
            # Blocked round: loop rescans live, dismisses
            # promo, closes overlay verified, retries ladder.
        self._spotify_search_recovery_note = (
            "search-page recovery failed: "
            + ("; ".join(notes) if notes else "no round ran"))
        return None

    def _retry_candidate_once(self, audio, query, cand_name,
                              tried, deadline):
        """Re-click the same candidate after a promo modal was
        dismissed (its first click was intercepted).  Returns
        the verified MediaState or None."""
        before_key = self._media_key(
            self._safe_now_playing(audio))
        clicked = self._click_track_row(
            query, exclude=tried, deadline=deadline,
            activation="invoke")
        if clicked is None or clicked[0] in ("excluded",
                                             "rejected"):
            return None
        kind, _name = clicked
        self._spotify_expected_duration_s = \
            self._parse_duration_text(_name)
        if kind == "row" and not getattr(
                self, "_spotify_quick_search_open", False) and \
                self._spotify_foreground_state != "background":
            self.press_key("Enter")
        return self._poll_spotify_playback(
            audio, query, before_key=before_key,
            deadline=deadline)

    @staticmethod
    def _media_key(media):
        if media is None or not (media.title or "").strip():
            return None
        return (media.title.strip().lower(),
                (media.artist or "").strip().lower())

    def _pause_wrong_non_track(self, audio, current,
                               before_key) -> bool:
        """Pause a non-track item an activation just started
        (identity changed from ``before_key``), so recovery
        choosing another row never leaves an episode/show
        playing behind it.  An item that was already loaded
        before the activation is left as found."""
        if current is None or not current.playing or \
                self._media_key(current) == before_key or \
                not self._media_non_track_reason(current):
            return False
        try:
            audio.media("pause", prefer_app="spotify")
            return True
        except Exception as exc:
            self._last_media_error = _exc_note(exc)
            return False

    # -- advertisement / promo playback ------------------------------
    # Free-tier players insert ads whose GSMTC identity is the
    # app itself ("Listen to music, ad-free." by Spotify, paused
    # mid-ad on the overlay11 smoke): the exact track was
    # searched and clicked, but playback stayed on the ad, the
    # candidate was excluded as unverified, and the routine
    # failed honestly without ever giving the track its turn.
    # An ad is handled only through controls the app itself
    # offers -- dismiss the upsell modal (never its purchase
    # CTA), resume a paused ad so it can finish, use a skip the
    # app exposes (its own Skip-ad button or the GSMTC next the
    # session accepts) once per ad, otherwise wait out the
    # remaining length inside a hard cap -- then retry the exact
    # candidate.  No seeking to the end, no ad-blocking, no
    # repeated skip hammering: if the app will not skip, the ad
    # plays or the failure is reported with the ad named.
    _AD_STRONG_PHRASES = (
        "advertisement", "ad free", "ad break", "commercial break",
        "sponsored message", "sponsored content", "your ad",
        "ads by", "listen to music", "get premium", "try premium",
        "go premium", "upgrade to premium", "premium free",
        "skip ads", "without ads", "without interruptions",
        "uninterrupted music", "music without")
    _AD_PROMO_WORDS = frozenset((
        "premium", "ad", "ads", "free", "listen", "music",
        "offline", "download", "downloads", "shuffle", "skip",
        "uninterrupted", "interruptions", "upgrade", "trial",
        "offer", "subscribe", "sponsored", "advertisement"))
    _AD_MAX_EPISODES = 3
    _AD_MAX_WAIT_S = 90.0

    @classmethod
    def _media_ad_reason(cls, media, query: str = "",
                         previous=None) -> str:
        """Why this GSMTC state is an ad/promo insertion, or "".

        Identity, not one app's wording: the artist is the app
        itself (derived from the session source) or absent, and
        the title carries promo/ad phrasing; an explicit
        Advertisement/Sponsored title counts on its own.  A real
        track by a real artist whose title merely contains a
        promo word is not an ad, and the requested track itself
        never is, whatever it is called."""
        if media is None:
            return ""
        title = (getattr(media, "title", "") or "").strip()
        if not title:
            return ""
        if query and cls._track_matches(media, query):
            return ""
        title_words = cls._norm_words(title)
        joined = " " + " ".join(title_words) + " "
        artist_words = cls._norm_words(
            getattr(media, "artist", "") or "")
        source = str(getattr(media, "source_app", "") or "")
        brand = [w for w in cls._norm_words(
            source.replace(".exe", " ").replace("_", " "))
            if w not in ("exe", "app", "desktop", "windows",
                         "microsoft", "com", "org")]
        artist_is_app = bool(artist_words) and bool(brand) and (
            artist_words == brand
            or set(artist_words) <= set(brand)
            or set(brand) <= set(artist_words))
        duration = cls._finite_number(
            getattr(media, "duration_s", None))
        short = duration is not None and 0 < duration <= 90
        if not title_words:
            # Placeholder identity: the session title is a
            # dash/bullet/symbol with no title words at all,
            # which is how an advertisement insertion reports
            # itself while the app UI shows the advertiser.
            # Short, artist-less or app-branded placeholder
            # playback is never a next track; a symbol-titled
            # track by a real artist carrying its album
            # metadata (a short interlude, a long symbol
            # title) still is.
            meta_words = cls._norm_words(
                getattr(media, "album", "") or "") + \
                cls._norm_words(
                    getattr(media, "subtitle", "") or "") + \
                cls._norm_words(
                    getattr(media, "album_artist", "") or "")
            if artist_words and not artist_is_app \
                    and meta_words:
                return ""
            if short or not artist_words or artist_is_app:
                return ("placeholder advertisement identity "
                        "(no track title words)")
            return ""
        # Advertiser identity: the brand sits in BOTH title
        # and artist, with no album/subtitle/album-artist a
        # real release carries, and the timeline is either
        # ad-length or still reporting the previous track's
        # duration (the session timeline was never updated
        # for the insertion).  A self-titled real track has
        # album metadata or its own duration; either alone
        # keeps it a track.  ``previous`` is the identity
        # before the skip/resume that landed here.
        album_words = cls._norm_words(
            getattr(media, "album", "") or "")
        subtitle_words = cls._norm_words(
            getattr(media, "subtitle", "") or "")
        album_artist_words = cls._norm_words(
            getattr(media, "album_artist", "") or "")
        if title_words and title_words == artist_words \
                and not album_words and not subtitle_words \
                and not album_artist_words:
            prev_dur = cls._finite_number(
                getattr(previous, "duration_s", None)) \
                if previous is not None else None
            prev_key = (
                " ".join(cls._norm_words(
                    getattr(previous, "title", "") or "")),
                " ".join(cls._norm_words(
                    getattr(previous, "artist", "") or ""))) \
                if previous is not None else ("", "")
            stale_duration = bool(
                duration is not None and prev_dur
                and abs(duration - prev_dur) <= 1.0
                and prev_key != (" ".join(title_words),
                                 " ".join(artist_words)))
            if stale_duration or short:
                return ("advertisement identity (advertiser "
                        "name as title and artist, no album "
                        "metadata, "
                        + ("previous track duration"
                           if stale_duration
                           else "ad-length duration") + ")")
        # Explicit insertion wording in subtitle/album names
        # the ad whatever brand sits in the artist field.
        meta_words = cls._norm_words(
            getattr(media, "subtitle", "") or "") + \
            cls._norm_words(getattr(media, "album", "") or "")
        meta = " " + " ".join(meta_words) + " "
        for phrase in ("advertisement", "sponsored",
                       "commercial break", "ad break"):
            if f" {phrase} " in meta:
                return f"advertisement identity ({phrase})"
        if title_words in (["advertisement"], ["ad"],
                           ["sponsored"], ["commercial"],
                           ["promo"], ["promotion"]) and \
                (artist_is_app or not artist_words or short):
            # A real artist can release a long track
            # literally called "Advertisement"; app-branded,
            # artist-less or ad-length playback is the
            # insertion.
            return "advertisement title"
        # Insertion phrases name the break itself, whoever
        # the advertiser in the artist field is; promo
        # phrasing still needs app/absent artist so a real
        # track title containing it is not rejected.
        for phrase in ("commercial break", "ad break",
                       "sponsored message",
                       "sponsored content"):
            if f" {phrase} " in joined:
                return f"advertisement identity ({phrase})"
        if " advertisement " in joined and (
                short or artist_is_app or not artist_words
                or re.search(r"\badvertisement\s+\d+\s+of\s+"
                             r"\d+\b", joined)):
            # Ad-pod numbering / ad length / app branding
            # names the insertion; a long real track whose
            # title merely contains the word is not an ad.
            return "advertisement identity (advertisement)"
        strong = [p for p in cls._AD_STRONG_PHRASES
                  if f" {p} " in joined]
        if strong and (artist_is_app or not artist_words):
            return f"promo playback ({strong[0]})"
        if artist_is_app:
            promo = [w for w in title_words
                     if w in cls._AD_PROMO_WORDS]
            if len(promo) >= 2 or (
                    promo and promo[0] in (
                        "premium", "advertisement", "sponsored")):
                return "app-branded promo playback"
            if promo and duration is not None and \
                    0 < duration <= 90:
                return "short app-branded promo playback"
        return ""

    def _click_ad_skip_if_offered(self, deadline=None) -> bool:
        """Click a Skip-ad control the app itself exposes, if
        one is showing.  An explicit "Skip ad" button is the
        app offering the skip; a bare "Skip" needs ad context
        text beside it so a promo modal's dismiss or a track
        control is never mistaken for it.  Purchase CTAs are
        never candidates."""
        try:
            _window, elements = self._spotify_elements(
                deadline=deadline)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_click_ad_skip_if_offered", exc)
            return False
        names = []
        buttons = []
        for ctrl in elements or []:
            name = self._element_name(ctrl)
            if not name:
                continue
            names.append(" ".join(self._norm_words(name)))
            role = self._element_role(ctrl).lower()
            if role in ("button", "splitbutton", "split button",
                        "hyperlink", "custom", ""):
                buttons.append((name, ctrl))
        ad_context = any(
            phrase in f" {n} " for n in names for phrase in (
                " advertisement ", " sponsored ", " ad break ",
                " your ad "))
        for name, ctrl in buttons:
            words = self._norm_words(name)
            joined = " ".join(words)
            offered = joined in (
                "skip ad", "skip ads", "skip advertisement",
                "skip commercial") or (
                joined == "skip" and ad_context)
            if not offered:
                continue
            from friday.human.dialogs import is_purchase_cta
            if is_purchase_cta(name):
                continue
            return bool(self._click_control(
                ctrl, prefer_invoke=True,
                owner_hwnd=self._spotify_hwnd,
                consequential=True, after_proof=True, expect_kind="button"))
        return False

    def _confirm_advancing(self, audio, query, media,
                           deadline=None):
        """The requested track, playing AND advancing, or None.

        GSMTC position is the proof when the session reports
        one: a matching title with a frozen position is a
        stalled/ad-transition state, not playback.  A position
        restart (track looped / re-clicked / ended and the
        queue restarted it) also counts, as does reaching the
        end of the track while still playing: position pinned
        at duration is completion, not a stall, and polling
        for movement past the end can only fail.  With no
        timeline reported, the playing flag is all the
        evidence there is and is accepted as before."""
        position = self._finite_number(
            getattr(media, "position_s", None))
        if position is None:
            return media
        duration = self._finite_number(
            getattr(media, "duration_s", None))
        resumed = False
        frozen = 0
        for attempt in range(10):
            self._check_cancelled()
            if deadline is not None and attempt and \
                    self._spotify_time_left(deadline) <= 0:
                break
            self._sleep(0.45)
            current = self._safe_now_playing(audio)
            if current is None or not self._exact_media(current, query):
                return None
            if not current.playing:
                if resumed:
                    continue
                resumed = True
                try:
                    audio.media("play", prefer_app="spotify")
                except Exception as exc:
                    self._last_media_error = _exc_note(exc)
                continue
            now_pos = self._finite_number(
                getattr(current, "position_s", None))
            if now_pos is None:
                continue  # glitch sample, not advancing proof
            if now_pos > position + 0.25 or \
                    now_pos < position - 2:
                return current
            # At/near the end: give the wrap/restart a bounded
            # chance to show, then accept completion.  A frozen
            # mid-track position keeps failing as before.
            cur_duration = self._finite_number(getattr(
                current, "duration_s", None)) or duration
            if cur_duration and \
                    now_pos >= float(cur_duration) - 1.5:
                frozen += 1
                if frozen >= 3:
                    self._spotify_identity_note = (
                        "exact track verified playing to its "
                        f"end ({now_pos:.0f}s/"
                        f"{float(cur_duration):.0f}s)")
                    return current
                continue
            frozen = 0
        return None

    def _now_playing_ui_contradiction(self, window, elements,
                                      query, media):
        """Why the app's own now-playing UI contradicts the
        exact-track claim, or "".  Only the bottom transport
        band is judged (a podcast section elsewhere on the
        page is not the playing item): an episode/podcast
        label there, or the combined "<title> by <artist>"
        as one element beside a show name, is the episode
        shape the GSMTC fields alone can miss when a session
        reports split fields for show content."""
        try:
            rect = window.rectangle()
            bottom = rect.top + rect.height()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_now_playing_ui_contradiction", exc)
            bottom = None
        band = []
        for ctrl in elements or []:
            name = self._element_name(ctrl)
            if not name:
                continue
            if bottom is not None:
                crect = self._element_rect(ctrl)
                if crect is None or crect[1] < bottom - 180:
                    continue
            band.append(name)
        if not band:
            return ""
        words = [" ".join(self._norm_words(n)) for n in band]
        if any(w in ("podcast", "episode")
               or w.startswith("podcast ")
               or w.endswith(" podcast")
               or w.startswith("episode ")
               or w.endswith(" episode") for w in words):
            return ("now-playing UI labels the playing item "
                    "a podcast/episode")
        readings = self._parse_track_request(query)
        for req_title, req_artist in readings:
            if not req_artist:
                continue
            combined = " ".join(self._norm_words(
                f"{req_title} by {req_artist}"))
            if combined in words:
                # Track now-playing shows title and artist as
                # separate elements; one combined element in
                # the transport band is the episode title
                # field rendered, with the show beside it.
                others = [w for w in words if w != combined]
                artist_words = " ".join(
                    self._norm_words(req_artist))
                if others and artist_words not in words:
                    return ("now-playing UI shows the combined "
                            "title beside a show/album name, "
                            "not separate title/artist fields")
        return ""

    def _overlay_state(self, elements) -> str:
        """present | absent | unknown for the quick-search
        overlay from one scan.  Hints present proves open; a
        complete scan without hints proves closed; a truncated
        scan without hints proves neither -- reading it as
        closed claimed a settled surface over a still-open
        overlay, and reading it as open errored over proven
        exact playback."""
        if self._overlay_hints_present(elements):
            return "present"
        if getattr(self, "_spotify_last_scan_truncated", False):
            return "unknown"
        return "absent"

    def _spotify_rect_tuple(self):
        """(x, y, w, h) of the media app window from the OS
        list, or None.  Never another app's rect: a crop of
        the wrong window proves nothing and leaks it."""
        hwnd = int(getattr(self, "_spotify_hwnd", 0) or 0)
        for info in self._windows():
            process = str(
                getattr(info, "app_process", "")
                or getattr(info, "process", "") or "").lower()
            if process != "spotify.exe" and not (
                    hwnd and int(getattr(info, "hwnd", 0) or 0)
                    == hwnd):
                continue
            rect = self._info_rect_xyxy(info)
            if rect and rect[2] > rect[0] and \
                    rect[3] > rect[1]:
                return (int(rect[0]), int(rect[1]),
                        int(rect[2] - rect[0]),
                        int(rect[3] - rect[1]))
        return None

    def _exact_advancing_rescue(self, audio, query, note=""):
        """Exact track already loaded + playing + advancing IS
        the requested end state, however it got there (resumed
        existing queue item, search activation, late start).
        Identity change is not required, a still-open
        quick-search overlay does not veto it, and proof runs
        on its own grace deadline -- the search budget expiring
        during overlay-close scans previously errored over
        proven exact playback (smoke T02).  Returns the
        verified MediaState or None when exact advancing
        playback itself cannot be proven."""
        current = self._safe_now_playing(audio)
        if current is None or not self._exact_media(
                current, query):
            return None
        if not current.playing:
            try:
                audio.media("play", prefer_app="spotify")
            except Exception as exc:
                self._last_media_error = _exc_note(exc)
            # Poll GSMTC for exact+playing instead of a
            # fixed settle; the exact gate below and
            # _confirm_advancing are unchanged, and a
            # timeout returns the last sample to that gate
            # (typed on _last_poll_outcome, never success).
            def _exact_playing():
                cur = self._safe_now_playing(audio)
                return (cur is not None and cur.playing and
                        self._exact_media(cur, query)), cur
            current = self._poll_until(
                _exact_playing, timeout_s=0.3,
                interval_s=0.1).value
            if current is None or not current.playing or \
                    not self._exact_media(current, query):
                return None
        confirmed = self._confirm_advancing(
            audio, query, current,
            deadline=self._clock() + 6.0)
        if confirmed is None:
            return None
        if not getattr(self, "_spotify_quick_search_open",
                       False):
            # A leftover overlay from an earlier command is
            # not in the flag (reset per routine): one bounded
            # scan decides present vs absent before any
            # "overlay closed" claim.  Scan failure/truncation
            # is unknown, noted, never claimed closed.
            try:
                _win, elements = self._spotify_elements(
                    deadline=self._clock() + 3.0, cap=900)
                state = self._overlay_state(elements)
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(self, "last_media_surface_error",
                              "_exact_advancing_rescue", exc)
                state = "unknown"
            if state == "present":
                self._spotify_quick_search_open = True
            elif state == "unknown":
                self._spotify_identity_note = (
                    "exact track verified playing and "
                    "advancing; overlay state unverified "
                    "(scan truncated/unavailable)"
                    + (f"; {note}" if note else ""))
                return confirmed
        if getattr(self, "_spotify_quick_search_open", False):
            # Open overlay beside a consequential play action
            # is ambiguity: capture+OCR the app crop at least
            # once, then bounded close recovery on a grace
            # deadline.  Surviving overlay = done-with-note.
            self._vision_trigger_ambiguity(
                reason="exact track playing but quick-search "
                       "overlay still open",
                label=confirmed.title, kind="track",
                rect=self._spotify_rect_tuple(),
                observed_label=confirmed.title)
            if self._close_quick_search_overlay(
                    self._clock() + 8.0):
                self._spotify_overlay_stuck = False
                after = self._safe_now_playing(audio)
                if after is not None and after.playing and \
                        self._exact_media(after, query):
                    self._spotify_identity_note = (
                        "exact track verified playing and "
                        "advancing; overlay closed on "
                        "recovery"
                        + (f"; {note}" if note else ""))
                    return after
                # Close disturbed playback: resume + re-prove
                # once before giving up on proven identity.
                resumed = self._exact_advancing_rescue_inner(
                    audio, query)
                if resumed is not None:
                    self._spotify_identity_note = (
                        "exact track verified playing and "
                        "advancing after overlay close"
                        + (f"; {note}" if note else ""))
                    return resumed
                return None
            self._spotify_overlay_stuck = True
            self._spotify_identity_note = (
                "exact track verified playing and advancing; "
                "quick-search overlay remained open after "
                "bounded close recovery (overlay close not "
                "verified)"
                + (f"; {note}" if note else ""))
            return confirmed
        self._spotify_overlay_stuck = False
        if note:
            self._spotify_identity_note = note
        return confirmed

    def _exact_advancing_rescue_inner(self, audio, query):
        current = self._safe_now_playing(audio)
        if current is None or not self._exact_media(
                current, query):
            return None
        if not current.playing:
            try:
                audio.media("play", prefer_app="spotify")
            except Exception as exc:
                self._last_media_error = _exc_note(exc)
            # Poll GSMTC for exact+playing instead of a
            # fixed settle; the exact gate below and
            # _confirm_advancing are unchanged, and a
            # timeout returns the last sample to that gate
            # (typed on _last_poll_outcome, never success).
            def _exact_playing():
                cur = self._safe_now_playing(audio)
                return (cur is not None and cur.playing and
                        self._exact_media(cur, query)), cur
            current = self._poll_until(
                _exact_playing, timeout_s=0.3,
                interval_s=0.1).value
        if current is None or not current.playing or \
                not self._exact_media(current, query):
            return None
        return self._confirm_advancing(
            audio, query, current,
            deadline=self._clock() + 6.0)

    def _verify_settled_exact(self, audio, query, media,
                              deadline=None):
        """Exact track advancing and the surface settled, or
        None.  Identity proof is GSMTC split title+artist +
        kind + duration + advancing (already proven by the
        caller).  A leftover quick-search overlay over proven
        exact playback is surface cosmetics: bounded close
        recovery runs, and if the overlay survives it the
        result is done with that note explicit -- never an
        error over achieved playback, and never a claim the
        overlay closed when that was not verified.  Unproven
        playback is never upgraded by any of this."""
        if media is None:
            return None
        reason = self._identity_reason(media, query)
        if reason:
            self._spotify_identity_note = reason
            return None
        try:
            window, elements = self._spotify_elements(
                deadline=deadline)
        except Exception as exc:
            if getattr(exc, "cancelled", False):
                raise
            if getattr(self, "_spotify_quick_search_open",
                       False):
                return self._exact_advancing_rescue(
                    audio, query)
            return media  # no overlay was open; GSMTC stands
        state = self._overlay_state(elements)
        if state == "present" or (
                state == "unknown" and getattr(
                    self, "_spotify_quick_search_open", False)):
            # Overlay open over exact playback: vision/OCR
            # trigger + grace-deadline close + advancing
            # re-proof; surviving overlay is done-with-note.
            self._spotify_quick_search_open = True
            return self._exact_advancing_rescue(audio, query)
        if state == "absent":
            self._spotify_quick_search_open = False
        contradiction = self._now_playing_ui_contradiction(
            window, elements, query, media)
        if contradiction:
            self._spotify_identity_note = contradiction
            return None
        self._spotify_overlay_stuck = False
        if state == "unknown":
            # Exact identity+advancing is proven; only the
            # overlay state is unverified (truncated scan).
            self._spotify_identity_note = (
                "exact track verified playing; overlay close "
                "unverified (accessibility scan truncated)")
        return media

    def _recover_overlay_open_exact(self, audio, query, media,
                                    deadline=None):
        """Overlay open/unverified but exact track playing:
        see the surface (OCR/vision crop when a reader is
        available), bounded close recovery, re-verify exact
        identity + playing + advancing, then done -- with the
        overlay note explicit when it survives.  Returns None
        only when exact playback itself cannot be proven or
        pixels contradict it."""
        from friday.human.vision_loop import Expectation
        current = self._safe_now_playing(audio) or media
        if current is None or not current.playing or \
                not self._exact_media(current, query):
            return None
        loop = getattr(self, "_vision_loop", None)
        if loop is not None and loop.reader_available:
            # Evidence lands in last_vision_evidence via the
            # gate; the verdict itself does not veto (below).
            self._vision_gate_after(
                Expectation(
                    action="play", label=query, kind="track",
                    consequential=True,
                    window_rect=self._spotify_rect_tuple(),
                    after="the requested track is playing in "
                          "the now-playing bar",
                    neighbours_safe=True),
                structured_ok=None,
                structured_reason="exact track playing but "
                "quick-search overlay still open",
                observed_label=getattr(current, "title", ""))
            # A pixel mismatch (overlay rows/highlight read as
            # now-playing) does not veto structured split
            # title+artist+kind+advancing proof; it is noted
            # and the end state is re-proven below.
        if self._close_quick_search_overlay(
                max(deadline or 0, self._clock() + 8.0)):
            current = self._safe_now_playing(audio)
            if current is not None and current.playing and \
                    self._exact_media(current, query):
                confirmed = self._confirm_advancing(
                    audio, query, current,
                    deadline=self._clock() + 6.0)
                if confirmed is not None:
                    self._spotify_overlay_stuck = False
                    self._spotify_identity_note = (
                        "overlay closed on recovery; exact "
                        "track re-verified playing")
                    return confirmed
            return None
        # Bounded recovery exhausted.  Re-prove the end state
        # itself (identity + playing + advancing/wrap/end);
        # a leftover overlay does not veto it.
        current = self._safe_now_playing(audio)
        if current is not None and current.playing and \
                self._exact_media(current, query):
            confirmed = self._confirm_advancing(
                audio, query, current,
                deadline=self._clock() + 6.0)
            if confirmed is not None:
                self._spotify_overlay_stuck = True
                self._spotify_identity_note = (
                    "exact track verified playing and "
                    "advancing; quick-search overlay remained "
                    "open after bounded close recovery "
                    "(overlay close not verified)")
                return confirmed
        return None

    def _settled_advancing(self, audio, query, media,
                           deadline=None):
        """Advancing proof, then settled-surface proof."""
        confirmed = self._confirm_advancing(
            audio, query, media, deadline)
        if confirmed is None:
            return None
        return self._verify_settled_exact(
            audio, query, confirmed, deadline)

    def _wait_out_ad(self, audio, query, media, deadline,
                     previous=None):
        """Sit through an advertisement legitimately, then
        report what followed it.

        Returns the verified requested-track MediaState when it
        starts after the ad, else None with
        ``_spotify_ad_intervened`` set (and
        ``_spotify_ad_timed_out`` when the bounded wait ran
        out).  Per distinct ad: dismiss any upsell modal, resume
        it if paused so it can finish, try one app-offered skip
        (Skip-ad button, else one GSMTC next the session may
        refuse), then wait out its remaining length.  The
        routine deadline is extended by the ad's remaining
        length plus grace, capped per episode and cumulatively,
        so the wait is honest and bounded, never open-ended.
        Transport and read-back aim at the session the
        insertion is actually on (its source), never a
        hard-coded app; the app-UI promo/skip scans run only
        for the surface this class can pin."""
        self._spotify_ad_intervened = True
        started = self._clock()
        prefer = str(getattr(media, "source_app", "")
                     or "").strip().lower() or "spotify"
        ui_surface = "spotify" in prefer
        handled_key = None
        skip_tried_key = None
        resume_tried_key = None
        last_position = None
        frozen_since = None
        seen_position = None
        seen_duration = None
        episode_ends_at = None
        while True:
            self._check_cancelled()
            reason = self._media_ad_reason(
                media, query, previous=previous)
            if not reason:
                if media is not None and media.title and \
                        self._exact_media(media, query) and \
                        media.playing:
                    return self._settled_advancing(
                        audio, query, media, deadline)
                return None  # ad cleared; caller retries track
            key = self._media_key(media)
            # A pod of placeholder advertisements reports the
            # same identity for every ad (dash title, no
            # artist), so identity alone collapses distinct
            # ads into one episode: the second ad got no
            # offered-skip attempt and never counted against
            # the episode bound.  A timeline restart (position
            # falls back near zero) or a duration change under
            # the same identity is a new ad starting.
            _pos = self._finite_number(
                getattr(media, "position_s", None))
            _dur = self._finite_number(
                getattr(media, "duration_s", None))
            if key == handled_key and (
                    (_pos is not None
                     and seen_position is not None
                     and _pos < seen_position - 2.0)
                    or (_dur is not None
                        and seen_duration is not None
                        and abs(_dur - seen_duration) > 1.0)
                    or (media.playing
                        and episode_ends_at is not None
                        and self._clock()
                        > episode_ends_at + 2.0)):
                # The last clause is the frozen-timeline
                # pod: identical placeholder identity whose
                # known length has fully elapsed while still
                # playing is the next insertion (or a stuck
                # identity); either way it counts against
                # the episode bound and earns one offered
                # skip, instead of waiting forever.
                handled_key = None
                skip_tried_key = None
                resume_tried_key = None
                last_position = None
                frozen_since = None
                episode_ends_at = None
            if _pos is not None:
                seen_position = _pos
            if _dur is not None:
                seen_duration = _dur
            if key != handled_key:
                handled_key = key
                self._spotify_ad_episodes += 1
                if self._spotify_ad_episodes > \
                        self._AD_MAX_EPISODES:
                    self._spotify_ad_timed_out = True
                    self._spotify_ad_note = (
                        f"more than {self._AD_MAX_EPISODES} "
                        "advertisements in a row; not waiting "
                        "through another")
                    return None
                # Bound the wait by the ad's own remaining
                # length when known, else a fixed allowance;
                # extend the routine deadline to cover it plus
                # grace for the track to start afterwards.
                duration = self._finite_number(
                    getattr(media, "duration_s", None))
                position = self._finite_number(
                    getattr(media, "position_s", None))
                if duration is not None and position is not None:
                    remaining = max(0.0, float(duration)
                                    - float(position))
                elif duration is not None:
                    remaining = float(duration)
                else:
                    remaining = 35.0
                episode_ends_at = self._clock() + remaining \
                    if duration is not None else None
                allowance = min(remaining + 12.0,
                                self._AD_MAX_WAIT_S + 12.0)
                extended = self._clock() + allowance
                if self._spotify_deadline_extended is None or \
                        extended > self._spotify_deadline_extended:
                    self._spotify_deadline_extended = extended
                self._spotify_ad_note = (
                    f"advertisement ({media.title} by "
                    f"{media.artist}) intervened; resumed/waited "
                    "through it via the app's own controls")
                # Upsell modal over the ad: dismiss, never buy.
                if ui_surface:
                    try:
                        self._dismiss_spotify_promo(deadline)
                    except Exception as exc:
                        if getattr(exc, "cancelled", False):
                            raise
                fresh = self._safe_now_playing(
                    audio, prefer_app=prefer)
                if fresh is not None and fresh.title and \
                        self._media_key(fresh) != key:
                    media = fresh
                    continue  # dismissal changed playback
                last_position = None
                frozen_since = None
            if not media.playing and resume_tried_key != key:
                # A paused ad never finishes: resume it through
                # the session so it can play out (or be skipped
                # by a control the app offers).  Once per ad;
                # if the app refuses, the frozen check below
                # bounds the wait instead of spinning.
                resume_tried_key = key
                try:
                    audio.media("play", prefer_app=prefer)
                except Exception as exc:
                    self._last_media_error = _exc_note(exc)
                self._sleep(0.4)
                media = self._safe_now_playing(
                    audio, prefer_app=prefer)
                continue
            if skip_tried_key != key:
                skip_tried_key = key
                skipped = False
                if ui_surface:
                    try:
                        skipped = \
                            self._click_ad_skip_if_offered(
                                deadline)
                    except Exception as exc:
                        if getattr(exc, "cancelled", False):
                            raise
                if not skipped:
                    # One GSMTC next: a standard transport
                    # control the session itself may honour or
                    # refuse for an ad.  Refusal is respected --
                    # no retry, no seek-to-end workaround.
                    try:
                        audio.media("next",
                                    prefer_app=prefer)
                    except Exception as exc:
                        self._last_media_error = _exc_note(exc)
                self._sleep(0.6)
                media = self._safe_now_playing(
                    audio, prefer_app=prefer)
                continue
            # Waiting for the ad to finish on its own.
            if self._clock() - started > self._AD_MAX_WAIT_S or \
                    (deadline is not None and
                     self._spotify_time_left(deadline) <= 0):
                self._spotify_ad_timed_out = True
                self._spotify_ad_note = (
                    f"advertisement ({media.title} by "
                    f"{media.artist}) did not finish within the "
                    f"{self._AD_MAX_WAIT_S:.0f}s ad-wait bound")
                return None
            position = self._finite_number(
                getattr(media, "position_s", None))
            if position is not None:
                if last_position is not None and \
                        abs(position - last_position) < 0.05:
                    if frozen_since is None:
                        frozen_since = self._clock()
                    elif self._clock() - frozen_since > 8.0 \
                            and not (
                                media.playing
                                and episode_ends_at
                                is not None
                                and self._clock()
                                <= episode_ends_at + 2.0):
                        # A placeholder insertion's GSMTC
                        # timeline often never moves while it
                        # plays: frozen position inside its
                        # known length is waited through, not
                        # timed out at 8s and recounted (with
                        # another next pressed into the ad)
                        # every few seconds.  Paused, or past
                        # its length, frozen still bounds out.
                        self._spotify_ad_timed_out = True
                        self._spotify_ad_note = (
                            "advertisement position frozen "
                            f"({media.title} by {media.artist}); "
                            "the app would not resume or skip it")
                        return None
                else:
                    frozen_since = None
                last_position = position
            elif not media.playing:
                # No timeline and still paused after the resume
                # attempt: it will not finish by waiting.
                if frozen_since is None:
                    frozen_since = self._clock()
                elif self._clock() - frozen_since > 6.0:
                    self._spotify_ad_timed_out = True
                    self._spotify_ad_note = (
                        f"advertisement stayed paused "
                        f"({media.title} by {media.artist}); "
                        "the app would not resume it")
                    return None
            self._sleep(0.5)
            media = self._safe_now_playing(
                audio, prefer_app=prefer)

    def _poll_spotify_playback(self, audio, query, polls=7,
                               before_key=None, deadline=None):
        """Poll GSMTC for the requested track actually playing
        and advancing.  Matching but paused -> resume via GSMTC
        once, keep polling.  An advertisement identity is never
        a candidate mismatch: it is waited out / resumed /
        skipped only via app-offered controls (_wait_out_ad),
        after which the requested track may start on its own or
        the caller retries the same exact candidate.  A changed
        non-ad track that does not match is the clicked
        candidate being the wrong recording: fail fast (after
        two sightings, so one stale read cannot abort a correct
        click).  The pre-click track still showing unchanged
        across several polls is not lag any more either: the
        click did not start anything (occluded, intercepted,
        swallowed), so fail fast and let the caller escalate
        the same candidate instead of burning the whole poll
        window on every candidate."""
        resumed = False
        mismatches = 0
        unchanged_polls = 0
        for attempt in range(max(1, polls)):
            if attempt:
                if deadline is not None and \
                        self._spotify_time_left(deadline) <= 0:
                    break
                self._check_cancelled()
                self._sleep(0.2)
            media = self._safe_now_playing(audio)
            if media is None or not (media.title or "").strip():
                continue
            if self._media_ad_reason(media, query):
                return self._wait_out_ad(
                    audio, query, media, deadline)
            if self._exact_media(media, query):
                if media.playing:
                    return self._settled_advancing(
                        audio, query, media, deadline)
                if not resumed:
                    resumed = True
                    try:
                        audio.media("play",
                                    prefer_app="spotify")
                    except Exception as exc:
                        self._last_media_error = _exc_note(exc)
                continue
            if before_key is not None:
                if self._media_key(media) != before_key:
                    mismatches += 1
                    unchanged_polls = 0
                    if mismatches >= 2:
                        return None
                else:
                    unchanged_polls += 1
                    if unchanged_polls >= 4:
                        return None
        return None

    # -- exact track identity -----------------------------------------
    # Version markers that make a recording a different track
    # from the one asked for, unless the request itself names
    # them ("play the slowed version" / a title containing the
    # word).  Phrases are matched on normalised words.
    _VARIANT_PHRASES = (
        "slowed down", "slowed", "sped up", "speed up",
        "nightcore", "remix", "remixed", "cover", "karaoke",
        "tribute", "instrumental", "acoustic", "unplugged",
        "live", "demo", "mashup", "bootleg", "re recorded",
        "rerecording", "re recording", "radio edit",
        "extended mix", "club mix", "dance mix", "dub mix",
        "acapella", "a cappella", "backing track",
        "originally performed", "in the style of",
        "made famous", "clean version", "piano version",
        "guitar version", "lofi", "lo fi", "reverb",
        "8d audio", "bass boosted",
    )
    # Qualifier words that still denote the same recording.
    _BENIGN_QUALIFIERS = frozenset((
        "remaster", "remastered", "mono", "stereo", "explicit",
        "single", "ep", "deluxe", "original", "version", "mix",
        "album", "anniversary", "edition", "feat", "ft",
        "featuring", "with",
    ))
    _FEAT_MARKERS = ("feat", "ft", "featuring")

    @staticmethod
    def _norm_words(text: str):
        # Accent-fold Latin text so "Beyonce" matches the
        # artist field's accented spelling; apostrophes vanish
        # ("don't" -> "dont") instead of splitting the word.
        # Other scripts keep their letters and combining marks:
        # stripping every mark / non-ASCII letter made whole
        # Devanagari, CJK and Korean titles vanish, so exact
        # playback and base-song identity could never match.
        import unicodedata
        folded = unicodedata.normalize(
            "NFKD", str(text or ""))
        kept = []
        last_base = ""
        for char in folded:
            if unicodedata.combining(char):
                if last_base and last_base.isascii() \
                        and last_base.isalpha():
                    continue
                kept.append(char)
                continue
            kept.append(char)
            if char.isalnum():
                last_base = char
        folded = "".join(kept).casefold().replace("&", " and ")
        folded = folded.replace("'", "").replace("\u2019", "")
        words, current = [], []
        for char in folded:
            category = unicodedata.category(char)
            if category[0] in ("L", "M", "N"):
                current.append(char)
            elif current:
                words.append("".join(current))
                current = []
        if current:
            words.append("".join(current))
        return words

    @classmethod
    def _parse_track_request(cls, query: str):
        """[(title, artist), ...] interpretations of a request.

        "<title> by <artist>" splits on the LAST " by " so a
        title containing "by" survives.  A flat query has no
        known boundary, so every title/artist split is offered
        (longest title first) plus the bare-title reading; a
        candidate must satisfy one reading exactly."""
        text = " ".join(str(query or "").split())
        m = re.match(r"^(?P<title>.+)\s+by\s+(?P<artist>.+)$",
                     text, re.IGNORECASE)
        if m:
            return [(m.group("title").strip(),
                     m.group("artist").strip())]
        words = text.split()
        readings = [(" ".join(words[:i]), " ".join(words[i:]))
                    for i in range(len(words) - 1, 0, -1)]
        readings.append((text, ""))
        return readings

    @classmethod
    def _title_parts(cls, title: str):
        """(core_words, qualifier_segments) for a track title.

        Qualifiers are the " - ..." / "(...)" / "[...]"
        segments, a trailing featuring credit, and trailing
        version/benign words written without a separator
        ("Song Slowed Down", "Song Remastered").  Stripping is
        symmetric for requested and candidate titles, so a
        song actually called "Long Live" keeps "live" as a
        wanted qualifier instead of losing it."""
        text = str(title or "").strip()
        segments = []
        for m in re.finditer(r"[\(\[]([^\(\)\[\]]*)[\)\]]",
                             text):
            segments.append(m.group(1))
        core_text = re.sub(r"[\(\[][^\(\)\[\]]*[\)\]]",
                           " ", text)
        parts = re.split(r"\s+-\s+", core_text)
        core_text = parts[0]
        segments.extend(parts[1:])
        core = cls._norm_words(core_text)
        # Trailing featuring credit without brackets.
        for marker in cls._FEAT_MARKERS:
            if marker in core[1:]:
                idx = core.index(marker, 1)
                segments.append(" ".join(core[idx:]))
                core = core[:idx]
                break
        # Trailing version/benign phrases without a separator.
        # Only version-denoting benign words strip without a
        # separator: a trailing "album"/"single" in an element
        # name is a card label, not part of the track title.
        phrases = sorted(
            [tuple(p.split()) for p in cls._VARIANT_PHRASES]
            + [(w,) for w in (
                "remaster", "remastered", "mono", "stereo",
                "explicit")],
            key=len, reverse=True)
        changed = True
        while changed and len(core) > 1:
            changed = False
            for phrase in phrases:
                if len(phrase) < len(core) and \
                        tuple(core[-len(phrase):]) == phrase:
                    segments.append(" ".join(phrase))
                    core = core[:-len(phrase)]
                    changed = True
                    break
        qualifiers = [cls._norm_words(s) for s in segments]
        return core, [q for q in qualifiers if q]

    @classmethod
    def _artist_parts(cls, artist: str):
        """(main_segments, featured_segments), each a word list.
        Main artists split on commas / & / "and"; a featuring
        marker starts the featured tail."""
        words = cls._norm_words(artist)
        featured = []
        for marker in cls._FEAT_MARKERS:
            if marker in words[1:]:
                idx = words.index(marker, 1)
                featured_text = " ".join(words[idx + 1:])
                words = words[:idx]
                featured = cls._split_artist_segments(
                    featured_text)
                break
        main = cls._split_artist_segments(" ".join(words))
        return main, featured

    @classmethod
    def _split_artist_segments(cls, text: str):
        segments = []
        for chunk in re.split(r",|\band\b", str(text or "")):
            words = cls._norm_words(chunk)
            if words:
                segments.append(words)
        return segments

    @classmethod
    def _variant_markers_in(cls, words):
        """Variant phrases present in a word list."""
        joined = " " + " ".join(words) + " "
        return {p for p in cls._VARIANT_PHRASES
                if f" {p} " in joined}

    @classmethod
    def _segment_matches(cls, requested, candidate) -> bool:
        """Artist segment identity: exact modulo a leading
        "the", or the request is a word-prefix of the segment
        (the user named a shorthand of the full artist name).
        Extra non-prefix words are a different artist."""
        def strip_the(words):
            return words[1:] if words[:1] == ["the"] \
                and len(words) > 1 else words
        req, cand = strip_the(requested), strip_the(candidate)
        return bool(req) and cand[:len(req)] == req

    @classmethod
    def _title_matches(cls, req_title, cand_title,
                       req_artist_words=()) -> bool:
        req_core, req_quals = cls._title_parts(req_title)
        cand_core, cand_quals = cls._title_parts(cand_title)
        if not req_core or cand_core != req_core:
            return False
        req_qual_words = [w for q in req_quals for w in q]
        cand_qual_words = [w for q in cand_quals for w in q]
        # Wanted qualifiers (a requested remix / part 2 / live
        # version) must actually be present; benign and
        # featuring qualifiers in the request are handled by
        # the artist check / allowed either way.
        wanted = []
        for segment in req_quals:
            if segment and (segment[0] in cls._FEAT_MARKERS
                            or segment[0] == "with"):
                continue  # credit, checked as artist
            wanted.extend(
                w for w in segment
                if w not in cls._BENIGN_QUALIFIERS)
        if not set(wanted) <= set(cand_qual_words):
            return False
        # Every candidate qualifier must be accounted for:
        # benign, requested, a featuring credit, the requested
        # artist in brackets, a year, or a soundtrack credit.
        # Anything else (slowed, cover, karaoke, an unknown
        # version word) is a different recording.
        for segment in cand_quals:
            if segment[0] in cls._FEAT_MARKERS or \
                    segment[0] == "with":
                continue  # "(with X)" co-artist credit
            if segment[0] == "from":
                continue  # soundtrack credit, same recording
            for word in segment:
                if word.isdigit():
                    continue
                if word in cls._BENIGN_QUALIFIERS:
                    continue
                if word in req_qual_words:
                    continue
                if word in req_artist_words:
                    continue
                return False
        return True

    @classmethod
    def _artist_matches(cls, req_artist, cand_artist,
                        cand_title="") -> bool:
        cand_main, cand_feat = cls._artist_parts(cand_artist)
        if not cand_main:
            return False
        req_main, req_feat = cls._artist_parts(req_artist)
        cand_words = [w for s in cand_main + cand_feat
                      for w in s]
        if not req_main:
            # No artist named: still never a compilation /
            # tribute / karaoke recording.
            if cand_words[:2] == ["various", "artists"]:
                return False
            return not cls._variant_markers_in(cand_words)
        if cand_words[:2] == ["various", "artists"] and \
                [w for s in req_main for w in s][:2] != \
                ["various", "artists"]:
            return False
        # Every requested main artist must be a main artist of
        # the candidate (appearing only as a featured guest on
        # someone else's track is a different track).  Extra
        # candidate artists are co-artists / featured guests.
        for req_segment in req_main:
            if not any(cls._segment_matches(req_segment, cand)
                       for cand in cand_main):
                return False
        # A requested featured artist must be credited in the
        # candidate artist field or title; an unrequested one
        # is the canonical recording and is fine.
        _core, title_quals = cls._title_parts(cand_title)
        credit_segments = cand_main + cand_feat + title_quals
        for req_segment in req_feat:
            if not any(cls._segment_matches(req_segment, cand)
                       or req_segment == cand[-len(req_segment):]
                       for cand in credit_segments if cand):
                return False
        # Candidate artists carrying version markers the
        # request does not name (a tribute/karaoke act whose
        # name merely starts with the real artist) reject.  A
        # band actually named e.g. "Live" is fine when the
        # request names it.
        req_markers = set()
        for req in req_main + req_feat:
            req_markers |= cls._variant_markers_in(req)
        for segment in cand_main + cand_feat:
            if cls._variant_markers_in(segment) - req_markers:
                return False
        return True

    # Long-form threshold: past this, a session whose artist
    # field is empty / whose album field names a show is an
    # episode shape, not a song.  Duration alone never rejects
    # a split-field exact title+artist -- legitimately long
    # tracks exist and their identity is already proven.
    _LONG_FORM_S = 900.0

    @classmethod
    def _media_non_track_reason(cls, media, query: str = ""):
        """Why this session is not a music track at all
        (episode / podcast / video / combined-title show
        shape), or "" when nothing says so.  This is the
        classification that decides recovery: a non-track
        that started during a search means the activation
        landed on background content, so the exact candidate
        was never verified wrong and stays eligible."""
        if media is None:
            return ""
        title = (getattr(media, "title", "") or "").strip()
        if not title:
            return ""
        # Tolerant type spelling: enum reprs ("MediaPlayback"
        # "Type.Music"), capitalisation and numeric codes all
        # name the same type; only a positively non-music type
        # (video/image) rejects.  Album/show metadata alone
        # never rejects: sessions report odd album fields for
        # ordinary tracks, and identity is title+artist+kind+
        # duration, not the album string.
        raw_type = getattr(media, "playback_type", "")
        if isinstance(raw_type, bool):
            raw_type = ""
        playback_type = str(raw_type or "").strip().lower()
        playback_type = playback_type.rsplit(".", 1)[-1]
        if isinstance(raw_type, int) and not isinstance(
                raw_type, bool):
            playback_type = {0: "unknown", 1: "music",
                             2: "video", 3: "image"}.get(
                                 raw_type, "")
        if playback_type and playback_type not in (
                "music", "unknown", "audio"):
            return (f"playback type {playback_type!r} is not "
                    "a music track")
        raw_genres = getattr(media, "genres", ()) or ()
        if isinstance(raw_genres, str):
            raw_genres = (raw_genres,)
        try:
            genre_text = " ".join(str(g) for g in raw_genres)
        except TypeError:
            genre_text = str(raw_genres)
        genre_words = cls._norm_words(genre_text)
        subtitle_words = cls._norm_words(
            getattr(media, "subtitle", "") or "")
        if "podcast" in genre_words or \
                "podcast" in subtitle_words or \
                "episode" in subtitle_words:
            return "podcast/episode session"
        artist = (getattr(media, "artist", "") or "").strip()
        album = (getattr(media, "album", "") or "").strip()
        duration = cls._finite_number(
            getattr(media, "duration_s", None))
        # Combined "<title> by <artist>" in the title field
        # with no artist field is how an episode about a song
        # reports itself; the show sits in the album field.
        # It is never exact-track proof, however well the
        # combined string matches the request.
        m = re.match(r"^(?P<title>.+)\s+by\s+(?P<artist>.+)$",
                     title, re.IGNORECASE)
        if m and not artist:
            return ("combined title with empty artist field "
                    "(episode/show shape"
                    + (f", show/album {album!r}" if album
                       else "") + ")")
        if duration is not None and \
                duration >= cls._LONG_FORM_S and not artist:
            return ("long-form session with empty artist "
                    f"field ({duration:.0f}s"
                    + (f", show/album {album!r}" if album
                       else "") + ")")
        return ""

    @classmethod
    def _track_identity_reason(cls, media, query: str,
                               expected_duration_s=None):
        """Why GSMTC read-back is NOT the requested track, or
        "" when it provably is: exact title core, no
        unrequested version qualifier, requested artist as a
        main artist in its own field, a music-track context
        (not an episode/show/video), and a duration that does
        not contradict the activated candidate's advertised
        length.  Word overlap across the title/artist
        boundary is not evidence, and a combined
        "<title> by <artist>" title with an empty artist
        field is an episode shape even when it spells the
        request exactly."""
        if media is None:
            return "no playback reported"
        title = (getattr(media, "title", "") or "").strip()
        if not title:
            return "no title reported"
        source = str(getattr(media, "source_app", "") or "")
        non_track = cls._media_non_track_reason(media, query)
        if non_track:
            return non_track
        duration = cls._finite_number(
            getattr(media, "duration_s", None))
        expected = cls._finite_number(expected_duration_s)
        if expected and duration is not None:
            got = duration
            if abs(got - expected) > max(20.0, expected * 0.15):
                return (f"duration mismatch: candidate "
                        f"advertised {expected:.0f}s, session "
                        f"reports {got:.0f}s (different "
                        "recording/episode)")
        title_seen = False
        for req_title, req_artist in \
                cls._parse_track_request(query):
            # Featured artists named in the requested title
            # belong to the artist requirement.
            _core, req_quals = cls._title_parts(req_title)
            feat_tail = []
            for segment in req_quals:
                if segment and segment[0] in cls._FEAT_MARKERS:
                    feat_tail = segment[1:]
            artist_req = req_artist
            if feat_tail:
                artist_req = (f"{req_artist} feat "
                              f"{' '.join(feat_tail)}").strip()
            if not cls._title_matches(
                    req_title, title,
                    cls._norm_words(req_artist)):
                continue
            title_seen = True
            if cls._artist_matches(
                    artist_req,
                    getattr(media, "artist", "") or "", title):
                # Exact split title+artist (+ kind/duration
                # above) is identity proof.  An opaque session
                # source id that does not spell the app name
                # does not veto it: the session was selected
                # for this app upstream, and AUMIDs are not
                # required to contain a readable app name.  A
                # source positively naming a different player/
                # browser still rejects.
                other_players = (
                    "chrome", "brave", "msedge", "firefox",
                    "vlc", "wmplayer", "groove", "itunes",
                    "applemusic", "youtube", "tidal", "deezer")
                if source and "spotify" not in source.lower() \
                        and any(name in source.lower()
                                for name in other_players):
                    return (f"playback is from {source!r}, "
                            "not the app")
                return ""
        if title_seen:
            artist = (getattr(media, "artist", "")
                      or "").strip()
            album = (getattr(media, "album", "") or "").strip()
            return ("same title, wrong artist/show: artist "
                    f"{artist!r}"
                    + (f", album/show {album!r}" if album
                       else ""))
        return f"different title: {title!r}"

    @classmethod
    def _track_matches(cls, media, query: str,
                       expected_duration_s=None) -> bool:
        return not cls._track_identity_reason(
            media, query,
            expected_duration_s=expected_duration_s)

    @staticmethod
    def _parse_duration_text(text):
        """Trailing m:ss / h:mm:ss in a row label -> seconds,
        or None.  Only a trailing duration counts: a title
        that itself contains a time-like token is not a
        length advertisement."""
        m = re.search(
            r"(?:^|\s)(?:(\d+):)?([0-5]?\d):([0-5]\d)\s*$",
            str(text or "").strip())
        if not m:
            return None
        hours = int(m.group(1) or 0)
        return float(hours * 3600 + int(m.group(2)) * 60
                     + int(m.group(3)))

    def _identity_reason(self, media, query: str):
        return self._track_identity_reason(
            media, query,
            expected_duration_s=getattr(
                self, "_spotify_expected_duration_s", None))

    def _exact_media(self, media, query: str) -> bool:
        return media is not None and \
            not self._identity_reason(media, query)

    @classmethod
    def _media_insertion_like(cls, media) -> bool:
        """Advertisement / episode / short fragment playback
        that must never reset the genuine-track identity a
        skip is measured from, or be accepted as its landing.

        Beyond the explicit ad/episode shapes, a short item
        carrying no album, subtitle or album-artist metadata
        is insertion-shaped: free-tier advertisements report
        exactly that (a slogan title, the advertiser as
        artist, ~30s, no album), while a genuine short track
        or interlude on a streaming service carries its
        album.  A short item WITH album metadata stays a
        genuine track, and exact-track playback is judged by
        its own identity check, never by this one."""
        if media is None or not (
                getattr(media, "title", "") or "").strip():
            return False
        if cls._media_ad_reason(media) or \
                cls._media_non_track_reason(media):
            return True
        duration = cls._finite_number(
            getattr(media, "duration_s", None))
        if duration is None or not 0 < duration < 60:
            return False
        meta = " ".join(str(getattr(media, field, "") or "")
                        for field in ("album", "subtitle",
                                      "album_artist"))
        return not cls._norm_words(meta)

    @classmethod
    def _media_genuine_track(cls, media) -> bool:
        return bool(media is not None and
                    (getattr(media, "title", "") or "").strip()
                    and not cls._media_insertion_like(media))

    @classmethod
    def _media_insertion_reason(cls, media, previous=None):
        """Why this landing is an insertion to escape past
        (advertisement incl. placeholder identity, episode /
        show transition, short fragment), or "" for a
        genuine track.  One predicate for the next/resume
        escape trigger and for pausing the landing when the
        bounded escape is exhausted: the resume escape used
        to trigger only on the non-track shape, so a
        placeholder advertisement successor was neither
        escaped nor paused, just left playing behind the
        error."""
        if media is None or not (
                getattr(media, "title", "") or "").strip():
            return ""
        ad = cls._media_ad_reason(media, previous=previous)
        if ad:
            return ad
        non_track = cls._media_non_track_reason(media)
        if non_track and not (
                previous is not None
                and cls._media_non_track_reason(previous)):
            return non_track
        if cls._media_insertion_like(media):
            return "short insertion fragment"
        return ""

    def _pause_insertion_landing(self, audio, prefer_app="",
                                 previous=None, notes=None):
        """Pause an insertion landing left playing after a
        bounded escape, so an honest error never leaves an
        advertisement/episode playing behind it.  A genuine
        track is never paused here.  Returns True when a
        pause was sent to a playing insertion."""
        current = self._safe_now_playing(
            audio, prefer_app=prefer_app)
        if current is None or not current.playing:
            return False
        reason = self._media_insertion_reason(
            current, previous=previous)
        if not reason:
            return False
        try:
            audio.media("pause", prefer_app=prefer_app)
        except Exception as exc:
            if notes is not None:
                notes.append(
                    "pausing insertion landing failed: "
                    + _exc_note(exc))
            return False
        if notes is not None:
            notes.append(
                f"paused the insertion landing ({reason}) "
                "after bounded escape")
        return True

    def _genuine_anchor_for(self, before,
                            max_age_s: float = 900.0):
        """Last genuine track seen on this session, or None.

        Advertisements and short fragments between genuine
        tracks do not replace it: when the user says "next"
        while an insertion is playing, the track they mean
        to move on from is the last genuine one, and a
        landing that is merely another version of that song
        is not the next track however different it looks
        from the insertion."""
        state = getattr(self, "_last_genuine_media", None)
        at = getattr(self, "_last_genuine_at", None)
        if state is None or at is None:
            return None
        at_number = self._finite_number(at)
        if at_number is None:
            return None
        age = self._clock() - at_number
        if age < -1.0 or age > max_age_s:
            return None
        before_source = str(
            getattr(before, "source_app", "") or "").lower()
        anchor_source = str(
            getattr(state, "source_app", "") or "").lower()
        # An anchor from another player must never judge this
        # player's landing, whichever player is in front now.
        if before_source and anchor_source and \
                before_source != anchor_source:
            return None
        return state

    def _safe_now_playing(self, audio, prefer_app="spotify"):
        try:
            media = audio.now_playing(prefer_app=prefer_app)
        except Exception as exc:
            # Remember why, so the final error can distinguish
            # "GSMTC is broken" from "nothing is playing".
            self._last_media_error = _exc_note(exc)
            return None
        self._last_media_error = ""
        if media is not None and \
                (getattr(media, "title", "") or "").strip():
            # Remembered identity is the resume/skip anchor:
            # a different app's titled session must not
            # overwrite a remembered paused track merely by
            # being read generically, or "resume" then aims
            # at the wrong session.  Playing media, and
            # same-source/same-identity updates, always land.
            remembered = getattr(
                self, "_last_media_state", None)
            keep = bool(
                remembered is not None
                and (getattr(remembered, "title", "")
                     or "").strip()
                and not getattr(remembered, "playing", False)
                and not getattr(media, "playing", False)
                and (getattr(media, "source_app", "") or "")
                != (getattr(remembered, "source_app", "")
                    or "")
                and (media.title, media.artist or "")
                != (remembered.title,
                    remembered.artist or ""))
            if not keep:
                try:
                    import copy as _copy
                    self._last_media_state = _copy.copy(media)
                    self._last_media_at = self._clock()
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_media_surface_error",
                                  "_safe_now_playing", exc)
                    # Stale anchor must not judge a later
                    # skip/resume as if it were current.
                    self._last_media_state = None
                    self._last_media_at = None
            # Genuine-track anchor: only a real track updates
            # it, so an advertisement or short fragment
            # playing between tracks never becomes the
            # identity a later skip is measured from.
            if self._media_genuine_track(media):
                try:
                    import copy as _copy
                    self._last_genuine_media = _copy.copy(media)
                    self._last_genuine_at = self._clock()
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_media_surface_error",
                                  "_safe_now_playing", exc)
                    self._last_genuine_media = None
                    self._last_genuine_at = None
        return media

    def _remembered_media(self, max_age_s: float = 600.0):
        state = getattr(self, "_last_media_state", None)
        at = getattr(self, "_last_media_at", None)
        if state is None or at is None:
            return None
        at_number = self._finite_number(at)
        if at_number is None:
            return None
        age = self._clock() - at_number
        if age < -1.0 or age > max_age_s:
            return None
        return state

    # -- Spotify window / elements ------------------------------------
    def _spotify_window_candidates(self):
        """Listed windows that are the media app, best first.

        Identity (process / frame-host child process) outranks
        title: a browser tab or another app whose title merely
        mentions the app is not its window, and pinning that
        foreground window as the target is how search text and
        clicks end up in an unrelated app.  Title-only matches
        count only when the process identity is unresolved.
        Among identity matches the foreground, non-minimised,
        largest window is the surface in use."""
        ranked = []
        for win in self._windows():
            process = str(
                getattr(win, "app_process", "")
                or getattr(win, "process", "") or "").lower()
            title = str(getattr(win, "title", "") or "")
            if "spotify" in process:
                tier = 0
            elif not process and "spotify" in title.lower():
                tier = 1
            else:
                continue
            rect = self._info_rect_xyxy(win)
            area = ((rect[2] - rect[0]) * (rect[3] - rect[1])
                    if rect else 0)
            ranked.append((
                tier,
                not bool(getattr(win, "foreground", False)),
                bool(getattr(win, "minimized", False)),
                -area, win))
        ranked.sort(key=lambda item: item[:4])
        return [item[4] for item in ranked]

    def _focus_spotify_window(self):
        """Resolve the Spotify window by handle/process from
        the OS window list, bring it to the foreground, and
        verify where it actually sits.

        ``Desktop.active()`` specifications can resolve to the
        JARVIS overlay or another app entirely; a handle from
        EnumWindows is unambiguous even when the title is the
        playing track.  There is deliberately no "whatever is
        foreground" fallback: pinning an unrelated foreground
        window as the target sends the search query and the
        candidate clicks into that app while GSMTC stays on
        the paused queue track.  The verified state is kept in
        ``_spotify_foreground_state``; a known-background
        window is still pinned (pointer-free activation can
        work on it), but typed strategies refuse to type into
        it."""
        desktop = self._desktop()
        candidates = self._spotify_window_candidates()
        errors = []
        fallback = None
        for info in candidates:
            hwnd = int(getattr(info, "hwnd", 0) or 0)
            title = str(getattr(info, "title", "") or "")
            specs = []
            if hwnd:
                specs.append({"handle": hwnd})
            if title:
                specs.append(
                    {"title_re": f"^{re.escape(title)}$"})
            for criteria in specs:
                try:
                    window = desktop.window(**criteria)
                    window = self._materialise(window)
                    if window is None:
                        continue
                except Exception as exc:
                    errors.append(_exc_note(exc))
                    continue
                state = self._bring_hwnd_foreground(
                    hwnd, attempts=2)
                self._focus_window(window)
                if state != "foreground":
                    state, _i, _f = \
                        self._foreground_state_for(hwnd)
                self._spotify_hwnd = hwnd
                self._spotify_foreground_state = state
                self._record_target(info)
                pinned = self._set_window(window, pinned=True)
                if state != "background":
                    return pinned
                if fallback is None:
                    fallback = (pinned, hwnd, state)
                break  # next candidate may be foregroundable
        if fallback is not None:
            pinned, hwnd, state = fallback
            self._spotify_hwnd = hwnd
            self._spotify_foreground_state = state
            return self._set_window(pinned, pinned=True)
        # No listed window: a title search may still find one
        # the OS list missed, but only accept it when its own
        # title names the app -- never an arbitrary window.
        try:
            window = desktop.window(title_re="(?i).*spotify.*")
            window = self._materialise(window)
            if window is not None:
                title = ""
                try:
                    title = str(window.window_text() or "")
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_focus_error",
                                  "_focus_spotify_window", exc)
                if "spotify" in title.lower():
                    self._focus_window(window)
                    self._spotify_hwnd = 0
                    self._spotify_foreground_state = "unknown"
                    return self._set_window(window, pinned=True)
        except Exception as exc:
            errors.append(_exc_note(exc))
        raise SurfaceUnavailable(
            "could not resolve the Spotify window"
            + (f": {'; '.join(errors)}" if errors else ""))

    def _ensure_spotify_foreground(self, deadline=None,
                                   force: bool = False) -> str:
        """Re-verify (and if needed re-bring) the target
        window before typing or a coordinate click.  Another
        app can come forward between navigation and the
        candidate click; acting on the stale assumption is
        how clicks land on the covering window.  Bounded and
        throttled: at most one bring attempt per second."""
        hwnd = int(getattr(self, "_spotify_hwnd", 0) or 0)
        if not hwnd:
            return self._spotify_foreground_state
        # The OS window list costs a process lookup per
        # window on a crowded desktop; element scans call
        # this often, so a fresh-enough state is reused
        # unless the caller is about to type/escalate.
        now = self._clock()
        last_check = getattr(
            self, "_spotify_last_state_at", None)
        if not force and last_check is not None and \
                now - last_check < 0.4:
            return self._spotify_foreground_state
        self._spotify_last_state_at = now
        state, _info, _frac = self._foreground_state_for(hwnd)
        if state != "background":
            self._spotify_foreground_state = state
            return state
        last = self._spotify_last_bring_at
        if last is not None and now - last < 1.0:
            self._spotify_foreground_state = state
            return state
        self._spotify_last_bring_at = now
        state = self._bring_hwnd_foreground(
            hwnd, attempts=2, deadline=deadline)
        self._spotify_foreground_state = state
        return state

    def _recover_spotify_modal(self, deadline=None) -> bool:
        """One bounded general modal-recovery pass over the
        target window when promo dismissal found nothing safe
        to click: an update/sign-in/notice dialog shape the
        promo rules do not recognise can still eat every
        candidate click.  Safe dialogs only -- the general
        recovery never clicks consequential or ambiguous
        ones, and never a purchase CTA.  Once per routine."""
        if self._spotify_modal_recovery_tried:
            return False
        if getattr(self, "_spotify_promo_dismiss_failed",
                   None):
            # A promo dismiss already survived invoke+click:
            # general recovery would only re-click the same
            # stuck control and burn the strategy slice.
            return False
        self._spotify_modal_recovery_tried = True
        if deadline is not None and \
                self._spotify_time_left(deadline) <= 0.5:
            return False
        window = self._window if self._window_pinned else None
        if window is None:
            return False
        budget = 2.0
        if deadline is not None:
            budget = max(0.5, min(
                budget, self._spotify_time_left(deadline)))
        try:
            result = self.recover_dialogs(
                goal="play the requested track",
                purpose="dismiss a dialog blocking playback",
                budget_s=budget, targeted_only=True,
                top_win=window)
        except Exception as exc:
            if getattr(exc, "cancelled", False):
                raise
            return False
        return bool(result.get("recovered"))

    @staticmethod
    def _materialise(window):
        """Turn a pywinauto specification into a real wrapper so
        a stale/ambiguous spec fails here, once, instead of on
        every later key/click.  Fakes pass through unchanged."""
        wrapper_object = getattr(window, "wrapper_object", None)
        if callable(wrapper_object):
            window = wrapper_object()
        try:
            exists = getattr(window, "exists", None)
        except Exception as exc:
            log.debug("_materialise failed: %s",
                      _exc_note(exc))
            return None
        if callable(exists):
            try:
                if not exists(timeout=0):
                    return None
            except (AttributeError, TypeError) as exc:
                # Wrapper without a usable exists() signature.
                log.debug("_materialise failed: %s",
                          _exc_note(exc))
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_materialise failed: %s",
                          _exc_note(exc))
                # Unknown existence is not a live wrapper:
                # fail here once instead of scanning/typing
                # into a possibly-gone window.
                return None
        return window

    @staticmethod
    def _focus_window(window) -> None:
        try:
            is_minimized = getattr(window, "is_minimized", None)
            if callable(is_minimized) and is_minimized():
                restore = getattr(window, "restore", None)
                if callable(restore):
                    restore()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_focus_window failed: %s",
                      _exc_note(exc))
        try:
            window.set_focus()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            # Best-effort only: callers verify foreground /
            # selection / playback downstream, never this.
            log.debug("_focus_window failed: %s",
                      _exc_note(exc))

    def _spotify_elements(self, deadline=None, cap=1200):
        """Elements of the Spotify window, bounded.

        The pinned window is reused without re-resolving it
        on every poll (foreground state is re-verified from
        the cheap OS list), and the walk is the
        capped, deadline-aware DFS -- ``descendants()``
        materialises the whole CEF tree before any slice can
        apply, and paying that per poll per strategy was most
        of T02's 111s.  Re-resolves once if the wrapper went
        stale mid-search."""
        last_error = None
        for _ in range(2):
            try:
                if self._window_pinned and \
                        self._window is not None and \
                        self._window_exists(self._window):
                    window = self._window
                    # The pinned wrapper stays valid while
                    # another app covers it; re-verify
                    # foreground (cheap OS list, throttled
                    # bring) so callers know whether typing /
                    # coordinate clicks would land here.  A
                    # foreground-check failure must not kill
                    # the scan itself: the walk below is the
                    # evidence, foreground is metadata.
                    try:
                        self._ensure_spotify_foreground(
                            deadline=deadline)
                    except Exception as exc:
                        if isinstance(exc, TaskCancelled):
                            raise
                        _record_error(self, "last_media_surface_error",
                                      "_spotify_elements", exc)
                else:
                    window = self._focus_spotify_window()
            except Exception as exc:
                # Window resolution itself failed (possibly
                # with an empty-message COM/UIA error):
                # re-resolve once, then name the type.
                if getattr(exc, "cancelled", False):
                    raise
                last_error = exc
                self._set_window(None)
                continue
            try:
                rows, truncated = \
                    self._collect_controls_ex(
                        window, cap=cap, prune_content=False,
                        deadline=deadline,
                        priority_mode="media",
                        prune_roles=frozenset({
                            "image", "scrollbar", "slider",
                            "progressbar"}))
                # A truncated scan's silence proves nothing:
                # callers widen the cap once before reading
                # "no candidate" as fact, and the final error
                # says the scan was truncated.  The per-scan
                # flag drives that widening; the routine flag
                # is sticky until a widened scan completes, so
                # a later narrow scan cannot erase the fact
                # that part of the tree was never seen.
                self._spotify_last_scan_truncated = truncated
                if cap >= 2600:
                    self._spotify_scan_truncated = truncated
                elif truncated:
                    self._spotify_scan_truncated = True
                elements = [row["ctrl"] for row in rows]
                # Last-scan cache: final recovery reads what
                # the last strategy already saw instead of
                # paying another slow CEF scan to learn the
                # same surface has no exact rows.
                self._spotify_last_elements = elements
                self._spotify_last_elements_at = self._clock()
                self._spotify_last_elements_cap = cap
                return window, elements
            except Exception as exc:
                last_error = exc
                self._set_window(None)
        raise SurfaceUnavailable(
            "Spotify accessibility tree unavailable: "
            + (_exc_note(last_error)
               if last_error is not None else "no window"))

    # -- promo / upsell modal dismissal ------------------------------
    @staticmethod
    def _element_explicitly_hidden(ctrl) -> bool:
        """True only when the tree says the element is not
        shown (offscreen / invisible).  Unknown reads as
        shown -- absence of evidence is not hiddenness.  CEF
        trees keep closed modal DOM around; a hidden promo
        must not be treated as blocking the surface."""
        for attr in ("is_visible", "is_offscreen"):
            try:
                value = getattr(ctrl, attr, None)
                if callable(value):
                    value = value()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_element_explicitly_hidden failed: %s",
                          _exc_note(exc))
                value = None
            if isinstance(value, bool):
                return (not value) if attr == "is_visible" \
                    else value
        try:
            info = getattr(ctrl, "element_info", None)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_element_explicitly_hidden failed: %s",
                      _exc_note(exc))
            return False
        for attr in ("visible", "is_offscreen"):
            try:
                value = getattr(info, attr, None)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug(
                    "_element_explicitly_hidden failed: %s",
                    _exc_note(exc))
                value = None
            if isinstance(value, bool):
                return (not value) if attr == "visible" \
                    else value
        return False

    @classmethod
    def _promo_identity(cls, ctrl):
        """Stable identity of one dismiss control across
        scans (fresh wrappers each time): normalised name
        plus rounded rect.  Verified close and the stuck-
        dismiss memo key on this, never on "some promo-
        shaped composite exists somewhere in the window"."""
        rect = cls._element_rect(ctrl)
        return (_norm_button(cls._element_name(ctrl)),
                tuple(round(v) for v in rect)
                if rect is not None else None)

    @staticmethod
    def _rect_gap(a, b) -> float:
        if DesktopSurface._finite_rect(a) is None or \
                DesktopSurface._finite_rect(b) is None:
            return float("inf")  # never co-located
        dx = max(b[0] - a[2], a[0] - b[2], 0.0)
        dy = max(b[1] - a[3], a[1] - b[3], 0.0)
        return max(dx, dy)

    def _promo_dismiss_control(self, elements):
        """The safe dismiss control of a promo/upsell modal
        among ``elements``, or None.

        General shape, no app/song knowledge: a dismissal
        button (visible "Dismiss"/"No thanks"/"Not now"/
        "Maybe later"/"Skip"/"Close"/X, or an internal id
        carrying a dismiss token such as
        ``tertiaryCtaDismiss``) together with promo context --
        a purchase CTA (``primaryCta``, "Get Premium", ...),
        offer wording, or a modal container.  The purchase
        CTA itself is never returned.

        The context must be CO-LOCATED with the dismiss
        button (nearby geometry, a container that actually
        contains it, or close in the scan when geometry is
        unreadable).  Joining every text in a whole app
        window into one composite manufactures a "modal"
        out of unrelated chrome -- a sidebar upsell entry,
        a banner close button and a pane named "message"
        in three different corners -- whose dismiss can
        never verify closed, and that phantom then blocks
        candidates that are plainly usable (overlay15
        smoke: exact result highlighted in quick search,
        routine still failed on a promo that would not
        close).  A plain Close/Cancel/OK needs the stronger
        context (co-located purchase CTA or containing
        modal container) so ordinary panels are not closed;
        an explicit dismissal wording needs any co-located
        promo context.  Explicitly hidden elements are not
        a showing modal."""
        from friday.human.dialogs import (
            button_words, is_promo_context, is_purchase_cta)
        items = []
        for index, ctrl in enumerate(elements or []):
            name = self._element_name(ctrl)
            if not name or self._element_explicitly_hidden(ctrl):
                continue
            items.append({
                "index": index, "ctrl": ctrl, "name": name,
                "role": self._element_role(ctrl).lower(),
                "rect": self._element_rect(ctrl),
                "norm": _norm_button(name),
                "words": button_words(name),
            })
        buttons = [it for it in items
                   if it["role"] in ("button", "splitbutton",
                                     "split button",
                                     "hyperlink", "custom", "")
                   and it["norm"] not in (
                       "skip ad", "skip ads",
                       "skip advertisement",
                       "skip commercial")]
        if not buttons:
            return None
        explicit_names = (
            "dismiss", "no thanks", "no thank you", "not now",
            "maybe later", "remind me later", "later", "skip")
        plain_names = ("close", "x", "cancel", "got it",
                       "ok", "okay")
        qualifiers = frozenset({
            "button", "icon", "cta", "tertiary", "secondary",
            "banner", "modal", "popup", "dialog", "message",
            "ad", "advertisement", "promo", "offer",
            "notification", "alert"})

        def dismiss_rank(it):
            """(rank, explicit) or None.  A close/skip token
            only qualifies with dismiss-shaped qualifiers:
            "close sidebar" / "close window" is app chrome,
            not a modal's dismiss button."""
            norm, words = it["norm"], it["words"]
            if is_purchase_cta(it["name"]):
                return None
            if norm in explicit_names:
                return explicit_names.index(norm), True
            if "dismiss" in words:
                return 20, True
            if norm in plain_names:
                return 40 + plain_names.index(norm), False
            for token in ("close", "skip"):
                if token in words and all(
                        w == token or w in qualifiers
                        for w in words):
                    return 30, token == "skip"
            return None

        def co_located(a, b):
            if a["rect"] is not None and b["rect"] is not None:
                # One modal: offer text at its top, buttons
                # at its foot can sit a few hundred px apart;
                # opposite corners of the app window cannot
                # be the same modal.
                return self._rect_gap(a["rect"],
                                      b["rect"]) <= 480
            return abs(a["index"] - b["index"]) <= 16

        # Context flags once per item: this runs on every
        # candidate poll over a multi-thousand-element tree.
        button_ids = {id(it) for it in buttons}
        for it in items:
            it["is_container"] = it["role"] in (
                "window", "dialog") or (
                it["role"] in ("pane", "group", "custom")
                and any(w in it["words"] for w in (
                    "modal", "popup", "dialog", "message")))
            it["is_purchase"] = id(it) in button_ids and \
                is_purchase_cta(it["name"])
            it["is_offer"] = it["role"] not in (
                "button", "splitbutton", "split button") \
                and is_promo_context(it["name"], [])
        candidates = []
        for it in buttons:
            ranked = dismiss_rank(it)
            if ranked is not None:
                candidates.append((ranked[0], it["index"],
                                   ranked[1], it))
        candidates.sort(key=lambda c: c[:2])
        for _rank, _index, explicit, cand in candidates:
            purchase = offer = container = False
            for it in items:
                if it is cand:
                    continue
                if it["is_container"]:
                    # A container counts only when it
                    # actually contains / overlaps the
                    # dismiss button (or, geometry-less,
                    # sits next to it in the scan).
                    if cand["rect"] is not None and \
                            it["rect"] is not None:
                        r, c = it["rect"], cand["rect"]
                        if r[0] - 4 <= c[0] and \
                                r[1] - 4 <= c[1] and \
                                r[2] + 4 >= c[2] and \
                                r[3] + 4 >= c[3]:
                            container = True
                    elif co_located(cand, it):
                        container = True
                    continue
                if not co_located(cand, it):
                    continue
                if it["is_purchase"]:
                    purchase = True
                elif it["is_offer"]:
                    offer = True
                if purchase or container or \
                        (explicit and offer):
                    break
            if purchase or container or (explicit and offer):
                return cand["ctrl"]
        return None

    def _promo_identity_present(self, elements, identity):
        for ctrl in elements or []:
            if self._element_explicitly_hidden(ctrl):
                continue
            if self._promo_identity(ctrl) == identity:
                return True
        return False

    def _dismiss_spotify_promo(self, deadline=None,
                               elements=None) -> bool:
        """Dismiss promo/upsell modal(s) blocking Spotify,
        verified gone by re-scan.  Returns True when at
        least one modal was dismissed and verified closed.
        Bounded by the routine deadline; the purchase CTA
        is never clicked.  ``elements`` reuses a scan the
        caller already paid for.

        Verification keys on the clicked control's own
        identity: that control gone (in a scan wide enough
        to have seen it) is a verified close, even if
        unrelated promo-shaped chrome remains elsewhere in
        the window -- the old whole-window composite check
        could never pass while any upsell entry existed
        anywhere, so a modal that did close still reported
        "did not close" and blocked the exact candidate.
        A control that survives invoke + click is recorded
        stuck for this routine and not re-clicked on every
        poll/strategy; callers then decide whether the
        candidate is still activatable around it."""
        dismissed_any = False
        for _modal in range(3):
            self._check_cancelled()
            if deadline is not None and \
                    self._spotify_time_left(deadline) <= 0.2:
                return dismissed_any
            if elements is None:
                try:
                    _window, elements = self._spotify_elements(
                        deadline=deadline)
                except Exception as exc:
                    self.last_promo_error = (
                        "promo scan failed: "
                        + _exc_note(exc))
                    return dismissed_any
            ctrl = self._promo_dismiss_control(elements)
            if ctrl is None:
                return dismissed_any
            identity = self._promo_identity(ctrl)
            failed = getattr(
                self, "_spotify_promo_dismiss_failed", None)
            if failed is None:
                failed = self._spotify_promo_dismiss_failed = set()
            if identity in failed:
                return dismissed_any
            closed = False
            # Invoke first (pointer-free); a real click only
            # if the same control is still there afterwards.
            for attempt in range(2):
                self._check_cancelled()
                if deadline is not None and \
                        self._spotify_time_left(deadline) <= 0.2:
                    return dismissed_any
                self._click_control(
                    ctrl, prefer_invoke=(attempt == 0),
                    owner_hwnd=self._spotify_hwnd,
                    consequential=True, after_proof=True, expect_kind="button")
                for _poll in range(4):
                    self._sleep(0.15)
                    try:
                        _window, fresh = \
                            self._spotify_elements(
                                deadline=deadline)
                    except Exception as exc:
                        # Rescan failed: dismissal is
                        # unverified, never verified
                        # closed. Only a prior verified
                        # dismissal counts.
                        self.last_promo_error = (
                            "promo close verification "
                            "scan failed: "
                            + _exc_note(exc))
                        return dismissed_any
                    if self._promo_identity_present(
                            fresh, identity):
                        elements = fresh
                        continue
                    if getattr(
                            self,
                            "_spotify_last_scan_truncated",
                            False):
                        # Absence in a truncated scan proves
                        # nothing: widen once before calling
                        # the close verified.
                        try:
                            _window, fresh = \
                                self._spotify_elements(
                                    deadline=deadline, cap=2600)
                        except Exception as exc:
                            # Rescan failed: dismissal is
                            # unverified, never verified
                            # closed. Only a prior verified
                            # dismissal counts.
                            self.last_promo_error = (
                                "promo close verification "
                                "scan failed: "
                                + _exc_note(exc))
                            return dismissed_any
                        if self._promo_identity_present(
                                fresh, identity):
                            elements = fresh
                            continue
                    elements = fresh
                    closed = True
                    break
                if closed:
                    break
                # Re-resolve the same control from the fresh
                # scan for the click attempt.
                ctrl = self._promo_dismiss_control(elements) \
                    or ctrl
            if not closed:
                failed.add(identity)
                return dismissed_any
            dismissed_any = True
            # Another distinct modal may sit behind this one;
            # loop on the fresh scan (bounded above).
        return dismissed_any

    @staticmethod
    def _element_name(ctrl) -> str:
        try:
            info = getattr(ctrl, "element_info", None)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_element_name failed: %s",
                      _exc_note(exc))
            info = None
        if info is not None:
            try:
                return str(info.name or "").strip()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_element_name failed: %s",
                          _exc_note(exc))
                return ""
        try:
            return str(ctrl.window_text() or "").strip()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_element_name failed: %s",
                      _exc_note(exc))
            return ""

    @staticmethod
    def _element_role(ctrl) -> str:
        try:
            return str(ctrl.element_info.control_type or "")
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_element_role failed: %s",
                      _exc_note(exc))
            return ""

    @classmethod
    def _track_candidate_score(cls, name, role, query):
        """Score a search-result element as the requested track
        (0 = not this track).  See _candidate_parse."""
        return cls._candidate_parse(name, role, query)[0]

    @classmethod
    def _candidate_parse(cls, name, role, query):
        """(score, is_play_control) for one result element.

        General rules, no song-specific knowledge.  An element
        must name the exact requested title first; a Play
        control naming title+artist beats a row naming
        title+artist, which beats a bare title.  Elements
        naming a different artist, an unrequested version
        (cover / slowed / sped-up / remix / karaoke / tribute
        / live / acoustic ...), Various Artists, an
        album/artist/playlist card, or a row action button are
        rejected outright -- ranking a wrong recording first is
        how the wrong song gets played.  Duplicates are normal
        in Spotify search (top result + songs list), so callers
        take the best score, earliest first, and retry the next
        distinct candidate on a GSMTC mismatch."""
        text = " ".join(str(name or "").split())
        if not text:
            return 0, False
        words = cls._norm_words(text)
        lowered = " ".join(words)
        role = str(role or "").lower()
        # A heading is a page/collection title, never a playable
        # row: a playlist or album named after the requested
        # track ("<title> - <artist>" as its heading, with other
        # artists' tracks listed under it) must not score as the
        # track itself.  Clicking it starts nothing, and its
        # Play control would start the collection's first track.
        if role in ("heading", "header"):
            return 0, False
        # Collection names join title and artist with a bullet
        # ("<title>\u2022<artist>" playlist/album naming), where a
        # track row names them as separate fields or with "by".
        # Unless the request itself contains the bullet (the
        # track title really is spelled that way), a
        # bullet-joined name is a collection header/play
        # control, not the recording.
        if any(ch in text for ch in "\u2022\u00b7\u2219\u2027") and \
                not any(ch in str(query or "")
                        for ch in "\u2022\u00b7\u2219\u2027"):
            return 0, False
        # Row action controls, never the track itself.  A bare
        # title may legitimately start with one of these verbs,
        # so only buttons (and the unambiguous "more options")
        # are rejected on the prefix alone.
        if "more options" in lowered:
            return 0, False
        if role == "button" and words[:1] != ["play"] and any(
                lowered.startswith(prefix) for prefix in (
                    "add to", "save to", "like", "follow",
                    "share", "remove from", "go to", "credits",
                    "queue", "download", "pin")):
            return 0, False
        # Two readings: a Play control ("Play <title> by
        # <artist>") and a plain row/title, whose own first
        # word may be "Play".
        readings = []
        if words[:1] == ["play"] and len(words) > 1:
            readings.append((text[4:].strip(" :"), True))
        readings.append((text, False))
        best = (0, False)
        for cand_text, is_play in readings:
            for req_title, req_artist in \
                    cls._parse_track_request(query):
                score = cls._candidate_score_for(
                    cand_text, is_play, role,
                    req_title, req_artist)
                if score > best[0]:
                    best = (score, is_play)
        return best

    @classmethod
    def _candidate_score_for(cls, cand_text, is_play, role,
                             req_title, req_artist):
        req_core, _req_quals = cls._title_parts(req_title)
        if not req_core:
            return 0
        # "Play <title> by <artist>" / "<title> by <artist>":
        # both halves are named, so both must match exactly.
        m = re.match(r"^(?P<title>.+)\s+by\s+(?P<artist>.+)$",
                     cand_text, re.IGNORECASE)
        if m:
            cand_title = m.group("title").strip()
            cand_artist = m.group("artist").strip()
            if not cls._title_matches(
                    req_title, cand_title,
                    cls._norm_words(req_artist)):
                return 0
            if not cls._artist_matches(
                    req_artist, cand_artist, cand_title):
                return 0
            score = 200 if req_artist else 150
            if is_play:
                score += 60
            score += cls._role_bonus(role, is_play)
            # The artist check is a prefix match, so a tail
            # after the requested artist must be accounted
            # for: an episode row names itself "<title> by
            # <artist> <show>" (often with a long-form
            # duration) and otherwise outranks the real
            # split-field track row, gets clicked on every
            # strategy, and lands as a combined-title /
            # empty-artist episode.  A separator-introduced
            # co-credit (", X" / "& X" / "feat X") is a real
            # credit; plain unexplained words after the
            # artist are a show/album tail, so the row is
            # demoted below exact rank (still a fallback
            # candidate GSMTC can prove, never the preferred
            # exact row).  An episode/podcast kind label in
            # the tail is not a track row at all.
            cand_words = cls._norm_words(cand_artist)
            while cand_words and (cand_words[-1].isdigit()
                                  or cand_words[-1] in (
                                      "track", "single",
                                      "ep")):
                cand_words.pop()
            req_words = cls._norm_words(req_artist)
            for words in (cand_words, req_words):
                if words[:1] == ["the"] and len(words) > 1:
                    del words[0]
            extra = cand_words[len(req_words):] \
                if cand_words[:len(req_words)] == req_words \
                else []
            if extra:
                if extra[-1] in ("episode", "podcast") and \
                        extra[-1] not in req_words:
                    return 0
                separated = extra[0] in (
                    "feat", "ft", "featuring", "with", "and") \
                    or "," in cand_artist \
                    or "&" in cand_artist
                if not separated:
                    score = min(score, 120)
            # A long-form advertised duration is episode
            # shape until GSMTC proves split-field identity:
            # demote below exact rank rather than reject, so
            # a genuinely long track remains reachable when
            # no plausible-length exact row exists.
            advertised = cls._parse_duration_text(cand_text)
            if advertised is not None and \
                    advertised >= cls._LONG_FORM_S:
                score = min(score, 120)
            return score
        # Row / bare title: the exact title core must lead.
        # What follows may be the artist, album and duration
        # (a songs-list row), a version qualifier, or a card
        # label -- only the first is evidence for this track.
        _cand_core, cand_quals = cls._title_parts(cand_text)
        cand_words = cls._norm_words(cand_text)
        if cand_words[:len(req_core)] != req_core:
            return 0
        # Qualifier segments in the element name (brackets /
        # " - ...") obey the same exactness as GSMTC titles.
        if cand_quals and not cls._title_matches(
                req_title,
                cand_text,
                cls._norm_words(req_artist)):
            # _title_matches also demands core equality, which
            # a row with appended artist/album fails; check the
            # qualifiers alone by rebuilding a title from the
            # core plus its qualifier segments.
            rebuilt = " ".join(req_core) + "".join(
                " (" + " ".join(q) + ")" for q in cand_quals)
            if not cls._title_matches(
                    req_title, rebuilt,
                    cls._norm_words(req_artist)):
                return 0
        rest = cand_words[len(req_core):]
        # Drop qualifier words already vetted above (they sit
        # after the core in the flat word list).
        qual_words = [w for q in cand_quals for w in q]
        rest = [w for w in rest if w not in qual_words] \
            if qual_words else rest
        # Strip a featuring tail from the requested artist for
        # row matching; the credit may not be in the row.
        req_main, _feat = cls._artist_parts(req_artist)
        req_main_words = [w for s in req_main for w in s]
        # A multi-segment artist ("Moss & Pine") appears in a
        # row with the conjunction spelled out; the segment
        # split dropped it, so accept both spellings.
        req_variants = [req_main_words]
        if len(req_main) > 1:
            joined = []
            for i, segment in enumerate(req_main):
                if i:
                    joined.append("and")
                joined.extend(segment)
            req_variants.append(joined)
        artist_prefix = next(
            (v for v in req_variants
             if v and rest[:len(v)] == v), None)
        score = 100
        if is_play:
            score += 60
        if not rest:
            score += 25  # bare exact title
        elif artist_prefix:
            score += 45  # title then exact artist: a track row
            rest = rest[len(artist_prefix):]
            # Quick-search rows carry a kind label after the
            # artist ("... Track" / "... Single" / "... Playlist").
            # Only the Track row is the recording itself: a
            # Single/EP row opens that release, a Playlist/Album/
            # Artist row is a collection.  Prefer Track strongly,
            # keep Single as a weak fallback, reject collections.
            # (A search-page row's album column can also end in
            # these words; there the label is the album name's
            # tail, so only a lone trailing kind word counts.)
            if rest and rest[-1] in ("playlist", "album",
                                     "artist", "podcast",
                                     "episode") and \
                    len(rest) <= 2:
                return 0
            if rest and rest[-1] == "track" and len(rest) <= 2:
                score += 20
                rest = rest[:-1]
            elif rest and rest[-1] in ("single", "ep") and \
                    len(rest) <= 2:
                score -= 35
                rest = rest[:-1]
            # Album/duration tail: mild penalty, and a card
            # label there is still just the album column.
            score -= min(10, len(rest))
        elif any(v and cls._contains_run(rest, v)
                 for v in req_variants):
            # Artist present but something (a version word, a
            # different credit) sits between title and artist.
            variant = next(
                v for v in req_variants
                if v and cls._contains_run(rest, v))
            before = rest[:cls._run_index(rest, variant)]
            if cls._variant_markers_in(before):
                return 0
            score += 15
        else:
            if any(word in rest for word in (
                    "album", "artist", "playlist", "podcast",
                    "episode", "single", "compilation")
                    if word not in req_core):
                return 0  # a card, not a track row
            if cls._variant_markers_in(rest):
                return 0
            if rest[:2] == ["various", "artists"]:
                return 0
            unexplained = [w for w in rest if not w.isdigit()]
            if req_artist and unexplained:
                # The named artist is nowhere in the element
                # and unexplained words follow the title: a
                # longer different title ("<title> Brick
                # Road"), not this track.  A bare exact title
                # (rest empty) stays a candidate -- songs-list
                # rows often expose title and artist as
                # separate elements, and GSMTC decides.
                return 0
            # No artist named: title+artist/album row or a
            # longer title sharing the prefix; ranked below a
            # bare exact title, GSMTC title check decides.
            score -= min(20, 4 * len(rest))
        # Episode/podcast kind label as the last non-duration
        # word of the row tail ("<title> <artist> <show>
        # Episode 27:41") is a show row, not the track, even
        # though title+artist lead it.  A long-form advertised
        # duration demotes below exact rank (fallback only):
        # pre-click it is indistinguishable from an episode
        # row, and a plausible-length exact row must win.
        tail = [w for w in cls._norm_words(cand_text)
                if not w.isdigit()]
        if tail and tail[-1] in ("episode", "podcast") and \
                tail[-1] not in req_core and \
                tail[-1] not in cls._norm_words(req_artist):
            return 0
        score = max(1, score + cls._role_bonus(role, is_play))
        advertised = cls._parse_duration_text(cand_text)
        if advertised is not None and \
                advertised >= cls._LONG_FORM_S:
            score = min(score, 120)
        return score

    @staticmethod
    def _role_bonus(role, is_play):
        if role in ("button", "listitem", "row", "treeitem"):
            return 5
        if role in ("text", "link") and not is_play:
            return -2
        return 0

    @staticmethod
    def _contains_run(words, run):
        return any(words[i:i + len(run)] == run
                   for i in range(len(words) - len(run) + 1))

    @staticmethod
    def _run_index(words, run):
        for i in range(len(words) - len(run) + 1):
            if words[i:i + len(run)] == run:
                return i
        return len(words)

    def _point_occluded_for_owner(self, centre, owner_hwnd):
        """True when a coordinate click at ``centre`` would
        land on a different window than the control's owner:
        the point is outside the owner window, or a window
        above the owner in z-order covers it.  False when the
        point is exposed on the owner, None when geometry is
        unknown (no owner/centre/rects to judge by)."""
        if centre is None or not owner_hwnd:
            return None
        wins = self._windows()
        owner = None
        index = -1
        for i, info in enumerate(wins):
            if int(getattr(info, "hwnd", 0) or 0) \
                    == int(owner_hwnd):
                owner, index = info, i
                break
        if owner is None:
            return None
        rect = self._info_rect_xyxy(owner)
        if rect is None:
            return None
        x, y = centre
        if not (rect[0] <= x < rect[2]
                and rect[1] <= y < rect[3]):
            return True  # stale/off-window element geometry
        for info in wins[:index]:
            if getattr(info, "minimized", False):
                continue
            if str(getattr(info, "title", "") or "").strip() \
                    == "JARVIS overlay":
                continue  # own click-through cursor/card
            other = self._info_rect_xyxy(info)
            if other is not None and \
                    other[0] <= x < other[2] and \
                    other[1] <= y < other[3]:
                return True
        return False

    @staticmethod
    def _pattern_offered(ctrl, method):
        """True/False/None: does the live element offer the
        UIA pattern behind ``method``?

        pywinauto iface_* properties raise bare
        NoPatternInterfaceError when absent -> False, and the
        method must never be called (overlay77 root cause).
        A readable iface -> True.  No iface attribute at all
        (fakes, other backends) -> None, unknown: the callable
        itself is the only evidence, try it."""
        iface_name = _PATTERN_IFACES.get(method)
        if iface_name is None:
            return None
        try:
            iface = getattr(ctrl, iface_name)
        except Exception as exc:
            if type(exc).__name__ == "NoPatternInterfaceError":
                return False
            if isinstance(exc, AttributeError):
                return None
            return False
        return iface is not None

    def _record_delivery(self, disposition, method="",
                         rungs=(), note=""):
        self.last_delivery = {
            "disposition": disposition,
            "method": method,
            "rungs": list(rungs),
            "retry_safe": disposition == DELIVERY_NOT_DELIVERED,
            "note": note,
        }
        return self.last_delivery

    def mark_delivery_verified(self, note="end state verified"):
        """Caller verified the exact end state after a dispatch:
        upgrade delivered_unverified -> delivered_verified.
        Never upgrades uncertain/not-delivered."""
        delivery = getattr(self, "last_delivery", None) or {}
        if delivery.get("disposition") == DELIVERY_UNVERIFIED:
            delivery = dict(delivery)
            delivery["disposition"] = DELIVERY_VERIFIED
            delivery["retry_safe"] = False
            delivery["note"] = note
            self.last_delivery = delivery
        return getattr(self, "last_delivery", None)

    def _dispatch_activation(self, ctrl, methods, guard=None,
                             centre=None) -> bool:
        """Pattern-availability ladder with delivery
        dispositions.  Caller order is preserved (frozen
        paths keep their proven rung order); known-absent
        patterns are recorded unsupported and never called;
        pre-delivery failures continue to the next rung; a
        dispatch that may have acted then raised stops the
        ladder as delivery_uncertain instead of repeating."""
        rungs = []
        for method in methods:
            offered = self._pattern_offered(ctrl, method)
            if offered is False:
                rungs.append(f"{method}:unsupported")
                continue
            try:
                fn = getattr(ctrl, method, None)
            except Exception as exc:
                self.last_click_error = (
                    f"{method}: {_exc_note(exc)}")
                rungs.append(f"{method}:failed:"
                             f"{type(exc).__name__}")
                continue
            if not callable(fn):
                rungs.append(f"{method}:unsupported")
                continue
            try:
                fn()
            except Exception as exc:
                self.last_click_error = (
                    f"{method}: {_exc_note(exc)}")
                if type(exc).__name__ in _NOT_DELIVERED_EXC:
                    rungs.append(f"{method}:failed:"
                                 f"{type(exc).__name__}")
                    continue
                rungs.append(f"{method}:uncertain:"
                             f"{type(exc).__name__}")
                self._record_delivery(
                    DELIVERY_UNCERTAIN, method, rungs,
                    "dispatch may have acted; not repeated")
                return False
            rungs.append(f"{method}:done")
            landing = None
            if guard is not None and hasattr(guard,
                                             "note_landing"):
                try:
                    landing = guard.note_landing()
                except Exception as exc:
                    _record_error(self, "last_pointer_error",
                                  "pointer landing read", exc)
                    landing = None
            self._note_pointer_landing(landing or centre)
            self._record_delivery(
                DELIVERY_UNVERIFIED, method, rungs,
                "dispatched; end state not yet verified")
            return True
        if guard is not None and hasattr(guard, "note_landing"):
            try:
                self._note_pointer_landing(
                    guard.note_landing() or centre)
            except Exception as exc:
                _record_error(self, "last_pointer_error",
                              "pointer landing note", exc)
        pointer_only = not any(
            m in ("click_input", "double_click_input")
            for m in methods)
        self._record_delivery(
            DELIVERY_NOT_DELIVERED, "", rungs,
            "pointer_only: no pattern offered and coordinate "
            "rung unavailable" if pointer_only else
            "no rung delivered")
        return False

    def _click_control(self, ctrl, *, double=False,
                       prefer_invoke=False,
                       prefer_select=False,
                       owner_hwnd=0,
                       consequential: bool = False,
                       expect_kind: str = "",
                       expect_label: str = "",
                       vision_candidates=None,
                       vision_uncertainty=(),
                       after_proof: bool = False) -> bool:
        """Activate a UIA control. click_input moves the real
        pointer to the control, so the whole activation runs
        inside the pointer-return guard; invoke/select do not
        move it but are guarded anyway -- one rule for every
        foreground click path, success or failure (smoke T02).

        The guard's expected landing is read back from the
        real pointer immediately after the click, not assumed
        to be the control centre: DPI scaling or a modal
        intercepting the click lands it elsewhere, and
        comparing against the centre misread that landing as
        a user grab and stranded the pointer there.
        ``prefer_invoke`` (modal dismiss buttons) tries the
        pointer-free pattern first.  When ``owner_hwnd`` is
        known and the control's centre is covered by another
        window (or outside the owner), coordinate clicks are
        dropped entirely: click_input would "succeed" on the
        covering window and the routine would read the
        unchanged end state as the candidate being wrong.
        Pointer-free invoke/select still work on a covered
        window; with neither available the click honestly
        fails instead of hitting the wrong app."""
        self.last_click_error = ""  # never stale from prior try
        if double:
            methods = ("double_click_input", "click_input",
                       "invoke")
        elif prefer_select:
            # Tab selection: the UIA select pattern first, so
            # the real pointer never moves for a tab switch;
            # click_input (pointer-guarded, returned) is only
            # the fallback when no pattern is exposed.
            methods = ("select", "invoke", "click_input")
        elif prefer_invoke:
            methods = ("invoke", "click_input", "select")
        else:
            methods = ("click_input", "invoke", "select")
        if consequential:
            # JARVIS sees what it is about to activate: conclusive
            # structure costs no capture/vision call; ambiguity
            # (duplicate kinds, modal, occlusion, unnamed kind)
            # consults the target crop; refusal/replan returns
            # False so callers take another route or fail
            # honestly -- never a blind consequential click.
            from friday.human.vision_loop import (
                Expectation)
            label = expect_label or self._element_name(ctrl)
            bounds = self._ctrl_bounds(ctrl)
            candidates = vision_candidates
            if candidates is None:
                candidates = [self._vision_candidate(
                    ctrl, kind=expect_kind)]
            if prefer_invoke or prefer_select:
                foreground, occluded = None, None
            else:
                try:
                    foreground, occluded = \
                        self._vision_context(
                            bounds, owner_hwnd)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(self, "last_click_error",
                                  "_click_control", exc)
                    # Enumeration failure is unknown context,
                    # not a reason to kill the activation.
                    foreground, occluded = None, None
                if not owner_hwnd:
                    # Without a known owner, enumeration cannot
                    # attribute foreground/occlusion to this
                    # control honestly.
                    foreground, occluded = None, None
            decision = self._vision_gate_before(
                Expectation(
                    action="click", label=label,
                    kind=expect_kind, consequential=True,
                    window_rect=self._window_rect_tuple(),
                    target_bounds=bounds,
                    # Only callers whose upstream verifies the
                    # end state may pass after_proof=True; the
                    # default refuses soft-uncertainty clicks
                    # without pixel proof.
                    after_proof=after_proof),
                candidates, foreground=foreground,
                occluded=occluded,
                uncertainty=tuple(vision_uncertainty or ()))
            if decision is not None and not decision.ok:
                self._record_delivery(
                    DELIVERY_NOT_DELIVERED, "",
                    ("vision_gate:refused",),
                    "vision gate refused; nothing dispatched")
                return False
        centre = None
        try:
            rect = ctrl.element_info.rectangle
            if rect.width() > 0 and rect.height() > 0:
                centre = (rect.left + rect.width() // 2,
                          rect.top + rect.height() // 2)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_click_error",
                          "_click_control", exc)
            centre = None
        try:
            _occluded = self._point_occluded_for_owner(
                centre, owner_hwnd)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_click_error",
                          "_click_control", exc)
            _occluded = None
        if _occluded is True:
            methods = ("invoke", "select", "toggle")
        if self._pointer_user_active():
            # The user's hand is on the mouse: yield the real
            # pointer entirely -- pointer-free patterns only,
            # never a coordinate click that seizes it mid-glide.
            methods = tuple(m for m in methods
                            if m in ("invoke", "select",
                                     "toggle")) or \
                ("invoke", "select", "toggle")
        try:
            _guard_ctx = self._pointer_guard()
            guard = _guard_ctx.__enter__()
        except Exception as exc:
            if getattr(exc, "cancelled", False):
                raise
            # Pointer-return machinery failing must not kill
            # every activation identically; proceed unguarded
            # and name it in vision evidence for the report.
            self.last_vision_evidence = (
                getattr(self, "last_vision_evidence", "")
                + f" pointer-guard raised {_exc_note(exc)}")
            import contextlib
            _guard_ctx = contextlib.nullcontext()
            guard = _guard_ctx.__enter__()
        try:
            if centre is not None and hasattr(guard, "expect"):
                try:
                    guard.expect(centre)
                except Exception as exc:
                    self.last_pointer_error = (
                        "pointer aim note failed: "
                        + _exc_note(exc))
                # Aim recorded live: the glide corridor to this
                # centre is JARVIS movement, not a user grab.
                self._note_pointer_landing(centre)
            return self._dispatch_activation(
                ctrl, methods, guard=guard, centre=centre)
        finally:
            try:
                _guard_ctx.__exit__(None, None, None)
            except Exception as exc:
                # Pointer restore failed: stranded cursor
                # must be visible, not swallowed in finally
                # (which would also mask a primary error
                # only by silence).
                self.last_pointer_error = (
                    "pointer-guard restore failed: "
                    + _exc_note(exc))
                self.last_vision_evidence = (
                    getattr(self, "last_vision_evidence", "")
                    + " pointer-guard restore failed "
                    + _exc_note(exc))

    @staticmethod
    def _element_selected(ctrl) -> bool:
        """UIA selection state, best effort across patterns and
        fakes; False when unreadable (never guessed)."""
        iface = _safe_iface(ctrl, "iface_selection_item")
        if iface is not None:
            try:
                if bool(iface.CurrentIsSelected):
                    return True
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_element_selected failed: %s",
                          _exc_note(exc))
        # The highlighted overlay row may expose keyboard
        # focus rather than a selection pattern (CEF rows).
        # Any readable True counts: a row reporting
        # selected=False but focused=True is the highlighted
        # row, and returning the first readable False hid it.
        for attr in ("is_selected", "selected",
                     "has_keyboard_focus",
                     "is_keyboard_focused"):
            try:
                value = getattr(ctrl, attr, None)
                if callable(value):
                    value = value()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_element_selected failed: %s",
                          _exc_note(exc))
                value = None
            if value is True:
                return True
        return False

    @staticmethod
    def _element_focused(ctrl) -> bool:
        """Keyboard-focus state only (not selection), best
        effort; False when unreadable."""
        for attr in ("has_keyboard_focus",
                     "is_keyboard_focused"):
            try:
                value = getattr(ctrl, attr, None)
                if callable(value):
                    value = value()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                log.debug("_element_focused failed: %s",
                          _exc_note(exc))
                value = None
            if value is True:
                return True
        return False

    @staticmethod
    def _element_rect(ctrl):
        """(left, top, right, bottom) or None, across UIA
        rectangles (right/bottom attrs) and fakes
        (width()/height() methods)."""
        try:
            rect = ctrl.element_info.rectangle
            left, top = float(rect.left), float(rect.top)
            right = getattr(rect, "right", None)
            bottom = getattr(rect, "bottom", None)
            if right is None:
                right = left + float(rect.width())
            if bottom is None:
                bottom = top + float(rect.height())
            finite = DesktopSurface._finite_rect(
                (left, top, right, bottom))
            if finite is None or finite[2] <= finite[0] \
                    or finite[3] <= finite[1]:
                return None
            return finite
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_element_rect failed: %s",
                      _exc_note(exc))
            return None

    def _row_bands(self, elements):
        """Named elements clustered into visual rows by
        geometry: [{top,bottom,left,right,items:[(ctrl,name,
        role,rect)]}] in top order.

        CEF result rows often expose no row element at all:
        title, artist and kind label are separate Text
        elements stacked/aligned in one visual row, so a
        per-element name parse sees a bare title (never
        enough identity to play) or nothing.  Bands rebuild
        the row the user sees.  Elements sharing one
        identical rectangle (no real geometry) never form a
        band -- synthesis from invented positions would be
        guessing."""
        items = []
        for ctrl in elements or []:
            name = self._element_name(ctrl)
            if not name:
                continue
            role = self._element_role(ctrl).lower()
            if role in ("edit", "combobox", "searchbox",
                        "window", "dialog", "pane", "group",
                        "custom", "document", "list", "tree",
                        "toolbar", "menu", "menubar"):
                continue
            words = " ".join(self._norm_words(name))
            if words in ("navigate", "enter open",
                         "shift enter play", "open", "play") \
                    or "shift enter" in words:
                continue
            rect = self._element_rect(ctrl)
            if rect is None:
                continue
            items.append((ctrl, name, role, rect))
        items.sort(key=lambda it: (it[3][1], it[3][0]))
        bands = []
        for item in items:
            _ctrl, _name, _role, rect = item
            placed = False
            # Items arrive in top order, so only recent bands
            # can still accept this element.
            for band in reversed(bands[-60:]):
                overlap = min(band["bottom"], rect[3]) - \
                    max(band["top"], rect[1])
                gap = rect[1] - band["bottom"]
                aligned = abs(rect[0] - band["left"]) <= 80
                # Same visual row, not merely same height:
                # sidebar/page text at the overlay row's
                # height but far left is a different row.
                near_x = rect[0] <= band["right"] + 120 and \
                    rect[2] >= band["left"] - 120
                # A narrow right-column badge (kind label /
                # duration) belongs to the row across a wider
                # gap; losing it loses Track-vs-Playlist
                # identity.  Wide sidebar text does not.
                badge = rect[2] - rect[0] <= 130 and \
                    band["top"] - 6 <= (rect[1] + rect[3]) / 2 \
                    <= band["bottom"] + 6 and \
                    rect[0] <= band["right"] + 240
                near_x = near_x or badge
                if near_x and (overlap > 2 or
                               (0 <= gap <= 16 and aligned)):
                    band["items"].append(item)
                    band["top"] = min(band["top"], rect[1])
                    band["bottom"] = max(band["bottom"], rect[3])
                    band["left"] = min(band["left"], rect[0])
                    band["right"] = max(band["right"], rect[2])
                    placed = True
                    break
            if not placed:
                bands.append({
                    "top": rect[1], "bottom": rect[3],
                    "left": rect[0], "right": rect[2],
                    "items": [item]})
        bands.sort(key=lambda b: (b["top"], b["left"]))
        return [b for b in bands
                if len({it[3] for it in b["items"]}) > 1
                or len(b["items"]) == 1]

    def _synthesized_candidates(self, elements, query, seen):
        """Ranked tuples rebuilt from split-field visual rows
        (title/artist/kind as separate elements).  Only a
        composite naming exact title+artist (score >= 140)
        is synthesised; a bare-title band stays unplayed."""
        out = []
        title_cores = [self._title_parts(t)[0]
                       for t, _a in
                       self._parse_track_request(query)]
        index_of = {id(c): i
                    for i, c in enumerate(elements or [])}
        for band in self._row_bands(elements):
            if len(band["items"]) < 2:
                continue
            # Reading order by column, then vertical: title
            # above artist in the left column, kind label in
            # the right column last.
            ordered = sorted(
                band["items"],
                key=lambda it: (round(it[3][0] / 60.0),
                                it[3][1], it[3][0]))
            names = []
            for _ctrl, name, _role, _rect in ordered:
                if name not in names:
                    names.append(name)
            composite = " ".join(names)
            key = " ".join(self._norm_words(composite))
            if not key or key in seen:
                continue
            score, _is_play = self._candidate_parse(
                composite, "listitem", query)
            if score < 140:
                continue
            ctrl = ordered[0][0]
            for cand_ctrl, name, _role, _rect in ordered:
                words = self._norm_words(name)
                if any(core and words[:len(core)] == core
                       for core in title_cores):
                    ctrl = cand_ctrl
                    break
            seen.add(key)
            out.append((score, -index_of.get(id(ctrl), 0),
                        ctrl, False, composite, key))
        return out

    def _overlay_bands(self, elements):
        """Visual result rows of the quick-search overlay:
        bands below its query box / key hints and overlapping
        the box horizontally (sidebar rows beside the overlay
        are not overlay results).  [] without geometry."""
        threshold = None
        box_rect = None
        for ctrl in elements or []:
            role = self._element_role(ctrl).lower()
            rect = self._element_rect(ctrl)
            if rect is None:
                continue
            if role in ("edit", "combobox", "searchbox") \
                    and box_rect is None:
                box_rect = rect
                threshold = rect[3]
            words = " ".join(self._norm_words(
                self._element_name(ctrl)))
            if "shift enter" in words or words == "navigate":
                threshold = max(threshold or 0, rect[3])
        if threshold is None:
            return []
        bands = []
        for band in self._row_bands(elements):
            if band["top"] < threshold - 4:
                continue
            if box_rect is not None and (
                    band["right"] <= box_rect[0]
                    or band["left"] >= box_rect[2]):
                continue
            bands.append(band)
        return bands

    def _overlay_hints_present(self, elements) -> bool:
        """The quick-search overlay advertises its own keys
        (Navigate / Enter Open / Shift+Enter Play).  Those
        hints in the tree prove the overlay surface even when
        this routine did not open it itself (it can already be
        open from an earlier strategy)."""
        names = [" ".join(self._norm_words(
            self._element_name(ctrl)))
            for ctrl in elements or []]
        # Hints are often split across sibling text elements
        # ("Shift+Enter" / "Play", "Enter" / "Open" /
        # "Navigate" as separate nodes): joining with a
        # separator and requiring one contiguous phrase read
        # a plainly-open overlay as absent/unknown, so the
        # close ladder never engaged its proven-present
        # rungs on the real surface.  Judge the token set.
        tokens = set()
        for name in names:
            tokens.update(name.split())
        joined = " ".join(names)
        return ("shift enter play" in joined
                or ({"shift", "enter", "play"} <= tokens)
                or ("enter open" in joined
                    and "navigate" in joined)
                or ({"enter", "open", "navigate"} <= tokens))

    def _quick_search_activation(self, elements, ranked,
                                 fresh, query, deadline=None):
        """Play the exact candidate on the quick-search overlay
        with the overlay's own advertised shortcut, or None to
        fall through to row activation.

        Overlay semantics, learned from the surface itself:
        Enter opens the highlighted item, Shift+Enter plays
        it, Up/Down move the highlight, and the first result
        starts highlighted.  A row click/double-click/Enter
        therefore never starts playback there -- it opens a
        page (or nothing) while the queue stays paused.  The
        shortcut is only pressed once the exact title+artist
        candidate is verified in the tree AND known to be the
        highlighted row (selection state, first-row position,
        or Down-navigation from the first row with selection
        re-verified when readable).  A highlighted playlist /
        single / same-title row is never played blind."""
        if not fresh:
            return None
        if not (getattr(self, "_spotify_quick_search_open",
                        False)
                or self._overlay_hints_present(elements)):
            return None
        if self._spotify_foreground_state == "background":
            return None  # keys would go to the covering app
        score, neg_index, ctrl, is_play, name, _key = fresh[0]
        # Exact title+artist evidence required: a bare-title
        # row in the overlay could be any recording, and the
        # shortcut plays whatever is highlighted.
        if is_play or score < 140:
            return None
        index = -neg_index
        selected = [c for c in ranked
                    if self._element_selected(c[2])]
        exact_selected = any(c[2] is ctrl for c in selected)
        # Row-role elements in tree order are the overlay's
        # result list; the exact candidate's position in it is
        # how many Down presses separate it from the default
        # first-row highlight.  Only rows after the overlay's
        # query box count: the app sidebar's own list items
        # sit earlier in the tree and are not overlay results.
        box_index = -1
        for i, other in enumerate(elements):
            if i >= index:
                break
            if self._element_role(other).lower() in (
                    "edit", "textbox", "searchbox",
                    "combobox"):
                box_index = i
        rows = [c for i, c in enumerate(elements)
                if i > box_index
                and self._element_role(c).lower() in (
                    "listitem", "list item", "option", "row",
                    "treeitem", "tree item")
                and self._element_name(c)]
        position = None
        # Visual bands are the reliable row order when the
        # scan is shallow-first (not document order) and when
        # rows are split-field text with no row element: the
        # exact candidate's band index below the query box is
        # its distance from the default first-row highlight.
        bands = self._overlay_bands(elements)
        for pos, band in enumerate(bands):
            if any(it[0] is ctrl for it in band["items"]):
                position = pos
                rows = [b["items"][0][0] for b in bands]
                break
        if position is None:
            for pos, row in enumerate(rows):
                if row is ctrl:
                    position = pos
                    break
        if position is None and not exact_selected:
            # No row roles exposed: only the first result can
            # be known highlighted, and only when nothing
            # title-shaped sits above the exact candidate.
            title_cores = [self._title_parts(t)[0]
                           for t, _a in
                           self._parse_track_request(query)]
            earlier = []
            for i, other in enumerate(elements):
                if i >= index:
                    break
                words = self._norm_words(
                    self._element_name(other))
                if any(core and self._contains_run(words, core)
                       for core in title_cores):
                    earlier.append(other)
            if earlier:
                return None
            position = 0
        self._ensure_spotify_foreground(deadline=deadline)
        if self._spotify_foreground_state == "background":
            return None
        if not exact_selected and position:
            start = 0
            if selected:
                for pos, row in enumerate(rows):
                    if row is selected[0][2]:
                        start = pos
                        break
            steps = position - start
            if steps < 0:
                return None  # highlight below exact: do not guess
            for _ in range(steps):
                self.press_key("Down")
                self._sleep(0.08)
            # Re-verify the highlight when selection is
            # readable at all; a highlight that landed on a
            # different row must not be played.
            try:
                _win, fresh_elements = self._spotify_elements(
                    deadline=deadline)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_quick_search_activation", exc)
                fresh_elements = []
            now_selected = [
                c for c in fresh_elements
                if self._element_selected(c)]
            if now_selected:
                # The highlighted row may be split-field text:
                # judge the visual band containing the selected
                # / focused element, not its bare title alone.
                fresh_bands = self._overlay_bands(fresh_elements)
                def _selected_exact(ctrl):
                    if self._candidate_parse(
                            self._element_name(ctrl),
                            self._element_role(ctrl),
                            query)[0] >= 140:
                        return True
                    for band in fresh_bands:
                        if any(it[0] is ctrl
                               for it in band["items"]):
                            composite = " ".join(
                                it[1] for it in sorted(
                                    band["items"],
                                    key=lambda it: (
                                        round(it[3][0] / 60.0),
                                        it[3][1], it[3][0])))
                            return self._candidate_parse(
                                composite, "listitem",
                                query)[0] >= 140
                    return False
                if not any(_selected_exact(c)
                           for c in now_selected):
                    return None
        # Vision closed loop before the highlight-dependent
        # keypress: a verified exact highlight is conclusive
        # (zero vision calls); an inferred highlight, a
        # same-title trap of another kind, a modal, or unknown
        # foreground consults the target crop first.  Refusal
        # falls through to row activation / re-search instead
        # of playing whatever happens to be highlighted.
        from friday.human.vision_loop import Expectation
        candidates = self._media_vision_candidates(ranked)
        if exact_selected or position:
            candidates = [
                type(c)(label=c.label, kind=c.kind, role=c.role,
                        bounds=c.bounds, enabled=c.enabled,
                        highlighted=(c.label == name),
                        source=c.source,
                        truncated_label=c.truncated_label)
                for c in candidates]
        uncertainty = list(self._media_uncertainty(
            ranked, name, query))
        if not exact_selected and not position:
            from friday.human.vision_loop import (
                Reason, ReasonCode)
            uncertainty.append(Reason(
                ReasonCode.HIGHLIGHT_INFERRED,
                "highlight inferred from first-row position, "
                "not read from selection state"))
        foreground = True if getattr(
            self, "_spotify_foreground_state", "") == \
            "foreground" else None
        _fg, occluded = self._vision_context(
            self._ctrl_bounds(ctrl), self._spotify_hwnd)
        decision = self._vision_gate_before(
            Expectation(
                action="play", label=name, kind="track",
                consequential=True, needs_highlight=True,
                window_rect=self._window_rect_tuple(),
                target_bounds=self._ctrl_bounds(ctrl),
                # Proof: search-and-play only claims done on
                # settled GSMTC identity (title+artist, kind,
                # advancing) after this keypress.
                after_proof=True),
            candidates, foreground=foreground,
            occluded=occluded,
            truncated=bool(getattr(
                self, "_spotify_last_scan_truncated", False)),
            uncertainty=tuple(uncertainty))
        if decision is not None and not decision.ok:
            return None
        self.press_key("shift+enter")
        return "overlay_play", name

    def _promo_blocks_overlay_keyboard(self, elements,
                                       promo_ctrl, cand_ctrl):
        """Whether a stuck promo modal owns the keyboard /
        covers the exact candidate, so the overlay's
        Shift+Enter must NOT be sent (it could land on the
        modal's default button -- never risk the purchase
        CTA).  A promo behind or alongside the quick-search
        overlay does not block it: the candidate/box holding
        selection or focus proves the overlay is the live
        surface, and a promo that does not overlap the
        candidate cannot be covering it.  Only positive
        evidence blocks: a promo button focused, or promo
        geometry covering the candidate with no overlay
        focus/selection evidence at all."""
        from friday.human.dialogs import is_purchase_cta
        promo_norm = _norm_button(
            self._element_name(promo_ctrl))
        for ctrl in elements or []:
            if ctrl is cand_ctrl:
                continue
            if self._element_role(ctrl).lower() not in (
                    "button", "splitbutton", "split button",
                    "hyperlink", "custom", ""):
                continue
            name = self._element_name(ctrl)
            if (_norm_button(name) == promo_norm
                    or is_purchase_cta(name)) and \
                    self._element_focused(ctrl):
                return True
        if self._element_selected(cand_ctrl):
            return False
        for ctrl in elements or []:
            if self._element_role(ctrl).lower() in (
                    "edit", "textbox", "searchbox",
                    "combobox") and self._element_focused(ctrl):
                return False
        promo_rect = self._element_rect(promo_ctrl)
        cand_rect = self._element_rect(cand_ctrl)
        if promo_rect is not None and cand_rect is not None:
            overlap_w = min(promo_rect[2], cand_rect[2]) - \
                max(promo_rect[0], cand_rect[0])
            overlap_h = min(promo_rect[3], cand_rect[3]) - \
                max(promo_rect[1], cand_rect[1])
            cand_area = max(
                1.0, (cand_rect[2] - cand_rect[0])
                * (cand_rect[3] - cand_rect[1]))
            if overlap_w > 0 and overlap_h > 0 and \
                    overlap_w * overlap_h > 0.25 * cand_area:
                return True
        return False

    def _click_track_row(self, query: str, wait_polls: int = 10,
                         exclude=(), deadline=None,
                         activation: str = "auto",
                         wide: bool = False):
        """Wait for search results, then activate the best
        remaining track candidate.  Returns (kind, name) --
        kind "play" for a Play control, "row" for a
        double-clicked track row (caller confirms with Enter
        when the window is foreground), "activated" for a
        pointer-free invoke/select -- or None when no
        (further) candidate appeared.  ``exclude`` holds
        normalised names verified wrong or already attempted
        on this surface, so a retry clicks the next distinct
        candidate, not the same recording again under its
        duplicate listing.  ``activation="invoke"`` is the
        escalation for a candidate whose coordinate click
        started nothing: invoke/select reach a covered window
        and cannot land on the covering app.

        Candidates are ranked from the same scan that finds
        a promo/upsell modal, and the modal is dismissed
        before any pointer click -- clicking through a modal
        lands on it.  But a modal that will not dismiss does
        not automatically block an exact candidate: one
        behind or alongside the quick-search overlay leaves
        the overlay's verified Shift+Enter (and a Play
        control's pointer-free invoke) fully usable, and
        raising before ranking threw that candidate away
        (overlay15 smoke).  Only pointer activation, or
        keyboard activation the modal evidently owns, is
        blocked.  A modal the promo rules cannot dismiss
        gets one bounded general recovery pass first.
        Polling is bounded by ``deadline``; results naming
        the title but only in wrong versions fail fast
        instead of polling out."""
        excluded = set(exclude)
        title_cores = [self._title_parts(t)[0]
                       for t, _a in
                       self._parse_track_request(query)]
        near_miss_polls = 0
        for attempt in range(max(1, wait_polls)):
            self._check_cancelled()
            if deadline is not None and attempt and \
                    self._spotify_time_left(deadline) <= 0.2:
                break
            _window, elements = self._spotify_elements(
                deadline=deadline,
                cap=2600 if wide or (
                    attempt >= 1 and getattr(
                        self, "_spotify_scan_truncated",
                        False))
                else 1200)
            promo_ctrl = self._promo_dismiss_control(elements)
            # Positive overlay evidence only restricts
            # activation: hints in the tree, or a truncated
            # scan while the overlay is known open (hints may
            # sit beyond the cap).  Hints absent from a
            # complete scan is a page surface, however the
            # routine arrived there; the known-open flag
            # itself is only cleared by the verified close /
            # settled scan, so quick-search semantics survive
            # trees that never expose the hints.
            overlay_open = self._overlay_hints_present(elements) \
                or (getattr(self, "_spotify_quick_search_open",
                            False)
                    and getattr(
                        self, "_spotify_last_scan_truncated",
                        False))
            if self._overlay_hints_present(elements):
                self._spotify_quick_search_open = True
            ranked = []
            seen = set()
            near_miss = False
            for index, ctrl in enumerate(elements):
                name = self._element_name(ctrl)
                score, is_play = self._candidate_parse(
                    name, self._element_role(ctrl), query)
                if score <= 0:
                    # Results naming the title exist but every
                    # one is a wrong version / wrong artist:
                    # callers must not fall back to blindly
                    # playing the top result.
                    words = self._norm_words(name)
                    if any(core and self._contains_run(words, core)
                           for core in title_cores):
                        near_miss = True
                    continue
                key = " ".join(self._norm_words(name))
                if key in seen:
                    continue  # duplicate listing, same recording
                seen.add(key)
                ranked.append((score, -index, ctrl, is_play,
                               name, key))
            # Split-field rows (title/artist/kind as separate
            # Text elements, no named row) rebuild into exact
            # candidates from visual bands.
            ranked.extend(self._synthesized_candidates(
                elements, query, seen))
            ranked.sort(key=lambda c: c[:2], reverse=True)
            fresh = [c for c in ranked if c[5] not in excluded]
            if not (fresh and fresh[0][0] >= 140) and \
                    self._non_track_detail_shape(
                        elements, query):
                # Non-track detail page with no exact row:
                # the best remaining candidate is the
                # episode/show item itself (demoted, never
                # exact).  Activating it only re-opens /
                # resumes the episode; say no candidate so
                # the caller re-enters search.
                return None
            if promo_ctrl is not None:
                if self._dismiss_spotify_promo(
                        deadline, elements=elements):
                    continue  # re-scan the unblocked results
                if self._promo_identity(promo_ctrl) not in \
                        getattr(
                            self,
                            "_spotify_promo_dismiss_failed",
                            set()) and \
                        self._recover_spotify_modal(deadline):
                    # General recovery only for a modal the
                    # promo rules could not dismiss at all;
                    # re-clicking a known-stuck dismiss
                    # through recovery burns the slice.
                    continue
                # The modal would not dismiss.  An exact
                # candidate that needs no pointer through it
                # is still activatable: the quick-search
                # overlay's advertised Shift+Enter when the
                # modal does not own the keyboard / cover
                # the row, or a Play control's invoke.
                exact = fresh[0] if fresh and \
                    fresh[0][0] >= 140 else None
                if exact is not None and activation == "auto":
                    if not self._promo_blocks_overlay_keyboard(
                            elements, promo_ctrl, exact[2]):
                        overlay = \
                            self._quick_search_activation(
                                elements, ranked, fresh, query,
                                deadline=deadline)
                        if overlay is not None:
                            return overlay
                if exact is not None and (
                        exact[3] or (activation == "invoke"
                                     and not overlay_open)):
                    self._ensure_spotify_foreground(
                        deadline=deadline)
                    if self._click_control(
                            exact[2], prefer_invoke=True,
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True, after_proof=True,
                            expect_kind="track",
                            expect_label=self._element_name(exact[2]),
                            vision_candidates=
                            self._media_vision_candidates(ranked),
                            vision_uncertainty=
                            self._media_uncertainty(
                                ranked, exact[4], query)):
                        return ("play" if exact[3]
                                else "activated"), exact[4]
                if attempt < min(2, wait_polls - 1) and (
                        fresh or near_miss or getattr(
                            self,
                            "_spotify_last_scan_truncated",
                            False)):
                    # Results may still be loading / the
                    # truncated scan may not have reached the
                    # exact row yet: poll (widened) instead
                    # of failing on the modal immediately.
                    self._sleep(0.2)
                    continue
                # Pointer activation through a stuck modal
                # only strands the pointer on it.
                raise SurfaceUnavailable(
                    "a promo/upsell modal is blocking Spotify "
                    "and its dismiss button did not close it")
            if fresh and fresh[0][0] < 150 and attempt < 2 \
                    and attempt + 1 < wait_polls:
                # Only artist-less candidates so far; results
                # may still be loading an exact title+artist
                # control, which outranks a bare title row that
                # could be any recording of that title.
                self._sleep(0.2)
                continue
            if fresh:
                _score, _neg, ctrl, is_play, name, _key = fresh[0]
                if activation == "auto":
                    # Quick-search overlay: the advertised
                    # Shift+Enter plays the highlighted exact
                    # result; a row click or Enter only opens
                    # it.  Fastest reliable activation first,
                    # identity verified before the keypress.
                    overlay = self._quick_search_activation(
                        elements, ranked, fresh, query,
                        deadline=deadline)
                    if overlay is not None:
                        return overlay
                if overlay_open:
                    # The overlay is the live surface.  Only an
                    # exact Play control (title+artist in its
                    # own name) may be invoked pointer-free;
                    # a row click/invoke here can land on the
                    # overlay (opens, not plays) or reach a
                    # background result behind it -- starting
                    # background podcast/show content while
                    # the exact row sits highlighted.  No safe
                    # activation on this surface: say so and
                    # let the caller close/re-search.
                    exact_play = next(
                        (c for c in fresh
                         if c[3] and c[0] >= 200), None)
                    if exact_play is None:
                        return None
                    self._ensure_spotify_foreground(
                        deadline=deadline)
                    if self._click_control(
                            exact_play[2], prefer_invoke=True,
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True, after_proof=True,
                            expect_kind="track",
                            expect_label=self._element_name(exact_play[2]),
                            vision_candidates=
                            self._media_vision_candidates(ranked),
                            vision_uncertainty=
                            self._media_uncertainty(
                                ranked, exact_play[4], query)):
                        return "play", exact_play[4]
                    return None
                self._ensure_spotify_foreground(
                    deadline=deadline)
                if activation == "invoke":
                    if self._click_control(
                            ctrl, prefer_invoke=True,
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True, after_proof=True,
                            expect_kind="track", expect_label=self._element_name(ctrl),
                            vision_candidates=
                            self._media_vision_candidates(ranked),
                            vision_uncertainty=
                            self._media_uncertainty(
                                ranked, name, query)):
                        return "activated", name
                elif is_play:
                    # Play controls invoke cleanly and cannot
                    # land on a covering window; coordinate
                    # click is only the fallback.
                    if self._click_control(
                            ctrl, prefer_invoke=True,
                            owner_hwnd=self._spotify_hwnd,
                            consequential=True, after_proof=True,
                            expect_kind="track", expect_label=self._element_name(ctrl),
                            vision_candidates=
                            self._media_vision_candidates(ranked),
                            vision_uncertainty=
                            self._media_uncertainty(
                                ranked, name, query)):
                        return "play", name
                elif self._click_control(
                        ctrl, double=True,
                        owner_hwnd=self._spotify_hwnd,
                        consequential=True, after_proof=True,
                        expect_kind="track",
                        expect_label=self._element_name(ctrl), vision_candidates=
                        self._media_vision_candidates(ranked),
                        vision_uncertainty=
                        self._media_uncertainty(
                            ranked, name, query)):
                    return "row", name
                raise SurfaceUnavailable(
                    "found the track result in Spotify but "
                    "could not click it")
            if ranked:
                return "excluded", ""  # only tried candidates
            if near_miss:
                near_miss_polls += 1
                if near_miss_polls >= 2:
                    return "rejected", ""
            if attempt + 1 < wait_polls:
                self._sleep(0.2)
        return None

    def _click_main_play_button(self, deadline=None,
                                query: str = "") -> bool:
        """Click a page-level Play button (track/album page),
        excluding the bottom transport bar so a paused previous
        track is not resumed by mistake.  With ``query`` given,
        exact-title evidence must be on the page (an element
        naming the requested track, or the window title naming
        it): a bare Play on a search/home page would resume
        whatever queue track is paused, which is the state
        this routine exists to replace."""
        self._dismiss_spotify_promo(deadline)
        window, elements = self._spotify_elements(
            deadline=deadline)
        if query and self._non_track_detail_shape(
                elements, query):
            # Episode/show detail page: its Play resumes
            # the non-track item, however exactly its
            # combined title names the requested track.
            # Recovery re-enters search instead.
            return False
        if query:
            title_named = False
            try:
                win_title = str(window.window_text() or "")
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_click_main_play_button", exc)
                win_title = ""
            cores = [self._title_parts(t)[0]
                     for t, _a in
                     self._parse_track_request(query)]
            title_words = self._norm_words(win_title)
            title_named = any(
                core and self._contains_run(title_words, core)
                for core in cores)
            element_named = any(
                self._candidate_parse(
                    self._element_name(ctrl),
                    self._element_role(ctrl), query)[0] > 0
                for ctrl in elements)
            if not (title_named or element_named):
                return False
        window_bottom = None
        try:
            rect = window.rectangle()
            window_bottom = rect.top + rect.height()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_click_main_play_button", exc)
            window_bottom = None
        for ctrl in elements:
            if self._element_name(ctrl).lower() != "play":
                continue
            if window_bottom is not None:
                try:
                    rect = ctrl.element_info.rectangle
                    if rect.top > window_bottom - 140:
                        continue  # transport bar, not page play
                except Exception as exc:
                    # Position unknown: this Play may be the
                    # transport bar resuming the paused queue
                    # track.  Skip it, never click blind.
                    self.last_click_error = (
                        "page Play position unreadable: "
                        + _exc_note(exc))
                    continue
            return self._click_control(
                ctrl, prefer_invoke=True,
                owner_hwnd=self._spotify_hwnd,
                consequential=True, after_proof=True, expect_kind="button")
        return False

    def _find_search_box(self, elements=None, deadline=None,
                         cap=1200):
        if elements is None:
            _window, elements = self._spotify_elements(
                deadline=deadline, cap=cap)
            box = self._find_search_box(elements)
            if box is None and cap < 2600 and getattr(
                    self, "_spotify_last_scan_truncated",
                    False):
                # "No search box" in a truncated scan is not
                # evidence of absence (overlay15 smoke: both
                # search-box strategies failed this way while
                # the overlay sat open): widen once.
                _window, elements = self._spotify_elements(
                    deadline=deadline, cap=2600)
                return self._find_search_box(elements)
            return box
        for ctrl in elements:
            name = self._element_name(ctrl).lower()
            role = self._element_role(ctrl).lower()
            if role in ("edit", "textbox", "searchbox",
                        "combobox") and (
                    "search" in name
                    or "what do you want" in name
                    or not name):
                return ctrl
            if "what do you want to play" in name:
                return ctrl
        # Quick-search overlay box: its accessible name can be
        # the typed query itself (or a placeholder this app
        # does not spell "search"), so while the overlay is
        # the known surface the first edit/combo is its box.
        if getattr(self, "_spotify_quick_search_open", False):
            for ctrl in elements:
                if self._element_role(ctrl).lower() in (
                        "edit", "textbox", "searchbox",
                        "combobox"):
                    return ctrl
        return None

    @staticmethod
    def _search_box_value(box) -> str:
        """Current text of a search edit/combo, best effort
        across UIA value patterns and fakes; "" if unreadable."""
        if box is None:
            return ""
        for attr in ("iface_value", "iface_legacy"):
            iface = _safe_iface(box, attr)
            if iface is not None:
                try:
                    value = iface.CurrentValue
                    if value:
                        return str(value)
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    log.debug("_search_box_value failed: %s",
                              _exc_note(exc))
        try:
            value = getattr(box, "value", "")
            if callable(value):
                value = value()
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            log.debug("_search_box_value failed: %s",
                      _exc_note(exc))
            value = ""
        return str(value or "")

    def _repair_search_query(self, query: str,
                             deadline=None) -> bool:
        """Fix a search box whose value is the query with its
        spaces turned into literal '+'/'%20' text (the client
        doing that to a percent-encoded search URI).  Retypes
        the query with real spaces and submits.  Returns True
        when a repair was typed.  A value that is some other
        text is left alone -- only the encoding-mangled form
        of this exact query is repaired."""
        from urllib.parse import unquote_plus
        try:
            _window, elements = self._spotify_elements(
                deadline=deadline)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_surface_error",
                          "_repair_search_query", exc)
            return False
        if self._dismiss_spotify_promo(
                deadline, elements=elements):
            _window, elements = self._spotify_elements(
                deadline=deadline)
        box = self._find_search_box(elements)
        value = self._search_box_value(box).strip()
        if not box or not value or value == query:
            return False
        if unquote_plus(value) != query and \
                value.replace("+", " ") != query:
            return False
        if self._spotify_foreground_state == "background":
            return False  # retyping would go to another app
        if not self._click_control(
                box, owner_hwnd=self._spotify_hwnd):
            return False
        self.press_key("ctrl+a")
        self.type_text(None, query)
        self.press_key("Enter")
        return True

    def _wait_for_spotify_search_box(self, timeout_polls: int = 6,
                                     deadline=None):
        """Poll for a search edit to appear (Ctrl+K opening);
        returns it or None after a bounded wait. Event-driven
        replacement for fixed sleeps: returns as soon as the box
        exists, which is usually the first poll."""
        for attempt in range(max(1, timeout_polls)):
            if deadline is not None and attempt and \
                    self._spotify_time_left(deadline) <= 0.2:
                return None
            try:
                box = self._find_search_box(
                    deadline=deadline,
                    cap=2600 if attempt >= 1 and getattr(
                        self, "_spotify_scan_truncated", False)
                    else 1200)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_wait_for_spotify_search_box", exc)
                box = None
            if box is not None:
                return box
            if attempt + 1 < timeout_polls:
                self._sleep(0.15)
        return None

    # -- Spotify navigation strategies -------------------------------
    # Each lands on a results surface once; candidate clicking
    # and retrying happens in _spotify_search_play_inner from
    # that same surface.  Promo dismissal comes first in each:
    # typing/clicking through an upsell modal goes nowhere.
    # Typed strategies additionally require the window to be
    # foreground (or unverifiable): typing into a window
    # another app covers sends the query to that other app,
    # and the candidate scan then reads stale results while
    # the queue stays paused -- a failure that looks like the
    # track refusing to start.
    def _require_spotify_foreground_for_typing(self, deadline):
        self._focus_spotify_window()
        if self._spotify_foreground_state == "background":
            raise SurfaceUnavailable(
                "Spotify window is behind another window and "
                "could not be brought to the foreground; not "
                "typing the search into the foreground app")

    def _typed_query_state(self, box, text: str) -> str:
        """match / wrong / empty: what the search box itself
        proves about the typed text.  Empty is not proof the
        text landed (a detail page's placeholder box reads
        empty after keystrokes went elsewhere) and not proof
        it did not (some trees never expose the value) --
        callers combine it with results-surface evidence and
        alternate navigation instead of guessing."""
        if box is None:
            return "empty"
        want = " ".join(self._norm_words(text))
        value = self._search_box_value(box).strip()
        if not value:
            return "empty"
        got = " ".join(self._norm_words(
            value.replace("+", " ")))
        return "match" if got == want or want in got \
            else "wrong"

    def _verify_typed_query(self, box, text: str,
                            deadline=None) -> str:
        """Read the search box back after typing.  A readable
        value that is not the typed text proves the keystrokes
        landed elsewhere (or a modal ate them): fail this
        strategy fast instead of scanning stale results.  An
        unreadable/empty value proves nothing either way and
        candidate verification decides; the state is recorded
        so recovery can choose alternate navigation when the
        results surface also shows nothing landed."""
        if box is None:
            self._last_search_typed_state = "empty"
            return "empty"
        want = " ".join(self._norm_words(text))
        last_value = ""
        for attempt in range(5):
            value = self._search_box_value(box).strip()
            if value:
                last_value = value
                got = " ".join(self._norm_words(
                    value.replace("+", " ")))
                if got == want or want in got:
                    self._last_search_typed_state = "match"
                    return "match"
            if attempt < 4:
                self._sleep(0.12)
        if last_value:
            self._last_search_typed_state = "wrong"
            raise SurfaceUnavailable(
                "search text did not land in the Spotify "
                f"search box (box shows {last_value!r})")
        self._last_search_typed_state = "empty"
        return "empty"

    def _focus_and_type_search(self, box, text: str,
                               deadline=None) -> str:
        """Focus the search box, replace its contents, type,
        and read the value back; one bounded refocus retry
        when the read-back proves the typing landed wrong.
        An empty read-back is not retyped blind (trees that
        never expose the value would just take the query
        twice): it is returned for the caller to judge
        against the results surface / alternate navigation.
        Foreground must already be verified by the caller:
        keys never go to a known-background window."""
        state = "empty"
        click_refused = []
        for attempt in range(2):
            if box is not None:
                if attempt == 0:
                    click_refused.append(
                        self._click_control(
                            box,
                            owner_hwnd=self._spotify_hwnd)
                        is False)
                try:
                    set_focus = getattr(
                        box, "set_focus", None)
                    if callable(set_focus):
                        set_focus()
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    _record_error(
                        self, "last_media_surface_error",
                        "_focus_and_type_search", exc)
                if attempt:
                    # Second route into the box: coordinate
                    # click after set_focus, in case the
                    # first click landed on a covering
                    # detail-page element.
                    click_refused.append(
                        self._click_control(
                            box,
                            owner_hwnd=self._spotify_hwnd)
                        is False)
            if self._ensure_spotify_foreground(
                    deadline=deadline, force=True) \
                    == "background":
                raise SurfaceUnavailable(
                    "Spotify window went behind another "
                    "window before the search could be typed")
            self.press_key("ctrl+a")
            self.type_text(None, text)
            try:
                state = self._verify_typed_query(
                    box, text, deadline) or "empty"
            except SurfaceUnavailable:
                if attempt:
                    raise
                state = "wrong"
            if state in ("match", "empty"):
                return state
            # Wrong value proven: refocus and retype once.
        if box is not None and click_refused and \
                all(click_refused):
            raise SurfaceUnavailable(
                "Spotify search box would not take focus")
        return state

    @classmethod
    def _non_track_detail_shape(cls, elements, query="",
                                current=None) -> str:
        """Why this surface is a non-track detail page
        (episode/podcast/show), or "".

        Activation that merely opens a detail page leaves
        exactly this shape: a kind label ("Podcast
        Episode"), the combined "<title> by <artist>"
        heading, the show name, and a search box back at
        its empty placeholder.  Judging it generally --
        kind labels and combined-title headings, never a
        named show -- is how recovery knows to re-enter
        search instead of activating rows on the detail
        page or pressing its Play (which would resume the
        episode)."""
        names = []
        for ctrl in elements or []:
            name = " ".join(str(
                cls._element_name(ctrl) or "").split())
            if name:
                names.append(
                    (name, cls._element_role(ctrl).lower()))
        for name, _role in names:
            words = " ".join(cls._norm_words(name))
            if words in ("podcast episode", "episode",
                         "podcast", "podcast show") or \
                    words.startswith("podcast episode "):
                return f"detail page kind label {name!r}"
        if query:
            want = " ".join(cls._norm_words(query))
            for name, role in names:
                if role in ("heading", "header") and \
                        " ".join(cls._norm_words(name)) == want:
                    return (
                        "combined-title detail heading "
                        f"{name!r}")
        if current is not None and \
                cls._media_non_track_reason(current, query):
            title = " ".join(cls._norm_words(
                getattr(current, "title", "") or ""))
            album = " ".join(cls._norm_words(
                getattr(current, "album", "") or ""))
            for name, _role in names:
                words = " ".join(cls._norm_words(name))
                if title and words == title or \
                        album and words == album:
                    return (
                        "non-track item page for "
                        f"{current.title!r}")
        return ""

    def _navigate_search_alternates(
            self, text, deadline, notes, methods,
            success=None):
        """Enter search for ``text`` by alternate routes
        until one demonstrably lands; method name or "".

        A route lands only on evidence: the typed query
        read back from the box, or the caller's success
        shape on the results surface (exact rows, artist
        card, different-track rows).  "Search text did not
        land", an empty placeholder box with no results,
        and a stuck overlay each move to the next route
        (page search box -> quick-search overlay -> search
        URI, in the caller's order) instead of consuming
        the one anchor/query the escape had.  Bounded by
        the method list and the deadline."""
        navigators = {
            "search_box": self._spotify_navigate_search_box,
            "ctrl_k": self._spotify_navigate_ctrl_k,
            "search_uri": self._spotify_navigate_search_uri,
        }
        for method in methods:
            self._check_cancelled()
            if deadline is not None and \
                    self._clock() > deadline:
                notes.append(
                    f"re-search {method}: deadline")
                break
            self._last_search_typed_state = ""
            try:
                navigators[method](text, deadline=deadline)
            except TaskCancelled:
                raise
            except Exception as exc:
                notes.append(
                    f"re-search {method} did not land: "
                    f"{_exc_note(exc)}")
                continue
            self._sleep(0.4)
            landed = getattr(
                self, "_last_search_typed_state", "") \
                == "match"
            elements = []
            try:
                _window, elements = self._spotify_elements(
                    deadline=deadline, cap=2600)
            except TaskCancelled:
                raise
            except Exception as exc:
                _record_error(
                    self, "last_media_surface_error",
                    "_navigate_search_alternates", exc)
            if not landed and elements:
                box = self._find_search_box(elements)
                landed = self._typed_query_state(
                    box, text) == "match"
            if not landed and success is not None:
                try:
                    landed = bool(success(elements))
                except TaskCancelled:
                    raise
                except Exception as exc:
                    _record_error(
                        self, "last_media_surface_error",
                        "_navigate_search_alternates", exc)
            if landed:
                notes.append(
                    f"re-search landed via {method}")
                return method
            notes.append(
                f"re-search {method}: typed state "
                f"{getattr(self, '_last_search_typed_state', '') or 'unknown'}"
                " and no results shape; trying alternate")
            if method == "ctrl_k":
                # Do not leave a query-less overlay covering
                # the next route's surface.
                self._ensure_quick_search_closed()
        return ""

    def _overlay_safe_click_point(self, elements):
        """A point inside the media window but outside the
        quick-search overlay, or None.  Geometry from the
        overlay's own search box / result bands; candidates
        hug the window edges (sidebar/bottom band), never the
        transport centre, never a purchase/modal CTA."""
        rect = self._window_rect_tuple()
        if not rect:
            return None
        left, top, width, height = rect
        overlay = None
        for ctrl in elements or []:
            role = self._element_role(ctrl).lower()
            crect = self._element_rect(ctrl)
            if crect is None:
                continue
            if role in ("edit", "combobox", "searchbox",
                        "textbox"):
                overlay = crect
                break
        bands = self._overlay_bands(elements) if elements else []
        if bands:
            band_left = min(b["left"] for b in bands)
            band_right = max(b["right"] for b in bands)
            band_top = min(b["top"] for b in bands)
            band_bottom = max(b["bottom"] for b in bands)
            if overlay is None:
                overlay = (band_left, band_top,
                           band_right, band_bottom)
            else:
                overlay = (min(overlay[0], band_left),
                           min(overlay[1], band_top),
                           max(overlay[2], band_right),
                           max(overlay[3], band_bottom))
        candidates = [
            (left + 18, top + 18),
            (left + width - 18, top + 18),
            (left + 18, top + height - 18),
            (left + width - 18, top + height - 18),
            (left + 18, top + height // 2),
            (left + width - 18, top + height // 2),
        ]
        for x, y in candidates:
            if overlay is not None and \
                    overlay[0] - 8 <= x <= overlay[2] + 8 and \
                    overlay[1] - 8 <= y <= overlay[3] + 8:
                continue
            return (int(x), int(y))
        return None

    def _close_quick_search_overlay(self, deadline=None) -> bool:
        """Close a leftover quick-search overlay and verify it.

        Bounded recovery that works when the search field is
        focused and when it is not: verify the window is
        foreground first (keys must not land in another app),
        Escape, focus the overlay search box + Escape (Escape
        only dismisses the overlay that owns focus), the
        overlay's own toggle chord, a pointer click outside
        the overlay on the app's own surface, Escape again.
        After each step the overlay state is re-scanned;
        only a verified-absent scan (complete, no hints)
        returns True.  A truncated/unreadable scan is
        unknown, never "closed", and the open flag stays set
        so later scans keep overlay semantics."""
        if not getattr(self, "_spotify_quick_search_open",
                       False):
            return True
        # Cleanup gets a minimum grace budget: a caller
        # passing a nearly-expired routine deadline (the
        # 4s close budget that left the overlay open on the
        # PC, one slow CEF scan eating it whole) must not
        # starve the ladder before it starts.  Bounded
        # either way.
        floor = self._clock() + 6.0
        if deadline is None or deadline < floor:
            deadline = floor
        state_now = self._ensure_spotify_foreground(
            deadline=deadline, force=True)
        if state_now == "background" or \
                self._spotify_foreground_state == "background":
            # One full re-resolve/re-bring: the pinned hwnd
            # may be a stale twin while the real surface is
            # foregroundable.  Keys still never go to a
            # known-background window.
            try:
                self._focus_spotify_window()
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_close_quick_search_overlay", exc)
            state_now = self._ensure_spotify_foreground(
                deadline=deadline, force=True)
            if state_now == "background" or \
                    self._spotify_foreground_state \
                    == "background":
                return False

        scan_widened = [False]

        def scan_state():
            # Hints/query are shallow portal nodes: a narrow
            # scan finds them fast, while repeated cap-2600
            # CEF walks ate the whole close budget before
            # the ladder could act.  Widen once only when a
            # narrow truncated scan proves neither way.
            try:
                _win, elements = self._spotify_elements(
                    deadline=deadline, cap=900)
                state = self._overlay_state(elements)
                if state == "unknown" and \
                        not scan_widened[0]:
                    scan_widened[0] = True
                    _win, elements = self._spotify_elements(
                        deadline=deadline, cap=2600)
                    state = self._overlay_state(elements)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_close_quick_search_overlay.scan_state", exc)
                return "unknown", []
            return state, elements

        def focus_search_box(elements):
            # The overlay query box, not the first edit in
            # the tree (the page search box behind the
            # overlay): widest edit near the top of the
            # window, preferring one carrying query text.
            edits = []
            for ctrl in elements or []:
                if self._element_role(ctrl).lower() not in (
                        "edit", "combobox", "searchbox",
                        "textbox"):
                    continue
                rect = self._element_rect(ctrl)
                name = self._element_name(ctrl) or ""
                width = (rect[2] - rect[0]) if rect else 0
                top = rect[1] if rect else 10 ** 9
                edits.append((bool(name.strip()), width,
                              -top, ctrl))
            if not edits:
                return False
            edits.sort(key=lambda item: item[:3],
                       reverse=True)
            ctrl = edits[0][3]
            try:
                set_focus = getattr(ctrl, "set_focus", None)
                if callable(set_focus):
                    set_focus()
                    return True
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_close_quick_search_overlay.focus_search_box", exc)
            return bool(self._click_control(
                ctrl, owner_hwnd=self._spotify_hwnd))

        state, elements = scan_state()
        if state == "absent":
            self._spotify_quick_search_open = False
            return True
        # Two ladder passes: one ignored Escape / slow scan
        # must not end recovery.  Toggle and click-outside
        # only run while the overlay is proven present --
        # toggling an already-closed overlay reopens it,
        # which is how a close attempt can leave the very
        # surface it was settling still open.
        actions = ("escape", "focus_escape", "close_button",
                   "toggle", "click_outside", "escape",
                   "focus_escape", "toggle", "click_outside",
                   "escape")
        escapes_tried = 0
        for action in actions:
            if action in ("toggle", "click_outside",
                          "close_button") \
                    and state != "present" and not (
                        state == "unknown"
                        and escapes_tried >= 2):
                # Unknown + flag-open + Escape/focus-Escape
                # already failed to verify closed: the
                # overlay this routine opened is still the
                # best explanation, and refusing every
                # remaining rung left it open on PC.  The
                # rescan after each rung still decides, and
                # a toggle that reopened it is closed by
                # the ladder's later Escape.
                continue
            self._check_cancelled()
            if deadline is not None and \
                    self._spotify_time_left(deadline) <= 0.15:
                break
            self._ensure_spotify_foreground(
                deadline=deadline, force=True)
            if self._spotify_foreground_state == "background":
                return False
            try:
                if action == "escape":
                    self.press_key("Escape")
                elif action == "focus_escape":
                    if not focus_search_box(elements):
                        continue
                    self._sleep(0.1)
                    self.press_key("Escape")
                elif action == "close_button":
                    button = None
                    for ctrl in elements or []:
                        if self._element_role(
                                ctrl).lower() not in (
                                "button", "hyperlink",
                                "link", "custom", ""):
                            continue
                        name = " ".join(self._norm_words(
                            self._element_name(ctrl)))
                        if name in ("close", "dismiss",
                                    "close search",
                                    "clear search"):
                            button = ctrl
                            break
                    if button is None:
                        continue
                    if not self._click_control(
                            button, prefer_invoke=True,
                            owner_hwnd=self._spotify_hwnd):
                        continue
                elif action == "toggle":
                    # The chord that opens quick search toggles
                    # it closed in this class of overlay.
                    self.press_key("ctrl+k")
                elif action == "click_outside":
                    point = self._overlay_safe_click_point(
                        elements)
                    if point is None:
                        continue
                    with self._pointer_guard() as guard:
                        if hasattr(guard, "expect"):
                            guard.expect(point)
                        self._pointer_click_at(*point)
                        if hasattr(guard, "note_landing"):
                            self._note_pointer_landing(guard.note_landing() or point)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_media_surface_error",
                              "_close_quick_search_overlay", exc)
                continue
            if action in ("escape", "focus_escape"):
                escapes_tried += 1
            self._sleep(0.4)
            state, elements = scan_state()
            if state == "absent":
                self._spotify_quick_search_open = False
                return True
        return False


    def _quick_search_already_open(self, deadline=None) -> bool:
        """True when the quick-search overlay is already the
        surface: our flag, or its advertised hints in a
        bounded scan.  The toggle chord must never be sent
        then -- it closes the very overlay the caller means
        to reuse, and the query lands on the page behind it
        (overlay74 T02/T03 leftover overlay)."""
        if getattr(self, "_spotify_quick_search_open", False):
            return True
        if not (getattr(self, "_spotify_overlay_stuck", False)
                or getattr(self, "_last_overlay_detected",
                           False)):
            # No leftover suspected: a scan here is pure
            # budget burn on slow CEF trees (overlay14 slow-
            # scan holdout).  Cleanup paths set stuck/detected
            # whenever a leftover is actually suspected.
            return False
        try:
            _win, elements = self._spotify_elements(
                deadline=deadline, cap=900)
        except Exception as exc:
            # Leftover suspected but scan failed: sending
            # the toggle could close the overlay the caller
            # means to reuse.  Assume open (no toggle);
            # typed-query verification still gates success.
            self.last_overlay_error = (
                "quick-search open check failed: "
                + _exc_note(exc))
            self._spotify_quick_search_open = True
            return True
        if self._overlay_hints_present(elements):
            self._spotify_quick_search_open = True
            return True
        return False

    def _spotify_navigate_search_box(self, query: str,
                                     deadline=None,
                                     text: str = "") -> None:
        self._require_spotify_foreground_for_typing(deadline)
        if not self._close_quick_search_overlay(deadline):
            # Overlay would not close: the page search box
            # behind it is not reachable, and typing/clicking
            # as if it were starts background content under
            # the overlay.  Reuse the overlay surface itself
            # (verified-highlight activation) instead.
            self._spotify_navigate_ctrl_k(
                text or query, deadline=deadline)
            return
        self._dismiss_spotify_promo(deadline)
        box = self._find_search_box(deadline=deadline)
        if box is None:
            raise SurfaceUnavailable(
                "no Spotify search box in the accessibility tree")
        # Focus verified by typed read-back, with one
        # refocus/retype when the first typing did not land
        # (detail-page placeholder box, focus elsewhere).
        # Typed text keeps real spaces; no URI encoding can
        # turn them into literal '+' in the search box.
        self._focus_and_type_search(
            box, text or query, deadline)
        self.press_key("Enter")

    def _spotify_navigate_search_flat(self, query: str,
                                      deadline=None) -> None:
        """Same search box, flat "<title> <artist>" form: a
        different relevance ranking from the "by" form when
        that surface shows the track but starting it does
        nothing, or buries it under same-title results."""
        readings = self._parse_track_request(query)
        title, artist = readings[0] if readings else (query, "")
        flat = f"{title} {artist}".strip()
        if flat.lower() == query.lower():
            raise SurfaceUnavailable(
                "flat search form is the same as the query")
        self._spotify_navigate_search_box(
            query, deadline=deadline, text=flat)

    def _spotify_navigate_ctrl_k(self, query: str,
                                 deadline=None) -> None:
        self._require_spotify_foreground_for_typing(deadline)
        # From here the surface is the quick-search overlay:
        # Enter opens, Shift+Enter plays (see
        # _quick_search_activation).  A leftover overlay from
        # an earlier strategy is reused, not stacked.
        already_open = self._quick_search_already_open(
            deadline)
        self._spotify_quick_search_open = True
        self._dismiss_spotify_promo(deadline)
        if not already_open:
            self.press_key("ctrl+k")
        # Wait for the quick-search box to exist instead of a
        # fixed sleep; typing into a not-yet-open box is lost.
        box = self._wait_for_spotify_search_box(
            timeout_polls=6, deadline=deadline)
        # Focus the overlay box and replace any leftover
        # query before typing, read back, refocus/retype
        # once when it did not land: typing at a detail
        # page behind a not-yet-focused overlay is how the
        # query silently never arrives.
        self._focus_and_type_search(box, query, deadline)
        self._sleep(0.25)

    def _spotify_navigate_search_uri(self, query: str,
                                     deadline=None) -> None:
        # A leftover quick-search overlay stays on top of the
        # URI results page and keeps its own key semantics:
        # close it first when the window is foreground.  If
        # it will not close, the URI page behind it must not
        # be driven blind -- reuse the overlay surface.
        if not self._close_quick_search_overlay(deadline):
            self._spotify_navigate_ctrl_k(
                query, deadline=deadline)
            return
        from urllib.parse import quote
        # Percent-encoding is the correct URI form; if this
        # client then displays/searches it as literal
        # "Title+by+Artist", _repair_search_query reads the
        # box back and retypes it with spaces.  This is also
        # the strategy that launches the app when no window
        # exists yet, and the one that needs no typing when
        # the window will not come to the foreground.
        self._launch("spotify:search:" + quote(query, safe=""))
        # Poll the cheap OS list for the window to exist
        # instead of fixed settles; focus is still attempted
        # exactly once per phase (its title-search fallback
        # may find an unlisted window), so a poll timeout
        # proceeds to the same focus attempt, never to a
        # success claim.
        self._poll_until(
            lambda: (bool(self._spotify_window_candidates()),
                     None),
            timeout_s=0.3, interval_s=0.15)
        try:
            self._focus_spotify_window()
        except TaskCancelled:
            raise
        except SurfaceUnavailable as exc:
            _record_error(self, "last_media_surface_error",
                          "_spotify_navigate_search_uri", exc)
            # Cold launch: the window may not exist yet.
            self._poll_until(
                lambda: (bool(
                    self._spotify_window_candidates()), None),
                timeout_s=0.7, interval_s=0.175)
            self._focus_spotify_window()
        self._dismiss_spotify_promo(deadline)
        if self._spotify_foreground_state != "background":
            self._repair_search_query(query, deadline=deadline)

    # Backwards-compatible single-route helpers (navigate +
    # click one candidate), kept for older callers.
    def _spotify_via_search_uri(self, query: str,
                                exclude=()) -> str:
        return self._spotify_via(
            self._spotify_navigate_search_uri, query, exclude,
            "search page showed no playable exact track result")

    def _spotify_via_ctrl_k(self, query: str,
                            exclude=()) -> str:
        deadline = self._spotify_deadline()
        self._spotify_navigate_ctrl_k(query, deadline=deadline)
        clicked = self._click_track_row(
            query, wait_polls=4, exclude=exclude,
            deadline=deadline)
        if clicked is not None and clicked[0] in (
                "excluded", "rejected"):
            raise SurfaceUnavailable(
                "quick search showed only wrong-version or "
                "already-tried results")
        if clicked is not None:
            kind, name = clicked
            # Overlay semantics: Enter opens, never plays; the
            # exact candidate was already activated by
            # _click_track_row (Shift+Enter when highlighted).
            return name
        raise SurfaceUnavailable(
            "quick search exposed no exact track result; "
            "not pressing Enter (opens) or Shift+Enter "
            "(plays unverified) blind")

    def _spotify_via_search_box(self, query: str,
                                exclude=()) -> str:
        return self._spotify_via(
            self._spotify_navigate_search_box, query, exclude,
            "search box results showed no playable exact track")

    def _spotify_via(self, navigate, query, exclude, error):
        deadline = self._spotify_deadline()
        navigate(query, deadline=deadline)
        clicked = self._click_track_row(
            query, exclude=exclude, deadline=deadline)
        if clicked is None or clicked[0] in ("excluded",
                                             "rejected"):
            raise SurfaceUnavailable(error)
        kind, name = clicked
        if kind == "row" and not getattr(
                self, "_spotify_quick_search_open", False):
            self.press_key("Enter")
        return name

    # Backwards-compatible name for the old single-route helper.
    def _spotify_gui_search(self, query: str) -> None:
        try:
            self._spotify_via_search_box(query)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_media_surface_error",
                          "_spotify_gui_search", exc)
            self._spotify_via_ctrl_k(query)


    # -- pointer / keyboard ---------------------------------------------
    def click(self, element: Element) -> None:
        from friday.human.vision_loop import (
            Candidate, Expectation, is_consequential_label)
        self._vision_begin()
        _source = (element.attrs or {}).get("source", "uia")
        _consequential = is_consequential_label(
            element.label, element.role) or \
            _source in ("ocr", "vision")
        # After-state proof for a soft-uncertainty click can
        # only be the visual/OCR after-check below, so it is
        # declared only when a reader actually exists to run
        # it.  With no reader, soft uncertainty refuses
        # before the click instead of clicking blind and
        # inventing proof afterwards.
        _loop = getattr(self, "_vision_loop", None)
        _after_proof = bool(_loop is not None and (
            _loop.vision_available or _loop.ocr_available))
        _expect = Expectation(
            action="click", label=element.label,
            kind="button" if (element.role or "").lower()
            in ("button", "splitbutton", "hyperlink") else "",
            consequential=_consequential,
            window_rect=self._window_rect_tuple(),
            target_bounds=tuple(element.bounds)
            if element.bounds else None,
            after=f"the {element.label} action completed with "
                  "no error dialog",
            after_proof=_after_proof)
        _before = None
        if _consequential:
            _before = self._vision_gate_before(
                _expect,
                [Candidate(
                    label=element.label, role=element.role,
                    bounds=tuple(element.bounds)
                    if element.bounds else None,
                    enabled=bool(element.enabled),
                    source=_source)],
                foreground=None, occluded=None)
            if _before is not None and not _before.ok:
                raise SurfaceUnavailable(
                    "vision closed loop refused the click: "
                    + _before.reason)
        # OCR/vision-grounded element: no UIA twin to re-resolve,
        # click its observed bounds centre via the real pointer
        # (foreground lane owns this; pointer restored after).
        if (element.attrs or {}).get("source") in ("ocr", "vision") \
                and element.bounds:
            bx, by, bw, bh = element.bounds
            cx, cy = bx + bw / 2, by + bh / 2
            # No focus restore: the click may intentionally
            # focus that window for following typing.
            with self._pointer_guard() as guard:
                if hasattr(guard, "expect"):
                    guard.expect((cx, cy))
                if self._pointer_clicker is not None:
                    self._pointer_clicker(cx, cy)
                else:
                    from friday.motor.executor import \
                        Win32PointerBackend
                    backend = Win32PointerBackend()
                    backend.move(cx, cy)
                    backend.click()
                if hasattr(guard, "note_landing"):
                    self._note_pointer_landing(guard.note_landing() or (cx, cy))
            self._vision_after_click(_expect, _before)
            return
        # Exact title + uniqueness: never first-duplicate guessing.
        matches = [c for c in self._win().descendants()
                   if (c.element_info.name or "") == element.label]
        # Role/bounds disambiguate same-name group+button pairs
        # (Paint Tools/Colours collapsed flyouts).
        if len(matches) > 1 and element.role:
            by_role = [c for c in matches
                       if (c.element_info.control_type or "")
                       .lower() == element.role.lower()]
            if by_role:
                matches = by_role
        if len(matches) > 1 and element.bounds:
            bx, by, bw, bh = element.bounds
            cx, cy = bx + bw / 2, by + bh / 2
            by_bounds = []
            for c in matches:
                try:
                    r = c.element_info.rectangle
                    if r.left <= cx <= r.right and r.top <= cy <= r.bottom:
                        by_bounds.append(c)
                except Exception as exc:
                    self.last_click_error = (
                        "candidate bounds unreadable: "
                        + _exc_note(exc))
            if by_bounds:
                matches = by_bounds
        if len(matches) != 1:
            raise SurfaceUnavailable(
                f"ambiguous/stale desktop element "
                f"{element.label!r}: {len(matches)} matches")
        # Pointer-return: a foreground click must not strand the
        # user's cursor. Focus is left where the click put it:
        # it may be the intentional target of following typing.
        from friday.human.pointer_layout import (
            win32_pointer_get, win32_pointer_set)
        _get, _set = win32_pointer_get, win32_pointer_set
        with self._pointer_guard() as guard:
            if element.bounds and hasattr(guard, "expect"):
                bx, by, bw, bh = element.bounds
                guard.expect((bx + bw / 2, by + bh / 2))
            # Foreground sync: the real pointer travels the same
            # eased path the virtual cursor draws, then clicks,
            # then PointerReturn restores the user's position.
            if element.bounds:
                from friday.human.pointer_layout import animate_pointer
                bx, by, bw, bh = element.bounds
                if _get() is not None:
                    try:
                        animate_pointer(
                            _get, _set,
                            (int(bx + bw / 2), int(by + bh / 2)),
                            fast=True)
                    except Exception as exc:
                        # Animation failed; UIA/click_input
                        # below still lands the action, named.
                        self.last_pointer_error = (
                            "pointer animation failed: "
                            + _exc_note(exc))
            # UIA pattern first: invoke/select lands even when
            # the overlay or another window would intercept a
            # synthetic pointer click (Paint flyouts in panel
            # process). Pointer animation above keeps visual
            # sync; click_input is the fallback.
            # Same pattern ladder + dispositions as every
            # other activation: known-absent patterns never
            # called, failures named, uncertain dispatch not
            # repeated with a coordinate click on top.
            acted = self._dispatch_activation(
                matches[0],
                ("invoke", "select", "toggle", "click_input"),
                guard=guard)
            if not acted:
                delivery = getattr(self, "last_delivery", {})
                raise SurfaceUnavailable(
                    "desktop element activation "
                    f"{delivery.get('disposition', 'failed')}: "
                    f"{getattr(self, 'last_click_error', '') or delivery.get('note', '')} "
                    f"rungs={delivery.get('rungs', [])}")
            if hasattr(guard, "note_landing"):
                self._note_pointer_landing(guard.note_landing())
        self._vision_after_click(_expect, _before)

    def _vision_after_click(self, expect, before) -> None:
        """After-state visual check for a consequential generic
        click.  A soft-uncertainty proceed was allowed only
        against this proof, so for it an unverified end state
        raises -- never a fabricated structured_ok.  For a
        conclusive/pixel-proven before-check, only consulted
        when the before-check needed pixels or a reader is
        available; otherwise the executor's structured
        re-observation is the end-state proof and no false
        mismatch is invented.  A visual mismatch raises: the
        click happened, but done must never be claimed on a
        contradicted end state."""
        if before is None or not expect.consequential:
            return
        loop = getattr(self, "_vision_loop", None)
        if getattr(before, "soft_proceed", False):
            decision = self._vision_gate_after(
                expect, structured_ok=None,
                structured_reason="soft-uncertainty click "
                "requires after-state proof")
            if decision is None or not decision.ok:
                raise SurfaceUnavailable(
                    "vision closed loop: soft-uncertainty "
                    f"click on {expect.label!r} has no "
                    "after-state proof: " + (
                        decision.reason if decision is not None
                        else "no vision loop"))
            return
        consulted = bool(before.vision_calls or before.ocr_calls
                         or before.captures)
        if not consulted and not (
                loop is not None and loop.vision_available):
            self._vision_gate_after(
                expect, structured_ok=True,
                structured_reason="structured click landed; "
                "executor re-observation verifies end state")
            return
        decision = self._vision_gate_after(
            expect, structured_ok=None,
            structured_reason="generic click end state needs "
            "visual confirmation")
        if decision is not None and \
                decision.verdict == "mismatch":
            raise SurfaceUnavailable(
                "vision closed loop: end state after clicking "
                f"{expect.label!r} does not match expectation: "
                + decision.reason)

    def type_text(self, element: Optional[Element], text: str,
                  *, allow_submit_keys: bool = False) -> None:
        _refuse_submit_keys(text, allow_submit_keys,
                            "the focused desktop app")
        if element is not None:
            self.click(element)
        # Segment confirmed submit keys as named keys; raw control
        # characters never reach type_keys.
        import re as _re
        def _send(keys, **kw):
            try:
                self._win().type_keys(keys, **kw)
                return
            except Exception as first:
                first_note = _exc_note(first)
            try:
                # Modal dialog (Paint Save As) disables the
                # pinned owner window; type to foreground.
                from pywinauto import keyboard
                keyboard.send_keys(keys, **kw)
                return
            except Exception as second:
                second_note = _exc_note(second)
            # Both UIA/pywinauto typing routes raised
            # (possibly empty-message): SendInput unicode
            # to the foreground window is the independent
            # route.  Named keys map to their VK codes.
            named = {"{ENTER}": "enter", "{TAB}": "tab"}
            try:
                if keys in named:
                    self._send_vk(
                        [self._VK[named[keys]]])
                else:
                    plain = _re.sub(
                        r"\{(.)\}", r"\1", keys)
                    self._send_unicode(plain)
            except Exception as third:
                raise SurfaceUnavailable(
                    "typing failed on every route: "
                    f"{first_note}; "
                    f"{second_note}; "
                    f"{_exc_note(third)}") from third
        for chunk in _re.split(r"(\r\n|\n|\r|\t)", text):
            if chunk in ("\n", "\r", "\r\n"):
                _send("{ENTER}")
            elif chunk == "\t":
                _send("{TAB}")
            elif chunk:
                escaped = "".join(
                    "{" + ch + "}" if ch in "{}^%~+()[]" else ch
                    for ch in chunk)
                _send(escaped, with_spaces=True)

    # Virtual-key codes for the allowlisted keys/chords plans may
    # press. SendInput to the foreground window: no UIA window
    # lookup, so media/save/search chords work even when the
    # accessibility tree is slow or the dialog just opened.
    _VK = {
        "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
        "space": 0x20, "backspace": 0x08, "delete": 0x2E,
        "home": 0x24, "end": 0x23, "pageup": 0x21,
        "pagedown": 0x22, "up": 0x26, "down": 0x28,
        "left": 0x25, "right": 0x27,
        "media_play_pause": 0xB3, "media_next": 0xB0,
        "media_previous": 0xB1, "media_stop": 0xB2,
        "volume_up": 0xAF, "volume_down": 0xAE,
        "volume_mute": 0xAD,
        **{f"f{i}": 0x6F + i for i in range(1, 13)},
    }
    _MODIFIERS = {"ctrl": 0x11, "control": 0x11, "alt": 0x12,
                  "shift": 0x10, "win": 0x5B, "meta": 0x5B}
    # Chords a plan may press. Deliberately not "any chord":
    # win+r + typed command would be a terminal in disguise.
    _CHORDS = {
        ("ctrl", "a"), ("ctrl", "c"), ("ctrl", "v"), ("ctrl", "x"),
        ("ctrl", "z"), ("ctrl", "y"), ("ctrl", "s"), ("ctrl", "n"),
        ("ctrl", "t"), ("ctrl", "w"), ("ctrl", "l"), ("ctrl", "k"),
        ("ctrl", "f"), ("ctrl", "o"), ("ctrl", "p"),
        # CapCut editing chords (split/import/export/ripple
        # delete); still a closed list, not "any chord".
        ("ctrl", "b"), ("ctrl", "i"), ("ctrl", "e"),
        ("ctrl", "shift", "d"),
        ("ctrl", "tab"), ("ctrl", "shift", "tab"),
        ("ctrl", "shift", "t"), ("ctrl", "shift", "n"),
        ("alt", "f4"), ("alt", "tab"), ("shift", "tab"),
        # Quick-search overlay play shortcut (advertised in
        # the overlay itself: Shift+Enter plays the
        # highlighted result, Enter merely opens it).
        ("shift", "enter"),
        ("win", "l"), ("win", "d"), ("win", "e"),
        ("win", "down"), ("win", "up"),
    }

    def _send_vk(self, codes) -> None:
        import ctypes
        user32 = ctypes.windll.user32
        for code in codes:
            user32.keybd_event(code, 0, 0, 0)
        for code in reversed(codes):
            user32.keybd_event(code, 0, 0x0002, 0)  # KEYUP

    def _send_unicode(self, text: str) -> None:
        """Type text via SendInput KEYEVENTF_UNICODE: no UIA
        window, no pywinauto, layout-independent."""
        import ctypes
        from ctypes import wintypes

        class _KeyBd(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD),
                        ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD),
                        ("dwExtraInfo",
                         ctypes.POINTER(ctypes.c_ulong))]

        class _Input(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("ki", _KeyBd),
                            ("pad", ctypes.c_byte * 32)]
            _fields_ = [("type", wintypes.DWORD),
                        ("u", _U)]

        user32 = ctypes.windll.user32
        for ch in str(text):
            for flags in (0x0004, 0x0004 | 0x0002):
                inp = _Input()
                inp.type = 1  # INPUT_KEYBOARD
                inp.u.ki.wVk = 0
                inp.u.ki.wScan = ord(ch)
                inp.u.ki.dwFlags = flags
                if not user32.SendInput(
                        1, ctypes.byref(inp),
                        ctypes.sizeof(inp)):
                    raise OSError(
                        "SendInput unicode failed for "
                        f"{ch!r}")

    def press_key(self, key: str) -> str:
        parts = tuple(part.strip().lower()
                      for part in str(key).split("+") if part.strip())
        if not parts:
            raise SurfaceUnavailable("empty key")
        if len(parts) > 1 and parts not in self._CHORDS:
            raise SurfaceUnavailable(
                f"key chord {key!r} not on the desktop allowlist")
        codes = []
        for part in parts:
            if part in self._MODIFIERS:
                codes.append(self._MODIFIERS[part])
            elif part in self._VK:
                codes.append(self._VK[part])
            elif len(part) == 1 and part.isalnum():
                codes.append(ord(part.upper()))
            else:
                raise SurfaceUnavailable(
                    f"key {key!r} not on the desktop allowlist")
        if len(parts) == 1 and parts[0] in self._MODIFIERS:
            raise SurfaceUnavailable(
                f"key {key!r} not on the desktop allowlist")
        if getattr(self, "_desktop_factory", None) is not None:
            # Injected window (tests / simulated PC): drive it
            # through pywinauto key syntax instead of SendInput,
            # which needs a real Windows desktop. The allowlist
            # above has already judged the chord.
            if len(parts) == 1 and parts[0] in (
                    "media_play_pause", "media_next",
                    "media_previous", "media_stop", "volume_up",
                    "volume_down", "volume_mute"):
                self._win().type_keys(
                    "{%s}" % parts[0].upper())
            else:
                modifiers, main = parse_key_combo(key)
                self._win().type_keys(
                    _pywinauto_keys(modifiers, main))
        else:
            try:
                self._send_vk(codes)
            except Exception as first:
                # Independent route: pywinauto send_keys.
                # A bare/empty-message failure on one
                # keyboard layer must not kill every chord.
                try:
                    from pywinauto import keyboard
                    modifiers, main = parse_key_combo(key)
                    keyboard.send_keys(
                        _pywinauto_keys(modifiers, main))
                except Exception as second:
                    raise SurfaceUnavailable(
                        f"key {key!r} failed on every "
                        f"route: {_exc_note(first)}; "
                        f"{_exc_note(second)}") from second
        return f"key {key} sent to the focused window"

    # -- OS volume / brightness (read-back evidence) -----------
    def set_volume(self, target: str) -> str:
        """Planner-vocabulary volume: level fraction or
        mute/unmute/up/down, verified by endpoint read-back.
        Routes through the same audio backend as
        volume_control so injected fakes and the real WASAPI
        backend behave identically."""
        text = str(target).strip().lower()
        backend = self._audio_backend()
        volume_control = getattr(backend, "volume_control", None)
        if volume_control is not None:
            if text in ("mute", "unmute"):
                return volume_control(text, "")
            if text in ("up", "down"):
                return volume_control(text, "10")
            level = self._finite_number(text)
            if level is None:
                raise SurfaceUnavailable(
                    f"volume level {text!r} not a finite number")
            return volume_control(
                "set", str(round(level * 100)))
        from friday.windows.audio import AudioAdapter
        adapter = AudioAdapter()
        if text in ("mute", "unmute", "up", "down"):
            # Endpoint mute/step via media keys, then read back the
            # level so the evidence is still a measured value.
            self.press_key({"mute": "volume_mute",
                            "unmute": "volume_mute",
                            "up": "volume_up",
                            "down": "volume_down"}[text])
            try:
                backend = adapter._real()
                level = float(backend._ep()
                              .GetMasterVolumeLevelScalar())
                return (f"volume {text}; endpoint volume "
                        f"read-back: {level:.2f}")
            except Exception as exc:
                return (f"volume key sent: {text} "
                        "(read-back failed: "
                        + _exc_note(exc)
                        + "; level unverified)")
        level = self._finite_number(text)
        if level is None:
            raise SurfaceUnavailable(
                f"volume level {text!r} not a finite number")
        return adapter.set_volume(level)

    def set_brightness(self, target: str) -> str:
        """WMI monitor brightness with read-back; honest failure
        on panels that do not expose it (external monitors)."""
        fraction = self._finite_number(target)
        if fraction is None:
            raise SurfaceUnavailable(
                f"brightness level {target!r} "
                "not a finite number")
        level = max(0, min(100, round(fraction * 100)))
        try:
            import win32com.client
            wmi = win32com.client.GetObject(
                r"winmgmts:\\.\root\wmi")
            methods = wmi.ExecQuery(
                "SELECT * FROM WmiMonitorBrightnessMethods")
            done = False
            for method in methods:
                method.WmiSetBrightness(1, level)
                done = True
            if not done:
                raise SurfaceUnavailable(
                    "no WMI brightness method on this display")
            current = None
            for row in wmi.ExecQuery(
                    "SELECT * FROM WmiMonitorBrightness"):
                current = int(row.CurrentBrightness)
            if current is None:
                return f"brightness set to {level} (no read-back)"
            return f"brightness read-back: {current / 100:.2f}"
        except SurfaceUnavailable:
            raise
        except Exception as exc:
            raise SurfaceUnavailable(
                f"brightness control unavailable: {_exc_note(exc)}") from exc

    # -- motor layer / Paint -------------------------------------------
    def _paint_elements(self):
        """Observed controls of the foreground (Paint) window as
        motor PaintElements: name, role, physical bounds."""
        from friday.motor.paint import PaintElement
        from friday.overlay.geometry import Rect
        win = self._win()
        elements = []
        try:
            descendants = list(win.descendants())[:600]
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_paint_error",
                          "_paint_elements", exc)
            descendants = []
        for ctrl in descendants:
            try:
                info = ctrl.element_info
                rect = info.rectangle
                elements.append(PaintElement(
                    name=info.name or "",
                    role=info.control_type or "",
                    bounds=Rect(rect.left, rect.top,
                                rect.width(), rect.height()),
                    enabled=bool(info.enabled)))
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_paint_error",
                              "_paint_elements", exc)
                continue
        return elements

    def _window_rect(self):
        from friday.overlay.geometry import Rect
        try:
            rect = self._win().rectangle()
            return Rect(rect.left, rect.top, rect.width(),
                        rect.height())
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_focus_error",
                          "_window_rect", exc)
            return None

    def _focus_paint_window(self):
        """Resolve + focus the Paint window by handle/process
        (it may already be open behind another app; the open
        step alone does not guarantee foreground). Foreground
        is correct here: drawing is a foreground task."""
        desktop = self._desktop()
        for info in self._windows():
            process = str(getattr(info, "process", "")
                          or "").lower()
            title = str(getattr(info, "title", "") or "")
            if process not in ("mspaint.exe", "paint.exe") \
                    and "paint" not in title.lower():
                continue
            hwnd = int(getattr(info, "hwnd", 0) or 0)
            if not hwnd:
                continue
            try:
                window = self._materialise(
                    desktop.window(handle=hwnd))
                if window is None:
                    continue
                self._focus_window(window)
                return self._set_window(window, pinned=True)
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_paint_error",
                              "_focus_paint_window", exc)
                continue
        return None

    def paint_discovery(self) -> dict:
        """Discovery dump for the PC step: what Paint actually
        exposes (canvas/tools/colours/names) before drawing."""
        from friday.motor.paint import discover_paint
        self._focus_paint_window()
        return discover_paint(self._paint_elements(),
                              self._window_rect()).summary()

    def _motor_on_event(self, event: dict) -> None:
        cursor = getattr(self, "virtual_cursor", None)
        if cursor is not None and "x" in event:
            try:
                cursor.follow_point(
                    event["x"], event["y"],
                    phase=event.get("phase", "draw"),
                    label=event.get("label", ""),
                    delivery="foreground")
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_paint_error",
                              "_motor_on_event", exc)

    def execute_motor_plan(self, plan, *, abort=None,
                           canvas_rect=None):
        """Run a foreground motor plan on the real pointer,
        returning the pointer to where the user left it.
        Virtual-preview plans are refused here (they belong on
        the overlay, not the user's mouse)."""
        from friday.motor.executor import (
            MotorExecutor, Win32PointerBackend)
        from friday.motor.plan import MotorRefusal
        if plan.delivery != "foreground":
            raise MotorRefusal(
                "desktop surface runs foreground motor plans "
                "only; virtual previews stay on the overlay")
        from friday.overlay.win32_overlay import enumerate_monitors
        monitors = enumerate_monitors()
        backend = Win32PointerBackend(monitors)
        executor = MotorExecutor(
            backend, canvas_rect=canvas_rect, monitors=monitors,
            abort=abort, on_event=self._motor_on_event,
            key=self.press_key,
            type_text=lambda text: self.type_text(None, text))

        # MotorExecutor returns the pointer itself (and respects
        # a user grab mid-plan); no second unconditional guard.
        return executor.execute(plan)

    def paint_draw(self, subject: str, spec_json: str) -> str:
        """Paint routine on the real desktop: discover, select
        tool/colour/size, draw held-button strokes, save PNG,
        verify pixels. Returns evidence or raises with the
        discovery names so a missing control is diagnosable."""
        import json as _json

        from friday.motor.paint import (
            PaintCommand, PaintSurfaceAdapter, run_paint)
        try:
            spec = _json.loads(spec_json or "{}")
        except ValueError as exc:
            _record_error(self, "last_paint_error",
                          "paint_draw", exc)
            # Invalid spec is not an empty/default spec:
            # drawing the default instead would claim the
            # requested drawing was made.
            err = SurfaceUnavailable(
                "invalid paint spec JSON: "
                + _exc_note(exc))
            err.retryable = False
            raise err from exc
        if not isinstance(spec, dict):
            err = SurfaceUnavailable(
                "invalid paint spec: expected a JSON object")
            err.retryable = False
            raise err
        command = PaintCommand.from_dict(spec)
        if subject and not spec.get("subject"):
            command.subject = subject
        self._focus_paint_window()
        # Fit whole canvas in view: norm coordinates map to
        # the visible canvas rect, so a scrolled/zoomed canvas
        # would clip bottom strokes (text/ground) off-image.
        try:
            fits = [e for e in self._paint_elements()
                    if e.name.strip().lower() == "fit to window"
                    and (e.role or "").lower() == "button"
                    and e.bounds]
            if len(fits) == 1:
                e = fits[0]
                self.click(Element(
                    ref="paint", role=e.role, name=e.name,
                    bounds=(e.bounds.x, e.bounds.y,
                            e.bounds.w, e.bounds.h)))
                self._sleep(0.5)
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_paint_error",
                          "paint_draw", exc)
        surface = self

        class _Adapter(PaintSurfaceAdapter):
            simulated = False

            def elements(self):
                # Real Paint (Win11) collapses Tools/Colours into
                # flyouts: Pencil/Text/swatches exist only after
                # expanding the observed group button. Expand
                # generically when discovery is missing them,
                # then merge the fresh observation. No blind
                # coordinates: buttons come from this observation.
                from friday.motor.paint import discover_paint
                els = surface._paint_elements()
                disc = discover_paint(els, surface._window_rect())
                need = []
                if "pencil" not in disc.tools or "text" not in disc.tools:
                    need.append("tools")
                if len(disc.colors) < 4:
                    need.append("colours")
                for group in need:
                    cands = [e for e in els if e.enabled and e.bounds
                             and e.name.strip().lower() in
                             (group, "colors" if group == "colours"
                              else group)
                             and (e.role or "").lower() == "button"]
                    if len(cands) != 1:
                        continue
                    e = cands[0]
                    try:
                        surface.click(Element(
                            ref="paint", role=e.role, name=e.name,
                            bounds=(e.bounds.x, e.bounds.y,
                                    e.bounds.w, e.bounds.h)))
                    except Exception as exc:
                        import logging
                        logging.getLogger("jarvis.paint").warning(
                            "paint flyout expand %s failed: %s: %s",
                            group, type(exc).__name__, exc)
                        continue
                    surface._sleep(0.45)
                    fresh = surface._paint_elements()
                    seen = {(x.name, x.role,
                             (x.bounds.x, x.bounds.y) if x.bounds
                             else None) for x in els}
                    for x in fresh:
                        k = (x.name, x.role,
                             (x.bounds.x, x.bounds.y) if x.bounds
                             else None)
                        if k not in seen:
                            els.append(x); seen.add(k)
                return els

            def observe_elements(self):
                # Pure UIA read for settle polls (motor15):
                # elements() above clicks to expand flyouts,
                # which must never happen while polling a
                # menu settle.
                return surface._paint_elements()

            def window_rect(self):
                return surface._window_rect()

            def click_element(self, element):
                # Exact-name unique click through the existing
                # desktop click (pointer-return included).
                # Selecting a tool closes the Colours flyout (and
                # vice versa), so a discovered swatch/tool can go
                # stale between discovery and click: re-expand
                # via elements() and retry once with the fresh
                # same-name element. Never blind coordinates.
                def _click(el):
                    surface.click(Element(
                        ref="paint", role=el.role, name=el.name,
                        bounds=(el.bounds.x, el.bounds.y,
                                el.bounds.w, el.bounds.h)
                        if el.bounds else None))
                try:
                    _click(element)
                except Exception:
                    fresh = [e for e in self.elements()
                             if e.name == element.name
                             and (e.role or "") ==
                             (element.role or "")]
                    if len(fresh) != 1:
                        raise
                    _click(fresh[0])

            def motor_backend(self):
                from friday.motor.executor import \
                    Win32PointerBackend
                from friday.overlay.win32_overlay import \
                    enumerate_monitors
                return Win32PointerBackend(enumerate_monitors())

            def press_key(self, key):
                # Save-dialog keys: ctrl+s / enter / esc are on
                # the desktop allowlist.
                return surface.press_key(key)

            def type_text(self, text):
                # Save dialog: set the File name edit via UIA
                # value pattern (typing appends to the folder
                # prefix the dialog pre-fills). Canvas text
                # falls through to focused typing.
                found = None
                try:
                    desktop = surface._desktop()
                    for win in desktop.windows():
                        for ctrl in win.descendants(
                                control_type="Edit"):
                            name = (ctrl.element_info.name
                                    or "").strip().lower()
                            if name.startswith("file name"):
                                found = ctrl
                                break
                        if found is not None:
                            break
                except Exception as exc:
                    surface.last_paint_type_error = (
                        "save-dialog scan failed: "
                        + _exc_note(exc))
                if found is not None:
                    try:
                        found.set_edit_text(text)
                        return None
                    except Exception as exc:
                        # The File name edit exists but the
                        # set failed (possibly partially):
                        # focused typing would APPEND to the
                        # pre-filled prefix and save under a
                        # wrong name.  Fail named instead.
                        raise SurfaceUnavailable(
                            "save-dialog file name set "
                            "failed: " + _exc_note(exc)
                        ) from exc
                return surface.type_text(None, text)

            def wait(self, seconds):
                surface._sleep(seconds)

            _canvas_cache = (0.0, None)

            def canvas_rect_now(self):
                # Correction hook runs before every stroke; a
                # full UIA walk per stroke would take minutes.
                # Cache 1.5s: a moved window is still caught
                # between style groups.
                import time as _time

                from friday.motor.paint import discover_paint
                at, rect = self._canvas_cache
                if rect is not None \
                        and _time.monotonic() - at < 1.5:
                    return rect
                # No flyout expansion here: clicking Tools/
                # Colours mid-drawing changes the UI under the
                # strokes. Raw observation only; if canvas is
                # momentarily unobserved (flyout open), keep
                # the last verified rect for the pinned window.
                rect = discover_paint(
                    surface._paint_elements(),
                    self.window_rect()).canvas
                if rect is None:
                    rect = self._canvas_cache[1]
                self._canvas_cache = (_time.monotonic(), rect)
                return rect

        # Pointer return is per action inside: motor plans
        # return it, adapter clicks go through click()'s guard.
        # A whole-task unconditional guard would yank the pointer
        # back even if the user grabbed it during a long draw.
        result = run_paint(
            command, _Adapter(),
            on_event=self._motor_on_event,
            sleeper=self._sleep)
        if not result.ok:
            exc = SurfaceUnavailable(result.error)
            exc.retryable = False
            raise exc
        return result.evidence()

    # -- motor layer / CapCut ---------------------------------------
    _CAPCUT_ELEMENT_CAP = 900

    def _capcut_elements(self):
        """Observed controls of the CapCut window as motor
        elements + truncation flag. CapCut (bin + inspector +
        timeline + dialogs) can exceed the generic 300 cap;
        900 here, and truncation is reported, never silent."""
        from friday.motor.paint import PaintElement
        from friday.overlay.geometry import Rect
        win = self._win()
        elements = []
        try:
            descendants = list(win.descendants())
        except Exception as exc:
            if isinstance(exc, TaskCancelled):
                raise
            _record_error(self, "last_capcut_error",
                          "_capcut_elements", exc)
            descendants = []
            scan_failed = True
        else:
            scan_failed = False
        truncated = scan_failed or \
            len(descendants) > self._CAPCUT_ELEMENT_CAP
        # Scan beyond the cap (bounded) and keep named/enabled
        # controls first, mirroring observe(): first-900 in
        # tree order can silently drop the timeline/inspector
        # in an editor-class window.
        scan = descendants[:max(self._CAPCUT_ELEMENT_CAP * 3,
                                1500)]
        for ctrl in scan:
            try:
                info = ctrl.element_info
                rect = info.rectangle
                value = ""
                try:
                    if not getattr(info, "is_password", False):
                        iface = ctrl.iface_value
                        value = str(
                            iface.CurrentValue or "")[:500] \
                            if iface is not None else ""
                except Exception as exc:
                    if isinstance(exc, TaskCancelled):
                        raise
                    if "NoPattern" not in type(exc).__name__:
                        _record_error(
                            self, "last_capcut_error",
                            "_capcut_elements", exc)
                    value = ""
                elements.append(PaintElement(
                    name=info.name or "",
                    role=info.control_type or "",
                    bounds=Rect(rect.left, rect.top,
                                rect.width(), rect.height()),
                    enabled=bool(info.enabled),
                    value=value))
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_capcut_error",
                              "_capcut_elements", exc)
                truncated = True
                continue
        if truncated and len(elements) > self._CAPCUT_ELEMENT_CAP:
            elements = sorted(
                elements,
                key=lambda e: (0 if e.name.strip() and e.enabled
                               else 1 if e.name.strip() else 2),
            )[:self._CAPCUT_ELEMENT_CAP]
        return elements, truncated

    def _focus_capcut_window(self):
        """Resolve + focus the CapCut window by handle/process
        (capcut.exe pin, title fallback). Foreground is
        correct here: timeline dragging is a foreground task.
        Returns (window, process, title) or (None, "", "")."""
        desktop = self._desktop()
        for info in self._windows():
            process = str(getattr(info, "process", "")
                          or "").lower()
            title = str(getattr(info, "title", "") or "")
            if process != "capcut.exe" \
                    and "capcut" not in title.lower():
                continue
            hwnd = int(getattr(info, "hwnd", 0) or 0)
            if not hwnd:
                continue
            try:
                window = self._materialise(
                    desktop.window(handle=hwnd))
                if window is None:
                    continue
                self._focus_window(window)
                self._set_window(window, pinned=True)
                return window, process, title
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_capcut_error",
                              "_focus_capcut_window", exc)
                continue
        return None, "", ""

    def capcut_discovery(self) -> dict:
        """Discovery dump for the PC preflight: what CapCut
        actually exposes (controls/clips/names/truncation)
        before any drag is attempted."""
        from friday.motor.capcut import discover_capcut
        _win, process, title = self._focus_capcut_window()
        elements, truncated = self._capcut_elements()
        dump = discover_capcut(
            elements, process=process, title=title,
            truncated=truncated).dump()
        rect = self._window_rect()
        dump["window_rect"] = (
            [rect.x, rect.y, rect.w, rect.h] if rect else None)
        dump["window_found"] = _win is not None
        return dump

    def video_edit(self, subject: str, spec_json: str) -> str:
        """CapCut routine on the real desktop: discover, import,
        drag/split/trim/transition/text/volume with
        re-observation, export, verify the exported file.
        Returns evidence or raises with discovery names."""
        import json as _json

        from friday.motor.capcut import (
            CapCutCommand, CapCutSurfaceAdapter, run_capcut,
            validate_command)
        try:
            spec = _json.loads(spec_json or "{}")
        except ValueError as exc:
            _record_error(self, "last_capcut_error",
                          "video_edit", exc)
            err = SurfaceUnavailable(
                "invalid video spec JSON: "
                + _exc_note(exc))
            err.retryable = False
            raise err from exc
        if not isinstance(spec, dict):
            err = SurfaceUnavailable(
                "invalid video spec: expected a JSON object")
            err.retryable = False
            raise err
        command = CapCutCommand.from_dict(spec)
        # Refuse Pro/unknown/ambiguous specs before touching
        # the window, so the refusal is not masked by (or
        # preceded by) foregrounding CapCut.
        try:
            validate_command(command)
        except Exception as exc:
            wrapped = SurfaceUnavailable(_exc_note(exc))
            wrapped.retryable = False
            raise wrapped from exc
        _win, process, title = self._focus_capcut_window()
        if _win is None:
            exc = SurfaceUnavailable(
                "CapCut window not found by process/title; "
                "open CapCut first (the open step should have)")
            exc.retryable = False
            raise exc
        surface = self
        state = {"truncated": False}

        class _Adapter(CapCutSurfaceAdapter):
            simulated = False

            def elements(self):
                elements, truncated = surface._capcut_elements()
                state["truncated"] = truncated
                return elements

            def process(self):
                return process

            def title(self):
                return title

            def truncated(self):
                return state["truncated"]

            def window_rect(self):
                return surface._window_rect()

            def click_element(self, element):
                # Exact-name unique click through the existing
                # desktop click (pointer-return included);
                # duplicates raise ambiguous, never guessed.
                surface.click(Element(
                    ref="capcut", role=element.role,
                    name=element.name,
                    bounds=(element.bounds.x, element.bounds.y,
                            element.bounds.w, element.bounds.h)
                    if element.bounds else None))

            def motor_backend(self):
                from friday.motor.executor import \
                    Win32PointerBackend
                from friday.overlay.win32_overlay import \
                    enumerate_monitors
                return Win32PointerBackend(enumerate_monitors())

            def press_key(self, key):
                return surface.press_key(key)

            def type_text(self, text):
                return surface.type_text(None, text)

            def wait(self, seconds):
                surface._sleep(seconds)

        result = run_capcut(
            command, _Adapter(),
            on_event=self._motor_on_event,
            sleeper=self._sleep)
        if not result.ok:
            exc = SurfaceUnavailable(result.error)
            exc.retryable = False
            raise exc
        return result.evidence()

    # Alias matching the Paint naming (paint_draw/capcut_edit).
    capcut_edit = video_edit

    def scroll(self, direction: str = "down", amount: int = 3) -> None:
        # Wheel scrolling may park the pointer over the window;
        # return it like every other foreground pointer action.
        with self._pointer_guard(restore_focus=True):
            self._win().scroll(direction, "line", amount)

    def screenshot(self) -> str:
        from friday.windows.real_backends import bitblt_capture
        from pathlib import Path
        path = Path(_private_capture_path("jarvis-desktop-"))
        try:
            frame = bitblt_capture(out_path=str(path))
            if not path.is_file() \
                    or path.stat().st_size == 0:
                raise SurfaceUnavailable(
                    f"desktop capture empty ({frame.source})")
        except Exception:
            _discard_capture(path)
            raise
        return str(path)


# ------------------------------------------------------- OCR/vision fallback
class OcrFallback:
    """OCR interface for surfaces with no structure.

    Backend chain, detected honestly: RapidOCR when it actually
    imports AND runs, else pytesseract + the Tesseract binary
    (found on PATH or in its standard install locations -- the
    Windows installer does not add it to PATH, so a PATH-only
    probe reported OCR unavailable on PCs where it is fully
    installed).  A RapidOCR import/init/run failure falls
    through to Tesseract instead of failing the read.  The
    Tesseract backend is a cheap subprocess, so it counts as
    warm: dialog checks must not skip OCR as "cold" when it
    is available.  Structure first, pixels last.
    """

    # Standard Tesseract install locations (Windows installer
    # default + common package-manager roots), probed when the
    # binary is not on PATH.
    _TESSERACT_CANDIDATES = (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        r"C:\Tesseract-OCR\tesseract.exe",
    )

    def __init__(self, engine: Any = None, *,
                 tesseract_cmd: str = "",
                 environ=None, which=None, exists=None) -> None:
        self._engine = engine
        self._engine_failed = False
        self._tesseract_cmd = str(tesseract_cmd or "")
        self._environ = environ
        self._which = which
        self._exists = exists
        self._backend = "rapidocr" if engine is not None else ""
        self.last_error = ""
        self.last_surface_error = ""

    # -- backend detection --------------------------------------
    def _find_tesseract(self) -> str:
        """Path to the Tesseract binary, or "".  PATH first,
        then the standard install locations, then an explicit
        TESSERACT_CMD / TESSERACT_PATH environment override."""
        import os
        import shutil
        env = self._environ if self._environ is not None \
            else os.environ
        for key in ("TESSERACT_CMD", "TESSERACT_PATH"):
            value = str(env.get(key) or "").strip()
            if value:
                return value
        if self._tesseract_cmd:
            return self._tesseract_cmd
        which = self._which or shutil.which
        found = which("tesseract") or which("tesseract.exe")
        if found:
            return str(found)
        exists = self._exists or os.path.isfile
        local = str(env.get("LOCALAPPDATA") or "")
        candidates = list(self._TESSERACT_CANDIDATES)
        if local:
            candidates.append(
                local.rstrip("\\/")
                + r"\Programs\Tesseract-OCR\tesseract.exe")
        for candidate in candidates:
            try:
                if exists(candidate):
                    return candidate
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_error",
                              "OcrFallback._find_tesseract", exc)
                continue
        return ""

    def backend_status(self) -> dict:
        """{backend, warm, detail}: which OCR backend would
        serve a read right now, without loading a model.
        ``warm`` means a read will not pay a heavy cold load
        (Tesseract subprocess, or RapidOCR already loaded)."""
        if self._engine is not None:
            return {"backend": "rapidocr", "warm": True,
                    "detail": "rapidocr engine loaded"}
        try:
            import pytesseract  # noqa: F401
            have_pytesseract = True
        except ImportError:
            have_pytesseract = False
        cmd = self._find_tesseract() if have_pytesseract else ""
        if have_pytesseract and cmd:
            return {"backend": "tesseract", "warm": True,
                    "detail": f"pytesseract + {cmd}"}
        if have_pytesseract:
            return {"backend": "", "warm": False,
                    "detail": "pytesseract present but no "
                              "tesseract binary found"}
        return {"backend": "", "warm": False,
                "detail": "no pytesseract; rapidocr not loaded"}

    @property
    def warm(self) -> bool:
        return bool(self.backend_status().get("warm"))

    @property
    def backend(self) -> str:
        return self._backend or str(
            self.backend_status().get("backend") or "")

    def read(self, image_path: str) -> Observation:
        if self._engine is None and not self._engine_failed:
            # Prefer the cheap warm backend when it exists:
            # cold-loading RapidOCR/ONNX under memory pressure
            # is exactly the stall dialog/media checks cannot
            # afford, and Tesseract reads UI text fine.
            status = self.backend_status()
            if status.get("backend") == "tesseract":
                return self._tesseract(image_path)
            try:
                from rapidocr_onnxruntime import RapidOCR
                self._engine = RapidOCR()
                self._backend = "rapidocr"
            except Exception as exc:
                # ImportError, ONNX runtime failure, missing
                # model: any of these means RapidOCR cannot
                # serve; fall through to Tesseract.
                self._engine_failed = True
                self.last_error = f"rapidocr unavailable: {_exc_note(exc)}"
                return self._tesseract(image_path)
        if self._engine is None:
            return self._tesseract(image_path)
        try:
            result, _ = self._engine(image_path)
        except Exception as exc:
            self._engine_failed = True
            self._engine = None
            self.last_error = f"rapidocr run failed: {_exc_note(exc)}"
            return self._tesseract(image_path)
        self._backend = "rapidocr"
        rows = []
        for i, line in enumerate(result or []):
            # RapidOCR box is 4 corner points; width/height were
            # hard-coded 0, so OCR elements had no click centre.
            pts = line[0] or []
            xs = [v for v in (DesktopSurface._finite_number(
                pt[0]) for pt in pts) if v is not None]
            ys = [v for v in (DesktopSurface._finite_number(
                pt[1]) for pt in pts) if v is not None]
            if len(xs) != len(pts) or len(ys) != len(pts):
                continue  # non-finite OCR geometry: skip word
            bounds = (min(xs), min(ys), max(xs) - min(xs),
                      max(ys) - min(ys)) if xs and ys else (0, 0, 0, 0)
            rows.append({"ref": f"o{i}", "role": "text",
                         "name": line[1], "bounds": bounds,
                         "attrs": {"source": "ocr"}})
        obs = observation_from_uia("ocr", rows)
        return Observation(surface=obs.surface, title=obs.title,
                           elements=obs.elements, text=obs.text,
                           source="ocr")

    def _tesseract(self, image_path: str) -> Observation:
        """pytesseract + Tesseract binary, binary located
        generally (PATH / standard installs / env override)."""
        try:
            import pytesseract
            from PIL import Image
        except ImportError as exc:
            raise SurfaceUnavailable(
                "no OCR backend: install rapidocr-onnxruntime or "
                "pytesseract+Tesseract; structure-first surfaces "
                "remain primary") from exc
        cmd = self._find_tesseract()
        if cmd:
            try:
                pytesseract.pytesseract.tesseract_cmd = cmd
            except Exception as exc:
                if isinstance(exc, TaskCancelled):
                    raise
                _record_error(self, "last_error",
                              "OcrFallback._tesseract", exc)
        try:
            with Image.open(image_path) as image:
                data = pytesseract.image_to_data(
                    image,
                    output_type=pytesseract.Output.DICT)
        except Exception as exc:
            raise SurfaceUnavailable(
                f"tesseract OCR failed ({cmd or 'no binary'}): "
                f"{_exc_note(exc)}")
        self._backend = "tesseract"
        # Tesseract emits one row per word; adjacent words on a
        # line are one UI label.  Group by block/paragraph/line
        # so label matching sees phrases, not fragments.
        lines = {}
        order = []
        for i, text in enumerate(data.get("text", [])):
            word = str(text or "").strip()
            if not word:
                continue
            conf = DesktopSurface._finite_number(
                data["conf"][i]) \
                if i < len(data.get("conf", [])) else None
            if conf is None or 0 <= conf < 30:
                continue  # unknown confidence is not high
            key = (data.get("block_num", [0] * (i + 1))[i],
                   data.get("par_num", [0] * (i + 1))[i],
                   data.get("line_num", [0] * (i + 1))[i])
            coords = [DesktopSurface._finite_number(
                data[k][i]) for k in
                ("left", "top", "width", "height")]
            if any(v is None for v in coords):
                continue
            left, top = coords[0], coords[1]
            right = left + coords[2]
            bottom = top + coords[3]
            if key not in lines:
                lines[key] = {"words": [], "left": left,
                              "top": top, "right": right,
                              "bottom": bottom}
                order.append(key)
            entry = lines[key]
            entry["words"].append(word)
            entry["left"] = min(entry["left"], left)
            entry["top"] = min(entry["top"], top)
            entry["right"] = max(entry["right"], right)
            entry["bottom"] = max(entry["bottom"], bottom)
        rows = []
        for i, key in enumerate(order):
            entry = lines[key]
            rows.append({
                "ref": f"o{i}", "role": "text",
                "name": " ".join(entry["words"]),
                "bounds": (entry["left"], entry["top"],
                           entry["right"] - entry["left"],
                           entry["bottom"] - entry["top"]),
                "attrs": {"source": "ocr"}})
        obs = observation_from_uia("ocr", rows)
        return Observation(surface=obs.surface, title=obs.title,
                           elements=obs.elements, text=obs.text,
                           source="ocr")


