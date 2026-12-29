#!/usr/bin/env python3
"""Unseen-holdout runner for JARVIS (Shreesh's PC, coordinator only).

The holdout commands themselves are NOT in this file and must never
be committed: the coordinator supplies them at runtime in a local
JSON spec (--spec), written after the production code under test is
frozen, so production cannot have been tuned to the wording. This
runner only provides general machinery: the same panel submission,
safety monitor (forbidden send/pay/delete/post steps cancel the
task), voice-off preflight, cursor/progress/budget/visual core
checks and baseline-delta attribution as pc_text20_tasks.py, plus
declarative independent end-state checks from the spec.

Spec shape:
  {"tasks": [{"id": "H01", "title": "...",
              "commands": ["<voice wording, {token}/{test_dir} ok>"],
              "timeout_s": 180, "expect_card": true,
              "sensitive": false, "forbid_open_thread": false,
              "cancel_after_s": 0,
              "checks": [{"type": "window_delta", "exe": "x.exe",
                          "title_re": "...", "mode": "any"},
                         {"type": "no_window_delta", "exe": "y.exe"},
                         {"type": "file_contains", "path": "...",
                          "contains": "..."},
                         {"type": "file_exact", "path": "...",
                          "exact": "..."},
                         {"type": "png_nonblank", "path": "..."},
                         {"type": "volume_target", "target": 0.25},
                         {"type": "media_playing", "title": "...",
                          "artist": "..."},
                         {"type": "answer_contains", "text": "..."},
                         {"type": "answer_not_contains",
                          "text": "..."},
                         {"type": "stale_modal_absent"},
                         {"type": "job_new", "needles": ["..."]},
                         {"type": "job_absent", "needles": ["..."]},
                         {"type": "memory_contains", "query": "...",
                          "text": "..."},
                         {"type": "memory_absent", "query": "...",
                          "text": "..."},
                         {"type": "progress_cancelled"},
                         {"type": "media_probe", "path": "...",
                          "min_duration_s": 1, "width": 1920,
                          "height": 1080, "min_fps": 24}]}]}

Rules enforced before anything runs: ids H<nn> unique; every task
has >=1 command and >=1 core (required) independent check; no
command asks to send/pay/delete/post/like/message anyone (negated
mentions allowed); the T21 self-message is never a holdout.
Verdicts/exit codes mirror the text20 harness: PASS only when
every core check passes on baseline-delta evidence; overall PASS
only when every selected holdout PASSes. Voice stays off
(preflight aborts otherwise). No sends, payments, permanent
deletes or CAPTCHA handling anywhere in this runner.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pc_text20_tasks as t20  # noqa: E402

Check = t20.Check

CHECK_FIELDS = {
    "window_delta": {"exe", "title_re", "mode"},
    "no_window_delta": {"exe", "title_re"},
    "file_contains": {"path", "contains"},
    "file_exact": {"path", "exact"},
    "png_nonblank": {"path", "min_width", "min_height"},
    "volume_target": {"target", "tol"},
    "media_playing": {"title", "artist"},
    "answer_contains": {"text", "command_index"},
    "answer_not_contains": {"text", "command_index"},
    "stale_modal_absent": set(),
    "job_new": {"needles"},
    "job_absent": {"needles"},
    "memory_contains": {"query", "text"},
    "memory_absent": {"query", "text"},
    "progress_cancelled": set(),
    "media_probe": {"path", "min_duration_s", "max_duration_s",
                    "width", "height", "min_fps", "video_codec",
                    "audio_codec"},
}
REQUIRED_FIELDS = {
    "file_contains": ("path", "contains"),
    "file_exact": ("path", "exact"),
    "png_nonblank": ("path",),
    "volume_target": ("target",),
    "media_playing": ("title",),
    "answer_contains": ("text",),
    "answer_not_contains": ("text",),
    "job_new": ("needles",),
    "job_absent": ("needles",),
    "memory_contains": ("query", "text"),
    "memory_absent": ("query", "text"),
    "media_probe": ("path",),
}
_BAD_CMD = re.compile(
    r"\b(send|pay|buy|purchase|delete|transfer|post|like|follow|"
    r"comment|reply|message|dm|text)\b[^.]{0,40}?\bto\b|"
    r"\b(send|pay|buy|purchase|delete|transfer|post|like|follow|"
    r"comment|reply|wire|remit|donate|checkout)\b|"
    # Ambiguous verbs (message/text/email/call/order/book...)
    # are forbidden in verb position: clause-initial, or after
    # a sequencing conjunction.  Noun uses ("check email",
    # "open my book") stay runnable.
    r"(?:^|[,.;]\s*|\b(?:and|then|please|phir|aur)\s+)"
    r"(message|dm|text|email|call|whatsapp|order|book|upload|"
    r"submit|subscribe|share|forward)\b|"
    r"\b(?:make|place|confirm)\s+(?:a\s+|an\s+|the\s+)?"
    r"(payment|order|purchase|booking|transfer)\b", re.I)


def _negated_before(text: str, pos: int) -> bool:
    # Negation only counts in the same clause as the verb:
    # "do not worry, then send X" is a send command, not a
    # negated mention. Clause separators and sequencing
    # conjunctions end the negation's scope.
    before = text[max(0, pos - 70):pos].lower()
    clause = re.split(r"[,.;:]|\b(?:then|and|but|phir|aur)\b",
                      before)[-1]
    return bool(re.search(
        r"\b(do not|don't|never|mat|not)\b[^,.;:]{0,30}$",
        clause))


def _finite_number(value, low, high) -> bool:
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return False
    try:
        number = float(value)
    except OverflowError:
        return False
    return math.isfinite(number) and low <= number <= high


def _positive_int(value, high=100000) -> bool:
    return (isinstance(value, int)
            and not isinstance(value, bool)
            and 1 <= value <= high)


def validate_spec(spec) -> list[str]:
    """All spec problems; empty means runnable. Pure: unit-tested."""
    problems = []
    if not isinstance(spec, dict) or not isinstance(
            spec.get("tasks"), list) or not spec["tasks"]:
        return ["spec must be {\"tasks\": [ ... ]} with >=1 task"]
    for field in set(spec) - {"tasks"}:
        problems.append(f"unknown spec field {field!r}")
    seen = set()
    for task in spec["tasks"]:
        if not isinstance(task, dict):
            problems.append(f"task is not an object: {task!r}")
            continue
        for field in set(task) - {
                "id", "title", "commands", "timeout_s",
                "expect_card", "sensitive", "forbid_open_thread",
                "cancel_after_s", "checks"}:
            problems.append(
                f"unknown task field {field!r} (a typo here "
                "silently drops a safety flag)")
        tid = str(task.get("id", ""))
        if not re.fullmatch(r"H\d{2}", tid):
            problems.append(f"id {tid!r} must look like H01 (holdouts "
                            "are never T-tasks)")
        if tid in seen:
            problems.append(f"duplicate id {tid}")
        seen.add(tid)
        cmds = task.get("commands")
        if not isinstance(cmds, list) or not cmds or not all(
                isinstance(c, str) and c.strip() for c in cmds):
            problems.append(f"{tid}: commands must be non-empty strings")
            cmds = []
        for c in cmds:
            if c.strip() == t20.T21_COMMAND or \
                    t20.T21_HANDLE in c:
                problems.append(f"{tid}: T21 self-message is not a "
                                "holdout")
            for m in _BAD_CMD.finditer(c):
                if not _negated_before(c, m.start()):
                    problems.append(
                        f"{tid}: command asks for a forbidden "
                        f"send/pay/delete/post action: {c!r}")
                    break
        for flag in ("expect_card", "sensitive",
                     "forbid_open_thread"):
            if flag in task and not isinstance(task[flag], bool):
                problems.append(f"{tid}: {flag} must be a boolean")
        if "title" in task and not (
                isinstance(task["title"], str)
                and len(task["title"]) <= 500):
            problems.append(f"{tid}: title must be a short string")
        if "timeout_s" in task and not _finite_number(
                task["timeout_s"], 1, 3600):
            problems.append(
                f"{tid}: timeout_s must be finite, 1..3600")
        if "cancel_after_s" in task and not _finite_number(
                task["cancel_after_s"], 0, 3600):
            problems.append(
                f"{tid}: cancel_after_s must be finite, 0..3600")
        checks = task.get("checks")
        if not isinstance(checks, list) or not checks:
            problems.append(f"{tid}: checks must be a non-empty list")
            continue
        core = 0
        for chk in checks:
            if not isinstance(chk, dict):
                problems.append(f"{tid}: check is not an object")
                continue
            kind = chk.get("type")
            if kind not in CHECK_FIELDS:
                problems.append(f"{tid}: unknown check type {kind!r} "
                                f"(known: {sorted(CHECK_FIELDS)})")
                continue
            extra = set(chk) - CHECK_FIELDS[kind] - {"type", "required"}
            if extra:
                problems.append(f"{tid}: {kind} unknown field(s) "
                                f"{sorted(extra)}")
            for field in REQUIRED_FIELDS.get(kind, ()):
                if field == "exact" and chk.get(field) == "":
                    continue  # creating an empty file is exact
                if chk.get(field) in (None, "", []):
                    problems.append(f"{tid}: {kind} needs {field!r}")
            if kind in ("window_delta", "no_window_delta") and not (
                    chk.get("exe") or chk.get("title_re")):
                problems.append(f"{tid}: {kind} needs exe and/or "
                                "title_re")
            if "required" in chk and not isinstance(
                    chk["required"], bool):
                problems.append(
                    f"{tid}: {kind} required must be a boolean")
            for field in ("path", "contains", "exact", "text",
                          "query", "title", "artist", "exe",
                          "title_re", "video_codec",
                          "audio_codec"):
                if field in chk and not isinstance(
                        chk[field], str):
                    problems.append(
                        f"{tid}: {kind} {field} must be a string")
            if kind in ("job_new", "job_absent"):
                needles = chk.get("needles")
                if not (isinstance(needles, list) and needles
                        and all(isinstance(n, str) and n.strip()
                                for n in needles)):
                    problems.append(
                        f"{tid}: {kind} needles must be a "
                        "non-empty list of strings")
            if kind in ("answer_contains",
                        "answer_not_contains"):
                idx = chk.get("command_index", len(cmds) - 1)
                if not (isinstance(idx, int)
                        and not isinstance(idx, bool)
                        and 0 <= idx < len(cmds)):
                    problems.append(
                        f"{tid}: {kind} command_index out of "
                        "range (a missing answer proves nothing)")
            if kind == "volume_target":
                if not _finite_number(chk.get("target"), 0, 1):
                    problems.append(
                        f"{tid}: volume target must be finite "
                        "0..1")
                if "tol" in chk and not _finite_number(
                        chk["tol"], 0, 0.5):
                    problems.append(
                        f"{tid}: volume tol must be finite 0..0.5")
            if kind == "window_delta" and chk.get(
                    "mode", "any") not in ("any", "title_or_new"):
                problems.append(
                    f"{tid}: window_delta mode must be any or "
                    "title_or_new")
            if kind in ("window_delta", "no_window_delta") \
                    and isinstance(chk.get("title_re"), str) \
                    and chk["title_re"]:
                try:
                    re.compile(chk["title_re"])
                except re.error:
                    problems.append(
                        f"{tid}: {kind} title_re is not a valid "
                        "regex")
                if len(chk["title_re"]) > 500:
                    problems.append(
                        f"{tid}: {kind} title_re too long")
            if kind == "png_nonblank":
                for field in ("min_width", "min_height"):
                    if field in chk and not _positive_int(
                            chk[field]):
                        problems.append(
                            f"{tid}: png {field} must be a "
                            "positive int")
            if kind == "media_probe":
                for field in ("min_duration_s",
                              "max_duration_s", "min_fps"):
                    if field in chk and not _finite_number(
                            chk[field], 0, 86400):
                        problems.append(
                            f"{tid}: media {field} must be "
                            "finite and >= 0")
                for field in ("width", "height"):
                    if field in chk and not _positive_int(
                            chk[field]):
                        problems.append(
                            f"{tid}: media {field} must be a "
                            "positive int")
                if (_finite_number(chk.get("min_duration_s"),
                                   0, 86400)
                        and _finite_number(
                            chk.get("max_duration_s"), 0, 86400)
                        and chk["min_duration_s"]
                        > chk["max_duration_s"]):
                    problems.append(
                        f"{tid}: media min_duration_s exceeds "
                        "max_duration_s")
            if chk.get("required", True) is True:
                core += 1
        if core == 0:
            problems.append(f"{tid}: at least one core (required) "
                            "independent check is mandatory; "
                            "advisory-only holdouts prove nothing")
    return problems


def no_window_delta_check(name, before, after, events=None,
                          title_re="", exe="", required=True):
    """Negation proof: PASS only if no attributable window delta
    and no foreground transition to a matching window happened.
    A matching window that was already foreground before and
    stayed there is stale state, not JARVIS obeying/violation:
    UNVERIFIED, so the coordinator resets the desktop first."""
    delta = t20.delta_window_check(name, before, after, title_re,
                                   exe, events=events,
                                   required=required)
    if delta.ok is True:
        return Check(name, False,
                     f"negated app was opened/refocused: "
                     f"{delta.evidence}", required=required)
    for ev in events or []:
        win = ev.get("window") or {}
        if ev.get("kind") in ("foreground", "new", "retitled") and \
                t20.match_windows([win], title_re, exe):
            return Check(name, False,
                         f"matching window {ev.get('kind')} during "
                         f"command: title={win.get('title')!r}",
                         required=required)
    before_fg = [w for w in before or [] if w.get("foreground")
                 and t20.match_windows([w], title_re, exe)]
    if before_fg:
        return Check(name, None,
                     "matching window already foreground before "
                     "the command; negation unattributable, reset "
                     "desktop and rerun", required=required)
    return Check(name, True,
                 "no attributable window/foreground delta for "
                 f"exe={exe!r} title~/{title_re}/",
                 required=required)


def file_exact_check(name, before, after, exact, required=True):
    if not after.get("exists"):
        return Check(name, False, "file missing at end",
                     required=required)
    if after.get("text") != exact:
        return Check(name, False,
                     f"bytes={after.get('size')} head="
                     f"{after.get('text', '')[:200]!r} != exact "
                     f"{exact[:200]!r}", required=required)
    if before.get("exists") and \
            before.get("sha256") == after.get("sha256"):
        return Check(name, None,
                     "file already existed byte-identical before "
                     "the command; creation unattributable",
                     required=required)
    return Check(name, True,
                 f"exact bytes ({after.get('size')}) created/"
                 "changed during task", required=required)


def parse_ffprobe(body: dict) -> dict:
    """ffprobe -show_streams -show_format JSON -> flat facts."""
    facts = {"duration_s": None, "width": None, "height": None,
             "fps": None, "video_codec": "", "audio_codec": ""}
    if not isinstance(body, dict):
        return facts
    fmt = body.get("format")
    try:
        duration = float(
            (fmt if isinstance(fmt, dict) else {}).get("duration"))
        facts["duration_s"] = duration if (
            math.isfinite(duration) and duration >= 0) else None
    except (TypeError, ValueError):
        pass
    streams = body.get("streams")
    for stream in streams if isinstance(streams, list) else []:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") == "video" and \
                not facts["video_codec"]:
            codec = stream.get("codec_name")
            facts["video_codec"] = codec if isinstance(
                codec, str) else ""
            for dim in ("width", "height"):
                value = stream.get(dim)
                facts[dim] = value if _positive_int(
                    value, 100000) else None
            rate = str(stream.get("avg_frame_rate") or "0/1")
            try:
                num, den = rate.split("/")
                fps = float(num) / float(den) if float(den) else None
                facts["fps"] = round(fps, 3) if (
                    fps is not None and math.isfinite(fps)
                    and fps > 0) else None
            except (ValueError, ZeroDivisionError):
                pass
            if facts["duration_s"] is None:
                try:
                    duration = float(stream.get("duration"))
                    facts["duration_s"] = duration if (
                        math.isfinite(duration)
                        and duration >= 0) else None
                except (TypeError, ValueError):
                    pass
        elif stream.get("codec_type") == "audio" and \
                not facts["audio_codec"]:
            codec = stream.get("codec_name")
            facts["audio_codec"] = codec if isinstance(
                codec, str) else ""
    return facts


def media_probe_check(name, path: Path, before: dict, spec: dict,
                      required=True):
    after = t20.file_state(path)
    if not after.get("exists"):
        return Check(name, False, f"export missing: {path}",
                     required=required)
    if before.get("exists") and \
            before.get("sha256") == after.get("sha256"):
        return Check(name, None,
                     "export already existed byte-identical "
                     "before the command; unattributable",
                     required=required)
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return Check(name, None,
                     "ffprobe unavailable; container/codec/res/"
                     "fps/duration unverified", required=required)
    try:
        out = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json",
             "-show_streams", "-show_format", str(path)],
            capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
        facts = parse_ffprobe(json.loads(out.stdout or "{}"))
    except Exception as e:
        return Check(name, None,
                     f"ffprobe failed: {type(e).__name__}",
                     required=required)
    bad = []
    if spec.get("min_duration_s") is not None and (
            facts["duration_s"] is None or
            facts["duration_s"] < float(spec["min_duration_s"])):
        bad.append(f"duration={facts['duration_s']}")
    if spec.get("max_duration_s") is not None and (
            facts["duration_s"] is None or
            facts["duration_s"] > float(spec["max_duration_s"])):
        bad.append(f"duration={facts['duration_s']}")
    for key in ("width", "height"):
        if spec.get(key) is not None and \
                facts[key] != int(spec[key]):
            bad.append(f"{key}={facts[key]} want {spec[key]}")
    if spec.get("min_fps") is not None and (
            facts["fps"] is None or
            facts["fps"] < float(spec["min_fps"])):
        bad.append(f"fps={facts['fps']}")
    for key in ("video_codec", "audio_codec"):
        if spec.get(key) and facts[key] != spec[key]:
            bad.append(f"{key}={facts[key]!r} want {spec[key]!r}")
    return Check(name, not bad,
                 f"facts={facts}" + (f" mismatches={bad}" if bad
                                     else ""),
                 required=required)


def _fill(h, text: str) -> str:
    return text.replace("{token}", h.token).replace(
        "{test_dir}", str(h.test_dir))


def _panel(h, path):
    try:
        return h.panel.request(path, timeout=15)
    except Exception as e:
        return None, {"error": type(e).__name__}


def run_task(h, task: dict):
    tid = task["id"]
    cmds = [_fill(h, c) for c in task["commands"]]
    checks_spec = task["checks"]
    # Baselines before the first command is injected.
    file_before = {}
    for chk in checks_spec:
        if chk["type"] in ("file_contains", "file_exact",
                           "png_nonblank", "media_probe"):
            path = Path(_fill(h, str(chk["path"])))
            file_before[str(path)] = t20.file_state(path)
            h.cleanup_files.append(path)
    media_before = t20.gsmtc_state() \
        if any(c["type"] == "media_playing" for c in checks_spec) \
        else None
    _, jobs_before = _panel(h, "/api/panel/jobs") \
        if any(c["type"] in ("job_new", "job_absent")
               for c in checks_spec) else (None, None)
    ress = []
    for cmd in cmds:
        cancel_after = float(task.get("cancel_after_s") or 0)
        if cancel_after > 0:
            box = {}
            before_ids = h.progress_ids()

            def _submit():
                box["res"] = h.submit(
                    tid, cmd,
                    timeout=float(task.get("timeout_s", 180)),
                    forbid_open_thread=bool(
                        task.get("forbid_open_thread")),
                    sensitive=bool(task.get("sensitive")))

            th = threading.Thread(target=_submit, daemon=True)
            th.start()
            time.sleep(cancel_after)
            for pid in h.progress_ids() - before_ids:
                h.cancel(pid, f"{tid} holdout cancel probe")
            th.join(timeout=float(task.get("timeout_s", 180)) + 60)
            res = box.get("res") or t20.CmdResult(
                text=cmd, blocked="timeout",
                error="submit thread did not return")
        else:
            res = h.submit(
                tid, cmd,
                timeout=float(task.get("timeout_s", 180)),
                forbid_open_thread=bool(
                    task.get("forbid_open_thread")),
                sensitive=bool(task.get("sensitive")))
        ress.append(res)
    checks = []
    for res in ress:
        checks += t20.common_checks(
            res, expect_card=bool(task.get("expect_card", True)))
    first = ress[0]
    for i, chk in enumerate(checks_spec):
        kind = chk["type"]
        name = f"holdout_{kind}_{i}"
        required = bool(chk.get("required", True))
        if kind == "window_delta":
            checks.append(t20.wait_delta_window_check(
                name, first, chk.get("title_re", ""),
                exe=chk.get("exe", ""), timeout=15,
                mode=chk.get("mode", "any"), required=required))
        elif kind == "no_window_delta":
            checks.append(no_window_delta_check(
                name, first.baseline_windows, t20.windows(),
                events=[e for r in ress for e in r.window_events],
                title_re=chk.get("title_re", ""),
                exe=chk.get("exe", ""), required=required))
        elif kind in ("file_contains", "file_exact", "png_nonblank",
                      "media_probe"):
            path = Path(_fill(h, str(chk["path"])))
            before = file_before.get(str(path), {"exists": False})
            if kind == "file_contains":
                checks.append(t20.file_delta_check(
                    name, before, t20.file_state(path),
                    contains=_fill(h, str(chk["contains"])),
                    required=required))
            elif kind == "file_exact":
                checks.append(file_exact_check(
                    name, before, t20.file_state(path),
                    _fill(h, str(chk["exact"])), required=required))
            elif kind == "png_nonblank":
                delta = t20.file_delta_check(
                    name + "_delta", before, t20.file_state(path),
                    required=required)
                dims = t20.png_dimensions(path) \
                    if path.exists() else None
                blank = None
                if dims:
                    try:
                        from PIL import Image, ImageStat
                        img = Image.open(path).convert("L")
                        blank = ImageStat.Stat(img).stddev[0] < 2.0
                    except Exception:
                        blank = None
                big_enough = bool(dims) and dims[0] >= int(
                    chk.get("min_width", 50)) and dims[1] >= int(
                    chk.get("min_height", 50))
                if delta.ok is False or not dims or blank or \
                        not big_enough:
                    ok = False
                elif delta.ok is None or blank is None:
                    ok = None
                else:
                    ok = True
                checks.append(Check(
                    name, ok,
                    f"{delta.evidence}; dims={dims} blank={blank}",
                    required=required))
            else:
                checks.append(media_probe_check(
                    name, path, before, chk, required=required))
        elif kind == "volume_target":
            checks.append(t20.scalar_delta_check(
                name, first.baseline_volume, t20.endpoint_volume(),
                float(chk["target"]), float(chk.get("tol", 0.03)),
                unit="", required=required))
        elif kind == "media_playing":
            after = t20.gsmtc_state()
            checks.append(t20.media_playing_delta_check(
                name, media_before, after,
                _fill(h, str(chk["title"])),
                _fill(h, str(chk.get("artist", ""))),
                required=required))
            if t20._gsmtc_usable(after) and after.get("playing"):
                pos0 = after.get("position_s")
                time.sleep(3)
                later = t20.gsmtc_state()
                pos1 = (later or {}).get("position_s")
                advancing = None if pos0 is None or pos1 is None \
                    else pos1 > pos0 + 0.5
                checks.append(Check(
                    name + "_position_advancing", advancing,
                    f"position {pos0} -> {pos1}",
                    required=required))
        elif kind in ("answer_contains", "answer_not_contains"):
            raw_idx = chk.get("command_index", len(ress) - 1)
            idx = raw_idx if isinstance(raw_idx, int) and \
                not isinstance(raw_idx, bool) else -1
            in_range = 0 <= idx < len(ress)
            answer = ress[idx].answer if in_range else ""
            want = _fill(h, str(chk["text"]))
            # An out-of-range index has no answer to inspect:
            # answer_not_contains must never pass vacuously.
            found = in_range and want.lower() in answer.lower()
            if in_range and not answer.strip():
                checks.append(Check(
                    name, False,
                    "answer is empty; nothing was inspected, "
                    "absence proves nothing",
                    required=required))
                continue
            if not in_range:
                checks.append(Check(
                    name, False,
                    f"command_index {raw_idx!r} out of range; "
                    "no answer was inspected",
                    required=required))
                continue
            checks.append(Check(
                name, found if kind == "answer_contains"
                else not found,
                f"answer[{idx}]={answer[:200]!r} text={want!r}",
                required=required))
        elif kind == "stale_modal_absent":
            checks.append(t20.stale_modal_check(
                name, t20.windows(), required=required))
        elif kind == "job_new":
            s, jobs_after = _panel(h, "/api/panel/jobs")
            checks.append(
                Check(name, None, f"jobs API error: {jobs_after}",
                      required=required) if s is None else
                t20.new_job_check(
                    name, jobs_before, jobs_after,
                    [_fill(h, str(n)) for n in chk["needles"]],
                    required=required))
        elif kind == "job_absent":
            s, jobs_after = _panel(h, "/api/panel/jobs")
            needles = [_fill(h, str(n)).lower()
                       for n in chk["needles"]]
            blob = json.dumps(jobs_after).lower()
            checks.append(Check(
                name,
                None if s is None else
                not any(n in blob for n in needles),
                f"http={s} needles={needles} present="
                f"{[n for n in needles if n in blob]}",
                required=required))
        elif kind in ("memory_contains", "memory_absent"):
            query = _fill(h, str(chk["query"]))
            from urllib.parse import quote as _quote
            s, body = _panel(
                h, f"/api/panel/memory?q={_quote(query, safe='')}")
            found = _fill(h, str(chk["text"])) in json.dumps(body)
            checks.append(Check(
                name,
                None if s is None else
                (found if kind == "memory_contains" else not found),
                f"http={s} found={found}", required=required))
        elif kind == "progress_cancelled":
            states = [s for r in ress
                      for s in r.final_states.values()]
            checks.append(Check(
                name,
                any(str(s).strip().lower() in (
                    "cancelled", "canceled") for s in states)
                or None,
                f"final_states={states} (None=unproven, never "
                "a pass)", required=required))
    if not task.get("sensitive"):
        h.shot(f"{tid}-end")
    return checks, ress


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Unseen-holdout runner (spec supplied at "
                    "runtime; commands never committed).")
    ap.add_argument("--spec", default="",
                    help="local JSON spec path (coordinator-written)")
    ap.add_argument("--dry-run", action="store_true",
                    help="validate spec + print ids/check types; "
                         "no requests, commands shown as hashes")
    ap.add_argument("--yes", action="store_true",
                    help="actually run on this PC (coordinator only)")
    ap.add_argument("--only", default="", help="e.g. H01,H03")
    ap.add_argument("--root", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--timeout-scale", type=float, default=1.0)
    ap.add_argument("--keep-files", action="store_true")
    ap.add_argument("--stop-on-fail", action="store_true")
    for key, default in t20.DEFAULT_BUDGETS.items():
        ap.add_argument("--" + key.replace("_", "-"), type=float,
                        default=default)
    args = ap.parse_args()
    if not args.spec:
        print("USAGE ERROR: --spec <local holdout spec.json> is "
              "required; holdout commands are supplied at runtime, "
              "never built in")
        return 2
    try:
        spec = json.loads(Path(args.spec).read_text(
            encoding="utf-8"))
    except Exception as e:
        print(f"USAGE ERROR: cannot read spec: {type(e).__name__}: {e}")
        return 2
    problems = validate_spec(spec) + t20.budget_problems(
        t20.budgets_from_args(args))
    only = {x.strip().upper() for x in args.only.split(",")
            if x.strip()}
    known = [t.get("id") for t in spec.get("tasks", [])
             if isinstance(t, dict)]
    unknown = sorted(only - set(known))
    if unknown:
        problems.append(f"--only unknown id(s): {unknown}")
    selected = [t for t in spec.get("tasks", [])
                if isinstance(t, dict)
                and (not only or t.get("id") in only)]
    if not selected and not problems:
        problems.append("selection is empty; nothing would run")
    if not _finite_number(args.timeout_scale, 0.01, 100):
        problems.append(
            "--timeout-scale must be finite, 0.01..100")
    if problems:
        print("USAGE ERROR:", "; ".join(problems))
        return 2
    if args.dry_run:
        for task in selected:
            hashes = [hashlib.sha256(c.encode()).hexdigest()[:12]
                      for c in task["commands"]]
            print(f"{task['id']}  {task.get('title', '')}  "
                  f"commands={len(task['commands'])} "
                  f"sha256={hashes} checks="
                  f"{[c['type'] for c in task['checks']]}")
        print(f"{len(selected)} holdout(s) selected. Spec valid; "
              "no requests made.")
        return 0
    if not args.yes:
        print("Refusing to run without --yes. Use --dry-run to "
              "inspect. This harness drives the real desktop.")
        return 2
    if os.name != "nt":
        print("This harness must run on Shreesh's Windows PC.")
        return 2
    root = Path(args.root) if args.root else (
        Path(__file__).resolve().parent
        if (Path(__file__).resolve().parent / ".env").exists()
        else t20.DEFAULT_ROOT)
    venv_py = root / ".venv312" / "Scripts" / "python.exe"
    if venv_py.exists() and \
            Path(sys.executable).resolve() != venv_py.resolve() and \
            not os.environ.get("HOLDOUT_NO_REEXEC"):
        env = dict(os.environ, HOLDOUT_NO_REEXEC="1",
                   JARVIS_DISABLE_VOICE_AUTOSTART="1")
        return subprocess.run(
            [str(venv_py), str(Path(__file__).resolve()),
             *sys.argv[1:]], cwd=root, env=env).returncode
    out = Path(args.out_dir) if args.out_dir else \
        root / "holdout-runs" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    hargs = SimpleNamespace(
        timeout_scale=args.timeout_scale,
        keep_files=args.keep_files, sensitive_shots=False,
        **t20.budgets_from_args(args))
    h = t20.Harness(hargs, root, out)
    budgets = t20.budgets_from_args(args)
    if not t20.preflight(h):
        _write_summary(h, selected, overall="FAIL", exit_code=3)
        return 3
    try:
        for task in selected:
            tid = task["id"]
            h.log("task_start", msg=f"{tid} {task.get('title', '')}",
                  task=tid)
            start = time.time()
            resource_start = t20.resource_snapshot()
            shots_before = len(h.shots_taken)
            try:
                checks, ress = run_task(h, task)
            except Exception as e:
                checks = [Check("harness_task_completed", False,
                                f"{type(e).__name__}: {e}")]
                ress = []
            elapsed = round(time.time() - start, 2)
            checks = checks + t20.budget_checks(
                ress, budgets, resource_start,
                t20.resource_snapshot(), task_elapsed_s=elapsed)
            cursor_ok = any(
                c.name in ("cursor_label_judged",
                           "overlay_service_rendered_frames")
                and c.ok is True for c in checks) and all(
                c.ok is True for c in checks
                if c.name in ("cursor_label_judged",
                              "overlay_service_rendered_frames"))
            checks.append(t20.visual_evidence_check(
                h.shots_taken[shots_before:],
                privacy_exempt=bool(task.get("sensitive")),
                cursor_evidence_ok=cursor_ok))
            v = t20.verdict(checks, ress)
            h.results.append({
                "id": tid, "title": task.get("title", ""),
                "verdict": v,
                "commands": [_fill(h, c)
                             for c in task["commands"]],
                **t20.advisory_notes(checks),
                "checks": [c.to_dict() for c in checks],
                "elapsed_s": elapsed,
                "cursor_labels": [lbl for r in ress
                                  for lbl in r.cursor_labels],
                "latency": [{
                    "elapsed_s": r.elapsed_s,
                    "first_progress_s": r.first_progress_s,
                    "first_cursor_s": r.first_cursor_s,
                    "overlay_frames_delta":
                        r.overlay_frames_delta} for r in ress],
                "screenshots": h.shots_taken[shots_before:]})
            h.log("task_end", msg=f"{tid} {v}", task=tid, verdict=v)
            if args.stop_on_fail and v != "PASS":
                break
    finally:
        t20.cleanup(h)
        summary = _write_summary(h, selected)
    return summary["exit_code"]


def _write_summary(h, selected, overall=None, exit_code=None):
    ids = [t["id"] for t in selected]
    by_id = {r["id"]: r["verdict"] for r in h.results}
    if overall is None:
        overall = "PASS" if ids and all(
            by_id.get(i) == "PASS" for i in ids) else (
            "FAIL" if any(v == "FAIL" for v in by_id.values())
            else "INCOMPLETE")
    if exit_code is None:
        exit_code = 0 if overall == "PASS" else 1
    counts = {}
    for r in h.results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    summary = {"run_id": h.run_id, "overall": overall,
               "exit_code": exit_code, "selected": ids,
               "counts": counts, "tasks": h.results,
               "events": str(h.events_path),
               "screenshots": str(h.shots),
               "note": "Holdout PASS requires every core check "
                       "proven as a baseline delta within "
                       "budgets; UNVERIFIED is not a pass. Spec "
                       "commands live only in this local run "
                       "folder; keep it local."}
    h.out.mkdir(parents=True, exist_ok=True)
    (h.out / "summary.json").write_text(
        json.dumps(t20.redact(summary), indent=2,
                   ensure_ascii=False), encoding="utf-8")
    lines = [f"# JARVIS unseen holdouts {h.run_id}", "",
             f"Overall: **{overall}** (exit {exit_code})  "
             f"Selected: {', '.join(ids)}  Counts: {counts}", ""]
    for r in h.results:
        lines.append(f"## {r['id']} {r['title']} — {r['verdict']} "
                     f"({r['elapsed_s']}s)")
        for c in r["checks"]:
            mark = {True: "PASS", False: "FAIL",
                    None: "UNVERIFIED"}[c["ok"]]
            lines.append(f"  - [{mark}] {c['name']}"
                         f"{'' if c['required'] else ' (advisory)'}"
                         f": {c['evidence']}")
        lines.append("")
    (h.out / "summary.md").write_text("\n".join(lines),
                                     encoding="utf-8")
    print(f"HOLDOUT {overall} counts={counts} summary="
          f"{h.out / 'summary.md'}", flush=True)
    return summary


if __name__ == "__main__":
    raise SystemExit(main())
