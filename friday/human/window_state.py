"""Window identity + geometry read-back (crazy59, wired crazy99).

A sent chord is not a moved window: fullscreen-exclusive apps,
modal children, hung windows, another virtual desktop and a
focus steal all swallow Win+Left/Alt+F4 silently, and a bare
"key sent" used to verify anyway.  This module is the pure
judge: exact window identity (hwnd+pid+process, never a
similar title), geometry against the work area of the monitor
the window is actually on (negative coordinates included),
and honest refusal when identity is ambiguous (taskbar
pinned-but-not-running, badge counts, cloaked windows on
another desktop, similar titles).

Rects are ``(x, y, width, height)`` physical pixels, matching
``WindowInfoLite.rect`` and observation geometry.  Monitor
dicts carry ``rect``/``work_area`` in the same shape plus
optional ``dpi``/``primary``.  Everything here is pure: the
surface enumerates, this judges.

crazy99 wiring: ``window_row``/``monitor_row`` normalise the
surface enumeration (WindowInfoLite / MonitorInfo / dicts)
into judge rows, ``build_window_state`` packs them bounded
for ``Observation.window_state``, and the executor, the
occlusion check, title resolution and stranded-window layout
restore all judge through this module.  Exact data present
means relative hints never pass; exact data absent is an
honest unverified at the caller, never a pass here.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

Rect = Tuple[float, float, float, float]
# Windows snap/maximize rects include an invisible resize
# border (~7px a side, DPI-scaled); edges within this of the
# expected work-area edge are the same placement.  A half vs
# quarter or wrong-monitor placement is far outside it.
EDGE_TOLERANCE = 16.0

_SNAP_ACTIONS = ("snap_left", "snap_right", "snap_top_left",
                 "snap_top_right", "snap_bottom_left",
                 "snap_bottom_right")


def _rect(value) -> Optional[Rect]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    out = []
    for v in value:
        if isinstance(v, bool) \
                or not isinstance(v, (int, float)) \
                or abs(v) > 100000 \
                or not math.isfinite(float(v)):
            return None
        out.append(float(v))
    if out[2] <= 0 or out[3] <= 0:
        return None
    return tuple(out)  # type: ignore[return-value]


def _int_rect(rect: Rect) -> Tuple[int, int, int, int]:
    return tuple(int(round(v)) for v in rect)  # type: ignore


def _monitor_rects(monitor) -> Tuple[Optional[Rect],
                                     Optional[Rect]]:
    if not isinstance(monitor, dict):
        return None, None
    rect = _rect(monitor.get("rect"))
    work = _rect(monitor.get("work_area")) or rect
    if rect is not None and work is not None and not (
            work[0] >= rect[0] and work[1] >= rect[1]
            and work[0] + work[2] <= rect[0] + rect[2]
            and work[1] + work[3] <= rect[1] + rect[3]):
        # A work area escaping its monitor (crazy140) is
        # corrupt geometry: snap to the monitor itself,
        # never to a rect on a display that does not exist.
        work = rect
    return rect, work


def _contains(rect: Rect, x: float, y: float) -> bool:
    return rect[0] <= x < rect[0] + rect[2] \
        and rect[1] <= y < rect[1] + rect[3]


def monitor_for_point(point, monitors) -> Optional[Dict]:
    if not isinstance(point, (list, tuple)) or len(point) != 2 \
            or any(isinstance(v, bool)
                   or not isinstance(v, (int, float))
                   or not math.isfinite(float(v))
                   for v in point):
        return None
    for monitor in monitors or []:
        rect, _work = _monitor_rects(monitor)
        if rect is not None and _contains(
                rect, float(point[0]), float(point[1])):
            return monitor
    return None


def monitor_for_rect(rect, monitors) -> Optional[Dict]:
    """Monitor holding the rect's centre, or None when the
    centre is on no enumerated monitor (disconnected display,
    stale geometry): unknown, never the primary by default."""
    parsed = _rect(rect)
    if parsed is None:
        return None
    centre = (parsed[0] + parsed[2] / 2.0,
              parsed[1] + parsed[3] / 2.0)
    return monitor_for_point(centre, monitors)


def snap_rect(action: str, rect, monitors
              ) -> Optional[Tuple[int, int, int, int]]:
    """Expected rect after a snap/maximize on the window's own
    monitor work area (taskbar excluded), or None."""
    monitor = monitor_for_rect(rect, monitors)
    if monitor is None:
        return None
    _full, work = _monitor_rects(monitor)
    if work is None:
        return None
    x, y, w, h = work
    half_w, half_h = w / 2.0, h / 2.0
    shapes = {
        "snap_left": (x, y, half_w, h),
        "snap_right": (x + half_w, y, half_w, h),
        "snap_top_left": (x, y, half_w, half_h),
        "snap_top_right": (x + half_w, y, half_w, half_h),
        "snap_bottom_left": (x, y + half_h, half_w, half_h),
        "snap_bottom_right": (x + half_w, y + half_h,
                              half_w, half_h),
        "maximize": (x, y, w, h),
    }
    shape = shapes.get(action)
    return _int_rect(shape) if shape else None


def move_rect_to_monitor(rect, source, target
                         ) -> Optional[Tuple[int, int, int, int]]:
    """Rect moved to ``target`` monitor: relative position in
    the source work area preserved, size preserved unless it
    exceeds the target work area (then clamped inside it --
    a window restored onto a disconnected/smaller display
    must never land off-screen)."""
    parsed = _rect(rect)
    _sf, source_work = _monitor_rects(source)
    _tf, target_work = _monitor_rects(target)
    if parsed is None or source_work is None \
            or target_work is None:
        return None
    x, y, w, h = parsed
    sx, sy, sw, sh = source_work
    tx, ty, tw, th = target_work
    w, h = min(w, tw), min(h, th)
    rel_x = (x - sx) / sw if sw else 0.0
    rel_y = (y - sy) / sh if sh else 0.0
    new_x = tx + rel_x * tw
    new_y = ty + rel_y * th
    new_x = min(max(new_x, tx), tx + tw - w)
    new_y = min(max(new_y, ty), ty + th - h)
    return _int_rect((new_x, new_y, w, h))


def _identity(window) -> Optional[Tuple[int, int, str]]:
    """(hwnd, pid, process-or-"") or None.  hwnd+pid are the
    identity; process is corroboration that must agree when
    both sides know it (a failed process read is unknown, not
    a different app, and a reused hwnd lands on a new pid)."""
    if not isinstance(window, dict):
        return None
    hwnd, pid = window.get("hwnd"), window.get("pid")
    process = window.get("process")
    if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
            or hwnd <= 0 or isinstance(pid, bool) \
            or not isinstance(pid, int) or pid <= 0:
        return None
    if process is not None and not isinstance(process, str):
        return None
    # Path vs basename and .exe suffix are lane spellings
    # of one process (crazy140), not an identity change;
    # hwnd+pid remain the identity either way.
    name = (process or "").strip().lower() \
        .replace("\\", "/").rsplit("/", 1)[-1]
    if name.endswith(".exe"):
        name = name[:-4]
    return hwnd, pid, name


def _same_identity(a, b) -> bool:
    ia, ib = _identity(a), _identity(b)
    if ia is None or ib is None:
        return False
    return ia[0] == ib[0] and ia[1] == ib[1] and (
        not ia[2] or not ib[2] or ia[2] == ib[2])


def _edge_tolerance(monitor) -> float:
    """Invisible-border tolerance scaled by monitor DPI: the
    resize border is ~7px a side at 100% and grows with
    scaling, so a fixed 16px falsely fails 200% snaps while
    a half-vs-quarter miss stays far outside at any DPI."""
    dpi = monitor.get("dpi") if isinstance(monitor, dict) \
        else None
    if isinstance(dpi, bool) or not isinstance(dpi, (int, float)) \
            or not math.isfinite(float(dpi)) \
            or not 48 <= float(dpi) <= 768:
        return EDGE_TOLERANCE
    return EDGE_TOLERANCE * float(dpi) / 96.0


def _rect_close(a: Rect, b: Rect,
                tol: float = EDGE_TOLERANCE) -> bool:
    return all(abs(a[i] - b[i]) <= tol for i in range(4))


def _same_monitor(a, b) -> bool:
    if a is b:
        return True
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    name_a, name_b = a.get("name"), b.get("name")
    if isinstance(name_a, str) and name_a \
            and isinstance(name_b, str) and name_b:
        return name_a == name_b
    rect_a, _ = _monitor_rects(a)
    rect_b, _ = _monitor_rects(b)
    return rect_a is not None and rect_a == rect_b


def _monitor_centre(monitor) -> Optional[Tuple[float, float]]:
    rect, _work = _monitor_rects(monitor)
    if rect is None:
        return None
    return rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0


def verify_window_action(action: str, before, after,
                         monitors: Sequence = ()
                         ) -> Tuple[bool, str]:
    """(ok, reason): did THIS window reach the asked state?

    ``after`` is the target window's read-back state (None =
    absent from enumeration).  Identity mismatch, cloaked
    (other virtual desktop), hung, fullscreen-exclusive and
    modal-child states fail honestly instead of reading as
    success beside a sent chord."""
    action = str(action or "").strip().lower()
    before_id = _identity(before)
    if before_id is None:
        return False, "window identity unknown before action"
    if action == "close":
        if after is None:
            return True, "window absent after close"
        if isinstance(after, dict) \
                and after.get("owner_hwnd") == before_id[0]:
            return False, ("modal child of the target is open; "
                           "the window is not closed")
        if _same_identity(after, before):
            return False, "same window still present after close"
        return False, ("a different window is foreground; "
                       "close of the target is unproven")
    after_id = _identity(after)
    if after_id is None:
        return False, "window identity unknown after action"
    if not _same_identity(after, before):
        return False, ("window identity changed "
                       f"({before_id[2] or before_id[0]} -> "
                       f"{after_id[2] or after_id[0]}); "
                       "focus steal or wrong window")
    if after.get("cloaked") is True:
        return False, ("window is cloaked (another virtual "
                       "desktop); state here is unproven")
    if after.get("responding") is False:
        return False, "window is not responding (hung)"
    if action == "minimize":
        return (True, "window minimized") \
            if after.get("minimized") is True else \
            (False, "window is not minimized after the chord")
    if action == "restore":
        # Proven normal state only (crazy140): missing or
        # corrupt minimized/maximized is unknown, and
        # unknown never verifies a restore.
        if after.get("minimized") is not False:
            return False, "window is not proven un-minimized"
        if after.get("maximized") is not False:
            return False, "window is not proven un-maximized"
        return True, "window restored to a normal state"
    if action == "always_on_top":
        return (True, "window is topmost") \
            if after.get("topmost") is True else \
            (False, "window is not topmost after the action")
    if action in _SNAP_ACTIONS or action == "maximize":
        if after.get("minimized") is True:
            return False, "window is minimized, not placed"
        if after.get("fullscreen") is True:
            return False, ("fullscreen-exclusive window "
                           "ignored the placement chord")
        after_rect = _rect(after.get("rect"))
        if after_rect is None:
            return False, "window rect unreadable after action"
        # A snap stays on the window's own monitor: a perfect
        # snap rect on ANOTHER monitor is a different window's
        # placement / a monitor steal, never this snap.
        before_mon = monitor_for_rect(before.get("rect"),
                                      monitors)
        after_mon = monitor_for_rect(after_rect, monitors)
        if before_mon is not None and after_mon is not None \
                and not _same_monitor(before_mon, after_mon):
            return False, ("window snapped on a different "
                           "monitor than it started on; "
                           "placement unproven")
        anchor = before_mon or after_mon
        expected = snap_rect(
            action,
            before.get("rect") if before_mon else after_rect,
            monitors)
        if expected is None:
            return False, ("no monitor work area contains the "
                           "window; placement unproven")
        if _rect_close(after_rect,
                       tuple(float(v) for v in expected),
                       _edge_tolerance(anchor)):
            return True, f"window geometry matches {action}"
        return False, (f"window rect {after_rect} does not "
                       f"match {action} geometry {expected}")
    if action in ("move_monitor", "move_monitor_left",
                  "move_monitor_right"):
        before_mon = monitor_for_rect(before.get("rect"),
                                      monitors)
        after_mon = monitor_for_rect(after.get("rect"),
                                     monitors)
        if before_mon is None or after_mon is None:
            return False, ("monitor of the window is unknown; "
                           "move unproven")
        if _same_monitor(before_mon, after_mon):
            return False, ("window is still on the same "
                           "monitor (single display or the "
                           "chord was ignored)")
        if action in ("move_monitor_left",
                      "move_monitor_right"):
            centre_b = _monitor_centre(before_mon)
            centre_a = _monitor_centre(after_mon)
            if centre_b is None or centre_a is None:
                return False, "monitor direction unproven"
            # Direction is about the display layout, not just
            # centre ordering: a monitor above (centre slightly
            # left of a wider main) is not the left monitor.
            rect_b, _ = _monitor_rects(before_mon)
            if action == "move_monitor_left" and not (
                    centre_a[0] < centre_b[0]
                    and rect_b is not None
                    and centre_a[0] < rect_b[0] + rect_b[2] / 4):
                return False, ("window did not move to a "
                               "monitor on the left")
            if action == "move_monitor_right" and not (
                    centre_a[0] > centre_b[0]
                    and rect_b is not None
                    and centre_a[0] > rect_b[0]
                    + rect_b[2] * 3 / 4):
                return False, ("window did not move to a "
                               "monitor on the right")
        if after.get("minimized") is True:
            return False, "window minimized, not moved"
        before_rect = _rect(before.get("rect"))
        after_rect = _rect(after.get("rect"))
        if before.get("maximized") is True:
            # A maximized window stays maximized on the new
            # display; landing small is a restore, not a move.
            expected = snap_rect("maximize", after_rect,
                                 monitors)
            if expected is None or after_rect is None \
                    or not _rect_close(
                        after_rect,
                        tuple(float(v) for v in expected),
                        _edge_tolerance(after_mon)):
                return False, ("maximized window did not land "
                               "maximized on the new monitor")
        elif before_rect is not None and after_rect is not None:
            # Size is preserved, rescaled by the DPI ratio
            # between displays (100% -> 150% grows the rect);
            # a wildly different size is another placement.
            dpi_b = before_mon.get("dpi")
            dpi_a = after_mon.get("dpi")
            ratio = 1.0
            if isinstance(dpi_b, (int, float)) \
                    and isinstance(dpi_a, (int, float)) \
                    and not isinstance(dpi_b, bool) \
                    and not isinstance(dpi_a, bool) \
                    and 48 <= float(dpi_b) <= 768 \
                    and 48 <= float(dpi_a) <= 768:
                ratio = float(dpi_a) / float(dpi_b)
            tol = _edge_tolerance(after_mon) * 2
            # Either physical size preserved or DPI-rescaled
            # is the same window moved (apps differ on
            # WM_DPICHANGED); a wild resize is neither.
            def _size_ok(scale):
                return abs(after_rect[2]
                           - before_rect[2] * scale) <= tol \
                    and abs(after_rect[3]
                            - before_rect[3] * scale) <= tol
            if not (_size_ok(1.0) or _size_ok(ratio)):
                # Clamped to a smaller work area is honest.
                _full, work = _monitor_rects(after_mon)
                clamped = work is not None and (
                    after_rect[2] <= work[2] + tol
                    and after_rect[3] <= work[3] + tol
                    and (before_rect[2] * ratio > work[2]
                         or before_rect[3] * ratio > work[3]))
                if not clamped:
                    return False, (
                        "window size changed beyond DPI "
                        "rescaling on the new monitor; move "
                        "unproven")
        return True, "window centre is on another monitor"
    return False, f"unknown window action {action!r}"


_BADGE_RE = re.compile(r"^\(\d+\)\s*")


def _norm_title(title) -> str:
    text = title if isinstance(title, str) else ""
    text = _BADGE_RE.sub("", text.strip())
    return " ".join(text.lower().split())


def resolve_window_target(windows, query: str
                          ) -> Tuple[Optional[Dict], str]:
    """One running window for ``query`` or (None, reason).

    Taskbar pinned entries are not running windows, badge
    counts are not identity, cloaked windows live on another
    desktop, and a prefix shared by similar titles is
    ambiguous: all refuse rather than guess (alt-tab/taskbar
    thumbnail identity)."""
    needle = _norm_title(query)
    if not needle:
        return None, "empty window query"
    rows = [w for w in (windows or []) if isinstance(w, dict)]
    # The same window enumerated twice is one window, not an
    # ambiguous twin; distinct identities stay distinct.
    seen_ids = set()
    running = []
    for w in rows:
        ident = _identity(w)
        if ident is None or w.get("running") is False:
            continue
        key = (ident[0], ident[1])
        if key in seen_ids:
            continue
        seen_ids.add(key)
        running.append(w)
    exact = [w for w in running
             if _norm_title(w.get("title")) == needle]
    prefix = [w for w in running
              if _norm_title(w.get("title")).startswith(needle)]
    # Filename-in-title queries ("notes.txt" in "notes.txt -
    # Notepad") are a weaker tier: only consulted when no
    # exact/prefix window exists, ambiguity still refuses.
    substring = [w for w in running
                 if needle in _norm_title(w.get("title"))]
    matches = exact or prefix or substring
    visible = [w for w in matches if w.get("cloaked") is not True]
    if matches and not visible:
        return None, ("window is on another virtual desktop "
                      "(cloaked here)")
    if len(visible) > 1:
        return None, (f"ambiguous: {len(visible)} windows "
                      "match that title")
    if visible:
        return visible[0], "unique running window"
    if any(w.get("pinned") is True
           and _norm_title(w.get("title")).startswith(needle)
           for w in rows):
        return None, ("only a pinned taskbar entry matches; "
                      "the app is not running")
    return None, "no running window matches"


def target_stale(planned, current,
                 tol: float = EDGE_TOLERANCE) -> bool:
    """True when the planned target can no longer be acted on
    blind: gone, identity changed (focus steal / hwnd reuse),
    minimized/cloaked, or moved/resized by the user mid-task
    beyond tolerance.  Re-observe instead of clicking stale
    coordinates."""
    if _identity(planned) is None \
            or not _same_identity(current, planned):
        return True
    if current.get("minimized") is True \
            or current.get("cloaked") is True \
            or current.get("responding") is False:
        return True
    planned_rect = _rect(planned.get("rect"))
    current_rect = _rect(current.get("rect"))
    if planned_rect is None or current_rect is None:
        return True
    return not _rect_close(planned_rect, current_rect, tol)


def point_occluded(point, target, windows) -> bool:
    """True when a window in front of ``target`` (topmost PiP,
    always-on-top helper, modal) covers ``point``: a click
    there would hit the occluder, not the target.  Z-order is
    enumeration order (front first); a topmost window counts
    wherever it sits in the list."""
    if not isinstance(point, (list, tuple)) or len(point) != 2 \
            or any(isinstance(v, bool)
                   or not isinstance(v, (int, float))
                   or not math.isfinite(float(v))
                   or abs(v) > 100000 for v in point):
        return True  # unknown point: never click blind
    if _identity(target) is None:
        return True  # unknown target: never click blind
    rows = [w for w in (windows or []) if isinstance(w, dict)]
    if not any(_same_identity(w, target) for w in rows):
        # Target absent from enumeration (crazy140): its
        # z-order is unknown, so no point is proven clear.
        return True

    def covers(window) -> bool:
        if _same_identity(window, target):
            return False
        if window.get("minimized") is True \
                or window.get("cloaked") is True \
                or window.get("running") is False:
            return False
        rect = _rect(window.get("rect"))
        if rect is None:
            # A front window with unreadable geometry may
            # cover the point (crazy140): unknown occludes.
            return _identity(window) is not None
        return _contains(
            rect, float(point[0]), float(point[1]))

    # Topmost band floats above the normal band wherever the
    # enumeration lists it (PiP / always-on-top helper).
    if any(w.get("topmost") is True and covers(w) for w in rows):
        return True
    for window in rows:
        if _same_identity(window, target):
            break  # reached the target in z-order
        if covers(window):
            return True
    return False


def layout_restore_plan(saved, current, monitors=()
                        ) -> List[Dict[str, Any]]:
    """Restore-previous-layout plan: one row per saved window.

    Only exact identity (hwnd+pid+process) is restored; a
    reused hwnd is skipped, never moved.  A saved rect whose
    monitor is gone is clamped into a remaining work area and
    flagged ``adjusted`` instead of restored off-screen."""
    current_by_id = {}
    duplicate_current = set()
    for window in current or []:
        ident = _identity(window)
        if ident is not None:
            key = (ident[0], ident[1])
            if key in current_by_id:
                duplicate_current.add(key)
            current_by_id[key] = window
    saved_counts: Dict[Tuple[int, int], int] = {}
    for window in saved or []:
        ident = _identity(window)
        if ident is not None:
            key = (ident[0], ident[1])
            saved_counts[key] = saved_counts.get(key, 0) + 1
    monitors = list(monitors or [])
    rows: List[Dict[str, Any]] = []
    for window in saved or []:
        ident = _identity(window)
        if ident is None:
            continue
        row: Dict[str, Any] = {"hwnd": ident[0],
                               "action": "skip",
                               "adjusted": False,
                               "rect": None,
                               "reason": ""}
        key = (ident[0], ident[1])
        if saved_counts.get(key, 0) > 1 \
                or key in duplicate_current:
            # Two saved rects / two live windows for one
            # identity: which to restore is a guess.
            row["reason"] = "duplicate window identity"
            rows.append(row)
            continue
        live = current_by_id.get(key)
        if live is not None and not _same_identity(live, window):
            live = None
        if live is None:
            row["reason"] = ("window gone or hwnd reused by "
                             "another app")
            rows.append(row)
            continue
        saved_rect = _rect(window.get("rect"))
        if saved_rect is None:
            row["reason"] = "saved rect unreadable"
            rows.append(row)
            continue
        if monitors and monitor_for_rect(saved_rect,
                                         monitors) is None:
            # Its display disconnected: clamp into the first
            # remaining work area, honestly flagged.
            _full, work = _monitor_rects(monitors[0])
            if work is None:
                row["reason"] = "no remaining monitor work area"
                rows.append(row)
                continue
            clamped = move_rect_to_monitor(
                saved_rect,
                {"rect": saved_rect, "work_area": saved_rect},
                monitors[0])
            row.update(action="restore", adjusted=True,
                       rect=clamped,
                       reason="saved monitor disconnected; "
                              "clamped to remaining display")
            rows.append(row)
            continue
        row.update(action="restore",
                   rect=_int_rect(saved_rect),
                   reason="exact identity still live")
        rows.append(row)
    return rows


# ------------------------------------------------------- enumeration
# Surface enumeration -> judge rows (crazy99).  Duck-typed so
# WindowInfoLite, MonitorInfo, overlay Monitor and plain
# dicts all normalise through one strict path: corrupt
# identity/geometry becomes unknown (None / missing), never
# a plausible-looking default.

MAX_STATE_WINDOWS = 128
MAX_STATE_MONITORS = 16

_BOOL_FIELDS = ("foreground", "minimized", "maximized",
                "cloaked", "topmost", "fullscreen", "pinned",
                "running")


def _clean_int(value) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value <= 2 ** 63 - 1 else None


def _clean_text(value, cap: int) -> str:
    if not isinstance(value, str):
        return ""
    text = "".join(ch if ch >= " " and ch != "\x7f" else " "
                   for ch in value)
    return text.strip()[:cap]


def window_row(info) -> Optional[Dict[str, Any]]:
    """One enumerated window as a judge row, or None when the
    row carries no usable identity at all.  Frame-host (UWP)
    windows identify by their child process/pid: the shared
    ApplicationFrameHost owner identifies nothing."""
    if info is None or isinstance(info, (str, bytes, list,
                                        tuple, int, float,
                                        bool)):
        return None

    def get(name, default=None):
        if isinstance(info, dict):
            return info.get(name, default)
        return getattr(info, name, default)

    hwnd = _clean_int(get("hwnd"))
    process = _clean_text(
        get("app_process") or get("child_process")
        or get("process"), 128).lower()
    pid = _clean_int(get("pid"))
    child_pid = _clean_int(get("child_pid"))
    raw_process = _clean_text(get("process"), 128).lower()
    if raw_process == "applicationframehost.exe" and child_pid:
        pid = child_pid
    if hwnd is None and pid is None and not process:
        return None
    rect = _rect(get("rect"))
    row: Dict[str, Any] = {
        "hwnd": hwnd or 0,
        "pid": pid or 0,
        "process": process,
        "title": _clean_text(get("title"), 256),
        "rect": rect,
        "owner_hwnd": _clean_int(get("owner_hwnd")) or 0,
    }
    for name in _BOOL_FIELDS:
        value = get(name)
        # Only exact booleans are facts; "true"/1 is unknown
        # and reads as not-True in every judge.
        row[name] = value if isinstance(value, bool) else None
    responding = get("responding")
    row["responding"] = responding \
        if isinstance(responding, bool) else None
    return row


def _xyxy_to_xywh(value) -> Optional[Rect]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    vals = []
    for v in value:
        if isinstance(v, bool) \
                or not isinstance(v, (int, float)) \
                or abs(v) > 100000 \
                or not math.isfinite(float(v)):
            return None
        vals.append(float(v))
    left, top, right, bottom = vals
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def monitor_row(info) -> Optional[Dict[str, Any]]:
    """One enumerated monitor as a judge row (xywh), or None.

    Dicts already carry xywh ``rect``/``work_area`` (the
    window_state shape); MonitorInfo objects carry xyxy
    tuples; overlay Monitor objects carry Rect-like
    ``rect``/``work_rect`` with x/y/w/h and a DPI ``scale``."""
    if info is None or isinstance(info, (str, bytes, list,
                                        tuple, int, float,
                                        bool)):
        return None
    if isinstance(info, dict):
        rect = _rect(info.get("rect"))
        if rect is None:
            return None
        work = _rect(info.get("work_area")) or rect
        dpi = info.get("dpi")
        return {
            "name": _clean_text(info.get("name"), 80),
            "rect": rect, "work_area": work,
            "dpi": int(dpi) if isinstance(dpi, (int, float))
            and not isinstance(dpi, bool)
            and math.isfinite(float(dpi))
            and 48 <= float(dpi) <= 768 else None,
            "primary": info.get("primary") is True,
        }
    rect_obj = getattr(info, "rect", None)
    if rect_obj is not None and hasattr(rect_obj, "x"):
        rect = _rect((getattr(rect_obj, "x", None),
                      getattr(rect_obj, "y", None),
                      getattr(rect_obj, "w", None),
                      getattr(rect_obj, "h", None)))
        if rect is None:
            return None
        work_obj = getattr(info, "work_rect", None)
        work = _rect((getattr(work_obj, "x", None),
                      getattr(work_obj, "y", None),
                      getattr(work_obj, "w", None),
                      getattr(work_obj, "h", None))) \
            if work_obj is not None else rect
        scale = getattr(info, "scale", None)
        dpi = None
        if isinstance(scale, (int, float)) \
                and not isinstance(scale, bool) \
                and math.isfinite(float(scale)) \
                and 0.5 <= float(scale) <= 8.0:
            dpi = int(round(float(scale) * 96))
        return {
            "name": _clean_text(getattr(info, "name", ""), 80),
            "rect": rect, "work_area": work or rect,
            "dpi": dpi,
            "primary": getattr(info, "primary", False) is True,
        }
    rect = _xyxy_to_xywh(rect_obj)
    if rect is None:
        return None
    work = _xyxy_to_xywh(getattr(info, "work_area", None)) \
        or rect
    dpi = getattr(info, "dpi", None)
    return {
        "name": _clean_text(getattr(info, "name", ""), 80),
        "rect": rect, "work_area": work,
        "dpi": int(dpi) if isinstance(dpi, (int, float))
        and not isinstance(dpi, bool)
        and math.isfinite(float(dpi))
        and 48 <= float(dpi) <= 768 else None,
        "primary": getattr(info, "primary", False) is True,
    }


def build_window_state(windows, monitors=(),
                       complete: bool = True) -> Dict[str, Any]:
    """Bounded enumeration snapshot for an Observation.

    ``complete`` is only True when the surface enumerated
    without truncation/failure AND every row fit: absence
    from an incomplete snapshot proves nothing (close
    verification depends on that distinction)."""
    raw_windows = list(windows) \
        if isinstance(windows, (list, tuple)) else []
    raw_monitors = list(monitors) \
        if isinstance(monitors, (list, tuple)) else []
    rows = []
    dropped = 0
    for info in raw_windows:
        row = window_row(info)
        if row is None:
            dropped += 1
            continue
        if len(rows) >= MAX_STATE_WINDOWS:
            dropped += 1
            continue
        rows.append(row)
    mons = []
    for info in raw_monitors:
        mon = monitor_row(info)
        if mon is None:
            dropped += 1
            continue
        if len(mons) >= MAX_STATE_MONITORS:
            dropped += 1
            continue
        mons.append(mon)
    return {"windows": rows, "monitors": mons,
            "complete": complete is True and dropped == 0}


def sanitize_window_state(value) -> Dict[str, Any]:
    """Re-validate a window_state mapping (Observation
    construction, fake surfaces): same bounds as
    build_window_state, corrupt rows dropped and completeness
    downgraded, titles bounded.  {} when nothing usable."""
    if not isinstance(value, dict) or not value:
        return {}
    windows = value.get("windows")
    monitors = value.get("monitors")
    if not isinstance(windows, (list, tuple)) \
            and not isinstance(monitors, (list, tuple)):
        return {}
    state = build_window_state(
        windows if isinstance(windows, (list, tuple)) else [],
        monitors if isinstance(monitors, (list, tuple)) else [],
        complete=value.get("complete") is True)
    if not state["windows"] and not state["monitors"]:
        # Enumeration ran and found nothing / failed: keep the
        # completeness fact, it decides close verification.
        return {"windows": [], "monitors": [],
                "complete": state["complete"]}
    return state


def foreground_row(state) -> Optional[Dict[str, Any]]:
    if not isinstance(state, dict):
        return None
    found = []
    seen = set()
    for row in state.get("windows") or []:
        if isinstance(row, dict) \
                and row.get("foreground") is True:
            ident = _identity(row)
            if ident is not None and ident[:2] not in seen:
                seen.add(ident[:2])
                found.append(row)
    # Two distinct foreground windows is corrupt focus
    # evidence (crazy140): guessing the first is a wrong-
    # window action waiting to happen.
    return found[0] if len(found) == 1 else None
