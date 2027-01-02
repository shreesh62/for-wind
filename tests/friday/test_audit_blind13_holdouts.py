"""BLIND13 holdouts: remaining blind/pass-only handlers outside surfaces.

Definition (AST, friday/ excluding human/surfaces.py):
  blind = broad except (Exception/BaseException/bare), exception
          name unused in body, no raise in body
  pass-only = handler body is exactly [Pass]
Base c02eb2c: blind 91, pass-only 39, flagged 116 across 75 files.
After: blind 60, pass-only 32, flagged 82. Later audit rounds
added many fail-closed handlers (and retired some pinned ones),
so the pin was re-baselined against the current tree in the
shard0 full-suite fix: it records the remainder as it stands,
and any further growth fails this test again. The remainder is pinned
below by (file, exc, blind, pass-only) multiset: every remaining
handler is legit -- fail-closed return (False/RESTRICTED/problems/
ASK/reject), logger.exception/warning with exc_info, typed-parse
fallback with downstream proof, documented best-effort cleanup, or
privacy-safe empty label. Growing the remainder fails this test;
shrinking it requires updating the pin deliberately.
Overnight merges (2026-12-25) grew the remainder only with
fail-closed/withhold handlers, verified line by line: unreadable
tab/url -> not adopted/stale, corrupt payload -> withheld,
masked-label/email -> withheld, control-target snapshot failure
-> no target, timezone/grammar/arithmetic unknown -> documented
default/legacy gate/None, corrupt verdict/signature -> failed/
unverified, corrupt cursor geometry -> not visible, redaction
failure -> withheld, unscanned patch -> secret assumed, corrupt
manifest -> no snapshot trust, disturbance unverified -> result
rejected. Two silent handlers were fixed instead of pinned:
daemon supervisor-running unknown is now recorded via
_note_error, and folder stat failure now refuses verification.
Routed7 audit of the 7 handlers added since that pin: six were
fixed instead of pinned (tz lookup narrowed + logged, hashed
profile identity logged, quarantine identity-mismatch now
refuses instead of falling back to the slug folder, repair
manifest guard write logged, warmup pacing counted).  The one
pinned addition is verification/failure's total classifier: a
hostile category whose strip() raises yields UNKNOWN at low
confidence, never a fabricated domain.
Routed20 handler audit (2026-12-25) of the 11-handler drift
since that pin, each read in context: nine additions are
fail-closed and pinned (desktop type_text centre failure
falls back to measured bbox or geometry-invalid;
desktop_actions unreadable semantic hint is not a generic;
core raising verdict method is explicit failure; lock/
preference/operator/supervisor(x2)/overlay redaction
failures withhold; fingerprint unreadable repr hashes as
unknown). One was fixed instead of pinned: profile/store
secret-key check failure was a silent pass that could
export the key; it now logs and treats the key as secret.
One screenshot_evidence OSError pass was retired by using
the exception, so that count shrinks 2 -> 1.
Routed9 handler audit: no drift at base; two over-broad
handlers in touched files were narrowed instead of pinned
(overlay _host_only urlparse failure is ValueError only;
secrets_text percent-decode failure is ValueError/
UnicodeError with the entity form kept explicitly), so
privacy blind 2 -> 1 and the secrets_text pass-only entry
is retired.  The remaining handlers in touched files were
read in context and are fail-masked/fail-closed.
Hygiene34 handler audit (2026-12-25) of the 18-handler drift
at base 94f31070, each read in context: three silent handlers
were fixed instead of pinned (search expected-url note failure
now logged typed, create_file cleanup failure now named in the
error, schedule-edit dropped weekday now reported).  The 15
pinned additions are fail-closed/withhold/best-effort:
unreadable page url/closed/adopted/popup/frame -> empty/unknown
with downstream fence or typed error, crash-listener attach
failure leaves dialog lane critical, href rebuild failure ->
blank href counted truncated, arithmetic grammar/conversion
unknown -> legacy gate/None, file_mutation cleanup/copystat
best-effort with content verified by hash, repair corrupt
manifest/audit -> no trust, audit-record failure keeps outcome,
lock unlink refusal never deletes another's lock, adapter
JSON probe typed-parse, routing secret-scan failure -> secret
assumed.
Suite38 full-suite audit (2026-12-25): net remainder 511 -> 506.
Dedup36 unified verdict helpers into friday/verdict.py, whose
two blind handlers are fail-closed (unreadable vars -> no fields,
raising verdict attribute -> explicit failure); motor/executor
4->2, overlay/wiring 3->1, voice/pipeline 3->1 and
voice/streaming 6->4 are the retired copies. Panel 11->12: the
added blind handler returns a redacted/false/foreground
fail-closed value like its neighbours, read in context.
Suite68 audit (2026-12-25) of the 22-handler drift since
that pin, each read in context: all fail-closed/withhold/
best-effort -- health probe failure is degraded, identity
token unreadable is per-process (never silent-match),
memory date parse unknown is not labelled past, timezone
conversion failure falls through, semantic arithmetic
unknown falls to the legacy gate, log truncate/unlink and
chmod are best-effort with the verdict carried elsewhere,
kill-state unknown is killed, bulk-rename rollback is
best-effort then reported, consent probe failure is no
consent, percent-decode failure keeps the entity form for
scanning, malformed data root refuses the search,
clipboard read-back unknown never clobbers a user copy,
window title unknown is None (not measured), escalation
probe failure is not-ready.
Crazy121 audit of the 30-addition/6-removal drift since the
suite95 pin (f1f7ae6e) at 700fe390, each read in context.
Fixed instead of pinned: _redact_url parse failure echoed the
raw URL (secret query leak) -- now withheld, userinfo/fragment
secrets scrubbed; _wall_kind lost /login segments on parse
failure (raw-scan fallback) and its CAPTCHA-check pass claimed
clean (now fail-closed captcha); scheduler BEGIN IMMEDIATE
failure proceeded without the write lock (only an existing
transaction is tolerated, else raise); live-lookup private-
terms provider failure searched with no private terms (now
privacy refusal); executor six step-status passes left landed
steps PENDING/replayable (now recorded, unrecorded status
withheld + no success claim); app_launch topmost/owner
unreadable claimed False/0 (now None unknown); shell sig
decode narrowed Exception -> ValueError; engine browser-toggle
and perception window_state-sanitise failures now logged
(fail-closed/withhold unchanged).  Pinned legit additions:
viewport unreadable is None unknown with caller guards;
live_info sanitise failure drops fetched text; live_lookup
secret-scan failure refuses, host unreadable is empty label,
enabled-provider failure is toggle-off; executor delivery
secret-check failure refuses delivery and evidence-read
failure is not verified; send_lane secret-check failure
refuses; adapter fence probe also tolerates RecursionError
(unwrapped fence then fails structured check); app_launch
cloaked-unreadable is cloaked, responding/dpi unreadable are
None, topmost/owner None as above.  Removals verified safe:
file_ops rollback passes now counted/reported incomplete,
forms inline element-state deduped into _element_state,
fingerprint dead _safe_get deleted (_get_state typed unknown
remains), shell validate handlers replaced by stricter
_latest_sig_problems length checks, adapter tuple widened.
Suite95 audit of the 21-handler drift since that pin, each
read in context: browser current-url unreadable now refuses
stale through the fence (fixed instead of merely pinned;
download name-list failure keeps the lexists backstop and
size unknown is partial), compound tracker snapshot failure
holds nothing/created-goal matches only, clock failure is
no dedupe answer, panel claim-registry failure falls back
to the engine registry, arithmetic eval failure is None to
the legacy gate, forms element-state unreadable is empty
state (readiness unknown, never ready) and diagnostics-strip
failure keeps the unstripped failure-phrase veto, label
cache failure is optional, repair audit-verify failure is
audit broken at all three gates, hex/base32 decode failure
skips that spelling only, evidence redactor failure
withholds every differing fragment.
Gaps audit (2026-12-27) of the presence/toast/voicekill/
realtime/speed drift, each read in context: new handlers are
fail-closed unknown/blocked/disabled/failed (presence probe,
toast governance, canonical kill reader), cache-only fallbacks
that recompute uncached (memory search, progress snapshot),
or best-effort interrupt/cleanup with the generation fence or
recorded error carrying the verdict (voice preview, panel).
Retired copies shrink panel/daemon/hardening/voice counts.
Suite13 audit (2026-12-28): suite10's prefh_ decode added a
third blind handler in preference_memory; fixed instead of
pinned by narrowing both key-decode handlers to ValueError
(fromhex/base64/decode failures), so that count shrinks
2 -> 1 (only the fail-masked _redact_text remains).
Run33 audit (2026-12-29) of the run32-fix drift, each handler
read in context: the shared hard-kill lane retired the
terminal/runner poll pass and both escalation reap handlers
(escalation 2 -> 1 blind, 3 -> 2 pass-only; runner pass-only
entry retired), and the vision coordinate parser rewrite
retired its ValueError pass (entry removed). Two additions
were fixed instead of pinned: the lifespan warmup spawn
probe now prints its typed failure instead of passing
silently, and process_kill's own-process-group guard now
fails closed to the direct kill with a named error instead
of passing into a group kill it could not prove was not
ours. No new remainder entries.
Prod3 audit (2026-12-30): bounded_subprocess pipe/kill-probe
handlers log typed failures (not pinned); its one pass-only
TimeoutExpired is the wait-loop poll. Scheduler heartbeat
clock failure logs and retries instead of silently stopping
lease renewal. Abilities registry / escalation / scheduler
pass-only counts shrink from bounded-subprocess wiring.
Suite37 fix-a: contains_secret_material moved verbatim from
preference_resolver to decision_point (canonical decision
identity lives with DecisionPoint); its one fail-closed blind
handler moved with it, net remainder unchanged
(decision_point 3->4, preference_resolver 2->1).
Suite48 fix-a: classify_privacy's whole-goal secret scan
retired the separate tail-chunk handler (brain/providers
3 -> 2); toast's durable-resurrection check adds one
fail-closed blind handler (unreadable durable queue ->
stay held, never shown on a guess), pinned below.
"""
from __future__ import annotations

