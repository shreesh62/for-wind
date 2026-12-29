"""Audit kbd18 holdouts: panel keyboard interaction stream.

Defects pinned: poller/list rebuilds dropped focus to <body> when
the focused control was removed (approval decided, job cancelled,
item forgotten, pause became resume, wiring summary rebuilt);
disabling/hiding the focused control (send, doctor, download
buttons, auth box) lost focus; the wizard trap included the
visibility-hidden Back button, let focus escape behind the modal,
reopened/stole focus on refresh after Escape, kept focus on
Continue across steps, and closed on Escape meant for a select
dropdown or IME composition; switches fired on key repeat and
modifier combos and showed stale state while focused; plain-Enter
submits fired on Shift/Ctrl+Enter and during IME composition; a
poller-triggered confirm() could steal focus mid-typing; the
shell orb was click-only.  Behavioural checks run the extracted
focus helpers under node with a synthetic fake DOM.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
ORB = (ROOT / "shell/src/orb.html").read_text(encoding="utf-8")
SHELL = (ROOT / "shell/src/panel.html").read_text(encoding="utf-8")


def segment(start: str, end: str) -> str:
    i = HTML.index(start)
    return HTML[i:HTML.index(end, i)]


# ------------------------------------------------------------ tab order

def test_tab_order_dom_and_no_positive_tabindex():
    order = ['id="skipLink"', 'id="cmd"', 'id="send"',
             'id="approvals"', 'id="toggles"', 'id="settingsList"',
             'id="killBtn"', 'id="doctorBtn"', 'id="tasks"',
             'id="wizard"']
    positions = [HTML.index(x) for x in order]
    assert positions == sorted(positions)
    for src in (HTML, ORB, SHELL):
        assert not re.search(r'tabindex="[1-9]', src)
        assert not re.search(r"outline\s*:\s*(none|0)\b", src)
    # Hidden regions stay out of the tab order until shown.
    assert '<section id="authBox" hidden aria-labelledby="authH">' in HTML
    assert '<section id="approvalsBox" hidden aria-labelledby="approvalsH">' in HTML
    assert 'id="voiceCancel" class="ghost" hidden' in HTML
    assert 'id="voiceRetry" class="ghost" hidden' in HTML


def test_skip_link_moves_focus_and_is_visible_on_focus():
    assert '<a href="#cmd" class="skip" id="skipLink">' in HTML
    assert '$("skipLink").addEventListener("click"' in HTML
    assert '$("cmd").focus();' in HTML
    skip_css = re.search(r"\.skip:focus\{([^}]*)\}", HTML).group(1)
    assert "left:12px" in skip_css
    assert "outline:3px solid var(--accent2)" in skip_css
    # Visible focus is never removed and covers every custom
    # control kind, not only native form elements.
    for selector in (".switch:focus-visible", "button:focus-visible",
                     "input:focus-visible", "select:focus-visible",
                     "textarea:focus-visible", "summary:focus-visible",
                     "a:focus-visible", "[tabindex]:focus-visible"):
        assert selector in HTML, selector
    assert "outline-offset:2px" in HTML


def test_no_global_shortcuts_hijacking_typing():
    # The wizard handler is the only document-level keydown; there
    # are no letter/arrow global shortcuts to fight with typing in
    # inputs, textareas or contenteditable, and arrow-key widgets
    # (select, radio group, range) stay native.
    assert HTML.count('document.addEventListener("keydown"') == 1
    assert "Arrow" not in HTML
    markup = HTML.split("<script>")[0]
    assert "contenteditable" not in markup
    for native in ('type="range"', 'type="radio"', "<select"):
        assert native in HTML
    # Plain-Enter submits ignore modifiers, repeat and IME.
    helpers = segment("const RENDER_CAPS", "async function api")
    for pin in ("function _plainEnter(e)", "!e.repeat",
                "!e.isComposing", "e.keyCode !== 229",
                "!e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey"):
        assert pin in helpers, pin
    for field in ("memq", "cmd", "apiKey"):
        assert f'$("{field}").addEventListener("keydown"' in HTML
    assert HTML.count("if (_plainEnter(e))") == 3
    assert 'if (e.key === "Enter") $("send").click()' not in HTML


# ------------------------------------------------------------ switches

def test_switches_ignore_repeat_and_modifiers_and_show_state():
    helpers = segment("const RENDER_CAPS", "async function api")
    for pin in ("function _switchKeydown(activate)",
                "e.repeat || e.isComposing",
                "e.ctrlKey || e.metaKey || e.altKey",
                'e.key === "Spacebar"'):
        assert pin in helpers, pin
    # Both switch sites (toggles, bool settings) use it.
    assert HTML.count("_switchKeydown(") == 3  # definition + 2 uses
    assert 'el.onkeydown = _switchKeydown(() => el.click());' in HTML
    assert "el.onkeydown = _switchKeydown(flip);" in HTML
    # Optimistic state with revert: refreshSettings does not
    # rebuild under focus, so the switch itself must reflect the
    # flip (class + aria-checked) or keyboard users see stale state.
    assert HTML.count('el.setAttribute("aria-checked", String(on));') == 2
    assert HTML.count('el.setAttribute("aria-checked", String(!on));') == 2
    assert "return true;" in segment(
        "async function refreshSettings", "async function refreshProviders")
    assert 'aria-pressed="${p===profile.autonomy_preset}"' in HTML


# ------------------------------------------------- focus after actions

def test_focus_restored_after_submit_doctor_and_connect():
    helpers = segment("const RENDER_CAPS", "async function api")
    assert "function _restoreFocusIfLost(el, wasFocused)" in helpers
    send = segment('$("send").onclick', '$("memq")')
    assert "sendWasFocused" in send
    assert '_restoreFocusIfLost($("send"), sendWasFocused);' in send
    doctor = segment("async function runDoctor", '$("doctorBtn").onclick')
    assert "doctorWasFocused" in doctor
    assert '_restoreFocusIfLost($("doctorBtn"), doctorWasFocused);' \
        in doctor
    save_key = segment('$("saveKey").onclick', "/* --- onboarding")
    # Hiding the auth box lands focus on the command box; a
    # rejected key returns focus to the field, selected.
    assert '$("authBox").hidden = true;' in save_key
    assert '$("cmd").focus();' in save_key
    assert '$("apiKey").focus(); $("apiKey").select();' in save_key


def test_approval_decide_guarded_and_focus_handed_off():
    approvals = segment("// Approvals are never capped", "const {jobs}")
    assert ".slice(" not in approvals  # never capped (render17)
    assert "_decidingApprovals.has(el.dataset.id)" in approvals
    assert "_decidingApprovals.add(el.dataset.id);" in approvals
    assert "_decidingApprovals.delete(el.dataset.id);" in approvals
    assert 'log("Approval not recorded: " + e.message);' in approvals
    # Removal focus hand-off lives in the shared restore helper.
    helpers = segment("const RENDER_CAPS", "async function api")
    for pin in ("index: _focusablesIn(box).indexOf(el)",
                "els[Math.min(Math.max(snap.index, 0), els.length - 1)]",
                "DOCUMENT_POSITION_FOLLOWING",
                'box.setAttribute("tabindex", "-1")'):
        assert pin in helpers, pin


def test_download_buttons_hand_off_focus_and_confirm_defers():
    download = segment("function renderDownload", "async function startDownload")
    assert "focusedDownloadBtn" in download
    assert "handOffDownloadFocus();" in download
    assert '$("voiceDownload").disabled = running;' in download
    # Native confirm/prompt stay (keyboard/SR handled, Escape
    # cancels, focus returns to the invoker); the poller-triggered
    # one additionally defers while typing or behind the wizard.
    # Five user-invoked gates: dedicated Chrome profile,
    # sign out, import/export, unpinned-checksum models,
    # download voice models.
    assert HTML.count("confirm(") == 5
    assert HTML.count("prompt(") == 1
    assert "if (typing || wizardOpen()) {" in download
    assert "downloadConsentPending = true;" in download
    assert 'document.addEventListener("focusout"' in HTML
    assert "e.relatedTarget" in HTML


# ------------------------------------------------------------ wizard

def test_wizard_modal_trap_and_step_focus():
    wizard = segment("let wizardReturnFocus", "\nrefresh().catch")
    for pin in (
        "wizardDismissed",
        "if (wizardOpen() || wizardDismissed) return;",
        '$("main").inert = true; $("skipLink").inert = true;',
        '$("main").inert = false; $("skipLink").inert = false;',
        "function closeWizard()",
        "back.isConnected && _isTabbable(back)",
        'else $("cmd").focus();',
        "function focusStepStart()",
        "const els = _focusablesIn($(\"wizard\"));",
        "const at = els.indexOf(document.activeElement);",
        "if (at === -1) {",
        '$("wback").disabled = !step;',
        '"Jarvis onboarding, step "',
        "step++; renderStep(); focusStepStart();",
        "renderStep(); focusStepStart(); };",
        "closeWizard();\n      refresh()",
        "let wizardBusy = false;",
    ):
        assert pin in wizard, pin
    assert 'id="wizardBox" tabindex="-1" role="dialog"' in HTML
    assert 'aria-modal="true"' in HTML
    # The old trap included the visibility-hidden Back button and
    # only wrapped at the ends, so escaped focus tabbed behind.
    assert "el.offsetParent !== null" not in HTML


def test_wizard_escape_enter_and_validation():
    wizard = segment("let wizardReturnFocus", "\nrefresh().catch")
    for pin in (
        'if (e.key === "Escape") {',
        "e.isComposing || e.keyCode === 229",
        'e.target.tagName === "SELECT"',
        "wizardDismissed = true; closeWizard();",
        'e.preventDefault(); $("wnext").click();',
        'el.setAttribute("aria-invalid", "true")',
        'role="alert" id="w_required">Your name, assistant name',
        "if (firstBad) firstBad.focus();",
        'err.setAttribute("tabindex", "-1"); err.focus();',
    ):
        assert pin in wizard, pin


# ------------------------------------------------------------ shell

def test_shell_orb_and_panel_keyboard():
    assert 'role="button" tabindex="0"' in ORB
    # Initial state is honestly unknown until the first poll
    # lands; claiming idle before any status is a false state.
    assert 'data-state="unknown"' in ORB
    assert 'aria-label="Jarvis status: unknown. Open panel"' in ORB
    assert "#orb:focus-visible{outline:3px solid" in ORB
    assert 'orb.addEventListener("keydown"' in ORB
    assert "e.repeat || e.isComposing" in ORB
    assert "e.ctrlKey || e.metaKey || e.altKey" in ORB
    assert "button:focus-visible,input:focus-visible" in SHELL
    assert 'id="panelFrame"' in SHELL
    assert 'document.getElementById("panelFrame").focus();' in SHELL
    assert 'document.getElementById("key").addEventListener("keydown"' \
        in SHELL
    assert 'role="status"' in SHELL


# ---------------------------------------------------------- behaviour

NODE_HARNESS = r"""
"use strict";
const assert = require("assert");
global.Node = {DOCUMENT_POSITION_FOLLOWING: 4};
global.CSS = {escape: s => s};
global.getComputedStyle = el => ({
  display: el._display || "block",
  visibility: el._visibility || "visible"});
