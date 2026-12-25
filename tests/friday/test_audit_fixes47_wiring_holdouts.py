"""audit-fixes47 wiring holdouts: verified-clear adoption plus
residual fail-closed defects in friday/wiring.py, fakes only.
No PC/network/browser/voice contact."""
import asyncio
import math
from types import SimpleNamespace as NS

import pytest

import friday.wiring as w
from friday.wiring import (
    CompositeSurface, LifecyclePoller, RouterServiceAdapter,
    RouterVisionProvider, attach_memory_models,
    detect_local_models, local_chat_available, make_cloud_client,
    make_surface)

SECRET = "sk-" + "A" * 40


class FakeRegistry:
    """replace_models with the fixes46 contract: an empty
    catalogue clears only on verified_complete is True."""

    def __init__(self, models=None, replace_result="contract"):
        self.models = models or {
            "local-llamacpp": ["seed-chat"],
            "local-ollama": ["seed-chat"]}
        self.calls = []
        self.replace_result = replace_result

    def base_url(self, provider_id):
        port = 8080 if provider_id == "local-llamacpp" else 11434
        return f"http://127.0.0.1:{port}/v1"

    def replace_models(self, provider_id, specs, **kwargs):
        self.calls.append((provider_id,
                           [s.id for s in specs], dict(kwargs)))
        if self.replace_result != "contract":
            return self.replace_result
        if not specs and kwargs.get("verified_complete") is not True:
            return False
        self.models[provider_id] = [s.id for s in specs]
        return True

    def get(self, provider_id):
        return NS(models=tuple(
            NS(id=mid) for mid in self.models[provider_id]))


def _service(registry=None, present_result=True):
    present = {}
    vault = NS(
        set_local_present=lambda pid, value: (
            present.__setitem__(pid, value), present_result)[1],
        present=present)
    return NS(registry=registry or FakeRegistry(), vault=vault)


# ------------------------------------------------ verified clear
def test_detect_failure_deliberate_clear_lands():
    service = _service()
    result = detect_local_models(
        service, opener=lambda url, timeout: (500, ""))
    # Deliberate withdrawal after a failed probe: the stale
    # seed registration must actually clear, with the flag.
    assert service.registry.models == {
        "local-llamacpp": [], "local-ollama": []}
    assert all(call[2].get("verified_complete") is True
               for call in service.registry.calls)
    assert not any("clear_models" in key
                   for key in result["errors"])
    assert result["available"] is False


def test_detect_rerank_only_registers_and_clears_seed():
    service = _service()

    def opener(url, timeout):
        if ":8080" in url:
            return 200, '{"data": [{"id": "qwen3-reranker"}]}'
        return 500, ""

    result = detect_local_models(service, opener=opener)
    assert result["detected"].get("local-llamacpp") == [
        "qwen3-reranker"]
    assert result["reranker_available"] is True
    assert result["chat_available"] is False
    assert service.registry.models["local-llamacpp"] == []
    assert service.vault.present["local-llamacpp"] is False


def test_clear_refusal_surfaced_not_fabricated():
    service = _service(FakeRegistry(replace_result=False))
    result = detect_local_models(
        service, opener=lambda url, timeout: (500, ""))
    assert any("clear_models" in key for key in result["errors"])


def test_clear_landed_mismatch_surfaced():
    registry = FakeRegistry()
    # Claims success, never applies: landed state disagrees.
    registry.replace_models = lambda pid, specs, **kw: True
    service = _service(registry)
    result = detect_local_models(
        service, opener=lambda url, timeout: (500, ""))
    assert any("clear_models" in key for key in result["errors"])


def test_set_present_refusal_surfaced():
    service = _service(present_result=False)
    result = detect_local_models(
        service,
        opener=lambda url, timeout: (
            200, '{"data": [{"id": "chat-7b"}]}'))
    # Explicit refusal is named, not silently swallowed
    # (registered-chat availability semantics are pinned).
    assert any("set_local_present" in key
               for key in result["errors"])


