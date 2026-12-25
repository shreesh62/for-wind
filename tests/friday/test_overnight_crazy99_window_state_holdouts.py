"""Overnight crazy99 window-state surface enumeration holdouts.

crazy59 judges were inventoried dead (suite68): observation
carried no hwnd/pid/process, no monitor work area, no z-order
window list, so verification fell back to relative hints
(title/process change, geometry grew/shrank).  These holdouts
pin the wired contract: surfaces enumerate identity +
monitors into the observation, executor verification judges
the exact window, wrong/stale/reused identity and wrong-
monitor geometry fail, and unavailable enumeration is an
honest unverified, never a relative pass.
"""
from __future__ import annotations

import math

import pytest

from friday.human import window_state as ws
from friday.human.desktop_routines import match_desktop_command
from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface
from friday.windows.app_launch import WindowInfoLite

# Left monitor: 150% DPI, taskbar bottom.  Main: 100%, taskbar
# left (work area offset in x).  Above: negative y.
LEFT = {"name": "left", "rect": (-1920, 0, 1920, 1080),
        "work_area": (-1920, 0, 1920, 1040), "dpi": 144}
MAIN = {"name": "main", "rect": (0, 0, 2560, 1440),
        "work_area": (64, 0, 2496, 1440), "dpi": 96,
        "primary": True}
ABOVE = {"name": "above", "rect": (0, -1200, 1920, 1200),
         "work_area": (0, -1200, 1920, 1160), "dpi": 120}
MONS = [LEFT, MAIN, ABOVE]


def row(hwnd=11, pid=100, process="editor.exe",
        title="Notes - Editor", rect=(200, 100, 1200, 800),
        **kw):
    base = {"hwnd": hwnd, "pid": pid, "process": process,
            "title": title, "rect": rect, "foreground": True,
            "minimized": False, "maximized": False,
            "cloaked": False, "topmost": False,
            "responding": True, "fullscreen": False}
    base.update(kw)
    return base


def obs(windows, monitors=MONS, complete=True, title=None):
    fg = next((w for w in windows
               if isinstance(w, dict) and w.get("foreground")),
              windows[0] if windows else None)
    return Observation(
        "desktop", title if title is not None else
        (fg.get("title", "") if isinstance(fg, dict) else ""),
        "", (), "", process=(fg.get("process", "")
                             if isinstance(fg, dict) else ""),
        geometry={"window_rect_screen":
                  list(fg["rect"]) if isinstance(fg, dict)
                  and fg.get("rect") else [],
                  "window_minimized":
                  bool(isinstance(fg, dict)
                       and fg.get("minimized"))},
        window_state=ws.build_window_state(
            windows, monitors, complete=complete))


def verify(action, before, after, output="key sent"):
    step = RoutineStep("key", "win+left",
                       expect=f"window:{action}")
    return HumanOperator._verify(step, before, after, output)


# ------------------------------------------------ enumeration shape
def test_window_row_from_lite_carries_identity_and_state():
    info = WindowInfoLite(
        42, "Doc - Editor", 7, "editor.exe", foreground=True,
        minimized=False, rect=(10, 20, 800, 600),
        maximized=True, cloaked=False, topmost=True,
        responding=False, owner_hwnd=9)
    got = ws.window_row(info)
    assert got["hwnd"] == 42 and got["pid"] == 7
    assert got["process"] == "editor.exe"
    assert got["rect"] == (10.0, 20.0, 800.0, 600.0)
    assert got["maximized"] is True and got["topmost"] is True
    assert got["responding"] is False
    assert got["owner_hwnd"] == 9


def test_window_row_frame_host_uses_child_identity():
    info = WindowInfoLite(
        42, "Calculator", 7, "applicationframehost.exe",
        child_process="calculatorapp.exe", child_pid=8,
        rect=(0, 0, 400, 600))
    got = ws.window_row(info)
    assert got["process"] == "calculatorapp.exe"
    assert got["pid"] == 8  # app pid, not shared frame host


@pytest.mark.parametrize("bad", [
    None, 42, "window", [],
    {"hwnd": "11", "pid": 100, "process": "e.exe"},
    {"hwnd": True, "pid": 100, "process": "e.exe"},
    {"hwnd": 11, "pid": float("nan"), "process": "e.exe"},
])
def test_window_row_corrupt_identity_is_unknown(bad):
    got = ws.window_row(bad)
    assert got is None or ws._identity(got) is None


