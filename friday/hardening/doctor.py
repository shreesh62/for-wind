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
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional
from friday.exc_note import exc_note

LOOPBACK = ("127.0.0.1", "localhost", "::1", "tauri.localhost")


def _invisible_format(text) -> bool:
    import unicodedata
    return any(unicodedata.category(c) == "Cf"
               or c in "\u034f\u180e" for c in str(text))


def _is_loopback(host) -> bool:
    """True for any loopback spelling: 127.0.0.0/8, ::1,
    IPv4-mapped loopback, localhost with trailing dot."""
    if not isinstance(host, str):
        return False
    text = host.strip().lower().strip("[]").rstrip(".")
    if text in LOOPBACK:
        return True
    try:
        import ipaddress
        addr = ipaddress.ip_address(text)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    return addr.is_loopback or \
        (mapped is not None and mapped.is_loopback)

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
    "import_health": "Module import health",
}


def _check(name: str, status: str, detail: str,
           next_step: str = "") -> dict:
    from friday.secrets_text import redact

    def _bounded(text, limit):
        # Doctor output is JSON-encoded for the panel
        # and printed by the CLI: a notice carrying a
        # lone surrogate crashed the UTF-8 encode, and
        # raw ANSI/NUL/newlines spoofed extra lines
        # (prod25-a). One inert space per bad char.
        text = "".join(
            ch if not (ord(ch) < 0x20
                       or 0x7F <= ord(ch) <= 0x9F
                       or 0xD800 <= ord(ch) <= 0xDFFF)
            else " " for ch in str(text))
        text = redact(text)
        if len(text) <= limit:
            return text
        # Truncation is named with its size, never a bare
        # ellipsis (prod24-a): a capped detail silently
        # dropped whole degraded notices / warnings past
        # the cut, so the reader could not tell anything
        # was missing or how much.
        marker = (f"\u2026 [truncated: "
                  f"{len(text)} chars total, rest not shown]")
        return text[:max(0, limit - len(marker))].rstrip() \
            + marker

    return {"name": name, "label": _LABELS.get(name, name),
            "status": status,
            "detail": _bounded(detail, 400),
            "next_step": _bounded(next_step, 300)}


