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


def _plain_host(host: str) -> bool:
    """Plain public DNS host spelling (or a global IP literal).

    Underscore/single-label/hyphen-edge/empty-label hosts are
    not the release host a reviewer reads, however a resolver
    might treat them."""
    import ipaddress
    h = (host or "").strip().lower()
    if h.startswith("[") and "]" in h:
        try:
            return ipaddress.ip_address(
                h[1:h.index("]")]).is_global
        except ValueError:
            return False
    if h.count(":") == 1:
        h = h.rsplit(":", 1)[0]
    if not h or len(h) > 253 or not h.isascii():
        return False
    try:
        return ipaddress.ip_address(h).is_global
    except ValueError:
        pass
    labels = h.split(".")
    if len(labels) < 2 or labels[-1].isdigit():
        return False
    return all(
        1 <= len(label) <= 63
        and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?",
                         label)
        for label in labels)


def _unknown_keys(obj, allowed, where, problems):
    if isinstance(obj, dict):
        extra = sorted(str(k)[:40] for k in obj
                       if k not in allowed)
        if extra:
            problems.append(
                f"{where} has unknown keys: "
                + ", ".join(extra)
                + " (unvalidated config surface is refused, "
                "not ignored)")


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
    # fullmatch, not match: "$" also matches before a
    # trailing newline, so "0.1.0\n" once read as semver
    # (crazy293).
    return isinstance(value, str) and len(value) <= 128 \
        and bool(_SEMVER.fullmatch(value))


