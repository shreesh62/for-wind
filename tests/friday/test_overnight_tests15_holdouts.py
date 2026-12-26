"""Overnight tests15 literal shard (832-line onward) holdouts."""
from decimal import Decimal

from friday.actions.result import (
    ActionResult, _clean_raw, failure_evidence_text,
    metadata_safety_flag)
from friday.daemon.logs import redact
from friday.overlay.geometry import Rect
from friday.overlay.render import (
    _display_text, _elapsed_words, _truncate_to_width,
    draw_commands, progress_card_commands)
from friday.router.answer_verification import (
    solve_arithmetic, solve_finance)


def test_http_duplicate_spelling_failure_wins():
    for meta in ({"http_status": 200, "HTTP-Status": 500},
                 {"status_code": 201, "statusCode": 404},
                 {"http_status": 500, "HTTP-Status": 200}):
        assert ActionResult.success("x", metadata=meta).is_success is False
    assert ActionResult.success(
        "x", metadata={"http_status": 200}).is_success is True


def test_plural_and_connection_secret_keys_redacted():
    for key in ("backup_codes", "verification_codes", "magic_links",
                "reset_links", "ssh_keys", "encryption_keys",
                "signing_keys", "dsn_url", "connection_uri",
                "mongodb_uri", "redis_url",
                "security_question_answer", "mother_maiden_name"):
        assert _clean_raw({key: "FAKEVALUE123"})[key] == "[redacted]", key
    # ordinary identifiers stay usable
    assert _clean_raw({"token_count": 3})["token_count"] == 3


def test_deep_nested_metadata_not_a_loophole():
    deep = {"a": {"b": {"c": {"d": {"ok": False}}}}}
    assert ActionResult.success("x", metadata=deep).is_success is False
    assert metadata_safety_flag(
        {"a": {"b": {"c": {"d": {"do_not_retry": True}}}}}) is True
    cleaned = _clean_raw({"a": {"b": {"c": {"do_not_retry": True}}}})
    assert cleaned["a"]["b"]["c"]["do_not_retry"] is True
    # hostile nesting terminates
    node = cur = {}
    for _ in range(5000):
        cur["a"] = {}
        cur = cur["a"]
    # Budget exhaustion fails closed: unscanned depth is
    # treated as flagged, never as proven-safe.
    assert metadata_safety_flag(node) is True


def test_failure_evidence_wrong_target():
    assert failure_evidence_text("message delivered to wrong person")
    assert failure_evidence_text("opened the wrong file")
    assert failure_evidence_text("done but not really")
    assert failure_evidence_text("file opened") is False


def test_arithmetic_fragment_of_larger_expression_declined():
    for q in ("what is 2^3 + 4", "what is 2**3 + 4",
              "what is 10 % 3 + 1", "what is 1e3 + 2",
              "what is 0x10 + 2"):
        assert solve_arithmetic(q) is None, q
    assert solve_arithmetic("what is 2 + 3").facts["result"] == 5


def test_arithmetic_huge_operands_do_not_crash():
    assert solve_arithmetic(
        "calculate 50% of 50% of " + "9" * 50) is None
    assert solve_arithmetic(
        "what is " + "9" * 50 + "/2 of 100") is None


def test_finance_decimal_expense_not_split():
    sol = solve_finance(
        "income 100000, rent 12500.50, food 8000, save 20%")
    assert sol.facts["total_expenses"] == Decimal("20500.50")


def test_render_pii_without_colon_and_ipv6():
    assert "123 MG" not in _display_text("address 123 MG Road Thane")
    assert "2000" not in _display_text("born 1 January 2000")
    assert "fe80" not in _display_text("ipv6 fe80::1ff:fe23:4567:890a")
    assert _display_text("address book opened") == "address book opened"


def test_render_highlight_outside_bounds_and_elapsed():
    cmds = draw_commands(
        {"visible": True, "x": 10, "y": 10,
         "highlight": {"x": 500, "y": 500, "w": 50, "h": 50}},
        bounds=Rect(0, 0, 200, 200))
    assert all(c.get("rect", {}).get("w", 1) > 0 for c in cmds)
    assert _elapsed_words(59.6) == "59s"
    assert _truncate_to_width("hello", -5, 13, max_chars=0) == ""
    card = progress_card_commands({"goal": "x"},
                                  bounds=Rect(0, 0, -100, -100))
    assert card[0]["rect"]["w"] > 0


def test_logs_credential_compounds_masked():
    for text in ("magic_link=https://example.com/auth/FAKE123",
                 "reset_link=https://example.com/r/FAKE123",
                 "backup_code=FAKE1234",
                 "webhook_url=https://hooks.example.com/FAKE123",
                 "dsn=postgres://user:FAKEPASS@host/db",
                 "connection_string=Server=db;Password=FAKEPASS"):
        out = redact(text)
        assert "FAKE" not in out, (text, out)
    assert "Server=db" not in redact(
        "connection_string=Server=db;Password=FAKEPASS")


def test_privacy_street_address_is_personal():
    from friday.brain.providers import PrivacyClass, classify_privacy
    for goal in ("research route to 123 MG Road Thane",
                 "explain photosynthesis, I live at 123 MG Road",
                 "news near 45 Palm Society"):
        assert classify_privacy(goal) is PrivacyClass.PERSONAL, goal
    assert classify_privacy(
        "how to write an email") is PrivacyClass.PUBLIC


