"""Production wiring: the layer that turns components into JARVIS.

Audit finding this fixes: PanelState booted with surface=None and
model_router=None, so the operator, planner, escalation and lanes
were all honestly-queued forever, and paste-key router keys powered
nothing except a test button. This module is the single place that
builds, from profile settings + platform:

- the real surface (win32: DesktopSurface UIA + BrowserSurface over
  CDP to real Chrome; honest failure list elsewhere, never a fake),
- the RouterService adapter that powers planner/bridge/operator
  (paste-key providers are the brain; legacy friday/models is
  demoted to a compatibility shim, Groq deleted),
- the cloud-queue client from settings (broker-held secret),
- local-model detection (llama.cpp/Ollama catalogue probe),
- lifecycle catalogue polling (idle, off the task path).

Everything is injectable so VM tests use fakes; the PC paths are
real code behind the same protocols and are listed for PC verify.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional
from friday.exc_note import exc_note

# Real-Chrome lane: the primary/selected profile of the installed
# Google Chrome is the default, attached via auto-connect
# (chrome://inspect remote debugging -> DevToolsActivePort) or a
# verified CDP endpoint. Never Chromium. The dedicated JARVIS
# profile is an explicit, labelled fallback only (Chrome
# profile section), never the silent default.
log = logging.getLogger("jarvis.wiring")

# Typed discovery diagnostics for embedder/reranker/RAM fallbacks.
LAST_EMBEDDER_ERRORS: Dict[str, str] = {}
LAST_RERANKER_ERRORS: Dict[str, str] = {}
LAST_RAM_ERROR = ""
# Panel probe thread, POST /router/local/probe and the daemon tick can
# all attach memory models; serialize so identity checks and
# swaps never interleave.
_MEMORY_MODELS_LOCK = threading.RLock()


def _exc_note(exc) -> str:
    return exc_note(exc)


_FAILURE_WORDS = frozenset({
    "false", "0", "failed", "failure", "fail", "error",
    "refused", "denied", "cancelled", "canceled", "killed",
    "timeout", "timed_out", "aborted", "no", "off",
    "not_done", "not_ok", "incomplete", "partial",
    "skipped", "unknown", "pending", "probing", "blocked",
    "unverified", "not_verified", "unsuccessful",
    "rejected", "declined", "errored", "not_approved",
    "not_accepted", "not_finished", "truncated",
    "missing", "offline", "not_found", "stale", "expired",
    "invalid", "crashed", "gone", "absent", "unreachable",
    "disconnected", "forbidden", "unauthorized", "corrupt",
    "broken", "dead", "lost", "halted", "malformed",
    "not_available", "not_present", "not_connected"})
_SUCCESS_KEYS = (
    "ok", "success", "done", "complete", "completed",
    "verified", "approved", "accepted", "connected",
    "registered", "cleared", "applied", "installed",
    "deleted", "attached", "saved", "present", "available",
    "heard", "delivered", "played", "spoken", "finished")
_FAILURE_FLAG_KEYS = (
    "failed", "refused", "denied", "cancelled", "canceled",
    "killed", "timeout", "timed_out", "aborted", "blocked",
    "skipped", "truncated", "partial")


def _status_failure(status) -> bool:
    if isinstance(status, bool):
        return status is False
    if isinstance(status, int):
        return status >= 400
    if isinstance(status, float):
        return not math.isfinite(status) or status >= 400
    if isinstance(status, str):
        word = re.sub(r"[\s\-]+", "_",
                      status.strip().lower()).strip("_.!?")
        return word in _FAILURE_WORDS
    return status is not None


def _explicit_failure(result, _depth=0) -> bool:
    """A result shape that says it failed, whatever else it
    claims. An error beside ok, a corrupt verdict field
    (ok="false"/1/0), a success field saying no, a failure
    flag, or a failed status is failure. Void None, strict
    True, clean ok and prose evidence are not."""
    if result is False:
        return True
    if isinstance(result, (int, float)) \
            and not isinstance(result, bool):
        return result == 0 or not math.isfinite(result)
    if isinstance(result, str):
        word = re.sub(r"[\s\-]+", "_",
                      result.strip().lower()).strip("_.!?")
        if word in _FAILURE_WORDS:
            return True
        head = re.split(r"[:=]", word, maxsplit=1)[0].strip("_")
        return head in ("error", "failed", "failure",
                        "refused", "denied")
    if _depth > 4:
        return True  # nesting past audit depth: unknown
    if isinstance(result, dict):
        for key in ("error", "errors", "exception",
                    "failure", "error_kind"):
            if result.get(key):
                return True
        for key in _FAILURE_FLAG_KEYS:
            if key in result and result[key] is not None \
                    and result[key] is not False:
                return True
        for key in _SUCCESS_KEYS:
            if key in result and result[key] is not True:
                return True
        for key in ("result", "outcome"):
            nested = result.get(key)
            if nested is not None and _explicit_failure(
                    nested, _depth + 1):
                return True
        if "status" in result \
                and _status_failure(result["status"]):
            return True
        return False
    if result is None or result is True:
        return False
    # Result objects: a present verdict attribute saying no
    # (or corrupt) is failure, exactly as in a dict.
    for key in ("error", "errors", "exception", "failure",
                "error_kind"):
        try:
            flag = getattr(result, key, None)
        except Exception:
            return True
        if flag and not callable(flag):
            return True
    for key in _FAILURE_FLAG_KEYS:
        if hasattr(result, key):
            try:
                flag = getattr(result, key)
            except Exception:
                return True
            if not callable(flag) and flag is not None \
                    and flag is not False:
                return True
    for key in _SUCCESS_KEYS:
        if hasattr(result, key):
            try:
                flag = getattr(result, key)
            except Exception:
                return True
            if not callable(flag) and flag is not True:
                return True
    if hasattr(result, "status"):
        try:
            status = getattr(result, "status")
        except Exception:
            return True
        if not callable(status) and _status_failure(status):
            return True
    return False


def _raise_if_explicit_failure(result, what: str) -> None:
    """Void-action contract: None/True/prose is the legacy
    success shape, but a hand that explicitly says it failed
    must not read as done to the caller."""
    if _explicit_failure(result):
        raise RuntimeError(f"{what} failed: explicit "
                           "failure result from surface")


def _bounded_detail(value, fallback: str) -> str:
    """Redacted, bounded diagnostic detail (redact a wide
    window before truncating, never raw detail into an
    exception/log/status)."""
    if isinstance(value, str) and value.strip():
        try:
            from friday.browser_unknown import _bounded_note
            note = _bounded_note(value)
            if note.strip():
                return note
        except Exception:
            pass
        return fallback
    return fallback


def _clean_label(value, limit: int = 200) -> str:
    """Bounded, redacted, single-line label, or ''."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\s+", " ", value[:8000]).strip()
    if not text:
        return ""
    try:
        from friday.secrets_text import redact
        text = redact(text)
    except Exception:
        return ""
    return text[:limit].strip()


