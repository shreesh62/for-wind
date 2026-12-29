"""Explicit benchmark CLI: python -m friday.benchmarks [name|all]

These benchmarks measure production subsystems (retrieval routing,
reflection, skill evolution, failure recovery, capability suites,
speed, first-action latency) hermetically. They are an opt-in
developer/owner entrypoint,
never imported by the production daemon: running one is a deliberate
act, and capability scores are reported as unmeasured unless real
execution evidence exists (scripts/kernel_validation/
run_capability_benchmarks.py drives those on a real machine).
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

NAMES = ("retrieval", "reflection", "skill-evolution", "recovery",
         "capability", "speed", "first-action")


def _retrieval() -> dict:
    from friday.benchmarks.retrieval import RetrievalBenchmark
    return RetrievalBenchmark().run().to_dict()


def _reflection() -> dict:
    from friday.benchmarks.reflection import ReflectionBenchmark
    return ReflectionBenchmark().run().to_dict()


def _skill_evolution() -> dict:
    from friday.benchmarks.skill_evolution import (
        SkillEvolutionBenchmark)
    return SkillEvolutionBenchmark().run().to_dict()


def _recovery() -> dict:
    from friday.benchmarks.recovery import RecoveryBenchmark
    from friday.kernel.kernel import CognitiveKernel
    with tempfile.TemporaryDirectory() as tmp:
        kernel = CognitiveKernel(
            store_path=str(Path(tmp) / "recovery.jsonl"))
        return RecoveryBenchmark(kernel).run().to_payload()


def _capability(baseline_path=None) -> dict:
    """Suite inventory + ratchet baselines. No evidence is invented:
    domains stay unmeasured until a real run records a score.

    ``baseline_path`` overrides the committed seed (its
    ``.local.json`` sibling is overlaid by the ratchet, as usual);
    tests pass a tmp path so a measured local baseline on the
    owner's machine cannot leak into hermetic assertions."""
    from friday.benchmarks.capability import (
        CompetenceRatchet, all_domain_suites)
    from friday.benchmarks.capability.domains import (
        web_independence_suite)
    from friday.benchmarks.capability.scoring import (
        score_benchmark, score_domain)
    from friday.verification.evidence_law import ExecutionEvidence
    suites = all_domain_suites()
    empty = ExecutionEvidence()
    domains = {}
    for name, benchmarks in sorted(suites.items()):
        results = tuple(
            (b, score_benchmark(b, empty)) for b in benchmarks)
        domains[name] = {
            "benchmarks": len(benchmarks),
            "score_without_evidence": score_domain(results),
            "measured": False,
        }
    baseline = (Path(baseline_path) if baseline_path is not None
                else Path(__file__).parent / "capability"
                / "baseline.json")
    ratchet = CompetenceRatchet(str(baseline))
    baselines = {
        name: {"score": ds.score, "measured": ds.measured}
        for name, ds in sorted(ratchet.load().items())}
    verdict = ratchet.check({})
    return {
        "domains": domains,
        "web_independence_benchmarks":
            len(web_independence_suite()),
        "baselines": baselines,
        "ratchet_passed": verdict.passed is True,
        "note": "unmeasured until a real-machine run records "
                "evidence; see scripts/kernel_validation/"
                "run_capability_benchmarks.py",
    }


def _speed(reps: int) -> dict:
    from friday.benchmarks.speed import run_benchmarks
    return run_benchmarks(reps=max(4, reps))


# The first-action harness drives the real panel command route;
# it is only hermetic under forced dry-run / voice-off / no-env
# -file, exactly as scripts/first_action_latency.py forces them.
# Force (never setdefault: a caller-exported FRIDAY_DRY_RUN=0
# must not turn a benchmark into live execution) before the
# lazy import, and restore the caller's env afterwards so an
# in-process run() leaves no mutated global state behind.
_FIRST_ACTION_ENV = {
    "FRIDAY_DRY_RUN": "1",
    "JARVIS_DRY_RUN": "1",
    "JARVIS_DISABLE_VOICE_AUTOSTART": "1",
    "JARVIS_WARMUP": "1",
    "JARVIS_ENV_FILE": "/nonexistent/jarvis-bench.env",
}


def _first_action(reps: int) -> dict:
    saved = {k: os.environ.get(k) for k in _FIRST_ACTION_ENV}
    os.environ.update(_FIRST_ACTION_ENV)
    try:
        from friday.benchmarks.first_action import (
            run_first_action)
        # Panel reps are whole command round-trips, not stage
        # timings: cap at the harness default so the CLI-wide
        # --reps (tuned for speed stages) cannot balloon it.
        return run_first_action(reps=max(3, min(reps, 16)))
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


_RUNNERS = {
    "retrieval": lambda reps: _retrieval(),
    "reflection": lambda reps: _reflection(),
    "skill-evolution": lambda reps: _skill_evolution(),
    "recovery": lambda reps: _recovery(),
    "capability": lambda reps, baseline_path=None:
        _capability(baseline_path),
    "speed": _speed,
    "first-action": _first_action,
}


def run(name: str = "all", reps: int = 40,
        baseline_path=None) -> dict:
    """Run one suite (or all).  ``baseline_path`` only affects the
    capability suite; default behaviour is unchanged."""
    def _one(n):
        if n == "capability":
            return _RUNNERS[n](reps, baseline_path)
        return _RUNNERS[n](reps)

    if isinstance(reps, bool) or not isinstance(reps, int) \
            or not (1 <= reps <= 1000):
        raise ValueError("reps must be an int in [1, 1000]")
    if name == "all":
        return {n: _one(n) for n in NAMES}
    if not isinstance(name, str) or name not in _RUNNERS:
        raise ValueError(
            f"unknown benchmark {name!r}; choose from "
            f"{', '.join(NAMES + ('all',))}")
    return {name: _one(name)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Run JARVIS benchmarks (explicit, opt-in).")
    parser.add_argument("name", nargs="?", default="all",
                        choices=NAMES + ("all",))
    parser.add_argument("--reps", type=int, default=40,
                        help="benchmark repetitions (first-action "
                             "panel reps capped at 16)")
    parser.add_argument("--baseline", default=None,
                        help="capability baseline seed path "
                             "(default: committed baseline.json)")
    args = parser.parse_args(argv)
    print(json.dumps(run(args.name, reps=args.reps,
                         baseline_path=args.baseline),
                     indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
