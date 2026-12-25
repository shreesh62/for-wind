"""Shell-frontend truth holdouts (overnight shellsrc round).

Mechanisms, not snapshots: masked orb states, fake buttons,
dead commands/permissions, bridge timeout/refusals, kill
state distinct from generic error, CSP base/form/object,
lockfile drift. Node runs the real bridge.js with stubbed
storage/fetch; no daemon, no Tauri build (PC-only)."""
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[3]
SHELL = ROOT / "shell"


def _copy_shell(tmp_path):
    dst = tmp_path / "shell"
    shutil.copytree(SHELL, dst)
    return dst


def test_validator_catches_masked_state_and_fake_button(tmp_path):
    from friday.shell import validate_shell_tree
    shell = _copy_shell(tmp_path)
    orb = shell / "src/orb.html"
    orb.write_text(orb.read_text(encoding="utf-8").replace(
        '#orb[data-state="paused"]', "#orb-paused-removed"),
        encoding="utf-8")
    problems = validate_shell_tree(shell)
    assert any("paused" in p and "masked" in p for p in problems)
    shell2 = _copy_shell(tmp_path / "b")
    panel = shell2 / "src/panel.html"
    panel.write_text(panel.read_text(encoding="utf-8").replace(
        "</main>", '<button id="stubbtn">Do magic</button></main>'),
        encoding="utf-8")
    problems = validate_shell_tree(shell2)
    assert any("stubbtn" in p and "fake" in p for p in problems)


def test_validator_catches_dead_invoke_and_unused_permission(
        tmp_path):
    from friday.shell import validate_shell_tree
    shell = _copy_shell(tmp_path)
    panel = shell / "src/panel.html"
    panel.write_text(panel.read_text(encoding="utf-8").replace(
        'shellInvoke("hide_panel")', 'shellInvoke("hide_panle")'),
        encoding="utf-8")
    problems = validate_shell_tree(shell)
    assert any("hide_panle" in p for p in problems)
    assert any("hide_panel" in p and "never invoked" in p
               for p in problems)
    shell2 = _copy_shell(tmp_path / "b")
    cap = shell2 / "src-tauri/capabilities/panel.json"
    data = json.loads(cap.read_text(encoding="utf-8"))
    data["permissions"] = ["core:event:allow-listen"]
    cap.write_text(json.dumps(data), encoding="utf-8")
    problems = validate_shell_tree(shell2)
    assert any("allow-listen" in p and "least privilege" in p
               for p in problems)


