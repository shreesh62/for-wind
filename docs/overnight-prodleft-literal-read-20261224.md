# Overnight prodleft literal read, 2026-12-24

Branch `overnight-prodleft-20261224`, base `c6764607`. VM only.
No PC, GitHub, cards, sends, secrets, quota. Voice code not
activated. T21 gated.

## Exact inventory at base

`friday/**/*.py`: 305 files, 219,072 lines.
Per area (lines/files): human 38634/19, conversation 27124/4,
root 14714/20, actions 12535/21, router 11995/12, api 11895/21,
motor 8670/12, overlay 7041/10, brain 6784/6, windows 5891/12,
perception 5643/13, daemon 4540/7, memory 4151/12, profile
3923/7, voice 3758/6, terminal 3621/2, safety 3352/7,
memory_brain 3299/3, benchmarks 3185/12, planner 2769/9,
memory_import 2635/5, verification 2575/3, abilities 2538/3,
capabilities 2468/6, models 2335/5, kernel 2278/11, signin
2000/2, learning 1934/8, cognition 1864/4, repair 1817/2,
hardening 1801/4, deliberation 1747/5, escalation 1611/2,
onboarding 1414/3, shell 1217/2, cloudqueue 1122/2, events
1101/4, world 585/3, recovery 518/2, competence 440/2,
observability 143/2, temporal 111/2. `friday/ui/` holds no
`.py` at base (panel.html only, outside this .py inventory).

## Unread before this round (conservative)

Cross-referencing `line-by-line-read-20261224.md`,
`docs/overnight-human3-literal-read-20261224.md` and the
checkpoint merges: every area above is claimed literal-read
except (a) root files not named in any log (only secrets_text,
executor, wiring, mechanisms, bridge are named; the
"smallest 17" claim does not reconcile by line count, so the
rest count as unread), and (b) `friday/models/` (touched by
chaos3 but never claimed literal-read). Unclear = unread.

Unread before: 20 files, 7,477 lines:
root `__init__` 21, `_lazy_pyautogui` 72, `exc_note` 90,
`placeholder_keys` 160, `atomic_io` 164, `bounded_io` 177,
`bounded_async` 180, `polling` 346, `self_awareness` 402,
`sqlite_guard` 486, `stability` 526, `dom_settle` 595,
`browser_unknown` 607, `operator` 644, `core` 672 (5,142);
models `__init__` 20, `credentials` 166, `providers/__init__` 6,
`providers/nvidia_provider` 1005, `router` 1138 (2,335).

## Read this round

All 20 files / 7,477 lines literal-read smallest-first in
chunks, except ~4 tool-redacted lines in
`nvidia_provider.py` (api_key field/assignment lines the tool
withheld; not claimed). Lines claimed this round: 7,473.

Cumulative honest production coverage: prior claimed areas
(219,072 - 7,477 = 211,595 lines by area claim) plus this
round's 7,473 = 219,068 / 219,072 = 99.998% of
`friday/**/*.py` lines, with the only unclaimed remainder
being the ~4 redacted lines in
`friday/models/providers/nvidia_provider.py`. This rests on
prior lanes' area claims being accurate; this round verified
the inventory arithmetic, not their reads. Not claimed: 100%.

## Fixed from the read (holdouts fail on base)

`tests/friday/test_overnight_prodleft_holdouts.py` (6 tests):

- browser_unknown: contradictory alias spellings of one
  verdict field (`settle_error=None` beside
  `settleError="boom"`, `ok=True` beside `OK=False`) now
  resolve to the failure/unknown spelling, and
  `landed_unknown` canonicalises before its ok check, so
  `{"OK": True, "settleError": ...}` is landed-unknown.
- self_awareness: capabilities answer now marks each
  capability ready / not ready yet from actual wiring instead
  of listing all as "I can"; surrogate wiring keys hash with
  surrogatepass instead of crashing the registry.
- placeholder_keys: `real_key_or_empty` returns the inner
  value of a pasted wrapper (`Bearer <key>`, `api_key=<key>`)
  instead of shipping the wrapper as the credential.
- bounded_io: `iter_lines_capped` validates its cap
  immediately, not on first `next()`.
- core: `_explicit_failure` canonicalises alias verdict keys,
  treats `failed: <reason>` status prefixes and non-2xx/3xx
  http_status/status_code as failure.
- models/router: unavailable-model holds match provider
  identity case-insensitively (registered name vs
  `provider.name`), so a hold actually skips the model.

Reverted during verification: dom_settle loading-state
settle is explicitly pinned benign by
`test_audit_fixes47_dom_holdouts` (loading is a real
readyState; stability, not load completion, is the contract).

## Logged only

- operator summary met/total includes non-blocking delivery
  requirements while completion excludes them; huge goals are
  not length-capped before discovery/planning.
- core `perceive()` can crash unpacking a None cursor
  (execute_verified catches it; perceive_as_dict does not);
  skip_perception success is `is_success` with verified=False
  metadata (caller-explicit, pinned shape).
- models/router: partial `set_fallback_order` drops unlisted
  providers from failover; rate cap is a hardcoded 55/min
  ignoring per-model rpm; `_scan_options` credential check
  binds looser than its `in_options` gate (fail-closed false
  positives, e.g. password_hint options).
- nvidia_provider: health check burns a real completion;
  embed/complete retry semantics otherwise sound.
- sqlite_guard: `quarantine_if_corrupt` stat race before its
  try block; final `:memory:` init failure propagates.
- bounded_async/polling/stability/atomic_io/credentials/
  exc_note/_lazy_pyautogui: no defect found beyond notes in
  the lane report.
