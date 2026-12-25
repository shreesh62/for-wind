"""Audit a11y18 holdouts: panel accessibility semantics.

Defects pinned (all present on base bf03c9e): polled containers
(progress/download/setup/doctor) were aria-live, so a screen
reader re-read whole cards with ticking clocks/byte counts every
poll, while approvals, task transitions, download completion and
several direct-action results were never announced; sections were
unnamed (not landmarks); the provider key input carried a
duplicate aria-label (the generic first one won); repeated list
buttons (Approve/Deny/Cancel/Delete/Edit...) had identical names
with no item context; preset active state and step status were
colour/symbol only; progressbar values were unclamped and the
indeterminate bar was aria-hidden; the orb canvas had an
aria-label with no role, wizard steps used extra <h1>s and
symbol dots, and its focus trap could land on the hidden Back
button; list regions were divs; the shell panel had no viewport,
main, h1 or status regions.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
SHELL = (ROOT / "shell/src/panel.html").read_text(encoding="utf-8")
STATIC = HTML.split("<script>")[0]


class Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []          # (tag, dict, raw_attr_names)
        self.label_depth = 0
        self.controls = []      # (tag, attrs, inside_label)

    def handle_starttag(self, tag, attrs):
        names = [a for a, _ in attrs]
        self.tags.append((tag, dict(attrs), names))
        if tag == "label":
            self.label_depth += 1
        if tag in ("input", "select", "textarea"):
            self.controls.append((tag, dict(attrs), self.label_depth > 0))

    def handle_endtag(self, tag):
        if tag == "label" and self.label_depth:
            self.label_depth -= 1


def parsed(text=STATIC):
    p = Tags()
    p.feed(text)
    return p


def segment(start, end, text=HTML):
    i = text.index(start)
    return text[i:text.index(end, i)]


# ---------------------------------------------------------- landmarks

def test_document_landmarks_headings_and_meta():
    p = parsed()
    by_tag = {}
    for tag, attrs, _ in p.tags:
        by_tag.setdefault(tag, []).append(attrs)
    assert by_tag["html"][0]["lang"] == "en"
    assert any(a.get("name") == "viewport"
               and "width=device-width" in a.get("content", "")
               and "maximum-scale" not in a.get("content", "")
               for a in by_tag["meta"])
    assert "<title>Jarvis</title>" in STATIC
    assert len(by_tag["main"]) == 1
    assert by_tag["main"][0].get("id") == "main"
    assert by_tag["main"][0].get("tabindex") == "-1"
    assert len(by_tag["h1"]) == 1
    # Wizard steps must not mint extra h1s inside the dialog.
    assert "<h1" not in HTML.split("<script>")[1]
    # Skip link (kbd18 merge): explicit JS focus to the command
    # input, which stays in the tab order (no tabindex=-1 on it).
    skip = [a for t, a, _ in p.tags
            if t == "a" and a.get("class") == "skip"][0]
    assert skip["href"] == "#cmd" and skip.get("id") == "skipLink"
    # Every section is a named region labelled by its heading.
    heading_ids = {a["id"] for t, a, _ in p.tags
                   if t == "h2" and a.get("id")}
    sections = by_tag["section"]
    assert len(sections) == 21
    for attrs in sections:
        assert attrs.get("aria-labelledby") in heading_ids, attrs
    # Degraded notices are alerts, not unnamed nested sections.
    assert "`<section><p" not in HTML
    assert '<div id="degraded" role="alert">' in STATIC


def test_shell_panel_landmarks_and_status():
    p = parsed(SHELL.split("<script")[0])
    by_tag = {}
    for tag, attrs, _ in p.tags:
        by_tag.setdefault(tag, []).append(attrs)
    assert by_tag["html"][0]["lang"] == "en"
    assert any(a.get("name") == "viewport" for a in by_tag["meta"])
    assert len(by_tag["main"]) == 1
    assert len(by_tag["h1"]) == 1 and "h2" not in by_tag
    ids = {a.get("id"): a for _, a, _ in p.tags if a.get("id")}
    assert ids["queue"].get("role") == "status"
    assert ids["keystate"].get("role") == "status"
    assert by_tag["iframe"][0].get("title")


# ---------------------------------------------------------- live regions

def test_polled_regions_not_live_announcer_speaks_transitions():
    # Chatty on base: these re-render on timers with ticking
    # elapsed/byte/percent text inside aria-live containers.
    for region in ("progress", "downloadOut", "setupList", "doctorOut"):
        tag = re.search(rf'<\w+[^>]*id="{region}"[^>]*>', STATIC).group(0)
        assert "aria-live" not in tag, tag
    # One polite + one assertive announcer, present from load.
    assert '<p id="srStatus" class="sr-only" role="status"></p>' in STATIC
    assert '<p id="srAlert" class="sr-only" role="alert"></p>' in STATIC
    assert ".sr-only{" in HTML
    # Direct-action errors are assertive; background transitions
    # go through the polite default.
    assert 'announce(label + " failed: " + e.message, true)' in HTML
    assert 'announce("Doctor could not run: " + e.message, true)' in HTML
    # Approvals announce on arrival (incl. first load), never capped.
    assert "_seenApprovals" in HTML
    assert "approval waiting for your decision" in HTML
    assert "approvals.map(a =>" in HTML
    assert "approvals.slice" not in HTML
    # Answer live region stays in the DOM (hidden only while
    # empty) so inserting text is actually announced.
    assert '<div id="answer" aria-live="polite"></div>' in STATIC
    assert "#answer:empty{display:none}" in HTML
    assert '$("answer").style.display' not in HTML
    # Auth + wizard errors are alerts associated with their fields.
    assert '<p id="authErr" class="err" role="alert"></p>' in STATIC
    assert 'aria-describedby="authHelp authErr"' in STATIC
    assert 'id="w_err" role="alert"' in HTML
    assert 'role="alert" id="w_required"' in HTML
    assert '<span id="killState" class="muted" role="status">' in STATIC


# ---------------------------------------------------------- names/labels

def test_no_duplicate_attributes_and_every_control_named():
    # Duplicate attributes: the first wins in HTML parsing, so the
    # provider input was named generic "API key", not per-provider.
    for text in (HTML, SHELL):
        for m in re.finditer(r"<(input|select|button|textarea)\b[^>]*>",
                             text, re.S):
            tag = re.sub(r"\$\{[^}]*\}", '""', m.group(0))
            names = re.findall(r'([\w-]+)\s*=', tag)
            assert len(names) == len(set(names)), m.group(0)
    assert 'aria-label="${esc(p.name)} API key"' in HTML
    p = parsed()
    label_fors = {a["for"] for t, a, _ in p.tags
                  if t == "label" and a.get("for")}
    for tag, attrs, inside_label in p.controls:
        named = (inside_label or attrs.get("aria-label")
                 or attrs.get("id") in label_fors)
        assert named, (tag, attrs)
    # Visible label must be the accessible name (voice control):
    # no aria-label overriding a real <label for>.
    for cid in ("cmd", "apiKey", "memq", "chromeProfileSelect",
                "user_name", "assistant_name", "wake_phrase",
                "voicePick"):
        tag = re.search(rf'<\w+[^>]*id="{cid}"[^>]*>', STATIC).group(0)
        assert "aria-label" not in tag, tag
        assert cid in label_fors, cid
    # Placeholder-labelled controls: name matches the visible text.
    for tag, attrs, inside_label in p.controls:
        if attrs.get("placeholder") and attrs.get("aria-label"):
            assert attrs["aria-label"] == attrs["placeholder"], attrs
    # Wizard language select and radio group are named.
    assert '<select id="w_lang" aria-label="Language">' in HTML
    assert 'role="radiogroup" aria-labelledby="wPresetH"' in HTML
    assert '<legend class="sr-only">Cursor display options</legend>' in HTML


def test_repeated_list_buttons_have_item_context():
    for marker in (
        'aria-label="Approve once: ${esc(a.action)}"',
        'aria-label="Always allow: ${esc(a.action)}"',
        'aria-label="Deny: ${esc(a.action)}"',
        'aria-label="Cancel job: ${esc(clipText(j.goal',
        'aria-label="Done: ${esc(clipText(n.title',
        'aria-label="Delete standing rule: ${esc(r.toggle)}',
        'aria-label="Save key for ${esc(p.name)}"',
        'aria-label="Test ${esc(p.name)} key"',
        'aria-label="Delete ${esc(p.name)} key"',
        'aria-label="Edit memory: ${esc(clipText(i.text',
        'aria-label="Forget memory: ${esc(clipText(i.text',
        'aria-label="Sign in to ${esc(h.service)} as ${esc(h.username)}"',
        'aria-label="Rotate credential for ${esc(h.label || h.service)}',
        'aria-label="Delete credential for ${esc(h.label || h.service)}',
        'aria-label="Pause task: ${esc(clipText(t.goal',
        'aria-label="Resume task: ${esc(clipText(t.goal',
        'aria-label="Cancel task: ${esc(clipText(t.goal',
    ):
        assert marker in HTML, marker
    # Preset selection and toggle level are not colour/text-only.
    assert 'aria-pressed="${p===profile.autonomy_preset}"' in HTML
    assert 'role="group" aria-label="Autonomy preset"' in STATIC
    assert 'aria-label="${esc(t.label)}, level ${esc(t.level)} of 3"' in HTML
    assert 'aria-checked="${!!t.enabled}"' in HTML
    assert 'aria-checked="${!!s.value}"' in HTML


def test_list_semantics_and_decorative_hidden():
    for cid in ("approvals", "toggles", "settingsList", "providers",
                "rules", "jobs", "notifications", "memory", "tasks",
                "credentials"):
        assert '<ul class="plain' in STATIC
        assert re.search(rf'<ul[^>]*id="{cid}"', STATIC), cid
    assert 'class="plain" id="approvals"' in STATIC
    for item in ('<li class="approval">', '<li class="toggle">',
                 '<li class="doctor-check">'):
        assert item in HTML, item
    # Cap notes inside a <ul> are wrapped in <li>, never bare <p>.
    assert "function capNoteLi(shown, total, noun)" in HTML
    # Orb (visual18 merge): role=img with a live-updated status
    # label plus fallback text; adjacent visible state text too.
    assert 'role="img"' in STATIC
    assert '"Jarvis status: " + label' in HTML
    # Wizard dots and step symbols are decorative; words carry state.
    assert 'id="wdots" aria-hidden="true"' in STATIC
    assert 'id="wstepText" role="status"' in STATIC
    assert '"Step " + (step + 1) + " of " + steps.length' in HTML
    assert '<span aria-hidden="true">${stepMark(st.status)}</span>' in HTML
    assert '<span class="sr-only">${esc(st.status)}:</span>' in HTML


def test_dialog_semantics_and_focus_trap():
    assert 'role="dialog" aria-modal="true" aria-label="Jarvis onboarding"' \
        in STATIC
    # Trap must skip the visibility:hidden Back button on step 0.
    assert 'st.visibility === "hidden"' in HTML  # _isTabbable
    assert "function _focusablesIn(box)" in HTML
    # Step changes move focus into the new step; finishing and
    # Escape both return focus to where the wizard was opened.
    assert "function focusStepStart()" in HTML
    assert "closeWizard()" in HTML
    assert "back.isConnected && _isTabbable(back)) back.focus()" in HTML


def test_progressbar_values_clamped_and_unknown_honest():
    # Download: percent clamped before display/aria, unknown stays
    # unknown (no fake valuenow), valuetext spells it out.
    # panelui39: 100 only when status is done, else capped at 99.
    assert 'job.status === "done" ? 100 : 99' in HTML
    assert 'aria-valuetext="In progress, amount unknown"' in HTML
    assert 'aria-label="Voice model download progress"' in HTML
    # Task bar: steps_done clamped to [0, steps_total], labelled
    # with the goal; indeterminate bar is a real progressbar with
    # no valuenow instead of aria-hidden decoration.
    assert "Math.max(0, Math.min(stepsTotal, num(t.steps_done)))" in HTML
    assert 'aria-label="Progress for ${esc(clipText(t.goal' in HTML
    assert 'class="bar indeterminate" role="progressbar"' in HTML
    assert 'class="bar indeterminate" aria-hidden' not in HTML
    # Null fraction semantics from earlier audits are preserved.
    assert "const frac = num(t.fraction, null);" in HTML
    assert "frac != null && stepsTotal != null && stepsTotal > 0" in HTML


# ---------------------------------------------------------- behaviour (node)

NODE = pytest.mark.skipif(shutil.which("node") is None,
                          reason="node unavailable")


def run_node(script: str) -> str:
    r = subprocess.run(["node", "-e", script], capture_output=True,
                       text=True, timeout=30, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout


@NODE
def test_announce_polite_assertive_and_repeat():
    fn = segment("function announce(", "\n}\n") + "\n}\n"
    out = run_node("""
