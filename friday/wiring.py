"""Production wiring: the layer that turns components into JARVIS.

Audit finding this fixes: PanelState booted with surface=None and
model_router=None, so the operator, planner, escalation and lanes
were all honestly-queued forever, and paste-key router keys powered
nothing except a test button. This module is the single place that
builds, from profile settings + platform:

- the real surface (win32: DesktopSurface UIA + BrowserSurface over
  CDP to real Chrome; honest failure list elsewhere, never a fake),
- the RouterService adapter that powers planner/bridge/operator
  (paste-key providers are the brain; legacy friday/models is
  demoted to a compatibility shim, Groq deleted),
- the cloud-queue client from settings (broker-held secret),
- local-model detection (llama.cpp/Ollama catalogue probe),
- lifecycle catalogue polling (idle, off the task path).

Everything is injectable so VM tests use fakes; the PC paths are
real code behind the same protocols and are listed for PC verify.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# Real-Chrome lane: the primary/selected profile of the installed
# Google Chrome is the default, attached via auto-connect
# (chrome://inspect remote debugging -> DevToolsActivePort) or a
# verified CDP endpoint. Never Chromium. The dedicated JARVIS
# profile is an explicit, labelled fallback only (Settings ->
# Chrome profile), never the silent default.
EXTENSION_LANE_NOTE = (
    "Real Chrome profile via auto-connect: allow remote debugging "
    "at chrome://inspect/#remote-debugging in your real Chrome. "
    "JARVIS uses your primary profile unless you select another "
    "in Settings; the dedicated JARVIS profile is explicit-"
    "fallback only and labelled. Never Chromium.")

class CompositeSurface:
    """One surface, two hands: URLs go to real Chrome (CDP),
    apps/windows go to the desktop (UIA). Observe follows the last
    hand used so verification reads the surface just acted on."""

    name = "composite"

    def __init__(self, browser: Any = None, desktop: Any = None):
        self.browser = browser
        self.desktop = desktop
        self._active = browser or desktop

    def _for(self, target: str):
        """Scheme/target allowlist at the routing layer, not only
        in planner/executor: http(s)/about:blank -> browser;
        known ms-settings pages, installed-app ids, known folders
        and local document/folder paths -> desktop (shell_launch
        re-validates). file:/javascript:/data:/chrome:/arbitrary
        protocol URIs, UNC, ADS and executable targets are refused
        here even when no desktop is attached -- they never fall
        through to whichever hand happens to exist."""
        if not isinstance(target, str) or not target.strip():
            raise RuntimeError("empty open target")
        target = target.strip()
        low = target.lower()
        if low.startswith(("http://", "https://")) or \
                low == "about:blank":
            from friday.human.surfaces import ssrf_refusal
            refusal = ssrf_refusal(target)
            if refusal:
                raise RuntimeError(refusal)
            if self.browser is None:
                raise RuntimeError(
                    "browser surface unavailable: " + self.status())
            return self.browser
        import re as _re
        scheme = _re.match(r"^([a-z][a-z0-9+.-]*):", low)
        if scheme and not _re.match(r"^[a-z]:[\\/]", low):
            from friday.windows.shell import SETTINGS_PAGES
            if low in SETTINGS_PAGES.values():
                return self._desktop_or_refuse(target)
            raise RuntimeError(
                f"refusing to open {scheme.group(1)}: target; "
                "only http/https, known ms-settings pages, app "
                "ids and local document/folder paths are allowed")
        if target.startswith("\\\\"):
            raise RuntimeError("refusing UNC open target")
        if any(ch in target for ch in '\n\r"<>|&;`'):
            raise RuntimeError(
                "refusing open target with shell metacharacters")
        if low.endswith((".exe", ".bat", ".cmd", ".ps1", ".lnk",
                         ".msi", ".com", ".scr", ".jar", ".vbs",
                         ".js", ".wsf", ".hta", ".reg")):
            raise RuntimeError(
                "refusing executable open target; launching an "
                "executable needs exact approval naming the "
                "resolved path (use the installed-app id instead)")
        return self._desktop_or_refuse(target)

    def _desktop_or_refuse(self, target: str):
        if self.desktop is None:
            raise RuntimeError(
                "desktop surface unavailable for "
                f"{target!r}: " + self.status())
        return self.desktop

    def status(self) -> str:
        return (f"browser={'attached' if self.browser else 'no'}, "
                f"desktop={'attached' if self.desktop else 'no'}")

    def observe(self):
        if self._active is None:
            raise RuntimeError("no surface attached: " + self.status())
        return self._active.observe()

    def open(self, target: str) -> None:
        self._active = self._for(target)
        self._active.open(target)

    def click(self, element) -> None:
        self._require().click(element)

    def type_text(self, element, text: str,
                  *, allow_submit_keys: bool = False) -> None:
        surface = self._require()
        import inspect as _inspect
        try:
            params = _inspect.signature(
                surface.type_text).parameters
        except (TypeError, ValueError):
            params = {}
        if "allow_submit_keys" in params:
            surface.type_text(element, text,
                              allow_submit_keys=allow_submit_keys)
        elif allow_submit_keys:
            raise RuntimeError(
                "attached surface cannot type confirmed submit "
                "keys safely")
        else:
            surface.type_text(element, text)

    def press_key(self, key: str) -> None:
        self._require().press_key(key)

    def scroll(self, direction: str = "down", amount: int = 3) -> None:
        self._require().scroll(direction, amount)

    def screenshot(self) -> str:
        return self._require().screenshot()

    def _require(self):
        if self._active is None:
            raise RuntimeError("no surface attached: " + self.status())
        return self._active


@dataclass
class SurfaceResult:
    surface: Optional[Any] = None
    status: Dict[str, Any] = field(default_factory=dict)


def make_surface(settings: Optional[Dict[str, Any]] = None, *,
                 platform: Optional[str] = None,
                 browser_factory: Optional[Callable[[str], Any]] = None,
                 desktop_factory: Optional[Callable[[], Any]] = None,
                 environ: Optional[Dict[str, str]] = None
                 ) -> SurfaceResult:
    """Win32-guarded real surface. Off Windows (or deps missing)
    returns surface=None with the exact reasons -- honest failure,
    tasks queue instead of pretending."""
    settings = settings or {}
    env = environ if environ is not None else os.environ
    plat = platform or sys.platform
    # Resolve the Chrome profile selection up front so status/UI
    # always label which profile JARVIS would use.
    from friday.actions.chrome_profiles import (
        ChromeProfileError, devtools_active_port,
        selection_from_settings)
    try:
        selection = selection_from_settings(settings)
        chrome_profile = selection.to_dict()
    except ChromeProfileError as exc:
        selection = None
        chrome_profile = {"mode": "unresolved", "label": str(exc),
                          "is_dedicated_fallback": False,
                          "never_chromium": True}
    status: Dict[str, Any] = {
        "platform": plat, "browser": "not_attempted",
        "desktop": "not_attempted", "errors": [],
        "extension_lane": EXTENSION_LANE_NOTE,
        "extension_lane_enabled": bool(
            settings.get("browser.extension_lane")),
        "chrome_profile": chrome_profile,
    }
    if plat != "win32" and browser_factory is None \
            and desktop_factory is None:
        status["browser"] = status["desktop"] = "unavailable"
        status["errors"].append(
            f"real Chrome/desktop surface needs Windows (this is "
            f"{plat}); laptop actions queue honestly")
        return SurfaceResult(None, status)

    browser = desktop = None
    # Endpoint order: explicit setting/env, then auto-connect
    # (DevToolsActivePort of the real profile), then the dedicated
    # fallback port only when that fallback was explicitly chosen.
    endpoint = (str(settings.get("browser.cdp_endpoint") or "")
                or env.get("JARVIS_CDP_ENDPOINT", ""))
    # Stream E/C: an explicit endpoint must prove it belongs to
    # the selected real profile (same check ChromeBridge does);
    # otherwise it could be another/dedicated profile mislabelled
    # as primary. Dedicated fallback keeps its labelled port.
    if endpoint and selection is not None and \
            not selection.is_dedicated_fallback:
        from urllib.parse import urlparse
        _auto = devtools_active_port(selection.user_data_dir)
        _want = _auto["port"] if _auto else None
        if _want is None or urlparse(endpoint).port != _want:
            status["browser"] = "unavailable"
            status["errors"].append(
                "explicit CDP endpoint does not match the "
                f"auto-connect endpoint of {selection.label}; "
                "refusing to attach to an unverified Chrome "
                "profile (allow remote debugging at "
                "chrome://inspect/#remote-debugging)")
            endpoint = ""
    autoconnect = None
    if not endpoint and selection is not None and \
            not selection.is_dedicated_fallback:
        autoconnect = devtools_active_port(selection.user_data_dir)
        if autoconnect:
            endpoint = autoconnect["endpoint"]
    if not endpoint and selection is not None and \
            selection.is_dedicated_fallback:
        endpoint = "http://127.0.0.1:9333"
    status["cdp_endpoint"] = endpoint
    status["autoconnect"] = bool(autoconnect)
    try:
        if selection is None:
            raise RuntimeError(chrome_profile["label"])
        if not endpoint:
            raise RuntimeError(
                f"no auto-connect endpoint for "
                f"{selection.label}; allow remote debugging at "
                "chrome://inspect/#remote-debugging in your real "
                "Chrome")
        if browser_factory is not None:
            browser = browser_factory(endpoint)
        else:
            from friday.human.surfaces import BrowserSurface
            browser = BrowserSurface.connect_cdp(
                endpoint, profile_label=selection.label,
                is_dedicated_fallback=
                selection.is_dedicated_fallback)
        status["browser"] = "attached" if browser else "unavailable"
    except Exception as exc:  # CDP not up yet is normal pre-launch
        status["browser"] = "unavailable"
        status["errors"].append(
            f"real Chrome ({chrome_profile.get('label')}): "
            f"{type(exc).__name__}: {exc} (allow auto-connect in "
            "your real Chrome, or explicitly choose the dedicated "
            "JARVIS fallback in Settings; never Chromium)")
    try:
        if desktop_factory is not None:
            desktop = desktop_factory()
        else:
            from friday.human.surfaces import DesktopSurface
            desktop = DesktopSurface()
        status["desktop"] = "attached" if desktop else "unavailable"
    except Exception as exc:
        status["desktop"] = "unavailable"
        status["errors"].append(
            f"desktop UIA: {type(exc).__name__}: {exc}")
    if browser is None and desktop is None:
        return SurfaceResult(None, status)
    surface = CompositeSurface(browser, desktop)
    status["attached"] = surface.status()
    return SurfaceResult(surface, status)


# ---------------------------------------------------------- router adapter
class RouterServiceAdapter:
    """Paste-key RouterService as the planner/bridge brain.

    Implements the legacy friday/models ModelRouter surface
    (get_available_providers + async complete) on top of the slice-6
    router, so every existing caller is powered by the keys the
    user pasted in Settings -- privacy/quota/lifecycle included.
    The legacy registry (env-key NVIDIA provider) is demoted: it is
    only consulted when explicitly passed as `legacy` and the
    paste-key router has no eligible candidate."""

    def __init__(self, router_service: Any, legacy: Any = None):
        self.service = router_service
        self.legacy = legacy
        self.local_models: Dict[str, List[str]] = {}

    # -- availability -------------------------------------------------
    def keyed_providers(self) -> List[str]:
        # Cheap: vault status only. providers_view() also runs
        # per-provider quota SQL, which made every simple answer
        # pay for a settings page.
        registry = getattr(self.service, "registry", None)
        vault = getattr(self.service, "vault", None)
        if registry is None or vault is None:
            # Compatibility with lightweight service doubles and
            # older RouterService shapes: providers_view is the
            # public contract, albeit more expensive.
            view = getattr(self.service, "providers_view", None)
            if not callable(view):
                return []
            return [row["id"] for row in view()
                    if row.get("id") and (
                        (row.get("key") or {}).get("saved")
                        or (row.get("key") or {}).get("state")
                        == "local")]
        out = []
        for spec in registry.all():
            status = vault.status(spec.id)
            if status.saved or status.state == "local":
                if spec.id.startswith("local-") and \
                        spec.id not in self.local_models and \
                        vault.local_present.get(
                            spec.id) is not True:
                    continue  # local only counts once detected
                out.append(spec.id)
        return out

    def get_available_providers(self) -> List[str]:
        # PrivacyRouter slot names ("local"/"gemini"/...) are legacy;
        # availability here means "the paste-key router can route".
        providers = self.keyed_providers()
        # Slot-name aliases only when that slot's provider is
        # actually keyed: claiming "local" with only a cloud key
        # would misroute personal work and lie in status views.
        aliases = []
        for slot in ("gemini", "cloudflare", "nvidia",
                     "openrouter", "sambanova"):
            if slot in providers:
                aliases.append(slot)
        if any(p.startswith("local-") for p in providers):
            aliases.append("local")
        return providers + [a for a in aliases if a not in providers]

    @property
    def available(self) -> bool:
        return bool(self.keyed_providers())

    # -- completion ---------------------------------------------------
    def complete_text(self, prompt: str = "", *,
                      role: str = "executor",
                      sensitivity: str = "personal",
                      system_prompt: Optional[str] = None,
                      command: str = "",
                      messages: Optional[list] = None,
                      language: str = "") -> Any:
        from friday.router.providers import Role, Sensitivity
        from friday.router.routing import RouteRequest
        if messages is None:
            messages = []
            if system_prompt:
                messages.append({"role": "system",
                                 "content": system_prompt})
            messages.append({"role": "user", "content": prompt})
        return self.service.router.execute(
            RouteRequest(role=Role(role),
                         sensitivity=Sensitivity(sensitivity),
                         command=command,
                         language=language), messages)

    def complete_text_stream(self, prompt: str = "", *,
                             role: str = "executor",
                             sensitivity: str = "personal",
                             system_prompt: Optional[str] = None,
                             messages: Optional[list] = None,
                             language: str = ""):
        from friday.router.providers import Role, Sensitivity
        from friday.router.routing import RouteRequest
        if messages is None:
            messages = []
            if system_prompt:
                messages.append({"role": "system",
                                 "content": system_prompt})
            messages.append({"role": "user", "content": prompt})
        yield from self.service.router.execute_stream(
            RouteRequest(role=Role(role),
                         sensitivity=Sensitivity(sensitivity),
                         language=language),
            messages)

    async def complete(self, prompt: str, *, capability: Any = None,
                       provider: Optional[str] = None,
                       model: Optional[str] = None,
                       max_tokens: int = 1024,
                       temperature: float = 0.7,
                       system_prompt: Optional[str] = None,
                       sensitivity: str = "personal",
                       **kwargs: Any):
        """Legacy ModelRouter.complete shape -> ModelResponse."""
        from friday.models.router import ModelResponse
        role = _role_for_capability(capability)
        result = self.complete_text(
            prompt, role=role, sensitivity=sensitivity,
            system_prompt=system_prompt)
        if result.ok and result.text:
            return ModelResponse(
                text=result.text, model_used=result.model,
                provider=result.provider,
                tokens_used=max(1, len(result.text) // 4))
        if self.legacy is not None and \
                getattr(self.legacy, "get_available_providers",
                        lambda: [])():
            return await self.legacy.complete(
                prompt, capability=capability, provider=provider,
                model=model, max_tokens=max_tokens,
                temperature=temperature, system_prompt=system_prompt)
        raise RuntimeError(
            result.detail or "no eligible paste-key provider; "
            "paste a free key in Settings -> Model providers "
            "(or start a local model)")

    def llm_callable(self) -> Callable[[str], str]:
        """Sync callable for bridge legacy slot (now router-backed)."""
        def call(prompt: str) -> str:
            result = self.complete_text(prompt, role="executor",
                                        sensitivity="personal")
            if result.ok and result.text:
                return result.text
            return ("[no model] " + (result.detail or
                    "paste a free provider key in Settings"))
        return call


def _role_for_capability(capability: Any) -> str:
    name = str(getattr(capability, "value", capability) or "").lower()
    if name in ("reasoning", "planning", "planner"):
        return "planner"
    if name in ("coding", "code"):
        return "coder"
    if name in ("vision",):
        return "vision"
    if name in ("embedding", "embeddings"):
        return "embeddings"
    if name in ("classification", "classifier"):
        return "classifier"
    return "executor"


# ---------------------------------------------------------- local models
LOCAL_TIERS = [
    # (min_ram_gb, ollama/llama.cpp model, context, note)
    (32, "qwen3.8:27b", 32768, "coding-strong; gemma4:26b alt"),
    (24, "gemma4:26b", 32768, "MoE memory = total params"),
    (16, "qwen3.5:9b", 16384, "vision+tools; gemma4:12b alt"),
    (8, "qwen3.5:4b", 8192, "gemma4 E4B tight alternative"),
    (0, "qwen3.5:4b", 4096, "smallest tier; expect slow"),
]
EMBEDDING_TIERS = ("embeddinggemma-2", "qwen3-embedding",
                   "bge-m3")
RERANKER = "qwen3-reranker"


def local_tier_for_ram(ram_gb: float) -> dict:
    try:
        ram_gb = float(ram_gb)
    except (TypeError, ValueError):
        ram_gb = 0.0
    if ram_gb != ram_gb or ram_gb < 0:  # NaN / negative: smallest
        ram_gb = 0.0
    for min_ram, model, ctx, note in LOCAL_TIERS:
        if ram_gb >= min_ram:
            return {"min_ram_gb": min_ram, "model": model,
                    "context_tokens": ctx, "note": note,
                    "embedding": EMBEDDING_TIERS[0],
                    "reranker": RERANKER,
                    "runtime": "llama.cpp v1.2 (primary) / Ollama",
                    "rule": "model file <=60% RAM at 8/16GB; raise "
                            "Ollama context explicitly (4K default)"}
    raise AssertionError("unreachable")


def detect_local_models(router_service: Any, *,
                        opener: Optional[Callable] = None,
                        timeout_s: float = 1.5) -> dict:
    """Probe llama.cpp/Ollama /v1/models; register real model ids
    into the registry (replacing generic local placeholders).
    Offline/absent is a normal honest state, never an error."""
    found: Dict[str, List[str]] = {}
    errors: Dict[str, str] = {}
    for provider_id in ("local-llamacpp", "local-ollama"):
        try:
            base = router_service.registry.base_url(provider_id)
        except Exception:
            continue
        try:
            if opener is not None:
                status, body = opener(base + "/models", timeout_s)
            else:
                req = urllib.request.Request(base + "/models")
                with urllib.request.urlopen(
                        req, timeout=timeout_s) as resp:
                    status, body = resp.status, resp.read().decode(
                        "utf-8", "replace")
            if status != 200:
                errors[provider_id] = f"HTTP {status}"
                try:
                    router_service.vault.set_local_present(
                        provider_id, False)
                except Exception:
                    pass
                continue
            data = json.loads(body)
            ids = [str(m.get("id")) for m in data.get("data", [])
                   if m.get("id")]
            if ids:
                found[provider_id] = ids
                _register_local_models(router_service, provider_id,
                                       ids)
                try:
                    router_service.vault.set_local_present(
                        provider_id, True)
                except Exception:
                    pass
            else:
                try:
                    router_service.vault.set_local_present(
                        provider_id, False)
                except Exception:
                    pass
        except Exception as exc:
            errors[provider_id] = f"{type(exc).__name__}: {exc}"
            try:
                router_service.vault.set_local_present(
                    provider_id, False)
            except Exception:
                pass
    return {"detected": found, "errors": errors,
            "available": bool(found)}


def make_memory_embedder(router_service: Any,
                         local_models: Optional[dict] = None):
    """Real local embedder for MemoryBrain, or None (honest
    hashing fallback, labelled as such in status).

    Only a detected loopback embedding model qualifies: personal
    memory text never goes to a cloud embedding endpoint from
    here, and NVIDIA trial is never used for personal data."""
    detected = {}
    if local_models:
        detected = local_models.get("detected", local_models) or {}
    for provider_id in ("local-llamacpp", "local-ollama"):
        ids = detected.get(provider_id) or []
        embed_ids = [m for m in ids if "embed" in m.lower()]
        if not embed_ids:
            continue
        try:
            base = router_service.registry.base_url(provider_id)
        except Exception:
            continue
        from friday.memory_brain.embeddings import HttpEmbedder
        try:
            return HttpEmbedder(base, embed_ids[0],
                                name=f"{embed_ids[0]}@local")
        except ValueError:
            continue
    return None


def _register_local_models(router_service: Any, provider_id: str,
                           model_ids: List[str]) -> None:
    from friday.router.providers import ModelSpec, Role
    specs = []
    for mid in model_ids:
        low = mid.lower()
        if "embed" in low:
            roles = (Role.EMBEDDINGS,)
        elif "rerank" in low:
            continue  # reranker is not a chat/embeddings candidate
        else:
            roles = (Role.PLANNER, Role.EXECUTOR, Role.ANSWER,
                     Role.CODER, Role.CLASSIFIER, Role.VISION)
        specs.append(ModelSpec(id=mid, roles=roles, context=32768,
                               modalities=("text", "image"),
                               quality=0.72, seed=False))
    if specs:
        router_service.registry.replace_models(provider_id, specs)


# ---------------------------------------------------------- cloud client
def make_cloud_client(panel: Any, *,
                      transport: Optional[Callable] = None) -> Any:
    """CloudQueueClient from profile settings + broker secret.
    Returns None (honest not_configured) unless enabled, URL set
    and the queue secret exists in the credential broker."""
    settings = panel.profile.settings or {}
    if not settings.get("cloud.queue_enabled"):
        return None
    url = str(settings.get("cloud.queue_url") or "").rstrip("/")
    from urllib.parse import urlparse as _urlparse
    _parsed = _urlparse(url)
    if _parsed.scheme != "https" or not _parsed.hostname or \
            _parsed.username or _parsed.password or \
            _parsed.query or _parsed.fragment:
        return None
    secret_box: Dict[str, Any] = {}

    def secret_provider() -> str:
        # Short TTL cache: a rotated queue secret is picked up
        # within a minute instead of never (forever-cache bug).
        now = time.monotonic()
        if secret_box.get("value") and \
                now - secret_box.get("at", 0) < 60:
            return secret_box["value"]
        handle = panel.broker.handle_for(
            "cloud-queue", "device-secret")
        got: List[str] = []
        # browser toggle governs broker injection; queue secret
        # injection is internal signing, gated on queue enable.
        ok = panel.broker.inject(
            handle, toggle="browser", sink=got.append)
        secret_box["value"] = got[0] if ok and got else ""
        secret_box["at"] = now
        return secret_box["value"]

    if not secret_provider():
        return None
    from friday.cloudqueue import CloudQueueClient, RequestSigner
    from urllib.parse import quote as _quote
    device_id = _quote(
        str(settings.get("cloud.device_id") or "jarvis-pc"),
        safe="")

    def https_transport(method, path, body, headers):
        # Send the exact signed body even for GET: the Worker
        # verifies the signature over the body hash, so dropping
        # it here would fail every pull in production.
        req = urllib.request.Request(
            url + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(
                    resp.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(raw or "{}")
            except ValueError:
                return exc.code, {"detail": raw[:300]}

    return CloudQueueClient(
        panel.cloud_queue,
        RequestSigner(device_id, secret_provider),
        transport or https_transport, enabled=True)


# ---------------------------------------------------------- lifecycle poll
class LifecyclePoller:
    """Idle catalogue polling: one provider per tick, round-robin,
    only keyed providers, never on the task path, kill-aware."""

    def __init__(self, router_service: Any, *,
                 interval_s: float = 6 * 3600,
                 kill: Any = None, clock: Callable[[], float] = time.time):
        self.service = router_service
        # One mechanism only: daemon maintenance calls
        # poll_once(). start() exists for standalone use and is
        # guarded so both can never run at once (duplicate
        # catalogue polls burning quota).
        self.interval_s = max(60.0, float(interval_s))
        self._poll_lock = threading.Lock()
        self.kill = kill
        self.clock = clock
        self.last_poll: Dict[str, float] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.results: List[dict] = []

    def due_providers(self, now: Optional[float] = None) -> List[str]:
        now = self.clock() if now is None else now
        due = []
        for view in self.service.providers_view():
            key = view.get("key") or {}
            if not (key.get("saved") or key.get("state") == "local"):
                continue
            if now - self.last_poll.get(view["id"], 0) >= \
                    self.interval_s:
                due.append(view["id"])
        return due

    def poll_once(self, now: Optional[float] = None) -> dict:
        if not self._poll_lock.acquire(blocking=False):
            return {"status": "already_polling", "polled": []}
        try:
            return self._poll_once_locked(now)
        finally:
            self._poll_lock.release()

    def _poll_once_locked(self, now: Optional[float] = None) -> dict:
        if self.kill is not None and getattr(self.kill, "tripped",
                                             False):
            return {"status": "killed", "polled": []}
        due = self.due_providers(now)
        if not due:
            return {"status": "idle", "polled": []}
        provider = due[0]  # one per tick: idle budget
        self.last_poll[provider] = self.clock() if now is None else now
        try:
            result = self.service.poll_catalogue(provider)
        except Exception as exc:
            result = {"provider": provider, "ok": False,
                      "detail": f"{type(exc).__name__}: {exc}"}
        self.results.append(result)
        del self.results[:-50]  # bounded idle bookkeeping
        return {"status": "polled", "polled": [provider],
                "result": result}

    def start(self, tick_s: float = 60.0) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.wait(tick_s):
                self.poll_once()

        self._thread = threading.Thread(
            target=loop, daemon=True, name="jarvis-lifecycle-poll")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and \
                thread is not threading.current_thread():
            thread.join(timeout=5.0)
        self._thread = None


def ram_gb() -> float:
    try:
        import psutil  # optional
        return psutil.virtual_memory().total / (1024 ** 3)
    except Exception:
        pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return pages * page_size / (1024 ** 3)
    except Exception:
        return 16.0
