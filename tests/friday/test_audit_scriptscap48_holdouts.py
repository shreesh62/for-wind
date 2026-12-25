"""Scriptscap48 holdouts: residual scripts/capabilities audit.

VM-only: fakes/static only, no network/browser/PC/installer/
PowerShell execution.
"""
import importlib.util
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


def test_dry_run_whitespace_and_real_models_refusal(monkeypatch):
    # A padded "1" from an env file is still dry-run everywhere a
    # live/write script guards on it.
    import glob
    guarded = []
    for pattern in ("scripts/**/*.py", "scripts/*.ps1",
                    "friday/capabilities/*.py"):
        for path in glob.glob(str(ROOT / pattern), recursive=True):
            text = Path(path).read_text(encoding="utf-8")
            if ('get("FRIDAY_DRY_RUN") == "1"' in text
                    or 'get("JARVIS_DRY_RUN") == "1"' in text
                    or 'get("FRIDAY_DRY_RUN", "0") == "1"' in text
                    or 'get("JARVIS_DRY_RUN", "0") == "1"' in text):
                guarded.append(path)
    assert guarded == [], guarded
    from friday.capabilities import web_search
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.setenv("JARVIS_DRY_RUN", " 1 ")
    called = []
    out = web_search.http_search(
        "q", fetch=lambda *a, **k: called.append(1))
    assert out.ok is False and called == []
    # The synthetic harness forces dry-run internally; a caller
    # dry-run must still refuse its real-model calls.
    hard = _read("scripts/hard_tasks_signin.py")
    assert "_CALLER_DRY_RUN" in hard
    assert "real-models refused" in hard


def test_ssrf_and_duplicate_source_variants(monkeypatch):
    from friday.capabilities.research import (
        ResearchResult, _landed_url_ok, _select_best_links)
    bad = [
        "https://[::a9fe:a9fe]/latest/meta-data/",
        "https://[::7f00:1]/",
        "https://foo.home.arpa/",
        "https://router.lan/",
        "https://instance-data/",
        "https://example..com/",
        "https://.example.com/",
        "https://-example.com/",
        "https://example-.com/",
        "https://example.123/",
    ]
    for url in bad:
        assert _landed_url_ok(url) is False, url
        assert _select_best_links([{"href": url}], 3) == [], url
    assert _landed_url_ok("https://example.com/a") is True
    assert _landed_url_ok("https://8.8.8.8/a") is True
    # Canonical duplicates are one source, however spelled.
    dup = ResearchResult(
        query="q", sources_read=2,
        source_urls=["https://example.com/a",
                     "https://EXAMPLE.com:443/a/#frag"],
        gathered_text="real text")
    assert dup.success is False
    # Gather must not fetch/count the same page twice.
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    from friday.capabilities import web_search
    from friday.verification.evidence_law import ExecutionEvidence
    fetched = []

    def fetch(method, url, **kw):
        fetched.append(url)
        if "duckduckgo" in url:
            return types.SimpleNamespace(
                status=200,
                text='<a class="result__a" '
                     'href="https://example.com/a">A</a>'
                     '<a class="result__a" '
                     'href="https://EXAMPLE.com/a/">A2</a>')
        return types.SimpleNamespace(
            status=200, text="<p>hello page</p>")

    result = web_search.gather(
        "q", ExecutionEvidence(), max_sources=3, fetch=fetch)
    assert result.sources_read == 1
    assert len(result.source_urls) == 1
    assert fetched.count("https://example.com/a") == 1


