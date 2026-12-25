"""Tauri shell + updater config validation (slice 7).

The shell is a scaffold until built on Windows with the Rust
toolchain; this validator is the gate that runs everywhere: orb
always-on-top, panel window, least-privilege capabilities, updater
endpoint HTTPS + signed artifacts, no broad fs/shell permissions,
CSP present. A bad updater signature config must fail here, not on
a user's machine.

Audit 2026-12-23 blind spots closed: CSP is parsed per-directive
(loopback-only frame/connect origins, no wildcards, no inline
scripts), bundle icons must exist and be real PNG/ICO files of
the named size, Cargo.lock must exist and look cargo-generated
(it cannot be generated in the Linux VM -- no cargo -- so its
absence is an honest, named blocker, never hand-faked), version
must agree across tauri.conf.json / Cargo.toml / package.json,
capabilities may only name real windows and only the panel may
hold updater/process/autostart permissions, the bundle must
carry the jarvis-daemon sidecar as a resource (the shell looks
for it in the resource dir; without the mapping a Tauri bundle
or updater artifact ships shell-only), frontend origins must
match the CSP, and the updater pubkey must parse as a real
minisign public key (42-byte Ed25519 key blob), not merely
base64-decode to text containing the words "minisign".
"""
from __future__ import annotations

import base64
import json
import re
import struct
from pathlib import Path
from typing import Dict, List, Optional, Set
from friday.exc_note import exc_note

_FORBIDDEN_PERMISSIONS = (
    "fs:", "shell:", "http:", "os:", "path:", "clipboard-manager:",
    "global-shortcut:allow-register-all",
)
# Permissions that must never reach the always-on-top orb window:
# it is a click target floating over every app.
_PANEL_ONLY_PREFIXES = ("updater:", "process:", "autostart:")
_PLACEHOLDER_PUBKEY = "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY"
_LOOPBACK_ORIGIN = re.compile(
    r"^http://(127\.0\.0\.1|localhost)(:\d+)?$")


def _parse_csp(csp: str) -> Dict[str, List[str]]:
    directives: Dict[str, List[str]] = {}
    if not isinstance(csp, str):
        return directives
    for part in csp.split(";"):
        tokens = part.split()
        if tokens:
            # Duplicate directives merge (browsers take the
            # first; merging is stricter and cannot hide an
            # unsafe first directive behind a safe second).
            # No token cap: truncating hid an unsafe origin
            # placed after the cap.
            directives.setdefault(
                tokens[0].lower(), []).extend(tokens[1:])
    return directives


def _loopback_ok(token) -> bool:
    if not isinstance(token, str):
        return False
    match = _LOOPBACK_ORIGIN.match(token)
    if not match:
        return False
    port = token.rsplit(":", 1)[-1]
    return not port.isdigit() or 1 <= int(port) <= 65535


def _host_is_private_or_encoded(host: str) -> bool:
    """Loopback/private/encoded-IP host spellings.

    Bracketed IPv6, trailing-dot localhost, percent-encoded
    and integer/hex IPv4 forms all reach loopback in a
    browser/updater even though a plain string compare misses
    them."""
    import ipaddress
    h = (host or "").strip().lower()
    if h.startswith("[") and "]" in h:
        h = h[1:h.index("]")]
    else:
        h = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    h = h.rstrip(".")
    if not h or "%" in h or not h.isascii():
        return True
    if h == "localhost" or h.endswith(
            (".localhost", ".local", ".internal")):
        return True
    # Cloud metadata hostnames and wildcard-DNS services that
    # embed an IP in the name (127.0.0.1.nip.io resolves to
    # loopback however public the suffix looks).
    if h in ("metadata.google.com", "metadata.google",
             "instance-data") or h.endswith(
            (".nip.io", ".sslip.io", ".xip.io")):
        return True
    labels = h.split(".")
    for i in range(len(labels) - 3):
        quad = labels[i:i + 4]
        if all(p.isdigit() and len(p) <= 3 for p in quad):
            try:
                embedded = ipaddress.IPv4Address(
                    ".".join(quad))
            except ValueError:
                continue
            if not embedded.is_global:
                return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        ip = None
    if ip is not None:
        if not ip.is_global:
            return True
        if isinstance(ip, ipaddress.IPv6Address) and ip in \
                ipaddress.ip_network("64:ff9b::/96"):
            return not ipaddress.IPv4Address(
                int(ip) & 0xFFFFFFFF).is_global
        return False
    parts = h.split(".")
    if 1 <= len(parts) <= 4 and all(
            part.lower().startswith("0x")
            and all(c in "0123456789abcdef"
                    for c in part.lower()[2:])
            or part.isdigit() for part in parts):
        return True
    return False


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return list(value)[:500] if isinstance(
        value, (list, tuple)) else []


# Strict semver (what the Tauri updater's semver parser
# accepts): no leading zeros in core or numeric prerelease
# identifiers, no empty identifiers, bounded component size.
# "01.2.3"/"1.2.3-alpha..1" once passed here and produced a
# manifest the updater itself would refuse.
_SEMVER = re.compile(
    r"^(0|[1-9]\d{0,9})\.(0|[1-9]\d{0,9})\.(0|[1-9]\d{0,9})"
    r"(?:-(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")


def _is_semver(value) -> bool:
    return isinstance(value, str) and len(value) <= 128 \
        and bool(_SEMVER.match(value))


