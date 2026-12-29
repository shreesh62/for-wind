# Residuals audit 2026-12-29 (branch-only onto c920d775)

Lanes A c2a6b5e7 redact/pending, B 15a4d49f recall/export,
C c5278a54 thermal/toast, D bb4b68dd planner. Octopus merge clean;
reconcile narrowed a cache-probe handler to sqlite3.Error with a
logged miss (blind13 inventory) and removed duplicate set literals
(crazy120 hygiene). PC untouched, voice off, T21 gated,
candidate/master untouched. Not perfect, not PC-ready.

## Fixed generally, reproduced first
A: redact() leaked code-word values (EN/Hinglish/Devanagari frames,
reverse, assignment, encoded) and locker/tijori code/combination
values; code word stays a remember/recall feature (not a credential),
masked on log/prompt/export/history egress, owner recall/storage
opt-in only. Corrupt pending-conversation.json silently emptied and
was overwritten; now quarantined with degraded notice, overwrite
refused if quarantine fails, per-item salvage with notice.
B: recall at 3.2k memories warm median 114-178ms -> 19.6-26.1ms,
varied unseen ~84.7ms, cold ~876ms+ -> ~234ms, 46-query snapshot
byte-identical. Memory export v2 adds core_blocks + graph
(entities/episodes/edges/brain_edges) linked-item-only, secret/
consent/tombstone/TTL safe, core tombstones, v1 compat; panel
export/import routes + UI buttons, 45MB exact-path body cap.
C: thermal real sources (Windows MSAcpi WMI + perf-counter fallback,
Linux /sys/class/thermal + passive trips), 60s cache, honest
unavailable, never fabricated. Toasts while paused/killed/quiet/
presentation/meeting defer to a bounded deduped queue, flushed
exactly once on resume; urgent safety/kill bypasses pause/quiet but
never the toast toggle.
D: planner/decomposer/requirements reject whole on decline/error/
partial wrappers, refusal prose, declined steps, outcome evidence
before producing action, later-step references, wait/screenshot-only
and unverified consequential stacking; prompts define decline shape.
Bounded real keys: NVIDIA 3 clean parsed plans 3.1-3.7s with
thinking off (partial plan honestly fenced), OpenRouter :free 1
empty-content honest fallback, no 429/503, no Groq.

## Evidence
Merged tree: residuals a-d holdouts 221 passed. Neighbours
crazy93+crazy120+blind13+surf12+prod-final a-d: 221 passed / 3
failed first run (duplicate set literals, blind13 handler drift,
money-paste timing 8.0s under parallel load); reconcile fixes +
isolated rerun of the 3 + residuals a/b: 84 passed. Lane neighbour
sets in lane reports. Compileall + diff-check clean.

## Honest residuals
Cold first recall ~234ms at 3.2k under load; real Windows thermal/
toast display PC-unproven (fixtures only); deferred toast queue
in-memory (restart loses queue, inbox persists); code phrases >4
tokens may leave a tail, router provider-error redact still misses
code-word prose; pending file corrupted after load still overwritten
on save; final-step consequential relies on executor gate/read-back
by design; live vision/OpenRouter quality, signing/updater/
Cargo.lock/GPL, real PC/Chrome Profile 1/RustyFiles, voice, T21.
