"""Overlay24 smoke-fix holdouts (unseen songs/apps/files).

Shapes generalised from the overlay22 PC smoke: pointer warped
by a pointer-free app-open, next landing a same title+artist
short version after a blank before-identity read-back, media
final half-occluded, reopen erroring after the exact file was
already back, vision counters=0 beside ambiguity/error.
"""
from __future__ import annotations

import time

import pytest

import pc_text20_tasks as harness
from friday.human.pointer_layout import PointerCommandGuard
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.human.vision_loop import VisionClosedLoop
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeDesktop, FakeWindow, make_surface)
from tests.friday.test_vision_closed_loop_holdouts import (
    FakeCapture, FakeVision, frame_bytes, verdict)


def vision_loop():
    capture = FakeCapture(frame_bytes(text="now playing"))
    loop = VisionClosedLoop(
        capture=capture,
        ocr=lambda path, region: [("Velvet Static", (0, 0, 9, 9))],
        vision=FakeVision(verdict(label="Velvet Static")))
    return loop, capture


# ------------------------------------------------------------- pointer
class Pointer:
    def __init__(self, pos=(300, 400)):
        self.pos = pos

    def guard(self, **kwargs):
        return PointerCommandGuard(
            lambda: self.pos,
            lambda p: setattr(self, "pos", tuple(p)), **kwargs)


def test_pointer_os_warp_restored():
    pointer = Pointer()
    with pointer.guard() as guard:
        pointer.pos = (900, 850)  # single teleport, no landing
    assert pointer.pos == (300, 400)
    assert guard.attribution == "os-warp-returned"
    assert "attribution=os-warp-returned" in guard.evidence


def test_pointer_user_glide_left_alone():
    pointer = Pointer()
    with pointer.guard() as guard:
        for point in [(350, 430), (430, 500), (540, 590),
                      (680, 700)]:
            pointer.pos = point
            guard.observe(point)
    assert pointer.pos == (680, 700)
    assert guard.attribution == "user-moved"
    assert guard.user_moved


def test_pointer_jarvis_landing_restored():
    pointer = Pointer()
    with pointer.guard() as guard:
        pointer.pos = (700, 300)
        guard.expect((700, 300))
    assert pointer.pos == (300, 400)
    assert guard.attribution == "jarvis-returned"


def test_pointer_no_move():
    pointer = Pointer()
    with pointer.guard() as guard:
        pass
    assert pointer.pos == (300, 400)
    assert guard.attribution == "no-move"


class WarpAudio(FakeAudio):
    def __init__(self, pointer, mode):
        super().__init__(MediaState(
            "Copper Lane", "The Bells", True, "Spotify.exe",
            position_s=40.0, duration_s=200.0))
        self.pointer = pointer
        self.mode = mode

    def media(self, action, prefer_app=""):
        if action == "pause" and self.mode == "warp":
            self.pointer.pos = (1111, 888)
        elif action == "pause" and self.mode == "user":
            for point in [(360, 440), (450, 520),
                          (560, 620), (700, 740)]:
                self.pointer.pos = point
                time.sleep(0.04)
        return super().media(action, prefer_app=prefer_app)


def pointer_surface(mode):
    pointer = Pointer()
    audio = WarpAudio(pointer, mode)
    surface, _now = make_surface(audio, FakeWindow())
    surface._pointer_guard_factory = pointer.guard
    return surface, pointer


def test_command_pointer_warp_returned_with_evidence():
    surface, pointer = pointer_surface("warp")
    out = surface.media_control("pause")
    assert pointer.pos == (300, 400)
    assert "attribution=os-warp-returned" in out


def test_command_pointer_user_move_attributed_not_yanked():
    surface, pointer = pointer_surface("user")
    out = surface.media_control("pause")
    assert pointer.pos == (700, 740)
    assert "attribution=user-moved" in out


def test_harness_user_moved_pointer_is_unverified_not_fail():
    res = harness.CmdResult(
        "pause", http=200,
        response={"answer": "pointer[attribution=user-moved]"},
        real_pointer_moved=True,
        pointer_start=[300, 400], pointer_end=[700, 740])
    checks = {c.name: c for c in harness.common_checks(
        res, expect_card=False)}
    assert checks["real_pointer_not_moved_or_returned"].ok is None


