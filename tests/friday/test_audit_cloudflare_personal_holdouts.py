"""Audit P1 holdouts: Cloudflare worker auth + personal routing.

Worker JS is executed under node with a fake D1 (no network, no
real secret): device-swap, hash recompute, atomic nonce,
device-scoped idempotency, cursor pagination past 100 rows.
Personal routing: sensitivity is max over everything sent.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from friday.cloudqueue.core import payload_hash
from friday.conversation.answers import (
    build_answer_messages, contains_personal_content,
    is_personal_question)

ROOT = Path(__file__).resolve().parents[2]

NODE_HARNESS = r"""
import worker from "__WORKER__";
import { createHmac, createHash } from "node:crypto";

const SECRET = "k7Qx9mZ2vR8tY4wN6pL3sD5fH1jK9xQ2";
const tasks = [];
const nonces = new Set();
function stmt(sql) {
  let binds = [];
  return {
    bind(...a) { binds = a; return this; },
    async first() {
      if (sql.includes("FROM tasks WHERE idempotency_key")) {
        return tasks.find((t) => t.idempotency_key === binds[0]) || null;
      }
      return null;
    },
    async all() {
      // listTasks query
      const [device, after, after2, afterKey, limit] = binds;
      const rows = tasks.filter((t) =>
        t.device_id === device &&
        ["queued_cloud","prepared","ready_gui"].includes(t.status) &&
        (t.created_at > after ||
         (t.created_at === after2 &&
          t.idempotency_key > afterKey)))
        .sort((a,b) => a.created_at - b.created_at ||
          (a.idempotency_key < b.idempotency_key ? -1 : 1))
        .slice(0, limit);
      return { results: rows };
    },
    async run() {
      if (sql.startsWith("INSERT INTO nonces")) {
        if (nonces.has(binds[0])) return { meta: { changes: 0 } };
        nonces.add(binds[0]);
        return { meta: { changes: 1 } };
      }
      if (sql.startsWith("INSERT INTO tasks")) {
        const [key, device, goal, kind, payload, hash, now,
               expires, version] = binds;
        if (tasks.some((t) => t.idempotency_key === key)) {
          throw new Error("UNIQUE constraint failed");
        }
        tasks.push({ idempotency_key: key, device_id: device,
          goal, kind, payload, payload_hash: hash,
          status: "queued_cloud", created_at: now,
          expires_at: expires, version, prepared_result: "" });
        return { meta: { changes: 1 } };
      }
      if (sql.includes("SET status = 'expired'")) {
        for (const t of tasks) {
          if (t.expires_at < binds[0] &&
              ["queued_cloud","prepared","ready_gui"]
                .includes(t.status)) t.status = "expired";
        }
      }
      return { meta: { changes: 1 } };
    },
  };
}
const env = { JARVIS_QUEUE_SECRET: SECRET,
              DB: { prepare: (sql) => stmt(sql) } };

function canonicalJson(v) {
  if (v === null || typeof v !== "object") return JSON.stringify(v);
  if (Array.isArray(v)) return "[" + v.map(canonicalJson).join(",") + "]";
  return "{" + Object.keys(v).sort().map(
    (k) => JSON.stringify(k) + ":" + canonicalJson(v[k])).join(",") + "}";
}
function hashOf(goal, kind, payload) {
  return createHash("sha256").update(
    canonicalJson({ goal, kind, payload })).digest("hex");
}
let nonceCounter = 0;
function sign(device, method, path, bodyText, nonce) {
  const ts = String(Math.floor(Date.now() / 1000));
  nonce = nonce || ("nonce-" + (++nonceCounter) + "-padpadpad");
  const bodyHash = createHash("sha256").update(bodyText).digest("hex");
  const canonical = ["v2", device, method, path, ts, nonce,
                     bodyHash].join("\n");
  const sig = createHmac("sha256", SECRET).update(canonical)
    .digest("hex");
  return { "x-jarvis-device": device, "x-jarvis-timestamp": ts,
           "x-jarvis-nonce": nonce, "x-jarvis-signature": sig,
           "content-type": "application/json" };
}
async function call(device, method, path, obj, opts = {}) {
  const bodyText = method === "GET" ? "{}" : JSON.stringify(obj);
  const headers = sign(opts.signAs || device, method, path,
                       bodyText, opts.nonce);
  if (opts.headerDevice) headers["x-jarvis-device"] = opts.headerDevice;
  const req = new Request("https://queue.example" + path, {
    method, headers,
    body: method === "GET" ? undefined : bodyText });
  const resp = await worker.fetch(req, env);
  return { status: resp.status, body: await resp.json() };
}
const out = {};
const future = Date.now() / 1000 + 86400;
function taskBody(key, goal, payload = {}) {
  return { idempotency_key: key, goal, kind: "gui", payload,
           payload_hash: hashOf(goal, "gui", payload),
           expires_at: future, version: 1 };
}
// create ok
out.create = await call("dev-a", "POST", "/v1/tasks",
                        taskBody("k1", "open notes"));
