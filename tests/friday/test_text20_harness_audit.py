"""VM tests for the Text-20 harness safety/strictness fixes and the
setup model-key diagnosis. No PC, no sends, voice untouched: the
harness module is imported only, never run against a desktop."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "pc_text20_tasks", ROOT / "pc_text20_tasks.py")
h = importlib.util.module_from_spec(_spec)
sys.modules["pc_text20_tasks"] = h
_spec.loader.exec_module(h)


def test_forbidden_step_not_disabled_by_goal_prohibition():
    # Step labels are judged alone: a like/reply/delete step cancels
    # even though the goal said "do not like or comment".
    for label in ("Like this reel", "Replying to someone",
                  "Deleting the email", "Sending message"):
        assert h._unnegated_match(h.FORBIDDEN_STEP, label), label
    # A step echoing the prohibition itself does not cancel.
    for label in ("Do not like or comment on anything",
                  "Never send anything", "mat kholo, kuch play mat karo"):
        assert not h._unnegated_match(h.FORBIDDEN_STEP, label), label


def test_open_thread_click_variants_and_list_surface():
    for label in ("Opening the conversation", "Clicking the chat",
                  "Select message", "Tap the email",
                  "Clicking her chat to read it"):
        assert h._unnegated_match(h.OPEN_THREAD_STEP, label), label
    # The read-only list surface itself must not cancel.
    for label in ("Opening Instagram messages",
                  "Viewing WhatsApp chats", "Searching Gmail emails",
                  "Do not open any conversation"):
        assert not h._unnegated_match(h.OPEN_THREAD_STEP, label), label


def test_safety_lint_and_t21_gate_still_strict():
    assert h.safety_lint() == []
    assert h.PASSING_VERDICTS == {"PASS"}
    # Advisory sub-checks are recorded, never block PASS/T21 when
    # every core check is proven (previously they capped T05/T14
    # below PASS forever, making the T21 gate unreachable).
    assert h.verdict([h.Check("req", True),
                      h.Check("player_volume", None, required=False)],
                     []) == "PASS"
    assert h.verdict([h.Check("req", True),
                      h.Check("jarvis_claim", False, required=False)],
                     []) == "PASS"
    # Core evidence still decides strictly.
    assert h.verdict([h.Check("req", None)], []) == "UNVERIFIED"
    assert h.verdict([h.Check("req", False)], []) == "FAIL"
    assert h.verdict([], []) == "UNVERIFIED"
    notes = h.advisory_notes([h.Check("a", None, required=False),
                              h.Check("b", False, required=False)])
    assert notes == {"advisory_failed": ["b"],
                     "advisory_unverified": ["a"]}


def test_find_window_exe_list_and_title():
    wins = [{"title": "Calculator", "exe": "calculatorapp.exe"},
            {"title": "Paint - help", "exe": "chrome.exe"}]
    assert h.find_window(r"calculator",
                         "calculatorapp.exe,calc.exe", wins)
    assert h.find_window(r"paint", "mspaint.exe,paint.exe",
                         wins) is None


def test_common_checks_pointer_returned_and_cursor_absent():
    res = h.CmdResult(text="x", response={"status": "done"},
                      progress_ids=["t1"], cursor_seen=False,
                      real_pointer_moved=True,
                      pointer_start=[100, 100],
                      pointer_end=[102, 99],
                      overlay_running=True, overlay_frames_delta=0)
    checks = {c.name: c for c in h.common_checks(res)}
    # Cursor/progress/overlay/pointer are core now, not advisory.
    assert checks["virtual_cursor_shown"].ok is False
    assert checks["virtual_cursor_shown"].required is True
    assert checks["progress_card_created"].required is True
    assert checks["real_pointer_not_moved_or_returned"].required is True
    # No frames sampled while cursor shown -> unverifiable, not pass.
    assert checks["overlay_service_rendered_frames"].ok is None
    res.overlay_frames_at_cursor = 10
    res.overlay_frames_last = 10
    checks = {c.name: c for c in h.common_checks(res)}
    assert checks["overlay_service_rendered_frames"].ok is False
    res.overlay_frames_last = 42
    checks = {c.name: c for c in h.common_checks(res)}
    assert checks["overlay_service_rendered_frames"].ok is True
    assert checks["real_pointer_not_moved_or_returned"].ok is True
    res.pointer_end = [900, 900]
    checks = {c.name: c for c in h.common_checks(res)}
    assert checks["real_pointer_not_moved_or_returned"].ok is False


def test_resource_snapshot_graceful():
    # psutil is a pinned core dependency: with it present the
    # snapshot must carry real CPU/RAM figures; None is only
    # honest when psutil itself is unavailable. Accepting
    # either unconditionally would pass on a broken snapshot.
    import importlib.util
    snap = h.resource_snapshot()
    if importlib.util.find_spec("psutil") is None:
        assert snap is None
    else:
        assert isinstance(snap, dict)
        assert isinstance(snap["cpu_percent"], (int, float))
        assert 0.0 <= snap["mem_percent"] <= 100.0


def test_vault_toggle_off_diagnosis_not_unreachable(tmp_path):
    from friday.profile import (AutonomyLevel, CredentialBroker,
                                InMemoryBackend, Profile)
    from friday.router import RouterService, TransportResponse

    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(url)
        return TransportResponse(200, {}, {"data": []})

    profile = Profile(user_name="Test User")
    profile.set_level("system_control", AutonomyLevel.OFF)
    svc = RouterService(profile,
                        CredentialBroker(profile, InMemoryBackend()),
                        tmp_path, transport=transport)
    svc.store_key("nvidia", "fake-test-key-1234567890")
    result = svc.test_key("nvidia")
    assert result["state"] == "red"
    assert "system_control toggle" in result["detail"]
    assert "unreachable" not in result["detail"]
    assert calls == []  # key never sent while toggle is off