def test_duplicate_canonical_slot_pin_ambiguous():
    from friday.brain.providers import PrivacyClass, slots_from_profile

    class _Profile:
        settings = {"brain.personal_provider": "nvidia",
                    "brainPersonalProvider": "local",
                    "brain.personal_model": "m1",
                    "brainPersonalModel": "m2"}
    slot = slots_from_profile(_Profile())[PrivacyClass.PERSONAL]
    assert slot.explicit is True
    assert slot.provider == ""  # ambiguous: typed error, no guess
    assert slot.model == "ambiguous-model-pin"


def test_explicit_failure_spellings_and_pending():
    from friday.actions.primitives import _explicit_failure
    for result in ({"ok": True, "status": "pending"},
                   {"ok": True, "status": "in_progress"},
                   {"ok": True, "http_status": 404},
                   {"OK": False}, {"isSuccess": False},
                   {"errorCode": 500},
                   {"result": {"ok": False}},
                   {"ok": True, "state": "queued"}):
        assert _explicit_failure(result), result
    assert _explicit_failure(
        {"ok": True, "http_status": 200,
         "clicked": "Save"}) is None


def test_holdout_forbidden_verb_positions():
    import pc_holdout_tasks as holdout

    def problems(cmd):
        return holdout.validate_spec({"tasks": [{
            "id": "H01", "commands": [cmd],
            "checks": [{"type": "stale_modal_absent"}]}]})
    for cmd in ("message Shreesh hi", "text mom hello",
                "dm jasleen hi", "email mom the file",
                "call mom", "order a pizza", "book a cab",
                "wire money to him", "upload this photo",
                "submit the form", "open paint and book a cab",
                "place an order for shoes"):
        assert problems(cmd), cmd
    for cmd in ("open paint", "check email in gmail",
                "open my book", "do not send anything"):
        assert problems(cmd) == [], cmd


def test_holdout_spec_hardening():
    import pc_holdout_tasks as holdout
    base = {"id": "H01", "commands": ["open paint"],
            "checks": [{"type": "stale_modal_absent"}]}
    assert holdout.validate_spec(
        {"tasks": [dict(base, timeout_s=10 ** 400)]})
    assert holdout.validate_spec(
        {"tasks": [dict(base, sensitve=True)]})
    assert holdout.validate_spec({"tasks": [dict(
        base, checks=[{"type": "file_exact", "path": "x",
                       "exact": ""}])]}) == []


def test_model_spec_url_and_windows_names():
    from friday.onboarding.models import ModelSpec, _spec_error

    def spec(**kw):
        data = dict(id="m", role="tts", filename="m.onnx",
                    url="https://example.com/m.onnx",
                    licence="MIT", pinned=True,
                    approx_bytes=10, exact_bytes=10,
                    sha256="0" * 64, hash_verified=True)
        data.update(kw)
        return ModelSpec(**data)
    assert _spec_error(spec()) == ""
    for kw in (dict(filename="CON.onnx"),
               dict(filename="m.onnx "),
               dict(filename="m.onnx."),
               dict(url="https://"),
               dict(url="https://user:pass@example.com/m"),
               dict(url="https://example.com/m?token=abc")):
        assert _spec_error(spec(**kw)), kw


def test_web_agent_ok_contradiction_and_shot_shape():
    from friday.capabilities.web_agent import _ok, _shot_usable
    assert _ok({"ok": True, "settle_error": "x"}) is True
    assert _ok({"ok": True, "error": "boom"}) is False
    assert _ok({"ok": True, "status": "pending"}) is False
    assert _ok({"ok": True, "http_status": 404}) is False

    class _Shot:
        image = type("I", (), {"size": None})()
        width = None
        height = None
    assert _shot_usable(_Shot()) is False


def test_bridge_multi_app_simple_lane_refuses():
    from friday.bridge import FridayBridge
    bridge = object.__new__(FridayBridge)
    bridge._settings_provider = None
    bridge._settings_snapshot = None
    out = bridge._dispatch_to_automation(
        "open paint and calculator", None)
    assert out.startswith("Not executed: multiple apps")
    out = bridge._dispatch_to_automation(
        "open settings in chrome", None)
    assert out.startswith("Not executed: multiple apps")


def test_video_verify_requested_checks_never_vanish(tmp_path):
    import json

    from friday.motor.video_verify import (
        ExportExpectation, verify_export)
    path = tmp_path / "v.mp4"
    path.write_bytes(b"x" * 20000)

    def runner(argv):
        return 0, json.dumps({
            "format": {"duration": "5"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264",
                 "width": 1920, "height": 1080,
                 "avg_frame_rate": "30/1"},
                {"codec_type": "audio", "codec_name": "aac"}]}), ""
    kw = dict(runner=runner, which=lambda name: "/bin/" + name)
    assert verify_export(
        path, ExportExpectation(width=1920), **kw)["ok"] is True
    assert verify_export(
        path, ExportExpectation(height=1080), **kw)["ok"] is True
    assert verify_export(
        path, ExportExpectation(expect_text="HELLO"),
        **kw)["ok"] is False
    assert verify_export(
        path, ExportExpectation(expect_text="HELLO",
                                ocr_text="say hello there"),
        **kw)["ok"] is True
    assert verify_export(
        path, ExportExpectation(forbidden_colours=["red"]),
        **kw)["ok"] is False