def _clean_rect(value):
    """(x, y, w, h)-style rect of finite bounded numbers,
    or None when corrupt (NaN/huge/string verdicts are not
    geometry a cursor may anchor to)."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    out = []
    for item in value:
        if isinstance(item, bool) \
                or not isinstance(item, (int, float)):
            return None
        if isinstance(item, int) and abs(item) > 100000:
            return None
        if not math.isfinite(float(item)) \
                or abs(float(item)) > 100000:
            return None
        out.append(item)
    return tuple(out)


def _result_ok_text(result) -> bool:
    """Router result that really succeeded with usable text:
    strict ok, non-blank string text, and no explicit error
    riding beside the ok. Mutated fields are revalidated:
    an HTTP-error status, an error_kind, or a done/complete/
    success field saying no demotes the claim. (``verified``
    is informational on router results, not a verdict.)"""
    if getattr(result, "ok", None) is not True:
        return False
    if getattr(result, "error", None) \
            or getattr(result, "error_kind", None):
        return False
    for key in ("success", "done", "complete", "completed"):
        if hasattr(result, key):
            flag = getattr(result, key)
            if not callable(flag) and flag is not True:
                return False
    if hasattr(result, "status"):
        status = getattr(result, "status")
        if not callable(status) and _status_failure(status):
            return False
    text = getattr(result, "text", None)
    return isinstance(text, str) and bool(text.strip())


def _is_surface_like(value) -> bool:
    """A factory result that could be a surface hand. Plain
    data (failure dicts, "false", numbers) is not a hand; a
    falsy-but-real hand object still counts."""
    return value is not None and not isinstance(
        value, (bool, str, bytes, bytearray, dict, list,
                tuple, set, frozenset, int, float, complex))


def _signature_params(fn):
    """(params, error): inspection failure is unknown,
    distinct from a genuine legacy signature."""
    import inspect as _inspect
    try:
        return _inspect.signature(fn).parameters, ""
    except (TypeError, ValueError) as exc:
        return {}, _exc_note(exc)


EXTENSION_LANE_NOTE = (
    "Real Chrome profile via auto-connect: allow remote debugging "
    "at chrome://inspect/#remote-debugging in your real Chrome. "
    "JARVIS uses your primary profile unless you select another "
    "in Settings; the dedicated JARVIS profile is explicit-"
    "fallback only and labelled. Never Chromium.")

def upgrade_sensitivity(sensitivity: str, messages) -> str:
    """Defense in depth at the router boundary: re-scan the
    outbound non-system content and upgrade public -> personal
    (or secret) when it actually carries personal/secret data,
    whatever the caller classified. Never downgrades."""
    if sensitivity in ("personal", "secret"):
        return sensitivity
    # Corrupt sensitivity ("PUBLIC"/None/1) is not public:
    # scan, and default to personal when nothing proves public.
    corrupt = sensitivity != "public"
    texts = []
    # A scan cut short by a bound is unknown, not clean:
    # unscanned content must never leave as public.
    truncated = False

    def _collect(value, depth=0):
        nonlocal truncated
        if depth > 8:
            if value is not None and value != "" \
                    and value != [] and value != {}:
                truncated = True
            return
        if isinstance(value, str):
            if len(texts) >= 1000:
                truncated = True
                return
            texts.append(value)
        elif isinstance(value, (bytes, bytearray)):
            if len(texts) >= 1000:
                truncated = True
                return
            texts.append(bytes(value).decode(
                "utf-8", "replace"))
        elif isinstance(value, dict):
            items = list(value.items())
            if len(items) > 100:
                truncated = True
            for key, item in items[:100]:
                # Keys carry secrets too ({"password: x": ...});
                # a role value is scanned unless it is a known
                # role name, so a secret parked in "role" is
                # not a free pass.
                if isinstance(key, str):
                    _collect(key, depth + 1)
                if key == "role" and item in (
                        "system", "user", "assistant", "tool",
                        "function", "developer"):
                    continue
                _collect(item, depth + 1)
        elif isinstance(value, (list, tuple)):
            if len(value) > 100:
                truncated = True
            for item in list(value)[:100]:
                _collect(item, depth + 1)

    if isinstance(messages, str):
        texts.append(messages)
    elif isinstance(messages, (bytes, bytearray)):
        corrupt = True  # corrupt shape, still scanned
        _collect(messages)
    elif isinstance(messages, (list, tuple)):
        if len(messages) > 100:
            truncated = True
        for msg in list(messages)[:100]:
            if isinstance(msg, dict) and \
                    msg.get("role") == "system":
                continue
            if isinstance(msg, dict) and "role" in msg and \
                    not isinstance(msg.get("role"), str):
                corrupt = True
            elif not isinstance(msg, (dict, str, bytes,
                                      bytearray)):
                corrupt = True
            # Whole message: tool_calls arguments and image_url
            # URLs carry secrets exactly like content text.
            _collect(msg)
    elif messages is not None:
        corrupt = True
    if truncated:
        corrupt = True
    if not texts:
        return "personal" if corrupt else sensitivity
    try:
        from friday.secrets_text import contains_secret
        if any(contains_secret(t) for t in texts):
            return "secret"
    except Exception as exc:
        # Scanner failure must not leave content public.
        log.warning("secret scan failed, upgrading to "
                    "personal: %s", _exc_note(exc))
        return "personal"
    try:
        from friday.conversation.answers import \
            contains_personal_content
        if any(contains_personal_content(t) for t in texts):
            return "personal"
    except Exception as exc:
        log.warning("personal scan failed, upgrading to "
                    "personal: %s", _exc_note(exc))
        return "personal"
    return "personal" if corrupt else sensitivity


class CompositeSurface:
    """One surface, two hands: URLs go to real Chrome (CDP),
    apps/windows go to the desktop (UIA). Observe follows the last
    hand used so verification reads the surface just acted on."""

    name = "composite"

    def __init__(self, browser: Any = None, desktop: Any = None):
        self.browser = browser
        self.desktop = desktop
        self._active = browser if browser is not None else desktop
        self.last_observe_error = ""
        self.last_cancel_check_error = ""
        self.last_signature_error = ""

    def _for(self, target: str):
        """Scheme/target allowlist at the routing layer, not only
        in planner/executor: http(s)/about:blank -> browser;
        known ms-settings pages, installed-app ids, known folders
        and local document/folder paths -> desktop (shell_launch
        re-validates). file:/javascript:/data:/chrome:/arbitrary
        protocol URIs, UNC, ADS and executable targets are refused
        here even when no desktop is attached -- they never fall
        through to whichever hand happens to exist."""
        if not isinstance(target, str) or not target.strip():
            raise RuntimeError("empty open target")
        target = target.strip()
        low = target.lower()
        if low.startswith(("http://", "https://")) or \
                low == "about:blank":
            from friday.human.surfaces import ssrf_refusal
            refusal = ssrf_refusal(target)
            if refusal:
                raise RuntimeError(refusal)
            if self.browser is None:
                raise RuntimeError(
                    "browser surface unavailable: " + self.status())
            return self.browser
        import re as _re
        scheme = _re.match(r"^([a-z][a-z0-9+.-]*):", low)
        if scheme and not _re.match(r"^[a-z]:[\\/]", low):
            from friday.windows.shell import SETTINGS_PAGES
            from friday.windows.app_launch import protocol_allowed
            if low in SETTINGS_PAGES.values() \
                    or protocol_allowed(target):
                return self._desktop_or_refuse(target)
            raise RuntimeError(
                f"refusing to open {scheme.group(1)}: target; "
                "only http/https, known ms-settings pages, "
                "allowlisted app protocols, app names and local "
                "document/folder paths are allowed")
        if target.startswith("\\\\"):
            raise RuntimeError("refusing UNC open target")
        if any(ch in target for ch in '\n\r"<>|&;`'):
            raise RuntimeError(
                "refusing open target with shell metacharacters")
        # NTFS alternate data stream (file.txt:hidden,
        # evil.exe::$DATA): the colon after the final path
        # component is never a plain document path.
        final_component = low.replace("/", "\\").rsplit("\\", 1)[-1]
        if ":" in final_component:
            raise RuntimeError(
                "refusing open target with an alternate "
                "data stream")
        # Windows strips trailing dots/spaces, so "evil.exe."
        # and "evil.exe " resolve to the executable.
        if low.rstrip(". ").endswith(
                (".exe", ".bat", ".cmd", ".ps1", ".lnk",
                 ".msi", ".com", ".scr", ".jar", ".vbs",
                 ".js", ".wsf", ".hta", ".reg")):
            raise RuntimeError(
                "refusing executable open target; launching an "
                "executable needs exact approval naming the "
                "resolved path (use the installed-app id instead)")
        return self._desktop_or_refuse(target)

    def _desktop_or_refuse(self, target: str):
        if self.desktop is None:
            raise RuntimeError(
                "desktop surface unavailable for "
                f"{target!r}: " + self.status())
        return self.desktop

    def status(self) -> str:
        return (f"browser="
                f"{'attached' if self.browser is not None else 'no'}, "
                f"desktop="
                f"{'attached' if self.desktop is not None else 'no'}")

    def _call_desktop(self, method, *args, **kwargs):
        """Run a desktop-hand action; a failed action (raise
        or explicit failure result) restores the previously
        active hand so observe/verify keep reading the surface
        that was actually in use."""
        previous = self._active
        self._active = self.desktop
        try:
            result = method(*args, **kwargs)
        except Exception:
            self._active = previous
            raise
        if _explicit_failure(result):
            self._active = previous
        return result

    def display_name_for(self, target: str,
                         argument: str = "") -> str:
        """Cursor/progress label phrase for an open target: the
        desktop hand resolves profile preferred apps (an
        Explorer task labels as the preferred file manager);
        a bare URL labels as its host."""
        text = target.strip() if isinstance(target, str) else ""
        if not isinstance(argument, str):
            argument = ""
        if text.lower().startswith(("http://", "https://")) \
                and not argument:
            from urllib.parse import urlparse
            return urlparse(text).hostname or "a website"
        desktop = self.desktop
        resolver = getattr(desktop, "display_name_for", None) \
            if desktop is not None else None
        if callable(resolver):
            # A label is display text, not evidence: bound,
            # single-line and redacted before it reaches the
            # overlay/logs, whatever the hand returned.
            label = _clean_label(resolver(text, argument))
            if label:
                return label
        from friday.windows.app_launch import resolved_display_name
        return _clean_label(resolved_display_name(text)) \
            or "an app"

    def window_rect_for_title(self, fragment: str):
        method = getattr(self.desktop, "window_rect_for_title",
                         None) if self.desktop is not None else None
        return _clean_rect(method(fragment)) \
            if callable(method) else None

    def foreground_window_rect(self):
        method = getattr(self.desktop, "foreground_window_rect",
                         None) if self.desktop is not None else None
        return _clean_rect(method()) if callable(method) else None

    def editor_window_rect(self, filename: str = ""):
        method = getattr(self.desktop, "editor_window_rect",
                         None) if self.desktop is not None else None
        return _clean_rect(method(filename)) \
            if callable(method) else None

    @property
    def last_target_rect(self):
        """Rect of the window the last desktop action produced
        (virtual-cursor anchor); None when unknown."""
        for hand in (self.desktop, self.browser):
            rect = getattr(hand, "last_target_rect", None) \
                if hand is not None else None
            cleaned = _clean_rect(rect)
            if cleaned is not None:
                return cleaned
        return None

    @staticmethod
    def _observation_like(value) -> bool:
        # A corrupt return (None/bool/number/verdict string/
        # failure dict) is a dead hand, not an observation.
        if value is None or isinstance(
                value, (bool, int, float, list, tuple, set)):
            return False
        if isinstance(value, str):
            return bool(value.strip()) \
                and not _explicit_failure(value)
        if isinstance(value, dict):
            return not _explicit_failure(value)
        return True

    @staticmethod
    def _observe_hand(hand, poll):
        # poll=True is the executor verify-burst hint: a hand
        # that understands it (agent-desktop sole-window list
        # cache) may reuse repeated work; hands that do not
        # are observed exactly as before.
        if poll is True:
            import inspect
            try:
                params = inspect.signature(
                    hand.observe).parameters
            except (TypeError, ValueError):
                params = {}
            if "poll" in params or any(
                    p.kind is inspect.Parameter.VAR_KEYWORD
                    for p in params.values()):
                return hand.observe(poll=True)
        return hand.observe()

    def observe(self, *, poll=False):
        if self._active is None:
            raise RuntimeError("no surface attached: " + self.status())
        try:
            observation = self._observe_hand(
                self._active, poll)
            if not self._observation_like(observation):
                raise RuntimeError(
                    "observe returned no observation")
            self.last_observe_error = ""
            return observation
        except Exception as exc:
            if getattr(exc, "cancelled", None) is True:
                raise
            first_error = _exc_note(exc)
            # A dead hand (closed CDP page, UIA timeout) must not
            # blind the other hand: observe with whichever surface
            # still answers, and make it the active one. This is
            # the text20 T02 shape -- browser observe raised, the
            # desktop was fine, and the whole command 500'd. If
            # both hands are dead, an honest empty observation
            # lets the executor fail the step with evidence
            # instead of an exception escaping as HTTP 500.
            other = self.desktop if self._active is self.browser \
                else self.browser
            if other is not None:
                try:
                    observation = self._observe_hand(
                        other, poll)
                    if not self._observation_like(observation):
                        raise RuntimeError(
                            "observe returned no observation")
                except Exception as exc2:
                    if getattr(exc2, "cancelled", None) is True:
                        raise
                    self.last_observe_error = (
                        f"active hand: {first_error}; "
                        f"other hand: {_exc_note(exc2)}")
                else:
                    self._active = other
                    self.last_observe_error = (
                        "active hand observe failed, fell "
                        f"back: {first_error}")
                    log.warning("%s", self.last_observe_error)
                    return observation
            else:
                self.last_observe_error = first_error
            log.warning("observe unavailable: %s",
                        self.last_observe_error)
            from friday.human.perception import Observation
            return Observation(
                "desktop", "", "", (), "",
                source="observe-unavailable")

    def open(self, target: str, argument: str = ""):
        # An app target with a URL argument ("open Brave and
        # search for ...") is a desktop launch, not a navigation
        # of the attached Chrome tab. A failed open restores the
        # previously active hand so later steps do not act on a
        # surface that never arrived.
        if argument is None:
            argument = ""
        if not isinstance(argument, str):
            raise ValueError("open argument must be a string")
        if argument.strip():
            # An argument does not launder the target: exe /
            # scheme / UNC / ADS targets are refused exactly
            # as on the no-argument path; only the routing
            # (desktop launch) differs.
            if not isinstance(target, str) or not target.strip():
                raise RuntimeError("empty open target")
            probe = target.strip().lower()
            if probe.startswith(("http://", "https://")):
                from friday.human.surfaces import ssrf_refusal
                refusal = ssrf_refusal(target.strip())
                if refusal:
                    raise RuntimeError(refusal)
            elif probe != "about:blank":
                self._for(target)
            hand = self._desktop_or_refuse(target)
        else:
            hand = self._for(target)
        previous = self._active
        self._active = hand
        try:
            if argument.strip():
                params, sig_error = _signature_params(hand.open)
                if "argument" not in params:
                    raise RuntimeError(
                        "desktop surface cannot launch "
                        f"{target!r} with an argument"
                        + (f" (signature unknown: {sig_error})"
                           if sig_error else ""))
                result = hand.open(target, argument)
            else:
                result = hand.open(target)
        except Exception:
            self._active = previous
            raise
        if _explicit_failure(result):
            self._active = previous
        return result

    # OS-level controls live on the desktop hand regardless of
    # which hand last acted (pause music while Chrome is active).
    # Both step vocabularies are accepted: media_control(action,
    # text)/volume_control(action, value) from the desktop
    # routines and set_volume(level)/set_brightness(level) from
    # the planner grammar; each translates to whichever the
    # attached desktop surface implements.
    def _desktop_method(self, name: str):
        method = getattr(self.desktop, name, None) \
            if self.desktop is not None else None
        if not callable(method):
            raise RuntimeError(
                f"desktop surface unavailable for {name}: "
                + self.status())
        return method

    def media_control(self, action: str, text: str = ""):
        if not isinstance(action, str) or not action.strip() \
                or not isinstance(text, str):
            raise ValueError(
                "media action/text must be strings")
        method = self._desktop_method("media_control")
        params, sig_error = _signature_params(method)
        if sig_error and text:
            # Unknown signature must not drop the query
            # and run the transport on whatever is loaded.
            raise RuntimeError(
                "cannot verify media surface accepts a "
                f"query: {sig_error}")
        if sig_error:
            self.last_signature_error = sig_error
        if text and len(params) < 2:
            # Legacy one-argument surface: the action still runs;
            # a search-and-play query it cannot receive is
            # reported by verification, not silently dropped
            # here -- callers that need the query attach the
            # real desktop surface.
            return self._call_desktop(method, action)
        if len(params) >= 2:
            return self._call_desktop(method, action, text)
        return self._call_desktop(method, action)

    def volume_control(self, action: str, value: str = ""):
        if not isinstance(action, str) or not action.strip():
            raise ValueError("volume action must be a string")
        if action == "set" and (
                isinstance(value, bool)
                or value is None
                or (isinstance(value, str)
                    and not value.strip())):
            # An empty/corrupt level is not level 0 (mute)
            # or level 1 (max): refuse before any hand runs.
            raise ValueError(
                f"volume level is not a number: {value!r}")
        method = getattr(self.desktop, "volume_control", None) \
            if self.desktop is not None else None
        if callable(method):
            return self._call_desktop(method, action, value)
        # Planner-vocabulary surface: set/40 -> "0.40".
        if action == "set":
            try:
                level = float(value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError(
                    f"volume level is not a number: {value!r}")
            if not math.isfinite(level) or level < 0:
                raise ValueError(
                    f"volume level is not finite/non-negative: "
                    f"{value!r}")
            if level > 1.0:
                level /= 100.0
            level = min(level, 1.0)
            return self._call_desktop(
                self._desktop_method("set_volume"),
                f"{level:.2f}")
        return self._call_desktop(
            self._desktop_method("set_volume"), action)

    def set_volume(self, target: str) -> str:
        if isinstance(target, bool) or not isinstance(
                target, (str, int, float)):
            raise ValueError(
                f"volume level is not a number: {target!r}")
        method = getattr(self.desktop, "set_volume", None) \
            if self.desktop is not None else None
        if callable(method):
            return self._call_desktop(method, target)
        text = str(target).strip().lower()
        if text in ("mute", "unmute", "up", "down"):
            return self._call_desktop(
                self._desktop_method("volume_control"),
                text, "10" if text in ("up", "down") else "")
        try:
            level = float(text.rstrip("%"))
        except (ValueError, OverflowError):
            raise ValueError(
                f"volume level is not a number: {target!r}")
        if not math.isfinite(level) or level < 0:
            raise ValueError(
                f"volume level is not finite/non-negative: "
                f"{target!r}")
        if level <= 1.0:
            level *= 100.0
        return self._call_desktop(
            self._desktop_method("volume_control"),
            "set", str(round(min(level, 100.0))))

    def set_brightness(self, target: str) -> str:
        return self._call_desktop(
            self._desktop_method("set_brightness"), target)

    def settings_toggle(self, name: str, desired: str) -> str:
        # Settings page + UIA toggle read/click/verify lives
        # on the desktop hand, whichever hand last acted.
        method = self._desktop_method("settings_toggle")
        return self._call_desktop(method, name, desired)

    def file_mutate(self, op: str, source: str, dest: str,
                    confirmed: bool = False) -> str:
        # Confined verified file mutation on the desktop hand.
        method = self._desktop_method("file_mutate")
        return self._call_desktop(
            method, op, source, dest, confirmed)

    def file_operation(self, op: str, **kwargs) -> dict:
        # Confined file operations round 2 on the desktop hand
        # (its preview stash binds a later confirm).
        method = self._desktop_method("file_operation")
        return self._call_desktop(method, op, **kwargs)

    def realtime_task(self, goal: str, spec: str = "") -> str:
        # Realtime dynamic-screen control lives on the desktop
        # hand (foreground held keys/pointer), never browser.
        method = self._desktop_method("realtime_task")
        return self._call_desktop(method, goal, spec)

    def paint_draw(self, subject: str, spec_json: str) -> str:
        # Motor-layer Paint drawing lives on the desktop hand
        # (foreground real pointer); never the browser hand.
        method = self._desktop_method("paint_draw")
        return self._call_desktop(method, subject, spec_json)

    def video_edit(self, subject: str, spec_json: str) -> str:
        # Motor-layer CapCut editing lives on the desktop hand
        # (foreground real pointer); never the browser hand.
        method = self._desktop_method("video_edit")
        return self._call_desktop(method, subject, spec_json)

    def write_file(self, path: str, content: str) -> str:
        # Deterministic note write + open in Notepad lives on the
        # desktop hand, whichever hand last acted.
        method = self._desktop_method("write_file")
        return self._call_desktop(method, path, content)

    def close_and_reopen_file(self, path: str) -> str:
        # Tab close/reopen lives on the desktop hand.
        method = self._desktop_method("close_and_reopen_file")
        return self._call_desktop(method, path)

    def set_cancel_check(self, check) -> None:
        # The running task's cancel predicate reaches both
        # hands, so in-routine cancel works whichever hand a
        # long routine is driving. One hand refusing must
        # not starve the other, and a predicate installed
        # nowhere must not read installed.
        if check is not None and not callable(check):
            raise ValueError(
                "cancel check must be callable or None")
        errors = []
        installed = 0
        for name, hand in (("desktop", self.desktop),
                           ("browser", self.browser)):
            setter = getattr(hand, "set_cancel_check", None)
            if callable(setter):
                try:
                    result = setter(check)
                    if _explicit_failure(result):
                        errors.append(
                            f"{name}: cancel check refused")
                    else:
                        installed += 1
                except Exception as exc:
                    errors.append(
                        f"{name}: {_exc_note(exc)}")
            elif hand is not None:
                errors.append(
                    f"{name}: no set_cancel_check")
        if check is not None and installed == 0 \
                and not errors:
            errors.append(
                "no surface hand to install the cancel check on")
        self.last_cancel_check_error = "; ".join(errors)
        if errors and (check is not None or installed == 0):
            raise RuntimeError(
                "cancel check not fully installed: "
                + self.last_cancel_check_error)

    def recover_dialogs(self, **kwargs) -> dict:
        # Modal dialogs are a desktop-hand concern. No
        # desktop hand means dialog state is unknown,
        # never a clean "no dialogs".
        method = getattr(self.desktop, "recover_dialogs", None)
        if not callable(method):
            return {"recovered": [], "human_lane": [],
                    "ok": False,
                    "error": "no desktop surface: dialog "
                             "state unknown"}
        result = method(**kwargs)
        if not isinstance(result, dict):
            return {"recovered": [], "human_lane": [],
                    "ok": False,
                    "error": "dialog recovery returned a "
                             "malformed result; dialog state "
                             "unknown"}
        if _explicit_failure(result):
            # Error beside ok / corrupt verdict: demote the
            # claim, keep the evidence fields.
            result = dict(result)
            result["ok"] = False
            if not result.get("error"):
                result["error"] = (
                    "dialog recovery reported failure")
        return result

    def cleanup_jarvis_test_tabs(self) -> list:
        method = getattr(self.desktop,
                         "cleanup_jarvis_test_tabs", None)
        if not callable(method):
            raise RuntimeError(
                "no desktop surface: test-tab cleanup "
                "unknown, not clean")
        result = method()
        if not isinstance(result, (list, tuple)):
            raise RuntimeError(
                "test-tab cleanup returned a malformed "
                "result; cleanup unknown, not clean")
        return list(result)

    def _awareness_result(self, result) -> dict:
        if not isinstance(result, dict):
            return {"status": "error",
                    "error": "desktop awareness returned a "
                             "malformed result"}
        if result.get("error") or (
                "ok" in result and result["ok"] is not True):
            result = dict(result)
            if result.get("status") in ("ok", "done", "success"):
                result["status"] = "error"
            if not result.get("error"):
                result["error"] = (
                    "desktop awareness reported failure")
        return result

    def desktop_awareness_startup(
            self, reason: str = "startup") -> dict:
        method = getattr(self.desktop,
                         "desktop_awareness_startup", None)
        if not callable(method):
            return {"status": "no_desktop_surface",
                    "error": "desktop awareness unavailable: "
                             "no desktop surface"}
        return self._awareness_result(method(reason))

    def desktop_awareness_pass(self, **kwargs) -> dict:
        method = getattr(self.desktop,
                         "desktop_awareness_pass", None)
        if not callable(method):
            return {"status": "no_desktop_surface",
                    "error": "desktop awareness unavailable: "
                             "no desktop surface"}
        return self._awareness_result(method(**kwargs))

    def delete_jarvis_file(self, path: str) -> dict:
        if not isinstance(path, str) or not path.strip():
            return {"deleted": False,
                    "reason": "empty delete path"}
        method = getattr(self.desktop,
                         "delete_jarvis_file", None)
        if not callable(method):
            return {"deleted": False,
                    "reason": "desktop surface unavailable"}
        result = method(path)
        if not isinstance(result, dict):
            return {"deleted": False,
                    "reason": "delete returned a malformed "
                              "result; deletion unknown"}
        if result.get("deleted") is not True:
            # Only a strict True is a deletion; "false"/1/
            # missing beside any ok claim is not deleted.
            result = dict(result)
            result["deleted"] = False
            if not result.get("reason"):
                result["reason"] = (
                    "delete did not confirm deletion")
        elif result.get("error"):
            result = dict(result)
            result["deleted"] = False
            result["reason"] = _bounded_detail(
                result.get("error"),
                "delete reported an error beside deleted")
        return result

    def _element_hand(self, element):
        """The hand that observed an element owns acting on it:
        a desktop/agent-desktop element clicked on the browser
        hand (because Chrome acted last) is the wrong screen."""
        attrs = getattr(element, "attrs", None)
        if isinstance(attrs, dict) and (
                attrs.get("substrate") == "agent-desktop"
                or attrs.get("agent_desktop_ref")):
            return self.desktop
        return None

    def click(self, element) -> None:
        # OCR/vision-grounded bounds live on the desktop hand,
        # whichever hand acted last.
        attrs = getattr(element, "attrs", None)
        source = attrs.get("source") \
            if isinstance(attrs, dict) else None
        if self._element_hand(element) is not None:
            method = self._desktop_method("click")
            result = self._call_desktop(method, element)
            _raise_if_explicit_failure(result, "click")
            return result
        if isinstance(source, str) and source.strip().lower() \
                in ("ocr", "vision"):
            # Resolve first: a missing desktop hand must not
            # clobber the active browser hand.
            method = self._desktop_method("click")
            result = self._call_desktop(method, element)
            _raise_if_explicit_failure(result, "click")
            return result
        result = self._require().click(element)
        _raise_if_explicit_failure(result, "click")
        return result

    def ground_vision(self, description: str):
        if not isinstance(description, str) \
                or not description.strip():
            raise ValueError("vision description must be text")
        method = self._desktop_method("ground_vision")
        result = self._call_desktop(method, description)
        if isinstance(result, dict) \
                and _explicit_failure(result):
            raise RuntimeError(
                "ground_vision failed: explicit failure "
                "result from surface")
        return result

    def attach_vision_provider(self, provider) -> None:
        method = getattr(self.desktop, "attach_vision_provider",
                         None)
        if not callable(method) or provider is None:
            raise RuntimeError(
                "no desktop surface: vision provider not "
                "attached")
        _raise_if_explicit_failure(
            method(provider), "attach vision provider")

    def apply_settings(self, settings) -> dict:
        """Live-apply profile settings to whichever hands exist
        (preferred apps, vision loop, OCR) -- no restart, no
        surface rebuild."""
        applied = {}
        succeeded = 0
        for name, hand in (("desktop", self.desktop),
                           ("browser", self.browser)):
            method = getattr(hand, "apply_settings", None)
            if callable(method):
                try:
                    result = method(settings)
                    # Narrow verdict check: the real shape
                    # carries setting states (vision_enabled
                    # False is a setting, not a failure), so
                    # only ok/error/success verdicts demote.
                    if _explicit_failure(result) and (
                            not isinstance(result, dict)
                            or "ok" in result
                            or "success" in result
                            or result.get("error")):
                        applied[name] = {
                            "error": _bounded_detail(
                                result.get("error")
                                if isinstance(result, dict)
                                else None,
                                "apply_settings reported "
                                "failure")}
                    else:
                        applied[name] = result
                        succeeded += 1
                except Exception as exc:
                    applied[name] = {
                        "error": _exc_note(exc)}
                    log.warning(
                        "apply_settings %s failed: %s",
                        name, _exc_note(exc))
        if not succeeded:
            # No hand accepted the settings: unknown, not a
            # clean empty success. (One hand applying while
            # the other has no apply_settings is normal.)
            applied["error"] = (
                "no surface hand applied the settings; "
                "settings not applied to the surface")
        return applied

    @property
    def last_vision_evidence(self) -> str:
        raw = getattr(self.desktop, "last_vision_evidence", "")
        if isinstance(raw, str):
            text = raw
        elif isinstance(raw, (bytes, bytearray)):
            text = bytes(raw).decode("utf-8", "replace")
        elif raw is None:
            text = ""
        else:
            return "[withheld]"
        try:
            from friday.secrets_text import redact
            return redact(text[:8000])[:2000]
        except Exception:  # noqa: BLE001 - withhold raw
            return "[withheld]"

    def type_text(self, element, text: str,
                  *, allow_submit_keys: bool = False) -> None:
        if not isinstance(text, str):
            raise ValueError("type_text text must be a string")
        allow_submit_keys = allow_submit_keys is True
        if self._element_hand(element) is not None:
            method = self._desktop_method("type_text")
            result = self._call_desktop(
                method, element, text,
                allow_submit_keys=allow_submit_keys) \
                if "allow_submit_keys" in _signature_params(
                    method)[0] else self._call_desktop(
                    method, element, text)
            _raise_if_explicit_failure(result, "type_text")
            return
        surface = self._require()
        params, sig_error = _signature_params(
            surface.type_text)
        if sig_error:
            self.last_signature_error = sig_error
        if "allow_submit_keys" in params:
            result = surface.type_text(
                element, text,
                allow_submit_keys=allow_submit_keys)
        elif allow_submit_keys:
            raise RuntimeError(
                "attached surface cannot type confirmed submit "
                "keys safely")
        else:
            result = surface.type_text(element, text)
        _raise_if_explicit_failure(result, "type_text")

    def press_key(self, key: str):
        if not isinstance(key, str) or not key.strip():
            raise ValueError("press_key key must be text")
        result = self._require().press_key(key)
        _raise_if_explicit_failure(result, "press_key")
        return result

    def scroll(self, direction: str = "down",
               amount: int = 3) -> None:
        if not isinstance(direction, str) \
                or direction.strip().lower() not in (
                    "down", "up", "left", "right"):
            raise ValueError(
                f"scroll direction not understood: "
                f"{direction!r}")
        if isinstance(amount, bool) or not isinstance(
                amount, int) or not 1 <= amount <= 100:
            raise ValueError(
                f"scroll amount must be an int in 1..100: "
                f"{amount!r}")
        result = self._require().scroll(
            direction.strip().lower(), amount)
        _raise_if_explicit_failure(result, "scroll")

    def screenshot(self) -> str:
        result = self._require().screenshot()
        if not isinstance(result, str) or not result.strip() \
                or _explicit_failure(result):
            raise RuntimeError(
                "screenshot surface returned no image ref; "
                "screenshot unknown, not captured")
        return result

    def _require(self):
        if self._active is None:
            raise RuntimeError("no surface attached: " + self.status())
        return self._active


@dataclass
class SurfaceResult:
    surface: Optional[Any] = None
    status: Dict[str, Any] = field(default_factory=dict)


def make_surface(settings: Optional[Dict[str, Any]] = None, *,
                 platform: Optional[str] = None,
                 browser_factory: Optional[Callable[[str], Any]] = None,
                 desktop_factory: Optional[Callable[[], Any]] = None,
                 environ: Optional[Dict[str, str]] = None
                 ) -> SurfaceResult:
    """Win32-guarded real surface. Off Windows (or deps missing)
    returns surface=None with the exact reasons -- honest failure,
    tasks queue instead of pretending."""
    settings = settings if isinstance(settings, dict) else {}
    env = environ if isinstance(environ, dict) else os.environ
    plat = platform if isinstance(platform, str) and platform \
        else sys.platform
    # Resolve the Chrome profile selection up front so status/UI
    # always label which profile JARVIS would use.
    from friday.actions.chrome_profiles import (
        devtools_active_port,
        selection_from_settings)
    selection_error = ""
    try:
        selection = selection_from_settings(settings)
        chrome_profile = selection.to_dict()
        if not isinstance(chrome_profile, dict):
            raise RuntimeError(
                "chrome profile selection is malformed")
    except Exception as exc:
        selection = None
        selection_error = _exc_note(exc)
        chrome_profile = {"mode": "unresolved",
                          "label": selection_error,
                          "is_dedicated_fallback": False,
                          "never_chromium": True}
    status: Dict[str, Any] = {
        "platform": plat, "browser": "not_attempted",
        "desktop": "not_attempted", "errors": [],
        "extension_lane": EXTENSION_LANE_NOTE,
        "extension_lane_enabled":
            settings.get("browser.extension_lane") is True,
        "chrome_profile": chrome_profile,
    }
    if plat != "win32" and browser_factory is None \
            and desktop_factory is None:
        status["browser"] = status["desktop"] = "unavailable"
        status["errors"].append(
            f"real Chrome/desktop surface needs Windows (this is "
            f"{plat}); laptop actions queue honestly")
        return SurfaceResult(None, status)

    browser = desktop = None
    # Endpoint order: explicit setting/env, then auto-connect
    # (DevToolsActivePort of the real profile), then the dedicated
    # fallback port only when that fallback was explicitly chosen.
    _explicit = settings.get("browser.cdp_endpoint")
    _explicit_corrupt = _explicit is not None and not (
        isinstance(_explicit, str) and not _explicit.strip()) \
        and not isinstance(_explicit, str)
    if not _explicit_corrupt and (
            not isinstance(_explicit, str)
            or not _explicit.strip()):
        _explicit = env.get("JARVIS_CDP_ENDPOINT", "")
        _explicit_corrupt = _explicit is not None and not (
            isinstance(_explicit, str)
            and not _explicit.strip()) \
            and not isinstance(_explicit, str)
    endpoint = _explicit.strip() \
        if isinstance(_explicit, str) else ""
    if _explicit_corrupt:
        # A corrupt explicit endpoint is unknown identity,
        # not an unset one: no env/auto/dedicated fallback
        # may attach a different Chrome under this label.
        endpoint = ""
        status["browser"] = "unavailable"
        status["errors"].append(
            "explicit CDP endpoint setting is corrupt; "
            "refusing to attach to an unverified Chrome "
            "profile")
    dedicated = selection is not None and \
        getattr(selection, "is_dedicated_fallback", None) is True

    def _valid_cdp(value, want_port=None):
        # Exact loopback shape (verify_cdp_is_real_chrome's
        # contract): http, 127.0.0.1, no credentials/query/
        # fragment/path. A matching port on another host is
        # another machine's Chrome, not the selected profile.
        from urllib.parse import urlparse
        if not isinstance(value, str) or not value \
                or any(c.isspace() or ord(c) < 32
                       for c in value):
            return False
        try:
            parsed = urlparse(value)
            port = parsed.port
        except ValueError:
            return False
        return parsed.scheme == "http" \
            and parsed.hostname == "127.0.0.1" \
            and port is not None and 1024 <= port <= 65535 \
            and (want_port is None or port == want_port) \
            and not parsed.username and not parsed.password \
            and not parsed.query and not parsed.fragment \
            and parsed.path in ("", "/")
    # Stream E/C: an explicit endpoint must prove it belongs to
    # the selected real profile (same check ChromeBridge does);
    # otherwise it could be another/dedicated profile mislabelled
    # as primary. Dedicated fallback keeps its labelled port.
    autoconnect = None
    discovery_error = ""
    try:
        if endpoint and selection is not None and not dedicated:
            _auto = devtools_active_port(
                selection.user_data_dir)
            _want = _auto.get("port") \
                if isinstance(_auto, dict) else None
            if not isinstance(_want, int) \
                    or isinstance(_want, bool) \
                    or not _valid_cdp(endpoint, _want):
                status["browser"] = "unavailable"
                status["errors"].append(
                    "explicit CDP endpoint does not match the "
                    f"auto-connect endpoint of {selection.label}; "
                    "refusing to attach to an unverified Chrome "
                    "profile (allow remote debugging at "
                    "chrome://inspect/#remote-debugging)")
                endpoint = ""
        elif endpoint and dedicated \
                and not _valid_cdp(endpoint):
            status["browser"] = "unavailable"
            status["errors"].append(
                "explicit CDP endpoint for the dedicated "
                "fallback is not an exact loopback endpoint; "
                "refusing to attach")
            endpoint = ""
        if not endpoint and selection is not None \
                and not dedicated \
                and status["browser"] != "unavailable":
            autoconnect = devtools_active_port(
                selection.user_data_dir)
            _auto_port = autoconnect.get("port") \
                if isinstance(autoconnect, dict) else None
            if isinstance(autoconnect, dict) \
                    and isinstance(_auto_port, int) \
                    and not isinstance(_auto_port, bool) \
                    and _valid_cdp(
                        autoconnect.get("endpoint"),
                        _auto_port):
                # Port and endpoint must agree: a mismatched
                # pair is another profile's Chrome, not the
                # selected one (ambiguous identity).
                endpoint = autoconnect["endpoint"]
            elif autoconnect:
                status["errors"].append(
                    "auto-connect CDP endpoint is malformed; "
                    "refusing to attach")
                autoconnect = None
    except Exception as exc:
        discovery_error = _exc_note(exc)
        endpoint = ""
        status["errors"].append(
            "Chrome endpoint discovery failed: "
            + discovery_error)
    if not endpoint and dedicated \
            and status["browser"] != "unavailable":
        endpoint = "http://127.0.0.1:9333"
    status["cdp_endpoint"] = endpoint
    status["autoconnect"] = bool(autoconnect)
    try:
        if selection is None:
            raise RuntimeError(chrome_profile["label"])
        if not endpoint:
            raise RuntimeError(
                f"no auto-connect endpoint for "
                f"{selection.label}; allow remote debugging at "
                "chrome://inspect/#remote-debugging in your real "
                "Chrome")
        if browser_factory is not None:
            browser = browser_factory(endpoint)
        else:
            from friday.human.surfaces import BrowserSurface
            browser = BrowserSurface.connect_cdp(
                endpoint, profile_label=selection.label,
                is_dedicated_fallback=dedicated)
        if not _is_surface_like(browser):
            browser = None
        status["browser"] = "attached" if browser is not None \
            else "unavailable"
        if browser is None:
            status["errors"].append(
                "real Chrome factory returned no surface")
    except Exception as exc:  # CDP not up yet is normal pre-launch
        status["browser"] = "unavailable"
        status["errors"].append(
            f"real Chrome ({chrome_profile.get('label')}): "
            f"{_exc_note(exc)} (allow auto-connect in "
            "your real Chrome, or explicitly choose the dedicated "
            "JARVIS fallback in Settings; never Chromium)")
    try:
        if desktop_factory is not None:
            desktop = desktop_factory()
        else:
            from friday.human.surfaces import (
                DesktopSurface, OcrFallback)
            def _opt_in(key):
                # Default-on toggles: only a missing value or
                # strict True enables; 1/"true"/"false" are
                # corrupt settings, never consent.
                value = settings.get(key)
                return value is None or value is True

            def _setting_str(key, limit=512):
                value = settings.get(key)
                if not isinstance(value, str):
                    return ""
                value = value.strip()
                if len(value) > limit or any(
                        ord(c) < 32 for c in value):
                    return ""
                return value

            _vision_calls = settings.get(
                "perception.vision_max_calls", 2)
            if isinstance(_vision_calls, bool) or not isinstance(
                    _vision_calls, int) \
                    or not 0 <= _vision_calls <= 20:
                _vision_calls = 2
            _profile_dir = _setting_str(
                "browser.chrome_profile_directory", 256)
            if "/" in _profile_dir or "\\" in _profile_dir \
                    or _profile_dir in (".", ".."):
                _profile_dir = ""
            _ocr = OcrFallback() if _opt_in(
                "perception.ocr_fallback") else None
            from friday.profile.store import (
                default_profiles_root)
            desktop = DesktopSurface(
                jarvis_registry_path=str(
                    default_profiles_root().parent
                    / "jarvis-created-files.json"),
                desktop_awareness_enabled=_opt_in(
                    "desktop.awareness_enabled"),
                cleanup_ledger_path=str(
                    default_profiles_root().parent
                    / "desktop-cleanup-ledger.json"),
                preferred_apps={
                    role: _setting_str(f"apps.{role}")
                    for role in ("file_manager", "browser",
                                 "media_player", "text_editor")},
                ocr_fallback=_ocr,
                vision_enabled=_opt_in(
                    "perception.vision_closed_loop"),
                vision_max_calls=_vision_calls,
                chrome_profile_directory=_profile_dir)
            # Protected roots from boot settings (crazy119):
            # apply_settings only runs on later updates, and
            # the file lanes must honour profile roots from
            # the first task, not the first settings save.
            from friday.protected_roots import (
                collect_protected_roots)
            desktop._protected_roots = collect_protected_roots(
                settings=settings)
            # agent-desktop (Apache-2.0) primary UIA substrate
            # behind executor_core; pywinauto DesktopSurface is
            # fallback + launch/media/file routines.
            from friday.human.agent_desktop import (
                AgentDesktopSurface)
            desktop = AgentDesktopSurface(desktop)
        if not _is_surface_like(desktop):
            desktop = None
        status["desktop"] = "attached" if desktop is not None \
            else "unavailable"
        if desktop is None:
            status["errors"].append(
                "desktop factory returned no surface")
    except Exception as exc:
        status["desktop"] = "unavailable"
        status["errors"].append(
            "desktop UIA: " + _exc_note(exc))
    if browser is None and desktop is None:
        return SurfaceResult(None, status)
    surface = CompositeSurface(browser, desktop)
    status["attached"] = surface.status()
    return SurfaceResult(surface, status)


# ---------------------------------------------------------- router adapter
class RouterServiceAdapter:
    """Paste-key RouterService as the planner/bridge brain.

    Implements the legacy friday/models ModelRouter surface
    (get_available_providers + async complete) on top of the slice-6
    router, so every existing caller is powered by the keys the
    user pasted in Settings -- privacy/quota/lifecycle included.
    The legacy registry (env-key NVIDIA provider) is demoted: it is
    only consulted when explicitly passed as `legacy` and the
    paste-key router has no eligible candidate."""

    def __init__(self, router_service: Any, legacy: Any = None):
        self.service = router_service
        self.legacy = legacy
        self.local_models: Dict[str, List[str]] = {}
        self.last_provider_error = ""

    # -- availability -------------------------------------------------
    def keyed_providers(self) -> List[str]:
        # Cheap: vault status only. providers_view() also runs
        # per-provider quota SQL, which made every simple answer
        # pay for a settings page.
        registry = getattr(self.service, "registry", None)
        vault = getattr(self.service, "vault", None)
        if registry is None or vault is None:
            # Compatibility with lightweight service doubles and
            # older RouterService shapes: providers_view is the
            # public contract, albeit more expensive.
            view = getattr(self.service, "providers_view", None)
            if not callable(view):
                self.last_provider_error = (
                    "no registry/vault/providers_view: "
                    "provider discovery unavailable")
                return []
            try:
                rows = view()
            except Exception as exc:
                self.last_provider_error = (
                    "providers_view failed: "
                    + _exc_note(exc))
                log.warning("%s", self.last_provider_error)
                return []
            if not isinstance(rows, (list, tuple)):
                self.last_provider_error = (
                    "providers_view returned "
                    f"{type(rows).__name__}, not a provider "
                    "list: provider discovery unavailable")
                log.warning("%s", self.last_provider_error)
                return []
            from friday.router.providers import row_keyed_chat
            # Saved-but-not-ready (unresolved endpoint
            # template, e.g. Cloudflare without account id)
            # is not keyed-ready, and embed/rerank-only
            # local is not keyed chat. Duplicate rows register
            # once; duplicates disagreeing on keyed identity
            # are ambiguous and neither match may win.
            verdicts: Dict[str, bool] = {}
            errors = []
            for row in list(rows)[:4096]:
                if not isinstance(row, dict):
                    continue
                provider_id = row.get("id")
                if not isinstance(provider_id, str) \
                        or not provider_id:
                    continue
                try:
                    keyed = bool(row_keyed_chat(row)) \
                        and not row.get("config_error")
                except Exception as exc:
                    errors.append(
                        f"{provider_id}: {_exc_note(exc)}")
                    keyed = False
                key = row.get("key")
                if isinstance(key, dict) and \
                        key.get("state") == "not_ready":
                    keyed = False
                if provider_id in verdicts \
                        and verdicts[provider_id] != keyed:
                    verdicts[provider_id] = False
                    errors.append(
                        f"{provider_id}: duplicate provider "
                        "rows disagree on keyed state")
                else:
                    verdicts[provider_id] = keyed
            self.last_provider_error = "; ".join(errors)
            return [pid for pid, keyed in verdicts.items()
                    if keyed]
        out = []
        errors = []
        try:
            specs = registry.all()
        except Exception as exc:
            self.last_provider_error = (
                "provider registry failed: "
                + _exc_note(exc))
            log.warning("%s", self.last_provider_error)
            return []
        if not isinstance(specs, (list, tuple)):
            self.last_provider_error = (
                "provider registry returned "
                f"{type(specs).__name__}, not a provider list")
            log.warning("%s", self.last_provider_error)
            return []
        verdicts: Dict[str, bool] = {}
        for spec in list(specs)[:4096]:
            provider_id = getattr(spec, "id", None)
            if not isinstance(provider_id, str) \
                    or not provider_id:
                continue
            keyed = False
            try:
                status = vault.status(provider_id)
                local_present_map = vault.local_present
                local_present = local_present_map.get(
                    provider_id) \
                    if isinstance(local_present_map, dict) \
                    else None
                state = getattr(status, "state", None)
                saved = getattr(status, "saved", None)
                if not isinstance(state, str) \
                        or not isinstance(saved, bool):
                    raise ValueError(
                        "vault status is corrupt")
                if state != "not_ready" and (
                        saved is True or state == "local"):
                    # Keyed means keyed CHAT: an embed/
                    # rerank-only registration (local or
                    # cloud) never counts, and a local
                    # provider counts only once a chat model
                    # was actually detected on it.
                    from friday.router.providers import (
                        spec_has_chat_model)
                    keyed = bool(spec_has_chat_model(spec)) \
                        and not (
                            provider_id.startswith("local-")
                            and local_present is not True)
            except Exception as exc:
                errors.append(
                    f"{provider_id}: {_exc_note(exc)}")
                keyed = False
            if provider_id in verdicts \
                    and verdicts[provider_id] != keyed:
                verdicts[provider_id] = False
                errors.append(
                    f"{provider_id}: duplicate provider "
                    "specs disagree on keyed state")
            else:
                verdicts[provider_id] = keyed
        out = [pid for pid, keyed in verdicts.items() if keyed]
        self.last_provider_error = "; ".join(errors)
        if errors:
            log.warning("provider discovery partial: %s",
                        self.last_provider_error)
        return out

    def get_available_providers(self) -> List[str]:
        # PrivacyRouter slot names ("local"/"gemini"/...) are legacy;
        # availability here means "the paste-key router can route".
        providers = self.keyed_providers()
        # Slot-name aliases only when that slot's provider is
        # actually keyed: claiming "local" with only a cloud key
        # would misroute personal work and lie in status views.
        aliases = []
        for slot in ("gemini", "cloudflare", "nvidia",
                     "openrouter", "sambanova"):
            if slot in providers:
                aliases.append(slot)
        if any(p.startswith("local-") for p in providers):
            aliases.append("local")
        return providers + [a for a in aliases if a not in providers]

    def local_chat_providers(self) -> List[str]:
        """Chat-detected local providers only."""
        return [p for p in self.keyed_providers()
                if p.startswith("local-")]

    def cloud_keyed_providers(self) -> List[str]:
        """Keyed cloud chat providers (local chat is not cloud)."""
        return [p for p in self.keyed_providers()
                if not p.startswith("local-")]

    @property
    def available(self) -> bool:
        return bool(self.keyed_providers())

    # -- completion ---------------------------------------------------
    def _prepare_request(self, prompt, *, role, sensitivity,
                         system_prompt, command, messages,
                         language, image_url, provider, model):
        """Validated (RouteRequest, messages). Corrupt shapes
        are refused here, before the router: a non-string pin
        must not silently unpin, a string/dict ``messages``
        must not reach the router as an iterable of
        characters/keys, and a blank image_url must not claim
        image modality with no image."""
        from friday.router.providers import Role, Sensitivity
        from friday.router.routing import RouteRequest
        if not isinstance(prompt, str):
            raise ValueError("prompt must be a string")
        if system_prompt is not None and \
                not isinstance(system_prompt, str):
            raise ValueError("system_prompt must be a string")
        for name, value in (("command", command),
                            ("language", language),
                            ("provider", provider),
                            ("model", model)):
            if not isinstance(value, str):
                raise ValueError(f"{name} must be a string")
        if provider.strip() != provider or \
                model.strip() != model:
            raise ValueError(
                "provider/model pin must not be blank-padded; "
                "refusing to guess the intended pin")
        if image_url is not None and (
                not isinstance(image_url, str)
                or not image_url.strip()):
            raise ValueError(
                "image_url must be a non-empty string")
        if messages is None:
            messages = []
            if system_prompt:
                messages.append({"role": "system",
                                 "content": system_prompt})
            if image_url:
                # The image actually travels: content parts plus
                # image modality so routing only picks vision-
                # capable free/local models.  (Previously
                # image_url was swallowed by **kwargs and vision
                # calls silently sent text only.)
                messages.append({"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url",
                     "image_url": {"url": image_url}}]})
            else:
                messages.append({"role": "user",
                                 "content": prompt})
        elif isinstance(messages, (list, tuple)):
            if not all(isinstance(m, dict) for m in messages):
                raise ValueError(
                    "messages must be a list of message dicts")
            if prompt:
                # Two user-turn sources: dropping one (or
                # sending both) would misstate what was
                # asked. Refuse the ambiguity.
                raise ValueError(
                    "prompt and messages are both set; "
                    "refusing to guess the user turn")
            # Snapshot before the sensitivity scan: caller
            # mutation after validation must not swap
            # unscanned content into a public request.
            import copy as _copy
            try:
                messages = _copy.deepcopy(list(messages))
            except Exception as exc:
                raise ValueError(
                    "messages could not be snapshotted: "
                    + _exc_note(exc))
            if system_prompt:
                # Honoured, not silently dropped beside an
                # explicit message list.
                messages.insert(0, {"role": "system",
                                    "content": system_prompt})
            if image_url:
                messages.append({"role": "user", "content": [
                    {"type": "image_url",
                     "image_url": {"url": image_url}}]})
        else:
            raise ValueError(
                "messages must be a list of message dicts")
        sensitivity = upgrade_sensitivity(sensitivity, messages)
        request = RouteRequest(
            role=Role(role),
            sensitivity=Sensitivity(sensitivity),
            command=command,
            modalities=("text", "image") if image_url
            else ("text",),
            language=language,
            pinned_provider=provider,
            pinned_model=model)
        return request, messages

    def complete_text(self, prompt: str = "", *,
                      role: str = "executor",
                      sensitivity: str = "personal",
                      system_prompt: Optional[str] = None,
                      command: str = "",
                      messages: Optional[list] = None,
                      language: str = "",
                      image_url: Optional[str] = None,
                      provider: str = "",
                      model: str = "") -> Any:
        request, messages = self._prepare_request(
            prompt, role=role, sensitivity=sensitivity,
            system_prompt=system_prompt, command=command,
            messages=messages, language=language,
            image_url=image_url, provider=provider, model=model)
        return self.service.router.execute(request, messages)

    def complete_text_stream(self, prompt: str = "", *,
                             role: str = "executor",
                             sensitivity: str = "personal",
                             system_prompt: Optional[str] = None,
                             messages: Optional[list] = None,
                             language: str = "",
                             provider: str = "",
                             model: str = ""):
        # Validate eagerly: a corrupt request must fail at
        # call time, not whenever the caller first iterates.
        request, messages = self._prepare_request(
            prompt, role=role, sensitivity=sensitivity,
            system_prompt=system_prompt, command="",
            messages=messages, language=language,
            image_url=None, provider=provider, model=model)
        return self.service.router.execute_stream(
            request, messages)

    async def complete(self, prompt: str, *, capability: Any = None,
                       provider: Optional[str] = None,
                       model: Optional[str] = None,
                       max_tokens: int = 1024,
                       temperature: float = 0.7,
                       system_prompt: Optional[str] = None,
                       sensitivity: str = "personal",
                       **kwargs: Any):
        """Legacy ModelRouter.complete shape -> ModelResponse."""
        from friday.models.router import ModelResponse
        role = _role_for_capability(capability)
        # provider/model are an explicit pin (brain.* settings
        # via PrivacyRouter): honoured strictly by the router,
        # never silently ignored or substituted. None means
        # unpinned; anything else corrupt is refused by
        # complete_text validation.
        result = self.complete_text(
            prompt, role=role, sensitivity=sensitivity,
            system_prompt=system_prompt,
            image_url=kwargs.get("image_url"),
            provider="" if provider is None else provider,
            model="" if model is None else model)
        if _result_ok_text(result):
            return ModelResponse(
                text=result.text,
                model_used=result.model
                if isinstance(getattr(result, "model", None),
                              str) else "",
                provider=result.provider
                if isinstance(getattr(result, "provider", None),
                              str) else "",
                tokens_used=max(1, len(result.text) // 4))
        # Legacy fallback is a direct provider lane with no
        # privacy routing: public sensitivity only, never an
        # image.  Personal prompts that the paste-key router
        # refused (e.g. NVIDIA hard block) must fail honestly,
        # not leak to the legacy provider. The system prompt
        # travels to the legacy lane too, so it is scanned
        # as user content for this decision (the router's
        # non-system scan does not cover a direct lane).
        legacy_scan = [{"role": "user", "content": prompt}]
        if system_prompt:
            legacy_scan.append(
                {"role": "user", "content": system_prompt})
        legacy_providers = []
        if self.legacy is not None:
            getter = getattr(self.legacy,
                             "get_available_providers", None)
            if callable(getter):
                try:
                    found = getter()
                except Exception:
                    found = []
                if isinstance(found, (list, tuple)):
                    legacy_providers = [
                        item for item in found
                        if isinstance(item, str) and item]
        if upgrade_sensitivity(sensitivity, legacy_scan) \
                == "public" and not provider and not model \
                and not kwargs.get("image_url") \
                and legacy_providers:
            if isinstance(max_tokens, bool) or not isinstance(
                    max_tokens, int) \
                    or not 1 <= max_tokens <= 1_000_000:
                raise ValueError(
                    "max_tokens must be an int in 1..1000000")
            if isinstance(temperature, bool) or not isinstance(
                    temperature, (int, float)) \
                    or not math.isfinite(float(temperature)) \
                    or not 0 <= float(temperature) <= 2:
                raise ValueError(
                    "temperature must be finite in 0..2")
            legacy_result = await self.legacy.complete(
                prompt, capability=capability, provider=provider,
                model=model, max_tokens=max_tokens,
                temperature=temperature,
                system_prompt=system_prompt, **kwargs)
            if isinstance(legacy_result, str) \
                    and legacy_result.strip():
                return legacy_result
            legacy_text = getattr(legacy_result, "text", None)
            # A present verdict field must say yes strictly:
            # ok="false"/0, success/done/complete saying no,
            # an error, or a failed status beside text is
            # not a usable answer.
            verdict_bad = bool(
                getattr(legacy_result, "error", None)
                or getattr(legacy_result, "error_kind", None))
            for key in ("ok", "success", "done", "complete",
                        "completed"):
                if hasattr(legacy_result, key):
                    flag = getattr(legacy_result, key)
                    if not callable(flag) and flag is not True:
                        verdict_bad = True
            if hasattr(legacy_result, "status"):
                status = getattr(legacy_result, "status")
                if not callable(status) \
                        and _status_failure(status):
                    verdict_bad = True
            if not isinstance(legacy_text, str) \
                    or not legacy_text.strip() or verdict_bad:
                raise RuntimeError(
                    "legacy provider returned no usable answer")
            return legacy_result
        raise RuntimeError(_bounded_detail(
            getattr(result, "detail", ""),
            "no eligible paste-key provider; "
            "paste a free key in the Model providers section "
            "(or start a local model)"))

    def llm_callable(self) -> Callable[[str], str]:
        """Sync callable for bridge legacy slot (now router-backed)."""
        def call(prompt: str) -> str:
            result = self.complete_text(prompt, role="executor",
                                        sensitivity="personal")
            if _result_ok_text(result):
                return result.text
            detail = _bounded_detail(
                getattr(result, "detail", ""),
                "paste a free provider key in Settings")
            return "[no model] " + detail
        return call


class RouterVisionProvider:
    """Free/local vision verdicts for the vision closed loop.

    Callable (prompt, image_path) -> model text.  Routes through
    the paste-key router with role=vision, personal sensitivity
    and image modality, so only free-tier/local vision models in
    the registry are eligible; an OpenRouter answer from a
    non-:free model is rejected outright.  The image is the
    already-cropped, already-redacted target region -- this
    provider never widens it.  Downscaled to bound payload/
    latency; coordinates are not requested, identity/kind/modal
    judgement is, so downscaling cannot misplace a click.
    """

    def __init__(self, adapter_getter, *,
                 max_dim: int = 1280):
        self._adapter_getter = adapter_getter
        self._max_dim = self._sanitize_max_dim(max_dim)
        self.last_provider = ""
        self.last_model = ""
        self.last_data_url_error = ""

    @staticmethod
    def _sanitize_max_dim(value) -> int:
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError):
            numeric = float("nan")
        if isinstance(value, bool) or not isinstance(
                value, (int, float)) \
                or not math.isfinite(numeric):
            numeric = 1280.0
        return max(16, min(int(numeric), 4096))

    def __call__(self, prompt: str, image_path: str) -> str:
        if not callable(self._adapter_getter):
            raise RuntimeError("model router not attached yet")
        adapter = self._adapter_getter()
        if adapter is None or not callable(
                getattr(adapter, "complete_text", None)):
            raise RuntimeError("model router not attached yet")
        image_url = self._data_url(image_path)
        result = adapter.complete_text(
            prompt, role="vision", sensitivity="personal",
            image_url=image_url)
        provider = getattr(result, "provider", "")
        model = getattr(result, "model", "")
        self.last_provider = _clean_label(provider)[:128]
        self.last_model = _clean_label(model)[:256]
        if _result_ok_text(result) and (
                not isinstance(provider, str)
                or not provider.strip()
                or not isinstance(model, str)
                or not model.strip()):
            # No proven provider/model identity: the free/
            # local lane cannot be verified, and a corrupt
            # provider field must not bypass the OpenRouter
            # :free check below.
            raise RuntimeError(
                "vision result has no proven provider/model "
                "identity; refusing unverified vision answer")
        if "openrouter" in self.last_provider.strip().lower() \
                and not self.last_model.strip().endswith(":free"):
            raise RuntimeError(
                "refusing non-free OpenRouter vision model "
                f"{self.last_model!r}")
        if not _result_ok_text(result):
            raise RuntimeError(_bounded_detail(
                getattr(result, "detail", ""),
                "no free/local vision model available"))
        return result.text

    def _data_url(self, image_path: str) -> str:
        # Revalidate after construction: a mutated _max_dim
        # must not leak corrupt arithmetic into the resize.
        self._max_dim = self._sanitize_max_dim(self._max_dim)
        if not isinstance(image_path, str) \
                or not image_path.strip():
            raise ValueError("image_path must be a path string")
        import base64
        try:
            from PIL import Image
            import io
            with Image.open(image_path) as img:
                img = img.convert("RGB")
                if max(img.width, img.height) > self._max_dim:
                    ratio = self._max_dim / max(img.width,
                                                img.height)
                    img = img.resize(
                        (max(1, int(img.width * ratio)),
                         max(1, int(img.height * ratio))))
                buffer = io.BytesIO()
                img.save(buffer, format="JPEG", quality=82)
                data = buffer.getvalue()
            return ("data:image/jpeg;base64,"
                    + base64.b64encode(data).decode("ascii"))
        except ImportError as exc:
            self.last_data_url_error = (
                "PIL unavailable, raw image sent: "
                + _exc_note(exc))
            from friday.bounded_io import read_bytes_capped
            data = read_bytes_capped(image_path, 20_000_000)
            if data.startswith(b"\x89PNG"):
                mime = "image/png"
            elif data.startswith(b"\xff\xd8"):
                mime = "image/jpeg"
            elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                mime = "image/webp"
            else:
                raise RuntimeError(
                    "image format unknown without PIL; "
                    "refusing to mislabel it as PNG")
            return (f"data:{mime};base64,"
                    + base64.b64encode(data).decode("ascii"))

def _role_for_capability(capability: Any) -> str:
    name = str(getattr(capability, "value", capability) or "").lower()
    if name in ("reasoning", "planning", "planner"):
        return "planner"
    if name in ("coding", "code"):
        return "coder"
    if name in ("vision",):
        return "vision"
    if name in ("embedding", "embeddings"):
        return "embeddings"
    if name in ("classification", "classifier"):
        return "classifier"
    return "executor"


# ---------------------------------------------------------- local models
LOCAL_TIERS = [
    # (min_ram_gb, ollama/llama.cpp model, context, note)
    (32, "qwen3.8:27b", 32768, "coding-strong; gemma4:26b alt"),
    (24, "gemma4:26b", 32768, "MoE memory = total params"),
    (16, "qwen3.5:9b", 16384, "vision+tools; gemma4:12b alt"),
    (8, "qwen3.5:4b", 8192, "gemma4 E4B tight alternative"),
    (0, "qwen3.5:4b", 4096, "smallest tier; expect slow"),
]
EMBEDDING_TIERS = ("embeddinggemma-2", "qwen3-embedding",
                   "bge-m3")
# Family substrings in EMBEDDING_TIERS preference order: the
# embeddinggemma-2 tier must also match serving ids such as
# "embeddinggemma:latest"/"-300m", and bge-m3 has no "embed"
# in its id at all (the old substring-only pick missed it).
EMBEDDING_FAMILIES = ("embeddinggemma", "qwen3-embedding",
                      "bge-m3")
RERANKER = "qwen3-reranker"
_LOCAL_PROVIDER_ORDER = ("local-llamacpp", "local-ollama")


# Panel probe thread and POST /router/local/probe can probe at once;
# serialize the whole detect so register/present/preference
# from a slower older probe can never overwrite a newer one.
# RLock: an opener/preference callback re-entering detect on
# the same thread must not deadlock itself.
# Audit-probe23: identical concurrent detects (same service,
# opener and timeout -- the boot probe racing the probe endpoint)
# coalesce onto the one in-flight probe instead of queueing
# a second full probe behind it; distinct probes still
# serialize on the execution lock, and a waiter that outlives
# the bounded probe window gets an honest probing result
# rather than starting an interleaving probe or claiming
# no local model.
_DETECT_LOCAL_LOCK = threading.RLock()
_DETECT_INFLIGHT_LOCK = threading.Lock()
_DETECT_INFLIGHT: Dict[tuple, dict] = {}
_LOCAL_MAX_MODELS = 256
_LOCAL_MAX_ROWS = 4096
_LOCAL_MAX_ID_LEN = 256
_LOCAL_MAX_BODY_BYTES = 2_000_000
# Conservative when the catalogue says nothing: Ollama's own
# default context is 4K and small local models are common, so
# claiming 32K/vision/tools for every id misroutes real work.
_LOCAL_DEFAULT_CONTEXT = 8192
_LOCAL_DEFAULT_TIMEOUT_S = 1.5
_LOCAL_MAX_TIMEOUT_S = 10.0
# Ollama /api/show enrichment bounds: at most this many chat
# candidates per detect, each body capped, and the whole
# enrichment phase deadline-bounded so the detect lock is
# never held unboundedly by a slow/hanging show endpoint.
_SHOW_MAX_MODELS = 32
_SHOW_MAX_BODY_BYTES = 1_000_000
_SHOW_MAX_TOTAL_S = 6.0
_SHOW_KNOWN_CAPABILITIES = frozenset({
    "completion", "chat", "generate", "tools", "vision",
    "thinking", "embedding", "embeddings", "insert"})
_VISION_ID_RE = re.compile(
    r"(?:^|[-_/.:])vlm?(?:$|[-_/.:0-9])"
    r"|vision|llava|moondream|pixtral|internvl|smolvlm"
    r"|mllama|multimodal|minicpm-v")


def _clean_model_id(value: Any) -> Optional[str]:
    """A usable catalogue model id, or None. Non-strings are
    never stringified into phantom models ('True', \"['x']\");
    whitespace is trimmed so preference pinning can match;
    control characters, URL delimiters and path-traversal
    segments are refused (ids reach logs, panels and
    /models/{id} probe paths)."""
    if not isinstance(value, str):
        return None
    mid = value.strip()
    if not mid or len(mid) > _LOCAL_MAX_ID_LEN:
        return None
    if any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in mid):
        return None
    if "\\" in mid or "?" in mid or "#" in mid:
        return None
    if any(part in (".", "..") for part in mid.split("/")):
        return None
    return mid


def _row_model_id(row: Any):
    """(model_id, row_dict_or_None) from one catalogue row:
    a bare string, or a dict's id/name/model field (OpenAI
    shape uses id, Ollama native shape uses name/model)."""
    if isinstance(row, str):
        return _clean_model_id(row), None
    if isinstance(row, dict):
        found = []
        for field_name in ("id", "name", "model"):
            mid = _clean_model_id(row.get(field_name))
            if mid is not None and mid not in found:
                found.append(mid)
        if len(found) == 1:
            return found[0], row
        # id/name/model disagreeing is ambiguous identity:
        # first-match must not register a guessed model.
    return None, None


def _sanitize_timeout(value: Any) -> float:
    """Probe timeout that can never hang the panel thread or
    the detect lock: NaN/inf/negative/non-numeric fall back
    to the default, huge values are capped."""
    if isinstance(value, bool) or value is None:
        return _LOCAL_DEFAULT_TIMEOUT_S
    try:
        timeout = float(value)
    except (TypeError, ValueError, OverflowError):
        return _LOCAL_DEFAULT_TIMEOUT_S
    if not math.isfinite(timeout) or timeout <= 0:
        return _LOCAL_DEFAULT_TIMEOUT_S
    return min(max(timeout, 0.05), _LOCAL_MAX_TIMEOUT_S)


def _loopback_base_url(value: Any) -> Optional[str]:
    """Normalized loopback base URL, or None. Local means
    this machine: a catalogue/registry override pointing
    anywhere else must never receive personal/secret work
    or memory text under a 'local' label."""
    if not isinstance(value, str):
        return None
    base = value.strip()
    if not base or any(c.isspace() or ord(c) < 32
                       for c in base):
        return None
    from urllib.parse import urlparse
    try:
        parsed = urlparse(base)
        _port = parsed.port  # raises on a malformed port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") \
            or not parsed.hostname \
            or parsed.username or parsed.password \
            or parsed.query or parsed.fragment:
        return None
    if "\\" in base:
        return None
    from urllib.parse import unquote as _unquote
    for part in parsed.path.split("/"):
        decoded = part
        for _ in range(3):
            nxt = _unquote(decoded)
            if nxt == decoded:
                break
            decoded = nxt
        # Encoded traversal (%2e%2e, ..%2f) is traversal:
        # the server may normalise it off the catalogue
        # root even though the literal path looks clean.
        if decoded in (".", "..") or "/" in decoded \
                or "\\" in decoded:
            return None
    host = parsed.hostname.lower().rstrip(".")
    if host != "localhost":
        import ipaddress
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return None
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            ip = mapped
        if not ip.is_loopback:
            return None
    return base.rstrip("/")


def _parse_local_catalogue(body: Any):
    """(entries [(id, row)], notes, error) from a catalogue
    body. Malformed shapes are a typed error or ignored
    rows, never a crash and never phantom models."""
    if isinstance(body, (dict, list)):
        payload = body
    elif isinstance(body, (bytes, bytearray)):
        if len(body) > _LOCAL_MAX_BODY_BYTES:
            return [], [], "catalogue body too large"
        text = bytes(body).decode("utf-8-sig", "replace")
        payload = _catalogue_json(text)
        if isinstance(payload, str):
            return [], [], payload
    elif isinstance(body, str):
        if len(body) > _LOCAL_MAX_BODY_BYTES:
            return [], [], "catalogue body too large"
        payload = _catalogue_json(body.lstrip("\ufeff"))
        if isinstance(payload, str):
            return [], [], payload
    else:
        return [], [], ("malformed catalogue: body is "
                        f"{type(body).__name__}, not JSON text")
    notes: List[str] = []
    if isinstance(payload, dict) and (
            payload.get("error")
            or ("ok" in payload and payload["ok"] is not True)
            or ("success" in payload
                and payload["success"] is not True)):
        # An error beside a model list is a failed
        # catalogue, not a complete one to register.
        return [], notes, ("malformed catalogue: error "
                           "reported beside model list")
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = None
        for key in ("data", "models"):
            if key not in payload:
                continue
            if isinstance(payload[key], list):
                if payload[key]:
                    rows = payload[key]
                    break
                if rows is None:
                    rows = payload[key]  # empty; a later
                    # non-empty field still wins
                continue
            notes.append(f"ignored malformed '{key}' field "
                         "(not a list)")
        if rows is None:
            return [], notes, ("malformed catalogue: no "
                               "'data'/'models' model list")
    else:
        return [], notes, ("malformed catalogue: expected an "
                           "object or list of models")
    entries = []
    seen = set()
    ignored = 0
    truncated = False
    for index, row in enumerate(rows):
        if index >= _LOCAL_MAX_ROWS:
            truncated = True
            break
        mid, row_dict = _row_model_id(row)
        if mid is None:
            ignored += 1
            continue
        if mid in seen:
            continue  # duplicates register once, order kept
        if len(entries) >= _LOCAL_MAX_MODELS:
            truncated = True
            break
        seen.add(mid)
        entries.append((mid, row_dict))
    if ignored:
        notes.append(f"ignored {ignored} malformed "
                     "catalogue row(s)")
    if truncated:
        notes.append("catalogue truncated at "
                     f"{_LOCAL_MAX_MODELS} models")
    return entries, notes, None


def _strict_json(text: str):
    """Parsed JSON refusing duplicate keys (ambiguous
    identity: last-match must not win) and the non-JSON
    NaN/Infinity constants Python otherwise accepts."""
    def _no_duplicates(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(
                    f"duplicate JSON key: {key!r}")
            out[key] = value
        return out

    def _no_constants(value):
        raise ValueError(f"non-JSON constant: {value}")

    return json.loads(
        text, object_pairs_hook=_no_duplicates,
        parse_constant=_no_constants)


def _catalogue_json(text: str):
    """Parsed JSON, or an error string."""
    try:
        return _strict_json(text)
    except (ValueError, RecursionError) as exc:
        return "malformed catalogue JSON: " + _exc_note(exc)


def _validate_opener_result(raw: Any):
    """(status:int, body) from an opener, or ValueError.
    The opener is injectable, so its return shape is data,
    not a promise: a string/dict/3-tuple/status-as-text
    must not crash the probe or read as HTTP 200."""
    if not isinstance(raw, (tuple, list)) or len(raw) != 2:
        raise ValueError(
            "malformed catalogue response: opener returned "
            f"{type(raw).__name__}, not (status, body)")
    status, body = raw
    if isinstance(status, bool):
        raise ValueError("malformed catalogue response: "
                         "status is not an HTTP code")
    if isinstance(status, float) and status.is_integer():
        status = int(status)
    elif isinstance(status, str) and status.strip().isdigit():
        status = int(status.strip())
    if not isinstance(status, int) or not 100 <= status <= 599:
        raise ValueError("malformed catalogue response: "
                         f"status {status!r} is not an HTTP code")
    return status, body


def _fetch_local_catalogue(base: str, timeout_s: float):
    """Real loopback GET /models: (status, body_text).

    Pinned fetch with allow_loopback: localhost pins to
    127.0.0.1 without DNS (a poisoned hosts entry cannot take
    the "local" probe off-box), redirects are not followed
    (a 3xx returns as its status and degrades), and no proxy
    environment is consulted by construction."""
    from friday.safety.web_fetch import FetchError, pinned_fetch
    try:
        result = pinned_fetch(
            "GET", base + "/models", timeout=timeout_s,
            max_bytes=_LOCAL_MAX_BODY_BYTES, allow_loopback=True,
            max_redirects=0)
    except (FetchError, ValueError, OSError):
        return 0, ""
    if result.status != 200:
        return result.status, ""
    return result.status, result.body.decode("utf-8", "replace")


def _ollama_show_url(base: Any) -> Optional[str]:
    """POST /api/show URL for a validated loopback Ollama
    base, or None. The catalogue base is the OpenAI-compat
    root (``.../v1``); the native show endpoint lives beside
    it, on the exact same origin -- scheme, host and port
    are copied from the validated base, never from model
    ids or response data, so enrichment cannot be steered
    off this machine."""
    clean = _loopback_base_url(base)
    if clean is None:
        return None
    from urllib.parse import urlparse
    parsed = urlparse(clean)
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-len("/v1")]
    url = f"{parsed.scheme}://{parsed.netloc}{path}/api/show"
    # Defense in depth: the derived URL must itself pass
    # the loopback gate and keep the base's exact origin.
    if _loopback_base_url(url) is None \
            or urlparse(url).netloc != parsed.netloc \
            or urlparse(url).scheme != parsed.scheme:
        return None
    return url


def _fetch_ollama_show(url: str, payload: dict,
                       timeout_s: float):
    """Real loopback POST /api/show: (status, body_text).

    Same pinned no-redirect lane as the catalogue probe. The
    model id travels in the JSON body, never in the URL, so ids
    with spaces or other URL-hostile characters cannot reshape
    the request."""
    from friday.safety.web_fetch import FetchError, pinned_fetch
    try:
        result = pinned_fetch(
            "POST", url,
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload).encode("utf-8"),
            timeout=timeout_s,
            # cap+1 so an oversized body is detected and
            # degraded, not silently truncated into a parse.
            max_bytes=_SHOW_MAX_BODY_BYTES + 1,
            allow_loopback=True, max_redirects=0)
    except (FetchError, ValueError, OSError):
        return 0, ""
    if result.status != 200:
        return result.status, ""
    return result.status, result.body.decode("utf-8", "replace")


def _sane_context_value(value: Any) -> Optional[int]:
    """A context-window claim worth trusting, or None.
    Booleans, NaN/inf, non-integral floats and out-of-range
    values (including absurd architecture claims) are not
    context windows; digit strings are accepted because
    some catalogues serialize numbers that way."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        # Bound before int(): a 5000-digit claim must be
        # refused, not crash on the int-string limit.
        if not text.isdigit() or len(text) > 10:
            return None
        value = int(text)
    if isinstance(value, float):
        if not math.isfinite(value) \
                or not value.is_integer() \
                or not 128 <= value <= 2_097_152:
            return None
        value = int(value)
    if isinstance(value, int) \
            and 128 <= value <= 2_097_152:
        return value
    return None


