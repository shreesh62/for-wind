// Frontend bridge to the daemon panel API (localhost only).
// The daemon is the brain; the shell is the face. Auth token is
// the local panel key, held in sessionStorage only (never
// localStorage: the panel page deletes any persisted copy, and
// a persisted key in the shell origin was both dead and a
// credential at rest). The shell panel page provides the paste
// field; orb/panel share the shell origin session.
// No external URLs are contacted from the shell.
const BASE = "http://127.0.0.1:8801";
const KEY_SLOT = "jarvis_api_key";
// A hung daemon must surface as offline/failed, never as a
// stale state that still looks current: every request is
// bounded, and a caller-supplied signal can only shorten it.
const TIMEOUT_MS = 10000;
const METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);

function _validPanelKey(key) {
  return typeof key === "string" && key.length > 0 &&
    key.length <= 512 && !/[\u0000-\u0020\u007f]/.test(key);
}

export function setPanelKey(key) {
  // Returns whether a usable key is now stored, so the panel
  // can tell "invalid key refused" from "key set" instead of
  // silently clearing a pasted-but-malformed key. Storage
  // itself can throw (blocked storage); that is a refusal the
  // caller must show, not a crash or a fake "set".
  try {
    localStorage.removeItem(KEY_SLOT);
    if (_validPanelKey(key)) {
      sessionStorage.setItem(KEY_SLOT, key);
      return true;
    }
    sessionStorage.removeItem(KEY_SLOT);
  } catch (e) { return false; }
  return false;
}

export function hasPanelKey() {
  try {
    return _validPanelKey(sessionStorage.getItem(KEY_SLOT));
  } catch (e) { return false; }
}

export async function panel(path, options = {}) {
  try { localStorage.removeItem(KEY_SLOT); } catch (e) { /* storage blocked: key read below also fails safe */ }
  // Path stays under /api/panel: no "..", no scheme/host escape,
  // no backslash, query, fragment or control characters (a
  // query could smuggle parameters the route never agreed to).
  let decoded = "";
  try {
    decoded = path;
    // Decode repeatedly (bounded): %252e%252e is ".." after a
    // second decode downstream, not a safe literal.
    for (let i = 0; i < 4; i++) {
      const next = decodeURIComponent(decoded);
      if (next === decoded) break;
      decoded = next;
    }
  } catch { decoded = ""; }
  if (typeof path !== "string" || path.length > 2048 ||
      !path.startsWith("/") ||
      path.startsWith("//") || !decoded.startsWith("/") ||
      decoded.startsWith("//") ||
      decoded.includes("..") || decoded.includes("\\") ||
      decoded.includes("?") || decoded.includes("#") ||
      /%(?:3f|23|2f|5c)/i.test(path) ||
      /[\u0000-\u001f\u007f]/.test(decoded)) {
    throw new Error("panel path refused");
  }
  const method = String(options.method || "GET").toUpperCase();
  if (!METHODS.has(method)) throw new Error("panel method refused");
  let stored = "";
  try { stored = sessionStorage.getItem(KEY_SLOT) || ""; }
  catch (e) { stored = ""; }
  const key = _validPanelKey(stored) ? stored : "";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(
    new Error("panel timed out")), TIMEOUT_MS);
  const callerSignal = options.signal;
  const onCallerAbort = () => controller.abort(callerSignal.reason);
  if (callerSignal) {
    if (callerSignal.aborted) onCallerAbort();
    else callerSignal.addEventListener("abort", onCallerAbort,
                                       { once: true });
  }
  let resp;
  try {
    // Init is built field by field: caller options cannot widen
    // credentials/redirect/mode, so the panel key can never ride
    // a redirect or a cookie-bearing request elsewhere.
    resp = await fetch(BASE + "/api/panel" + path, {
    method,
    body: options.body,
    credentials: "omit",
    redirect: "error",
    signal: controller.signal,
    headers: {
      "content-type": "application/json",
      // Caller headers cannot override the panel key under any
      // casing: strip panel-key variants before merging.
      ...Object.fromEntries(Object.entries(
        options.headers || {}).filter(
        ([name]) => name.toLowerCase() !== "x-api-key")),
      ...(key ? { "x-api-key": key } : {}),
    },
    });
  } finally {
    clearTimeout(timer);
    if (callerSignal) callerSignal.removeEventListener(
      "abort", onCallerAbort);
  }
  if (!resp.ok) throw new Error("panel " + resp.status);
  let data;
  try { data = await resp.json(); }
  catch (e) { throw new Error("panel returned invalid JSON"); }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error("panel returned a non-object response");
  }
  // A 200 carrying ok:false is a refusal, not a success the
  // caller (kill switch, queue) may report as done.
  if (data.ok === false) throw new Error("panel refused");
  return data;
}

export const orbState = () => panel("/orb");
export const queueStatus = () => panel("/queue");
export const killSwitch = () => panel("/kill", { method: "POST" });
export const submitCommand = (text) => {
  if (typeof text !== "string" || !text.trim() ||
      text.length > 8000) {
    throw new Error("command text refused");
  }
  return panel("/command",
    { method: "POST", body: JSON.stringify({ text }) });
};
