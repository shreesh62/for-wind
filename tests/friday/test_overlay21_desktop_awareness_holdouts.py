"""Overlay21 desktop-awareness holdouts (unseen apps/files).

Shapes generalised from the cluttered-desktop failure: session
restore resurrects tabs for deleted JARVIS files + cannot-find
modal beside sensitive neighbours, duplicate app windows stack,
modified/Untitled user tabs must survive every tidy, corrupt
ledger must close nothing, delete must close the tab first.
"""
from __future__ import annotations

import hashlib
import json

from friday.human.desktop_awareness import (
    CleanupLedger, classify_tab, inventory_snapshot,
    plan_duplicate_windows, snapshot_diff)
from friday.human.surfaces import DesktopSurface
from friday.human.vision_loop import VisionClosedLoop
from friday.windows.app_launch import WindowInfoLite
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeDesktop, FakeElement, Rect)
from tests.friday.test_overlay20_smoke_fix_holdouts import (
    HostWindow, modal_elements)
from tests.friday.test_vision_closed_loop_holdouts import (
    FakeCapture, FakeVision, frame_bytes, verdict)


def tab(host, name, *, selected=False, closeable=True):
    element = FakeElement(
        name, "TabItem", selected=selected,
        rect=Rect(120, 110, 180, 28))
    close = FakeElement("Close", "Button",
                        rect=Rect(280, 112, 20, 20))

    def _close():
        if closeable and element in host.elements:
            host.elements.remove(element)
            if name.split()[0].lower() in \
                    host.window_text().lower():
                host._title = "Untitled - Notepad"
                host._jarvis_title = host._title
    close.invoke = _close
    close.click_input = _close
    element.children = lambda: [close]
    element.descendants = lambda: [close]
    return element


def make(host, infos, tmp_path, **kwargs):
    now = [0.0]
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(host),
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: list(infos),
        audio=FakeAudio(),
        sleeper=lambda s: now.__setitem__(0, now[0] + s),
        clock=lambda: now[0],
        window_focuser=lambda hwnd: True,
        cleanup_ledger_path=str(
            tmp_path / "desktop-cleanup-ledger.json"),
        **kwargs)
    return surface, now


def editor_info(hwnd=77, title="keep.txt - Notepad",
                foreground=True, rect=(100, 100, 900, 700)):
    return WindowInfoLite(
        hwnd, title, 7, "notepad.exe",
        foreground=foreground, rect=rect)


# ---------------------------------------------------------- ledger
def test_ledger_persists_and_corrupt_fails_safe(tmp_path):
    path = tmp_path / "ledger.json"
    ledger = CleanupLedger(str(path))
    ledger.record_file(str(tmp_path / "a.txt"), sha256="x")
    ledger.record_launch("Calc", "calc.exe", hwnd=5, pid=9)
    again = CleanupLedger(str(path))
    assert again.owned_basename("a.txt") is not None
    assert again.window_owned(5, 9, "calc.exe")
    # Reused hwnd after reboot (different pid): unproven.
    assert not again.window_owned(5, 99, "calc.exe")
    path.write_text("{corrupt", encoding="utf-8", newline="")
    broken = CleanupLedger(str(path))
    broken.load()
    assert broken.corrupt
    assert broken.owned_basename("a.txt") is None
    verdict_tab = classify_tab(
        "a.txt", broken, file_exists=lambda p: False)
    assert verdict_tab["action"] == "preserve"


def test_classify_tab_proof_matrix(tmp_path):
    ledger = CleanupLedger(str(tmp_path / "l.json"))
    ledger.record_file(str(tmp_path / "notes" / "owned.txt"))
    ledger.record_file(str(tmp_path / "notes" / "live.txt"))
    exists = lambda p: p.endswith("live.txt")  # noqa: E731
    cases = {
        "owned.txt": "close",          # ledger + missing
        "live.txt": "preserve",        # ledger but live file
        "● owned.txt": "preserve",     # modified always wins
        "Untitled": "preserve",
        "Untitled (2)": "preserve",
        "someone-else.txt": "preserve",  # unowned missing
        # marker alone, no ledger dir evidence for its folder:
        "jarvis-random.txt": "close",  # marker+ledger-dir+gone
    }
    for name, want in cases.items():
        got = classify_tab(name, ledger, file_exists=exists)
        assert got["action"] == want, (name, got)
    # Marker with no ledger at all preserves.
    empty = CleanupLedger()
    assert classify_tab(
        "jarvis-random.txt", empty,
        file_exists=lambda p: False)["action"] == "preserve"
    # Keep tab never closes even when ledger-owned+missing.
    assert classify_tab(
        "owned.txt", ledger, file_exists=exists,
        keep_name="owned.txt")["action"] == "preserve"