def test_register_corrupt_empty_never_verified_clear():
    for model_ids in (None, ["", 123, None]):
        registry = FakeRegistry(replace_result=True)
        service = _service(registry)
        with pytest.raises((RuntimeError, ValueError)):
            w._register_local_models(
                service, "local-ollama", model_ids)
        assert not any(
            call[2].get("verified_complete") is True
            for call in registry.calls)
    # An explicit empty list is the deliberate clear: it
    # lands with the verified-complete flag.
    service = _service()
    assert w._register_local_models(
        service, "local-ollama", []) == []
    assert service.registry.models["local-ollama"] == []
    assert service.registry.calls[-1][2].get(
        "verified_complete") is True


def test_register_explicit_failure_forms_raise():
    for bad in ({"ok": True, "error": "no"}, {"ok": "false"},
                "false", 0, {"success": False},
                {"status": "failed"}, {"complete": False}):
        service = _service(FakeRegistry(replace_result=bad))
        with pytest.raises(RuntimeError):
            w._register_local_models(
                service, "local-ollama", ["chat-7b"])


def test_register_landed_mismatch_refused():
    registry = FakeRegistry()
    registry.replace_models = lambda pid, specs, **kw: True
    service = _service(registry)
    with pytest.raises(RuntimeError):
        w._register_local_models(
            service, "local-ollama", ["chat-7b"])


def test_benign_register_legacy_void_no_get():
    # Benign guard: legacy void replace + no readable get()
    # still registers (explicit failure is the refusal lane).
    service = NS(registry=NS(
        replace_models=lambda pid, specs, **kw: None))
    specs = w._register_local_models(
        service, "local-ollama", ["chat-7b"])
    assert [s.id for s in specs] == ["chat-7b"]


# ------------------------------------------------ explicit failure
def test_explicit_failure_beside_ok_and_corrupt_verdicts():
    for bad in ({"ok": True, "error": "boom"}, {"ok": "false"},
                {"ok": 0}, {"ok": 1}, {"success": False},
                {"done": "false"}, {"complete": False},
                {"verified": False}, {"approved": False},
                {"connected": False}, {"status": "failed"},
                {"status": 500}, {"error_kind": "auth"},
                "false", "failed", 0, float("nan"),
                NS(ok=True, error="boom"),
                NS(ok="false")):
        assert w._explicit_failure(bad) is True, bad
    # Benign guards: void, clean ok, prose evidence, and
    # dicts with no verdict field are not failures.
    for good in (None, True, {"ok": True, "error": ""},
                 {"ok": True, "status": "done"},
                 {"recovered": []}, "paused", "volume set to 40"):
        assert w._explicit_failure(good) is False, good


def test_open_and_desktop_ok_beside_error_restores_active():
    class Browser:
        def open(self, target):
            return {"ok": True, "error": "no"}

        def observe(self):
            return "browser-obs"

    class Desktop:
        def media_control(self, action, text=""):
            return {"ok": True, "error": "no"}

        def observe(self):
            return "desktop-obs"

    surface = CompositeSurface(Browser(), Desktop())
    assert surface.observe() == "browser-obs"
    surface.open("https://example.com")
    assert surface.observe() == "browser-obs"
    surface.media_control("pause")
    assert surface.observe() == "browser-obs"


def test_composite_void_actions_explicit_failure_raises():
    class Desktop:
        def click(self, element):
            return False

        def attach_vision_provider(self, provider):
            return {"ok": False, "error": "no"}

        def set_cancel_check(self, check):
            return False

    class Browser:
        def type_text(self, element, text, **kw):
            return {"ok": "false"}

        def press_key(self, key):
            return "failed"

        def scroll(self, direction, amount):
            return {"success": False}

    surface = CompositeSurface(Browser(), Desktop())
    with pytest.raises(RuntimeError):
        surface.click(NS(attrs={"source": "ocr"}))
    with pytest.raises(RuntimeError):
        surface.type_text(object(), "hi")
    with pytest.raises(RuntimeError):
        surface.press_key("Enter")
    with pytest.raises(RuntimeError):
        surface.scroll("down", 3)
    with pytest.raises(RuntimeError):
        surface.attach_vision_provider(object())
    with pytest.raises(RuntimeError):
        surface.set_cancel_check(lambda: False)


