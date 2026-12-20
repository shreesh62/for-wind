"""Explicit benchmark CLI (python -m friday.benchmarks).

The benchmark library is opt-in tooling, never production wiring.
Capability scores must stay honest: unmeasured without evidence.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_benchmark_cli_capability_is_honest_unmeasured():
    from friday.benchmarks.__main__ import run
    out = run("capability")["capability"]
    assert out["domains"]
    assert all(d["measured"] is False
               and d["score_without_evidence"] == 0.0
               for d in out["domains"].values())
    assert all(b["measured"] is False
               for b in out["baselines"].values())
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


def test_benchmark_module_entrypoint():
    proc = subprocess.run(
        [sys.executable, "-m", "friday.benchmarks", "capability"],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["capability"]["domains"]
