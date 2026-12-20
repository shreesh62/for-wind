# Virtual cursor + task progress overlay

Shreesh's binding requirement: *"For the cursor and showing the
progress of a task Jarvis is doing use front end UI of an alternative
of Skydive like the cursor and cursor movement and all that one."*

This is JARVIS's original implementation of that experience. No code
was copied from any Skydive alternative; mechanisms were studied and
reimplemented (attribution in `NOTICE.md`).

## What you see

- A **distinct second cursor** (violet/cyan JARVIS arrow, glow,
  trail) travels to the actual target with smooth eased, slightly
  arced motion *before* the click/type lands, highlights the target
  with a ring, shows a plain-language label pill ("Clicking
  Compose", "Typing in Search mail"), pulses on click, and shows
  success/error/approval glyphs. It hides when idle.
- A **progress card** (desktop corner + panel "What Jarvis is
  doing" + Tauri shell) shows the goal, current step, next step,
  completed steps with evidence, agent/lane, elapsed time, and
  pause/resume/cancel. Concurrent tasks queue uncluttered.
- **No fake progress.** A step fraction appears only when the
  executor declared a real step list and counts verified steps.
  Unknown-length work shows indeterminate activity + elapsed time,
  never a guessed percentage.

## Honesty rules

- Background work (Chrome DOM/CDP, UIA patterns) never moves your
  real mouse or steals focus. The virtual cursor is the only cursor
  that moves.
- Foreground SendInput work really does move the real pointer; it
  is labelled `foreground`, the real pointer is animated along the
  same eased path the virtual cursor draws, and it is returned to
  where you left it afterwards.
- Instant/background work with no visible target (terminal,
  scheduler, answers, hidden Chrome tab) shows orb + progress only,
  with the reason recorded. No cursor theatre.
- Stale, moved, resized, scrolled-away or minimised targets are
  refused for pointing (re-observe first); the action itself still
  resolves through the surface and is never blocked by the UI.
- Labels never contain typed text, passwords, message bodies,
  emails, phone numbers, OTPs, tokens or URL query strings. Password
  fields read "Typing in a password field".

## Architecture

`friday/overlay/` (stdlib only, no new dependencies):

| Module | Role |
|---|---|
| `progress.py` | Event-driven task state machine; seq-numbered events, replay, restart restore (mid-flight = interrupted), cooperative cancel/pause flags |
| `cursor.py` | Virtual cursor controller: intents in, frames out; idle = near-zero cost |
| `animation.py` | Minimum-jerk easing, Fitts duration, arced path, click pulse, trail, reduced motion |
| `geometry.py` | Coordinate spaces (DOM CSS / UIA screen / screenshot / normalized / window-client) and stale-target refusal |
| `privacy.py` | Label/goal/evidence redaction |
| `render.py` | Frame → draw commands; PIL preview renderer for evidence |
| `win32_overlay.py` | Native layered windows: click-through, no-activate, topmost, per-monitor DPI, capture-excluded by default |
| `wiring.py` | Adapters: terminal, scheduler, sign-in, DM dry-run, system/files, instant |
| `harness.py` | Repeatable excessive evidence harness |
| `fixtures.jsonl` | Shared progress-event contract fixtures |

The Windows shell is deliberately the lightest option for a Ryzen
7520U: two small content-sized GDI layered windows, no Electron, no
second webview, message thread blocked on a queue when idle.
Classic GDI has no per-shape alpha, so soft glow washes are skipped
on Windows (crisp arrow/ring/pill); the PIL preview shows the full
alpha design. GDI+ is the upgrade path if glow is ever worth it.

Wiring: `HumanOperator` emits plan/step/verifying/retry/repair/
approval events and points the cursor at the resolved element
before acting (arrival wait capped by settings). Panel submit/
execute/approval/kill, terminal, scheduler, sign-in and the demo
all report into the same tracker. API: `GET /api/panel/progress`,
`/progress/events?since=`, `/progress/stream` (SSE),
`POST /progress/{id}/cancel|pause|resume`, `GET /overlay`,
`PUT /overlay/settings`, `POST /overlay/demo` (pointing only,
clicks nothing).

Settings (panel → "Cursor and progress display", persisted in the
profile): enabled, labels, trail, highlight, reduced motion,
capture exclusion, fps, idle-hide, arrival-wait cap. The panel also
honours `prefers-reduced-motion`.

## Verify

```bash
python -m pytest tests/friday/overlay -q
python -m friday.overlay.harness --out overlay-evidence
```

The harness drives the real operator and adapters against fixture
surfaces (fast/slow/concurrent/cancel/pause/resume/retry/approval/
blocked, stale/moved/scrolled, multi-monitor/DPI, privacy, restart/
reconnect, panel API, perf/soak) and writes `evidence.json` plus
renderer-preview PNGs (labelled previews, not Windows captures).

On the PC, the safe visual demo is `POST /api/panel/overlay/demo`
(or the panel button): the cursor tours labelled points and pulses
without clicking or typing anything. For demo screenshots, turn
`capture_excluded` off first (Settings API), take the shot, then
turn it back on so JARVIS's own verification screenshots stay clean.

## Jiwa mechanisms (2026-12-20, v0.9.2)

AryaBandhu/jiwa (MIT, Opensky derivative; both copyrights in
`NOTICE.md`; code read, never executed) donated mechanisms,
reimplemented in `friday/overlay/` + `friday/human/pointer_layout.py`
with tests in `tests/friday/overlay/test_jiwa_mechanisms.py`:

- **Glide**: straight-line minimum-jerk, at most 198 ms,
  segment-contained, abort checked before every frame, late frames
  skipped not queued. Foreground pointer movement uses glide; the
  arced `plan_path` remains the watchable virtual-cursor travel.
- **Marks**: pointer, click pulse, numbered candidate badges,
  target box padded 10 px and clamped to the display, labels,
  reduced-motion respect.
- **Re-identification** (`tracking.py`): after movement, verify the
  same control (window/id/role/name/selected/hit-test); follow a
  moved control at most 3 attempts, then fail closed ("nothing was
  clicked"). Approved clicks never follow. Duplicates fail.
- **Hover flow** (`hover.py`): hover without clicking, disambiguate
  with badges or Hinglish ordinals ("right wala", "dusra"), exact
  confirm within 15 s, then re-verify pointer/window/identity.
  User-moved pointer or window change invalidates the target.
- Progress surfaces keep JARVIS's step model (done/current/next,
  concurrent tasks, elapsed, evidence, pause/resume/cancel), which
  Jiwa's single status line lacks. The Hinglish romanizer already
  existed in the conversation layer; wake confidence bands are
  voice-last work, not adopted here.

Rejected from Jiwa: Electron shell, tremor/overshoot `humanPath`
theatre, hands-free send/purchase default, Gemini-Live-first/paid
routes, analytics, foreground-only control.
