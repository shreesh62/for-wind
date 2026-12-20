"""Doctor: one plain-English health report from real facts.

The panel (``GET /api/panel/doctor``) and the CLI both feed this
the facts they can actually observe: configured bind/auth mode,
the nine toggles, model-provider key states (never key values),
the real Chrome profile selection/discovery, voice-model files
on disk (size, and sha256 when verified), the download job,
install kind, kill switch, audit chain, licence registry and
background capability report.

Honesty rules:
- Unknown facts say so (``warn``) instead of pretending ``ok``.
- Expected states are not warnings: no repair audit trail yet,
  running from source (no installer), voice models not
  downloaded yet is a plain optional todo, a download in
  progress is fine.
- ``fail`` is reserved for unsafe/broken integrity: exposed
  bind without auth, telemetry on, tampered audit chain,
  unwritable profile.
- Details are redacted and contain no secret values, only
  names, counts and states.

CLI:  python -m friday.hardening.doctor [--json]
      [--profile DIR] [--bind HOST] [--auth on|off|unknown]
      [--telemetry on|off] [--installer-signed yes|no|unknown]
Exit code 1 when any check fails, 0 otherwise (warns allowed).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

LOOPBACK = ("127.0.0.1", "localhost", "::1", "tauri.localhost")

_LABELS = {
    "bind": "Network exposure",
    "auth": "Panel sign-in (API key)",
    "telemetry": "Telemetry",
    "toggles": "What Jarvis may use",
    "providers": "Model providers",
    "chrome": "Real Chrome profile",
    "voice_models": "Voice models",
    "downloads": "Model download",
    "install": "Install and profile",
    "kill_switch": "Kill switch",
    "audit_chain": "Repair history",
    "ability_licences": "Refused abilities",
    "background_capabilities": "Background work",
    "installer_signing": "Installer signing",
    "offline_drill": "Working offline",
}


def _check(name: str, status: str, detail: str,
           next_step: str = "") -> dict:
    from friday.secrets_text import redact
    return {"name": name, "label": _LABELS.get(name, name),
            "status": status,
            "detail": redact(detail)[:400],
            "next_step": redact(next_step)[:300]}


def _providers_check(providers: list) -> dict:
    green, saved, red, local = [], [], [], []
    for prov in providers:
        if not isinstance(prov, dict):
            continue
        pid = str(prov.get("id") or prov.get("name") or "?")
        key = prov.get("key") if isinstance(
            prov.get("key"), dict) else {}
        state = str(key.get("state") or prov.get("state")
                    or "no_key")
        if state == "green":
            green.append(pid)
        elif state == "red":
            red.append(pid)
        elif prov.get("local_present") is True or (
                "local_present" not in prov and state == "local"):
            # A keyless local provider only counts when it was
            # actually detected; merely existing in the registry
            # (the vault seeds state="local" for every keyless
            # provider) is not a working route (no false ok).
            local.append(pid)
        elif key.get("saved") or state == "saved":
            saved.append(pid)
    if green:
        return _check(
            "providers", "ok",
            "Working model route: " + ", ".join(green)
            + (f". Also saved but not verified: "
               f"{', '.join(saved)}." if saved else "")
            + (f" Failing its key test: {', '.join(red)}."
               if red else ""))
    if local:
        return _check(
            "providers", "ok",
            "Local model available (" + ", ".join(local)
            + "); no cloud key needed for basic answers.")
    if saved or red:
        names = ", ".join(saved + red)
        return _check(
            "providers", "warn",
            f"A key is saved for {names} but no provider has "
            "passed its test yet, so Jarvis cannot rely on it "
            "for answers. A saved key is not the same as a "
            "working key.",
            "Press Test next to the provider in Settings, "
            "Model providers. Red usually means account "
            "verification or quota, not a broken install.")
    return _check(
        "providers", "warn",
        "No model provider key is saved yet. Commands and "
        "memory still work, but open-ended answers need a "
        "provider.",
        "Paste a free NVIDIA or OpenRouter key in Settings, "
        "Model providers, then press Test.")


def _chrome_check(chrome: dict) -> dict:
    mode = str(chrome.get("mode") or "primary")
    label = str(chrome.get("label") or "Primary real Chrome profile")
    error = str(chrome.get("selection_error") or "")
    if error or mode == "unresolved":
        return _check(
            "chrome", "warn",
            "The saved Chrome profile choice could not be "
            f"resolved ({error or label}). Jarvis will not "
            "guess a profile or fall back to Chromium.",
            "Pick your primary profile in Settings, "
            "Chrome profile.")
    if mode == "dedicated_fallback":
        return _check(
            "chrome", "warn",
            "Jarvis is using the dedicated fallback Chrome "
            "profile, which does not have your real profile's "
            "logins. This only happens when you chose it.",
            "Switch back to your primary profile in Settings, "
            "Chrome profile, if that was not intended.")
    if chrome.get("executable_found") is False:
        return _check(
            "chrome", "warn",
            "Google Chrome was not found on this device, so "
            "browser tasks cannot run. Jarvis never substitutes "
            "Chromium.",
            "Install Google Chrome, open it once, then pick "
            "your primary profile in Settings.")
    if chrome.get("profiles_found") == 0:
        return _check(
            "chrome", "warn",
            "Chrome is installed but no Chrome profile was "
            "discovered yet, so browser tasks are not ready.",
            "Open Chrome once so it creates your profile, "
            "then check Settings, Chrome profile.")
    auto = chrome.get("autoconnect_available")
    detail = f"Using your {label.lower()}."
    if auto is True:
        detail += " Auto-connect to your running Chrome is available."
    elif auto is False:
        detail += (" Auto-connect is not available yet; that "
                   "only affects attaching to an already-open "
                   "Chrome window.")
    return _check("chrome", "ok", detail)


def _voice_models_check(models: list) -> dict:
    by_status: Dict[str, list] = {}
    for model in models:
        if isinstance(model, dict):
            by_status.setdefault(
                str(model.get("status") or "missing"),
                []).append(str(model.get("id") or "?"))
    total = sum(len(v) for v in by_status.values())
    installed = by_status.get("installed", [])
    if total and len(installed) == total:
        verified = all(m.get("hash_verified") for m in models
                       if isinstance(m, dict))
        return _check(
            "voice_models", "ok",
            f"All {total} voice model files are downloaded"
            + (" and match their pinned checksums."
               if verified else
               " (sizes match; checksums are verified at "
               "download time)."))
    problems = []
    for status, wording in (
            ("corrupt", "damaged or incomplete on disk"),
            ("quarantined", "quarantined after a failed "
                            "checksum"),
            ("partial", "partly downloaded")):
        if by_status.get(status):
            problems.append(
                f"{', '.join(by_status[status])}: {wording}")
    missing = by_status.get("missing", [])
    if problems:
        return _check(
            "voice_models", "warn",
            "Voice is not ready. " + "; ".join(problems)
            + (f". Not downloaded yet: {', '.join(missing)}."
               if missing else "")
            + " Chat works without voice.",
            "Tap Download voice models in the Voice section; "
            "damaged files are replaced and partial files "
            "resume where they stopped.")
    return _check(
        "voice_models", "warn",
        "Voice models are not downloaded yet "
        f"({len(installed)} of {total} files present). "
        "Voice is optional; chat works without it.",
        "Tap Download voice models in the Voice section "
        "when you want voice.")


def _downloads_check(job: dict) -> Optional[dict]:
    status = str(job.get("status") or "idle")
    if status in ("running", "cancelling"):
        return _check(
            "downloads", "ok",
            f"Download {status}: {job.get('percent', 0)}% "
            f"({job.get('bytes_downloaded', 0)} of "
            f"{job.get('total_bytes', 0)} bytes). You can "
            "cancel it in the Voice section; partial files "
            "are kept for resume.")
    if status == "done":
        return _check("downloads", "ok",
                      "The last model download finished and "
                      "passed checksum verification.")
    if status == "idle" and not job.get("resumable"):
        return None        # nothing to report, not a warning
    detail = str(job.get("detail") or status)
    return _check(
        "downloads", "warn",
        f"The last model download did not finish ({status}): "
        f"{detail}",
        "Tap Resume in the Voice section to continue from "
        "the partial files instead of starting over.")


def _install_check(install: dict) -> dict:
    kind = str(install.get("kind") or "source")
    degraded = install.get("degraded_notices") or []
    if install.get("profile_writable") is False:
        return _check(
            "install", "fail",
            "Jarvis cannot write to its profile folder, so "
            "memory, settings and downloads will not save.",
            "Check the profile folder permissions and free "
            "disk space, then restart Jarvis.")
    if degraded:
        return _check(
            "install", "warn",
            "Jarvis started in a degraded state: "
            + "; ".join(str(d) for d in degraded)[:300],
            "Review the notice at the top of the panel; "
            "your memory and jobs were kept.")
    python = install.get("python_version")
    detail = ("Running from the installed app."
              if kind == "installer" else
              "Running from source on this machine; no "
              "installer is involved.")
    if python:
        detail += f" Python {python}."
    if install.get("profile_writable"):
        detail += " Profile folder is writable."
    return _check("install", "ok", detail)


def doctor_report(*, bind_host: str = "127.0.0.1",
                  auth_enabled: Optional[bool] = None,
                  auth_mode: Optional[str] = None,
                  telemetry_enabled: bool = False,
                  toggles: Optional[Dict[str, Any]] = None,
                  audit_path: Optional[Path] = None,
                  abilities: Optional[dict] = None,
                  background: Optional[list] = None,
                  installer_signed: Optional[bool] = None,
                  install: Optional[dict] = None,
                  providers: Optional[list] = None,
                  chrome: Optional[dict] = None,
                  voice_models: Optional[list] = None,
                  downloads: Optional[dict] = None,
                  kill_tripped: Optional[bool] = None,
                  local_model: bool = False,
                  queue_available: bool = False) -> dict:
    """Aggregate real checks into one JSON-serialisable dict.

    Every fact is injectable. Optional fact groups (providers,
    chrome, voice_models, downloads, install, kill_tripped)
    only produce a check when supplied, so the pure/CLI report
    never invents a warning for something it did not look at.
    """
    checks = []

    if bind_host in LOOPBACK:
        checks.append(_check(
            "bind", "ok",
            f"Jarvis only listens on this device ({bind_host}); "
            "it is not reachable from your network."))
    elif auth_enabled or auth_mode == "key":
        checks.append(_check(
            "bind", "warn",
            f"Jarvis is configured to listen beyond this "
            f"device ({bind_host}) with an API key set. Only "
            "keep this if you meant to reach it from elsewhere.",
            "Set JARVIS_HOST back to 127.0.0.1 if you only "
            "use Jarvis on this device."))
    else:
        checks.append(_check(
            "bind", "fail",
            f"Jarvis is configured to listen beyond this "
            f"device ({bind_host}) without an API key. "
            "Anyone on the network could try to control it; "
            "the server refuses this combination.",
            "Set REMOTE_API_KEY, or bind to 127.0.0.1."))

    if auth_mode == "key" or (auth_mode is None and auth_enabled):
        checks.append(_check(
            "auth", "ok",
            "An API key protects the panel and API. The key "
            "itself is never shown here."))
    elif auth_mode == "fail_closed_no_key":
        checks.append(_check(
            "auth", "warn",
            "No API key is set yet, so Jarvis refuses API "
            "connections (fail closed) rather than letting "
            "anyone in. The panel cannot fully connect until "
            "this is set up.",
            "Set REMOTE_API_KEY during setup, or explicitly "
            "allow unauthenticated local-only access."))
    elif auth_mode == "unauthenticated_local" or (
            auth_enabled is False and bind_host in LOOPBACK):
        checks.append(_check(
            "auth", "warn",
            "No API key: anyone who can reach this device's "
            "local panel port can use Jarvis. This is the "
            "explicit local-only opt-in.",
            "Set REMOTE_API_KEY before any remote access."))
    elif auth_enabled is None and auth_mode is None:
        checks.append(_check(
            "auth", "warn",
            "Doctor could not see the panel's sign-in state, "
            "so it cannot confirm the API key is set.",
            "Open the panel Doctor section for the live "
            "answer."))
    else:
        checks.append(_check(
            "auth", "fail",
            "The API key is off while Jarvis listens beyond "
            "this device.",
            "Set REMOTE_API_KEY immediately."))

    checks.append(_check(
        "telemetry", "fail" if telemetry_enabled else "ok",
        "Telemetry is on. Jarvis is meant to send no usage "
        "data; turn it off."
        if telemetry_enabled else
        "Telemetry is off; Jarvis sends no usage data."))

    if toggles is None:
        checks.append(_check(
            "toggles", "warn",
            "Doctor could not read what Jarvis is allowed to "
            "use.",
            "Open the panel Doctor section for the live "
            "answer."))
    else:
        enabled = sorted(k for k, v in toggles.items() if v)
        checks.append(_check(
            "toggles", "ok",
            "Allowed: " + (", ".join(
                k.replace("_", " ") for k in enabled)
                or "nothing yet")
            + ". Payments always ask first, whatever is on."))

    if providers is not None:
        checks.append(_providers_check(providers))
    if chrome is not None:
        checks.append(_chrome_check(chrome))
    if voice_models is not None:
        checks.append(_voice_models_check(voice_models))
    if downloads is not None:
        download_check = _downloads_check(downloads)
        if download_check is not None:
            checks.append(download_check)
    if install is not None:
        checks.append(_install_check(install))
    if kill_tripped is not None:
        checks.append(_check(
            "kill_switch", "warn" if kill_tripped else "ok",
            "The kill switch is on: Jarvis will not act "
            "until you reset it in the Safety section."
            if kill_tripped else
            "Kill switch is off; Jarvis can act within the "
            "permissions above.",
            "Reset it in Safety when you want Jarvis to "
            "act again." if kill_tripped else ""))

    if audit_path is not None and Path(audit_path).exists():
        from friday.hardening.core import verify_audit_chain
        audit = verify_audit_chain(Path(audit_path))
        checks.append(_check(
            "audit_chain", "ok" if audit.get("ok") else "fail",
            f"Repair history is intact "
            f"({audit.get('entries', 0)} recorded actions)."
            if audit.get("ok") else
            "Repair history does not verify: it was changed "
            "or damaged outside Jarvis. Do not trust it "
            "until this is investigated.",
            "" if audit.get("ok") else
            "Keep the file as evidence and check what "
            "modified it."))
    elif audit_path is not None:
        checks.append(_check(
            "audit_chain", "ok",
            "No repair actions have been recorded yet, so "
            "there is no history to verify. That is normal "
            "on a fresh install."))
    else:
        checks.append(_check(
            "audit_chain", "warn",
            "Doctor was not told where the repair history "
            "lives, so it could not verify it."))

    if abilities is None:
        try:
            from friday.abilities.registry import REJECTED
            abilities = {"rejected": REJECTED}
        except Exception:
            abilities = None
    if abilities is None:
        checks.append(_check(
            "ability_licences", "warn",
            "Doctor could not load the refused-abilities "
            "registry, so it cannot confirm those abilities "
            "stay refused."))
    else:
        rejected = abilities.get("rejected", {}) or {}
        checks.append(_check(
            "ability_licences", "ok" if rejected else "warn",
            f"{len(rejected)} abilities are refused for "
            "licence or owner reasons and stay unavailable."
            if rejected else
            "The refused-abilities registry is empty, which "
            "is not expected in this build."))

    if background is None:
        try:
            from friday.human.background import capability_report
            background = capability_report()
        except Exception:
            background = None
    if not background:
        checks.append(_check(
            "background_capabilities", "warn",
            "Doctor could not load the background-work "
            "capability report."))
    else:
        honest = [b for b in background
                  if isinstance(b, dict)
                  and b.get("feasible") in (False, "no")]
        checks.append(_check(
            "background_capabilities", "ok",
            f"{len(background)} background capabilities are "
            f"reported honestly; {len(honest)} cannot really "
            "run in the background and Jarvis says so instead "
            "of faking it."))

    install_kind = str((install or {}).get("kind") or "")
    if install_kind == "source":
        checks.append(_check(
            "installer_signing", "ok",
            "Running from source, so installer signing does "
            "not apply to this copy."))
    elif installer_signed is None:
        checks.append(_check(
            "installer_signing", "warn",
            "Doctor cannot confirm whether this installer "
            "was signed. Expect Windows SmartScreen prompts "
            "for an unsigned build; never disable Smart App "
            "Control or SmartScreen to install."))
    elif installer_signed:
        checks.append(_check(
            "installer_signing", "ok",
            "The installer is signed."))
    else:
        checks.append(_check(
            "installer_signing", "warn",
            "The installer is unsigned, so Windows may show "
            "SmartScreen prompts. Do not disable Smart App "
            "Control or SmartScreen to get past them."))

    from friday.hardening.core import offline_drill
    drill = offline_drill(local_model=local_model,
                          queue_available=queue_available)
    checks.append(_check(
        "offline_drill", "ok",
        "Without internet: " + str(drill.get("summary", ""))))

    status = ("fail" if any(c["status"] == "fail" for c in checks)
              else "warn" if any(c["status"] == "warn"
                                 for c in checks) else "ok")
    attention = [c["label"] for c in checks
                 if c["status"] != "ok"]
    summary = (
        "Everything doctor checked looks healthy."
        if status == "ok" else
        "Something needs fixing before Jarvis is safe to "
        "use: " + ", ".join(attention) + "."
        if status == "fail" else
        "Jarvis works, but "
        + ("one thing needs" if len(attention) == 1
           else f"{len(attention)} things need")
        + " attention: " + ", ".join(attention) + ".")
    return {"status": status, "summary": summary,
            "generated_at": time.time(), "checks": checks,
            "counts": {s: sum(1 for c in checks
                               if c["status"] == s)
                       for s in ("ok", "warn", "fail")}}


def _profile_facts(profile_dir: Path) -> dict:
    """Real facts from a profile folder for the CLI: toggles,
    voice-model files (checksum-verified), degraded profile."""
    facts: Dict[str, Any] = {}
    profile_file = profile_dir / "profile.toml"
    degraded = []
    if profile_file.is_file():
        try:
            import tomllib
            from friday.profile.model import TOGGLES, Profile
            data = tomllib.loads(
                profile_file.read_text(encoding="utf-8"))
            profile = Profile.from_dict(data)
            facts["toggles"] = {
                key: profile.is_enabled(key) for key in TOGGLES}
        except Exception as exc:
            degraded.append(
                f"profile.toml could not be read ({exc})")
    models_dir = profile_dir / "models"
    if models_dir.is_dir():
        try:
            from friday.onboarding import (ModelDownloader,
                                           default_download_specs)
            downloader = ModelDownloader(models_dir)
            facts["voice_models"] = [
                downloader.state(spec, verify=True)
                for spec in default_download_specs()]
        except Exception as exc:
            degraded.append(
                f"voice models could not be checked ({exc})")
    facts["install"] = {
        "kind": "source", "degraded_notices": degraded,
        "profile_writable": _writable(profile_dir)}
    return facts


def _writable(path: Path) -> bool:
    import os
    return path.is_dir() and os.access(path, os.W_OK)


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="Jarvis doctor: plain-English health check")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable output")
    parser.add_argument("--profile", default="",
                        help="profile dir (toggles, voice "
                             "models, repair history)")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--auth", choices=("on", "off", "unknown"),
                        default="unknown")
    parser.add_argument("--telemetry", choices=("on", "off"),
                        default="off")
    parser.add_argument("--installer-signed",
                        choices=("yes", "no", "unknown"),
                        default="unknown")
    args = parser.parse_args(argv)
    audit = None
    facts: Dict[str, Any] = {}
    if args.profile:
        profile_dir = Path(args.profile)
        audit = profile_dir / "repair" / "repair-audit.jsonl"
        facts = _profile_facts(profile_dir)
    report = doctor_report(
        bind_host=args.bind,
        auth_enabled={"on": True, "off": False}.get(args.auth),
        telemetry_enabled=args.telemetry == "on",
        audit_path=audit,
        installer_signed={"yes": True, "no": False}.get(
            args.installer_signed),
        **facts)
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        print(report["summary"])
        for check in report["checks"]:
            print(f"[{check['status']:4s}] {check['label']}: "
                  f"{check['detail']}")
            if check["next_step"]:
                print(f"       Next: {check['next_step']}")
        print("status:", report["status"])
    return 1 if report["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