function el(tag, opts) {
  const e = Object.assign({tagName: tag, id: "", dataset: {},
    disabled: false, hidden: false, parentElement: null,
    _attrs: {},
    getAttribute(k) { return k in this._attrs ? this._attrs[k] : null; },
    setAttribute(k, v) { this._attrs[k] = String(v); },
    removeAttribute(k) { delete this._attrs[k]; },
    focus() { document.activeElement = this; }}, opts || {});
  return e;
}
function box(children, opts) {
  const b = el("DIV", opts);
  b.children = children || [];
  b.scrollTop = 0; b.scrollLeft = 0; b._html = ""; b._next = null;
  b._following = [];
  b.contains = function (c) {
    return c === this || this.children.includes(c); };
  b.querySelector = function (sel) {
    return this.children.find(c => "#" + c.id === sel) || null; };
  b.querySelectorAll = function () { return this.children; };
  b.compareDocumentPosition = function (c) {
    return this._following.includes(c) ? 4 : 1; };
  Object.defineProperty(b, "innerHTML", {
    set(v) { this._html = v;
      if (this._next) { this.children = this._next; this._next = null; } },
    get() { return this._html; }});
  return b;
}
global.document = {activeElement: null,
  body: el("BODY"), _all: [],
  querySelectorAll() { return this._all; }};
