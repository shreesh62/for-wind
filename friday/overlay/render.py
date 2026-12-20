"""Frame -> draw commands -> pixels (GDI on Windows, PIL in tests).

The renderer is split so the exact same visual can be verified in
the VM: ``draw_commands(frame, progress)`` is pure data; the Win32
overlay executes it with GDI into a layered window, and
``render_preview_png`` executes it with PIL for evidence screenshots.
The PIL preview is labelled as a preview -- it is not a Windows
capture and never claimed to be one.

Visual identity (original): a violet/cyan JARVIS arrow with a soft
glow, a decaying trail, a rounded highlight ring around the target,
a click pulse, and a dark label pill with plain-language text and a
small state glyph.  Colour is never the only signal: glyph + label
change with phase.  A compact progress card (goal, current step,
step dots, elapsed, state) can be drawn anchored to a monitor corner
for the desktop overlay; the panel shows the full card.
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence

from friday.overlay.geometry import Rect

CURSOR_POLYGON = [(0, 0), (0, 26), (7, 20), (11, 30), (15, 28),
                  (11, 18), (19, 18)]


def _hex_rgb(value: str):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def label_pill_rect(x: float, y: float, label: str,
                    bounds: Optional[Rect] = None) -> Rect:
    """Label pill beside the cursor, flipped at screen edges."""
    width = min(340.0, 58.0 + len(label) * 7.2)
    height = 34.0
    px, py = x + 22.0, y + 18.0
    if bounds is not None:
        if px + width > bounds.right - 6:
            px = x - width - 14.0
        if py + height > bounds.bottom - 6:
            py = y - height - 10.0
        px = max(bounds.x + 6, px)
        py = max(bounds.y + 6, py)
    return Rect(px, py, width, height)


def draw_commands(frame: dict, *, progress_card: Optional[dict] = None,
                  bounds: Optional[Rect] = None,
                  reduced_motion: bool = False) -> List[dict]:
    """Pure draw-command list for one overlay frame."""
    commands: List[dict] = []
    if progress_card:
        commands.extend(progress_card_commands(progress_card, bounds))
    if not frame.get("visible"):
        return commands
    x, y = float(frame["x"]), float(frame["y"])
    color = frame.get("color", "#39d0ff")
    opacity = float(frame.get("opacity", 1.0))
    highlight = frame.get("highlight")
    if highlight:
        # Target box padded 10px, clamped to the display (Jiwa
        # overlay mark vocabulary, MIT; see NOTICE.md).
        box = Rect(float(highlight["x"]) - 10,
                   float(highlight["y"]) - 10,
                   float(highlight["w"]) + 20,
                   float(highlight["h"]) + 20)
        if bounds is not None:
            bx = max(bounds.x, box.x)
            by = max(bounds.y, box.y)
            box = Rect(bx, by,
                       min(box.right, bounds.right) - bx,
                       min(box.bottom, bounds.bottom) - by)
        commands.append({
            "op": "round_rect", "rect": box.to_dict(), "radius": 10,
            "stroke": color, "stroke_width": 2.5,
            "fill": color, "fill_opacity": 0.10 * opacity,
            "opacity": 0.95 * opacity})
    for point in frame.get("trail") or []:
        commands.append({
            "op": "circle", "x": point["x"], "y": point["y"],
            "radius": point["radius"], "fill": color,
            "opacity": point["opacity"] * opacity})
    pulse = frame.get("pulse")
    if pulse:
        commands.append({
            "op": "ring", "x": x, "y": y, "radius": pulse["radius"],
            "stroke": color, "stroke_width": 3,
            "opacity": pulse["opacity"]})
    # Glow: three soft discs under the glyph (cheap, no blur pass).
    if not reduced_motion:
        for radius, alpha in ((30, 0.10), (20, 0.16), (12, 0.24)):
            commands.append({
                "op": "circle", "x": x + 7, "y": y + 12,
                "radius": radius, "fill": color,
                "opacity": alpha * opacity})
    scale = float(frame.get("scale", 1.0))
    commands.append({
        "op": "cursor", "x": x, "y": y, "scale": scale,
        "angle_deg": frame.get("angle_deg", -35.0),
        "fill": color, "stroke": "#ffffff", "stroke_width": 1.6,
        "glyph": frame.get("glyph", "arrow"), "opacity": opacity})
    # Numbered candidate badges (disambiguation choices).
    for badge in frame.get("badges") or []:
        bx, by = float(badge["x"]), float(badge["y"])
        commands.append({
            "op": "circle", "x": bx, "y": by, "radius": 13,
            "fill": "#10162b", "opacity": 0.94 * opacity,
            "stroke": color, "stroke_width": 1.6})
        commands.append({
            "op": "text", "x": bx, "y": by,
            "text": str(badge["number"]), "color": "#eef1ff",
            "size": 13, "anchor": "mm", "opacity": opacity})
    label = frame.get("label") or ""
    if label:
        pill = label_pill_rect(x, y, label, bounds)
        commands.append({
            "op": "round_rect", "rect": pill.to_dict(), "radius": 17,
            "fill": "#10162b", "fill_opacity": 0.92 * opacity,
            "stroke": color, "stroke_width": 1.2,
            "opacity": opacity})
        commands.append({
            "op": "text", "x": pill.x + 16, "y": pill.y + pill.h / 2,
            "text": label, "color": "#eef1ff", "size": 13.5,
            "anchor": "lm", "opacity": opacity})
        commands.append({
            "op": "glyph", "x": pill.x + pill.w - 16,
            "y": pill.y + pill.h / 2, "glyph": frame.get("glyph"),
            "color": color, "opacity": opacity})
    return commands


def progress_card_commands(card: dict,
                           bounds: Optional[Rect] = None) -> List[dict]:
    """Compact desktop progress card: goal, current step, honest
    step dots (only when a real plan exists), elapsed, state."""
    width, height = 360.0, 118.0
    if bounds is not None:
        x = bounds.right - width - 18
        y = bounds.bottom - height - 18
    else:
        x, y = 18.0, 18.0
    rect = Rect(x, y, width, height)
    state = card.get("state", "running")
    accent = {"done": "#2ee6a8", "error": "#ff6473",
              "waiting_approval": "#ffb454", "blocked": "#ffb454",
              "paused": "#ffb454"}.get(state, "#39d0ff")
    # Text starts after the orb (x+62) and must end inside the
    # card's right padding; the goal row also shares its line
    # with the right-anchored elapsed label. Truncate by
    # estimated pixel width (with hard char caps) so wide text
    # cannot clip at the card edge or run under the elapsed
    # label, as the old fixed 42/48-char limits did.
    text_width = width - 62 - 18
    elapsed = card.get("elapsed_s")
    elapsed_text = (_elapsed_words(float(elapsed))
                    if elapsed is not None else None)
    goal_width = text_width
    if elapsed_text:
        goal_width -= estimate_text_width(elapsed_text, 12) + 10
    commands = [{
        "op": "round_rect", "rect": rect.to_dict(), "radius": 18,
        "fill": "#10162b", "fill_opacity": 0.94,
        "stroke": accent, "stroke_width": 1.4, "opacity": 1.0},
        {"op": "orb", "x": x + 34, "y": y + 36, "radius": 17,
         "color": accent, "state": state},
        {"op": "text", "x": x + 62, "y": y + 24,
         "text": _truncate_to_width(
             card.get("goal", "Task"), goal_width, 14.5,
             max_chars=32),
         "color": "#eef1ff", "size": 14.5, "anchor": "lm"},
        {"op": "text", "x": x + 62, "y": y + 48,
         "text": _truncate_to_width(
             _card_subtitle(card), text_width, 12.5,
             max_chars=40),
         "color": "#93a0c2", "size": 12.5, "anchor": "lm"},
    ]
    total = card.get("steps_total")
    if total:
        done = int(card.get("steps_done") or 0)
        for i in range(min(int(total), 24)):
            cx = x + 24 + i * 14
            commands.append({
                "op": "circle", "x": cx, "y": y + height - 24,
                "radius": 4.5,
                "fill": accent if i < done else "#2a3352",
                "opacity": 1.0})
        commands.append({
            "op": "text", "x": x + width - 18, "y": y + height - 24,
            "text": f"{done}/{total} steps", "color": "#93a0c2",
            "size": 12, "anchor": "rm"})
    else:
        # No declared plan: indeterminate activity, never a fake %.
        commands.append({
            "op": "text", "x": x + 24, "y": y + height - 24,
            "text": _state_words(state), "color": accent,
            "size": 12.5, "anchor": "lm"})
    if elapsed_text is not None:
        commands.append({
            "op": "text", "x": x + width - 18, "y": y + 24,
            "text": elapsed_text,
            "color": "#93a0c2", "size": 12, "anchor": "rm"})
    return commands


def _card_subtitle(card: dict) -> str:
    current = card.get("current_step") or {}
    if current.get("label"):
        return current["label"]
    return card.get("detail") or _state_words(card.get("state", ""))


def _state_words(state: str) -> str:
    return {
        "queued": "Queued", "planning": "Planning…",
        "running": "Working…", "verifying": "Checking it worked…",
        "retrying": "Trying again…", "repairing": "Fixing that…",
        "waiting_approval": "Waiting for your approval",
        "blocked": "Blocked, needs you", "paused": "Paused",
        "cancelling": "Stopping…", "done": "Done",
        "error": "Something went wrong", "denied": "Not allowed",
        "killed": "Stopped", "interrupted": "Interrupted",
        "unverified": "Done, but not verified",
    }.get(state, "Working…")


def _elapsed_words(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f}s"
    return f"{int(seconds // 60)}m {int(seconds % 60):02d}s"


def estimate_text_width(text: str, size: float) -> float:
    """Estimated rendered width in px for Segoe UI semibold.

    Per-character advance factors (fractions of ``size``),
    deliberately a touch wide for ordinary text so truncation
    errs on the side of fitting; consistent with the label
    pill's ~0.53*size/char estimate. Wide glyphs cost more,
    narrow glyphs and spaces less.
    """
    width = 0.0
    for char in str(text or ""):
        if char == " ":
            factor = 0.30
        elif char in "iljtfI.,:;!|'()[]{}":
            factor = 0.34
        elif char in "mwMW":
            factor = 0.88
        elif char == "…":
            factor = 0.80
        elif char.isupper() or char.isdigit():
            factor = 0.66
        else:
            factor = 0.56
        width += factor * size
    return width


def _truncate_to_width(text: str, max_width: float, size: float,
                       *, max_chars: int) -> str:
    """Truncate so estimated width fits ``max_width`` px and
    length stays within ``max_chars``; ellipsis marks the cut
    and is itself budgeted."""
    text = str(text or "")
    if len(text) <= max_chars and \
            estimate_text_width(text, size) <= max_width:
        return text
    budget = max_width - estimate_text_width("…", size)
    kept = ""
    for char in text:
        if len(kept) >= max_chars - 1 or \
                estimate_text_width(kept + char, size) > budget:
            break
        kept += char
    return kept.rstrip() + "…"


# ------------------------------------------------------------ PIL preview
def render_preview_png(commands: Sequence[dict], path: str, *,
                       width: int = 1280, height: int = 800,
                       origin: tuple = (0, 0),
                       background=(13, 18, 34)) -> str:
    """Execute draw commands with PIL (evidence/preview only)."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", (width, height), background + (255,))
    # Subtle backdrop grid so cursor motion is legible in evidence.
    base = ImageDraw.Draw(img)
    for gx in range(0, width, 80):
        base.line([(gx, 0), (gx, height)], fill=(24, 32, 56, 255))
    for gy in range(0, height, 80):
        base.line([(0, gy), (width, gy)], fill=(24, 32, 56, 255))
    try:
        fonts = {size: ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size)
            for size in (12, 13, 14, 15)}
        bold = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 14)
    except Exception:
        fonts = {}
        bold = ImageFont.load_default()
    ox, oy = origin
    for cmd in commands:
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        op = cmd.get("op")
        opacity = float(cmd.get("opacity", 1.0))
        if op == "round_rect":
            r = cmd["rect"]
            box = [r["x"] - ox, r["y"] - oy,
                   r["x"] - ox + r["w"], r["y"] - oy + r["h"]]
            fill = None
            if cmd.get("fill"):
                alpha = int(255 * float(
                    cmd.get("fill_opacity", opacity)))
                fill = _hex_rgb(cmd["fill"]) + (alpha,)
            outline = None
            if cmd.get("stroke"):
                outline = _hex_rgb(cmd["stroke"]) + (
                    int(255 * opacity),)
            draw.rounded_rectangle(
                box, radius=cmd.get("radius", 10), fill=fill,
                outline=outline,
                width=max(1, int(cmd.get("stroke_width", 1))))
        elif op in ("circle", "ring"):
            cx, cy = cmd["x"] - ox, cmd["y"] - oy
            rad = cmd["radius"]
            box = [cx - rad, cy - rad, cx + rad, cy + rad]
            if op == "circle":
                draw.ellipse(box, fill=_hex_rgb(cmd["fill"]) + (
                    int(255 * opacity),))
            else:
                draw.ellipse(box, outline=_hex_rgb(cmd["stroke"]) + (
                    int(255 * opacity),),
                    width=max(1, int(cmd.get("stroke_width", 2))))
        elif op == "cursor":
            scale = float(cmd.get("scale", 1.0))
            pts = [(cmd["x"] - ox + px * scale,
                    cmd["y"] - oy + py * scale)
                   for px, py in CURSOR_POLYGON]
            draw.polygon(pts, fill=_hex_rgb(cmd["fill"]) + (
                int(255 * opacity),),
                outline=(255, 255, 255, int(255 * opacity)), width=2)
        elif op == "orb":
            cx, cy, rad = cmd["x"] - ox, cmd["y"] - oy, cmd["radius"]
            for rr, alpha in ((rad, 70), (rad * 0.7, 130),
                              (rad * 0.42, 230)):
                draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                             fill=_hex_rgb(cmd["color"]) + (alpha,))
        elif op == "glyph":
            _draw_glyph(draw, cmd["x"] - ox, cmd["y"] - oy,
                        cmd.get("glyph"), _hex_rgb(cmd["color"])
                        + (int(255 * opacity),))
        elif op == "text":
            size = int(round(cmd.get("size", 13)))
            font = fonts.get(size) or bold
            anchor = {"lm": "lm", "rm": "rm"}.get(
                cmd.get("anchor", "lm"), "lm")
            draw.text((cmd["x"] - ox, cmd["y"] - oy), cmd["text"],
                      font=font, anchor=anchor,
                      fill=_hex_rgb(cmd["color"]) + (
                          int(255 * opacity),))
        img.alpha_composite(layer)
    img.convert("RGB").save(path)
    return path