def test_monitor_row_dict_xywh_and_monitorinfo_xyxy():
    assert ws.monitor_row(MAIN)["work_area"] == \
        (64.0, 0.0, 2496.0, 1440.0)
    from friday.windows.win32 import MonitorInfo
    info = MonitorInfo("\\\\.\\DISPLAY2", (-1920, 0, 0, 1080),
                       (-1920, 0, 0, 1040), dpi=144)
    got = ws.monitor_row(info)
    assert got["rect"] == (-1920.0, 0.0, 1920.0, 1080.0)
    assert got["work_area"] == (-1920.0, 0.0, 1920.0, 1040.0)
    assert got["dpi"] == 144


@pytest.mark.parametrize("bad", [
    None, {}, {"rect": (0, 0, 0, 1080)},
    {"rect": (0, 0, float("nan"), 1080)},
    {"rect": (0, 0, 1920)},
    {"rect": "1920x1080"},
])
def test_monitor_row_corrupt_is_none(bad):
    assert ws.monitor_row(bad) is None


def test_build_window_state_bounds_and_complete_flag():
    state = ws.build_window_state(
        [row(hwnd=i, pid=100 + i) for i in range(1, 300)],
        MONS, complete=True)
    assert len(state["windows"]) <= 128
    # Truncated enumeration cannot prove absence.
    assert state["complete"] is False
    assert len(state["monitors"]) == 3


def test_observation_sanitizes_window_state():
    evil = {"windows": [row(title="x" * 5000),
                        {"hwnd": "bad"}, "junk"],
            "monitors": [MAIN, {"rect": (0, 0, -1, -1)}],
            "complete": "yes"}
    got = Observation("desktop", "t", window_state=evil)
    state = got.window_state
    assert state["complete"] is False  # only exact True
    assert all(len(w["title"]) <= 256
               for w in state["windows"])
    assert len(state["monitors"]) == 1


def test_observation_window_state_default_empty():
    assert Observation("desktop", "t").window_state == {}


# ------------------------------------------------ executor exact lane
def test_snap_left_exact_with_taskbar_offset_work_area():
    before = obs([row()])
    after = obs([row(rect=(64, 0, 1248, 1440))])
    ok, _ = verify("snap_left", before, after)
    assert ok is True
    # Ignoring the left taskbar (x=0) is a different rect.
    off = obs([row(rect=(0, 0, 1280, 1440))])
    assert verify("snap_left", before, off)[0] is False


@pytest.mark.parametrize("action,rect", [
    ("snap_right", (1312, 0, 1248, 1440)),
    ("snap_top_left", (64, 0, 1248, 720)),
    ("snap_top_right", (1312, 0, 1248, 720)),
    ("snap_bottom_left", (64, 720, 1248, 720)),
    ("snap_bottom_right", (1312, 720, 1248, 720)),
    ("maximize", (64, 0, 2496, 1440)),
])
def test_snap_quarters_and_maximize_exact_rects(action, rect):
    assert verify(action, obs([row()]),
                  obs([row(rect=rect)]))[0] is True


def test_snap_on_wrong_monitor_fails():
    # Window was on main; a perfect snap_left on the left
    # monitor is not this window's snap (focus/monitor steal).
    before = obs([row()])
    after = obs([row(rect=(-1920, 0, 960, 1040))])
    ok, reason = verify("snap_left", before, after)
    assert ok is False and "monitor" in reason


def test_snap_negative_and_above_monitors():
    before = obs([row(rect=(-1500, 100, 900, 700))])
    after = obs([row(rect=(-1920, 0, 960, 1040))])
    assert verify("snap_left", before, after)[0] is True
    before2 = obs([row(rect=(200, -1000, 900, 700))])
    after2 = obs([row(rect=(960, -1200, 960, 1160))])
    assert verify("snap_right", before2, after2)[0] is True


def test_snap_dpi_scaled_border_tolerance_boundary():
    # 150% DPI: invisible border scales; ~10px/side overhang
    # is the same placement, 40px is a different rect.
    before = obs([row(rect=(-1500, 100, 900, 700))])
    bordered = obs([row(rect=(-1930, -10, 980, 1060))])
    assert verify("snap_left", before, bordered)[0] is True
    off = obs([row(rect=(-1960, 0, 1040, 1040))])
    assert verify("snap_left", before, off)[0] is False


def test_exact_identity_wrong_window_same_title_fails():
    before = obs([row()])
    twin = obs([row(hwnd=99, pid=200,
                    rect=(64, 0, 1248, 1440))])
    assert verify("snap_left", before, twin)[0] is False


def test_hwnd_reused_by_other_process_fails():
    before = obs([row()])
    reused = obs([row(pid=999, process="game.exe",
                      title="Game", rect=(64, 0, 1248, 1440))])
    assert verify("snap_left", before, reused)[0] is False


