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

import os
import sys
from pathlib import Path
from typing import List, Mapping, Optional, Sequence, Tuple

import hashlib
import math
import re
import threading
import unicodedata

from friday.overlay.geometry import Rect
from friday.secrets_text import contains_secret, redact as _redact


# draw_commands re-sanitises the same label every frame
# (pill sizing + pill text); cache the redacted result by
# input digest, never raw text, bounded.  A changed label
# is a different digest and is always re-redacted.
_DISPLAY_TEXT_CACHE: dict = {}
_DISPLAY_TEXT_CACHE_LOCK = threading.Lock()


def _display_text(value, limit=110):
    """Card text: secret-bearing wholesale-redacted, other
    secrets redacted, but ordinary long words keep wrapping
    (safe_text's opaque-token mask would eat them)."""
    if isinstance(value, str) and len(value) <= 2000 and \
            isinstance(limit, int) and \
            not isinstance(limit, bool):
        key = (hashlib.sha256(
            value.encode("utf-8", "surrogatepass")).digest(),
            limit)
        with _DISPLAY_TEXT_CACHE_LOCK:
            hit = _DISPLAY_TEXT_CACHE.get(key)
        if hit is not None:
            return hit
        result = _display_text_compute(value, limit)
        with _DISPLAY_TEXT_CACHE_LOCK:
            if len(_DISPLAY_TEXT_CACHE) >= 128:
                _DISPLAY_TEXT_CACHE.pop(
                    next(iter(_DISPLAY_TEXT_CACHE)), None)
            _DISPLAY_TEXT_CACHE[key] = result
        return result
    return _display_text_compute(value, limit)


def _display_text_compute(value, limit=110):
    text = unicodedata.normalize("NFKC", value[:2000]) \
        if isinstance(value, str) else ""
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) != "Cf")
    text = re.sub(
        r"(\*\*|__)(?=[A-Za-z])"
        r"|(?<![`])`(?=[A-Za-z])"
        r"|(?<=[A-Za-z])(\*\*|__)"
        r"|(?<=[A-Za-z])`(?![`])",
        "", text)
    text = re.sub(
        r"\b(pass[\s\-]+phrase|passphrase|pwd|mpin|upin)\b"
        r"(?:\s*(?:is|:|=)\s*\S+|\s+\S{4,})",
        r"\1 [redacted]", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(code|pin)\b\s*(?:is|:|=)\s*"
        r"(?:\d[ -]?){3,7}\d\b",
        r"\1 [redacted]", text, flags=re.IGNORECASE)
    if contains_secret(text):
        return "[redacted]"
    text = _redact(text)
    # PII shapes safe_text also masks: card text must not show
    # an email, a URL path/query, or a filesystem path.
    text = re.sub(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b",
                  "[email]", text)
    text = re.sub(r"\b(?:https?|ftp)://\S+", "[link]", text)
    text = re.sub(r"\b[A-Za-z]:\\[^\s\"']*", "[path]", text)
    text = re.sub(r"(?<![\w.])/(?:[\w.-]+/)+[\w.-]*",
                  "[path]", text)
    text = re.sub(r"\b(?:\d[ .,_:/-]?){9,18}\d\b",
                  "[number]", text)
    text = re.sub(r"\b(?:\d[ -]){3,7}\d\b", "[number]", text)
    text = re.sub(r"(?:\+\d{1,3}[ -]?)?\(\d{3,5}\)[ -]?\d{3,5}"
                  r"[ -]?\d{4}\b", "[number]", text)
    text = re.sub(r"\bwww\.[^\s'\"]+", "[link]", text,
                  flags=re.IGNORECASE)
    # Labelled identity PII: value never reaches the card.
    text = re.sub(
        r"\b(?P<label>date\s+of\s+birth|d\.?o\.?b\.?|"
        r"born\s+on|birth\s*date)\b\s*(?:[:\-]|\bis\b|\bwas\b)?\s*"
        r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
        r"|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}"
        r"|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|"
        r"oct|nov|dec)[a-z]*\.?\s+\d{4})",
        lambda m: m.group("label") + " [date]", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?P<label>(?:home|residential|postal|permanent|"
        r"current|mailing|billing|shipping)?\s*address)\b"
        r"\s*(?:[:\-]|\bis\b)\s*[^\n;]+",
        lambda m: m.group("label") + ": [address]", text,
        flags=re.IGNORECASE)
    text = re.sub(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
                  r"-[0-9a-fA-F]{4}-(?:[0-9a-fA-F]{12}\b|\[(?:number|id)\])",
                  "[id]", text)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
                  "[address]", text)
    text = re.sub(
        r"\b(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}\b",
        "[address]", text)
    # Labelled address/DOB without a colon is still PII.
    text = re.sub(
        r"\b(?P<label>(?:home|residential|postal|permanent|"
        r"current|mailing|billing|shipping)?\s*address)\b"
        r"\s+(?=\d)[^\n;]+",
        lambda m: m.group("label") + ": [address]", text,
        flags=re.IGNORECASE)
    text = re.sub(
        r"\bborn\s+(?:on\s+)?(?:\d{1,2}[/\-.]\d{1,2}"
        r"[/\-.]\d{2,4}|\d{1,2}\s+(?:jan|feb|mar|apr|may|"
        r"jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4})",
        "born [date]", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b",
                  "[id]", text)
    text = re.sub(r"\$\{[^}]+\}(?:/\S*)?", "[path]", text)
    text = re.sub(
        r"\b(?:[\w-]+\.)+(?:com|in|org|net|io|ai|co|dev|app|"
        r"edu|gov|info|me|tv|uk|us)(?:\.[\w-]+)?/\S*",
        "[link]", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:mailto|tel|sms|file):\S+", "[link]",
                  text, flags=re.IGNORECASE)
    if isinstance(limit, bool) or not isinstance(limit, int):
        limit = 110
    return text[:max(0, min(1000, limit))]