def _validate_csp(csp) -> List[str]:
    problems: List[str] = []
    if not isinstance(csp, str) or not csp.strip():
        return ["CSP must be set (not null)"]
    if len(csp) > 10000:
        return ["CSP implausibly long; refusing to validate a "
                "truncated policy"]
    directives = _parse_csp(csp)
    for name, tokens in directives.items():
        if "*" in tokens:
            problems.append(
                f"CSP {name} must not contain * (wildcard origin)")
        lowered = [t.lower() for t in tokens]
        if "'unsafe-eval'" in lowered \
                or "'wasm-unsafe-eval'" in lowered \
                or "'unsafe-hashes'" in lowered:
            problems.append("CSP must not allow unsafe-eval")
    default = directives.get("default-src", [])
    if "'self'" not in default:
        problems.append("CSP default-src must include 'self'")
    # The shell loads only its own frontend + loopback daemon:
    # any other origin in default/script/object/base/form
    # directives is a remote-code/content channel.
    for name in ("default-src", "script-src", "script-src-elem",
                 "script-src-attr", "object-src", "base-uri",
                 "form-action", "worker-src", "child-src",
                 "img-src", "media-src", "font-src", "style-src",
                 "style-src-elem", "style-src-attr",
                 "manifest-src", "prefetch-src", "frame-ancestors"):
        for token in directives.get(name, []):
            if token in ("'self'", "'none'"):
                continue
            if token == "'unsafe-inline'" and name in (
                    "style-src", "style-src-elem"):
                continue  # bundled <style> blocks only
            if name in ("default-src", "img-src", "media-src",
                        "font-src", "style-src") and (
                    _loopback_ok(token) or token == "data:"):
                continue
            problems.append(
                f"CSP {name} origin {token} is not 'self': "
                "the shell must not load remote code/content")
    script = directives.get("script-src", default)
    if "script-src" not in directives and any(
            _loopback_ok(t) for t in default):
        problems.append(
            "CSP script-src missing: loopback default-src would "
            "allow scripts from the daemon origin")
    if "'unsafe-inline'" in script:
        problems.append(
            "CSP script-src must not allow 'unsafe-inline'")
    for name in ("script-src-elem", "script-src-attr"):
        if "'unsafe-inline'" in directives.get(name, []):
            problems.append(
                f"CSP {name} must not allow 'unsafe-inline'")
    _known = {
        "default-src", "script-src", "script-src-elem",
        "script-src-attr", "object-src", "base-uri",
        "form-action", "worker-src", "child-src", "img-src",
        "media-src", "font-src", "style-src", "style-src-elem",
        "style-src-attr", "manifest-src", "prefetch-src",
        "frame-ancestors", "connect-src", "frame-src",
        "navigate-to", "report-uri", "report-to", "sandbox",
        "trusted-types", "require-trusted-types-for",
        "upgrade-insecure-requests", "block-all-mixed-content",
    }
    for name in directives:
        if name not in _known:
            problems.append(
                f"CSP {name} is not a recognised directive; "
                "unknown policy must not ride along unvalidated")
    for name in ("navigate-to", "report-uri", "report-to",
                 "sandbox"):
        if name in directives:
            problems.append(
                f"CSP {name} is refused: the shell neither "
                "navigates by policy, reports to a collector, "
                "nor sandboxes its own frontend")
    if "connect-src" not in directives:
        # Without it connect falls back to default-src,
        # which may carry loopback/data: origins.
        problems.append("CSP connect-src missing: daemon "
                        "traffic must be named explicitly")
    frame = directives.get("frame-src")
    if not frame:
        problems.append("CSP frame-src missing: panel iframe "
                        "to the daemon origin would be blocked")
    else:
        for token in frame:
            if not _loopback_ok(token):
                problems.append(
                    f"CSP frame-src origin {token} is not the "
                    "loopback daemon origin")
    for name in ("object-src", "base-uri", "form-action"):
        # base-uri/form-action do not fall back to default-src;
        # absent means unrestricted <base>/form targets.
        if directives.get(name) != ["'none'"]:
            problems.append(
                f"CSP {name} must be exactly 'none' (the shell "
                "has no plugins, base element or forms)")
    for token in directives.get("connect-src", []):
        if token == "'self'":
            continue
        if not _loopback_ok(token):
            problems.append(
                f"CSP connect-src origin {token} is not loopback: "
                "the shell talks only to the local daemon")
    return problems


def _validate_pubkey(pubkey: str) -> List[str]:
    if not isinstance(pubkey, str) or not pubkey or len(pubkey) > 10000:
        return ["updater pubkey missing: unsigned updates "
                "must never ship"]
    if pubkey == _PLACEHOLDER_PUBKEY:
        return ["updater pubkey is a placeholder: the owner must "
                "run `tauri signer generate`, back up the private "
                "key outside git, and paste the public key before "
                "release (docs/release-signing.md step 2)"]
    try:
        decoded = base64.b64decode(pubkey, validate=True)
        text = decoded.decode("utf-8")
    except Exception:
        return ["updater pubkey is not valid base64 of a "
                "minisign public key file"]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith(
            "untrusted comment: minisign public key"):
        return ["updater pubkey does not decode to a minisign "
                "public key"]
    if len(lines) < 2:
        return ["updater pubkey has no key line"]
    if len(lines) > 2:
        return ["updater pubkey has extra lines: a minisign "
                "public key file is exactly a comment and a "
                "key line (extra material must not ride along)"]
    try:
        blob = base64.b64decode(lines[1], validate=True)
    except Exception:
        return ["updater pubkey key line is not valid base64"]
    # Minisign public key blob: 2-byte algorithm ("Ed") + 8-byte
    # key id + 32-byte Ed25519 public key.
    if len(blob) != 42 or not blob.startswith(b"Ed"):
        return ["updater pubkey key blob is not a 42-byte "
                "minisign Ed25519 public key"]
    return []