def _github_owner_repo_ok(owner, repo) -> bool:
    """Plain GitHub owner/repo identity (crazy276/293).

    Owners are 1-39 chars, alnum/single hyphens, never
    hyphen-edged or double-hyphened; repos are 1-100 chars
    starting and ending alnum, no dot runs or .git suffix.
    A lookalike owner/repo is a different publisher than
    the one a reviewer reads."""
    return bool(
        isinstance(owner, str) and isinstance(repo, str)
        and 1 <= len(owner) <= 39 and "--" not in owner
        and re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", owner)
        and 1 <= len(repo) <= 100 and ".." not in repo
        and not repo.lower().endswith(".git")
        and re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", repo))


# The one daemon origin the shell may contact: bridge.js and
# the panel iframe are pinned to it, so a CSP naming any
# other loopback spelling/port is a different daemon than
# the frontend talks to (or a second local service).
_DAEMON_ORIGIN = "http://127.0.0.1:8801"


def _invisible_format(text) -> bool:
    """Unicode format characters (category Cf: bidi controls,
    zero-width, tag characters, word joiner...) plus the
    combining grapheme joiner / Mongolian vowel separator.
    In consent text these spoof what is being installed."""
    import unicodedata
    # Filler/blank/object-replacement/line-separator
    # characters (crazy346) render as nothing (or a
    # break) in consent text: the same spoof as Cf.
    return any(unicodedata.category(c) == "Cf"
               or c in "\u034f\u180e\u115f\u1160\u17b4"
                       "\u17b5\u2028\u2029\u2800\u3164"
                       "\uffa0\ufffc"
               for c in str(text))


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
                    token == _DAEMON_ORIGIN
                    or token == "data:"):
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
            if token != _DAEMON_ORIGIN:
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
        if token != _DAEMON_ORIGIN:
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
    # Exact identity/schema: a renamed product/identifier or
    # an unknown top-level/app/security/build/plugin key is a
    # different app or unvalidated surface (signing commands,
    # file associations, deep links, shell/fs plugin config),
    # not a spelling this validator may wave through.
    _unknown_keys(conf, {"$schema", "productName", "version",
                         "identifier", "mainBinaryName",
                         "build", "app", "bundle", "plugins"},
                  "tauri.conf.json", problems)
    if conf.get("$schema") not in (
            None, "https://schema.tauri.app/config/2"):
        problems.append(
            "$schema must be the Tauri 2 config schema or "
            "absent (a foreign schema is a different config "
            "identity)")
    if conf.get("productName") != "Jarvis":
        problems.append(
            "productName must be exactly Jarvis (installer "
            "and updater identity)")
    if conf.get("mainBinaryName") not in (None, "Jarvis"):
        problems.append(
            "mainBinaryName must be Jarvis or absent "
            "(the NSIS installer packages Jarvis.exe)")
    _unknown_keys(_dict(conf.get("app")),
                  {"windows", "security", "withGlobalTauri"},
                  "app config", problems)
    _unknown_keys(_dict(_dict(conf.get("app")).get("security")),
                  {"csp", "assetProtocol",
                   "dangerousDisableAssetCspModification",
                   "capabilities"},
                  "app.security config", problems)
    _unknown_keys(_dict(conf.get("build")),
                  {"frontendDist", "devUrl", "beforeDevCommand",
                   "beforeBuildCommand", "beforeBundleCommand"},
                  "build config", problems)
    _unknown_keys(_dict(conf.get("bundle")),
                  {"active", "targets", "createUpdaterArtifacts",
                   "icon", "resources", "externalBin",
                   "windows"},
                  "bundle config", problems)
    _unknown_keys(_dict(_dict(conf.get("bundle")).get("windows")),
                  {"allowDowngrades", "webviewInstallMode",
                   "nsis"},
                  "bundle.windows config", problems)
    if not isinstance(conf.get("plugins"), dict):
        problems.append("plugins config missing or not an object")
    _unknown_keys(_dict(conf.get("plugins")), {"updater"},
                  "plugins config", problems)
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
    # Exact window identity: swapped urls put the panel
    # surface (updater/autostart consent) in the always-on-top
    # orb, and inverted visibility/decoration flags strand or
    # expose a window. Shape is identity, not preference.
    if labels != ["orb", "panel"]:
        # Order is identity too: the first window is the
        # shell's main window, and a swapped pair strands
        # the consent surface behind the orb's flags.
        problems.append(
            "app.windows must be exactly [orb, panel] in "
            "that order")
    _window_shape = {
        "orb": {"url": "orb.html", "visible": True,
                "resizable": False, "decorations": False,
                "transparent": True, "alwaysOnTop": True,
                "skipTaskbar": True, "shadow": False,
                "title": "Jarvis", "width": 96, "height": 96},
        "panel": {"url": "panel.html", "visible": False,
                  "resizable": True, "decorations": True,
                  "transparent": False, "alwaysOnTop": False,
                  "skipTaskbar": False,
                  "title": "Jarvis", "width": 980,
                  "height": 720},
    }
    for _label, _shape in _window_shape.items():
        _win = windows.get(_label)
        if _win is None:
            continue
        for _key, _want in _shape.items():
            # Exact type too (crazy293): 0/1/96.0 equal
            # False/True/96 in Python but are not the JSON
            # bool/int the shell identity ships.
            if type(_win.get(_key)) is not type(_want) or \
                    _win.get(_key) != _want:
                problems.append(
                    f"window {_label} {_key} must be "
                    f"{_want!r} (exact shell window identity)")
    if panel is not None and panel.get("shadow") is not None \
            and panel.get("shadow") is not True:
        problems.append(
            "window panel shadow must not be false (exact "
            "shell window identity)")
    if set(windows) - {"orb", "panel"}:
        problems.append(
            "app.windows must be exactly orb and panel: an "
            "extra window is an unreviewed shell surface")
    for label, win in windows.items():
        _unknown_keys(win, {
            "label", "title", "url", "width", "height",
            "resizable", "decorations", "transparent",
            "alwaysOnTop", "skipTaskbar", "shadow", "visible",
            "additionalBrowserArgs", "devtools", "proxyUrl"},
            f"window {label}", problems)
        if "title" in win and win.get("title") != "Jarvis":
            problems.append(
                f"window {label} title must be exactly Jarvis")
        for dim in ("width", "height"):
            if dim in win and (
                    isinstance(win.get(dim), bool)
                    or not isinstance(win.get(dim), (int, float))
                    or not 1 <= win.get(dim) <= 10000):
                problems.append(
                    f"window {label} {dim} must be a plain "
                    "positive size")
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
        if win.get("devtools") is not None and \
                win.get("devtools") is not False:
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
    _unknown_keys(asset, {"enable", "scope"},
                  "app.security.assetProtocol", problems)
    if (asset.get("enable") is not None
            and asset.get("enable") is not False) \
            or asset.get("scope"):
        problems.append(
            "app.security.assetProtocol is refused: the shell "
            "must not serve local files to the webview")
    if security.get("dangerousDisableAssetCspModification") \
            is not None and security.get(
                "dangerousDisableAssetCspModification") \
            is not False:
        problems.append(
            "dangerousDisableAssetCspModification is refused")
    inline_caps = security.get("capabilities")
    if inline_caps and not (
            isinstance(inline_caps, (list, tuple))
            and all(isinstance(c, str) for c in inline_caps)
            and set(inline_caps) == {"orb", "panel"}
            and len(inline_caps) == 2):
        # Naming only one capability file silently drops
        # the other window's permissions (dead orb drag or
        # a panel with no capability identity at all).
        problems.append(
            "inline capabilities in app.security must name "
            "exactly the orb and panel capability files: "
            "permissions live in capability files")
    build = _dict(conf.get("build"))
    if build.get("devUrl"):
        # A shipped config with a devUrl loads the frontend
        # from a dev server instead of the bundled files
        # this validator reviewed, loopback or not.
        problems.append(
            "build.devUrl is refused in the shipped config: "
            "windows load only the bundled frontend")
    for hook in ("beforeDevCommand", "beforeBuildCommand",
                 "beforeBundleCommand"):
        if build.get(hook):
            problems.append(
                f"build.{hook} is refused: build commands "
                "do not live in shell config")
    frontend_dist = build.get("frontendDist")
    if frontend_dist != "../src":
        # "src" from src-tauri is the Rust tree, not the
        # bundled frontend: only ../src names shell/src.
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
    if type(_artifacts) is not bool:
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
    if targets != ["nsis"] and targets != ("nsis",):
        # "all"/msi/appimage beside nsis is a second
        # installer identity; duplicates/case variants are
        # not the one canonical NSIS target either.
        problems.append(
            "bundle targets must be exactly [nsis]: one "
            "canonical Windows installer, no second format")
    # One canonical installer: packaging/installer.nsi bundles
    # shell + daemon sidecar. An active Tauri bundle that does
    # not bundle the sidecar would ship a second, shell-only
    # installer whose app has no daemon. Re-enable the Tauri
    # bundle only with the sidecar in externalBin/resources
    # (and uninstall hooks), retiring installer.nsi then.
    if bundle.get("active") is not False:
        # Literal false only (crazy276): missing/1/"true"/true
        # all arm a second Tauri installer beside the one
        # canonical packaging/installer.nsi, sidecar resource
        # or not. Retiring the NSIS script is the change that
        # may flip this, not a config edit alone.
        problems.append(
            "bundle.active must be literally false: "
            "packaging/installer.nsi is the one canonical "
            "installer, no second Tauri bundle")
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
    if "externalBin" in bundle:
        # The sidecar rides as the one resource mapping
        # below; an externalBin entry is another executable
        # carried by the bundle nobody validated.
        problems.append(
            "bundle.externalBin is refused: the jarvis-daemon "
            "sidecar is carried only as the resources mapping")
    icons = _list(bundle.get("icon"))
    if not icons:
        problems.append("bundle.icon is empty: Tauri bundle build "
                        "fails without icon files")
    elif not any(str(i).lower().endswith(".ico") for i in icons):
        problems.append("bundle.icon must include a .ico for "
                        "the Windows bundle")
    _icon_names = [str(i).replace("\\", "/").casefold()
                   for i in icons]
    if len(_icon_names) != len(set(_icon_names)) or any(
            not re.fullmatch(
                r"icons/[A-Za-z0-9@._-]+\.(png|ico)", name)
            for name in _icon_names):
        problems.append(
            "bundle.icon entries must be distinct plain "
            "icons/*.png|ico files inside the shell tree")
    if icons != ["icons/32x32.png", "icons/128x128.png",
                 "icons/128x128@2x.png", "icons/icon.png",
                 "icons/icon.ico"]:
        problems.append(
            "bundle.icon must be exactly the five shipped "
            "icon files (installer/taskbar identity)")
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
    if resources != {"../../dist/jarvis-daemon":
                     "jarvis-daemon"}:
        # Any other source mapped to the sidecar name (an
        # icon, a stale dist folder) ships a fake daemon
        # under the trusted name.
        problems.append(
            "bundle.resources must be exactly the "
            "../../dist/jarvis-daemon sidecar mapping")
    if carried - {"jarvis-daemon"}:
        problems.append(
            "bundle.resources carries files besides the "
            "jarvis-daemon sidecar: extra carried executables "
            "are unvalidated bundle surface")
    _bundle_windows = _dict(bundle.get("windows"))
    if "windows" in bundle and not isinstance(
            bundle.get("windows"), dict):
        problems.append("bundle.windows must be an object")
    if _bundle_windows.get("allowDowngrades") is not False:
        # Explicit literal false (crazy310): a downgrade
        # channel replays an old signed build (with its
        # known holes) as an "update"; the NSIS installer
        # refuses downgrades and so must the bundle, and a
        # missing key leaves the identity to a default this
        # validator never read.
        problems.append(
            "bundle.windows.allowDowngrades must be "
            "literally false: updates never downgrade")
    _webview = _bundle_windows.get("webviewInstallMode")
    if _webview != {"type": "skip"}:
        # The canonical NSIS installer checks for WebView2
        # and refuses honestly; it never downloads code
        # unasked. A bundle mode that fetches/embeds a
        # runtime is a different, unreviewed installer.
        problems.append(
            "bundle.windows.webviewInstallMode must be "
            "skip: the installer never downloads or embeds "
            "the WebView2 runtime unasked")
    nsis = _dict(_bundle_windows.get("nsis"))
    if "nsis" in _bundle_windows and not isinstance(
            _bundle_windows.get("nsis"), dict):
        problems.append("bundle.windows.nsis must be an object")
    if set(nsis) - {"installMode"}:
        # installerHooks/template/languages are arbitrary
        # NSIS code or a second installer identity riding
        # in config nobody validated.
        problems.append(
            "bundle.windows.nsis has unknown keys: only "
            "installMode is validated (installer hooks and "
            "templates are unreviewed installer code)")
    if nsis.get("installMode") != "currentUser":
        # Required, not optional (crazy293): a missing
        # bundle.windows/nsis/installMode silently defaults
        # the installer identity this validator never read.
        problems.append(
            "nsis installMode must be currentUser (per-user, "
            "no admin) ")
    updater = _dict(_dict(conf.get("plugins")).get("updater"))
    if set(updater) - {"pubkey", "endpoints",
                       "dangerousInsecureTransportProtocol",
                       "windows"}:
        # Exact updater schema: a smuggled headers/channel
        # key is published update surface nobody validated
        # (headers can carry credentials to the endpoint).
        problems.append(
            "updater config has unknown keys: only pubkey, "
            "endpoints and windows.installMode are validated")
    _updater_windows = updater.get("windows")
    # Required, not optional (crazy293): a missing
    # windows/installMode defaults the update install
    # visibility this validator never read.
    if not isinstance(_updater_windows, dict) or \
            set(_updater_windows) - {"installMode"}:
        problems.append(
            "updater windows config must be an object "
            "with only installMode")
    elif _updater_windows.get("installMode") not in (
            "passive", "basicUi"):
        # "quiet" installs and restarts with no visible
        # installer at all: the panel prompt is consent
        # to a visible install, never a silent one.
        problems.append(
            "updater windows installMode must be passive "
            "or basicUi: quiet/silent update installs "
            "are refused")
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
    def _endpoint_key(ep):
        # :443 and host case are the same channel spelled
        # two ways; duplicate detection must see through
        # the alias, not just exact string repeats.
        if not isinstance(ep, str):
            return ep
        _head, _sep, _rest = ep.partition("://")
        _host, _slash, _path = _rest.partition("/")
        _host = _host.lower()
        if _host.endswith(":443"):
            _host = _host[:-4]
        return f"{_head.lower()}://{_host}{_slash}{_path}"
    if len(endpoints) != len(set(
            _endpoint_key(e) for e in endpoints)):
        # A duplicated endpoint is not a fallback channel;
        # it only disguises how many channels really exist.
        problems.append("updater endpoints contain duplicates")
    if len(endpoints) > 1:
        # One update channel: a second endpoint is a second
        # publisher the prompt never names.
        problems.append(
            "updater must have exactly one endpoint channel")
    for ep in endpoints:
        if isinstance(ep, str) and not re.fullmatch(
                r"https://github\.com/[A-Za-z0-9_.-]+/"
                r"[A-Za-z0-9_.-]+/releases/latest/download/"
                r"latest\.json", ep):
            problems.append(
                "updater endpoint must be the single GitHub "
                "Releases latest.json channel "
                "(.../releases/latest/download/latest.json)")
        if isinstance(ep, str):
            # Owner/repo plain identity (crazy276): GitHub
            # owners never start/end with a hyphen or carry
            # underscores/dots, and a repo spelled b.git/.git
            # or with dot runs is a lookalike channel a
            # reviewer reads as the real one.
            _segs = ep.split("/")
            if len(_segs) >= 6 and _segs[2] == "github.com" \
                    and not _github_owner_repo_ok(
                        _segs[3], _segs[4]):
                problems.append(
                    "updater endpoint owner/repo must be "
                    "plain GitHub identity (no leading/"
                    "trailing hyphen, underscore owner, "
                    "dot runs or .git suffix)")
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
        # Aliased spellings of the same endpoint (trailing-dot
        # host, dot/empty path segments, percent-encoding, a
        # non-443 port) are a different channel than the one
        # a reviewer reads; the endpoint is the channel, so
        # it must be spelled plainly and exactly.
        _ep_path = ep.split("/", 3)[3] \
            if ep.count("/") >= 3 else ""
        _ep_port = host.rsplit(":", 1)[1] \
            if host.count(":") == 1 else ""
        if host.endswith(".") or "%" in ep \
                or not ep.isascii() \
                or not _plain_host(host) \
                or ";" in ep or "@" in _ep_path \
                or any(label.startswith("xn--")
                       for label in host.lower().split(".")) \
                or any(c in ep for c in " \t\r\n\\?#") \
                or any(ord(c) < 0x20 or ord(c) == 0x7f
                       for c in ep) \
                or (_ep_port and _ep_port != "443") \
                or any(s in ("", ".", "..")
                       for s in _ep_path.split("/")):
            problems.append(
                "updater endpoint must be a plain https url "
                "with no aliasing (trailing-dot host, dot or "
                "empty segments, percent-encoding, non-443 "
                "port, query or whitespace)")
    problems += _validate_pubkey(updater.get("pubkey") or "")
    ident = conf.get("identifier")
    if ident != "app.jarvis.desktop":
        problems.append(
            "identifier must be exactly app.jarvis.desktop "
            "(per-user install/autostart identity)")
    version = conf.get("version")
    if not _is_semver(version) or "-" in str(version) \
            or "+" in str(version):
        # Plain release version only (crazy276): a prerelease
        # or build-metadata suffix is a second update channel
        # (beta/nightly) riding in the stable shell identity,
        # and NSIS/VIProductVersion cannot spell it either.
        problems.append(
            "version must be plain release semver "
            "(no prerelease/build-metadata channel suffix)")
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
        _unknown_keys(cap, {"$schema", "identifier",
                            "description", "windows", "webviews",
                            "permissions", "remote", "urls",
                            "platforms", "local"},
                      f"{name}: capability", problems)
        if cap.get("$schema") not in (
                None, "../gen/schemas/desktop-schema.json"):
            problems.append(
                f"{name}: capability $schema is not the "
                "Tauri desktop schema")
        _desc = cap.get("description")
        if "description" in cap and (
                not isinstance(_desc, str)
                or len(_desc) > 1000
                or _invisible_format(_desc)
                or any(ord(c) < 0x20 or ord(c) == 0x7f
                       for c in _desc)):
            problems.append(
                f"{name}: capability description malformed")
        if "platforms" in cap and (
                not isinstance(cap.get("platforms"),
                               (list, tuple))
                or not cap.get("platforms")
                or len(set(cap.get("platforms", [])))
                != len(cap.get("platforms", []))
                or any(p not in ("windows", "macOS", "linux",
                                 "android", "iOS")
                       for p in cap.get("platforms", []))):
            problems.append(
                f"{name}: capability platforms malformed")
        if "local" in cap and cap.get("local") is not True:
            # local=false binds permissions to remote
            # content; only bundled windows hold permissions.
            problems.append(
                f"{name}: capability local must be true")
        ident = cap.get("identifier")
        if not isinstance(ident, str) or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]*", ident or ""):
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
        _windows_truncated = False
        if isinstance(cap_windows, (list, tuple)) \
                and len(cap_windows) > 100:
            problems.append(
                f"{name}: too many capability windows; "
                "refusing a truncated validation")
            cap_windows = list(cap_windows)[:100]
            _windows_truncated = True
        if not isinstance(cap_windows, (list, tuple)) or \
                not cap_windows or not all(
                    isinstance(w, str) for w in cap_windows):
            problems.append(
                f"{name}: capability windows malformed")
            cap_windows = [w for w in _list(cap_windows)
                           if isinstance(w, str)]
        if not cap_windows:
            problems.append(f"{name}: capability has no windows")
        if not _windows_truncated and len(cap_windows) != len(set(
                w.casefold() for w in cap_windows)):
            problems.append(
                f"{name}: duplicate capability windows")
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
        if cap_webviews is not None and not cap_webviews:
            problems.append(
                f"{name}: capability webviews empty")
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
        if len(cap_webviews) != len(set(
                w.casefold() for w in cap_webviews
                if isinstance(w, str))):
            problems.append(
                f"{name}: duplicate capability webviews")
        raw_perms = cap.get("permissions", [])
        if not isinstance(raw_perms, (list, tuple)):
            problems.append(f"{name}: permissions malformed")
            raw_perms = []
        if len(raw_perms) > 200:
            problems.append(
                f"{name}: too many permissions; refusing to "
                "validate a truncated list")
        _perm_names = [
            (perm if isinstance(perm, str) else
             perm.get("identifier", "")
             if isinstance(perm, dict) else "")
            for perm in list(raw_perms)[:200]]
        _perm_folded = [p.casefold() for p in _perm_names
                        if isinstance(p, str) and p]
        if len(_perm_folded) != len(set(_perm_folded)):
            problems.append(
                f"{name}: duplicate capability permissions")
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


