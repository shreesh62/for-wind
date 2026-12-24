# Audit dom15: stability primitive + remaining settle inventory

Scope: `friday/` fixed sleeps/waits (`time.sleep`, `asyncio.sleep`,
`wait_for_timeout`, `Event.wait`, `adapter.wait`, plus indirect
`sleeper(...)`/`_sleep(...)` calls) **outside** `human/surfaces.py`,
`signin/`, `actions/browser_controller.py`,
`actions/adapters/browser.py` and `motor/` (frozen or sibling-owned
in this round). Base `1a79d7c` (fixes14: sleeps13 + surf14 +
signin14 + poll14 already converted most settle sleeps).

## New primitive: `friday/stability.py`

`wait_for_stable(signature, timeout_s=..., interval_s=...,
stable_samples=3, accept=None, clock=None, sleep=None,
cancelled=None)` and `async_wait_for_stable(...)`, built on
`friday.polling.poll_until` (bounds sanitising inherited, not
duplicated). Stable = N consecutive identical accepted signature
hashes. Typed `StabilityOutcome(status=stable|timed_out|cancelled,
samples, consecutive, required_samples, elapsed_s,
last_signature_hash, last_error, signature_errors, clamped)`.
Only the hash is retained, never the signature value. Signature /
accept / hash failures reset the run with a redacted `exc_note`
diagnostic. Hashing is canonical, type-tagged and length-prefixed
(no separator-injection or cross-type collisions; dict/set order
insensitive; non-finite floats and unsupported types are invalid,
not stable). `accept` gates counting (e.g. changed-from-before,
known-not-loading) without being an error.

## Converted in dom15 (worst case <= old wait)

| Site | Before | After |
|---|---|---|
| `actions/desktop_browser.py` click_index (0.6s), scroll (0.5s), click_xy (0.5s) | poll until text changed once (spinner/half-render counted as settled) | `_poll_text_changed_stable`: changed **and** 2 consecutive identical known samples, same timeout/interval; `stable` field added, `settle_timed_out` now means stability not proven in budget |
| `human/executor.py` `_observe_and_verify` | hand-rolled deadline loop, `sleep(min(0.05, remaining))` | `poll_until`, same pace-scaled budget/0.05 interval/injectable sleeper; pace=0 still checks once; no-op sleeper now attempt-capped |
| `kernel/execution.py` `_await_resume` | hand-rolled deadline loop, 0.02 sleep | `poll_until`, same sanitised timeout/interval, same degraded reasons |
| `windows/chrome.py` dedicated CDP connect | hand loop 50 x 0.2s sleep, raw `str(exc)` in error | `poll_until` 9.8s/0.2s with exact 50-attempt cap in the check; error via `exc_note` (no secret leak) |

## Already condition polls (sleep is only the poll interval)

- `actions/desktop_browser.py`: `_ensure_foreground` active-flag
  poll, `_poll_text` for navigate/search/fill (host/landed-value
  conditions; navigate timing pinned by sleeps13, deliberately not
  stability-converted this round).
- `actions/chrome_launcher.py`, `capabilities/verification_wall.py`,
  `voice/streaming.py`, `windows/win32.py`, `overlay/harness.py`
  `_wait_for`, `actions/primitives.py` `wait_for`, `core.py`
  after-state verify poll: `poll_until`/`async_poll_until` sites
  from sleeps13/poll14.
- `windows/real_backends.py` media play/pause/next/seek read-back:
  attempt-bounded polls, `_media_poll_s` sanitised in poll14; no
  sleep after the final read.
- `kernel/execution.py` (now converted, above), `repair/core.py`,
  `terminal/runner.py`: deadline poll intervals with process/output
  checks each iteration, sleep capped at remaining time.
- `overlay/win32_overlay.py` 0.01 queue poll; `human/executor.py`
  and `overlay/wiring.py` cooperative-pause polls (0.05 /
  `poll_s`, resume/cancel checked each tick; wiring has
  `max_wait_s`); `human/pointer_layout.py` pointer-sample
  `Event.wait(poll_s)` with sanitised `poll_s`.

## Kept: legitimate pacing / backoff / tick (documented, not settle)

- Focus/keyboard pacing with no observable condition:
  `actions/desktop_browser.py` 0.2/0.4/0.3 focus sleeps,
  `actions/primitives.py` 0.2 between navigate keyboard steps
  (no sleep after Return; caller re-observe polls).
- Human pacing by design: `human/executor.py` cursor-arrival
  waits, 0.7 open/open visible pacing, submit-step `pace` before
  verify (speed never rushes a send/submit), retry `pace` sleeps,
  planner `brain/planner.py` `_wait(...)` routine steps (next step
  is expect-verified; planner has no surface to poll) and the
  `wait` action itself (capped 30s, non-finite -> default pace).
  `pace` is bounded in poll14.
- Cursor/overlay presentation: `human/pointer_layout.py` glide
  frame pacing, `api/routes/panel.py` overlay-demo arrival wait,
  `overlay/harness.py` simulated slow/frame pacing.
- Backoff: `atomic_io.py` replace retry (deadline-capped jitter),
  `models/providers/nvidia_provider.py` Retry-After (bounded 60s)
  and 5xx/exception backoff, `daemon/supervisor.py` restart
  backoff + `Event.wait` loop ticks (intervals sanitised poll14).
- Tick/heartbeat loops (`Event.wait`, stop-responsive):
  `daemon/core.py`, `kernel/scheduler.py`, `mechanisms.py`,
  `wiring.py`, `daemon/supervisor.py`; `api/routes/panel.py`
  wake-watch 30s tick and SSE heartbeat 0.5s.
- Simulated latency: `benchmarks/speed.py`.
- Bounded timeout wrappers, not sleeps: `asyncio.wait_for`
  (`bridge.py`, `executor.py`, `brain/agents.py`,
  `windows/real_backends.py`, `api/routes/panel.py`) and
  `proc.wait(timeout=...)` (`daemon/supervisor.py`,
  `repair/core.py`, `terminal/runner.py`).

## Caveats

- Desktop change-stability adds one 0.1s confirmation interval in
  the already-changed common case (within the old worst case) and
  reports `settle_timed_out` for a change seen once at the deadline
  or flapping text; `changed`/`scrolled` still reflect the final
  observed text. Scroll animations that never stabilise in 0.5s
  will report not-stable honestly.
- A single signature call cannot be preempted; the stability
  deadline is honoured between samples (same as `poll_until`).
- Sibling-owned `browser_controller.py` / `adapters/browser.py`
  `wait_for_timeout` settle sites and `motor/` `adapter.wait`
  sites were not touched; they are the natural next adopters of
  `wait_for_stable` once those streams land.
