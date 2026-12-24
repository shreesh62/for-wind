"""CapCut video-editing routine: command -> edit -> export -> proof.

Mirror of the Paint routine for the one editor JARVIS must
drive on the PC (research: capcut-screen-resource-plan.md):

1. Parse an English/Hinglish command into a typed edit spec
   (inputs, split/delete, trim, transition, text, volume,
   export name/resolution/fps). Pro/4K/60fps requests and
   unknown transitions are refused at validation, before any
   click: free assets only, no trial, no upgrade prompt.
2. Discover the real CapCut window by accessible name
   (process pin ``capcut.exe``, exact-unique controls,
   ambiguous = refusal with names seen, never blind
   coordinates). CapCut's real UIA tree is unverified until
   the PC preflight dump; this module is built so that dump
   only changes aliases, not logic.
3. Closed loop per step: observe -> ground -> act (one motor
   plan or one shortcut) -> re-observe -> verify the typed
   expectation (bin names, clip count, adjacency, width
   shrink, transition marker, text element, slider read-back)
   -> only then the next step. Timeline time maps to pixels
   through px-per-second calibrated from an observed clip
   rect + ffprobe duration, never fraction-of-track.
4. Export refuses overwrite, refuses a Pro/watermark prompt,
   polls file-size stability, then judges the exported file
   itself (video_verify: probe/frames/audio/text). The UI
   saying "export complete" is never evidence.

The simulated surface models home/editor/import/export states
and synthesises the export with ffmpeg from the real inputs,
so the whole routine -- parse, discover, drag, split, trim,
transition, text, volume, export, verify -- runs end-to-end
in the VM. It is labelled simulated in every result; only
the PC run proves real CapCut.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from friday.motor.executor import (
    MotorExecutor, RecordingBackend, explicit_failure)
from friday.motor.paint import PaintElement
from friday.motor.plan import AbortToken, MotorPlan, MotorRefusal, MotorStep
from friday.motor.primitives import drag_drop_plan, slider_plan
from friday.motor.settle import element_signature, settle_poll
from friday.motor.video_verify import (
    ExportExpectation, ffmpeg_env, ffmpeg_filter_path,
    find_drawtext_font, probe_media, verify_export)
from friday.overlay.geometry import Rect

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")
FREE_TRANSITIONS = ("dissolve", "cross dissolve", "fade")
MAX_FREE_WIDTH = 1920
MAX_FREE_FPS = 30.0


# ------------------------------------------------------------- command
@dataclass
class CapCutCommand:
    inputs: List[str] = field(default_factory=list)
    folder: str = ""
    split_at_s: Optional[float] = None
    split_target: str = "first"     # first|second|last|A|B|filename
    delete_segment: str = ""        # ""|first|second (of the split)
    trim_end_s: float = 0.0
    trim_target: str = "last"
    transition: str = ""            # "" = none requested
    text: str = ""
    volume_fraction: Optional[float] = None
    volume_target: str = "last"
    export_path: str = ""
    width: int = 1280
    height: int = 720
    fps: float = 30.0
    aspect: str = "16:9"
    pro_requested: List[str] = field(default_factory=list)
    # Question to ask when a requested edit lacks its required
    # parameter (trim with no amount): validation refuses with
    # this text instead of fabricating a no-op edit.
    clarify: str = ""
    # ExportExpectation dict (colour/text/audio probes) when the
    # caller knows the media (T23 harness); {} = derived checks.
    expect: dict = field(default_factory=dict)
    raw: str = ""

    def to_dict(self) -> dict:
        out = dict(vars(self))
        for key in ("inputs", "pro_requested"):
            if isinstance(out.get(key), (list, tuple)):
                out[key] = list(out[key])
        if isinstance(out.get("expect"), dict):
            out["expect"] = dict(out["expect"])
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "CapCutCommand":
        cmd = cls()
        if not isinstance(data, dict):
            return cmd
        if len(data) > 32:
            # Truncating the dict could drop pro_requested /
            # clarify past the cap and fabricate a clean edit.
            cmd.clarify = "command has too many fields"
            return cmd
        for key, value in list(data.items())[:32]:
            if isinstance(key, str) and hasattr(cmd, key):
                setattr(cmd, key, value)
        return cmd

    @property
    def subject(self) -> str:
        names = [Path(p).name for p in self.inputs]
        return " + ".join(names) or "capcut edit"


def validate_command(cmd: CapCutCommand) -> None:
    """Refuse what must never be clicked toward: Pro assets,
    4K/60fps (Pro-gated on desktop per research), unknown
    transitions, ambiguous/absent inputs."""
    if not isinstance(cmd.clarify, str) or \
            not isinstance(cmd.pro_requested, (list, tuple)) or \
            not all(isinstance(p, str)
                    for p in cmd.pro_requested):
        raise MotorRefusal("clarify/pro_requested have wrong types")
    if cmd.clarify:
        raise MotorRefusal(cmd.clarify[:500])
    if cmd.pro_requested:
        raise MotorRefusal(
            "refusing Pro/premium request "
            f"({', '.join(cmd.pro_requested)}): free assets "
            "only, no trial or upgrade")
    if isinstance(cmd.inputs, (str, bytes)) or \
            not isinstance(cmd.inputs, (list, tuple)) or \
            not all(isinstance(p, str) and p for p in cmd.inputs):
        raise MotorRefusal("inputs must be a list of file names")
    if not cmd.inputs:
        raise MotorRefusal(
            "no input video named; refusing to guess which "
            "file to edit")
    if len(cmd.inputs) > 20 or any(len(p) > 1024 for p in cmd.inputs):
        raise MotorRefusal("too many/long input names")
    for _field in ("folder", "split_target", "trim_target",
                   "volume_target", "export_path", "aspect",
                   "clarify", "raw"):
        if not isinstance(getattr(cmd, _field), str) or \
                len(getattr(cmd, _field)) > 2048:
            raise MotorRefusal(f"{_field} must be bounded text")
    if not isinstance(cmd.text, str) or not isinstance(
            cmd.transition, str) or not isinstance(cmd.expect, dict):
        raise MotorRefusal("text/transition/expect have wrong types")
    if not isinstance(cmd.pro_requested, (list, tuple)) or \
            len(cmd.pro_requested) > 20 or not all(
                isinstance(p, str) for p in cmd.pro_requested):
        raise MotorRefusal("pro_requested must be a list of names")
    lowered = [p.lower() for p in cmd.inputs]
    if len(set(lowered)) != len(lowered):
        raise MotorRefusal(f"duplicate inputs {cmd.inputs}")
    for path in cmd.inputs:
        if Path(path).suffix.lower() not in VIDEO_EXTS:
            raise MotorRefusal(f"input {path!r} is not a video file")
    import math
    for value, label in (
            (cmd.split_at_s, "split time"),
            (cmd.trim_end_s, "trim amount"),
            (cmd.volume_fraction, "volume fraction"),
            (cmd.fps, "fps")):
        try:
            _fin = value is None or (
                not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(float(value)))
        except OverflowError:
            _fin = False
        if not _fin:
            raise MotorRefusal(f"{label} must be finite")
    if cmd.split_at_s is not None and not 0 < cmd.split_at_s <= 86400:
        raise MotorRefusal("split time must be after 0s")
    if cmd.delete_segment and cmd.split_at_s is None:
        raise MotorRefusal(
            "delete-segment without a split is ambiguous; "
            "refusing")
    if cmd.delete_segment not in ("", "first", "second"):
        raise MotorRefusal(
            f"unknown delete segment {cmd.delete_segment!r}")
    if cmd.trim_end_s is None or not 0 <= cmd.trim_end_s <= 86400:
        raise MotorRefusal("trim amount cannot be negative")
    if cmd.transition and cmd.transition.lower() \
            not in FREE_TRANSITIONS:
        raise MotorRefusal(
            f"transition {cmd.transition!r} is not a known "
            f"free transition {FREE_TRANSITIONS}; refusing "
            "unknown/possibly-Pro asset")
    if cmd.volume_fraction is not None and not (
            0.0 <= cmd.volume_fraction <= 1.0):
        raise MotorRefusal("volume fraction outside 0..1")
    if len(cmd.text) > 80:
        raise MotorRefusal("overlay text too long (>80 chars)")
    if isinstance(cmd.width, bool) or \
            isinstance(cmd.height, bool) or \
            not isinstance(cmd.width, int) or \
            not isinstance(cmd.height, int) or \
            cmd.width <= 0 or cmd.height <= 0:
        raise MotorRefusal("export size must be positive pixels")
    if cmd.width > MAX_FREE_WIDTH or cmd.height > MAX_FREE_WIDTH:
        raise MotorRefusal(
            f"{cmd.width}x{cmd.height} export risks the Pro "
            "gate; refusing above 1080p")
    if cmd.fps is None or not 0 < cmd.fps <= MAX_FREE_FPS:
        raise MotorRefusal(
            f"{cmd.fps:g}fps export risks the Pro gate; "
            "refusing above 30fps")
    if cmd.export_path and Path(cmd.export_path).suffix.lower() \
            not in (".mp4", ".mov"):
        raise MotorRefusal("export must be .mp4 or .mov")
    if cmd.export_path and (
            ".." in re.split(r"[/\\]+", cmd.export_path)
            or ":" in Path(cmd.export_path).name):
        # A traversal/ADS export name must never be silently
        # dropped or honoured: refuse with a clear reason.
        raise MotorRefusal(
            "export name cannot contain '..' path traversal; "
            "give a plain file name")
    def _norm_path(value):
        return str(value).replace("\\", "/").lower().strip()
    if cmd.export_path and any(
            _norm_path(cmd.export_path) == _norm_path(p)
            or ("/" not in _norm_path(cmd.export_path)
                and Path(cmd.export_path).name.lower()
                == Path(p).name.lower())
            for p in cmd.inputs):
        raise MotorRefusal(
            "export would overwrite an input file")


_FILE_RE = re.compile(
    r'"([^"]+\.(?:mp4|mov|mkv|webm|avi|m4v))"'
    r"|'([^']+\.(?:mp4|mov|mkv|webm|avi|m4v))'"
    r"|([\w@.\-+\\/:]+\.(?:mp4|mov|mkv|webm|avi|m4v))\b",
    re.IGNORECASE)
_NEGATED = re.compile(
    r"\b(?:don'?t|do not|never|mat\s+(?:karo|karna))\b",
    re.IGNORECASE)
_EDIT_SIGNAL = re.compile(
    r"\b(?:import|split|cut|trim|shorten|transition|crossfade|"
    r"cross-fade|export|edit|volume|audio|join|merge|title|"
    r"add text|karo|kar do|lagao|kato|kaato|kaat|hatao|"
    r"hata\s+do|remove|delete|text|jodo|"
    r"ulta|reverse|chalao)\b",
    re.IGNORECASE)
# A concrete edit operation, as opposed to the generic
# do-verbs (karo/kar do/lagao/chalao) that complete any
# Hinglish command: "capcut mein kuch karo" has the generic
# verb and no operation, input or export, so it is vague,
# never a confident edit plan.  Lagao counts only with an
# edit object (music/text/title/transition lagao).
_CONCRETE_EDIT = re.compile(
    r"\b(?:import|split|cut|trim|shorten|transition|crossfade|"
    r"cross-fade|export|edit|volume|audio|join|merge|title|"
    r"add text|kato|kaato|kaat|hatao|hata\s+do|remove|"
    r"delete|text|jodo|ulta|reverse|aspect|ratio)\b"
    r"|\b\d{1,2}:\d{1,2}\b"
    r"|\b(?:gaana|music|song|text|title|transition|effect|"
    r"caption|sticker|filter)\b[^.]*\blagao\b"
    r"|\blagao\b[^.]*\b(?:gaana|music|song|text|title|"
    r"transition|effect|caption|sticker|filter)\b",
    re.IGNORECASE)


def _filenames(raw: str) -> List[Tuple[str, int]]:
    found = []
    for m in _FILE_RE.finditer(raw):
        name = (m.group(1) or m.group(2) or m.group(3)
                or "").strip()
        # "import t23-a.mp4 and t23-b.mp4 from..." -- the bare
        # alternative can swallow leading words; keep the last
        # whitespace-free token unless it was quoted.
        if not (m.group(1) or m.group(2)) and " " in name:
            name = name.split()[-1]
        found.append((name, m.start()))
    return found


def _target_letter(raw: str, verb: str) -> str:
    """'split A at' / 'volume of B' / 'B ka volume' -> A/B."""
    m = re.search(
        rf"\b{verb}\s+(?:the\s+)?([AB])\b", raw, re.IGNORECASE)
    if m:
        return m.group(1).upper()
    m = re.search(rf"\b([AB])(?:'s|\s+ka|\s+ki|\s+ke)\s+{verb}\b",
                  raw, re.IGNORECASE)
    if m:
        return m.group(1).upper()
    return ""


def match_capcut_command(text: str) -> Optional[CapCutCommand]:
    """Parse a CapCut editing command (EN/Hinglish), or None.

    Anchored on CapCut + an edit verb so "open capcut" stays
    the simple open routine and ordinary chat never edits.
    Parsing never refuses: validate_command does, so the
    routine can surface the refusal as the step result."""
    raw = " ".join(str(text or "").strip().split()).rstrip(".!")
    low = raw.lower()
    if _NEGATED.search(low):
        return None
    if not re.search(r"\bcap\s?cut\b", low):
        return None
    if not _EDIT_SIGNAL.search(low):
        return None
    if not _CONCRETE_EDIT.search(low) and \
            not _filenames(raw):
        # Generic do-verb only ("capcut mein kuch karo"):
        # no operation and no input to edit.
        return None
    cmd = CapCutCommand(raw=raw)

    # Pro / premium asks (recorded; validation refuses).
    for pattern, label in (
            (r"\bpro\b[^,]{0,24}\b(?:template|effect|font|music|"
             r"sticker|transition|caption)", "pro asset"),
            (r"\bpremium\b", "premium asset"),
            (r"\b4k\b|2160p", "4K export"),
            (r"\b60\s*fps\b", "60fps export"),
            (r"remove (?:the )?watermark", "watermark removal")):
        if re.search(pattern, low):
            cmd.pro_requested.append(label)

    files = _filenames(raw)
    export_at = -1
    m = re.search(r"\bexport\b", low)
    if m:
        export_at = m.start()
        after = [(name, pos) for name, pos in files
                 if pos > export_at]
        if after:
            cmd.export_path = after[0][0]
    cmd.inputs = [name for name, pos in files
                  if name != cmd.export_path
                  or pos < export_at]
    # A filename repeated as export target is not an input.
    if cmd.export_path in cmd.inputs and len(files) > 1:
        cmd.inputs = [n for n in cmd.inputs
                      if n != cmd.export_path] \
            if cmd.inputs.count(cmd.export_path) \
            and files[-1][0] == cmd.export_path else cmd.inputs

    if not cmd.export_path:
        # Named export without a filename: "<name> naam se
        # export karo", "export karo <name> naam se", "naam
        # <name> rakho", "export as/named <name>".  A bare name
        # gains .mp4; it is never silently dropped.
        name_m = re.search(
            r"\b(?P<n>[\w][\w.\- ]*?)\s+naam\s+(?:se|rakho|"
            r"rakhna)\b", raw, re.IGNORECASE) or re.search(
            r"\bnaam\s+(?P<n>[\w][\w.\-]*)\s+(?:rakho|rakhna|"
            r"se)\b", raw, re.IGNORECASE) or re.search(
            r"\bexport\s+(?:as|named|name)\s+"
            r"(?P<n>[\w][\w.\- ]*?)(?:\s+(?:karo|kar do|please)"
            r")?$", raw, re.IGNORECASE)
        if name_m:
            name = name_m.group("n").strip(" .-")
            # The capture may swallow leading instruction words
            # ("trim karke final naam se"): keep only the last
            # name-like token run after any verb/clause word.
            name = re.split(
                r"\b(?:karke|karo|kar|trim|export|capcut|me|"
                r"mein|aur|and|then|phir)\b\s+", name,
                flags=re.IGNORECASE)[-1].strip(" .-")
            if name and name.lower() not in (
                    "export", "video", "clip", "file"):
                cmd.export_path = name if Path(
                    name).suffix.lower() in (".mp4", ".mov") \
                    else name + ".mp4"
    m = re.search(r"from the ([\w.\-+ ]+?) folder\b", raw,
                  re.IGNORECASE) \
        or re.search(r"\b([\w.\-+]+) folder (?:se|mein|me)\b",
                     raw, re.IGNORECASE) \
        or re.search(r"folder[: ]+([A-Za-z]:\\[^\s,]+|/[^\s,]+)",
                     raw)
    if m:
        cmd.folder = m.group(1).strip()

    # Split: EN "split A at 2 seconds" / "cut the first clip
    # at 0:02", Hinglish "2 second par split karo" /
    # "A ko 2 second pe split karke".
    m = re.search(
        r"(?:split|cut)(?:\s+\w+){0,4}?\s+at\s+"
        r"(?:(-?\d+):(\d{2}(?:\.\d+)?)|(-?\d+(?:\.\d+)?)\s*"
        r"(?:s|sec|secs|second|seconds))\b", low) \
        or re.search(
            r"(-?\d+(?:\.\d+)?)\s*(?:s|sec|second|seconds)\s+"
            r"(?:par|pe|at)\s+(?:split|cut)\b", low)
    if m:
        if m.lastindex and m.lastindex >= 3 and m.group(3):
            cmd.split_at_s = float(m.group(3))
        elif m.lastindex and m.lastindex >= 2 and m.group(2) \
                and ":" in m.group(0):
            cmd.split_at_s = (int(m.group(1)) * 60
                              + float(m.group(2)))
        else:
            cmd.split_at_s = float(m.group(1))
        hinglish = re.search(
            r"\b([AB])\s+ko\s+\d+(?:\.\d+)?\s*"
            r"(?:s|sec|second)", raw, re.IGNORECASE)
        cmd.split_target = _target_letter(raw, "split") \
            or _target_letter(raw, "cut") or (
            hinglish.group(1).upper() if hinglish else "") or (
            "second" if re.search(
                r"(?:split|cut)(?:\s+\w+){0,2}?\s+second\b", low)
            else "first")
    if re.search(r"(?:delete|remove|hata\w*)\s+(?:the\s+)?"
                 r"(?:first part|pehla part|first segment|"
                 r"beginning|start|intro)", low) \
            or re.search(r"pehla part\s+(?:delete|hata)", low):
        cmd.delete_segment = "first"
    elif re.search(r"(?:delete|remove|hata\w*)\s+(?:the\s+)?"
                   r"(?:second part|dusra part|second segment)",
                   low):
        cmd.delete_segment = "second"

    # Trim: "trim 1 second off the end of B",
    # "B ke end se 1 second trim karo", word amounts too
    # ("do second trim karo", "trim two seconds").
    _word_num = {"ek": 1, "do": 2, "teen": 3, "char": 4,
                 "chaar": 4, "paanch": 5, "panch": 5,
                 "one": 1, "two": 2, "three": 3, "four": 4,
                 "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "nine": 9, "ten": 10}
    # Sign is preserved: "-5 second trim" must reach
    # validation as -5 (refused), never silently become +5.
    _amt = r"(-?\d+(?:\.\d+)?|" + "|".join(_word_num) + r")"
    m = re.search(
        r"(?:trim|shorten|reduce)(?:\s+\w+){0,4}?\s+"
        r"(?:by\s+)?" + _amt + r"\s*"
        r"(?:s|sec|second|seconds)\b",
        low) or re.search(
            _amt + r"\s*(?:s|sec|second|seconds)\s+"
            r"(?:trim|kato|kaato|cut|kaat|kam)\b", low)
    if m:
        token = m.group(1)
        cmd.trim_end_s = float(_word_num.get(token, token))
        cmd.trim_target = _target_letter(raw, "trim") \
            or _target_letter(raw, "end") or (
                "second" if re.search(
                    r"(?:shorten|trim|reduce)(?:\s+\w+){0,2}?"
                    r"\s+second\b", low)
                else "first" if re.search(
                    r"(?:shorten|trim|reduce)(?:\s+\w+){0,2}?"
                    r"\s+first\b", low)
                else "last")
        letter = re.search(
            r"end of\s+([AB])\b|([AB])\s+ke end", raw,
            re.IGNORECASE)
        if letter:
            cmd.trim_target = (letter.group(1)
                               or letter.group(2)).upper()
    # "minus 3 second kaato" / "3 second minus karo" names
    # an amount with no direction: shortening from the start
    # vs the end are different edits, so clarify instead of
    # fabricating an end trim.  A named direction
    # (shuru/aakhir/pehle/last/end) resolves it below.
    _minus_amt = re.search(
        r"\bminus\s+" + _amt +
        r"\s*(?:s|sec|second|seconds)\b", low) or re.search(
        _amt + r"\s*(?:s|sec|second|seconds)\s+minus\b", low)
    if _minus_amt:
        _start_dir = re.search(
            r"\b(?:shuru|shuruaat|beginning|start)\b", low)
        _end_dir = re.search(
            r"\b(?:aakhri|aakhiri|aakhir|last|end)\b", low)
        if _start_dir and not _end_dir:
            # Named start direction resolves the minus as a
            # start trim (split + delete first), never the
            # generic end trim the amount capture set.
            _tok = _minus_amt.group(1)
            cmd.split_at_s = float(_word_num.get(_tok, _tok))
            cmd.delete_segment = "first"
            cmd.trim_end_s = 0.0
        elif _end_dir and not _start_dir:
            _tok = _minus_amt.group(1)
            cmd.trim_end_s = float(_word_num.get(_tok, _tok))
            if cmd.trim_target not in ("A", "B"):
                cmd.trim_target = "last"
        elif not re.search(
                r"\b(?:pehle|first)\b", low):
            cmd.trim_end_s = 0.0
            cmd.clarify = (
                "Minus kitne second, aur kahan se -- shuru "
                "se kaatun ya aakhir se? Tell me the "
                "direction, phir main edit kar dunga.")
        # Start/end trims in Hinglish: "pehle 3 second kaato" is
    # split-at-3 + delete-first (existing capability, exact);
    # "aakhri 3 second kaato" is an end trim.  Word amounts too.
    _se_amt = r"(-?\d+(?:\.\d+)?|" + "|".join(_word_num) + r")"
    _start_trim = re.search(
        r"\b(?:pehle|shuru\s+ke|shuruaat\s+ke|first|"
        r"beginning|(?:shuru|shuruaat|start|beginning|intro)"
        r"\s+wala(?:\s+(?:hissa|part|portion))?|"
        r"(?:shuru|start|beginning)\s+(?:hissa|part))\s+"
        + _se_amt +
        r"\s*(?:s|sec|second|seconds)\s+"
        r"(?:kaato|kato|kaat\s+do|cut|trim|hatao|hata\s+do|"
        r"remove|delete)\b", low) or re.search(
        r"\b(?:cut|trim|remove|delete)\s+(?:the\s+)?"
        r"(?:first|pehle)\s+" + _se_amt +
        r"\s*(?:s|sec|second|seconds)\b", low)
    if _start_trim and cmd.split_at_s is None \
            and not cmd.delete_segment:
        _tok = _start_trim.group(1)
        cmd.split_at_s = float(_word_num.get(_tok, _tok))
        cmd.delete_segment = "first"
        if cmd.trim_end_s == cmd.split_at_s:
            # The generic amount+kaato trim capture read the
            # same seconds; this is one start edit, not both.
            cmd.trim_end_s = 0.0
    _dir_trim = re.search(
        r"\b(?P<dir>shuru|shuruaat|aakhir|aakhri|beginning|"
        r"start|intro|end)\s+(?:se|from)\b[^.]*?"
        r"(?P<amt>" + _se_amt[1:-1] +
        r")\s*(?:s|sec|second|seconds)\b", low) or re.search(
        r"(?P<amt>" + _se_amt[1:-1] +
        r")\s*(?:s|sec|second|seconds)\b[^.]*?"
        r"\b(?P<dir2>shuru|shuruaat|aakhir|aakhri|beginning|"
        r"start|intro|end)\s+(?:se|from)\b", low)
    if _dir_trim and re.search(
            r"\b(?:trim|kaato|kato|kaat|cut|hatao|hata|"
            r"remove|delete|minus|kam)\b", low):
        _dir = _dir_trim.groupdict().get("dir") or \
            _dir_trim.groupdict().get("dir2")
        _tok = _dir_trim.group("amt")
        _secs = float(_word_num.get(_tok, _tok))
        if _dir in ("shuru", "shuruaat", "beginning",
                    "start", "intro"):
            if cmd.split_at_s is None:
                cmd.split_at_s = _secs
                cmd.delete_segment = "first"
            if cmd.trim_end_s == _secs:
                cmd.trim_end_s = 0.0
        else:
            cmd.trim_end_s = _secs
            if cmd.trim_target not in ("A", "B"):
                cmd.trim_target = "last"
    _end_trim = re.search(
        r"\b(?:aakhri|aakhiri|last|end\s+ke|"
        r"(?:aakhir|aakhri|end|last)\s+wala"
        r"(?:\s+(?:hissa|part|portion))?)\s+" + _se_amt +
        r"\s*(?:s|sec|second|seconds)\s+"
        r"(?:kaato|kato|kaat\s+do|cut|trim|hatao|hata\s+do|"
        r"remove|delete)\b", low) or re.search(
        r"\b(?:cut|trim|remove|delete)\s+(?:the\s+)?"
        r"(?:last|aakhri)\s+" + _se_amt +
        r"\s*(?:s|sec|second|seconds)\b", low)
    if _end_trim and not cmd.trim_end_s:
        _tok = _end_trim.group(1)
        cmd.trim_end_s = float(_word_num.get(_tok, _tok))
        cmd.trim_target = "last"
    # Middle direction ("beech se 2 second kaato", "middle
    # se kaato", "beech wala hissa 3 second hatao",
    # "darmiyan se 3 second kaato", "darmiyan wala hissa
    # hatao") names a place this editor cannot cut from
    # without a split point: clarify instead of silently
    # trimming the end, which is a different edit.  A split
    # already captured ("beech mein 5 second par split
    # karo") is exact and keeps its plan.
    if not cmd.clarify and cmd.split_at_s is None \
            and re.search(
                r"\b(?:beech|beechon|bich|bichon|darmiyan|"
                r"darmiyaan|darmyaan|madhya|middle|midway|"
                r"center|centre|central|midpoint|mid-point)\b"
                r"[^.]*\b(?:trim|kaato|kato|kaat|cut|hatao|"
                r"hata|remove|delete|minus)\b", low) \
            and not re.search(
                r"\b(?:shuru|shuruaat|start|beginning|aakhir|"
                r"aakhri|end)\s+(?:se|from|wala)\b", low):
        cmd.trim_end_s = 0.0
        cmd.clarify = (
            "Beech se kaatne ke liye split point batao -- "
            "kis second par split karke kaunsa part hataun? "
            "Shuru se ya aakhir se trim hai to woh bhi bata "
            "do, phir main edit kar dunga.")
    # A requested trim/split with no amount/time is a question,
    # never a fabricated zero-second edit.
    if not cmd.clarify and cmd.trim_end_s == 0 \
            and cmd.split_at_s is None and re.search(
            r"\b(?:trim|shorten|kato|kaato|kaat|cut)\b", low) \
            and not re.search(r"\btransition\b", low):
        cmd.clarify = (
            "Cut/trim kitna karun -- kitne second, aur shuru "
            "se, aakhir se, ya kis second par split? Tell me "
            "the amount or split point, then I will edit and "
            "export it.")
    elif cmd.split_at_s is None and re.search(
            r"\bsplit\b", low) and not re.search(
            r"\btransition\b", low):
        cmd.clarify = (
            "Split kis second par karun? Tell me the split "
            "time in seconds, then I will edit it.")

    m = re.search(r"\b([a-z][a-z ]{0,20}?)\s+transition\b", low)
    if m:
        name = m.group(1).strip()
        for prefix in ("add a ", "add an ", "add ", "a ", "an ",
                       "the ", "ek "):
            if name.startswith(prefix):
                name = name[len(prefix):].strip()
        cmd.transition = name
    elif re.search(r"\bcross[-\s]?fade\b", low) or re.search(
            r"\btransition\s+(?:lagao|laga do)\b", low):
        # Crossfade is the dissolve tile in CapCut's free set.
        cmd.transition = "dissolve"

    m = re.search(
        r"(?:add (?:the )?(?:text|title|caption)|text|title|"
        r"caption|likho)\s+[\"']([^\"']+)[\"']",
        raw, re.IGNORECASE) or re.search(
        # Verb between noun and quote: "text lagao 'hello'",
        # "title laga do \"my vlog\"".
        r"(?:text|title|caption)\s+"
        r"(?:lagao|laga do|add karo|add kar do|likho)\s+"
        r"[\"']([^\"']+)[\"']", raw, re.IGNORECASE) or re.search(
        # Quote first: "'happy birthday' text lagao".
        r"[\"']([^\"']+)[\"']\s+(?:text|title|caption)\s+"
        r"(?:lagao|laga do|add karo)", raw, re.IGNORECASE)
    if not m:
        m = re.search(
            r"add (?:the )?text\s+(.+?)(?:\s+at the start|"
            r"\s+shuru mein|,|\s+and set\b|\s+aur\b|$)",
            raw, re.IGNORECASE) \
            or re.search(
                r"\btext\s+(.+?)\s+(?:lagao|laga do)\b",
                raw, re.IGNORECASE) \
            or re.search(
                # Verb first, unquoted value: "text lagao
                # NAMASTE", "title laga do my vlog".
                r"\b(?:text|title|caption)\s+"
                r"(?:lagao|laga do|add karo|add kar do|"
                r"likho)\s+(?P<t>[A-Za-z0-9][A-Za-z0-9 !?-]*?)"
                r"(?:\s+aur\b|\s+and\b|,|$)",
                raw, re.IGNORECASE)
    if m:
        cmd.text = (m.groupdict().get("t")
                    or m.group(1)).strip(" \"'")

    if re.search(r"(?:volume|audio)[^,]{0,30}\b"
                 r"(?:half|aadha|aadhi)\b",
                 low) or re.search(
                     r"\b(?:half|aadha)\b[^,]{0,20}"
                     r"(?:volume|audio)", low):
        cmd.volume_fraction = 0.5
    else:
        m = re.search(
            r"(?:volume|audio)[^,]{0,30}?(\d{1,3})\s*"
            r"(?:%|percent)", low)
        if m:
            cmd.volume_fraction = min(100, int(m.group(1))) / 100
    if cmd.volume_fraction is not None:
        cmd.volume_target = _target_letter(raw, "volume") \
            or _target_letter(raw, "audio") or (
                "second" if re.search(
                    r"second(?:\s+\w+){0,2}?\s+(?:volume|audio)\b",
                    low)
                else "first" if re.search(
                    r"first(?:\s+\w+){0,2}?\s+(?:volume|audio)\b",
                    low)
                else "last")
        letter = re.search(r"set\s+([AB])(?:'s)?\s+volume", raw,
                           re.IGNORECASE)
        if letter:
            cmd.volume_target = letter.group(1).upper()

    _aspect_dims = {"9:16": (720, 1280), "16:9": (1280, 720),
                    "1:1": (1080, 1080), "4:5": (1080, 1350),
                    "3:4": (1080, 1440), "4:3": (1280, 960)}
    _am = re.search(r"\b(9\s*:\s*16|16\s*:\s*9|1\s*:\s*1|"
                    r"4\s*:\s*5|3\s*:\s*4|4\s*:\s*3)\b", low)
    if _am:
        cmd.aspect = re.sub(r"\s+", "", _am.group(1))
        cmd.width, cmd.height = _aspect_dims[cmd.aspect]
    m = re.search(r"(\d{3,4})\s*x\s*(\d{3,4})", low)
    if m:
        cmd.width, cmd.height = int(m.group(1)), int(m.group(2))
    elif re.search(r"\b1080p\b", low):
        cmd.width, cmd.height = 1920, 1080
    elif re.search(r"\b720p\b", low):
        cmd.width, cmd.height = 1280, 720
    elif re.search(r"\b480p\b", low):
        cmd.width, cmd.height = 854, 480
    if cmd.aspect in ("9:16", "4:5", "3:4") \
            and cmd.width > cmd.height:
        cmd.width, cmd.height = cmd.height, cmd.width
    m = re.search(r"(\d{2,3})\s*fps\b", low)
    if m:
        cmd.fps = float(m.group(1))

    # Requested-but-uncaptured edits must clarify, never
    # validate as an empty/partial command that reports
    # success without doing the asked edit.  Quoted overlay
    # text is not an instruction, so it is stripped first.
    if not cmd.clarify:
        unquoted = re.sub(r'"[^"]*"|\'[^\']*\'', " ", low)
        export_name = re.search(
            r"\bexport\s+(?:as|named|name)\s+(\S+)", unquoted)
        if export_name and (
                "/" in export_name.group(1)
                or "\\" in export_name.group(1)
                or ".." in export_name.group(1)):
            cmd.clarify = (
                "Export naam me path ya '..' nahi chalega. "
                "Sirf plain file naam do, jaise final.mp4, "
                "phir main export kar dunga.")
        elif re.search(r"\b(?:delete|remove|hata\w*)\b",
                       unquoted) \
                and not cmd.delete_segment \
                and not cmd.trim_end_s \
                and "watermark" not in unquoted:
            cmd.clarify = (
                "Kaunsa part delete karun? Split time ke saath "
                "batao, jaise '2 second par split karke pehla "
                "part delete karo', phir main edit kar dunga.")
        else:
            unsupported = None
            for pattern, label in (
                    (r"\b(?:speed|velocity|slow[-\s]?motion|"
                     r"fast[-\s]?forward)\b", "speed change"),
                    (r"\b(?:reverse|ulta)\b",
                     "Reverse (ulta) edit"),
                    (r"\b(?:rotate|rotation|crop|"
                     r"freeze|zoom|blur|mask|keyframe)\b",
                     "that edit"),
                    (r"\b(?:filter|sticker|subtitle|"
                     r"captions?|chroma|green\s+screen|"
                     r"stabilis\w+|stabiliz\w+)\b", "that edit"),
                    (r"\beffects?\b", "effect"),
                    (r"\bbackground\s+music\b|\bbgm\b",
                     "background music")):
                if re.search(pattern, unquoted):
                    # "dissolve effect" with the transition
                    # captured is that transition, not an
                    # extra uncaptured effect.
                    if label == "effect" and cmd.transition:
                        continue
                    # "caption lagao 'yo'" captured overlay
                    # text; that is not a subtitles request.
                    if "caption" in pattern and cmd.text:
                        continue
                    unsupported = label
                    break
            if unsupported:
                cmd.clarify = (
                    f"{unsupported.capitalize()} abhi main "
                    "CapCut me reliably nahi kar sakta, isliye "
                    "galat edit nahi karunga. Split, trim, "
                    "transition, text ya volume batao to woh "
                    "kar dunga.")
            elif _am and not (cmd.split_at_s is not None
                      or cmd.delete_segment or cmd.trim_end_s
                      or cmd.transition or cmd.text
                      or cmd.volume_fraction is not None
                      or cmd.export_path
                      or re.search(r"\b(?:export|import)\b",
                                   unquoted)):
                cmd.clarify = (
                    f"{cmd.aspect} aspect samajh gaya, lekin "
                    "kaunsi video par aur kya edit karun? Input "
                    "file ke saath split, trim, transition, text "
                    "ya volume batao, phir main "
                    f"{cmd.aspect} me edit aur export kar dunga.")
            elif not (cmd.split_at_s is not None
                      or cmd.delete_segment or cmd.trim_end_s
                      or cmd.transition or cmd.text
                      or cmd.volume_fraction is not None
                      or cmd.export_path
                      or re.search(r"\b(?:export|import)\b",
                                   unquoted)):
                cmd.clarify = (
                    "CapCut me kya edit karun? Split, trim, "
                    "transition, text ya volume ke saath batao, "
                    "phir main edit aur export kar dunga.")
    return cmd


# ----------------------------------------------------------- discovery
_CONTROL_ALIASES: Dict[str, Tuple[str, ...]] = {
    "create_project": ("create project", "+ new project",
                       "new project", "create"),
    "media": ("media",), "audio": ("audio",),
    "text_tab": ("text",), "captions": ("captions",),
    "effects": ("effects",), "transitions": ("transitions",),
    "filters": ("filters",), "stickers": ("stickers",),
    "add_text": ("add text", "default text", "+ add text"),
    "import": ("import", "+ import"),
    "export": ("export",),
    "split": ("split",), "magnet": ("magnet",),
    "snap": ("auto snapping", "snap", "snapping"),
    "timeline": ("timeline",),
    "player": ("player", "preview", "program monitor"),
    "basic": ("basic",),
    "project_settings": ("project settings", "settings"),
    "close": ("close", "dismiss", "not now", "skip"),
    "open_dialog": ("open",),
    "file_name": ("file name", "filename", "name"),
    "mp4": ("mp4",), "h264": ("h.264", "h264"),
}
_PRO_NAME = re.compile(r"\bpro\b|\bpremium\b|\bupgrade\b|"
                       r"\bfree trial\b|\bwatermark\b",
                       re.IGNORECASE)
_BLOCKING_NAME = re.compile(
    r"sign in|log in|free trial|upgrade to|update available|"
    r"welcome to capcut|get pro", re.IGNORECASE)
_VOLUME_NAME = re.compile(r"^volume(?:\s+(\d{1,3})\s*%)?$",
                          re.IGNORECASE)


def _norm(name: str) -> str:
    return " ".join(str(name or "").strip().lower().split())


@dataclass
class CapCutDiscovery:
    controls: Dict[str, PaintElement] = field(default_factory=dict)
    ambiguous: List[str] = field(default_factory=list)
    clips: List[PaintElement] = field(default_factory=list)
    bin_items: List[PaintElement] = field(default_factory=list)
    volume_slider: Optional[PaintElement] = None
    volume_value: Optional[float] = None
    transition_tiles: Dict[str, PaintElement] = field(
        default_factory=dict)
    pro_names: List[str] = field(default_factory=list)
    blocking_names: List[str] = field(default_factory=list)
    text_elements: List[PaintElement] = field(default_factory=list)
    transition_markers: List[PaintElement] = field(
        default_factory=list)
    names_seen: List[str] = field(default_factory=list)
    process: str = ""
    title: str = ""
    truncated: bool = False
    # Every observed element (incl. unnamed/disabled), kept
    # only for the preflight dump; summary() stays lean.
    all_elements: List[PaintElement] = field(
        default_factory=list, repr=False)

    @property
    def is_capcut(self) -> bool:
        # A known non-CapCut process (browser tab titled
        # "CapCut tutorial") is not CapCut.
        process = self.process if isinstance(self.process, str) else ""
        title = self.title if isinstance(self.title, str) else ""
        if process:
            # Bare name or path-qualified process both count;
            # a lookalike name does not.
            leaf = process.replace("\\", "/").rstrip("/").split("/")[-1]
            return leaf.lower() == "capcut.exe"
        return "capcut" in title.lower()

    @property
    def timeline(self) -> Optional[Rect]:
        el = self.controls.get("timeline")
        return el.bounds if el is not None else None

    @property
    def editor_ready(self) -> bool:
        return self.timeline is not None \
            and "export" in self.controls \
            and bool({"media", "transitions", "text_tab"}
                     & set(self.controls))

    @property
    def home_ready(self) -> bool:
        return "create_project" in self.controls \
            and not self.editor_ready

    def bin_item(self, filename: str) -> Optional[PaintElement]:
        if not isinstance(filename, str) \
                or not isinstance(self.bin_items, (list, tuple)) \
                or len(self.bin_items) > 5000:
            # Uniqueness inside a truncated prefix is not
            # uniqueness: a duplicate past the cap is unknown.
            return None
        hits = [e for e in self.bin_items
                if isinstance(getattr(e, "name", None), str)
                and _norm(e.name) == _norm(filename)]
        return hits[0] if len(hits) == 1 else None

    def sorted_clips(self) -> List[PaintElement]:
        def _ok(c):
            b = getattr(c, "bounds", None)
            return b is not None and all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and v == v and abs(v) != float("inf")
                for v in (getattr(b, "x", None),
                          getattr(b, "y", None)))
        return sorted(
            [c for c in self.clips[:5000] if _ok(c)],
            key=lambda c: (round(c.bounds.y / 8), c.bounds.x))

    def summary(self) -> dict:
        from friday.secrets_text import redact
        def _name(value):
            return redact(value[:200])[:200] \
                if isinstance(value, str) else ""
        return {
            "process": _name(self.process),
            "title": _name(self.title),
            "editor_ready": self.editor_ready,
            "home_ready": self.home_ready,
            "controls": sorted(self.controls),
            "ambiguous": [_name(a) for a in self.ambiguous[:100]],
            "clips": [_name(c.name) for c in self.sorted_clips()],
            "bin": [_name(b.name) for b in self.bin_items[:100]],
            "pro_names": [_name(n) for n in self.pro_names[:100]],
            "blocking": [_name(n)
                         for n in self.blocking_names[:100]],
            "truncated": self.truncated is True,
            "names_seen": [_name(n) for n in self.names_seen[:80]],
        }

    def dump(self) -> dict:
        """Full preflight dump with duplicate counts. Element
        values are never dumped: a value can be private text,
        so only its length is evidence here."""
        from collections import Counter
        from friday.secrets_text import redact
        def _name(value):
            return redact(value[:200])[:200] \
                if isinstance(value, str) else ""
        elements = self.all_elements[:5000] \
            if isinstance(self.all_elements, (list, tuple)) else []
        counts = Counter(_name(e.name.strip())
                         for e in elements
                         if isinstance(getattr(e, "name", None), str)
                         and e.name.strip())
        out = self.summary()
        out.update({
            "names_seen": [_name(n) for n in self.names_seen[:500]],
            "element_count": len(elements),
            "unnamed_count": sum(
                1 for e in elements
                if not isinstance(getattr(e, "name", None), str)
                or not e.name.strip()),
            "disabled_count": sum(
                1 for e in elements
                if getattr(e, "enabled", None) is not True),
            "zero_bounds_count": sum(
                1 for e in elements
                if getattr(e, "bounds", None) is None
                or not isinstance(getattr(e.bounds, "w", None),
                                  (int, float))
                or not isinstance(getattr(e.bounds, "h", None),
                                  (int, float))
                or e.bounds.w <= 0 or e.bounds.h <= 0),
            "duplicate_names": {
                name: n for name, n in sorted(counts.items())
                if n > 1},
            "volume_value": self.volume_value
            if isinstance(self.volume_value, (int, float))
            and not isinstance(self.volume_value, bool)
            and self.volume_value == self.volume_value
            and abs(self.volume_value) != float("inf") else None,
            "elements": [{
                "name": _name(getattr(e, "name", "")),
                "role": _name(getattr(e, "role", "")),
                "enabled": getattr(e, "enabled", None) is True,
                # Only a bare numeric/percent read-back is dumped;
                # any other value is length-only evidence.
                "value": e.value if isinstance(
                    getattr(e, "value", None), str)
                and re.fullmatch(r"-?\d+(?:\.\d+)?%?",
                                 e.value.strip()) else "",
                "value_chars": len(e.value)
                if isinstance(getattr(e, "value", None), str) else 0,
                "bounds": ([e.bounds.x, e.bounds.y,
                            e.bounds.w, e.bounds.h]
                           if getattr(e, "bounds", None) is not None
                           and all(isinstance(
                               getattr(e.bounds, attr, None),
                               (int, float))
                               and not isinstance(
                                   getattr(e.bounds, attr, None), bool)
                               for attr in ("x", "y", "w", "h"))
                           else None),
            } for e in elements],
        })
        return out


def discover_capcut(elements: Sequence[PaintElement], *,
                    process: str = "", title: str = "",
                    truncated: bool = False) -> CapCutDiscovery:
    """Classify observed CapCut controls. Exact-unique names
    only; duplicates land in ``ambiguous`` and are never
    clicked. Clips are elements named ``Clip ...``; bin items
    are bare video filenames (real names unverified until the
    PC dump -- refusal carries names_seen either way)."""
    if not isinstance(elements, (list, tuple)):
        elements = []
    # Bounded slices only (see discover_paint): count the
    # overflow, scan at most one extra cap-sized window.
    overflow_total = max(0, len(elements) - 5000)
    overflow = elements[5000:10000]
    elements = list(elements[:5000])
    disc = CapCutDiscovery(
        process=process[:200] if isinstance(process, str) else "",
        title=title[:500] if isinstance(title, str) else "",
                           truncated=truncated is True
                           or overflow_total > 0,
                           all_elements=elements)
    named = [e for e in elements
             if isinstance(getattr(e, "name", None), str)
             and e.name.strip() and e.enabled is True]
    disc.names_seen = sorted(
        {e.name.strip()[:200] for e in named})[:500]
    disc.pro_names = sorted({e.name.strip()[:200] for e in named
                             if _PRO_NAME.search(e.name)})[:100]
    disc.blocking_names = sorted(
        {e.name.strip()[:200] for e in named
         if _BLOCKING_NAME.search(e.name)})[:100]
    for key, aliases in _CONTROL_ALIASES.items():
        hits = [e for e in named if _norm(e.name) in aliases]
        if len(hits) == 1:
            disc.controls[key] = hits[0]
        elif len(hits) > 1:
            disc.ambiguous.append(key)
    for e in named:
        name = _norm(e.name)
        if name.startswith("clip ") and e.bounds:
            disc.clips.append(e)
        elif Path(name).suffix in VIDEO_EXTS and e.bounds:
            disc.bin_items.append(e)
        elif name.startswith("transition ") and e.bounds:
            disc.transition_markers.append(e)
        elif name.startswith("text ") and e.bounds:
            disc.text_elements.append(e)
        elif name in FREE_TRANSITIONS and e.bounds:
            if name in disc.transition_tiles:
                disc.ambiguous.append(f"transition:{name}")
                del disc.transition_tiles[name]
            else:
                disc.transition_tiles[name] = e
    overflow_volume = False
    if overflow:
        if overflow_total > 5000:
            # Bounded scan: huge overflow makes exact-unique
            # claims unknown across every collection.
            disc.controls = {}
            disc.clips = []
            disc.bin_items = []
            disc.transition_tiles = {}
            disc.text_elements = []
            disc.transition_markers = []
            if "truncated" not in disc.ambiguous:
                disc.ambiguous.append("truncated")
            overflow_volume = True
            extra = []
        else:
            extra = [_norm(e.name) for e in overflow
                     if isinstance(getattr(e, "name", None), str)
                     and getattr(e, "enabled", None) is True]
        extra_set = set(extra)
        for key, aliases in _CONTROL_ALIASES.items():
            if key in disc.controls and any(
                    n in aliases for n in extra):
                del disc.controls[key]
                if key not in disc.ambiguous:
                    disc.ambiguous.append(key)
        for attr in ("clips", "bin_items", "text_elements",
                     "transition_markers"):
            kept = []
            for e in getattr(disc, attr):
                if _norm(e.name) in extra_set:
                    marker = f"{attr}:{_norm(e.name)}"
                    if marker not in disc.ambiguous:
                        disc.ambiguous.append(marker)
                else:
                    kept.append(e)
            setattr(disc, attr, kept)
        for name in list(disc.transition_tiles):
            if name in extra_set:
                del disc.transition_tiles[name]
                marker = f"transition:{name}"
                if marker not in disc.ambiguous:
                    disc.ambiguous.append(marker)
        overflow_volume = overflow_volume or any(
            _VOLUME_NAME.match(n) for n in extra)
    sliders = [e for e in named if _VOLUME_NAME.match(_norm(e.name))
               and e.bounds]
    if overflow_volume:
        sliders = sliders + sliders[:1]  # duplicate past cap
    if len(sliders) == 1:
        disc.volume_slider = sliders[0]
        m = _VOLUME_NAME.match(_norm(sliders[0].name))
        if m and m.group(1):
            _v = int(m.group(1)) / 100.0
            disc.volume_value = _v if 0.0 <= _v <= 1.0 else None
        else:
            # Real sliders often carry the number in the UIA
            # Value pattern ("50", "50%", "0.5"), not the name.
            _raw_value = sliders[0].value \
                if isinstance(sliders[0].value, str) else ""
            vm = re.fullmatch(
                r"\s*(-?\d+(?:\.\d+)?)\s*(%?)\s*", _raw_value)
            if vm:
                raw_v = float(vm.group(1))
                _v = raw_v / 100.0 \
                    if vm.group(2) or raw_v > 1.0 else raw_v
                disc.volume_value = _v if 0.0 <= _v <= 1.0 else None
    elif len(sliders) > 1:
        disc.ambiguous.append("volume")
    return disc


# ---------------------------------------------------------- calibration
@dataclass
class TimelineCalibration:
    """px-per-second from an observed clip rect + probed
    duration. ``origin_x`` is the pixel of timeline t=0."""
    px_per_sec: float
    origin_x: float
    clip_name: str = ""

    @classmethod
    def from_clip(cls, clip: PaintElement, duration_s: float,
                  *, timeline_start_s: float = 0.0
                  ) -> "TimelineCalibration":
        import math
        if clip.bounds is None or clip.bounds.w < 8 or any(
                isinstance(v, bool) or not isinstance(v, (int, float))
                or not math.isfinite(float(v)) for v in (
                    clip.bounds.x, clip.bounds.w, duration_s,
                    timeline_start_s)):
            raise MotorRefusal(
                f"clip {clip.name!r} rect too small to calibrate")
        if duration_s <= 0:
            raise MotorRefusal(
                "clip duration unknown; cannot calibrate "
                "px-per-second")
        px = clip.bounds.w / duration_s
        if not 2.0 <= px <= 4000.0:
            raise MotorRefusal(
                f"implausible timeline scale {px:.1f}px/s; "
                "refusing calibrated drags")
        return cls(px_per_sec=px,
                   origin_x=clip.bounds.x
                   - timeline_start_s * px,
                   clip_name=clip.name)

    def _checked(self, value, name):
        import math
        def _fin(v):
            try:
                return not isinstance(v, bool) and \
                    isinstance(v, (int, float)) and \
                    math.isfinite(float(v))
            except OverflowError:
                return False
        if not _fin(value) or not _fin(self.px_per_sec) \
                or self.px_per_sec <= 0 or not _fin(self.origin_x):
            raise MotorRefusal(f"{name} is not finite/calibrated")
        return float(value)

    def x_for_time(self, t_s: float) -> float:
        return self.origin_x + self._checked(t_s, "time") \
            * self.px_per_sec

    def time_for_x(self, x: float) -> float:
        return (self._checked(x, "x") - self.origin_x) \
            / self.px_per_sec

    def delta_px(self, seconds: float) -> float:
        return self._checked(seconds, "seconds") * self.px_per_sec

    def to_dict(self) -> dict:
        return {"px_per_sec": round(self.px_per_sec, 2),
                "origin_x": round(self.origin_x, 1),
                "clip": self.clip_name}


# ------------------------------------------------------------ plan bits
def _click_plan(element: PaintElement, label: str) -> MotorPlan:
    if element.bounds is None:
        raise MotorRefusal(f"{label}: control has no bounds")
    return MotorPlan(
        name=label, delivery="foreground", space="screen",
        steps=[MotorStep("click", label=label,
                         point=element.bounds.center)])


def _key_plan(key: str, label: str) -> MotorPlan:
    return MotorPlan(
        name=label, delivery="foreground", space="screen",
        steps=[MotorStep("key", label=label, text=key),
               MotorStep("observe", label="re-observe",
                         checkpoint="capcut")])


def playhead_plan(disc: CapCutDiscovery,
                  calib: TimelineCalibration,
                  at_s: float) -> MotorPlan:
    """Click the ruler strip of the observed timeline at the
    calibrated x for ``at_s``. Outside the timeline = refusal
    (zoom/scroll state unknown, never assumed)."""
    timeline = disc.timeline
    if timeline is None:
        raise MotorRefusal("timeline not observed; refusing "
                           "blind playhead placement")
    x = calib.x_for_time(at_s)
    if not timeline.x <= x <= timeline.right:
        raise MotorRefusal(
            f"playhead {at_s:.2f}s maps to x={x:.0f}, outside "
            f"observed timeline {timeline.x:.0f}.."
            f"{timeline.right:.0f} (zoom/scrolled?); refusing")
    return MotorPlan(
        name=f"playhead to {at_s:.2f}s", delivery="foreground",
        space="screen",
        steps=[MotorStep(
            "click", label=f"ruler at {at_s:.2f}s",
            point=(x, timeline.y + min(10.0, timeline.h / 4)))])


def trim_end_plan(clip: PaintElement,
                  calib: TimelineCalibration,
                  trim_s: float) -> MotorPlan:
    if clip.bounds is None:
        raise MotorRefusal("trim clip has no bounds")
    import math
    if isinstance(trim_s, bool) or not isinstance(
            trim_s, (int, float)) or not math.isfinite(
            float(trim_s)) or trim_s <= 0:
        raise MotorRefusal("trim amount must be positive")
    edge_x = clip.bounds.right - 3
    if calib.delta_px(trim_s) >= clip.bounds.w - 8:
        raise MotorRefusal(
            f"trim {trim_s}s would erase clip {clip.name!r}")
    return drag_drop_plan(
        (edge_x, clip.bounds.center[1]),
        (edge_x - calib.delta_px(trim_s),
         clip.bounds.center[1]),
        label=f"trim {clip.name} end by {trim_s:g}s")


def volume_plan(disc: CapCutDiscovery,
                fraction: float) -> MotorPlan:
    """Slider drag when the current value is read back, else a
    track click at the target fraction (position sent is not
    value set -- caller verifies read-back / exported RMS)."""
    import math
    if isinstance(fraction, bool) or not isinstance(
            fraction, (int, float)) or not math.isfinite(
            float(fraction)) or not 0.0 <= fraction <= 1.0:
        raise MotorRefusal("volume fraction outside 0..1")
    slider = disc.volume_slider
    if slider is None or slider.bounds is None:
        raise MotorRefusal(
            "volume slider not observed uniquely; refusing "
            f"blind volume change. Ambiguous: {disc.ambiguous}; "
            f"names: {disc.names_seen[:20]}")
    if disc.volume_value is not None:
        if abs(disc.volume_value - fraction) < 0.005:
            raise MotorRefusal(
                f"volume already {fraction:.0%}; no-op refused")
        return slider_plan(slider.bounds, disc.volume_value,
                           fraction, label="clip volume")
    track = slider.bounds
    x = track.x + fraction * track.w
    return MotorPlan(
        name=f"clip volume to {fraction:.0%}",
        delivery="foreground", space="screen",
        steps=[MotorStep("click", label="volume track",
                         point=(x, track.center[1]))])


# -------------------------------------------------------------- adapter
class CapCutSurfaceAdapter:
    """What the routine needs from a surface. Real adapter
    wraps DesktopSurface; simulated adapter models CapCut."""

    simulated = False

    def elements(self) -> List[PaintElement]:
        raise NotImplementedError

    def observe_elements(self) -> List[PaintElement]:
        """Pure observation for settle polls (motor15): no
        clicks or sleeps.  Defaults to elements(), which is
        already a pure UIA read for this surface."""
        return self.elements()

    def process(self) -> str:
        return ""

    def title(self) -> str:
        return ""

    def truncated(self) -> bool:
        return False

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
        # Explicit pacing API; non-finite/negative is a caller
        # bug, refused typed instead of hanging (poll14).
        if isinstance(seconds, bool) \
                or not isinstance(seconds, (int, float)) \
                or seconds != seconds \
                or seconds in (float("inf"), float("-inf")) \
                or seconds < 0 or seconds > 60:
            raise ValueError(f"wait seconds invalid: {seconds!r}")
        time.sleep(seconds)


@dataclass
class CapCutResult:
    ok: bool
    subject: str
    simulated: bool
    exported_path: str = ""
    steps_done: List[str] = field(default_factory=list)
    repairs: List[str] = field(default_factory=list)
    calibration: dict = field(default_factory=dict)
    verdict: dict = field(default_factory=dict)
    discovery: dict = field(default_factory=dict)
    error: str = ""
    # Typed settle partials (motor15): labels whose bounded
    # settle poll hit its deadline / discovery stayed
    # unknown.  Downstream verification still decided the
    # outcome; these record that the settle proved nothing.
    settle_timed_out: List[str] = field(default_factory=list)
    settle_error: List[str] = field(default_factory=list)

    def evidence(self) -> str:
        if self.ok is not True:
            return f"CapCut video edit failed: {self.error}"
        media = (self.verdict.get("media") or {})
        return (
            "evidence: CapCut video edit exported "
            f"{self.exported_path}; duration "
            f"{media.get('duration_s', 0):.2f}s; "
            f"{media.get('width')}x{media.get('height')} "
            f"{media.get('fps', 0):.0f}fps; bytes "
            f"{media.get('bytes', 0)}; checks "
            f"{self.verdict.get('checks_passed')}/"
            f"{self.verdict.get('checks_total')} passed; "
            f"{'simulated surface' if self.simulated else 'real CapCut'}; "
            f"steps {','.join(self.steps_done)}")


@dataclass
class _Segment:
    source: Path
    offset_s: float
    duration_s: float
    volume: float = 1.0


def _resolve_target(target: str, count: int,
                    inputs: Sequence[Path]) -> int:
    text = str(target or "last").strip()
    low = text.lower()
    if low in ("first", "a"):
        index = 0
    elif low in ("second", "b"):
        index = 1
    elif low == "last":
        index = count - 1
    else:
        index = next((i for i, p in enumerate(inputs)
                      if p.name.lower() == low), -1)
    if not 0 <= index < count:
        raise MotorRefusal(
            f"clip target {target!r} not among {count} clips")
    return index


def resolve_input_paths(command: CapCutCommand):
    """(input paths, folder path or None).

    A named relative folder ("from the jarvis-t23 folder")
    resolves against cwd, then the standard user folders
    (home/Desktop/Documents/Downloads/Videos/Pictures): the
    unique base containing every input wins; two such bases
    are ambiguous and refuse rather than guess which copy to
    edit. Absolute paths are taken as given.

    Home roots come from the environment as well as
    ``Path.home()``: on Windows ``Path.home()`` reads
    ``USERPROFILE`` and ignores ``HOME``, and known folders are
    commonly redirected under OneDrive, so all of ``HOME``,
    ``USERPROFILE``, ``Path.home()`` and the OneDrive roots are
    searched (duplicates deduped below, distinct copies still
    ambiguous).  ``%VAR%`` / ``$VAR`` in given paths expands."""
    def _expand(raw: str) -> Path:
        return Path(os.path.expandvars(raw)).expanduser()

    folder = _expand(command.folder) if command.folder else None
    names = [_expand(n) for n in command.inputs]
    if all(n.is_absolute() for n in names):
        missing = [str(n) for n in names if not n.is_file()]
        if missing:
            raise MotorRefusal(f"input not found: {missing}")
        return names, folder
    bases: List[Path] = []
    if folder is not None:
        if folder.is_absolute():
            bases = [folder]
        else:
            roots: List[Path] = []
            for var in ("HOME", "USERPROFILE"):
                if os.environ.get(var):
                    roots.append(Path(os.environ[var]))
            try:
                roots.append(Path.home())
            except (RuntimeError, OSError):
                pass
            onedrive = [Path(os.environ[var]) for var in
                        ("OneDrive", "OneDriveConsumer",
                         "OneDriveCommercial")
                        if os.environ.get(var)]
            bases = [Path.cwd() / folder]
            for root in roots:
                bases.append(root / folder)
                bases += [root / known / folder for known in
                          ("Desktop", "Documents", "Downloads",
                           "Videos", "Pictures")]
            for root in onedrive:
                bases += [root / known / folder for known in
                          ("Desktop", "Documents", "Downloads",
                           "Videos", "Pictures")]
    else:
        bases = [Path.cwd()]
    hits = []
    for base in bases:
        candidate = [n if n.is_absolute()
                     else base / n.name for n in names]
        if all(c.is_file() for c in candidate):
            hits.append((base, candidate))
    # Dedupe identical bases (cwd == home etc.).
    unique = []
    for base, candidate in hits:
        if all(base.resolve() != b.resolve()
               for b, _c in unique):
            unique.append((base, candidate))
    if len(unique) > 1:
        raise MotorRefusal(
            f"folder {command.folder!r} with all inputs found "
            f"in multiple places {[str(b) for b, _c in unique]}; "
            "refusing to guess which copy to edit")
    if unique:
        return unique[0][1], unique[0][0]
    raise MotorRefusal(
        f"inputs {command.inputs} not found"
        + (f" in folder {command.folder!r} (searched cwd + "
           "home/Desktop/Documents/Downloads/Videos/Pictures)"
           if folder is not None else ""))


def run_capcut(command: CapCutCommand,
               adapter: CapCutSurfaceAdapter, *,
               abort: Optional[AbortToken] = None,
               on_event: Optional[Callable[[dict], None]] = None,
               sleeper: Callable[[float], None] = time.sleep,
               clock: Callable[[], float] = time.monotonic,
               export_timeout_s: float = 180.0,
               ) -> CapCutResult:
    """Closed-loop CapCut edit. Every step re-observes and
    verifies before the next; any refusal stops with the
    discovery names attached and nothing further clicked."""
    result = CapCutResult(ok=False, subject=command.subject,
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

    def discover(observe: bool = False) -> CapCutDiscovery:
        disc = discover_capcut(
            adapter.observe_elements() if observe
            else adapter.elements(),
            process=adapter.process(),
            title=adapter.title(),
            truncated=adapter.truncated())
        result.discovery = disc.summary()
        return disc

    def _signature(disc: CapCutDiscovery):
        sig = element_signature(disc.all_elements)
        if sig is None:
            return None    # empty/failed scan: unknown
        return (sig, disc.process, disc.title, disc.truncated)

    def settle(label: str, timeout_s: float, *,
               conclusive=None, baseline=None,
               require_stable: bool = False
               ) -> CapCutDiscovery:
        """Bounded settle poll replacing a fixed adapter
        wait (motor15): deadline = the old wait, early
        return only on a conclusive postcondition or a
        changed-then-stable signature.  Timeout/unknown is
        typed on the result; the caller's downstream check
        on the returned discovery still decides."""
        kwargs = {}
        if baseline is not None:
            kwargs["baseline_signature"] = _signature(baseline)
        outcome = settle_poll(
            lambda: discover(observe=True),
            timeout_s=timeout_s, wait=adapter.wait,
            clock=clock,
            cancelled=abort if abort is not None else None,
            conclusive=conclusive,
            require_stable=require_stable,
            signature=_signature, **kwargs)
        if outcome.cancelled:
            result.settle_timed_out.append(
                f"{label}:cancelled")
            raise MotorRefusal(
                f"cancelled during settle: {label}")
        if outcome.timed_out:
            result.settle_timed_out.append(label)
            if outcome.settle_error:
                result.settle_error.append(
                    f"{label}: {outcome.settle_error}")
        if outcome.value is not None:
            return outcome.value
        # Discovery never succeeded: fall through to the
        # old single discover, which raises typed as before.
        return discover()

    def run_plan(plan: MotorPlan) -> None:
        executor = MotorExecutor(
            adapter.motor_backend(), abort=abort,
            on_event=on_event, key=adapter.press_key,
            type_text=adapter.type_text, sleeper=sleeper,
            clock=clock)
        motor = executor.execute(plan)
        if motor.ok is not True:
            raise MotorRefusal(
                f"{plan.name}: {motor.error or 'motor failed'}")

    def click_control(disc: CapCutDiscovery, key: str,
                      label: str) -> CapCutDiscovery:
        element = disc.controls.get(key)
        if element is None:
            raise MotorRefusal(
                f"{label}: control {key!r} not observed "
                f"uniquely (ambiguous {disc.ambiguous}); "
                f"names seen: {disc.names_seen[:30]}")
        _click(element)
        # Generic click: no known postcondition, so settle
        # only on changed-then-stable signature vs the
        # pre-click discovery; an unchanged UI (focus-only
        # click) runs the full old 0.4s and is typed.
        return settle(f"click:{key}", 0.4, baseline=disc)

    def refuse_blocking(disc: CapCutDiscovery,
                        where: str) -> CapCutDiscovery:
        if not disc.blocking_names:
            return disc
        if "close" in disc.controls:
            disc = click_control(disc, "close",
                                 f"dismiss popup at {where}")
            result.repairs.append(
                f"dismissed popup at {where} via named close")
        if disc.blocking_names:
            raise MotorRefusal(
                f"blocking dialog at {where}: "
                f"{disc.blocking_names}; refusing blind "
                "Esc/Enter on an unknown dialog. Names seen: "
                f"{disc.names_seen[:30]}")
        return disc

    try:
        validate_command(command)
        # -- preflight: files exist, durations known, no overwrite
        inputs, folder = resolve_input_paths(command)
        probes = [probe_media(p) for p in inputs]
        for path, info in zip(inputs, probes):
            if info.ok is not True:
                raise MotorRefusal(
                    f"input {path.name} probe failed: "
                    f"{info.error}")
        segments = [_Segment(p, 0.0, info.duration_s)
                    for p, info in zip(inputs, probes)]
        if command.export_path:
            export_path = Path(command.export_path).expanduser()
            if not export_path.is_absolute():
                base = folder or inputs[0].parent
                export_path = base / export_path
        else:
            export_path = (folder or inputs[0].parent) \
                / "jarvis-capcut-export.mp4"
        if export_path.exists():
            raise MotorRefusal(
                f"export target {export_path} already exists; "
                "refusing to overwrite")
        result.steps_done.append("preflight")

        # -- open / new project (never touch an existing edit)
        disc = refuse_blocking(discover(), "open")
        if disc.home_ready:
            disc = click_control(disc, "create_project",
                                 "create project")
            disc = refuse_blocking(disc, "create project")
        elif disc.editor_ready:
            if disc.clips:
                raise MotorRefusal(
                    "CapCut already has a project with clips "
                    f"{[c.name for c in disc.clips]}; refusing "
                    "to touch an existing edit")
            result.repairs.append(
                "editor already open and empty; reusing it")
        else:
            raise MotorRefusal(
                "CapCut screen not recognised (neither home "
                "nor editor zones observed); refusing blind "
                f"clicks. Names seen: {disc.names_seen[:30]}")
        if not disc.editor_ready:
            raise MotorRefusal(
                "editor zones (timeline/export/media) not "
                "observed after create project; names seen: "
                f"{disc.names_seen[:30]}")
        aspects = {m.group(0) for name in disc.names_seen
                   for m in [re.search(r"\b\d+:\d+\b", name)]
                   if m}
        if aspects and command.aspect not in aspects:
            raise MotorRefusal(
                f"project aspect {sorted(aspects)} != wanted "
                f"{command.aspect}; refusing to edit at the "
                "wrong aspect")
        result.steps_done.append("new_project")

        # -- import via the standard file dialog
        _key("ctrl+i")
        disc = refuse_blocking(settle(
            "import_dialog", 0.6,
            conclusive=lambda d: "open_dialog" in d.controls
            or "file_name" in d.controls,
            require_stable=True), "import")
        if "open_dialog" not in disc.controls \
                and "file_name" not in disc.controls:
            raise MotorRefusal(
                "import dialog not observed (no Open/File "
                "name control); refusing blind typing. Names "
                f"seen: {disc.names_seen[:30]}")
        _type(" ".join(
            f'"{p}"' for p in inputs))
        _key("enter")
        disc = refuse_blocking(settle(
            "import_bin", 0.8,
            # Dialog gone too: bin names alone could be
            # pre-existing from an earlier import while the
            # dialog is still open.
            conclusive=lambda d: all(
                d.bin_item(p.name) is not None
                for p in inputs)
            and "open_dialog" not in d.controls
            and "file_name" not in d.controls,
            require_stable=True), "after import")
        missing = [p.name for p in inputs
                   if disc.bin_item(p.name) is None]
        if missing:
            raise MotorRefusal(
                f"imported files not seen in media bin: "
                f"{missing}; names seen: {disc.names_seen[:30]}")
        result.steps_done.append("import")

        # -- drag bin -> timeline, one clip at a time
        for path in inputs:
            disc = discover()
            item = disc.bin_item(path.name)
            timeline = disc.timeline
            if item is None or item.bounds is None \
                    or timeline is None:
                raise MotorRefusal(
                    f"bin item/timeline for {path.name} not "
                    "observed; refusing blind drag")
            clips = disc.sorted_clips()
            if clips:
                last = clips[-1].bounds
                target = (last.right + 12, last.center[1])
            else:
                target = (timeline.x + 60, timeline.center[1])
            before = len(clips)
            run_plan(drag_drop_plan(
                item.bounds.center, target,
                label=f"drag {path.name} to timeline"))
            disc = settle(
                "drag_to_timeline", 0.4,
                conclusive=lambda d:
                    len(d.sorted_clips()) == before + 1,
                require_stable=True)
            if len(disc.sorted_clips()) != before + 1:
                raise MotorRefusal(
                    f"dragging {path.name} to the timeline "
                    f"did not add a clip ({before} -> "
                    f"{len(disc.sorted_clips())}); stopping")
        result.steps_done.append("timeline")

        clips = disc.sorted_clips()
        calib = TimelineCalibration.from_clip(
            clips[0], segments[0].duration_s)
        result.calibration = calib.to_dict()

        # -- split + delete segment
        if command.split_at_s is not None:
            index = _resolve_target(command.split_target,
                                    len(segments), inputs)
            seg = segments[index]
            if command.split_at_s >= seg.duration_s:
                raise MotorRefusal(
                    f"split at {command.split_at_s}s is beyond "
                    f"clip duration {seg.duration_s:.2f}s")
            timeline_t = sum(s.duration_s
                             for s in segments[:index]) \
                + command.split_at_s
            clips = disc.sorted_clips()
            run_plan(playhead_plan(disc, calib, timeline_t))
            run_plan(_click_plan(clips[index], "select clip"))
            before = len(clips)
            for attempt in (1, 2):
                _key("ctrl+b")
                disc = settle(
                    "split", 0.4,
                    conclusive=lambda d:
                        len(d.sorted_clips()) == before + 1,
                    require_stable=True)
                if len(disc.sorted_clips()) == before + 1:
                    break
                if attempt == 1:
                    # Text-focus trap: Esc, re-click clip, retry
                    # once. A second no-op is a refusal, and
                    # plain B (blade mode) is never pressed.
                    result.repairs.append(
                        "split no-op; Esc + re-select + retry")
                    _key("esc")
                    clips = disc.sorted_clips()
                    if index < len(clips):
                        run_plan(_click_plan(
                            clips[index], "re-select clip"))
            else:
                raise MotorRefusal(
                    "split produced no new segment after one "
                    "repair; refusing to continue blind")
            left = _Segment(seg.source, seg.offset_s,
                            command.split_at_s, seg.volume)
            right = _Segment(
                seg.source, seg.offset_s + command.split_at_s,
                seg.duration_s - command.split_at_s, seg.volume)
            segments[index:index + 1] = [left, right]
            result.steps_done.append("split")
            if command.delete_segment:
                drop = index if command.delete_segment == "first" \
                    else index + 1
                clips = disc.sorted_clips()
                run_plan(_click_plan(clips[drop],
                                     "select segment to delete"))
                _key("delete")
                disc = settle(
                    "delete_segment", 0.4,
                    conclusive=lambda d:
                        len(d.sorted_clips()) == before,
                    require_stable=True)
                if len(disc.sorted_clips()) != before:
                    raise MotorRefusal(
                        "delete did not remove the segment "
                        f"({len(disc.sorted_clips())} clips)")
                del segments[drop]
                # Magnet should close the gap; verify adjacency.
                clips = disc.sorted_clips()
                for a, b in zip(clips, clips[1:]):
                    gap = b.bounds.x - a.bounds.right
                    if gap > 4:
                        run_plan(drag_drop_plan(
                            b.bounds.center,
                            (b.bounds.center[0] - gap,
                             b.bounds.center[1]),
                            label="close timeline gap"))
                        disc = settle(
                            "close_gap", 0.4,
                            conclusive=lambda d:
                                len(d.sorted_clips()) >= 2
                                and all(
                                    y.bounds.x
                                    - x.bounds.right <= 4
                                    for x, y in zip(
                                        d.sorted_clips(),
                                        d.sorted_clips()[1:])),
                            require_stable=True)
                        clips = disc.sorted_clips()
                        gaps = [y.bounds.x - x.bounds.right
                                for x, y in zip(clips, clips[1:])]
                        if any(g > 4 for g in gaps):
                            raise MotorRefusal(
                                f"gap remains after delete "
                                f"({gaps}); refusing export "
                                "with a hole in the timeline")
                        result.repairs.append(
                            "closed post-delete gap by drag")
                result.steps_done.append("delete_segment")
            clips = disc.sorted_clips()
            if clips and segments:
                calib = TimelineCalibration.from_clip(
                    clips[0], segments[0].duration_s)
                result.calibration = calib.to_dict()

        # -- trim end (calibrated px, width-shrink verified)
        if command.trim_end_s > 0:
            index = _resolve_target(command.trim_target,
                                    len(segments), inputs)
            if command.trim_end_s >= segments[index].duration_s:
                raise MotorRefusal("trim would erase the clip")
            remaining_s = command.trim_end_s
            total_shrunk = 0.0
            for attempt in (1, 2):
                disc = discover()
                clips = disc.sorted_clips()
                clip = clips[index]
                width_before = clip.bounds.w
                run_plan(trim_end_plan(clip, calib,
                                       remaining_s))
                want_px = calib.delta_px(command.trim_end_s)
                disc = settle(
                    "trim", 0.4,
                    conclusive=lambda d: abs(
                        total_shrunk + width_before
                        - d.sorted_clips()[index].bounds.w
                        - want_px)
                    <= max(6.0, want_px * 0.25),
                    require_stable=True)
                clips = disc.sorted_clips()
                shrunk = width_before - clips[index].bounds.w
                total_shrunk += shrunk
                want = calib.delta_px(command.trim_end_s)
                if abs(total_shrunk - want) \
                        <= max(6.0, want * 0.25):
                    break
                if attempt == 1 and total_shrunk > want:
                    result.repairs.append(
                        "trim overshoot; Ctrl+Z + recalibrate "
                        "+ retry once")
                    baseline_disc = disc
                    _key("ctrl+z")
                    disc = settle("trim_undo", 0.4,
                                  baseline=baseline_disc)
                    clips = disc.sorted_clips()
                    calib = TimelineCalibration.from_clip(
                        clips[0], segments[0].duration_s)
                    result.calibration = calib.to_dict()
                    remaining_s = command.trim_end_s
                    total_shrunk = 0.0
                    continue
                if attempt == 1 and 0 < total_shrunk < want:
                    # Undershoot (edge grabbed late / snap):
                    # drag only the remaining calibrated delta.
                    result.repairs.append(
                        "trim undershoot; dragging remaining "
                        "delta once")
                    remaining_s = (want - total_shrunk) \
                        / calib.px_per_sec
                    continue
                raise MotorRefusal(
                    f"trim width change {total_shrunk:.0f}px != "
                    f"calibrated {want:.0f}px; refusing to "
                    "claim the trim")
            segments[index].duration_s -= command.trim_end_s
            result.steps_done.append("trim")

        # -- transition (free tile only, marker verified)
        if command.transition:
            if len(segments) < 2:
                raise MotorRefusal(
                    "transition needs two timeline clips")
            disc = discover()
            if "transitions" in disc.controls:
                disc = click_control(disc, "transitions",
                                     "transitions tab")
            tile = disc.transition_tiles.get(
                command.transition.lower())
            if tile is None:
                pro = [n for n in disc.pro_names
                       if command.transition.lower()
                       in n.lower()]
                raise MotorRefusal(
                    f"free {command.transition!r} transition "
                    "tile not observed uniquely"
                    + (f"; only Pro-badged seen: {pro}"
                       if pro else "")
                    + f"; names seen: {disc.names_seen[:30]}")
            clips = disc.sorted_clips()
            join_x = clips[0].bounds.right
            run_plan(drag_drop_plan(
                tile.bounds.center,
                (join_x, clips[0].bounds.center[1]),
                label=f"drag {command.transition} to join"))
            disc = settle(
                "transition", 0.4,
                conclusive=lambda d:
                    bool(d.transition_markers))
            if not disc.transition_markers:
                raise MotorRefusal(
                    "transition marker not observed at the "
                    "join after drag; refusing to claim it "
                    "attached")
            result.steps_done.append("transition")

        # -- overlay text (free default text only)
        if command.text:
            disc = discover()
            if "add_text" in disc.controls:
                disc = click_control(disc, "add_text", "add text")
            elif "text_tab" in disc.controls:
                disc = click_control(disc, "text_tab", "text tab")
                if "add_text" in disc.controls:
                    disc = click_control(disc, "add_text",
                                         "add text")
                else:
                    baseline_disc = disc
                    _key("ctrl+t")
                    disc = settle("add_text_key", 0.4,
                                  baseline=baseline_disc)
            else:
                baseline_disc = disc
                _key("ctrl+t")
                disc = settle("add_text_key", 0.4,
                              baseline=baseline_disc)
            disc = refuse_blocking(disc, "add text")
            _type(command.text)
            # Conclusive text-seen settle before Esc commits:
            # if the text element is already observed stable,
            # Esc now; if it only appears on commit, this
            # times out typed at the old 0.4s and the
            # post-Esc discovery below still decides.
            settle(
                "type_text", 0.4,
                conclusive=lambda d: any(
                    command.text.lower() in e.name.lower()
                    for e in d.text_elements) or any(
                    command.text.lower() == n.lower()
                    for n in d.names_seen),
                require_stable=True)
            _key("esc")
            disc = discover()
            seen = any(command.text.lower() in e.name.lower()
                       for e in disc.text_elements) or any(
                           command.text.lower() == n.lower()
                           for n in disc.names_seen)
            if not seen:
                raise MotorRefusal(
                    f"text {command.text!r} not observed after "
                    "typing; refusing to claim it is on the "
                    f"timeline. Names: {disc.names_seen[:30]}")
            clips = disc.sorted_clips()
            if clips:  # restore clip focus (Ctrl+B trap guard)
                run_plan(_click_plan(clips[0], "refocus clip"))
            result.steps_done.append("text")

        # -- clip volume (slider observed; RMS is final proof)
        if command.volume_fraction is not None:
            index = _resolve_target(command.volume_target,
                                    len(segments), inputs)
            disc = discover()
            clips = disc.sorted_clips()
            run_plan(_click_plan(clips[index],
                                 "select clip for volume"))
            disc = discover()
            if "audio" in disc.controls:
                disc = click_control(disc, "audio", "audio tab")
            if "basic" in disc.controls:
                disc = click_control(disc, "basic", "audio basic")
            disc = discover()
            if disc.volume_slider is not None \
                    and disc.volume_value is not None \
                    and abs(disc.volume_value
                            - command.volume_fraction) < 0.005:
                result.repairs.append(
                    "volume already at target; slider untouched")
            else:
                run_plan(volume_plan(
                    disc, command.volume_fraction))
                disc = settle(
                    "volume", 0.4,
                    conclusive=lambda d:
                        d.volume_value is not None and abs(
                            d.volume_value
                            - command.volume_fraction) <= 0.1,
                    require_stable=True)
                if disc.volume_value is None or abs(
                        disc.volume_value
                        - command.volume_fraction) > 0.1:
                    raise MotorRefusal(
                        "volume read-back unknown or "
                        f"{disc.volume_value} != wanted "
                        f"{command.volume_fraction:.0%}")
            segments[index].volume = command.volume_fraction
            result.steps_done.append("volume")

        # -- export dialog (fields observed, never overwrite)
        disc = refuse_blocking(discover(), "before export")
        if "export" in disc.ambiguous:
            raise MotorRefusal(
                "multiple Export controls observed; refusing "
                f"to guess. Names: {disc.names_seen[:30]}")
        disc = click_control(disc, "export", "open export")
        disc = discover()
        pro = [n for n in disc.pro_names
               if "upgrade" in n.lower()
               or "trial" in n.lower()
               or "watermark" in n.lower()]
        if pro:
            raise MotorRefusal(
                f"Pro/watermark prompt at export: {pro}; "
                "stopping, never clicking trial/upgrade")
        if "export" not in disc.controls \
                or "file_name" not in disc.controls:
            raise MotorRefusal(
                "export dialog fields not observed (need "
                "unique Export + File name); refusing blind "
                f"export. Names: {disc.names_seen[:30]}")
        shown_res = {m.group(0) for name in disc.names_seen
                     for m in [re.search(r"\b\d{3,4}x\d{3,4}\b",
                                         name)] if m}
        want_res = f"{command.width}x{command.height}"
        if shown_res and want_res not in shown_res:
            raise MotorRefusal(
                f"export dialog shows {sorted(shown_res)}, "
                f"not {want_res}; refusing wrong-resolution "
                "export")
        disc = click_control(disc, "file_name", "export name")
        _key("ctrl+a")
        _type(str(export_path))
        disc = discover()
        disc = click_control(disc, "export", "confirm export")

        # Bounded export poll (poll14): non-finite timeout is
        # clamped, each wait never overshoots the deadline, and
        # a no-op wait() cannot busy-spin past a poll cap.
        from friday.polling import bounded_seconds
        export_timeout_s = bounded_seconds(
            export_timeout_s, default=180.0)
        deadline = clock() + export_timeout_s
        max_polls = max(10, int(export_timeout_s) + 5)
        last_size, stable, polls = -1, 0, 0
        while clock() < deadline and polls < max_polls:
            if abort is not None and abort.aborted:
                raise MotorRefusal("cancelled during export poll")
            adapter.wait(min(1.0, deadline - clock()))
            polls += 1
            # During encode the machine belongs to CapCut:
            # poll the file every second, but the full UIA
            # walk (900 descendants) only every ~5s to catch
            # a Pro prompt, never per-second.
            if polls % 5 == 1 and not export_path.is_file():
                disc = discover()
                pro = [n for n in disc.pro_names
                       if "upgrade" in n.lower()
                       or "trial" in n.lower()]
                if pro:
                    raise MotorRefusal(
                        f"Pro prompt blocked export: {pro}; "
                        "identify/remove the flagged asset, "
                        "never click trial/upgrade")
            if export_path.is_file():
                size = export_path.stat().st_size
                stable = stable + 1 if size == last_size \
                    and size > 0 else 0
                last_size = size
                if stable >= 2:
                    break
        else:
            raise MotorRefusal(
                f"export did not produce a stable file at "
                f"{export_path} within {export_timeout_s:g}s")
        result.exported_path = str(export_path)
        result.steps_done.append("export")

        # -- judge the file, not the UI
        expected_duration = sum(s.duration_s for s in segments)
        overlap = 0.8 if command.transition else 0.5
        if command.expect:
            expect = ExportExpectation.from_dict(command.expect)
        else:
            expect = ExportExpectation(
                duration_min_s=max(0.1, expected_duration
                                   - overlap),
                duration_max_s=expected_duration + 0.5,
                width=command.width, height=command.height,
                fps=command.fps, video_codec="h264",
                require_audio=any(p.has_audio is True for p in probes),
                min_bytes=10_000)
            # Derived file-level proof for the edits the UI
            # steps claimed: overlay text must be visible in
            # an early frame, and a volume change must show
            # as an RMS ratio against an untouched segment.
            # (Colour/tone probes still need caller knowledge
            # of the media, i.e. the T23 harness expect dict.)
            if command.text and expected_duration > 1.0:
                expect.text_probe_s = min(
                    1.0, expected_duration / 4)
                expect.expect_text = command.text
            if command.volume_fraction is not None \
                    and len(segments) >= 2 \
                    and all(p.has_audio is True for p in probes):
                starts, t = [], 0.0
                for seg in segments:
                    starts.append(t)
                    t += seg.duration_s
                changed = [i for i, s in enumerate(segments)
                           if abs(s.volume - 1.0) > 0.01]
                plain = [i for i, s in enumerate(segments)
                         if abs(s.volume - 1.0) <= 0.01]
                if changed and plain:
                    ci, pi = changed[0], plain[0]
                    def _win(i):
                        lo = starts[i] + min(
                            1.0, segments[i].duration_s / 4)
                        hi = starts[i] + segments[i].duration_s \
                            - min(0.5,
                                  segments[i].duration_s / 4)
                        return (round(lo, 2),
                                round(max(lo + 0.2, hi), 2))
                    ratio = segments[ci].volume
                    expect.audio_ratio = (
                        _win(pi), _win(ci),
                        max(0.0, ratio - 0.25), ratio + 0.25)
        result.verdict = verify_export(export_path, expect)
        if result.verdict.get("ok") is not True:
            failed = [c for c in result.verdict.get("checks", [])
                      if not c["ok"]]
            raise MotorRefusal(
                "exported file failed verification: "
                + "; ".join(f"{c['name']}: {c['detail']}"
                            for c in failed))
        result.steps_done.append("verify_export")
        result.ok = True
    except Exception as exc:
        from friday.exc_note import exc_note
        result.error = exc_note(exc)
    return result


# ---------------------------------------------------- simulated surface
class SimulatedCapCutSurface(CapCutSurfaceAdapter):
    """VM CapCut: home/editor/import/export states, drags
    interpreted by geometry, export synthesised with ffmpeg
    from the real inputs. Labelled simulated everywhere.

    Geometry: timeline origin x=140, 80px/s, clips contiguous
    (magnetic main track). Variants for refusal tests:
    ``home_popup`` (blocking dialog, optionally closable),
    ``pro_transition``, ``existing_clips``, ``no_timeline``.
    """

    simulated = True
    PX_PER_SEC = 80.0
    ORIGIN_X = 140.0
    CLIP_Y = 760.0
    CLIP_H = 60.0
    TIMELINE = Rect(80, 700, 1500, 220)

    def __init__(self, *, home_popup: str = "",
                 popup_closable: bool = False,
                 pro_transition: bool = False,
                 existing_clips: bool = False,
                 no_timeline: bool = False,
                 width: int = 1280, height: int = 720,
                 fps: int = 30):
        self.state = "home"     # home|editor|import|export
        self.bin: List[Path] = []
        self.segments: List[_Segment] = []
        self.selected = -1
        self.playhead_s = 0.0
        self.transition = ""
        self.text = ""
        self.transitions_open = False
        self.audio_open = False
        self.text_mode = False
        self._pending_import = ""
        self._pending_export = ""
        self._export_focus = False
        self.clicks: List[str] = []
        self.keys: List[str] = []
        self.home_popup = home_popup
        self.popup_closable = popup_closable
        self.pro_transition = pro_transition
        self.no_timeline = no_timeline
        self.width, self.height, self.fps = width, height, fps
        if existing_clips:
            self.state = "editor"
            self.segments = [_Segment(
                Path("existing-project.mp4"), 0.0, 5.0)]
        self.backend = _SimulatedBackend(self)

    # -- adapter surface -------------------------------------------
    def process(self) -> str:
        return "capcut.exe"

    def title(self) -> str:
        return "CapCut"

    def window_rect(self) -> Rect:
        return Rect(0, 0, 1680, 980)

    def motor_backend(self):
        return self.backend

    def wait(self, seconds: float) -> None:
        pass

    def _clip_rects(self) -> List[Rect]:
        rects, x = [], self.ORIGIN_X
        for seg in self.segments:
            w = seg.duration_s * self.PX_PER_SEC
            rects.append(Rect(x, self.CLIP_Y, w, self.CLIP_H))
            x += w
        return rects

    def elements(self) -> List[PaintElement]:
        els: List[PaintElement] = []
        if self.state == "home":
            els.append(PaintElement(
                "Create project", "button", Rect(80, 120, 220, 56)))
            if self.home_popup:
                els.append(PaintElement(
                    self.home_popup, "dialog",
                    Rect(500, 300, 500, 260)))
                if self.popup_closable:
                    els.append(PaintElement(
                        "Close", "button", Rect(940, 320, 44, 36)))
            return els
        if self.state == "import":
            els += [
                PaintElement("File name", "edit",
                             Rect(300, 700, 700, 34)),
                PaintElement("Open", "button",
                             Rect(1040, 700, 110, 34)),
                PaintElement("Cancel", "button",
                             Rect(1170, 700, 110, 34)),
            ]
            return els
        if self.state == "export":
            els += [
                PaintElement("File name", "edit",
                              Rect(500, 300, 560, 36)),
                PaintElement("MP4", "text", Rect(500, 360, 80, 28)),
                PaintElement("H.264", "text",
                              Rect(600, 360, 80, 28)),
                PaintElement(f"{self.width}x{self.height}", "text",
                              Rect(700, 360, 120, 28)),
                PaintElement(f"{self.fps}fps", "text",
                              Rect(840, 360, 90, 28)),
                PaintElement("Export", "button",
                              Rect(900, 560, 160, 44)),
            ]
            return els
        # editor
        x = 20
        for tab in ("Media", "Audio", "Text", "Captions",
                    "Effects", "Transitions", "Filters",
                    "Stickers"):
            els.append(PaintElement(tab, "tab", Rect(x, 60, 92, 36)))
            x += 100
        els.append(PaintElement("Player", "pane",
                                Rect(520, 110, 640, 360)))
        els.append(PaintElement("Export", "button",
                                Rect(1500, 16, 120, 40)))
        els.append(PaintElement("Project Settings 16:9", "button",
                                Rect(1330, 16, 150, 40)))
        els.append(PaintElement("Split", "button",
                                Rect(100, 656, 70, 32)))
        els.append(PaintElement("Magnet", "button",
                                Rect(180, 656, 80, 32)))
        els.append(PaintElement("Auto Snapping", "button",
                                Rect(270, 656, 120, 32)))
        for i, path in enumerate(self.bin):
            els.append(PaintElement(
                path.name, "listitem",
                Rect(20, 120 + i * 96, 200, 80)))
        if self.transitions_open:
            name = "Dissolve Pro" if self.pro_transition \
                else "Dissolve"
            els.append(PaintElement(name, "listitem",
                                    Rect(20, 340, 160, 80)))
        if self.audio_open and 0 <= self.selected < len(
                self.segments):
            els.append(PaintElement("Basic", "tab",
                                    Rect(1240, 150, 90, 32)))
            pct = round(self.segments[self.selected].volume * 100)
            els.append(PaintElement(
                f"Volume {pct}%", "slider",
                Rect(1240, 300, 240, 24)))
        if not self.no_timeline:
            els.append(PaintElement("Timeline", "pane",
                                    self.TIMELINE))
            for seg, rect in zip(self.segments,
                                 self._clip_rects()):
                els.append(PaintElement(
                    f"Clip {seg.source.name}", "custom", rect))
            if self.transition and len(self.segments) >= 2:
                join = self._clip_rects()[0].right
                els.append(PaintElement(
                    f"Transition {self.transition}", "custom",
                    Rect(join - 14, self.CLIP_Y, 28, self.CLIP_H)))
            if self.text:
                els.append(PaintElement(
                    f"Text {self.text}", "custom",
                    Rect(self.ORIGIN_X, self.CLIP_Y - 44,
                         3 * self.PX_PER_SEC, 36)))
        return els

    def click_element(self, element: PaintElement) -> None:
        name = _norm(element.name)
        self.clicks.append(name)
        if name == "close" and self.state == "home":
            self.home_popup = ""
        elif name == "create project" and self.state == "home":
            self.state = "editor"
        elif name == "transitions":
            self.transitions_open = True
        elif name == "audio":
            self.audio_open = True
        elif name == "text":
            self.text_mode = True
        elif name == "export" and self.state == "editor":
            self.state = "export"
        elif name == "export" and self.state == "export":
            self._do_export()
            self.state = "editor"
        elif name == "file name" and self.state == "export":
            self._export_focus = True
        elif name == "open" and self.state == "import":
            self._do_import()

    def press_key(self, key: str) -> None:
        key = key.strip().lower()
        self.keys.append(key)
        if key == "ctrl+n" and self.state == "home":
            self.state = "editor"
        elif key == "ctrl+i" and self.state == "editor":
            self.state = "import"
        elif key == "ctrl+e" and self.state == "editor":
            self.state = "export"
        elif key == "ctrl+t" and self.state == "editor":
            self.text_mode = True
        elif key == "ctrl+b" and self.state == "editor":
            self._do_split()
        elif key == "delete" and self.state == "editor":
            if 0 <= self.selected < len(self.segments):
                del self.segments[self.selected]
                self.selected = -1
        elif key == "enter" and self.state == "import":
            self._do_import()
        elif key == "esc":
            self.text_mode = False

    def type_text(self, text: str) -> None:
        if self.state == "import":
            self._pending_import = text
        elif self.state == "export":
            self._pending_export = text
        elif self.text_mode:
            self.text = text
            self.text_mode = False

    # -- simulated edit operations ----------------------------------
    def _do_import(self) -> None:
        paths = re.findall(r'"([^"]+)"', self._pending_import) \
            or self._pending_import.split()
        for raw in paths:
            path = Path(raw)
            if path not in self.bin:
                self.bin.append(path)
        self._pending_import = ""
        self.state = "editor"

    def _do_split(self) -> None:
        if self.text_mode:
            return  # the Ctrl+B text-focus trap, modelled
        if not 0 <= self.selected < len(self.segments):
            return
        start = sum(s.duration_s
                    for s in self.segments[:self.selected])
        at = self.playhead_s - start
        seg = self.segments[self.selected]
        if not 0 < at < seg.duration_s:
            return
        self.segments[self.selected:self.selected + 1] = [
            _Segment(seg.source, seg.offset_s, at, seg.volume),
            _Segment(seg.source, seg.offset_s + at,
                     seg.duration_s - at, seg.volume)]

    def _do_export(self) -> None:
        import shutil
        import subprocess
        if shutil.which("ffmpeg") is None:
            raise MotorRefusal(
                "simulated export needs ffmpeg in the VM")
        target = Path(self._pending_export
                      or "jarvis-capcut-export.mp4")
        target.parent.mkdir(parents=True, exist_ok=True)
        argv = ["ffmpeg", "-v", "error", "-y"]
        for seg in self.segments:
            argv += ["-i", str(seg.source)]
        filters, vlabels, alabels = [], [], []
        for i, seg in enumerate(self.segments):
            end = seg.offset_s + seg.duration_s
            filters.append(
                f"[{i}:v]trim=start={seg.offset_s:.3f}:"
                f"end={end:.3f},setpts=PTS-STARTPTS,"
                f"scale={self.width}:{self.height}:"
                "force_original_aspect_ratio=decrease,"
                f"pad={self.width}:{self.height}:(ow-iw)/2:"
                f"(oh-ih)/2,setsar=1,fps={self.fps}[v{i}]")
            if probe_media(seg.source).has_audio:
                filters.append(
                    f"[{i}:a]atrim=start={seg.offset_s:.3f}:"
                    f"end={end:.3f},asetpts=PTS-STARTPTS,"
                    f"volume={seg.volume:.3f}[a{i}]")
            else:
                filters.append(
                    "anullsrc=channel_layout=stereo:"
                    f"sample_rate=44100,atrim=0:"
                    f"{seg.duration_s:.3f}[a{i}]")
            vlabels.append(f"[v{i}]")
            alabels.append(f"[a{i}]")
        n = len(self.segments)
        if self.transition and n >= 2:
            # Dissolve: 0.5s xfade/acrossfade chain.
            vcur, acur = vlabels[0], alabels[0]
            elapsed = self.segments[0].duration_s
            for i in range(1, n):
                filters.append(
                    f"{vcur}{vlabels[i]}xfade=transition=fade:"
                    f"duration=0.5:offset={elapsed - 0.5:.3f}"
                    f"[vx{i}]")
                filters.append(
                    f"{acur}{alabels[i]}acrossfade=d=0.5[ax{i}]")
                vcur, acur = f"[vx{i}]", f"[ax{i}]"
                elapsed += self.segments[i].duration_s - 0.5
            vout, aout = vcur, acur
        elif n == 1:
            vout, aout = vlabels[0], alabels[0]
        else:
            filters.append(
                "".join(vlabels) + f"concat=n={n}:v=1:a=0[vout]")
            filters.append(
                "".join(alabels) + f"concat=n={n}:v=0:a=1[aout]")
            vout, aout = "[vout]", "[aout]"
        if self.text:
            # Explicit fontfile, never fontconfig's default:
            # Windows ffmpeg has no default fontconfig config
            # or font database, so bare drawtext fails there
            # ("Cannot load default config file: (null)").
            font = find_drawtext_font()
            if font is None:
                raise MotorRefusal(
                    "simulated export text needs a system font "
                    "file for ffmpeg drawtext; none found in "
                    "the platform font folders (set "
                    "JARVIS_FONT_FILE to a .ttf/.otf)")
            escaped = self.text.replace("\\", "\\\\") \
                .replace(":", "\\:").replace("'", "\\'")
            filters.append(
                f"{vout}drawtext="
                f"fontfile={ffmpeg_filter_path(font)}:"
                f"text='{escaped}':"
                "fontsize=64:fontcolor=white:borderw=2:"
                "x=(w-text_w)/2:y=(h-text_h)/2:"
                "enable='lt(t,3)'[vtext]")
            vout = "[vtext]"
        argv += ["-filter_complex", ";".join(filters),
                 "-map", vout, "-map", aout,
                 "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-r", str(self.fps), "-c:a", "aac",
                 str(target)]
        proc = subprocess.run(
            argv, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180,
            env=ffmpeg_env())
        if proc.returncode != 0:
            raise MotorRefusal(
                "simulated export ffmpeg failed: "
                + proc.stderr.strip()[-400:])


class _SimulatedBackend(RecordingBackend):
    """Interprets clicks/drags by geometry against the
    simulated CapCut state (bin->timeline, trim edge,
    transition tile, volume slider, ruler, clip select)."""

    def __init__(self, surface: SimulatedCapCutSurface):
        super().__init__()
        self._surface = surface
        self._drag_start = None

    def click(self, button: str = "left") -> None:
        super().click(button)
        surf = self._surface
        x, y = self.position
        timeline = surf.TIMELINE
        if surf.state != "editor":
            return
        if timeline.x <= x <= timeline.right \
                and timeline.y <= y < surf.CLIP_Y - 44:
            surf.playhead_s = max(
                0.0, (x - surf.ORIGIN_X) / surf.PX_PER_SEC)
            return
        for i, rect in enumerate(surf._clip_rects()):
            if rect.x <= x <= rect.right \
                    and rect.y <= y <= rect.bottom:
                surf.selected = i
                return
        if surf.audio_open:
            track = Rect(1240, 300, 240, 24)
            if track.x <= x <= track.right \
                    and track.y <= y <= track.bottom \
                    and 0 <= surf.selected < len(surf.segments):
                surf.segments[surf.selected].volume = \
                    (x - track.x) / track.w

    def button_down(self, button: str = "left") -> None:
        super().button_down(button)
        self._drag_start = self.position

    def button_up(self, button: str = "left") -> None:
        start, end = self._drag_start, self.position
        super().button_up(button)
        self._drag_start = None
        if start is None:
            return
        surf = self._surface
        if surf.state != "editor":
            return
        sx, sy = start
        ex, ey = end
        # Bin item -> timeline: append segment.
        for i, path in enumerate(surf.bin):
            rect = Rect(20, 120 + i * 96, 200, 80)
            if rect.x <= sx <= rect.right \
                    and rect.y <= sy <= rect.bottom:
                if surf.TIMELINE.x <= ex <= surf.TIMELINE.right \
                        and surf.TIMELINE.y <= ey \
                        <= surf.TIMELINE.bottom:
                    info = probe_media(path)
                    surf.segments.append(_Segment(
                        path, 0.0, info.duration_s))
                return
        # Transition tile -> join.
        if surf.transitions_open and not surf.pro_transition:
            tile = Rect(20, 340, 160, 80)
            if tile.x <= sx <= tile.right \
                    and tile.y <= sy <= tile.bottom:
                rects = surf._clip_rects()
                if len(rects) >= 2 and abs(
                        ex - rects[0].right) <= 30:
                    surf.transition = "dissolve"
                return
        # Volume slider drag.
        if surf.audio_open:
            track = Rect(1240, 300, 240, 24)
            if track.x - 10 <= sx <= track.right + 10 \
                    and track.y <= sy <= track.bottom \
                    and 0 <= surf.selected < len(surf.segments):
                surf.segments[surf.selected].volume = max(
                    0.0, min(1.0, (ex - track.x) / track.w))
                return
        # Clip right-edge trim.
        for i, rect in enumerate(surf._clip_rects()):
            if abs(sx - (rect.right - 3)) <= 8 \
                    and rect.y <= sy <= rect.bottom:
                delta_s = (ex - sx) / surf.PX_PER_SEC
                seg = surf.segments[i]
                seg.duration_s = max(
                    0.1, seg.duration_s + delta_s)
                return
