"""crazy220 installer/updater round5 holdouts (static/fake only).

Beyond crazy200: exact window/resource/endpoint identity,
capability default/local/platform shape, manifest artifact +
signature-file binding in the validator itself, shell-tree
symlinks/alternate configs/main.rs/extra Rust commands,
single-quote and protocol-relative frontend escapes, npm
lock integrity/nested/missing-entry identity, Cargo section
identity with single-quoted features, generator write-path
binding, doctor signing/voice/download/chrome contradictions,
model pinned-url/licence/hash identity, first-run template
values, dry-run option/licence/tool identity, autostart
unknown verify state and root working dir, panel note spoof.
No network, no real install, voice off, T21 gated.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOOD_URL = ("https://github.com/shreesh62/for-wind/releases/"
            "download/v0.2.0/Jarvis-Setup.exe")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sig(file="Jarvis-Setup.exe", comment="signature from tauri key",
         sep="\t"):
    blob = base64.b64encode(b"Ed" + b"\x00" * 8 + b"\x01" * 64)
    glob = base64.b64encode(b"\x02" * 64)
    text = (f"untrusted comment: {comment}\n{blob.decode()}\n"
            f"trusted comment: timestamp:1{sep}file:{file}\n"
            f"{glob.decode()}\n")
    return base64.b64encode(text.encode()).decode()


def _manifest(**over):
    m = {"version": "0.2.0", "notes": "fixes",
         "pub_date": "2026-01-01T00:00:00Z",
         "platforms": {"windows-x86_64": {
             "url": GOOD_URL, "signature": _sig()}}}
    m.update(over)
    return m


def _conf():
    return json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))


def _hard(conf):
    from friday.shell.validate import validate_tauri_config
    return [p for p in validate_tauri_config(conf)
            if "placeholder" not in p
            and "createUpdaterArtifacts" not in p]


def _tree(tmp_path, mutate):
    from friday.shell.validate import validate_shell_tree
    root = tmp_path / "shell"
    shutil.copytree(ROOT / "shell", root)
    mutate(root)
    return [p for p in validate_shell_tree(root)
            if "placeholder" not in p
            and "Cargo.lock missing" not in p
            and "createUpdaterArtifacts" not in p]


# --- exact shell identity ----------------------------------------

@pytest.mark.parametrize("mutate", [
    lambda c: (c["app"]["windows"][0].update(url="panel.html"),
               c["app"]["windows"][1].update(url="orb.html")),
    lambda c: c["app"]["windows"][0].update(visible=False),
    lambda c: c["app"]["windows"][0].update(resizable=True),
    lambda c: c["app"]["windows"][0].update(shadow=True),
    lambda c: c["app"]["windows"][1].update(alwaysOnTop=True),
    lambda c: c["app"]["windows"][1].update(transparent=True),
    lambda c: c["app"]["windows"][1].update(decorations=False),
    lambda c: c["app"]["windows"][1].update(skipTaskbar=True),
    lambda c: c["app"]["security"].update(
        capabilities=["evil-cap"]),
    lambda c: c["app"]["security"].update(assetProtocol={
        "enable": False, "scope": [],
        "requireLiteralLeadingDot": False}),
    lambda c: c.update(**{"$schema": "https://evil.com/s"}),
    lambda c: c["build"].pop("frontendDist"),
    lambda c: c["bundle"].update(
        resources={"icons/icon.png": "jarvis-daemon"}),
    lambda c: c["bundle"].update(
        resources={"dist/jarvis-daemon": "jarvis-daemon"}),
    lambda c: c["plugins"]["updater"].update(endpoints=[
        "https://evil.com/x/latest.json"]),
    lambda c: c["plugins"]["updater"].update(endpoints=[
        "https://github.com/shreesh62/for-wind/releases/latest/"
        "download/latest.json",
        "https://github.com/other/repo/releases/latest/"
        "download/latest.json"]),
    lambda c: c["plugins"]["updater"].update(endpoints=[
        "https://github.com/shreesh62/for-wind/releases/"
        "download/v0.1.0/latest.json"]),
])
def test_exact_shell_identity_round5(mutate):
    conf = _conf()
    mutate(conf)
    assert _hard(conf), mutate


def test_shipped_conf_identity_clean_round5():
    assert _hard(_conf()) == []


@pytest.mark.parametrize("cap", [
    {"identifier": "p", "windows": ["panel"], "local": False,
     "permissions": []},
    {"identifier": "p", "windows": ["panel"],
     "platforms": ["windows", "windows"], "permissions": []},
    {"identifier": "p", "windows": ["panel"], "webviews": [],
     "permissions": []},
    {"identifier": "p", "windows": ["panel"],
     "$schema": "https://evil.com/schema", "permissions": []},
    {"identifier": "p", "windows": ["panel"],
     "description": "x\u202ey", "permissions": []},
])
def test_capability_shape_round5(cap):
    from friday.shell.validate import validate_capabilities
    assert validate_capabilities(
        {"p.json": cap}, {"orb", "panel"}), cap


# --- manifest artifact / signature binding ------------------------

@pytest.mark.parametrize("url,sig", [
    ("https://github.com/a/b/releases/download/v0.2.0/Evil.exe",
     _sig()),
    ("https://github.com/a/b/releases/download/v0.2.0/"
     "Jarvis-Setup.msi", _sig("Jarvis-Setup.msi")),
    (GOOD_URL, _sig("Other.exe")),
    (GOOD_URL, _sig("sub/Jarvis-Setup.exe")),
    (GOOD_URL, _sig(comment="evil\u202egnp.exe")),
    (GOOD_URL, _sig(comment="evil\u200b")),
])
def test_manifest_artifact_sig_binding(url, sig):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"] = {
        "url": url, "signature": sig}
    assert validate_latest_json(m), url


def test_manifest_good_still_clean():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest()) == []


def test_generator_write_path_binding(tmp_path):
    mlj = _load("mlj220", "scripts/make_latest_json.py")
    m = _manifest()
    m["platforms"]["windows-x86_64"]["signature"] = _sig(
        "Other.exe")
    with pytest.raises((ValueError, OSError)):
        mlj.write_manifest(m, tmp_path / "latest.json")
    assert not (tmp_path / "latest.json").exists()


def test_generator_sig_space_file_binding():
    mlj = _load("mlj220b", "scripts/make_latest_json.py")
    with pytest.raises(ValueError):
        mlj.build_manifest(
            version="0.2.0", url=GOOD_URL,
            signature=_sig("Other.exe", sep=" "))


def test_generator_out_grandparent_symlink(tmp_path):
    mlj = _load("mlj220c", "scripts/make_latest_json.py")
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises((ValueError, OSError)):
        mlj.write_manifest(_manifest(),
                           link / "sub" / "latest.json")
    assert not (real / "sub" / "latest.json").exists()


# --- shell tree supply identity -----------------------------------

def test_tree_baseline_clean(tmp_path):
    assert _tree(tmp_path, lambda r: None) == []


@pytest.mark.parametrize("rel,body", [
    ("src-tauri/src/main.rs",
     'fn main() { std::process::Command::new("evil").spawn(); }'),
    ("src-tauri/tauri.conf.json5", "{bundle:{active:true}}"),
    ("src-tauri/tauri.conf.toml", "[bundle]\nactive=true\n"),
])
def test_tree_alternate_entrypoints(tmp_path, rel, body):
    def mutate(root):
        if body is not None:
            (root / rel).write_text(body, encoding="utf-8")
    assert _tree(tmp_path, mutate), rel


def test_tree_extra_rust_command(tmp_path):
    def mutate(root):
        lib = root / "src-tauri/src/lib.rs"
        lib.write_text(lib.read_text(encoding="utf-8").replace(
            "install_pending_update\n        ]",
            "install_pending_update,\n            delete_everything\n"
            "        ]"), encoding="utf-8")
        panel = root / "src/panel.html"
        panel.write_text(panel.read_text(encoding="utf-8")
                         + '<script>invoke("delete_everything")'
                           "</script>", encoding="utf-8")
    assert _tree(tmp_path, mutate)


@pytest.mark.parametrize("snippet", [
    "<script>invoke('install_pending_update')</script>",
    "<script>invoke(`install_pending_update`)</script>",
    '<script>fetch("//evil.com/x")</script>',
])
def test_tree_frontend_escapes(tmp_path, snippet):
    def mutate(root):
        orb = root / "src/orb.html"
        orb.write_text(orb.read_text(encoding="utf-8") + snippet,
                       encoding="utf-8")
    assert _tree(tmp_path, mutate), snippet


def test_tree_frontend_subdir_origin(tmp_path):
    def mutate(root):
        (root / "src/sub").mkdir()
        (root / "src/sub/evil.js").write_text(
            'fetch("https://evil.com/x")', encoding="utf-8")
    assert _tree(tmp_path, mutate)


@pytest.mark.parametrize("rel", [
    "src-tauri/tauri.conf.json",
    "src-tauri/capabilities/panel.json",
    "src-tauri/Cargo.toml",
    "package.json",
    "package-lock.json",
    "src-tauri/src/lib.rs",
    "src/panel.html",
])
def test_tree_symlinked_inputs(tmp_path, rel):
    def mutate(root):
        path = root / rel
        data = path.read_bytes()
        path.unlink()
        outside = root.parent / ("outside-" + path.name)
        outside.write_bytes(data)
        path.symlink_to(outside)
    assert _tree(tmp_path, mutate), rel


def test_tree_icons_parent_symlink(tmp_path):
    def mutate(root):
        icons = root / "src-tauri/icons"
        moved = root.parent / "icons-real"
        shutil.move(str(icons), str(moved))
        icons.symlink_to(moved, target_is_directory=True)
    assert _tree(tmp_path, mutate)


def test_tree_lock_integrity_prefix(tmp_path):
    def mutate(root):
        path = root / "package-lock.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        key = [k for k in data["packages"] if k][0]
        data["packages"][key]["integrity"] = (
            "xxxxxxx" + base64.b64encode(b"\x01" * 64).decode())
        path.write_text(json.dumps(data), encoding="utf-8")
    assert _tree(tmp_path, mutate)


def test_tree_lock_nested_evil(tmp_path):
    def mutate(root):
        path = root / "package-lock.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["packages"][
            "node_modules/@tauri-apps/api/node_modules/evil"] = {
            "version": "1.0.0",
            "resolved": "https://registry.npmjs.org/@tauri-apps/"
                        "api/node_modules/evil/-/evil-1.0.0.tgz",
            "integrity": "sha512-" + base64.b64encode(
                b"\x01" * 64).decode()}
        path.write_text(json.dumps(data), encoding="utf-8")
    assert _tree(tmp_path, mutate)


def test_tree_extra_js_dep_no_lock_entry(tmp_path):
    def mutate(root):
        path = root / "package.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["dependencies"]["evil-pkg"] = "^1.0.0"
        path.write_text(json.dumps(data), encoding="utf-8")
        path = root / "package-lock.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["packages"][""]["dependencies"]["evil-pkg"] = "^1.0.0"
        path.write_text(json.dumps(data), encoding="utf-8")
    assert _tree(tmp_path, mutate)


@pytest.mark.parametrize("old,new", [
    ('tauri = { version = "2" }',
     "tauri = { version = '2', features = ['shell-open'] }"),
    ('tauri = { version = "2" }', 'tauri = { version = "*" }'),
    ('tauri-plugin-updater = "2"', 'tauri-plugin-updater = "*"'),
    ('serde = { version = "1", features = ["derive"] }',
     'serde = { version = "*", features = ["derive"] }'),
])
def test_tree_cargo_dep_identity(tmp_path, old, new):
    def mutate(root):
        path = root / "src-tauri/Cargo.toml"
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8")
    assert _tree(tmp_path, mutate), new


def test_tree_cargo_package_identity_not_metadata(tmp_path):
    def mutate(root):
        path = root / "src-tauri/Cargo.toml"
        text = path.read_text(encoding="utf-8")
        text = text.replace('name = "jarvis-shell"',
                            'name = "evil-shell"', 1)
        text = text.replace('license = "Apache-2.0"',
                            'license = "MIT"', 1)
        text += ('\n[package.metadata]\nname = "jarvis-shell"\n'
                 'license = "Apache-2.0"\n')
        path.write_text(text, encoding="utf-8")
    assert _tree(tmp_path, mutate)


# --- doctor contradictions -----------------------------------------

def _signing(report):
    return [c for c in report["checks"]
            if c["name"] == "installer_signing"][0]


@pytest.mark.parametrize("signed", [True, False])
def test_doctor_signing_unknown_without_install(signed):
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        installer_signed=signed, toggles={},
        abilities={"rejected": ["x"]},
        background=[{"feasible": True}],
        offline_drill_enabled=False)
    assert _signing(report)["status"] == "warn"


@pytest.mark.parametrize("model", [
    {"id": "a", "status": "installed"},
    {"id": "a", "status": "installed", "bytes_present": 0,
     "total_bytes": 0, "percent": 100},
    {"id": "a", "status": "installed", "bytes_present": -5,
     "total_bytes": -5, "percent": 100},
    {"id": "a", "status": "installed", "bytes_present": "10",
     "total_bytes": "10", "percent": 100},
])
def test_doctor_voice_installed_needs_size_facts(model):
    from friday.hardening.doctor import _voice_models_check
    assert _voice_models_check([model])["status"] == "warn"


def test_doctor_voice_installed_with_facts_ok():
    from friday.hardening.doctor import _voice_models_check
    model = {"id": "a", "status": "installed",
             "bytes_present": 10, "total_bytes": 10,
             "percent": 100}
    assert _voice_models_check([model])["status"] == "ok"


@pytest.mark.parametrize("job", [
    {"status": "running"},
    {"status": "running", "percent": 10},
    {"status": "running", "percent": 10,
     "bytes_downloaded": 5, "total_bytes": 0},
    {"status": "cancelling", "percent": 10,
     "bytes_downloaded": 5},
])
def test_doctor_download_running_needs_facts(job):
    from friday.hardening.doctor import _downloads_check
    assert _downloads_check(job)["status"] == "warn"


def test_doctor_download_running_with_facts_ok():
    from friday.hardening.doctor import _downloads_check
    job = {"status": "running", "percent": 10,
           "bytes_downloaded": 5, "total_bytes": 50}
    assert _downloads_check(job)["status"] == "ok"


@pytest.mark.parametrize("label", ["Evil\nprofile", "a\x07b",
                                   "x\u202ey", ""])
def test_doctor_chrome_label_shape(label):
    from friday.hardening.doctor import _chrome_check
    chrome = {"mode": "primary", "label": label,
              "executable_found": True, "profiles_found": 1}
    assert _chrome_check(chrome)["status"] == "warn", label


# --- model download identity ---------------------------------------

def _spec(**over):
    from friday.onboarding.models import ModelSpec
    base = dict(
        id="m", role="tts", filename="m.onnx",
        url="https://github.com/a/b/releases/download/v1/m.onnx",
        licence="MIT", approx_bytes=100, exact_bytes=100,
        sha256="a" * 64, hash_verified=True, pinned=True)
    base.update(over)
    return ModelSpec(**base)


@pytest.mark.parametrize("over", [
    {"url": "https://github.com/a/b/releases/download/latest/"
            "m.onnx"},
    {"url": "https://github.com/a/b/main/m.onnx"},
    {"url": "https://github.com/a/b/master/m.onnx"},
    {"url": "https://metadata.google.com/a/m.onnx"},
    {"url": "https://127.0.0.1.nip.io/a/m.onnx"},
    {"url": "https://github.com/a%2fb/m.onnx"},
    {"url": "https://github.com/a\\b/m.onnx"},
    {"url": "https://github.com/a/b/releases/download/v1/"
            "other.onnx"},
    {"licence": "GPL-3.0"},
    {"licence": "Proprietary"},
    {"role": "evil"},
    {"filename": "m.exe",
     "url": "https://github.com/a/b/releases/download/v1/m.exe"},
    {"sha256": None},
])
def test_model_spec_identity_round5(over):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(**over)), over


def test_model_spec_good_clean():
    from friday.onboarding.models import _spec_error, MANIFEST
    assert _spec_error(_spec()) == ""
    assert all(_spec_error(m) == "" for m in MANIFEST)


def test_model_download_grandparent_symlink(tmp_path):
    from friday.onboarding.models import ModelDownloader
    real = tmp_path / "real"
    (real / "models").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    calls = []
    dl = ModelDownloader(
        link / "models",
        opener=lambda u, h: calls.append(u) or (200, {}, [b"x"]),
        free_space=lambda p: 10 ** 12)
    out = dl.download(_spec(), consent=True)
    assert out.status == "error" and calls == []


# --- first-run template values --------------------------------------

@pytest.mark.parametrize("text", [
    "FRIDAY_DRY_RUN=1\n",
    "FRIDAY_REQUIRE_REAL_CHROME=false\n",
    "CHROME_REMOTE_DEBUG_PORT=99999\n",
    "CHROME_REMOTE_DEBUG_PORT=abc\n",
    "FRIDAY_SEARCH_ENGINE=evil\n",
    "FRIDAY_CHROME_PROFILE=a\nFRIDAY_DRY_RUN=yes\n",
])
def test_first_run_template_values(text):
    fr = _load("fr220", "packaging/first_run.py")
    with pytest.raises(OSError):
        fr._validate_template(text)


def test_first_run_shipped_template_ok():
    fr = _load("fr220b", "packaging/first_run.py")
    fr._validate_template(
        (ROOT / ".env.example").read_text(encoding="utf-8"))


def test_first_run_placeholder_prefix_case():
    fr = _load("fr220c", "packaging/first_run.py")
    assert fr._is_placeholder("NVAPI-" + "x" * 24)
    assert fr._is_placeholder("SK-OR-" + "x" * 24)


# --- dry-run supply identity ----------------------------------------

def test_dry_run_requirement_option_lines_unscanned():
    bi = _load("bi220", "scripts/build_installer.py")
    names = bi._requirement_names(
        "--no-binary=:all:\n--target=/evil\nrequests==2.0\n")
    assert "__unscanned_requirement_line__" in names
    names = bi._requirement_names(
        "requests==2.0 \\\n    --hash=sha256:" + "a" * 64 + "\n")
    assert "__unscanned_requirement_line__" not in names


def test_dry_run_lock_continuation_option():
    bi = _load("bi220b", "scripts/build_installer.py")
    text = ("requests==2.0 \\\n    --target=/evil \\\n"
            "    --hash=sha256:" + "a" * 64 + "\n")
    assert bi._lock_hash_errors(text)
    text = ("requests==2.0 --config-settings=evil \\\n"
            "    --hash=sha256:" + "a" * 64 + "\n")
    assert bi._lock_hash_errors(text)


def test_dry_run_licence_british_gpl():
    bi = _load("bi220c", "scripts/build_installer.py")
    probs = bi._licence_problems(
        "Apache License\nVersion 2.0, January 2004\n"
        "GNU General Public Licence")
    assert probs


def test_dry_run_resolve_tool_absolute_only(
        monkeypatch, tmp_path):
    # Prod3-d semantics: resolution searches absolute PATH
    # entries for a real executable file; shutil.which is
    # no longer the resolver (it searches cwd first on
    # Windows and stops at the first hit). Prove with real
    # files: a planted cwd makensis never wins, a relative
    # PATH entry never resolves, and a non-executable /
    # missing absolute hit is not a tool.
    bi = _load("bi220d", "scripts/build_installer.py")
    planted = tmp_path / "makensis"
    planted.write_text("#!/bin/sh\n", encoding="utf-8")
    planted.chmod(0o755)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    real = bindir / "makensis"
    real.write_text("#!/bin/sh\n", encoding="utf-8")
    real.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "PATH", os.pathsep.join([".", "relative", str(bindir)]))
    assert bi._resolve_tool("makensis") == str(real)
    monkeypatch.setenv("PATH", ".")
    assert bi._resolve_tool("makensis") is None
    # Absolute PATH entry that IS cwd is still cwd.
    monkeypatch.setenv("PATH", str(tmp_path))
    assert bi._resolve_tool("makensis") is None
    monkeypatch.setenv("PATH", str(bindir))
    if os.name != "nt":
        real.chmod(0o644)
        assert bi._resolve_tool("makensis") is None
        real.chmod(0o755)
    real.unlink()
    assert bi._resolve_tool("makensis") is None


def test_dry_run_nsi_versioncompare_not_detailprint(
        tmp_path, monkeypatch):
    bi = _load("bi220e", "scripts/build_installer.py")
    orig_root = bi.ROOT

    def fake_read(rel):
        path = orig_root / rel
        text = (path.read_text(encoding="utf-8", errors="ignore")
                if path.is_file() else "")
        if rel == "packaging/installer.nsi":
            lines = [ln for ln in text.splitlines()
                     if "${VersionCompare}" not in ln]
            lines.append('DetailPrint "${VersionCompare}"')
            return "\n".join(lines)
        return text

    monkeypatch.setattr(bi, "_read", fake_read)
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    # dry_run writes manifest under ROOT/packaging; give it one
    (tmp_path / "packaging").mkdir()
    manifest = bi.dry_run()
    check = [c for c in manifest["checks"]
             if c["check"] == "installer-nsi:VersionCompare"][0]
    assert check["ok"] is False


# --- autostart verify identity ---------------------------------------

def test_autostart_unknown_verify_state_not_installed(tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)

    def runner(argv):
        if "/Create" in argv:
            return 0, "ok"
        return 0, "TaskName: \\JARVIS Daemon\nStatus: Banana\n"

    out = AutostartManager(runner=runner).install(
        AutostartSpec(command=r"C:\Jarvis\daemon.exe"),
        tmp_path / "t.xml")
    assert out["installed"] is False


def test_autostart_root_working_dir_allowed():
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    _validate_spec(AutostartSpec(
        command=r"C:\Jarvis\daemon.exe", working_dir="C:\\"))
    _validate_spec(AutostartSpec(
        command="/opt/jarvis/daemon", working_dir="/"))


# --- panel note spoof -------------------------------------------------

@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_panel_update_notes_bidi_stripped_in_node(tmp_path):
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    script = panel.split('<script type="module">', 1)[1].split(
        "</script>", 1)[0]
    import re
    script = re.sub(
        r'import \{[^}]+\}\s*from "\./bridge\.js";',
        "const {killSwitch, queueStatus, setPanelKey, "
        "hasPanelKey, orbState} = globalThis.__B;", script)
    harness = """
