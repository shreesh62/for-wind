"""JARVIS API Server — the one production launcher.

Every entrypoint converges here:
    python start_jarvis.py | python main.py
    python -m jarvis.api.server | python -m friday.api.server

Same host/port validation, same kernel decision (on unless
explicitly rolled back with JARVIS_USE_KERNEL_EXECUTION=0),
same cwd-independent env/data paths, same singular wiring:
PanelState first (profile, paste-key router, conversation,
profile memory), then kernel/bridge over that panel — never a
global cwd-relative FridayMemory or env-key operator.
"""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path
from friday.exc_note import exc_note
from friday.placeholder_keys import is_placeholder_key

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8801
_LOOPBACK = ("127.0.0.1", "localhost", "::1")


def _line_buffer_stdio() -> None:
    """Boot lines must be observable as they happen.

    When stdout is a pipe/file (supervisor, service, test
    harness -- the normal Windows launch), Python block-
    buffers it: the panel URL and "[✓] API: ready" sat in
    an 8 KB buffer past healthy and were lost entirely on
    terminate, so anything waiting on a READY line hung
    and boot diagnostics vanished (run32 coldboot).
    Line-buffer both streams; utf-8 so the ✓/⚠ markers
    survive a cp1252 Windows console/pipe.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8",
                               errors="replace",
                               line_buffering=True)
        except Exception:  # noqa: BLE001 - not all streams can
            pass


_DOTENV_FALLBACK_WARNED = False


def _parse_env_file_fallback(env_path: Path) -> dict:
    """Minimal .env parser for when python-dotenv is missing.

    Boot must not die with a raw ModuleNotFoundError traceback
    before main()'s friendly dependency guidance can run
    (prod3-a: a venv without dotenv, or HOME isolation hiding
    the user site, bricked every launcher). The fallback covers
    the shapes first-run writes and guides show: KEY=value,
    export KEY=value, quoted values, comments, blank lines.
    No interpolation: a ${...} value stays literal, exactly as
    a quoted dotenv value would. Bounded read: a multi-MB
    "env file" is corrupt config, not a reason to stall boot.
    """
    values: dict = {}
    try:
        with open(env_path, "rb") as fh:
            raw = fh.read(1024 * 1024 + 1)
    except OSError:
        return values
    if len(raw) > 1024 * 1024:
        print("[⚠] .env is over 1 MB; ignoring it as corrupt "
              "config (check JARVIS_ENV_FILE)")
        return values
    for line in raw.decode("utf-8-sig", "replace").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if text.startswith("export "):
            text = text[len("export "):].lstrip()
        name, sep, value = text.partition("=")
        name = name.strip()
        if not sep or not name or any(
                ch.isspace() for ch in name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] in ("'", '"') \
                and value.find(value[0], 1) > 0:
            # Quoted value, possibly followed by a comment:
            # '127.0.0.1' # loopback
            quote = value[0]
            value = value[1:value.find(quote, 1)]
            if quote == '"':
                value = value.replace("\\n", "\n") \
                    .replace("\\r", "\r") \
                    .replace('\\"', '"') \
                    .replace("\\\\", "\\")
        else:
            # Unquoted: a spaced # starts a comment.
            for marker in (" #", "\t#"):
                if marker in value:
                    value = value.split(marker, 1)[0].rstrip()
                    break
        values[name] = value
    return values


def load_env() -> None:
    """Load .env from a cwd-independent location.

    JARVIS_ENV_FILE wins; otherwise the project-root .env.
    Launching from another directory must not silently change
    which secrets are used.
    """
    override = os.getenv("JARVIS_ENV_FILE", "").strip()
    # Relative override resolves against the project root, not
    # the cwd, so launching elsewhere cannot silently swap
    # which secrets file is loaded.
    env_path = (Path(override) if Path(override).is_absolute()
                else PROJECT_ROOT / override) if override \
        else PROJECT_ROOT / ".env"
    if env_path.is_file():
        try:
            from dotenv import dotenv_values
        except ImportError:
            dotenv_values = None
        # One parse, applied by us below: load_dotenv()
        # re-read the file unguarded, so a binary/corrupt
        # .env crashed boot with a raw UnicodeDecodeError
        # traceback even though dotenv_values was guarded
        # (prod4-a). utf-8-sig: a BOM from a Windows editor
        # must not silently drop the first variable (often
        # REMOTE_API_KEY). Oversized is corrupt config on
        # both paths, not an unbounded read at boot.
        try:
            oversized = env_path.stat().st_size > 1024 * 1024
        except OSError:
            oversized = False
        if dotenv_values is None or oversized:
            if dotenv_values is None:
                global _DOTENV_FALLBACK_WARNED
                if not _DOTENV_FALLBACK_WARNED:
                    _DOTENV_FALLBACK_WARNED = True
                    print("[⚠] python-dotenv is not installed; "
                          "using the built-in .env parser. "
                          "Install with: pip install -r "
                          "requirements.txt")
            file_values = _parse_env_file_fallback(env_path)
        else:
            try:
                file_values = dotenv_values(
                    env_path, encoding="utf-8-sig")
            except Exception:
                # Corrupt/binary .env: the bounded fallback
                # parser still recovers the readable lines
                # instead of bricking every launcher.
                print("[⚠] .env could not be parsed as UTF-8; "
                      "using the built-in .env parser for "
                      "the readable lines")
                file_values = _parse_env_file_fallback(env_path)
        # A stale exported placeholder (change-me from a guide)
        # must not mask the real key first-run generated into
        # .env: the file never overrides the environment, so
        # drop placeholder exports the file can replace.  A real
        # exported value still wins over the file.
        for name, file_value in (file_values or {}).items():
            if not any(tag in name.upper() for tag in
                       ("KEY", "TOKEN", "SECRET")):
                continue
            current = os.environ.get(name)
            if current is not None and \
                    is_placeholder_key(current) and \
                    file_value and \
                    not is_placeholder_key(file_value):
                del os.environ[name]
        for name, file_value in (file_values or {}).items():
            if file_value is not None:
                os.environ.setdefault(name, file_value)


def resolve_host_port(host=None, port=None):
    """Resolve + validate host/port identically for all launchers.

    Returns (host, port) or raises ValueError with guidance.
    Strict: bool/float ports and hosts with whitespace or
    shell-ish characters are refused, not coerced/truncated.
    """
    if host is None:
        host = os.getenv("JARVIS_HOST") \
            or os.getenv("FRIDAY_HOST") or DEFAULT_HOST
    raw_port = port if port is not None else (
        os.getenv("JARVIS_PORT") or os.getenv("FRIDAY_PORT")
        or str(DEFAULT_PORT))
    # Never repr/str a huge int port: digit-cap ValueError
    # would replace the guidance with a crash.
    _shown = raw_port if isinstance(raw_port, str) \
        and len(raw_port) <= 32 else type(raw_port).__name__
    if isinstance(raw_port, bool) or \
            not isinstance(raw_port, (int, str)):
        raise ValueError(
            f"JARVIS_PORT={_shown!r} is not a valid port "
            f"(1-65535). Unset it to use the default "
            f"{DEFAULT_PORT}, or set JARVIS_PORT={DEFAULT_PORT + 1}.")
    if isinstance(raw_port, int):
        port_int = raw_port
    else:
        text_port = raw_port.strip()
        if not text_port.isascii() or not text_port.isdigit() \
                or len(text_port) > 5:
            raise ValueError(
                f"JARVIS_PORT={_shown!r} is not a valid port "
                f"(1-65535). Unset it to use the default "
                f"{DEFAULT_PORT}, or set "
                f"JARVIS_PORT={DEFAULT_PORT + 1}.")
        port_int = int(text_port)
    if not 1 <= port_int <= 65535:
        raise ValueError(
            f"JARVIS_PORT={_shown!r} is not a valid port "
            f"(1-65535). Unset it to use the default "
            f"{DEFAULT_PORT}, or set JARVIS_PORT={DEFAULT_PORT + 1}.")
    if not isinstance(host, str):
        # bool/int/bytes hosts are corrupt config, not a
        # hostname to coerce ("True" bound nothing real).
        raise ValueError(
            f"JARVIS_HOST must be text; unset it to use "
            f"{DEFAULT_HOST}.")
    host = host.strip()
    if host.endswith(".") and not host.endswith(".."):
        host = host[:-1]  # FQDN root dot: localhost. is localhost
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]  # bracketed IPv6 literal
    if len(host) > 253:
        raise ValueError(
            f"JARVIS_HOST is too long; unset it to use "
            f"{DEFAULT_HOST}.")
    if not host:
        raise ValueError("JARVIS_HOST must not be empty; unset "
                         f"it to use {DEFAULT_HOST}.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127
           or ch in "/\\@?#_%" for ch in host):
        raise ValueError(
            "JARVIS_HOST is not a valid host; unset "
            f"it to use {DEFAULT_HOST}.")
    if ":" in host:
        # A colon host must be a real IPv6 literal, not
        # "not:a:host" / "example.com:8801" garbage that
        # only fails later at bind time.
        import ipaddress
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise ValueError(
                "JARVIS_HOST is not a valid host; unset "
                f"it to use {DEFAULT_HOST}.") from None
    if ":" not in host and not all(
            label and len(label) <= 63
            and not label.startswith("-")
            and not label.endswith("-")
            # ASCII LDH labels only (punycode xn-- included):
            # fullwidth/homoglyph "localhost" spellings are
            # not the loopback name and must not bind as if
            # they were a configured hostname.
            and all(c.isascii() and (c.isalnum() or c == "-")
                    for c in label)
            for label in host.split(".")):
        raise ValueError(
            "JARVIS_HOST is not a valid host; unset "
            f"it to use {DEFAULT_HOST}.")
    if ":" not in host:
        labels = host.split(".")
        if all(label.isdigit() for label in labels) and not (
                len(labels) == 4 and all(
                    int(label) <= 255 for label in labels)):
            # 127.1 / 2130706433 are inet_aton loopback
            # shorthand, not hostnames: refusing avoids a
            # loopback bind misread as public (or vice versa).
            raise ValueError(
                "JARVIS_HOST is not a valid host; unset "
                f"it to use {DEFAULT_HOST}.")
    if host.lower() == "localhost":
        host = "localhost"
    return host, port_int


def _is_loopback_host(host) -> bool:
    """Loopback bind check: the whole 127.0.0.0/8 range and
    ::1/localhost, not just the exact default strings (a
    127.0.0.2 bind previously demanded a key as if public,
    while LOCALHOST was treated as non-loopback)."""
    host = str(host or "").strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if host in _LOOPBACK:
        return True
    import ipaddress
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return addr.is_loopback


def kernel_enabled() -> bool:
    """One kernel decision for every entrypoint: on by default,
    explicit rollback only (JARVIS_/FRIDAY_USE_KERNEL_EXECUTION=0).
    Previously only start_jarvis.py set the flag, so kernel
    execution silently depended on launch method."""
    for name in ("JARVIS_USE_KERNEL_EXECUTION",
                 "FRIDAY_USE_KERNEL_EXECUTION"):
        value = os.getenv(name)
        if value is not None:
            normalized = value.strip().lower()
            if normalized == "":
                continue  # empty is unset, legacy flag decides
            if normalized in ("0", "false", "no", "off"):
                return False
            if normalized not in ("1", "true", "yes", "on"):
                # Default-on preserved, but a typo'd rollback
                # must not silently enable: name the variable.
                # Never echo the value: a secret pasted into
                # the wrong variable must not land in logs.
                print(f"[⚠] {name} value not recognized; "
                      "kernel stays ON (use 0 to roll back, "
                      "1 to enable)")
            return True
    return True


def _acquire_instance_lock():
    """Take the per-profile instance lock before PanelState
    side effects (surface attach, voice autostart, DB/profile
    creation). Returns (lock, error, notices): lock held by
    us, or (None, message, notices) when another instance
    owns the profile — the caller then builds a degraded
    panel (no surface/voice side effects, scheduler stays
    with the owner). Notices carry any wrong-type state
    recovery the early ProfileStore already performed
    (profiles root restored as a file, prod19-a): that
    store is throwaway, so without the carry-over the
    quarantine happened silently and the panel booted
    with no degraded notice (suite56-a).
    Dry-run uses a throwaway profile: no lock needed.
    """
    if os.getenv("JARVIS_DRY_RUN") == "1" \
            or os.getenv("FRIDAY_DRY_RUN") == "1":
        return None, "", []
    notices = []
    try:
        from friday.daemon.lock import (
            AlreadyRunning, SingleInstanceLock)
        from friday.profile.store import ProfileStore
        # Explicit profile pin beats a stale profiles root
        # (same precedence as PanelState).
        root = None if os.getenv(
            "JARVIS_PROFILE_DIR", "").strip() else (
            os.getenv("JARVIS_PROFILES_ROOT") or None)
        store = ProfileStore(Path(root) if root else None)
        for _blocker, _dest in (
                getattr(store, "state_dir_recovered", None)
                or []):
            notices.append(
                f"{_blocker.name} was not a folder; "
                + (f"quarantined to {_dest.name} "
                   "(bytes preserved) and recreated "
                   "as a folder"
                   if _dest is not None else
                   "its other hardlink keeps the "
                   "data, so this name was unlinked "
                   "and recreated as a folder"))
        if getattr(store, "state_dir_error", ""):
            notices.append(store.state_dir_error)
        slug = store.active_profile() or (
            store.list_profiles() or ["default"])[0]
        lock_path = store.profile_dir(slug) / "daemon" \
            / "daemon.lock"
        lock = SingleInstanceLock(lock_path)
        try:
            lock.acquire()
            return lock, "", notices
        except AlreadyRunning as exc:
            return None, exc_note(exc), notices
    except Exception as exc:
        # Ownership unproven (sharing violation, IO failure,
        # corrupt storage): the caller serves degraded and
        # the daemon lifespan promotion loop retries, rather
        # than attaching a second surface/voice/kernel on
        # the guess that nobody else owns the profile.
        return None, \
            f"instance lock unavailable: {exc_note(exc)}", \
            notices


def _attach(kernel, label, fn, panel=None):
    """Guarded kernel attach: degrade with a named warning,
    never prevent startup, never fail silently. The
    warning also lands as a panel degraded notice
    (prod23-a): a console line nobody sees left the
    panel looking healthy with a kernel tier missing."""
    try:
        result = fn()
        print(f"[✓] Kernel: {label} active")
        return result
    except Exception as exc:  # noqa: BLE001 - degradation boundary
        print(f"[⚠] Kernel: {label} wiring skipped: "
              f"{exc_note(exc)}")
        if panel is not None:
            try:
                panel._add_degraded_notice(
                    f"kernel {label} wiring was skipped "
                    f"({type(exc).__name__}); that kernel "
                    "tier is unavailable this boot",
                    key=("kernel-attach", label))
            except Exception:  # noqa: BLE001
                pass
        return None


def _build_kernel(panel, singular_memory):
    """Kernel tree over the singular panel: paste-key/privacy
    router adapter (never the legacy env router), profile
    memory (never global FridayMemory), bounded kernel tiers
    under the profile dir (never cwd-relative friday_data/)."""
    from friday.kernel.kernel import CognitiveKernel
    from friday.kernel.execution import GoalExecutionRuntime
    from friday.kernel.memory_sink import MemorySink
    from friday.operator import Operator

    kernel_dir = Path(panel.profile_dir) / "kernel-memory"
    kernel_dir.mkdir(parents=True, exist_ok=True)
    # Profile-scoped event log (prod8-a): the kernel default
    # (~/.friday/events/session.jsonl) is global, so every
    # profile/person on the machine shared one event log and
    # checkpoint set, contradicting the profile-memory claim
    # and leaking goal history across profiles.
    kernel = CognitiveKernel(
        store_path=str(kernel_dir / "events.jsonl"))
    # Event-log linked/wrong-type heal (prod31-a) must
    # be a visible degraded notice, not a silent empty
    # restart of kernel history.
    _event_recovery = getattr(
        getattr(kernel, "_store", None),
        "last_recovery", "")
    if _event_recovery:
        try:
            panel._add_degraded_notice(
                _event_recovery,
                key=("events-recovery", _event_recovery))
        except Exception:  # noqa: BLE001
            pass
    bounded = {}

    def _reactive():
        from friday.kernel.reactive_loop import attach_reactive_loop
        from friday.memory.failure_memory import FailureMemory
        from friday.memory.capability_memory import CapabilityMemory
        from friday.memory.preference_memory import PreferenceMemory
        bounded["failure"] = FailureMemory(
            store_path=str(kernel_dir / "failure_memory.json"))
        bounded["capability"] = CapabilityMemory(
            store_path=str(kernel_dir / "capability_memory.json"))
        bounded["preference"] = PreferenceMemory(
            store_path=str(kernel_dir / "preference_memory.json"))
        attach_reactive_loop(
            kernel, failure_memory=bounded["failure"],
            capability_memory=bounded["capability"],
            preference_memory=bounded["preference"])
    _attach(kernel, "reactive loop", _reactive, panel)
    # Kernel JSON tiers quarantine corrupt files on
    # load, after PanelState boot collection ran
    # (prod23-a): surface each as a visible degraded
    # notice exactly once, contents preserved beside
    # the store, instead of a silent empty restart.
    try:
        panel._collect_quarantine_notices(
            extra=list(bounded.values()))
    except Exception as exc:  # noqa: BLE001
        print(f"[⚠] Kernel: quarantine notice "
              f"collection failed: {exc_note(exc)}")

    def _retrieval():
        from friday.memory.controller import build_retrieval_router
        kernel.retrieval_router = build_retrieval_router(
            singular_memory,
            failure_memory=bounded.get("failure"),
            capability_memory=bounded.get("capability"),
            preference_memory=bounded.get("preference"))
        print(f"    retrieval sources="
              f"{kernel.retrieval_router.source_count} tiers="
              f"{[t.value for t in kernel.retrieval_router.tiers()]}")
    _attach(kernel, "retrieval router (profile memory)", _retrieval, panel)

    def _reflection():
        from friday.cognition.reflection_layers import \
            attach_reflection_layers
        kernel.reflection_layers = attach_reflection_layers(kernel)
    _attach(kernel, "reflection layers", _reflection, panel)

    def _skill():
        from friday.learning.skill_pipeline import \
            attach_skill_pipeline
        kernel.skill_pipeline = attach_skill_pipeline(kernel)
    _attach(kernel, "skill evolution pipeline", _skill, panel)

    def _fingerprint():
        from friday.perception.fingerprint_monitor import \
            attach_fingerprint_monitor
        kernel.fingerprint_monitor = \
            attach_fingerprint_monitor(kernel)
    _attach(kernel, "environment fingerprint monitor", _fingerprint, panel)

    def _cognitive():
        from friday.cognition.state import CognitiveStateManager
        kernel.cognitive_state = CognitiveStateManager()
        kernel.cognitive_state.attach(kernel)
    _attach(kernel, "cognitive state manager", _cognitive, panel)

    def _preference():
        from friday.deliberation.preference_resolver import \
            attach_preference_resolver
        kernel.preference_resolver = attach_preference_resolver(
            kernel,
            preference_memory=bounded.get("preference"),
            retrieval_router=getattr(
                kernel, "retrieval_router", None),
            cognitive_state=getattr(
                kernel, "cognitive_state", None),
            failure_memory=bounded.get("failure"))
    _attach(kernel, "preference resolver", _preference, panel)

    def _operator_factory(goal_text: str):
        # Paste-key/privacy router + profile memory: kernel work
        # obeys the same provider/consent governance as panel
        # work. The legacy env-key ModelRouter is only an
        # adapter fallback, never the kernel operator's router.
        return Operator(
            model_router=panel.router_adapter,
            max_iterations=2,
            kernel=kernel,
            memory=singular_memory,
            settings_provider=lambda: dict(
                panel.profile.settings)
            if isinstance(panel.profile.settings, dict)
            else None)

    runtime = GoalExecutionRuntime(
        _operator_factory,
        memory_sink=MemorySink(singular_memory))
    kernel.register_runtime(runtime)
    kernel.start()
    # Boot scan found corrupt event-log lines (prod24-a):
    # visible panel notice exactly once, not a healthy
    # panel over lost kernel history. An unreadable log
    # degrades the same way.
    try:
        panel._collect_quarantine_notices(extra=[kernel])
        for _reason in kernel.health().get(
                "degraded_reasons", []):
            if isinstance(_reason, str) and _reason.startswith(
                    "event_log_unreadable"):
                panel._add_degraded_notice(
                    "the kernel event log could not be "
                    "read at boot, so earlier kernel "
                    "history is unavailable this boot; "
                    "the log file was left untouched",
                    key=("event-log-unreadable", _reason))
    except Exception as exc:  # noqa: BLE001
        print(f"[⚠] Kernel: event-log notice "
              f"collection failed: {exc_note(exc)}")
    print("[✓] Kernel: goal_execution runtime active")
    return kernel


def create_app():
    """Create the JARVIS API app with singular wiring."""
    _line_buffer_stdio()

    load_env()

    # Migrate API keys off plaintext .env reads into the vault.
    from friday.models.credentials import seed_vault_from_env
    seeded = seed_vault_from_env(("NVIDIA_API_KEY", "REMOTE_API_KEY"))
    if seeded:
        print(f"[✓] Vault: {seeded} secret(s) migrated from "
              "environment")

    from friday.api.app import create_jarvis_api
    from friday.api.singular import SingularMemory
    from friday.bridge import BridgeConfig, FridayBridge
    from friday.models.router import ModelRouter
    from friday.models.providers.nvidia_provider import NvidiaProvider

    # Legacy env-key router: adapter fallback only (paste-key
    # RouterService is primary). It is never handed directly to
    # an operator/kernel/bridge lane.
    legacy_router = ModelRouter()
    nvidia = NvidiaProvider()
    if nvidia.available:
        legacy_router.register_provider(nvidia)
        print(f"[✓] NVIDIA NIM (adapter fallback): "
              f"{len(nvidia.models)} models")

    if os.getenv("FRIDAY_ENABLE_LEGACY_PLAYWRIGHT") == "1":
        # Retired: the legacy Playwright session bypassed the
        # singular real-Chrome surface. Honest no-op.
        print("[⚠] FRIDAY_ENABLE_LEGACY_PLAYWRIGHT=1 ignored: "
              "legacy Playwright path retired; JARVIS uses the "
              "real-Chrome surface")
    print("[✓] Browser: real-Chrome desktop-control path")

    # Instance lock BEFORE PanelState side effects.
    instance_lock, lock_error, boot_notices = \
        _acquire_instance_lock()
    # Any lock failure (already running, Windows sharing
    # violation, lock IO failure) means single-instance
    # ownership is unproven: serve degraded with promotion
    # retry instead of crashing or double-attaching.
    second_instance = bool(lock_error)
    if lock_error:
        print(f"[⚠] Instance lock: {lock_error}")

    from friday.api.routes.panel import PanelState
    if second_instance:
        # Another instance owns surface/voice/scheduler for this
        # profile. Serve the panel degraded instead of attaching
        # a second surface/mic.
        previous = os.environ.get("JARVIS_NO_SURFACE")
        os.environ["JARVIS_NO_SURFACE"] = "1"
        try:
            panel = PanelState(model_router=legacy_router,
                               production=False,
                               defer_warmup=True)
        finally:
            if previous is None:
                os.environ.pop("JARVIS_NO_SURFACE", None)
            else:
                os.environ["JARVIS_NO_SURFACE"] = previous
        panel.daemon_lock_error = lock_error
        panel.second_instance = True
        panel.degraded_notices.append(
            "second instance: surface/voice/scheduler owned by "
            "the first JARVIS instance for this profile")
    else:
        try:
            panel = PanelState(model_router=legacy_router,
                               production=True,
                               defer_warmup=True)
        except Exception:
            if instance_lock is not None:
                instance_lock.release()
            raise
        if instance_lock is not None:
            # Hand the early lock to the daemon: lifespan
            # start(acquire_lock=True) sees it held, heartbeat
            # and stop() operate on this same lock object.
            panel.daemon.lock = instance_lock
    # Wrong-type recovery the early lock store performed
    # before PanelState existed (suite56-a): surface it
    # as a degraded notice, never a silent quarantine.
    for _notice in boot_notices:
        if _notice not in panel.degraded_notices:
            panel.degraded_notices.append(_notice)
    print(f"[panel] surface: {panel.surface_status}")
    print(f"[panel] keyed providers: "
          f"{panel.router_adapter.keyed_providers()}")
    print(f"[panel] local models: {panel.local_models}")
    print(f"[panel] cloud configured: "
          f"{panel.cloud_client is not None}")
    voice = getattr(panel, "voice_components", None)
    print(f"[panel] voice: "
          f"{voice.get('files') if isinstance(voice, dict) else 'unknown'}")
    print(f"[✓] Memory: profile-scoped "
          f"{panel.memory.counts()} (no global FridayMemory)")

    singular_memory = SingularMemory(panel)

    use_kernel = kernel_enabled() and not second_instance
    kernel = None
    if use_kernel:
        try:
            kernel = _build_kernel(panel, singular_memory)
        except Exception as exc:
            print(f"[⚠] Kernel execution wiring failed, using "
                  f"conversation/operator path: {exc_note(exc)}")
            try:
                panel._add_degraded_notice(
                    "kernel execution wiring failed "
                    f"({type(exc).__name__}); booted "
                    "degraded on the conversation/operator "
                    "path without the kernel",
                    key=("kernel-wiring",))
            except Exception:  # noqa: BLE001
                pass
            kernel = None
            use_kernel = False
    elif second_instance:
        print("[⚠] Kernel: skipped in second instance")
    else:
        print("[⚠] Kernel: disabled by explicit rollback "
              "(JARVIS_USE_KERNEL_EXECUTION=0)")

    bridge = FridayBridge(
        automation_services=None,
        state_cache=None,
        llm_callable=panel.router_adapter.llm_callable(),
        model_router=panel.router_adapter,
        config=BridgeConfig(
            use_kernel_execution=use_kernel),
        kernel=kernel,
        memory=singular_memory,
        settings_provider=lambda: dict(
            panel.profile.settings)
        if isinstance(panel.profile.settings, dict)
        else None)
    print("[✓] Bridge: JARVIS routing active")

    from friday.placeholder_keys import real_key_or_empty
    api_key = real_key_or_empty(os.getenv("REMOTE_API_KEY", ""))
    app = create_jarvis_api(
        bridge=bridge,
        memory=singular_memory,
        model_router=panel.router_adapter,
        panel=panel,
        api_key=api_key)
    # Warmup spawns in the app lifespan (after the server
    # socket binds), not here: spawning at create_app
    # return still starved uvicorn bind + first health on
    # slow Windows boots (run32 coldboot).
    app.state.instance_lock = instance_lock
    if api_key:
        print("[✓] API: ready (auth=enabled)")
    elif os.getenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "") == "1":
        print("[⚠] API: ready (auth=DISABLED by explicit "
              "local-only opt-in; set REMOTE_API_KEY to enable)")
    else:
        print("[⚠] API: ready (auth=fail-closed: REMOTE_API_KEY "
              "not set, authenticated routes will reject)")
    return app


def _port_refusal_message(host, port, exc) -> str:
    """Honest bind-refusal guidance.

    EADDRINUSE means a live listener (maybe JARVIS itself).
    EACCES on Windows usually means the port sits in a
    reserved/excluded range (Hyper-V/WSL dynamic ranges
    swallow whole blocks) or needs privilege -- telling
    the user to close the other app sends them hunting
    for a process that does not exist (run32 coldboot).
    """
    import errno
    alternative = (f"JARVIS_PORT={port + 1}." if port < 65535
                   else "a different JARVIS_PORT.")
    if getattr(exc, "errno", None) == errno.EACCES:
        return (f"JARVIS could not start: port {port} on "
                f"{host} was refused by the OS (on Windows "
                "it may be in a reserved/excluded port "
                "range). Start with " + alternative)
    return (f"JARVIS could not start: port {port} on {host} "
            f"is already in use. JARVIS may already be "
            f"running: open http://{host}:{port}/panel first. "
            "Otherwise close the other app or start with "
            + alternative)


class _BootStorageError(OSError):
    """OSError while building the app (profile/state storage),
    distinct from a bind OSError from uvicorn: a permission
    error creating the profile must not be reported as a
    reserved-port refusal just because both are EACCES."""


def start_server(host: str = None, port: int = None):
    """Start the JARVIS API server (validated host/port)."""
    import uvicorn
    _line_buffer_stdio()
    load_env()
    host, port = resolve_host_port(host, port)
    # Fail closed on exposure: never bind beyond localhost
    # without a key (checked after .env load, so a key that
    # only lives in .env counts).
    from friday.placeholder_keys import real_key_or_empty
    if not _is_loopback_host(host) and not real_key_or_empty(
            os.getenv("REMOTE_API_KEY", "")):
        raise SystemExit(
            "Refusing to bind non-localhost host without a "
            "real REMOTE_API_KEY (a template placeholder does "
            "not count). Run python packaging/first_run.py "
            "--no-input to generate one, or set REMOTE_API_KEY "
            "to a long random value.")
    # Record the actual bind so the panel Doctor reports the
    # real exposure, not just the configured default.  Only
    # after the refusal above: a refused start binds nothing,
    # so it must not leave the process claiming that host.
    os.environ["JARVIS_HOST"] = host
    print("=" * 50)
    print("  JARVIS API Server")
    print("=" * 50)
    try:
        app = create_app()
    except OSError as exc:
        # No strerror (bare OSError, message-only OSError):
        # the fallback diagnostic is the typed, redacted,
        # bounded exc_note, never the raw message alone --
        # a bare exception stringifies to "" (which layer
        # failed is erased) and a message-only one can carry
        # secrets/paths into the wrapped error's text.
        wrapped = _BootStorageError(
            exc.errno, exc.strerror or exc_note(exc),
            exc.filename)
        wrapped.original = exc
        raise wrapped from exc
    print(f"[🌐] Starting at http://{host}:{port}")
    if os.getenv("JARVIS_ENABLE_DOCS") == "1":
        print(f"[📖] Docs at http://{host}:{port}/docs")
    else:
        print("[📖] API docs disabled (set JARVIS_ENABLE_DOCS=1 "
              "to enable /docs)")
    # Bounded frames/concurrency at the transport too: the
    # legacy WS lane caps messages at 64 KB in-handler, but
    # uvicorn's 16 MB default buffered them first.
    # access_log off: uvicorn's access line includes the full
    # path+query, and the legacy WS lane still accepts
    # ?token=<api key> — that key must not land in logs.
    uvicorn.run(app, host=host, port=port, log_level="info",
                access_log=False,
                ws_max_size=65536, limit_concurrency=128)


_USAGE = (
    "usage: python start_jarvis.py   (no arguments)\n"
    "Host/port come from JARVIS_HOST/JARVIS_PORT; everything "
    "else is in the panel. See docs/QUICKSTART.md.")


def main(argv=None) -> int:
    """Single entrypoint behaviour for every launcher.

    Arguments are validated before any side effect (prod3-a):
    argv used to be ignored entirely, so `--help`, a typo'd
    `--prot 8802`, or any stray argument silently booted the
    full server (profile creation, daemon, surface) instead
    of answering or refusing. Unknown arguments are never
    echoed: a secret pasted on the command line must not land
    in terminal logs.

    argv=None means no arguments, never the host process's
    sys.argv (suite40): a programmatic/embedded call (daemon
    sidecar, supervisor, test harness) inheriting the host's
    arguments refused with "unknown argument(s)" and masked
    the specific env host/port guidance (bad port, occupied
    port) the caller actually needed. Every CLI launcher
    passes sys.argv[1:] explicitly, so command-line
    validation is unchanged through supported entries.
    """
    _line_buffer_stdio()
    args = [] if argv is None else argv
    if not isinstance(args, (list, tuple)) or not all(
            isinstance(a, str) for a in args):
        print("JARVIS could not start: invalid arguments.")
        print(_USAGE)
        return 2
    if list(args) in (["-h"], ["--help"]):
        print(_USAGE)
        return 0
    if args:
        print("JARVIS could not start: unknown argument(s); "
              "JARVIS takes no command-line arguments.")
        print(_USAGE)
        return 2
    if sys.version_info < (3, 11):
        print(f"JARVIS could not start: Python "
              f"{sys.version_info.major}.{sys.version_info.minor} "
              "is too old; JARVIS needs Python 3.12 (3.11 "
              "minimum).")
        return 2
    load_env()
    try:
        host, port = resolve_host_port()
    except ValueError as exc:
        print(f"JARVIS could not start: {exc_note(exc)}")
        print("Next steps (no code editing): see "
              "docs/QUICKSTART.md.")
        return 2
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    probe = socket.socket(family)
    if sys.platform != "win32":
        # Match uvicorn's bind semantics: without SO_REUSEADDR
        # a restart right after shutdown (update, crash
        # supervisor) refused its own port while the previous
        # connections sat in TIME_WAIT, even though the real
        # server would have bound fine. On POSIX reuse still
        # refuses a live listener, so a genuinely occupied
        # port is still caught. Windows reuse semantics
        # differ (it can shadow a live bind), so keep the
        # strict probe there.
        probe.setsockopt(socket.SOL_SOCKET,
                         socket.SO_REUSEADDR, 1)
    try:
        probe.bind((host, port))
    except OSError as exc:
        print(_port_refusal_message(host, port, exc))
        return 2
    finally:
        probe.close()
    try:
        import uvicorn  # noqa: F401  dependency probe; start_server re-imports
        from friday.api.routes.panel import PanelState  # noqa: F401  dependency probe
    except ImportError as exc:
        print(f"JARVIS could not start: a dependency is "
              f"missing ({exc.name or exc}). Install with: pip "
              "install -r requirements.txt (on Windows also -r "
              "requirements-windows.txt), using Python 3.12, "
              "then run this again.")
        return 2
    print(f"JARVIS panel: http://{host}:{port}/panel")
    print("First run: finish the wizard. A detected local "
          "chat model needs no key; otherwise paste a free "
          "NVIDIA or OpenRouter key in the Model providers "
          "section and press Test (saved is not green).")
    try:
        start_server(host=host, port=port)
    except _BootStorageError as exc:
        # Corrupt/unwritable state storage (profiles root is a
        # file, read-only profile dir, disk full during first
        # save) bricked boot with a raw traceback (prod5-a).
        # Same contract as every other boot refusal: named
        # cause, next step, exit 2, no traceback.
        print(f"JARVIS could not start: its profile/state "
              "storage is unusable ("
              f"{exc_note(getattr(exc, 'original', exc))}). "
              "Check "
              "that JARVIS_PROFILES_ROOT points at a writable "
              "folder (not a file) with free disk space, "
              "then run this again. See docs/QUICKSTART.md.")
        return 2
    except OSError as exc:
        # The probe above cannot reserve the port: another
        # process can take it during the (seconds-long) app
        # build. That is the same "already in use" outcome,
        # not a traceback after PanelState side effects.
        import errno
        if exc.errno not in (errno.EADDRINUSE,
                             errno.EACCES):
            raise
        print(_port_refusal_message(host, port, exc))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