def test_benign_composite_void_none_actions_pass():
    # Benign guard: legacy void (None) hands still work.
    calls = []

    class Hand:
        def click(self, element):
            calls.append(("click", element.attrs["source"]))

        def type_text(self, element, text, **kw):
            calls.append(("type_text", text))

        def press_key(self, key):
            calls.append(("press_key", key))

        def scroll(self, direction, amount):
            calls.append(("scroll", direction, amount))

        def attach_vision_provider(self, provider):
            calls.append(("attach_vision_provider",))

        def set_cancel_check(self, check):
            calls.append(("set_cancel_check", check()))

    surface = CompositeSurface(Hand(), Hand())
    surface.click(NS(attrs={"source": "ocr"}))
    surface.type_text(object(), "hi")
    surface.press_key("Enter")
    surface.scroll("down", 3)
    surface.attach_vision_provider(object())
    surface.set_cancel_check(lambda: False)
    # Void (None) returns pass, and every action actually
    # reached a hand with its arguments (cancel check is
    # installed on both hands by design).
    assert calls == [
        ("click", "ocr"), ("type_text", "hi"),
        ("press_key", "Enter"), ("scroll", "down", 3),
        ("attach_vision_provider",),
        ("set_cancel_check", False),
        ("set_cancel_check", False)]


def test_composite_dict_passthrough_corrupt_honest():
    desktop = NS(
        recover_dialogs=lambda **kw: "false",
        delete_jarvis_file=lambda path: {"deleted": "false"},
        desktop_awareness_startup=lambda reason="startup": 123,
        desktop_awareness_pass=lambda **kw: {
            "status": "ok", "error": "boom"},
        cleanup_jarvis_test_tabs=lambda: "false")
    surface = CompositeSurface(None, desktop)
    assert surface.recover_dialogs()["ok"] is False
    assert surface.delete_jarvis_file("x.txt")["deleted"] is False
    assert surface.desktop_awareness_startup().get("error")
    assert surface.desktop_awareness_pass()["status"] != "ok"
    with pytest.raises(RuntimeError):
        surface.cleanup_jarvis_test_tabs()
    desktop.recover_dialogs = lambda **kw: {
        "ok": True, "error": "boom", "recovered": []}
    assert surface.recover_dialogs()["ok"] is False


def test_observe_corrupt_result_falls_back():
    class Browser:
        def observe(self):
            return None

    class Desktop:
        def observe(self):
            return "desktop-obs"

    surface = CompositeSurface(Browser(), Desktop())
    assert surface.observe() == "desktop-obs"
    surface = CompositeSurface(Browser(), Browser())
    observation = surface.observe()
    assert getattr(observation, "source", "") == \
        "observe-unavailable"
    assert surface.last_observe_error


def test_display_label_and_rect_sanitized():
    class Desktop:
        def display_name_for(self, target, argument=""):
            return SECRET + "\n" + "x" * 5000

        def window_rect_for_title(self, fragment):
            return "false"

        def foreground_window_rect(self):
            return (0, 0, float("nan"), 100)

        def editor_window_rect(self, filename=""):
            return (10, 20, 300, 200)

        last_target_rect = (0, 0, 10 ** 400, 10)

    surface = CompositeSurface(None, Desktop())
    label = surface.display_name_for("SomeApp")
    assert SECRET not in label
    assert len(label) <= 200
    assert "\n" not in label
    assert surface.window_rect_for_title("x") is None
    assert surface.foreground_window_rect() is None
    # Benign guard: a sane rect passes through.
    assert surface.editor_window_rect() == (10, 20, 300, 200)
    assert surface.last_target_rect is None


def test_apply_settings_explicit_failure_named():
    class Desktop:
        def apply_settings(self, settings):
            return False

    applied = CompositeSurface(None, Desktop()).apply_settings({})
    assert applied.get("error")
    assert isinstance(applied.get("desktop"), dict)
    assert applied["desktop"].get("error")

    # Benign guard: the real desktop shape (vision_enabled
    # False is a setting, not a failure verdict) applies.
    class RealShape:
        def apply_settings(self, settings):
            return {"preferred_apps": {},
                    "vision_enabled": False,
                    "ocr_fallback": False}

    applied = CompositeSurface(None, RealShape()).apply_settings({})
    assert "error" not in applied


