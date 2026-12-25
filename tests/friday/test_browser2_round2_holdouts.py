"""Browser round2 holdouts (VM-only).

Literal-read log for this round: every file under
friday/verification (7), friday/capabilities (6),
friday/abilities (3) and friday/tools (2) was read in full
(8077 lines) before fixing.  Gaps fixed generally, no
site/app/task hardcoding: own-tab default, profile file
manager, background cursor+foreground proof, observer
browser_tabs, real modal overlay, stub matrix/tool rows,
click_index stale identity, screenshot scoping.
"""
import asyncio
import sys
import types



# ---------------------------------------------------------- own tab
class _Page:
    def __init__(self, url, focus=False, vis="visible"):
        self.url = url
        self._focus = focus
        self._vis = vis

    async def evaluate(self, _js):
        return {"vis": self._vis, "focus": self._focus}


class _Ctx:
    def __init__(self, pages):
        self.pages = pages
        self.new_pages = 0

    async def new_page(self):
        self.new_pages += 1
        page = _Page("about:blank")
        self.pages.append(page)
        return page


def test_own_tab_default_never_adopts_focused_user_tab():
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    user = _Page("https://user.example/work", focus=True)
    ctx = _Ctx([user])
    chosen = asyncio.run(c._adopt_user_tab(ctx))
    assert chosen is not user
    assert ctx.new_pages == 1
    assert c._adopted_existing_tab is False
    assert c.status_view()["own_tab"] is True
    assert user.url == "https://user.example/work"


def test_adopt_only_when_explicit():
    from friday.actions.browser_controller import BrowserController
    c = BrowserController(adopt_existing_tab=True)
    user = _Page("https://user.example/work", focus=True)
    ctx = _Ctx([user])
    chosen = asyncio.run(c._adopt_user_tab(ctx))
    assert chosen is user and ctx.new_pages == 0
    assert c._adopted_existing_tab is True
    # Corrupt spelling is not explicit adoption.
    c2 = BrowserController(adopt_existing_tab="false")
    ctx2 = _Ctx([_Page("https://user.example/", focus=True)])
    asyncio.run(c2._adopt_user_tab(ctx2))
    assert ctx2.new_pages == 1


def test_desktop_navigate_opens_own_tab_first(monkeypatch):
    from friday.actions.desktop_browser import (
        DesktopBrowserController)
    calls = []
    fake = types.ModuleType("pyautogui")
    fake.hotkey = lambda *a: calls.append(("hotkey", a))
    fake.typewrite = lambda t, interval=0: calls.append(("type", t))
    fake.press = lambda k: calls.append(("press", k))
    fake.getActiveWindow = lambda: None
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    c = DesktopBrowserController()
    c._started = True
    c._ensure_foreground = lambda: True
    c._poll_text = lambda *a, **k: (
        types.SimpleNamespace(met=True), "example")
    assert c.navigate("https://example.com/")["ok"] is True
    assert calls[0] == ("hotkey", ("ctrl", "t"))
    calls.clear()
    assert c.navigate("https://example.org/")["ok"] is True
    # Own tab already open: reuse it, no second new tab and
    # never a fresh overwrite of a user tab.
    assert ("hotkey", ("ctrl", "t")) not in calls
    assert calls[0] == ("hotkey", ("ctrl", "l"))


# ------------------------------------------------- profile file manager
def test_system_actions_profile_file_manager(monkeypatch, tmp_path):
    from friday.actions import system
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    sa = system.SystemActions(
        preferred_apps={"file_manager": "RustyFiles"})
    res = sa.launch_app("explorer")
    assert res.is_success is True
    assert res.evidence.raw == {
        "dry_run": True, "command": "rustyfiles"}


def test_open_file_folder_uses_profile_manager(monkeypatch, tmp_path):
    from friday.actions import system
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    spawned = []
    sa = system.SystemActions(
        preferred_apps={"apps.file_manager": "RustyFiles"})
    sa._spawn = lambda cmd, args=(): spawned.append((cmd, args))
    res = sa.open_file(str(tmp_path))
    assert res.is_success is True
    assert spawned == [("rustyfiles", (str(tmp_path),))]


