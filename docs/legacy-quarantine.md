# Singular architecture; quarantine resolved (2026-12-20)

One JARVIS: PanelState (profile, paste-key router, conversation,
profile memory + MemoryBrain) is the composition root. Legacy
API surfaces (/api/command, /api/ws, /api/memory/*, /api/status,
/api/tasks/current, /api/worldstate) are compatibility routes
over that same panel in production; bridge/memory-only wiring
(tests) keeps duck-typed behaviour in a threadpool. There is no
global cwd-relative FridayMemory, no env-key kernel operator,
and no legacy Playwright/automation resurrection path in
production wiring.

## Module matrix (stream B 2026-12-20; counts re-derived 2026-12-29)

Entrypoints: main.py, start_jarvis.py, python -m friday.api.server,
python -m jarvis.api.server, python -m friday.daemon.
329 production modules (friday/ + jarvis/) **as of 2027-01-01
(suite58 re-derivation; friday.voice.tinyasr, the TinyASR
speech-to-text tier, landed after the prod3 count of 328
and is reachable from production entrypoints)**:
314 reachable from production entrypoints, 15
explicit CLI/packaging-only (benchmarks including
first-action latency, shell validation,
overlay/motor evidence harnesses), **zero
quarantined-unreachable**. (The 2026-12-20 matrix was
288 / 276 / 12; the 2026-12-23 audit counted 326 before
29 dead modules were retired.)
Counts grow as modules are added; the guard test below is the
live source, not this number. Guard:
tests/friday/test_nonvoice_wiring_guard.py fails on any new dead
module, on CLI-only drift, and if a retired path resurrects.

Explicit entrypoints (justified, never daemon wiring):

- `python -m friday.benchmarks [name|all]`: opt-in hermetic
  measurement of production subsystems (retrieval, reflection,
  skill evolution, recovery, capability suites, speed,
  first-action latency; scripts/first_action_latency.py is
  the same harness with its own flags).
  Capability scores stay honest-unmeasured without real-machine
  evidence; scripts/kernel_validation/run_capability_benchmarks.py
  is the real-machine driver.
- `scripts/build_installer.py --dry-run`: packaging gate; imports
  friday.shell.validate to validate the Tauri shell tree
  (orb/panel windows, least-privilege capabilities, CSP, signed
  updater). Placeholder updater pubkey is an owner release
  warning; any other shell problem fails the dry run.

## Disposition of the former 76 quarantined modules

| Former package | Modules | Disposition |
|---|---|---|
| friday.benchmarks capability/recovery/reflection/retrieval/skill_evolution | 8 | wired as explicit CLI above |
| friday.shell + validate | 2 | wired into installer dry-run gate |
| friday.signin.fixtures | 1 | moved to tests/friday/signin/fixtures.py (test-only fixture server; script imports it from tests) |
| friday.actions.browser_factory | 1 | safety rule ported into friday.bridge.desktop_fallback_allowed + _execute_multi_step (failed CDP for a logged-in-profile goal refuses generic desktop control); duplicate factory deleted |
| friday.human.route_planner | 1 | deleted duplicate; production routing is profile fastpath + human lanes + operator, terminal allowlist is friday.terminal (stricter); tests ported |
| friday.environments | 18 | deleted chapter library; human/windows surface is production. Executor exploration hook removed with it; unresolved targets still fail cleanly, never guess |
| friday.domains | 6 | deleted; abilities registry + operator are production |
| friday.plugins | 5 | deleted frozen chapter design; not a product feature, do not claim |
| friday.resources | 5 | deleted; router quota/budget + daemon are production |
| friday.evolution | 4 | deleted frozen chapter design; skill candidates are recorded events, never auto-promoted |
| friday.goals | 4 | deleted; panel tasks/scheduler/planner are production |
| friday.intent | 4 | deleted; conversation parser is production intent |
| friday.federation | 3 | deleted frozen chapter design |
| friday.capabilities contracts/motor/registry | 3 | deleted; abilities registry + human executor are production |
| friday.background | 2 | deleted; daemon loops are production background |
| friday.brain people/memory_import | 2 | deleted duplicates; wired friday.memory_import PeopleKnowledge/MemoryImportStore; test/script refs ported |
| friday.horizon | 2 | deleted; scheduler/planner are production |
| friday.identity | 2 | deleted; profile store is production identity |
| friday.verification engine/evidence_repo | 2 | deleted facade/store; operator EvidenceVerifier + core ActionVerifier + publisher are production |
| friday.perception.contracts | 1 | deleted; human perception is production |

Chapter tests for deleted packages were deleted with them;
mixed tests were trimmed to their production coverage (m4/m9
properties/units/isolation) and duplicate usages ported to the
wired implementations. Nothing was kept alive by tests alone.

Earlier stream B deletions (still deleted): legacy Playwright
browser session, profile cookie/Login Data cloning, dead
perception schema, root junk files.

## Legacy top-level tree: deleted

Deleted 2026-12-20: automation/, awareness/, core/, services/,
plugins/, remote/, security/, server/, ui/, memory/,
mobile_dashboard/, desktop_tauri/ (duplicate shell; shell/ is
the packaged Tauri shell), e2e/ + playwright.config.ts + root
package.json (stock Playwright example), testsprite_tests/,
wake_words/ (Porcupine assets; wake is LiveKit), config/ +
config.py, root legacy modules (capabilities.py, memory_core.py,
vector_memory.py, voice_io.py, wake_word_listener.py,
jarvis_io.py, personality.py, tts_formatter.py), root ad-hoc
*_test.py scripts, jarvis_backend.spec (legacy PyInstaller spec;
packaging/jarvis-daemon.spec is production), ui_patterns.json,
legacy scripts (taskbar_debug_run, reality_check,
self_repair_test, start_telegram_relay, test_runtime_fixes)
and their tests. wake_word_listener.py contained a hard-coded
Porcupine access key and an owner-machine path: the file is
deleted, but the key remains in git history and should be
rotated/revoked by the owner (value not reproduced here).

Kept top-level, justified: friday/ + jarvis/ (product), shell/
(packaged Tauri orb/panel), cloudflare-queue/ (laptop-off worker
design, deploy is an owner account action), packaging/,
scripts/ (production diagnostics/build), docs/, research/
(evaluation reports), tests/, root history/design documents
(stale; not code, not a product claim).

start_remote_server.py is a refusal stub. start_friday.py
delegates to the singular launcher. FRIDAY_ENABLE_LEGACY_PLAYWRIGHT
is ignored with a warning. Bridge legacy-automation fallback
removed.

## Compatibility behaviour (honest)

- ?token= WS auth still accepted for the existing Tauri client;
  X-API-Key header / Sec-WebSocket-Protocol preferred.
- Bridge/memory-only create_jarvis_api wiring (tests/tools)
  keeps old /api/command + /api/memory semantics, threadpooled
  and kill/pause/secret-governed.
- JARVIS_USE_KERNEL_EXECUTION=0 is the explicit kernel rollback;
  kernel is otherwise on for every launcher.
