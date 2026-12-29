"""Pytest configuration for FRIDAY tests.

CRITICAL SAFETY: forces FRIDAY_DRY_RUN=1 for the ENTIRE test session BEFORE
any test or module import runs. This guarantees that tests which exercise the
operator/executor end-to-end (e.g. operator.run("Open notepad")) can NEVER
launch a real application, browser, or perform real keyboard/mouse actions.

Root cause this fixes: tests like test_trace_records_steps called
operator.run("Open notepad") without mocking SystemActions, so the executor's
OPEN_APPLICATION path ran `subprocess.Popen("notepad", shell=True)` →
`cmd /c "notepad"` → a real Notepad window opened on the developer's machine
every test run. Dry-run blocks all real external actions.
"""

import os

# Set BEFORE any friday module is imported so module-level reads see it.
os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_REQUIRE_REAL_CHROME", "0")
os.environ.setdefault("AUTO_LAUNCH_CHROME", "0")
# Hermetic auth: never load the developer/project .env into tests.
# A launcher test calling main() otherwise leaks REMOTE_API_KEY into
# later TestClient tests and turns expected 200/403 into 401.
os.environ.setdefault(
    "JARVIS_ENV_FILE", "/nonexistent/jarvis-test.env")


import pytest


@pytest.fixture(autouse=True)
def _enforce_dry_run(monkeypatch):
    """Belt-and-suspenders: ensure dry-run stays on for every test."""
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    yield


@pytest.fixture(autouse=True)
def _no_inherited_profile_pin(monkeypatch):
    """No test starts with a JARVIS_PROFILE_DIR pin.

    The pin is production launch config (daemon
    --profile-dir): it beats JARVIS_PROFILES_ROOT, and with
    dry-run it redirects PanelState to a temp store. Code
    under test sets it directly in os.environ (daemon CLI),
    where monkeypatch in that test cannot undo it, so one
    test leaked it into every later test in the session
    (suite26 prod_e2e_a failures). Tests that exercise the
    pin set it themselves inside the test; monkeypatch
    teardown here also removes a pin written directly to
    os.environ during the test. Subprocess harnesses strip
    it from child envs as well, since module-scoped
    fixtures are built before this function-scoped one.
    """
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("FRIDAY_PROFILE_DIR", raising=False)
    yield


@pytest.fixture(autouse=True)
def _restore_auth_env():
    """Undo auth-env leaks from launcher/.env code under test."""
    before = os.environ.get("REMOTE_API_KEY")
    yield
    if before is None:
        os.environ.pop("REMOTE_API_KEY", None)
    else:
        os.environ["REMOTE_API_KEY"] = before