def _show_context(payload: dict) -> Optional[int]:
    """Served context from a /api/show body, or None.

    ``parameters.num_ctx`` is the configured runtime window
    and wins over the architecture maximum in
    ``model_info`` (``*.context_length``): claiming the
    architecture max while Ollama serves a smaller num_ctx
    would misroute long prompts into silent truncation.
    When both are sane the claim is capped at the
    architecture max. Insane values are ignored, never
    clamped into a fabricated window."""
    arch = None
    model_info = payload.get("model_info")
    if isinstance(model_info, dict):
        sane = []
        for index, key in enumerate(model_info):
            if index >= 256:
                break
            if isinstance(key, str) and (
                    key == "context_length"
                    or key.endswith(".context_length")):
                value = _sane_context_value(model_info[key])
                if value is not None:
                    sane.append(value)
        if sane:
            arch = min(sane)  # disagreeing keys: conservative
    num_ctx = None
    parameters = payload.get("parameters")
    if isinstance(parameters, dict):
        num_ctx = _sane_context_value(parameters.get("num_ctx"))
    elif isinstance(parameters, str):
        # Real shape: "num_ctx                        4096"
        # lines. Bounded scan; other parameters are ignored.
        for line in parameters[:65536].splitlines()[:256]:
            parts = line.replace("=", " ").split()
            if len(parts) >= 2 and parts[0] == "num_ctx":
                num_ctx = _sane_context_value(parts[1])
                break
    if num_ctx is not None:
        return min(num_ctx, arch) if arch else num_ctx
    if arch is not None:
        return arch
    details = payload.get("details")
    for source in (payload, details):
        if isinstance(source, dict):
            for key in ("context_length", "num_ctx",
                        "max_context_length"):
                value = _sane_context_value(source.get(key))
                if value is not None:
                    return value
    return None


