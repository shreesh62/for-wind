// Frontend bridge to the daemon panel API (localhost only).
// The daemon is the brain; the shell is the face. Auth token is the
// local panel key the user pasted once (localStorage), sent as
// X-API-Key. No external URLs are contacted from the shell.
const BASE = "http://127.0.0.1:8801";

export async function panel(path, options = {}) {
  const key = localStorage.getItem("jarvis_api_key") || "";
  const resp = await fetch(BASE + "/api/panel" + path, {
    ...options,
    headers: {
      "content-type": "application/json",
      ...(key ? { "x-api-key": key } : {}),
      ...(options.headers || {}),
    },
  });
  if (!resp.ok) throw new Error("panel " + resp.status);
  return resp.json();
}

export const orbState = () => panel("/orb");
export const queueStatus = () => panel("/queue");
export const killSwitch = () => panel("/kill", { method: "POST" });
export const submitCommand = (text) =>
  panel("/command", { method: "POST", body: JSON.stringify({ text }) });