def _finite(value, default=None):
    try:
        if isinstance(value, bool) or \
                not isinstance(value, (int, float)) or \
                not math.isfinite(float(value)):
            return default
    except OverflowError:
        return default
    return float(value)


def _opacity(value):
    v = _finite(value, 1.0)
    return max(0.0, min(1.0, v))

CURSOR_POLYGON = [(0, 0), (0, 26), (7, 20), (11, 30), (15, 28),
                  (11, 18), (19, 18)]


def _hex_rgb(value: str):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def label_pill_rect(x: float, y: float, label: str,
                    bounds: Optional[Rect] = None) -> Rect:
    """Label pill beside the cursor, flipped at screen edges."""
    # Size from estimated rendered text width (with headroom
    # for GDI semibold metrics) + left padding + glyph slot.
    # The old per-char width under-measured and ellipsised
    # ordinary labels ("Opening Calcula...").
    label = _display_text(label, 90)
    x, y = _finite(x, 0.0), _finite(y, 0.0)
    width = min(380.0, 52.0 + estimate_text_width(label, 13.5)
                * 1.18)
    if bounds is not None:
        width = min(width, max(80.0, bounds.w - 12.0))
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
    if isinstance(progress_card, dict) and progress_card:
        commands.extend(progress_card_commands(progress_card, bounds))
    if not isinstance(frame, dict) or \
            frame.get("visible") is not True:
        return commands
    x, y = _finite(frame.get("x")), _finite(frame.get("y"))
    if x is None or y is None or abs(x) > 1_000_000 \
            or abs(y) > 1_000_000:
        return commands  # corrupt geometry is not a cursor
    color = frame.get("color", "#39d0ff")
    if not isinstance(color, str) or not re.fullmatch(
            r"#[0-9a-fA-F]{6}", color):
        color = "#39d0ff"
    opacity = _opacity(frame.get("opacity", 1.0))
    highlight = frame.get("highlight")
    if isinstance(highlight, dict) and all(
            _finite(highlight.get(k)) is not None
            for k in ("x", "y", "w", "h")) and (
            0 < highlight["w"] <= 1_000_000
            and 0 < highlight["h"] <= 1_000_000
            and abs(float(highlight["x"])) <= 1_000_000
            and abs(float(highlight["y"])) <= 1_000_000):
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
            if box.w <= 0 or box.h <= 0:
                box = None
        if box is not None:
            commands.append({
                "op": "round_rect", "rect": box.to_dict(),
                "radius": 10, "stroke": color,
                "stroke_width": 2.5, "fill": color,
                "fill_opacity": 0.10 * opacity,
                "opacity": 0.95 * opacity})
    _trail = frame.get("trail")
    for point in list(_trail)[:32] \
            if isinstance(_trail, (list, tuple)) else []:
        if not isinstance(point, dict) or _finite(
                point.get("x")) is None or _finite(
                point.get("y")) is None or abs(
                float(point["x"])) > 1_000_000 or abs(
                float(point["y"])) > 1_000_000:
            continue
        commands.append({
            "op": "circle", "x": point["x"], "y": point["y"],
            "radius": max(0.0, min(64.0, _finite(
                point.get("radius"), 3.0))),
            "fill": color,
            "opacity": _opacity(point.get("opacity")) * opacity})
    pulse = frame.get("pulse")
    if isinstance(pulse, dict) and _finite(pulse.get("radius")):
        commands.append({
            "op": "ring", "x": x, "y": y,
            "radius": max(0.0, min(128.0, pulse["radius"])),
            "stroke": color, "stroke_width": 3,
            "opacity": _opacity(pulse.get("opacity"))})
    # Glow: three soft discs under the glyph (cheap, no blur pass).
    if reduced_motion is not True:
        for radius, alpha in ((30, 0.10), (20, 0.16), (12, 0.24)):
            commands.append({
                "op": "circle", "x": x + 7, "y": y + 12,
                "radius": radius, "fill": color,
                "opacity": alpha * opacity})
    scale = max(0.1, min(4.0, _finite(frame.get("scale"), 1.0)))
    commands.append({
        "op": "cursor", "x": x, "y": y, "scale": scale,
        "angle_deg": _finite(frame.get("angle_deg"), -35.0),
        "fill": color, "stroke": "#ffffff", "stroke_width": 1.6,
        "glyph": frame.get("glyph")
        if frame.get("glyph") in ("arrow", "check", "cross",
                                  "hand", "scroll", "pencil",
                                  "ibeam", "hourglass", "key")
        else "arrow",
        "opacity": opacity})
    # Numbered candidate badges (disambiguation choices).
    _badges = frame.get("badges")
    _badge_list = list(_badges)[:24] \
        if isinstance(_badges, (list, tuple)) else []
    _nums = [b.get("number") for b in _badge_list
             if isinstance(b, dict)]
    _dup_nums = {n for n in _nums if _nums.count(n) > 1}
    for badge in _badge_list:
        if isinstance(badge, dict) and \
                badge.get("number") in _dup_nums:
            continue  # duplicate badge identity is ambiguous
        if not isinstance(badge, dict):
            continue
        bx, by = _finite(badge.get("x")), _finite(badge.get("y"))
        if bx is None or by is None or abs(bx) > 1_000_000 \
                or abs(by) > 1_000_000:
            continue
        commands.append({
            "op": "circle", "x": bx, "y": by, "radius": 13,
            "fill": "#10162b", "opacity": 0.94 * opacity,
            "stroke": color, "stroke_width": 1.6})
        _num = badge.get("number")
        commands.append({
            "op": "text", "x": bx, "y": by,
            "text": str(_num) if isinstance(_num, int)
            and not isinstance(_num, bool)
            and 0 < _num <= 99 else "?",
            "color": "#eef1ff",
            "size": 13, "anchor": "mm", "opacity": opacity})
    label = _display_text(frame.get("label") or "", 90)
    if label:
        pill = label_pill_rect(x, y, label, bounds)
        commands.append({
            "op": "round_rect", "rect": pill.to_dict(), "radius": 17,
            "fill": "#10162b", "fill_opacity": 0.92 * opacity,
            "stroke": color, "stroke_width": 1.2,
            "opacity": opacity})
        commands.append({
            "op": "text", "x": pill.x + 16, "y": pill.y + pill.h / 2,
            # Text must end before the state glyph (pill.w-16):
            # long labels ellipsise instead of running under the
            # glyph or past the pill edge.
            "text": _truncate_to_width(
                label, pill.w - 16 - 28, 13.5, max_chars=64),
            "color": "#eef1ff", "size": 13.5,
            "anchor": "lm", "opacity": opacity,
            "max_width": max(24.0, pill.w - 44.0)})
        commands.append({
            "op": "glyph", "x": pill.x + pill.w - 16,
            "y": pill.y + pill.h / 2,
            "glyph": frame.get("glyph")
            if frame.get("glyph") in ("arrow", "check", "cross",
                                      "hand", "scroll", "pencil",
                                      "ibeam", "hourglass", "key")
            else "arrow",
            "color": color, "opacity": opacity})
    return commands


