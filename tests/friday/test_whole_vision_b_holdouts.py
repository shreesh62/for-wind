"""Whole-vision lane B holdouts: deep memory export/import,
scheduler/proactive gating, offline drill honesty, cloud
queue D1 acked_at auto-migration, profiles/toggles, EN/
Hinglish/Hindi/Marathi detection, written-vs-spoken text.
Fakes/tmp only; voice off (spoken-text code only), T21 gated,
no real API calls."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
ROOT = Path(__file__).resolve().parents[2]
NOW = 1_800_000_000.0


def _brain(tmp_path, name="p"):
    from friday.memory_brain.core import MemoryBrain
    return MemoryBrain(tmp_path / name, clock=lambda: NOW)


# ---------------------------------------------------------- memory
def test_memory_export_import_round_trip(tmp_path):
    src = _brain(tmp_path, "src")
    src.remember("Aunt Meera keeps the spare house key",
                 tier="people", explicit=True)
    src.remember("Train to Nashik leaves from platform 4",
                 tier="semantic", explicit=True)
    snap = src.export_items()
    assert snap["format"] == "jarvis-memory-export"
    assert snap["count"] == 2 and not snap["truncated"]
    dst = _brain(tmp_path, "dst")
    out = dst.import_items(snap)
    assert out["imported"] == 2, out
    texts = [i["text"] for i in
             dst.recall("who keeps the spare house key")["items"]]
    assert any("Meera" in t for t in texts)
    # Re-import is duplicate, not a second copy.
    again = dst.import_items(snap)
    assert again["imported"] == 0 and again["duplicate"] == 2


def test_memory_export_respects_consent_and_forget(tmp_path):
    mb = _brain(tmp_path)
    mb.remember("Cousin Rohan moved to Surat", explicit=True)
    mb.remember("Old landlord name is Verma", explicit=True)
    mb.forget(exact_text="Old landlord name is Verma")
    mb.set_consent("personal", False)
    snap = mb.export_items()
    assert snap["count"] == 0  # consent-off domain not exported
    mb.set_consent("personal", True)
    snap = mb.export_items()
    assert [i["text"] for i in snap["items"]] == \
        ["Cousin Rohan moved to Surat"]  # forgotten stays gone


def test_memory_import_cannot_resurrect_or_plant_secret(tmp_path):
    mb = _brain(tmp_path)
    mb.remember("Neighbour surname is Qureshi", explicit=True)
    snap = mb.export_items()
    mb.forget(exact_text="Neighbour surname is Qureshi")
    out = mb.import_items(snap)  # tombstone wins over snapshot
    assert out["imported"] == 0 and out["refused"] == 1
    evil = {"format": "jarvis-memory-export", "items": [
        {"text": "my password is hunter2secret",
         "tier": "semantic", "domain": "personal"},
        {"text": 42}, "junk",
        {"text": "Library card renews in March",
         "tier": "semantic", "domain": "personal",
         "expires_at": NOW - 10}]}  # already expired: refused
    out = mb.import_items(evil)
    assert out["imported"] == 0
    assert out["malformed"] == 2 and out["refused"] == 2
    with pytest.raises(ValueError):
        mb.import_items({"format": "other", "items": []})


def test_memory_recall_consolidate_privacy(tmp_path):
    mb = _brain(tmp_path)
    assert mb.remember("api key is sk-live-1234567890",
                       explicit=True)["status"] == "rejected"
    mb.remember("Dentist appointment is on Friday",
                tier="prospective", explicit=True)
    mb.remember("Dentist appointment is on Friday",
                tier="prospective", explicit=True)
    assert isinstance(mb.consolidate(), dict)
    items = mb.recall("dentist appointment")["items"]
    assert items and "Friday" in items[0]["text"]


# ------------------------------------------------- scheduler/proactive
def _sched(tmp_path, preset="limitless", runner=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    profile = Profile(user_name="Test User",
                      autonomy_preset=preset)
    sched = Scheduler(
        Path(tmp_path), ProfileGate(profile),
        runner=runner or (lambda j: {"status": "done"}),
        clock=lambda: NOW)
    sched.timezone_name = "Asia/Kolkata"
    return sched, profile


def test_scheduler_missed_run_once_not_burst(tmp_path):
    from friday.brain.scheduler import Job
    ran = []
    sched, _ = _sched(tmp_path,
                      runner=lambda j: ran.append(j.goal) or
                      {"status": "done"})
    sched.create(Job(goal="water the plants", kind="once",
                     run_at=NOW - 3 * 86400,
                     missed_policy="run_once"))
    sched.run_due(now=NOW)
    sched.run_due(now=NOW + 60)
    assert ran == ["water the plants"]  # once, never a burst


def test_proactive_toggle_off_blocks_scheduled_run(tmp_path):
    from friday.brain.scheduler import Job
    from friday.profile.model import AutonomyLevel
    ran = []
    sched, profile = _sched(
        tmp_path, runner=lambda j: ran.append(j.goal) or
        {"status": "done"})
    profile.set_level("proactive_scheduled", AutonomyLevel.OFF)
    sched.create(Job(goal="morning briefing", kind="once",
                     run_at=NOW - 60))
    results = sched.run_due(now=NOW)
    assert ran == []
    assert results  # outcome reported, not silently dropped


def test_scheduler_daily_dst_gap_and_month_end(tmp_path):
    from friday.brain.scheduler import _next_daily, _next_monthly
    import datetime
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    # 2027-03-14 spring forward: 02:30 does not exist.
    before = datetime.datetime(2027, 3, 13, 12, 0,
                               tzinfo=ny).timestamp()
    nxt = _next_daily("02:30", before, "America/New_York")
    local = datetime.datetime.fromtimestamp(nxt, ny)
    assert (local.month, local.day, local.hour) == (3, 14, 3)
    jan31 = datetime.datetime(2027, 1, 31, 12, 0,
                              tzinfo=ZoneInfo("Asia/Kolkata")
                              ).timestamp()
    feb = _next_monthly(31, "09:00", jan31, "Asia/Kolkata")
    local = datetime.datetime.fromtimestamp(
        feb, ZoneInfo("Asia/Kolkata"))
    assert (local.month, local.day) == (2, 28)


# ---------------------------------------------------------- offline
def test_offline_drill_honest_without_local_model():
    from friday.hardening.core import offline_drill
    out = offline_drill(local_model=False, queue_available=True)
    assert out["offline"] is True
    text = json.dumps(out).lower()
    assert "queue" in text  # queues honestly, never fakes


def test_local_cloud_queue_offline_enqueue_and_ack(tmp_path):
    from friday.cloudqueue import LocalQueue
    q = LocalQueue(tmp_path / "profile", clock=lambda: NOW)
    task = q.enqueue("research train timings", kind="gui",
                     idempotency_key="wv-b-1")
    again = q.enqueue("research train timings", kind="gui",
                      idempotency_key="wv-b-1")
    assert again.idempotency_key == task.idempotency_key  # idempotent while offline
    assert [t.idempotency_key for t in q.claim_ready_gui()] == \
        [task.idempotency_key]
    assert q.claim_ready_gui() == []  # exactly-once claim
    q.complete(task.idempotency_key, "done offline")
    assert q.pending_acks()
    assert q.mark_acked([task.idempotency_key]) >= 1
    done = q.get(task.idempotency_key)
    assert done.status == "done" and done.acked_at is not None


# ------------------------------------------------- cloud D1 migration
WORKER_OLD_SCHEMA = r"""
import worker from "__WORKER__";
import { createHmac, createHash } from "node:crypto";
const SECRET = "k7Qx9mZ2vR8tY4wN6pL3sD5fH1jK9xQ2";
// Pre-ack deployment: tasks table WITHOUT acked_at.
let columns = ["idempotency_key","device_id","goal","kind",
  "payload","payload_hash","status","created_at","expires_at",
  "version","prepared_result"];
