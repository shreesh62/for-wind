"""Scriptscap35 holdouts: scripts/packaging/shell/capabilities residual.

VM-only: fakes/static only, no network/browser/PC/installer execution.
"""
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "sk-live-SECRETVALUE1234567890"


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --- dry-run refusal ---------------------------------------------------

def test_http_search_refuses_under_dry_run(monkeypatch):
    # A 200 with a non-text body is a provider error (unknown),
    # never a genuine empty result set.
    from friday.capabilities import web_search
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    resp = types.SimpleNamespace(status=200, text=12345)
    out = web_search.http_search(
        "q", fetch=lambda *a, **k: resp)
    assert out.ok is False
    assert "no results" not in out.error
    assert "not text" in out.error or "unparseable" in out.error


def test_live_scripts_refuse_under_dry_run(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("NVIDIA_API_KEY", "x" * 32)
    mod = _load("live_nvidia35", "scripts/live_nvidia_test.py")
    assert mod.main([]) == 2
    # Static: every live/write script gates on FRIDAY_DRY_RUN in main
    # (or the live entry) before its live call.
    for rel in (
            "scripts/friday_browser_login.py",
            "scripts/launch_chrome_debug.py",
            "scripts/m2_live_demo.py",
            "scripts/verify_nvidia.py",
            "scripts/verify_semantic_memory.py",
            "scripts/crazy_smoke_test.py",
            "scripts/select_chrome_profile.py",
            "scripts/kernel_validation/probe_nvidia_models.py",
            "scripts/kernel_validation/probe_router_selection.py",
            "packaging/first_run.py",
            "shell/tools/make_icon.py"):
        src = _read(rel)
        assert "FRIDAY_DRY_RUN" in src, rel
    lang = _read("scripts/language_eval.py")
    assert "FRIDAY_DRY_RUN" in lang.split("def live")[1]


def test_build_installer_real_build_refuses_dry_run(monkeypatch):
    bi = _load("bi35", "scripts/build_installer.py")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    out = bi.real_build()
    assert out["ok"] is False
    assert "dry" in out.get("detail", "").lower()
    src = _read("scripts/build_installer.py")
    # Stale artifact from a previous build is not this build's output.
    assert "st_mtime" in src.split("def real_build")[1]


def test_powershell_and_nsis_static_guards():
    for rel in ("scripts/install_autostart.ps1",
                "scripts/uninstall_autostart.ps1",
                "scripts/setup_dev_env.ps1",
                "scripts/run_mock_and_tests.ps1"):
        assert "FRIDAY_DRY_RUN" in _read(rel), rel
    install = _read("scripts/install_autostart.ps1")
    # Registered-command verification must not treat the path as a
    # wildcard pattern (* ? [ ] in a username/path).
    assert "-notlike" not in install
    nsis = _read("packaging/installer.nsi")
    uninstall = nsis.split('Section "Uninstall"')[1]
    # Uninstall runs the SAME CheckInstDir macro as install
    # (un. variant), so the guards live in the macro body.
    assert "Call un.CheckInstDir" in uninstall
    assert '!insertmacro CheckInstDir "un."' in nsis
    for guard in ("$APPDATA", "$LOCALAPPDATA", "$PROGRAMFILES",
                  "$SMPROGRAMS"):
        assert guard in nsis, guard


# --- capabilities ------------------------------------------------------

def test_web_search_clamp_timeout_huge_bool():
    from friday.capabilities.web_search import _clamp_timeout
    assert _clamp_timeout(10 ** 400) == 10.0
    assert _clamp_timeout(True) == 10.0
    assert _clamp_timeout("5") == 10.0


def test_gather_max_sources_zero_records_nothing(monkeypatch):
    from friday.capabilities import web_search
    from friday.verification.evidence_law import ExecutionEvidence
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    monkeypatch.setattr(web_search, "http_search", lambda *a, **k:
                        web_search.SearchOutcome(
                            hits=[web_search.SearchHit(
                                url="https://example.com/a",
                                snippet="real snippet", title="t")],
                            ok=True))
    ev = ExecutionEvidence()
    result = web_search.gather("q", ev, max_sources=0,
                               fetch=lambda *a, **k: None)
    assert result.sources_read == 0
    assert result.source_urls == []
    assert result.success is False


def test_research_select_refuses_encoded_loopback():
    from friday.capabilities.research import _select_best_links
    links = [{"href": u} for u in (
        "http://2130706433/admin", "http://0x7f000001/admin",
        "http://0177.0.0.1/admin", "http://127.1/admin",
        "https://example.com/ok")]
    assert _select_best_links(links, 5) == ["https://example.com/ok"]


def test_research_landed_url_credential_not_recorded():
    from friday.capabilities.research import research
    from friday.verification.evidence_law import ExecutionEvidence

    class Ctrl:
        available = True

        def search_web(self, q):
            return {"ok": True, "text": "results",
                    "links": [{"href": "https://example.com/a"}]}

        def current_url(self):
            return "https://example.com/search"

        def navigate(self, url):
            return {"ok": True,
                    "url": f"https://user:{SECRET}@127.0.0.1/admin"}

        def read_text(self, max_chars=2500):
            return "page body text"

    result = research("q", Ctrl(), ExecutionEvidence())
    assert SECRET not in " ".join(result.source_urls)
    assert SECRET not in result.gathered_text
    assert result.sources_read == 0


def test_verification_wall_encoded_and_spaced():
    from friday.capabilities.verification_wall import _url_is_wall

    class Ctrl:
        available = True

        def current_url(self):
            return "https://example.com/%63aptcha"

        def read_text(self, n=500):
            return "Please verify  you\nare human to continue"

    from friday.capabilities.verification_wall import _wall_state
    assert _url_is_wall("https://example.com/%63aptcha") is True
    assert _wall_state(Ctrl()) is True


def test_web_agent_no_password_value_or_typed_echo():
    src = _read("friday/capabilities/web_agent.py")
    # Fallback element label must never read an input's value.
    assert "el.value" not in src
    # Typed text / landed value are length-only in summaries/history.
    assert "decision.get('text','')[:30]" not in src
    assert "fr.get('landed','')" not in src


def test_desktop_agent_result_bounds_and_redacts():
    from friday.capabilities.desktop_agent import DesktopAgentResult
    r = DesktopAgentResult(
        goal="g", steps_taken=10 ** 30,
        history=[f"password={SECRET}"])
    assert r.steps_taken <= 100000
    assert SECRET not in " ".join(r.history)


# --- abilities ---------------------------------------------------------

def test_scanner_findings_secret_redacted_bounded(monkeypatch):
    from friday.abilities import adapters
    monkeypatch.setattr(adapters.shutil, "which",
                        lambda tool: "/usr/bin/" + tool)
    finding = {"RuleID": "generic", "Secret": SECRET,
               "Match": f"key={SECRET}", "blob": "x" * 50000}

    class Runner:
        def run(self, argv, timeout_s=300):
            return types.SimpleNamespace(
                ok=True, returncode=1, timed_out=False,
                truncated=False, stdout=json.dumps([finding]),
                stderr="", detail="")

    out = adapters.SecurityScannerAdapter("gitleaks").scan(
        Path("/tmp"), runner=Runner())
    blob = json.dumps(out)
    assert SECRET not in blob
    assert len(blob) < 20000


def test_ocr_truncation_and_corrupt_scores(monkeypatch, tmp_path):
    from friday.abilities import adapters
    img = tmp_path / "x.png"
    img.write_bytes(b"png")
    fake = types.ModuleType("rapidocr")

    class Engine:
        def __call__(self, path):
            return types.SimpleNamespace(
                txts=[f"line {i} abc" for i in range(1500)],
                scores="999")

    fake.RapidOCR = Engine
    monkeypatch.setitem(sys.modules, "rapidocr", fake)
    out = adapters.OcrAdapter().read(img)
    assert out["truncated"] is True
    assert out["ok"] is False
    # String scores are not per-char confidences.
    assert out["confidence"] is None


def test_xlsx_sheet_truncation_flagged(monkeypatch):
    from friday.abilities import adapters
    fake = types.ModuleType("openpyxl")

    class Sheet:
        title = "S"

        def iter_rows(self, values_only=True):
            yield ("a",)

    fake.load_workbook = lambda *a, **k: types.SimpleNamespace(
        worksheets=[Sheet() for _ in range(60)])
    monkeypatch.setitem(sys.modules, "openpyxl", fake)
    out = adapters.DocumentsAdapter()._xlsx_text(Path("x.xlsx"))
    assert out["truncated"] is True


def test_write_xlsx_formula_injection_escaped(monkeypatch, tmp_path):
    from friday.abilities import adapters
    fake = types.ModuleType("openpyxl")
    captured = {}

    class WS:
        title = ""

        def append(self, row):
            captured.setdefault("rows", []).append(list(row))

    class WB:
        active = WS()

        def save(self, path):
            Path(path).write_bytes(b"x")

    fake.Workbook = WB
    monkeypatch.setitem(sys.modules, "openpyxl", fake)
    adapters.OfficeWriteAdapter().write_xlsx(
        tmp_path / "x.xlsx", [["=cmd|' /C calc'!A0", "+2+2", "ok"]])
    row = captured["rows"][0]
    assert not row[0].startswith("=")
    assert not row[1].startswith("+")


def test_zoom_crop_huge_and_string_geometry():
    from friday.abilities.adapters import GroundingAdapter
    with pytest.raises(ValueError):
        GroundingAdapter.zoom_crop((10 ** 400, 0, 10, 10), (100, 100))
    with pytest.raises(ValueError):
        GroundingAdapter.zoom_crop("1234", (100, 100))


def test_query_csv_banned_function_variants():
    from friday.abilities.adapters import DataAdapter
    for sql in ("SELECT * FROM read_csv_auto('/etc/passwd')",
                "SELECT * FROM pragma_database_list()",
                "SELECT * FROM duckdb_databases()",
                'SELECT * FROM "secret.csv"',
                "SELECT * FROM/**/ 'secret.csv'",
                "SELECT * FROM data, 'secret.csv'"):
        with pytest.raises(ValueError):
            DataAdapter().query_csv(Path("x.csv"), sql)


def test_analyse_missing_id_not_deduped_and_ambiguous_file(tmp_path):
    from friday.abilities.adapters import _analyse_rows, chat_data_answer
    rows = [{"id": "", "amount": "10"}, {"id": "", "amount": "20"},
            {"amount": "30"}]
    facts = _analyse_rows(rows, ["id", "amount"])["facts"]
    assert facts["unique_rows"] == 3
    assert facts["total"] == 60
    for sub in ("a", "b"):
        d = tmp_path / sub
        d.mkdir()
        (d / "sales.csv").write_text(
            "id,amount,status\n1,10,completed\n", encoding="utf-8")
    out = chat_data_answer("total amount in sales.csv",
                           roots=[tmp_path])
    assert out["ok"] is False
    assert "ambiguous" in out["text"].lower() or \
        "multiple" in out["text"].lower()


def test_image_vision_truncated_and_engine_bounded(tmp_path):
    from friday.abilities.adapters import ImageUnderstandingAdapter
    img = tmp_path / "x.png"
    img.write_bytes(b"png")
    out = ImageUnderstandingAdapter().understand(
        img, vision=lambda p: {
            "ok": True, "text": "hello", "truncated": True,
            "engine": SECRET + "x" * 5000})
    assert out["truncated"] is True
    assert SECRET not in out["engine"]
    assert len(out["engine"]) <= 200


def test_media_probe_secret_and_truncation(monkeypatch):
    from friday.abilities import adapters
    monkeypatch.setattr(adapters.shutil, "which",
                        lambda tool: "/usr/bin/" + tool)
    data = {"format": {"tags": {"comment": SECRET}},
            "streams": [{"codec": "h264"}] * 150}

    class Runner:
        def run(self, argv, timeout_s=60):
            return types.SimpleNamespace(
                ok=True, returncode=0, timed_out=False,
                truncated=False, stdout=json.dumps(data),
                stderr="", detail="")

    out = adapters.MediaAdapter().probe(Path("x.mp4"), runner=Runner())
    assert SECRET not in json.dumps(out)
    assert out["truncated"] is True
    assert out["ok"] is False


def test_registry_gpl_and_rejected_basename_and_cache():
    from friday.abilities.registry import Ability, AbilityRegistry
    reg = AbilityRegistry()
    with pytest.raises(ValueError):
        reg.register(Ability(
            "gplthing", "GPL thing", "does x", "GPL-3.0-only",
            "files", "python", module="gplthing",
            pinned="gplthing==1.0"))
    with pytest.raises(ValueError):
        reg.register(Ability(
            "sneaky", "Sneaky", "does x", "MIT", "files",
            "external", binary="tools/groq.exe", pinned="x"))
    # Probe cache key must not truncate distinct long paths together.
    calls = []
    reg2 = AbilityRegistry(runner=lambda argv: (
        calls.append(argv[0]) or (0, "tool 1.2.3")))
    a = "/tmp/" + "a" * 600 + "/tool-one"
    b = "/tmp/" + "a" * 600 + "/tool-two"
    reg2._probe([a, "--version"])
    reg2._probe([b, "--version"])
    assert calls == [a, b]


def test_translation_detect_truncation_marked():
    from friday.abilities.adapters import TranslationAdapter
    out = TranslationAdapter().detect("hello " * 30000)
    assert out.get("truncated") is True


# --- shell validation ----------------------------------------------------

def _valid_conf():
    return json.loads(_read("shell/src-tauri/tauri.conf.json"))


def _with_pubkey(conf):
    import base64
    blob = base64.b64encode(b"Ed" + b"\x01" * 8 + b"\x02" * 32).decode()
    text = f"untrusted comment: minisign public key\n{blob}\n"
    conf["plugins"]["updater"]["pubkey"] = base64.b64encode(
        text.encode()).decode()
    return conf


def test_shell_csp_external_script_origins():
    from friday.shell.validate import validate_tauri_config
    base = _valid_conf()["app"]["security"]["csp"]
    for csp in (
            base.replace("script-src 'self'",
                         "script-src 'self' https://evil.example"),
            base.replace("default-src 'self'",
                         "default-src 'self' https://evil.example"),
            base + "; script-src-elem 'self' https://evil.example",
            base + "; object-src https://evil.example",
            base.replace("script-src 'self'",
                         "script-src " + " ".join(
                             ["'self'"] * 60 + ["https://evil.example"]))):
        conf = _with_pubkey(_valid_conf())
        conf["app"]["security"]["csp"] = csp
        assert validate_tauri_config(conf), csp


def test_shell_capabilities_and_windows_truncation():
    from friday.shell.validate import (
        validate_capabilities, validate_tauri_config)
    caps = {"panel.json": {
        "identifier": "panel", "windows": ["panel"],
        "permissions": ["core:window:allow-show"] * 250
        + ["fs:allow-read"]}}
    assert validate_capabilities(caps, {"panel", "orb"})
    conf = _with_pubkey(_valid_conf())
    conf["app"]["windows"].append(
        {"label": "extra", "url": "https://evil.example/",
         "visible": True})
    assert validate_tauri_config(conf)
    conf = _with_pubkey(_valid_conf())
    conf["bundle"]["active"] = "false"
    assert validate_tauri_config(conf)
    conf = _with_pubkey(_valid_conf())
    conf["bundle"]["resources"] = ["../../jarvis-daemon"]
    assert validate_tauri_config(conf)


def test_shell_latest_url_and_icon_symlink(tmp_path):
    from friday.shell.validate import (
        _validate_icons, validate_latest_json)
    import base64
    blob = base64.b64encode(b"Ed" + b"\x01" * 8 + b"\x03" * 64).decode()
    sig = base64.b64encode(
        f"untrusted comment: x\n{blob}\ntrusted comment: y\n{blob}\n"
        .encode()).decode()
    for url in (f"https://user:{SECRET}@example.com/x.zip",
                "https://example.com/REPLACE/x.zip",
                "https://sub.example.com/x.zip"):
        problems = validate_latest_json({
            "version": "1.0.0",
            "platforms": {"windows-x86_64": {
                "url": url, "signature": sig}}})
        assert problems, url
        assert SECRET not in " ".join(problems)
    # Icon symlink escaping the shell tree is not a real icon.
    root = tmp_path / "shell"
    icons = root / "src-tauri" / "icons"
    icons.mkdir(parents=True)
    outside = tmp_path / "outside.png"
    outside.write_bytes((ROOT / "shell/src-tauri/icons/32x32.png")
                        .read_bytes())
    (icons / "32x32.png").symlink_to(outside)
    conf = {"bundle": {"icon": ["icons/32x32.png"]}}
    assert _validate_icons(root, conf)


def test_bridge_and_frontend_static():
    bridge = _read("shell/src/bridge.js")
    # Path must stay under /api/panel; caller headers must not
    # override the panel key; key must be a string.
    assert ".." in bridge and "typeof key" in bridge
    assert bridge.index("options.headers") < bridge.index("x-api-key")
    orb = _read("shell/src/orb.html")
    assert "always_visible !== false" not in orb
    assert "KNOWN_STATES" in orb or "knownStates" in orb
    panel = _read("shell/src/panel.html")
    assert "catch" in panel.split("await killSwitch()")[1]


# --- packaging / installer helpers ---------------------------------------

def test_build_installer_forbidden_and_lock_variants():
    bi = _load("bi35b", "scripts/build_installer.py")
    assert "groq" in bi._requirement_names("groq\n")
    assert "groq" in bi._requirement_names(
        "groq @ https://example.invalid/groq.whl\n")
    h = "a" * 64
    assert bi._lock_hash_errors(
        f"one==1.0 --hash=sha256:{h} "
        "--extra-index-url https://evil.example/simple\n")


def test_first_run_weak_and_unsafe_env(tmp_path):
    fr = _load("first_run35", "packaging/first_run.py")
    for weak in ("12345678", "aaaaaaaa", "abcd1234", "qwerty123"):
        assert fr._is_placeholder(weak), weak
    env = tmp_path / ".env"
    env.write_text("REMOTE_API_KEY=old\n", encoding="utf-8")
    for bad in ("#comment", " leading", "trailing ", '"quoted"',
                "$HOME", "a#b"):
        with pytest.raises(ValueError):
            fr._set_env_value(env, "REMOTE_API_KEY", bad)


# --- kernel validation / benchmarks ---------------------------------------

def test_evidence_huge_latency_and_report_generator():
    from scripts.kernel_validation.evidence import ValidationEvidence
    with pytest.raises(ValueError):
        ValidationEvidence("s", "legacy", "pass",
                           latency_ms=10 ** 400)
    from scripts.kernel_validation.report import summarize
    pair = (ValidationEvidence("s", "legacy", "pass"),
            ValidationEvidence("s", "kernel", "pass"))
    assert summarize(iter([pair]))["both_pass"] == 1
    with pytest.raises(ValueError):
        summarize([pair, pair])


def test_runner_error_secret_redacted():
    from scripts.kernel_validation.runner import ValidationRunner
    from scripts.kernel_validation.scenarios import ValidationScenario

    class Op:
        def run(self, goal):
            raise RuntimeError(f"failed with {SECRET}")

    runner = ValidationRunner(lambda goal, **kw: Op())
    ev = runner._run_legacy(ValidationScenario(
        "s", "cat", "goal"))
    assert SECRET not in ev.error
    assert len(ev.error) <= 1000


def test_benchmark_scorecard_huge():
    from scripts.kernel_validation.run_capability_benchmarks import (
        build_scorecard)
    with pytest.raises(ValueError):
        build_scorecard({"browser": 0.5}, tolerance=10 ** 400)
    with pytest.raises(ValueError):
        build_scorecard({"browser": 10 ** 400})


def test_faults_register_requires_actuate():
    from scripts.kernel_validation import faults
    probe = types.SimpleNamespace(probe_id="x35-no-actuate")
    with pytest.raises((TypeError, ValueError)):
        faults.register_probe(probe)


def test_child_lifetime_exit_not_success():
    src = _read("scripts/kernel_validation/child.py")
    # Lifetime expiry without being killed is not success.
    assert "return 0" not in src
    assert "return 1" in src


def test_hard_and_crazy_strict_verdicts():
    hard = _read("scripts/hard_tasks_signin.py")
    assert 'bool(getattr(assessment, "escalate", True))' not in hard
    assert 'bool(getattr(verification, "ok", True))' not in hard
    crazy = _read("scripts/crazy_smoke_test.py")
    assert 'nav.get("ok") and fill_result.get("ok")' not in crazy


def test_select_m2_verify_strict_static():
    sel = _read("scripts/select_chrome_profile.py")
    assert "_persist" in sel and "get_configured_profile() ==" in sel
    m2 = _read("scripts/m2_live_demo.py")
    assert "is_real_chrome is True" in m2
    assert "connection_mode" in m2.split("ok =")[1]
    verify = _read("scripts/verify_nvidia.py")
    assert "provider" in verify.split("failures +=")[0].lower()
    assert 'response.provider' in verify
    assert "NVIDIA" in verify.split("TEST 1")[1]


def test_bench_exit_and_pct():
    bench = _read("scripts/bench_settle_helpers.py")
    assert "SystemExit(main())" in bench
    rb = _load("resource_bench35", "scripts/resource_benchmark.py")
    with pytest.raises((TypeError, ValueError)):
        rb._pct([1.0], float("nan"))
    with pytest.raises((TypeError, ValueError)):
        rb._pct([1.0], True)


def test_overlay_audit_string_paths():
    oa = _load("overlay_audit35", "scripts/overlay_staging_audit.py")
    errors = oa.audit_files("one.py")
    assert len(errors) == 1


# --- cloudflare worker -----------------------------------------------------

def test_worker_corrupt_payload_and_duplicate_terminal():
    src = _read("cloudflare-queue/worker.js")
    # Corrupt stored payload is marked, never silently {}-actionable.
    assert "payload_corrupt" in src
    # Duplicate of a terminal task is not a fresh queued success.
    assert "terminal" in src.split("if (existing)")[1]
    # Placeholder secret check is case-insensitive.
    assert "toLowerCase" in src.split("JARVIS_QUEUE_SECRET")[1][:400]
