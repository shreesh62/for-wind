"""Scriptscap51 holdouts: residual scripts/capabilities audit.

VM-only: fakes/static only, no network/browser/PC/installer/
PowerShell execution.
"""
import importlib.util
import json
import sys
import types
from pathlib import Path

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


def test_dry_run_truthy_and_padded_variants_block(monkeypatch):
    # "true"/"yes"/"on" are dry-run in the action lanes; a live
    # script or the web capability must not run live under them,
    # nor under BOM/zero-width padded spellings from an env file.
    import glob
    stale = []
    for pattern in ("scripts/**/*.py", "friday/capabilities/*.py"):
        for path in glob.glob(str(ROOT / pattern), recursive=True):
            if '.strip() == "1"' in Path(path).read_text(
                    encoding="utf-8"):
                stale.append(path)
    assert stale == [], stale
    for rel in ("scripts/install_autostart.ps1",
                "scripts/run_mock_and_tests.ps1",
                "scripts/setup_dev_env.ps1",
                "scripts/uninstall_autostart.ps1"):
        assert "true" in _read(rel), rel
    from friday.capabilities import web_search
    for value in ("true", "TRUE", "yes", "on", "\ufeff1",
                  "\u200b true \u200b"):
        monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
        monkeypatch.setenv("JARVIS_DRY_RUN", value)
        called = []
        out = web_search.http_search(
            "q", fetch=lambda *a, **k: called.append(1))
        assert out.ok is False and not called, value


def test_ssrf_metadata_embedded_and_special_hosts():
    from friday.capabilities.research import (
        ResearchResult, _landed_url_ok, _select_best_links)
    from friday.verification.evidence_law import (
        EvidenceArtifact, EvidenceKind)
    bad = [
        "https://metadata.google.com/computeMetadata/v1/",
        "https://127.0.0.1.nip.io/admin",
        "https://10-0-0-1.sslip.io/admin",
        "https://[::ffff:0:7f00:1]/",
        "https://[5f00::1]/",
        "https://[3fff::1]/",
        "https://[fec0::1]/",
        # Evidence-law source URLs judge the same hosts.
        "https://example.123/a",
        "https://example..com/a",
        "https://-example.com/a",
        "https://foo.home/a",
        "https://foo.corp/a",
        "https://example.com\\@127.0.0.1/",
    ]
    for url in bad:
        assert _landed_url_ok(url) is False, url
        assert _select_best_links([{"href": url}], 3) == [], url
        art = EvidenceArtifact(
            kind=EvidenceKind.SOURCE_URL, detail=url)
        assert art.is_real is False, url
    assert _landed_url_ok("https://example.com/a") is True
    assert _landed_url_ok("https://8.8.8.8/a") is True
    # Canonical duplicates: dot segments, doubled slashes,
    # percent-encoded unreserved chars and query order are the
    # same page, not two sources.
    for other in ("https://example.com//a",
                  "https://example.com/./a",
                  "https://example.com/x/../a",
                  "https://example.com/%61"):
        dup = ResearchResult(
            query="q", sources_read=2,
            source_urls=["https://example.com/a", other],
            gathered_text="real text")
        assert dup.success is False, other
    dup = ResearchResult(
        query="q", sources_read=2,
        source_urls=["https://example.com/a?b=1&a=2",
                     "https://example.com/a?a=2&b=1"],
        gathered_text="real text")
    assert dup.success is False


def test_licence_gate_punctuation_homoglyph_and_restrictive():
    from friday.abilities.registry import Ability, AbilityRegistry

    def register(licence):
        reg = AbilityRegistry.__new__(AbilityRegistry)
        reg.abilities = {}
        reg.register(Ability(
            "x1", "X", "p", licence, "files", "python",
            module="xmod", pinned="xmod==1.0"))

    for licence in (
            "MIT; G.P.L-3.0", "MIT; G P L 3", "MIT; G-P-L-3.0",
            "MIT; G/P/L", "MIT; G\u0420L-3.0",
            "MIT; personal use only", "MIT; internal use only",
            "MIT; evaluation only", "MIT; do not redistribute",
            "MIT; redistribution prohibited",
            "MIT; commercial licence required",
            "MIT; Server Side Public License", "MIT; BSL-1.1",
            "MIT; FSL-1.1", "MIT; CC BY/NC 4.0",
            "MIT; CommonsClause", "MIT; sourceavailable",
            "MIT-like licence", "almost MIT",
            "MIT; GPL never bundled, shipped in release",
            "MIT; AGPL checkpoints rejected; weights shipped"):
        with pytest.raises(ValueError):
            register(licence)
    for licence in (
            "MIT", "Apache-2.0", "BSD-3-Clause", "MPL-2.0",
            "LGPL-3.0", "MIT code; GPL builds never bundled",
            "LGPL core; GPL builds never bundled, build checked",
            "own code + free models"):
        register(licence)


