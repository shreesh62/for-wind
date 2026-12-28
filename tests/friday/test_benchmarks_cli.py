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


def test_benchmark_cli_first_action_forces_hermetic_env(monkeypatch):
    # first-action drives the real panel route: the CLI must
    # force dry-run/voice-off even if the caller exported the
    # opposite, cap panel reps, and restore the caller env.
    import os
    import sys
    import types

    from friday.benchmarks.__main__ import NAMES, run

    assert "first-action" in NAMES
    seen = {}

    def fake_run_first_action(*, reps):
        seen["reps"] = reps
        seen["env"] = {k: os.environ.get(k) for k in (
            "FRIDAY_DRY_RUN", "JARVIS_DRY_RUN",
            "JARVIS_DISABLE_VOICE_AUTOSTART", "JARVIS_ENV_FILE")}
        return {"all_budgets_ok": True}

    stub = types.ModuleType("friday.benchmarks.first_action")
    stub.run_first_action = fake_run_first_action
    monkeypatch.setitem(
        sys.modules, "friday.benchmarks.first_action", stub)
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.delenv("JARVIS_ENV_FILE", raising=False)
    out = run("first-action", reps=40)["first-action"]
    assert out == {"all_budgets_ok": True}
    assert seen["reps"] == 16
    assert seen["env"] == {
        "FRIDAY_DRY_RUN": "1", "JARVIS_DRY_RUN": "1",
        "JARVIS_DISABLE_VOICE_AUTOSTART": "1",
        "JARVIS_ENV_FILE": "/nonexistent/jarvis-bench.env"}
    assert os.environ["FRIDAY_DRY_RUN"] == "0"
    assert "JARVIS_ENV_FILE" not in os.environ