def _parse_ollama_show(body: Any) -> Optional[dict]:
    """Evidence dict from a /api/show body, or None when
    the body is malformed/oversized (degrade to catalogue
    defaults). A well-formed body with no usable evidence
    returns all-None evidence, which is not a failure.

    Evidence keys: tools/vision (True/False only when a
    recognised capability list is present -- an exhaustive
    list omitting them is evidence against, matching
    catalogue semantics; junk-only lists are no evidence),
    context (sane int or None), embedding_only (caps claim
    embedding and no chat capability). Nothing here can
    promote an embed/rerank model to chat: enrichment only
    ever queries pre-classified chat candidates, and
    embedding_only only demotes."""
    if isinstance(body, dict):
        payload = body
    elif isinstance(body, (bytes, bytearray, str)):
        if len(body) > _SHOW_MAX_BODY_BYTES:
            return None
        text = bytes(body).decode("utf-8-sig", "replace") \
            if isinstance(body, (bytes, bytearray)) \
            else body.lstrip("\ufeff")
        try:
            payload = _strict_json(text)
        except (ValueError, RecursionError):
            return None
    else:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("error") or (
            "ok" in payload and payload["ok"] is not True):
        # Evidence from an error response is not evidence.
        return None
    evidence: Dict[str, Any] = {
        "tools": None, "vision": None, "context": None,
        "embedding_only": False}
    caps_raw = payload.get("capabilities")
    if isinstance(caps_raw, (list, tuple)):
        truncated = len(caps_raw) > 1024
        caps = {v.strip().lower() for v in caps_raw[:1024]
                if isinstance(v, str) and 0 < len(v.strip()) <= 64}
        if caps & _SHOW_KNOWN_CAPABILITIES:
            if truncated:
                # Absence past the scan cap is unknown, not
                # evidence against: only positive claims
                # survive a truncated capability list.
                evidence["tools"] = True \
                    if "tools" in caps else None
                evidence["vision"] = True \
                    if "vision" in caps else None
                evidence["embedding_only"] = False
            else:
                evidence["tools"] = "tools" in caps
                evidence["vision"] = "vision" in caps
                evidence["embedding_only"] = bool(
                    caps & {"embedding", "embeddings"}) and not (
                    caps & {"completion", "chat", "generate",
                            "tools", "vision", "thinking",
                            "insert"})
    evidence["context"] = _show_context(payload)
    return evidence


