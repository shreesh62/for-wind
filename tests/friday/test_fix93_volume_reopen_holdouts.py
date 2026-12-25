"""Fix93 holdouts: absolute volume proof + reopen claim.

PC smoke 20261224-225419: T03 volume command claimed done
while the system endpoint was not near target; T10 reopen
end-state PASS while JARVIS claimed error (recurring).

Volume: varied targets/start levels, quantised steps,
fixed offset, read-back lag, drift-after-report, stuck
endpoint corrected by step keys, uncorrectable endpoint
honest error, wrong-level backend evidence refused.
Reopen: conclusive bundle (exact tab + exact content + no
dialog found) supersedes transient verify error; content
mismatch / dialog showing / tab unselected never claim;
auxiliary unverified notes do not overturn a proven reopen.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.audio import AudioAdapter
from friday.windows.real_backends import PycawAudioBackend
from friday.windows.uia import (
    SurfaceUnavailable as BackendUnavailable)
from friday.windows.app_launch import WindowInfoLite
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeDesktop, FakeWindow)


def backend(endpoint):
    return PycawAudioBackend(endpoint=endpoint,
                             sleeper=lambda s: None)


class Endpoint:
    """Programmable fake endpoint."""

    def __init__(self, level=0.8, *, step=None, offset=0.0,
                 lag_reads=0, drift_to=None, stuck=False,
                 step_size=None, muted=0):
        self.level = level
        self.step = step
        self.offset = offset
        self.lag_reads = lag_reads
        self.drift_to = drift_to
        self.stuck = stuck
        self.step_size = step_size
        self.muted = muted
        self.sets = []
        self._pending = None
        self._lag_left = 0
        self._drifted = False

    def _apply(self, value):
        value = max(0.0, min(1.0, value + self.offset))
        if self.step:
            value = round(value / self.step) * self.step
        return value

    def SetMasterVolumeLevelScalar(self, value, _ctx):
        self.sets.append(value)
        if self.stuck:
            return
        applied = self._apply(value)
        if self.lag_reads:
            self._pending = applied
            self._lag_left = self.lag_reads
        else:
            self.level = applied
        self._drifted = False

    def SetMute(self, muted, _ctx):
        self.muted = muted

    def GetMute(self):
        return self.muted

    def GetMasterVolumeLevelScalar(self):
        if self._lag_left > 0:
            self._lag_left -= 1
            if self._lag_left == 0 and self._pending is not None:
                self.level = self._pending
                self._pending = None
            else:
                return self.level
        if self.drift_to is not None and not self._drifted \
                and self.sets:
            # First read after a set reports the commanded
            # level; the endpoint then settles elsewhere.
            self._drifted = True
            reported = self.level
            self.level = self.drift_to
            return reported
        return self.level

    def VolumeStepUp(self, _ctx=None):
        if self.step_size:
            self.level = min(1.0, self.level + self.step_size)

    def VolumeStepDown(self, _ctx=None):
        if self.step_size:
            self.level = max(0.0, self.level - self.step_size)


@pytest.mark.parametrize("start,target", [
    (0.85, 0.30), (0.10, 0.65), (0.50, 0.05), (0.20, 0.95),
    (0.30, 0.30), (0.0, 0.45), (1.0, 0.0),
])
def test_volume_absolute_varied_start_target(start, target):
    ep = Endpoint(level=start)
    out = backend(ep).set_volume(target)
    assert ep.level == target
    assert ep.sets == [target]
    assert out == (
        f"evidence: volume {round(target * 100)}% "
        f"(endpoint read-back level {target:.3f}, "
        f"target {target:.2f}, attempts 1)")


@pytest.mark.parametrize("step,target", [
    (0.05, 0.30), (0.05, 0.33), (0.04, 0.62), (0.10, 0.40),
    (0.02, 0.37),
])
def test_volume_quantised_steps_land_within_tolerance(step, target):
    ep = Endpoint(level=0.9, step=step)
    out = backend(ep).set_volume(target)
    # Exact grid landing, not merely within tolerance.
    assert ep.level == round(ep.level / step) * step
    assert abs(ep.level - target) <= 0.02 + 1e-9
    assert f"read-back level {ep.level:.3f}" in out
    assert ep.sets[0] == target


def test_volume_quantised_unreachable_is_honest_error():
    # 0.325 on a 0.05 grid: nearest landings are 0.025 away,
    # outside tolerance -- never claim it.
    ep = Endpoint(level=0.9, step=0.05)
    with pytest.raises(BackendUnavailable, match="read-back"):
        backend(ep).set_volume(0.325)


@pytest.mark.parametrize("offset,target", [
    (-0.08, 0.30), (0.06, 0.55), (-0.15, 0.70),
])
def test_volume_fixed_offset_corrected(offset, target):
    ep = Endpoint(level=0.9, offset=offset)
    out = backend(ep).set_volume(target)
    assert len(ep.sets) == 2  # correction actually happened
    assert ep.sets[0] == target
    assert ep.level == target
    assert f"read-back level {target:.3f}" in out
    assert "attempts 2" in out


@pytest.mark.parametrize("lag", [1, 2, 3])
def test_volume_readback_lag_settles_before_claim(lag):
    ep = Endpoint(level=0.85, lag_reads=lag)
    out = backend(ep).set_volume(0.30)
    assert ep.level == 0.30
    assert ep.sets == [0.30]
    assert "read-back level 0.300" in out


def test_volume_drift_after_report_not_claimed():
    ep = Endpoint(level=0.85, drift_to=0.62)
    with pytest.raises(BackendUnavailable, match="read-back"):
        backend(ep).set_volume(0.30)


def test_volume_stuck_set_corrected_by_step_keys():
    ep = Endpoint(level=0.80, stuck=True, step_size=0.02)
    out = backend(ep).set_volume(0.30)
    assert ep.level == 0.3199999999999996
    assert "read-back level 0.320" in out


def test_volume_stuck_no_step_keys_honest_error():
    ep = Endpoint(level=0.80, stuck=True)
    with pytest.raises(BackendUnavailable, match="0.80"):
        backend(ep).set_volume(0.30)


def test_volume_step_overshoot_grid_honest():
    # Step grid cannot land within tolerance of 0.31 from
    # 0.80 in 0.07 steps (0.80,0.73,...,0.38,0.31 exact --
    # use 0.33: landings 0.38/0.31, both >0.02 away... 0.31
    # is 0.02 from 0.33, within; pick 0.345).
    ep = Endpoint(level=0.80, stuck=True, step_size=0.07)
    with pytest.raises(BackendUnavailable, match="read-back"):
        backend(ep).set_volume(0.345)


def test_volume_set_raising_is_honest_error():
    class Boom(Endpoint):
        def SetMasterVolumeLevelScalar(self, value, _ctx):
            raise RuntimeError("device gone")
    with pytest.raises(BackendUnavailable, match="could not"):
        backend(Boom()).set_volume(0.4)


def test_adapter_refuses_wrong_level_evidence():
    class WrongBackend:
        def set_volume(self, level):
            return ("evidence: volume 30% (endpoint "
                    "read-back level 0.550)")

        def volume_control(self, action, value=""):
            return self.set_volume(0)
    adapter = AudioAdapter(backend=WrongBackend())
    with pytest.raises(TypeError, match="requested level"):
        adapter.set_volume(0.30)
    with pytest.raises(TypeError, match="requested level"):
        adapter.volume_control("set", "30")


def test_adapter_refuses_bare_done_evidence():
    class BareBackend:
        def set_volume(self, level):
            return "evidence: volume set"
    with pytest.raises(TypeError, match="requested level"):
        AudioAdapter(backend=BareBackend()).set_volume(0.3)


def test_adapter_accepts_measured_level():
    class GoodBackend:
        def set_volume(self, level):
            return ("evidence: volume 42% (endpoint "
                    "read-back level 0.420)")
    out = AudioAdapter(backend=GoodBackend()).set_volume(0.42)
    assert out == ("evidence: volume 42% (endpoint "
                   "read-back level 0.420)")


# ------------------------------------------------------------ reopen
def reopen_surface(tmp_path, *, content="alpha line\nbeta\n",
                   editor_value="alpha line\nbeta\n",
                   selected=True, blocking=""):
    target = tmp_path / "harbour-notes-9z.txt"
    target.write_text(content, encoding="utf-8", newline="")
    infos = [WindowInfoLite(
        88, f"{target.name} - Notepad", 7, "notepad.exe",
        foreground=True, rect=(100, 100, 900, 700))]
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(FakeWindow()),
        launcher=lambda *a, **k: "opened",
        window_lister=lambda: list(infos),
        audio=FakeAudio(), sleeper=lambda s: None,
        clock=lambda: 0.0,
        window_focuser=lambda hwnd: True)
    editor = FakeWindow()
    editor.elements = [SimpleNamespace(
        element_info=SimpleNamespace(
            name="", control_type="Edit"),
        iface_value=SimpleNamespace(
            CurrentValue=editor_value))] \
        if editor_value is not None else []
    surface._select_exact_file_tab = (
        lambda filename, budget_s=2.0:
        (editor, object(), selected))
    surface._blocking_dialog_after = (
        lambda raw, budget_s=3.0: blocking)
    return surface, target


def boom_after_attempt(surface, message):
    def boom(path):
        surface._reopen_attempted = True
        raise SurfaceUnavailable(message)
    surface._close_and_reopen_file_inner = boom


@pytest.mark.parametrize("message", [
    "close/reopen exceeded its time budget before verifying",
    "visual proof failed: capture error: blank crop",
    "reopened but could not verify no stale dialog showing",
])
def test_reopen_conclusive_end_state_supersedes_error(
        tmp_path, message):
    surface, target = reopen_surface(
        tmp_path,
        blocking="could not verify modal scan (inconclusive)")
    boom_after_attempt(surface, message)
    out = surface.close_and_reopen_file(str(target))
    assert out.startswith("evidence:")
    assert "reopened" in out
    assert "editor content exact against disk" in out
    assert target.name in out
    # Transient failure wording is bracketed attempt history,
    # so the executor's explicit-failure scan cannot
    # overturn the conclusive claim.
    from friday.human.executor import HumanOperator
    assert HumanOperator._explicit_failure_text(out) is False


def test_reopen_content_mismatch_never_claimed(tmp_path):
    surface, target = reopen_surface(
        tmp_path, editor_value="someone else's document\n")
    boom_after_attempt(surface, "verify hiccup")
    with pytest.raises(SurfaceUnavailable, match="verify hiccup"):
        surface.close_and_reopen_file(str(target))


def test_reopen_content_unreadable_never_claimed(tmp_path):
    surface, target = reopen_surface(tmp_path, editor_value=None)
    boom_after_attempt(surface, "verify hiccup")
    with pytest.raises(SurfaceUnavailable, match="verify hiccup"):
        surface.close_and_reopen_file(str(target))


def test_reopen_dialog_showing_never_claimed(tmp_path):
    surface, target = reopen_surface(
        tmp_path,
        blocking="Cannot find the file specified dialog")
    boom_after_attempt(surface, "verify hiccup")
    with pytest.raises(SurfaceUnavailable, match="verify hiccup"):
        surface.close_and_reopen_file(str(target))


def test_reopen_tab_unselected_never_claimed(tmp_path):
    surface, target = reopen_surface(tmp_path, selected=False)
    boom_after_attempt(surface, "verify hiccup")
    with pytest.raises(SurfaceUnavailable, match="verify hiccup"):
        surface.close_and_reopen_file(str(target))


def test_reopen_crlf_editor_value_is_exact(tmp_path):
    surface, target = reopen_surface(
        tmp_path, editor_value="alpha line\r\nbeta\r\n")
    boom_after_attempt(surface, "verify hiccup")
    out = surface.close_and_reopen_file(str(target))
    assert out.startswith("evidence:")
    assert "editor content exact" in out


def test_reopen_auxiliary_unverified_notes_do_not_overturn(
        tmp_path):
    """Inner proven reopen + visual-proof-unverified +
    recovery failure notes: claim stands, notes bracketed."""
    surface, target = reopen_surface(tmp_path)
    surface.dismiss_stale_file_dialogs = (
        lambda keep_path="", budget_s=6.0: [])
    surface.desktop_awareness_pass = (
        lambda **k: (_ for _ in ()).throw(
            RuntimeError("awareness scan failed: timeout")))
    surface._find_file_tab = lambda filename, budget_s=2.0: (
        SimpleNamespace(element_info=SimpleNamespace(
            handle=88)), object())
    surface._close_tab_by_name = (
        lambda filename, keep_path="", budget_s=8.0,
        known=None: True)
    surface._editor_modal_recovery = lambda **k: None
    surface.open = lambda raw, _recover_dialogs=True: (
        "evidence: opened; overlay state unverified")
    surface._vision_verify_editor = lambda filename, win: (
        "; editor visual proof unverified after bounded "
        "foreground retakes (structured exact-file proof "
        "stands)")
    out = surface.close_and_reopen_file(str(target))
    assert out.startswith("evidence:")
    assert "reopened" in out and "exact tab selected" in out
    from friday.human.executor import HumanOperator
    assert HumanOperator._explicit_failure_text(out) is False, out
    assert "[attempts:" in out


def test_executor_volume_verify_judges_readback_not_request():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    from friday.human.surfaces import Observation
    obs = Observation("desktop", "", "", (), "")
    step = RoutineStep("volume", "0.30")
    ok, _ = HumanOperator._verify_os_action(
        step, obs, obs,
        "evidence: volume 30% (endpoint read-back level "
        "0.550, target 0.30, attempts 4)")
    assert ok is False
    ok, _ = HumanOperator._verify_os_action(
        step, obs, obs,
        "evidence: volume 31% (endpoint read-back level "
        "0.310, target 0.30, attempts 2)")
    assert ok is True


def test_executor_reopen_evidence_with_bracketed_notes_passes(
        tmp_path):
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    from friday.human.surfaces import Observation
    surface, target = reopen_surface(tmp_path)
    boom_after_attempt(
        surface, "visual proof failed: capture error: blank")
    out = surface.close_and_reopen_file(str(target))
    obs = Observation("desktop", "", "", (), "")
    step = RoutineStep("close_reopen_file", str(target),
                       expect=target.name)
    ok, evidence = HumanOperator._verify(step, obs, obs, out)
    assert ok is True, evidence
