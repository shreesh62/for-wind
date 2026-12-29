"""Audit-line fixes: each test reproduces a defect found by the
exhaustive line/wiring audit of 3440d4a, in general form."""
import io
import threading
import time
import typing

import pytest

from friday.human.vision_loop import (
    Candidate, Expectation, VisionClosedLoop, is_sensitive_label,
    redact_regions)


def _frame_bytes():
    from PIL import Image
    img = Image.new("RGB", (400, 200), "white")
    for x in range(0, 400, 20):
        for y in range(200):
            img.putpixel((x, y), (0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _expect(label="Copper Lane"):
    return Expectation(
        action="play", label=label, kind="track",
        needs_highlight=True, window_rect=(0, 0, 800, 600),
        target_bounds=(10, 10, 200, 40))


def _cand(label="Copper Lane"):
    return Candidate(label=label, kind="track", highlighted=False)


def test_vision_timeout_is_enforced():
    def slow(prompt, path):
        time.sleep(1.0)
        return '{"match": true, "confidence": 0.9}'
    vl = VisionClosedLoop(capture=lambda r: _frame_bytes(),
                          vision=slow, vision_timeout_s=0.05)
    started = time.monotonic()
    d = vl.verify_before(_expect(), [_cand()], foreground=True,
                         truncated=True)
    assert time.monotonic() - started < 0.6
    assert not d.ok


def test_caller_capture_path_is_not_deleted(tmp_path):
    frame = tmp_path / "caller-frame.png"
    frame.write_bytes(_frame_bytes())
    vl = VisionClosedLoop(
        capture=lambda r: str(frame),
        vision=lambda p, pa: (
            '{"match": true, "confidence": 0.9, '
            '"modal_present": false, "occluded": false, '
            '"observed_label": "Copper Lane", '
            '"observed_kind": "track"}'))
    d = vl.verify_before(_expect(), [_cand()], foreground=True,
                         truncated=True)
    assert d.ok is True
    assert frame.exists() is True


def test_redact_unlocatable_sensitive_bounds_fails_closed(tmp_path):
    frame = tmp_path / "f.png"
    frame.write_bytes(_frame_bytes())
    assert redact_regions(str(frame), (0, 0, 400, 200),
                          [("bad",)]) is False
    # Outside the crop is fine; inside is redacted.
    assert redact_regions(str(frame), (0, 0, 400, 200),
                          [(900, 900, 10, 10)]) is True


def test_trap_uncertainty_without_reader_refuses():
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        _expect(),
        [Candidate(label="Copper Lane", kind="track",
                   highlighted=True)],
        foreground=True,
        uncertainty=("same title also present as episode and "
                     "chosen kind is unnamed",))
    assert not d.ok


def test_sensitive_label_crop_never_reaches_vision():
    calls = []

    def vision(prompt, path):
        calls.append(prompt)
        return '{"match": true, "confidence": 0.9}'
    vl = VisionClosedLoop(capture=lambda r: _frame_bytes(),
                          vision=vision)
    d = vl.verify_before(
        _expect("Password"), [_cand("Password")],
        foreground=True, truncated=True)
    assert calls == []
    assert not d.ok
    assert is_sensitive_label("Enter OTP") is True
    assert is_sensitive_label("Play track") is False


def test_vision_budget_is_per_thread():
    vl = VisionClosedLoop(max_vision_calls=1)
    vl.begin_action()
    vl._budget_used = 1
    seen = {}

    def other():
        vl.begin_action()
        seen["used"] = vl._budget_used
    t = threading.Thread(target=other)
    t.start(); t.join()
    assert seen["used"] == 0
    assert vl._budget_used == 1


def test_cache_duplicate_store_keeps_latest():
    from friday.human.vision_loop import Decision
    vl = VisionClosedLoop(cache_size=2)
    vl._store_cache("a", Decision("proceed", "1"))
    vl._store_cache("a", Decision("refuse", "2"))
    vl._store_cache("b", Decision("proceed", "3"))
    assert vl._cache["a"].reason == "2"
    assert len(vl._cache_order) == 2


def test_embedding_endpoint_host_validation():
    from friday.memory_brain.embeddings import HttpEmbedder
    for bad in ("https://evilcloudflare.com/v1",
                "http://api.cloudflare.com/v1",
                "https://cloudflare.com.evil.com/v1",
                "https://127.0.0.1@evil.example/v1",
                "file:///etc/passwd"):
        with pytest.raises(ValueError):
            HttpEmbedder(bad, "m")
    HttpEmbedder("https://api.cloudflare.com/v1", "m")
    HttpEmbedder("http://127.0.0.1:8080/v1", "m")


def test_type_hints_resolve():
    import friday.executor as ex
    import friday.memory.controller as mc
    assert list(typing.get_type_hints(ex.ExecutionContext)) == [
        "goal", "gathered_info", "generated_content",
        "created_files", "last_result", "step_log", "evidence",
        "blocked", "navigated_urls", "gate_decisions", "withheld",
        "step_parameters", "empty_sources"]
    assert list(typing.get_type_hints(
        mc.build_retrieval_router)) == [
        "memory", "failure_memory", "capability_memory",
        "preference_memory", "weights", "return"]


def test_no_duplicate_cancel_methods():
    import inspect
    from friday.human import surfaces
    src = inspect.getsource(surfaces.DesktopSurface)
    assert src.count("def set_cancel_check") == 1
    assert src.count("def _check_cancelled") == 1


def test_vision_max_calls_setting_is_wired():
    from friday.human.surfaces import DesktopSurface
    surface = DesktopSurface(
        desktop_factory=lambda: None, launcher=lambda *a: None,
        window_lister=lambda: [], vision_max_calls=0)
    assert surface._vision_loop.max_vision_calls == 0
    import inspect
    from friday import wiring
    assert "perception.vision_max_calls" in inspect.getsource(
        wiring.make_surface)


def test_dead_toggles_now_wired():
    import inspect
    from friday.api.routes import panel
    from friday.conversation import engine
    src = inspect.getsource(panel) + inspect.getsource(engine)
    for key in ("repair.enabled", "repair.max_attempts_per_error",
                "repair.require_approval_consequential",
                "escalation.deadline_seconds",
                "ui.orb_always_visible"):
        assert key in src, key


def test_legacy_fallback_never_personal_or_image():
    import asyncio
    from friday.wiring import RouterServiceAdapter

    class Result:
        ok = False
        text = ""
        detail = "refused"
        model = ""
        provider = ""

    class Service:
        class router:
            @staticmethod
            def execute(req, messages):
                return Result()

    class Legacy:
        called = False

        def get_available_providers(self):
            return ["nvidia"]

        async def complete(self, *a, **k):
            Legacy.called = True
            return "legacy-answer"

    adapter = RouterServiceAdapter.__new__(RouterServiceAdapter)
    adapter.service = Service()
    adapter.legacy = Legacy()
    with pytest.raises(RuntimeError):
        asyncio.run(adapter.complete("personal prompt"))
    assert Legacy.called is False
    with pytest.raises(RuntimeError):
        asyncio.run(adapter.complete(
            "public prompt", sensitivity="public",
            image_url="data:image/png;base64,x"))
    assert Legacy.called is False
    assert asyncio.run(adapter.complete(
        "public prompt", sensitivity="public")) == "legacy-answer"


def test_vault_no_keyring_no_file(tmp_path, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_keyring(name, *a, **k):
        if name == "keyring":
            raise ImportError("no keyring")
        return real_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_keyring)
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    from friday.safety.vault import SecretVault
    target = tmp_path / "vault.enc"
    vault = SecretVault(service="friday-test",
                        fallback_path=str(target))
    vault.set("K", "v")
    assert vault.get("K") == "v"
    assert not target.exists()


def test_file_tool_confined(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=str(tmp_path / "out"))
    assert tool.create_file("note.txt", "hi").status.value == "success"
    assert tool.create_file("../escape.txt", "x").status.value == "failed"
    assert tool.read_file("/etc/passwd").status.value == "failed"
    assert tool.create_file(".env", "x").status.value == "failed"
    assert tool.delete_file("note.txt").error_category == \
        "needs_approval"
    assert tool.delete_file(
        "note.txt", approved=True).status.value == "success"
    recycled = list((tmp_path / "out" / ".recycle").iterdir())
    assert len(recycled) == 1
    assert "note" in recycled[0].name


def test_desktop_agent_refuses_password_goal():
    from friday.capabilities.desktop_agent import DesktopAgent
    agent = DesktopAgent(object())
    result = agent._run_inner("login username: a password: hunter2")
    assert not result.achieved
    assert "credential broker" in result.stuck_reason


def test_sensitive_label_ordinary_phrasings():
    from friday.human.vision_loop import is_sensitive_label
    for label in ("Enter your password to continue",
                  "Password (required)", "Enter PIN to unlock",
                  "Verification code sent to email", "CVV2",
                  "Secret question"):
        assert is_sensitive_label(label), label
    assert not is_sensitive_label("Play track")


def test_caller_frame_bytes_unchanged(tmp_path):
    from PIL import Image
    src = tmp_path / "caller.png"
    Image.new("RGB", (400, 300), (10, 20, 30)).save(src)
    before = src.read_bytes()
    vl = VisionClosedLoop(
        capture=lambda r: str(src),
        vision=lambda p, pa: '{"match": true, "confidence": 0.9}')
    exp = Expectation(
        action="play", label="Copper Lane", kind="track",
        needs_highlight=True, window_rect=(0, 0, 800, 600),
        target_bounds=(10, 10, 200, 40),
        sensitive_bounds=((10, 10, 100, 40),))
    vl.verify_before(exp, [_cand()], foreground=True,
                         truncated=True)
    assert src.read_bytes() == before


def test_desktop_agent_credential_shapes():
    from friday.capabilities.desktop_agent import DesktopAgent
    agent = DesktopAgent(object())
    for goal in ("login password=hunter2", "use pwd: hunter2",
                 "api key: abc123"):
        result = agent._run_inner(goal)
        assert not result.achieved, goal
