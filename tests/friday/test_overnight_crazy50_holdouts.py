"""Overnight crazy50: panel/daemon round 2 holdouts.

Fresh shapes: daemon restart with paused timer/job/task
states (pause itself must survive restart like kill does;
waiting-approval tasks must not wedge when their approval
expired/was decided while down); concurrent tabs/clients
(broadcast must not serialise on hung clients, overlay save
serialises, import-candidate refresh is seq-guarded);
orb drag pointer identity + position persistence contract;
autostart toggle truth (failure stays visible, flip during
sync resyncs); update check offline honesty (retry after
failure, malformed info is a failure, toggle-off mid-check
never prompts, up-to-date clears a stale prompt/pending);
log rotation/size caps enforced on pre-existing files and
huge exception records; health endpoint degraded truth.
Fakes/TestClient/node stubs only; voice off, T21 gated.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")

ROOT = Path(__file__).resolve().parents[2]
H = {"X-API-Key": "testkey123"}


def _panel(tmp_path, profile=None):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    store = ProfileStore(tmp_path)
    if profile is None:
        profile = Profile(user_name="Test User",
                          autonomy_preset="limitless")
        store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def _restarted_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import ProfileStore
    return PanelState(store=ProfileStore(tmp_path))


def _client(panel):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    app = create_jarvis_api(panel=panel, api_key="testkey123")
    return TestClient(app, raise_server_exceptions=False)


# ---------------- 1. restart with paused states ----------------

def test_pause_survives_daemon_restart(tmp_path):
    panel = _panel(tmp_path)
    assert panel.daemon.pause()["paused"] is True
    panel2 = _restarted_panel(tmp_path)
    assert panel2.paused is True
    assert panel2.daemon.paused is True
    assert panel2.daemon.state() == "paused"
    assert panel2.daemon.status()["paused"] is True


def test_resume_after_restart_clears_durable_pause(tmp_path):
    panel = _panel(tmp_path)
    panel.daemon.pause()
    panel2 = _restarted_panel(tmp_path)
    assert panel2.daemon.resume()["paused"] is False
    panel3 = _restarted_panel(tmp_path)
    assert panel3.paused is False
    assert panel3.daemon.state() != "paused"


def test_pause_marker_corrupt_or_symlink_fails_closed(tmp_path):
    panel = _panel(tmp_path)
    marker = panel.profile_dir / "pause.state"
    marker.write_bytes(b"\x00\xffgarbage")
    assert _restarted_panel(tmp_path).paused is True
    marker.unlink()
    target = tmp_path / "elsewhere"
    target.write_text("x", encoding="utf-8")
    marker.symlink_to(target)
    panel3 = _restarted_panel(tmp_path)
    assert panel3.paused is True
    # Resuming must not follow/delete through the symlink.
    panel3.daemon.resume()
    assert target.read_text(encoding="utf-8") == "x"


def test_pause_persist_failure_is_degraded_not_silent(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path)
    import friday.atomic_io as atomic_io

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(atomic_io, "write_text_atomic", boom)
    status = panel.daemon.pause()
    assert panel.paused is True  # in-memory pause still lands
    assert status["health"] == "degraded"
    assert any("pause" in r for r in status["degraded_reasons"])


def test_corrupt_pause_assignment_stays_unknown(tmp_path):
    panel = _panel(tmp_path)
    panel.paused = "false"
    assert panel.paused == "false"
    assert panel.daemon.state() == "unknown"
    panel.paused = True
    assert panel.paused is True
    panel.paused = False
    assert panel.paused is False


def _inbox_panel(tmp_path, tasks, approvals):
    from friday.api.routes.panel import Approval, PanelTask
    panel = _panel(tmp_path)
    for t in tasks:
        panel._add_task(PanelTask(*t))
    for a in approvals:
        panel._add_approval(Approval(*a))
    assert panel.persist_inbox() is True
    return _restarted_panel(tmp_path)


@pytest.mark.parametrize("approval_status,expires", [
    ("expired", -10), ("denied", 1000), ("approved", 1000),
    ("always", 1000), ("pending", -10),
])
def test_waiting_task_with_dead_approval_unwedges_on_restart(
        tmp_path, approval_status, expires):
    now = time.time()
    panel = _inbox_panel(
        tmp_path,
        [("t1", "goal", "waiting_approval", "waiting",
          "browser", "a1")],
        [("a1", "browser", "act", "", None, approval_status,
          "t1", "", now - 100, now + expires)])
    task = panel.tasks["t1"]
    assert task.status != "waiting_approval"
    assert task.status in ("queued", "denied", "error")
    assert "restart" in task.result or "approval" in task.result


def test_waiting_task_missing_approval_unwedges(tmp_path):
    panel = _inbox_panel(
        tmp_path,
        [("t1", "goal", "waiting_approval", "waiting",
          "browser", "gone")], [])
    assert panel.tasks["t1"].status == "queued"
    assert "not run automatically" in panel.tasks["t1"].result


def test_waiting_task_live_approval_stays_waiting(tmp_path):
    now = time.time()
    panel = _inbox_panel(
        tmp_path,
        [("t1", "goal", "waiting_approval", "waiting",
          "browser", "a1")],
        [("a1", "browser", "act", "", None, "pending",
          "t1", "", now, now + 3600)])
    assert panel.tasks["t1"].status == "waiting_approval"
    assert panel.approvals["a1"].status == "pending"


@pytest.mark.parametrize("status", ["paused", "blocked",
                                    "cancelling"])
def test_nonterminal_legacy_task_status_held_not_error(
        tmp_path, status):
    panel = _inbox_panel(
        tmp_path, [("t1", "goal", status, "was " + status)], [])
    task = panel.tasks["t1"]
    assert task.status == "queued"
    assert "not run automatically" in task.result


def test_paused_job_survives_restart_and_never_fires(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile, ProfileGate
    gate = ProfileGate(Profile(user_name="T"))
    now = [1_800_000_000.0]
    ran = []
    sched = Scheduler(tmp_path, gate, clock=lambda: now[0],
                      runner=lambda job: ran.append(job.id)
                      or {"ok": True})
    job = sched.create(Job(goal="timer", kind="once",
                           run_at=now[0] + 600))
    assert sched.pause(job.id).status == "paused"
    sched.close()
    now[0] += 3600  # daemon down past the due time
    sched2 = Scheduler(tmp_path, gate, clock=lambda: now[0],
                       runner=lambda job: ran.append(job.id)
                       or {"ok": True})
    loaded = sched2.get(job.id)
    assert loaded.status == "paused"
    assert sched2.run_due() == [] or ran == []
    assert ran == []
    resumed = sched2.resume(job.id)
    # Remaining ~600s preserved, not fired immediately.
    assert resumed.next_run > now[0] + 500
    sched2.close()


def test_global_pause_holds_due_jobs_after_restart(tmp_path):
    panel = _panel(tmp_path)
    panel.daemon.pause()
    panel2 = _restarted_panel(tmp_path)
    from friday.brain.scheduler import Job
    job = panel2.scheduler.create(Job(
        goal="due now", kind="once",
        run_at=time.time() - 60))
    result = panel2.daemon._scheduler_tick()
    assert panel2.scheduler.get(job.id).status == "active"
    assert panel2.scheduler.get(job.id).last_run is None
    _ = result


# ---------------- 2. concurrent tabs / clients ----------------

def test_broadcast_hung_clients_do_not_serialise():
    from friday.api.routes.commands import _broadcast

    # Structural parallelism proof, not wall time: under shard
    # load the 2s per-client timeout timers themselves fire
    # late (suite15: 7.55s elapsed), so an elapsed bound
    # flakes without saying anything about serialisation.
    # What must hold at any load: every send is in flight at
    # once, and the fast client is served while all hung
    # sends are still pending. A serial broadcast would show
    # max in-flight 1 and serve fast last.
    state = {"in_flight": 0, "max_in_flight": 0}

    class Hung:
        async def send_json(self, message):
            state["in_flight"] += 1
            state["max_in_flight"] = max(
                state["max_in_flight"], state["in_flight"])
            try:
                await asyncio.sleep(30)
            finally:
                state["in_flight"] -= 1

    class Fast:
        def __init__(self):
            self.got = []
            self.in_flight_at_delivery = None

        async def send_json(self, message):
            state["in_flight"] += 1
            state["max_in_flight"] = max(
                state["max_in_flight"], state["in_flight"])
            try:
                self.in_flight_at_delivery = state["in_flight"]
                self.got.append(message)
            finally:
                state["in_flight"] -= 1

    fast = Fast()
    clients = [Hung() for _ in range(8)] + [fast]
    ctx = NS(ws_clients=clients)
    asyncio.run(_broadcast(ctx, {"type": "x"}))
    assert state["max_in_flight"] == 9
    assert fast.in_flight_at_delivery >= 8
    assert fast.got == [{"type": "x"}]
    assert ctx.ws_clients == [fast]


def test_broadcast_client_joining_midway_not_crashed():
    from friday.api.routes.commands import _broadcast

    class Joiner:
        def __init__(self, ctx):
            self.ctx = ctx

        async def send_json(self, message):
            self.ctx.ws_clients.append(object())
            self.ctx.ws_clients.remove(self)

    ctx = NS(ws_clients=[])
    joiner = Joiner(ctx)
    ctx.ws_clients.append(joiner)
    asyncio.run(_broadcast(ctx, {"type": "x"}))
    assert joiner not in ctx.ws_clients


def test_concurrent_settings_tabs_no_lost_update(tmp_path):
    panel = _panel(tmp_path)
    client = _client(panel)
    errors = []

    def put(key, value):
        try:
            r = client.put("/api/panel/settings", headers=H,
                           json={"settings": {key: value}})
            assert r.status_code == 200, r.text
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [
        threading.Thread(target=put, args=(
            "ui.orb_always_visible", False)),
        threading.Thread(target=put, args=(
            "shell.autostart", True)),
        threading.Thread(target=put, args=(
            "shell.update_check", True)),
        threading.Thread(target=put, args=(
            "memory.learn_preferences", False)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    values = client.get("/api/panel/settings",
                        headers=H).json()["values"]
    assert values["ui.orb_always_visible"] is False
    assert values["shell.autostart"] is True
    assert values["shell.update_check"] is True
    assert values["memory.learn_preferences"] is False


def test_orb_shell_settings_corrupt_reads_off(tmp_path):
    panel = _panel(tmp_path)
    client = _client(panel)
    for bad in ("true", 1, "yes", [True], {"on": True}):
        panel.profile.settings["shell.autostart"] = bad
        panel.profile.settings["shell.update_check"] = bad
        shell = client.get("/api/panel/orb",
                           headers=H).json()["shell"]
        assert shell == {"autostart": False,
                         "update_check": False}, bad
    panel.profile.settings["shell.autostart"] = True
    shell = client.get("/api/panel/orb", headers=H).json()["shell"]
    assert shell["autostart"] is True


def test_overlay_save_serialised_and_import_seq_guarded():
    html = (ROOT / "friday/ui/panel.html").read_text(
        encoding="utf-8")
    # Whole-form overlay PUTs from rapid checkbox flips must
    # serialise, or a stale form overwrites a newer flip.
    assert "_overlaySaveChain" in html
    assert re.search(
        r"saveOverlay\s*=\s*\(\)\s*=>\s*\{[^}]*"
        r"_overlaySaveChain\s*=\s*_overlaySaveChain\s*"
        r"(?:\.catch\(\(\)\s*=>\s*\{\}\))?\.then\(saveOverlayNow\)",
        html, re.S)
    # Import-candidate refresh: overlapping calls, stale wins
    # never.
    assert "_importCandSeq" in html
    body = html.split("async function refreshImportCandidates")[1]
    body = body.split("\nasync function ")[0]
    assert "seq !== _importCandSeq" in body


def test_settings_save_verifies_applied_value():
    html = (ROOT / "friday/ui/panel.html").read_text(
        encoding="utf-8")
    body = html.split("const save = async (key, value)")[1]
    body = body.split("setHTML(box")[0]
    # A clamped/coerced server value must not read as the
    # exact value the user typed.
    assert "r.values[key]" in body
    assert "applied as" in body


# ---------------- 3. orb drag / position ----------------

def _node(script, tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node unavailable")
    path = tmp_path / "harness.mjs"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(path)], capture_output=True, text=True,
        timeout=30, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _extract_module(html_path, stub_imports):
    html = html_path.read_text(encoding="utf-8")
    script = html.split('<script type="module">')[1]
    script = script.split("</script>")[0]
    script = re.sub(r'import\s*\{[^}]*\}\s*from\s*"[^"]+";',
                    stub_imports, script)
    return script


def test_orb_drag_pointer_identity(tmp_path):
    script = _extract_module(
        ROOT / "shell/src/orb.html",
        "const orbState = globalThis.__B.orbState;")
    harness = """
