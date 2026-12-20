# Legacy quarantine + singular architecture (stream B, 2026-12-20)

One JARVIS: PanelState (profile, paste-key router, conversation,
profile memory + MemoryBrain) is the composition root. Legacy
API surfaces (/api/command, /api/ws, /api/memory/*, /api/status,
/api/tasks/current, /api/worldstate) are compatibility routes
over that same panel in production; bridge/memory-only wiring
(tests) keeps duck-typed behaviour in a threadpool. There is no
global cwd-relative FridayMemory, no env-key kernel operator,
and no legacy Playwright/automation resurrection path in
production wiring.

## Module matrix (recomputed 2026-12-20, static + dynamic/string)

Entrypoints: main.py, start_jarvis.py, python -m friday.api.server,
python -m jarvis.api.server, python -m friday.daemon.
353 production modules (friday/ + jarvis/): 276 reachable,
1 explicit-CLI-only (friday.benchmarks.speed; hardening.doctor is
also reachable), 76 quarantined-unreachable. The earlier
"123 unreachable" count did not include the kernel tree that
server wiring imports inside functions; AST walk over all
entrypoints (incl. function-level and string-literal imports)
is the evidence here. Guard: tests/friday/test_nonvoice_wiring_guard.py
fails if the unreachable set changes without updating this file.

### Quarantined packages (zero production inbound; test/library only)

| Package | Modules | Classification |
|---|---|---|
| friday.environments | 18 | quarantine: chapter library, superseded by human/windows surface |
| friday.benchmarks (non-speed) | 8 | quarantine: benchmark library; speed is explicit CLI |
| friday.domains | 6 | quarantine: capability compositions, no production caller |
| friday.plugins | 5 | quarantine: marketplace-ready design, not wired; do not claim |
| friday.resources | 5 | quarantine: resource registry/scheduler library |
| friday.evolution | 4 | quarantine: frozen per audit direction |
| friday.goals | 4 | quarantine: goal graph library; panel tasks/scheduler are production |
| friday.intent | 4 | quarantine: conversation parser is production intent |
| friday.federation | 3 | quarantine: frozen per audit direction |
| friday.capabilities contracts/motor/registry | 3 | quarantine: abilities registry is production |
| friday.background | 2 | quarantine: daemon loops are production background |
| friday.brain people/memory_import | 2 | quarantine duplicates: memory_import.PeopleKnowledge / MemoryImportStore are wired; delete after porting script/test refs |
| friday.horizon | 2 | quarantine: long-horizon library |
| friday.identity | 2 | quarantine: profile store is production identity |
| friday.shell | 2 | quarantine: shell config validation, packaging-test only |
| friday.verification engine/evidence_repo | 2 | quarantine: verification publisher is wired, engine is not |
| friday.actions.browser_factory | 1 | quarantine: safety rule (never wrong-profile desktop) not yet wired into bridge; wire-or-delete decision for operator stream |
| friday.human.route_planner | 1 | quarantine: fastpath/operator routing is production |
| friday.perception.contracts | 1 | quarantine |
| friday.signin.fixtures | 1 | keep explicit test fixture (tests + hard-task script import it) |

### Deleted in stream B (evidence: zero references)

- friday/actions/browser_session.py: legacy Playwright wrapper
  importing quarantined automation.playwright_manager.
- friday/actions/profile_clone.py: copied Cookies/Login Data
  session state into a clone profile; credential-copying dead
  code, contrary to broker/real-profile design.
- friday/api/schemas/perception.py: unreferenced schema.
- Root junk: "pytest - Copy.ini", "New Text Document.txt".

GitHub snapshot push cannot represent deletions: these 5 paths
must be deleted in the integration/push step or they will
resurrect on GitHub. Local tree is correct.

### Legacy top-level tree (importable, never production-imported)

automation/ (26 py), core/ (14), awareness/ (12), services/ (6),
plugins/ (5), memory/ (3), server/ (2), ui/ (2), remote/ (2),
security/ (2), mobile_dashboard/, plus root legacy modules
(capabilities.py, memory_core.py, vector_memory.py, voice_io.py,
wake_word_listener.py, *_test.py scripts). Guard test forbids
friday/jarvis/entrypoint imports of these trees. Deleting the
whole tree is a separate owner-visible decision (tests still
reference parts); quarantine is enforced, not just documented.
start_remote_server.py is a refusal stub (was: legacy server
behind a hard-coded key). start_friday.py delegates to the
singular launcher. FRIDAY_ENABLE_LEGACY_PLAYWRIGHT is ignored
with a warning. Bridge legacy-automation fallback removed.

### Compatibility behaviour (honest)

- ?token= WS auth still accepted for the existing Tauri client;
  X-API-Key header / Sec-WebSocket-Protocol preferred.
- Bridge/memory-only create_jarvis_api wiring (tests/tools)
  keeps old /api/command + /api/memory semantics, threadpooled
  and kill/pause/secret-governed.
- JARVIS_USE_KERNEL_EXECUTION=0 is the explicit kernel rollback;
  kernel is otherwise on for every launcher.
