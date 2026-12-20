from pathlib import Path


def test_panel_download_and_local_probe_do_not_block_event_loop():
    src = Path("friday/api/routes/panel.py").read_text(encoding="utf-8")
    assert "results = await run_in_threadpool(_download_all)" in src
    assert 'self.local_models = {"status": "probing"}' in src
    assert "jarvis-local-model-probe" in src
    assert 'if any(r["status"] in ("installed", "already_present")' in src


def test_live_profile_script_has_no_owner_hardcoding():
    src = Path("scripts/live_your_profile.py").read_text(encoding="utf-8")
    assert "Shreesh" not in src
    assert "C:\\\\Users" not in src
    assert "Profile 1" not in src
    assert "discover_profiles" in src


def test_voice_autostart_env_disable_for_maintenance():
    src = Path("friday/api/routes/panel.py").read_text(encoding="utf-8")
    assert "JARVIS_DISABLE_VOICE_AUTOSTART" in src
    assert '"status": "env_disabled"' in src
