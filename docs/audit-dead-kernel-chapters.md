# Dead-kernel retirement — decisions record (2026-12-23)

Owner decision (2026-12-23): fix/organise everything
on the Muse PC for the final candidate. The dead inventory
formerly listed here (29 whole modules + 45 dead public defs
>=20 lines, re-verified round 9 at `aab29db`) is resolved:

- **WIRED (1 def):** `friday.verification.failure.StructuredFailure`
  — `friday/memory/failure_memory.py::record_structured` already
  consumed it duck-typed; it now imports the real type and
  consumes a `StructuredFailure` through its typed fields
  (`isinstance` branch), with duck-typed objects keeping the
  previous getattr behaviour unchanged. Guard:
  `test_structured_failure_wired_into_failure_memory`.
- **RETIRED (everything else):** the 29 modules and the other
  44 defs were deleted, with their `__init__` imports/`__all__`
  exports and the test code that only tested them. Live-surface
  tests were preserved (mixed tests were edited, not deleted,
  where the live part was separable; `_explicit_failure` tests
  were repointed to its new home, see below).
- `friday/actions/primitives.py` imported `_explicit_failure`
  from the dead `friday.actions.browser`; that helper (semantics
  unchanged) now lives in `primitives.py` itself.
- **Cascade/drift (32 more defs + 2 modules):** emptying the
  guard surfaced 20 defs that were already dead at `d5cbe08`
  but missing from the inventory (the guard test was already
  failing on them), plus 12 defs and `friday/windows/sta.py`/`friday/world/worlds.py`
  whose only users were retired surfaces. All retired the same
  way; listed in section 3 so the record is complete.
- Guard: `tests/friday/test_audit_dead_holdouts.py` now keeps
  `DEAD_MODULES`/`DEAD_DEFS` **empty** via the same AST scan
  (same reachability method; 326 modules at that base,
  308 after this retirement), so new dead code
  fails. `ENTRYPOINT_ONLY` (benchmark/daemon CLIs, motor/overlay
  harnesses, shell validator, jarvis API launcher) is unchanged:
  those are live entrypoints, not dead. The deliberate retired
  fail-closed stub `capabilities/desktop_agent.DesktopAgent`
  stays exempt (`RETIRED_REASON` is live in `executor.py`).
- Everything deleted is **recoverable via git history**
  (pre-retirement HEAD `d5cbe08`); no PC/GitHub change was made
  by this retirement. Voice stayed off; nothing was hardcoded
  to a task/app.

Method note (unchanged): a surface was "dead" when no
non-`__init__` production module imported it or used any
public name it defines, transitively. Evidence/live-alternative
below is from the round-9 inventory.

## 1. Retired modules (29 + 2 cascade)