def _enrich_ollama_entries(base: str, entries: list,
                           timeout: float,
                           show_opener: Callable,
                           clock: Callable[[], float]
                           = time.monotonic):
    """(evidence {model_id: evidence}, notes) from bounded
    /api/show queries for chat candidates only.

    Embed/rerank-classified ids are never queried, so their
    classification is preserved even if a show response
    would claim completion: kind promotion is not an
    evidence upgrade this phase makes (bge-m3 and reranker
    invariants likewise stand). One bad/slow/malformed
    model degrades that model to catalogue defaults and
    never kills detection; count cap and total deadline
    bound how long the detect lock can be held here.
    Duplicate ids share one query via the cache."""
    notes: List[str] = []
    evidence: Dict[str, dict] = {}
    url = _ollama_show_url(base)
    if url is None:
        return evidence, ["ollama /api/show skipped: "
                          "endpoint is not loopback"]
    candidates = []
    seen_ids = set()
    if not isinstance(entries, (list, tuple)):
        return evidence, ["ollama /api/show skipped: "
                          "catalogue entries malformed"]
    for entry in list(entries)[:_LOCAL_MAX_ROWS]:
        if not isinstance(entry, (list, tuple)) \
                or len(entry) != 2 \
                or not isinstance(entry[0], str):
            continue
        mid, row = entry
        if mid in seen_ids:
            continue  # duplicates share one show query
        seen_ids.add(mid)
        if _model_kind(mid, row) in ("chat", "both"):
            candidates.append(mid)
    if len(candidates) > _SHOW_MAX_MODELS:
        notes.append(
            "ollama /api/show enrichment capped at "
            f"{_SHOW_MAX_MODELS} models; the rest keep "
            "catalogue defaults")
        candidates = candidates[:_SHOW_MAX_MODELS]
    budget = min(_SHOW_MAX_TOTAL_S, 2.0 * timeout)
    start = clock()
    degraded = 0
    skipped_deadline = 0
    cache: Dict[str, Optional[dict]] = {}
    for mid in candidates:
        if mid in cache:
            if cache[mid] is not None:
                evidence[mid] = cache[mid]
            continue
        remaining = budget - (clock() - start)
        if remaining <= 0:
            skipped_deadline += 1
            continue
        try:
            raw = show_opener(url, {"model": mid},
                              min(timeout, remaining))
            status, body = _validate_opener_result(raw)
            parsed = _parse_ollama_show(body) \
                if status == 200 else None
        except Exception:
            parsed = None
        cache[mid] = parsed
        if parsed is None:
            degraded += 1
        else:
            evidence[mid] = parsed
    if degraded:
        notes.append(
            f"ollama /api/show unavailable for {degraded} "
            "model(s); catalogue defaults kept")
    if skipped_deadline:
        notes.append(
            "ollama /api/show deadline reached; "
            f"{skipped_deadline} model(s) keep catalogue "
            "defaults")
    return evidence, notes


def local_chat_available(local_models: Any) -> bool:
    """Chat availability from panel local-model state.

    Only a completed probe (status ready, or a bare detect
    result) that found a chat model counts. Probing /
    not_probed / error is unknown, detected embedding or
    reranker ids are not chat, and a detected-id map with no
    chat flag is unknown rather than fabricated available."""
    if not isinstance(local_models, dict):
        return False
    raw_status = local_models.get("status")
    if raw_status is not None \
            and not isinstance(raw_status, str):
        return False  # corrupt status is unknown, not ready
    status = raw_status.strip().lower() \
        if isinstance(raw_status, str) else ""
    if status in ("probing", "error", "not_probed"):
        return False
    if status and status != "ready":
        return False
    if local_models.get("error"):
        # A probe-level error beside a ready/chat claim is
        # unknown, not available. (Per-provider ``errors``
        # beside a chat model on the other provider is a
        # completed probe and stays available.)
        return False
    if "available" in local_models \
            and local_models["available"] is not True \
            and local_models.get("chat_available") is True:
        return False  # contradictory availability claims
    return local_models.get("chat_available") is True