const listeners = {};
const orbEl = {dataset:{state:"unknown"}, style:{}, tabIndex:0,
  title:"", setAttribute(){}, blur(){},
  addEventListener:(n,f)=>{listeners[n]=f;}};
globalThis.document = {hidden:false, activeElement:null,
  getElementById:()=>orbEl, addEventListener(){}};
let drags = 0, opens = 0;
globalThis.window = globalThis;
globalThis.__TAURI__ = {
  core:{invoke:async()=>{opens++;}},
  window:{getCurrentWindow:()=>({
    startDragging:async()=>{drags++;},
    setIgnoreCursorEvents:async()=>{}})}};
globalThis.__B = {orbState: async()=>(
  {state:"idle", always_visible:true})};
const realSetTimeout = setTimeout;
globalThis.setTimeout = (f,ms)=> ms>1000 ? 0 : realSetTimeout(f,0);
""" + script + """
await new Promise(r=>realSetTimeout(r,10));
const ev=(x,y,id=1,button=0)=>({clientX:x,clientY:y,
  pointerId:id,button,preventDefault(){}});
// second pointer must not steal/reset the first drag
listeners.pointerdown(ev(10,10,1));
listeners.pointerdown(ev(50,50,2));
await listeners.pointermove(ev(12,11,2));
await listeners.pointermove(ev(30,10,1));
listeners.pointerup(ev(30,10,2));   // other pointer up: no end
await listeners.pointermove(ev(40,10,1));
listeners.pointerup(ev(40,10,1));
listeners.click(ev(40,10,1));       // drag click swallowed
await new Promise(r=>realSetTimeout(r,10));
listeners.click(ev(40,10,1));       // genuine click opens
await new Promise(r=>realSetTimeout(r,10));
// right-button press never drags
listeners.pointerdown(ev(10,10,3,2));
await listeners.pointermove(ev(60,10,3));
listeners.pointerup(ev(60,10,3));
console.log(JSON.stringify({drags, opens}));
"""
    out = _node(harness, tmp_path)
    assert out == {"drags": 1, "opens": 1}


def test_orb_position_persistence_contract():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    # Position survives restart: saved on move, restored at
    # setup, corrupt/off-screen values cannot strand the orb.
    assert "orb-position.json" in lib
    assert "WindowEvent::Moved" in lib
    assert "parse_orb_position" in lib
    assert "clamp_orb_position" in lib
    assert "set_position" in lib
    assert "available_monitors" in lib
    # Atomic-ish publish + bounded read of a corrupt file.
    assert "rename" in lib
    assert "take(4096)" in lib or "4096" in lib
    # Pure helpers carry their own unit tests for the PC build.
    assert "#[cfg(test)]" in lib
    assert "fn parse_orb_position_rejects_corrupt" in lib
    assert "fn clamp_orb_position_rescues_offscreen" in lib


# ------------- 4/5. autostart + update shell sync -------------

_SHELL_STUBS = """
const killSwitch = globalThis.__B.killSwitch;
const queueStatus = globalThis.__B.queueStatus;
const setPanelKey = globalThis.__B.setPanelKey;
const hasPanelKey = globalThis.__B.hasPanelKey;
const orbState = globalThis.__B.orbState;
"""

_SHELL_HARNESS_HEAD = """
const els = {};
const mkEl = () => ({textContent:"", hidden:true,
  disabled:false, value:"", focus(){},
  listeners:{},
  addEventListener(n,f){this.listeners[n]=f;}});