def test_minimize_readback_target_row_not_foreground_hint():
    before = obs([row()])
    other = row(hwnd=22, pid=101, process="mail.exe",
                title="Mail", rect=(0, 0, 2000, 1200))
    after = obs([other, row(minimized=True, foreground=False)])
    assert verify("minimize", before, after)[0] is True
    # Foreground moved on but target still unminimized behind:
    # relative hint must not pass over exact data.
    after2 = obs([other, row(foreground=False)])
    assert verify("minimize", before, after2)[0] is False
    # Target gone entirely is closed, not minimized.
    after3 = obs([other])
    assert verify("minimize", before, after3)[0] is False


def test_close_absent_complete_vs_incomplete_enumeration():
    before = obs([row()])
    other = row(hwnd=22, pid=101, process="mail.exe",
                title="Mail")
    assert verify("close", before, obs([other]))[0] is True
    incomplete = obs([other], complete=False)
    ok, reason = verify("close", before, incomplete)
    assert ok is False and "unverif" in reason.lower()
    # Identical twin still present: target hwnd still there.
    assert verify("close", before, obs([row()]))[0] is False


def test_close_modal_child_owned_by_target_fails():
    before = obs([row()])
    modal = row(hwnd=12, title="Save changes?",
                rect=(600, 400, 700, 300), owner_hwnd=11)
    after = obs([modal, row(foreground=False)])
    assert verify("close", before, after)[0] is False


def test_alt_tab_landing_identity():
    before = obs([row()])
    other = row(hwnd=22, pid=101, process="mail.exe",
                title="Mail")
    assert verify("switch_previous", before,
                  obs([other, row(foreground=False)]))[0] is True
    # Same window still foreground: alt-tab did nothing.
    assert verify("switch_previous", before,
                  obs([row()]))[0] is False
    # Landing on a minimized/cloaked window is not a switch.
    assert verify("switch_previous", before, obs(
        [row(hwnd=22, pid=101, process="mail.exe",
             title="Mail", minimized=True)]))[0] is False
    assert verify("switch_previous", before, obs(
        [row(hwnd=22, pid=101, process="mail.exe",
             title="Mail", cloaked=True)]))[0] is False
    # Landing on the desktop shell is not the previous window.
    shell = row(hwnd=5, pid=50, process="explorer.exe",
                title="Program Manager")
    assert verify("switch_previous", before,
                  obs([shell]))[0] is False


def test_move_monitor_direction_and_size():
    before = obs([row(rect=(200, 100, 1200, 800))])
    moved = obs([row(rect=(-1500, 100, 1200, 800))])
    assert verify("move_monitor", before, moved)[0] is True
    assert verify("move_monitor_left", before, moved)[0] is True
    # Moved right/above when left was asked: wrong monitor.
    above = obs([row(rect=(200, -1000, 1200, 800))])
    assert verify("move_monitor_left", before, above)[0] is False
    # Still on main: chord no-op (single-display shape).
    assert verify("move_monitor", before, obs([row()]))[0] \
        is False


def test_move_monitor_maximized_stays_maximized_on_new():
    before = obs([row(rect=(64, 0, 2496, 1440),
                      maximized=True)])
    moved = obs([row(rect=(-1920, 0, 1920, 1040),
                     maximized=True)])
    assert verify("move_monitor", before, moved)[0] is True
    # Maximized window landing small on the new monitor did
    # not preserve its state.
    shrunk = obs([row(rect=(-1500, 100, 800, 600),
                      maximized=False)])
    assert verify("move_monitor", before, shrunk)[0] is False


def test_move_monitor_dpi_resize_within_scale_ratio():
    # 100% -> 150% monitor: OS rescales the window; size
    # growing by the DPI ratio is the same window moved.
    before = obs([row(rect=(200, 100, 800, 500))])
    moved = obs([row(rect=(-1800, 100, 1200, 750))])
    assert verify("move_monitor", before, moved)[0] is True


def test_no_enumeration_is_unverified_not_relative_pass():
    geo = {"window_rect_screen": [200, 100, 1200, 800],
           "window_minimized": False,
           "monitor_work_area": [0, 0, 1920, 1040]}
    before = Observation("desktop", "Notes - Editor",
                         geometry=dict(geo),
                         process="editor.exe")
    geo2 = dict(geo, window_rect_screen=[0, 0, 960, 1040])
    after = Observation("desktop", "Notes - Editor",
                        geometry=geo2, process="editor.exe")
    ok, reason = verify("snap_left", before, after)
    assert ok is False and "unverif" in reason.lower()


