"""Pointer-return, window-layout undo, confirmed-step reporting.

Original JARVIS implementation of mechanisms noted in the
2026-12-20 saved-reels audit (Jiwa, MIT; mechanisms only, no code
copied, no fork/install):

- A foreground action that must move the real pointer returns it
  to where the user left it, even when the action raises.
- A window layout change snapshots rectangles first; undo
  restores exactly those rectangles.
- Task reports state how many steps were *confirmed* by
  observation, never claiming unconfirmed steps as done.
- Hands-free Send/purchases are NOT adopted: approvals stay the
  default for consequential actions.
"""
from __future__ import annotations

import logging
import math
from typing import Callable, List, Optional, Tuple
from friday.exc_note import exc_note

log = logging.getLogger("jarvis.pointer")

# Most recent Win32 pointer/foreground read failure (typed).
# None from the getters is "unknown", never a position.
LAST_POINTER_ERROR = ""


def _exc_note(exc) -> str:
    return exc_note(exc, limit=1000)

Point = Tuple[int, int]
Rect = Tuple[int, int, int, int]  # left, top, width, height


class PointerReturn:
    """Context manager: restore pointer position on exit.

    ``get``/``set`` are injected (Win32 GetCursorPos/SetCursorPos
    in production, fakes in tests). Restore failures are recorded,
    never raised over the action's own result -- including when
    the action itself raises or is cancelled.

    User-moved detection: callers that know where JARVIS left the
    pointer call :meth:`expect` (or :meth:`set_pointer`) with that
    point. On exit, if the pointer is now somewhere else entirely
    (not the origin, not where JARVIS left it, beyond
    ``tolerance`` px), the user moved it meanwhile and it is left
    alone -- yanking it back would fight the user. With no
    expected point recorded (a click_input whose landing spot is
    unknown) the origin is restored unconditionally, which is the
    safe default for a short click. ``leave_cursor=True`` is the
    explicit "the task wants the cursor left there" opt-out.

    Focus: with ``restore_focus=True`` and injected
    ``focus_get``/``focus_set`` (foreground hwnd), a focus change
    the action caused is undone on exit -- for click/type inside
    an already-foreground app. Actions that intentionally bring
    an app forward (open, Spotify play) leave this off.
    """

    def __init__(self, get: Callable[[], Optional[Point]],
                 set_: Callable[[Point], None], *,
                 leave_cursor: bool = False,
                 tolerance: float = 3.0,
                 restore_focus: bool = False,
                 focus_get: Optional[Callable[[], object]] = None,
                 focus_set: Optional[Callable[[object], None]] = None
                 ) -> None:
        self._get, self._set = get, set_
        self.leave_cursor = leave_cursor is True
        if isinstance(tolerance, bool) \
                or not isinstance(tolerance, (int, float)) \
                or abs(tolerance) > 100000 \
                or not math.isfinite(float(tolerance)):
            tolerance = 3.0
        self.tolerance = max(0.0, min(100.0, float(tolerance)))
        self.restore_focus = restore_focus is True
        self._focus_get, self._focus_set = focus_get, focus_set
        self.origin: Optional[Point] = None
        self.expected: Optional[Point] = None
        self.restored = False
        self.restore_error = ""
        self.user_moved = False
        self.focus_origin = None
        self.focus_restored = False
        # Typed diagnostics: a guard that could not read the
        # origin/focus, or could not restore, must not read
        # as a clean no-op guarantee.
        self.last_pointer_error = ""
        self.focus_error = ""

    @staticmethod
    def _valid(point):
        if not isinstance(point, (list, tuple)) \
                or len(point) != 2:
            return None
        x, y = point
        if any(isinstance(v, bool)
               or not isinstance(v, (int, float))
               or abs(v) > 100000
               or not math.isfinite(float(v)) for v in (x, y)):
            return None
        return (float(x), float(y))

    def expect(self, point) -> None:
        """Record where JARVIS is leaving the pointer."""
        valid = self._valid(point)
        if valid is not None:
            self.expected = valid

    def note_landing(self):
        """Record where the pointer actually landed after a
        click, read back immediately.  The intended centre is
        not proof of the landing spot: DPI scaling / a modal
        intercepting the click can leave the pointer far from
        the centre, and comparing against the centre then
        misreads JARVIS's own landing as a user grab and
        strands the pointer there (PC smoke T02).  Reading it
        back in the same instant as the click keeps the
        user-grab protection for movement after the click."""
        try:
            current = self._valid(self._get())
        except Exception as exc:
            current = None
            # Stale expected point: exit may misread JARVIS's
            # own landing as a user grab.  Name it.
            self.last_pointer_error = (
                "landing readback failed: " + _exc_note(exc))
        if current is not None:
            self.expected = current
        elif not self.last_pointer_error:
            self.last_pointer_error = "landing readback unknown"
        return current

    def set_pointer(self, point) -> None:
        valid = self._valid(point)
        if valid is None:
            raise ValueError("invalid pointer point")
        self.expect(valid)
        self._set(valid)

    def _near(self, a, b) -> bool:
        return (a is not None and b is not None
                and abs(a[0] - b[0]) <= self.tolerance
                and abs(a[1] - b[1]) <= self.tolerance)

    def __enter__(self) -> "PointerReturn":
        try:
            self.origin = self._valid(self._get())
        except Exception as exc:
            self.origin = None
            self.last_pointer_error = (
                "pointer origin read failed: "
                + _exc_note(exc))
        if self.origin is None and not self.last_pointer_error:
            self.last_pointer_error = "pointer origin unknown"
        if self.restore_focus and self._focus_get is not None:
            try:
                self.focus_origin = self._focus_get()
            except Exception as exc:
                self.focus_origin = None
                self.focus_error = (
                    "foreground origin read failed: "
                    + _exc_note(exc))
        return self

    def _read_current(self):
        """Current point with one retry; (point, error)."""
        error = ""
        for _attempt in range(2):
            try:
                current = self._valid(self._get())
            except Exception as exc:
                current = None
                error = _exc_note(exc)
                continue
            if current is not None:
                return current, ""
            error = "pointer position unknown"
        return None, error

    def __exit__(self, *exc) -> bool:
        if self.origin is not None and not self.leave_cursor:
            current, read_error = self._read_current()
            if current is None:
                # Unknown current position: restoring blind
                # could yank the pointer out of the user's
                # hand.  Leave it and say so; restored stays
                # False, never a clean return.
                self.restore_error = (
                    "current position unreadable: "
                    + read_error)
                self.last_pointer_error = self.restore_error
            elif (current is not None and self.expected is not None
                    and not self._near(current, self.expected)
                    and not self._near(current, self.origin)):
                # Neither where JARVIS left it nor the origin:
                # the user's hand is on the mouse. Leave it.
                self.user_moved = True
            else:
                try:
                    self._set(tuple(
                        int(v) if float(v).is_integer() else v
                        for v in self.origin))
                except Exception as err:  # never mask the action
                    self.restore_error = _exc_note(err)
                    self.last_pointer_error = self.restore_error
                else:
                    post, read_error = self._read_current()
                    if post is not None and self._near(
                            post, self.origin):
                        self.restored = True
                    else:
                        self.restored = False
                        self.restore_error = (
                            "pointer restore readback mismatch"
                            + (f": {read_error}" if read_error
                               else ""))
                        self.last_pointer_error = \
                            self.restore_error
        self._restore_focus()
        return False

    def _restore_focus(self) -> None:
        if (self.restore_focus and not self.user_moved
                and self.focus_origin is not None
                and self._focus_get is not None
                and self._focus_set is not None):
            try:
                if self._focus_get() != self.focus_origin:
                    self._focus_set(self.focus_origin)
                    # Read back: a setter that silently no-ops
                    # is not a restored foreground.
                    self.focus_restored = (
                        self._focus_get() == self.focus_origin)
                    if not self.focus_restored:
                        self.focus_error = (
                            "foreground restore readback "
                            "mismatch")
            except Exception as err:
                self.focus_error = (
                    "foreground restore failed: "
                    + _exc_note(err))


