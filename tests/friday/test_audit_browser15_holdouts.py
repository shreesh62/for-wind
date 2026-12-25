"""Audit browser15 holdouts: DOM-stability settles.

Fake pages with scripted signatures and a fake clock/sleeper
prove: stability returns before the old fixed-wait deadline,
never-stable pages get a typed settle_timed_out at (never
past) the deadline with no success claim, evaluate failures
mid-navigation are not-stable and can recover, URL changes
count as changes, and landed actions are never re-clicked
on a settle timeout.  No real browser/network is touched.
"""
from __future__ import annotations

import asyncio
import math
import threading

import pytest

from friday.actions.adapters.browser import BrowserAdapter
from friday.actions.browser_controller import BrowserController
from friday.dom_settle import settle_page
from friday.perception.priority import ResolvedElement
from friday.perception.types import PerceptionSource


class EmptyError(RuntimeError):
    def __str__(self):
        return ""


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class ScriptedPage:
    """Evaluate returns scripted signatures (last repeats)."""

    def __init__(self, signatures, urls=None):
        self._signatures = list(signatures)
        self._urls = list(urls) if urls else ["https://x.test/"]
        self.calls = 0
        self.wait_calls = []

    @property
    def url(self):
        idx = min(self.calls, len(self._urls) - 1)
        return self._urls[idx]

    async def evaluate(self, script, *a):
        idx = min(self.calls, len(self._signatures) - 1)
        self.calls += 1
        value = self._signatures[idx]
        if isinstance(value, BaseException):
            raise value
        return value

    async def wait_for_timeout(self, ms):
        self.wait_calls.append(ms)


def run_settle(page, timeout=0.8, **kw):
    clock = FakeClock()
    outcome = asyncio.run(settle_page(
        page, timeout, clock=clock, sleep=clock.sleep, **kw))
    return outcome, clock


SIG_A = ["https://x.test/", "complete", "T", 100, 10, 0, 0]
SIG_B = ["https://x.test/", "complete", "T", 250, 14, 0, 0]


# ------------------------------------------------------------- helper

def test_stable_dom_returns_before_deadline():
    outcome, clock = run_settle(ScriptedPage([SIG_A]))
    assert outcome.settled is True and outcome.timed_out is False
    assert outcome.error is None
    assert outcome.attempts == 3
    assert clock.now < 0.8  # old fixed wait was the deadline
    assert outcome.fields() == {"settled": True,
                                "settle_timed_out": False}


def test_changing_then_stable_returns_early():
    page = ScriptedPage([SIG_A, SIG_B, SIG_B, SIG_B])
    outcome, clock = run_settle(page)
    assert outcome.settled is True
    assert outcome.attempts == 4
    assert clock.now < 0.8


def test_never_stable_typed_timeout_at_deadline_no_success():
    sigs = [[*SIG_A[:3], 100 + i, 10 + i, 0, 0]
            for i in range(50)]
    outcome, clock = run_settle(ScriptedPage(sigs))
    assert outcome.settled is False
    assert outcome.timed_out is True
    assert "settle_timed_out" in outcome.error
    fields = outcome.fields()
    assert fields["settled"] is False
    assert fields["settle_timed_out"] is True
    assert fields["settle_error"] == outcome.error
    assert "ok" not in fields  # no fabricated success claim
    # Worst case is the old fixed wait, never past it.
    assert sum(clock.slept) <= 0.8 + 1e-9
    assert clock.now <= 0.8 + 1e-9


@pytest.mark.parametrize("timeout", [0.2, 0.3, 0.5, 0.7, 1.5])
def test_worst_case_never_exceeds_old_wait(timeout):
    sigs = [[*SIG_A[:3], i, i, 0, 0] for i in range(200)]
    outcome, clock = run_settle(ScriptedPage(sigs), timeout)
    assert outcome.timed_out is True
    assert sum(clock.slept) <= timeout + 1e-9


def test_evaluate_raises_mid_navigation_then_stabilises():
    page = ScriptedPage([EmptyError(), EmptyError(),
                         SIG_A, SIG_A, SIG_A])
    outcome, _ = run_settle(page)
    assert outcome.settled is True
    assert outcome.error is None  # recovered, not partial
    assert outcome.samples == 3


def test_evaluate_always_raises_is_unknown_not_stable():
    outcome, _ = run_settle(ScriptedPage([EmptyError()]))
    assert outcome.settled is False and outcome.timed_out is True
    assert outcome.samples == 0
    assert "EmptyError (empty message)" in outcome.error


def test_none_signature_is_unknown_not_stable():
    outcome, _ = run_settle(ScriptedPage([None]))
    assert outcome.settled is False and outcome.samples == 0
    assert "NoneType" in outcome.error


def test_url_change_counts_as_change():
    # Same DOM, URL flips once: stability needs 3 samples
    # on the new URL, so more than the minimum attempts.
    page = ScriptedPage(
        [SIG_A], urls=["https://x.test/a", "https://x.test/b"])
    outcome, _ = run_settle(page)
    assert outcome.settled is True
    assert outcome.attempts == 4