let alters = 0;
const tasks = []; const nonces = new Set();
function stmt(sql) {
  let binds = [];
  return {
    bind(...a) { binds = a; return this; },
    async first() {
      if (sql.includes("FROM tasks WHERE idempotency_key")) {
        if (!columns.includes("acked_at"))
          throw new Error("no such column: acked_at");
        return tasks.find(
          (t) => t.idempotency_key === binds[0]) || null;
      }
      return null;
    },
    async all() {
      if (sql.startsWith("PRAGMA table_info")) {
        return { results: columns.map((name) => ({ name })) };
      }
      if (!columns.includes("acked_at"))
        throw new Error("no such column: acked_at");
      return { results: tasks.filter(
        (t) => t.acked_at == null) };
    },
    async run() {
      if (sql.startsWith("ALTER TABLE tasks ADD COLUMN")) {
        alters++; columns.push("acked_at");
        for (const t of tasks) t.acked_at = null;
        return { meta: { changes: 0 } };
      }
      if (sql.startsWith("INSERT INTO nonces")) {
        if (nonces.has(binds[0])) return { meta: { changes: 0 } };
        nonces.add(binds[0]); return { meta: { changes: 1 } };
      }
      if (sql.startsWith("INSERT INTO tasks")) {
        const [key, device, goal, kind, payload, hash, now,
               expires, version] = binds;
        tasks.push({ idempotency_key: key, device_id: device,
          goal, kind, payload, payload_hash: hash,
          status: "queued_cloud", created_at: now,
          expires_at: expires, version, prepared_result: "",
          acked_at: null });
        return { meta: { changes: 1 } };
      }
      if (sql.startsWith("UPDATE tasks SET acked_at")) {
        const [ackedAt, outcome, key, device] = binds;
        const t = tasks.find((x) =>
          x.idempotency_key === key && x.device_id === device);
        if (!t) return { meta: { changes: 0 } };
        if (t.acked_at == null) t.acked_at = ackedAt;
        if (["queued_cloud","prepared","ready_gui"]
            .includes(t.status)) t.status = outcome;
        return { meta: { changes: 1 } };
      }
      return { meta: { changes: 1 } };
    },
  };
}
const env = { JARVIS_QUEUE_SECRET: SECRET,
              DB: { prepare: (sql) => stmt(sql) } };
