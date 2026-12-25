"""Explicit benchmark CLI (python -m friday.benchmarks).

The benchmark library is opt-in tooling, never production wiring.
Capability scores must stay honest: unmeasured without evidence.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_benchmark_cli_capability_is_honest_unmeasured(tmp_path):
    # Hermetic: a tmp baseline, so a measured baseline.local.json on
    # the owner's machine (preserved across overlays) cannot fail
    # this.  Domains without evidence stay unmeasured regardless.
    from friday.benchmarks.__main__ import run
    out = run("capability",
              baseline_path=str(tmp_path / "baseline.json")
              )["capability"]
    assert out["domains"]
    assert all(d["measured"] is False
               and d["score_without_evidence"] == 0.0
               for d in out["domains"].values())
    # Baselines cover exactly the reported domains; all() over
    # an empty baselines dict would pass vacuously.
    assert set(out["baselines"]) == set(out["domains"])
    assert all(b["measured"] is False and b["score"] == 0.0
               for b in out["baselines"].values())
    assert out["ratchet_passed"] is True


def test_benchmark_cli_capability_reflects_measured_baseline(tmp_path):
    # Honest consistency: a recorded baseline is reported as
    # measured (not assumed away), domains without evidence in
    # this run still report unmeasured/0.0.
    from friday.benchmarks.__main__ import run
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(
        {"coding": {"score": 0.6, "measured": True}}),
        encoding="utf-8")
    out = run("capability", baseline_path=str(baseline))["capability"]
    assert out["baselines"]["coding"] == {"score": 0.6,
                                          "measured": True}
    assert set(out["baselines"]) == set(out["domains"])
    assert all(b["measured"] is False
               for name, b in out["baselines"].items()
               if name != "coding")
    assert all(d["measured"] is False
               and d["score_without_evidence"] == 0.0
               for d in out["domains"].values())
    assert out["ratchet_passed"] is True


def test_benchmark_cli_hermetic_suites_run():
    from friday.benchmarks.__main__ import run
    for name in ("retrieval", "reflection", "skill-evolution",
                 "recovery"):
        out = run(name)[name]
        assert out, name
        json.dumps(out)  # JSON-projectable


def test_benchmark_cli_unknown_name_refused():
    from friday.benchmarks.__main__ import run
    try:
        run("nope")
    except ValueError as exc:
        assert "unknown benchmark" in str(exc)
    else:
        raise AssertionError("unknown benchmark accepted")


def test_benchmark_module_entrypoint(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "friday.benchmarks", "capability",
         "--baseline", str(tmp_path / "baseline.json")],
        cwd=ROOT, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["capability"]["domains"]
