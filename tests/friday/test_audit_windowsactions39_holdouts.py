"""audit-windowsactions39 holdouts: smallest-residual windows/actions.

VM-only fakes. Each test names a defect probed on base c96cb1b:
fabricated success, corrupt-as-clean, unknown-vs-empty, secret
leakage, landed-unknown, unbounded/corrupt flags.
"""
import os

import pytest

SECRET = "hunter2secretvalue"


# --- win32 / winget fabricated success ----------------------------

def test_win32_move_mismatch_string_not_success():
    from friday.windows.uia import SurfaceUnavailable
    from friday.windows.win32 import Win32Adapter

    class B:
        def move(self, hwnd, rect):
            return (f"window rect read-back: (1, 2, 3, 4) "
                    f"(mismatch: requested {rect})")

    with pytest.raises(SurfaceUnavailable):
        Win32Adapter(backend=B()).move_window(1, (0, 0, 10, 10))


# --- PowerShell / registry / scheduler ----------------------------


# --- chrome / matrix / operator serialisation ---------------------

def test_chrome_session_dict_corrupt_mode_not_connected():
    from friday.windows.chrome import ChromeSession
    d = ChromeSession(mode="chromium", connected=True,
                      detail=f"password={SECRET}").to_dict()
    assert d["mode"] == "unknown"
    assert d["connected"] is False
    assert d["never_chromium"] is False
    assert SECRET not in str(d)


def test_matrix_payment_beyond_scan_cap_fails_closed():
    from friday.windows.matrix import HumanLaneReason, needs_human_lane
    goal = "open mail " + "x " * 11000 + "pay now"
    assert needs_human_lane(goal) is HumanLaneReason.PAYMENT


def test_human_lane_and_route_dicts_redacted_and_typed():
    from friday.windows.matrix import (
        BY_TASK, HumanLane, HumanLaneReason, RouteDecision)
    from friday.windows.probes import Rung
    lane = HumanLane(HumanLaneReason.PAYMENT,
                     f"confirm password={SECRET}",
                     prepared=f"password={SECRET}")
    assert SECRET not in str(lane.to_dict())
    route = RouteDecision(BY_TASK["mail"], "official", Rung.UI_TREE,
                          f"password={SECRET}", "evidence")
    assert SECRET not in str(route.to_dict())
    route.entry = object()
    route.rung = "junk"
    d = route.to_dict()  # corrupt fields must not crash/leak
    assert d["task"] == "" and d["rung"] == "HUMAN_LANE"


def test_operator_corrupt_falsy_kill_switch_not_replaced():
    from friday.windows.operator import WindowsOperator
    from friday.windows.probes import Rung
    op = WindowsOperator(kill_switch="", announce="")
    ran = []
    result = op.run("check my gmail inbox",
                    {Rung.UI_TREE: lambda: ran.append(1) or "ok"},
                    foreground_before=1,
                    foreground_after=lambda: 1)
    assert result.ok is False
    assert ran == []


def test_operator_attempts_bounded():
    from friday.windows.operator import WindowsOperator
    from friday.windows.probes import Rung
    op = WindowsOperator()
    attempts = {Rung.UI_TREE: lambda: "ok"}
    attempts.update({f"k{i}": (lambda: "ok") for i in range(5000)})
    result = op.run("check my gmail inbox", attempts,
                    foreground_before=1, foreground_after=lambda: 1)
    assert result.ok is False
    assert result.evidence == "invalid attempts; nothing run"
    assert result.attempts == []


# --- input / delivery / notify ------------------------------------


def test_delivery_email_without_recipient_not_sent():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest)
    sent = []
    gate = DeliveryGate(
        send_fn=lambda req: sent.append(req) or True,
        verify_fn=lambda req: "sent evidence")
    result = gate.deliver(
        DeliveryRequest(DeliveryChannel.EMAIL, recipient="",
                        body="hi"),
        auto_confirm=True)
    assert result.sent is False
    assert sent == []


def test_delivery_preview_omits_corrupt_fields():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryRequest)
    preview = DeliveryRequest(
        DeliveryChannel.EMAIL, recipient=123, body=456).preview()
    assert preview == "[EMAIL] via auto"


# --- devices / audio / probes -------------------------------------


def test_audio_parse_number_bounded_and_plain():
    from friday.windows.audio import _parse_number
    with pytest.raises((TypeError, ValueError)):
        _parse_number("9" * 1000, "x")
    with pytest.raises((TypeError, ValueError)):
        _parse_number("1_0", "x")


def test_buddy_budget_corrupt_huge_not_within_budget():
    from friday.windows.probes import BuddyBudget
    budget = BuddyBudget(idle_cpu_percent_one_core=10 ** 9,
                         idle_ram_mb=10 ** 12)
    assert budget.check_idle(9999, 999999) is False


def test_probe_fn_corrupt_falsy_not_replaced():
    from friday.windows.probes import CapabilityRegistry
    registry = CapabilityRegistry(probe_fn="")
    cap = registry.probe("uia")
    assert cap.available is False
    assert cap.detail == "probe failed: TypeError"


# --- resolver / capture / uia -------------------------------------


def test_uia_oversized_value_unknown_not_truncated_clean():
    from friday.windows.uia import UiaElement, _scrub_password
    el = _scrub_password(UiaElement(
        name="x", value="v" * 20000, is_password=False))
    assert el.value is None


# --- shell / file tool / system actions ---------------------------

@pytest.mark.parametrize("target", ["evil.exe.", "evil.scr..",
                                    "notes.txt."])
def test_launch_trailing_dot_refused(target):
    from friday.windows.shell import validate_launch_target
    from friday.windows.uia import SurfaceUnavailable
    with pytest.raises(SurfaceUnavailable):
        validate_launch_target(target)


def test_shell_copy_symlink_refused_before_mutation(tmp_path):
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    real = tmp_path / "real.txt"
    real.write_text("hi", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    with pytest.raises(SurfaceUnavailable):
        FileOperator().copy(link, tmp_path / "copy.txt")
    assert not (tmp_path / "copy.txt").exists()


def test_file_tool_append_hardlink_refused(tmp_path):
    from friday.actions.file_tool import FileTool
    orig = tmp_path / "orig.txt"
    orig.write_text("orig", encoding="utf-8")
    os.link(orig, tmp_path / "link.txt")
    result = FileTool(output_dir=tmp_path).append_file(
        "link.txt", "-appended")
    assert result.is_success is False
    assert orig.read_text(encoding="utf-8") == "orig"


def test_open_file_trailing_dot_exe_refused(tmp_path, monkeypatch):
    from friday.actions.system import SystemActions
    exe = tmp_path / "evil.exe."
    exe.write_text("x", encoding="utf-8")
    opened = []
    monkeypatch.setattr(os, "startfile",
                        lambda p: opened.append(p), raising=False)
    result = SystemActions().open_file(str(exe))
    assert result.is_success is False
    assert opened == []


# --- sta / result --------------------------------------------------


def test_result_to_dict_recleaned_after_mutation():
    from friday.actions.result import ActionResult
    result = ActionResult.success(action="click")
    result.message = f"password={SECRET} " + "x" * 10000
    result.evidence = "junk"
    d = result.to_dict()
    assert SECRET not in str(d)
    # Tail after a labelled secret is truncated, not kept.
    assert d["message"] == "password=[redacted]"
    assert d["verified"] is False
    assert d["evidence"]["has_evidence"] is False