def test_strict_verdicts_rc_aliases_and_explicit_failure():
    from friday.abilities import adapters
    for kwargs in ({"exit_code": 2}, {"code": 2},
                   {"return_code": "0"}, {"status": "failed"},
                   {"status": 500}, {"status_code": 503},
                   {"success": False}, {"errors": ["boom"]},
                   {"error": ["boom"]}):
        result = types.SimpleNamespace(ok=True, **kwargs)
        assert adapters._result_ok(result) is False, kwargs
    assert adapters._result_ok(types.SimpleNamespace(
        ok=True, returncode=0, status="ok",
        status_code=200)) is True
    # Benchmark runner: same contradictions beside ok=True.
    from friday.benchmarks.agent_desktop import (
        DesktopTask, run_benchmark)
    for extra in ({"status": "failed"}, {"returncode": 2},
                  {"exit_code": 1}, {"error": ["boom"]},
                  {"success": False}):
        outcome = {"ok": True, "evidence": "done", "steps": 1,
                   "foreground_disturbed": False, **extra}
        out = run_benchmark(
            [DesktopTask("t", "g")],
            lambda task, o=outcome: o)
        assert out["passed"] == 0, extra
    # Kernel runner legacy path: completed beside an error/rc
    # is not a pass; a mutated probe verdict fails, not raises.
    from scripts.kernel_validation.faults import (
        ProbeVerdict, register_probe)
    from scripts.kernel_validation.runner import ValidationRunner
    from scripts.kernel_validation.scenarios import (
        ValidationScenario)

    class Operator:
        def run(self, goal):
            return types.SimpleNamespace(
                completed=True, summary="done", error="boom",
                returncode=2)

    runner = ValidationRunner(lambda goal, **kw: Operator())
    scenario = ValidationScenario(
        id="s51", category="c", goal_text="g",
        requires_live=False)
    legacy, _kernel = runner.run_scenario(scenario)
    assert legacy.result == "fail"

    class Probe:
        probe_id = "probe51-mutated"

        def actuate(self, context):
            verdict = ProbeVerdict(
                self.probe_id, "pass", assertions=("seen",))
            object.__setattr__(verdict, "error", "boom")
            return verdict

    register_probe(Probe())
    probe_scenario = ValidationScenario(
        id="p51", category="c", goal_text="g",
        requires_live=False, probe_id="probe51-mutated")
    legacy, kernel = runner.run_scenario(probe_scenario)
    assert legacy.result == kernel.result == "fail"
    # Report: a mutated pass+error pair is not counted.
    from scripts.kernel_validation.evidence import (
        ValidationEvidence)
    from scripts.kernel_validation.report import summarize
    pair = [(
        ValidationEvidence("s", "legacy", "pass"),
        ValidationEvidence("s", "kernel", "pass"))]
    object.__setattr__(pair[0][1], "error", "boom")
    with pytest.raises(ValueError):
        summarize(pair)
    with pytest.raises(ValueError):
        summarize([(types.SimpleNamespace(
            scenario_id="s", path="legacy", result="pass",
            probe_id="", error=""),
            ValidationEvidence("s", "kernel", "pass"))])


def test_weak_keys_replaced_not_preserved():
    crazy = _read("scripts/crazy_smoke_test.py")
    assert 'setdefault("REMOTE_API_KEY"' not in crazy
    assert "len(set(" in crazy
    live = _read("scripts/kernel_validation/live_kernel_session.py")
    assert "len(set(" in live


