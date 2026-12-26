# crazy155 — Skydive alternatives shootout vs executor_core

Date 2026-12-25, VM-only, fakes only, read-only web research.
No candidate code was downloaded, installed, or copied. Licence
facts are GitHub repo metadata / LICENSE-file presence at the
pinned commit read 2026-12-25 where noted; re-verify the LICENSE
body at that commit before any future vendoring. GPL/AGPL code
stays barred from the Apache core regardless.

## Which executor JARVIS uses now (direct answer)

Clean-room original, no vendored executor:
`friday/human/executor_core.py` (Step IR contract, gates cannot
be pre-granted by callers, EvidenceVerdict) +
`friday/human/executor.py` HumanOperator (see-gate-act-observe-
verify, kill switch) + surfaces/dialogs/perception/vision_loop,
pywinauto/uiautomation substrate on Windows, Step IR from the
planner. Voice OFF/last, T21 gated.

## Candidates (all verified to exist 2026-12-25)

| Candidate | Repo / pinned commit read | Licence | Age/activity | Lang/size | Windows UIA/cursor/vision | Shape | Verdict |
|---|---|---|---|---|---|---|---|
| OpenAI Skydive (reference) | openai.com/index/meet-skydive, launched 2026-12-14 macOS, Windows 2026-12-18 | Proprietary, Pro/Business Premium paid plans | Live product | Closed ChatGPT app, live video+voice stream | Windows app exists; no public API/source | Whole voice agent, pauses before send/delete per help docs | Barred: paid, closed, screen+voice to provider. Speed benchmark only |
| Opensky | github.com/saadkamal/opensky @ ea02a27b, created 2026-12-14, 930 commits, v0.9.14 | MIT (LICENSE at pinned commit) | 11 days old, very active | JS/Electron, updates 130-190 MB | Real Windows UIA helper (`opensky-controls.exe`), own blue pointer, screenshot/vision model, excludes password/editable values | Whole voice/text agent; local approval before send/buy/delete/move/record, Stop/Esc, recheck control+picture before click | Best whole-app rival on gating, but Electron+model-loop duplicates planner/panel/voice; no Step IR, no evidence read-back contract, 11-day churn. Mechanisms only |
| Cua Driver | github.com/trycua/cua @ 42676fa3, created 2025-01-31 | MIT driver (LICENSE.md); OmniParser extension AGPL-3.0-only, Spaces app FSL-1.1-MIT — keep those out | Mature, active | Rust core + SDKs, huge monorepo (~855 MB reported) | Windows/macOS/Linux native, background delivery without pointer/focus where supported | Single-command MCP/CLI driver, no planner | Closest substrate rival; delivery/effect/escalation shape already in StepResult. Whole adoption = second driver + IPC, no gates/verify of its own. AGPL extension barred |
| DeskDive | github.com/lymvista/DeskDive @ 0bf4317a, created 2026-12-15, v0.4.2 | MIT OR Apache-2.0 (LICENSE-MIT + LICENSE-APACHE + NOTICE) | 10 days old, active | Rust, ~10-14 MB binary | Windows backend (HUD/tray/DPI measured; mixed-DPI scoped future), pointer/keyboard, screenshot capture <6 ms claimed (Linux) | MCP 6 tools + standalone voice/text; local Confirm gate MCP cannot approve, physical takeover pauses+releases held inputs, double-Esc stop | Strongest safety mechanisms (local-only confirm, takeover). Still screenshot/coordinate-first, no exact UIA identity contract, no Step IR/evidence verdict, unsigned Windows binary. Mechanisms only |
| Freefall | github.com/walidboulanouar/freefall, created 2026-12-15, v0.3.1 2026-12-23 | MIT | 10 days old, huge traction, active | Python brain + Swift mac app, Rust clients emerging | macOS-first; Windows/Linux preview, unsigned MSI; Windows confirm-focus bug reported 2026-12-17 (typed text landed in terminal, run still "done", no Windows read-back check) | Whole voice agent, Dry-run/Background/Drive/Guide modes, tiered SafetyGate, MCP through same gate | Mode + tiered-gate ideas good; Windows executor demonstrably weaker (evidence honesty failure above). Reject whole |
| localdive | github.com/EschatiaLabs/localdive @ 99090e14, created 2026-12-15 | Apache-2.0 (LICENSE); model weights separate licences | 10 days old, active | Python + Ollama local models (8-32 GB profiles) | Reads OS accessibility tree + screen capture, visual grounding fallback; elevated apps need elevation | Decision model scores actions, acts only at/above `act_min_confidence` else asks; Do/Show-me modes; risky confirm unless `--yolo`/`--allow-risky`; screen text untrusted | Fully-local is attractive, but confidence-threshold acting + yolo escape hatch are weaker than exact-identity+read-back; heavy local models vs free `:free` rule. Mechanisms only (ask-below-confidence already our candidates/ask) |
| Jiwa | github.com/AryaBandhu/jiwa, created 2026-12-17, v0.9.5 | MIT | 8 days old, active | JS/Electron, unsigned Windows build | Windows/Mac voice, OCR, named-control pointer; no documented UIA exact-identity/verify contract found | Hindi/English/Hinglish voice agent; README: hands-free acts without asking, including Send/uploads/purchases | Reject executor (anti-pattern for our gates). Note Hindi/Hinglish voice for the voice-last phase only |
| agent-desktop | github.com/vercel-labs/agent-desktop @ 433a9ca3, created 2026-02-19, v1.4.1 2026-12-09 | Apache-2.0 (LICENSE) | ~10 months, mature, active | Rust CLI + C library, npm ~37 MB reported | Real Windows UIA (Win10 1809+), headless ref actions no pointer/focus, `--headed` for physical input, no vision/model inside | Single-command CLI/MCP; snapshot refs belong to snapshot, STALE_REF/AMBIGUOUS_TARGET, re-snapshot to verify, retry only when disposition safe, held-key commands refuse until daemon can release | Best substrate rival overall. Still no planner/gates/evidence contract; loop lives in caller. Adopting whole = Rust binary dependency under our contract, possible future substrate swap, not an executor replacement |

