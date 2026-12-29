"""Run38 fix holdouts: poller/read fetch timeout audit.

Run38's sole Windows failure was the frontend27 inventory
count (25 timeoutMs sites vs pinned 24): the 25th was the
residuals-b memory-brain export read (60s), which is correct
production behaviour for a busy-guarded snapshot download.
Auditing that lane found the real defects pinned here, each
reproduced against the pre-fix panel.html semantics:

* api() handed timeoutMs straight to AbortSignal.timeout,
  whose WebIDL coercion turns NaN/negative/string values into
  immediate or near-infinite waits;
* a caller signal was silently dropped whenever timeoutMs
  was present, so caller cancellation never landed;
* a timeout surfaced as a raw DOMException message, reading
  as a clean failure although the server outcome is unknown;
* three read GETs (wizard setup summary, profile export,
  profile backup) had no timeout at all, so a hung request
  wedged their busy guards / summary forever.

These holdouts execute the shipped api() and poller code in
node with fake fetch/timers; no browser proof is claimed.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
SCRIPT = HTML.split("<script>", 1)[1].split("</script>", 1)[0]


def seg(start: str, end: str) -> str:
    return SCRIPT.split(start, 1)[1].split(end, 1)[0]


def run_node(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node unavailable")
    proc = subprocess.run(
        [node, "-e", body], capture_output=True, text=True,
        encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_read_get_timeouts_inventory_is_audited_not_magic():
    # Every busy-guarded / poller read GET is bounded; the
    # memory export that broke the old pin keeps its 60s.
    for path, timeout in (
            ("/api/panel/memory-brain/export", 60000),
            ("/api/panel/profiles/export", 60000),
            ("/api/panel/profiles/backup", 120000)):
        idx = SCRIPT.index(f'api("{path}"')
        window = SCRIPT[idx:idx + 160]
        assert f"timeoutMs: {timeout}" in window, path
    # Wizard summary setup read matches the other setup reads.
    summary = seg("async function loadWizardSummary",
                  '$("wback").onclick')
    assert '{timeoutMs: 15000}' in summary
    # Long actions stay unbounded by design (progress/cancel
    # lanes own them); the audit did not blanket-timeout writes.
    # Memory-brain import is the reconciled exception (suite31):
    # bounded at 120s because re-importing the same snapshot is
    # server-side idempotent, with outcome-unknown UI on timeout
    # (pinned in test_reconcile_import_timeout_holdouts.py).
    for path in ("/api/panel/command", "/api/panel/doctor"):
        idx = SCRIPT.index(f'api("{path}"')
        assert "timeoutMs" not in SCRIPT[idx:idx + 200], path
    idx = SCRIPT.index('api("/api/panel/memory-brain/import"')
    assert "timeoutMs: 120000" in SCRIPT[idx:idx + 200]


def test_api_timeout_semantics_executed():
    api = "async function api(" + seg(
        "async function api(", "let profile")
    out = run_node("""
