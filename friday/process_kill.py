"""Hard-kill a process tree on Windows and POSIX, honestly.

One semantics for every caller that must reap a child and its
helpers (terminal runner, repair test runner, escalation CLI):
the whole tree dies hard, or the outcome says exactly how far
the kill got.  ``signal.SIGKILL`` and ``os.killpg`` do not
exist on Windows, so they are only ever reached through
``getattr`` on a non-Windows branch; the Windows tree kill is
``taskkill /T /F`` and the direct fallback is ``proc.kill()``
(SIGKILL on POSIX, TerminateProcess on Windows -- the same
uncatchable hard kill either way, never ``send_signal``).

Final-output honesty (run32): a ``taskkill`` that exits
non-zero delivered nothing, so it falls back to the direct
kill instead of being read as success (escalation previously
reported "killed" while the CLI kept running).  Exit 128
("process not found") only counts when the child is provably
dead; a live child behind a 128 still gets the direct kill.
An already-dead child is never tree-killed by pid, because
the pid may already have been reused by someone else, and a
child sharing our own process group is never group-killed,
because that group includes us.

A helper that escaped into its own session (``setsid``)
survives a process-group kill while the outcome claimed
the tree was dead (run70 orphan probe).  On POSIX with
``/proc`` the descendant set is therefore enumerated
(ppid chain, start-time pinned against pid reuse) before
the group kill and each descendant is hard-killed
individually as well; a descendant that cannot be killed
makes the tree verdict honestly False.
"""
from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass
from typing import Tuple

from friday.exc_note import exc_note


@dataclass(frozen=True)
class KillOutcome:
    """How far a hard kill got.

    ``delivered``: a tree or direct hard kill was delivered,
    or the child was already dead.  ``tree``: the whole
    tree/group kill was delivered (or already dead), so no
    helper the child spawned can still be running on the
    strength of this kill.  ``errors`` names every failed
    step, in order, for the caller's final report.
    """

    delivered: bool
    tree: bool
    errors: Tuple[str, ...] = ()


def _poll(proc):
    """(returncode or None, error note or None); never raises."""
    try:
        return proc.poll(), None
    except Exception as exc:  # noqa: BLE001 - typed, not hidden
        return None, "poll: " + exc_note(exc)


def hard_kill_tree(proc, *, timeout: float = 10.0,
                   pgid=None) -> KillOutcome:
    """Hard-kill ``proc`` and its tree; never raises.

    ``proc`` is a ``subprocess.Popen`` (or anything with
    ``pid``/``poll``/``kill``); a malformed object is a typed
    failure outcome, not an exception escaping a kill path.

    ``pgid`` is the process group captured at spawn (POSIX
    session leader pid). A leader that already exited can
    leave helpers in its group holding pipes and doing work;
    claiming ``tree=True`` from the leader's death alone
    orphaned them (prod3-d escalation CLI). With a captured
    pgid the group is killed even when the leader is dead;
    without one the legacy already-dead verdict stands, since
    an uncaptured group cannot be identified safely.
    """
    errors = []
    returncode, poll_error = _poll(proc)
    if returncode is not None:
        if pgid is not None and os.name != "nt":
            group_error = _kill_group_step(pgid)
            if group_error is None:
                return KillOutcome(delivered=True, tree=True)
            return KillOutcome(
                delivered=True, tree=False,
                errors=(group_error,))
        return KillOutcome(delivered=True, tree=True)
    if poll_error:
        errors.append(poll_error)

    pid = getattr(proc, "pid", None)
    if isinstance(pid, bool) or not isinstance(pid, int) \
            or pid <= 0:
        errors.append(f"unusable pid {pid!r}")
        pid = None
    elif pid == os.getpid():
        # Killing ourselves is never the caller's intent.
        return KillOutcome(
            delivered=False, tree=False,
            errors=tuple(errors + ["refusing to kill own pid"]))

    if pid is not None:
        tree_error = _kill_tree_step(pid, proc, timeout)
        if tree_error is None:
            return KillOutcome(delivered=True, tree=True)
        errors.append(tree_error)
        # The tree step may have raced a natural exit.
        returncode, _ = _poll(proc)
        if returncode is not None:
            return KillOutcome(delivered=True, tree=True,
                               errors=tuple(errors))

    try:
        proc.kill()
    except Exception as exc:  # noqa: BLE001
        errors.append("proc.kill: " + exc_note(exc))
        returncode, poll_error = _poll(proc)
        if returncode is not None:
            return KillOutcome(delivered=True, tree=True,
                               errors=tuple(errors))
        if poll_error:
            errors.append(poll_error)
        return KillOutcome(delivered=False, tree=False,
                           errors=tuple(errors))
    return KillOutcome(delivered=True, tree=False,
                       errors=tuple(errors))


