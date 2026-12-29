"""audit-fixes45 wiring holdouts: residual fail-closed defects in
friday/wiring.py confirmed against base 7df0951 with fakes only.
No PC/network/browser/voice contact."""
import asyncio
from types import SimpleNamespace as NS

import pytest

import friday.wiring as w
from friday.wiring import (
    CompositeSurface, LifecyclePoller, RouterServiceAdapter,
    RouterVisionProvider, attach_memory_models, local_chat_available,
    make_cloud_client, make_surface, upgrade_sensitivity)

SECRET = "password: hunter2secret"


# ------------------------------------------------ sensitivity scan
def test_sensitivity_truncation_never_public():
    msgs = [{"role": "user", "content": "hello"}] * 101
    msgs[100] = {"role": "user", "content": SECRET}
    assert upgrade_sensitivity("public", msgs) != "public"
    nested = {"role": "user", "content": {"a": {"a": {"a": {"a": {
        "a": {"a": {"a": {"a": {"a": SECRET}}}}}}}}}}
    assert upgrade_sensitivity("public", [nested]) != "public"
    parts = {"role": "user",
             "content": ["hello"] * 1001 + [SECRET]}
    assert upgrade_sensitivity("public", [parts]) != "public"


def test_sensitivity_scans_keys_and_corrupt_roles():
    assert upgrade_sensitivity("public", [{
        "role": "user", "content": {SECRET: "hi"}}]) == "secret"
    assert upgrade_sensitivity("public", [{
        "role": SECRET, "content": "hi"}]) == "secret"
    assert upgrade_sensitivity("public", [{
        "role": 123, "content": "hello"}]) == "personal"
    assert upgrade_sensitivity("public", [123]) == "personal"
    assert upgrade_sensitivity("public", [{
        "role": "user", "content": SECRET.encode()}]) == "secret"


# ------------------------------------------------ composite surface
def test_cancel_check_no_hands_or_noncallable_not_installed():
    with pytest.raises(RuntimeError):
        CompositeSurface(None, None).set_cancel_check(lambda: False)
    installed = []

    class Hand:
        def set_cancel_check(self, check):
            installed.append(check)

    with pytest.raises((RuntimeError, TypeError, ValueError)):
        CompositeSurface(Hand(), Hand()).set_cancel_check("false")
    assert installed == []
    # Clearing with no hands is still a clean no-op.
    CompositeSurface(None, None).set_cancel_check(None)


def test_failed_desktop_action_restores_active_hand():
    class Browser:
        def observe(self):
            return "browser-obs"

    class Desktop:
        def media_control(self, action, text=""):
            raise RuntimeError("boom")

        def observe(self):
            return "desktop-obs"

    surface = CompositeSurface(Browser(), Desktop())
    assert surface.observe() == "browser-obs"
    with pytest.raises(RuntimeError):
        surface.media_control("pause")
    assert surface.observe() == "browser-obs"


def test_click_ocr_without_desktop_keeps_browser_active():
    class Browser:
        def observe(self):
            return "browser-obs"

    surface = CompositeSurface(Browser(), None)
    with pytest.raises(RuntimeError):
        surface.click(NS(attrs={"source": "OCR"}))
    assert surface.observe() == "browser-obs"
    with pytest.raises(RuntimeError):
        surface.ground_vision("the button")
    assert surface.observe() == "browser-obs"


def test_open_explicit_failure_restores_active_and_arg_types():
    class Browser:
        def open(self, target):
            return {"ok": False, "error": "no"}

        def observe(self):
            return "browser-obs"

    class Desktop:
        def open(self, target, argument=""):
            return (target, argument)

        def observe(self):
            return "desktop-obs"

    surface = CompositeSurface(Browser(), Desktop())
    assert surface.observe() == "browser-obs"
    assert surface.open("https://example.com")["ok"] is False
    assert surface.observe() == "browser-obs"
    with pytest.raises((TypeError, ValueError)):
        surface.open("SomeApp", ["not-a-string"])


def test_volume_set_empty_or_bool_never_mutes_or_maxes():
    calls = []

    class Desktop:
        def set_volume(self, value):
            calls.append(value)
            return "ok"

    surface = CompositeSurface(None, Desktop())
    for bad in ("", None, True, "false", []):
        with pytest.raises((TypeError, ValueError)):
            surface.volume_control("set", bad)
    assert calls == []
    assert surface.volume_control("set", "40") == "ok"


def test_falsy_but_real_hand_is_attached():
    class Falsy:
        def __bool__(self):
            return False

        def observe(self):
            return "obs"

    surface = CompositeSurface(browser=Falsy(), desktop=None)
    assert surface.observe() == "obs"
    assert "browser=attached" in surface.status()