def test_resolve_folder_profile_manager(tmp_path):
    from friday.windows.app_launch import resolve_folder
    spec = resolve_folder(
        "downloads", home=tmp_path,
        preferred_apps={"file_manager": "RustyFiles"})
    assert spec.process_names == ("rustyfiles.exe",)
    assert spec.title_hints == ("downloads", "rustyfiles")
    assert spec.source == (
        "known folder via profile file manager RustyFiles")
    plain = resolve_folder("downloads", home=tmp_path)
    assert plain.process_names == ("explorer.exe",)
    assert plain.title_hints == ("downloads", "file explorer")


# ------------------------------------------------ background proof
def _windows_op():
    from friday.windows.matrix import WindowsPlanner
    from friday.windows.operator import WindowsOperator
    from friday.windows.probes import Capability, Rung

    class Registry:
        def best_rung(self, surfaces):
            return Capability("wasapi", True, Rung.OFFICIAL_API)

    return WindowsOperator(
        planner=WindowsPlanner(registry=Registry()))


def test_background_proof_needs_cursor_and_foreground():
    from friday.windows.probes import Rung
    op = _windows_op()
    # Foreground same, cursor moved: disturbed, rejected.
    r = op.run("mute volume", {Rung.OFFICIAL_API: lambda: "ok"},
               foreground_before=11, foreground_after=lambda: 11,
               cursor_before=(5, 5), cursor_after=lambda: (9, 5))
    assert r.ok is False and r.foreground_disturbed is True
    # No cursor proof: unverified, never background-safe.
    r = op.run("mute volume", {Rung.OFFICIAL_API: lambda: "ok"},
               foreground_before=11, foreground_after=lambda: 11)
    assert r.ok is False
    assert r.evidence == (
        "background disturbance unverified: no cursor snapshot "
        "source attached; result not trusted as background-safe")
    # Both unchanged: proven background.
    r = op.run("mute volume", {Rung.OFFICIAL_API: lambda: "ok"},
               foreground_before=11, foreground_after=lambda: 11,
               cursor_before=(5, 5), cursor_after=lambda: (5, 5))
    assert r.ok is True and r.foreground_disturbed is False


# ------------------------------------------------ observer tabs
def test_environment_observer_populates_browser_tabs():
    from friday.perception.environment import EnvironmentObserver

    class Session:
        available = True

        def list_tabs(self):
            return [
                {"index": 0, "url": "https://a.example/x?tok=1",
                 "title": "A", "active": False},
                {"index": 1, "url": "https://b.example/",
                 "title": "B", "active": True},
            ]

    obs = EnvironmentObserver(browser_session=Session())
    env = obs.snapshot()
    assert [t.title for t in env.browser_tabs] == ["A", "B"]
    assert env.browser_tabs[1].active is True
    assert env.browser_tabs[0].url == "https://a.example/x?[redacted]"
    assert env.is_tab_open("b.example") is True
    assert obs.last_tabs_error == ""


def test_environment_observer_tabs_unknown_not_empty_clean():
    from friday.perception.environment import EnvironmentObserver

    class Broken:
        available = True

        def list_tabs(self):
            raise RuntimeError("cdp gone")

    obs = EnvironmentObserver(browser_session=Broken())
    env = obs.snapshot()
    assert env.browser_tabs == []
    assert obs.last_tabs_error == "browser tabs unknown: RuntimeError"


