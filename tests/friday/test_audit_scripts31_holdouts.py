"""Scripts31 holdouts: packaging/installer/cloudflare/scripts honesty.

Static assertions for PowerShell/NSIS/JS/live scripts (never executed
here) plus unit tests for importable helpers. No network, no PC, no
installer execution. Unseen variations: comment-only pins, a pin
masked by another pin's hashes, weak/BOM/quoted keys, string booleans,
real-profile browser-kill modes, stale probe stores, taskkill-by-name.
"""
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

import os

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --- build_installer -------------------------------------------------

def test_build_installer_strict_bool_and_distribution_gate():
    bi = _load("bi31", "scripts/build_installer.py")
    with pytest.raises(TypeError, match="for_distribution must be a bool"):
        bi.dry_run(for_distribution="false")
    with pytest.raises(TypeError, match="strict_release must be a bool"):
        bi.dry_run(strict_release=1)
    local = bi.dry_run()
    assert local["ok"] is True
    assert len(local["warnings"]) == 5  # +tzdata lock gap
    assert local["warnings"][0].startswith("GPL-3.0-or-later")
    assert local["warnings"][3].startswith("Cargo.lock missing")
    assert all(c["ok"] is True for c in local["checks"])
    # 100 = 98 + exists:README.md (run71: NSIS ships
    # README.md, previously neither existence-checked
    # nor hashed) + installer-nsi:declared-files
    # (run71: active File/ReserveFile lines must be
    # exactly the declared payload, each once)
    # Windows adds platform checks of its own (run72);
    # the count is exact off Windows, a floor on it,
    # with the named gates asserted either way below.
    if os.name == "nt":
        assert len(local["checks"]) >= 100
    else:
        assert len(local["checks"]) == 100
    _names = {c["check"] for c in local["checks"]}
    assert "exists:README.md" in _names
    assert "installer-nsi:declared-files" in _names
    dist = bi.dry_run(for_distribution=True)
    # Unsigned + placeholder updater + GPL must fail distribution,
    # not merely warn, and distribution_ok must say so.
    assert dist["ok"] is False
    assert dist["distribution_ok"] is False
    checks = {c["check"]: c["ok"] for c in dist["checks"]}
    assert checks["distribution-ready"] is False
    assert checks["gpl-distribution-gate"] is False
    assert [c for c, ok in checks.items() if ok is not True] == [
        "gpl-distribution-gate", "distribution-ready"]


def test_build_installer_lock_hashes_are_per_pin():
    bi = _load("bi31b", "scripts/build_installer.py")
    h = "a" * 64
    good = f"one==1.0 \\\n    --hash=sha256:{h}\ntwo==2.0 \\\n    --hash=sha256:{h}\n"
    assert bi._lock_hash_errors(good) == []
    # Second pin unhashed, masked by first pin's two hashes.
    masked = (f"one==1.0 \\\n    --hash=sha256:{h} \\\n"
              f"    --hash=sha256:{h}\ntwo==2.0\n")
    assert bi._lock_hash_errors(masked) == [
        "two: no --hash=sha256 pin"]
    assert bi._lock_hash_errors(
        "one==1.0 \\\n    --hash=sha256:xyz\n") == [
        "one: invalid hash 'sha256:xyz'",
        "one: no --hash=sha256 pin"]
    assert bi._lock_hash_errors(
        "one @ https://example.invalid/x.whl\n") == [
        "unhashable lock line: "
        "'one @ https://example.invalid/x.whl'"]
    assert bi._lock_hash_errors(
        "-e git+https://example.invalid/r\n") == [
        "unhashable lock line: "
        "'-e git+https://example.invalid/r'"]
    assert bi._lock_hash_errors("# only a comment\n") == [
        "lockfile contains no pinned requirements"]


def test_build_installer_pins_and_forbidden_ignore_comments():
    bi = _load("bi31c", "scripts/build_installer.py")
    assert bi._requirement_names("# groq is forbidden\nhttpx==0.25.2\n") == {"httpx"}
    assert bi._pin_present("# playwright==1.66\n", "playwright==1.66") is False
    assert bi._pin_present("playwright==1.660\n", "playwright==1.66") is False
    assert bi._pin_present("playwright==1.66.0\n", "playwright==1.66") is True