__HELPERS__

// Removed control: focus lands on the control at the same tab
// position (next approval), never on body.
const deny1 = el("BUTTON", {dataset: {decide: "deny", id: "a1"}});
const box1 = box([el("BUTTON", {dataset: {decide: "once", id: "a1"}}),
  deny1, el("BUTTON", {dataset: {decide: "once", id: "a2"}})]);
document.activeElement = deny1;
const nextDeny = el("BUTTON", {dataset: {decide: "deny", id: "a2"}});
box1._next = [el("BUTTON", {dataset: {decide: "once", id: "a2"}}),
  nextDeny];
setHTML(box1, "<p>one left</p>");
// Same tab position: Deny of the next approval.
assert.strictEqual(document.activeElement, nextDeny);

// Last item removed, region still visible: region takes focus.
const forget = el("BUTTON", {dataset: {forget: "fact:1"}});
const box2 = box([forget]);
document.activeElement = forget;
box2._next = [];
setHTML(box2, "Nothing remembered yet.");
assert.strictEqual(document.activeElement, box2);
assert.strictEqual(box2.getAttribute("tabindex"), "-1");

// Region emptied and hidden (last approval): next visible
// control after the region takes focus.
const approve = el("BUTTON", {dataset: {decide: "once", id: "a9"}});
const box3 = box([approve]);
box3.parentElement = el("SECTION", {hidden: true});
const after = el("BUTTON", {dataset: {preset: "balanced"}});
box3._following = [after];
document._all = [after];
document.activeElement = approve;
box3._next = [];
setHTML(box3, "");
assert.strictEqual(document.activeElement, after);
document._all = [];

