"""Audit callers11 holdouts: browser unknown-vs-empty at call sites.

Fakes model the audit-browser10 contract: estimated viewport
(ok:False/estimated:True), empty read_text/links/url/tabs with
last_error set, links_supported=False, screenshot None+last_error,
settle_error/verify_error/changed_unknown on landed actions.
Unknown must never read as empty/clean/measured, and a landed
action with unknown settle must never invite a duplicate.
"""

from __future__ import annotations

import asyncio
import json
import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

import pytest

from friday.browser_unknown import (
    empty_unknown, list_unknown, measured_viewport, screenshot_unknown)


# ---------------------------------------------------------------- helper
class _Err:
    last_error = "read_text failed: TimeoutError: boom"


def test_helper_empty_with_last_error_is_unknown_not_empty():
    assert empty_unknown(_Err(), "", "text")
    assert empty_unknown(_Err(), [], "tabs")
    assert list_unknown(_Err(), [], "tabs")
    assert screenshot_unknown(_Err(), None)
    # Non-empty observed content beside a current error is
    # partial evidence, never the complete text/list.
    assert "partial" in empty_unknown(_Err(), "real text", "text")
    assert "partial" in list_unknown(_Err(), [{"index": 0}], "tabs")


def test_helper_desktop_read_flag_overrides_sticky_error():
    class Desktop:
        last_error = "foreground unverified: earlier failure"
        _read_unknown = False
    assert empty_unknown(Desktop(), "", "text") is None
    Desktop._read_unknown = True
    assert empty_unknown(Desktop(), "", "text")


def test_helper_known_empty_and_unsupported_links():
    class Clean:
        last_error = None
    assert empty_unknown(Clean(), "", "text") is None
    assert list_unknown(Clean(), [], "tabs") is None

    class NoDom:
        last_error = None
        links_supported = False
    assert "unsupported" in list_unknown(NoDom(), [], "links")


@pytest.mark.parametrize("vp", [
    {"width": 1280, "height": 800, "ok": False, "estimated": True,
     "error": "viewport_size unknown: ValueError: no window"},
    {"width": 1280, "height": 800, "estimated": True},
    {"width": 0, "height": 800},
    {"width": "wide", "height": 800},
    None, {}, {"width": float("nan"), "height": 10},
])
def test_helper_estimated_or_malformed_viewport_refused(vp):
    width, height, err = measured_viewport(vp)
    assert width is None and height is None and err


def test_helper_measured_viewport_accepted():
    assert measured_viewport(
        {"width": 1600, "height": 900, "ok": True,
         "estimated": False}) == (1600, 900, None)
    # Legacy shape without flags is measured, not fabricated.
    assert measured_viewport({"width": 800, "height": 600})[:2] == (800, 600)


# ------------------------------------------------------- verification wall
class _WallBrowser:
    available = True

    def __init__(self, url="https://example.test/page", text="hello",
                 last_error=None):
        self._url, self._text = url, text
        self.last_error = last_error

    def current_url(self):
        return self._url

    def read_text(self, limit):
        return self._text[:limit]


def test_wall_empty_read_with_last_error_is_not_clean():
    from friday.capabilities.verification_wall import (
        _wall_state, wait_for_human_verification)
    browser = _WallBrowser(text="", last_error="read_text failed: TimeoutError")
    assert _wall_state(browser) is None
    assert wait_for_human_verification(browser, timeout=0.1) is False


def test_wall_empty_url_with_last_error_is_not_clean():
    from friday.capabilities.verification_wall import _wall_state
    browser = _WallBrowser(url="", text="ordinary content",
                           last_error="current_url unknown: RuntimeError")
    assert _wall_state(browser) is None


def test_wall_known_clean_and_known_wall():
    from friday.capabilities.verification_wall import (
        _wall_state, wait_for_human_verification)
    assert _wall_state(_WallBrowser()) is False
    assert wait_for_human_verification(_WallBrowser(), timeout=0.1) is True
    assert _wall_state(_WallBrowser(
        text="Please verify you are human")) is True
    assert _wall_state(_WallBrowser(
        url="https://example.test/captcha", text="")) is True


def test_wall_read_exception_and_missing_reader_are_unknown():
    from friday.capabilities.verification_wall import _wall_state

    class Boom(_WallBrowser):
        def read_text(self, limit):
            raise RuntimeError()  # empty message must still be typed
    assert _wall_state(Boom()) is None

    class NoRead:
        available = True
        last_error = None
        def current_url(self):
            return "https://example.test/"
    assert _wall_state(NoRead()) is None


