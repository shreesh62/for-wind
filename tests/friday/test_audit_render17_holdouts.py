"""Audit render17 holdouts: panel rendering-resource stream.

Polls used to rebuild innerHTML for every region on every tick,
destroying focus/selection/scroll and rebinding handlers even for
an identical payload, and every list rendered unbounded.  These
holdouts pin: unchanged-skip per region, bounded lists with an
honest "Showing X of Y" note, approvals never capped/clipped,
focus preservation, and the technical-JSON size cap.  Behavioural
checks run the extracted helpers under node when available.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")


def segment(start: str, end: str) -> str:
    i = HTML.index(start)
    return HTML[i:HTML.index(end, i)]


# ---------------------------------------------------------- skip

def test_sethtml_skips_unchanged_and_binds_only_on_render():
    helpers = segment("const RENDER_CAPS", "async function api")
    assert "const _renderCache = new WeakMap();" in helpers
    assert "_renderCache.get(box) === html) return false" in helpers
    assert "box.innerHTML = html;" in helpers
    assert "if (onRender) onRender();" in helpers
    # Every polled region goes through setHTML, so an identical
    # payload neither rebuilds nor rebinds.
    for region in (
        'snap.tasks.slice(0, RENDER_CAPS.progressTasks).map(t => {',
        'setHTML($("wiring"), wiringSummary(w.wiring || {}))',
        'setHTML($("tasks"), tasks.length',
        'setHTML($("credentials"), creds.handles.length',
        'setHTML($("voiceOut"), voiceSummary(',
        'setHTML($("approvals"), approvals.map(a =>',
        'setHTML($("jobs"), jobList.length',
        'setHTML($("notifications"), unread.length',
        'setHTML($("rules"), rules.length',
        'setHTML($("presets"),',
        'setHTML($("toggles"),',
        'setHTML($("setupList"),',
        'setHTML($("degraded"),',
        'setHTML(box, invalidNotes.join("") + migrationNotes.join("")',
        'view.settings.slice(0, RENDER_CAPS.settings).map(s => {',
        'setHTML($("providers"),',
        'setHTML($("memory"), items.length',
        'setHTML(select, options.join(""))',
        'setHTML($("doctorOut"),',
        'setHTML(out, `<p>${running',
    ):
        assert region in HTML, region
    # The only direct innerHTML writes left are setHTML itself and
    # the user-driven, fixed-size wizard step.
    writes = re.findall(r"[^\s]+\.innerHTML\s*=", HTML)
    assert writes == ["box.innerHTML =", '$("wbody").innerHTML ='], writes


def test_elapsed_time_is_part_of_compared_html():
    progress = segment("function renderProgress", "async function refreshProgress")
    # Elapsed text is rendered into the card HTML, so the string
    # compare still updates the clock when it ticks.
    assert "elapsedWords(t.elapsed_s)" in progress
    # Null-progress semantics from fixes7 are untouched.
    assert "const frac = num(t.fraction, null);" in progress
    assert "Number.isInteger(stepsDoneRaw)" in progress
    assert 'role="progressbar"' in progress


# ---------------------------------------------------------- caps

def test_unbounded_lists_capped_with_truncation_notes():
    for slice_site in (
        "notices.slice(0, RENDER_CAPS.degraded)",
        "profile.presets.slice(0, RENDER_CAPS.presets)",
        "profile.toggles.slice(0, RENDER_CAPS.toggles)",
        "setup.items.slice(0, RENDER_CAPS.setup)",
        "jobList.slice(0, RENDER_CAPS.jobs)",
        "unread.slice(0, RENDER_CAPS.notifications)",
        "rules.slice(0, RENDER_CAPS.rules)",
        "view.settings.slice(0, RENDER_CAPS.settings)",
        "providers.slice(0, RENDER_CAPS.providers)",
        "allProfiles.slice(0, RENDER_CAPS.chromeProfiles)",
        "items.slice(0, RENDER_CAPS.memory)",
        "tasks.slice(0, RENDER_CAPS.tasks)",
        "creds.handles.slice(0, RENDER_CAPS.credentials)",
        "tts.catalog.slice(0, RENDER_CAPS.voiceCatalog)",
        "models.slice(0, RENDER_CAPS.downloadModels)",
        "checks.slice(0, RENDER_CAPS.doctorChecks)",
        "snap.tasks.slice(0, RENDER_CAPS.progressTasks)",
        ".slice(0, RENDER_CAPS.progressSteps)",
        "rows.slice(0, RENDER_CAPS.summaryRows)",
        "choices.slice(0, RENDER_CAPS.choices)",
    ):
        assert slice_site in HTML, slice_site
    for noun in (
        '"notices"', '"presets"', '"toggles"', '"setup items"',
        '"scheduled jobs"', '"notifications"', '"standing rules"',
        '"settings"', '"providers"', '"memory items"', '"tasks"',
        '"saved logins"', '"doctor checks"', '"entries"',
    ):
        assert HTML.count("capNote(") == 9 and noun in HTML, noun
    # The note itself is honest and escaped.
    helpers = segment("const RENDER_CAPS", "async function api")
    assert "Showing ${num(shown)} of ${num(total)} ${esc(noun)}." in helpers
    assert "total > shown" in helpers
    # Progress steps and download models state their own cut.
    assert "of `\n              + `${t.steps.length} steps</li>`" in HTML
    assert "of ${models.length} models." in HTML
    # Current selection survives a cap (chrome profile, voice,
    # settings choice): the selected entry is re-included.
    assert "shownProfiles.push(current)" in HTML
    assert "catalog.push(current)" in HTML
    assert "shown.push(s.value)" in HTML


def test_long_text_clipped_and_escaped():
    for site in (
        "esc(clipText(st.evidence,",
        "esc(clipText(t.detail,",
        "esc(clipText(t.error,",
        "esc(clipText(t.goal,",
        "esc(clipText(i.text,",
        "esc(clipText(n.body || \"\",",
        "esc(clipText(x.result, RENDER_CAPS.textChars))",
        "esc(capJoin(providers, RENDER_CAPS.joinedNames))",
        "esc(capJoin(detected, RENDER_CAPS.joinedNames))",
    ):
        assert site in HTML, site
    helpers = segment("const RENDER_CAPS", "async function api")
    assert "RENDER_CAPS = {progressTasks: 20, progressSteps: 30," in helpers
    assert "evidenceChars: 500" in helpers


def test_approvals_never_capped_or_clipped():
    approvals = segment(
        "// Approvals are never capped", "const {jobs}")
    assert "approvals.map(a =>" in approvals
    assert ".slice(" not in approvals
    assert "capNote" not in approvals
    assert "clipText" not in approvals
    for decide in ('data-decide="once"', 'data-decide="always"',
                   'data-decide="deny"'):
        assert decide in approvals
    assert 'esc(a.action)' in approvals
    assert 'esc(a.toggle)' in approvals
    assert 'esc(a.detail)' in approvals


# ---------------------------------------------------------- focus

def test_focus_guard_presence():
    helpers = segment("const RENDER_CAPS", "async function api")
    for pin in (
        "function _focusSnapshot(box)",
        "function _restoreFocus(box, snap)",
        "box.contains(el)",
        "document.activeElement",
        "el.focus({preventScroll: true})",
        "el.setSelectionRange(snap.selStart, snap.selEnd)",
        "keys.every(k => c.dataset[k] === snap.data[k])",
        "box.scrollTop = top",
    ):
        assert pin in helpers, pin
    # Settings keeps its pre-existing focus guard.
    settings = segment("async function refreshSettings",
                       "async function refreshProviders")
    assert "box.contains(document.activeElement)" in settings
    # Profile fields and the Chrome select are not clobbered
    # while the user is editing/choosing.
    assert "document.activeElement !== el" in HTML
    assert "document.activeElement !== select" in HTML
    # Poll cadences preserved (timers17 poller mechanism).
    assert "makePoller(1200, refreshProgress)" in HTML
    assert "makePoller(5000, refreshOps)" in HTML


# ---------------------------------------------------------- JSON cap

def test_technical_json_capped_with_note():
    pretty = segment("function pretty(value)", "function showOutput")
    assert "JSON.stringify(value, null, 2)" in pretty
    assert "text.length > RENDER_CAPS.jsonChars" in pretty
    assert "truncated: showing first ${RENDER_CAPS.jsonChars} of" in pretty
    assert "jsonChars: 20000" in HTML
    wiring = segment("function wiringSummary", "async function refreshOps")
    assert "<details><summary>Technical details</summary>" in wiring
    assert '<pre class="output">${esc(pretty(w))}</pre>' in wiring
    assert "setHTML(el, `<pre class=\"output\">${esc(pretty(value))}</pre>`);" in HTML


# ---------------------------------------------------------- behaviour

NODE_HARNESS = r"""
"use strict";
const assert = require("assert");
let writes = 0, binds = 0;
function fakeBox(children) {
  return {
    id: "box", children: children || [], scrollTop: 0, scrollLeft: 0,
    _html: "",
    contains(el) { return el === this || this.children.includes(el); },
    querySelector() { return null; },
    querySelectorAll() { return this.children; },
    set innerHTML(v) { writes++; this._html = v;
      if (this._next) { this.children = this._next; this._next = null; } },
    get innerHTML() { return this._html; },
  };
}
global.document = {activeElement: null, body: {tagName: "BODY"}};
global.CSS = {escape: s => s};
__HELPERS__
__PRETTY__

