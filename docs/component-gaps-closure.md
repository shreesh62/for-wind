# Component gaps closure (branch component-gaps, off bfa64e3)

> **Branch snapshot, not current status.** Written for the
> `component-gaps` branch off `bfa64e3`; rows may since have moved.
> Current status: `docs/spec-compliance.md`.


Base note: bfa64e3 already merges capcut-video-edit 303bdd3 and
text20-harness-audit, so dashboard rows 20 (CapCut not in HEAD) and
34 (harness not in HEAD) are stale at this base: CapCut is
user-invokable via desktop_routines `_match_capcut` -> operator
`video_edit` -> strict export verifier, simulated-surface tested
only; real CapCut UIA remains unverified until PC T23.

## Closed on VM in this branch (general mechanisms, no test-training)

- Unknown-UI research hook (`friday/human/unknown_ui.py`): on
  grounding failure after retries, one official-docs research round
  (query = app + target only, never screenshot/screen text), 30-day
  cache keyed (app, layout_hash, action, target), per-process
  budget, candidate acted on once only if that exact label is on
  the live screen; suggestion-only otherwise. Identity/submit/
  payment/sensitive targets never research. Wired in panel
  (opt-out `perception.unknown_ui_research=false`).
- OCR/vision fallback wiring: DesktopSurface merges OCR elements
  when UIA yields <3 named controls (2s cache, failure recorded in
  `last_fallback_error`, never fatal); production `make_surface`
  injects OcrFallback (opt-out `perception.ocr_fallback=false`, no
  download). RapidOCR zero-size bounds bug fixed (real rect).
  OCR/vision elements click by observed bounds centre via real
  pointer; composite routes them to the desktop hand. Vision
  grounding consulted in operator `_resolve` for click steps when
  UIA+OCR find nothing (grounder still injected-only; none shipped
  by default, honest refusal).
- UIA descendant cap/diff bounds: generic observe cap 300 -> 800,
  scan window max(3x cap, 1500) with named/enabled prioritisation,
  `Observation.truncated/total_seen/process` reported instead of
  silent truncation. `diff()` is bounds-aware (moved/resized/
  enabled_changed, unique-label matching, 2px jitter tolerance);
  key/click verification uses it. `Observation.is_fresh/age_s`.
- Setup ready=false diagnosis: `/api/panel/setup` now returns
  per-item `code` + `diagnosis{blocking,codes,active_profile,
  booted_profile,profiles,keyed_providers,green_providers}`
  distinguishing `default_profile_booted` (named profile exists:
  switch profile, key may already be green there) from
  `default_profile_fresh`, `onboarding_incomplete`,
  `key_saved_not_green`, `green_but_route_unusable`,
  `keychain_unavailable`, `no_key_saved`,
  `chrome_profile_not_discovered`.
- Legacy fallback telemetry: DesktopAgent/WebAgent firings recorded
  in `friday.executor.LEGACY_FALLBACK_EVENTS` + warning log (no
  goal text), so silent latency/evidence cliffs are diagnosable.

Tests: `tests/friday/test_component_gaps.py` (17). Targeted suites
green at commit time (human/perception/panel/motor/wiring/desktop
actions); see commit message. No PC claim upgraded.

## Every component not PASS (dashboard verdict -> delta)