globalThis.document = {hidden:false,
  getElementById:(id)=>els[id] ??= mkEl(),
  addEventListener(){}};
for (const id of ["kill","hidepanel","quitshell","queue",
  "shellstate","update","updatetext","installupdate",
  "dismissupdate","key","savekey","keystate","panelFrame"])
  document.getElementById(id);
globalThis.window = globalThis;
const winListeners = {};
globalThis.addEventListener = (n,f)=>{winListeners[n]=f;};
globalThis.confirm = () => true;
let nowMs = 1_000_000;
Date.now = () => nowMs;
const realSetTimeout = setTimeout;
globalThis.setTimeout = (f,ms)=> ms>1000 ? 0 : realSetTimeout(f,0);
const calls = [];
let shellSettings = {autostart:false, update_check:false};
let orbFails = false;
let autostartFails = 0;
let updateResult = null;   // value or Error
let updateDelay = null;    // promise gate
globalThis.__B = {
  killSwitch: async()=>{}, queueStatus: async()=>({queue:{counts:{}}}),
  setPanelKey: ()=>true, hasPanelKey: ()=>true,
  orbState: async()=>{ if (orbFails) throw new Error("down");
    return {shell:{...shellSettings}}; }};
globalThis.__TAURI__ = {core:{invoke: async(cmd,args)=>{
  calls.push([cmd,args]);
  if (cmd==="set_autostart" && autostartFails>0) {
    autostartFails--; throw new Error("registry denied"); }
  if (cmd==="check_for_update") {
    if (updateDelay) await updateDelay;
    if (updateResult instanceof Error) throw updateResult;
    return updateResult; }
  return null; }}};
