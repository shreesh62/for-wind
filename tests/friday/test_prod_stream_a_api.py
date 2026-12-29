"""Stream A production-test regressions (API/panel/setup/manifest).

Each test pins a defect found by the endpoint-matrix / fresh-boot
/ setup-simulation probes, not a mock-only assertion.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KEY = "streama-test-key"


def _client(tmp_path, monkeypatch, **kw):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(tmp_path))
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    panel = PanelState()
    app = create_jarvis_api(api_key=KEY, panel=panel, **kw)
    return TestClient(app, raise_server_exceptions=False), panel


def test_models_route_with_production_adapter(tmp_path, monkeypatch):
    """Production wires RouterServiceAdapter as model_router; the
    legacy-shaped route 500'd on get_usage_stats at fresh boot."""
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(tmp_path))
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    panel = PanelState()
    app = create_jarvis_api(api_key=KEY, panel=panel,
                            model_router=panel.router_adapter)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/api/models", headers={"X-API-Key": KEY})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "providers" in body and "usage" in body
    # Seed catalogue is listed even before a key is pasted.
    assert any(m["model_id"].endswith(":free")
               for m in body["models"])


def test_websocket_malformed_json_does_not_crash(tmp_path,
                                                 monkeypatch):
    client, _panel = _client(tmp_path, monkeypatch)
    with client.websocket_connect(f"/api/ws?token={KEY}") as ws:
        ws.send_text("{not json")
        assert ws.receive_json()["type"] == "error"
        ws.send_json(["not", "a", "dict"])
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "command", "text": 123})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_malformed_json_body_never_executes_no_body_endpoint(
        tmp_path, monkeypatch):
    client, panel = _client(tmp_path, monkeypatch)
    r = client.post("/api/panel/kill",
                    headers={"X-API-Key": KEY,
                             "Content-Type": "application/json"},
                    content=b"{not json!!")
    assert r.status_code == 422, r.text
    assert panel.kill.tripped is False
    # Valid empty JSON still works.
    r = client.post("/api/panel/kill", headers={"X-API-Key": KEY},
                    json={})
    assert r.status_code == 200 and panel.kill.tripped is True
    client.post("/api/panel/kill/reset",
                headers={"X-API-Key": KEY}, json={})


def test_setup_checklist_chrome_not_done_without_chrome(
        tmp_path, monkeypatch):
    client, panel = _client(tmp_path, monkeypatch)
    monkeypatch.setattr(panel, "chrome_profile_view",
                        lambda: {"profiles": [],
                                 "chrome_executable_found": False})
    r = client.get("/api/panel/setup", headers={"X-API-Key": KEY})
    assert r.status_code == 200
    chrome = next(i for i in r.json()["setup"]["items"]
                  if i["id"] == "chrome")
    assert chrome["done"] is False
    assert "install Google Chrome" in chrome["next"]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_first_run_provider_honesty(monkeypatch, tmp_path):
    first_run = _load("first_run_streama", "packaging/first_run.py")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    # test_connectivity reads ROOT/.env (never the caller's
    # cwd, never a stale exported variable): point ROOT at an
    # empty tree so no provider key is visible.
    monkeypatch.setattr(first_run, "ROOT", tmp_path)
    result = first_run.test_connectivity()
    assert result["any_provider"] is False


def test_build_installer_validates_shell_not_legacy(tmp_path,
                                                    monkeypatch):
    build = _load("build_installer_streama",
                  "scripts/build_installer.py")
    # dry_run writes packaging/build-manifest.json; point ROOT at
    # a copy-shaped tree is heavy, so assert the wiring directly:
    assert any(k.startswith("shell/") for k in build.REQUIRED_PINS)
    assert not any("desktop_tauri" in k
                   for k in build.REQUIRED_PINS)
    src = (ROOT / "scripts/build_installer.py").read_text(encoding="utf-8")
    # npm resolves via tools[] (npm.cmd on Windows).
    assert 'tools["npm"], "--prefix", "shell"' in src
    assert "desktop_tauri run" not in src


def test_requirements_windows_only_markers():
    # Each Windows-only pin must be present in the canonical
    # file AND carry the marker; checking only lines that
    # happen to start with the pin would pass if a pin were
    # deleted outright.
    lines = (ROOT / "requirements.txt").read_text(
        encoding="utf-8").splitlines()
    for pin in ("pywinauto==", "uiautomation==", "pygetwindow=="):
        matching = [line for line in lines
                    if line.startswith(pin)]
        assert len(matching) == 1, pin
        assert 'platform_system == "Windows"' in matching[0], \
            matching[0]
    # requirements-312.txt is a deprecated alias forwarding to
    # the canonical set, not a second pin list.
    assert "-r requirements.txt" in (ROOT / "requirements-312.txt")\
        .read_text(encoding="utf-8")
