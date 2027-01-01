"""Run61 lane B holdouts (Windows-simulated on any host).

1. Credential-subdir create, one spelling: the evidence
   path is resolved/expanded, so a configured root carrying
   an 8.3/case/symlink spelling (RUNNER~1 under Windows
   TEMP) was rewritten in created_files whenever the
   evidence file existed -- reconstruction, which keeps the
   configured spelling, only ran for lossy/missing
   evidence. A symlinked root with plain, unmasked names
   stands in for the 8.3 spelling here.
2. Concurrent identical profile restore: the single-flight
   registry was lazily created by the first concurrent
   callers themselves, so two first callers could each
   mint a registry/lock (or see the dict before its lock)
   and both restore. Simulated by making lock creation
   rendezvous, widening the first-use window the way slow
   Windows thread scheduling did.
"""
from __future__ import annotations

import os
import threading

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"

H = {"X-API-Key": "testkey123"}


def _run_create(tool, target, content="hello world content"):
    from friday.executor import ExecutionContext, GoalExecutor
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import OperatorStep
    from friday.tools.registry import ToolCapability
    ex = GoalExecutor(file_tool=tool)
    ctx = ExecutionContext(goal="make a file")
    ctx.generated_content = content
    step = OperatorStep(
        capability=ToolCapability.CREATE_FILE, tool_name="t",
        target=target, description="step",
        status=TaskStatus.PENDING, order=0)
    return ex._execute_step(step, ctx), ctx


def _spelled_root(tmp_path):
    from friday.actions.file_tool import FileTool
    real = tmp_path / "realbase"
    real.mkdir()
    link = tmp_path / "linkbase"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    spelled = link / "exports"
    return FileTool(output_dir=str(spelled)), spelled, real


@pytest.mark.parametrize("target,parts", [
    ("notes.txt", ("notes.txt",)),
    ("deep/inner/report.md", ("deep", "inner", "report.md")),
    ("deep\\inner\\summary.txt",
     ("deep", "inner", "summary.txt")),
])
def test_created_files_keep_configured_root_spelling(
        tmp_path, target, parts):
    tool, spelled, real = _spelled_root(tmp_path)
    out, ctx = _run_create(tool, target)
    assert out.startswith("Created file:"), out
    landed = spelled.joinpath(*parts)
    assert ctx.created_files == [str(landed)], ctx.created_files
    other = "\\" if os.sep == "/" else "/"
    assert other not in ctx.created_files[0]
    assert real.joinpath(
        "exports", *parts).read_text(
            encoding="utf-8") == "hello world content"


def _mk_panel(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    backup = client.get("/api/panel/profiles/backup",
                        headers=H).json()
    return panel, client, backup


def _restore_concurrently(client, backup, count=4):
    barrier = threading.Barrier(count)
    results = []

    def restore():
        barrier.wait(timeout=30)
        resp = client.post(
            "/api/panel/profiles/restore", headers=H, json={
                "content_base64": backup["content_base64"],
                "on_collision": "rename"})
        results.append((resp.status_code,
                        resp.json().get("folder")))

    threads = [threading.Thread(target=restore)
               for _ in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results


def test_restore_registry_exists_before_first_request(tmp_path):
    panel, _client, _backup = _mk_panel(tmp_path)
    assert isinstance(panel._restore_flights, dict)
    assert panel._restore_flights == {}
    assert panel._restore_flights_lock is not None


def test_restore_concurrent_first_use_one_profile(tmp_path):
    _panel, client, backup = _mk_panel(tmp_path)
    results = _restore_concurrently(client, backup, count=8)
    assert all(code == 200 for code, _ in results), results
    assert len({folder for _, folder in results}) == 1, results
    profiles = client.get("/api/panel/profiles",
                          headers=H).json()
    assert len(profiles["profiles"]) == 2, profiles
    # A later sequential restore is a deliberate second copy.
    resp = client.post("/api/panel/profiles/restore",
                       headers=H, json={
                           "content_base64":
                               backup["content_base64"],
                           "on_collision": "rename"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["folder"] != results[0][1]


def test_restore_concurrent_slow_lock_creation_one_profile(
        tmp_path, monkeypatch):
    # Panel double without the registry (pre-run61 first
    # use), with lock creation widened into a rendezvous:
    # concurrent first callers must still share one
    # registry and restore exactly once.
    import friday.api.routes.panel as panel_module
    panel, client, backup = _mk_panel(tmp_path)
    panel.__dict__.pop("_restore_flights", None)
    panel.__dict__.pop("_restore_flights_lock", None)
    real_threading = panel_module.threading
    rendezvous = threading.Barrier(2)

    class _SlowThreading:
        def __getattr__(self, name):
            return getattr(real_threading, name)

        @staticmethod
        def Lock():
            try:
                rendezvous.wait(timeout=1.0)
            except threading.BrokenBarrierError:
                pass
            return real_threading.Lock()

    monkeypatch.setattr(
        panel_module, "threading", _SlowThreading())
    results = _restore_concurrently(client, backup, count=4)
    assert all(code == 200 for code, _ in results), results
    assert len({folder for _, folder in results}) == 1, results
    profiles = client.get("/api/panel/profiles",
                          headers=H).json()
    assert len(profiles["profiles"]) == 2, profiles
