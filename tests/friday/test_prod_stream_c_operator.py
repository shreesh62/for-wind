"""Stream C production regressions: operator / DM / sign-in /
Windows lanes. Fixtures and fakes only; nothing is sent, paid,
deleted or signed into for real."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.human import (  # noqa: E402
    Element, HumanOperator, Observation, RoutineStep, RoutineStore)
from friday.human.background import (  # noqa: E402
    BackgroundSession, capability_report)
from friday.human.fast_dm import build_dm_plan, parse_dm_command  # noqa: E402
from friday.human.lanes import (  # noqa: E402
    FocusGuard, FocusSnapshot, LaneRouter, dedicated_chrome_command)
from friday.human.perception import diff  # noqa: E402
from friday.human.surfaces import BrowserSurface, SurfaceUnavailable  # noqa: E402
from friday.profile import Profile, ProfileGate  # noqa: E402
from friday.profile.credentials import (  # noqa: E402
    CredentialBroker, InMemoryBackend)
from friday.signin import SignInExecutor  # noqa: E402
from friday.windows.chrome import ChromeBridge, ChromeSession  # noqa: E402
from friday.windows.uia import (  # noqa: E402
    SurfaceUnavailable as WinSurfaceUnavailable)
from friday.windows.matrix import WindowsPlanner, classify_goal  # noqa: E402
from friday.windows.operator import WindowsOperator  # noqa: E402
from friday.windows.probes import (  # noqa: E402
    Capability, CapabilityRegistry, Rung)


def el(name, role="button", type_="", value=""):
    return Element(ref=name[:8], role=role, name=name, text=name,
                   value=value, attrs={"type": type_, "selector": ""})


def obs(text="", elements=(), url="https://www.instagram.com/",
        title="Instagram"):
    return Observation(surface="browser", title=title, url=url,
                       elements=tuple(elements), text=text)


def limitless_gate():
    return ProfileGate(Profile(user_name="T",
                               autonomy_preset="limitless"))


class FakeSite:
    name = "browser"

    def __init__(self, pages, transitions=None):
        self.pages = pages
        self.transitions = transitions or {}
        self.url = "about:blank"
        self.values = {}
        self.actions = []

    def observe(self):
        title, elements, text = self.pages.get(
            self.url, ("Blank", [], ""))
        els = tuple(Element(e.ref, e.role, e.name, e.text,
                            self.values.get(e.name, e.value),
                            e.enabled, e.bounds, e.attrs)
                    for e in elements)
        return Observation("browser", title, self.url, els,
                           text + " " + " ".join(self.values.values()),
                           source="fake")

    def open(self, target):
        self.actions.append(("open", target))
        self.url = target

    def click(self, element):
        self.actions.append(("click", element.label))
        nxt = self.transitions.get((self.url, element.label))
        if nxt:
            self.url = nxt

    def type_text(self, element, text):
        self.actions.append(("type", element.label if element else "",
                             text))
        if element is not None:
            self.values[element.name] = text

    def press_key(self, key):
        self.actions.append(("key", key))

    def scroll(self, direction="down", amount=3):
        self.actions.append(("scroll", direction))

    def screenshot(self):
        return "fake-shot"


def operator(surface, tmp_path, **kw):
    return HumanOperator(surface, limitless_gate(),
                         routines=RoutineStore(tmp_path),
                         pace_seconds=0, sleeper=lambda s: None, **kw)


# -- DM macro: exact recipient, never a substring neighbour ----------
def test_dm_draft_refuses_substring_recipient(tmp_path):
    inbox = "https://www.instagram.com/direct/inbox/"
    site = FakeSite({inbox: ("Direct", [
        el("Search", "textbox"), el("jasleen.k"),
        el("jasleen official"), el("Message...", "textbox")],
        "Messages jasleen.k jasleen official")})
    plan = build_dm_plan("instagram", "jasleen", "hi fixture")
    result = operator(site, tmp_path).run(
        plan.routine_key + ":draft", plan.toggle,
        plan.pre_confirm_steps)
    assert not result.ok
    # The wrong person's thread was never opened, nothing typed
    # into a composer, nothing sent.
    assert ("click", "jasleen.k") not in site.actions
    assert not any(a[0] == "type" and a[1] == "Message..."
                   for a in site.actions)


def test_dm_parse_colon_variant_and_exact_steps():
    plan = parse_dm_command("dm jasleen on instagram: hi: there")
    assert plan is not None
    assert plan.recipient == "jasleen" and plan.message == "hi: there"
    assert all(s.exact for s in plan.pre_confirm_steps[1:])
    assert plan.send_steps[0].exact


def test_dm_routine_never_persists_message_text(tmp_path):
    store = RoutineStore(tmp_path)
    store.record("dm:instagram:jasleen:draft", "messaging", [
        RoutineStep("type", "Message...", text="private fixture hello",
                    expect="private fixture hello")])
    blob = (tmp_path / "routines.json").read_text(encoding="utf-8")
    assert "private fixture hello" not in blob
    assert store.get("dm:instagram:jasleen:draft") is not None


# -- executor concurrency / lanes / focus guard -----------------------
def test_concurrent_run_cannot_rewrite_running_lane(tmp_path):
    """A background run queueing on the surface lock must not flip
    the foreground task already executing into the background lane
    (where its desktop click would be refused)."""
    entered, release = threading.Event(), threading.Event()

    class SlowDesktop(FakeSite):
        name = "desktop"

        def __init__(self):
            super().__init__(
                {"app://x": ("App", [el("Compose"), el("Send")],
                             "Compose Send"),
                 "app://y": ("App", [el("Send")],
                             "Send New Message"),
                 "app://z": ("App", [el("Done")], "Done")},
                {("app://x", "Compose"): "app://y",
                 ("app://y", "Send"): "app://z"})
            self.url = "app://x"
            self.calls = 0

        def observe(self):
            self.calls += 1
            if self.calls == 2:      # after-obs of step 1
                entered.set()
                release.wait(5)
            return super().observe()

    site = SlowDesktop()
    op = operator(site, tmp_path)
    results = {}

    def fg():
        results["fg"] = op.run("fg task", "browser", [
            RoutineStep("click", "Compose", expect="New Message"),
            RoutineStep("click", "Send")],
            lane="foreground")

    def bg():
        results["bg"] = op.run("bg task", "browser",
                               [RoutineStep("read")],
                               lane="background")

    t_fg = threading.Thread(target=fg)
    t_fg.start()
    assert entered.wait(5)
    t_bg = threading.Thread(target=bg)
    t_bg.start()
    time.sleep(0.3)                  # bg run() has queued by now
    release.set()
    t_fg.join(5)
    t_bg.join(5)
    assert results["fg"].ok, results["fg"].detail
    assert results["bg"].ok


def test_lane_router_translates_operator_actions():
    router = LaneRouter()
    for action in ("click", "type", "key", "read", "scroll",
                   "screenshot", "wait"):
        assert router.route(action).lane == "background", action
    assert router.route("open").lane == "foreground"
    assert router.route("send_input").lane == "foreground"
    assert router.route("nonsense_kind").lane == "foreground"


def test_background_desktop_click_still_refused(tmp_path):
    """The action-name mapping must not let a desktop click ride
    into the background lane: executor re-checks the surface."""
    site = FakeSite({"app://x": ("App", [el("Compose")], "Compose")})
    site.name = "desktop"
    site.url = "app://x"
    result = operator(site, tmp_path).run(
        "bg click", "browser", [RoutineStep("click", "Compose")],
        lane="background")
    assert not result.ok
    assert "background_unavailable" in result.detail
    assert site.actions == []


def test_background_composite_browser_and_registration(tmp_path):
    inbox = "https://example.com/"
    browser = FakeSite(
        {inbox: ("Home", [el("Compose")], "Home Compose"),
         "https://example.com/compose": (
             "Compose", [el("Send")], "New Message")},
        {(inbox, "Compose"): "https://example.com/compose"})
    browser.url = inbox

    class Composite:
        name = "composite"

        def __init__(self):
            self.browser = browser
            self.desktop = None
            self._active = browser

        def __getattr__(self, item):
            return getattr(browser, item)

    session = BackgroundSession()
    router = LaneRouter()
    seen = {}
    orig_click = browser.click

    def click(element):
        seen["active"] = dict(router.active_background)
        seen["busy"] = session.busy
        orig_click(element)

    browser.click = click
    op = operator(Composite(), tmp_path, lane_router=router,
                  background_session=session)
    result = op.run("bg browser click", "browser",
                    [RoutineStep("click", "Compose",
                                 expect="New Message")],
                    lane="background")
    assert result.ok, result.detail
    assert seen["active"] and seen["busy"]     # visible while running
    assert router.active_background == {}      # cleaned up after
    assert not session.busy


def test_focus_guard_violation_fails_background_step(tmp_path):
    url = "https://example.com/"
    site = FakeSite(
        {url: ("Home", [el("Compose")], "Home Compose"),
         "https://example.com/compose": (
             "Compose", [el("Send")], "New Message")},
        {(url, "Compose"): "https://example.com/compose"})
    site.url = url
    snapshots = iter([FocusSnapshot(foreground_hwnd=1, cursor=(0, 0)),
                      FocusSnapshot(foreground_hwnd=2, cursor=(9, 9),
                                    clipboard_hash="changed")])
    guard = FocusGuard(snapshot_fn=lambda: next(snapshots))
    result = operator(site, tmp_path, focus_guard=guard).run(
        "bg guarded", "browser",
        [RoutineStep("click", "Compose", expect="New Message")],
        lane="background")
    assert not result.ok
    assert "focus guard" in result.detail
    assert guard.violations


def test_snapshot_diff_value_change_is_evidence():
    before = obs(elements=[el("Subject", "textbox", value="")])
    after = obs(elements=[el("Subject", "textbox", value="Invoice")])
    assert diff(before, after).value_changed
    assert diff(before, after).changed


def test_routine_replay_hits_payment_gate(tmp_path):
    site = FakeSite({"https://shop.example/": (
        "Shop", [el("Pay now")], "Shop Pay now")})
    site.url = "https://shop.example/"
    op = operator(site, tmp_path)
    op.routines.record("finish shopping", "browser",
                       [RoutineStep("click", "Pay now")])
    result = op.run("finish shopping", "browser")   # replay, no steps
    assert not result.ok
    assert result.status == "needs_approval"
    assert site.actions == []


# -- browser surface hardening ----------------------------------------
@pytest.mark.parametrize("url", [
    "http://localhost:8801/", "http://localhost.:8801/",
    "http://127.1:8801/", "http://0.0.0.0:8801/",
    "http://[::1]:8801/", "http://2130706433:8801/",
    "file:///etc/passwd", "javascript:alert(1)"])
def test_browser_surface_refuses_loopback_and_schemes(url):
    class Page:
        def goto(self, target, wait_until=None):
            raise AssertionError("must not navigate")
    with pytest.raises(SurfaceUnavailable):
        BrowserSurface(Page()).open(url)


def test_browser_surface_selector_ambiguity_refused():
    class Loc:
        @property
        def first(self):
            return self

        def count(self):
            return 2

        def click(self):
            raise AssertionError("must not click a guess")

    class Page:
        def locator(self, selector):
            return Loc()

    dup = Element(ref="e1", role="button", name="Send", text="Send",
                  attrs={"selector": "#send", "type": ""})
    with pytest.raises(SurfaceUnavailable):
        BrowserSurface(Page()).click(dup)


# -- sign-in ------------------------------------------------------------
class SignInSurface:
    name = "browser"

    def __init__(self, pages):
        self.pages = list(pages)
        self.actions = []

    def observe(self):
        return self.pages[0] if len(self.pages) == 1 \
            else self.pages.pop(0)

    def open(self, target):
        self.actions.append(("open", target))

    def click(self, element):
        self.actions.append(("click", element.label))

    def type_text(self, element, text):
        self.actions.append(("type", element.label))

    def press_key(self, key):
        self.actions.append(("key", key))


def signin_broker():
    profile = Profile(user_name="Owner", autonomy_preset="limitless")
    broker = CredentialBroker(profile, InMemoryBackend())
    broker.store("instagram", "alice.fixture", "pw-fixture-123",
                 origin="https://instagram.com")
    return profile, broker


def test_signin_phishing_start_url_never_opened():
    profile, broker = signin_broker()
    surface = SignInSurface([obs(url="about:blank")])
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0).sign_in(
        "instagram",
        start_url="https://instagram-login.example.com/")
    assert result.status == "phishing"
    assert surface.actions == []          # not even opened


def test_signin_http_downgrade_start_url_never_opened():
    profile, broker = signin_broker()
    surface = SignInSurface([obs(url="about:blank")])
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0).sign_in(
        "instagram", start_url="http://www.instagram.com/")
    assert result.status in ("refused", "phishing")
    assert surface.actions == []


def test_signin_post_action_identity_must_verify():
    profile, broker = signin_broker()
    form = obs("Log in", [el("Username", "input", "text"),
                          el("Password", "input", "password"),
                          el("Log in")])
    home_no_identity = obs(
        "Home Search Explore Messages Profile", [el("Sign out")])
    surface = SignInSurface([form, form, home_no_identity])
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0).sign_in("instagram")
    assert result.status == "unknown"
    assert result.human_needed
    assert "identity is not visible" in result.detail


# -- windows --------------------------------------------------------------
def all_available():
    def probe(name):
        from friday.windows.probes import _SURFACES
        rung, binding, _ = _SURFACES[name]
        return Capability(name, True, rung, "fake", binding)
    return CapabilityRegistry(probe_fn=probe)


def test_windows_payment_wording_and_consequential_ask():
    planner = WindowsPlanner(registry=all_available(),
                             gate=limitless_gate())
    assert planner.route("pay the bill in gmail").route == "human_lane"
    assert planner.route(
        "open checkout and buy this").route == "human_lane"
    assert planner.route("install vlc").route == "ask"
    assert planner.route("shutdown pc").route == "ask"
    assert planner.route("mute volume").route == "official"
    assert classify_goal("openai website") is None


def test_windows_operator_kill_between_rungs():
    from friday.human.executor import KillSwitch
    kill = KillSwitch()
    op = WindowsOperator(
        planner=WindowsPlanner(registry=all_available(),
                               gate=limitless_gate()),
        kill_switch=kill)

    def trip_and_fail():
        kill.trip()
        raise RuntimeError("api down")

    result = op.run("mute volume", {
        Rung.OFFICIAL_API: trip_and_fail,
        Rung.FOREGROUND: lambda: "foreground ran"})
    assert not result.ok
    assert "kill" in result.evidence
    assert not any("ok" in a for a in result.attempts)


def test_windows_operator_background_only_excludes_foreground():
    op = WindowsOperator(
        planner=WindowsPlanner(registry=all_available(),
                               gate=limitless_gate()))
    result = op.run("mute volume",
                    {Rung.FOREGROUND: lambda: "fg"},
                    background_only=True,
                    foreground_before=1,
                    foreground_after=lambda: 1)
    assert not result.ok


def test_probe_failure_is_unavailable_not_crash():
    def boom(name):
        raise RuntimeError("probe exploded")
    registry = CapabilityRegistry(probe_fn=boom)
    cap = registry.probe("uia")
    assert not cap.available
    assert "probe failed" in cap.detail


def test_chrome_bridge_connector_mislabel_refused():
    bridge = ChromeBridge(connector=lambda mode: ChromeSession(
        "dedicated_profile", connected=True,
        is_dedicated_fallback=True))
    with pytest.raises(WinSurfaceUnavailable):
        bridge.connect_real_profile()


def test_dedicated_command_refuses_real_user_data_dirs(tmp_path):
    for bad in ("/home/u/.config/google-chrome",
                "/home/u/.config/chromium",
                "C:/Users/u/AppData/Local/Google/Chrome/User Data"):
        plan = dedicated_chrome_command(
            "/usr/bin/google-chrome", Path(bad),
            explicit_fallback=True)
        assert plan["status"] == "refused", bad
    plan = dedicated_chrome_command(
        "/usr/bin/google-chrome", tmp_path / "jarvis",
        debugging_port=9333.9, explicit_fallback=True)
    assert plan["status"] == "refused"
    plan = dedicated_chrome_command(
        "/usr/bin/chromium", tmp_path / "jarvis",
        explicit_fallback=True)
    assert plan["status"] == "refused"


def test_capability_report_honest_off_windows():
    rows = capability_report(on_windows=False)
    assert all(r["feasible"] != "yes" for r in rows)
    session = BackgroundSession()
    session.begin("t", "work")
    assert session.orb_state("offline") == "offline"
    assert session.orb_state("idle") == "background_busy"


def test_uia_find_exact_first_and_ambiguous_refused():
    from friday.windows.uia import (
        FakeUiaBackend, UiaAdapter, UiaElement)
    els = [UiaElement("jasleen.k", "Button"),
           UiaElement("jasleen official", "Button"),
           UiaElement("Send", "Button")]
    adapter = UiaAdapter(backend=FakeUiaBackend(els))
    assert adapter.find("send").name == "Send"
    with pytest.raises(WinSurfaceUnavailable):
        adapter.find("jasleen")


def test_scheduled_task_trigger_validated_before_com_create():
    from types import SimpleNamespace

    from friday.windows.real_backends import register_scheduled_task
    created = []

    class FakeTask:
        RegistrationInfo = SimpleNamespace(Description="")
        Settings = SimpleNamespace(WakeToRun=False)

        class Triggers:
            @staticmethod
            def Create(kind):
                created.append(kind)
                return SimpleNamespace(StartBoundary="")

        class Actions:
            @staticmethod
            def Create(kind):
                return SimpleNamespace(Path="", Arguments="")

    class FakeService:
        def Connect(self):
            pass

        def GetFolder(self, path):
            return SimpleNamespace(
                RegisterTaskDefinition=lambda *a: None)

        def NewTask(self, flags):
            return FakeTask()

    spec = SimpleNamespace(name="x", description="", trigger="weekly",
                           start_time="", command="cmd",
                           arguments="", wake=False)
    with pytest.raises(WinSurfaceUnavailable):
        register_scheduled_task(spec, com_factory=FakeService)
    assert created == []       # nothing created for a bad trigger
