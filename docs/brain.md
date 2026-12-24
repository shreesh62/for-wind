# Brain: planner, scheduler, memory, agents

Slice 4 gives JARVIS its own brain loop without slowing the fast
path down. One coherent assistant on the surface; underneath,
exactly as much machinery as measurably helps.

## Planner (novel goals)

Order of thought, cheapest first:

1. **Fast path** — everyday commands ("open Gmail"), deterministic,
   no model call.
2. **Learned routine** — muscle memory from a past success.
3. **Heuristic** — direct site visits.
4. **Model decomposition** — only for genuinely novel goals. Steps
   are human-operator steps (open/click/type in real Chrome or
   apps, no service connectors), validated against the allowed
   action list before anything touches the laptop.
5. **Honest failure** — no provider configured means JARVIS says
   so instead of hallucinating a plan.

Privacy routing: personal goals (email, files, messages) go to the
personal provider slot (local model or no-train free tier); public
research goes to the public slot (Gemini-class free tier). Slots and
daily quotas are profile settings (`brain.personal_provider`,
`brain.public_provider`, `brain.personal_model`,
`brain.public_model`, `brain.personal_daily_quota`,
`brain.public_daily_quota`); keys live in the credential broker,
never in the profile. A quota ledger in the profile folder keeps
free tiers honest: each daily quota binds its whole slot, so
switching provider or auto-routing does not reset the allowance.

## Scheduler and watchers

Jobs live in the profile (`brain.db`): one-time, recurring
interval, daily-at-time, and file-change watchers. Missed jobs
(laptop asleep/off) catch up once or skip, per job — never
burst-fire. Every run passes the same nine broad toggles as a typed
command: `proactive_scheduled` governs acting unprompted at all,
the job's own toggle governs the capability. Results land in the
panel notifications inbox and move the orb; no third-party app is
required.

Panel API: `GET/POST /api/panel/jobs`, `DELETE /api/panel/jobs/{id}`,
`POST /api/panel/jobs/run-due`, `GET /api/panel/notifications`.

## Memory

One SQLite file in the profile (`memory/memory.db`, WAL + FTS5):
episodic events, semantic facts with source/date, preferences.
Devanagari text is normalised (NFC, zero-width joiners stripped)
with substring fallback, so Hindi/Marathi memories are findable.
Nightly consolidation turns the day's events into facts and
preferences in one batched model call (or deterministic heuristics
offline). Everything is visible, editable and deletable in the
panel Memory screen: if it is not there, JARVIS does not know it.
Secrets never enter memory.

Panel API: `GET /api/panel/memory?q=...`, `POST/PUT/DELETE
/api/panel/memory/{kind}/{id}`.

## Agents

Planner, executor, verifier and memory-curator roles as internal
async tasks. GUI hands are serialised behind one lock, because
two agents fighting over one cursor breaks tasks. Stage
checkpointing to SQLite exists in the agents layer, but operator
replan, agent resume and parallel research are **not yet wired
into the production path** (see `docs/spec-compliance.md`); do
not rely on mid-task resume after a crash today.

## Windows-first, desktop-on primary

JARVIS is fully Windows-compatible and uses Windows APIs fully
(UI Automation, Credential Manager/DPAPI, Task Scheduler hooks,
notifications) through the human operator, like a person at the
keyboard but faster and systematic. Gmail means open Gmail in
Chrome, never a connector. Desktop-on is the primary mode; the
cloud component (later slice) only queues/monitors while the
laptop is off and syncs work back on wake, it never replaces the
local operator.