def test_observe_cancelled_string_false_falls_back():
    class CancelStr(Exception):
        cancelled = "false"

    class Browser:
        def observe(self):
            raise CancelStr()

    class Desktop:
        def observe(self):
            return "desktop-obs"

    surface = CompositeSurface(Browser(), Desktop())
    assert surface.observe() == "desktop-obs"


def test_apply_settings_nowhere_to_apply_is_named():
    applied = CompositeSurface(object(), object()).apply_settings({})
    assert applied.get("error")
    applied = CompositeSurface(None, None).apply_settings({})
    assert applied.get("error")


def test_desktop_dict_methods_noncallable_are_honest():
    desktop = NS(recover_dialogs="false", delete_jarvis_file=123,
                 desktop_awareness_startup=True)
    surface = CompositeSurface(None, desktop)
    assert surface.recover_dialogs()["ok"] is False
    assert surface.delete_jarvis_file("x.txt")["deleted"] is False
    assert surface.desktop_awareness_startup()["status"] != "ok"


def test_screenshot_explicit_failure_not_a_ref():
    class Browser:
        def screenshot(self):
            return {"ok": False, "error": "no"}

    with pytest.raises(RuntimeError):
        CompositeSurface(Browser(), None).screenshot()


# ------------------------------------------------ make_surface
def _patch_selection(monkeypatch, dedicated=False):
    import friday.actions.chrome_profiles as cp
    sel = NS(is_dedicated_fallback=dedicated, label="Profile 1",
             user_data_dir="/tmp/ud",
             to_dict=lambda: {"mode": "selected",
                              "label": "Profile 1"})
    monkeypatch.setattr(cp, "selection_from_settings", lambda s: sel)
    monkeypatch.setattr(
        cp, "devtools_active_port",
        lambda d: {"port": 45678,
                   "endpoint": "http://127.0.0.1:45678"})
    return sel


@pytest.mark.parametrize("endpoint", [
    "http://evil.example.com:45678",
    "https://127.0.0.1:45678",
    "http://user:pass@127.0.0.1:45678",
    "http://127.0.0.1:45678/path?x=1",
    "http://0.0.0.0:45678",
    "http://localhost:45678",
])
def test_explicit_cdp_endpoint_must_be_exact_loopback(
        monkeypatch, endpoint):
    _patch_selection(monkeypatch)
    got = []
    result = make_surface(
        {"browser.cdp_endpoint": endpoint}, platform="win32",
        browser_factory=lambda ep: got.append(ep) or object(),
        desktop_factory=lambda: object())
    assert got == []
    assert result.status["browser"] == "unavailable"
    assert "pass" not in str(result.status)


def test_dedicated_fallback_string_false_not_dedicated(monkeypatch):
    _patch_selection(monkeypatch, dedicated="false")
    got = []
    make_surface({}, platform="win32",
                 browser_factory=lambda ep: got.append(ep)
                 or object(),
                 desktop_factory=lambda: object())
    assert got == ["http://127.0.0.1:45678"]


def test_factory_explicit_failure_shapes_not_attached(monkeypatch):
    _patch_selection(monkeypatch)
    result = make_surface(
        {}, platform="win32",
        browser_factory=lambda ep: {"ok": False, "error": "no"},
        desktop_factory=lambda: "false")
    assert result.surface is None
    assert result.status["browser"] == "unavailable"
    assert result.status["desktop"] == "unavailable"


def test_make_surface_settings_strict_bool_and_types(monkeypatch):
    _patch_selection(monkeypatch)
    import friday.human.surfaces as hs
    captured = {}

    class FakeDesktop:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(hs, "DesktopSurface", FakeDesktop)
    monkeypatch.setattr(
        hs, "OcrFallback",
        lambda: captured.__setitem__("ocr", True) or object())
    monkeypatch.setattr(hs, "BrowserSurface", NS(
        connect_cdp=staticmethod(lambda ep, **kw: object())))
    result = make_surface(
        {"perception.ocr_fallback": 1,
         "desktop.awareness_enabled": 1.0,
         "perception.vision_closed_loop": "true",
         "perception.vision_max_calls": float("nan"),
         "apps.file_manager": {"x": 1},
         "browser.chrome_profile_directory": "../evil"},
        platform="win32")
    assert result.status["desktop"] == "attached"
    assert "ocr" not in captured
    assert captured["desktop_awareness_enabled"] is False
    assert captured["vision_enabled"] is False
    assert captured["vision_max_calls"] == 2
    assert captured["preferred_apps"]["file_manager"] == ""
    assert captured["chrome_profile_directory"] == ""


# ------------------------------------------------ router adapter
def _chat_row(**over):
    row = {"id": "nvidia", "needs_key": True,
           "chat_available": True,
           "key": {"saved": True, "state": "saved"},
           "models": [{"id": "m", "roles": ["executor"],
                       "seed": False}]}
    row.update(over)
    return row