// Exact identity still wins over tab position (render17), and a
// disabled exact match falls back to the neighbour.
const pause = el("BUTTON", {dataset: {pause: "t1"}});
const box4 = box([el("BUTTON", {dataset: {cancel: "t0"}}), pause]);
document.activeElement = pause;
const pause2 = el("BUTTON", {dataset: {pause: "t1"}});
box4._next = [pause2, el("BUTTON", {dataset: {cancel: "t2"}})];
setHTML(box4, "<p>tick</p>");
assert.strictEqual(document.activeElement, pause2);
document.activeElement = pause2;
const neighbour = el("BUTTON", {dataset: {resume: "t1"}});
box4._next = [el("BUTTON", {dataset: {pause: "t1"}, disabled: true}),
  neighbour];
setHTML(box4, "<p>paused</p>");
assert.strictEqual(document.activeElement, neighbour);

// Wiring summary: focus and disclosure open state survive.
const details = el("DETAILS", {open: true});
const summary = el("SUMMARY", {parentElement: details});
const box5 = box([summary]);
document.activeElement = summary;
const details2 = el("DETAILS", {open: false});
const summary2 = el("SUMMARY", {parentElement: details2});
box5._next = [summary2];
setHTML(box5, "<details>new</details>");
assert.strictEqual(document.activeElement, summary2);
assert.strictEqual(details2.open, true);

// Select value preserved only when still offered; an empty
// snapshot value never clobbers the rebuilt selection.
const sel = el("SELECT", {id: "chromeProfileSelect",
  value: "selected:Profile 1"});
const box6 = box([]);
box6.id = "chromeProfileSelect"; box6.tagName = "SELECT";
box6.contains = c => c === box6;
box6.value = "selected:Profile 1";
box6.options = [{value: "primary"}, {value: "selected:Profile 1"}];
document.activeElement = box6;
setHTML(box6, "<option>rebuilt</option>");
assert.strictEqual(document.activeElement, box6);
assert.strictEqual(box6.value, "selected:Profile 1");
box6.value = "";
setHTML(box6, "<option>rebuilt2</option>");
assert.strictEqual(box6.value, "");
box6.value = "primary";
const snapEmpty = {id: "chromeProfileSelect", tag: "SELECT",
  data: {}, index: -1, value: ""};
