"""Audit onboard19 holdouts: onboarding wizard + QUICKSTART.

Defects pinned (walked as a brand-new non-technical user):
no visible skip (hidden Escape only) and no way to reopen the
wizard after pausing or finishing; Back/refresh wiped typed
answers and re-showed factory defaults instead of saved values;
placeholder-only fields, unexplained wake phrase/language and
bare preset names; free-text provider id jargon; a pasted key
was saved but never tested, then a "Done" screen claimed
readiness even when the key was skipped; no Chrome-profile or
voice step (voice optional/off-by-default was never stated in
the wizard); API failures on screens without an error slot were
logged behind the modal (invisible dead end); giant oval preset
radios; the finish button below the fold on narrow screens;
optional checklist items counted as blocking; "for default" in
the header. QUICKSTART pointed at non-existent
"Settings -> ..." submenus and never said where the panel key
lives or what the wizard screens are called.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
SHELL = (ROOT / "shell/src/panel.html").read_text(encoding="utf-8")
QUICK = (ROOT / "docs/QUICKSTART.md").read_text(encoding="utf-8")


def wizard() -> str:
    i = HTML.index("/* --- onboarding wizard:")
    return HTML[i:HTML.index("\nrefresh().catch", i)]


# ---------------------------------------------------------- screens/copy

def test_six_screens_plain_language_in_order():
    heads = ["Meet your Jarvis", "You", "How freely may it act?",
             "Model provider (optional)",
             "Chrome and voice (optional)", "Setup summary"]
    w = wizard()
    positions = [w.index(f">{h}</h2>") if h != "How freely may it act?"
                 else w.index('id="wPresetH">How freely may it act?</h2>')
                 for h in heads]
    assert positions == sorted(positions)
    assert len(set(positions)) == 6
    assert 'id="wdots" aria-hidden="true">● ○ ○ ○ ○ ○<' in HTML
    # Every screen heading uses the large wizard title style,
    # not the small uppercase section style.
    assert w.count('class="wizardTitle"') == 6
    for phrase in (
        "Do this later", "Run setup again",
        "Voice listening\n    stays off unless you turn it on later",
        "Payments, sends and\n    deletes always ask you first",
        "Only used if you turn voice on later",
        "Listening is off by default",
        "The language Jarvis replies in",
        "payments always ask\n    first, and voice listening stays off",
        "never\n    uses Chromium",
        "Never paste passwords in chat",
        "optional and off by default",
        "Download voice\n    models",
        "Start listening",
    ):
        assert phrase in w, phrase
    # No fake readiness claim anywhere in the wizard.
    assert ">Done</h2>" not in w
    assert "Ask it anything, schedule anything" not in w


def test_visible_labels_and_preset_explanations():
    w = wizard()
    for fid, label in (("w_user", "Your name"),
                       ("w_assistant", "Assistant name"),
                       ("w_wake", "Wake phrase"),
                       ("w_lang", "Language"),
                       ("w_provider", "Provider"),
                       ("w_key", "Paste API key (optional)")):
        assert f'<label for="{fid}">{label}</label>' in w, fid
    # Presets explain themselves in plain words, capitalised,
    # with the hard floors stated; values stay the API values.
    for pin in ('["cautious", "Cautious"', '["balanced", "Balanced"',
                '["limitless", "Limitless"',
                "Asks before email, messages, code",
                "Acts on its own in the browser, files and code",
                "Acts on its own almost everywhere"):
        assert pin in w, pin
    assert 'role="radiogroup" aria-labelledby="wPresetH"' in w
    # Radios are radios, not full-width ovals.
    assert '#wizard input[type="radio"]{width:24px;height:24px;' in HTML


# ------------------------------------------------- skip / resume / reopen

def test_skip_escape_and_reopen_are_one_consistent_pause():
    w = wizard()
    assert '<button class="ghost" id="wskip">Do this later</button>' in HTML
    assert '<button id="reopenWizard" class="ghost">Run setup again</button>' in HTML
    # Settings section owns the reopen button.
    settings = HTML[HTML.index('id="settingsH"'):HTML.index('id="profileH"')]
    assert 'id="reopenWizard"' in settings
    assert '$("wskip").onclick = dismissWizard;' in w
    # Escape routes through the same pause as the button.
    esc_block = w[w.index('if (e.key === "Escape") {'):]
    assert "dismissWizard();" in esc_block[:600]
    assert "wizardDismissed = true; closeWizard();" in w
    assert "captureWizardDraft();" in w
    # Reopen clears only the session dismissal, resets nothing.
    assert "wizardDismissed = false;\n  startWizard();" in w
    assert "Nothing is reset." in HTML
    # Pausing tells the user where setup lives now.
    assert "Setup paused. Reopen it any time with Run setup again" in w
    # Busy saves cannot be dismissed out from under the request.
    assert "if (!wizardOpen() || wizardBusy) return;" in w
    assert 'id="wskip">Do this later</button>' in HTML
    # Sticky nav: Back / Do this later / Continue stay reachable
    # on narrow screens instead of below the fold.
    assert ".wizardNav{display:flex" in HTML
    assert "position:sticky;bottom:-28px" in HTML


def test_draft_keeps_answers_never_the_key():
    w = wizard()
    assert 'const WIZARD_DRAFT_KEY = "jarvis_wizard_draft";' in w
    assert "sessionStorage.setItem(WIZARD_DRAFT_KEY" in w
    # The key is explicitly stripped before any storage write and
    # capture never reads the key field.
    assert "delete wizardDraft.key; delete wizardDraft.api_key;" in w
    capture = w[w.index("function captureWizardDraft()"):]
    capture = capture[:capture.index("\n}\n")]
    assert "w_key" not in capture
    for field in ("user", "assistant", "wake", "lang", "provider"):
        assert f'"{field}"' in capture, field
    assert "wizardDraft.preset = preset.value" in capture
    # Back captures before re-rendering; inputs capture live.
    back = w[w.index('$("wback").onclick'):]
    assert back.index("captureWizardDraft();") < back.index("renderStep()")
    assert 'el.addEventListener("input"' in w
    assert 'el.addEventListener("change", captureWizardDraft)' in w
    # Refresh/reopen seeds from the saved profile, draft wins,
    # and the reserved default name is never prefilled.
    assert "function seedWizardFromProfile()" in w
    assert 'profile.user_name !== "default"' in w
    assert "seedWizardFromProfile();\n  step =" in w
    # Finishing clears the draft; the header never says "for default".
    assert "clearWizardDraft();" in w
    assert 'profile.user_name !== "default"\n    ? "for "' in HTML
    # The safety exception is stated where the key is pasted.
    assert "the key is not kept if you" in w


# ------------------------------------------------------------- key step

def test_key_step_masked_select_tested_honest():
    w = wizard()
    # Provider is a plain-language choice, not a typed id.
    assert 'id="w_provider" aria-label="Provider"' in w
    assert '["nvidia", "NVIDIA (free)"]' in w
    assert '["openrouter", "OpenRouter (free models)"]' in w
    assert "Provider id (nvidia)" not in w
    # Masked, never echoed, cleared immediately after saving.
    assert '<input id="w_key" type="password" autocomplete="off"' in w
    assert '$("w_key").value = "";' in w
    assert "never shown again" in w
    # Save then real test, result shown before advancing; a
    # non-green result does not dead-end or claim success.
    save_at = w.index("/key`,")
    test_at = w.index("/test`,")
    assert save_at < test_at
    for phrase in ("Save and test key", "Skip for now",
                   "Key saved and tested",
                   "Key saved, but the test did not pass yet",
                   "Saved is not the same as working",
                   "Key saved, but the test could not run",
                   "That key was not saved"):
        assert phrase in w, phrase
    assert 'state === "green"' in w
    # Already-saved key state is reported on reopen (state only).
    assert "function loadWizardKeyState()" in w
    assert "A key is already saved for" in w
    assert "keySavedProvider" in w


# ------------------------------------------------------- errors / finish

def test_every_screen_has_visible_actionable_errors():
    w = wizard()
    # One alert slot per screen: failures are never only logged
    # behind the modal.
    assert w.count('id="w_err" role="alert"') == 6
    for phrase in ("Your details were not saved",
                   "That choice was not saved",
                   "That key was not saved",
                   "Setup could not be marked finished",
                   "Do this later and reopen"):
        assert phrase in w, phrase
    # Validation names the actual problem per field.
    for phrase in ("is empty.", "80 characters max",
                   'cannot be \\"default\\"',
                   "Try your first"):
        assert phrase in w, phrase
    assert 'role="alert" id="w_required">Your name, assistant name' in w
    # Busy feedback on the primary button.
    for phrase in ('"Saving…"', '"Saving and testing…"',
                   '"Finishing…"', "nextBtn.disabled = true"):
        assert phrase in w, phrase


def test_finish_summary_is_honest_about_leftovers():
    w = wizard()
    assert "function loadWizardSummary()" in w
    # The summary read is bounded like the other setup reads:
    # a hung request must not wedge the finish screen forever.
    summary = w.split("async function loadWizardSummary()", 1)[1]
    assert 'api("/api/panel/setup",' in summary
    assert "{timeoutMs: 15000}" in summary.split(
        "const items", 1)[0]
    for phrase in ("Not finished yet:", "needed item",
                   "plus optional items",
                   "Everything needed is done.",
                   "optional items below can be done later",
                   "Finish for now", "Start using Jarvis",
                   "Could not check the Setup checklist",
                   "does not mean setup failed"):
        assert phrase in w, phrase
    # Optional items never inflate the blocking count.
    assert "setup.diagnosis.blocking" in w
    # Summary list uses the shared render cap + honest cap note.
    assert "items.slice(0, RENDER_CAPS.setup)" in w
    assert 'capNote(shown.length, items.length, "setup items")' in w


def test_preserved_panel_invariants():
    # Approvals are never capped/clipped (standing rule).
    assert "approvals.map(a =>" in HTML
    assert "approvals.slice" not in HTML
    # render17 caps/setHTML and timers17 poller untouched here.
    assert "const RENDER_CAPS = {" in HTML
    assert "function setHTML(box, html, onRender)" in HTML
    assert "/* poller:start */" in HTML and "/* poller:end */" in HTML
    # kbd18/a11y18 modal semantics preserved.
    w = wizard()
    assert "if (wizardOpen() || wizardDismissed) return;" in w
    assert '$("main").inert = true; $("skipLink").inert = true;' in w
    assert '"Step " + (step + 1) + " of " + steps.length' in w
    assert HTML.count('document.addEventListener("keydown"') == 1


# ------------------------------------------------------------ QUICKSTART

def test_quickstart_twelve_steps_match_ui_labels():
    steps = re.findall(r"(?m)^(\d+)\. ", QUICK.split("Restarting")[0])
    assert steps == [str(i) for i in range(1, 13)]
    # Every label the doc tells the user to press/find exists in
    # the panel with that exact wording.
    for label in ("Connect to Jarvis", "Connect", "Meet your Jarvis",
                  "How freely may it act?", "Model provider (optional)",
                  "Chrome and voice (optional)", "Setup summary",
                  "Back", "Do this later", "Run setup again",
                  "Settings", "Save and test key", "Model providers",
                  "Paste key", "Save key", "Test",
                  "Chrome profile (real Chrome only)",
                  "Use this profile", "Credentials &amp; sign-in",
                  "Save credential", "Voice", "Download voice models",
                  "Start listening", "Setup checklist"):
        assert label in HTML, label
    for label in ("Connect to Jarvis", "Meet your Jarvis",
                  "How freely may it act?",
                  "Model provider (optional)",
                  "Chrome and voice (optional)", "Setup summary",
                  "Do this later", "Run setup again",
                  "Save and test key", "Model providers",
                  "Paste key", "Save key", "Test",
                  "Chrome profile (real Chrome only)",
                  "Use this profile", "Credentials &",
                  "Save credential", "Download voice models",
                  "Start listening", "Setup checklist",
                  "setup status", "Saved is not green"):
        assert label in " ".join(QUICK.split()), label
    # No pointers at submenus that do not exist; the panel is
    # one page of named sections.
    assert "Settings ->" not in QUICK
    assert "401" not in QUICK
    # Where the panel key lives, in plain words, in doc + panel
    # + shell.
    for src in (QUICK, HTML, SHELL):
        assert "REMOTE_API_KEY=" in src
        assert ".env" in src
    assert "Leave this terminal window open" in QUICK
    assert "voice is off by default" in QUICK
    assert "checklist section\n    disappears" in QUICK


# ------------------------------------------------------------ behaviour

NODE_HARNESS = r"""
"use strict";
const assert = require("assert");
const store = new Map();
const sessionStorage = {
  getItem: k => store.has(k) ? store.get(k) : null,
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: k => store.delete(k),
};
store.set("jarvis_wizard_draft", JSON.stringify({
  step: 3, user: "Friend <b>", assistant: "Jarvis",
  wake: "Hey Jarvis", lang: "hinglish", preset: "cautious",
  provider: "openrouter", key: "SECRET-SHOULD-DIE"}));
