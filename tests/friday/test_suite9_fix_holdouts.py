"""Suite9 fix holdouts.

- Disk excess tolerance is a real-volume accounting quirk, not a
  licence to fudge small/exact figures.
- A browser loop thread that is alive but slow to start (heavy
  load) is waited for, not reported "not started".
- Hidden cursor tick does not re-redact the same label per tick.
"""
import asyncio
import threading
import time

import pytest

from friday.human.file_ops import FileOpsError, disk_space


def _home(tmp_path):
    (tmp_path / "Documents").mkdir()
    return tmp_path


def test_disk_real_scale_small_excess_clamped(tmp_path):
    home = _home(tmp_path)
    total = 150_000_000_000
    out = disk_space(
        "Documents", home=home,
        usage=lambda p: (total, 60_100_000_000, 90_000_000_000))
    assert out["used"] + out["free"] + out["reserved"] == total
    assert out["reserved"] == 0
    assert out["free"] == 90_000_000_000


def test_disk_small_scale_excess_refused(tmp_path):
    home = _home(tmp_path)
    for usage in [(1000, 600, 600), (1000, 999, 2),
                  (100000, 40050, 60000)]:
        with pytest.raises(FileOpsError):
            disk_space("Documents", home=home,
                       usage=lambda p, u=usage: u)


def test_disk_real_scale_gross_excess_refused(tmp_path):
    home = _home(tmp_path)
    total = 150_000_000_000
    with pytest.raises(FileOpsError):
        disk_space(
            "Documents", home=home,
            usage=lambda p: (total, 100_000_000_000,
                             100_000_000_000))


def test_submit_waits_for_slow_starting_loop_thread():
    from friday.actions.browser_controller import BrowserController

    c = BrowserController()

    def delayed():
        time.sleep(0.3)
        c._run_loop()

    c._thread = threading.Thread(target=delayed, daemon=True)
    c._thread.start()
    try:
        async def answer():
            return 42

        assert c._submit(answer()) == 42
    finally:
        c.stop()


def test_submit_dead_thread_still_not_started():
    from friday.actions.browser_controller import BrowserController

    c = BrowserController()
    c._thread = threading.Thread(target=lambda: None, daemon=True)
    c._thread.start()
    c._thread.join(timeout=5)

    async def answer():
        return 42

    with pytest.raises(RuntimeError, match="not started"):
        c._submit(answer())


def test_hidden_tick_redacts_label_once(monkeypatch):
    import friday.overlay.cursor as cursor_mod
    from friday.overlay.cursor import VirtualCursor
    from friday.overlay.geometry import Rect

    calls = []
    real = cursor_mod.safe_text

    def counting(text, limit=90):
        calls.append(text)
        return real(text, limit=limit)

    c = VirtualCursor()
    c.intent("t", "click", Rect(900, 500, 120, 40),
             label="Clicking OK")
    c.hide()
    monkeypatch.setattr(cursor_mod, "safe_text", counting)
    first = c.tick()
    for _ in range(100):
        assert c.tick() == first
    assert len(calls) <= 1


def test_disk_threshold_reconciled_boundary(tmp_path):
    # Merge reconciliation (run15 vs suite9): tolerance is
    # proportional (<=0.5%) on any realistic volume >=1MiB --
    # real small volumes (100MB partition/ramdisk) clamp like
    # 150GB ones; below 1MiB figures are exact, any excess
    # refused.  Gross excess refused at every scale.
    home = _home(tmp_path)
    out = disk_space(
        "Documents", home=home,
        usage=lambda p: (100_000_000, 40_050_000, 60_000_000))
    assert out["used"] + out["free"] + out["reserved"] == 100_000_000
    mib = 1 << 20
    out = disk_space(
        "Documents", home=home,
        usage=lambda p: (mib, mib // 2 + 100, mib // 2))
    assert out["used"] + out["free"] + out["reserved"] == mib
    for usage in [(mib - 1, (mib - 1) // 2 + 2, (mib - 1) // 2),
                  (100_000_000, 60_000_000, 60_000_000)]:
        with pytest.raises(FileOpsError):
            disk_space("Documents", home=home,
                       usage=lambda p, u=usage: u)