def validate_tauri_config(conf: dict) -> List[str]:
    problems: List[str] = []
    if not isinstance(conf, dict):
        return ["tauri.conf.json is not an object"]
    app = _dict(conf.get("app"))
    if not isinstance(conf.get("app"), dict):
        problems.append("app config missing or not an object")
    if isinstance(app.get("windows"), (list, tuple)) \
            and len(app["windows"]) > 500:
        problems.append("too many windows; refusing a "
                        "truncated validation")
    raw_windows = [w for w in _list(app.get("windows"))
                   if isinstance(w, dict)]
    if len(raw_windows) != len(_list(app.get("windows"))):
        problems.append("app.windows contains non-object entries")
    labels = [w.get("label") for w in raw_windows]
    if len(labels) != len(set(
            str(x) for x in labels)):
        problems.append("duplicate window labels in tauri.conf.json")
    windows = {w.get("label"): w for w in raw_windows
               if isinstance(w.get("label"), str)}
    orb = windows.get("orb")
    if orb is None:
        problems.append("missing orb window")
    else:
        if orb.get("alwaysOnTop") is not True:
            problems.append("orb must be alwaysOnTop (true)")
        if orb.get("decorations") is not False:
            problems.append("orb must be undecorated")
        if orb.get("transparent") is not True:
            problems.append("orb must be transparent (true)")
        if orb.get("skipTaskbar") is not True:
            problems.append("orb should skip the taskbar")
    panel = windows.get("panel")
    if panel is None:
        problems.append("missing panel window")
    elif panel.get("visible") is not False:
        problems.append("panel starts hidden (created on demand)")
    for label, win in windows.items():
        url = win.get("url")
        if not isinstance(url, str) or not url:
            problems.append(f"window {label} has no url")
        elif len(url) > 500 or "://" in url \
                or url.strip() != url \
                or url[:1] in ("/", "\\") \
                or ".." in re.split(r"[/\\]+", url) \
                or "%" in url or "?" in url or "#" in url \
                or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", url) \
                or any(ord(c) < 0x20 or ord(c) == 0x7f
                       for c in url):
            # Bundled frontend file only: no scheme, no
            # absolute/rooted path, no traversal (either
            # separator), no percent-encoded spelling, no
            # query/fragment dressing.
            problems.append(
                f"window {label} url is remote/non-local: shell "
                "windows load only the bundled frontend")
        # Window keys that widen the webview beyond the
        # bundled frontend are refused, not ignored.
        if win.get("additionalBrowserArgs"):
            problems.append(
                f"window {label} additionalBrowserArgs is "
                "refused (browser flags can disable web "
                "security / open remote debugging)")
        if win.get("devtools") not in (None, False):
            problems.append(
                f"window {label} devtools must not ship enabled")
        if win.get("proxyUrl"):
            problems.append(
                f"window {label} proxyUrl is refused")
    # orb.html invokes open_panel via window.__TAURI__; without
    # the global the orb click is silently dead.
    if app.get("withGlobalTauri") is not True:
        problems.append(
            "app.withGlobalTauri must be true: orb.html calls "
            "window.__TAURI__.core.invoke('open_panel')")
    problems += _validate_csp(_dict(app.get("security")).get("csp"))
    # Security/build keys that silently widen the shell are
    # refused rather than ignored: asset-protocol file
    # access, CSP-modification opt-out, inline capability
    # objects bypassing the capability files, a remote
    # devUrl, and build-time shell commands in config.
    security = _dict(app.get("security"))
    asset = _dict(security.get("assetProtocol"))
    if asset.get("enable") not in (None, False) \
            or asset.get("scope"):
        problems.append(
            "app.security.assetProtocol is refused: the shell "
            "must not serve local files to the webview")
    if security.get("dangerousDisableAssetCspModification") \
            not in (None, False):
        problems.append(
            "dangerousDisableAssetCspModification is refused")
    inline_caps = security.get("capabilities")
    if inline_caps and not (
            isinstance(inline_caps, (list, tuple))
            and all(isinstance(c, str) for c in inline_caps)):
        problems.append(
            "inline capability objects in app.security are "
            "refused: permissions live in capability files")
    build = _dict(conf.get("build"))
    dev_url = build.get("devUrl")
    if dev_url and not (
            isinstance(dev_url, str)
            and _loopback_ok(dev_url.rstrip("/"))):
        problems.append(
            "build.devUrl must be loopback or absent")
    for hook in ("beforeDevCommand", "beforeBuildCommand",
                 "beforeBundleCommand"):
        if build.get(hook):
            problems.append(
                f"build.{hook} is refused: build commands "
                "do not live in shell config")
    frontend_dist = build.get("frontendDist")
    if frontend_dist is not None and not (
            isinstance(frontend_dist, str)
            and frontend_dist in ("../src", "src", "./src")):
        problems.append(
            "build.frontendDist must be the bundled ../src")
    bundle = _dict(conf.get("bundle"))
    if not isinstance(conf.get("bundle"), dict):
        problems.append("bundle config missing or not an object")
    # createUpdaterArtifacts pairs with the updater pubkey:
    # true + placeholder pubkey traps the build (Tauri demands
    # TAURI_SIGNING_PRIVATE_KEY for a keypair that does not
    # exist yet); false + real pubkey ships releases with no
    # signed update artifacts. Placeholder + false is the
    # honest pre-release state (the placeholder itself is
    # already reported by _validate_pubkey).
    _updater_conf = _dict(_dict(conf.get("plugins")).get("updater"))
    _pubkey = _updater_conf.get("pubkey")
    _artifacts = bundle.get("createUpdaterArtifacts")
    if _artifacts not in (True, False):
        problems.append("bundle.createUpdaterArtifacts must be "
                        "a bool")
    elif _pubkey == _PLACEHOLDER_PUBKEY and _artifacts is True:
        problems.append(
            "bundle.createUpdaterArtifacts must be false while "
            "the updater pubkey is a placeholder (true traps "
            "the build demanding a signing key that does not "
            "exist yet); set both together at release")
    elif _pubkey != _PLACEHOLDER_PUBKEY and _artifacts is not True:
        problems.append("bundle.createUpdaterArtifacts must be true "
                        "so releases carry signed update artifacts")
    targets = bundle.get("targets")
    if targets != "all" and not (
            isinstance(targets, (list, tuple))
            and "nsis" in targets):
        problems.append("bundle targets must include nsis (Windows)")
    # One canonical installer: packaging/installer.nsi bundles
    # shell + daemon sidecar. An active Tauri bundle that does
    # not bundle the sidecar would ship a second, shell-only
    # installer whose app has no daemon. Re-enable the Tauri
    # bundle only with the sidecar in externalBin/resources
    # (and uninstall hooks), retiring installer.nsi then.
    if "active" in bundle and not isinstance(
            bundle.get("active"), bool):
        problems.append(
            "bundle.active must be a bool; a corrupt value "
            "must not bypass the sidecar check")
    if bundle.get("active") is True:
        bundled = " ".join(
            str(x)[:500] for x in _list(bundle.get("externalBin")))
        resources = bundle.get("resources")
        if isinstance(resources, dict):
            bundled += " " + " ".join(
                f"{k} {v}" for k, v in
                list(resources.items())[:100])
        else:
            bundled += " " + " ".join(
                str(x)[:500] for x in _list(resources))
        if "jarvis-daemon" not in bundled:
            problems.append(
                "Tauri bundle is active but does not bundle the "
                "jarvis-daemon sidecar: that ships a shell-only "
                "second installer; keep bundle.active=false "
                "until the sidecar is bundled")
    if isinstance(bundle.get("icon"), (list, tuple)) \
            and len(bundle["icon"]) > 500:
        problems.append("too many bundle icons; refusing a "
                        "truncated validation")
    if isinstance(bundle.get("resources"), (dict, list, tuple)) \
            and len(bundle["resources"]) > 100:
        problems.append("too many bundle resources; refusing "
                        "a truncated validation")
    if isinstance(bundle.get("externalBin"), (list, tuple)) \
            and len(bundle["externalBin"]) > 500:
        problems.append("too many externalBin entries; "
                        "refusing a truncated validation")
    icons = _list(bundle.get("icon"))
    if not icons:
        problems.append("bundle.icon is empty: Tauri bundle build "
                        "fails without icon files")
    elif not any(str(i).lower().endswith(".ico") for i in icons):
        problems.append("bundle.icon must include a .ico for "
                        "the Windows bundle")
    # The shell spawns jarvis-daemon from beside the exe or the
    # resource dir (shell/src-tauri/src/lib.rs). Unless the
    # bundle carries the PyInstaller sidecar as a resource, a
    # Tauri NSIS bundle -- and every updater artifact built from
    # it -- ships the face without the daemon.
    resources = bundle.get("resources")
    if isinstance(resources, dict):
        carried = {str(v) for v in
                   list(resources.values())[:100]}
        _res_paths = [str(k) for k in
                      list(resources.keys())[:100]]
    else:
        carried = {str(r).rstrip("/").split("/")[-1]
                   for r in _list(resources)}
        _res_paths = [str(r) for r in _list(resources)]
    # A traversal resource path that merely ends in the sidecar
    # name does not prove the bundle carries the built sidecar.
    # (The canonical ../../dist/jarvis-daemon mapping is the one
    # sanctioned relative escape from src-tauri.)
    if isinstance(resources, dict):
        for _dest in resources.values():
            _dnorm = str(_dest).replace("\\", "/")
            if _dnorm.startswith("/") or re.match(
                    r"^[A-Za-z]:/", _dnorm) or \
                    ".." in _dnorm.split("/"):
                problems.append(
                    f"bundle resource destination {_dest!r} "
                    "escapes the shell tree")
    for _rp in _res_paths:
        _norm = _rp.replace("\\", "/")
        if _norm.startswith("/") or re.match(
                r"^[A-Za-z]:/", _norm) or (
                ".." in _norm.split("/")
                and _norm != "../../dist/jarvis-daemon"):
            problems.append(
                f"bundle resource path {_rp!r} escapes the "
                "shell tree")
    if "jarvis-daemon" not in carried:
        problems.append(
            "bundle.resources does not carry the jarvis-daemon "
            "sidecar: Tauri bundle/updater artifacts would ship "
            "shell-only (build the sidecar first, see "
            "packaging/README.md)")
    nsis = _dict(_dict(bundle.get("windows")).get("nsis"))
    if nsis.get("installMode") not in (None, "currentUser"):
        problems.append(
            "nsis installMode must be currentUser (per-user, "
            "no admin) ")
    updater = _dict(_dict(conf.get("plugins")).get("updater"))
    if updater.get("dangerousInsecureTransportProtocol") \
            is not None and updater.get(
                "dangerousInsecureTransportProtocol") is not False:
        problems.append(
            "updater dangerousInsecureTransportProtocol is "
            "refused: update transport stays HTTPS")
    if isinstance(updater.get("endpoints"), (list, tuple)) \
            and len(updater["endpoints"]) > 500:
        problems.append("too many updater endpoints; refusing "
                        "a truncated validation")
    endpoints = _list(updater.get("endpoints"))
    if not endpoints:
        problems.append("updater endpoint missing")
    for ep in endpoints:
        if not isinstance(ep, str) or len(ep) > 2000:
            problems.append("updater endpoint malformed")
            continue
        host = ep.split("/", 3)[2] if ep.count("/") >= 2 else ""
        if not ep.startswith("https://") or not host or "@" in host:
            # No userinfo (credentials) in an updater endpoint;
            # never echo the endpoint (it may carry a secret).
            problems.append("updater endpoint must be https "
                            "without credentials")
        if "owner/repo" in ep.lower():
            problems.append("updater endpoint is still an "
                            "OWNER/REPO placeholder")
        elif "replace" in ep.lower():
            problems.append("updater endpoint is still a "
                            "placeholder")
        if _host_is_private_or_encoded(host):
            problems.append("updater endpoint must not be "
                            "private/loopback")
        if re.match(r"^https://([^/]+\.)?example\."
                    r"(com|org|net)(/|$)", ep):
            problems.append("updater endpoint points at an "
                            "example host")
        if not ep.endswith("/latest.json"):
            problems.append(
                "updater endpoint must end with /latest.json "
                "(Tauri updater manifest)")
    problems += _validate_pubkey(updater.get("pubkey") or "")
    ident = conf.get("identifier")
    if not isinstance(ident, str) or ident.count(".") < 2 or \
            not re.match(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$",
                         ident):
        problems.append("identifier should be reverse-DNS")
    version = conf.get("version")
    if not _is_semver(version):
        problems.append("version must be semver")
    return problems