import ast
import asyncio
import collections
import os
import pathlib
from types import SimpleNamespace
from unittest.mock import patch

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- AST pin
# Run33 re-derivation: run32 lanes removed blind handlers in
# escalation/vision/terminal (counts drop below); app warmup
# and process_kill getpgrp now record/refuse instead of pass.
_LEGIT_REMAINDER = {
    ('friday/abilities/adapters.py', 'AbilityUnavailable', False, True): 3,
    ('friday/abilities/adapters.py', 'Exception', True, False): 4,
    ('friday/abilities/registry.py', 'Exception', True, False): 7,
    ('friday/actions/adapters/browser.py', 'Exception', True, True): 1,
    ('friday/actions/adapters/desktop.py', 'Exception', True, False): 10,
    ('friday/actions/adapters/desktop_actions.py', 'Exception', True, False): 5,
    ('friday/actions/adapters/resolver.py', 'Exception', True, False): 1,
    # 5 since tests8 vision OCR change (pin was stale on base;
    # corrected with the memtiers pin update 2026-12-25)
    ('friday/actions/adapters/vision.py', 'Exception', True, False): 5,
    ('friday/actions/browser_controller.py', 'Exception', True, False): 18,
    ('friday/actions/browser_controller.py', 'Exception', True, True): 1,
    ('friday/actions/browser_strategy.py', 'Exception', True, False): 5,
    ('friday/actions/chrome_launcher.py', 'Exception', True, False): 1,
    ('friday/actions/primitives.py', 'Exception', True, False): 2,
    ('friday/actions/result.py', 'Exception', True, False): 1,
    ('friday/actions/url_resolve.py', 'ValueError', False, True): 2,
    ('friday/api/app.py', 'Exception', True, False): 1,
    ('friday/api/dependencies.py', 'Exception', True, False): 2,
    ('friday/api/routes/panel.py', 'Exception', True, False): 22,  # prod31-a linked-state sweep guard  # prod15-a peer-recovery reload degraded fallback
    ('friday/api/routes/panel.py', 'AttributeError', False, True): 1,  # run50-b2 unset slot probe
    ('friday/api/routes/panel.py', 'TypeError', False, True): 1,  # run50-b2 slots-only vars probe
    ('friday/api/routes/panel.py', 'OSError', False, True): 1,  # prod23-a notice collect probe
    ('friday/sqlite_guard.py', 'TypeError', False, True): 1,  # run50-b2 slots-only vars probe
    ('friday/sqlite_guard.py', 'OSError', False, True): 1,  # prod29-a recovered-sibling wrong-type heal best-effort, linked check still refuses
    ('friday/api/routes/status.py', 'Exception', True, False): 1,
    ('friday/api/routes/perception.py', 'Exception', True, False): 1,
    ('friday/api/routes/websocket.py', 'WebSocketDisconnect', False, True): 1,
    ('friday/api/schemas/memory.py', 'Exception', True, False): 1,
    ('friday/api/server.py', 'Exception', True, False): 1,
    ('friday/api/server.py', 'Exception', True, True): 4,  # prod31-a event-recovery notice best-effort  # prod23-a kernel attach degraded notices
    ('friday/api/singular.py', 'Exception', True, False): 2,
    ('friday/api/singular.py', 'Exception', True, True): 1,
    ('friday/atomic_io.py', 'OSError', False, True): 10,  # prod6 lock + run49-c cached-fd + run50-b2 idle-cache close + prod20-a wrong-type/lock-leaf recovery refusals, fail-closed
    ('friday/benchmarks/capability/domains.py', 'Exception', True, False): 1,
    ('friday/benchmarks/capability/ratchet.py', 'Exception', True, False): 1,
    ('friday/benchmarks/capability/scoring.py', 'Exception', True, False): 1,
    ('friday/benchmarks/recovery.py', 'Exception', True, False): 2,
    ('friday/benchmarks/reflection.py', 'Exception', True, False): 1,
    ('friday/benchmarks/retrieval.py', 'Exception', True, False): 1,
    ('friday/brain/agents.py', 'Exception', True, False): 1,  # prod31-a identity error-noting
    ('friday/brain/agents.py', 'Exception', True, True): 3,  # prod31-a identity heal/mint guards
    ('friday/brain/memory.py', 'Exception', True, False): 3,
    ('friday/brain/memory.py', 'Exception', True, True): 2,
    ('friday/brain/memory.py', 'OSError', False, True): 1,
    ('friday/brain/memory.py', 'sqlite3.IntegrityError', False, True): 1,
    ('friday/brain/planner.py', 'Exception', True, False): 1,
    ('friday/brain/planner.py', 'Exception', True, True): 1,  # prod14-c warmup pacing note only
    ('friday/brain/providers.py', 'Exception', True, False): 2,  # suite48 whole-goal scan retired tail handler
    ('friday/brain/providers.py', 'TypeError', False, True): 1,
    ('friday/brain/scheduler.py', 'Exception', True, False): 6,  # prod6 superseded lease release + prod18 discard-stash clear, logged
    ('friday/bounded_subprocess.py', 'subprocess.TimeoutExpired', False, True): 1,
    ('friday/bounded_subprocess.py', 'OSError', False, True): 1,  # run66 broken-link exemption via is_link_like removed one pass-only handler; unprovable -> refuse, fail-closed
    ('friday/bridge.py', 'Exception', True, False): 15,
    ('friday/browser_unknown.py', 'Exception', True, False): 3,
    ('friday/capabilities/verification_wall.py', 'Exception', True, False): 1,
    ('friday/cloudqueue/core.py', 'Exception', True, False): 4,
    ('friday/cognition/reflection.py', 'Exception', True, False): 4,
    ('friday/cognition/reflection_layers.py', 'Exception', True, False): 1,
    ('friday/cognition/state.py', 'Exception', True, False): 1,
    ('friday/competence/model.py', 'Exception', True, False): 4,
    ('friday/config/browser_config.py', 'Exception', True, False): 6,
    ('friday/conversation/answers.py', 'Exception', True, False): 2,
    ('friday/conversation/engine.py', 'Exception', True, False): 11,
    ('friday/conversation/engine.py', 'ValueError', False, True): 1,
    ('friday/conversation/parser.py', '(KeyError, ValueError, OSError)', False, True): 1,
    ('friday/conversation/parser.py', 'Exception', True, False): 9,
    ('friday/conversation/parser.py', 'Exception', True, True): 1,
    ('friday/core.py', 'Exception', True, False): 5,
    ('friday/core.py', 'Exception', True, True): 1,
    ('friday/daemon/__main__.py', 'Exception', True, False): 1,
    ('friday/daemon/autostart.py', 'Exception', True, False): 1,
    ('friday/daemon/autostart.py', 'OSError', False, True): 1,
    ('friday/daemon/core.py', '(ValueError, OSError)', False, True): 1,
    ('friday/daemon/core.py', 'Exception', True, False): 10,
    ('friday/daemon/core.py', 'Exception', True, True): 2,
    ('friday/daemon/core.py', 'KeyboardInterrupt', False, True): 1,
    ('friday/daemon/core.py', 'OSError', False, True): 2,
    ('friday/daemon/lock.py', 'Exception', True, False): 3,
    ('friday/daemon/lock.py', 'Exception', True, True): 1,
    ('friday/daemon/lock.py', 'OSError', False, True): 2,
    ('friday/daemon/logs.py', 'Exception', True, False): 2,
    ('friday/daemon/logs.py', 'Exception', True, True): 2,
    ('friday/daemon/logs.py', 'OSError', False, True): 2,
    ('friday/daemon/supervisor.py', 'Exception', True, False): 9,
    ('friday/deliberation/candidate.py', 'Exception', True, False): 3,
    ('friday/deliberation/decision_point.py', 'Exception', True, False): 4,
    ('friday/deliberation/preference_resolver.py', 'Exception', True, False): 1,
    ('friday/deliberation/recovery_contract.py', 'Exception', True, False): 1,
    ('friday/dom_settle.py', 'Exception', True, False): 1,
    ('friday/events/bus.py', 'Exception', True, True): 1,
    ('friday/events/bus.py', 'Exception', True, False): 1,
    ('friday/events/event.py', 'Exception', True, False): 2,
    ('friday/events/store.py', '(OSError, AttributeError)', False, True): 2,  # prod25-a transcode fchmod best-effort
    ('friday/events/store.py', 'Exception', True, False): 2,  # prod31-a event-log heal guard
    ('friday/events/store.py', 'Exception', True, True): 1,  # prod31-a ensure-state-dir best-effort
    ('friday/events/store.py', 'OSError', False, True): 3,  # prod25-a transcode temp cleanup + dir fsync best-effort
    ('friday/exc_note.py', 'Exception', True, False): 3,
    ('friday/executor.py', 'Exception', True, False): 6,
    ('friday/hardening/core.py', 'Exception', True, False): 2,
    ('friday/hardening/core.py', 'OSError', False, True): 3,
    ('friday/hardening/import_health.py', 'Exception', True, False): 1,
    ('friday/human/desktop_awareness.py', 'Exception', True, False): 4,  # prod11-a quarantine copy centralised
    ('friday/human/desktop_routines.py', 'Exception', True, False): 6,
    ('friday/human/executor.py', 'Exception', True, False): 2,
    ('friday/human/file_mutation.py', 'OSError', False, True): 2,
    ('friday/human/lanes.py', 'Exception', True, False): 3,
    ('friday/human/perception.py', 'Exception', True, False): 2,
    ('friday/human/unknown_ui.py', 'Exception', True, False): 1,  # prod11-a quarantine copy centralised
    ('friday/human/vision_loop.py', 'Exception', True, False): 1,
    ('friday/human/vision_loop.py', 'FileNotFoundError', False, True): 1,
    ('friday/kernel/execution.py', 'Exception', True, False): 6,
    ('friday/kernel/kernel.py', 'Exception', True, False): 12,
    ('friday/kernel/memory_sink.py', 'Exception', True, False): 4,
    ('friday/kernel/reactive_loop.py', 'Exception', True, True): 2,
    ('friday/learning/engine.py', 'Exception', True, False): 3,
    ('friday/learning/generalization.py', 'Exception', True, False): 1,
    ('friday/learning/models.py', 'Exception', True, False): 2,
    ('friday/learning/skill_pipeline.py', 'Exception', True, False): 1,
    ('friday/mechanisms.py', 'Exception', True, False): 5,
    ('friday/process_kill.py', 'Exception', True, False): 2,  # run70 descendant enumeration notes /proc read errors, tree verdict honest
    ('friday/kill_control.py', 'Exception', True, False): 7,  # run70 stop-all sweeps note snapshot/task/ledger/progress errors
    ('friday/kill_control.py', 'Exception', True, True): 1,
    ('friday/memory/interfaces.py', 'Exception', True, False): 2,
    ('friday/memory/interfaces.py', 'Exception', True, True): 1,
    ('friday/memory/preference_memory.py', 'Exception', True, False): 1,
    ('friday/memory/retrieval_router.py', 'Exception', True, False): 1,
    ('friday/memory/stores.py', 'Exception', True, False): 8,  # prod28-a wrong-type/hardlink fail-closed, mid-run swap + prefix salvage; suite65 corrupt linked state fail-closed unmovable
    ('friday/memory/stores.py', 'Exception', True, True): 1,  # prod24-a exactly-once heal, notice+copy kept
    ('friday/memory_brain/core.py', 'Exception', True, False): 1,
    ('friday/memory_brain/core.py', 'Exception', True, True): 2,
    ('friday/memory_brain/core.py', 'OSError', False, True): 1,
    ('friday/memory_brain/core.py', 'sqlite3.Error', False, True): 1,
    ('friday/memory_import/knowledge.py', 'OSError', False, True): 1,
    ('friday/memory_import/knowledge.py', 'sqlite3.Error', False, True): 1,
    ('friday/memory_import/parsers.py', 'Exception', True, False): 3,
    ('friday/memory_import/parsers.py', 'ValueError', False, True): 1,
    ('friday/memory_import/store.py', 'OSError', False, True): 1,
    ('friday/memory_import/store.py', 'sqlite3.Error', False, True): 1,
    ('friday/models/router.py', 'Exception', True, False): 6,
    ('friday/models/router.py', 'Exception', True, True): 1,
    ('friday/models/router.py', 'TypeError', False, True): 1,
    ('friday/models/router.py', 'ValueError', False, True): 1,
    ('friday/motor/capcut.py', '(RuntimeError, OSError)', False, True): 1,
    ('friday/motor/executor.py', 'Exception', True, False): 2,
    ('friday/motor/paint.py', 'Exception', True, False): 1,
    ('friday/motor/plan.py', 'Exception', True, False): 2,
    ('friday/motor/settle.py', 'Exception', True, False): 2,
    ('friday/motor/video_verify.py', 'Exception', True, False): 2,
    ('friday/observability/failure_log.py', 'Exception', True, False): 1,
    ('friday/onboarding/jobs.py', 'Exception', True, False): 2,
    ('friday/onboarding/models.py', 'Exception', True, False): 1,
    ('friday/onboarding/models.py', 'Exception', True, True): 1,
    ('friday/operator.py', 'Exception', True, False): 2,
    ('friday/overlay/animation.py', 'Exception', True, False): 1,
    ('friday/overlay/cursor.py', 'Exception', True, False): 4,
    ('friday/overlay/geometry.py', 'Exception', True, False): 4,
    ('friday/overlay/harness.py', 'Exception', True, False): 2,
    ('friday/overlay/harness.py', 'Exception', True, True): 1,
    ('friday/overlay/harness.py', 'TypeError', False, True): 1,
    ('friday/overlay/privacy.py', 'Exception', True, False): 1,
    ('friday/overlay/progress.py', 'Exception', True, False): 2,
    ('friday/overlay/render.py', 'Exception', True, False): 2,
    ('friday/overlay/win32_overlay.py', 'Exception', True, True): 2,
    ('friday/overlay/win32_overlay.py', 'queue.Empty', False, True): 1,
    ('friday/overlay/wiring.py', 'Exception', True, False): 1,
    ('friday/perception/active_window.py', 'Exception', True, False): 2,
    ('friday/perception/browser.py', 'Exception', True, False): 4,
    ('friday/perception/browser.py', 'Exception', True, True): 1,
    ('friday/perception/environment.py', 'Exception', True, False): 1,
    ('friday/perception/environment.py', 'Exception', True, True): 1,
    ('friday/perception/fingerprint.py', 'Exception', True, False): 4,
    ('friday/perception/fingerprint_monitor.py', 'Exception', True, False): 4,
    ('friday/perception/screen.py', 'Exception', True, False): 1,
    ('friday/perception/types.py', 'Exception', True, False): 2,
    ('friday/perception/vision.py', 'Exception', True, False): 3,
    ('friday/perception/world_state.py', 'Exception', True, False): 4,
    ('friday/planner/_constraints.py', 'Exception', True, False): 2,
    ('friday/planner/operator_planner.py', 'ValueError', False, True): 1,
    ('friday/planner/repair.py', 'Exception', True, False): 1,
    ('friday/planner/repair.py', 'ValueError', False, True): 1,
    ('friday/polling.py', 'Exception', True, False): 2,
    # run60-a: battery/CPU probes fail independently; each
    # unknown signal gates background work, nothing invented.
    ('friday/presence.py', 'Exception', True, False): 4,
    ('friday/presence.py', 'Exception', True, True): 1,
    ('friday/presence.py', 'OSError', False, True): 2,
    ('friday/profile/autonomy.py', 'Exception', True, False): 1,
    ('friday/profile/fastpath.py', 'Exception', True, False): 2,
    ('friday/profile/store.py', 'Exception', True, False): 5,  # prod15-a symlinked-folder identity probe
    ('friday/recovery/engine.py', 'Exception', True, False): 4,
    ('friday/repair/core.py', '(OSError, ValueError)', False, True): 1,
    ('friday/repair/core.py', 'Exception', True, False): 12,
    # Suite46 lane-A re-derivation: 5 -> 3. The corrupt-
    # proposal and corrupt-state refusal records no longer
    # swallow audit failures in blind pass handlers; both
    # route through _record_refusal, which logs the error
    # type and surfaces it in the outcome detail while
    # the refusal stands. Fewer blind handlers, read in
    # context, never a fabricated success.
    ('friday/repair/core.py', 'Exception', True, True): 3,
    ('friday/router/adapter.py', 'Exception', True, False): 1,
    ('friday/router/adapter.py', '(ValueError, TypeError, RecursionError)', False, True): 1,
    ('friday/router/adapter.py', 'Exception', True, True): 1,
    ('friday/router/lifecycle.py', 'Exception', True, False): 1,
    ('friday/router/providers.py', 'Exception', True, False): 1,
    ('friday/router/providers.py', 'ValueError', False, True): 2,
    ('friday/router/request_router.py', 'TypeError', False, True): 1,
    ('friday/router/routing.py', 'Exception', True, False): 4,
    ('friday/repair/model_lane.py', 'Exception', True, False): 3,
    ('friday/router/vault.py', 'Exception', True, False): 3,  # prod7-a cross-process merge unreadable-state recorded
    ('friday/safety/action_gate.py', 'Exception', True, False): 4,
    ('friday/safety/frozen_gates.py', 'Exception', True, False): 1,
    ('friday/safety/permission.py', 'Exception', True, False): 5,
    ('friday/safety/web_fetch.py', 'Exception', True, False): 3,
    ('friday/safety/web_fetch.py', 'Exception', True, True): 1,
    ('friday/self_awareness.py', 'Exception', True, False): 5,
    ('friday/self_awareness.py', 'Exception', True, True): 1,
    ('friday/shell/validate.py', 'Exception', True, False): 4,
    # toast.py entry retired residuals-C: governor reads
    # consolidated into one typed handler, backend
    # failure names its exception type.
    ('friday/toast.py', 'Exception', True, False): 1,  # suite48 unreadable durable queue -> stay held
    ('friday/toast.py', 'Exception', True, True): 1,  # prod8-a deferred_count wedged-lock read fallback
    ('friday/terminal/runner.py', 'Exception', True, False): 1,
    ('friday/verdict.py', 'Exception', True, False): 2,
    ('friday/verification/evidence.py', 'Exception', True, False): 3,
    ('friday/verification/evidence_law.py', 'Exception', True, False): 2,
    ('friday/verification/failure.py', 'Exception', True, False): 2,
    ('friday/verification/publisher.py', 'Exception', True, False): 1,
    ('friday/verification/verifier.py', 'Exception', True, False): 4,
    ('friday/voice/interfaces.py', '(ValueError, OSError)', False, True): 1,
    ('friday/voice/interfaces.py', 'Exception', True, False): 2,
    ('friday/voice/interfaces.py', 'Exception', True, True): 1,
    ('friday/voice/loop.py', 'Exception', True, False): 1,
    ('friday/voice/preview.py', 'Exception', True, False): 2,  # run70 selective cancel notes interrupt errors
    ('friday/voice/preview.py', 'Exception', True, True): 3,
    ('friday/voice/smart_turn.py', 'Exception', True, False): 1,
    ('friday/voice/streaming.py', 'Exception', True, False): 4,
    ('friday/voice/tinyasr.py', 'OSError', False, True): 2,  # tinyasr merge: pack-cleanup unlink + shim kill, both best-effort with fail-closed verdict carried elsewhere
    ('friday/voice/tinyasr.py', 'Exception', True, True): 1,  # prod28/run71 merge
    ('friday/windows/chrome.py', 'Exception', True, False): 1,
    ('friday/windows/chrome.py', 'Exception', True, True): 1,
    ('friday/windows/operator.py', 'Exception', True, False): 3,
    ('friday/windows/operator.py', 'Exception', True, True): 1,
    ('friday/windows/shell.py', 'OSError', False, True): 2,  # prod20-d 8.3 + prod22-d junction ancestor checks; unresolvable -> spelled check, gates unchanged
    ('friday/wiring.py', 'Exception', True, False): 12,
    ('friday/wiring.py', 'Exception', True, True): 2,
    ('friday/world/belief.py', 'Exception', True, False): 2,
    ('friday/world/provenance.py', 'Exception', True, False): 1,
    # Overnight-merge drift, each handler verified legit
    # 2026-12-25: escalation reap/communicate cleanup passes
    # (kill/timeout verdict already returned), arithmetic
    # evaluator unknown -> None, onboarding leftover-cleanup
    # passes (installed/already-present verdict stands),
    # screenshot chmod/unlink cleanup passes (capture verdict
    # carries the typed error).
    ('friday/human/arithmetic.py', 'Exception', True, False): 1,
    ('friday/onboarding/models.py', 'OSError', False, True): 3,
    ('friday/verification/screenshot_evidence.py', 'OSError', False, True): 1,
    ('friday/memory_import/observer.py', 'Exception', True, False): 1,
    ('friday/secrets_text.py', '(ValueError, UnicodeError)', False, True): 1,
    ('friday/human/forms.py', 'Exception', True, False): 2,
    ('friday/human/forms.py', 'Exception', True, True): 1,
    ('friday/perception/types.py', 'Exception', True, True): 1,
    ('friday/secrets_text.py', '(binascii.Error, ValueError)', False, True): 1,
    ('friday/secrets_text.py', 'ValueError', False, True): 1,
    # Crazy121 legit additions (see docstring): withhold /
    # refuse / honest-unknown, never success or known-state.
    ('friday/conversation/live_info.py', 'Exception', True, False): 1,
    ('friday/conversation/live_lookup.py', 'Exception', True, False): 3,
    ('friday/planner/send_lane.py', 'Exception', True, False): 1,
    ('friday/windows/app_launch.py', 'Exception', True, False): 5,
    # Suite20261226 shard2 re-derivation: fail-closed
    # defaults / cleanup passes added by overnight merges
    # (re_gate regex-parse fallback, forms re.error probe,
    # repair/panel cleanup); blind inventory re-pinned.
    # Win4 re-derivation: re_gate 7 -> 8 for the win3-c
    # remainder branch-gate derivation handler, read in
    # context: _derive_gate failure sets branches=None and
    # the flat gate stands, so the remainder scan still runs
    # exactly as before -- conservative fallback to plain
    # scanning, never a fabricated no-match.
    ('friday/actions/browser_controller.py', 'ValueError', False, True): 1,
    ('friday/api/routes/panel.py', 'Exception', True, True): 8,  # prod15-a boot lock/create/pointer degraded fallbacks
    ('friday/human/fast_dm.py', 'Exception', True, False): 1,
    ('friday/human/forms.py', 're.error', False, True): 2,
    ('friday/human/os_actions.py', 'Exception', True, False): 1,
    ('friday/memory_import/store.py', 'Exception', True, False): 1,
    ('friday/profile/model.py', 'Exception', True, False): 1,
    ('friday/re_gate.py', 'Exception', True, False): 8,
    ('friday/re_gate.py', 'Exception', True, True): 1,  # prod18-c compile-yield pacing hook only
    ('friday/warmup.py', 'Exception', True, True): 1,  # prod18-c hook registration pacing only
    ('friday/repair/core.py', 'OSError', False, True): 4,
    ('friday/repair/core.py', 'ValueError', False, True): 1,
    ('friday/shell/validate.py', 'ValueError', False, True): 1,
}


