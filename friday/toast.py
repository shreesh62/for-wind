"""OS toast lane: notification creation -> Windows toast.

Governance, in order: settings toggle off -> disabled
(the toggle governs even urgent notices; the panel/orb
inbox still holds them). While JARVIS is paused or killed
(or that state is unreadable), and during known quiet
presence (fullscreen / mic-camera / OS
busy-presentation-quiet), a non-urgent toast is *deferred*:
queued in the lane, not shown and not lost, and surfaced
exactly once on resume / quiet-end via flush_deferred()
(or opportunistically before the next clear send). The
queue is bounded and deduplicated; overflow coalesces into
one summary toast and the inbox always keeps every notice.
When queue_path is given the held queue is durable: every
mutation is persisted atomically (cleaned text only) and
reloaded on boot, so a restart while paused/killed/quiet
does not lose held toasts; a corrupt queue file is
quarantined with a visible error, never silently emptied
and overwritten. Claimed entries are removed from the
durable queue before they are attempted, so a crash
mid-flush cannot re-show them after restart (attempted
once, inbox keeps the notice); entries that were never
persisted at all (persist refused from the first defer,
reported "in memory only") have no durable copy to
resurrect, so they still flush exactly once in memory.
Urgent safety/kill confirmations (urgent=True, only a real
True counts) bypass pause/kill/quiet so a kill can always
confirm itself, but never the settings toggle. Unknown
presence does not suppress: Windows Focus Assist / Do Not
Disturb is the OS-level backstop, and suppressing on a
failed probe would silently eat every notice. The result
says so instead of pretending certainty.

Honesty: a toast handed to the Windows notification manager
is "submitted", never "shown" -- Focus Assist, per-app
settings or a locked session may still hide it. Backend
failure, timeout, malformed backend evidence, and
non-Windows are reported as failed/unavailable, never as
success. No secret text reaches the toast: title/body are
redacted, control-stripped and capped before the backend,
and the PowerShell route carries them base64-encoded with
XML text-node assignment, so no quoting/XML injection is
possible from notification text.

Stdlib only: PowerShell + WinRT via subprocess on Windows.
"""

from __future__ import annotations

import base64
import re
import subprocess
import sys
import threading
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple

_TITLE_CAP = 120
_BODY_CAP = 300
# Unregistered apps cannot toast under their own identity;
# the PowerShell AUMID is the documented stdlib-only route
# and the toast is labelled as coming from PowerShell. A
# registered app id can be set in profile settings
# (notifications.toast_app_id) once packaging provides one.
_DEFAULT_APP_ID = (
    "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
    r"\WindowsPowerShell\v1.0\powershell.exe")

_STATUSES = frozenset((
    "submitted", "disabled", "blocked", "suppressed",
    "deferred", "unavailable", "failed"))


def _strip_spoof(text: str) -> str:
    """Drop bidi/invisible format characters.

    A toast is an OS surface the user reads as JARVIS saying
    something; U+202E and friends can reverse/spoof that
    text (the shell already refuses such characters in
    update consent text). Format (Cf), line/paragraph
    separators and C1 controls never carry meaning here.
    """
    return "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Zl", "Zp")
        and not (0x80 <= ord(ch) <= 0x9F))


@dataclass
class ToastResult:
    status: str
    detail: str = ""

    def __post_init__(self) -> None:
        if self.status not in _STATUSES:
            self.status = "failed"
            self.detail = "toast lane returned unknown status"
        if not isinstance(self.detail, str):
            self.detail = ""
        from friday.secrets_text import redact
        self.detail = _strip_spoof(
            redact(self.detail[:20000]))[:300]

    @property
    def submitted(self) -> bool:
        return self.status == "submitted"

    def to_dict(self) -> dict:
        return {"status": self.status, "detail": self.detail}


def _clean_text(value: Any, cap: int) -> str:
    if not isinstance(value, str):
        return ""
    from friday.secrets_text import redact
    # Redact a wider window than shown so truncation cannot
    # split a secret and leak its first half.
    text = _strip_spoof(redact(value[:20000]))
    # Surrogates/C1 controls too: a queued lone
    # surrogate survived cleaning and crashed the
    # UTF-8 encode in the toast script builder, so
    # the held notice could never surface (prod25-a).
    text = "".join(
        ch if (ch >= " " and ch != "\x7f"
               and not 0x80 <= ord(ch) <= 0x9F
               and not 0xD800 <= ord(ch) <= 0xDFFF)
        else " " for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:cap]


def build_powershell_script(title: str, body: str,
                            app_id: str) -> str:
    """WinRT toast script with injection-proof text transport.

    Title/body/app-id travel base64-encoded (safe alphabet,
    no quoting) and land in XML via InnerText (escaped by
    the DOM), so notification text can never break out into
    PowerShell or XML, whatever it contains.
    """
    def b64(text: str) -> str:
        # Clean here too, not only at send/load: a lone
        # surrogate from any caller crashed the encode
        # and the notice never surfaced (prod25-a).
        return base64.b64encode(
            _clean_text(text, 20000).encode("utf-8")
        ).decode("ascii")

    return (
        "$ErrorActionPreference='Stop';"
        "function D($s){[Text.Encoding]::UTF8.GetString("
        "[Convert]::FromBase64String($s))};"
        f"$title=D('{b64(title)}');"
        f"$body=D('{b64(body)}');"
        f"$appId=D('{b64(app_id)}');"
        "[Windows.UI.Notifications.ToastNotificationManager,"
        "Windows.UI.Notifications,ContentType=WindowsRuntime]"
        ">$null;"
        "$tpl=[Windows.UI.Notifications.ToastTemplateType]"
        "::ToastText02;"
        "$xml=[Windows.UI.Notifications."
        "ToastNotificationManager]::GetTemplateContent($tpl);"
        "$texts=$xml.GetElementsByTagName('text');"
        "$texts.Item(0).InnerText=$title;"
        "$texts.Item(1).InnerText=$body;"
        "$toast=New-Object Windows.UI.Notifications."
        "ToastNotification $xml;"
        "[Windows.UI.Notifications.ToastNotificationManager]"
        "::CreateToastNotifier($appId).Show($toast);"
    )


