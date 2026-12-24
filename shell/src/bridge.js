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

export function setPanelKey(key) {
  if (typeof key === "string" && key && key.length <= 512 &&
      !/[\u0000-\u0020\u007f]/.test(key)) {
    sessionStorage.setItem(KEY_SLOT, key);
  } else sessionStorage.removeItem(KEY_SLOT);
  localStorage.removeItem(KEY_SLOT);
}

function _validPanelKey(key) {
  return typeof key === "string" && key.length > 0 &&
    key.length <= 512 && !/[\u0000-\u0020\u007f]/.test(key);
}

export function hasPanelKey() {
  return _validPanelKey(sessionStorage.getItem(KEY_SLOT));
}

export async function panel(path, options = {}) {
  localStorage.removeItem(KEY_SLOT); // never persist the key
  // Path stays under /api/panel: no "..", no scheme/host escape,
  // no backslash or control characters.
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
      /%(?:3f|23|2f|5c)/i.test(path) ||
      /[\u0000-\u001f\u007f]/.test(decoded)) {
    throw new Error("panel path refused");
  }
  const stored = sessionStorage.getItem(KEY_SLOT) || "";
  const key = _validPanelKey(stored) ? stored : "";
  const resp = await fetch(BASE + "/api/panel" + path, {
    ...options,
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
  if (!resp.ok) throw new Error("panel " + resp.status);
  const data = await resp.json();
  // A 200 carrying ok:false is a refusal, not a success the
  // caller (kill switch, queue) may report as done.
  if (data && typeof data === "object" && data.ok === false) {
    throw new Error("panel refused");
  }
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
