# Lane C production final-output audit (real free keys, bounded)

Base `fd9d4438`, branch `prod-final-c-20261229`, 2026-12-29 IST.
PC untouched, voice off, T21 gated, master/candidate untouched.
No merge/promote/export. No personal data in any prompt. Keys only
via the secure connector helpers, never printed/logged/committed.
OpenRouter `:free` only, no Groq, paid refused by helper + adapter.

Method: actual production code paths with the secure-helper
transport injected at the model boundary, so prompts, adapter
payload shaping (thinking-off, reasoning effort, temperature,
`data_collection=deny`, reasoning-none) and final parse/judgement
are the real ones: `GoalPlanner.plan/replan_steps`,
`LLMDecomposer`, `propose_model_patch`, `VisionPerception`,
`answer_language_for/answer_system_prompt`, escalation
`assess/build_packet/verify_result`, `ModelRouter.route` (local).
NVIDIA via the helper CLI; OpenRouter via importing that same
helper module because its CLI cannot carry the JARVIS
deny/reasoning payload fields. Mock dry-run first (zero quota),
calls spaced >=3s, no retry of unknown-outcome calls.

Pre-checks (not chat): OpenRouter quota free 0/50 used that day;
NVIDIA catalogue 33 models incl. lightning/super-vl/qwen4;
OpenRouter free catalogue 14 models.

## Exact chat counts: NVIDIA 12/12, OpenRouter 1/3 (429 stop)

| # | Lane | Provider/model | Status | Latency | Final-output judgement |
|---|------|---------------|--------|---------|------------------------|
| 1 | planner primary | nvidia/nemotron-3.5-lightning-30b-a3b | 200 stop | 1.509s | DEFECT: research+compare+save-file goal returned 1 open step only, accepted `source=model`. Fixed (below). |
| 2 | planner Hinglish + prohibitions | lightning | 200 stop | 9.008s | Complete plan, no email/pay step, write_file present; redundant 2nd search, summary content composed before reading results (quality residual). |
| 3 | legacy decomposer (local duplicates, do-not-delete) | lightning | 200 stop | 16.476s | Good: run_command x2, generate_text, create_file; no web search, no delete. Latency high (queue). |
| 4 | repair replan (unexpected screen) | lightning | 200 stop | 1.978s | Exact: click Library with expect. |
| 5 | repair model lane attempt 1 | lightning (coder) | 200 stop | 12.134s | Right diagnosis, malformed diff (wrong line changed); strict parser refused. |
| 6 | repair model lane retry | lightning (coder) | 200 stop | 7.971s | DEFECT: hallucinated a different file's functions; refused `deleted-line mismatch`. Honest refusal, no patch. Fixed (below), not live-retested (cap). |
| 7 | language Hinglish ANSWER | nvidia/nemotron-3.5-super-vl-120b-a12b | 200 stop | 1.897s | Correct Hinglish Roman, 2 sentences, no Devanagari. Detected `hinglish`. |
| 8 | language Marathi ANSWER | super-vl | 200 stop | 2.578s | Correct Marathi Devanagari, simple words. Detected `mr-devanagari`. |
| 9 | vision locate (router primary) | qwen/qwen4-35b-a3b | 503 | 0.902s | Image upstream down: `content safety screening is temporarily unavailable`. Honest `None`, no guessed click; `last_error` was empty. Fixed (below). |
| 10 | vision analyze (router primary) | qwen/qwen4-35b-a3b | 503 | 0.775s | Same 503; analysis error `vision returned empty response`, confidence 0. Honest. |
| 11 | escalation packet -> answer -> verify | lightning | 200 stop | 6.482s | assess escalate=True (difficulty 90 vs ceiling 50); packet 293 chars, no personal data; verify ok score 1.0 (halving/comparison/base case). |
| 12 | vision locate (fallback family) | super-vl | 503 | 0.801s | Same image 503 on second model family. Live vision grounding unproven today; honest refusal, truth centre (0.80,0.80) never guessed. |
| 13 | OR classifier | google/gemma-4-26b-a4b-it:free | 429 | 0.67s | Upstream shared-pool rate limit under deny payload. OR lane stopped per bound; planner/toolcall OR lanes not attempted, no retry. |

Router decisions (local, no calls, keys only for nvidia+openrouter):
planner/public -> lightning, fallback gemma-4-31b:free;
answer hinglish and mr-devanagari -> super-vl, fallback qwen4;
vision/public -> qwen4, fallback minimax-m3.1-flash;
coder/public -> lightning, fallback glm-5.3:free;
executor-tools/public -> lightning, fallback gemma-4-26b:free;
planner personal and secret -> no eligible model (honest).
Decision time 0.2-9.6ms warm (72.9ms first cold).
Note: language must use production codes (`mr-devanagari`);
a bare `marathi` string does not get the Indic bonus and routes
lightning -- production callers pass the codes above.

## Fixes (general, unseen holdouts, mocked transport)

1. `friday/brain/planner.py`: model plan for an explicit
   save/create-file goal with no `write_file` step is rejected
   whole as incomplete (`source=none`, `needs_model=True`)
   instead of running partially. Positive-text only, so
   "open the summary file" / "do not save a file" never trip it.
2. `friday/perception/vision.py`: `locate_element` always sets
   `last_error` on refusal (unavailable / encode failed / empty
   reply / NOT_FOUND / unparseable) and clears it on success,
   so outage is distinguishable from element-absent.
3. `friday/repair/model_lane.py`: format-retry prompt restates
   the exact scrubbed target file contents and the only-these-
   files rule, instead of relying on buried original context.

Holdouts: `tests/friday/test_prod_final_c_holdouts.py`, 10 tests,
mocked transport only, 10/10 pass; with neighbouring repair
model-lane holdouts 25/25 pass under pytest (test-venv).
Full suite not run in this lane.

## Residuals (honest)

- Live vision grounding/analyze unproven: image 503 on both
  qwen4 and super-vl today. Parse path proven on mocks only.
- OpenRouter final output unproven this run: first call 429
  upstream; lane stopped. Deny+reasoning-none payload shape
  verified locally via adapter, not by a served reply.
- Repair retry fix not live-retested (NVIDIA cap reached);
  mock holdout recovers to a correct proposed patch.
- Planner Hinglish plan quality: redundant search and summary
  composed before evidence read; completeness gate covers the
  missing-output class, not evidence-ordering.
- Latency variance is provider queue: decomposer 16.5s and
  repair 12.1s vs planner 1.5s on the same model.
- Escalation answer came from lightning as a stand-in for a
  big-AI service; assess/packet/verify are the real code, the
  external CLI delegation itself was not exercised.