def test_csp_requires_none_directives_and_lock_matches_pkg(
        tmp_path):
    from friday.shell import validate_shell_tree, validate_tauri_config
    conf = json.loads((SHELL / "src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))
    for directive in ("object-src 'none'; ", "base-uri 'none'; ",
                      "form-action 'none'; "):
        bad = json.loads(json.dumps(conf))
        bad["app"]["security"]["csp"] = bad["app"]["security"][
            "csp"].replace(directive, "")
        assert any("must be exactly 'none'" in p
                   for p in validate_tauri_config(bad)), directive
    shell = _copy_shell(tmp_path)
    pkg = json.loads((shell / "package.json").read_text(
        encoding="utf-8"))
    pkg["dependencies"]["left-pad"] = "^1.0.0"
    (shell / "package.json").write_text(
        json.dumps(pkg), encoding="utf-8")
    assert any("package-lock" in p and "drift" in p
               for p in validate_shell_tree(shell))


def test_kill_is_killed_state_not_error_or_idle():
    from friday.api.routes.panel import _orb_aggregate
    base = dict(paused=False, orb_state=NS(value="idle"),
                progress=None, background=None)
    assert _orb_aggregate(NS(kill=NS(tripped=True), **base)) \
        == "killed"
    assert _orb_aggregate(NS(kill=NS(tripped=False),
                             **{**base, "paused": True})) \
        == "paused"
    assert _orb_aggregate(NS(kill=None, **base)) == "unknown"
    assert _orb_aggregate(NS(kill=NS(tripped=False), **base)) \
        == "idle"
    # Both frontends render killed distinctly + start unknown.
    for rel in ("shell/src/orb.html", "friday/ui/panel.html"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "killed" in text, rel
    orb = (SHELL / "src/orb.html").read_text(encoding="utf-8")
    assert 'data-state="unknown"' in orb
    assert 'data-state="idle"' not in orb.split("<script")[0] \
        .replace('[data-state="idle"]', "")
    ui = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
    assert '<span id="state">unknown</span>' in ui
    assert 'orbState = "unknown"' in ui


def test_rust_shell_exit_and_honest_commands():
    lib = (SHELL / "src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    assert "fn quit_shell" in lib and "quit_shell," in lib
    assert 'window.label() == "panel"' in lib  # orb close refused
    assert "autostart registration is" in lib  # verified toggle
    assert "guard.is_none()" in lib  # pending update restored
    assert "panel window missing" in lib  # errors, not silence
    assert "tauri_plugin_process" not in lib  # unused plugin gone
    cargo = (SHELL / "src-tauri/Cargo.toml").read_text(
        encoding="utf-8")
    assert "tauri-plugin-process" not in cargo
    assert "serde_json" not in cargo


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_bridge_mechanisms_in_node(tmp_path):
    harness = tmp_path / "harness.mjs"
    bridge = (SHELL / "src/bridge.js").as_uri()
    harness.write_text(f"""
const store = () => {{ const m = new Map(); return {{
  getItem: k => m.has(k) ? m.get(k) : null,
  setItem: (k, v) => m.set(k, String(v)),
  removeItem: k => m.delete(k) }}; }};
globalThis.sessionStorage = store();
globalThis.localStorage = store();
let seen = null, mode = "ok";
globalThis.fetch = async (url, init) => {{
  seen = {{url, init}};
  if (mode === "hang") return new Promise((_, rej) =>
    init.signal.addEventListener("abort",
      () => rej(init.signal.reason)));
  if (mode === "badjson") return {{ok: true, status: 200,
    json: async () => {{ throw new Error("nope"); }}}};
  if (mode === "array") return {{ok: true, status: 200,
    json: async () => [1, 2]}};
  if (mode === "refused") return {{ok: true, status: 200,
    json: async () => ({{ok: false}})}};
  return {{ok: true, status: 200, json: async () => ({{ok: true}})}};
}};
const b = await import({bridge!r});
const assert = (c, m) => {{ if (!c) throw new Error(m); }};
assert(b.setPanelKey("good-key") === true, "valid key stored");
assert(b.hasPanelKey(), "key present");
assert(b.setPanelKey("has space") === false, "spaced key refused");
assert(!b.hasPanelKey(), "refused key not stored");
b.setPanelKey("good-key");
await b.panel("/orb", {{headers: {{"X-API-KEY": "evil"}},
  credentials: "include", redirect: "follow"}});
assert(seen.init.headers["x-api-key"] === "good-key",
  "caller cannot override key");
assert(seen.init.credentials === "omit", "credentials locked");
assert(seen.init.redirect === "error", "redirect locked");
for (const bad of ["/orb?x=1", "/orb#frag", "/../orb",
                   "//evil", "/%2e%2e/orb"]) {{
  let threw = false;
  try {{ await b.panel(bad); }} catch {{ threw = true; }}
  assert(threw, "path refused: " + bad);
}}
let threw = false;
try {{ await b.panel("/orb", {{method: "TRACE"}}); }}
catch {{ threw = true; }}
assert(threw, "method refused");
for (const m of ["badjson", "array", "refused"]) {{
  mode = m; threw = false;
  try {{ await b.panel("/orb"); }} catch {{ threw = true; }}
  assert(threw, m + " refused");
}}
mode = "hang";
const ac = new AbortController();
const pending = b.panel("/orb", {{signal: ac.signal}});
setTimeout(() => ac.abort(new Error("caller stop")), 20);
threw = false;
try {{ await pending; }} catch {{ threw = true; }}
assert(threw, "caller abort honoured (timeout shares path)");
console.log("bridge-ok");
""", encoding="utf-8")
    out = subprocess.run(["node", str(harness)],
                         capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    assert "bridge-ok" in out.stdout
