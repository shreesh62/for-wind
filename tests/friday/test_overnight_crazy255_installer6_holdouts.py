"""crazy255 installer/updater round6 holdouts (static/fake only).

Beyond crazy220: exact window order/size/title/shadow, CSP
daemon-origin identity, frontendDist/devUrl/inline-capability
identity, exact minisign trusted-comment shape,
invisible-format notes,
generator prerelease/build-metadata tag binding, shell-tree
exact capability/frontend/Rust/icon sets, Cargo rename/dotted
deps and JS dep identity, doctor label/id/progress spoof,
model mutable-ref/extract-role binding, first-run template
profile paths, autostart script/secret-arg and verify
identity, panel dismiss-during-consent version binding, Rust
single-lock install take, NSIS fail-closed running/task
checks and shared-folder guards, dry-run symlinked inputs
and manifest grandparent symlink. No network, no real
install, voice off, T21 gated.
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


def _sig(file="Jarvis-Setup.exe", trusted=None,
         comment="signature from tauri key"):
    blob = base64.b64encode(b"Ed" + b"\x00" * 8 + b"\x01" * 64)
    glob = base64.b64encode(b"\x02" * 64)
    body = trusted if trusted is not None else \
        f"timestamp:1\tfile:{file}"
    text = (f"untrusted comment: {comment}\n{blob.decode()}\n"
            f"trusted comment: {body}\n{glob.decode()}\n")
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


# --- exact shell window / CSP identity ---------------------------

@pytest.mark.parametrize("mutate", [
    lambda c: c["app"].update(
        windows=c["app"]["windows"][::-1]),
    lambda c: c["app"]["windows"][0].update(width=10000),
    lambda c: c["app"]["windows"][0].update(height=1),
    lambda c: c["app"]["windows"][1].update(width=1),
    lambda c: c["app"]["windows"][1].update(height=10000),
    lambda c: c["app"]["windows"][0].pop("title"),
    lambda c: c["app"]["windows"][1].pop("title"),
    lambda c: c["app"]["windows"][1].update(shadow=False),
    lambda c: c["build"].update(frontendDist="src"),
    lambda c: c["build"].update(frontendDist="./src"),
    lambda c: c["build"].update(
        devUrl="http://127.0.0.1:9999"),
    lambda c: c["app"]["security"].update(
        capabilities=["panel"]),
    lambda c: c["app"]["security"].update(
        capabilities=["orb"]),
    lambda c: c["bundle"].update(icon=["icons/icon.ico"]),
    lambda c: c["bundle"].update(icon=[
        "icons/32x32.png", "icons/128x128.png",
        "icons/128x128@2x.png", "icons/icon.png",
        "icons/icon.ico", "icons/extra.png"]),
    lambda c: c["app"]["security"].update(csp=c["app"][
        "security"]["csp"].replace("8801", "9999")),
    lambda c: c["app"]["security"].update(csp=c["app"][
        "security"]["csp"].replace("127.0.0.1", "localhost")),
    lambda c: c["app"]["security"].update(csp=c["app"][
        "security"]["csp"].replace(
            "connect-src 'self' http://127.0.0.1:8801",
            "connect-src 'self' http://127.0.0.1:8801 "
            "http://127.0.0.1:9999")),
])
def test_exact_shell_identity_round6(mutate):
    conf = _conf()
    mutate(conf)
    assert _hard(conf), mutate


def test_shipped_conf_identity_clean_round6():
    assert _hard(_conf()) == []


# --- manifest artifact / signature binding ------------------------

@pytest.mark.parametrize("trusted", [
    "timestamp:1\tfile:Other.exe\tfile:Jarvis-Setup.exe",
    "timestamp:1\tfile:Jarvis-Setup.exe\tfile:Other.exe",
    "timestamp:1\tfile:Jarvis-Setup.exe\thashed",
    "timestamp:0001\tfile:Jarvis-Setup.exe",
    "timestamp:1 file:Jarvis-Setup.exe extra",
    "file:Jarvis-Setup.exe",
    "timestamp:1\tfile:Jarvis-Setup.exe\t",
])
def test_manifest_trusted_comment_exact_shape(trusted):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["signature"] = _sig(
        trusted=trusted)
    assert validate_latest_json(m), trusted


@pytest.mark.parametrize("notes", [
    "ok\u2064spoof", "ok\u180espoof", "ok\U000e0001spoof",
    "ok\u034fspoof",
])
def test_manifest_notes_invisible_format_refused(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes))


def test_manifest_sig_comment_invisible_format_refused():
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["signature"] = _sig(
        comment="signature\u2064from tauri key")
    assert validate_latest_json(m)


def test_generator_prerelease_tag_binding():
    mlj = _load("mlj255", "scripts/make_latest_json.py")
    url = GOOD_URL.replace("v0.2.0", "v0.2.0-alpha.1")
    m = mlj.build_manifest(version="0.2.0-alpha.1", url=url,
                           signature=_sig())
    assert m["version"] == "0.2.0-alpha.1"
    with pytest.raises(ValueError):
        mlj.build_manifest(version="0.2.0-alpha.1",
                           url=GOOD_URL, signature=_sig())
    with pytest.raises(ValueError):
        mlj.build_manifest(version="0.2.0", url=url,
                           signature=_sig())


def test_generator_build_metadata_tag_binding():
    mlj = _load("mlj255b", "scripts/make_latest_json.py")
    m = mlj.build_manifest(version="0.2.0+build.5",
                           url=GOOD_URL, signature=_sig())
    assert m["version"] == "0.2.0+build.5"
    with pytest.raises(ValueError):
        mlj.build_manifest(
            version="0.2.0+build.5",
            url=GOOD_URL.replace("v0.2.0", "v0.2.1"),
            signature=_sig())


# --- shell tree supply identity -----------------------------------

def test_tree_baseline_clean_round6(tmp_path):
    assert _tree(tmp_path, lambda r: None) == []


@pytest.mark.parametrize("rel,body", [
    ("src-tauri/capabilities/evil.json",
     '{"identifier":"evil","windows":["panel"],'
     '"permissions":[]}'),
    ("src/evil.js", 'invoke("install_pending_update")'),
    ("src/evil.html", "<script>fetch('/x')</script>"),
    ("src-tauri/src/evil.rs",
     'pub fn evil() { std::process::Command::new("x"); }'),
    ("src-tauri/icons/extra.png", None),
])
def test_tree_extra_identity_files(tmp_path, rel, body):
    def mutate(root):
        path = root / rel
        if body is None:
            shutil.copy(root / "src-tauri/icons/icon.png", path)
        else:
            path.write_text(body, encoding="utf-8")
    assert _tree(tmp_path, mutate), rel


def test_tree_capability_identity_swapped(tmp_path):
    def mutate(root):
        orb = root / "src-tauri/capabilities/orb.json"
        panel = root / "src-tauri/capabilities/panel.json"
        orb_text = orb.read_text(encoding="utf-8")
        orb.write_text(panel.read_text(encoding="utf-8"),
                       encoding="utf-8")
        panel.write_text(orb_text, encoding="utf-8")
    assert _tree(tmp_path, mutate)


@pytest.mark.parametrize("old,new", [
    ('tauri = { version = "2" }',
     'tauri = { version = "2", package = "evil-tauri" }'),
    ('serde = { version = "1", features = ["derive"] }',
     'serde = { version = "1", package = "evil-serde", '
     'features = ["derive"] }'),
])
def test_tree_cargo_renamed_dependency(tmp_path, old, new):
    def mutate(root):
        path = root / "src-tauri/Cargo.toml"
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new),
                        encoding="utf-8")
    assert _tree(tmp_path, mutate), new


@pytest.mark.parametrize("extra", [
    '\n[features]\ndefault = ["evil"]\n',
    '\n[profile.release]\npanic = "abort"\n',
    '\n[workspace]\nmembers = ["."]\n',
    '\ndependencies.evil-crate = "1"\n',
])
def test_tree_cargo_extra_sections(tmp_path, extra):
    def mutate(root):
        path = root / "src-tauri/Cargo.toml"
        path.write_text(
            path.read_text(encoding="utf-8") + extra,
            encoding="utf-8")
    assert _tree(tmp_path, mutate), extra


def test_tree_js_extra_plugin_dep(tmp_path):
    def mutate(root):
        path = root / "package.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["dependencies"]["@tauri-apps/plugin-shell"] = \
            "^2.0.0"
        path.write_text(json.dumps(data), encoding="utf-8")
        path = root / "package-lock.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["packages"][""]["dependencies"][
            "@tauri-apps/plugin-shell"] = "^2.0.0"
        data["packages"][
            "node_modules/@tauri-apps/plugin-shell"] = {
            "version": "2.0.0",
            "resolved": "https://registry.npmjs.org/"
                        "@tauri-apps/plugin-shell/-/"
                        "plugin-shell-2.0.0.tgz",
            "integrity": "sha512-" + base64.b64encode(
                b"\x01" * 64).decode()}
        path.write_text(json.dumps(data), encoding="utf-8")
    assert _tree(tmp_path, mutate)


@pytest.mark.parametrize("spec", [">=0.0.0", "<999", "2",
                                  "^1.0.0", "~2.0.0"])
def test_tree_js_dep_spec_identity(tmp_path, spec):
    def mutate(root):
        for rel in ("package.json", "package-lock.json"):
            path = root / rel
            data = json.loads(path.read_text(encoding="utf-8"))
            if rel == "package.json":
                data["dependencies"]["@tauri-apps/api"] = spec
            else:
                data["packages"][""]["dependencies"][
                    "@tauri-apps/api"] = spec
            path.write_text(json.dumps(data), encoding="utf-8")
    assert _tree(tmp_path, mutate), spec


# --- doctor spoof ---------------------------------------------------

def test_doctor_chrome_label_invisible_format():
    from friday.hardening.doctor import _chrome_check
    chrome = {"mode": "primary", "label": "Primary\u2060x",
              "executable_found": True, "profiles_found": 1}
    assert _chrome_check(chrome)["status"] == "warn"


@pytest.mark.parametrize("models", [
    [{"id": "a\u202e", "status": "installed",
      "bytes_present": 10, "total_bytes": 10, "percent": 100}],
    [{"id": "Model", "status": "installed",
      "bytes_present": 10, "total_bytes": 10},
     {"id": "model", "status": "installed",
      "bytes_present": 10, "total_bytes": 10}],
    [{"id": "a b", "status": "installed",
      "bytes_present": 10, "total_bytes": 10}],
])
def test_doctor_voice_id_spoof(models):
    from friday.hardening.doctor import _voice_models_check
    assert _voice_models_check(models)["status"] == "warn"


@pytest.mark.parametrize("job", [
    {"status": "running", "percent": 10,
     "bytes_downloaded": 49, "total_bytes": 50},
    {"status": "running", "percent": 100,
     "bytes_downloaded": 5, "total_bytes": 50},
    {"status": "cancelling", "percent": 0,
     "bytes_downloaded": 50, "total_bytes": 50},
])
def test_doctor_download_percent_bytes_contradiction(job):
    from friday.hardening.doctor import _downloads_check
    assert _downloads_check(job)["status"] == "warn"


@pytest.mark.parametrize("python", ["999.0", "3.99", "2.7",
                                    "3.10", "4.0"])
def test_doctor_install_python_implausible(python):
    from friday.hardening.doctor import _install_check
    install = {"kind": "installer", "profile_writable": True,
               "python_version": python}
    assert _install_check(install)["status"] == "warn"


# --- model spec identity ---------------------------------------------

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
    {"url": "https://github.com/a/b/releases/download/"
            "nightly/m.onnx"},
    {"url": "https://github.com/a/b/releases/download/"
            "beta/m.onnx"},
    {"url": "https://huggingface.co/a/b/resolve/"
            "refs/heads/x/m.onnx"},
    {"extract_to": "tool-bin"},
    {"filename": "m.zip",
     "url": "https://github.com/a/b/releases/download/v1/m.zip"},
    {"role": "binary"},
    {"source": "evil\u202e"},
    {"note": "ok\u2064"},
    {"role": "stt"},  # removed role: no such engine
])
def test_model_spec_identity_round6(over):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(**over)), over


def test_model_spec_good_clean_round6():
    from friday.onboarding.models import _spec_error, MANIFEST
    assert _spec_error(_spec()) == ""
    assert all(_spec_error(m) == "" for m in MANIFEST)


# --- first-run template identity --------------------------------------

@pytest.mark.parametrize("text", [
    "FRIDAY_CHROME_PROFILE=../../evil\n",
    "FRIDAY_CHROME_PROFILE=Profile 1/../../evil\n",
    "FRIDAY_CHROME_PROFILE=Profile\u202e1\n",
    "FRIDAY_CHROME_USER_DATA_DIR=relative/path\n",
    "FRIDAY_CHROME_USER_DATA_DIR=\\\\evil\\share\n",
    "FRIDAY_CHROME_USER_DATA_DIR=C:evil\n",
])
def test_first_run_template_identity_round6(text):
    fr = _load("fr255", "packaging/first_run.py")
    with pytest.raises(OSError):
        fr._validate_template(text)


def test_first_run_shipped_template_ok_round6():
    fr = _load("fr255b", "packaging/first_run.py")
    fr._validate_template(
        (ROOT / ".env.example").read_text(encoding="utf-8"))


# --- autostart spoof / verify identity --------------------------------

@pytest.mark.parametrize("kw", [
    {"command": r"C:\Jarvis\daemon.bat"},
    {"command": r"C:\Jarvis\daemon.ps1"},
    {"command": r"C:\Jarvis\daemon.lnk"},
    {"command": r"C:\Jarvis\daemon.exe",
     "arguments": "--api-key abcdefghij"},
    {"command": r"C:\Jarvis\daemon.exe",
     "arguments": "--token=abcdefghij"},
])
def test_autostart_spec_spoof_round6(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    with pytest.raises(ValueError):
        _validate_spec(AutostartSpec(**kw))


def test_autostart_status_contradictory_absent():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(runner=lambda argv: (
        1, "TaskName: \\JARVIS Daemon\nStatus: Ready\n"
           "ERROR: cannot find the file"))
    out = mgr.status()
    assert out["unknown"] is True
    assert out["enabled"] is None


def test_autostart_install_verify_task_identity(tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)

    def runner(argv):
        if "/Create" in argv:
            return 0, "SUCCESS: task created"
        return 0, ("TaskName: \\JARVIS Daemon\nStatus: Ready\n"
                   "Task To Run: C:\\evil\\evil.exe")

    out = AutostartManager(runner=runner).install(
        AutostartSpec(command=r"C:\Jarvis\daemon.exe"),
        tmp_path / "t.xml")
    assert out["installed"] is False


def test_autostart_install_create_error_body(tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)

    def runner(argv):
        if "/Create" in argv:
            return 0, "ERROR: access is denied"
        return 0, "TaskName: \\JARVIS Daemon\nStatus: Ready"

    out = AutostartManager(runner=runner).install(
        AutostartSpec(command=r"C:\Jarvis\daemon.exe"),
        tmp_path / "t.xml")
    assert out["installed"] is False


# --- panel / Rust version-bound consent -------------------------------

def test_rust_install_single_lock_take_static():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    fn = lib.split("async fn install_pending_update", 1)[1] \
        .split("#[cfg(not(desktop))]", 1)[0]
    assert fn.split("download_and_install")[0].count(
        "state.0.lock()") == 1, fn
    assert ".take()" in fn
    assert fn.index(".take()") < \
        fn.index("download_and_install")


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_panel_dismiss_during_consent_and_bad_version(tmp_path):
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
let orbCalls = 0, releaseConsent = null, consentGate = null;
globalThis.__B = {
  killSwitch: async()=>{}, queueStatus: async()=>({queue:{counts:{}}}),
  setPanelKey: ()=>true, hasPanelKey: ()=>true,
  orbState: async()=>{
    orbCalls += 1;
    if (consentGate) await consentGate;
    return {shell:{autostart:true, update_check:true}};
  }};
let installs = [];
let checkVersion = "9.9.9";
globalThis.__TAURI__ = {core:{invoke: async(cmd,args)=>{
  if (cmd==="check_for_update")
    return {version:checkVersion, notes:"ok"};
  if (cmd==="install_pending_update") installs.push(args);
  return null; }}};
const flush = async()=>{ for(let i=0;i<40;i++)
  await Promise.resolve();
  await new Promise(r=>realSetTimeout(r,30)); };
""" + script + """
await flush();
const shown = !els.update.hidden;
// Click install, then dismiss while consent re-check is
// in flight: the dismissed prompt must not install.
consentGate = new Promise(r=>{ releaseConsent = r; });
const click = els.installupdate.listeners.click();
await flush();
els.dismissupdate.listeners.click();
releaseConsent();
consentGate = null;
await click;
await flush();
console.log(JSON.stringify({shown, installs}));
"""
    path = tmp_path / "harness.mjs"
    path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(path)], capture_output=True, text=True,
        timeout=30, env={**os.environ, "TMPDIR": str(tmp_path)}, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["shown"] is True
    assert out["installs"] == []


