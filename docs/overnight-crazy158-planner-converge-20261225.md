# crazy158 — Duplicate planner layers converged behind executor_core

Date 2026-12-25, VM-only, fakes only. Build-first: every planner
feature stays; only the planner-exit validation was unified.

## Audit: friday/planner/ vs friday/brain/planner.py

- `friday/brain/planner.py` GoalPlanner (5,343 lines) is the
  Step IR planner: fastpath, learned routines, heuristic clause
  grammar, desktop routines, model decomposition (`_parse`),
  prohibition and step-toggle gating. It emits `Plan` of
  `RoutineStep` (`ACTIONS`) for HumanOperator. Production
  importers: panel (`plan_sync`/`heuristic_plan`), warmup,
  brain `__init__` re-exports.
- `friday/planner/` is the capability planner family:
  `operator_planner.OperatorPlanner` emits `OperatorPlan` of
  `OperatorStep` (`ToolCapability`) for legacy GoalExecutor via
  `friday/operator.py`; siblings are live features, not dupes:
  `goal_parser`, `requirements`, `repair` (also recovery
  engine), `llm_decomposer`, `query_extractor`, `send_lane`
  (recipient/body/exact binding), `_constraints` (shared by
  brain planner, bridge, executor, conversation).
- Vocabularies are disjoint and both lanes live, so neither
  layer is deleted or force-fit into the other; deleting either
  removes features (heuristic grammar/model IR on one side,
  capability/requirements/repair/send binding on the other).

## Divergence found (probe before fix, fakes)

- Brain `Plan` presented corrupt output as valid
  (`needs_model=False`, serialised by `to_dict`): unknown action
  (`teleport`), bypass claim (`approved=True`, incl. poisoned
  learned-routine steps), string flag (`exact="false"`),
  oversized target, aliased duplicate step object, and a
  malformed step silently dropped leaving a partial plan.
  OperatorPlan already marked its equivalents `incomplete`.
- `OperatorPlanner.plan` appended steps after `OperatorPlan`
  construction, so its `__post_init__` fence never saw them:
  decomposer parameters `{"skip_verify": True}` produced a
  plan with `incomplete=False`. Bypass attrs/parameter keys on
  a directly-constructed OperatorPlan were likewise unmarked,
  and mutating parameters after completion kept
  `is_complete=True`/`progress=1.0`.

## Convergence

`executor_core.validate_planner_output(steps, lane)` is the one
planner-exit validation: `lane="step_ir"` (cap 64, strict
`validate_plan` rules) and `lane="capability"` (cap 100,
`validate_capability_steps` rules). Planner output is stricter
than executor input only on honesty: a missing/non-list step
container is corrupt output, and one step object aliased twice
is corrupt; executor fences keep their exact crazy150/151
legacy tolerance for foreign callers.

Routed through it: brain `Plan.__post_init__` (all GoalPlanner
entries: fastpath/routine/heuristic/desktop/model; invalid
output refused whole, steps cleared + `needs_model=True`, the
existing >64 precedent) and `Plan.to_dict` revalidation;
`OperatorPlan.__post_init__`, `OperatorPlanner.plan` exit, and
`is_complete`/`progress` revalidation (bypass marks
`incomplete`, steps kept for diagnosis, the invalid-capability
precedent). Tuple step containers now accepted by brain Plan,
matching OperatorPlan.

Preserved: every action/capability plannable, send binding
parameters, repeated equal-but-distinct steps, at-cap plans,
heuristic/operator goal shapes, model `_parse` output, clean
routine lane, empty-plan honesty, executor gates/verdicts
unchanged (planner validation grants nothing). No new
production module: module matrix unchanged.

Neighbour repair: crazy155's blanket `confidence` bypass claim
broke the legacy lane at base (20 crazy151 failures), because
`step.confidence` is a legitimate input GoalExecutor feeds its
own permission gate. `bypass_claim(allow_confidence=True)` now
applies only on the capability lane; Step IR still refuses
confidence, and a `confidence` parameters key is a claim on
both lanes. The gate still decides; carrying the value grants
nothing.

## Caveats

- Without an LLM decomposer the operator grammar still leaves
  some goals (e.g. "check my email") incomplete with only a
  verify step; convergence does not invent capabilities.
- Plan vocabularies/verdicts remain lane-native by design;
  unifying the step IR itself would lose capability-lane
  features and is not claimed here.
- Voice remains off/last; T21 remains gated. Nothing here
  touches the PC, sends, payments, or secrets.