def test_url_flipping_never_settles():
    urls = [f"https://x.test/{i}" for i in range(50)]
    outcome, _ = run_settle(ScriptedPage([SIG_A], urls=urls))
    assert outcome.settled is False and outcome.timed_out is True


def test_sleeper_failure_keeps_typed_settle_error():
    page = ScriptedPage([SIG_A])

    async def boom(ms):
        raise EmptyError()
    page.wait_for_timeout = boom
    outcome = asyncio.run(settle_page(page, 0.8))
    assert outcome.settled is False
    assert outcome.timed_out is False
    assert outcome.error == "EmptyError (empty message)"


def test_non_finite_timeout_clamped():
    outcome, clock = run_settle(ScriptedPage([SIG_A]), math.inf)
    assert outcome.settled is True and outcome.clamped is True
    assert clock.now < 1.0  # did not wait out the clamp
    outcome2, _ = run_settle(ScriptedPage([SIG_A]), math.nan)
    assert outcome2.settled is False
    assert outcome2.timed_out is True
    assert outcome2.clamped is True
    assert outcome2.attempts == 1


# ---------------------------------------------------------- controller

class FakeLocator:
    def __init__(self, page):
        self._page = page
        self.first = self

    async def count(self):
        return self._page.count_value

    async def click(self, **k):
        self._page.clicks += 1

    async def scroll_into_view_if_needed(self, **k):
        pass


class FakeMouse:
    def __init__(self, page):
        self._page = page

    async def click(self, x, y):
        self._page.mouse_clicks.append((x, y))


class FakeKeyboard:
    def __init__(self, page):
        self._page = page

    async def press(self, key):
        self._page.keys.append(key)

    async def type(self, text, **k):
        self._page.typed.append(text)


class ControllerPage:
    """Signature evaluate is scripted; other scripts dispatch."""

    def __init__(self, changing=False, count_value=1,
                 hydration=None):
        self._url = "https://x.test/"
        self.changing = changing
        self.count_value = count_value
        self.hydration = list(hydration) if hydration else None
        self.sig_calls = 0
        self.clicks = 0
        self.mouse_clicks = []
        self.keys = []
        self.typed = []
        self.mouse = FakeMouse(self)
        self.keyboard = FakeKeyboard(self)

    @property
    def url(self):
        return self._url

    async def evaluate(self, script, *a):
        if "textContent.length" in script:
            self.sig_calls += 1
            n = self.sig_calls if self.changing else 7
            return [self._url, "complete", "T", n, n, 0, 0]
        if "querySelectorAll('a,button" in script:
            if self.hydration:
                return self.hydration.pop(0) \
                    if len(self.hydration) > 1 \
                    else self.hydration[0]
            return 5
        if "scrollX" in script:
            return [0, 0]
        if "activeElement" in script:
            return ["INPUT", "f", "text"]
        if script == "window.scrollY":
            return 0
        if "walk" in script or "querySelectorAll(sel)" in script:
            return []
        if "innerText" in script:
            return "search results text"
        return 0

    async def eval_on_selector_all(self, selector, script):
        return [{"text": "result link",
                 "href": "https://x.test/r"}]

    async def title(self):
        return "T"

    async def goto(self, url, **k):
        self._url = url

    async def wait_for_timeout(self, ms):
        pass  # fake sleeper: polling attempt cap bounds it

    async def wait_for_load_state(self, state, **k):
        pass

    def get_by_text(self, text, **k):
        return FakeLocator(self)

    def get_by_role(self, role, **k):
        return FakeLocator(self)

    def locator(self, selector):
        return FakeLocator(self)


def make_controller(page):
    c = BrowserController()
    c._thread = threading.Thread(target=c._run_loop, daemon=True)
    c._thread.start()
    for _ in range(100):
        if c._loop is not None:
            break
        threading.Event().wait(0.01)
    c._started = True
    c._page = page
    return c


@pytest.fixture
def controller():
    made = []

    def factory(page):
        c = make_controller(page)
        made.append(c)
        return c

    yield factory
    for c in made:
        c.stop()


def test_click_stable_settles_clean(controller):
    page = ControllerPage()
    c = controller(page)
    res = c.click("Go")
    assert res["ok"] is True and res["settled"] is True
    assert res["settle_timed_out"] is False
    assert "settle_error" not in res
    assert page.clicks == 1 and c.last_error is None


def test_click_never_stable_landed_once_typed_timeout(controller):
    page = ControllerPage(changing=True)
    c = controller(page)
    res = c.click("Go")
    # Landed, not verified: ok stays True (re-click would
    # duplicate) but the timeout is typed and recorded.
    assert res["ok"] is True and page.clicks == 1
    assert res["settled"] is False
    assert res["settle_timed_out"] is True
    assert "settle_timed_out" in res["settle_error"]
    assert c.last_error and "settle" in c.last_error


