# JARVIS spec compliance matrix

Every feature discussed with the owner, where it lives, and the
evidence it works. Status is honest: **works** (tested here),
**works on PC** (code + tests here, real surface only on the
Windows laptop), **partial** (named gap), **blocked** (needs owner
decision/sign-in/hardware). One singular JARVIS: the `friday`
package name is a migration alias only; product, API titles, panel
and docs say JARVIS, `import jarvis` / `python -m jarvis.api.server`
/ `start_jarvis.py` are the public entrypoints, JARVIS_* env vars
mirror legacy FRIDAY_* names.

| Discussed feature | Where | Evidence | Status |
|---|---|---|---|
| Any laptop task from high-level command, multi-agent, own brain | friday/human executor, friday/brain planner/agents, operator | human/brain/slice8 tests; QA retest | partial: sequential planner/executor/verifier/curator on PC; daemon agent resume identity-bound and parallel source research in gather wired VM (observer41), PC proof pending |
| Real Chrome profile/desktop, human GUI, no connectors (Gmail in Chrome) | friday/human, friday/windows/chrome, fastpath routines | operator tests; CDP attach opens JARVIS's own tab in the real profile context (never reuses the user's tab, never a fresh context labelled real); no Gmail/Maps API in path | works on PC; live Gmail/Maps/IG/WA pages PC-verify |
| Speak vs act: who are you / what can you do / hello / time / memory answered directly | friday/self_awareness.py, POST /api/panel/command path=answer, panel answer box | test_qa_fixes speak-vs-act + headless retest | works |
| Self-awareness capability/limit registry | friday/self_awareness CAPABILITIES/LIMITS, GET /api/panel/capabilities | test_qa_fixes; honest surface/model state | works |
| Profile-based, nothing hard-coded, friend installs own profile | friday/profile store/model, active-profile pointer, onboarding wizard | rename-restart regression test | works |
| Broad toggles only, everything toggleable in UI, presets with levels shown | 9 toggles, panel switches + per-toggle level selector (Off/Ask/Notify/Free, POST /api/panel/toggles/{toggle} {level} = same set_level as conversation), presets | panel tests + UI retest + finalcheck toggle-level holdouts (strict typing, voice opt-in/revoke, save rollback) | works |
| Approvals in panel/orb, no extra apps; standing rules visible/deletable, payments capped | panel approvals + standing rules section, autonomy gate | uncapped/fnmatch regression tests | works |
| Credential broker: logins in OS keychain, brain never sees values | friday/profile/credentials, router vault | keyring-missing 503 test; values never returned | works on PC (keychain) |
| Sign-in like a human: Gmail/Instagram/generic, Google one-click, chooser, session expiry, logout, wrong-password lockout, phishing refusal, 2FA/CAPTCHA/passkey human lane + WhatsApp flag | friday/signin (planner/executor + fixture sites), panel Credentials & sign-in section, /api/panel/signin, conversation sign_in/sign_out intents | tests/friday/signin + tests/friday/test_nonvoice_operator2.py: passkey outranks chooser/one-click/form; chooser/one-click only in a JARVIS-initiated flow with matching OAuth redirect/client; fixture sites are test-only local pages, the product attaches to real Chrome only | works on VM fixtures; real Chrome/Google/Instagram sign-in, passkey/2FA human lane on PC |
| Paste provider keys in settings UI, test/delete, routing automatic | panel Model providers section, /router/providers/* | UI retest; router tests | works |
| Free APIs many providers, NVIDIA primary, model lifecycle/expiry updates | friday/router providers/lifecycle; lightning primary per live test 2026-12-20, ultra/bolt/minimax/kimi demoted, vision image 503 + embeddings degraded noted | real-nvidia-test report; router tests | works (live-verified seeds) |
| Groq removed | no seed/UI/server registration; legacy groq config ignored | test_groq_removed | works |
| Smart model-per-task routing, privacy (secret local only), quota/breaker, deadlines | friday/router routing/quota | deadline/probe/unknown-routine regressions | works |
| Lightweight, fast, no lag; fast path bypasses planning | fastpath, human lanes, buddy budgets | routing <5ms test; panel load | works |
| Best memory: personal/friends/knowledge/IG/WA/Gmail domains, consent, relevant recall, never stale | friday/memory_brain, brain/memory, memory_import, people | domain-filter regression; memory tests | partial: consent/recall/forget verified on VM; real local embedder attached on local-model detection/refresh/daemon maintenance when a local embedding model is detected (hashing labelled fallback otherwise, stale models detached), llama.cpp reranker attached the same way and re-orders top-50 recall after RRF (Ollama has no rerank endpoint; RRF stands without it), observer live preview read wired (consent/domain-gated, candidate sink; open_changed honest-off pending PC identity proof, observer41), legacy FridayMemory removed from production wiring (profile-scoped singular memory, stream B); live IG/WA/Gmail reading needs PC sign-in + toggles |
| Memory import ChatGPT/Gemini/Claude/Muse + WhatsApp/Instagram exports | friday/memory_import, POST /api/panel/memory-import/import (consent-gated) + candidates + GET /people/told-whom | slice8 import tests + production-gate integration tests | works (export-first; candidate approval before long-term memory) |
| Background work, own Task View desktop, zero focus/cursor theft | friday/human background/lanes, FocusGuard, friday/windows/operator | unverified-without-snapshot regression; foreground rung reports foreground_disturbed honestly; UIA Window pattern requires announced foreground lane | partial: VirtualDesktopManager IID corrected + interface requested explicitly, placement PC-verify pending; creating desktops has no stable documented API, owner creates once |
| Scheduled/proactive work, notifications in panel | friday/brain/scheduler | denied-job-not-lost regression | works |
| Laptop-off functions | friday/cloudqueue local half + Worker design | cloudqueue tests | partial: Worker deploy needs owner account |
| Self-repair behind tests, promote on proof, rollback, audit | friday/repair, POST /api/panel/repair/propose + exact once-only inbox approval + rollback endpoint | Windows path-escape regression + production-gate integration tests | works (consequential patches promote only after exact approval; no standing rule) |
| Escalation to big AI only when own models cannot; memory bridge; sign-in flagged | friday/escalation | secret-sensitivity + video regressions; final35: capability readiness derived from escalation.enabled + a vendor CLI actually present, never the lane label | works VM logic; signed-in vendor CLI on PC |
| Voice wake/STT/TTS, orb avatar working indicator | friday/voice, panel orb, Tauri shell; voice toggle starts/stops loop | voice pipeline tests; orb states | partial, **off by default in every preset and voice-last**: not enabled until the text task sequence (T01-T20, then gated T21 self-message) passes and the owner explicitly opts in; real mic/speaker + model download on PC; roman Hinglish TTS intelligibility is the known weak spot |
| Windows-native exhaustive surfaces (UIA/Win32/COM/PowerShell/Task Scheduler/Credential Manager/toast/WebView2/CDP) | friday/windows, friday/terminal, friday/daemon/autostart | windows/terminal/daemon tests + operator2 regressions: shell_launch allowlist (UNC/ADS/protocol/exe refused without exact approval), UIA password values never read, PowerShell chaining escapes refused, autostart quoting/validation | partial: code + VM tests done; real UIA/SendInput/Task View/autostart/keychain/PowerShell execution PC-verify pending |
| Kill switch stops everything | panel kill gate on action command/tasks/operator + operator checks (409 while killed); pure speak-vs-act answers (identity/time/memory) still respond so the owner can ask status/reset, no action path runs; legacy /api/command + /api/ws and panel command/conversation run in threadpool so kill stays reachable during long work | kill regression + test_nonvoice_wiring_guard threadpool test + finalcheck probe (action 409, answer path only) | works |
| Panel/orb/avatar working indicator | friday/ui/panel.html (daemon panel, iframed by Tauri shell), shell/src/orb.html driven by GET /api/panel/orb (state, always_visible, shell autostart/update_check sync), overlay cursor/progress | finalcheck probe: orb idle + voice disabled + shell flags off by default; panel URL-to-route audit (final35: 51 /api literals, all resolve to 123 app routes) | works in VM; Tauri window/orb on PC |
| Media (play/pause/volume/now playing) | friday/human/desktop_routines media/volume plans, GSMTC transport + WASAPI read-back surfaces, apps.media_player preference | routine/parser tests; VM probe wiring only | works on PC; real GSMTC/WASAPI PC-verify |
| Files (folder tasks in preferred file manager, allowed roots) | apps.file_manager preference (e.g. RustyFiles, never hard-coded Explorer), files.allowed_roots/workspace_roots/output_dir, executor file lanes | settings-consumption audit (every registry setting has a production consumer) + routine tests | works on PC; real file-manager surface PC-verify |
| Terminal (allowlisted, classified) | friday/terminal runner + POST /api/panel/terminal; safe-read runs, destructive refused (recycle/journal lane), PowerShell chaining escapes refused | finalcheck probe: echo ok, rm -rf refused with reason; terminal tests | works; real PowerShell execution PC-verify |
| Offline deterministic lanes (no model/network) | fastpath routines, speak-vs-act answers, local memory recall, POST /api/panel/hardening/offline-drill | finalcheck probe: drill reports fastpath+memory works, local-model reasoning honestly false when absent | works (novel reasoning needs a key/local model, stated) |
| Auth fail-closed, panel key entry (no devtools dead end) | dependencies + panel auth box, sessionStorage only | UI retest with REMOTE_API_KEY | works |
| Onboarding wizard completes only at end, provider key step | panel wizard + /onboarding/complete | onboarding regression + UI retest | works |
| Installer per-user, profile kept; community open-source later | packaging/installer.nsi, NOTICE | packaging tests | partial: NSIS build/signing on PC/owner; Apache-2.0 LICENSE chosen (reversible until master merge/release), GPL bundled-installer decision still open |
| Verified repos only, pinned | NOTICE.md regenerated from requirements files; abilities registry version/licence verification | docs review + registry tests: present-but-unverified binaries/modules are not 'ready', GPL FFmpeg not ready | partial: Apache-2.0 LICENSE + NOTICE.md in place (reversible until master merge/release), Python lockfiles with hashes committed, all 10 onboarding model downloads pinned/hash-verified; Cargo.lock and updater pubkey still missing, GPL bundled-installer decision open |
| No CAPTCHA/2FA/passkey bypass, human-in-loop | operator human lane, friday/capabilities/verification_wall (pause/poll only, no solver), sign-in human lane | lanes/escalation/signin tests | works by design |
| Desktop files untouched until owner approves | process boundary | all work in VM clone | honoured |

OpenRouter free endpoints currently refuse `data_collection=deny`
(404 data-policy, verified 2026-12-20): JARVIS keeps the deny filter,
quarantines that model and falls back to NVIDIA direct, surfacing the
reason; it never retries without the privacy filter. Operator-open
SSRF guard refuses every non-global address (loopback, private
LAN, CGNAT, link-local metadata) in decimal/hex/octal/short
inet_aton spellings at browser, desktop, composite and executor
layers; every server-side fetch lane resolve+validate+pins
(observer41), while Chrome-internal navigation DNS cannot be
pinned from here and keeps the literal + resolved-private
pre-check (documented residual). Composite
routing refuses file:/javascript:/data:/chrome:/arbitrary
protocol and executable targets. CSP is set on every API
response.

PC proof status: last run on the real PC (2026-12-24) was
strict smoke 4/4 once, then full T01-T20 3 PASS / 17 FAIL;
overnight VM work since then is not PC-proven, T21 is gated
and not sent, and voice is off and last. "Works" above means
VM-tested unless a row says PC-verify pending.

Full subsystem refresh 2026-12-25: docs/overnight-final35-spec-audit-20261225.md.
Known remaining gaps are the **partial/blocked** rows above; no
Critical/High QA bug from qa-api/qa-ui/qa-logic remains open
(see research qa-fixes report for the bug-by-bug evidence).

Stream B wiring (2026-12-20): one launcher behaviour for
main.py / start_jarvis.py / python -m jarvis.api.server /
python -m friday.api.server (validated host/port, kernel on
unless explicit rollback, cwd-independent .env/profile paths,
instance lock before PanelState side effects, second instance
degraded without surface/voice/scheduler). Legacy API routes
execute through conversation/profile memory in production.
Module matrix + quarantine enforcement: docs/legacy-quarantine.md
(317 modules, 303 reachable, 14 explicit CLI/packaging-only,
zero quarantined — counts re-derived from the tree
2026-12-26 by suite20261226 shard2 after the verdict/live_info/
forms/window_state/live_lookup/send_lane/protected_roots lanes landed past the 307
memtiers-retirement count; the guard test
`tests/friday/test_nonvoice_wiring_guard.py` is the live source;
legacy top-level tree deleted).
