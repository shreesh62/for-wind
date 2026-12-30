"""Bounded subprocess execution for production helper lanes.

One semantics for every short-lived helper child (agent-desktop,
vendor escalation CLIs, PowerShell probes, schtasks/tasklist,
ffmpeg/ffprobe, ability version probes, import-health checks):
the final output a caller judges must be produced without the
child being able to balloon daemon RAM, inherit JARVIS provider
keys, be planted in the daemon's working directory, or hold the
caller hostage after it has already exited.

Defects this closes (prod3-d, reproduced with real children):
``subprocess.run(capture_output=True)`` buffered unbounded
output before any caller cap was checked (20MB envelope, 20MB
CLI answer, 10MB ffmpeg stderr all landed in RAM first); every
helper inherited the full daemon environment, provider keys
included; a bare ``powershell.exe``/``tasklist``/``claude``
name resolves through the current directory first on Windows,
so a planted binary in a user-writable cwd ran instead; and a
child that exited after spawning a helper holding its stdout
pipe read as a timeout (agent-desktop) or lost its completed
answer entirely (escalation CLI), because communicate() waits
for pipe EOF, not for the child's own exit.

Semantics:
- argv list only, never a shell. A bare program name resolves
  to an absolute path from absolute PATH entries only (cwd and
  relative PATH entries are skipped, never searched); known
  Windows system tools prefer System32. A program path with a
  separator is made absolute as named (explicit configuration).
- Environment is an allowlist by default (same containment as
  the terminal runner / repair sandbox): provider keys, tokens
  and loader variables never reach a helper. Callers that need
  a specific extra variable name it in ``extra_keep``; an
  explicit ``env`` dict is passed through as the caller's own
  already-scrubbed environment.
- Stdout/stderr stream through capped readers: at most the
  caller's cap is kept (head, or tail for ffmpeg-style error
  logs), the rest is counted and discarded, so RAM is bounded
  however much the child spews. ``overflow_kill_chars`` kills
  the tree once a stream passes it, for lanes where output
  past the cap is itself the failure verdict.
- Timeout, kill-switch and overflow kills reap the whole
  process tree/group (friday.process_kill), including helpers
  that outlive a dead leader while holding the pipes.
- A child that exits cleanly is judged on its exit and the
  output already captured: readers get a short EOF grace, and
  a helper still holding a pipe after that sets ``pipe_open``
  instead of turning a completed command into a timeout. The
  helper is not killed on the success path (it may be an app
  the command legitimately launched).
"""
from __future__ import annotations

import collections
import logging
import math
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence

log = logging.getLogger(__name__)

# Allowlist, not denylist: anything not named here (provider
# keys, tokens, cloud credentials, loader/pager/node vars)
# stays in the daemon. HOME/APPDATA stay so signed-in vendor
# CLIs and agent-desktop find their own config; that is their
# credential store, not JARVIS's environment.
_ENV_KEEP = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR",
    "COMSPEC", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
    "TEMP", "TMP", "TMPDIR", "LANG", "TZ", "TERM", "SHELL",
    "USER", "USERNAME", "HOSTNAME", "OS",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL",
    "PROCESSOR_REVISION",
})

# Windows system tools live in System32 (PowerShell in its
# subfolder); a same-named binary earlier on PATH or in cwd
# is not the system tool these lanes mean.
_WINDOWS_SYSTEM_TOOLS = {
    "powershell.exe": ("System32", "WindowsPowerShell", "v1.0",
                       "powershell.exe"),
    "tasklist.exe": ("System32", "tasklist.exe"),
    "schtasks.exe": ("System32", "schtasks.exe"),
    "taskkill.exe": ("System32", "taskkill.exe"),
}


