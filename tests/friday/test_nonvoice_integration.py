from pathlib import Path


def test_panel_download_and_local_probe_do_not_block_event_loop():
    src = Path("friday/api/routes/panel.py").read_text(encoding="utf-8")
    # Downloads run as a background job (progress/cancel/resume),
    # not one request held open in a threadpool; doctor hashing
    # and Chrome discovery stay in a threadpool. Behaviour is
    # covered in test_panel_downloads_doctor.py.
    assert "panel.downloads.start(" in src
    assert "await run_in_threadpool(\n            panel.doctor_view)" in src
    jobs = Path("friday/onboarding/jobs.py").read_text(
        encoding="utf-8")
    assert 'name="jarvis-model-download", daemon=True' in jobs
    assert 'self.local_models = {"status": "probing"}' in src
    assert "jarvis-local-model-probe" in src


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