def test_wall_unknown_then_known_clean_clears():
    from friday.capabilities.verification_wall import (
        wait_for_human_verification)

    class Flaky(_WallBrowser):
        def __init__(self):
            super().__init__(text="", last_error="read_text failed: OSError")
            self.calls = 0
        def read_text(self, limit):
            self.calls += 1
            if self.calls > 1:
                self.last_error = None
                return "ordinary page content"
            return ""
    assert wait_for_human_verification(Flaky(), timeout=3.0) is True


# ---------------------------------------------------------------- research
class _ResearchBrowser:
    available = True
    links_supported = True

    def __init__(self, search=None, pages=None, read_error=None):
        self._search = search or {
            "ok": True, "text": "results",
            "links": [{"href": "https://src.example/a"}]}
        self._pages = pages or {}
        self._url = "https://search.example/"
        self.last_error = None
        self._read_error = read_error

    def search_web(self, query):
        return self._search

    def current_url(self):
        return self._url

    def navigate(self, url):
        self._url = url
        if url in self._pages or self._read_error:
            return {"ok": True, "url": url}
        return {"ok": False, "error": "ValueError: nope"}

    def read_text(self, max_chars=4000):
        if self._read_error:
            self.last_error = self._read_error
            return ""
        return self._pages.get(self._url, "")[:max_chars]


def _research(browser):
    from friday.capabilities.research import research
    from friday.verification.evidence_law import ExecutionEvidence
    evidence = ExecutionEvidence()
    return research("topic", browser, evidence, max_sources=2), evidence


def test_research_empty_read_with_last_error_is_unknown_not_no_content():
    result, evidence = _research(_ResearchBrowser(
        read_error="read_text failed: TimeoutError: slow"))
    assert result.success is False
    assert result.sources_read == 0
    assert any("TimeoutError" in u for u in result.unknown)
    assert "unknown" in result.error
    assert not result.source_urls


def test_research_partial_search_surfaces_unknown_half():
    browser = _ResearchBrowser(
        search={"ok": True, "text": "", "links": [],
                "partial": True, "text_error": "TimeoutError: t",
                "links_error": "RuntimeError: l"},
        pages={})
    result, _ = _research(browser)
    assert result.success is False
    assert any("text_error" in u for u in result.unknown)
    assert any("links_error" in u for u in result.unknown)


def test_research_links_unsupported_is_unknown_not_no_links():
    browser = _ResearchBrowser(
        search={"ok": True, "text": "some results", "links": []})
    browser.links_supported = False
    result, _ = _research(browser)
    assert any("links unknown" in u for u in result.unknown)


def test_research_nav_failure_collected_and_success_keeps_unknown_note():
    browser = _ResearchBrowser(
        search={"ok": True, "text": "results", "links": [
            {"href": "https://good.example/a"},
            {"href": "https://bad.example/b"}]},
        pages={"https://good.example/a": "real source content"})
    result, _ = _research(browser)
    assert result.success is True
    assert any("navigate" in u and "bad.example" in u
               for u in result.unknown)


def test_research_malformed_search_and_links():
    result, _ = _research(_ResearchBrowser(search=["not", "dict"]))
    assert result.success is False and "not dict" in result.error
    from friday.capabilities.research import _select_best_links
    assert _select_best_links(
        ["junk", {"href": 42}, {"href": "https://ok.example/x"}], 3
    ) == ["https://ok.example/x"]


# ---------------------------------------------------------------- web agent
def _els(*texts):
    return [{"index": i, "role": "button", "tag": "button", "text": t,
             "editable": "input" in t.lower(), "x": 10, "y": 20}
            for i, t in enumerate(texts)]


