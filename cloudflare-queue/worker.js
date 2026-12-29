// JARVIS laptop-off queue — Cloudflare Worker (slice 7 scaffold).
//
// Role: hold/prepare/research tasks while the laptop is off. GUI
// work is NEVER executed here; it is marked ready_gui and the
// desktop executes it on wake through the same operator pipeline
// and broad toggles. This Worker never holds passwords, browser
// sessions or master keys — only task descriptions and an HMAC
// queue secret (Worker secret, set with `wrangler secret put`,
// never in wrangler.toml or git). Optionally pin allowed devices
// with JARVIS_ALLOWED_DEVICES="device-1,device-2".
//
// Auth v2: HMAC-SHA256 over
// v2\ndevice\nmethod\npath\ntimestamp\nnonce\nsha256(body),
// 5-minute window, atomic nonce claim. The device id is inside
// the signature (v1 left it unsigned and impersonable).
// payload_hash is recomputed server-side from the canonical form
// shared with friday/cloudqueue/core.py; a supplied hash that is
// empty or mismatched is rejected, never trusted. Idempotency is
// scoped per device; duplicates return no other device's row.
// List returns actionable statuses only, cursor-paginated, so
// terminal rows can never starve newer work.

const MAX_BODY_BYTES = 64 * 1024;
const MAX_GOAL_CHARS = 2000; // matches local queue + panel cap
const WINDOW_SECONDS = 300;
const KINDS = ["prepare", "research", "gui"];
const PAGE = 100;

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff" },
  });
}

