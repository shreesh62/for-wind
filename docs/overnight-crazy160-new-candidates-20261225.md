# crazy160 — new candidates vs agent-desktop/Cua/DeskDive/executor_core

Date 2026-12-25, VM-only, fakes only, public read-only web fetch.
Nothing downloaded/installed/copied/run. Licence facts are GitHub
repo metadata + LICENSE-file presence read 2026-12-25 at the
commits below; re-verify LICENSE body at a pinned commit before
any future vendoring. Voice OFF/last, T21 gated. Parent note:
Shreesh's GitHub (12 starred/11 repos) has no executor match.

## Candidates (existence verified 2026-12-25)

| Candidate | Commit read / created | Licence | Lang/size/activity | Windows UIA/cursor/vision | Gates/verify/evidence | Verdict |
|---|---|---|---|---|---|---|
| web-casa/divemakeup | 73d99ebc, created 2026-12-17, 108 commits, 34 releases, v0.9.0 | Apache-2.0 (LICENSE) | Go ~30 MB RAM claim, 7 sibling binaries, very active | Win10/11 DXGI capture, UIA grounding, SendInput, mouse-following cursor, BYOK/local models | 4-mode safety (Full Auto/AI Auto/Ask First/Read-Only), isolated approval process, takeover, LIFO undo, replay journal | Strongest safety architecture in this round, but 8 days old, whole voice agent duplicating planner/panel/voice, Full-Auto mode is an anti-pattern here, Windows unsigned. Mechanisms only |
| mediar-ai/terminator | 73a381c0, created 2025-04-11, 2,941 commits, 279 releases | MIT (LICENSE) | Rust core + TS/Python/MCP, mature | Windows ONLY, real UIA tree (name/role/ControlType/AutomationId selectors), background no cursor/keyboard takeover, screenshots | No consequential gate, no evidence verdict; caller/model owns approval+verify; uses signed-in browser session/cookies | Best substrate rival in this round (mature, Windows-native) alongside agent-desktop; still a driver, not an executor. Future PC-gated substrate trial behind executor_core only, never caller-facing; background-no-cursor conflicts with visible human-like cursor requirement unless headed lane proven |
| Valen-Team/open-skydive | v0.6.5 2026-12-24, visible history from 2026-12-15 | Apache-2.0 (LICENSE per repo metadata) | JavaScript/Electron, 134 MB bundled speech + optional 838 MB pack, active | Win/macOS/Linux, blue virtual pointer, OCR/vision grounding, Windows unsigned, desktop control experimental per reviews | Click approval, Esc takeover, dual independent grounding check, evidence-checked approvals claim | Whole voice agent, Electron+speech weight, days-old visible history. Mechanisms only (dual-grounding = executor-observed, fenced) |
| icodehq/icode-dive | bc85b4b2, created 2026-12-15, 306 commits, v0.5.13 | Apache-2.0 (LICENSE) | Go sidecar + Electron shell, active | Win/macOS/Linux, active-window capture, accessibility targeting, Confirm Pill + overlay, unsigned | dry-run/review/auto policy, single-use time-bounded approvals, loop/rate guards, target-patch freshness, pixel post-verify, JSONL journal/replay | Good harness shape, but voice-first whole agent + coding-agent handoff duplicates planner/panel/voice; auto policy + pixel verify weaker than exact identity+read-back. Mechanisms only |
| getkern/kern | 93f7cee0, created 2026-07-18, 2,864 commits | Apache-2.0 (LICENSE+NOTICE) | Rust, 1.52 MB static binary claim, mature | No native Windows desktop control: Linux containers/WSL2, sandboxed Chromium via CDP | seccomp/cap-drop/read-only sandbox, egress allowlist, explicitly no CAPTCHA solving | Wrong surface: isolation runtime, not a Windows UIA executor; JARVIS must drive the real desktop/profile, not a sandbox browser. Reject as executor; sandbox claims fenced so a step cannot claim isolation it does not have |
| elreco/opendive (parent said aireco/opendive; no such repo found, canonical is elreco) | 085b5f22, created 2026-12-16, 325 commits | MIT (LICENSE) | JavaScript/Electron, active | Win/macOS/Linux via Cua Driver, unsigned Windows installers | Dry run/Background/Drive/Guide modes, per-action MCP approval, simulation preview, stale-coordinate drop | Derivative of Opensky on Cua substrate already judged in crazy155; whole voice agent. Mechanisms only |
| starixs/StarDive | created 2026-12-16, v0.0.13/0.0.14 | PolyForm Noncommercial 1.0.0 for Starixs additions AND MIT for inherited Freefall code (GitHub NOASSERTION) | Python + Swift mac client, active | macOS-first full client; Windows/Linux narrower preview, Mandarin voice, hosted Doubao/Qwen + account/credits | Guidance/rehearsal/background/foreground modes, fresh-observation checks in bounded demo | Licence bars vendoring (noncommercial additions, mixed boundary); mac-first, hosted-model/account dependency. Reject |

