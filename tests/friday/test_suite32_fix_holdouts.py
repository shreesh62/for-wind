"""Suite32 fix holdouts (VM only, fakes).

Suite32 at bd4fc8fd failed exactly four neighbours of the
run38/suite31 panel-timeout and suite30 app-locative work.
Auditing them showed no production regression: the fourth
panel timer is api()'s bounded one-shot abort (always
cleared), structured error detail handling moved beyond a
fixed 1600-char test prefix, the wizard summary setup read
gained its 15s bound, and a generic form container with no
field/value identity now declines instead of typing the
literal field noun.  These unseen cases pin the final
output, not just the inventory strings.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from friday.brain.planner import GoalPlanner

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(
    encoding="utf-8")
SCRIPT = HTML.split("<script>", 1)[1].split(
    "</script>", 1)[0]


def _api_source() -> str:
    return "async function api(" + SCRIPT.split(
        "async function api(", 1)[1].split(
            "\nlet profile", 1)[0]


def _run_node(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node unavailable")
    proc = subprocess.run(
        [node, "-e", body], capture_output=True, text=True,
        encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_api_structured_detail_and_timer_cleanup_executed():
    out = _run_node("""
const key = "";
let fetchImpl = null;
const fetch = (...args) => fetchImpl(...args);
const realSetTimeout = setTimeout;
const realClearTimeout = clearTimeout;
let timersCreated = 0, timersCleared = 0;
globalThis.setTimeout = (fn, delay) => {
  timersCreated += 1;
  return realSetTimeout(fn, delay);
};
globalThis.clearTimeout = timer => {
  timersCleared += 1;
  return realClearTimeout(timer);
};
""" + _api_source() + """
const errorBody = (status, detail) => async () => ({
  ok: false, status,
  json: async () => ({detail}),
  text: async () => JSON.stringify({detail}),
});
(async () => {
  const results = {};
  const cases = {
    validation: [422, [
      {msg: "name is required"},
      {message: "pincode must be six digits"},
      "district is unknown",
      {unexpected: true},
    ]],
    typed: [409, {message: "setup already finished"}],
    nested: [400, {detail: "profile name is taken"}],
    plain: [404, "setup item not found"],
    empty: [503, null],
  };
  for (const [name, [status, detail]] of
       Object.entries(cases)) {
    fetchImpl = errorBody(status, detail);
    try {
      await api("/api/panel/setup", {timeoutMs: 60000});
      results[name] = {threw: false};
    } catch (e) {
      results[name] = {threw: true, status: e.status,
        message: e.message};
    }
  }
  fetchImpl = async () => ({
    ok: true, status: 200,
    json: async () => ({ok: true}),
    text: async () => '{"ok":true}',
  });
  results.success = await api("/api/panel/setup",
    {timeoutMs: 60000});
  results.timers = {created: timersCreated,
    cleared: timersCleared};
  console.log(JSON.stringify(results));
})();
""")
    assert out["validation"] == {
        "threw": True, "status": 422,
        "message": ("name is required; "
                    "pincode must be six digits; "
                    "district is unknown")}
    assert out["typed"]["message"] == \
        "setup already finished"
    assert out["typed"]["status"] == 409
    assert out["nested"]["message"] == \
        "profile name is taken"
    assert out["plain"]["message"] == \
        "setup item not found"
    assert out["empty"]["message"] == \
        "/api/panel/setup -> 503"
    assert all("[object Object]" not in str(v)
               for v in out.values())
    assert out["success"] == {"ok": True}
    # Five error paths plus success: every bounded api timer
    # was created once and cleared once, never left to fire
    # against a later request.
    assert out["timers"] == {"created": 6, "cleared": 6}


@pytest.mark.parametrize("text", [
    "form madhe nav taka",
    "form madhe Aarav taka",
    "document madhe nav taka",
    "page madhe address taka",
    "browser madhe hello liha",
    "district madhe Nashik liha ani form madhe nav taka",
])
def test_generic_container_without_field_identity_declines(
        text):
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or (
        not plan.steps and plan.needs_model), (
            text, plan.steps if plan else None)


@pytest.mark.parametrize("text,field,value", [
    ("surname madhe Deshmukh liha", "surname", "Deshmukh"),
    ("taluka madhe Mulshi liha", "taluka", "Mulshi"),
    ("email madhe aarav@example.com liha", "email",
     "aarav@example.com"),
])
def test_named_field_fill_still_exact(text, field, value):
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and plan.steps, text
    typed = [s for s in plan.steps if s.action == "type"]
    assert [(s.target, s.text, s.expect) for s in typed] == [
        (field, value, f"form:field:{field}={value}")]


def test_two_taka_fills_are_two_exact_fields():
    plan = GoalPlanner().heuristic_plan(
        "district madhe Nashik taka ani "
        "surname madhe Deshmukh taka")
    assert plan is not None and plan.steps
    typed = [s for s in plan.steps if s.action == "type"]
    assert [(s.target, s.text, s.expect) for s in typed] == [
        ("district", "Nashik",
         "form:field:district=Nashik"),
        ("surname", "Deshmukh",
         "form:field:surname=Deshmukh")]


@pytest.mark.parametrize("text", [
    # Implied first fill verb: still a compound instruction,
    # never one structured value containing the second clause.
    "district madhe Nashik ani surname madhe Patil taka",
    "name madhe Aarav ani district madhe Nashik liha",
])
def test_implied_compound_fill_declines_not_pollutes(text):
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or (
        not plan.steps and plan.needs_model), (
            text, plan.steps if plan else None)


def test_free_text_locative_sentence_still_types():
    plan = GoalPlanner().heuristic_plan(
        "message madhe Pune madhe paus ahe liha")
    assert plan is not None and plan.steps
    typed = [s for s in plan.steps if s.action == "type"]
    assert [(s.target, s.text) for s in typed] == [
        ("message", "Pune madhe paus ahe")]


def test_wizard_summary_setup_read_is_bounded_in_place():
    summary = SCRIPT.split(
        "async function loadWizardSummary()", 1)[1].split(
            "async function ", 1)[0]
    call = summary.index('api("/api/panel/setup"')
    assert "{timeoutMs: 15000}" in summary[call:call + 120]
    # The bound belongs to this read, not a later call that
    # happens to share the wizard segment.
    assert summary.index("{timeoutMs: 15000}") < \
        summary.index("const items")
