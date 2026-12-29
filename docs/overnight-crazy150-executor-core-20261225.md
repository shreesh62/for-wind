# crazy150 — Executor-core research, licence verdicts, architecture

Date 2026-12-25, VM-only, fakes only. JARVIS core licence: Apache-2.0
(repo LICENSE) with GPL bundled-component caveats in NOTICE.md.
Rule applied: GPL/AGPL code is never vendored into the Apache core;
permissive (MIT/Apache/BSD) code may be vendored with attribution.
No third-party code was downloaded or copied in this stream; licence
facts below were read from each project's repo/README/LICENSE
reporting via web search 2026-12-25 (sources in stream report).

## Candidate table

| Candidate | Licence (verdict) | Lang / maintenance | Windows UIA / cursor / vision | Executor-core fit |
|---|---|---|---|---|
| pywinauto | BSD-3-Clause ✅ permissive | Python, 0.6.9 (Jan 2025), slow cadence | Real UIA + Win32 backends, no vision/OCR, no verify loop | Library, not executor; already a substrate option, adds nothing over our UIA lane |
| uiautomation (yinkaisheng) | Apache-2.0 ✅ | Python, maintained | Thin UIA COM wrapper, patterns, no cursor realism/vision | Library only |
| FlaUI | MIT ✅ | C#/.NET, active v5 | Excellent UIA2/UIA3, screenshots; .NET runtime + IPC bridge needed | Wrong language; bridge cost + no gates/verify |
| Microsoft UFO / UFO² / UFO³ | MIT ✅ | Python, active (v3.0.10 Sep 2026, LTS UFO²) | UIA+Win32+COM hybrid GUI/API, vision model per step, speculative multi-action | Closest whole agent, but it is a model loop: no exact-identity/consequential gates, no evidence read-back contract, sends screenshots to provider, ~30% WAA/OSWorld-W success. Adopting whole = replacing our stricter executor with a weaker one |
| Agent S (Simular) | Apache-2.0 ✅ | Python/Swift, active Dec 2026 | Screenshot grounding model + pyautogui-style actions, ACI | Model-loop agent, no UIA exact identity, no consequential gating; weaker executor |
| OSWorld agents | Apache-2.0 (harness) ✅ | Python research | Action space is raw pyautogui snippets | Benchmark, not an executor |
| ScreenSpot / SeeClick | research weights/code, check per-repo ⚠️ | Python | Grounding model only | A grounder, not executor; model weights/licence + quota conflict with free-only |
| OpenAdapt | MIT ✅ | Python, active Nov 2026 | Record/compile replay, read-back checks, no UIA identity | Mechanism (compile-to-program, stop-on-mismatch) already in our routines; whole adoption duplicates memory/replay |
| Skyvern | AGPL-3.0 ❌ copyleft | Python, active | Browser-only (Playwright) vision workflows | Licence bars vendoring into Apache core; browser-only anyway |
| nut.js | Apache-2.0 core ⚠️ prebuilts/plugins paywalled since 2024 | TS/Node, fork stale | Coordinates + paid image/OCR plugins, no UIA | Zero-money rule + Node bridge; no |
| Robot Framework RPA.Windows | Apache-2.0 ✅ | Python, regular 2026 releases | UIA locators via rpaframework | Keyword RPA library, no agent verify/gates; substrate only |
| AutoHotkey v2 | GPLv2 ❌ copyleft | C++, active | Superb Win32 input/hotkeys, no UIA tree/vision | Licence bars vendoring; could only ever be an external user-installed tool, not core |
| SikuliX / OculiX | MIT ✅ | Java, upstream archived Mar 2026, fork active | Image matching only, JVM heavyweight | Image-only targeting rots with DPI/theme; weaker than UIA+OCR+vision |
| TagUI | Apache-2.0 ✅ | JS/PHP+Java bundle, AI Singapore maintenance ended | Flow scripts, SikuliX visual | Unmaintained bundle, no gates/verify |
| PyAutoGUI | BSD-3-Clause ✅ | Python, effectively unmaintained | Coordinates/image, no UIA | Already our lazy substrate (`_lazy_pyautogui`); primitives only |
| Windows-MCP (CursorTouch) | MIT ✅ | Python, active Dec 2026 | UIA snapshot + click/type MCP tools, shell access | Thin single-command MCP wrapper; no plan IR, gates, or evidence contract; shell tool is a safety regression |
| Anthropic computer-use demo | MIT ✅ | Python, reference | Linux/X11 Docker, screenshot+coords | Reference loop, wrong OS, no UIA/gates |
| UI-TARS-desktop | Apache-2.0 ✅ | TS, archived | nut.js operator + grounding model | Archived; model-dependent |