def test_licence_gate_unicode_unknown_and_negation():
    from friday.abilities.registry import Ability, AbilityRegistry

    def register(licence):
        reg = AbilityRegistry.__new__(AbilityRegistry)
        reg.abilities = {}
        reg.register(Ability(
            "x1", "X", "p", licence, "files", "python",
            module="xmod", pinned="xmod==1.0"))

    for licence in (
            "AGPL never mind", "banana licence", "unknown", "TBD",
            "CC BY SA 4.0", "CC-BY\u2011SA-4.0",
            "Commons-Clause", "source_available",
            "unknown-license", "MIT; not for commercial use",
            "\uff27\uff30\uff2c-3.0", "G\u0301PL-3.0",
            "GPL\u2060-3.0", "MIT; GPL never bundled but shipped",
            "EPL-2.0", "custom terms"):
        with pytest.raises(ValueError):
            register(licence)
    # Negated clauses and recognised clean licences still pass.
    for licence in (
            "MIT", "Apache-2.0", "BSD-3-Clause", "MPL-2.0",
            "MIT code; GPL builds never bundled",
            "LGPL core; GPL builds never bundled, build checked",
            "MIT weights v3 only; AGPL checkpoints rejected",
            "own code + free models"):
        register(licence)


def test_adapters_explicit_failure_beside_ok(monkeypatch, tmp_path):
    from friday.abilities import adapters
    # Runner rc contradiction / explicit error is not success.
    for kwargs in ({"returncode": 2}, {"returncode": 0.0},
                   {"error": "boom"}):
        result = types.SimpleNamespace(
            ok=True, timed_out=False, truncated=False, **kwargs)
        assert adapters._result_ok(result) is False, kwargs
    monkeypatch.setattr(adapters.shutil, "which",
                        lambda name: "/usr/bin/" + name)
    for stdout in ('{"results":[],"error":"boom"}',
                   '{"Results":[],"Errors":["x"]}',
                   '{"results":[],"truncated":true}',
                   '{"results":[]}' + " " * 2_000_001):
        runner = types.SimpleNamespace(run=lambda *a, **k: (
            types.SimpleNamespace(
                ok=True, stdout=stdout, stderr="", detail="",
                returncode=0, timed_out=False, truncated=False)))
        out = adapters.SecurityScannerAdapter("gitleaks").scan(
            tmp_path, runner=runner)
        assert out["ok"] is False, stdout[:60]
    runner = types.SimpleNamespace(run=lambda *a, **k: (
        types.SimpleNamespace(
            ok=True, stderr="", detail="", returncode=0,
            timed_out=False, truncated=False,
            stdout='{"format":{"format_name":"mp4"},'
                   '"streams":[{"codec_type":"video"}],'
                   '"error":"boom"}')))
    assert adapters.MediaAdapter().probe(
        tmp_path / "x.mp4", runner=runner)["ok"] is False
    # Vision ok beside an error/status is not evidence.
    img = tmp_path / "x.png"
    img.write_bytes(b"png")
    monkeypatch.setattr(
        adapters.OcrAdapter, "read",
        lambda self, path: {"ok": False, "text": "",
                            "lines": [], "confidence": None,
                            "warning": "no text"})
    out = adapters.ImageUnderstandingAdapter().understand(
        img, vision=lambda path: {
            "ok": True, "text": "hello world",
            "error": "boom", "status": 503})
    assert out["ok"] is False
    # OCR engine error beside lines/scores is corrupt, not clean.
    fake_rapid = types.SimpleNamespace(
        RapidOCR=lambda: (lambda path: types.SimpleNamespace(
            txts=["hello"], scores=[0.9], error="engine failed")))
    monkeypatch.setattr(adapters, "_require",
                        lambda *a, **k: fake_rapid)
    out = adapters.OcrAdapter().read(img)
    assert out["ok"] is False and out["warning"] != ""
    # Empty builtin document conversion is not a success.
    txt = tmp_path / "x.txt"
    txt.write_text("   \n", encoding="utf-8")
    monkeypatch.setattr(
        adapters, "_require",
        lambda *a, **k: (_ for _ in ()).throw(
            adapters.AbilityUnavailable("no markitdown")))
    assert adapters.DocumentsAdapter().convert(txt)["ok"] is False


