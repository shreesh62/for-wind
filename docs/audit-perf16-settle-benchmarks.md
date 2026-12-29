# Audit perf16: settle-helper performance

Scope: `friday/polling.py`, `friday/stability.py`,
`friday/dom_settle.py`, `friday/motor/settle.py` (base
audit-fixes15 `468e726`). No PC/browser contact; all numbers
are VM measurements. Reproduce with:

    python3 scripts/bench_settle_helpers.py

Method: fake-clock accounting for the deterministic contract
(attempts, evaluate/discovery/signature counts, total slept
vs the old fixed wait, which is now the deadline), plus real
monotonic p50/p95 for the CPU the helpers add per sample.
CPU times are VM-relative (shared, throttled); compare p50
before/after on the same machine. The fake-clock counts are
the contract.

## Deterministic accounting (unchanged unless noted)

| Case | Attempts | Slept | Old fixed wait |
| --- | ---: | ---: | ---: |
| poll already-met (timeout 2s) | 1 | 0s | 2s |
| poll never-met (0.8s, interval 0.1) | 10 | 0.8s | 0.8s |
| stability stable, 3 samples (0.8s) | 3 | 0.2s | 0.8s |
| DOM stable (1.5s / 0.8s) | 3 evals | 0.2s | 1.5s / 0.8s |
| DOM stable (0.3s / 0.2s) | 3 evals | 0.08s | 0.3s / 0.2s |
| DOM never-stable (0.8s) | 10 evals | 0.8s | 0.8s |
| DOM stable tiny timeout 0.04s | 2 -> **3 evals** | 0.04s | 0.04s |
| DOM stable tiny timeout 0.01s | 2 -> **3 evals** | 0.01s | 0.01s |
| motor baseline changed+stable (0.4s) | 2 discoveries | 0.1s | 0.4s |
| motor baseline unchanged (0.4s) | 5 discoveries | 0.4s | 0.4s |
| motor conclusive immediate | 1 discovery | 0s | 0.4s |
| motor conclusive+stable | 2 discoveries | 0.1s | 0.4s |
| motor conclusive-only never | 5 discoveries | 0.4s | 0.4s |
| motor conclusive-only signature calls | 5 -> **0** | - | - |

Timeout/unknown stays typed in every never-stable case;
slept time never exceeds the old fixed wait.

## CPU per sample, before -> after (p50, paired VM run)

| Case | Before | After |
| --- | ---: | ---: |
| poll already-met | 0.002ms | 0.002ms |
| stability, 3 samples, small signature | 0.013ms | 0.010ms |
| signature_hash small tuple | 0.004ms | 0.002ms |
| signature_hash 800-char text | 0.003ms | 0.002ms |
| signature_hash 2M-char str | 1.49ms | 1.49ms |
| signature_hash list of 10k ints | 4.49ms | 1.69ms |
| signature_hash dict of 10k | 29.8ms | 16.5ms |
| signature_hash list of 1k str | 0.52ms | 0.20ms |
| element_signature n=500 | 0.97ms | 0.60ms |
| element_signature n=2000 | 3.95ms | 2.52ms |
| element_signature n=10000 | 21.6ms | 14.5ms |

p95 on this VM is dominated by CPU throttling (e.g. dict
10k p95 70ms before / 18ms after in the paired run, but
25ms in a rerun); p50 is the comparable figure.

## Defects fixed

1. **Motor signature computed when it cannot affect the
   outcome** (`friday/motor/settle.py`). Conclusive-only
   settles signed every discovery, and `require_stable`
   settles signed every not-yet-conclusive discovery (the
   common waiting case), even though such a sample can
   neither settle nor arm the next one. That is an
   `element_signature` walk over every discovered element
   per poll, and a signature failure there blocked a
   conclusive proof. Now the signature is computed only in
   baseline/pure modes and on conclusive samples.
   Met/attempts/slept are unchanged; only the
   `settle_error` diagnostic and the retained last
   discovery can differ in skipped cases (documented in
   the module).
2. **`element_signature` repr sort + getattr/str/float per
   element.** Replaced with direct attribute access (same
   defaults/coercions) and a tuple sort key that is a
   total order on the item fields. Same multiset
   semantics; NaN bounds still never compare stable.
3. **`signature_hash` per-node overhead.** Exact-type fast
   paths, precomputed small-int encodings, single
   `hasher.update` per scalar, bulk node counting for
   sequences. The bytes fed to SHA-256 are identical, so
   hash values are unchanged (golden-value holdouts pin
   this); subclasses keep the original isinstance path.
4. **DOM derived interval made tiny timeouts unable to
   settle** (`friday/dom_settle.py`). The 0.04s interval
   floor left room for only 2 of the required 3 samples at
   any timeout <= 0.04s, so a stable page always reported
   `settle_timed_out` and callers paid the landed-unknown
   re-observe path. The derived interval is now capped at
   `timeout/(needed-1)`; sample count and slept bound are
   unchanged, and an explicitly passed interval is left
   alone. Normal timeouts (>= 0.1s) are unaffected.
5. **DOM `_normalise` materialised a huge dict** with
   `list(value.items())[:64]`; now `islice` keeps only the
   first 64 entries.

## Checked, deliberately not changed

- `friday/polling.py`: overhead is ~2-6us per attempt,
  negligible against any real interval; interval/timeout
  semantics are pinned by poll14/sleeps13 holdouts
  (including interval > timeout sleeping the full bound).
  No defect found.
- Sample counts and spacing for proof-bearing settles
  (DOM 3 samples, motor/desktop 2 samples one interval
  apart) were not reduced: that would loosen the frozen
  stability proof for a latency gain. Already-stable DOM
  settles sleep 0.2s at timeouts >= 0.8s because the
  interval caps at 0.1s; halving it would halve that
  latency but also halve the observed stability span.
- `wait_for_stable` with a caller interval too large to
  fit `stable_samples` in the timeout still times out
  typed: the interval there is the caller's explicit
  pacing choice (the DOM helper's interval is derived,
  which is why only it was fixed).

## PC-watch items (need real-surface measurement)

- DOM signature JS reads `document.body.textContent.length`,
  which builds the body's full text in the browser on every
  sample, plus `getElementsByTagName('*').length`. On a
  large page this per-evaluate cost may dominate the
  40-100ms interval. A TreeWalker text-length sum avoids
  the big allocation but adds a JS loop over text nodes;
  which is cheaper depends on page shape, so measure on
  the PC before changing the signature (its fields are
  part of the settle proof).
- Real evaluate/discovery cost vs interval: if one
  discovery/evaluate takes a large fraction of the
  interval, the effective sample period is
  check-cost + interval and attempts inside a deadline
  drop. The helpers honour the deadline between samples;
  a single check cannot be preempted.
- `signature_hash` on a 10k-entry dict is still ~16ms per
  sample (one subdigest hasher per pair, required by the
  v1 encoding). No current caller hashes dicts that large
  (desktop signature is a bool + 800 chars); if one
  appears, it needs a cheaper signature, not a faster
  hash of a huge one.