def test_keyed_providers_dedupes_and_corrupt_view():
    row = _chat_row()
    adapter = RouterServiceAdapter(
        NS(providers_view=lambda: [row, row]))
    assert adapter.keyed_providers() == ["nvidia"]
    for view in (123, None, "nvidia", {"id": "nvidia"}):
        adapter = RouterServiceAdapter(
            NS(providers_view=lambda view=view: view))
        assert adapter.keyed_providers() == []
        assert adapter.last_provider_error
    local = {"id": "local-ollama", "needs_key": False,
             "local_present": True, "chat_available": True,
             "key": "local",
             "models": [{"id": "chat-7b", "roles": ["executor"],
                         "seed": False}]}
    adapter = RouterServiceAdapter(
        NS(providers_view=lambda: [local]))
    assert adapter.keyed_providers() == ["local-ollama"]


def test_complete_text_corrupt_shapes_refused_before_router():
    calls = []

    class Router:
        def execute(self, req, msgs):
            calls.append((req, msgs))
            return NS(ok=True, text="x")

    adapter = RouterServiceAdapter(NS(router=Router()))
    for kwargs in ({"provider": 123}, {"model": ["m"]},
                   {"provider": "  "}, {"messages": "hello"},
                   {"messages": {"role": "user"}},
                   {"prompt": 123}, {"image_url": "   "},
                   {"image_url": 123}):
        with pytest.raises((TypeError, ValueError)):
            adapter.complete_text(**{"prompt": "hi", **kwargs}
                                  if "prompt" not in kwargs
                                  and "messages" not in kwargs
                                  else kwargs)
    assert calls == []


def test_legacy_fallback_never_gets_secret_system_prompt():
    class Router:
        def execute(self, req, msgs):
            return NS(ok=False, text="", detail="refused",
                      provider="", model="")

    legacy_calls = []

    class Legacy:
        def get_available_providers(self):
            return ["legacy"]

        async def complete(self, prompt, **kwargs):
            legacy_calls.append((prompt, kwargs))
            return NS(text="answer", model_used="m",
                      provider="legacy")

    adapter = RouterServiceAdapter(NS(router=Router()),
                                   legacy=Legacy())
    with pytest.raises(RuntimeError):
        asyncio.run(adapter.complete(
            "hello", sensitivity="public", system_prompt=SECRET))
    assert legacy_calls == []


def test_legacy_empty_result_and_corrupt_providers_refused():
    class Router:
        def execute(self, req, msgs):
            return NS(ok=False, text="", detail="refused",
                      provider="", model="")

    class Legacy:
        def get_available_providers(self):
            return "legacy"  # string-iterable trap

        async def complete(self, prompt, **kwargs):
            return NS(text="", model_used="", provider="")

    adapter = RouterServiceAdapter(NS(router=Router()),
                                   legacy=Legacy())
    with pytest.raises(RuntimeError):
        asyncio.run(adapter.complete("hello",
                                     sensitivity="public"))


def test_result_error_beside_ok_and_blank_text_refused():
    class Router:
        def execute(self, req, msgs):
            return NS(ok=True, text="answer", error="failed",
                      provider="p", model="m", detail="")

    adapter = RouterServiceAdapter(NS(router=Router()))
    with pytest.raises(RuntimeError):
        asyncio.run(adapter.complete("hello"))
    assert adapter.llm_callable()("hello").startswith("[no model]")


def test_vision_max_dim_mutation_revalidated(tmp_path):
    provider = RouterVisionProvider(lambda: None)
    provider._max_dim = "false"
    img = tmp_path / "x.png"
    from PIL import Image
    Image.new("RGB", (64, 64), "red").save(img)
    # Corrupt dimension must not crash the resize arithmetic.
    url = provider._data_url(str(img))
    assert url.startswith("data:image/jpeg;base64,")


# ------------------------------------------------ local models
def test_local_chat_corrupt_status_unknown():
    assert local_chat_available(
        {"status": 123, "chat_available": True}) is False
    assert local_chat_available(
        {"status": True, "chat_available": True}) is False
    _detected, ready = w._detected_models(
        {"status": 123, "detected": {"local-ollama": ["x"]}})
    assert ready is False


def test_explicit_bool_corrupt_value_fails_closed():
    assert w._vision_evidence("plain-vision", {
        "vision": "false", "meta": {"vision": True}}) is False
    assert w._tools_evidence({
        "tools": 0, "capabilities": ["tools"]}) is False
    assert w._structured_evidence({
        "structured": "true",
        "capabilities": ["structured"]}) is False


def test_context_disagreement_is_conservative_min():
    assert w._context_from_row({
        "context_length": 32768,
        "meta": {"context_length": 4096}}) == 4096