# ---------------------------------------------------------------- next
class QueueAudio(FakeAudio):
    """Presses land the queued states in order."""

    def __init__(self, initial, queue):
        super().__init__(initial)
        self.queue = list(queue)
        self.presses = 0

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action in ("next", "previous"):
            self.presses += 1
            if self.queue:
                self.media_state = self.queue.pop(0)
        elif action == "play":
            self.media_state.playing = True
        return "evidence: playback"


def state(title, artist, pos, dur, album=""):
    return MediaState(title, artist, True, "Spotify.exe",
                      position_s=pos, duration_s=dur, album=album)


def test_next_blank_before_uses_remembered_identity():
    # Track ends: before read-back blank, landing is a short
    # same title+artist version, then a genuinely new track.
    audio = QueueAudio(
        state("Velvet Static", "June Arrows", 250.0, 260.0,
              "First Pressing"),
        [state("Velvet Static", "June Arrows", 2.0, 31.0,
               "Autumn Mix"),
         state("Harbour Signal", "Mina Vale", 1.0, 190.0,
               "Harbour")])
    surface, _now = make_surface(audio, FakeWindow())
    loop, capture = vision_loop()
    surface._vision_loop = loop
    surface.media_control("now_playing")  # remember identity
    audio.media_state = MediaState("", "", False, "Spotify.exe")
    out = surface.media_control("next")
    assert "Harbour Signal" in out
    assert "version_skips=1" in out
    assert "remembered identity" in out
    assert audio.presses == 2
    # Identity ambiguity consulted pixels.
    assert capture.regions
    assert "captures=0" not in out.split("vision-counters[")[1][:60]


def test_next_unknown_before_no_false_pass():
    audio = QueueAudio(
        MediaState("", "", False, "Spotify.exe"),
        [state("Paper Comet", "The Ferns", 1.0, 180.0)])
    surface, _now = make_surface(audio, FakeWindow())
    loop, capture = vision_loop()
    surface._vision_loop = loop
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    text = str(excinfo.value)
    assert "before-identity unknown" in text
    assert "unverified" in text
    assert audio.presses == 1
    assert capture.regions


def test_next_identical_duplicate_early_restart_skipped():
    # Same album AND duration, pre-press only 6s in: restart
    # behind schedule is still a version, not the next track.
    audio = QueueAudio(
        state("Amber Circuit", "Low Parade", 6.0, 200.0, "Same"),
        [state("Amber Circuit", "Low Parade", 0.5, 200.0, "Same"),
         state("Winter Arcade", "Sable Club", 1.0, 175.0)])
    surface, _now = make_surface(audio, FakeWindow())
    out = surface.media_control("next")
    assert "Winter Arcade" in out
    assert "version_skips=1" in out


def test_next_ineffective_press_not_counted_as_version():
    # Position advancing on schedule = press did nothing;
    # methods cycle and it errors honestly, never passes.
    audio = QueueAudio(
        state("Amber Circuit", "Low Parade", 60.0, 200.0),
        [])
    surface, _now = make_surface(audio, FakeWindow())
    surface.press_key = lambda key: "key"
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("next")


# ---------------------------------------------------- media foreground
def test_volume_leaves_media_window_foreground():
    infos = [
        WindowInfoLite(9, "Calculator", 3, "calculatorapp.exe",
                       foreground=True, rect=(700, 0, 900, 950)),
        WindowInfoLite(42, "Spotify Free", 2, "spotify.exe",
                       foreground=False, rect=(0, 0, 1500, 950)),
    ]

    def focuser(hwnd):
        from dataclasses import replace
        infos[:] = [replace(info, foreground=info.hwnd == hwnd)
                    for info in infos]
        return True

    class VolumeAudio(FakeAudio):
        def volume_control(self, action, value=""):
            return "evidence: volume set"

    audio = VolumeAudio(state(
        "Copper Lane", "The Bells", 40.0, 200.0))
    now = [0.0]
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(FakeWindow()),
        launcher=lambda *a, **k: "opened",
        window_lister=lambda: list(infos),
        audio=audio, sleeper=lambda s: None,
        clock=lambda: now[0], window_focuser=focuser)
    out = surface.volume_control("set", "40")
    assert infos[1].foreground
    assert "media window foreground" in out


