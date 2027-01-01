"""Timed first-action latency harness (2026-12-28).

Stage benchmarks (friday.benchmarks.speed) time parser / fastpath /
recall in isolation; nothing timed the whole intake: command in ->
first observable progress -> first decision/action.  This harness
does, on the real panel command route (TestClient, dry-run, voice
off, synthetic profile/memory in a temp dir; no PC, no network, no
keys, nothing sent):

  deterministic  open app, open folder, reminder, memory recall,
                 status/time question
  safety gate    consequential command -> confirm decision, nothing
                 executed
  planner        novel goal with a stub model at fixed delays:
                 pre-model time (intake -> model invoked) and local
                 overhead (total - stub delay) are JARVIS's; the
                 delay itself is the stub's, never claimed as a
                 provider figure
  unknown UI     planned step target missing on a fake surface ->
                 replan invoked -> first click on the repair tail

Warm = repeated commands in one process, phrasings rotated
(EN/Hinglish/Hindi/Marathi) so no single phrase is cached into a
fake number, fresh panel per path so queued tasks / jobs / memory
events from one path cannot contaminate the next.  Cold = fresh
subprocess per path: import, PanelState construct, warmup-thread
wait (JARVIS_WARMUP=1, as production boot), then the first command.

Every sample is validated (route/intent/answer shape); a fast error
is a failed sample, not a fast success.  Budgets are warm
least-contended-batch p95 (same convention as benchmarks.speed:
under a loaded suite one batch measures the machine, a genuinely
slow path is slow in every batch); pooled p50/p95/max are reported
alongside so the raw tail is never hidden.  TestClient overhead
(~5ms) is included in panel numbers and stated, not subtracted.

Run:  python scripts/first_action_latency.py [--json] [--reps N]
      [--cold-reps N] [--no-cold]
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from friday.benchmarks.speed import percentile, summarise

# Warm budgets (ms), least-contended-batch p95.  Anchored to the
# existing LatencyBudgets (fastpath 50, recall 250, panel 300) and
# to measured VM numbers in the 2026-12-28 checkpoint; they are
# ceilings with headroom, not fitted to the fastest run.
FIRST_PROGRESS_BUDGET_MS = 50.0
DECISION_BUDGETS_MS = {
    "open_app": 100.0,
    "open_folder": 100.0,
    "reminder": 300.0,
    "memory_recall": 300.0,
    "status_question": 100.0,
    "safety_gate": 100.0,
    "planner_overhead": 50.0,   # excl. stub model delay
    "planner_pre_model": 50.0,  # intake -> model invoked
    "replan_decision": 50.0,    # intake -> replan invoked
    "replan_first_click": 100.0,
}
# Cold first decision after construct+warmup (fresh process).
# Import/construct/warmup are reported separately, not budgeted
# here: they are boot cost, paid before the user speaks.
COLD_DECISION_BUDGET_MS = 1500.0

# Representative general phrasings per path.  {i} makes reminder /
# safety commands unique per rep (dedupe / pending-confirm state
# must not turn a rep into a different lane than the one named).
PANEL_PATHS: Dict[str, dict] = {
    "open_app": {
        "phrasings": [
            "open notepad",
            "notepad kholo",
            "calculator open karo",
            "open the calculator please",
            "नोटपॅड उघड",
            "कैलकुलेटर खोलो",
        ],
        "valid": lambda b: b.get("path") in ("desktop", "operator")
        and bool(str(b.get("answer") or "").strip()),
    },
    "open_folder": {
        "phrasings": [
            "open downloads folder",
            "downloads folder kholo",
            "open documents folder",
            "डाउनलोड फोल्डर उघड",
        ],
        "valid": lambda b: b.get("path") in ("desktop", "operator")
        and bool(str(b.get("answer") or "").strip()),
    },
    "reminder": {
        "phrasings": [
            "remind me tomorrow at 9:{i:02d} am to call mom",
            "set a reminder for tomorrow 9:{i:02d} am to call mom",
            "mujhe kal subah 9:{i:02d} baje uthana",
            "कल सुबह 9 बजे माँ को फोन करने की याद दिलाना",
            "उद्या सकाळी ९ वाजता आईला फोन करायची आठवण कर",
        ],
        "valid": lambda b: b.get("intent") == "schedule_create",
    },
    "memory_recall": {
        "phrasings": [
            "what is my favourite colour",
            "mera favourite colour kya hai",
            "मेरा पसंदीदा रंग क्या है",
            "माझा आवडता रंग कोणता आहे",
        ],
        "valid": lambda b: b.get("intent") == "memory_ask"
        and bool(str(b.get("answer") or "").strip()),
    },
    "status_question": {
        "phrasings": [
            "jarvis status",
            "status batao",
            "what time is it",
            "abhi time kya hai",
            "status sanga",
        ],
        "valid": lambda b: b.get("intent") in ("status", "answer")
        and bool(str(b.get("answer") or "").strip()),
    },
    "safety_gate": {
        "phrasings": [
            "delete the file report{i}.pdf",
            "report{i}.pdf file delete kar do",
            "send a message to mom saying hi {i}",
            "mom ko message bhejo ki main late hounga {i}",
            "report{i}.pdf delete kara",
        ],
        # The gate decision itself is the first action: a confirm
        # ask, nothing executed/queued as done.
        "valid": lambda b: b.get("intent") == "operator_task"
        and "confirm" in str(b.get("answer") or "").lower(),
    },
}

PLANNER_GOALS = [
    "organise my research notes into a summary document",
    "mere research notes ko summary document mein organise karo",
    "compare these two laptops and draft a recommendation",
    "draft a plan to learn electronics in 30 days",
]


def _batch_stats(batches: List[List[float]]) -> dict:
    """Pooled p50/p95/max + least-contended batch p95 (budget basis)."""
    pooled = [v for batch in batches for v in batch]
    entry = summarise(pooled)
    entry["batches"] = len(batches)
    entry["batch_p95_ms"] = round(
        min((percentile(b, 95) for b in batches if b), default=0.0), 3)
    return entry


def _verdict(entry: dict, budget_ms: float, valid: bool) -> dict:
    p95 = entry.get("batch_p95_ms")
    ok = bool(valid and entry.get("n", 0) > 0
              and isinstance(p95, (int, float))
              and not isinstance(p95, bool)
              and 0 <= p95 <= budget_ms)
    return {"budget_p95_ms": budget_ms, "batch_p95_ms": p95,
            "ok": ok}


def _make_panel(tmp: Path):
    """Hermetic panel: temp profile/store, in-memory credentials."""
    import secrets as _secrets

    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Bench", autonomy_preset="limitless")
    store = ProfileStore(tmp)
    store.create(profile)
    started = time.perf_counter()
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    construct_ms = (time.perf_counter() - started) * 1000.0
    panel.memory.add_fact("my favourite colour is teal")
    for i in range(200):
        panel.memory.add_fact(
            f"project note {i} about electronics topic {i % 17}")
    key = _secrets.token_urlsafe(32)
    app = create_jarvis_api(api_key=key, panel=panel)
    return panel, TestClient(app, raise_server_exceptions=False), \
        {"X-API-Key": key}, construct_ms


def _panel_sample(client, hdr, events, text):
    events.clear()
    t0 = time.perf_counter()
    resp = client.post("/api/panel/command", headers=hdr,
                       json={"text": text})
    decision_ms = (time.perf_counter() - t0) * 1000.0
    first_ms = ((events[0] - t0) * 1000.0) if events else None
    try:
        body = resp.json()
    except Exception as exc:  # invalid sample, counted by caller
        body = {"error": type(exc).__name__}
    if not isinstance(body, dict):
        body = {}
    return first_ms, decision_ms, resp.status_code, body


def bench_panel_path(name: str, *, reps: int = 20, batches: int = 3,
                     phrasings: Optional[List[str]] = None) -> dict:
    spec = PANEL_PATHS[name]
    phrases = phrasings or spec["phrasings"]
    valid_fn: Callable[[dict], bool] = spec["valid"]
    with tempfile.TemporaryDirectory() as td:
        panel, client, hdr, construct_ms = _make_panel(Path(td))
        events: List[float] = []
        panel.progress.add_listener(
            lambda e: events.append(time.perf_counter()))
        try:
            with client:
                # Warmup: every phrasing once (lane compile/imports
                # are the cold lane's story, not warm's).
                for j, phrase in enumerate(phrases):
                    _panel_sample(client, hdr, events,
                                  phrase.format(i=j))
                first_batches, decision_batches = [], []
                routes: Dict[str, int] = {}
                invalid = 0
                counter = 100
                for _ in range(batches):
                    firsts, decisions = [], []
                    for rep in range(reps):
                        counter += 1
                        text = phrases[rep % len(phrases)].format(
                            i=counter % 60)
                        first_ms, decision_ms, status, body = \
                            _panel_sample(client, hdr, events, text)
                        route = "/".join(
                            str(body.get(k) or "-")
                            for k in ("path", "intent", "routine"))
                        routes[route] = routes.get(route, 0) + 1
                        if status != 200 or first_ms is None \
                                or not valid_fn(body):
                            invalid += 1
                            continue
                        firsts.append(first_ms)
                        decisions.append(decision_ms)
                    first_batches.append(firsts)
                    decision_batches.append(decisions)
        finally:
            panel.close()
    first = _batch_stats(first_batches)
    decision = _batch_stats(decision_batches)
    valid = invalid == 0
    return {
        "construct_ms": round(construct_ms, 1),
        "first_progress": first,
        "decision": decision,
        "routes": routes,
        "invalid_samples": invalid,
        "first_progress_verdict": _verdict(
            first, FIRST_PROGRESS_BUDGET_MS, valid),
        "decision_verdict": _verdict(
            decision, DECISION_BUDGETS_MS[name], valid),
    }


class _StubModel:
    """Fixed-delay model door for GoalPlanner.

    Records invoke and return times so the bench can exclude
    the stub's *actual* delay: under load asyncio.sleep
    overshoots its nominal delay, and subtracting only the
    nominal figure billed scheduler wakeup latency to the
    planner as overhead (suite57).
    """

    def __init__(self, delay_s: float):
        self.delay_s = delay_s
        self.called_at: Optional[float] = None
        self.returned_at: Optional[float] = None

    async def complete(self, prompt, *, privacy=None, capability=None,
                       system_prompt=None):
        import asyncio
        self.called_at = time.perf_counter()
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        self.returned_at = time.perf_counter()

        class _Resp:
            text = json.dumps({
                "rationale": "stub plan",
                "steps": [{"action": "click", "target": "Advanced",
                           "expect": "Advanced"}]})
        return _Resp()


def bench_planner(*, reps: int = 15, batches: int = 3,
                  delays_ms=(0, 100, 300)) -> dict:
    import asyncio

    from friday.brain.planner import GoalPlanner
    out: Dict[str, dict] = {}
    overhead_batches, pre_batches = [], []
    invalid = 0
    for delay_ms in delays_ms:
        pre_all, total_all = [], []
        delay_overhead_batches = []
        for batch in range(batches):
            pre, total, overhead = [], [], []
            for rep in range(reps + 1):  # first rep = lane warmup
                stub = _StubModel(delay_ms / 1000.0)
                planner = GoalPlanner(privacy_router=stub)
                goal = PLANNER_GOALS[rep % len(PLANNER_GOALS)]
                t0 = time.perf_counter()
                plan = asyncio.run(planner.plan(goal))
                elapsed = (time.perf_counter() - t0) * 1000.0
                if batch == 0 and rep == 0:
                    continue
                if stub.called_at is None or plan.source != "model" \
                        or not plan.steps:
                    invalid += 1
                    continue
                pre.append((stub.called_at - t0) * 1000.0)
                total.append(elapsed)
                stub_ms = delay_ms
                if stub.returned_at is not None:
                    stub_ms = (stub.returned_at
                               - stub.called_at) * 1000.0
                overhead.append(max(0.0, elapsed - stub_ms))
            overhead_batches.append(overhead)
            delay_overhead_batches.append(overhead)
            pre_batches.append(pre)
            pre_all.extend(pre)
            total_all.extend(total)
        out[f"delay_{delay_ms}ms"] = {
            "pre_model": summarise(pre_all),
            "total": summarise(total_all),
            # Same budget basis as every other lane in this
            # harness: least-contended-batch p95, pooled
            # p50/p95/max alongside (suite57: the pooled p50
            # alone read 50.8ms under 8-shard load while the
            # batch verdict passed and isolated overhead is
            # ~4ms -- pooled median under sustained load
            # measures the machine, not the planner).
            "overhead_excl_delay": _batch_stats(
                delay_overhead_batches),
        }
    overhead_entry = _batch_stats(overhead_batches)
    pre_entry = _batch_stats(pre_batches)
    out["overhead"] = overhead_entry
    out["pre_model"] = pre_entry
    out["invalid_samples"] = invalid
    out["overhead_verdict"] = _verdict(
        overhead_entry, DECISION_BUDGETS_MS["planner_overhead"],
        invalid == 0)
    out["pre_model_verdict"] = _verdict(
        pre_entry, DECISION_BUDGETS_MS["planner_pre_model"],
        invalid == 0)
    return out


class _UnknownUiSite:
    """Settings surface where the planned 'Options' target is gone;
    'Advanced' is the repair tail's click and changes the page."""

    name = "desktop"

    def __init__(self):
        self.clicked: List[str] = []
        self.page = "Settings"
        self.first_click_at: Optional[float] = None

    def observe(self):
        from friday.human.perception import Element, Observation
        if self.page == "Advanced":
            return Observation(
                "desktop", "Advanced", "app://settings",
                (Element(ref="e1", role="button", name="Back"),),
                "Advanced settings page", source="fake")
        return Observation(
            "desktop", "Settings", "app://settings",
            (Element(ref="e1", role="button", name="Advanced"),
             Element(ref="e2", role="button", name="General")),
            "Settings Advanced General", source="fake")

    def open(self, target):
        pass

    def click(self, element):
        if self.first_click_at is None:
            self.first_click_at = time.perf_counter()
        self.clicked.append(element.label)
        if element.label == "Advanced":
            self.page = "Advanced"

    def type_text(self, element, text):
        pass

    def press_key(self, key):
        pass

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "fake"


