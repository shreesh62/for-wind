"""Scriptscap41 holdouts: residual scripts/packaging/cap audit.

VM-only: fakes/static/node harness only, no network/browser/PC/
installer/PowerShell execution.
"""
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "sk-or-" + "Zq9" * 12


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_evidence_truncation_after_bounding_and_probe_verdict():
    from scripts.kernel_validation.evidence import ValidationEvidence as VE
    from scripts.kernel_validation.faults import ProbeVerdict
    ev = VE("s" * 300, "legacy", "fail", output="o" * 5000,
            error="e" * 2000, probe_id="p" * 300,
            event_types=("v" * 300,))
    assert ev.truncated is True
    with pytest.raises((TypeError, ValueError)):
        ProbeVerdict("p", "pass", assertions=("   ",))
    verdict = ProbeVerdict(
        "p" * 500, "fail",
        assertions=(SECRET + "a" * 5000,) * 200,
        error=SECRET + "e" * 5000)
    out = verdict.to_dict()
    assert SECRET not in json.dumps(out)
    assert len(out["probe_id"]) == 200
    assert len(out["assertions"]) == 100
    assert [len(a) for a in out["assertions"]] == [10] * 100
    assert len(out["error"]) == 10


def test_registry_multipin_case_duplicate_and_rejected_copy():
    from friday.abilities.registry import Ability, AbilityRegistry
    versions = {"pkg-a": "1.0", "pkg-b": "9.9"}
    reg = AbilityRegistry(
        spec_probe=lambda m: True,
        version_probe=lambda d: versions.get(d, ""))
    reg.register(Ability(
        "multi", "Multi", "promise", "MIT", "files", "python",
        module="multi", pinned="pkg-a==1.0 pkg-b==2.0",
        adapter=lambda: object()))
    status = reg.status("multi")
    assert status["state"] == "present_unverified"
    assert status["ready"] is False
    with pytest.raises(ValueError):
        reg.register(Ability(
            "MULTI", "Multi2", "promise", "MIT", "files",
            "python", module="multi2", pinned="pkg-a==1.0"))
    with pytest.raises(ValueError):
        reg.register(Ability(
            "ctl", "Ctl", "promise", "MIT", "files", "external",
            binary="ctlbin", version_args=("--version\n--evil",)))
    view = reg.status_view()
    view["rejected"]["groq"] = "mutated"
    rejected = reg.status_view()["rejected"]["groq"]
    assert rejected != "mutated"
    assert isinstance(rejected, str) and rejected