def _latest_url_problems(label: str, url, version="") -> List[str]:
    problems: List[str] = []
    if not isinstance(url, str) or len(url) > 2000 or \
            not url.startswith("https://"):
        return [f"{label} update url must be https"]
    # A published manifest url is fetched verbatim by every
    # installed copy: query/fragment (signed-url credentials
    # ride there), whitespace, backslashes, dot segments and
    # trailing-dot hosts are never a plain release asset url.
    if url != url.strip() or not url.isascii() or any(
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
    if any(part.startswith("xn--")
           for part in host.lower().split(".")):
        # A punycode lookalike host is not the plain
        # release host a reviewer reads.
        problems.append(
            f"{label} update url host must not be punycode")
    if _host_is_private_or_encoded(host):
        problems.append(
            f"{label} update url must not be private/loopback")
    path = url.split("/", 3)[3] if url.count("/") >= 3 else ""
    if not _plain_host(host) or ";" in url or "@" in path:
        problems.append(
            f"{label} update url must name a plain public "
            "host and path (no underscore/single-label host, "
            "path parameters or @ aliasing)")
    segments = [s.lower() for s in path.split("/")]
    if any(s in (".", "..", "%2e", "%2e%2e", ".%2e", "%2e.")
           for s in segments):
        problems.append(
            f"{label} update url must not contain dot segments")
    # Percent-encoding, empty segments and a non-443 port
    # alias the asset a reviewer reads (a %2f or %00 in the
    # filename is not the plain release asset named).
    _port = host.rsplit(":", 1)[1] if host.count(":") == 1 else ""
    if "%" in url or any(s == "" for s in segments) \
            or (_port and _port != "443"):
        problems.append(
            f"{label} update url must be a plain release "
            "asset url (no percent-encoding, empty segments "
            "or non-443 port)")
    # A windows entry must name an installer artifact, not a
    # script/archive the updater would hand to the shell.
    if label.startswith("windows-") and not (
            segments and segments[-1] == "jarvis-setup.exe"):
        problems.append(
            f"{label} update url must name the "
            "Jarvis-Setup.exe installer artifact")
    if label.startswith(("darwin-", "linux-")) and not (
            segments and segments[-1].endswith(".tar.gz")):
        # A windows installer/script riding in a darwin or
        # linux entry is unvalidated update surface for
        # that platform, however good the windows entry is.
        problems.append(
            f"{label} update url must name a .tar.gz "
            "updater artifact")
    # Note: a release-tag segment (…/v0.1.0/…) need not
    # equal the manifest version here -- the signed version
    # field is authoritative for the updater's compare.
    # The generator (scripts/make_latest_json.py) refuses
    # to publish a mismatched tag as publishing hygiene.
    if "replace" in url.lower() or "owner/repo" in url.lower():
        problems.append(
            f"{label} update url is still a placeholder")
    if re.match(r"^https://([^/]+\.)?example\."
                r"(com|org|net)(/|$)", url):
        problems.append(
            f"{label} update url points at an example host")
    # Endpoint allowlist (crazy276): the manifest is fetched
    # from the one GitHub Releases channel, so its artifact
    # urls live on exactly github.com (a lookalike host --
    # github.com.evil.com, raw.githubusercontent.com -- is a
    # different publisher however plain it looks), and the
    # windows artifact is a release-download asset path, not
    # an arbitrary repo file or the latest/download alias
    # (which would re-resolve to whatever is newest at
    # install time, not the version consented to).
    if host not in ("github.com", "github.com:443"):
        problems.append(
            f"{label} update url host must be exactly "
            "github.com (the one release channel)")
    _segs = path.split("/")
    if len(_segs) >= 2 and not _github_owner_repo_ok(
            _segs[0], _segs[1]):
        problems.append(
            f"{label} update url owner/repo must be plain "
            "GitHub identity (no leading/trailing hyphen "
            "owner, dot runs or .git suffix)")
    if label.startswith("windows-") and \
            "/releases/latest/download/" in "/" + path + "/":
        problems.append(
            f"{label} update url must name a tagged "
            "release asset, not the latest/download alias "
            "(which re-resolves at install time)")
    return problems


def _latest_sig_problems(label: str, sig, url="") -> List[str]:
    if not isinstance(sig, str) or not sig or len(sig) > 10000:
        return [f"{label} update signature missing: "
                "updater will (correctly) refuse it"]
    try:
        decoded = base64.b64decode(
            sig, validate=True).decode("utf-8")
    except ValueError:  # binascii.Error/UnicodeDecodeError
        return [f"{label} signature is not valid base64"]
    lines = [ln.rstrip("\r") for ln in decoded.splitlines()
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
    # The comments are part of the signed structure: empty
    # comment text is not signer-produced, and a trusted
    # timestamp: claim must be a real, non-future unix time
    # (the trusted comment text itself is otherwise the
    # signer's, verified cryptographically by the updater).
    if _invisible_format(lines[0] + lines[2]) or any(
            ord(c) < 0x20 and c != "\t" or ord(c) == 0x7f
            for c in lines[0] + lines[2]):
        return [f"{label} signature comments contain "
                "control or bidi-override characters"]
    if not lines[0][len("untrusted comment:"):].strip() \
            or not lines[2][len("trusted comment:"):].strip():
        return [f"{label} signature comments are not "
                "minisign-shaped (comment text required)"]
    # Exact trusted-comment shape: one timestamp, one file,
    # nothing else. A duplicate file: parameter or a trailing
    # extra token is a second identity claim riding in the
    # signed comment, whichever one a parser reads first.
    _trusted = re.fullmatch(
        r"trusted comment: timestamp:(0|[1-9]\d*)[\t ]"
        r"file:([^\s]+)", lines[2])
    if _trusted is None:
        return [f"{label} signature trusted comment is not "
                "exactly timestamp:<unix> file:<artifact>"]
    import time as _time
    _stamp = _trusted.group(1)
    if len(_stamp) > 12 or int(_stamp) > _time.time() + 86400:
        return [f"{label} signature trusted timestamp "
                "is malformed or in the future"]
    # Signature identity: the trusted comment must name
    # exactly the artifact the url downloads (basename only,
    # no folder). A well-formed .sig for another file beside
    # this url is a mismatched release, whoever generated it.
    _file_match = _trusted
    _asset = str(url).rstrip("/").rsplit("/", 1)[-1]
    if _asset and ("/" in _file_match.group(2) \
            .replace("\\", "/") or _file_match.group(2) \
            .casefold() != _asset.casefold()):
        return [f"{label} signature trusted comment does "
                "not name the url artifact"]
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
    # Exact Tauri manifest schema: an unknown field (a
    # smuggled "channel", a second signature) is published
    # update surface nobody validated.
    if set(manifest) - {"version", "notes", "pub_date",
                        "platforms"}:
        problems.append(
            "latest.json has unknown fields: "
            + ", ".join(sorted(
                str(k)[:40] for k in manifest
                if k not in ("version", "notes", "pub_date",
                             "platforms"))))
    version = manifest.get("version", "")
    if not _is_semver(version):
        problems.append("latest.json version must be semver")
    notes = manifest.get("notes", "")
    if not isinstance(notes, str) or len(notes) > 10000:
        problems.append(
            "latest.json notes must be bounded text")
    elif _invisible_format(notes) or any(
            (ord(c) < 0x20 and c not in "\n\t")
            or ord(c) == 0x7f
            or 0x80 <= ord(c) <= 0x9f for c in notes):
        # Notes are shown in the update prompt: control/ESC
        # and bidi-override characters spoof what the user
        # is consenting to install.
        problems.append(
            "latest.json notes must not contain control or "
            "bidi-override characters")
    elif re.search(
            r"(?i)(?:^\s*(?:beta|alpha|nightly|canary|"
            r"preview|rc[0-9]*|insider|snapshot|"
            r"experimental|unstable|development|testing|"
            r"dev|dogfood|pre-release|release[-\s]candidate|"
            r"early[-\s]access|beta-testing)\.?\s*$|"
            r"\b(downgrade[sd]?|"
            r"downgrading|down-grade|"
            r"rollback|roll-back|roll\s+back(?:\s+to)?|"
            r"revert\s+(?:to\s+version|this\s+release)|"
            r"(?:previous|older|earlier|prior|old|former|"
            r"preceding|legacy)\s+"
            r"(?:version|build|release)|"
            r"(?:return|restore|go\s+back)\s+to\s+(?:the\s+)?"
            r"(?:previous|older|earlier|prior|old)\s+"
            r"(?:version|build|release)|"
            r"installs?\s+an?\s+(?:older|earlier|prior|old|"
            r"legacy)\s+(?:version|build|release)|"
            # crazy346: closed/open/public beta, a beta
            # program, channel: beta, revert/undo the
            # update and go back a version are the same
            # non-stable/downgrade lane ("beta crash
            # fixes" stays plain release notes).
            r"(?:closed|open|public)\s+(?:beta|alpha)|"
            r"(?:beta|alpha|nightly|canary|preview)\s+"
            r"(?:program|programme)|"
            r"channel\s*:\s*(?:beta|alpha|nightly|canary|"
            r"preview|dev|rc[0-9]*)|"
            r"(?:revert|undo|uninstall|remove)\s+the\s+"
            r"update|go\s+back\s+a\s+version|"
            r"(?:beta|alpha|nightly|preview|canary|dev|"
            r"prerelease|pre-release|early[-\s]access|"
            r"unstable|release[-\s]candidate|snapshot|"
            r"insider|testing|experimental|development|"
            r"beta-testing)[-\s]+"
            r"(?:channel|build|release|version|update|"
            r"fixes|preview|snapshot|program|programme)|"
            # crazy346 channel builds: debug/staging/qa/
            # test/trunk/ci/unreleased/prototype/demo/
            # trial/limited/edge/rolling builds are not
            # the stable release ("test fixes" and
            # "debug fixes" stay plain release notes).
            r"(?:debug|staging|qa|test|trunk|head|ci|"
            r"unreleased|wip|prototype|demo|trial|"
            r"limited|edge|rolling)[-\s]+"
            r"(?:channel|build|release|version|update|"
            r"program|programme)|"
            # crazy328 channel spellings: dogfood/internal/
            # private/rc builds and a bare channel word as
            # the whole notes are the same non-stable lane
            # ("internal fixes" stays plain release notes).
            r"(?:dogfood|internal|private|rc[0-9]*)[-\s]+"
            r"(?:channel|build|release|version|update))"
            r"\b)", notes):
        # Downgrade/rollback/channel wording (crazy276):
        # notes are the consent text for a forward stable
        # update; a manifest announcing a rollback or a
        # beta/nightly channel is a different release than
        # the prompt claims, whoever signed it.
        problems.append(
            "latest.json notes announce a downgrade/"
            "rollback or non-stable channel; the stable "
            "channel never ships either")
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
        if parsed is None or parsed.tzinfo is None \
                or not isinstance(pub_date, str) \
                or "T" not in pub_date:
            problems.append(
                "latest.json pub_date must be ISO-8601 "
                "with a timezone")
        elif parsed > datetime.now(timezone.utc) + timedelta(
                days=1):
            problems.append(
                "latest.json pub_date is in the future")
        elif parsed.year < 2020:
            # An ancient pub_date is not a release date; it
            # defeats freshness comparison in the updater.
            problems.append(
                "latest.json pub_date predates any release")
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
    _known_platforms = {
        "windows-x86_64", "windows-aarch64", "windows-i686",
        "darwin-x86_64", "darwin-aarch64",
        "linux-x86_64", "linux-aarch64", "linux-i686",
        "linux-armv7"}
    for label, entry in platforms.items():
        label = str(label)[:64]
        if label not in _known_platforms:
            # An unknown/misspelled platform key beside the
            # good windows entry is unvalidated surface (and
            # a typo'd key silently ships no update there).
            problems.append(
                f"latest.json platform {label!r} is not a "
                "known Tauri updater platform")
        if not isinstance(entry, dict):
            problems.append(
                f"latest.json {label} platform malformed")
            continue
        if set(entry) - {"url", "signature"}:
            problems.append(
                f"latest.json {label} platform has unknown "
                "fields")
        problems += _latest_url_problems(
            label, entry.get("url", ""), version)
        problems += _latest_sig_problems(
            label, entry.get("signature", ""),
            entry.get("url", ""))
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
    # Source identity per package: a git/sparse-registry
    # source or a missing/malformed checksum beside the
    # right names is a different supply chain than crates.io.
    problems = []
    seen = set()
    for block in re.split(r"(?m)^\[\[package\]\]\s*$", text)[1:]:
        fields = dict(re.findall(
            r'(?m)^(name|version|source|checksum)\s*=\s*'
            r'"([^"]*)"', block.split("[[", 1)[0]))
        name = fields.get("name", "")
        version = fields.get("version", "")
        if not name or not version:
            problems.append(
                "Cargo.lock package entry missing name/version")
            continue
        if (name, version) in seen:
            problems.append(
                f"Cargo.lock duplicate package {name} {version}")
        seen.add((name, version))
        if name == "jarvis-shell":
            conf_path = root / "src-tauri" / "tauri.conf.json"
            try:
                conf_version = json.loads(
                    _read_capped(conf_path)).get("version")
            except Exception:
                conf_version = None
            if conf_version and version != conf_version:
                problems.append(
                    "Cargo.lock jarvis-shell version "
                    f"{version} drifts from tauri.conf.json "
                    f"{conf_version}")
            if fields.get("source"):
                problems.append(
                    "Cargo.lock jarvis-shell must be the "
                    "local package, not a registry source")
            continue
        if fields.get("source") != (
                "registry+https://github.com/rust-lang/"
                "crates.io-index"):
            problems.append(
                f"Cargo.lock package {name} does not come "
                "from the crates.io registry")
        if not re.fullmatch(r"[0-9a-f]{64}",
                            fields.get("checksum", "")):
            problems.append(
                f"Cargo.lock package {name} has no valid "
                "sha256 checksum pin")
    return problems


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
    # A symlinked input (or symlinked parent folder) is not
    # the committed file: the build would package whatever
    # it points at, outside the reviewed tree. Alternate
    # Tauri config formats beside the JSON are a second
    # config identity the JSON validator never read.
    _walked = 0
    for _dirpath, _dirnames, _filenames in __import__(
            "os").walk(root):
        _walked += len(_dirnames) + len(_filenames)
        if _walked > 5000:
            problems.append(
                "shell tree too large to scan for symlinks; "
                "refusing a truncated scan")
            break
        for _name in _dirnames + _filenames:
            if (Path(_dirpath) / _name).is_symlink():
                problems.append(
                    "shell tree contains a symlink: "
                    + str((Path(_dirpath) / _name)
                          .relative_to(root)))
                _dirnames[:] = []
                break
    if root.is_symlink():
        problems.append("shell tree root is a symlink")
    for _rel in ("src-tauri/tauri.conf.json5",
                 "src-tauri/tauri.conf.toml",
                 "src-tauri/.tauri.conf.json",
                 "tauri.conf.json", "tauri.conf.json5",
                 "tauri.conf.toml"):
        if (root / _rel).exists() or (root / _rel).is_symlink():
            problems.append(
                f"shell/{_rel} is an alternate Tauri config; "
                "tauri.conf.json is the one config identity")
    # Registry/source redirect files silently repoint every
    # dependency download (npm ci / cargo build) at another
    # host; the committed tree has none and must stay that
    # way unless a reviewer adds one deliberately here.
    for _rel in (".npmrc", ".cargo/config.toml",
                 ".cargo/config", "src-tauri/.cargo/config.toml",
                 "src-tauri/.cargo/config"):
        if (root / _rel).exists() or (root / _rel).is_symlink():
            problems.append(
                f"shell/{_rel} is a registry/source redirect "
                "file: dependency downloads must come from "
                "the public registries the lockfiles name")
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
    # Exact tree identity: an extra capability/frontend/
    # Rust/icon file is unreviewed shell surface even when
    # its contents look harmless (a second frontend page
    # can invoke panel commands; a second capability can
    # bind permissions to a window).
    for _rel, _want in (
            ("src-tauri/capabilities",
             {"orb.json", "panel.json"}),
            ("src", {"bridge.js", "orb.html", "panel.html"}),
            ("src-tauri/src", {"lib.rs", "main.rs"}),
            ("src-tauri/icons",
             {"32x32.png", "128x128.png", "128x128@2x.png",
              "icon.png", "icon.ico"})):
        _dir = root / _rel
        _have = {f.name for f in _dir.iterdir()} \
            if _dir.is_dir() else set()
        if _have != _want:
            problems.append(
                f"shell/{_rel} must contain exactly "
                f"{sorted(_want)} (has {sorted(_have)})")
    # Capability identity: file, identifier, window and
    # permissions agree per window; swapping orb/panel
    # contents hands the orb's drag permissions to the
    # panel file a reviewer reads as permission-free.
    _want_caps = {
        "orb.json": ("orb", ["orb"],
                     ["core:window:allow-start-dragging",
                      "core:window:allow-set-ignore-"
                      "cursor-events"]),
        "panel.json": ("panel", ["panel"], []),
    }
    for _name, (_ident, _wins, _perms) in _want_caps.items():
        _cap = caps.get(_name)
        if isinstance(_cap, dict) and (
                _cap.get("identifier") != _ident
                or _cap.get("windows") != _wins
                or _cap.get("permissions") != _perms):
            problems.append(
                f"{_name}: capability identity must be "
                f"{_ident} for {_wins} with permissions "
                f"{_perms}")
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
        # Official crates.io plugins only: a [patch]/[source]
        # section or a git/path dependency swaps the updater
        # or autostart plugin for unreviewed code while every
        # name/version check above still passes. Comments
        # prove nothing either way, so strip them first.
        _cargo_code = "\n".join(
            line.split("#", 1)[0]
            for line in cargo_text.splitlines())
        if re.search(r"(?m)^\s*\[(patch|source)[.\]]",
                     _cargo_code) or re.search(
                r"\b(git|path)\s*=", _cargo_code):
            problems.append(
                "Cargo.toml has a patch/source/git/path "
                "dependency source: shell plugins come from "
                "crates.io only, never a local or git swap")
        # Exact dependency identity: an extra crate, an
        # alternate registry, or a feature widening the
        # shell (shell-open etc.) is unreviewed code in
        # the updater/autostart binary.
        if re.search(r"\bregistry\s*=", _cargo_code):
            problems.append(
                "Cargo.toml dependency names an alternate "
                "registry: crates.io only")
        # A renamed dependency (package = "evil") keeps the
        # reviewed name in every check above while building
        # a different crate; dotted dependency keys and
        # extra sections ([features]/[profile]/[workspace])
        # are the same unreviewed-surface shape.
        if re.search(r"\bpackage\s*=", _cargo_code):
            problems.append(
                "Cargo.toml dependency is renamed via "
                "package =: crate identity must be the "
                "reviewed name")
        if re.search(r"(?m)^\s*dependencies\s*\.",
                     _cargo_code):
            problems.append(
                "Cargo.toml has a dotted dependencies key: "
                "dependencies live in the reviewed tables")
        for _sec_match in re.finditer(
                r"(?m)^\s*\[([^\]]+)\]\s*$", _cargo_code):
            _sec_name = _sec_match.group(1).strip()
            if _sec_name not in (
                    "package", "lib", "build-dependencies",
                    "dependencies") and not re.fullmatch(
                    r"target\.'cfg\([^']*\)'\.dependencies",
                    _sec_name) and not re.search(
                    r"(?:^|\.)dependencies\."
                    r"(?:tauri|tauri-plugin-autostart|"
                    r"tauri-plugin-updater|serde|tauri-build)$",
                    _sec_name):
                problems.append(
                    f"Cargo.toml section [{_sec_name}] is "
                    "unvalidated build surface")
        _features = re.findall(
            r"features\s*=\s*\[([^\]]*)\]", _cargo_code)
        _feature_names = {
            f for group in _features
            for f in re.findall(
                r"""["']([^"']+)["']""", group)}
        if _feature_names - {"derive"}:
            problems.append(
                "Cargo.toml enables unvalidated crate "
                f"features: {sorted(_feature_names)}")
        # Package identity lives in [package], not in a
        # later [package.metadata] table repeating the right
        # strings beside a renamed package.
        _pkg_section = ""
        _in_package = False
        for _line in _cargo_code.splitlines():
            _sec = re.match(r"\s*\[([^\]]+)\]\s*$", _line)
            if _sec:
                _in_package = _sec.group(1).strip() == "package"
                continue
            if _in_package:
                _pkg_section += _line + "\n"
        if not re.search(
                r"""(?m)^name\s*=\s*["']jarvis-shell["']""",
                _pkg_section) or not re.search(
                r"""(?m)^license\s*=\s*["']Apache-2\.0["']""",
                _pkg_section):
            problems.append(
                "Cargo.toml package identity must be "
                "jarvis-shell / Apache-2.0")
        # Dependency version identity: tauri/plugins pin
        # major 2, serde major 1. A "*" beside another
        # crate's "2" is not a pin.
        _want_major = {"tauri": "2", "tauri-build": "2",
                       "tauri-plugin-autostart": "2",
                       "tauri-plugin-updater": "2",
                       "serde": "1"}
        for _dep, _major in _want_major.items():
            _dep_lines = [
                ln for ln in _cargo_code.splitlines()
                if re.match(
                    r'\s*"?' + re.escape(_dep) + r'"?\s*=',
                    ln)]
            _q = '["' + chr(39) + ']'
            _ver = _major + r'(?:\.[0-9]+)*'
            if _dep_lines and not any(
                    re.search(
                        r'version\s*=\s*' + _q + _ver + _q, ln)
                    or re.fullmatch(
                        r'\s*"?' + re.escape(_dep)
                        + r'"?\s*=\s*' + _q + _ver + _q
                        + r'\s*', ln)
                    for ln in _dep_lines):
                problems.append(
                    f'Cargo.toml {_dep} must pin major '
                    f'version {_major}')
        _allowed_deps = {"tauri", "tauri-plugin-autostart",
                         "tauri-plugin-updater", "serde",
                         "tauri-build"}
        _section = ""
        for _line in _cargo_code.splitlines():
            _sec = re.match(r"\s*\[([^\]]+)\]\s*$", _line)
            if _sec:
                _section = _sec.group(1).strip()
                _dep_sec = re.search(
                    r"(?:^|\.)dependencies\.([A-Za-z0-9_-]+)$",
                    _section)
                if _dep_sec and _dep_sec.group(1) \
                        not in _allowed_deps:
                    problems.append(
                        "Cargo.toml has unvalidated "
                        f"dependency {_dep_sec.group(1)}")
                continue
            if _section.endswith("dependencies"):
                _dep = re.match(
                    r'\s*"?([A-Za-z0-9_-]+)"?\s*=', _line)
                if _dep and _dep.group(1) not in _allowed_deps:
                    problems.append(
                        "Cargo.toml has unvalidated "
                        f"dependency {_dep.group(1)}")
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
    if isinstance(pkg, dict) and pkg:
        # Exact frontend identity: install lifecycle
        # scripts run on npm ci, overrides/workspaces swap
        # the locked tree, a public/renamed package is a
        # different publish identity.
        _unknown_keys(pkg, {"name", "private", "version",
                            "type", "scripts", "dependencies",
                            "devDependencies", "license"},
                      "package.json", problems)
        if pkg.get("name") != "jarvis-shell" or \
                pkg.get("private") is not True or \
                pkg.get("type") != "module" or \
                pkg.get("license") != "Apache-2.0":
            problems.append(
                "package.json identity must be private "
                "jarvis-shell module / Apache-2.0")
        if pkg.get("dependencies") != {
                "@tauri-apps/api": "^2.0.0",
                "@tauri-apps/plugin-autostart": "^2.0.0",
                "@tauri-apps/plugin-updater": "^2.0.0"} or \
                pkg.get("devDependencies") != {
                    "@tauri-apps/cli": "^2.0.0"}:
            # An extra plugin package (shell/fs/http) or a
            # widened spec (>=0) is unreviewed frontend
            # surface even with a matching lock entry.
            problems.append(
                "package.json dependencies must be exactly "
                "the Tauri api/autostart/updater ^2.0.0 set")
        if pkg.get("scripts") != {
                "tauri": "tauri", "dev": "tauri dev",
                "build": "tauri build --no-bundle"}:
            problems.append(
                "package.json scripts must be exactly the "
                "tauri/dev/build scripts (install lifecycle "
                "scripts run unreviewed code on npm ci)")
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
                if _lock_data.get("name") != "jarvis-shell" \
                        or _lock_data.get("lockfileVersion") != 3 \
                        or (isinstance(pkg, dict) and pkg
                            and _lock_data.get("version")
                            != pkg.get("version")):
                    problems.append(
                        "package-lock.json identity must be "
                        "jarvis-shell lockfileVersion 3 at "
                        "the package.json version")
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
                # Every locked package must resolve to the
                # public npm registry with a sha512 integrity
                # pin: a tampered resolved/integrity pair is
                # how npm ci installs different code than
                # the lockfile review approved.
                _packages = _lock_data.get("packages")
                if isinstance(_packages, dict) \
                        and len(_packages) > 500:
                    problems.append(
                        "package-lock.json has too many "
                        "packages; refusing a truncated "
                        "integrity scan")
                if isinstance(_packages, dict):
                    for _name, _entry in list(
                            _packages.items())[:500]:
                        if not _name:
                            continue
                        _entry = _dict(_entry)
                        _resolved = _entry.get("resolved")
                        _integrity = _entry.get("integrity")
                        # Tarball identity: the resolved URL
                        # must name this package at this
                        # version, integrity must decode to
                        # a real 64-byte sha512, no install
                        # scripts, and only the Tauri closure
                        # may ride in the lock.
                        _pkg_name = str(_name).removeprefix(
                            "node_modules/")
                        _base = _pkg_name.rsplit("/", 1)[-1]
                        _want_resolved = (
                            "https://registry.npmjs.org/"
                            f"{_pkg_name}/-/{_base}-"
                            f"{_entry.get('version')}.tgz")
                        try:
                            _digest_ok = isinstance(
                                _integrity, str) and \
                                _integrity.startswith(
                                    "sha512-") and len(
                                base64.b64decode(
                                    _integrity[7:],
                                    validate=True)) == 64
                        except Exception:
                            _digest_ok = False
                        if "/node_modules/" in _pkg_name \
                                or not _pkg_name.startswith(
                                "@tauri-apps/") \
                                or _entry.get(
                                    "hasInstallScript") is True \
                                or not isinstance(
                                _entry.get("version"), str) \
                                or not _is_semver(
                                _entry.get("version")) \
                                or _resolved != _want_resolved \
                                or not _digest_ok:
                            problems.append(
                                "package-lock.json entry "
                                f"{str(_name)[:80]} does not "
                                "resolve to registry.npmjs.org "
                                "with a sha512 integrity pin")
                            break
                    # Every declared dependency needs its
                    # locked entry: a root dep with no entry
                    # is installed from somewhere the lock
                    # review never saw.
                    for _dep in _pkg_deps:
                        if f"node_modules/{_dep}" not in _packages:
                            problems.append(
                                "package-lock.json has no "
                                f"locked entry for {_dep}")
                            break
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
    _main_rs = root / "src-tauri" / "src" / "main.rs"
    if _main_rs.is_file():
        # main.rs runs before the shell: arbitrary code
        # there is unreviewed startup surface. The only
        # sanctioned body delegates to the library run().
        _main_body = re.sub(
            r"//[^\n]*", "",
            _read_capped(_main_rs))
        _main_body = re.sub(r"\s+", " ", _main_body).strip()
        if _main_body != (
                '#![cfg_attr(not(debug_assertions), '
                'windows_subsystem = "windows")] '
                'fn main() { jarvis_shell_lib::run() }'):
            problems.append(
                "src-tauri/src/main.rs must be exactly the "
                "jarvis_shell_lib::run() delegate")
    _build_rs = root / "src-tauri" / "build.rs"
    if _build_rs.is_file():
        # build.rs runs arbitrary code at build time; the
        # only sanctioned body is the Tauri build call.
        _body = re.sub(r"\s+", " ",
                       _read_capped(_build_rs)).strip()
        if _body != "fn main() { tauri_build::build() }":
            problems.append(
                "src-tauri/build.rs must be exactly "
                "tauri_build::build() (build scripts run "
                "unreviewed code otherwise)")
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
        _frontend_files = sorted(
            f for f in frontend.rglob("*") if f.is_file())
        if len(_frontend_files) > 200:
            problems.append(
                "too many shell/src files; refusing a "
                "truncated frontend origin scan")
        for f in _frontend_files[:200]:
            if f.suffix not in (".html", ".js", ".mjs",
                                ".css"):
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
                    r"(?::\d+)?", text))
                    | {"//" + h for h in re.findall(
                        r"""["'`]//([A-Za-z0-9.\-]+"""
                        r"""(?::\d+)?)""", text)}):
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
        # Single/backtick-quoted command names invoke the
        # same Rust command as double-quoted ones.
        invoked |= set(re.findall(
            r"""invoke\(\s*["'`]([a-z_][a-z0-9_]*)["'`]""",
            text))
        invoked |= set(re.findall(
            r"""shellInvoke\(\s*["'`]([a-z_][a-z0-9_]*)"""
            r"""["'`]""", text))
    # Custom commands are not capability-gated by window:
    # the orb (always-on-top click target) may only open
    # the panel. Updater/autostart/quit consent lives in
    # the panel window (lib.rs also gates by label).
    _orb_invoked = set(re.findall(
        r"""invoke\(\s*["'`]([a-z_][a-z0-9_]*)["'`]""",
        orb))
    for name in sorted(_orb_invoked - {"open_panel"}):
        problems.append(
            f"orb.html invokes {name}: the orb window may "
            "only invoke open_panel (updater/autostart/quit "
            "consent is panel-only)")
    for name in sorted(invoked - commands):
        problems.append(
            f"frontend invokes {name} but lib.rs registers "
            "no such command (dead button at runtime)")
    _exact_commands = {"open_panel", "hide_panel",
                       "quit_shell", "set_autostart",
                       "check_for_update",
                       "install_pending_update"}
    for name in sorted(commands - _exact_commands):
        problems.append(
            f"lib.rs registers unvalidated command {name}: "
            "the shell command surface is exactly the six "
            "reviewed commands")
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