def test_installer_lock_pin_and_requirement_honesty(
        monkeypatch, tmp_path):
    bi = _load("bi51", "scripts/build_installer.py")
    digest = "a" * 64
    for text in (
            f"pkg== --hash=sha256:{digest}\n",
            f"pkg==* --hash=sha256:{digest}\n",
            f"pkg===1.0 --hash=sha256:{digest}\n",
            f"pkg==1.0.* --hash=sha256:{digest}\n",
            f"pkg==1.0 -i https://evil.example "
            f"--hash=sha256:{digest}\n",
            f"pkg==1.0 --proxy https://evil.example "
            f"--hash=sha256:{digest}\n",
            f"pkg==1.0 \\\n    -ievil\n"
            f"    --hash=sha256:{digest}\n"):
        assert bi._lock_hash_errors(text) != [], text
    assert bi._lock_hash_errors(
        f"pkg==1.0 \\\n    --hash=sha256:{digest}\n") == []
    # PEP 503 spellings and inline index options are scanned.
    assert "edge-tts" in bi._requirement_names("edge.tts==1\n")
    assert "groq" in bi._requirement_names("groq\u200b==1\n")
    assert "__unscanned_requirement_line__" in \
        bi._requirement_names("-ihttps://evil.example\n")
    assert "__unscanned_requirement_line__" in \
        bi._requirement_names(
            "pkg==1 --extra-index-url https://evil.example\n")
    assert "__include__:requirements.txt" in \
        bi._requirement_names("-r ./requirements.txt\n")
    assert "__include__:requirements.txt" in \
        bi._requirement_names("--requirement=requirements.txt\n")
    # A pin beside a conflicting duplicate is not a clean pin;
    # a lock continuation backslash still counts as the pin.
    assert bi._pin_present(
        "playwright==1.66.0\nplaywright==9.9\n",
        "playwright==1.66") is False
    assert bi._pin_present(
        "dxcam==0.0.5 \\\n    --hash=sha256:" + digest + "\n",
        "dxcam==0.0.5") is True
    apache = "Apache License\nVersion 2.0, January 2004\n"
    assert bi._licence_problems(apache) == []
    assert bi._licence_problems(apache + "place-holder\n") != []
    assert bi._licence_problems(
        apache + "All rights reserved. Do not redistribute.\n") != []
    assert bi._licence_problems(
        apache + "GNU LESSER GENERAL PUBLIC LICENSE\n") != []
    # An owner-action marker buried in a hard problem does not
    # downgrade the whole problem to a warning.
    for rel in ("main.py", "packaging/jarvis-daemon.spec",
                "packaging/installer.nsi",
                "shell/src-tauri/tauri.conf.json",
                "shell/src-tauri/Cargo.toml", "shell/package.json",
                "shell/package-lock.json",
                "requirements-lock-windows.txt",
                "requirements-lock-linux.txt",
                "docs/release-signing.md", "SECURITY.md",
                "friday/ui/panel.html", "LICENSE", "NOTICE.md",
                "requirements.txt", "requirements-312.txt",
                "requirements-windows.txt", "requirements-dev.txt",
                "requirements-abilities.txt", "constraints.txt"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    (tmp_path / "LICENSE").write_text(apache, encoding="utf-8")
    (tmp_path / "shell/src-tauri/tauri.conf.json").write_text(
        json.dumps({"bundle": {"active": False}}), encoding="utf-8")
    # Windows-lock pins in comments prove nothing.
    (tmp_path / "requirements-lock-windows.txt").write_text(
        "# dxcam==0.0.5\n# windows-capture==1.5.0\n"
        "# opencv-python==5.0\n# pywin32==312\n", encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    fake = types.ModuleType("friday.shell.validate")
    fake.validate_shell_tree = lambda root: [
        "CSP disabled (Cargo.lock missing)"]
    monkeypatch.setitem(sys.modules, "friday.shell.validate", fake)
    manifest = bi.dry_run()
    checks = {c["check"]: c["ok"] for c in manifest["checks"]}
    assert checks["shell-config-valid"] is False
    assert checks["windows-lock:dxcam==0.0.5"] is False
    assert checks["windows-lock:opencv-python=="] is False
