# Observer41 documented-gap closure (2026-12-25, VM only)

Base `b0d8a9ef`, branch `overnight-observer41-20261225`.
Holdouts: `tests/friday/test_overnight_observer41_holdouts.py`
(13; 11 failed pre-fix, 1 same-profile resume passed, panel
holdout added with the wiring). Fakes only, no quota, voice
off, T21 untouched, no PC contact.

## 1. Observer live-read: stub -> live preview, open_changed honest-off

- `run_observation` (friday/memory_import/observer.py) is the
  only surface-touching executor and is structurally read-only:
  snapshot/read_preview/open_chat on an injected surface, no
  send path exists. Consent is re-checked before the snapshot,
  before every chat read, and before every sink write; a flip
  stops the run and discards the in-flight read. Warning/
  challenge/logout state, platform/chat identity mismatch,
  exclusions, and chat/message/time caps all stop or refuse
  with a typed status. Observed text is redacted before the
  sink; the sink is the candidate store (review decides truth,
  exclusions/tombstones apply), never direct memory.
- Production surface (`ObservationSurfaceAdapter` + panel
  `/observer/run-once`): preview-only snapshot of the
  already-open page, host must be exactly web.whatsapp.com /
  instagram.com, rows parsed only from list-role elements
  (name+preview), generic nav labels skipped, zero parseable
  rows reported as zero chats. It never navigates, clicks, or
  opens a thread, so observing sends no seen receipt. Domain
  toggles (`memory.domain_whatsapp/instagram`) gate per
  platform on top of messaging + people-learning + risk
  acceptance. No surface attached still returns `plan_only`.
- Exact remaining blocker: `open_changed` is NOT wired on the
  production surface. Clicking a thread open sends seen/
  blue-tick state and thread attribution cannot be verified
  from a snapshot alone; it stays honest-off (typed refusal)
  until a PC proof verifies identity end-state on the real
  surface. The executor supports it against a surface that
  can prove identity, and holdouts cover that path with fakes.
  Live IG/WA reading still needs PC sign-in + toggles, and
  row parsing on the real DOM is unproven until that PC run.

## 2. Agent resume / parallel research: production, identity-bound

- Resume was already daemon-wired (maintenance tick ->
  `_resume_agents` -> `resume_incomplete`); the gap was
  identity. Checkpoints now carry a stamp hashed from a
  per-profile token file (`.agent-identity`); resume, retry,
  same-id run_goal, and checkpoint writes all re-verify it.
  Copying `brain.db` alone into another profile strands its
  tasks with a typed detail instead of executing under the
  wrong profile's toggles/approvals/memory; copying the whole
  profile keeps the token and resumes. Legacy unstamped rows
  strand honestly (re-issue). Daemon classification now uses
  the same stranding rules (identity, corrupt/truncated,
  landed-unknown execute) for its notify/resume split.
- Parallel research is in the production gather path:
  `web_search.gather` fetches source pages concurrently
  (bounded pool of 4, each fetch still pinned/capped) and
  records evidence in source order. `research_parallel`
  remains the bounded multi-query fan-out in the agents layer.

## 3. DNS-rebinding resolve-and-pin: every outbound fetch lane

`pinned_fetch` already covered search/gather + cloud queue.
This pass added `pinned_stream` (incremental, capped,
redirect-validating) and routed every remaining lane through
resolve+validate+pin; a holdout greps production code so no
`urlopen(`/generic-opener/httpx lane can silently return:

- provider sync transport + SSE stream transport (plain http
  refused except loopback; credential headers stripped
  cross-host; body never replayed cross-origin),
- legacy NVIDIA provider (httpx removed from the lane),
- voice model downloads (streaming, Range preserved, https
  downgrade refused, per-spec cap + sha256 still the gate),
- embeddings/reranker POST (loopback or Cloudflare, no
  redirects followed),
- local catalogue + Ollama show probes, CDP /json/version
  probe (loopback-pinned, no redirects, capped).

Loopback lanes pin `localhost` to 127.0.0.1 without a DNS
lookup, so a poisoned hosts entry cannot steer "local"
traffic off-box. Direct pinned connections ignore proxy env
by construction; a proxy-only network fails these fetches
closed instead of bypassing the pin.

Exact remaining residual: navigation inside the user's real
Chrome cannot be pinned from here (Chrome resolves DNS
itself, possibly via DoH). Browser opens keep the literal
guard plus a resolved-private pre-check; a hostname that
rebinds between that check and Chrome's own lookup remains
possible. That is user-directed navigation in their own
browser, documented in friday/safety/web_fetch.py, not
claimed fixed.

## Overlaps for integration

Siblings suite6 (full-suite) and suite38 run separately.
This branch touches panel.py (observer endpoint + lock),
daemon/core.py (resume classification), web_search.py
(parallel fetch), wiring.py + embeddings + onboarding +
router adapter + nvidia provider + chrome_profiles (pinned
lanes), brain/agents.py (identity), memory_import observer,
and neighbour fakes that mocked the removed httpx/opener
seams (chaos3, brain30, providers, fixes45, fixes52).
Expect suite38/full-suite to surface any other seam mocks.