const els = {srStatus: {textContent: "x"}, srAlert: {textContent: "y"}};
const $ = id => els[id];
let raf = [];
const requestAnimationFrame = cb => raf.push(cb);
""" + fn + """
announce("Task done.");
console.log("cleared:" + JSON.stringify(els.srStatus.textContent));
raf.splice(0).forEach(cb => cb());
console.log("polite:" + els.srStatus.textContent);
announce("Task done.");           // repeat must re-announce
raf.splice(0).forEach(cb => cb());
console.log("repeat:" + els.srStatus.textContent);
announce("Boom", true);
raf.splice(0).forEach(cb => cb());
console.log("alert:" + els.srAlert.textContent);
announce(""); announce(null);
console.log("empty-ok:" + els.srStatus.textContent);
""")
    assert "cleared:\"\"" in out
    assert "polite:Task done." in out
    assert "repeat:Task done." in out
    assert "alert:Boom" in out
    assert "empty-ok:Task done." in out


@NODE
def test_progress_announces_only_attention_transitions():
    words = segment("const STATE_WORDS", "function elapsedWords")
    render = segment("let _taskStates", "async function refreshProgress")
    out = run_node("""
const RENDER_CAPS = {progressTasks: 20, progressSteps: 30,
  goalChars: 300, evidenceChars: 500};
