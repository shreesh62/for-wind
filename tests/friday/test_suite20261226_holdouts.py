"""Suite 2026-12-26 HEAD holdouts.

1. Redactor conjunction / security-scan nouns are prose,
   not secret values; credential-shaped tails still fire.
2. Windows substrate trial cannot false-green: on win32
   imports + desktop snapshot are required, and the
   workflow step is not continue-on-error.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_redactor_conjunction_and_scan_nouns_benign():
    from friday.secrets_text import contains_secret, redact
    for text in (
            "seeded secret + vuln lockfile caught",
            "password and paste it in chrome",
            "otp aur pin dono chahiye",
            "secret and vuln report"):
        assert redact(text) == text, text
        assert not contains_secret(text), text


def test_redactor_credential_shapes_still_mask():
    from friday.secrets_text import contains_secret, redact
    for text in (
            "password+hunter2fake",
            "password + hunter2fake",
            "my secret is hunter2",
            "secret: hunter2"):
        assert "hunter2" not in redact(text), text
        assert contains_secret(text), text
    # Conjunction before a credential-shaped token still
    # fires contains_secret (never silently benign).
    assert contains_secret("password and hunter2fake")


def _substrate_module():
    spec = importlib.util.spec_from_file_location(
        "windows_substrate_trial",
        ROOT / "scripts" / "windows_substrate_trial.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_substrate_assess_windows_requires_real_substrate():
    assess = _substrate_module().assess
    base = {"plan_ok": True, "verdict_ok": True,
            "substrate": {
                "uiautomation": {"imported": True},
                "pywinauto": {"imported": True}},
            "desktop_children": 3}
    assert assess(dict(base), "win32")
    broken = dict(base, substrate={
        "uiautomation": {"imported": False},
        "pywinauto": {"imported": True}})
    assert not assess(broken, "win32")
    assert broken["substrate_status"] == "windows_failed"
    assert not assess(
        dict(base, desktop_error="OSError"), "win32")
    assert not assess(dict(base, verdict_ok=False), "win32")
    off = dict(base)
    # exec-substrate-20261226: off Windows is never a green
    # substrate trial, whatever the contract checks claim.
    assert not assess(off, "linux")
    assert off["substrate_status"] == "not_windows"
    assert off["cli_status"] == "not_windows"


def test_workflow_substrate_step_not_continue_on_error():
    text = (ROOT / ".github" / "workflows"
            / "windows-proof.yml").read_text(encoding="utf-8")
    step = text.split(
        "Substrate trial behind executor_core", 1)[1]
    step = step.split("- name:", 1)[0]
    assert "continue-on-error" not in step
    assert "exit $code" in step