| Module | Decision | Evidence / live alternative |
|---|---|---|
| `friday/actions/browser.py` | retire | none; browser_controller/desktop_browser/human lanes are production. **Missed in round 6**. Inventory note: Retire (S); legacy lane shape, do not wire |
| `friday/api/schemas/errors.py` | retire | re-export only. **Missed**. Inventory note: Retire (S) |
| `friday/api/schemas/events.py` | retire | re-export only, no route uses it. **Missed**. Inventory note: Retire (S) |
| `friday/benchmarks/suite.py` | retire | re-exported by `benchmarks/__init__`; the `python -m friday.benchmarks` CLI never uses it. **Missed in round 6**. Inventory note: Wire into benchmark CLI (S) or retire (S) |
| `friday/deliberation/deliberator.py` | retire | none; `preference_resolver.py` (708) + `candidate.py` (89) + `decision_point.py` (134) ARE live. Inventory note: Retire (S) or wire as deliberation stage (L). Retire lean |
| `friday/deliberation/expanded_utility.py` | retire | none, not even by Deliberator. Inventory note: Retire (S) |
| `friday/deliberation/utility.py` | retire | only dead Deliberator imports it. Inventory note: Follows Deliberator decision |
| `friday/kernel/contracts/environment.py` | retire | literal stub contract, no implementers. Inventory note: Retire (S) |
| `friday/kernel/contracts/resource.py` | retire | literal stub contract. Inventory note: Retire (S) |
| `friday/kernel/contracts/sensor.py` | retire | literal stub contract. Inventory note: Retire (S) |
| `friday/kernel/echo_runtime.py` | retire | demo only, never registered. Inventory note: Retire (S); keep only as documented demo |
| `friday/memory/runtime.py` | retire | never registered; MemorySink + retrieval router are production. Inventory note: Retire (S) or register as kernel runtime (L: overlaps FridayMemory/controller). Retire lean |
| `friday/motor/video.py` | retire | exported via `friday.motor.__all__`, no caller; capcut/paint motor paths are production. Inventory note: Wire (M: generic editor plans behind capcut lane) or retire (S) |
| `friday/overlay/hover.py` | retire | none. **Missed in round 6**. Inventory note: Wire (M: hover choice UI) or retire (S) |
| `friday/overlay/tracking.py` | retire | only dead `hover.py` imports it. **Missed in round 6**. Inventory note: Follows hover decision |
| `friday/perception/fusion.py` | retire | only dead WorldModel imports it. **Missed in round 6**. Inventory note: Follows WorldModel decision |
| `friday/perception/observation.py` | retire | only dead fusion/world_model. **Missed in round 6**. Inventory note: Follows WorldModel decision |
| `friday/planner/replanner.py` | retire | none; planner/repair + recovery engine are production. Inventory note: Retire (S) or wire into recovery (M: real replan loop + proof). Duplicate of live repair path; retire lean |
| `friday/temporal/clock.py` | retire | none. Inventory note: Retire (S) / wire with deadlines (M) |
| `friday/temporal/deadlines.py` | retire | none (`temporal/aging.py` 83 IS live via `world/belief.py`). Inventory note: Wire (M: scheduler deadlines are a real feature gap) or retire (S) |
| `friday/windows/credentials.py` | retire | re-export only; profile CredentialBroker is production. **Missed**. Inventory note: Retire (S) or wire as the Windows backend selector (S) |
| `friday/windows/devices.py` | retire | re-export only. **Missed**. Inventory note: Retire (S) / wire (M) |
| `friday/windows/input.py` | retire | `__init__` re-export only. **Missed in round 6**. Inventory note: Retire (S) or wire into windows operator ladder (M) |
| `friday/windows/notify.py` | retire | re-export only. **Missed**. Inventory note: Wire (S-M: toast approvals) or retire (S) |
| `friday/windows/office.py` | retire | re-export only. **Missed**. Inventory note: Retire (S) / wire (M) |
| `friday/windows/packages.py` | retire | re-export only; subprocess winget, never called. **Missed**. Inventory note: Retire (S) / wire (M, needs approval gating) |
| `friday/windows/system.py` | retire | only dead `devices.py` imports it; real_backends does not. **Missed in round 6**. Inventory note: Retire (S) / wire into windows operator ladder (M) |
| `friday/world/objects.py` | retire | only dead WorldModel. (Round 6 listed it as part of WorldModel; now explicit). Inventory note: Follows WorldModel decision |
| `friday/world/world_model.py` | retire | none; `belief.py` (208) + `provenance.py` (117) ARE live. Inventory note: Retire (S, but spec/API-stability tests must go too) or wire (L). Owner spec decision |
| `friday/windows/sta.py` | retire (cascade) | StaPool's only production users were dead `windows/office.py` and dead `windows.uia.UiaAdapter`; StaWorker/ComTimeout had no production caller. Live windows operator/UIA paths remain. |
| `friday/world/worlds.py` | retire (cascade) | DesiredWorld/PredictedWorld retired above; ObservedWorld's only production reference was an unused import in the retired CapabilityContract module. Belief/belief-store live. |

## 2. Dead defs inside live modules (45: 1 wired, 44 retired)

