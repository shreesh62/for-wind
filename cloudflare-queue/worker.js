// JARVIS laptop-off queue — Cloudflare Worker (slice 7 scaffold).
//
// Role: hold/prepare/research tasks while the laptop is off. GUI
// work is NEVER executed here; it is marked ready_gui and the
// desktop executes it on wake through the same operator pipeline
// and broad toggles. This Worker never holds passwords, browser
// sessions or master keys — only task descriptions and a per-device
// HMAC queue secret (Worker secret, set with `wrangler secret put`,
// never in wrangler.toml or git).
//
// Auth: HMAC-SHA256 over method\npath\ntimestamp\nnonce\nsha256(body),
// 5-minute window, nonce replay table. Idempotency: primary key is
// the client idempotency key; same key + same payload hash returns
// the existing row, same key + different hash is a 409 conflict.

const MAX_BODY_BYTES = 64 * 1024;
const WINDOW_SECONDS = 300;
const KINDS = ["prepare", "research", "gui"];

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json" },
  });
}

async function sha256Hex(text) {
  const digest = await crypto.subtle.digest(
    "SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)]
    .map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function verifySignature(request, env, bodyText, url) {
  const device = request.headers.get("x-jarvis-device") || "";
  const ts = request.headers.get("x-jarvis-timestamp") || "";
  const nonce = request.headers.get("x-jarvis-nonce") || "";
  const sig = request.headers.get("x-jarvis-signature") || "";
  if (!device || !ts || !nonce || !sig) return null;
  if (Math.abs(Date.now() / 1000 - Number(ts)) > WINDOW_SECONDS) {
    return null;
  }
  if (!env.JARVIS_QUEUE_SECRET) return null;
  const canonical = [request.method, url.pathname + url.search, ts,
    nonce, await sha256Hex(bodyText)].join("\n");
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(env.JARVIS_QUEUE_SECRET),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign(
    "HMAC", key, new TextEncoder().encode(canonical));
  const expected = [...new Uint8Array(mac)]
    .map((b) => b.toString(16).padStart(2, "0")).join("");
  // constant-time-ish compare
  if (expected.length !== sig.length) return null;
  let diff = 0;
  for (let i = 0; i < expected.length; i++) {
    diff |= expected.charCodeAt(i) ^ sig.charCodeAt(i);
  }
  if (diff !== 0) return null;
  const seen = await env.DB.prepare(
    "SELECT nonce FROM nonces WHERE nonce = ?").bind(nonce).first();
  if (seen) return null; // replay
  await env.DB.prepare(
    "INSERT INTO nonces (nonce, seen_at) VALUES (?, ?)")
    .bind(nonce, Math.floor(Date.now() / 1000)).run();
  return device;
}

async function createTask(request, env, device, bodyText) {
  let body;
  try {
    body = JSON.parse(bodyText);
  } catch {
    return json({ error: "invalid json" }, 400);
  }
  const key = String(body.idempotency_key || "");
  const goal = String(body.goal || "").trim();
  const kind = String(body.kind || "gui");
  if (!key || key.length > 128 || !goal || !KINDS.includes(kind)) {
    return json({ error: "bad task" }, 422);
  }
  const expiresAt = Number(body.expires_at || 0);
  const now = Date.now() / 1000;
  if (!expiresAt || expiresAt < now ||
      expiresAt > now + 30 * 86400) {
    return json({ error: "bad expiry" }, 422);
  }
  const payload = JSON.stringify(body.payload || {});
  const payloadHash = String(body.payload_hash || "");
  const existing = await env.DB.prepare(
    "SELECT * FROM tasks WHERE idempotency_key = ?").bind(key).first();
  if (existing) {
    if (existing.payload_hash !== payloadHash) {
      return json({ error: "idempotency conflict" }, 409);
    }
    return json({ task: existing, duplicate: true }, 200);
  }
  await env.DB.prepare(
    "INSERT INTO tasks (idempotency_key, device_id, goal, kind, " +
    "payload, payload_hash, status, created_at, expires_at, " +
    "version, prepared_result) VALUES (?, ?, ?, ?, ?, ?, " +
    "'queued_cloud', ?, ?, ?, '')")
    .bind(key, device, goal, kind, payload, payloadHash, now,
      expiresAt, Number(body.version || 1)).run();
  return json({ task: { idempotency_key: key, status: "queued_cloud" } },
    201);
}

async function listTasks(env, device) {
  const now = Date.now() / 1000;
  await env.DB.prepare(
    "UPDATE tasks SET status = 'expired' WHERE expires_at < ? " +
    "AND status IN ('queued_cloud', 'prepared', 'ready_gui')")
    .bind(now).run();
  const { results } = await env.DB.prepare(
    "SELECT idempotency_key, goal, kind, payload, payload_hash, " +
    "status, expires_at, version, prepared_result FROM tasks " +
    "WHERE device_id = ? ORDER BY created_at LIMIT 100")
    .bind(device).all();
  const tasks = results.map((row) => ({
    ...row,
    payload: JSON.parse(row.payload || "{}"),
  }));
  return json({ tasks });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const bodyText = request.method === "GET"
      ? "{}" : await request.text();
    if (bodyText.length > MAX_BODY_BYTES) {
      return json({ error: "payload too large" }, 413);
    }
    // The local client signs GET with an empty-object body; mirror it.
    const device = await verifySignature(request, env, bodyText, url);
    if (!device) return json({ error: "unauthorized" }, 401);
    if (request.method === "POST" && url.pathname === "/v1/tasks") {
      return createTask(request, env, device, bodyText);
    }
    if (request.method === "GET" && url.pathname === "/v1/tasks") {
      return listTasks(env, device);
    }
    return json({ error: "not found" }, 404);
  },

  // Cron: expire stale work and prepare what the cloud may prepare.
  // Research/prepare tasks get a prepared note (a real deployment
  // may call Workers AI here within the free envelope); GUI tasks
  // only become ready_gui for the desktop. Nothing GUI runs here.
  async scheduled(event, env, ctx) {
    const now = Date.now() / 1000;
    await env.DB.prepare(
      "UPDATE tasks SET status = 'expired' WHERE expires_at < ? " +
      "AND status IN ('queued_cloud', 'prepared', 'ready_gui')")
      .bind(now).run();
    await env.DB.prepare(
      "DELETE FROM nonces WHERE seen_at < ?")
      .bind(now - WINDOW_SECONDS * 2).run();
    await env.DB.prepare(
      "UPDATE tasks SET status = 'ready_gui', prepared_result = " +
      "'queued while laptop was off; desktop will execute on wake' " +
      "WHERE kind = 'gui' AND status = 'queued_cloud'").run();
    await env.DB.prepare(
      "UPDATE tasks SET status = 'prepared', prepared_result = " +
      "'prepared in cloud; desktop reviews and finishes on wake' " +
      "WHERE kind IN ('prepare', 'research') " +
      "AND status = 'queued_cloud'").run();
  },
};
