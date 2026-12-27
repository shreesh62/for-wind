# Self-repair, laptop-off queue, shell, onboarding (slice 7)

## Self-repair (`friday/repair/`)

Diagnose (traceback / pytest failure / log) → patch proposal →
isolated copy of the tree → targeted + golden tests in the copy →
promote only on proof. Existing code is never deleted or replaced
before the replacement passes. Consequential patches (safety,
credentials, auth, payments, deletions, dependency changes, >5
files) additionally need human approval. Every attempt is in a
hash-chained audit trail; a rollback snapshot of the originals is
kept; a per-error budget (default 3/day) and identical-patch loop
detection stop thrash; the kill switch stops a repair at any stage
and promotion rolls back if it fails mid-write. Settings:
`repair.enabled`, `repair.require_approval_consequential`,
`repair.max_attempts_per_error`. Panel: `GET /api/panel/repair`.

Patch authors: manual (`POST /api/panel/repair/propose` with
`files`) and model (`POST /api/panel/repair/model-propose`,
setting `repair.model_lane_enabled`, panel button "Ask model
for repair patch"). The model lane
(`friday/repair/model_lane.py`) sends only redacted,
secret/personal-scanned context (diagnosis, scrubbed error,
current content of at most 5 shown code files; tests and the
repair gate itself are never model targets) to the coder role
through the paste-key router (OpenRouter `:free` only;
no Groq; NVIDIA public-only). It accepts only a strict JSON
`{rationale, diff}` reply, applies the bounded unified diff
in memory with exact context match, and hands the resulting
proposal to the same pipeline: generation alone never writes
the tree, failing tests block promotion, consequential
patches still need exact inbox approval, and bypass claims
("tests passed", "approved", extra JSON fields) are refused.
No model / failed model call is an honest `unavailable`.

## Laptop-off queue (`friday/cloudqueue/` + `cloudflare-queue/`)

Optional, off by default (`cloud.queue_enabled`,
`cloud.queue_url`). Local durable SQLite queue works fully offline:
enqueue anytime, sync when online. The Cloudflare Worker + D1
holds/prepares/researches while the laptop is off; GUI work is
never executed in the cloud — it becomes ready and the desktop
executes it on wake, exactly once (atomic claim), through the same
operator pipeline and broad toggles. Idempotency keys make
duplicate pushes/pulls/completions harmless; same key with a
different payload is a conflict, surfaced, never silently merged.
Tasks expire (max 30 days). Requests are HMAC-signed with a
per-device secret from the credential broker (never in settings,
logs, or the cloud payload); the cloud never holds passwords or
sessions. Panel: `GET/POST /api/panel/queue`, `POST .../queue/sync`.
Deploy steps for the free Cloudflare account are in
`cloudflare-queue/README.md` — nothing deploys without sign-in.

## Shell (`shell/`, Tauri 2)

Orb always-on-top + panel window, autostart, and an updater
designed to verify a minisign signature (`latest.json`)
before install — **not signed yet**: the updater pubkey is
still a placeholder and update checks fail closed until the
owner generates the keypair (see `docs/release-signing.md`). Least-privilege capabilities: no window can touch the
filesystem or shell; the daemon does that work. Frontend bridge
talks only to the localhost panel API. Config is validated in
tests (`friday/shell/validate.py`); the placeholder updater pubkey
fails validation until `tauri signer generate` provides the real
one. Build instructions in `shell/README.md` (Windows + Rust).

## Packaging (`packaging/jarvis-daemon.spec`)

PyInstaller `--onedir` daemon sidecar beside the shell, NSIS
per-user installer, profile/models under `%APPDATA%\Jarvis`,
secrets in Windows Credential Manager. Layout and build order in
`packaging/README.md`.

## Voice model onboarding (`friday/onboarding/`)

One voice path: LiveKit `hey_jarvis` wake (Apache-2.0), Silero VAD
(MIT), whisper.cpp STT (MIT; faster-whisper is only an optional
fallback adapter), Kokoro TTS (Apache-2.0). Voice is off by
default; the Voice listening toggle is the explicit opt-in. Models
download once, only after explicit consent, with disk-space check,
resume, size cap, and checksum verification when a verified hash
is pinned. Hashes not yet verifiable are flagged in the manifest
and onboarding warns before downloading — no invented hashes.
Panel: `GET /api/panel/onboarding/models`.

## Memory import / people / background (status)

- Memory import (ChatGPT/Gemini/Muse/Claude exports): shipped
  in slice 8 as `friday/memory_import/` (the slice-7 contract
  under friday/brain was a duplicate and was deleted;
  see `docs/legacy-quarantine.md`), consent-gated,
  source-attributed (`import:<provider>`), deduped into active
  profile memory, local only, with per-provider parsers and
  review-before-import panel UI.
- Personal knowledge / people graph:
  `friday/memory_import/knowledge.py` local store (who, which app, what was
  told whom, when, how JARVIS saw it), governed by broad Messaging
  toggle + `people.learning_enabled` (default off), forget-person
  supported. Frequent human-like GUI reading of WhatsApp Web /
  Instagram in real Chrome (no connectors, no unofficial
  libraries) + panel people view: **not yet built** (observer
  live preview is wired consent/domain-gated with a candidate
  sink, and `open_changed` is honest-off pending PC identity
  proof; see `docs/spec-compliance.md`).
  Sign-in needed on PC: WhatsApp Web QR scan and Instagram
  login in the owner's real Chrome profile, done by the
  owner personally.
- Background computer use: `friday/human/background.py` lane
  contract + honest feasibility (CDP background tab yes, UIA
  patterns partial, SendInput never background, virtual-desktop
  placement partial via official IVirtualDesktopManager with a
  user-created Task View desktop on the owner's laptop). Orb gains
  `background_busy` state; panel `GET /api/panel/background`.
  Zero cursor/focus theft is enforced by refusing foreground-only
  actions in the background lane.