// Unchanged HTML: no rebuild, no rebind. Changed (e.g. elapsed
// tick): rebuilds.
const box = fakeBox();
assert.strictEqual(setHTML(box, "<p>5s</p>", () => binds++), true);
assert.strictEqual(setHTML(box, "<p>5s</p>", () => binds++), false);
assert.strictEqual(writes, 1); assert.strictEqual(binds, 1);
assert.strictEqual(setHTML(box, "<p>6s</p>", () => binds++), true);
assert.strictEqual(writes, 2); assert.strictEqual(binds, 2);

// Focus on a progress button survives a changed rebuild, matched
// by its data-* identity; a different task's button is not focused.
function fakeButton(dataset) {
  return {tagName: "BUTTON", id: "", dataset,
    focus() { document.activeElement = this; }};
}
const pauseA = fakeButton({pause: "t1"});
const box2 = fakeBox([pauseA]);
document.activeElement = pauseA;
const pauseB = fakeButton({pause: "t2"});
const pauseA2 = fakeButton({pause: "t1"});
box2._next = [pauseB, pauseA2];
setHTML(box2, "<p>7s</p>");
assert.strictEqual(document.activeElement, pauseA2);

// In-progress input value and selection survive a changed rebuild.
function fakeInput(dataset, value) {
  return {tagName: "INPUT", id: "", dataset, value,
    selectionStart: 2, selectionEnd: 4,
    focus() { document.activeElement = this; },
    setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }};
}
const keyIn = fakeInput({keyFor: "nvidia"}, "sk-typed");
const box3 = fakeBox([keyIn]);
document.activeElement = keyIn;
const keyIn2 = fakeInput({keyFor: "nvidia"}, "");
keyIn2.selectionStart = 0; keyIn2.selectionEnd = 0;
box3._next = [keyIn2];
setHTML(box3, "<p>changed</p>");
assert.strictEqual(document.activeElement, keyIn2);
assert.strictEqual(keyIn2.value, "sk-typed");
assert.strictEqual(keyIn2.selectionStart, 2);
assert.strictEqual(keyIn2.selectionEnd, 4);