const flush = async()=>{ for(let i=0;i<20;i++)
  await Promise.resolve();
  await new Promise(r=>realSetTimeout(r,5)); };
const sync = async()=>{ winListeners.focus(); await flush(); };
"""


def _shell_run(tmp_path, scenario):
    script = _extract_module(ROOT / "shell/src/panel.html",
                             _SHELL_STUBS)
    harness = _SHELL_HARNESS_HEAD + script + scenario
    return _node(harness, tmp_path)


def test_shell_autostart_failure_stays_visible_and_retries(
        tmp_path):
    out = _shell_run(tmp_path, """
await flush();
shellSettings = {autostart:true, update_check:false};
autostartFails = 1;
await sync();
const afterFail = els.shellstate.textContent;
orbFails = true;               // daemon blip must not erase it
await sync();
const afterBlip = els.shellstate.textContent;
orbFails = false;
await sync();                  // retry succeeds
const afterRetry = els.shellstate.textContent;
console.log(JSON.stringify({afterFail, afterBlip, afterRetry,
  autostartCalls: calls.filter(c=>c[0]==="set_autostart").length}));
""")
    assert "Autostart sync failed" in out["afterFail"]
    assert "Autostart sync failed" in out["afterBlip"]
    assert "Autostart sync failed" not in out["afterRetry"]
    assert out["autostartCalls"] == 3  # load, fail, retry


def test_shell_flip_during_sync_resyncs_without_waiting(
        tmp_path):
    out = _shell_run(tmp_path, """
