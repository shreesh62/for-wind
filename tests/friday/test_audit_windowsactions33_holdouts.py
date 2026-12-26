"""Audit33 windows/actions smallest-file residual holdouts (fakes only)."""

import pytest

HUGE = 10 ** 400
SECRET = "hunter2-secret-value"


def test_target_huge_coord_is_value_error_and_repr_redacted():
    from friday.actions.target import Target
    with pytest.raises(ValueError):
        Target(text="x", coordinates=(HUGE, 0))
    assert SECRET not in repr(Target(text=SECRET, window_title=SECRET))


def test_valid_point_huge_and_text_of_password():
    from types import SimpleNamespace
    from friday.actions.adapters._validate import text_of, valid_point
    assert valid_point((HUGE, 0, 10, 10)) is None
    el = SimpleNamespace(text=SECRET, is_password="false")
    assert text_of(el) == ""
    assert text_of(SimpleNamespace(text="ok", is_password=False)) == "ok"


def test_resolver_huge_priority_sort_before_cap_and_exclude():
    from types import SimpleNamespace
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.target import Target

    def adapter(name, prio):
        return SimpleNamespace(
            name=name, priority=prio,
            can_handle=lambda t, w: True,
            resolve_element=lambda t, w, n=name: n)

    many = [adapter(f"a{i}", i) for i in range(40)]
    many.append(adapter("best", HUGE))
    r = AdapterResolver(many)
    got = r.resolve(Target(text="x"), None)
    assert got is not None and got[0].name == "best"
    # Excluded adapter beyond old 64 truncation must not be re-routed to.
    r2 = AdapterResolver([adapter("only", 1)])
    exclude = [f"x{i}" for i in range(100)] + ["only"]
    assert r2.resolve(Target(text="x"), None, exclude=exclude) is None


def test_url_empty_userinfo():
    from friday.actions.url_resolve import resolve_target_url
    assert resolve_target_url("https://@example.com/") is None
    assert resolve_target_url("https://example.com/") == "https://example.com/"


def test_delivery_corrupt_request_never_sends():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest)
    sent = []
    gate = DeliveryGate(confirm_fn=lambda p: True,
                        send_fn=lambda r: sent.append(r) or True,
                        verify_fn=lambda r: "ok")
    bad = DeliveryRequest(channel="email", recipient="a@b.c",
                          body=SECRET)
    assert SECRET not in repr(bad)
    result = gate.deliver(bad)
    assert result.sent is False and sent == []
    bad2 = DeliveryRequest(channel=DeliveryChannel.EMAIL,
                           recipient="a@b.c", body="hi",
                           attachments="one-string")
    assert gate.deliver(bad2).sent is False and sent == []
    assert gate.deliver(None).sent is False and sent == []


def test_win32_validation():
    from friday.windows.win32 import (
        MonitorInfo, SessionState, Win32Adapter, WindowInfo)
    from friday.windows.uia import SurfaceUnavailable
    m = MonitorInfo("p", (0, 0, 10, 10), (0, 0, 10, 10), 96)
    with pytest.raises(ValueError):
        m.logical_to_physical(HUGE, 0)

    class Backend:
        windows = ["junk"]
        monitors = ["junk"]
        session = SessionState(locked="false", idle_seconds=HUGE)

        def list_windows(self):
            return self.windows

        def move(self, hwnd, rect):
            return None
    ad = Win32Adapter(backend=Backend())
    with pytest.raises(SurfaceUnavailable):
        ad.windows()
    with pytest.raises(SurfaceUnavailable):
        ad.monitors()
    sess = ad.session()
    # Corrupt session fields sanitise to unknown, never a
    # fabricated unlocked/idle-forever reading.
    assert sess.locked is True
    assert sess.idle_seconds == 86400 * 365.0
    with pytest.raises(SurfaceUnavailable):
        ad.move_window(1, (0, 0, 10, 10))
    with pytest.raises(SurfaceUnavailable):
        ad.move_window(HUGE, (0, 0, 10, 10))
    assert SECRET not in repr(WindowInfo(1, SECRET))
    with pytest.raises(ValueError):
        ad.wait_idle(HUGE)


