"""Run39 shard3 hang-bound holdouts.

Executes the SHIPPED tests/conftest.py in a real pytest subprocess
(copied verbatim into a temp tree) and checks final output: a hanging
test fails by name well inside the workflow's --timeout=600, a native-
style wait leaves a faulthandler stack in the log, and disabling via
env really disables. No assertion is weakened anywhere.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

CONFTEST = Path(__file__).resolve().parents[1] / "conftest.py"


def _run(tmp_path, body, env_extra, timeout=60):
    shutil.copy(CONFTEST, tmp_path / "conftest.py")
    (tmp_path / "test_probe.py").write_text(body, encoding="utf-8")
    env = dict(os.environ)
    env.pop("JARVIS_TEST_TIMEOUT_SECONDS", None)
    env.pop("JARVIS_TEST_WATCHDOG_SECONDS", None)
    env.update(env_extra)
    start = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "--timeout=600", "test_probe.py"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        timeout=timeout,
    )
    return proc, time.monotonic() - start


def test_hanging_test_fails_by_name_inside_cli_timeout(tmp_path):
    proc, elapsed = _run(
        tmp_path,
        "import time\n\ndef test_hangs():\n    time.sleep(30)\n",
        {"JARVIS_TEST_TIMEOUT_SECONDS": "1",
         "JARVIS_TEST_WATCHDOG_SECONDS": "0"},
    )
    assert proc.returncode != 0
    assert "test_hangs" in proc.stdout
    assert "Timeout" in proc.stdout
    assert elapsed < 20


def test_watchdog_dumps_stack_for_blocked_test(tmp_path):
    dump = tmp_path / "watchdog.log"
    proc, elapsed = _run(
        tmp_path,
        "import time\n\ndef test_blocked():\n    time.sleep(3)\n",
        {"JARVIS_TEST_TIMEOUT_SECONDS": "0",
         "JARVIS_TEST_WATCHDOG_SECONDS": "1",
         "JARVIS_TEST_WATCHDOG_FILE": str(dump)},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # pytest fd-capture swallows stderr dumps; the stack must land in
    # the real file (shard-files.txt artifact in CI) instead.
    text = dump.read_text(encoding="utf-8")
    assert "Timeout (0:00:01)" in text
    assert "test_blocked" in text
    assert elapsed < 20


def test_zero_env_disables_timeout_cap(tmp_path):
    proc, elapsed = _run(
        tmp_path,
        "import time\n\ndef test_slow_but_fine():\n    time.sleep(2)\n",
        {"JARVIS_TEST_TIMEOUT_SECONDS": "0",
         "JARVIS_TEST_WATCHDOG_SECONDS": "0"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "1 passed" in proc.stdout
    assert elapsed < 20


def test_explicit_timeout_marker_is_never_overridden(tmp_path):
    proc, elapsed = _run(
        tmp_path,
        "import time\nimport pytest\n\n"
        "@pytest.mark.timeout(30)\n"
        "def test_own_budget():\n    time.sleep(2)\n",
        {"JARVIS_TEST_TIMEOUT_SECONDS": "1",
         "JARVIS_TEST_WATCHDOG_SECONDS": "0"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "1 passed" in proc.stdout
    assert elapsed < 20
