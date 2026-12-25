# Overnight human3 literal read, 2026-12-24

Branch `overnight-human3-20261224`, base `b2c9922a`. VM only.
Voice off. No PC, GitHub, sends, payments, deletes, CAPTCHA,
secrets or quota use.

## Neighbour failures fixed

The overlay sweep at base was 636 passed, 4 failed. All four
are fixed; the sweep is now fully green (see report).

1. `test_overlay19_smoke_fix_holdouts.py::`
   `test_reopen_attribution_evidence` and
   `test_overlay20_smoke_fix_holdouts.py::`
   `test_modal_at_reopen_start_and_after_open`:
   editor-content-exact. The fakes modelled an editor with no
   readable buffer (empty window / empty Document) while the
   reopened file was non-empty, so the fix94 conclusive
   reopen bundle rightly refused. Production now reads every
   real buffer shape generally (UIA Value, LegacyIAccessible
   value, Text DocumentRange, `value`, `get_value()`),
   distinguishes unreadable from readable-empty, prioritises
   Document over Edit (a find box holding the file text beside
   a different Document proves nothing), refuses ambiguous
   disagreeing panes, and collects editor controls ahead of
   chrome so the row cap cannot starve the Document. The
   fakes now model a real editor Document holding the file
   content; `FakeElement` gained the Value-pattern shape.
   Exactness was not weakened: an unreadable editor still
   never proves even an empty file.
2. `test_overlay17_general_holdouts.py::`
   `test_next_episode_transition_skips_past_to_track`:
   a same-base episode landing ("First Tune by Singer One",
   empty artist, show in album) was classified as a same-song
   version, so next pressed the media session 26 times and
   never cycled to the app transport Next. `_poll_skip_fast`
   and `_verify_skip` now classify ad/episode/insertion
   landings by reject reason before base-title version logic,
   so the caller cycles methods and escapes as designed.
3. `test_overlay62_encoding_holdouts.py::`
   `test_no_locale_encoding_text_io_anywhere`: one
   `write_text` without explicit encoding in
   `test_overnight_panel_round1_holdouts.py`; now utf-8.

Holdouts: `tests/friday/test_overnight_human3_holdouts.py`
(39 tests, unseen values): editor shapes/ambiguity/starvation,
onboarding resume/symlink, events hash/signature, belief
decay/id hashing, provenance ancestry, recovery goal identity,
competence failure statuses, attach dedupe, cloudqueue JS
canonical numbers and corrupt-row claim, config broken symlink
and Chromium ancestor, shell CSP/string-bool/traversal, and an
unseen-names same-base episode skip.

## Literal read inventory

Read line by line: `friday/onboarding` (`__init__`, `jobs`,
`models`), `friday/events` (`__init__`, `event`, `bus`,
`store`), `friday/world` (`__init__`, `belief`,
`provenance`), `friday/recovery` (`__init__`, `engine`),
`friday/competence` (`__init__`, `model`),
`friday/observability` (`__init__`, `failure_log`),
`friday/temporal` (`__init__`, `aging`), `friday/cloudqueue`
(`__init__`, `core`), `friday/tools` (`__init__`, `registry`),
`friday/config` (`__init__`, `browser_config`),
`friday/shell` (`__init__`, `validate`), plus top-level
`shell/` text: README, package.json, Cargo.toml, build.rs,
capabilities (orb/panel), `src-tauri/src/lib.rs` + `main.rs`,
tauri.conf.json, `src/bridge.js`, `src/orb.html`,
`src/panel.html`, `tools/make_icon.py`.

Not read line by line, honestly: `shell/package-lock.json`
(generated lockfile, head only) and binary icons under
`shell/src-tauri/icons/`.

## Fixed from the read

- onboarding/models: symlinked destination or required member
  is not installed; verification/quarantine/replace/cleanup
  `OSError`s return an error result instead of raising;
  pinned size above the cap refuses before network;
  Content-Length disagreeing with the pinned size and clean
  short streams are `interrupted` with the `.part` kept for
  resume, not quarantined as checksum failures.
- events/event: `FrozenDict` hash honours numeric equality
  for Decimal/Fraction (equal dicts hashed differently);
  `verify_signature` returns False for corrupt events.
- world/belief: decay is incremental from the last update
  (same-instant re-decay was double-counting); surrogate ids
  hash with surrogatepass instead of crashing.
- world/provenance: overlong ids hash instead of being
  dropped, so ancestry and the self-reference check survive.
- recovery/engine: goal ids hash when overlong/secret-shaped
  instead of truncating into another goal's alias; the plan
  payload carries the redacted note; attach holds kernel
  identity by reference (bare `id()` aliases a reused id);
  `last_error` clears on delivered proposals.
- competence/model: explicit-failure statuses aligned with
  the event-bus verdicts (partial_success, not_verified,
  skipped, errored, pending, "failed: ..."); duplicate attach
  no longer double-subscribes; publish failure is recorded.
- observability/failure_log: attach identity held by
  reference, same id-reuse fix.
- cloudqueue/core: canonical JSON numbers match JS
  `JSON.stringify` (1e15/1e16 integral form, 1e21 exponent,
  1.5e-7 exponent without leading zero, 1.5e-6 plain decimal
  with all digits); claiming skips and fails corrupt or
  secret-shaped rows instead of executing a fabricated
  empty/redacted task; bounded-result redaction window widened
  so a secret crossing the truncation boundary is recognised
  whole.
- config/browser_config: a broken-symlink config is corrupt,
  not "nothing configured" (which silently substituted the
  primary profile); Chromium identity is the user-data dir's
  own last components, symlink-resolved, used consistently,
  so an ancestor folder merely mentioning chromium no longer
  refuses a real Chrome profile.