class _AgentBrowser:
    available = True

    def __init__(self, pages=None, text="page content", last_error=None):
        self._pages = pages or [_els("Go")]
        self._i = 0
        self._url = "https://site.example/start"
        self._text = text
        self.last_error = last_error
        self.actions = []
        self.clicks_xy = []

    def observe_interactive(self, limit=60):
        return {"ok": True, "url": self._url, "title": "P",
                "elements": self._pages[min(self._i, len(self._pages) - 1)]}

    def read_text(self, n=1500):
        return self._text[:n]

    def current_url(self):
        return self._url

    def click_index(self, index, elements):
        self.actions.append(("click", index))
        return {"ok": True, "changed": True}

    def fill_index(self, index, value, elements):
        self.actions.append(("type", index, value))
        return {"ok": True, "verified": True, "landed": value}

    def press(self, key):
        self.actions.append(("press", key))
        return {"ok": True, "settled": True}

    def navigate(self, url):
        self.actions.append(("navigate", url))
        self._url = url
        return {"ok": True, "url": url}

    def scroll(self, direction="down", amount=600):
        self.actions.append(("scroll", direction))
        return {"ok": True, "scrolled": True}

    def screenshot_image(self):
        return b"\x89PNG-fake"

    def viewport_size(self):
        return {"width": 1000, "height": 500, "ok": True,
                "estimated": False}

    def click_xy(self, x, y):
        self.clicks_xy.append((x, y))
        return {"ok": True}


class _Router:
    def __init__(self, decisions):
        self._decisions = decisions
        self._i = 0
        self.prompts = []

    async def complete(self, prompt, **kwargs):
        from friday.models.router import ModelResponse
        self.prompts.append(prompt)
        d = self._decisions[min(self._i, len(self._decisions) - 1)]
        self._i += 1
        return ModelResponse(text=json.dumps(d), model_used="fake",
                             provider="fake")


class _Vision:
    available = True
    async def locate_element(self, shot, desc):
        return (0.5, 0.5)


def _run_agent(browser, decisions, vision=None):
    from friday.capabilities.web_agent import WebAgent
    router = _Router(decisions)
    result = WebAgent(browser, router, max_steps=6,
                      vision=vision or _Vision()).run("goal")
    return result, router


def test_agent_estimated_viewport_never_scales_a_click():
    class B(_AgentBrowser):
        def viewport_size(self):
            return {"width": 1280, "height": 800, "ok": False,
                    "estimated": True,
                    "error": "viewport_size unknown: ValueError: none"}
    browser = B()
    result, _ = _run_agent(browser, [
        {"action": "click_vision", "describe": "thing", "why": "x"},
        {"action": "stuck", "why": "stop"}])
    assert browser.clicks_xy == []
    assert any("estimated" in h for h in result.history)
    assert result.achieved is False


def test_agent_missing_viewport_method_refuses_fabricated_size():
    class B(_AgentBrowser):
        viewport_size = None
    browser = B()
    # hasattr() is True for None; the call must fail typed, not scale.
    result, _ = _run_agent(browser, [
        {"action": "click_vision", "describe": "thing", "why": "x"},
        {"action": "stuck", "why": "stop"}])
    assert browser.clicks_xy == []


def test_agent_measured_viewport_click_and_click_xy_failure_honest():
    browser = _AgentBrowser()
    result, _ = _run_agent(browser, [
        {"action": "click_vision", "describe": "thing", "why": "x"},
        {"action": "done", "why": "seen"}])
    assert browser.clicks_xy == [(500, 250)]
    assert result.achieved is True

    class FailXY(_AgentBrowser):
        def click_xy(self, x, y):
            self.clicks_xy.append((x, y))
            return {"ok": False, "error": "RuntimeError: no"}
    browser2 = FailXY()
    result2, router2 = _run_agent(browser2, [
        {"action": "click_vision", "describe": "thing", "why": "x"},
        {"action": "stuck", "why": "stop"}])
    assert any("not clicked" in h for h in result2.history)


def test_agent_settle_error_click_not_escalated_or_repeated():
    class B(_AgentBrowser):
        def click_index(self, index, elements):
            self.actions.append(("click", index))
            return {"ok": True, "changed": False,
                    "settle_error": "TimeoutError: settle"}
    browser = B()
    result, _ = _run_agent(browser, [
        {"action": "click", "index": 0, "why": "send"},
        {"action": "click", "index": 0, "why": "send again"}])
    # Exactly one click, no vision escalation, repeat stops honestly.
    assert browser.actions == [("click", 0)]
    assert browser.clicks_xy == []
    assert "duplicate" in result.stuck_reason
    assert result.achieved is False


def test_agent_changed_unknown_click_not_escalated():
    class B(_AgentBrowser):
        def click_index(self, index, elements):
            self.actions.append(("click", index))
            return {"ok": True, "changed": False,
                    "changed_unknown": True}
    browser = B()
    result, _ = _run_agent(browser, [
        {"action": "click", "index": 0, "why": "x"},
        {"action": "done", "why": "observed"}])
    assert browser.clicks_xy == []
    assert result.achieved is True