def validate_capabilities(
        caps: Dict[str, dict],
        window_labels: Optional[Set[str]] = None) -> List[str]:
    problems: List[str] = []
    identifiers: Set[str] = set()
    if not isinstance(caps, dict):
        return ["capabilities are not an object"]
    if len(caps) > 100:
        problems.append(
            "too many capability files; refusing to validate "
            "a truncated set")
    for name, cap in list(caps.items())[:100]:
        if not isinstance(cap, dict):
            problems.append(f"{name}: capability is not an object")
            continue
        ident = cap.get("identifier")
        if not isinstance(ident, str) or not ident.strip():
            problems.append(
                f"{name}: capability identifier missing/malformed")
            ident = None
        if ident:
            if ident.lower() in identifiers:
                problems.append(
                    f"{name}: duplicate capability identifier "
                    f"{ident}")
            identifiers.add(ident.lower())
        if cap.get("remote") or cap.get("urls"):
            problems.append(
                f"{name}: remote capability urls are refused; "
                "only bundled windows hold permissions")
        cap_windows = cap.get("windows")
        if isinstance(cap_windows, (list, tuple)) \
                and len(cap_windows) > 100:
            problems.append(
                f"{name}: too many capability windows; "
                "refusing a truncated validation")
            cap_windows = list(cap_windows)[:100]
        if not isinstance(cap_windows, (list, tuple)) or \
                not cap_windows or not all(
                    isinstance(w, str) for w in cap_windows):
            problems.append(
                f"{name}: capability windows malformed")
            cap_windows = [w for w in _list(cap_windows)
                           if isinstance(w, str)]
        if not cap_windows:
            problems.append(f"{name}: capability has no windows")
        if window_labels is not None and isinstance(
                window_labels, (set, frozenset, list, tuple)):
            for win in cap_windows:
                if win not in window_labels:
                    problems.append(
                        f"{name}: capability names unknown "
                        f"window {win!r} (not in tauri.conf.json)")
        # A capability can also bind by webview label: a
        # panel-window capability naming the orb webview
        # would hand panel-only permissions to the orb.
        cap_webviews = cap.get("webviews")
        if cap_webviews is not None:
            if not isinstance(cap_webviews, (list, tuple)) \
                    or len(cap_webviews) > 100 or not all(
                        isinstance(w, str)
                        for w in cap_webviews):
                problems.append(
                    f"{name}: capability webviews malformed")
                cap_webviews = []
            elif window_labels is not None and isinstance(
                    window_labels,
                    (set, frozenset, list, tuple)):
                for win in cap_webviews:
                    if win not in window_labels:
                        problems.append(
                            f"{name}: capability names unknown "
                            f"webview {win!r}")
        else:
            cap_webviews = []
        raw_perms = cap.get("permissions", [])
        if not isinstance(raw_perms, (list, tuple)):
            problems.append(f"{name}: permissions malformed")
            raw_perms = []
        if len(raw_perms) > 200:
            problems.append(
                f"{name}: too many permissions; refusing to "
                "validate a truncated list")
        for perm in list(raw_perms)[:200]:
            if isinstance(perm, dict) and (
                    perm.get("allow") or perm.get("deny")
                    or set(perm) - {"identifier"}):
                problems.append(
                    f"{name}: scoped permission objects are "
                    "refused (unvalidated scope)")
            p = perm if isinstance(perm, str) else \
                perm.get("identifier", "") \
                if isinstance(perm, dict) else ""
            if not isinstance(p, str) or not p.strip() \
                    or p != p.strip():
                problems.append(
                    f"{name}: malformed permission entry")
                continue
            p = p.strip().lower()
            if p.split(":")[0] not in (
                    "core", "updater", "process", "autostart"):
                problems.append(
                    f"{name}: unknown permission prefix {p} "
                    "(least privilege allowlist)")
            if any(p.startswith(f) for f in _FORBIDDEN_PERMISSIONS):
                problems.append(
                    f"{name}: forbidden broad permission {p} "
                    "(least privilege: daemon does fs/shell work)")
            if p.endswith(":default") and p.split(":")[0] in (
                    "fs", "shell", "http", "core"):
                problems.append(f"{name}: broad default permission {p}")
            if p.startswith(_PANEL_ONLY_PREFIXES) and (
                    set(cap_windows) != {"panel"}
                    or (cap_webviews
                        and set(cap_webviews) != {"panel"})):
                problems.append(
                    f"{name}: {p} is panel-only but capability "
                    f"windows are {cap_windows} webviews "
                    f"{cap_webviews} (the orb must "
                    "never hold updater/process/autostart)")
    return problems