// device swap: signed as dev-a, header claims dev-b
out.swap = await call("dev-b", "GET", "/v1/tasks?device=dev-b",
                      null, { signAs: "dev-a", headerDevice: "dev-b" });
// hash not recomputed before: wrong/empty hash must reject
const bad = taskBody("k2", "real goal"); bad.payload_hash = "0".repeat(64);
out.badHash = await call("dev-a", "POST", "/v1/tasks", bad);
const empty = taskBody("k3", "real goal"); empty.payload_hash = "";
out.emptyHash = await call("dev-a", "POST", "/v1/tasks", empty);
// duplicate same device: minimal row, no goal leak
out.dup = await call("dev-a", "POST", "/v1/tasks",
                     taskBody("k1", "open notes"));
// other device same key: conflict, no row leak
out.otherDevice = await call("dev-b", "POST", "/v1/tasks",
                             taskBody("k1", "open notes"));
// nonce replay: same signed nonce twice
const n = "replay-nonce-123456";
out.first = await call("dev-a", "GET", "/v1/tasks?device=dev-a",
                       null, { nonce: n });
out.replay = await call("dev-a", "GET", "/v1/tasks?device=dev-a",
                        null, { nonce: n });
// pagination: 105 more tasks, then walk cursors
for (let i = 0; i < 105; i++) {
  await call("dev-a", "POST", "/v1/tasks",
             taskBody("p" + String(i).padStart(3, "0"), "task " + i));
}
let seen = [], cursor = "", pages = 0;
do {
  const path = "/v1/tasks?device=dev-a" +
    (cursor ? "&cursor=" + encodeURIComponent(cursor) : "");
  const page = await call("dev-a", "GET", path, null);
  seen.push(...page.body.tasks.map((t) => t.idempotency_key));
  cursor = page.body.next_cursor || "";
  pages++;
} while (cursor && pages < 10);
out.pageCount = pages;
out.seenCount = seen.length;
out.seenUnique = new Set(seen).size;
out.hashVector = hashOf("मम्मी को message", "gui",
  { n: 1, a: [1, 2.5], b: { x: "हिंदी" } });
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_worker_auth_hash_nonce_pagination(tmp_path):
    harness = tmp_path / "harness.mjs"
    harness.write_text(NODE_HARNESS.replace(
        "__WORKER__",
        (ROOT / "cloudflare-queue" / "worker.js").as_uri()),
        encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness)], capture_output=True, text=True,
        encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["create"]["status"] == 201
    assert out["swap"]["status"] == 401          # device is signed
    assert out["badHash"]["status"] == 422       # hash recomputed
    assert out["emptyHash"]["status"] == 422
    assert out["dup"]["status"] == 200
    assert "goal" not in json.dumps(out["dup"]["body"])
    assert out["otherDevice"]["status"] == 409
    assert "goal" not in json.dumps(out["otherDevice"]["body"])
    assert out["first"]["status"] == 200
    assert out["replay"]["status"] == 401        # atomic nonce claim
    assert out["seenCount"] == 106               # k1 + 105, no wedge
    assert out["seenUnique"] == 106
    assert out["pageCount"] == 2
    # cross-language canonical hash vector (Devanagari, float 1.0)
    assert out["hashVector"] == payload_hash(
        "मम्मी को message", "gui",
        {"n": 1.0, "a": [1, 2.5], "b": {"x": "हिंदी"}})