def test_agent_fill_verify_unknown_not_retyped_or_submitted():
    class B(_AgentBrowser):
        def fill_index(self, index, value, elements):
            self.actions.append(("type", index, value))
            return {"ok": True, "verified": False, "landed": "",
                    "verify_error": "TimeoutError: readback"}
    browser = B(pages=[_els("search input", "Go")])
    result, router = _run_agent(browser, [
        {"action": "type", "index": 0, "text": "hello", "why": "x"},
        {"action": "type", "index": 0, "text": "hello", "why": "again"}])
    assert browser.actions == [("type", 0, "hello")]  # no retype, no Enter
    assert "unknown" in result.stuck_reason.lower()
    assert any("UNKNOWN" in p for p in router.prompts)


def test_agent_empty_read_with_last_error_never_done():
    browser = _AgentBrowser(
        text="", last_error="read_text failed: TimeoutError: boom")
    result, _ = _run_agent(browser, [{"action": "done", "why": "blind"}])
    assert result.achieved is False
    assert "unknown" in result.stuck_reason


def test_agent_screenshot_none_is_unknown_not_blank_page():
    class B(_AgentBrowser):
        def observe_interactive(self, limit=60):
            return {"ok": False, "elements": [],
                    "error": "RuntimeError: dom gone"}
        def screenshot_image(self):
            self.last_error = "screenshot failed: OSError: capture"
            return None
    result, _ = _run_agent(B(), [{"action": "done", "why": "blind"}])
    assert result.achieved is False
    assert "unknown" in result.stuck_reason
    # The screenshot failure is named in both the stuck
    # reason and the history, not either-or.
    assert "OSError" in result.stuck_reason
    assert any("OSError" in h for h in result.history)


def test_agent_navigate_failure_and_scroll_unknown_summaries():
    class B(_AgentBrowser):
        def navigate(self, url):
            return {"ok": False, "error": "ValueError: bad url"}
        def scroll(self, direction="down", amount=600):
            return {"ok": True, "scrolled": False,
                    "scrolled_unknown": True}
    result, router = _run_agent(B(), [
        {"action": "navigate", "url": "https://x.example/", "why": "go"},
        {"action": "scroll", "direction": "down", "why": "more"},
        {"action": "stuck", "why": "stop"}])
    joined = "\n".join(router.prompts)
    assert "navigate to https://x.example/ failed" in joined
    assert "effect unknown" in joined
    assert result.achieved is False


def test_agent_final_url_unknown_flagged():
    class B(_AgentBrowser):
        def current_url(self):
            # Known during loop via observe url; final read unknown.
            if getattr(self, "_done", False):
                self.last_error = "current_url unknown: RuntimeError"
                return ""
            return self._url
    browser = B()
    orig = browser.observe_interactive
    def obs(limit=60):
        out = orig(limit)
        browser._done = True
        return out
    browser.observe_interactive = obs
    result, _ = _run_agent(browser, [{"action": "done", "why": "seen"}])
    # after_url/final_url reads are unknown; done was on known obs,
    # but final_url must be flagged unknown, not "" as fact.
    assert result.final_url_unknown is True


# ---------------------------------------------------------------- executor
def _executor(browser):
    from friday.executor import GoalExecutor
    ex = GoalExecutor(browser_controller=browser)
    ex._dry_run = True
    return ex


def test_executor_read_unknown_vs_known_empty():
    from friday.executor import ExecutionContext
    from friday.tools.registry import ToolCapability
    unknown = _AgentBrowser(
        text="", last_error="read_text failed: TimeoutError: x")
    out = _executor(unknown)._dispatch_read(
        "x", ToolCapability.READ_DOM, ExecutionContext(goal="g"))
    assert "Read unknown" in out and "TimeoutError" in out
    empty = _AgentBrowser(text="")
    out2 = _executor(empty)._dispatch_read(
        "x", ToolCapability.READ_DOM, ExecutionContext(goal="g"))
    assert "known empty" in out2


def test_executor_navigate_block_state_unknown_not_clean():
    from friday.executor import ExecutionContext
    browser = _AgentBrowser(
        text="", last_error="read_text failed: OSError: read")
    ctx = ExecutionContext(goal="g")
    out = _executor(browser)._dispatch_navigate(
        "https://site.example/page", None, ctx)
    assert out.startswith("Navigated to")
    assert "block state unknown" in out
    assert ctx.blocked is False  # unknown is not blocked either


