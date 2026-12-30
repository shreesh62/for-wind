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
the trial when that lane is missing or wrong-version, and
forces the CLI drill onto agent-desktop (never a Cua or
builtin-only substitute).

Report coherence (run50): ``ok``/``trial_ok``/
``substrate_status``/exit code are the overall verdict and
always agree; ``failure_reasons`` names the failed lanes
(codes only) and is non-empty exactly when not ok;
``limitations`` names what an ok trial did not prove; the
desktop-snapshot evidence verdict is ``desktop_verdict``,
scoped by name, never a bare ``verdict.ok`` beside a
failed trial.  The drill spawns through the production
bounded lane (batch-shim, scrubbed-env, capped output),
the same semantics as the client lane, and default
discovery is the absolute-PATH resolver, never cwd-first
``shutil.which``.

Run7 (real Windows, 1.4.1) proved the client lane
(list-windows -> snapshot -i --compact --window-id <id>,
21 elements) while this drill false-failed: it snapshotted
with no window and read only ``ref`` where real element
rows carry ``ref_id``, so ref_count was 0 / NO_REFS, and
its fabricated-snapshot stale probe was refused as
SNAPSHOT_NOT_FOUND, not STALE_REF.  The drill therefore
uses the proven client lane and shapes: discover an
accessible window when none is named, read ref_id (legacy
ref too), drill ``snapshot -i --compact --root <ref>``,
probe staleness inside the observed snapshot id, and
accept only the refusal codes the real CLI uses for each
probe.  Ambiguous/stale drill refusals try the next ref /
window (bounded) instead of false-failing a substrate
that refused honestly; a drill that never succeeds still
fails, with the last code recorded.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent))

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_WINDOWS = 2
# Match the proven client lane cap (agent_desktop._MAX_OUT):
# a real compact snapshot of a large window is not a failure
# merely for exceeding a smaller harness-only cap.
MAX_OUTPUT_CHARS = 4_000_000
MAX_WALK_NODES = 20000
MAX_WALK_DEPTH = 64
# Bounded honest probing: enough windows/refs to route around
# an empty, twin-only or just-changed surface, never a loop
# that shops until a broken substrate happens to green.
MAX_WINDOW_CANDIDATES = 5
MAX_DRILL_ATTEMPTS = 8
# Refusal codes the real CLI uses per probe.  A fabricated /
# expired snapshot id is SNAPSHOT_NOT_FOUND; a missing element
# inside a live snapshot is STALE_REF; a bare @e8 is malformed
# (INVALID_ARGS, or the same stale/snapshot refusals).  Generic
# failures (TIMEOUT, NOT_JSON, SPAWN_FAILED, ...) prove nothing
# about ref fencing and are never accepted as a refusal.
_STALE_REFUSAL_CODES = ("STALE_REF", "SNAPSHOT_NOT_FOUND")
_BARE_REFUSAL_CODES = ("INVALID_ARGS", "STALE_REF",
                       "SNAPSHOT_NOT_FOUND")