const esc = v => String(v ?? "");
const num = (v, f = 0) => v == null ? f : Number(v);
const clipText = (v, m) => String(v ?? "").slice(0, m);
const capNote = () => "";
const elapsedWords = () => "1s";
const stepMark = () => "*";
let notes = [], html = "";
const announce = (m, a) => notes.push(m);
const box = {};
const $ = () => box;
const setHTML = (b, h) => { html = h; };
const setState = () => {};
const api = async () => {};
const progressPoller = {kick() {}};
""" + words + render + """
const t = (id, state, extra = {}) =>
  ({id, goal: "Goal " + id, state, steps: [], ...extra});
renderProgress({tasks: [t(1, "running")]});
console.log("seed:" + notes.length);
renderProgress({tasks: [t(1, "running", {elapsed_s: 99})]});
console.log("tick:" + notes.length);
renderProgress({tasks: [t(1, "done")]});
console.log("done:" + notes.join("|"));
renderProgress({tasks: [t(1, "done")]});
console.log("again:" + notes.length);
renderProgress({tasks: [t(1, "done"), t(2, "waiting_approval")]});
console.log("new:" + notes[notes.length - 1]);
renderProgress({tasks: []});
renderProgress({tasks: [t(3, "error")]});
console.log("after-empty:" + notes[notes.length - 1]);
// Clamped determinate bar + honest indeterminate bar.
renderProgress({tasks: [t(4, "running",
  {fraction: 2, steps_total: 4, steps_done: 99})]});