def test_build_installer_real_build_and_cli_semantics():
    src = _read("scripts/build_installer.py")
    # Missing tool / missing output must be a typed failure, and the
    # hashed-lock install step the manifest promises must actually run.
    assert "FileNotFoundError" in src and "TimeoutExpired" in src
    assert "--require-hashes" in src.split("def real_build")[1]
    assert "Jarvis-Setup.exe" in src.split("def real_build")[1]
    # --strict-release alone must not silently become a dry run.
    assert "args.dry_run or args.strict_release" not in src
    assert "strict_release=args.strict_release" in src


def test_nsis_install_dir_confinement_and_spec_traceback():
    nsi = _read("packaging/installer.nsi")
    assert ".onVerifyInstDir" in nsi
    for guard in ("$WINDIR", "$PROGRAMFILES", "$PROFILE"):
        assert guard in nsi
    # Guard also runs in the install section (silent installs).
    install = nsi.split('Section "JARVIS"', 1)[1].split("SectionEnd")[0]
    assert "Call CheckInstDir" in install
    spec = _read("packaging/jarvis-daemon.spec")
    assert "disable_windowed_traceback=True" in spec
    pkg = json.loads(_read("shell/package.json"))
    assert pkg["scripts"]["build"] == "tauri build --no-bundle"


# --- first_run --------------------------------------------------------

def test_first_run_weak_bom_and_quoted_comment_keys(tmp_path):
    fr = _load("fr31", "packaging/first_run.py")
    assert fr._is_placeholder("a") is True
    assert fr._is_placeholder("smoke-test-key") is True
    assert fr._is_placeholder("password123456") is True
    assert fr._is_placeholder("xK9mQ2vLp7Rz4Nb8Ws3Td6Yh") is False
    text = '\ufeffREMOTE_API_KEY=' + '"real-key-value-123456" # panel\n'
    assert fr._env_value(text, "REMOTE_API_KEY") == "real-key-value-123456"
    env = tmp_path / ".env"
    env.write_text(text, encoding="utf-8")
    assert fr.prompt_keys(env, interactive=False) is True
    # Existing real key preserved, not overwritten due to BOM/quotes.
    assert env.read_text(encoding="utf-8").count(
        "real-key-value-123456") == 1
    with pytest.raises(TypeError, match="interactive must be a bool"):
        fr.prompt_keys(env, interactive="false")
    with pytest.raises(TypeError, match="interactive must be a bool"):
        fr.run_wizard(interactive=1)