def _draw_glyph(draw, x, y, glyph, color):
    if glyph == "check":
        draw.line([(x - 6, y), (x - 2, y + 5), (x + 7, y - 6)],
                  fill=color, width=3)
    elif glyph == "cross":
        draw.line([(x - 5, y - 5), (x + 5, y + 5)], fill=color, width=3)
        draw.line([(x - 5, y + 5), (x + 5, y - 5)], fill=color, width=3)
    elif glyph == "hand":
        draw.ellipse([x - 6, y - 6, x + 6, y + 6], outline=color,
                     width=2)
        draw.line([(x, y - 4), (x, y + 2)], fill=color, width=3)
        draw.point((x, y + 5), fill=color)
    elif glyph == "scroll":
        draw.line([(x, y - 7), (x, y + 7)], fill=color, width=3)
        draw.polygon([(x - 4, y - 4), (x + 4, y - 4), (x, y - 9)],
                     fill=color)
        draw.polygon([(x - 4, y + 4), (x + 4, y + 4), (x, y + 9)],
                     fill=color)
    elif glyph == "ibeam":
        draw.line([(x, y - 7), (x, y + 7)], fill=color, width=3)
        draw.line([(x - 4, y - 7), (x + 4, y - 7)], fill=color, width=2)
        draw.line([(x - 4, y + 7), (x + 4, y + 7)], fill=color, width=2)
    else:
        draw.ellipse([x - 4, y - 4, x + 4, y + 4], fill=color)