# ------------------------------------------------ make_surface
def _patch_selection(monkeypatch, autoconnect):
    import friday.actions.chrome_profiles as cp
    sel = NS(is_dedicated_fallback=False, label="Profile 1",
             user_data_dir="/tmp/ud",
             to_dict=lambda: {"mode": "selected",
                              "label": "Profile 1"})
    monkeypatch.setattr(cp, "selection_from_settings",
                        lambda s: sel)
    monkeypatch.setattr(cp, "devtools_active_port",
                        lambda d: autoconnect)
    return sel


def test_autoconnect_port_mismatch_refused(monkeypatch):
    _patch_selection(monkeypatch, {
        "port": 1111, "endpoint": "http://127.0.0.1:2222"})
    got = []
    result = make_surface(
        {}, platform="win32",
        browser_factory=lambda ep: got.append(ep) or object(),
        desktop_factory=lambda: object())
    assert got == []
    assert result.status["browser"] == "unavailable"


def test_corrupt_explicit_endpoint_no_env_fallback(monkeypatch):
    _patch_selection(monkeypatch, {
        "port": 45678, "endpoint": "http://127.0.0.1:45678"})
    got = []
    result = make_surface(
        {"browser.cdp_endpoint": 123}, platform="win32",
        browser_factory=lambda ep: got.append(ep) or object(),
        desktop_factory=lambda: object(),
        environ={"JARVIS_CDP_ENDPOINT":
                 "http://127.0.0.1:45678"})
    assert got == []
    assert result.status["browser"] == "unavailable"


# ------------------------------------------------ router adapter
def test_keyed_providers_corrupt_status_and_conflict():
    # Corrupt vault status object must not crash discovery.
    service = NS(
        registry=NS(all=lambda: [NS(id="p", models=())]),
        vault=NS(status=lambda pid: None, local_present={}))
    adapter = RouterServiceAdapter(service)
    assert adapter.keyed_providers() == []
    assert adapter.last_provider_error
    # Duplicate rows disagreeing on keyed-chat identity are
    # ambiguous: neither first nor last match may win.
    row = {"id": "nvidia", "needs_key": True,
           "chat_available": True,
           "key": {"saved": True, "state": "saved"},
           "models": [{"id": "m", "roles": ["executor"],
                       "seed": False}]}
    conflict = dict(row, key={"saved": False, "state": "missing"})
    adapter = RouterServiceAdapter(
        NS(providers_view=lambda: [row, conflict]))
    assert adapter.keyed_providers() == []


def test_result_ok_text_mutated_contradictions():
    for over in ({"status": 500}, {"error_kind": "auth"},
                 {"complete": False}, {"success": False},
                 {"status": "failed"}):
        result = NS(ok=True, text="answer", error=None, **over)
        assert w._result_ok_text(result) is False, over
    # Benign guard: clean result still counts.
    assert w._result_ok_text(
        NS(ok=True, text="answer", error=None,
           status=200)) is True


def test_complete_detail_redacted_bounded():
    class Router:
        def execute(self, req, msgs):
            return NS(ok=False, text="",
                      detail="failed " + SECRET + "x" * 5000,
                      provider="", model="")

    adapter = RouterServiceAdapter(NS(router=Router()))
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(adapter.complete("hi"))
    assert SECRET not in str(caught.value)
    assert len(str(caught.value)) <= 400


def test_legacy_corrupt_verdict_refused():
    class Router:
        def execute(self, req, msgs):
            return NS(ok=False, text="", detail="refused",
                      provider="", model="")

    for bad in (NS(text="ans", ok="false", error=None),
                NS(text="ans", ok=True, success=False,
                   error=None),
                NS(text="ans", ok=True, status="failed",
                   error=None)):
        class Legacy:
            def get_available_providers(self):
                return ["legacy"]

            async def complete(self, prompt, **kwargs):
                return bad

        adapter = RouterServiceAdapter(
            NS(router=Router()), legacy=Legacy())
        with pytest.raises(RuntimeError):
            asyncio.run(adapter.complete(
                "hi", sensitivity="public"))