const key = "";
let fetchImpl = null;
const fetch = (...args) => fetchImpl(...args);
""" + api + """
const hangUntilAbort = (path, opts) => new Promise((_, reject) => {
  const sig = opts && opts.signal;
  if (!sig) return;  // would hang: no signal was passed
  if (sig.aborted) { reject(sig.reason); return; }
  sig.addEventListener("abort", () => reject(sig.reason),
    {once: true});
});
const okJson = body => async () => ({
  ok: true, status: 200,
  text: async () => JSON.stringify(body),
  json: async () => body,
});
(async () => {
  const results = {};

  // 1. A hung read times out, honestly outcome-unknown.
  fetchImpl = hangUntilAbort;
  const t0 = Date.now();
  try {
    await api("/api/panel/memory-brain/export",
      {timeoutMs: 300});
    results.timeout = {threw: false};
  } catch (e) {
    results.timeout = {threw: true, code: e.code || null,
      timeoutMs: e.timeoutMs || null, message: e.message,
      elapsed: Date.now() - t0};
  }

  // 2. Caller cancellation still lands beside a timeout and
  //    is not relabelled as a timeout.
  fetchImpl = hangUntilAbort;
  const caller = new AbortController();
  const pending = api("/api/panel/profile",
    {timeoutMs: 60000, signal: caller.signal});
  setTimeout(() => caller.abort(new Error("caller stop")), 20);
  try {
    await pending;
    results.caller = {threw: false};
  } catch (e) {
    results.caller = {threw: true, code: e.code || null,
      message: e.message};
  }

  // 3. An already-aborted caller signal wins immediately.
  fetchImpl = hangUntilAbort;
  const pre = new AbortController();
  pre.abort(new Error("already gone"));
  try {
    await api("/api/panel/profile",
      {timeoutMs: 60000, signal: pre.signal});
    results.preAborted = {threw: false};
  } catch (e) {
    results.preAborted = {threw: true, code: e.code || null,
      message: e.message};
  }

  // 4. Corrupt timeouts are ignored, never coerced into an
  //    immediate abort or a near-infinite wait, and pass no
  //    signal when there is no caller signal either.
  results.invalid = [];
  for (const bad of [NaN, -5, 0, "10", Infinity, null, {}]) {
    let sawSignal = null;
    fetchImpl = async (path, opts) => {
      sawSignal = !!(opts && opts.signal);
      return {ok: true, status: 200,
        text: async () => '{"ok":true}',
        json: async () => ({ok: true})};
    };
    const r = await api("/api/panel/profile",
      {timeoutMs: bad});
    results.invalid.push({ok: r.ok === true, sawSignal});
  }

  // 5. Finite timeouts are clamped to [250ms, 120s].
  const realSetTimeout = setTimeout;
  const delays = [];
  globalThis.setTimeout = (fn, delay) => {
    delays.push(delay);
    return realSetTimeout(fn, 60000);
  };
  try {
    fetchImpl = okJson({ok: true});
    await api("/api/panel/profile", {timeoutMs: 1});
    await api("/api/panel/profiles/backup",
      {timeoutMs: 999999999});
    await api("/api/panel/memory-brain/export",
      {timeoutMs: 60000});
  } finally {
    globalThis.setTimeout = realSetTimeout;
  }
  results.clampedDelays = delays;

  // 6. A timeout while reading an error body is a timeout,
  //    not a detail-less HTTP failure.
  fetchImpl = async (path, opts) => ({
    ok: false, status: 500,
    json: () => hangUntilAbort(path, opts),
    text: async () => "",
  });
  try {
    await api("/api/panel/profile", {timeoutMs: 300});
    results.errorBody = {threw: false};
  } catch (e) {
    results.errorBody = {threw: true, code: e.code || null,
      status: e.status || null, message: e.message};
  }

  // 7. A timeout while reading a success body likewise.
  fetchImpl = async (path, opts) => ({
    ok: true, status: 200,
    json: async () => ({}),
    text: () => hangUntilAbort(path, opts),
  });
  try {
    await api("/api/panel/profile", {timeoutMs: 300});
    results.successBody = {threw: false};
  } catch (e) {
    results.successBody = {threw: true, code: e.code || null,
      message: e.message};
  }

  // 8. Ordinary HTTP failure detail still surfaces verbatim.
  fetchImpl = async () => ({
    ok: false, status: 409,
    json: async () => ({detail: "already exists"}),
    text: async () => "",
  });
  try {
    await api("/api/panel/profile", {timeoutMs: 15000});
    results.http = {threw: false};
  } catch (e) {
    results.http = {threw: true, code: e.code || null,
      status: e.status || null, message: e.message};
  }

  console.log(JSON.stringify(results));
})().catch(e => {
  console.error(e && e.stack || e);
  process.exit(1);
});
""")
    timeout = out["timeout"]
    assert timeout["threw"] is True
    assert timeout["code"] == "timeout"
    assert timeout["timeoutMs"] == 300
    assert "outcome unknown" in timeout["message"]
    assert 250 <= timeout["elapsed"] < 3000
    assert out["caller"] == {
        "threw": True, "code": None, "message": "caller stop"}
    assert out["preAborted"] == {
        "threw": True, "code": None, "message": "already gone"}
    assert out["invalid"] == [
        {"ok": True, "sawSignal": False}] * 7
    assert out["clampedDelays"] == [250, 120000, 60000]
    assert out["errorBody"]["code"] == "timeout"
    assert out["errorBody"]["status"] is None
    assert out["successBody"]["code"] == "timeout"
    assert out["http"] == {
        "threw": True, "code": None, "status": 409,
        "message": "already exists"}


def test_poller_delay_bounds_executed_unseen_values():
    poller = seg("/* poller:start */", "/* poller:end */")
    out = run_node("""
const document = {hidden: false, addEventListener: () => {}};
let timers = [];
const realSetTimeout = setTimeout;
globalThis.setTimeout = (fn, delay) => {
  timers.push({fn, delay});
  return timers.length;
};
globalThis.clearTimeout = () => {};
""" + poller + """
const tick = () => new Promise(r => setImmediate(r));
(async () => {
  const results = {};
  // Requested delays: corrupt values fall back to the
  // interval, finite ones clamp to [250ms, 30s].
  results.requested = [];
  for (const value of [NaN, -5, 0, Infinity, "100", 10,
                       5000, 999999]) {
    timers = [];
    const p = makePoller(1000, async () => value);
    p.kick();
    await tick(); await tick();
    results.requested.push(
      timers.length ? timers[timers.length - 1].delay : null);
    p.stop();
  }
  // null stops the poller: nothing is scheduled.
  timers = [];
  const stopper = makePoller(1000, async () => null);
  stopper.kick();
  await tick(); await tick();
  results.nullStops = {timers: timers.length,
    active: stopper.active};
  // Consecutive failures back off exponentially, capped.
  timers = [];
  const failing = makePoller(1000, async () => {
    throw new Error("down");
  });
  failing.kick();
  results.backoff = [];
  for (let i = 0; i < 7; i++) {
    await tick(); await tick();
    const t = timers[timers.length - 1];
    results.backoff.push(t ? t.delay : null);
    if (t) t.fn();
  }
  failing.stop();
  // A kick during an in-flight run coalesces to one rerun.
  timers = [];
  let runs = 0, release = null;
  const slow = makePoller(1000, () => {
    runs += 1;
    return new Promise(r => { release = r; });
  });
  slow.kick();
  slow.kick(); slow.kick();
  release(true);
  await tick(); await tick();
  results.coalesced = {runs, timers: timers.length};
  release(true);
  await tick(); await tick();
  results.coalesced.runsAfter = runs;
  slow.stop();
  console.log(JSON.stringify(results));
})().catch(e => {
  console.error(e && e.stack || e);
  process.exit(1);
});
""")
    assert out["requested"] == [
        1000, 250, 250, 1000, 1000, 250, 5000, 30000]
    assert out["nullStops"] == {"timers": 0, "active": False}
    assert out["backoff"] == [
        2000, 4000, 8000, 16000, 30000, 30000, 30000]
    # First run + exactly one coalesced rerun, no burst.
    assert out["coalesced"]["runs"] == 2
    assert out["coalesced"]["runsAfter"] == 2