def test_partial_enumeration_geometry_corrupt_fails():
    before = obs([row()])
    for bad_rect in [(0, 0, 0, 0), (float("nan"), 0, 960, 1040),
                     (64, 0, -5, 1440), None, "left half"]:
        after = obs([row(rect=bad_rect)])
        assert verify("snap_left", before, after)[0] is False, \
            bad_rect


def test_show_desktop_and_task_view_exact():
    before = obs([row()])
    shell = row(hwnd=5, pid=50, process="explorer.exe",
                title="Program Manager",
                rect=(0, 0, 2560, 1440))
    after = obs([shell, row(minimized=True, foreground=False)])
    assert verify("show_desktop", before, after)[0] is True
    # Win+D toggled back: target foreground unminimized.
    assert verify("show_desktop", before,
                  obs([row()]))[0] is False
    task_view = row(hwnd=6, pid=50, process="explorer.exe",
                    title="Task View")
    assert verify("task_view", before,
                  obs([task_view]))[0] is True
    # A browser tab titled Task View is not Task View.
    tab = row(hwnd=7, pid=60, process="brave.exe",
              title="Task View")
    assert verify("task_view", before, obs([tab]))[0] is False


def test_fullscreen_and_hung_and_cloaked_fail_placement():
    before = obs([row()])
    for kw in ({"fullscreen": True}, {"responding": False},
               {"cloaked": True}, {"minimized": True}):
        after = obs([row(rect=(64, 0, 1248, 1440), **kw)])
        assert verify("snap_left", before, after)[0] is False, kw


# ------------------------------------------------ surface enumeration
class _FakeWin:
    def window_text(self):
        return "Notes - Editor"

    def rectangle(self):
        class R:
            left, top = 200, 100

            @staticmethod
            def width():
                return 1200

            @staticmethod
            def height():
                return 800
        return R()


class _FakeDesktop:
    def active(self):
        return _FakeWin()

    def window(self, **_kw):
        return _FakeWin()


def _surface(windows, monitors=MONS):
    return DesktopSurface(
        desktop_factory=lambda: _FakeDesktop(),
        window_lister=lambda: list(windows),
        monitor_lister=lambda: list(monitors),
        sleeper=lambda _s: None)


def test_surface_observe_enumerates_identity_and_work_area():
    infos = [WindowInfoLite(
        11, "Notes - Editor", 100, "editor.exe",
        foreground=True, rect=(200, 100, 1200, 800)),
        WindowInfoLite(
            22, "Mail", 101, "mail.exe", foreground=False,
            rect=(-1500, 100, 900, 700))]
    got = _surface(infos).observe()
    state = got.window_state
    assert [w["hwnd"] for w in state["windows"]] == [11, 22]
    assert state["complete"] is True
    assert len(state["monitors"]) == 3
    # Foreground window's monitor work area reaches geometry.
    assert got.geometry["monitor_work_area"] == \
        [64.0, 0.0, 2496.0, 1440.0]
    assert got.geometry["window_hwnd"] == 11
    assert got.geometry["window_pid"] == 100


def test_surface_observe_enumeration_failure_is_honest():
    def boom():
        raise RuntimeError("enum exploded")
    surface = DesktopSurface(
        desktop_factory=lambda: _FakeDesktop(),
        window_lister=boom, monitor_lister=boom,
        sleeper=lambda _s: None)
    got = surface.observe()  # never raises
    assert got.window_state.get("complete") is False
    assert surface.last_window_list_error


def test_surface_point_occluded_uses_z_order_and_topmost():
    target = WindowInfoLite(11, "Editor", 100, "editor.exe",
                            foreground=True,
                            rect=(0, 0, 1000, 800))
    pip = WindowInfoLite(7, "PiP", 107, "video.exe",
                         foreground=False, topmost=True,
                         rect=(700, 500, 300, 200))
    surface = _surface([target, pip])
    # Topmost PiP below target in list still floats above.
    assert surface._point_occluded_for_owner(
        (800, 600), 11) is True
    assert surface._point_occluded_for_owner(
        (100, 100), 11) is False
    # Unknown owner / corrupt point: unknown, never exposed.
    assert surface._point_occluded_for_owner(
        (100, 100), 999) is None
    assert surface._point_occluded_for_owner(
        (math.nan, 100), 11) is None


