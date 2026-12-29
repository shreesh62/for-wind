"""Audit timers17 holdouts: panel/shell polling discipline.

Pins: no overlapping in-flight polls, no polling or orb drawing
while hidden, bounded exponential failure backoff with reset,
exactly one refresh on return to visible, reduced-motion/idle
orb throttling, download consent deferred (never duplicated)
while hidden, and unchanged healthy visible cadences
(progress 1.2s, ops 5s, panel orb 4s, shell orb 1.5s, download
1s running / 3s first retry).  The shared poller helper is also
executed under node with fake timers when node is available.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PANEL = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
ORB = (ROOT / "shell/src/orb.html").read_text(encoding="utf-8")
SHELL_PANEL = (ROOT / "shell/src/panel.html").read_text(encoding="utf-8")
BRIDGE = (ROOT / "shell/src/bridge.js").read_text(encoding="utf-8")


def block(src: str, start: str, end: str) -> str:
    return src.split(start, 1)[1].split(end, 1)[0]


# ---------------------------------------------------------- inventory
def test_no_set_interval_anywhere_in_panel_or_shell():
    for src in (PANEL, ORB, SHELL_PANEL, BRIDGE):
        assert "setInterval" not in src
    # Shell panel has exactly
    # the one accounted settings/queue sync chain: a
    # self-rescheduling setTimeout (never setInterval, so a
    # slow sync cannot pile up), skipping work while hidden.
    # Bridge's only timer is the one-shot panel-fetch abort,
    # always cleared; it never polls.
    assert BRIDGE.count("setTimeout(") == 1
    assert "clearTimeout(timer)" in BRIDGE
    assert "requestAnimationFrame" not in BRIDGE
    assert "requestAnimationFrame" not in SHELL_PANEL
    assert SHELL_PANEL.count("setTimeout(") == 2
    assert "setTimeout(shellSyncTick, 15000)" in SHELL_PANEL
    assert "if (!document.hidden) { syncShellSettings(); " \
        "refreshQueue(); }" in SHELL_PANEL
    # Panel timers: api() one-shot abort, poller schedule, orb
    # idle throttle, command refresh.  The api timer is not a
    # poller: it is bounded by the validated timeout and always
    # cleared in finally, including success and error paths.
    # Shell orb: its single poll schedule.
    assert PANEL.count("setTimeout(") == 4
    assert "timer = setTimeout(() => {" in PANEL
    assert "}, boundedTimeoutMs);" in PANEL
    assert "if (timer != null) clearTimeout(timer);" in PANEL
    # Orb: poll schedule + one-shot drag-click reset.
    assert ORB.count("setTimeout(") == 2
    assert "setTimeout(() => { dragged = false; }, 50)" in ORB
    # Orb loop + a11y18 announce() clear-then-set (one-shot, not
    # a poller): exactly two accounted rAF call sites.
    assert PANEL.count("requestAnimationFrame(") == 2


def test_healthy_visible_cadences_preserved():
    assert "makePoller(1200, refreshProgress)" in PANEL
    assert "makePoller(5000, refreshOps)" in PANEL
    assert "makePoller(4000, async () => {" in PANEL
    assert "orbPoller.schedule(4000)" in PANEL  # first poll at 4s
    assert "progressPoller.kick();" in PANEL
    assert "opsPoller.kick();" in PANEL
    assert "schedule(1500);" in ORB
    assert "poll();" in ORB  # shell orb still polls immediately
    # Download: 1s while running, 500ms after start/cancel, and
    # the 1500 base makes the first failure retry 3s as before.
    assert "return 1000;" in PANEL
    assert "makePoller(1500, pollDownload)" in PANEL
    assert PANEL.count("downloadPoller.schedule(500)") == 2
    assert "downloadPoller.schedule(1000)" in PANEL


# ------------------------------------------------------------- poller
def test_poller_helper_discipline():
    helper = block(PANEL, "/* poller:start */", "/* poller:end */")
    assert "if (p.inFlight) { p.queued = true; return; }" in helper
    assert "document.hidden" in helper
    assert "Math.min(30000, intervalMs * 2 ** p.failures)" in helper
    assert "p.failures = 0;" in helper  # success resets backoff
    assert "result === false" in helper  # false counts as failure
    assert "result === null" in helper  # null stops until kicked
    assert 'addEventListener("visibilitychange"' in helper
    # Hidden clears pending timers; visible kicks actives once.
    assert "clearTimeout(p.timer); p.timer = null;" in helper
    assert "for (const p of pollers) if (p.active) p.kick();" in helper
    assert "visibleOnce.splice(0)" in helper


def test_poll_failures_are_reported_not_swallowed():
    # refreshProgress/refreshOps used to catch-and-hide errors, so
    # a dead daemon was polled at full rate forever.
    assert "catch (e) { return false; }" in PANEL
    assert PANEL.count("catch (e) { return false; }") == 3
    # Panel orb failure is honest offline, then backs off.
    assert 'catch (e) { setState("offline"); throw e; }' in PANEL
    assert 'orb.dataset.state = "offline"' in ORB


def test_direct_refreshes_coalesce_through_pollers():
    # Kill/approvals-adjacent refreshes kick the poller (immediate,
    # or one coalesced rerun) instead of stacking raw requests.
    assert "refreshOps();" not in PANEL
    assert "refreshProgress();" not in PANEL
    # 13: panelui39 adds sign-out and profile-restore kicks.
    assert PANEL.count("opsPoller.kick();") == 13
    assert PANEL.count("progressPoller.kick();") == 4
    # Reconnecting with a key kicks pollers out of 401 backoff.
    assert "progressPoller.kick(); opsPoller.kick(); orbPoller.kick();" \
        in PANEL
    # Kill switch path: same endpoint/state/kick (a11y18 adds
    # failure feedback around it, cadence unchanged).
    assert 'await api("/api/panel/kill", {method:"POST"})' in PANEL
    assert 'r.killed === true' in PANEL
    assert '"KILLED"' in PANEL
    assert 'api("/api/panel/kill/reset", {method:"POST"})' in PANEL


# ---------------------------------------------------------------- orb
def test_panel_orb_raf_gated_and_throttled():
    assert "function drawOrb" not in PANEL  # old always-on loop
    assert "if (!orbVisible || document.hidden) return;" in PANEL
    assert "cancelAnimationFrame(orbRaf)" in PANEL
    # Reduced motion / offline: static, one draw per state change.
    assert ('if (reducedMotion.matches || orbState === "offline") '
            'return;') in PANEL
    assert 'reducedMotion.addEventListener("change", kickOrb)' in PANEL
    # Idle throttled via timer; active states reschedule directly.
    assert 'if (orbState === "idle")' in PANEL
    assert "}, 100);" in PANEL
    # State/visibility changes redraw promptly, repeats do not.
    assert "const changed = s !== orbState;" in PANEL
    assert "if (changed) kickOrb();" in PANEL
    assert "if (visible === orbVisible) return;" in PANEL
    assert "if (orbVisible) kickOrb(); else stopOrbLoop();" in PANEL
    assert "if (document.hidden) stopOrbLoop(); else scheduleOrb();" \
        in PANEL


def test_shell_orb_poll_discipline_and_reduced_motion():
    assert "if (inFlight) { queued = true; return; }" in ORB
    assert "if (document.hidden) return;" in ORB
    assert "Math.min(30000, 1500 * 2 ** failures)" in ORB
    assert "failures = 0;" in ORB
    assert 'addEventListener("visibilitychange"' in ORB
    assert "} else poll();" in ORB  # one immediate poll on visible
    assert ("@media (prefers-reduced-motion: reduce)"
            "{#orb{animation:none}}") in ORB
    # always_visible hiding must not stop polling, or turning the
    # orb back on would never be picked up.
    assert "orb.style.visibility = visible" in ORB


# ------------------------------------------------------------ download
def test_download_consent_deferred_while_hidden_never_twice():
    assert "downloadConsentPending" in PANEL
    assert "if (document.hidden) {" in block(
        PANEL, "async function pollDownload()", "const downloadPoller")
    assert "unverifiedAsked = true;" in PANEL
    assert PANEL.count("confirm(\"Some models have no pinned "
                       "checksum yet. ") == 1
    # Return to visible re-polls once, which asks then if pending.
    assert "if (downloadConsentPending) {" in PANEL
    assert "downloadPoller.kick();" in PANEL
    # Terminal state stops polling; running keeps the 1s cadence.
    assert "return null; // terminal" in PANEL
    # 409 (already running) joins the existing poll, no overlap.
    assert "if (e.status === 409) { downloadPoller.kick(); return; }" \
        in PANEL
    assert "if (!downloadPoller.active) downloadPoller.schedule(500);" \
        in PANEL


def test_command_refresh_coalesced_and_deferred_while_hidden():
    assert "commandRefreshTimer" in PANEL
    assert "clearTimeout(commandRefreshTimer)" in PANEL
    assert "commandRefreshPending" in PANEL
    assert "onVisibleOnce(" in PANEL
    assert "}, 1500);" in PANEL  # same delay when visible


# ------------------------------------------------- executable poller
HARNESS = r"""
let now = 0, seq = 0; const timers = new Map();
globalThis.setTimeout = (fn, ms) => {
  const id = ++seq; timers.set(id, {fn, at: now + ms}); return id; };
