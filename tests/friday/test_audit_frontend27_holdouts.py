"""Audit frontend27 holdouts: panel.html whole-code audit.

Defect classes pinned (each fails on base e05b748):
strict truthiness ("false"/unknown must not render as on/done/
safe), unknown numbers must not render as 0, prototype-key
lookups must not leak Object members into markup, server ids
must be URL-encoded path segments (and never selector/split
injection), approval/action double-submit and stale-decide,
stale poll/search responses overwriting newer ones, malformed
payloads crashing refresh, key storage only after validation
and never left in the DOM, storage exceptions killing the
script, poller delay bounds + fetch timeout, honest error
states (setup/section failures stay visible), wizard stale
async + secret-like draft keys, settings NaN saves.
Static/structural assertions plus node execution of pure
render helpers when node is available. No browser/SR proof.
"""
from __future__ import annotations

import json
import re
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
    helpers = "const esc" + seg("const esc", "/* --- render economy")
    stubs = """
const RENDER_CAPS = {joinedNames: 20, summaryRows: 100,
  jsonChars: 20000, textChars: 1000, goalChars: 300};
const clipText = (v, m) => String(v ?? "").slice(0, m);
const capJoin = (l, m) => (l || []).slice(0, m).join(", ");
const summaryRows = rows => JSON.stringify(rows);
const pretty = v => JSON.stringify(v);
const surfaceSummary = v => String(v ?? "");
"""
    proc = subprocess.run(
        [node, "-e", helpers + stubs + body],
        capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


# ------------------------------------------------ strict truthiness
def test_wiring_unknown_kill_switch_is_not_claimed_off():
    wiring = "function wiringSummary" + seg(
        "function wiringSummary", "async function refreshOps")
    out = run_node(wiring + """
const base = {operator: true, surface: "", keyed_providers: [],
  local_models: {detected: {}, status: "error"},
  cloud_configured: true, voice_ready: true, heartbeat: {}};
console.log(JSON.stringify([
  wiringSummary({...base}),                       // kill unknown
  wiringSummary({...base, kill_tripped: "false"}),
  wiringSummary({...base, kill_tripped: false}),
  wiringSummary({...base, kill_tripped: true}),
  wiringSummary({}),                              // all unknown
]));""")
    assert "Off — Jarvis can act" not in out[0]
    assert "unknown" in out[0].lower()
    assert "Off — Jarvis can act" not in out[1]
    assert "Off — Jarvis can act" in out[2]
    assert "Tripped" in out[3]
    # Unknown operator/cloud/voice must not claim a definite state.
    assert "Not configured" not in out[4]
    assert "models missing" not in out[4]


def test_voice_summary_string_false_is_not_listening():
    voice = "const VOICE_LABELS" + seg(
        "const VOICE_LABELS", "function surfaceSummary")
    out = run_node(voice + """
console.log(JSON.stringify([
  voiceSummary({wake: "installed"}, {running: "false"}),
  voiceSummary({wake: "installed"}, {running: true}),
  voiceSummary({wake: "__proto__"}, null),
]));""")
    assert "Listening now" not in out[0]
    assert "Listening now" in out[1]
    assert "Installed</span>" not in out[2].split("Wake word")[1][:80]


def test_strict_truthiness_sites():
    # "false" strings / unknown must not count as on/done/read.
    assert SCRIPT.count("isTrue(n.read)") == 1
    assert SCRIPT.count("!isTrue(n.read)") == 1
    assert "profile.onboarded !== true" in SCRIPT
    assert "isTrue(setup.ready)" in SCRIPT
    assert "isTrue(i.done)" in SCRIPT
    assert "isTrue(p.needs_key)" in SCRIPT
    assert "isTrue(p.personal_allowed)" in SCRIPT
    assert "t.can_pause === true" in SCRIPT
    assert "job.can_cancel !== true" in SCRIPT
    assert "job.can_retry !== true" in SCRIPT
    # Toggles/settings keep !!x in markup only after normalising
    # the value to a real boolean at ingestion.
    assert "enabled: t.enabled === true" in SCRIPT
    assert "value: s.type === \"bool\" ? s.value === true : s.value" \
        in SCRIPT
    # Amount/cap of 0 is a real value, not "absent".
    assert 'a.amount != null && a.amount !== ""' in SCRIPT
    assert 'r.cap != null && r.cap !== ""' in SCRIPT


# ------------------------------------------------ unknown numbers
def test_unknown_numbers_do_not_render_as_zero():
    fmt = "function fmtBytes" + seg("function fmtBytes", "let unverifiedAsked")
    elapsed = "function elapsedWords" + seg(
        "function elapsedWords", "let _taskStates")
    out = run_node(fmt + elapsed + """
console.log(JSON.stringify({
  bytesNull: fmtBytes(null), bytesBad: fmtBytes("x"),
  bytesNeg: fmtBytes(-5000), bytes0: fmtBytes(0),
  etaNull: fmtEta(null), etaBad: fmtEta("x"), etaNeg: fmtEta(-5),
  elNull: elapsedWords(null), elBad: elapsedWords("x"),
  elNeg: elapsedWords(-5), el0: elapsedWords(0),
  markProto: stepMark("__proto__"),
  markCtor: stepMark("constructor"),
  markDone: stepMark("done"),
}));""")
    assert out["bytesNull"] == "unknown size"
    assert out["bytesBad"] == "unknown size"
    assert out["bytesNeg"] == "unknown size"
    assert out["bytes0"] == "0 MB"
    assert out["etaBad"] == "" and out["etaNeg"] == ""
    assert out["elBad"] == "" and out["elNeg"] == ""
    assert out["el0"] == "0s"
    assert out["markProto"] == "?" and out["markCtor"] == "?"
    assert out["markDone"] == "✓"


def test_progress_unknown_steps_done_is_not_zero_verified():
    render = seg("function renderProgress", "async function refreshProgress")
    # Bar with a verified count requires steps_done to be known.
    assert "Number.isInteger(stepsDoneRaw)" in render
    # Queue position / attempts are positive integers only.
    assert "Number.isInteger" in render


# ------------------------------------------------ injection
def test_server_ids_are_encoded_path_segments():
    # No API path interpolates a raw dataset/getAttribute value.
    assert not re.search(r"api\(`[^`]*\$\{(?:el\.dataset|el\.getAttribute)",
                         SCRIPT)
    assert not re.search(r'api\("[^"]*" \+ el\.dataset', SCRIPT)
    # 13 includes the per-toggle level segment
    # (encodeURIComponent(el.dataset.toggleLevel)).
    assert SCRIPT.count("encodeURIComponent(el.dataset") == 13
    assert "encodeURIComponent(el.getAttribute(attr))" in SCRIPT
    # Provider key input lookup must not be selector injection.
    assert "CSS.escape(el.dataset.saveKey)" in SCRIPT
    # Memory kind/id travel separately; an id containing ":" must
    # not be split into a different id.
    assert 'data-kind="${esc(i.kind)}" data-id="${esc(i.id)}"' in SCRIPT
    assert '.split(":")' not in seg("$(\"memsearch\")", "let sending")


# ------------------------------------------------ double-submit / stale
def test_approval_decide_is_single_flight_until_refresh():
    approvals = seg("let {approvals}", "const {jobs}")
    # All decision buttons for the approval disable on first click
    # (stale button cannot re-decide after the guard is released)
    # and the refresh is awaited before the guard is released.
    assert "disabled = true" in approvals
    assert "await refresh()" in approvals
    assert "disabled = false" in approvals  # re-enabled on error


def test_static_actions_are_single_flight():
    assert "function once(" in SCRIPT
    for handler in ("jobCreate", "credAdd", "chromeProfileSave",
                    "saveProfile", "profileImport", "profileSwitch"):
        assert f'$("{handler}").onclick = once(' in SCRIPT, handler
    # runInto (escalation/cloud/queue/repair/voice/import) guards
    # per output element and drops stale completions.
    run_into = seg("async function runInto", "$(\"importPreview\")")
    assert "_runIntoSeq" in run_into


def test_list_actions_report_errors():
    for marker in ("data-cancel-job", "data-read", "data-del-rule",
                   "data-del-cred", "data-forget"):
        idx = SCRIPT.index(f'querySelectorAll("[{marker}]")')
        window = SCRIPT[idx:idx + 700]
        assert "catch" in window, marker
        assert "announce(" in window, marker
        assert "log(" not in window, marker


# ------------------------------------------------ races
def test_refresh_and_search_drop_stale_responses():
    refresh = seg("async function refresh()", "/* --- settings registry")
    assert "_refreshSeq" in refresh
    assert refresh.count("stale()") == 11  # checked after awaits
    for fn, end in (("async function refreshProviders",
                     "async function refreshChromeProfiles"),
                    ("async function refreshChromeProfiles",
                     "$(\"chromeProfileSave\")"),
                    ("async function refreshSettings",
                     "async function refreshProviders")):
        assert "Seq" in seg(fn, end), fn
    mem = seg("$(\"memsearch\").onclick", "let sending")
    assert "_memSeq" in mem
    doctor = seg("async function runDoctor", "$(\"doctorBtn\")")
    assert "_doctorSeq" in doctor
    wizard_async = seg("async function loadWizardKeyState",
                       "$(\"wback\")")
    assert "_wizardGen" in wizard_async
    assert "_wizardGen" in seg("function renderStep",
                               "async function loadWizardKeyState")


def test_section_failures_do_not_kill_refresh_or_hide_state():
    refresh = seg("async function refresh()", "/* --- settings registry")
    # Setup checklist failure stays visible and named, not hidden
    # as if ready.
    assert '$("setupBox").hidden = true; }' not in refresh
    assert "Setup checklist unavailable" in refresh
    # Approvals/jobs/notifications failures are isolated per
    # section with an honest unavailable note.
    assert "Approvals unavailable" in refresh
    assert "Scheduled jobs unavailable" in refresh
    assert "Notifications unavailable" in refresh


# ------------------------------------------------ key handling
def test_key_stored_only_after_validation_and_cleared_from_dom():
    save = seg("$(\"saveKey\").onclick", "/* --- onboarding wizard")
    # Candidate key is validated before it replaces the stored one;
    # a rejected key must not poison sessionStorage/pollers.
    assert "_storageSet(" in save
    assert save.index("await refresh()") < save.index("_storageSet(")
    assert '$("apiKey").value = "";' in save
    assert "previousKey" in save  # restored on rejection


def test_storage_exceptions_do_not_kill_panel():
    # Bare top-level storage access throws in blocked-storage
    # contexts and would kill the whole script.
    head = SCRIPT.split("const esc")[0]
    assert "sessionStorage.getItem" not in head
    assert "localStorage.removeItem" not in head
    assert "function _storageGet(" in SCRIPT
    assert "function _storageSet(" in SCRIPT


def test_wizard_draft_strips_secret_like_keys():
    draft = seg("const _SECRET_DRAFT_TOKENS", "let wizardDraft")
    save = seg("function saveWizardDraft", "function clearWizardDraft")
    for word in ("password", "secret", "token"):
        assert word in draft + save


# ------------------------------------------------ polling bounds
def test_poller_delays_are_bounded_and_fetches_time_out():
    poller = seg("/* poller:start */", "/* poller:end */")
    assert "_boundDelay" in poller
    api = seg("async function api(", "let profile")
    # Timeouts are validated/bounded before use and combined
    # with any caller signal (run38 audit); a raw
    # AbortSignal.timeout(timeoutMs) coercion is not used.
    assert "boundedTimeoutMs" in api
    assert "AbortController" in api
    assert "AbortSignal.timeout(" not in api
    # Poll/read GETs pass a timeout so a hung request cannot
    # stall a single-flight poller (or busy-guarded read)
    # forever. 29 = 24 panelui39 + memory-brain export (60s,
    # residuals-b; the run38 25th) + wizard setup summary +
    # profile export + profile backup reads (run38 audit) +
    # memory-brain import (120s, suite31; the one idempotent
    # write, reconciled with run38's unbounded-writes rule).
    assert SCRIPT.count("timeoutMs:") == 29
    assert 'api("/api/panel/memory-brain/export"' in SCRIPT
    assert "{timeoutMs: 60000}" in SCRIPT


# ------------------------------------------------ malformed payloads
def test_list_fields_are_array_guarded():
    for expr in ("arr(profile.presets)", "arr(profile.toggles)",
                 "arr(setup.items)", "arr(providers)",
                 "arr(view.settings)", "arr(creds.handles)",
                 "arr(report.checks)"):
        assert expr in SCRIPT, expr
    # Missing profile fields render empty, never "undefined".
    assert 'el.value = String(profile[f] ?? "");' in SCRIPT
    assert "Array.isArray(snap.tasks)" in SCRIPT
    assert "Array.isArray(job.models)" in SCRIPT


def test_settings_number_save_rejects_nan():
    settings = seg("async function refreshSettings",
                   "async function refreshProviders")
    assert "Number.isFinite(value)" in settings


def test_overlay_save_failure_message_not_overwritten():
    save = seg("async function saveOverlay", "for (const id of")
    assert "refreshOverlay(failed)" in save
    overlay = seg("async function refreshOverlay",
                  "async function saveOverlay")
    assert "unavailable" in overlay.lower()