- shell/validate: unknown CSP directives are refused;
  string "true" no longer bypasses assetProtocol,
  dangerousDisableAssetCspModification or window devtools
  checks; bundle resource destinations cannot traverse out of
  the shell tree; icon paths reject backslash traversal and
  Windows drive paths on any platform.

## Logged only (not changed this round)

- onboarding: `DownloadManager.start` probes under lock;
  `on_complete` fires on any success even if the job was
  cancelled/partial; duplicate filenames across model ids;
  `manifest_view` approx sum is less defensive than
  `ModelSpec.to_dict`; a missing STT tier can silently yield
  no STT spec; `_spec_error` allows some Windows-hostile
  names, missing URL host, userinfo/query, and does not
  enforce `pinned`; unpinned custom specs can download;
  `hash_verified` with no hash installs on size alone;
  archive destination removal leaves a crash window;
  free-space ignores archive expansion; Content-Range checks
  start only; approximate-size files have no upper bound.
- events: Frozen containers can be bypassed via explicit
  `dict.__setitem__`/`list.append` (normal Python limit);
  whitespace-only id/source/type; empty correlation id
  handled differently by make/from_dict; signature splits
  -0.0 from 0.0; bus pattern case sensitivity follows
  `os.path.normcase`; unsubscribe does not stop already
  routed handlers; store appends unsigned legacy events,
  allows duplicates (replay dedupes), does not enforce
  logical-time order, has symlink TOCTOU races, loads all
  matching events into memory, `_safe_logical_time` looks
  dead.
- world/temporal: `Belief` is mutable and `replace` shares
  provenance; empty description/source; future/expiry times
  not normalised consistently; reinforce resets observation
  time; legacy and provenance evidence can diverge; evidence
  cap drops oldest, which can later recount; derive truncates
  parents at 100 silently; far-future observation freshness
  is 0 despite the clamp docstring; stale threshold 0 never
  marks stale by freshness.
- recovery: plan object can carry unredacted text (payload
  redacts); `_classify` can crash on a fake diagnosis;
  TRANSIENT is never produced; alternative utility is
  index-based; reversible recovery below 0.3 competence
  escalates to HUMAN; a second attached kernel overwrites
  the publish target; competence string accepted on the event
  path but not direct; publish returning None counts as
  delivered.
- competence: whitespace environment/capability keys;
  corrupt stored nodes can crash record/copy; unseen keys
  have neutral 0.5 confidence so reversible actions are
  permitted with zero evidence; `is_permitted` uses raw, not
  decayed, confidence; missing `satisfied` counts as a
  failure attempt; event marked seen before recording, so a
  later failure blocks retry.
- observability: falsy custom logger replaced by default;
  recovery level clamped to 10 although valid levels are
  0-5; arbitrary failure-class text is logged after cleaning;
  missing `satisfied` logs as failure.
- cloudqueue: payload ints above the JS safe range; tuples
  canonicalise as lists; use-after-close raises sqlite
  errors; bool/negative/huge clocks and sub-second TTLs;
  duplicate enqueue of a terminal task never requeues;
  corrupt statuses count as active; claim-token-free
  complete/fail bypasses the lease, and completion is allowed
  without a claim; sync push attempts can overwrite
  concurrent state, empty 200 body counts as stored proof,
  idempotency mismatch unchecked, pull-cursor error detail
  says local state untouched after pushes happened, duplicate
  remote rows first-wins, non-dict remote payload becomes
  `{}`, expired remote tasks adopt with a 60s floor, remote
  result field ignored, sync returns ok with conflicts;
  signer crashes on surrogate fields, accepts negative clocks
  and very short secrets.
- tools: default registry tools have `handler=None` yet
  `find_tools` returns them as capability providers (planner
  scaffold question, left for a deliberate decision);
  identical re-registration returns without storing the second
  object (mutated same-object re-registration is already
  reverted by snapshot restore); secrets in description/
  requires are hidden in repr but not planner exposure;
  `_text` rejects tabs/newlines/format characters; unknown
  environment still matches `any` tools; registry is not
  thread-safe; returned tools are live objects; no unregister.
- config: config dir is created even on read; `Path(" ")`
  falls through to home; config symlink to a real file is
  followed; `_save` can serialise huge/secret data and its
  fallback write is not atomic; some profile paths allow
  DEL/surrogate/format characters; setters check length
  before stripping; split "Chro/mium" is not detected;
  dedicated source without fallback keeps profile fields on
  the choice object; email masking can retain a raw domain;
  settings routes skip legacy corrupt checks while legacy
  dirs still influence resolution; non-ChromeProfileError
  discovery failures propagate.
- shell: CSP keyword/origin checks partly case-sensitive;
  `ws://127.0.0.1` connect-src not accepted; extra bundle
  targets besides NSIS allowed; inline capability names not
  checked against capability files; PNG CRC and ICO embedded
  data not validated; `_read_capped` truncates silently;
  Cargo.lock validation is substring-based; symlinked shell
  files are followed; package.json scripts, build.rs and
  main.rs contents unchecked; frontend origin scan covers
  only top-level html/js and misses built URLs; latest.json
  ignores other platforms, key-id binding and downgrades.
  Known honest blockers from shell/README: placeholder
  updater pubkey, missing Cargo.lock, bundle.active=false
  (canonical installer is packaging/installer.nsi).

## Verification

See the lane report for exact commands and counts: new
holdouts, overlay sweep, onboarding/cloudqueue/shell/world/
kernel/chrome/observability neighbours, compile, ruff, diff.