| Def | Decision | Evidence / live alternative |
|---|---|---|
| `friday.verification.failure.StructuredFailure` | **wire** | failure_memory claimed to consume it but only duck-typed; now typed import + isinstance consumption, duck behaviour unchanged |
| `friday.actions.primitives.drag` | retire | not in register_primitives, no caller; live drag paths are adapter/motor drag_drop_plan |
| `friday.actions.primitives.press_hotkey` | retire | not registered, no caller; adapter press_key/hotkey lanes are production |
| `friday.actions.primitives.press_key` | retire | not registered, no caller; adapters expose press_key, primitives type_text/navigate cover keys |
| `friday.benchmarks.capability.ratchet.CompetenceScorecard` | retire | test/script-only aggregate; CompetenceRatchet + DomainScore live via benchmark CLI (script keeps a local scorecard) |
| `friday.brain.providers.FakeProvider` | retire | test double shipped in production; tests use local fakes |
| `friday.cloudqueue.core.verify_signature` | retire | no production caller; RequestSigner/payload_hash live (events.verify_signature is a different, live function) |
| `friday.cognition.reflection.ReflectionLayer` | retire | unused enum; ReflectionEngine/reflection_layers live |
| `friday.daemon.autostart.install_script_ps1` | retire | no caller; autostart install path in daemon/autostart live functions |
| `friday.daemon.supervisor.ProcessSupervisor` | retire | no production caller; LoopSupervisor live (benchmark section removed) |
| `friday.escalation.core.FakeAdapter` | retire | test double shipped in production; script keeps a local scripted adapter |
| `friday.escalation.core.GuiDelegationAdapter` | retire | no production caller; CliDelegationAdapter/Escalator live |
| `friday.hardening.core.backup_profile` | wired (backup37) | secret-free profile backup archive + panel `GET /profiles/backup`; see docs/profile-backup.md |
| `friday.hardening.core.restore_profile` | wired (backup37) | restore into fresh profile, collision refuse/rename + panel `POST /profiles/restore`; see docs/profile-backup.md |
| `friday.human.surfaces.VisionFallback` | retire | no production caller; Browser/Desktop/OcrFallback surfaces live |
| `friday.human.vision_loop.sensitive_ocr_boxes` | retire | no production caller; vision_loop redaction paths live |
| `friday.kernel.contracts.capability.CapabilityContract` | retire | no implementers/callers; kernel contracts/runtime live |
| `friday.mechanisms.SmartTurn` | retire | no production caller; voice/smart_turn live |
| `friday.mechanisms.validate_skill_md` | retire | no production caller; mechanisms panel paths live |
| `friday.memory.controller.FridayMemory` | retire | only comments/docstrings; build_retrieval_router live; memory tiers (episodic/semantic/procedural/working JSON stores) retired 2026-12-25 (overnight memtiers): they duplicated ProfileMemory kinds (event/fact/preference) + MemoryBrain's own working/episodic/semantic/people/procedural tiers with consent domains and scoped forget, and sat outside forget-everything/secret screen; tier views on SingularMemory completed over the singular store instead (recall/search/recent/write/scoped clear/working turns, retrieval-router sources, compat routes 503 without tiers), DEAD_MODULES empty again, holdouts in tests/friday/test_overnight_memtiers_holdouts.py |
| `friday.memory_brain.embeddings.embedding_ab` | retire | no production caller; embedding providers live |
| `friday.motor.executor.VirtualCursorBackend` | retire | no production caller; Recording/Win32Pointer backends live |
| `friday.motor.paths.resample_polyline` | retire | no production caller; other path samplers live |
| `friday.motor.primitives.canvas_selection_plan` | retire | no production caller; drag_drop/resize/rotate/slider plans live |
| `friday.motor.primitives.scrollbar_plan` | retire | no production caller; see canvas_selection_plan |
| `friday.motor.primitives.timeline_scrub_plan` | retire | only dead motor/video called it; capcut/paint motor paths live |
| `friday.overlay.wiring.cooperative_pause` | retire | no production caller; tracked-task wiring live (benchmark section removed) |
| `friday.perception.fingerprint.version_confidence_factor` | retire | no production caller; fingerprint + fingerprint_monitor live in api/server |
| `friday.planner.decomposer.TaskDecomposer` | retire | no production caller; OperatorPlanner live (TaskStep/TaskPlan cascaded, TaskStatus live) |
| `friday.router.buddy.LocalModelResidency` | retire | no production caller; LocalModelCaps/local_model_caps live |
| `friday.safety.frozen_gates.hinglish_gate` | retire | no production caller; classify_v13/scope gates live (HinglishResult/extract_slots cascaded) |
| `friday.safety.frozen_gates.postcheck_extractor` | retire | no production caller; frozen_gates live paths remain |
| `friday.safety.frozen_gates.validate_53` | retire | no production caller; frozen_gates live paths remain. Validator remnants (AuthorizedEntry/ForbiddenEntry/match_entity/Slots/versions/reason codes) removed chaos round2; live surface is classify_v13 + scope_from_goal |
| `friday.safety.web_fetch.resolved_ssrf_refusal` | retire | no production caller; literal_ssrf_refusal live |
| `friday.voice.interfaces.FasterWhisperSTT` | retire (historical) | no production caller; superseded, TinyASR is the sole STT engine (voice off/last) |
| `friday.windows.audio.FakeAudioBackend` | retire | test double shipped in production; AudioAdapter live |
| `friday.windows.capture.CaptureAdapter` | retire | no production caller; Frame/capture backends live (default_capture_backends cascaded) |
| `friday.windows.real_backends.Pywin32Clipboard` | retire | only dead windows/input called it; live clipboard paths remain |
| `friday.windows.real_backends.WinregBackend` | retire | only dead windows/system called it |
| `friday.windows.real_backends.register_scheduled_task` | retire | only dead windows/system called it; daemon autostart live |
| `friday.windows.real_backends.send_unicode_text` | retire | only dead windows/input called it; live typing paths remain |
| `friday.windows.uia.FakeUiaBackend` | retire | test double shipped in production; UiaElement/live UIA paths remain (PywinautoUiaBackend cascaded) |
| `friday.windows.uia.UiaAdapter` | retire | no production caller; live UIA element/operator paths remain |
| `friday.windows.win32.FakeWin32Backend` | retire | test double shipped in production; Win32Adapter live |
| `friday.world.worlds.DesiredWorld` | retire | only dead WorldModel used it (PredictedWorld/ObservedWorld cascaded) |