# Code-loading variables: naming one in extra_keep must not
# resurrect it (prod4-d: the installer build kept PYTHONPATH
# from the operator env into pip/PyInstaller, i.e. arbitrary
# sitecustomize code in the release build). A lane that
# genuinely needs one sets an explicit override value it
# chose, never the inherited one.
_CODE_LOADING_VARS = frozenset({
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
    "PYTHONBREAKPOINT", "NODE_OPTIONS", "RUBYOPT",
    "RUBYLIB", "PERL5OPT", "PERL5LIB", "JAVA_TOOL_OPTIONS",
    "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "OPENSSL_CONF",
    "SSLKEYLOGFILE", "GCONV_PATH", "HOSTALIASES",
    "BASH_ENV", "ENV", "ZDOTDIR", "PROMPT_COMMAND",
})


def _code_loading_var(upper: str) -> bool:
    return upper in _CODE_LOADING_VARS or upper.startswith(
        ("LD_", "DYLD_", "_RLD", "LDR_"))


# Only real executable extensions may ride PATHEXT into a
# child or the resolver (prod4-d): .PY/.JS/.VBS/.PS1 entries
# turn a bare name into script execution via association.
_PATHEXT_ALLOWED = (".COM", ".EXE", ".BAT", ".CMD")


def _sanitised_path(value: str) -> str:
    """PATH with only absolute entries, order preserved.

    The resolver already searches absolute entries only, but
    the child inherited the raw PATH (prod4-d): a relative
    or empty entry (cwd on Windows) let anything the child
    itself spawned by bare name resolve to a planted binary
    in the daemon's cwd."""
    seen = set()
    entries = []
    for entry in value.split(os.pathsep):
        cleaned = entry.strip().strip('"')
        if not cleaned or not _is_absolute_path(cleaned):
            continue
        marker = cleaned.lower() if os.name == "nt" else cleaned
        if marker in seen:
            continue
        seen.add(marker)
        entries.append(cleaned)
    return os.pathsep.join(entries) if entries else os.defpath


def scrubbed_env(source=None, extra_keep: Iterable[str] = (),
                 overrides: Optional[Dict[str, str]] = None
                 ) -> Dict[str, str]:
    """Allowlisted child environment from ``source`` (os.environ).

    Key matching is case-insensitive (Windows env names are),
    original spelling is preserved, LC_* locale vars pass, and
    ``extra_keep`` names specific additional variables a lane
    genuinely needs (build tools, fontconfig) -- except
    code-loading variables, which extra_keep cannot
    resurrect. PATH is reduced to absolute entries and
    PATHEXT to executable extensions. Overrides win.
    """
    src = os.environ if source is None else source
    keep = _ENV_KEEP | {str(k).upper() for k in extra_keep or ()}
    env: Dict[str, str] = {}
    for key, value in dict(src).items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        upper = key.upper()
        if _code_loading_var(upper):
            continue
        if upper in keep or upper.startswith("LC_"):
            env[key] = value
    for key in list(env):
        if key.upper() == "PATH":
            env[key] = _sanitised_path(env[key])
        elif key.upper() == "PATHEXT":
            exts = [e.upper() for e in env[key].split(";")
                    if e.strip().upper() in _PATHEXT_ALLOWED]
            env[key] = ";".join(
                dict.fromkeys(exts)) or ";".join(_PATHEXT_ALLOWED)
    if not any(k.upper() == "PATH" for k in env):
        env["PATH"] = os.defpath
    if overrides:
        env.update({str(k): str(v) for k, v in overrides.items()})
    return env


def _is_absolute_path(path: str) -> bool:
    if os.path.isabs(path):
        return True
    # Windows drive/UNC spellings are absolute even when this
    # code is judged on POSIX (build-tool resolution tests).
    return bool(len(path) >= 3 and path[1] == ":"
                and path[2] in "\\/") or path.startswith("\\\\")


# GUI session locators a launched browser/app needs to reach
# the user's desktop (same set SystemActions._spawn keeps).
# Paths/addresses, not credentials; everything else stays
# allowlisted out. Long-lived GUI launches pass these as
# extra_keep so scrubbing keys does not strand the app
# without a display.
GUI_ENV_KEEP = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
                "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                "XDG_CONFIG_HOME", "XDG_DATA_HOME")