await flush();
let release;
updateDelay = new Promise(r=>release=r);
shellSettings = {autostart:false, update_check:true};
updateResult = null;
winListeners.focus();          // sync starts, check in flight
await flush();
shellSettings = {autostart:true, update_check:true};
winListeners.focus();          // flip during sync: queue resync
release();
await flush();
console.log(JSON.stringify({
  autostart: calls.filter(c=>c[0]==="set_autostart")}));
""")
    assert out["autostart"] == [
        ["set_autostart", {"enabled": False}],
        ["set_autostart", {"enabled": True}]]


def test_shell_update_offline_failure_retries_later(tmp_path):
    out = _shell_run(tmp_path, """
await flush();
shellSettings = {autostart:false, update_check:true};
updateResult = new Error("offline");
await sync();
const failedText = els.updatetext.textContent;
const failedHidden = els.update.hidden;
await sync();                  // immediate: no hammering
const checksAfterImmediate =
  calls.filter(c=>c[0]==="check_for_update").length;
nowMs += 10*60*1000;           // later sync retries
updateResult = {version:"9.9.9", notes:"n"};
await sync();
console.log(JSON.stringify({failedText, failedHidden,
  checksAfterImmediate,
  checks: calls.filter(c=>c[0]==="check_for_update").length,
  text: els.updatetext.textContent,
  installHidden: els.installupdate.hidden}));
""")
    assert "Update check failed" in out["failedText"]
    assert out["failedHidden"] is False
    assert out["checksAfterImmediate"] == 1
    assert out["checks"] == 2
    assert "9.9.9" in out["text"]
    assert out["installHidden"] is False


@pytest.mark.parametrize("info", [
    '{"version":""}', '{"version":123}', '{"version":null}',
    '"just-a-string"', "42", '{"notes":"no version"}',
])
def test_shell_update_malformed_info_is_honest_failure(
        tmp_path, info):
    out = _shell_run(tmp_path, f"""
await flush();
shellSettings = {{autostart:false, update_check:true}};
updateResult = {info};
await sync();
console.log(JSON.stringify({{
  text: els.updatetext.textContent,
  updateHidden: els.update.hidden,
  installHidden: els.installupdate.hidden}}));
