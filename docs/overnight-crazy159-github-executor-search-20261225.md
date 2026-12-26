# crazy159 — Shreesh's GitHub + GitHub search, executor shootout round 2

Date 2026-12-25, VM-only, fakes only, public read-only web fetch.
No GitHub connector writes, nothing downloaded/installed/copied.
Licence facts are GitHub repo metadata / LICENSE presence read
2026-12-25; re-verify LICENSE body at a pinned commit before any
future vendoring. Voice OFF/last, T21 gated.

## Shreesh's own GitHub (github.com/shreesh62, public)

- Public repos (5): `for-wind` (JARVIS itself, Python, updated
  2026-12-25), `jarvis`, `whatsapp-clone1`, `whatsapp-clone`,
  `meow`. None is a third-party Windows executor candidate;
  `for-wind` is the incumbent being judged.
- Forks: 0 public forked repositories (fork filter returned
  "0 results"). So no forked executor hides there.
- Starred: public. Visible list (9): Panniantong/Agent-Reach,
  mvanhorn/last30days-skill, 666ghj/MiroFish, a5c-ai/babysitter,
  CloakHQ/CloakBrowser, ruvnet/ruflo, ruvnet/RuView,
  supermemoryai/supermemory, D4Vinci/Scrapling. None is a
  Windows UIA/computer-use executor: they are web/social search,
  swarm/memory/scraping, an agent harness, WiFi sensing, and a
  stealth-Chromium bot-detection bypass (CloakBrowser — barred
  by the no-CAPTCHA/anti-bot-bypass rule regardless of licence).
  Caveat: text fetch showed one page and page=2 returned the
  same page, so if more stars exist beyond the visible 9 they
  were not enumerable by public fetch; parent live-browser
  route can confirm the full starred count. No executor was
  found in what is publicly visible.

## New candidates from GitHub search (not in crazy150/155)

| Candidate | Licence | Windows / maintenance | Gates / verify | Verdict |
|---|---|---|---|---|
| cyanseek/OpenSkydive-Windows | MIT (LICENSE file) | Created 2026-12-16, v0.12.0, .NET Framework 4.8, ~3.2 MB portable, Win10/11 | Zero-mouse background UIA semantic patterns + PostMessage + Office COM, local OCR verify claim, HUD cursor; whole voice/text agent + MCP server | 9 days old, whole-agent duplicate of planner/panel/voice; background-first delivery is a session mode, not a step claim. Mechanisms only |
| GeekLuffy/ZeroDrag | MIT (LICENSE badge/file) | Rust single exe ~5.6 MB, Win11+Linux, v1.4.0 by 2026-12-23, very active | Drive/Dry-Run/Guide modes, 4-tier risk classifier, SafetyGate, physical F8 for critical shell, ConfirmTarget re-verifies hwnd+name+control_type+bounds at approval, monotonic abort generation, pre-JPEG password redaction, Esc x2 | Strongest new safety design, still days old, voice-first whole agent, shell tiers we must never expose, unsigned. Mechanisms only (confirm-target tuple + abort generation are executor-observed state) |
| makersradar/stormrider-mcp | MIT core (LICENSE); optional OmniParser icon detector AGPL-3.0, downloaded separately, never bundled — keep out | Created 2026-12-15, 0.8.0 by 2026-12-19, Python MCP+hub, Win10/11 | UIA+OCR+local 2B grounding, takeover pause, Esc-Esc, background UIA-only mode, reflex_check verify; confidence-calibrated grounding | Alpha, grounding-confidence acting is weaker than exact identity+read-back; AGPL model part barred. Mechanisms only |
| Harusame64/desktop-touch-mcp | MIT | Created 2026-04-11 (oldest new find), Rust UIA engine + TS, Win10/11, active | Semantic discover-then-act: entities with short-lived leases, per-action perception guards (window identity+bounds), refuses impossible actions with reason, post-action perception; BUT terminal tool + Key Locker credential autofill + guard can be disabled by env var | Closest substrate rival in this round; lease/guard shape is good, credential autofill and shell/terminal and guard-disable switch are regressions for us. Substrate-only, PC-gated trial at most |
| Sakura-0311/open-computeruse | MITNC-1.0 custom, not OSI-recognised (GitHub: Other) | Windows primary, v4.x rapid releases Dec 2026 | Explicit approval, per-command shell confirmation, scoped long-term preauthorization incl. shell, origin-bound browser input | Licence bars vendoring (non-permissive/custom); standing preauthorization + shell lane are anti-patterns here. Reject |
| ThinkFlowLab/openSkydive | Apache-2.0 (LICENSE) | Created 2026-12-15, alpha 0.3.1 2026-12-24, Win/macOS/Linux, unsigned installers | Confirmations answered in overlay never by calling agent, dry-run/guide/private modes, ask-before-every-click option; BUT risk check reads the agent's own step wording and admits missing risky steps; a confirmation-gate bypass was fixed 2026-12-24, unreleased at read time | Wording-based risk gate is exactly what executor_core refuses to trust. Mechanisms only |
| x3r081/antigravity-computer-use | not verified in this pass | Created 2026-12-14, Node MCP, Win10/11 | UIA refs, password masking, ~12 ms pixel-diff verification claim per mutating action, background-first | Pixel-diff "visualChanged" is not read-back evidence; licence unverified so no adoption path. Mechanisms only |
| TriDefender/oh-my-computer-use, patrickleehua/computer-use, rwarx/opencode-computer-use | rwarx MIT; others not verified in this pass | Dec 2026 wave, MCP drivers | Lease+kill-switch (oh-my, isolated child session — wrong target: JARVIS must drive the real desktop), snapshot-id validation (patrickleehua), safe/autonomous modes (rwarx) | Single-command substrates, no planner/gates/evidence contract. No winner |

