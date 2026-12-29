# Profiles: your JARVIS, your rules

JARVIS ships as a generic engine plus a profile folder. Nothing
personal is hard-coded. Install it, run onboarding, and everything
about *your* JARVIS lives in your profile:

- Windows: `%APPDATA%\Jarvis\Profiles\<your-name>\profile.toml`
- The file is plain TOML you can read, back up, export and import.
  Secrets are never in it: logins live in Windows Credential Manager,
  and the AI brain only ever holds an opaque handle, never a password.

## The nine toggles

No micro-toggles, no connector setup. Broad yes/no per capability,
set once in the software, changeable anytime:

Browser, Email, Files, Messaging, Coding, Shopping/Payments,
Voice listening, Proactive/scheduled, System control.

Inside a "yes", JARVIS just works, using your real Chrome and apps
like a human would. There is no Gmail API to configure: it opens
Gmail in your browser and does the job.

## Autonomy presets

- **Cautious** — asks before anything that changes things.
- **Balanced** — free on everyday work, announces important actions.
- **Limitless** — acts freely; payments still need exact approval
  unless you set a capped standing rule.

When JARVIS asks and you approve with "always allow", that becomes a
standing rule in your profile, so it stops asking for that
within the rule's cap and expiry; the payment cap is also a
rolling 24-hour cumulative budget.
Approvals make JARVIS more autonomous over time, not less. Every
standing rule is visible and revocable in Settings.

## Logins

Enter a login once in secure settings. It is stored in the OS
keychain and injected directly into the login field when needed.
The model never sees it, logs never contain it, and switching a
capability toggle off refuses its use.

## Guest profile

Not implemented: there is no ephemeral guest profile in the
current code (the dead `GuestProfile` helper was retired
2026-12-23). A friend trying JARVIS should create their own
named profile; profiles are separate folders and switching
profiles does not touch yours.

## For developers

`friday/profile/` is stdlib-only: `model` (profile + toggles +
presets), `store` (folder layout, atomic save, export/import),
`registry` (modules declare typed settings; UI auto-renders them),
`autonomy` (broad-toggle gateway + standing rules, integrates the
existing ActionGate), `credentials` (broker + keychain backend),
`fastpath` (common commands bypass heavy planning; complex work
falls through to the operator).

## Panel, orb and voice (slice 2)

Run the API and open the panel (local-only dev opt-in shown; in
production set `REMOTE_API_KEY` and the panel sends it as `X-API-Key`):

```bash
JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1 python -m jarvis.api.server
# then open http://127.0.0.1:8801/panel
```

The panel is one page, no build step, no CDN: animated orb
(idle/listening/thinking/acting/waiting/error/offline), command box
(fast path first, operator task otherwise), approvals inbox
(approve once / always allow / deny), the nine broad toggles, preset
selector, profile essentials, and a first-run onboarding wizard that
stores everything into the profile. Approvals granted with "always"
become standing rules, so Jarvis asks less over time.

Voice (`friday/voice/`): wake word (LiveKit `hey_jarvis`) -> Silero
VAD -> whisper.cpp final decode (language forced from profile;
faster-whisper is only an optional fallback adapter, not a pinned
dependency) -> Kokoro TTS (Piper is dropped, GPL), half-duplex
with barge-in. All
lazy-loaded, off unless the Voice listening toggle is on
(voice is off by default and last in the verification
sequence), models download once only after explicit consent
in voice setup (free, on-device). Credential API
returns handles and audit events only; values never leave the broker.

## Human operator (slice 3)

JARVIS uses the laptop like a human: no Gmail API, no Maps API, no
service connectors. It opens real Chrome/apps, perceives the screen
structure (DOM/UI Automation, OCR/vision fallback), acts, re-observes
and demands evidence each step worked. Layout changed? It repairs:
re-observe, fuzzy re-resolve, re-plan. Successful tasks become learned
routines in your profile folder (`routines.json`) and replay fast with
verification; routines invalidate themselves when layouts change.

Governance is the nine broad toggles: say yes to email once, then
JARVIS just uses Gmail in Chrome. Kill switch: `POST /api/panel/kill`.
Operator API: `POST /api/panel/operator/run`, `GET /api/panel/routines`.
On your PC the runtime attaches the real Chrome/desktop surface; until
then operator tasks queue honestly instead of pretending to act.

## Brain, scheduler, memory (slice 4)

Novel goals are decomposed by the planner only after fast path and
learned routines miss; model access is privacy-routed (personal
slot vs public slot) with a free-tier quota ledger. Scheduled and
proactive jobs (once, recurring, daily, file-change watchers) run
through the same operator and toggles, with missed-job catch-up.
Memory is one SQLite file in your profile: events, facts with
source/date, preferences, full-text search including Hindi/Marathi,
nightly consolidation, and a Memory screen where everything is
visible, editable and deletable. See `docs/brain.md`.
