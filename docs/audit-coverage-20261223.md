# Coverage inventory (audit cov9, 2026-12-23)

Base: `aab29db` (audit-fixes8). VM only; no PC evidence.
Counts below are at that base (326 production modules);
after dead-code retirement the tree is 308 modules
(294 reachable, 14 CLI-only) at 53b012b2, 2026-12-24.

## Method and honest scope

Two measurements, neither is a full-suite coverage number:

1. **Static import scan** over all 326 production modules in
   `friday/` + `jarvis/` and all 370 test files: which modules
   any test imports directly (AST imports plus dotted-string
   dynamic-import/patch targets), and which modules no other
   production module imports (entrypoints/harnesses/dead).
   Indirect coverage through a caller does not show up here;
   a module can be exercised without being imported by a test.
2. **Bounded coverage run** (branch coverage, source
   `friday,jarvis`) over a representative 1,279-test subset
   of the 7,453 collected tests: `tests/friday/test_audit*.py`,
   `tests/friday/test_m*.py`, `tests/friday/windows`,
   `tests/friday/router`, `tests/kernel`, `tests/world`,
   `tests/deliberation`. Percentages from this run are a
   **lower bound** for the full suite, biased toward audit,
   kernel, world, router and windows tests and away from
   conversation/panel/human-operator tests. The full suite
   was not run under coverage in this round.

The stale snapshot this replaces (`coverage-audit.txt`,
pre-fixes, 323 files, TOTAL 76%) is not comparable as a
total: different test set, and 7 production modules have
been added since (`atomic_io`, `bounded_io`,
`hardening/import_health`, `human/desktop_awareness`,
`human/operator_contract`, `safety/frozen_gates`,
`safety/web_fetch`).

## Findings

- Production modules: 326. Test files: 370. Collected tests:
  7,453. Bounded subset run: 1,279 tests, 1,275 passed,
  4 failed on the unmodified base (`test_audit_p1_batch2`
  validator frame-src, resid_d daemon CLI + overlay harness
  evidence, world belief refresh-cost property) — pre-existing
  in this VM, not caused by this round; subset branch
  coverage TOTAL 44% (60,329 statements), a lower bound only.
  In the subset, 112 files are >=90%, 113 are 50-89%,
  101 are <50% and 7 are 0% — the 0%/<50% tail is mostly
  modules whose tests live outside the subset (conversation,
  panel, human operator, motor, voice), not proof of no
  coverage.
- Every module that was 0% in the stale snapshot is now
  covered even in the subset: benchmarks/agent_desktop 100%,
  daemon/__main__ 94%, motor/harness 94%, overlay/harness
  92%, perception/fingerprint 96%, fingerprint_monitor 95%,
  jarvis/api/server 100%.
- Old <=60% modules still low in the subset, with reasons:
  temporal/clock 14% (dead chapter, see
  audit-dead-kernel-chapters.md), actions/browser_controller
  20% and windows/real_backends 8%, windows/devices 29%,
  windows/chrome 45% (Windows-only surfaces, VM cannot
  execute them), perception/ocr 0% in subset (OCR engine
  absent in VM; covered only via adapter tests outside the
  subset), api/server 34% / api/singular 14% (entrypoint
  wiring, exercised via panel/conversation tests outside
  the subset), abilities/adapters 11%, perception/browser
  11%, planner/replanner 21% (dead chapter),
  deliberation/expanded_utility 59% (dead chapter),
  voice/loop 26% (voice off/last by direction).
  capabilities/desktop_agent rose 20% -> 88% and
  safety/vault 48% -> 70% in the subset.
- Static scan: 31 modules have no test importing them
  directly. Most are covered indirectly or via package
  re-exports (onboarding/jobs via `friday.onboarding`,
  learning/patterns, kernel/scheduler, memory_import/
  observer, actions/adapters/base, api/schemas/* declarative
  models, api/routes/* via TestClient, windows/* Windows-only,
  temporal/* + deliberation/expanded_utility +
  recovery_contract + world/objects dead chapters).
  Two had no test import at all in any form:
  `friday/sqlite_guard.py` (91% in the stale full-suite
  snapshot, all indirect through stores; corrupt-path edge
  paths unpinned) and `friday/_lazy_pyautogui.py` (52%
  stale). `friday/router/answer_verification.py` also has
  no direct test import (87% stale, indirect through
  conversation/router tests; 26% in this subset because
  those tests are outside it).
- 11 modules have no production importer: repair/core,
  cloudqueue/core, shell/validate, onboarding/models
  (loaded via panel/scripts dynamically), onboarding/jobs
  (via package re-export), motor/overlay harnesses
  (evidence entrypoints, already inventoried),
  benchmarks/__main__ and daemon/__main__ (CLI entrypoints),
  jarvis/api/server + jarvis/api/__init__ + shell/__init__
  (shims).

## Remaining uncovered, with reasons

- Windows-only (cannot execute in this VM, PC proof owed):
  friday/windows/* (real_backends, devices, chrome, win32,
  notify, credentials, packages), overlay/win32_overlay,
  perception/ocr engine paths, _lazy_pyautogui real-module
  load (proxy logic now tested with a fake module).
- Harnesses/CLI entrypoints: motor/harness, overlay/harness,
  daemon/__main__, benchmarks/__main__, api/server boot path.
- Dead chapters (wire-vs-retire is an owner decision, already
  inventoried in audit-dead-kernel-chapters.md): temporal/
  clock+deadlines, deliberation/expanded_utility+
  recovery_contract, planner/replanner, world/objects.
- Declarative schemas: api/schemas/* (pydantic models,
  exercised through routes).
- Voice: voice/loop, voice/pipeline, voice/streaming stay
  thin while voice is off/last by direction.
- Still thin and worth a future round (pure/testable, not
  done here): planner/llm_decomposer (needs a fake model),
  api/routes/memory+websocket+status+models (TestClient
  route tests), memory_import/observer planner,
  onboarding/jobs cancel/progress races.

## What this round added

`tests/friday/test_audit_cov9_holdouts.py` covers the
highest-risk genuinely-uncovered pure modules found:
`friday/sqlite_guard.py` (no test imported it; ~15 production
stores open through it), `friday/router/answer_verification.py`
(no direct test import; Decimal money verification live via
routing), `friday/perception/fingerprint.py` +
`fingerprint_monitor.py` (0% in the stale snapshot, thin
since), `friday/safety/vault.py` (48% stale), and
`friday/_lazy_pyautogui.py` (no test imported it).
Defects found and fixed generally are listed in the commit
message; no test/app-specific behaviour was added.