## 3. Cascade / pre-existing drift retired to empty the guard (32 defs)

These were not in the round-9 inventory. "Already dead at
`d5cbe08`" means the guard scan already flagged them before
this change (inventory drift from later audit rounds);
"cascade" means their only user was a surface retired above.

| Def | Decision | Why |
|---|---|---|
| `friday.actions.primitives.wait_for` | retire | already dead at d5cbe08 (guard drift, span >=20, no caller); asyncio.wait_for is unrelated |
| `friday.daemon.autostart.uninstall_script_ps1` | retire | already dead at d5cbe08 (guard drift); sibling of install_script_ps1 |
| `friday.deliberation.preference_resolver.compute_preference_confidence` | retire | already dead at d5cbe08 (guard drift); preference_resolver live paths remain |
| `friday.human.fast_dm.resolve_recipient` | retire | already dead at d5cbe08 (guard drift); fast_dm live paths remain |
| `friday.human.pointer_layout.WindowLayoutUndo` | retire | already dead at d5cbe08 (guard drift); pointer_layout live paths remain |
| `friday.human.pointer_layout.confirmed_steps_report` | retire | already dead at d5cbe08 (guard drift) |
| `friday.human.pointer_layout.side_by_side_rects` | retire | already dead at d5cbe08 (guard drift) |
| `friday.kernel.contracts.capability.Condition` | retire | cascade: only CapabilityContract used it |
| `friday.kernel.contracts.capability.WorldStateDelta` | retire | cascade: only CapabilityContract used it (PredictedWorld then cascaded) |
| `friday.mechanisms.paste_key_fitness` | retire | already dead at d5cbe08 (guard drift); mechanisms live paths remain |
| `friday.mechanisms.verify_snapshot_ref` | retire | already dead at d5cbe08 (guard drift) |
| `friday.memory.controller.MemoryContext` | retire | cascade: only FridayMemory returned it |
| `friday.memory_brain.embeddings.Qwen3Reranker` | retire | already dead at d5cbe08 (guard drift); HttpReranker live |
| `friday.motor.coords.clamp_to_monitors` | retire | already dead at d5cbe08 (guard drift); coords live paths remain |
| `friday.overlay.progress.load_fixtures` | retire | already dead at d5cbe08 (guard drift); ProgressTracker live |
| `friday.overlay.progress.validate_event_dict` | retire | already dead at d5cbe08 (guard drift) |
| `friday.overlay.win32_overlay.virtual_screen_rect` | retire | already dead at d5cbe08 (guard drift); overlay geometry virtual_screen live |
| `friday.overlay.wiring.system_action_tracked` | retire | already dead at d5cbe08 (guard drift); other *_tracked wiring live |
| `friday.planner.decomposer.TaskPlan` | retire | cascade: only TaskDecomposer produced it (TaskStep then cascaded) |
| `friday.profile.store.GuestProfile` | retire | already dead at d5cbe08 (guard drift); ProfileStore live |
| `friday.router.providers.row_embedding_available` | retire | already dead at d5cbe08 (guard drift); router providers live |
| `friday.safety.frozen_gates.HinglishResult` | retire | cascade: only hinglish_gate returned it |
| `friday.safety.frozen_gates.extract_slots` | retire | cascade: only hinglish_gate/frozen-gate dead paths used it |
| `friday.stability.async_wait_for_stable` | retire | already dead at d5cbe08 (guard drift); stability live paths remain |
| `friday.temporal.aging.AgingItem` | retire | already dead at d5cbe08 (guard drift); KnowledgeAging live via world/belief |
| `friday.windows.real_backends.PywinautoUiaBackend` | retire | cascade: only UiaAdapter used it (windows/sta then cascaded as a module) |
| `friday.windows.real_backends.default_capture_backends` | retire | cascade: only CaptureAdapter used it |
| `friday.wiring.local_tier_for_ram` | retire | already dead at d5cbe08 (guard drift); wiring live paths remain (ram_gb then cascaded) |
| `friday.planner.decomposer.TaskStep` | retire | cascade: only TaskDecomposer/TaskPlan used it; OperatorStep live |
| `friday.wiring.ram_gb` | retire | cascade: only local_tier_for_ram used it |
| `friday.world.worlds.PredictedWorld` | retire | cascade: only CapabilityContract/WorldStateDelta projected into it |
| `friday.world.worlds.ObservedWorld` | retire | cascade: only an unused import in the retired CapabilityContract module referenced it; Belief live |

