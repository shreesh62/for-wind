"""Round6 fix B holdouts: soak round5 BUG-1..6.

General behaviour, varied spellings/hosts/names (not the soak
literals only), with neighbours that must keep working.
VM-only, fake secrets, no network (pinned_fetch stubbed where a
transport would otherwise resolve).
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


# -- BUG-1: FileTool secret denylist ----------------------------------

def test_file_tool_refuses_absolute_secret_and_startup(tmp_path):
    from friday.actions.file_tool import FileTool
    outside = tmp_path / "home"
    outside.mkdir()
    tool = FileTool(output_dir=str(tmp_path / "out"))
    secret_names = [
        "credentials.json", ".env.local", ".env.production",
        "id_rsa", "id_ed25519.pub", "token.txt", "api_token.json",
        "auth.json", ".npmrc", ".netrc", "my-credentials.bak",
        "server.pem", "signing.key", "vault.kdbx",
        ".git-credentials", "credentials.dat",
    ]
    for name in secret_names:
        target = outside / name
        target.write_text("FAKE-SECRET", encoding="utf-8")
        result = tool.read_file(str(target))
        assert not result.is_success, name
        assert "FAKE-SECRET" not in (result.message or "")
    for name in [".bashrc", ".zshrc", ".profile", ".bash_profile",
                 "config.fish", "Microsoft.PowerShell_profile.ps1"]:
        target = outside / name
        target.write_text("original", encoding="utf-8")
        assert not tool.write_file(str(target), "pwned").is_success, name
        assert target.read_text(encoding="utf-8") == "original"
    # Credential directories / code-exec pairs anywhere in path.
    for rel in [".aws/credentials", ".ssh/config",
                ".config/gcloud/application_default_credentials.json",
                ".git/hooks/pre-commit", ".git/config",
                "AppData/Roaming/Microsoft/Windows/Start Menu/"
                "Programs/Startup/evil.bat"]:
        target = outside / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
        assert not tool.read_file(str(target)).is_success, rel
        assert not tool.write_file(str(target), "y").is_success, rel


def test_file_tool_neighbours_still_work(tmp_path):
    from friday.actions.file_tool import FileTool
    # Ordinary absolute files inside a configured workspace
    # root (outside the output dir) stay editable.
    tool = FileTool(output_dir=str(tmp_path / "out"),
                    allowed_roots=[tmp_path])
    notes = tmp_path / "notes.txt"
    assert tool.write_file(str(notes), "hello").is_success
    assert "hello" in tool.read_file(str(notes)).message
    # Names that merely resemble secret words.
    for name in ["tokenizer-notes.txt", "credentialing-guide.md",
                 "author-bio.txt", "keyboard-shortcuts.md"]:
        assert tool.create_file(name, "ok").is_success, name
        assert tool.read_file(name).is_success, name
    # A startup-file *draft* inside the output dir is inert.
    assert tool.create_file(".bashrc", "alias ll='ls -l'").is_success
    # Repo working files (not .git internals) stay editable.
    repo_file = tmp_path / "proj" / "main.py"
    repo_file.parent.mkdir()
    assert tool.write_file(str(repo_file), "print(1)").is_success


# -- BUG-2: cloud queue URL SSRF / redirect signed headers -------------

def _cloud_panel(url):
    broker = SimpleNamespace(
        handle_for=lambda *a: "handle",
        inject=lambda handle, toggle, sink: sink("fake-secret")
        or True)
    return SimpleNamespace(
        profile=SimpleNamespace(settings={
            "cloud.queue_enabled": True,
            "cloud.queue_url": url,
            "cloud.device_id": "dev-1"}),
        broker=broker,
        cloud_queue=None)


@pytest.mark.parametrize("url", [
    "https://127.0.0.1:8801", "https://169.254.169.254",
    "https://10.0.0.5", "https://192.168.1.20",
    "https://[::1]", "https://[::ffff:127.0.0.1]",
    "https://localhost", "https://metadata.google.internal",
    "https://100.100.100.200", "https://2130706433",
    "https://0x7f000001", "https://0177.0.0.1",
    "https://queue.local", "https://intranet.internal",
    "https://0.0.0.0",
])
def test_cloud_client_refuses_private_metadata_urls(url):
    from friday.wiring import make_cloud_client
    assert make_cloud_client(_cloud_panel(url)) is None


def test_cloud_client_public_url_and_no_redirect_transport(
        tmp_path, monkeypatch):
    from friday.cloudqueue import LocalQueue
    from friday.safety import web_fetch
    from friday.wiring import make_cloud_client
    panel = _cloud_panel("https://queue.example.com")
    panel.cloud_queue = LocalQueue(tmp_path)
    client = make_cloud_client(panel)
    assert type(client).__name__ == "CloudQueueClient"
    assert client.enabled is True

    seen = {}

    def fake_pinned(method, url, **kwargs):
        seen.update(method=method, url=url, **kwargs)
        raise web_fetch.SSRFRefusal("redirect refused (test)")

    monkeypatch.setattr(web_fetch, "pinned_fetch", fake_pinned)
    panel.cloud_queue.enqueue("research topic", kind="research")
    out = client.sync()
    # Signed request is never replayed across a redirect and a
    # refusal degrades to offline with the task kept local.
    assert seen["max_redirects"] == 0
    assert seen["url"].startswith("https://queue.example.com/")
    assert out["status"] == "offline"
    assert panel.cloud_queue.list("queued_local")


def test_literal_ssrf_refusal_neighbours():
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal("https://queue.example.com") is None
    assert literal_ssrf_refusal("https://8.8.8.8") is None
    assert literal_ssrf_refusal("https://[2606:4700:4700::1111]") \
        is None
    assert literal_ssrf_refusal("https://127.1")
    assert literal_ssrf_refusal("ftp://example.com")


# -- BUG-3: blocking handlers off the event loop -----------------------

def test_blocking_handlers_do_not_stall_health(tmp_path):
    import httpx
    panel = make_panel(tmp_path)

    def slow_sync():
        time.sleep(1.2)
        return {"status": "ok", "pushed": 0, "pulled": 0}

    panel.cloud_client = SimpleNamespace(sync=slow_sync)
    panel.scheduler.run_due = lambda: (time.sleep(1.2), [])[1]
    panel.repair = SimpleNamespace(
        repair=lambda *a: (time.sleep(1.2), SimpleNamespace(
            status="rejected_tests",
            to_dict=lambda: {"status": "rejected_tests"}))[1],
        rollback=lambda sid: True)
    app = create_jarvis_api(panel=panel)

    async def probe(path, **kwargs):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test") as client:
            task = asyncio.create_task(
                client.post(path, **kwargs))
            await asyncio.sleep(0.15)
            start = time.monotonic()
            health = await client.get("/api/health")
            elapsed = time.monotonic() - start
            response = await task
            return health, elapsed, response

    for path, kwargs in [
            ("/api/panel/queue/sync", {}),
            ("/api/panel/jobs/run-due", {}),
            ("/api/panel/repair/propose",
             {"json": {"error_text": "boom",
                       "files": {"x.py": "y"}}})]:
        health, elapsed, response = asyncio.run(probe(path, **kwargs))
        assert health.status_code == 200, path
        assert elapsed < 0.6, (path, elapsed)
        assert response.status_code == 200, (path, response.text)


# -- BUG-4: repair runner exception -> outcome -------------------------

def _repair_pipe(tmp_path, runner):
    from friday.repair import RepairPipeline
    source = tmp_path / "src"
    source.mkdir(parents=True)
    (source / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (source / "test_mod.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    return RepairPipeline(
        source, tmp_path / "work",
        golden_tests=["test_mod.py"], test_runner=runner), source


def test_repair_runner_exception_is_outcome_not_raise(tmp_path):
    from friday.repair import PatchProposal

    def exploding_runner(cwd, targets):
        raise RuntimeError("runner died")

    pipe, source = _repair_pipe(tmp_path, exploding_runner)
    out = pipe.repair(
        "Traceback (most recent call last):\nValueError: boom",
        PatchProposal({"mod.py": "x = 2\n"}, rationale="fix"))
    assert out.status == "runner_error"
    assert "runner died" in out.detail
    assert (source / "mod.py").read_text(encoding="utf-8") == "x = 1\n"
    events = [e["event"] for e in pipe.audit.entries()]
    assert "test_result" in events
    assert pipe.audit.verify()


def test_repair_malformed_runner_and_approve_error(tmp_path):
    from friday.repair import PatchProposal, TestResult
    pipe, source = _repair_pipe(
        tmp_path, lambda cwd, targets: None)
    out = pipe.repair("ValueError: boom",
                      PatchProposal({"mod.py": "x = 2\n"}))
    assert out.status == "runner_error"
    assert (source / "mod.py").read_text(encoding="utf-8") == "x = 1\n"

    # A raising approve callback also becomes an outcome.
    # Approve-to-test: approval is consulted BEFORE the
    # consequential patch's tests execute it, so an approval
    # failure fails closed as needs_approval with nothing run.
    ran = []
    pipe2, source2 = _repair_pipe(
        tmp_path / "second",
        lambda cwd, targets: ran.append(targets)
        or TestResult(1, 0, "1 passed"))
    pipe2.approve = lambda proposal: (_ for _ in ()).throw(
        RuntimeError("approve died"))
    out2 = pipe2.repair(
        "ValueError: boom",
        PatchProposal({"friday/safety/x.py": "y = 1\n"}))
    assert out2.status == "needs_approval"
    assert "nothing was executed" in out2.detail
    assert ran == []


def test_repair_neighbour_still_promotes(tmp_path):
    from friday.repair import PatchProposal, TestResult
    pipe, source = _repair_pipe(
        tmp_path, lambda cwd, targets: TestResult(1, 0, "ok"))
    out = pipe.repair("ValueError: boom",
                      PatchProposal({"mod.py": "x = 2\n"}))
    assert out.status == "promoted", out.detail
    assert (source / "mod.py").read_text(encoding="utf-8") == "x = 2\n"


# -- BUG-5: DB corruption degraded notice / doctor ---------------------

def test_corrupt_db_notice_and_doctor(tmp_path):
    panel = make_panel(tmp_path)
    panel.memory.add_fact("remember this")
    profile_dir = panel.profile_dir
    # Corruption is found at next boot, i.e. after the old
    # process exited and released its DB handles.  Windows
    # cannot overwrite/rename an open DB file, so close first
    # exactly as process exit would.
    panel.close()
    (profile_dir / "memory" / "memory.db").write_bytes(
        b"GARBAGE" * 200)
    (profile_dir / "brain.db").write_bytes(b"GARBAGE" * 200)

    panel2 = PanelState(store=ProfileStore(tmp_path))
    notices = " ".join(panel2.degraded_notices)
    assert "memory.db" in notices and "corrupt" in notices
    assert "brain.db" in notices
    assert "lost" in notices
    # Surfaced through profile + doctor views, doctor warns.
    assert panel2.profile_view()["degraded_notices"]
    doctor = panel2.doctor_view()
    install = [c for c in doctor["checks"]
               if c["name"] == "install"]
    assert install and install[0]["status"] == "warn"
    assert "corrupt" in install[0]["detail"]

    # Later boot: in-memory notice gone, artifact still reported.
    panel2.close()
    panel3 = PanelState(store=ProfileStore(tmp_path))
    view = " ".join(panel3.profile_view()["degraded_notices"])
    assert "corrupt" in view
    from friday.hardening.doctor import _profile_facts
    facts = _profile_facts(profile_dir)
    assert any("corrupt" in n for n in
               facts["install"]["degraded_notices"])
    panel3.close()


def test_healthy_profile_no_corrupt_notice(tmp_path):
    panel = make_panel(tmp_path)
    assert not any("corrupt" in n
                   for n in panel.profile_view()["degraded_notices"])


# -- BUG-6: terminal nonexistent path classification -------------------

def test_terminal_nonexistent_external_program_not_safe(tmp_path):
    from friday.terminal import TerminalRunner
    runner = TerminalRunner(tmp_path)
    for argv in [["/tmp/evil/git", "status"],
                 ["/home/user/tools/echo", "hi"],
                 ["../git", "status"],
                 ["/usr/bin/../tmp/git", "status"],
                 ["/opt/evil/python3", "--version"]]:
        cls = runner.classify(argv)
        assert cls.level == "approval", (argv, cls)
    # Neighbours: bare allowlisted and real system paths.
    # /bin is a system dir only on POSIX; on Windows it is an
    # ordinary folder, so the same spelling earns approval
    # there (simulated win32 runner, any host).
    assert runner.classify(["git", "status"]).level == "safe_read"
    assert runner.classify(["echo", "hi"]).level == "safe_read"
    posix = TerminalRunner(tmp_path, platform_name="linux")
    assert posix.classify(
        ["/bin/echo", "hi"]).level == "safe_read"
    win = TerminalRunner(
        tmp_path, platform_name="win32",
        environ={"SystemRoot": r"D:\Windows",
                 "ProgramFiles": r"D:\Program Files"})
    assert win.classify(
        ["/bin/echo", "hi"]).level == "approval"
    assert win.classify(
        [r"D:\Windows\System32\echo.exe", "hi"]
    ).level == "safe_read"