const esc = v => String(v ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;",
         "'":"&#39;"}[c]));
let profile = {user_name: "Saved Name", assistant_name: "Saved",
  wake_phrase: "Yo", language: "mr", autonomy_preset: "limitless"};
const fields = {
  w_user: {value: "Typed Name"}, w_assistant: {value: "Jarvis"},
  w_wake: {value: "Hey Jarvis"}, w_lang: {value: "hi"},
  w_provider: {value: "nvidia"}, w_key: {value: "  "}};
const $ = id => fields[id] || null;
const document = {querySelector: () => ({value: "limitless"})};
__WIZARD_CORE__
// Refresh resumed at the saved step with saved answers.
assert.strictEqual(step, 3);
assert.ok(steps[1]().includes("Friend &lt;b&gt;"),
  "draft name restored and escaped");
assert.ok(steps[1]().includes('value="hinglish" selected'));
assert.ok(steps[2]().includes(
  'value="cautious"\n         checked'), "preset restored");
assert.ok(steps[3]().includes('value="openrouter" selected'));
assert.ok(!steps[3]().includes("SECRET"), "key never rendered");
// Saving the draft strips any key that reached it.
saveWizardDraft();
const saved = store.get("jarvis_wizard_draft");
assert.ok(!saved.includes("SECRET-SHOULD-DIE"), saved);
assert.ok(!("key" in JSON.parse(saved)));
// Capture reads answers, never the key field.
fields.w_key.value = "nvapi-secret";
captureWizardDraft();
assert.ok(!store.get("jarvis_wizard_draft").includes("nvapi"));
assert.strictEqual(JSON.parse(
  store.get("jarvis_wizard_draft")).user, "Typed Name");
