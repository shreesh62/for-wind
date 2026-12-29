"""agent-desktop substrate behind executor_core.

agent-desktop (vercel-labs, Apache-2.0, Rust) is the best
Windows Skydive-alternative substrate: real UIA tree, snapshot
refs, STALE_REF/AMBIGUOUS_TARGET refusal, headless actions.
JARVIS stays major: planner -> Step IR -> executor_core gates
-> HumanOperator -> this substrate.  It never decides approval
or evidence; a click here is only delivery, HumanOperator's
re-observation is the verdict.  pywinauto DesktopSurface is
the fallback for app launching (RustyFiles/Chrome-profile
resolution), media/file routines, and any agent-desktop
unavailability.  Stale/ambiguous refs refuse, never fall back
to a blind click on a guessed twin.

Pinned: agent-desktop 1.4.1 (npm integrity in
vendor/agent-desktop/manifest.json).  Binary discovery:
$JARVIS_AGENT_DESKTOP_BIN, vendored vendor/agent-desktop/,
then PATH.  $JARVIS_DESKTOP_SUBSTRATE=pywinauto disables;
=agent-desktop makes absence an error instead of fallback.
$JARVIS_REQUIRE_AGENT_DESKTOP=1 likewise requires the
substrate (CI/proof lanes): absence or wrong version is an
error, never a silent pywinauto fallback.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from friday.exc_note import exc_note
from friday.human.executor_core import (
    classify_substrate_envelope, validate_snapshot_refs)
from friday.human.perception import Element, Observation

PINNED_VERSION = "1.4.1"
_REF_RE = re.compile(r"^@[A-Za-z0-9_-]+:e\d+$")
_MAX_OUT = 4_000_000


class AgentDesktopError(RuntimeError):
    def __init__(self, code, message="", *, retry=""):
        super().__init__(f"agent-desktop {code}: {message}"[:400])
        self.code = str(code or "UNKNOWN")[:64]
        self.retry = str(retry or "")[:32]

    @property
    def not_delivered(self):
        # A contradictory "unsafe" disposition always wins:
        # retrying a possibly-landed action can double-deliver.
        if self.retry == "unsafe":
            return False
        return self.retry == "safe" or self.code in (
            "STALE_REF", "AMBIGUOUS_TARGET", "INVALID_ARGS",
            "APP_NOT_FOUND", "WINDOW_NOT_FOUND")


def find_binary(env=None, root=None):
    env = os.environ if env is None else env
    explicit = str(env.get("JARVIS_AGENT_DESKTOP_BIN") or "").strip()
    if explicit:
        return explicit if Path(explicit).is_file() else None
    # Trial-harness spelling (executor_core
    # SUBSTRATE_ENV_OVERRIDES): same relocation, basename-
    # fenced so it cannot point JARVIS at another program,
    # and a rejected override never falls back to PATH.
    override = str(
        env.get("JARVIS_AGENT_DESKTOP_PATH") or "").strip()
    if override:
        base = Path(override).name.lower()
        if base in ("agent-desktop", "agent-desktop.exe",
                    "agent-desktop.cmd") and \
                "\n" not in override and \
                Path(override).is_file():
            return override
        return None
    root = Path(root) if root else Path(__file__).resolve().parents[2]
    names = (["agent-desktop-win32-x64.exe", "agent-desktop.exe"]
             if sys.platform == "win32" else ["agent-desktop"])
    for name in names:
        cand = root / "vendor" / "agent-desktop" / name
        if cand.is_file():
            return str(cand)
    # Absolute PATH entries only: shutil.which searches the
    # current directory first on Windows, where a planted
    # agent-desktop.exe would run as the executor substrate.
    from friday.bounded_subprocess import resolve_executable
    return resolve_executable("agent-desktop", env=env)


class AgentDesktopClient:
    """One JSON envelope per command; strict ok/data/error."""

    def __init__(self, binary=None, *, runner=None, timeout_s=20.0):
        self.binary = binary or find_binary()
        self._runner = runner or self._run
        # A corrupt timeout (nan/inf/text/bool) is the
        # default, never a crash or an unbounded wait.
        self.timeout_s = max(1.0, min(120.0, float(timeout_s))) \
            if isinstance(timeout_s, (int, float)) \
            and not isinstance(timeout_s, bool) \
            and math.isfinite(float(timeout_s)) else 20.0
        self._version_checked = False
        import threading
        self._version_lock = threading.Lock()

    @property
    def available(self):
        return bool(self.binary)

    def _run(self, argv, stdin_text=None):
        # Bounded streaming: the envelope cap is enforced
        # while reading, not after buffering a spewing binary
        # whole; the child gets a scrubbed environment (no
        # provider keys), and a completed command whose
        # helper holds the pipe is judged on its envelope,
        # not misreported as a timeout (prod3-d).
        from friday.bounded_subprocess import run_bounded
        result = run_bounded(
            argv, input_text=stdin_text, timeout_s=self.timeout_s,
            max_stdout_chars=_MAX_OUT + 1, max_stderr_chars=65536,
            overflow_kill_chars=_MAX_OUT + 1, eof_grace_s=0.1)
        if result.timed_out:
            raise subprocess.TimeoutExpired(argv, self.timeout_s)
        return (result.returncode if result.returncode is not None
                else -1, result.stdout, result.stderr)

    def call(self, *args, stdin_text=None):
        if not self.binary:
            raise AgentDesktopError("NOT_INSTALLED",
                                    "agent-desktop binary not found")
        argv = [self.binary, *[str(a) for a in args]]
        try:
            code, out, _err = self._runner(argv, stdin_text)
        except subprocess.TimeoutExpired:
            raise AgentDesktopError(
                "TIMEOUT", "command timed out; may have landed",
                retry="unsafe") from None
        except OSError as exc:
            raise AgentDesktopError("SPAWN_FAILED",
                                    type(exc).__name__) from None
        if len(out) > _MAX_OUT:
            raise AgentDesktopError("OUTPUT_TOO_LARGE",
                                    "envelope over cap; withheld")
        try:
            env = json.loads(out)
        except (ValueError, TypeError):
            raise AgentDesktopError(
                "BAD_ENVELOPE", "non-JSON output withheld") from None
        # One strict envelope judge for production and the
        # trial harness (executor_core): ok exactly bool,
        # agreeing with the exit code, no error beside ok,
        # error codes upper-snake only.  A contradictory
        # envelope is BAD_ENVELOPE, never a success and never
        # a trusted error code.
        ok, verdict_code = classify_substrate_envelope(env, code)
        if ok:
            return env.get("data")
        if isinstance(env, dict) and env.get("ok") is False \
                and isinstance(code, int) \
                and not isinstance(code, bool) and code != 0:
            err = env.get("error") if isinstance(
                env.get("error"), dict) else {}
            disp = err.get("disposition") if isinstance(
                err.get("disposition"), dict) else {}
            raise AgentDesktopError(
                verdict_code, err.get("message"),
                retry=disp.get("retry"))
        raise AgentDesktopError(
            "BAD_ENVELOPE",
            f"contradictory envelope ({verdict_code})")

    def version(self):
        data = self.call("version")
        if isinstance(data, dict):
            return str(data.get("version") or "")
        return str(data or "")

    def ensure_pinned(self):
        if self._version_checked:
            return True
        # Single-flight: concurrent first commands share one
        # version subprocess instead of stampeding the binary.
        with self._version_lock:
            if self._version_checked:
                return True
            got = self.version()
            if got != PINNED_VERSION:
                raise AgentDesktopError(
                    "VERSION_MISMATCH",
                    f"pinned {PINNED_VERSION}, found {got or 'unknown'}")
            self._version_checked = True
            return True

    def status(self):
        self.ensure_pinned()
        return self.call("status")

    def list_windows(self):
        self.ensure_pinned()
        data = self.call("list-windows")
        rows = data if isinstance(data, list) else (
            data.get("windows") if isinstance(data, dict) else None)
        if not isinstance(rows, list):
            raise AgentDesktopError("BAD_ENVELOPE",
                                    "list-windows not a list")
        return [r for r in rows if isinstance(r, dict)][:200]

    def snapshot(self, *, window_id="", app=""):
        self.ensure_pinned()
        args = ["snapshot", "-i", "--compact"]
        # Overlong identity truncated is a prefix alias for a
        # different window/app: refuse, never snapshot a twin.
        if window_id:
            if not isinstance(window_id, (str, int)) \
                    or isinstance(window_id, bool) \
                    or len(str(window_id)) > 128:
                raise AgentDesktopError(
                    "INVALID_ARGS", "bad window id")
            args += ["--window-id", str(window_id)]
        elif app:
            if not isinstance(app, str) or len(app) > 256:
                raise AgentDesktopError(
                    "INVALID_ARGS", "bad app name")
            args += ["--app", app]
        data = self.call(*args)
        if not isinstance(data, (dict, list)):
            raise AgentDesktopError("BAD_ENVELOPE",
                                    "snapshot not an object")
        return data

    @staticmethod
    def _ref(ref):
        ref = str(ref or "")
        # Same snapshot-ref fence as the trial harness:
        # qualified, bounded, argv-safe; a bare ref is a
        # stale-identity claim and never reaches argv.
        valid, _code = validate_snapshot_refs([ref])
        if not valid:
            raise AgentDesktopError(
                "INVALID_ARGS", "ref must be @<snapshot>:e<N>")
        return ref

    def click(self, ref):
        self.ensure_pinned()
        return self.call("click", self._ref(ref))

    def type_text(self, ref, text):
        self.ensure_pinned()
        if not isinstance(text, str):
            # str(None) typed into a field is a fabricated
            # payload, not an empty type.
            raise AgentDesktopError("INVALID_ARGS", "bad text")
        # --stdin keeps typed text (possibly secret) out of argv.
        return self.call("type", self._ref(ref), "--stdin",
                         stdin_text=text)

    def set_value(self, ref, text):
        self.ensure_pinned()
        if not isinstance(text, str):
            raise AgentDesktopError("INVALID_ARGS", "bad text")
        return self.call("set-value", self._ref(ref), "--stdin",
                         stdin_text=text)

    def press(self, key):
        self.ensure_pinned()
        key = key.strip() if isinstance(key, str) else ""
        # A leading dash is an argv option claim ("--help"),
        # whitespace/control is not a key chord.
        if not key or len(key) > 64 or key.startswith("-") \
                or any(c.isspace() or ord(c) < 32 for c in key):
            raise AgentDesktopError("INVALID_ARGS", "bad key")
        return self.call("press", key)

    def scroll(self, ref, direction="down", amount=3):
        self.ensure_pinned()
        # An unknown direction is refused, never silently
        # scrolled down: the opposite scroll is a wrong
        # action on the user's screen, not a default.
        if direction not in ("up", "down", "left", "right"):
            raise AgentDesktopError(
                "INVALID_ARGS", "bad scroll direction")
        if isinstance(amount, bool) or not isinstance(
                amount, (int, float)) \
                or not math.isfinite(float(amount)):
            raise AgentDesktopError("INVALID_ARGS", "bad amount")
        amount = max(1, min(50, int(amount)))
        return self.call("scroll", self._ref(ref),
                         "--direction", direction,
                         "--amount", str(amount))


def _walk(data, out, cap=800, max_depth=64):
    """Iterative walk: hostile nesting cannot exhaust the stack.

    Truncated is honest: only when elements/depth were actually
    dropped, never merely for landing exactly on the cap."""
    truncated = False
    stack = [(data, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > max_depth:
            truncated = True
            continue
        if isinstance(node, list):
            stack.extend((item, depth + 1)
                         for item in reversed(node))
            continue
        if not isinstance(node, dict):
            continue
        ref = node.get("ref_id") or node.get("ref")
        if isinstance(ref, str) and _REF_RE.match(ref):
            if len(out) >= cap:
                truncated = True
            else:
                out.append(node)
        for key in ("nodes", "tree", "elements", "children"):
            child = node.get(key)
            if isinstance(child, (list, dict)):
                stack.append((child, depth + 1))
    return truncated


def snapshot_elements(data):
    """(raw element dicts, truncated) from any snapshot shape.

    A ref claimed by two rows is ambiguous: drop every twin
    rather than first-wins clicking a guessed identity."""
    out = []
    truncated = _walk(data, out)
    counts = {}
    for row in out:
        ref = row.get("ref_id") or row.get("ref")
        counts[ref] = counts.get(ref, 0) + 1
    unique = [row for row in out
              if counts[row.get("ref_id") or row.get("ref")] == 1]
    if len(unique) != len(out):
        truncated = True
    return unique, truncated


class AgentDesktopSurface:
    """Surface protocol: agent-desktop observe/click/type,
    pywinauto fallback for everything else (delegated)."""

    name = "desktop"

    # Verify polls re-observe every ~50ms; each observe paid a
    # list-windows spawn plus one snapshot spawn per window.
    # Within an explicit verify burst (observe(poll=True),
    # only the executor's repeat polls) the window list is
    # reused for this long ONLY when the last list showed
    # exactly one accessible window: with a sole window
    # there is no focused-window ambiguity to guard and no
    # other window to miss, and any mutation through this
    # surface (or a snapshot failure) drops the cache, so
    # the first observe after our own action always lists
    # fresh.  A second window opening externally can be
    # seen at most this late within that burst; snapshot
    # elements/refs are always fresh spawns.  Default
    # observe() and multi-window lists are never cached:
    # focus/ambiguity/substrate failure is re-read every
    # ordinary observe (crazy359).
    _WINDOW_CACHE_TTL_S = 0.15

    def __init__(self, fallback, client=None, *, env=None,
                 clock=time.monotonic):
        self._fallback = fallback
        self.desktop = fallback
        env = os.environ if env is None else env
        mode = str(env.get("JARVIS_DESKTOP_SUBSTRATE")
                   or "auto").strip().lower()
        self._mode = mode if mode in (
            "auto", "agent-desktop", "pywinauto") else "auto"
        if str(env.get("JARVIS_REQUIRE_AGENT_DESKTOP")
               or "").strip() == "1":
            # Required-substrate lane: a missing/wrong binary
            # must surface, not degrade silently to fallback.
            self._mode = "agent-desktop"
        self._client = client or AgentDesktopClient()
        self.substrate = "pywinauto"
        self.last_substrate_error = ""
        self._window_id = ""
        # Refs from the latest successful agent-desktop observe
        # only; a fallback/unexpected screen invalidates them.
        self._live_refs = frozenset()
        # Refs belonging to the uniquely focused window (or
        # the sole window) from the latest observe: the only
        # refs a targetless scroll may use.  Scrolling an
        # arbitrary sorted ref scrolls whichever window sorts
        # first, focused or not.
        self._scroll_refs = frozenset()
        self._clock = clock
        # (expires_at, raw window rows) for the sole-window
        # list cache above; None = list fresh next observe.
        self._window_cache = None

    # Delegated fallback methods that can change the screen:
    # snapshot refs from before them describe a screen that may
    # no longer exist, so they are invalidated (re-observe is
    # the executor's next move, never a stale-ref click).
    _MUTATING_DELEGATED = frozenset({
        "media_control", "volume_control", "set_volume",
        "set_brightness", "settings_toggle", "file_mutate",
        "file_operation", "paint_draw", "video_edit",
        "write_file", "close_and_reopen_file",
        "recover_dialogs", "delete_jarvis_file",
        "ground_vision", "desktop_awareness_pass",
        "cleanup_jarvis_test_tabs"})

    def _invalidate_refs(self):
        self._live_refs = frozenset()
        self._scroll_refs = frozenset()
        # Anything that invalidates refs may have changed the
        # window set too; the sole-window list cache dies with
        # them (mutation/fallback/unexpected screen).
        self._window_cache = None

    def _drop_window_cache(self):
        self._window_cache = None

    def __getattr__(self, item):
        method = getattr(self.__dict__["_fallback"], item)
        if item not in self._MUTATING_DELEGATED \
                or not callable(method):
            return method
        import functools

        @functools.wraps(method)
        def _mutating(*args, **kwargs):
            try:
                return method(*args, **kwargs)
            finally:
                # Even a failed mutation may have changed the
                # screen part-way; refs do not survive it.
                self._invalidate_refs()
        return _mutating

    def _enabled(self):
        return self._mode != "pywinauto" and self._client.available

    def observe(self, *, poll=False):
        """Observe every accessible window, focused first.

        Any screen means any window: a target in a background
        app, another virtual desktop or an unfocused window is
        still perceivable and clickable headless by ref, with
        zero focus/cursor theft.  Element attrs carry the
        window identity so same-labelled controls in different
        windows stay distinguishable.  A window that dies
        mid-scan truncates the observation honestly instead of
        blinding the rest; no window at all is an error, never
        a fabricated blank desktop.
        """
        if not self._enabled():
            self._live_refs = frozenset()
            self._scroll_refs = frozenset()
            self.substrate = "pywinauto"
            if self._mode == "agent-desktop":
                raise AgentDesktopError(
                    "NOT_INSTALLED", "required substrate missing")
            return self._fallback.observe()
        try:
            cached = self._window_cache
            from_cache = poll is True and cached is not None \
                and self._clock() < cached[0]
            if from_cache:
                windows = list(cached[1])
            else:
                windows = self._client.list_windows()
                self._window_cache = None
            accessible = [w for w in windows
                          if w.get("accessible") is not False
                          and isinstance(w.get("id"),
                                         (str, int))
                          and not isinstance(w.get("id"), bool)
                          and str(w.get("id"))]
            if not accessible:
                raise AgentDesktopError(
                    "WINDOW_NOT_FOUND", "no accessible window")
            if len(accessible) == 1:
                # Sole window: arm the micro-cache from a
                # fresh list (see class note).  A cache hit
                # must not slide the TTL, or a verify poll
                # loop would never list again.
                if not from_cache:
                    self._window_cache = (
                        self._clock()
                        + self._WINDOW_CACHE_TTL_S,
                        list(windows))
            else:
                self._window_cache = None
            # Focused window first; every other accessible
            # window still scanned.  The observation is named
            # only by a uniquely focused window (or the sole
            # window): ambiguous/absent focus among many
            # windows must never guess the first as foreground
            # (crazy359), even though every window's elements
            # stay observable and clickable by exact ref.
            focused = [w for w in accessible
                       if w.get("is_focused") is True]
            named = (focused[0] if len(focused) == 1
                     else accessible[0]
                     if len(accessible) == 1 else None)
            accessible.sort(
                key=lambda w: w.get("is_focused") is not True)
            truncated = len(accessible) > 12
            accessible = accessible[:12]

            def _text(v, cap):
                if isinstance(v, str):
                    return v[:cap]
                if isinstance(v, (int, float)) and not isinstance(
                        v, bool) and v == v:
                    return str(v)[:cap]
                return ""

            elements = []
            total_seen = 0
            primary = None
            seen_refs = set()
            # Snapshot spawns are independent per window:
            # run them concurrently (bounded) instead of
            # paying spawn latency serially per window.
            # Results/errors are collected by index and
            # processed below in the original window order,
            # so ordering, truncation and error reporting
            # are identical to the serial scan.
            def _snap(win):
                try:
                    return self._client.snapshot(
                        window_id=str(win["id"])[:128]), None
                except Exception as exc:  # noqa: BLE001
                    return None, exc

            if len(accessible) > 1:
                with ThreadPoolExecutor(
                        max_workers=min(4, len(accessible)),
                        thread_name_prefix="ad-snapshot") as pool:
                    snaps = list(pool.map(_snap, accessible))
            else:
                snaps = [_snap(accessible[0])]
            for win, (data, snap_exc) in zip(accessible, snaps):
                wid = str(win["id"])[:128]
                try:
                    if snap_exc is not None:
                        raise snap_exc
                    if isinstance(data, dict):
                        got = data.get(
                            "window_id", data.get("windowId"))
                        if got is not None and str(got) != wid:
                            raise AgentDesktopError(
                                "AMBIGUOUS_TARGET",
                                "snapshot is for another window")
                    rows, win_truncated = snapshot_elements(data)
                    # Refs must be one live snapshot per window;
                    # across windows they differ by construction.
                    _valid, ref_code = validate_snapshot_refs(
                        [str(r.get("ref_id") or r.get("ref"))
                         for r in rows]) if rows else (True, "")
                    if not _valid:
                        raise AgentDesktopError(
                            ref_code or "STALE_REF",
                            "snapshot refs are not one live "
                            "snapshot")
                except Exception as exc:
                    # One dead/changed window truncates the
                    # scan; it does not blind the others.  The
                    # window set just proved different from
                    # the list, so any cached list dies here.
                    self._drop_window_cache()
                    truncated = True
                    self.last_substrate_error = (
                        f"window {wid} scan failed: "
                        + exc_note(exc, limit=200))
                    continue
                truncated = truncated or win_truncated
                total_seen += len(rows)
                if primary is None and named is not None \
                        and str(named.get("id")) == wid:
                    primary = win
                    self._window_id = wid
                for row in rows:
                    ref = str(row.get("ref_id")
                              or row.get("ref"))
                    if ref in seen_refs:
                        # Same ref claimed by two windows is
                        # ambiguous identity: drop the twin.
                        truncated = True
                        continue
                    seen_refs.add(ref)
                    role = _text(row.get("role")
                                 or row.get("type"), 128)
                    name = _text(row.get("name")
                                 or row.get("title")
                                 or row.get("label"), 1000)
                    secret = bool(
                        row.get("is_password") is True
                        or row.get("password") is True
                        or re.search(
                            r"(?i)\b(password|passcode|pin code|"
                            r"otp|one[- ]time code|secret)\b",
                            f"{role} {name}"))
                    value = "" if secret else _text(
                        row.get("value"), 2000)
                    text = "" if secret else _text(
                        row.get("text"), 2000)
                    bounds = row.get("bounds") or row.get("rect")
                    if isinstance(bounds, dict):
                        bounds = (bounds.get("x"), bounds.get("y"),
                                  bounds.get("width"),
                                  bounds.get("height"))
                    if not (isinstance(bounds, (list, tuple))
                            and len(bounds) == 4 and all(
                                isinstance(v, (int, float))
                                and not isinstance(v, bool)
                                and math.isfinite(float(v))
                                for v in bounds)):
                        bounds = None
                    enabled = (
                        row.get("enabled", True) is True
                        and row.get("disabled", False) is False)
                    elements.append(Element(
                        ref=ref, role=role, name=name,
                        text=text, value=value,
                        enabled=enabled,
                        bounds=tuple(bounds) if bounds else None,
                        attrs={
                            "agent_desktop_ref": ref,
                            "substrate": "agent-desktop",
                            "window_id": wid,
                            "window_title": _text(
                                win.get("title"), 512),
                            "window_app": _text(
                                win.get("app_name")
                                or win.get("app"), 256),
                            "window_focused":
                                win.get("is_focused") is True}))
            if not elements:
                raise AgentDesktopError(
                    "WINDOW_NOT_FOUND",
                    "empty snapshot is not a blank screen")
            self.substrate = "agent-desktop"
            self.last_substrate_error = ""
            self._live_refs = frozenset(e.ref for e in elements)
            # Target window for a targetless scroll: the
            # uniquely focused window, or the sole window.
            # Ambiguous/absent focus among many windows leaves
            # no scroll target -- refuse, never guess a window.
            self._scroll_refs = frozenset(
                e.ref for e in elements
                if named is not None and isinstance(e.attrs, dict)
                and e.attrs.get("window_id")
                == str(named.get("id"))[:128])
            win = primary
            if win is None:
                self._window_id = ""
            return Observation(
                surface="desktop",
                title=_text(win.get("title"), 1024)
                if win else "",
                url=_text(win.get("app_name") or win.get("app"),
                          4096) if win else "",
                elements=tuple(elements), source="uia",
                truncated=truncated, total_seen=total_seen,
                process=_text(win.get("app_name"), 256)
                if win else "")
        except Exception as exc:  # noqa: BLE001 - fallback lane
            self.last_substrate_error = exc_note(
                exc, limit=400)
            self.substrate = "pywinauto"
            self._live_refs = frozenset()
            self._scroll_refs = frozenset()
            self._drop_window_cache()
            if self._mode == "agent-desktop":
                raise
            return self._fallback.observe()

    @staticmethod
    def _ad_ref(element):
        attrs = getattr(element, "attrs", None)
        if isinstance(attrs, dict):
            ref = attrs.get("agent_desktop_ref")
            if isinstance(ref, str) and _REF_RE.match(ref):
                return ref
        return ""

    def _live_ref(self, element):
        ref = self._ad_ref(element)
        if not ref:
            return ""
        if (self.substrate != "agent-desktop"
                or ref not in self._live_refs):
            # Element from an older/unexpected screen: refuse
            # so the executor re-observes and replans.
            raise AgentDesktopError(
                "STALE_REF", "ref not in latest observation",
                retry="safe")
        return ref

    def click(self, element):
        ref = self._live_ref(element)
        if ref and self._enabled():
            # Stale/ambiguous raises: executor re-observes and
            # replans; never blind-fallback-click a twin.
            try:
                self._client.click(ref)
                # A delivered click may open/close/focus a
                # window: next observe lists fresh (refs
                # themselves keep their existing lifetime).
                self._drop_window_cache()
            except Exception:
                # Possibly-delivered failure: screen state is
                # unknown, refs do not survive it.
                self._invalidate_refs()
                raise
            return
        try:
            return self._fallback.click(element)
        finally:
            self._invalidate_refs()

    def type_text(self, element, text, *,
                  allow_submit_keys=False):
        from friday.human.surfaces import _refuse_submit_keys
        _refuse_submit_keys(str(text or ""), allow_submit_keys,
                            "agent-desktop field")
        ref = self._live_ref(element) if element is not None else ""
        if ref and self._enabled():
            try:
                self._client.type_text(ref, str(text or ""))
                self._drop_window_cache()
            except Exception:
                self._invalidate_refs()
                raise
            return
        try:
            return self._fallback.type_text(
                element, text,
                allow_submit_keys=allow_submit_keys)
        finally:
            self._invalidate_refs()

    def press_key(self, key):
        if self.substrate == "agent-desktop" and self._enabled():
            try:
                self._client.press(key)
                self._drop_window_cache()
                return
            except AgentDesktopError as exc:
                if not exc.not_delivered:
                    self._invalidate_refs()
                    raise
                self.last_substrate_error = exc_note(exc, limit=400)
        try:
            return self._fallback.press_key(key)
        finally:
            self._invalidate_refs()

    def scroll(self, direction="down", amount=3, element=None):
        # Ref-based scroll is headless (no wheel over the user's
        # cursor): use a live ref from the focused/target
        # window of the latest observation.  An explicit target
        # element must carry a live ref; a targetless scroll
        # needs a uniquely focused (or sole) window.  Ambiguous
        # or absent focus refuses -- falling back to a wheel
        # scroll would steal the user's cursor, and scrolling
        # an arbitrary window is acting on the wrong screen.
        # Any scroll mutates the screen, so refs invalidate.
        try:
            if self.substrate == "agent-desktop" \
                    and self._enabled():
                if element is not None:
                    ref = self._live_ref(element)
                    if not ref:
                        raise AgentDesktopError(
                            "AMBIGUOUS_TARGET",
                            "scroll target has no live "
                            "agent-desktop ref; refusing to "
                            "guess a window", retry="safe")
                    return self._client.scroll(
                        ref, direction, amount)
                refs = self._scroll_refs & self._live_refs
                if not refs:
                    raise AgentDesktopError(
                        "AMBIGUOUS_TARGET",
                        "no uniquely focused window to scroll; "
                        "refusing to guess a window",
                        retry="safe")
                return self._client.scroll(
                    sorted(refs)[0], direction, amount)
            return self._fallback.scroll(direction, amount)
        finally:
            self._invalidate_refs()

    def open(self, target, argument=""):
        # Launch resolution stays JARVIS (RustyFiles, real
        # Chrome Profile 1, app registry); agent-desktop
        # observes/acts once the window exists.  The launch
        # argument (browser search URL) must pass through:
        # CompositeSurface refuses argument launches on a hand
        # whose open() cannot accept one, and this wrapper is
        # always the desktop hand in production.
        try:
            if argument:
                return self._fallback.open(target, argument)
            return self._fallback.open(target)
        finally:
            self._invalidate_refs()

    def screenshot(self):
        return self._fallback.screenshot()

    def status(self):
        base = ""
        try:
            base = str(self._fallback.status())
        except Exception as exc:  # noqa: BLE001
            base = ("desktop (fallback status unreadable: "
                    + exc_note(exc, limit=200) + ")")
        return (f"{base}; substrate={self.substrate}"
                + (f" ({self.last_substrate_error})"
                   if self.last_substrate_error else ""))