globalThis.clearTimeout = id => timers.delete(id);
function advance(ms) {
  const end = now + ms;
  while (true) {
    let best = null;
    for (const [id, t] of timers)
      if (t.at <= end && (!best || t.at < best.t.at)) best = {id, t};
    if (!best) break;
    timers.delete(best.id); now = best.t.at; best.t.fn();
  }
  now = end;
}
const listeners = {};
const document = {hidden: false,
  addEventListener: (e, f) => { (listeners[e] ??= []).push(f); }};
function setHidden(v) {
  document.hidden = v;
  for (const f of listeners.visibilitychange || []) f();
}
const flush = async () => { for (let i = 0; i < 12; i++)
  await Promise.resolve(); };
const out = {};
__HELPER__
(async () => {
  // A: slow endpoint, kicks coalesce, no overlap, cadence kept.
  {
    let calls = 0; const resolvers = [];
    const p = makePoller(1200, () => { calls++;
      return new Promise(r => resolvers.push(r)); });
    p.kick(); p.kick(); p.kick();
    out.a_calls_while_inflight = calls;
    resolvers.shift()(); await flush();
    out.a_calls_after_queued_rerun = calls;
    resolvers.shift()(); await flush();
    advance(1199); await flush();
    out.a_calls_before_interval = calls;
    advance(1); await flush();
    out.a_calls_at_interval = calls;
    resolvers.shift()(); await flush(); p.stop();
  }
  // B: hidden pauses, visible refreshes exactly once.
  {
    let calls = 0;
    const p = makePoller(5000, async () => { calls++; });
    p.kick(); await flush();
    advance(5000); await flush();
    setHidden(true); advance(120000); await flush();
    out.b_calls_while_hidden = calls;
    setHidden(false);
    out.b_calls_on_visible = calls;
    await flush(); advance(4999); await flush();
    out.b_calls_before_next = calls;
    advance(1); await flush();
    out.b_calls_next_interval = calls;
    p.stop();
  }
  // C: exponential backoff capped at 30s, success resets.
  {
    let calls = 0, fail = true; const times = [];
    const p = makePoller(1200, async () => { calls++;
      times.push(now); if (fail) throw new Error("down"); });
    const t0 = now;
    p.kick(); await flush();
    for (const step of [2400, 4800, 9600, 19200, 30000, 30000]) {
      advance(step - 1); await flush();
      const before = calls;
      advance(1); await flush();
      if (calls !== before + 1) out.c_bad_step = step;
    }
    out.c_delays = times.slice(1).map((t, i) => t - times[i]);
    fail = false;
    advance(30000); await flush();  // success at capped delay
    const okAt = now, okCalls = calls;
    advance(1199); await flush();
    out.c_reset_early = calls - okCalls;
    advance(1); await flush();
    out.c_reset_at_interval = calls - okCalls;
    out.c_ok_at = okAt - t0;
    p.stop();
  }
  // D: false = failure; number = next delay; null stops; kick
  // restarts (download shape).
  {
    let calls = 0, mode = "delay";
    const p = makePoller(1500, async () => { calls++;
      if (mode === "delay") return 1000;
      if (mode === "stop") return null;
      return false; });
    p.kick(); await flush();
    advance(999); await flush(); out.d_before_1000 = calls;
    advance(1); await flush(); out.d_at_1000 = calls;
    mode = "stop"; advance(1000); await flush();
    advance(120000); await flush(); out.d_after_stop = calls;
    mode = "fail"; p.kick(); await flush();
    out.d_after_kick = calls;
    advance(2999); await flush(); out.d_retry_early = calls;
    advance(1); await flush(); out.d_retry_at_3000 = calls;
    p.stop();
  }
  // E: kick/schedule while hidden runs once on visible.
  {
    let calls = 0;
    const p = makePoller(4000, async () => { calls++; });
    setHidden(true); p.schedule(4000); p.kick();
    advance(60000); await flush();
    out.e_calls_hidden = calls;
    setHidden(false); await flush();
    out.e_calls_visible = calls;
    p.stop();
  }
  // F: failure completing while hidden waits for visible.
  {
    let calls = 0; const rejecters = [];
    const p = makePoller(1200, () => { calls++;
      return new Promise((_, rej) => rejecters.push(rej)); });
    p.kick(); setHidden(true);
    rejecters.shift()(new Error("down")); await flush();
    advance(120000); await flush();
    out.f_calls_hidden = calls;
    setHidden(false);
    out.f_calls_visible = calls;
    rejecters.shift()(new Error("down")); await flush();
    p.stop();
  }
  // G: onVisibleOnce fires exactly once.
  {
    let n = 0; onVisibleOnce(() => n++);
    setHidden(true); setHidden(false);
    setHidden(true); setHidden(false);
    out.g_visible_once = n;
  }
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available for JS harness")
def test_poller_helper_executed_under_node():
    helper = block(PANEL, "/* poller:start */", "/* poller:end */")
    script = HARNESS.replace("__HELPER__", helper)
    proc = subprocess.run(["node", "-e", script], capture_output=True,
                          text=True, timeout=30, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out == {
        "a_calls_while_inflight": 1, "a_calls_after_queued_rerun": 2,
        "a_calls_before_interval": 2, "a_calls_at_interval": 3,
        "b_calls_while_hidden": 2, "b_calls_on_visible": 3,
        "b_calls_before_next": 3, "b_calls_next_interval": 4,
        "c_delays": [2400, 4800, 9600, 19200, 30000, 30000],
        "c_reset_early": 0, "c_reset_at_interval": 1, "c_ok_at": 126000,
        "d_before_1000": 1, "d_at_1000": 2, "d_after_stop": 3,
        "d_after_kick": 4, "d_retry_early": 4, "d_retry_at_3000": 5,
        "e_calls_hidden": 0, "e_calls_visible": 1,
        "f_calls_hidden": 1, "f_calls_visible": 2,
        "g_visible_once": 1,
    }
