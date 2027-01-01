"""Stream G: talking-speed gate + F §6 mechanism patches.

Doctor JSON, snapshot-scoped refs, candidate scores, StepResult
delivery/effect/escalation, selector-first replay self-heal once,
verify-poll pacing, benchmark harness smoke. No network/secrets.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from friday.benchmarks.speed import percentile, run_benchmarks  # noqa: E402
from friday.hardening.doctor import doctor_report, main as doctor_main  # noqa: E402
from friday.human.executor import HumanOperator  # noqa: E402
from friday.human.perception import Element, Observation  # noqa: E402
from friday.human.routines import RoutineStep, RoutineStore  # noqa: E402
from friday.profile.autonomy import ProfileGate  # noqa: E402
from friday.profile.model import Profile  # noqa: E402


def obs(rows, title="Inbox", url="https://example.test/"):
    return Observation("browser", title, url, tuple(
        Element(ref=f"e{i}", role=r, name=n,
                attrs={"selector": sel} if sel else {})
        for i, (r, n, sel) in enumerate(rows)), "text", source="fake")


class Site:
    name = "browser"

    def __init__(self, pages):
        self.pages = pages
        self.url = "about:blank"
        self.values = {}
        self.actions = []
        self.observes = 0

    def observe(self):
        self.observes += 1
        title, rows, text = self.pages.get(
            self.url, ("Blank", [], ""))
        els = tuple(Element(
            ref=f"e{i}", role=r, name=n,
            value=self.values.get(n, ""),
            attrs={"selector": sel} if sel else {})
            for i, (r, n, sel) in enumerate(rows))
        return Observation("browser", title, self.url, els,
                           text + " " + " ".join(
                               self.values.values()), source="fake")

    def open(self, target):
        self.actions.append(("open", target))
        self.url = target

    def click(self, element):
        self.actions.append(("click", element.label))
        nxt = {("https://example.test/", "Compose"): "compose",
               ("compose", "Send"): "sent"}.get(
                   (self.url, element.label))
        if nxt:
            self.url = nxt

    def type_text(self, element, text):
        self.actions.append(("type", element.label if element else "",
                             text))
        if element is not None:
            self.values[element.name] = text

    def press_key(self, key):
        self.actions.append(("key", key))

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "fake"


def operator(site, tmp_path, **kw):
    profile = Profile(user_name="Test", autonomy_preset="limitless")
    return HumanOperator(site, ProfileGate(profile),
                         routines=RoutineStore(tmp_path),
                         pace_seconds=kw.pop("pace_seconds", 0),
                         sleeper=kw.pop("sleeper", lambda s: None), **kw)


def gmail():
    return Site({
        "https://example.test/": ("Inbox", [
            ("button", "Compose", "#compose"),
            ("textbox", "Search mail", "#search")], "Inbox"),
        "compose": ("New Message", [
            ("textbox", "Recipients", "#to"),
            ("button", "Send", "#send")], "New Message"),
        "sent": ("Inbox", [("button", "Compose", "#compose")],
                 "Inbox Message sent"),
    })


# ---------------------------------------------------------------- doctor
def _statuses(report):
    return {c["name"]: c["status"] for c in report["checks"]}


def test_doctor_safe_posture_no_fail_and_json_serialisable():
    # Safe posture needs a known install kind: signing
    # claimed beside an unknown/absent install is warn
    # (crazy200/220), never ok.
    report = doctor_report(
        auth_enabled=True, toggles={"email": True},
        installer_signed=True,
        install={"kind": "installer",
                 "profile_writable": True,
                 "degraded_notices": []})
    assert report["status"] == "warn"
    assert report["counts"] == {"ok": 9, "warn": 1, "fail": 0}
    assert report["counts"]["fail"] == 0
    json.dumps(report)


def test_doctor_each_bad_fact_flips_its_check():
    base = dict(auth_enabled=True, toggles={}, installer_signed=True)
    assert _statuses(doctor_report(**base))["telemetry"] == "ok"
    bad = doctor_report(**base, telemetry_enabled=True)
    assert _statuses(bad)["telemetry"] == "fail"
    assert bad["status"] == "fail"
    exposed = doctor_report(bind_host="0.0.0.0", auth_enabled=False,
                            toggles={})
    assert _statuses(exposed)["bind"] == "fail"
    assert _statuses(exposed)["auth"] == "fail"
    unknown = doctor_report(toggles={})
    assert _statuses(unknown)["installer_signing"] == "warn"


def test_doctor_tampered_audit_chain_fails(tmp_path):
    from friday.repair import AuditTrail
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    trail.record("test", x=1)
    good = doctor_report(auth_enabled=True, toggles={},
                         audit_path=path)
    assert _statuses(good)["audit_chain"] == "ok"
    path.write_text(path.read_text(encoding="utf-8").replace('"x": 1', '"x": 2'), encoding="utf-8")
    bad = doctor_report(auth_enabled=True, toggles={},
                        audit_path=path)
    assert _statuses(bad)["audit_chain"] == "fail"


def test_doctor_output_has_no_secret_values_and_cli_exit_codes(capsys):
    report = doctor_report(
        auth_enabled=True,
        toggles={"password is hunter2secret": True})
    assert "hunter2secret" not in json.dumps(report)
    assert doctor_main(["--json", "--auth", "on"]) == 0
    capsys.readouterr()
    assert doctor_main(["--json", "--bind", "0.0.0.0",
                        "--auth", "off"]) == 1


# ------------------------------------------------------- scoped refs
def test_snapshot_scoped_refs_and_stale_refusal():
    first = obs([("button", "Compose", "#c")])
    second = obs([("button", "Compose", "#c")])
    ref = first.elements[0].ref
    assert ref.startswith(f"@{first.snap_id}:e0")
    assert first.resolve_ref(ref).label == "Compose"
    with pytest.raises(LookupError, match="STALE_REF"):
        second.resolve_ref(ref)
    with pytest.raises(LookupError, match="STALE_REF"):
        first.resolve_ref("e0")  # bare refs refuse too


def test_candidates_scored_and_sorted():
    page = obs([("button", "Send", ""), ("button", "Send later", ""),
                ("button", "Settings", ""), ("link", "Sent", "")])
    cands = page.candidates("Send")
    assert cands[0] == {"ref": page.elements[0].ref, "label": "Send",
                        "role": "button", "score": 1.0,
                        "bounds": [], "state": {}}
    assert [c["score"] for c in cands] == sorted(
        (c["score"] for c in cands), reverse=True)
    assert all(c["ref"].startswith("@") for c in cands)


# ------------------------------------------------- executor mechanisms
def test_ambiguous_asks_with_candidates_without_retry_tax(tmp_path):
    site = Site({"https://example.test/": ("Inbox", [
        ("button", "Send", "#a"), ("button", "Send", "#b")],
        "Inbox")})
    op = operator(site, tmp_path)
    result = op.run("click send", "browser", [
        RoutineStep("open", "https://example.test/", expect="Inbox"),
        RoutineStep("click", "Send")],
        preapproved=True)  # ambiguity is under test
    assert result.ok is False and result.status == "needs_choice"
    step = result.steps[-1]
    assert step.attempts == 1  # no blind retries on ambiguity
    assert step.escalation == "ask" and step.effect == "none"
    assert len(step.candidates) == 2
    assert all(c["score"] == 1.0 for c in step.candidates)
    assert ("click", "Send") not in site.actions  # never guessed
    assert step.to_dict()["candidates"] == \
        list(step.candidates)
    assert [(c["label"], c["role"], c["score"])
            for c in step.candidates] == [
        ("Send", "button", 1.0), ("Send", "button", 1.0)]


def test_step_result_delivery_effect_fields(tmp_path):
    site = gmail()
    op = operator(site, tmp_path)
    result = op.run("open inbox", "browser", [
        RoutineStep("open", "https://example.test/", expect="Inbox")])
    assert result.ok is True
    step = result.steps[0]
    assert (step.delivery, step.effect, step.escalation) == \
        ("foreground", "confirmed", "")


def test_selector_first_replay_and_learned_selector(tmp_path):
    site = gmail()
    op = operator(site, tmp_path)
    result = op.run("compose mail", "email", [
        RoutineStep("open", "https://example.test/", expect="Inbox"),
        RoutineStep("click", "Compose", expect="New Message")])
    assert result.ok is True, result.detail
    learned = op.routines.get("compose mail")
    assert learned.steps[1].selector == "#compose"
    # Replay under the same layout hash: selector-first hit.
    site.url = "about:blank"
    replay = op.run("compose mail", "email")
    assert replay.ok is True and replay.via_routine is True, replay.detail
    # Selector never bypasses the layout fence: renamed label =
    # changed layout = refuse blind replay, re-plan instead.
    site.pages["https://example.test/"] = ("Inbox", [
        ("button", "Write", "#compose")], "Inbox")
    site.url = "about:blank"
    fenced = op.run("compose mail", "email")
    assert fenced.ok is False
    assert "layout changed" in fenced.detail


def test_selector_miss_self_heals_once_then_refuses(tmp_path):
    site = gmail()
    op = operator(site, tmp_path)
    step = RoutineStep("click", "Compose", expect="New Message",
                       selector="#gone")
    result = op.run("heal", "email", [
        RoutineStep("open", "https://example.test/", expect="Inbox"),
        step])
    assert result.ok is True, result.detail
    assert step.selector == "#compose" and step.selector_healed
    # Second stale selector after heal: refuse, do not label-guess.
    site2 = gmail()
    op2 = operator(site2, tmp_path)
    healed = RoutineStep("click", "Compose", selector="#gone2",
                         selector_healed=True)
    result2 = op2.run("heal2", "email", [
        RoutineStep("open", "https://example.test/", expect="Inbox"),
        healed])
    assert result2.ok is False
    assert ("click", "Compose") not in site2.actions


def test_exact_step_selector_cannot_click_different_person(tmp_path):
    site = Site({"https://example.test/": ("Inbox", [
        ("button", "jasleen.k", "#person")], "Messages")})
    op = operator(site, tmp_path)
    step = RoutineStep("click", "jasleen", exact=True,
                       selector="#person")
    result = op.run("dm", "messaging", [
        RoutineStep("open", "https://example.test/"), step])
    assert result.ok is False
    assert ("click", "jasleen.k") not in site.actions


def test_routine_record_strips_selector_for_dm_and_password(tmp_path):
    store = RoutineStore(tmp_path)
    store.record("dm:instagram:jasleen", "messaging", [
        RoutineStep("type", "Message...", text="hi", selector="#msg")])
    assert store.get("dm:instagram:jasleen").steps[0].selector == ""
    store.record("login", "browser", [
        RoutineStep("type", "Password", text="", selector="#pw")])
    assert store.get("login").steps[0].selector == ""


def test_verify_poll_removes_pacing_tax_on_fast_surface(tmp_path):
    import statistics
    import time as _time
    steps = lambda: [  # noqa: E731 - fresh steps per run
        RoutineStep("open", "https://example.test/", expect="Inbox"),
        RoutineStep("click", "Compose", expect="New Message")]
    # Warm first: a cold first run pays lazy imports and the
    # routine-store fsync, which on the Windows runner alone
    # exceeded the old single-shot 0.15s wall budget (0.425s)
    # with zero pacing sleeps requested.  The pacing tax is
    # the sleep the executor asks for, so measure that
    # directly, and take the wall time as a warm median.
    warm = operator(gmail(), tmp_path, pace_seconds=0.15,
                    sleeper=_time.sleep)
    assert warm.run("fast compose", "email", steps()).ok is True
    sleeps = []

    def recording_sleep(seconds):
        sleeps.append(seconds)
        _time.sleep(seconds)

    elapsed_runs = []
    for _ in range(3):
        op = operator(gmail(), tmp_path, pace_seconds=0.15,
                      sleeper=recording_sleep)
        t0 = _time.perf_counter()
        result = op.run("fast compose", "email", steps())
        elapsed_runs.append(_time.perf_counter() - t0)
        assert result.ok is True, result.detail
    # Old blind pace slept 0.15s per step (>=0.30s total);
    # verify-poll on a fast surface requests no pace sleep.
    assert sum(sleeps) < 0.15, sleeps
    assert statistics.median(elapsed_runs) < 0.15, elapsed_runs


def test_layout_hash_cached_and_stable():
    page = obs([("button", "Compose", "#c")])
    first = page.layout_hash
    assert isinstance(first, str) and len(first) >= 8
    assert page.layout_hash == first  # cached, stable
    assert page._hash_cache["layout"] == first
    same = obs([("button", "Compose", "#c")])
    assert same.layout_hash == first
    different = obs([("button", "Send", "#s")])
    assert different.layout_hash != first


# ------------------------------------------------------------ bench
def test_percentile_math():
    assert percentile([], 50) == 0.0
    assert percentile([10.0], 95) == 10.0
    assert percentile([0.0, 100.0], 50) == 50.0
    assert percentile(list(range(101)), 95) == 95.0


def test_benchmark_harness_smoke_and_targets():
    report = run_benchmarks(reps=4)
    stages = report["stages"]
    for name in ("wake_frame_cpu", "vad_endpoint_hangover", "parser",
                 "fastpath_route", "dm_macro_parse",
                 "tts_first_audio_overhead", "snapshot_300el",
                 "terminal_classify", "memory_recall_500"):
        assert name in stages, name
        assert stages[name]["p95_ms"] >= stages[name]["p50_ms"] >= 0
    assert stages["vad_endpoint_hangover"]["p50_ms"] == 640.0
    assert report["stt"]["threads"]["laptop_7520u"] == 8
    # Only the failing targets: the full dict truncates
    # in the assertion repr and hides which stage failed.
    assert report["all_targets_ok"] is True, {
        k: v for k, v in report["targets"].items() if not v["ok"]}