def bench_replan(*, reps: int = 20, batches: int = 3) -> dict:
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep, RoutineStore
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile

    decision_batches, click_batches = [], []
    invalid = 0
    for batch in range(batches):
        decisions, clicks = [], []
        for rep in range(reps + 1):  # first rep of batch 0 warms lane
            with tempfile.TemporaryDirectory() as td:
                site = _UnknownUiSite()
                profile = Profile(user_name="Bench",
                                  autonomy_preset="limitless")
                operator = HumanOperator(
                    site, ProfileGate(profile),
                    routines=RoutineStore(Path(td)),
                    pace_seconds=0, sleeper=lambda s: None)
                marks: Dict[str, float] = {}

                def replan(goal, obs):
                    marks["at"] = time.perf_counter()
                    return [RoutineStep("click", "Advanced",
                                        expect="Advanced")]

                t0 = time.perf_counter()
                result = operator.run(
                    "open advanced settings", "system_control",
                    [RoutineStep("click", "Options",
                                 expect="Options")],
                    replan=replan)
                if batch == 0 and rep == 0:
                    continue
                if not result.ok or "at" not in marks \
                        or site.first_click_at is None \
                        or site.clicked != ["Advanced"]:
                    invalid += 1
                    continue
                decisions.append((marks["at"] - t0) * 1000.0)
                clicks.append(
                    (site.first_click_at - t0) * 1000.0)
        decision_batches.append(decisions)
        click_batches.append(clicks)
    decision = _batch_stats(decision_batches)
    click = _batch_stats(click_batches)
    return {
        "replan_decision": decision,
        "first_click": click,
        "invalid_samples": invalid,
        "decision_verdict": _verdict(
            decision, DECISION_BUDGETS_MS["replan_decision"],
            invalid == 0),
        "first_click_verdict": _verdict(
            click, DECISION_BUDGETS_MS["replan_first_click"],
            invalid == 0),
    }


