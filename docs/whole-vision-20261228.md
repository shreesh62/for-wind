# Whole-vision completeness matrix (2026-12-28)

Base `783dbfa2`. Branch-only audit; PC untouched, voice off,
T21 gated/unsent, master untouched, no real API calls in this
audit (real-key lane is separate). Status key: **VM** = wired
and proven on VM/fakes; **PC** = code wired, proof owed on
real Windows/PC; **owner** = decision/credential only the
owner can supply; **gap** = honest missing piece, not faked.

| Aspect | Status | Notes |
|---|---|---|
| Anywhere/human, any app/site/screen | VM, PC proof owed | general see-plan-act-verify-replan, no specific features |
| Background/foreground, yield | VM contract, PC proof owed | focus-theft/realtime timing unproven real |
| Self-awareness inventory | VM, fixed here | capability questions answer, delegations act, screen question acts |
| Superfast / first action | gap: no timed first-action harness | hot paths cut; talking-speed PC + provider TTFT unproven |
| Executor agent-desktop + pywinauto | VM/Windows-run proven earlier, PC owed | pinned substrate, stale/ambiguous re-observe |
| Planner Step IR, live replan | VM | unexpected-screen fence, exact identity gates |
| Realtime general loop | VM, PC frame-rate owed | hazard avoidance, yield, key release |
| Unknown-UI research | VM wired, live quality unproven | destructive/sponsored fence |
| Exact end-state verify | VM, fixed here | negated/inconclusive/deferred evidence never ok |
| Desktop restore | VM, PC owed | identity/monitor guards |
| Deep memory remember/recall/forget/consolidate/import | VM | consent domains, tombstones, secret gate |
| Memory export/import | fixed here, API only | panel/UI button not wired; graph/core-blocks not exported |
| Scheduler/proactive | VM, sleep/wake PC owed | DST, missed-run policy, lease, toggle gate |
| Offline/partly-offline | partly VM, local model PC owed | drill honest, never fakes |
| Laptop-off cloud queue | VM/mock, deploy owner | ack/tombstone/idempotency; D1 acked_at auto-migration fixed here, real D1 unproven |
| Profiles, broad toggles | VM | voice OFF + payments ASK floors in every preset |
| Languages EN/Hinglish/Hindi/Marathi | detection VM, generation model-dependent | |
| Written vs spoken | VM text, fixed here | durations/ratios/file names; voice still off |
| Panel/orb/avatar | VM wired, Tauri rendering PC owed | orb is the avatar surface; corrupt state never idle |
| Safety/kill/pause/approvals | VM, real-process stop PC owed | approvals uncapped pending |
| Vault/privacy/redaction | VM, Credential Manager PC owed | pattern redaction cannot prove arbitrary secret shapes |
| Real Chrome Profile 1, never Chromium | VM, fixed strict-primary here; session PC owed | |
| RustyFiles not Explorer | VM, fixed silent-substitution here; launch PC owed | |
| Presence/toast/meeting/fullscreen | VM, fixed OS-quiet deferral + toast spoofing here; Windows signals PC owed | muted camera-off meeting undetectable, never claimed absent |
| Thermal | VM fixtures: Windows WMI/perf-counter + Linux thermal-zone source wired into presence, PC sensor owed | no sensor/permission/implausible reads labelled unavailable, never fabricated; toast-while-paused defers non-urgent, urgent kill confirmation shows |
| Sign-in/CAPTCHA/2FA human lane | VM, real sites PC owed | no bypass path |
| Models: NVIDIA/OpenRouter :free, no Groq, privacy/quota/circuit | VM code, fixed per-model TPM here; real keys separate lane | personal hard-block NVIDIA |
| Voice last/off | VM gating, PC proof owed last | presets OFF, opt-in + models + kill gates |
| Packaging/installer/autostart | VM dry-run, Windows build/install PC owed | single NSIS installer |
| Updater/signing | owner, fail-closed | placeholder pubkey, artifacts off, unsigned; never faked |
| Licences | owner decision | code Apache-2.0; GPL sidecar components block bundled distribution |
| Cargo.lock / tzdata lock | owner/Windows, warning fixed here | never hand-write locks |
| Self-repair test-gated | VM, fixed identity divergence here; real-model quality owed | propose-only, approval + rollback |
| Big-AI escalation | VM, fixed confidential-consent alias here; real CLI owed | secret never escalates |
| Speed/lightweight | VM budgets, PC owed | missing/corrupt stage never fake-pass |

## Fixes in this audit (all reproduced first, general)

A: self-awareness routing (status/capability/screen questions);
negated/inconclusive/deferred evidence verdict fence.
B: D1 `acked_at` auto-migration; memory export/import
(consent/secret/tombstone/TTL-safe); spoken durations/ratios.
C: OS quiet-state background deferral; RustyFiles silent
Explorer substitution refused; Chrome strict primary;
toast bidi/app-id spoofing.
D: per-model TPM quota; repair-lane canonical identity;
escalation confidential consent; tzdata lock release warning.

Holdouts: `tests/friday/test_whole_vision_{a,b,c,d}_holdouts.py`
(82 tests). Full suite and Windows run at merged head are owed
by the parent lane; this audit does not claim perfect/PC-ready.