def is_absolute_executable_path(path) -> bool:
    """True for an absolute program path spelling.

    Long-lived launches (Chrome) build argv elsewhere; a bare
    or relative argv[0] would resolve through cwd first on
    Windows, so callers refuse it instead of spawning it.
    """
    return isinstance(path, str) and bool(path.strip()) \
        and "\x00" not in path and _is_absolute_path(path.strip())


def resolve_executable(name, env=None) -> Optional[str]:
    """Absolute path for a bare program name, or None.

    Searches absolute PATH entries only: the current directory
    and relative PATH entries resolve against whatever cwd the
    daemon happens to have, which is exactly where a planted
    ``powershell.exe``/``claude.exe`` would sit. On Windows the
    system-tool locations win over PATH, and PATHEXT spellings
    are tried in order. A name carrying a directory separator
    is explicit configuration: made absolute as named when it
    is a file, never searched.
    """
    if not isinstance(name, str) or not name.strip() \
            or "\x00" in name:
        return None
    name = name.strip()
    if "/" in name or "\\" in name:
        candidate = name if _is_absolute_path(name) \
            else os.path.abspath(name)
        return candidate if os.path.isfile(candidate) else None
    src = os.environ if env is None else env
    if os.name == "nt":
        system_root = ""
        for key, value in dict(src).items():
            if isinstance(key, str) and key.upper() in (
                    "SYSTEMROOT", "WINDIR") \
                    and isinstance(value, str) and value:
                system_root = value
                break
        rel = _WINDOWS_SYSTEM_TOOLS.get(name.lower())
        if rel and system_root:
            candidate = os.path.join(system_root, *rel)
            if os.path.isfile(candidate):
                return candidate
    path_value = ""
    pathext_value = ""
    for key, value in dict(src).items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if key.upper() == "PATH":
            path_value = value
        elif key.upper() == "PATHEXT":
            pathext_value = value
    if not path_value:
        path_value = os.defpath
    if os.name == "nt":
        exts = [e for e in (pathext_value
                            or ".COM;.EXE;.BAT;.CMD").split(";")
                if e.strip().upper() in _PATHEXT_ALLOWED]
        if not exts:
            exts = list(_PATHEXT_ALLOWED)
        # Direct spelling first only when it already carries
        # a PATHEXT extension (shutil.which semantics).
        suffix = os.path.splitext(name)[1].upper()
        spellings = [name] + [name + e for e in exts]
        if suffix not in {e.upper() for e in exts}:
            spellings.append(spellings.pop(0))
    else:
        spellings = [name]
    try:
        cwd = os.path.normcase(os.path.realpath(os.getcwd()))
    except OSError:
        cwd = ""
    for entry in path_value.split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry or not _is_absolute_path(entry):
            continue
        # An absolute PATH entry that IS the cwd (or a symlink
        # to it) is still the cwd: a planted binary there must
        # not win just because PATH spells the directory out.
        if cwd and os.path.normcase(
                os.path.realpath(entry)) == cwd:
            continue
        for spelling in spellings:
            candidate = os.path.join(entry, spelling)
            if os.path.isfile(candidate) and (
                    os.name == "nt" or os.access(candidate, os.X_OK)):
                return candidate
    return None


@dataclass(frozen=True)
class BoundedResult:
    """Final output of a bounded child, judged honestly.

    ``returncode`` is None only when the child could not be
    proven dead after a kill. ``overflow`` means a stream
    produced more than the kept cap (kept text is the head, or
    tail where requested); totals count everything produced
    before any kill. ``pipe_open`` means the child exited but
    a helper still holds a pipe past the EOF grace, so output
    after the child's exit may be missing.
    """
    returncode: Optional[int]
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    killed: bool = False
    overflow: bool = False
    overflow_killed: bool = False
    kill_failed: bool = False
    tree_unproven: bool = False
    pipe_open: bool = False
    stdout_total: int = 0
    stderr_total: int = 0
    elapsed_s: float = 0.0


def _clean_cap(value, default: int) -> int:
    if isinstance(value, bool) or not isinstance(
            value, (int, float)) or not math.isfinite(float(value)):
        return default
    return max(0, min(64_000_000, int(value)))


