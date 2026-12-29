"""Installer-stream holdouts (whole-code audit 2026-12-23).

Static/template assertions for NSIS/PowerShell (not executable
in the Linux VM) + unit tests for first_run/build gate.
Unseen variations: spaced/ampersand paths, placeholder keys,
stale exported env, symlinked .env, GPL distribution mode.
"""
import importlib.util

import pytest
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- NSIS -----------------------------------------------------

def test_nsis_uninstall_string_quoted_for_spaced_paths():
    nsi = _read("packaging/installer.nsi")
    assert '\'"$INSTDIR\\uninstall.exe"\'' in nsi
    assert '\'"$INSTDIR\\uninstall.exe" /S\'' in nsi
    # The old unquoted form must not come back.
    assert '"UninstallString" "$INSTDIR' not in nsi


def test_nsis_uninstall_keeps_user_data_and_removes_only_own():
    nsi = _read("packaging/installer.nsi")
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    # Never deletes profile/memory/models under APPDATA.
    for line in uninstall.splitlines():
        stripped = line.strip()
        if stripped.startswith(("RMDir", "Delete")):
            assert "$APPDATA" not in stripped, stripped
    assert "survives uninstall" in uninstall
    # Removes exactly the JARVIS-owned task + shortcut.
    assert 'schtasks /Delete /TN "JARVIS Daemon" /F' in uninstall
    assert 'Delete "$SMPROGRAMS\\JARVIS.lnk"' in uninstall
    # Recursive delete is guarded + install dir itself is
    # non-recursive (user-added files survive).
    assert "refusing to delete" in uninstall
    assert 'RMDir "$INSTDIR"' in uninstall
    assert 'RMDir /r "$INSTDIR"' not in uninstall
    # Only our registry value, not the whole Software\\Jarvis key.
    assert 'DeleteRegValue HKCU "Software\\Jarvis" "InstallDir"' in nsi
    assert 'DeleteRegKey HKCU "Software\\Jarvis"' not in nsi
    assert "SetShellVarContext current" in nsi
    assert "RequestExecutionLevel user" in nsi


# --- autostart PowerShell ------------------------------------

def test_static_autostart_ps1_escapes_xml_and_checks_exit_codes():
    ps1 = _read("scripts/install_autostart.ps1")
    assert "SecurityElement]::Escape" in ps1
    for raw in ("<Command>$command</Command>",
                "<WorkingDirectory>$root</WorkingDirectory>"):
        assert raw not in ps1
    assert ps1.count("$LASTEXITCODE") == 4
    assert "throw" in ps1
    # Success message comes after the checks.
    assert ps1.index("$LASTEXITCODE") < ps1.index(
        "JARVIS will start at logon")
    # Installer layout nested sidecar + unique temp + cleanup.
    assert "jarvis-daemon\\jarvis-daemon.exe" in ps1
    assert "NewGuid" in ps1 and "Remove-Item $path" in ps1
    un = _read("scripts/uninstall_autostart.ps1")
    assert "$LASTEXITCODE" in un and "throw" in un
    assert "not present" in un


# --- .env.example ---------------------------------------------

def test_env_example_only_keys_code_reads_no_secret_solicitation():
    keys = [ln.split("=", 1)[0] for ln in
            _read(".env.example").splitlines()
            if ln and not ln.startswith("#") and "=" in ln]
    assert keys == [
        "REMOTE_API_KEY", "FRIDAY_REQUIRE_REAL_CHROME",
        "FRIDAY_CHROME_PROFILE", "FRIDAY_CHROME_USER_DATA_DIR",
        "FRIDAY_SEARCH_ENGINE", "CHROME_REMOTE_DEBUG_PORT",
        "FRIDAY_DRY_RUN"]
    prod = ""
    for base in ("friday", "packaging", "scripts"):
        for path in (ROOT / base).rglob("*.py"):
            prod += path.read_text(encoding="utf-8",
                                   errors="ignore")
    prod += _read("start_jarvis.py") + _read("main.py")
    for key in keys:
        assert key in prod, f"dead key in .env.example: {key}"
    # Dead secret-soliciting keys stay gone; provider keys are
    # panel/keychain only, not .env assignments.
    for dead in ("WEATHER_API_KEY", "TELEGRAM_BOT_TOKEN",
                 "WEBHOOK_SECRET", "NEWS_API_KEY",
                 "GEOCODING_API_KEY", "DISTANCEMATRIX_API_KEY",
                 "NVIDIA_API_KEY", "OPENROUTER_API_KEY"):
        assert dead not in keys, dead
    assert "REMOTE_API_KEY" in keys


# --- first_run -------------------------------------------------

def test_first_run_file_wins_over_stale_exported_env(
        tmp_path, monkeypatch):
    first_run = _load("first_run_holdout", "packaging/first_run.py")
    monkeypatch.setattr(first_run, "ROOT", tmp_path)
    (tmp_path / ".env").write_text(
        "REMOTE_API_KEY=\nNVIDIA_API_KEY=change-me\n",
        encoding="utf-8")
    monkeypatch.setenv("REMOTE_API_KEY", "stale-exported-value")
    assert first_run.prompt_keys(
        tmp_path / ".env", interactive=False) is True
    value = first_run._env_value(
        (tmp_path / ".env").read_text(encoding="utf-8"),
        "REMOTE_API_KEY")
    # Placeholder in file is replaced by a generated key,
    # never the stale exported value.
    assert value != "stale-exported-value"
    assert len(value) == 43
    assert all(c.isalnum() or c in "-_" for c in value)
    # Placeholder provider key never counts as configured.
    assert first_run.test_connectivity() == {
        "nvidia_configured": False,
        "openrouter_configured": False, "any_provider": False}


