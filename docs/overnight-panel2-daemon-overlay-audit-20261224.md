# Overnight panel round 2: daemon / overlay / UI / voice audit

Base: `5c0ce2bd` on `overnight-panel2-20261224`. VM-only. No PC,
GitHub, sends, payments, deletes, CAPTCHA, secrets, quota, or voice
activation. Voice was read as code only and stayed off.

## Literal read log (base line ranges)

Every file under the four assigned trees was read line by line at
base. Ranges below are base line numbers, before this round's edits.

Daemon (4,547 lines):

- `friday/daemon/__init__.py` 1-7
- `friday/daemon/__main__.py` 1-283
- `friday/daemon/autostart.py` 1-498
- `friday/daemon/core.py` 1-1854
- `friday/daemon/lock.py` 1-496
- `friday/daemon/logs.py` 1-845
- `friday/daemon/supervisor.py` 1-564

Overlay (6,926 lines):

- `friday/overlay/__init__.py` 1-44
- `friday/overlay/animation.py` 1-363
- `friday/overlay/cursor.py` 1-728
- `friday/overlay/fixtures.jsonl` 1-12
- `friday/overlay/geometry.py` 1-590
- `friday/overlay/harness.py` 1-704
- `friday/overlay/privacy.py` 1-383
- `friday/overlay/progress.py` 1-1277
- `friday/overlay/render.py` 1-823
- `friday/overlay/win32_overlay.py` 1-1379
- `friday/overlay/wiring.py` 1-623

UI (3,228 lines):

- `friday/ui/panel.html` 1-3228

Voice, code only (3,754 lines):

- `friday/voice/__init__.py` 1-19
- `friday/voice/interfaces.py` 1-1246
- `friday/voice/loop.py` 1-339
- `friday/voice/pipeline.py` 1-1198
- `friday/voice/smart_turn.py` 1-188
- `friday/voice/streaming.py` 1-764

Total: 18,455 lines across 25 files. Three lines were displayed by
the tooling with a redacted segment (`friday/overlay/privacy.py:36`,
`friday/ui/panel.html:259`, `friday/voice/streaming.py:497`); the
surrounding code and purpose were read, but those exact segments are
not claimed character-perfect here.

## Intended vs actual matrix

| Area | Intended | Actual at base | This round |
| --- | --- | --- | --- |
| Autostart uninstall | Success only when the task is verified gone | Premature return after `/Delete`; verification block was dead code; detail falsely said "nothing to remove" | Verify absence explicitly; still-present and unknown-absence are failures; detail is accurate |
| Autostart profile path | Windows argv quoting preserves the path | Every backslash doubled, changing ordinary `C:\Users\<user>\... paths | CRT-correct quoting: backslashes doubled only before a quote or the closing quote |
| Supervisor design | Docs describe shipped components | Docstring claimed child-process supervision that does not exist in the module | Docstring now describes loop supervision plus the standalone output tail only |
| Cursor target vs highlight | Centre untouched; only the ring is clamped | Clamped rect was passed as the target, moving the centre | `highlight_rect` is separate; target centre preserved, ring clamped, corrupt ring falls back |
| Phase glyphs | Colour never the only signal; glyph differs per phase | `hourglass`/`key` dropped to arrow in render; Win32 drew most glyphs as a dot | All phase glyphs preserved in render commands and drawn as distinct shapes in preview and Win32 GDI |
| Progress orb | Queued/paused work is visible truth, not idle | Queued-only and paused-only snapshots read `idle` | Queued reads thinking/background_busy; confirmed pause reads paused; requested pause still reads acting |
| Panel orb aggregate | Kill/unknown/waiting outrank progress; background is distinct | Progress poll could mask error/unknown/waiting; `background_busy` relabelled acting; arbitrary state text displayed; timer fabricated idle | Priority guard in the panel, background_busy preserved, state whitelist, no timer idle |
| Instant answer card | Done means an answer exists | Card marked done "Answered" with no answer supplied | Done requires a non-empty answer as evidence; otherwise unverified |
| Speaker enqueue race | Queued success means it can play | Shutdown could drain and sentinel first, then `say()` queued behind it and returned True, pending forever | Enqueue happens under the same lock shutdown/interrupt mutate |
| Daemon proactive design | Scheduled/watcher/maintenance work governed, unknown fails closed | Already hardened: exact-false pause/kill gates, maintenance defers on unknown presence/battery/idle, control files claimed by rename and deduplicated, heartbeat distinguishes fresh/stale/corrupt/unknown | No change; recorded as audited |
| Overlay progress honesty | Fraction only from declared steps; terminal sticky; cancel/pause requested vs confirmed | Already hardened, including contradictory-done downgrade and restart-interrupted marking | No change beyond orb state; recorded as audited |
| Voice pipeline/streaming | Toggle/kill gate every stage; no fabricated heard/spoken | Already hardened across wake/VAD/STT/TTS/barge-in/echo guards | Speaker race fixed; voice itself not activated or tested live |

## Holdouts

`tests/friday/test_overnight_panel2_daemon_overlay_holdouts.py`
(12 tests) failed on base (11 immediately, the speaker race after
tightening its assertion) and passes after the general fixes above.
No test-specific behaviour was added to production code.

Neighbouring suites run: overlay + daemon directories, panel UI,
geometry/animation, Win32 panel, prior panel holdout rounds, orb
audit holdouts, and voice streaming/echo fakes. Compile checks pass
for changed Python; `node --check` passes for the panel script.
Ruff reports only pre-existing findings on untouched lines
(`cursor.py` E714 x2, `test_daemon.py` F401 x2).

## PC-only proof still owed

None of this is PC proof. Still owed on the real machine, in a
separately approved round:

- Real Task Scheduler install/uninstall/status, including the
  verified-absence path and a profile path with spaces.
- Real Win32 overlay: glyph shapes at DPI scale, multi-monitor
  highlight clamp with centre preserved, capture exclusion,
  click-through/no-activate behaviour.
- Panel orb against the live daemon: kill, unknown, waiting,
  background_busy, paused, queued transitions.
- Voice remains off and last: mic, speaker, wake word, VAD, STT,
  TTS, barge-in, and echo behaviour are unproven until the text
  task sequence passes and voice is explicitly enabled.
- Daemon autostart at logon, single-instance lock against a second
  launch, and proactive scheduler/watcher/maintenance behaviour
  under real pause/kill toggles.