# --------------------------------------------------------------- reopen
def reopen_surface(tmp_path, *, selected=True):
    target = tmp_path / "harbour-notes-7q.txt"
    target.write_text("first line\nsecond line\n",
                      encoding="utf-8", newline="")
    infos = [WindowInfoLite(
        77, f"{target.name} - Notepad", 7, "notepad.exe",
        foreground=True, rect=(100, 100, 900, 700))]
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(FakeWindow()),
        launcher=lambda *a, **k: "opened",
        window_lister=lambda: list(infos),
        audio=FakeAudio(), sleeper=lambda s: None,
        clock=lambda: 0.0,
        window_focuser=lambda hwnd: True)
    loop, capture = vision_loop()
    surface._vision_loop = loop
    # Conclusive end state (fix93): exact tab selected AND
    # editor content exact against disk.
    from types import SimpleNamespace
    editor = FakeWindow()
    editor.elements = [SimpleNamespace(
        element_info=SimpleNamespace(
            name="", control_type="Edit"),
        iface_value=SimpleNamespace(
            CurrentValue="first line\nsecond line\n"))]
    surface._select_exact_file_tab = (
        lambda filename, budget_s=2.0:
        (editor, object(), selected))
    surface._blocking_dialog_after = (
        lambda raw, budget_s=3.0:
        "could not verify modal scan (inconclusive)")
    return surface, target, capture


def test_reopen_error_after_attempt_rescued_by_end_state(tmp_path):
    surface, target, capture = reopen_surface(tmp_path)

    def boom(path):
        surface._reopen_attempted = True
        raise SurfaceUnavailable(
            "close/reopen exceeded its time budget before "
            "verifying no modal blocks it")

    surface._close_and_reopen_file_inner = boom
    out = surface.close_and_reopen_file(str(target))
    assert "end state verified" in out
    assert target.name in out
    assert capture.regions  # error ambiguity consulted pixels
    assert "captures=0" not in out.split("vision-counters[")[1][:60]


def test_reopen_error_before_attempt_not_rescued(tmp_path):
    surface, target, _capture = reopen_surface(tmp_path)

    def boom(path):
        raise SurfaceUnavailable("tab close blocked by unsaved")

    surface._close_and_reopen_file_inner = boom
    with pytest.raises(SurfaceUnavailable):
        surface.close_and_reopen_file(str(target))


def test_reopen_error_unverified_end_state_still_errors(tmp_path):
    surface, target, capture = reopen_surface(
        tmp_path, selected=False)

    def boom(path):
        surface._reopen_attempted = True
        raise SurfaceUnavailable("reopen budget exceeded")

    surface._close_and_reopen_file_inner = boom
    with pytest.raises(SurfaceUnavailable):
        surface.close_and_reopen_file(str(target))
    assert capture.regions


# ------------------------------------- overlay26 windows encoding/paths
# Keep in sync with the PC installer pytest target list. On
# Windows the locale encoding is cp1252 and str(Path) uses
# backslashes, so a bare read_text() on a UTF-8 source file
# (panel.html, vision_loop.py: bytes cp1252 cannot decode)
# raises UnicodeDecodeError there while passing on the VM,
# and a "a/b" in str(path) check silently never matches.
_INSTALLER_PYTEST_TARGETS = (
    "tests/friday/test_overlay24_smoke_fix_holdouts.py",
    "tests/friday/test_overlay23_merge_holdouts.py",
    "tests/friday/test_audit_resid_a_settings.py",
    "tests/friday/test_audit_resid_b_security.py",
    "tests/friday/test_audit_resid_c_vision_holdouts.py",
    "tests/friday/test_audit_resid_d.py",
    "tests/friday/test_overlay22_line_ending_holdouts.py",
    "tests/friday/test_overlay21_desktop_awareness_holdouts.py",
    "tests/friday/test_overlay20_smoke_fix_holdouts.py",
    "tests/friday/test_overlay19_smoke_fix_holdouts.py",
    "tests/friday/test_audit_line_fixes.py",
    "tests/friday/test_vision_closed_loop_holdouts.py",
    "tests/friday/test_overlay17_general_holdouts.py",
    "tests/friday/test_overlay16_general_holdouts.py",
    "tests/friday/test_overlay15_general_holdouts.py",
    "tests/friday/test_overlay14_general_holdouts.py",
    "tests/friday/test_foreground_visibility_holdouts.py",
    "tests/friday/test_text20_fix_media.py",
    "tests/friday/test_desktop_actions_t02.py",
    "tests/friday/test_spotify_ad_playback_holdouts.py",
    "tests/friday/test_privacy_occlusion_holdouts.py",
    "tests/friday/test_spotify_promo_pointer_holdouts.py",
    "tests/friday/test_spotify_exact_match.py",
    "tests/friday/test_t10_dialog_scan_evidence_holdouts.py",
    "tests/friday/test_privacy_fail_closed_holdouts.py",
    "tests/friday/test_t10_round2_host_dialog_holdouts.py",
    "tests/friday/test_t10_exact_tab_privacy_holdouts.py",
    "tests/friday/test_modal_t10_latency_holdouts.py",
    "tests/friday/test_smoke_cursor_progress.py",
    "tests/friday/test_smoke_defects_general.py",
    "tests/friday/test_modal_cursor_holdouts.py",
    "tests/friday/test_modal_cancel_holdouts.py",
    "tests/friday/test_cursor_label_general.py",
)


