"""Router service facade for the panel (slice 6).

One object the panel talks to: providers, paste-key + test/status
(never values), models, routing explain, lifecycle status, buddy
budgets. Transport and broker are injected; production uses the
stdlib HTTPS transport and the OS-keychain broker, tests use a
fake transport and in-memory broker. No provider SDKs: plain
HTTPS OpenAI-compatible adapter only, zero new dependencies.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from friday.profile.credentials import CredentialBroker
from friday.profile.model import Profile
from friday.router.adapter import Transport, urllib_transport
from friday.router.buddy import (BuddyBudgets, Presence, WindowsQoS,
                                 background_decision,
                                 local_model_caps)
from friday.router.lifecycle import (ChainEntry, Lifecycle,
                                     diff_catalogue)
from friday.router.providers import (
    ProviderRegistry, Role, Sensitivity, parse_bool,
    spec_has_chat_model, spec_has_embedding_model)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.routing import ModelRouter, RouteRequest
from friday.router.vault import KeyVault


from friday.verdict import SERVICE_FAILURE_STATUSES as _FAILURE_STATUSES
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok_shared
from friday.verdict import flag_set as _flag_set_shared
from friday.verdict import record_failure as _record_failure_shared


def _claim_ok(value) -> bool:
    return _claim_ok_shared(value, ("succeeded", "successful"))


def _flag_set(value) -> bool:
    return _flag_set_shared(
        value, ("no_errors", "no_failure", "no_failures",
                "error_none"))


def _record_failure(record) -> bool:
    return _record_failure_shared(
        record, _FAILURE_STATUSES, extended=True)


class RouterService:
    def __init__(self, profile: Profile, broker: CredentialBroker,
                 profile_dir: Path,
                 transport: Optional[Transport] = None,
                 settings: Optional[Dict[str, Any]] = None) -> None:
        merged = dict(profile.settings or {})
        merged.update(settings or {})
        self.profile = profile
        self.registry = ProviderRegistry(settings=merged)
        self.transport = transport if transport is not None else urllib_transport
        self.vault = KeyVault(self.registry, broker, self.transport,
                              state_path=Path(profile_dir) / "provider-status.json")
        self.ledger = QuotaLedger(Path(profile_dir))
        self.health = HealthStore(
            state_path=Path(profile_dir) / "router-health.json")
        self.lifecycle = Lifecycle()
        self.budgets = BuddyBudgets()
        self.qos = WindowsQoS()
        self.router = ModelRouter(
            self.registry, self.vault, self.ledger, self.health,
            self.lifecycle,
            data_roots=[Path(profile_dir),
                        Path(profile_dir).parent])
        self._seed_chains()
        self._apply_pins(merged)
        _pref = merged.get("models.local_model")
        self._local_model_preference = _pref.strip() \
            if isinstance(_pref, str) else ""
        self.apply_local_model_preference()

    def _seed_chains(self) -> None:
        for role in Role:
            entries = []
            for spec in self.registry.all():
                for model in spec.models_for(role):
                    entries.append(ChainEntry(
                        spec.id, model.id, "active",
                        quality=model.quality))
            entries.sort(key=lambda e: -e.quality)
            self.lifecycle.set_chain(role, entries)

    def _apply_pins(self, settings: Dict[str, Any]) -> None:
        # Authoritative: removing a pin setting live must unpin,
        # not leave the old pin running until restart. The local
        # model preference re-pins after this when configured.
        self.lifecycle.clear_pins()
        for role in Role:
            pin = settings.get(f"router.pin_{role.value}")
            if isinstance(pin, str) and "/" in pin:
                provider, model = pin.split("/", 1)
                provider = provider.strip().lower()
                model = model.strip()
                if provider in self.registry.ids() and model:
                    self.lifecycle.pin(role, provider, model)

    # -- panel views -----------------------------------------------------
    def providers_view(self) -> List[dict]:
        out = []
        # One persisted-state refresh for the whole view
        # (run50-fix-a): status() per provider stat'ed the
        # vault state file per provider on every operator
        # command.  Duck-typed vaults without the batch
        # read keep the per-provider path.
        _batch = getattr(self.vault, "statuses_by_id", None)
        _statuses = _batch() if callable(_batch) else None
        for spec in self.registry.all():
            view = spec.to_dict()
            view["key"] = (
                _statuses[spec.id].to_dict()
                if _statuses is not None
                and spec.id in _statuses
                else self.vault.status(spec.id).to_dict())
            error = self.registry.config_error(spec.id)
            view["config_error"] = error.to_dict() \
                if error is not None else None
            # Ready = endpoint config resolvable; keyed-ready
            # additionally needs the saved key (vault.has_key
            # already folds config in).
            view["ready"] = error is None
            view["quota_today"] = self.ledger.view(spec)
            view["personal_allowed"] = self.registry.privacy_allows(
                spec.id, Sensitivity.PERSONAL)
            # Chat vs embedding availability, explicit so no
            # consumer has to guess from presence/state: an
            # embed-only local endpoint is present and helps
            # memory, but chat_available stays False; unknown
            # (pre-probe) local presence is None, not available.
            if spec.id.startswith("local-") \
                    or spec.needs_key is False:
                present = self.vault.local_present.get(spec.id)
                view["local_present"] = present \
                    if isinstance(present, bool) else None
                # Seed local slots count only once detected;
                # a user-configured keyless endpoint counts
                # unless a probe found it absent. Either way
                # embed-only is never chat_available, and a
                # presence claim over seed placeholders is
                # unknown, not chat/embedding evidence
                # (audit-probe23): detection replaces the
                # placeholders with non-seed models first.
                if spec.id.startswith("local-"):
                    from friday.router.providers import (
                        model_has_chat_role,
                        model_has_embedding_role)
                    view["chat_available"] = bool(
                        error is None and present is True and any(
                            model_has_chat_role(m)
                            and getattr(m, "seed", True)
                            is not True
                            for m in spec.models))
                    view["embedding_available"] = bool(
                        error is None and present is True and any(
                            model_has_embedding_role(m)
                            and getattr(m, "seed", True)
                            is not True
                            for m in spec.models))
                else:
                    # Unknown (None) keyless counts (pinned);
                    # corrupt "false"/0/1 is not presence.
                    detected = present is True or present is None
                    view["chat_available"] = bool(
                        error is None and detected
                        and spec_has_chat_model(spec))
                    view["embedding_available"] = bool(
                        error is None and detected
                        and spec_has_embedding_model(spec))
            else:
                view["local_present"] = None
                saved = view["key"].get("saved") is True
                view["chat_available"] = bool(
                    error is None and saved
                    and spec_has_chat_model(spec))
                view["embedding_available"] = bool(
                    error is None and saved
                    and spec_has_embedding_model(spec))
            out.append(view)
        return out

    def models_view(self) -> List[dict]:
        out = []
        for spec in self.registry.all():
            for model in spec.models:
                out.append({"provider": spec.id,
                            **model.to_dict()})
        return out

    def store_key(self, provider_id: str, secret: str) -> dict:
        status = self.vault.store_key(provider_id, secret)
        # Only a actually-saved fresh key clears 401 disablement.
        if getattr(status, "saved", None) is True:
            self.health.reset_provider(provider_id)
        return status.to_dict()

    def test_key(self, provider_id: str) -> dict:
        return self.vault.test_key(provider_id).to_dict()

    def delete_key(self, provider_id: str) -> dict:
        from friday.secrets_text import redact as _redact
        return {"provider": _redact(
                    str(provider_id))[:128],
                "deleted": self.vault.delete_key(
                    provider_id) is True}

    def explain(self, *, role: str = "executor",
                sensitivity: str = "personal",
                command: str = "", routine: str = "",
                est_context_tokens: int = 4096,
                needs_tools: bool = False,
                modalities: Optional[List[str]] = None) -> dict:
        # Panel input is untrusted shape: invalid values get
        # an honest no-route decision, not a crash (int(NaN),
        # Role("bogus")) or a truthy "false".
        try:
            role_value = role if isinstance(role, Role) \
                else Role(_canon(role))
            sensitivity_value = sensitivity if isinstance(
                sensitivity, Sensitivity) else Sensitivity(
                    _canon(sensitivity))
        except ValueError:
            # Panel maps this to 422; other invalid shapes
            # (NaN estimate, "false" needs_tools) are handled
            # by route sanitisation below.
            raise ValueError("invalid role or sensitivity")
        if isinstance(modalities, str):
            modalities = [modalities]
        elif modalities is not None and (
                not isinstance(modalities, (list, tuple))
                or len(modalities) > 8
                or not all(isinstance(m, str) for m in modalities)):
            raise ValueError("invalid modalities")
        request = RouteRequest(
            role=role_value, sensitivity=sensitivity_value,
            command=command if isinstance(command, str) else "",
            routine=routine if isinstance(routine, str) else "",
            est_context_tokens=est_context_tokens,
            needs_tools=parse_bool(needs_tools, default=True,
                                   field_name="needs_tools"),
            modalities=tuple(modalities or ["text"]))
        return self.router.route(request).to_dict()

    def route_state(self, *, role: str = "answer",
                    sensitivity: str = "public") -> dict:
        """Honest setup state for a role: keyed is not usable.

        OpenRouter free under data_collection=deny is per-model
        (some endpoints refuse, some serve, quota burns either
        way), so an OpenRouter-only setup is reported as exactly
        that instead of a green tick simple Q&A cannot use."""
        try:
            role_value = role if isinstance(role, Role) \
                else Role(_canon(role))
            sensitivity_value = sensitivity if isinstance(
                sensitivity, Sensitivity) else Sensitivity(
                    _canon(sensitivity))
        except ValueError:
            return {"role": role.value if isinstance(role, Role) else "",
                    "sensitivity": sensitivity.value
                    if isinstance(sensitivity, Sensitivity) else "",
                    "keyed": [], "not_ready": [],
                    "local_detected": [],
                    "local_chat_detected": [],
                    "local_nonchat_detected": [],
                    "primary": None, "fallback": None,
                    "usable": False,
                    "explain": "invalid role or sensitivity",
                    "notice": "invalid role or sensitivity"}
        decision = self.router.route(RouteRequest(
            role=role_value, sensitivity=sensitivity_value))
        keyed = [spec.id for spec in self.registry.all()
                 if self.vault.has_key(spec.id)
                 and not spec.id.startswith("local-")
                 and spec_has_chat_model(spec)]
        not_ready = []
        for spec in self.registry.all():
            error = self.registry.config_error(spec.id)
            if error is not None and \
                    self.vault.status(spec.id).saved:
                not_ready.append(error.to_dict())
        # local_detected means chat-detected: an embed-only
        # endpoint is present for memory, never a chat route,
        # and must not suppress no-route/OpenRouter notices.
        local = []
        local_nonchat = []
        for spec in self.registry.all():
            if not spec.id.startswith("local-"):
                continue
            if self.vault.local_present.get(spec.id) is not True:
                continue
            if spec_has_chat_model(spec):
                local.append(spec.id)
            else:
                local_nonchat.append(spec.id)
        state = {
            "role": role_value.value,
            "sensitivity": sensitivity_value.value,
            "keyed": keyed, "not_ready": not_ready,
            "local_detected": local,
            "local_chat_detected": list(local),
            "local_nonchat_detected": local_nonchat,
            "primary": (decision.primary.to_dict()
                        if decision.primary else None),
            "fallback": (decision.fallback.to_dict()
                         if decision.fallback else None),
            "usable": decision.primary is not None,
            "explain": decision.explain,
        }
        if not_ready and not decision.primary:
            state["notice"] = "; ".join(
                entry["detail"] for entry in not_ready)
        elif keyed == ["openrouter"] and not local:
            state["notice"] = (
                "Only OpenRouter is keyed. Its free endpoints "
                "are per-model under data_collection=deny "
                "(privacy kept): some refuse, some serve, and "
                "failed attempts burn the 50/day quota. Add a "
                "free NVIDIA key (or a local model) for "
                "reliable answers.")
        elif not keyed and not local:
            state["notice"] = (
                "No model route yet: paste a free NVIDIA key "
                "in the Model providers section, or start a "
                "local model. Memory/routines still work.")
        elif local and not keyed:
            state["notice"] = (
                "Local model only: answers stay on this "
                "machine; quality/speed depend on the local "
                "model.")
        if local_nonchat and not local:
            note = (
                " A local embedding/reranker-only model is "
                "detected ("
                + ", ".join(local_nonchat)
                + "); it helps memory search but does not "
                "answer chat questions.")
            state["notice"] = state.get("notice", "") + note \
                if state.get("notice") else note.strip()
        return state

    def lifecycle_view(self) -> dict:
        view = self.lifecycle.status()
        view["health"] = self.health.view()
        return view

    def buddy_view(self, presence: Optional[Presence] = None,
                   *, ram_gb: float = 16.0,
                   vram_mb: int = 0) -> dict:
        if presence is None:
            # No sample supplied: unknown, never fabricated
            # idle. The panel route passes a real sample.
            presence = Presence.unknown()
        return {
            "budgets": self.budgets.to_dict(),
            "presence": presence.to_dict()
            if isinstance(presence, Presence) else None,
            "background": background_decision(
                presence, self.budgets).to_dict(),
            "local_caps": local_model_caps(
                ram_gb=ram_gb, vram_mb=vram_mb,
                budgets=self.budgets).to_dict(),
        }

    # -- catalogue poll (idle, off task path) -----------------------------
    def poll_catalogue(self, provider_id: str) -> dict:
        """Fetch the whole catalogue; diff vs stored snapshot;
        watch on removal.

        Fail-closed semantics (audit-catalog21, pagination22):
        an adapter exception, a non-200, a malformed/empty/huge
        body, or a catalogue whose completeness cannot be
        proven (pagination truncated, cursor loop, mid-page
        failure, total mismatch, page/time cap) is unknown --
        the stored snapshot is preserved, nothing unseen is
        read as removed/unavailable, and the result is typed
        ``ok=False`` (``incomplete=True`` for partial polls) so
        the caller retries next idle window. Pagination is
        followed within hard bounds where the provider shape
        supports it. The first proven-complete poll establishes
        the baseline (no mass "added" diff, no mass watch from
        a possibly partial first catalogue); an incomplete
        first poll establishes nothing. Free status is diffed
        from pricing/free metadata where present; unknown free
        status is preserved, never read as free-mark lost.
        Catalogue ids are never registered as routable here:
        presence is not proof of access, roles or privacy."""
        config_error = self.registry.config_error(provider_id)
        if config_error is not None:
            return {"provider": provider_id, "ok": False,
                    "status": 0, "snapshot_preserved": True,
                    "error": config_error.code,
                    "detail": str(config_error)}
        try:
            adapter = self.vault.adapter(provider_id)
        except Exception as exc:  # noqa: BLE001 - poll must not crash
            return {"provider": provider_id, "ok": False,
                    "status": 0, "snapshot_preserved": True,
                    "detail": "catalogue poll failed "
                              f"({type(exc).__name__}); will retry "
                              "on next idle window"}
        from friday.router.vault import fetch_catalogue_snapshot
        fetched = fetch_catalogue_snapshot(adapter)
        status = fetched["status"]
        if not fetched["ok"]:
            stored = len(self.lifecycle.catalogue_snapshot(
                provider_id)[1])
            if fetched["kind"] == "incomplete":
                return {
                    "provider": provider_id, "ok": False,
                    "status": status, "snapshot_preserved": True,
                    "incomplete": True,
                    "error": "incomplete_catalogue",
                    "reason": fetched["reason"],
                    "pages": fetched["pages"], "models": stored,
                    "detail": "catalogue poll was incomplete "
                              f"({fetched['reason']}); stored "
                              "snapshot preserved, nothing "
                              "treated as removed; will retry "
                              "on next idle window"}
            if fetched["kind"] == "malformed":
                return {
                    "provider": provider_id, "ok": False,
                    "status": status, "snapshot_preserved": True,
                    "error": "malformed_or_empty_catalogue",
                    "pages": fetched["pages"], "models": stored,
                    "detail": "catalogue body was malformed or "
                              "empty; stored snapshot preserved, "
                              "nothing treated as removed; will "
                              "retry on next idle window"}
            detail = "catalogue poll failed; will retry " \
                     "on next idle window"
            if fetched["reason"] == "request_failed":
                detail = ("catalogue poll failed "
                          f"({fetched.get('error_type', 'Error')}); "
                          "will retry on next idle window")
            return {"provider": provider_id, "ok": False,
                    "status": status, "snapshot_preserved": True,
                    "pages": fetched["pages"], "detail": detail}
        snapshot = fetched["snapshot"]
        current = snapshot["ids"]
        known_free = snapshot["free"]
        known_not_free = snapshot["not_free"]
        baseline, previous, free_previous = \
            self.lifecycle.catalogue_snapshot(provider_id)
        if baseline:
            diff = diff_catalogue(provider_id, current, current)
        else:
            # Previously-free models whose free status is now
            # unknown stay counted as free for the diff, so
            # missing metadata never reads as free-mark lost;
            # only known not-free (pricing/explicit) does.
            unknown = set(current) - set(known_free) \
                - set(known_not_free)
            free_current = sorted(set(known_free)
                                  | (set(free_previous) & unknown))
            diff = diff_catalogue(
                provider_id, previous, current,
                free_previous=free_previous,
                free_current=free_current)
        actions = self.lifecycle.on_catalogue(
            diff, current=current, free_current=known_free,
            not_free_current=known_not_free, complete=True)
        return {"provider": provider_id, "ok": True,
                "status": status, "baseline": baseline,
                "complete": True, "pages": fetched["pages"],
                "models": len(current), "diff": diff.to_dict(),
                "actions": actions}

    # -- live settings -------------------------------------------------
    def apply_settings(self, settings: Dict[str, Any]) -> dict:
        """Apply profile settings without a restart: registry
        settings (privacy toggles, base-url/account overrides),
        explicit role pins, and the preferred local model."""
        if settings is not None and not isinstance(settings, dict):
            raise ValueError("settings must be an object")
        merged = dict(settings or {})
        # Same migration-safe filtering the registry applies at
        # construction (removed providers never resurrect).
        def _ok(k, v):
            if not isinstance(k, str):
                return False
            key = _canon(k)
            if key == "router_allow_personal_nvidia":
                return False
            if "groq" in key.replace("_", ""):
                return False
            values = v if isinstance(v, (list, tuple, set)) else [v]
            return not any(
                isinstance(item, str) and (
                    _canon(item) == "groq"
                    or _canon(item).startswith("groq_"))
                for item in values)
        self.registry.settings = {
            k: v for k, v in merged.items() if _ok(k, v)}
        self._apply_pins(merged)
        _pref = merged.get("models.local_model")
        self._local_model_preference = _pref.strip() \
            if isinstance(_pref, str) else ""
        local = self.apply_local_model_preference()
        return {"registry_settings": len(self.registry.settings),
                "local_model": local}

    def apply_local_model_preference(self) -> dict:
        """Pin models.local_model first for the roles it serves.

        Only a model actually registered (seed or detected on a
        loopback endpoint) is pinned -- never a phantom entry for
        a name nothing serves. Clearing the setting removes pins
        this preference created; explicit router.pin_<role>
        settings always win over the local preference.
        """
        _pref = getattr(self, "_local_model_preference", "")
        wanted = _pref.strip() if isinstance(_pref, str) else ""
        settings = self.registry.settings or {}
        pinned, unresolved = [], bool(wanted)
        for role in Role:
            explicit = settings.get(f"router.pin_{role.value}")
            if explicit and "/" in str(explicit):
                continue  # explicit pin already applied
            if not wanted:
                self.lifecycle.unpin_local(role)
                continue
            matches = []
            for spec in self.registry.all():
                if not spec.id.startswith("local-"):
                    continue
                for model in spec.models_for(role):
                    if model.id == wanted:
                        matches.append((spec.id, model.id))
                        break
            # Same model id on two local endpoints is
            # ambiguous identity: first-match would pin an
            # endpoint the user never chose.
            match = matches[0] if len(matches) == 1 else None
            if match is None:
                # Not serving this role (or not detected yet):
                # drop any stale local pin for the role so an old
                # preference cannot linger after a rename.
                self.lifecycle.unpin_stale_local(role, wanted)
                continue
            unresolved = False
            self.lifecycle.pin(role, match[0], match[1])
            pinned.append({"role": role.value,
                           "provider": match[0],
                           "model": match[1]})
        return {"preferred": wanted, "pinned": pinned,
                "unresolved": unresolved,
                "detail": ("preferred local model is not "
                           "detected/registered yet; it will be "
                           "pinned when detection finds it"
                           if unresolved else
                           "pinned first for its roles"
                           if pinned else "auto")}