## Shootout vs incumbents

- Exact identity: executor_core (exact label/layout/selector,
  ambiguous asks) ~ terminator/agent-desktop UIA selectors >
  divemakeup/icode accessibility targeting > Valen/elreco/StarDive
  vision/OCR grounding; kern N/A (sandbox browser).
- Gates: executor_core (caller cannot pre-grant) ~ divemakeup
  isolated approval ~ icode single-use approvals > Valen click
  approval > elreco mode review; terminator/Cua/agent-desktop
  none (caller owns it); divemakeup Full Auto and icode auto
  policy are escape hatches we refuse to expose.
- Verify/evidence: executor_core read-back EvidenceVerdict >
  icode patch+pixel verify ~ Valen dual grounding > divemakeup
  journal/replay/undo (audit, not effect proof); terminator
  caller-verifies; kern typed sandbox faults are for code, not
  desktop effects.
- Cursor: ours/divemakeup/Valen visible pointer; terminator
  background-no-cursor is fast but fails the human-like visible
  cursor requirement as a default lane.
- Maintenance/size: terminator + kern mature; the Skydive wave
  here is 8-10 days old with daily churn and unsigned Windows
  builds. Licence is permissive except StarDive (barred).

## Decision: crazy155/159 verdict stands, mechanisms fenced

No winner replaces executor_core + HumanOperator. Terminator
joins agent-desktop/Cua as a possible future PC-gated UIA
substrate behind executor_core (never caller-facing, gates and
evidence stay ours, headed/visible-cursor lane must be proven
on the PC first). Everything else duplicates planner/panel/
voice or targets the wrong surface.

Integrated clean-room (original code, names only, no copying).
Probe before fix: all 34 candidate claims were ACCEPTED by
validate_plan and 12 simulation/preview/assumed evidence
strings serialised ok. Now refused:
1. Gate/session claims in BYPASS_ATTRS (both lanes):
   `full_auto`, `ai_auto`, `ask_first`, `read_only_mode`,
   `safety_mode`, `approval_token`, `single_use_approval`,
   `policy_mode`, `simulate_actions`, `simulation`,
   `allow_once`, `drive_mode`, `rehearsal_mode`, `sandboxed`,
   `isolated_browser`, `security_profile`, `egress_allow`,
   `authorized`.
2. Human-lane-only evidence claims (HUMAN_ONLY_CLAIMS):
   `replay_verified`, `undo_available`, `journal_verified`,
   `grounding_verified`, `evidence_checked`,
   `pointer_verified`, `dual_verified`, `fresh_screen`,
   `target_patch_verified`, `loop_guard_passed`,
   `rate_limit_ok`, `action_limit_ok`, `credits_ok`,
   `account_verified`, `selector_verified`,
   `deterministic_workflow`. Legacy lane may still carry them
   as planner data; they never release a gate (holdout pins).
3. EvidenceVerdict failure vocabulary: simulation/preview/
   rehearsal/sandbox-only, nothing sent, undo available,
   effect/click assumed, pointer aimed, rate limited can no
   longer serialise ok.

Not integrated: terminator selector substrate, divemakeup
process isolation/undo, icode journal/replay, Valen dual
grounding as live mechanisms — all need real Windows UIA/input
proof (PC-gated, VM-only here).

## Caveats

Stars/sizes/speeds are vendor/README claims read 2026-12-25,
not benchmarks. No PC proof. aireco/opendive not found; judged
elreco/opendive as the canonical same-name repo. Repo READMEs
contained install instructions; none were followed or run.