## 4. What stayed live (checked, not dead)

CLI/build/harness entrypoints (`python -m friday.benchmarks`,
`friday/daemon/__main__.py`, `jarvis/api/server.py`,
`friday/motor/harness.py`, `friday/overlay/harness.py`,
`friday/shell/validate.py` build-only) and the round-9
verified-live list (fingerprint + monitor, web_agent/research/
web_search, verification_wall, mechanisms, self_awareness,
bridge, kernel execution/checkpoint/clock/scheduler/reactive
loop/memory_sink, brain planner/memory, overlay cursor/progress,
signin, repair, cloudqueue, router service, onboarding,
memory_import, voice loop, abilities adapters) are untouched
except where a dead def inside them was removed above.
Packaging (`packaging/jarvis-daemon.spec`) referenced no
retired module by name; scripts that used retired defs
(`scripts/resource_benchmark.py`,
`scripts/kernel_validation/run_capability_benchmarks.py`,
`scripts/hard_tasks_signin.py`) were updated to live/local
equivalents. Historical research docs outside this record
were not rewritten.

## suite68 addendum (2026-12-25)

- **RETIRED:** `friday.safety.web_fetch.capped_read` — observer41
  moved every fetch lane to `pinned_fetch`/`pinned_stream`;
  `read_capped_stream` is the live capped judge.
- **INVENTORIED, awaiting wiring:** crazy59
  `friday.human.window_state` judges `verify_window_action`,
  `resolve_window_target`, `point_occluded`,
  `layout_restore_plan`. They are pure/tested, but observation
  geometry carries no hwnd/pid/process identity and surfaces
  enumerate no z-order window list, so a caller today could
  only feed unknown identity. Wire them when the surface
  enumeration lane lands, then empty `DEAD_DEFS` again.
- **WIRED (crazy99, 2026-12-25):** the surface enumeration
  lane landed. `DesktopSurface.observe` enumerates windows
  (hwnd/pid/process, rect, minimized/maximized/cloaked/
  topmost/responding/owner, z-order) and monitors (rect,
  work area, DPI) into `Observation.window_state`;
  `verify_window_action` judges executor window steps,
  `point_occluded` judges click occlusion,
  `resolve_window_target` guards title anchoring, and
  `layout_restore_plan` restores stranded windows in the
  desktop-awareness pass. `DEAD_DEFS` is empty again. Real
  Win32 enumeration proof remains PC-only.

## suite4 addendum (2026-12-26)

- **WIRED:** exec-substrate `classify_substrate_envelope` and
  `validate_snapshot_refs` (friday.human.executor_core) now judge
  production agent-desktop envelopes and snapshot refs in
  `friday/human/agent_desktop.py`, not only the trial harness.
- **SCAN SCOPE:** `substrate_trial_verdict` is called only by
  `scripts/windows_substrate_trial.py`, which the Windows proof
  workflow runs in CI. The guard now counts scripts a workflow
  actually runs as def users (parsed from
  `.github/workflows/*.yml`); arbitrary `scripts/` files still
  do not make a def live, and module candidacy remains a
  production-importer question. `DEAD_DEFS` stays empty.