def _latest_url_problems(label: str, url) -> List[str]:
    problems: List[str] = []
    if not isinstance(url, str) or len(url) > 2000 or \
            not url.startswith("https://"):
        return [f"{label} update url must be https"]
    # A published manifest url is fetched verbatim by every
    # installed copy: query/fragment (signed-url credentials
    # ride there), whitespace, backslashes, dot segments and
    # trailing-dot hosts are never a plain release asset url.
    if url != url.strip() or any(
            c in url for c in " \t\r\n?#\\") or any(
            ord(c) < 0x20 or ord(c) == 0x7f for c in url):
        problems.append(
            f"{label} update url must be a plain https url "
            "with no query, fragment or whitespace")
    host = url.split("/", 3)[2] if url.count("/") >= 2 else ""
    if not host or "@" in host:
        problems.append(
            f"{label} update url must not carry credentials")
    if host.endswith("."):
        problems.append(
            f"{label} update url host must not end in a dot")
    if _host_is_private_or_encoded(host):
        problems.append(
            f"{label} update url must not be private/loopback")
    path = url.split("/", 3)[3] if url.count("/") >= 3 else ""
    segments = [s.lower() for s in path.split("/")]
    if any(s in (".", "..", "%2e", "%2e%2e", ".%2e", "%2e.")
           for s in segments):
        problems.append(
            f"{label} update url must not contain dot segments")
    if "replace" in url.lower() or "owner/repo" in url.lower():
        problems.append(
            f"{label} update url is still a placeholder")
    if re.match(r"^https://([^/]+\.)?example\."
                r"(com|org|net)(/|$)", url):
        problems.append(
            f"{label} update url points at an example host")
    return problems


def _latest_sig_problems(label: str, sig) -> List[str]:
    if not isinstance(sig, str) or not sig or len(sig) > 10000:
        return [f"{label} update signature missing: "
                "updater will (correctly) refuse it"]
    try:
        decoded = base64.b64decode(
            sig, validate=True).decode("utf-8")
    except ValueError:  # binascii.Error/UnicodeDecodeError
        return [f"{label} signature is not valid base64"]
    lines = [ln.strip() for ln in decoded.splitlines()
             if ln.strip()]
    # A real minisign .sig is exactly four lines: untrusted
    # comment, 74-byte signature blob (2-byte algorithm +
    # 8-byte key id + 64-byte Ed25519 signature), trusted
    # comment, 64-byte global signature. Anything else is a
    # signature the updater will refuse at install time.
    if len(lines) != 4 or not lines[0].startswith(
            "untrusted comment:") or not lines[2].startswith(
            "trusted comment:"):
        return [f"{label} signature is not a four-line "
                "minisign signature (untrusted comment, "
                "74-byte blob, trusted comment, global "
                "signature)"]
    try:
        blob = base64.b64decode(lines[1], validate=True)
    except ValueError:  # binascii.Error: length check refuses
        blob = b""
    if len(blob) != 74 or blob[:2] not in (b"Ed", b"ED"):
        return [f"{label} signature has no 74-byte minisign "
                "signature blob"]
    try:
        global_sig = base64.b64decode(lines[3], validate=True)
    except ValueError:  # binascii.Error: length check refuses
        global_sig = b""
    if len(global_sig) != 64:
        return [f"{label} signature global signature line "
                "is not 64 bytes"]
    return []