_restoreFocus(box6, snapEmpty);
assert.strictEqual(box6.value, "primary");

// Checkbox checked state survives a rebuild.
const check = el("INPUT", {type: "checkbox", checked: true,
  dataset: {setting: "x"}});
const box7 = box([check]);
document.activeElement = check;
const check2 = el("INPUT", {type: "checkbox", checked: false,
  dataset: {setting: "x"}});
box7._next = [check2];
setHTML(box7, "<p>changed</p>");
assert.strictEqual(document.activeElement, check2);
assert.strictEqual(check2.checked, true);

// Tabbable set: disabled/hidden/invisible/tabindex=-1/hidden
// inputs excluded; a radio group contributes one stop.
const radios = [el("INPUT", {type: "radio", name: "p", checked: false}),
  el("INPUT", {type: "radio", name: "p", checked: true}),
  el("INPUT", {type: "radio", name: "p", checked: false})];
const box8 = box([
  el("BUTTON", {disabled: true}),
  el("BUTTON", {hidden: true}),
  el("BUTTON", {_visibility: "hidden"}),
  el("BUTTON", {_display: "none"}),
  el("SPAN", {_attrs: {tabindex: "-1"}}),
  el("INPUT", {type: "hidden"}),
  ...radios,
  el("BUTTON", {})]);
const tabbables = _focusablesIn(box8);
assert.strictEqual(tabbables.length, 2);
assert.strictEqual(tabbables[0], radios[1]);

// Plain Enter: only an unmodified, non-repeat, non-IME Enter.
assert.strictEqual(_plainEnter({key: "Enter"}), true);
for (const bad of [{key: "Enter", shiftKey: true},
    {key: "Enter", ctrlKey: true}, {key: "Enter", metaKey: true},
    {key: "Enter", altKey: true}, {key: "Enter", repeat: true},
    {key: "Enter", isComposing: true},
    {key: "Enter", keyCode: 229}, {key: "a"}, {key: "Tab"}])
  assert.strictEqual(_plainEnter(bad), false, JSON.stringify(bad));

// Switch keys: Enter/Space activate once; repeat, modifiers and
// navigation keys never do.
let flips = 0, prevented = 0;
const handler = _switchKeydown(() => flips++);
const ev = extra => Object.assign(
  {preventDefault: () => prevented++}, extra);
handler(ev({key: "Enter"}));
handler(ev({key: " "}));
handler(ev({key: "Spacebar"}));
assert.strictEqual(flips, 3); assert.strictEqual(prevented, 3);
for (const bad of [{key: " ", repeat: true},
    {key: "Enter", ctrlKey: true}, {key: " ", altKey: true},
    {key: "Tab"}, {key: "ArrowDown"}, {key: "a"}])
  handler(ev(bad));
assert.strictEqual(flips, 3);

// Restore-if-lost: only when focus actually fell to body.
const send = el("BUTTON", {});
document.activeElement = document.body;
_restoreFocusIfLost(send, true);
assert.strictEqual(document.activeElement, send);
const elsewhere = el("INPUT", {type: "text"});
document.activeElement = elsewhere;
_restoreFocusIfLost(send, true);
assert.strictEqual(document.activeElement, elsewhere);
document.activeElement = document.body;
_restoreFocusIfLost(send, false);
assert.strictEqual(document.activeElement, document.body);
console.log("kbd18-node-ok");
"""


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available for JS behaviour checks")
def test_focus_helpers_behaviour_under_node(tmp_path):
    esc_num = segment("const esc", "/* --- render economy")
    helpers = segment("const RENDER_CAPS", "async function api")
    script = NODE_HARNESS.replace("__HELPERS__", esc_num + helpers)
    path = tmp_path / "kbd18_harness.js"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(path)], capture_output=True, text=True,
        timeout=60, encoding="utf-8")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "kbd18-node-ok" in proc.stdout