// Seeding fills only missing fields from the saved profile.
wizardDraft = {};
seedWizardFromProfile();
assert.strictEqual(wizardDraft.user, "Saved Name");
assert.strictEqual(wizardDraft.preset, "limitless");
profile = {user_name: "default"};
wizardDraft = {};
seedWizardFromProfile();
assert.ok(!wizardDraft.user, "default never prefilled");
// Next-button labels: skip / save-and-test / continue / finish.
__NEXT_LABEL__
step = 3; fields.w_key.value = ""; wizardDraft = {};
assert.strictEqual(wizardNextLabel(), "Skip for now");
fields.w_key.value = " abc ";
assert.strictEqual(wizardNextLabel(), "Save and test key");
fields.w_key.value = "";
wizardDraft = {keySavedProvider: "NVIDIA"};
assert.strictEqual(wizardNextLabel(), "Continue");
step = 5;
assert.strictEqual(wizardNextLabel(), "Finish setup");
step = 0;
assert.strictEqual(wizardNextLabel(), "Continue");
console.log("onboard19 node harness ok");
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node absent")
def test_wizard_draft_and_labels_behaviour(tmp_path):
    w = wizard()
    core = w[:w.index("let wizardReturnFocus")]
    label_fn = w[w.index("function wizardNextLabel()"):]
    label_fn = label_fn[:label_fn.index("\n}\n") + 3]
    script = (NODE_HARNESS.replace("__WIZARD_CORE__", core)
              .replace("__NEXT_LABEL__", label_fn))
    path = tmp_path / "onboard19_harness.js"
    path.write_text(script, encoding="utf-8")
    out = subprocess.run(["node", str(path)], capture_output=True,
                         text=True, timeout=30, encoding="utf-8")
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout == "onboard19 node harness ok\n"