def validate_latest_json(manifest: dict) -> List[str]:
    """GitHub Releases latest.json shape for the Tauri updater."""
    problems: List[str] = []
    if not isinstance(manifest, dict):
        return ["latest.json is not an object"]
    version = manifest.get("version", "")
    if not _is_semver(version):
        problems.append("latest.json version must be semver")
    notes = manifest.get("notes", "")
    if not isinstance(notes, str) or len(notes) > 10000:
        problems.append(
            "latest.json notes must be bounded text")
    pub_date = manifest.get("pub_date", "")
    if pub_date:
        from datetime import datetime, timedelta, timezone
        parsed = None
        if isinstance(pub_date, str):
            try:
                parsed = datetime.fromisoformat(
                    pub_date.replace("Z", "+00:00"))
            except ValueError:
                parsed = None
        if parsed is None or parsed.tzinfo is None:
            problems.append(
                "latest.json pub_date must be ISO-8601 "
                "with a timezone")
        elif parsed > datetime.now(timezone.utc) + timedelta(
                days=1):
            problems.append(
                "latest.json pub_date is in the future")
    platforms = manifest.get("platforms")
    if not isinstance(platforms, dict) or not platforms:
        problems.append(
            "latest.json missing windows-x86_64 platform")
        return problems
    if len(platforms) > 20:
        problems.append("latest.json has too many platforms")
    if "windows-x86_64" not in platforms:
        problems.append(
            "latest.json missing windows-x86_64 platform")
    # Every platform entry is published update surface, not
    # just windows: an http/unsigned entry beside a good
    # windows one must not ride along unvalidated.
    for label, entry in platforms.items():
        label = str(label)[:64]
        if not isinstance(entry, dict):
            problems.append(
                f"latest.json {label} platform malformed")
            continue
        problems += _latest_url_problems(
            label, entry.get("url", ""))
        problems += _latest_sig_problems(
            label, entry.get("signature", ""))
    return problems


def _png_dimensions(data: bytes):
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" \
            or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def _ico_sizes(data: bytes) -> Optional[List[int]]:
    if len(data) < 6:
        return None
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    if reserved != 0 or kind != 1 or count == 0 \
            or len(data) < 6 + 16 * count:
        return None
    sizes = []
    for i in range(count):
        entry = data[6 + 16 * i:6 + 16 * (i + 1)]
        width, height = entry[0], entry[1]
        if width != height:
            return None
        size, offset = struct.unpack("<II", entry[8:16])
        if size == 0 or offset + size > len(data):
            return None
        sizes.append(256 if width == 0 else width)
    return sizes


def _validate_icons(root: Path, conf: dict) -> List[str]:
    problems: List[str] = []
    for rel in _list(_dict(conf.get("bundle")).get("icon")):
        if not isinstance(rel, str) or ".." in re.split(
                r"[/\\]+", rel) or Path(rel).is_absolute() \
                or re.match(r"^[A-Za-z]:", rel) \
                or rel[:1] in ("/", "\\"):
            problems.append(f"bundle icon path unsafe: {rel!r}")
            continue
        path = root / "src-tauri" / rel
        if path.is_symlink():
            problems.append(
                f"bundle icon {rel} is a symlink; icons must be "
                "real files inside the shell tree")
            continue
        if not path.is_file():
            problems.append(
                f"bundle icon missing on disk: src-tauri/{rel} "
                "(generate with shell/tools/make_icon.py or "
                "`npm run tauri icon <logo.png>`)")
            continue
        if path.stat().st_size > 10_000_000:
            problems.append(f"icon {rel} is implausibly large")
            continue
        data = path.read_bytes()
        if str(rel).lower().endswith(".png"):
            dims = _png_dimensions(data)
            if dims is None:
                problems.append(f"icon {rel} is not a real PNG")
                continue
            if len(data) < 33:
                problems.append(
                    f"icon {rel} is a truncated PNG")
                continue
            m = re.match(r"(\d+)x(\d+)(@2x)?\.png$",
                         Path(str(rel)).name, re.IGNORECASE)
            if m:
                want = int(m.group(1)) * (2 if m.group(3) else 1)
                if dims != (want, want):
                    problems.append(
                        f"icon {rel} is {dims[0]}x{dims[1]}, "
                        f"filename promises {want}x{want}")
        elif str(rel).lower().endswith(".ico"):
            sizes = _ico_sizes(data)
            if sizes is None:
                problems.append(f"icon {rel} is not a real ICO")
            elif 256 not in sizes or 32 not in sizes:
                problems.append(
                    f"icon {rel} lacks 32px/256px entries "
                    f"(has {sorted(sizes)}): Windows shell and "
                    "installer need both")
    return problems


def _read_capped(path: Path, cap: int = 2_000_000) -> str:
    with path.open("rb") as fh:
        return fh.read(cap + 1)[:cap].decode(
            "utf-8", "ignore")


def _validate_cargo_lock(root: Path) -> List[str]:
    lock = root / "src-tauri" / "Cargo.lock"
    if not lock.is_file():
        return ["Cargo.lock missing: run `cargo "
                "generate-lockfile` in shell/src-tauri on a "
                "machine with Cargo and commit the result; "
                "never hand-write it (release builds use "
                "`cargo build --locked`)"]
    text = _read_capped(lock, 20_000_000)
    packages = text.count("[[package]]")
    if packages < 10 or 'name = "jarvis-shell"' not in text \
            or 'name = "tauri"' not in text:
        return ["Cargo.lock does not look cargo-generated "
                f"({packages} packages, jarvis-shell/tauri "
                "entries required): regenerate with "
                "`cargo generate-lockfile`, do not hand-edit"]
    return []