class PointerCommandGuard(PointerReturn):
    """Whole-command pointer guarantee with move attribution.

    Inner per-click guards cannot catch a pointer moved by an
    app/OS side effect of a pointer-free action (opening apps
    warped it in PC smoke T01: no JARVIS click, pointer ended
    elsewhere). This guard spans the outermost command, polls
    the pointer while it runs, and at exit:

    - final == origin: no-move (or already returned);
    - final == JARVIS's recorded landing: JARVIS moved it,
      restore origin (``jarvis-returned``);
    - a gradual multi-step trajectory ending elsewhere: a
      human hand moved it -- leave it alone, never yank it
      back (``user-moved``);
    - a single teleport with no JARVIS landing: an app/OS
      warp (snap-to-default-button, foreground side effect)
      -- restore origin (``os-warp-returned``).

    A human cannot teleport; a warp cannot glide. That is the
    attribution signal, and it is reported in evidence so an
    independent observer can judge a user move instead of
    blaming (or excusing) JARVIS blindly.
    """

    def __init__(self, get, set_, *, poll_s: float = 0.02,
                 **kwargs) -> None:
        super().__init__(get, set_, **kwargs)
        from friday.polling import bounded_seconds
        self.poll_s = max(0.005, bounded_seconds(
            poll_s, default=0.02, maximum=5.0))
        self.samples: List[Tuple[float, float]] = []
        self.attribution = "unknown"
        self.final = None
        # Post-restore readback: restored is only true when
        # the pointer verifiably ended at the origin.
        self.post = None
        self._stop = None
        self._thread = None
        # Every point JARVIS itself aimed at / landed on during
        # the command, recorded as it happens -- not only the
        # final landing.  A multi-click command's intermediate
        # landings (and the glide corridor towards each) are
        # JARVIS movement; judging the trajectory against only
        # the last landing misread them as a human glide and
        # attributed the command user-moved (smoke T03).
        self.landings: List[Tuple[float, float]] = []
        # Set when a coordinate action was skipped because the
        # user's hand was on the pointer: JARVIS yields instead
        # of fighting for the mouse, and says so in evidence.
        self.yielded = False
        # Resting point where the previous command left the
        # pointer, when this command's origin is somewhere
        # else entirely: something moved it *between*
        # commands (user hand, another agent, app warp)
        # while no guard was watching.  That move must not
        # read as this command's "no-move".
        self.pre_move_from = None
        self.poll_errors = 0
        self.last_poll_error = ""

    def note_pre_move(self, rest) -> None:
        valid = self._valid(rest)
        if valid is not None and self.origin is not None \
                and not self._near(valid, self.origin):
            self.pre_move_from = valid

    def expect(self, point) -> None:
        valid = self._valid(point)
        if valid is None:
            return
        self.expected = valid
        if len(self.landings) < 512 and not any(
                self._near(valid, known)
                for known in self.landings):
            self.landings.append(valid)

    def note_landing(self):
        current = super().note_landing()
        if current is not None:
            self.expect(current)
        return current

    def observe(self, point) -> None:
        valid = self._valid(point)
        if valid is None:
            return
        if not self.samples or not self._near(
                valid, self.samples[-1]):
            if len(self.samples) < 5000:
                self.samples.append(valid)

    def __enter__(self) -> "PointerCommandGuard":
        self.samples = []
        self.landings = []
        self.attribution = "unknown"
        self.final = None
        self.post = None
        self.user_moved = False
        self.yielded = False
        self.pre_move_from = None
        self.poll_errors = 0
        self.last_poll_error = ""
        self.restored = False
        self.restore_error = ""
        super().__enter__()
        if self.origin is not None:
            self.observe(self.origin)
            import threading
            self._stop = threading.Event()

            def _poll():
                while not self._stop.wait(self.poll_s):
                    try:
                        point = self._get()
                    except Exception as exc:
                        # Missing samples weaken trajectory
                        # attribution; count them so exit does
                        # not call an unseen glide an OS warp.
                        self.poll_errors += 1
                        self.last_poll_error = _exc_note(exc)
                        continue
                    if self._valid(point) is None:
                        self.poll_errors += 1
                        self.last_poll_error = (
                            "pointer poll returned unknown")
                        continue
                    self.observe(point)

            self._thread = threading.Thread(
                target=_poll, name="jarvis-pointer-watch",
                daemon=True)
            self._thread.start()
        return self

    def _on_jarvis_path(self, point) -> bool:
        """Point lies on JARVIS's own movement: at a recorded
        landing, or in the glide corridor from the origin (or
        a previous landing) towards a landing.  A human glide
        elsewhere is not excused by this."""
        anchors = [self.origin] + list(self.landings)
        for landing in self.landings:
            if self._near(point, landing):
                return True
            for anchor in anchors:
                if anchor is None or self._near(anchor, landing):
                    continue
                # Distance from point to segment anchor->landing.
                ax, ay = anchor
                bx, by = landing
                px, py = point
                dx, dy = bx - ax, by - ay
                length_sq = dx * dx + dy * dy
                if not length_sq:
                    continue
                t = max(0.0, min(1.0, (
                    (px - ax) * dx + (py - ay) * dy) / length_sq))
                cx, cy = ax + t * dx, ay + t * dy
                if max(abs(px - cx), abs(py - cy)) <= 60:
                    return True
        return False

    def _user_trajectory(self, final) -> bool:
        # Distinct positions away from origin and from every
        # JARVIS landing/glide corridor, reached by gradual
        # steps (a glide), not one jump.
        away = [p for p in self.samples
                if not self._near(p, self.origin)
                and not self._on_jarvis_path(p)]
        if len(away) < 3:
            return False
        gradual = 0
        prev = self.origin
        for point in away:
            step = max(abs(point[0] - prev[0]),
                       abs(point[1] - prev[1]))
            if step <= 400:
                gradual += 1
            prev = point
        return gradual >= 2

    def _progressive_away(self) -> bool:
        """Two or more away samples progressing in one
        direction from the origin.  A fast human flick (high
        DPI, 20ms polling) can be sampled only twice with
        >400px steps, which the gradual-glide test misses;
        that is not a proven single OS teleport, so it must
        never be yanked back as an os-warp.  Two same-direction
        warps look identical, hence ambiguous, not user proof.
        """
        away = [pt for pt in self.samples
                if not self._near(pt, self.origin)
                and not self._on_jarvis_path(pt)]
        if len(away) < 2 or self.origin is None:
            return False
        points = [self.origin] + away
        for a, b, c in zip(points, points[1:], points[2:]):
            dot = ((b[0] - a[0]) * (c[0] - b[0])
                   + (b[1] - a[1]) * (c[1] - b[1]))
            if dot <= 0:
                return False
        def dist(pt):
            return ((pt[0] - self.origin[0]) ** 2
                    + (pt[1] - self.origin[1]) ** 2)
        return dist(away[-1]) > dist(away[0])

    def user_moved_now(self) -> bool:
        """Live yield signal: the pointer is currently away
        from the origin and every JARVIS landing, reached by
        a gradual human trajectory.  Callers skip coordinate
        actions while this holds (pointer-free routes only)
        instead of seizing the mouse mid-glide."""
        if self.origin is None:
            # No origin was ever readable: this guard is
            # inert (no pointer backend), not evidence the
            # user is moving. The diagnostic stays recorded
            # and coordinate actions keep their own landing
            # proof; a *known* origin whose live read fails
            # below yields instead.
            if not self.last_pointer_error:
                self.last_pointer_error = (
                    "pointer origin unknown; user-move "
                    "guard inert")
            return False
        try:
            current = self._valid(self._get())
        except Exception as exc:
            # Unknown is not "user idle": yield coordinate
            # actions rather than seize the mouse blind.
            self.last_pointer_error = (
                "user-move check failed: " + _exc_note(exc))
            return True
        if current is None:
            self.last_pointer_error = (
                "user-move check: pointer position unknown")
            return True
        if self._near(current, self.origin) \
                or self._on_jarvis_path(current):
            return False
        self.observe(current)
        return (self._user_trajectory(current)
                or self._progressive_away())

    def __exit__(self, *exc) -> bool:
        result = self._exit_pointer(*exc)
        # Focus restore applies on every attribution path,
        # not only the origin-unknown path through super().
        self._restore_focus()
        return result

    def _exit_pointer(self, *exc) -> bool:
        if self._stop is not None:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            if self._thread.is_alive():
                self.last_poll_error = (
                    "pointer poll thread did not stop")
                self.poll_errors += 1
            self._thread = None
        if self.origin is None or self.leave_cursor:
            self.attribution = "unknown"
            return super().__exit__(*exc)
        current, read_error = self._read_current()
        self.final = current
        if current is not None:
            self.observe(current)
        if current is None:
            # Never yank an unreadable pointer back: it may
            # be in the user's hand right now.
            self.attribution = "unknown"
            self.restore_error = (
                "current position unreadable: " + read_error)
            self.last_pointer_error = self.restore_error
            self.post = None
            return False
        elif self._near(current, self.origin):
            moved = any(not self._near(p, self.origin)
                        for p in self.samples)
            if moved:
                self.attribution = "returned"
            elif self.pre_move_from is not None:
                # Still inside this command, but the pointer
                # arrived here from elsewhere between
                # commands: external move, honestly labelled
                # instead of a clean no-move (smoke T01:
                # 619,690 -> 774,863 beside attribution
                # no-move).  Left where it is: restoring to a
                # stale rest point would yank it from whoever
                # moved it.
                self.attribution = "external-pre-move"
                self.user_moved = True
            else:
                self.attribution = "no-move"
            self.restored = bool(moved)
            self.post = current
            return False
        elif self._on_jarvis_path(current) and any(
                self._near(current, landing)
                for landing in self.landings):
            self.attribution = "jarvis-returned"
        elif self._user_trajectory(current):
            self.attribution = "user-moved"
            self.user_moved = True
            self.post = current
            return False
        elif self._progressive_away():
            # Multi-step progression (fast flick sampled
            # twice, or repeated warp): attribution is
            # genuinely ambiguous and restoring could fight
            # the user's hand.  Leave it, honestly unknown.
            self.attribution = "unknown"
            self.user_moved = True
            self.restore_error = (
                "ambiguous multi-step pointer movement; "
                "not a proven os warp, left alone")
            self.last_pointer_error = self.restore_error
            self.post = current
            return False
        elif self.poll_errors:
            # Samples are missing: a human glide may have
            # gone unseen, so "os warp" is unproven and
            # restoring could fight the user.  Leave it.
            self.attribution = "unknown"
            self.restore_error = (
                f"pointer poll missed {self.poll_errors} "
                f"sample(s): {self.last_poll_error}")
            self.last_pointer_error = self.restore_error
            self.post = current
            return False
        else:
            self.attribution = "os-warp-returned"
        try:
            self._set(tuple(
                int(v) if float(v).is_integer() else v
                for v in self.origin))
        except Exception as err:
            self.restore_error = _exc_note(err)
            self.last_pointer_error = self.restore_error
        # Verify restore by readback: SetCursorPos can
        # silently no-op; claiming restored without proof
        # poisoned rest tracking and harness verdicts.
        self.post, post_error = self._read_current()
        if self.post is None and not self.restore_error:
            self.restore_error = (
                "restore readback unreadable: " + post_error)
        if self.post is not None and self._near(
                self.post, self.origin):
            self.restored = True
        else:
            self.restored = False
            if not self.restore_error:
                self.restore_error = "readback-mismatch"
            self.attribution = "restore-failed"
        return False

    @property
    def evidence(self) -> str:
        if self.origin is None:
            # An unguarded command must not emit the same
            # empty evidence as a command with no guard.
            if self.last_pointer_error:
                return ("pointer[origin=? final=? post=? "
                        "attribution=unknown error="
                        + self.last_pointer_error.replace(
                            " ", "_") + "]")
            return ""
        def fmt(point):
            valid = self._valid(point)
            if valid is None:
                return "?"
            return f"{int(valid[0])},{int(valid[1])}"
        away = sum(1 for p in self.samples
                   if not self._near(p, self.origin))
        pre = ""
        if self.pre_move_from is not None:
            pre = f" pre_move={fmt(self.pre_move_from)}" \
                  f"->{fmt(self.origin)}"
        err = ""
        _err = self.restore_error or self.last_pointer_error
        if _err:
            err = " error=" + _err.replace(" ", "_")
        if self.poll_errors:
            err += f" poll_errors={self.poll_errors}"
        return (f"pointer[origin={fmt(self.origin)} "
                f"final={fmt(self.final)} "
                f"post={fmt(self.post)} "
                f"pre={'external' if self.pre_move_from is not None else 'none'} "
                f"attribution={self.attribution} "
                f"landings={len(self.landings)} "
                f"yielded={int(bool(self.yielded))} "
                f"restored={int(bool(self.restored))} "
                f"samples={len(self.samples)} away={away}"
                f"{pre}{err}]")


