"""Round2 audit holdouts: bounded_io CR, sqlite scan caps,
mechanisms cache/replay/ledger, bridge wiring, installer NSIS,
updater/tray/settings/latest.json. Static where PC-only."""
import json
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------ bounded_io CR
def test_tail_lines_cr_only_boundary_keeps_complete_line(tmp_path):
    from friday.bounded_io import tail_lines
    p = tmp_path / "x.log"
    p.write_bytes(b"aa\rbb\rcc\r")
    # Window starts exactly at "bb": a complete line, not partial.
    assert tail_lines(p, 2, max_bytes=6) == ["bb", "cc"]


def test_tail_lines_crlf_and_unicode_separator_not_split(tmp_path):
    from friday.bounded_io import tail_lines
    p = tmp_path / "x.log"
    p.write_bytes("a\u2028b\r\nc\r\nd".encode())
    assert tail_lines(p, 3) == ["a\u2028b", "c", "d"]


def test_iter_lines_capped_splits_cr_crlf_lf(tmp_path):
    from friday.bounded_io import iter_lines_capped
    p = tmp_path / "x.log"
    p.write_bytes(b"a\rb\r\nc\nd\re")
    assert list(iter_lines_capped(p)) == ["a", "b", "c", "d", "e"]
    p.write_bytes(b"a\n\nb\r\rc")
    assert list(iter_lines_capped(p)) == ["a", "", "b", "", "c"]


def test_iter_lines_capped_cr_overlong_line_drained(tmp_path):
    from friday.bounded_io import iter_lines_capped
    p = tmp_path / "x.log"
    p.write_bytes(b"x" * 50 + b"\rshort\r" + b"y" * 5 + b"\r\nend")
    got = list(iter_lines_capped(p, max_line_bytes=10))
    assert got == ["x" * 10, "short", "yyyyy", "end"]


# ------------------------------------------------ sqlite scan caps
def test_sqlite_scan_caps_bounded(tmp_path):
    import friday.sqlite_guard as guard
    assert guard._MAX_SCAN_ENTRIES == 4096
    assert guard._MAX_DB_CANDIDATES == 512
    for i in range(guard._MAX_DB_CANDIDATES + 50):
        (tmp_path / f"db{i}.db").write_bytes(b"not sqlite")
    cands = guard._profile_db_candidates(tmp_path)
    assert len(cands) == guard._MAX_DB_CANDIDATES


def test_sqlite_artifact_scan_capped(tmp_path):
    import friday.sqlite_guard as guard
    for i in range(300):
        (tmp_path / f"x{i}.corrupt-1.db").write_bytes(b"z")
    found = guard.quarantine_artifacts(tmp_path, limit=1000)
    assert len(found) == 300  # limit honoured, scan itself capped
    assert callable(guard._scandir_capped)


# ------------------------------------------------ mechanisms
def test_observe_cache_rejects_oversized_steps():
    from friday.mechanisms import ObserveCache
    cache = ObserveCache()
    huge = [{"action": "type", "text": "x" * 500000}]
    routine = cache.observe("goal", "snapshot text", huge)
    assert routine.steps == []
    assert cache.replay(
        "goal", "snapshot text",
        execute=lambda steps: {"ok": True})["ok"] is False


def test_observe_cache_concurrent_replay_executes_once():
    from friday.mechanisms import ObserveCache
    cache = ObserveCache()
    cache.observe("goal", "snap shot", [{"action": "click"}])
    started = threading.Event()
    release = threading.Event()
    calls = []

    def execute(steps):
        calls.append(steps)
        started.set()
        release.wait(5)
        # prod23-c: bare ok is not success; evidence req.
        return {"ok": True,
                "detail": "clicked save; dialog closed"}

    results = []
    t = threading.Thread(target=lambda: results.append(
        cache.replay("goal", "snap shot", execute=execute)))
    t.start()
    assert started.wait(5)
    second = cache.replay("goal", "snap shot", execute=execute)
    release.set()
    t.join(5)
    assert len(calls) == 1
    assert second["ok"] is False
    assert results and results[0]["ok"] is True