def test_executor_world_state_observe_failure_not_connected_empty():
    class B(_AgentBrowser):
        def observe_interactive(self, limit=60):
            return {"ok": False, "elements": [],
                    "error": "RuntimeError: dom unknown"}
    ws = _executor(B())._build_world_state()
    assert ws.browser_connected is False
    assert ws.browser_elements == []


def test_executor_direct_click_settle_and_type_unverified():
    class B(_AgentBrowser):
        def click(self, target):
            return {"ok": True, "settle_error": "TimeoutError: s"}
        def type_text(self, target):
            return {"ok": True, "verified": False}
    ex = _executor(B())
    from friday.executor import ExecutionContext
    from friday.actions import primitives as P
    saved = P._resolver
    P._resolver = None
    try:
        click_out = ex._execute_click("Send", ExecutionContext(goal="g"))
        type_out = ex._execute_type("hello", ExecutionContext(goal="g"))
    finally:
        P._resolver = saved
    assert "do not click again" in click_out
    assert "not verified" in type_out


# ---------------------------------------------------------------- adapters
class _Controller:
    def __init__(self, url="https://site.example/", last_error=None,
                 click_result=None, type_result=None):
        self._url = url
        self.last_error = last_error
        self._click_result = click_result or {"ok": True}
        self._type_result = type_result or {"ok": True, "verified": True}

    def current_url(self):
        return self._url

    def click(self, text):
        return self._click_result

    def type_text(self, text, selector=None):
        return self._type_result


def _resolved(text="Send", bbox=(10, 10, 20, 10)):
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    return ResolvedElement(
        text=text, source=PerceptionSource.BROWSER, priority=100,
        confidence=0.9, clickable=True, bbox=bbox, raw_element=None)


def test_adapter_url_unknown_does_not_fabricate_change():
    from friday.actions.adapters.browser import BrowserAdapter
    adapter = BrowserAdapter(_Controller(
        url="", last_error="current_url unknown: RuntimeError"))
    result = asyncio.run(adapter.click(_resolved()))
    assert result.is_success
    assert result.evidence.state_changed is False
    assert result.evidence.url_changed is False
    assert "before_url_unknown" in result.evidence.raw


def test_adapter_click_settle_error_success_do_not_retry():
    from friday.actions.adapters.browser import BrowserAdapter
    adapter = BrowserAdapter(_Controller(click_result={
        "ok": True, "settle_error": "TimeoutError: settle"}))
    result = asyncio.run(adapter.click(_resolved()))
    assert result.is_success
    assert result.metadata.get("do_not_retry") is True
    assert "do not retry" in result.message
    assert "retry" not in result.repair_hints


def test_adapter_type_unverified_named():
    from friday.actions.adapters.browser import BrowserAdapter
    adapter = BrowserAdapter(_Controller(type_result={
        "ok": True, "verified": False, "typed": "hi"}))
    result = asyncio.run(adapter.type_text("hi", _resolved()))
    assert result.is_success
    assert "not verified" in result.message
    assert result.metadata.get("do_not_retry") is True


def test_adapter_drag_without_bbox_refuses_fabricated_center():
    from friday.actions.adapters.browser import BrowserAdapter
    adapter = BrowserAdapter(_Controller())
    result = asyncio.run(adapter.drag(
        _resolved("a", bbox=None), _resolved("b", bbox=(0, 0, 10, 10))))
    assert not result.is_success
    assert "bbox unknown" in result.error
    assert result.metadata.get("do_not_retry") is True


def test_adapter_focused_sentinel_has_unknown_geometry():
    from friday.actions.adapters.browser import BrowserAdapter
    from friday.actions.target import Target
    from friday.perception.world_state import WorldStateBuilder
    builder = WorldStateBuilder()
    builder.set_browser_state(url="https://x.example/", title="",
                              elements=[], connected=True)
    adapter = BrowserAdapter(_Controller())
    element = adapter.resolve_element(
        Target(text="focused_input", selector="*:focus"), builder.build())
    assert element is not None and element.bbox is None


