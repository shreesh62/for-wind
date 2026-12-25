"""Overnight tests12 holdouts: 628-672 line tier literal audit.

25 files / 16,176 lines smallest-first (router/service.py 628
through test_audit_daemon24_holdouts.py 672 at shard start). General
mechanisms, unseen shapes. VM/fakes only, voice off, T21 gated.
"""
from __future__ import annotations

def test_router_service_verdict_key_spellings():
    from friday.router.service import _record_failure as f
    for rec in ({"hasError": True}, {"is_error": True},
                {"errorMessage": "boom"},
                {"exception": "boom"}, {"timedOut": True},
                {"failure_reason": "x"}, {"needs_human": True},
                {"human_lane": True},
                {"verification_failed": True},
                {"code": float("nan")},
                {"error_code": float("inf")},
                {"status": "awaiting-human"},
                {"error_count": 2}):
        assert f(rec) is True, rec
    for rec in ({"error": "no failures"},
                {"error": "error-free"}, {"error_count": 0},
                {"success": "succeeded"},
                {"on_error": "raise"},
                {"status": "completed"}, {"code": 200}):
        assert f(rec) is False, rec


def test_web_search_snippet_inner_markup_and_entities():
    from friday.capabilities.web_search import (
        _build_beliefs, _extract_text, parse_ddg_html)
    hits = parse_ddg_html(
        '<a class="result__a" href="https://example.com/a">A</a>'
        '<div class="result__snippet">one <b>two</b> three '
        '<span>four</span> five</div>'
        '<a class="result__a" href="https://example.org/b">B</a>')
    assert [(h.url, h.snippet) for h in hits] == [
        ("https://example.com/a", "one two three four five"),
        ("https://example.org/b", "")]
    assert _extract_text("<p>Fish &amp; Chips &lt;3</p>") == \
        "Fish & Chips <3"
    # Bare string = one finding; generator provenance shared.
    beliefs = _build_beliefs(
        "q", "single finding",
        (u for u in ["https://example.com"]), max_sources=3)
    assert len(beliefs) == 1
    assert "single finding" in beliefs[0].description
    pair = _build_beliefs(
        "q", ["one", "two"],
        (u for u in ["https://example.com"]), max_sources=3)
    assert [b.supporting_evidence for b in pair] == [
        ["https://example.com"], ["https://example.com"]]


def test_memory_interfaces_nested_and_benign_verdicts():
    from friday.memory.interfaces import (
        event_dedupe_key, explicit_failure_payload as f,
        is_secret_key_name, redact_bounded)
    for rec in ({"has_error": True}, {"needs_human": True},
                {"status": "awaiting_human"},
                {"result": False},
                {"result": [{"ok": False}]},
                {"detail": "failed"}):
        assert f(rec) is True, rec
    for rec in ({"ok": "on"}, {"error": "no errors"},
                {"failed": "not failed"},
                {"result": {"ok": True}}):
        assert f(rec) is False, rec
    assert is_secret_key_name("passcode")
    assert is_secret_key_name("passport_number")
    assert redact_bounded("hello", cap=-1) == ""
    assert "hunter2value" not in redact_bounded(
        b"password=hunter2value")
    assert event_dedupe_key(1.5) == "float:1.5"
    assert event_dedupe_key(b"abc").startswith("sha256:")


def test_overlay_wiring_benign_error_and_human_lane():
    from friday.overlay.wiring import _explicit_failure as f
    assert f({"error": "no errors"}) is False
    assert f({"error": "false"}) is False
    assert f({"status": "awaiting_human"}) is True
    assert f({"needs_human": True}) is True
    assert f({"status": "completed"}) is False


def test_verifier_url_scheme_query_dotsegment():
    from friday.verification.verifier import (
        _url_matches_target as u)
    assert u("example.com/login?next=/home",
             "https://example.com/login?next=/home")
    assert not u("example.com/login?next=/home",
                 "https://example.com/login?next=/evil")
    assert not u("example.com", "javascript://example.com/x")
    assert not u("https://example.com/login",
                 "https://example.com/login/../admin")
    assert u("https://example.com/login",
             "https://example.com/login/step2")


def test_memory_import_store_shape_guards(tmp_path):
    from friday.memory_import.store import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    store.exclude(None, None)  # no crash, nothing written
    assert store.candidates(status=" APPROVED ") == []
    out = store.forget(title=None, person=123)
    assert out["deleted_messages"] == 0
    assert out["erasure_complete"] is False