def test_personal_identifier_and_first_person():
    for text in ("upi id kya hai", "pin kya hai",
                 "card number kya hai", "janamdin kab hai",
                 "blood report kya aaya", "my diagnosis kya hai",
                 "I feel anxious and cannot sleep, kya karu",
                 "main bimar hun, dawai kab lun",
                 "where am i right now"):
        assert is_personal_question(text) is True, text
    for text in ("what is a upi id", "pin kaise badlu",
                 "credit score kaise improve karu"):
        assert is_personal_question(text) is False, text


def test_personal_transform_supplied_content():
    assert is_personal_question(
        "translate this note: main kal ghar nahi aa paunga, "
        "mummy ko bata dena please")
    assert is_personal_question(
        "explain this letter and tell me what to reply")
    assert not is_personal_question(
        "translate 'good morning' to hindi")


def test_sensitivity_max_over_everything_sent():
    # public follow-up, personal prior answer
    _m, sens, _l = build_answer_messages(
        "aur batao", prev=("exam kab hai",
                           "Your exam is on 15 March"))
    assert sens == "personal"
    # public question, personal previous_answer on retry
    _m, sens, _l = build_answer_messages(
        "what is photosynthesis", correction="retry",
        previous_answer="Your address is in Thane, exam 15 March")
    assert sens == "personal"
    # memory context attached forces personal
    _m, sens, _l = build_answer_messages(
        "what is photosynthesis",
        memory_context="exam on 15 March")
    assert sens == "personal"
    # stored provenance inherits
    _m, sens, _l = build_answer_messages(
        "aur batao", prev=("hello", "hi", "personal"))
    assert sens == "personal"
    # genuinely public stays public
    _m, sens, _l = build_answer_messages(
        "aur batao", prev=("what is photosynthesis",
                           "Plants make food from sunlight",
                           "public"))
    assert sens == "public"


def test_contains_personal_content_declarative():
    assert contains_personal_content("Your exam is on 15 March")
    assert contains_personal_content("salary 50000 hai")
    assert contains_personal_content("mail me at a@b.example.com")
    assert not contains_personal_content(
        "Plants make food from sunlight and water")


def test_planner_memory_forces_personal():
    import asyncio

    from friday.brain.planner import GoalPlanner
    from friday.brain.providers import PrivacyClass

    class Router:
        def __init__(self):
            self.seen = None

        async def complete(self, prompt, *, privacy, capability,
                           system_prompt=""):
            self.seen = privacy
            class R:
                text = '{"rationale":"x","steps":[{"action":"open",' \
                       '"target":"https://example.com","text":"",' \
                       '"expect":"page"}]}'
            return R()

    router = Router()
    planner = GoalPlanner(privacy_router=router)
    plan = asyncio.run(planner.plan(
        "research photosynthesis for a school project xyzzy",
        memory_context="exam on 15 March at home"))
    assert router.seen is PrivacyClass.PERSONAL
    assert plan.privacy is PrivacyClass.PERSONAL


def test_router_boundary_upgrade():
    from friday.wiring import upgrade_sensitivity
    assert upgrade_sensitivity("public", [
        {"role": "system", "content": "exam kab hai"},
        {"role": "user", "content": "what is photosynthesis"},
    ]) == "public"
    assert upgrade_sensitivity("public", [
        {"role": "user", "content": "mera exam kab hai"},
    ]) == "personal"
    assert upgrade_sensitivity("personal", [
        {"role": "user", "content": "hello"},
    ]) == "personal"