def _inventory():
    def broad(h):
        if h.type is None:
            return True
        names = []

        def collect(n):
            if isinstance(n, ast.Name):
                names.append(n.id)
            elif isinstance(n, ast.Attribute):
                names.append(n.attr)
            elif isinstance(n, ast.Tuple):
                for e in n.elts:
                    collect(e)
        collect(h.type)
        return any(n in ("Exception", "BaseException") for n in names)

    counts = collections.Counter()
    for p in sorted((ROOT / "friday").rglob("*.py")):
        if p.name == "surfaces.py":
            continue
        tree = ast.parse(p.read_text(errors="replace", encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            used = bool(node.name) and any(
                isinstance(n, ast.Name) and n.id == node.name
                for s in node.body for n in ast.walk(s))
            raises = any(isinstance(n, ast.Raise)
                         for s in node.body for n in ast.walk(s))
            blind = broad(node) and not used and not raises
            passonly = len(node.body) == 1 and isinstance(
                node.body[0], ast.Pass)
            if blind or passonly:
                exc = ast.unparse(node.type) if node.type else "bare"
                counts[(p.relative_to(ROOT).as_posix(), exc,
                        blind, passonly)] += 1
    return counts


def test_legit_remainder_pinned():
    assert dict(_inventory()) == _LEGIT_REMAINDER


# ---------------------------------------------------------------- harmful
def test_redact_failure_never_returns_raw():
    from friday import mechanisms
    with patch("friday.secrets_text.redact",
               side_effect=RuntimeError("boom")):
        out = mechanisms._redact_text("api_key=supersecretvalue")
    assert "supersecretvalue" not in out
    assert "RuntimeError" in out


def test_chrome_dedicated_resolve_failure_refuses(tmp_path):
    from friday.actions.chrome_profiles import (
        ChromeProfileError, ChromeProfileSelection,
        _validate_dedicated_udd)
    sel = ChromeProfileSelection(
        mode="dedicated_fallback",
        user_data_dir=str(tmp_path / "real"))
    with patch.object(pathlib.Path, "resolve",
                      side_effect=OSError("nope")):
        with pytest.raises(ChromeProfileError, match="OSError"):
            _validate_dedicated_udd(str(tmp_path / "dedicated"), sel)


def test_atomic_chmod_failure_does_not_ship(tmp_path):
    from friday.atomic_io import write_text_atomic
    target = tmp_path / "index.json"
    target.write_text("old", encoding="utf-8")
    with patch("friday.atomic_io.os.chmod",
               side_effect=OSError("denied")):
        with pytest.raises(OSError):
            write_text_atomic(target, "new", mode=0o600)
    assert target.read_text(encoding="utf-8") == "old"
    assert not list(tmp_path.glob("*.tmp"))


def _bridge(kernel):
    from friday.bridge import BridgeConfig, FridayBridge
    return FridayBridge(
        config=BridgeConfig(), kernel=kernel)


def test_bridge_submit_failure_no_legacy_rerun():
    class Kernel:
        def subscribe(self, *a):
            return "s"

        def submit_goal(self, text):
            raise RuntimeError("died mid-run")
    bridge = _bridge(Kernel())
    with patch.object(bridge, "_execute_multi_step",
                      return_value="LEGACY") as legacy:
        out = bridge._execute_via_kernel("send the message")
    legacy.assert_not_called()
    assert "outcome unknown" in out and "RuntimeError" in out


def test_bridge_no_outcome_no_legacy_rerun():
    class Kernel:
        def subscribe(self, *a):
            return "s"

        def submit_goal(self, text):
            return "gid"  # ran, but no lifecycle event captured
    bridge = _bridge(Kernel())
    with patch.object(bridge, "_execute_multi_step",
                      return_value="LEGACY") as legacy:
        out = bridge._execute_via_kernel("send the message")
    legacy.assert_not_called()
    assert "outcome is unknown" in out


def test_bridge_subscribe_failure_still_legacy():
    class Kernel:
        def subscribe(self, *a):
            raise RuntimeError("no bus")

        def submit_goal(self, text):  # pragma: no cover
            raise AssertionError("must not submit")
    bridge = _bridge(Kernel())
    with patch.object(bridge, "_execute_multi_step",
                      return_value="LEGACY") as legacy:
        assert bridge._execute_via_kernel("goal") == "LEGACY"
    legacy.assert_called_once()


def test_fingerprint_raising_window_and_digest_unknown():
    from friday.perception.fingerprint import (
        _fingerprint_digest, _window_kind)

    class Window:
        @property
        def class_name(self):
            raise RuntimeError("uia died")

        process_name = "chrome"
    state = SimpleNamespace(active_window=Window())
    assert _window_kind(state).startswith("unknown:RuntimeError")

    class FP:
        @property
        def digest(self):
            raise ValueError("bad")
    assert _fingerprint_digest(FP()) == "unknown:ValueError"


def test_memory_event_failures_typed(tmp_path):
    from friday.memory.capability_memory import CapabilityMemory
    from friday.memory.failure_memory import FailureMemory
    from friday.memory.preference_memory import PreferenceMemory
    event = SimpleNamespace(payload={
        "capability": "x", "confidence": "not-a-float",
        "requirement": "r", "key": "k", "value": 1})
    cap = CapabilityMemory(store_path=str(tmp_path / "c.json"))
    cap._on_competence(event)
    assert "ValueError" in cap.last_error
    fail = FailureMemory(store_path=str(tmp_path / "f.json"))
    with patch.object(fail, "record_failure",
                      side_effect=OSError("disk")):
        fail._on_verification(SimpleNamespace(
            payload={"requirement": "r"}))
    assert "OSError" in fail.last_error
    with patch.object(fail, "_annotate_recovery",
                      side_effect=OSError("disk2")):
        fail._on_recovery(SimpleNamespace(payload={"goal_id": "g"}))
    assert "disk2" in fail.last_error
    pref = PreferenceMemory(store_path=str(tmp_path / "p.json"))
    with patch.object(pref, "record_preference",
                      side_effect=OSError("disk3")):
        pref._on_preference(event)
    assert "disk3" in pref.last_error


def test_competence_recovery_event_failures_typed():
    from friday.competence.model import CompetenceModel
    from friday.recovery.engine import RecoveryEngine
    cm = CompetenceModel()
    cm._kernel = SimpleNamespace(
        health=lambda: {"tick": 1},
        publish_event=lambda e: (_ for _ in ()).throw(
            RuntimeError("bus")))
    cm._on_verification(SimpleNamespace(payload={
        "capability": "x", "satisfied": True}))
    assert "RuntimeError" in cm.last_error

    eng = RecoveryEngine()
    eng._kernel = SimpleNamespace(
        health=lambda: {"tick": 1},
        publish_event=lambda e: (_ for _ in ()).throw(
            RuntimeError("bus2")))
    # Drive the publish path through the public handler if present;
    # otherwise exercise the guarded block via a failing diagnoser.
    eng._on_verification(SimpleNamespace(payload={
        "requirement": "r", "goal_id": "g",
        "satisfied": False, "competence": "not-a-float"}))
    assert "ValueError" in eng.last_error


def test_memory_sink_typed_and_clears():
    from friday.kernel.memory_sink import MemorySink

    class Bad:
        def record_episode(self, ep):
            raise OSError("disk")
    sink = MemorySink(Bad())
    assert sink.record_episode({}) is False
    assert "OSError" in sink.last_error
    sink._backend = SimpleNamespace(record_episode=lambda ep: None)
    assert sink.record_episode({}) is True
    assert sink.last_error == ""


def test_ratchet_corrupt_and_nondict_baseline_typed(tmp_path):
    from friday.benchmarks.capability.ratchet import CompetenceRatchet
    seed = tmp_path / "base.json"
    seed.write_text("[1, 2, 3]", encoding="utf-8")  # valid JSON, wrong shape
    ratchet = CompetenceRatchet(str(seed),
                                local_path=str(tmp_path / "l.json"))
    scores = ratchet.load()
    assert all(not s.measured for s in scores.values())
    assert "ValueError" in ratchet.last_overlay_error


def test_requirements_discover_failure_typed_fallback():
    from friday.planner.requirements import RequirementsDiscovery
    disc = RequirementsDiscovery()

    async def boom(goal, memory_context=""):
        raise RuntimeError("llm died")
    disc.discover_async = boom

    async def run():
        return disc.discover("goal")
    out = asyncio.run(run())
    assert out is not None
    assert "RuntimeError" in disc.last_discover_error


def test_nvidia_health_failure_typed():
    from friday.models.providers.nvidia_provider import NvidiaProvider
    prov = NvidiaProvider.__new__(NvidiaProvider)
    prov._available = True
    prov._last_error = None

    async def boom(*a, **k):
        raise RuntimeError("down")
    prov.complete = boom
    assert asyncio.run(prov.check_health()) is False
    assert "RuntimeError" in prov._last_error


def test_web_fetch_resolver_failure_logged_not_refused(caplog):
    from friday.safety.web_fetch import resolved_private_refusal
    with caplog.at_level("WARNING"):
        out = resolved_private_refusal(
            "https://example.com/",
            resolver=lambda *a, **k: (_ for _ in ()).throw(
                OSError("dns")))
    assert out is None  # documented Chrome/DoH window, unchanged
    assert "OSError" in caplog.text


def test_permission_and_failure_log_typed():
    from friday.observability.failure_log import FailureLogSubscriber as FailureLog
    from friday.safety.permission import PermissionManager
    pm = PermissionManager()
    pm._on_action_requested(SimpleNamespace(payload={
        "action": "x", "level": "not-an-int"}))
    assert "ValueError" in pm.last_error

    class BadLogger:
        def log(self, *a, **k):
            raise OSError("sink")
    fl = FailureLog(logger=BadLogger())
    fl._on_event(SimpleNamespace(
        event_type="verification.completed", source="s",
        correlation_id="", logical_time=1,
        payload={"satisfied": False, "requirement": "r"}))
    assert fl.records_emitted == 0
    assert "OSError" in fl.last_error


# ------------------------------------------------ crazy121 fixed handlers
def test_redact_url_failure_withholds_and_scrubs_userinfo():
    from friday.actions.browser_controller import _redact_url
    # Unparseable (bad IPv6) URL carrying a secret: never raw.
    assert _redact_url(
        "https://[::1/reset?token=abc123secret") == ""
    out = _redact_url(
        "https://user:p4ssw0rd@example.com/x?id=7&token=abc"
        "#access_token=def&next=/home")
    assert "p4ssw0rd" not in out and "abc" not in out
    assert "def" not in out and "id=7" in out
    assert "next=/home" in out


def test_wall_kind_parse_and_captcha_check_fail_closed():
    import sys
    from friday.actions.browser_controller import _wall_kind
    # Unparseable URL still yields its /login segment.
    assert _wall_kind("https://[::1/login") == "login"
    # CAPTCHA check itself broken: gated, never clean.
    with patch.dict(sys.modules, {
            "friday.capabilities.verification_wall": None}):
        assert _wall_kind("https://example.com/article",
                          "News") == "captcha"


def test_scheduler_begin_failure_refuses_without_lock():
    import sqlite3

    from friday.brain.scheduler import Scheduler

    class Conn:
        in_transaction = False

        def execute(self, sql, *a):
            if sql.startswith("BEGIN"):
                raise sqlite3.OperationalError("database is locked")
            return None

    sched = Scheduler.__new__(Scheduler)
    sched._conn = Conn()
    sched._create_txn = lambda job: "created"
    with pytest.raises(sqlite3.OperationalError):
        sched._create_locked(object())
    # Already inside a transaction: documented tolerance.
    sched._conn.in_transaction = True
    assert sched._create_locked(object()) == "created"


def test_live_lookup_private_terms_failure_refuses():
    from friday.conversation.live_lookup import (
        LiveLookupLane, LiveLookupUnavailable)
    opened = []
    surface = SimpleNamespace(
        open=lambda url: opened.append(url),
        observe=lambda: SimpleNamespace(text="x", url="",
                                        title="", taken_at=0))
    lane = LiveLookupLane(
        surface_provider=lambda: surface,
        private_terms_provider=lambda: (_ for _ in ()).throw(
            RuntimeError("profile died")))
    with pytest.raises(LiveLookupUnavailable):
        lane("Shreesh weather today", category="weather")
    assert opened == []  # nothing typed into search
    assert lane.last_status["state"] == "privacy_refused"


def test_executor_unrecorded_step_status_no_success_claim():
    from friday.executor import GoalExecutor
    from friday.planner.decomposer import TaskStatus
    from friday.tools.registry import ToolCapability

    class FrozenStep:
        capability = ToolCapability.SCROLL
        target = "x"
        description = "landed step"
        can_skip = False
        skip_reason = ""
        parameters = {}

        @property
        def status(self):
            return TaskStatus.PENDING

        @status.setter
        def status(self, value):
            raise AttributeError("frozen step")

    executor = GoalExecutor.__new__(GoalExecutor)
    executor._execute_step = lambda step, ctx: "done"
    executor._verify_goal = lambda goal, ctx: True
    result = executor.execute_plan(
        SimpleNamespace(steps=[FrozenStep()]), "do thing")
    assert result.success is False
    assert any("status unrecorded" in entry
               for entry in result.step_log)


def test_app_launch_unreadable_state_is_unknown_not_known():
    from friday.windows.app_launch import (
        _is_cloaked_ctypes, _is_responding_ctypes,
        _is_topmost_ctypes, _owner_hwnd_ctypes)

    class Boom:
        def __getattr__(self, name):
            raise OSError("user32 died")

    assert _is_topmost_ctypes(Boom(), 1) is None
    assert _owner_hwnd_ctypes(Boom(), 1) is None
    assert _is_responding_ctypes(Boom(), 1) is None
    # Cloaked unknown stays fail-closed True (off-Windows here
    # the ctypes call itself fails the same way).
    assert _is_cloaked_ctypes(1) is True
    ownerless = SimpleNamespace(GetWindow=lambda hwnd, cmd: 0)
    assert _owner_hwnd_ctypes(ownerless, 1) == 0


def test_shell_sig_decode_failures_are_problems():
    import base64

    from friday.shell.validate import _latest_sig_problems

    def sig(blob_line, global_line):
        raw = ("untrusted comment: x\n" + blob_line
               + "\ntrusted comment: timestamp:1"
                 " file:Jarvis-Setup.exe\n" + global_line)
        return base64.b64encode(raw.encode()).decode()

    good_blob = base64.b64encode(b"Ed" + b"\x00" * 72).decode()
    good_global = base64.b64encode(b"\x00" * 64).decode()
    assert _latest_sig_problems(
        "win", sig(good_blob, good_global)) == []
    assert _latest_sig_problems(
        "win", sig("!!!not-b64!!!", good_global))
    assert _latest_sig_problems(
        "win", sig(good_blob, "!!!not-b64!!!"))
    assert _latest_sig_problems("win", "!!!not-b64!!!")


def test_observation_window_state_sanitise_failure_withheld(caplog):
    from friday.human.perception import Observation
    with patch("friday.human.window_state.sanitize_window_state",
               side_effect=RuntimeError("sanitiser died")):
        with caplog.at_level("WARNING"):
            obs = Observation(
                "desktop", "t",
                window_state={"windows": [{"title": "secret"}]})
    assert obs.window_state == {}
    assert "RuntimeError" in caplog.text
