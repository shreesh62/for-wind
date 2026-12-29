# Motor-skill layer (`friday/motor/`)

Held-button pointer work: drawing, drag/drop, sliders, timeline
scrubbing, canvas selection, resize handles, scrollbar thumbs.
Button-up travel already lived in `friday/overlay/` (virtual
cursor) and `friday/human/pointer_layout.py` (real glide); this
package is the other half of a hand.

## Honesty rules

- **Foreground or virtual, never background.** Drag/draw moves
  the user's real pointer and holds the real button, labelled
  `delivery=foreground` in progress and on the virtual cursor.
  PostMessage drags are silently dropped by Chromium/WebView2/
  WPF (Cua delivery-matrix finding), so there is no background
  drag to pretend with. Virtual plans are presentation only and
  the backend refuses button/key/type input.
- **No rect, no plan.** Canvas, slider track, timeline and clip
  rects come from a fresh accessibility observation. Missing or
  ambiguous controls refuse with the names seen attached.
- **Release guard.** Abort, exception or backend failure
  mid-stroke always releases the button. Unbalanced-button plans
  are unrepresentable (a stroke is down-path-up by construction).
- **Held samples are never skipped.** Travel may skip late
  frames; a drawing stroke emits every sample, spacing tied to
  brush size, so lines have no dotted gaps.
- **No tremor theatre.** Minimum-jerk / linear / ease profiles,
  deterministic, exact endpoints, no overshoot, no random
  pauses. Same plan, same samples.
- **Verified end state.** Paint saves a PNG and measures ink
  pixels + colour families; a blank canvas fails. Slider/scrub
  callers read the value back; position sent is not value set.

## Modules

| Module | What |
|---|---|
| `paths.py` | Velocity profiles (minimum-jerk, linear, ease in/out), Fitts + stroke durations, Bezier/Catmull-Rom/arc, arc-length resampling, RDP simplify, Chaikin smoothing, timed samples + telemetry |
| `coords.py` | Canvas-norm (0..1), per-monitor DPI logical<->physical, 0..1000 normalised, virtual-screen/SendInput mapping, bezel-gap refusal |
| `plan.py` | `Stroke`/`MotorStep`/`MotorPlan`, validation, abort token, style grouping |
| `executor.py` | Replay with abort-per-sample, release guard, correction/re-observation hooks, virtual-cursor sync events; recording / virtual / Win32 SendInput backends |
| `drawing.py` | House, smiley, scene, shapes, freehand, spline, 5x7 vector text strokes, in canvas-norm space |
| `primitives.py` | Drag/drop (pick-up threshold + drop settle), slider, resize, rotate (canvas-selection/scrollbar/timeline-scrub plans were retired as dead 2026-12-23) |
| `paint.py` | Text-command parser, Paint discovery (canvas/tool/colour/size), routine (select, draw, text tool or vector text, save unique PNG, verify pixels), simulated surface for VM |
| `capcut.py` | CapCut routine: EN/Hinglish parser, exact-unique discovery (ambiguous/Pro/blocking = refusal), px-per-second timeline calibration from observed clip rect + ffprobe duration, closed-loop import/drag/split/delete/trim/transition/text/volume/export with re-observation per step, simulated surface (ffmpeg-synthesised export) for VM |
| `video_verify.py` | Exported-file proof: ffprobe + frame dominant-colour/text-cluster + audio RMS-ratio/tone windows; UI "export complete" is never evidence |
| `harness.py` | `python -m friday.motor.harness --out <dir>` evidence (simulated, labelled) |

Wiring: `match_desktop_command` recognises Paint drawing
commands and emits `open paint` + `paint_draw` steps, and
CapCut editing commands as `open capcut` + `video_edit` steps;
`HumanOperator` runs both as foreground evidence actions
(background lane refuses, non-idempotent so no blind retry,
strict pixel/file evidence); `DesktopSurface.paint_draw` /
`video_edit` discover via UIA and drive via Win32 SendInput
with pointer return; the virtual cursor follows each stroke
sample (`VirtualCursor.follow_point`, `draw`/`drag` phases).
CapCut: free assets only -- Pro/4K/60fps/unknown transitions
refuse before any click, export never overwrites, an existing
project with clips is never touched.

