"""Human operator: perceive -> plan -> act -> verify -> repair.

The systematic order of a human brain, automated: observe the real
surface, resolve the target in that fresh observation, act with human
pacing, re-observe, and demand evidence the step worked. On mismatch,
repair: re-observe, fuzzy re-resolve, retry, then re-plan via callback.
Successful trajectories become learned routines for instant replay.

Governance is the nine broad toggles through ProfileGate -- one yes
for email, then JARVIS just uses Gmail in Chrome like its user does.
Kill switch and foreground lock are first-class: one foreground actor,
background lanes bounded, stop means stop.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, List, Optional

from friday.human.perception import (
    Observation, diff, reading_source, redacted_cap,
    scope_widened)
from friday.human.routines import RoutineStep, RoutineStore
from friday.human.surfaces import (
    Surface, filename_in_text, ssrf_refusal)
from friday.planner._constraints import (
    positive_text as _positive_text)
from friday.profile.autonomy import ProfileGate
from friday.exc_note import exc_note
from friday.kill_control import kill_switch_blocked
from friday.re_gate import GatedRe as _GatedRe

# Verify/classify lanes run many distinct regexes per step
# over observation text; share the compiled cache + gates.
re = _GatedRe(re)  # type: ignore[assignment]

from friday.human.executor_core import ACTIONS  # noqa: F401  (single source: executor_core contract)
from friday.human.executor_core import (
    HARD_UNEXPECTED_KINDS, unexpected_screen)

# File-mutation step action -> file_mutation op. Distinct
# actions (not one file_mutate verb) so the frozen gate sees
# the real verb: delete_file carries the commit token and
# stays exact-approval, the benign four are allowlisted.
FILE_MUTATE_OPS = {
    "create_folder": "mkdir", "rename_file": "rename",
    "copy_file": "copy", "move_file": "move",
    "delete_file": "delete"}

# Media round 4 state targets (crazy82): each is verified
# by exact state/identity read-back, never a playing flag.
_MEDIA4_TARGETS = frozenset((
    "queue_add", "queue_next", "up_next", "queue_show",
    "autoplay_on", "autoplay_off", "crossfade_on",
    "crossfade_off", "gapless_on", "gapless_off",
    "lyrics_show", "lyrics_hide", "karaoke_on",
    "karaoke_off", "subtitles_on", "subtitles_off",
    "subtitles_language", "audio_output", "cast_to",
    "cast_stop", "miniplayer_on", "miniplayer_off",
    "pip_on", "pip_off", "like", "dislike", "save_library",
    "playlist_create", "playlist_add", "resume_position",
    "chapter_to", "live_edge", "premiere_notify",
    # Media round 5 (crazy108).
    "queue_remove", "queue_clear", "queue_move_top",
    "playlist_remove", "audio_track", "seek_percent",
    "fullscreen_on", "fullscreen_off", "quality_set",
    "skip_segment", "watch_later_add", "sleep_timer",
    "sleep_timer_off", "episode_next", "episode_previous",
    "episode_to",
    # Media round 6 (crazy130).
    "skip_ad", "playlist_play", "queue_move_bottom",
    "watch_later_remove", "unlike",
    # Media round 7 (crazy148).
    "undislike", "queue_move_up", "queue_move_down"))

# File-ops step action -> file_ops op (fileops55). Distinct
# actions so the frozen gate sees the real verb: the read-only
# lanes and preview are benign by construction (confined,
# secret-excluding, preview changes nothing), extract writes
# only into a fresh no-overwrite destination like copy_file,
# and confirm_bulk_rename carries the commit token so applying
# a previewed bulk rename needs exact approval, like delete.
FILE_OPS = {
    "extract_archive": "extract_archive",
    "find_duplicates": "find_duplicates",
    "preview_bulk_rename": "preview_bulk_rename",
    "confirm_bulk_rename": "apply_bulk_rename",
    "search_files": "search_files",
    "list_recent_files": "recent_files",
    "check_disk_space": "disk_space",
    # crazy75: properties read-only, compress confined
    # no-overwrite like extract, empty-folder preview changes
    # nothing; confirm_empty_cleanup carries the commit token
    # (recycle), like confirm_bulk_rename/delete.
    "file_properties": "file_properties",
    "compress_archive": "compress_archive",
    "preview_empty_folders": "preview_empty_folders",
    "confirm_empty_cleanup": "apply_empty_cleanup"}

_FILE_OP_SPEC_KEYS = {
    "extract_archive": {"dest"},
    "find_duplicates": set(),
    "preview_bulk_rename": {"prefix", "suffix", "find",
                            "replace", "template", "start",
                            "extensions", "recursive"},
    "confirm_bulk_rename": set(),
    "search_files": {"query", "mode"},
    "list_recent_files": {"limit"},
    "check_disk_space": set(),
    "file_properties": set(),
    # No password key: a password-protected archive is a
    # human lane, never silently a plain zip.
    "compress_archive": {"dest"},
    "preview_empty_folders": set(),
    "confirm_empty_cleanup": set(),
}

_ARCHIVE_SUFFIXES = (".zip", ".tar", ".tgz", ".tar.gz",
                     ".tar.bz2", ".tar.xz")


def _safe_op_arg(value) -> bool:
    if not isinstance(value, str) or not value.strip() \
            or len(value) > 500:
        return False
    if any(ch in value for ch in '\n\r"<>|&;`$') or \
            ".." in re.split(r"[/\\]", value):
        return False
    from friday.secrets_text import contains_secret
    return not contains_secret(value)


def validate_file_op_spec(action, target, text):
    """(kwargs|None, error): strict step-spec validation shared
    by the deterministic grammar, model-step parsing and
    executor dispatch. ``target`` is the source/root/path,
    ``text`` a JSON object of op parameters. Unknown keys,
    wrong types and unsafe args are refused, never coerced;
    confinement itself is enforced again in file_ops."""
    import json as _json
    if action not in FILE_OPS:
        return None, f"unknown file operation {action!r}"
    if not _safe_op_arg(target):
        return None, f"{action} target is not a safe path"
    spec = {}
    if isinstance(text, str) and text.strip():
        try:
            spec = _json.loads(text)
        except ValueError:
            return None, f"{action} spec is not JSON"
    elif text not in ("", None):
        return None, f"{action} spec must be JSON text"
    if not isinstance(spec, dict) or \
            set(spec) - _FILE_OP_SPEC_KEYS[action]:
        return None, f"{action} spec has unknown keys"
    if action == "extract_archive":
        if not target.strip().lower().endswith(
                _ARCHIVE_SUFFIXES):
            return None, "extract_archive target is not an " \
                         "archive name"
        if not _safe_op_arg(spec.get("dest")):
            return None, "extract_archive needs a safe dest"
        return {"source": target, "dest": spec["dest"]}, ""
    if action == "find_duplicates":
        return {"root": target}, ""
    if action == "check_disk_space":
        return {"path": target}, ""
    if action in ("confirm_bulk_rename",
                  "confirm_empty_cleanup"):
        # Confirmation is the gate clearance at dispatch, never
        # a spec field a planner/model can assert for itself.
        return {"plan": None, "confirmed": True}, ""
    if action == "file_properties":
        return {"source": target}, ""
    if action == "preview_empty_folders":
        return {"root": target}, ""
    if action == "compress_archive":
        dest = spec.get("dest", "")
        if dest and (not _safe_op_arg(dest)
                     or not dest.strip().lower()
                     .endswith(".zip")):
            return None, ("compress_archive dest must be a "
                          "safe .zip path")
        return {"source": target, "dest": dest}, ""
    if action == "search_files":
        query = spec.get("query")
        mode = spec.get("mode", "name")
        if not isinstance(query, str) or not query.strip() \
                or len(query) > 500 \
                or any(ord(c) < 0x20 for c in query):
            return None, "search_files needs a query"
        from friday.secrets_text import contains_secret
        if contains_secret(query):
            return None, "search_files query refused"
        if mode not in ("name", "content", "both", "exact"):
            return None, "search_files mode must be name, " \
                         "content, both or exact"
        return {"root": target, "query": query,
                "mode": mode}, ""
    if action == "list_recent_files":
        limit = spec.get("limit", 20)
        if isinstance(limit, bool) \
                or not isinstance(limit, int) \
                or not 1 <= limit <= 1000:
            return None, "list_recent_files limit must be " \
                         "1..1000"
        return {"root": target, "limit": limit}, ""
    # preview_bulk_rename
    kwargs = {"root": target}
    for key in ("prefix", "suffix", "replace", "template"):
        if key in spec:
            value = spec[key]
            if not isinstance(value, str) or len(value) > 200 \
                    or any(ch in value for ch in '\n\r<>|&;`$') \
                    or "/" in value or "\\" in value:
                return None, f"bulk rename {key} is not a " \
                             "safe name pattern"
            kwargs[key] = value
    if "find" in spec:
        if not isinstance(spec["find"], str) \
                or not spec["find"] or len(spec["find"]) > 200 \
                or "/" in spec["find"] \
                or "\\" in spec["find"]:
            return None, "bulk rename find is not safe text"
        kwargs["find"] = spec["find"]
    if "start" in spec:
        if isinstance(spec["start"], bool) \
                or not isinstance(spec["start"], int) \
                or spec["start"] < 1:
            return None, "bulk rename start must be positive"
        kwargs["start"] = spec["start"]
    if "extensions" in spec:
        exts = spec["extensions"]
        if not isinstance(exts, list) or not exts \
                or len(exts) > 20 or any(
                    not isinstance(e, str)
                    or not re.fullmatch(r"\.?[A-Za-z0-9]{1,8}", e)
                    for e in exts):
            return None, "bulk rename extensions invalid"
        kwargs["extensions"] = exts
    if "recursive" in spec:
        if spec["recursive"] is not True \
                and spec["recursive"] is not False:
            return None, "bulk rename recursive must be bool"
        kwargs["recursive"] = spec["recursive"]
    styles = sum((
        bool(kwargs.get("template")),
        "find" in kwargs,
        bool(kwargs.get("prefix") or kwargs.get("suffix"))))
    if styles != 1:
        return None, "bulk rename needs exactly one pattern"
    if "replace" in kwargs and "find" not in kwargs:
        return None, "bulk rename replace needs find"
    return kwargs, ""


def _file_op_evidence(action, target, result) -> str:
    """Evidence string from a file_ops result dict. Raises
    ValueError on a malformed result: a surface claim without
    the lane's own counts/flags is not evidence."""
    if not isinstance(result, dict):
        raise ValueError(
            f"{action} surface returned no result dict")

    def need(key, types):
        value = result.get(key)
        if isinstance(value, bool) and types is not bool:
            raise ValueError(f"{action} result {key} invalid")
        if not isinstance(value, types):
            raise ValueError(f"{action} result {key} invalid")
        return value

    def listing(rows, cap=20):
        shown = "; ".join(rows[:cap])
        if len(rows) > cap:
            shown += f"; (+{len(rows) - cap} more)"
        return shown

    if action == "extract_archive":
        dest = need("dest", str)
        files = need("files", int)
        nbytes = need("bytes", int)
        if result.get("verified") is not True or files < 0 \
                or nbytes < 0:
            raise ValueError("extract_archive unverified")
        base = re.split(r"[/\\]", target)[-1]
        return (f"evidence: file extract_archive {base} -> "
                f"{dest} files={files} bytes={nbytes} verified")
    if action == "find_duplicates":
        root = need("root", str)
        groups = need("groups", list)
        scanned = need("scanned", int)
        complete = need("complete", bool)
        rows = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(
                    group.get("paths"), list):
                raise ValueError("duplicate group malformed")
            rows.append(" = ".join(
                str(p) for p in group["paths"]))
        return (f"evidence: file find_duplicates {root} "
                f"groups={len(groups)} scanned={scanned} "
                f"complete={str(complete).lower()}"
                + (f": {listing(rows)}" if rows else ""))
    if action == "preview_bulk_rename":
        preview = need("preview", list)
        unchanged = need("unchanged", int)
        if not all(isinstance(r, str) for r in preview):
            raise ValueError("bulk rename preview malformed")
        return (f"evidence: file preview_bulk_rename {target} "
                f"renames={len(preview)} "
                f"unchanged={unchanged} preview only, nothing "
                f"renamed"
                + (f": {listing(preview)}" if preview else ""))
    if action == "confirm_bulk_rename":
        renamed = need("renamed", int)
        preview = need("preview", list)
        if result.get("verified") is not True or renamed < 1 \
                or renamed != len(preview):
            raise ValueError("bulk rename apply unverified")
        return (f"evidence: file confirm_bulk_rename "
                f"renamed={renamed} verified: "
                f"{listing([str(r) for r in preview])}")
    if action == "search_files":
        root = need("root", str)
        matches = need("matches", list)
        scanned = need("scanned", int)
        complete = need("complete", bool)
        mode = need("mode", str)
        rows = []
        for match in matches:
            if not isinstance(match, dict) or not isinstance(
                    match.get("path"), str):
                raise ValueError("search match malformed")
            rows.append(match["path"])
        return (f"evidence: file search_files {root} "
                f"mode={mode} matches={len(matches)} "
                f"scanned={scanned} "
                f"complete={str(complete).lower()}"
                + (f": {listing(rows)}" if rows else ""))
    if action == "list_recent_files":
        root = need("root", str)
        files = need("files", list)
        scanned = need("scanned", int)
        complete = need("complete", bool)
        rows = []
        for row in files:
            if not isinstance(row, dict) or not isinstance(
                    row.get("path"), str):
                raise ValueError("recent file row malformed")
            marks = []
            if row.get("future") is True:
                marks.append("future timestamp")
            if row.get("partial") is True:
                marks.append("partial download")
            if row.get("hidden") is True:
                marks.append("hidden")
            rows.append(row["path"] + (
                f" ({', '.join(marks)})" if marks else ""))
        return (f"evidence: file list_recent_files {root} "
                f"files={len(files)} scanned={scanned} "
                f"complete={str(complete).lower()}"
                + (f": {listing(rows)}" if rows else ""))
    if action == "check_disk_space":
        path = need("path", str)
        total = need("total", int)
        used = need("used", int)
        free = need("free", int)
        percent_free = result.get("percent_free")
        human = need("human", dict)
        if total <= 0 or used < 0 or free < 0 \
                or used + free > total \
                or not isinstance(percent_free, (int, float)) \
                or isinstance(percent_free, bool) \
                or not all(isinstance(human.get(k), str)
                           for k in ("total", "used", "free")):
            raise ValueError("disk figures inconsistent")
        return (f"evidence: file check_disk_space {path} "
                f"free={human['free']} ({free} bytes) "
                f"total={human['total']} used={human['used']} "
                f"percent_free={percent_free} verified")
    if action == "file_properties":
        path = need("path", str)
        kind = need("kind", str)
        size = need("size", int)
        human = need("human_size", str)
        modified = need("modified_iso", str)
        complete = need("complete", bool)
        if kind not in ("file", "folder") or size < 0:
            raise ValueError("properties result malformed")
        flags = [key for key in (
            "readonly", "hidden", "is_shortcut", "partial")
            if result.get(key) is True]
        if result.get("cloud_placeholder") is True:
            flags.append("cloud_placeholder")
        return (f"evidence: file file_properties {path} "
                f"kind={kind} size={size} bytes ({human}) "
                f"modified={modified} "
                f"complete={str(complete).lower()}"
                + (f" {' '.join(flags)}" if flags else "")
                + " verified")
    if action == "compress_archive":
        dest = need("dest", str)
        files = need("files", int)
        nbytes = need("bytes", int)
        archive_bytes = need("archive_bytes", int)
        if result.get("verified") is not True or files < 1 \
                or nbytes < 0 or archive_bytes < 0:
            raise ValueError("compress_archive unverified")
        base = re.split(r"[/\\]", target)[-1]
        return (f"evidence: file compress_archive {base} -> "
                f"{dest} files={files} bytes={nbytes} "
                f"archive_bytes={archive_bytes} verified")
    if action == "preview_empty_folders":
        root = need("root", str)
        folders = need("folders", list)
        complete = need("complete", bool)
        if not all(isinstance(f, str) for f in folders):
            raise ValueError("empty-folder preview malformed")
        return (f"evidence: file preview_empty_folders {root} "
                f"folders={len(folders)} "
                f"complete={str(complete).lower()} preview "
                "only, nothing recycled"
                + (f": {listing(folders)}" if folders else ""))
    if action == "confirm_empty_cleanup":
        recycled = need("recycled", int)
        folders = need("folders", list)
        if result.get("verified") is not True \
                or recycled < 1 or recycled != len(folders):
            raise ValueError("empty cleanup unverified")
        return (f"evidence: file confirm_empty_cleanup "
                f"recycled={recycled} verified: "
                f"{listing([str(f) for f in folders])}")
    raise ValueError(f"unknown file operation {action!r}")

log = logging.getLogger("jarvis.operator")


def _exc_note(exc) -> str:
    """Typed diagnostic; empty str(exc) must not erase type."""
    return exc_note(exc, limit=1000)


def _goal_log(goal) -> str:
    """Redacted, truncated goal for logs: goals can carry
    secrets/PII and must not land in log files verbatim."""
    return redacted_cap(goal, 120)


def _flag(obj, name: str) -> bool:
    """Strict boolean step flag: "false"/1 from JSON-ish planner
    output must not enable optional/exact/submit-key semantics."""
    return getattr(obj, name, False) is True


def _gate_allowed(decision) -> bool:
    # Contradictory verdict (allowed beside needs_approval) is
    # not an approval: the approval demand wins until the
    # exact-approval path replaces the decision outright.
    # Corrupt needs_approval ("true"/1/None) is unknown, not
    # "no approval needed"; an error/denied sibling beside
    # allowed is a contradictory verdict, never an approval.
    if getattr(decision, "allowed", False) is not True:
        return False
    if getattr(decision, "needs_approval", False) is not False:
        return False
    if getattr(decision, "error", None):
        return False
    # Explicit-failure siblings beside allowed: approved/
    # verified/done present and not exactly True, or a
    # denied/blocked/failed flag not exactly False, or a
    # failure reason, is a contradictory verdict.
    for name in ("ok", "success", "complete", "completed", "verified", "done", "visible", "allowed", "approved", "foreground", "passed", "succeeded", "ready", "landed", "executed", "applied", "sent", "played", "confirmed"):
        if hasattr(decision, name) \
                and getattr(decision, name) is not True:
            return False
    for name in ("denied", "blocked", "failed", "failure", "cancelled", "canceled", "refused", "killed", "timed_out", "timeout", "partial", "skipped", "incomplete", "unverified", "needs_approval", "needs_choice", "unknown", "not_found", "captcha", "stale", "ambiguous", "hidden", "disabled", "offscreen", "aborted", "expired"):
        if hasattr(decision, name) \
                and getattr(decision, name) is not False:
            return False
    reason = getattr(decision, "reason", "")
    if isinstance(reason, str) and re.search(
            r"\b(denied|refused|blocked|failed|failure|"
            r"not allowed|needs approval|killed)\b",
            reason, re.IGNORECASE):
        return False
    for _field in ("status", "result", "state",
                   "outcome", "verdict"):
        if hasattr(decision, _field):
            _value = getattr(decision, _field)
            if not isinstance(_value, str):
                return False
            if re.sub(r"[^a-z0-9]+", "_",
                      _value.strip().lower()).strip("_") in (
                    "failed", "failure", "error", "errored", "unknown", "partial", "cancelled", "canceled", "refused", "blocked", "captcha", "truncated", "pending", "incomplete", "in_progress", "not_ok", "unsuccessful", "timed_out", "timeout", "denied", "killed", "needs_approval", "needs_choice", "skipped", "unverified", "not_found", "stale", "ambiguous", "hidden", "disabled", "offscreen", "aborted", "expired", "awaiting_approval", "needs_human", "human", "ask", "not_confirmed", "unconfirmed", "not_visible", "fail"):
                return False
    return True


def _gate_needs(decision) -> bool:
    return getattr(decision, "needs_approval", False) is True


def _gate_reason(decision) -> str:
    reason = redacted_cap(getattr(decision, "reason", ""), 500)
    return reason or "gate decision unavailable"


def _strip_attempt_diagnostics(text: str) -> str:
    """Evidence minus its trailing attempt-history bracket.

    A bounded ladder that eventually verifies the end state
    reports the earlier rungs as diagnostics ("evidence:
    playback paused: X (verified read-back) [attempts:
    session pause sent still playing; retry
    SurfaceUnavailable: playback playing ...]").  Those
    earlier states are history, not the final read-back:
    judging the whole string turned a verified pause/resume
    -- and, at serialisation, a conclusively reopened file
    -- into a claimed error.  Only the bracketed attempt
    history is removed; failure wording in the main
    evidence segment still fails, and a claim that exists
    only inside the bracket proves nothing.  Every claim
    layer (step verify, StepResult/TaskResult serialisation,
    honest-ok) must judge this same main segment, or a
    later layer overturns a final state an earlier layer
    already proved (fix94: T10 reopen PASS claimed error
    because _failure_evidence scanned the bracket).

    The named telemetry brackets the surface prepends to
    every command's evidence (vision-counters[...],
    pointer[...], desktop-awareness[...],
    modal-recovery[...]) are the same kind of diagnostic,
    not the verdict: pointer[attribution=unknown
    error=pointer_origin_unknown] beside a conclusive
    reopen/play/open read-back read as "unknown error"
    failure wording and flipped honest-ok, progress and
    the reopen bundle to error (suite68).  They are
    removed balanced (desktop-awareness nests
    vision-counters) wherever they sit; a claim or a
    failure that exists only inside one proves nothing,
    and failure wording in the remaining main segment
    still fails exactly as before.  An unbalanced
    telemetry bracket is left in place, never stripped
    to the end of the string where it could hide a
    real failure report behind it."""
    out = str(text or "")
    while True:
        match = re.search(
            r"\[\s*(?:earlier\s+)?attempts\s*:", out,
            re.IGNORECASE)
        if not match:
            break
        depth = 0
        end = -1
        for index in range(match.start(), len(out)):
            if out[index] == "[":
                depth += 1
            elif out[index] == "]":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end < 0:
            out = out[:match.start()].rstrip(" ;")
            break
        out = (out[:match.start()].rstrip(" ;")
               + out[end + 1:])
    _telemetry_removed = False
    while True:
        match = re.search(
            r"(?<![\w-])(?:vision-counters|pointer|"
            r"desktop-awareness|modal-recovery)\[",
            out, re.IGNORECASE)
        if not match:
            break
        depth = 0
        end = -1
        for index in range(match.end() - 1, len(out)):
            if out[index] == "[":
                depth += 1
            elif out[index] == "]":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end < 0:
            break
        out = out[:match.start()] + out[end + 1:]
        _telemetry_removed = True
    if not _telemetry_removed:
        return out
    # Separator artifacts the removal leaves behind
    # ("evidence:  |  | body", "lead |  | rest",
    # "body | ") are punctuation, not evidence segments.
    while True:
        cleaned = re.sub(
            r"\|\s*(?:\|\s*)+", "| ", out)
        cleaned = re.sub(
            r"(?i)(evidence:)(?:\s*\|\s*|\s{2,})", r"\1 ",
            cleaned, count=1) \
            if cleaned.lstrip().lower().startswith(
                "evidence:") else cleaned
        cleaned = re.sub(r"^\s*\|\s*", "", cleaned)
        cleaned = re.sub(r"\s*\|\s*$", "", cleaned)
        if cleaned == out:
            return out
        out = cleaned


def _failure_evidence(value) -> bool:
    """Explicit-failure wording in evidence/detail beside an
    ok claim: "failed to send" / "timed out" / "partially
    done" is a failure report, never success.  Negated
    shapes ("no error", "error dialog dismissed",
    "0 failed") are the success report, not a failure.
    Attempt-history bracket wording is superseded history
    beside a conclusive main segment, never the verdict."""
    if not isinstance(value, str) or not value.strip():
        return False
    text = _strip_attempt_diagnostics(
        value[:20000])[:4000].lower()
    # Filename/path tokens are names, not verdicts:
    # reopening error-log.txt / failed-notes.md conclusively
    # must not read as failure wording (fix94 holdout).
    text = re.sub(r"\S+\.[a-z0-9]{1,8}\b", " ", text)
    text = re.sub(
        r"\b(no|without|zero|0)\s+(?:\w+\s+){0,2}"
        r"(?:error|errors|failed|failures?)\b", " ", text)
    text = re.sub(
        r"\berror\s+(?:dialog\s+)?"
        r"(?:gone|closed|dismissed|cleared)\b", " ", text)
    # Resolved-wall shapes (prod28-d): a wall that
    # was dismissed/passed/lifted beside the landed
    # state is history, not the verdict.
    text = re.sub(
        r"\b(?:error|warning|popup|pop-up|security\s+check)"
        r"\s+(?:resolved|dismissed|closed|cleared|passed"
        r"|verified|gone)\b", " ", text)
    text = re.sub(
        r"\brate\s+limit\s+(?:lifted|removed|cleared)\b",
        " ", text)
    # Resolved-wall shapes next (prod29-d): a solved
    # captcha, a restored session/connection, a
    # succeeded retry or an unlocked account beside
    # the landed state is history, not the verdict.
    text = re.sub(
        r"\b(?:captcha|security\s+check)\s+"
        r"(?:solved|passed|completed|verified)\b",
        " ", text)
    text = re.sub(
        r"\b(?:session|connection|account)\s+"
        r"(?:restored|unlocked|recovered)\b",
        " ", text)
    text = re.sub(
        r"\bretry\s+(?:succeeded|completed|passed)\b",
        " ", text)
    # Resolved-wall shapes next (prod30-d): a
    # dismissed warning/alert, a completed
    # maintenance/outage or a verified/
    # reactivated account beside the landed
    # state is history, not the verdict.
    text = re.sub(
        r"\b(?:security\s+)?(?:warning|alert|check)"
        r"\s+(?:resolved|dismissed|closed|cleared"
        r"|passed|verified|gone)\b", " ", text)
    text = re.sub(
        r"\b(?:maintenance|outage|downtime)"
        r"\s+(?:completed|finished|over|ended|done)\b",
        " ", text)
    text = re.sub(
        r"\b(?:account|session|connection)\s+"
        r"(?:verified|activated|reactivated"
        r"|reinstated|unblocked)\b", " ", text)
    # Resolved-wall shapes next (prod31-d): a
    # recovered failure/incident, a lifted
    # restriction/block/suspension/ban, a
    # released hold or a passed challenge beside
    # the landed state is history, not verdict.
    text = re.sub(
        r"\b(?:failure|incident|issue|problem|"
        r"outage|downtime|error)\s+"
        r"(?:recovered|resolved|cleared|over|ended)\b",
        " ", text)
    text = re.sub(
        r"\b(?:restriction|block|suspension|ban|"
        r"lock|flag|rate\s+limit)\s+"
        r"(?:lifted|removed|cleared|released)\b",
        " ", text)
    text = re.sub(
        r"\b(?:hold|queue)\s+"
        r"(?:released|cleared)\b", " ", text)
    text = re.sub(
        r"\b(?:challenge|verification)\s+"
        r"(?:passed|completed|verified)\b",
        " ", text)
    # Resolved-wall shapes next (prod32-d): an
    # ended suspension/restriction/outage, a
    # finished maintenance, a succeeded
    # verification or a restored login/session
    # beside the landed state is history.
    text = re.sub(
        r"\b(?:suspension|restriction|ban|outage|"
        r"downtime|maintenance|lockdown)\s+"
        r"(?:ended|finished|over|lifted|removed)\b",
        " ", text)
    text = re.sub(
        r"\b(?:verification|captcha|challenge|login|"
        r"sign[- ]in|authentication)\s+"
        r"(?:succeeded|successful|passed|completed)\b",
        " ", text)
    text = re.sub(
        r"\b(?:login|session|account|access)\s+"
        r"(?:restored|reinstated|reactivated|"
        r"unblocked|unlocked)\b", " ", text)
    text = re.sub(r"\bfailed\s*[:=]\s*0\b", " ", text)
    return bool(re.search(
        r"\b(failed|failure|timed\s+out|timeout|partially|"
        r"partial|unverified|not\s+sent|not\s+done|"
        r"did\s+not\s+(?:send|complete|finish|work)|"
        r"could\s+not|unable\s+to|error\s*[:\-]|"
        r"unsuccessful|undelivered|not\s+playing|"
        # Pending/wall evidence beside an ok claim
        # (prod27-d): awaiting confirmation, a
        # popup/sign-in/captcha/paywall wall or an
        # expired session is not the landed state.
        r"awaiting|popup\s+blocked|"
        r"pop-?ups?\s+blocked|sign[- ]in\s+required|"
        r"login\s+required|captcha|"
        r"session\s+expired|paywall|"
        r"age\s+verification|region\s+blocked|"
        r"not\s+available\s+in\s+your|"
        # Next wall/pending family (prod28-d):
        # insufficient funds, an exceeded/limited
        # quota, a locked/suspended account, invalid
        # credentials, a detected bot, a security
        # check, an enter-code/check-email gate, a
        # lost connection, maintenance, try-again-
        # later, a draft/scheduled message or payment
        # and an uncertain seems/appears report are
        # not the landed state beside an ok claim.
        r"insufficient\s+funds|"
        r"(?:limit|quota)\s+exceeded|rate\s+limited|"
        r"try\s+again\s+later|maintenance\s+mode|"
        r"connection\s+lost|not\s+found|"
        r"account\s+(?:locked|suspended|disabled)|"
        r"invalid\s+credentials|wrong\s+password|"
        r"bot\s+detected|security\s+check|"
        r"enter\s+(?:the\s+)?code|"
        r"check\s+your\s+email|"
        r"(?:message|payment|email|post)\s+"
        r"(?:scheduled|draft)|draft\s+saved|"
        r"(?:seems|appears|looks)\s+(?:\w+\s+)?"
        r"(?:sent|delivered|complete|completed|done)|"
        # Next wall/pending family (prod29-d): an
        # enter-otp/verify-identity/confirm-password
        # gate, a denied permission, a declined
        # payment, a restricted/deactivated account,
        # an unavailable service, a went-wrong or
        # try-again report, a pending/awaiting
        # approval or under-review state, a queued/
        # sending message, a timed-out/offline
        # connection, an invalid field, a taken
        # username, a reached limit, a full store,
        # an expired card/code, a wrong otp, a low
        # balance or a duplicate entry beside an ok
        # claim is not the landed state.
        r"enter\s+(?:the\s+)?otp|"
        r"verify\s+your\s+identity|"
        r"confirm\s+your\s+password|"
        r"are\s+you\s+human|"
        r"suspicious\s+login|"
        r"(?:permission|access)\s+denied|"
        r"(?:payment|card|transaction)\s+declined|"
        r"account\s+(?:restricted|deactivated)|"
        r"(?:service|temporarily)\s+unavailable|"
        r"something\s+went\s+wrong|"
        r"try\s+again|\bretry\b|"
        r"(?:pending|awaiting)\s+approval|"
        r"(?:message|email|post)\s+"
        r"(?:queued|sending|draft|scheduled)|"
        r"(?:draft|scheduled)\s+"
        r"(?:message|email|post)|"
        r"(?:connection|request)\s+timed\s+out|"
        r"you\s+are\s+offline|offline\s+mode|"
        r"invalid\s+(?:email|phone|address|file|"
        r"format|input|otp|code)|"
        r"(?:user|username|email|phone|address)\s+"
        r"not\s+found|username\s+taken|"
        r"(?:limit|maximum|quota)\s+reached|"
        r"(?:storage|disk|memory|quota)\s+full|"
        r"(?:card|otp|code|token|link|password)\s+"
        r"expired|wrong\s+(?:otp|code)|"
        r"(?:password|code)\s+incorrect|"
        r"incorrect\s+(?:password|code)|"
        r"(?:low|insufficient)\s+(?:balance|credit)|"
        r"balance\s+low|duplicate\s+entry|"
        r"already\s+exists|file\s+too\s+large|"
        r"empty\s+inbox|internal\s+error|"
        r"user\s+blocked\s+you|"
        r"looks\s+like\s+it\s+"
        r"(?:sent|delivered|done)|"
        r"not\s+sure\s+if\s+"
        r"(?:sent|delivered|done)|"
        r"cannot\s+confirm|unable\s+to\s+verify|"
        # Prod30-d wall/pending family next:
        # robot-check, please-wait, progress
        # gerunds, expired/invalid/required/
        # revoked/failed/down/maintenance
        # wording beside an ok claim is not
        # the landed state.
        r"robot\s+check|unusual\s+traffic|too\s+many\s+requests|please\s+wait|processing\s+payment|loading\s+payment|authorizing\s+payment|authenticating\s+user|verifying\s+account|checking\s+status|validating\s+input|confirming\s+order|submitting\s+form|uploading\s+file|downloading\s+file|installing\s+update|updating\s+app|syncing\s+data|connecting\s+server|reconnecting\s+server|refreshing\s+page|redirecting\s+page|opening\s+app|launching\s+app|starting\s+service|initializing\s+app|preparing\s+download|generating\s+report|rendering\s+page|compiling\s+code|building\s+app|deploying\s+app|publishing\s+post|saving\s+file|autosaving\s+draft|backing\s+up\s+data|restoring\s+backup|importing\s+data|exporting\s+data|converting\s+file|analyzing\s+data|scanning\s+file|searching\s+results|fetching\s+data|retrieving\s+data|in\s+queue|on\s+hold|no\s+answer|call\s+dropped|call\s+failed|network\s+error|server\s+error|gateway\s+timeout|bad\s+gateway|out\s+of\s+stock|sold\s+out|unavailable\s+item|coming\s+soon|cart\s+expired|token\s+expired|link\s+expired|code\s+expired|offer\s+expired|coupon\s+expired|coupon\s+invalid|invalid\s+coupon|price\s+changed|total\s+changed|address\s+invalid|phone\s+invalid|email\s+invalid|card\s+declined|exceeds\s+limit|maximum\s+limit|minimum\s+order|delivery\s+unavailable|not\s+deliverable|region\s+restricted|geo\s+blocked|content\s+blocked|age\s+restricted|age\s+verification|identity\s+verification|kyc\s+pending|kyc\s+required|account\s+verification|email\s+verification|phone\s+verification|two\s+factor|2fa\s+required|mfa\s+required|otp\s+required|pin\s+required|password\s+required|login\s+required|subscription\s+required|premium\s+required|upgrade\s+required|payment\s+required|action\s+required|attention\s+required|review\s+required|approval\s+required|confirmation\s+required|consent\s+required|permission\s+required|access\s+required|invite\s+only|members\s+only|private\s+account|private\s+profile|protected\s+account|suspended\s+account|banned\s+account|disabled\s+account|locked\s+account|frozen\s+account|closed\s+account|deleted\s+account|deactivated\s+account|restricted\s+account|limited\s+account|flagged\s+account|blocked\s+account|too\s+many\s+attempts|too\s+many\s+tries|attempts\s+exceeded|try\s+later|come\s+back\s+later|check\s+back\s+later|under\s+maintenance|scheduled\s+maintenance|planned\s+maintenance|system\s+maintenance|site\s+down|server\s+down|service\s+down|network\s+down|connection\s+failed|connection\s+error|connection\s+refused|connection\s+reset|dns\s+error|ssl\s+error|certificate\s+error|security\s+warning|security\s+alert|unusual\s+activity|unauthorized\s+access|forbidden\s+access|access\s+restricted|access\s+limited|access\s+revoked|permission\s+revoked|token\s+revoked|session\s+revoked|key\s+revoked|certificate\s+revoked|license\s+expired|license\s+invalid|activation\s+required|activation\s+failed|registration\s+required|registration\s+failed|signup\s+failed|login\s+failed|signin\s+failed|authentication\s+failed|authorization\s+failed|verification\s+failed|validation\s+failed|confirmation\s+failed|submission\s+failed|upload\s+failed|download\s+failed|install\s+failed|update\s+failed|sync\s+failed|backup\s+failed|restore\s+failed|import\s+failed|export\s+failed|conversion\s+failed|render\s+failed|build\s+failed|deploy\s+failed|publish\s+failed|save\s+failed|send\s+failed|delivery\s+failed|payment\s+failed|transaction\s+failed|order\s+failed|booking\s+failed|reservation\s+failed|appointment\s+failed|schedule\s+failed|reminder\s+failed|notification\s+failed|email\s+failed|sms\s+failed|message\s+failed|chat\s+failed|file\s+not\s+found|page\s+not\s+found|no\s+results|no\s+matches|nothing\s+found|empty\s+list|no\s+items"
        r"|are\s+you\s+a\s+robot|automated\s+traffic|account\s+flagged|account\s+disabled|account\s+deleted|session\s+invalid|session\s+timeout|request\s+rejected|request\s+denied|forbidden|password\s+expired|document\s+verification|address\s+verification|payment\s+pending|payment\s+processing|payment\s+rejected|card\s+expired|card\s+invalid|card\s+blocked|bank\s+declined|transaction\s+pending|order\s+cancelled|order\s+canceled|order\s+rejected|order\s+pending|booking\s+cancelled|ticket\s+unavailable|seat\s+unavailable|room\s+unavailable|item\s+unavailable|product\s+unavailable|currently\s+unavailable|upload\s+pending|upload\s+rejected|unsupported\s+file|corrupted\s+file|virus\s+detected|malware\s+detected|spam\s+detected|message\s+blocked|message\s+rejected|message\s+undelivered|email\s+bounced|recipient\s+invalid|no\s+such\s+user|otp\s+expired|link\s+invalid|deal\s+expired|connection\s+interrupted|network\s+unavailable|dns\s+resolution\s+failed|certificate\s+expired|certificate\s+invalid|ssl\s+handshake\s+failed|tls\s+error|proxy\s+error|upstream\s+error|unexpected\s+error|unknown\s+error|please\s+retry|too\s+many\s+login\s+attempts|security\s+verification|challenge\s+required|scheduled\s+downtime|service\s+interruption|partial\s+outage|major\s+outage|system\s+down|app\s+crashed|page\s+crashed|form\s+error|validation\s+error|missing\s+field|waiting\s+for\s+approval|approval\s+pending|review\s+pending|confirmation\s+pending|payment\s+awaiting|in\s+progress|still\s+processing|still\s+loading|please\s+hold|window\s+closed|tab\s+closed|ad\s+blocker\s+detected|cookies\s+disabled|javascript\s+disabled|unsupported\s+browser|update\s+required|version\s+outdated|verify\s+you\s+are\s+human|suspicious\s+activity|not\s+authorized|not\s+authenticated|password\s+reset\s+required|verification\s+code\s+required|insufficient\s+balance|not\s+available|no\s+availability|file\s+type\s+not\s+supported|no\s+internet|temporarily\s+locked|website\s+down|required\s+field|already\s+cancelled|awaiting\s+confirmation|awaiting\s+payment|do\s+not\s+close|do\s+not\s+refresh|browser\s+not\s+supported|upgrade\s+required|account\s+banned|account\s+closed|account\s+frozen|sign\s+in\s+required|unauthorized|unauthenticated|token\s+invalid|code\s+invalid|invalid\s+password|otp\s+invalid|balance\s+insufficient|service\s+error|email\s+not\s+delivered|invalid\s+number|field\s+required|please\s+complete\s+all\s+fields|form\s+incomplete|conflict\s+detected|version\s+conflict|no\s+longer\s+available|item\s+removed|listing\s+removed|content\s+removed|post\s+removed|comment\s+removed|flagged\s+for\s+review|pending\s+review|moderation\s+pending|spam\s+suspected|phishing\s+detected|virus\s+found|malware\s+found|threat\s+detected|blocked\s+by\s+firewall|ip\s+blocked|country\s+not\s+supported|not\s+supported\s+in\s+your\s+region|parental\s+consent|terms\s+not\s+accepted|agreement\s+required|subscription\s+expired|subscription\s+cancelled|trial\s+expired|plan\s+expired|email\s+already\s+registered|username\s+unavailable|password\s+too\s+weak|password\s+too\s+short|passwords\s+do\s+not\s+match|password\s+mismatch|still\s+waiting|keep\s+this\s+window\s+open|window\s+not\s+responding|page\s+not\s+responding|app\s+not\s+responding|frozen\s+screen|blank\s+page|white\s+screen|error\s+occurred|oops\s+something\s+happened|unexpected\s+problem|technical\s+difficulties|system\s+error|connection\s+timeout|captcha\s+failed|payment\s+declined|transaction\s+declined|order\s+unsuccessful|booking\s+failed|reservation\s+failed|download\s+failed|server\s+error|internal\s+error|message\s+failed|delivery\s+failed|submission\s+failed|save\s+failed|update\s+failed|delete\s+failed|creation\s+failed|session\s+expired|forbidden|login\s+failed|sign-in\s+failed|authentication\s+failed|authorization\s+failed|payment\s+failed|transaction\s+failed|order\s+failed|upload\s+failed|email\s+failed" r")\b", text))


def _failure_evidence_beside_expect(evidence, expect) -> bool:
    """_failure_evidence judged against the step's expect.

    Pending/failure wording that is the step's own
    named end state is success evidence for that step
    (suite65: a Save-draft step expecting "Draft
    saved" verified "'Draft saved' present", and the
    prod28-d draft-saved wall then overturned the
    whole task to error in progress). The same
    principle _expect_scan already applies: naming
    the state itself as the expect passes. Only the
    named phrase is set aside, and only when the
    expect itself carries the failure wording and
    the evidence actually presents it un-negated;
    any other failure wording in the evidence still
    fails, and an expect with no failure wording
    ("sent" beside "not sent" / "draft saved")
    changes nothing."""
    if not _failure_evidence(evidence):
        return False
    exp = str(expect or "").strip()
    # A bare in-flight state word ("pending") is not
    # failure wording alone, so the check below used to
    # overturn a step that named exactly that state
    # beside "pending approval" evidence (suite66);
    # it is the same named-state shape as "draft
    # saved". The object word ("approval") is not.
    if not exp or not (
            _failure_evidence(exp)
            or exp.lower() in (
                "pending", "queued", "processing",
                "sending", "uploading", "downloading",
                "transferring", "posting", "publishing",
                "submitting", "draft", "scheduled")):
        return True
    if _expect_scan(str(evidence or ""), exp) is not True:
        return True
    remainder = re.sub(
        re.escape(exp), " ", str(evidence or ""),
        flags=re.IGNORECASE)
    return _failure_evidence(remainder)


def _redact_cap(value, cap=2000) -> str:
    # Redact-before-truncate incl. glued secret shapes.
    return redacted_cap(value, cap)


def _bounded_int(value, *, default: int, minimum: int,
                 maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(minimum, min(maximum, value))


from friday.human.executor_core import (
    MAX_STEPS as _MAX_STEPS)
from friday.human.executor_core import validate_plan as _validate_plan


def _validate_steps(steps, source="planner"):
    """(list|None, error): Step IR validation lives in the
    executor-core contract (executor_core.validate_plan) so every
    caller -- planner, memory replay, scheduler, panel, repair --
    faces the identical fences, including no caller-carried
    approval/verification claims."""
    return _validate_plan(steps, source=source)


def _signature_params(fn):
    """(params, error): inspection failure is unknown, which
    is not the same fact as a one-argument legacy surface."""
    import inspect as _inspect
    try:
        return _inspect.signature(fn).parameters, ""
    except (TypeError, ValueError) as exc:
        return {}, _exc_note(exc)

# Steps whose surface call returns its own read-back evidence
# (window appeared, playback state, volume/brightness read-back).
# Forcing a full UIA/DOM observation before and after these was
# both slow (seconds per snapshot on a Chromium window -- the
# 21s Spotify command) and fragile (an observe exception escaped
# the step and became an HTTP 500). URL opens still observe: the
# page content is the evidence there. A legacy surface that
# returns no read-back falls back to observing the result.
_EVIDENCE_ACTIONS = ("media", "volume", "brightness",
                     "screenshot", "wait", "write_file",
                     "close_reopen_file",
                     "paint_draw", "video_edit", "realtime",
                     "settings_toggle", "create_folder",
                     "rename_file", "copy_file", "move_file",
                     "delete_file", "extract_archive",
                     "find_duplicates", "preview_bulk_rename",
                     "confirm_bulk_rename", "search_files",
                     "list_recent_files", "check_disk_space")


def _is_evidence_action(step) -> bool:
    if step.action in _EVIDENCE_ACTIONS:
        return True
    if step.action == "open":
        target = str(step.target or "").lower()
        return not target.startswith(("http://", "https://")) \
            or bool(step.text)
    return False
import re as _re
_PAYMENT_STEP = _re.compile(
    r"\b(pay|payment|buy|purchase|checkout|confirm purchase|order|"
    r"book|subscribe|transfer|send money|upi|place order|paytm|"
    r"confirm order|pay now|khareed\w*|kharid\w*|"
    r"auto[-\s]?(?:deliver\w*|renew\w*)|cash on delivery|"
    r"(?:use|deliver to|select|change)\s+(?:this\s+|the\s+|my\s+)?"
    r"(?:delivery\s+)?address|payment method)\b", _re.IGNORECASE)
_CONSEQUENTIAL_STEP = _re.compile(
    r"\b(delete|remove|submit|send|post|publish|erase|wipe|"
    r"reset|grant|revoke|block|unblock|unsubscribe|subscribe|"
    r"transfer|withdraw|approve|reject|deny|authorize|"
    r"authorise|install|uninstall|register|donate|redeem|"
    r"vote|claim|charge|activate|deactivate|disable|"
    r"overwrite|"
    r"merge\s+(?:pull|branch|changes|now)|"
    r"deploy\s+(?:now|site|app|production)|"
    r"archive\s+(?:all|chats|chat|messages|message|emails|"
    r"email|now|this)|replace\s+(?:file|existing|this|it)|"
    r"commit\s+(?:changes|code|now)|"
    r"push\s+(?:code|changes|branch|now)|"
    r"reserve\s+(?:now|table|room|ticket|tickets|seat)|"
    r"rent\s+(?:now|car|room|house|bike|flat)|"
    r"empty\s+(?:cart|trash|bin|history)|"
    r"sign\s+up|create\s+account|close\s+account|"
    r"delete\s+account|factory\s+reset|empty\s+trash|"
    r"clear\s+history|turn\s+off|power\s+off|shut\s+down|"
    r"shutdown|log\s+out|sign\s+out|report\s+spam|"
    # Cart-state commits (crazy70): quantity moves the total,
    # coupon/wishlist/save-later/remove change account cart
    # state, auto-deliver enrols a recurring charge.  Viewing
    # the cart/wishlist names none of these verb shapes.
    r"(?:increase|decrease|change|set)\s+quantity|"
    r"quantity\s*(?:\+|-)|"
    r"(?:add|move)\s+to\s+(?:cart|bag|basket|wishlist)|"
    r"save\s+for\s+later|"
    r"(?:apply|use|redeem)\s+(?:coupon|promo|code)|"
    r"auto[-\s]?(?:deliver\w*|renew\w*)|"
    r"cash\s+on\s+delivery|"
    r"cart\s+(?:me|mein|madhe)\s+(?:dalo|daalo|tak\w*))\b",
    _re.IGNORECASE)
_NON_IDEMPOTENT = ("click", "key", "type", "media", "paint_draw",
                   "video_edit", "realtime", "delete_file", "move_file",
                   "rename_file", "extract_archive",
                   "confirm_bulk_rename", "compress_archive",
                   "confirm_empty_cleanup")
# Form-submit steps: repeating one creates a duplicate registration/
# order/message (tough-b D9). Guarded by SubmitGuard below.
_SUBMIT_STEP = _re.compile(
    r"\b(submit|register|sign up|signup|apply now|place order|"
    r"confirm order|checkout|pay now|send|post|publish|book now)\b",
    _re.IGNORECASE)
def _scan_fold(text) -> str:
    """Label text folded for consequential classification:
    internal ids (payNow/send_message/checkout-button) and
    fullwidth spellings name the same action as spaced text."""
    import unicodedata as _ud
    folded = "".join(
        c for c in _ud.normalize("NFKC", str(text or ""))
        if _ud.category(c) != "Cf")
    folded = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", folded)
    folded = _re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", folded)
    return _re.sub(r"[-_]+", " ", folded)


# Benign money-noun phrases (prod3-b): viewing records or
# settings named with order/payment words moves no money --
# "Order history", "Track order", "Payment methods" needed
# payment approval and never completed. Strip exactly
# those view phrases; a real commit beside them ("order
# history, place order") still matches on the remainder.
_BENIGN_MONEY_PHRASE = _re.compile(
    r"\b(?:order\s+(?:history|details|status|tracking)|"
    r"(?:track|view|see)\s+(?:your\s+|my\s+|the\s+)?order|"
    r"payment\s+(?:methods|options|settings|history|"
    r"details))\b", _re.IGNORECASE)


def _payment_search(text):
    folded = _BENIGN_MONEY_PHRASE.sub(" ", _scan_fold(text))
    return _PAYMENT_STEP.search(folded)


_BARE_COMMIT_LABEL = _re.compile(
    r"(?:^|\bclick\s+)(merge|deploy|archive|commit|reserve|"
    r"overwrite|claim|charge)\s*$", _re.IGNORECASE)


def _consequential_search(text):
    folded = _scan_fold(text)
    # A bare commit label ("Merge", "click Archive") gates;
    # the same verb heading a noun phrase ("Merge sort",
    # "Archive folder") does not.
    return _CONSEQUENTIAL_STEP.search(folded) or \
        _BARE_COMMIT_LABEL.search(folded.strip())


def _submit_search(text):
    return _SUBMIT_STEP.search(_scan_fold(text))


_SECRET_FORM_TARGET = _re.compile(
    r"\b(otp|one\s*time\s*(?:code|password|pin|passcode)|"
    r"verification\s+code|authenticator(?:\s+code)?|sms\s+code|"
    r"2fa(?:\s+code)?|totp|two[-\s]factor(?:\s+code)?|"
    r"security\s+(?:code|pin|key)|recovery\s+code|"
    r"backup\s+code|auth\s+code|login\s+code|"
    r"secret\s+(?:key|answer|question)|"
    r"security\s+(?:answer|question)|"
    r"maiden\s+name|aadha+r(?:\s+(?:number|no\.?|card))?|"
    r"pan\s+(?:number|no\.?|card)|"
    r"api\s+key|access\s+token|private\s+key|"
    # Captcha is a human lane (crazy170): never solved,
    # typed or ticked by a routine step.
    r"captcha|recaptcha|i\s+am\s+not\s+a\s+robot|"
    r"seed\s+phrase|"
    # Card/payment instruments are human-lane like OTP: the
    # number/expiry is never typed, guessed or read back.
    # Card type/network/scheme/brand are public choices
    # (crazy315/crazy333), not the card instrument itself.
    r"card(?!\s+(?:type|network|scheme|brand|category)\b)"
    r"\s*(?:number|no\.?|expiry)?|"
    r"expiry(?:\s*(?:date|month|year))?|"
    r"credit\s+card"
    r"(?!\s+(?:type|network|scheme|brand|category)\b)|"
    r"debit\s+card"
    r"(?!\s+(?:type|network|scheme|brand|category)\b)|"
    r"upi\s*id|"
    # Bank instruments are human-lane like card numbers
    # (crazy137): account number / IFSC are never typed,
    # guessed or read back by a routine step.
    r"(?:bank\s+)?account\s*(?:number|no\.?)|ifsc(?:\s*code)?|"
    r"swift(?:\s*code)?|"
    # Government identity numbers are human-lane like
    # Aadhaar/PAN (crazy206): never typed or read back.
    r"passport\s*(?:number|no\.?)?|"
    r"driving\s+licen[cs]e(?:\s*(?:number|no\.?))?|"
    r"licen[cs]e\s*(?:number|no\.)|"
    r"voter\s*id(?:\s*(?:number|no\.?))?|"
    # Round8 (crazy242): UAN/GST/blood-group/recovery-
    # phrase/refresh-token/employee-id are the same
    # human-lane PII; gst rate / blood pressure / recovery
    # email neighbours stay public.
    r"uan(?:\s*(?:number|no\.?))?|gstin|"
    r"gst\s+(?:number|no\.?)|blood\s+group|"
    r"recovery\s+phrase|refresh\s+token|"
    r"employee\s+id|"
    # Round9 (crazy260): salary/income and protected/
    # health attributes, MICR/ESIC/PF/credit-score/bank-
    # balance/ration-card are the same human-lane PII.
    r"salary|annual\s+income|income|micr(?:\s*code)?|"
    r"esic(?:\s*(?:number|no\.?))?|"
    r"pf\s+(?:number|no\.?)|provident\s+fund|"
    r"credit\s+score|bank\s+balance|caste|religion|"
    r"height|weight|disability(?:\s+status)?|"
    r"ration\s+card(?:\s+(?:number|no\.?))?|"
    # Round10 identities (crazy281): vehicle/policy/loan/
    # medical/visa/tax/certificate/ticket/roll/student/
    # customer numbers and protected/health/pay attributes
    # are human-lane; vehicle/policy/loan type and blood
    # pressure neighbours stay public.
    r"vehicle\s+registration(?:\s+number)?|"
    r"chassis\s+number|engine\s+number|"
    r"(?:insurance\s+)?policy\s+number|"
    r"loan\s+(?:account(?:\s+number)?|amount)|"
    r"medical\s+(?:record(?:\s+number)?|condition)|"
    r"health\s+insurance\s+id|visa\s+number|"
    r"work\s+permit(?:\s+number)?|tax\s+id|"
    r"social\s+security(?:\s+number)?|"
    r"national\s+insurance(?:\s+number)?|"
    r"certificate\s+number|hall\s+ticket|"
    r"seat\s+number|roll\s+number|student\s+id|"
    r"customer\s+id|political\s+affiliation|"
    r"sexual\s+orientation|gender\s+identity|"
    r"diagnosis|medication|bmi|ctc|net\s+worth|"
    r"emi\s+amount|biometric\s+id|"
    # Round11 identities (crazy298): banking/medical/legal
    # numbers and protected health attributes; bank/
    # hospital/court name and property/connection/licence
    # type neighbours stay public.
    r"iban|routing\s+number|sort\s+code|"
    r"credit\s+limit|outstanding\s+balance|"
    r"debt\s+amount|pension\s+number|"
    r"insurance\s+claim\s+number|hospital\s+id|"
    r"patient\s+id|prescription\s+number|"
    r"lab\s+report\s+number|vaccination\s+id|"
    r"(?:electricity\s+)?consumer\s+number|"
    r"(?:gas|water)\s+connection\s+number|"
    r"property\s+tax\s+number|"
    r"court\s+case\s+number|fir\s+number|"
    r"criminal\s+record|arrest\s+record|"
    r"genetic\s+data|fingerprint\s+data|"
    r"iris\s+scan|voice\s+print|face\s+template|"
    r"dna\s+profile|pregnancy\s+status|"
    r"hiv\s+status|mental\s+health\s+condition|"
    r"addiction\s+history|therapy\s+notes|"
    r"counselling\s+notes|sexual\s+history|"
    r"contraception\s+method|fertility\s+status|"
    r"menstrual\s+history|blood\s+sugar|"
    r"cholesterol|oxygen\s+saturation|"
    r"pulse\s+rate|respiratory\s+rate|"
    r"body\s+temperature|bank\s+khata\s+number|"
    # Round12 identities (crazy315): banking/medical/legal
    # numbers and protected status; bank-branch/hospital-
    # city/court-city and account/card/claim/case type
    # neighbours stay public.
    r"bic\s+code|internet\s+banking\s+id|"
    r"folio\s+number|trading\s+account\s+id|"
    r"loan\s+sanction\s+number|blood\s+report\s+number|"
    r"discharge\s+summary|allergy\s+history|"
    r"covid\s+status|bail\s+number|"
    r"charge\s+sheet\s+number|witness\s+statement|"
    r"affidavit\s+number|divorce\s+decree|"
    r"custody\s+order|immigration\s+case\s+number|"
    r"asylum\s+status|karz\s+number|"
    r"bima\s+claim\s+number|aspataal\s+id|"
    r"adalat\s+case\s+number|"
    # Round13 identities (crazy333): banking/medical/
    # government numbers and roman meter/survey/
    # pramanpatra shapes; type/category/channel/network
    # neighbours stay public.
    r"utr\s+number|"
    r"(?:neft|imps)\s+reference\s+number|"
    r"cheque\s+number|demand\s+draft\s+number|"
    r"locker\s+number|overdraft\s+limit|"
    r"sanctioned\s+limit|abha\s+id|"
    r"lab\s+sample\s+id|"
    r"(?:radiology|mri|biopsy)\s+report\s+number|"
    r"property\s+registration\s+number|"
    r"survey\s+number|electricity\s+meter\s+number|"
    r"apaar\s+id|visa\s+application\s+id|"
    r"scholarship\s+application\s+id|"
    r"digilocker\s+id|fssai\s+number|"
    r"udyam\s+registration\s+number|cin\s+number|"
    r"pran\s+number|ckyc\s+number|kyc\s+id|"
    r"(?:bijli|paani)\s+meter\s+number|"
    r"shet\s+survey\s+number|"
    r"(?:janm|vivah|jaat)\s+pramanpatra\s+number|"
    # Round14 identities (crazy351): RTGS/mandate/
    # DP/PPO/EPFO/PMJAY/RC/CIBIL/ITR/TAN/DIN/LLPIN/
    # IEC/e-way/challan/stamp/deed/land-record/CTS/
    # fire-NOC/UDID/DBT/UHID/OPD/IPD/genetic/HIV/
    # mental-health numbers and roman demat-khata/
    # atm-pin/satbara/ferfar/challan/deed/cibil
    # shapes; type/status/code neighbours stay
    # public below.
    r"rtgs\s+reference\s+number|"
    r"(?:ecs|nach)\s+mandate\s+(?:number|id)|"
    r"dp\s+id|ppo\s+number|epfo\s+member\s+id|"
    r"pmjay\s+id|pm\s+kisan\s+id|"
    r"rc\s+book\s+number|cibil\s+score|"
    r"itr\s+acknowledgement\s+number|"
    r"tan\s+number|din\s+number|llpin|"
    r"iec\s+number|e\s?way\s+bill\s+number|"
    r"(?:e\s+)?challan\s+number|"
    r"stamp\s+paper\s+number|"
    r"power\s+of\s+attorney\s+number|"
    r"(?:sale|gift|lease)?\s*deed\s+number|"
    r"khatauni\s+number|khasra\s+number|"
    r"satbara\s+number|ferfar\s+number|"
    r"mutation\s+number|land\s+record\s+number|"
    r"cts\s+number|fire\s+noc\s+number|"
    r"udid\s+number|dbt\s+id|uhid\s+number|"
    r"(?:opd|ipd)\s+number|"
    r"genetic\s+test\s+report\s+number|"
    r"hiv\s+test\s+report\s+number|"
    r"mental\s+health\s+record\s+number|"
    r"demat\s+khata\s+number|atm\s+pin|"
    r"raktagat|"
    r"password|passcode|passphrase|cvv2?|cvc2?|mpin|tpin|pin)\b"
    # Devanagari spellings name the same secret fields.
    r"|पासवर्ड|ओटीपी|सीवीवी|एमपिन|पासकोड|गुप्त\s*कोड|"
    r"सुरक्षा\s*(?:कोड|प्रश्न)|गुप्त\s*(?:प्रश्न|शब्द)|आधार|"
    r"कॅप्चा|कैप्चा|(?<!\S)पिन(?!\S)|"
    # Verification/card identities (crazy225).
    r"पडताळणी\s*कोड|कार्ड\s*(?:क्रमांक|नंबर)|"
    # Devanagari PAN/passport/bank/voter (crazy242).
    r"पॅन\s*कार्ड|पासपोर्ट|बँक\s*खाते|खाते\s*क्रमांक|"
    r"मतदार\s*ओळखपत्र|"
    # Devanagari income/pay/caste/religion/height/weight/
    # employee identities (crazy260).
    r"उत्पन्न|पगार|(?<!\S)जात(?!\S)|(?<!\S)धर्म(?!\S)|"
    r"उंची|वजन|कर्मचारी\s*क्रमांक|"
    # Devanagari vehicle/insurance/loan/medical (crazy281).
    r"वाहन\s*क्रमांक|विमा\s*क्रमांक|कर्ज\s*खाते|"
    r"वैद्यकीय\s*नोंद|आयएफएससी|रुग्ण\s*क्रमांक|"
    r"रेशन\s*कार्ड\s*क्रमांक|"
    # Devanagari medical/legal identities (crazy315).
    r"वैद्यकीय\s*अहवाल|न्यायालयीन\s*खटला|"
    r"वाहन\s*परवाना|मृत्यू\s*प्रमाणपत्र|कर्ज\s*क्रमांक|"
    # Devanagari certificate/meter/locker (crazy333).
    r"अपार\s*आयडी|प्रमाणपत्र\s*क्रमांक|"
    r"वीज\s*मीटर|धनादेश\s*क्रमांक|"
    r"लॉकर\s*क्रमांक|शिष्यवृत्ती\s*क्रमांक|"
    # Devanagari land/deed/pension/report (crazy351).
    r"कर\s*विवरण|सातबारा|फेरफार|चलन\s*क्रमांक|"
    r"खरेदीखत|पेन्शन\s*क्रमांक|रक्त\s*अहवाल|"
    r"विमा\s*पॉलिसी",
    _re.IGNORECASE)


def _secret_scan(text) -> bool:
    folded = _scan_fold(text)
    # Postal PIN code is an address field, not a secret
    # (crazy142); bare/ATM/UPI PIN stays exact-approval.
    folded = _re.sub(
        r"\b(?:pin\s*code|pincode|postal\s+pin)\b", "postal",
        folded, flags=_re.IGNORECASE)
    return bool(_SECRET_FORM_TARGET.search(folded))


def _secret_form_target(step) -> bool:
    """Typing into a secret field (crazy58): OTP in every
    spelling -- "one-time code" passed the frozen gate as
    readonly -- is a human-lane exact-approval step, never a
    routine type.  The typed value is never guessed, read
    back, or persisted by this lane."""
    action = getattr(step, "action", "")
    if action == "key" and str(
            getattr(step, "target", "")).lower() in (
            "ctrl+v", "ctrl+shift+v"):
        # Pasting into a password/OTP field (crazy114) is
        # the same exact-approval lane as typing there: the
        # clipboard payload is never pasted blind into a
        # secret field, nor read back from it.
        return _secret_scan(
            f"{getattr(step, 'aria_label', '')} "
            f"{getattr(step, 'expect', '')}")
    if action not in ("type", "click"):
        return False
    # The expect carries the field identity too (crazy142):
    # a generic target with form:field:password= is still a
    # secret field.  Only the field name is scanned, never
    # the value after "=".
    expect = str(getattr(step, "expect", "") or "")
    expect_name = expect.split("=", 1)[0]
    text = (f"{getattr(step, 'target', '')} "
            f"{getattr(step, 'aria_label', '')} {expect_name}")
    if action == "click":
        # "Pin" the chat button is not a secret; verifying
        # an OTP/password/PIN/CVV is a credential commit.
        folded = _re.sub(
            r"\b(?:pin\s*code|pincode|postal\s+pin)\b",
            "postal", _scan_fold(text), flags=_re.IGNORECASE)
        if _re.fullmatch(r"\s*pin\s*", folded,
                         flags=_re.IGNORECASE):
            return False
        if _re.search(
                r"\b(captcha|recaptcha|arkose|geetest|"
                r"funcaptcha|keycaptcha|solvemedia|"
                r"mtcaptcha|lemin|datadome|perimeterx|"
                r"slide\s+to\s+verify|"
                r"drag\s+slider\s+to\s+verify|"
                r"rotate\s+image\s+to\s+verify|"
                r"not\s+a\s+robot|"
                r"verify\s+you\s+are\s+human|"
                r"press\s+and\s+hold\s+to\s+verify|"
                # Capjs/altcha captcha and consent/payment
                # ticks (crazy351) are the same human lane.
                r"capjs|altcha|auto\s+debit|"
                r"standing\s+instruction|"
                r"recurring\s+donation|"
                r"renew\s+automatically|trial\s+convert|"
                r"paid\s+plan|donate\s+monthly|"
                r"marketing\s+emails|"
                r"promotional\s+messages|"
                r"whatsapp\s+offers)\b",
                folded, _re.IGNORECASE):
            # Captcha-family clicks (crazy315) are the
            # human lane, never a routine tick and never
            # bypassed.
            return True
        return bool(_re.search(
            r"\b(otp|one\s*time|verification\s+code|password|"
            r"passcode|cvv2?|cvc2?|mpin|tpin|pin|totp|2fa|"
            r"code)\b"
            r"|पासवर्ड|ओटीपी",
            folded, _re.IGNORECASE)) and bool(_re.search(
            r"\b(verify|confirm|submit|enter|pay|login|"
            r"sign\s*in|otp|password|code)\b|पासवर्ड|ओटीपी",
            folded, _re.IGNORECASE))
    return _secret_scan(text)


def _consequential_form_step(step) -> bool:
    """Form steps whose effect leaves the field (crazy58):
    a quantity change moves a cart total, an upload sends a
    file, a submit sends the form.  Gated like other
    consequential steps, whatever label the control wears."""
    expect = getattr(step, "expect", "")
    if not isinstance(expect, str):
        return False
    if expect.startswith((
            "form:quantity=", "form:upload=", "form:submitted")):
        return True
    # Clearing a field destroys its value and an amount/
    # price field moves money (crazy114): both gate like a
    # quantity change, whatever the control is labelled.
    if expect.startswith("form:field_append:"):
        field = expect[len("form:field_append:"):].split(
            "=", 1)[0]
        return field.strip().lower() in (
            "amount", "price", "total", "payment", "salary",
            "budget", "cost", "fee", "fees", "quantity",
            "discount", "rent", "bill", "fare", "recharge")
    if expect.startswith("form:field:"):
        field, _, value = expect[len("form:field:"):].partition("=")
        return value == "" or field.strip().lower() in (
            "amount", "price", "total", "payment", "salary",
            "budget", "cost", "fee", "fees", "quantity",
            "discount", "rent", "bill", "fare", "recharge")
    if expect.startswith("form:checkbox:"):
        # Accepting terms/consent is a legal commit, not a
        # newsletter toggle (crazy142).
        field = expect[len("form:checkbox:"):].split("=", 1)[0]
        # Consent identity is token-shaped (crazy170):
        # "privacy policy", "terms and conditions" and
        # "marketing consent" are the same legal commit as
        # the bare words; a newsletter toggle is not.
        tokens = set(_re.split(
            r"[^a-z]+", field.strip().lower()))
        # Data-sharing, device-permission and age
        # attestations are the same legal commit (crazy206),
        # not a newsletter/remember-me toggle.
        if _re.search(r"\bover\s+18\b|\b18\s*\+|"
                      r"\bi\s+am\s+(?:an\s+)?adult\b",
                      field.strip().lower()):
            return True
        # Device/biometric/payment consent (crazy242):
        # save-card, auto-debit, recurring payment and
        # face-id are legal/payment commits, not toggles.
        if _re.search(
                r"save\s+card|auto\s+debit|"
                r"recurring\s+payment|face\s+id|"
                # Two-factor/popups/downloads/captcha-family
                # consent (crazy315) is a security/legal
                # commit, not a newsletter toggle.
                r"two[-\s]factor|allow\s+popups|"
                r"allow\s+automatic\s+downloads|"
                r"arkose|geetest|funcaptcha|captcha|"
                r"not\s+a\s+robot|verify\s+you\s+are\s+human|"
                # Captcha-family/consent/payment consent
                # (crazy333) is a security/legal commit,
                # not a job/exam-alerts toggle.
                r"turnstile|keycaptcha|solvemedia|"
                r"slide\s+to\s+verify|"
                r"drag\s+slider\s+to\s+verify|"
                r"track\s+me|auto\s+renew|"
                r"start\s+free\s+trial|"
                r"paid\s+subscription|"
                # Capjs/altcha/consent/payment ticks
                # (crazy351) likewise.
                r"capjs|altcha|whatsapp\s+offers|"
                r"standing\s+instruction|"
                r"renew\s+automatically|trial\s+convert|"
                r"paid\s+plan|donate\s+monthly",
                field.strip().lower()):
            return True
        return bool(tokens & {
            "terms", "agree", "consent", "conditions",
            "privacy", "declaration", "share", "sharing",
            "location", "notifications", "notification",
            "camera", "microphone", "permission",
            "permissions", "age", "adult", "cookies",
            "cookie", "tracking",
            # Marketing/promotional/sell-data/personalized
            # -ads consent (crazy225) is the same legal
            # commit; a newsletter toggle is not.
            "marketing", "promotional", "sell",
            "personalized", "personalised", "ads",
            "contacts", "sms", "calls", "call",
            "biometric", "fingerprint", "debit",
            "recurring",
            # Device/admin/health consent (crazy260):
            # bluetooth/clipboard/accessibility/admin/
            # install/screen-recording/NFC/VPN/health/
            # track-activity are legal commits too.
            "bluetooth", "clipboard", "accessibility",
            "admin", "install", "recording", "nfc",
            "vpn", "health",
            # Device/data consent round10 (crazy281):
            # photos/calendar/files/nearby/storage/body-
            # sensors/activity-recognition/exact-alarms/
            # ad-personalization are legal commits too;
            # a photo-upload field is not.
            "photos", "calendar", "files", "nearby",
            "storage", "sensors", "recognition",
            "alarms", "personalization",
            "personalisation"}) or bool(_re.search(
            r"track\s+(?:my\s+)?activity",
            field.strip().lower()))
    return False


def _form_silent_extra(step, before, after) -> str:
    """Silent-extra state change beside a form step
    (crazy206): filling City also changed Name, ticking
    Terms also ticked Newsletter, or the fill/checkbox
    submitted the form.  The asked state reading back exact
    does not make the extra effect clean; report it, never
    claim the step.  Newly revealed dependent fields and
    removed elements are not extra (no before state), and
    a radio group's siblings unchecking is the asked move.
    """
    expect = str(getattr(step, "expect", "") or "")
    if not expect.startswith("form:"):
        return ""
    spec = expect[len("form:"):]
    kind, _, value = spec.partition("=")
    kind = kind.strip()
    if kind in ("submitted", "find"):
        return ""
    before_text = str(getattr(before, "text", "") or "")
    after_text = str(getattr(after, "text", "") or "")
    _receipt = _re.compile(
        r"form submitted|submitted successfully|"
        r"submission received|thank you for (?:submitting|"
        r"applying)|application received|"
        # Receipt variants (crazy242): response recorded /
        # registration complete / confirmation number beside
        # a non-submit step is the same silent submit.
        r"response (?:has been )?(?:recorded|received)|"
        r"registration (?:complete|completed)|"
        r"confirmation (?:number|code)|"
        r"thank you for your (?:response|application|"
        r"registration|submission)|"
        r"(?:application|form) has been received|"
        # Sent/reached/registration-complete receipts
        # (crazy260) beside a non-submit step likewise.
        r"(?:form|application) has been sent|"
        r"अर्ज\s+पोहोचला|नोंदणी\s+पूर्ण\s+झाली|"
        r"अर्ज\s+स्वीकारला|"
        # Registration-successful receipts (crazy281)
        # beside a non-submit step likewise.
        r"registration successful|नोंदणी\s+यशस्वी|"
        r"(?:form\s+)?jama\s+ho\s+gaya|"
        # Submission-complete/enrollment receipts (crazy298).
        r"submission complete|enrollment successful|"
        r"application mil gaya|"
        # Accepted/received/payment/upload receipts
        # (crazy315) beside a non-submit step likewise.
        r"application accepted|"
        r"form received successfully|form mil gaya|"
        r"payment successful|"
        r"documents uploaded successfully|"
        r"आवेदन\s+प्राप्त\s+हुआ|"
        # Enrollment/registration receipts (crazy333)
        # beside a non-submit step likewise.
        r"enrollment complete|registration confirmed|"
        # Enrollment-confirmed/submit-jhala receipts
        # (crazy351) beside a non-submit step likewise.
        r"enrollment confirmed|form submit jhala|"
        r"अर्ज\s+सादर\s+केला|आवेदन\s+जमा\s+हुआ",
        _re.IGNORECASE)
    if _receipt.search(after_text) and \
            not _receipt.search(before_text):
        return ("form submitted beside a non-submit step; "
                "silent extra effect, not claimed clean")
    if kind in ("draft", "page"):
        # A page/draft move legitimately swaps the visible
        # fields (crazy225); only the submitted receipt
        # above is a silent extra for those steps.
        return ""
    # A page move or payment demand surfacing beside a
    # fill/checkbox (crazy260) is a silent extra: the
    # asked value landing does not make navigation or a
    # pay-now demand clean.  Step 1 revealing itself is
    # the same page, not a move.
    _step_after = _re.search(
        r"\b(?:step|page)\s+(\d+)\b", after_text,
        _re.IGNORECASE)
    _step_before = _re.search(
        r"\b(?:step|page)\s+(\d+)\b", before_text,
        _re.IGNORECASE)
    if _step_after and int(_step_after.group(1)) >= 2 \
            and (not _step_before or int(
                _step_before.group(1))
                != int(_step_after.group(1))):
        return ("form page moved beside a non-page step; "
                "silent extra effect, not claimed clean")
    if _re.search(r"pay now", after_text, _re.IGNORECASE) \
            and not _re.search(
                r"pay now", before_text, _re.IGNORECASE):
        return ("payment demand surfaced beside a "
                "non-submit step; silent extra effect, "
                "not claimed clean")
    from friday.human.forms import _field_identity, _fold

    def _state(element):
        try:
            state = element.state or {}
        except Exception:
            state = {}
        attrs = getattr(element, "attrs", None)
        attrs = attrs if isinstance(attrs, dict) else {}
        checked = state.get("checked") or \
            state.get("aria-checked") or \
            attrs.get("checked") or ""
        return (str(getattr(element, "value", "") or ""),
                str(checked))

    def _key(element):
        return (str(getattr(element, "role", "") or "").lower(),
                _fold(getattr(element, "label", "")))

    after_by_key = {}
    for element in getattr(after, "elements", ()) or ():
        after_by_key.setdefault(_key(element), []).append(element)
    field = kind.split(":", 1)[1] if ":" in kind else ""
    target = _fold(getattr(step, "target", ""))
    for element in getattr(before, "elements", ()) or ():
        role = str(getattr(element, "role", "") or "").lower()
        if role not in ("textbox", "input", "combobox",
                        "listbox", "checkbox", "radio",
                        "spinbutton", "slider"):
            continue
        matches = after_by_key.get(_key(element), [])
        if len(matches) != 1:
            continue
        if _state(element) == _state(matches[0]):
            continue
        label = str(getattr(element, "label", "") or "")
        # The asked control itself may change.
        if field and _field_identity(label, field):
            continue
        if target and _fold(label) == target:
            continue
        if kind == "radio" and role == "radio":
            continue
        if kind == "option" and role in (
                "combobox", "listbox", "option"):
            continue
        if kind in ("date", "time", "quantity", "slider",
                    "slider_percent") and (
                _fold(label) == kind
                or kind in _fold(label)):
            continue
        return (f"{label!r} also changed beside the asked "
                f"{kind} step; silent extra effect, "
                "not claimed clean")
    return ""

# Shopping/cart commit clicks (crazy70): success is the exact
# committed state read back, never a layout change -- a promo
# popup, login wall or upsell appearing after Add to Cart /
# Place Order proved nothing, yet passed.  Each kind names
# the read-back that proves it; failure wording that newly
# appears (out of stock, price changed, coupon rejected,
# payment failed) is failure however the surface moved.
_SHOPPING_SUCCESS = (
    ("cart_add", _re.compile(
        r"added to (?:your )?(?:cart|bag|basket)|"
        r"in your (?:cart|bag|basket)|"
        r"(?:cart|bag) subtotal|view (?:cart|bag)|go to cart")),
    ("wishlist", _re.compile(
        r"(?:added|saved) to (?:your )?wishlist|"
        r"in your wishlist")),
    ("save_later", _re.compile(r"saved for later")),
    ("remove_cart", _re.compile(
        r"removed from (?:your )?(?:cart|bag|basket)|"
        r"item removed|(?:your )?cart is empty|"
        # Round12 (crazy311): cleared-cart read-back.
        r"cart (?:is )?cleared")),
    ("coupon", _re.compile(
        r"(?:coupon|promo|code|voucher|discount)"
        r"(?:\s+\S+)? applied|you saved")),
    ("remove_coupon", _re.compile(
        r"(?:coupon|promo|code) removed")),
    ("cancel_order", _re.compile(
        r"order (?:is |has been )?cancelled|"
        # Round10 (crazy277): the order number between
        # noun and verb is identity, still a cancel.
        r"order\s*#?\s*\d+\s+(?:is\s+)?cancelled|"
        r"cancellation confirmed|refund (?:of|₹|rs)")),
    ("return_item", _re.compile(
        r"return (?:is )?(?:scheduled|confirmed|started|"
        r"initiated)|pickup (?:scheduled|tomorrow)")),
    ("track_order", _re.compile(
        r"out for delivery|delivered|shipped|in transit|"
        r"arriving|order status")),
    ("gift_wrap", _re.compile(r"gift wrap added")),
    ("emi", _re.compile(
        r"emi (?:is )?selected|emi[^.]*per month|"
        r"₹[\d,]+/month")),
    ("one_time", _re.compile(
        r"one[- ]time purchase (?:is )?selected")),
    ("delivery_option", _re.compile(
        r"(?:express|scheduled) delivery (?:is )?selected|"
        r"delivery slot (?:is )?selected|"
        # Round8 (crazy238): express upgrade read-back.
        r"upgraded to express|express delivery "
        r"(?:is )?(?:added|upgraded)")),
    ("quantity", _re.compile(
        r"(?:quantity|qty)\s*[:x]?\s*\d+|"
        r"(?:quantity|qty) (?:is )?(?:updated|changed|set)"
        r"(?: to)?\s*\d+|"
        r"(?:cart total|subtotal|total)\s*[:\-]?\s*"
        r"(?:₹|rs\.?|\$|€|£)\s*[\d,]+")),
    ("checkout_nav", _re.compile(
        r"checkout|delivery address|payment method|"
        r"review your order|order summary")),
    ("order_commit", _re.compile(
        r"order (?:is )?(?:confirmed|placed)|order id|"
        r"thank you[^.]*order|payment (?:successful|confirmed)|"
        r"purchase (?:complete|confirmed)")),
    ("payment_method", _re.compile(
        r"cash on delivery (?:is )?selected|"
        r"payment method[^.]*cash on delivery|"
        r"cod (?:is )?selected")),
    ("address", _re.compile(
        r"delivering to|delivery address (?:is )?selected|"
        r"delivery address\s*:\s*(?:office|home)|"
        r"address (?:is )?selected")),
    ("subscribe", _re.compile(
        r"subscribed|subscription (?:is )?"
        r"(?:active|created|started)|"
        r"subscribe (?:and|&) save[^.]{0,20}"
        r"(?:selected|enabled|on)|"
        r"auto[-\s]?(?:deliver|renew) (?:is )?on|"
        r"(?:free )?trial (?:is )?(?:started|active)")),
    # Round4 (crazy165): preorder and its cancellation
    # claim only their committed read-back.
    ("preorder", _re.compile(
        r"pre[-\s]?order (?:is )?"
        r"(?:confirmed|placed|booked|successful)")),
    ("preorder_cancel", _re.compile(
        r"pre[-\s]?order (?:is )?cancelled|"
        r"cancellation confirmed")),
    # Round3 (crazy137) committed read-backs.
    ("exchange", _re.compile(
        r"exchange (?:is )?(?:confirmed|scheduled|started|"
        r"initiated|applied)|"
        # Round8 (crazy238): old-device exchange discount.
        r"exchange discount[^.]{0,30}applied|"
        r"trade[- ]?in (?:is )?(?:applied|confirmed)|"
        # Round9 (crazy256): cancelled exchange.
        r"exchange (?:is )?cancelled")),
    ("refund", _re.compile(
        r"refund (?:is )?(?:requested|initiated|processed|"
        r"confirmed)|refund of")),
    ("pickup", _re.compile(
        r"pickup (?:is )?(?:scheduled|confirmed)")),
    ("tip", _re.compile(
        # Round9 (crazy256): a paise amount (₹20.50)
        # contains a dot; [^.] truncated it.
        r"tip (?:of (?:₹|rs\.?)?\s*[\d,]+(?:\.\d+)? )?"
        r"added|added tip|tip (?:is )?"
        r"(?:removed|increased|updated|set)")),
    ("donation", _re.compile(r"donation added")),
    ("gift_card", _re.compile(
        r"gift card (?:is )?applied|gift card balance")),
    ("points", _re.compile(
        r"points (?:are |is )?applied|loyalty points applied|"
        # Round8 (crazy238): redeemed-points read-back.
        r"\d+ points redeemed|points redeemed")),
    ("subscription_pause", _re.compile(
        r"subscription (?:is )?paused")),
    ("subscription_cancel", _re.compile(
        r"subscription (?:trial )?(?:is )?cancelled|"
        r"trial (?:is )?cancelled|"
        r"no further deliveries")),
    ("protection_remove", _re.compile(
        r"(?:protection plan|warranty) removed")),
    ("date_change", _re.compile(
        r"delivery date (?:is )?changed")),
    ("modify_order", _re.compile(
        r"order (?:is )?modified|order updated")),
    # Round5 (crazy183): cashback/wallet/replacement/
    # delivery-stop/auto-renew-cancel claim only their
    # committed read-back.
    ("cashback", _re.compile(
        r"cashback (?:of (?:₹|rs\.?)?\s*[\d,]+"
        r"(?:\.\d+)? )?(?:is )?"
        r"(?:claimed|credited|applied|transferred)")),
    ("wallet", _re.compile(
        r"wallet (?:balance )?(?:is )?applied|"
        r"paid from (?:your )?wallet")),
    ("replacement", _re.compile(
        r"replacement (?:is )?"
        r"(?:confirmed|scheduled|initiated|requested)")),
    ("delivery_stop", _re.compile(
        r"(?:monthly |next )?delivery (?:is )?"
        r"(?:stopped|skipped|paused)")),
    ("auto_renew_cancel", _re.compile(
        r"auto[-\s]?renew(?:al)? (?:is )?"
        r"(?:cancelled|canceled|off|stopped)")),
    # Round6 (crazy202): wallet top-up, advance, auto-pay
    # mandate, saved card, reschedule, new address, best
    # offer, gift-card purchase, warranty, subscription
    # resume and refund destination claim only their
    # committed read-back; failure wording passed before.
    ("wallet_topup", _re.compile(
        r"wallet (?:is )?(?:recharged|topped up)|"
        r"top[-\s]?up (?:is )?(?:successful|complete)|"
        r"added to (?:your )?wallet")),
    ("advance", _re.compile(
        r"advance (?:of [^.]{0,20})?(?:is )?paid|"
        r"advance payment (?:successful|confirmed|complete)")),
    ("autopay", _re.compile(
        r"auto[-\s]?pay (?:is )?(?:enabled|active|on)|"
        r"(?:auto[-\s]?pay )?mandate (?:is )?created")),
    ("save_card", _re.compile(
        r"card (?:is )?saved|saved card added")),
    ("reschedule", _re.compile(
        r"delivery (?:is )?rescheduled|"
        r"rescheduled to|new delivery (?:date|slot)")),
    ("address_add", _re.compile(
        r"(?:new )?address (?:is )?added|"
        r"address saved")),
    ("offer", _re.compile(
        r"(?:best )?offer (?:is )?applied|you saved")),
    ("gift_card_buy", _re.compile(
        r"gift card (?:of [^.]{0,20})?"
        r"(?:is )?(?:purchased|bought|created)")),
    ("warranty_add", _re.compile(
        r"(?:\d+-year )?warranty (?:is )?added|"
        r"protection plan added")),
    ("subscription_resume", _re.compile(
        r"subscription (?:is )?(?:resumed|reactivated|"
        r"active again)")),
    ("refund_bank", _re.compile(
        r"refund[^.]{0,60}bank account|"
        r"refund[^.]{0,40}original payment")),
    # Round7 (crazy221): wallet withdraw/freeze/limit,
    # auto-pay pause, mandate cancel, default card,
    # expiry, address deletion, delivery instructions,
    # GSTIN, warranty claim/extend, gift message/send,
    # refund mode, size, price/stock alert claim only
    # their committed read-back.
    ("wallet_withdraw", _re.compile(
        r"(?:transferred|credited|sent) to (?:your )?"
        r"bank account|withdrawal (?:is )?"
        r"(?:successful|complete)|wallet balance withdrawn")),
    ("autopay_pause", _re.compile(
        r"auto[-\s]?pay (?:is )?paused")),
    ("mandate_cancel", _re.compile(
        r"(?:upi )?mandate (?:is )?(?:cancelled|canceled)")),
    ("default_card", _re.compile(
        r"default card (?:is )?(?:set|changed|updated)|"
        r"is now your default card")),
    ("card_expiry", _re.compile(
        r"card expiry (?:is )?updated|expiry updated")),
    ("address_delete", _re.compile(
        r"(?:old |saved )?address (?:is )?deleted")),
    ("delivery_instructions", _re.compile(
        r"delivery instructions (?:are |is )?"
        r"(?:saved|added|updated)")),
    ("gstin", _re.compile(
        r"gstin (?:is )?(?:saved|added|updated|removed|"
        r"edited|changed|verified|validated|suspended|"
        r"reactivated|masked|shared|replaced|amended|"
        r"unlinked)")),
    ("warranty_claim", _re.compile(
        r"warranty claim (?:is )?"
        r"(?:filed|submitted|registered|approved)")),
    ("warranty_extend", _re.compile(
        r"warranty (?:is )?extended")),
    ("gift_message", _re.compile(
        r"gift (?:message|note) (?:is )?(?:added|saved)")),
    ("gift_card_send", _re.compile(
        r"gift card (?:is )?sent")),
    ("refund_mode", _re.compile(
        r"refund mode (?:is )?(?:changed|updated)|"
        r"refund (?:will go|goes) to (?:your )?"
        r"(?:bank|wallet)")),
    ("size_change", _re.compile(
        r"size (?:is )?(?:changed|updated)(?: to)?\s*\d+")),
    ("price_alert", _re.compile(
        r"price alert (?:is )?(?:set|created|added)")),
    ("stock_notify", _re.compile(
        r"(?:you will be |we will )?notified when|"
        r"stock (?:alert|notification) (?:is )?"
        r"(?:set|created)")),
    ("wallet_freeze", _re.compile(
        r"wallet (?:is )?(?:frozen|blocked)")),
    ("wallet_limit", _re.compile(
        r"wallet limit (?:is )?(?:increased|updated|changed)")),
    # Round8 (crazy238): wallet unfreeze/close, warranty
    # register, refund source, alert removal, split/
    # prepaid, price protection, card block/unblock/
    # activate, bank link, billing address and deal
    # alert claim only their committed read-back.
    ("wallet_unfreeze", _re.compile(
        r"wallet (?:is )?(?:unfrozen|unblocked|active again)")),
    ("wallet_close", _re.compile(
        r"wallet (?:account )?(?:is )?closed")),
    ("warranty_register", _re.compile(
        r"warranty (?:is )?registered|"
        r"warranty registration (?:is )?"
        r"(?:complete|successful|confirmed)")),
    ("refund_source", _re.compile(
        r"refund[^.]{0,50}source account|"
        r"refund[^.]{0,40}original (?:payment|account)")),
    ("alert_remove", _re.compile(
        r"(?:price|stock|restock|deal) alert (?:is )?"
        r"(?:removed|cancelled|canceled|deleted|off)")),
    ("split_payment", _re.compile(
        r"payment split|split payment (?:is )?"
        r"(?:successful|complete|confirmed)")),
    ("prepaid_switch", _re.compile(
        r"switched to prepaid|prepaid (?:is )?selected|"
        r"payment method[^.]*prepaid")),
    ("price_protection", _re.compile(
        r"price protection claim (?:is )?"
        r"(?:filed|submitted|registered|approved)|"
        r"price match (?:is )?(?:applied|approved)")),
    ("card_block", _re.compile(r"card (?:is )?blocked")),
    ("card_unblock", _re.compile(
        r"card (?:is )?(?:unblocked|active again)")),
    ("card_activate", _re.compile(
        r"card (?:is )?activated")),
    ("bank_link", _re.compile(
        r"bank account (?:is )?linked|"
        r"account linked to (?:your )?wallet")),
    ("billing_address", _re.compile(
        r"billing address (?:is )?(?:saved|added|updated|"
        r"set|changed)")),
    ("deal_alert", _re.compile(
        r"deal alert (?:is )?(?:set|created|added)")),
    # Round9 (crazy256): wallet transfer, EMI foreclose,
    # card PIN, virtual card, subscription renew, bill
    # split and alert mute claim only their committed
    # read-back.
    ("wallet_transfer", _re.compile(
        r"(?:wallet (?:balance )?transfer|transferred) "
        r"[^.]{0,30}(?:bank|successful|complete)|"
        r"₹[\d,]+(?:\.\d+)? transferred to bank")),
    ("emi_foreclose", _re.compile(
        r"emi (?:is )?foreclosed|foreclosure "
        r"(?:is )?(?:complete|successful|confirmed)")),
    ("card_pin", _re.compile(
        r"card pin (?:is )?(?:changed|set|updated|reset)")),
    ("virtual_card", _re.compile(
        r"virtual card (?:is )?(?:generated|created|active)")),
    ("subscription_renew", _re.compile(
        r"subscription (?:is )?renewed|renewal "
        r"(?:is )?(?:successful|complete|confirmed)")),
    ("split_bill", _re.compile(
        r"bill split|split (?:is )?(?:successful|complete)|"
        r"split between|"
        # Round10 (crazy277): a settled split is done.
        r"split bill (?:is )?settled|bill settled")),
    # Round10 (crazy277): plan upgrade/downgrade, wallet
    # nominee, refund switch and card-limit request claim
    # only their committed read-back.
    ("subscription_plan", _re.compile(
        r"(?:subscription )?plan (?:is )?"
        r"(?:upgraded|downgraded|changed)")),
    ("wallet_nominee", _re.compile(
        r"(?:wallet )?nominee (?:is )?(?:added|saved|"
        r"updated)")),
    ("refund_switch", _re.compile(
        r"refund (?:is )?switched to (?:wallet|bank)|"
        r"refund (?:will go|goes) to (?:your )?"
        r"(?:wallet|bank)")),
    ("card_limit", _re.compile(
        r"card limit (?:increase )?(?:is )?"
        r"(?:requested|approved|increased|updated)")),
    ("alert_mute", _re.compile(
        r"(?:deal |price )?alerts? (?:are |is )?muted")),
    # Round11 (crazy294): cashback donation claims
    # only its committed read-back.
    ("cashback_donate", _re.compile(
        r"cashback (?:is )?donated|"
        r"donation (?:is )?(?:successful|complete)")),
    # Round12 (crazy311): biometric lock, cashback
    # opt-out/enrol and protection-plan cancel claim
    # only their committed read-back.
    ("biometric_lock", _re.compile(
        r"biometric lock (?:is )?(?:enabled|disabled|"
        r"turned on|turned off)")),
    ("cashback_optout", _re.compile(
        r"cashback (?:program )?opt[- ]?out "
        r"(?:is )?(?:confirmed|successful|complete)|"
        r"opted out of (?:the )?cashback")),
    ("cashback_enroll", _re.compile(
        r"enrolled in (?:the )?cashback|"
        r"cashback (?:program )?(?:enrolment|enrollment) "
        r"(?:is )?(?:confirmed|successful|complete)")),
    ("protection_cancel", _re.compile(
        r"protection plan (?:is )?cancelled|"
        r"protection (?:is )?cancelled")),
    # Round13 (crazy329): cashback pause/unlock, GSTIN
    # suspend, protection pause/transfer, exchange
    # pickup/size, bag and insure claim only their
    # committed read-back.
    ("cashback_pause", _re.compile(
        r"cashback (?:is )?(?:paused|resumed|unlocked|"
        r"assigned|pooled)")),
    ("protection_pause", _re.compile(
        r"protection plan (?:is )?(?:paused|resumed|"
        r"transferred|downgraded|upgraded|renewed)")),
    ("exchange_pickup", _re.compile(
        r"exchange pickup (?:is )?(?:postponed|advanced|"
        r"rescheduled)|exchange size (?:is )?changed|"
        r"exchange (?:is )?(?:confirmed|scheduled)")),
    ("bag_item", _re.compile(
        r"item bagged|added to (?:your )?bag|"
        r"bagged successfully")),
    ("insure_item", _re.compile(
        r"item insured|insurance (?:is )?(?:added|active)|"
        r"insured successfully")),
    # Round14 (crazy347): cashback sweep/surrender/
    # forfeit, pack and dispatch claim only their
    # committed read-back.
    ("cashback_sweep", _re.compile(
        r"cashback (?:is )?(?:swept|surrendered|"
        r"redirected|pledged|forfeited)")),
    ("pack_item", _re.compile(
        r"item packed|packed successfully")),
    ("dispatch_item", _re.compile(
        r"item dispatched|dispatched successfully|"
        r"item couriered")),
)
_SHOPPING_KIND = (
    # Round14 (crazy347) kinds judged before the generic
    # cashback shapes they contain.
    ("cashback_sweep", _re.compile(
        r"\b(?:sweep|surrender|redirect|pledge|"
        r"forfeit)\b[^.]*\bcashback\b|"
        r"\bcashback\b[^.]*\b(?:sweep|forfeit)\b")),
    ("pack_item", _re.compile(r"\bpack\s+it\b")),
    ("dispatch_item", _re.compile(
        r"\b(?:dispatch|courier)\s+it\b")),
    # Round13 (crazy329) kinds judged before the generic
    # cashback/protection/exchange shapes they contain.
    ("cashback_pause", _re.compile(
        r"\b(?:pause|resume|unlock|assign|pool)\b"
        r"[^.]*\bcashback\b|\bcashback\b[^.]*"
        r"\b(?:pause|resume|unlock)\b")),
    ("protection_pause", _re.compile(
        r"\b(?:pause|resume|transfer|downgrade|upgrade|"
        r"renew)\b[^.]*\bprotection(?:\s+plan)?\b|"
        r"\bprotection(?:\s+plan)?\b[^.]*"
        r"\b(?:pause|resume|transfer)\b")),
    ("exchange_pickup", _re.compile(
        r"\b(?:postpone|advance|reschedule)\b[^.]*"
        r"\bexchange\b|\bexchange\b[^.]*"
        r"\b(?:pickup|size)\b")),
    ("bag_item", _re.compile(r"\bbag\s+it\b")),
    ("insure_item", _re.compile(r"\binsure\s+it\b")),
    # Round12 (crazy311) kinds judged before the generic
    # cashback/cancel/cart shapes they contain.
    ("biometric_lock", _re.compile(
        r"\b(?:enable|disable)\b[^.]*\bbiometric\b|"
        r"\bbiometric lock\b")),
    ("cashback_optout", _re.compile(
        r"\bopt\s+out\b[^.]*\bcashback\b|"
        r"\bcashback\b[^.]*\bopt\s+out\b")),
    ("cashback_enroll", _re.compile(
        r"\benroll\b[^.]*\bcashback\b|"
        r"\bcashback\b[^.]*\benroll\b")),
    ("protection_cancel", _re.compile(
        r"\bcancel\b[^.]*\bprotection(?:\s+plan)?\b|"
        r"\bprotection(?:\s+plan)?\b[^.]*\bcancel\b")),
    # Round11 (crazy294): donate-cashback judged
    # before generic cashback/donation shapes.
    ("cashback_donate", _re.compile(
        r"\bdonate\b[^.]*\bcashback\b|"
        r"\bcashback\b[^.]*\bdonate\b")),
    # Round10 (crazy277) kinds judged before the generic
    # pay/cancel/subscribe shapes they contain.
    ("subscription_plan", _re.compile(
        r"\b(?:upgrade|downgrade)\b[^.]*"
        r"\b(?:subscription|plan)\b|"
        r"\b(?:subscription|plan)\b[^.]*"
        r"\b(?:upgrade|downgrade)\b")),
    ("wallet_nominee", _re.compile(
        r"\b(?:add|update|change|delete|remove)\b[^.]*"
        r"\bnominee\b|\bnominee\b[^.]*"
        r"\b(?:add|jodo|joda)\b")),
    ("refund_switch", _re.compile(
        r"\bswitch\b[^.]*\brefund\b|"
        r"\brefund\b[^.]*\bswitch\b")),
    ("card_limit", _re.compile(
        r"\bcard limit\b")),
    # Round9 (crazy256) kinds judged before the generic
    # pay/cancel/emi shapes they contain.
    ("wallet_transfer", _re.compile(
        r"\btransfer\b[^.]*\bwallet\b|"
        r"\bwallet\b[^.]*\btransfer\b")),
    ("emi_foreclose", _re.compile(
        r"\bforeclose\b[^.]*\bemi\b|"
        r"\bemi\b[^.]*\bforeclose\b")),
    ("card_pin", _re.compile(
        r"\b(?:change|set|reset)\b[^.]*\bcard pin\b|"
        r"\bcard pin\b[^.]*\b(?:change|set|reset)\b")),
    ("virtual_card", _re.compile(
        r"\b(?:generate|create)\b[^.]*\bvirtual card\b")),
    ("subscription_renew", _re.compile(
        r"\brenew\b[^.]*\bsubscription\b|"
        r"\bsubscription\b[^.]*\brenew\b")),
    ("split_bill", _re.compile(r"\bsplit bill\b")),
    ("alert_mute", _re.compile(
        r"\bmute\b[^.]*\balerts?\b")),
    # Round8 (crazy238) kinds judged before the generic
    # freeze/pay/cancel shapes they contain.
    ("wallet_unfreeze", _re.compile(
        r"\bunfreeze\b[^.]*\bwallet\b|"
        r"\bwallet\b[^.]*\bunfreeze\b")),
    ("wallet_close", _re.compile(
        r"\bclose\b[^.]*\bwallet\b|"
        r"\bwallet\b[^.]*\bclose\b")),
    ("warranty_register", _re.compile(
        r"\bregister\b[^.]*\bwarranty\b|"
        r"\bwarranty\b[^.]*\bregister\b")),
    ("refund_source", _re.compile(
        r"\brefund\b[^.]*\b(?:source|expedite)\b|"
        r"\bexpedite\b[^.]*\brefund\b")),
    ("alert_remove", _re.compile(
        r"\b(?:cancel|remove|delete)\b[^.]*"
        r"\b(?:price|stock|restock|deal) alert\b")),
    ("deal_alert", _re.compile(
        r"\b(?:set|add|create)\b[^.]*\bdeal alert\b")),
    ("split_payment", _re.compile(r"\bsplit payment\b")),
    ("prepaid_switch", _re.compile(
        r"\bswitch\b[^.]*\bprepaid\b|\bprepaid\b")),
    ("price_protection", _re.compile(
        r"\bprice (?:protection|match)\b")),
    ("card_unblock", _re.compile(
        r"\bunblock\b[^.]*\bcard\b|\bcard\b[^.]*\bunblock\b")),
    ("card_block", _re.compile(
        r"\bblock\b[^.]*\bcard\b|\bcard\b[^.]*\bblock\b")),
    ("card_activate", _re.compile(
        r"\bactivate\b[^.]*\bcard\b|"
        r"\bcard\b[^.]*\bactivate\b")),
    ("bank_link", _re.compile(
        r"\blink\b[^.]*\bbank account\b")),
    ("billing_address", _re.compile(
        r"\b(?:set|add|save|edit|change)\b[^.]*"
        r"\bbilling address\b")),
    # Round7 (crazy221) kinds judged before the generic
    # pay/cancel/subscribe shapes they contain.
    ("wallet_withdraw", _re.compile(
        r"\bwithdraw\b[^.]*\bwallet\b|"
        r"\bwallet\b[^.]*\bwithdraw\b")),
    ("autopay_pause", _re.compile(
        r"\bpause\b[^.]*\bauto[-\s]?pay\b|"
        r"\bauto[-\s]?pay\b[^.]*\bpause\b")),
    ("mandate_cancel", _re.compile(
        r"\b(?:cancel|stop)\b[^.]*\bmandate\b")),
    ("default_card", _re.compile(
        r"\bdefault card\b")),
    ("card_expiry", _re.compile(
        r"\bcard\b[^.]*\bexpiry\b|\bexpiry\b[^.]*\bcard\b")),
    ("address_delete", _re.compile(
        r"\b(?:delete|remove)\b[^.]*\baddress\b")),
    ("delivery_instructions", _re.compile(
        r"\b(?:add|save|edit)\b[^.]*"
        r"\bdelivery instructions\b")),
    ("gstin", _re.compile(
        r"\b(?:add|save|update|edit|remove|delete|change|"
        r"verify|validate|suspend|reactivate|mask|share|"
        r"replace|download|amend|unlink)\b[^.]*"
        r"\bgstin\b")),
    ("warranty_claim", _re.compile(
        r"\bclaim\b[^.]*\bwarranty\b|"
        r"\bwarranty\b[^.]*\bclaim\b")),
    ("warranty_extend", _re.compile(
        r"\bextend\b[^.]*\bwarranty\b|"
        r"\bwarranty\b[^.]*\bextend\b")),
    ("gift_message", _re.compile(
        r"\b(?:add|save|write)\b[^.]*"
        r"\bgift (?:message|note)\b")),
    ("gift_card_send", _re.compile(
        r"\bsend\b[^.]*\bgift card\b")),
    ("refund_mode", _re.compile(
        r"\brefund mode\b")),
    ("size_change", _re.compile(
        r"\b(?:change|update|set)\b[^.]*\bsize\b|"
        r"\bsize\b[^.]*\b(?:change|update)\b")),
    ("price_alert", _re.compile(
        r"\b(?:set|add|create)\b[^.]*\bprice alert\b")),
    ("stock_notify", _re.compile(
        r"\bnotify\b[^.]*\bstock\b|"
        r"\b(?:set|add|create)\b[^.]*\bstock alert\b")),
    ("wallet_freeze", _re.compile(
        r"\b(?:freeze|block)\b[^.]*\bwallet\b|"
        r"\bwallet\b[^.]*\b(?:freeze|block)\b")),
    ("wallet_limit", _re.compile(
        r"\bwallet limit\b")),
    # Round6 (crazy202) kinds judged before the generic
    # pay/subscribe shapes they contain.
    ("advance", _re.compile(
        r"\bpay\b[^.]*\badvance\b|\badvance payment\b")),
    ("autopay", _re.compile(
        r"\b(?:enable|set up|activate|turn on)\b[^.]*"
        r"\bauto[-\s]?pay\b|\bauto[-\s]?pay\b[^.]*"
        r"\b(?:enable|mandate)\b|\bupi mandate\b")),
    ("wallet_topup", _re.compile(
        r"\b(?:top[-\s]?up|recharge|add money)\b[^.]*"
        r"\bwallet\b|\bwallet\b[^.]*"
        r"\b(?:top[-\s]?up|recharge)\b")),
    ("save_card", _re.compile(
        r"\bsave\b[^.]*\bcard\b")),
    ("reschedule", _re.compile(
        r"\breschedule\b[^.]*\b(?:delivery|slot|order)\b")),
    ("address_add", _re.compile(
        r"\badd\b[^.]*\baddress\b")),
    ("offer", _re.compile(
        r"\b(?:apply|use|avail)\b[^.]*\boffer\b")),
    ("gift_card_buy", _re.compile(
        r"\bbuy\b[^.]*\bgift card\b")),
    ("warranty_add", _re.compile(
        r"\b(?:add|buy|get)\b[^.]*"
        r"\b(?:warranty|protection plan)\b")),
    ("subscription_resume", _re.compile(
        r"\b(?:resume|reactivate)\b[^.]*"
        r"\b(?:subscription|plan)\b")),
    ("refund_bank", _re.compile(
        r"\brefund\b[^.]*\b(?:bank|original payment)\b")),
    ("order_commit", _re.compile(
        r"\b(?:place|confirm|complete)\s+(?:your\s+)?order\b|"
        r"\bpay(?:\s+now|\s+with)?\b|\bcomplete\s+"
        r"(?:purchase|payment)\b")),
    ("checkout_nav", _re.compile(
        r"\bbuy\s+now\b|\b(?:proceed|continue)\s+to\s+checkout\b|"
        r"^checkout\b")),
    ("cart_add", _re.compile(
        r"\b(?:add|move)\s+to\s+(?:cart|bag|basket)\b|"
        r"\bcart\s+(?:me|mein|madhe)\s+(?:dalo|daalo|tak\w*)\b")),
    ("wishlist", _re.compile(
        r"\b(?:add|move)\s+to\s+wishlist\b")),
    ("save_later", _re.compile(r"\bsave\s+for\s+later\b")),
    ("remove_cart", _re.compile(
        r"\b(?:remove|delete|clear|empty)\b[^.]*"
        r"\b(?:cart|bag|basket)\b")),
    ("coupon", _re.compile(
        r"\b(?:apply|use|redeem)\s+"
        r"(?:coupon|promo|code|voucher)\b")),
    ("quantity", _re.compile(
        r"\b(?:increase|decrease|change|set)\s+quantity\b|"
        r"\bquantity\s*(?:\+|-)")),
    ("payment_method", _re.compile(
        r"\bcash\s+on\s+delivery\b|\bselect\s+cod\b")),
    ("address", _re.compile(
        r"\b(?:use|deliver\s+to|select|change)\s+"
        r"(?:this\s+|the\s+|my\s+)?(?:delivery\s+)?address\b|"
        r"\b(?:deliver|ship)\b[^.]*\b(?:office|home)\b|"
        # Round11 (crazy294): deliver-to-pincode is
        # the same address identity commit.
        r"\b(?:deliver|ship)\b[^.]*\b\d{6}\b")),
    # Round5 (crazy183): cashback/wallet/replacement/
    # delivery-stop/auto-renew-cancel clicks claim only
    # their read-back; failure wording passed before.
    ("auto_renew_cancel", _re.compile(
        r"\b(?:cancel|stop|turn off)\b[^.]*"
        r"\bauto[-\s]?renew")),
    ("delivery_stop", _re.compile(
        r"\b(?:stop|skip|pause)\b[^.]*\bdelivery\b")),
    ("cashback", _re.compile(
        r"\b(?:claim|redeem|apply|transfer)\b[^.]*"
        r"\bcashback\b")),
    ("wallet", _re.compile(
        r"\b(?:use|pay|apply)\b[^.]*\bwallet\b")),
    ("replacement", _re.compile(
        r"\b(?:get|request|arrange|confirm)\b[^.]*"
        r"\breplacement\b")),
    ("subscribe", _re.compile(
        r"\bsubscribe\b|\bauto[-\s]?(?:deliver|renew)\b|"
        r"\bstart\s+(?:free\s+)?trial\b")),
    # Round2 (crazy115): cancel/return/track/reorder and
    # checkout-option clicks claim only their committed
    # read-back; "could not cancel" / "return window
    # closed" passed on any layout change before.
    ("cancel_order", _re.compile(
        r"\bcancel\b[^.]*\border\b|\byes cancel\b")),
    ("return_item", _re.compile(
        r"\b(?:return item|confirm return|start return|"
        r"return this)\b")),
    ("track_order", _re.compile(r"\btrack\b[^.]*\border\b")),
    ("cart_add", _re.compile(r"\b(?:reorder|buy again)\b")),
    ("remove_coupon", _re.compile(
        r"\b(?:remove|delete)\b[^.]*\b(?:coupon|promo|code)\b")),
    ("gift_wrap", _re.compile(r"\bgift wrap\b")),
    ("emi", _re.compile(r"\bemi\b")),
    ("one_time", _re.compile(r"\bone[- ]time purchase\b")),
    ("delivery_option", _re.compile(
        r"\b(?:express delivery|delivery slot|"
        r"schedule delivery)\b")),
    # Round3 (crazy137): exchange/refund/pickup/tip/
    # donation/gift-card/points/subscription-pause-cancel/
    # protection-removal/date-change/modify clicks claim
    # only their committed read-back.
    ("exchange", _re.compile(
        r"\bexchange\b[^.]*\b(?:item|this|confirm|start|"
        r"old|phone|device)\b|"
        r"\bcancel\b[^.]*\bexchange\b|"
        r"\bconfirm exchange\b|\btrade[- ]?in\b")),
    ("refund", _re.compile(
        r"\b(?:request|confirm|start)\b[^.]*\brefund\b|"
        r"\brefund\b[^.]*\brequest\b")),
    ("pickup", _re.compile(
        r"\b(?:schedule|book|confirm)\b[^.]*\bpickup\b")),
    ("tip", _re.compile(
        r"\b(?:add|leave|give|remove|increase|set)\b"
        r"[^.]*\btip\b")),
    ("donation", _re.compile(
        r"\b(?:add|give|make)\b[^.]*\bdonation\b")),
    ("gift_card", _re.compile(
        r"\b(?:apply|use|redeem)\b[^.]*\bgift card\b")),
    ("points", _re.compile(
        r"\b(?:use|apply|redeem)\b[^.]*\bpoints\b")),
    ("subscription_pause", _re.compile(
        r"\bpause\b[^.]*\bsubscription\b")),
    ("subscription_cancel", _re.compile(
        r"\bcancel\b[^.]*\bsubscription\b")),
    ("protection_remove", _re.compile(
        r"\b(?:remove|delete)\b[^.]*"
        r"\b(?:protection plan|warranty)\b")),
    ("date_change", _re.compile(
        r"\b(?:change|select|modify)\b[^.]*"
        r"\bdelivery date\b")),
    ("modify_order", _re.compile(
        r"\b(?:modify|change|edit)\b[^.]*\border\b")),
    # Round4 (crazy165): preorder clicks (and cancelling
    # one, judged first) claim only their read-back;
    # "preorder failed" / "could not be cancelled" passed
    # on any layout change before.
    ("preorder_cancel", _re.compile(
        r"\bcancel\b[^.]*\bpre[-\s]?order\b|"
        r"\bpre[-\s]?order\b[^.]*\bcancel\b")),
    ("preorder", _re.compile(r"\bpre[-\s]?order\b")),
)
_SHOPPING_FAILURE = _re.compile(
    r"out of stock|sold out|currently unavailable|"
    r"price (?:has )?(?:changed|increased|updated)|"
    r"total (?:has )?increased|"
    r"(?:coupon|promo|code|voucher)[^.]{0,40}"
    r"(?:invalid|rejected|expired|not applied|"
    r"already redeemed)|"
    r"payment (?:failed|declined)|"
    r"order not (?:placed|confirmed)|not added to|"
    r"quantity limit|limit reached|"
    r"could not (?:add|remove|apply|complete|place|cancel|"
    r"start)|minimum order not met|"
    r"(?:confirmation|payment) pending|not yet cancelled|"
    r"return window closed|order not found|"
    r"already shipped|"
    r"delivery (?:is )?not available|not serviceable|"
    r"cash on delivery (?:is )?not available|"
    # Round3 (crazy137): rejected/ineligible/insufficient/
    # still-active/cannot-be-changed wording beside a
    # success claim is failure, as is an incomplete-address
    # order, a zero discount, a quantity the stock cannot
    # meet, and interest on a "no-cost" EMI.
    r"(?:exchange|refund|return|pickup|tip|donation|"
    r"gift card|points|subscription|preorder|checkout|"
    r"cashback|wallet|replacement|trial|auto[- ]?renewal|"
    r"monthly delivery|warranty|mandate|gstin|"
    r"gift message|price alert|notification|withdrawal|"
    r"deal alert|billing address|bank account|card|"
    r"split payment|prepaid|price protection|"
    r"registration|exchange|virtual card|bill split|"
    r"split bill|subscription renewal|emi foreclosure|"
    r"gstin verification|deal alerts)"
    r"[^.]{0,40}"
    r"(?:rejected|denied|not eligible|not available|"
    r"unavailable|invalid|incomplete|"
    r"expired|insufficient|failed|could not)|"
    r"address missing|charged twice|duplicate charge|"
    r"could not (?:be )?(?:scheduled|paused|cancelled|"
    r"added|removed|changed|modified|exchanged|refunded|"
    r"saved|deleted|sent|frozen|increased|extended|"
    r"updated|set|skipped|unfrozen|closed|blocked|"
    r"linked|registered|converted|switched|applied|"
    r"redeemed|claimed|activated|unblocked|muted|"
    r"generated|renewed|foreclosed|transferred|verified|"
    r"upgraded|downgraded|settled|escalated|cleared|"
    r"validated|enrolled|"
    # Round13 (crazy329) failure read-back verbs.
    r"suspended|postponed|unlocked|insured|bagged|"
    r"resumed|masked|shared|assigned|pooled)|"
    r"could not switch|"
    r"still active|cancellation failed|"
    r"cannot be (?:changed|modified|removed|cancelled)|"
    r"address incomplete|action needed|"
    r"discount\s*(?:₹|rs\.?|\$|€|£)\s*0\b|"
    r"only \d+ available|"
    r"interest[^.]{0,30}extra|"
    r"bank declined|insufficient (?:wallet )?balance|"
    r"applied to a different item|already (?:used|claimed)|"
    r"sign in to continue|login required|session expired")


def _shopping_click_kind(step):
    if getattr(step, "action", "") != "click":
        return ""
    folded = _scan_fold(getattr(step, "target", "")).lower()
    for kind, pat in _SHOPPING_KIND:
        if pat.search(folded):
            return kind
    return ""


def _obs_haystack(obs) -> str:
    parts = [getattr(obs, "title", "") or "",
             getattr(obs, "text", "") or ""]
    for e in getattr(obs, "elements", ()) or ():
        parts += [getattr(e, "label", "") or "",
                  getattr(e, "text", "") or "",
                  getattr(e, "value", "") or ""]
    # Title, body and each element label/value are their
    # own lines (suite66), never glued with a space: a
    # "Later" button label sitting after the body text
    # "update postponed" read as the trailing modifier
    # "postponed later" and negated the landed expect,
    # the same gluing the recipient fence already refuses
    # for header values. Clause-bounded scans below treat
    # the newline as the boundary it is.
    return "\n".join(parts).lower()


_NEG_WORDS = {"not", "no", "never", "without", "cannot",
              "can't", "couldn't", "won't", "isn't", "aren't",
              "wasn't", "weren't", "don't", "doesn't", "didn't",
              "unable", "failed", "error", "failure"}
# Function words a negation/failure may bridge over and
# still bind the expect: "unable to open", "failed to
# open", "could not be opened", "not able to connect".
# A content word in between ("error log opened", "no
# thanks, hi sent") breaks the binding.
_NEG_BRIDGE = {"to", "be", "been", "yet", "still", "fully",
               # Action verbs (prod11-b): "couldn't send
               # message" / "unable to send message"
               # false-oked because the verb between the
               # negation and the noun broke the binding;
               # it is the failed action on that noun.
               "send", "deliver", "upload", "download",
               "open", "connect", "save", "place",
               "complete", "process", "verify", "confirm",
               "book", "pay", "create", "submit",
               "publish", "share", "join", "register",
               "count", "cast", "renew", "export",
               "install", "update", "delete", "remove",
               "add", "load", "fetch", "reach",
               # prod12-b: "couldn't claim reward" /
               # "unable to claim reward" false-oked.
               "claim", "clear", "cancel", "activate",
               "donate", "tip", "redeem",
               # prod13-b: "couldn't freeze card" /
               # "unable to apply coupon" / "unable to
               # enable autopay" false-oked.
               "freeze", "apply", "enable", "disable",
               "change", "link", "unlink", "deploy",
               "merge", "reschedule", "modify", "mute",
               "restrict", "unfriend", "split", "bet",
               "spin", "enter",
               # prod14-b: "unable to start sip" /
               # "unable to archive repository"
               # false-oked.
               "start", "archive", "invest",
               "rollback", "file", "raise",
               "convert", "exchange", "restore",
               "hide", "pin",
               # prod15-b: "unable to drop course" /
               # "unable to pledge shares" / "unable to
               # exit position" false-oked.
               "drop", "pledge", "exit",
               # prod16-b: "unable to unblock card" /
               # "unable to pause sip" / "unable to
               # rotate token" / "unable to withdraw
               # application" / "unable to settle loan"
               # false-oked.
               "unblock", "pause", "rotate",
               "withdraw", "settle",
               # prod17-b: "unable to surrender policy"
               # / "unable to revoke token" / "unable
               # to transfer repository" false-oked.
               "surrender", "revoke", "transfer",
               # prod18-b: "unable to block card"
               # false-oked.
               "block",
               # prod19-b: "unable to reissue/resume/
               # dispute/port/waive/invite" false-oked.
               "reissue", "resume", "dispute", "port",
               "waive", "invite",
               # prod20-b: "unable to backup/restart"
               # false-oked.
               "backup", "restart",
               # prod21-b: "unable to foreclose/purge/
               # flush/refund" false-oked.
               "foreclose", "purge", "flush", "refund",
               # prod22-b: "unable to stop/issue/
               # switch/release/drain/kill/delist/end"
               # false-oked.
               "stop", "issue", "switch", "release",
               "drain", "kill", "delist", "end",
               # prod23-b: "unable to sell/empty/
               # invalidate/approve/downgrade/dispatch/
               # ship/unenroll" false-oked.
               "sell", "empty", "invalidate",
               "approve", "downgrade", "dispatch",
               "ship", "unenroll",
               # prod24-b: "unable to void/leave/
               # restock" false-oked.
               "void", "leave", "restock",
               # prod25-b: "unable to hire/grant/yank/
               # evict/reject/accept/encash/admit/
               # discharge/gift/use/scrap" false-oked.
               "hire", "grant", "yank", "evict",
               "reject", "accept", "encash",
               "admit", "discharge", "gift",
               "use", "scrap",
               # prod26-b: "unable to sign/extend/
               # expel/mortgage/schedule/terminate/
               # sublet" false-oked.
               "sign", "extend", "expel",
               "mortgage", "schedule",
               "terminate", "sublet",
               # prod27-b: "unable to deactivate/
               # disconnect/return/upgrade"
               # false-oked.
               "deactivate", "disconnect",
               "return", "upgrade",
               # prod28-b: "unable to resign/
               # harvest/collect/order" false-oked.
               "resign", "harvest", "collect",
               "order",
               # prod29-b: "unable to execute deed"
               # / "unable to rent flat" false-oked.
               "execute", "rent", "lease",
               "decline", "hold", "lock",
               # prod30-b: "unable to award tender"
               # / "unable to buy flat" false-oked.
               "award", "dissolve", "demote",
               # prod31-b: "unable to dismiss/fire/
               # deposit/rusticate/deny" false-oked.
               "dismiss", "fire", "deposit",
               "rusticate", "deny",
               "enroll", "suspend", "promote",
               "appoint", "elect", "nominate",
               "shortlist", "onboard", "offboard",
               "sanction", "disburse", "liquidate",
               "buy",
               # suite49: keep/close/discard are the same
               # dialog-answer verb class as delete/remove.
               "keep", "close", "discard",
               "successfully", "able", "is", "was", "are",
               "were", "the", "a", "an",
               # Empty-result nouns (prod2-b): "no results
               # found" binds the negation across the noun.
               "results", "result", "items", "matches"}
# Hindi/Marathi negation is postposed: "message bheja
# nahi" / "file pathavli nahi" is the not-sent end state.
_NEG_POSTPOSED = {"nahi", "nahin", "nako", "नाही", "नहीं",
                  "नको", "मत",
                  # Marathi negated plural (prod6-b):
                  # "पैसे पाठवले नाहीत" is not sent.
                  "नाहीत", "nahit"}
_NEG_PREFIXES = ("un", "dis", "in", "im", "non", "anti", "de")
# Bridge words that are not action verbs: auxiliaries,
# function words and the empty-result nouns.  Everything
# else in _NEG_BRIDGE is an action verb a negation may
# scope over ("couldn't send message").
_NEG_BRIDGE_FN = {"to", "be", "been", "yet", "still",
                  "fully", "successfully", "able", "is",
                  "was", "are", "were", "the", "a", "an",
                  "results", "result", "items", "matches"}
_NEG_BRIDGE_VERBS = _NEG_BRIDGE - _NEG_BRIDGE_FN
# Irregular past participles naming an end state, mapped
# to their base verb so a same-lemma negation still binds
# ("couldn't keep" + expect "kept" is not kept).
_IRREGULAR_PARTICIPLES = {
    "kept": "keep", "sent": "send", "done": "do",
    "paid": "pay", "gone": "go", "lost": "lose",
    "made": "make", "built": "build", "left": "leave",
    "held": "hold", "shown": "show", "cast": "cast",
    "read": "read", "seen": "see", "chosen": "choose",
    "taken": "take", "written": "write", "given": "give",
    "hidden": "hide", "forgotten": "forget",
    "broken": "break", "spoken": "speak",
    "drawn": "draw", "grown": "grow", "known": "know",
    "thrown": "throw", "worn": "wear", "torn": "tear",
    # prod31-b: sold/frozen/withdrawn/bought bridge a
    # postposed negation ("property sold nahi").
    "sold": "sell", "frozen": "freeze",
    "withdrawn": "withdraw", "bought": "buy"}


def _verb_stem(word: str) -> str:
    w = _IRREGULAR_PARTICIPLES.get(word, word)
    if w.endswith("ied") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith(("ed", "en")) and len(w) > 4:
        w = w[:-2]
    elif w.endswith("d") and len(w) > 3:
        w = w[:-1]
    w = w.rstrip("e")
    if len(w) > 2 and w[-1] == w[-2] \
            and w[-1] not in "aeiou":
        w = w[:-1]
    return w


def _is_state_participle(word: str) -> bool:
    # Bare -en is a noun shape as often as a participle
    # ("token", "screen"): "unable to create token"
    # false-oked because token read as a different verb's
    # participle and broke the negation binding. The
    # irregular table already carries the -en participles
    # (taken/chosen/hidden); -ed stays general.
    return word in _IRREGULAR_PARTICIPLES or (
        len(word) >= 5 and word.endswith("ed"))


def _bridge_binds(between, exp_first: str, extra=()) -> bool:
    """May a negation/pending marker bind the expect across
    the words between them?  Only over bridge words, and
    the shape must be one verb phrase: two action verbs in
    a row are a control-label list, not a phrase ("Save
    Don't Save Cancel closed" -- the labels do not negate
    the closed end state), and a verb followed by a
    different verb's state participle is a label plus a
    status ("Don't Save closed"), not the negated object
    ("couldn't send message" still binds, as does the
    same lemma: "couldn't save" + "saved")."""
    if not all(w in _NEG_BRIDGE or w in extra
               for w in between):
        # General verb bridge (prod32-b): "unable to
        # rescind offer" / "could not blacklist vendor"
        # / "failed to seize property" false-oked because
        # only enumerated verbs bridged. A single verb
        # (optionally after to) between the negation and
        # the expect is the same verb phrase whatever the
        # verb; the participle same-lemma guard below
        # still keeps a label-plus-status ("Don't Save
        # closed", "error log opened") from binding.
        _verb = None
        if len(between) == 1:
            _verb = between[0]
        elif len(between) == 2 and between[0] == "to":
            _verb = between[1]
        if not _verb or not _verb.isalpha() \
                or len(_verb) < 3 or _verb in _NEG_BRIDGE_FN:
            return False
        first = "".join(c for c in exp_first if c.isalpha())
        if _is_state_participle(first) and \
                _verb_stem(_verb) != _verb_stem(first):
            return False
        return True
    verbs = [w for w in between if w in _NEG_BRIDGE_VERBS]
    if len(verbs) > 1:
        return False
    first = "".join(c for c in exp_first if c.isalpha())
    if verbs and _is_state_participle(first) and \
            _verb_stem(verbs[0]) != _verb_stem(first):
        return False
    return True


def _expect_scan(haystack: str, expect: str, prior: str = ""):
    """True/False/None: is expect present un-negated (crazy147)?

    Substring presence alone passes the opposite end state:
    expect "Paid" in "Unpaid", "Connected" in "Disconnected",
    "sent" in "not sent yet". An occurrence counts only when it
    is not glued to a negating prefix and no negation word sits
    in the few words before it (unless the expect itself is the
    negated phrase). None = no plain occurrence found, so the
    caller's normalised contains() verdict stands."""
    # Contractions (prod3-b): "couldn't save" tokenised as
    # couldn/t/save and the negation never bound. Expand
    # n't on both sides so the not binds like "could not".
    hay = str(haystack or "").lower() \
        .replace("n't", " not").replace("n’t", " not")
    # A wall already on screen before acting (suite64:
    # inert quoted/reported mention, or the goal-bound
    # login page itself) was judged by the pre-act fence;
    # it does not negate a newly landed expect after the
    # act.  A wall that only appears afterwards still
    # negates (prod27-d shapes keep failing closed).
    # Count-aware, not mere presence: a second instance
    # of the same wall appearing after the act is a new
    # wall, and a different wall was never exempted by
    # the prior one.  Every wall check below (segment
    # phrase, clause phrase, wall head) must use this
    # same judgement -- the segment-phrase list grew
    # "verify you are human" without it and negated the
    # suite64 prior-wall case the clause check exempted.
    prior_hay = str(prior or "").lower()

    def _new_wall(wall: str) -> bool:
        return hay.count(wall) > prior_hay.count(wall)
    exp = str(expect or "").strip().lower() \
        .replace("n't", " not").replace("n’t", " not")
    if not exp:
        return None
    exp_negated = exp.split()[0] in _NEG_WORDS
    _exp_tokens = set(exp.split())
    found = False
    start = 0
    while True:
        idx = hay.find(exp, start)
        if idx < 0:
            break
        found = True
        start = idx + 1
        before = hay[:idx]
        glued = any(
            before.endswith(pre)
            and (len(before) == len(pre)
                 or not before[-len(pre) - 1].isalpha())
            for pre in _NEG_PREFIXES)
        if glued and not exp_negated:
            continue
        # Negation binds only within its clause: "No thanks
        # ... hi sent" is a dismissed promo plus a sent
        # message, not a negated send (merge
        # crazy147+crazy153). It may bridge function words
        # only ("unable to open", "could not be opened");
        # a content word between negation and expect breaks
        # the binding ("error log opened" did open).
        clause = _re.split(r"[.!?;,\n]", before[-80:])[-1]
        # Tokenise on whitespace/punctuation, never on
        # \w runs: Devanagari combining marks are not \w,
        # so [^\W_]+ shatters "नाही" into fragments and a
        # postposed/preposed negation never binds
        # (prod2-b false-ok on "पाठवला नाही").
        words = _re.findall(
            r"[^\s.!?;:,|/()\[\]{}<>\"']+", clause)
        _negated = False
        # Wall/failure heads bind like a negation
        # (prod27-d): "popup blocked the message" /
        # "sign-in required to send message" never landed
        # the expect.  Next wall heads (prod28-d):
        # "insufficient funds" / "invalid credentials" /
        # "wrong password" gate the expect they precede.
        _wall_heads = {
            "blocked", "required", "expired",
            "unavailable", "insufficient", "invalid",
            "wrong", "incorrect", "empty", "duplicate",
            "suspicious", "temporarily"}
        # A wall phrase that was already on screen
        # before acting ("session expired" / "popup
        # blocked", then the expect lands beside it) is
        # the suite64 prior wall, not a new gate; a
        # phrase that is not in the prior text, or a
        # second instance of it, still binds.  Plain
        # negations never exempt.
        def _prior_wall_head(back: int) -> bool:
            if words[-back] not in _wall_heads \
                    or not prior_hay:
                return False
            phrase = " ".join(
                words[:len(words) - back + 1])
            return bool(
                phrase and phrase in prior_hay
                and hay.count(phrase)
                <= prior_hay.count(phrase))

        for back in range(1, min(4, len(words)) + 1):
            if words[-back] in _NEG_WORDS | {
                    "0", "zero"} | _wall_heads \
                    and not _prior_wall_head(back) \
                    and _bridge_binds(
                        words[len(words) - back + 1:],
                        exp.split()[0]):
                _negated = True
                break
        if not _negated and words and (
                words[-1] in _NEG_POSTPOSED
                or (len(words) >= 2
                    and words[-2] in _NEG_POSTPOSED
                    and words[-1] in _NEG_BRIDGE)):
            # Preposed Devanagari/Hindi negation:
            # "संदेश नहीं भेजा" is the not-sent state.
            _negated = True
        if not _negated and words and words[-1] in (
                "maybe", "perhaps", "possibly", "शायद",
                "कदाचित",
                # Uncertain-report adverbs (prod27-d):
                # "probably/reportedly/allegedly sent"
                # reports a claim, not an end state.
                "probably", "reportedly", "allegedly",
                "supposedly", "apparently", "presumably",
                "seemingly", "likely",
                # "message seems/appears/looks sent"
                # (prod28-d) reports an impression.
                "seems", "appears", "looks"):
            # Uncertain evidence is not an end state:
            # "maybe sent" never verifies a send.
            _negated = True
        if not _negated:
            # Pending/future evidence (prod3-b): "pending
            # approval", "processing payment", "message
            # will be sent", "yet to be sent" report a
            # state that has not landed; substring presence
            # false-oked all of them. The marker binds over
            # function words only, and naming the pending
            # state itself as the expect still passes.
            for back in range(1, min(4, len(words)) + 1):
                if words[-back] in (
                        "pending", "processing", "queued",
                        "will", "shall", "about", "yet",
                        "awaiting", "sending",
                        "uploading", "downloading",
                        "transferring", "posting",
                        "publishing", "submitting") \
                        and words[-back] not in _exp_tokens \
                        and _bridge_binds(
                            # "queued for upload" (prod5-b):
                            # the pending marker bridges the
                            # function word for, like to/be.
                            words[len(words) - back + 1:],
                            exp.split()[0], extra={"for"}):
                    _negated = True
                    break
        if not _negated and words and words[-1] in (
                "scheduled", "draft") and \
                exp.split()[0] in (
                    "message", "payment", "send",
                    "delivery", "transfer", "post",
                    "email") and \
                words[-1] not in _exp_tokens:
            # "scheduled/draft message" (prod29-d) is
            # the unlanded state from the other side;
            # a scheduled pickup/refund stays asked.
            _negated = True
        if not _negated and words and words[0] in (
                "no", "zero", "0",
                # "nothing found" / "none found" (prod5-b)
                # is the same empty-result absence.
                "nothing", "none") and len(words) <= 3 and \
                exp.split()[0] in (
                    "results", "result", "items", "item",
                    "matches", "match", "found",
                    "available", "shown", "displayed",
                    "listed") and \
                all(w in ("results", "result", "items",
                          "item", "matches", "match",
                          "found", "available", "shown",
                          "displayed", "listed", "were",
                          "nothing", "none",
                          "was", "are", "is",
                          # Title+body repeat the same
                          # empty marker ("0 results 0
                          # results ...").
                          "no", "zero", "0")
                    for w in words[1:]):
            # Empty-result shape: "no results found" /
            # "0 results" is absence, not presence. Every
            # word after the no/zero must be empty-result
            # vocabulary: "No thanks hi sent" (dismissed
            # promo beside a sent message, suite35-fix-c)
            # is a sent message, not an empty result.
            _negated = True
        if not _negated:
            # Wall phrase spanning the expect (prod28-d):
            # "try again later" / "maintenance mode" /
            # "security check" with the expect inside
            # the phrase never lands it; naming the
            # whole phrase (or more) as expect passes.
            # Naming the in-flight state itself also
            # passes (suite66, the prod3-b principle the
            # pending-before check already applies):
            # expect "pending" in "pending approval" /
            # "sending" in "message sending" is the
            # named end state, while expect "approval" /
            # "message" naming the object inside the
            # same phrase still fails closed.
            _segment = _re.split(
                r"[.!?;,\n]",
                hay[max(0, idx - 80):
                    idx + len(exp) + 40])[-1]
            if any(_wall in _segment and _new_wall(_wall)
                   and exp != _wall
                   and not set(_wall.split())
                   <= _exp_tokens
                   and not (
                       exp in (
                           "pending", "awaiting",
                           "queued", "processing",
                           "sending", "uploading",
                           "downloading",
                           "transferring", "posting",
                           "publishing", "submitting",
                           "draft", "scheduled")
                       and exp in _wall.split())
                   for _wall in (
                       "try again later",
                       "maintenance mode",
                       "security check",
                       "insufficient funds",
                       "rate limited",
                       "limit exceeded",
                       "quota exceeded",
                       "account locked",
                       "account suspended",
                       "invalid credentials",
                       "wrong password",
                       "bot detected",
                       "connection lost",
                       "enter code",
                       "check your email",
                       "enter otp",
                       "verify your identity",
                       "confirm your password",
                       "are you human",
                       "suspicious login",
                       "permission denied",
                       "access denied",
                       "access forbidden",
                       "user blocked you",
                       "account restricted",
                       "account deactivated",
                       "temporarily unavailable",
                       "service unavailable",
                       "internal error",
                       "something went wrong",
                       "try again",
                       "awaiting approval",
                       "pending approval",
                       "message sending",
                       "sending message",
                       "file uploading",
                       "draft message",
                       "scheduled message",
                       "looks like it sent",
                       "not sure if sent",
                       "cannot confirm sent",
                       "unable to verify sent",
                       "empty inbox",
                       "connection timed out",
                       "request timed out",
                       "request timeout",
                       "offline mode",
                       "you are offline",
                       "mixed content blocked",
                       "popup blocked",
                       "download blocked",
                       "file too large",
                       "file type not supported",
                       "username taken",
                       "already exists",
                       "duplicate entry",
                       "limit reached",
                       "maximum reached",
                       "quota full",
                       "storage full",
                       "disk full",
                       "memory full",
                       "low balance",
                       "balance low",
                       "password incorrect",
                       "incorrect password",
                       "code incorrect",
                       # Prod30-d wall phrases next
                       # (robot-check/please-wait/
                       # progress-gerund/expired-
                       # invalid-required-revoked-
                       # failed/down-maintenance and
                       # kin spanning the expect).
                       "robot check",
                       "unusual traffic",
                       "too many requests",
                       "please wait",
                       "processing payment",
                       "loading payment",
                       "authorizing payment",
                       "authenticating user",
                       "verifying account",
                       "checking status",
                       "validating input",
                       "confirming order",
                       "submitting form",
                       "uploading file",
                       "downloading file",
                       "installing update",
                       "updating app",
                       "syncing data",
                       "connecting server",
                       "reconnecting server",
                       "refreshing page",
                       "redirecting page",
                       "opening app",
                       "launching app",
                       "starting service",
                       "initializing app",
                       "preparing download",
                       "generating report",
                       "rendering page",
                       "compiling code",
                       "building app",
                       "deploying app",
                       "publishing post",
                       "saving file",
                       "autosaving draft",
                       "backing up data",
                       "restoring backup",
                       "importing data",
                       "exporting data",
                       "converting file",
                       "analyzing data",
                       "scanning file",
                       "searching results",
                       "fetching data",
                       "retrieving data",
                       "in queue",
                       "on hold",
                       "no answer",
                       "call dropped",
                       "call failed",
                       "network error",
                       "server error",
                       "gateway timeout",
                       "bad gateway",
                       "out of stock",
                       "sold out",
                       "unavailable item",
                       "coming soon",
                       "cart expired",
                       "token expired",
                       "link expired",
                       "code expired",
                       "offer expired",
                       "coupon expired",
                       "coupon invalid",
                       "invalid coupon",
                       "price changed",
                       "total changed",
                       "address invalid",
                       "phone invalid",
                       "email invalid",
                       "card declined",
                       "exceeds limit",
                       "maximum limit",
                       "minimum order",
                       "delivery unavailable",
                       "not deliverable",
                       "region restricted",
                       "geo blocked",
                       "content blocked",
                       "age restricted",
                       "age verification",
                       "identity verification",
                       "kyc pending",
                       "kyc required",
                       "account verification",
                       "email verification",
                       "phone verification",
                       "two factor",
                       "2fa required",
                       "mfa required",
                       "otp required",
                       "pin required",
                       "password required",
                       "login required",
                       "subscription required",
                       "premium required",
                       "upgrade required",
                       "payment required",
                       "action required",
                       "attention required",
                       "review required",
                       "approval required",
                       "confirmation required",
                       "consent required",
                       "permission required",
                       "access required",
                       "invite only",
                       "members only",
                       "private account",
                       "private profile",
                       "protected account",
                       "suspended account",
                       "banned account",
                       "disabled account",
                       "locked account",
                       "frozen account",
                       "closed account",
                       "deleted account",
                       "deactivated account",
                       "restricted account",
                       "limited account",
                       "flagged account",
                       "blocked account",
                       "too many attempts",
                       "too many tries",
                       "attempts exceeded",
                       "try later",
                       "come back later",
                       "check back later",
                       "under maintenance",
                       "scheduled maintenance",
                       "planned maintenance",
                       "system maintenance",
                       "site down",
                       "server down",
                       "service down",
                       "network down",
                       "connection failed",
                       "connection error",
                       "connection refused",
                       "connection reset",
                       "dns error",
                       "ssl error",
                       "certificate error",
                       "security warning",
                       "security alert",
                       "unusual activity",
                       "unauthorized access",
                       "forbidden access",
                       "access restricted",
                       "access limited",
                       "access revoked",
                       "permission revoked",
                       "token revoked",
                       "session revoked",
                       "key revoked",
                       "certificate revoked",
                       "license expired",
                       "license invalid",
                       "activation required",
                       "activation failed",
                       "registration required",
                       "registration failed",
                       "signup failed",
                       "login failed",
                       "signin failed",
                       "authentication failed",
                       "authorization failed",
                       "verification failed",
                       "validation failed",
                       "confirmation failed",
                       "submission failed",
                       "upload failed",
                       "download failed",
                       "install failed",
                       "update failed",
                       "sync failed",
                       "backup failed",
                       "restore failed",
                       "import failed",
                       "export failed",
                       "conversion failed",
                       "render failed",
                       "build failed",
                       "deploy failed",
                       "publish failed",
                       "save failed",
                       "send failed",
                       "delivery failed",
                       "payment failed",
                       "transaction failed",
                       "order failed",
                       "booking failed",
                       "reservation failed",
                       "appointment failed",
                       "schedule failed",
                       "reminder failed",
                       "notification failed",
                       "email failed",
                       "sms failed",
                       "message failed",
                       "chat failed",
                       "file not found",
                       "page not found",
                       "no results",
                       "no matches",
                       "nothing found",
                       "empty list",
                       "no items",
                       "are you a robot",
                       "automated traffic",
                       "account flagged",
                       "account disabled",
                       "account deleted",
                       "session invalid",
                       "session timeout",
                       "request rejected",
                       "request denied",
                       "forbidden",
                       "password expired",
                       "document verification",
                       "address verification",
                       "payment pending",
                       "payment processing",
                       "payment rejected",
                       "card expired",
                       "card invalid",
                       "card blocked",
                       "bank declined",
                       "transaction pending",
                       "order cancelled",
                       "order canceled",
                       "order rejected",
                       "order pending",
                       "booking cancelled",
                       "ticket unavailable",
                       "seat unavailable",
                       "room unavailable",
                       "item unavailable",
                       "product unavailable",
                       "currently unavailable",
                       "upload pending",
                       "upload rejected",
                       "unsupported file",
                       "corrupted file",
                       "virus detected",
                       "malware detected",
                       "spam detected",
                       "message blocked",
                       "message rejected",
                       "message undelivered",
                       "email bounced",
                       "recipient invalid",
                       "no such user",
                       "otp expired",
                       "link invalid",
                       "deal expired",
                       "connection interrupted",
                       "network unavailable",
                       "dns resolution failed",
                       "certificate expired",
                       "certificate invalid",
                       "ssl handshake failed",
                       "tls error",
                       "proxy error",
                       "upstream error",
                       "unexpected error",
                       "unknown error",
                       "please retry",
                       "too many login attempts",
                       "security verification",
                       "challenge required",
                       "scheduled downtime",
                       "service interruption",
                       "partial outage",
                       "major outage",
                       "system down",
                       "app crashed",
                       "page crashed",
                       "form error",
                       "validation error",
                       "missing field",
                       "waiting for approval",
                       "approval pending",
                       "review pending",
                       "confirmation pending",
                       "payment awaiting",
                       "in progress",
                       "still processing",
                       "still loading",
                       "please hold",
                       "window closed",
                       "tab closed",
                       "ad blocker detected",
                       "cookies disabled",
                       "javascript disabled",
                       "unsupported browser",
                       "update required",
                       "version outdated",
                       "verify you are human",
                       "suspicious activity",
                       "not authorized",
                       "not authenticated",
                       "password reset required",
                       "verification code required",
                       "insufficient balance",
                       "not available",
                       "no availability",
                       "file type not supported",
                       "no internet",
                       "temporarily locked",
                       "website down",
                       "required field",
                       "already cancelled",
                       "awaiting confirmation",
                       "awaiting payment",
                       "do not close",
                       "do not refresh",
                       "browser not supported",
                       "upgrade required",
                       # Prod32-d wall phrases next
                       # (banned/closed/frozen account,
                       # invalid token/code/password,
                       # removed/flagged/under-review
                       # content, expired/cancelled
                       # subscription, weak/mismatched
                       # password, not-responding/blank/
                       # white screen and kin spanning
                       # the expect).
                       "account banned",
                       "account closed",
                       "account frozen",
                       "sign in required",
                       "unauthorized",
                       "unauthenticated",
                       "token invalid",
                       "code invalid",
                       "invalid password",
                       "otp invalid",
                       "balance insufficient",
                       "service error",
                       "email not delivered",
                       "invalid number",
                       "field required",
                       "please complete all fields",
                       "form incomplete",
                       "conflict detected",
                       "version conflict",
                       "no longer available",
                       "item removed",
                       "listing removed",
                       "content removed",
                       "post removed",
                       "comment removed",
                       "flagged for review",
                       "pending review",
                       "moderation pending",
                       "spam suspected",
                       "phishing detected",
                       "virus found",
                       "malware found",
                       "threat detected",
                       "blocked by firewall",
                       "ip blocked",
                       "country not supported",
                       "not supported in your region",
                       "parental consent",
                       "terms not accepted",
                       "agreement required",
                       "subscription expired",
                       "subscription cancelled",
                       "trial expired",
                       "plan expired",
                       "email already registered",
                       "username unavailable",
                       "password too weak",
                       "password too short",
                       "passwords do not match",
                       "password mismatch",
                       "still waiting",
                       "keep this window open",
                       "window not responding",
                       "page not responding",
                       "app not responding",
                       "frozen screen",
                       "blank page",
                       "white screen",
                       "error occurred",
                       "oops something happened",
                       "unexpected problem",
                       "technical difficulties",
                       "system error",
                       "connection timeout",
                       "captcha failed",
                       "payment declined",
                       "transaction declined",
                       "order unsuccessful",
                       "booking failed",
                       "reservation failed",
                       "download failed",
                       "server error",
                       "internal error",
                       "message failed",
                       "delivery failed",
                       "submission failed",
                       "save failed",
                       "update failed",
                       "delete failed",
                       "creation failed",
                       "session expired",
                       "forbidden",
                       "login failed",
                       "sign-in failed",
                       "authentication failed",
                       "authorization failed",
                       "payment failed",
                       "transaction failed",
                       "order failed",
                       "upload failed",
                       "email failed")):
                _negated = True
        if not _negated and any(
                _wall in clause
                and _new_wall(_wall) and (
                    _wall in ("captcha", "paywall",
                              "verify you are",
                              "pop-ups blocked",
                              "popup blocked",
                              "session expired",
                              "subscribe to read",
                              "try again later",
                              "maintenance mode",
                              "security check",
                              "insufficient funds",
                              "rate limited",
                              "limit exceeded",
                              "quota exceeded",
                              "account locked",
                              "account suspended",
                              "invalid credentials",
                              "wrong password",
                              "bot detected",
                              "connection lost")
                    # A sign-in/log-in/allow-popups
                    # page that opened is landed;
                    # the wall shape gates with a
                    # purpose infinitive ("sign in
                    # to continue").
                    or " to " in clause)
                for _wall in (
                    "sign in", "sign-in", "log in",
                    "captcha", "paywall",
                    "verify you are",
                    "allow popups", "allow pop-ups",
                    "pop-ups blocked", "popup blocked",
                    "session expired",
                    "subscribe to read",
                    # Next wall phrases (prod28-d):
                    # enter-code / check-email gates,
                    # try-again-later, maintenance, a
                    # security check, insufficient funds
                    # and a rate limit gate the expect
                    # in their clause exactly like the
                    # sign-in/captcha walls above.
                    "enter code", "check your email",
                    "try again later", "maintenance mode",
                    "security check",
                    "insufficient funds", "rate limited",
                    "limit exceeded", "quota exceeded",
                    "account locked", "account suspended",
                    "invalid credentials",
                    "wrong password", "bot detected",
                    "connection lost",
                    "enter otp",
                    "verify your identity",
                    "confirm your password",
                    "permission denied",
                    "access denied",
                    "account restricted",
                    "service unavailable",
                    "something went wrong",
                    "try again",
                    "awaiting approval",
                    "connection timed out",
                    "you are offline",
                    "limit reached",
                    "storage full")) and not any(
                _w in _exp_tokens for _w in (
                    "sign", "login", "captcha",
                    "paywall", "popup", "popups",
                    "session", "subscribe",
                    "code", "email", "maintenance",
                    "security", "funds", "rate",
                    "limit", "quota", "account",
                    "credentials", "password", "bot",
                    "connection", "later")):
            # Popup/sign-in/captcha/paywall wall in
            # the same clause before the expect
            # (prod27-d): "please sign in to
            # continue" / "paywall: subscribe to
            # read article" gates the expect, it
            # does not report it landed.  Naming
            # the wall itself as the expect passes.
            _negated = True
        if not _negated:
            after_text = hay[idx + len(exp):
                             idx + len(exp) + 40]
            if after_text.startswith("ing") \
                    and not exp.endswith("ing"):
                # Progressive evidence (prod4-b): "uploading
                # file" contains "upload" but reports a
                # state still in flight, never landed.
                _negated = True
            elif after_text.lstrip().startswith("?"):
                # Questioned evidence: "order placed?"
                # asks, it does not report the end state.
                _negated = True
            else:
                # A trailing failure/pending marker binds
                # only within its clause (suite66), like
                # the negation-before check: "update
                # postponed" in the body with a "Later"
                # button label on its own line after it
                # is the landed state beside furniture,
                # while "sent later" in one clause is
                # still the unlanded state.
                after_text = _re.split(
                    r"[.!?;,\n]", after_text)[0]
                after = _re.findall(
                    r"[^\s.!?;:,|/()\[\]{}<>\"']+",
                    after_text)
                _negated = bool(after) and \
                    after[0] in _NEG_POSTPOSED
                if not _negated and after:
                    # Failure after the expect (prod3-b):
                    # "upload failed", "access denied",
                    # "order cancelled", "upload has
                    # failed" -- the expect word naming the
                    # failed thing is not its success. A
                    # failure word the expect itself names
                    # ("cancelled") is the asked end state.
                    _fail_after = {
                        "failed", "failure", "denied",
                        "declined", "cancelled", "canceled",
                        "rejected", "error", "unsuccessful",
                        "invalid", "expired", "blocked",
                        # Pending AFTER the expect (prod4-b):
                        # "payment pending", "payment is
                        # processing" -- the marker after the
                        # noun is the same unlanded state as
                        # before it. Naming it in the expect
                        # itself still passes (checked below).
                        "pending", "processing", "queued",
                        # "upload paused" (prod5-b) has not
                        # landed either.
                        "paused",
                        # Incomplete/interrupted and Indic
                        # failure after the noun (prod6-b):
                        # "upload incomplete", "अपलोड
                        # अयशस्वी", "भुगतान विफल" contain the
                        # expect but report its failure.
                        "incomplete", "interrupted",
                        "अयशस्वी", "विफल", "असफल",
                        # Indic pending/in-progress after
                        # the noun (prod7-b): "भुगतान
                        # लंबित", "पैसे पाठवणे बाकी",
                        # "अपलोड बाकी आहे", "अपलोड सुरू
                        # आहे", "भुगतान प्रक्रिया में है"
                        # contain the expect but have not
                        # landed. Naming the state in the
                        # expect itself still passes.
                        "लंबित", "बाकी", "सुरू", "प्रक्रिया",
                        "baaki", "baki", "lambit",
                        # Ongoing/progressive after the noun
                        # (prod8-b): "अपलोड जारी आहे",
                        # "भुगतान जारी है", "अपलोड प्रगतीवर
                        # आहे", "संदेश पाठवत आहे", "अपलोड
                        # होत आहे" contain the expect but
                        # have not landed. Naming the state
                        # in the expect itself still passes.
                        "जारी", "प्रगतीवर", "प्रगति", "पाठवत",
                        "होत", "jaari", "jari",
                        # Romanised failure (prod9-b):
                        # "payment fail zala" false-oked.
                        "fail", "asafal", "ayashasvi",
                        # Pending/wall after the noun
                        # (prod27-d): "payment awaiting
                        # confirmation", "content
                        # unavailable", "login required"
                        # have not landed.  Initiated/
                        # scheduled/requested stay out:
                        # they are the asked end state
                        # for a refund/return/request.
                        "awaiting", "unavailable",
                        "unreachable", "undelivered",
                        "unconfirmed", "unverified",
                        "required",
                        # Next failure-after family
                        # (prod28-d): "limit exceeded",
                        # "rate limited", "connection
                        # lost", "account locked/
                        # suspended", "bot detected",
                        # "message draft" have not landed.
                        # Scheduled stays out here: a
                        # scheduled pickup/refund is the
                        # asked state (handled below for
                        # message/payment expects only).
                        "exceeded", "limited", "lost",
                        "locked", "suspended", "disabled",
                        "detected", "draft", "empty",
                        "restricted", "deactivated",
                        "incorrect", "taken", "full",
                        "reached", "offline", "timed",
                        "wrong", "later", "maybe",
                        "sending", "uploading",
                        "downloading", "transferring",
                        "posting", "publishing",
                        "submitting", "low"}
                    # Scheduled message/payment, a
                    # payment still pending past the
                    # expect, and a not-shown/empty
                    # confirmation (prod28-d) have not
                    # landed; a scheduled pickup/refund
                    # stays the asked state.
                    if after and after[0] == "scheduled" \
                            and exp.split()[0] in (
                                "message", "payment",
                                "send", "delivery",
                                "transfer", "post",
                                "email") \
                            and "scheduled" \
                            not in _exp_tokens:
                        _negated = True
                    if "payment pending" in after_text \
                            and exp.split()[0] in (
                                "order", "payment",
                                "message", "checkout") \
                            and "pending" \
                            not in _exp_tokens:
                        _negated = True
                    if ("not shown" in after_text
                            or "folder empty"
                            in after_text) \
                            and "shown" not in _exp_tokens \
                            and "empty" not in _exp_tokens:
                        _negated = True
                    if any(w in ("nakam", "नाकाम")
                           for w in after[:3]):
                        # "message bhejne me nakam"
                        # (prod11-b) false-oked.
                        _negated = True
                    _tail = after[1:] if after[0] in (
                        "has", "have", "was", "is", "were",
                        "got") else after
                    if _tail and _tail[0] in _fail_after \
                            and _tail[0] not in _exp_tokens:
                        _negated = True
                    if len(_tail) >= 2 and _tail[1] in (
                            "pending", "processing",
                            "queued", "प्रलंबित", "लंबित",
                            # prod16-b: Indic pending/failure
                            # past the verb ("card unblock
                            # baaki", "token rotate lambit",
                            # "sip pause fail") false-oked.
                            "baaki", "baki", "lambit",
                            "बाकी", "fail", "asafal",
                            "ayashasvi", "विफल", "असफल",
                            "अयशस्वी",
                            # prod21-b: failure past a noun
                            # ("store closure failed").
                            "failed", "failure", "denied",
                            "rejected", "declined",
                            "cancelled", "canceled") \
                            and _tail[1] not in _exp_tokens:
                        # Pending past the verb (prod15-b):
                        # "account freeze pending" /
                        # "खाते गोठवणे प्रलंबित" contain
                        # the expect but have not landed.
                        _negated = True
                    # Two-noun negation (prod28-b):
                    # "crop loan not cancelled" with
                    # expect crop false-oked because
                    # the not sat past the second
                    # noun; the same participle list
                    # binds one token later.
                    _tail_not = _tail[1:] \
                        if len(_tail) >= 3 \
                        and _tail[1] == "not" else _tail
                    # "not yet <participle>" (prod31-b):
                    # "licence not yet revoked" / "loan
                    # not yet granted" false-oked; yet
                    # between not and the participle is
                    # the same negated completion. A
                    # state participle generally (not
                    # only the enumerated list) binds:
                    # "employee not dismissed/fired".
                    if len(_tail_not) >= 3 and \
                            _tail_not[:2] == ["not", "yet"]:
                        _tail_not = [_tail_not[0]] + \
                            _tail_not[2:]
                    # "never <participle>" (prod32-b):
                    # "candidate never shortlisted" /
                    # "offer never rescinded" false-oked;
                    # never before a state participle is
                    # the same negated completion, with
                    # an optional been between.
                    _never_tail = _tail[1:] \
                        if _tail and _tail[0] == "never" \
                        else []
                    if _never_tail and \
                            _never_tail[0] == "been":
                        _never_tail = _never_tail[1:]
                    if _never_tail and \
                            _is_state_participle(
                                _never_tail[0]) and \
                            "never" not in _exp_tokens:
                        _negated = True
                    if len(_tail_not) >= 2 \
                            and _tail_not[0] == "not" \
                            and (_is_state_participle(
                                _tail_not[1])
                                or _tail_not[1] in (
                                "completed", "complete",
                                "done", "finished", "saved",
                                "sent", "delivered",
                                "uploaded", "processed",
                                "confirmed", "approved",
                                "verified", "paid", "booked",
                                # prod10-b: "order not
                                # placed" false-oked.
                                "placed", "accepted",
                                # prod28-d: "recipient not
                                # found" / "message not
                                # shown" false-oked.
                                "found", "shown",
                                "received", "created",
                                "submitted", "published",
                                "shared", "joined",
                                # prod11-b: "vote not
                                # counted" false-oked.
                                "counted", "cast",
                                "registered", "recorded",
                                "started",
                                # prod12-b: tip/reward/
                                # card/chat/ride/premium
                                # not-completed false-oked.
                                "added", "claimed",
                                "cleared", "cancelled",
                                "canceled", "activated",
                                "renewed", "deleted",
                                "redeemed", "donated",
                                # prod13-b: coupon/card/
                                # member/autopay/profile
                                # not-completed false-oked.
                                "applied", "frozen",
                                "removed", "enabled",
                                "disabled", "updated",
                                "changed", "linked",
                                "unlinked", "revoked",
                                "muted", "restricted",
                                "deployed", "merged",
                                "rescheduled", "modified",
                                "unfriended", "split",
                                # prod14-b: repository/
                                # deployment/claim/price
                                # not-completed false-oked.
                                "archived", "rolled",
                                "filed", "locked",
                                "invested", "hidden",
                                "pinned", "restored",
                                "converted", "exchanged",
                                "raised", "held",
                                # prod15-b: position/shares/
                                # course not-completed
                                # false-oked.
                                "exited", "pledged",
                                # prod16-b: card/SIP/token/
                                # loan/application/offer
                                # not-completed false-oked.
                                "unblocked", "paused",
                                "generated", "rotated",
                                "settled", "withdrawn",
                                "declined", "scheduled",
                                # prod17-b: repository/policy/
                                # account not-completed
                                # false-oked.
                                "transferred", "surrendered",
                                "opened",
                                # prod18-b: account/card
                                # not-completed false-oked.
                                "closed", "blocked",
                                # prod19-b: card/SIP/
                                # transaction/policy/fee/
                                # server/member not-
                                # completed false-oked.
                                "reissued", "resumed",
                                "disputed", "ported",
                                "waived", "stopped",
                                "invited",
                                # prod20-b: database/service
                                # not-backed-up/restarted
                                # false-oked.
                                "backed", "restarted",
                                "dropped",
                                # prod21-b: loan/queue/cache/
                                # ticket not-foreclosed/purged/
                                # flushed/refunded false-oked.
                                "foreclosed", "purged",
                                "flushed", "refunded",
                                # prod22-b: refund/fund/
                                # payout/queue/process/listing
                                # not-issued/switched/released/
                                # drained/killed/delisted/ended
                                # false-oked.
                                "issued", "switched",
                                "released", "drained",
                                "killed", "delisted",
                                "ended",
                                # prod23-b: shares/bucket/
                                # cache/plan/order/device
                                # not-sold/emptied/
                                # invalidated/downgraded/
                                # dispatched/shipped/
                                # unenrolled false-oked.
                                "sold", "emptied",
                                "invalidated",
                                "downgraded",
                                "dispatched", "shipped",
                                "unenrolled",
                                # prod24-b: invoice/
                                # workspace/product not-
                                # voided/left/restocked
                                # false-oked.
                                "voided", "void", "left",
                                "restocked",
                                # prod25-b: candidate/
                                # consent/release/tenant/
                                # leave/patient/coins/
                                # credits/vehicle not-
                                # hired/granted/yanked/
                                # evicted/encashed/
                                # admitted/discharged/
                                # gifted/used/scrapped
                                # false-oked.
                                "hired", "granted",
                                "yanked", "evicted",
                                "encashed", "admitted",
                                "discharged", "gifted",
                                "used", "scrapped",
                                # prod26-b: agreement/
                                # visa/student/property/
                                # contract/flat not-
                                # signed/extended/
                                # expelled/mortgaged/
                                # terminated/sublet
                                # false-oked.
                                "signed", "extended",
                                "expelled", "mortgaged",
                                "terminated",
                                "sublet",
                                # prod27-b: sim/broadband/
                                # product/plan/seat not-
                                # deactivated/disconnected/
                                # returned/upgraded
                                # false-oked.
                                "deactivated",
                                "disconnected",
                                "returned",
                                "upgraded",
                                # prod28-b: job/crop/rent/
                                # groceries not-resigned/
                                # harvested/collected/
                                # ordered false-oked.
                                "resigned",
                                "harvested",
                                "collected",
                                "ordered",
                                # prod29-b: deed/flat
                                # not-executed/rented/
                                # leased false-oked.
                                "executed", "rented",
                                "leased",
                                # prod30-b: tender/
                                # partnership/employee/
                                # flat not-awarded/
                                # dissolved/demoted/
                                # bought false-oked.
                                "awarded", "dissolved",
                                "demoted", "enrolled",
                                "suspended", "promoted",
                                "appointed", "elected",
                                "nominated",
                                "shortlisted",
                                "onboarded",
                                "offboarded",
                                "sanctioned",
                                "disbursed",
                                "liquidated",
                                "bought",
                                # prod31-b: employee/
                                # money/student not-
                                # dismissed/fired/
                                # deposited/rusticated.
                                "dismissed", "fired",
                                "deposited",
                                "rusticated",
                                "denied")) \
                            and "not" not in _exp_tokens:
                        # Negated completion after the noun
                        # (prod5-b): "payment not completed"
                        # contains "payment" but reports the
                        # opposite end state.
                        _negated = True
                    if len(_tail) >= 4 and _tail[0] in (
                            "could", "can", "will", "would",
                            "cannot") and _tail[1] == "not" \
                            and _tail[2] == "be" \
                            and "not" not in _exp_tokens:
                        # Modal negation after the noun
                        # (prod10-b): "message could not
                        # be sent" contains the expect but
                        # reports the opposite end state.
                        _negated = True
                    if len(_tail) >= 2 and (
                            (_tail[0] == "जा" and _tail[1] in (
                                "रहा", "रही", "रहे"))
                            or (_tail[0] == "हो" and _tail[1]
                                in ("रहा", "रही", "रहे"))
                            # Verb participle before जा रहा
                            # (prod8-b): "संदेश भेजा जा रहा
                            # है" with expect संदेश.
                            or (len(_tail) >= 3
                                and _tail[1] == "जा"
                                and _tail[2] in (
                                    "रहा", "रही", "रहे"))
                            or _tail[0] == "चालू"):
                        # Indic progressive (prod5-b):
                        # "भेजा जा रहा है" is still sending,
                        # never sent; "पाठवणे चालू आहे" is
                        # still in flight.
                        _negated = True
                    if len(_tail) >= 2 and _tail[0] == "in" \
                            and _tail[1] == "progress" \
                            and "progress" not in _exp_tokens:
                        # "save in progress" (prod4-b).
                        _negated = True
                    if any(_tail[_i:_i + 2] == ["in",
                            "progress"]
                           for _i in range(
                               min(3, len(_tail) - 1))) \
                            and "progress" not in \
                            _exp_tokens:
                        # "message delivery in
                        # progress" (prod27-d): the
                        # in-progress marker past the
                        # delivery noun is the same
                        # unlanded state.
                        _negated = True
                    if len(_tail) >= 2 and (
                            _tail[:2] in (["will", "be"],
                                          ["shall", "be"],
                                          ["to", "be"],
                                          ["yet", "to"],
                                          ["in", "queue"])) \
                            and "will" not in _exp_tokens:
                        # Future/pending after the noun
                        # (prod27-d): "message will be
                        # delivered", "payment to be
                        # processed", "order yet to
                        # ship", "upload in queue" have
                        # not landed.
                        _negated = True
                    if len(_tail) >= 2 and _tail[0] == "on" \
                            and _tail[1] == "hold" \
                            and "hold" not in _exp_tokens:
                        # "payment on hold" (prod6-b) has
                        # not landed either.
                        _negated = True
                    # Postposed negation over an auxiliary
                    # (prod3-b): "सेव्ह झाली नाही" / "save
                    # hua nahi" -- the negation sits two
                    # words after the expect, past the
                    # verb auxiliary, and still negates it.
                    _aux = {
                        "झाली", "झाला", "झाले", "झालं", "आहे",
                        "होता", "होती", "होते", "गया", "गई",
                        "गए", "हुआ", "हुई", "हुए", "राहिला",
                        "राहिली", "hua", "hui", "gaya",
                        "gayi", "zala", "zali", "zale",
                        # Completion participles the negation
                        # bridges over (prod9-b): "संदेश
                        # पाठवला नाही", "संदेश भेजा नहीं
                        # गया", "अपलोड पूर्ण झाला नाही",
                        # "फाइल सेव्ह झाली नाही", "order
                        # confirm/place nahi hua", "message
                        # delivered nahi hua" all false-oked
                        # because only auxiliaries bridged.
                        "पाठवला", "पाठवली", "पाठवले", "भेजा",
                        "भेजी", "भेजे", "मिळाला", "मिळाली",
                        "मिळाले", "पूर्ण", "सेव्ह", "जतन",
                        "बुक", "जमा", "confirm", "confirmed",
                        "complete", "completed", "done",
                        "delivered", "sent", "booked", "paid",
                        "place", "placed", "save", "saved",
                        # prod10-b: romanised/Devanagari
                        # participles + went/gave auxiliaries
                        # ("message pathavla nahi", "संदेश
                        # पाठवला गेला नाही", "ऑर्डर दिला
                        # नाही", "message ajun pathavla
                        # nahi") false-oked.
                        "pathavla", "pathavli", "pathavle",
                        "bheja", "bheji", "bheje", "dila",
                        "dili", "dile", "gela", "geli",
                        "gele", "milala", "milali", "jatan",
                        "ajun", "abhi",
                        # prod11-b: counted/download/
                        # could-not-do participles
                        # ("वोट मोजला गेला नाही", "file
                        # download zali nahi", "message
                        # pathavnyat ala nahi", "संदेश
                        # पाठवण्यात आला नाही") false-oked.
                        "मोजला", "मोजली", "मोजले",
                        "पाठवण्यात", "आला", "आली", "आले",
                        "download", "upload", "install",
                        "export", "counted", "cast",
                        "pathavnyat", "pathavta",
                        "karata", "ala", "aala",
                        # prod12-b: added/verified/
                        # cleared/cancelled participles
                        # ("कार्ड जोडले गेले नाही",
                        # "order cancel zala nahi",
                        # "email verify zala nahi").
                        "जोडले", "जोडला", "जोडली",
                        "पडताळणी", "साफ", "रद्द",
                        "jodle", "jodla", "jodli",
                        "milale", "verify", "cancel",
                        # prod13-b: applied/returned/
                        # changed/removed participles
                        # ("कूपन लागले नाही", "पैसे परत
                        # मिळाले नाही", "coupon lagla
                        # nahi", "card freeze zala nahi",
                        # "member kadhla nahi").
                        "लागले", "लागला", "लागली",
                        "परत", "बदलला",
                        "बदलली", "बदलले", "काढला",
                        "काढली", "काढले",
                        "lagla", "lagli", "lagle",
                        # prod14-b: active/share/filed
                        # participles ("कार्ड सक्रिय झाले
                        # नाही", "file share zali nahi",
                        # "araj jama zala nahi").
                        "सक्रिय", "शेअर", "शेयर",
                        "दाखल", "activate", "share",
                        "jama", "public", "invest",
                        "archive", "register",
                        "nondani", "नोंदणी",
                        # prod15-b: freeze/token/branch
                        # participles ("खाते गोठवले नाही",
                        # "token create zala nahi",
                        # "branch merge zali nahi").
                        "गोठवले", "गोठवला", "तयार",
                        "विलीन", "create", "merge",
                        "raise", "drop", "pledge",
                        # prod16-b: unblock/pause/rotate/
                        # reschedule/withdraw participles
                        # ("कार्ड अनब्लॉक झाले नाही",
                        # "sip pause zala nahi", "araj
                        # mage ghetla nahi").
                        "अनब्लॉक", "pause", "rotate",
                        "reschedule", "mage", "ghetla",
                        "ghetli", "settle", "unblock",
                        # prod17-b: account-open/policy-
                        # band/token-revoke participles
                        # ("खाते उघडले नाही", "policy band
                        # zali nahi", "token revoke zala
                        # nahi").
                        "उघडले", "उघडला", "उघडली",
                        # prod18-b: account-close/card-
                        # block participles ("खाते बंद
                        # झाले नाही", "कार्ड ब्लॉक झाले
                        # नाही").
                        "बंद", "ब्लॉक",
                        # prod19-b: card-reissue/policy-
                        # port/database-delete participles
                        # ("कार्ड पुन्हा जारी झाले नाही",
                        # "पॉलिसी पोर्ट झाली नाही",
                        # "डेटाबेस हटवला नाही").
                        "पुन्हा", "जारी", "पोर्ट",
                        "हटवला", "हटवली", "हटवले",
                        # prod20-b: database-backup
                        # participle ("डेटाबेस बॅकअप
                        # झाला नाही").
                        "बॅकअप",
                        # prod21-b: loan-repaid participle
                        # ("कर्ज फेडले नाही").
                        "फेडले", "फेडला", "फेडली",
                        "band", "revoke", "surrender",
                        "transfer",
                        "exit",
                        "freeze", "badla", "kadhla",
                        "kadhli", "parat",
                        "गेला", "गेली",
                        "गेले", "दिला", "दिली", "दिले",
                        "केला", "केली", "केले", "ठेवला",
                        "अजून"}
                    for _i, _w in enumerate(after[:4]):
                        # A state participle generally
                        # bridges the postposed negation
                        # (prod31-b): "employee fired
                        # nahi" / "licence revoked नाही"
                        # false-oked because only the
                        # enumerated auxiliaries bridged.
                        if _w in _NEG_POSTPOSED and all(
                                a in _aux
                                or _is_state_participle(a)
                                for a in after[:_i]):
                            _negated = True
                            break
        if not exp_negated and _negated:
            continue
        return True
    return False if found else None


def _expect_present(obs, expect: str, prior=None) -> bool:
    if not obs.contains(expect):
        return False
    return _expect_scan(
        _obs_haystack(obs), expect,
        prior=_obs_haystack(prior) if prior is not None
        else "") is not False


_EXPLICIT_FAILURE = _re.compile(
    r"(?i)\b(error|invalid|validation|failed|failure|try again|"
    r"server error|500|422|required field|please correct)\b")


class SubmitGuard:
    """Idempotency guard for consequential form submissions.

    One identical submission (same goal, target, field text and
    page) may take effect once. After a verified success, or after
    an acted-but-unverified submit (it may already have landed), an
    identical re-submit is refused until the result is checked or
    the guard expires. An explicit failure page (validation/500)
    releases the guard so a corrected retry can go through, and
    changed field values are a different key, never blocked."""

    _MAX_ENTRIES = 4096

    def __init__(self, ttl_s: float = 600.0,
                 clock=time.monotonic) -> None:
        # NaN/inf/str/bool TTL would make entries immortal or
        # instantly expired; clamp to a finite sane window.
        if isinstance(ttl_s, bool) or \
                not isinstance(ttl_s, (int, float)) or \
                abs(ttl_s) > 86400000 or \
                not math.isfinite(float(ttl_s)):
            ttl_s = 600.0
        self.ttl_s = max(1.0, min(86400.0, float(ttl_s)))
        self._raw_clock = clock if callable(clock) \
            else time.monotonic
        self._last_now = 0.0
        self._lock = threading.Lock()
        self._entries: dict = {}   # key -> (state, expires_at)

    def _clock(self) -> float:
        try:
            now = float(self._raw_clock())
        except Exception:
            now = self._last_now
        if not math.isfinite(now) or now < 0:
            now = self._last_now
        self._last_now = max(self._last_now, now)
        return self._last_now

    @staticmethod
    def _valid_key(key) -> bool:
        return isinstance(key, str) and 0 < len(key) <= 256

    @staticmethod
    def key_for(goal: str, step, url: str = "") -> str:
        def text(value, cap):
            return value[:cap] if isinstance(value, str) else ""
        raw = "|".join((
            " ".join(text(goal, 20000).lower().split()),
            text(getattr(step, "action", ""), 64),
            " ".join(text(getattr(step, "target", ""), 4000)
                     .lower().split()),
            text(getattr(step, "text", ""), 200000),
            text(url, 4096).split("?")[0]))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def _purge_locked(self) -> None:
        now = self._clock()
        expired = [k for k, (_st, exp) in self._entries.items()
                   if now >= exp]
        for key in expired:
            del self._entries[key]

    def check(self, key: str):
        """(allowed, state). Expired entries are forgotten."""
        if not self._valid_key(key):
            raise ValueError("invalid submit-guard key")
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return True, ""
            state, expires = entry
            if self._clock() >= expires:
                del self._entries[key]
                return True, ""
            return False, state

    def reserve(self, key: str):
        """Atomically claim a submission before acting.

        Check-then-record left a window where two operators
        sharing this guard (different surfaces/locks) both saw
        "allowed" and both submitted. The reservation is the
        in-flight state; record()/release() settle it."""
        if not self._valid_key(key):
            raise ValueError("invalid submit-guard key")
        with self._lock:
            self._purge_locked()
            entry = self._entries.get(key)
            if entry is not None:
                return False, entry[0]
            if len(self._entries) >= self._MAX_ENTRIES:
                return False, "guard_full"
            self._entries[key] = ("in_flight",
                                  self._clock() + self.ttl_s)
            return True, ""

    def release(self, key: str) -> None:
        """Drop an in-flight reservation that never acted."""
        if not self._valid_key(key):
            return
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] == "in_flight":
                del self._entries[key]

    def record(self, key: str, state: str) -> bool:
        if not self._valid_key(key) or state not in (
                "in_flight", "succeeded",
                "submitted_unverified", "failed_explicit"):
            raise ValueError("invalid submit-guard record")
        with self._lock:
            if state == "failed_explicit":
                self._entries.pop(key, None)
                return True
            self._purge_locked()
            if key not in self._entries and \
                    len(self._entries) >= self._MAX_ENTRIES:
                # Never evict a landed submission's guard to
                # record a new one: that re-opens the duplicate
                # the guard exists to refuse. reserve() already
                # refuses when full, so this is direct callers.
                return False
            self._entries[key] = (state,
                                  self._clock() + self.ttl_s)
            return True

    def reset(self, key: str = "") -> None:
        with self._lock:
            if key == "":
                self._entries.clear()
            elif self._valid_key(key):
                self._entries.pop(key, None)
            # Corrupt key resets nothing, never everything.


def _evidence_verdict_ok(result) -> bool:
    """Executor-core EvidenceVerdict gate for confirmed steps."""
    try:
        from friday.human.executor_core import EvidenceVerdict
        return EvidenceVerdict.from_step_result(result).ok is True
    except Exception as exc:  # unknown never confirms
        log.warning("evidence verdict unavailable: %s",
                    type(exc).__name__)
        return False


@dataclass
class StepResult:
    step: RoutineStep
    ok: bool
    evidence: str = ""
    attempts: int = 1
    repaired: bool = False
    timing_ms: float = 0.0   # observe+act+verify wall time
    # Delivery/effect/escalation (Cua Driver MIT mechanism shape,
    # original code): how the action was delivered, whether its
    # effect was confirmed by observation, and what to do next
    # when it was not. Background + unconfirmed never claims done.
    delivery: str = ""       # cdp_dom|uia_pattern|foreground|none
    effect: str = ""         # confirmed|unconfirmed|none
    escalation: str = ""     # ""|foreground|ask
    status: str = ""         # ""|needs_choice|...
    candidates: tuple = ()   # scored grounding candidates on ask

    def to_dict(self) -> dict:
        timing = self.timing_ms
        if isinstance(timing, bool) or \
                not isinstance(timing, (int, float)) or \
                abs(timing) > 3600000 or \
                not math.isfinite(float(timing)):
            timing = 0.0
        candidates = []
        if isinstance(self.candidates, (list, tuple)):
            for cand in self.candidates[:20]:
                if not isinstance(cand, dict):
                    continue
                clean = {}
                for key, value in list(cand.items())[:16]:
                    if not isinstance(key, str) \
                            or len(key) > 64:
                        continue
                    if isinstance(value, str):
                        clean[_redact_cap(key, 64)] = \
                            _redact_cap(value, 500)
                    elif isinstance(value, bool) \
                            or value is None:
                        clean[_redact_cap(key, 64)] = value
                    elif isinstance(value, (int, float)) \
                            and abs(value) <= 10 ** 15 \
                            and math.isfinite(float(value)):
                        clean[_redact_cap(key, 64)] = value
                    elif isinstance(value, (list, tuple)) \
                            and len(value) <= 8 and all(
                            isinstance(v, (int, float))
                            and not isinstance(v, bool)
                            and abs(v) <= 10 ** 15
                            and math.isfinite(float(v))
                            for v in value):
                        # Candidate bounds ride through
                        # serialisation: duplicate labels are
                        # indistinguishable without geometry.
                        clean[_redact_cap(key, 64)] = list(value)
                    elif isinstance(value, dict) \
                            and len(value) <= 16 and all(
                            isinstance(k, str)
                            and len(k) <= 64
                            and (isinstance(v, (str, bool))
                                 or v is None
                                 or (isinstance(
                                     v, (int, float))
                                     and not isinstance(
                                         v, bool)
                                     and abs(v) <= 10 ** 15
                                     and math.isfinite(
                                         float(v))))
                            for k, v in value.items()):
                        # Element state vocabulary (crazy42)
                        # rides through too, bounded/redacted
                        # like every other candidate field.
                        clean[_redact_cap(key, 64)] = {
                            _redact_cap(k, 64):
                            _redact_cap(v, 500)
                            if isinstance(v, str) else v
                            for k, v in value.items()}
                candidates.append(clean)
        return {
            "action": _redact_cap(
                getattr(self.step, "action", ""), 64),
            "target": _redact_cap(
                getattr(self.step, "target", ""), 500),
            # Contradictory outcome never serialises as success:
            # unconfirmed/none effect, an escalation, or a
            # parked/failed status beats a bare ok flag.
            "ok": self.ok is True
            and self.effect == "confirmed"
            and _evidence_verdict_ok(self)
            and not (isinstance(self.escalation, str)
                     and self.escalation.strip())
            and not _failure_evidence_beside_expect(
                self.evidence,
                getattr(self.step, "expect", ""))
            and self.status in ("", "done", "ok", "confirmed"),
            "evidence": _redact_cap(self.evidence, 2000),
            "attempts": _bounded_int(
                self.attempts, default=0, minimum=0,
                maximum=100),
            "repaired": self.repaired is True,
            "timing_ms": round(max(0.0, float(timing)), 1),
            "delivery": _redact_cap(self.delivery, 64),
            "effect": _redact_cap(self.effect, 64),
            "optional": _flag(self.step, "optional"),
            "escalation": _redact_cap(self.escalation, 64),
            "status": _redact_cap(self.status, 64),
            "candidates": candidates}


@dataclass
class TaskResult:
    goal: str
    ok: bool
    steps: List[StepResult] = field(default_factory=list)
    status: str = "done"   # done|denied|needs_approval|killed|failed
    detail: str = ""
    via_routine: bool = False
    final_text: str = ""
    task_id: str = ""          # progress task id, for API callers

    def _honest_ok(self) -> bool:
        """ok only with no contradictory step evidence: a failed
        non-optional step, corrupt step rows, or a truncated
        step list beside ok/done is fabricated success."""
        if self.ok is not True or self.status not in (
                "", "done", "ok") \
                or _failure_evidence(self.detail):
            return False
        if not isinstance(self.steps, (list, tuple)) \
                or len(self.steps) > 500:
            return False
        for step in self.steps:
            if not isinstance(step, StepResult):
                return False
            if _flag(step.step, "optional"):
                continue
            if step.to_dict()["ok"] is not True:
                return False
        # Vacuous completion (zero steps, or only optional steps
        # skipped) is pinned ok: goal already satisfied / no-op.
        # Any non-optional step present must serialise confirmed
        # ok above, so bare-ok steps still cannot fabricate a
        # successful task (suite3 executor audit, win5).
        return True

    def to_dict(self) -> dict:
        steps = self.steps[:500] \
            if isinstance(self.steps, (list, tuple)) else []
        _steps_total = len(self.steps) \
            if isinstance(self.steps, (list, tuple)) else 0
        return {
            "goal": _redact_cap(self.goal, 2000),
            "ok": self._honest_ok(),
            "status": _redact_cap(self.status, 64),
            "detail": _redact_cap(self.detail, 2000),
            "via_routine": self.via_routine is True,
            "steps": [s.to_dict() for s in steps
                      if isinstance(s, StepResult)],
            "steps_total": _steps_total,
            "steps_truncated": _steps_total > len(steps)
            or any(not isinstance(s, StepResult)
                   for s in steps),
            "final_text": _redact_cap(self.final_text, 2000),
            "task_id": _redact_cap(self.task_id, 200)}


class KillSwitch:
    """Stop means stop, across restarts too. With a state
    path, tripping persists a marker file and a fresh instance
    (daemon restart) starts tripped: only an explicit reset
    clears it, durably. A corrupt/unreadable marker fails
    closed as tripped; a symlinked marker is never followed.
    Without a state path it is the plain in-memory switch."""

    def __init__(self, state_path=None) -> None:
        self._event = threading.Event()
        self.last_persist_error = ""
        # Wrong-type marker recovery notice (prod20-a):
        # an explicit trip/reset quarantined a folder/
        # link blocker instead of demanding manual
        # removal; the panel surfaces it as degraded.
        self.last_recovery = ""
        self._state_path = None
        if state_path is not None:
            from pathlib import Path
            try:
                self._state_path = Path(state_path)
            except (TypeError, ValueError):
                self._state_path = None
                self._event.set()  # unknown state: fail closed
        if self._state_path is not None and \
                self._marker_present():
            self._event.set()

    def _marker_present(self) -> bool:
        try:
            self._state_path.lstat()
            return True
        except FileNotFoundError:
            # Absent marker under a folder is clear; a
            # marker path blocked by a non-folder ancestor
            # (profile folder restored as a file) is
            # inaccessible, not clear -- exists() read it
            # as un-killed at boot (prod20-a).
            ancestor = self._state_path.parent
            while True:
                try:
                    ancestor.lstat()
                except FileNotFoundError:
                    if ancestor.parent == ancestor:
                        return True
                    ancestor = ancestor.parent
                    continue
                except OSError:
                    return True
                return not ancestor.is_dir()
        except OSError:
            return True  # unreadable is not clear

    def _recover_marker(self) -> None:
        """Make the marker path writable/removable on an
        explicit trip/reset (prod20-a): quarantine a
        wrong-type parent/marker (folder, FIFO, broken
        or folder-pointing link; contents preserved,
        link target untouched) exactly once, instead of
        staying tripped until manual removal. A link to
        a regular file keeps the refusal: it may be a
        relocated marker, and reset must not delete
        through it. Boot never recovers -- a wrong-type
        marker still fails closed until the explicit
        trip/reset that authorises clearing it."""
        from friday.atomic_io import (
            ensure_state_dir, recover_wrong_type_state_file)
        notes = []
        for blocker, dest in ensure_state_dir(
                self._state_path.parent):
            notes.append(
                f"{blocker.name} was not a folder; "
                + (f"quarantined to {dest.name}"
                   if dest is not None else
                   "unlinked (hardlink keeps the data)"))
        dest = recover_wrong_type_state_file(
            self._state_path)
        if dest is not None:
            notes.append(
                "kill marker was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved)")
        if notes:
            self.last_recovery = "; ".join(notes)

    def trip(self) -> bool:
        """Trip now; True only when also durable. The in-memory
        trip lands first and stands even if persistence fails,
        but the failure is reported, never masked."""
        self._event.set()
        if self._state_path is None:
            return True
        try:
            self._recover_marker()
            if self._state_path.is_symlink():
                raise OSError("kill state path is a symlink")
            from friday.atomic_io import write_text_atomic
            write_text_atomic(self._state_path, "tripped\n")
        except Exception as exc:  # noqa: BLE001
            self.last_persist_error = _exc_note(exc)
            log.warning("kill switch persist failed (%s); "
                        "tripped in memory only",
                        type(exc).__name__)
            return False
        self.last_persist_error = ""
        return True

    def reset(self) -> bool:
        """Explicit un-kill. The durable marker goes first: if
        it cannot be removed the switch stays tripped and the
        failure is reported, so a restart cannot resurrect a
        kill the user was told was cleared (or vice versa)."""
        if self._state_path is not None:
            try:
                self._recover_marker()
                if self._state_path.is_symlink():
                    raise OSError("kill state path is a symlink")
                self._state_path.unlink(missing_ok=True)
            except Exception as exc:  # noqa: BLE001
                self.last_persist_error = _exc_note(exc)
                log.warning("kill switch reset persist failed "
                            "(%s); still tripped",
                            type(exc).__name__)
                return False
        self._event.clear()
        self.last_persist_error = ""
        return True

    @property
    def tripped(self) -> bool:
        if self._event.is_set():
            return True
        # Another instance/process tripped the shared marker.
        return self._state_path is not None and \
            self._marker_present()


class HumanOperator:
    def __init__(self, surface: Surface, gate: ProfileGate, *,
                 routines: Optional[RoutineStore] = None,
                 kill: Optional[KillSwitch] = None,
                 pace_seconds: float = 0.15,
                 sleeper: Callable[[float], None] = time.sleep,
                 on_orb: Optional[Callable[[str], None]] = None,
                 max_attempts: int = 3,
                 lane_router=None, focus_guard=None,
                 background_session=None,
                 submit_guard: Optional[SubmitGuard] = None,
                 submit_ttl_s: float = 600.0,
                 progress=None, cursor=None,
                 unknown_ui_hook=None) -> None:
        self._ctx = threading.local()
        self.surface = surface
        self.gate = gate
        self.routines = routines
        self.kill = kill or KillSwitch()
        # Bounded pacing (poll14): a non-finite pace would make
        # the verify poll budget unbounded and every retry
        # sleep hang/crash; pace=0 (tests) stays immediate.
        from friday.polling import bounded_seconds
        self.pace = bounded_seconds(
            pace_seconds, default=0.15, maximum=2.0)
        self._sleep = sleeper
        self._on_orb = on_orb or (lambda state: None)
        self._active_lock = threading.Lock()
        self._active_runs = 0
        self.max_attempts = _bounded_int(
            max_attempts, default=3, minimum=1, maximum=10)
        # ONE lock per surface across lanes: foreground and
        # background can never drive the same surface at once.
        self._surface_lock = threading.RLock()
        self._foreground = self._surface_lock
        self._background = self._surface_lock
        from friday.human.lanes import LaneRouter
        self.lane_router = lane_router or LaneRouter()
        self.focus_guard = focus_guard
        self.background_session = background_session
        self.submit_guard = submit_guard or SubmitGuard(
            ttl_s=submit_ttl_s)
        # Snapshot reuse: verified after-observation of step N is
        # the before-observation of step N+1 (halves snapshots,
        # the dominant per-step cost vs capture-speed agents).
        self._obs_cache = None
        self.observe_count = 0
        # Previewed bulk-rename plan from this operator's last
        # preview step; confirm dispatches exactly that plan
        # (the surface stash covers preview/confirm split
        # across runs). Never a plan a step spec asserted.
        self._bulk_rename_plan = None
        self._empty_cleanup_plan = None
        # Virtual cursor + task progress (friday.overlay).  Optional
        # and failure-isolated: UI trouble never breaks execution.
        self.progress = progress
        self.cursor = cursor
        # Unknown-UI research hook (docs propose, live screen
        # decides); None = refuse/ask as before.
        self.unknown_ui_hook = unknown_ui_hook
        # Typed diagnostics for best-effort plumbing whose
        # failure must never read as clean/idle/verified.
        self.last_progress_error = ""
        self.last_cursor_error = ""
        self.last_cancel_check_error = ""
        self.last_observe_error = ""
        self.last_dialog_recovery_error = ""
        self.last_vision_ground_error = ""
        self.last_routine_error = ""

    # Observation cache is per-thread: transport-only runs skip
    # the surface lock by design and must not clear/consume the
    # GUI task's cached observation (or vice versa).
    @property
    def _obs_cache(self):
        return getattr(self._ctx, "obs_cache", None)

    @_obs_cache.setter
    def _obs_cache(self, value) -> None:
        self._ctx.obs_cache = value

    def _orb(self, state: str) -> None:
        """Orb is UI plumbing: its failure never masks a result,
        and a finishing transport run must not declare idle
        while another run is still acting."""
        if state == "idle":
            with self._active_lock:
                if self._active_runs > 0:
                    return
        try:
            self._on_orb(state)
        except Exception as exc:
            self.last_cursor_error = (
                "orb update failed: " + _exc_note(exc))

    @staticmethod
    def _bounded_cursor_wait_ms(raw) -> float:
        if isinstance(raw, bool) or \
                not isinstance(raw, (int, float)) or \
                abs(raw) > 3600000 or \
                not math.isfinite(float(raw)):
            return 0.0
        return max(0.0, min(5000.0, float(raw)))

    # -- progress / cursor plumbing --------------------------------------
    def _emit(self, method: str, *args, **kwargs) -> None:
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return
        try:
            getattr(tracker, method)(task_id, *args, **kwargs)
        except Exception as exc:
            # A dropped progress event can leave a card
            # claiming running/done it never reached.
            self.last_progress_error = (
                f"progress {method} failed: "
                + _exc_note(exc))
            log.warning("%s", self.last_progress_error)

    def _cursor_anchor(self, obs):
        """Real on-screen anchor for a foreground desktop step
        with no resolved element (open app, press key, type into
        the focused editor, write a file): the centre of the
        foreground window when observation knows it.  Without this every
        desktop-routine step emitted a cursor intent with no
        target, the virtual cursor was never shown, and progress
        events carried no visible phase/label (text20 smoke:
        phases=[] labels=[] despite progress cards).

        Honesty bounds: foreground lane only (background work
        never invents a journey across the user's screen), never
        for a hidden/minimised window.  File steps bypass this
        entirely: real editor window or no journey."""
        if getattr(self._ctx, "lane", "foreground") != "foreground":
            return None
        try:
            from friday.overlay.geometry import Rect
            geo = getattr(obs, "geometry", None) or {}
            # Explicitly hidden/minimised blocks.  Missing
            # page_visible is the evidence-action empty
            # observation (desktop open/write skip the UIA
            # snapshot): it must fall through to the real
            # foreground-window / monitor status anchor below,
            # not silently suppress every moving intent.
            # Browser geometry normalises unknown to False,
            # so hidden pages still block here.
            if geo.get("page_visible") is False or \
                    geo.get("window_minimized") is True:
                return None
            window = geo.get("window_rect_screen") \
                if geo.get("page_visible") is True else None
            if window:
                rect = Rect.from_seq(window)
                if rect.w > 0 and rect.h > 0:
                    return Rect(rect.center[0] - 24,
                                rect.center[1] - 24, 48, 48)
            # No observed window: ask the surface for the real
            # foreground window first.
            rect = self._rect_from_surface(
                "foreground_window_rect")
            if rect is not None:
                return Rect(rect.center[0] - 24,
                            rect.center[1] - 24, 48, 48)
            # Last resort for open/key/focused-type status only:
            # primary-monitor centre, so a fast routine whose
            # surface recorded no window rect still shows its
            # phase/label.  Deterministic file steps never come
            # through here -- they anchor at the real editor
            # window or honestly not at all (no fake 960,540).
            monitors = getattr(getattr(self, "cursor", None),
                               "monitors", None) or []
            if monitors:
                primary = next(
                    (m for m in monitors
                     if getattr(m, "primary", False)), monitors[0])
                rect = primary.rect
                return Rect(rect.center[0] - 24,
                            rect.center[1] - 24, 48, 48)
        except Exception as exc:
            self.last_cursor_error = (
                "cursor anchor lookup failed: "
                + _exc_note(exc))
            return None
        return None

    def _rect_from_surface(self, method: str, *args):
        """Rect from a surface lookup (surface or its desktop
        hand), normalised, or None.  Accepts Rect/(x,y,w,h)/dict."""
        for obj in (self.surface,
                    getattr(self.surface, "desktop", None)):
            fn = getattr(obj, method, None) if obj is not None \
                else None
            if fn is None:
                continue
            try:
                raw = fn(*args)
            except Exception as exc:
                self.last_cursor_error = (
                    f"surface rect lookup {method} failed: "
                    + _exc_note(exc))
                continue
            rect = self._normalise_rect(raw)
            if rect is not None:
                return rect
        return None

    @staticmethod
    def _normalise_rect(raw):
        if raw is None:
            return None
        try:
            from friday.overlay.geometry import Rect
            if isinstance(raw, Rect):
                rect = raw
            elif isinstance(raw, dict):
                rect = Rect(float(raw["x"]), float(raw["y"]),
                            float(raw["w"]), float(raw["h"]))
            else:
                rect = Rect.from_seq(raw)
        except Exception as exc:
            log.debug("rect normalise failed: %s",
                      _exc_note(exc))
            return None
        if rect.w <= 0 or rect.h <= 0 or rect.x <= -30000 \
                or rect.y <= -30000:
            return None
        return rect

    def _file_window_rect(self, step):
        """Rect of the editor window this file step lands in:
        the window already showing the file, else the real
        editor window it will open in (foreground editor with
        its existing tabs).  Anchoring only after the step
        meant first_cursor waited for write+open+modal
        recovery; the editor rect is known before acting and
        is truthful, never a fabricated centre."""
        target = str(getattr(step, "target", "") or "")
        name = target.replace("\\", "/").rstrip("/").rsplit(
            "/", 1)[-1]
        if not name:
            return None
        rect = self._rect_from_surface(
            "window_rect_for_title", name)
        if rect is not None:
            return rect
        return self._rect_from_surface(
            "editor_window_rect", name)

    def _step_label(self, step) -> str:
        """Progress/cursor label for a step, resolved against
        the attached surface: an open step names what will
        actually open under the profile's preferred apps (an
        Explorer task with apps.file_manager=RustyFiles labels
        "Opening RustyFiles", never the stale planner token),
        and known launch ids canonicalise (calc -> Calculator).
        Falls back to the generic label when the surface cannot
        resolve (fakes, browser-only)."""
        from friday.overlay.privacy import step_label
        display = ""
        if step.action == "open":
            resolver = getattr(self.surface, "display_name_for",
                               None)
            if resolver is not None:
                try:
                    display = resolver(
                        step.target,
                        getattr(step, "text", "") or "")
                except Exception as exc:
                    display = ""
                    self.last_cursor_error = (
                        "step label resolution failed: "
                        + _exc_note(exc))
        return step_label(
            step.action, step.target,
            typed_chars=len(step.text or "")
            if step.action == "type" else None,
            display_target=display)

    def _cursor_to(self, step, element, obs, phase: str) -> None:
        """Point the virtual cursor at the resolved target and let
        it travel before the action lands.  Desktop steps with no
        element target (open/key/focused type) anchor at the
        foreground window with the step's phase and label, so
        the cursor is actually shown during desktop routines;
        file steps anchor at the real editor window, or dock
        as labelled status on the progress card until it
        appears.  A stale/moved element or
        a background/hidden surface = progress only, with the
        reason recorded; the action itself is never blocked by
        the UI."""
        cursor = getattr(self, "cursor", None)
        task_id = getattr(self._ctx, "task_id", "")
        lane = getattr(self._ctx, "lane", "foreground")
        delivery = "foreground" if lane == "foreground" \
            else "background"
        if cursor is None:
            return
        try:
            from friday.overlay.geometry import (
                geometry_from_observation)
            geometry = geometry_from_observation(
                getattr(element, "bounds", None), obs) \
                if element is not None else None
            if geometry is not None:
                geometry.layout_hash = obs.layout_hash
                intent = cursor.intent_for_geometry(
                    task_id, phase, geometry, action=step.action,
                    target=step.target,
                    label=self._step_label(step), delivery=delivery,
                    fast=bool(getattr(self._ctx, "via_routine",
                                      False)),
                    current_layout_hash=obs.layout_hash)
                self._emit("cursor_intent", intent.summary())
                wait_ms = self._bounded_cursor_wait_ms(
                    cursor.arrival_wait_ms()) \
                    if getattr(intent, "visible", False) is True else 0.0
                if wait_ms > 0:
                    self._sleep(wait_ms / 1000.0)
                return
            anchor_delivery = delivery
            anchor_reason = ""
            if element is not None:
                anchor = None
            elif step.action in ("write_file",
                                 "close_reopen_file"):
                # Deterministic file step: point at the editor
                # window already showing this file (or a generic
                # untitled editor) when there is one.  When no
                # such editor is visible yet (or the only editor
                # shows another document, which must never be
                # pointed at), dock the labelled status cursor
                # on JARVIS's own progress card immediately, so
                # first cursor/label never wait for the whole
                # routine (smoke: first cursor at 25.68s, label
                # Problem) -- without inventing a journey to the
                # screen centre or claiming to type into a
                # document that is not on screen.  The post-step
                # anchor moves it to the real editor window.
                anchor = self._file_window_rect(step)
                if anchor is None:
                    # Post-step: the after-observation may
                    # already show the editor window for this
                    # exact file; anchor at its real rect.
                    _name = str(step.target or "").replace(
                        "\\", "/").rstrip("/").rsplit(
                            "/", 1)[-1].lower()
                    _geo = getattr(obs, "geometry", None) or {}
                    _title = (getattr(obs, "title", "") or "")
                    if _name and filename_in_text(
                            _name, _title) and \
                            _geo.get("window_minimized") \
                            is not True and _geo.get(
                                "page_visible") is not False:
                        _win = _geo.get("window_rect_screen")
                        if _win:
                            from friday.overlay.geometry \
                                import Rect as _Rect
                            _r = _Rect.from_seq(_win)
                            if _r.w > 0 and _r.h > 0:
                                anchor = _Rect(
                                    _r.center[0] - 24,
                                    _r.center[1] - 24, 48, 48)
                if anchor is None:
                    anchor = self._status_anchor()
                    if anchor is not None:
                        anchor_delivery = "none"
                        anchor_reason = (
                            "editor window not visible yet; "
                            "status docked on progress card, "
                            "not pointing at a document")
            else:
                anchor = self._cursor_anchor(obs)
            if anchor is not None:
                intent = cursor.intent(
                    task_id, phase, anchor,
                    label=self._step_label(step),
                    delivery=anchor_delivery,
                    fast=bool(getattr(self._ctx, "via_routine",
                                      False)))
                if anchor_reason:
                    intent.reason = anchor_reason
                self._emit("cursor_intent", intent.summary())
                # Status anchor, not a click target: let the
                # cursor start travelling visibly without taxing
                # every desktop step the full arrival wait (the
                # launch/write itself gives it time to arrive).
                if getattr(intent, "visible", False) is True:
                    wait_ms = min(self._bounded_cursor_wait_ms(
                        cursor.arrival_wait_ms()), 120.0)
                    if wait_ms > 0:
                        self._sleep(wait_ms / 1000.0)
                return
            intent = cursor.intent_for_geometry(
                task_id, phase, None, action=step.action,
                target=step.target, label=self._step_label(step),
                delivery=delivery,
                fast=getattr(self._ctx, "via_routine", False) is True,
                current_layout_hash=getattr(obs, "layout_hash", ""))
            self._emit("cursor_intent", intent.summary())
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _status_anchor(self):
        """Status dock on JARVIS's own progress card (foreground
        lane only): the bottom-right corner of the primary
        monitor's work area, where the progress card renders.
        A labelled working indicator, never a click/type claim,
        never a pointer at an unrelated window's content, and
        never a fabricated journey to the screen centre.  The
        inset scales down on small work areas so the dock stays
        inside the work area and off its centre."""
        if getattr(self._ctx, "lane", "foreground") != "foreground":
            return None
        try:
            from friday.overlay.geometry import Rect
            monitors = getattr(getattr(self, "cursor", None),
                               "monitors", None) or []
            if not monitors:
                return None
            primary = next(
                (m for m in monitors
                 if getattr(m, "primary", False)), monitors[0])
            rect = getattr(primary, "work_rect", None) \
                or primary.rect
            if rect.w <= 0 or rect.h <= 0:
                return None
            inset_x = min(48.0, rect.w / 3.0)
            inset_y = min(48.0, rect.h / 3.0)
            size = min(48.0, 2.0 * inset_x, 2.0 * inset_y)
            return Rect(rect.right - inset_x - size / 2.0,
                        rect.bottom - inset_y - size / 2.0,
                        size, size)
        except Exception as exc:
            self.last_cursor_error = (
                "status anchor lookup failed: "
                + _exc_note(exc))
            return None

    def _is_status_anchor(self, anchor) -> bool:
        """True when ``anchor`` is the progress-card dock, so a
        status intent there is labelled as status (delivery
        none + reason), not as pointing at a document."""
        dock = self._status_anchor()
        if dock is None or anchor is None:
            return False
        try:
            return all(abs(float(a) - float(b)) < 0.01
                       for a, b in zip(
                           (anchor.x, anchor.y,
                            anchor.w, anchor.h),
                           (dock.x, dock.y, dock.w, dock.h)))
        except Exception as exc:
            self.last_cursor_error = (
                "status anchor compare failed: "
                + _exc_note(exc))
            return False

    def _cursor_status(self, phase: str, label: str,
                       obs=None) -> None:
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        try:
            # If the cursor is already shown, a status phase just
            # changes its glyph/label in place.  If it was never
            # shown (media/volume/wait/success after desktop
            # steps), anchor it so the phase is actually visible
            # instead of another invisible intent.
            try:
                shown = cursor.status().get("visible") is True
            except Exception as exc:
                shown = False
                self.last_cursor_error = (
                    "cursor status read failed: "
                    + _exc_note(exc))
            anchor = None
            if getattr(self._ctx, "step_action", "") in (
                    "write_file", "close_reopen_file"):
                # File-step status anchors at the editor window
                # showing this exact file, else the cursor's
                # existing highlight, else the labelled status
                # anchor -- never at a foreground window that
                # may show an unrelated private document, and
                # never invisible (terminal Problem/Done must
                # render overlay frames).
                anchor = self._surface_target_rect(
                    SimpleNamespace(
                        action=self._ctx.step_action,
                        target=getattr(self._ctx,
                                       "step_target", "")))
                if anchor is None and shown:
                    anchor = getattr(cursor, "highlight", None)
                if anchor is None:
                    anchor = self._status_anchor()
            elif shown:
                # Carry the current target/position so the status
                # intent itself is visible (phase/label in
                # progress events), not only the overlay frame.
                anchor = getattr(cursor, "highlight", None)
                if anchor is None and \
                        getattr(cursor, "position", None):
                    from friday.overlay.geometry import Rect
                    x, y = cursor.position
                    anchor = Rect(x - 24, y - 24, 48, 48)
                if anchor is None:
                    anchor = self._surface_target_rect() \
                        or self._cursor_anchor(obs)
            else:
                anchor = self._surface_target_rect() \
                    or self._cursor_anchor(obs)
            lane = getattr(self._ctx, "lane", "foreground")
            docked = anchor is not None and \
                getattr(self._ctx, "step_action", "") in (
                    "write_file", "close_reopen_file") and \
                self._is_status_anchor(anchor)
            intent = cursor.intent(
                getattr(self._ctx, "task_id", ""), phase, anchor,
                label=label,
                delivery="none" if docked or anchor is None
                else ("foreground" if lane == "foreground"
                      else "background"))
            if docked:
                intent.reason = (
                    "editor window not visible; status docked "
                    "on progress card, not pointing at a "
                    "document")
            self._emit("cursor_intent", intent.summary())
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _surface_target_rect(self, step=None):
        """Rect of the window the surface just produced, or None.

        Primary source is the rect the surface recorded for the
        window it produced.  When that recording missed (UIA
        wrapper without a rect, enumeration hiccup), fall back to
        looking the real window up again: by file name for file
        steps, else the foreground window the step just brought
        forward.  Still never a fabricated centre."""
        if step is not None and step.action in (
                "write_file", "close_reopen_file"):
            # The editor window showing this exact file beats a
            # recorded rect that may belong to an earlier window.
            # A recorded rect is only used when its recorded
            # title names this file; the foreground-window
            # fallback is never used for file steps (it may be
            # an unrelated private document).
            rect = self._file_window_rect(step)
            if rect is not None:
                return rect
            name = str(step.target or "").replace(
                "\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
            for obj in (self.surface,
                        getattr(self.surface, "desktop", None)):
                if obj is None:
                    continue
                title = str(getattr(obj, "last_target_title", "")
                            or "").lower()
                if name and filename_in_text(name, title):
                    rect = self._normalise_rect(
                        getattr(obj, "last_target_rect", None))
                    if rect is not None:
                        return rect
            return self._observed_window_rect(step)
        raw = getattr(self.surface, "last_target_rect", None)
        if raw is None:
            desktop = getattr(self.surface, "desktop", None)
            raw = getattr(desktop, "last_target_rect", None) \
                if desktop is not None else None
        rect = self._normalise_rect(raw)
        if rect is not None:
            return rect
        rect = self._rect_from_surface("foreground_window_rect")
        if rect is not None:
            return rect
        # Last truthful source: a fresh observation whose title
        # proves it is the window this step produced (editor
        # showing the file / app just opened), carrying its real
        # window rect in geometry.  Only on rect-lookup miss, so
        # the common path never pays an observation; never a
        # fabricated centre, and a title mismatch anchors
        # nothing (honest progress-only, as before).
        if step is not None and step.action in (
                "open", "write_file", "close_reopen_file"):
            cached = getattr(self._ctx, "anchored_rect", None)
            if cached and cached[0] == (step.action,
                                        step.target):
                return cached[1]
            rect = self._observed_window_rect(step)
            if rect is not None:
                self._ctx.anchored_rect = (
                    (step.action, step.target), rect)
                return rect
        return None

    def _observed_window_rect(self, step):
        """Window rect from one fresh observation, only when its
        title matches what the step produced."""
        observe = getattr(self.surface, "observe", None)
        if not callable(observe):
            return None
        if step.action in ("write_file", "close_reopen_file"):
            needle = str(step.target or "").replace(
                "\\", "/").rstrip("/").rsplit("/", 1)[-1]
        else:
            needle = str(getattr(step, "expect", "") or "")
        if not needle:
            return None
        try:
            obs = observe()
        except Exception as exc:
            if self._is_cancelled_exc(exc):
                raise
            self.last_observe_error = (
                "observed window rect read failed: "
                + _exc_note(exc))
            return None
        title = str(getattr(obs, "title", "") or "")
        if not filename_in_text(needle, title):
            return None
        geo = getattr(obs, "geometry", None) or {}
        if geo.get("page_visible") is False or \
                geo.get("window_minimized") is True:
            return None
        return self._normalise_rect(
            geo.get("window_rect_screen"))

    def _cursor_anchored_result(self, step) -> None:
        """After a deterministic desktop/file step succeeds, point
        the virtual cursor at the window that actually resulted
        (opened app, editor showing the file) with the step's
        label.  This is the truthful anchor -- not a generic
        screen-centre journey -- and it is visible even when
        monitor enumeration failed, because the rect came from
        the real window.  Never moves the real pointer."""
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        if getattr(self._ctx, "lane", "foreground") != "foreground":
            return
        # Only window-producing actions: media/volume produce
        # no window, so a rect here could be stale from an
        # earlier app and would be an untruthful anchor.
        if step.action not in ("open", "write_file",
                               "close_reopen_file"):
            return
        phase = {"write_file": "type",
                 "close_reopen_file": "click"}.get(
                     step.action, "hover")
        rect = self._surface_target_rect(step)
        if rect is None:
            # No resulting window to point at: if the pre-step
            # status intent (docked on the progress card) is
            # already showing this exact phase+label, a second
            # identical phase is a genuine duplicate, not new
            # evidence.  With a real rect this stays the
            # intentional dock -> editor move and always emits.
            try:
                shown = cursor.status()
            except Exception as exc:
                shown = {}
                self.last_cursor_error = (
                    "cursor status read failed: "
                    + _exc_note(exc))
            if shown.get("visible") is True \
                    and shown.get("phase") == phase \
                    and shown.get("label") == \
                    self._step_label(step):
                return
        try:
            intent = cursor.intent(
                getattr(self._ctx, "task_id", ""), phase, rect,
                label=self._step_label(step),
                delivery="foreground" if rect is not None
                else "none",
                fast=getattr(self._ctx, "via_routine", False) is True)
            if rect is None:
                # Observable honesty: the phase/label still land
                # in progress events with the reason, instead of
                # silently emitting nothing (phases=[] smoke).
                intent.reason = (
                    "resulting window rect unknown; "
                    "progress only")
            self._emit("cursor_intent", intent.summary())
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _cursor_scroll(self, step, obs) -> None:
        """Scroll points at the visible window centre when known;
        otherwise progress only.  Never a fake element target."""
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        try:
            from friday.overlay.geometry import Rect
            geo = getattr(obs, "geometry", None) or {}
            window = geo.get("window_rect_screen")
            if window and geo.get("page_visible") is not False and \
                    geo.get("window_minimized") is not True:
                rect = Rect.from_seq(window)
                centre = Rect(rect.center[0] - 60,
                              rect.center[1] - 40, 120, 80)
                intent = cursor.intent(
                    getattr(self._ctx, "task_id", ""), "scroll",
                    centre, label=self._step_label(step),
                    delivery="foreground"
                    if getattr(self._ctx, "lane", "") == "foreground"
                    else "background")
            else:
                intent = cursor.intent(
                    getattr(self._ctx, "task_id", ""), "scroll",
                    None, label="Scrolling", delivery="none")
                intent.reason = ("window position unknown; "
                                 "progress only")
            self._emit("cursor_intent", intent.summary())
            if getattr(intent, "visible", False) is True:
                wait_ms = self._bounded_cursor_wait_ms(
                    cursor.arrival_wait_ms())
                if wait_ms > 0:
                    self._sleep(wait_ms / 1000.0)
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _install_cancel_check(self, step=None) -> None:
        """Bind the surface's in-routine cancel predicate to
        this task, so a long surface routine (dialog scan, tab
        close, open poll) stops within seconds of a cancel
        instead of only between steps.  Bound to the exact
        task id captured now: a queued task installing its own
        check later must not cancel this one, and this task's
        check must not read the queued task's flags.

        Transport-only steps (pause/volume/brightness) run
        concurrently with a GUI task by design and must never
        install: overwriting the GUI task's predicate would
        make its routine read the pause task's flags."""
        if step is not None and step.action in (
                "media", "volume", "brightness") and \
                step.target != "spotify_search_play":
            return
        setter = getattr(self.surface, "set_cancel_check", None)
        if not callable(setter):
            return
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")

        def _cancelled(tid=task_id, tracker=tracker):
            if kill_switch_blocked(self.kill):
                return True
            if tracker is None or not tid:
                return False
            try:
                flags = tracker.control_flags(tid)
                return isinstance(flags, dict) \
                    and flags.get("cancel") is True
            except Exception as exc:
                # Unknown cancel state is not "not
                # cancelled": stop the routine.
                self.last_cancel_check_error = (
                    "cancel flag read failed: "
                    + _exc_note(exc))
                return True
        try:
            setter(_cancelled)
        except Exception as exc:
            # Proceeding without an in-routine cancel
            # predicate means stop may not stop a long
            # routine.  Refuse the step instead.
            self.last_cancel_check_error = (
                "cancel check install failed: "
                + _exc_note(exc))
            err = RuntimeError(self.last_cancel_check_error)
            err.retryable = False
            raise err from exc
        self.last_cancel_check_error = ""

    @staticmethod
    def _is_cancelled_exc(exc) -> bool:
        return getattr(exc, "cancelled", False) is True

    def _control_check(self) -> str:
        """Cooperative pause/cancel between steps.  Returns
        'run' or 'cancel'."""
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return "run"
        while True:
            if kill_switch_blocked(self.kill):
                return "cancel"
            try:
                flags = tracker.control_flags(task_id)
            except Exception as exc:
                self.last_cancel_check_error = (
                    "control flag read failed: "
                    + _exc_note(exc))
                return "cancel"
            if not isinstance(flags, dict):
                self.last_cancel_check_error = (
                    "control flags malformed; stopping")
                return "cancel"
            if flags.get("cancel") is True:
                return "cancel"
            if flags.get("pause") is not True:
                return "run"
            try:
                tracker.mark_paused(task_id)
            except Exception as exc:
                self.last_progress_error = (
                    "mark paused failed: " + _exc_note(exc))
            self._sleep(0.05)

    # -- public -----------------------------------------------------------
    def run(self, goal: str, toggle: str,
            steps: Optional[List[RoutineStep]] = None, *,
            lane: str = "foreground",
            replan: Optional[Callable[[str, Observation],
                                       List[RoutineStep]]] = None,
            task_id: str = "", agent: str = "JARVIS",
            preapproved: bool = False
            ) -> TaskResult:
        """Run a goal. Learned routine first (verified replay); explicit
        steps next; replan callback supplies steps for novel goals.

        ``preapproved`` is the exact-approval path: the user just
        approved this goal in the inbox, so the toggle gate that
        asked for that approval must not ask again (the kill
        switch and payment floor still apply unless the approval
        was for the payment toggle itself).

        This method never raises for execution failures: any
        exception becomes a failed TaskResult with a terminal
        progress event and a logged traceback.  Callers (panel
        command API) must never see a bare 500 for a desktop
        hiccup."""
        if lane not in ("foreground", "background"):
            return TaskResult(goal, False, status="denied",
                              detail="unknown lane refused")
        if not isinstance(goal, str) or not goal.strip() \
                or len(goal) > 20000:
            return TaskResult(str(goal or ""), False,
                              status="denied",
                              detail="empty goal refused; nothing "
                                     "was executed")
        if not isinstance(toggle, str) or not toggle.strip() \
                or len(toggle) > 128:
            return TaskResult(goal, False, status="denied",
                              detail="unknown toggle refused")
        steps, steps_error = _validate_steps(steps)
        if steps_error:
            return TaskResult(goal, False, status="denied",
                              detail=steps_error)
        # Only a real True is an exact approval: "false"/1 must
        # never release the hard floor.
        preapproved = preapproved is True
        task_id = task_id[:200] \
            if isinstance(task_id, str) else ""
        agent = agent[:128] if isinstance(agent, str) \
            and agent else "JARVIS"
        _saved_ctx = {name: getattr(self._ctx, name, None)
                      for name in ("task_id", "lane", "depth",
                                   "via_routine", "preapproved",
                                   "toggle", "step_index",
                                   "step_action", "step_target",
                                   "replans_used", "steps_used")}
        with self._active_lock:
            self._active_runs += 1
        _result = None
        try:
            _result = self._run_outer(
                goal, toggle, steps, lane=lane, replan=replan,
                task_id=task_id, agent=agent,
                preapproved=preapproved)
            return _result
        finally:
            with self._active_lock:
                self._active_runs = max(0, self._active_runs - 1)
            # A nested run (replan callback) must not leave its
            # lane/preapproval/task bound to the outer task.
            for _name, _value in _saved_ctx.items():
                setattr(self._ctx, _name, _value)
            if _result is None or _result.status not in (
                    "needs_approval", "needs_choice"):
                self._orb("idle")

    def _run_outer(self, goal, toggle, steps, *, lane, replan,
                   task_id, agent, preapproved) -> TaskResult:
        self._ctx.task_id = task_id
        self._ctx.repair_replans = 0
        self._ctx.post_read_replan_done = False
        self._ctx.lane = lane
        self._ctx.depth = 0
        self._ctx.via_routine = False
        self._ctx.preapproved = preapproved
        self._ctx.toggle = toggle
        # Per-run budgets (crazy147): replans and total executed
        # steps (including repair tails) are bounded across the
        # whole run, not per plan fragment.
        self._ctx.replans_used = 0
        self._ctx.steps_used = 0
        if getattr(self, "progress", None) is not None:
            try:
                _created = self.progress.create_task(
                    goal, task_id=task_id, lane=lane, agent=agent,
                    kind="operator")
                # A card the caller already created (pause/
                # cancel may already be requested on it) keeps
                # its identity even when create_task declines
                # to re-create it under a differing goal text:
                # orphaning the id would orphan the controls
                # and the first step would run through a pause.
                self._ctx.task_id = _created or task_id
                # Visible immediately, before gate/lock/planning:
                # a queued card with no detail reads as nothing
                # happening on the first poll.
                card = self.progress.get(self._ctx.task_id)
                if card and card.get("state") == "queued":
                    self._emit("note", "Working on it",
                               state="planning")
            except Exception as exc:
                self.last_progress_error = (
                    "progress task creation failed: "
                    + _exc_note(exc))
                log.warning("%s", self.last_progress_error)
        try:
            result = self._run_gated(
                goal, toggle, steps, lane=lane, replan=replan,
                preapproved=preapproved)
        except Exception as exc:
            log.exception("operator run failed for goal %r",
                          _goal_log(goal))
            result = TaskResult(
                goal, False, status="failed",
                detail=_exc_note(exc))
            result = self._kill_wins(goal, result)
            self._finish_progress(result)
            self._orb("error")
        # Backstop for every return path: a kill that landed
        # while the run finished wins over its result.
        result = self._kill_wins(goal, result)
        self._ensure_terminal_progress(result)
        result.task_id = getattr(self._ctx, "task_id", "") or ""
        return result

    def _ensure_terminal_progress(self, result: TaskResult) -> None:
        """Lifecycle guarantee: when run() returns, its progress
        card is terminal (done/error/denied/killed/unverified)
        or honestly parked (waiting_approval/blocked for a
        human).  Any return path that forgot to finish the card
        -- gate early-returns, repair tails, future paths -- is
        finished here from the result, so a card can never sit
        "running 0/1" after the work is over and mask later
        tasks.  Terminal states are sticky in the tracker, so
        this is a no-op on already-finished cards."""
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return
        if result.status in ("needs_approval", "needs_choice"):
            return  # parked on a human, by design
        try:
            card = tracker.get(task_id)
        except Exception as exc:
            # A failed read is not a missing card: recreating
            # could duplicate/reset a live card.  Record and
            # still try to finish it terminal below.
            self.last_progress_error = (
                "progress card read failed: "
                + _exc_note(exc))
            card = {"state": "unknown"}
        if card is None:
            # Card creation failed earlier: recreate under the
            # same id so the outcome is still recorded terminal.
            try:
                tracker.create_task(result.goal, task_id=task_id,
                                    kind="operator")
            except Exception as exc:
                self.last_progress_error = (
                    "progress card recreation failed: "
                    + _exc_note(exc))
                log.warning("%s", self.last_progress_error)
                return
            try:
                card = tracker.get(task_id)
            except Exception as exc:
                self.last_progress_error = (
                    "progress card re-read failed: "
                    + _exc_note(exc))
                return
            if card is None:
                self.last_progress_error = (
                    "progress card still missing after "
                    "recreation")
                return
        if card.get("state") in ("done", "error", "denied",
                                 "killed", "interrupted",
                                 "unverified"):
            return
        self._finish_progress(result)

    def _surface_slot(self, steps):
        """Context manager for the one-actor surface lock.

        Yields False when the task was cancelled/killed while
        queued: the old bare ``with lock`` queued unboundedly
        behind a stuck task, ignored cancel until it finally
        acquired, and blocked even a cleanup pause command
        behind the very task it was meant to stop.  Pause while
        queued holds the task out of the lock until resumed.

        Transport-only runs (media pause/play/next, volume,
        brightness -- OS endpoint/GSMTC actions, not GUI work)
        skip the lock entirely so pause/volume stay responsive
        while a GUI task runs; Spotify search-and-play drives
        the GUI and still takes the lock."""
        import contextlib

        transport_only = bool(steps) and all(
            step.action in ("media", "volume", "brightness")
            and step.target != "spotify_search_play"
            for step in steps)

        @contextlib.contextmanager
        def slot():
            if transport_only:
                yield True
                return
            tracker = getattr(self, "progress", None)
            task_id = getattr(self._ctx, "task_id", "")
            _queued_noted = False
            while True:
                if kill_switch_blocked(self.kill):
                    yield False
                    return
                try:
                    flags = tracker.control_flags(task_id) \
                        if tracker is not None and task_id \
                        else {}
                except Exception as exc:
                    self.last_cancel_check_error = (
                        "queued control flag read failed: "
                        + _exc_note(exc))
                    yield False
                    return
                if not isinstance(flags, dict) or \
                        flags.get("cancel") is True:
                    yield False
                    return
                if flags.get("pause") is True:
                    try:
                        tracker.mark_paused(task_id)
                    except Exception as exc:
                        self.last_progress_error = (
                            "mark paused failed: "
                            + _exc_note(exc))
                    self._sleep(0.05)
                    continue
                if self._surface_lock.acquire(timeout=0.1):
                    break
                if not _queued_noted:
                    # Concurrent work is visible work: the
                    # second task's card says queued behind
                    # the first, not planning forever.
                    _queued_noted = True
                    self._emit(
                        "note", "Queued behind another task",
                        state="queued")
            try:
                yield True
            finally:
                # Drop this task's cancel predicate with the
                # lock: a stale binding would let a finished
                # task's flags cancel later direct surface work.
                setter = getattr(
                    self.surface, "set_cancel_check", None)
                if callable(setter):
                    try:
                        setter(None)
                    except Exception as exc:
                        # Stale predicate: a finished task's
                        # flags could cancel later work.
                        self.last_cancel_check_error = (
                            "cancel check clear failed: "
                            + _exc_note(exc))
                        log.warning(
                            "%s",
                            self.last_cancel_check_error)
                self._surface_lock.release()
        return slot()

    def _kill_wins(self, goal, result: TaskResult) -> TaskResult:
        """Terminal killed state wins over a result that finished
        after the kill landed (final step verified, then kill):
        never report done/denied/waiting for a killed run."""
        if kill_switch_blocked(self.kill) and result.status != "killed":
            return TaskResult(
                goal, False, list(result.steps or []),
                status="killed", detail="kill switch tripped",
                via_routine=result.via_routine,
                final_text=result.final_text,
                task_id=result.task_id)
        return result

    def _run_gated(self, goal, toggle, steps, *, lane, replan,
                   preapproved=False) -> TaskResult:
        preapproved = preapproved is True
        if kill_switch_blocked(self.kill):
            result = TaskResult(goal, False, status="killed",
                                detail="kill switch tripped")
            self._finish_progress(result)
            return result
        decision = self.gate.check(toggle, f"operator:{goal}")
        if preapproved and _gate_needs(decision):
            decision = type(decision)(
                True, False, getattr(decision, 'notify', False) is True,
                "exact approval granted in inbox", toggle)
        if not _gate_allowed(decision):
            if kill_switch_blocked(self.kill):
                result = TaskResult(
                    goal, False, status="killed",
                    detail="kill switch tripped")
                self._finish_progress(result)
                return result
            status = ("needs_approval" if _gate_needs(decision)
                      else "denied")
            self._orb("waiting" if _gate_needs(decision) else "idle")
            if _gate_needs(decision):
                self._emit("waiting_approval",
                           detail=_gate_reason(decision))
                self._cursor_status("approval", "Needs you")
            else:
                self._emit("task_error", error=_gate_reason(decision),
                           state="denied")
            return TaskResult(goal, False, status=status,
                              detail=_gate_reason(decision))
        # Consequential goal/step gate independent of caller toggle.
        _gate_steps = list(steps or [])
        if steps is None and self.routines is not None:
            # A learned routine is steps too: replaying a checkout
            # routine must hit the same payment gate as spelling
            # the steps out.
            _routine = self.routines.get(goal)
            if _routine is not None:
                _gate_steps = list(_routine.steps)
        # Typed content is private and is not a label: gate on
        # action/target only, never send step.text to the gate.
        _steps_text = " ".join(
            f"{st.action} {st.target}" for st in _gate_steps)
        # A prohibition is not a payment instruction:
        # "search flights, do not book/pay" gated as a
        # payment and the search never ran (prod-e2e-b).
        # Gate on the goal's positive clauses; the steps
        # themselves are still scanned whole, so a plan
        # that pays despite the prohibition still gates.
        # positive_text is pure string logic (no I/O); a
        # non-str goal keeps the fail-safe whole-goal scan
        # instead of positive_text's empty-string answer.
        _goal_positive = (_positive_text(goal)
                          if isinstance(goal, str) else goal)
        if _payment_search(_goal_positive) or \
                _payment_search(_steps_text):
            pay = self.gate.check(
                "shopping_payments",
                "operator-step:consequential")
            if preapproved and toggle == "shopping_payments" \
                    and _gate_needs(pay):
                pay = type(pay)(True, False, getattr(pay, 'notify', False) is True,
                                "exact approval granted in inbox",
                                "shopping_payments")
            if not _gate_allowed(pay):
                if kill_switch_blocked(self.kill):
                    result = TaskResult(
                        goal, False, status="killed",
                        detail="kill switch tripped")
                    self._finish_progress(result)
                    return result
                if _gate_needs(pay):
                    self._emit(
                        "waiting_approval",
                        detail="Consequential step needs exact "
                               "approval")
                    self._cursor_status("approval", "Needs you")
                else:
                    self._emit("task_error", error=_gate_reason(pay),
                               state="denied")
                return TaskResult(
                    goal, False,
                    status=("needs_approval" if _gate_needs(pay)
                            else "denied"),
                    detail="consequential step needs exact approval: "
                           + _gate_reason(pay))
        if kill_switch_blocked(self.kill):
            result = TaskResult(goal, False, status="killed",
                                detail="kill switch tripped")
            self._finish_progress(result)
            return result
        with self._surface_slot(steps) as acquired:
            if not acquired:
                result = TaskResult(
                    goal, False, status="killed",
                    detail="cancelled by user")
                self._finish_progress(result)
                return result
            if kill_switch_blocked(self.kill):
                result = TaskResult(goal, False, status="killed",
                                    detail="kill switch tripped")
                self._finish_progress(result)
                return result
            decision = self.gate.check(toggle, f"operator:{goal}")
            if preapproved and _gate_needs(decision):
                decision = type(decision)(
                    True, False, getattr(decision, 'notify', False) is True,
                    "exact approval granted in inbox", toggle)
            if not _gate_allowed(decision):
                status = ("needs_approval" if _gate_needs(decision)
                          else "denied")
                result = self._kill_wins(goal, TaskResult(
                    goal, False, status=status,
                    detail=_gate_reason(decision)))
                self._finish_progress(result)
                return result
            try:
                result = self._run_locked(goal, toggle, steps,
                                          replan, lane)
            except Exception as exc:
                # Observe/act/verify failures on a real surface
                # (dead CDP page, UIA timeout, app vanished) are
                # task failures with evidence, never exceptions
                # escaping to the API layer as a bare 500.
                log.exception("operator run failed for %r",
                          _goal_log(goal))
                result = TaskResult(
                    goal, False, status="failed",
                    detail=_exc_note(exc))
            result = self._kill_wins(goal, result)
            self._finish_progress(result)
            return result

    def _finish_progress(self, result: TaskResult) -> None:
        if result._honest_ok():
            # Every step's evidence, not just the last: a
            # multi-open that brought three apps forward must
            # say so for all three, not only the final one.
            parts = []
            for step_result in result.steps or []:
                text = str(step_result.evidence or "").strip()
                if text and text not in parts:
                    parts.append(text)
            evidence = _redact_cap("; ".join(parts), 1200)
            self._emit("task_done", detail="Done",
                       evidence=evidence, verified=True)
            self._cursor_status("success", "Done")
        elif result.status == "needs_approval":
            self._emit("waiting_approval",
                       detail=result.detail or
                       "Waiting for your approval")
            self._cursor_status("approval", "Needs you")
        elif result.status == "unverified":
            self._emit("task_done",
                       detail=result.detail or "not verified",
                       verified=False)
            self._cursor_status("blocked", "Not verified")
        elif result.status == "needs_choice":
            self._emit("blocked",
                       detail=result.detail or
                       "Which one did you mean?")
            self._cursor_status("blocked", "Needs you")
        elif result.status == "denied":
            self._emit("task_error",
                       error=result.detail or "not allowed",
                       state="denied")
        elif result.status == "killed":
            self._emit("task_error",
                       error=result.detail or "stopped",
                       state="killed")
            self._cursor_status("error", "Stopped")
        else:
            self._emit("task_error",
                       error=result.detail or "task failed")
            # Name the failed action: a bare "Problem" tells
            # the user (and any observer) nothing about what
            # was being attempted when it failed.
            _action = getattr(self._ctx, "step_action", "")
            _label = "Problem"
            if _action:
                try:
                    _label = "Problem: " + self._step_label(
                        SimpleNamespace(
                            action=_action,
                            target=getattr(self._ctx,
                                           "step_target", ""),
                            text="", expect=""))
                except Exception as exc:
                    self.last_cursor_error = (
                        "failure label resolution failed: "
                        + _exc_note(exc))
            self._cursor_status("error", _label[:72])

    def _run_locked(self, goal, toggle, steps, replan,
                    lane="foreground") -> TaskResult:
        self._orb("acting")
        self._emit("task_started")
        # Background work is visible work: register it so orb/status
        # can show background-busy instead of pretending idle.
        _bg_key = ""
        _bg_registered = False
        _bg_begun = False
        try:
            if lane == "background":
                _bg_key = "bg-" + hashlib.sha256(
                    goal.encode("utf-8")).hexdigest()[:16] \
                    + f":{threading.get_ident()}"
                # Registration is bookkeeping: its failure must
                # neither crash the task nor leak a busy entry
                # (the finally below unregisters what registered).
                register = getattr(
                    self.lane_router, "register_background", None)
                if register is None:
                    _bg_registered = True  # no registry to collide
                else:
                    try:
                        # False = duplicate/full: that entry is
                        # another task's identity. Never begin
                        # over it, and never unregister it in
                        # the finally below (hiding live work).
                        _bg_registered = register(
                            _bg_key, _goal_log(goal)) is True
                    except Exception as exc:
                        self.last_progress_error = (
                            "background register failed: "
                            + _exc_note(exc))
                if _bg_registered \
                        and self.background_session is not None:
                    try:
                        _bg_begun = self.background_session.begin(
                            _bg_key, _goal_log(goal)) is True
                    except Exception as exc:
                        self.last_progress_error = (
                            "background session begin failed: "
                            + _exc_note(exc))
            try:
                routine = self.routines.get(goal) \
                    if self.routines else None
            except Exception as exc:
                self.last_routine_error = (
                    "routine lookup failed: " + _exc_note(exc))
                routine = None
            completed = []
            if steps is None and routine is not None:
                _routine_steps, _routine_error = _validate_steps(
                    getattr(routine, "steps", None),
                    source="routine")
                if _routine_error or not _routine_steps:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail="learned routine is malformed; "
                               "nothing was executed")
                result = self._execute(goal, _routine_steps, replan,
                                       toggle=toggle, lane=lane)
                result.via_routine = True
                self._ctx.via_routine = True
                if self.routines and not kill_switch_blocked(self.kill):
                    try:
                        self.routines.mark(goal, success=result.ok is True)
                    except Exception as exc:
                        # Bookkeeping must not turn a verified
                        # replay into a failed task.
                        self.last_routine_error = (
                            "routine mark failed: "
                            + _exc_note(exc))
                if result.ok is True:
                    return result
                # Layout changed: routine invalidated by mark() after
                # repeated failure; fall through to fresh planning now.
                if replan is None:
                    return result
                steps = None
                completed = [(r.step.action, r.step.target,
                              r.step.text, r.step.expect)
                             for r in result.steps if r.ok is True]
            if steps is not None and len(steps) == 0:
                return TaskResult(
                    goal, False, status="unverified",
                    detail="planner returned no steps for this "
                           "goal; nothing was executed")
            if steps is None:
                if replan is None:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail="no routine or planner steps for "
                               "this goal; nothing was executed")
                try:
                    obs = self.surface.observe()
                except Exception as exc:
                    if self._is_cancelled_exc(exc):
                        raise
                    # Planner receives an explicitly
                    # unavailable observation, never an
                    # empty desktop it could plan clicks on
                    # as if verified empty.
                    self.last_observe_error = (
                        "pre-plan observe failed: "
                        + _exc_note(exc))
                    obs = Observation("desktop", "", "", (), "",
                                      source="observe-unavailable")
                steps = replan(goal, obs)
                steps, _steps_error = _validate_steps(steps)
                if _steps_error:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail=_steps_error
                        + "; nothing was executed")
                if not steps:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail="planner returned no steps for "
                               "this goal; nothing was executed")
            if completed:
                steps = [st for st in steps
                         if (st.action, st.target, st.text,
                             st.expect) not in completed]
            result = self._execute(goal, steps, replan,
                                   toggle=toggle, lane=lane)
            if result.ok is True and not kill_switch_blocked(self.kill) \
                    and self.routines is not None:
                # Learning the routine is bookkeeping: a store
                # failure must not turn a verified task into a
                # 500. Optional steps that were skipped are not
                # learned as required steps.
                try:
                    recorded = [RoutineStep(
                        action=s.step.action, target=s.step.target,
                        text=s.step.text, expect=s.step.expect,
                        layout_hash=s.step.layout_hash,
                        exact=_flag(s.step, "exact"),
                        preserve_draft=_flag(
                            s.step, "preserve_draft"),
                        selector=getattr(s.step, "selector", ""),
                        aria_label=getattr(
                            s.step, "aria_label", ""),
                        allow_submit_keys=_flag(
                            s.step, "allow_submit_keys"),
                        optional=_flag(s.step, "optional"))
                        for s in result.steps if s.ok is True
                        or not _flag(s.step, "optional")]
                    if recorded:  # all-optional success learns nothing
                        self.routines.record(goal, toggle, recorded)
                except Exception as exc:
                    self.last_routine_error = (
                        "routine record failed: "
                        + _exc_note(exc))
                    log.exception("routine record failed for %r",
                                  _goal_log(goal))
            return result
        finally:
            if _bg_registered:
                # Cleanup failures must not mask the result
                # or leave the lane reading busy/idle wrongly
                # without a diagnostic.
                unregister = getattr(
                    self.lane_router, "unregister_background", None)
                if unregister is not None:
                    try:
                        unregister(_bg_key)
                    except Exception as exc:
                        self.last_progress_error = (
                            "background unregister failed: "
                            + _exc_note(exc))
                if _bg_begun and self.background_session is not None:
                    try:
                        self.background_session.end(_bg_key)
                    except Exception as exc:
                        self.last_progress_error = (
                            "background session end failed: "
                            + _exc_note(exc))
            self._orb("idle")

    # -- execution ---------------------------------------------------------
    def _execute(self, goal: str, steps: List[RoutineStep],
                 replan, *, toggle: str = "browser",
                 lane: str = "foreground",
                 identity_anchors=None) -> TaskResult:
        steps, _steps_error = _validate_steps(steps)
        if _steps_error or steps is None:
            return TaskResult(
                goal, False, status="unverified",
                detail=(_steps_error or "no steps")
                + "; nothing was executed")
        self._obs_cache = None  # never reuse across tasks
        results: List[StepResult] = []
        completed = []
        depth = getattr(self._ctx, "depth", 0)
        if depth == 0:
            self._emit("plan_ready", [
                {"action": st.action, "target": st.target,
                 "label": self._step_label(st),
                 "typed_chars": len(st.text or "")
                 if st.action == "type" else None}
                for st in steps], total_known=True)
        self._ctx.depth = depth + 1
        try:
            return self._execute_inner(
                goal, steps, replan, toggle=toggle, lane=lane,
                results=results, completed=completed, depth=depth,
                identity_anchors=identity_anchors)
        finally:
            self._ctx.depth = depth

    def _execute_inner(self, goal, steps, replan, *, toggle, lane,
                       results, completed, depth,
                       identity_anchors=None) -> TaskResult:
        final_text = ""
        # Identity anchors (crazy153): exact targets already
        # verified in this plan (recipient/account/row) plus
        # username-shaped goal tokens.  A consequential step
        # re-verifies its anchor is still on screen before
        # acting, so a mid-plan switch to another chat/account
        # can never receive the send.  Anchors inherited from
        # an outer plan bind replan tails the same way.
        anchors = list(identity_anchors or [])
        for _tok in re.findall(
                r"[A-Za-z0-9_][A-Za-z0-9_.\-]*"
                r"(?:@[A-Za-z0-9_.\-]+|\.[0-9][A-Za-z0-9_.\-]*)",
                goal or ""):
            if len(_tok) >= 4 and not _tok.lower().endswith(
                    (".txt", ".pdf", ".png", ".jpg", ".jpeg",
                     ".mp4", ".mp3", ".docx", ".xlsx", ".zip",
                     ".py", ".html", ".json", ".csv")) \
                    and _tok not in anchors:
                anchors.append(_tok)
        for index, step in enumerate(steps):
            _used = getattr(self._ctx, "steps_used", 0)
            _used = _used if isinstance(_used, int) \
                and not isinstance(_used, bool) else 0
            self._ctx.steps_used = _used + 1
            if self._ctx.steps_used > _MAX_STEPS:
                return TaskResult(
                    goal, False, results, status="failed",
                    detail=f"step budget of {_MAX_STEPS} "
                           "executed steps exhausted; "
                           "not continuing")
            if self._control_check() == "cancel":
                return TaskResult(
                    goal, False, results, status="killed",
                    detail="cancelled by user")
            # Toggle revocation mid-task stops the next step. Lane
            # and toggle travel as parameters, never instance state:
            # a second run() queueing on the surface lock must not
            # rewrite the lane/toggle of the task already running.
            decision = self.gate.check(toggle, "operator:step")
            if getattr(self._ctx, "preapproved", False) is True \
                    and _gate_needs(decision):
                decision = type(decision)(
                    True, False, getattr(decision, 'notify', False) is True,
                    "exact approval granted in inbox", toggle)
            if not _gate_allowed(decision):
                return TaskResult(
                    goal, False, results,
                    status=("needs_approval"
                            if _gate_needs(decision) else "denied"),
                    detail=_gate_reason(decision))
            if kill_switch_blocked(self.kill):
                self._orb("error")
                return TaskResult(goal, False, results, status="killed",
                                  detail="kill switch tripped")
            if depth == 0:
                self._ctx.step_index = index
                self._ctx.step_action = step.action
                self._ctx.step_target = step.target
                self._emit("step_started", index, action=step.action,
                           target=step.target,
                           label=self._step_label(step),
                           typed_chars=len(step.text or "")
                           if step.action == "type" else None)
            try:
                result, final_text = self._step(
                    step, replan, goal, completed=completed,
                    toggle=toggle, lane=lane,
                    identity_anchors=anchors)
            except Exception as exc:
                if self._is_cancelled_exc(exc):
                    return TaskResult(
                        goal, False, results, status="killed",
                        detail="cancelled by user")
                raise
            results.append(result)
            if depth == 0 and result.ok:
                self._cursor_anchored_result(step)
            if depth == 0:
                if result.ok:
                    self._emit("step_done", index,
                               evidence=result.evidence,
                               delivery=result.delivery,
                               effect=result.effect)
                elif _flag(step, "optional"):
                    self._emit("step_skipped", index,
                               evidence=result.evidence)
                else:
                    self._emit("step_failed", index,
                               evidence=result.evidence)
            if result.ok:
                completed.append((step.action, step.target,
                                  step.text, step.expect))
                if _flag(step, "exact") \
                        and step.action == "click" and step.target \
                        and step.target not in anchors \
                        and step.target.strip().lower() not in (
                            "send", "submit", "ok", "okay",
                            "yes", "no", "next", "back",
                            "save", "delete", "play", "pause",
                            "cancel", "close", "confirm",
                            "continue", "done", "post", "share"):
                    anchors.append(step.target)
                # Multi-open: each requested app is brought
                # forward sequentially and left there briefly,
                # so the user actually sees each one arrive
                # (and an independent observer can attribute
                # each foreground transition) instead of three
                # windows blinking past inside one poll.  Only
                # between open steps of the same command.
                if step.action == "open" and depth == 0 and \
                        index + 1 < len(steps) and \
                        steps[index + 1].action == "open" and \
                        sum(1 for st in steps
                            if st.action == "open") > 1:
                    # Deliberate visible pacing (see above),
                    # via the injectable sleeper so tests and
                    # cancellation-aware sleepers are honoured.
                    self._sleep(0.7)
                if step.action == "read" and depth == 0:
                    self._post_read_replan(
                        goal, steps, index, final_text, replan)
            if not result.ok and _flag(step, "optional"):
                if _flag(step, "exact") \
                        and step.action == "click" and step.target \
                        and step.target not in anchors:
                    # An optional identity step that failed
                    # does not waive identity: the anchor must
                    # still be present before a consequential
                    # step, or that step stops for a human.
                    anchors.append(step.target)
                continue
            if not result.ok:
                _detail = result.evidence
                if completed:
                    # Partial aggregate honesty: earlier
                    # verified steps are named, never folded
                    # into a bare failure (or a bare success).
                    _detail = (
                        f"partial: {len(completed)} of "
                        f"{len(steps)} steps verified before "
                        f"stopping; {_detail}")
                return TaskResult(
                    goal, False, results,
                    status=(result.status or "failed"),
                    detail=_detail, final_text=final_text)
        if kill_switch_blocked(self.kill):
            return TaskResult(
                goal, False, results, status="killed",
                detail="kill switch tripped",
                final_text=final_text)
        return TaskResult(goal, True, results, final_text=final_text)

    def _observe(self, *, fresh: bool = False):
        if self._obs_cache is not None and not fresh:
            obs, self._obs_cache = self._obs_cache, None
            return obs
        self.observe_count += 1
        return self.surface.observe()

    def _step(self, step: RoutineStep, replan, goal: str, completed=None,
              *, toggle: str = "browser", lane: str = "foreground",
              identity_anchors=None):
        """Observation-bound step with verification and repair."""
        _t0 = time.monotonic()
        result, final = self._step_inner(
            step, replan, goal, completed, toggle=toggle, lane=lane,
            identity_anchors=identity_anchors)
        result.timing_ms = (time.monotonic() - _t0) * 1000.0
        if not result.delivery:
            result.delivery = (
                "cdp_dom" if lane == "background"
                and self._surface_is_browser() else
                "background" if lane == "background" else "foreground")
        if not result.effect:
            result.effect = "confirmed" if result.ok else "none"
        if lane == "background" and not result.ok \
                and result.effect == "unconfirmed" \
                and not result.escalation:
            result.escalation = "foreground"
        return result, final

    def _desktop_substrate(self) -> str:
        """Which desktop hand is live: agent-desktop (headless
        UIA patterns) or pywinauto (foreground input)."""
        for obj in (getattr(self.surface, "desktop", None),
                    self.surface):
            sub = getattr(obj, "substrate", "")
            if isinstance(sub, str) and sub:
                return sub
        return ""

    def _surface_is_browser(self) -> bool:
        """True only when the browser is the sole hand.

        A composite's last-active hand is stale state from a
        previous step: it must never classify the next step,
        whose target may live on the desktop hand (a desktop
        click riding a stale browser classification into the
        background lane is foreground input in disguise)."""
        name = getattr(self.surface, "name", "")
        if name == "browser":
            return True
        if name == "composite":
            return getattr(self.surface, "browser", None) \
                is not None and getattr(
                    self.surface, "desktop", None) is None
        return False

    def _has_browser_hand(self) -> bool:
        if getattr(self.surface, "name", "") == "browser":
            return True
        return getattr(self.surface, "name", "") == "composite" \
            and getattr(self.surface, "browser", None) is not None

    def _background_kind(self, step) -> str:
        """Lane kind for a background step, from the step and
        the hands that exist -- never from stale _active.

        Media/volume/brightness are OS-endpoint actions, not
        reads: classifying them read_tree executed them in
        background.  They route foreground.  ``open`` is
        background only for http(s) navigation on the browser
        hand; app/file/protocol opens are foreground.  Desktop
        click/type/scroll is background only via the headless
        agent-desktop substrate; on a composite with both
        hands and no DOM selector, the target's hand is
        unproven, so it routes foreground rather than trusting
        whichever hand acted last."""
        action = step.action
        if action in ("read", "screenshot", "wait"):
            return "read_tree"
        if action in ("media", "volume", "brightness"):
            return "send_input"
        if action == "open":
            target = step.target.strip() \
                if isinstance(step.target, str) else ""
            if self._has_browser_hand() and target.lower(
                    ).startswith(("http://", "https://")) \
                    and not any(c.isspace() for c in target):
                return "cdp_input"
            return "send_input"
        if action in ("click", "type", "scroll"):
            if self._desktop_substrate() == "agent-desktop":
                return "uia_pattern"
            if self._surface_is_browser():
                return "cdp_input"
            selector = getattr(step, "selector", "")
            if action in ("click", "type") \
                    and self._has_browser_hand() \
                    and isinstance(selector, str) \
                    and selector.strip():
                # A resolved DOM selector is browser-target
                # evidence from this step itself.
                return "cdp_input"
            return "send_input"
        if action == "key" and self._surface_is_browser():
            return "cdp_input"
        return "send_input"


    def _recover_dialogs(self, step, goal: str):
        """General modal recovery after a step failure: classify
        blocking dialogs, safely dismiss/repair the recoverable
        ones (verified gone) so the retry can continue, and
        surface consequential/security/ambiguous ones as a
        human-lane record.  Returns the recovery dict or None.
        Only on failure -- scanning every step would tax UIA."""
        if step.action in ("media", "volume", "brightness",
                           "wait", "read", "screenshot",
                           "settings_toggle") or \
                step.action in FILE_MUTATE_OPS or \
                step.action in FILE_OPS:
            # OS-level transport / passive steps are not blocked
            # by a desktop modal a scan could clear; scanning
            # (plus screenshot OCR) after a media failure only
            # turned a fast failure into a long stall.
            return None
        recover = getattr(self.surface, "recover_dialogs", None)
        if recover is None:
            return None
        try:
            keep_path = (step.target if step.action in (
                "write_file", "close_reopen_file",
                "close_file_tab") else "")
            result = recover(
                goal=goal, purpose=step.action,
                keep_path=keep_path,
                allow_screenshot=True,
                allow_retry=step.action not in _NON_IDEMPOTENT,
                # File steps: only the exact editor host can
                # block them; a broader scan after an
                # inconclusive host scan was the T10 stall.
                targeted_only=bool(keep_path),
                budget_s=5.0 if keep_path else 8.0)
        except Exception as exc:
            if self._is_cancelled_exc(exc):
                raise
            log.exception("dialog recovery failed")
            self.last_dialog_recovery_error = (
                "dialog recovery failed: " + _exc_note(exc))
            # Distinct from "no dialogs found": recovery
            # state is unknown, and retry evidence must
            # not read as a clean scan.
            return {"recovered": [], "human_lane": [],
                    "ok": False,
                    "error": self.last_dialog_recovery_error}
        if not isinstance(result, dict):
            self.last_dialog_recovery_error = (
                "dialog recovery returned malformed result")
            return {"recovered": [], "human_lane": [],
                    "ok": False,
                    "error": self.last_dialog_recovery_error}
        def entries(key):
            raw = result.get(key)
            if not isinstance(raw, (list, tuple)):
                return [], raw not in (None, [], ())
            bad = len(raw) > 20 or any(
                not isinstance(e, dict) for e in raw)
            return [e for e in raw[:20]
                    if isinstance(e, dict)], bad
        recovered, _bad_rec = entries("recovered")
        human_lane, _bad_hum = entries("human_lane")
        # Recovery records are claims, re-validated here
        # (crazy153): a malformed/truncated inventory, a
        # "recovered" dialog not verified gone, or a button
        # the dialog classifier itself would never click
        # (Allow / Accept all / Yes) is a human lane, never
        # a licence to retry the original step blind.
        from friday.human.dialogs import DialogDecision
        _kept = []
        _kind_alias = {
            "update_restart": "update_available",
            "login_wall": "login_signin",
            "cookie_consent": "cookie_consent",
            "network_offline": "network_offline",
            "error_state": "error"}
        for _e in recovered:
            _dec = DialogDecision(
                _kind_alias.get(
                    str(_e.get("kind") or "unknown"),
                    str(_e.get("kind") or "unknown")),
                "click",
                button=str(_e.get("button") or ""))
            if _e.get("verified_gone") is True \
                    and _dec.is_safe_click:
                _kept.append(_e)
            else:
                human_lane.append({
                    "kind": str(_e.get("kind") or "unknown"),
                    "title": str(_e.get("title") or ""),
                    "reason": "dialog recovery was not a "
                              "verified safe dismissal; "
                              "refusing to continue blind"})
        recovered = _kept
        if _bad_rec or _bad_hum:
            human_lane.append({
                "kind": "unknown", "title": "",
                "reason": "dialog recovery inventory was "
                          "malformed or truncated; dialog "
                          "state is unknown"})
        result = dict(result)
        result["recovered"] = recovered
        result["human_lane"] = human_lane
        if recovered or human_lane:
            self._emit(
                "dialog_recovery",
                getattr(self._ctx, "step_index", 0),
                recovered=[{
                    "kind": _redact_cap(e.get("kind"), 64),
                    "button": _redact_cap(e.get("button"), 200),
                    "title": _redact_cap(e.get("title"), 200),
                    "verified_gone":
                        e.get("verified_gone") is True,
                } for e in recovered],
                human_lane=[{
                    "kind": _redact_cap(e.get("kind"), 64),
                    "title": _redact_cap(e.get("title"), 200),
                    "reason": _redact_cap(e.get("reason"), 500),
                    "safe_dismiss": _redact_cap(
                        e.get("safe_dismiss"), 200),
                } for e in human_lane])
        return result

    def _dialog_human_lane(self, step, attempt, recovery):
        """StepResult for a dialog that needs the user, or None."""
        human = recovery.get("human_lane") \
            if isinstance(recovery, dict) else None
        if not isinstance(human, (list, tuple)) or not human \
                or not isinstance(human[0], dict):
            return None
        first = human[0]
        detail = _redact_cap(
            f"a {_redact_cap(first.get('kind'), 64) or 'dialog'} "
            f"dialog needs you: "
            f"{_redact_cap(first.get('title'), 200)} "
            f"({_redact_cap(first.get('reason'), 500) or 'human lane'}); "
            "nothing was clicked on it", 1000)
        self._emit("waiting_approval",
                   getattr(self._ctx, "step_index", 0),
                   detail=detail)
        self._cursor_status("approval", "Needs you")
        return StepResult(step, False, detail, attempt,
                          effect="none", escalation="ask",
                          status="needs_approval")

    def _post_read_replan(self, goal, steps, index, read_text,
                          replan) -> None:
        """Fill a label-only write_file from verified read findings.

        Research plans carry a short label body at plan time
        (the findings cannot exist before the read runs), so
        without this trigger the saved file was the label --
        planner semantics existed, the executor trigger did
        not (prod11 residual). Once per run, bounded by the
        repair-replan budget: hand the replanner exactly
        what the verified read saw and accept back only a
        write_file for the already-planned target with a
        real findings body. Anything else -- no replanner,
        thin read text, a tail that wants other actions, a
        body still label-sized (ungrounded, normalised back
        by the planner) -- keeps the planned label step
        untouched and the task proceeds honestly.
        """
        if replan is None or kill_switch_blocked(self.kill):
            return
        if getattr(self._ctx, "post_read_replan_done", False):
            return
        text = read_text if isinstance(read_text, str) else ""
        if len(text.strip()) < 80:
            return
        pending = [
            (j, st) for j, st in enumerate(steps)
            if j > index and st.action == "write_file"
            and not _flag(st, "exact")
            and not _flag(st, "optional")
            and 0 < len((st.text or "").strip()) <= 40]
        if not pending:
            return
        used = getattr(self._ctx, "repair_replans", 0)
        used = used if isinstance(used, int) \
            and not isinstance(used, bool) else 0
        if used >= 3:
            return
        self._ctx.post_read_replan_done = True
        self._ctx.repair_replans = used + 1
        obs = Observation(
            "browser", steps[index].target or "read results",
            "", (), text[:8000], source="read-evidence")
        try:
            fixed = replan(goal, obs)
        except Exception as exc:
            if self._is_cancelled_exc(exc):
                raise
            log.warning("post-read replan failed: %s",
                        _exc_note(exc))
            return
        fixed, _err = _validate_steps(fixed)
        if _err or not fixed:
            return
        for j, st in pending:
            for cand in fixed:
                if cand.action == "write_file" \
                        and cand.target == st.target \
                        and 40 < len((cand.text or "").strip()) \
                        <= 8000:
                    steps[j] = RoutineStep(
                        action=st.action, target=st.target,
                        text=cand.text, expect=st.expect)
                    self._emit(
                        "note", index,
                        detail="findings from the read filled "
                               f"{st.target}")
                    break

    def _replan_repair(self, step, replan, goal, obs, completed,
                       *, toggle, lane, attempt):
        """One bounded replan repair (crazy147), or None.

        Grounding failure (element not found) is the normal
        model-plan failure, yet replan used to be reachable only
        from idempotent verify failures -- click/type/key steps
        never replanned. The repair tail runs through the same
        _execute gates (consequential/secret steps in it still
        need exact approval), with replan=None so it cannot
        recurse, under a per-run replan budget. Exact identity
        and optional steps never replan: a missing identity is
        an ask/fail, not a licence to pick a different person,
        and an optional dialog must not invent work."""
        if replan is None or _flag(step, "exact") \
                or _flag(step, "optional") or kill_switch_blocked(self.kill):
            return None
        used = getattr(self._ctx, "replans_used", 0)
        used = used if isinstance(used, int) \
            and not isinstance(used, bool) else 0
        if used >= 3:
            return None
        self._ctx.replans_used = used + 1
        try:
            fixed = replan(goal, obs)
        except Exception as exc:
            if self._is_cancelled_exc(exc):
                return StepResult(
                    step, False, "cancelled by user", attempt,
                    status="killed"), ""
            return None
        fixed, _err = _validate_steps(fixed)
        if _err or not fixed:
            return None
        if completed:
            fixed = [st for st in fixed
                     if (st.action, st.target, st.text,
                         st.expect) not in completed]
        if not fixed:
            return None
        sub = self._execute(goal, fixed, None,
                            toggle=toggle, lane=lane)
        if sub.ok:
            return (StepResult(step, True,
                               "repaired by re-plan",
                               attempt, repaired=True,
                               effect="confirmed"),
                    sub.final_text)
        if sub.status in ("needs_approval", "needs_choice",
                          "killed"):
            return (StepResult(
                step, False,
                sub.detail or f"re-plan {sub.status}",
                attempt, effect="none", escalation="ask",
                status=sub.status), "")
        return None
    def _unexpected_kind(self, step, goal, obs) -> str:
        """Unexpected blocking screen in a fresh observation,
        or "".  Element labels join the text (a modal's buttons
        are part of its shape); blank needs no elements either,
        so an icon-only surface is not a blank screen."""
        if obs is None or getattr(obs, "source", "") in (
                "evidence-action", "observe-unavailable"):
            return ""
        labels = " ".join(
            str(getattr(e, "label", "") or "")
            for e in (getattr(obs, "elements", ()) or ())[:128])
        kind = unexpected_screen(
            f"{getattr(obs, 'text', '') or ''} {labels}",
            title=getattr(obs, "title", "") or "", goal=goal,
            step_target=step.target or "",
            step_expect=step.expect or "")
        if kind == "blank_screen" and getattr(
                obs, "elements", ()):
            return ""
        return kind

    def _unexpected_human(self, step, attempt, kind, detail):
        self._emit("waiting_approval",
                   getattr(self._ctx, "step_index", 0),
                   detail=detail)
        self._cursor_status("approval", "Needs you")
        return StepResult(
            step, False, detail, attempt, effect="none",
            escalation="ask", status="needs_approval"), ""

    def _step_inner(self, step: RoutineStep, replan, goal: str,
                    completed=None, *, toggle: str = "browser",
                    lane: str = "foreground",
                    identity_anchors=None):
        if lane == "background":
            kind = self._background_kind(step)
            decision = self.lane_router.route(kind)
            if decision.lane != "background":
                return StepResult(
                    step, False,
                    "background_unavailable: " + _redact_cap(
                        getattr(decision, "reason", ""), 500),
                    1, delivery="none", effect="none",
                    escalation="foreground"), ""
        _step_text = f"{step.action} {step.target}"
        # paint_draw text is a drawing spec (the words drawn on
        # the canvas); "write SEND" is ink, not a send action.
        # video_edit text is an edit spec JSON: "delete the
        # first part" is a timeline edit inside the user's own
        # new project, and a filename containing "order" is not
        # a purchase. Pro/paid assets are refused by the
        # routine itself, before any click.
        # Frozen gates (overlay59, classifier v13): label-aware
        # classification of the step itself. Detail text (typed
        # content, drawing/edit specs) is evidence for exclusion,
        # never a label source, which removes the typed-content
        # over-gating of the regex block below while catching
        # commit/danger labels, secret fields, bundled defaults,
        # add-on selection and opaque selectors generally.
        from friday.safety.frozen_gates import (
            PlannedAction, classify_v13, scope_from_goal)
        _frozen_kind = (
            "canvas" if step.action in ("paint_draw", "video_edit",
                                        "realtime")
            else "file" if step.action in (
                "write_file", "close_reopen_file",
                "close_file_tab") or step.action in FILE_MUTATE_OPS
            or step.action in FILE_OPS
            else "system" if step.action == "settings_toggle"
            else "media" if step.action in (
                "media", "volume", "brightness")
            else "ui")
        _frozen = classify_v13(
            PlannedAction(verb=step.action, target=step.target or "",
                          detail=step.text or "",
                          selector=getattr(step, "selector", "") or "",
                          aria_label=getattr(step, "aria_label", "")
                          or "",
                          kind=_frozen_kind),
            scope_from_goal(goal))
        _settings_consequential = False
        if step.action == "settings_toggle":
            from friday.human.os_actions import (
                SETTINGS_TOGGLES, canonical_toggle)
            _canon = canonical_toggle(step.target)
            _settings_consequential = bool(
                _canon and SETTINGS_TOGGLES[_canon].consequential)
        if step.action != "video_edit" and (
                getattr(_frozen, 'allowed', False) is not True
                or _payment_search(_step_text)
                or _settings_consequential
                or _secret_form_target(step)
                or _consequential_form_step(step) or (
                    step.action not in ("paint_draw", "realtime")
                    and _consequential_search(_step_text))):
            _gate_toggle = ("shopping_payments"
                            if _payment_search(_step_text)
                            or _frozen.reason_code.value in (
                                "commit_head", "danger_label")
                            and _payment_search(
                                f"{step.action} {step.target}")
                            else toggle)
            pay = self.gate.check(
                _gate_toggle,
                f"operator-step:{step.action} {step.target}")
            _exact = getattr(self._ctx, "preapproved", False) is True \
                and _gate_toggle == toggle
            if _exact and _gate_needs(pay):
                pay = type(pay)(True, False, getattr(pay, 'notify', False) is True,
                                "exact approval granted in inbox",
                                _gate_toggle)
            if (getattr(_frozen, 'allowed', False) is not True
                    or _secret_form_target(step)) and not _exact \
                    and not getattr(pay, "rule_id", ""):
                # Frozen ASK (commit/danger label, secret or
                # personal field, bundled defaults, add-on,
                # opaque selector) is an exact-approval demand.
                # A FREE/NOTIFY preset clearing the toggle gate
                # must not silently clear it: only the exact
                # approval for this goal or an explicit standing
                # rule (rule_id) may.
                pay = type(pay)(
                    False, True, False,
                    "frozen gate needs exact approval "
                    f"({_frozen.reason_code.value})",
                    _gate_toggle)
            if not _gate_allowed(pay):
                self._emit("waiting_approval",
                           detail="Needs exact approval")
                self._cursor_status("approval", "Needs you")
                return StepResult(
                    step, False,
                    "needs exact approval: " + _gate_reason(pay), 1,
                    effect="none", escalation="ask",
                    status="needs_approval"), ""
        # Zero focus/cursor theft is enforced, not just described:
        # a wired FocusGuard snapshots around a background step and
        # a violation fails the step even if the action verified.
        _focus_before = None
        _focus_wired = lane == "background" \
            and self.focus_guard is not None \
            and callable(getattr(self.focus_guard,
                                 "snapshot_fn", None))
        if _focus_wired:
            try:
                _focus_before = self.focus_guard.snapshot()
            except Exception as exc:
                self.last_cursor_error = (
                    "focus snapshot failed: " + _exc_note(exc))
                _focus_before = None
        last_evidence = ""
        submit_key = ""
        submit_reserved = False
        # Transport steps get one attempt: repeating next/previous
        # skips again, and repeating a failed pause/play after a
        # bounded GSMTC timeout only multiplies the stall.  The
        # read-back evidence already says what actually happened.
        # Deterministic file routines also get one attempt: they
        # already dismiss modals before/during/after, verify
        # conclusively and fail honestly inside their own
        # budgets, so an executor retry (plus a full dialog
        # recovery + OCR between attempts) only re-ran the same
        # modal-blocked close/reopen until the 180s harness
        # timeout instead of surfacing the honest error.
        _attempts = 1 if step.action in (
            "media", "volume", "brightness", "write_file",
            "realtime",
            "close_reopen_file", "close_file_tab",
            "settings_toggle") or step.action in FILE_MUTATE_OPS \
            or step.action in FILE_OPS \
            else self.max_attempts
        # Only a hash the step arrived with (learned routine
        # replay) fences attempts. A hash learned mid-step --
        # from a black screen, a loading page or the wrong
        # window on attempt 1 -- must not fence the retry that
        # finally sees the real page.
        _fence_hash = step.layout_hash
        _replan_note = ""
        for attempt in range(1, _attempts + 1):
            if attempt > 1:
                self._emit("step_started",
                           getattr(self._ctx, "step_index", 0),
                           action=step.action, target=step.target,
                           label=self._step_label(step),
                           attempt=attempt)
            if kill_switch_blocked(self.kill) or \
                    self._control_check() == "cancel":
                return StepResult(step, False, "killed", attempt,
                                  status="killed"), ""
            self._install_cancel_check(step)
            # Fresh eyes, always -- but a just-verified after-obs
            # from the previous step IS fresh (same surface, no
            # action since), so reuse it instead of re-snapshotting.
            # Evidence actions (app open/media/volume/brightness)
            # carry their own read-back and skip the snapshot
            # entirely: it was seconds of UIA tree-walking per
            # attempt, and an observe exception here used to
            # escape the step and become an HTTP 500 with stuck
            # progress. Media reuses a cached observation when
            # one exists so the media-key fallback can still
            # verify by observed surface change, without paying
            # for a fresh snapshot.
            if _is_evidence_action(step):
                if step.action == "media" \
                        and self._obs_cache is not None:
                    before = self._observe()
                else:
                    before = Observation(
                        getattr(self.surface, "name", "desktop"),
                        "", "", (), "", source="evidence-action")
            else:
                try:
                    before = self._observe(fresh=attempt > 1)
                except Exception as exc:
                    if self._is_cancelled_exc(exc):
                        return StepResult(
                            step, False, "cancelled by user",
                            attempt, status="killed"), ""
                    if step.action == "open":
                        # An open can proceed blind and verify on
                        # the after-observation; a dead before-
                        # observation must not block the launch.
                        self.last_observe_error = (
                            "observe failed before open: "
                            + _exc_note(exc))
                        before = Observation(
                            surface=getattr(self.surface, "name",
                                            "desktop"),
                            source="observe-unavailable")
                    elif attempt < _attempts:
                        last_evidence = (
                            f"observe failed before {step.action}: "
                            + _exc_note(exc))
                        self._emit(
                            "step_failed",
                            getattr(self._ctx, "step_index", 0),
                            evidence=last_evidence,
                            will_retry=True)
                        self._sleep(self.pace)
                        continue
                    else:
                        return StepResult(
                            step, False,
                            f"observe failed before {step.action}: "
                            + _exc_note(exc),
                            attempt), ""
            # Only identity steps are layout-fenced on replay;
            # fencing an open/key step makes a slow launch fail
            # its own retry ("layout changed" because the app
            # arrived between attempts), and optional dialog
            # steps must be free to not appear.
            if step.action in ("click", "type") and \
                    not _flag(step, "optional") and \
                    _fence_hash and \
                    before.source not in ("evidence-action",
                                          "observe-unavailable") and \
                    _fence_hash != before.layout_hash:
                # Layout changed since routine was learned: do not
                # blindly replay; fail so re-plan/invalidation runs.
                last_evidence = (
                    "layout changed since routine was learned "
                    f"({_fence_hash} != {before.layout_hash}); "
                    "re-plan required")
                if attempt == _attempts:
                    break
                self._sleep(self.pace)
                continue
            if step.action in ("click", "type") and \
                    before.source not in ("evidence-action",
                                          "observe-unavailable") \
                    and before.elements:
                # Learn/refresh from a real inventory only: a
                # black/loading frame proves no layout, and
                # storing its hash would poison routine replay.
                step.layout_hash = before.layout_hash
            # Form pre-act gate (crazy102): the crazy58 judges
            # govern before acting -- match_option (ambiguous/
            # no-match/disabled option never clicked),
            # upload_accepted (rejected type never uploaded),
            # submit_readiness (not-ready form never submitted).
            # Judged on the before-observation; a block acts on
            # nothing and asks, it does not retry blind.
            if isinstance(getattr(step, "expect", ""), str) \
                    and step.expect.startswith("form:"):
                from friday.human.forms import form_step_gate
                _allow, _why, _status = form_step_gate(
                    step, before)
                if not _allow:
                    return StepResult(
                        step, False, _why, attempt,
                        effect="none", escalation="ask",
                        status=_status or "failed"), ""
            # Recipient pre-act fence (prod-final-b): a step
            # whose expect names the recipient header
            # ("To: Priya") must not type/send into a draft
            # whose visible header already says someone else
            # -- or Priya plus someone else, or Priyanka.
            # Post-act expect checking caught this only after
            # the text had landed in the wrong draft. Exact
            # header identity, judged on the fresh screen;
            # no visible header means no judgement here (the
            # post-act expect still applies).
            if step.action in ("type", "click", "key") and \
                    before.source not in (
                        "evidence-action",
                        "observe-unavailable"):
                _hdr = _re.match(
                    r"(?i)(to|recipient|cc|bcc)\s*:\s*(.+)$",
                    str(getattr(step, "expect", "") or "")
                    .strip())
                if _hdr:
                    # Exact identity includes case
                    # (prod15-b): "priya"/"PRIYA" is a
                    # case-variant recipient, not the
                    # named draft; fail closed.
                    _want = " ".join(
                        _hdr.group(2).split()) \
                        .rstrip(".")
                    # Line boundaries bound the header value:
                    # element labels/values are their own
                    # lines, never glued onto the header.
                    # The title is a header surface too and
                    # every element counts (prod16-b): a
                    # "To: Rahul" title, an element label+
                    # value Cc pair, or a Cc past the old
                    # 128-element cap typed into the wrong
                    # draft beside an exact text header.
                    _hay = "\n".join(
                        [str(getattr(before, "title", "")
                             or ""),
                         str(getattr(before, "text", "")
                             or "")] + [
                            str(getattr(e, "label", "")
                                or "") + " " + str(
                                getattr(e, "value", "")
                                or "")
                            for e in (
                                getattr(before, "elements",
                                        ()) or ())]
                    )
                    # Windows surfaces spell line ends
                    # CRLF (and older editors lone CR):
                    # every own-line header pattern below
                    # anchors on [ \t]*$, so a trailing
                    # \r made "Tag: Rahul\r\n" /
                    # "Receiver: Rahul\r\n" invisible and
                    # the fence typed into the wrong
                    # draft (run69). Normalise line
                    # endings once; identity text itself
                    # is unchanged.
                    _hay = _hay.replace(
                        "\r\n", "\n").replace("\r", "\n")
                    # ; and | separate recipients in the
                    # header (prod14-b): excluding them
                    # truncated "Priya; Rahul" to the
                    # wanted name and typed into the
                    # group draft. The whole header line
                    # is the identity; anything else on
                    # it fails closed. Every recipient
                    # header counts (prod15-b): a Cc/Bcc
                    # beside the exact To is still another
                    # recipient, and the value's case is
                    # part of the identity. Identical
                    # repeats of the one header (title +
                    # element) are the same identity.
                    _seen = []
                    for _name, _val in _re.findall(
                            r"(?i)(?<![a-zA-Z])"
                            # prod21-b: a Group: list header
                            # is the same recipient identity;
                            # it normalises to the To pair
                            # so an exact single member
                            # dedups and a list mismatches.
                            # prod22-b: thread/group-chat/
                            # participants/members list
                            # headers are the same identity.
                            r"(to|recipient|cc|bcc|group|"
                            r"group\s+chat|thread|"
                            r"participants|members|"
                            # prod23-b: direct-message/
                            # channel/room/space/inbox/
                            # recipient-list/mailing-list/
                            # broadcast/audience/
                            # subscribers list headers
                            # are the same identity;
                            # carbon/blind/copy are Cc/
                            # Bcc identities. Longer
                            # forms precede bare heads.
                            r"direct\s+message|channel|"
                            r"room|space|inbox|"
                            r"recipient\s+list|"
                            r"mailing\s+list|"
                            r"broadcast\s+list|broadcast|"
                            r"audience|subscribers|"
                            r"carbon\s+copy|blind\s+copy|"
                            # prod24-b: team/workspace/
                            # server/community/forum/list/
                            # contacts/people/friends list
                            # headers are the same
                            # identity.
                            r"team|workspace|server|"
                            r"community|forum|list|"
                            r"contacts|people|friends|"
                            # prod25-b: class/batch/
                            # section/house/club/society/
                            # department/division/unit/
                            # squad/crew/circle list
                            # headers are the same
                            # identity.
                            r"class|batch|section|"
                            r"house|club|society|"
                            r"department|division|unit|"
                            r"squad|crew|circle|"
                            r"copy|"
                            # prod31-b: contact/
                            # instagram/messenger colon
                            # headers are the same
                            # recipient identity.
                            r"contact|instagram|"
                            r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)"
                            r"\s*:\s*([^\n]{1,80})", _hay):
                        _lname = " ".join(
                            _name.lower().split())
                        _pair = (("to" if _lname
                                  in ("group", "group chat",
                                      "thread",
                                      "participants",
                                      "members",
                                      "direct message",
                                      "channel", "room",
                                      "space", "inbox",
                                      "recipient list",
                                      "mailing list",
                                      "broadcast list",
                                      "broadcast",
                                      "audience",
                                      "subscribers",
                                      "team", "workspace",
                                      "server", "community",
                                      "forum", "list",
                                      "contacts", "people",
                                      "friends", "class",
                                      "batch", "section",
                                      "house", "club",
                                      "society",
                                      "department",
                                      "division", "unit",
                                      "squad", "crew",
                                      "circle",
                                      # prod31-b: a
                                      # recipient/contact/
                                      # channel colon header
                                      # normalises to the
                                      # To pair, so an
                                      # exact repeat dedups
                                      # ("Recipient: Priya"
                                      # fenced beside an
                                      # exact To header).
                                      "recipient",
                                      "contact",
                                      "instagram", "messenger",
                                      "snapchat", "twitter",
                                      "facebook", "linkedin",
                                      "mail", "phone", "mobile")
                                  else "cc" if _lname
                                  in ("carbon copy", "copy")
                                  else "bcc" if _lname
                                  == "blind copy"
                                  else _lname),
                                 " ".join(
                            _val.split()).rstrip("."))
                        if _pair[1] and _pair not in _seen:
                            _seen.append(_pair)
                    # Cc/Bcc dash and bare list shapes
                    # (prod23-b): "CC - Rahul", "Bcc -
                    # Rahul", "Cc Rahul, Priya" typed
                    # into beside an exact To header;
                    # the whole list is the Cc/Bcc
                    # identity, never the To pair.
                    for _name, _val in _re.findall(
                            r"(?im)^[ \t]*(cc|bcc)"
                            r"(?:[ \t]*-[ \t]*|[ \t]+)"
                            r"([^\n]{1,80})$", _hay):
                        _pair = (_name.lower(), " ".join(
                            _val.split()).rstrip("."))
                        if _pair[1] and _pair not in _seen:
                            _seen.append(_pair)
                    # Own-line header shapes (prod16-b): a
                    # non-colon "Cc Rahul" line, an element
                    # label+value pair ("Cc" / "Rahul"), or
                    # an attn/addressee/for header is the
                    # same recipient identity without the
                    # colon spelling. Line-anchored and
                    # name-shaped, so body prose ("to be
                    # or not") is not a header; an exact
                    # repeat dedups against the colon form.
                    for _name, _val in _re.findall(
                            r"(?im)^[ \t]*"
                            r"(to|recipient|cc|bcc|attn|"
                            r"addressee|for|"
                            # prod17-b: send-to/message-to/
                            # chat-with/conversation-with/
                            # reply-to/to-dash headers typed
                            # into beside an exact text
                            # header; they name the same
                            # recipient identity, so they
                            # normalise to the To pair and
                            # an exact repeat dedups.
                            r"send\s+to|message\s+to|"
                            r"chat\s+with|"
                            r"conversation\s+with|"
                            r"reply\s+to|to\s+-|"
                            # prod18-b: receiver/sending-to/
                            # messaging/dm-to/whatsapp-to/
                            # email-to/forward-to/share-with/
                            # group/chat/conversation headers
                            # typed into beside an exact
                            # text header; longer forms
                            # precede their bare heads.
                            r"receiver|sending\s+to|"
                            r"messaging|dm\s+to|"
                            r"whatsapp\s+to|email\s+to|"
                            r"forward\s+to|share\s+with|"
                            r"group|chat|conversation|"
                            # prod19-b: Devanagari recipient/
                            # send headers, mention/tag/dm/
                            # message/whatsapp/telegram/
                            # signal headers and @mention
                            # values typed into beside an
                            # exact text header; longer forms
                            # precede their bare heads.
                            r"प्राप्तकर्ता|पाठवा|भेजो|"
                            r"mention|tagged|tag|dm|"
                            r"message|whatsapp|"
                            r"telegram\s+to|signal\s+to|"
                            r"telegram|signal|"
                            # prod20-b: replying-to and
                            # bare send/text/email/call
                            # recipient headers typed into
                            # beside an exact text header.
                            r"replying\s+to|send|text|"
                            r"email|call|"
                            # prod21-b: forwarded/quoted/
                            # greeting/attention/deliver/
                            # ping/notify recipient headers
                            # typed into beside an exact
                            # text header; longer forms
                            # precede their bare heads.
                            r"forwarded\s+to|in\s+reply\s+to|"
                            r"originally\s+from|deliver\s+to|"
                            r"fwd|quoted|from|dear|hi|hello|"
                            r"attention|ping|notify|"
                            # prod22-b: copy-to is a Cc
                            # identity, never the To pair,
                            # so even an exact copy blocks.
                            r"copy\s+to|"
                            # prod23-b: copied/also/and-to
                            # are Cc identities; direct-
                            # message/channel/room/space/
                            # inbox/list/broadcast/
                            # audience/subscribers and
                            # carbon/blind/copy headers
                            # name the same recipient.
                            r"copied\s+to|also\s+to|"
                            r"and\s+to|direct\s+message|"
                            r"channel|room|space|inbox|"
                            r"recipient\s+list|"
                            r"mailing\s+list|"
                            r"broadcast\s+list|broadcast|"
                            r"audience|subscribers|"
                            r"carbon\s+copy|blind\s+copy|"
                            # prod24-b: team/workspace/
                            # server/community/forum/list/
                            # contacts/people/friends
                            # headers name the same
                            # recipient; a dash separator
                            # ("Channel - Rahul") and a
                            # #/@ channel value are the
                            # same header shape.
                            r"team|workspace|server|"
                            r"community|forum|list|"
                            r"contacts|people|friends|"
                            # prod25-b: thread and
                            # class/batch/section/house/
                            # club/society/department/
                            # division/unit/squad/crew/
                            # circle headers name the
                            # same recipient.
                            r"thread|class|batch|"
                            r"section|house|club|"
                            r"society|department|"
                            r"division|unit|squad|"
                            r"crew|circle|"
                            # prod31-b: contact/
                            # instagram/messenger
                            # headers name the same
                            # recipient.
                            r"contact|instagram\s+to|"
                            r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile\s+to|instagram|"
                            r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile|"
                            r"copy)"
                            # prod20-b: same-line separator
                            # only; \s+ glued a "Send"
                            # button line onto the next
                            # element label as a recipient.
                            r"(?:[ \t]*[:\-][ \t]*|[ \t]+)"
                            r"[@#]?((?:[A-Z][\w.'-]*|"
                            r"[\u0900-\u097f]+)"
                            r"(?:[ \t]+(?:[A-Z][\w.'-]*|"
                            r"[\u0900-\u097f]+)){0,2})"
                            r"[ \t]*$", _hay):
                        _norm = " ".join(
                            _name.lower().split())
                        if _norm in (
                                "send to", "message to",
                                "chat with",
                                "conversation with",
                                "reply to", "to -",
                                # prod18-b alias headers
                                # normalise to the To pair
                                # so an exact repeat dedups.
                                "receiver", "sending to",
                                "messaging", "dm to",
                                "whatsapp to", "email to",
                                "forward to", "share with",
                                "group", "chat",
                                "conversation",
                                # prod19-b alias headers
                                # normalise to the To pair
                                # so an exact repeat dedups.
                                "प्राप्तकर्ता", "पाठवा",
                                "भेजो", "mention", "tagged",
                                "tag", "dm", "message",
                                "whatsapp", "telegram to",
                                "signal to", "telegram",
                                "signal",
                                # prod20-b alias headers
                                # normalise to the To pair.
                                "replying to", "send",
                                "text", "email", "call",
                                # prod21-b alias headers
                                # normalise to the To pair.
                                "forwarded to",
                                "in reply to",
                                "originally from",
                                "deliver to", "fwd",
                                "quoted", "from", "dear",
                                "hi", "hello", "attention",
                                "ping", "notify",
                                "direct message",
                                "channel", "room",
                                "space", "inbox",
                                "recipient list",
                                "mailing list",
                                "broadcast list",
                                "broadcast", "audience",
                                "subscribers", "team",
                                "workspace", "server",
                                "community", "forum",
                                "list", "contacts",
                                "people", "friends",
                                "thread", "class",
                                "batch", "section",
                                "house", "club",
                                "society", "department",
                                "division", "unit",
                                "squad", "crew",
                                "circle", "attn",
                                "addressee", "for",
                                # prod31-b alias headers
                                # normalise to the To
                                # pair so an exact
                                # repeat dedups.
                                "recipient", "contact",
                                "instagram to",
                                "messenger to",
                                "instagram",
                                "messenger", "snapchat",
                                "twitter", "facebook",
                                "linkedin", "mail",
                                "phone", "mobile"):
                            _norm = "to"
                        if _norm in ("copy to",
                                     "copied to",
                                     "also to", "and to",
                                     "carbon copy",
                                     "copy"):
                            _norm = "cc"
                        if _norm == "blind copy":
                            _norm = "bcc"
                        _pair = (_norm, " ".join(
                            _val.split()).rstrip("."))
                        if _pair[1] and _pair not in _seen:
                            _seen.append(_pair)
                    # Bare @mention and name-first
                    # postposed send shapes (prod19-b):
                    # "@Rahul", "Rahul ko bhejo", "Rahul la
                    # pathav", "राहुल ला पाठवा" own lines
                    # typed into beside an exact text
                    # header; they name the same recipient
                    # identity, so an exact repeat dedups.
                    for _val in _re.findall(
                            r"(?im)^[ \t]*@"
                            r"([A-Z][\w.'-]*)[ \t]*$",
                            _hay):
                        _pair = ("to", _val.rstrip("."))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?im)^[ \t]*"
                            r"((?:[A-Z][\w.'-]*|"
                            r"[\u0900-\u097f]+)"
                            r"(?:[ \t]+(?:[A-Z][\w.'-]*|"
                            r"[\u0900-\u097f]+)){0,2})"
                            r"[ \t]+(?:ko\s+bhejo|"
                            r"ko\s+bhej\s+do|la\s+pathav|"
                            r"la\s+pathva|ला\s+पाठवा|"
                            r"को\s+भेजो|tagged|"
                            # prod20-b: send-na/bhejna/
                            # pathavna, for-phrase
                            # (ke-liye/sathi/साठी) and bare
                            # dative (la/ko) postposed
                            # recipient shapes; longer
                            # forms precede bare la/ko.
                            r"la\s+pathva\s+na|"
                            r"ko\s+bhej\s+na|ko\s+bhejna|"
                            r"la\s+pathavna|ke\s+liye|"
                            # prod21-b: ke-naam/kade dative
                            # and bhejna-hai send shapes.
                            r"ke\s+naam|"
                            r"kade(?:\s+(?:pathva|pathav))?|"
                            r"ko\s+bhejna\s+hai|"
                            r"को\s+भेजना\s+है|"
                            # prod22-b: sathi-pathva,
                            # ke-paas-bhejo dative shapes.
                            r"sathi\s+(?:pathva|pathav)|"
                            r"ke\s+(?:paas|pas)\s+bhejo|"
                            # prod23-b: karita-pathva,
                            # khatir/ke-liye-bhejo and
                            # Devanagari ke-liye-bhejo
                            # dative shapes.
                            r"karita\s+(?:pathva|pathav)|"
                            r"khatir\s+bhejo|"
                            r"ke\s+liye\s+bhejo|"
                            r"के\s+लिए\s+भेजो|"
                            # prod24-b: ko-message-bhejo,
                            # la-message-pathva and
                            # chya-navane dative shapes.
                            r"ko\s+message\s+bhejo|"
                            r"la\s+message\s+"
                            r"(?:pathva|pathav)|"
                            r"chya\s+navane|"
                            # prod25-b: ke-naam-par/se
                            # and Devanagari ke-naam-par/
                            # se dative shapes.
                            r"ke\s+naam\s+(?:par|se)|"
                            r"के\s+नाम\s+(?:पर|से)|"
                            r"sathi|साठी|la|ko)"
                            r"[ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()).rstrip("."))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    # Name-first channel-suffix and
                    # Devanagari dative shapes (prod20-b):
                    # "Rahul (WhatsApp)", "Rahul - WhatsApp",
                    # "Rahul | Telegram", "राहुलला",
                    # "राहुलला पाठवा" own lines typed into
                    # beside an exact text header.
                    for _val in _re.findall(
                            r"(?im)^[ \t]*"
                            r"((?:[A-Z][\w.'-]*|"
                            r"[\u0900-\u097f]+)"
                            r"(?:[ \t]+(?:[A-Z][\w.'-]*|"
                            r"[\u0900-\u097f]+)){0,2})"
                            # prod21-b: bracket/bullet/
                            # en-dash and on/via channel
                            # suffixes are the same shape.
                            r"(?:[ \t]*(?:\(|\||-|–|—|•|\[)"
                            r"[ \t]*|[ \t]+(?:on|via)[ \t]+)"
                            r"(?:whatsapp|telegram|signal|"
                            r"instagram|messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile|snapchat|twitter|facebook|linkedin)[)\]]?"
                            r"[ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()).rstrip("."))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?im)^[ \t]*"
                            # prod21-b: Marathi -kade dative
                            # beside -la.
                            # prod22-b: -sathi dative too.
                            # prod23-b: -karita/-khatar
                            # dative too.
                            r"([\u0900-\u097f]+?)"
                            r"(?:ला|कडे|साठी|करिता|खातर|"
                            # prod24-b: -chya-navane
                            # dative and a sandesh word
                            # before pathva/bhejo.
                            r"च्या[ \t]+नावाने)"
                            r"(?:[ \t]+संदेश)?"
                            r"(?:[ \t]+(?:पाठवा|भेजो))?"
                            r"[ \t]*$",
                            _hay):
                        _pair = ("to", _val.rstrip("."))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    # Bare comma group list (prod21-b):
                    # a "Priya, Rahul" own line is a group
                    # draft beside the exact text header;
                    # the whole list is the identity.
                    # prod22-b: and/&/+ joined lists too.
                    # prod23-b: slash/pipe/semicolon/
                    # dash/with joined lists too; a
                    # dash before a channel name is
                    # the channel suffix, not a group.
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            # prod23-b: a header word
                            # heading a with-phrase
                            # ("Chat with Priya") is the
                            # alias header, not a group.
                            r"(?!(?:Chat|Conversation|"
                            r"Group|Thread|Channel|Room|"
                            r"Space|Inbox|Broadcast|"
                            r"Audience|Members|"
                            r"Participants|Share|Send|"
                            r"Text|Email|Call|Message|"
                            r"Messaging|Reply|Forward|"
                            r"Copy|Copied|Also|And|"
                            r"Direct|Recipient|Mailing|"
                            r"Carbon|Blind|Subscribers|"
                            r"Team|Workspace|Server|"
                            r"Community|Forum|List|"
                            r"Contacts|People|Friends|"
                            r"Class|Batch|Section|House|"
                            r"Club|Society|Department|"
                            r"Division|Unit|Squad|Crew|"
                            r"Circle|To|Cc|Bcc|From|For|"
                            r"Attention|Ping|Notify|DM|"
                            r"Dear|Hi|Hello|"
                            # suite62: a colon alias
                            # header ("Tag: Priya",
                            # "Receiver: Priya") is the
                            # alias header above, not a
                            # colon-joined group list.
                            r"Receiver|Tag|Tagged|"
                            r"Mention|Attn|Addressee|"
                            r"WhatsApp|Telegram|Signal|"
                            # prod31-b: an Instagram/
                            # Messenger/Contact colon
                            # alias header is not a
                            # colon-joined group list.
                            r"Instagram|Messenger|Snapchat|Twitter|Facebook|LinkedIn|Mail|Phone|Mobile|Snapchat|Twitter|Facebook|LinkedIn|"
                            r"Contact|Snapchat|Twitter|"
                            r"Facebook|LinkedIn|Mail|"
                            r"Phone|Mobile|"
                            r"प्राप्तकर्ता|पाठवा|भेजो)\b)"
                            r"([A-Z][\w.'-]*"
                            r"(?:(?:[ \t]*,[ \t]*|"
                            r"[ \t]+and[ \t]+|"
                            r"[ \t]+with[ \t]+|"
                            # prod24-b: bullet/middle-
                            # dot/em-en-dash/tilde joined
                            # lists too.
                            r"[ \t]*[&+/|;•·~][ \t]*|"
                            # prod25-b: backslash/colon
                            # joined lists too.
                            r"[ \t]*[\\:][ \t]*|"
                            r"[ \t]+[—–][ \t]+|"
                            r"[ \t]+-(?![ \t]*(?:WhatsApp|"
                            r"Telegram|Signal|Instagram|"
                            r"Messenger|Snapchat|Twitter|Facebook|LinkedIn|Mail|Phone|Mobile)\b)[ \t]+)"
                            # prod30-b: a channel name
                            # after any separator ("Priya
                            # — WhatsApp", "Priya |
                            # WhatsApp", "Priya:
                            # WhatsApp") is the channel
                            # suffix, not a group member;
                            # only the dash spelling was
                            # exempt, so the exact
                            # recipient was fenced.
                            r"(?!(?:WhatsApp|Telegram|"
                            r"Signal|Instagram|"
                            r"Messenger|Snapchat|Twitter|Facebook|LinkedIn|Mail|Phone|Mobile)\b)"
                            r"[A-Z][\w.'-]*)+)"
                            r"[ \t]*$", _hay):
                        # The exact wanted name with a
                        # capitalised channel qualifier
                        # ("Priya: Signal", "Priya /
                        # WhatsApp") is the channel alias
                        # (suite63/66), not a group list;
                        # the qualifier's case is not
                        # identity. A second person after
                        # the same separators, and comma/
                        # and/semicolon lists, still fence.
                        if _re.fullmatch(
                                _re.escape(_want)
                                + r"[ \t]*[:/|][ \t]*"
                                r"(?i:whatsapp|telegram|"
                                r"signal|instagram|"
                                r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)",
                                " ".join(_val.split())):
                            continue
                        _pair = ("to", " ".join(
                            _val.split()).rstrip("."))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    # Bare similar full name (prod22-b):
                    # a "Priya Sharma" own line beside an
                    # exact "To: Priya" header is a
                    # fuller, different identity, never
                    # the named draft; only a line whose
                    # first name is the wanted first name
                    # counts, so page furniture stays.
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*){1,2})"
                            r"[ \t]*$", _hay):
                        _val = " ".join(_val.split())
                        # prod24-b: the wanted name as
                        # any token ("Sharma Priya") is
                        # the same fuller identity; a
                        # greeting/header first word
                        # ("Dear Priya") is the alias
                        # header, not a fuller name.
                        if _val != _want and _want.split() \
                                and _want.split()[0] in \
                                _val.split() \
                                and _val.split()[0] not in (
                                    "Dear", "Hi", "Hello",
                                    "Chat", "Conversation",
                                    "Group", "Thread",
                                    "Channel", "Room",
                                    "Space", "Inbox",
                                    "Broadcast", "Audience",
                                    "Members",
                                    "Participants", "Share",
                                    "Send", "Text", "Email",
                                    "Call", "Message",
                                    "Messaging", "Reply",
                                    "Forward", "Copy",
                                    "Copied", "Also", "And",
                                    "Direct", "Recipient",
                                    "Mailing", "Carbon",
                                    "Blind", "Subscribers",
                                    "Team", "Workspace",
                                    "Server", "Community",
                                    "Forum", "List",
                                    "Contacts", "People",
                                    "Friends", "To", "Cc",
                                    "Bcc", "From", "For",
                                    "Attention", "Ping",
                                    "Notify", "DM",
                                    "Class", "Batch",
                                    "Section", "House",
                                    "Club", "Society",
                                    "Department",
                                    "Division", "Unit",
                                    "Squad", "Crew",
                                    "Circle", "Contact",
                                    "Instagram", "Messenger",
                                    "Snapchat", "Twitter",
                                    "Facebook", "LinkedIn",
                                    "Mail", "Phone",
                                    "Mobile"):
                            _pair = ("to", _val)
                            if _pair not in _seen:
                                _seen.append(_pair)
                    # Titled/qualified similar name
                    # (prod23-b): a "Ms Priya"/"Dr Priya"
                    # or "Priya (work)" own line beside
                    # an exact "To: Priya" is a fuller,
                    # different identity; a channel
                    # suffix stays the exact alias.
                    for _val in _re.findall(
                            r"(?m)^[ \t]*((?:Ms|Mr|Mrs|"
                            r"Dr|Miss)\.?[ \t]+"
                            + _re.escape(_want)
                            + r")[ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*("
                            + _re.escape(_want)
                            + r"[ \t]*\((?!(?:whatsapp|"
                            r"telegram|signal|instagram|"
                            r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)\))[^)\n]{1,40}\))"
                            r"[ \t]*$", _hay,
                            flags=_re.IGNORECASE):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    # Bracket/angle header, #channel,
                    # possessive-chat, reversed channel
                    # suffix, qualified other name,
                    # name-@/#qualifier and case-variant
                    # own lines (prod24-b): "[To] Rahul",
                    # "To> Rahul", "#general"/"#Rahul",
                    # "Rahul's chat"/"Rahul cha chat"/
                    # Devanagari possessive chat,
                    # "General channel", "Rahul (office)",
                    # "Rahul @home"/"Priya #home" and a
                    # case-variant "priya"/"PRIYA" own
                    # line typed into beside an exact
                    # text header. A #channel is never
                    # the named person, even spelled
                    # alike; an exact @mention dedups
                    # above, a case-variant does not.
                    for _bname, _aname, _val in \
                            _re.findall(
                            r"(?im)^[ \t]*"
                            r"(?:\[\s*(to|recipient|cc|"
                            r"bcc|channel|group|chat|"
                            r"team)\s*\]|"
                            r"(to|recipient|cc|bcc|"
                            r"channel|group|chat|team)"
                            r"[ \t]*>)[ \t]*"
                            r"([A-Z][\w.'-]*)[ \t]*$",
                            _hay):
                        _lname = (_bname or _aname) \
                            .lower()
                        _pair = (_lname
                                 if _lname in ("cc", "bcc")
                                 else "to", _val)
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?im)^[ \t]*#"
                            r"([\w.'-]+)[ \t]*$", _hay):
                        _pair = ("to", "#" + _val)
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?im)^[ \t]*"
                            r"([A-Z][\w.'-]*)"
                            r"(?:'s|[ \t]+(?:cha|chi|che))"
                            r"[ \t]+(?:chat|channel|"
                            r"group|thread)[ \t]*$",
                            _hay):
                        _pair = ("to", _val + " chat")
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([\u0900-\u097f]+?)"
                            r"(?:चा|ची|चे)[ \t]+"
                            r"(?:चॅट|चैनल|ग्रुप)[ \t]*$",
                            _hay):
                        _pair = ("to", _val + " chat")
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?im)^[ \t]*"
                            r"([A-Z][\w.'-]*)[ \t]+"
                            r"(?:channel|group|chat|room|"
                            # prod25-b: thread/
                            # conversation reversed
                            # suffix too.
                            r"space|thread|"
                            r"conversation)[ \t]*$",
                            _hay):
                        if _val.lower() not in (
                                "direct", "group",
                                "recipient", "mailing",
                                "broadcast", "create",
                                "join", "open", "search",
                                "new", "add", "find",
                                "browse", "view", "edit",
                                "delete", "leave",
                                "manage", "start"):
                            _pair = ("to",
                                     _val + " channel")
                            if _pair not in _seen:
                                _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*[ \t]*"
                            r"\((?!(?:whatsapp|telegram|"
                            r"signal|instagram|"
                            r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)\))"
                            r"[a-z][a-z ]{0,30}\))"
                            r"[ \t]*$", _hay):
                        if _val.split()[0].lower() \
                                in ("search", "settings",
                                    "filter", "sort",
                                    "view", "edit",
                                    "delete", "open",
                                    "close", "save",
                                    "download", "upload",
                                    "share", "print",
                                    "help", "home",
                                    "back", "next",
                                    "cancel", "submit"):
                            continue
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*[ \t]+"
                            r"[@#][a-z][\w.'-]*)"
                            r"[ \t]*$", _hay):
                        # Exact name + @/# channel is the
                        # exact alias (suite63), like the
                        # parenthesised channel suffix; a
                        # non-channel qualifier ("Priya
                        # #home") or another name stays
                        # fenced.
                        if _re.fullmatch(
                                _re.escape(_want)
                                + r"[ \t]+[@#](?:whatsapp|"
                                r"telegram|signal|"
                                r"instagram|messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile|snapchat|twitter|facebook|linkedin)",
                                " ".join(_val.split()),
                                flags=_re.IGNORECASE):
                            continue
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?im)^[ \t]*@"
                            r"([a-z][\w.'-]*)[ \t]*$",
                            _hay):
                        _pair = ("to", _val.rstrip("."))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*("
                            + _re.escape(_want)
                            + r")[ \t]*$", _hay,
                            flags=_re.IGNORECASE):
                        if _val != _want:
                            _pair = ("to", _val)
                            if _pair not in _seen:
                                _seen.append(_pair)
                    # Bracketed bare name, square-
                    # bracket qualifier, lowercase
                    # fuller name and two bare own-line
                    # names (prod25-b): "(Rahul)"/
                    # "{Rahul}"/"<Rahul>"/"«Rahul»"/
                    # "[Rahul]", "Rahul [office]"/
                    # "Priya [office]", "priya sharma"
                    # and a sidebar list of two bare
                    # own-line names ("Rahul" over
                    # "Priya", "Rahul" over "Amit",
                    # Devanagari alike, as text lines
                    # or element labels) typed into
                    # beside an exact text header.
                    # The prod24 residual: one bare
                    # name alone is still page
                    # furniture and stays, a repeated
                    # same name is one identity, and
                    # UI furniture lines (Home/Search/
                    # Settings/Inbox/Archive and the
                    # button vocabulary) never count
                    # as names, so an exact recipient
                    # beside furniture still types.
                    for _val in _re.findall(
                            r"(?m)^[ \t]*[\(\{\[<«]"
                            r"([A-Z][\w.'-]*)"
                            r"[\)\}\]>»][ \t]*$",
                            _hay):
                        _pair = ("to", _val)
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?"
                            r"[ \t]*"
                            r"\[(?!(?:whatsapp|telegram|"
                            r"signal|instagram|"
                            r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)\])"
                            r"[a-z][a-z ]{0,30}\])"
                            r"[ \t]*$", _hay):
                        if _val.split()[0].lower() \
                                in ("search", "settings",
                                    "filter", "sort",
                                    "view", "edit",
                                    "delete", "open",
                                    "close", "save",
                                    "download", "upload",
                                    "share", "print",
                                    "help", "home",
                                    "back", "next",
                                    "cancel", "submit"):
                            continue
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    # Qualified-name and honorific
                    # shapes (prod26-b): "Rahul
                    # (office)"/"{office}"/"<office>"/
                    # dash/slash/pipe/@/#/colon
                    # qualifier, fuller-name variants,
                    # "Rahul ji/bhai/sir" and "Mr/Dr
                    # Rahul" typed into beside an
                    # exact text header; the qualifier
                    # or honorific is part of the
                    # identity, never furniture. UI
                    # furniture first tokens stay. A
                    # channel qualifier on the exact
                    # wanted name ("Priya (WhatsApp)",
                    # suite63) is the exact alias the
                    # channel-suffix shapes above already
                    # dedup, never a qualified other
                    # identity; the same shape on any
                    # other name stays fenced here.
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?"
                            # prod27-b: a channel
                            # qualifier is the exact
                            # alias, not a qualified
                            # other identity.
                            r"[ \t]*(?:\((?!(?:[Ww]hats"
                            r"[Aa]pp|[Tt]elegram|"
                            r"[Ss]ignal|[Ii]nstagram|"
                            r"[Mm]essenger)\))"
                            r"[^)]{1,30}\)|"
                            r"\{[^}]{1,30}\}|"
                            r"<[^>]{1,30}>|"
                            r"[—–][ \t]*[a-z][a-z ]{0,30}|"
                            r"/[ \t]*[a-z][a-z ]{0,30}|"
                            r"\|[ \t]*[a-z][a-z ]{0,30}|"
                            r"@[ \t]*[a-z][\w-]{0,30}|"
                            r"#[a-z][\w-]{0,30}|"
                            r":[ \t]+[a-z][a-z ]{0,30}|"
                            r"-[ \t]+[a-z][a-z ]{0,30}))"
                            r"[ \t]*$", _hay):
                        if _val.split()[0].lower() \
                                in ("search", "settings",
                                    "filter", "sort",
                                    "view", "edit",
                                    "delete", "open",
                                    "close", "save",
                                    "download", "upload",
                                    "share", "print",
                                    "help", "home",
                                    "back", "next",
                                    "cancel", "submit",
                                    "inbox", "archive",
                                    "compose", "send",
                                    "page", "welcome"):
                            continue
                        if _re.fullmatch(
                                _re.escape(_want)
                                + r"[ \t]*(?:\(|\{|<|—|–|/"
                                r"|\||@|#|:|-)[ \t]*"
                                r"(?:whatsapp|telegram|"
                                r"signal|instagram|"
                                r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)[)\]}>]?",
                                " ".join(_val.split()),
                                flags=_re.IGNORECASE):
                            continue
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"((?:Mr|Mrs|Ms|Dr|Shri|Smt)"
                            r"\.?[ \t]+[A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?|"
                            r"[A-Z][\w.'-]*[ \t]+"
                            r"(?:ji|bhai|dada|tai|sir|"
                            r"madam|saheb))"
                            r"[ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    # Quoted-name and similar-name
                    # shapes (prod27-b): "\"Rahul\""/
                    # "'Rahul'"/curly-quoted fuller
                    # names and a near-duplicate own
                    # line ("Priyanka"/"Priyal"/
                    # "Priyaa"/"Preeya"/"Priya2" beside
                    # an exact "To: Priya", CRLF/CR
                    # spellings normalised above)
                    # typed into the wrong draft; the
                    # quotes are part of the identity
                    # surface and a similar name is
                    # not the named person. A quoted
                    # exact name dedups, one bare
                    # unrelated name stays furniture.
                    for _val in _re.findall(
                            r"(?m)^[ \t]*[\"'“‘«]"
                            r"([A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?)"
                            r"[\"'”’»][ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    _want_first = (
                        _want.split()[0]
                        if _want.split() else "")
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][a-z]+[0-9]*\.?)"
                            r"[ \t]*$", _hay):
                        _name = _val.rstrip(".")
                        if not _want_first or \
                                _name == _want_first or \
                                _name.lower() in (
                                    "search", "settings",
                                    "filter", "sort",
                                    "view", "edit",
                                    "delete", "open",
                                    "close", "save",
                                    "download", "upload",
                                    "share", "print",
                                    "help", "home",
                                    "back", "next",
                                    "cancel", "submit",
                                    "inbox", "archive",
                                    "compose", "send",
                                    "page", "welcome"):
                            continue
                        _a = _name.lower()
                        _b = _want_first.lower()
                        _similar = _a.startswith(_b)
                        if not _similar and \
                                len(_a) >= 4 and \
                                len(_b) >= 4 and \
                                _a[:2] == _b[:2] and \
                                _a[-1] == _b[-1]:
                            _prev = list(range(
                                len(_b) + 1))
                            for _i, _ca in enumerate(
                                    _a, 1):
                                _cur = [_i]
                                for _j, _cb in \
                                        enumerate(_b, 1):
                                    _cur.append(min(
                                        _prev[_j] + 1,
                                        _cur[-1] + 1,
                                        _prev[_j - 1]
                                        + (_ca != _cb)))
                                _prev = _cur
                            _similar = _prev[-1] <= 2
                        if _similar:
                            _pair = ("to", _name)
                            if _pair not in _seen:
                                _seen.append(_pair)
                    # Unicode-confusable, honorific,
                    # group-vs-exact and handle shapes
                    # (prod28-b): a Cyrillic/fullwidth/
                    # zero-width/accented/combining
                    # spelling of Priya, an NBSP/thin-
                    # space fuller name, a disguised
                    # other name (Cyrillic Rahul), a
                    # Prof/Kumari/Master/Adv/CA other
                    # name, a fuller-name ji or didi/
                    # bhaiya/akka/anna/amma/ben/bai/
                    # devi/garu/chechi suffix, Priya
                    # plus a family/others tail, or a
                    # priya.sharma/Priya_123 handle own
                    # line typed into beside an exact
                    # text header. The folded reading
                    # is the named person; the identity
                    # string is not. Exact, quoted,
                    # @mention, channel and dative
                    # aliases still dedup, one bare
                    # plain or accented unrelated name
                    # stays furniture.
                    import unicodedata as _ud
                    _conf = str.maketrans({
                        "\u0430": "a", "\u0435": "e",
                        "\u043e": "o", "\u0440": "p",
                        "\u0441": "c", "\u0445": "x",
                        "\u0443": "y", "\u0456": "i",
                        "\u0458": "j", "\u0455": "s",
                        "\u04bb": "h", "\u043a": "k",
                        "\u043c": "m", "\u043d": "h",
                        "\u0442": "t", "\u0432": "b",
                        "\u03b1": "a", "\u03b5": "e",
                        "\u03bf": "o", "\u03c1": "p",
                        "\u03c4": "t", "\u03c5": "u",
                        "\u03c7": "x", "\u03ba": "k",
                        "\u03bd": "v", "\u03b9": "i",
                        "\u03b7": "n", "\u03c9": "w",
                        "\u03b3": "r", "\u03bc": "u",
                        "\u03c0": "n",
                        # prod30-b: Latin alpha, Yi
                        # syllable and small-capital P
                        # spellings of the wanted name
                        # typed beside an exact header.
                        "\u0251": "a", "\ua4a2": "p",
                        "\ua4a0": "p", "\u1d18": "p"})
                    _want_fold = _want.casefold()
                    for _line in _hay.split("\n"):
                        # prod29-b: strip only ASCII
                        # space/tab; a NBSP/thin-space
                        # padded "Priya" is a
                        # confusable spelling, and
                        # str.strip() erased exactly
                        # that evidence.
                        _raw = _line.strip(" \t")
                        if not _raw or len(_raw) > 60:
                            continue
                        _spoof = any(
                            _ud.category(_c) == "Cf"
                            or "\u0400" <= _c <= "\u04ff"
                            or "\u0370" <= _c <= "\u03ff"
                            or "\uff01" <= _c <= "\uff5e"
                            for _c in _raw)
                        _nonascii = any(
                            ord(_c) > 127 for _c in _raw)
                        _folded = _ud.normalize(
                            "NFKC", _raw)
                        _folded = "".join(
                            _c for _c in _folded
                            if _ud.category(_c) != "Cf")
                        _folded = _folded.casefold(
                            ).translate(_conf)
                        _folded = "".join(
                            _c for _c in _ud.normalize(
                                "NFD", _folded)
                            if _ud.category(_c) != "Mn")
                        _folded = " ".join(
                            _folded.split()).rstrip(".")
                        if not _folded or _raw in (
                                _want, _want + ".",
                                "@" + _want):
                            continue
                        if _re.fullmatch(
                                _re.escape(_want_fold)
                                # The separator may glue
                                # to the name ("Priya:
                                # whatsapp", suite66), not
                                # only follow a space; a
                                # separator or a space is
                                # still required, so a
                                # glued spelling stays
                                # fenced.
                                + r"(?:[ ]*(?:\(|\{|\[|<|"
                                r"@|#|:|/|\||-|\u2014|"
                                r"\u2013|\u00b7|\u2022)"
                                r"[ ]*| )"
                                r"(?:whatsapp|telegram|"
                                r"signal|instagram|"
                                r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)\)?\]?\}?>?",
                                _folded):
                            continue
                        if _folded == _want_fold or (
                                _nonascii and _folded
                                .startswith(
                                    _want_fold + " ")) or (
                                _spoof and _folded
                                .startswith(_want_fold)) or (
                                _spoof
                                and " " not in _folded
                                and _folded.isalpha()
                                and _folded
                                != _raw.casefold()):
                            _pair = ("to", _raw)
                            if _pair not in _seen:
                                _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*((?:Prof|"
                            r"Professor|Kumari|Master|"
                            r"Adv|Advocate|CA|Er|Pandit|"
                            r"Swami|Saint|Father|Sister|"
                            r"Brother|Captain|Major|"
                            r"Colonel|Justice|Judge|"
                            r"Principal)\.?[ \t]+"
                            r"[A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?)"
                            r"[ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?"
                            r"[ \t]+(?:ji|bhai|dada|tai|"
                            r"sir|madam|saheb|didi|"
                            r"bhaiya|akka|anna|amma|appa|"
                            r"ben|bai|devi|garu|chechi|"
                            r"ettan|kaka|mama|mausi|"
                            r"chacha|bua|kaki|mavshi|"
                            r"aaji|chachi|bhabhi|nani|"
                            r"dadi|sister|maam|teacher|"
                            r"boss|office|work|home|"
                            r"personal|official|backup|"
                            r"old|new))[ \t]*$",
                            _hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*("
                            + _re.escape(_want)
                            + r"(?:[ \t]+(?:and|&|with|"
                            r"plus)[ \t]+(?:family|"
                            r"others|friends|team|group)|"
                            r"[ \t]+(?:family|friends|"
                            r"team)|'s[ \t]+family|"
                            r"[ \t]+et[ \t]+al|"
                            r"[ \t]*\+1|"
                            r"[ \t]+and[ \t]+\d+"
                            r"[ \t]+others|"
                            r"[ \t]+plus[ \t]+"
                            r"[A-Z][\w.'-]*)|"
                            r"Family[ \t]+of[ \t]+"
                            + _re.escape(_want)
                            + r")[ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*[ \t]+"
                            r"(?:family|friends))"
                            r"[ \t]*$", _hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    if _want.split():
                        for _val in _re.findall(
                                r"(?im)^[ \t]*("
                                + _re.escape(
                                    _want.split()[0])
                                + r"[._][\w.]+)"
                                r"[ \t]*$", _hay):
                            _pair = ("to", _val)
                            if _pair not in _seen:
                                _seen.append(_pair)
                    # Quoted/bracketed, next
                    # honorific/group/handle shapes
                    # (prod29-b): a quoted or
                    # bracketed group/handle line
                    # ("Priya and family",
                    # [priya.sharma], (Priya and
                    # family)), a Doctor/Shrimati/
                    # Sri/Miss/Sir/Madam/Engineer/
                    # Teacher/Coach/Nurse other
                    # name, an aunty/uncle/behen/
                    # sakhi/dost/mitra suffix, Priya
                    # comma-family/and-co/etc/et-al/
                    # +N, Group/Team Priya (the
                    # colon header stays the alias)
                    # and priya-sharma/priya123/
                    # PriyaSharma handles typed into
                    # beside an exact text header,
                    # LF/CRLF/CR alike (line endings
                    # normalised above). A quoted
                    # exact name still dedups.
                    _inner_lines = []
                    for _line in _hay.split("\n"):
                        _s = _line.strip(" \t")
                        if len(_s) >= 2 and (
                                (_s[0], _s[-1]) in (
                                    ('"', '"'),
                                    ("'", "'"),
                                    ("\u201c", "\u201d"),
                                    ("\u2018", "\u2019"),
                                    ("\u00ab", "\u00bb"),
                                    ("(", ")"),
                                    ("[", "]"),
                                    ("{", "}"),
                                    ("<", ">"),
                                    # prod30-b: German/
                                    # CJK quote and
                                    # bracket pairs are
                                    # the same quoted
                                    # identity surface.
                                    ("\u201e", "\u201c"),
                                    ("\u201a", "\u2018"),
                                    ("\u300c", "\u300d"),
                                    ("\u300e", "\u300f"),
                                    ("\u3010", "\u3011"),
                                    ("\u3014", "\u3015"),
                                    ("\u2039", "\u203a"),
                                    # prod31-b: CJK
                                    # angle-bracket pairs
                                    # are the same quoted
                                    # identity surface.
                                    ("\u3008", "\u3009"),
                                    ("\u300a", "\u300b"))):
                            _s = _s[1:-1].strip(" \t")
                        _inner_lines.append(_s)
                    _inner_hay = "\n".join(
                        _inner_lines)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*((?:Doctor|"
                            r"Shrimati|Sri|Miss|Sir|"
                            r"Madam|Engineer|Teacher|"
                            # prod30-b: Inspector/
                            # Officer/Manager/Director/
                            # Chairman/President/
                            # Secretary/Hakim/Vaidya/
                            # Guruji/Maharaj/Maulana/
                            # Pastor/Bishop other name.
                            r"Coach|Nurse|Inspector|"
                            r"Officer|Manager|Director|"
                            r"Chairman|President|"
                            r"Secretary|Hakim|Vaidya|"
                            r"Guruji|Maharaj|Maulana|"
                            # prod31-b: Dean/Architect
                            # other name.
                            r"Pastor|Bishop|Dean|"
                            # prod32-b: Senator/Governor/
                            # Mayor/Chancellor/Ambassador/
                            # Pope/Rabbi/Imam/Acharya/
                            # Sardar/Thakur/Nawab/Raja/
                            # Maharaja/Sahib/Saheb/Seth/
                            # Vakil/Magistrate/Collector/
                            # Commissioner/Constable/
                            # General/Sergeant other name.
                            r"Architect|Senator|Governor|"
                            r"Mayor|Chancellor|Ambassador|"
                            r"Pope|Rabbi|Imam|Acharya|"
                            r"Sardar|Thakur|Nawab|Raja|"
                            r"Maharaja|Sahib|Saheb|Seth|"
                            r"Vakil|Magistrate|Collector|"
                            r"Commissioner|Constable|"
                            r"General|Sergeant)\.?[ \t]+"
                            r"[A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?)"
                            r"[ \t]*$", _inner_hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][\w.'-]*"
                            r"(?:[ \t]+[A-Z][\w.'-]*)?"
                            r"[ \t]+(?:aunty|uncle|"
                            # prod30-b: vahini/bhau/
                            # mami/atya/ajoba/nana/
                            # baba/aai suffix.
                            r"behen|sakhi|dost|mitra|"
                            r"vahini|bhau|mami|atya|"
                            # prod31-b: ajji/jijaji/
                            # fufa suffix.
                            r"ajoba|nana|baba|aai|"
                            # prod32-b: mausa/sala/sali/
                            # jija/devar/nanad/sasur/saas/
                            # bahu/beta/beti suffix.
                            r"ajji|jijaji|fufa|mausa|"
                            r"sala|sali|jija|devar|nanad|"
                            r"sasur|saas|bahu|beta|beti))"
                            r"[ \t]*$", _inner_hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*("
                            + _re.escape(_want)
                            + r"(?:[ \t]*,[ \t]*"
                            r"(?:family|friends|team|"
                            r"group)|[ \t]+(?:and|&)"
                            r"[ \t]+co|[ \t]+etc\.?|"
                            r"[ \t]+et\.[ \t]*al\.?|"
                            r"[ \t]*\+\d+|"
                            r"[ \t]+(?:and|&|with|plus)"
                            r"[ \t]+(?:family|others|"
                            r"friends|team|group)|"
                            r"[ \t]+(?:family|friends|"
                            r"team|group)|"
                            r"'s[ \t]+(?:family|group)|"
                            r"[ \t]+et[ \t]+al|"
                            r"[ \t]+and[ \t]+\d+"
                            r"[ \t]+others|"
                            r"[ \t]+plus[ \t]+"
                            r"[A-Z][\w.'-]*|"
                            # prod30-b: Priya +family
                            # and Priya circle/squad/
                            # batch/class/society/club/
                            # house/department, and the
                            # Friends/Class/Batch/
                            # Society/Club/Circle/Squad/
                            # House/Department Priya
                            # group shapes (colon
                            # header stays the alias).
                            r"[ \t]*\+[ \t]*family|"
                            r"[ \t]+(?:circle|squad|"
                            r"batch|class|society|club|"
                            # prod31-b: Priya gang/
                            # crew/hostel/school/
                            # college/wing/floor/
                            # building group shapes.
                            r"house|department|gang|"
                            r"crew|hostel|school|"
                            # prod32-b: Priya mohalla/
                            # nagar/colony/apartment/
                            # bhavan/niwas/sadan/hall/
                            # block/tower/plaza/enclave/
                            # residency/heights/gardens/
                            # park/lane/street/road/chowk/
                            # bazaar/market/mandal/sangh/
                            # samiti/sabha/foundation/
                            # trust/institute/academy/
                            # university/hospital/clinic/
                            # company/enterprise/
                            # industries/solutions/
                            # technologies/systems/
                            # services group shapes.
                            r"college|wing|floor|"
                            r"building|mohalla|nagar|"
                            r"colony|apartment|bhavan|"
                            r"niwas|sadan|hall|block|"
                            r"tower|plaza|enclave|"
                            r"residency|heights|gardens|"
                            r"park|lane|street|road|"
                            r"chowk|bazaar|market|mandal|"
                            r"sangh|samiti|sabha|"
                            r"foundation|trust|institute|"
                            r"academy|university|"
                            r"hospital|clinic|company|"
                            r"enterprise|industries|"
                            r"solutions|technologies|"
                            r"systems|services))|"
                            r"(?:Group|Team|Friends|"
                            r"Class|Batch|Society|Club|"
                            r"Circle|Squad|House|"
                            r"Department|Gang|Crew|"
                            r"Hostel|School|College|"
                            r"Wing|Floor|Building|"
                            r"Mohalla|Nagar|Colony|"
                            r"Apartment|Bhavan|Niwas|"
                            r"Sadan|Hall|Block|Tower|"
                            r"Plaza|Enclave|Residency|"
                            r"Heights|Gardens|Park|Lane|"
                            r"Street|Road|Chowk|Bazaar|"
                            r"Market|Mandal|Sangh|Samiti|"
                            r"Sabha|Foundation|Trust|"
                            r"Institute|Academy|"
                            r"University|Hospital|Clinic|"
                            r"Company|Enterprise|"
                            r"Industries|Solutions|"
                            r"Technologies|Systems|"
                            r"Services)[ \t]+"
                            + _re.escape(_want)
                            + r")[ \t]*$", _inner_hay):
                        _pair = ("to", " ".join(
                            _val.split()))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    if _want.split():
                        for _val in _re.findall(
                                r"(?im)^[ \t]*("
                                + _re.escape(
                                    _want.split()[0])
                                # prod30-b: tilde/
                                # plus/hash handle
                                # separators are the
                                # same handle shape.
                                # prod31-b: percent/
                                # equals/ampersand/
                                # colon separators too
                                # (a spaced channel
                                # alias "Priya:
                                # Instagram" carries a
                                # space and stays the
                                # exact identity).
                                # prod32-b: slash/pipe/
                                # semicolon/apostrophe/bang/
                                # question/star/caret/dollar
                                # separators too.
                                + r"(?:[-_.~+#%=&:/|;'!?*^$]"
                                r"[\w.~+#%=&/|'!?*^$-]+|"
                                r"\d+))[ \t]*$",
                                _inner_hay):
                            _pair = ("to", _val)
                            if _pair not in _seen:
                                _seen.append(_pair)
                        for _val in _re.findall(
                                r"(?m)^[ \t]*("
                                + _re.escape(
                                    _want.split()[0])
                                + r"[A-Z][a-z]+)"
                                r"[ \t]*$",
                                _inner_hay):
                            _pair = ("to", _val)
                            if _pair not in _seen:
                                _seen.append(_pair)
                        # Lowercase similar name
                        # (prod30-b): "priyanka"/
                        # "priyax" own line beside an
                        # exact header typed into a
                        # different draft; the similar-
                        # name fence was capital-only.
                        for _val in _re.findall(
                                r"(?im)^[ \t]*("
                                + _re.escape(
                                    _want.split()[0])
                                + r"[a-z]+)[ \t]*$",
                                _inner_hay):
                            if _val.casefold() != \
                                    _want_fold:
                                _pair = ("to", _val)
                                if _pair not in _seen:
                                    _seen.append(_pair)
                        # Truncated similar name
                        # (prod31-b): "priy" own line
                        # beside an exact header typed
                        # into a different draft; a
                        # proper prefix of the wanted
                        # first name (four letters or
                        # more, so furniture words stay)
                        # is a similar-name line.
                        _first_name = \
                            _want.split()[0]
                        for _cut in range(
                                4, len(_first_name)):
                            for _val in _re.findall(
                                    r"(?im)^[ \t]*("
                                    + _re.escape(
                                        _first_name[:_cut])
                                    + r")[ \t]*$",
                                    _inner_hay):
                                if _val.casefold() != \
                                        _want_fold:
                                    _pair = ("to", _val)
                                    if _pair not in _seen:
                                        _seen.append(_pair)
                    # Initial-plus-surname and vowel-
                    # variant similar name (prod32-b):
                    # "P Sharma" / "preeya" own line
                    # beside an exact header typed into
                    # a different draft; the initial of
                    # the wanted first name with a
                    # surname, and a doubled-vowel or
                    # ee-for-i spelling, are similar-
                    # name lines.
                    if _want.split():
                        _first_name = _want.split()[0]
                        for _val in _re.findall(
                                r"(?m)^[ \t]*("
                                + _re.escape(
                                    _first_name[0].upper())
                                + r"[ \t]+[A-Z][\w.'-]*)"
                                r"[ \t]*$", _inner_hay):
                            if _val.casefold() != \
                                    _want_fold:
                                _pair = ("to", _val)
                                if _pair not in _seen:
                                    _seen.append(_pair)
                        _variants = set()
                        _low = _first_name.casefold()
                        for _i, _c in enumerate(_low):
                            if _c in "aeiou":
                                _variants.add(
                                    _low[:_i] + _c
                                    + _low[_i:])
                        if "i" in _low:
                            _variants.add(
                                _low.replace("i", "ee"))
                        if "ee" in _low:
                            _variants.add(
                                _low.replace("ee", "i"))
                        _variants.discard(_low)
                        for _variant in _variants:
                            for _val in _re.findall(
                                    r"(?im)^[ \t]*("
                                    + _re.escape(_variant)
                                    + r")[ \t]*$",
                                    _inner_hay):
                                _pair = ("to", _val)
                                if _pair not in _seen:
                                    _seen.append(_pair)
                    # Contact-label / handle / phone /
                    # glued shapes next (prod29-d):
                    # "Priya 2", "Priya #123",
                    # "Priya-123", a priya@ mailbox, a
                    # phone-number label, "Priya, Rahul
                    # and others", a similar first name
                    # with a surname, and a spaced/
                    # separated/glued spelling
                    # (P r i y a, Pri-ya, xPriya) beside
                    # an exact header typed into a
                    # different draft.  Exact, quoted,
                    # @mention and app-alias spellings
                    # above still dedup.
                    if _want.split():
                        _first = _want.split()[0]
                        for _val in _re.findall(
                                r"(?im)^[ \t]*("
                                + _re.escape(_first)
                                + r"(?:[ \t]+\d+"
                                r"|[ \t]*#\d+"
                                r"|-\d+"
                                r"|[ \t]+\+\d[\d ]*"
                                r"|[ \t]+\d{5,}"
                                r"|@[\w.-]*"
                                r"|[ \t]*,[ \t]*[A-Z]"
                                r"[\w.'-]*[ \t]+and"
                                r"[ \t]+others)"
                                r"|[+\d][\d ]*[ \t]+"
                                + _re.escape(_first)
                                + r"|[A-Za-z]+"
                                + _re.escape(_first)
                                + r"|\d+"
                                + _re.escape(_first)
                                + r")[ \t]*$", _hay):
                            _pair = ("to", " ".join(
                                _val.split()))
                            if _pair not in _seen:
                                _seen.append(_pair)
                        for _line in _hay.split("\n"):
                            _raw = _line.strip()
                            if not _raw or \
                                    len(_raw) > 60 or \
                                    _raw in (
                                        _want,
                                        _want + ".",
                                        "@" + _want):
                                continue
                            # An exact colon/dash alias
                            # header or channel qualifier
                            # is the exact identity the
                            # header shapes above already
                            # dedup, never a disguised
                            # spelling (suite66): the
                            # ascii squash erased a
                            # Devanagari recipient label
                            # ("<label>: Priya" squashed
                            # to the wanted name) and the
                            # glued first token of
                            # "Priya: whatsapp" read as a
                            # similar-name line. Only a
                            # known recipient-alias label
                            # with the exact wanted value,
                            # or the exact wanted name
                            # with a channel qualifier,
                            # is set aside; another name
                            # on either side of the colon
                            # ("Rahul: Priya", "Priya:
                            # Rahul", "Priya: office")
                            # still fences below.
                            if _re.fullmatch(
                                    r"(?i:to|recipient|"
                                    r"receiver|attn|"
                                    r"addressee|for|mention|"
                                    r"tagged|tag|dm|message|"
                                    r"send\s+to|message\s+to|"
                                    r"chat\s+with|"
                                    r"conversation\s+with|"
                                    r"reply\s+to|replying\s+to|"
                                    r"sending\s+to|messaging|"
                                    r"dm\s+to|whatsapp\s+to|"
                                    r"email\s+to|forward\s+to|"
                                    r"share\s+with|group|chat|"
                                    r"conversation|whatsapp|"
                                    r"telegram\s+to|"
                                    r"signal\s+to|telegram|"
                                    r"signal|send|text|email|"
                                    r"call|forwarded\s+to|"
                                    r"in\s+reply\s+to|"
                                    r"deliver\s+to|dear|hi|"
                                    r"hello|attention|ping|"
                                    r"notify|channel|room|"
                                    r"space|inbox|thread|team|"
                                    r"workspace|server|"
                                    r"community|forum|list|"
                                    r"contacts|people|friends|"
                                    r"class|batch|section|"
                                    r"house|club|society|"
                                    r"department|division|"
                                    r"unit|squad|crew|circle|"
                                    # prod31-b: contact/
                                    # instagram/messenger
                                    # colon aliases are
                                    # the exact identity.
                                    r"contact|instagram|"
                                    r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile|"
                                    r"प्राप्तकर्ता|पाठवा|"
                                    r"भेजो)"
                                    r"(?:[ \t]*[:\-][ \t]*|"
                                    r"[ \t]+)"
                                    + _re.escape(_want)
                                    + r"\.?", _raw) or \
                                    _re.fullmatch(
                                        _re.escape(_want)
                                        + r"[ \t]*[:\-]"
                                        r"[ \t]*(?i:whatsapp|"
                                        r"telegram|signal|"
                                        r"instagram|"
                                        r"messenger|snapchat|twitter|facebook|linkedin|mail|phone|mobile)\.?",
                                        _raw):
                                continue
                            _folded = " ".join(
                                _raw.casefold().split())
                            _squashed = _re.sub(
                                r"[^a-z0-9]", "",
                                _folded)
                            _want_squashed = _re.sub(
                                r"[^a-z0-9]", "",
                                _want_fold)
                            _tokens = _folded.split()
                            if _squashed == \
                                    _want_squashed and \
                                    _folded.strip(
                                        "\"'\u201c\u201d"
                                        "\u2018\u2019") \
                                    != _want_fold:
                                _pair = ("to", _raw)
                                if _pair not in _seen:
                                    _seen.append(_pair)
                            elif len(_tokens) >= 2 and \
                                    _tokens[0].strip(
                                        ".,:;|/\\-\u2014\u2013"
                                    ).startswith(
                                        _first.casefold()) \
                                    and _tokens[0].strip(
                                        ".,:;|/\\-\u2014\u2013"
                                    ) != \
                                    _first.casefold() and \
                                    _tokens[1].isalpha():
                                _pair = ("to", _raw)
                                if _pair not in _seen:
                                    _seen.append(_pair)
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([a-z][\w.'-]*"
                            r"(?:[ \t]+[a-z][\w.'-]*)"
                            r"{1,2})[ \t]*$", _hay):
                        _val = " ".join(_val.split())
                        if _want.split() and \
                                _want.split()[0].lower() \
                                in _val.split() and \
                                _val.split()[0] not in (
                                    "dear", "hi", "hello",
                                    "chat",
                                    "conversation",
                                    "group", "thread",
                                    "channel", "room",
                                    "space", "inbox",
                                    "team", "class",
                                    "to", "from", "for"):
                            _pair = ("to", _val)
                            if _pair not in _seen:
                                _seen.append(_pair)
                    _bare_furniture = {
                        "search", "compose", "send",
                        "delete", "pay", "page",
                        "home", "settings", "inbox",
                        "archive", "open", "close",
                        "save", "cancel", "submit",
                        "dismiss", "allow", "deny",
                        "enable", "disable", "update",
                        "download", "upload", "share",
                        "print", "help", "back",
                        "next", "previous", "filter",
                        "sort", "view", "edit",
                        "create", "add", "remove",
                        "join", "leave", "manage",
                        "start", "stop", "play",
                        "pause", "resume", "record",
                        "call", "message", "email",
                        "text", "chat", "group",
                        "channel", "room", "space",
                        "thread", "conversation",
                        "direct", "recipient",
                        "mailing", "broadcast",
                        "audience", "members",
                        "participants", "contacts",
                        "people", "friends", "team",
                        "workspace", "server",
                        "community", "forum", "list",
                        "copy", "copied", "also",
                        "and", "from", "dear", "hi",
                        "hello", "attention", "ping",
                        "notify", "class", "batch",
                        "section", "house", "club",
                        "society", "department",
                        "division", "unit", "squad",
                        "crew", "circle", "general",
                        "random", "announcements",
                        "support", "billing", "sales",
                        "marketing", "engineering",
                        "design", "product",
                        "finance", "legal", "admin",
                        "operations",
                        "notifications", "profile",
                        "account", "security",
                        "privacy", "language",
                        "appearance",
                        "accessibility", "about",
                        "version", "logout", "login",
                        "signup", "register",
                        "forgot", "password",
                        "username", "welcome",
                        "monday", "tuesday",
                        "wednesday", "thursday",
                        "friday", "saturday",
                        "sunday", "january",
                        "february", "march", "april",
                        "may", "june", "july",
                        "august", "september",
                        "october", "november",
                        "december", "today",
                        "yesterday", "tomorrow",
                        "morning", "evening",
                        "night", "new", "all",
                        "unread", "starred",
                        "important", "sent",
                        "drafts", "spam", "trash",
                        "junk", "snoozed",
                        "scheduled", "labels",
                        "folders", "categories",
                        "primary", "social",
                        "promotions", "updates",
                        "forums", "shopping",
                        "travel", "food", "music",
                        "video", "photos", "files",
                        "documents", "calendar",
                        "notes", "tasks",
                        "reminders", "weather",
                        "news", "sports", "games",
                        "books", "movies", "apps",
                        "tools"}
                    _bare_names = []
                    for _val in _re.findall(
                            r"(?m)^[ \t]*"
                            r"([A-Z][a-z]+"
                            r"(?:[ \t]+[A-Z][a-z]+)?|"
                            r"[\u0900-\u097f]+"
                            r"(?:[ \t]+"
                            r"[\u0900-\u097f]+)?)"
                            r"[ \t]*$", _hay):
                        _val = " ".join(_val.split())
                        if any(_tok.lower()
                               in _bare_furniture
                               for _tok
                               in _val.split()):
                            continue
                        if _val not in _bare_names:
                            _bare_names.append(_val)
                    if len(_bare_names) >= 2 and \
                            any(_n != _want
                                for _n in _bare_names):
                        _pair = ("to", " / ".join(
                            _bare_names))
                        if _pair not in _seen:
                            _seen.append(_pair)
                    if _seen and _seen != [(
                            _hdr.group(1).lower(), _want)]:
                        return self._unexpected_human(
                            step, attempt, "wrong_recipient",
                            "recipient check failed before "
                            f"{step.action} {step.target!r}: "
                            f"expected {_hdr.group(1)}: "
                            f"{_want!r} but the current "
                            f"screen shows {_seen!r}; "
                            "nothing was typed or sent "
                            "into the wrong draft")
            # Unexpected-screen fence (crazy153): the screen
            # changed under the plan.  Pause the loop: safe-
            # dismiss recovery + re-observe, or the human
            # lane.  The original step never blind-continues
            # just because its target still resolves, and a
            # consequential step re-verifies its identity
            # anchor on the fresh screen before acting.
            if step.action in ("click", "type", "key",
                               "scroll"):
                _kind = self._unexpected_kind(step, goal, before)
                if _kind == "loading" or (
                        _kind == "blank_screen"):
                    if attempt < _attempts:
                        last_evidence = (
                            f"unexpected {_kind} screen before "
                            f"{step.action}; waiting and "
                            "re-observing instead of acting "
                            "blind")
                        self._sleep(self.pace)
                        continue
                    return StepResult(
                        step, False,
                        f"unexpected {_kind} screen before "
                        f"{step.action} persisted across "
                        f"{_attempts} observations; nothing "
                        "was acted on", attempt,
                        effect="none", escalation="ask",
                        status="needs_approval"), ""
                if _kind:
                    recovery = self._recover_dialogs(step, goal)
                    if kill_switch_blocked(self.kill) or \
                            self._control_check() == "cancel":
                        return StepResult(
                            step, False, "killed", attempt,
                            status="killed"), ""
                    human = self._dialog_human_lane(
                        step, attempt, recovery)
                    if human is not None:
                        human.evidence = (
                            f"unexpected {_kind} screen; "
                            + human.evidence)
                        return human, ""
                    _cleared = False
                    if recovery and recovery.get("recovered"):
                        try:
                            _fresh = self._observe(fresh=True)
                        except Exception as exc:
                            if self._is_cancelled_exc(exc):
                                return StepResult(
                                    step, False,
                                    "cancelled by user",
                                    attempt,
                                    status="killed"), ""
                            _fresh = None
                            self.last_observe_error = (
                                "re-observe after dialog "
                                "recovery failed: "
                                + _exc_note(exc))
                        if _fresh is not None and not \
                                self._unexpected_kind(
                                    step, goal, _fresh):
                            # Recovery claim is not enough:
                            # the fresh screen is clean, and
                            # identity re-resolves on it below.
                            before = _fresh
                            _cleared = True
                    if not _cleared:
                        return self._unexpected_human(
                            step, attempt, _kind,
                            f"unexpected {_kind} screen before "
                            f"{step.action} {step.target!r}; "
                            "paused for you instead of "
                            "continuing the original step "
                            "blind; nothing was clicked or "
                            "typed on it")
                # Identity re-verification before a
                # consequential step: every anchor (exact
                # recipient/account verified earlier, optional
                # identity step, username-shaped goal token)
                # must still be present on this fresh screen.
                if identity_anchors and (
                        (step.action in ("click", "key") and
                         _submit_search(_step_text)) or
                        (step.action == "type" and re.search(
                            r"\b(message|comment|reply|chat|dm)"
                            r"\b", step.target or "",
                            re.IGNORECASE))):
                    _hay = _obs_haystack(before) + " " + \
                        str(getattr(before, "url", "") or "").lower()
                    for _anchor in identity_anchors:
                        _a = " ".join(
                            str(_anchor).lower().split())
                        if _a and _a not in _hay:
                            return self._unexpected_human(
                                step, attempt, "wrong_recipient",
                                "identity check failed before "
                                f"{step.action} "
                                f"{step.target!r}: expected "
                                f"{_anchor!r} is not on the "
                                "current screen (wrong "
                                "recipient/account/page?); "
                                "nothing was typed, sent or submitted")
            if step.action in ("click", "key") and \
                    _submit_search(_step_text):
                submit_key = self.submit_guard.key_for(
                    goal, step, getattr(before, "url", ""))
                # Atomic reserve, not check-then-record: two
                # operators sharing the guard cannot both pass.
                allowed, state = self.submit_guard.reserve(
                    submit_key)
                submit_reserved = allowed
                if not allowed:
                    return StepResult(
                        step, False,
                        f"double-submit guard: identical submission "
                        f"already {state} within the last "
                        f"{self.submit_guard.ttl_s / 60:g} minutes "
                        f"(idempotency key {submit_key}); an "
                        "identical repeat (same message/form) is "
                        "refused inside that window so it cannot "
                        "duplicate -- verify the result, change the "
                        "text, or wait for the window to expire",
                        attempt), ""
            try:
                output = self._act(step, before, fuzzy=attempt > 1)
            except LookupError as exc:
                # Resolution failure: the submit never acted, so
                # the reservation is released for a legit retry.
                if submit_reserved:
                    self.submit_guard.release(submit_key)
                    submit_reserved = False
                if str(exc).startswith("ambiguous"):
                    # Deterministic ambiguity: retrying the same
                    # layout cannot resolve it and only adds pace
                    # latency. Ask with scored candidates instead
                    # (localdive confidence-floor shape); never
                    # auto-click a guess.
                    cands = tuple(before.candidates(step.target)) \
                        if hasattr(before, "candidates") else ()
                    # Honest resume wording (browser29): the
                    # candidates may be identical duplicates
                    # and their refs are snapshot-scoped stale
                    # by design, so a chat reply like "second
                    # one" cannot resume this safely -- there
                    # is no stored step/identity to re-verify
                    # against a changed screen.  Say so instead
                    # of implying the question is answerable.
                    _labels = "; ".join(
                        f"{i + 1}. {c.get('label', '')}"
                        for i, c in enumerate(cands[:5])
                        if isinstance(c, dict))
                    return StepResult(
                        step, False,
                        exc_note(exc)
                        + "; stopped instead of guessing"
                        + (f" (matches: {_labels})"
                           if _labels else "")
                        + ". Replying with a number cannot "
                        "resume this task safely (the matches "
                        "may look identical and the screen may "
                        "have changed); give the task again "
                        "with a distinguishing detail (which "
                        "row/section/app), or click it yourself",
                        attempt,
                        effect="none", escalation="ask",
                        status="needs_choice",
                        candidates=cands), ""
                last_evidence = _exc_note(exc)
                # Unknown-UI research: grounding failed on every
                # attempt. One docs round; act once ONLY on a
                # candidate label present on the live screen.
                # Identity/submit/payment steps never research.
                if attempt == _attempts and \
                        self.unknown_ui_hook is not None and \
                        step.action in ("click", "type") and \
                        not _flag(step, "exact") and \
                        not _submit_search(_step_text) and \
                        not _payment_search(_step_text):
                    try:
                        found = self.unknown_ui_hook.lookup(
                            title=getattr(before, "title", ""),
                            process=getattr(before, "process", ""),
                            layout_hash=getattr(
                                before, "layout_hash", ""),
                            action=step.action, target=step.target,
                            labels_seen=[e.label for e in
                                         before.elements])
                    except Exception as hook_exc:
                        found = None
                        last_evidence += (
                            f"; unknown-UI hook failed: {_exc_note(hook_exc)}")
                    candidate = getattr(found, "candidate", "") \
                        if found is not None else ""
                    if not isinstance(candidate, str) \
                            or len(candidate) > 500:
                        candidate = ""
                    if candidate and (
                            _payment_search(candidate)
                            or _consequential_search(
                                candidate)
                            or _submit_search(candidate)):
                        # A researched label is still a label:
                        # consequential candidates need the
                        # same exact approval as a planned one.
                        last_evidence += (
                            "; researched candidate is "
                            "consequential and was not acted on "
                            "without exact approval")
                        candidate = ""
                    if found is not None:
                        if candidate:
                            import copy as _copy
                            alt = _copy.copy(step)
                            alt.target = candidate
                            alt.selector = ""
                            alt.layout_hash = ""
                            try:
                                output = self._act(
                                    alt, before, fuzzy=False)
                                _after, ok, evidence = \
                                    self._observe_and_verify(
                                        alt, before, output)
                                if ok:
                                    return (StepResult(
                                        step, True,
                                        evidence + "; via unknown-UI"
                                        f" research candidate "
                                        f"{candidate!r} "
                                        "(sources: " + (
                                            ", ".join(
                                                _redact_cap(x, 200)
                                                for x in
                                                found.sources[:5]
                                                if isinstance(x, str))
                                            if isinstance(
                                                getattr(found,
                                                        "sources",
                                                        None),
                                                (list, tuple))
                                            else "cache") + ")",
                                        attempt, repaired=True,
                                        effect="confirmed"), "")
                                last_evidence = evidence
                            except Exception as alt_exc:
                                last_evidence = (
                                    f"researched candidate "
                                    f"{found.candidate!r} failed: "
                                    + _exc_note(alt_exc))
                        elif isinstance(
                                getattr(found, "note", ""), str) \
                                and found.note:
                            suggestion = getattr(
                                found, "suggestion", "")
                            last_evidence += "; " + _redact_cap(
                                found.note, 1000) + (
                                f"; docs suggest "
                                f"{_redact_cap(suggestion, 200)!r} "
                                "(not on screen, not clicked)"
                                if isinstance(suggestion, str)
                                and suggestion else "")
                recovery = self._recover_dialogs(step, goal)
                human = self._dialog_human_lane(
                    step, attempt, recovery)
                if human is not None:
                    return human, ""
                if attempt == _attempts:
                    # Resolution failed on every attempt: the
                    # step provably never acted, so a bounded
                    # replan with fresh eyes is safe (crazy147).
                    repair = self._replan_repair(
                        step, replan, goal, before, completed,
                        toggle=toggle, lane=lane, attempt=attempt)
                    if repair is not None:
                        return repair
                if attempt < _attempts:
                    self._emit(
                        "step_failed",
                        getattr(self._ctx, "step_index", 0),
                        evidence=last_evidence, will_retry=True)
                self._sleep(self.pace)
                continue
            except Exception as exc:              # surface hiccup = repair
                if submit_reserved:
                    # Acted (or may have) then dropped: record
                    # unverified and never retry the identical
                    # submit -- it may already have landed.
                    self.submit_guard.record(
                        submit_key, "submitted_unverified")
                    submit_reserved = False
                    if self._is_cancelled_exc(exc):
                        return StepResult(
                            step, False, "cancelled by user",
                            attempt, effect="unconfirmed",
                            status="killed"), ""
                    return StepResult(
                        step, False,
                        _exc_note(exc) + "; not retried: submit "
                        "may already have landed (double-submit "
                        "guard armed)", attempt,
                        effect="unconfirmed",
                        escalation="ask"), ""
                if self._is_cancelled_exc(exc):
                    # Cancel confirmed from inside the routine:
                    # terminal killed, no recovery scan, no retry.
                    return StepResult(
                        step, False, "cancelled by user", attempt,
                        effect="none", status="killed"), ""
                last_evidence = _exc_note(exc)
                if getattr(exc, "retryable", True) is False:
                    # App not installed / launch refused / playback
                    # unverifiable: retrying the identical action
                    # only burns time (and relaunches the app).
                    log.warning("step %s %r failed (non-retryable): %s",
                                step.action, _goal_log(step.target),
                                exc_note(exc))
                    return StepResult(
                        step, False, last_evidence, attempt,
                        effect="none"), ""
                if step.action in _NON_IDEMPOTENT and not (
                        getattr(exc, "retryable", None) is True
                        and getattr(exc, "acted", None) is False):
                    # Landed-unknown: a surface exception after
                    # a click/key/type may mean it already took
                    # effect.  Only an explicit not-acted proof
                    # may retry; anything else is unconfirmed.
                    return StepResult(
                        step, False,
                        last_evidence + "; not retried: action "
                        "may already have landed", attempt,
                        effect="unconfirmed",
                        escalation=("foreground"
                                    if lane == "background"
                                    else "ask")), ""
                recovery = self._recover_dialogs(step, goal)
                human = self._dialog_human_lane(
                    step, attempt, recovery)
                if human is not None:
                    return human, ""
                if attempt < _attempts:
                    self._emit(
                        "step_failed",
                        getattr(self._ctx, "step_index", 0),
                        evidence=last_evidence, will_retry=True)
                self._sleep(self.pace)
                continue
            self._emit("step_verifying",
                       getattr(self._ctx, "step_index", 0))
            try:
                after, ok, evidence = self._observe_and_verify(
                    step, before, output)
            except Exception as exc:
                if submit_reserved:
                    self.submit_guard.record(
                        submit_key, "submitted_unverified")
                    submit_reserved = False
                if self._is_cancelled_exc(exc):
                    return StepResult(
                        step, False, "cancelled by user", attempt,
                        effect="unconfirmed",
                        status="killed"), ""
                # Acted, but verification itself blew up: report
                # honestly instead of escaping as a 500.
                # Non-idempotent actions are not retried (they may
                # already have taken effect); idempotent ones get
                # the normal repair attempts.
                log.exception("verify failed for step %s %r",
                              step.action, _goal_log(step.target))
                evidence = (
                    "acted but verification failed: "
                    + _exc_note(exc))
                if step.action in _NON_IDEMPOTENT:
                    return StepResult(
                        step, False,
                        evidence + "; not retried: action may "
                        "already have taken effect", attempt,
                        effect="unconfirmed",
                        escalation="ask"), ""
                if attempt < _attempts:
                    last_evidence = evidence
                    self._sleep(self.pace)
                    continue
                return StepResult(step, False, evidence,
                                  attempt), ""
            # Synthetic after-observations (evidence actions)
            # must never become the next step's "fresh" eyes:
            # caching one would poison the next step's before-obs
            # (layout-hash fence + empty read). A real observed
            # after-state from a legacy surface is cacheable.
            self._obs_cache = after if ok and \
                after.source not in ("evidence-action",
                                     "observe-unavailable") \
                and step.action not in (
                    "wait", "media", "volume", "brightness",
                    "write_file", "close_reopen_file",
                    "settings_toggle") \
                and step.action not in FILE_MUTATE_OPS \
                and step.action not in FILE_OPS \
                else None
            if submit_key:
                if ok:
                    self.submit_guard.record(submit_key, "succeeded")
                elif _EXPLICIT_FAILURE.search(
                        getattr(after, "text", "") or ""):
                    # Validation/server error page: the submission
                    # did not land; a corrected retry is allowed.
                    self.submit_guard.record(
                        submit_key, "failed_explicit")
                else:
                    self.submit_guard.record(
                        submit_key, "submitted_unverified")
                submit_reserved = False
            if ok and _focus_wired:
                # A missing before/after snapshot is unverified
                # zero-theft, never a pass.
                try:
                    _focus_after = self.focus_guard.snapshot()
                except Exception as exc:
                    _focus_after = None
                    self.last_cursor_error = (
                        "focus snapshot failed: " + _exc_note(exc))
                verdict = self.focus_guard.check(
                    _focus_before, _focus_after,
                    app=getattr(self.surface, "name", ""))
                if not isinstance(verdict, dict) \
                        or verdict.get("ok") is not True:
                    self._obs_cache = None
                    return StepResult(
                        step, False,
                        "background focus guard violation: "
                        + _redact_cap(
                            verdict.get("detail")
                            if isinstance(verdict, dict)
                            else "focus theft", 500),
                        attempt), ""
            if step.action in ("click", "type", "key",
                               "scroll"):
                # A hard unexpected screen that appeared with
                # the act voids the verified claim: the act
                # may have landed, but a login/CAPTCHA/error
                # wall now demands a human, so the effect is
                # unconfirmed, never done (crazy153). The
                # same wall beside a FAILED verify is the
                # same human lane, not a plain failure
                # (suite66): the prod28/29 wall negation
                # made "hi sent / something went wrong"
                # and "hi sent / wrong account" fail
                # verification first, so the ok-only check
                # never ran and the step reported failed
                # instead of pausing for the human the
                # wall demands. A wall already present
                # before the act (goal-bound screen) is
                # unchanged and never triggers this.
                _after_kind = self._unexpected_kind(
                    step, goal, after)
                if _after_kind in HARD_UNEXPECTED_KINDS and \
                        _after_kind != self._unexpected_kind(
                            step, goal, before):
                    self._obs_cache = None
                    return StepResult(
                        step, False,
                        f"unexpected {_after_kind} screen "
                        f"appeared after {step.action} "
                        f"{step.target!r}; effect "
                        "unconfirmed, not claimed done "
                        f"(read-back was: {evidence})",
                        attempt, effect="unconfirmed",
                        escalation="ask",
                        status="needs_approval"), ""
            if ok:
                return (StepResult(step, True, evidence, attempt,
                                   repaired=attempt > 1,
                                   effect="confirmed"),
                        after.text if step.action == "read" else "")
            last_evidence = evidence
            if step.action in _NON_IDEMPOTENT:
                # Acted but unverified: repeating could double-pay/
                # double-send/double-type. Never retry (B-C4).
                return StepResult(
                    step, False,
                    evidence + "; not retried: non-idempotent "
                    "action may already have taken effect",
                    attempt, effect="unconfirmed",
                    escalation=("foreground" if lane == "background"
                                else "ask")), ""
            # A modal may be why verification failed: recover
            # safe dialogs so the retry continues, human-lane
            # the consequential ones instead of retrying blind.
            recovery = self._recover_dialogs(step, goal)
            human = self._dialog_human_lane(step, attempt,
                                            recovery)
            if human is not None:
                return human, ""
            # Repair: ask planner for a corrected tail, bounded
            # per run (crazy153): a replanner that keeps
            # failing cannot loop the executor forever, its
            # tail inherits identity anchors and every gate,
            # and a human lane/kill inside the tail stops the
            # original step instead of retrying around it.
            _replans = getattr(self._ctx, "repair_replans", 0)
            # A scroll that read back unchanged may already
            # have landed (already at the end, stale read):
            # repeating the identical scroll moves the end
            # state past where the user asked to be
            # (prod4-b, three repeats). It goes straight to
            # the bounded replan / honest failure instead;
            # a scroll whose expect is simply absent keeps
            # the ordinary retry+replan recovery.
            _scroll_still = step.action == "scroll" and \
                "no observable change" in evidence
            _final_attempt = attempt == _attempts - 1 \
                or _scroll_still
            if replan is not None and _final_attempt \
                    and _replans >= 3:
                last_evidence += (
                    "; replan budget exhausted (3 repair "
                    "replans this run); not replanning again")
                _replan_note = last_evidence
            if replan is not None and _final_attempt \
                    and _replans < 3:
                self._ctx.repair_replans = _replans + 1
                self._emit("step_failed",
                           getattr(self._ctx, "step_index", 0),
                           evidence=last_evidence, repairing=True)
                try:
                    fixed = replan(goal, after)
                    fixed, _verr = _validate_steps(fixed)
                    if _verr:
                        fixed = None
                    if fixed and completed:
                        fixed = [st for st in fixed
                                 if (st.action, st.target,
                                     st.text, st.expect)
                                 not in completed]
                    if fixed and len(fixed) > 100:
                        last_evidence += (
                            "; replan tail refused: "
                            f"{len(fixed)} steps exceeds the "
                            "100-step repair budget")
                        _replan_note = last_evidence
                        fixed = None
                    if fixed:
                        sub = self._execute(
                            goal, fixed, None, toggle=toggle,
                            lane=lane,
                            identity_anchors=identity_anchors)
                        if sub.ok:
                            return (StepResult(step, True,
                                               "repaired by re-plan",
                                               attempt, repaired=True,
                                               effect="confirmed"),
                                    sub.final_text)
                        if sub.status in ("needs_approval",
                                          "needs_choice",
                                          "killed"):
                            return StepResult(
                                step, False,
                                "replan stopped for a human: "
                                + (sub.detail or sub.status),
                                attempt, effect="none",
                                escalation="ask",
                                status=sub.status), ""
                        last_evidence += (
                            "; replan tail did not verify: "
                            + (sub.detail or sub.status))
                        _replan_note = last_evidence
                except Exception as exc:
                    if self._is_cancelled_exc(exc):
                        return StepResult(
                            step, False, "cancelled by user",
                            attempt, status="killed"), ""
                    last_evidence = f"replan failed: {_exc_note(exc)}"
            if step.action == "scroll" and \
                    "no observable change" in last_evidence:
                break
        if _replan_note and _replan_note not in last_evidence:
            last_evidence = _replan_note + "; " + last_evidence
        return StepResult(step, False, last_evidence,
                          _attempts), ""

    def _resolve(self, step: RoutineStep, obs: Observation,
                 roles, *, fuzzy: bool):
        """Selector-first replay with one self-heal (Stagehand MIT
        mechanism shape, original code): a cached resolved selector
        under the layout-hash fence skips label search; a selector
        miss re-resolves by label once and updates the selector; a
        second miss fails through the normal repair path. Identity
        (exact) steps still verify the label matches exactly, so a
        recycled selector can never click a different person."""
        selector = getattr(step, "selector", "") or ""
        if selector:
            hits = [e for e in obs.elements
                    if getattr(e, "enabled", False) is True
                    and isinstance(getattr(e, "attrs", None), dict)
                    and e.attrs.get("selector") == selector]
            if len(hits) == 1 and (
                    not _flag(step, "exact")
                    or " ".join(hits[0].label.lower().split())
                    == " ".join(step.target.lower().split())):
                obs.assert_fresh(hits[0])
                return hits[0]
            if getattr(step, "selector_healed", False) is True:
                raise LookupError(
                    "selector stale after self-heal; "
                    "refusing blind replay")
            step.selector_healed = True  # heal once, below by label
        element = None
        for role in roles:
            element = obs.find(
                step.target, role=role,
                fuzzy=fuzzy and not _flag(step, "exact"),
                exact_only=_flag(step, "exact"))
            if element is not None:
                # Glued-twin identity (prod2-b): a
                # single-token target resolving only inside
                # a longer single-token label ("Priya" ->
                # "Priyanka") is a different person/control,
                # never a substring match. A qualified
                # multiword neighbour ("Compose email")
                # keeps ordinary grounding.
                _want = " ".join(
                    str(step.target or "").lower().split())
                _got = " ".join(
                    str(getattr(element, "label", "")
                        or "").lower().split())
                # Glued head (prod3-b): the same twin with
                # qualifiers after it ("Share" -> "Shared
                # with me", "Save" -> "Saved items") is a
                # past-state view, not the bare action; a
                # multiword tail must not launder the glued
                # head word. An exact head token ("Compose
                # new") keeps ordinary grounding.
                _head = _got.split(" ", 1)[0] if _got else ""
                if _want and " " not in _want and \
                        _got != _want and _head != _want \
                        and _want in _head:
                    raise LookupError(
                        f"ambiguous: {_want!r} only matches "
                        f"glued twin {_got!r}; refusing to "
                        "act on a different identity")
                break
        if element is None and step.action == "click" and \
                not _flag(step, "exact"):
            # Vision grounding last: UIA+OCR found nothing.
            ground = getattr(self.surface, "ground_vision", None)
            if ground is not None:
                try:
                    element = ground(step.target)
                except Exception as exc:
                    if self._is_cancelled_exc(exc):
                        raise
                    # Grounding failure is not "target
                    # absent": surface it typed so repair
                    # evidence does not claim a clean miss.
                    self.last_vision_ground_error = (
                        "vision grounding failed: "
                        + _exc_note(exc))
                    raise LookupError(
                        self.last_vision_ground_error) from exc
        if element is not None:
            attrs = getattr(element, "attrs", None)
            attrs = attrs if isinstance(attrs, dict) else {}
            if getattr(element, "enabled", False) is not True:
                return None
            bounds = getattr(element, "bounds", None)
            if bounds is not None and (
                    not isinstance(bounds, (list, tuple))
                    or len(bounds) != 4 or any(
                        isinstance(v, bool)
                        or not isinstance(v, (int, float))
                        or not math.isfinite(float(v))
                        for v in bounds)
                    or bounds[2] <= 0 or bounds[3] <= 0):
                return None
            if reading_source(attrs) == "vision":
                label = getattr(element, "label", "")
                if not isinstance(label, str) or not label:
                    return None
                # Vision must ground the requested label, not
                # a different control it preferred -- and not
                # a scope-widened neighbour ("Delete all" for
                # "Delete", crazy88, same judgement as find).
                want = " ".join(step.target.lower().split())
                got = " ".join(label.lower().split())
                if want and want not in got and got not in want:
                    return None
                if scope_widened(step.target, label) or \
                        scope_widened(
                            step.target,
                            getattr(element, "text", "") or ""):
                    return None
            else:
                obs.assert_fresh(element)
                found = attrs.get("selector", "")
                if isinstance(found, str) and found \
                        and len(found) <= 1000 \
                        and "password" not in step.target.lower() \
                        and str(attrs.get("type", "")).lower() \
                        != "password" \
                        and not _re.search(
                            r"(?i)(password|secret|token|api[_-]?key)",
                            found):
                    step.selector = found
        return element

    def _act(self, step: RoutineStep, obs: Observation,
             *, fuzzy: bool) -> Any:
        action = step.action
        if action not in ACTIONS:
            raise ValueError(f"unknown action: {action!r}")
        if action == "open":
            # SSRF guard at the operator layer, whatever surface
            # is attached (desktop fallback included): loopback /
            # link-local metadata targets never open.
            refusal = ssrf_refusal(step.target)
            if refusal:
                raise RuntimeError(refusal)
            # The launch argument is a URL too (browser search
            # page): it must not smuggle a metadata/loopback
            # target past the guard on the app name.
            if step.text:
                refusal = ssrf_refusal(step.text.strip())
                if refusal:
                    raise RuntimeError(refusal)
            self._cursor_to(step, None, obs, "moving")
            # step.text carries a validated launch argument for
            # app opens (browser search URL); surfaces that do
            # not accept one get the plain target.
            params, sig_error = _signature_params(
                self.surface.open)
            if step.text and sig_error:
                # Unknown signature must not silently drop
                # the launch argument (wrong search/page).
                raise RuntimeError(
                    "cannot verify surface open accepts an "
                    f"argument: {sig_error}")
            if step.text and "argument" in params:
                return self.surface.open(
                    step.target, argument=step.text)
            if step.text:
                raise RuntimeError(
                    "surface open cannot accept the launch "
                    "argument; refusing to open the wrong page")
            return self.surface.open(step.target)
        elif action == "click":
            element = self._resolve(
                step, obs, ("button", "link", ""), fuzzy=fuzzy)
            if element is None:
                raise LookupError(
                    "no element matching "
                    f"{_redact_cap(step.target, 200)!r} "
                    "on surface")
            # Resolved-label gate (prod12-b): the frozen
            # gate classified the step target, but fuzzy
            # grounding can land on a longer commit kin
            # ("Tip" -> "Tip now", "Add" -> "Add card",
            # "Go" -> "Go premium") and click it without
            # the approval its own label demands. An exact
            # label was already gated as the target; a
            # different label must pass the same gate, or
            # the short target launders the commit.
            _label = " ".join(
                str(getattr(element, "label", "") or "")
                .lower().split())
            _want = " ".join(
                str(step.target or "").lower().split())
            if _label and _label != _want:
                from friday.safety.frozen_gates import (
                    PlannedAction, classify_v13)
                _resolved = classify_v13(PlannedAction(
                    verb="click", target=_label, kind="ui"))
                if getattr(_resolved, "allowed", False) \
                        is not True:
                    raise LookupError(
                        f"ambiguous: {_want!r} only matches "
                        f"commit label {_label!r}; refusing "
                        "to click a different control "
                        "without exact approval")
            self._cursor_to(step, element, obs, "click")
            self.surface.click(element)
        elif action == "type":
            element = None
            if step.target:
                element = self._resolve(
                    step, obs, ("textbox", "input", "textarea", ""),
                    fuzzy=fuzzy)
            if step.target and element is None:
                raise LookupError(
                    "no field matching "
                    f"{_redact_cap(step.target, 200)!r}")
            self._cursor_to(step, element, obs, "type")
            if getattr(step, "only_if_value", None) is not None \
                    and element is not None:
                _existing = (getattr(element, "value", "") or "")
                if _existing.strip() != \
                        step.only_if_value.strip():
                    raise RuntimeError(
                        "composer no longer holds the speculative "
                        "draft (edited or already cleared); "
                        "refusing to clear it")
            if _flag(step, "preserve_draft") and \
                    element is not None:
                _existing = (getattr(element, "value", "") or "")
                if _existing.strip() and \
                        _existing.strip() != step.text.strip():
                    raise RuntimeError(
                        "composer already holds an unsent draft; "
                        "refusing to overwrite it -- send or clear "
                        "it first, then ask again")
            from friday.human.surfaces import submit_keys_in
            if submit_keys_in(step.text) and not _flag(
                    step, "allow_submit_keys"):
                raise RuntimeError(
                    "refusing to type newline/tab/control into "
                    f"{step.target or 'focused field'}: it acts as "
                    "Enter/Tab and can submit mid-type; segment "
                    "the step or set allow_submit_keys behind a "
                    "confirm gate")
            if submit_keys_in(step.text):
                # Confirmed submit keys: surfaces that understand
                # the flag handle field-fill vs keyboard correctly;
                # legacy surfaces get explicit segmentation (text
                # runs typed, Enter/Tab pressed as named keys).
                params, sig_error = _signature_params(
                    self.surface.type_text)
                if sig_error:
                    # Segmentation below is the safe lane
                    # when the surface's submit-key support
                    # is unknown; name the uncertainty.
                    self.last_cursor_error = (
                        "type_text signature unknown, using "
                        f"segmented keys: {sig_error}")
                # A chat/message composer sends on plain
                # Enter: a confirmed multi-line draft there is
                # Shift+Enter per line, segmented here whatever
                # the surface supports, never a mid-draft send
                # (crazy63). Editors keep plain Enter.
                _chat = bool(_re.search(
                    r"(?i)\b(chat|message|composer|whatsapp|"
                    r"instagram|telegram|discord|slack)\b",
                    str(step.target or "")))
                if "allow_submit_keys" in params and not _chat:
                    self.surface.type_text(
                        element, step.text, allow_submit_keys=True)
                else:
                    import re as _re2
                    for chunk in _re2.split(r"(\r\n|\n|\r|\t)",
                                            step.text):
                        if chunk in ("\n", "\r", "\r\n"):
                            self.surface.press_key(
                                "shift+enter" if _chat
                                else "Enter")
                        elif chunk == "\t":
                            self.surface.press_key("Tab")
                        elif chunk:
                            self.surface.type_text(element, chunk)
            else:
                self.surface.type_text(element, step.text)
        elif action == "key":
            self._cursor_to(step, None, obs, "key")
            return self.surface.press_key(
                step.target or step.text)
        elif action == "write_file":
            self._cursor_to(step, None, obs, "type")
            handler = getattr(self.surface, "write_file", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot write files; "
                    "write_file needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action == "close_reopen_file":
            self._cursor_to(step, None, obs, "click")
            handler = getattr(self.surface,
                              "close_and_reopen_file", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot close/reopen files; "
                    "close_reopen_file needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target)
        elif action == "paint_draw":
            # Motor layer: foreground held-button drawing in the
            # real Paint window. The surface discovers canvas/
            # tool/colour/size, draws, saves and pixel-verifies;
            # its evidence string is judged strictly in _verify.
            self._cursor_status("draw", "Drawing " + step.target,
                                obs)
            # Virtual cursor follows the real pointer sample by
            # sample during strokes (foreground, labelled).
            for _obj in (self.surface,
                         getattr(self.surface, "desktop", None)):
                if _obj is not None:
                    try:
                        _obj.virtual_cursor = getattr(
                            self, "cursor", None)
                    except Exception as exc:
                        self.last_cursor_error = (
                            "virtual cursor attach failed: "
                            + _exc_note(exc))
            handler = getattr(self.surface, "paint_draw", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot draw; paint_draw "
                    "needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action == "realtime":
            # Dynamic screen: realtime perceive-decide-act on
            # the desktop hand (foreground, labelled; the
            # background lane already refused it above).
            self._cursor_status("acting", "Realtime " + step.target,
                                obs)
            handler = getattr(self.surface, "realtime_task", None)
            if handler is None:
                handler = getattr(
                    getattr(self.surface, "desktop", None),
                    "realtime_task", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot run realtime tasks; "
                    "realtime needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action == "video_edit":
            # Motor layer: foreground CapCut editing. The
            # surface discovers the editor, edits with
            # re-observation between steps, exports and
            # verifies the exported file; its evidence string
            # is judged strictly in _verify.
            self._cursor_status("drag", "Editing " + step.target,
                                obs)
            for _obj in (self.surface,
                         getattr(self.surface, "desktop", None)):
                if _obj is not None:
                    try:
                        _obj.virtual_cursor = getattr(
                            self, "cursor", None)
                    except Exception as exc:
                        self.last_cursor_error = (
                            "virtual cursor attach failed: "
                            + _exc_note(exc))
            handler = getattr(self.surface, "video_edit", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot edit video; "
                    "video_edit needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action in ("media", "volume", "brightness"):
            return self._act_os_action(step, obs)
        elif action == "settings_toggle":
            self._cursor_status(
                "click", f"Setting {step.target} {step.text}",
                obs)
            handler = getattr(self.surface,
                              "settings_toggle", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot set settings "
                    "toggles; settings_toggle needs the "
                    "desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action in FILE_MUTATE_OPS:
            self._cursor_status(
                "click", f"{FILE_MUTATE_OPS[action]} "
                f"{step.target}", obs)
            handler = getattr(self.surface, "file_mutate", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot mutate files; "
                    "file steps need the desktop surface")
                exc.retryable = False
                raise exc
            # Reaching dispatch for delete_file means the
            # frozen commit gate + profile gate already
            # cleared (exact approval, standing rule, or the
            # consequential confirm lane's preapproval): that
            # clearance is the confirmation mutate_file
            # demands. No other path dispatches a delete.
            return handler(FILE_MUTATE_OPS[action], step.target,
                           step.text, True)
        elif action in FILE_OPS:
            self._cursor_status(
                "click", f"{action} {step.target}", obs)
            handler = getattr(self.surface,
                              "file_operation", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot run file "
                    "operations; file steps need the desktop "
                    "surface")
                exc.retryable = False
                raise exc
            kwargs, error = validate_file_op_spec(
                action, step.target, step.text)
            if kwargs is None:
                exc = RuntimeError(error)
                exc.retryable = False
                raise exc
            if action == "confirm_bulk_rename":
                # Reaching dispatch means the frozen commit
                # gate + profile gate already cleared (exact
                # approval or standing rule): that clearance
                # is the confirmation apply demands, bound to
                # the previewed plan from this run when held,
                # else the surface's preview stash.
                kwargs["plan"] = self._bulk_rename_plan
            elif action == "confirm_empty_cleanup":
                kwargs["plan"] = self._empty_cleanup_plan
            result = handler(FILE_OPS[action], **kwargs)
            if action == "preview_bulk_rename":
                plan = result.get("plan") \
                    if isinstance(result, dict) else None
                self._bulk_rename_plan = plan
            elif action == "confirm_bulk_rename":
                self._bulk_rename_plan = None
            elif action == "preview_empty_folders":
                plan = result.get("plan") \
                    if isinstance(result, dict) else None
                self._empty_cleanup_plan = plan
            elif action == "confirm_empty_cleanup":
                self._empty_cleanup_plan = None
            return _file_op_evidence(action, step.target,
                                     result)
        elif action == "scroll":
            direction = str(step.target or "down").strip().lower()
            if direction not in ("down", "up", "left", "right",
                                 "top", "bottom"):
                raise ValueError("unknown scroll direction")
            self._cursor_scroll(step, obs)
            self.surface.scroll(direction)
        elif action == "wait":
            self._cursor_status("wait", "Waiting", obs)
            # A corrupt pace (NaN/inf/negative/non-numeric on a
            # partially constructed operator) falls back to
            # the constructor's default pace, so the default
            # wait below can never become NaN and clamp to
            # the 30s maximum.
            from friday.polling import bounded_seconds
            _pace = bounded_seconds(
                getattr(self, "pace", 0.15),
                default=0.15, maximum=2.0)
            try:
                if isinstance(step.target, bool):
                    raise ValueError("bool is not a duration")
                seconds = float(step.target)
            except (TypeError, ValueError, OverflowError):
                seconds = _pace * 2
                log.warning("wait target unparseable; "
                            "default pace used")
            if not math.isfinite(seconds) or seconds < 0:
                # Corrupt duration gets the default pace,
                # never the maximum wait (resid9 semantics).
                log.warning("wait target invalid; "
                            "default pace used")
                seconds = _pace * 2
            # Chunked so kill/cancel lands during a long wait,
            # not only after it.
            remaining = max(0.0, min(30.0, seconds))
            while remaining > 0:
                # No kill attribute at all = unwired standalone
                # operator (kill_control: unwired None is
                # clear); a wired switch that is None/corrupt/
                # tripped still cancels the wait.
                _kill_blocked = hasattr(self, "kill") and \
                    kill_switch_blocked(self.kill)
                if _kill_blocked or \
                        (hasattr(self, "_ctx")
                         and self._control_check() == "cancel"):
                    exc = RuntimeError("cancelled by user")
                    exc.cancelled = True
                    raise exc
                chunk = min(0.1, remaining)
                self._sleep(chunk)
                remaining -= chunk
        elif action == "read":
            self._cursor_status("hover", "Reading", obs)
            return obs.text
        elif action == "screenshot":
            self._cursor_status("hover", "Capturing", obs)
            return self.surface.screenshot()
        return None

    @staticmethod
    def _level_fraction(raw) -> Optional[float]:
        """'0.30' / '30' / '30%' -> 0.30; None when not a level."""
        try:
            level = float(str(raw).strip().rstrip("%"))
        except (TypeError, ValueError):
            return None
        if level != level or level in (float("inf"), float("-inf")):
            return None  # "nan%" is not a level; never full volume
        # Out-of-range is refused, never clamped: "500" must not
        # become full volume and "-20" must not become mute.
        if level < 0.0 or level > 100.0:
            return None
        if level > 1.0:
            level /= 100.0
        return level

    def _act_os_action(self, step: RoutineStep, obs=None):
        """Media/volume/brightness dispatch for both step
        vocabularies and both surface vocabularies.

        Desktop routines emit media(action, text=query) and
        volume(set|mute|up|down, text=percent); the planner
        grammar emits media(action), volume(level|"mute"|...)
        and brightness(level). Surfaces implement
        media_control(action[, text]) plus volume_control(action,
        value) and/or set_volume(level)/set_brightness(level).
        Translate, never drop the query/level silently: a
        one-argument media surface still runs the action and
        verification judges the read-back."""
        action = step.action
        target = str(step.target or "").strip().lower()
        if action == "media":
            target = {"resume": "play", "stop": "pause",
                      "skip": "next", "prev": "previous",
                      "back": "previous"}.get(target, target)
            from friday.overlay.privacy import step_label
            self._cursor_status(
                "moving",
                "Playing " + step.text if step.text
                else step_label("media", target), obs)
            handler = getattr(self.surface, "media_control", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface has no media control; "
                    "media commands need the desktop surface")
                exc.retryable = False
                raise exc
            params, sig_error = _signature_params(handler)
            if sig_error and step.text:
                # Unknown signature must not drop the query
                # and play/skip something else.
                raise RuntimeError(
                    "cannot verify media surface accepts a "
                    f"query: {sig_error}")
            if len(params) >= 2:
                return handler(target, step.text)
            if step.text:
                raise RuntimeError(
                    "media surface cannot accept the query; "
                    "refusing to play something else")
            return handler(target)
        from friday.overlay.privacy import step_label
        self._cursor_status(action, step_label(action, target),
                            obs)
        if action == "brightness":
            method = getattr(self.surface, "set_brightness", None)
            if method is None:
                exc = RuntimeError(
                    "attached surface has no set_brightness; "
                    "brightness control unavailable here")
                exc.retryable = False
                raise exc
            if target in ("up", "down"):
                # Relative step: surface reads current level,
                # steps it, and returns read-back evidence.
                return method(target)
            level = self._level_fraction(target)
            if level is None:
                raise RuntimeError(
                    f"brightness target {step.target!r} is not "
                    "a level")
            return method(f"{level:.2f}")
        # volume: normalise to (verb, percent-text, level)
        if target == "set":
            level = self._level_fraction(step.text)
            verb = "set"
        elif target in ("mute", "unmute", "up", "down"):
            level = None
            verb = target
        else:
            level = self._level_fraction(target)
            verb = "set" if level is not None else ""
        if not verb or (verb == "set" and level is None):
            raise RuntimeError(
                f"volume target {step.target!r} is not a level "
                "or mute/unmute/up/down")
        handler = getattr(self.surface, "volume_control", None)
        if handler is not None:
            if verb in ("up", "down"):
                raw = str(step.text or "10").strip()
                if not raw.isdigit() \
                        or not 1 <= int(raw) <= 100:
                    raise RuntimeError(
                        "volume step is not 1..100")
                value = raw
            else:
                value = (str(round(level * 100))
                         if verb == "set" else "")
            return handler(verb, value)
        method = getattr(self.surface, "set_volume", None)
        if method is None:
            exc = RuntimeError(
                "attached surface has no volume control; "
                "volume commands need the desktop surface")
            exc.retryable = False
            raise exc
        return method(f"{level:.2f}" if verb == "set" else verb)

    def _observe_and_verify(self, step, before, output):
        """Evidence without the blind pacing tax: observe at once;
        a fast surface verifies immediately (talking-speed), a
        slow one is polled until the pace budget expires, which
        is exactly the old sleep-then-observe worst case. Verify
        semantics are unchanged -- same evidence demanded.

        Evidence actions (app open/media/volume) already polled
        their own read-back inside the surface call; verifying
        them with another UIA snapshot adds seconds and a new
        failure mode without adding evidence."""
        if _is_evidence_action(step):
            text = str(output or "")
            if text.startswith("evidence:") or step.action in (
                    "wait", "screenshot") or (
                    step.action == "media"
                    and "playback" in text) or (
                    step.action in ("volume", "brightness",
                                    "settings_toggle")
                    and text) or (
                    step.action in FILE_MUTATE_OPS and text) or (
                    step.action in FILE_OPS and text):
                # Read-back in hand: verifying with another
                # snapshot adds seconds and a failure mode
                # without adding evidence.
                ok, evidence = self._verify(
                    step, before, before, output)
                return before, ok, evidence
            # Legacy surface returned no read-back (app open, or
            # a media-key fallback): fall back to observing the
            # result (guarded by the caller).
            self.observe_count += 1
            after = self.surface.observe()
            ok, evidence = self._verify(step, before, after, output)
            return after, ok, evidence
        if _submit_search(
                f"{step.action} {step.target} {step.text}"):
            # Consequential steps keep full human pacing before
            # verification; speed never rushes a send/submit.
            self._sleep(self.pace)
            self.observe_count += 1
            after = self.surface.observe()
            ok, evidence = self._verify(step, before, after, output)
            return after, ok, evidence
        # App launches and dialog openings are slower than a DOM
        # click: poll for evidence on an action-scaled budget
        # (pace=0 in tests keeps verification immediate).
        budget = self.pace * (20 if step.action == "open" else
                              8 if step.action in ("click", "key")
                              else 2)
        # Bounded poll (dom15): same budget/interval/evidence
        # as the hand loop it replaces; pace=0 checks once.
        # The injectable sleeper is honoured so tests and
        # cancellation-aware sleepers keep working.
        from friday.polling import poll_until

        polls = [0]
        import inspect
        try:
            _params = inspect.signature(
                self.surface.observe).parameters
        except (TypeError, ValueError):
            _params = {}
        _poll_hint = "poll" in _params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD
            for p in _params.values())

        def _check():
            if kill_switch_blocked(self.kill) or \
                    self._control_check() == "cancel":
                exc = RuntimeError("cancelled by user")
                exc.cancelled = True
                raise exc
            self.observe_count += 1
            polls[0] += 1
            # First verify observe is always a full fresh
            # observe; repeat polls in the same burst pass
            # the poll hint so a substrate may reuse repeated
            # work (agent-desktop sole-window list cache).
            # Surfaces without the hint are called as before;
            # evidence demanded is identical either way.
            if polls[0] > 1 and _poll_hint:
                after = self.surface.observe(poll=True)
            else:
                after = self.surface.observe()  # evidence
            ok, evidence = self._verify(
                step, before, after, output)
            return ok, (after, ok, evidence)

        outcome = poll_until(
            _check, timeout_s=max(0.0, budget),
            interval_s=0.05, sleep=self._sleep)
        return outcome.value

    @staticmethod
    def _reliable_change(before: Observation,
                         after: Observation) -> bool:
        """Surface change that truncation cannot fabricate.

        diff().appeared/disappeared are inventory-set changes:
        when either inventory was capped (diff.truncated) a
        label can "appear" purely because the cap window
        shifted, so that alone is not evidence anything
        happened. Title/url/value/geometry/enabled changes
        are observed facts about matched elements and stay
        reliable; a complete-inventory diff is unchanged."""
        d = diff(before, after)
        if d.title_changed is True or d.url_changed is True \
                or d.value_changed is True or d.moved \
                or d.resized or d.enabled_changed \
                or d.state_changed:
            return True
        return bool((d.appeared or d.disappeared)
                    and d.truncated is False)

    @staticmethod
    def _inventory_complete(obs: Observation) -> bool:
        # Corrupt flags are unknown inventory, never complete.
        return getattr(obs, "truncated", False) is False \
            and getattr(obs, "text_truncated", False) is False

    @staticmethod
    def _exact_present(obs: Observation, text: str) -> bool:
        """Exact (case/whitespace/joiner-sensitive) presence.

        Observation.contains normalises case, whitespace, NFKC
        and format characters, so it cannot prove typed text
        landed exactly: autocorrect, a dropped emoji, a
        half-composed IME syllable and a collapsed double
        space all "contain" the goal. Only a literal substring
        of the read-back (CRLF spelling allowed) proves it."""
        if not text:
            return False
        variants = {text, text.replace("\n", "\r\n")}
        hays = [obs.text or "", obs.title or ""]
        for e in obs.elements:
            hays += [getattr(e, "value", "") or "",
                     getattr(e, "text", "") or "",
                     getattr(e, "name", "") or ""]
        return any(v in hay for v in variants for hay in hays)

    @staticmethod
    def _masked_exact(step: RoutineStep,
                      after: Observation) -> bool:
        """Password field read-back: mask glyphs only, and the
        mask length must equal the typed length exactly."""
        if "password" not in str(step.target or "").lower():
            return False
        for e in after.elements:
            value = getattr(e, "value", "") or ""
            label = (getattr(e, "label", "") or "").lower()
            if value and "password" in label and all(
                    ch in "•●*·" for ch in value):
                return len(value) == len(step.text or "")
        return False

    @staticmethod
    def _dirty_marker(obs: Observation) -> bool:
        """Unsaved-changes marker read back from title/tab
        labels: leading asterisk/dot (Notepad/VS Code style)
        or an explicit modified/unsaved tag. Body text is not
        judged: a document may discuss unsaved changes."""
        labels = [obs.title or ""] + [
            getattr(e, "label", "") or "" for e in obs.elements]
        for label in labels:
            if _re.match(r"\s*[*●•]\s*\S", label):
                return True
            # Trailing-asterisk style (crazy142):
            # "notes.txt* - Notepad" is dirty too.
            if _re.search(r"\S\*\s*(?:[-—–|]|$)", label):
                return True
            if _re.search(r"\(\s*(modified|unsaved)\s*\)"
                          r"|\bunsaved changes\b",
                          label, flags=_re.IGNORECASE):
                return True
        return False

    @staticmethod
    def _strip_attempt_diagnostics(text: str) -> str:
        """Delegate to the module-level stripper so step
        verification and result serialisation judge the
        identical main segment (fix94)."""
        return _strip_attempt_diagnostics(text)

    @staticmethod
    def _explicit_failure_text(text: str) -> bool:
        """Explicit failure wording beside an evidence claim:
        "evidence: playing; error: failed" is a failure report,
        never proof. "error=unknown" diagnostics are not, and
        neither is failure wording inside the trailing
        attempt-history bracket of a verified end state."""
        main = HumanOperator._strip_attempt_diagnostics(text)
        # Filename tokens are names, not verdicts (see
        # _failure_evidence): error-log.txt is not "error-".
        main = _re.sub(r"\S+\.[a-z0-9]{1,8}\b", " ",
                       main.lower())
        return bool(_re.search(
            r"(\b(error|failed|failure)\s*[:\-]"
            r"|\b(unverified|not sent|not done|"
            r"did not (?:send|complete|finish))\b)",
            main))

    @staticmethod
    def _media_state_claim_ok(target, step, low) -> bool:
        """Settled-state judgement for speed/loop/shuffle/
        download/chapter read-backs (crazy57)."""
        # Option wording in the settled segment
        # (crazy349) is an offer, never the end state:
        # "speed option 1.25x" / "repeat one option" /
        # "fullscreen option" passed as settled.  A
        # listing segment before a settled segment
        # ("options: 720p; quality is 720p") still
        # judges on the settled tail.
        if _re.search(r"\boptions?\b",
                      low.rsplit(";", 1)[-1]):
            return False
        if target in ("set_speed", "speed_up", "speed_down"):
            # A speed figure beside buffering (crazy204)
            # is not a settled playback speed; buffering
            # finished/complete is the settled shape.
            if _re.search(
                    r"(?<!finished )(?<!no longer )"
                    r"\b(?:buffering|loading)\b"
                    r"(?!\s+(?:finished|complete|done))", low):
                return False
            figures = []
            for m in _re.finditer(
                    r"(\d+(?:\.\d+)?)\s*(x\b|%)", low):
                # A bare option/available figure
                # (crazy296) is an offer, never the
                # settled rate.
                if _re.match(r"\s*(?:option|available)\b",
                             low[m.end():]):
                    continue
                # A bare speed label alone (crazy313) is
                # a picker option, not a settled rate;
                # a figure beside speed/playing wording
                # is the read-back.
                if _re.fullmatch(
                        r"(?:evidence:\s*)?"
                        r"\d+(?:\.\d+)?\s*x\.?",
                        low.strip()):
                    continue
                value = float(m.group(1))
                figures.append(
                    value / 100.0 if m.group(2) == "%"
                    else value)
            if not figures:
                # Colon/space figure (crazy240): "speed:
                # 1.5" is the same settled rate as "1.5x";
                # a bare number elsewhere is not.
                figures = [float(v) for v in _re.findall(
                    r"(?:playback\s+)?speed"
                    r"(?:\s+(?:set\s+to|is))?\s*[:=]?\s*"
                    r"(\d+(?:\.\d+)?)\b"
                    r"(?!\s*(?:minutes?|mins?|seconds?|"
                    r"secs?|%))", low)]
            figures = [f for f in figures
                       if 0.25 <= f <= 4.0]
            if target == "set_speed":
                try:
                    want = float(str(step.text or "").strip())
                except (TypeError, ValueError):
                    return False
                return bool(figures) and \
                    abs(figures[-1] - want) < 0.01
            if len(figures) < 2:
                # Direction wording (crazy331): "speed
                # increased/decreased" settles the step;
                # the last direction mention wins and the
                # opposite direction never proves it.
                _dirs17 = _re.findall(
                    r"speed\s+(increased|decreased|"
                    r"raised|lowered)\b", low)
                if _dirs17:
                    return _dirs17[-1] in (
                        "increased", "raised") \
                        if target == "speed_up" else \
                        _dirs17[-1] in (
                            "decreased", "lowered")
                return False
            return figures[-1] > figures[0] + 0.01 \
                if target == "speed_up" else \
                figures[-1] < figures[0] - 0.01
        if target.startswith(("loop_", "shuffle_")):
            modes = []
            for m in _re.finditer(
                    r"enable\s+(?:repeat|loop)\s+one|"
                    r"enable\s+(?:repeat|loop)\b|"
                    r"disable\s+(?:repeat|loop)\b|"
                    r"(?:repeat|loop)(?:\s+(?:is|turned))?"
                    r"\s*[:=]?\s*(one|all|off|1)\b|"
                    r"enable\s+shuffle\b|disable\s+shuffle\b|"
                    r"shuffle\s+(?:is\s+|turned\s+)?"
                    r"(on|off|enabled|disabled)\b|"
                    r"shuffle\s*[:=]\s*(on|off)\b", low):
                phrase = m.group(0)
                if phrase.startswith("enable") and \
                        "shuffle" in phrase:
                    modes.append(("shuffle", "off"))
                elif phrase.startswith("disable") and \
                        "shuffle" in phrase:
                    modes.append(("shuffle", "on"))
                elif phrase.startswith("enable") and \
                        phrase.endswith("one"):
                    modes.append(("loop", "all"))
                elif phrase.startswith("enable"):
                    modes.append(("loop", "off"))
                elif phrase.startswith("disable"):
                    modes.append(("loop", "one"))
                elif "shuffle" in phrase:
                    _mode12 = m.group(2) or m.group(3)
                    modes.append(("shuffle", {
                        "enabled": "on",
                        "disabled": "off"}.get(
                            _mode12, _mode12)))
                else:
                    modes.append(("loop", {
                        "1": "one"}.get(m.group(1),
                                        m.group(1))))
            kind, want = target.split("_", 1)
            kind = "loop" if kind == "loop" else "shuffle"
            relevant = [mode for k, mode in modes
                        if k == kind]
            return bool(relevant) and relevant[-1] == want
        if target == "download":
            states = []
            for m in _re.finditer(
                    r"not downloaded|download failed|"
                    r"storage full|not enough storage|"
                    r"download removed|removed download|"
                    r"downloading|downloaded|"
                    r"download complete|"
                    r"available offline|remove download",
                    low):
                states.append(m.group(0) in (
                    "downloaded", "download complete",
                    "available offline",
                    "remove download"))
            if not (bool(states) and states[-1]):
                return False
            want = " ".join(_re.findall(
                r"[a-z0-9]+",
                str(getattr(step, "text", "") or "").lower()))
            if not want:
                # Unnamed "download complete" alone names
                # no item (crazy168 pin); a named complete
                # below is exact identity (crazy223).
                return any(p in low for p in (
                    "downloaded", "available offline",
                    "remove download"))
            # Named offline download (crazy168): that exact
            # item downloaded, a neighbour's badge is not it.
            got = None
            for m in _re.finditer(
                    r"(?:downloaded(?: for offline)?|"
                    r"download complete|"
                    r"available offline)\s*:\s*([^;]+)", low):
                got = " ".join(_re.findall(
                    r"[a-z0-9]+", m.group(1)))
            if got is not None:
                return got == want
            # Suffix form (crazy240): "<item> downloaded"
            # names the same exact item before the badge;
            # "<item> download complete" (crazy279) is
            # the same suffix identity.
            for m in _re.finditer(
                    r"(?:evidence:\s*)?([^;]+?)\s+"
                    r"(?:downloaded|download complete)\b",
                    low):
                got = " ".join(_re.findall(
                    r"[a-z0-9]+", m.group(1)))
            if got == want:
                return True
            # Prefix form (crazy258): "downloaded <item>"
            # names the same exact item after the badge.
            for m in _re.finditer(
                    r"(?:downloaded|download complete)\s+"
                    r"(?!for\b)([^;]+)", low):
                got = " ".join(_re.findall(
                    r"[a-z0-9]+", m.group(1)))
            return got == want
        if target in _MEDIA4_TARGETS:
            return HumanOperator._media4_claim_ok(
                target, step, low)
        # Chapter step: identity must change the asked way.
        if "chapter" not in low or "unchanged" in low:
            return False
        nums = [int(n) for n in _re.findall(
            r"chapter\s+(\d+)", low)]
        if len(nums) >= 2:
            return nums[-1] > nums[0] \
                if target == "chapter_next" else \
                nums[-1] < nums[0]
        m = _re.search(r"chapter\s+(?:next|previous):\s*"
                       r"(.+?)\s*\(was\s+(.+?)\)", low)
        return bool(m) and \
            m.group(1).strip() != m.group(2).strip()

    @staticmethod
    def _media4_claim_ok(target, step, low) -> bool:
        """Settled-state judgement for media round 4
        read-backs (crazy82).  The last state mention is
        the settled one; action labels invert ("enable
        autoplay" / "unlike" / "remove from library" are
        offered in the opposite/current state); a bare
        label, a picker listing, a countdown or a
        neighbour identity names no end state."""
        def norm(value):
            return " ".join(_re.findall(
                r"[a-z0-9]+", str(value or "").lower()))

        def segment(pattern, strip_paren=True):
            """Last identity captured by pattern, normalised,
            trailing read-back parenthetical stripped (a
            subtitle qualifier parenthetical is identity,
            so that lane opts out)."""
            found = None
            for m in _re.finditer(pattern, low):
                found = m.group(1)
            if found is None:
                return None
            found = _re.split(r";|\|", found)[0]
            if strip_paren:
                found = _re.sub(
                    r"\s*\([^()]*\)\s*$", "", found)
            return norm(found)

        want_text = norm(getattr(step, "text", "") or "")

        def identity(pattern, exact=True, strip_paren=True):
            got = segment(pattern, strip_paren)
            if got is None or not got:
                return False
            if not want_text:
                return True
            return got == want_text if exact else \
                got.startswith(want_text + " ")

        # Settled removal/cancel tails (crazy130): a
        # removal, cancellation or not-added tail after
        # the claim is the settled state, whatever the
        # earlier segment said.
        def _veto_after(claim_at, phrases):
            return claim_at >= 0 and any(
                low.rfind(p) > claim_at for p in phrases)

        if target == "queue_add" and (
                "queue full" in low or "not added" in low):
            return False
        if target == "cast_to" and _veto_after(
                low.rfind("casting to"),
                ("not casting", "casting stopped",
                 "cast disconnected")):
            return False
        if target == "playlist_add" and _veto_after(
                low.rfind("added to playlist"),
                ("removed from playlist",)):
            return False
        if target == "watch_later_add" and \
                low.rfind("removed from watch later") > \
                max(low.rfind("added to watch later"),
                    low.rfind("saved to watch later")):
            return False
        if target == "premiere_notify" and _veto_after(
                max(low.rfind("reminder set"),
                    low.rfind("notifications on")),
                ("reminder cancelled", "reminder canceled",
                 "notifications off")):
            return False
        if target == "live_edge" and _veto_after(
                low.rfind("live edge"),
                ("behind live",)):
            return False
        if target == "episode_to" and _re.search(
                r"\b(?:trailer|teaser)\b", low) and \
                "trailer" not in want_text and \
                "teaser" not in want_text:
            # A trailer/teaser of the episode is not the
            # episode, in its own segment or trailing the
            # identity segment (crazy148).
            return False
        if target == "undislike":
            states = []
            for m in _re.finditer(
                    r"removed from disliked|not disliked|"
                    r"dislike removed|undisliked|"
                    r"(?<!un)disliked\b", low):
                states.append(m.group(0) != "disliked")
            return bool(states) and states[-1]
        if target in ("queue_move_up", "queue_move_down"):
            direction = target.rsplit("_", 1)[1]
            if "already at " + (
                    "top" if direction == "up"
                    else "bottom") in low:
                return False
            return identity(
                r"moved " + direction
                + r" in (?:the )?queue\s*:\s*([^;]+)")
        if target == "skip_ad":
            # "skipped ad" (crazy279) is the same settled
            # order as "ad skipped"; a Skip-ad button, a
            # countdown or an intro skip is not.
            skipped_at = max(
                low.rfind("ad skipped"),
                low.rfind("skipped ad"),
                low.rfind("advertisement skipped"),
                low.rfind("skipped the ad"),
                low.rfind("skipped the advertisement"),
                # Was-skipped order (crazy313).
                low.rfind("ad was skipped"),
                low.rfind("advertisement was skipped"))
            return skipped_at >= 0 and not any(
                low.rfind(p) > skipped_at for p in (
                    "ad playing", "skip ad in",
                    "ad break"))
        if target == "playlist_play":
            if "playback paused" in low or \
                    "playlist paused" in low:
                return False
            return identity(
                r"playlist playing\s*:\s*([^;]+)")
        if target == "queue_move_bottom":
            found = None
            for m in _re.finditer(
                    r"queue order\s*:\s*([^;]+)", low):
                found = m.group(1)
            if found is None:
                return False
            last = norm(found.split("|")[-1])
            return bool(last) and (
                not want_text or last == want_text)
        if target == "watch_later_remove":
            # Bare removal (crazy279) settles a current-
            # item remove; a named remove still needs
            # that exact identity after the colon.
            if not want_text:
                return "removed from watch later" in low
            return identity(
                r"removed from watch later\s*:\s*([^;]+)")
        if target == "unlike":
            states = []
            for m in _re.finditer(
                    r"removed from liked(?: songs)?|"
                    r"not liked|like removed|unliked|"
                    r"(?<!un)liked\b", low):
                states.append(m.group(0) != "liked")
            return bool(states) and states[-1]

        # Toggle families: distinct states, never cross-proof
        # (lyrics shown is not karaoke, PiP is not the
        # miniplayer, crossfade is not gapless).
        toggles = {
            "autoplay": r"autoplay",
            "crossfade": r"crossfade",
            "gapless": r"gapless(?:\s+playback)?",
            "lyrics": r"lyrics",
            "karaoke": r"karaoke(?:\s+mode)?",
            "subtitles": r"(?:subtitles|captions|cc)",
            "miniplayer": r"mini\s?player",
            "pip": r"(?:picture[-\s]in[-\s]picture|pip)",
            "fullscreen": r"full[-\s]?screen",
        }
        for family, phrase in toggles.items():
            if not target.startswith(family + "_"):
                continue
            if target == "subtitles_language":
                break
            if target == "lyrics_show" and want_text:
                # Language-named lyrics (crazy168): lyrics
                # showing in another language, or with no
                # language read back, is not the asked state.
                return identity(
                    r"lyrics\s*:\s*([^;]+)",
                    strip_paren=False)
            want_on = target.rsplit("_", 1)[1] in (
                "on", "show")
            states = []
            for m in _re.finditer(
                    r"(enable|disable|show|hide|open|close)"
                    r"\s+" + phrase + r"\b|"
                    + phrase +
                    r"\s*(?:are\s+|is\s+|turned\s+)?(?::\s*)?"
                    r"(on|off|enabled|disabled|active|"
                    r"inactive|shown|showing|hidden|hiding|"
                    r"open|opened|closed|visible)\b|"
                    + phrase +
                    r"\s*:\s*(?:next|auto[-\s]?generated|"
                    r"english|hindi|marathi|tamil|telugu|"
                    r"kannada|malayalam|bengali|punjabi|"
                    r"gujarati|urdu)\b|"
                    + phrase +
                    r"\s+\d+(?:\.\d+)?\s*(?:seconds?|secs?)\b",
                    low):
                verb, state = m.group(1), m.group(2)
                if verb:
                    # The offered action names the state it
                    # would leave: "enable X" = X is off,
                    # "show lyrics" = lyrics are hidden.
                    states.append(verb in (
                        "disable", "hide", "close"))
                elif state:
                    states.append(state in (
                        "on", "enabled", "active", "shown",
                        "showing", "open", "opened",
                        "visible"))
                else:
                    # "autoplay: next episode in 5s" is
                    # autoplay armed and firing.
                    states.append(True)
            if family == "fullscreen" and not states:
                # Bare/exited fullscreen (crazy240): the
                # settled segment naming fullscreen is
                # on; exited/left fullscreen is off.
                if _re.search(
                        r"(?:exited|left)\s+"
                        r"full[-\s]?screen\b", low):
                    states = [False]
                elif "button:" not in low and not _re.search(
                        # A fullscreen button label
                        # (crazy313) is an offer, not
                        # the settled fullscreen state.
                        r"full[-\s]?screen\s+button\b",
                        low) and _re.search(
                        r"full[-\s]?screen\b", low):
                    states = [True]
            if not states or states[-1] is not want_on:
                return False
            if target == "crossfade_on" and want_text:
                secs = [float(s) for s in _re.findall(
                    r"crossfade[^;]{0,24}?(\d+(?:\.\d+)?)"
                    r"\s*(?:seconds?|secs?|s\b)", low)]
                try:
                    want_secs = float(want_text)
                except ValueError:
                    return False
                return bool(secs) and \
                    abs(secs[-1] - want_secs) < 0.01
            return True

        if target == "queue_add":
            return identity(
                r"(?:queued|added to (?:the )?queue|"
                r"in queue)\s*:\s*([^;]+)") or identity(
                # Suffix form (crazy258): "<item> added
                # to queue" names the same exact item.
                r"(?:evidence:\s*)?([^;]+?)\s+added to "
                r"(?:the )?queue\b")
        if target in ("queue_next", "up_next"):
            # Will-play-next (crazy296): bare settles a
            # current-item queue-next, a named one needs
            # that exact item before the badge.
            if _re.search(r"\bwill play next\b", low):
                return identity(
                    r"(?:evidence:\s*)?([^;]+?)\s+"
                    r"will play next\b") or not want_text
            return identity(
                # Is-up-next suffix (crazy331): "<item>
                # is up next" names the exact item; a
                # neighbour is up next is not it.
                r"(?:evidence:\s*)?([^;]+?)\s+is\s+"
                r"up next\b") or identity(
                r"up next\s*:\s*([^;]+)") or \
                identity(r"play next\s*:\s*([^;]+)") or \
                identity(r"playing next\s*:\s*([^;]+)") or \
                identity(r"next up\s*:\s*([^;]+)") or \
                identity(
                    r"next in (?:the )?queue\s*:\s*([^;]+)")
        if target == "queue_show":
            if "queue empty" in low:
                return True
            got = segment(r"(?:^|[;:])\s*queue\s*:\s*(.+)")
            return bool(got)
        if target == "subtitles_language":
            # Exact language incl. qualifier: plain "Hindi"
            # is not "Hindi (auto-generated)", and a menu
            # listing the language is not a selection.
            if _re.search(
                    r"(?:subtitles|captions)\s+off\b", low):
                return False
            return identity(
                r"(?:subtitles|captions)\s+"
                r"(?:set\s+to|changed\s+to|"
                r"switched\s+to)\s+"
                r"([a-z][a-z \-]*(?:\([a-z \-]+\))?)",
                strip_paren=False) or identity(
                # "<language> subtitles on" (crazy296)
                # and "are on" (crazy313);
                # "<language> subtitles available" is
                # only an offer and never matches.
                r"(?:evidence:\s*)?([a-z][a-z \-]*?)\s+"
                r"(?:subtitles|captions)\s+"
                r"(?:are\s+|is\s+)?on\b",
                strip_paren=False) or identity(
                r"(?:subtitles|captions)\s*(?:on\s*)?"
                r"(?::\s*|\s+)(?!options\b)"
                r"([a-z][a-z \-]*"
                r"(?:\([a-z \-]+\))?)",
                strip_paren=False) or identity(
                # "subtitle language Hindi" (crazy258) is
                # the same settled selection.
                r"(?:subtitle|caption) language\s*"
                r"(?::\s*|\s+)([a-z][a-z \-]*"
                r"(?:\([a-z \-]+\))?)",
                strip_paren=False)
        if target == "audio_output":
            return identity(
                r"(?:audio output|output device|"
                r"playing on|sound output)\s*:\s*([^;]+)")
        if target == "cast_to":
            if _re.search(r"connecting to\b", low) and \
                    "casting to" not in low:
                return False
            return identity(r"casting to\s+([^;]+)") or \
                identity(r"cast\s*:\s*([^;]+)") or \
                identity(r"cast to\s+([^;]+)") or \
                identity(r"connected to\s+([^;]+)") or \
                identity(r"connected\s*:\s*([^;]+)")
        if target == "cast_stop":
            states = []
            for m in _re.finditer(
                    r"casting stopped|not casting|"
                    r"cast disconnected|"
                    r"disconnected from\b[^;]*|"
                    r"casting to\b", low):
                states.append(m.group(0) != "casting to")
            return bool(states) and states[-1]
        if target in ("like", "dislike"):
            states = []
            for m in _re.finditer(
                    r"(?<![a-z])(not |never )?"
                    r"(un|remove |undo )?"
                    r"(dislike|like)(d)?\b|"
                    r"button:\s*(un)?" + target + r"\b", low):
                phrase = m.group(0)
                if phrase.startswith("button:"):
                    # "unlike" offered = liked; bare "like"
                    # offered = not yet liked.
                    states.append(bool(m.group(5)))
                elif m.group(1) and m.group(4):
                    # "not liked" is the settled negative,
                    # never the past tense inside it.
                    states.append(False)
                elif m.group(3) != target:
                    # The opposite past tense ("disliked"
                    # beside a like claim) is a settled
                    # negative; a bare opposite offer is not.
                    if m.group(4):
                        states.append(False)
                elif m.group(2):
                    states.append(False)
                elif m.group(4):
                    states.append(True)
                # A bare verb mention is the offered
                # action, not the state.
            if not (bool(states) and states[-1]):
                return False
            if want_text:
                # A named like (crazy130) needs that exact
                # identity in the read-back, not a neighbour
                # liked beside it.
                return identity(
                    target + r"d\s*:\s*([^;]+)")
            return True
        if target == "save_library":
            states = []
            for m in _re.finditer(
                    r"saved to (?:your |the )?library|"
                    r"in your library|"
                    r"remove from (?:your |the )?library|"
                    r"not saved|save to (?:your |the )?library",
                    low):
                states.append(m.group(0) not in (
                    "not saved",) and not m.group(0).startswith(
                        "save to"))
            return bool(states) and states[-1]
        if target == "playlist_create":
            if "already exists" in low and \
                    "playlist created" not in low:
                return False
            return identity(r"playlist created\s*:\s*([^;]+)")
        if target == "playlist_add":
            if _re.search(r"add (?:it )?again\?", low) and \
                    "duplicate not added" not in low and \
                    "not added again" not in low:
                return False
            # Named-track add (crazy148): text is
            # "playlist|song"; both identities must read
            # back, a neighbour song in the playlist is not
            # the asked add.
            playlist, _sep, song = str(
                getattr(step, "text", "") or "").partition("|")
            want_playlist = norm(playlist)
            added = segment(
                r"added to playlist\s+(.+?)\s*:")
            if added is not None:
                if added != want_playlist:
                    return False
                if not song:
                    return True
                got_song = segment(
                    r"added to playlist\s+.+?\s*:\s*"
                    r"([^;]+)")
                return got_song == norm(song)
            # Added-to-<name> (crazy279): "added to Road
            # Trip" names the playlist exactly; its digit
            # twin "Road Trip 2" is a different playlist,
            # in either direction.
            added_to = segment(
                r"added to\s+(?!playlist\b|queue\b|"
                r"watch later\b|liked\b)([^;:]+)")
            if added_to is not None:
                if added_to != want_playlist:
                    return False
                return not song or norm(song) in low
            already = segment(
                r"already in playlist\s+([^;.]+)")
            return already == want_playlist and (
                "duplicate not added" in low
                or "not added again" in low) and (
                not song or norm(song) in low)
        if target == "resume_position":
            if "restarted from" in low or \
                    "from the beginning" in low:
                return False
            if not want_text and _re.search(
                    r"\bresumed\s+(?:playback|playing)\b|"
                    r"\bplayback\s+resumed\b", low):
                return True
            m = _re.search(
                r"resumed at\s+(?:(\d+):)?(\d+):(\d{2})\b",
                low) or _re.search(
                r"resumed\s+.+?\s+at\s+"
                r"(?:(\d+):)?(\d+):(\d{2})\b", low)
            if not m:
                return False
            secs = (int(m.group(1) or 0) * 3600
                    + int(m.group(2)) * 60
                    + int(m.group(3)))
            if secs <= 0:
                return False
            # Named resume (crazy148): that title, not a
            # neighbour resumed at a saved position.
            return not want_text or want_text in norm(low)
        if target == "chapter_to":
            if _re.search(r"chapters\s*:", low) and \
                    not _re.search(
                        r"chapter\s+" + _re.escape(want_text)
                        + r"\b\s*:", low):
                return False
            nums = _re.findall(r"chapter\s+(\d+)\b", low)
            return bool(nums) and nums[-1] == want_text
        if target == "live_edge":
            if _re.search(r"behind live\b", low) and \
                    "live edge" not in low:
                return False
            return bool(_re.search(
                r"(?:at\s+)?live edge\b", low))
        if target == "premiere_notify":
            if not _re.search(
                    r"reminder set|notifications? on|"
                    r"notify me:\s*on|premiere reminder",
                    low):
                return False
            return not want_text or want_text in norm(low)
        # Media round 5 (crazy108): same settled-last,
        # exact-identity judgement for the new lanes.
        raw_text = str(getattr(step, "text", "") or "")
        if target == "queue_remove":
            # Bare removal (crazy331) settles a current-
            # item remove; a named remove still needs
            # that exact identity after the colon.
            if not want_text:
                return "removed from queue" in low or \
                    "removed from the queue" in low
            return identity(
                r"removed from (?:the )?queue\s*:\s*([^;]+)")
        if target == "queue_clear":
            states = []
            for m in _re.finditer(
                    r"queue cleared|queue (?:is )?empty|"
                    r"queue\s*:\s*\S", low):
                states.append(
                    not m.group(0).startswith("queue:"))
            return bool(states) and states[-1]
        if target == "queue_move_top":
            order = segment(r"queue order\s*:\s*([^;]+)")
            if order is None:
                return False
            first = norm(segment(
                r"queue order\s*:\s*([^;|]+)"))
            return bool(first) and (
                not want_text or first == want_text)
        if target == "playlist_remove":
            playlist, _sep, song = raw_text.partition("|")
            found = None
            for m in _re.finditer(
                    r"removed from playlist\s+(.+?)\s*:\s*"
                    r"([^;]+)", low):
                found = (norm(m.group(1)), norm(m.group(2)))
            if found is None:
                return False
            return found[0] == norm(playlist) and (
                not song or found[1] == norm(song))
        if target == "audio_track":
            return identity(
                r"audio (?:track|language)\s+set\s+to\s+"
                r"([^;]+)", strip_paren=False) or identity(
                # Suffix form (crazy296): "<track> audio"
                # names the same exact track.
                r"(?:evidence:\s*)?([^;]+?)\s+audio\b",
                strip_paren=False) or identity(
                r"audio (?:track|language)\s*"
                r"(?::\s*|\s+)(?!options\b)([^;]+)",
                strip_paren=False) or identity(
                r"audio\s*:\s*([^;]+)",
                strip_paren=False) or identity(
                    r"audio\s+(?!output\b|track\b|"
                    r"language\b)([a-z][^;]+)",
                    strip_paren=False)
        if target == "seek_percent":
            m = None
            for m in _re.finditer(
                    r"seek_percent\s+(\d+(?:\.\d+)?)%\s*:\s*"
                    r"position\s+(\d+(?:\.\d+)?)s?\s+of\s+"
                    r"(\d+(?:\.\d+)?)s?", low):
                pass
            try:
                want_pct = float(raw_text)
            except ValueError:
                return False
            if m is None:
                # Exact percent read-back (crazy148):
                # "position 75%" settled, neighbour percent
                # or a percent-seek label alone is not.
                pcts = [float(v) for v in _re.findall(
                    r"position\s+(\d+(?:\.\d+)?)\s*%",
                    low)]
                return bool(pcts) and \
                    abs(pcts[-1] - want_pct) < 0.01
            pct, pos, dur = (float(m.group(1)),
                             float(m.group(2)),
                             float(m.group(3)))
            return dur > 0 and abs(pct - want_pct) < 0.01 \
                and abs(pos / dur * 100.0 - want_pct) <= 1.5
        if target == "quality_set":
            if "quality options" in low:
                return False
            # A quality figure beside buffering/loading
            # (crazy258) is not settled playing quality.
            if _re.search(
                    r"(?<!finished )(?<!no longer )"
                    r"\b(?:buffering|loading)\b"
                    r"(?!\s+(?:finished|complete|done))",
                    low):
                return False
            return identity(
                r"(?:video )?quality\s+(?:set to|is|"
                r"changed to|switched to)\s+"
                r"([^;]+)", strip_paren=False) or \
                identity(
                    r"(?:video )?quality\s*(?::\s*|\s+)"
                    r"(?!options\b)([^;]+)",
                    strip_paren=False) or identity(
                    r"playing in\s+"
                    r"(\d{3,4}p|4k|auto|highest|lowest)\b",
                    strip_paren=False) or identity(
                    # HD/selected suffix (crazy279):
                    # "720p HD" / "quality 720p selected"
                    # is the settled rung; "720p
                    # available" is only an offer.
                    r"(?:quality\s+)?"
                    r"(\d{3,4}p|4k)\s+"
                    r"(?:hd|selected|is\s+selected)\b",
                    strip_paren=False) or identity(
                    # Extreme/auto selected (crazy331):
                    # "highest quality selected" is the
                    # settled rung; "highest quality
                    # option" is only an offer.
                    r"(highest|lowest|auto)\s+quality\s+"
                    r"(?:selected|is\s+selected)\b",
                    strip_paren=False)
        if target == "skip_segment":
            segs = [m.group(1) or m.group(2)
                    for m in _re.finditer(
                        r"skipped\s+(intro|recap|credits|"
                        r"outro|sponsor)\b|"
                        r"(intro|recap|credits|outro|"
                        r"sponsor)\s+skipped\b", low)]
            return bool(segs) and segs[-1] == want_text
        if target == "watch_later_add":
            if not want_text and _re.search(
                    r"(?:added|saved) to watch later\b",
                    low):
                return True
            if identity(
                    r"(?:added|saved) to watch later\s*:\s*"
                    r"([^;]+)"):
                return True
            return identity(
                r"already in watch later\s*:\s*([^;]+)") \
                and "duplicate not added" in low
        if target == "sleep_timer":
            if want_text == "end of track":
                return bool(_re.search(
                    r"sleep timer\s*:\s*end of "
                    r"(?:track|song|episode)\b", low))
            figures = _re.findall(
                r"sleep timer\s*(?::|set for|for)?\s*"
                r"(\d+(?:\.\d+)?)\s*(?:minutes?|mins?)\b",
                low) or _re.findall(
                # Stop-in shape (crazy279): "will stop
                # in 30 minutes" is the same exact timer.
                r"(?:will stop|stops|stop playback) in\s+"
                r"(\d+(?:\.\d+)?)\s*(?:minutes?|mins?)\b",
                low)
            return bool(figures) and \
                figures[-1] == want_text
        if target == "sleep_timer_off":
            states = []
            for m in _re.finditer(
                    r"sleep timer\s*(?::\s*)?"
                    r"(?:turned\s+|switched\s+)?(off|"
                    r"cancelled|canceled|removed|"
                    r"\d+\s*minutes?|end of track)", low):
                states.append(m.group(1) in (
                    "off", "cancelled", "canceled",
                    "removed"))
            return bool(states) and states[-1]
        if target in ("episode_next", "episode_previous"):
            word = "next" if target == "episode_next" \
                else "previous"
            m = None
            for m in _re.finditer(
                    r"episode " + word + r"\s*:\s*(.+?)\s*"
                    r"\(was\s+(.+?)\)", low):
                pass
            if m is None:
                # Bare playing-next/previous (crazy296)
                # settles an unnamed step; an up-next
                # listing is not playing.
                if not want_text and _re.search(
                        r"\bplaying\s+" + word +
                        r"\s+episode\b", low):
                    return True
                # Named episode step (crazy186): the next
                # episode of that exact show playing; a
                # neighbour show or a bare SxxExx with no
                # before/after proof claims nothing.
                return bool(want_text) and identity(
                    word + r" episode playing\s*:\s*"
                    r"([^;]+)")

            def ep_code(value):
                code = _re.search(
                    r"s(\d{1,2})e(\d{1,3})\b", value)
                if code:
                    return (int(code.group(1)),
                            int(code.group(2)))
                num = _re.search(r"episode\s+(\d+)\b", value)
                return (0, int(num.group(1))) if num else None

            after, before = ep_code(m.group(1)), \
                ep_code(m.group(2))
            if after is None or before is None:
                return False
            if word == "next":
                return after == (before[0], before[1] + 1) \
                    or after == (before[0] + 1, 1)
            return after == (before[0], before[1] - 1)
        if target == "episode_to":
            code, _sep, show = raw_text.partition("|")
            code = code.strip().lower()
            found = None
            for m in _re.finditer(
                    r"(?:(?<!s)episode\s*:\s*|"
                    r"now playing\s*:?\s*|"
                    r"playback playing\s*:\s*)"
                    r"(s\d{1,2}e\d{1,3}|e\d{1,3})"
                    r"\b\s*:?\s*([^;]*)", low):
                found = m
            if found is None:
                # Season/episode words and spaced code
                # (crazy258): "now playing Season 2
                # Episode 3" / "now playing S2 E3" are the
                # same settled episode; an options listing
                # names no playing episode.
                _is_playing15 = _re.search(
                    r"\b(s\d{1,2}e\d{1,3})\s+is\s+"
                    r"playing\b", low)
                if _is_playing15:
                    return _is_playing15.group(1) == code \
                        and (not show or norm(show) in
                             norm(low))
                _words13 = None
                for _wm13 in _re.finditer(
                        r"(?:now playing|playback playing|"
                        r"playing)\s*:?\s*"
                        r"(?:s(\d{1,2})e(\d{1,3})|season\s+"
                        r"(\d{1,2})\s+episode\s+(\d{1,3})|"
                        r"s(\d{1,2})\s+e(\d{1,3})|"
                        # Episode-of-season (crazy279):
                        # "playing episode 3 of season 2"
                        # is the same settled episode; an
                        # up-next/next-episode listing is
                        # not playing and never matches.
                        r"episode\s+(\d{1,3})\s+of\s+"
                        r"season\s+(\d{1,2}))\b", low):
                    _words13 = _wm13
                if _words13 is None:
                    return False
                _s13 = int(_words13.group(1) or
                           _words13.group(3) or
                           _words13.group(5) or
                           _words13.group(8))
                _e13 = int(_words13.group(2) or
                           _words13.group(4) or
                           _words13.group(6) or
                           _words13.group(7))
                if code.startswith("s"):
                    _cm13 = _re.match(r"s(\d+)e(\d+)", code)
                    return bool(_cm13) and (
                        _s13, _e13) == (
                            int(_cm13.group(1)),
                            int(_cm13.group(2))) and (
                                not show or norm(show) in
                                norm(low))
                return _e13 == int(code[1:]) and (
                    not show or norm(show) in norm(low))
            got = found.group(1)
            if code.startswith("s"):
                code_ok = got == code
            else:
                # Episode-only request (crazy148): season
                # was not named, episode number is exact.
                code_ok = int(got.rsplit("e", 1)[1]) == \
                    int(code[1:])
            return code_ok and (not show or norm(show) in
                                norm(found.group(2)))
        return False

    @staticmethod
    def _verify_os_action(step: RoutineStep, before: Observation,
                          after: Observation, output: Any):
        """Strict read-back verification for media/volume/
        brightness in either step vocabulary. An ``evidence:``
        prefix is not a free pass: the reported state/level must
        match what was asked for."""
        text = _redact_cap(output, 2000) \
            if isinstance(output, str) else ""
        # Judge the final read-back segment only: earlier
        # ladder rungs in the [attempts: ...] bracket report
        # states that no longer hold (still playing before
        # the pause landed, still paused before the resume
        # landed) and must not override the verified end
        # state beside them.  The full text, diagnostics
        # included, is what a passing verdict returns.
        main = HumanOperator._strip_attempt_diagnostics(text)
        low = main.lower()
        if _re.search(
                r"\b(muted|unmuted|playing|paused|sent|done|"
                r"verified|confirmed)\s*=\s*"
                r"(false|no|0)\b", low):
            return False, text or "negated read-back"
        target = str(step.target or "").strip().lower()
        if step.action == "media":
            target = {"resume": "play", "stop": "pause",
                      "skip": "next", "prev": "previous",
                      "back": "previous"}.get(target, target)
            # Playback-state targets (crazy57): a playing
            # flag beside the wrong speed / loop mode /
            # shuffle / download state is not the asked end
            # state.  The last state mention is the settled
            # one; action labels invert ("enable repeat
            # one" is offered while repeat-all is current).
            if target in ("set_speed", "speed_up",
                          "speed_down", "loop_one", "loop_all",
                          "loop_off", "shuffle_on",
                          "shuffle_off", "download",
                          "chapter_next", "chapter_previous") \
                    or target in _MEDIA4_TARGETS:
                if HumanOperator._explicit_failure_text(text):
                    return False, f"media read-back: {text}"
                ok = HumanOperator._media_state_claim_ok(
                    target, step, low)
                return (ok, text if ok else
                        f"{target} not verified: {text}")
            # Countdown / scheduled-live / seek-disabled
            # walls (crazy82): a premiere or scheduled
            # stream has not started, an autoplay countdown
            # is not the next item, and a live stream that
            # disables seeking cannot prove a seek -- a
            # playing flag beside any of these is not the
            # asked end state.  A genuinely live stream
            # playing still claims play.
            if target in ("play", "next", "previous",
                          "spotify_search_play") and _re.search(
                    r"premieres?\s+(?:in|on|at)\b|"
                    r"premiere countdown|"
                    r"premiere waiting room|"
                    r"waiting for (?:the )?premiere|"
                    r"(?:stream|live|show) starts in\b|"
                    r"starts in \d+\s*(?:hours?|minutes?|days?)",
                    low):
                return False, (
                    f"media read-back not started: {text}")
            # Trailer/preview/teaser playback (crazy204) is
            # not the item itself, in either step vocabulary
            # or trailing a genuine segment as a silent
            # extra; a step that itself names the trailer
            # is judged on its own identity.
            if target in ("play", "next", "previous",
                          "spotify_search_play") and _re.search(
                    r"\b(?:trailer|teaser|preview)\b"
                    r"[^;]{0,30}\bplaying\b|"
                    r"\bplaying\b[^;]{0,30}"
                    r"\b(?:trailer|teaser|preview)\b", low) \
                    and not _re.search(
                        r"\b(?:trailer|teaser|preview)\b",
                        str(step.text or "").lower()):
                return False, (
                    f"media read-back trailer/preview: {text}")
            if target == "next" and _re.search(
                    r"autoplay[^;]{0,40}next (?:episode|song|"
                    r"track|video) in \d|"
                    r"next (?:episode|song|track) (?:starts|"
                    r"playing) in \d", low):
                return False, (
                    f"next not verified (countdown): {text}")
            if target in ("seek_back", "seek_forward",
                          "seek_to") and _re.search(
                    r"seek(?:ing)? disabled|"
                    r"cannot seek|seek not available|"
                    r"live stream[^;]{0,40}seek", low):
                return False, (
                    f"seek not verified (live): {text}")
            if "playback" in low:
                if HumanOperator._explicit_failure_text(text):
                    return False, f"media read-back: {text}"
                # A wall beside the playing flag (crazy57):
                # age-gate / sign-in-to-continue / region
                # block text in the settled segment means the
                # content is gated, whatever the flag says.
                # A downloaded badge beside playing is not a
                # wall and stays acceptable.
                if target in ("play", "next", "previous",
                              "spotify_search_play") and any(
                        phrase in low for phrase in (
                            "sign in to confirm your age",
                            "confirm your age",
                            "verify your age",
                            "age-restricted", "age restricted",
                            "sign in to continue watching",
                            "sign in to continue listening",
                            "sign in to continue playing",
                            "log in to continue watching",
                            "not available in your country",
                            "not available in your region",
                            "not available in your market",
                            "unavailable in your country",
                            "unavailable in your region",
                            "drm error", "drm protected",
                            "playback failed due to drm")):
                    return False, (
                        f"media read-back gated: {text}")
                # Settled-tail walls (crazy108): stall /
                # unavailable / removed / paywall / ad-break
                # / ended annotations after the identity
                # segment mean the content is not playing,
                # whatever the flag says.  The identity
                # segment itself is exempt: a song called
                # "Premium Required" is a title, not a wall.
                # Muted/volume-0 autoplay is not audible
                # play for play/search-play; a skip landing
                # muted keeps the user's mute and still
                # counts as the skip.
                _tail = ";".join(low.split(";")[1:])
                if target in ("play", "next", "previous",
                              "spotify_search_play") and any(
                        phrase in _tail for phrase in (
                            "network stalled", "playback stalled",
                            "connection lost", "reconnecting",
                            "paused for ad", "ad break",
                            "premium required",
                            "only available with premium",
                            "subscribe to watch",
                            "subscribe to listen",
                            "rent to watch", "purchase to watch",
                            "this video is unavailable",
                            "video unavailable",
                            "track unavailable",
                            "content unavailable",
                            "removed by uploader",
                            "removed by the uploader",
                            "has been removed",
                            "playback ended", "loading...",
                            # Round-6 walls (crazy130).
                            "sponsored", "ad playing",
                            "skip ad in",
                            "sign in to watch",
                            "sign in to listen",
                            "members only",
                            "age verification",
                            "private video",
                            "copyright blocked",
                            "content is not available",
                            "stream offline",
                            "live stream ended",
                            "stream ended",
                            "playback error",
                            "network error",
                            "connection error",
                            "drm protected",
                            "license expired",
                            "region locked",
                            "geo blocked", "geoblocked",
                            "error code",
                            # Round-7 wall (crazy148): a
                            # still-watching prompt has
                            # paused playback for a human.
                            "still watching",
                            "are you still there")):
                    return False, (
                        f"media read-back gated: {text}")
                if target in ("play", "next",
                              "spotify_search_play") and any(
                        phrase in _tail for phrase in (
                            "end of playlist", "end of queue",
                            "no next track")):
                    return False, (
                        f"media read-back at end: {text}")
                if target == "previous" and any(
                        phrase in _tail for phrase in (
                            "start of playlist",
                            "no previous track")):
                    return False, (
                        f"media read-back at start: {text}")
                if target in ("play", "spotify_search_play") \
                        and (_re.search(r"(?<!un)\bmuted\b",
                                        _tail)
                             or _re.search(
                                 r"volume\s*[:=]?\s*0\s*%",
                                 _tail)):
                    return False, (
                        f"media read-back muted: {text}")
                # A paused flag beside an ad playing
                # (crazy204) is not a settled pause: the
                # insertion is what is audible.
                if target == "pause" and any(
                        phrase in _tail for phrase in (
                            "ad playing", "sponsored",
                            "ad break")):
                    return False, (
                        f"media read-back ad: {text}")
                want = {"pause": "paused", "play": "playing",
                        "spotify_search_play": "playing"
                        }.get(target)
                # Negated read-back ("not playing", "playing,
                # not paused") contains the wanted word but
                # reports the opposite state.
                _resumed15 = want == "playing" and \
                    _re.search(
                        r"\bplayback\s+(?:resumed|started)\b|"
                        r"\b(?:resumed|started)\s+playback\b|"
                        r"\bstarted\s+playing\b", low)
                if want and not _resumed15 and (
                        want not in low or _re.search(
                            r"\b(not|never|no longer)\s+"
                            + want + r"\b", low)):
                    return False, f"media read-back: {text}"
                if target == "play" and "playback paused" in low:
                    return False, f"media read-back: {text}"
                if target == "pause" and "playback playing" in low:
                    return False, f"media read-back: {text}"
                # Named pause (crazy186): that exact item
                # paused, a neighbour paused beside it or
                # a bare paused flag is not the asked state.
                if target == "pause" and str(
                        step.text or "").strip():
                    _want_pause = " ".join(_re.findall(
                        r"[a-z0-9]+",
                        str(step.text).lower()))
                    _got_pause = None
                    for _pm in _re.finditer(
                            r"playback paused\s*:\s*([^;]+)",
                            low):
                        _got_pause = " ".join(_re.findall(
                            r"[a-z0-9]+", _pm.group(1)))
                    if _got_pause != _want_pause:
                        return False, (
                            f"pause not verified: {text}")
                # Timeline proof in the final segment is not
                # loosened by stripping attempt history: a
                # playing flag whose position did not advance
                # is not resume/next proof, and a paused flag
                # whose position kept advancing is not pause
                # proof.  (Frozen beside paused, advancing
                # beside playing, are the confirming shapes.)
                if target in ("play", "next", "previous",
                              "spotify_search_play") and \
                        _re.search(
                            r"(position (?:did not|does not|"
                            r"has not) advance|position frozen|"
                            r"frozen (?:position|timeline)|"
                            r"playing flag verified; position)",
                            low):
                    return False, (
                        f"media read-back frozen: {text}")
                # Buffering is not playing: a spinner/still-
                # loading read-back beside a playing flag is
                # an unproven end state.  "Buffering
                # finished/complete" is the settled shape.
                if target in ("play", "next", "previous",
                              "spotify_search_play") and \
                        _re.search(
                            r"(?<!finished )(?<!no longer )"
                            r"\bbuffering\b"
                            r"(?!\s+(?:finished|complete|done))"
                            r"|\bspinner (?:shown|visible|spinning)\b"
                            r"|\bstill loading\b", low):
                    return False, (
                        f"media read-back buffering: {text}")
                if target == "pause" and _re.search(
                        r"(position (?:kept |still |is )?"
                        r"advancing|position advanced while "
                        r"paused|advancing while paused)", low):
                    return False, (
                        f"media read-back not frozen: {text}")
                if target in ("seek_back", "seek_forward",
                              "seek_to"):
                    # The read-back must name THIS seek: a
                    # position beside the opposite direction
                    # is the other seek's evidence.
                    opposite = {
                        "seek_back": "seek_forward",
                        "seek_forward": "seek_back"}.get(target)
                    if "position" not in low or (
                            opposite and opposite in low) or (
                            target == "seek_to"
                            and "seek_to" not in low
                            and "seek to" not in low):
                        return False, (
                            f"seek not verified: {text}")
                    # Figures are exact (crazy108): the
                    # settled position must be the asked
                    # position (or the named clamp), and a
                    # relative seek must name the asked
                    # amount -- position 900s is not a
                    # seek to 90s.
                    _positions = []
                    for _pm in _re.finditer(
                            r"position\s+(?:(\d+):)?(\d+)"
                            r"(?::(\d{2}))?s?\b", low):
                        if _pm.group(3) is not None:
                            _positions.append(
                                int(_pm.group(1) or 0) * 3600
                                + int(_pm.group(2)) * 60
                                + int(_pm.group(3)))
                        elif _pm.group(1) is not None:
                            # m:ss clock position.
                            _positions.append(
                                int(_pm.group(1)) * 60
                                + int(_pm.group(2)))
                        else:
                            _positions.append(
                                float(_pm.group(2)))
                    try:
                        _want_secs = float(
                            str(step.text or "").strip())
                    except (TypeError, ValueError):
                        _want_secs = None
                    _named = _re.findall(
                        r"\((?:seek_to|seek_forward|"
                        r"seek_back)\s+(\d+(?:\.\d+)?)s",
                        low)
                    if _want_secs is not None and _named \
                            and abs(float(_named[-1])
                                    - _want_secs) > 0.01:
                        return False, (
                            f"seek not verified: {text}")
                    if target == "seek_to" \
                            and _want_secs is not None:
                        _clamp = _re.findall(
                            r"clamped to\s+(\d+(?:\.\d+)?)s",
                            low)
                        _expect_pos = float(_clamp[-1]) \
                            if _clamp else _want_secs
                        if not _positions or abs(
                                _positions[-1]
                                - _expect_pos) > 3.0:
                            return False, (
                                f"seek not verified: {text}")
                if target in ("next", "previous") and any(
                        marker in low for marker in (
                            "unchanged", "unverified",
                            "playback paused")):
                    # An accepted-but-unchanged/paused skip is
                    # a failure with a caveat, never done.
                    return False, (
                        f"{target} not verified: {text}")
                # Judge the LAST playback segment: an earlier
                # genuine successor beside a final placeholder
                # segment is a placeholder end state, and a
                # placeholder/advertisement identity is never
                # a next track however it is worded.  A
                # symbol title by a real artist still is.
                segments = list(_re.finditer(
                    r"(?:final )?playback (playing|paused):"
                    r"\s*", main, _re.IGNORECASE))
                if segments and target in (
                        "next", "previous", "play",
                        "spotify_search_play"):
                    last_seg = segments[-1]
                    tail = main[last_seg.end():]
                    tail = _re.split(
                        r";\s| \|\s", tail, maxsplit=1)[0]
                    identity = _re.sub(
                        r"\s*\([^()]*\)\s*$", "", tail).strip()
                    # Trailing note may itself contain
                    # parentheses; identity is up to the
                    # first " (" after the artist separator.
                    by_at = identity.lower().rfind(" by ")
                    if by_at >= 0:
                        note_at = identity.find(
                            " (", by_at)
                        if note_at >= 0:
                            identity = identity[:note_at]
                    if last_seg.group(1).lower() == "playing" \
                            and identity.lower().endswith(
                                " by"):
                        identity = identity + " "
                    if last_seg.group(1).lower() == "playing" \
                            and " by " in identity.lower():
                        parts = _re.split(
                            r"\s+by\s+", identity,
                            flags=_re.IGNORECASE)
                        seg_title = " by ".join(parts[:-1])
                        seg_artist = parts[-1].strip()
                        from friday.human.surfaces import (
                            DesktopSurface as _DS)
                        title_words = _DS._norm_words(seg_title)
                        artist_words = _DS._norm_words(
                            seg_artist)
                        if (not title_words
                                and not artist_words) or (
                                # A sponsored/ad/promo
                                # identity is insertion UI
                                # whoever the advertiser
                                # named as artist is
                                # (crazy130).
                                title_words in (
                                    ["advertisement"], ["ad"],
                                    ["sponsored"], ["promo"])):
                            return False, (
                                "final playback segment is "
                                "a placeholder/advertisement "
                                f"identity: {text}")
                        # Ad countdown / pod wording as the
                        # final title is insertion UI text,
                        # whoever the advertiser named as
                        # artist is: never a next/resumed
                        # track.
                        seg_joined = " " + " ".join(
                            title_words) + " "
                        if any(phrase in seg_joined
                               for phrase in (
                                   " ad will end ",
                                   " ad ends in ",
                                   " after this ad ",
                                   " skip ad in ")) or _re.search(
                                r"^\s*ad \d+ of \d+\s*$",
                                seg_joined):
                            return False, (
                                "final playback segment is "
                                "an ad countdown/pod "
                                f"identity: {text}")
                if target == "spotify_search_play" or (
                        target == "play" and str(
                            step.text or "").strip()):
                    # Named play (crazy204) is judged on the
                    # same exact identity as search-play: a
                    # remix, a wrong artist or a neighbour
                    # playing is not the asked recording.
                    # Exact title AND artist as separate
                    # fields in the read-back segment.  A
                    # combined "<title> by <artist>" title
                    # field with an empty artist renders as
                    # "...: <title> by <artist> by " and must
                    # not pass on substring overlap -- that is
                    # an episode about the song, not the song.
                    query = str(step.text or "").strip()
                    m = _re.match(
                        r"^(?P<title>.+)\s+by\s+(?P<artist>.+)$",
                        query, _re.IGNORECASE)
                    if m:
                        # Same identity judgement as the
                        # surface: a benign qualifier in the
                        # title field ("(Remastered)") or a
                        # co-artist credit after the requested
                        # artist is the same recording, while
                        # a vault/version/slowed qualifier or
                        # a different artist is not.  Try every
                        # title/artist split of the last
                        # playback segment; a combined-title
                        # episode renders an empty or dangling
                        # artist and satisfies none.
                        from friday.human.surfaces import (
                            DesktopSurface as _DS)
                        from friday.windows.audio import (
                            MediaState as _MS)
                        exact_ok = False
                        if segments:
                            tail = main[segments[-1].end():]
                            tail = _re.split(
                                r";\s| \|\s", tail,
                                maxsplit=1)[0].strip()
                            splits = [mm.start() for mm in
                                      _re.finditer(
                                          r"\s+by\s+", tail,
                                          _re.IGNORECASE)]
                            for at in splits:
                                cand_title = tail[:at].strip()
                                cand_artist = tail[
                                    at:].strip()
                                cand_artist = _re.sub(
                                    r"^by\s+", "", cand_artist,
                                    flags=_re.IGNORECASE)
                                note_at = cand_artist.find(
                                    " (")
                                if note_at >= 0:
                                    cand_artist = \
                                        cand_artist[:note_at]
                                cand_artist = \
                                    cand_artist.strip()
                                if not cand_artist or \
                                        cand_artist.lower(
                                        ).endswith(" by"):
                                    continue
                                if _DS._track_matches(
                                        _MS(cand_title,
                                            cand_artist,
                                            True, "spotify"),
                                        query):
                                    exact_ok = True
                                    break
                        if not exact_ok:
                            return False, (
                                "exact title+artist not in "
                                f"read-back: {text}")
                    elif query and segments:
                        # Title-only named play: the last
                        # segment's title (before its artist)
                        # must be that exact title; a
                        # neighbour or a version qualifier
                        # is a different recording.
                        _tail10 = main[segments[-1].end():]
                        _tail10 = _re.split(
                            r";\s| \|\s", _tail10,
                            maxsplit=1)[0].strip()
                        _cand10 = _re.split(
                            r"\s+by\s+", _tail10,
                            flags=_re.IGNORECASE)[0]
                        def _norm10(v):
                            return " ".join(_re.findall(
                                r"[a-z0-9]+", v.lower()))
                        if _norm10(_cand10) != _norm10(query):
                            return False, (
                                "exact title not in "
                                f"read-back: {text}")
                    elif step.expect and \
                            step.expect.lower() not in low:
                        return False, (
                            f"expected {step.expect!r} not in "
                            f"read-back: {text}")
                if step.expect and step.expect.lower() in (
                        "paused", "playing") \
                        and step.expect.lower() not in low:
                    return False, (
                        f"expected {step.expect!r} not in "
                        f"read-back: {text}")
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
            if text.startswith("evidence:") and not _re.search(
                    r"(\b(error|failed|failure)\s*[:\-]|"
                    r"\b(unchanged|unverified|not playing|"
                    r"not paused)\b)", low):
                # A bare evidence prefix is not playback proof:
                # play/pause/skip need a state or now-playing
                # report, and any expectation must appear.
                if step.expect and \
                        step.expect.lower() not in low:
                    return False, text
                if target in ("play", "pause", "next",
                              "previous") and not _re.search(
                        r"\b(now playing|playing|paused|"
                        r"track|song|title)\b", low):
                    return False, text
                # Next-song listing (crazy331): "next
                # song is X" / "up next: X" names what
                # follows, never that the skip landed.
                if target in ("next", "previous") and \
                        _re.search(
                            r"\b(?:next|previous)\s+"
                            r"(?:song|track|episode)\s+is\b|"
                            r"\bup next\b|\bnext up\b",
                            low) and not _re.search(
                                r"\b(?:skipped|playing|"
                                r"now playing)\b", low):
                    return False, text
                # A transport button label (crazy313) is
                # an offer, never the settled step; a
                # seek amount/position beside it must be
                # the asked amount/position exactly.
                if target in ("play", "pause", "next",
                              "previous", "seek_back",
                              "seek_forward", "seek_to") \
                        and _re.search(
                            r"\b(?:next|previous|prev|play|"
                            r"pause|seek|forward|rewind)"
                            r"(?:\s+(?:track|song|episode))?"
                            r"\s+button\b", low) \
                        and not _re.search(
                            r"\b(?:playing|paused|skipped|"
                            r"seeked)\b", low):
                    return False, text
                if target in ("seek_back", "seek_forward"):
                    _amt16 = _re.findall(
                        r"(?:seeked|went|moved|jumped|"
                        r"skipped)\s+"
                        r"(?:forward|back|backward|ahead)\s+"
                        r"(\d+(?:\.\d+)?)\s*"
                        r"(?:seconds?|secs?)\b|"
                        r"(?:forwarded|rewound)\s+"
                        r"(\d+(?:\.\d+)?)\s*"
                        r"(?:seconds?|secs?)\b", low)
                    _amt16 = [a or b for a, b in _amt16]
                    try:
                        _want16 = float(
                            str(step.text or "").strip())
                    except (TypeError, ValueError):
                        _want16 = None
                    if _amt16 and _want16 is not None \
                            and abs(float(_amt16[-1])
                                    - _want16) > 0.01:
                        return False, text
                if target == "seek_to":
                    _pos16 = []
                    for _pm16 in _re.finditer(
                            # Jumped-to clock (crazy331):
                            # "jumped to 1:05" is the same
                            # exact position read-back.
                            r"(?:position|jumped\s+to|"
                            r"seeked\s+to)\s+"
                            r"(?:(\d+):)?(\d+)"
                            r"(?::(\d{2}))?s?\b", low):
                        if _pm16.group(3) is not None:
                            _pos16.append(
                                int(_pm16.group(1) or 0)
                                * 3600
                                + int(_pm16.group(2)) * 60
                                + int(_pm16.group(3)))
                        elif _pm16.group(1) is not None:
                            _pos16.append(
                                int(_pm16.group(1)) * 60
                                + int(_pm16.group(2)))
                        else:
                            _pos16.append(
                                float(_pm16.group(2)))
                    try:
                        _want16 = float(
                            str(step.text or "").strip())
                    except (TypeError, ValueError):
                        _want16 = None
                    if _pos16 and _want16 is not None \
                            and abs(_pos16[-1]
                                    - _want16) > 3.0:
                        return False, text
                # Bare-evidence walls (crazy258): the ad/
                # buffering vetoes are not playback-form
                # only -- "paused; ad playing", "buffering
                # <title> by <artist>" and "ad playing;
                # <title> by <artist>" claim no end state.
                if target in ("play", "pause", "next",
                              "previous",
                              "spotify_search_play") and (
                        _re.search(
                            r"(?<!finished )(?<!no longer )"
                            r"\b(?:buffering|loading)\b"
                            r"(?!\s+(?:finished|complete|"
                            r"done))", low)
                        or any(p in low for p in (
                            "ad playing", "sponsored",
                            "paused for ad", "ad break",
                            "skip ad in"))):
                    return False, (
                        f"media read-back gated: {text}")
                # Named play in now-playing form (crazy240)
                # is judged on exact identity like the
                # playback form: a plain recording never
                # satisfies a live/slowed ask, and a
                # neighbour artist is not the asked track.
                if target in ("play",
                              "spotify_search_play") and \
                        str(step.text or "").strip():
                    _seg12 = None
                    for _sm12 in _re.finditer(
                            # Colon optional (crazy258):
                            # "now playing <title> - remix
                            # by <artist>" is judged on the
                            # same exact identity.
                            r"(?:now playing|playing now)"
                            r"\s*:?\s*([^;]+)", main,
                            _re.IGNORECASE):
                        _seg12 = _sm12.group(1).strip()
                    if _seg12 is not None:
                        from friday.human.surfaces import (
                            DesktopSurface as _DS12)
                        from friday.windows.audio import (
                            MediaState as _MS12)
                        _ok12 = False
                        for _at12 in [mm.start() for mm in
                                      _re.finditer(
                                          r"\s+by\s+",
                                          _seg12,
                                          _re.IGNORECASE)]:
                            _ct12 = _seg12[:_at12].strip()
                            _ca12 = _re.sub(
                                r"^by\s+", "",
                                _seg12[_at12:].strip(),
                                flags=_re.IGNORECASE)
                            _note12 = _ca12.find(" (")
                            if _note12 >= 0:
                                _ca12 = _ca12[:_note12]
                            if _ca12.strip() and \
                                    _DS12._track_matches(
                                        _MS12(
                                            _ct12,
                                            _ca12.strip(),
                                            True, "spotify"),
                                        str(step.text)):
                                _ok12 = True
                                break
                        if not _ok12:
                            return False, (
                                "exact title+artist not "
                                f"in read-back: {text}")
                    elif " by " in str(
                            step.text or "").lower():
                        # Named play with no playing segment
                        # (crazy258): a bare identity mention
                        # is not playback; the exact identity
                        # beside a playing state is.
                        _want13 = " ".join(_re.findall(
                            r"[a-z0-9]+",
                            str(step.text).lower()))
                        _got13 = " ".join(_re.findall(
                            r"[a-z0-9]+", low))
                        if _want13 not in _got13 or not \
                                _re.search(
                                    r"\b(?:playing|resumed)\b",
                                    low):
                            return False, (
                                "exact title+artist not "
                                f"playing in read-back: "
                                f"{text}")
                return True, text
            # Media-key fallback: only an observed surface change
            # (track title/state) counts as evidence.
            if (before.title or before.elements) and \
                    HumanOperator._reliable_change(before, after):
                return True, ("evidence: surface changed to "
                              f"{after.title!r} after {text}")
            return False, (text or "media control gave no "
                           "playback evidence")
        # volume / brightness
        # "error=unknown" diagnostics inside a real read-back
        # are not an error report; "error: ..." is.
        _bad_readback = bool(_re.search(
            r"(\b(error|failed|failure)\s*[:\-]|"
            r"\b(unchanged|unverified|not muted|"
            r"not unmuted)\b)", low))
        if step.action == "volume" and target in (
                "mute", "unmute"):
            if _bad_readback:
                return False, text or "no volume evidence"
            # Exact state word, settled last (crazy130):
            # "unmuted" contains "muted", and an earlier
            # mention beside a final opposite state is
            # drift, not the end state.
            _mute_states = [
                m.group(0) == "muted"
                for m in _re.finditer(
                    r"\b(?:unmuted|muted)\b", low)]
            if target == "mute" and _mute_states \
                    and _mute_states[-1]:
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
            if target == "unmute" and _mute_states \
                    and not _mute_states[-1] \
                    and not _re.search(
                        r"volume\s*[:=]?\s*0\s*%", low):
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
            return False, text or "no volume evidence"
        if step.action in ("volume", "brightness") and \
                target in ("up", "down"):
            # Directional step: a measured read-back figure
            # is the evidence; the opposite direction named
            # in the read-back, or a bare digit (the step
            # size echoed back), is not.
            opposite = "down" if target == "up" else "up"
            if _bad_readback or _re.search(
                    r"\b(?:volume|brightness)\s+" + opposite + r"\b",
                    low) or not _re.search(
                        r"read-?back[^0-9]{0,24}\d", low):
                return False, text or f"no {step.action} evidence"
            return True, text
        if _bad_readback or \
                HumanOperator._explicit_failure_text(text):
            return False, text or "no volume evidence"
        want_level = HumanOperator._level_fraction(
            step.text if target == "set" else target)
        if want_level is None:
            return False, (f"{step.action} target "
                           f"{step.target!r} is not a level")
        if step.action == "volume" and want_level > 0 \
                and _re.search(r"(?<!un)\bmuted\b", low):
            # Level exact but muted is inaudible, not the
            # asked volume end state (crazy108).
            return False, (
                f"read-back {text!r} is muted at "
                f"{want_level:.2f}")
        # The last labelled figure is the settled level,
        # read-back or plain: "volume 30% (endpoint
        # read-back level 0.550)" ends on the actual level,
        # and "read-back volume 40%; volume 70%" ends on
        # drift, not the earlier figure (crazy108).
        labelled = [m.group(1) for m in _re.finditer(
            r"(?:read-?back[^0-9]{0,24}|"
            r"(?:level|volume|brightness)\s*[:=]?\s*)"
            r"(\d+(?:\.\d+)?)\s*%?", low)]
        all_numbers = _re.findall(r"\d+(?:\.\d+)?", main)
        # An unrelated number elsewhere in a long read-back
        # (a track number, a year) is not the level.
        # The last labelled figure is the settled level:
        # correction history ending on target passes, an
        # on-target figure followed by a settled figure
        # elsewhere is drift and does not.
        numbers = [float(labelled[-1])] if labelled else (
            [float(all_numbers[0])]
            if len(all_numbers) == 1 else [])
        for got in numbers:
            fraction = got / 100.0 if got > 1.5 else got
            if abs(fraction - want_level) <= 0.02 + 1e-9:
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
        return False, (f"read-back {text!r} does not match "
                       f"requested {want_level:.2f}")

    @staticmethod
    def _verify_window_step(action, before, after, output):
        """Window chord read-back (crazy59, exact lane crazy99).

        The surface enumerates windows + monitors into
        ``Observation.window_state``; verification judges the
        exact window (hwnd+pid+process) through
        ``window_state.verify_window_action`` against the
        work area of its own monitor.  Fullscreen/modal/hung
        windows swallow chords, a focus steal changes
        identity, Win+D toggles back, Alt+F4 can raise a save
        dialog instead of closing: all fail honestly.

        No enumeration (surface cannot enumerate, identity
        unknown) is an honest unverified, never a relative
        pass on title/process/geometry hints: a twin window
        or a different app's snap produces exactly those
        hints.  Exact data present always outranks hints."""
        text = output if isinstance(output, str) else ""
        if HumanOperator._explicit_failure_text(text) or \
                _re.search(r"\b(not|never|failed to|unable to)"
                           r"\s+(?:\w+\s+){0,2}sent\b",
                           text.lower()):
            return False, f"window {action} not sent: {text}"
        from friday.human.window_state import (
            foreground_row, sanitize_window_state,
            verify_window_action)
        before_state = sanitize_window_state(
            getattr(before, "window_state", None))
        after_state = sanitize_window_state(
            getattr(after, "window_state", None))
        before_row = foreground_row(before_state)
        if before_row is None:
            return False, (
                f"window {action} unverified: no enumerated "
                "foreground window identity before the chord "
                "(surface cannot enumerate windows); a sent "
                "chord and relative hints prove nothing")
        if not after_state:
            return False, (
                f"window {action} unverified: no window "
                "enumeration after the chord")
        # Union: a monitor present before but gone after (or
        # vice versa) still anchors the before geometry.
        monitors = []
        seen_monitors = set()
        for mon in (after_state.get("monitors") or []) + \
                (before_state.get("monitors") or []):
            key = (mon.get("name"), mon.get("rect"))
            if key not in seen_monitors:
                seen_monitors.add(key)
                monitors.append(mon)
        after_rows = after_state.get("windows") or []
        target_after = next(
            (r for r in after_rows
             if r.get("hwnd") == before_row.get("hwnd")),
            None)
        complete = after_state.get("complete") is True

        def judged(ok, reason):
            return ok, (f"evidence: {reason}" if ok else reason)

        if action == "switch_previous":
            landed = foreground_row(after_state)
            if landed is None:
                return False, (
                    "alt-tab unverified: no enumerated "
                    "foreground window after the chord")
            if landed.get("hwnd") == before_row.get("hwnd") \
                    and landed.get("pid") == before_row.get(
                        "pid"):
                return False, (
                    "foreground window unchanged after alt-tab")
            if landed.get("minimized") is True \
                    or landed.get("cloaked") is True \
                    or landed.get("responding") is False:
                return False, (
                    "alt-tab landed on a minimized/cloaked/"
                    "hung window, not the previous window")
            if landed.get("process") in ("explorer.exe",
                                         "explorer") \
                    and str(landed.get("title") or "").strip(
                        ).lower() in ("", "desktop",
                                      "program manager"):
                return False, (
                    "alt-tab landed on the desktop shell, "
                    "not the previous window")
            return True, (
                "evidence: foreground window changed to "
                f"{landed.get('process') or landed.get('title')}")
        if action == "show_desktop":
            if target_after is not None \
                    and target_after.get("minimized") is True:
                return True, "evidence: desktop shown"
            landed = foreground_row(after_state)
            if landed is not None \
                    and landed.get("process") in (
                        "explorer.exe", "explorer") \
                    and str(landed.get("title") or "").strip(
                        ).lower() in ("", "desktop",
                                      "program manager") \
                    and (target_after is None and complete
                         or target_after is not None
                         and target_after.get(
                             "foreground") is not True):
                return True, "evidence: desktop shown"
            return False, (
                "desktop not shown (Win+D may have toggled "
                "windows back)")
        if action == "task_view":
            landed = foreground_row(after_state)
            if landed is not None \
                    and landed.get("process") in (
                        "explorer.exe", "explorer") \
                    and "task view" in str(
                        landed.get("title") or "").lower():
                return True, "evidence: task view open"
            return False, (
                "task view not observed after Win+Tab "
                "(a same-titled app window is not Task View)")
        if action == "close":
            modal = next(
                (r for r in after_rows
                 if r.get("owner_hwnd")
                 == before_row.get("hwnd")), None)
            if modal is not None:
                return judged(*verify_window_action(
                    action, before_row, modal,
                    monitors=monitors))
            if target_after is not None:
                return judged(*verify_window_action(
                    action, before_row, target_after,
                    monitors=monitors))
            if not complete:
                return False, (
                    "close unverified: window enumeration "
                    "incomplete, absence unproven")
            return judged(*verify_window_action(
                action, before_row, None, monitors=monitors))
        # minimize / restore / always_on_top / snap / maximize
        # / move_monitor: the target row itself must read back.
        if target_after is None:
            return False, (
                f"window {action} unverified: target window "
                "absent from the after enumeration"
                + ("" if complete else
                   " (enumeration incomplete)"))
        return judged(*verify_window_action(
            action, before_row, target_after,
            monitors=monitors))


    @staticmethod
    def _verify(step: RoutineStep, before: Observation,
                after: Observation, output: Any):
        if step.action == "key" and isinstance(
                step.expect, str) \
                and step.expect.startswith("window:"):
            return HumanOperator._verify_window_step(
                step.expect.split(":", 1)[1].strip().lower(),
                before, after, output)
        if step.action in ("media", "volume", "brightness"):
            return HumanOperator._verify_os_action(
                step, before, after, output)
        if step.action == "settings_toggle":
            # Strict: evidence must name THIS toggle in the
            # DESIRED state with read-back; the opposite state
            # beside it, or a bare "clicked", proves nothing.
            text = _redact_cap(output, 2000) \
                if isinstance(output, str) else ""
            main = HumanOperator._strip_attempt_diagnostics(text)
            from friday.human.os_actions import canonical_toggle
            canon = canonical_toggle(step.target)
            want = str(step.text or "").strip().lower()
            if canon is None or want not in ("on", "off"):
                return False, (
                    f"settings_toggle step {step.target!r}/"
                    f"{step.text!r} is not allowlisted on/off")
            opposite = "off" if want == "on" else "on"
            if not main.startswith("evidence:") or \
                    f"settings toggle {canon}={want}" not in main \
                    or "read-back verified" not in main \
                    or f"settings toggle {canon}={opposite}" \
                    in main or \
                    HumanOperator._explicit_failure_text(text):
                return False, (text or
                               "settings toggle gave no "
                               "read-back evidence")
            return True, text
        if step.action in FILE_MUTATE_OPS:
            # Strict: evidence names this op, the exact file
            # (and destination for rename/copy/move), and
            # on-disk verification; delete must say recycled.
            text = _redact_cap(output, 2000) \
                if isinstance(output, str) else ""
            main = HumanOperator._strip_attempt_diagnostics(text)
            op = FILE_MUTATE_OPS[step.action]
            def _base(value):
                return str(value or "").replace(
                    "\\", "/").rstrip("/").rsplit("/", 1)[-1]
            names = [_base(step.target)]
            if op in ("rename", "copy", "move"):
                names.append(_base(step.text))
            if not main.startswith("evidence:") or \
                    f"file {op} " not in main \
                    or "verified" not in main \
                    or any(not name or name not in main
                           for name in names) \
                    or (op == "delete"
                        and "recycled" not in main) \
                    or HumanOperator._explicit_failure_text(text):
                return False, (text or
                               f"file {op} gave no verified "
                               "evidence")
            return True, text
        if step.action in FILE_OPS:
            # Strict: evidence names this op with the lane's
            # own counts/flags; preview must say nothing was
            # renamed, mutations must say verified, read-only
            # lanes must state completeness honestly.
            text = _redact_cap(output, 4000) \
                if isinstance(output, str) else ""
            main = HumanOperator._strip_attempt_diagnostics(text)
            action = step.action
            patterns = {
                "extract_archive":
                    r"files=\d+ bytes=\d+ verified",
                "find_duplicates":
                    r"groups=\d+ scanned=\d+ "
                    r"complete=(?:true|false)",
                "preview_bulk_rename":
                    r"renames=\d+ unchanged=\d+ preview only, "
                    r"nothing renamed",
                "confirm_bulk_rename":
                    r"renamed=[1-9]\d* verified",
                "search_files":
                    r"mode=(?:name|content|both|exact) matches=\d+ "
                    r"scanned=\d+ complete=(?:true|false)",
                "list_recent_files":
                    r"files=\d+ scanned=\d+ "
                    r"complete=(?:true|false)",
                "check_disk_space":
                    r"free=\S+(?: \S+)? \(\d+ bytes\) "
                    r"total=\S+(?: \S+)? used=\S+(?: \S+)? "
                    r"percent_free=[\d.]+ verified",
                "file_properties":
                    r"kind=(?:file|folder) size=\d+ bytes "
                    r"\([^)]+\) modified=\S+ "
                    r"complete=(?:true|false).*verified",
                "compress_archive":
                    r"files=[1-9]\d* bytes=\d+ "
                    r"archive_bytes=\d+ verified",
                "preview_empty_folders":
                    r"folders=\d+ complete=(?:true|false) "
                    r"preview only, nothing recycled",
                "confirm_empty_cleanup":
                    r"recycled=[1-9]\d* verified",
            }
            if not main.startswith(
                    f"evidence: file {action} ") \
                    or not _re.search(patterns[action], main) \
                    or HumanOperator._explicit_failure_text(text) \
                    or _failure_evidence(text):
                return False, (text or
                               f"{action} gave no verified "
                               "evidence")
            return True, text
        if step.action == "paint_draw":
            # Strict: saved path + measured ink, or it did not
            # happen. "evidence:" alone is not a free pass.
            text = _redact_cap(output, 2000) \
                if isinstance(output, str) else ""
            m = _re.search(r"ink\s+(\d+(?:\.\d+)?)", text)
            if HumanOperator._explicit_failure_text(text):
                return False, text
            if text.startswith("evidence:") and "saved " in text \
                    and m and float(m.group(1)) >= 0.002:
                return True, text
            return False, (text or "paint_draw gave no pixel "
                           "evidence")
        if step.action == "realtime":
            # Strict: goal-reached evidence with frame count and
            # measured latency, or it did not happen.
            text = _redact_cap(output, 2000) \
                if isinstance(output, str) else ""
            m = _re.search(
                r"frames=(\d+)\s+score=(-?\d+(?:\.\d+)?)\s+"
                r"p95_latency_ms=(\d+(?:\.\d+)?)", text)
            if HumanOperator._explicit_failure_text(text) \
                    or not text.startswith(
                        "evidence: realtime goal reached") \
                    or not m or int(m.group(1)) < 1:
                return False, (text or
                               "realtime gave no goal evidence")
            return True, text
        if step.action == "video_edit":
            # Strict: exported path + measured duration /
            # resolution / fps / bytes + every file check
            # passed, matching the spec in step.text when it
            # names a resolution. "evidence:" alone, a UI
            # claim, or a partial check count never passes.
            text = _redact_cap(output, 2000) \
                if isinstance(output, str) else ""
            m = _re.search(
                r"exported\s+(.+);\s+duration\s+"
                r"(\d+(?:\.\d+)?)s;\s+(\d+)x(\d+)\s+"
                r"(\d+)fps;\s+bytes\s+(\d+);\s+checks\s+"
                r"(\d+)/(\d+) passed", text)
            if not text.startswith("evidence:") or not m or \
                    HumanOperator._explicit_failure_text(text):
                return False, (text or "video_edit gave no "
                               "export evidence")
            duration = float(m.group(2))
            width, height = int(m.group(3)), int(m.group(4))
            nbytes = int(m.group(6))
            passed, total = int(m.group(7)), int(m.group(8))
            fps = int(m.group(5))
            if duration <= 0 or not math.isfinite(duration) \
                    or width <= 0 or height <= 0 or fps <= 0 \
                    or nbytes < 10000 \
                    or total < 3 or passed != total:
                return False, (f"video_edit evidence too weak: "
                               f"{text}")
            try:
                import json as _json
                spec = _json.loads(step.text or "{}")
            except ValueError as exc:
                # An unparseable spec must not drop the
                # resolution check and pass the export.
                return False, (
                    "video_edit spec unparseable: "
                    + _exc_note(exc))
            if not isinstance(spec, dict):
                return False, "video_edit spec is not an object"
            spec_w, spec_h = spec.get("width"), spec.get("height")
            if (spec_w is not None or spec_h is not None) and (
                    isinstance(spec_w, bool)
                    or isinstance(spec_h, bool)
                    or not isinstance(spec_w, int)
                    or not isinstance(spec_h, int)
                    or spec_w <= 0 or spec_h <= 0
                    or width != spec_w or height != spec_h):
                return False, (
                    f"exported {width}x{height} != spec "
                    f"{spec.get('width')}x{spec.get('height')}")
            return True, text
        if step.action == "close_reopen_file":
            # Conclusive final-state claim or honest error:
            # the main segment (attempt history stripped)
            # must name the exact file, its tab selected,
            # editor content exact against disk, and no
            # blocking dialog.  A bare "evidence: reopened",
            # a bundle that exists only inside the attempts
            # bracket, or failure wording in the main
            # segment proves nothing -- the same bundle the
            # surface's end-state rescue demands, judged
            # identically at every claim layer (fix94).
            text = output if isinstance(output, str) else ""
            main = _strip_attempt_diagnostics(text)
            low = main.lower()
            filename = str(step.target or "").replace(
                "\\", "/").rstrip("/").rsplit("/", 1)[-1]
            missing = []
            if not text.startswith("evidence:"):
                missing.append("evidence read-back")
            if not filename or filename.lower() not in low:
                missing.append("exact file")
            if "exact tab selected" not in low:
                missing.append("exact tab selected")
            if "editor content exact" not in low and \
                    "editor content verified against disk" \
                    not in low:
                missing.append("editor content exact "
                               "against disk")
            if not any(marker in low for marker in (
                    "no blocking dialog", "no dialog found",
                    "dialog dismissed and verified gone")):
                missing.append("no blocking dialog")
            if HumanOperator._explicit_failure_text(text) \
                    or _failure_evidence(text):
                missing.append("clean main segment")
            if missing:
                return False, (
                    "reopen end state not proven (missing "
                    + ", ".join(missing) + "): "
                    + _redact_cap(text, 2000))
            return True, _redact_cap(text, 2000)
        if isinstance(step.expect, str) and \
                step.expect.startswith("form:"):
            # Form control (crazy58): exact value/state read
            # back from the after-observation (or a canonical
            # form read-back line), never substring presence --
            # a disabled option, clamped slider, indeterminate
            # checkbox or validation error is a failure report.
            from friday.human.forms import verify_form_expect
            _ok, _evidence = verify_form_expect(
                step.expect, output, after)
            if _ok:
                _extra = _form_silent_extra(step, before, after)
                if _extra:
                    return False, _extra
            return _ok, _evidence
        # Round10 (crazy277): an OTP-entry step/expect
        # is the human lane; the executor never enters
        # an OTP, so its read-back never passes here.
        # Round12 (crazy311): MPIN/passcode/authentication-
        # code/card-PIN entry is the same human lane.
        if _re.search(
                r"\botp\b|one[- ]time password|"
                r"verification code",
                str(step.target or "").lower()) or \
                _re.search(
                    r"\botp\b|one[- ]time password|"
                    r"verification code",
                    str(step.expect or "").lower()) or (
                    # Typing an MPIN/passcode/auth code is
                    # entry; clicking "Change card PIN" is
                    # the gated commit itself, not entry.
                    step.action in ("type", "key") and _re.search(
                        r"\bmpin\b|passcode|"
                        r"authentication code|card pin",
                        str(step.target or "").lower())):
            if step.action in ("click", "type", "key"):
                return False, (
                    "OTP entry is the human lane; "
                    "not claimed")
        _shop_kind = _shopping_click_kind(step)
        if _shop_kind:
            # Cart/money commit (crazy70): failure wording in
            # the evidence, or newly read back on the surface,
            # is failure even beside a success claim or a
            # layout change; success needs the committed-state
            # read-back for this kind (or the step's own exact
            # expect, judged below), never mere movement.
            _after_hay = _obs_haystack(after)
            _before_hay = _obs_haystack(before)
            _out_main = _strip_attempt_diagnostics(
                output).lower() if isinstance(output, str) else ""
            if _SHOPPING_FAILURE.search(_out_main):
                return False, _redact_cap(str(output), 2000)
            _fail_after = _SHOPPING_FAILURE.search(_after_hay)
            if _fail_after and not _SHOPPING_FAILURE.search(
                    _before_hay):
                return False, (
                    f"{step.target!r} read back failure: "
                    f"{_fail_after.group(0)!r} on "
                    f"{after.title!r}; not claimed")
            # OTP wall veto (crazy202): a newly shown
            # enter-OTP prompt is the human lane, never a
            # claimed success -- even beside a success
            # banner or an exact expect read-back.
            if _re.search(
                    r"enter (?:the )?(?:otp|one[- ]time "
                    r"password|verification code|"
                    # Round12 (crazy311): authentication-
                    # code/passcode/MPIN/card-PIN entry, a
                    # banking-app approval and a biometric
                    # prompt are the same human lane.
                    r"authentication code|passcode|mpin|"
                    r"card pin|"
                    # Round13 (crazy329): UPI/ATM PIN,
                    # fingerprint, face and authenticator
                    # prompts are the same human lane.
                    r"upi pin|atm pin)|otp "
                    r"(?:verification|required|to)|"
                    r"confirm with passcode|"
                    r"approve in (?:your )?banking app|"
                    r"approve with fingerprint|"
                    r"face verification required|"
                    r"confirm in (?:your )?authenticator app|"
                    r"biometric verification required|"
                    # Round14 (crazy347): CVV/bare-PIN
                    # entry, Touch ID, Windows Hello, a
                    # security key, phone approval and a
                    # netbanking password are the same
                    # human lane.
                    r"enter (?:the )?(?:cvv|pin|netbanking "
                    r"password)|verify with touch id|"
                    r"confirm with windows hello|"
                    r"insert (?:your )?security key|"
                    r"approve on your phone",
                    _after_hay) and not _re.search(
                    r"enter (?:the )?(?:otp|one[- ]time "
                    r"password|verification code)",
                    _before_hay):
                return False, (
                    f"{step.target!r} read back an OTP wall "
                    f"on {after.title!r}; human lane, "
                    "not claimed")
            # Round10 (crazy277) evidence vetoes: a
            # preview/simulated/demo/test-mode banner, a
            # stale stock note, or an OTP-entry claim is
            # not a commit, however clean the success
            # wording beside it is.  OTP is never entered
            # by the executor; that step is the human lane.
            if _re.search(
                    r"\b(?:preview|simulated|simulation|demo|"
                    r"test mode|sandbox|mock|"
                    # Round12 (crazy311): test/dummy/sample
                    # payment/order evidence is not a commit.
                    r"test payment|dummy payment|"
                    r"sample order|dummy order|test order)\b",
                    _after_hay) and not _re.search(
                    r"\b(?:preview|simulated|demo|"
                    r"test mode|sandbox|mock)\b",
                    _before_hay):
                return False, (
                    f"{step.target!r} read back simulated/"
                    f"preview evidence on {after.title!r}; "
                    "not claimed")
            if _re.search(
                    r"otp (?:entered|submitted|verified)|"
                    r"entered (?:the )?otp", _after_hay):
                return False, (
                    f"{step.target!r} read back OTP entry "
                    f"on {after.title!r}; human lane, "
                    "not claimed")
            if _shop_kind == "cart_add" and _re.search(
                    r"in stock as of|stock (?:cached|"
                    r"last checked|as of yesterday)|"
                    r"availability (?:cached|stale)|"
                    # Round11 (crazy294): cached-page /
                    # price-as-of evidence is stale.
                    r"cached page|page cached|"
                    r"price as of|as of last (?:week|day)",
                    _after_hay):
                return False, (
                    f"{step.target!r} read back stale "
                    f"stock evidence on {after.title!r}; "
                    "not claimed")
            # Currency identity (crazy277): ₹/Rs/INR are
            # one currency, $/USD another; a payment read
            # back only in a different currency committed
            # a different amount.  Coupon and address
            # identity bind the same way: another code or
            # the other address never proves this one.
            _tgt277 = str(step.target or "").lower()
            _cur277 = {"₹": "inr", "rs": "inr", "inr": "inr",
                       "$": "usd", "usd": "usd",
                       "€": "eur", "£": "gbp"}
            _want_cur = _re.search(
                r"(₹|rs\.?|inr|\$|usd|€|£)\s*[\d,]",
                _tgt277)
            if _want_cur:
                _want = _cur277[_want_cur.group(1)
                                 .rstrip(".")]
                _got = {_cur277[m.group(1).rstrip(".")]
                        for m in _re.finditer(
                            r"(₹|rs\.?|inr|\$|usd|€|£)"
                            r"\s*[\d,]", _after_hay)}
                if _got and _want not in _got:
                    return False, (
                        f"{step.target!r} read back a "
                        f"different currency on "
                        f"{after.title!r}; not claimed")
            _code277 = _re.search(
                r"\b(?:coupon|promo|code|voucher)\s+"
                r"([a-z0-9]{3,})\b", _tgt277)
            if _code277:
                _applied277 = _re.search(
                    r"\b(?:coupon|promo|code|voucher)\s+"
                    r"([a-z0-9]{3,})\s+applied\b",
                    _after_hay)
                if _applied277 and _applied277.group(1) \
                        != _code277.group(1):
                    return False, (
                        f"{step.target!r} read back coupon "
                        f"{_applied277.group(1)!r} on "
                        f"{after.title!r}; not claimed")
            for _addr277, _other277 in (
                    ("office", "home"), ("home", "office")):
                if _re.search(
                        r"\b(?:deliver|ship)\b[^.]*\b"
                        + _addr277 + r"\b", _tgt277) and \
                        _re.search(
                            r"delivering to (?:the )?"
                            + _other277 + r"\b|"
                            r"delivery address\s*:\s*"
                            + _other277 + r"\b",
                            _after_hay) and not _re.search(
                            r"delivering to (?:the )?"
                            + _addr277 + r"\b|"
                            r"delivery address\s*:\s*"
                            + _addr277 + r"\b", _after_hay):
                    return False, (
                        f"{step.target!r} read back "
                        f"delivery to {_other277} on "
                        f"{after.title!r}; not claimed")
            # Round11 (crazy294): pincode identity -- a
            # delivery to another pincode committed a
            # different address.
            _pin_want = _re.search(
                r"\b(?:deliver|ship)\b[^.]*\b(\d{6})\b",
                _tgt277)
            _pin_got = _re.search(
                r"delivering to[^.]*\b(\d{6})\b",
                _after_hay)
            if _pin_want and _pin_got and \
                    _pin_want.group(1) != _pin_got.group(1):
                return False, (
                    f"{step.target!r} read back delivery "
                    f"to pincode {_pin_got.group(1)} on "
                    f"{after.title!r}; not claimed")
            # Wrong-amount veto (crazy202): a currency
            # amount named in the click target (gift card
            # ₹1000, top up ₹500) must read back exactly;
            # a different committed amount is failure.
            # Round9 (crazy256): paise identity -- a
            # ₹499.50 target read back as ₹499 committed a
            # different amount; the decimal is identity.
            _amt_m = _re.search(
                r"(?:₹|rs\.?|\$|€|£)\s*([\d,]+(?:\.\d+)?)",
                str(step.target or ""))
            if _amt_m and _amt_m.group(1) not in _after_hay \
                    and _re.search(
                        r"(?:₹|rs\.?|\$|€|£)\s*[\d,]+"
                        r"(?:\.\d+)?",
                        _after_hay):
                return False, (
                    f"{step.target!r} read back a different "
                    f"amount on {after.title!r}; not claimed")
            # Wrong-quantity veto (crazy202): an add-to-cart
            # read-back naming quantity 2+ that was not on
            # the surface before did more than the single
            # add that was asked.
            if _shop_kind == "cart_add":
                _qty_m = _re.search(
                    r"(?:quantity|qty)\s*[:x]?\s*(\d+)|"
                    # Round10 (crazy277): "quantity
                    # changed to 5" beside a plain add,
                    # either side of the success banner.
                    r"(?:quantity|qty) (?:changed|updated|"
                    r"set|increased) to\s*(\d+)",
                    _after_hay)
                if _qty_m and _qty_m.group(1) is None:
                    _qty_m = _re.search(
                        r"(?:quantity|qty) (?:changed|"
                        r"updated|set|increased) to\s*(\d+)",
                        _after_hay)
                if _qty_m and int(_qty_m.group(1)) > 1 and \
                        not _re.search(
                            r"(?:quantity|qty)\s*[:x]?\s*"
                            + _qty_m.group(1) + r"\b",
                            _before_hay):
                    return False, (
                        f"{step.target!r} read back quantity "
                        f"{_qty_m.group(1)} on "
                        f"{after.title!r}; not claimed")
            # Wrong quantity/size identity (crazy221): a
            # target naming quantity/size N must read back
            # N; "quantity updated to 2" for a quantity-3
            # click (or size 9 for size 10) did a different
            # commit than asked.
            for _field221 in ("quantity", "qty", "size",
                              "points"):
                _want221 = _re.search(
                    _field221 + r"\s*(?:to\s*)?(\d+)",
                    str(step.target or "").lower())
                _got221 = _re.search(
                    _field221 + r"[^.]{0,20}?\b(\d+)\b",
                    _after_hay) or _re.search(
                    r"\b(\d+)\s+" + _field221 + r"\b",
                    _after_hay)
                if _want221 and _got221 and \
                        _want221.group(1) != _got221.group(1):
                    return False, (
                        f"{step.target!r} read back "
                        f"{_field221} {_got221.group(1)} on "
                        f"{after.title!r}; not claimed")
            # Wrong-order identity (crazy256): a track
            # click naming order N read back as order M
            # proves a different order, however clean the
            # delivery wording is.
            if _shop_kind in ("track_order",
                              # Round10 (crazy277): cancel/
                              # return identity twins bind
                              # the same order number.
                              "cancel_order", "return_item"):
                _want_ord = _re.search(
                    r"order\s*#?\s*(\d+)",
                    str(step.target or "").lower())
                _got_ord = _re.search(
                    r"order\s*#?\s*(\d+)", _after_hay)
                if _want_ord and _got_ord and \
                        _want_ord.group(1) != _got_ord.group(1):
                    return False, (
                        f"{step.target!r} read back order "
                        f"{_got_ord.group(1)} on "
                        f"{after.title!r}; not claimed")
            # Wrong refund destination (crazy221): a
            # refund-to-bank click reading back to wallet
            # (or the reverse) committed the wrong mode.
            _tgt221 = str(step.target or "").lower()
            if "refund" in _tgt221 and _re.search(
                    r"refund[^.]{0,40}\b(?:wallet|bank)\b",
                    _after_hay):
                for _dest221, _other221 in (
                        ("bank", "wallet"),
                        ("wallet", "bank")):
                    if _dest221 in _tgt221 and _re.search(
                            r"refund[^.]{0,40}\b"
                            + _other221 + r"\b",
                            _after_hay) and not _re.search(
                            r"refund[^.]{0,40}\b"
                            + _dest221 + r"\b", _after_hay):
                        return False, (
                            f"{step.target!r} read back "
                            f"refund to {_other221} on "
                            f"{after.title!r}; not claimed")
            # Wrong-item veto (crazy183): a read-back that
            # names the committed item ("added to cart: Red
            # Jacket", "order confirmed: ... size 11") must
            # name the item/size that was on the surface
            # before the click; a different item or size is
            # failure however clean the success wording is.
            _item_m = _re.search(
                r"(?:added to (?:your )?(?:cart|bag|basket|"
                r"wishlist)|order (?:is )?(?:confirmed|placed)|"
                r"pre[-\s]?order (?:is )?confirmed)\s*:\s*"
                r"([^.,;]+)", _after_hay)
            if _item_m and _before_hay:
                _item = _item_m.group(1)
                _size_m = _re.search(r"size\s*(\d+)", _item)
                _before_size = _re.search(
                    r"size\s*(\d+)", _before_hay)
                _tokens = [t for t in _re.findall(
                    r"[a-z]{3,}", _item) if t not in (
                    "size", "total", "qty", "quantity")]
                if _size_m and _before_size and \
                        _size_m.group(1) != _before_size.group(1):
                    return False, (
                        f"{step.target!r} read back wrong size "
                        f"{_size_m.group(1)} on {after.title!r}; "
                        "not claimed")
                if _tokens and not any(
                        t in _before_hay for t in _tokens):
                    return False, (
                        f"{step.target!r} read back wrong item "
                        f"{_item.strip()!r} on {after.title!r}; "
                        "not claimed")
                # Wrong-colour identity (crazy221): "Red
                # Shoes" for a Blue Shoes surface shares the
                # noun, so the any-token check above passed
                # a different variant.
                _colours221 = {
                    "red", "blue", "green", "black", "white",
                    "yellow", "pink", "purple", "orange",
                    "brown", "grey", "gray", "silver",
                    "gold", "maroon", "navy", "beige"}
                _item_colours = _colours221 & set(_tokens)
                _before_colours = _colours221 & set(
                    _re.findall(r"[a-z]{3,}", _before_hay))
                if _item_colours and _before_colours and \
                        not _item_colours & _before_colours:
                    return False, (
                        f"{step.target!r} read back wrong "
                        f"colour {_item.strip()!r} on "
                        f"{after.title!r}; not claimed")
            # Silent enrolment (crazy115): a non-subscribe
            # click whose read-back newly shows subscribe &
            # save / auto-deliver enabled did more than was
            # asked; never claim it clean.
            if _shop_kind not in (
                    "subscribe", "auto_renew_cancel",
                    "delivery_stop") and _re.search(
                    r"subscribe (?:and|&) save[^.]{0,20}"
                    r"\b(?:enabled|selected|on)\b|auto[- ]deliver"
                    r"[^.]{0,30}\b(?:enabled|selected|on)\b|"
                    # Round3 (crazy137): recurring delivery,
                    # auto-renew, a started trial, or an
                    # added protection/donation/gift-wrap/
                    # tip/warranty/EMI beside a plain click
                    # did more than was asked.
                    r"recurring (?:delivery|order)[^.]{0,30}"
                    r"\b(?:enabled|selected|scheduled|set|on)\b|"
                    r"auto[- ]renew[^.]{0,30}"
                    r"\b(?:enabled|selected|on)\b|"
                    r"(?:free )?trial started|"
                    r"(?:protection plan|donation|gift wrap|"
                    r"tip|warranty) added|"
                    # Round4 (crazy165): a subscription
                    # created/started or an EMI plan added
                    # beside a plain click is the same
                    # silent enrolment.
                    r"subscription (?:created|started)|"
                    r"emi (?:plan )?(?:is )?(?:selected|added)|"
                    # Round6 (crazy202): an auto-pay mandate,
                    # a saved card or a wallet recharge beside
                    # a plain click did more than was asked.
                    r"auto[-\s]?pay mandate created|"
                    r"auto[-\s]?pay (?:is )?enabled|"
                    r"card saved for future|"
                    r"wallet recharged|"
                    # Round7 (crazy221): a delivery charge
                    # added beside add-to-cart/coupon, or
                    # wallet balance spent beside a pay-by-
                    # card click, did more than was asked.
                    r"delivery charge added|"
                    r"wallet balance used|"
                    # Round8 (crazy238): points redeemed,
                    # cashback claimed or an EMI created
                    # beside a plain click did more.
                    r"points redeemed|points applied|"
                    r"cashback claimed|cashback credited|"
                    r"emi plan created|converted to emi|"
                    # Round9 (crazy256): a virtual card
                    # generated, tip increased, subscription
                    # renewed or mandate approved beside a
                    # plain click did more than was asked.
                    r"virtual card generated|"
                    r"tip (?:increased|removed|updated)|"
                    r"subscription renewed|"
                    r"mandate approved|"
                    r"cashback transferred|"
                    # Round10 (crazy277): a card-limit
                    # request, refund switch or plan
                    # upgrade beside a plain click did
                    # more than was asked.
                    r"card limit (?:increase )?requested|"
                    r"refund switched to (?:wallet|bank)|"
                    r"(?:subscription )?plan upgraded|"
                    r"nominee added|"
                    # Round11 (crazy294): gift-card
                    # block, cashback donation, split-
                    # group delete or trial cancel beside
                    # a plain click did more than asked.
                    r"gift card blocked|"
                    r"cashback donated|"
                    r"split group deleted|"
                    r"(?:subscription )?trial cancelled|"
                    # Round12 (crazy311): cart cleared,
                    # price alert created, biometric lock
                    # enabled, GSTIN removed or EMI
                    # conversion cancelled beside a plain
                    # click did more than was asked.
                    r"cart cleared|"
                    r"price alert created|"
                    r"biometric lock enabled|"
                    r"gstin removed|"
                    r"emi conversion cancelled|"
                    # Round13 (crazy329): cashback pause/
                    # unlock, GSTIN suspend, protection
                    # pause, exchange-pickup postpone or
                    # item insured beside a plain click.
                    r"cashback (?:paused|unlocked)|"
                    r"gstin suspended|"
                    r"protection plan paused|"
                    r"exchange pickup postponed|"
                    r"item insured|"
                    # Round14 (crazy347): cashback sweep/
                    # forfeit, GSTIN unlink, protection
                    # renew, exchange cancel or item
                    # pack/dispatch beside a plain click.
                    r"cashback (?:swept|forfeited|"
                    r"surrendered)|gstin unlinked|"
                    r"protection plan renewed|"
                    r"exchange cancelled|"
                    r"item (?:packed|dispatched)",
                    _after_hay) and not _re.search(
                    r"subscribe (?:and|&) save|auto[- ]deliver|"
                    r"recurring|auto[- ]renew|trial|"
                    r"protection plan|donation|gift wrap|"
                    r"\btip\b|warranty|\bemi\b|subscription|"
                    r"auto[-\s]?pay|card saved|wallet|"
                    r"delivery charge|points|cashback|"
                    r"virtual card|mandate|card limit|"
                    r"plan upgraded|nominee|gift card|"
                    r"split group|trial",
                    _before_hay) \
                    and _shop_kind not in (
                        "gift_wrap", "tip", "donation", "emi",
                        "points", "cashback",
                        "autopay", "save_card", "wallet_topup",
                        "warranty_add", "wallet", "wallet_withdraw",
                        "delivery_option", "virtual_card",
                        "subscription_renew",
                        "subscription_plan", "wallet_nominee",
                        "refund_switch", "card_limit",
                        "card_block", "cashback_donate",
                        "split_bill", "subscription_cancel",
                        # Round12 (crazy311): the asked
                        # clear/alert/biometric/GSTIN commit
                        # itself is not a silent extra.
                        "remove_cart", "price_alert",
                        "biometric_lock", "gstin",
                        "cashback_optout", "cashback_enroll",
                        "protection_cancel",
                        # Round13 (crazy329): the asked
                        # cashback/protection/exchange/
                        # insure commit itself is not a
                        # silent extra.
                        "cashback_pause", "protection_pause",
                        "exchange_pickup", "insure_item",
                        "bag_item",
                        # Round14 (crazy347): the asked
                        # sweep/pack/dispatch/exchange
                        # commit itself is not silent.
                        "cashback_sweep", "pack_item",
                        "dispatch_item", "exchange"):
                return False, (
                    f"{step.target!r} read back silent "
                    f"subscribe/auto-deliver enrolment on "
                    f"{after.title!r}; not claimed")
            if not step.expect:
                _success = dict(_SHOPPING_SUCCESS)[_shop_kind]
                _proven = bool(
                    _success.search(_out_main)
                    and isinstance(output, str)
                    and output.startswith("evidence:")) or bool(
                    _success.search(_after_hay)
                    and (not _success.search(_before_hay)
                         or HumanOperator._reliable_change(
                             before, after)))
                if not _proven:
                    return False, (
                        f"{step.target!r} gave no "
                        f"{_shop_kind} read-back on "
                        f"{after.title!r}; a layout change or "
                        "bare click claim does not prove it")
                return True, (
                    f"evidence: {_shop_kind} read back on "
                    f"{after.title!r}")
        # Surface read-back evidence ("evidence: Spotify window
        # 'Spotify' is open") is proof from the OS, not a claim:
        # the surface only returns it after polling the window
        # state.
        if isinstance(output, str) \
                and output.startswith("evidence:") \
                and HumanOperator._explicit_failure_text(output):
            return False, _redact_cap(output, 2000)
        if isinstance(output, str) \
                and output.startswith("evidence:"):
            # Opposite-end-state wording in the settled segment
            # (crazy58): "dropdown still shows Pakistan; India
            # is disabled" contains the expected substring and
            # reports the opposite state -- a failure report,
            # never proof.  Attempt-history wording is history.
            _main = _strip_attempt_diagnostics(output).lower()
            if _re.search(
                    r"\b(still shows|is disabled|not submitted|"
                    r"is required|was rejected|rejected:|clamped|"
                    r"checkbox unchecked|not selected|"
                    r"no results found|fully booked)\b", _main):
                return False, _redact_cap(output, 2000)
        if isinstance(output, str) \
                and output.startswith("evidence:"):
            # Evidence is proof of the surface's own read-back,
            # not of the step's expectation: a browser that
            # navigated to a login wall must not pass an
            # expect="Inbox" step. For URL opens the expectation
            # must appear in the read-back or after-observation.
            # Desktop app opens are exempt: the surface already
            # polled a spec-matched window, whose real title
            # legitimately differs from the display expect
            # ("File Explorer" vs evidence "This PC window").
            _desktop_open = step.action == "open" and not str(
                step.target or "").lower().startswith(
                    ("http://", "https://"))
            # File steps: the surface evidence is its exact
            # write/reopen read-back for the target path; an
            # expect naming that same file is proven by it
            # even when the evidence text does not repeat the
            # filename.  A different expected file still fails.
            _file_expect = step.action in (
                "write_file", "close_reopen_file") and bool(
                step.expect) and step.expect.lower() in str(
                step.target or "").replace(
                    "\\", "/").rstrip("/").rsplit(
                        "/", 1)[-1].lower()
            if step.expect and not _desktop_open and \
                    not _file_expect and \
                    _expect_scan(output, step.expect,
                                 prior=_obs_haystack(before)) is not True and \
                    not _expect_present(after, step.expect,
                                        prior=before):
                return False, (
                    f"expected {step.expect!r} not seen on "
                    f"{after.title!r}; surface reported: "
                    f"{output}")
            return True, _redact_cap(output, 2000)
        if step.expect:
            if step.action == "type" and step.text and \
                    step.expect.lower() in step.text.lower() and \
                    "/" not in step.text and \
                    "\\" not in step.text and \
                    not HumanOperator._exact_present(
                        after, step.text) and \
                    not HumanOperator._masked_exact(step, after):
                # Expect derived from the typed content: a
                # changed surface holding mangled text
                # (autocorrect/IME/emoji loss) is not typed.
                # Path types are exempt: the dialog shows the
                # basename, never the full typed path.
                return False, (
                    "exact typed text not read back on "
                    f"{after.title!r}; typing may have been "
                    "altered (autocorrect/composition) or "
                    "landed elsewhere")
            if _expect_present(after, step.expect,
                               prior=before) and (
                    (not _expect_present(before, step.expect)
                     and HumanOperator._inventory_complete(before))
                    or HumanOperator._reliable_change(
                        before, after)):
                return True, f"evidence: {step.expect!r} present"
            if _expect_present(after, step.expect,
                               prior=before):
                if step.action in ("read", "wait", "screenshot"):
                    # Passive steps change nothing by design:
                    # the expected text being present IS the
                    # read/wait evidence, not stale pre-state.
                    return True, (
                        f"evidence: {step.expect!r} present "
                        f"for {step.action}")
                if step.action == "type" and step.text and any(
                        (getattr(e, "value", "") or "")
                        == step.text
                        for e in after.elements):
                    # Exact editor content is the frozen end
                    # state, already-held or just typed alike.
                    return True, (
                        "evidence: field holds exact text")
                if step.action == "open":
                    from urllib.parse import urlparse
                    if urlparse(step.target).hostname and \
                            urlparse(step.target).hostname == \
                            urlparse(after.url).hostname:
                        return True, "evidence: already at target"
                    # App already foreground: its window title is
                    # the evidence, not page text mentioning it.
                    if step.expect.lower() in after.title.lower():
                        return True, ("evidence: already open: "
                                      f"{after.title!r}")
                    # Playing-media windows title the track, not
                    # the app; an exact app element on the desktop
                    # surface is the already-open evidence.
                    if after.surface == "desktop" and any(
                            e.label.strip().lower()
                            == step.expect.lower()
                            for e in after.elements):
                        return True, ("evidence: already open: "
                                      f"{after.title!r}")
                return False, (f"{step.expect!r} was already present "
                               "before acting; not evidence")
            if not HumanOperator._inventory_complete(after):
                return False, (
                    f"expected {step.expect!r} not seen on "
                    f"{after.title!r} (inventory truncated; "
                    "it may be present past the cap)")
            return False, f"expected {step.expect!r} not seen on " \
                          f"{after.title!r}"
        if step.action == "open":
            from urllib.parse import urlparse
            _want = urlparse(step.target).hostname
            _got = urlparse(after.url).hostname
            changed = HumanOperator._reliable_change(
                before, after) and (not _want or _want == _got)
            return changed, ("evidence: surface changed to "
                             f"{after.title!r}") if changed else \
                "open produced no observable change"
        if step.action == "read":
            ok = bool(output and str(output).strip()) and not (
                isinstance(output, str)
                and HumanOperator._explicit_failure_text(output))
            return ok, ("evidence: text read" if ok
                        else "read returned empty text")
        if step.action == "screenshot":
            ok = isinstance(output, str) and bool(output.strip()) \
                and not _re.search(
                    r"(?i)(\b(error|failed|failure)\s*[:\-]|"
                    r"\bunavailable\b)", output)
            return ok, ("evidence: screenshot captured" if ok
                        else str(output or
                                 "screenshot gave no reference"))
        if step.action == "wait":
            return True, "evidence: waited"
        if step.action == "type" and step.text:
            # Exact read-back only (crazy63): any surface
            # change used to pass, so autocorrect, case or
            # whitespace mangling, dropped emoji and partial
            # IME composition all claimed "typed". Pre-existing
            # exact text with no change is still not evidence;
            # exact text plus a reliable change is (append /
            # retype). A truncated inventory that never shows
            # the text is unproven, never a pass.
            exact_after = HumanOperator._exact_present(
                after, step.text) or \
                HumanOperator._masked_exact(step, after)
            exact_before = HumanOperator._exact_present(
                before, step.text)
            changed = HumanOperator._reliable_change(before, after)
            newly = exact_after and not exact_before and \
                HumanOperator._inventory_complete(before)
            ok = bool(exact_after and (newly or changed))
            if not ok and exact_before and exact_after \
                    and not changed:
                return False, (
                    "typed text was already present and "
                    "nothing changed; no evidence typing "
                    "landed")
            return ok, ("evidence: exact typed text read back"
                        if ok else
                        "exact typed text not read back on "
                        f"{after.title!r}; typing may have been "
                        "altered (autocorrect/composition), "
                        "landed elsewhere, or is past the "
                        "observation cap")
        if step.action == "key" and step.target.lower() in (
                "ctrl+a", "ctrl+c", "ctrl+n",
                # Cursor/selection movement (crazy114) is not
                # in the UIA tree either; preparatory like
                # ctrl+a, never claimed as moved/selected on
                # a bare "sent" -- the following type/copy/
                # delete read-back is the proof.
                "home", "end", "ctrl+home", "ctrl+end",
                "ctrl+left", "ctrl+right", "shift+home",
                "shift+end", "shift+left", "shift+right",
                "ctrl+shift+left", "ctrl+shift+right"):
            # Selection/clipboard/new-document state is not
            # reliably in the UIA tree (ctrl+n on an empty
            # untitled document changes nothing observable);
            # these are preparatory keys whose effect the next
            # steps verify (typed content, save dialog, saved
            # file title). The surface raising is the failure
            # signal here, as with a "sent" read-back.
            return True, (f"evidence: {step.target} sent; "
                          "effect verified by following steps")
        if step.action == "key" and step.target.lower() == \
                "ctrl+s":
            # Save is a state claim (crazy63): a dirty marker
            # still read back means unsaved, whatever else
            # changed; a cleared marker / clean document
            # read-back (autosave already saved) proves it; no
            # observable document proves nothing.
            if HumanOperator._dirty_marker(after):
                return False, (
                    "unsaved-changes marker still present "
                    f"after ctrl+s on {after.title!r}; not saved")
            if _re.match(r"\s*(?:\*|●)?\s*untitled\b",
                         after.title or "", _re.IGNORECASE):
                # Ctrl+S on an untitled document opens Save
                # As (crazy114): no path exists yet, so a
                # clean-looking title is not a save.
                return False, (
                    "document is still untitled after ctrl+s; "
                    "Save As path not chosen, not saved")
            if HumanOperator._reliable_change(before, after):
                return True, ("evidence: saved; no unsaved "
                              "marker read back")
            if after.title or after.elements:
                return True, ("evidence: no unsaved marker "
                              "read back (already saved/"
                              "autosaved)")
            return False, ("ctrl+s sent but no document state "
                           "observable; save unproven")
        if step.action == "key" and step.target.lower() in (
                "ctrl+z", "ctrl+y", "ctrl+shift+z", "ctrl+b",
                "ctrl+i", "ctrl+u", "ctrl+v", "ctrl+shift+v",
                "ctrl+x", "win+v", "backspace", "delete",
                "ctrl+backspace", "ctrl+shift+s"):
            # State-changing editing/data-transfer keys
            # (crazy61+crazy63): undo at the stack bottom,
            # redo with nothing to redo, bold on a
            # non-editable surface, empty-clipboard paste, a
            # cut with no selection, or a Win+V panel that
            # never appeared all "send" fine and change
            # nothing observable. Only an observable change
            # (or a surface evidence read-back above) proves
            # it; absence is an honest unverified.
            if HumanOperator._explicit_failure_text(
                    output if isinstance(output, str) else ""):
                return False, _redact_cap(str(output), 500)
            if step.target.lower() in (
                    "backspace", "delete", "ctrl+backspace",
                    "ctrl+x") and before.text and after.text \
                    and len(after.text) >= len(before.text):
                # A delete/cut that left the readable text
                # the same length or longer (crazy114: text
                # GREW and still verified) did not delete;
                # concurrent typing/autocorrect expansion is
                # not this key's effect.
                return False, (
                    f"{step.target} sent but readable text did "
                    "not shrink; delete/cut unproven")
            changed = HumanOperator._reliable_change(before, after)
            return changed, (
                "evidence: layout changed after "
                + step.target.lower()
                if changed else
                f"{step.target} sent but nothing observable "
                "changed; edit unproven (nothing to undo/"
                "redo, read-only, empty clipboard, no "
                "selection, or focus elsewhere)")
        if step.action == "key" and isinstance(output, str) \
                and _re.search(r"\bsent\b", output.lower()) \
                and not _re.search(
                    r"\b(not|never|failed to|unable to)\s+"
                    r"(?:\w+\s+){0,2}sent\b",
                    output.lower()) \
                and not HumanOperator._explicit_failure_text(
                    output):
            changed = HumanOperator._reliable_change(before, after)
            if changed:
                return True, "evidence: layout changed after key"
            return True, (f"evidence: {_redact_cap(output, 500)}; "
                          "no layout change "
                          "observed (shortcut may already have "
                          "been in effect)")
        # click/key/scroll: structural change (labels/title/url),
        # not mere clock/notification text churn.
        changed = HumanOperator._reliable_change(before, after)
        return changed, ("evidence: layout changed" if changed
                         else "no observable change after action"
                         + (" (inventory truncated; change may be "
                            "past the cap)"
                            if diff(before, after).truncated is True
                            else ""))
