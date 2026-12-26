# crazy151 — Duplicate executor lane converged behind executor_core

Date 2026-12-25, VM-only, fakes only. Architecture unchanged:
every JARVIS feature/memory/scheduler/panel/planner stays; only
the executor component's contract was tightened.

## Audit: friday/executor.py vs friday/human/executor.py

- `friday/human/executor.py` (6,386 lines) is the human operator:
  Step IR (`ACTIONS`), imported by brain/planner, human/__init__,
  human/forms, windows/operator, benchmarks.
- `friday/executor.py` (2,313 lines) is NOT dead: `GoalExecutor`
  is the legacy capability lane, sole production importer
  `friday/operator.py` (execute_plan + execute_repair), plus many
  tests and a kernel-validation probe. Its vocabulary
  (`ToolCapability`: search_web, send_message, create_file, ...)
  is disjoint from Step IR `ACTIONS`, and it owns features the
  human lane does not: registry dispatch, delivery recipient/body
  binding, exact-draft generation, repair with prior evidence,
  frozen + permission (action-gate) gating. Deleting or
  force-fitting it into Step IR would remove features, so the
  lane was converged, not retired.
- Probe before fix (fakes, dry-run): a legacy step decorated with
  `approved`/`skip_verify`/`verified`/`evidence`/`force`/etc, or
  `parameters={"approved": True}` on a send, was accepted and
  dispatched (gates still withheld the send, but the claim itself
  was silently carried, unlike the human lane which refuses the
  whole plan). Repair actions likewise.

## Convergence

`friday/human/executor_core.py` now owns the one no-bypass fence
for both lanes: `bypass_claim(step)` (step attributes and
normalised `parameters` keys) and
`validate_capability_steps(steps, source, max_steps)` (known
source, bounded plan, no caller gate/verdict claims).
`validate_plan` delegates to the same `bypass_claim`.
`GoalExecutor.execute_plan` (source `planner`) and
`execute_repair` (source `repair`, bound 50) route through it
before any dispatch; a claim anywhere refuses the whole plan,
nothing executes, success is never claimed.

Preserved exactly: legacy per-step tolerance (unknown capability
-> "not executed", non-text target -> ""), can_skip/status
semantics, duplicate-consequential dedupe, prior-failure
withholding, frozen/permission/delivery gates (confidence claims
still cannot release a send), registry dispatch, exact-draft
generation, evidence-law verdict (`_verify_goal`), and every
importer (operator, brain planner, memory, scheduler, panel
unchanged). No new production module: matrix stays 315/301/14.

## Caveats

- Verdicts remain lane-native by design: human
  `EvidenceVerdict`, legacy evidence-law `_verify_goal`; neither
  accepts a bare caller ok. Unifying the verdict type is a later
  lane, not needed for the fence.
- A bypass claim on an already-completed step now refuses the
  legacy plan (human-lane parity); callers must strip claims
  rather than replay them. No production producer emits such
  claims (audited).
- Pre-existing at base 65a4716f, untouched here: crazy120
  hygiene duplicate-set-literal failure in
  friday/conversation/live_info.py ("detail" twice).
- VM-only; no PC proof in this stream.