def run_bounded(argv: Sequence[str], *,
                input_text: Optional[str] = None,
                timeout_s: float = 30.0,
                max_stdout_chars: int = 1_000_000,
                max_stderr_chars: int = 262_144,
                stderr_tail: bool = False,
                overflow_kill_chars: Optional[int] = None,
                env: Optional[Dict[str, str]] = None,
                extra_env_keep: Iterable[str] = (),
                cwd: Optional[str] = None,
                kill_fn: Optional[Callable[[], bool]] = None,
                eof_grace_s: float = 0.3) -> BoundedResult:
    """Run ``argv`` bounded; raise OSError only on spawn failure.

    Timeout/kill/overflow are result fields, not exceptions,
    so callers map them onto their own final verdicts.
    """
    if isinstance(argv, (str, bytes)) or not argv:
        raise ValueError("argv must be a non-empty sequence")
    argv = [str(a) for a in argv]
    if any("\x00" in a for a in argv):
        raise ValueError("argv contains NUL")
    timeout = float(timeout_s) if isinstance(
        timeout_s, (int, float)) and not isinstance(
        timeout_s, bool) and math.isfinite(float(timeout_s)) \
        and float(timeout_s) > 0 else 30.0
    timeout = min(timeout, 3600.0)
    out_cap = _clean_cap(max_stdout_chars, 1_000_000)
    err_cap = _clean_cap(max_stderr_chars, 262_144)
    kill_at = None
    if overflow_kill_chars is not None:
        kill_at = _clean_cap(overflow_kill_chars, 0) or None
    grace = float(eof_grace_s) if isinstance(
        eof_grace_s, (int, float)) and not isinstance(
        eof_grace_s, bool) and math.isfinite(float(eof_grace_s)) \
        else 0.3
    grace = max(0.0, min(5.0, grace))

    program = resolve_executable(argv[0], env=env)
    if program is None:
        raise FileNotFoundError(
            f"executable not found on absolute PATH: {argv[0]}")
    child_env = dict(env) if env is not None else scrubbed_env(
        extra_keep=extra_env_keep)
    kwargs: Dict[str, object] = dict(
        cwd=cwd, env=child_env,
        stdin=subprocess.PIPE if input_text is not None
        else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        shell=False)
    if os.name == "nt":
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    started = time.monotonic()
    proc = subprocess.Popen([program, *argv[1:]], **kwargs)
    # Session leader pid == pgid on POSIX; captured now so a
    # tree kill still reaches helpers after the leader dies.
    pgid = proc.pid if os.name != "nt" else None

    # deque: tail mode pops from the left per chunk, and a
    # child trickling small writes made list.pop(0) quadratic
    # in kept chunks (prod4-d).
    buffers = {"out": collections.deque(),
               "err": collections.deque()}
    kept = {"out": 0, "err": 0}
    totals = {"out": 0, "err": 0}
    caps = {"out": out_cap, "err": err_cap}
    tails = {"out": False, "err": bool(stderr_tail)}
    lock = threading.Lock()

    def _store(key, chunk):
        if not chunk:
            return
        with lock:
            totals[key] += len(chunk)
            cap = caps[key]
            if cap == 0:
                return
            if tails[key]:
                buffers[key].append(chunk)
                kept[key] += len(chunk)
                while kept[key] > cap and buffers[key]:
                    excess = kept[key] - cap
                    first = buffers[key][0]
                    if len(first) <= excess:
                        buffers[key].popleft()
                        kept[key] -= len(first)
                    else:
                        buffers[key][0] = first[excess:]
                        kept[key] -= excess
            elif kept[key] < cap:
                take = chunk[:cap - kept[key]]
                buffers[key].append(take)
                kept[key] += len(take)

    def reader(stream, key):
        # read1, not read(n): a text pipe read(n) waits to
        # fill n bytes or EOF, so a small completed answer
        # behind a pipe-holding helper never surfaced.
        import codecs
        decoder = codecs.getincrementaldecoder("utf-8")(
            errors="replace")
        raw = getattr(stream, "buffer", stream)
        try:
            while True:
                data = raw.read1(65536) \
                    if hasattr(raw, "read1") else raw.read(65536)
                if not data:
                    _store(key, decoder.decode(b"", final=True))
                    break
                _store(key, decoder.decode(data)
                       if isinstance(data, (bytes, bytearray))
                       else data)
        except Exception as exc:  # pipe torn down on kill
            log.debug("bounded subprocess %s reader ended: %s",
                      key, type(exc).__name__)

    threads = []
    for stream, key in ((proc.stdout, "out"), (proc.stderr, "err")):
        if stream is not None:
            t = threading.Thread(target=reader, args=(stream, key),
                                 daemon=True)
            t.start()
            threads.append(t)
    writer = None
    if input_text is not None and proc.stdin is not None:
        def _write():
            try:
                proc.stdin.write(input_text)
                proc.stdin.close()
            except Exception as exc:  # early exit / EPIPE
                log.debug("bounded subprocess stdin writer ended: %s",
                          type(exc).__name__)
        writer = threading.Thread(target=_write, daemon=True)
        writer.start()

    deadline = started + timeout
    timed_out = killed = overflow_killed = False
    while True:
        try:
            proc.wait(timeout=min(
                0.02, max(0.0, deadline - time.monotonic())))
            break
        except subprocess.TimeoutExpired:
            pass
        if kill_fn is not None:
            try:
                tripped = bool(kill_fn())
            except Exception as exc:  # unreadable = tripped
                log.debug("bounded subprocess kill probe failed: %s",
                          type(exc).__name__)
                tripped = True
            if tripped:
                killed = True
                break
        if kill_at is not None:
            with lock:
                over = totals["out"] > kill_at \
                    or totals["err"] > kill_at
            if over:
                overflow_killed = True
                break
        if time.monotonic() >= deadline:
            timed_out = True
            break

    kill_failed = False
    tree_unproven = False
    if timed_out or killed or overflow_killed:
        from friday.process_kill import hard_kill_tree
        outcome = hard_kill_tree(proc, pgid=pgid)
        # Death proof is the leader's exit; a helper holding
        # the pipes must not stretch the kill wait.
        wait_deadline = time.monotonic() + 5.0
        while proc.poll() is None \
                and time.monotonic() < wait_deadline:
            try:
                proc.wait(timeout=max(
                    0.0, wait_deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                outcome = hard_kill_tree(proc, pgid=pgid)
                break
        # kill_failed means the leader itself is not proven
        # dead; a failed tree step with a dead leader is
        # tree_unproven (helpers may survive), a distinct
        # honesty signal callers may surface.
        kill_failed = proc.poll() is None
        tree_unproven = not outcome.tree

    # EOF grace: normal children close pipes on exit and the
    # joins return at once; a helper holding a pipe gets the
    # grace, then the completed output is judged as-is.
    join_deadline = time.monotonic() + grace
    pipe_open = False
    for t in threads:
        t.join(timeout=max(0.0, join_deadline - time.monotonic()))
        pipe_open = pipe_open or t.is_alive()
    if writer is not None:
        writer.join(timeout=max(
            0.0, join_deadline - time.monotonic()))

    with lock:
        stdout = "".join(buffers["out"])
        stderr = "".join(buffers["err"])
        out_total, err_total = totals["out"], totals["err"]
    returncode = proc.returncode
    if isinstance(returncode, bool) or not isinstance(
            returncode, int):
        returncode = None
    return BoundedResult(
        returncode=returncode, stdout=stdout, stderr=stderr,
        timed_out=timed_out, killed=killed,
        overflow=out_total > out_cap or err_total > err_cap,
        overflow_killed=overflow_killed,
        kill_failed=kill_failed, tree_unproven=tree_unproven,
        pipe_open=pipe_open,
        stdout_total=out_total, stderr_total=err_total,
        elapsed_s=time.monotonic() - started)