def _providers_check(providers: list,
                     local_probe_status: str = "") -> dict:
    from friday.router.providers import (
        row_chat_available, row_is_local, row_keyed_chat)
    green, saved, red, local = [], [], [], []
    local_nonchat, not_ready, local_unknown = [], [], []
    if not isinstance(providers, list):
        return _check(
            "providers", "warn",
            "Provider facts are corrupt, so whether a chat "
            "provider works is unknown, not ok.",
            "Open the Model providers section.")
    corrupt_rows = 0
    probe = str(local_probe_status or "").strip().lower()
    probe_unknown = probe in ("probing", "error", "not_probed")

    def _groq_identity(prov) -> bool:
        # Every identity spelling (crazy293): canon-key
        # variants (baseUrl), host/display_name/label
        # fields and the model ids themselves. Groq is
        # never a working free/local route.
        from friday.router.providers import (
            model_id_is_groq, provider_identity_has)
        # Identity keys anywhere in the row (crazy328):
        # publisher/owner/service/platform/backend/source
        # spellings, nested meta/config identity, a
        # models-dict value's provider and a model's
        # slug/owner/served_by are the same publisher
        # however clean the top-level id/url look. Bounded
        # recursion; non-identity text (detail/notes) is
        # not identity and stays unscanned.
        _identity_keys = {
            "id", "name", "display_name", "label",
            "provider", "host", "hostname",
            "base_url", "api_base", "url", "endpoint",
            "endpoint_url", "base",
            "provider_id", "slug", "vendor",
            "company", "brand", "title", "api_url",
            "api_host", "domain", "origin",
            "website", "homepage", "server", "upstream",
            "publisher", "owner", "organization",
            "organisation", "provider_name", "service",
            "service_name", "platform", "backend",
            "gateway", "source", "developer", "maker",
            "channel", "served_by", "hosted_by",
            "model_provider", "upstream_provider",
            # crazy346 identity spellings: author/
            # maintainer/creator/operator/distributor,
            # inference/llm/api provider, powered/provided/
            # owned/created/built/supplied/offered/run/
            # operated/managed-by, engine/runtime/hosting,
            # x-provider and corporate-entity fields name
            # the same publisher (detail/notes stay
            # unscanned non-identity text).
            "author", "maintainer", "creator", "operator",
            "distributor", "reseller", "partner",
            "affiliate", "subsidiary", "division", "group",
            "team", "entity", "firm", "legal_entity",
            "parent_company", "holding_company", "licensor",
            "copyright_holder", "copyright", "attribution",
            "originator", "founder", "inference_provider",
            "llm_provider", "api_provider", "model_host",
            "powered_by", "provided_by", "owned_by",
            "created_by", "built_by", "supplied_by",
            "offered_by", "run_by", "operated_by",
            "managed_by", "engine", "runtime", "hosting",
            "deployment", "x_provider", "via", "route"}
        values = []
        _budget = [2000]

        def _collect(node, depth):
            if depth > 4 or _budget[0] <= 0:
                return
            _budget[0] -= 1
            if isinstance(node, dict):
                for key_name, value in list(
                        node.items())[:100]:
                    canon_key = re.sub(
                        r"[^a-z0-9]+", "_",
                        re.sub(r"(?<=[a-z0-9])(?=[A-Z])",
                               "_", str(key_name)).lower()
                    ).strip("_")
                    if canon_key in _identity_keys:
                        if isinstance(value, str):
                            values.append(value)
                        elif isinstance(value, (list, tuple)):
                            # A list-valued identity field
                            # (provider: ["groq"]) names the
                            # same publisher (crazy346).
                            values.extend(
                                v for v in value
                                if isinstance(v, str))
                    _collect(value, depth + 1)
            elif isinstance(node, (list, tuple)):
                for item in list(node)[:1000]:
                    _collect(item, depth + 1)

        _collect(prov, 0)
        if provider_identity_has("groq", *values):
            return True
        models = prov.get("models")
        if isinstance(models, dict):
            # A models dict keyed by id names the model
            # in the key, not in a row.
            return any(model_id_is_groq(k)
                       for k in list(models)[:1000])
        if isinstance(models, list):
            for m in models[:1000]:
                if not isinstance(m, dict) and \
                        model_id_is_groq(
                            getattr(m, "id", None)):
                    return True
        return False
    for prov in list(providers)[:100]:
        if not isinstance(prov, dict):
            corrupt_rows += 1
            continue
        # Bounded id: one huge id truncated the whole detail
        # and cut the non-blocking warnings off an ok check.
        # Redact the head before bounding so a secret-shaped
        # id cannot leak a fragment past the cut.
        from friday.secrets_text import redact as _redact_id
        pid = _redact_id(
            str(prov.get("id") or prov.get("name") or "?")
            [:4000])[:80]
        key = prov.get("key") if isinstance(
            prov.get("key"), dict) else {}
        state = str(key.get("state") or prov.get("state")
                    or "no_key")
        # Embed/rerank-only evidence never counts as a chat
        # route, green key test or not.
        chat = row_chat_available(prov)
        nonchat_evidence = (
            prov.get("chat_available") is False
            or (isinstance(prov.get("models"), list)
                and not chat))
        if state == "not_ready" or prov.get("config_error"):
            # Saved key, unresolved endpoint config (e.g.
            # Cloudflare without account id): Test cannot
            # fix it, the named config detail can. It never
            # counts as a route, and never blocks a working
            # local/green route (warning below).
            config_error = prov.get("config_error")
            from friday.secrets_text import redact as _redact_d
            detail = _redact_d(str(key.get("detail") or (
                config_error.get("detail")
                if isinstance(config_error, dict) else None)
                or "provider configuration incomplete")
                [:4000])[:300]
            if key.get("saved") is True:
                not_ready.append(f"{pid}: {detail}")
            elif config_error:
                # A config error with no saved key was dropped
                # silently; it is a warning beside any route.
                corrupt_rows += 1
        elif row_is_local(prov) and row_keyed_chat(prov):
            # A keyless local provider only counts when a
            # chat model was actually detected; merely
            # existing in the registry (the vault seeds
            # state="local" for every keyless provider) or
            # serving only embeddings is not a working
            # chat route (no false ok). Probing/error/
            # not-yet-probed is unknown, never ok, matching
            # the setup checklist.
            if _groq_identity(prov):
                red.append(pid)
            elif probe_unknown:
                local_unknown.append(pid)
            else:
                local.append(pid)
        elif state == "green" and key.get("saved") is True \
                and not nonchat_evidence \
                and not (row_is_local(prov) and not chat):
            # A local "green" with no chat-model evidence
            # (legacy presence-only row) is unknown, not a
            # working route; cloud green is key-test evidence.
            # Groq identity (crazy276) is never a working
            # free route, green key test or not: id, name or
            # a proxy base-url path naming Groq is refused
            # everywhere else, so doctor must not call setup
            # ready on it.
            if _groq_identity(prov):
                red.append(pid)
            else:
                green.append(pid)
        elif state == "red" and not row_is_local(prov):
            red.append(pid)
        elif row_is_local(prov) and (
                prov.get("local_present") is True
                or str(prov.get("status") or "").strip().lower()
                in ("probing", "not_probed", "error")):
            # Presence without chat evidence splits honestly:
            # embed/rerank evidence is non-chat; a bare
            # presence claim, seed placeholders, or a probe
            # still running is unknown/not chat-ready, never
            # fabricated as embedding-only or available.
            models = prov.get("models")
            listed = [m for m in models
                      if not (isinstance(m, dict)
                              and m.get("seed") is True)] \
                if isinstance(models, list) else []
            nonchat = bool(listed) or (
                prov.get("chat_available") is False
                and (prov.get("embedding_available") is True
                     or prov.get("reranker_available")
                     is True))
            if nonchat:
                local_nonchat.append(pid)
            else:
                local_unknown.append(pid)
        elif key.get("saved") is True or state == "saved":
            saved.append(pid)
    # Non-blocking warnings beside a working route: named,
    # with the exact fix, but they do not change ok -> warn
    # and do not block setup readiness.
    warnings = []
    if corrupt_rows:
        warnings.append(
            f"Non-blocking warning: {corrupt_rows} corrupt "
            "provider row(s) could not be read.")
    if len(providers) > 100:
        warnings.append(
            "Non-blocking warning: provider list truncated to "
            "the first 100 rows for this check.")
    if not_ready:
        warnings.append(
            "Non-blocking warning: saved but not ready: "
            + "; ".join(not_ready) + ".")
    if saved:
        warnings.append(
            "Also saved but not verified: "
            + ", ".join(saved) + ".")
    if red:
        warnings.append(
            "Failing its key test: " + ", ".join(red) + ".")
    warning_next = (
        "Optional fix: fix the named provider setting in "
        "the Settings section, then press Test in the "
        "Model providers section. Chat already works, so "
        "this does not block setup."
        if not_ready else
        "Optional: press Test in the Model providers "
        "section if you want that cloud route too; it "
        "does not block setup."
        if saved or red else "")
    if green or local:
        parts = []
        if local:
            parts.append(
                "Local chat model detected ("
                + ", ".join(local)
                + "); no cloud key needed for basic answers")
        if green:
            parts.append(
                "Working green cloud route: "
                + ", ".join(green))
        return _check(
            "providers", "ok",
            ". ".join(parts) + "."
            + ((" " + " ".join(warnings)) if warnings else ""),
            warning_next)
    if warnings and not (green or local):
        nonchat_prefix = " " + " ".join(warnings)
    else:
        nonchat_prefix = ""
    nonchat_note = (
        f" A local embedding/reranker-only model is detected "
        f"({', '.join(local_nonchat)}); it helps memory search "
        "but does not answer chat questions, so a chat "
        "provider is still needed."
        if local_nonchat else "")
    probe_note = ""
    if probe == "probing":
        probe_note = (
            " Still checking for a local chat model, so "
            "whether one is available is unknown yet, not "
            "absent; setup is not ready on local alone yet.")
    elif probe == "error":
        probe_note = (
            " The local-model check failed, so whether a "
            "local chat model is available is unknown, not "
            "absent.")
    elif probe == "not_probed":
        probe_note = (
            " Local chat models have not been checked yet, "
            "so local availability is unknown.")
    if local_unknown and probe_unknown:
        probe_note += (
            " A local chat row exists ("
            + ", ".join(local_unknown)
            + ") but detection has not confirmed it.")
    elif local_unknown:
        # Bare presence/seed/probing row with no chat-model
        # evidence (legacy rows included): unknown, never
        # fabricated as embedding-only or available.
        nonchat_note += (
            f" A local model server is reported present "
            f"({', '.join(local_unknown)}) but with no "
            "chat-model evidence, so local chat is "
            "unknown/not chat-ready until a probe finds a "
            "chat model.")
    if not_ready and not saved and not red:
        return _check(
            "providers", "warn",
            "A key is saved but the provider is not ready: "
            + "; ".join(not_ready) + nonchat_note + probe_note
            + nonchat_prefix,
            "Fix the named provider setting in the Settings "
            "section, then press Test in the Model providers "
            "section; Test alone cannot fix unresolved "
            "provider configuration. A detected local chat "
            "model or another green provider would also "
            "satisfy setup.")
    if saved or red:
        names = ", ".join(saved + red)
        return _check(
            "providers", "warn",
            f"A key is saved for {names} but no provider has "
            "passed its test yet, so Jarvis cannot rely on it "
            "for answers. A saved key is not the same as a "
            "working key." + nonchat_note + probe_note
            + nonchat_prefix,
            "Press Test next to the provider in the Model "
            "providers section, or use a detected local chat "
            "model. Red usually means account verification "
            "or quota, not a broken install.")
    return _check(
        "providers", "warn",
        "No green cloud key and no detected local chat model "
        "yet. Commands and memory still work, but open-ended "
        "answers need a chat provider." + nonchat_note
        + probe_note + nonchat_prefix,
        "Paste a free NVIDIA or OpenRouter key in the Model "
        "providers section, then press Test, or start a "
        "local chat model and reopen setup once it is "
        "detected.")