# ------------------------------------------------ modal overlay
def test_world_state_modal_overlay_real():
    from friday.perception.types import (
        BoundingBox, BrowserElement, UIElement)
    from friday.perception.world_state import WorldStateBuilder
    box = BoundingBox(0, 0, 100, 100)
    b = WorldStateBuilder()
    b.set_browser_state("https://x.example/", "x", [
        BrowserElement(
            tag="div", text="Delete?", role="alertdialog",
            clickable=False, visible=True, bbox=box,
            attributes={"aria-modal": "true"})])
    assert b.build().derived.has_modal_overlay is True

    b = WorldStateBuilder()
    b.add_ui_elements([UIElement(
        text="Save changes?", control_type="Window", bbox=box,
        class_name="#32770")])
    assert b.build().derived.has_modal_overlay is True

    # An article about modals is not a modal overlay.
    b = WorldStateBuilder()
    b.set_browser_state("https://x.example/", "x", [
        BrowserElement(
            tag="p", text="How modal dialogs work",
            role="paragraph", clickable=False, visible=True,
            bbox=box)])
    assert b.build().derived.has_modal_overlay is False


# ------------------------------------------------ stub matrix / tools
def test_matrix_stub_rows_honest_not_official():
    from friday.windows.matrix import MATRIX, WindowsPlanner
    from friday.windows.probes import Capability, Rung
    assert [(e.task, e.official_wired) for e in MATRIX
            if e.official_wired] == [
        ("open_app_file_folder", True), ("volume", True),
        ("screenshot_read", True)]
    assert len(MATRIX) == 24
    assert all(e.official_wired is False for e in MATRIX
               if e.task not in ("open_app_file_folder", "volume",
                                 "screenshot_read"))

    class Registry:
        def best_rung(self, surfaces):
            return Capability(surfaces[0], True, Rung.OFFICIAL_API)

    planner = WindowsPlanner(registry=Registry())
    wifi = planner.route("turn wifi off")
    assert wifi.route == "gui"
    assert wifi.reason == (
        "official route not wired yet for wifi_bluetooth "
        "(WinRT WiFi/Radios); GUI route: Settings GUI")
    assert wifi.surface == "winrt_radios"
    shot = planner.route("take a screenshot")
    assert shot.route == "official"
    assert shot.reason == (
        "uia available: BitBlt/PrintWindow capture -> OCR/vision; "
        "UIA/DOM tree first")


def test_default_tools_stub_honest():
    from friday.tools.registry import (
        ToolCapability, build_default_registry)
    reg = build_default_registry()
    tools = reg.find_tools(ToolCapability.CLICK_ELEMENT)
    assert [(t.name, t.implemented) for t in tools] == [
        ("browser.click", False), ("desktop.click", False)]
    assert reg.find_tools(
        ToolCapability.CLICK_ELEMENT,
        implemented_only=True) == []


# ------------------------------------------------ click_index stale
class _Loc:
    def __init__(self, page):
        self._page = page

    async def count(self):
        return 1

    @property
    def first(self):
        return self

    async def scroll_into_view_if_needed(self, timeout=0):
        pass

    async def click(self, timeout=0):
        self._page.clicks += 1


class _ClickPage:
    def __init__(self, url="https://a.example/"):
        self.url = url
        self.clicks = 0
        self.mouse = types.SimpleNamespace(
            click=self._mouse_click)

    async def _mouse_click(self, x, y):
        self.clicks += 1

    def locator(self, _sel):
        return _Loc(self)

    def get_by_text(self, *a, **k):
        return _Loc(self)

    def get_by_role(self, *a, **k):
        return _Loc(self)

    async def evaluate(self, _js):
        return 0


def _controller(page):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    c._submit = lambda coro: asyncio.run(coro)
    return c


def test_click_index_stale_page_identity_refused():
    page = _ClickPage("https://new.example/")
    c = _controller(page)
    els = [{"index": 0, "text": "Delete", "tag": "button",
            "selector": "#del", "x": 5, "y": 5,
            "page_url": "https://old.example/",
            "observation_id": "obs-1"}]
    c._latest_observation_id = "obs-1"
    res = c.click_index(0, els)
    assert res == {
        "ok": False, "clicked_index": 0, "stale": True,
        "error": "stale element identity: page changed since "
                 "observation; re-observe before acting"}
    assert page.clicks == 0