def test_vision_corrupt_provider_identity_refused(tmp_path):
    from PIL import Image
    img = tmp_path / "x.png"
    Image.new("RGB", (8, 8), "red").save(img)
    for provider, model in ((123, "paid/model"), ("", "paid"),
                            (None, "paid"),
                            ("openrouter", 123)):
        adapter = NS(complete_text=lambda *a, **k: NS(
            ok=True, text="yes", provider=provider, model=model,
            detail=""))
        with pytest.raises(RuntimeError):
            RouterVisionProvider(lambda: adapter)(
                "judge", str(img))
    # Benign guards: proven free / local identities pass.
    for provider, model in (("openrouter", "x/model:free"),
                            ("local-ollama", "vision-7b")):
        adapter = NS(complete_text=lambda *a, **k: NS(
            ok=True, text="yes", provider=provider, model=model,
            detail=""))
        assert RouterVisionProvider(lambda: adapter)(
            "judge", str(img)) == "yes"


def test_prepare_messages_snapshot_and_no_silent_drop():
    adapter = RouterServiceAdapter(NS(router=NS()))
    messages = [{"role": "user", "content": "hello"}]
    _req, out = adapter._prepare_request(
        "", role="executor", sensitivity="public",
        system_prompt=None, command="", messages=messages,
        language="", image_url=None, provider="", model="")
    messages[0]["content"] = SECRET
    # Mutation after the sensitivity scan must not ride along.
    assert out[0]["content"] == "hello"
    # system_prompt beside messages is honoured, not dropped.
    _req, out = adapter._prepare_request(
        "", role="executor", sensitivity="personal",
        system_prompt="be brief", command="",
        messages=[{"role": "user", "content": "hi"}],
        language="", image_url=None, provider="", model="")
    assert out[0] == {"role": "system", "content": "be brief"}
    # prompt beside messages is ambiguous: refuse, never
    # silently drop one user turn.
    with pytest.raises(ValueError):
        adapter._prepare_request(
            "hi", role="executor", sensitivity="personal",
            system_prompt=None, command="",
            messages=[{"role": "user", "content": "hi"}],
            language="", image_url=None, provider="", model="")
    # image_url beside messages actually travels.
    req, out = adapter._prepare_request(
        "", role="vision", sensitivity="personal",
        system_prompt=None, command="",
        messages=[{"role": "user", "content": "hi"}],
        language="", image_url="data:image/png;base64,x",
        provider="", model="")
    assert "image" in req.modalities
    assert any("image_url" in str(m) for m in out)


# ------------------------------------------------ local catalogue
def test_catalogue_error_beside_data_and_duplicate_keys():
    entries, _notes, error = w._parse_local_catalogue(
        {"data": [{"id": "m"}], "error": {"message": "no"}})
    assert entries == [] and error
    entries, _notes, error = w._parse_local_catalogue(
        '{"data": [{"id": "a"}], "data": [{"id": "b"}]}')
    assert entries == [] and error
    entries, _notes, error = w._parse_local_catalogue(
        '{"data": [{"id": "m", "context_length": NaN}]}')
    assert entries == [] and error
    # Ambiguous row identity: id/name disagree, row ignored.
    entries, _notes, error = w._parse_local_catalogue(
        {"data": [{"id": "a", "name": "b"}]})
    assert entries == []


def test_show_error_beside_capabilities_no_evidence():
    assert w._parse_ollama_show({
        "error": "no",
        "capabilities": ["tools", "vision"]}) is None


def test_sane_context_huge_digit_string():
    assert w._sane_context_value("9" * 5000) is None
    assert w._context_from_row(
        {"context_length": "9" * 5000}) == \
        w._LOCAL_DEFAULT_CONTEXT
    evidence = w._parse_ollama_show(
        {"parameters": "num_ctx " + "9" * 5000})
    assert evidence["context"] is None


def test_loopback_encoded_traversal_refused():
    for bad in ("http://127.0.0.1:11434/v1/%2e%2e/admin",
                "http://127.0.0.1:11434/v1/..%2fadmin",
                "http://127.0.0.1:11434/v1\\..\\admin",
                "http://127.0.0.1:11434/v1/%2e%2e%2fadmin"):
        assert w._loopback_base_url(bad) is None, bad
    # Benign guard.
    assert w._loopback_base_url(
        "http://127.0.0.1:11434/v1") == \
        "http://127.0.0.1:11434/v1"