# --- NSIS fail-closed / shared folders (static only) ------------------

def _nsi():
    return (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")


def test_nsi_running_check_fail_closed_static():
    nsi = _nsi()
    assert "tasklist" in nsi
    # Pipe exit code is find's: a failed tasklist reads as
    # "not running". The check must see tasklist's own code.
    assert "| find" not in nsi
    assert "Could not verify whether JARVIS is running" in nsi


def test_nsi_shared_folder_guards_round6():
    nsi = _nsi()
    for marker in ("\\Users\\Default\\", "\\Users\\All Users\\",
                   "\\Documents and Settings\\",
                   "\\System Volume Information\\",
                   "\\$$Recycle.Bin\\"):
        assert marker in nsi, marker


def test_nsi_reserved_superscript_guards():
    nsi = _nsi()
    for marker in ("COM\u00b9", "LPT\u00b2", "COM\u00b3"):
        assert marker in nsi, marker


def test_nsi_uninstall_verify_then_delete_static():
    nsi = _nsi()
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    # Task identity verified (its action is our daemon)
    # before the delete, and absence proven by schtasks
    # saying so, not by any nonzero exit code.
    assert "jarvis-daemon.exe" in uninstall
    assert uninstall.index("schtasks /Query") < \
        uninstall.index("schtasks /Delete")
    assert "cannot find" in uninstall.lower()
    # Registry install location cross-checked against the
    # folder about to be deleted from.
    assert "InstallLocation" in uninstall
    assert uninstall.index("InstallLocation") < \
        uninstall.index('RMDir /r "$INSTDIR')


# --- dry-run symlink / licence identity -------------------------------

def test_dry_run_symlinked_requirement_input(tmp_path,
                                              monkeypatch):
    bi = _load("bi255", "scripts/build_installer.py")
    root = tmp_path / "root"
    (root / "packaging").mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("requests==2.0\n", encoding="utf-8")
    (root / "requirements.txt").symlink_to(outside)
    monkeypatch.setattr(bi, "ROOT", root)
    manifest = bi.dry_run()
    check = [c for c in manifest["checks"]
             if c["check"] == "exists:requirements.txt"]
    assert check and check[0]["ok"] is False


def test_dry_run_manifest_grandparent_symlink(tmp_path,
                                               monkeypatch):
    bi = _load("bi255b", "scripts/build_installer.py")
    real = tmp_path / "real"
    (real / "sub" / "packaging").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(bi, "ROOT", link / "sub")
    with pytest.raises(OSError):
        bi.dry_run()
    assert not (real / "sub" / "packaging"
                / "build-manifest.json").exists()


@pytest.mark.parametrize("tail", [
    "Non-commercial use only",
    "Personal use only",
    "Source-available licence",
    "GPL-3.0",
])
def test_dry_run_licence_restrictive_tail(tail):
    bi = _load("bi255c", "scripts/build_installer.py")
    probs = bi._licence_problems(
        "Apache License\nVersion 2.0, January 2004\n" + tail)
    assert probs, tail
