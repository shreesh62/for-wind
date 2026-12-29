# Overnight final35 spec-audit refresh (2026-12-25)

VM-only, fakes/TestClient/tmp only. No PC contact, GitHub push,
sends, payments, deletes, CAPTCHA bypass, real keys, or voice
start. Base `fc6346f7`. This refresh re-audits every subsystem
against the full intended spec; `docs/spec-compliance.md` stays
the canonical matrix and was updated where this pass changed
evidence. Classification per subsystem: **works VM** /
**honest-off** (refuses or reports unavailable instead of
claiming success) / **PC-only** (code + VM tests, real surface
only on the Windows laptop) / **gap** (named, not hidden).

## Fixed in this pass (general mechanisms, holdouts first)

Capability readiness was partly label-based, not wiring-based:

- `wiring_status()` hard-coded `escalation_lane: "sanctioned
  CLI handoff"`, and the capability registry treated that label
  as ready — escalation claimed ready with no vendor CLI
  installed and with `escalation.enabled` off. Now
  `escalation_ready` is derived (setting on + adapter
  `available()` true for a real service; adapter errors are
  not-ready) and decides over the descriptive label.
- `repair` wiring reported the object alone; with
  `repair.enabled` off, self-repair still claimed ready. Now
  object + setting.
- Schedule claimed ready from the `proactive_scheduled`
  toggle alone, and panel wiring never supplied
  `schedule_ready`/`memory_ready` at all. Panel now reports
  both from the actual objects; the registry requires toggle
  + reported wiring when wiring is supplied (toggle-only
  fallback kept for wiring-less callers), and a toggle-off
  profile is not schedule-ready even if a scheduler exists.
- Voice capability claimed ready from installed models alone;
  it now also requires the explicit `voice_listening` opt-in,
  matching browser/desktop toggle treatment. Voice stays off
  in every preset and voice-last.
- The speed benchmark seeded memory with the owner's name;
  synthetic benchmark data is now neutral ("the user"), per
  nothing-personal-hard-coded. Remaining owner-name mentions
  in `friday/` are historical comments, not behaviour.

Holdouts: `tests/friday/test_overnight_final35_spec_audit_holdouts.py`
(6, all failed pre-fix). Neighbours green at commit time:
anti-nerf wiring, cognition32, safety29, repaircore35/38.

## Subsystem matrix