def test_local_chat_error_beside_ready_not_available():
    state = {"status": "ready", "chat_available": True,
             "error": "probe failed",
             "detected": {"local-ollama": ["chat-7b"]}}
    assert local_chat_available(state) is False
    _detected, ready = w._detected_models(state)
    assert ready is False


def test_detect_show_mutation_cannot_rewrite_catalogue():
    service = _service()
    body = {"data": [{"id": "chat-7b",
                      "capabilities": ["completion"]}]}

    def opener(url, timeout):
        if ":11434" in url:
            return 200, body
        return 500, ""

    def show_opener(url, payload, timeout):
        # Enrichment callback mutates the catalogue row after
        # parsing: registration must use the parsed snapshot.
        body["data"][0]["capabilities"] = [
            "completion", "tools", "vision"]
        return 500, ""

    detect_local_models(service, opener=opener,
                        show_opener=show_opener)
    assert service.registry.models["local-ollama"] == ["chat-7b"]
    specs = w._register_local_models(
        _service(), "local-ollama",
        [("chat-7b", {"capabilities": ["completion"]})])
    assert specs[0].tools is False
    # The detect-registered spec itself: re-register via a
    # capturing registry would be circular; assert through
    # the captured call by repeating with a fresh service.
    registry = FakeRegistry()
    captured = {}
    real_replace = registry.replace_models

    def capturing(pid, specs, **kw):
        captured[pid] = specs
        return real_replace(pid, specs, **kw)

    registry.replace_models = capturing
    body["data"][0]["capabilities"] = ["completion"]
    detect_local_models(_service(registry), opener=opener,
                        show_opener=show_opener)
    spec = captured["local-ollama"][0]
    assert spec.tools is False
    assert "vision" not in [role.value for role in spec.roles]


# ------------------------------------------------ memory models
def test_attach_nameless_noop_not_fabricated(monkeypatch):
    monkeypatch.setattr(
        w, "make_memory_embedder",
        lambda svc, lm, errors=None: NS(name=None))

    class Brain:
        def __init__(self):
            self.embedder = NS(name=None)
            self.reranker = None

        def attach_embedder(self, value):
            pass  # silent no-op

        def attach_reranker(self, value):
            self.reranker = value

    status = attach_memory_models(
        object(), Brain(),
        {"status": "ready",
         "detected": {"local-ollama": ["bge-m3"]}})
    assert status.get("embedder_error")


def test_attach_corrupt_current_base_rebuilds(monkeypatch):
    made = NS(name="bge-m3@local")
    monkeypatch.setattr(
        w, "make_memory_embedder",
        lambda svc, lm, errors=None: made)

    class Brain:
        def __init__(self):
            self.embedder = NS(name="bge-m3@local",
                               base_url=123)
            self.reranker = None

        def attach_embedder(self, value):
            self.embedder = value

        def attach_reranker(self, value):
            self.reranker = value

    brain = Brain()
    status = attach_memory_models(
        object(), brain,
        {"status": "ready",
         "detected": {"local-ollama": ["bge-m3"]}})
    assert brain.embedder is made
    assert status["embedder"] == "bge-m3@local"


def test_attach_snapshot_local_models_mutation(monkeypatch):
    captured = {}

    def maker(svc, lm, errors=None):
        captured["lm"] = lm
        return NS(name="bge-m3@local")

    monkeypatch.setattr(w, "make_memory_embedder", maker)

    class Brain:
        embedder = NS(name="old@local")
        reranker = None

        def attach_embedder(self, value):
            self.embedder = value

        def attach_reranker(self, value):
            self.reranker = value

    local_models = {"status": "ready",
                    "detected": {"local-ollama": ["bge-m3"]}}
    attach_memory_models(object(), Brain(), local_models)
    local_models["detected"]["local-ollama"] = ["other-embed"]
    # Maker received a snapshot, not the caller's live dict.
    assert captured["lm"]["detected"]["local-ollama"] == ["bge-m3"]