# Drill refusals that mean "this ref, honestly refused" -- try
# the next ref/window rather than condemning the substrate.
_DRILL_RETRY_CODES = ("AMBIGUOUS_TARGET", "STALE_REF",
                      "SNAPSHOT_NOT_FOUND")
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
    not silently fall back to PATH.

    Default discovery is the production resolver, not
    ``shutil.which``: which searches cwd first on Windows,
    so a planted ``agent-desktop.exe`` in the probe's cwd
    would be the substrate trialled (and then run), and its
    PATHEXT spelling need not be the on-disk name.  The
    resolver searches absolute PATH entries only, skips cwd
    and UNC entries, and returns on-disk case (run50).  An
    injected ``which`` (fakes) keeps its own semantics."""
    environ = os.environ if environ is None else environ
    found = {}
    for cli, env_name in _ENV_OVERRIDES.items():
        override = environ.get(env_name)
        if override:
            base = Path(str(override)).name.lower()
            if base in (cli, cli + ".exe", cli + ".cmd") and \
                    "\n" not in str(override):
                found[cli] = str(override)
            else:
                found[cli] = None
            continue
        if which is not None:
            found[cli] = which(cli) or which(cli + ".exe")
            continue
        try:
            from friday.bounded_subprocess import (
                resolve_executable)
            # A caller environ naming no PATH at all is a
            # flags dict, not a PATH statement: inherit the
            # operator PATH rather than searching defpath.
            env = environ if any(
                isinstance(k, str) and k.upper() == "PATH"
                for k in environ) else os.environ
            found[cli] = resolve_executable(cli, env=env)
        except Exception:  # noqa: BLE001 - undiscovered
            found[cli] = None
    return found


def _bounded_runner(argv, shell=False, capture_output=True,
                    text=True, errors="replace", timeout=15):
    """Default CLI runner: the production bounded lane.

    The drill previously spawned the CLI with raw
    ``subprocess.run(capture_output=True)`` while the client
    lane used ``run_bounded`` -- so the two lanes disagreed
    about the same binary (run50): an npm ``.cmd`` shim is
    not CreateProcess-able directly and spawn-failed the
    drill while the client lane ran it through cmd.exe;
    output was buffered unbounded before the cap check;
    and the child inherited the full probe environment.
    ``run_bounded`` is the one semantics: absolute-PATH /
    explicit-path resolution, batch shims via cmd.exe with
    unsafe-argument refusal, scrubbed env, capped streaming
    readers, tree kill on timeout/overflow.  Timeout maps
    to ``TimeoutExpired`` so ``_run`` records TIMEOUT, and
    spawn failure stays an ``OSError`` (SPAWN_FAILED)."""
    if shell:
        raise ValueError("substrate trial never uses a shell")
    from types import SimpleNamespace

    from friday.bounded_subprocess import run_bounded
    result = run_bounded(
        list(argv), timeout_s=timeout,
        max_stdout_chars=MAX_OUTPUT_CHARS + 1,
        max_stderr_chars=65536,
        overflow_kill_chars=MAX_OUTPUT_CHARS + 1,
        eof_grace_s=0.1)
    if result.timed_out:
        raise subprocess.TimeoutExpired(argv, timeout)
    return SimpleNamespace(
        returncode=result.returncode
        if result.returncode is not None else -1,
        stdout=result.stdout, stderr=result.stderr)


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


def _identity_of(node):
    """Twin identity from the aliases the client lane reads.

    The real CLI resolves a ref only when role, native id,
    name and description are unique in the window, so those
    (with their documented aliases) are the identity; a row
    with none of them is unknown, not a twin of every other
    unknown row.  Identities stay in memory, never reported."""
    def text(*fields):
        for field in fields:
            value = node.get(field)
            if isinstance(value, str) and value:
                return value
        return ""
    identity = (
        text("role", "type"),
        text("name", "title", "label"),
        text("automation_id", "native_id"),
        text("description"))
    return identity if any(identity) else None


def extract_refs(data, cli):
    """(refs, identities, truncated): walk a snapshot payload.

    Real agent-desktop element rows carry ``ref_id`` (the
    client lane's snapshot_elements shape, run7-proven);
    legacy ``ref`` rows are read too.  A row claiming two
    different refs contributes both, so the validation fence
    refuses the contradiction instead of first-wins guessing.
    Node/depth caps keep a hostile/huge snapshot bounded."""
    refs, identities = [], {}
    stack = [(data, 0)]
    nodes = 0
    while stack:
        node, depth = stack.pop()
        nodes += 1
        if nodes > MAX_WALK_NODES or depth > MAX_WALK_DEPTH:
            return refs, identities, True
        if isinstance(node, dict):
            if cli == "agent-desktop":
                claimed = [node.get(field) for field in
                           ("ref_id", "ref")]
                claimed = [value for value in claimed
                           if isinstance(value, str)]
                if len(set(claimed)) > 1:
                    # Contradiction: repeat one claim so the
                    # validation fence refuses AMBIGUOUS_TARGET
                    # instead of treating one row as two
                    # independently drillable elements.
                    row_refs = claimed + claimed[:1]
                else:
                    row_refs = claimed[:1]
            else:
                token = node.get("element_token")
                row_refs = [token] if isinstance(
                    token, str) else []
            identity = _identity_of(node)
            for ref in row_refs:
                refs.append(ref)
                if identity is not None:
                    identities[ref] = identity
            # Reversed so the stack pops in document order:
            # refs are drilled in the order the CLI listed
            # them, not LIFO-reverse.
            stack.extend((value, depth + 1) for value in
                         reversed(list(node.values())))
        elif isinstance(node, (list, tuple)):
            stack.extend((value, depth + 1)
                         for value in reversed(node))
    return refs, identities, False


def _ambiguous_fence_ok(refs, cli):
    """Our fence refuses a duplicated ref before any action."""
    from friday.human.executor_core import validate_snapshot_refs
    if not refs:
        return False
    _valid, code = validate_snapshot_refs(
        [refs[0], refs[0]], cli=cli)
    return code == "AMBIGUOUS_TARGET"


def _drill_order(refs, identities):
    """Refs ordered unique-identity first, twins last.

    Twin-name rows are not pre-refused: the CLI's own
    identity (native id/description) may still resolve one,
    and a read-only --root drill is safe to attempt -- the
    CLI refuses AMBIGUOUS_TARGET if it truly cannot tell
    the twins apart.  Ordering just spends attempts on the
    likeliest refs first."""
    counts = {}
    for identity in identities.values():
        counts[identity] = counts.get(identity, 0) + 1
    unique, twins = [], []
    for ref in refs:
        identity = identities.get(ref)
        if identity is None or counts.get(identity, 0) == 1:
            unique.append(ref)
        else:
            twins.append(ref)
    return unique + twins


def _snapshot_id_of(refs):
    """Snapshot id shared by qualified refs, else ""."""
    for ref in refs or []:
        match = re.fullmatch(
            r"@([A-Za-z0-9][A-Za-z0-9_-]{0,63}):e[0-9]{1,9}",
            ref if isinstance(ref, str) else "")
        if match:
            return match.group(1)
    return ""


def _stale_probe_ref(refs):
    """A ref inside the observed snapshot naming no element.

    That is the honest STALE_REF probe: the snapshot exists,
    the element does not.  With no observed snapshot the
    fabricated id is refused SNAPSHOT_NOT_FOUND instead --
    either code is an honest refusal, recorded as-is."""
    snapshot_id = _snapshot_id_of(refs)
    if not snapshot_id:
        return "@s000000000000:e999999"
    taken = set(refs)
    for number in (999999, 999998, 999997, 999996):
        probe = f"@{snapshot_id}:e{number}"
        if probe not in taken:
            return probe
    return f"@{snapshot_id}:e999995"


def _window_candidates(data):
    """Accessible window ids from a list-windows payload.

    Same shape tolerance as the client lane (bare list or
    {windows: [...]}), focused window first (the surface
    the user is looking at), then list order, bounded.
    Ids stay in memory; only counts reach the report."""
    rows = data if isinstance(data, list) else (
        data.get("windows") if isinstance(data, dict)
        else None)
    if not isinstance(rows, list):
        return [], 0
    focused, rest = [], []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("accessible") is False:
            continue
        window_id = row.get("id")
        if isinstance(window_id, bool) or not isinstance(
                window_id, (str, int)):
            continue
        window_id = str(window_id)
        if not window_id or len(window_id) > 128 or any(
                ord(ch) < 32 for ch in window_id):
            continue
        if row.get("is_focused") is True:
            focused.append(window_id)
        else:
            rest.append(window_id)
    ordered = []
    for window_id in focused + rest:
        if window_id not in ordered:
            ordered.append(window_id)
    return ordered[:MAX_WINDOW_CANDIDATES], len(ordered)


def trial_agent_desktop(exe, runner, timeout, app="",
                        window_id=""):
    """Read-only agent-desktop trial on the proven lane.

    version (pinned) -> status -> snapshot -> --root drill
    -> stale/bare refusal probes.  Snapshot targeting mirrors
    friday.human.agent_desktop: an explicit --window-id wins,
    else --app, else list-windows and snapshot an accessible
    window (focused first) -- never a bare snapshot whose
    target the CLI has to guess.  Arg order is the client
    lane's: snapshot -i --compact [--window-id|--app|--root].
    Never click/type/--headed; the only ref action re-reads.
    """
    from friday.human.agent_desktop import PINNED_VERSION
    from friday.human.executor_core import validate_snapshot_refs
    cli = {"name": "agent-desktop", "discovered": True,
           "exe": Path(str(exe)).name, "version": "",
           "pinned_version": PINNED_VERSION,
           "version_ok": False, "status_ok": False,
           "windows_seen": 0, "windows_tried": 0,
           "snapshot_ok": False, "snapshot_code": "",
           "snapshot_complete": None,
           "ref_count": 0, "ref_read_ok": False,
           "ref_read_code": "", "drill_attempts": 0,
           "stale_refused": False, "stale_code": "",
           "bare_ref_refused": False, "bare_code": "",
           "ambiguous_refused": False}
    version_run = _run([exe, "version"], timeout, runner)
    cli["version"] = _version_of(version_run)
    status_run = _run([exe, "status"], timeout, runner)
    _payload, status_ok, _code = _envelope(status_run)
    cli["status_ok"] = bool(status_ok)
    # Require agent-desktop means the pinned agent-desktop:
    # a different version is a different substrate contract.
    cli["version_ok"] = bool(
        cli["version"] == PINNED_VERSION and status_ok)
    if not cli["version_ok"]:
        if cli["version"] and \
                cli["version"] != PINNED_VERSION:
            cli["snapshot_code"] = "VERSION_MISMATCH"
        elif status_ok and not cli["version"]:
            cli["snapshot_code"] = "VERSION_UNREADABLE"
        elif not status_ok:
            cli["snapshot_code"] = "STATUS_FAILED"
        return cli

    # Snapshot targets: (kind, value) in proven-lane order.
    if window_id:
        targets = [("window", str(window_id))]
    elif app:
        targets = [("app", str(app))]
    else:
        payload, ok, code = _envelope(_run(
            [exe, "list-windows"], timeout, runner))
        if not ok:
            cli["snapshot_code"] = code or "LIST_WINDOWS_FAILED"
            targets = []
        else:
            candidates, seen = _window_candidates(
                payload.get("data"))
            cli["windows_seen"] = seen
            targets = [("window", wid) for wid in candidates]
            if not targets:
                cli["snapshot_code"] = "WINDOW_NOT_FOUND"

    observed_refs = []
    for kind, value in targets:
        if cli["ref_read_ok"]:
            break
        cli["windows_tried"] += 1
        flag = "--window-id" if kind == "window" else "--app"
        payload, ok, code = _envelope(_run(
            [exe, "snapshot", "-i", "--compact", flag, value],
            timeout, runner))
        if not ok:
            # An ambiguous/empty/vanished window is an honest
            # refusal of that target, not of the substrate:
            # record it and try the next accessible window.
            if not cli["snapshot_ok"]:
                cli["snapshot_code"] = code
            if code == "AMBIGUOUS_TARGET":
                cli["ambiguous_refused"] = True
            continue
        data = payload.get("data")
        cli["snapshot_complete"] = (
            data["complete"] if isinstance(data, dict)
            and isinstance(data.get("complete"), bool)
            else None)
        refs, identities, truncated = extract_refs(
            data, "agent-desktop")
        valid, ref_code = validate_snapshot_refs(refs)
        if not valid or truncated:
            if not cli["snapshot_ok"]:
                cli["ref_count"] = len(refs)
                cli["snapshot_code"] = (
                    ref_code or "SNAPSHOT_TRUNCATED")
            cli["ambiguous_refused"] = bool(
                cli["ambiguous_refused"]
                or _ambiguous_fence_ok(refs, "agent-desktop"))
            if ref_code in ("AMBIGUOUS_TARGET", "STALE_REF",
                            "INVALID_REF", "TOO_MANY_REFS"):
                # Corrupt refs are the substrate's fault, not
                # this window's: do not window-shop to a green.
                observed_refs = refs
                break
            # NO_REFS on this surface (e.g. a shell window):
            # another accessible window may carry the drill.
            continue
        cli["snapshot_ok"] = True
        cli["snapshot_code"] = ""
        cli["ref_count"] = len(refs)
        observed_refs = refs
        cli["ambiguous_refused"] = bool(
            cli["ambiguous_refused"]
            or _ambiguous_fence_ok(refs, "agent-desktop"))
        for target in _drill_order(refs, identities):
            if cli["drill_attempts"] >= MAX_DRILL_ATTEMPTS:
                break
            cli["drill_attempts"] += 1
            _p, read_ok, read_code = _envelope(_run(
                [exe, "snapshot", "-i", "--compact",
                 "--root", target], timeout, runner))
            cli["ref_read_code"] = read_code
            if read_ok:
                cli["ref_read_ok"] = True
                cli["ref_read_code"] = ""
                break
            if read_code == "AMBIGUOUS_TARGET":
                cli["ambiguous_refused"] = True
            if read_code not in _DRILL_RETRY_CODES:
                # Broken drill lane (timeout, non-JSON, ...):
                # more refs would only repeat the failure.
                break
        # A snapshot whose every drill was honestly refused
        # (twins / just-changed UI) falls through to the next
        # window; ref_read_code keeps the last refusal.

    _p, stale_ok, stale_code = _envelope(_run(
        [exe, "snapshot", "-i", "--compact", "--root",
         _stale_probe_ref(observed_refs)], timeout, runner))
    cli["stale_code"] = stale_code
    _p, bare_ok, bare_code = _envelope(_run(
        [exe, "snapshot", "-i", "--compact", "--root", "@e8"],
        timeout, runner))
    cli["bare_code"] = bare_code
    cli["bare_ref_refused"] = bool(
        not bare_ok and bare_code in _BARE_REFUSAL_CODES)
    # Folded so the executor_core verdict (stale_refused)
    # also proves the bare-ref fence; each code is reported
    # separately above for diagnosis.
    cli["stale_refused"] = bool(
        not stale_ok
        and stale_code in _STALE_REFUSAL_CODES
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


def _agent_desktop_lane(platform, binary=None, runner=None,
                        timeout=15):
    """Proven client lane: pinned agent-desktop through
    friday.human.agent_desktop (version/status/list-windows/
    snapshot of an accessible window).  Counts only.

    ``ok`` requires the whole lane: pinned version, status,
    an accessible window and a snapshot that actually yields
    elements -- status alone is not a substrate proof.  When
    a trial ``runner`` is injected (fakes), the lane runs
    through it on the same discovered binary, so the drill
    and the client can never disagree about which binary or
    envelope shape was trialled; with no binary it invokes
    nothing."""
    if platform != "win32":
        return {"ok": False, "error": "not_windows"}
    try:
        from friday.human.agent_desktop import (
            AgentDesktopClient, snapshot_elements)
        if runner is not None and not binary:
            return {"ok": False, "binary": "",
                    "error": "not_discovered"}
        client_runner = None
        if runner is not None:
            def client_runner(argv, stdin_text=None):
                proc = runner(
                    list(argv), shell=False,
                    capture_output=True, text=True,
                    errors="replace", timeout=timeout)
                return (getattr(proc, "returncode", None),
                        getattr(proc, "stdout", "") or "",
                        getattr(proc, "stderr", "") or "")
        client = AgentDesktopClient(
            binary=binary, runner=client_runner,
            timeout_s=timeout)
        ad = {"binary": Path(str(client.binary)).name
              if client.binary else "",
              "snapshot_elements": 0}
        if not client.available:
            ad["ok"] = False
            return ad
        ad["version"] = client.version()
        client.ensure_pinned()
        ad["status_ok"] = client.status() is not None
        windows = client.list_windows()
        ad["windows"] = len(windows)
        candidates, seen = _window_candidates(windows)
        ad["accessible_windows"] = seen
        for window_id in candidates:
            try:
                snap = client.snapshot(window_id=window_id)
            except Exception as exc:  # noqa: BLE001
                # A vanished/ambiguous window refuses that
                # target, not the substrate: try the next
                # accessible window, keep the last code.
                ad["snapshot_error"] = str(
                    getattr(exc, "code", "")
                    or type(exc).__name__)[:64]
                continue
            rows, truncated = snapshot_elements(snap)
            ad["snapshot_elements"] = len(rows)
            ad["snapshot_truncated"] = truncated
            if rows:
                break
        ad["ok"] = bool(ad["status_ok"] and candidates
                        and ad["snapshot_elements"] > 0)
        return ad
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}


def _safe_code(value) -> str:
    """A report-safe failure code suffix, or ``""``.

    Snapshot/ref/error codes are already typed tokens in
    the lanes; anything else (free text, paths, titles)
    never reaches the report through a reason string."""
    if isinstance(value, str) and re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]{0,63}", value):
        return ":" + value
    return ""


def _failure_reasons(result, platform, require_cli=False,
                     require_ad=False, cli_choice="auto"):
    """Named lanes that failed, derived from the observation.

    Run50's probe printed ``substrate_status=windows_failed``
    and ``trial_ok=false`` beside a nested desktop-evidence
    ``verdict.ok=true`` with nothing naming which lane
    failed -- truthful exit, unreadable report.  Reasons are
    derived here from the same strict fields the verdict
    judges: non-empty exactly when the trial is not ok
    (enforced by the caller), codes only, no titles/paths.
    A CLI absent without a requirement is a limitation of
    an otherwise-ok builtin trial, not a failure reason."""
    if platform != "win32":
        return ["not_windows"]
    reasons = []
    if result.get("plan_ok") is not True:
        reasons.append("plan_invalid")
    if result.get("verdict_ok") is not True:
        reasons.append("desktop_snapshot_unconfirmed"
                       + _safe_code(
                           result.get("desktop_error")))
    substrate = result.get("substrate")
    substrate = substrate if isinstance(substrate, dict) \
        else {}
    for name in ("uiautomation", "pywinauto"):
        lane = substrate.get(name)
        if not isinstance(lane, dict) \
                or lane.get("imported") is not True:
            reasons.append(f"{name}_import_failed")
    children = result.get("desktop_children")
    if isinstance(children, bool) \
            or not isinstance(children, int) or children < 0:
        if "desktop_error" not in result:
            reasons.append("desktop_children_unobserved")
    elif children > 10000:  # executor_core MAX_SNAPSHOT_REFS
        reasons.append("desktop_children_out_of_range")
    cli = result.get("cli")
    cli = cli if isinstance(cli, dict) else {}
    if cli_choice == "none":
        if require_cli or require_ad:
            reasons.append("cli_disabled_but_required")
    elif cli.get("discovered") is not True:
        if require_cli or require_ad:
            name = cli.get("name")
            name = name.replace("-", "_") if isinstance(
                name, str) and re.fullmatch(
                r"[a-z][a-z0-9-]{0,63}", name) else "cli"
            reasons.append(f"{name}_not_discovered")
    elif result.get("cli_ok") is not True:
        if cli.get("version_ok") is not True:
            reasons.append("cli_version_failed" + _safe_code(
                cli.get("snapshot_code")))
        if cli.get("snapshot_ok") is not True:
            reasons.append("cli_snapshot_failed" + _safe_code(
                cli.get("snapshot_code")))
        if cli.get("ref_read_ok") is not True:
            reasons.append("cli_ref_read_failed" + _safe_code(
                cli.get("ref_read_code")
                or cli.get("snapshot_code")))
        if cli.get("stale_refused") is not True:
            reasons.append(
                "cli_stale_refusal_failed" + _safe_code(
                    cli.get("stale_code")
                    or cli.get("bare_code")))
        if cli.get("ambiguous_refused") is not True:
            reasons.append("cli_ambiguous_fence_failed")
    if require_ad:
        lane = result.get("agent_desktop")
        lane = lane if isinstance(lane, dict) else {}
        if lane.get("ok") is not True:
            reasons.append(
                "agent_desktop_client_failed" + _safe_code(
                    lane.get("snapshot_error")
                    or lane.get("error")))
    return reasons


def build_result(platform, runner=None, which=None,
                 cli_choice="auto", app="", window_id="",
                 pid=None, timeout=15, require_cli=False,
                 environ=None):
    """Full trial observation + derived verdict fields."""
    from friday.human.executor_core import (
        EvidenceVerdict, validate_plan)
    from friday.human.routines import RoutineStep
    runner_injected = runner is not None
    runner = runner or _bounded_runner
    env = os.environ if environ is None else environ
    require_ad = env.get(
        "JARVIS_REQUIRE_AGENT_DESKTOP") == "1"
    result = _builtin_lane(platform)
    result["platform"] = platform
    result["require_agent_desktop"] = bool(require_ad)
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
    found = {}
    if platform == "win32":
        found = discover(which=which, environ=environ)
        if not found.get("agent-desktop") and (
                which is None
                or env.get("JARVIS_AGENT_DESKTOP_BIN")):
            # The client lane also discovers the vendored /
            # JARVIS_AGENT_DESKTOP_BIN binary; the drill must
            # trial that same binary, not report it absent.
            # (Skipped under an injected ``which`` with no
            # explicit BIN, so fakes stay hermetic.)
            try:
                from friday.human.agent_desktop import (
                    find_binary)
                exe = find_binary(env=env)
            except Exception:  # noqa: BLE001
                exe = None
            if exe:
                found["agent-desktop"] = exe
        result["cli_discovery"] = {
            name: bool(path) for name, path in found.items()}
    if platform == "win32" and cli_choice != "none":
        chosen = None
        if require_ad and cli_choice in (
                "auto", "agent-desktop"):
            # Required means agent-desktop specifically: a
            # Cua/builtin green can never substitute for it.
            chosen = "agent-desktop"
        elif cli_choice in _ENV_OVERRIDES:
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
    result["agent_desktop"] = _agent_desktop_lane(
        platform, binary=found.get("agent-desktop"),
        runner=runner if runner_injected else None,
        timeout=timeout)
    ok = assess(result, platform,
                require_cli=require_cli or require_ad)
    if require_ad and platform == "win32":
        cli = result.get("cli") or {}
        if cli.get("name") != "agent-desktop" \
                or not result.get("cli_ok") \
                or not bool((result.get("agent_desktop")
                             or {}).get("ok")):
            ok = False
            result["substrate_status"] = "windows_failed"
    if platform == "win32" and cli_choice == "none":
        result["cli_status"] = "disabled"
        if require_cli or require_ad:
            result["substrate_status"] = "windows_failed"
            ok = False
    # Report coherence (run50): the nested evidence verdict
    # judges only the desktop snapshot, so it is named for
    # that scope -- never a bare ``verdict.ok`` beside a
    # failed trial -- and the overall fields agree with
    # each other: ok == trial_ok, failure_reasons non-empty
    # exactly when not ok, limitations naming what an ok
    # trial did not prove.
    reasons = _failure_reasons(
        result, platform, require_cli=require_cli,
        require_ad=require_ad, cli_choice=cli_choice)
    if reasons:
        ok = False
        if platform == "win32":
            result["substrate_status"] = "windows_failed"
    elif not ok:
        reasons = ["substrate_trial_failed"]
    result["trial_ok"] = bool(ok)
    result["ok"] = bool(ok)
    result["failure_reasons"] = reasons
    limitations = []
    if ok and result.get("cli_status") == "unavailable":
        limitations.append("cli_unavailable_builtin_lane_only")
    if ok and result.get("cli_status") == "disabled":
        limitations.append("cli_disabled_builtin_lane_only")
    cli = result.get("cli") or {}
    if ok and isinstance(cli, dict) \
            and cli.get("snapshot_complete") is False:
        limitations.append("snapshot_incomplete")
    result["limitations"] = limitations
    result["desktop_verdict_ok"] = result.pop("verdict_ok")
    result["desktop_verdict"] = result.pop("verdict")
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