def win32_pointer_get() -> Optional[Point]:
    """Real cursor position, or None off Windows / on failure."""
    import sys
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class _Pt(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = _Pt()
        if not ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            globals()["LAST_POINTER_ERROR"] = (
                "GetCursorPos returned failure")
            return None
        return (pt.x, pt.y)
    except Exception as exc:
        globals()["LAST_POINTER_ERROR"] = (
            "pointer read failed: " + _exc_note(exc))
        log.warning("%s", LAST_POINTER_ERROR)
        return None


def win32_pointer_set(point: Point) -> None:
    valid = PointerReturn._valid(point)
    if valid is None:
        raise ValueError("invalid pointer point")
    import ctypes
    if not ctypes.windll.user32.SetCursorPos(
            int(valid[0]), int(valid[1])):
        raise OSError("SetCursorPos failed")


def win32_foreground_get():
    import sys
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            globals()["LAST_POINTER_ERROR"] = (
                "GetForegroundWindow returned none "
                "(foreground unknown)")
            return None
        return int(hwnd)
    except Exception as exc:
        globals()["LAST_POINTER_ERROR"] = (
            "foreground read failed: " + _exc_note(exc))
        log.warning("%s", LAST_POINTER_ERROR)
        return None


def win32_foreground_set(hwnd) -> None:
    if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
            or hwnd <= 0:
        raise ValueError("invalid foreground handle")
    import ctypes
    if not ctypes.windll.user32.SetForegroundWindow(hwnd):
        raise OSError("SetForegroundWindow failed")


def real_pointer_return(**kwargs) -> PointerReturn:
    """PointerReturn wired to the real Win32 pointer/foreground.
    Off Windows the get returns None and the guard is a no-op, so
    VM fakes drive the same code path safely."""
    kwargs.setdefault("focus_get", win32_foreground_get)
    kwargs.setdefault("focus_set", win32_foreground_set)
    return PointerReturn(win32_pointer_get, win32_pointer_set,
                         **kwargs)


def real_pointer_command_guard(**kwargs) -> PointerCommandGuard:
    """Whole-command guard wired to the real Win32 pointer."""
    kwargs.pop("restore_focus", None)
    kwargs.pop("focus_get", None)
    kwargs.pop("focus_set", None)
    return PointerCommandGuard(
        win32_pointer_get, win32_pointer_set, **kwargs)


def pyautogui_pointer_return(pyautogui, **kwargs) -> PointerReturn:
    """PointerReturn for the legacy pyautogui adapters: position()
    / moveTo() are that layer's get/set. Failures to read the
    position degrade to a no-op guard, never a broken click."""
    def _get():
        try:
            pos = pyautogui.position()
            return (pos[0], pos[1])
        except Exception as exc:
            globals()["LAST_POINTER_ERROR"] = (
                "pyautogui pointer read failed: "
                + _exc_note(exc))
            log.warning("%s", LAST_POINTER_ERROR)
            return None

    def _set(point):
        pyautogui.moveTo(point[0], point[1])

    return PointerReturn(_get, _set, **kwargs)


def animate_pointer(get, set_, target, *, fps: float = 60.0,
                    sleeper=None, reduced_motion: bool = False,
                    fast: bool = False, abort=None,
                    clock=None) -> list:
    """Glide the *real* pointer to ``target`` (foreground only).

    Jiwa glide mechanism (MIT, see NOTICE.md): straight-line
    minimum-jerk, at most 198 ms, segment-contained (never
    overshoots into a neighbouring control), abort checked before
    every frame, late frames skipped rather than queued.  A
    human grab mid-glide (pointer suddenly somewhere neither
    the last commanded frame nor the start) yields instantly:
    the glide stops and never forces the target out of the
    user's hand.  Returns frame positions used; an abort or
    yield returns the positions so far.  Background lanes
    must never
    call this; they use the virtual cursor alone.  Failures to
    read the current position degrade to a direct set.
    """
    import time as _time

    from friday.overlay.animation import glide_path

    valid_target = PointerReturn._valid(target)
    if valid_target is None:
        raise ValueError("invalid pointer target")
    target = valid_target
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) \
            or not 1 <= fps <= 240 \
            or not math.isfinite(float(fps)):
        fps = 60.0
    reduced_motion = reduced_motion is True
    fast = fast is True
    sleep = sleeper if callable(sleeper) else _time.sleep
    now = clock if callable(clock) else _time.monotonic
    try:
        start = PointerReturn._valid(get())
    except Exception as exc:
        start = None
        globals()["LAST_POINTER_ERROR"] = (
            "animate start read failed: " + _exc_note(exc))
        log.warning("%s", LAST_POINTER_ERROR)
    def _aborted() -> bool:
        # Unknown abort state is not "not aborted"
        # (prod28-d): a raising abort check yields
        # exactly like a raising takeover check.
        if not callable(abort):
            return False
        try:
            _verdict = abort()
            if _verdict is True:
                return True
            if _verdict is False:
                return False
            # A corrupt abort verdict ("true"/1/None)
            # is unknown, not "not aborted" (prod29-d).
            globals()["LAST_POINTER_ERROR"] = (
                "animate abort state unknown")
            return True
        except Exception as exc:
            globals()["LAST_POINTER_ERROR"] = (
                "animate abort check failed: "
                + _exc_note(exc))
            return True

    if _aborted():
        return []
    if start is None:
        # Unknown pointer position (prod29-d): a
        # direct set seizes the mouse blind, exactly
        # the grab this glide yields to mid-frame.
        # The caller still has its pointer-free rungs.
        return []
    if reduced_motion:
        set_(target)
        return [target]
    frames = glide_path(tuple(start), tuple(target), fps=fps,
                        reduced_motion=reduced_motion)
    positions = []
    t0 = now()
    last_commanded = tuple(start)
    _tracked = [False]

    def _user_grabbed() -> bool:
        # Static/non-tracking getters (simulated surfaces)
        # keep reporting the start; that is not a grab.
        # A live pointer elsewhere than both the start and
        # the last commanded frame was moved by a hand (or
        # an app warp) -- either way, do not fight it.
        try:
            current = PointerReturn._valid(get())
        except Exception as exc:
            globals()["LAST_POINTER_ERROR"] = (
                "animate takeover check failed: "
                + _exc_note(exc))
            return True  # unknown: yield, never seize blind
        if current is None:
            return True
        def _near(a, b):
            return (abs(a[0] - b[0]) <= 6
                    and abs(a[1] - b[1]) <= 6)
        if _near(current, last_commanded) \
                and not _near(last_commanded, start):
            # The getter tracks commanded frames: it is
            # a live pointer, so the static-getter start
            # exemption ends here (prod28-d).  A later
            # return to near the start is a hand pulling
            # the pointer back, not a simulated surface.
            _tracked[0] = True
            return False
        if _near(current, last_commanded):
            return False
        if _near(current, start) and not _tracked[0]:
            return False
        return True

    for frame in frames:
        if _aborted():
            return positions
        due = t0 + frame.t_ms / 1000.0
        delay = due - now()
        if delay > 0:
            sleep(delay)
        elif delay < -0.024 and frame is not frames[-1]:
            continue  # late frame: skip, never queue a backlog
        if _aborted():
            return positions
        if _user_grabbed():
            return positions
        point = (round(frame.x), round(frame.y))
        set_(point)
        positions.append(point)
        last_commanded = point
    if not positions or positions[-1] != tuple(target):
        # The final forced set is still input: an abort or
        # grab landing during the last frame wins over it.
        if _aborted():
            return positions
        if _user_grabbed():
            return positions
        set_(target)
        positions.append(tuple(target))
    return positions