def test_click_index_stale_observation_refused():
    page = _ClickPage("https://a.example/")
    c = _controller(page)
    els = [{"index": 0, "text": "Delete", "tag": "button",
            "selector": "#del", "x": 5, "y": 5,
            "page_url": "https://a.example/",
            "observation_id": "obs-old"}]
    c._latest_observation_id = "obs-new"
    res = c.click_index(0, els)
    assert res == {
        "ok": False, "clicked_index": 0, "stale": True,
        "error": "stale element identity: observation superseded; "
                 "re-observe before acting"}
    assert page.clicks == 0


def test_observe_stamps_identity_binding():
    page = _ClickPage("https://a.example/page")

    async def _wait(*a, **k):
        return None

    async def _title():
        return "A"

    async def _eval(_js):
        return {"elements": [{
            "index": 0, "text": "Go", "role": "button",
            "tag": "button", "editable": False,
            "selector": "#go", "visible": True,
            "in_view": True, "x": 5, "y": 5}],
            "partial_reasons": []}

    page.wait_for_load_state = _wait
    page.title = _title
    page.evaluate = _eval
    c = _controller(page)
    obs = c.observe_interactive()
    assert obs["ok"] is True
    assert obs["observation_id"] == "obs-1"
    el = obs["elements"][0]
    assert el["observation_id"] == obs["observation_id"]
    assert el["page_url"] == "https://a.example/page"
    # Fresh bound element clicks; after a re-observe it is stale.
    assert c.click_index(0, obs["elements"])["ok"] is True
    c.observe_interactive()
    res = c.click_index(0, obs["elements"])
    assert res == {
        "ok": False, "clicked_index": 0, "stale": True,
        "error": "stale element identity: observation superseded; "
                 "re-observe before acting"}


# ------------------------------------------------ screenshot scoping
def test_capture_screenshot_region_scoped(tmp_path, monkeypatch):
    from friday.verification import screenshot_evidence as se
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))
    seen = {}

    class FakeCapture:
        last_error = ""

        def grab(self, monitor=0, region=None):
            seen["monitor"] = monitor
            seen["region"] = region
            return types.SimpleNamespace(
                save=lambda p: open(p, "wb").write(b"\x89PNG\r\n\x1a\n" + b"0" * 64))

    shot = se.capture_screenshot(
        label="scoped", screen_capture=FakeCapture(),
        region=(10, 20, 300, 200))
    assert shot.captured is True
    assert seen["region"] == (10, 20, 300, 200)
    assert shot.scope == "region:10,20,300,200"
    bad = se.capture_screenshot(
        label="bad", screen_capture=FakeCapture(),
        region=(0, 0, 0, 10))
    assert bad.captured is False
    assert bad.error == "capture region invalid; nothing captured"
    assert bad.scope == "invalid"
    assert bad.path == "" and bad.size == 0 and bad.sha256 == ""


def test_capture_browser_screenshot_page_scoped(
        tmp_path, monkeypatch):
    from friday.verification import screenshot_evidence as se
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))

    class Browser:
        available = True

        def screenshot_image(self):
            return types.SimpleNamespace(
                image=types.SimpleNamespace(
                    save=lambda p: open(p, "wb").write(b"\x89PNG\r\n\x1a\n" + b"0" * 64),
                    size=(10, 10)),
                width=10, height=10)

    shot = se.capture_browser_screenshot(Browser(), label="page")
    assert shot.captured is True
    assert shot.scope == "browser_page"
    # No browser: honest failure, never a full-desktop grab
    # passed off as page evidence.
    none_shot = se.capture_browser_screenshot(None, label="page")
    assert none_shot.captured is False
    assert none_shot.error == (
        "browser page capture unavailable; no full-screen "
        "substitute taken")
    assert none_shot.scope == "browser_page"
    assert none_shot.path == "" and none_shot.size == 0