def test_build_installer_strict_bundle_validator_and_tmp_symlink(
        monkeypatch, tmp_path):
    bi = _load("bi41", "scripts/build_installer.py")
    for rel in ("main.py", "packaging/jarvis-daemon.spec",
                "packaging/installer.nsi",
                "shell/src-tauri/tauri.conf.json",
                "shell/src-tauri/Cargo.toml", "shell/package.json",
                "shell/package-lock.json",
                "requirements-lock-windows.txt",
                "requirements-lock-linux.txt",
                "docs/release-signing.md", "SECURITY.md",
                "friday/ui/panel.html", "LICENSE", "NOTICE.md",
                "requirements.txt", "requirements-312.txt",
                "requirements-windows.txt", "requirements-dev.txt",
                "requirements-abilities.txt", "constraints.txt"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    (tmp_path / "LICENSE").write_text(
        "Apache License\nVersion 2.0, January 2004\n", encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    fake = types.ModuleType("friday.shell.validate")
    fake.validate_shell_tree = lambda root: None
    monkeypatch.setitem(sys.modules, "friday.shell.validate", fake)
    conf = tmp_path / "shell/src-tauri/tauri.conf.json"
    for active in (0, "", "false", None):
        conf.write_text(json.dumps({"bundle": {"active": active}}), encoding="utf-8")
        manifest = bi.dry_run()
        checks = {c["check"]: c["ok"] for c in manifest["checks"]}
        assert checks["single-canonical-installer"] is False, active
        assert checks["shell-config-valid"] is False
    conf.write_text(json.dumps({"bundle": {"active": False}}), encoding="utf-8")
    fake.validate_shell_tree = lambda root: []
    victim = tmp_path / "victim.txt"
    victim.write_text("keep-me", encoding="utf-8")
    tmp_link = tmp_path / "packaging/build-manifest.json.tmp"
    tmp_link.symlink_to(victim)
    bi.dry_run()
    assert victim.read_text(encoding="utf-8") == "keep-me"


def test_first_run_symlink_weak_and_typed_key(tmp_path, monkeypatch):
    fr = _load("first_run41", "packaging/first_run.py")
    for weak in ("GSK_" + "a" * 30, "1234567890", "abcdefghij",
                 "qwerty1234", "Password123!"):
        assert fr._is_placeholder(weak) is True, weak
    real = tmp_path / "real.env"
    real.write_text("REMOTE_API_KEY=" + "Kx9" * 12 + "\n", encoding="utf-8")
    link = tmp_path / ".env"
    link.symlink_to(real)
    assert fr.prompt_keys(link, interactive=False) is False
    assert "Kx9" in real.read_text(encoding="utf-8")
    env = tmp_path / "typed.env"
    env.write_text("REMOTE_API_KEY=change-me\n", encoding="utf-8")
    fake_getpass = types.ModuleType("getpass")
    fake_getpass.getpass = lambda prompt="": "$" + "Ab3" * 10
    monkeypatch.setitem(sys.modules, "getpass", fake_getpass)
    assert fr.prompt_keys(env, interactive=True) is True
    value = fr._env_value(env.read_text(encoding="utf-8"), "REMOTE_API_KEY")
    assert value and not value.startswith("$")
    env.write_text("REMOTE_API_KEY=change-me\n", encoding="utf-8")
    fake_getpass.getpass = lambda prompt="": "Ab3" * 4000
    assert fr.prompt_keys(env, interactive=True) is True
    assert len(fr._env_value(env.read_text(encoding="utf-8"), "REMOTE_API_KEY")) <= 512


def test_overlay_audit_bounds_and_name_type():
    oa = _load("overlay_audit41", "scripts/overlay_staging_audit.py")
    errors = oa.audit_source("x.py", "f(a=1, a=2)\n" * 5000)
    assert len(errors) <= 101
    assert any("too many" in e or "truncat" in e for e in errors)
    assert oa.audit_source(123, "x = 1\n")
    big = oa.audit_source("x.py", "x = 1\n" * 2_000_000)
    assert any("too large" in e for e in big)


def test_web_search_starvation_class_token_and_dry_run(monkeypatch):
    from friday.capabilities import web_search
    unsafe = "".join(
        f'<a class="result__a" href="javascript:alert({i})">x</a>'
        for i in range(30))
    body = (unsafe
            + '<a class="result__a" href="https://example.com/a">A</a>'
            + '<a class="notresult__a" '
              'href="https://example.org/b">B</a>'
            + '<a class="result__a" href="https://example.net/c">C</a>')
    urls = [h.url for h in web_search.parse_ddg_html(body)]
    assert urls == ["https://example.com/a", "https://example.net/c"]
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    called = []
    out = web_search.http_search(
        "q", fetch=lambda *a, **k: called.append(1))
    assert out.ok is False and not called
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    result = web_search.gather(
        "q", types.SimpleNamespace(), max_sources=0,
        fetch=lambda *a, **k: called.append(1))
    assert result.success is False
    assert "no sources" in result.error
    assert not called


def test_verification_wall_truncated_text_is_unknown():
    from friday.capabilities.verification_wall import _wall_state
    ctrl = types.SimpleNamespace(
        available=True,
        current_url=lambda: "https://example.com/page",
        read_text=lambda n: "x" * n)
    assert _wall_state(ctrl) is None
    ctrl.read_text = lambda n: "ordinary article text"
    assert _wall_state(ctrl) is False


def test_adapters_docling_empty_and_dash_paths(monkeypatch, tmp_path):
    from friday.abilities import adapters
    fake_docling = types.SimpleNamespace(
        DocumentConverter=lambda: types.SimpleNamespace(
            convert=lambda path: types.SimpleNamespace(
                document=types.SimpleNamespace(
                    export_to_markdown=lambda: ""))))
    monkeypatch.setattr(adapters, "_require",
                        lambda *a, **k: fake_docling)
    doc = tmp_path / "x.pdf"
    doc.write_bytes(b"%PDF-fake")
    assert adapters.DoclingAdapter().convert(doc)["ok"] is False
    monkeypatch.setattr(adapters.shutil, "which",
                        lambda name: "/usr/bin/" + name)
    called = []
    runner = types.SimpleNamespace(
        run=lambda *a, **k: called.append(1))
    with pytest.raises(Exception):
        adapters.SecurityScannerAdapter("gitleaks").scan(
            Path("-evil"), runner=runner)
    with pytest.raises(Exception):
        adapters.MediaAdapter().probe(Path("-i"), runner=runner)
    assert not called


def test_scripts_strict_verdicts_and_partial_static():
    assert "provider.available is not True" in _read(
        "scripts/kernel_validation/probe_nvidia_models.py")
    multi = _read("scripts/live_multistep.py")
    assert "launch.ok is not True" in multi
    assert "controller.start() is not True" in multi
    assert "nv.available is True" in multi
    hardening = _read("scripts/live_validate_hardening.py")
    assert 't.get("active") is True' in hardening
    crazy = _read("scripts/crazy_smoke_test.py")
    assert '"label": "final_status", "ok": False' in crazy
    for rel in ("scripts/install_autostart.ps1",
                "scripts/uninstall_autostart.ps1",
                "scripts/run_mock_and_tests.ps1",
                "scripts/setup_dev_env.ps1"):
        assert "JARVIS_DRY_RUN" in _read(rel), rel
    uninstall = _read("scripts/uninstall_autostart.ps1")
    assert uninstall.count("cannot find|does not exist|not found") >= 2
    assert "FRIDAY_DRY_RUN" in _read(
        "scripts/kernel_validation/child.py")


def test_child_flag_value_not_next_flag(monkeypatch):
    from scripts.kernel_validation.runner import _parse_flag_value
    monkeypatch.setattr(
        sys, "argv", ["child", "--store", "--goal", "g"])
    assert _parse_flag_value("store") is None
    monkeypatch.setattr(
        sys, "argv", ["child", "--store=/tmp/x", "--goal", "g"])
    assert _parse_flag_value("store") == "/tmp/x"


def test_worker_and_bridge_residuals(tmp_path):
    harness = tmp_path / "harness.mjs"
    harness.write_text("""
import worker from __WORKER__;
import {panel, setPanelKey, hasPanelKey, submitCommand} from __BRIDGE__;
const secret = "kX9f2mQ7pL4vN8sR1tW6yB3cD5eG0hJ2";
let nonceN = 0;
async function call(bodyObj, useSecret = secret, path = "/v1/tasks",
                    method = "POST") {
  const bodyText = method === "GET" ? "{}" : JSON.stringify(bodyObj);
  const enc = new TextEncoder();
  const hex = async (buf) => [...new Uint8Array(buf)]
    .map(b => b.toString(16).padStart(2, "0")).join("");
  const bodyHash = await hex(await crypto.subtle.digest(
    "SHA-256", enc.encode(bodyText)));
  const ts = String(Math.floor(Date.now() / 1000));
  const nonce = "nonce-" + String(++nonceN).padStart(12, "0");
  const canonical = ["v2", "dev1", method, path, ts, nonce,
    bodyHash].join("\\n");
  const key = await crypto.subtle.importKey(
    "raw", enc.encode(useSecret), {name: "HMAC", hash: "SHA-256"},
    false, ["sign"]);
  const sig = await hex(await crypto.subtle.sign(
    "HMAC", key, enc.encode(canonical)));
  const env = {JARVIS_QUEUE_SECRET: useSecret, DB: {prepare(sql) {
    return {bind(...args) { return {
      first: async () => null,
      run: async () => ({meta: {changes: 1}}),
      all: async () => ({results: []}),
    }; }}; }}};
  const req = new Request("https://queue.example" + path, {
    method, body: method === "GET" ? undefined : bodyText,
    headers: {"x-jarvis-device": "dev1",
      "x-jarvis-timestamp": ts, "x-jarvis-nonce": nonce,
      "x-jarvis-signature": sig}});
  const resp = await worker.fetch(req, env);
  return resp.status;
}
async function hashFor(goal) {
  const enc = new TextEncoder();
  const canonical = JSON.stringify({goal, kind: "gui", payload: {}});
  const digest = await crypto.subtle.digest(
    "SHA-256", enc.encode(canonical));
  return [...new Uint8Array(digest)]
    .map(b => b.toString(16).padStart(2, "0")).join("");
}
const hash = await hashFor("g");
const base = {idempotency_key: "k1", goal: "g", kind: "gui",
  payload: {}, payload_hash: hash,
  expires_at: Math.floor(Date.now() / 1000) + 3600};
console.log("good", await call(base));
console.log("pipekey", await call({...base, idempotency_key: "a|b"}));
console.log("spacekey", await call(
  {...base, idempotency_key: "a b"}));
console.log("floatexp", await call(
  {...base, expires_at: String(base.expires_at)}));
console.log("weaksecret", await call(base,
  "change-me-please-1234567890abcd"));
console.log("badcursor", await call(null, secret,
  "/v1/tasks?cursor=1e9%7Ck1", "GET"));
console.log("emptycursor", await call(null, secret,
  "/v1/tasks?cursor=123%7C", "GET"));
// Bridge fakes
const store = new Map();
globalThis.sessionStorage = {
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, v),
  removeItem: (k) => store.delete(k)};
globalThis.localStorage = {removeItem: () => {}};
let fetched = "";
globalThis.fetch = async (url) => { fetched = url;
  return {ok: true, status: 200, json: async () => ({ok: true})}; };
let bridgeResult = "fetched";
try { await panel("/%252e%252e%252fetc"); }
catch { bridgeResult = "refused"; }
console.log("bridge", bridgeResult, fetched);
setPanelKey("x".repeat(5000));
console.log("hugekey", hasPanelKey());
let submitResult = "sent";
try { await submitCommand(123); } catch { submitResult = "refused"; }
console.log("submit", submitResult);
""".replace("__WORKER__", json.dumps(
        (ROOT / "cloudflare-queue/worker.js").as_uri())).replace(
        "__BRIDGE__", json.dumps((ROOT / "shell/src/bridge.js").as_uri())), encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness)], capture_output=True, text=True,
        timeout=30, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    out = dict(line.split(" ", 1) for line in
               proc.stdout.strip().splitlines())
    assert out["good"] == "201"
    assert out["pipekey"] == "422"
    assert out["spacekey"] == "422"
    assert out["floatexp"] == "422"
    assert out["weaksecret"] == "401"
    assert out["badcursor"] == "422"
    assert out["emptycursor"] == "422"
    assert out["bridge"].startswith("refused")
    assert out["hugekey"] == "false"
    assert out["submit"] == "refused"
