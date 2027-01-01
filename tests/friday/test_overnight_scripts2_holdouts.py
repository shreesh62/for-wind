"""Overnight scripts2 holdouts: script/config safety findings.

Fakes only: no browser, no network, no model calls, no PC.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --- (1) browser_kill: mode check before any navigate ---------------

def test_browser_kill_never_navigates_real_profile():
    from scripts.kernel_validation.probes.browser_kill import (
        BrowserKillProbe)
    from scripts.kernel_validation.faults import ProbeContext

    for mode in ("cdp_real_profile", "autoconnect_real_profile",
                 "launch_real_profile", "cdp_dedicated_fallback",
                 "cdp", None, "unknown-mode"):
        calls = []

        class FakeController:
            available = True
            last_error = None
            connection_mode = mode

            def navigate(self, url):
                calls.append(("navigate", url))
                return {"ok": True}

            def current_url(self):
                calls.append(("current_url",))
                return "https://example.invalid/"

        verdict = BrowserKillProbe().actuate(ProbeContext(
            scenario=None, operator_factory=None,
            browser_controller=FakeController(), workdir="."))
        assert verdict.result == "skipped", (mode, verdict)
        assert calls == [], (mode, calls)


def test_browser_kill_disposable_still_requires_attribution():
    from scripts.kernel_validation.probes.browser_kill import (
        BrowserKillProbe)
    from scripts.kernel_validation.faults import ProbeContext

    calls = []

    class FakeController:
        available = True
        last_error = None
        connection_mode = "launched_disposable"
        _playwright = None

        def navigate(self, url):
            calls.append(url)
            return {"ok": True}

        def current_url(self):
            return "about:blank"

    verdict = BrowserKillProbe().actuate(ProbeContext(
        scenario=None, operator_factory=None,
        browser_controller=FakeController(), workdir="."))
    # Disposable mode may navigate, but with no attributable driver
    # it must fail honestly rather than kill by name.
    assert calls == ["about:blank"]
    assert verdict.result == "fail"


# --- (2) real Chrome only -------------------------------------------

def test_runner_browser_always_require_real_chrome(monkeypatch):
    runner = _load("scripts2_runner",
                   "scripts/kernel_validation/runner.py")
    seen = {}

    class FakeController:
        connection_mode = "cdp_real_profile"
        last_error = None

        def __init__(self, **kwargs):
            seen.update(kwargs)

        def start(self):
            return True

    fake_mod = SimpleNamespace(BrowserController=FakeController)
    monkeypatch.setitem(
        sys.modules, "friday.actions.browser_controller", fake_mod)
    for argv in (["runner", "--browser"], ["runner", "--cdp"],
                 ["runner", "--browser", "--cdp"]):
        seen.clear()
        monkeypatch.setattr(sys, "argv", argv)
        assert runner._maybe_start_browser() is not None
        assert seen == {"require_real_chrome": True}, (argv, seen)
    monkeypatch.setattr(sys, "argv", ["runner"])
    assert runner._maybe_start_browser() is None
    src = (SCRIPTS / "kernel_validation/runner.py").read_text(encoding="utf-8")
    assert "fresh Chromium" not in src


def test_capability_target_browser_constrained(monkeypatch):
    bench = _load(
        "scripts2_capbench",
        "scripts/kernel_validation/run_capability_benchmarks.py")
    for argv, want in (
            (["b"], None),
            (["b", "--target-browser", "chrome"], "chrome"),
            (["b", "--target-browser=Google Chrome"], "chrome"),
            (["b", "--target-browser"], None),
            (["b", "--target-browser", "--only", "a"], None)):
        monkeypatch.setattr(sys, "argv", argv)
        assert bench._parse_target_browser() == want
    for argv in (["b", "--target-browser", "chromium"],
                 ["b", "--target-browser", "msedge"],
                 ["b", "--target-browser", "calc"],
                 ["b", "--target-browser=firefox"]):
        monkeypatch.setattr(sys, "argv", argv)
        try:
            bench._parse_target_browser()
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {argv}")
    # Direct callers are refused too, and nothing is launched.
    assert bench._build_desktop_controller_for_web("chromium") is None
    src = (SCRIPTS / "kernel_validation"
           / "run_capability_benchmarks.py").read_text(encoding="utf-8")
    assert "launch_app" not in src
    assert "force_dedicated" not in src


def test_probe_desktop_browser_refuses_non_chrome(monkeypatch):
    probe = _load(
        "scripts2_probe_desktop",
        "scripts/kernel_validation/probe_desktop_browser_live.py")
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    for argv in (["p", "chromium"], ["p", "firefox"], ["p", "calc"],
                 ["p", "chrome", "extra"]):
        monkeypatch.setattr(sys, "argv", argv)
        assert probe.main() == 2, argv
    src = (SCRIPTS / "kernel_validation"
           / "probe_desktop_browser_live.py").read_text(
        encoding="utf-8")
    assert "launch_app" not in src
    assert "force_dedicated" not in src


# --- (3) dead scripts: root insert + dry-run before friday ----------

_DEAD = ("launch_chrome_debug", "live_desktop_control",
         "live_multistep", "live_validate", "live_web_agent",
         "m0_demo", "m2_live_demo", "select_chrome_profile")


def _module_level_friday_imports(tree):
    out = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module \
                and (node.module == "friday"
                     or node.module.startswith("friday.")):
            out.append(node)
        if isinstance(node, ast.Import):
            out.extend(a for a in node.names
                       if a.name == "friday"
                       or a.name.startswith("friday."))
    return out


def test_scripts_importing_friday_have_file_derived_root():
    offenders = []
    # Runnable scripts only: scripts/*.py plus the
    # kernel_validation entry points with a __main__ guard.
    # Package modules (evidence/faults/probes) are imported,
    # never run directly, so they need no bootstrap.
    runnable = sorted(SCRIPTS.glob("*.py")) + [
        p for p in sorted((SCRIPTS / "kernel_validation").glob("*.py"))
        if "__main__" in p.read_text(encoding="utf-8")]
    for path in runnable:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        imports_friday = any(
            (isinstance(n, ast.ImportFrom) and n.module
             and (n.module == "friday"
                  or n.module.startswith("friday.")))
            or (isinstance(n, ast.Import) and any(
                a.name == "friday" or a.name.startswith("friday.")
                for a in n.names))
            for n in ast.walk(tree))
        if not imports_friday:
            continue
        # A __file__-derived root must be computed and inserted;
        # a cwd-relative "." insert is cwd-dependent and banned.
        if "__file__" not in src or "sys.path.insert" not in src:
            offenders.append(f"{path.name}: no __file__ root insert")
        if 'sys.path.insert(0, ".")' in src \
                or "sys.path.insert(0, '.')" in src:
            offenders.append(f"{path.name}: cwd-relative insert")
    assert offenders == []


def test_live_scripts_import_friday_only_after_dry_run():
    # Scripts whose main() aborts under dry-run must not import
    # friday (or dotenv) at module level: the abort has to work
    # even where friday/dotenv cannot import at all.
    exempt = {"hard_tasks_signin.py",  # forces dry-run itself
              "language_eval.py",      # offline default, live opt-in
              "bench_settle_helpers.py", "resource_benchmark.py"}
    offenders = []
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name in exempt:
            continue
        src = path.read_text(encoding="utf-8")
        if "FRIDAY_DRY_RUN" not in src:
            continue
        tree = ast.parse(src)
        if _module_level_friday_imports(tree):
            offenders.append(path.name)
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) \
                    and node.module == "dotenv":
                offenders.append(path.name + " (dotenv)")
    assert offenders == []


def test_dead_scripts_abort_under_dry_run_from_foreign_cwd(tmp_path):
    env = dict(os.environ, FRIDAY_DRY_RUN="1")
    for name in _DEAD:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / f"{name}.py")],
            cwd=tmp_path, env=env, capture_output=True, text=True,
            timeout=60, encoding="utf-8")
        assert proc.returncode == 2, (name, proc.stdout, proc.stderr)
        assert "abort" in proc.stdout.lower(), (name, proc.stdout)


# --- (4) language_eval explicit provider ----------------------------

def test_language_eval_provider_explicit_and_free_only():
    lang = _load("scripts2_language_eval", "scripts/language_eval.py")
    assert lang.resolve_models("nvidia") == (
        lang.EN_MODEL, lang.INDIC_MODEL)
    assert lang.resolve_models(
        "openrouter", "a/b:free", "c/d:free") == ("a/b:free", "c/d:free")
    for args in [("",), ("openrouter",), ("openrouter", "a/b"),
                 ("openrouter", "a/b:free", "c/d"),
                 ("openrouter", "a/b:free", ""),
                 ("nvidia", "a/b:free"), ("groq", "a/b:free", "c/d:free")]:
        try:
            lang.resolve_models(*args)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {args}")
    src = (SCRIPTS / "language_eval.py").read_text(encoding="utf-8")
    assert '"openrouter" in helper_path' not in src


def test_language_eval_live_refuses_before_loading_helper(tmp_path):
    lang = _load("scripts2_language_eval2", "scripts/language_eval.py")
    # Helper path contains "openrouter" but provider says nvidia
    # with a :free model: refused on provider/model grounds,
    # before the (nonexistent) helper is even loaded.
    assert lang.live(str(tmp_path / "openrouter_helper.py"),
                     provider="nvidia",
                     en_model="a/b:free") == 2
    assert lang.live(str(tmp_path / "plain.py"),
                     provider="openrouter") == 2
    assert lang.live(str(tmp_path / "plain.py")) == 2


# --- (6) --out redaction / atomic / symlink / type guards -----------

def test_write_text_atomic_redacts_and_refuses_symlink(tmp_path):
    for name, rel in (
            ("scripts2_lks", "scripts/kernel_validation/live_kernel_session.py"),
            ("scripts2_runner2", "scripts/kernel_validation/runner.py"),
            ("scripts2_lang3", "scripts/language_eval.py")):
        mod = _load(name, rel)
        out = tmp_path / f"{name}.md"
        mod._write_text_atomic(
            out, "report password: hunter2-fixture-secret end")
        text = out.read_text(encoding="utf-8")
        assert "hunter2-fixture-secret" not in text, name
        assert "redacted" in text, name
        target = tmp_path / f"{name}-target.md"
        target.write_text("original", encoding="utf-8")
        link = tmp_path / f"{name}-link.md"
        link.symlink_to(target)
        try:
            mod._write_text_atomic(link, "overwrite attempt")
        except OSError:
            pass
        else:
            raise AssertionError(f"{name} wrote through symlink")
        assert target.read_text(encoding="utf-8") == "original", name
        assert not list(tmp_path.glob(".report.*.tmp")), name


def test_live_kernel_render_and_events_type_guards(tmp_path):
    mod = _load("scripts2_lks2",
                "scripts/kernel_validation/live_kernel_session.py")
    store = tmp_path / "events.jsonl"
    store.write_text(
        '{"event_type": "goal.created"}\n'
        '["not", "a", "dict"]\n'
        '"a string"\n'
        '42\n'
        'not json\n'
        '{"event_type": "goal.completed"}\n', encoding="utf-8")
    events = mod._read_events(store)
    assert [e["event_type"] for e in events] == [
        "goal.created", "goal.completed"]
    report = mod._render(
        [{"goal": "g", "via_kernel": True, "ok": True},
         "junk-row", None, 42],
        ["not", "a", "dict"], store)
    assert "Routed via the kernel: **1/1**" in report
    assert mod._render(None, None, store)
    # --out followed by another flag is not a filename.
    argv = sys.argv
    try:
        sys.argv = ["x", "--out", "--goal", "y"]
        assert mod._parse_flag("out") is None
        sys.argv = ["x", "--out=--goal"]
        assert mod._parse_flag("out") is None
    finally:
        sys.argv = argv


# --- (8) CDP port strictness + identity -----------------------------

_CDP_SCRIPTS = ("launch_chrome_debug", "friday_browser_login",
                "live_multistep", "live_web_agent",
                "live_validate_hardening", "live_your_profile",
                "m2_live_demo")


def test_cdp_port_strict_parse(monkeypatch):
    for name in _CDP_SCRIPTS:
        mod = _load(f"scripts2_{name}", f"scripts/{name}.py")
        monkeypatch.delenv("CHROME_REMOTE_DEBUG_PORT", raising=False)
        assert mod._cdp_port() == 9222, name
        monkeypatch.setenv("CHROME_REMOTE_DEBUG_PORT", "9333")
        assert mod._cdp_port() == 9333, name
        for bad in ("", " 9333", "9333 ", "+9333", "9_333", "abc",
                    "80", "1023", "65536", "999999", "-9222",
                    "9222.0"):
            monkeypatch.setenv("CHROME_REMOTE_DEBUG_PORT", bad)
            try:
                mod._cdp_port()
            except ValueError:
                pass
            else:
                raise AssertionError(f"{name} accepted {bad!r}")


def test_no_bare_reachable_port_claims():
    # A reachable port is never claimed as Chrome/dedicated:
    # the dedicated scripts go through ensure_chrome_debug's
    # identity+provenance verification and check the label.
    for name in ("launch_chrome_debug", "friday_browser_login",
                 "live_multistep", "live_web_agent",
                 "live_validate_hardening"):
        src = (SCRIPTS / f"{name}.py").read_text(encoding="utf-8")
        assert "cdp_reachable(" not in src, name
        assert "ensure_chrome_debug" in src, name
        assert "used_dedicated_profile" in src, name
    m2 = (SCRIPTS / "m2_live_demo.py").read_text(encoding="utf-8")
    assert "verify_cdp_is_real_chrome" in m2
    assert "is_dedicated_fallback" in m2
    your = (SCRIPTS / "live_your_profile.py").read_text(encoding="utf-8")
    assert "is_real_chrome_profile" in your


# --- (5) build_installer --------------------------------------------

def test_build_installer_tool_resolution_and_artifact_freshness(
        tmp_path, monkeypatch):
    mod = _load("scripts2_build_installer", "scripts/build_installer.py")
    # Prod3-d: absolute-PATH resolution of a real file, not
    # shutil.which (cwd-first on Windows). On Windows the
    # PATHEXT spelling npm.cmd wins; on POSIX the exact
    # executable name does. A planted cwd npm never wins.
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("npm", "npm.cmd"):
        tool = tools / name
        tool.write_text("#!/bin/sh\n", encoding="utf-8")
        tool.chmod(0o755)
    planted = tmp_path / "npm"
    planted.write_text("#!/bin/sh\n", encoding="utf-8")
    planted.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "PATH", os.pathsep.join([".", str(tools)]))
    resolved = mod._resolve_tool("npm")
    assert resolved == str(
        tools / ("npm.cmd" if os.name == "nt" else "npm"))
    assert os.path.isabs(resolved)
    assert mod._resolve_tool("") is None
    assert mod._resolve_tool(None) is None
    artifact = tmp_path / "Jarvis.exe"
    assert mod._artifact_fresh(artifact, None) is False
    artifact.write_bytes(b"old")
    before = mod._artifact_stat(artifact)
    # Untouched stale artifact: not fresh, however recent.
    assert mod._artifact_fresh(artifact, before) is False
    artifact.write_bytes(b"new-build!")
    assert mod._artifact_fresh(artifact, before) is True
    empty = tmp_path / "empty.exe"
    empty.write_bytes(b"")
    assert mod._artifact_fresh(empty, None) is False


def test_build_installer_pip_guard_and_dry_run():
    mod = _load("scripts2_build_installer2", "scripts/build_installer.py")
    src = (SCRIPTS / "build_installer.py").read_text(encoding="utf-8")
    assert "shutil.which" in src
    assert "--install-deps-into-current-interpreter" in src
    # On this VM the real build refuses (not Windows) before
    # pip could touch the interpreter.
    result = mod.real_build()
    assert result["ok"] is False
    manifest = mod.dry_run()
    assert manifest["ok"] is True, [
        c for c in manifest["checks"] if not c["ok"]]


# --- (7) timeout stops the run ---------------------------------------

def test_capability_timeout_stops_domain_and_scores_nothing():
    import time as _time
    bench = _load(
        "scripts2_capbench2",
        "scripts/kernel_validation/run_capability_benchmarks.py")
    from friday.benchmarks.capability.domains import (
        CapabilityBenchmark)
    ran = []

    def execute(b):
        ran.append(b.id)
        _time.sleep(0.4)
        return object()

    benches = tuple(
        CapabilityBenchmark(
            id=f"web.{i}", domain="web_independence",
            goal_text="goal", required_evidence=(),
                requires_live=False)
        for i in range(3))
    score = bench.run_domain(
        "web_independence", benches, execute, timeout_s=0.05)
    assert score is None
    assert ran == ["web.0"]


def test_runner_timeout_stops_remaining_scenarios(monkeypatch):
    import time as _time
    runner = _load("scripts2_runner3",
                   "scripts/kernel_validation/runner.py")
    from scripts.kernel_validation.scenarios import (
        ValidationScenario)
    scenarios = [
        ValidationScenario("a.first", "research", "goal a"),
        ValidationScenario("b.second", "research", "goal b"),
    ]
    ran = []

    class FakeRunner:
        def __init__(self, factory, browser_controller=None):
            pass

        def run_scenario(self, scenario):
            ran.append(scenario.id)
            _time.sleep(1.3)
            raise AssertionError("should have timed out")

    monkeypatch.setattr(runner, "all_scenarios",
                        lambda: list(scenarios))
    monkeypatch.setattr(runner, "ValidationRunner", FakeRunner)
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setattr(sys, "argv",
                        ["runner", "--timeout", "1"])
    assert runner.main() == 1
    assert ran == ["a.first"]


# --- (9) hard_tasks / verify_semantic --------------------------------

def test_hard_tasks_evidence_dir_symlink_guard(tmp_path):
    mod = _load("scripts2_hard_tasks", "scripts/hard_tasks_signin.py")
    assert mod.EVIDENCE is None  # no import-time temp leak
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    try:
        mod._prepare_evidence_dir(str(link))
    except ValueError:
        pass
    else:
        raise AssertionError("symlinked evidence dir accepted")
    planted = tmp_path / "planted"
    planted.mkdir()
    (planted / "hard-tasks-evidence.json").symlink_to(
        tmp_path / "elsewhere.json")
    try:
        mod._prepare_evidence_dir(str(planted))
    except ValueError:
        pass
    else:
        raise AssertionError("planted symlink accepted")
    ok = mod._prepare_evidence_dir(str(tmp_path / "fresh"))
    assert ok.is_dir()
    src = (SCRIPTS / "hard_tasks_signin.py").read_text(encoding="utf-8")
    assert "--evidence-dir DIR \\\n      --fixture-chromium" in src
    assert "browser = None" in src and "pw = None" in src
    assert "shutil.rmtree(root, ignore_errors=True)" in src
    assert "shutil.rmtree(work, ignore_errors=True)" in src


def test_verify_semantic_profile_neutral():
    src = (SCRIPTS / "verify_semantic_memory.py").read_text(encoding="utf-8")
    assert "Shreesh" not in src
    assert "The user prefers DOM access" in src


# --- (10) config ------------------------------------------------------

def test_shell_config_updater_and_plugin_parity():
    import json as _json
    conf = _json.loads(
        (ROOT / "shell/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))
    pubkey = conf["plugins"]["updater"]["pubkey"]
    artifacts = conf["bundle"]["createUpdaterArtifacts"]
    if pubkey == "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY":
        assert artifacts is False
    else:
        assert artifacts is True
    pkg = _json.loads((ROOT / "shell/package.json").read_text(encoding="utf-8"))
    lock = _json.loads(
        (ROOT / "shell/package-lock.json").read_text(encoding="utf-8"))
    cargo = (ROOT / "shell/src-tauri/Cargo.toml").read_text(encoding="utf-8")
    deps = {**pkg.get("dependencies", {}),
            **pkg.get("devDependencies", {})}
    assert lock["packages"][""]["dependencies"] == \
        pkg["dependencies"]
    for js, rust in (("@tauri-apps/plugin-process",
                      "tauri-plugin-process"),
                     ("@tauri-apps/plugin-autostart",
                      "tauri-plugin-autostart"),
                     ("@tauri-apps/plugin-updater",
                      "tauri-plugin-updater")):
        assert (js in deps) == (rust in cargo), (js, rust)
        assert (f"node_modules/{js}" in lock["packages"]) == \
            (js in deps), js


def test_gitignore_signing_patterns():
    lines = {line.strip() for line in
             (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for pattern in ("*.pem", "*.key", "*.p12", "*.pfx"):
        assert pattern in lines, pattern
    assert any("signing" in line for line in lines)


def test_constraints_cover_every_direct_pin():
    import re as _re

    def pins(rel):
        out = {}
        for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            m = _re.match(r"([A-Za-z0-9_.-]+)==([^;\s]+)", line)
            if m:
                out[_re.sub(r"[-_.]+", "-", m.group(1).lower())] = \
                    m.group(2)
        return out

    constraints = pins("constraints.txt")
    for rel in ("requirements.txt", "requirements-windows.txt",
                "requirements-abilities.txt",
                "requirements-dev.txt"):
        for name, version in pins(rel).items():
            assert constraints.get(name) == version, (
                rel, name, version, constraints.get(name))


def test_installer_uninstall_guards_match_install():
    nsi = (ROOT / "packaging/installer.nsi").read_text(encoding="utf-8")
    assert '!insertmacro CheckInstDir ""' in nsi
    assert '!insertmacro CheckInstDir "un."' in nsi
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    assert "Call un.CheckInstDir" in uninstall
    assert "Call un.CheckNotRunning" in uninstall


def test_scenarios_count_matches_docstring():
    mod = _load("scripts2_scenarios",
                "scripts/kernel_validation/scenarios.py")
    assert len(mod.CATEGORIES) == 19
    assert len(set(mod.CATEGORIES)) == 19
    src = (SCRIPTS / "kernel_validation/scenarios.py").read_text(encoding="utf-8")
    assert "19 realistic goal categories" in src
    cats = {s.category for s in mod.all_scenarios()}
    assert cats <= set(mod.CATEGORIES)


def test_overlay_audit_null_bytes():
    mod = _load("scripts2_overlay", "scripts/overlay_staging_audit.py")
    assert mod.audit_source("x.py", "import os\x00\n")
    assert mod.audit_source("x\x00.py", "import os\n")
    assert mod.audit_source(
        "x.py", 'T = "import os\\x00\\ndef f(): pass"\n') is not None
    assert mod.audit_files(["/tmp/no\x00pe.py"])
    assert mod.audit_source("ok.py", "import os\n") == []


def test_make_latest_bounded_sig_and_naive_pub_date(tmp_path):
    mod = _load("scripts2_make_latest", "scripts/make_latest_json.py")
    sig = ("untrusted comment: signature from minisign secret key\n"
           + "A" * 88 + "\ntrusted comment: timestamp:1\n"
           + "B" * 88 + "\n")
    for bad_date in ("2026-01-01T00:00:00", "2026-01-01",
                     "not-a-date", 42):
        try:
            mod.build_manifest(
                version="0.2.0",
                url="https://example.com/Jarvis-Setup.exe",
                signature=sig, pub_date=bad_date)
        except ValueError as exc:
            assert "pub_date" in str(exc), (bad_date, exc)
        else:
            raise AssertionError(f"accepted pub_date {bad_date!r}")
    try:
        mod.build_manifest(
            version="0.2.0",
            url="https://example.com/Jarvis-Setup.exe",
            signature="A" * 20000,
            pub_date="2026-01-01T00:00:00Z")
    except ValueError as exc:
        assert "large" in str(exc)
    else:
        raise AssertionError("oversized signature accepted")
    big = tmp_path / "big.sig"
    big.write_bytes(b"A" * 70000)
    argv = sys.argv
    try:
        sys.argv = ["make_latest_json.py", "--version", "0.2.0",
                    "--url", "https://example.com/Jarvis-Setup.exe",
                    "--sig-file", str(big),
                    "--out", str(tmp_path / "latest.json")]
        assert mod.main() == 1
        assert not (tmp_path / "latest.json").exists()
    finally:
        sys.argv = argv


def test_run_mock_ps1_polls_and_checks_port():
    ps1 = (SCRIPTS / "run_mock_and_tests.ps1").read_text(encoding="utf-8")
    assert "Start-Sleep -Seconds 2" not in ps1
    assert "Get-NetTCPConnection" in ps1
    assert "Invoke-WebRequest" in ps1
    assert "$pytestExit = 1" in ps1


def test_perf_bench_forces_dry_run():
    src = (SCRIPTS / "perf_hotpath_bench.py").read_text(encoding="utf-8")
    assert 'os.environ["FRIDAY_DRY_RUN"] = "1"' in src
    assert 'setdefault("FRIDAY_DRY_RUN"' not in src
    assert 'setdefault("JARVIS_ENV_FILE"' not in src


def test_crazy_smoke_browser_finally_and_dict_guards():
    src = (SCRIPTS / "crazy_smoke_test.py").read_text(encoding="utf-8")
    assert "browser_ref" in src
    assert "finally:" in src.split("def main():", 1)[1]
    for guard in ("isinstance(nav, dict)", "isinstance(obs, dict)",
                  "isinstance(fill_result, dict)",
                  "isinstance(press_result, dict)",
                  "isinstance(scroll_result, dict)",
                  "isinstance(text, str)"):
        assert guard in src, guard