def test_probes_huge_and_cache_isolation():
    from friday.windows.probes import BuddyBudget, CapabilityRegistry
    assert BuddyBudget().check_idle(HUGE, 1) is False
    from friday.windows.probes import Capability as _Cap
    from friday.windows.probes import Rung as _Rung
    reg = CapabilityRegistry(
        ttl_seconds=HUGE,
        probe_fn=lambda n: _Cap(n, False, _Rung.OFFICIAL_API,
                                "absent", "fake"))
    assert reg.ttl == 86400.0
    cap = reg.probe("winget")
    cap.available = True
    cap.detail = SECRET
    again = reg.probe("winget")
    # Mutating the returned capability must not poison the cache.
    assert again.available is False
    assert again.detail != SECRET
    reg.invalidate(["unhashable"])  # must not crash
    assert reg.best_rung(["winget"] * 200) is None
    # best_rung must not silently drop candidates past 64: an
    # available surface listed after 100 unknown names is found
    # only if the registry says it is available; use probe_fn.
    from friday.windows.probes import Capability, Rung
    reg2 = CapabilityRegistry(probe_fn=lambda n: Capability(
        n, n == "winget", Rung.OFFICIAL_API))
    got = reg2.best_rung(["nope"] * 100 + ["winget"])
    assert got is not None and got.name == "winget"


def test_operator_unknown_foreground_and_corrupt_background():
    from friday.windows.matrix import Rung
    from friday.windows.operator import WindowsOperator

    class Planner:
        def route(self, goal, **kw):
            from types import SimpleNamespace
            return SimpleNamespace(route="official", reason="",
                                   human_lane=None)

    class Kill:
        tripped = False
    op = WindowsOperator(planner=Planner(), kill_switch=Kill())
    res = op.run("do thing", {Rung.OFFICIAL_API: lambda: "done"},
                 foreground_before=0, foreground_after=lambda: 0)
    assert res.ok is False
    # Corrupt background_only must be restrictive: foreground
    # attempt is excluded, so nothing runs.
    ran = []
    res2 = op.run("do thing",
                  {Rung.FOREGROUND: lambda: ran.append(1) or "done"},
                  background_only="false",
                  foreground_before=1, foreground_after=lambda: 1)
    assert ran == [] and res2.ok is False
    # Invalid goal object whose __str__ raises must not crash.
    class Evil:
        def __str__(self):
            raise RuntimeError(SECRET)
    res3 = op.run(Evil(), {Rung.OFFICIAL_API: lambda: "done"})
    assert res3.ok is False and SECRET not in res3.goal


def test_result_huge_and_raw_sanitised():
    from friday.actions.result import ActionEvidence, ActionResult
    r = ActionResult.success(
        "click", duration_ms=HUGE,
        metadata={"n": HUGE, "lst": [float("nan"), HUGE, "ok"]})
    assert r.duration_ms == 0.0
    assert r.metadata == {"n": None, "lst": [None, None, "ok"]}
    ev = ActionEvidence()
    ev.text_appeared = 123
    assert ev.has_evidence is False
    r2 = ActionResult.success("click")
    r2.evidence = "junk"
    assert r2.verified is False


def test_grep_class_huge_helpers():
    from friday.actions.adapters.desktop import DesktopAdapter  # noqa
    from friday.actions.browser_controller import _coord as bc_coord
    from friday.actions.desktop_browser import _coord as db_coord
    from friday.actions.primitives import _timeout_ms
    assert bc_coord(HUGE) is None
    assert db_coord(HUGE) is None
    assert _timeout_ms(HUGE) == 300_000.0
    from friday.actions.chrome_launcher import cdp_reachable
    assert cdp_reachable(9333, timeout=HUGE) is False