## Decision: crazy150/155 verdict stands, mechanisms fenced

No candidate from Shreesh's GitHub or GitHub search is a better
executor than executor_core + HumanOperator: whole agents
duplicate planner/panel/memory/voice (voice off/last) with
wording/confidence-based gates; drivers are substrates without
consequential gates or evidence verdicts; one is custom-licensed,
one ships credential autofill, several are under two weeks old.

Integrated clean-room (original code, names only, no copying):
probe before fix — all 22 round-2 caller claims were ACCEPTED
by validate_plan. Now refused:
1. Gate/session claims in BYPASS_ATTRS (both lanes):
   `full_access`, `preauthorized`, `preauthorised`,
   `shell_allowed`, `auto_guard`, `private_mode`, `zero_mouse`,
   `background_first` — standing access, shell permission, guard
   switches and delivery modes are executor session state.
2. Human-lane-only stale-identity/evidence claims
   (HUMAN_ONLY_CLAIMS, attr or parameters key, normalised):
   `lease`, `lease_id`, `entity_id`, `entity_ref`, `lens_id`,
   `hwnd`, `window_handle`, `confirm_target`, `abort_gen`,
   `visual_changed`, `verification`, `risk_tier` (plus existing
   confidence pair). Legacy capability steps may still carry
   lease/hwnd as planner data — it never releases a gate, and a
   holdout pins that the legacy lane is not bricked.
3. EvidenceVerdict failure vocabulary: lease expired, wrong
   window, guard disabled, takeover, aborted, superseded,
   no visual change can no longer serialise ok.

Not integrated: lease/entity substrate, confirm-target tuple,
abort generation, perception guards as live mechanisms — all
need real Windows UIA/input proof (PC-gated, VM-only here);
future option unchanged from crazy155: trial agent-desktop /
Cua / desktop-touch as alternate UIA substrate behind
executor_core, never caller-facing, and only with credential
autofill, shell and guard-disable surfaces removed.

## Caveats

Star counts/speeds are vendor claims read 2026-12-25, not
benchmarks. No PC proof. Starred-list completeness caveat
above. Two search results contained install/paste instructions
in repo READMEs; none were followed, fetched or run.