def test_inventory_diff_and_duplicate_plan(tmp_path):
    infos = [
        WindowInfoLite(1, "Calculator", 10, "calc.exe",
                       foreground=True),
        WindowInfoLite(2, "Calculator", 11, "calc.exe"),
        WindowInfoLite(3, "Calculator", 12, "calc.exe"),
        WindowInfoLite(4, "drawing.png - Paint", 13,
                       "mspaint.exe"),
        WindowInfoLite(5, "drawing.png - Paint", 14,
                       "mspaint.exe"),
    ]
    inv = inventory_snapshot(infos, ts=1.0)
    assert snapshot_diff(None, inv)["new"] == 5
    inv2 = inventory_snapshot(infos[:4], ts=2.0)
    diff = snapshot_diff(inv, inv2)
    assert diff["gone"] == 1 and diff["new"] == 0
    # Persisted snapshot carries hashes, never titles.
    assert "Calculator" not in json.dumps(inv.persisted())
    ledger = CleanupLedger(str(tmp_path / "l.json"))
    ledger.record_launch("Calculator", "calc.exe",
                         hwnd=2, pid=11)
    ledger.record_launch("Paint", "mspaint.exe",
                         hwnd=5, pid=14)
    plan = {item["window"]["hwnd"]: item["action"]
            for item in plan_duplicate_windows(inv, ledger)}
    assert plan[2] == "close"       # proven generic duplicate
    assert plan[3] == "preserve"    # unproven duplicate
    assert plan[5] == "minimize"    # proven, document title