def test_first_run_quoted_and_export_prefixed_values(tmp_path):
    first_run = _load("first_run_holdout2", "packaging/first_run.py")
    text = 'export REMOTE_API_KEY="quoted-key"\n'
    assert first_run._env_value(text, "REMOTE_API_KEY") == \
        "quoted-key"
    env = tmp_path / ".env"
    env.write_text(text, encoding="utf-8")
    assert first_run.prompt_keys(env, interactive=False) is True
    assert "quoted-key" in env.read_text(encoding="utf-8")


def test_first_run_refuses_symlinked_env(tmp_path, monkeypatch):
    first_run = _load("first_run_holdout3", "packaging/first_run.py")
    monkeypatch.setattr(first_run, "ROOT", tmp_path)
    target = tmp_path / "elsewhere.txt"
    target.write_text("keep me", encoding="utf-8")
    (tmp_path / ".env").symlink_to(target)
    assert first_run.ensure_env() == tmp_path / ".env"
    assert target.read_text(encoding="utf-8") == "keep me"
    with pytest.raises(OSError):
        first_run._write_env(tmp_path / ".env", "x=1\n")
    assert target.read_text(encoding="utf-8") == "keep me"


def test_first_run_broken_dependency_is_reported_not_raised(
        monkeypatch):
    first_run = _load("first_run_holdout4", "packaging/first_run.py")
    real_import = __builtins__["__import__"] \
        if isinstance(__builtins__, dict) else __builtins__.__import__

    def boom(name, *a, **k):
        if name == "httpx":
            raise RuntimeError("broken wheel")
        return real_import(name, *a, **k)

    monkeypatch.setattr("builtins.__import__", boom)
    ok, missing = first_run.check_dependencies()
    assert ok is False
    assert any(m == "httpx" and "RuntimeError" in d
               for m, d in missing)


# --- locks / build gate / single installer --------------------

def test_locks_carry_hashes_for_every_pin():
    for rel in ("requirements-lock-windows.txt",
                "requirements-lock-linux.txt"):
        text = _read(rel)
        pins = [ln for ln in text.splitlines()
                if ln and not ln[0].isspace()
                and not ln.startswith("#") and "==" in ln]
        assert len(pins) == (
            72 if "windows" in rel else 77), rel
        assert text.count("--hash=sha256:") == (
            303 if "windows" in rel else 833), rel
        assert "--require-hashes" in text, rel


def test_gpl_gate_fails_only_for_distribution():
    from scripts.build_installer import dry_run
    local = dry_run()
    assert local["distribution_ok"] is False  # GPL present today
    assert local["ok"] is True, [
        c for c in local["checks"] if not c["ok"]]
    dist = dry_run(for_distribution=True)
    failed = [c["check"] for c in dist["checks"] if not c["ok"]]
    # scripts31: distribution also fails on unsigned/
    # placeholder-updater warnings, not GPL alone.
    assert failed == ["gpl-distribution-gate",
                      "distribution-ready"], failed
    assert dist["ok"] is False
    assert dist["canonical_installer"] == \
        "packaging/installer.nsi"
    steps = " ".join(dist["steps_real_build"])
    assert "--require-hashes" in steps
    assert "--no-bundle" in steps


def test_single_canonical_installer():
    conf = json.loads(_read("shell/src-tauri/tauri.conf.json"))
    assert conf["bundle"]["active"] is False
    from friday.shell.validate import validate_tauri_config
    # bundle.resources already carries the sidecar (Tauri
    # stream), so re-activating is not shell-only...
    conf["bundle"]["active"] = True
    problems = validate_tauri_config(conf)
    assert not any("shell-only" in p for p in problems), problems
    # ...but dropping the sidecar resource makes it one.
    conf["bundle"].pop("resources", None)
    problems = validate_tauri_config(conf)
    assert any("shell-only" in p for p in problems), problems


def test_sidecar_entry_handles_shell_and_autostart_argv():
    spec = _read("packaging/jarvis-daemon.spec")
    assert "friday\", \"daemon\", \"__main__.py" in spec
    assert '"playwright"' not in spec.split("excludes=")[1] \
        .split("]")[0]
    # No-arg (shell spawn) defaults to run; explicit run too.
    src = _read("friday/daemon/__main__.py")
    assert 'nargs="?"' in src
    assert 'default="run"' in src


def test_dead_chrome_script_and_stale_packaging_docs_gone():
    assert not (ROOT / "scripts/test_open_chrome.ps1").exists()
    readme = _read("packaging/README.md")
    for stale in ("friday-backend", "friday_backend.spec",
                  "Zip `dist/"):
        assert stale not in readme, stale
    assert "ONE canonical installer" in readme
    assert "--for-distribution" in readme
    signing = _read("docs/release-signing.md")
    assert "OWNER/REPO" not in signing
    assert "--no-bundle" in signing
