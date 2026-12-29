"""Windows run1 root-cause holdouts.

1. daemon.log handler released on daemon stop / panel
   close (WinError 32 temp cleanup).
2. tzdata pinned for Windows in requirements+constraints
   (zoneinfo Asia/Kolkata collection error).
3. No friday.backend.contracts CapabilityContract break:
   candidate kernel contracts import cleanly and no test
   imports the retired backend module.
"""
import logging
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_close_daemon_logging_releases_handler(tmp_path):
    from friday.daemon.logs import (
        close_daemon_logging, setup_daemon_logging)
    logger = setup_daemon_logging(tmp_path / "logs")
    logger.info("probe")
    handlers = [h for h in logger.handlers
                if getattr(h, "_jarvis_daemon_log", False)]
    assert handlers
    close_daemon_logging()
    assert not [h for h in logger.handlers
                if getattr(h, "_jarvis_daemon_log", False)]
    # Idempotent.
    close_daemon_logging()
    # Log file deletable after close (Windows semantics).
    (tmp_path / "logs" / "daemon.log").unlink()


def test_tzdata_pinned_for_windows():
    for name in ("requirements.txt",
                 "requirements-windows.txt",
                 "constraints.txt"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "tzdata==" in text, name
        assert 'platform_system == "Windows"' in text


def test_zoneinfo_kolkata_resolves():
    from zoneinfo import ZoneInfo
    assert ZoneInfo("Asia/Kolkata") is not None


def test_no_retired_backend_contracts_import():
    for path in (ROOT / "tests").rglob("test_*.py"):
        if path.name == Path(__file__).name:
            continue
        text = path.read_text(
            encoding="utf-8", errors="ignore")
        assert "friday.backend.contracts" not in text, path
        assert "backend.contracts import" not in text, path


def test_kernel_capability_contract_importable():
    import friday.kernel.contracts.capability as cap
    assert cap is not None