def _windows_backend(title: str, body: str, app_id: str,
                     timeout_s: float) -> Tuple[bool, str]:
    script = build_powershell_script(title, body, app_id)
    try:
        # Script via stdin, not argv: notification text
        # (even base64) must not sit in the process list.
        from friday.bounded_subprocess import run_bounded
        proc = run_bounded(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", "-"],
            input_text=script, timeout_s=timeout_s,
            max_stdout_chars=65536, max_stderr_chars=65536,
            stderr_tail=True, eof_grace_s=0.1)
        if proc.timed_out:
            return False, "toast subprocess timed out"
    except OSError as exc:
        from friday.exc_note import exc_note
        return False, ("toast subprocess unavailable: "
                       + exc_note(exc))
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, (
            f"toast subprocess exit {proc.returncode}: "
            f"{detail[:200]}")
    return True, ("handed to Windows notification manager; "
                  "display subject to Focus Assist/settings")


class ToastLane:
    """Governed toast sender. All governors are callables so
    panel wiring reads live settings/kill/pause/presence."""

    def __init__(
            self, *,
            enabled_fn: Optional[Callable[[], Any]] = None,
            kill_fn: Optional[Callable[[], Any]] = None,
            paused_fn: Optional[Callable[[], Any]] = None,
            presence_fn: Optional[Callable[[], Any]] = None,
            app_id_fn: Optional[Callable[[], Any]] = None,
            backend: Optional[Callable[..., Any]] = None,
            platform: Optional[str] = None,
            timeout_s: float = 10.0,
            max_deferred: int = 20,
            queue_path: Any = None) -> None:
        self.enabled_fn = enabled_fn
        self.kill_fn = kill_fn
        self.paused_fn = paused_fn
        self.presence_fn = presence_fn
        self.app_id_fn = app_id_fn
        self.backend = backend
        # Spelling is not a platform: "WIN32"/" win32 "
        # from a settings/test double is still Windows,
        # not a permanently unavailable toast lane.
        self.platform = platform.strip().lower() \
            if isinstance(platform, str) \
            and platform.strip() else sys.platform
        self.timeout_s = timeout_s \
            if isinstance(timeout_s, (int, float)) \
            and not isinstance(timeout_s, bool) \
            and 0 < float(timeout_s) <= 60 else 10.0
        self.max_deferred = max_deferred \
            if isinstance(max_deferred, int) \
            and not isinstance(max_deferred, bool) \
            and 1 <= max_deferred <= 100 else 20
        self.last_result: Optional[ToastResult] = None
        self._lock = threading.Lock()
        # Cleaned (redacted/capped) notices held while
        # paused/killed/quiet, plus a coalesced overflow
        # count. Raw title/body never sit in the queue.
        self._deferred: list = []
        self._deferred_overflow = 0
        # Hashes of the distinct notices coalesced into
        # the overflow summary, so the same notice held
        # repeatedly past a full queue counts once
        # (dedupe covers overflow too, across restarts:
        # the hashes persist with the queue; cleaned/
        # redacted text only is hashed). Bounded: past
        # the cap the count saturates instead of
        # growing -- a repeat of a beyond-cap notice
        # must not inflate the summary without bound,
        # and distinct beyond-cap notices make the
        # summary an honest "at least" (prod18-a).
        self._deferred_overflow_keys: set = set()
        self._deferred_overflow_saturated = False
        # Durable held queue (restart persistence). Only a
        # real path counts; anything else is in-memory only
        # and the defer detail says so (callers that need
        # durability pass the profile path, panel wiring
        # does).
        from pathlib import Path as _Path
        self.queue_path = queue_path \
            if isinstance(queue_path, (str, _Path)) \
            and str(queue_path) else None
        self.persistence_error = ""
        # Last queue-lock failure, kept apart from
        # persistence_error so a later unlocked persist
        # cannot clear it and claim durability the cycle
        # never had (suite56-a: lock sidecar as a folder
        # was silently cleared by the queue write).
        self._queue_lock_error = ""
        self._queue_quarantine_failed = False
        # Cross-process queue state (prod8-a): owner + degraded
        # second instance each build a ToastLane on the same
        # profile queue file. The boot snapshot must never be
        # saved back over the other instance: mutations refresh
        # from disk under the interprocess lock first, so a
        # stale lane neither erases held toasts the owner queued
        # nor resurrects ones it already flushed.
        self._queue_signature = None
        self._queue_dirty = False
        # Last known held count for prompt poll reads
        # while a slow persist holds _lock (run60-b).
        self._deferred_count_cache = 0
        self.state_dir_recovered = []
        if self.queue_path is not None:
            # Queue parent restored as a file: the queue
            # read as absent and every persist failed
            # forever, silently at boot (prod19-a).
            # Recover the parent folder (blocker
            # quarantined, bytes preserved) or say at
            # boot that held toasts are memory-only.
            try:
                from friday.atomic_io import (
                    ensure_state_dir)
                self.state_dir_recovered = \
                    ensure_state_dir(
                        _Path(self.queue_path).parent)
            except Exception as exc:  # noqa: BLE001
                self.persistence_error = (
                    "deferred toast queue folder is not "
                    f"usable ({type(exc).__name__}); held "
                    "toasts are in memory only, a restart "
                    "would lose them (panel inbox keeps "
                    "the notices)")
            self._load_queue()
        self._deferred_count_cache = len(self._deferred) \
            + self._deferred_overflow

    # -- durable held queue ----------------------------------
    def _queue_sig(self):
        from pathlib import Path
        from friday.atomic_io import file_signature
        return file_signature(self.queue_path)

    def _queue_lock(self, timeout_s=10.0):
        """Interprocess lock for one refresh-mutate-persist
        cycle (reentrant for the holding thread). No path /
        unquarantinable corrupt file: in-memory only, no lock
        file is created beside a queue we refuse to touch."""
        from contextlib import contextmanager, nullcontext
        if self.queue_path is None \
                or self._queue_quarantine_failed:
            return nullcontext()

        @contextmanager
        def _held():
            from friday.atomic_io import interprocess_lock
            lock = interprocess_lock(self.queue_path,
                                     timeout_s=timeout_s)
            try:
                lock.__enter__()
            except TimeoutError:
                raise  # genuine contention: caller decides
            except Exception as exc:  # noqa: BLE001
                # Lock setup itself is impossible (lock
                # sidecar is a folder, queue parent became
                # a file, read-only dir). A peer is in the
                # same position, so writing the queue
                # unlocked would race its cycle and break
                # exactly-once; the in-memory cycle
                # proceeds instead, _persist_queue_locked
                # refuses the unlocked write, and the
                # detail says in memory only instead of
                # the lane wedging or claiming durability.
                self._queue_lock_error = (
                    "deferred toast queue lock unavailable "
                    f"({type(exc).__name__}); held toasts "
                    "are in memory only and not durably "
                    "locked against another JARVIS "
                    "instance, a restart would lose the "
                    "latest held-toast update (panel "
                    "inbox keeps the notices)")
                self.persistence_error = \
                    self._queue_lock_error
                yield
                return
            self._queue_lock_error = ""
            try:
                yield
            finally:
                lock.__exit__(None, None, None)
        return _held()

    @staticmethod
    def _entry_key(entry) -> str:
        import hashlib
        return hashlib.sha256(
            (entry[0] + "\x00" + entry[1]).encode(
                "utf-8")).hexdigest()

    _MAX_OVERFLOW_KEYS = 512

    def _parse_queue(self, allow_linked=False):
        """(entries, overflow, overflow_keys, saturated)
        from disk;
        raises on corrupt.
        A missing file is an empty queue (external clear /
        first boot), never a reason to resurrect memory."""
        from pathlib import Path
        path = Path(self.queue_path)
        # A linked queue aliases another file (prod29-a):
        # every persist refuses the alias, so the normal
        # path refuses here and _quarantine_queue heals
        # the link aside. allow_linked is that heal's
        # salvage read: held entries behind the link
        # (a hardlink alias of our own queue after a
        # restore, or a relocated queue) are cleaned/
        # redacted exactly like a normal load and kept,
        # never lost with the link.
        from friday.atomic_io import (
            is_hardlinked_file, is_link_like)
        if (is_link_like(path)
                or is_hardlinked_file(path)) \
                and not allow_linked:
            raise OSError("deferred toast queue is a "
                          "link; refusing to read it")
        if not path.is_file():
            if path.exists():
                # Directory/FIFO/device where the queue
                # file belongs: reading it as an absent
                # queue left the lane silently
                # non-durable, every persist failing
                # against the wrong type (prod19-a).
                # Corrupt-shape path: quarantine it
                # aside visibly, then persist normally.
                raise OSError(
                    "deferred toast queue is not a "
                    "regular file")
            return [], 0, set(), False
        from friday.bounded_io import read_text_capped
        import json as _json
        def _no_dupes(pairs):
            # Duplicate keys: last-wins silently rewrote
            # the held queue (entries/overflow swapped
            # by a restore/merge artefact, prod23-a).
            obj = {}
            for k, v in pairs:
                if k in obj:
                    raise ValueError(
                        "deferred toast duplicate key")
                obj[k] = v
            return obj
        data = _json.loads(
            read_text_capped(path, 262144),
            object_pairs_hook=_no_dupes)
        if not isinstance(data, dict) \
                or isinstance(data.get("version"), bool) \
                or data.get("version") != 1 \
                or not isinstance(data.get("entries"), list):
            raise ValueError("deferred toast queue shape")
        overflow = data.get("overflow", 0)
        if isinstance(overflow, bool) \
                or not isinstance(overflow, int) \
                or not 0 <= overflow <= 100000:
            raise ValueError("deferred toast overflow")
        raw_keys = data.get("overflow_keys", [])
        if not isinstance(raw_keys, list) \
                or any(not isinstance(k, str)
                       or len(k) != 64
                       or any(c not in "0123456789abcdef"
                              for c in k)
                       for k in raw_keys):
            raise ValueError(
                "deferred toast overflow keys")
        # Over-cap key lists / counts (a newer build, a
        # restored or hand-edited queue) saturate rather
        # than quarantining the whole held queue: the
        # entries still surface, the summary says
        # "at least".
        saturated = data.get(
            "overflow_saturated") is True
        if len(raw_keys) > self._MAX_OVERFLOW_KEYS:
            raw_keys = raw_keys[:self._MAX_OVERFLOW_KEYS]
            saturated = True
        if overflow > self._MAX_OVERFLOW_KEYS:
            overflow = self._MAX_OVERFLOW_KEYS
            saturated = True
        overflow_keys = set(raw_keys) if overflow else set()
        if not overflow:
            saturated = False
        entries = []
        for item in data["entries"][:self.max_deferred]:
            if not (isinstance(item, list)
                    and len(item) == 2
                    and isinstance(item[0], str)
                    and isinstance(item[1], str)):
                raise ValueError(
                    "deferred toast entry shape")
            # Re-clean on load: a hand-edited queue file
            # must not smuggle secret/spoof text past
            # the send-time redaction.
            entry = (_clean_text(item[0], _TITLE_CAP)
                     or "JARVIS",
                     _clean_text(item[1], _BODY_CAP))
            if entry not in entries:
                entries.append(entry)
        # Entries past the cap coalesce into overflow,
        # deduplicated like any held notice.
        for item in data["entries"][self.max_deferred:]:
            if not (isinstance(item, list)
                    and len(item) == 2
                    and isinstance(item[0], str)
                    and isinstance(item[1], str)):
                raise ValueError(
                    "deferred toast entry shape")
            entry = (_clean_text(item[0], _TITLE_CAP)
                     or "JARVIS",
                     _clean_text(item[1], _BODY_CAP))
            if entry in entries:
                continue
            key = self._entry_key(entry)
            if key in overflow_keys:
                continue
            if len(overflow_keys) \
                    < self._MAX_OVERFLOW_KEYS and \
                    overflow < self._MAX_OVERFLOW_KEYS:
                overflow += 1
                overflow_keys.add(key)
            else:
                saturated = True
        return entries, overflow, overflow_keys, saturated

    def _quarantine_queue(self, exc, expected_sig) -> str:
        """Move a corrupt queue aside, visibly; caller holds
        _lock (and the interprocess lock when available).
        Returns "changed" when the file judged corrupt is
        no longer the file on disk (a peer instance already
        quarantined it and may have queued fresh toasts):
        moving that fresh queue aside erased the peer's
        held toasts, and wedging quarantine-failed over an
        absent file made every later persist refuse
        (prod11-a). The caller reloads instead."""
        from pathlib import Path
        path = Path(self.queue_path)
        # Wrong-type/linked queue (prod20-a/prod29-a):
        # the disk held no readable entries of ours, so
        # the in-memory held queue is the only copy --
        # clearing it on a mid-run swap lost held toasts
        # the notice claimed were kept. Any link (broken,
        # folder-pointing, or to a regular file, hardlink
        # included) is moved aside with its target
        # untouched instead of wedging quarantine-failed
        # forever and losing held toasts on restart.
        # Parseable held entries behind the link are
        # salvaged (cleaned, deduped against memory)
        # before the heal and persisted at our own
        # path, so healing never loses a held toast.
        # Exactly once via the shared
        # recovery: a peer's fresh regular queue is
        # never moved (dest None -> caller reloads).
        from friday.atomic_io import (
            is_hardlinked_file, is_link_like)
        linked = is_link_like(path) \
            or is_hardlinked_file(path)
        wrong_type = linked or (
            path.exists() and not path.is_file())
        salvaged = None
        if linked:
            try:
                salvaged = self._parse_queue(
                    allow_linked=True)
            except (OSError, ValueError):
                salvaged = None
        try:
            if linked:
                from friday.atomic_io import (
                    recover_linked_state_file)
                dest = recover_linked_state_file(path)
            else:
                from friday.atomic_io import quarantine_move
                dest = quarantine_move(path, expected_sig)
        except Exception as q_exc:  # noqa: BLE001
            if not wrong_type:
                self._deferred = []
                self._deferred_overflow = 0
                self._deferred_overflow_keys = set()
                self._deferred_overflow_saturated = False
                self._queue_dirty = False
            else:
                self._queue_dirty = bool(
                    self._deferred
                    or self._deferred_overflow)
            self._queue_quarantine_failed = True
            self.persistence_error = (
                "deferred toast queue was corrupt "
                f"({type(exc).__name__}) and could not "
                f"be quarantined ({type(q_exc).__name__}); "
                "held toasts are in memory only and the "
                "corrupt file will not be overwritten")
            self._queue_signature = self._queue_sig()
            return "failed"
        if dest is None:
            return "changed"
        if linked and salvaged is not None:
            entries, overflow, overflow_keys, \
                saturated = salvaged
            merged = list(entries)
            for entry in self._deferred:
                if entry not in merged:
                    merged.append(entry)
            excess = merged[self.max_deferred:]
            merged = merged[:self.max_deferred]
            keys = set(overflow_keys) | set(
                self._deferred_overflow_keys)
            extra = 0
            for entry in excess:
                key = self._entry_key(entry)
                if key in keys:
                    continue
                if len(keys) < self._MAX_OVERFLOW_KEYS:
                    extra += 1
                    keys.add(key)
                else:
                    saturated = True
            total = max(overflow,
                        self._deferred_overflow) + extra
            if total > self._MAX_OVERFLOW_KEYS:
                total = self._MAX_OVERFLOW_KEYS
                saturated = True
            self._deferred = merged
            self._deferred_overflow = total
            self._deferred_overflow_keys = \
                keys if total else set()
            self._deferred_overflow_saturated = \
                bool(saturated and total)
            self._queue_dirty = True
            self._persist_queue_locked()
            notice = (
                "deferred toast queue was a link to "
                "another file; the link was quarantined "
                f"to {dest.name} (target untouched) "
                "and its held toasts were kept at the "
                "queue's own path")
            if not self._queue_dirty:
                self.persistence_error = notice
            else:
                self.persistence_error += (
                    f"; linked queue quarantined to "
                    f"{dest.name}")
            return "moved"
        notice = (
            "deferred toast queue was a link to "
            "another file; the link was quarantined "
            f"to {dest.name} (target untouched) and "
            "held toasts are kept in the panel inbox"
            if linked else
            "deferred toast queue was corrupt "
            f"({type(exc).__name__}); quarantined to "
            f"{dest.name}, held toasts kept in panel "
            "inbox")
        if wrong_type and (self._deferred
                           or self._deferred_overflow):
            self._queue_dirty = True
            self._persist_queue_locked()
            if not self._queue_dirty:
                self.persistence_error = notice
            else:
                self.persistence_error += (
                    f"; corrupt queue quarantined to "
                    f"{dest.name}")
            return "moved"
        self._deferred = []
        self._deferred_overflow = 0
        self._deferred_overflow_keys = set()
        self._deferred_overflow_saturated = False
        self._queue_dirty = False
        self.persistence_error = notice
        self._queue_signature = self._queue_sig()
        return "moved"

    def _load_queue(self) -> None:
        # Boot load is not under the interprocess lock, so a
        # peer can persist between parse and signature
        # capture: recording the newer file's signature
        # against the older parsed snapshot made refresh
        # trust stale memory and the next persist erase
        # the peer's held toast (prod22-a, concurrent
        # writers). Record the pre-parse signature: if the
        # file moved during the parse, refresh re-parses.
        sig = None
        for _attempt in range(3):
            sig = self._queue_sig()
            try:
                (entries, overflow, overflow_keys,
                 saturated) = self._parse_queue()
            except FileNotFoundError:
                self._queue_signature = sig
                return
            except Exception as exc:  # noqa: BLE001
                # Corrupt/unreadable queue: quarantine the
                # only copy with a visible error instead of
                # starting empty and letting the next
                # persist overwrite it (routines/pending
                # contract).
                if self._quarantine_queue(exc, sig) \
                        != "changed":
                    return
                continue  # peer handled it; load what stands
            self._deferred = entries
            self._deferred_overflow = overflow
            self._deferred_overflow_keys = overflow_keys
            self._deferred_overflow_saturated = saturated
            self._queue_signature = sig
            return
        self._queue_signature = sig

    def _refresh_queue_locked(self) -> None:
        """Pick up the other instance's queue writes; caller
        holds _lock + the interprocess lock. Unchanged file:
        memory stands. Changed file: disk replaces the boot
        snapshot (flushed toasts stay flushed, newly held
        ones appear) -- unless our last persist failed
        (dirty), in which case union-merge so an unpersisted
        held toast is not silently dropped; the inbox keeps
        every notice either way."""
        if self.queue_path is None \
                or self._queue_quarantine_failed:
            return
        if self._queue_sig() == self._queue_signature:
            return
        for _attempt in range(3):
            sig = self._queue_sig()
            try:
                (entries, overflow, overflow_keys,
                 saturated) = self._parse_queue()
            except FileNotFoundError:
                entries, overflow, overflow_keys = [], 0, set()
                saturated = False
            except Exception as exc:  # noqa: BLE001
                if self._quarantine_queue(exc, sig) \
                        != "changed":
                    return
                continue
            break
        else:
            # Never claim the current file's signature for
            # a snapshot that was not parsed from it.
            self._queue_signature = sig
            return
        if self._queue_dirty:
            keys = set(self._deferred_overflow_keys) \
                | overflow_keys
            merged = [entry for entry in self._deferred
                      if self._entry_key(entry) not in keys]
            for entry in entries:
                if entry not in merged \
                        and self._entry_key(entry) \
                        not in keys:
                    merged.append(entry)
            excess_entries = merged[self.max_deferred:]
            merged = merged[:self.max_deferred]
            excess = 0
            merged_saturated = saturated or \
                self._deferred_overflow_saturated
            for entry in excess_entries:
                key = self._entry_key(entry)
                if key in keys:
                    continue
                if len(keys) < self._MAX_OVERFLOW_KEYS:
                    excess += 1
                    keys.add(key)
                else:
                    merged_saturated = True
            overflow = max(overflow,
                           self._deferred_overflow) + excess
            if overflow > self._MAX_OVERFLOW_KEYS:
                overflow = self._MAX_OVERFLOW_KEYS
                merged_saturated = True
            if len(keys) > self._MAX_OVERFLOW_KEYS:
                keys = set(sorted(keys)
                           [:self._MAX_OVERFLOW_KEYS])
                merged_saturated = True
            self._deferred = merged
            self._deferred_overflow = overflow
            self._deferred_overflow_keys = \
                keys if overflow else set()
            self._deferred_overflow_saturated = \
                merged_saturated and bool(overflow)
        else:
            self._deferred = entries
            self._deferred_overflow = overflow
            self._deferred_overflow_keys = overflow_keys
            self._deferred_overflow_saturated = saturated
        # Pre-parse signature (prod22-a): an external write
        # during the parse must re-trigger refresh, not be
        # claimed as already-seen.
        self._queue_signature = sig

    def _persist_queue_locked(self) -> None:
        """Persist held queue; caller holds _lock (+ the
        interprocess lock for cross-process cycles).

        Failure never loses the in-memory queue and never
        claims durability: persistence_error says a restart
        would lose held toasts (inbox still keeps them), and
        the queue stays dirty so a later refresh merges
        instead of discarding the unpersisted entries.
        """
        if self.queue_path is None:
            return
        if self._queue_quarantine_failed:
            self._queue_dirty = True
            return
        if self._queue_lock_error:
            # Never write the queue without the
            # interprocess lock: an unlocked claim/defer
            # races a peer cycle and can resurrect or
            # erase held toasts. The update stays in
            # memory only, honestly reported, and the
            # next locked cycle persists the union.
            self._queue_dirty = True
            self.persistence_error = \
                self._queue_lock_error
            return
        try:
            import json as _json
            from friday.atomic_io import write_text_atomic
            write_text_atomic(
                self.queue_path,
                _json.dumps({
                    "version": 1,
                    "entries": [list(e)
                                for e in self._deferred],
                    "overflow": self._deferred_overflow,
                    "overflow_keys": sorted(
                        self._deferred_overflow_keys),
                    "overflow_saturated":
                        self._deferred_overflow_saturated}),
                mode=0o600)
            self.persistence_error = ""
            self._queue_dirty = False
            self._queue_signature = self._queue_sig()
        except Exception as exc:  # noqa: BLE001
            self._queue_dirty = True
            self.persistence_error = (
                "deferred toast queue could not be saved "
                f"({type(exc).__name__}); held toasts are "
                "in memory only, a restart would lose them "
                "(panel inbox keeps the notices)")

    def _durable_resurrection_risk(self, entries,
                                   overflow) -> bool:
        """Would a restart re-show these claimed toasts?

        The exactly-once claim rule binds only when a
        durable copy of the claimed entries/overflow stands
        on disk: if the claim-clear persist failed but the
        entries were never persisted at all (queue parent
        is a file, disk refused from the first defer, or
        the on-disk queue is empty), sending the in-memory
        queue once cannot duplicate after a restart --
        nothing durable exists to resurrect, and the defer
        already reported "in memory only" honestly
        (suite48: prod11 claim semantics vs the older
        in-memory flush contract). An unreadable-but-
        present queue file is unknown durable state, so it
        counts as risk; a readable queue with no claimed
        entry/overflow in it does not. Caller holds _lock
        (and the interprocess lock when available), so the
        on-disk queue cannot change under the check.
        """
        if self.queue_path is None:
            return False
        try:
            (durable_entries, durable_overflow,
             _keys, _saturated) = self._parse_queue()
        except ValueError:
            # Corrupt queue bytes are quarantined on load,
            # never re-shown as toasts.
            return False
        except Exception:  # noqa: BLE001 - unknown durable
            from pathlib import Path
            path = Path(self.queue_path)
            return path.is_symlink() or path.exists()
        if overflow and durable_overflow:
            return True
        durable = set(durable_entries)
        return any(entry in durable for entry in entries)

    def _note_queue_lock_failure(self, exc) -> None:
        self._queue_dirty = True
        self._queue_lock_error = (
            "deferred toast queue is held by another "
            f"JARVIS instance ({type(exc).__name__}); held "
            "toasts are in memory only for now (panel "
            "inbox keeps the notices)")
        self.persistence_error = self._queue_lock_error


    def _finish(self, result: ToastResult) -> ToastResult:
        self.last_result = result
        return result

    @property
    def deferred_count(self) -> int:
        return self._deferred_count(timeout_s=2.0)

    def deferred_count_snapshot(
            self, timeout_s: float = 0.05) -> int:
        """Prompt held count for orb/presence polls.

        A slow-disk persist holds _lock for its whole
        write; the poll that renders the orb must not
        stall behind it for seconds (run60-b). While a
        mutation is in flight the last known count
        stands (the toast-pending flag beside it says
        the outcome is not settled yet); the next poll
        after the write lands reads the exact count.
        """
        return self._deferred_count(timeout_s=timeout_s)

    def _deferred_count(self, *, timeout_s: float) -> int:
        if not self._lock.acquire(timeout=timeout_s):
            return getattr(
                self, "_deferred_count_cache", 0)
        try:
            try:
                with self._queue_lock(
                        timeout_s=timeout_s):
                    self._refresh_queue_locked()
            except Exception:  # noqa: BLE001 - count is a read;
                # a wedged peer lock must not stall presence
                # polls: the in-memory count stands.
                pass
            count = len(self._deferred) \
                + self._deferred_overflow
            self._deferred_count_cache = count
            return count
        finally:
            self._lock.release()

    @staticmethod
    def _governor(fn) -> Any:
        """Governor value; a raising governor is unknown
        (None), never consent/clear."""
        if fn is None:
            return None
        try:
            return fn()
        except Exception as exc:
            # Unknown, labelled by callers via the tri-state;
            # the exception type is the diagnostic.
            _ = type(exc).__name__
            return None

    def _enabled(self) -> bool:
        if self.enabled_fn is None:
            return True
        return self._governor(self.enabled_fn) is True

    def _presence_quiet(self) -> bool:
        if self.presence_fn is None:
            return False
        snapshot = self._governor(self.presence_fn)
        return getattr(snapshot, "quiet", None) is True

    def _kill_paused_reason(self) -> Optional[str]:
        if self.kill_fn is not None and \
                self._governor(self.kill_fn) is not False:
            return "kill switch tripped or unreadable"
        if self.paused_fn is not None and \
                self._governor(self.paused_fn) is not False:
            return "JARVIS paused or pause state unreadable"
        return None

    def _hold_reason(self) -> Optional[str]:
        """Why a non-urgent toast must defer, or None.

        Paused/killed and unreadable pause/kill state hold;
        known quiet presence holds. Unknown presence does
        not (OS Focus Assist is the backstop).
        """
        reason = self._kill_paused_reason()
        if reason is not None:
            return reason
        if self._presence_quiet():
            return ("quiet presence (fullscreen/meeting/"
                    "OS busy/presentation)")
        return None

    def _quiet_unknown(self) -> bool:
        if self.presence_fn is None:
            return False
        snapshot = self._governor(self.presence_fn)
        quiet = getattr(snapshot, "quiet", None)
        return quiet is not True and quiet is not False

    def _defer(self, clean_title: str, clean_body: str,
               reason: str) -> ToastResult:
        with self._lock:
            try:
                queue_lock = self._queue_lock()
                queue_lock.__enter__()
            except Exception as exc:  # noqa: BLE001
                queue_lock = None
                self._note_queue_lock_failure(exc)
            try:
                if queue_lock is not None:
                    self._refresh_queue_locked()
                entry = (clean_title, clean_body)
                if entry in self._deferred \
                        or self._entry_key(entry) \
                        in self._deferred_overflow_keys:
                    depth = len(self._deferred) \
                        + self._deferred_overflow
                    note = "already queued"
                elif len(self._deferred) >= self.max_deferred:
                    if len(self._deferred_overflow_keys) \
                            < self._MAX_OVERFLOW_KEYS and \
                            self._deferred_overflow \
                            < self._MAX_OVERFLOW_KEYS:
                        self._deferred_overflow += 1
                        self._deferred_overflow_keys.add(
                            self._entry_key(entry))
                    else:
                        # Past the dedupe cap: saturate.
                        # Counting again would let repeats
                        # of one beyond-cap notice inflate
                        # the summary without bound.
                        self._deferred_overflow_saturated = \
                            True
                    depth = len(self._deferred) \
                        + self._deferred_overflow
                    note = "queue full; coalesced into summary"
                else:
                    self._deferred.append(entry)
                    depth = len(self._deferred) \
                        + self._deferred_overflow
                    note = "queued"
                if queue_lock is not None:
                    self._persist_queue_locked()
                if self.persistence_error:
                    persist_note = \
                        f"; {self.persistence_error}"
                elif self.queue_path is None:
                    persist_note = (
                        "; held in memory only (no "
                        "durable toast queue configured), "
                        "a restart would lose them")
                else:
                    persist_note = ""
            finally:
                if queue_lock is not None:
                    queue_lock.__exit__(None, None, None)
        return self._finish(ToastResult(
            "deferred",
            f"{reason}; toast {note} for resume "
            f"({depth} held), notice kept in panel inbox"
            f"{persist_note}"))

    def send(self, title: Any, body: Any = "",
             *, urgent: Any = False) -> ToastResult:
        # Toggle governs everything, urgent included: only
        # a real True enables, corrupt reads disabled.
        if not self._enabled():
            return self._finish(ToastResult(
                "disabled",
                "OS toast toggle off or unreadable; "
                "notice kept in panel inbox"))
        clean_title = _clean_text(title, _TITLE_CAP) \
            or "JARVIS"
        clean_body = _clean_text(body, _BODY_CAP)
        if urgent is not True:
            reason = self._hold_reason()
            if reason is not None:
                return self._defer(
                    clean_title, clean_body, reason)
            # Clear now: held notices surface first, in
            # order, exactly once, before this one.
            if self.deferred_count:
                self.flush_deferred()
                reason = self._hold_reason()
                if reason is not None:
                    return self._defer(
                        clean_title, clean_body, reason)
        # The toggle governs at send time, not only at
        # entry (prod13-a): flushing held toasts above is
        # a window where the user can refuse toasts, and
        # the current toast then surfaced behind that
        # refusal even though pause re-trip was honoured.
        if not self._enabled():
            return self._finish(ToastResult(
                "disabled",
                "OS toast toggle off or unreadable; "
                "notice kept in panel inbox"))
        result = self._send_now(
            clean_title, clean_body,
            urgent=urgent is True)
        if result.status == "deferred":
            # Pause/kill/quiet re-tripped while _send_now
            # read its presence/app-id governors: queue
            # for resume instead of surfacing behind it.
            return self._defer(
                clean_title, clean_body, result.detail)
        return result

    def flush_deferred(self) -> list:
        """Surface held toasts exactly once, if now clear.

        Still paused/killed/quiet: queue stands untouched.
        Toggle off: the user has refused toasts, so the
        queue is dropped (inbox keeps the notices) and
        reported disabled, never shown later by surprise.
        Claimed entries are attempted once each; a backend
        failure is reported, not retried into a possible
        duplicate. Returns the per-toast results.
        """
        if not self.deferred_count:
            return []
        if not self._enabled():
            dropped = True
            with self._lock:
                try:
                    with self._queue_lock():
                        self._refresh_queue_locked()
                        held = self._deferred
                        held_overflow = \
                            self._deferred_overflow
                        held_keys = \
                            self._deferred_overflow_keys
                        held_saturated = \
                            self._deferred_overflow_saturated
                        self._deferred = []
                        self._deferred_overflow = 0
                        self._deferred_overflow_keys = set()
                        self._deferred_overflow_saturated = \
                            False
                        self._persist_queue_locked()
                        if self.queue_path is not None \
                                and self._queue_dirty \
                                and self._durable_resurrection_risk(
                                    held, held_overflow):
                            # The drop never landed and the
                            # on-disk queue still holds
                            # these, so dropping in memory
                            # only resurrects them after a
                            # restart (shown by surprise
                            # once the toggle is back on).
                            # Keep them held and retry the
                            # drop on the next flush while
                            # the toggle stays off. Entries
                            # that were never persisted have
                            # nothing to resurrect: the
                            # in-memory drop is complete.
                            self._deferred = held
                            self._deferred_overflow = \
                                held_overflow
                            self._deferred_overflow_keys = \
                                held_keys
                            self._deferred_overflow_saturated \
                                = held_saturated
                            dropped = False
                except Exception as exc:  # noqa: BLE001
                    # Lock contention: queue stands held,
                    # the drop retries on the next cycle
                    # instead of raising into the caller.
                    dropped = False
                    self._note_queue_lock_failure(exc)
            return [self._finish(ToastResult(
                "disabled",
                "OS toast toggle off or unreadable; held "
                "toasts dropped, notices kept in panel "
                "inbox" if dropped else
                "OS toast toggle off or unreadable; held "
                "toasts could not be dropped durably and "
                "stay held, notices kept in panel inbox"
                + (f"; {self.persistence_error}"
                   if self.persistence_error else "")))]
        reason = self._hold_reason()
        if reason is not None:
            return [self._finish(ToastResult(
                "deferred",
                f"{reason}; {self.deferred_count} toast(s) "
                "still held for resume"))]
        with self._lock:
            try:
                with self._queue_lock():
                    # Refresh first: claim exactly what is
                    # held now across instances, never the
                    # boot snapshot (already-flushed entries
                    # must not re-show, newly held ones are
                    # not silently left behind a clear flush).
                    self._refresh_queue_locked()
                    entries = self._deferred
                    overflow = self._deferred_overflow
                    overflow_keys = \
                        self._deferred_overflow_keys
                    overflow_saturated = \
                        self._deferred_overflow_saturated
                    self._deferred = []
                    self._deferred_overflow = 0
                    self._deferred_overflow_keys = set()
                    self._deferred_overflow_saturated = False
                    # Claim durably before attempting: a crash
                    # mid-flush must not re-show claimed toasts
                    # after restart (attempted once; inbox keeps
                    # every notice).
                    self._persist_queue_locked()
                    if self.queue_path is not None \
                            and self._queue_dirty \
                            and (entries or overflow) \
                            and self._durable_resurrection_risk(
                                entries, overflow):
                        # The claim never landed (disk full /
                        # permission / linked queue) and a
                        # durable copy stands: sending now
                        # leaves the on-disk queue intact,
                        # so a restart re-shows every toast
                        # just shown. Stay held instead; the
                        # next flush retries the claim.
                        # Never-persisted entries have no
                        # durable copy to resurrect, so the
                        # in-memory queue flushes exactly
                        # once below.
                        self._deferred = entries
                        self._deferred_overflow = overflow
                        self._deferred_overflow_keys = \
                            overflow_keys
                        self._deferred_overflow_saturated = \
                            overflow_saturated
                        return [self._finish(ToastResult(
                            "deferred",
                            "held toasts could not be "
                            "claimed durably and stay held "
                            "for resume, notices kept in "
                            "panel inbox"
                            + (f"; {self.persistence_error}"
                               if self.persistence_error
                               else "")))]
            except Exception as exc:  # noqa: BLE001
                # Another instance is mid-cycle: claiming
                # without the lock could double-show. The
                # queue stands held for the next flush.
                self._note_queue_lock_failure(exc)
                return [self._finish(ToastResult(
                    "deferred",
                    "held toasts are being updated by "
                    "another JARVIS instance; still held "
                    "for resume, notices kept in panel "
                    "inbox"
                    + (f"; {self.persistence_error}"
                       if self.persistence_error
                       else "")))]
        if not entries and not overflow:
            return []
        results = []
        for index, (title, body) in enumerate(entries):
            # Pause/kill/toggle can re-trip mid-flush:
            # unattempted entries go back to the front,
            # unshown, rather than surfacing behind a fresh
            # pause or a toggle the user just turned off
            # (prod12-a: the toggle was only checked before
            # the claim, so the rest of the queue still
            # surfaced after the user refused toasts).
            if not self._enabled():
                self._requeue_claimed(
                    entries[index:], overflow,
                    overflow_keys, overflow_saturated)
                results.append(self._finish(ToastResult(
                    "disabled",
                    "OS toast toggle off or unreadable; "
                    "remaining held toasts stay held for "
                    "the durable drop, notices kept in "
                    "panel inbox")))
                return results
            reason = self._hold_reason()
            if reason is not None:
                self._requeue_claimed(
                    entries[index:], overflow,
                    overflow_keys, overflow_saturated)
                results.append(self._finish(ToastResult(
                    "deferred",
                    f"{reason}; remaining held toast(s) "
                    "re-queued for resume")))
                return results
            result = self._send_now(title, body)
            if result.status in ("disabled", "deferred"):
                # Toggle/pause re-tripped while _send_now
                # read its governors: this entry was never
                # attempted, so it requeues with the rest
                # exactly once instead of surfacing.
                self._requeue_claimed(
                    entries[index:], overflow,
                    overflow_keys, overflow_saturated)
                results.append(result)
                return results
            results.append(result)
        if overflow:
            # The coalesced summary is a toast like any
            # other: a pause/toggle landing during the
            # last entry must hold it too (prod12-a: it
            # surfaced behind the fresh pause).
            if not self._enabled():
                self._requeue_claimed(
                    [], overflow, overflow_keys,
                    overflow_saturated)
                results.append(self._finish(ToastResult(
                    "disabled",
                    "OS toast toggle off or unreadable; "
                    "held-toast summary stays held for "
                    "the durable drop, notices kept in "
                    "panel inbox")))
                return results
            reason = self._hold_reason()
            if reason is not None:
                self._requeue_claimed(
                    [], overflow, overflow_keys,
                    overflow_saturated)
                results.append(self._finish(ToastResult(
                    "deferred",
                    f"{reason}; held-toast summary "
                    "re-queued for resume")))
                return results
            result = self._send_now(
                "More JARVIS notices",
                (f"at least {overflow} more notice(s) "
                 if overflow_saturated else
                 f"{overflow} more notice(s) ")
                + "were held while paused/quiet; "
                "see the panel inbox")
            if result.status in ("disabled", "deferred"):
                self._requeue_claimed(
                    [], overflow, overflow_keys,
                    overflow_saturated)
            results.append(result)
        return results

    def _requeue_claimed(self, remaining, overflow,
                         overflow_keys=(),
                         overflow_saturated=False) -> None:
        """Put claimed-but-unattempted toasts back at the
        front of the held queue, merging whatever a peer
        queued during the flush, and persist. Overflow
        beyond the cap coalesces into the summary count,
        never silently dropped."""
        def _merge():
            keys = set(self._deferred_overflow_keys)
            overlap = len(keys & set(overflow_keys))
            keys |= set(overflow_keys)
            merged = [entry for entry in remaining
                      if self._entry_key(entry) not in keys]
            for held in self._deferred:
                if held not in merged \
                        and self._entry_key(held) not in keys:
                    merged.append(held)
            excess_entries = merged[self.max_deferred:]
            self._deferred = merged[:self.max_deferred]
            excess = 0
            saturated = overflow_saturated or \
                self._deferred_overflow_saturated
            for entry in excess_entries:
                key = self._entry_key(entry)
                if key in keys:
                    continue
                if len(keys) < self._MAX_OVERFLOW_KEYS:
                    excess += 1
                    keys.add(key)
                else:
                    saturated = True
            self._deferred_overflow += \
                max(0, overflow - overlap) + excess
            if self._deferred_overflow \
                    > self._MAX_OVERFLOW_KEYS:
                self._deferred_overflow = \
                    self._MAX_OVERFLOW_KEYS
                saturated = True
            if len(keys) > self._MAX_OVERFLOW_KEYS:
                keys = set(sorted(keys)
                           [:self._MAX_OVERFLOW_KEYS])
                saturated = True
            self._deferred_overflow_keys = \
                keys if self._deferred_overflow else set()
            self._deferred_overflow_saturated = \
                saturated and bool(self._deferred_overflow)
        with self._lock:
            try:
                with self._queue_lock():
                    self._refresh_queue_locked()
                    _merge()
                    self._persist_queue_locked()
            except Exception as exc:  # noqa: BLE001
                _merge()
                self._note_queue_lock_failure(exc)

    def _send_now(self, clean_title: str,
                  clean_body: str, *,
                  urgent: bool = False) -> ToastResult:
        quiet_note = "presence unknown; OS Focus Assist " \
            "is the backstop" if self._quiet_unknown() else ""
        app_id = _DEFAULT_APP_ID
        if self.app_id_fn is not None:
            candidate = self._governor(self.app_id_fn)
            if isinstance(candidate, str) \
                    and candidate.strip() \
                    and len(candidate) <= 300 \
                    and candidate.strip() == _strip_spoof(
                        candidate.strip()) \
                    and not any(
                        ord(ch) < 0x20 or ord(ch) == 0x7F
                        for ch in candidate.strip()):
                # A corrupt/secret-shaped app id must not
                # become the identity a toast is sent under;
                # fall back to the documented PowerShell
                # route instead of impersonating/spoofing.
                from friday.secrets_text import contains_secret
                if not contains_secret(candidate.strip()):
                    app_id = candidate.strip()
        # Final governor verdict at send time (prod14-a):
        # the presence/app-id governor reads above are a
        # window where the user can toggle toasts off or
        # pause; checking only before them surfaced the
        # toast behind that refusal. Callers queue/requeue
        # on these statuses -- nothing was attempted yet.
        # Two full passes (prod15-a), read order reversed
        # (prod16-a): presence first, then kill/pause,
        # toggle last. The old order ended each pass on
        # the presence probe, so a toggle/pause landing
        # during the second pass's probe itself -- after
        # that pass's toggle/pause checks -- still
        # surfaced behind the refusal. Now every slower
        # probe is followed by the refusal governors in
        # the same pass, and the second pass catches a
        # flip during any read of the first. The only
        # window left is a flip during the final toggle
        # read itself or inside the backend call, where
        # submission is already the act being refused.
        for _pass in range(2):
            if not urgent:
                if self._presence_quiet():
                    return self._finish(ToastResult(
                        "deferred",
                        "quiet presence (fullscreen/meeting/"
                        "OS busy/presentation)"))
                reason = self._kill_paused_reason()
                if reason is not None:
                    return self._finish(ToastResult(
                        "deferred", reason))
            if not self._enabled():
                return self._finish(ToastResult(
                    "disabled",
                    "OS toast toggle off or unreadable; "
                    "notice kept in panel inbox"))
        if self.backend is None and self.platform != "win32":
            return self._finish(ToastResult(
                "unavailable",
                f"OS toast unavailable on {self.platform}; "
                "notice kept in panel inbox"))
        backend = self.backend or (
            lambda t, b, a: _windows_backend(
                t, b, a, self.timeout_s))
        try:
            result = backend(clean_title, clean_body, app_id)
        except Exception as exc:
            return self._finish(ToastResult(
                "failed",
                f"toast backend failed: {type(exc).__name__}"))
        if not (isinstance(result, tuple) and len(result) == 2
                and isinstance(result[0], bool)
                and isinstance(result[1], str)):
            return self._finish(ToastResult(
                "failed", "toast backend returned malformed "
                          "result; submission unproven"))
        ok, detail = result
        if not ok:
            return self._finish(ToastResult(
                "failed", detail or "toast backend failed"))
        # Success beside failure vocabulary is not success.
        lowered = detail.strip().lower()
        if not lowered or re.search(
                r"\b(?:error|failed|failure|unknown|partial|"
                r"unavailable|denied|timeout|skipped|refused|"
                r"blocked|nan|inf|infinity|"
                r"not[-_ ]?(?:sent|shown|submitted))\b",
                lowered):
            return self._finish(ToastResult(
                "failed",
                detail or "toast backend gave no evidence"))
        if quiet_note:
            detail = f"{detail}; {quiet_note}"
        return self._finish(ToastResult("submitted", detail))


__all__ = ["ToastLane", "ToastResult",
           "build_powershell_script"]