## PC verification (after text20)

### T22 Paint house+smiley

1. Park the real mouse visibly. Send text command:
   `Open Paint and draw a house and a smiley, write JARVIS, save as jarvis-house.png`
   (save path optional; default `Pictures\jarvis-house-and-smiley.png`,
   never overwrites).
2. Assert: Paint opens foreground; virtual cursor (draw phase,
   labelled per stroke: roof, walls, smile...) tracks the real
   pointer; house + smiley appear stroke by stroke in colour;
   text JARVIS appears; progress steps verify; real pointer
   returns to parked position at the end.
3. Assert evidence names the saved PNG with ink fraction and
   colour families; open the PNG and confirm house/smiley/text
   visually (pixel check alone does not prove it looks right).
4. If it refuses (canvas/colour/tool not found): run discovery
   dump before retrying --
   `DesktopSurface().paint_discovery()` via the panel/REPL --
   and record `names_seen`; adjust `_TOOL_ALIASES`/colour names
   in `friday/motor/paint.py` to Paint's actual accessible
   names. Do not add blind coordinates.
5. Cancel mid-drawing from the progress card: button releases,
   drawing stops part-way, result says strokes completed, no
   save claimed.

### Drag primitives (unnumbered, after T22; T23 is CapCut below)

1. Slider: open a volume/settings slider, scrub via
   `slider_plan` from its observed track rect; assert value
   read-back matches target and pointer returns.
2. Timeline: open Clipchamp (or installed editor), run
   `discover_video_editor` on the UIA tree; assert editor +
   timeline identified or an honest refusal with names seen;
   scrub to 50% with a preview checkpoint; assert playhead/
   preview moved.
3. Drag/drop: drag a file icon a short distance and back
   (or between two profile-file-manager windows — RustyFiles
   when that is the preferred file manager) via `drag_drop_plan`;
   assert pick-up, drop highlight, landing, pointer return.
4. DPI/multi-monitor if available: repeat T22 with Paint on
   the second display / different scaling; assert strokes land
   inside the canvas, not offset.

Known VM limits: simulated Paint rasterises with Pillow (same
stroke geometry, not Paint's brush); Win11 Paint accessible
names for colour swatches/size menu are unverified until T22
discovery; size selection may report
`size=menu-unlabelled(default kept)` honestly.


### T23 CapCut edit (after T22; voice off, owner present)

Preconditions: CapCut closed or on home screen (no unsaved
project), ffmpeg/ffprobe present, test media generated by the
harness in a fresh `jarvis-t23/` folder (`t23-a.mp4` red/blue/
yellow 2s each + 440Hz, `t23-b.mp4` green/magenta 3s each +
880Hz, both 1280x720 30fps 6s). First run the preflight dump
`DesktopSurface().capcut_discovery()` and record `names_seen`
+ truncation: CapCut's real UIA names are unverified until
then, and aliases in `friday/motor/capcut.py` are adjusted to
the dump -- never blind coordinates.

Send text command: `Open CapCut, create a new 16:9 project,
import t23-a.mp4 and t23-b.mp4 from the jarvis-t23 folder, put
A then B on the timeline, split A at 2 seconds and delete the
first part, trim 1 second off the end of B, add a dissolve
transition between them, add the text JARVIS T23 at the start,
set B's volume to about half, and export as
jarvis-t23-export.mp4 at 720p 30fps`.

Assert: foreground drags with pointer return; evidence names
the exported file with duration/resolution/fps/bytes and all
file checks passed; independently probe the export (8.4-9.3s,
1280x720, blue then yellow then green/magenta, no red, text
visible at start, B audio about half of A). Any refusal
(unknown screen, popup, Pro tile/prompt, ungroundable
timeline/clips, ambiguous Export) stops with names seen and
no blind retry -- that is a correct outcome to report, then
fix aliases from the dump.