def test_first_run_set_env_value_injection_and_port_parse(tmp_path):
    fr = _load("fr31b", "packaging/first_run.py")
    env = tmp_path / ".env"
    env.write_text("A=1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="single-line"):
        fr._set_env_value(env, "REMOTE_API_KEY", "x\nEVIL=1")
    with pytest.raises(ValueError, match="invalid env key"):
        fr._set_env_value(env, "BAD KEY", "value-1234567890")
    assert env.read_text(encoding="utf-8") == "A=1\n"
    assert fr._parse_port("") == 8801
    assert fr._parse_port("8802") == 8802
    for bad in ("0", "65536", "+8801", "88_01", " 8801x", "0x10"):
        with pytest.raises(ValueError, match="port"):
            fr._parse_port(bad)


# --- PowerShell -------------------------------------------------------

def test_powershell_setup_and_mock_propagate_failures():
    setup = _read("scripts/setup_dev_env.ps1")
    assert "$PSScriptRoot" in setup
    assert "$LASTEXITCODE" in setup
    assert setup.count("Invoke-Checked") == 5
    assert "throw" in setup
    mock = _read("scripts/run_mock_and_tests.ps1")
    assert "$PSScriptRoot" in mock
    assert "finally" in mock and "Stop-Process" in mock
    assert "exit $pytestExit" in mock
    assert "exit $LASTEXITCODE" not in mock


def test_powershell_autostart_quoting_venv_and_verify():
    ps1 = _read("scripts/install_autostart.ps1")
    assert ".venv312" in ps1
    assert "-PathType Leaf" in ps1
    # TEMP path with spaces must reach schtasks as one quoted argument.
    assert '`"$path`"' in ps1
    un = _read("scripts/uninstall_autostart.ps1")
    # Delete is verified by a second query; ambiguous query failure
    # is not reported as "not present" success.
    assert un.count("schtasks /Query") == 6  # 3 queries + 3 error messages
    assert "cannot find" in un.lower()
    assert "does not exist" in un.lower()


# --- Cloudflare worker ------------------------------------------------

def test_worker_bounded_body_strict_types_and_secret():
    js = _read("cloudflare-queue/worker.js")
    # Body is capped while reading, not after request.text().
    assert "request.text()" not in js
    assert "getReader" in js and "MAX_BODY_BYTES" in js
    assert "content-length" in js.lower()
    # Strict JSON types: no String()/Number() coercion of task fields.
    for coerced in ("String(body.goal", "String(body.kind",
                    "String(body.idempotency_key", "Number(body.expires_at",
                    "Number(body.version"):
        assert coerced not in js, coerced
    assert 'typeof body.goal !== "string"' in js
    # Canonical-field injection + placeholder/short secret refused.
    assert "A-Za-z0-9" in js  # device/nonce charset
    assert "REPLACE" in js and "length < 32" in js
    assert "no-store" in js
    # Cron must not claim preparation it did not do.
    assert "prepared in cloud" not in js


# --- kernel_validation values -----------------------------------------

def test_evidence_and_verdict_strict_validation():
    from scripts.kernel_validation.evidence import ValidationEvidence
    from scripts.kernel_validation.faults import ProbeVerdict, register_probe
    from scripts.kernel_validation.scenarios import ValidationScenario
    ok = ValidationEvidence("s", "kernel", "pass", latency_ms=1)
    assert ok.to_dict()["latency_ms"] == 1
    for kwargs in ({"result": "passed"}, {"path": "other"},
                   {"latency_ms": math.nan}, {"latency_ms": -1},
                   {"latency_ms": True}, {"event_types": "goal.created"},
                   {"assertions": "one"}, {"output": 3}):
        base = dict(scenario_id="s", path="kernel", result="pass")
        base.update(kwargs)
        with pytest.raises((TypeError, ValueError),
                           match="invalid|must be"):
            ValidationEvidence(**base)
    with pytest.raises((TypeError, ValueError), match="assertions"):
        ProbeVerdict("p", "pass", assertions="observed")
    with pytest.raises((TypeError, ValueError), match="assertions"):
        ProbeVerdict("p", "pass", assertions=("",))
    with pytest.raises((TypeError, ValueError), match="requires_live|bool"):
        ValidationScenario("i", "c", "goal", requires_live="false")
    class Bad:
        probe_id = 123
    with pytest.raises((TypeError, ValueError), match="probe"):
        register_probe(Bad())


def test_report_skipped_either_path_mismatch_and_markdown_escape():
    from scripts.kernel_validation.evidence import ValidationEvidence as VE
    from scripts.kernel_validation.report import render_markdown, summarize
    pairs = [(VE("a|b\nc", "legacy", "pass"),
              VE("a|b\nc", "kernel", "skipped"))]
    s = summarize(pairs)
    assert s["skipped"] == 1 and s["ran"] == 0 and s["parity_measured"] == 0
    md = render_markdown(pairs)
    assert "a|b\nc" not in md
    assert md.count("a\\|b") == 1
    with pytest.raises(ValueError, match="mismatch|scenario|pair"):
        summarize([(VE("x", "legacy", "pass"), VE("y", "kernel", "pass"))])
    with pytest.raises(ValueError, match="mismatch|path|pair|order"):
        summarize([(VE("x", "kernel", "pass"), VE("x", "legacy", "pass"))])


def test_runner_and_benchmark_exit_and_destructive_cleanup():
    runner = _read("scripts/kernel_validation/runner.py")
    assert "return 0\n\n\nif __name__" not in runner
    assert "all(" in runner.split("def main")[1]
    bench = _read("scripts/kernel_validation/run_capability_benchmarks.py")
    # Never taskkill by image name: that kills the user's own
    # pre-existing Notepad/Calculator with unsaved work.
    assert '"taskkill"' not in bench.lower()
    assert "verdict.passed is True" in bench
    assert "--record" in bench
    assert "every domain" in bench.lower()
    assert "all five" not in bench.lower()
    # Timeout parsing rejects NaN/inf/absurd instead of defaulting.
    assert "isfinite" in bench


def test_browser_kill_never_kills_real_profile_modes():
    src = _read("scripts/kernel_validation/probes/browser_kill.py")
    for mode in ("autoconnect_real_profile", "cdp_real_profile",
                 "launch_real_profile", "cdp_dedicated_fallback"):
        assert mode in src, mode
    assert 'mode == "cdp"' not in src
    # pid True/1 must never be treated as a driver pid.
    assert "isinstance(pid, bool)" in src
    assert "pid <= 1" in src


def test_probes_stale_store_and_tautology_guards():
    crash = _read("scripts/kernel_validation/probes/crash_restore.py")
    assert "already exists" in crash  # stale log must not count
    assert "goal_text" in crash and "restored" in crash
    assert "exit_code == 0" in crash
    assert "exit_code != 0" not in crash
    replay = _read("scripts/kernel_validation/probes/replay_checkpoint.py")
    assert "goal.completed" in replay
    assert "class _QuickOperator" in replay
    interrupt = _read("scripts/kernel_validation/probes/interrupt_resume.py")
    # No TypeError-retry double invocation; failed terminal is not pass.
    assert "inspect.signature" in interrupt
    assert "terminal =" in interrupt
    assert '"goal.failed"' not in \
        interrupt.split("terminal =")[1].split("\n")[0]
    confirm = _read("scripts/kernel_validation/probes/confirmation_gate.py")
    assert '"confirm"' in confirm
    assert "'confirm'" not in confirm


# --- diagnostic / live scripts -----------------------------------------

def test_overlay_audit_missing_and_template_variants(tmp_path):
    oa = _load("oa31", "scripts/overlay_staging_audit.py")
    errors = oa.audit_files([tmp_path / "missing.py", tmp_path])
    assert errors == [
        f"{tmp_path / 'missing.py'}: not a regular file",
        f"{tmp_path}: not a regular file"]
    bad = tmp_path / "bad.py"
    bad.write_bytes(b"x = '\xff'\n")
    bad_errors = oa.audit_files([bad])
    assert len(bad_errors) == 1
    assert bad_errors[0].startswith(f"{bad}: unreadable:")
    assert oa.audit_source("x.py", "f(a=1, a=2)\n") == [
        "x.py:1 SyntaxError: keyword argument repeated: a",
        "x.py:1 duplicate keyword argument: a"]
    # Single-line and f-string embedded templates with dup kwargs.
    assert oa.audit_source("x.py", 'T = "import os\\nf(a=1, a=2)"\n') == [
        "x.py:template@1:2 SyntaxError: keyword argument repeated: a",
        "x.py:template@1:2 duplicate keyword argument: a"]
    assert oa.audit_source("x.py", 'T = f"import os\\nf(a=1, a=2)"\n') == [
        "x.py:template@1:2 SyntaxError: keyword argument repeated: a",
        "x.py:template@1:2 duplicate keyword argument: a",
        "x.py:template@1:2 SyntaxError: keyword argument repeated: a",
        "x.py:template@1:2 duplicate keyword argument: a"]
    with pytest.raises(TypeError, match="templates must be a bool"):
        oa.audit_source("x.py", "x=1\n", templates="false")
    assert oa.audit_source("x.py", "x = '\x00'\n") == [
        "x.py:None SyntaxError: source code string cannot "
        "contain null bytes"]


def test_select_profile_bounds_and_unknown_args():
    src = _read("scripts/select_chrome_profile.py")
    assert "1 <= int(choice) <= len(profiles)" in src
    assert "idx < 0" not in src
    assert "unknown" in src.lower()


def test_live_scripts_do_not_force_dry_run_off_or_fake_pass():
    live = ["scripts/live_desktop_agent.py", "scripts/live_desktop_control.py",
            "scripts/live_multistep.py", "scripts/live_validate.py",
            "scripts/live_validate_hardening.py", "scripts/live_web_agent.py",
            "scripts/live_your_profile.py",
            "scripts/kernel_validation/probe_desktop_browser_live.py",
            "scripts/kernel_validation/probe_gather_urls.py",
            "scripts/kernel_validation/probe_operator_trace.py"]
    for rel in live:
        src = _read(rel)
        assert 'os.environ["FRIDAY_DRY_RUN"] = "0"' not in src, rel
        assert 'os.environ.pop("FRIDAY_DRY_RUN"' not in src, rel
        assert "FRIDAY_DRY_RUN" in src, rel  # explicit guard remains
    # Verdicts include the observed landing / saw checks.
    assert "landed" in _read("scripts/live_desktop_agent.py").split("ok =")[1]
    assert "saw_automation" in _read(
        "scripts/live_desktop_control.py").split("return 0 if")[1]


def test_diagnostic_scripts_exit_codes():
    for rel in ("scripts/m0_demo.py", "scripts/m2_live_demo.py",
                "scripts/verify_nvidia.py", "scripts/verify_semantic_memory.py",
                "scripts/kernel_validation/probe_gather_urls.py",
                "scripts/kernel_validation/probe_nvidia_models.py",
                "scripts/kernel_validation/probe_operator_trace.py",
                "scripts/kernel_validation/probe_router_selection.py",
                "scripts/kernel_validation/probe_desktop_browser_live.py",
                "scripts/kernel_validation/live_kernel_session.py"):
        src = _read(rel)
        # A bare unconditional success return is fabricated evidence.
        assert not re.search(r"\n    return 0\n", src), rel
    nvidia = _read("scripts/live_nvidia_test.py")
    assert 'if __name__ == "__main__":' in nvidia
    assert "read(65536" in nvidia
    lang = _read("scripts/language_eval.py")
    assert "data_collection" in \
        lang.split("body =")[1].split("}")[0]
    assert '"provider"' in lang
    assert "return 0\n" not in \
        lang.split("def live")[1].split("if __name__")[0]
    assert "keyword_ok" in lang.split("return")[-1]


def test_crazy_and_hard_task_honesty():
    crazy = _read("scripts/crazy_smoke_test.py")
    assert "smoke-test-key" not in crazy
    assert "passed >= total - 1" not in crazy
    assert "mode_correct" in crazy.split("passed =")[1]
    # Withheld row: HTTP 200 + not-ok payload + WITHHELD, and
    # the Chrome row needs every step + screenshot proof.
    assert 'd.get("ok") is not True' in crazy
    assert 'press_result.get("ok") is True' in crazy
    assert 'scroll_result.get("ok") is True' in crazy
    assert '"final_status", "ok": True' in crazy
    assert "else False" in crazy.split('"mode_correct"')[1][:120]
    hard = _read("scripts/hard_tasks_signin.py")
    assert 'os.environ["FRIDAY_DRY_RUN"] = "1"' in hard
    assert '"429" in json.dumps(call)' not in hard
    assert "reply_preview" not in hard
    assert "bool(ok)" not in hard.split("def check")[1].split("def done")[0]


def test_bench_and_icon_validation():
    perf = _read("scripts/perf_hotpath_bench.py")
    assert "timeout=" in perf.split("def cold_imports")[1].split("def ")[0]
    assert "status_code" in perf.split("def panel_benches")[1]
    assert "raise" in perf.split("def bench")[1].split("def ")[0]
    resource = _read("scripts/resource_benchmark.py")
    assert "is True and timeouts" in resource
    icon = _load("icon31", "shell/tools/make_icon.py")
    with pytest.raises((TypeError, ValueError)):
        icon.render(0)
    with pytest.raises((TypeError, ValueError)):
        icon.render(True)
    assert icon.main(["make_icon.py", "a", "b"]) == 2


def test_env_example_real_chrome_default():
    assert "FRIDAY_REQUIRE_REAL_CHROME=1" in _read(".env.example")
