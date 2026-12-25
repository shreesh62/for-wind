"""audit-world32 holdouts: smallest-file residual defects (VM fakes only)."""
import json
import math
from types import SimpleNamespace

SECRET = "sk-abcdefgh12345678"


# --- benchmarks/capability/scoring -------------------------------------
def test_score_benchmark_required_over_cap_not_pass():
    from friday.benchmarks.capability.domains import CapabilityBenchmark
    from friday.benchmarks.capability.scoring import score_benchmark
    from friday.verification.evidence_law import ExecutionEvidence
    ev = ExecutionEvidence()
    ev.add_navigation("opened the page")
    # 101 required kinds: the 101st is unmet; truncating the
    # checklist at 100 must not fabricate a pass.
    bench = CapabilityBenchmark(
        "b", "browser", "goal",
        tuple(["NAVIGATION"] * 100 + ["DELIVERY_CONFIRMATION"]))
    assert score_benchmark(bench, ev) is False


def test_score_domain_malformed_entries_no_crash_no_inflate():
    from friday.benchmarks.capability.domains import CapabilityBenchmark
    from friday.benchmarks.capability.scoring import score_domain
    good = CapabilityBenchmark("g", "browser", "goal", (), weight=1.0)
    # A malformed entry is unknown, never silently dropped
    # into an inflated perfect score.
    assert score_domain(((good, True), ("junk", True), (None, True),
                         "junk", (good,))) == 0.0
    assert score_domain(((good, True),)) == 1.0
    assert score_domain("not-a-list") == 0.0
    # Over-cap result set: silently dropping the tail could drop
    # only failures, so the score is unknown (0), not perfect.
    many = tuple((good, True) for _ in range(10001))
    assert score_domain(many) == 0.0


# --- benchmarks/capability/ratchet ---------------------------------------
def _ratchet(tmp_path, seed_data):
    from friday.benchmarks.capability.ratchet import CompetenceRatchet
    seed = tmp_path / "baseline.json"
    seed.write_text(json.dumps(seed_data), encoding="utf-8")
    return CompetenceRatchet(str(seed), str(tmp_path / "local.json"))


def test_ratchet_missing_measured_domain_is_regression(tmp_path):
    r = _ratchet(tmp_path, {"browser": {"score": 0.9, "measured": True}})
    verdict = r.check({"desktop": 0.9})
    assert verdict.passed is False
    assert "browser" in verdict.regressions
    # Tolerance covering the whole range must not mask a drop to 0.
    assert r.check({"browser": 0.0}, tolerance=5.0).passed is False


def test_ratchet_record_corrupt_input_and_huge_baseline(tmp_path):
    r = _ratchet(tmp_path, {})
    r.record(None)  # must not crash, must not write fabricated scores
    r.record("browser")
    assert all(not ds.measured for ds in r.load().values())
    big = tmp_path / "big.json"
    big.write_text('{"browser": {"score": 0.9, "measured": true}}'
                   + " " * 2_000_000, encoding="utf-8")
    from friday.benchmarks.capability.ratchet import CompetenceRatchet
    r2 = CompetenceRatchet(str(big), str(tmp_path / "l2.json"))
    assert r2.load()["browser"].measured is False
    assert r2.last_overlay_error


# --- verification/publisher ----------------------------------------------
class _Kernel:
    def __init__(self):
        self.events = []

    def health(self):
        return {"tick": 1}

    def publish_event(self, event):
        self.events.append(event)


def test_publisher_is_real_strict_and_competence_bounded():
    from friday.verification.publisher import VerificationEventPublisher
    kernel = _Kernel()
    pub = VerificationEventPublisher(kernel=kernel)
    fake = SimpleNamespace(artifacts=[
        SimpleNamespace(is_real="false", kind=SimpleNamespace(value="x")),
        SimpleNamespace(is_real=1, kind=SimpleNamespace(value="y")),
    ])
    assert pub.publish_verdict(
        goal_id=f"g password: {SECRET}", requirement=f"do password: {SECRET}",
        satisfied="false", evidence=fake, competence=150.0) is True
    payload = kernel.events[-1].payload
    assert payload["satisfied"] is False
    assert payload["evidence_summary"]["artifact_count"] == 0
    assert payload["competence"] == 0.0
    assert SECRET not in json.dumps(payload)


