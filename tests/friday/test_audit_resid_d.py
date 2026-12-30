"""Audit residuals stream D: hygiene-adjacent genuine coverage.

Covers the modules the coverage audit found at 0% (benchmark
interface, daemon CLI entrypoint, motor/overlay evidence
harnesses, environment fingerprint + monitor, jarvis API
entrypoint), the fusion circular-import fix, and the lazy
import-health check wired into doctor.

These are behaviour tests, not import smoke: each module is
driven through its real public surface with varied inputs and
its outputs/evidence asserted.
"""
from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- fusion


# ------------------------------------------------------- agent_desktop

def test_agent_desktop_benchmark_evidence_law():
    from friday.benchmarks.agent_desktop import (
        DEFAULT_TASKS, DesktopTask, run_benchmark)

    assert DEFAULT_TASKS and all(
        t.goal for t in DEFAULT_TASKS)

    tasks = [
        DesktopTask("real", "do a thing",
                    check=lambda out: out.get("proof") == 42),
        DesktopTask("no-evidence", "claim success"),
        DesktopTask("check-rejects", "lie",
                    check=lambda out: False),
        DesktopTask("explodes", "crash"),
        DesktopTask("honest-fail", "try"),
    ]

    def runner(task):
        if task.id == "real":
            return {"ok": True, "evidence": "saw it",
                    "proof": 42, "steps": 3}
        if task.id == "no-evidence":
            return {"ok": True}
        if task.id == "check-rejects":
            return {"ok": True, "evidence": "trust me"}
        if task.id == "explodes":
            raise RuntimeError("boom")
        return {"ok": False, "evidence": "blocked",
                "foreground_disturbed": True}

    report = run_benchmark(tasks, runner)
    by_id = {t["task_id"]: t for t in report["tasks"]}
    assert by_id["real"]["ok"] is True
    assert by_id["real"]["steps"] == 3
    # Success without evidence is not a pass.
    assert by_id["no-evidence"]["ok"] is False
    assert "evidence" in by_id["no-evidence"]["evidence"]
    # A check callable overrides a runner's success claim.
    assert by_id["check-rejects"]["ok"] is False
    assert "check" in by_id["check-rejects"]["evidence"]
    # Runner exceptions become failures, not crashes.
    assert by_id["explodes"]["ok"] is False
    assert "boom" in by_id["explodes"]["evidence"]
    assert report["passed"] == 1
    assert report["total"] == 5
    assert report["score"] == pytest.approx(0.2)
    assert report["disturbances"] == 1
    json.dumps(report)  # JSON-safe

    empty = run_benchmark([], runner)
    assert empty["score"] == 0.0 and empty["total"] == 0


# --------------------------------------------------------- daemon CLI

def test_daemon_cli_state_dir_resolution(tmp_path, monkeypatch):
    from friday.daemon.__main__ import _state_dir

    assert _state_dir(str(tmp_path)) == tmp_path / "daemon"

    root = tmp_path / "profiles"
    (root / "alice" / "daemon").mkdir(parents=True)
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(root))
    assert _state_dir() == root / "alice" / "daemon"

    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(empty_root))
    assert _state_dir() == empty_root / "daemon"

    monkeypatch.delenv("JARVIS_PROFILES_ROOT")
    monkeypatch.setattr(Path, "home", classmethod(
        lambda cls: tmp_path))
    assert _state_dir() == tmp_path / ".jarvis" / "daemon"


