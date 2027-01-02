"""Run72 (proof75, 80,029/16) Windows-shape holdouts.

Most exact ids were already fixed by held prod29/suite65
(locale IO, search binary honesty, routines quarantine).
The rest were Windows-only test-setup shapes: names
Windows cannot create (CON, trailing dot/space, control
characters), python.exe -> pythonw.exe logon swap, CI
python not being a venv, and a shebang shim Windows
cannot exec. Production predicates are asserted
directly so the mechanism stays covered on every host.
"""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _installer():
    spec = importlib.util.spec_from_file_location(
        "bi72", ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("parts", [
    ("CON", "x"), ("PRN", "x"), ("AUX.txt",),
    ("dir.", "x"), ("dir ", "x"), ("notes.txt\r",),
    ("notes.txt\r\n",), ("credentials\r.json",),
    ("notes\t.txt",), ("memory", "x"), (".ssh", "x"),
])
def test_windows_uncreatable_names_forbidden(parts):
    assert _installer()._forbidden_shipped(parts)


def test_real_build_refuses_non_venv_interpreter(
        tmp_path, monkeypatch):
    bi = _installer()
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path))
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    result = bi.real_build()
    assert result["ok"] is False
    assert "not a" in result["detail"]
    assert "venv" in result["detail"]