def _chrome_check(chrome: dict) -> dict:
    if not isinstance(chrome, dict):
        return _check(
            "chrome", "warn",
            "Chrome profile facts are corrupt, so browser "
            "readiness is unknown.",
            "Pick your primary profile in the Chrome profile section.")
    mode = chrome.get("mode")
    label = str(chrome.get("label") or "Primary real Chrome profile")
    error = str(chrome.get("selection_error") or "")
    if chrome.get("error") or chrome.get("errors") or (
            "autoconnect_available" in chrome
            and not isinstance(
                chrome.get("autoconnect_available"), bool)) or (
            "label" in chrome and (
                not isinstance(chrome.get("label"), str)
                or not chrome.get("label", "").strip()
                or len(label) > 200
                or _invisible_format(label)
                or any(ord(c) < 0x20 or ord(c) == 0x7f
                       for c in label))):
        # An error beside a primary mode, a junk
        # auto-connect fact, or a spoofed label is not a
        # verified Chrome profile.
        return _check(
            "chrome", "warn",
            "Chrome profile facts are contradictory, so "
            "browser readiness is unknown.",
            "Check the Chrome profile section.")
    if error or mode == "unresolved":
        return _check(
            "chrome", "warn",
            "The saved Chrome profile choice could not be "
            f"resolved ({error or label}). Jarvis will not "
            "guess a profile or fall back to Chromium.",
            "Pick your primary profile in the Chrome "
            "profile (real Chrome only) section.")
    if mode not in ("primary", "dedicated_fallback", "unresolved"):
        return _check(
            "chrome", "warn",
            "The Chrome profile mode is unknown, so Jarvis cannot "
            "confirm which profile it would use.",
            "Pick your primary profile in the Chrome profile section.")
    if mode == "dedicated_fallback":
        return _check(
            "chrome", "warn",
            "Jarvis is using the dedicated fallback Chrome "
            "profile, which does not have your real profile's "
            "logins. This only happens when you chose it.",
            "Switch back to your primary profile in the "
            "Chrome profile (real Chrome only) section, if "
            "that was not intended.")
    if "executable_found" in chrome and not isinstance(
            chrome.get("executable_found"), bool):
        return _check(
            "chrome", "warn",
            "Chrome discovery facts are corrupt, so Jarvis "
            "cannot confirm Chrome is installed.",
            "Check the Chrome profile section.")
    if "profiles_found" in chrome and (
            isinstance(chrome.get("profiles_found"), bool)
            or not isinstance(chrome.get("profiles_found"), int)
            or not 0 <= chrome.get("profiles_found") <= 1000):
        return _check(
            "chrome", "warn",
            "Chrome profile discovery facts are corrupt, so "
            "browser readiness is unknown.",
            "Check the Chrome profile section.")
    if mode is None or "executable_found" not in chrome \
            or "profiles_found" not in chrome:
        # Missing discovery facts are unknown, not a
        # working Chrome profile: an empty facts dict once
        # reported "using your primary profile" ok.
        return _check(
            "chrome", "warn",
            "Chrome discovery facts are missing, so browser "
            "readiness is unknown.",
            "Check the Chrome profile section.")
    if chrome.get("executable_found") is False:
        return _check(
            "chrome", "warn",
            "Google Chrome was not found on this device, so "
            "browser tasks cannot run. Jarvis never substitutes "
            "Chromium.",
            "Install Google Chrome, open it once, then pick "
            "your primary profile in the Chrome profile "
            "(real Chrome only) section.")
    if chrome.get("profiles_found") == 0 and not isinstance(
            chrome.get("profiles_found"), bool):
        return _check(
            "chrome", "warn",
            "Chrome is installed but no Chrome profile was "
            "discovered yet, so browser tasks are not ready.",
            "Open Chrome once so it creates your profile, "
            "then check the Chrome profile (real Chrome "
            "only) section.")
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
    if not isinstance(models, list):
        return _check(
            "voice_models", "warn",
            "Voice model facts are corrupt, so voice "
            "readiness is unknown, not ok.",
            "Check the Voice section.")
    if len(models) > 100:
        # Truncating the list would report the first 100 as
        # the whole set.
        return _check(
            "voice_models", "warn",
            "Too many voice model rows to verify in full; "
            "voice readiness is unknown, not ok.",
            "Check the Voice section.")
    by_status: Dict[str, list] = {}
    corrupt_rows = 0
    _seen_ids = set()
    for model in list(models)[:100] if isinstance(models, list) else []:
        _mid = model.get("id") if isinstance(model, dict) else None
        _status = str(model.get("status") or "missing") \
            if isinstance(model, dict) else ""
        _bytes = model.get("bytes_present") \
            if isinstance(model, dict) else None
        _total_b = model.get("total_bytes") \
            if isinstance(model, dict) else None
        _percent = model.get("percent") \
            if isinstance(model, dict) else None
        _contradiction = (
            not isinstance(_mid, str)
            or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]*", _mid or "")
            or _mid.casefold() in _seen_ids
            or (_status == "installed" and (
                # Installed with no/zero/string size facts
                # is unknown, not "sizes match".
                not isinstance(_bytes, int)
                or isinstance(_bytes, bool)
                or not isinstance(_total_b, int)
                or isinstance(_total_b, bool)
                or _bytes <= 0 or _bytes != _total_b
                or ("percent" in model
                    and _percent != 100
                    and _percent != 100.0))))
        if isinstance(_mid, str) and _mid:
            _seen_ids.add(_mid.casefold())
        if isinstance(model, dict) and _status in (
                "installed", "missing", "corrupt",
                "quarantined", "partial") \
                and not _contradiction:
            by_status.setdefault(_status, []).append(_mid)
        else:
            # A non-dict/unknown-status/duplicate/contradictory
            # row dropped silently let the remaining rows
            # report all-installed ok.
            corrupt_rows += 1
    if corrupt_rows:
        return _check(
            "voice_models", "warn",
            "Voice model facts are corrupt or unknown for "
            f"{corrupt_rows} row(s), so voice readiness is "
            "unknown, not ok.",
            "Check the Voice section.")
    if any(isinstance(m, dict) and (
            m.get("error") or m.get("errors")
            or m.get("failed") is True
            or m.get("checksum_failed") is True
            or ("hash_verified" in m and not isinstance(
                m.get("hash_verified"), bool))
            or ("failed" in m and not isinstance(
                m.get("failed"), bool))
            or ("checksum_failed" in m and not isinstance(
                m.get("checksum_failed"), bool)))
           for m in models):
        # Installed beside an explicit error/checksum
        # failure is not verified-ready voice.
        # (hash_verified=False alone means "not hashed in
        # this pass", the established cheap-state meaning.)
        return _check(
            "voice_models", "warn",
            "A voice model file reports an error or failed "
            "checksum, so voice readiness is not verified.",
            "Tap Download voice models in the Voice section "
            "to replace the unverified file.")
    total = sum(len(v) for v in by_status.values())
    if total == 0:
        return _check(
            "voice_models", "warn",
            "No voice model facts were reported, so voice "
            "readiness is unknown, not ok.",
            "Check the Voice section.")
    installed = by_status.get("installed", [])
    if total and len(installed) == total:
        verified = all(m.get("hash_verified") is True for m in models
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
    if not isinstance(job, dict):
        return _check(
            "downloads", "warn",
            "Download facts are corrupt, so the last model "
            "download state is unknown.",
            "Check the Voice section.")
    if not isinstance(job.get("status"), str) \
            or not job.get("status"):
        return _check(
            "downloads", "warn",
            "Download facts are corrupt (no status), so the "
            "last model download state is unknown.",
            "Check the Voice section.")
    if "resumable" in job and not isinstance(
            job.get("resumable"), bool):
        return _check(
            "downloads", "warn",
            "Download facts are corrupt (resumable is not "
            "a boolean), so the last model download state "
            "is unknown.",
            "Check the Voice section.")
    status = job["status"]
    # Contradictory facts beside any status (an error, a
    # failure count, corrupt/over-100 percent, bytes short
    # of the total, an explicit checksum failure) are not
    # a verified download, running or done.
    def _num(value):
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            return None
        if isinstance(value, int) and abs(value) > 10 ** 15:
            return None  # corrupt magnitude, not progress
        return value if math.isfinite(float(value)) else None
    _percent = _num(job.get("percent"))
    _downloaded = _num(job.get("bytes_downloaded"))
    _total = _num(job.get("total_bytes"))
    _contradiction = bool(
        job.get("error") or job.get("errors")
        or job.get("failed") is True
        or (_num(job.get("error_count")) or 0) > 0
        or (_num(job.get("failed_count")) or 0) > 0
        or job.get("checksum_verified") is False
        or ("checksum_verified" in job and not isinstance(
            job.get("checksum_verified"), bool))
        or (_percent is not None
            and not 0 <= _percent <= 100)
        or ("percent" in job and _percent is None
            and status in ("running", "cancelling", "done"))
        or (_downloaded is not None and _downloaded < 0)
        or (_total is not None and _total < 0)
        or (_downloaded is not None and _total is not None
            and _total > 0 and _downloaded > _total)
        or (status == "done" and _downloaded is not None
            and _total is not None and _total > 0
            and _downloaded < _total)
        # Percent and bytes are one progress fact spelled
        # two ways: 10% beside 49/50 bytes is contradictory
        # evidence, not a running download to report ok.
        or (_percent is not None and _downloaded is not None
            and _total is not None and _total > 0
            and abs(_percent
                    - 100.0 * _downloaded / _total) > 1.0)
        or (status == "idle" and (
            job.get("resumable") is True
            or (_percent is not None and _percent > 0)
            or (_downloaded is not None
                and _downloaded > 0)))
        or (status == "done"
            and job.get("resumable") is True))
    if _contradiction and status in (
            "running", "cancelling", "done", "idle"):
        return _check(
            "downloads", "warn",
            "The last model download reports contradictory "
            "facts (an error, partial bytes, corrupt "
            "progress or a failed checksum), so it is not "
            "verified complete.",
            "Tap Resume in the Voice section to finish "
            "and verify the partial files.")
    if status in ("running", "cancelling") and (
            _percent is None or _downloaded is None
            or _total is None or _total <= 0):
        return _check(
            "downloads", "warn",
            "The model download reports running without "
            "progress facts, so its state is unknown.",
            "Check the Voice section.")
    if status in ("running", "cancelling"):
        def _n(value):
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return 0
            return number if isinstance(value, (int, float)) \
                and not isinstance(value, bool) \
                and math.isfinite(number) and number >= 0 else 0
        return _check(
            "downloads", "ok",
            f"Download {status}: {min(100, _n(job.get('percent', 0)))}% "
            f"({_n(job.get('bytes_downloaded', 0))} of "
            f"{_n(job.get('total_bytes', 0))} bytes). You can "
            "cancel it in the Voice section; partial files "
            "are kept for resume.")
    if status == "done":
        # Done beside an error / partial percent is not a
        # verified finish. A present-but-corrupt percent
        # (NaN/inf/"50"/True) is unknown progress, not 100%.
        percent = job.get("percent")
        percent_corrupt = "percent" in job and (
            isinstance(percent, bool)
            or not isinstance(percent, (int, float))
            or not math.isfinite(float(percent))
            or percent < 0 or percent > 100)
        if job.get("error") or percent_corrupt or (
                isinstance(percent, (int, float))
                and not isinstance(percent, bool)
                and percent < 100):
            return _check(
                "downloads", "warn",
                "The last model download is marked done but "
                "also reports an error or partial progress, "
                "so it is not verified complete.",
                "Tap Resume in the Voice section to finish "
                "and verify the partial files.")
        if job.get("checksum_verified") is True:
            return _check("downloads", "ok",
                          "The last model download finished and "
                          "passed checksum verification.")
        # Done is not verified: claim only what was reported.
        return _check("downloads", "ok",
                      "The last model download finished. "
                      "Checksum verification was not reported.")
    if status == "idle" and job.get("resumable") is not True:
        return None        # nothing to report, not a warning
    detail = str(job.get("detail") or status)
    return _check(
        "downloads", "warn",
        f"The last model download did not finish ({status}): "
        f"{detail}",
        "Tap Resume in the Voice section to continue from "
        "the partial files instead of starting over.")


def _install_check(install: dict) -> dict:
    if not isinstance(install, dict):
        return _check(
            "install", "warn",
            "Install facts are corrupt, so Jarvis cannot "
            "confirm the install/profile state.",
            "Restart Jarvis and check the panel notices.")
    kind = install.get("kind")
    degraded = install.get("degraded_notices")
    if isinstance(degraded, str) and degraded.strip():
        # A single notice as a bare string is still a
        # degraded start, not a clean install.
        degraded = [degraded]
    elif degraded is not None and not isinstance(
            degraded, (list, tuple)):
        return _check(
            "install", "warn",
            "Install degraded-state facts are corrupt, so "
            "Jarvis cannot confirm it started cleanly.",
            "Restart Jarvis and check the panel notices.")
    # Any number of notices is a degraded start, never
    # "corrupt facts" hiding every notice (prod24-a: >20
    # notices, or one junk entry beside real ones, erased
    # all of them from doctor). Junk entries are counted,
    # real notices are shown with an exact total and an
    # exact not-shown count inside the detail cap.
    notices = []
    junk_notices = 0
    if isinstance(degraded, (list, tuple)):
        for entry in degraded:
            if isinstance(entry, str) and entry.strip():
                notices.append(entry)
            else:
                junk_notices += 1
    notice_total = len(notices) + junk_notices

    def _notice_summary(budget):
        from friday.secrets_text import redact as _redact
        header = (f"Jarvis started in a degraded state "
                  f"({notice_total} notice(s)): ")
        shown = []
        used = len(header)
        # Per-notice cap scales with the budget and the
        # notice count (suite63): a fixed 110-char cap
        # middle-truncated a lone 112-char notice
        # ("...discovery failed (RuntimeError: discove…
        # exploded); provider key states...") even though
        # the whole detail budget was 400 and nothing else
        # competed for it. One notice may use the budget;
        # a few share it; many keep the 110 floor and the
        # exact not-shown tail below.
        _cap = max(110, (budget - len(header)
                         - (70 if junk_notices else 0))
                   // max(1, len(notices)))
        for entry in notices:
            # Redact a bounded window first so bounding
            # cannot cut a secret label off its value.
            text = _redact(entry[:4000])
            if len(text) > _cap:
                # Middle-truncate (run69): head-only
                # truncation dropped the predicate of
                # any notice that starts with a long
                # Windows path ("profile folder C:\..."
                # never reached "does not exist").
                # Keep both ends inside the same cap.
                _head = (_cap - 1) // 2
                _tail = _cap - 1 - _head
                text = (text[:_head].rstrip() + "\u2026"
                        + text[-_tail:].lstrip())
            reserve = 90  # room for the not-shown tail
            if shown and used + 2 + len(text) + reserve \
                    > budget:
                break
            if not shown and used + len(text) > budget:
                text = text[:max(0, budget - used - 1)] \
                    .rstrip() + "\u2026"
            shown.append(text)
            used += (2 if len(shown) > 1 else 0) + len(text)
        tail = ""
        hidden = len(notices) - len(shown)
        if hidden:
            tail += (f"; and {hidden} more notice(s) not "
                     "shown here (see the panel notices)")
        if junk_notices:
            tail += (f"; plus {junk_notices} corrupt "
                     "notice entr"
                     + ("y" if junk_notices == 1 else "ies")
                     + " that could not be read")
        return header + "; ".join(shown) + tail

    if install.get("error") or install.get("errors"):
        return _check(
            "install", "warn",
            "Install facts report an error, so Jarvis "
            "cannot confirm it started cleanly."
            + (f" It also started degraded "
               f"({notice_total} notice(s); see the panel "
               "notices)." if notice_total else ""),
            "Restart Jarvis and check the panel notices.")
    if install.get("profile_writable") is False:
        return _check(
            "install", "fail",
            "Jarvis cannot write to its profile folder, so "
            "memory, settings and downloads will not save."
            + (f" It also started degraded "
               f"({notice_total} notice(s); see the panel "
               "notices)." if notice_total else ""),
            "Check the profile folder permissions and free "
            "disk space, then restart Jarvis.")
    if notice_total:
        return _check(
            "install", "warn", _notice_summary(400),
            "Review the notices at the top of the panel; "
            "they say what was kept, reset or lost.")
    if kind not in ("source", "installer") or (
            "profile_writable" in install
            and install.get("profile_writable") is not None
            and not isinstance(
                install.get("profile_writable"), bool)):
        return _check(
            "install", "warn",
            "Install facts are corrupt or unknown, so Jarvis "
            "cannot confirm the install/profile state.",
            "Restart Jarvis and check the panel notices.")
    if install.get("profile_writable") is not True:
        # Missing/None writability is unknown, not a
        # writable profile: an empty facts dict once
        # reported a clean install ok.
        return _check(
            "install", "warn",
            "Jarvis could not confirm the profile folder "
            "is writable, so install/profile state is "
            "unknown.",
            "Check the profile folder permissions and free "
            "disk space, then restart Jarvis.")
    python = install.get("python_version")
    if python is not None and not (
            isinstance(python, str)
            and re.fullmatch(
                r"3\.(?:1[1-9]|20)(?:\.\d{1,3})?", python)):
        return _check(
            "install", "warn",
            "Install Python version fact is corrupt, so "
            "Jarvis cannot confirm the install state.",
            "Restart Jarvis and check the panel notices.")
    detail = ("Running from the installed app."
              if kind == "installer" else
              "Running from source on this machine; no "
              "installer is involved.")
    if python:
        detail += f" Python {python}."
    if install.get("profile_writable") is True:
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
                  local_probe_status: str = "",
                  queue_available: bool = False,
                  offline_drill_enabled: bool = True,
                  import_health: Optional[dict] = None) -> dict:
    """Aggregate real checks into one JSON-serialisable dict.

    Every fact is injectable. Optional fact groups (providers,
    chrome, voice_models, downloads, install, kill_tripped,
    import_health) only produce a check when supplied, so the
    pure/CLI report never invents a warning for something it
    did not look at. Import health is lazy/opt-in (one
    subprocess per module); see friday.hardening.import_health.
    """
    checks = []
    bind_host = bind_host.strip().lower()[:100] if isinstance(
        bind_host, str) else ""
    if auth_enabled is not True and auth_enabled is not False:
        auth_enabled = None
    telemetry_corrupt = not isinstance(telemetry_enabled, bool)
    telemetry_enabled = telemetry_enabled is True

    if _is_loopback(bind_host):
        checks.append(_check(
            "bind", "ok",
            f"Jarvis only listens on this device ({bind_host}); "
            "it is not reachable from your network."))
    elif auth_enabled is True or auth_mode == "key":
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

    if auth_mode is not None and auth_mode not in (
            "key", "fail_closed_no_key", "unauthenticated_local"):
        checks.append(_check(
            "auth", "warn",
            "Panel sign-in mode is unknown, so doctor cannot "
            "confirm whether an API key protects the panel.",
            "Open the panel Doctor section for the live answer."))
    elif (auth_mode == "key" and auth_enabled is False) or (
            auth_mode == "unauthenticated_local"
            and auth_enabled is True):
        checks.append(_check(
            "auth", "warn",
            "Panel sign-in facts contradict each other, so "
            "doctor cannot confirm whether an API key "
            "protects the panel.",
            "Open the panel Doctor section for the live answer."))
    elif auth_mode == "key" or (auth_mode is None and auth_enabled is True):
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
            auth_enabled is False and _is_loopback(bind_host)):
        checks.append(_check(
            "auth", "warn",
            "No API key: anyone who can reach this device's "
            "local panel port can use Jarvis. This is the "
            "explicit local-only opt-in.",
            "Set REMOTE_API_KEY before any remote access."))
    elif auth_enabled is None and auth_mode is None and \
            bind_host in LOOPBACK:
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
        "telemetry",
        "fail" if telemetry_enabled else
        "warn" if telemetry_corrupt else "ok",
        "Telemetry is on. Jarvis is meant to send no usage "
        "data; turn it off."
        if telemetry_enabled else
        "Telemetry state is corrupt/unknown; Jarvis cannot "
        "confirm it is off."
        if telemetry_corrupt else
        "Telemetry is off; Jarvis sends no usage data."))

    if toggles is None:
        checks.append(_check(
            "toggles", "warn",
            "Doctor could not read what Jarvis is allowed to "
            "use.",
            "Open the panel Doctor section for the live "
            "answer."))
    elif not isinstance(toggles, dict) or len(toggles) > 100:
        checks.append(_check(
            "toggles", "warn",
            "Doctor could not read what Jarvis is allowed to "
            "use (corrupt or oversized toggle facts).",
            "Open the panel Doctor section for the live "
            "answer."))
    elif any(not isinstance(k, str) or not isinstance(v, bool)
             for k, v in toggles.items()):
        checks.append(_check(
            "toggles", "warn",
            "Some permission facts are corrupt, so doctor "
            "cannot confirm exactly what Jarvis may use.",
            "Open the panel Doctor section for the live "
            "answer."))
    else:
        enabled = sorted(k[:80] for k, v in toggles.items()
                         if v is True)
        checks.append(_check(
            "toggles", "ok",
            "Allowed: " + (", ".join(
                k.replace("_", " ") for k in enabled)
                or "nothing yet")
            + ". Payments always ask first, whatever is on."))

    if providers is not None:
        checks.append(_providers_check(
            providers,
            local_probe_status=local_probe_status))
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
            "kill_switch",
            "warn" if kill_tripped is not False else "ok",
            "The kill switch is on: Jarvis will not act "
            "until you reset it in the Safety section."
            if kill_tripped is True else
            "Kill switch state is unknown; treating it as on."
            if kill_tripped is not False else
            "Kill switch is off; Jarvis can act within the "
            "permissions above.",
            "Reset it in Safety when you want Jarvis to "
            "act again." if kill_tripped is not False else ""))

    _audit_path_obj = None
    if audit_path is not None:
        try:
            _audit_path_obj = Path(audit_path)
        except (TypeError, ValueError):
            _audit_path_obj = None
            checks.append(_check(
                "audit_chain", "warn",
                "Doctor was given a corrupt repair-history "
                "path, so it could not verify the history."))
    if _audit_path_obj is not None and \
            os.path.lexists(_audit_path_obj):
        from friday.hardening.core import verify_audit_chain
        audit = verify_audit_chain(_audit_path_obj)
        checks.append(_check(
            "audit_chain", "ok" if audit.get("ok") is True else "fail",
            f"Repair history is intact "
            f"({audit.get('entries', 0)} recorded actions)."
            if audit.get("ok") is True else
            "Repair history does not verify: it was changed "
            "or damaged outside Jarvis. Do not trust it "
            "until this is investigated.",
            "" if audit.get("ok") is True else
            "Keep the file as evidence and check what "
            "modified it."))
    elif _audit_path_obj is not None:
        checks.append(_check(
            "audit_chain", "ok",
            "No repair actions have been recorded yet, so "
            "there is no history to verify. That is normal "
            "on a fresh install."))
    elif audit_path is None:
        checks.append(_check(
            "audit_chain", "warn",
            "Doctor was not told where the repair history "
            "lives, so it could not verify it."))

    if abilities is None:
        try:
            from friday.abilities.registry import REJECTED
            abilities = {"rejected": REJECTED}
        except Exception as exc:
            abilities = None
            checks.append(_check(
                "ability_registry_load", "warn",
                "Refused-abilities registry failed to load "
                f"({type(exc).__name__})."))
    if abilities is None:
        checks.append(_check(
            "ability_licences", "warn",
            "Doctor could not load the refused-abilities "
            "registry, so it cannot confirm those abilities "
            "stay refused."))
    else:
        rejected = abilities.get("rejected", {}) \
            if isinstance(abilities, dict) else {}
        if not isinstance(rejected, (dict, list)):
            rejected = {}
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
        except Exception as exc:
            background = None
            checks.append(_check(
                "background_report_load", "warn",
                "Background capability report failed to "
                f"load ({type(exc).__name__})."))
    if not isinstance(background, list) or not background:
        checks.append(_check(
            "background_capabilities", "warn",
            "Doctor could not load the background-work "
            "capability report."))
    else:
        honest = [b for b in background
                  if isinstance(b, dict)
                  and b.get("feasible") in (False, "no")]
        corrupt = [b for b in background
                   if not isinstance(b, dict)
                   or b.get("feasible") not in (
                       True, False, "yes", "partial", "no")]
        checks.append(_check(
            "background_capabilities",
            "warn" if corrupt else "ok",
            f"{len(background)} background capabilities are "
            f"reported honestly; {len(honest)} cannot really "
            "run in the background and Jarvis says so instead "
            "of faking it."
            + (f" {len(corrupt)} capability row(s) are "
               "corrupt, so the full report is unknown."
               if corrupt else "")))

    install_kind = str(install.get("kind") or "") \
        if isinstance(install, dict) else ""
    if install_kind not in ("source", "installer"):
        checks.append(_check(
            "installer_signing", "warn",
            "Doctor cannot confirm the install kind, so "
            "installer signing state is unknown."))
    elif install_kind == "source":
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
    elif installer_signed is True:
        checks.append(_check(
            "installer_signing", "ok",
            "The installer is signed."))
    elif installer_signed is not False:
        # Corrupt signing fact is unknown, not proof the
        # installer is unsigned.
        checks.append(_check(
            "installer_signing", "warn",
            "Doctor cannot confirm whether this installer "
            "was signed; the signing fact is corrupt. Expect "
            "Windows SmartScreen prompts for an unsigned "
            "build; never disable Smart App Control or "
            "SmartScreen to install."))
    else:
        checks.append(_check(
            "installer_signing", "warn",
            "The installer is unsigned, so Windows may show "
            "SmartScreen prompts. Do not disable Smart App "
            "Control or SmartScreen to get past them."))

    # hardening.offline_drill_enabled: off means the drill is
    # not run or reported at all (user opted out of the check).
    if offline_drill_enabled is not True and \
            offline_drill_enabled is not False:
        checks.append(_check(
            "offline_drill", "warn",
            "Offline-drill setting is corrupt or unknown, so "
            "doctor cannot confirm whether the drill runs."))
    elif offline_drill_enabled is True:
        from friday.hardening.core import offline_drill
        drill = offline_drill(local_model=local_model,
                              queue_available=queue_available)
        checks.append(_check(
            "offline_drill", "ok",
            "Without internet: " + str(drill.get("summary", ""))))

    if import_health is not None:
        if not isinstance(import_health, dict):
            import_health = {}
        failed = import_health.get("failed")
        failed = failed if isinstance(failed, list) else []
        skipped = import_health.get("skipped")
        skipped = skipped if isinstance(skipped, list) else []
        # Corrupt entries counted toward the total made
        # the accounting balance over junk rows.
        _entries_corrupt = any(
            not isinstance(entry, dict)
            or not isinstance(entry.get("module"), str)
            or not entry.get("module")
            for entry in failed + skipped)
        if failed:
            names = ", ".join(
                str(f.get("module", "?"))[:100]
                if isinstance(f, dict) else "?" for f in failed[:5])
            checks.append(_check(
                "import_health", "fail",
                f"{len(failed)} of "
                f"{import_health.get('total', '?')} modules do "
                f"not import cleanly on their own: {names}"
                + ("..." if len(failed) > 5 else "")
                + ". Jarvis may fail to start depending on "
                  "which entrypoint touches them first.",
                "Run python -m friday.hardening.doctor "
                "--import-health --json for the exact import "
                "errors, then fix the first failing module."))
        elif isinstance(import_health.get("total"), bool) or \
                isinstance(import_health.get("ok"), bool) or \
                not isinstance(import_health.get("total"), int) or \
                not isinstance(import_health.get("ok"), int) or \
                import_health["ok"] < 0 or \
                import_health["total"] <= 0 or \
                import_health["total"] > 1_000_000 or \
                import_health["ok"] > 1_000_000 or \
                import_health["ok"] + len(failed) + len(skipped) \
                != import_health["total"] \
                or _entries_corrupt:
            checks.append(_check(
                "import_health", "warn",
                "Import-health counts are missing or inconsistent, "
                "so module health is unknown, not ok."))
        else:
            checks.append(_check(
                "import_health", "ok",
                f"All {import_health.get('ok', 0)} checked "
                f"modules import cleanly in isolation"
                + (f"; {len(skipped)} explicitly skipped "
                   f"(entrypoints/platform)."
                   if skipped else ".")))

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
    if not profile_dir.exists() and not profile_dir.is_symlink():
        # Fresh install / not created yet: onboarding creates
        # it. That is a todo, not an unwritable-profile fail,
        # and the corrupt-DB scan has nothing to scan.
        facts["install"] = {
            "kind": "source",
            # Predicate first (run69): a Windows profile
            # path is long enough that the notice summary
            # truncated "does not exist" clean off the
            # end, leaving a bare path with no verdict.
            "degraded_notices": [
                "profile folder does not exist yet "
                f"({profile_dir}); first-run onboarding "
                "creates it"],
            "profile_writable": None}
        return facts
    if not profile_dir.is_dir():
        facts["install"] = {
            "kind": "source", "degraded_notices": degraded,
            "profile_writable": False}
        return facts
    from friday.atomic_io import is_hardlinked_file
    _profile_hardlinked = is_hardlinked_file(profile_file)
    if profile_file.is_symlink() or _profile_hardlinked or (
            profile_file.exists()
            and not profile_file.is_file()):
        # A folder/link where profile.toml belongs read as
        # "no profile, all defaults" before: degraded, and
        # toggles stay unknown rather than fabricated. A
        # hardlink is the invisible form (prod29-a): it
        # read a foreign identity as this profile's own
        # with doctor silent.
        degraded.append(
            "profile.toml is hardlinked to another file; "
            "refusing to read a foreign identity as this "
            "profile's own"
            if _profile_hardlinked else
            "profile.toml exists but is not a regular file; "
            "profile settings could not be read")
    elif profile_file.is_file():
        try:
            from friday.bounded_io import (
                loads_state_toml, read_bytes_capped)
            from friday.profile.model import TOGGLES, Profile
            if profile_file.stat().st_size > 1_000_000:
                raise ValueError("profile.toml too large")
            # Same salvage as the profile loader (prod27-a):
            # a UTF-16/CR-only profile the panel loads fine
            # must not read corrupt here, or doctor reports
            # toggles unknown for a healthy profile.
            data = loads_state_toml(
                read_bytes_capped(profile_file, 1_000_000))
            profile = Profile.from_dict(data)
            facts["toggles"] = {
                key: profile.is_enabled(key) for key in TOGGLES}
            setting = (profile.settings or {}).get(
                "hardening.offline_drill_enabled")
            # Corrupt setting is unknown (doctor warns), not
            # a silent opt-out of the drill check.
            facts["offline_drill_enabled"] = True \
                if setting is None else setting
        except Exception as exc:
            degraded.append(
                f"profile.toml could not be read ({exc_note(exc)})")
    # A quarantined DB means that store restarted empty: report
    # the leftover corrupt copy as degraded data loss, not a
    # healthy profile with silently-missing memory/jobs/queue.
    try:
        from friday.sqlite_guard import quarantine_artifacts
        for artifact in quarantine_artifacts(profile_dir):
            degraded.append(
                f"corrupt database copy kept at {artifact}; "
                "that store was recreated empty and its earlier "
                "data was lost unless recovered from the "
                "corrupt copy")
    except Exception as exc:
        # Unscannable != no data loss.
        degraded.append(
            "corrupt-database check could not run "
            f"({type(exc).__name__}); data loss unknown")
    # Linked/wrong-type state files (prod30-a): a
    # symlink/hardlink/FIFO where a state file belongs
    # imports foreign rows or wedges that store's
    # persist forever; doctor was silent unless it was
    # profile.toml. Name each one (bounded, top level
    # only; lock sidecars are not state). Boot heals
    # these aside, so a standing one means doctor ran
    # before boot or the heal could not land.
    try:
        from friday.atomic_io import is_link_like
        _state_suffixes = (".json", ".jsonl", ".db",
                           ".state", ".toml", ".txt",
                           ".log")
        _linked = []
        for _entry in sorted(profile_dir.iterdir())[:512]:
            # Lock leaves and the identity token were
            # excluded/invisible here (prod31-a): a
            # linked lock wedges that store's persist
            # forever (fail closed, never healed), and
            # a linked .agent-identity adopted a
            # foreign checkpoint identity, both with
            # doctor silent.
            if _entry.name == "profile.toml" \
                    or not (
                        _entry.name == ".agent-identity"
                        or _entry.name.lower().endswith(
                            _state_suffixes)
                        or _entry.name.endswith(".lock")):
                continue
            if is_link_like(_entry) \
                    or is_hardlinked_file(_entry) \
                    or (_entry.exists()
                        and not _entry.is_file()):
                _linked.append(_entry.name)
        for _name in _linked[:16]:
            degraded.append(
                f"{_name} is not a regular file "
                "(link or wrong type); that store "
                "cannot trust or persist it until it "
                + ("is removed manually (a linked "
                   "lock is never healed aside)"
                   if _name.endswith(".lock") else
                   "is quarantined aside at boot"))
        if len(_linked) > 16:
            degraded.append(
                f"and {len(_linked) - 16} more linked/"
                "wrong-type state files in the "
                "profile folder")
    except Exception as exc:
        degraded.append(
            "linked-state-file check could not run "
            f"({type(exc).__name__}); state unknown")
    models_dir = profile_dir / "models"
    if models_dir.is_symlink() or (
            models_dir.exists() and not models_dir.is_dir()):
        degraded.append(
            "models path exists but is not a folder; voice "
            "models could not be checked")
    elif models_dir.is_dir():
        try:
            from friday.onboarding import (ModelDownloader,
                                           default_download_specs)
            downloader = ModelDownloader(models_dir)
            facts["voice_models"] = [
                downloader.state(spec, verify=True)
                for spec in default_download_specs()]
        except Exception as exc:
            degraded.append(
                f"voice models could not be checked ({exc_note(exc)})")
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
    parser.add_argument(
        "--import-health", action="store_true",
        help="also import every module in its own subprocess "
             "(slow, opt-in; catches circular imports)")
    args = parser.parse_args(argv)
    audit = None
    facts: Dict[str, Any] = {}
    if args.profile:
        profile_dir = Path(args.profile)
        audit = profile_dir / "repair" / "repair-audit.jsonl"
        facts = _profile_facts(profile_dir)
    if args.import_health:
        # Lazy: only imported/run when explicitly requested.
        from friday.hardening.import_health import (
            check_import_health)
        facts["import_health"] = check_import_health()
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
