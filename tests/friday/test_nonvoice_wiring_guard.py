"""Singular-architecture wiring guards.

Production entrypoints reach one singular JARVIS. The 76-module
quarantine was resolved 2026-12-20 (stream B other-quarantine):
benchmarks + shell validation are explicit CLI/packaging
entrypoints, sign-in fixtures live under tests/, the browser
desktop-fallback safety rule was ported into the bridge, and the
remaining chapter/duplicate modules were deleted. Zero modules
may sit unreachable-and-unexplained: new dead code fails here.
See docs/legacy-quarantine.md for the per-module disposition.
"""
import ast
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Zero unexplained quarantine: every production module is either
# reachable from a production entrypoint or listed in CLI_ONLY
# below as a justified explicit entrypoint.
QUARANTINED = set()
# Explicit entrypoints only, never daemon wiring:
# - python -m friday.benchmarks [name] (opt-in measurement CLI)
# - scripts/build_installer.py --dry-run (packaging gate; imports
#   friday.shell.validate to validate the Tauri shell tree)
# - python -m friday.overlay.harness (cursor/progress evidence)
# - python -m friday.motor.harness (motor/Paint evidence)
CLI_ONLY = {
    "friday.benchmarks.__main__",
    "friday.benchmarks.capability",
    "friday.benchmarks.capability.domains",
    "friday.benchmarks.capability.ratchet",
    "friday.benchmarks.capability.scoring",
    "friday.benchmarks.recovery",
    "friday.benchmarks.reflection",
    "friday.benchmarks.retrieval",
    "friday.benchmarks.skill_evolution",
    "friday.benchmarks.speed",
    # python -m friday.benchmarks first-action (also
    # scripts/first_action_latency.py): timed intake ->
    # first decision/action on the dry-run panel route.
    "friday.benchmarks.first_action",
    "friday.shell",
    "friday.shell.validate",
    # python -m friday.overlay.harness (excessive cursor/progress
    # evidence harness; stream E other-cursor)
    "friday.overlay.harness",
    # python -m friday.motor.harness (motor-skill evidence;
    # simulated Paint routine + telemetry + abort/DPI checks)
    "friday.motor.harness",
}
# Retired in the quarantine cleanup; must not resurrect. Their
# production replacements are named in docs/legacy-quarantine.md.
RETIRED_PATHS = (
    "friday/environments", "friday/domains", "friday/evolution",
    "friday/federation", "friday/goals", "friday/intent",
    "friday/identity", "friday/resources", "friday/background",
    "friday/horizon", "friday/plugins",
    "friday/capabilities/contracts.py",
    "friday/capabilities/motor.py",
    "friday/capabilities/registry.py",
    "friday/perception/contracts.py",
    "friday/verification/engine.py",
    "friday/verification/evidence_repo.py",
    "friday/brain/people.py", "friday/brain/memory_import.py",
    "friday/human/route_planner.py",
    "friday/actions/browser_factory.py",
    "friday/signin/fixtures.py",
)
LEGACY_TOP_LEVEL = {
    "automation", "core", "server", "ui", "awareness", "memory",
    "services", "plugins", "remote", "security",
}
# Legacy top-level tree deleted 2026-12-20 (stream B
# other-quarantine); production replacements are the friday
# package, shell/ (Tauri) and cloudflare-queue/ (laptop-off).
LEGACY_RETIRED_PATHS = (
    "automation", "awareness", "core", "services", "plugins",
    "remote", "security", "server", "ui", "memory",
    "mobile_dashboard", "desktop_tauri", "e2e",
    "testsprite_tests", "wake_words", "config", "config.py",
    "capabilities.py", "memory_core.py", "vector_memory.py",
    "voice_io.py", "wake_word_listener.py", "jarvis_io.py",
    "personality.py", "tts_formatter.py", "jarvis_backend.spec",
    "playwright.config.ts", "package.json", "ui_patterns.json",
)
# A retired path fails only if it still holds source code. On a
# real user PC the deleted trees legitimately leave remnants
# behind: __pycache__ bytecode, runtime data (e.g.
# security/credentials.dat, memory/, config/ data files) and
# untracked build output (desktop_tauri/node_modules, dist/).
# Those are not resurrected code and must not fail the guard;
# in a clean repo the paths are simply absent, which also
# passes. Source anywhere else under a retired path still
# fails, including a stray package.json outside node_modules.
SOURCE_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".toml",
}
IGNORED_RETIRED_DIRS = {
    "__pycache__", "node_modules", "dist", "build",
}