let n = 0;
async function call(method, path, obj) {
  const bodyText = method === "GET" ? "{}" : JSON.stringify(obj);
  const ts = String(Math.floor(Date.now() / 1000));
  const nonce = "nonce-wvb-" + (++n) + "-padpad";
  const bodyHash = createHash("sha256").update(bodyText)
    .digest("hex");
  const canonical = ["v2", "dev-a", method, path, ts, nonce,
                     bodyHash].join("\n");
  const sig = createHmac("sha256", SECRET).update(canonical)
    .digest("hex");
  const req = new Request("https://queue.example" + path, {
    method,
    headers: { "x-jarvis-device": "dev-a",
      "x-jarvis-timestamp": ts, "x-jarvis-nonce": nonce,
      "x-jarvis-signature": sig,
      "content-type": "application/json" },
    body: method === "GET" ? undefined : bodyText });
  const resp = await worker.fetch(req, env);
  return { status: resp.status, body: await resp.json() };
}
const hash = createHash("sha256").update(
  '{"goal":"open notes","kind":"gui","payload":{}}')
  .digest("hex");
const created = await call("POST", "/v1/tasks", {
  idempotency_key: "wv-b-old-1", goal: "open notes",
  kind: "gui", payload: {}, payload_hash: hash,
  expires_at: Math.floor(Date.now() / 1000) + 3600 });
const dup = await call("POST", "/v1/tasks", {
  idempotency_key: "wv-b-old-1", goal: "open notes",
  kind: "gui", payload: {}, payload_hash: hash,
  expires_at: Math.floor(Date.now() / 1000) + 3600 });
const ack = await call("POST", "/v1/tasks/ack", {
  acks: [{ idempotency_key: "wv-b-old-1", outcome: "done" }] });
const ack2 = await call("POST", "/v1/tasks/ack", {
  acks: [{ idempotency_key: "wv-b-old-1", outcome: "failed" }] });
console.log(JSON.stringify({ created, dup, ack, ack2, alters,
  finalStatus: tasks[0].status,
  acked: tasks[0].acked_at != null }));