| Subsystem | Intended | Actual | Class |
|---|---|---|---|
| Panel/orb/avatar | Panel + always-visible orb state, approvals in panel, no extra apps | Daemon panel iframed by Tauri shell; orb driven by `GET /api/panel/orb`; 51 `/api/...` literals in panel.html, all resolve to the 123 app routes (2 regex artifacts are template/concat prefixes); kill/pause/orb honesty fixed 2026-12-24 | works VM; Tauri window/orb PC-only |
| Toggles/profile | 9 broad toggles, presets, levels in UI, profile-based, nothing hard-coded | 9 toggles, payments ASK + voice OFF in every preset; all 56 registered settings have a production consumer (panel routes count; `router.allow_personal_gemini` is consumed dynamically as `router.allow_personal_{provider}`); profile import strips authority/consent | works VM |
| Memory | Personal/people/knowledge domains, consent, relevant recall, forget, import | Consent/recall/forget/import candidate-gated on VM; embedder/reranker attach only when a local model is detected, hashing labelled fallback otherwise; observer live preview read wired VM (consent/domain-gated, candidate sink; open_changed honest-off pending PC identity proof, observer41); live IG/WA/Gmail reading needs PC sign-in + toggles | works VM core; gap: open_changed + live reading PC-only |
| Scheduler/proactive | Scheduled/proactive jobs, panel notifications | Scheduler wired in PanelState, denied jobs not lost, nested-failure evidence not success; readiness now object+toggle derived | works VM; autostart/timing PC-only |
| Browser real Chrome | Real Chrome/profile, human GUI, no per-service connectors, never Chromium | CDP attach in real profile context, own tab, Chromium binaries refused, dedicated profile only as labelled fallback; SSRF guard refuses non-global addresses; every server-side fetch lane resolve+validate+pins (observer41) | PC-only live pages; residual: Chrome-internal navigation DNS cannot be pinned from here |
| Desktop see-act-verify | See screen, act, verify end state, recover, background lanes, no focus theft | UIA/OCR/vision fallback, bounds-aware diff, unknown-UI research hook, FocusGuard; foreground rung reports disturbance honestly | PC-only real surface; gap: Task View creation has no stable API, owner creates once |
| Media | Play/pause/volume/now-playing with read-back | Routines + GSMTC/WASAPI surfaces, `apps.media_player` preference consumed | PC-only real GSMTC/WASAPI |
| Files/RustyFiles | Folder tasks in preferred file manager, allowed roots | `apps.file_manager` preference (RustyFiles is an example in comments/parser vocabulary, never a hard-coded default; Explorer is one catalogue app, refused as default when another manager is preferred); allowed/workspace roots + output dir consumed by executor | PC-only real manager surface |
| Terminal | Allowlisted, classified commands | Safe-read runs, destructive refused to recycle/journal lane, PowerShell chaining escapes refused, `terminal.root` consumed | works VM; real PowerShell PC-only |
| Security/vault/approvals | OS-keychain logins, brain never sees values, exact approvals, payments capped, auth fail-closed, no CAPTCHA/2FA/passkey bypass | Broker write-only handles, keyring-missing 503, standing rules visible/deletable, hard floor send/post/delete/payment/account, human lane pauses for verification walls | works VM; keychain PC-only; gap: rotate exposed keys (owner); DNS pinning done server-side (observer41), Chrome-navigation residual documented |
| Models free | Free providers only, NVIDIA primary, OpenRouter `:free` only, no Groq, privacy/quota routing | Groq refused by identity however hosted; OpenRouter paid identity refused; personal data never to NVIDIA; secret local only; OpenRouter `data_collection=deny` 404 quarantines + falls back, never retries without filter | works VM (fakes); live seeds previously verified, not re-run (no quota) |
| Speed/lightweight | Fast path bypasses planning, no lag, lightweight | Fastpath/speak-vs-act deterministic lanes, routing budget tests, benchmark runner honest `ok:false` interface-only where it cannot measure | works VM local; PC idle footprint/lag PC-only |
| Offline/laptop-off | Deterministic lanes offline; queued prepare/research while laptop off | Offline drill reports fastpath+memory works, novel reasoning honestly false without key/local model; cloud queue local half + Worker code in `cloudflare-queue/` | honest-off offline; gap: Worker deploy needs owner Cloudflare account, laptop-off proof pending |
| Self-repair | Patch behind tests, promote on proof, rollback, audit, approval for consequential | Isolated copy, exact once-only inbox approval, rollback endpoint, Windows path-escape refused; readiness now setting-aware | works VM; gap: model patch author quality, PC promote/rollback |
| Frontend | Modern panel/orb, settings for everything, onboarding wizard | Settings generated from registry (all consumed, above), wizard completes only at end, auth box no devtools dead end | works VM; gap: screen-reader + mobile viewport proof, mobile surface decision |
| Installer/updater | Per-user installer, profile kept, signed updates | NSIS per-user + Tauri shell present, versions consistent 0.1.0 (friday, Cargo, tauri.conf, package.json), icons present; bundle `active:false`, `createUpdaterArtifacts:false`, updater pubkey still `REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY`, no `Cargo.lock` | gap (owner/PC): signing keys, updater pubkey/endpoint, Cargo.lock from first Windows build, fresh-install proof. Updater cannot silently update with placeholder key — honest-off by construction |
| Docs/licence | Open-source, licence file present/consistent, NOTICE accurate | Apache-2.0 `LICENSE` present; README/NOTICE/shell package.json all say Apache-2.0, reversible until master merge/release; every direct dependency in requirements*.txt appears in NOTICE.md (27+10+7+4 checked); GPL bundled-installer warning explicit | works VM; gap: owner confirms Apache-2.0 + GPL bundle decision before release |
| Voice | Wake/STT/TTS, orb indicator, off/last | Pipeline VM-tested, off in every preset, capability now toggle+models; T21 gated, not sent | honest-off; PC-only mic/speaker/models, Hinglish TTS weak spot |
| Sign-in | Human-like sign-in, credential broker, human lane | Fixture-site verified; passkey outranks chooser/one-click/form; phishing refusal | works VM fixtures; real Google/Instagram PC-only |
| Escalation | Big AI only when own models cannot, sanctioned CLI, never secret | CLI adapter honest-down when missing; readiness fixed this pass | works VM logic; signed-in CLI PC-only |
| Agents/planner | Multi-agent any-task | Sequential planner/executor/verifier/curator; operator replan exists; daemon resume identity-bound + parallel source research in gather (observer41) | gap: full T01-T20 PC run pending, T21 gated |

## Stub / dead-toggle sweep

- No stub claims success found beyond the readiness labels
  fixed above: benchmark runner `ok:false`, observer plan-only
  reports `plan_only`, abilities interface-only refuse,
  worldstate 410, unwired speaker 409, keyring-missing 503.
- No dead toggle/setting: 9/9 toggles gate through autonomy;
  56/56 registered settings have consumers (method above);
  reverse guard already exists in
  `tests/friday/test_audit_dead_holdouts.py`.
- Module count re-derived: 305 production modules
  (302 `friday/` + 3 `jarvis/`), matching spec-compliance.

## Overlaps flagged for integration

- Sibling suite6 (full-suite) and hygiene34 run separately;
  this branch touches `friday/api/routes/panel.py`
  (`wiring_status` only), `friday/self_awareness.py`
  (ready_map only), `friday/benchmarks/speed.py` (one string),
  docs, and one new test file. Hygiene work on owner-name
  comments would touch different files.
- `test_anti_nerf_wiring.py` still asserts the descriptive
  `escalation_lane` label, which is unchanged; readiness is
  the new `escalation_ready` field.

Not perfect, not claimed ready: every PC-only and gap row
above remains exactly that until proven on the real surface
or decided by the owner.
