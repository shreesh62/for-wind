"""Suite8 fix holdouts: disk small-excess clamp identity."""
from friday.human.file_ops import FileOpsError, disk_space
import pytest


def _home(tmp_path):
    (tmp_path / "Documents").mkdir()
    return tmp_path


def test_disk_small_excess_clamped_identity(tmp_path):
    home = _home(tmp_path)
    # Real overlayfs-style figures: used+free a hair over total.
    out = disk_space("Documents", home=home,
                     usage=lambda p: (100000000, 40050000, 60000000))
    assert out["free"] == 60000000
    assert out["used"] == 40000000
    assert out["reserved"] == 0
    assert out["used"] + out["free"] + out["reserved"] == out["total"]


def test_disk_gross_excess_still_refused(tmp_path):
    home = _home(tmp_path)
    with pytest.raises(FileOpsError):
        disk_space("Documents", home=home,
                   usage=lambda p: (10000000, 6000000, 6000000))


def test_secret_suspect_ref_handle_no_parser_import():
    import subprocess
    import sys
    code = (
        "import sys;"
        "from friday.human.perception import Element;"
        "e=Element(ref='@w1:e1',role='button',name='Btn1');"
        "assert 'friday.conversation.parser' not in sys.modules, "
        "[m for m in sys.modules if 'parser' in m];"
        "from friday.human.perception import contains_secret_shape;"
        "assert contains_secret_shape('pay shreesh@okhdfc now') is True;"
        "assert contains_secret_shape('@w1:e1') is False"
    )
    out = subprocess.run([sys.executable, "-c", code],
                         capture_output=True, text=True, encoding="utf-8",
                         timeout=60)
    assert out.returncode == 0, out.stderr
