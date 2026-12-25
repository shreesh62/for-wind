"""windows30 holdouts: strict-bool, fabricated success, NaN/rect,
bounds and redaction across friday/windows + friday/signin.
Fakes only; no PC/network/browser."""
import json

import pytest

from friday.human.perception import Element, Observation
from friday.profile.model import AutonomyLevel, Profile
from friday.signin import SignInExecutor, detect_state, resolve_service
from friday.windows.app_launch import (
    LaunchSpec, WindowInfoLite, match_window, near_miss_app,
    normalize_preferred_apps, resolve_app, resolve_window_identity)
from friday.windows.matrix import Rung, WindowsPlanner, walk_ladder
from friday.windows.operator import WindowsTaskResult
from friday.windows.probes import (
    BuddyBudget, Capability, CapabilityRegistry)
from friday.windows.real_backends import PycawAudioBackend, Pywin32Backend, _run_async, bitblt_capture, shell_launch
from friday.windows.shell import (
    FileOperator, launch, tree_fingerprint, validate_launch_target)
from friday.windows.uia import SurfaceUnavailable
from friday.windows.win32 import MonitorInfo

NAN = float("nan")
INF = float("inf")
SECRET = "hunter2secretvalue"


# -- notify / packages / input: corrupt approval flags -------------------


# -- capture / win32 / probes --------------------------------------------


@pytest.mark.parametrize("dpi", [0, -96, NAN, INF, "96", True, 100000])
def test_monitor_dpi_sanitised(dpi):
    m = MonitorInfo("m", (0, 0, 10, 10), (0, 0, 10, 10), dpi)
    with pytest.raises(ValueError, match="invalid monitor DPI"):
        _ = m.scale
    with pytest.raises(ValueError, match="invalid monitor DPI"):
        m.logical_to_physical(1, 1)


@pytest.mark.parametrize("xy", [(NAN, 1), (INF, 1), ("1", 1), (True, 1)])
def test_monitor_coords_finite(xy):
    m = MonitorInfo("m", (0, 0, 10, 10), (0, 0, 10, 10), 96)
    with pytest.raises((TypeError, ValueError)):
        m.logical_to_physical(*xy)
    with pytest.raises((TypeError, ValueError)):
        m.physical_to_logical(*xy)


def test_capability_corrupt_available_never_available():
    from friday.windows.probes import _SURFACES
    def probe(name):
        rung, binding, _ = _SURFACES[name]
        return Capability(name, "false", rung, "x" * 5000, binding,
                          probed_at=NAN)
    reg = CapabilityRegistry(ttl_seconds=INF, probe_fn=probe)
    cap = reg.probe("uia")
    assert cap.available is False
    assert len(cap.detail) == 500
    assert reg.best_rung(["uia"]) is None
    assert reg.report()["available"] == []
    assert reg.ttl == 300.0


@pytest.mark.parametrize("cpu,ram", [(-1, 10), (NAN, 10), (1, -1),
                                     (True, 10), ("1", 10)])
def test_buddy_budget_corrupt_not_within(cpu, ram):
    assert BuddyBudget().check_idle(cpu, ram) is False


# -- uia / sta -------------------------------------------------------------


# -- system / shell --------------------------------------------------------


def test_shell_journal_undone_strict_and_overwrite_strict(tmp_path):
    src = tmp_path / "a.txt"; src.write_text("hi", encoding="utf-8")
    dst = tmp_path / "b.txt"; dst.write_text("old", encoding="utf-8")
    op = FileOperator(recycle_dir=tmp_path / "r")
    with pytest.raises(SurfaceUnavailable):
        op.copy(src, dst, overwrite="false")
    assert dst.read_text(encoding="utf-8") == "old"
    journal = tmp_path / "j.jsonl"
    journal.write_text(json.dumps(
        {"op": "copy", "source": str(src), "destination": str(dst),
         "fingerprint": tree_fingerprint(dst), "at": NAN,
         "undone": "false"}) + "\n", encoding="utf-8")
    op2 = FileOperator(journal_path=journal, recycle_dir=tmp_path / "r")
    # "false" is not undone; undo must act (or honestly refuse),
    # never silently skip as already-undone.
    assert op2.journal[0].undone is False
    assert op2.undo_last() == f"undid copy: {src}"