def test_build_installer_direct_url_unscanned():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_t12", "scripts/build_installer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    names = mod._requirement_names(
        "https://example.com/groq-1.0-py3-none-any.whl\n")
    assert "__unscanned_requirement_line__" in names
    names = mod._requirement_names(
        "git+https://github.com/x/groq#egg=groq\n")
    assert "groq" in names
    assert "__unscanned_requirement_line__" in names
    assert mod._licence_problems(
        "Apache License\nVersion 2.0,  January 2004\n") == []
    digest = "a" * 64
    assert mod._lock_hash_errors(
        f"pkg[extra]==1.0 \\\n --hash=sha256:{digest}\n") == []


def test_browser_unknown_benign_error_not_unknown():
    from friday.browser_unknown import (
        landed_unknown, measured_viewport, result_notes)
    assert result_notes({"ok": True, "error": "no errors"}) == []
    assert landed_unknown(
        {"ok": True, "error": "no errors"}) is False
    assert result_notes({"ok": True, "error": "boom"}) == [
        "error: boom"]
    assert measured_viewport(
        {"width": 1920, "height": 1080,
         "error": "no errors"}) == (1920, 1080, None)


def test_operator_outcome_trace_redacted_and_goal_shape():
    from friday.operator import Operator, OperatorOutcome
    out = OperatorOutcome(
        "goal", True, "summary", 1, 1,
        trace=["password=hunter2value step"])
    assert "hunter2value" not in " ".join(out.trace)
    op = Operator.__new__(Operator)
    refused = op.run("\u200b\ufeff")
    assert refused.completed is False
    assert "empty goal" in refused.summary


def test_tool_registry_implemented_only_strict():
    from friday.tools.registry import (
        ToolCapability, build_default_registry)
    registry = build_default_registry()
    assert registry.find_tools(
        ToolCapability.CLICK_ELEMENT,
        implemented_only="false") == []
    assert registry.find_tools(
        ToolCapability.CLICK_ELEMENT,
        implemented_only=True) == []
    assert len(registry.find_tools(
        ToolCapability.CLICK_ELEMENT,
        implemented_only=False)) == 2


def test_singular_benign_error_and_handled_spelling():
    from types import SimpleNamespace
    from friday.api.singular import execute_text
    ctx = SimpleNamespace(
        panel_injected=True, command_slots=None,
        panel=SimpleNamespace(conversation=SimpleNamespace(
            handle=lambda text, session, source: {
                "status": "done", "answer": "hi",
                "error": "no errors", "handled": True})))
    out = execute_text(ctx, "hello")
    assert out["ok"] is True and out["error"] is None
    assert out["handled"] is True
    ctx.panel.conversation.handle = (
        lambda text, session, source: {
            "status": "done", "answer": "hi",
            "handled": "false"})
    out = execute_text(ctx, "hello")
    assert out["ok"] is False and out["handled"] is False


def test_dependencies_benign_error_and_strict_true():
    from friday.api.dependencies import (
        explicit_failure_value, explicit_true_value,
        result_is_ok, secret_key_name)
    assert result_is_ok({"ok": True, "error": "no errors"})
    assert not result_is_ok({"ok": True, "error": "boom"})
    assert explicit_true_value(1) is True
    assert explicit_true_value(2) is False
    assert explicit_true_value(float("inf")) is False
    assert explicit_failure_value(float("inf")) is True
    assert secret_key_name("passport_number")
    assert secret_key_name("aadhaar_number")


def test_screenshot_evidence_scope_and_retention_shape():
    from friday.verification.screenshot_evidence import (
        ScreenshotResult, retention_enabled)
    base = dict(path="/tmp/x.png", size=10, captured=True,
                sha256="a" * 64, captured_at=1.0)
    assert ScreenshotResult(**base).is_real
    assert not ScreenshotResult(
        **base, scope="invalid").is_real
    assert ScreenshotResult(
        **base, scope="monitor:2").is_real
    assert retention_enabled(environ=object()) is True
    assert retention_enabled(
        environ={"JARVIS_EVIDENCE_RETENTION": "off"}) is False


def test_drawing_subject_shape_refusals():
    import pytest
    from friday.motor.drawing import (
        cloud_strokes, heart_stroke, house_strokes,
        smiley_strokes, text_strokes)
    from friday.motor.plan import MotorRefusal
    for fn in (lambda: heart_stroke(None, 0.3),
               lambda: text_strokes("HI", origin=None),
               lambda: house_strokes(box=None),
               lambda: smiley_strokes(center="x"),
               lambda: cloud_strokes(scale=float("nan")),
               lambda: cloud_strokes(scale=-1)):
        with pytest.raises(MotorRefusal):
            fn()
    assert cloud_strokes()
    assert smiley_strokes()