"""


def test_worker_migrates_pre_ack_d1_schema(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node not available")
    harness = tmp_path / "old_schema.mjs"
    harness.write_text(WORKER_OLD_SCHEMA.replace(
        "__WORKER__",
        (ROOT / "cloudflare-queue" / "worker.js").as_uri()),
        encoding="utf-8")
    proc = subprocess.run(["node", str(harness)],
                          capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["alters"] == 1  # migrated once, then cached
    assert out["created"]["status"] == 201
    assert out["dup"]["body"]["duplicate"] is True
    assert out["ack"]["body"]["acked"] == ["wv-b-old-1"]
    assert out["acked"] is True
    assert out["finalStatus"] == "done"  # re-ack keeps outcome


# ------------------------------------------------- profiles / toggles
def test_toggle_floors_voice_off_payments_ask(tmp_path):
    from friday.profile import Profile
    from friday.profile.model import AutonomyLevel, TOGGLES
    for preset in ("cautious", "balanced", "limitless"):
        p = Profile(user_name="Test User",
                    autonomy_preset=preset)
        assert p.level("voice_listening") == AutonomyLevel.OFF
        assert p.level("shopping_payments") == AutonomyLevel.ASK
        assert set(TOGGLES) >= {"browser", "email", "files",
                                "messaging", "coding",
                                "proactive_scheduled",
                                "system_control"}
    p = Profile(user_name="Test User")
    p.set_enabled("voice_listening", True)
    p.apply_preset("cautious")  # explicit mic choice survives
    assert p.explicitly_enabled("voice_listening")
    with pytest.raises((ValueError, KeyError)):
        p.set_enabled("voice_listening", "false")  # no coercion


def test_profile_export_import_strips_authority(tmp_path):
    from friday.profile import Profile, ProfileStore
    from friday.profile.model import AutonomyLevel
    store = ProfileStore(tmp_path / "profiles")
    p = Profile(user_name="Test User",
                autonomy_preset="limitless")
    p.set_enabled("voice_listening", True)
    store.create(p)
    dest = tmp_path / "export.toml"
    store.export_profile(p.user_name, dest)
    store2 = ProfileStore(tmp_path / "profiles2")
    imported = store2.import_profile(dest)
    assert imported.autonomy_preset != "limitless"
    assert not imported.explicitly_enabled("voice_listening")
    assert all(int(v) <= int(AutonomyLevel.ASK)
               for v in imported.toggle_levels.values())


# ---------------------------------------------------------- languages
@pytest.mark.parametrize("text,lang", [
    ("open the calculator please", "en"),
    ("calculator kholo aur hisaab karo", "hinglish"),
    ("calculator ughad ani hishob kar", "mr-roman"),
    ("कॅल्क्युलेटर उघड आणि हिशोब कर", "mr-devanagari"),
    ("कैलकुलेटर खोलो और हिसाब करो", "hi-devanagari"),
    ("mala udya athavna kar", "mr-roman"),
    ("mujhe kal yaad dilana", "hinglish"),
])
def test_language_detection_four_languages(text, lang):
    from friday.conversation.parser import detect_language
    assert detect_language(text) == lang


def test_explicit_language_request_beats_question_language():
    from friday.conversation.parser import (
        explicit_language_request)
    assert explicit_language_request(
        "marathi madhe sang, why is the sky blue") == "mr-roman"
    assert explicit_language_request(
        "hindi mein batao, he kay ahe") == "hinglish"


# ------------------------------------------------- written vs spoken
@pytest.mark.parametrize("written,spoken", [
    ("battery 3h 45m left", "battery 3 hours 45 minutes left"),
    ("wait 30s then go", "wait 30 seconds then go"),
    ("in 2h", "in 2 hours"),
    ("5m tall", "5 metres tall"),  # bare m stays metres
    ("run 5m 20s", "run 5 minutes 20 seconds"),
    ("screen ratio 16:9", "screen ratio 16 to 9"),
    ("meet at 5:30 pm", "meet at 5 30 pm"),
    ("file notes.txt ready", "file notes dot txt ready"),
    ("disk 1 TB free", "disk 1 terabytes free"),
    ("total ₹1,25,000 at 12.5%",
     "total rupees 125000 at 12 point 5 percent"),
])
def test_spoken_text_differs_from_written(written, spoken):
    from friday.voice.interfaces import verbalize_for_speech
    assert verbalize_for_speech(written) == spoken


def test_spoken_never_reads_secrets_or_links():
    from friday.voice.interfaces import verbalize_for_speech
    out = verbalize_for_speech(
        "password: hunter2secret see https://example.com/x_y")
    assert "hunter2" not in out and "example" not in out