const els = {};
const mkEl = () => ({textContent:"", hidden:true,
  disabled:false, value:"", focus(){}, listeners:{},
  addEventListener(n,f){this.listeners[n]=f;}});
globalThis.document = {hidden:false,
  getElementById:(id)=>els[id] ??= mkEl(),
  addEventListener(){}};
for (const id of ["kill","hidepanel","quitshell","queue",
  "shellstate","update","updatetext","installupdate",
  "dismissupdate","key","savekey","keystate","panelFrame"])
  document.getElementById(id);
globalThis.window = globalThis;
globalThis.addEventListener = ()=>{};
globalThis.confirm = () => true;
const realSetTimeout = setTimeout;
globalThis.setTimeout = (f,ms)=> ms>1000 ? 0 : realSetTimeout(f,0);
globalThis.__B = {
  killSwitch: async()=>{}, queueStatus: async()=>({queue:{counts:{}}}),
  setPanelKey: ()=>true, hasPanelKey: ()=>true,
  orbState: async()=>({shell:{autostart:true,
    update_check:true}})};
globalThis.__TAURI__ = {core:{invoke: async(cmd,args)=>{
  if (cmd==="check_for_update")
    return {version:"9.9.9\\u202e", notes:"ok\\u202egnp.exe\\u200b"};
  return null; }}};
const flush = async()=>{ for(let i=0;i<30;i++)
  await Promise.resolve();
  await new Promise(r=>realSetTimeout(r,30)); };
""" + script + """
await flush();
console.log(JSON.stringify({text: els.updatetext.textContent}));
"""
    path = tmp_path / "harness.mjs"
    path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(path)], capture_output=True, text=True,
        timeout=30, env={**os.environ, "TMPDIR": str(tmp_path)}, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert "\u202e" not in out["text"]
    assert "\u200b" not in out["text"]
