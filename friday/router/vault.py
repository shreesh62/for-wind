"""Panel paste-key flow + test probe (slice 6).

The user pastes a provider key once in Settings. It goes straight
to the credential broker -> OS keychain (Windows Credential
Manager/DPAPI via keyring). The router only ever holds an opaque
handle. The key value is:

- never returned by any API here (status is saved/tested/green/red),
- never logged, never in profile.toml, registry, prompts, memory
  or exports,
- never visible to the LLM (the brain sees provider+model names),
- injected only inside the broker sink while building the auth
  header for that provider's own endpoint.

Governance is a broad toggle (default ``system_control``): thinking
providers are part of system operation; turning that toggle off
stops cloud key use. Local providers need no key.

Test probe (the green/red dot): format hint -> models list ->
1-token chat on the role winner -> tool-call check -> latency
sample. Plain-English result: working / key rejected / account
not verified yet / model retired (lifecycle will switch) /
rate limited / unreachable. A listed model is not proof of access
(NVIDIA lists models a key cannot call), so the probe makes a real
tiny call. Probes use synthetic public prompts only.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from friday.profile.credentials import CredentialBroker, CredentialHandle
from friday.router.adapter import OpenAIAdapter, Transport, redact
from friday.router.providers import (ProviderRegistry, Role,
                                     is_free_model_id,
                                     model_id_is_groq)


from friday.verdict import FAILURE_STATUSES as _FAILURE_STATUSES  # noqa: F401  re-exported
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set  # noqa: F401  re-exported
from friday.verdict import record_failure as _record_failure
from friday.verdict import is_finite_number as _is_finite_number


logger = logging.getLogger(__name__)


class KeyInputError(ValueError):
    """User-fixable key paste problem.  The message is written
    for the panel and never contains the submitted value, so
    routes may surface it verbatim (unlike broker errors)."""

SERVICE_PREFIX = "provider:"
USERNAME = "api_key"
DEFAULT_TOGGLE = "system_control"

_PROBE_TOOL = [{
    "type": "function",
    "function": {
        "name": "ping",
        "description": "Reply with a ping.",
        "parameters": {"type": "object",
                       "properties": {"ok": {"type": "boolean"}},
                       "required": ["ok"]},
    },
}]


@dataclass
class KeyStatus:
    provider: str
    saved: bool = False
    # no_key|saved|green|red|local|local_absent|unknown|not_ready
    state: str = "no_key"
    detail: str = ""
    code: str = ""            # typed not-ready reason, if any
    checked_at: float = 0.0
    latency_s: Optional[float] = None
    models_seen: int = 0
    # Catalogue completeness for models_seen: when True the
    # count is a lower bound from a partial/malformed
    # catalogue, never the exact total (audit-probe23).
    models_incomplete: bool = False
    models_pages: int = 0
    catalogue_reason: str = ""
    tool_call_ok: Optional[bool] = None
    format_warning: str = ""

    def __repr__(self) -> str:
        # Detail/format warning may carry provider text; a
        # repr in a log shows only typed state.
        return (f"KeyStatus(provider={redact(str(self.provider))[:128]!r}, "
                f"saved={self.saved is True!r}, "
                f"state={self.state!r}, code={self.code!r})")

    def to_dict(self) -> dict:
        # Deliberately no value, no masked tail: "Saved" is
        # enough. Corrupt fields sanitise, never echo.
        def _count(value):
            return value if isinstance(value, int) \
                and not isinstance(value, bool) \
                and 0 <= value <= 10 ** 7 else 0
        def _text(value, cap=500):
            return redact(value[:20000])[:cap] \
                if isinstance(value, str) else ""
        checked = self.checked_at
        latency = self.latency_s
        state = self.state if self.state in (
            "no_key", "saved", "green", "red", "local",
            "local_absent", "unknown", "not_ready") else "unknown"
        if state == "green" and self.saved is not True:
            # Green is a proven key; without a saved key it is
            # a contradictory claim, not availability.
            state = "unknown"
        return {"provider": _text(self.provider, 128),
                "saved": self.saved is True,
                "state": state,
                "detail": _text(self.detail),
                "code": _text(self.code, 64),
                "checked_at": float(checked)
                if _is_finite_number(checked)
                and 0 <= float(checked) <= 4102444800 else 0.0,
                "latency_s": float(latency)
                if _is_finite_number(latency)
                and 0 <= float(latency) <= 3600 else None,
                "models_seen": _count(self.models_seen),
                "models_incomplete":
                self.models_incomplete is True,
                "models_pages": _count(self.models_pages),
                "catalogue_reason": _text(
                    self.catalogue_reason, 128),
                "tool_call_ok": self.tool_call_ok
                if isinstance(self.tool_call_ok, bool) else None,
                "format_warning": _text(self.format_warning)}


class KeyVault:
    def __init__(self, registry: ProviderRegistry,
                 broker: CredentialBroker,
                 transport: Transport,
                 *, toggle: str = DEFAULT_TOGGLE,
                 state_path=None) -> None:
        self.registry = registry
        self.broker = broker
        self.transport = transport
        self.toggle = toggle
        self.state_path = Path(state_path) if state_path else None
        self._lock = threading.RLock()
        self._handles: Dict[str, CredentialHandle] = {}
        self._status: Dict[str, KeyStatus] = {}
        # None/absent = unknown (assume), False = probed absent.
        self.local_present: Dict[str, bool] = {}
        self.last_error: str = ""
        # Cross-process merge state (prod7-a): baseline rows
        # last loaded/persisted, plus disk rows for keys
        # this instance cannot attach (held, never dropped
        # by an unrelated persist).
        self._status_baseline: Dict[str, dict] = {}
        self._held_rows: Dict[str, dict] = {}
        self._status_sig = None
        # Providers whose persisted row this instance
        # explicitly cleared (key replaced/deleted/tested)
        # since the baseline: a green row appearing from
        # another instance in the meantime must not
        # resurrect onto the new/absent key.
        self._cleared_pids = set()
        for spec in registry.all():
            if not spec.needs_key:
                self._status[spec.id] = KeyStatus(
                    spec.id, saved=False, state="local",
                    detail="local model, no key needed")
            else:
                # Restart re-attach: keychain value + index handle
                # survive, in-memory _handles does not. Without this
                # a saved key reports no_key after every restart
                # (PC verify 2026-12-20). Presence never returns
                # the value; unavailable keychain stays no_key with
                # an honest detail instead of crashing boot.
                try:
                    # Index may be missing/corrupt while the
                    # keychain value survives: re-attach from the
                    # scoped keychain entry itself.
                    handle = broker.reattach_if_present(
                        SERVICE_PREFIX + spec.id, USERNAME)
                    if handle is not None:
                        self._handles[spec.id] = handle
                        self._status[spec.id] = KeyStatus(
                            spec.id, saved=True, state="saved",
                            detail="saved in OS keychain")
                except Exception as exc:  # noqa: BLE001
                    # Unknown is not no_key: a saved key may
                    # exist behind a locked/unavailable keychain.
                    self.last_error = (
                        f"keychain check failed for {spec.id}: "
                        f"{type(exc).__name__}")
                    logger.warning("%s", self.last_error)
                    self._status[spec.id] = KeyStatus(
                        spec.id, saved=False, state="unknown",
                        detail="OS keychain unavailable "
                               f"({type(exc).__name__}); saved "
                               "state unknown")

        self._load_persisted()

    def _sig(self):
        if not self.state_path:
            return None
        from friday.atomic_io import file_signature
        return file_signature(self.state_path)

    def _parse_persisted(self):
        """Validated {pid: KeyStatus} green/red rows from
        disk. Raises on unreadable state; absent file is
        empty. Stale/future rows are ignored, never green."""
        try:
            from friday.bounded_io import read_text_capped
            data = json.loads(read_text_capped(
                self.state_path, 1024 * 1024))
        except FileNotFoundError:
            return {}
        out = {}
        for pid, row in (data or {}).items() \
                if isinstance(data, dict) else []:
            if not isinstance(pid, str) or not isinstance(row, dict):
                continue
            try:
                checked = float(row.get("checked_at") or 0)
                models_seen = int(row.get("models_seen") or 0)
                latency = row.get("latency_s")
                latency = (float(latency)
                           if latency is not None else None)
            except (TypeError, ValueError, OverflowError):
                continue
            # Future-dated green (clock skew / tampered file)
            # must not stay green forever; stale >7d ignored.
            if not _is_finite_number(checked) or checked <= 0 \
                    or checked > time.time() + 300 or \
                    time.time() - checked > 7*86400:
                continue
            if latency is not None and not (
                    _is_finite_number(latency)
                    and 0 <= latency < 3600):
                latency = None
            if row.get("state") in ("green", "red"):
                out[pid] = KeyStatus(
                    pid, saved=True, state=row["state"],
                    detail=redact(str(
                        row.get("detail") or ""))[:300],
                    checked_at=checked,
                    latency_s=latency,
                    models_seen=max(0, min(models_seen, 100000)),
                    models_incomplete=(
                        row.get("models_incomplete") is True),
                    models_pages=max(0, min(
                        row.get("models_pages")
                        if isinstance(row.get("models_pages"),
                                      int)
                        and not isinstance(
                            row.get("models_pages"), bool)
                        else 0, 1000)),
                    catalogue_reason=(
                        row.get("catalogue_reason")
                        if isinstance(
                            row.get("catalogue_reason"), str)
                        and len(row.get("catalogue_reason")) <= 64
                        and all(c.islower() or c.isdigit()
                                or c == "_"
                                for c in row.get(
                                    "catalogue_reason"))
                        else ""),
                    code=(row.get("code")
                          if row.get("code") in (
                              "incomplete_catalogue",
                              "malformed_catalogue") else ""),
                    tool_call_ok=(row.get("tool_call_ok")
                                  if isinstance(
                                      row.get("tool_call_ok"),
                                      bool) else None),
                    format_warning=redact(str(
                        row.get("format_warning")
                        or ""))[:200])
        return out

    def _our_rows(self) -> Dict[str, dict]:
        rows = {pid: dict(row)
                for pid, row in self._held_rows.items()}
        for pid, st in list(self._status.items()):
            if st.state in ("green", "red"):
                rows[pid] = st.to_dict()
            elif pid not in self._held_rows:
                rows.pop(pid, None)
        return rows

    def _adopt_rows(self, disk_statuses) -> Dict[str, dict]:
        """Three-way merge disk rows against the baseline.
        Disk changes win where we did not change the same
        provider; a deletion/clear on either side wins over
        a concurrent status change (a deleted or replaced
        key must never regain its old green); concurrent
        test results keep the later check, red on a tie."""
        disk = {pid: st.to_dict()
                for pid, st in disk_statuses.items()}
        ours = self._our_rows()
        base = self._status_baseline
        merged = {}
        for pid in set(base) | set(ours) | set(disk):
            our, their = ours.get(pid), disk.get(pid)
            if pid in self._cleared_pids and our is None:
                chosen = None
            elif our == base.get(pid):
                chosen = their
            elif their == base.get(pid):
                chosen = our
            elif our is None or their is None:
                chosen = None  # deleted/cleared beats changed
            else:
                def _rank(row):
                    return (row.get("checked_at") or 0,
                            row.get("state") == "red")
                chosen = max((our, their), key=_rank)
            if chosen is not None:
                merged[pid] = dict(chosen)
        for pid, row in merged.items():
            if disk.get(pid) == row and pid in disk_statuses \
                    and ours.get(pid) != row:
                # Adopt only with the key attached: a green
                # row for a key this instance cannot see is
                # held for the file, not claimed as ours.
                if pid in self._handles:
                    self._status[pid] = disk_statuses[pid]
                    self._held_rows.pop(pid, None)
                else:
                    try:
                        handle = self.broker.reattach_if_present(
                            SERVICE_PREFIX + pid, USERNAME)
                    except Exception:  # noqa: BLE001
                        handle = None
                    if handle is not None:
                        self._handles[pid] = handle
                        self._status[pid] = disk_statuses[pid]
                        self._held_rows.pop(pid, None)
                    else:
                        self._held_rows[pid] = dict(row)
            elif ours.get(pid) == row and pid in self._status \
                    and self._status[pid].state in ("green", "red"):
                self._held_rows.pop(pid, None)
        for pid in set(base) | set(ours):
            if pid not in merged and ours.get(pid) == base.get(pid):
                # Disk deleted/cleared it and we had not
                # changed it: adopt the deletion.
                self._held_rows.pop(pid, None)
                current = self._status.get(pid)
                if current is not None and current.state in (
                        "green", "red"):
                    self._status[pid] = KeyStatus(
                        pid, saved=pid in self._handles,
                        state="saved" if pid in self._handles
                        else "no_key",
                        detail="saved in OS keychain; run Test"
                        if pid in self._handles
                        else "no key saved yet")
        self._status_baseline = {
            pid: dict(row) for pid, row in disk.items()}
        return merged

    def _heal_state_file(self):
        """Quarantine a linked/wrong-type status file
        aside (prod30-a); dest or None. A symlink/
        hardlink imported a foreign profile's green/red
        rows and wedged every persist against the
        lock/writer refusal, so a fresh test result was
        lost on restart with boot silent; a FIFO/folder
        wedged the same way. Target/other name keeps
        its data; in-memory status stands. Must run
        before interprocess_lock(state_path).
        """
        if not self.state_path:
            return None
        from friday.atomic_io import (
            recover_linked_or_wrong_type_state_file)
        dest = recover_linked_or_wrong_type_state_file(
            self.state_path)
        if dest is not None:
            self.last_error = (
                "key status state was not a regular "
                f"file; quarantined to {dest.name} "
                "(contents preserved; a link's target "
                "is untouched) and restarted from "
                "in-memory status")
            logger.warning("%s", self.last_error)
            self._status_baseline = {}
            self._held_rows = {}
            self._status_sig = None
        return dest

    def _refresh_persisted(self) -> None:
        if not self.state_path:
            return
        if self._sig() == self._status_sig:
            return
        with self._lock:
            if self._sig() == self._status_sig:
                return
            try:
                if self._heal_state_file() is not None:
                    return
            except Exception as exc:  # noqa: BLE001
                self.last_error = (
                    "key status state is not a regular "
                    "file and could not be quarantined: "
                    f"{type(exc).__name__}")
                logger.warning("%s", self.last_error)
                self._status_sig = self._sig()
                return
            from friday.atomic_io import interprocess_lock
            with interprocess_lock(self.state_path):
                if self._sig() == self._status_sig:
                    return
                try:
                    disk = self._parse_persisted()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = (
                        "key status state unreadable: "
                        f"{type(exc).__name__}")
                    logger.warning("%s", self.last_error)
                    self._status_sig = self._sig()
                    return
                self._adopt_rows(disk)
                self._status_sig = self._sig()

    def _load_persisted(self) -> None:
        """Restore last test state (no secret) so setup stays
        green across restart; stale >7d or key gone is ignored."""
        if not self.state_path:
            return
        try:
            if self._heal_state_file() is not None:
                return
        except Exception as exc:  # noqa: BLE001
            self.last_error = (
                "key status state is not a regular "
                "file and could not be quarantined: "
                f"{type(exc).__name__}")
            logger.warning("%s", self.last_error)
            self._status_sig = self._sig()
            return
        try:
            disk = self._parse_persisted()
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"key status state unreadable: "
                               f"{type(exc).__name__}")
            logger.warning("%s", self.last_error)
            self._status_sig = self._sig()
            return
        # Boot filter preserved: only keys attached at boot
        # restore green/red; other rows are held so the
        # first persist does not erase another instance's
        # tested status, but they are not claimed here.
        for pid, status in disk.items():
            if pid in self._handles:
                self._status[pid] = status
            else:
                self._held_rows[pid] = status.to_dict()
        self._status_baseline = {
            pid: st.to_dict() for pid, st in disk.items()}
        self._status_sig = self._sig()

    def _persist(self) -> None:
        if not self.state_path:
            return
        try:
            from friday.atomic_io import ensure_state_dir
            _recovered = ensure_state_dir(
                self.state_path.parent)
            if _recovered:
                self.state_dir_recovered = _recovered
            from friday.atomic_io import (
                interprocess_lock, write_text_atomic)
            _healed = self._heal_state_file()
            # Serialised merge, never a stale whole-file
            # write (prod7-a): testing one provider in the
            # second instance erased the owner's green for
            # another, and a stale persist resurrected green
            # onto a deleted/replaced key.
            with self._lock, interprocess_lock(self.state_path):
                if _healed is not None:
                    data = self._our_rows()
                    write_text_atomic(
                        self.state_path, json.dumps(data))
                    self._status_baseline = {
                        pid: dict(row)
                        for pid, row in data.items()}
                    self._status_sig = self._sig()
                    self._cleared_pids = {
                        pid for pid in self._cleared_pids
                        if pid in data}
                    return
                try:
                    disk = self._parse_persisted()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = (
                        "key status state unreadable: "
                        f"{type(exc).__name__}")
                    logger.warning("%s", self.last_error)
                    disk = None
                if disk is None:
                    # Corrupt original preserved before
                    # replacement (prod10-a), or the
                    # persist refuses: overwriting the
                    # only copy destroyed the evidence
                    # and any recoverable green/red rows.
                    from friday.atomic_io import (
                        quarantine_copy)
                    kept = quarantine_copy(self.state_path)
                    if kept is None:
                        raise OSError(
                            "corrupt key status state "
                            "could not be quarantined; "
                            "refusing to overwrite it")
                    self.last_error = (
                        "key status state was corrupt; "
                        f"quarantined to {kept.name}")
                data = self._adopt_rows(disk) \
                    if disk is not None else self._our_rows()
                write_text_atomic(
                    self.state_path, json.dumps(data))
                self._status_baseline = {
                    pid: dict(row) for pid, row in data.items()}
                self._status_sig = self._sig()
                self._cleared_pids = {
                    pid for pid in self._cleared_pids
                    if pid in data}
        except Exception as exc:  # noqa: BLE001
            # Green/red state will not survive restart; that
            # is recorded, not silently presented as saved.
            self.last_error = (f"key status persist failed: "
                               f"{type(exc).__name__}")
            logger.warning("%s", self.last_error)

    # -- storage -------------------------------------------------------
    def store_key(self, provider_id: str, secret: str) -> KeyStatus:
        self._refresh_persisted()
        with self._lock:
            return self._store_key_locked(provider_id, secret)

    def _store_key_locked(self, provider_id: str, secret: str) -> KeyStatus:
        spec = self.registry.get(provider_id)
        if spec.needs_key is not True:
            raise KeyInputError(
                f"{provider_id} is local and needs no key")
        if not isinstance(secret, str):
            raise KeyInputError(
                "paste the key as text, then press Save")
        secret = secret.strip().strip("\"'").strip()
        if secret.lower().startswith("bearer "):
            secret = secret[7:].strip()
        if not secret:
            raise KeyInputError(
                "paste a key first: the box was empty")
        from friday.placeholder_keys import is_placeholder_key
        if is_placeholder_key(secret):
            raise KeyInputError(
                "that looks like the example placeholder from "
                "a guide, not a real key. Create a free key on "
                "the provider site, paste that, then press Test")
        if len(secret) > 512 or any(
                c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f
                for c in secret):
            raise KeyInputError(
                "that does not look like one key (it has "
                "spaces or is very long). Copy only the key "
                "itself, with nothing before or after it")
        # A key for a different provider must never be sent to
        # this provider's endpoint by Test: refuse known
        # prefixes belonging elsewhere (Groq included, which
        # is not a JARVIS provider at all).
        if secret.lower().startswith("gsk_"):
            raise KeyInputError(
                "that is a Groq key; Groq is not used here. "
                "Paste a free NVIDIA (nvapi-) or OpenRouter "
                "(sk-or-) key instead")
        for other in self.registry.all():
            hint = getattr(other, "key_hint", "") or ""
            if other.id != provider_id and hint and \
                    secret.lower().startswith(hint.lower()):
                raise KeyInputError(
                    f"that key starts with {hint!r}, so it "
                    f"belongs to {other.name}, not {spec.name}. "
                    "Paste it in that provider's box instead; "
                    "nothing was saved or sent")
        handle = self.broker.store(
            SERVICE_PREFIX + provider_id, USERNAME, secret)
        if not handle:
            # No handle = nothing was stored; never report saved.
            self._handles.pop(provider_id, None)
            status = KeyStatus(
                provider_id, saved=False, state="unknown",
                detail="key storage did not confirm; "
                       "nothing was saved")
            self._status[provider_id] = status
            return status
        self._handles[provider_id] = handle
        status = KeyStatus(provider_id, saved=True, state="saved",
                           detail="saved to OS keychain; run Test")
        if spec.key_hint and not secret.startswith(spec.key_hint):
            status.format_warning = (
                f"key does not start with {spec.key_hint!r} as "
                "expected for this provider; saved anyway, Test "
                "will tell")
        self._status[provider_id] = status
        self._held_rows.pop(provider_id, None)
        self._cleared_pids.add(provider_id)
        # A replaced key is untested: clear any persisted
        # green/red from the previous key, or a restart would
        # resurrect it onto this key and setup would lie.
        self._persist()
        # Saved is not ready: overlay any config refusal
        # (e.g. Cloudflare key, no account id yet).
        return self.status(provider_id)

    def attach_existing(self, provider_id: str) -> bool:
        self._refresh_persisted()
        with self._lock:
            return self._attach_existing_locked(provider_id)

    def _attach_existing_locked(self, provider_id: str) -> bool:
        """Re-attach to a keychain entry from a previous session
        without reading its value. No entry -> no phantom saved
        state; returns whether a key is actually present."""
        spec = self.registry.get(provider_id)
        if spec.needs_key is not True:
            return False  # local/keyless: no keychain entry
        handle = self.broker.reattach_if_present(
            SERVICE_PREFIX + provider_id, USERNAME)
        if not handle:
            self._handles.pop(provider_id, None)
            self._status[provider_id] = KeyStatus(
                provider_id, saved=False, state="no_key",
                detail="no key in OS keychain yet")
            self._persist()
            return False
        self._handles[provider_id] = handle
        self._status[provider_id] = KeyStatus(
            provider_id, saved=True, state="saved",
            detail="saved in OS keychain")
        return True

    def delete_key(self, provider_id: str) -> bool:
        self._refresh_persisted()
        with self._lock:
            return self._delete_key_locked(provider_id)

    def _delete_key_locked(self, provider_id: str) -> bool:
        self.registry.get(provider_id)  # unknown provider -> KeyError
        handle = self._handles.get(provider_id)
        if handle is None:
            handle = self.broker.handle_for(
                SERVICE_PREFIX + provider_id, USERNAME)
        if handle is None:
            # Nothing to delete is not a fabricated deletion.
            return False
        delete_error = ""
        try:
            ok = self.broker.delete(handle)
        except Exception as exc:  # noqa: BLE001
            ok = False
            delete_error = f"{type(exc).__name__}"
        ok = ok is True
        if ok:
            self._handles.pop(provider_id, None)
            self._status[provider_id] = KeyStatus(provider_id)
            self._held_rows.pop(provider_id, None)
            self._cleared_pids.add(provider_id)
            self._persist()
        else:
            # Delete did not take: keep handle + say the key
            # may still be live instead of reporting no_key.
            self._handles[provider_id] = handle
            self.last_error = (f"key delete failed for "
                               f"{provider_id}"
                               + (f" ({delete_error})"
                                  if delete_error else "")
                               + "; key may remain")
            logger.warning("%s", self.last_error)
            self._status[provider_id] = KeyStatus(
                provider_id, saved=True, state="unknown",
                detail="delete failed; key may still be in "
                       "the OS keychain")
        return ok

    def set_local_present(self, provider_id: str,
                          present: bool) -> None:
        with self._lock:
            self._set_local_present_locked(provider_id, present)

    def _set_local_present_locked(self, provider_id: str,
                                  present: bool) -> None:
        # Only a local/keyless provider has a presence state:
        # writing one onto a keyed/unknown provider would
        # overwrite its saved-key status with local theatre.
        try:
            spec = self.registry.get(provider_id)
        except Exception:
            return
        if not (provider_id.startswith("local-")
                or spec.needs_key is False):
            return
        if present is True:
            self.local_present[provider_id] = True
            self._status[provider_id] = KeyStatus(
                provider_id, state="local",
                detail="local model detected")
        elif present is False or present == 0 \
                and isinstance(present, int) \
                or isinstance(present, str) and present.strip(
                ).lower() in ("false", "no", "off", "0"):
            self.local_present[provider_id] = False
            self._status[provider_id] = KeyStatus(
                provider_id, state="local_absent",
                detail="local model server not detected; start "
                       "llama.cpp/Ollama")
        else:
            # Corrupt presence is unknown, not absent and
            # never detected.
            self.local_present[provider_id] = None
            self._status[provider_id] = KeyStatus(
                provider_id, state="unknown",
                detail="local model presence unknown")

    def _config_error(self, provider_id: str):
        check = getattr(self.registry, "config_error", None)
        if not callable(check):
            return None
        try:
            return check(provider_id)
        except Exception as exc:
            # Unknown config is not ready config: fail closed
            # with a typed not-ready error.
            from friday.router.providers import ProviderConfigError
            return ProviderConfigError(
                "config_check_failed",
                "provider configuration could not be verified "
                f"({type(exc).__name__}); not ready",
                provider_id=provider_id)

    def has_key(self, provider_id: str) -> bool:
        """Keyed-ready, not merely key-saved: a provider whose
        endpoint template is unresolved (e.g. Cloudflare key
        without a valid account id) is not routable, so it
        must not count as keyed anywhere this is asked."""
        spec = self.registry.get(provider_id)
        if self._config_error(provider_id) is not None:
            return False
        return self._has_key_ready(spec, provider_id)

    def has_key_checked(self, provider_id: str,
                        config_error) -> bool:
        """has_key with the caller's per-decision config
        verdict (registry.gate) instead of re-resolving the
        endpoint URL a third time in one routing decision.
        A non-None config_error is not ready, exactly as
        has_key's own check; the key/presence verdicts are
        the same code path."""
        spec = self.registry.get(provider_id)
        if config_error is not None:
            return False
        return self._has_key_ready(spec, provider_id)

    def _has_key_ready(self, spec, provider_id: str) -> bool:
        if spec.needs_key is False:
            presence = self.local_present.get(provider_id)
            return presence is None or presence is True
        if spec.needs_key is not True:
            return False  # corrupt needs_key is not keyless
        return provider_id in self._handles

    def status(self, provider_id: str) -> KeyStatus:
        self.registry.get(provider_id)  # validate
        self._refresh_persisted()
        return self._status_row(provider_id)

    def statuses(self) -> List[dict]:
        return [self.status(p.id).to_dict()
                for p in self.registry.all()]

    def statuses_by_id(self) -> Dict[str, KeyStatus]:
        """Every provider's status with one persisted-state
        refresh (run50-fix-a): providers_view asked status()
        per provider, and each call stat'ed the state file
        to check for a cross-process change -- a dozen-plus
        stats per operator command, each a real filesystem
        round trip on Windows.  One refresh at the head of
        the view adopts the same external change the first
        per-provider call would have; the rest read the
        refreshed in-memory rows.  Config-error shaping is
        status()'s own, applied per provider below via the
        same code path with the refresh already done."""
        self._refresh_persisted()
        out = {}
        for spec in self.registry.all():
            # status() re-checks the sig (one stat) -- call
            # the row logic directly instead by temporarily
            # trusting the refresh just performed: the sig
            # cannot have changed in a way this view must
            # adopt mid-iteration, exactly as a single
            # status() call snapshots one moment.
            out[spec.id] = self._status_row(spec.id)
        return out

    def _status_row(self, provider_id: str) -> KeyStatus:
        self.registry.get(provider_id)  # validate
        with self._lock:
            stored = self._status.get(provider_id,
                                      KeyStatus(provider_id))
            # Callers must not mutate vault state through the
            # returned status (saved/state are routing inputs).
            from dataclasses import replace as _copy
            status = _copy(stored)
        error = self._config_error(provider_id)
        if error is not None and status.state != "no_key":
            # Saved/green/local must not outlive the config
            # that made it usable (account id removed or
            # corrupted after a green test).  Saved stays
            # truthful; readiness does not.
            from dataclasses import replace as _replace
            return _replace(status, state="not_ready",
                            detail=str(error), code=error.code)
        if error is None and status.state == "not_ready":
            # Config was fixed live (account id set): the
            # saved key is testable again, not stuck red.
            from dataclasses import replace as _replace
            return _replace(
                status,
                state="saved" if status.saved else "no_key",
                detail="saved in OS keychain; run Test"
                if status.saved else "no key saved yet",
                code="")
        return status

    # -- header injection (the only place a value is touched) ---------
    def headers_fn(self, provider_id: str) -> Callable[[], Dict[str, str]]:
        spec = self.registry.get(provider_id)

        def build() -> Dict[str, str]:
            if spec.needs_key is not True \
                    or spec.auth == "none-local":
                return {}
            handle = self._handles.get(provider_id)
            if handle is None:
                # Catalogue GETs carry no payload and may run
                # unkeyed; payload calls enforce auth in the
                # adapter (see _headers require_auth).
                return {}
            headers: Dict[str, str] = {}

            def sink(secret: str) -> None:
                if spec.auth == "x-api-key":
                    headers["x-api-key"] = secret
                elif spec.auth == "query":
                    # Defensive: legacy specs normalise to
                    # x-api-key; a key never enters a URL.
                    headers["x-api-key"] = secret
                else:
                    headers["Authorization"] = f"Bearer {secret}"

            allowed = self.broker.inject(handle, toggle=self.toggle,
                                         sink=sink, approved=True)
            if allowed is not True:
                return {}
            return headers

        return build

    def cloud_allowed(self, provider_id: str) -> bool:
        spec = self.registry.get(provider_id)
        if spec.needs_key is False:
            return True
        if spec.needs_key is not True:
            return False  # corrupt needs_key: unknown, not local
        # system_control toggle governs cloud key use AND payload.
        # Exact True only.
        try:
            return self.broker._profile.is_enabled(
                self.toggle) is True
        except Exception:
            return False

    def adapter(self, provider_id: str) -> OpenAIAdapter:
        spec = self.registry.get(provider_id)
        transport = self.transport
        stream_transport = None
        if spec.needs_key is True \
                and not self.cloud_allowed(provider_id):
            def transport(method, url, headers, payload, timeout_s,
                          _pid=provider_id):
                from friday.router.adapter import TransportResponse
                return TransportResponse(
                    status=0, headers={}, body=None,
                    text="cloud disabled by toggle: payload not sent",
                    latency_s=0.0)

            def stream_transport(url, headers, payload, timeout_s):
                # Streaming previously bypassed the disabled
                # transport entirely and sent payload+key via
                # the real urllib stream.
                from friday.router.adapter import StreamError
                raise StreamError(
                    "cloud disabled by toggle: payload not sent",
                    status=0)
                yield  # pragma: no cover - generator marker
        return OpenAIAdapter(
            spec, self.registry.base_url(provider_id), transport,
            self.headers_fn(provider_id),
            stream_transport=stream_transport)

    # -- test probe ------------------------------------------------------
    def test_key(self, provider_id: str,
                 *, now: Optional[float] = None) -> KeyStatus:
        spec = self.registry.get(provider_id)
        if isinstance(now, bool) or not isinstance(now, (int, float)) \
                or not _is_finite_number(now) or now < 0:
            now = time.time()
        if spec.needs_key is not True:
            # State stays "local" (keyless), but the detail
            # must not claim a chat model where only an
            # embedding model was detected, or any model
            # where the probe has not run / found nothing.
            from friday.router.providers import (
                spec_has_chat_model, spec_has_embedding_model)
            present = self.local_present.get(provider_id)
            if present is True and spec_has_chat_model(spec):
                detail = ("local chat model detected, "
                          "no key needed")
            elif present is True and \
                    spec_has_embedding_model(spec):
                detail = ("local embedding model detected; "
                          "it does not answer chat questions, "
                          "no key needed")
            elif present is True:
                detail = ("local model detected, but no chat "
                          "model is registered; no key needed")
            elif present is False or present == 0 \
                and isinstance(present, int) \
                or isinstance(present, str) and present.strip(
                ).lower() in ("false", "no", "off", "0"):
                detail = ("local model server not detected; "
                          "start llama.cpp/Ollama, no key "
                          "needed once detected")
            else:
                detail = ("local model not probed yet; no key "
                          "needed if a chat model is detected")
            status = KeyStatus(provider_id, state="local",
                               detail=detail,
                               checked_at=now)
            self._status[provider_id] = status
            return status
        self._refresh_persisted()
        if provider_id not in self._handles:
            status = KeyStatus(provider_id, state="no_key",
                               detail="no key saved yet",
                               checked_at=now)
            self._status[provider_id] = status
            return status
        status = KeyStatus(provider_id, saved=True, checked_at=now)
        previous = self._status.get(provider_id)
        if previous:
            status.format_warning = previous.format_warning
        config_error = self._config_error(provider_id)
        if config_error is not None:
            # Never probe an unresolved template URL: typed
            # not-ready, key not sent anywhere.
            status.code = config_error.code
            return self._finish(status, "not_ready",
                                str(config_error))
        if not self.cloud_allowed(provider_id):
            # adapter() would swap in a status-0 transport, which
            # read as "provider unreachable" and sent setup
            # diagnosis chasing the network instead of the toggle.
            return self._finish(
                status, "red",
                "cloud key use is off (system_control toggle); "
                "turn it on, then press Test again. The key was "
                "not sent anywhere.")
        adapter = self.adapter(provider_id)

        started = time.monotonic()
        # Paginated catalogue (audit-probe23, reusing the
        # pagination22 machinery): bounded pages/rows/deadline,
        # next-links followed only to the exact catalogue
        # endpoint on the exact origin, so the auth header is
        # never redirected. A complete fetch makes models_seen
        # exact and seed presence is checked across every page;
        # an incomplete fetch reports models_seen as a typed
        # lower bound and the chat probe below is still the key
        # verdict. The probe never touches lifecycle/catalogue
        # snapshots, so a partial catalogue can mark nothing
        # removed or unavailable here.
        fetched = fetch_catalogue_snapshot(adapter)
        ids = [m for m in fetched.get("ids") or []
               if isinstance(m, str)]
        status.models_seen = len(ids)
        pages = fetched.get("pages")
        status.models_pages = pages if isinstance(pages, int) \
            and not isinstance(pages, bool) and pages > 0 else 0
        reason = fetched.get("reason")
        status.catalogue_reason = reason \
            if isinstance(reason, str) else ""
        if fetched.get("kind") == "failed":
            http_status = fetched.get("status")
            if http_status in (401, 403):
                return self._finish(
                    status, "red",
                    "the provider rejected this key. Check you "
                    "pasted the whole key for this provider, and "
                    "that the account is verified, then press "
                    "Test again")
            if http_status == 429:
                return self._finish(
                    status, "red",
                    "rate limited right now; key may be "
                    "fine, try again shortly")
            if http_status == 0:
                return self._finish(
                    status, "red",
                    "provider unreachable (offline or "
                    "endpoint down)")
            return self._finish(
                status, "red",
                f"models list failed (HTTP {http_status})")
        if fetched.get("kind") == "malformed" or (
                fetched.get("kind") == "incomplete"
                and status.catalogue_reason == "malformed_page"):
            # A malformed/empty catalogue page (first or
            # later) is a typed failure, never green via a
            # seed fallback: the provider answered 200 with
            # something that is not a readable catalogue, so
            # the key is not proven. No chat probe is spent
            # on it. (Readable-but-incomplete catalogues
            # below are different: chat proof can still green
            # them with the count as a lower bound.)
            status.models_incomplete = True
            status.code = "malformed_catalogue"
            return self._finish(
                status, "red",
                "models list was malformed or empty, so the "
                "key is not proven working; press Test again, "
                "and check the provider status if it repeats")
        if not fetched.get("ok"):
            status.models_incomplete = True
            status.code = "incomplete_catalogue"

        candidates = _probe_models(spec, ids)
        if not candidates:
            return self._finish(status, "red",
                                "no usable model in catalogue yet")
        # One model can be listed yet not entitled/served to this
        # key (PC verify 2026-12-20: NVIDIA 403, OpenRouter 404 on
        # first probe). Try up to 3 seed models before declaring
        # the key red; stop on success/rate-limit.
        winner, chat = candidates[0], None
        for winner in candidates[:3]:
            chat = adapter.chat(
                winner,
                [{"role": "user", "content": "Reply with: ok"}],
                role=Role.CLASSIFIER, max_tokens=8, timeout_s=15.0)
            # Timeout/degraded/404/403 on one model is not proof
            # the key is bad: try the next seed. Rate limit stops
            # (quota is provider-wide; more calls only burn it).
            # A data-policy 404 is per-model on OpenRouter free
            # (some endpoints refuse data_collection=deny, some
            # serve), so keep probing seeds -- but never retry
            # without the deny filter.
            if chat.ok is True or chat.status in (401, 403, 429):
                # 401/403 is about the key/account, not the
                # model: more seeds only burn quota and the
                # last model's error would mask the real one.
                break
        status.latency_s = round(time.monotonic() - started, 3)
        if chat.status in (401, 403):
            return self._finish(
                status, "red",
                "the provider rejected this key on a real "
                "call. The account may not be verified yet, "
                "or the key was copied incompletely; check "
                "both, then press Test again")
        if chat.status == 404:
            detail = chat.detail.lower() \
                if isinstance(chat.detail, str) else ""
            if "data policy" in detail or \
                    "data_collection" in detail:
                return self._finish(
                    status, "red",
                    "key saved and catalogue verified, but the "
                    "free endpoints refuse data_collection=deny "
                    "(privacy kept, not weakened). This provider "
                    "alone cannot answer reliably; add a free "
                    "NVIDIA key or a local model.")
            return self._finish(
                status, "red",
                "models listed but not served to this key yet; "
                "lifecycle will keep checking other free models")
        if chat.status == 410:
            return self._finish(
                status, "red",
                "probe models retired by provider; lifecycle "
                "will switch to a successor")
        if chat.status == 429:
            return self._finish(status, "red",
                                "rate limited; key works, quota "
                                "window is full")
        if chat.status == 0:
            return self._finish(
                status, "red",
                "provider unreachable or probe timed out on "
                "every seed model; key may be fine, retry later")
        if chat.ok is not True:
            detail = chat.detail.lower() \
                if isinstance(chat.detail, str) else ""
            if "degraded" in detail:
                return self._finish(
                    status, "red",
                    "provider models degraded right now; key "
                    "may be fine, routing will fall back and "
                    "lifecycle will re-probe")
            return self._finish(
                status, "red",
                redact(f"chat probe failed (HTTP {chat.status}): "
                       f"{chat.detail}"))
        # Tool-call check: can it emit a valid tool call?
        # Skipped when daily quota is scarce (OpenRouter free
        # 50/day): a second probe call to prove tools is not
        # worth a user's answer quota.
        rpd = spec.quota.rpd
        if isinstance(rpd, int) and not isinstance(rpd, bool) \
                and 0 < rpd <= 50:
            roles = ", ".join(sorted({r.value for m in spec.models
                                      for r in m.roles}))
            return self._finish(
                status, "green",
                f"working; probe model {winner}; roles: {roles}"
                "; tool probe skipped to save daily quota")
        tool = adapter.chat(
            winner,
            [{"role": "user",
              "content": "Call ping with ok=true."}],
            role=Role.CLASSIFIER, tools=_PROBE_TOOL,
            tool_choice={"type": "function",
                         "function": {"name": "ping"}},
            max_tokens=64, timeout_s=15.0)
        status.tool_call_ok = bool(
            tool.ok is True
            and isinstance(tool.tool_calls, list) and tool.tool_calls
            and tool.tool_json_valid is True)
        roles = ", ".join(sorted({r.value for m in spec.models
                                  for r in m.roles}))
        return self._finish(
            status, "green",
            f"working; probe model {winner}; roles: {roles}"
            + ("" if status.tool_call_ok
               else "; tool calls not confirmed"))

    def _finish(self, status: KeyStatus, state: str,
                detail: str) -> KeyStatus:
        if status.models_incomplete \
                and status.code == "incomplete_catalogue" \
                and "lower bound" not in detail:
            # Green here is proven by the chat probe, not by
            # the catalogue: the count stays a lower bound in
            # copy as well as in the typed fields.
            detail += (
                "; catalogue incomplete"
                + (f" ({status.catalogue_reason})"
                   if status.catalogue_reason else "")
                + f"; at least {status.models_seen} models "
                  "seen (lower bound, not the full catalogue)")
        status.state = state
        status.detail = redact(detail)
        with self._lock:
            self._status[status.provider] = status
            self._held_rows.pop(status.provider, None)
            if status.state not in ("green", "red"):
                self._cleared_pids.add(status.provider)
            self._persist()
        from dataclasses import replace as _copy
        return _copy(status)


# Catalogue parsing bounds (audit-catalog21): a catalogue body is
# untrusted provider output. Non-string/huge/duplicate ids and
# string-shaped "data" must never become phantom models, and an
# empty/malformed/huge body is unknown -- not "all removed".
# Pagination bounds (audit-pagination22): a partial catalogue is
# likewise unknown. Pages are followed only within hard page /
# row / time caps, and any doubt about completeness (truncation,
# cursor loop, mid-pagination failure, total mismatch) makes the
# poll incomplete instead of reading unseen models as removed.
_MAX_CATALOGUE_ROWS = 10000
_MAX_MODEL_ID_LEN = 256
_MAX_CATALOGUE_PAGES = 50
_MAX_CATALOGUE_CURSOR_LEN = 2048
_CATALOGUE_POLL_DEADLINE_S = 45.0
_CATALOGUE_PAGE_TIMEOUT_S = 10.0


def _clean_model_id(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > _MAX_MODEL_ID_LEN:
        return None
    if any(c <= " " or c == "\x7f" for c in text):
        return None
    return text


def _catalogue_rows(body: Any) -> Optional[List[Any]]:
    """Row list from a catalogue body, or None if the body is
    not a recognisable catalogue at all. An empty list is a
    recognisable shape here; callers that diff snapshots treat
    empty as unknown (see _catalogue_snapshot)."""
    if isinstance(body, list):
        return body
    if not isinstance(body, dict):
        return None
    # Truncated is a pagination signal (incomplete), handled
    # by _catalogue_page, not a malformed body.
    if _record_failure({
            k: v for k, v in body.items()
            if _canon(k) not in ("truncated", "is_truncated")}):
        return None
    found = [body[key] for key in ("data", "models", "result",
                                   "items")
             if isinstance(body.get(key), list)]
    if not found:
        return None
    nonempty = [rows for rows in found if rows]
    if len(nonempty) > 1 and any(
            rows != nonempty[0] for rows in nonempty[1:]):
        # Conflicting row lists: which one is the catalogue
        # is unknown, so neither is complete evidence.
        return None
    return nonempty[0] if nonempty else found[0]


def _row_model_id(row: Any) -> Optional[str]:
    if isinstance(row, str):
        return _clean_model_id(row)
    if isinstance(row, dict):
        found = {_clean_model_id(value)
                 for key, value in row.items()
                 if _canon(key) in ("id", "model_id", "modelid")}
        found.discard(None)
        # Conflicting identity fields: which model this row
        # prices is unknown, so neither id is evidence.
        return found.pop() if len(found) == 1 else None
    return None


def _model_ids(body: Any) -> List[str]:
    rows = _catalogue_rows(body)
    if rows is None:
        return []
    ids: List[str] = []
    seen = set()
    for row in rows[:_MAX_CATALOGUE_ROWS]:
        model_id = _row_model_id(row)
        if model_id is None or model_id in seen:
            continue
        seen.add(model_id)
        ids.append(model_id)
    return ids


def _price_value(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("free", "no charge", "included"):
            return 0.0
        # Currency/unit dressing ("$0.001", "0.001 USD",
        # "0.001/1k") is still a price, not unknown.
        import re as _re
        match = _re.search(
            r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?",
            text.replace(",", ""))
        if match is None:
            return None
        # Only dressing around the number may remain.
        rest = _re.sub(r"[\s$€£¥]|usd|eur|gbp|per|tokens?|"
                       r"requests?|/1k|/1m|/k|/m", "",
                       text[:match.start()] + text[match.end():])
        if rest:
            return None
        value = match.group(0)
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return price if _is_finite_number(price) else None


def _collect_prices(value: Any, depth: int = 0):
    """(prices, unknown) from any pricing shape: nested
    amount/value dicts, lists of rate rows, plain numbers.
    An unparseable leaf is unknown, never zero."""
    if depth > 4:
        return [], True
    if isinstance(value, dict):
        prices, unknown = [], False
        for item in list(value.values())[:64]:
            sub, sub_unknown = _collect_prices(item, depth + 1)
            prices.extend(sub)
            unknown = unknown or sub_unknown
        return prices, unknown or not prices
    if isinstance(value, (list, tuple)):
        prices, unknown = [], False
        for item in list(value)[:64]:
            sub, sub_unknown = _collect_prices(item, depth + 1)
            prices.extend(sub)
            unknown = unknown or sub_unknown
        return prices, unknown or not prices
    price = _price_value(value)
    return ([price], False) if price is not None else ([], True)


def _row_free_status(row: Any, model_id: str,
                     _depth: int = 0) -> Optional[bool]:
    """Tri-state free status: True known free, False known
    not-free, None unknown (no usable metadata).

    Known not-free wins over every free mark: any positive (or
    negative/variable) price, or an explicit free=False, means
    free -> paid must be detected even if the id still carries
    a :free suffix. Absent pricing is unknown, never lost."""
    flag_true = False
    flag_unknown = False
    if model_id_is_groq(model_id):
        return False
    if isinstance(row, dict):
        for key, value in list(row.items()):
            if _canon(key) in (
                    "provider", "owned_by", "owner",
                    "hosted_by", "vendor", "gateway",
                    "provider_id", "runtime", "served_via",
                    "routed_via", "relay", "processor",
                    "supplier", "reseller", "aggregator",
                    "hosting", "selected", "target",
                    "chosen", "carrier", "distributor",
                    "intermediary", "broker", "proxy",
                    "mirror", "node", "instance", "worker",
                    "runner", "compute", "agent", "delegate",
                    "dispatcher", "router", "bridge",
                    "pipeline", "conduit", "orchestrator",
                    "coordinator", "handler", "executor",
                    "steward", "custodian", "foreman",
                    "envoy", "liaison", "emissary",
                    "caretaker", "gatekeeper",
                    "concierge", "attendant", "usher",
                    "porter") \
                    or _canon(key).endswith(
                        ("_provider", "_engine")) \
                    or "provider" in _canon(key).split("_") \
                    or _canon(key).endswith("_name") and \
                    _canon(key)[:-5] in (
                        "provider", "vendor", "backend",
                        "gateway", "operator", "platform",
                        "served_by", "hosted_by",
                        "powered_by", "model", "carrier",
                        "proxy", "node", "worker", "compute",
                        "agent", "router", "bridge",
                        "pipeline", "handler", "executor",
                        "steward", "envoy", "custodian",
                        "concierge"):
                idents = [value]
                if isinstance(value, dict):
                    idents = [
                        item for inner, item in
                        list(value.items())[:32]
                        if _canon(inner) in (
                            "name", "id", "display_name",
                            "label", "title", "slug")]
                if any(isinstance(ident, str)
                       and "groq" in _canon(
                           ident).replace("_", "")
                       for ident in idents):
                    return False
            if _canon(key) in (
                    "context_length", "context",
                    "max_context_tokens", "max_context",
                    "context_window", "max_output_tokens",
                    "output_limit", "context_window_tokens",
                    "max_tokens", "token_limit",
                    "max_completion_tokens",
                    "completion_limit", "output_tokens",
                    "max_input_tokens", "input_limit",
                    "prompt_limit", "max_prompt_tokens",
                    "input_tokens"):
                # A zero/negative context window is a dead
                # row, however free the id claims to be.
                amount = _price_value(value)
                if amount is not None and amount <= 0:
                    return False
            # Dead/paid/gated facts nested under a meta
            # wrapper veto exactly like top-level ones.
            if _depth < 3 and _canon(key) in (
                    "meta", "metadata", "details", "info",
                    "attributes", "envelope", "payload",
                    "output", "completion", "trace",
                    "debug", "top_provider",
                    "architecture", "wrapper", "context",
                    "extra", "inner", "body", "record",
                    "event", "shell", "packet", "bundle",
                    "container", "layer", "module",
                    "component", "segment", "section",
                    "frame", "capsule", "parcel",
                    "pouch", "crate", "carton", "basket",
                    "hamper", "tray", "drawer") and isinstance(
                        value, dict) \
                    and _row_free_status(
                        value, "", _depth + 1) is False:
                return False
            if (_canon(key) in (
                    "requires_payment", "payment_required",
                    "paid_access", "is_premium", "premium",
                    "card_required", "requires_card",
                    "payment_method_required",
                    "requires_payment_method",
                    "billing_required", "deposit_required",
                    "requires_deposit", "requires_credits",
                    "topup_required", "prepaid_required")
                    or (_canon(key).startswith("requires_")
                        or _canon(key).endswith("_required"))
                    and any(w in _canon(key) for w in (
                        "wallet", "balance", "payment",
                        "card", "billing", "deposit",
                        "credit", "subscription", "topup",
                        "prepaid", "paid"))) and (
                    value is True or value == 1 and isinstance(
                        value, int) or isinstance(value, str)
                    and _canon(value) in (
                        "true", "yes", "on", "1")):
                return False
            if _canon(key) in ("credits_required",
                               "min_credits", "minimum_credits",
                               "min_balance", "minimum_balance",
                               "required_balance"):
                amount = _price_value(value)
                if amount is not None and amount > 0:
                    return False
            if _canon(key) in (
                    "deprecated_at", "sunset_at", "expires_at",
                    "expiry", "free_until", "valid_until",
                    "retired_at", "end_of_life_at",
                    "available_until", "support_ends_at",
                    "shutdown_at", "removed_at",
                    "free_trial_until", "trial_ends_at",
                    "access_until", "valid_to",
                    "support_end_at", "trial_until",
                    "deprecation_date", "sunset",
                    "sunset_date", "retirement_date",
                    "retired_date", "removal_date",
                    "end_of_life", "eol_date", "eol",
                    "deprecation", "discontinued_at",
                    "withdrawn_at", "obsolete_since",
                    "decommissioned_at", "terminated_at",
                    "revoked_at", "ended_at", "dead_since",
                    "gone_since", "killed_at",
                    "mothballed_at", "scrapped_at",
                    "shelved_at", "archived_at"):
                # A past expiry/sunset date is a dead lane,
                # however the id is spelled; a future one
                # is still a live free row. A deprecation
                # object carries the same date one level in.
                if isinstance(value, dict):
                    value = next(
                        (item for inner, item in
                         list(value.items())[:32]
                         if _canon(inner) in (
                             "date", "at", "deprecated_at",
                             "sunset", "sunset_at",
                             "effective_at", "effective")),
                        None)
                epoch = None
                if isinstance(value, (int, float)) and not \
                        isinstance(value, bool):
                    epoch = float(value)
                elif isinstance(value, str):
                    from datetime import datetime, timezone
                    try:
                        parsed = datetime.fromisoformat(
                            value.strip().replace(
                                "Z", "+00:00"))
                        if parsed.tzinfo is None:
                            parsed = parsed.replace(
                                tzinfo=timezone.utc)
                        epoch = parsed.timestamp()
                    except (ValueError, OverflowError,
                            OSError):
                        epoch = None
                if epoch is not None and epoch <= time.time():
                    return False
        for key, value in list(row.items()):
            if _canon(key) in ("paid", "is_paid"):
                if value is True or value == 1 and isinstance(
                        value, int) or isinstance(value, str) \
                        and _canon(value) in ("true", "yes", "on", "1"):
                    return False
                continue
            if _canon(key) not in ("free", "is_free",
                                   "free_tier", "is_free_tier"):
                continue
            if value is None:
                continue
            if value is False or value == 0 \
                    and isinstance(value, int) \
                    or isinstance(value, str) and value.strip(
                    ).lower() in ("false", "no", "off", "0"):
                return False
            if value is True or value == 1 \
                    and isinstance(value, int) \
                    or isinstance(value, str) and value.strip(
                    ).lower() in ("true", "yes", "on", "1"):
                flag_true = True
            else:
                # Corrupt free flag: unknown, and it must not
                # fall through to the :free suffix as proof.
                flag_unknown = True
        # Pricing under any of its catalogue names/shapes:
        # pricing{prompt:{amount}}, price: 0.01, cost{...},
        # pricing:[{...}], cost_per_request, billing{amount},
        # pricePerToken, charges{...} all carry the same fact.
        # Any price-bearing key name counts; an unparseable
        # value under one is unknown, never free proof.
        # An explicit paid tier/plan is not-free evidence even
        # beside a :free id.
        for key, value in list(row.items()):
            if _canon(key) in ("tier", "plan", "billing_tier",
                               "access", "availability",
                               "billing") \
                    and isinstance(value, str) \
                    and _canon(value) in (
                        "paid", "premium", "pro", "paid_tier",
                        "paid_only", "pro_only", "premium_only",
                        "subscription_only", "paid_access",
                        "metered", "pay_as_you_go",
                        "enterprise", "plus", "business",
                        "team", "max", "ultimate", "gold",
                        "platinum", "invite_only",
                        "restricted", "private", "waitlist",
                        "members_only", "subscribers_only",
                        "allowlist", "allow_list", "whitelist",
                        "closed_beta", "approved_only") \
                    or _canon(key) in (
                        "tier", "plan", "billing_tier",
                        "access", "availability", "billing") \
                    and isinstance(value, str) \
                    and _canon(value).endswith("_only"):
                return False
            # A dead row is not a free lane: deprecated /
            # retired / unavailable models must not be
            # selected however the id is spelled.
            if _canon(key) in ("deprecated", "is_deprecated",
                               "retired", "is_retired",
                               "discontinued",
                               "is_discontinued", "obsolete",
                               "is_obsolete", "withdrawn",
                               "is_withdrawn", "dead", "is_dead",
                               "gone", "is_gone", "killed",
                               "is_killed", "extinct",
                               "is_extinct", "scrapped",
                               "is_scrapped", "mothballed",
                               "is_mothballed", "shelved",
                               "is_shelved") and (
                    value is True or value == 1 and isinstance(
                        value, int) or isinstance(value, str)
                    and _canon(value) in (
                        "true", "yes", "on", "1")):
                return False
            if _canon(key) in ("available", "is_available",
                               "enabled", "is_enabled",
                               "active", "is_active",
                               "serving", "is_serving", "online",
                               "is_online", "reachable", "live",
                               "is_live", "operational",
                               "responding", "up",
                               "contactable", "pingable",
                               "discoverable", "visible",
                               "searchable") and (
                    value is False or value == 0 and isinstance(
                        value, int) or isinstance(value, str)
                    and _canon(value) in (
                        "false", "no", "off", "0")):
                return False
            if _canon(key) in ("status", "state",
                               "lifecycle", "availability",
                               "phase", "stage", "health",
                               "condition", "standing",
                               "vitality", "fitness",
                               "wellness", "robustness") \
                    and isinstance(value, str) \
                    and _canon(value) in (
                        "retired", "deprecated", "disabled",
                        "unavailable", "inactive", "removed",
                        "sunset", "eol", "end_of_life",
                        "archived", "hidden", "suspended",
                        "maintenance", "paused", "offline",
                        "blocked", "delisted", "closed",
                        "terminated", "revoked", "expired",
                        "denied", "shutdown", "ended",
                        "discontinued", "obsolete",
                        "defunct", "withdrawn",
                        "decommissioned", "dead", "gone",
                        "killed", "extinct", "unhealthy",
                        "mothballed", "shelved",
                        "scrapped", "sunsetted"):
                return False
            # A subscription gate is not a free lane, however
            # the id is spelled.
            if _canon(key) in ("subscription_required",
                               "requires_subscription",
                               "paid_only") and (
                    value is True or value == 1 and isinstance(
                        value, int) or isinstance(value, str)
                    and _canon(value) in (
                        "true", "yes", "on", "1")):
                return False

        def _price_key(key):
            canon = _canon(key)
            return canon in ("pricing", "price", "cost",
                             "costs", "rate", "rates", "billing",
                             "charges", "fee", "fees",
                             "tariff", "subscription",
                             "arrears", "dues", "overdraft",
                             "liability", "emi", "instalment",
                             "installment", "mortgage",
                             "penalty", "commission",
                             "royalty", "rent", "lease",
                             "deposit", "advance", "retainer",
                             "interest", "principal",
                             "dividend", "fine", "damages",
                             "compensation", "payout",
                             "wages", "salary", "bonus",
                             "stipend", "allowance",
                             "honorarium", "gratuity",
                             "severance", "pension",
                             "annuity", "deductible",
                             "copay", "downpayment") or any(
                part in canon for part in (
                    "cost_per", "price_per", "per_token",
                    "per_request", "rate_per", "per_1k",
                    "billing_",
                    "_billing", "charge_", "_price", "price_",
                    "_cost", "cost_", "usd_per", "per_1m",
                    "per_million"))
        price_values = [v for k, v in row.items()
                        if _price_key(k) and v is not None]
        # Pricing nested one container down (meta/metadata/
        # details) is the same fact with an extra wrapper.
        def _nested_prices(container, depth=0):
            found = []
            if depth > 2 or not isinstance(container, dict):
                return found
            for k, v in list(container.items())[:32]:
                if _price_key(k) and v is not None:
                    found.append(v)
                elif _canon(k) in ("meta", "metadata",
                                   "details", "info",
                                   "attributes"):
                    found.extend(_nested_prices(v, depth + 1))
            return found

        for key, value in list(row.items()):
            if _canon(key) in ("meta", "metadata", "details",
                               "info", "attributes"):
                price_values.extend(_nested_prices(value))
        if price_values:
            prices, unknown = [], False
            for value in price_values:
                sub, sub_unknown = _collect_prices(value)
                prices.extend(sub)
                unknown = unknown or sub_unknown
            if any(p != 0 for p in prices):
                return False
            if prices and not unknown:
                return True
            # Unparseable pricing is unknown, never proof of
            # free via the :free suffix.
            return None
        if flag_unknown:
            return None
        if flag_true:
            return True
    if is_free_model_id(model_id):
        return True
    return None


def _snapshot_from_rows(
        rows: List[Any]) -> Optional[Dict[str, List[str]]]:
    """Snapshot from already-collected rows (one page, or every
    page of a proven-complete multi-page poll). Duplicate rows
    merge conservatively (not-free wins); no valid ids is
    unknown, never an empty catalogue."""
    if not rows or len(rows) > _MAX_CATALOGUE_ROWS:
        return None
    ids: List[str] = []
    free_status: Dict[str, Optional[bool]] = {}
    for row in rows:
        model_id = _row_model_id(row)
        if model_id is None:
            continue
        status = _row_free_status(row, model_id)
        if model_id not in free_status:
            ids.append(model_id)
            free_status[model_id] = status
        elif status is False or free_status[model_id] is None:
            # Conservative merge: known not-free beats free,
            # known beats unknown.
            if status is False or free_status[model_id] is not False:
                free_status[model_id] = status
    if not ids:
        return None
    return {
        "ids": ids,
        "free": [m for m in ids if free_status[m] is True],
        "not_free": [m for m in ids if free_status[m] is False],
    }


def _catalogue_snapshot(body: Any) -> Optional[Dict[str, List[str]]]:
    """Parsed single-body catalogue for diffing, or None when
    the body is malformed, empty, or implausibly huge. None
    means unknown: the caller preserves its stored snapshot
    instead of reading it as all-removed. Multi-page polls go
    through fetch_catalogue_snapshot, which proves completeness
    before any snapshot is diffed."""
    rows = _catalogue_rows(body)
    if rows is None:
        return None
    return _snapshot_from_rows(rows)


# ---------------------------------------------------------- pagination
# Provider catalogue shapes handled generally (no provider is
# special-cased): OpenAI-style data[] with has_more + last_id
# (followed via ?after=), next_cursor/cursor/after cursors,
# Google-style next_page_token (?pageToken=), page/total_pages
# and total/total_count/result_info counts, body next links
# (next_url, links.next, _links.next.href, paging.next) and RFC
# 5988 Link: rel="next" headers. A shape with no pagination
# signal at all is a complete single page, as before; any signal
# that more exists must be followed to a proven end or the poll
# is incomplete.
_INVALID = object()

_HAS_MORE_KEYS = ("has_more", "hasMore", "has_more_pages",
                  "hasMorePages", "more_pages", "morePages")
_TOTAL_KEYS = ("total", "total_count", "totalCount",
               "total_items", "totalItems")
_PAGE_KEYS = ("page", "current_page", "page_number", "pageNumber")
_TOTAL_PAGES_KEYS = ("total_pages", "totalPages", "last_page",
                     "lastPage", "page_count", "pageCount")
# (field, query param, strong): strong continuations contradict
# an explicit has_more=false; weak ones (cursor/after echoes,
# last_id) only count when has_more does not deny more pages.
_CURSOR_FIELDS = (
    ("next_page_token", "pageToken", True),
    ("nextPageToken", "pageToken", True),
    ("next_cursor", "cursor", True),
    ("nextCursor", "cursor", True),
    ("page_token", "page_token", True),
    ("next_token", "next_token", True),
    ("cursor", "cursor", False),
    ("after", "after", False),
)
_URL_FIELDS = ("next_url", "nextUrl", "next_link", "nextLink")
_CONTAINER_KEYS = ("pagination", "meta", "result_info",
                   "page_info", "paging", "links", "_links",
                   "cursors")


def _page_int(value: Any, *, minimum: int) -> Any:
    """Bounded non-negative int from a pagination field, or
    _INVALID. Bools, fractions, negatives and non-numeric
    strings are malformed signals, not values to guess from."""
    if isinstance(value, bool):
        return _INVALID
    if isinstance(value, float):
        if not _is_finite_number(value) \
                or abs(value) > _MAX_CATALOGUE_ROWS * 100 \
                or value != int(value):
            return _INVALID
        value = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text.isdigit() or len(text) > 10:
            return _INVALID
        value = int(text)
    if not isinstance(value, int) or value < minimum \
            or value > _MAX_CATALOGUE_ROWS * 100:
        return _INVALID
    return value


def _clean_cursor(value: Any) -> Any:
    """Cursor token, None when absent/empty, _INVALID when the
    field is present but unusable (huge, control chars, wrong
    type). Cursors are opaque: never echoed in results/logs."""
    if value is None:
        return None
    if isinstance(value, bool):
        return _INVALID
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return _INVALID
    text = value.strip()
    if not text:
        return None
    if len(text) > _MAX_CATALOGUE_CURSOR_LEN or any(
            c < " " or c == "\x7f" for c in text):
        return _INVALID
    return text


def _link_next_url(headers: Any) -> Any:
    """rel="next" target from a Link header: URL string, None
    when no next link, _INVALID when a next link is claimed but
    unparseable/oversized (completeness then unprovable)."""
    if not isinstance(headers, dict):
        return None
    raw = None
    for key, value in headers.items():
        if isinstance(key, str) and _canon(key) == "link":
            raw = value
            break
    if raw is None:
        return None
    if not isinstance(raw, str) or len(raw) > 8192:
        return _INVALID
    import re
    found = []
    for match in re.finditer(
            r"<([^>]*)>\s*(?:;[^,]*)?", raw):
        params = match.group(0)
        rel = re.search(r'rel\s*=\s*"?([^";,]+)"?', params)
        if rel and "next" in rel.group(1).split():
            found.append(match.group(1).strip())
    if not found:
        # A rel=next claim our parser could not extract a
        # target from is a signal we must not silently drop.
        if re.search(r'rel\s*=\s*"?[^";,]*\bnext\b', raw):
            return _INVALID
        return None
    if len(set(found)) > 1:
        return _INVALID
    return _clean_cursor(found[0])


def _catalogue_page(body: Any, headers: Any) -> Optional[dict]:
    """One catalogue page plus its pagination signals, or None
    when the body is not a recognisable catalogue at all.
    ``invalid`` carries a safe reason code when a pagination
    signal is present but malformed/conflicting; the caller
    must then treat the whole poll as incomplete."""
    rows = _catalogue_rows(body)
    if rows is None:
        return None
    page: Dict[str, Any] = {
        "rows": rows, "has_more": None, "total": None,
        "page": None, "total_pages": None,
        "continuation": None, "strong": False, "invalid": None,
    }
    if not isinstance(body, dict):
        # Bare list: no body signals; a Link header can still
        # paginate it.
        link = _link_next_url(headers)
        if link is _INVALID:
            page["invalid"] = "invalid_pagination_field"
        elif link:
            page["continuation"] = ("url", link)
            page["strong"] = True
        return page
    containers = [body]
    for key, sub in list(body.items()):
        if _canon(key) not in {_canon(k)
                               for k in _CONTAINER_KEYS}:
            continue
        if isinstance(sub, dict):
            containers.append(sub)
            nested = sub.get("pagination")
            if isinstance(nested, dict):
                containers.append(nested)

    def collect(keys, normalize):
        values = []
        wanted = {_canon(k) for k in keys}
        for container in containers:
            for key, value in container.items():
                if _canon(key) in wanted and value is not None:
                    values.append(normalize(value))
        if any(v is _INVALID for v in values):
            return _INVALID
        distinct = set(values)
        if len(distinct) > 1:
            return _INVALID
        return values[0] if values else None

    def norm_has_more(value):
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        return _INVALID

    has_more = collect(_HAS_MORE_KEYS, norm_has_more)
    _trunc = collect(("truncated", "is_truncated",
                      "isTruncated"), norm_has_more)
    if _trunc is _INVALID:
        page["invalid"] = "invalid_pagination_field"
        return page
    if _trunc is True:
        if has_more is False:
            page["invalid"] = "conflicting_pagination_fields"
            return page
        has_more = True
    total = collect(_TOTAL_KEYS,
                    lambda v: _page_int(v, minimum=0))
    page_no = collect(_PAGE_KEYS,
                      lambda v: _page_int(v, minimum=0))
    total_pages = collect(_TOTAL_PAGES_KEYS,
                          lambda v: _page_int(v, minimum=1))
    for name, value in (("has_more", has_more), ("total", total),
                        ("page", page_no),
                        ("total_pages", total_pages)):
        if value is _INVALID:
            page["invalid"] = "invalid_pagination_field"
            return page
        page[name] = value
    if total_pages is not None and page_no is not None \
            and page_no > total_pages:
        page["invalid"] = "conflicting_pagination_fields"
        return page

    # Continuation candidates in priority order. Every present
    # field is validated even when a higher-priority one wins:
    # a malformed signal anywhere makes completeness unprovable.
    candidates = []  # (priority, strong, kind, value)
    link = _link_next_url(headers)
    if link is _INVALID:
        page["invalid"] = "invalid_pagination_field"
        return page
    if link:
        candidates.append((0, True, "url", link))
    urls = []
    for container in containers:
        for key, value in container.items():
            if _canon(key) in {_canon(k) for k in _URL_FIELDS} \
                    and value is not None:
                urls.append(_clean_cursor(value)
                            if isinstance(value, str)
                            else _INVALID)
        nxt = next((v for k, v in container.items()
                    if _canon(k) == "next"), None)
        if isinstance(nxt, dict):
            href = nxt.get("href", nxt.get("url"))
            if href is not None:
                urls.append(_clean_cursor(href)
                            if isinstance(href, str)
                            else _INVALID)
    if any(u is _INVALID for u in urls):
        page["invalid"] = "invalid_pagination_field"
        return page
    urls = [u for u in urls if u]
    if len(set(urls)) > 1:
        page["invalid"] = "conflicting_pagination_fields"
        return page
    if urls:
        candidates.append((1, True, "url", urls[0]))
    for priority, (field, param, strong) in enumerate(
            _CURSOR_FIELDS, start=2):
        values = []
        for container in containers:
            for key, value in container.items():
                if _canon(key) == _canon(field) \
                        and value is not None:
                    values.append(_clean_cursor(value))
        if any(v is _INVALID for v in values):
            page["invalid"] = "invalid_pagination_field"
            return page
        values = [v for v in values if v]
        if len(set(values)) > 1:
            page["invalid"] = "conflicting_pagination_fields"
            return page
        if values:
            candidates.append(
                (priority, strong, "query", {param: values[0]}))
    # Bare "next": URL, cursor, page number, or a boolean
    # more-pages claim with no way to follow it.
    for container in containers:
        nxt = next((v for k, v in container.items()
                    if _canon(k) == "next"), None)
        if nxt is None:
            continue
        if isinstance(nxt, bool):
            if nxt and has_more is None:
                has_more = page["has_more"] = True
            elif nxt != bool(has_more):
                page["invalid"] = "conflicting_pagination_fields"
                return page
        elif isinstance(nxt, dict):
            continue  # href form handled above
        elif isinstance(nxt, int):
            number = _page_int(nxt, minimum=0)
            if number is _INVALID:
                page["invalid"] = "invalid_pagination_field"
                return page
            candidates.append(
                (20, True, "query", {"page": str(number)}))
        else:
            token = _clean_cursor(nxt)
            if token is _INVALID:
                page["invalid"] = "invalid_pagination_field"
                return page
            if token:
                if "://" in token or token.startswith("/"):
                    candidates.append((1, True, "url", token))
                else:
                    candidates.append(
                        (20, True, "query", {"cursor": token}))
    if has_more is True:
        # OpenAI list shape: follow with ?after=<last_id>.
        last = _clean_cursor(body.get("last_id"))
        if last is _INVALID:
            page["invalid"] = "invalid_pagination_field"
            return page
        if last:
            candidates.append(
                (30, False, "query", {"after": last}))
    if candidates:
        candidates.sort(key=lambda c: c[0])
        _prio, strong, kind, value = candidates[0]
        # Weak continuations are echoes when the provider
        # explicitly says no more pages; strong ones contradict
        # it and make the poll incomplete (handled by caller
        # via strong + has_more False).
        if strong or has_more is not False:
            page["continuation"] = (kind, value)
            page["strong"] = strong
    return page


def fetch_catalogue_snapshot(adapter, *, max_pages=None,
                             deadline_s=None, clock=None) -> dict:
    """Fetch a whole catalogue, following pagination within
    hard bounds, and return a typed result:

    - ``ok``: snapshot proven complete (single page with no
      more-pages signal, or every page followed to a consistent
      end: no continuation, has_more not true, page/total
      counts satisfied).
    - ``kind="failed"``: first request failed (exception or
      non-200) -- the pre-pagination failure shape.
    - ``kind="malformed"``: first body malformed/empty/huge.
    - ``kind="incomplete"``: completeness unprovable (partial
      page, truncation, cursor loop, page cap/deadline, total
      mismatch, mid-pagination failure...). The caller must
      preserve its stored snapshot and mark nothing removed.

    Every result also carries ``ids``/``models_seen``/
    ``incomplete``/``complete`` (audit-probe23): exact on a
    proven-complete fetch, otherwise the unique ids seen so
    far as a lower bound (a page that itself triggers the
    incomplete verdict may not be counted, so the bound is
    honest, not maximal). Snapshot-diffing callers must still
    only diff ``snapshot`` on ``ok``; the partial ids exist
    for probe seed-presence/count honesty, never removals.

    Reasons are safe enum codes; provider cursors/URLs/bodies
    are never echoed. Memory is bounded by the row cap, time
    by the deadline plus one per-page timeout."""
    clock = clock or time.monotonic
    if not isinstance(max_pages, int) \
            or isinstance(max_pages, bool) or max_pages < 1:
        max_pages = _MAX_CATALOGUE_PAGES
    max_pages = min(max_pages, _MAX_CATALOGUE_PAGES)
    if not isinstance(deadline_s, (int, float)) \
            or isinstance(deadline_s, bool) \
            or not _is_finite_number(deadline_s) or deadline_s <= 0:
        deadline_s = _CATALOGUE_POLL_DEADLINE_S
    started = clock()
    rows_all: List[Any] = []
    unique_ids = set()
    seen_ids: List[str] = []
    seen_continuations = set()
    seen_signatures = set()
    total_seen = None
    total_pages_seen = None
    page_base = None
    prev_page = None
    query = None
    url = None
    pages = 0
    last_status = 0

    def partial(kind, status, reason, **extra):
        return {"ok": False, "kind": kind, "status": status,
                "pages": pages, "reason": reason,
                "snapshot": None, "ids": list(seen_ids),
                "models_seen": len(seen_ids),
                "incomplete": kind in ("incomplete",
                                       "malformed"),
                "complete": False, **extra}

    def incomplete(reason, status=None):
        return partial(
            "incomplete",
            last_status if status is None else status, reason)

    while True:
        timeout = _CATALOGUE_PAGE_TIMEOUT_S
        if pages:
            remaining = deadline_s - (clock() - started)
            if remaining <= 0:
                return incomplete("deadline_exceeded")
            timeout = min(timeout, remaining)
        try:
            resp = adapter.list_models(
                timeout_s=timeout, query=query, url=url)
        except Exception as exc:  # noqa: BLE001 - typed, not raised
            if not pages:
                return partial(
                    "failed", 0, "request_failed",
                    error_type=type(exc).__name__)
            # A ValueError here is the adapter refusing a
            # provider next-link that leaves the catalogue
            # endpoint (nothing was sent); other exceptions are
            # transport failures mid-pagination.
            return incomplete(
                "invalid_next_link"
                if isinstance(exc, ValueError)
                else "page_request_failed", status=0)
        pages += 1
        status = getattr(resp, "status", 0)
        if isinstance(status, bool) or not isinstance(status, int):
            try:
                status = int(status)
            except (TypeError, ValueError, OverflowError):
                status = 0
        last_status = status
        if status != 200:
            if pages == 1:
                return partial("failed", status, "http_status")
            return incomplete("page_http_status")
        page = _catalogue_page(getattr(resp, "body", None),
                               getattr(resp, "headers", None))
        if page is None:
            if pages == 1:
                return partial(
                    "malformed", status,
                    "malformed_or_empty_catalogue")
            return incomplete("malformed_page")
        if page["invalid"]:
            return incomplete(page["invalid"])
        rows = page["rows"]
        if len(rows) > _MAX_CATALOGUE_ROWS \
                or len(rows_all) + len(rows) > _MAX_CATALOGUE_ROWS:
            if pages == 1:
                return partial(
                    "malformed", status,
                    "malformed_or_empty_catalogue")
            return incomplete("catalogue_too_large")
        # Cross-page consistency: totals must not move, page
        # numbers must advance by one from a 0/1-based start.
        if page["total"] is not None:
            if total_seen is not None \
                    and page["total"] != total_seen:
                return incomplete("total_changed")
            total_seen = page["total"]
        if page["total_pages"] is not None:
            if total_pages_seen is not None \
                    and page["total_pages"] != total_pages_seen:
                return incomplete("total_pages_changed")
            total_pages_seen = page["total_pages"]
        if page["page"] is not None:
            if prev_page is None:
                if page["page"] not in (0, 1):
                    # First response claims to be a later page:
                    # earlier pages were never seen.
                    return incomplete("first_page_not_first")
                page_base = page["page"]
            elif page["page"] != prev_page + 1:
                return incomplete("page_sequence_broken")
            prev_page = page["page"]
        page_ids = []
        for row in rows:
            model_id = _row_model_id(row)
            if model_id is not None and model_id not in page_ids:
                page_ids.append(model_id)
        if rows and not page_ids:
            if pages == 1:
                return partial(
                    "malformed", status,
                    "malformed_or_empty_catalogue")
            return incomplete("malformed_page")
        signature = tuple(page_ids)
        if signature in seen_signatures:
            # Same page again (cursor/page ignored, or empty
            # pages stalling): progress and completeness are
            # both unprovable.
            return incomplete("page_repeated")
        seen_signatures.add(signature)
        new_ids = [m for m in page_ids if m not in unique_ids]
        unique_ids.update(page_ids)
        seen_ids.extend(new_ids)
        rows_all.extend(rows)
        if total_seen is not None and len(unique_ids) > total_seen:
            return incomplete("total_mismatch")
        more_by_page = False
        if page["page"] is not None \
                and total_pages_seen is not None:
            more_by_page = (page["page"] - (page_base or 0) + 1) \
                < total_pages_seen
        continuation = page["continuation"]
        if continuation is None and more_by_page:
            continuation = ("query",
                            {"page": str(page["page"] + 1)})
        if page["has_more"] is False and (
                (continuation is not None and page["strong"])
                or more_by_page):
            return incomplete("conflicting_pagination_fields")
        if page["has_more"] is True and page["page"] is not None \
                and total_pages_seen is not None \
                and not more_by_page:
            return incomplete("conflicting_pagination_fields")
        if continuation is not None and page["page"] is not None \
                and total_pages_seen is not None \
                and not more_by_page:
            return incomplete("conflicting_pagination_fields")
        if continuation is None:
            if page["has_more"] is True:
                return incomplete("truncated_no_continuation")
            if total_pages_seen is not None \
                    and total_pages_seen > 1 \
                    and page["page"] is None:
                return incomplete("truncated_no_continuation")
            if total_seen is not None and (
                    len(rows_all) < total_seen
                    or (len(rows_all) > total_seen
                        and len(unique_ids) != total_seen)):
                # Fewer rows than the stated total is a partial
                # catalogue; more rows is only explained by
                # duplicates when the unique count matches.
                return incomplete("total_mismatch")
            break
        # More pages claimed: require real progress and a
        # fresh continuation, within the page cap.
        if page_ids and not new_ids:
            return incomplete("no_progress")
        cont_key = repr(continuation)
        if cont_key in seen_continuations:
            return incomplete("cursor_loop")
        seen_continuations.add(cont_key)
        if pages >= max_pages:
            return incomplete("page_cap_exceeded")
        kind, value = continuation
        query = value if kind == "query" else None
        url = value if kind == "url" else None
    snapshot = _snapshot_from_rows(rows_all)
    if snapshot is None:
        return partial("malformed", last_status,
                       "malformed_or_empty_catalogue")
    return {"ok": True, "kind": "complete", "status": last_status,
            "pages": pages, "reason": "", "snapshot": snapshot,
            "ids": list(snapshot["ids"]),
            "models_seen": len(snapshot["ids"]),
            "incomplete": False, "complete": True}


def _probe_models(spec, catalogue_ids: List[str]) -> List[str]:
    """Seed classifier/executor/planner models the catalogue also
    lists, de-duplicated, best first.

    Catalogue presence is not proof of access, roles, privacy
    or price, so an arbitrary catalogue id is never probed:
    on a free-suffix provider it could be a paid id, under
    data_collection=deny it is unmeasured, and anywhere it
    could be an embedding/tool-only model. Only registered
    seed models are candidates. An empty catalogue means
    unknown (malformed/absent), so seeds are still probed --
    the probe itself is the access check. If no eligible seed
    is listed, one plain seed is still probed (catalogues can
    be partial; the seed is known free/deny-compatible and a
    404/410 answer is the honest key verdict), but a stranger
    from the catalogue never is."""
    catalogue = set()
    if isinstance(catalogue_ids, (list, tuple, set, frozenset)):
        for value in catalogue_ids:
            cleaned = _clean_model_id(value)
            if cleaned is not None:
                catalogue.add(cleaned)

    def eligible(model) -> bool:
        # The key probe is plain chat: a tool-only model
        # would 400 and misreport a working key as broken.
        if model.tools_required is True:
            return False
        # Under data_collection=deny only measured
        # deny-compatible models may be probed: probing
        # a deny-refused endpoint 404s and burns quota
        # without proving anything about the key.
        if "data_collection_deny" in spec.quirks and \
                model.deny_compatible is not True:
            return False
        # Free-suffix providers: :free ids only, always.
        if "free_suffix_models" in spec.quirks and not \
                is_free_model_id(model.id):
            return False
        return True

    out: List[str] = []
    for role in (Role.CLASSIFIER, Role.EXECUTOR, Role.PLANNER):
        for model in spec.models_for(role):
            if eligible(model) \
                    and (not catalogue or model.id in catalogue) \
                    and model.id not in out:
                out.append(model.id)
    if not out:
        plain = [m.id for m in spec.models if eligible(m)]
        if plain:
            out = [plain[0]]
    return out