def test_capability_string_split_and_truncation_honest():
    assert w._vision_evidence(
        "plain", {"capabilities": "vision,tools"}) is True
    assert w._tools_evidence(
        {"capabilities": "vision,tools"}) is True
    caps = ([f"junk{i}" for i in range(5000)] + ["embedding"])
    # Beyond the scan cap, absence is unknown: kind must not
    # claim chat from an exhaustive-list reading.
    assert w._model_kind("plain", {"capabilities": caps}) != "chat"
    show = w._parse_ollama_show({"capabilities":
                                 ["completion"]
                                 + [f"junk{i}" for i in range(2000)]
                                 + ["tools", "vision"]})
    assert show["tools"] is not False
    assert show["vision"] is not False


def test_register_explicit_failure_raises():
    service = NS(registry=NS(
        replace_models=lambda pid, specs: {"ok": False,
                                           "error": "no"}))
    with pytest.raises(RuntimeError):
        w._register_local_models(service, "local-ollama",
                                 ["chat-7b"])


def test_memory_model_maker_rejects_falsy_model(monkeypatch):
    import friday.memory_brain.embeddings as emb
    monkeypatch.setattr(emb, "HttpEmbedder",
                        lambda *a, **k: "false")
    service = NS(registry=NS(
        base_url=lambda pid: "http://127.0.0.1:11434/v1"))
    errors = {}
    made = w._make_memory_model(
        service, [("local-ollama", "bge-m3")], "embedder",
        errors, {})
    assert made is None
    assert errors


def test_attach_and_detach_noop_not_fabricated(monkeypatch):
    monkeypatch.setattr(
        w, "make_memory_embedder",
        lambda svc, lm, errors=None: NS(name="bge-m3@local"))

    class Brain:
        def __init__(self):
            self.embedder = NS(name="old@local")
            self.reranker = None

        def attach_embedder(self, value):
            pass  # silent no-op

        def attach_reranker(self, value):
            self.reranker = value

    brain = Brain()
    status = attach_memory_models(
        object(), brain,
        {"status": "ready",
         "detected": {"local-ollama": ["bge-m3"]}})
    assert status["embedder"] == "old@local"
    assert status.get("embedder_error")

    brain.embedder = NS(name="bge-m3@local")
    status = attach_memory_models(
        object(), brain, {"status": "ready", "detected": {}})
    assert status["embedder"] == "bge-m3@local"
    assert status["detached"] == []
    assert status.get("embedder_error")


# ------------------------------------------------ cloud client
def _cloud_panel(inject_result=True, **settings):
    base = {"cloud.queue_enabled": True,
            "cloud.queue_url": "https://queue.example.com",
            "cloud.device_id": "dev"}
    base.update(settings)

    class Broker:
        def handle_for(self, *args):
            return object()

        def inject(self, handle, toggle, sink):
            sink("queue-secret")
            return inject_result

    return NS(profile=NS(settings=base), broker=Broker(),
              cloud_queue=object())


def test_cloud_inject_string_false_not_a_secret():
    assert make_cloud_client(
        _cloud_panel(inject_result="false"),
        transport=lambda *a: (200, {})) is None
    assert make_cloud_client(
        _cloud_panel(), transport="not-callable") is None
    assert make_cloud_client(None) is None
    assert make_cloud_client(NS(profile=None)) is None
    assert make_cloud_client(
        _cloud_panel(**{"cloud.device_id": {"a": 1}}),
        transport=lambda *a: (200, {})) is None
    assert make_cloud_client(
        _cloud_panel(**{"cloud.queue_url":
                        "https://queue.example.com "}),
        transport=lambda *a: (200, {})) is not None


# ------------------------------------------------ lifecycle poller
def _poller(**kwargs):
    service = NS(
        providers_view=lambda: [{"id": "p",
                                 "key": {"saved": True}}],
        poll_catalogue=lambda pid: {"ok": True})
    return LifecyclePoller(service, **kwargs)


def test_lifecycle_interval_mutation_revalidated():
    poller = _poller()
    poller.last_poll["p"] = 1000.0
    poller.interval_s = -5
    assert poller.due_providers(now=1000.0) == []
    poller.interval_s = float("nan")
    assert poller.poll_once(now=1000.0)["status"] != "idle" or \
        poller.due_providers(now=1000.0 + 7 * 3600) == ["p"]


def test_lifecycle_corrupt_now_and_bookkeeping_not_idle():
    poller = _poller()
    assert poller.poll_once(now="false")["status"] == "error"
    poller = _poller()
    poller.results = "corrupt"
    result = poller.poll_once(now=10 ** 9)
    assert result["status"] == "error"
    assert result["polled"] == []


def test_lifecycle_due_dedupes_providers():
    service = NS(providers_view=lambda: [
        {"id": "p", "key": {"saved": True}}] * 2)
    assert LifecyclePoller(service).due_providers(
        now=10 ** 9) == ["p"]
