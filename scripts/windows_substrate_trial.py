"""Substrate trial behind executor_core (lane A).

Trials candidate Windows UIA substrates behind the
executor_core contract, without vendoring or downloading
anything: the builtin uiautomation/pywinauto lane, plus an
operator-installed agent-desktop / Cua Driver CLI *if one is
already present* (discovery -> version/status -> snapshot ->
read-only ref drill -> stale/bare-ref refusal probes ->
evidence verdict).  No clicks, no typing, no sends, no
--headed, voice off.  Snapshot element names/values and
window titles are never printed: counts, codes and the
sanitised CLI version only.

Honesty rules (executor_core.substrate_trial_verdict):
off Windows the verdict is not_windows and the exit code is
nonzero -- a contract-only check is not a substrate trial.
On Windows an absent CLI is cli_status=unavailable with
cli_ok=False (overall ok only for the builtin lane, and
only when --require-cli was not given); a present but
broken/incomplete CLI fails the whole trial.  Installing a
CLI is an operator decision: pin a release, verify its
licence (agent-desktop Apache-2.0, Cua Driver MIT; Cua's
AGPL/FSL parts stay out), then run e.g.

  python scripts/windows_substrate_trial.py \
      --require-cli --cli agent-desktop --app <app-name>

agent-desktop 1.4.1 (Apache-2.0, pinned) is additionally
trialled for real through friday.human.agent_desktop
(version/status/list-windows/snapshot); the
JARVIS_REQUIRE_AGENT_DESKTOP=1 environment flag (CI) fails
the trial when that lane is missing or wrong-version.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent))

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_WINDOWS = 2
MAX_OUTPUT_CHARS = 262144
MAX_WALK_NODES = 20000
try:
    from friday.human.executor_core import (
        SUBSTRATE_ENV_OVERRIDES as _ENV_OVERRIDES)
except Exception:  # standalone copy without the package
    _ENV_OVERRIDES = {
        "agent-desktop": "JARVIS_AGENT_DESKTOP_PATH",
        "cua-driver": "JARVIS_CUA_DRIVER_PATH",
    }
_VERSION_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?"
                         r"(?:[-+][A-Za-z0-9.-]{1,32})?\b")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def assess(result: dict, platform: str,
           require_cli: bool = False) -> bool:
    """Derived verdict via executor_core; strict-typed.

    Mutates ``result`` with substrate_status / cli_status /
    cli_ok / trial_ok for the JSON report.  Never ok off
    Windows, never ok on truthy-but-not-True checks."""
    from friday.human.executor_core import (
        substrate_trial_verdict)
    if not isinstance(result, dict):
        return False
    verdict = substrate_trial_verdict(
        result, platform, require_cli=require_cli)
    result["substrate_status"] = verdict["status"]
    result["cli_status"] = verdict["cli_status"]
    result["cli_ok"] = verdict["cli_ok"]
    result["trial_ok"] = verdict["ok"]
    return verdict["ok"]


def discover(which=None, environ=None) -> dict:
    """{cli: path|None} for already-installed CLIs only.

    An env override must name the expected binary (basename
    fence) -- it may relocate agent-desktop, never point the
    trial at an arbitrary program.  A rejected override does
    not silently fall back to PATH."""
    which = which or shutil.which
    environ = os.environ if environ is None else environ
    found = {}
    for cli, env_name in _ENV_OVERRIDES.items():
        override = environ.get(env_name)
        if override:
            base = Path(str(override)).name.lower()
            if base in (cli, cli + ".exe") and \
                    "\n" not in str(override):
                found[cli] = str(override)
            else:
                found[cli] = None
            continue
        found[cli] = which(cli) or which(cli + ".exe")
    return found


def _run(argv, timeout, runner):
    """One bounded, shell-free CLI invocation.

    Returns {returncode, stdout, code}; stderr content is
    never surfaced (it can carry paths/desktop text)."""
    try:
        proc = runner(
            list(argv), shell=False, capture_output=True,
            text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"returncode": None, "stdout": "",
                "code": "TIMEOUT"}
    except OSError:
        return {"returncode": None, "stdout": "",
                "code": "SPAWN_FAILED"}
    stdout = getattr(proc, "stdout", "") or ""
    if not isinstance(stdout, str):
        stdout = ""
    if len(stdout) > MAX_OUTPUT_CHARS:
        return {"returncode": getattr(proc, "returncode",
                                      None),
                "stdout": "", "code": "OUTPUT_TOO_LARGE"}
    return {"returncode": getattr(proc, "returncode", None),
            "stdout": stdout, "code": ""}


def _envelope(run):
    """(payload|None, ok, code) for one JSON-envelope run."""
    from friday.human.executor_core import (
        classify_substrate_envelope)
    if run["code"]:
        return None, False, run["code"]
    try:
        payload = json.loads(run["stdout"].strip())
    except (ValueError, AttributeError):
        return None, False, "NOT_JSON"
    ok, code = classify_substrate_envelope(
        payload, run["returncode"])
    return payload, ok, code


def _version_of(run):
    """Sanitised version string from envelope or plain text,
    or "" -- version output is untrusted text, so only a
    version-shaped token may reach the report."""
    if run["code"] or run["returncode"] != 0:
        return ""
    text = run["stdout"]
    try:
        payload = json.loads(text.strip())
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        if payload.get("ok") is False:
            return ""
        data = payload.get("data")
        if isinstance(data, dict):
            for key in ("version", "cli_version"):
                value = data.get(key)
                if isinstance(value, str):
                    match = _VERSION_RE.search(value[:128])
                    if match:
                        return match.group(0)
        text = json.dumps(payload)[:4096]
    match = _VERSION_RE.search(text[:4096])
    return match.group(0) if match else ""


def extract_refs(data, cli):
    """(refs, identities, truncated): walk a snapshot payload.

    Collects only ref/token strings plus, for twin detection,
    the sibling role/name/id identity -- identities stay in
    memory for the ambiguity fence and are never reported.
    Node/depth caps keep a hostile/huge snapshot bounded."""
    key = "ref" if cli == "agent-desktop" else "element_token"
    refs, identities = [], {}
    stack = [(data, 0)]
    nodes = 0
    while stack:
        node, depth = stack.pop()
        nodes += 1
        if nodes > MAX_WALK_NODES or depth > 16:
            return refs, identities, True
        if isinstance(node, dict):
            ref = node.get(key)
            if isinstance(ref, str):
                refs.append(ref)
                identity = tuple(
                    node.get(field) if isinstance(
                        node.get(field), str) else ""
                    for field in ("role", "name",
                                  "automation_id",
                                  "native_id"))
                if any(identity):
                    identities[ref] = identity
            stack.extend((value, depth + 1)
                         for value in node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend((value, depth + 1) for value in node)
    return refs, identities, False


def _ambiguous_fence_ok(refs, cli):
    """Our fence refuses a duplicated ref before any action."""
    from friday.human.executor_core import validate_snapshot_refs
    if not refs:
        return False
    _valid, code = validate_snapshot_refs(
        [refs[0], refs[0]], cli=cli)
    return code == "AMBIGUOUS_TARGET"


def _pick_unique_ref(refs, identities):
    """First ref whose known identity is not a twin, else
    None when every identified ref is ambiguous."""
    counts = {}
    for identity in identities.values():
        counts[identity] = counts.get(identity, 0) + 1
    for ref in refs:
        identity = identities.get(ref)
        if identity is None or counts.get(identity, 0) == 1:
            return ref
    return None


def trial_agent_desktop(exe, runner, timeout, app="",
                        window_id=""):
    """Read-only agent-desktop trial: version, status,
    snapshot, ref drill (--root), stale/bare refusal probes.
    Never click/type/--headed; the only ref action re-reads."""
    from friday.human.executor_core import validate_snapshot_refs
    cli = {"name": "agent-desktop", "discovered": True,
           "exe": Path(str(exe)).name, "version": "",
           "version_ok": False, "status_ok": False,
           "snapshot_ok": False, "snapshot_code": "",
           "ref_count": 0, "ref_read_ok": False,
           "ref_read_code": "", "stale_refused": False,
           "stale_code": "", "bare_ref_refused": False,
           "ambiguous_refused": False}
    version_run = _run([exe, "version"], timeout, runner)
    cli["version"] = _version_of(version_run)
    status_run = _run([exe, "status"], timeout, runner)
    _payload, status_ok, _code = _envelope(status_run)
    cli["status_ok"] = bool(status_ok)
    cli["version_ok"] = bool(cli["version"] and status_ok)
    if not cli["version_ok"]:
        return cli
    argv = [exe, "snapshot"]
    if app:
        argv += ["--app", app]
    if window_id:
        argv += ["--window-id", window_id]
    argv += ["-i", "--compact"]
    payload, ok, code = _envelope(_run(argv, timeout, runner))
    refs, identities = [], {}
    if ok:
        refs, identities, truncated = extract_refs(
            payload.get("data"), "agent-desktop")
        cli["ref_count"] = len(refs)
        valid, ref_code = validate_snapshot_refs(refs)
        cli["snapshot_ok"] = bool(valid) and not truncated
        cli["snapshot_code"] = "" if cli["snapshot_ok"] \
            else (ref_code or "SNAPSHOT_TRUNCATED")
        cli["ambiguous_refused"] = _ambiguous_fence_ok(
            refs, "agent-desktop")
        if cli["snapshot_ok"]:
            target = _pick_unique_ref(refs, identities)
            if target is None:
                cli["ref_read_code"] = "AMBIGUOUS_TARGET"
                cli["ambiguous_refused"] = True
            else:
                _p, read_ok, read_code = _envelope(_run(
                    [exe, "snapshot", "--root", target,
                     "-i", "--compact"], timeout, runner))
                cli["ref_read_ok"] = bool(read_ok)
                cli["ref_read_code"] = read_code
    else:
        cli["snapshot_code"] = code
        if code == "AMBIGUOUS_TARGET":
            # The CLI itself refused an ambiguous snapshot:
            # honest refusal, but no snapshot was trialled,
            # so snapshot_ok stays False (narrow --app /
            # --window-id and re-run).
            cli["ambiguous_refused"] = True
    _p, stale_ok, stale_code = _envelope(_run(
        [exe, "snapshot", "--root",
         "@s000000000000:e999999", "-i", "--compact"],
        timeout, runner))
    cli["stale_code"] = stale_code
    _p, bare_ok, bare_code = _envelope(_run(
        [exe, "snapshot", "--root", "@e8",
         "-i", "--compact"], timeout, runner))
    cli["bare_ref_refused"] = bool(
        not bare_ok and bare_code in (
            "INVALID_ARGS", "STALE_REF"))
    cli["stale_refused"] = bool(
        not stale_ok and stale_code == "STALE_REF"
        and cli["bare_ref_refused"])
    return cli


def trial_cua_driver(exe, runner, timeout, pid=None,
                     window_id=""):
    """Cua Driver prep trial: version, tool inventory and
    schemas, snapshot only for an operator-named pid/window.
    No safe read-only ref verb is pinned yet, so ref_read /
    stale stay unattempted and cli_ok stays False -- prep
    evidence, never a claimed pass.  Pin the schema from
    `describe` output on Windows before extending this."""
    from friday.human.executor_core import validate_snapshot_refs
    cli = {"name": "cua-driver", "discovered": True,
           "exe": Path(str(exe)).name, "version": "",
           "version_ok": False, "tools_ok": False,
           "snapshot_ok": False, "snapshot_code": "",
           "ref_count": 0, "ref_read_ok": False,
           "ref_read_code": "NOT_ATTEMPTED_NO_SAFE_REF_VERB",
           "stale_refused": False,
           "stale_code": "NOT_ATTEMPTED_NO_SAFE_REF_VERB",
           "ambiguous_refused": False}
    version_run = _run([exe, "--version"], timeout, runner)
    cli["version"] = _version_of(version_run)
    tools_run = _run([exe, "list-tools"], timeout, runner)
    cli["tools_ok"] = bool(
        not tools_run["code"]
        and tools_run["returncode"] == 0
        and "get_window_state" in tools_run["stdout"])
    schemas_ok = True
    for tool in ("get_window_state", "click"):
        run = _run([exe, "describe", tool], timeout, runner)
        schemas_ok = schemas_ok and bool(
            not run["code"] and run["returncode"] == 0
            and run["stdout"].strip())
    cli["version_ok"] = bool(
        cli["version"] and cli["tools_ok"] and schemas_ok)
    if not cli["version_ok"]:
        return cli
    if pid is None or not str(window_id).isdigit():
        cli["snapshot_code"] = "TARGET_NOT_CONFIGURED"
        return cli
    args = json.dumps(
        {"pid": pid, "window_id": int(window_id),
         "include_screenshot": False},
        separators=(",", ":"))
    run = _run([exe, "get_window_state", args],
               timeout, runner)
    if run["code"] or run["returncode"] != 0:
        cli["snapshot_code"] = run["code"] or "NONZERO_EXIT"
        return cli
    try:
        payload = json.loads(run["stdout"].strip())
    except ValueError:
        cli["snapshot_code"] = "NOT_JSON"
        return cli
    refs, _identities, truncated = extract_refs(
        payload, "cua-driver")
    cli["ref_count"] = len(refs)
    valid, ref_code = validate_snapshot_refs(
        refs, cli="cua-driver")
    cli["snapshot_ok"] = bool(valid) and not truncated
    cli["snapshot_code"] = "" if cli["snapshot_ok"] \
        else (ref_code or "SNAPSHOT_TRUNCATED")
    cli["ambiguous_refused"] = _ambiguous_fence_ok(
        refs, "cua-driver")
    return cli


def _builtin_lane(platform):
    """Builtin UIA imports + desktop snapshot (Windows only;
    importing UIA stacks off Windows is neither needed nor
    honest evidence).  Counts only, never the desktop name."""
    result = {"substrate": {}}
    if platform != "win32":
        for name in ("uiautomation", "pywinauto"):
            result["substrate"][name] = {
                "imported": False, "error": "not_windows"}
        result["desktop_error"] = "not_windows"
        return result
    for name in ("uiautomation", "pywinauto"):
        try:
            module = __import__(name)
            result["substrate"][name] = {
                "imported": True,
                "version": str(getattr(
                    module, "__version__", "unknown"))[:64]}
        except Exception as exc:  # noqa: BLE001
            result["substrate"][name] = {
                "imported": False,
                "error": type(exc).__name__}
    try:
        import uiautomation as auto
        root = auto.GetRootControl()
        result["desktop_children"] = len(root.GetChildren())
    except Exception as exc:  # noqa: BLE001
        result["desktop_error"] = type(exc).__name__
    return result


def _agent_desktop_lane(platform):
    """Proven client lane: pinned agent-desktop through
    friday.human.agent_desktop (version/status/list-windows/
    snapshot of first accessible window).  Counts only."""
    if platform != "win32":
        return {"ok": False, "error": "not_windows"}
    try:
        from friday.human.agent_desktop import (
            AgentDesktopClient, snapshot_elements)
        client = AgentDesktopClient()
        ad = {"binary": client.binary}
        if not client.available:
            ad["ok"] = False
            return ad
        ad["version"] = client.version()
        client.ensure_pinned()
        ad["status_ok"] = client.status() is not None
        windows = client.list_windows()
        ad["windows"] = len(windows)
        accessible = [w for w in windows
                      if w.get("accessible") is not False
                      and w.get("id")]
        ad["accessible_windows"] = len(accessible)
        if accessible:
            snap = client.snapshot(
                window_id=str(accessible[0]["id"]))
            rows, truncated = snapshot_elements(snap)
            ad["snapshot_elements"] = len(rows)
            ad["snapshot_truncated"] = truncated
        ad["ok"] = bool(ad["status_ok"])
        return ad
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}


def build_result(platform, runner=None, which=None,
                 cli_choice="auto", app="", window_id="",
                 pid=None, timeout=15, require_cli=False,
                 environ=None):
    """Full trial observation + derived verdict fields."""
    from friday.human.executor_core import (
        EvidenceVerdict, validate_plan)
    from friday.human.routines import RoutineStep
    runner = runner or subprocess.run
    result = _builtin_lane(platform)
    result["platform"] = platform
    steps = [RoutineStep("read", "desktop")]
    plan, error = validate_plan(steps, source="test")
    result["plan_ok"] = plan is not None and not error
    children = result.get("desktop_children")
    snapshot_observed = bool(
        platform == "win32" and result["plan_ok"]
        and isinstance(children, int)
        and not isinstance(children, bool)
        and "desktop_error" not in result)
    verdict = EvidenceVerdict(
        action="read",
        effect="confirmed" if snapshot_observed else "none",
        evidence=(
            f"desktop snapshot observed {children} children; "
            "Step IR plan validated"
            if snapshot_observed else
            "substrate snapshot unconfirmed"))
    result["verdict_ok"] = verdict.ok
    result["verdict"] = verdict.to_dict()
    result["cli"] = {"discovered": False}
    result["cli_discovery"] = {
        name: False for name in _ENV_OVERRIDES}
    if platform == "win32" and cli_choice != "none":
        found = discover(which=which, environ=environ)
        result["cli_discovery"] = {
            name: bool(path) for name, path in found.items()}
        chosen = None
        if cli_choice in _ENV_OVERRIDES:
            chosen = cli_choice
        elif found.get("agent-desktop"):
            chosen = "agent-desktop"
        elif found.get("cua-driver"):
            chosen = "cua-driver"
        if chosen and found.get(chosen):
            if chosen == "agent-desktop":
                result["cli"] = trial_agent_desktop(
                    found[chosen], runner, timeout,
                    app=app, window_id=window_id)
            else:
                result["cli"] = trial_cua_driver(
                    found[chosen], runner, timeout, pid=pid,
                    window_id=window_id)
        elif chosen:
            result["cli"] = {"name": chosen,
                             "discovered": False}
    result["agent_desktop"] = _agent_desktop_lane(platform)
    env = os.environ if environ is None else environ
    require_ad = env.get(
        "JARVIS_REQUIRE_AGENT_DESKTOP") == "1"
    ok = assess(result, platform,
                require_cli=require_cli or require_ad)
    if require_ad and not bool(
            (result.get("agent_desktop") or {}).get("ok")):
        ok = False
        result["substrate_status"] = "windows_failed"
    if platform == "win32" and cli_choice == "none":
        result["cli_status"] = "disabled"
        if require_cli:
            result["trial_ok"] = False
            result["substrate_status"] = "windows_failed"
            ok = False
    result["trial_ok"] = bool(ok)
    return result


def main(argv=None, platform=None, runner=None, which=None,
         environ=None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only substrate trial behind "
                    "executor_core (Windows only).")
    parser.add_argument(
        "--cli", choices=("auto", "agent-desktop",
                          "cua-driver", "none"),
        default="auto")
    parser.add_argument("--require-cli", action="store_true",
                        help="fail unless a CLI trial passes")
    parser.add_argument("--app", default="",
                        help="app name for agent-desktop "
                             "snapshot")
    parser.add_argument("--window-id", default="")
    parser.add_argument("--pid", type=int, default=None,
                        help="Cua snapshot target pid")
    parser.add_argument("--timeout", type=int, default=15,
                        help="per-command timeout seconds "
                             "(1-60)")
    args = parser.parse_args(argv)
    platform = platform or sys.platform
    if not 1 <= args.timeout <= 60:
        parser.error("--timeout must be 1-60")
    if len(args.app) > 200 or any(
            ord(ch) < 32 for ch in args.app):
        parser.error("--app is not a safe app name")
    if args.window_id and not _SAFE_TOKEN_RE.fullmatch(
            args.window_id):
        parser.error("--window-id is not a safe token")
    if args.pid is not None and not 0 < args.pid < 2 ** 31:
        parser.error("--pid out of range")
    result = build_result(
        platform, runner=runner, which=which,
        cli_choice=args.cli, app=args.app,
        window_id=args.window_id, pid=args.pid,
        timeout=args.timeout, require_cli=args.require_cli,
        environ=environ)
    print(json.dumps(result, indent=2, default=str,
                     sort_keys=True))
    if platform != "win32":
        return EXIT_NOT_WINDOWS
    return EXIT_OK if result["trial_ok"] else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