# ------------------------------------------------- awareness passes
def test_startup_reboot_restore_modal_and_stale_tabs(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    keep = tmp_path / "keep.txt"
    keep.write_text("keep\n", encoding="utf-8", newline="")
    state, _ok, neighbour = modal_elements(
        host, missing="gone-note.txt", selected="keep.txt")
    # Replace modal tab set with a fuller restored strip.
    stale = tab(host, "gone-note.txt")
    modified = tab(host, "● edited-note.txt")
    untitled = tab(host, "Untitled")
    host.elements += [stale, modified, untitled]
    infos = [editor_info()]
    surface, _now = make(host, infos, tmp_path)
    ledger = surface._ledger()
    ledger.record_file(str(tmp_path / "gone-note.txt"))
    ledger.record_file(str(tmp_path / "edited-note.txt"))
    result = surface.desktop_awareness_startup()
    assert state["gone"]                      # modal dismissed
    assert result["dismissed"] == 1
    assert result["stale_closed"] == 1        # proven stale only
    assert stale not in host.elements
    assert modified in host.elements          # modified kept
    assert untitled in host.elements          # Untitled kept
    assert neighbour in host.elements         # sensitive kept
    assert neighbour.methods == []            # never touched
    assert result["preserved"] >= 3
    assert "desktop-awareness[inventory=1 modals=1 " \
        "dismissed=1 stale_closed=1" in result["diag"]
    assert "vision-counters[" in result["diag"]


def test_stacked_modals_at_wake(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    surface, _now = make(host, [editor_info()], tmp_path)
    state, _ok, _n = modal_elements(
        host, missing="one.txt", selected="keep.txt")
    orig = host.elements[-1].invoke

    def first():
        orig()
        modal_elements(host, missing="two.txt",
                       selected="keep.txt")
    host.elements[-1].invoke = first
    result = surface.desktop_awareness_startup("wake")
    assert result["modals"] == 2
    assert result["dismissed"] == 2


def test_modal_invoke_fails_fallbacks(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    state, _ok, _n = modal_elements(
        host, missing="gone.txt", selected="keep.txt",
        invoke_works=False, click_works=True)
    surface, _now = make(host, [editor_info()], tmp_path)
    result = surface.desktop_awareness_startup()
    assert state["gone"] and result["dismissed"] == 1


def test_duplicate_windows_close_minimize_preserve(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    host.elements = [tab(host, "keep.txt", selected=True)]
    infos = [
        editor_info(),
        WindowInfoLite(1, "Calculator", 10, "calc.exe"),
        WindowInfoLite(2, "Calculator", 11, "calc.exe"),
        WindowInfoLite(3, "Calculator", 12, "calc.exe"),
        WindowInfoLite(4, "sketch.png - Paint", 13,
                       "mspaint.exe"),
        WindowInfoLite(5, "sketch.png - Paint", 14,
                       "mspaint.exe"),
        WindowInfoLite(6, "IDLE Shell", 15, "pythonw.exe"),
        WindowInfoLite(7, "IDLE Shell", 16, "pythonw.exe"),
    ]
    closed, minimized = [], []

    def closer(hwnd):
        closed.append(hwnd)
        infos[:] = [i for i in infos if i.hwnd != hwnd]
        return True
    surface, _now = make(
        host, infos, tmp_path, window_closer=closer,
        window_minimizer=lambda h: minimized.append(h)
        or True)
    ledger = surface._ledger()
    ledger.record_launch("Calculator", "calc.exe",
                         hwnd=2, pid=11)
    ledger.record_launch("Paint", "mspaint.exe",
                         hwnd=5, pid=14)
    result = surface.desktop_awareness_startup()
    assert closed == [2]            # proven generic duplicate
    assert minimized == [5]         # proven document duplicate
    assert result["closed_windows"] == 1
    assert result["minimized"] == 1
    assert result["duplicates"] == 4
    assert result["preserved"] >= 2  # unproven Calc + IDLE


def test_close_failure_falls_back_to_minimize(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    host.elements = [tab(host, "keep.txt", selected=True)]
    infos = [
        editor_info(),
        WindowInfoLite(1, "Calculator", 10, "calc.exe",
                       foreground=False),
        WindowInfoLite(2, "Calculator", 11, "calc.exe"),
    ]
    minimized = []
    surface, _now = make(
        host, infos, tmp_path,
        window_closer=lambda h: False,
        window_minimizer=lambda h: minimized.append(h)
        or True)
    surface._ledger().record_launch(
        "Calculator", "calc.exe", hwnd=2, pid=11)
    result = surface.desktop_awareness_startup()
    assert minimized == [2] and result["minimized"] == 1


def test_corrupt_ledger_closes_nothing(tmp_path):
    (tmp_path / "desktop-cleanup-ledger.json").write_text(
        "not json", encoding="utf-8", newline="")
    host = HostWindow(title="keep.txt - Notepad")
    stale = tab(host, "jarvis-old-note.txt")
    host.elements = [tab(host, "keep.txt", selected=True),
                     stale]
    infos = [editor_info(),
             WindowInfoLite(1, "Calculator", 10, "calc.exe"),
             WindowInfoLite(2, "Calculator", 11, "calc.exe")]
    closed = []
    surface, _now = make(
        host, infos, tmp_path,
        window_closer=lambda h: closed.append(h) or True)
    result = surface.desktop_awareness_startup()
    assert result["ledger_corrupt"]
    assert result["stale_closed"] == 0
    assert stale in host.elements and closed == []


def test_occlusion_triggers_local_vision(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    neighbour = tab(host, "private-diary.txt")
    host.elements = [tab(host, "keep.txt", selected=True),
                     neighbour]
    infos = [
        editor_info(foreground=False),
        WindowInfoLite(9, "Music", 20, "music.exe",
                       foreground=True,
                       rect=(100, 100, 900, 700)),
    ]
    vision = FakeVision(verdict(label="keep.txt",
                                kind="dialog"))
    loop = VisionClosedLoop(
        capture=FakeCapture(frame_bytes(text="keep")),
        ocr=lambda path, region: [("keep.txt",
                                   (0, 0, 80, 20))],
        vision=vision)
    surface, _now = make(host, infos, tmp_path)
    surface._vision_loop = loop
    result = surface.desktop_awareness_startup()
    assert "captures=1" in result["diag"]
    assert "ocr_calls=1" in result["diag"]
    assert vision.calls == []       # editor crop stays local
    assert neighbour.methods == []


def test_task_start_cache_no_scan_storm(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    host.elements = [tab(host, "keep.txt", selected=True)]
    surface, now = make(host, [editor_info()], tmp_path)
    first = surface.desktop_awareness_pass(reason="open")
    scans = []
    orig = surface._editor_host_windows_direct
    surface._editor_host_windows_direct = (
        lambda *a, **k: scans.append(1) or orig(*a, **k))
    second = surface.desktop_awareness_pass(reason="media")
    assert second["diag"] == first["diag"] and scans == []
    now[0] += 30.0
    surface.desktop_awareness_pass(reason="media")
    assert scans  # cache expires, inventory rechecked


def test_write_evidence_carries_awareness_early(tmp_path):
    host = HostWindow(title="field.txt - Notepad")
    host.elements = [tab(host, "field.txt", selected=True)]
    infos = [editor_info(title="field.txt - Notepad")]
    surface, _now = make(host, infos, tmp_path)
    target = tmp_path / "field.txt"
    out = surface.write_file(str(target), "alpha\n")
    assert out.index("vision-counters[") < 30
    assert "desktop-awareness[inventory=1" in out
    assert out.index("desktop-awareness[") < 420
    # Ledger recorded the created file for future cleanup.
    assert surface._ledger().owned_basename(
        "field.txt") is not None


def test_disabled_toggle_skips_pass(tmp_path):
    host = HostWindow(title="keep.txt - Notepad")
    stale = tab(host, "gone.txt")
    host.elements = [stale]
    surface, _now = make(
        host, [editor_info()], tmp_path,
        desktop_awareness_enabled=False)
    surface._ledger().record_file(str(tmp_path / "gone.txt"))
    assert surface.desktop_awareness_startup() == {}
    assert stale in host.elements


# ------------------------------------------------------- deletion
def test_delete_closes_tab_before_file(tmp_path):
    host = HostWindow(title="note.txt - Notepad")
    note = tmp_path / "note.txt"
    note.write_text("body\n", encoding="utf-8", newline="")
    element = tab(host, "note.txt", selected=True)
    host.elements = [element]
    order = []
    orig_close = element.children()[0].invoke

    def close():
        order.append(("tab", note.exists()))
        orig_close()
    element.children()[0].invoke = close
    element.children()[0].click_input = close
    surface, _now = make(
        host, [editor_info(title="note.txt - Notepad")],
        tmp_path)
    surface._ledger().record_file(
        str(note), sha256=hashlib.sha256(
            b"body\n").hexdigest())
    result = surface.delete_jarvis_file(str(note))
    assert result["deleted"]
    assert order and order[0] == ("tab", True)
    assert not note.exists()
    assert surface._ledger().file_entry(
        str(note))["state"] == "deleted"


def test_delete_blocked_tab_tombstone_then_awareness(tmp_path):
    host = HostWindow(title="note.txt - Notepad")
    note = tmp_path / "note.txt"
    note.write_text("body\n", encoding="utf-8", newline="")
    element = tab(host, "note.txt", selected=True,
                  closeable=False)
    host.elements = [element]
    surface, _now = make(
        host, [editor_info(title="note.txt - Notepad")],
        tmp_path)
    surface._close_tab_by_name = (
        lambda *a, **k: False)
    surface._ledger().record_file(
        str(note), sha256=hashlib.sha256(
            b"body\n").hexdigest())
    result = surface.delete_jarvis_file(str(note))
    assert result["reason"] == "tombstone"
    assert note.exists()  # placeholder: restore finds a file
    # Later awareness closes tombstone tab, then placeholder.
    del surface._close_tab_by_name
    element2 = tab(host, "note.txt", selected=True)
    host.elements = [element2]
    out = surface.desktop_awareness_startup()
    assert out["stale_closed"] == 1
    assert not note.exists()


def test_delete_unproven_refused(tmp_path):
    host = HostWindow(title="user.txt - Notepad")
    note = tmp_path / "user.txt"
    note.write_text("mine\n", encoding="utf-8", newline="")
    host.elements = [tab(host, "user.txt", selected=True)]
    surface, _now = make(host, [editor_info()], tmp_path)
    result = surface.delete_jarvis_file(str(note))
    assert not result["deleted"] and note.exists()


def test_settings_toggle_registered():
    from friday.profile.registry import core_registry
    spec = core_registry()._specs[
        "desktop.awareness_enabled"]
    assert spec.default is True