console.log("clamp:" + /aria-valuenow="4"/.test(html)
  + ":" + html.includes('aria-valuetext="4 of 4 steps complete"'));
renderProgress({tasks: [t(5, "running",
  {fraction: null, steps_total: null, steps_done: null})]});
console.log("indet:" + html.includes('role="progressbar"')
  + ":" + !html.includes("aria-valuenow")
  + ":" + html.includes("amount unknown"));
""")
    assert "seed:0" in out
    assert "tick:0" in out
    assert "done:Goal 1: Done" in out
    assert "again:1" in out
    assert "new:Goal 2: Waiting for your approval" in out
    assert "after-empty:Goal 3: Something went wrong" in out
    assert "clamp:true:true" in out
    assert "indet:true:true:true" in out


@NODE
def test_download_announces_only_terminal_transitions():
    render = segment("let _downloadStatus", "async function pollDownload")
    out = run_node("""
const RENDER_CAPS = {downloadModels: 50, evidenceChars: 500};
const esc = v => String(v ?? "");
const num = (v, f = 0) =>
  (v == null || typeof v === "boolean" || v === "") ? f : Number(v);
const clipText = (v, m) => String(v ?? "").slice(0, m);
const fmtBytes = () => "1 MB";
const fmtEta = () => "";
const DOWNLOAD_LABELS = {};
let notes = [], html = "";
const announce = (m, a) => notes.push((a ? "!" : "") + m);
const els = {downloadOut: {}, voiceCancel: {}, voiceRetry: {},
  voiceDownload: {}};
const $ = id => els[id];
const setHTML = (b, h) => { html = h; };
const document = {activeElement: null};
""" + render + """
renderDownload({status: "done", percent: 100, models: []});
console.log("seed:" + notes.length);
renderDownload({status: "running", percent: 140, models: []});
console.log("run:" + notes.length
  + ":" + html.includes('aria-valuenow="99"'));
renderDownload({status: "running", percent: null, models: []});
console.log("unknown:" + !html.includes("aria-valuenow")
  + ":" + html.includes("amount unknown"));
renderDownload({status: "done", percent: 100, models: []});
console.log("done:" + notes.join("|"));
renderDownload({status: "done", percent: 100, models: []});
console.log("again:" + notes.length);
renderDownload({status: "running", percent: 10, models: []});
renderDownload({status: "error", detail: "disk gone", models: []});
console.log("err:" + notes[notes.length - 1]);
""")
    assert "seed:0" in out
    assert "run:0:true" in out
    assert "unknown:true:true" in out
    assert "done:Voice models downloaded and checksum-verified." in out
    assert "again:1" in out
    assert "err:!Voice model download error: disk gone" in out