Ambiguity note: "Opensky" and "Freefall" each have same-name
forks/clones (e.g. Abhishek764/opensky Python, colonelpanic8/
freefall); verdicts above are for the canonical repos named.

## Shootout vs executor_core (criteria)

- Exact identity: ours (exact label, layout_hash, selector+
  aria_label, ambiguous asks) >= agent-desktop refs (stale/
  ambiguous refusal, no twin) > Opensky UIA recheck > Cua/
  DeskDive/Freefall/localdive/Jiwa (coordinate/vision-first).
- Consequential/secret gating: ours (in-executor gates, caller
  cannot pre-grant, password/secret fences) ~ DeskDive local
  Confirm MCP cannot approve ~ Opensky approval checks >
  Freefall tiers > localdive (yolo escape) >> Jiwa (none).
  Cua/agent-desktop: no consequential gate (caller owns it).
- Per-step verify/read-back: ours (expect + effect confirmed
  by observation, EvidenceVerdict) > agent-desktop (caller
  re-snapshots) > localdive (screen-change check) > Freefall
  (Windows done-without-read-back bug) ; others model-claim.
- Unexpected-screen recovery: ours (dialogs/unknown_ui/
  vision_loop/replan) > Opensky patch-match recheck,
  DeskDive takeover pause; single-command drivers none.
- Human lane CAPTCHA/login: ours (park needs_human, never
  bypass) ; candidates mostly silent or user-watches.
- Cancel/kill: DeskDive/Freefall takeover+held-input release
  and Opensky Stop are excellent; ours has kill switch +
  cancel checks (PC proof pending, VM-only here).
- Evidence honesty: ours strongest on paper; Freefall Windows
  counterexample above; screenshot agents claim done by model.
- Speed/lightweight: DeskDive/agent-desktop native binaries
  and Skydive live stream beat Python screenshot loops; ours
  is Python but UIA/CDP lanes avoid model-per-step cost.
- Windows real UIA/cursor: agent-desktop, Opensky, Cua real;
  DeskDive Windows younger; Freefall preview; Jiwa undocumented.
- Licence: all named OSS candidates permissive for core code
  (MIT/Apache) except Cua's AGPL extension / FSL app parts and
  Skydive proprietary. Licence is not the blocker; architecture
  and maturity are (most rivals are 8-11 days old).
- Maintenance: Cua + agent-desktop proven; the Skydive wave
  is days old with daily breaking churn.

## Decision: no whole-code winner; clean-room mechanisms integrated

No candidate is a better *executor* than executor_core +
HumanOperator: whole agents duplicate planner/panel/memory/
voice (voice must stay off/last) with weaker gates/evidence;
drivers (Cua, agent-desktop, DeskDive MCP) are substrates
without gates/verify. Future option, PC-gated: trial
agent-desktop or Cua Driver as an alternate UIA substrate
*behind* executor_core, never as caller-facing executor.

Integrated this stream (original code, no copying, wired via
executor `_validate_steps` delegation to `validate_plan`):
1. Caller-claim fences for the exact escape hatches rivals
   expose: `yolo`, `allow_risky`, `auto_approve`, `no_confirm`,
   `preapproved`, `human_approved`, `captcha_solved`,
   `login_done`, `permit`, `grant`, `session_id`, `mode`,
   `headed`, `background`, `delivery_mode`, `dry_run`,
   `guide_only`, `snapshot_ref`, `target_ref`, `confidence`,
   `act_min_confidence` now refuse the plan. Probe before fix:
   all 19 were ACCEPTED. Rationale: mode/headed/background/
   dry-run are executor session state (caller expecting
   dry-run while executor acts is a safety mismatch); stale
   refs are re-observed, never caller-trusted (agent-desktop
   lesson); confidence never substitutes read-back
   (localdive lesson); human-lane completion is observed,
   never claimed.
2. EvidenceVerdict failure vocabulary aligned with executor:
   captcha/login/password-required, partially, unverified,
   without-confirmation, target-moved, stale, ambiguous,
   cancelled/killed/timed-out, needs-approval/human/choice
   evidence can no longer serialise ok. Probe before fix:
   "done but captcha shown" and 7 similar were ok=True.

Not integrated, with reasons: takeover pointer-drift pause and
held-input LIFO release (need real Windows input hooks, PC
proof; kill switch already exists), single-use action permits
(no live caller yet; adding dead contract code), Hindi/Hinglish
voice (voice off/last), local decision models (hardware cost,
free-key rule), background/headed substrate swap (PC trial).

## Caveats

Star counts/speeds are vendor/README claims read 2026-12-25,
not independent benchmarks. No PC proof (VM-only); Windows
behaviour of rivals taken from their docs/issues. Licence
reading is repo metadata + LICENSE presence at pinned commit,
not a legal audit; no code copied so no NOTICE change needed.