def _cold_child(path: str) -> dict:
    """One fresh-process cold sample; prints one JSON line."""
    os.environ["FRIDAY_DRY_RUN"] = "1"
    os.environ["JARVIS_DRY_RUN"] = "1"
    os.environ["JARVIS_DISABLE_VOICE_AUTOSTART"] = "1"
    os.environ["JARVIS_WARMUP"] = "1"
    os.environ["JARVIS_ENV_FILE"] = "/nonexistent/jarvis-bench.env"
    t_import = time.perf_counter()
    if path in PANEL_PATHS:
        with tempfile.TemporaryDirectory() as td:
            panel, client, hdr, construct_ms = _make_panel(Path(td))
            import_ms = (time.perf_counter() - t_import) * 1000.0
            # Production boot: deterministic-lane warmup runs on a
            # daemon thread during/after construct; first command
            # normally lands after it.  Wait is reported, not hidden.
            from friday.warmup import warmup_status
            t_wait = time.perf_counter()
            status = warmup_status()
            while status.get("state") in ("running", "not_started") \
                    and time.perf_counter() - t_wait < 60:
                time.sleep(0.02)
                status = warmup_status()
            warmup_wait_ms = (time.perf_counter() - t_wait) * 1000.0
            events: List[float] = []
            panel.progress.add_listener(
                lambda e: events.append(time.perf_counter()))
            try:
                with client:
                    text = PANEL_PATHS[path]["phrasings"][0].format(i=7)
                    first_ms, decision_ms, code, body = _panel_sample(
                        client, hdr, events, text)
            finally:
                panel.close()
            return {
                "path": path, "import_and_seed_ms": round(import_ms, 1),
                "construct_ms": round(construct_ms, 1),
                "warmup_wait_ms": round(warmup_wait_ms, 1),
                "warmup": status,
                "first_progress_ms": round(first_ms, 2)
                if first_ms is not None else None,
                "decision_ms": round(decision_ms, 2),
                "status": code,
                "route": "/".join(str(body.get(k) or "-") for k in
                                  ("path", "intent", "routine")),
                "valid": bool(code == 200
                              and PANEL_PATHS[path]["valid"](body)),
            }
    if path == "planner":
        import asyncio

        from friday.brain.planner import GoalPlanner
        import_ms = (time.perf_counter() - t_import) * 1000.0
        # Production boot warms planner shapes on the warmup
        # thread before the first goal; mirror that, timed.
        from friday.warmup import warm_deterministic_lanes
        t_warm = time.perf_counter()
        warm = warm_deterministic_lanes()
        warmup_ms = (time.perf_counter() - t_warm) * 1000.0
        stub = _StubModel(0.0)
        t0 = time.perf_counter()
        plan = asyncio.run(
            GoalPlanner(privacy_router=stub).plan(PLANNER_GOALS[0]))
        return {
            "path": path, "import_ms": round(import_ms, 1),
            "warmup_ms": round(warmup_ms, 1), "warmup": warm,
            "pre_model_ms": round(
                (stub.called_at - t0) * 1000.0, 2)
            if stub.called_at else None,
            "decision_ms": round(
                (time.perf_counter() - t0) * 1000.0, 2),
            "valid": bool(plan.source == "model" and plan.steps),
        }
    if path == "replan":
        from friday.warmup import warm_deterministic_lanes
        t_warm = time.perf_counter()
        warm = warm_deterministic_lanes()
        warmup_ms = (time.perf_counter() - t_warm) * 1000.0
        entry = bench_replan(reps=1, batches=1)
        return {"path": path,
                "import_ms": round(
                    (time.perf_counter() - t_import) * 1000.0, 1),
                "warmup_ms": round(warmup_ms, 1), "warmup": warm,
                "decision_ms": entry["replan_decision"]["p50_ms"],
                "first_click_ms": entry["first_click"]["p50_ms"],
                "valid": entry["invalid_samples"] == 0}
    raise ValueError(f"unknown cold path {path!r}")


