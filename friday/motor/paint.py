"""Paint routine: text command -> drawing -> saved PNG -> pixels.

"Open Paint and draw a house and a smiley, write JARVIS, save
as house.png" is a deterministic routine, not a planner goal:

1. Parse the command (subject, text, colours, save path).
2. Discover the real Paint window's controls by accessible
   name: canvas, pencil/brush, colour swatches, size, text
   tool. Missing/ambiguous controls are a refusal with the
   discovered names attached -- never blind coordinates.
   (agent-desktop capture-proof discipline, Apache-2.0
   mechanism: act only on what this observation proved.)
3. Select tool/colour/size per style group, draw every stroke
   as a held-button path mapped onto the observed canvas rect,
   re-observing the canvas between style groups (correction
   hook: if the window moved, remaining strokes remap).
4. Text via Paint's text tool (drag a box, type) when found,
   else vector text strokes -- recorded either way.
5. Save (Ctrl+S, type path, Enter; never overwrite: a taken
   name gets a timestamp suffix), then verify the PNG pixels:
   ink coverage, colour presence, ink bounding box. A saved
   blank canvas is a failure, not a success with a filename.

The simulated surface rasterises strokes with Pillow so the
whole routine -- parse, discover, select, draw, save, verify
-- runs end-to-end in the VM. It is labelled simulated in
every result; only the PC run proves real Paint.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from friday.motor.drawing import COLORS, drawing_plan, style
from friday.motor.executor import (
    MotorExecutor, RecordingBackend, explicit_failure)
from friday.motor.plan import (
    AbortToken, MotorPlan, MotorRefusal, MotorStep, Stroke,
    stroke_step)
from friday.motor.settle import element_signature, settle_poll
from friday.overlay.geometry import Rect

_SUBJECTS = ("house and smiley", "house+smiley", "smiley face",
             "house", "smiley", "star", "heart", "circle",
             "rectangle", "triangle", "face", "sun", "cloud",
             "tree", "flower", "butterfly", "boat", "fish")


@dataclass
class PaintCommand:
    subject: str = "house and smiley"
    text: str = ""
    color: str = ""           # "" = subject default colours
    subject_colors: dict = field(default_factory=dict)
    save_path: str = ""          # "" -> default Pictures path
    tool: str = "pencil"
    size_px: float = 4.0
    raw: str = ""

    def to_dict(self) -> dict:
        return dict(vars(self))

    @classmethod
    def from_dict(cls, data: dict) -> "PaintCommand":
        cmd = cls()
        if not isinstance(data, dict):
            return cmd
        for k, v in list(data.items())[:32]:
            if hasattr(cmd, k):
                setattr(cmd, k, v)
        return cmd


def match_paint_command(text: str) -> Optional[PaintCommand]:
    """Parse a Paint drawing command, or None. Anchored on
    paint/draw so ordinary chat never triggers a drawing."""
    raw = " ".join(str(text or "").strip().split()).rstrip(".!")
    low = raw.lower()
    if re.search(r"\b(?:don'?t|do not|never)\b", low):
        return None
    has_paint = bool(re.search(
        r"\b(?:ms\s*)?paint\b", low))
    draw = re.search(
        r"\bdraw\s+(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?P<what>.+)$",
        low)
    if not has_paint and not draw:
        return None
    subject = ""
    haystack = draw.group("what") if draw else low
    # Hinglish subject names map to the same drawings:
    # "laal ghar banao" is a red house, not an unknown subject.
    _hi_subjects = {"ghar": "house", "taara": "star",
                    "tara": "star", "dil": "heart",
                    "gol": "circle", "gola": "circle",
                    "vritt": "circle",
                    "chaukor": "rectangle",
                    "trikon": "triangle",
                    "suraj": "sun", "sooraj": "sun",
                    "baadal": "cloud", "badal": "cloud",
                    "muskaan": "smiley", "chehra": "smiley",
                    "ped": "tree", "phool": "flower",
                    "gulab": "flower", "titli": "butterfly",
                    "naav": "boat", "machli": "fish",
                    "machhli": "fish"}
    # Collect every known subject in order of appearance, so a
    # compound ("suraj aur baadal banao", "ghar aur taara")
    # draws both instead of silently keeping only the first.
    _found = []
    for _hi, _en in _hi_subjects.items():
        _m = re.search(r"\b" + _hi + r"\b", low)
        if _m:
            _found.append((_m.start(), _en))
    for cand in _SUBJECTS:
        if cand in ("house and smiley", "house+smiley"):
            continue
        pat = r"\b" + re.escape(cand) + r"s?\b"
        _m = re.search(pat, haystack) or (
            re.search(pat, low) if has_paint else None)
        if _m:
            _en = ("smiley" if cand in ("smiley face", "face")
                   else cand)
            _found.append((_m.start(), _en))
    _found.sort()
    _subjects = []
    for _pos, _en in _found:
        if _en not in _subjects:
            _subjects.append(_en)
    if re.search(r"\bhouse\b", haystack) \
            and re.search(r"\bsmiley\b", haystack) \
            and len(_subjects) == 2:
        subject = "house and smiley"
    elif _subjects:
        # Compound with an unknown part ("suraj aur rocket
        # banao") must fall through, never drop the unknown.
        # Text/write/save clauses carry their own words, so
        # strip those clauses and judge only the drawing
        # phrase: "..., HELLO likh do" is text, while
        # "suraj aur rocket, HELLO likho" still falls through.
        _judge = re.sub(
            r"(?:,|\band\b|\baur\b)\s*[a-z0-9 !?-]{1,40}?"
            r"\s+(?:likho|likh\s+do|likhna)\b", "", low)
        _judge = re.sub(
            r"\b(?:write|type|add\s+text)\b.*$", "", _judge)
        _judge = re.sub(r"\bsave\b.*$", "", _judge)
        # Any compound size: a triple with an unknown part
        # ("suraj aur baadal aur rocket") falls through like
        # the two-part unknown compound, never drops it.
        if re.search(r"\b(?:aur|and)\b", _judge):
            _chunks = re.split(r"\b(?:aur|and)\b", _judge)
            _known_words = set(_hi_subjects) | set(_SUBJECTS) | {
                "paint", "me", "mein", "banao", "bana", "do",
                "open", "launch", "start", "ms", "kholo",
                "khol", "please", "aur", "and",
                "draw", "a", "an", "the", "ek", "in", "on",
                "using", "with", "laal", "lal", "neela",
                "nila", "neeli", "nili", "hara", "hari",
                "peela", "peeli", "pila", "pili", "gulabi",
                "narangi", "baingani", "kaala", "kala",
                "kaali", "kali", "safed", "bhoora", "bhoori",
                "red", "blue", "green", "yellow", "pink",
                "orange", "purple", "black", "white", "brown",
                "gray", "save", "karo", "likho", "write"}
            _unknown = [
                w for chunk in _chunks
                for w in re.findall(r"[a-z]+", chunk)
                if w not in _known_words]
            if _unknown:
                return None
        if len(_subjects) > 3:
            # Drawing plan composes at most three subjects;
            # a fourth known subject must not silently drop.
            return None
        subject = " and ".join(_subjects[:3])
    if not subject:
        return None
    if not has_paint and not re.search(
            r"\b(?:in|on|using)\s+(?:ms\s*)?paint\b", low) \
            and not low.startswith("draw"):
        return None
    cmd = PaintCommand(subject=subject, raw=raw)
    # Per-part colours in a compound: the colour word right
    # before each subject names that part's colour ("lal
    # phool aur hara ped", "red flower and green tree").
    _all_colors = {"laal": "red", "lal": "red",
                   "neela": "blue", "nila": "blue",
                   "neeli": "blue", "nili": "blue",
                   "hara": "green", "hari": "green",
                   "peela": "yellow", "peeli": "yellow",
                   "pila": "yellow", "pili": "yellow",
                   "gulabi": "pink",
                   "narangi": "orange", "baingani": "purple",
                   "kaala": "black", "kala": "black",
                   "kaali": "black", "kali": "black",
                   "safed": "white", "bhoora": "brown",
                   "bhoori": "brown",
                   "red": "red", "blue": "blue",
                   "green": "green", "yellow": "yellow",
                   "pink": "pink", "orange": "orange",
                   "purple": "purple", "black": "black",
                   "white": "white", "brown": "brown",
                   "gray": "gray", "grey": "gray"}
    _variants = {}
    for _hi, _en in _hi_subjects.items():
        _variants.setdefault(_en, []).append(_hi)
    for _en in _SUBJECTS:
        _variants.setdefault(_en, []).append(_en)
    _part_colors = {}
    for _en in _subjects:
        for _var in _variants.get(_en, []):
            _cm2 = re.search(
                r"\b(" + "|".join(_all_colors) + r")\s+"
                + re.escape(_var) + r"s?\b", low)
            if _cm2:
                _part_colors[_en] = _all_colors[_cm2.group(1)]
                break
    if len(_subjects) > 1 and _part_colors:
        cmd.subject_colors = _part_colors
    _hi_colors = {"laal": "red", "lal": "red", "neela": "blue",
                  "nila": "blue", "hara": "green",
                  "peela": "yellow", "pila": "yellow",
                  "gulabi": "pink", "narangi": "orange",
                  "baingani": "purple", "kaala": "black",
                  "kala": "black", "safed": "white",
                  "bhoora": "brown", "grey": "gray"}
    if not cmd.subject_colors:
        for _word, _color in _hi_colors.items():
            if re.search(r"\b" + _word + r"\b", low):
                cmd.color = _color
                break
    if not cmd.color and not cmd.subject_colors:
        _cm = re.search(
            r"\b(red|blue|green|yellow|pink|orange|purple|"
            r"black|white|brown|gray)\s+(?:house|star|heart|"
            r"circle|rectangle|triangle|smiley|ghar|taara|dil|"
            r"gol|gola|suraj|baadal|sun|cloud|ped|phool|"
            r"tree|flower|butterfly|boat|fish|titli|naav|"
            r"machli)\b", low)
        if _cm:
            cmd.color = _cm.group(1)
    # write/type "TEXT" | write TEXT (until save/and save)
    m = re.search(
        r"\b(?:write|type|add text|text)\s+[\"'](?P<t>[^\"']+)[\"']",
        raw, re.IGNORECASE)
    if not m:
        m = re.search(
            r"\bwrite\s+(?P<t>[A-Za-z0-9 !?-]{1,40}?)(?:,?\s+and\s+"
            r"save\b|,?\s+save\b|,|$)", raw, re.IGNORECASE)
    if not m:
        # Hinglish text verb: "..., HELLO likho" / "STREAM E likh do".
        # Anchored on a comma/conjunction so the drawing subject
        # phrase itself is never captured as the text.
        m = re.search(
            r"(?:,|\band\b|\baur\b)\s*(?P<t>[A-Za-z0-9 !?-]{1,40}?)"
            r"\s+(?:likho|likh\s+do|likhna)\b", raw, re.IGNORECASE)
    if m:
        cmd.text = m.group("t").strip()
    # Quoted path first: real save folders contain spaces
    # (C:\Users\First Last\..., "...\for wind\..."), and an
    # unquoted [^\s]+ capture silently truncates or drops
    # such a path, sending the drawing to the default
    # Pictures folder instead of where it was asked for.
    m = re.search(
        r"\bsave(?:\s+it)?\s+as\s+\"(?P<p>[^\"]+\.png)\"",
        raw, re.IGNORECASE)
    if not m:
        m = re.search(
            r"\bsave(?:\s+it)?\s+as\s+'(?P<p>[^']+\.png)'",
            raw, re.IGNORECASE)
    if not m:
        # Unquoted path running to the end of the command may
        # contain spaces; only trust it when it is path-like
        # (has a separator) so trailing prose is not eaten.
        m = re.search(
            r"\bsave(?:\s+it)?\s+as\s+(?P<p>\S*[\\/].+\.png)$",
            raw, re.IGNORECASE)
    if not m:
        m = re.search(
            r"\bsave(?:\s+it)?\s+as\s+(?P<p>[^\s\"']+\.png)",
            raw, re.IGNORECASE)
    if m:
        cmd.save_path = m.group("p").strip()
    if not cmd.save_path and re.search(r"\bsave\b", low):
        # "save karo desktop pe" / "desktop par save karo" /
        # "save it on the desktop": folder named, file name
        # derived from the subject (unique_path never
        # overwrites at run time).
        _folder = re.search(
            r"\b(desktop|pictures|documents|downloads)\b",
            low)
        if _folder:
            cmd.save_path = str(
                Path.home() / _folder.group(1).title()
                / f"jarvis-{subject.replace(' ', '-')}.png")
    if "brush" in low:
        cmd.tool = "brush"
    m = re.search(r"\b(?:size|thickness)\s*(\d{1,2})\b", low)
    if m:
        cmd.size_px = max(1.0, min(24.0, float(m.group(1))))
    return cmd


def default_save_path(subject: str) -> Path:
    name = re.sub(r"[^a-z0-9]+", "-",
                  subject.lower()).strip("-") or "drawing"
    return Path.home() / "Pictures" / f"jarvis-{name}.png"


def unique_path(path: Path) -> Path:
    """Never overwrite an existing drawing: suffix instead."""
    path = Path(path).expanduser()
    if path.suffix.lower() != ".png":
        path = path.with_suffix(".png")
    if not path.exists():
        return path
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.stem}-{stamp}{path.suffix}")
    n = 2
    while candidate.exists() and n <= 1000:
        candidate = path.with_name(
            f"{path.stem}-{stamp}-{n}{path.suffix}")
        n += 1
    if candidate.exists():
        # Suffix space exhausted: returning the existing file
        # would overwrite a drawing, breaking the contract.
        raise FileExistsError(
            "no unused save path available; refusing to "
            "overwrite an existing drawing")
    return candidate


# ------------------------------------------------------------ discovery
@dataclass
class PaintElement:
    name: str
    role: str = ""
    bounds: Optional[Rect] = None
    enabled: bool = True
    # UIA Value pattern text (slider/edit read-back); "" when
    # the control exposes none. Passwords are never read.
    value: str = ""


@dataclass
class PaintDiscovery:
    canvas: Optional[Rect]
    tools: Dict[str, PaintElement] = field(default_factory=dict)
    colors: Dict[str, PaintElement] = field(default_factory=dict)
    sizes: List[PaintElement] = field(default_factory=list)
    names_seen: List[str] = field(default_factory=list)

    def summary(self) -> dict:
        from friday.secrets_text import redact
        def _name(value):
            return redact(value[:200])[:200] \
                if isinstance(value, str) else ""
        return {"canvas": self.canvas.to_dict()
                if isinstance(self.canvas, Rect) else None,
                "tools": sorted(self.tools),
                "colors": sorted(self.colors),
                "sizes": [_name(s.name) for s in self.sizes[:80]],
                "names_seen": [_name(n)
                               for n in self.names_seen[:80]]}


_TOOL_ALIASES = {
    "pencil": ("pencil",),
    "brush": ("brush", "brushes"),
    "eraser": ("eraser",),
    "fill": ("fill with color", "fill"),
    "text": ("text",),
    "select": ("select", "selection"),
    "color1": ("color 1", "colour 1", "primary color"),
    "size": ("size",),
}


def discover_paint(elements: Sequence[PaintElement],
                   window_rect: Optional[Rect] = None
                   ) -> PaintDiscovery:
    """Classify observed Paint controls. Canvas = element named
    canvas, else the largest pane/custom/image area below the
    ribbon (top 18% excluded) -- and only if it is big enough
    to draw on; otherwise None and the routine refuses."""
    disc = PaintDiscovery(canvas=None)
    if not isinstance(elements, (list, tuple)):
        return disc
    # Bounded slices only: copying the whole overflow of a
    # huge observation is the unbounded work the cap exists
    # to prevent. Overflow past the scan window is counted,
    # and exact-unique claims fail closed on volume below.
    overflow_total = max(0, len(elements) - 5000)
    overflow = elements[5000:10000]
    elements = list(elements[:5000])
    named = [e for e in elements
             if isinstance(getattr(e, "name", None), str)
             and e.name.strip()]
    disc.names_seen = sorted(
        {e.name.strip()[:200] for e in named})[:500]
    for tool, aliases in _TOOL_ALIASES.items():
        hits = [e for e in named if e.enabled is True
                and e.name.strip().lower() in aliases]
        if len(hits) == 1:
            disc.tools[tool] = hits[0]
    _COLOR_ALIASES = {"blue": ("blue", "indigo"),
                      "pink": ("pink", "rose"),
                      "gray": ("gray", "grey"),
                      "grey": ("grey", "gray")}
    for color in COLORS:
        aliases = _COLOR_ALIASES.get(color, (color,))
        hits = [e for e in named if e.enabled is True
                and e.name.strip().lower() in aliases]
        if len(hits) == 1:
            disc.colors[color] = hits[0]
    disc.sizes = [e for e in named if e.enabled is True
                  and re.fullmatch(r"\d+\s*(px)?",
                                   e.name.strip().lower())]
    def _bounds_ok(e):
        b = getattr(e, "bounds", None)
        if b is None:
            return False
        try:
            return all(isinstance(v, (int, float))
                       and not isinstance(v, bool)
                       and v == v and abs(v) <= 1_000_000
                       for v in (b.x, b.y, b.w, b.h)) \
                and b.w > 0 and b.h > 0
        except Exception:
            return False
    canvas_hits = [e for e in elements
                   if isinstance(getattr(e, "name", None), str)
                   and "canvas" in e.name.strip().lower()
                   and e.enabled is True
                   and _bounds_ok(e) and e.bounds.area > 10000]
    canvas_named = len(canvas_hits) == 1
    if canvas_named:
        disc.canvas = canvas_hits[0].bounds
    elif len(canvas_hits) > 1:
        disc.canvas = None  # duplicate canvas identity: ambiguous
    else:
        ribbon_bottom = None
        if window_rect is not None:
            ribbon_bottom = window_rect.y + window_rect.h * 0.18
        candidates = []
        for e in elements:
            if not _bounds_ok(e) or e.bounds.area < 40000:
                continue
            role = e.role.lower() if isinstance(e.role, str) else ""
            if role not in ("pane", "custom", "image", "group",
                            "document", ""):
                continue
            if ribbon_bottom is not None \
                    and e.bounds.y < ribbon_bottom:
                continue
            if window_rect is not None and e.bounds.area \
                    > window_rect.area * 0.98:
                continue  # the window itself, not the canvas
            candidates.append(e)
        if candidates:
            best = max(candidates, key=lambda e: e.bounds.area)
            # Ambiguity guard: a near-equal second candidate
            # means we do not know which is the canvas.
            rivals = [e for e in candidates if e is not best
                      and e.bounds.area > best.bounds.area * 0.9]
            if not rivals:
                disc.canvas = best.bounds
    if overflow:
        # Exact-unique within the cap is not unique overall:
        # a duplicate past the cap must not be clicked toward.
        # Scanning is bounded too: a huge overflow makes every
        # exact-unique claim unknown rather than scanning forever.
        if overflow_total > 5000:
            disc.tools = {}
            disc.colors = {}
            disc.sizes = []
            disc.canvas = None
            return disc
        extra = [e.name.strip().lower() for e in overflow
                 if isinstance(getattr(e, "name", None), str)
                 and getattr(e, "enabled", None) is True]
        for key in list(disc.tools):
            if any(n in _TOOL_ALIASES[key] for n in extra):
                del disc.tools[key]
        for color in list(disc.colors):
            aliases = _COLOR_ALIASES.get(color, (color,))
            if any(n in aliases for n in extra):
                del disc.colors[color]
        disc.sizes = [e for e in disc.sizes
                      if e.name.strip().lower() not in extra]
        if any("canvas" in n for n in extra) or not canvas_named:
            # A fallback canvas could have a rival past the cap.
            disc.canvas = None
    return disc


# --------------------------------------------------------- pixel verify
# Above this many distinct colours (a photo, not a drawing)
# verify_png falls back to sampled pixel iteration.
_VERIFY_MAX_COLORS = 1_000_000


def verify_png(path, *, min_ink_fraction: float = 0.002,
               expect_colors: Sequence[str] = (),
               retry_seconds: float = 2.0,
               ) -> dict:
    """Open the saved PNG and measure ink. White/near-white is
    background; everything else is ink. Colour presence is
    checked by hue family so anti-aliasing still counts.

    Measured with Pillow's C histogram/mask operations, not a
    per-pixel Python loop: the loop cost ~0.15s per megapixel
    on the VM and dominates the whole Paint routine on a busy
    Windows machine, which is exactly where this runs.

    A just-saved file on Windows can be transiently locked by
    Paint still flushing, antivirus, or the indexer, so a
    permission/open failure is retried briefly before it is
    reported as a verification failure."""
    from PIL import Image, ImageChops
    import math
    try:
        _ink_ok = not isinstance(min_ink_fraction, bool) \
            and isinstance(min_ink_fraction, (int, float)) \
            and math.isfinite(float(min_ink_fraction)) \
            and 0 <= min_ink_fraction <= 1
    except OverflowError:
        _ink_ok = False
    if not _ink_ok:
        return {"ok": False,
                "error": "min_ink_fraction outside 0..1"}
    if isinstance(expect_colors, str):
        expect_colors = [expect_colors]
    if not isinstance(expect_colors, (list, tuple)) \
            or len(expect_colors) > 64 or any(
                not isinstance(c, str) or len(c) > 32
                for c in expect_colors):
        return {"ok": False, "error": "expect_colors invalid"}
    path = Path(path)
    from friday.polling import bounded_seconds
    deadline = time.monotonic() + bounded_seconds(
        retry_seconds, default=2.0)
    while True:
        try:
            if not path.is_file() or path.stat().st_size == 0:
                return {"ok": False,
                        "error": f"no file named {path.name}"}
            with Image.open(path) as img:
                if img.size[0] * img.size[1] > 64_000_000:
                    return {"ok": False,
                            "error": "image too large to verify"}
                rgb = img.convert("RGB")
                w, h = rgb.size
                total = w * h
                colors = rgb.getcolors(
                    maxcolors=_VERIFY_MAX_COLORS)
                if colors is not None:
                    ink = 0
                    families = set()
                    for count, (r, g, b) in colors:
                        if r > 245 and g > 245 and b > 245:
                            continue
                        ink += count
                        families.add(_color_family(r, g, b))
                    # Ink iff min(r,g,b) <= 245; the mask's
                    # bbox is the ink bbox (right/bottom are
                    # exclusive in Pillow, hence -1).
                    red, green, blue = rgb.split()
                    darkest = ImageChops.darker(
                        ImageChops.darker(red, green), blue)
                    mask = darkest.point(
                        lambda v: 255 if v <= 245 else 0)
                    box = mask.getbbox()
                    bbox = [box[0], box[1], box[2] - 1,
                            box[3] - 1] if box else None
                else:
                    px = rgb.load()
                    step = 1 if total <= 2_000_000 else 2
                    ink = sampled = 0
                    min_x, min_y, max_x, max_y = w, h, -1, -1
                    families = set()
                    for yy in range(0, h, step):
                        for xx in range(0, w, step):
                            r, g, b = px[xx, yy]
                            sampled += 1
                            if r > 245 and g > 245 and b > 245:
                                continue
                            ink += 1
                            min_x = min(min_x, xx)
                            max_x = max(max_x, xx)
                            min_y = min(min_y, yy)
                            max_y = max(max_y, yy)
                            families.add(
                                _color_family(r, g, b))
                    total = sampled
                    bbox = [min_x, min_y, max_x, max_y] \
                        if max_x >= 0 else None
            break
        except (PermissionError, OSError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
    fraction = ink / total if total else 0.0
    missing = [c for c in expect_colors
               if _family_of_name(c) not in families]
    ok = fraction >= min_ink_fraction and not missing \
        and bbox is not None
    return {"ok": ok, "path": str(path), "width": w,
            "height": h, "ink_pixels": ink,
            "ink_fraction": round(fraction, 5),
            "ink_bbox": bbox,
            "color_families": sorted(families),
            "missing_colors": missing,
            "bytes": path.stat().st_size}


def _color_family(r: int, g: int, b: int) -> str:
    if max(r, g, b) < 60:
        return "black"
    if min(r, g, b) > 200 and max(r, g, b) - min(r, g, b) < 40:
        return "white"
    if abs(r - g) < 25 and abs(g - b) < 25:
        return "gray"
    if r > 150 and g < 110 and b < 110:
        return "red"
    if r > 200 and 90 < g < 190 and b < 90:
        return "orange"
    if r > 200 and g > 190 and b < 110:
        return "yellow"
    if g > 110 and r < 140 and b < 140:
        return "green"
    if b > 130 and r < 130:
        return "blue"
    if r > 110 and b > 110 and g < 130:
        return "purple"
    if r > 200 and g > 130 and b > 150:
        return "pink"
    if r > 110 and g > 70 and b < 110:
        return "brown"
    return "other"


def _family_of_name(name: str) -> str:
    return "gray" if name == "grey" else name


def render_strokes_png(strokes: Sequence[Stroke], path,
                       *, size=(1200, 900)) -> Path:
    """Rasterise canvas_norm strokes to a PNG (simulated Paint
    canvas / evidence preview). Same geometry the real routine
    sends to Paint, so pixel verification means something."""
    from PIL import Image, ImageDraw
    if not isinstance(size, (list, tuple)) or len(size) != 2 or any(
            isinstance(v, bool) or not isinstance(v, int)
            or not 1 <= v <= 8192 for v in size):
        raise MotorRefusal("render size outside 1..8192")
    if isinstance(strokes, (str, bytes, dict)) or strokes is None:
        raise MotorRefusal("strokes must be a sequence")
    import itertools
    strokes = list(itertools.islice(iter(strokes), 2001))
    if len(strokes) > 2000:
        raise MotorRefusal("too many strokes to render honestly")
    for stroke in strokes:
        points = getattr(stroke, "points", None)
        if not isinstance(points, (list, tuple)) \
                or len(points) > 10000:
            raise MotorRefusal("stroke points unknown/unbounded")
    img = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for stroke in strokes:
        pts = [(p[0] * (size[0] - 1), p[1] * (size[1] - 1))
               for p in stroke.points]
        width = max(1, int(round(stroke.style.size_px)))
        if len(pts) == 1:
            r = width / 2
            draw.ellipse([pts[0][0] - r, pts[0][1] - r,
                          pts[0][0] + r, pts[0][1] + r],
                         fill=stroke.style.rgb)
        else:
            draw.line(pts, fill=stroke.style.rgb, width=width,
                      joint="curve")
            for p in (pts[0], pts[-1]):
                r = width / 2
                draw.ellipse([p[0] - r, p[1] - r, p[0] + r,
                              p[1] + r], fill=stroke.style.rgb)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return path


# ------------------------------------------------------------- executor
class PaintSurfaceAdapter:
    """What the routine needs from a surface. Real adapter wraps
    DesktopSurface; simulated adapter rasterises."""

    simulated = False

    def elements(self) -> List[PaintElement]:
        raise NotImplementedError

    def observe_elements(self) -> List[PaintElement]:
        """Pure observation for settle polls (motor15): no
        clicks, no flyout expansion, no sleeps.  The real
        adapter's elements() may expand flyouts to make
        controls discoverable; polling that would disturb
        the very menu being settled and blow the deadline.
        Adapters whose elements() is already pure inherit
        this default."""
        return self.elements()

    def window_rect(self) -> Optional[Rect]:
        return None

    def click_element(self, element: PaintElement) -> None:
        raise NotImplementedError

    def motor_backend(self):
        raise NotImplementedError

    def press_key(self, key: str) -> None:
        raise NotImplementedError

    def type_text(self, text: str) -> None:
        raise NotImplementedError

    def wait(self, seconds: float) -> None:
        # Explicit caller-requested wait API (legit pacing),
        # but a non-finite/negative duration is a caller bug:
        # refuse typed instead of hanging or crashing sleep
        # (poll14).
        if isinstance(seconds, bool) \
                or not isinstance(seconds, (int, float)) \
                or seconds != seconds \
                or seconds in (float("inf"), float("-inf")) \
                or seconds < 0 or seconds > 60:
            raise ValueError(f"wait seconds invalid: {seconds!r}")
        time.sleep(seconds)

    def canvas_rect_now(self) -> Optional[Rect]:
        disc = discover_paint(self.elements(), self.window_rect())
        return disc.canvas


@dataclass
class PaintResult:
    ok: bool
    subject: str
    simulated: bool
    saved_path: str = ""
    pixels: dict = field(default_factory=dict)
    selections: List[str] = field(default_factory=list)
    strokes_done: int = 0
    corrections: List[str] = field(default_factory=list)
    text_route: str = ""
    error: str = ""
    discovery: dict = field(default_factory=dict)
    # Typed settle partials (motor15): labels whose bounded
    # settle poll hit its deadline / discovery stayed
    # unknown.  Downstream verification still decided the
    # outcome; these record that the settle proved nothing.
    settle_timed_out: List[str] = field(default_factory=list)
    settle_error: List[str] = field(default_factory=list)

    def evidence(self) -> str:
        if self.ok is not True:
            return (f"Paint drawing failed: {self.error}")
        p = self.pixels
        return (f"evidence: Paint drew {self.subject} "
                f"({self.strokes_done} strokes, "
                f"{'simulated surface' if self.simulated else 'real Paint'}"
                f", text via {self.text_route or 'none'}); "
                f"saved {self.saved_path}; pixels "
                f"{p.get('width')}x{p.get('height')} ink "
                f"{p.get('ink_fraction')} "
                f"colours {','.join(p.get('color_families', []))}")


def run_paint(command: PaintCommand, adapter: PaintSurfaceAdapter,
              *, abort: Optional[AbortToken] = None,
              on_event: Optional[Callable[[dict], None]] = None,
              sleeper: Callable[[float], None] = time.sleep,
              clock: Callable[[], float] = time.monotonic,
              ) -> PaintResult:
    result = PaintResult(ok=False, subject=command.subject,
                         simulated=adapter.simulated is True)
    def _must(value, what):
        if explicit_failure(value):
            raise MotorRefusal(f"{what} refused by surface")
        return value
    def _click(element):
        return _must(adapter.click_element(element), "click")
    def _key(key):
        return _must(adapter.press_key(key), "key press")
    def _type(text):
        return _must(adapter.type_text(text), "typing")
    try:
        disc = discover_paint(adapter.elements(),
                              adapter.window_rect())
        result.discovery = disc.summary()
        if disc.canvas is None:
            raise MotorRefusal(
                "Paint canvas not found in the accessibility "
                "tree; refusing blind drawing. Names seen: "
                + ", ".join(disc.names_seen[:30]))
        # A requested tool that is absent refuses; silently
        # drawing with pencil would fabricate the tool used.
        tool = command.tool
        if tool not in disc.tools:
            raise MotorRefusal(
                f"Paint {tool} tool not found; tools seen: "
                f"{sorted(disc.tools)}; names seen: "
                f"{disc.names_seen[:40]}")
        plan = drawing_plan(
            command.subject, text="",
            size=command.size_px,
            color=getattr(command, "color", ""),
            colors=getattr(command, "subject_colors",
                           None) or None)
        strokes = plan.strokes
        needed_colors = sorted({s.style.color for s in strokes})
        missing = [c for c in needed_colors
                   if c not in disc.colors]
        if missing:
            raise MotorRefusal(
                f"Paint colour swatches not found for "
                f"{missing}; colours seen: {sorted(disc.colors)}")
        # Build the full step list: select tool, then per style
        # group select colour (+size once), strokes; observe
        # checkpoints between groups for canvas-move correction.
        steps: List[MotorStep] = [
            MotorStep("select_tool", label=f"select {tool}",
                      text=tool)]
        current_color = None
        size_selected = False
        for stroke in strokes:
            if stroke.style.color != current_color:
                steps.append(MotorStep(
                    "observe", label="re-check canvas",
                    checkpoint="canvas"))
                steps.append(MotorStep(
                    "select_color",
                    label=f"select {stroke.style.color}",
                    text=stroke.style.color))
                current_color = stroke.style.color
                if not size_selected:
                    steps.append(MotorStep(
                        "select_size", label="select size",
                        text=str(int(command.size_px))))
                    size_selected = True
            steps.append(stroke_step(stroke))
        text_route = "none"
        if command.text:
            # Real Paint text-tool typing is fragile (box
            # placement/commit varies by version); vector
            # strokes draw the same letters reliably with the
            # pencil. Simulated surface keeps text-tool route.
            if "text" in disc.tools and (adapter.simulated is True):
                text_route = "paint-text-tool"
                box = Stroke(
                    points=[(0.08, 0.84), (0.92, 0.84),
                             (0.92, 0.97), (0.08, 0.97)],
                    label="text box", style=style("blue", 3),
                    profile="minimum_jerk", speed_px_s=1200,
                    hold_down_ms=80, hold_up_ms=120)
                steps.append(MotorStep(
                    "select_tool", label="select text tool",
                    text="text"))
                steps.append(MotorStep(
                    "select_color", label="select blue",
                    text="blue") if "blue" in disc.colors
                    else MotorStep("observe", label="text colour",
                                   checkpoint="canvas"))
                steps.append(MotorStep(
                    "text_box", label="type text",
                    stroke=box, text=command.text))
                steps.append(MotorStep(
                    "key", label="commit text", text="esc"))
            else:
                text_route = "vector-strokes"
                from friday.motor.drawing import text_strokes
                for s in text_strokes(command.text):
                    if s.style.color != current_color:
                        steps.append(MotorStep(
                            "select_color",
                            label=f"select {s.style.color}",
                            text=s.style.color))
                        current_color = s.style.color
                    steps.append(stroke_step(s))
        result.text_route = text_route
        full = MotorPlan(name=plan.name, steps=steps,
                         delivery="foreground",
                         space="canvas_norm")

        def select(kind: str, value: str) -> None:
            fresh = discover_paint(adapter.elements(),
                                   adapter.window_rect())
            if kind == "select_tool":
                element = fresh.tools.get(value)
                if element is None:
                    raise MotorRefusal(
                        f"Paint tool {value!r} disappeared")
                _click(element)
                result.selections.append(f"tool={value}")
            elif kind == "select_color":
                if "color1" in fresh.tools:
                    _click(fresh.tools["color1"])
                    # Clicking Colour 1 can close the Colours
                    # flyout; re-observe (adapter re-expands)
                    # before resolving the swatch.
                    fresh = discover_paint(
                        adapter.elements(),
                        adapter.window_rect())
                element = fresh.colors.get(value)
                if element is None:
                    raise MotorRefusal(
                        f"Paint colour {value!r} disappeared")
                _click(element)
                # Close the Colours flyout before strokes: it
                # covers the canvas corner and eats the first
                # stroke of each colour group.  Legit dwell
                # (motor15, kept): discovery exposes no
                # selected-swatch or flyout-open state, so a
                # stable signature would prove nothing (a
                # static open flyout is stable); the selection
                # must register before Esc, and shortening
                # this risks Esc cancelling the colour pick.
                adapter.wait(0.3)
                esc_error = ""
                try:
                    _key("esc")
                except Exception as exc:
                    esc_error = type(exc).__name__
                # Legit dwell (motor15, kept): flyout-close
                # animation before strokes; no observable
                # closed state in discovery, and a stroke
                # into a still-closing flyout is eaten.
                adapter.wait(0.2)
                result.selections.append(
                    f"color={value}" + (
                        f"(flyout-close-failed:{esc_error})"
                        if esc_error else ""))
            elif kind == "select_size":
                element = fresh.tools.get("size")
                if element is None:
                    # Recorded, not fatal: default Paint size
                    # still draws; evidence must say so.
                    result.selections.append(
                        "size=unavailable(default kept)")
                    return
                _click(element)
                # Settle-then-recheck (motor15): poll the
                # pure observation until exactly the wanted
                # size is present and the signature is
                # stable, deadline = the old 0.25s wait.
                # Timeout is typed on the result and the
                # unlabelled-menu path below still decides.
                def _menu():
                    els = adapter.observe_elements()
                    return (discover_paint(
                        els, adapter.window_rect()), els)

                def _want(menu):
                    return [e for e in menu.sizes
                            if e.name.strip().lower()
                            in (value, f"{value}px",
                                f"{value} px")]

                outcome = settle_poll(
                    _menu, timeout_s=0.25, wait=adapter.wait,
                    clock=clock,
                    cancelled=(abort if abort is not None
                               else None),
                    conclusive=lambda pair:
                        len(_want(pair[0])) == 1,
                    require_stable=True,
                    signature=lambda pair:
                        element_signature(pair[1]))
                if outcome.cancelled:
                    result.settle_timed_out.append(
                        "select_size:cancelled")
                    raise MotorRefusal(
                        "cancelled during settle: select_size")
                if outcome.timed_out:
                    result.settle_timed_out.append(
                        "select_size")
                    if outcome.settle_error:
                        result.settle_error.append(
                            f"select_size: "
                            f"{outcome.settle_error}")
                menu = outcome.value[0] \
                    if outcome.value is not None else \
                    discover_paint(adapter.elements(),
                                   adapter.window_rect())
                want = _want(menu)
                if len(want) == 1:
                    _click(want[0])
                    result.selections.append(f"size={value}px")
                else:
                    _key("esc")
                    result.selections.append(
                        "size=menu-unlabelled(default kept)")

        def reobserve(checkpoint: str) -> Optional[Rect]:
            rect = adapter.canvas_rect_now()
            if rect is None:
                raise MotorRefusal(
                    "Paint canvas disappeared mid-drawing; "
                    "stopping with button up")
            return rect

        executor = MotorExecutor(
            adapter.motor_backend(), canvas_rect=disc.canvas,
            abort=abort, on_event=on_event, reobserve=reobserve,
            select=select, key=adapter.press_key,
            type_text=adapter.type_text, sleeper=sleeper,
            clock=clock)
        motor = executor.execute(full)
        result.strokes_done = motor.strokes_done
        result.corrections = motor.corrections
        if motor.ok is not True:
            raise MotorRefusal(motor.error or "motor plan failed")
        if abort is not None and abort.aborted:
            raise MotorRefusal("cancelled before save")
        # Save: unique path, parent created, Ctrl+S dialog.
        target = unique_path(
            Path(command.save_path).expanduser()
            if command.save_path
            else default_save_path(command.subject))
        target.parent.mkdir(parents=True, exist_ok=True)
        _key("ctrl+s")
        # Legit dwell (motor15, kept): settle-then-act typing
        # into the save dialog.  Paint discovery cannot prove
        # dialog focus -- an unchanged signature is stable
        # before the dialog even appears -- and typing into
        # the canvas instead would fire shortcuts.  The
        # dwell is the proof substitute here; do not shorten
        # it on signature stability.
        adapter.wait(0.6)
        _key("ctrl+a")
        _key("backspace")
        _type(str(target))
        _key("enter")
        # No fixed post-Enter wait (motor15): the bounded
        # file-existence poll below is the proof, and the old
        # 0.8s dwell only delayed its first check.  Nothing
        # is typed or clicked in between, so checking the
        # file immediately cannot weaken verification.
        # Poll by deadline and by count: a fast-forwarding
        # surface whose wait() returns instantly must not
        # busy-spin a CPU until the deadline, and a real
        # surface is still governed by the deadline
        # (0.25s x 200 polls is far past 8s).
        deadline = clock() + 8.0
        polls = 0
        while not target.is_file() and clock() < deadline \
                and polls < 200:
            # Never overshoot the save deadline (poll14).
            adapter.wait(min(0.25, deadline - clock()))
            polls += 1
        if not target.is_file():
            raise MotorRefusal(
                f"save dialog did not produce {target}; "
                "drawing is on the canvas but not saved")
        result.saved_path = str(target)
        expect = [c for c in needed_colors
                  if c not in ("white", "pink")]
        result.pixels = verify_png(target, expect_colors=expect)
        if result.pixels.get("ok") is not True:
            raise MotorRefusal(
                f"saved PNG failed pixel verification: "
                f"{result.pixels}")
        result.ok = True
    except Exception as exc:
        from friday.exc_note import exc_note
        result.error = exc_note(exc)
    return result


# ---------------------------------------------------- simulated surface
class SimulatedPaintSurface(PaintSurfaceAdapter):
    """VM Paint: same discovery/selection/save contract, strokes
    rasterised with Pillow. Labelled simulated everywhere."""

    simulated = True

    def __init__(self, canvas: Rect = Rect(200, 180, 1200, 900)):
        self._canvas = canvas
        self._tool = "pencil"
        self._color = "black"
        self._size = 4.0
        self._strokes: List[Stroke] = []
        self._pending_path = ""
        self._typed = ""
        self._size_menu_open = False
        self.clicks: List[str] = []
        self.backend = _RasterBackend(self)

    def elements(self) -> List[PaintElement]:
        els = [PaintElement("Canvas", "pane", self._canvas)]
        x = 20
        for tool in ("Pencil", "Brushes", "Eraser",
                     "Fill with color", "Text", "Select",
                     "Color 1", "Size"):
            els.append(PaintElement(
                tool, "button", Rect(x, 60, 48, 48)))
            x += 56
        for color in COLORS:
            if color == "grey":
                continue
            els.append(PaintElement(
                color.title(), "button", Rect(x, 60, 28, 28)))
            x += 34
        if self._size_menu_open:
            for i, px in enumerate((1, 2, 3, 4, 6, 8)):
                els.append(PaintElement(
                    f"{px}px", "menuitem",
                    Rect(400, 120 + i * 32, 80, 28)))
        return els

    def window_rect(self) -> Rect:
        return Rect(0, 0, self._canvas.right + 40,
                    self._canvas.bottom + 40)

    def click_element(self, element: PaintElement) -> None:
        name = element.name.strip().lower()
        self.clicks.append(name)
        if name in ("pencil", "brushes"):
            self._tool = "pencil" if name == "pencil" else "brush"
        elif name == "text":
            self._tool = "text"
        elif name in COLORS:
            self._color = name
        elif name == "size":
            self._size_menu_open = True
        elif re.fullmatch(r"\d+px", name):
            self._size = float(name[:-2])
            self._size_menu_open = False

    def motor_backend(self):
        return self.backend

    def press_key(self, key: str) -> None:
        if key == "ctrl+s":
            self._pending_path = ""
        elif key == "enter" and self._pending_path:
            self._save(Path(self._pending_path))
            self._pending_path = ""
        elif key == "esc":
            self._tool = "pencil"

    def type_text(self, text: str) -> None:
        if self._tool == "text" and self.backend.text_box:
            # Render typed text as vector strokes into the box,
            # like Paint rasterising its text tool.
            from friday.motor.drawing import text_strokes
            box = self.backend.text_box
            origin = ((box[0] - self._canvas.x) / self._canvas.w,
                      (box[1] - self._canvas.y) / self._canvas.h)
            for s in text_strokes(text, origin=origin,
                                  height=0.09,
                                  color=self._color):
                self._strokes.append(s)
            self._typed = text
        else:
            self._pending_path = text

    def wait(self, seconds: float) -> None:
        if isinstance(seconds, bool) or not isinstance(
                seconds, (int, float)) or seconds != seconds or \
                seconds in (float("inf"), float("-inf")) or \
                seconds < 0 or seconds > 60:
            raise ValueError(f"wait seconds invalid: {seconds!r}")

    def _save(self, path: Path) -> None:
        render_strokes_png(
            self._strokes, path,
            size=(int(self._canvas.w), int(self._canvas.h)))


class _RasterBackend(RecordingBackend):
    """Records strokes in canvas_norm with the surface's current
    style, converting from screen samples."""

    def __init__(self, surface: SimulatedPaintSurface):
        super().__init__()
        self._surface = surface
        self._current: List[tuple] = []
        self.text_box = None

    def button_down(self, button: str = "left") -> None:
        super().button_down(button)
        self._current = [self.position]

    def move(self, x: float, y: float) -> None:
        super().move(x, y)
        if self.buttons_held:
            self._current.append((float(x), float(y)))

    def button_up(self, button: str = "left") -> None:
        super().button_up(button)
        if not self._current:
            return
        surf = self._surface
        canvas = surf._canvas
        pts = [((x - canvas.x) / max(1.0, canvas.w - 1),
                (y - canvas.y) / max(1.0, canvas.h - 1))
               for x, y in self._current]
        # Simplify sample density for rasterising; geometry is
        # the same path the executor sent.
        from friday.motor.paths import simplify_polyline
        pts = simplify_polyline(pts, tolerance_px=0.0015)
        if surf._tool == "text":
            xs = [p[0] for p in self._current]
            ys = [p[1] for p in self._current]
            self.text_box = (min(xs), min(ys), max(xs), max(ys))
        else:
            surf._strokes.append(Stroke(
                points=pts, label="simulated stroke",
                style=style(surf._color, surf._size,
                            surf._tool)))
        self._current = []


if __name__ == "__main__":  # discovery dump for the PC step
    import json
    import sys
    if "--discover" in sys.argv:
        print("Open Paint first, then run the PC discovery via "
              "DesktopSurface.paint_discovery() (see "
              "docs/motor-skill.md).")
    else:
        cmd = match_paint_command(" ".join(sys.argv[1:]))
        print(json.dumps(cmd.to_dict() if cmd else None,
                         indent=1))