def test_installer_targets_windows_encoding_and_paths():
    """Every installer-run test file is cp1252/backslash safe.

    AST guard, general form: explicit encoding on text reads
    and writes (plus newline="" so fixture bytes do not gain
    CRLF on Windows), explicit encoding on text subprocesses
    and builtin open(), no forward-slash literal compared
    against str(path) (use as_posix()/replace-normalising),
    and no cwd-relative Path literal for repo files (anchor
    at __file__ so the run directory cannot matter).
    """
    import ast
    from pathlib import Path, PureWindowsPath

    # The separator trap itself, simulated on any platform.
    win = PureWindowsPath(r"C:\repo\friday\profile\registry.py")
    needle = "profile/registry"
    assert needle not in str(win)
    assert needle in win.as_posix()

    repo = Path(__file__).resolve().parents[2]
    # The concrete cp1252 trap: panel.html is UTF-8 source.
    (repo / "friday/ui/panel.html").read_bytes().decode("utf-8")

    offenders = []
    for rel in _INSTALLER_PYTEST_TARGETS:
        path = repo / rel
        assert path.is_file(), rel
        tree = ast.parse(path.read_text(encoding="utf-8"),
                         filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                operands = [node.left] + list(node.comparators)
                for op, left, right in zip(
                        node.ops, operands, operands[1:]):
                    if not isinstance(op, (ast.In, ast.NotIn,
                                           ast.Eq, ast.NotEq)):
                        continue
                    for const, other in ((left, right),
                                         (right, left)):
                        if (isinstance(const, ast.Constant)
                                and isinstance(const.value, str)
                                and "/" in const.value
                                and isinstance(other, ast.Call)
                                and isinstance(other.func, ast.Name)
                                and other.func.id == "str"):
                            offenders.append(
                                f"{rel}:{node.lineno} slash "
                                "literal vs str(path)")
                continue
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            attr = func.attr if isinstance(
                func, ast.Attribute) else None
            name = func.id if isinstance(func, ast.Name) else None
            kws = {k.arg: k.value for k in node.keywords}
            where = f"{rel}:{node.lineno}"
            if attr == "read_text" and "encoding" not in kws:
                offenders.append(f"{where} read_text no encoding")
            elif attr == "write_text" and not (
                    {"encoding", "newline"} <= set(kws)):
                offenders.append(
                    f"{where} write_text no encoding/newline")
            elif name == "open":
                mode = ""
                if len(node.args) > 1 and isinstance(
                        node.args[1], ast.Constant):
                    mode = str(node.args[1].value)
                elif "mode" in kws and isinstance(
                        kws["mode"], ast.Constant):
                    mode = str(kws["mode"].value)
                if "b" not in mode and "encoding" not in kws:
                    offenders.append(f"{where} open no encoding")
            elif attr in ("run", "Popen", "check_output") and (
                    "text" in kws or "universal_newlines" in kws
                    ) and "encoding" not in kws:
                offenders.append(
                    f"{where} subprocess text no encoding")
            elif name == "Path" and node.args and isinstance(
                    node.args[0], ast.Constant) and isinstance(
                    node.args[0].value, str):
                literal = node.args[0].value
                if not (literal.startswith(("/", "\\"))
                        or (len(literal) > 2
                            and literal[1] == ":")):
                    offenders.append(
                        f"{where} cwd-relative Path literal")
    assert offenders == [], offenders
