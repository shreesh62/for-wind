# Model router: free keys in, smart routing out

JARVIS thinks with free-tier models from many providers plus a
local model. You paste a key per provider in the panel's Model providers section,
press Test, and it works. No model picking required; Advanced
allows pinning a model per role, and a pin is respected until that
model dies.

This router only chooses the *thinking* model. Acting on the
laptop is unchanged: GUI-first human operation on the real desktop
and Chrome profile (Gmail is opened in Chrome like a human), nine
broad toggles govern capabilities, and there are no per-service
connectors.

## Providers

| Provider | Privacy default | Notes |
|---|---|---|
| NVIDIA NIM (free trial) | Public only, trains | Trial/prototyping terms; input/output recorded to improve NVIDIA products. Verified live 2026-12-20: Nemotron Lightning is the fast primary (classifier/executor/planner, ~0.5s); Ultra was DEGRADED, Bolt/MiniMax/Kimi timed out, GLM/Qwen correct but slow queue, Super VL text ok but image 503, embeddings DEGRADED (local embeddings primary). Seeds reflect that; lifecycle re-verifies. |
| Google Gemini (free) | Public only, trains | Free tier may train on inputs. |
| Cloudflare Workers AI | Personal OK | No-train class; the personal-data cloud slot. Needs account id (not a secret) in settings plus API token as key. |
| OpenRouter (free) | Public only | Small daily free quota; failed attempts count. |
| SambaNova | Public only | Overflow slot. |
| Local llama.cpp / Ollama | Local | Personal and secret data default here. No key. |

Personal data (screen, files, mail, memory) defaults to local or
Cloudflare. Personal data **never** goes to NVIDIA: that is a
hard block with no toggle (`router.allow_personal_nvidia` is
stripped/ignored if present in an old profile). Gemini gets
personal data only if you explicitly turn on
`router.allow_personal_gemini` after seeing the warning. Secret
data (passwords, OTPs, keys) never leaves the machine.

Adding a provider is a registry entry (base URL, auth style,
privacy class, quota, quirk flags, seed models), not new code.
Custom OpenAI-compatible endpoints default to public-only until
you classify them.

## Paste-key flow and key safety

Keys go from the settings field straight to the credential broker
and into the OS keychain (Windows Credential Manager/DPAPI via
`keyring`). They are never in the profile, registry, logs,
prompts, memory or exports, never returned by any API (status is
saved/green/red only, not even a masked tail), and never visible
to the LLM. The adapter receives auth headers built inside the
broker sink at call time. One account per provider; no
multi-account quota evasion.

Test probe: format hint, models list, 1-token chat on the role
winner, tool-call check, latency sample. A listed model is not
proof of access (some catalogues list models a key cannot call),
so the probe makes a real tiny synthetic call and reports plain
English: working, key rejected, account not verified yet, model
retired, rate limited, unreachable.

## Routing

Decision order, all local arithmetic, under 5 ms, no LLM call to
choose an LLM:

1. Fast path / known routine: no model at all.
2. Privacy gate (above).
3. Capability: role (planner, executor, coder, vision,
   classifier, embeddings), modality, context fit, tools.
4. Quota/health: key saved, circuit breaker, quota headroom
   including planner/coder role reserves.
5. Score: quality prior minus latency EWMA penalty, quota
   scarcity and failure rate. Pins win while alive.

Per-role deadlines (classifier 5 s, executor 30 s, planner 60 s, vision 30 s, coder 180 s; one shared budget across primary+fallback); a miss or failure falls back exactly once, then
reports honestly. `POST /api/panel/router/explain` shows the
decision and every rejection reason.

Quota ledger is SQLite in the profile folder; daily windows reset
in each provider's timezone (Gemini midnight Pacific, Cloudflare
and OpenRouter UTC). Failed attempts count where the provider
counts them. Circuit breaker: repeated 5xx/timeout opens it,
half-open admits one probe, cooldown doubles to 15 min; 429 cools
down to Retry-After; 401 disables until the key changes; 410
blacklists permanently.

## Model lifecycle (models expire; JARVIS already moved)

Daily catalogue diff on idle, per-model probes, real-call error
taxonomy (410 retired, 404 not served, 429 rate limited, 400
unsupported parameter stripped once, 401 key problem), and
Deprecation/Sunset/Link header parsing schedule migration before
a sunset, not after. Candidates pass per-role canary golden tasks
(synthetic/public data only, including Hinglish classifier cases)
and shadow comparison before promotion; the previous model stays
as rollback. A 410 forces immediate migration to the best
canaried successor and notifies you in the panel; no approval is
needed to keep working, and free-to-paid is never automatic.
Embeddings never silent-swap: a new index is built side-by-side
first. Pins are respected until death.

## Buddy budgets

Idle: at most 5% of one core and 300 MB, no LLM resident. Active
cloud task: under 10% of one core sustained. Local model: threads
at most half the physical cores, below-normal priority, EcoQoS on
background/inference threads (Windows `SetThreadInformation`
ProcessPowerThrottling), Job Object CPU-rate/memory caps for
child processes, one model resident, at least 1.5 GB VRAM left
for display/Chrome, idle unload after a few minutes. Background
work (canary, catalogue poll, consolidation) defers on low
battery, thermal throttling, fullscreen app, meeting, or
sustained user CPU load. If JARVIS makes the PC feel slower,
JARVIS loses: route smaller, route cloud, or queue, and say so.

## Dependencies and licences

Slice 6 adds **zero new dependencies**. The provider adapter is
plain HTTPS over stdlib `urllib`; no provider SDKs. Existing
pinned dependencies used: `keyring==25.5.0` (MIT, lazy import via
the credential broker, Windows Credential Manager/DPAPI backend)
and FastAPI/pydantic for the panel API (already pinned in
`requirements.txt`). Local runtimes (llama.cpp, MIT; Ollama, MIT)
are external programs the user installs, spoken to over localhost
HTTP; model weights carry their own licences and must be checked
per model before community distribution.

Licence: the repository root now has `LICENSE` (Apache-2.0) and
`NOTICE.md` (third-party licences, including the GPL warning for
bundled installers). The Apache-2.0 choice is reversible until
merged to `master` or a release is published; see `NOTICE.md`.

## Panel API

- `GET /api/panel/router/providers` - providers, key status (no
  values), quota today, privacy.
- `POST /api/panel/router/providers/{id}/key` - paste key
  (write-only).
- `POST /api/panel/router/providers/{id}/test` - run probe.
- `DELETE /api/panel/router/providers/{id}/key`
- `GET /api/panel/router/models`
- `POST /api/panel/router/explain` - routing decision + rejections.
- `GET /api/panel/router/lifecycle` - chains, health, buddy.

## What needs a human (exact asks)

NVIDIA seeds were live-verified 2026-12-20 (see the provider
table); Gemini/Cloudflare/SambaNova seeds and OpenRouter's
free quota are not yet live-verified, and the test suite uses
a fake transport. Before live use on the PC, the
user must, per provider they want: create/sign in to the provider
account, generate a free API key, and paste it in the panel's Model providers
section, then press Test. Specifically: NVIDIA
(build.nvidia.com, Developer Program, phone verification, key
starts `nvapi-`), Gemini (Google AI
Studio), Cloudflare (dashboard; also copy the account id into
settings), OpenRouter, SambaNova. Local models need llama.cpp or
Ollama installed on the PC with a model sized to the hardware.
No passwords are ever shared with the assistant; keys are pasted
only into JARVIS settings on the user's own machine.