""")
    assert "Update check failed" in out["text"]
    assert out["updateHidden"] is False
    assert out["installHidden"] is True


def test_shell_update_toggle_off_mid_check_never_prompts(
        tmp_path):
    out = _shell_run(tmp_path, """
await flush();
let release;
updateDelay = new Promise(r=>release=r);
shellSettings = {autostart:false, update_check:true};
updateResult = {version:"9.9.9", notes:""};
winListeners.focus();
await flush();
shellSettings = {autostart:false, update_check:false};
release();
await flush();
console.log(JSON.stringify({updateHidden: els.update.hidden,
  text: els.updatetext.textContent}));
""")
    assert out["updateHidden"] is True


def test_shell_update_up_to_date_clears_stale_prompt(tmp_path):
    out = _shell_run(tmp_path, """
await flush();
shellSettings = {autostart:false, update_check:true};
updateResult = {version:"9.9.9", notes:""};
await sync();
const shown = !els.update.hidden;
shellSettings = {autostart:false, update_check:false};
await sync();
shellSettings = {autostart:false, update_check:true};
updateResult = null;           // now up to date
await sync();
console.log(JSON.stringify({shown,
  updateHidden: els.update.hidden}));
""")
    assert out["shown"] is True
    assert out["updateHidden"] is True


def test_rust_update_pending_cleared_when_up_to_date():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    body = lib.split("async fn check_for_update")[1]
    body = body.split("async fn install_pending_update")[0]
    # None (up to date) must drop any stale pending update so
    # Install cannot install a superseded version.
    assert "None =>" in body
    none_arm = body.split("None =>")[1]
    assert "*guard = None" in none_arm or \
        "guard.take()" in none_arm


# ---------------- 6. log rotation / size caps ----------------

def _flush_logs(logger):
    for handler in list(logger.handlers):
        handler.flush()


def test_log_setup_prunes_stale_backups_beyond_cap(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    for i in range(1, 10):
        (tmp_path / f"daemon.log.{i}").write_bytes(b"y" * 5000)
    (tmp_path / "daemon.log").write_bytes(b"z" * 50000)
    (tmp_path / "keep.txt").write_bytes(b"k" * 5000)
    logger = setup_daemon_logging(
        tmp_path, max_bytes=2048, backups=2)
    logger.info("hello")
    _flush_logs(logger)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["daemon.log", "daemon.log.1",
                     "daemon.log.2", "keep.txt"]
    total = sum((tmp_path / n).stat().st_size
                for n in names if n.startswith("daemon.log"))
    assert total <= 3 * 2048 + 512


def test_log_setup_tail_caps_oversized_existing(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    (tmp_path / "daemon.log").write_bytes(
        b"old-line\n" * 5000 + b"newest-line\n")
    logger = setup_daemon_logging(
        tmp_path, max_bytes=2048, backups=1)
    logger.info("after")
    _flush_logs(logger)
    data = (tmp_path / "daemon.log").read_bytes()
    assert len(data) <= 2048 + 512
    assert b"newest-line" in data or b"after" in data


def test_log_huge_exception_record_capped(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    logger = setup_daemon_logging(
        tmp_path, max_bytes=2048, backups=2)
    try:
        raise RuntimeError("boom " + "q" * 200000)
    except RuntimeError:
        logger.exception("failed")
    logger.info("next")
    _flush_logs(logger)
    for path in tmp_path.glob("daemon.log*"):
        assert path.stat().st_size <= 2048 + 1024, path


def test_log_rotation_total_footprint_bounded(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    logger = setup_daemon_logging(
        tmp_path, max_bytes=1024, backups=3)
    for i in range(200):
        logger.info("line %d %s", i, "x" * 200)
    _flush_logs(logger)
    files = list(tmp_path.glob("daemon.log*"))
    assert len(files) <= 4
    assert sum(p.stat().st_size for p in files) <= \
        4 * 1024 + 2048


def test_log_backups_zero_keeps_no_backups(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    (tmp_path / "daemon.log.1").write_bytes(b"y" * 9000)
    logger = setup_daemon_logging(
        tmp_path, max_bytes=1024, backups=0)
    for i in range(50):
        logger.info("line %d %s", i, "x" * 200)
    _flush_logs(logger)
    assert not (tmp_path / "daemon.log.1").exists()
    assert (tmp_path / "daemon.log").stat().st_size <= 2048


# ---------------- 7. health degraded truth ----------------

def test_health_ok_when_healthy(tmp_path):
    panel = _panel(tmp_path)
    body = _client(panel).get("/api/health").json()
    assert body["status"] == "ok"
    assert body["degraded"] is False


@pytest.mark.parametrize("mutate", [
    "degraded_notice", "lock_error", "killed",
    "corrupt_paused", "paused",
])
def test_health_never_ok_when_degraded(tmp_path, mutate):
    panel = _panel(tmp_path)
    if mutate == "degraded_notice":
        panel.degraded_notices.append("profile quarantined")
    elif mutate == "lock_error":
        panel.daemon_lock_error = "another daemon owns profile"
    elif mutate == "killed":
        panel.kill.trip()
    elif mutate == "corrupt_paused":
        panel.paused = "false"
    elif mutate == "paused":
        panel.daemon.pause()
    resp = _client(panel).get("/api/health")
    assert resp.status_code == 200  # liveness still answers
    body = resp.json()
    assert body["status"] != "ok", body
    if mutate == "paused":
        assert body["status"] == "paused"
        assert body["degraded"] is False
    elif mutate == "killed":
        assert body["status"] == "killed"
    else:
        assert body["degraded"] is True


def test_health_no_panel_is_honest_not_ok():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from friday.api.routes import status as status_routes
    ctx = NS(panel=None, panel_injected=False, memory=None,
             model_router=None, start_time=0.0)
    app = FastAPI()
    app.include_router(status_routes.build_router(
        ctx, lambda: None))
    body = TestClient(app).get("/api/health").json()
    assert body["status"] != "ok"
    assert body["degraded"] is True


def test_status_mode_degraded_not_idle(tmp_path):
    panel = _panel(tmp_path)
    panel.degraded_notices.append("inbox unreadable")
    body = _client(panel).get("/api/status", headers=H).json()
    assert body["online"] is False
    assert body["mode"] == "degraded"



@pytest.mark.parametrize("panel,expected", [
    (NS(kill=NS(tripped=False), paused=False,
        degraded_notices=[], daemon=None), ("ok", False)),
    (NS(kill=NS(tripped=False), paused=True,
        degraded_notices=[], daemon=None), ("paused", False)),
    (NS(kill=NS(tripped=True), paused=False,
        degraded_notices=[], daemon=None), ("killed", True)),
    (NS(kill=None, paused=False, degraded_notices=[],
        daemon=None), ("unknown", True)),
    (NS(kill=NS(tripped=False), paused=1,
        degraded_notices=[], daemon=None), ("unknown", True)),
    (NS(kill=NS(tripped=False), paused=False,
        degraded_notices=["x"], daemon=None),
     ("degraded", True)),
    (NS(kill=NS(tripped=False), paused=False,
        degraded_notices=[],
        daemon=NS(_tick_errors={"scheduler": {}},
                  _log_error="", _stop_failed=False,
                  running=True, state=lambda: "running")),
     ("degraded", True)),
    (NS(kill=NS(tripped=False), paused=False,
        degraded_notices=[],
        daemon=NS(_tick_errors={}, _log_error="disk",
                  _stop_failed=False, running=True,
                  state=lambda: "running")),
     ("degraded", True)),
])
def test_health_unit_variants(panel, expected):
    from friday.api.routes.status import _health
    assert _health(NS(panel=panel, memory=None)) == expected


def test_log_symlinked_backup_never_followed(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    target = tmp_path / "victim.txt"
    target.write_bytes(b"v" * 9000)
    (tmp_path / "daemon.log.1").symlink_to(target)
    (tmp_path / "daemon.log.7").symlink_to(target)
    logger = setup_daemon_logging(
        tmp_path, max_bytes=1024, backups=2)
    logger.info("hello")
    _flush_logs(logger)
    assert target.read_bytes() == b"v" * 9000
    assert not (tmp_path / "daemon.log.1").is_symlink()
    assert not (tmp_path / "daemon.log.7").exists()


def test_autostart_disabled_task_is_not_enabled():
    from friday.daemon.autostart import AutostartManager
    out = ("TaskName: \\JARVIS\nStatus: Disabled\n")
    manager = AutostartManager(
        runner=lambda argv: (0, out), platform_name="win32")
    status = manager.status("JARVIS")
    assert status["installed"] is True
    assert status["enabled"] is False
    assert status["state"] == "Disabled"