def test_memory_model_name_bounded_redacted():
    class Brain:
        embedder = NS(name=SECRET + "x" * 5000)
        reranker = None

    status = attach_memory_models(
        object(), Brain(), {"status": "probing", "detected": {}})
    assert SECRET not in str(status["embedder"])
    assert len(status["embedder"]) <= 512


# ------------------------------------------------ cloud client
def _cloud_panel(inject):
    base = {"cloud.queue_enabled": True,
            "cloud.queue_url": "https://queue.example.com",
            "cloud.device_id": "dev"}
    return NS(profile=NS(settings=base),
              broker=NS(handle_for=lambda *a: object(),
                        inject=inject),
              cloud_queue=object())


def test_cloud_secret_shape_and_multi_sink():
    def multi(handle, toggle, sink):
        sink("first")
        sink("second")
        return True

    assert make_cloud_client(
        _cloud_panel(multi), transport=lambda *a: (200, {})) is None
    for bad_secret in ("a\nb", "x" * 100000, 123, "  "):
        assert make_cloud_client(
            _cloud_panel(lambda h, toggle, sink, s=bad_secret: (
                sink(s), True)[1]),
            transport=lambda *a: (200, {})) is None
    # Benign guard: a normal secret still builds a client.
    assert make_cloud_client(
        _cloud_panel(lambda h, toggle, sink: (
            sink("queue-secret"), True)[1]),
        transport=lambda *a: (200, {})) is not None


# ------------------------------------------------ lifecycle poller
def test_lifecycle_age_huge_int_no_crash():
    service = NS(
        providers_view=lambda: [{"id": "p",
                                 "key": {"saved": True}}],
        poll_catalogue=lambda pid: {"provider": pid, "ok": True})
    poller = LifecyclePoller(service)
    poller.last_poll = {f"x{i}": 10 ** 400 for i in range(300)}
    result = poller.poll_once(now=10 ** 9)
    assert result["status"] == "polled"
    assert len(poller.last_poll) <= 256


def test_lifecycle_result_identity_and_secret_bounded():
    raw = {"provider": "other", "ok": True,
           "detail": SECRET + "x" * 5000}
    service = NS(
        providers_view=lambda: [{"id": "p",
                                 "key": {"saved": True}}],
        poll_catalogue=lambda pid: raw)
    poller = LifecyclePoller(service)
    result = poller.poll_once(now=10 ** 9)
    assert result["result"]["ok"] is False
    assert SECRET not in str(result)
    assert len(str(result["result"].get("detail", ""))) <= 400
    raw["detail"] = "mutated"
    assert "mutated" not in str(poller.results)


def test_lifecycle_due_corrupt_needs_key_and_conflict():
    def service(rows):
        return NS(providers_view=lambda: rows,
                  poll_catalogue=lambda pid: {"ok": True})

    corrupt = [{"id": "p", "needs_key": "false",
                "key": {"saved": True}}]
    assert LifecyclePoller(service(corrupt)).due_providers(
        now=10 ** 9) == []
    conflict = [{"id": "p", "needs_key": True,
                 "key": {"saved": True}},
                {"id": "p", "needs_key": True,
                 "key": {"saved": False}}]
    assert LifecyclePoller(service(conflict)).due_providers(
        now=10 ** 9) == []
    # Benign guard: a clean keyed row is due.
    clean = [{"id": "p", "needs_key": True,
              "key": {"saved": True}}]
    assert LifecyclePoller(service(clean)).due_providers(
        now=10 ** 9) == ["p"]


def test_lifecycle_thread_loop_exception_recorded():
    import threading
    service = NS(providers_view=lambda: [],
                 poll_catalogue=lambda pid: {"ok": True})
    poller = LifecyclePoller(service)
    calls = []
    done = threading.Event()

    def flaky(now=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        done.set()
        return {"status": "idle", "polled": []}

    poller.poll_once = flaky
    poller.start(tick_s=0.01)
    try:
        assert done.wait(timeout=5)
    finally:
        assert poller.stop() is True
    assert poller.last_poll_error
    assert len(calls) >= 2
    assert math.isfinite(len(calls))