// Caps and notes.
assert.strictEqual(capNote(50, 50, "tasks"), "");
assert.ok(capNote(50, 73, "tasks").includes("Showing 50 of 73 tasks."));
assert.ok(capNote(1, 2, "<b>x</b>").includes("&lt;b&gt;"));
assert.strictEqual(clipText("abc", 10), "abc");
assert.strictEqual(clipText("x".repeat(600), 500).length, 501);
assert.ok(clipText("x".repeat(600), 500).endsWith("\u2026"));
assert.strictEqual(clipText(null, 5), "");
assert.strictEqual(capJoin(["a", "b"], 5), "a, b");
assert.strictEqual(capJoin(["a", "b", "c"], 2), "a, b, +1 more");

// Pretty JSON: small payload untouched, huge payload capped with
// an honest note, string payloads capped too.
assert.strictEqual(pretty({a: 1}), '{\n  "a": 1\n}');
const huge = pretty({blob: "y".repeat(60000)});
assert.ok(huge.length < 21000, huge.length);
assert.ok(huge.includes("truncated: showing first 20000 of"));
const hugeStr = pretty("z".repeat(60000));
assert.ok(hugeStr.length < 21000);
assert.ok(hugeStr.includes("truncated: showing first 20000 of 60000"));
console.log("render17-node-ok");
"""


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available for JS behaviour checks")
def test_render_helpers_behaviour_under_node(tmp_path):
    esc_num = segment("const esc", "/* --- render economy")
    helpers = segment("const RENDER_CAPS", "async function api")
    pretty = segment("function pretty(value)", "function showOutput")
    script = (NODE_HARNESS
              .replace("__HELPERS__", esc_num + helpers)
              .replace("__PRETTY__", pretty))
    path = tmp_path / "render17_harness.js"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(path)], capture_output=True, text=True,
        timeout=60, encoding="utf-8")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip() == "render17-node-ok"
