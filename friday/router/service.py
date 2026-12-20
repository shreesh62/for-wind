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
from friday.router.providers import (ProviderRegistry, Role,
                                     Sensitivity)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.routing import ModelRouter, RouteRequest
from friday.router.vault import KeyVault


class RouterService:
    def __init__(self, profile: Profile, broker: CredentialBroker,
                 profile_dir: Path,
                 transport: Optional[Transport] = None,
                 settings: Optional[Dict[str, Any]] = None) -> None:
        merged = dict(profile.settings or {})
        merged.update(settings or {})
        self.profile = profile
        self.registry = ProviderRegistry(settings=merged)
        self.transport = transport or urllib_transport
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
        for role in Role:
            pin = settings.get(f"router.pin_{role.value}")
            if pin and "/" in str(pin):
                provider, model = str(pin).split("/", 1)
                if provider in self.registry.ids():
                    self.lifecycle.pin(role, provider, model)

    # -- panel views -----------------------------------------------------
    def providers_view(self) -> List[dict]:
        out = []
        for spec in self.registry.all():
            view = spec.to_dict()
            view["key"] = self.vault.status(spec.id).to_dict()
            view["quota_today"] = self.ledger.view(spec)
            view["personal_allowed"] = self.registry.privacy_allows(
                spec.id, Sensitivity.PERSONAL)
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
        # A fresh key clears 401 disablement for that provider.
        self.health.reset_provider(provider_id)
        return status.to_dict()

    def test_key(self, provider_id: str) -> dict:
        return self.vault.test_key(provider_id).to_dict()

    def delete_key(self, provider_id: str) -> dict:
        return {"provider": provider_id,
                "deleted": self.vault.delete_key(provider_id)}

    def explain(self, *, role: str = "executor",
                sensitivity: str = "personal",
                command: str = "", routine: str = "",
                est_context_tokens: int = 4096,
                needs_tools: bool = False,
                modalities: Optional[List[str]] = None) -> dict:
        request = RouteRequest(
            role=Role(role), sensitivity=Sensitivity(sensitivity),
            command=command, routine=routine,
            est_context_tokens=int(est_context_tokens),
            needs_tools=bool(needs_tools),
            modalities=tuple(modalities or ["text"]))
        return self.router.route(request).to_dict()

    def route_state(self, *, role: str = "answer",
                    sensitivity: str = "public") -> dict:
        """Honest setup state for a role: keyed is not usable.

        OpenRouter free under data_collection=deny is per-model
        (some endpoints refuse, some serve, quota burns either
        way), so an OpenRouter-only setup is reported as exactly
        that instead of a green tick simple Q&A cannot use."""
        decision = self.router.route(RouteRequest(
            role=Role(role), sensitivity=Sensitivity(sensitivity)))
        keyed = [spec.id for spec in self.registry.all()
                 if self.vault.has_key(spec.id)
                 and not spec.id.startswith("local-")]
        local = [pid for pid, present
                 in self.vault.local_present.items() if present]
        state = {
            "role": role, "sensitivity": sensitivity,
            "keyed": keyed, "local_detected": local,
            "primary": (decision.primary.to_dict()
                        if decision.primary else None),
            "fallback": (decision.fallback.to_dict()
                         if decision.fallback else None),
            "usable": decision.primary is not None,
            "explain": decision.explain,
        }
        if keyed == ["openrouter"] and not local:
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
                "in Settings -> Model providers, or start a "
                "local model. Memory/routines still work.")
        elif local and not keyed:
            state["notice"] = (
                "Local model only: answers stay on this "
                "machine; quality/speed depend on the local "
                "model.")
        return state

    def lifecycle_view(self) -> dict:
        view = self.lifecycle.status()
        view["health"] = self.health.view()
        return view

    def buddy_view(self, presence: Optional[Presence] = None,
                   *, ram_gb: float = 16.0,
                   vram_mb: int = 0) -> dict:
        presence = presence or Presence()
        return {
            "budgets": self.budgets.to_dict(),
            "background": background_decision(
                presence, self.budgets).to_dict(),
            "local_caps": local_model_caps(
                ram_gb=ram_gb, vram_mb=vram_mb,
                budgets=self.budgets).to_dict(),
        }

    # -- catalogue poll (idle, off task path) -----------------------------
    def poll_catalogue(self, provider_id: str) -> dict:
        """One GET; diff vs stored snapshot; watch on removal."""
        adapter = self.vault.adapter(provider_id)
        resp = adapter.list_models()
        if resp.status != 200:
            return {"provider": provider_id, "ok": False,
                    "status": resp.status,
                    "detail": "catalogue poll failed; will retry "
                              "on next idle window"}
        from friday.router.vault import _model_ids
        current = _model_ids(resp.body)
        previous = self.lifecycle.catalogues.get(provider_id, [])
        diff = diff_catalogue(provider_id, previous, current)
        actions = self.lifecycle.on_catalogue(diff)
        self.lifecycle.catalogues[provider_id] = current
        return {"provider": provider_id, "ok": True,
                "models": len(current), "diff": diff.to_dict(),
                "actions": actions}