def test_publisher_evidence_summary_bounded():
    from friday.verification.publisher import _summarize_evidence
    arts = [SimpleNamespace(is_real=True,
                            kind=SimpleNamespace(value=f"k{i}" + "x" * 500))
            for i in range(5000)]
    summary = _summarize_evidence(SimpleNamespace(artifacts=arts))
    assert summary == {"artifact_count": None, "kinds": {},
                       "summary_error": "artifacts truncated"}
    # A string is not an artifact list.
    assert _summarize_evidence(
        SimpleNamespace(artifacts="real")) == {
        "artifact_count": None, "kinds": {},
        "summary_error": "artifacts not a list"}


# --- verification/evidence_law -------------------------------------------
def test_evidence_law_of_kind_strict_bool():
    from friday.verification.evidence_law import (
        EvidenceKind, ExecutionEvidence)
    ev = ExecutionEvidence()
    ev.artifacts = [SimpleNamespace(kind=EvidenceKind.NAVIGATION,
                                    is_real="false", detail="x", value=1)]
    assert ev.has(EvidenceKind.NAVIGATION) is False
    ev.artifacts = "navigation"
    assert ev.has(EvidenceKind.NAVIGATION) is False


def test_evidence_law_url_needs_host_and_detail_redacted():
    from friday.verification.evidence_law import (
        EvidenceKind, ExecutionEvidence, RequirementVerdict)
    ev = ExecutionEvidence()
    ev.add_source_url("https://")
    ev.add_source_url("file://")
    assert ev.has(EvidenceKind.SOURCE_URL) is False
    ev2 = ExecutionEvidence()
    ev2.add_navigation(f"opened page password: {SECRET}")
    assert SECRET not in ev2.artifacts[0].detail
    assert SECRET not in ev2.artifacts[0].source
    verdict = RequirementVerdict(f"send password: {SECRET}",
                                 "deliver", "false")
    assert verdict.satisfied is False
    assert SECRET not in verdict.description


# --- benchmarks/recovery ---------------------------------------------------
def test_recovery_bench_chosen_must_be_real_alternative():
    from friday.benchmarks.recovery import RecoveryBenchmark

    class Kernel:
        def __init__(self):
            self.subs = {}

        def subscribe(self, name, fn):
            self.subs[name] = fn

        def health(self):
            return {"tick": 1}

        def publish_event(self, event):
            # Simulate a corrupt recovery proposal per verdict.
            fn = self.subs.get("recovery.proposed")
            if fn:
                fn(SimpleNamespace(payload={
                    "failure_class": f"cls password: {SECRET}" + "x" * 500,
                    "chosen": "false"}))

    bench = RecoveryBenchmark.__new__(RecoveryBenchmark)
    bench._kernel = Kernel()
    bench._proposals = []
    bench._kernel.subscribe("recovery.proposed", bench._capture)
    from friday.verification.publisher import VerificationEventPublisher
    bench._publisher = VerificationEventPublisher(kernel=bench._kernel)
    metrics = bench.run()
    assert metrics.proposals > 0
    assert metrics.actionable == 0
    assert metrics.recovery_rate == 0.0
    assert SECRET not in json.dumps(metrics.to_payload())
    assert all(len(k) <= 64 for k in metrics.by_failure_class)


def test_recovery_metrics_payload_sanitised():
    from friday.benchmarks.recovery import RecoveryMetrics
    m = RecoveryMetrics(total_failures=-1, proposals="false",
                        actionable=99,
                        by_domain={f"d password: {SECRET}": -2, "ok": 3},
                        by_failure_class={"x" * 5000: 1})
    payload = m.to_payload()
    assert payload["total_failures"] == 0
    assert payload["proposals"] == 0
    assert payload["actionable"] == 0
    assert SECRET not in json.dumps(payload)
    assert all(len(k) <= 64 for k in payload["by_failure_class"])
    assert SECRET not in m.to_markdown()


# --- perception/types --------------------------------------------------------
def test_browser_element_attributes_secret_values_redacted():
    from friday.perception.types import BrowserElement
    el = BrowserElement(
        tag="input", text="field", role="textbox", clickable=True,
        attributes={"label": f"password: {SECRET}",
                    "data": {"nested": f"password: {SECRET}"},
                    "title": SECRET})
    assert SECRET not in json.dumps(el.attributes)