def _is_source_file(path):
    return path.name.lower() == "package.json" or \
        path.suffix.lower() in SOURCE_SUFFIXES


def _retired_source_offenders(root, rel_paths):
    """Source files still present under retired paths.

    Absent paths and cache/runtime-data/build remnants pass;
    returns sorted-by-discovery relative paths of offenders.
    """
    offenders = []
    for rel in rel_paths:
        path = root / rel
        if not path.exists():
            continue
        if path.is_file():
            if _is_source_file(path):
                offenders.append(rel)
            continue
        if not path.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames[:] = sorted(
                d for d in dirnames
                if d.lower() not in IGNORED_RETIRED_DIRS)
            for name in sorted(filenames):
                found = Path(dirpath) / name
                if _is_source_file(found):
                    offenders.append(
                        found.relative_to(root).as_posix())
    return offenders


def _modules():
    mods = {}
    for base in ("friday", "jarvis"):
        for p in sorted((ROOT / base).rglob("*.py")):
            parts = list(p.relative_to(ROOT).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mods[".".join(parts)] = p
    for name in ("main", "start_jarvis", "start_friday",
                 "start_remote_server"):
        mods[name] = ROOT / f"{name}.py"
    # Packaging entrypoint (explicit CLI, see CLI_ONLY).
    mods["scripts.build_installer"] = \
        ROOT / "scripts" / "build_installer.py"
    return mods


def _imports(name, path, mods):
    tree = ast.parse(path.read_text(errors="replace", encoding="utf-8"))
    deps, legacy = set(), set()
    is_pkg = path.name == "__init__.py"
    for node in ast.walk(tree):
        cands = []
        if isinstance(node, ast.Import):
            cands = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = name.split(".") if is_pkg else \
                    name.split(".")[:-1]
                keep = base_parts[:len(base_parts) - node.level + 1]
                base = ".".join(keep + ([node.module]
                                        if node.module else []))
            else:
                base = node.module or ""
            if base:
                cands = [base] + [f"{base}.{a.name}"
                                  for a in node.names]
        elif isinstance(node, ast.Constant) and \
                isinstance(node.value, str) \
                and node.value.strip() in mods:
            cands = [node.value.strip()]
        for cand in cands:
            if cand.split(".")[0] in LEGACY_TOP_LEVEL:
                legacy.add(cand)
            parts = cand.split(".")
            for i in range(len(parts), 0, -1):
                if ".".join(parts[:i]) in mods:
                    deps.add(".".join(parts[:i]))
                    break
    parts = name.split(".")
    for i in range(1, len(parts)):
        anc = ".".join(parts[:i])
        if anc in mods:
            deps.add(anc)
    return deps, legacy


def _reachable(mods, roots):
    edges = {n: _imports(n, p, mods)[0] for n, p in mods.items()}
    seen, stack = set(), list(roots)
    while stack:
        m = stack.pop()
        if m in seen or m not in mods:
            continue
        seen.add(m)
        stack += list(edges.get(m, ()))
    return seen


def test_quarantine_allowlist_exact():
    mods = _modules()
    prod = {m for m in mods if m.startswith(("friday", "jarvis"))}
    reach = _reachable(mods, [
        "main", "start_jarvis", "friday.api.server",
        "jarvis.api.server", "friday.daemon.__main__"])
    cli = _reachable(mods, ["friday.benchmarks.__main__",
                            "friday.benchmarks.speed",
                            "friday.hardening.doctor",
                            "friday.overlay.harness",
                            "friday.motor.harness",
                            "scripts.build_installer"])
    unreachable = prod - reach - (cli - reach)
    assert unreachable == QUARANTINED, (
        f"new dead: {sorted(unreachable - QUARANTINED)}; "
        f"wired/deleted quarantine: "
        f"{sorted(QUARANTINED - unreachable)} — update "
        "docs/legacy-quarantine.md with the decision")
    assert (cli - reach) & prod == CLI_ONLY, (
        f"cli-only drift: {sorted(((cli - reach) & prod) ^ CLI_ONLY)}")


def test_retired_quarantine_paths_stay_deleted():
    present = _retired_source_offenders(ROOT, RETIRED_PATHS)
    assert present == [], (
        f"retired module source resurrected: {present}; wire "
        "them into production or delete them, do not "
        "re-quarantine (cache/runtime-data remnants are ok)")


def test_legacy_top_level_tree_stays_deleted():
    present = _retired_source_offenders(ROOT, LEGACY_RETIRED_PATHS)
    assert present == [], (
        f"legacy tree source resurrected: {present}; "
        "production is friday/ + shell/ + cloudflare-queue/ "
        "(cache/runtime-data/build remnants are ok)")


def test_retired_source_helper_allows_runtime_remnants(tmp_path):
    # Remnants a real PC keeps after the legacy tree is deleted:
    # bytecode cache, runtime data, untracked build output.
    for rel in (
            "security/credentials.dat",
            "memory/notes.json",
            "memory/old.pyc",
            "config/settings.json",
            "core/__pycache__/old.cpython-312.pyc",
            "desktop_tauri/node_modules/pkg/index.js",
            "desktop_tauri/node_modules/pkg/package.json",
            "desktop_tauri/dist/assets/app.js",
            "desktop_tauri/build/main.rs",
            "ui_patterns.json"):
        found = tmp_path / rel
        found.parent.mkdir(parents=True, exist_ok=True)
        found.write_bytes(b"x")
    paths = ("security", "memory", "config", "core",
             "desktop_tauri", "ui_patterns.json", "config.py",
             "absent_dir")
    assert _retired_source_offenders(tmp_path, paths) == []
    # Actual source under a retired path still fails, whether
    # nested in a tree, a stray package.json outside
    # node_modules, or a retired single file.
    (tmp_path / "core" / "evil.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "desktop_tauri" / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "config.py").write_text("x = 1\n", encoding="utf-8")
    assert _retired_source_offenders(tmp_path, paths) == [
        "core/evil.py", "desktop_tauri/package.json", "config.py"]


def test_no_legacy_top_level_imports_in_production():
    mods = _modules()
    offenders = {}
    for name, path in mods.items():
        _, legacy = _imports(name, path, mods)
        if legacy:
            offenders[name] = sorted(legacy)
    assert offenders == {}


def test_no_global_friday_memory_in_production_wiring():
    for rel in ("friday/api/server.py", "friday/api/singular.py",
                "friday/api/routes/memory.py",
                "friday/api/routes/commands.py",
                "friday/api/routes/websocket.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "FridayMemory(" not in text, rel
        assert '"friday_data"' not in text, rel
    server = (ROOT / "friday/api/server.py").read_text(encoding="utf-8")
    assert "panel.router_adapter" in server
    assert "Operator(\n            model_router=model_router" \
        not in server


def test_entrypoints_delegate_to_one_main():
    for rel in ("main.py", "start_jarvis.py", "start_friday.py",
                "jarvis/api/server.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "friday.api.server import" in text, rel
        assert "main" in text, rel
        assert "FRIDAY_USE_KERNEL_EXECUTION" not in text, rel
    remote = (ROOT / "start_remote_server.py").read_text(encoding="utf-8")
    assert "server.app" not in remote
    assert "api_key" not in remote


def test_start_remote_server_refuses():
    proc = subprocess.run(
        [sys.executable, "start_remote_server.py"],
        cwd=ROOT, capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
    assert proc.returncode == 2
    assert "retired" in proc.stdout


def test_host_port_validation(monkeypatch):
    from friday.api.server import resolve_host_port
    monkeypatch.delenv("JARVIS_HOST", raising=False)
    monkeypatch.delenv("FRIDAY_HOST", raising=False)
    monkeypatch.setenv("JARVIS_PORT", "not-a-port")
    try:
        resolve_host_port()
        raise AssertionError("bad port accepted")
    except ValueError as exc:
        assert "not a valid port" in str(exc)
    monkeypatch.setenv("JARVIS_PORT", "99999")
    try:
        resolve_host_port()
        raise AssertionError("out-of-range port accepted")
    except ValueError:
        pass
    monkeypatch.setenv("JARVIS_PORT", "8802")
    assert resolve_host_port() == ("127.0.0.1", 8802)


def test_kernel_decision_singular(monkeypatch):
    from friday.api.server import kernel_enabled
    monkeypatch.delenv("JARVIS_USE_KERNEL_EXECUTION",
                       raising=False)
    monkeypatch.delenv("FRIDAY_USE_KERNEL_EXECUTION",
                       raising=False)
    assert kernel_enabled() is True
    monkeypatch.setenv("JARVIS_USE_KERNEL_EXECUTION", "0")
    assert kernel_enabled() is False


def test_auth_limiter_bounded():
    from friday.api.dependencies import AuthFailureLimiter
    now = [1000.0]
    limiter = AuthFailureLimiter(max_ips=8,
                                 clock=lambda: now[0])
    for i in range(200):
        limiter.record_failure(f"10.0.0.{i}")
    assert limiter.tracked_ips() <= 8
    now[0] += 3600  # everything expires on next record
    limiter.record_failure("10.9.9.9")
    assert limiter.tracked_ips() == 1


def test_cors_validation():
    from friday.api.app import validate_cors_origins
    got = validate_cors_origins(
        "https://example.com,http://evil.example,"
        "http://127.0.0.1:9000,*,https://x.example/path,"
        "https://user:pw@example.com,tauri://localhost")
    assert got == ["https://example.com",
                   "http://127.0.0.1:9000", "tauri://localhost"]


def _panel_client(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.api.singular import SingularMemory
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="B"),
                       store=ProfileStore(tmp_path))
    app = create_jarvis_api(
        bridge=None, memory=SingularMemory(panel),
        model_router=panel.router_adapter, panel=panel,
        api_key="k")
    return panel, TestClient(app, raise_server_exceptions=False)


def test_singular_memory_routes_profile_scoped(tmp_path):
    panel, client = _panel_client(tmp_path)
    headers = {"X-API-Key": "k"}
    r = client.post("/api/memory/remember", headers=headers,
                    json={"content": "exam marker xyzzy",
                          "category": "general"})
    assert r.status_code == 200 and r.json()["store"] == "profile"
    r = client.post("/api/memory/search", headers=headers,
                    json={"query": "xyzzy"})
    assert r.status_code == 200
    assert any("xyzzy" in x["content"]
               for x in r.json()["results"])
    # Secret refused, never stored.
    r = client.post("/api/memory/remember", headers=headers,
                    json={"content": "password is hunter2secret",
                          "category": "general"})
    assert r.status_code == 422
    assert panel.memory.search("hunter2secret") == []
    # Bogus tier is a 422, not a plausible empty.
    r = client.post("/api/memory/search", headers=headers,
                    json={"query": "xyzzy", "tier": "bogus"})
    assert r.status_code == 422


def test_singular_command_status_and_root(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_ENABLE_DOCS", raising=False)
    panel, client = _panel_client(tmp_path)
    headers = {"X-API-Key": "k"}
    r = client.post("/api/command", headers=headers,
                    json={"text": "what can you do"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["text"]
    r = client.get("/api/status", headers=headers)
    assert r.status_code == 200
    assert r.json()["memory_stats"]["store"] == "profile"
    assert r.json()["model_stats"] != {}
    r = client.get("/")
    assert r.json()["docs"] is None
    assert client.get("/docs").status_code == 404


def test_ws_header_auth_and_ping(tmp_path):
    panel, client = _panel_client(tmp_path)
    with client.websocket_connect(
            "/api/ws", headers={"X-API-Key": "k"}) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        ws.send_json({"type": "command",
                      "text": "what can you do"})
        msg = ws.receive_json()
        assert msg["type"] == "command_response"
        assert msg["data"]["ok"] is True


def test_chunked_body_cap(tmp_path):
    panel, client = _panel_client(tmp_path)
    headers = {"X-API-Key": "k",
               "Content-Type": "application/json"}
    def gen():
        yield b'{"text": "'
        yield b"x" * 1_100_000
        yield b'"}'
    r = client.post("/api/command", headers=headers,
                    content=gen())
    assert r.status_code == 413


def test_kill_reachable_during_long_legacy_command(tmp_path):
    """Compat bridge lane in threadpool: health/kill surface
    answers while a command is still running."""
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.bridge import BridgeResult
    from friday.router.classifier import (
        ComplexityLevel, RequestMode)
    started = threading.Event()

    class SlowBridge:
        def process(self, command, wake_word=None, context=None):
            started.set()
            time.sleep(2.0)
            return BridgeResult(
                response="done", mode=RequestMode.JARVIS,
                complexity=ComplexityLevel.SIMPLE_QUESTION,
                handled=True)

    app = create_jarvis_api(bridge=SlowBridge(), memory=None,
                            api_key="k")
    headers = {"X-API-Key": "k"}
    result = {}

    def run_command():
        with TestClient(app) as c:
            result["r"] = c.post("/api/command", headers=headers,
                                 json={"text": "hello"})

    thread = threading.Thread(target=run_command)
    thread.start()
    assert started.wait(timeout=10)
    t0 = time.time()
    with TestClient(app) as c:
        r = c.get("/api/health")
    assert r.status_code == 200
    assert time.time() - t0 < 1.5  # not blocked by command
    thread.join(timeout=10)
    assert result["r"].status_code == 200