def _kill_group_step(pgid):
    """Kill a captured POSIX process group. None = delivered
    (or group already gone), else a note. Own group refused."""
    if isinstance(pgid, bool) or not isinstance(pgid, int) \
            or pgid <= 1:
        return f"unusable process group {pgid!r}"
    getpgrp = getattr(os, "getpgrp", None)
    if getpgrp is None:
        return "getpgrp: unavailable on this platform"
    try:
        if pgid == getpgrp():
            return "refusing to kill own process group"
    except Exception as exc:  # noqa: BLE001 - fail closed
        return "getpgrp: " + exc_note(exc)
    killpg = getattr(os, "killpg", None)
    sigkill = getattr(signal, "SIGKILL", None)
    if killpg is None or sigkill is None:
        return "no process-group kill on this platform"
    try:
        killpg(pgid, sigkill)
    except ProcessLookupError:
        return None  # group already gone: nothing survives
    except Exception as exc:  # noqa: BLE001
        return "killpg: " + exc_note(exc)
    return None


def _proc_stat(pid):
    """(ppid, starttime) from /proc, or None."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8",
                  errors="replace") as fh:
            text = fh.read()
        # comm may contain spaces/parens; fields after the
        # final ')' start at field 3 (state).
        rest = text[text.rindex(")") + 2:].split()
        return int(rest[1]), int(rest[19])
    except Exception:  # noqa: BLE001 - unreadable = unknown
        return None


def _descendants(root_pid, *, cap=512):
    """[(pid, starttime)] deepest-first via /proc ppid
    chain, or [] where /proc is unavailable.  Bounded."""
    try:
        entries = os.listdir("/proc")
    except Exception:  # noqa: BLE001
        return []
    children = {}
    starts = {}
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        stat = _proc_stat(pid)
        if stat is None:
            continue
        ppid, starttime = stat
        starts[pid] = starttime
        children.setdefault(ppid, []).append(pid)
    found = []
    stack = [(root_pid, 0)]
    seen = {root_pid, os.getpid()}
    while stack and len(found) < cap:
        parent, depth = stack.pop()
        for pid in children.get(parent, []):
            if pid in seen or pid <= 1:
                continue
            seen.add(pid)
            found.append((pid, starts[pid], depth + 1))
            stack.append((pid, depth + 1))
    found.sort(key=lambda item: -item[2])
    return [(pid, start) for pid, start, _d in found]


def _kill_tree_step(pid: int, proc, timeout: float):
    """Tree/group kill only.  None = delivered, else a note."""
    if os.name == "nt":
        # System32 taskkill by absolute path: a bare name
        # resolves through cwd first on Windows, and its
        # output is never read, so it is never buffered.
        from friday.bounded_subprocess import (
            resolve_executable, scrubbed_env)
        taskkill = resolve_executable("taskkill.exe")
        if not taskkill:
            # Never a bare "taskkill": that resolves through
            # cwd first on Windows, so the kill lane itself
            # would run a planted binary. The caller falls
            # back to the direct proc.kill() instead.
            return "taskkill: not found on absolute PATH"
        try:
            wait = float(timeout)
        except (TypeError, ValueError, OverflowError):
            wait = 10.0
        if isinstance(timeout, bool) or wait != wait \
                or wait in (float("inf"), float("-inf")) \
                or wait <= 0:
            wait = 10.0
        try:
            done = subprocess.run(
                [taskkill, "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # No provider keys into the kill helper either.
                env=scrubbed_env(),
                timeout=min(wait, 60.0))
        except Exception as exc:  # noqa: BLE001 - missing/hung
            return "taskkill: " + exc_note(exc)
        if done.returncode == 0:
            return None
        if done.returncode == 128:
            # "Not found" is only proof when the child is
            # provably dead; otherwise fall through to the
            # direct kill rather than claim a tree kill.
            returncode, _ = _poll(proc)
            if returncode is not None:
                return None
        return f"taskkill exit {done.returncode}"

    # Guard before capability: identifying the target group
    # and proving it is not our own comes first, so the
    # refusal reason is the safety reason even on a platform
    # missing killpg/SIGKILL (Windows has neither; a POSIX
    # leg reached there must still fail closed on the guard,
    # never report a generic capability note that hides an
    # own-group target).  A missing getpgrp is likewise
    # fail-closed: without it we cannot prove the group is
    # not ours, so group kill is refused, not skipped past.
    getpgid = getattr(os, "getpgid", None)
    killpg = getattr(os, "killpg", None)
    if getpgid is None:
        # The target group cannot even be identified, so no
        # group kill is possible and the generic capability
        # note hides nothing.  A missing killpg is NOT
        # checked here: run35 proved that returning the
        # capability note before the guard hides an
        # own-group target on Windows (no killpg/SIGKILL),
        # so the guard below runs first whenever the group
        # can be identified, and capability is judged only
        # after the guard passes.
        return "no process-group kill on this platform"
    try:
        pgid = getpgid(pid)
    except Exception as exc:  # noqa: BLE001
        if killpg is None:
            # Group unidentifiable and no group kill is
            # possible anyway: the capability note hides
            # no provable own-group target.
            return "no process-group kill on this platform"
        return "getpgid: " + exc_note(exc)
    if isinstance(pgid, bool) or not isinstance(pgid, int) \
            or pgid <= 1:
        if killpg is None:
            return "no process-group kill on this platform"
        return f"unusable process group {pgid!r}"
    getpgrp = getattr(os, "getpgrp", None)
    if getpgrp is None:
        return "getpgrp: unavailable on this platform"
    try:
        if pgid == getpgrp():
            return "refusing to kill own process group"
    except Exception as exc:  # noqa: BLE001 - fail closed:
        # if we cannot prove the target group is not our
        # own, refusing is the only safe outcome.
        return "getpgrp: " + exc_note(exc)
    sigkill = getattr(signal, "SIGKILL", None)
    if killpg is None or sigkill is None:
        return "no process-group kill on this platform"
    # Enumerate descendants BEFORE the group kill: once the
    # leader dies they reparent and the ppid chain is gone,
    # and a setsid escapee is not in the group at all.
    descendants = _descendants(pid)
    try:
        killpg(pgid, sigkill)
    except ProcessLookupError:
        returncode, _ = _poll(proc)
        if returncode is None:
            return "killpg: process group already gone"
    except Exception as exc:  # noqa: BLE001
        return "killpg: " + exc_note(exc)
    errors = []
    for dpid, starttime in descendants:
        current = _proc_stat(dpid)
        if current is None or current[1] != starttime:
            continue  # gone, or pid reused: not ours to kill
        try:
            os.kill(dpid, sigkill)
        except ProcessLookupError:
            continue
        except Exception as exc:  # noqa: BLE001
            errors.append(f"descendant {dpid}: "
                          + exc_note(exc))
    return "; ".join(errors) if errors else None
