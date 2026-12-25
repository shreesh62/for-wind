"""Overnight panel round 2 holdouts: daemon/overlay/ui/voice audit.

Each test pins an intended-vs-actual truth found by literal read:
autostart end-state verification, Windows argv quoting, cursor centre
vs clamped highlight, glyph identity, orb priority, instant-answer
evidence, and speaker enqueue races. Voice stays off: the speaker
test uses injected fakes only, no mic/speaker/model activation.
"""
from __future__ import annotations

from pathlib import Path

from friday.daemon.autostart import AutostartManager, default_spec
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect, TargetGeometry
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import draw_commands
from friday.overlay.wiring import instant_answer_tracked
from friday.voice.streaming import InterruptibleSpeaker

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")

PRESENT = "TaskName: \\JARVIS Daemon\nStatus: Ready\n"
ABSENT = "ERROR: The system cannot find the file specified."


def _manager(responses):
    calls = []

    def runner(argv):
        calls.append(list(argv))
        return responses.pop(0)

    return AutostartManager(runner=runner, platform_name="win32"), calls


def test_uninstall_still_present_is_not_uninstalled():
    mgr, calls = _manager([(0, PRESENT), (0, "SUCCESS"), (0, PRESENT)])
    result = mgr.uninstall()
    assert result == {
        "uninstalled": False, "task": "JARVIS Daemon",
        "detail": "delete reported success but the task is "
                  "still present"}
    assert calls == [
        ["schtasks", "/Query", "/TN", "JARVIS Daemon",
         "/FO", "LIST"],
        ["schtasks", "/Delete", "/TN", "JARVIS Daemon", "/F"],
        ["schtasks", "/Query", "/TN", "JARVIS Daemon",
         "/FO", "LIST"]]


def test_uninstall_unknown_absence_is_not_uninstalled():
    for verify in [(1, "ERROR: Access is denied."), (0, "garbage"),
                   (0, "")]:
        mgr, _ = _manager([(0, PRESENT), (0, "SUCCESS"), verify])
        result = mgr.uninstall()
        assert result["uninstalled"] is False, verify


def test_uninstall_verified_absent_reports_removal():
    mgr, _ = _manager([(0, PRESENT), (0, "SUCCESS: deleted"),
                       (1, ABSENT)])
    result = mgr.uninstall()
    assert result == {"uninstalled": True,
                      "task": "JARVIS Daemon",
                      "detail": "SUCCESS: deleted"}


def test_profile_dir_windows_quoting(tmp_path):
    spec = default_spec(
        tmp_path, profile_dir=Path(r"C:\Users\A B\Jarvis\profile"))
    assert spec.arguments.endswith(
        r'--profile-dir "C:\Users\A B\Jarvis\profile"')
    trailing = default_spec(
        tmp_path, profile_dir=Path("C:\\Users\\A B\\profile\\"))
    assert trailing.arguments.endswith(
        r'--profile-dir "C:\Users\A B\profile\\"')
    quoted = default_spec(
        tmp_path, profile_dir=Path(r'C:\Users\A "B"\profile'))
    assert quoted.arguments.endswith(
        r'--profile-dir "C:\Users\A \"B\"\profile"')


def test_cursor_centre_survives_highlight_clamp():
    cursor = VirtualCursor(monitors=[Monitor(Rect(0, 0, 1100, 800),
                                             primary=True)])
    geo = TargetGeometry(space="uia_screen",
                         bounds=Rect(900, 100, 300, 60))
    intent = cursor.intent_for_geometry("t", "click", geo,
                                        action="click", target="OK")
    summary = intent.summary()
    assert summary["visible"] is True
    assert summary["target"] == {"x": 1050.0, "y": 130.0}
    assert summary["highlight"]["w"] == 200
    assert summary["highlight"]["x"] == 900


def test_phase_glyphs_survive_render_commands():
    for glyph in ("hourglass", "key", "hand", "scroll", "ibeam"):
        commands = draw_commands(
            {"visible": True, "x": 100, "y": 100, "phase": "wait",
             "color": "#ffb454", "glyph": glyph, "label": "Waiting",
             "opacity": 1.0},
            bounds=Rect(0, 0, 800, 600))
        glyphs = [c["glyph"] for c in commands
                  if c["op"] in ("cursor", "glyph")]
        assert glyphs == [glyph, glyph], glyph


