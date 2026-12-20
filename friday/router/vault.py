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
import time
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from friday.profile.credentials import CredentialBroker, CredentialHandle
from friday.router.adapter import OpenAIAdapter, Transport, redact
from friday.router.providers import ProviderRegistry, Role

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
    state: str = "no_key"     # no_key|saved|green|red|local
    detail: str = ""
    checked_at: float = 0.0
    latency_s: Optional[float] = None
    models_seen: int = 0
    tool_call_ok: Optional[bool] = None
    format_warning: str = ""

    def to_dict(self) -> dict:
        # Deliberately no value, no masked tail: "Saved" is enough.
        return {"provider": self.provider, "saved": self.saved,
                "state": self.state, "detail": self.detail,
                "checked_at": self.checked_at,
                "latency_s": self.latency_s,
                "models_seen": self.models_seen,
                "tool_call_ok": self.tool_call_ok,
                "format_warning": self.format_warning}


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
        self._handles: Dict[str, CredentialHandle] = {}
        self._status: Dict[str, KeyStatus] = {}
        # None/absent = unknown (assume), False = probed absent.
        self.local_present: Dict[str, bool] = {}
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
                except Exception:
                    self._status[spec.id] = KeyStatus(
                        spec.id, saved=False, state="no_key",
                        detail="OS keychain unavailable")

        self._load_persisted()

    def _load_persisted(self) -> None:
        """Restore last test state (no secret) so setup stays
        green across restart; stale >7d or key gone is ignored."""
        if not self.state_path:
            return
        try:
            data = json.loads(self.state_path.read_text(
                encoding="utf-8"))
        except Exception:
            return
        for pid, row in (data or {}).items():
            if pid not in self._handles or not isinstance(row, dict):
                continue
            if time.time() - float(row.get("checked_at") or 0) > 7*86400:
                continue
            if row.get("state") in ("green", "red"):
                self._status[pid] = KeyStatus(
                    pid, saved=True, state=row["state"],
                    detail=str(row.get("detail") or ""),
                    checked_at=float(row.get("checked_at") or 0),
                    latency_s=row.get("latency_s"),
                    models_seen=int(row.get("models_seen") or 0),
                    tool_call_ok=row.get("tool_call_ok"))

    def _persist(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            data = {pid: st.to_dict() for pid, st in
                    self._status.items()
                    if st.state in ("green", "red")}
            self.state_path.write_text(json.dumps(data),
                                       encoding="utf-8")
        except Exception:
            pass

    # -- storage -------------------------------------------------------
    def store_key(self, provider_id: str, secret: str) -> KeyStatus:
        spec = self.registry.get(provider_id)
        if not spec.needs_key:
            raise ValueError(f"{provider_id} is local and needs no key")
        secret = (secret or "").strip()
        if not secret:
            raise ValueError("key must not be empty")
        handle = self.broker.store(
            SERVICE_PREFIX + provider_id, USERNAME, secret)
        self._handles[provider_id] = handle
        status = KeyStatus(provider_id, saved=True, state="saved",
                           detail="saved to OS keychain; run Test")
        if spec.key_hint and not secret.startswith(spec.key_hint):
            status.format_warning = (
                f"key does not start with {spec.key_hint!r} as "
                "expected for this provider; saved anyway, Test "
                "will tell")
        self._status[provider_id] = status
        return status

    def attach_existing(self, provider_id: str) -> bool:
        """Re-attach to a keychain entry from a previous session
        without reading its value. No entry -> no phantom saved
        state; returns whether a key is actually present."""
        handle = self.broker.reattach_if_present(
            SERVICE_PREFIX + provider_id, USERNAME)
        if handle is None:
            self._handles.pop(provider_id, None)
            self._status[provider_id] = KeyStatus(
                provider_id, saved=False, state="no_key",
                detail="no key in OS keychain yet")
            return False
        self._handles[provider_id] = handle
        self._status[provider_id] = KeyStatus(
            provider_id, saved=True, state="saved",
            detail="saved in OS keychain")
        return True

    def delete_key(self, provider_id: str) -> bool:
        self.registry.get(provider_id)  # unknown provider -> KeyError
        handle = self._handles.pop(provider_id, None)
        if handle is None:
            handle = self.broker.handle_for(
                SERVICE_PREFIX + provider_id, USERNAME)
        ok = self.broker.delete(handle)
        self._status[provider_id] = KeyStatus(provider_id)
        return ok

    def set_local_present(self, provider_id: str,
                          present: bool) -> None:
        self.local_present[provider_id] = bool(present)
        if not present:
            self._status[provider_id] = KeyStatus(
                provider_id, state="local_absent",
                detail="local model server not detected; start "
                       "llama.cpp/Ollama")
        else:
            self._status[provider_id] = KeyStatus(
                provider_id, state="local",
                detail="local model detected")

    def has_key(self, provider_id: str) -> bool:
        spec = self.registry.get(provider_id)
        if not spec.needs_key:
            return self.local_present.get(provider_id) is not False
        return provider_id in self._handles

    def status(self, provider_id: str) -> KeyStatus:
        self.registry.get(provider_id)  # validate
        return self._status.get(provider_id, KeyStatus(provider_id))

    def statuses(self) -> List[dict]:
        return [self.status(p.id).to_dict()
                for p in self.registry.all()]

    # -- header injection (the only place a value is touched) ---------
    def headers_fn(self, provider_id: str) -> Callable[[], Dict[str, str]]:
        spec = self.registry.get(provider_id)

        def build() -> Dict[str, str]:
            if not spec.needs_key or spec.auth == "none-local":
                return {}
            handle = self._handles.get(provider_id)
            if handle is None:
                return {}
            headers: Dict[str, str] = {}

            def sink(secret: str) -> None:
                if spec.auth == "x-api-key":
                    headers["x-api-key"] = secret
                elif spec.auth == "query":
                    headers["x-api-key"] = secret  # query handled by
                    # adapter URL in real deployments; header form is
                    # accepted by the providers we seed
                else:
                    headers["Authorization"] = f"Bearer {secret}"

            allowed = self.broker.inject(handle, toggle=self.toggle,
                                         sink=sink, approved=True)
            if not allowed:
                return {}
            return headers

        return build

    def cloud_allowed(self, provider_id: str) -> bool:
        spec = self.registry.get(provider_id)
        if not spec.needs_key:
            return True
        # system_control toggle governs cloud key use AND payload.
        return bool(self.broker._profile.is_enabled(self.toggle))

    def adapter(self, provider_id: str) -> OpenAIAdapter:
        spec = self.registry.get(provider_id)
        transport = self.transport
        if spec.needs_key and not self.cloud_allowed(provider_id):
            def transport(method, url, headers, payload, timeout_s,
                          _pid=provider_id):
                from friday.router.adapter import TransportResponse
                return TransportResponse(
                    status=0, headers={}, body=None,
                    text="cloud disabled by toggle: payload not sent",
                    latency_s=0.0)
        return OpenAIAdapter(spec, self.registry.base_url(provider_id),
                             transport,
                             self.headers_fn(provider_id))

    # -- test probe ------------------------------------------------------
    def test_key(self, provider_id: str,
                 *, now: Optional[float] = None) -> KeyStatus:
        spec = self.registry.get(provider_id)
        now = time.time() if now is None else now
        if not spec.needs_key:
            status = KeyStatus(provider_id, state="local",
                               detail="local model, no key needed",
                               checked_at=now)
            self._status[provider_id] = status
            return status
        if provider_id not in self._handles:
            status = KeyStatus(provider_id, state="no_key",
                               detail="no key saved yet",
                               checked_at=now)
            self._status[provider_id] = status
            return status
        adapter = self.adapter(provider_id)
        status = KeyStatus(provider_id, saved=True, checked_at=now)
        previous = self._status.get(provider_id)
        if previous:
            status.format_warning = previous.format_warning

        started = time.monotonic()
        models_resp = adapter.list_models()
        if models_resp.status in (401, 403):
            return self._finish(status, "red",
                                "key rejected by provider; check the "
                                "key or account verification")
        if models_resp.status == 429:
            return self._finish(status, "red",
                                "rate limited right now; key may be "
                                "fine, try again shortly")
        if models_resp.status == 0:
            return self._finish(status, "red",
                                "provider unreachable (offline or "
                                "endpoint down)")
        if models_resp.status != 200:
            return self._finish(
                status, "red",
                f"models list failed (HTTP {models_resp.status})")
        ids = _model_ids(models_resp.body)
        status.models_seen = len(ids)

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
            if chat.ok or chat.status == 429:
                break
        status.latency_s = round(time.monotonic() - started, 3)
        if chat.status in (401, 403):
            return self._finish(status, "red",
                                "key rejected on chat; account may "
                                "not be verified yet")
        if chat.status == 404:
            detail = (chat.detail or "").lower()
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
        if not chat.ok:
            detail = (chat.detail or "").lower()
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
        if spec.quota.rpd is not None and spec.quota.rpd <= 50:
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
        status.tool_call_ok = bool(tool.tool_calls
                                   and tool.tool_json_valid)
        roles = ", ".join(sorted({r.value for m in spec.models
                                  for r in m.roles}))
        return self._finish(
            status, "green",
            f"working; probe model {winner}; roles: {roles}"
            + ("" if status.tool_call_ok
               else "; tool calls not confirmed"))

    def _finish(self, status: KeyStatus, state: str,
                detail: str) -> KeyStatus:
        status.state = state
        status.detail = redact(detail)
        self._status[status.provider] = status
        self._persist()
        return status


def _model_ids(body: Any) -> List[str]:
    if not isinstance(body, dict):
        return []
    data = body.get("data") or body.get("models") or []
    ids = []
    for row in data:
        if isinstance(row, dict) and row.get("id"):
            ids.append(str(row["id"]))
        elif isinstance(row, str):
            ids.append(row)
    return ids


def _probe_models(spec, catalogue_ids: List[str]) -> List[str]:
    """Seed classifier/executor/planner models the catalogue also
    lists, de-duplicated, best first."""
    out: List[str] = []
    for role in (Role.CLASSIFIER, Role.EXECUTOR, Role.PLANNER):
        for model in spec.models_for(role):
            if (not catalogue_ids or model.id in catalogue_ids) \
                    and model.id not in out:
                out.append(model.id)
    if not out and spec.models:
        out = [spec.models[0].id]
    if not out and catalogue_ids:
        out = [catalogue_ids[0]]
    return out


def _probe_model(spec, catalogue_ids: List[str]) -> Optional[str]:
    models = _probe_models(spec, catalogue_ids)
    return models[0] if models else None
