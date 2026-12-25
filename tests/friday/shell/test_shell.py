"""Slice 7 shell/packaging/cloud scaffold validation + panel API."""
import base64
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def load_conf():
    return json.loads(
        (ROOT / "shell/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))


def _real_shaped_pubkey():
    # Minisign public key file: comment line + base64 of
    # b"Ed" + 8-byte key id + 32-byte Ed25519 key, whole file
    # base64-encoded (the shape `tauri signer generate` emits).
    blob = b"Ed" + bytes(range(8)) + bytes(range(32))
    text = ("untrusted comment: minisign public key "
            "0123456789ABCDEF\n"
            + base64.b64encode(blob).decode() + "\n")
    return base64.b64encode(text.encode()).decode()


def test_committed_shell_only_known_blockers_fail():
    from friday.shell import validate_shell_tree
    problems = validate_shell_tree(ROOT / "shell")
    # Exactly two known blockers, both owner/Windows actions:
    # real signer pubkey (owner generates keypair) and
    # Cargo.lock (needs real cargo; never hand-written).
    assert len(problems) == 2, problems
    assert any("placeholder" in p for p in problems)
    assert any("Cargo.lock missing" in p for p in problems)


def test_valid_config_with_real_shaped_pubkey_passes():
    from friday.shell import validate_tauri_config
    conf = load_conf()
    conf["plugins"]["updater"]["pubkey"] = _real_shaped_pubkey()
    # Real pubkey pairs with createUpdaterArtifacts=true (the
    # committed config is placeholder + false pre-release).
    conf["bundle"]["createUpdaterArtifacts"] = True
    conf["plugins"]["updater"]["endpoints"] = [
        "https://github.com/example/jarvis/releases/latest/"
        "download/latest.json"]
    assert validate_tauri_config(conf) == []


def test_bad_updater_configs_rejected():
    from friday.shell import validate_tauri_config
    base = load_conf()
    for mutate in (
            lambda c: c["plugins"]["updater"].update(pubkey=""),
            lambda c: c["plugins"]["updater"].update(
                pubkey="not!!base64"),
            lambda c: c["plugins"]["updater"].update(
                pubkey=base64.b64encode(b"random").decode()),
            lambda c: c["plugins"]["updater"].update(
                endpoints=["http://insecure.example/latest.json"]),
            lambda c: c["plugins"]["updater"].update(endpoints=[]),
            lambda c: c["bundle"].update(
                createUpdaterArtifacts=False),
            lambda c: c["app"].update(security={"csp": None}),
            lambda c: c["app"]["windows"][0].update(alwaysOnTop=False),
    ):
        conf = copy.deepcopy(base)
        # start from otherwise-valid
        conf["plugins"]["updater"]["pubkey"] = \
            _real_shaped_pubkey()
        conf["bundle"]["createUpdaterArtifacts"] = True
        mutate(conf)
        assert validate_tauri_config(conf), mutate


def test_capabilities_least_privilege():
    from friday.shell import validate_capabilities
    caps = {}
    for f in (ROOT / "shell/src-tauri/capabilities").glob("*.json"):
        caps[f.name] = json.loads(f.read_text(encoding="utf-8"))
    assert validate_capabilities(caps) == []
    bad = {"x.json": {"windows": ["panel"],
                      "permissions": ["fs:default", "shell:allow-execute"]}}
    assert validate_capabilities(bad)


def test_latest_json_signature_validation():
    from friday.shell import validate_latest_json
    sig_text = (
        "untrusted comment: signature from tauri secret key\n"
        + base64.b64encode(b"Ed" + bytes(72)).decode() + "\n"
        "trusted comment: timestamp:0\tfile:Jarvis-setup.exe\n"
        + base64.b64encode(bytes(64)).decode() + "\n")
    good_sig = base64.b64encode(sig_text.encode()).decode()
    good = {"version": "0.2.0", "platforms": {"windows-x86_64": {
        "url": "https://github.com/e/j/releases/download/v0.2.0/"
               "Jarvis-setup.exe", "signature": good_sig}}}
    assert validate_latest_json(good) == []
    for bad in ({}, {"version": "x", "platforms": {}},
                {"version": "0.2.0", "platforms": {
                    "windows-x86_64": {"url": "http://x/y.exe",
                                       "signature": ""}}},
                {"version": "0.2.0", "platforms": {
                    "windows-x86_64": {
                        "url": "https://x/y.exe",
                        "signature": "!!!not-base64!!!"}}}):
        assert validate_latest_json(bad)


def test_cloudflare_scaffold_no_secrets_and_valid_js_shape():
    worker = (ROOT / "cloudflare-queue/worker.js").read_text(encoding="utf-8")
    assert "JARVIS_QUEUE_SECRET" in worker
    assert "ready_gui" in worker
    wrangler = (ROOT / "cloudflare-queue/wrangler.toml").read_text(encoding="utf-8")
    assert "REPLACE_ME" in wrangler
    assert "secret put" in wrangler
    schema = (ROOT / "cloudflare-queue/schema.sql").read_text(encoding="utf-8")
    assert "idempotency_key TEXT PRIMARY KEY" in schema
    # no secret-looking values committed
    for text in (worker, wrangler, schema):
        assert "nvapi-" not in text and "sk-" not in text


def test_pyinstaller_spec_onedir():
    spec = (ROOT / "packaging/jarvis-daemon.spec").read_text(encoding="utf-8")
    assert "exclude_binaries=True" in spec      # --onedir
    assert "COLLECT" in spec
    assert "upx=False" in spec
    compile(spec, "jarvis-daemon.spec", "exec")  # syntax valid


def test_shell_frontend_no_external_urls():
    for name in ("orb.html", "panel.html", "bridge.js"):
        text = (ROOT / "shell/src" / name).read_text(encoding="utf-8")
        for line in text.splitlines():
            if "http" in line:
                assert "http://127.0.0.1:8801" in line, (name, line)


def test_panel_queue_repair_onboarding_endpoints(tmp_path,
                                                 monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_friday_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Tester")
    store.create(profile)
    panel = PanelState(profile=profile, store=store)
    client = TestClient(create_friday_api(panel=panel))
    r = client.get("/api/panel/queue")
    assert r.status_code == 200 and r.json()["enabled"] is False
    r = client.post("/api/panel/queue", json={
        "goal": "मम्मी को message bhejo", "kind": "gui",
        "idempotency_key": "panel1"})
    assert r.status_code == 200
    assert r.json()["task"]["status"] == "queued_local"
    r = client.post("/api/panel/queue", json={
        "goal": "different", "kind": "gui",
        "idempotency_key": "panel1"})
    assert r.status_code == 409
    r = client.post("/api/panel/queue", json={
        "goal": "x" * 100000, "kind": "gui"})
    assert r.status_code == 422
    r = client.post("/api/panel/queue/sync")
    assert r.json()["sync"]["status"] == "not_configured"
    r = client.get("/api/panel/repair")
    assert r.status_code == 200 and r.json()["audit_ok"] is True
    r = client.get("/api/panel/onboarding/models")
    models = r.json()["onboarding"]["models"]
    assert {m["id"] for m in models} >= {"hey_jarvis", "kokoro_82m"}
    assert all(m["installed"] is False for m in models)


def test_settings_registry_slice7():
    from friday.profile.registry import core_registry
    reg = core_registry()
    defaults = reg.defaults()
    assert defaults["cloud.queue_enabled"] is False
    assert defaults["repair.require_approval_consequential"] is True
    # Removed (audit-resid-A): download consent is per-start,
    # no stored consent toggle.
    assert "onboarding.voice_models_consented" not in defaults
    assert "background.dedicated_chrome_enabled" not in defaults
    resolved = reg.resolve({"cloud.queue_url":
                            "https://jarvis-queue.example.workers.dev"})
    assert resolved["cloud.queue_url"].startswith("https://")