def bench_cold(*, reps: int = 3) -> dict:
    root = Path(__file__).resolve().parents[2]
    # Scrubbed: the cold child measures import/warmup, it
    # never needs provider keys, and a spewing import must
    # not balloon the bench parent (prod3-d).
    from friday.bounded_subprocess import scrubbed_env
    env = scrubbed_env(overrides=dict(
        FRIDAY_DRY_RUN="1", JARVIS_DRY_RUN="1",
        JARVIS_DISABLE_VOICE_AUTOSTART="1", JARVIS_WARMUP="1",
        JARVIS_ENV_FILE="/nonexistent/jarvis-bench.env",
        PYTHONPATH=str(root)))
    out: Dict[str, dict] = {}
    for path in list(PANEL_PATHS) + ["planner", "replan"]:
        samples = []
        for _ in range(reps):
            from friday.bounded_subprocess import run_bounded
            proc = run_bounded(
                [sys.executable, "-m", "friday.benchmarks.first_action",
                 "--cold-child", path],
                cwd=str(root), env=env, timeout_s=180,
                max_stdout_chars=1_000_000,
                max_stderr_chars=262144, stderr_tail=True,
                eof_grace_s=0.1)
            line = [ln for ln in proc.stdout.splitlines()
                    if ln.startswith("{")]
            if proc.returncode != 0 or not line:
                samples.append({"valid": False,
                                "error": proc.stderr.strip()[-300:]})
                continue
            samples.append(json.loads(line[-1]))
        decisions = [s["decision_ms"] for s in samples
                     if s.get("valid") and isinstance(
                         s.get("decision_ms"), (int, float))]
        entry = summarise(decisions)
        entry["samples"] = samples
        entry["invalid_samples"] = reps - len(decisions)
        entry["verdict"] = _verdict(
            {**entry, "batch_p95_ms": entry["p95_ms"]},
            COLD_DECISION_BUDGET_MS, len(decisions) == reps)
        out[path] = entry
    return out