def test_shell_move_verified_and_missing_fingerprint(tmp_path):
    src = tmp_path / "a.txt"; src.write_text("hi", encoding="utf-8")
    op = FileOperator(recycle_dir=tmp_path / "r")
    moved = op.move(src, tmp_path / "b.txt")
    assert moved == (
        "moved, hash verified "
        + tree_fingerprint(tmp_path / "b.txt")[:12])
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "hi"
    with pytest.raises(SurfaceUnavailable, match="fingerprint|missing|not found"):
        tree_fingerprint(tmp_path / "missing-xyz")
    # Journal entry without fingerprint: undo copy must not delete.
    victim = tmp_path / "victim.txt"; victim.write_text("new work", encoding="utf-8")
    journal = tmp_path / "j2.jsonl"
    journal.write_text(json.dumps(
        {"op": "copy", "source": str(src),
         "destination": str(victim), "fingerprint": "",
         "undone": False}) + "\n", encoding="utf-8")
    op2 = FileOperator(journal_path=journal, recycle_dir=tmp_path / "r")
    with pytest.raises(SurfaceUnavailable):
        op2.undo_last()
    assert victim.exists()


def test_launch_target_secret_not_echoed():
    url = f"https://example.com/?token={SECRET}"
    # Either refused or accepted without echoing the secret in errors;
    # a metacharacter variant must refuse redacted.
    with pytest.raises(
            SurfaceUnavailable, match="metacharacters") as ei:
        validate_launch_target(f"https://example.com/<x>?token={SECRET}")
    assert SECRET not in str(ei.value)
    assert str(ei.value) == (
        "refusing launch target with metacharacters: "
        "'https://example.com/<x>'")
    with pytest.raises(
            SurfaceUnavailable, match="no success evidence"):
        launch("Documents", runner=lambda t: "")
    assert url.startswith("https://example.com/?token=")


# -- matrix / operator / devices / office ---------------------------------
def test_planner_gate_corrupt_allowed_denied():
    class Decision:
        allowed = "false"; needs_approval = False
        notify = "false"; rule_id = ""; reason = "r"
    class Gate:
        def check(self, toggle, task):
            return Decision()
    planner = WindowsPlanner(gate=Gate())
    decision = planner.route("mute volume")
    assert decision.route == "denied"
    assert decision.notify is False


@pytest.mark.parametrize("bad", [0, "", None])
def test_planner_human_lane_flags_corrupt_restrictive(bad):
    planner = WindowsPlanner()
    assert planner.route("open gmail", captcha=bad).route == "human_lane"


def test_walk_ladder_evidence_must_be_text():
    r = walk_ladder({Rung.OFFICIAL_API: lambda: {"ok": True},
                     Rung.UI_TREE: lambda: "evidence"})
    assert r.ok is True and r.rung is Rung.UI_TREE
    assert r.evidence == "evidence"
    assert r.attempts == [
        "OFFICIAL_API: no evidence", "UI_TREE: ok"]
    r2 = walk_ladder({Rung.OFFICIAL_API: lambda: "x" * 5000})
    assert len(r2.evidence) == 200
    assert r2.ok is True
    def boom():
        raise RuntimeError("stop check down")
    r3 = walk_ladder({Rung.OFFICIAL_API: lambda: "evidence"},
                     should_stop=boom)
    assert r3.ok is False and r3.rung is None
    assert r3.evidence == ""
    assert r3.attempts == [
        "OFFICIAL_API: stop check failed "
        "(RuntimeError: stop check down); stopped"]


def test_operator_result_dict_strict_and_redacted():
    res = WindowsTaskResult(f"goal password={SECRET}", "false",
                            evidence=f"token={SECRET}",
                            attempts=[f"password={SECRET}"],
                            foreground_disturbed="false")
    d = res.to_dict()
    assert d == {
        "goal": "goal password=[redacted]", "ok": False,
        "route": None, "evidence": "token=[redacted]",
        "attempts": ["password=[redacted]"], "human_lane": None,
        "foreground_disturbed": False}


# -- app_launch ------------------------------------------------------------
def test_resolve_app_exists_must_be_true():
    # Unknown app: corrupt exists/which/registry results must
    # not fabricate an installed target.
    with pytest.raises(Exception, match="couldn't find"):
        resolve_app("someunknownapp", environ={},
                    exists=lambda p: "false",
                    which=lambda n: 12345,
                    registry_lookup=lambda n: 999,
                    start_menu_roots=[], scan=False)