| # | Component | Was | Delta / exact remaining gap |
|---|---|---|---|
| 1 | Profile/onboarding | PASS-VM, PC ready=false undiagnosed | Diagnosis codes added VM; PC: read codes, owner re-pastes key in Settings if key_saved_not_green, switch profile if default_profile_booted |
| 2 | Panel/orb | PASS-VM | Unchanged: Tauri thin iframe, panel.py split/coverage, packaged-shell PC run |
| 3 | Cursor/overlay | PASS-PC(part) | Unchanged: multi-monitor/DPI/foreground feel PC-verify |
| 4 | Conversation | PASS-VM | Unchanged: live answer quality 39/53 keyword, no human-graded set |
| 5 | Spoken-form | PARTIAL | Unchanged, voice last: ear test + Hinglish romanizer grading PC |
| 6 | Router/keys | PASS-VM live seeds | Diagnosis distinguishes key states; PC key-green is owner re-paste + Test; Gemini/Cloudflare/SambaNova seeds not live-verified; OpenRouter deny-404 upstream |
| 7 | Memory | PARTIAL | Unchanged: real embedder injection (make_memory_embedder exists, local-only), observer live preview wired VM (open_changed honest-off), live reading PC sign-in |
| 8 | Scheduler/daemon | PASS-VM | Unchanged: autostart PC, proactive timing unevaluated |
| 9 | Cloud queue | PARTIAL/BLOCKED-OWNER | Unchanged: Worker deploy needs owner Cloudflare account, laptop-off proof |
| 10 | Agents/planner | PARTIAL | Unknown-UI hook + vision fallback wired; replan exists in operator, agent resume identity-bound + parallel research in gather (observer41); full T01-T20 unrun PC |
| 11 | Screen perception | PARTIAL/BLOCKED-PC | OCR/vision wiring + bounds diff + truncation done VM; real screen/OCR/UIA + MSS/pytesseract absent VM, PC-verify |
| 12 | Research | PARTIAL | Unknown-UI escalation now integrated; live quality/citation grading, DDG fragility remain |
| 13 | Windows UIA/COM | BLOCKED-PC part-proven | Cap/prioritisation done; real UIA/SendInput/Task View/toast/keychain/WebView2 PC-verify, real_backends coverage |
| 14 | Terminal | PASS-VM | Unchanged: real PowerShell semantics PC |
| 15 | Files/RustyFiles | PASS-PC(part) | Unchanged: T01 strict rerun + organise breadth PC |
| 16 | Chrome/CDP | PASS-PC(part) | Unchanged: CDP Allow by owner on PC, live pages, DNS-rebinding resolve-and-pin, coverage |
| 17 | Sign-in/DM | PARTIAL/BLOCKED-PC | Unchanged: real sign-in/human lane PC, T21 gated after full20, generic SSO client identity |
| 18 | Media | PASS-PC(part) | Unchanged: T04/T05 Brave/YouTube PC, latency separation |
| 19 | Motor/Paint | PASS-VM/BLOCKED-PC | Unchanged: T22 PC strict |
| 20 | CapCut | PARTIAL branch (stale) | Already merged+user-invokable+strict verifier at bfa64e3, simulated only; PC discovery dump + T23, real UIA unverified |
| 21 | Voice | FAIL PC live / PASS-VM synthetic | Unchanged, off/last: models, AEC/echo, ear + simple-question gate |
| 22 | Downloads/installer | PARTIAL/BLOCKED-OWNER | Setup diagnosis added; NSIS build/signing, Tauri updater pubkey/endpoint/Cargo.lock/icon owner decisions, fresh-install PC proof |
| 23 | Self-repair | PARTIAL | Unchanged: model patch author, wider golden set, PC promote/rollback |
| 24 | Security/audit | PASS-VM | Unchanged: rotate REMOTE_API_KEY + Porcupine key from history (owner), DNS-rebinding, evidence: trust residual, PC kill proof |
| 25 | Abilities | PARTIAL | Unchanged: conversation execute intent + install-on-consent not wired (deliberately not half-wired here), per-ability PC golden tests |
| 26 | Docs/licence/GitHub | PARTIAL/BLOCKED-OWNER | Unchanged: Apache-2.0 confirmation, GPL bundle decision, push branches, 266-deletion route |
| 27 | Performance | PASS-VM local | Legacy fallback telemetry added; PC idle footprint/lag, fixed waits remain |
| 28 | Accessibility/mobile | PARTIAL | Unchanged: screen-reader + mobile viewport proof, mobile surface decision |
| 29 | Escalation | PASS-VM/BLOCKED-PC | Unchanged: live signed-in Chrome proof PC |
| 30 | Hardening/lanes | PARTIAL/BLOCKED-PC | Unchanged: background desktop focus-theft measurement PC |
| 31 | Verification | PASS-VM | Bounds-aware diff strengthens edit verification; PC screenshot-evidence chain in harness |
| 32 | Kernel/world/etc | NOT-WIRED | Unchanged: explicit keep/wire/delete per module, do not cite as capability |
| 33 | Legacy lanes | PARTIAL | Telemetry added; retire/gate decision + coverage remain |
| 34 | Text20 harness | PARTIAL branch (stale) | Already merged at bfa64e3; full T01-T20 PC run + latency separation remain |

## PC-only / human-only remainder

Owner: re-paste model key in Settings + Test if
key_saved_not_green; Chrome CDP Allow at
chrome://inspect/#remote-debugging; licence/GPL bundle decision;
rotate REMOTE_API_KEY + Porcupine key; Tauri signing/updater keys
+ icon + Cargo.lock; Cloudflare Worker deploy; Task View desktop
creation once. PC runs: setup diagnosis read, T01 strict, full
T01-T20, T22 Paint, CapCut discovery -> T23, T21 last, voice last.
No sends/payments/deletes/CAPTCHA bypass anywhere in this branch.