def test_daemon_cli_status_and_control_file(tmp_path, capsys):
    from friday.daemon.__main__ import main

    profile = tmp_path / "profile"
    # No heartbeat yet: honest stopped + exit 1.
    assert main(["status", "--profile-dir", str(profile)]) == 1
    assert json.loads(capsys.readouterr().out)["state"] == "stopped"

    daemon_dir = profile / "daemon"
    daemon_dir.mkdir(parents=True)
    import time as _time
    (daemon_dir / "heartbeat.json").write_text(
        json.dumps({"state": "running", "pid": 123,
                    "heartbeat_at": _time.time()}),
        encoding="utf-8", newline="")
    assert main(["status", "--profile-dir", str(profile)]) == 0
    assert json.loads(capsys.readouterr().out)["pid"] == 123

    # Control actions queue as unique files under control.d/
    # (prod5-a): the old single control.json slot let two
    # commands inside one poll window overwrite each other
    # while both CLI invocations reported success. The
    # daemon that will consume them exists before they are
    # queued, as in production.
    from friday.daemon.core import JarvisDaemon
    daemon = JarvisDaemon(
        SimpleNamespace(profile_dir=profile, paused=False),
        state_dir=daemon_dir)
    calls = []
    for name in ("pause", "resume", "kill", "reset_kill"):
        setattr(daemon, name,
                (lambda n: lambda source="cli":
                 calls.append(n))(name))
    daemon.stop = lambda: calls.append("stop")

    actions = [("pause", "pause"), ("resume", "resume"),
               ("kill", "kill"), ("reset-kill", "reset_kill"),
               ("stop", "stop")]
    queued = []
    for action, written in actions:
        assert main([action, "--profile-dir",
                     str(profile)]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["requested"] == written
        assert out["daemon_heartbeat"] == "fresh"
        assert "warning" not in out
        # Final CLI output names this command's own queued
        # file, inside the queue dir -- never the legacy
        # single slot, which the CLI no longer writes.
        control_file = Path(out["control_file"])
        assert control_file.parent == daemon_dir / "control.d"
        assert control_file.is_file()
        control = json.loads(
            control_file.read_text(encoding="utf-8"))
        assert control["action"] == written
        assert control["source"] == "cli"
        assert control["ts"] > 0
        assert control["id"]
        queued.append((control_file, control))

    # Nothing was overwritten: every command coexists in the
    # queue, with unique files/ids, in issued (timestamp)
    # order, and no legacy control.json was created.
    assert not (daemon_dir / "control.json").exists()
    assert len({path for path, _ in queued}) == len(actions)
    assert len({control["id"] for _, control in queued}) == \
        len(actions)
    assert [control["action"] for _, control in queued] == \
        [written for _, written in actions]
    stamps = [control["ts"] for _, control in queued]
    assert stamps == sorted(stamps)
    assert sorted((daemon_dir / "control.d").glob("*.json")) == \
        sorted(path for path, _ in queued)

    # One poll applies each queued command exactly once, in
    # order (stop dispatches from a side thread), drains the
    # queue, and a second poll replays nothing.
    daemon._control_tick()
    deadline = _time.time() + 10
    while len(calls) < len(actions) and _time.time() < deadline:
        _time.sleep(0.01)
    assert calls == [written for _, written in actions]
    assert daemon._stop_requested is True
    assert list((daemon_dir / "control.d").iterdir()) == []
    daemon._control_tick()
    assert calls == [written for _, written in actions]


def test_daemon_cli_autostart_and_run(tmp_path, capsys,
                                       monkeypatch):
    import friday.daemon.autostart as autostart
    from friday.daemon.__main__ import main

    calls = {}

    class FakeManager:
        def install(self, spec, xml_path):
            calls["install"] = (spec, xml_path)
            return {"installed": True}

        def uninstall(self):
            calls["uninstall"] = True
            return {"uninstalled": False}

    monkeypatch.setattr(autostart, "AutostartManager",
                        FakeManager)
    monkeypatch.setattr(
        autostart, "default_spec",
        lambda root, profile_dir=None: ("spec", root,
                                         profile_dir))
    profile = tmp_path / "profile"
    assert main(["install-autostart",
                 "--profile-dir", str(profile),
                 "--root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["installed"]
    spec, xml_path = calls["install"]
    assert spec[1] == tmp_path.resolve()
    assert spec[2] == profile
    assert xml_path.name == "jarvis-daemon-task.xml"

    # A manager reporting failure is a non-zero exit, not a lie.
    assert main(["uninstall-autostart",
                 "--profile-dir", str(profile)]) == 1
    capsys.readouterr()

    # run: one production entrypoint (panel + daemon loops
    # via the server); explicit profile must already exist.
    import os as _os
    import friday.api.server as server

    def fake_serve(argv):
        calls["serve"] = list(argv)
        calls["profile_env"] = _os.environ.get("JARVIS_PROFILE_DIR")
        return 7

    monkeypatch.setattr(server, "main", fake_serve)
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    assert main(["run"]) == 7
    assert calls["serve"] == []
    # No profile.toml yet: refuse to boot a different profile.
    assert main(["run", "--profile-dir", str(profile)]) == 2
    capsys.readouterr()
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "profile.toml").write_text("", encoding="utf-8",
                                          newline="\n")
    assert main(["run", "--profile-dir", str(profile)]) == 7
    assert calls["profile_env"] == str(profile)

    def exploding_serve(argv):
        raise RuntimeError("nope")

    monkeypatch.setattr(server, "main", exploding_serve)
    assert main(["run"]) == 1
    assert "nope" in json.loads(capsys.readouterr().out)["error"]


# ------------------------------------------------------------- harnesses

def test_motor_harness_evidence(tmp_path, capsys):
    from friday.motor.harness import main, run

    evidence = run(tmp_path / "motor")
    assert evidence["simulated"] is True
    # Name the failed checks in the assertion, like the
    # overlay harness test below: a bare AssertionError from
    # a PC installer run (overlay28 resid_d) says nothing
    # about which scenario failed or why.
    failed = [row for row in evidence["checks"]
              if not row["ok"]]
    assert evidence["failed"] == 0, (
        f"failed checks: {failed}")
    assert evidence["passed"] >= 10, evidence["checks"]
    assert evidence["paint_result"]["pixels"]["ok"], \
        evidence["paint_result"]
    saved = Path(evidence["paint_result"]["saved_path"])
    assert saved.is_file() and saved.stat().st_size > 0, \
        evidence["paint_result"]
    on_disk = json.loads(
        (tmp_path / "motor" / "evidence.json").read_text(
            encoding="utf-8"))
    assert on_disk["passed"] == evidence["passed"]

    rc = main(["--out", str(tmp_path / "motor2")])
    stdout = capsys.readouterr().out
    assert rc == 0 and "0 failed" in stdout, (
        f"motor harness rc={rc}; stdout tail: "
        f"{stdout[-2000:]}")


def test_overlay_harness_evidence(tmp_path, monkeypatch, capsys):
    from friday.overlay.harness import main

    # main() setdefaults this for its own process; pre-set via
    # monkeypatch so the test process env is restored after.
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    out = tmp_path / "overlay"
    rc = main(["--out", str(out)])
    stdout = capsys.readouterr().out
    evidence = json.loads(
        (out / "evidence.json").read_text(encoding="utf-8"))
    # Name the failed checks in the assertion: a bare
    # "assert 1 == 0" from a PC installer run says nothing
    # about which scenario failed or why.
    failed = [row for row in evidence["checks"]
              if not row["ok"]]
    assert rc == 0 and evidence["failed"] == 0, (
        f"failed checks: {failed}; stdout tail: "
        f"{stdout[-2000:]}")
    assert "0 failed" in stdout
    assert evidence["passed"] >= 30
    assert (out / "cursor-progress.png").stat().st_size > 0
    assert (out / "progress-mobile.png").stat().st_size > 0


def test_overlay_preview_fonts_are_platform_native(tmp_path,
                                                    monkeypatch):
    """Regression: the PIL preview hardcoded the Linux DejaVu
    path, so on Windows every label fell back to one small
    default size.  Candidates must be platform-native, and
    the no-system-font fallback must keep requested sizes."""
    from friday.overlay import render

    win = render._preview_font_candidates(
        platform="win32", environ={"WINDIR": r"D:\Win"})
    assert win[0][0] == r"D:\Win\Fonts\segoeui.ttf"
    assert win[0][1] == r"D:\Win\Fonts\segoeuib.ttf"
    assert all("/usr/" not in regular for regular, _ in win)
    linux = render._preview_font_candidates(
        platform="linux", environ={})
    assert linux[0][0].endswith("DejaVuSans.ttf")
    assert linux[0][1].endswith("DejaVuSans-Bold.ttf")

    class NoSystemFonts:
        @staticmethod
        def truetype(path, size):
            raise OSError("cannot open resource")

        @staticmethod
        def load_default(size=None):
            return ("default", size)

    fonts, bold = render._load_preview_fonts(NoSystemFonts)
    assert fonts[12] == ("default", 12)
    assert fonts[15] == ("default", 15)
    assert bold == ("default", 14)

    # End to end with no system font candidates at all: the
    # preview still renders sized text, not a blank/tiny PNG.
    monkeypatch.setattr(render, "_preview_font_candidates",
                        lambda *a, **k: [])
    path = tmp_path / "preview.png"
    render.render_preview_png(
        [{"op": "text", "x": 20, "y": 30,
          "text": "Working on it", "color": "#eef1ff",
          "size": 14.5, "anchor": "lm", "opacity": 1.0}],
        str(path), width=390, height=200)
    assert path.stat().st_size > 1000


def test_overlay_harness_scratch_dir_windows_cleanup():
    """Regression: PanelState holds WAL SQLite connections
    open, and Windows cannot delete open files, so scratch
    cleanup must never raise out of a scenario; the panel's
    stores are also closed explicitly."""
    from friday.overlay.harness import (
        _close_panel_stores, _scratch_dir)

    scratch = _scratch_dir()
    assert scratch._ignore_cleanup_errors is True
    with scratch as tmp:
        held = Path(tmp) / "held.db"
        handle = held.open("wb")
        handle.write(b"x")
        handle.flush()
        # Exiting with the file still open must not raise
        # (on Windows the delete itself is refused).
    handle.close()

    closed = []

    class Conn:
        def __init__(self, name):
            self.name = name

        def close(self):
            closed.append(self.name)

    class Store:
        def __init__(self, name):
            self._conn = Conn(name)

    class Nested:
        def __init__(self):
            self.brain = Store("brain")

    class Panel:
        def __init__(self):
            self.memory = Store("memory")
            self.quota = Store("quota")
            self.nested = Nested()
            self.plain = object()

    _close_panel_stores(Panel())
    assert sorted(closed) == ["brain", "memory", "quota"]


# ----------------------------------------------------------- fingerprint

def _world(*, title="Doc - Editor", class_name="EditorWindow",
           process="editor.exe", elements=(), shot="abc123"):
    return SimpleNamespace(
        active_window=SimpleNamespace(
            title=title, class_name=class_name,
            process_name=process),
        ui_elements=list(elements),
        screenshot_hash=shot)


def _el(kind, enabled=True, text="label"):
    return SimpleNamespace(control_type=kind, enabled=enabled,
                           text=text)


def test_fingerprint_determinism_and_title_exclusion():
    from friday.perception.fingerprint import compute_fingerprint

    elements = [_el("Button"), _el("Edit"), _el("Text")]
    a = compute_fingerprint(_world(elements=elements),
                            platform="win32")
    b = compute_fingerprint(_world(elements=elements),
                            platform="win32")
    assert a == b and len(a.digest) == 64

    # Window title is volatile identity: never in the fingerprint.
    renamed = compute_fingerprint(
        _world(title="Other doc - Editor", elements=elements),
        platform="win32")
    assert renamed.digest == a.digest

    # Generic structural/version signals do change identity.
    for changed in (
            _world(class_name="BrowserWindow", elements=elements),
            _world(process="browser.exe", elements=elements),
            _world(elements=elements + [_el("Button")]),
            _world(elements=elements, shot="different")):
        assert compute_fingerprint(
            changed, platform="win32").digest != a.digest
    assert compute_fingerprint(
        _world(elements=elements), platform="linux").digest \
        != a.digest
    assert compute_fingerprint(
        _world(elements=elements), platform="win32",
        capability_version="2").digest != a.digest

    as_dict = a.to_dict()
    assert json.loads(json.dumps(as_dict)) == as_dict
    assert as_dict["components"]["window_kind"] == \
        "EditorWindow|editor.exe"


def test_fingerprint_sparse_and_malformed_inputs_are_total():
    from friday.perception.fingerprint import (
        compute_fingerprint, compute_ui_fingerprint)

    for sparse in (None, object(), {},
                   SimpleNamespace(active_window=None)):
        fp = compute_fingerprint(sparse, platform="win32")
        assert len(fp.digest) == 64
        assert fp.ui_fingerprint == ""
    # Malformed (non-iterable) ui_elements is unknown, not empty.
    fp = compute_fingerprint({"ui_elements": "nope"},
                             platform="win32")
    assert len(fp.digest) == 64
    assert fp.ui_fingerprint != ""
    # Dict-shaped world states work too.
    fp = compute_fingerprint(
        {"active_window": {"class_name": "C",
                           "process_name": "p"},
         "ui_elements": [{"control_type": "button",
                          "enabled": True}],
         "screenshot_hash": "h"}, platform="win32")
    assert fp.components["window_kind"] == "C|p"
    assert fp.ui_fingerprint

    # UI fingerprint: interactive kinds only, enabled only,
    # order-independent, count-sensitive.
    one = compute_ui_fingerprint(
        _world(elements=[_el("Button"), _el("Edit")]))
    reordered = compute_ui_fingerprint(
        _world(elements=[_el("Edit"), _el("Button")]))
    assert one == reordered and one
    assert compute_ui_fingerprint(_world(elements=[
        _el("Button"), _el("Button"), _el("Edit")])) != one
    assert compute_ui_fingerprint(
        _world(elements=[_el("Text"), _el("Image")])) == ""
    assert compute_ui_fingerprint(
        _world(elements=[_el("Button", enabled=False)])) == ""
    # Element text never leaks into structure identity.
    assert compute_ui_fingerprint(_world(
        elements=[_el("Button", text="Send")])) == \
        compute_ui_fingerprint(_world(
            elements=[_el("Button", text="Delete")]))


def test_fingerprint_monitor_change_events():
    from friday.perception.fingerprint_monitor import (
        FingerprintMonitor, attach_fingerprint_monitor)

    published = []

    class FakeKernel:
        def health(self):
            return {"tick": 41}

        def publish_event(self, event):
            published.append(event)

    monitor = attach_fingerprint_monitor(FakeKernel())
    world = _world(elements=[_el("Button")])
    assert monitor.observe("env-a", world,
                           platform="win32") == "first_seen"
    assert published == []  # baseline emits nothing
    assert monitor.observe("env-a", world,
                           platform="win32") == "unchanged"
    assert published == []

    changed = _world(elements=[_el("Button"), _el("Edit")],
                     shot="new-hash")
    assert monitor.observe("env-a", changed,
                           platform="win32") == "changed"
    assert [e.event_type for e in published] == [
        "environment.fingerprint_changed",
        "environment.capabilities_invalidated"]
    payload = dict(published[0].payload)
    assert payload["env_key"] == "env-a"
    assert payload["previous_digest"] != payload["current_digest"]
    assert "visual_hash" in payload["changed_components"]
    assert "ui_fingerprint" in payload["changed_components"]
    json.dumps(payload)  # replay-safe plain data
    assert monitor.last("env-a").digest == \
        payload["current_digest"]
    assert monitor.last("never-seen") is None

    # Inert without a kernel: tracks, emits nothing, no crash.
    inert = attach_fingerprint_monitor(None)
    assert inert.observe("e", world, platform="win32") == \
        "first_seen"
    assert inert.observe("e", changed, platform="win32") == \
        "changed"

    # Reusing a supplied monitor keeps its registry.
    reused = attach_fingerprint_monitor(
        FakeKernel(), monitor=inert)
    assert reused is inert
    assert reused.environment_count == 1

    # Bounded registry evicts the oldest environment.
    bounded = FingerprintMonitor(max_environments=2)
    for key in ("a", "b", "c"):
        bounded.observe(key, world, platform="win32")
    assert bounded.environment_count == 2
    assert bounded.last("a") is None
    assert bounded.last("c") is not None

    # A kernel whose health() explodes still gets its events.
    class SickKernel(FakeKernel):
        def health(self):
            raise RuntimeError("sick")

    sick = attach_fingerprint_monitor(SickKernel())
    sick.observe("x", world, platform="win32")
    before = len(published)
    assert sick.observe("x", changed,
                        platform="win32") == "changed"
    assert len(published) == before + 2

    # Malformed env key degrades to "error", never raises.
    class Unstringable:
        def __str__(self):
            raise ValueError("no")

    assert monitor.observe(Unstringable(), world) == "error"


# ------------------------------------------------------ jarvis entrypoint

def test_jarvis_api_server_delegates_and_runs_as_main(
        monkeypatch):
    import friday.api.server as friday_server
    import jarvis.api.server as jarvis_server

    assert jarvis_server.create_app is friday_server.create_app
    assert jarvis_server.main is friday_server.main
    assert jarvis_server.start_server is \
        friday_server.start_server
    assert jarvis_server.__all__ == [
        "create_app", "main", "start_server"]

    # `python -m jarvis.api.server` exits with main()'s code.
    # The shim is a CLI launcher, so it forwards sys.argv[1:]
    # explicitly (prod3-a/suite40): friday main(argv=None)
    # means "no arguments" for programmatic callers and must
    # never inherit the host process's argv, while --help and
    # unknown flags on the command line still reach the one
    # validator. A zero-argument double here was stale.
    seen = []

    def fake_main(argv):
        seen.append(argv)
        return 42

    monkeypatch.setattr(friday_server, "main", fake_main)
    monkeypatch.setattr(
        sys, "argv", ["jarvis.api.server", "--help"])
    monkeypatch.delitem(sys.modules, "jarvis.api.server",
                        raising=False)
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("jarvis.api.server", run_name="__main__")
    assert excinfo.value.code == 42
    assert seen == [["--help"]]


# --------------------------------------------------------- import health

def test_import_health_discovery_and_explicit_skips():
    from friday.hardening.import_health import (
        classify_skip, discover_modules)

    modules = discover_modules()
    assert "jarvis.api.server" in modules
    assert "friday" in modules and "jarvis" in modules
    assert modules == sorted(set(modules))
    assert len(modules) > 300
    entrypoints = [m for m in modules
                   if m.endswith(".__main__")]
    assert entrypoints  # daemon/benchmarks CLIs exist
    for entrypoint in entrypoints:
        reason = classify_skip(entrypoint)
        assert reason and "entrypoint" in reason
        assert entrypoint[: -len(".__main__")] in reason
    assert classify_skip("friday.perception.fingerprint") is None


def test_import_health_subset_failure_and_platform_skip(
        tmp_path):
    from friday.hardening.import_health import check_import_health

    pkg = tmp_path / "probe_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8", newline="")
    (pkg / "good.py").write_text("VALUE = 1\n", encoding="utf-8", newline="")
    (pkg / "broken.py").write_text(
        "import definitely_not_a_real_dependency_xyz\n",
        encoding="utf-8", newline="")
    (pkg / "windows_only.py").write_text(
        "import win32api\n", encoding="utf-8", newline="")

    report = check_import_health(
        ["probe_pkg.good", "probe_pkg.broken",
         "probe_pkg.windows_only", "friday.daemon.__main__"],
        base=tmp_path)
    assert report["total"] == 4
    failed = {f["module"] for f in report["failed"]}
    skipped = {s["module"]: s["reason"]
               for s in report["skipped"]}
    assert "probe_pkg.broken" in failed
    assert "probe_pkg.good" not in failed
    assert "probe_pkg.good" not in skipped
    assert "friday.daemon.__main__" in skipped
    if not sys.platform.startswith("win"):
        assert "platform" in skipped["probe_pkg.windows_only"]
        assert report["ok"] == 1
    elif _win32api_importable():
        # pywin32 installed (the PC): windows_only imports
        # fine, so it is a second ok, not a failure.  The
        # old assertion hardcoded ok == 1 from the VM, where
        # win32api is absent.
        assert "probe_pkg.windows_only" not in failed
        assert "probe_pkg.windows_only" not in skipped
        assert report["ok"] == 2
    else:
        # On Windows a missing win32api is a real failure.
        assert "probe_pkg.windows_only" in failed
        assert report["ok"] == 1
    # Every module accounted for exactly once.
    assert report["ok"] + len(report["failed"]) + \
        len(report["skipped"]) == report["total"]
    json.dumps(report)


def _win32api_importable() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("win32api") is not None
    except (ImportError, ValueError):
        return False


def test_import_health_unicode_error_output(tmp_path):
    """Import errors carrying non-cp1252 text must be
    reported, not crash the checker: child output is decoded
    as utf-8 explicitly (locale decoding is cp1252 on
    Windows)."""
    from friday.hardening.import_health import check_import_health

    pkg = tmp_path / "noisy_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "", encoding="utf-8", newline="")
    (pkg / "noisy.py").write_text(
        "import sys\n"
        "sys.stderr.buffer.write(\n"
        "    'caf\\u00e9 \\u2713\\n'.encode('utf-8'))\n"
        "raise RuntimeError('caf\\u00e9 \\u2713')\n",
        encoding="utf-8", newline="")
    report = check_import_health(
        ["noisy_pkg.noisy"], base=tmp_path)
    assert report["ok"] == 0
    assert report["failed"][0]["module"] == "noisy_pkg.noisy"
    assert "\u2713" in report["failed"][0]["error"]


def test_doctor_import_health_check_wiring():
    from friday.hardening.doctor import doctor_report

    # Not supplied -> no invented check.
    plain = doctor_report()
    assert all(c["name"] != "import_health"
               for c in plain["checks"])

    healthy = doctor_report(import_health={
        "total": 318, "ok": 317, "failed": [],
        "skipped": [{"module": "friday.daemon.__main__",
                     "reason": "entrypoint"}]})
    check = next(c for c in healthy["checks"]
                 if c["name"] == "import_health")
    assert check["status"] == "ok"
    assert "317" in check["detail"]

    broken = doctor_report(import_health={
        "total": 319, "ok": 316,
        "failed": [{"module": "friday.perception.fingerprint",
                    "error": "circular import"}],
        "skipped": []})
    check = next(c for c in broken["checks"]
                 if c["name"] == "import_health")
    assert check["status"] == "fail"
    assert "friday.perception.fingerprint" in check["detail"]
    assert broken["status"] == "fail"


def test_every_module_imports_in_isolation():
    """The wired gate: all friday/jarvis modules, one subprocess
    each, explicit skips only. Catches circular imports that
    import order would otherwise mask."""
    from friday.hardening.import_health import check_import_health

    report = check_import_health()
    assert report["failed"] == [], report["failed"]
    assert report["ok"] + len(report["skipped"]) == \
        report["total"]
    assert report["total"] > 300
    for skip in report["skipped"]:
        assert skip["reason"]  # never a silent skip


def test_explicit_all_surfaces_resolve():
    """Hygiene guard: explicit __all__ lists must name real
    attributes (a stale entry is a broken `import *`)."""
    import importlib

    for name in ("friday.motor", "friday.router", "jarvis",
                 "jarvis.api.server"):
        module = importlib.import_module(name)
        exported = getattr(module, "__all__", None)
        assert exported, f"{name} lost its explicit __all__"
        assert len(exported) == len(set(exported)), name
        for attr in exported:
            assert hasattr(module, attr), f"{name}.{attr}"
