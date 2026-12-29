# Lane D production final-output audit (2026-12-29)

Base `fd9d4438`, branch `prod-final-d-20261229`. Scope: latency /
load / soak / security / packaging final output. PC untouched,
voice off, T21 gated, master/candidate untouched, no merge /
promote / export. Budgets unchanged.

## Defects reproduced on base, fixed generally

1. **Operator SSRF guard weaker than fetch guard.**
   `friday.human.surfaces.ssrf_refusal` returned None for
   percent-encoded loopback (`http://%31%32%37.0.0.1/`, which
   Chrome percent-decodes), ideographic-dot literals
   (`127。0。0。1`), NAT64 (`[64:ff9b::a9fe:a9fe]`),
   v4-translated (`[::ffff:0:7f00:1]`) and wildcard-DNS
   embedded-private names (`127.0.0.1.xip.io`) — all refused by
   `literal_ssrf_refusal`. Shell/desktop-open lanes relying on
   `ssrf_refusal` alone could be aimed at loopback/metadata.
   Fix: after its own checks, `ssrf_refusal` asks the literal
   guard about the canonical host URL only, so operator policy
   on path length / embedded credentials on public hosts is
   unchanged. Side effect, intended: malformed-label
   (underscore) and homoglyph hosts now refuse in the operator
   lane exactly as they already did in the desktop-browser lane.

2. **Long money paste quadratic in parse().** A 4,485-char
   paste (`rs 500 and $20 and 10 percent discount` repeated)
   took >20s; 9k took ~29s. Cause: unbounded `[^.]*` spans in
   `friday/human/arithmetic.py` rescanned to end-of-text from
   every amount (no sentence dots in a paste). Fix: bound all
   15 intra-sentence gaps to `[^.]{0,240}`. After: 4.5k paste
   ~0.3–0.4s warm, 9k ~0.7s, intent unchanged; semantic money
   shapes (monthly interest, GST reverse, salary annualised,
   ratio share) still answer.

3. **Installer dist secret scan was name-only, and the
   distribution gate could pass with nothing shipped.**
   A key inside an innocently named `notes.txt` in
   `dist/jarvis-daemon` shipped verbatim; canonical credential
   filenames (`credentials.json`, `token.json`, `.envrc`,
   `id_ecdsa`, `*.kdbx`, `cookies.txt`, `Login Data`, …) and
   runtime dirs nested below top level were not forbidden;
   `--for-distribution` / `distribution_ok` did not require a
   hashed dist tree. Fix in `scripts/build_installer.py`:
   widened name scan, runtime dirs forbidden at any depth,
   bounded secret-shape content scan of text payloads
   (≤2MB, fail-closed; code/binary payloads excluded because
   frozen pattern tables legitimately contain credential-shaped
   strings), certifi `cacert.pem` exact-path allowlisted but
   still content-scanned (a renamed private key is caught by
   shape), and distribution readiness now requires a non-empty
   hashed dist inventory.

## Evidence

- New holdouts `tests/friday/test_prod_final_d_holdouts.py`:
  44 passed (failed on base at first SSRF spelling).
- Adjacent existing suites: packaging + installer + operator2
  + scripts31 = 132 passed; arithmetic + first-action latency
  + security resid/crazy341 = 683 passed.
- First-action harness (`--reps 6 --no-cold`, loaded VM):
  all budgets ok (least-contended-batch p95 convention);
  pooled p95s above budget under shared-CPU contention are
  reported by the harness, not hidden.
- Long pastes after fix: plain 9k 206ms, trigger 9k 961ms,
  URL 9k 429ms, money 9k ~705ms.
- Concurrent commands: 40 simultaneous panel commands
  (open/recall/reminder/status) → 200/409 only, no errors,
  no hang, 9.7s under load.
- Memory scale: 3,000 remembered facts, warm recall ~120–290ms
  under contention (candidate-capped at 300); secret-shaped
  remember() is rejected, never stored. Concurrent
  remember+recall: no errors.
- Secret redaction probes (provider keys, JWT, card, OTP,
  DSN, PEM, Aadhaar/PAN, seed phrase, zero-width/homoglyph/
  spaced labels): redacted; one residual below.
- Installer dry run: local `ok=True`, `distribution_ok=False`
  (5 honest warnings: GPL, unsigned, placeholder updater key,
  missing Cargo.lock, …), 98 checks, none failed locally.

## Residuals / not proven

- `redact("the secret code word is banana-split-42")` leaves
  the value visible (label shape not recognised). Low severity,
  left for the secrets lane rather than widening patterns here.
- Recall at 3k items is near the 250ms budget under load;
  10k+ item stores and real-embedder recall unmeasured.
- Dist content scan excludes code/binary payloads by design;
  a secret compiled into a `.pyc`/`.exe` is not caught.
  Any-depth runtime-dir ban and the certifi allowlist need
  confirmation against a real Windows PyInstaller dist
  (none exists on this VM); a bundled package dir literally
  named `memory`/`profiles`/`daemon` would false-positive.
- First-action cold path, real-key planner latency, Windows
  presence/toast and PC proof remain unproven (unchanged).
- Distribution remains honestly not ready: GPL components,
  unsigned installer, placeholder updater pubkey, missing
  Cargo.lock. No distribution claim is made.