# ---------------------------------------------------------------- primitives
def test_primitives_cascade_stops_on_landed_unknown():
    from friday.actions import primitives as P
    from friday.actions.result import ActionResult
    from friday.actions.target import Target
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    from friday.perception.world_state import WorldStateBuilder

    calls = []

    class Adapter:
        def __init__(self, name, priority, result):
            self.name, self.priority, self._result = name, priority, result
        def can_handle(self, target, ws):
            return True
        def resolve_element(self, target, ws):
            return ResolvedElement(
                text="x", source=PerceptionSource.BROWSER,
                priority=self.priority, confidence=0.9, clickable=True)
        async def click(self, element):
            calls.append(self.name)
            return self._result

    landed = ActionResult.failed(
        action="click", error="outcome unknown: TimeoutError",
        metadata={"landed_unknown": True, "do_not_retry": True})
    ok = ActionResult.success(action="click", target="x")
    from friday.actions.adapters.resolver import AdapterResolver
    saved = P._resolver
    P._resolver = AdapterResolver(
        [Adapter("first", 100, landed), Adapter("second", 90, ok)])
    try:
        result = asyncio.run(P.click(
            Target(text="Send"), WorldStateBuilder().build()))
    finally:
        P._resolver = saved
    assert calls == ["first"]  # no duplicate click via second adapter
    assert not result.is_success


def test_primitives_navigate_desktop_step_failure_not_success():
    from friday.actions import primitives as P
    from friday.actions.result import ActionResult
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    from friday.perception.world_state import WorldStateBuilder

    class Adapter:
        name, priority = "desk", 60
        def can_handle(self, target, ws):
            return True
        def resolve_element(self, target, ws):
            return ResolvedElement(
                text="x", source=PerceptionSource.UIA, priority=60,
                confidence=0.9, clickable=True)
        async def press_key(self, key):
            return ActionResult.failed(
                action="press_key", error="RuntimeError: no focus")
        async def type_text(self, text, element):
            raise AssertionError("must not type after failed focus")

    from friday.actions.adapters.resolver import AdapterResolver
    saved = P._resolver
    P._resolver = AdapterResolver([Adapter()])
    try:
        result = asyncio.run(P.navigate(
            "https://x.example/", WorldStateBuilder().build()))
    finally:
        P._resolver = saved
    assert not result.is_success
    assert "focus address bar failed" in result.error
    assert result.evidence.state_changed is False


def test_primitives_scroll_no_fabricated_coordinates():
    from friday.actions import primitives as P
    from friday.actions.result import ActionResult
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    from friday.perception.world_state import WorldStateBuilder

    seen = {}

    class Adapter:
        name, priority = "fake", 60
        def can_handle(self, target, ws):
            seen["coordinates"] = target.coordinates
            return True
        def resolve_element(self, target, ws):
            return ResolvedElement(
                text="x", source=PerceptionSource.UIA, priority=60,
                confidence=0.9, clickable=True)
        async def scroll(self, direction, amount, element):
            return ActionResult.success(action="scroll", target="x")

    from friday.actions.adapters.resolver import AdapterResolver
    saved = P._resolver
    P._resolver = AdapterResolver([Adapter()])
    try:
        asyncio.run(P.scroll("down", 3, WorldStateBuilder().build()))
    finally:
        P._resolver = saved
    assert seen["coordinates"] is None  # not (960, 540)


# ---------------------------------------------------------------- core
def test_core_summary_unknown_not_connected_empty():
    from friday.core import FridayEngine
    engine = FridayEngine()

    class Perception:
        connected = True
        summary_known = False
        dropped_elements = 0
        last_error = "browser summary unreadable: RuntimeError: x"
        def get_current_url(self):
            return None
        def get_page_title(self):
            return None
        def get_visible_elements(self):
            return []
    engine._browser = Perception()
    state = engine.perceive()
    assert state.browser_connected is False
    summary = engine.perceive_as_dict()
    assert summary["browser_connected"] is False
    assert "RuntimeError" in summary["browser_unknown"]


def test_core_dropped_elements_partial_named():
    from friday.core import FridayEngine
    from friday.perception.types import BrowserElement
    engine = FridayEngine()

    class Perception:
        connected = True
        summary_known = True
        dropped_elements = 2
        last_error = "dom element dropped: ValueError: bad"
        def get_current_url(self):
            return "https://x.example/"
        def get_page_title(self):
            return "X"
        def get_visible_elements(self):
            return [BrowserElement(tag="a", text="kept", role="link", clickable=True)]
    engine._browser = Perception()
    state = engine.perceive()
    assert state.browser_connected is True
    assert len(state.browser_elements) == 1
    summary = engine.perceive_as_dict()
    assert summary["browser_dropped_elements"] == 2
    assert "partial" in summary["browser_unknown"]