def test_bounding_box_contains_invalid_point():
    from friday.perception.types import BoundingBox
    box = BoundingBox(0, 0, 10, 10)
    assert box.contains(math.nan, 5) is False
    assert box.contains("5", 5) is False
    assert box.contains(True, 5) is False
    assert box.overlaps(None) is False
    assert box.contains(5, 5) is True


# --- perception/world_state --------------------------------------------------
def test_world_state_summary_redacted_and_strict():
    from friday.perception.types import WindowInfo
    from friday.perception.world_state import DerivedFacts, WorldState
    state = WorldState(
        timestamp=-5, build_duration_ms=math.nan,
        active_window=WindowInfo(f"title password: {SECRET}", "app", 1),
        browser_url=f"https://user:{SECRET}@example.com/x?token=abc",
        browser_title=f"t password: {SECRET}",
        browser_connected="false",
        derived=DerivedFacts(possible_login_screen="false"),
        sources_used=["browser", None],
        ui_elements="not-elements",
        cursor_position=(math.nan, "x"))
    summary = state.to_summary()
    assert SECRET not in json.dumps(summary, default=str)
    assert summary["derived"]["login"] is False
    assert state.browser_open is False
    assert state.ui_elements == []
    assert state.timestamp == 0.0
    assert summary["sources"] == []
    assert state.all_text == ""
    assert state.diff_from(None)["hash_changed"] is True


def test_world_state_builder_string_elements_not_chars():
    from friday.perception.world_state import WorldStateBuilder
    builder = WorldStateBuilder()
    builder.add_ui_elements("button")
    builder.add_ocr_regions("text")
    builder.set_browser_state("https://example.com", "t", "elements",
                              connected="false")
    state = builder.build()
    assert state.ui_elements == [] and state.ocr_regions == []
    assert state.browser_elements == []
    assert state.browser_connected is False


# --- observability/failure_log ------------------------------------------------
def test_failure_log_redacts_ids_and_class():
    from friday.observability.failure_log import FailureLogSubscriber
    records = []

    class Logger:
        def log(self, level, msg, *args, **kwargs):
            records.append((msg % args if args else msg, kwargs))

    sub = FailureLogSubscriber(logger=Logger())
    event = SimpleNamespace(
        event_type="recovery.proposed",
        payload={"failure_class": f"cls password: {SECRET}",
                 "level": 9, "goal_id": f"g password: {SECRET}"},
        source=f"src password: {SECRET}",
        correlation_id=f"c password: {SECRET}", logical_time=-3)
    sub._on_event(event)
    assert records
    blob = json.dumps(records, default=str)
    assert SECRET not in blob
    assert records[0][1]["extra"]["logical_time"] == 0


# --- verification/evidence ------------------------------------------------------
def test_collect_evidence_bounded_generator_and_none():
    from friday.perception.world_state import WorldState
    from friday.verification.evidence import collect_evidence
    consumed = []

    def gen():
        for i in range(100000):
            consumed.append(i)
            yield SimpleNamespace(text=f"element {i}")

    after = WorldState(timestamp=1.0)
    after.ui_elements = gen()
    before = WorldState(timestamp=1.0)
    ev = collect_evidence(before, after)
    # Bounded across all helpers (10k count + 3x5k scans), never
    # the whole 100k generator.
    assert len(consumed) <= 30000
    assert ev.raw["after_elements"] <= 10000
    ev2 = collect_evidence(None, None)
    assert ev2.state_changed is False


# --- benchmarks/agent_desktop ---------------------------------------------------
def test_agent_desktop_malformed_task_not_pass():
    from friday.benchmarks.agent_desktop import DesktopTask, run_benchmark
    out = run_benchmark(
        ["not-a-task", DesktopTask(f"t password: {SECRET}", "goal")],
        lambda task: {"ok": True, "evidence": "done", "steps": 1})
    assert out["total"] == 2
    assert out["passed"] == 1
    assert SECRET not in json.dumps(out)


# --- hardening/import_health --------------------------------------------------------
def test_import_health_bounded_generator_and_classify_guard():
    from friday.hardening.import_health import check_import_health, classify_skip
    assert classify_skip(None) is None
    assert classify_skip(42) is None
    consumed = []

    def gen():
        for i in range(100000):
            consumed.append(i)
            yield f"mod{i}.__main__"

    result = check_import_health(gen())
    assert len(consumed) <= 20001
    assert result["total"] <= 20000