def test_surface_window_rect_for_title_ambiguous_twin():
    a = WindowInfoLite(11, "notes.txt - Notepad", 100,
                       "notepad.exe", rect=(0, 0, 800, 600))
    b = WindowInfoLite(12, "notes.txt - Notepad", 101,
                       "notepad.exe", rect=(900, 0, 800, 600))
    # Two identical titles, neither foreground: do not point
    # at a guessed twin.
    assert _surface([a, b]).window_rect_for_title(
        "notes.txt") is None
    b_fg = WindowInfoLite(12, "notes.txt - Notepad", 101,
                          "notepad.exe", foreground=True,
                          rect=(900, 0, 800, 600))
    assert _surface([a, b_fg]).window_rect_for_title(
        "notes.txt") == (900.0, 0.0, 800.0, 600.0)


def test_resolve_target_substring_tier_and_dedupe():
    windows = [row(hwnd=1, title="My Report - Editor"),
               row(hwnd=2, pid=101, title="Report final - Editor")]
    # Substring-only query matching both titles: ambiguous.
    got, reason = ws.resolve_window_target(windows, "eport")
    assert got is None and "ambiguous" in reason
    # Prefix tier outranks substring neighbours.
    got, _ = ws.resolve_window_target(windows, "Report")
    assert got["hwnd"] == 2
    got, _ = ws.resolve_window_target(windows, "My Report")
    assert got["hwnd"] == 1
    # Same window enumerated twice is one window, not a twin.
    dup = [row(hwnd=1, title="Report - Editor"),
           row(hwnd=1, title="Report - Editor")]
    got, _ = ws.resolve_window_target(dup, "Report - Editor")
    assert got["hwnd"] == 1
    # Two windows, same title, different identity: ambiguous.
    twins = [row(hwnd=1, title="Report - Editor"),
             row(hwnd=2, pid=101, title="Report - Editor")]
    got, reason = ws.resolve_window_target(
        twins, "Report - Editor")
    assert got is None and "ambiguous" in reason


def test_layout_restore_stranded_window_via_awareness():
    moves = []
    saved_infos = [WindowInfoLite(
        11, "Notes - Editor", 100, "editor.exe",
        foreground=True, rect=(-1500, 100, 900, 700))]
    surface = DesktopSurface(
        desktop_factory=lambda: _FakeDesktop(),
        window_lister=lambda: list(saved_infos),
        monitor_lister=lambda: [LEFT, MAIN],
        window_mover=lambda hwnd, x, y, w, h: moves.append(
            (hwnd, x, y, w, h)) or True,
        sleeper=lambda _s: None)
    surface.desktop_awareness_pass(reason="startup",
                                   force=True)
    # Left monitor disconnects; window stranded off-screen.
    saved_infos[0] = WindowInfoLite(
        11, "Notes - Editor", 100, "editor.exe",
        foreground=True, rect=(-1500, 100, 900, 700))
    surface._monitor_lister = lambda: [MAIN]
    result = surface.desktop_awareness_pass(
        reason="wake", force=True)
    assert result.get("layout_restored") == 1
    assert moves and moves[0][0] == 11
    _hwnd, x, _y, w, _h = moves[0]
    assert x >= 64 and x + w <= 64 + 2496  # inside main work


def test_layout_restore_never_moves_reused_hwnd():
    plan = ws.layout_restore_plan(
        [row(hwnd=3, pid=102, process="chat.exe",
             rect=(-1500, 100, 800, 600))],
        [row(hwnd=3, pid=999, process="game.exe",
             title="Game", rect=(-1500, 100, 800, 600))],
        monitors=[MAIN])
    assert plan[0]["action"] == "skip"


def test_layout_restore_duplicate_identity_skips():
    saved = [row(hwnd=1, rect=(100, 100, 800, 600)),
             row(hwnd=1, rect=(200, 200, 800, 600))]
    plan = ws.layout_restore_plan(saved, [row(hwnd=1)],
                                  monitors=MONS)
    assert all(r["action"] == "skip" for r in plan)


# ------------------------------------------------ planner neighbours
@pytest.mark.parametrize("command,action", [
    ("snap window to top left", "snap_top_left"),
    ("window khali ujavikade snap kar", "snap_bottom_right"),
    ("window dusri screen pe bhejo", "move_monitor"),
    ("alt tab karo", "switch_previous"),
    ("minimize karo", "minimize"),
    ("window restore karo", None),
    ("keep this window always on top", None),
    ("make this window fullscreen", None),
    ("chrome minimize karo", None),
    ("snapchat kholo", "open_app"),
])
def test_planner_window_neighbours(command, action):
    plan = match_desktop_command(command)
    if action is None:
        assert plan is None or \
            plan.args.get("action") != "restore"
    elif action == "open_app":
        assert plan is not None and plan.routine == "open_app"
    else:
        assert plan is not None
        assert plan.args.get("action") == action