def test_evidence_law_zero_source_and_contradictions():
    from friday.verification.evidence_law import (
        EvidenceArtifact, EvidenceKind, EvidenceVerifier,
        ExecutionEvidence, RequirementKind, RequirementVerdict)
    # Gathered text with zero source URLs does not satisfy gather.
    ev = ExecutionEvidence()
    ev.add_gathered_info("real gathered text from somewhere")
    verdict = EvidenceVerifier().verify_one(
        "research the topic", ev)
    assert verdict.satisfied is False
    # A private/credential source URL is not a real source.
    for url in ("http://127.0.0.1/admin",
                "https://user:pass@example.com/a",
                "https://[::a9fe:a9fe]/"):
        art = EvidenceArtifact(
            kind=EvidenceKind.SOURCE_URL, detail=url)
        assert art.is_real is False, url
    ev.add_source_url("https://example.com/a")
    assert EvidenceVerifier().verify_one(
        "research the topic", ev).satisfied is True
    # Satisfied beside a failure reason is contradictory.
    bad = RequirementVerdict(
        "x", RequirementKind.GATHER, True, reason="failed")
    assert bad.satisfied is False
    # Publisher: satisfied beside blocked publishes not-satisfied.
    from friday.verification.publisher import (
        VerificationEventPublisher)
    events = []
    kernel = types.SimpleNamespace(
        health=lambda: {"tick": 1},
        publish_event=lambda e: events.append(e))
    pub = VerificationEventPublisher(kernel)
    assert pub.publish_verdict(
        goal_id="g", requirement="r", satisfied=True,
        blocked=True) is True
    payload = events[0].payload
    assert payload["satisfied"] is False
    assert payload["blocked"] is True


def test_benchmark_duplicates_and_weak_keys():
    from friday.benchmarks.agent_desktop import (
        DesktopTask, run_benchmark)
    tasks = [DesktopTask("Task-A", "g"), DesktopTask("task-a", "g")]
    out = run_benchmark(tasks, lambda task: {
        "ok": True, "evidence": "done", "steps": 1,
        "foreground_disturbed": False})
    assert out["passed"] == 1
    out = run_benchmark([DesktopTask("t", "g")], lambda task: {
        "ok": True, "evidence": "done", "error": "boom",
        "steps": 1, "foreground_disturbed": False})
    assert out["passed"] == 0
    from friday.benchmarks.capability.scoring import score_domain
    bench = lambda bid: types.SimpleNamespace(id=bid, weight=1.0)
    assert score_domain(
        ((bench("A"), True), (bench("a"), True),
         (bench("b"), False))) == 0.5
    # No known weak literal keys / unauthenticated bench lanes.
    speed = _read("friday/benchmarks/speed.py")
    assert "token_urlsafe" in speed
    perf = _read("scripts/perf_hotpath_bench.py")
    assert "ALLOW_UNAUTHENTICATED" not in perf
    live = _read("scripts/kernel_validation/live_kernel_session.py")
    assert "token_urlsafe" in live


def test_build_installer_continuation_and_licence():
    bi = _load("bi48", "scripts/build_installer.py")
    assert "groq" in bi._requirement_names("groq \\\n==1.0\n")
    digest = "a" * 64
    assert bi._lock_hash_errors(
        f"pkg==1.0 --hash=sha256:{digest}\n evil==2.0\n") != []
    assert bi._lock_hash_errors(
        f"pkg==1.0 --hash=sha256:{digest}\n"
        f"pkg==1.0 --hash=sha256:{digest}\n") != []
    apache = "Apache License\nVersion 2.0, January 2004\n"
    assert bi._licence_problems(apache) == []
    assert bi._licence_problems(
        apache + "place\u200bholder\n") != []
    assert bi._licence_problems(
        apache + "GNU GENERAL PUBLIC LICENSE\n") != []


def test_kernel_report_probe_mirror_and_duplicates():
    from scripts.kernel_validation.evidence import ValidationEvidence
    from scripts.kernel_validation.report import summarize
    mirror = [(
        ValidationEvidence("s", "legacy", "pass", probe_id="p",
                           assertions=("x",)),
        ValidationEvidence("s", "kernel", "fail", probe_id="p",
                           error="boom"))]
    with pytest.raises(ValueError):
        summarize(mirror)
    dup = [
        (ValidationEvidence("S", "legacy", "pass"),
         ValidationEvidence("S", "kernel", "pass")),
        (ValidationEvidence("s", "legacy", "pass"),
         ValidationEvidence("s", "kernel", "pass"))]
    with pytest.raises(ValueError):
        summarize(dup)