def detect_local_models(router_service: Any, *,
                        opener: Optional[Callable] = None,
                        show_opener: Optional[Callable] = None,
                        timeout_s: float = 1.5) -> dict:
    """Probe llama.cpp/Ollama /v1/models; register real model
    ids into the registry (replacing generic local
    placeholders). Offline/absent is a normal honest state,
    never an error.

    Ollama chat candidates are then enriched from the
    native POST /api/show capability metadata (bounded
    count/deadline/body; see _enrich_ollama_entries), so
    tools/vision/context claims rest on per-model evidence
    instead of conservative defaults. Enrichment is
    optional and degrading: any failure keeps catalogue
    defaults and never fails detection. Transport seams:
    with no injected opener the real loopback fetchers run;
    an injected catalogue ``opener`` without a
    ``show_opener(url, payload, timeout)`` means no show
    transport exists, so enrichment is skipped rather than
    guessing a POST shape onto a GET opener. llama.cpp is
    never show-queried.

    Result shape: detected {provider: [ids]} keeps every
    usable id (chat, embedding and reranker alike, so the
    memory embedder/reranker attach can find theirs);
    available/chat_available mean a chat-capable model is
    registered -- an embed-only or rerank-only endpoint is
    detected but is not chat availability, and its seed
    placeholders are cleared either way. A failed/empty/
    malformed re-probe also clears the provider's previous
    registration so stale models never linger as truth.

    Concurrent identical detects coalesce to the in-flight
    result (marked ``coalesced`` on the waiter's copy); a
    detect started after the previous one finished always
    probes fresh. Until a probe completes, local chat is
    unknown: seed placeholders never route secret/personal
    work (phantom-local refusal is unchanged)."""
    timeout = _sanitize_timeout(timeout_s)
    # ids are safe keys here: the leader frame holds the
    # service/opener alive for the whole flight, so an id
    # cannot be reused by a different object mid-flight.
    key = (id(router_service),
           id(opener) if opener is not None else None,
           id(show_opener) if show_opener is not None else None,
           timeout)
    owner = threading.get_ident()
    with _DETECT_INFLIGHT_LOCK:
        flight = _DETECT_INFLIGHT.get(key)
        if flight is not None and flight["owner"] == owner:
            flight = None
            reentrant = True
        elif flight is None:
            flight = {"owner": owner,
                      "event": threading.Event(),
                      "result": None, "error": None}
            _DETECT_INFLIGHT[key] = flight
            reentrant = False
            leader = True
        else:
            reentrant = False
            leader = False
    if reentrant:
        with _DETECT_LOCAL_LOCK:
            return _detect_local_models(router_service, opener,
                                        show_opener, timeout)
    def probing_result():
        return {"status": "probing", "detected": {},
                "errors": {"detect": "local model probe "
                           "still in progress; local chat "
                           "availability unknown"},
                "notes": {}, "available": False,
                "chat_available": False,
                "embedding_available": False,
                "reranker_available": False,
                "local_preference": None,
                "in_progress": True, "coalesced": False}

    if not leader:
        # Bounded wait: two provider probes at the sanitized
        # timeout, the bounded Ollama show budget
        # (min(6s, 2x timeout)), plus registration grace.
        # Past that the
        # leader is stuck beyond its own probe bounds; say
        # probing/unknown instead of waiting unbounded,
        # interleaving a second probe, or claiming absent.
        if not flight["event"].wait(
                2 * timeout + min(6.0, 2 * timeout) + 2.0):
            return probing_result()
        if flight["error"] is not None:
            raise flight["error"]
        import copy
        result = copy.deepcopy(flight["result"])
        if isinstance(result, dict):
            result["coalesced"] = True
        return result
    try:
        # Distinct probes serialize, but the wait for the
        # execution lock is bounded too (a prior probe is at
        # most two capped provider timeouts, the capped
        # show budget, plus grace when
        # its opener honours timeouts, as the real one does):
        # past that, honest probing beats an unbounded wait
        # or an interleaving probe.
        if not _DETECT_LOCAL_LOCK.acquire(
                timeout=2 * _LOCAL_MAX_TIMEOUT_S
                + min(6.0, 2 * _LOCAL_MAX_TIMEOUT_S) + 2.0):
            result = probing_result()
            import copy as _copy
            flight["result"] = _copy.deepcopy(result)
            return result
        try:
            result = _detect_local_models(router_service,
                                          opener, show_opener,
                                          timeout)
        finally:
            _DETECT_LOCAL_LOCK.release()
        import copy as _copy
        flight["result"] = _copy.deepcopy(result)
        return result
    except BaseException as exc:
        flight["error"] = exc
        raise
    finally:
        # Unregister before waking waiters: a caller arriving
        # after completion must probe fresh, not coalesce
        # onto a finished flight.
        with _DETECT_INFLIGHT_LOCK:
            if _DETECT_INFLIGHT.get(key) is flight:
                del _DETECT_INFLIGHT[key]
        flight["event"].set()


def local_detect_in_progress(router_service: Any = None) -> bool:
    """Whether a local-model probe is currently in flight
    (for this service, or any when omitted). Probing means
    local chat availability is unknown, not absent and not
    available."""
    with _DETECT_INFLIGHT_LOCK:
        if router_service is None:
            return bool(_DETECT_INFLIGHT)
        return any(k[0] == id(router_service)
                   for k in _DETECT_INFLIGHT)

def _registry_model_ids(router_service: Any, provider_id: str):
    """Registered model ids read back from the registry, or
    None when the registry shape is not readable (legacy
    doubles): landed-state verification only ever demotes
    on a definite mismatch, never on an unreadable shape."""
    registry = getattr(router_service, "registry", None)
    get = getattr(registry, "get", None)
    if not callable(get):
        return None
    try:
        spec = get(provider_id)
    except Exception:
        return None
    models = getattr(spec, "models", None)
    if not isinstance(models, (list, tuple)):
        return None
    ids = []
    for model in list(models)[:10000]:
        mid = getattr(model, "id", None)
        if not isinstance(mid, str):
            return None
        ids.append(mid)
    return ids


def _replace_models(router_service: Any, provider_id: str,
                    specs: list, *, verified_complete: bool):
    """Registry replace, passing the verified-complete flag
    only when the registry accepts it (legacy doubles keep
    their two-argument shape; no retry-after-TypeError
    duplicate execution)."""
    replace = router_service.registry.replace_models
    if not verified_complete:
        return replace(provider_id, specs)
    params, sig_error = _signature_params(replace)
    import inspect as _inspect
    accepts = sig_error or "verified_complete" in params or any(
        param.kind is _inspect.Parameter.VAR_KEYWORD
        for param in params.values())
    if accepts:
        return replace(provider_id, specs,
                       verified_complete=True)
    return replace(provider_id, specs)


def _detect_local_models(router_service: Any,
                         opener: Optional[Callable],
                         show_opener: Optional[Callable],
                         timeout_s: float) -> dict:
    found: Dict[str, List[str]] = {}
    errors: Dict[str, str] = {}
    notes: Dict[str, str] = {}
    chat_available = False
    embedding_available = False
    reranker_available = False
    timeout = _sanitize_timeout(timeout_s)

    def set_present(provider_id, present) -> bool:
        try:
            result = router_service.vault.set_local_present(
                provider_id, present)
        except Exception as exc:
            errors[f"{provider_id}:set_local_present"] = \
                _exc_note(exc)
            return False
        if _explicit_failure(result):
            errors[f"{provider_id}:set_local_present"] = (
                "vault refused local presence claim")
            return False
        return True

    def clear_registration(provider_id) -> bool:
        # Deliberate withdrawal of a stale registration
        # after a failed/empty probe: this is the verified
        # clear the registry contract requires the flag
        # for. It is never used to bless a corrupt/partial
        # catalogue as complete -- the probe failure is
        # already recorded in errors, and a refusal or a
        # landed mismatch is surfaced, never fabricated
        # as cleared.
        try:
            result = _replace_models(
                router_service, provider_id, [],
                verified_complete=True)
        except Exception as exc:
            errors[f"{provider_id}:clear_models"] = \
                _exc_note(exc)
            return False
        if _explicit_failure(result):
            errors[f"{provider_id}:clear_models"] = (
                "registry refused to clear local models")
            return False
        landed = _registry_model_ids(router_service,
                                     provider_id)
        if landed:
            errors[f"{provider_id}:clear_models"] = (
                "registry still holds local models after "
                "clear: " + ", ".join(landed[:8]))
            return False
        return True

    def fail(provider_id, message):
        # Withdraw the claim first, then the stale registry
        # entry: routing must not see present-with-phantoms.
        errors[provider_id] = message
        set_present(provider_id, False)
        clear_registration(provider_id)

    for provider_id in _LOCAL_PROVIDER_ORDER:
        try:
            base_raw = router_service.registry.base_url(
                provider_id)
        except Exception as exc:
            fail(provider_id,
                 "base_url failed: " + _exc_note(exc))
            continue
        base = _loopback_base_url(base_raw)
        if base is None:
            fail(provider_id,
                 "base_url refused: local model endpoint "
                 "must be loopback-only")
            continue
        try:
            if opener is not None:
                if not callable(opener):
                    raise ValueError(
                        "catalogue opener is not callable")
                raw = opener(base + "/models", timeout)
            else:
                raw = _fetch_local_catalogue(base, timeout)
            status, body = _validate_opener_result(raw)
        except Exception as exc:
            fail(provider_id, _exc_note(exc))
            continue
        if status != 200:
            fail(provider_id, f"HTTP {status}")
            continue
        entries, parse_notes, parse_error = \
            _parse_local_catalogue(body)
        if parse_notes:
            notes[provider_id] = "; ".join(parse_notes)
        if parse_error is not None:
            fail(provider_id, parse_error)
            continue
        if not entries:
            fail(provider_id,
                 "endpoint answered but reported no "
                 "usable models")
            continue
        # Snapshot parsed rows: enrichment/opener callbacks
        # mutating the catalogue body after parsing must
        # not rewrite the evidence registration reads.
        import copy as _copy
        try:
            entries = _copy.deepcopy(entries)
        except Exception:
            pass
        # Ollama /api/show enrichment (chat candidates
        # only, bounded, degrading): evidence feeds spec
        # registration; failure notes ride along but never
        # turn a good catalogue probe into an error.
        show_evidence = None
        if provider_id == "local-ollama" and (
                show_opener is not None or opener is None):
            if show_opener is not None \
                    and not callable(show_opener):
                enrich_notes = [
                    "ollama /api/show skipped: show opener "
                    "is not callable; catalogue defaults kept"]
            else:
                try:
                    show_evidence, enrich_notes = \
                        _enrich_ollama_entries(
                            base, entries, timeout,
                            show_opener
                            or _fetch_ollama_show)
                except Exception:
                    # Enrichment is optional; even an
                    # unexpected internal failure degrades
                    # to catalogue defaults, never to a
                    # failed detection.
                    show_evidence = None
                    enrich_notes = [
                        "ollama /api/show enrichment failed; "
                        "catalogue defaults kept"]
            for note in enrich_notes:
                notes[provider_id] = (
                    notes[provider_id] + "; " + note
                    if provider_id in notes else note)
        try:
            # Register before claiming detected: a
            # registration failure must not read available.
            # Registration always replaces, even with zero
            # specs (rerank-only), clearing seed placeholders.
            specs = _register_local_models(
                router_service, provider_id, entries,
                show_evidence=show_evidence)
        except Exception as exc:
            errors[provider_id] = _exc_note(exc)
            set_present(provider_id, False)
            clear_registration(provider_id)
            continue
        found[provider_id] = [mid for mid, _row in entries]
        from friday.router.providers import Role
        spec_ids = {spec.id for spec in specs}
        chat_roles = {Role.PLANNER, Role.EXECUTOR,
                      Role.ANSWER, Role.CODER,
                      Role.CLASSIFIER, Role.VISION}
        provider_chat = any(
            chat_roles & set(spec.roles) for spec in specs)
        provider_embedding = any(
            Role.EMBEDDINGS in spec.roles for spec in specs)
        if any(mid not in spec_ids for mid, _row in entries):
            reranker_available = True
        # Present means the router has a usable model here
        # (chat or embeddings). Rerank-only serves memory
        # reranking via detected ids, not router presence.
        # A refused presence claim is named in errors; the
        # registered chat model still counts as detected
        # availability (pinned local21 semantics).
        set_present(provider_id, bool(specs))
        chat_available = chat_available or provider_chat
        embedding_available = (
            embedding_available or provider_embedding)
        if not specs:
            note = ("only reranker model(s) reported; no "
                    "chat/embedding model registered")
            notes[provider_id] = (
                notes[provider_id] + "; " + note
                if provider_id in notes else note)
    # A preferred local model (models.local_model) pins first
    # as soon as detection actually finds it serving; the
    # call also drops stale pins after a clearing re-probe.
    local_preference = None
    apply_pref = getattr(router_service,
                         "apply_local_model_preference", None)
    if apply_pref is not None:
        try:
            local_preference = apply_pref()
            if local_preference is not None and not isinstance(
                    local_preference, dict):
                local_preference = {
                    "error": "local preference returned a "
                             "malformed result"}
        except Exception as exc:
            local_preference = {"error": _exc_note(exc)}
    return {"detected": found, "errors": errors,
            "notes": notes,
            "available": chat_available,
            "chat_available": chat_available,
            "embedding_available": embedding_available,
            "reranker_available": reranker_available,
            "local_preference": local_preference}

def _detected_models(local_models: Any):
    """(detected {provider: [ids]}, detection_ready).

    Ready means a completed probe: status "ready" or a detected
    dict present (the raw provider map shape make_* callers have
    always accepted counts too). Probing / error / not_probed /
    missing or malformed state is NOT ready: it must never
    detach a working embedder/reranker, only a completed probe
    that now finds no candidate may."""
    if not isinstance(local_models, dict):
        return {}, False
    detected = local_models.get("detected")
    raw_status = local_models.get("status")
    if raw_status is not None \
            and not isinstance(raw_status, str):
        return (detected if isinstance(detected, dict)
                else {}), False
    status = raw_status.strip().lower() \
        if isinstance(raw_status, str) else ""
    if status in ("probing", "error", "not_probed"):
        # Explicit unready state wins over any detected dict
        # riding along: candidates may still attach from it,
        # but it must never detach a working model.
        return (detected if isinstance(detected, dict)
                else {}), False
    if status and status != "ready":
        # A corrupt/unknown status is not a completed probe:
        # it must never detach a working model.
        return (detected if isinstance(detected, dict)
                else {}), False
    if local_models.get("error"):
        # Probe-level error beside ready: not a completed
        # probe, must never detach a working model.
        return (detected if isinstance(detected, dict)
                else {}), False
    if isinstance(detected, dict):
        return detected, True
    if status == "ready":
        # A raw provider map riding alongside the ready
        # status still counts; discarding it would detach
        # a working embedder/reranker on a shape quirk.
        raw = {key: local_models[key]
               for key in _LOCAL_PROVIDER_ORDER
               if key in local_models}
        return raw, True
    if local_models and all(
            key in _LOCAL_PROVIDER_ORDER
            for key in local_models):
        return local_models, True
    return {}, False


def _model_ids(detected: dict, provider_id: str) -> List[str]:
    """Clean detected ids for one provider. Detected state
    is data (panel state, caller dicts), so rows are
    sanitized exactly like catalogue rows: dict rows yield
    their id field, non-strings are dropped rather than
    stringified into phantom model names, whitespace is
    trimmed, duplicates and unbounded lists are capped."""
    if not isinstance(detected, dict) \
            or not isinstance(provider_id, str):
        return []
    raw = detected.get(provider_id)
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    out: List[str] = []
    seen = set()
    for item in raw[:_LOCAL_MAX_ROWS]:
        mid, _row = _row_model_id(item)
        if mid is None or mid in seen:
            continue
        if len(out) >= _LOCAL_MAX_MODELS:
            break
        seen.add(mid)
        out.append(mid)
    return out


def _embedding_rank(model_id: str) -> Optional[int]:
    """EMBEDDING_TIERS preference rank, or None if the id is
    not an embedding model. A reranker id never qualifies as
    an embedder, whatever else its name contains."""
    if not isinstance(model_id, str):
        return None
    low = model_id.lower()
    if "rerank" in low:
        return None
    for rank, family in enumerate(EMBEDDING_FAMILIES):
        if family in low:
            return rank
    if "embed" in low:
        return len(EMBEDDING_FAMILIES)
    return None


def _embedding_candidates(detected: dict):
    """[(provider, model_id)] best first: EMBEDDING_TIERS
    order, then local-llamacpp before local-ollama, then
    detected order. Local providers only -- personal memory
    text never goes to a cloud embedding endpoint."""
    ranked = []
    for provider_order, provider_id in enumerate(
            _LOCAL_PROVIDER_ORDER):
        for index, model_id in enumerate(
                _model_ids(detected, provider_id)):
            rank = _embedding_rank(model_id)
            if rank is not None:
                ranked.append((rank, provider_order, index,
                               provider_id, model_id))
    ranked.sort()
    return [(provider_id, model_id)
            for _rank, _order, _index, provider_id, model_id
            in ranked]


def _reranker_candidates(detected: dict):
    """[(provider, model_id)] best first, local-llamacpp only:
    Ollama has no rerank endpoint and personal memory never
    goes to a cloud reranker. The known qwen3-reranker family
    is preferred over other rerank ids."""
    ids = [m for m in _model_ids(detected, "local-llamacpp")
           if "rerank" in m.lower()]
    ids.sort(key=lambda m: 0 if RERANKER in m.lower() else 1)
    return [("local-llamacpp", m) for m in ids]


def _reranker_refusals(detected: dict) -> List[str]:
    """Providers serving a rerank id we refuse to use."""
    if not isinstance(detected, dict):
        return []
    return [provider_id
            for provider_id in list(detected)[:_LOCAL_MAX_ROWS]
            if isinstance(provider_id, str)
            and provider_id != "local-llamacpp" and any(
                "rerank" in m.lower()
                for m in _model_ids(detected, provider_id))
            ][:_LOCAL_MAX_MODELS]


def _note_model_error(last_errors: Dict[str, str],
                      errors: Optional[Dict[str, str]],
                      provider_id: str, kind: str,
                      message: str) -> None:
    if not isinstance(provider_id, str):
        provider_id = "unknown"
    if isinstance(last_errors, dict):
        if len(last_errors) >= 64 \
                and provider_id not in last_errors:
            last_errors.pop(next(iter(last_errors)), None)
        last_errors[provider_id] = message
    if isinstance(errors, dict):
        errors[provider_id] = message
    log.warning("%s %s: %s", kind, provider_id, message)


def _make_memory_model(router_service: Any, candidates: list,
                       kind: str,
                       errors: Optional[Dict[str, str]],
                       last_errors: Dict[str, str]):
    """Construct the best usable local memory model, trying
    candidates in preference order. Every failure is a typed
    note in errors/last_errors, never an exception; a missing
    adapter class (parallel stream not merged yet) is one
    typed note, not a crash."""
    if isinstance(last_errors, dict):
        last_errors.clear()
    if not isinstance(candidates, (list, tuple)):
        return None
    for candidate in list(candidates)[:_LOCAL_MAX_ROWS]:
        if not isinstance(candidate, (list, tuple)) \
                or len(candidate) != 2:
            continue
        provider_id, model_id = candidate
        if _clean_model_id(model_id) != model_id:
            # Huge/control/URL-hostile ids never reach the
            # adapter, its name, or status/logs.
            continue
        if provider_id not in _LOCAL_PROVIDER_ORDER:
            _note_model_error(
                last_errors, errors, provider_id, kind,
                f"{kind} refused: personal memory text "
                "never goes to a non-local provider")
            continue
        try:
            base_raw = router_service.registry.base_url(
                provider_id)
        except Exception as exc:
            _note_model_error(
                last_errors, errors, provider_id, kind,
                "base_url failed: " + _exc_note(exc))
            continue
        # Defence in depth behind the registry's own guard:
        # a base_url that is not loopback must never receive
        # personal memory text under a local label.
        base = _loopback_base_url(base_raw)
        if base is None:
            _note_model_error(
                last_errors, errors, provider_id, kind,
                f"{kind} refused: local model endpoint "
                "must be loopback-only")
            continue
        try:
            # Lazy, like the original HttpEmbedder import, so
            # tests can stub sys.modules and a not-yet-merged
            # HttpReranker degrades to a typed error.
            if kind == "embedder":
                from friday.memory_brain.embeddings import \
                    HttpEmbedder as model_cls
            else:
                from friday.memory_brain.embeddings import \
                    HttpReranker as model_cls
        except Exception as exc:
            _note_model_error(
                last_errors, errors, provider_id, kind,
                f"{kind} unavailable: " + _exc_note(exc))
            return None
        try:
            made = model_cls(base, model_id,
                             name=f"{model_id}@local")
        except Exception as exc:
            _note_model_error(
                last_errors, errors, provider_id, kind,
                f"{kind} refused: " + _exc_note(exc))
            continue
        if not _is_surface_like(made):
            # A falsy/data return is not a memory model;
            # try the next candidate instead of attaching it.
            _note_model_error(
                last_errors, errors, provider_id, kind,
                f"{kind} refused: adapter returned no model")
            continue
        return made
    return None