async function sha256Hex(text) {
  const digest = await crypto.subtle.digest(
    "SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)]
    .map((b) => b.toString(16).padStart(2, "0")).join("");
}

// Canonical JSON mirrored in friday/cloudqueue/core.py
// _canonical_json: sorted keys, compact, integral numbers bare.
function canonicalJson(value, depth = 0) {
  if (depth > 32) throw new Error("payload too deeply nested");
  if (value === null || typeof value !== "object") {
    if (typeof value === "number" && !Number.isFinite(value)) {
      throw new Error("non-finite number in payload");
    }
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return "[" + value.map(
      (v) => canonicalJson(v, depth + 1)).join(",") + "]";
  }
  const keys = Object.keys(value).sort();
  return "{" + keys.map(
    (k) => JSON.stringify(k) + ":" +
      canonicalJson(value[k], depth + 1),
  ).join(",") + "}";
}

// Goal normalisation mirrored from friday/cloudqueue/core.py
// payload_hash: collapse whitespace, casefold, strip
// trailing .!? -- in that order. Hashing the raw goal made
// every case/whitespace variant a payload_hash mismatch.
// JS toLowerCase is not Python casefold (ß->ss, ſ->s,
// ligatures, final sigma ς->σ, Cherokee, Greek symbols):
// CASEFOLD_FIX maps every post-lowercase character whose
// casefold differs, so both sides hash identically.
function normalizeGoal(goal) {
  const CASEFOLD_FIX = {"µ":"μ","ß":"ss","ŉ":"ʼn","ſ":"s","ǰ":"ǰ","ͅ":"ι","ΐ":"ΐ","ΰ":"ΰ","ς":"σ","ϐ":"β","ϑ":"θ","ϕ":"φ","ϖ":"π","ϰ":"κ","ϱ":"ρ","ϵ":"ε","և":"եւ","ᏸ":"Ᏸ","ᏹ":"Ᏹ","ᏺ":"Ᏺ","ᏻ":"Ᏻ","ᏼ":"Ᏼ","ᏽ":"Ᏽ","ᲀ":"в","ᲁ":"д","ᲂ":"о","ᲃ":"с","ᲄ":"т","ᲅ":"т","ᲆ":"ъ","ᲇ":"ѣ","ᲈ":"ꙋ","ẖ":"ẖ","ẗ":"ẗ","ẘ":"ẘ","ẙ":"ẙ","ẚ":"aʾ","ẛ":"ṡ","ὐ":"ὐ","ὒ":"ὒ","ὔ":"ὔ","ὖ":"ὖ","ᾀ":"ἀι","ᾁ":"ἁι","ᾂ":"ἂι","ᾃ":"ἃι","ᾄ":"ἄι","ᾅ":"ἅι","ᾆ":"ἆι","ᾇ":"ἇι","ᾐ":"ἠι","ᾑ":"ἡι","ᾒ":"ἢι","ᾓ":"ἣι","ᾔ":"ἤι","ᾕ":"ἥι","ᾖ":"ἦι","ᾗ":"ἧι","ᾠ":"ὠι","ᾡ":"ὡι","ᾢ":"ὢι","ᾣ":"ὣι","ᾤ":"ὤι","ᾥ":"ὥι","ᾦ":"ὦι","ᾧ":"ὧι","ᾲ":"ὰι","ᾳ":"αι","ᾴ":"άι","ᾶ":"ᾶ","ᾷ":"ᾶι","ι":"ι","ῂ":"ὴι","ῃ":"ηι","ῄ":"ήι","ῆ":"ῆ","ῇ":"ῆι","ῒ":"ῒ","ΐ":"ΐ","ῖ":"ῖ","ῗ":"ῗ","ῢ":"ῢ","ΰ":"ΰ","ῤ":"ῤ","ῦ":"ῦ","ῧ":"ῧ","ῲ":"ὼι","ῳ":"ωι","ῴ":"ώι","ῶ":"ῶ","ῷ":"ῶι","ꭰ":"Ꭰ","ꭱ":"Ꭱ","ꭲ":"Ꭲ","ꭳ":"Ꭳ","ꭴ":"Ꭴ","ꭵ":"Ꭵ","ꭶ":"Ꭶ","ꭷ":"Ꭷ","ꭸ":"Ꭸ","ꭹ":"Ꭹ","ꭺ":"Ꭺ","ꭻ":"Ꭻ","ꭼ":"Ꭼ","ꭽ":"Ꭽ","ꭾ":"Ꭾ","ꭿ":"Ꭿ","ꮀ":"Ꮀ","ꮁ":"Ꮁ","ꮂ":"Ꮂ","ꮃ":"Ꮃ","ꮄ":"Ꮄ","ꮅ":"Ꮅ","ꮆ":"Ꮆ","ꮇ":"Ꮇ","ꮈ":"Ꮈ","ꮉ":"Ꮉ","ꮊ":"Ꮊ","ꮋ":"Ꮋ","ꮌ":"Ꮌ","ꮍ":"Ꮍ","ꮎ":"Ꮎ","ꮏ":"Ꮏ","ꮐ":"Ꮐ","ꮑ":"Ꮑ","ꮒ":"Ꮒ","ꮓ":"Ꮓ","ꮔ":"Ꮔ","ꮕ":"Ꮕ","ꮖ":"Ꮖ","ꮗ":"Ꮗ","ꮘ":"Ꮘ","ꮙ":"Ꮙ","ꮚ":"Ꮚ","ꮛ":"Ꮛ","ꮜ":"Ꮜ","ꮝ":"Ꮝ","ꮞ":"Ꮞ","ꮟ":"Ꮟ","ꮠ":"Ꮠ","ꮡ":"Ꮡ","ꮢ":"Ꮢ","ꮣ":"Ꮣ","ꮤ":"Ꮤ","ꮥ":"Ꮥ","ꮦ":"Ꮦ","ꮧ":"Ꮧ","ꮨ":"Ꮨ","ꮩ":"Ꮩ","ꮪ":"Ꮪ","ꮫ":"Ꮫ","ꮬ":"Ꮬ","ꮭ":"Ꮭ","ꮮ":"Ꮮ","ꮯ":"Ꮯ","ꮰ":"Ꮰ","ꮱ":"Ꮱ","ꮲ":"Ꮲ","ꮳ":"Ꮳ","ꮴ":"Ꮴ","ꮵ":"Ꮵ","ꮶ":"Ꮶ","ꮷ":"Ꮷ","ꮸ":"Ꮸ","ꮹ":"Ꮹ","ꮺ":"Ꮺ","ꮻ":"Ꮻ","ꮼ":"Ꮼ","ꮽ":"Ꮽ","ꮾ":"Ꮾ","ꮿ":"Ꮿ","ﬀ":"ff","ﬁ":"fi","ﬂ":"fl","ﬃ":"ffi","ﬄ":"ffl","ﬅ":"st","ﬆ":"st","ﬓ":"մն","ﬔ":"մե","ﬕ":"մի","ﬖ":"վն","ﬗ":"մխ"};
  return goal.split(/\s+/u).filter(Boolean).join(" ")
    .toLowerCase()
    .replace(/[\s\S]/gu, (c) => CASEFOLD_FIX[c] || c)
    .replace(/[.?!]+$/u, "");
}

async function payloadHash(goal, kind, payload) {
  return sha256Hex(canonicalJson(
    { goal: normalizeGoal(goal), kind, payload }));
}

async function verifySignature(request, env, bodyText, url) {
  const device = request.headers.get("x-jarvis-device") || "";
  const ts = request.headers.get("x-jarvis-timestamp") || "";
  const nonce = request.headers.get("x-jarvis-nonce") || "";
  const sig = request.headers.get("x-jarvis-signature") || "";
  // Device/nonce enter the newline-joined canonical string, so
  // they are restricted to a charset with no separators/control
  // characters; the timestamp is canonical decimal seconds.
  if (!/^[A-Za-z0-9._-]{1,128}$/.test(device) ||
      !/^[A-Za-z0-9._-]{16,128}$/.test(nonce) ||
      !/^[0-9]{1,12}$/.test(ts) ||
      !/^[0-9a-f]{64}$/.test(sig)) return null;
  const tsNum = Number(ts);
  if (!Number.isFinite(tsNum) ||
      Math.abs(Date.now() / 1000 - tsNum) > WINDOW_SECONDS) {
    return null;
  }
  const secret = env.JARVIS_QUEUE_SECRET;
  const secretLow = typeof secret === "string"
    ? secret.toLowerCase() : "";
  if (typeof secret !== "string" || secret.length < 32 ||
      /[\u0000-\u0020\u007f]/.test(secret) ||
      new Set(secret).size < 8 ||
      ["REPLACE", "change-me", "change_me", "changeme",
       "placeholder", "example", "your-secret", "your_secret",
       "todo", "password", "letmein", "qwerty"].some(
        (m) => secretLow.includes(m.toLowerCase()))) return null;
  // Repeated/sequential secrets are guessable at any length.
  for (let period = 1; period <= 8; period++) {
    const unit = secret.slice(0, period);
    if (unit.repeat(Math.ceil(secret.length / period))
        .slice(0, secret.length) === secret) return null;
  }
  let run = 1;
  for (let i = 1; i < secret.length; i++) {
    run = secret.charCodeAt(i) - secret.charCodeAt(i - 1) === 1
      ? run + 1 : 1;
    if (run >= 10) return null;
  }
  const allowed = String(env.JARVIS_ALLOWED_DEVICES || "")
    .split(",").map((s) => s.trim()).filter(Boolean);
  if (allowed.length && !allowed.includes(device)) return null;
  const canonical = ["v2", device, request.method,
    url.pathname + url.search, ts, nonce,
    await sha256Hex(bodyText)].join("\n");
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign(
    "HMAC", key, new TextEncoder().encode(canonical));
  const expected = [...new Uint8Array(mac)]
    .map((b) => b.toString(16).padStart(2, "0")).join("");
  let diff = expected.length ^ sig.length;
  for (let i = 0; i < Math.min(expected.length, sig.length); i++) {
    diff |= expected.charCodeAt(i) ^ sig.charCodeAt(i);
  }
  if (diff !== 0) return null;
  // Atomic nonce claim: check-then-insert raced and the loser
  // 500'd on the primary key; ON CONFLICT DO NOTHING + changes
  // makes exactly one claimant win and replays a clean 401.
  const claim = await env.DB.prepare(
    "INSERT INTO nonces (nonce, seen_at) VALUES (?, ?) " +
    "ON CONFLICT(nonce) DO NOTHING")
    .bind(nonce, Math.floor(Date.now() / 1000)).run();
  const changes = claim && claim.meta ? claim.meta.changes : 0;
  if (changes !== 1) return null; // replay/corrupt claim
  return device;
}

// Pre-ack deployments have a tasks table without acked_at;
// every query below names it, so such a deployment 500s on
// every call until a human runs the ALTER by hand. Migrate
// in place instead: once per isolate/DB, inspect the table
// and add the column if (and only if) the table exists
// without it. A missing table is left to schema.sql -- the
// queries then fail honestly rather than inventing schema.
const _schemaReady = new WeakMap();
function ensureSchema(env) {
  const db = env && env.DB;
  if (!db || typeof db.prepare !== "function") {
    return Promise.resolve();
  }
  let pending = _schemaReady.get(db);
  if (!pending) {
    pending = (async () => {
      const listed = await db.prepare(
        "PRAGMA table_info(tasks)").bind().all();
      const rows = listed && Array.isArray(listed.results)
        ? listed.results : [];
      const names = rows.map((r) => r && r.name)
        .filter((n) => typeof n === "string");
      if (!names.length || names.includes("acked_at")) return;
      try {
        await db.prepare(
          "ALTER TABLE tasks ADD COLUMN acked_at REAL").bind().run();
      } catch (err) {
        // A concurrent isolate may have added it first; that
        // is success, anything else still fails the request.
        const again = await db.prepare(
          "PRAGMA table_info(tasks)").bind().all();
        const now = again && Array.isArray(again.results)
          ? again.results.map((r) => r && r.name) : [];
        if (!now.includes("acked_at")) throw err;
      }
    })();
    _schemaReady.set(db, pending);
    // A failed migration must not poison the isolate: the
    // next request retries instead of replaying the failure.
    pending.catch(() => {
      if (_schemaReady.get(db) === pending) {
        _schemaReady.delete(db);
      }
    });
  }
  return pending;
}

async function createTask(request, env, device, bodyText) {
  let body;
  try {
    body = JSON.parse(bodyText);
  } catch {
    return json({ error: "invalid json" }, 400);
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return json({ error: "bad task" }, 422);
  }
  // Strict JSON types: coercing 123/true/{} into strings/numbers
  // accepted tasks the client never actually sent.
  if (typeof body.idempotency_key !== "string" ||
      typeof body.goal !== "string" ||
      typeof body.kind !== "string" ||
      typeof body.payload_hash !== "string" ||
      typeof body.expires_at !== "number" ||
      (body.version !== undefined &&
        (!Number.isInteger(body.version) ||
         body.version < 1 || body.version > 1000)) ||
      (body.payload !== undefined &&
        (typeof body.payload !== "object" ||
         body.payload === null || Array.isArray(body.payload)))) {
    return json({ error: "bad task" }, 422);
  }
  const key = body.idempotency_key;
  const goal = body.goal.trim();
  const kind = body.kind;
  const payloadObj = body.payload || {};
  // Key charset excludes the cursor separator '|' and any
  // whitespace/control that would break pagination or logs.
  if (!/^[A-Za-z0-9._-]{1,128}$/.test(key) || !goal ||
      /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(goal) ||
      [...goal].length > MAX_GOAL_CHARS || !KINDS.includes(kind)) {
    return json({ error: "bad task" }, 422);
  }
  const now = Date.now() / 1000;
  // Expiry bounds tolerate the same clock skew auth does
  // (WINDOW_SECONDS): a client a few minutes behind sends a
  // short-TTL expiry already past by this clock, and one a
  // few minutes ahead sends a 30d expiry just past the cap.
  // Refusing those lost locally-live work; clamp the stored
  // expiry into [now, now+30d] instead.  Far past/future is
  // still refused.
  if (!Number.isFinite(body.expires_at) || !body.expires_at ||
      body.expires_at < now - WINDOW_SECONDS ||
      body.expires_at > now + 30 * 86400 + WINDOW_SECONDS) {
    return json({ error: "bad expiry" }, 422);
  }
  const expiresAt = Math.min(
    Math.max(body.expires_at, now + 60), now + 30 * 86400);
  // Recompute, never trust: a supplied hash that disagrees with
  // the actual goal/kind/payload is a client bug or tampering.
  let hash;
  try {
    hash = await payloadHash(goal, kind, payloadObj);
  } catch {
    return json({ error: "bad payload" }, 422);
  }
  const supplied = body.payload_hash;
  if (supplied !== hash) {
    return json({ error: "payload_hash mismatch" }, 422);
  }
  const payload = JSON.stringify(payloadObj);
  const existing = await env.DB.prepare(
    "SELECT device_id, payload_hash, status, acked_at " +
    "FROM tasks WHERE idempotency_key = ?").bind(key).first();
  if (existing) {
    if (existing.device_id !== device ||
        existing.payload_hash !== hash) {
      return json({ error: "idempotency conflict" }, 409);
    }
    // A terminal duplicate is not a fresh queued success: the
    // caller must not read it as work that will run.
    const known = ["queued_cloud", "prepared", "ready_gui",
      "done", "expired", "failed", "conflict"]
      .includes(existing.status);
    const terminal = !known || existing.acked_at != null ||
      ["done", "expired", "failed",
       "conflict"].includes(existing.status);
    return json({ task: { idempotency_key: key,
      status: existing.status }, duplicate: true,
      terminal }, terminal ? 409 : 200);
  }
  try {
    const inserted = await env.DB.prepare(
      "INSERT INTO tasks (idempotency_key, device_id, goal, kind, " +
      "payload, payload_hash, status, created_at, expires_at, " +
      "version, prepared_result) VALUES (?, ?, ?, ?, ?, ?, " +
      "'queued_cloud', ?, ?, ?, '')")
      .bind(key, device, goal, kind, payload, hash, now,
        expiresAt, body.version === undefined ? 1 : body.version).run();
    if (!inserted || !inserted.meta ||
        inserted.meta.changes !== 1) {
      return json({ error: "task was not stored" }, 500);
    }
  } catch (err) {
    // Concurrent duplicate insert: resolve as duplicate/conflict,
    // not an unhandled 500.
    const raced = await env.DB.prepare(
      "SELECT device_id, payload_hash, status, acked_at " +
      "FROM tasks WHERE idempotency_key = ?").bind(key).first();
    if (raced && raced.device_id === device &&
        raced.payload_hash === hash) {
      const racedTerminal = raced.acked_at != null ||
        !["queued_cloud", "prepared",
          "ready_gui"].includes(raced.status);
      return json({ task: { idempotency_key: key,
        status: raced.status }, duplicate: true,
        terminal: racedTerminal }, racedTerminal ? 409 : 200);
    }
    return json({ error: "idempotency conflict" }, 409);
  }
  return json({ task: { idempotency_key: key, status: "queued_cloud" } },
    201);
}

async function listTasks(env, device, url) {
  const now = Date.now() / 1000;
  await env.DB.prepare(
    "UPDATE tasks SET status = 'expired' WHERE expires_at < ? " +
    "AND acked_at IS NULL " +
    "AND status IN ('queued_cloud', 'prepared', 'ready_gui')")
    .bind(now).run();
  // Cursor: "<created_at>|<idempotency_key>" of the last row of
  // the previous page. Actionable statuses only.
  let afterCreated = 0;
  let afterKey = "";
  const cursor = url.searchParams.get("cursor") || "";
  if (cursor) {
    const sep = cursor.indexOf("|");
    const createdText = sep < 0 ? "" : cursor.slice(0, sep);
    afterCreated = Number(createdText);
    afterKey = sep < 0 ? "" : cursor.slice(sep + 1);
    // Canonical cursor only: decimal seconds (optional
    // fraction) + a key in the idempotency charset. "1e9|k",
    // "123|" and "|k" are not cursors this worker issued.
    if (!/^[0-9]{1,12}(\.[0-9]{1,6})?$/.test(createdText) ||
        !Number.isFinite(afterCreated) ||
        !/^[A-Za-z0-9._-]{1,128}$/.test(afterKey)) {
      return json({ error: "bad cursor" }, 422);
    }
  }
  const listed = await env.DB.prepare(
    "SELECT idempotency_key, goal, kind, payload, payload_hash, " +
    "status, created_at, expires_at, version, prepared_result " +
    "FROM tasks WHERE device_id = ? AND acked_at IS NULL " +
    "AND status IN ('queued_cloud', 'prepared', 'ready_gui') " +
    "AND " +
    "(created_at > ? OR (created_at = ? AND idempotency_key > ?)) " +
    "ORDER BY created_at, idempotency_key LIMIT ?")
    .bind(device, afterCreated, afterCreated, afterKey,
      PAGE + 1).all();
  const results = listed ? listed.results : null;
  if (!Array.isArray(results)) {
    return json({ error: "task list unavailable" }, 500);
  }
  const page = results.slice(0, PAGE);
  const tasks = page.map((row) => {
    let payload = {};
    let payload_corrupt = false;
    try { payload = JSON.parse(row.payload || "{}"); }
    catch { payload = {}; payload_corrupt = true; }
    if (!payload || typeof payload !== "object" ||
        Array.isArray(payload)) {
      payload = {};
      payload_corrupt = true;
    }
    // Corrupt stored payload is marked, never silently
    // presented as an actionable empty-payload task.
    return { ...row, payload, payload_corrupt };
  });
  let nextCursor = "";
  if (results.length > PAGE && page.length) {
    const last = page[page.length - 1];
    const candidate = String(last.created_at) + "|" +
      last.idempotency_key;
    if (!/^[0-9]{1,12}(\.[0-9]{1,6})?\|[A-Za-z0-9._-]{1,128}$/
        .test(candidate)) {
      return json({ error: "task list cursor corrupt" }, 500);
    }
    nextCursor = candidate;
  }
  return json({ tasks, next_cursor: nextCursor });
}

// Completion ack: the desktop reports terminal outcomes so
// finished work leaves the actionable list instead of
// replaying on every sync. Device-scoped and idempotent;
// unknown/other-device keys are simply not acknowledged
// (no row existence leak). An actionable row takes the
// reported terminal outcome; an already-terminal row keeps
// its original status.
async function ackTasks(env, device, bodyText) {
  let body;
  try {
    body = JSON.parse(bodyText);
  } catch {
    return json({ error: "invalid json" }, 400);
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return json({ error: "bad ack" }, 422);
  }
  const raw = Array.isArray(body.acks) ? body.acks
    : [{ idempotency_key: body.idempotency_key,
         outcome: body.outcome }];
  if (!raw.length || raw.length > 100) {
    return json({ error: "bad ack" }, 422);
  }
  const outcomes = ["done", "expired", "failed", "conflict"];
  const seen = new Set();
  const acked = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object" ||
        typeof entry.idempotency_key !== "string" ||
        !/^[A-Za-z0-9._-]{1,128}$/.test(entry.idempotency_key) ||
        (entry.outcome !== undefined &&
         !outcomes.includes(entry.outcome))) {
      return json({ error: "bad ack" }, 422);
    }
    const key = entry.idempotency_key;
    if (seen.has(key)) continue;
    seen.add(key);
    const updated = await env.DB.prepare(
      "UPDATE tasks SET acked_at = coalesce(acked_at, ?), " +
      "status = CASE WHEN status IN " +
      "('queued_cloud', 'prepared', 'ready_gui') " +
      "THEN ? ELSE status END " +
      "WHERE idempotency_key = ? AND device_id = ?")
      .bind(Math.floor(Date.now() / 1000),
        entry.outcome || "done", key, device).run();
    if (updated && updated.meta && updated.meta.changes === 1) {
      acked.push(key);
    }
  }
  return json({ acked, count: acked.length });
}

