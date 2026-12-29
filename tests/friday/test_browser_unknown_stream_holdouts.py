"""Browser-unknown stream holdouts: crazy UI shapes, general rules.

Dialog variants (cookie/guest/promo/update/loading/leave-site),
exact identity vs similar labels, hidden/disabled controls,
native-dialog safety, dry-run respelling, observe coordinates.
No site-specific behaviour: every case is a generic UI shape.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from friday.human.dialogs import (
    DialogSnapshot, classify_dialog, dialog_from_ocr_elements,
    norm_button)


def snap(body, buttons, goal="", **kw):
    return classify_dialog(
        DialogSnapshot(title=body, texts=[body], buttons=buttons),
        goal=goal, **kw)


# --- dialogs -------------------------------------------------------

@pytest.mark.parametrize("reject", [
    "Reject non-essential", "Decline all", "Only essential cookies",
    "Reject", "Decline", "Refuse all", "Necessary cookies only",
])
def test_cookie_reject_variants(reject):
    d = snap("We use cookies for tracking and consent",
             ["Accept all", reject, "Manage preferences"])
    assert d.action == "click" and d.is_safe_click
    assert d.button == norm_button(reject)


@pytest.mark.parametrize("guest", [
    "Continue without signing in", "Continue as guest",
    "Browse as guest", "Skip sign-in",
])
def test_signin_guest_continue(guest):
    d = snap("Sign in to continue", ["Sign in", guest],
             goal="read the article")
    assert d.action == "click" and d.is_safe_click
    assert d.button == norm_button(guest)


def test_signin_guest_not_used_for_account_goal():
    d = snap("Sign in to continue",
             ["Sign in", "Continue as guest"],
             goal="sign in to my account and check inbox")
    assert d.action == "human"


@pytest.mark.parametrize("dismiss", [
    "Not interested", "I'll pass", "Remind me tomorrow",
])
def test_promo_dismiss_variants(dismiss):
    d = snap("Get Premium, limited time special offer",
             ["Get Premium", dismiss])
    assert d.action == "click" and d.is_safe_click
    assert d.button == norm_button(dismiss)


def test_promo_x_is_safe_click():
    d = snap("Get Premium, limited time special offer",
             ["Get Premium", "✕"])
    assert d.action == "click" and d.button == "x"
    assert d.is_safe_click


@pytest.mark.parametrize("defer", [
    "Restart later", "Try tonight", "Update later",
    "Remind me tomorrow",
])
def test_update_defer_variants(defer):
    d = snap("A new version is available. Update now?",
             ["Restart now", defer])
    assert d.action == "click" and d.is_safe_click
    assert d.button == norm_button(defer)


def test_error_try_again_retries_when_allowed():
    d = snap("Something went wrong. Error loading page.",
             ["Try again", "Close"], allow_retry=True)
    assert d.action == "click" and d.button == "try again"
    assert d.is_safe_click


@pytest.mark.parametrize("body", [
    "Loading, please wait...",
    "Uploading your file, 45% complete. Please wait",
    "Saving your changes...",
    "Processing your request, do not close this tab",
])
def test_loading_dialog_waits_never_cancels(body):
    d = snap(body, ["Cancel"])
    assert d.action == "ignore"
    assert d.button == ""


def test_leave_site_stays_by_default():
    d = snap("Leave site? Changes you made may not be saved.",
             ["Leave", "Stay"], goal="read the page")
    assert d.action == "click" and d.button == "stay"
    assert d.is_safe_click


def test_leave_site_leaves_only_on_explicit_discard_goal():
    d = snap("Leave site? Changes you made may not be saved.",
             ["Leave", "Stay"],
             goal="close tab without saving")
    assert d.action == "click" and d.button == "leave"
    assert d.is_safe_click


def _ocr(label, bounds=(10, 10, 100, 30), **kw):
    return SimpleNamespace(label=label, bounds=bounds,
                           role="text", label_truncated=False, **kw)


def test_ocr_hidden_reject_not_clickable():
    els = [_ocr("We use cookies and tracking for consent"),
           _ocr("Accept all", (10, 50, 100, 30)),
           _ocr("Reject all", (120, 50, 100, 30), visible=False)]
    shot = dialog_from_ocr_elements(els)
    assert shot is not None
    assert "Reject all" not in shot.buttons
    d = classify_dialog(shot)
    assert d.action == "human"  # no visible reject: never accept


def test_ocr_offscreen_reject_not_clickable():
    els = [_ocr("We use cookies and tracking for consent"),
           _ocr("Accept all", (10, 50, 100, 30)),
           _ocr("Reject all", (-500, -500, 10, 10))]
    shot = dialog_from_ocr_elements(els)
    assert shot is not None
    assert "Reject all" not in shot.buttons


def test_ocr_disabled_button_not_clickable():
    els = [_ocr("Sign in to continue"),
           _ocr("Cancel", (10, 50, 100, 30), enabled=False),
           _ocr("Close", (120, 50, 100, 30))]
    shot = dialog_from_ocr_elements(els)
    assert shot is not None
    assert "Cancel" not in shot.buttons


# --- exact identity / hidden-disabled resolution -------------------

def _world(elements):
    from friday.perception.world_state import WorldStateBuilder
    b = WorldStateBuilder()
    b.set_browser_state(url="https://example.com", title="Example",
                        elements=elements, connected=True)
    return b.build()


def _el(text, **kw):
    from friday.perception.types import BoundingBox, BrowserElement
    return BrowserElement(
        tag="button", text=text, role="button", clickable=True,
        bbox=BoundingBox(10, 20, 30, 40), **kw)


def test_browser_adapter_exact_label_beats_similar():
    from friday.actions.adapters.browser import BrowserAdapter
    from friday.actions.target import Target
    world = _world([_el("Playlists"), _el("Play")])
    got = BrowserAdapter(SimpleNamespace()).resolve_element(
        Target(text="Play"), world)
    assert got is not None and got.text == "Play"


def test_browser_adapter_hidden_and_disabled_not_resolved():
    from friday.actions.adapters.browser import BrowserAdapter
    from friday.actions.target import Target
    hidden = _el("Play", visible=False)
    disabled = _el("Play", attributes={"disabled": True})
    world = _world([hidden, disabled])
    got = BrowserAdapter(SimpleNamespace()).resolve_element(
        Target(text="Play"), world)
    assert got is None


def test_signin_button_exact_beats_substring():
    from friday.human.perception import Element, Observation
    from friday.signin.core import _button
    obs = Observation(surface="browser", url="https://example.com",
                      title="Sign in", text="Sign in", elements=[
                          Element(ref="1", role="button",
                                  name="Log in with Google"),
                          Element(ref="2", role="button",
                                  name="Sign in")])
    got = _button(obs, ("log in", "sign in"))
    assert got is not None and got.label == "Sign in"


# --- browser controller --------------------------------------------

def _controller(page=None):
    from friday.actions.browser_controller import BrowserController
    c = BrowserController()
    c._page = page
    def _submit(coro):
        result = asyncio.run(coro)
        c._record_result(result, None)
        return result
    c._submit = _submit
    return c


@pytest.mark.parametrize("value", [
    "ＴＲＵＥ", "true\u200b", "\ufeff1", "01", "enabled",
])
def test_dry_run_respelled_never_launches(monkeypatch, value):
    monkeypatch.setenv("FRIDAY_DRY_RUN", value)
    c = _controller()
    assert c.start() is False
    assert "dry-run" in (c.last_error or "")


class _Dialog:
    def __init__(self, dtype):
        self.type = dtype
        self.message = "Delete everything?"
        self.acted = ""

    async def accept(self):
        self.acted = "accept"

    async def dismiss(self):
        self.acted = "dismiss"


@pytest.mark.parametrize("dtype,want", [
    ("alert", "accept"), ("confirm", "dismiss"),
    ("prompt", "dismiss"), ("beforeunload", "dismiss"),
])
def test_native_dialog_safe_default(dtype, want):
    c = _controller()

    class Page:
        def on(self, name, fn):
            self.fn = fn
    page = Page()
    c._attach_dialog_handler(page)
    dialog = _Dialog(dtype)
    asyncio.run(page.fn(dialog))
    assert dialog.acted == want
    assert c._last_dialog["handled"] is True


class _Loc:
    def __init__(self, count, log, tag):
        self._count, self._log, self._tag = count, log, tag

    async def count(self):
        return self._count

    @property
    def first(self):
        return self

    async def click(self, timeout=None):
        self._log.append(self._tag)


def test_controller_click_exact_label_beats_similar():
    log = []

    class Page:
        url = "https://example.com"

        def get_by_text(self, text, exact=False):
            # Substring sees Playlists+Play; exact sees only Play.
            return _Loc(1 if exact else 2, log,
                        "exact" if exact else "substring")
    c = _controller(Page())
    result = c.click("Play")
    assert result["ok"] is True
    assert log == ["exact"]


def test_observe_script_viewport_coords_and_partial_frames():
    captured = {}

    class Page:
        url = "https://example.com"

        async def wait_for_load_state(self, *a, **k):
            pass

        async def title(self):
            return "Example"

        async def evaluate(self, script):
            captured["script"] = script
            return {"elements": [{
                "index": 0, "role": "button", "tag": "button",
                "text": "Play", "editable": False, "selector": "",
                "type": "", "name": "", "truncated_label": False,
                "disabled": False, "visible": True,
                "in_view": True, "x": 50, "y": 60}],
                "partial_reasons": ["cross-origin iframe skipped"]}
    c = _controller(Page())
    result = c.observe_interactive()
    # One coordinate space (viewport) for both axes.
    assert "scrollY" not in captured["script"]
    assert "scrollX" not in captured["script"]
    # Skipped frames are partial evidence, never clean-complete.
    assert result["partial"] is True
    assert result["partial_reasons"] == [
        "cross-origin iframe skipped"]
    assert result["perception_error"] == \
        "partial: cross-origin iframe skipped"
    assert c.last_error == (
        "partial: settle_error: AttributeError: 'Page' "
        "object has no attribute 'wait_for_timeout'; "
        "perception_error: partial: cross-origin iframe "
        "skipped; partial: some reads unknown; settled: "
        "not measured (post-action state unknown)")


# --- environment / matrix spec -------------------------------------

def test_environment_recognises_rustyfiles_and_brave():
    from friday.perception.environment import EnvironmentObserver
    obs = EnvironmentObserver()
    assert obs._is_user_app("rustyfiles.exe")
    assert obs._is_user_app("brave.exe")


def test_matrix_file_rows_name_profile_file_manager():
    from friday.windows.matrix import BY_TASK
    for task in ("open_app_file_folder", "file_ops", "find_files"):
        route = (BY_TASK[task].official_route + " "
                 + BY_TASK[task].gui_route)
        assert "Explorer" not in route
        assert "profile" in route.lower()
    assert "IFileOperation" not in BY_TASK["file_ops"].official_route
    shot = BY_TASK["screenshot_read"].official_route
    assert shot == ("BitBlt/PrintWindow capture -> "
                    "OCR/vision; UIA/DOM tree first")