def test_window_identity_and_ranking_strict():
    win = WindowInfoLite(1, "Calculator", 5, "ApplicationFrameHost.exe",
                         foreground="false", minimized=0,
                         rect=(0, 0, NAN, INF))
    fixed = resolve_window_identity(win, child_process=None,
                                    child_pid="bogus", aumid=None)
    assert fixed.child_pid == 0 and fixed.child_process == ""
    spec = LaunchSpec("Calculator", "ms-calculator:", "protocol",
                      ("calculatorapp.exe",), ("calculator",))
    real = WindowInfoLite(2, "Calculator", 6, "calculatorapp.exe",
                          foreground=True, minimized=False,
                          rect=(0, 0, 800, 600))
    assert match_window(spec, [win, real]) is real


def test_near_miss_and_preferred_bounds():
    assert near_miss_app("calculater" + "x" * 5000) is None
    assert near_miss_app(
        "calculater", extra=["x" * 5000] * 5000) == "calculator"
    assert normalize_preferred_apps("notadict") == {}
    out = normalize_preferred_apps({"browser": "x" * 5000})
    assert out == {"browser": "x" * 200}


# -- real_backends ---------------------------------------------------------


class _Endpoint:
    def __init__(self, volume=0.5, muted=0):
        self.volume = volume; self.muted = muted; self.sets = []
    def GetMasterVolumeLevelScalar(self): return self.volume
    def GetMute(self): return self.muted
    def SetMasterVolumeLevelScalar(self, v, _): self.volume = v; self.sets.append(v)
    def SetMute(self, v, _): self.muted = v


@pytest.mark.parametrize("bad", [NAN, INF, True, "0.5", None])
def test_pycaw_set_volume_strict(bad):
    ep = _Endpoint()
    be = PycawAudioBackend(endpoint=ep)
    with pytest.raises((TypeError, ValueError, SurfaceUnavailable)):
        be.set_volume(bad)
    assert ep.sets == []


def test_pycaw_readback_and_mute_strict():
    be = PycawAudioBackend(endpoint=_Endpoint(volume=NAN))
    with pytest.raises((TypeError, ValueError, SurfaceUnavailable)):
        be.get_volume()
    be2 = PycawAudioBackend(endpoint=_Endpoint(muted="false"))
    with pytest.raises(SurfaceUnavailable):
        be2.is_muted()
    with pytest.raises((TypeError, ValueError)):
        be2.set_mute("false")
    with pytest.raises((TypeError, ValueError)):
        be2.volume_control("up", "-50")
    with pytest.raises((TypeError, ValueError)):
        be2.volume_control("set", "nan")


def test_run_async_timeout_sanitised():
    assert _run_async(lambda: 7, timeout=NAN) == 7
    assert _run_async(lambda: 7, timeout=INF) == 7


def test_win32_backend_visible_and_move_validation():
    class Gui:
        def IsWindowVisible(self, h): return "false"
        def GetWindowText(self, h): return "App"
        def GetWindowThreadProcessId(self, h): return (1, 2)
        def GetClassName(self, h): return "Cls"
        def GetWindowRect(self, h): return (0, 0, 10, 10)
        def GetForegroundWindow(self): return "bogus"
        def EnumWindows(self, cb, extra):
            for h in range(2000):
                cb(h, extra)
            return 1
        def SetWindowPos(self, *a): return 1
    be = Pywin32Backend(gui=Gui(), api=object())
    assert be.list_windows() == []
    assert be.foreground_hwnd == 0
    assert be.last_window_list_error == (
        "foreground window unknown (none reported)")
    with pytest.raises(SurfaceUnavailable):
        be.move(1, (0, 0, NAN, 10))
    with pytest.raises(SurfaceUnavailable):
        be.move(True, (0, 0, 10, 10))


def test_shell_launch_result_and_secret():
    with pytest.raises(SurfaceUnavailable):
        shell_launch("https://example.com/", shell_execute=lambda *a: "99")
    out = shell_launch(f"https://example.com/?token={SECRET}",
                       shell_execute=lambda *a: 99)
    assert out == "ShellExecute opened https://example.com/"
    with pytest.raises(SurfaceUnavailable) as ei:
        shell_launch(f"https://example.com/?token={SECRET}",
                     shell_execute=lambda *a: 2)
    assert SECRET not in str(ei.value)