def _wrap_to_width(text: str, max_width: float, size: float,
                   *, max_lines: int = 2,
                   max_chars: int = 96,
                   first_width: Optional[float] = None) -> List[str]:
    """Word-wrap ``text`` to ``max_width`` px (estimated), at most
    ``max_lines`` lines; the last line ellipsises whatever did not
    fit.  A single over-long word is hard-split by width, never
    allowed to run past the card edge."""
    text = text[:2000] if isinstance(text, str) else ""
    if isinstance(max_lines, bool) or not isinstance(
            max_lines, (int, float)) or max_lines < 1:
        max_lines = 2
    max_lines = min(10, int(max_lines))
    words = text.split()
    if not words:
        return [""]
    lines: List[str] = []
    current = ""

    def _line_width() -> float:
        if first_width is not None and not lines:
            return first_width
        return max_width

    for word in words:
        # Hard-split a word wider than a whole line.
        while estimate_text_width(word, size) > _line_width() and \
                len(word) > 1:
            room = _line_width() - (
                estimate_text_width(current + " ", size)
                if current else 0.0)
            if room < estimate_text_width("W", size):
                if current:
                    lines.append(current)
                    current = ""
                room = _line_width()
            kept = ""
            for char in word:
                if estimate_text_width(kept + char, size) > room:
                    break
                kept += char
            if not kept:
                kept = word[:1]
            current = (current + " " + kept).strip()
            word = word[len(kept):]
            if word:
                lines.append(current)
                current = ""
        candidate = (current + " " + word).strip() if word else current
        if current and estimate_text_width(candidate, size) > \
                _line_width():
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    if len(lines) <= max_lines and \
            sum(len(line) for line in lines) <= max_chars:
        return lines
    kept = lines[:max_lines]
    # Rebuild the tail from everything past the kept lines so the
    # ellipsis line carries as much real text as fits.  Prefix
    # removal (not word counting) also handles a hard-split
    # over-long word, whose fragments are one original word.
    prefix = " ".join(kept[:-1])
    original = " ".join(words)
    if prefix and original.startswith(prefix):
        tail = original[len(prefix):].lstrip()
    elif not prefix:
        tail = original
    else:
        tail = " ".join(lines[max_lines - 1:])
    kept[-1] = _truncate_to_width(
        tail, first_width if (first_width is not None
                              and len(kept) == 1) else max_width,
        size,
        max_chars=max(8, max_chars - sum(
            len(line) for line in kept[:-1])))
    return kept


