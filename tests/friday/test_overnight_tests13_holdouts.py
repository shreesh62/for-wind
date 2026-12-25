"""Overnight tests13 literal shard: 681 onward, smallest first.

Batch1: screenshot_evidence 681, repairrouter31 681, resid_b 682,
voice28 682, api/dependencies 683 (3409 lines).
"""
import time
from pathlib import Path

import pytest

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
LONG = "hello world this is a long enough page text here ok"


# --- screenshot_evidence ---
def test_scope_bounds_and_future_capture_not_real():
    from friday.verification.screenshot_evidence import ScreenshotResult
    base = dict(path="x.png", size=10, captured=True,
                sha256="a" * 64, captured_at=1700000000.0)
    for scope in ("region:0,0,0,0", "monitor:0", "monitor:99",
                  "region:999999,0,99999,10", "region:0,0,16385,10"):
        assert ScreenshotResult(scope=scope, **base).is_real is False, scope
    assert ScreenshotResult(scope="monitor:64", **base).is_real is True
    assert ScreenshotResult(scope="region:-100,0,16384,10",
                            **base).is_real is True
    future = dict(base, captured_at=time.time() + 86400)
    assert ScreenshotResult(scope="full_screen", **future).is_real is False


@pytest.mark.parametrize("url", [
    "https://x.example/foo%2fcaptcha",
    "https://x.example/captcha;jsessionid=1",
    "https://x.example/verify.html",
    "https://x.example/captcha.",
    "https://x.example/a%5cchallenge",
])
def test_blocked_url_segment_spellings(url):
    from friday.verification.screenshot_evidence import blocked_reason
    assert blocked_reason(LONG, url), url
    # Innocent slugs stay clean.
    assert blocked_reason(
        LONG, "https://x.example/captcha-history") == ""
    assert blocked_reason(
        LONG, "https://x.example/verification-guide") == ""


def test_non_png_capture_is_not_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from friday.verification.screenshot_evidence import (
        capture_browser_screenshot, capture_screenshot)
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_TEMP_CAPTURE_DIR", str(tmp_path))
    shot = SimpleNamespace(save=lambda p: Path(p).write_bytes(b"not png"))
    out = capture_screenshot(label="x", screen_capture=SimpleNamespace(
        grab=lambda **kw: shot))
    assert out.captured is False and out.is_real is False
    assert list(tmp_path.glob("*.png")) == []

    class Browser:
        available = True

        def screenshot_image(self):
            return SimpleNamespace(
                image=SimpleNamespace(
                    save=lambda p: Path(p).write_bytes(b"jpeg-ish")))

    out = capture_browser_screenshot(Browser(), label="x")
    assert out.captured is False and out.is_real is False
    assert list(tmp_path.glob("*.png")) == []


