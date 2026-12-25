"""M14 — runnable capability-benchmark entry point (real machine).

Executes the five domain suites, scores each domain via the Evidence Law, runs
the competence ratchet against the persisted baseline, and prints a
scorecard. Intended to be driven on a REAL machine with a real Operator
factory + browser/desktop controllers; `requires_live` benchmarks are skipped
under FRIDAY_DRY_RUN (never fabricated).

Usage (real machine):
    python -m scripts.kernel_validation.run_capability_benchmarks

This tool changes no production default. Real scores are recorded into
friday/benchmarks/capability/baseline.json only when explicitly confirmed.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# Bootstrap: make `friday` importable when this script is run directly
# (`python scripts/kernel_validation/run_capability_benchmarks.py`) without
# needing PYTHONPATH set. Project root is three levels up from this file.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from typing import Any, Callable, Dict, Optional, Tuple

from friday.benchmarks.capability.domains import (
    all_domain_suites,
    CapabilityBenchmark,
    web_independence_suite,
)
from friday.benchmarks.capability.ratchet import (
    CompetenceRatchet,
    DomainScore,
)
from friday.benchmarks.capability.scoring import score_benchmark, score_domain


class _Scorecard:
    """Script-local aggregate: per-domain scores + verdict + overall."""

    def __init__(self, domain_scores, verdict, overall):
        self.domain_scores = domain_scores
        self.verdict = verdict
        self.overall = overall

    def to_markdown(self) -> str:
        lines = ["# Competence Scorecard", "",
                 f"- Overall (mean of measured domains): {self.overall:.4f}"]
        for ds in self.domain_scores:
            state = f"{ds.score:.4f}" if ds.measured else "unmeasured"
            lines.append(f"- {ds.domain}: {state}")
        lines.append(f"- Ratchet passed: {self.verdict.passed is True}")
        return "\n".join(lines)


_BASELINE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "friday", "benchmarks", "capability", "baseline.json"
)


def _is_dry_run() -> bool:
    return ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")
            or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on"))


def _flag_value(argv, flag):
    """Value after ``flag``; a following flag is not a value."""
    for i, arg in enumerate(argv):
        if arg == flag:
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                return argv[i + 1]
            return None
        if arg.startswith(flag + "="):
            value = arg.split("=", 1)[1]
            return value if value and not value.startswith("--") else None
    return None


def _parse_target_browser() -> Optional[str]:
    """Optional ``--target-browser`` (M23): real Google Chrome only.

    Any other value (Chromium, Edge, an arbitrary app name to
    launch) raises ValueError: JARVIS operates the user's real
    Chrome, never a substitute browser or arbitrary program.
    """
    raw = _flag_value(sys.argv, "--target-browser")
    if raw is None:
        # Flag with no value (or a following flag): no target
        # named, same as every other flag parser here. An
        # explicitly named non-Chrome target below is refused.
        return None
    if raw.strip().lower() not in ("chrome", "google chrome"):
        raise ValueError(
            f"--target-browser {raw!r} refused: only the user's "
            "real Google Chrome ('chrome') may be targeted; "
            "never Chromium or an arbitrary app")
    return "chrome"


def _parse_only_benchmarks() -> Optional[set]:
    """Read an optional ``--only a,b,c`` filter of web_independence capability suffixes."""
    raw = _flag_value(sys.argv, "--only")
    if not raw:
        return None
    return {s.strip() for s in raw.split(",") if s.strip()}


def _build_desktop_controller_for_web(target_browser: Optional[str]):
    """Return a started, CDP-free DesktopBrowserController on the
    user's real Chrome window. None if unavailable.

    ``target_browser`` is already constrained to real Chrome by
    _parse_target_browser; anything else is refused here too
    (defence in depth for direct callers) and no arbitrary app
    is ever launched. No dedicated-profile window is opened:
    the desktop pipeline operates the user's own Chrome/profile
    exactly as it stands.
    """
    if target_browser is not None and \
            str(target_browser).strip().lower() not in (
                "chrome", "google chrome"):
        print(f"[abort] target browser {target_browser!r} refused: "
              "only real Google Chrome may be targeted")
        return None
    try:
        from friday.actions.desktop_browser import DesktopBrowserController
        c = DesktopBrowserController()
        if getattr(c, "available", False) is True \
                and c.start() is True:
            print("[ok] Desktop browser controller started (no CDP).")
            return c
        print("[warn] desktop browser controller unavailable (pyautogui missing?).")
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] desktop controller error: {exc}")
    return None


def run_web_independence(router, timeout_s: float) -> int:
    """M23 — run the web-independence proof suite with CDP DISABLED.

    Domain-general goals run against a target browser via the desktop pipeline.
    Results are printed honestly (measured/unmeasured) and are NOT recorded to
    the competence baseline (this is a proof suite, not a competence domain).
    """
    print("\n[web-independence] CDP optimization DISABLED — desktop pipeline only.")
    os.environ["FRIDAY_ENABLE_CDP"] = "0"
    suite = web_independence_suite()

    if router is None:
        print("[warn] no model providers — cannot execute; all benchmarks UNMEASURED.")
        for b in suite:
            print(f"    [bench] {b.id} ... UNMEASURED (no provider)")
        return 1

    # Optional safety filter: --only <comma-separated capability suffixes> runs just
    # those benchmarks (e.g. the read-only public subset launch,navigate,search),
    # leaving side-effecting ones (login/upload/download/dialog/crash) out of a run.
    only = _parse_only_benchmarks()
    if only:
        suite = tuple(b for b in suite
                      if "." in b.id and b.id.split(".", 1)[1] in only)
        if not suite:
            print("[abort] --only matched no benchmarks")
            return 2
        print(f"[info] --only filter active: running {[b.id for b in suite]}")

    try:
        target = _parse_target_browser()
    except ValueError as exc:
        print(f"[abort] {exc}")
        return 2
    controller = _build_desktop_controller_for_web(target)
    execute = _real_execute_factory(router, browser_controller=controller)
    label = target or "active window"
    print(f"[info] target browser: {label}; per-benchmark timeout {timeout_s:.0f}s")
    print(f"\n[run] domain: web_independence ({len(suite)} benchmarks)", flush=True)
    score = run_domain("web_independence", suite, execute, timeout_s=timeout_s)

    print("\n# Web-Independence Scorecard (CDP disabled)")
    print(f"- Target browser: {label}")
    print(f"- Score: {score:.4f}" if score is not None else "- Score: unmeasured")
    print("- Not recorded to the competence baseline (proof suite only).")
    if controller is not None:
        try:
            controller.stop()
        except Exception:  # noqa: BLE001
            pass
    return 0 if score is not None and score >= 1.0 else 1


def _parse_only_domain() -> Optional[str]:
    """Read an optional ``--domain <name>`` CLI arg to run one domain only."""
    return _flag_value(sys.argv, "--domain")


def _parse_timeout(default: float = 180.0) -> float:
    """Read an optional ``--timeout <seconds>`` CLI arg.

    Invalid/NaN/inf/absurd values raise ValueError instead of
    silently defaulting: a typo must not become a 180s-per-bench
    live run the caller did not ask for.
    """
    import math
    raw = _flag_value(sys.argv, "--timeout")
    if raw is None and any(
            a == "--timeout" or a.startswith("--timeout=")
            for a in sys.argv):
        raise ValueError("--timeout needs a numeric value")
    if raw is None:
        return default
    value = float(raw)  # ValueError propagates to main
    if not math.isfinite(value) or not 1.0 <= value <= 3600:
        raise ValueError(f"--timeout out of range: {raw!r}")
    return value


def _cleanup_launched_apps() -> None:
    """Deliberately a no-op.

    This used to taskkill Calculator/Notepad by image name after
    every benchmark, which kills the user's own pre-existing
    Notepad/Calculator (unsaved work included), not just apps a
    benchmark launched. Without PID attribution there is no safe
    cleanup to do here; launched apps are left for the operator
    to close, and the scorecard says nothing about them.
    """
    return None

def run_domain(
    domain: str,
    benchmarks: Tuple[CapabilityBenchmark, ...],
    execute: Callable[[CapabilityBenchmark], Any],
    *,
    timeout_s: Optional[float] = None,
) -> Optional[float]:
    """Run one domain's benchmarks; return its [0,1] score, or None if unmeasured
    (all benchmarks skipped because they require a live machine).

    ``execute(benchmark) -> ExecutionEvidence`` runs the goal and returns the
    evidence bundle. On a real machine this drives the Operator/kernel path.

    Prints per-benchmark progress (flushed) so a slow real run is distinguishable
    from a hang, and enforces an optional per-benchmark ``timeout_s`` so a single
    wedged benchmark (e.g. a stalled browser launch or network call) scores as a
    fail instead of blocking the entire run forever.
    """
    import concurrent.futures as _cf

    results = []
    measured_any = False
    for b in benchmarks:
        if b.requires_live and _is_dry_run():
            continue  # skip live-only benchmarks in the sandbox (never fabricate)
        measured_any = True
        print(f"    [bench] {b.id} ... ", end="", flush=True)
        t0 = time.perf_counter()
        pool = None
        try:
            if timeout_s is not None:
                # Run in a worker thread so we can bound the wall-clock time.
                # NOTE: do NOT use `with` — its __exit__ shuts down with wait=True,
                # which would block on a wedged worker and defeat the timeout. On
                # timeout we shut the pool down WITHOUT waiting so the run proceeds.
                pool = _cf.ThreadPoolExecutor(max_workers=1)
                fut = pool.submit(execute, b)
                evidence = fut.result(timeout=timeout_s)
                pool.shutdown(wait=False)
                pool = None
            else:
                evidence = execute(b)
            passed = score_benchmark(b, evidence) is True
            dt = time.perf_counter() - t0
            print(f"{'PASS' if passed else 'fail'} ({dt:.1f}s)", flush=True)
        except _cf.TimeoutError:
            passed = False
            print(f"TIMEOUT (>{timeout_s:.0f}s) — scored fail; "
                  "stopping the run (the timed-out worker may "
                  "still be acting, so no further benchmark may "
                  "start beside it)", flush=True)
            if pool is not None:
                pool.shutdown(wait=False)
                pool = None
            results.append((b, passed))
            _cleanup_launched_apps()
            # Incomplete domain: no score may be recorded or
            # ratcheted from a partial subset.
            return None
        except Exception as exc:  # noqa: BLE001 — a failed run scores as a fail, never crashes
            passed = False
            dt = time.perf_counter() - t0
            print(f"error ({dt:.1f}s): {type(exc).__name__} — scored fail", flush=True)
            if pool is not None:
                pool.shutdown(wait=False)
                pool = None
        results.append((b, passed))
        # Clean up: benchmarks may launch desktop apps (calculator, etc.) that
        # persist after the benchmark finishes. Kill known benchmark-launched apps
        # so they don't pile up across the run and confuse the user.
        _cleanup_launched_apps()
    if not measured_any:
        return None
    return score_domain(tuple(results))


def build_scorecard(scores: Dict[str, Optional[float]], *, tolerance: float = 0.05) -> _Scorecard:
    """Assemble a scorecard + ratchet verdict from per-domain scores."""
    import math

    def _finite(value):
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            return None
        try:
            out = float(value)
        except (OverflowError, ValueError):
            return None
        return out if math.isfinite(out) else None

    _tol = _finite(tolerance)
    if _tol is None or not 0.0 <= _tol <= 1.0:
        raise ValueError("tolerance must be finite and in [0, 1]")
    tolerance = _tol
    for domain, score in scores.items():
        if score is not None:
            _score = _finite(score)
            if _score is None or not 0.0 <= _score <= 1.0:
                raise ValueError(
                    f"score for {domain} must be in [0, 1]")
    ratchet = CompetenceRatchet(_BASELINE_PATH)
    # Store the validated floats, never the caller's raw
    # values (a bool/int shape must not reach the scorecard).
    measured = {d: _finite(s) for d, s in scores.items()
                if s is not None}
    verdict = ratchet.check(measured, tolerance=tolerance)
    domain_scores = tuple(
        DomainScore(d, measured.get(d, 0.0), d in measured)
        for d in ("browser", "desktop", "research", "coding", "long_horizon")
    )
    overall = (
        sum(measured.values()) / len(measured) if measured else 0.0
    )
    return _Scorecard(domain_scores=domain_scores, verdict=verdict, overall=overall)


def _build_model_router():
    """Build a ModelRouter with whatever providers are available (mirrors
    api/server.py). Returns None if no provider is available."""
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except Exception:  # noqa: BLE001 — dotenv is optional
        pass
    from friday.models.router import ModelRouter
    from friday.models.providers.nvidia_provider import NvidiaProvider

    router = ModelRouter()
    nvidia = NvidiaProvider()
    if nvidia.available is True:
        router.register_provider(nvidia)
        print(f"[ok] NVIDIA: {len(nvidia.models)} models")
    if not router.get_available_providers():
        return None
    return router


def _real_execute_factory(model_router, browser_controller=None):
    """Return an execute(benchmark) -> ExecutionEvidence that runs the goal
    through a real Operator and surfaces its evidence bundle.

    When ``browser_controller`` is supplied (see --browser), the Operator can
    perform real navigation and emit NAVIGATION evidence — required for the
    browser/desktop domains. Without it, the browserless research path is used.
    """
    from friday.operator import Operator
    from friday.verification.evidence_law import ExecutionEvidence

    def execute(benchmark):
        operator = Operator(
            model_router=model_router,
            browser_controller=browser_controller,
            # Multi-stage goals (gather -> synthesize -> save) need room for each
            # stage to run + emit its evidence; 2 iterations starves the synthesis
            # step of some benchmarks. 4 keeps runs bounded while allowing the full
            # evidence chain. This changes only the measurement harness, never the
            # acceptance criteria (required_evidence is unchanged).
            max_iterations=4,
        )
        outcome = operator.run(benchmark.goal_text)
        ev = getattr(outcome, "evidence", None)
        return ev if ev is not None else ExecutionEvidence()

    return execute


def _maybe_start_browser():
    """Start a real browser controller when --browser is passed (opt-in).

    Always the user's real Google Chrome (never Chromium, no fresh
    profile fallback); failure is loud and the run falls back to the
    browserless path.

    With --real-chrome, connects to the user's ALREADY-RUNNING Chrome over CDP
    (require_real_chrome=True) on CHROME_REMOTE_DEBUG_PORT (default 9222). This
    requires Chrome to be started with the debug port first
    (scripts/launch_chrome_debug.py); a CDP failure surfaces loudly rather than
    silently faking the session. Returns the started controller, or None if not
    requested or unavailable (the run then falls back to the browserless path).
    """
    if "--browser" not in sys.argv:
        return None
    try:
        from friday.actions.browser_controller import BrowserController
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] --browser requested but BrowserController import failed: {exc}")
        return None

    use_real = "--real-chrome" in sys.argv
    _raw_port = os.environ.get("CHROME_REMOTE_DEBUG_PORT")
    if _raw_port is None:
        port = 9222
    elif not _raw_port or len(_raw_port) > 5 or not all(
            c in "0123456789" for c in _raw_port) \
            or not 1024 <= int(_raw_port) <= 65535:
        print(f"[warn] CHROME_REMOTE_DEBUG_PORT {_raw_port!r} is "
              "not a plain port 1024-65535; browser not started")
        return None
    else:
        port = int(_raw_port)
    controller = BrowserController(
        require_real_chrome=True,
        remote_debug_port=port,
    )
    if controller.start():
        real = " (REAL Chrome via CDP)" if controller.is_real_chrome else ""
        print(f"[ok] Browser controller started (mode={controller.connection_mode}){real}.")
        return controller
    hint = ""
    if use_real:
        hint = (
            " — start your Chrome with the debug port first: "
            "python scripts/launch_chrome_debug.py"
        )
    print(f"[warn] Browser controller failed to start: {controller.last_error}{hint}")
    return None


def main() -> int:
    """Run the capability benchmarks and print a scorecard.

    On a real machine (FRIDAY_DRY_RUN unset) with providers available, this
    executes real goals and scores them via the Evidence Law. In the sandbox /
    dry-run, or without providers, live benchmarks are SKIPPED and no scores are
    fabricated.
    """
    print("=" * 56)
    print("  FRIDAY Capability Benchmarks — Competence Scorecard")
    print("=" * 56)

    # M23: --no-cdp forces the desktop pipeline (CDP optimization off). This is the
    # default, but the flag makes the guarantee explicit for the proof run.
    if "--no-cdp" in sys.argv:
        os.environ["FRIDAY_ENABLE_CDP"] = "0"

    if _is_dry_run():
        print("\n[dry-run] FRIDAY_DRY_RUN=1 — live benchmarks skipped, no scores fabricated.")
        print("Run on a real machine (leave FRIDAY_DRY_RUN unset) to measure competence.\n")

    router = None
    execute = None
    browser = None
    if not _is_dry_run():
        router = _build_model_router()
        if router is None:
            print("\n[warn] No model providers available (set NVIDIA_API_KEY).")
            print("       Cannot execute live benchmarks; nothing will be scored.\n")
        else:
            browser = _maybe_start_browser()
            execute = _real_execute_factory(router, browser_controller=browser)

    try:
        timeout_s = _parse_timeout(default=180.0)
    except ValueError as exc:
        print(f"[abort] {exc}")
        return 2

    # M23: the web-independence proof suite is a separate, explicitly-invoked run
    # that never perturbs the five-domain competence scorecard/ratchet.
    if "--web-independence" in sys.argv:
        rc = run_web_independence(router, timeout_s)
        if browser is not None:
            try:
                browser.stop()
            except Exception:  # noqa: BLE001
                pass
        return rc

    if execute is not None:
        print(f"\n[info] Per-benchmark timeout: {timeout_s:.0f}s. Each live benchmark runs a real")
        print("       Operator (LLM cold-start + real navigation) — expect tens of seconds each.")

    suites = all_domain_suites()
    # All domains present (None = unmeasured) so the scorecard never KeyErrors,
    # even when --domain restricts which domains actually run this session.
    scores: Dict[str, Optional[float]] = {d: None for d in suites}
    only = _parse_only_domain()
    if only:
        suites = {d: b for d, b in suites.items() if d == only}
        print(f"[info] Running ONLY domain: {only}")
    for domain, benches in suites.items():
        if execute is None:
            scores[domain] = None  # unmeasured — never fabricated
            continue
        print(f"\n[run] domain: {domain} ({len(benches)} benchmarks)", flush=True)
        scores[domain] = run_domain(domain, benches, execute, timeout_s=timeout_s)

    scorecard = build_scorecard(scores)
    print("\n" + scorecard.to_markdown())

    measured = {d: s for d, s in scores.items() if s is not None}
    if execute is not None and measured:
        print("To record these as the new baseline, re-run with --record.")
        if "--record" in sys.argv:
            # Recording a partial/regressed run as the baseline
            # would ratchet competence down while calling it proof.
            if len(measured) != len(scores):
                print("[abort] --record requires every domain "
                      "measured in this run; not recording")
                return 2
            if scorecard.verdict.passed is not True:
                print("[abort] ratchet verdict is not PASS; "
                      "not recording a regressed baseline")
                return 1
            CompetenceRatchet(_BASELINE_PATH).record(measured)
            print(f"[ok] Recorded baseline for {len(measured)} domain(s).")

    if browser is not None:
        try:
            browser.stop()
            print("[ok] Browser controller stopped.")
        except Exception:  # noqa: BLE001
            pass
    if not measured or len(measured) != len(scores):
        return 1  # unmeasured domains are not a pass
    return 0 if scorecard.verdict.passed is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