def test_bitblt_region_and_ok_strict():
    class Gui:
        def GetDesktopWindow(self): return 1
        def GetWindowRect(self, h): return (0, 0, 100, 100)
        def GetWindowDC(self, h): return 1
        def ReleaseDC(self, *a): pass
        def DeleteObject(self, h): pass
    with pytest.raises(SurfaceUnavailable):
        bitblt_capture((0, 0, -5, 10), gui=Gui(), ui=object())


# -- signin ----------------------------------------------------------------
def _el(label, role="button", type_=""):
    return Element(ref=label[:8] or "e", role=role, name=label,
                   text=label, attrs={"type": type_})


def _obs(text="", elements=(), url="https://www.instagram.com/",
         truncated=False):
    return Observation(surface="browser", title="Instagram", url=url,
                       elements=tuple(elements), text=text,
                       truncated=truncated)


def test_signin_password_type_case_and_truncated():
    spec = resolve_service("instagram")
    pw = _el("Password", role="INPUT", type_="PASSWORD")
    assert detect_state(_obs("Home Search Explore Messages Profile",
                             [_el("Sign out"), pw]), spec) == "form"
    signed = _obs("Home Search Explore Messages Profile",
                  [_el("Sign out")], truncated=True)
    assert detect_state(signed, spec) == "unknown"


class _Broker:
    audit = []
    def handles(self): return []
    def record_auth_result(self, h, ok): return {"locked_seconds": 0}


class _Surface:
    def __init__(self, observation):
        self.observation = observation; self.clicked = []
    def observe(self): return self.observation
    def open(self, url): pass
    def click(self, el): self.clicked.append(el)


def _executor(surface, profile=None, kill=None):
    return SignInExecutor(surface, _Broker(), profile or Profile(),
                          kill=kill, settle_seconds=0.01)


@pytest.mark.parametrize("bad", ["false", 1, "yes"])
def test_signin_approved_must_be_true(bad):
    profile = Profile()
    profile.set_level("messaging", AutonomyLevel.ASK)
    surface = _Surface(_obs("Log in", [_el("Log in")]))
    result = _executor(surface, profile).sign_in(
        "instagram", approved=bad)
    assert result.status == "needs_approval"


def test_signin_kill_and_level_corrupt_fail_closed():
    class Kill:
        tripped = 0
    surface = _Surface(_obs("Log in", [_el("Log in")]))
    result = _executor(surface, kill=Kill()).sign_in("instagram")
    assert result.status == "killed"
    class BadProfile(Profile):
        def level(self, toggle): return "free"
    result2 = _executor(surface, BadProfile()).sign_in("instagram")
    assert result2.status == "refused"
    assert result2.human_needed is True


def test_signin_sign_out_unknown_identity_refused():
    surface = _Surface(_obs(
        "Home Search Explore Messages Profile", [_el("Sign out")]))
    result = _executor(surface).sign_out(
        "instagram", username="alice@example.com")
    assert result.status == "wrong_account"
    assert result.human_needed is True
    assert surface.clicked == []


def test_signin_surface_exception_landed_unknown_redacted():
    class Boom(_Surface):
        def open(self, url):
            raise RuntimeError(f"password={SECRET} https://x/?k={SECRET}")
    surface = Boom(_obs("", [], url="https://example.com/"))
    result = _executor(surface).sign_in("instagram")
    assert result.status == "unknown"
    assert SECRET not in result.detail
    assert SECRET not in json.dumps(result.steps)


def test_signin_result_dict_strict():
    from friday.signin.core import SignInResult
    r = SignInResult("instagram", "unknown",
                     detail=f"password={SECRET}",
                     human_needed="false", whatsapp_flag=1,
                     attempts="3", elapsed_s=NAN)
    d = r.to_dict()
    assert d == {
        "service": "instagram", "status": "unknown",
        "detail": "password=[redacted]", "steps": [],
        "human_needed": False, "whatsapp_flag": False,
        "attempts": 0, "lane": "foreground", "accounts": [],
        "truncated": False, "elapsed_s": 0.0}