def test_capture_label_secret_redacted(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from friday.verification.screenshot_evidence import capture_screenshot
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_TEMP_CAPTURE_DIR", str(tmp_path))
    secret = "nvapi-" + "A" * 24
    shot = SimpleNamespace(save=lambda p: Path(p).write_bytes(PNG))
    out = capture_screenshot(
        label=f"after {secret}", screen_capture=SimpleNamespace(
            grab=lambda **kw: shot))
    assert secret not in out.label
    assert secret not in out.path


def test_file_sha256_refuses_non_regular(tmp_path):
    from friday.verification.screenshot_evidence import file_sha256
    assert file_sha256(tmp_path) == ""
    assert file_sha256(tmp_path / "missing.png") == ""
    f = tmp_path / "a.png"
    f.write_bytes(PNG)
    assert len(file_sha256(f)) == 64


# --- dependencies ---
@pytest.mark.parametrize("key", [
    "userPass", "p455word", "t0ken", "s3cret", "database_url",
    "connectionString", "dsn", "pass_word",
])
def test_secret_key_name_spellings(key):
    from friday.api.dependencies import secret_key_name
    assert secret_key_name(key) is True, key
    for innocent in ("keyboard", "author", "pinned",
                     "verification_status"):
        assert secret_key_name(innocent) is False, innocent


@pytest.mark.parametrize("raw", [
    "xxxxnvapi-" + "A" * 24, "xxxxAIza" + "B" * 35,
    "xxxxhf_" + "c" * 30, "xxxxglpat-" + "d" * 20,
    "xxxxnpm_" + "e" * 30, "xxxxya29." + "f" * 24,
])
def test_glued_secret_masks(raw):
    from friday.api.dependencies import (
        json_safe_bounded, mask_glued_secrets, redact_text_bounded)
    assert raw[4:] not in mask_glued_secrets(raw)
    assert raw[4:] not in redact_text_bounded(raw)
    assert raw[4:] not in str(json_safe_bounded({raw: "v"}))


def test_auth_limiter_bool_clock_and_int_key():
    from friday.api.dependencies import AuthFailureLimiter, _key_matches
    lim = AuthFailureLimiter(clock=lambda: True)
    assert lim._now() > 1_000_000_000  # not epoch+1
    assert _key_matches(12345, "12345") is False
    assert _key_matches("12345", "12345") is True


# --- resid_b classifier misses ---
@pytest.mark.parametrize("text", [
    "ghar ki chaabi kahan rakhi hai", "photos dikhao kal wale",
    "doctor ne kya kaha tha", "wallet kahan rakha hai",
    "files dikhao downloads wali",
])
def test_personal_misses_now_personal(text):
    from friday.conversation.answers import is_personal_question
    assert is_personal_question(text), text
    for public in ("chaabi kaise banau", "how to copy a key",
                   "wallet kaise choose karu"):
        assert not is_personal_question(public), public


def test_ssrf_more_spellings_refused():
    from friday.safety.web_fetch import SSRFRefusal, pinned_fetch

    def res(h, p, proto=0):
        raise AssertionError("dns must not run for literals")

    for url in ("http://0x7f.1/", "http://[::ffff:7f00:1]/",
                "http://2852039166/", "http://0177.0.0.01/"):
        with pytest.raises(SSRFRefusal):
            pinned_fetch("GET", url, resolver=res)


# --- voice28 / repairrouter31 exactness ---
def test_spoken_more_secret_shapes():
    from friday.voice.interfaces import verbalize_for_speech
    for text, leak in [
            ("card 4111-1111-1111-1111 hai", "4111"),
            ("aadhaar 1234 5678 9012 hai", "5678"),
            ("open https://x.example/reset?token=abcdef123456",
             "abcdef")]:
        assert leak not in verbalize_for_speech(text)


def test_repair_path_spellings_rejected():
    from friday.repair.core import PatchProposal
    for files in ({"friday/../tests/a.py": "x"},
                  {"friday/mod.py::$DATA": "x"},
                  {"friday/mod.py.": "x"},
                  {"friday//mod.py": "x", "friday/mod.py": "y"}):
        assert PatchProposal(files).validate(), files


# Batch2: panel_downloads_doctor 686, core 687,
# hard_tasks_signin 687, chrome_launcher 692, profile/store 694
# (3446 lines; cumulative 6855).
def test_core_status_spellings_dict_and_object():
    from friday.core import _explicit_failure

    class R:
        pass

    for status in ("failed: x", "partial-success", "timed-out",
                   "failed_retry", "error-500"):
        r = R()
        r.ok, r.status = True, status
        assert _explicit_failure(r) is True, status
        assert _explicit_failure(
            {"ok": True, "status": status}) is True, status
    r = R()
    r.ok = lambda: False
    assert _explicit_failure(r) is True
    r.ok = lambda: True
    assert _explicit_failure(r) is False
    assert _explicit_failure({"ok": True, "status": "done"}) is False


def test_launch_result_contradictions_not_ok():
    from friday.actions.chrome_launcher import LaunchResult
    assert LaunchResult(ok=True).ok is False          # no endpoint
    assert LaunchResult(ok=True, port=9222, launched=True,
                        already_running=True).ok is False
    assert LaunchResult(ok=True, port=9222,
                        used_dedicated_profile=True,
                        profile_mode="primary").ok is False
    assert LaunchResult(ok=True, port=9222).ok is True


def test_store_strip_secrets_shared_spellings():
    from friday.profile.store import _strip_secrets, dumps_toml
    out = _strip_secrets({
        "userPass": "hunter2", "p455word": "x",
        "database_url": "postgres://u:p@h/db",
        "note": "xxxxnvapi-" + "A" * 24, "theme": "dark"})
    assert "userPass" not in out and "p455word" not in out
    assert "database_url" not in out
    assert "nvapi-" not in out["note"]
    assert out["theme"] == "dark"
    # Non-string keys in array-of-tables must not crash writer.
    assert "1" in dumps_toml({"a": [{1: "x"}]})


def test_doctor_green_needs_saved_and_voice_flags_typed():
    from friday.hardening.doctor import doctor_report

    def names(rep):
        return {c["name"]: c["status"] for c in rep["checks"]}

    for saved in ("false", False, None, 1):
        rep = doctor_report(
            auth_enabled=True, toggles={},
            providers=[{"id": "x", "needs_key": True,
                        "key": {"state": "green", "saved": saved}}])
        assert names(rep)["providers"] == "warn", saved
    rep = doctor_report(
        auth_enabled=True, toggles={},
        voice_models=[{"id": "m", "status": "installed",
                       "hash_verified": "false"}])
    assert names(rep)["voice_models"] == "warn"


def test_downloader_consent_and_filename_exact(tmp_path):
    import hashlib
    from friday.onboarding import ModelDownloader, ModelSpec
    data = b"x" * 1000
    sha = hashlib.sha256(data).hexdigest()

    def spec(**kw):
        base = dict(id="t", role="wake", filename="m.onnx",
                    url="https://example.invalid/m.onnx",
                    licence="MIT", approx_bytes=len(data),
                    exact_bytes=len(data), sha256=sha,
                    hash_verified=True, pinned=True)
        base.update(kw)
        return ModelSpec(**base)

    calls = []
    dl = ModelDownloader(
        tmp_path, opener=lambda u, h: calls.append(u) or (200, {}, [data]))
    for consent in ("false", 1, "yes", None):
        assert dl.download(spec(), consent=consent).status == \
            "needs_consent"
    assert calls == []
    for fn in ("../evil.onnx", "/tmp/evil.onnx", "sub/m.onnx", ""):
        assert dl.download(spec(filename=fn),
                           consent=True).status == "error", fn


# Batch3: browser28 694, fix91 696, overlay31 697,
# motor/drawing 700, overlay/harness 705
# (3492 lines; cumulative 10347).
def test_drawing_points_stay_on_canvas():
    from friday.motor.drawing import (
        drawing_plan, freehand_stroke, heart_stroke,
        polygon_stroke, rect_stroke, smiley_strokes,
        star_stroke, text_strokes)
    from friday.motor.plan import MotorRefusal
    for fn in (lambda: rect_stroke(-5, -5, 20, 20),
               lambda: heart_stroke((0.5, 0.5), 10),
               lambda: smiley_strokes(radius=10),
               lambda: freehand_stroke([(0, 0), (5, 5)]),
               lambda: polygon_stroke([(0, 0), (1, 1)]),
               lambda: star_stroke((0.5, 0.5), 0.1, 0.5),
               lambda: text_strokes("HI", origin=(0.96, 0.5)),
               lambda: freehand_stroke(
                   [(0, 0), (0.5, 0.5)], smooth=-1)):
        with pytest.raises(MotorRefusal):
            fn()
    # Every built-in subject still fits the canvas.
    for subject in ("house", "smiley", "house and smiley",
                    "star", "heart", "circle", "rectangle",
                    "triangle", "sun", "cloud", "tree",
                    "flower", "butterfly", "boat", "fish",
                    "sun and cloud", "house and star"):
        plan = drawing_plan(subject, text="HI")
        for step in plan.steps:
            for x, y in step.stroke.points:
                assert -1e-9 <= x <= 1 + 1e-9, (subject, x, y)
                assert -1e-9 <= y <= 1 + 1e-9, (subject, x, y)


def test_harness_check_redacts_secret_detail():
    from friday.overlay.harness import Check
    check = Check()
    secret = "nvapi-" + "A" * 24
    check("x", False, f"failed with {secret}")
    assert secret not in check.rows[0]["detail"]
    assert check.rows[0]["ok"] is False


def test_executor_attempts_bracket_spoofs():
    from friday.human.executor import HumanOperator

    class Step:
        action, target, text, expect = "media", "pause", "", ""

    class Obs:
        title, elements = "", []

    def verify(text):
        return HumanOperator._verify_os_action(
            Step(), Obs(), Obs(), text)[0]

    assert verify(
        "evidence: playback paused: X (position frozen) "
        "[attempts: a] error: failed") is False
    assert verify(
        "evidence: [attempts: playback paused: X "
        "(position frozen)]") is False


# Batch4: brainrouter34 706, fixes40 710, crazy3 712,
# resid_d 718, reflection_layers 719
# (3565 lines; cumulative 13912).
def test_all_negated_clauses_are_noop_not_task():
    from friday.conversation.parser import parse
    p = parse("file delete mat karo, rename bhi mat karo")
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "negated_noop"
    p = parse("delete mat karo, rename karo")
    assert p.intent == "operator_task"
    assert "delete" not in p.slots.get("goal", "")


def test_sab_kuch_scoped_forget():
    from friday.conversation.parser import parse
    p = parse("sab kuch bhool jao unnati ke baare me")
    assert p.intent == "memory_forget"
    assert p.slots.get("everything") is False
    p = parse("sab kuch bhool jao")
    assert p.intent == "memory_forget"
    assert p.slots.get("everything") is True


def test_reflection_latch_only_after_emit_and_summaries():
    from types import SimpleNamespace
    from friday.cognition.reflection_layers import (
        LongTermReflector, SkillReflector)

    def ev(cap, env, err=0.1, ver=True):
        return SimpleNamespace(id=None, payload={
            "capability": cap, "environment": env,
            "prediction_error": err, "verified": ver,
            "calibration": 0.9})

    sk = SkillReflector(min_samples=2)
    for env in ("a", "b"):
        for _ in range(2):
            sk._on_reflection(ev("cap", env))
    summaries = sk.summaries()
    assert len(summaries) == 2, summaries
    assert all(v["sample_count"] == 2 for v in summaries.values())

    class Bus:
        def __init__(self):
            self.fail = True
            self.published = []

        def health(self):
            return {"tick": 1}

        def subscribe(self, *a):
            pass

        def publish_event(self, event):
            if self.fail:
                raise RuntimeError("bus down")
            self.published.append(event)

    bus = Bus()
    lt = LongTermReflector(min_samples=2, error_threshold=0.5)
    lt.attach(bus)
    lt.attach(bus)  # double-attach must not double-subscribe
    for _ in range(2):
        lt._on_reflection(ev("cap", "env", err=0.9, ver=False))
    assert bus.published == []
    bus.fail = False
    lt._on_reflection(ev("cap", "env", err=0.9, ver=False))
    assert len(bus.published) == 1  # retried after bus recovery


# Batch5: primitives_properties 721, pc_capcut 725, lanes 727,
# foreground_visibility 727, perception/browser 731
# (3631 lines; cumulative 17543).
def test_perception_total_element_cap():
    from types import SimpleNamespace
    from friday.perception.browser import BrowserPerception
    summary = {
        "elements": [{"tag": "button", "text": str(i)}
                     for i in range(2000)],
        "links": [{"text": f"l{i}", "href": "https://e.example/"}
                  for i in range(2000)],
        "inputs": [{"placeholder": str(i)} for i in range(2000)]}
    p = BrowserPerception(SimpleNamespace(
        get_browser_summary=lambda: summary))
    els = p.get_visible_elements()
    assert len(els) == 2000
    assert p.dropped_elements > 0
    assert p.last_error and "truncated" in p.last_error


def test_lane_forbidden_spellings_never_background():
    from friday.human.lanes import LaneRouter
    router = LaneRouter()
    for action in ("sendInput", "clipboardWrite",
                   "page.bringToFront", "uiaSetFocus",
                   "setForegroundWindow", "desktopSwitch",
                   "unknownThing"):
        decision = router.route(action)
        assert decision.lane == "foreground", action
        assert decision.status == "background_unavailable", action