def _loads_no_dupes(text: str):
    def _hook(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key {k!r}")
            obj[k] = v
        return obj
    return json.loads(text, object_pairs_hook=_hook)


def validate_shell_tree(root: Path) -> List[str]:
    """Validate the committed scaffold on disk."""
    root = Path(root)
    problems: List[str] = []
    conf_path = root / "src-tauri" / "tauri.conf.json"
    if not conf_path.is_file():
        return ["src-tauri/tauri.conf.json missing"]
    try:
        conf = _loads_no_dupes(_read_capped(conf_path))
    except (ValueError, OSError) as exc:
        return [f"tauri.conf.json is not valid JSON: {exc_note(exc)}"]
    if not isinstance(conf, dict):
        return ["tauri.conf.json is not an object"]
    problems += validate_tauri_config(conf)
    problems += _validate_icons(root, conf)
    problems += _validate_cargo_lock(root)
    window_labels = {w.get("label") for w in
                     _list(_dict(conf.get("app")).get("windows"))
                     if isinstance(w, dict)}
    caps: Dict[str, dict] = {}
    cap_dir = root / "src-tauri" / "capabilities"
    if cap_dir.is_dir():
        for f in sorted(cap_dir.glob("*.json")):
            try:
                caps[f.name] = _loads_no_dupes(_read_capped(f))
            except (ValueError, OSError) as exc:
                problems.append(f"{f.name}: invalid JSON: {exc_note(exc)}")
    if not caps:
        problems.append("no capability files")
    problems += validate_capabilities(caps, window_labels)
    granted = {p.lower() if isinstance(p, str) else
               str(p.get("identifier", "")).lower()
               if isinstance(p, dict) else ""
               for cap in caps.values() if isinstance(cap, dict)
               for p in _list(cap.get("permissions"))}
    cargo = root / "src-tauri" / "Cargo.toml"
    cargo_text = ""
    if cargo.is_file():
        cargo_text = _read_capped(cargo)
        for dep in ("tauri", "tauri-plugin-autostart",
                    "tauri-plugin-updater"):
            if dep not in cargo_text:
                problems.append(f"Cargo.toml missing {dep}")
        if 'tauri = { version = "2"' not in cargo_text and \
                'version = "2' not in cargo_text:
            problems.append("tauri must be pinned to major version 2")
    else:
        problems.append("src-tauri/Cargo.toml missing")
    # Capability <-> dependency wiring: a granted plugin
    # permission with no Rust plugin (or no JS package) is a
    # runtime failure the config alone cannot show.
    for prefix, rust_dep, js_pkg in (
            ("updater:", "tauri-plugin-updater",
             "@tauri-apps/plugin-updater"),
            ("autostart:", "tauri-plugin-autostart",
             "@tauri-apps/plugin-autostart"),
            ("process:", "tauri-plugin-process",
             "@tauri-apps/plugin-process")):
        if any(p.startswith(prefix) for p in granted):
            if rust_dep not in cargo_text:
                problems.append(
                    f"capability grants {prefix}* but Cargo.toml "
                    f"has no {rust_dep}")
    pkg_path = root / "package.json"
    pkg = {}
    if pkg_path.is_file():
        try:
            pkg = _loads_no_dupes(_read_capped(pkg_path))
        except ValueError as exc:
            problems.append(f"package.json invalid JSON: {exc_note(exc)}")
    else:
        problems.append("shell/package.json missing")
    _lock = root / "package-lock.json"
    if not _lock.is_file():
        problems.append("shell/package-lock.json missing: "
                        "`npm ci` cannot pin frontend deps")
    else:
        try:
            _lock_data = _loads_no_dupes(_read_capped(_lock))
            if not isinstance(_lock_data, dict) or not (
                    _lock_data.get("packages")
                    or _lock_data.get("dependencies")):
                problems.append(
                    "shell/package-lock.json has no pinned "
                    "packages; `npm ci` cannot pin frontend deps")
            elif isinstance(_lock_data.get("packages"), dict):
                _root_pkg = _dict(
                    _lock_data["packages"].get(""))
                _lock_deps = {
                    **_dict(_root_pkg.get("dependencies")),
                    **_dict(_root_pkg.get(
                        "devDependencies"))}
                _pkg = pkg if isinstance(pkg, dict) else {}
                _pkg_deps = {
                    **_dict(_pkg.get("dependencies")),
                    **_dict(_pkg.get("devDependencies"))}
                if _lock_deps != _pkg_deps:
                    problems.append(
                        "package-lock.json root dependencies "
                        "drift from package.json; `npm ci` "
                        "would refuse or install a different "
                        "frontend than package.json declares")
        except ValueError as exc:
            problems.append(
                f"package-lock.json invalid JSON: {exc_note(exc)}")
    if not isinstance(pkg, dict):
        problems.append("package.json is not an object")
        pkg = {}
    js_deps = {**_dict(pkg.get("dependencies")),
               **_dict(pkg.get("devDependencies"))}
    for _dep, _spec in js_deps.items():
        if not isinstance(_spec, str) or not re.match(
                r"^[\^~>=<0-9][0-9A-Za-z.\-]*$", _spec.strip()):
            problems.append(
                f"package.json dependency {_dep} has a "
                "non-registry spec (file/git/latest refused)")
    for prefix, js_pkg in (
            ("updater:", "@tauri-apps/plugin-updater"),
            ("autostart:", "@tauri-apps/plugin-autostart"),
            ("process:", "@tauri-apps/plugin-process")):
        if any(p.startswith(prefix) for p in granted) \
                and js_pkg not in js_deps:
            problems.append(
                f"capability grants {prefix}* but package.json "
                f"has no {js_pkg}")
    # One version, three files: drift here ships an updater
    # manifest that disagrees with the binary.
    versions = {"tauri.conf.json": str(conf.get("version", "")),
                "package.json": str(pkg.get("version", ""))}
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', cargo_text)
    versions["Cargo.toml"] = m.group(1) if m else ""
    if len(set(versions.values())) != 1:
        problems.append(f"version drift across shell files: "
                        f"{versions}")
    # Rust entry points (static check only: no cargo in the VM,
    # so compilation is proven on the Windows build, not here).
    lib_rs = root / "src-tauri" / "src" / "lib.rs"
    if not lib_rs.is_file():
        problems.append("src-tauri/src/lib.rs missing")
    else:
        lib_text = _read_capped(lib_rs)
        # Honest surface: a tray feature with no tray built,
        # or a silent env-triggered auto-install, must fail
        # here rather than ship as claimed capability.
        if "tray-icon" in cargo_text and \
                "TrayIconBuilder" not in lib_text:
            problems.append(
                "Cargo.toml enables tray-icon but lib.rs "
                "builds no tray (remove the feature or wire "
                "a real tray)")
        if "JARVIS_SHELL_UPDATE_CHECK" in lib_text:
            problems.append(
                "lib.rs still has the silent env-triggered "
                "update install; updates must prompt via "
                "check_for_update/install_pending_update")
        if "download_and_install" in lib_text and \
                "install_pending_update" not in lib_text:
            problems.append(
                "lib.rs downloads/installs an update outside "
                "the prompted install_pending_update command")
        for needle in ("tauri_plugin_autostart",
                       "tauri_plugin_updater",
                       "open_panel", "hide_panel", "quit_shell",
                       "set_autostart", "check_for_update",
                       "install_pending_update",
                       "generate_handler!"):
            if needle not in lib_text:
                problems.append(
                    f"lib.rs does not wire {needle} "
                    "(plugin/command registered in config "
                    "but not in Rust)")
    for rel in ("src-tauri/src/main.rs", "src-tauri/build.rs"):
        if not (root / rel).is_file():
            problems.append(f"{rel} missing")
    # Frontend: window urls exist, and every origin the
    # frontend contacts is allowed by the CSP (a port drift
    # between bridge.js/panel.html and the CSP kills the panel
    # silently in the webview).
    frontend = root / "src"
    for win in _list(_dict(conf.get("app")).get("windows")):
        if not isinstance(win, dict):
            continue
        url = win.get("url") if isinstance(
            win.get("url"), str) else ""
        if url and not url.startswith("http") and (
                ".." in Path(url).parts
                or not (frontend / url).is_file()):
            problems.append(
                f"window {win.get('label')} url {url} not in "
                "shell/src (frontendDist)")
    csp = _parse_csp(
        _dict(_dict(conf.get("app")).get("security"))
        .get("csp") or "")
    allowed = set(csp.get("frame-src", [])) \
        | set(csp.get("connect-src", []))
    if frontend.is_dir():
        _frontend_files = sorted(frontend.iterdir())
        if len(_frontend_files) > 200:
            problems.append(
                "too many shell/src files; refusing a "
                "truncated frontend origin scan")
        for f in _frontend_files[:200]:
            if f.suffix not in (".html", ".js"):
                continue
            if f.is_file() and f.stat().st_size > 2_000_000:
                problems.append(
                    f"shell/src/{f.name} too large to scan "
                    "for origins; refusing a truncated scan")
                continue
            text = _read_capped(f)
            for origin in sorted(set(re.findall(
                    r"(?i)(?:https?|wss?)://"
                    r"(?:\[[0-9A-Fa-f:]+\]|[A-Za-z0-9.\-]+)"
                    r"(?::\d+)?", text))):
                if not _loopback_ok(origin):
                    problems.append(
                        f"shell/src/{f.name} contacts "
                        f"non-loopback origin {origin}")
                elif origin not in allowed:
                    problems.append(
                        f"shell/src/{f.name} uses {origin} but "
                        "the CSP frame-src/connect-src does not "
                        "allow it (panel would be blocked)")
    problems += _validate_frontend_mechanisms(root, caps)
    return problems


def _validate_frontend_mechanisms(root: Path, caps) -> List[str]:
    """Frontend truth: no masked states, fake buttons, dead
    commands or unused permissions.

    Every orb state the JS can display must have its own CSS
    (a state with no selector renders as idle: paused/unknown
    once did), the orb must start unknown (not idle before the
    first daemon proof), every panel button must be wired,
    every invoke() must name a registered Rust command, and
    every granted capability permission must be exercised by
    the frontend that holds it."""
    problems: List[str] = []
    src = root / "src"
    texts = {}
    for name in ("orb.html", "panel.html", "bridge.js"):
        f = src / name
        texts[name] = _read_capped(f) if f.is_file() else ""
    orb = texts["orb.html"]
    if orb:
        m = re.search(r'KNOWN_STATES\s*=\s*\[([^\]]+)\]', orb)
        states = re.findall(r'"([a-z_]+)"', m.group(1)) if m else []
        if not states:
            problems.append(
                "orb.html KNOWN_STATES not found; orb state "
                "rendering cannot be validated")
        for state in states:
            if f'[data-state="{state}"]' not in orb:
                problems.append(
                    f"orb state {state} has no CSS selector; "
                    "it would render as idle (masked state)")
        for required in ("killed", "paused", "unknown",
                         "offline"):
            if required not in states:
                problems.append(
                    f"orb KNOWN_STATES missing {required}: "
                    "that condition must never read as idle")
        if 'data-state="unknown"' not in orb:
            problems.append(
                "orb must start in unknown state, not idle "
                "before the first daemon response")
    panel = texts["panel.html"]
    if panel:
        for btn in re.findall(
                r'<button[^>]*\bid="([A-Za-z0-9_-]+)"', panel):
            if f'getElementById("{btn}")' not in panel:
                problems.append(
                    f"panel button #{btn} has no JS wiring "
                    "(fake/stub button)")
    lib = root / "src-tauri" / "src" / "lib.rs"
    lib_text = _read_capped(lib) if lib.is_file() else ""
    handler = re.search(
        r"generate_handler!\[([^\]]+)\]", lib_text)
    commands = set(re.findall(
        r"[a-z_][a-z0-9_]*", handler.group(1))) if handler else set()
    invoked = set()
    for text in texts.values():
        invoked |= set(re.findall(
            r'invoke\(\s*"([a-z_][a-z0-9_]*)"', text))
        # shellInvoke("name") indirection in panel.html
        invoked |= set(re.findall(
            r'shellInvoke\(\s*"([a-z_][a-z0-9_]*)"', text))
    for name in sorted(invoked - commands):
        problems.append(
            f"frontend invokes {name} but lib.rs registers "
            "no such command (dead button at runtime)")
    for name in sorted(commands - invoked):
        problems.append(
            f"lib.rs command {name} is never invoked by the "
            "frontend (dead surface; wire it or remove it)")
    # Permission <-> use: core window methods the JS calls.
    method_perm = {
        "startDragging": "core:window:allow-start-dragging",
        "setIgnoreCursorEvents":
            "core:window:allow-set-ignore-cursor-events",
        "show": "core:window:allow-show",
        "hide": "core:window:allow-hide",
        "close": "core:window:allow-close",
    }
    used = {perm for method, perm in method_perm.items()
            if any(f".{method}(" in text
                   for text in texts.values())}
    if any("core:event" in text or ".listen(" in text
           or ".emit(" in text for text in texts.values()):
        used |= {"core:event:allow-listen",
                 "core:event:allow-emit"}
    for cap_name, cap in (caps or {}).items():
        if not isinstance(cap, dict):
            continue
        for perm in _list(cap.get("permissions")):
            p = perm if isinstance(perm, str) else ""
            if p and p not in used:
                problems.append(
                    f"{cap_name}: permission {p} is granted "
                    "but no frontend code exercises it "
                    "(least privilege: remove it)")
    return problems