def run_first_action(*, reps: int = 16, batches: int = 8,
                     cold_reps: int = 3,
                     include_cold: bool = True) -> dict:
    report: Dict[str, object] = {"warm": {}, "cold": {}}
    verdicts: List[bool] = []
    for name in PANEL_PATHS:
        entry = bench_panel_path(name, reps=reps, batches=batches)
        report["warm"][name] = entry
        verdicts.append(entry["first_progress_verdict"]["ok"])
        verdicts.append(entry["decision_verdict"]["ok"])
    planner = bench_planner(reps=max(5, reps - 5))
    report["warm"]["planner"] = planner
    verdicts.append(planner["overhead_verdict"]["ok"])
    verdicts.append(planner["pre_model_verdict"]["ok"])
    replan = bench_replan(reps=reps, batches=batches)
    report["warm"]["unknown_ui_replan"] = replan
    verdicts.append(replan["decision_verdict"]["ok"])
    verdicts.append(replan["first_click_verdict"]["ok"])
    if include_cold and cold_reps > 0:
        cold = bench_cold(reps=cold_reps)
        report["cold"] = cold
        verdicts.extend(e["verdict"]["ok"] for e in cold.values())
    report["budgets_ms"] = {
        "first_progress": FIRST_PROGRESS_BUDGET_MS,
        **DECISION_BUDGETS_MS,
        "cold_decision": COLD_DECISION_BUDGET_MS,
    }
    report["all_budgets_ok"] = bool(verdicts) and all(verdicts)
    return report


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--reps", type=int, default=16)
    parser.add_argument("--batches", type=int, default=8)
    parser.add_argument("--cold-reps", type=int, default=3)
    parser.add_argument("--no-cold", action="store_true")
    parser.add_argument("--cold-child", default="")
    args = parser.parse_args(argv)
    if args.cold_child:
        print(json.dumps(_cold_child(args.cold_child)))
        return 0
    report = run_first_action(
        reps=max(3, args.reps), batches=max(1, args.batches),
        cold_reps=args.cold_reps, include_cold=not args.no_cold)
    if args.json:
        print(json.dumps(report, indent=1, default=str))
    else:
        for name, entry in report["warm"].items():
            if "decision" in entry:
                d, f = entry["decision"], entry["first_progress"]
                print(f"{name:18s} first-progress p50 {f['p50_ms']:7.2f}"
                      f" p95 {f['p95_ms']:7.2f} max {f['max_ms']:7.2f}"
                      f" | decision p50 {d['p50_ms']:7.2f} p95"
                      f" {d['p95_ms']:7.2f} max {d['max_ms']:7.2f} ms"
                      f" routes={entry['routes']}")
            elif name == "planner":
                for delay in ("delay_0ms", "delay_100ms",
                              "delay_300ms"):
                    e = entry[delay]
                    print(f"planner {delay:12s} pre-model p50"
                          f" {e['pre_model']['p50_ms']:7.2f} p95"
                          f" {e['pre_model']['p95_ms']:7.2f} | overhead"
                          f" p50 {e['overhead_excl_delay']['p50_ms']:7.2f}"
                          f" p95 {e['overhead_excl_delay']['p95_ms']:7.2f}"
                          " ms")
            else:
                d, c = entry["replan_decision"], entry["first_click"]
                print(f"{name:18s} replan p50 {d['p50_ms']:7.2f} p95"
                      f" {d['p95_ms']:7.2f} | first click p50"
                      f" {c['p50_ms']:7.2f} p95 {c['p95_ms']:7.2f} ms")
        for name, entry in report["cold"].items():
            print(f"cold {name:15s} decision p50 {entry['p50_ms']:8.2f}"
                  f" p95 {entry['p95_ms']:8.2f} max {entry['max_ms']:8.2f}"
                  f" ms invalid={entry['invalid_samples']}")
        print("all budgets ok:", report["all_budgets_ok"])
    return 0 if report["all_budgets_ok"] is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