async function readBodyBounded(request) {
  // Cap while streaming: reading the whole body first and
  // measuring afterwards is an unbounded download.
  const declared = Number(
    request.headers.get("content-length") || 0);
  if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) {
    return null;
  }
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > MAX_BODY_BYTES) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const merged = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(merged);
}

export default {
  async fetch(request, env) {
    await ensureSchema(env);
    const url = new URL(request.url);
    const bodyText = request.method === "GET"
      ? "{}" : await readBodyBounded(request);
    if (bodyText === null) {
      return json({ error: "payload too large" }, 413);
    }
    // The local client signs GET with an empty-object body; mirror it.
    const device = await verifySignature(request, env, bodyText, url);
    if (!device) return json({ error: "unauthorized" }, 401);
    if (request.method === "POST" && url.pathname === "/v1/tasks") {
      return createTask(request, env, device, bodyText);
    }
    if (request.method === "POST" &&
        url.pathname === "/v1/tasks/ack") {
      return ackTasks(env, device, bodyText);
    }
    if (request.method === "GET" && url.pathname === "/v1/tasks") {
      const asked = url.searchParams.get("device") || "";
      if (asked && asked !== device) {
        return json({ error: "device mismatch" }, 403);
      }
      return listTasks(env, device, url);
    }
    return json({ error: "not found" }, 404);
  },

  // Cron: expire stale work and prepare what the cloud may prepare.
  // Research/prepare tasks get a prepared note (a real deployment
  // may call Workers AI here within the free envelope); GUI tasks
  // only become ready_gui for the desktop. Nothing GUI runs here.
  async scheduled(event, env, ctx) {
    await ensureSchema(env);
    const now = Date.now() / 1000;
    await env.DB.prepare(
      "UPDATE tasks SET status = 'expired' WHERE expires_at < ? " +
      "AND acked_at IS NULL " +
      "AND status IN ('queued_cloud', 'prepared', 'ready_gui')")
      .bind(now).run();
    await env.DB.prepare(
      "DELETE FROM nonces WHERE seen_at < ?")
      .bind(now - WINDOW_SECONDS * 2).run();
    // Prune long-terminal rows so the table (and any list scan)
    // stays bounded; 30 days past creation is beyond every TTL.
    await env.DB.prepare(
      "DELETE FROM tasks WHERE (status IN " +
      "('done', 'expired', 'failed', 'conflict') " +
      "OR acked_at IS NOT NULL) AND created_at < ?")
      .bind(now - 30 * 86400).run();
    await env.DB.prepare(
      "UPDATE tasks SET status = 'ready_gui', prepared_result = " +
      "'queued while laptop was off; desktop will execute on wake' " +
      "WHERE kind = 'gui' AND acked_at IS NULL " +
      "AND status = 'queued_cloud'").bind().run();
    await env.DB.prepare(
      "UPDATE tasks SET status = 'prepared', prepared_result = " +
      "'queued for desktop review; no cloud preparation was performed' " +
      "WHERE kind IN ('prepare', 'research') " +
      "AND acked_at IS NULL AND status = 'queued_cloud'").bind().run();
  },
};