def make_memory_embedder(router_service: Any,
                         local_models: Optional[dict] = None,
                         errors: Optional[Dict[str, str]] = None):
    """Real local embedder for MemoryBrain, or None (honest
    hashing fallback, labelled as such in status).

    Only a detected loopback embedding model qualifies: personal
    memory text never goes to a cloud embedding endpoint from
    here, and NVIDIA trial is never used for personal data.
    Candidates follow EMBEDDING_TIERS preference (bge-m3
    included), then local-llamacpp before local-ollama."""
    detected, _ready = _detected_models(local_models)
    return _make_memory_model(
        router_service, _embedding_candidates(detected),
        "embedder", errors, LAST_EMBEDDER_ERRORS)


def make_memory_reranker(router_service: Any,
                         local_models: Optional[dict] = None,
                         errors: Optional[Dict[str, str]] = None):
    """Real local reranker for MemoryBrain, or None (RRF order
    stands, labelled in status).

    Only a detected local-llamacpp rerank model qualifies:
    Ollama has no rerank endpoint and personal memory never
    goes to a cloud reranker. Refused rerank ids elsewhere are
    typed notes in errors, not silent skips."""
    detected, _ready = _detected_models(local_models)
    result = _make_memory_model(
        router_service, _reranker_candidates(detected),
        "reranker", errors, LAST_RERANKER_ERRORS)
    if result is None:
        for provider_id in _reranker_refusals(detected):
            _note_model_error(
                LAST_RERANKER_ERRORS, errors, provider_id,
                "reranker",
                "reranker refused: only local-llamacpp serves "
                "rerank for personal memory (Ollama has no "
                "rerank endpoint; cloud is never used)")
    return result


def _memory_model_name(model: Any) -> Optional[str]:
    if model is None:
        return None
    try:
        name = getattr(model, "name", None)
    except Exception:
        return None
    cleaned = _clean_label(name, limit=512)
    return cleaned or None


def _set_memory_model(brain: Any, kind: str, value: Any) -> None:
    attach = getattr(brain, f"attach_{kind}", None)
    if callable(attach):
        _raise_if_explicit_failure(
            attach(value), f"attach {kind}")
    else:
        setattr(brain, kind, value)


def _attach_memory_model(status: dict, router_service: Any,
                         brain: Any, kind: str, detected: dict,
                         ready: bool, local_models: Any) -> None:
    try:
        current = getattr(brain, kind, None)
    except Exception as exc:
        status[f"{kind}_error"] = (
            f"read current {kind} failed: " + _exc_note(exc))
        return
    current_name = _memory_model_name(current)
    status[kind] = current_name
    if kind == "embedder":
        candidates = _embedding_candidates(detected)
        maker = make_memory_embedder
    else:
        candidates = _reranker_candidates(detected)
        maker = make_memory_reranker
    if candidates:
        # Idempotent when the best candidate is already the
        # attached identity: no rebuild, no object swap. The
        # name carries no provider, so when the attached
        # model exposes its endpoint and the best candidate
        # now serves from a different local endpoint, the
        # identity is stale and must rebuild.
        rebuild_needed = False
        if current is not None and \
                current_name == f"{candidates[0][1]}@local":
            current_base = getattr(current, "base_url", None)
            if isinstance(current_base, str) and current_base:
                try:
                    candidate_base = _loopback_base_url(
                        router_service.registry.base_url(
                            candidates[0][0]))
                except Exception:
                    candidate_base = None
                if candidate_base is not None and \
                        current_base.rstrip("/") \
                        != candidate_base:
                    rebuild_needed = True
                else:
                    return
            elif current_base is None:
                return  # name-only identity (pinned)
            else:
                # A present-but-corrupt endpoint is unknown
                # identity: rebuild rather than trust it.
                rebuild_needed = True
        errors: Dict[str, str] = {}
        try:
            # Snapshot: caller mutation during the build
            # must not swap the candidate mid-attach.
            import copy as _copy
            snapshot = _copy.deepcopy(local_models) \
                if isinstance(local_models, dict) else {
                    "detected": _copy.deepcopy(detected)}
            made = maker(router_service, snapshot,
                         errors=errors)
        except Exception as exc:  # makers note, never raise
            status[f"{kind}_error"] = (
                f"{kind} build failed: " + _exc_note(exc))
            return
        if not _is_surface_like(made):
            # Candidate exists but is unusable (refused
            # endpoint, adapter missing, ...): typed error,
            # existing model kept -- this is not the
            # ready-and-empty detach case.
            status[f"{kind}_error"] = "; ".join(
                f"{provider_id}: {message}"
                for provider_id, message in errors.items()
            ) or f"no usable local {kind} model"
            return
        made_name = _memory_model_name(made)
        if current is not None and made_name is not None \
                and made_name == current_name \
                and not rebuild_needed:
            return  # fallback candidate already attached
        try:
            _set_memory_model(brain, kind, made)
        except Exception as exc:
            status[f"{kind}_error"] = (
                f"attach {kind} failed: " + _exc_note(exc))
            try:
                status[kind] = _memory_model_name(
                    getattr(brain, kind, None))
            except Exception:
                status[kind] = current_name
            return
        # Verify the attach landed: a silent no-op attach
        # must not read as the new model being active.
        try:
            landed = getattr(brain, kind, None)
        except Exception:
            landed = None
        if landed is not made and (
                made_name is None or rebuild_needed
                or _memory_model_name(landed) != made_name):
            # Nameless made + nameless landed is not proof
            # of landing: identity must be the object.
            status[f"{kind}_error"] = (
                f"attach {kind} did not land: brain still "
                f"holds {_memory_model_name(landed)!r}")
            status[kind] = _memory_model_name(landed)
            return
        status[kind] = made_name
        return
    # No candidate qualifies now.
    if kind == "reranker":
        refusals = _reranker_refusals(detected)
        if refusals:
            status["reranker_error"] = "; ".join(
                f"{provider_id}: reranker refused: only "
                "local-llamacpp serves rerank for personal "
                "memory (Ollama has no rerank endpoint; "
                "cloud is never used)"
                for provider_id in refusals)
    if ready and current is not None \
            and current_name != "hashing-v1-fallback":
        # Completed probe, model gone: detach the stale model
        # so recall falls back honestly instead of calling a
        # dead endpoint forever. Probing/error/not_probed
        # never reaches here.
        try:
            _set_memory_model(brain, kind, None)
        except Exception as exc:
            status[f"{kind}_error"] = (
                f"detach {kind} failed: " + _exc_note(exc))
            return
        try:
            landed = getattr(brain, kind, None)
        except Exception:
            landed = current
        if landed is not None and \
                _memory_model_name(landed) \
                != "hashing-v1-fallback":
            status[f"{kind}_error"] = (
                f"detach {kind} did not land: brain still "
                f"holds {_memory_model_name(landed)!r}")
            status[kind] = _memory_model_name(landed)
            return
        status[kind] = _memory_model_name(landed)
        status["detached"].append(kind)


def attach_memory_models(router_service: Any, brain: Any,
                         local_models: Optional[dict] = None
                         ) -> dict:
    """Attach/replace/detach MemoryBrain embedder + reranker
    from detected local models. Shared by the panel probe
    thread, POST /router/local/probe and the daemon maintenance tick
    so the panel brain does not sit on hashing until the
    daemon happens to tick.

    Returns {embedder, reranker, detached: [...]} plus typed
    embedder_error/reranker_error when a step failed. Never
    raises. Identity is the model name: same name is a no-op,
    a changed candidate replaces, and a stale model detaches
    only when detection is ready and no candidate qualifies."""
    status: Dict[str, Any] = {"embedder": None,
                              "reranker": None,
                              "detached": []}
    if brain is None:
        status["embedder_error"] = "no memory brain attached"
        status["reranker_error"] = "no memory brain attached"
        return status
    detected, ready = _detected_models(local_models)
    with _MEMORY_MODELS_LOCK:
        _attach_memory_model(status, router_service, brain,
                             "embedder", detected, ready,
                             local_models)
        _attach_memory_model(status, router_service, brain,
                             "reranker", detected, ready,
                             local_models)
    return status


def _meta_sources(row: Any) -> List[dict]:
    """Catalogue row plus its nested metadata dicts
    (llama.cpp meta, Ollama details, architecture blocks)."""
    if not isinstance(row, dict):
        return []
    sources = [row]
    for key in ("meta", "details", "architecture",
                "top_provider"):
        nested = row.get(key)
        if isinstance(nested, dict):
            sources.append(nested)
    return sources


def _capability_sets(row: Any):
    """(capabilities, capabilities_present, params,
    params_present, truncated): lower-cased string sets from
    catalogue metadata. Presence matters: an exhaustive
    capability list that omits vision/tools is evidence
    against them, not merely silence -- but a list cut by
    the scan cap is not exhaustive, so ``truncated`` tells
    callers absence past the cap is unknown."""
    caps, params = set(), set()
    caps_present = params_present = False
    truncated = False

    def _add(target, value):
        nonlocal truncated
        if isinstance(value, (list, tuple, set, frozenset)):
            if len(value) > 1024:
                truncated = True
            from itertools import islice
            target.update(
                v.strip().lower()
                for v in islice(value, 1024)
                if isinstance(v, str) and v.strip()
                and len(v.strip()) <= 128)
            return True
        if isinstance(value, str) and value.strip():
            if len(value) > 8192:
                truncated = True
            target.update(
                part.strip().lower()
                for part in re.split(
                    r"[,+/ ]", value[:8192])
                if part.strip() and len(part.strip()) <= 128)
            return True
        return False

    for source in _meta_sources(row):
        for key in ("capabilities", "supported_features"):
            if _add(caps, source.get(key)):
                caps_present = True
        if _add(params, source.get("supported_parameters")):
            params_present = True
    return caps, caps_present, params, params_present, truncated


def _explicit_bool(row: Any, keys) -> Optional[bool]:
    """First explicit capability flag, or None when absent.
    A present-but-corrupt flag ("false"/0/1/"true") is not
    consent and must not let weaker nested/capability/id
    evidence override it: it fails closed as False."""
    for source in _meta_sources(row):
        for key in keys:
            if key not in source:
                continue
            value = source.get(key)
            if value is None:
                continue
            return value if isinstance(value, bool) else False
    return None


def _context_from_row(row: Any) -> int:
    """Catalogue context when it states a sane one, else
    the conservative default. Booleans, non-integral and
    out-of-range claims are not context windows. When
    sources/keys disagree, the smallest sane claim wins:
    claiming the architecture maximum while the runtime
    serves less misroutes long prompts into truncation."""
    sane = []
    for source in _meta_sources(row):
        for key in ("context_length", "max_context_length",
                    "context", "max_model_len", "n_ctx",
                    "context_window", "max_context"):
            value = _sane_context_value(source.get(key))
            if value is not None:
                sane.append(value)
    return min(sane) if sane else _LOCAL_DEFAULT_CONTEXT


def _modalities_from_row(row: Any):
    """(modalities set, present) from catalogue metadata.
    A list cut by the scan cap without image is unknown,
    not evidence against image."""
    known = {"text", "image", "audio", "video"}
    for source in _meta_sources(row):
        for key in ("modalities", "input_modalities"):
            value = source.get(key)
            if isinstance(value, (list, tuple, set, frozenset)):
                from itertools import islice
                mods = {v.strip().lower()
                        for v in islice(value, 256)
                        if isinstance(v, str)} & known
                if mods and ("image" in mods
                             or len(value) <= 256):
                    return mods, True
                if mods:
                    return mods, False
            elif isinstance(value, str) and value.strip():
                mods = {part.strip().lower()
                        for part in re.split(
                            r"[+,/ ]", value[:8192])
                        if part.strip()} & known
                if mods:
                    return mods, True
        modality = source.get("modality")
        if isinstance(modality, str) and modality.strip():
            # e.g. "text+image->text": inputs are before ->
            inputs = modality[:8192].split("->")[0]
            mods = {part.strip().lower()
                    for part in re.split(r"[+,/ ]", inputs)
                    if part.strip()} & known
            if mods:
                return mods, True
    return set(), False


def _vision_evidence(model_id: str, row: Any) -> bool:
    """Vision only on metadata or id evidence, never by
    default: routing a screenshot to a text-only local
    model fails the vision loop and wastes the attempt."""
    explicit = _explicit_bool(
        row, ("vision", "supports_vision", "multimodal",
              "supports_image", "image_input"))
    if explicit is not None:
        return explicit
    mods, mods_present = _modalities_from_row(row)
    if mods_present:
        return "image" in mods
    caps, caps_present, _params, _pp, truncated = \
        _capability_sets(row)
    if caps & {"vision", "image", "multimodal"}:
        return True
    if caps_present and not truncated:
        return False
    return bool(_VISION_ID_RE.search(model_id.lower()))


def _tools_evidence(row: Any) -> bool:
    """Tool calling only on catalogue evidence; an
    exhaustive capability/parameter list without tools is
    evidence against, and silence is not a claim."""
    explicit = _explicit_bool(
        row, ("tools", "tool_calling", "function_calling",
              "supports_tools", "supports_tool_calling"))
    if explicit is not None:
        return explicit
    caps, caps_present, params, params_present, _trunc = \
        _capability_sets(row)
    if caps_present or params_present:
        return bool((caps | params) & {
            "tools", "tool_calling", "function_calling",
            "tool_choice"})
    return False


def _structured_evidence(row: Any) -> bool:
    explicit = _explicit_bool(
        row, ("structured", "supports_structured",
              "json_mode", "supports_json_mode"))
    if explicit is not None:
        return explicit
    caps, caps_present, params, params_present, _trunc = \
        _capability_sets(row)
    if caps_present or params_present:
        return bool((caps | params) & {
            "structured", "structured_outputs",
            "response_format", "json_mode"})
    return False