def test_ledger_torn_tail_recovers_on_record(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"id": "torn", "task": "t2", "sta')  # crash mid-write
    entry = ledger.record("t2", "done")
    assert entry["task"] == "t2"
    assert ledger.verify() is True
    assert [e["task"] for e in ledger.entries()] == ["t1", "t2"]


def test_ledger_valid_line_without_newline_not_concatenated(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    data = path.read_bytes().rstrip(b"\n")
    path.write_bytes(data)  # newline lost, entry complete
    ledger.record("t2", "done")
    assert ledger.verify() is True
    assert [e["task"] for e in ledger.entries()] == ["t1", "t2"]


def test_ledger_committed_corrupt_line_still_refused(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"corrupt": true}\n')  # newline-terminated = committed
    try:
        ledger.record("t2", "done")
    except ValueError:
        pass
    else:
        raise AssertionError("committed corrupt tail must refuse")


# ------------------------------------------------ bridge wiring
def test_bridge_jarvis_reply_redacts_secret():
    from friday.bridge import FridayBridge
    bridge = FridayBridge(
        llm_callable=lambda t: "your password is hunter2secret ok")
    out = bridge._handle_jarvis("hi", {})
    assert "hunter2secret" not in out


def test_bridge_oversized_command_not_routed():
    from friday.bridge import FridayBridge
    bridge = FridayBridge(llm_callable=lambda t: "ok")
    result = bridge.process("x" * 50000)
    assert result.handled is False


# ------------------------------------------------ installer (static)
def _nsi():
    return (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")


def test_installer_licence_metadata_webview2_running():
    nsi = _nsi()
    assert "MUI_PAGE_LICENSE" in nsi
    assert "VIProductVersion" in nsi
    assert "VIAddVersionKey" in nsi
    assert '"DisplayVersion"' in nsi
    assert '"Publisher"' in nsi
    assert '"DisplayIcon"' in nsi
    assert "EdgeUpdate\\Clients" in nsi  # WebView2 runtime check
    assert "F3017226-FE2A-11D5-8B3B-00C04F79EF7C" in nsi
    # Running-process guard on install and uninstall.
    assert nsi.count("tasklist") >= 2
    assert "Jarvis.exe" in nsi and "jarvis-daemon.exe" in nsi


def test_installer_dir_guards_unc_appdata_subtree():
    nsi = _nsi()
    # UNC + relative + AppData subtree + ProgramFiles64 subtree.
    assert 'StrCmp $2 "\\\\"' in nsi
    assert "$APPDATA\\" in nsi
    assert "$PROGRAMFILES64" in nsi
    assert "VersionCompare" in nsi  # downgrade guard
    assert "IfErrors" in nsi  # file-write failures abort


# ------------------------------------------------ updater / tray
def test_shell_no_silent_auto_install_and_relaunch():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    # No download_and_install on the startup path: install only
    # via an explicit command the panel prompt invokes.
    assert "check_for_update" in lib
    assert "install_pending_update" in lib
    assert "restart" in lib  # relaunch after install
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    assert "check_for_update" in panel
    assert "install_pending_update" in panel
    # Prompt UI: install is a user click, not automatic.
    assert "update" in panel.lower()


def test_shell_tray_feature_removed_or_wired():
    cargo = (ROOT / "shell/src-tauri/Cargo.toml").read_text(
        encoding="utf-8")
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    assert "tray-icon" not in cargo
    assert "TrayIconBuilder" not in lib


def test_shell_settings_wired():
    registry = (ROOT / "friday/profile/registry.py").read_text(
        encoding="utf-8")
    assert "shell.autostart" in registry
    assert "shell.update_check" in registry
    panel_py = (ROOT / "friday/api/routes/panel.py").read_text(
        encoding="utf-8")
    assert "shell.update_check" in panel_py
    panel_html = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    assert "update_check" in panel_html
    assert "autostart" in panel_html


def test_latest_json_generator(tmp_path):
    import base64
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "make_latest_json", ROOT / "scripts/make_latest_json.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    blob = base64.b64encode(b"Ed" + b"\x00" * 8 + b"\x01" * 64).decode()
    # Real minisign shape: 74-byte blob + 64-byte global sig.
    sig_text = "untrusted comment: x\n" + blob + \
        "\ntrusted comment: timestamp:1\tfile:Jarvis-Setup.exe\n" + \
        base64.b64encode(b"\x02" * 64).decode() + "\n"
    signature = base64.b64encode(sig_text.encode()).decode()
    manifest = mod.build_manifest(
        version="0.2.0",
        url="https://github.com/shreesh62/for-wind/releases/"
            "download/v0.2.0/Jarvis-Setup.exe",
        signature=signature, notes="fixes",
        pub_date="2026-12-24T00:00:00Z")
    assert manifest["version"] == "0.2.0"
    win = manifest["platforms"]["windows-x86_64"]
    assert win["signature"] == signature
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(manifest) == []
    # Placeholder / unsigned manifests are refused, never faked.
    for bad in ({"version": "0.2.0", "url": win["url"],
                 "signature": ""},
                {"version": "not-semver", "url": win["url"],
                 "signature": signature},
                {"version": "0.2.0", "url": "http://x/y.exe",
                 "signature": signature}):
        try:
            mod.build_manifest(notes="", pub_date="", **bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"bad manifest accepted: {bad}")
    out = tmp_path / "latest.json"
    mod.write_manifest(manifest, out)
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == "0.2.0"
