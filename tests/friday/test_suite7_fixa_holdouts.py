"""Suite7 stream-A holdouts (2026-12-27, VM-only, voice off).

Gaps-branch inventory drift, fixed generally:
- toast subprocess names utf-8/replace (never locale) and its
  OSError diagnostic is typed/redacted via exc_note;
- kill_control's trip/reset verdict is the verdict leaf
  (alias, no duplicate algorithm), wider only fail-closed;
- a raising kill check blocks *and* reports its typed reason
  through kill_value_blocked(errors=...), so the terminal
  refusal names it; a later genuine trip is not annotated
  with the stale error;
- the voice preview cancel route is panel-reachable via a
  Stop preview button whose handler bypasses runInto's busy
  guard (the preview request is in flight while playing);
- warmup lane accounting sums to the pinned 55.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _boom():
    raise RuntimeError("check exploded")


def test_toast_backend_utf8_and_typed_oserror(monkeypatch):
    from friday import toast

    seen = {}

    class Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return Proc()

    monkeypatch.setattr(toast.subprocess, "run", fake_run)
    ok, _detail = toast._windows_backend("t", "b", "app", 5.0)
    assert ok is True
    assert seen["encoding"] == "utf-8"
    assert seen["errors"] == "replace"
    assert seen["text"] is True

    def bare_oserror(argv, **kwargs):
        raise OSError()

    monkeypatch.setattr(toast.subprocess, "run", bare_oserror)
    ok, detail = toast._windows_backend("t", "b", "app", 5.0)
    assert ok is False
    # Bare OSError stringifies to ""; the type must survive.
    assert "OSError" in detail


def test_kill_verdict_is_the_leaf():
    from friday import kill_control, verdict

    assert kill_control._explicit_failure is \
        verdict.explicit_failure
    # Legacy contract preserved.
    assert kill_control._explicit_failure(None) is False
    assert kill_control._explicit_failure(True) is False
    assert kill_control._explicit_failure(False) is True
    assert kill_control._explicit_failure(0) is True
    assert kill_control._explicit_failure("not-done") is True
    # Wider leaf, fail-closed only: containers / extra words
    # the narrow copy missed now refuse durability/reset.
    assert kill_control._explicit_failure({"ok": False}) is True
    assert kill_control._explicit_failure("blocked") is True
    assert kill_control._explicit_failure("timeout") is True


def test_kill_value_blocked_records_typed_error():
    from friday.kill_control import (
        kill_switch_blocked, kill_value_blocked)

    errors = []
    assert kill_value_blocked(_boom, errors=errors) is True
    assert errors and "RuntimeError" in errors[0]
    # Clear and genuinely-tripped reads record nothing.
    errors = []
    assert kill_value_blocked(
        lambda: False, errors=errors) is False
    assert kill_value_blocked(
        lambda: True, errors=errors) is True
    assert errors == []
    # No errors list: behaviour unchanged (still blocks).
    assert kill_value_blocked(_boom) is True
    errors = []
    assert kill_switch_blocked(_boom, errors=errors) is True
    assert "RuntimeError" in errors[0]


def test_terminal_kill_error_typed_then_not_stale(tmp_path):
    from friday.terminal.runner import TerminalRunner

    state = {"mode": "boom"}

    def check():
        if state["mode"] == "boom":
            raise RuntimeError("check exploded")
        return state["mode"] == "tripped"

    runner = TerminalRunner(tmp_path, kill_check=check)
    result = runner.run(["echo", "hi"])
    assert result.ok is False
    assert "kill" in result.detail
    assert "RuntimeError" in result.detail
    # A later genuine trip must not carry the stale error.
    state["mode"] = "tripped"
    result = runner.run(["echo", "hi"])
    assert result.ok is False
    assert result.detail == "kill switch tripped"
    assert runner.last_kill_error == ""


def test_preview_cancel_panel_reachable_bypassing_busy_guard():
    html = (ROOT / "friday/ui/panel.html").read_text(
        encoding="utf-8")
    assert '<button id="voicePreviewCancel"' in html
    handler = html.split(
        '$("voicePreviewCancel").onclick', 1)[1][:900]
    assert 'api("/api/panel/voice/preview/cancel"' in handler
    assert '{method:"POST"}' in handler
    # Not runInto: its busy guard would refuse cancel while
    # the preview request is in flight.
    assert "runInto" not in handler.split(
        '$("voiceSave")', 1)[0]


def test_warmup_lane_accounting():
    from friday import warmup

    # prod2-d (3efd8cf9) added 1 long money-paste parse
    # shape (29 -> 30) pre-paying the semantic-arithmetic /
    # span-gate derivation; suite35 cluster B updated this
    # exact pin to match, it was not relaxed.
    assert len(warmup._PARSE_SHAPES) == 30
    assert len(warmup._ROUTE_SHAPES) == 4
    assert len(warmup._PLANNER_SHAPES) == 11
    # parse + fastpath(route) + planner + desktop(route)
    # + executor-gate 3 + memory-keys 3 + secret-scan 3.
    # (Suite16: +2 long-paste parse shapes, 55 -> 57;
    # prod2-d money paste: 57 -> 58.  OperatorPlanner lane
    # is counted in the speed-lightweight total, not here.)
    assert (len(warmup._PARSE_SHAPES)
            + 2 * len(warmup._ROUTE_SHAPES)
            + len(warmup._PLANNER_SHAPES) + 9) == 58