def _model_kind(model_id: str, row: Any) -> str:
    """'chat' | 'embedding' | 'both' | 'reranker'.

    Explicit catalogue classification (capabilities/type)
    beats id substrings, so a chat model with 'embed' in
    its name is not demoted to embeddings-only. Two
    invariants beat metadata: a reranker is never chat,
    and bge-m3 is embeddings-only."""
    low = model_id.lower()
    caps, caps_present, _params, _pp, _trunc = \
        _capability_sets(row)
    types = set()
    for source in _meta_sources(row):
        for key in ("type", "task", "model_type"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                types.add(value.strip().lower())
    if "rerank" in low or caps & {"rerank", "reranker"} \
            or types & {"rerank", "reranker",
                        "reranking"}:
        return "reranker"
    if "bge-m3" in low:
        return "embedding"
    embed_evidence = bool(
        caps & {"embedding", "embeddings"}
        or types & {"embedding", "embeddings"})
    chat_evidence = bool(
        caps & {"completion", "chat", "generate",
                "text-generation", "text_generation"}
        or types & {"chat", "completion",
                    "text-generation", "text_generation",
                    "generate"})
    if embed_evidence and chat_evidence:
        return "both"
    if embed_evidence:
        return "embedding"
    if chat_evidence:
        return "chat"
    if caps_present and not _trunc:
        # An explicit capability list with no embedding or
        # rerank claim describes a serving (chat) model.
        return "chat"
    if caps_present and _trunc:
        # Truncated list, no chat/embedding evidence in the
        # scanned part: absence is unknown, and claiming
        # chat could route personal work to an embedding
        # endpoint. Fail closed to embeddings-only.
        return "embedding"
    if _embedding_rank(model_id) is not None:
        return "embedding"
    return "chat"


def _register_local_models(router_service: Any, provider_id: str,
                           model_ids: Any,
                           show_evidence: Any = None) -> list:
    """Replace a local provider's registry models with the
    detected ones, returning the registered specs.

    Always replaces -- including with zero specs for a
    rerank-only catalogue (verified-complete clear) -- so
    seed placeholders ('local'/'local-embed') and stale
    registrations never survive as phantom chat/embedding
    candidates. Corrupt/unknown input (None, all-junk) is
    refused instead; an explicit empty list is the
    deliberate verified clear. Specs
    claim only what catalogue metadata (or, for vision,
    the model id) evidences; context/tools/structured
    default conservatively.

    ``show_evidence`` ({model_id: evidence} from Ollama
    /api/show, chat candidates only) refines tools/vision/
    context per model: a recognised capability list is
    authoritative for tools/vision (omission is evidence
    against, as with catalogue caps), a sane served
    context replaces the catalogue claim, and an
    embedding-only capability list demotes a chat
    candidate to embeddings. It never promotes: evidence
    for embed/rerank-classified ids is ignored here too,
    so no show response can make them chat."""
    from friday.router.providers import ModelSpec, Role
    if provider_id not in _LOCAL_PROVIDER_ORDER:
        raise ValueError(
            f"not a local provider: {provider_id!r}")
    if model_ids is None:
        items = []
    elif isinstance(model_ids, (str, dict)):
        items = [model_ids]
    else:
        try:
            iterator = iter(model_ids)
        except TypeError:
            raise ValueError(
                "model_ids must be an iterable of ids/rows")
        # Bounded drain: an unbounded generator must not be
        # materialised whole before the row cap applies.
        from itertools import islice
        items = list(islice(iterator, _LOCAL_MAX_ROWS))
    entries = []
    seen = set()
    for item in items[:_LOCAL_MAX_ROWS]:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            mid = _clean_model_id(item[0])
            row = item[1] if isinstance(item[1], dict) \
                else None
            if mid is not None and row is not None:
                row_mid, _row = _row_model_id(row)
                if row_mid is not None and row_mid != mid:
                    continue  # evidence for another model
        else:
            mid, row = _row_model_id(item)
        if mid is None or mid in seen:
            continue
        if len(entries) >= _LOCAL_MAX_MODELS:
            break
        seen.add(mid)
        entries.append((mid, row))
    if not entries and not (
            isinstance(model_ids, (list, tuple))
            and len(model_ids) == 0):
        # Corrupt/unknown input (None, all-junk rows) is
        # not a verified empty catalogue: never bless it
        # with the verified-complete clear flag. An
        # explicit empty list is the deliberate clear
        # (pinned direct-guard semantics) and lands below.
        raise ValueError(
            "no usable local models to register; refusing "
            "unverified catalogue clear")
    evidence_map = show_evidence \
        if isinstance(show_evidence, dict) else {}
    specs = []
    for mid, row in entries:
        kind = _model_kind(mid, row)
        if kind == "reranker":
            continue  # reranker is not a chat/embed candidate
        # Show evidence applies only to chat candidates;
        # for embedding-classified ids it is ignored, so a
        # completion claim there can never promote to chat.
        evidence = evidence_map.get(mid) \
            if kind in ("chat", "both") else None
        if not isinstance(evidence, dict):
            evidence = {}
        if evidence.get("embedding_only") is True:
            kind = "embedding"  # tightening demotion only
        context = _sane_context_value(evidence.get("context"))
        if context is None:
            context = _context_from_row(row)
        mods, mods_present = _modalities_from_row(row)
        if kind == "embedding":
            modalities = tuple(
                m for m in ("text", "image", "audio", "video")
                if m in mods) or ("text",)
            specs.append(ModelSpec(
                id=mid, roles=(Role.EMBEDDINGS,),
                context=context, modalities=modalities,
                tools=False, structured=False,
                quality=0.65, seed=False))
            continue
        roles = [Role.PLANNER, Role.EXECUTOR, Role.ANSWER,
                 Role.CODER, Role.CLASSIFIER]
        vision = evidence.get("vision")
        if not isinstance(vision, bool):
            vision = _vision_evidence(mid, row)
        tools = evidence.get("tools")
        if not isinstance(tools, bool):
            tools = _tools_evidence(row)
        if vision:
            roles.append(Role.VISION)
        if kind == "both":
            roles.append(Role.EMBEDDINGS)
        if mods_present:
            mod_set = set(mods)
            if vision:
                mod_set.add("image")
            else:
                mod_set.discard("image")
            modalities = tuple(
                m for m in ("text", "image", "audio", "video")
                if m in mod_set) or ("text",)
        else:
            modalities = ("text", "image") if vision \
                else ("text",)
        specs.append(ModelSpec(
            id=mid, roles=tuple(roles), context=context,
            modalities=modalities,
            tools=tools,
            structured=_structured_evidence(row),
            quality=0.6, seed=False))
    # Zero specs from a non-empty parsed catalogue
    # (rerank-only) is a verified-complete clear of the
    # seed placeholders; non-empty specs need no flag.
    replaced = _replace_models(
        router_service, provider_id, specs,
        verified_complete=not specs)
    if _explicit_failure(replaced):
        raise RuntimeError(
            f"registry refused local model registration "
            f"for {provider_id}")
    landed = _registry_model_ids(router_service, provider_id)
    if landed is not None and landed != [s.id for s in specs]:
        raise RuntimeError(
            f"registry registration for {provider_id} did "
            "not land as claimed")
    return specs


# ---------------------------------------------------------- cloud client
def make_cloud_client(panel: Any, *,
                      transport: Optional[Callable] = None) -> Any:
    """CloudQueueClient from profile settings + broker secret.
    Returns None (honest not_configured) unless enabled, URL set
    and the queue secret exists in the credential broker."""
    profile = getattr(panel, "profile", None)
    settings = getattr(profile, "settings", None)
    if not isinstance(settings, dict) or \
            settings.get("cloud.queue_enabled") is not True:
        return None
    if transport is not None and not callable(transport):
        return None
    broker = getattr(panel, "broker", None)
    if broker is None or not callable(
            getattr(broker, "handle_for", None)) \
            or not callable(getattr(broker, "inject", None)) \
            or getattr(panel, "cloud_queue", None) is None:
        return None
    raw_url = settings.get("cloud.queue_url")
    if not isinstance(raw_url, str):
        return None
    url = raw_url.strip().rstrip("/")
    if not url or any(c.isspace() or ord(c) < 32 for c in url):
        return None
    from urllib.parse import urlparse as _urlparse
    _parsed = _urlparse(url)
    try:
        _port = _parsed.port
    except ValueError:
        return None
    if _parsed.scheme != "https" or not _parsed.hostname or \
            _parsed.username or _parsed.password or \
            _parsed.query or _parsed.fragment:
        return None
    # A poisoned setting/profile import must not turn signed
    # queue sync into SSRF against loopback/LAN/metadata.
    # Literal/blocked hosts are refused here with no DNS at
    # boot; names resolving private are refused (and pinned)
    # by the transport below on every sync.
    from friday.safety.web_fetch import literal_ssrf_refusal
    if literal_ssrf_refusal(url):
        return None
    secret_box: Dict[str, Any] = {}

    def secret_provider() -> str:
        # Short TTL cache: a rotated queue secret is picked up
        # within a minute instead of never (forever-cache bug).
        now = time.monotonic()
        if secret_box.get("value") and \
                now - secret_box.get("at", 0) < 60:
            return secret_box["value"]
        handle = broker.handle_for(
            "cloud-queue", "device-secret")
        got: List[str] = []
        # browser toggle governs broker injection; queue secret
        # injection is internal signing, gated on queue enable.
        # Only a strict True inject result counts: a truthy
        # "false" must not release the secret into signing.
        ok = broker.inject(
            handle, toggle="browser", sink=got.append)
        # Exactly one well-shaped secret: multiple sink
        # deliveries are ambiguous identity (first-match
        # must not win), and a control/huge/blank value is
        # not a signing secret.
        secret = got[0] if ok is True and len(got) == 1 else ""
        if not isinstance(secret, str) \
                or not secret.strip() \
                or len(secret) > 4096 \
                or any(ord(c) < 32 or ord(c) == 127
                       for c in secret):
            secret = ""
        secret_box["value"] = secret
        secret_box["at"] = now
        return secret_box["value"]

    try:
        if not secret_provider():
            return None
    except Exception:
        return None  # broker failure: honest not_configured
    from friday.cloudqueue import CloudQueueClient, RequestSigner
    from urllib.parse import quote as _quote
    raw_device = settings.get("cloud.device_id")
    if raw_device is None or raw_device == "":
        raw_device = "jarvis-pc"
    if not isinstance(raw_device, str) \
            or len(raw_device) > 128 or any(
                ord(c) < 32 for c in raw_device):
        return None
    device_id = _quote(raw_device, safe="")

    def https_transport(method, path, body, headers):
        # Send the exact signed body even for GET: the Worker
        # verifies the signature over the body hash, so dropping
        # it here would fail every pull in production.
        # pinned_fetch resolve+validates+pins the host (DNS
        # answers pointing private/metadata are refused before
        # connecting) and max_redirects=0 means a redirect can
        # never replay the signed headers/body to another host:
        # the queue API is a fixed endpoint, not a browser.
        if not isinstance(method, str) or not method \
                or not isinstance(path, str) \
                or not path.startswith("/") \
                or path.startswith("//") or "\\" in path \
                or any(c.isspace() or ord(c) < 32
                       for c in path) \
                or not isinstance(headers, dict) \
                or not isinstance(body, (bytes, bytearray,
                                         str, type(None))):
            raise OSError("malformed cloud queue request")
        from friday.safety.web_fetch import (
            FetchError, pinned_fetch)
        try:
            result = pinned_fetch(
                method, url + path, headers=dict(headers),
                body=body, timeout=20, max_bytes=2_000_000,
                max_redirects=0)
        except FetchError as exc:
            # CloudQueueClient treats a raising transport as
            # offline and keeps everything local; the refusal
            # reason rides in the detail instead of a 500.
            raise OSError(_exc_note(exc)) from exc
        if not isinstance(getattr(result, "status", None), int) \
                or isinstance(result.status, bool) \
                or not 100 <= result.status <= 599 \
                or not isinstance(
                    getattr(result, "body", None),
                    (bytes, bytearray)):
            raise OSError("malformed cloud queue response")
        raw = bytes(result.body).decode("utf-8", "replace")
        try:
            return result.status, _strict_json(raw or "{}")
        except ValueError as exc:
            from friday.browser_unknown import _bounded_note
            return result.status, {
                "detail": _bounded_note(raw),
                "error": "non-JSON response: "
                         + _exc_note(exc)}

    return CloudQueueClient(
        panel.cloud_queue,
        RequestSigner(device_id, secret_provider),
        transport if transport is not None
        else https_transport, enabled=True)


# ---------------------------------------------------------- lifecycle poll
class LifecyclePoller:
    """Idle catalogue polling: one provider per tick, round-robin,
    only keyed providers, never on the task path, kill-aware."""

    def __init__(self, router_service: Any, *,
                 interval_s: float = 6 * 3600,
                 kill: Any = None, clock: Callable[[], float] = time.time,
                 enabled_fn: Optional[Callable[[], bool]] = None):
        self.service = router_service
        # One mechanism only: daemon maintenance calls
        # poll_once(). start() exists for standalone use and is
        # guarded so both can never run at once (duplicate
        # catalogue polls burning quota).
        self.interval_s = self._sanitize_interval(interval_s)
        self._poll_lock = threading.Lock()
        self.kill = kill
        self.clock = clock
        # router.registry_auto_refresh, read live at poll time so
        # flipping it in Settings applies without a restart.
        self.enabled_fn = enabled_fn
        self.last_poll: Dict[str, float] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.results: List[dict] = []
        self.last_stop_error = ""
        self.last_poll_error = ""
        self._thread_lock = threading.Lock()

    @staticmethod
    def _sanitize_interval(value) -> float:
        from friday.polling import bounded_seconds
        return max(60.0, bounded_seconds(
            value, default=6 * 3600, maximum=7 * 86400.0))

    def _now_value(self, now) -> float:
        value = self.clock() if now is None else now
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            raise ValueError("poll clock is not a number")
        try:
            value = float(value)
        except OverflowError:
            raise ValueError("poll clock is not finite")
        if not math.isfinite(value):
            raise ValueError("poll clock is not finite")
        return value

    def due_providers(self, now: Optional[float] = None) -> List[str]:
        # Corrupt clock/interval/bookkeeping is unknown, not
        # idle: poll_once converts the raise to an error
        # status, and a mutated interval is re-sanitized so
        # it can neither poll every tick nor never poll.
        try:
            now = self._now_value(now)
        except ValueError:
            return []  # pinned: corrupt/huge now, nothing due
        self.interval_s = self._sanitize_interval(
            self.interval_s)
        if not isinstance(self.last_poll, dict):
            raise ValueError("poll bookkeeping is corrupt")
        views = self.service.providers_view()
        if not isinstance(views, (list, tuple)):
            raise ValueError(
                "providers_view did not return a provider list")
        verdicts: Dict[str, bool] = {}
        for view in list(views)[:4096]:
            if not isinstance(view, dict):
                continue
            provider_id = view.get("id")
            if not isinstance(provider_id, str) \
                    or not provider_id \
                    or len(provider_id) > 128 \
                    or any(ord(c) < 32 for c in provider_id):
                continue
            # Catalogue lifecycle polling is for keyed cloud
            # chat providers. A local endpoint (seeded state
            # "local" before any probe, or embed-only after
            # one) is refreshed by detect_local_models, never
            # treated as a keyed chat catalogue here.
            # needs_key absent is the legacy shape; a corrupt
            # needs_key ("false"/1) is unknown, never keyed.
            needs_key = view.get("needs_key")
            eligible = not provider_id.startswith("local-") \
                and (needs_key is None or needs_key is True)
            key = view.get("key")
            if not isinstance(key, dict):
                eligible = False
                key = {}
            if view.get("config_error") or \
                    key.get("state") == "not_ready":
                eligible = False
            if key.get("saved") is not True:
                eligible = False
            if eligible:
                last = self.last_poll.get(provider_id, 0)
                try:
                    last_value = float(last)
                except (TypeError, ValueError, OverflowError):
                    last_value = 0.0
                if isinstance(last, bool) or not isinstance(
                        last, (int, float)) \
                        or not math.isfinite(last_value) \
                        or last_value > now + 300:
                    # Corrupt/future last-poll must not block
                    # polling forever.
                    last_value = 0.0
                eligible = now - last_value >= self.interval_s
            if provider_id in verdicts \
                    and verdicts[provider_id] != eligible:
                # Duplicate rows disagreeing: ambiguous
                # identity, neither match may poll.
                verdicts[provider_id] = False
            else:
                verdicts[provider_id] = eligible
        return [pid for pid, eligible in verdicts.items()
                if eligible]

    @staticmethod
    def _sanitize_poll_result(result, provider: str) -> dict:
        """Bounded, redacted copy of a catalogue poll result.
        A result naming another provider, or an explicit
        failure beside ok, is demoted: identity and verdict
        must agree with the poll that actually ran. The
        copy also isolates stored bookkeeping from later
        mutation of the caller's dict."""
        if not isinstance(result, dict):
            return {"provider": provider, "ok": False,
                    "detail": "catalogue poll returned a "
                              "malformed result"}
        out: Dict[str, Any] = {}
        for key, value in list(result.items())[:64]:
            if not isinstance(key, str):
                continue
            if isinstance(value, str):
                out[key] = _bounded_detail(value, "") \
                    if key in ("detail", "error") \
                    else _clean_label(value, limit=512)
            elif isinstance(value, bool) or value is None:
                out[key] = value
            elif isinstance(value, int):
                if abs(value) <= 10 ** 12:
                    out[key] = value
            elif isinstance(value, float):
                if math.isfinite(value):
                    out[key] = value
            elif isinstance(value, (list, tuple)):
                out[key] = [
                    _clean_label(item, limit=256)
                    for item in list(value)[:256]
                    if isinstance(item, str)]
        if "provider" in out and out["provider"] != provider:
            out["provider"] = provider
            out["ok"] = False
            out["detail"] = (
                "catalogue poll result named a different "
                "provider; result not trusted")
        elif _explicit_failure(result) \
                and out.get("ok") is True:
            out["ok"] = False
            if not out.get("detail"):
                out["detail"] = (
                    "catalogue poll reported failure beside ok")
        return out

    def poll_once(self, now: Optional[float] = None) -> dict:
        if not self._poll_lock.acquire(blocking=False):
            return {"status": "already_polling", "polled": []}
        try:
            return self._poll_once_locked(now)
        finally:
            self._poll_lock.release()

    def _poll_once_locked(self, now: Optional[float] = None) -> dict:
        # Canonical strict reading: corrupt tripped (0/"false")
        # is unknown and blocks catalogue egress, never clear
        # by truthiness.
        from friday.kill_control import kill_value_blocked
        killed = kill_value_blocked(self.kill)
        if killed:
            return {"status": "killed", "polled": []}
        try:
            enabled = self.enabled_fn is None or \
                self.enabled_fn() is True
        except Exception as exc:
            return {"status": "error", "polled": [],
                    "detail": "enabled check failed: "
                              + _exc_note(exc)}
        if not enabled:
            return {"status": "disabled", "polled": [],
                    "detail": "router.registry_auto_refresh is "
                              "off; catalogue not polled"}
        if not isinstance(self.results, list) \
                or not isinstance(self.last_poll, dict):
            # Corrupt bookkeeping: refuse before polling, so
            # a catalogue poll never lands and then crashes
            # recording it (landed-unknown duplicate poll).
            return {"status": "error", "polled": [],
                    "detail": "poll bookkeeping is corrupt; "
                              "catalogue not polled"}
        try:
            stamp_value = self._now_value(now)
            due = self.due_providers(stamp_value)
        except Exception as exc:
            result = {"provider": "", "ok": False,
                      "detail": "due providers failed: "
                                + _exc_note(exc)}
            self.results.append(result)
            del self.results[:-50]
            return {"status": "error", "polled": [],
                    "result": result}
        if not isinstance(due, (list, tuple)) or not all(
                isinstance(item, str) and item for item in due):
            return {"status": "error", "polled": [],
                    "detail": "due providers malformed; "
                              "catalogue not polled"}
        if not due:
            return {"status": "idle", "polled": []}
        provider = due[0]  # one per tick: idle budget
        self.last_poll[provider] = stamp_value
        # Bounded bookkeeping: provider churn must not grow
        # last_poll without limit.
        while len(self.last_poll) > 256:
            def _age(key):
                value = self.last_poll.get(key)
                if isinstance(value, bool) or not isinstance(
                        value, (int, float)):
                    return 0.0
                try:
                    numeric = float(value)
                except OverflowError:
                    return 0.0
                return numeric if math.isfinite(numeric) else 0.0
            oldest = min(self.last_poll, key=_age)
            del self.last_poll[oldest]
        try:
            raw_result = self.service.poll_catalogue(provider)
        except Exception as exc:
            raw_result = {"provider": provider, "ok": False,
                          "detail": _exc_note(exc)}
        result = self._sanitize_poll_result(raw_result,
                                            provider)
        self.results.append(result)
        del self.results[:-50]  # bounded idle bookkeeping
        return {"status": "polled", "polled": [provider],
                "result": result}

    def start(self, tick_s: float = 60.0) -> None:
        with self._thread_lock:
            self._start_locked(tick_s)

    def _start_locked(self, tick_s: float = 60.0) -> None:
        if self._thread and self._thread.is_alive():
            if self._stop.is_set():
                raise RuntimeError(
                    "lifecycle poll thread is still stopping; "
                    "start refused rather than fabricated")
            return
        self._stop.clear()
        from friday.polling import bounded_seconds
        tick_s = bounded_seconds(
            tick_s, default=60.0, maximum=86400.0) or 60.0

        def loop() -> None:
            while not self._stop.wait(tick_s):
                try:
                    self.poll_once()
                except Exception as exc:
                    # A poll crash must not silently kill
                    # the only idle-poll lane.
                    self.last_poll_error = (
                        "lifecycle poll failed: "
                        + _exc_note(exc))
                    log.warning("%s", self.last_poll_error)

        self._thread = threading.Thread(
            target=loop, daemon=True, name="jarvis-lifecycle-poll")
        self._thread.start()

    def stop(self) -> bool:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and \
                thread is not threading.current_thread():
            thread.join(timeout=5.0)
            if thread.is_alive():
                self.last_stop_error = (
                    "lifecycle poll thread still alive "
                    "after stop")
                log.warning("%s", self.last_stop_error)
                return False
        self._thread = None
        self.last_stop_error = ""
        return True