class _FakeDll:
    def __init__(self):
        self.calls = []
        self._next = 1000

    def __getattr__(self, attr):
        def call(*args):
            self.calls.append(attr)
            if attr in ("CreateWindowExW", "CreateCompatibleDC",
                        "CreateDIBSection", "SelectObject",
                        "CreatePen", "CreateSolidBrush",
                        "CreateFontW", "GetDC", "GetStockObject",
                        "GetModuleHandleW"):
                self._next += 1
                return self._next
            if attr == "GetSystemMetrics":
                return {76: 0, 77: 0, 78: 1920, 79: 1080}[args[0]]
            return 1
        return call


def test_win32_glyphs_are_distinct_shapes_not_dots():
    from friday.overlay.win32_overlay import _LayeredWindow
    signatures = {}
    for glyph in ("arrow", "hand", "scroll", "ibeam",
                  "hourglass", "key"):
        user32, gdi32, kernel32 = _FakeDll(), _FakeDll(), _FakeDll()
        window = _LayeredWindow(user32, gdi32, kernel32, "test")
        assert window.create(None) is True
        gdi32.calls.clear()
        assert window.render([{"op": "glyph", "x": 50, "y": 50,
                               "glyph": glyph, "color": "#ffffff",
                               "opacity": 1.0}]) is True
        signatures[glyph] = tuple(gdi32.calls)
        assert "Ellipse" not in gdi32.calls, glyph
    assert len(signatures) == 6
    assert len(set(signatures.values())) == 6


def test_progress_orb_queued_and_paused_are_not_idle():
    tracker = ProgressTracker()
    tid = tracker.create_task("queued job")
    assert tracker.snapshot()["orb_state"] == "thinking"
    tracker.task_started(tid)
    tracker.request_pause(tid)
    # Cooperative pause: requested is not confirmed yet.
    assert tracker.snapshot()["orb_state"] == "acting"
    tracker.mark_paused(tid)
    assert tracker.snapshot()["orb_state"] == "paused"

    background = ProgressTracker()
    background.create_task("bg job", lane="background")
    assert background.snapshot()["orb_state"] == "background_busy"


def test_instant_answer_without_answer_is_not_done():
    tracker = ProgressTracker()
    tid = instant_answer_tracked(tracker, "what time is it")
    assert tracker.get(tid)["state"] == "unverified"
    assert tracker.get(tid)["evidence"] == "missing answer"

    tracker2 = ProgressTracker()
    tid2 = instant_answer_tracked(tracker2, "what time is it",
                                  answer="It is noon.")
    assert tracker2.get(tid2)["state"] == "done"


def test_speaker_shutdown_race_cannot_queue_after_sentinel():
    speaker = InterruptibleSpeaker(lambda text: b"audio",
                                   lambda audio, stop: None)
    # Deterministic race: shutdown lands after say() has passed its
    # checks but before the item reaches the queue.
    speaker.start = speaker.shutdown
    speaker.say("hello")
    assert speaker.speaking is False
    assert speaker.heard_text == ""
    queued = []
    while not speaker._queue.empty():
        queued.append(speaker._queue.get_nowait())
    assert queued == [None], queued


def test_panel_orb_priority_and_background_truth():
    # background_busy is its own state, never relabelled acting.
    assert 'snap.orb_state === "background_busy"\n    ? "acting"' \
        not in HTML
    # Approvals/progress must not mask kill/unknown/offline.
    assert "function setOrbFromProgress" in HTML
    assert 'setState("waiting")' not in HTML.split(
        "approvals.length")[1].split("setHTML")[0]
    # Corrupt orb states render unknown, not arbitrary text.
    assert "ORB_STATES" in HTML
    # No timer fabricates idle after queueing an operator task.
    assert 'commandRefreshTimer = setTimeout(() => {\n' \
        '        commandRefreshTimer = null;\n' \
        '        setState("idle");' not in HTML


def test_supervisor_docstring_matches_shipped_components():
    import friday.daemon.supervisor as supervisor
    doc = supervisor.__doc__ or ""
    assert "ProcessSupervisor" not in doc
    assert "child process" not in doc.lower()
