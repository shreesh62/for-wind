"""Run15 holdouts: disk excess tolerance scale + encoding."""
import subprocess
import sys

import pytest

from friday.human.file_ops import FileOpsError, disk_space


def _home(tmp_path):
    (tmp_path / "Documents").mkdir()
    return tmp_path


@pytest.mark.parametrize("usage", [
    (1000, 600, 600), (1000, 999, 2), (1000, 1000, 1),
    (1048575, 600000, 600000),  # below realistic volume
    (100000000, 60000000, 60000000),  # gross excess
    (100000000, 50500001, 50000000),  # just over 0.5%
])
def test_disk_inconsistent_excess_refused(tmp_path, usage):
    with pytest.raises(FileOpsError):
        disk_space("Documents", home=_home(tmp_path),
                   usage=lambda p: usage)


def test_disk_realistic_small_excess_clamped(tmp_path):
    out = disk_space(
        "Documents", home=_home(tmp_path),
        usage=lambda p: (100000000, 40050000, 60000000))
    assert out["used"] + out["free"] + out["reserved"] == out["total"]
    assert out["reserved"] == 0 and out["free"] == 60000000


def test_subprocess_utf8_explicit():
    out = subprocess.run(
        [sys.executable, "-c", "print('caf\\u00e9')"],
        capture_output=True, text=True, encoding="utf-8",
        timeout=60)
    assert out.returncode == 0 and "caf" in out.stdout
