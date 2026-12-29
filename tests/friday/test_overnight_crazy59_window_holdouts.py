"""Overnight crazy59 window/monitor holdouts.

Probed at 9a668386: "minimize karo" planned nothing while
"maximize karo" did; "show task view" planned launching an app
named Task View; snap quarters, Marathi snap directions,
half-screen with a side, move-to-other-monitor and alt-tab
shapes planned nothing; every window chord step carried no
expectation, so the executor verified a bare "key sent" even
when the window did not move (fullscreen/modal/hung/focus
steal); and there was no exact window identity + geometry
read-back (negative-coordinate monitors, DPI work areas,
cloaked/other-desktop, modal child, hung, topmost occluder,
taskbar pinned-vs-running, similar titles, user-moved stale
target, layout restore with reused hwnd / disconnected
monitor).
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep


def plan(command):
    p = match_desktop_command(command)
    if p is None:
        return None
    return p.routine, p.args, [
        (s.action, s.target, s.expect) for s in p.steps]


# ------------------------------------------------------- planner shapes
@pytest.mark.parametrize("command,key,action", [
    ("minimize karo", "win+down", "minimize"),
    ("minimise kar do", "win+down", "minimize"),
    ("window minimize kar", "win+down", "minimize"),
    ("maximize kar", "win+up", "maximize"),
    ("window davikade snap kar", "win+left", "snap_left"),
    ("window ujavikade snap kar", "win+right", "snap_right"),
    ("window left aadhi screen karo", "win+left", "snap_left"),
    ("aadhi screen right side karo", "win+right", "snap_right"),
    ("window dusri screen pe bhejo", "win+shift+right",
     "move_monitor"),
    ("move this window to the second monitor",
     "win+shift+right", "move_monitor"),
    ("move window to next monitor", "win+shift+right",
     "move_monitor"),
    ("window dusrya screen var pathav", "win+shift+right",
     "move_monitor"),
    ("move window to left monitor", "win+shift+left",
     "move_monitor_left"),
    ("left wali screen pe window bhejo", "win+shift+left",
     "move_monitor_left"),
    ("show task view", "win+tab", "task_view"),
    ("task view kholo", "win+tab", "task_view"),
    ("alt tab karo", "alt+tab", "switch_previous"),
    ("switch to the previous window", "alt+tab",
     "switch_previous"),
    ("dusri window pe jao", "alt+tab", "switch_previous"),
])
def test_window_shapes_plan_chord_with_expect(command, key, action):
    got = plan(command)
    assert got is not None, command
    routine, args, steps = got
    assert routine == "window_control"
    assert args.get("action") == action
    assert steps == [("key", key, f"window:{action}")]


@pytest.mark.parametrize("command,keys,action", [
    ("snap window to top left", ["win+left", "win+up"],
     "snap_top_left"),
    ("snap the window to bottom right", ["win+right", "win+down"],
     "snap_bottom_right"),
    ("window ko upar left snap karo", ["win+left", "win+up"],
     "snap_top_left"),
    ("window khali ujavikade snap kar",
     ["win+right", "win+down"], "snap_bottom_right"),
])
def test_snap_quarters_plan_two_chords(command, keys, action):
    got = plan(command)
    assert got is not None, command
    _routine, args, steps = got
    assert args.get("action") == action
    assert [s[1] for s in steps] == keys
    # Only the final chord carries the end-state expectation:
    # the intermediate half-snap is not the asked quarter.
    assert steps[-1][2] == f"window:{action}"


@pytest.mark.parametrize("command,action", [
    ("minimize the window", "minimize"),
    ("maximize this window", "maximize"),
    ("close the window", "close"),
    ("snap window left", "snap_left"),
    ("show desktop", "show_desktop"),
])
def test_existing_window_shapes_carry_expect(command, action):
    got = plan(command)
    assert got is not None
    assert got[2][-1][2] == f"window:{action}"


@pytest.mark.parametrize("command", [
    # No native chord / state-dependent flip: honest unplanned,
    # never a blind toggle.
    "keep this window always on top",
    "window upar rakho hamesha",
    "window hamesha upar theva",
    "restore the window",
    "window restore karo",
    "unminimize the window",
    "make this window fullscreen",
    "window full screen karo",
    # "exit fullscreen" superseded by crazy108 media
    # round: it is the proven fullscreen_off state step.
    # Ambiguous side / named non-foreground target / taskbar
    # and virtual-desktop surgery have no identity proof here.
    "aadhi screen karo",
    "window aadhi screen karo",
    "chrome minimize karo",
    "notepad window maximize karo",
    "pin chrome to taskbar",
    "chrome taskbar pe pin karo",
    "unpin chrome from taskbar",
    "move window to next desktop",
    "window dusre desktop pe bhejo",
    "new virtual desktop banao",
    "hide the taskbar",
    "center the window",
    "window beech me lao",
    "close all windows",
    "sab windows band karo",
    # Negation and neighbours.
    "window left snap mat karo",
    "dusri screen pe mat bhejo",
    "don't minimize the window",
])
def test_unprovable_window_shapes_stay_unplanned(command):
    assert plan(command) is None, command


def test_snapchat_neighbour_is_app_open_not_snap():
    got = plan("snapchat kholo")
    assert got is not None and got[0] == "open_app"


# ------------------------------------------------- executor read-back
# crazy99: observations carry the enumerated window_state
# (identity + monitors); verification judges the exact window.
_IDENTITIES = {"editor.exe": (11, 100), "mail.exe": (22, 101),
               "explorer.exe": (5, 50), "chat.exe": (23, 102)}


def obs(title="Notes - Editor", process="editor.exe",
        rect=(100, 100, 1200, 800), minimized=False, work=None,
        background=()):
    from friday.human.window_state import build_window_state
    geo = {"window_rect_screen": list(rect),
           "window_minimized": minimized}
    if work is not None:
        geo["monitor_work_area"] = list(work)
    hwnd, pid = _IDENTITIES.get(process, (31, 200))
    windows = [{"hwnd": hwnd, "pid": pid, "process": process,
                "title": title, "rect": rect,
                "foreground": True, "minimized": minimized,
                "maximized": False, "cloaked": False,
                "topmost": False, "responding": True,
                "fullscreen": False}]
    for bg_title, bg_process, bg_rect, bg_min in background:
        bg_hwnd, bg_pid = _IDENTITIES.get(bg_process, (32, 201))
        windows.append({
            "hwnd": bg_hwnd, "pid": bg_pid,
            "process": bg_process, "title": bg_title,
            "rect": bg_rect, "foreground": False,
            "minimized": bg_min, "maximized": False,
            "cloaked": False, "topmost": False,
            "responding": True, "fullscreen": False})
    monitors = [{"name": f"observed-{work[0]}-{work[1]}",
                 "rect": work, "work_area": work, "dpi": 96}] \
        if work is not None else []
    return Observation(
        "desktop", title, "", (), "", geometry=geo,
        process=process,
        window_state=build_window_state(windows, monitors))


def verify(action, before, after, output="key win+left sent"):
    step = RoutineStep("key", "win+left",
                       expect=f"window:{action}")
    return HumanOperator._verify(step, before, after, output)[0]


WORK = (0, 0, 1920, 1040)


def test_snap_left_exact_geometry_passes():
    before = obs(work=WORK)
    after = obs(rect=(0, 0, 960, 1040), work=WORK)
    assert verify("snap_left", before, after) is True


def test_snap_left_no_move_sent_only_fails():
    # Fullscreen/modal/hung window ignored the chord: a bare
    # "sent" is not a snapped window.
    before = obs(work=WORK)
    assert verify("snap_left", before, obs(work=WORK)) is False


def test_snap_left_wrong_side_fails():
    before = obs(work=WORK)
    after = obs(rect=(960, 0, 960, 1040), work=WORK)
    assert verify("snap_left", before, after) is False


def test_snap_quarter_exact_and_half_only_fails():
    before = obs(work=WORK)
    quarter = obs(rect=(0, 0, 960, 520), work=WORK)
    half = obs(rect=(0, 0, 960, 1040), work=WORK)
    assert verify("snap_top_left", before, quarter) is True
    assert verify("snap_top_left", before, half) is False


def test_snap_on_negative_coordinate_monitor():
    work = (-1920, 0, 1920, 1040)
    before = obs(rect=(-1500, 100, 1000, 700), work=work)
    after = obs(rect=(-1920, 0, 960, 1040), work=work)
    assert verify("snap_left", before, after) is True
    # Same size on the primary monitor is a different window
    # placement, not this snap.
    wrong = obs(rect=(0, 0, 960, 1040), work=work)
    assert verify("snap_left", before, wrong) is False


def test_maximize_exact_work_area_and_fullscreen_distinct():
    before = obs(work=WORK)
    after = obs(rect=WORK, work=WORK)
    assert verify("maximize", before, after) is True
    assert verify("maximize", before, obs(work=WORK)) is False


def test_minimize_requires_foreground_change_or_minimized():
    before = obs()
    # Foreground moved on AND the target row reads minimized.
    other = obs(title="Mail", process="mail.exe",
                rect=(0, 0, 1920, 1040),
                background=[("Notes - Editor", "editor.exe",
                             (100, 100, 1200, 800), True)])
    assert verify("minimize", before, other) is True
    assert verify("minimize", before, obs()) is False
    assert verify("minimize", before,
                  obs(minimized=True)) is True


def test_close_modal_save_dialog_is_not_closed():
    before = obs()
    dialog = obs(title="Save changes?", process="editor.exe",
                 rect=(600, 400, 700, 300))
    assert verify("close", before, dialog) is False
    other = obs(title="Mail", process="mail.exe")
    assert verify("close", before, other) is True
    # Identical twin behind: identity ambiguous, not proof.
    assert verify("close", before, obs()) is False


def test_move_monitor_requires_centre_on_other_monitor():
    before = obs(rect=(100, 100, 1000, 700), work=WORK)
    moved = obs(rect=(2020, 100, 1000, 700),
                work=(1920, 0, 1920, 1040))
    assert verify("move_monitor", before, moved) is True
    # Single monitor: chord no-ops, sent-only must fail.
    assert verify("move_monitor", before,
                  obs(rect=(100, 100, 1000, 700),
                      work=WORK)) is False
    # Focus steal to a different app is not our window moved.
    stolen = obs(title="Chat", process="chat.exe",
                 rect=(2020, 100, 1000, 700),
                 work=(1920, 0, 1920, 1040))
    assert verify("move_monitor", before, stolen) is False


def test_switch_previous_and_task_view_identity():
    before = obs()
    other = obs(title="Mail", process="mail.exe")
    assert verify("switch_previous", before, other) is True
    assert verify("switch_previous", before, obs()) is False
    task_view = obs(
        title="Task View", process="explorer.exe",
        background=[("Notes - Editor", "editor.exe",
                     (100, 100, 1200, 800), False)])
    assert verify("task_view", before, task_view) is True
    assert verify("task_view", before, obs()) is False


def test_show_desktop_toggle_back_is_not_shown():
    before = obs()
    desktop = obs(title="", process="explorer.exe",
                  rect=(0, 0, 1920, 1080),
                  background=[("Notes - Editor", "editor.exe",
                               (100, 100, 1200, 800), True)])
    assert verify("show_desktop", before, desktop) is True
    assert verify("show_desktop", before, obs()) is False


def test_window_verify_rejects_failure_text():
    before = obs(work=WORK)
    after = obs(rect=(0, 0, 960, 1040), work=WORK)
    assert verify("snap_left", before, after,
                  output="key not sent: failed") is False


# ------------------------------------------- pure window_state module
def ws():
    from friday.human import window_state
    return window_state


MONITORS = [
    {"name": "left", "rect": (-1920, 0, 1920, 1080),
     "work_area": (-1920, 0, 1920, 1040), "dpi": 144},
    {"name": "main", "rect": (0, 0, 2560, 1440),
     "work_area": (0, 0, 2560, 1400), "dpi": 96,
     "primary": True},
]


def win(hwnd=11, pid=100, process="editor.exe",
        title="Notes - Editor", rect=(100, 100, 1200, 800),
        **kw):
    base = {"hwnd": hwnd, "pid": pid, "process": process,
            "title": title, "rect": rect, "foreground": True,
            "minimized": False, "maximized": False,
            "cloaked": False, "topmost": False,
            "responding": True, "fullscreen": False}
    base.update(kw)
    return base


def test_monitor_lookup_negative_coords_and_disconnected():
    m = ws()
    assert m.monitor_for_rect((-1500, 100, 800, 600),
                              MONITORS)["name"] == "left"
    assert m.monitor_for_rect((100, 100, 800, 600),
                              MONITORS)["name"] == "main"
    # Window straddling the seam belongs to the monitor holding
    # its centre; a rect on a disconnected monitor is unknown.
    assert m.monitor_for_rect((-400, 100, 800, 600),
                              MONITORS)["name"] == "main"
    assert m.monitor_for_rect((5000, 100, 800, 600),
                              MONITORS) is None
    assert m.monitor_for_rect((100, 100, 800, 600), []) is None


def test_snap_rect_uses_work_area_of_own_monitor():
    m = ws()
    assert m.snap_rect("snap_left", (-1500, 100, 800, 600),
                       MONITORS) == (-1920, 0, 960, 1040)
    assert m.snap_rect("snap_bottom_right",
                       (100, 100, 800, 600),
                       MONITORS) == (1280, 700, 1280, 700)
    assert m.snap_rect("snap_left", (5000, 0, 800, 600),
                       MONITORS) is None


def test_move_to_monitor_preserves_and_clamps_size():
    m = ws()
    # Relative position preserved across a DPI/size change.
    moved = m.move_rect_to_monitor((1280, 700, 640, 350),
                                   MONITORS[1], MONITORS[0])
    assert moved[0] < 0 and moved[2] == 640
    assert moved[0] + moved[2] <= 0
    # Oversized window clamps inside the smaller work area.
    big = m.move_rect_to_monitor((0, 0, 2560, 1400),
                                 MONITORS[1], MONITORS[0])
    assert big == (-1920, 0, 1920, 1040)


def test_verify_window_action_exact_identity_geometry():
    m = ws()
    before = win()
    snapped = win(rect=(0, 0, 1280, 1400))
    ok, _ = m.verify_window_action(
        "snap_left", before, snapped, monitors=MONITORS)
    assert ok is True
    # Same geometry, different hwnd: focus steal / wrong window.
    ok, reason = m.verify_window_action(
        "snap_left", before, win(hwnd=99, rect=(0, 0, 1280, 1400)),
        monitors=MONITORS)
    assert ok is False and "identity" in reason
    # hwnd reused by another pid/process is not our window.
    ok, _ = m.verify_window_action(
        "snap_left", before,
        win(pid=200, process="chat.exe", rect=(0, 0, 1280, 1400)),
        monitors=MONITORS)
    assert ok is False
    # Unchanged rect beside a sent chord fails.
    ok, _ = m.verify_window_action(
        "snap_left", before, win(), monitors=MONITORS)
    assert ok is False


@pytest.mark.parametrize("after_kw,action", [
    ({"cloaked": True}, "snap_left"),
    ({"responding": False}, "snap_left"),
    ({"fullscreen": True}, "snap_left"),
    ({"minimized": True}, "maximize"),
])
def test_verify_window_action_honest_states(after_kw, action):
    m = ws()
    after = win(rect=(0, 0, 1280, 1400), **after_kw)
    ok, _reason = m.verify_window_action(
        action, win(), after, monitors=MONITORS)
    assert ok is False


def test_verify_minimize_close_restore_topmost():
    m = ws()
    before = win()
    assert m.verify_window_action(
        "minimize", before, win(minimized=True))[0] is True
    assert m.verify_window_action(
        "minimize", before, win())[0] is False
    assert m.verify_window_action(
        "close", before, None)[0] is True
    # Modal child owned by the target: not closed.
    modal = win(hwnd=12, title="Save changes?", owner_hwnd=11,
                rect=(600, 400, 700, 300))
    assert m.verify_window_action(
        "close", before, modal)[0] is False
    assert m.verify_window_action(
        "always_on_top", before, win(topmost=True))[0] is True
    assert m.verify_window_action(
        "always_on_top", before, win())[0] is False
    assert m.verify_window_action(
        "restore", win(minimized=True), win())[0] is True
    assert m.verify_window_action(
        "restore", win(minimized=True),
        win(minimized=True))[0] is False


def test_resolve_target_similar_titles_and_taskbar_states():
    m = ws()
    windows = [
        win(hwnd=1, title="Report - Editor"),
        win(hwnd=2, pid=101, title="Report final - Editor"),
        # Pinned taskbar entry: not a running window.
        {"hwnd": 0, "pid": 0, "process": "mail.exe",
         "title": "Mail", "rect": (), "pinned": True,
         "running": False},
        # Badge count is not identity.
        win(hwnd=3, pid=102, process="chat.exe",
            title="(3) Chat", foreground=False),
        # Other virtual desktop: cloaked, not clickable here.
        win(hwnd=4, pid=103, process="notes.exe",
            title="Notes", cloaked=True, foreground=False),
    ]
    got, reason = m.resolve_window_target(windows, "Report")
    assert got is None and "ambiguous" in reason
    got, _ = m.resolve_window_target(windows, "Report final")
    assert got["hwnd"] == 2
    got, reason = m.resolve_window_target(windows, "Mail")
    assert got is None  # pinned-only is not running
    got, _ = m.resolve_window_target(windows, "Chat")
    assert got["hwnd"] == 3
    got, reason = m.resolve_window_target(windows, "Notes")
    assert got is None and "desktop" in reason


def test_stale_target_user_moved_or_focus_stolen():
    m = ws()
    planned = win()
    assert m.target_stale(planned, win()) is False
    # User dragged it mid-task: re-verify, never click stale.
    assert m.target_stale(
        planned, win(rect=(900, 500, 1200, 800))) is True
    assert m.target_stale(planned, win(hwnd=42)) is True
    assert m.target_stale(planned, None) is True


def test_click_point_occluded_by_topmost_pip():
    m = ws()
    target = win(rect=(0, 0, 1000, 800))
    pip = win(hwnd=7, pid=107, process="video.exe",
              title="Picture in picture",
              rect=(700, 500, 300, 200), topmost=True,
              foreground=False)
    assert m.point_occluded((800, 600), target,
                            [target, pip]) is True
    assert m.point_occluded((100, 100), target,
                            [target, pip]) is False
    # A minimized occluder covers nothing.
    pip_min = dict(pip, minimized=True)
    assert m.point_occluded((800, 600), target,
                            [target, pip_min]) is False


def test_layout_restore_plan_identity_and_disconnect():
    m = ws()
    saved = [
        win(hwnd=1, rect=(100, 100, 800, 600)),
        win(hwnd=2, pid=101, process="mail.exe", title="Mail",
            rect=(-1500, 100, 800, 600)),
        win(hwnd=3, pid=102, process="chat.exe", title="Chat",
            rect=(200, 200, 600, 500)),
    ]
    current = [
        win(hwnd=1, rect=(0, 0, 1920, 1040)),
        win(hwnd=2, pid=101, process="mail.exe", title="Mail",
            rect=(0, 0, 800, 600)),
        # hwnd 3 reused by a different app: never restore onto it.
        win(hwnd=3, pid=999, process="game.exe", title="Game",
            rect=(0, 0, 800, 600)),
    ]
    # Left monitor disconnected: only main remains.
    plan_rows = m.layout_restore_plan(saved, current,
                                      monitors=[MONITORS[1]])
    by_hwnd = {r["hwnd"]: r for r in plan_rows}
    assert by_hwnd[1]["action"] == "restore"
    assert by_hwnd[1]["rect"] == (100, 100, 800, 600)
    # Saved rect was on the gone monitor: clamped into the
    # remaining work area and flagged, not restored off-screen.
    assert by_hwnd[2]["action"] == "restore"
    assert by_hwnd[2]["adjusted"] is True
    assert by_hwnd[2]["rect"][0] >= 0
    assert by_hwnd[3]["action"] == "skip"


def test_surface_chord_allowlist_window_chords():
    from friday.human.surfaces import DesktopSurface
    for chord in (("win", "tab"), ("win", "shift", "left"),
                  ("win", "shift", "right"), ("alt", "tab")):
        assert chord in DesktopSurface._CHORDS
    # Still a closed list: no arbitrary win chords.
    assert ("win", "shift", "up") not in DesktopSurface._CHORDS


def test_snap_invisible_border_tolerance_not_half():
    m = ws()
    before = win()
    # Invisible resize border: a few px past the work edge is
    # the same snapped placement.
    bordered = win(rect=(-7, 0, 1294, 1407))
    assert m.verify_window_action(
        "snap_left", before, bordered,
        monitors=MONITORS)[0] is True
    # A third-width window is not a half snap.
    third = win(rect=(0, 0, 853, 1400))
    assert m.verify_window_action(
        "snap_left", before, third, monitors=MONITORS)[0] is False


def test_executor_snap_without_work_area_unverified():
    # crazy99: no monitor work area enumerated = placement
    # unverified; a relative geometry change is not a pass
    # (a twin/other app produces the same hint).
    before = obs()
    after = obs(rect=(0, 0, 700, 1040))
    assert verify("snap_left", before, after) is False
    assert verify("snap_left", before, obs()) is False
