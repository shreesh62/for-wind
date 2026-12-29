# Crazy147 planner -> atomic step IR -> executor audit (2026-12-25)

VM-only, fakes only, zero model quota, voice off, T21 gated. Base
`f6baba6b`, branch `overnight-crazy147-20261225`.

Shreesh's framing: single-command alternatives (Skydive-style) expose
one verb per call, open this / type that, and the caller stitches the
task together. JARVIS instead takes the high-level goal ("message
someone on Instagram"), a planner decomposes it into atomic human
steps (open Chrome, click here, type there, click Send), and an
executor does the job step by step, seeing and verifying each one.
This audit maps that pipeline as it actually is, compares the two
shapes, and records the gaps the crazy147 holdouts found and fixed.

## The pipeline as built

### Planner (`friday/brain/planner.py`, GoalPlanner)

Cheapest first, model last:

1. Fast path (`friday/profile/fastpath.py` + `friday/human/fast_steps.py`):
   everyday commands mapped deterministically to steps, microseconds.
2. Learned routine (`friday/human/routines.py` RoutineStore): a past
   verified success replayed as steps, layout-hash fenced.
3. Deterministic heuristic grammar (the bulk of planner.py): clause
   grammar for compound goals, site/app opens, search, media,
   calculator, terminal, file ops, text edit, messaging shapes. This
   is where most "message X" / "play Y" goals become steps today,
   without any model call.
4. Desktop routines (`friday/human/desktop_routines.py`) for basic
   app/media/volume shapes the grammar does not parse.
5. Model decomposition, only for genuinely novel goals: privacy
   routed (`classify_privacy`, screen/memory context raises the
   class), system prompt offers the closed action vocabulary, user
   prompt frames screen/memory as data not instructions and defuses
   forged section labels. Output is validated step by step in
   `GoalPlanner._parse` before anything touches the laptop.
6. Honest failure: no eligible model or no usable steps returns an
   empty plan with `needs_model=True`, never a guessed plan.

Plan-level guards: toggle inferred from the goal with negated
clauses stripped and highest-risk surface winning; after a model
plan, the toggle is raised to the surface the steps actually touch
(a "book a flight" plan whose steps click Pay is shopping work);
a model plan violating a goal prohibition ("do not email") is
rejected whole; plans over 64 steps are refused, not truncated.

### Step IR (`friday/human/routines.py` RoutineStep)

One dataclass is the whole intermediate representation:
`action, target, text, expect` plus runtime fences (`exact`,
`preserve_draft`, `selector`, `aria_label`, `layout_hash`,
`allow_submit_keys`, `only_if_value`, `optional`). The action
vocabulary is closed (`friday/human/executor.py` ACTIONS): the
atomic operator verbs `open/click/type/key/scroll/wait/read/
screenshot`, OS verbs `media/volume/brightness/settings_toggle`,
and file verbs as distinct actions so the gate sees the real verb
(`delete_file` is not a generic mutate). `expect` is the per-step
proof obligation: text that must be read back after the step.
There is no dataflow binding between steps (see gaps), no
coordinates in the IR (targets are labels/URLs/app ids, grounded
against the live screen at execution time), and no branching:
a plan is a straight line, recovery is replan, not control flow.

### Model-step validation (`GoalPlanner._parse`)

Model output is untrusted input, validated like it:

- Container: JSON object, duplicate keys rejected, steps a list,
  at most 30 (truncation would execute a partial plan as the whole).
- Per step: action in the closed vocabulary, string fields with
  caps, secrets in target/text dropped, secret expect blanked.
- `open` targets: http(s) URLs, single-token allowlisted app ids,
  or local document paths only; other schemes, executables, UNC
  shares, embedded credentials, loopback/private/link-local hosts
  in every spelling browsers resolve (integer/octal/hex/inet_aton)
  refused.
- `type` text with raw newline/tab dropped (a submit key smuggled
  in content); the model must use an explicit key step the gates see.
- `key` targets from a closed chord list (no win+r shell escape).
- `wait` 0-30s, volume/brightness 0-1, media and settings_toggle
  vocabularies closed, file-op specs through the same strict
  validator as the deterministic grammar, confirm steps cannot
  assert their own confirmation.
- Model cannot set step flags: `optional`, `exact`,
  `allow_submit_keys`, `selector` in model JSON are ignored, so a
  model step cannot mark itself skippable or pre-grounded.

### Executor (`friday/human/executor.py`, HumanOperator)

Per step, in order: toggle gate re-checked (revocation mid-task
stops the next step), kill/cancel check, frozen consequential gate
(label-aware classifier plus payment/consequential/secret-field/
form judges; exact approval or an explicit standing rule only, a
free/notify preset never clears it), fresh observation (previous
verified after-observation reused as the next before-observation),
layout-hash fence for learned identity steps, form pre-act gate,
submit-guard reservation for submit-shaped steps, resolve target
against the live inventory (selector-first with one self-heal,
label match, fuzzy only on retry, ambiguity asks with candidates
and never guesses), act, observe again, verify.

Verify is exact, not vibes: `expect` must be newly present or
backed by a reliable structural change (already-present text is
not evidence, passive read/wait/screenshot excepted); typed text
must read back exactly; OS/file/media steps need their specific
read-back evidence shapes; surface "evidence:" claims still have
to contain the step's expect; failure wording beside a success
claim fails the step. Non-idempotent steps (click/key/type) are
never retried after acting unverified: the outcome is reported
unconfirmed instead of double-sending. Idempotent steps get up to
`max_attempts` (default 3, bounded 1-10) with fresh eyes each time.

Aggregate honesty: execution stops at the first non-optional
failure, later steps do not run, `TaskResult.to_dict` recomputes
ok from step evidence (a failed step, unconfirmed effect, or
truncated step list beside ok serialises as not ok), optional
step failures skip without failing the task but still serialise
as failed steps.

### Unknown UI and replan

Grounding failure after all attempts runs the unknown-UI hook
(`friday/human/unknown_ui.py`, wired in panel): freeze, cache
first, one docs-research round whose query contains only app name
plus step target, and a researched candidate is acted on only if
that exact label is on the live screen; identity, submit, payment
and sensitive targets never research, consequential candidates
are never clicked without exact approval.

Replan is a callback the executor accepts: on step failure it can
ask the planner for a corrected tail given the fresh observation,
filter already-completed steps, and execute the tail through the
same gates. Two honest caveats at base: the panel command path
does not pass a replan callback (replanning exists one level up,
in `friday/brain/agents.py`, one goal-level replan with failure
evidence), and inside the executor replan was reachable only from
idempotent verify failures, so the common model-plan failure, a
click/type target that is not on screen, never replanned at all.
Crazy147 fixes the executor half (below); panel wiring remains a
follow-up decision because a replan there is a model call under
the surface lock with cancel/kill semantics to settle first.

## Comparison with single-command alternatives

| | Single-command (open/type per call) | JARVIS planner -> IR -> executor |
|---|---|---|
| Who decomposes | The caller/model, one call at a time, re-deciding after every result | Planner once per goal (deterministic first, model only for novel goals); executor owns the loop |
| Cost/latency | A model round-trip per atomic action | Zero model calls for known shapes; one for a novel goal; per-step cost is observe+act+verify on the surface |
| Seeing | Caller must request a screenshot/tree and interpret it each time | Executor observes before and after every step by construction; stale labels fail grounding instead of blind-clicking |
| Verification | Caller judges whether the command worked | `expect` proof obligation per step, exact read-back, aggregate ok recomputed from evidence |
| Safety gating | Per-call allowlist at the tool boundary | Per-step frozen gate on the actual label about to be clicked, toggle revocation mid-plan, submit idempotency, secret-field fence |
| Recovery | Caller retries/replans with full context each time | Bounded attempts with fresh eyes, fuzzy repair, unknown-UI research, bounded replan tail, honest partial |
| Weakness | Flexible: any sequence, dataflow between calls is natural | Straight-line IR: no branching, no read->type binding, plan quality bounded by grammar/model decomposition; a wrong early step is caught by verify, not by re-thinking the goal |
| Failure mode | Caller loops, repeats a consequential call, or claims done | Fabricated completion is the guarded-against failure: partial plans, negated expects, duplicate consequential steps (below) |

The JARVIS shape is the right trade for Shreesh's constraints
(free models, speed near talking, real Chrome/profile, no
per-service connectors): decomposition is mostly deterministic,
the model is spent once on novelty, and the executor's see-verify
loop is what makes "done" mean the end state was read back. The
single-command shape's real advantage is dataflow and mid-task
re-decision; JARVIS answers with replan-on-failure rather than a
model in the per-step loop.

## Gaps found by crazy147 holdouts and fixed

107 unseen cases in
`tests/friday/test_overnight_crazy147_planner_ir_holdouts.py`
(invented chat/booking/form/media/doc shapes, model-step attacks,
executor fakes); 21 red at base, all green after:

1. Partial model plan executed as the whole. A dropped step (secret
   or newline type, dangerous open) left a live consequential tail:
   type dropped, Send kept, sends whatever draft already exists.
   Fix: `_parse` rejects the plan whole when a dropped step is
   followed by a context-dependent tail (consequential click, any
   key, focused-field type). Self-contained tails keep the old
   filter shape (dangerous opens filtered, a labelled replacement
   type after a dropped smuggled type still works).
2. Duplicate consequential dedupe was both too narrow and too
   broad. Too narrow: Confirm/Register/Apply duplicates survived
   (categories missed them). Too broad: dedupe was plan-wide, so
   type hi, Send, type bye, Send lost the second Send and would
   claim a two-message goal done after one. Fix: consecutive-only
   dedupe for consequential clicks/keys, identical retypes and
   identical reopens; repeats after intervening content survive.
3. Model schema holes: scroll targets outside the executor's
   closed vocabulary and empty click targets were accepted and
   failed late (or grounded on nothing). Fix: validated in
   `_parse` like every other verb.
4. Placeholder dataflow fabricated success. The IR has no
   read->type binding, so a model step typing `{{read}}` typed it
   literally and verified the literal text as success. Fix:
   placeholder tokens in model steps reject the plan honestly
   (`needs_model`), never type-and-verify a placeholder. Real
   dataflow (extract value from read evidence, substitute under
   secret/gate re-checks) is a design decision, not a patch.
5. Negated expect passed. `expect="Paid"` was satisfied by
   "Unpaid", "Connected" by "Disconnected", "sent" by "not sent
   yet": substring presence proved the opposite end state. Fix:
   negation-aware expect presence in `_verify` (glued negating
   prefixes and negation words before the occurrence do not
   count; an expect that is itself the negated phrase still
   matches), applied to before/after observations and surface
   evidence text.
6. Click/type grounding failure never replanned. Replan was
   reachable only from idempotent verify failures. Fix: one
   bounded `_replan_repair` shared by both paths, called on final
   grounding failure (the step provably never acted), tail
   validated and run through the same per-step gates with
   replan disabled (no recursion), exact-identity and optional
   steps excluded, needs-approval/killed tails propagated
   honestly, per-run budget of 3 replans.
7. No total step budget across plan fragments. Each plan/repair
   tail was capped at 500 steps, but tails could stack. Fix:
   per-run executed-step budget (500) counted in `_execute_inner`
   across routine, plan and repair tails, reset per run and
   saved/restored around nested runs.

## Remaining gaps / caveats

- Panel does not wire the executor replan callback; goal-level
  replan in agents.py is the production recovery today. Wiring
  step-level replan needs a decision on model-call latency under
  the surface lock and cancel semantics.
- No IR dataflow or branching by design; goals needing a value
  read from one surface typed into another need either grammar
  support or a designed binding, and now fail planning honestly
  instead of fabricating.
- A dropped trailing model step (nothing context-dependent after
  it) still filters and runs the rest; completeness of the goal
  rests on per-step expects, not on the dropped step.
- Executor does not dedupe consecutive identical consequential
  clicks in directly-supplied steps (two Confirm dialogs in a row
  are a legit deterministic shape); model plans are deduped in
  `_parse`, submit-shaped repeats are held by SubmitGuard.
- All proof here is fake-surface proof. Real Chrome/desktop
  grounding, timing and dialog shapes remain PC-round evidence,
  per the standing testing standard.