def test_observe_and_press_settle_timeout_partial(controller):
    page = ControllerPage(changing=True)
    c = controller(page)
    obs = c.observe_interactive()
    assert obs["ok"] is True and obs["settled"] is False
    assert obs["settle_timed_out"] is True
    assert obs["partial"] is True
    res = c.press("Enter")
    assert res["ok"] is True and res["settled"] is False
    assert res["settle_timed_out"] is True


def test_search_settle_timeout_is_partial_not_no_results(controller):
    page = ControllerPage(changing=True)
    res = controller(page).search_web("q")
    assert res["ok"] is True and res["partial"] is True
    assert res["settle_timed_out"] is True
    assert res["text"] and res["links"]


def test_navigate_hydration_early_and_sparse_timeout(
        controller, monkeypatch):
    monkeypatch.setattr(
        "friday.safety.web_fetch.resolved_private_refusal",
        lambda url, resolver=None: None)
    page = ControllerPage(hydration=[0, 0, 5])
    res = controller(page).navigate("https://x.test/a")
    assert res["ok"] is True
    assert res["hydration_timed_out"] is False
    assert "hydration_error" not in res
    sparse = ControllerPage(hydration=[1])
    res2 = controller(sparse).navigate("https://x.test/b")
    assert res2["ok"] is True
    assert res2["hydration_timed_out"] is True
    # Sparse is legit, not an error/partial.
    assert "hydration_error" not in res2
    assert not res2.get("partial")


def test_coords_pacing_unreadable_fails_closed_no_click(controller):
    page = ControllerPage(count_value=0)

    async def evaluate(script, *a):
        if "scrollX" in script:
            raise EmptyError()
        return 0
    page.evaluate = evaluate
    # Coords-only element (canvas/icon: no text/selector
    # identity to re-locate) is the legitimate coords
    # fallback; pacing unreadable must fail closed.
    els = [{"index": 0, "text": "", "tag": "canvas",
            "selector": "", "x": 5, "y": 400}]
    res = controller(page).click_index(0, els)
    assert res["ok"] is False
    assert "EmptyError" in res["error"]
    assert page.mouse_clicks == []


def test_named_element_gone_live_is_stale_no_coords_click(
        controller):
    # A named element that cleanly has zero live matches is
    # a stale identity: frozen coordinates could now hit a
    # different element, so no coords fallback click.
    page = ControllerPage(count_value=0)
    els = [{"index": 0, "text": "Go", "tag": "button",
            "selector": "", "x": 5, "y": 400}]
    res = controller(page).click_index(0, els)
    assert res["ok"] is False and res.get("stale") is True
    assert page.mouse_clicks == [] and page.clicks == 0


def test_fill_focus_pacing_unreadable_no_typing(controller):
    page = ControllerPage(count_value=0)
    base_evaluate = page.evaluate

    async def evaluate(script, *a):
        if "activeElement" in script:
            raise EmptyError()
        return await base_evaluate(script, *a)
    page.evaluate = evaluate
    els = [{"index": 0, "text": "", "tag": "input",
            "selector": "", "x": 5, "y": 400}]
    res = controller(page).fill_index(0, "hello", els)
    assert res["ok"] is False
    assert page.typed == [] and page.keys == []


# ------------------------------------------------------------- adapter

class AdapterPage:
    def __init__(self, changing=False):
        self.changing = changing
        self.sig_calls = 0
        self.dblclicks = 0

    @property
    def url(self):
        return "https://x.test/"

    def get_by_text(self, text, **k):
        page = self

        class Loc:
            first = None

            async def dblclick(self, **kw):
                page.dblclicks += 1
        loc = Loc()
        loc.first = loc
        return loc

    async def evaluate(self, script, *a):
        self.sig_calls += 1
        n = self.sig_calls if self.changing else 7
        return [self.url, "complete", "T", n, n, 0, 0]

    async def wait_for_timeout(self, ms):
        pass


class AdapterController:
    def __init__(self, page):
        self._page = page
        self.last_error = None
        self._error = None

    def current_url(self):
        return self._page.url

    def _submit(self, coro):
        box = {}

        def run():
            try:
                box["value"] = asyncio.run(coro)
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc
        t = threading.Thread(target=run)
        t.start()
        t.join()
        if "error" in box:
            raise box["error"]
        return box.get("value")


def _element():
    return ResolvedElement(
        text="Go", source=PerceptionSource.BROWSER, priority=100,
        confidence=0.9, clickable=True, bbox=(0, 0, 10, 10),
        raw_element=None)


def test_adapter_double_click_timeout_do_not_retry():
    page = AdapterPage(changing=True)
    adapter = BrowserAdapter(AdapterController(page))
    res = asyncio.run(adapter.double_click(_element()))
    assert res.is_success and page.dblclicks == 1
    assert res.metadata.get("do_not_retry") is True
    notes = " ".join(res.metadata.get("unknown_notes") or [])
    assert "settle" in notes


def test_adapter_double_click_stable_clean():
    page = AdapterPage()
    adapter = BrowserAdapter(AdapterController(page))
    res = asyncio.run(adapter.double_click(_element()))
    assert res.is_success and page.dblclicks == 1
    assert not res.metadata.get("unknown_notes")