## Decision: clean-room, no whole-code replacement

No permissively-licensed candidate is a better *executor core* than
`friday/human/` (~53k lines: executor 6.4k, surfaces 23.3k,
vision_loop, forms, dialogs, file_ops, unknown_ui, window_state):
candidates are either (a) substrate libraries we already sit on or
could swap under the same contract, (b) model-loop agents (UFO,
Agent S) whose executor is deliberately thinner — no exact identity,
no consequential/payment gating, no evidence read-back, screenshot
exfiltration to a provider, paid-model assumption — or (c) copyleft
(Skyvern AGPL, AutoHotkey GPL) barred from the Apache core.
Vendoring any of them whole would regress safety/verification and
duplicate planner/memory/scheduler layers we already have.
Mechanisms worth keeping are already present in original code:
UFO-style hybrid GUI+API (our surfaces/CDP/UIA lanes), OpenAdapt
compile-and-check replay (our routines), Cua-style
delivery/effect/escalation (StepResult), Agent-S grounding
candidates on ask (StepResult.candidates).

## Architecture: executor core + everything around it

Contract module: `friday/human/executor_core.py` (new, original).

```
voice (OFF/last) --text--> conversation/planner (brain)
planner/brain ----Step IR----> executor core ----Verdict----> caller
memory/routines --Step IR---->   (validate -> gate -> see -> act
scheduler -------Step IR---->    -> verify -> evidence)     panel
repair ----------Step IR---->                               (display)
safety: gates INSIDE executor; no caller can pre-grant approval
panel: submit Step IR / kill switch only; displays Verdict
```

- Step IR in: `validate_plan(steps, source)` — ACTIONS vocabulary
  (single source in executor_core, re-exported by executor),
  bounded plan/fields, bool flags exactly bool, known source, and
  **no caller-carried gate/verdict claims** (`approved`,
  `skip_verify`, `verified`, `evidence`, ... refuse the plan).
  Probe before fix: bypass attrs and mutated `exact="false"` were
  ACCEPTED by `_validate_steps`; now refused for every source,
  routine replay included (`source="routine"`).
- Verdict out: `EvidenceVerdict` — ok derived only from confirmed
  effect + present non-failure evidence + no escalation/status
  contradiction; a bare ok flag never suffices.
- Boundary audit: `audit_boundary_source` pins that memory /
  scheduler / panel modules never import surfaces/pyautogui/UIA
  directly (verified clean on the real tree; repair/core.py only
  names `_lazy_pyautogui` in a denylist string, not an import).

## Duplicate layers (evidence) and what was merged

- `ACTIONS` + step validation lived only in executor while planner
  imported the vocabulary from executor: merged into executor_core
  as the single contract; executor re-exports, `_validate_steps`
  delegates. No behaviour change beyond the new fences.
- Known parallel layers NOT merged (big-bang risk, each has live
  importers): `friday/executor.py` (action-gate lane, operator.py +
  many tests) vs `friday/human/executor.py` (human operator);
  `friday/planner/` (constraints/send_lane, used by brain/bridge/
  conversation) vs `friday/brain/planner.py`; `friday/actions/`
  adapters vs `friday/human/surfaces.py`; `friday/perception/` vs
  `friday/human/perception.py`; `friday/motor/` (paint/capcut
  specialist) vs human desktop_routines. Recommendation: converge
  behind executor_core contract incrementally, one lane per stream,
  never by deleting a layer with live importers unproven on PC.

## Caveats

Licence facts are from repo/README reporting read 2026-12-25, not a
legal audit; re-verify LICENSE at the pinned commit before any
future vendoring. No PC proof in this stream (VM-only); executor
behaviour on real Windows UIA unchanged except stricter validation.