def progress_card_commands(card: dict,
                           bounds: Optional[Rect] = None) -> List[dict]:
    """Compact desktop progress card: goal, current step, honest
    step dots (only when a real plan exists), elapsed, state.

    The card always fits inside ``bounds`` (the monitor work area
    the caller resolved): width/height clamp to the work area
    minus margins, goal/subtitle wrap to two lines and ellipsise
    beyond that, step dots shrink their spacing instead of
    running under the step count, and every text command carries
    ``max_width`` so the GDI renderer can ellipsise with real
    font metrics instead of trusting the estimate here."""
    margin = 18.0
    width = 360.0
    if bounds is not None and (bounds.w <= 0 or bounds.h <= 0):
        bounds = None
    if bounds is not None:
        width = min(width, max(120.0, bounds.w - 2 * margin))
        width = min(width, bounds.w) if bounds.w > 0 else width
    # Text starts after the orb (x+62) and must end inside the
    # card's right padding; the goal's first line also shares its
    # row with the right-anchored elapsed label.
    text_width = max(40.0, width - 62 - 18)
    elapsed = _finite(card.get("elapsed_s"))
    elapsed_text = (_elapsed_words(elapsed)
                    if elapsed is not None and elapsed >= 0 else None)
    goal_first_width = text_width
    if elapsed_text:
        goal_first_width = max(
            40.0, text_width
            - estimate_text_width(elapsed_text, 12) - 10)
    # First goal line shares its row with the elapsed label;
    # the second line may use the full text width.
    goal_lines = _wrap_to_width(
        _display_text(card.get("goal", "Task")),
        text_width, 14.5,
        max_lines=2, max_chars=80,
        first_width=goal_first_width)
    sub_lines = _wrap_to_width(
        _card_subtitle(card), text_width, 12.5,
        max_lines=2, max_chars=80)
    # Height from real line counts: goal lines, subtitle lines,
    # then the dots/state row.  Clamped to the work area; when
    # the work area is too short, lines drop from the subtitle
    # first, then the goal, rather than clipping off-screen.
    def _height(goal_n: int, sub_n: int) -> float:
        return 34.0 + goal_n * 19.0 + sub_n * 17.0 + 34.0
    height = _height(len(goal_lines), len(sub_lines))
    if bounds is not None:
        max_height = max(64.0, bounds.h - 2 * margin)
        max_height = min(max_height, bounds.h) \
            if bounds.h > 0 else max_height
        while height > max_height and len(sub_lines) > 1:
            sub_lines = sub_lines[:1]
            sub_lines[0] = _truncate_to_width(
                _card_subtitle(card), text_width, 12.5,
                max_chars=40)
            height = _height(len(goal_lines), len(sub_lines))
        while height > max_height and len(goal_lines) > 1:
            goal_lines = goal_lines[:1]
            goal_lines[0] = _truncate_to_width(
                _display_text(card.get("goal", "Task")),
                goal_first_width, 14.5,
                max_chars=32)
            height = _height(len(goal_lines), len(sub_lines))
        height = min(height, max_height)
    if bounds is not None:
        x = bounds.right - width - margin
        y = bounds.bottom - height - margin
        # A work area narrower/shorter than the margins still
        # contains the whole card (never past the right edge).
        x = max(bounds.x, min(x, bounds.right - width))
        y = max(bounds.y, min(y, bounds.bottom - height))
    else:
        x, y = margin, margin
    rect = Rect(x, y, width, height)
    state = card.get("state", "running")
    if state not in ("queued", "planning", "running", "verifying",
                     "retrying", "repairing", "waiting_approval",
                     "blocked", "paused", "cancelling", "done",
                     "error", "denied", "killed", "interrupted",
                     "unverified"):
        state = "unverified"  # corrupt state is not "working"
    accent = {"done": "#2ee6a8", "error": "#ff6473",
              "waiting_approval": "#ffb454", "blocked": "#ffb454",
              "paused": "#ffb454"}.get(state, "#39d0ff")
    commands = [{
        "op": "round_rect", "rect": rect.to_dict(), "radius": 18,
        "fill": "#10162b", "fill_opacity": 0.94,
        "stroke": accent, "stroke_width": 1.4, "opacity": 1.0},
        {"op": "orb", "x": x + 34, "y": y + 36, "radius": 17,
         "color": accent, "state": state},
    ]
    line_y = y + 24
    for i, line in enumerate(goal_lines):
        commands.append({
            "op": "text", "x": x + 62, "y": line_y,
            "text": line, "color": "#eef1ff", "size": 14.5,
            "anchor": "lm",
            "max_width": goal_first_width if i == 0
            else text_width})
        line_y += 19
    line_y += 5
    for line in sub_lines:
        commands.append({
            "op": "text", "x": x + 62, "y": line_y,
            "text": line, "color": "#93a0c2", "size": 12.5,
            "anchor": "lm", "max_width": text_width})
        line_y += 17
    total = card.get("steps_total")
    _done_raw = card.get("steps_done")
    if isinstance(total, int) and not isinstance(total, bool) \
            and 0 < total <= 100000 and isinstance(_done_raw, int) \
            and not isinstance(_done_raw, bool) \
            and 0 <= _done_raw <= total:
        _done = card.get("steps_done")
        done = _done
        count_text = f"{done}/{total} steps"
        count_width = estimate_text_width(count_text, 12)
        dots_left = x + 24
        dots_right = x + width - 18 - count_width - 12
        # Dots fit the space left of the count: spacing shrinks,
        # and beyond ~24 steps a window of dots around the
        # current position is shown instead of a solid bar.
        shown = min(total, 24)
        if shown > 1 and dots_right > dots_left:
            spacing = min(14.0, (dots_right - dots_left)
                          / (shown - 1)) if shown > 1 else 14.0
            while shown > 1 and spacing < 7.0:
                shown -= 1
                spacing = min(14.0, (dots_right - dots_left)
                              / (shown - 1)) if shown > 1 else 14.0
        else:
            spacing = 14.0
        # Window start: keep the done/current boundary visible.
        start = 0
        if total > shown:
            start = max(0, min(done - shown // 2, total - shown))
        for i in range(shown):
            cx = dots_left + i * spacing
            if cx > dots_right and shown > 1:
                break
            commands.append({
                "op": "circle", "x": cx, "y": y + height - 24,
                "radius": 4.5,
                "fill": accent if start + i < done else "#2a3352",
                "opacity": 1.0})
        commands.append({
            "op": "text", "x": x + width - 18, "y": y + height - 24,
            "text": count_text, "color": "#93a0c2",
            "size": 12, "anchor": "rm",
            "max_width": max(24.0, width - 42)})
    else:
        # No declared plan: indeterminate activity, never a fake %.
        commands.append({
            "op": "text", "x": x + 24, "y": y + height - 24,
            "text": _truncate_to_width(
                _state_words(state), max(40.0, width - 42), 12.5,
                max_chars=40),
            "color": accent, "size": 12.5, "anchor": "lm",
            "max_width": max(40.0, width - 42)})
    if elapsed_text is not None:
        commands.append({
            "op": "text", "x": x + width - 18, "y": y + 24,
            "text": elapsed_text,
            "color": "#93a0c2", "size": 12, "anchor": "rm",
            "max_width": max(24.0, width - 80)})
    return commands


def _card_subtitle(card: dict) -> str:
    current = card.get("current_step") or {}
    if isinstance(current, dict) and current.get("label"):
        return _display_text(current["label"], 90)
    return _display_text(card.get("detail"), 120) or \
        _state_words(card.get("state", ""))


def _state_words(state: str) -> str:
    if not isinstance(state, str):
        state = ""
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
    }.get(state, "Unknown")


def _elapsed_words(seconds: float) -> str:
    seconds = int(max(0.0, min(7 * 86400.0, seconds))) \
        if _finite(seconds) is not None else 0
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m {int(seconds % 60):02d}s"
    return f"{int(seconds // 3600)}h {int(seconds % 3600 // 60):02d}m"


def estimate_text_width(text: str, size: float) -> float:
    """Estimated rendered width in px for Segoe UI semibold.

    Per-character advance factors (fractions of ``size``),
    deliberately a touch wide for ordinary text so truncation
    errs on the side of fitting; consistent with the label
    pill's ~0.53*size/char estimate. Wide glyphs cost more,
    narrow glyphs and spaces less.
    """
    size = _finite(size, 13.0)
    size = max(1.0, min(200.0, size))
    width = 0.0
    for char in str(text or "")[:2000]:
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
    if isinstance(max_chars, bool) or not isinstance(
            max_chars, int) or max_chars <= 0:
        return ""
    if not isinstance(max_width, (int, float)) or \
            isinstance(max_width, bool) or max_width <= 0:
        return ""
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
def _preview_font_candidates(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
) -> List[Tuple[str, str]]:
    """(regular, bold) font-file candidates for this platform.

    The preview must render at the requested sizes on the
    machine it runs on -- notably Windows, where the Linux
    DejaVu path does not exist and a bare ``load_default()``
    silently shrinks every label to one small size.  Candidates
    are built with the target platform's separator so the
    Windows list is correct (and testable) from any host.
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    if platform.startswith("win"):
        windir = (environ.get("WINDIR")
                  or environ.get("SystemRoot") or r"C:\Windows")
        fonts = windir.rstrip("\\/") + "\\Fonts\\"
        pairs = [("segoeui.ttf", "segoeuib.ttf"),
                 ("arial.ttf", "arialbd.ttf"),
                 ("calibri.ttf", "calibrib.ttf"),
                 ("tahoma.ttf", "tahomabd.ttf")]
        return [(fonts + regular, fonts + bold)
                for regular, bold in pairs]
    if platform == "darwin":
        return [
            ("/System/Library/Fonts/Supplemental/Arial.ttf",
             "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
            ("/Library/Fonts/Arial.ttf",
             "/Library/Fonts/Arial Bold.ttf"),
        ]
    return [
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/liberation/"
         "LiberationSans-Regular.ttf",
         "/usr/share/fonts/truetype/liberation/"
         "LiberationSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
         "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ]


def _load_preview_fonts(image_font, sizes=(12, 13, 14, 15)):
    """Sized fonts for the preview, best available on this OS.

    Falls back to PIL's bundled default *at each requested
    size* (never one small size for every label) when no
    system font loads.
    """
    for regular, bold_path in _preview_font_candidates():
        try:
            fonts = {size: image_font.truetype(regular, size)
                     for size in sizes}
        except Exception:
            continue
        try:
            bold = image_font.truetype(bold_path, 14)
        except Exception:
            bold = fonts.get(14) or next(iter(fonts.values()))
        return fonts, bold
    fonts = {}
    for size in sizes:
        try:
            fonts[size] = image_font.load_default(size)
        except TypeError:
            # Pillow < 10.1: load_default() takes no size.
            fonts[size] = image_font.load_default()
    return fonts, fonts.get(14) or next(iter(fonts.values()))


def render_preview_png(commands: Sequence[dict], path: str, *,
                       width: int = 1280, height: int = 800,
                       origin: tuple = (0, 0),
                       background=(13, 18, 34)) -> str:
    """Execute draw commands with PIL (evidence/preview only)."""
    from PIL import Image, ImageDraw, ImageFont
    if isinstance(width, bool) or isinstance(height, bool) or \
            not isinstance(width, int) or not isinstance(height, int) \
            or not 1 <= width <= 4096 or not 1 <= height <= 4096:
        raise ValueError("preview size outside 1..4096")
    if not isinstance(commands, (list, tuple)):
        raise ValueError("commands must be a list of draw commands")
    commands = [c for c in commands[:512] if isinstance(c, dict)]
    img = Image.new("RGBA", (width, height), background + (255,))
    # Subtle backdrop grid so cursor motion is legible in evidence.
    base = ImageDraw.Draw(img)
    for gx in range(0, width, 80):
        base.line([(gx, 0), (gx, height)], fill=(24, 32, 56, 255))
    for gy in range(0, height, 80):
        base.line([(0, gy), (width, gy)], fill=(24, 32, 56, 255))
    fonts, bold = _load_preview_fonts(ImageFont)
    ox, oy = origin
    for cmd in commands:
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        op = cmd.get("op")
        opacity = _opacity(cmd.get("opacity", 1.0))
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
    parent = Path(path).parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True)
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
    elif glyph == "pencil":
        draw.line([(x - 6, y + 6), (x + 4, y - 4)], fill=color,
                  width=3)
        draw.polygon([(x + 4, y - 4), (x + 7, y - 7),
                      (x + 7, y - 1)], fill=color)
        draw.line([(x - 7, y + 7), (x - 3, y + 7)], fill=color,
                  width=2)
    elif glyph == "ibeam":
        draw.line([(x, y - 7), (x, y + 7)], fill=color, width=3)
        draw.line([(x - 4, y - 7), (x + 4, y - 7)], fill=color, width=2)
        draw.line([(x - 4, y + 7), (x + 4, y + 7)], fill=color, width=2)
    elif glyph == "hourglass":
        draw.line([(x - 5, y - 7), (x + 5, y - 7)], fill=color, width=2)
        draw.line([(x - 5, y + 7), (x + 5, y + 7)], fill=color, width=2)
        draw.line([(x - 5, y - 7), (x + 5, y + 7)], fill=color, width=2)
        draw.line([(x + 5, y - 7), (x - 5, y + 7)], fill=color, width=2)
    elif glyph == "key":
        draw.ellipse([x - 7, y - 4, x - 1, y + 2], outline=color,
                     width=2)
        draw.line([(x - 1, y - 1), (x + 7, y - 1)], fill=color, width=3)
        draw.line([(x + 4, y - 1), (x + 4, y + 3)], fill=color, width=2)
        draw.line([(x + 7, y - 1), (x + 7, y + 3)], fill=color, width=2)
    elif glyph == "arrow":
        draw.polygon([(x - 4, y - 7), (x + 6, y + 2), (x + 1, y + 2),
                      (x + 3, y + 7), (x, y + 7), (x - 2, y + 2),
                      (x - 4, y + 5)], fill=color)
    else:
        draw.ellipse([x - 4, y - 4, x + 4, y + 4], fill=color)
