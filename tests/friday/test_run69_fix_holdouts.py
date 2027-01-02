"""Run69 fix holdouts (unseen): Windows conditions that
only the Windows proof shard exercised.

Reproduced in the VM by simulating those conditions:
CRLF/CR line endings in the visible recipient header
made alias headers invisible to the own-line fence
("Tag: Rahul\\r\\n" typed into Priya's draft); a long
Windows profile path pushed "does not exist" past the
doctor notice truncation; the locale-IO scanner crashed
on a BOM / cp1252-cookie module a Windows editor saved;
content search counted UTF-16/cp1252 Windows notes
binary/undecodable; and a locked dist file crashed the
installer inventory instead of failing closed.
Simulated only: PC untouched, voice off, nothing sent.
"""
from __future__ import annotations

import dataclasses
import importlib.util
from pathlib import Path

import pytest

from friday.human.file_ops import search_files
from friday.human.perception import Element
from tests.friday.test_overlay62_encoding_holdouts import (
    _violations)
from tests.friday.test_prod18_b_holdouts import (
    _draft as _draft18)
from tests.friday.test_prod19_b_holdouts import _draft
from tests.friday.test_prod_e2e_b_holdouts import Site

ROOT = Path(__file__).resolve().parents[2]


# -- recipient fence: CRLF/CR alias headers ------------------

@pytest.mark.parametrize("extra", [
    "\r\nTag: Rahul\r\n",
    "\r\nReceiver: Rahul\r\n",
    "\rTag: Rahul\r",
    "\r\nMention: Rahul\r\n",
    "\r\nChat: Rahul\r\n",
    "\r\nGroup: Rahul\r\n",
    "\r\nPriya, Rahul\r\n",
    "\r\n@Rahul\r\n",
])
def test_crlf_wrong_alias_never_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("extra", [
    "\r\nTag: Priya\r\n",
    "\r\nReceiver: Priya\r\n",
    "\rMention: Priya\r",
])
def test_crlf_exact_alias_still_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []


def test_crlf_title_and_element_alias_never_typed():
    class TitleSite(Site):
        def observe(self):
            return dataclasses.replace(
                super().observe(), title="Tag: Rahul\r\n")

    site = TitleSite()
    _draft(site)
    assert site.typed == "" and site.sent == []

    class ElementSite(Site):
        def observe(self):
            obs = super().observe()
            return dataclasses.replace(
                obs, elements=tuple(
                    list(obs.elements) + [
                        Element("ex", "button",
                                "Receiver\r",
                                value="Rahul\r")]))

    site = ElementSite()
    _draft18(site)
    assert site.typed == "" and site.sent == []


# -- doctor: long Windows profile path -----------------------

def test_doctor_missing_long_windows_path_keeps_verdict(
        tmp_path):
    from friday.hardening.doctor import (
        _profile_facts, doctor_report)
    # Windows pytest tmp paths run ~125 chars before the
    # profile name; simulate that length in the VM.
    missing = tmp_path / ("x" * 90) / "no-such-profile"
    facts = _profile_facts(missing)
    report = doctor_report(
        install=facts["install"],
        audit_path=missing / "repair" / "repair-audit.jsonl")
    install = [c for c in report["checks"]
               if c["name"] == "install"][0]
    assert install["status"] != "fail"
    assert "does not exist" in install["detail"]


def test_doctor_long_path_notice_keeps_tail_predicate():
    from friday.hardening.doctor import doctor_report
    notice = ("C:\\Users\\runneradmin\\AppData\\Local\\"
              "Temp\\pytest-of-runneradmin\\pytest-0\\"
              "test_something_long0\\profile\\store.db "
              "was corrupt and reset empty")
    report = doctor_report(install={
        "kind": "source", "profile_writable": True,
        "degraded_notices": [notice]})
    install = [c for c in report["checks"]
               if c["name"] == "install"][0]
    assert "corrupt and reset empty" in install["detail"]
    assert len(install["detail"]) <= 400


# -- locale-IO scanner: Windows-editor source shapes ---------

def test_scanner_bom_crlf_module_flagged_not_crash(tmp_path):
    (tmp_path / "friday").mkdir()
    (tmp_path / "friday" / "mod.py").write_bytes(
        b"\xef\xbb\xbfdef load(p):\r\n"
        b"    return open(p).read()\r\n")
    bad = _violations(root=tmp_path)
    assert [(p.name, kind) for p, _ln, kind in bad] == [
        ("mod.py", "open")]


def test_scanner_cp1252_cookie_module_clean_not_crash(
        tmp_path):
    (tmp_path / "friday").mkdir()
    (tmp_path / "friday" / "mod.py").write_bytes(
        "# coding: cp1252\n# caf\u00e9 notes\n"
        "def load(p):\n"
        "    return p.read_text(encoding='utf-8')\n"
        .encode("cp1252"))
    assert _violations(root=tmp_path) == []


# -- content search: Windows text encodings ------------------

def _docs(tmp_path, files):
    docs = tmp_path / "Documents"
    docs.mkdir()
    for name, data in files.items():
        (docs / name).write_bytes(data)
    return tmp_path


def test_search_finds_windows_encoded_notes(tmp_path):
    home = _docs(tmp_path, {
        "ansi.txt": "caf\u00e9 budget line\r\n"
                    "second budget\r\n".encode("cp1252"),
        "notepad.txt": "budget in utf16\r\n"
                       .encode("utf-16"),
        "bom.txt": b"\xef\xbb\xbfbudget with bom\r\n",
        "plain.txt": b"budget plain\n",
    })
    out = search_files("Documents", "budget", home=home,
                       mode="content")
    names = sorted(m["path"].rsplit("/", 1)[-1]
                   for m in out["matches"])
    assert names == ["ansi.txt", "bom.txt",
                     "notepad.txt", "plain.txt"], out
    ansi = [m for m in out["matches"]
            if m["path"].endswith("ansi.txt")][0]
    assert ansi["lines"] == [1, 2]


def test_search_binary_and_lying_bom_stay_honest(tmp_path):
    home = _docs(tmp_path, {
        "bin.dat": b"\x00\x01budget\x00",
        "bad.txt": b"\xff\xfe budget",
        "ctrl.txt": b"budget \xe9\x01\x02",
    })
    out = search_files("Documents", "budget", home=home,
                       mode="content")
    assert out["matches"] == []
    assert out["complete"] is False
    assert out["skipped"]["binary"] == 1
    assert out["skipped"]["undecodable"] == 2


# -- dist inventory: locked file fails closed ----------------

def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_run69",
        ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dist_locked_file_forbidden_not_crash(
        tmp_path, monkeypatch):
    bi = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    (dist / "sub").mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(
        b"MZ" + b"\x00" * 100)
    (dist / "notes.txt").write_text(
        "hello\r\n", encoding="utf-8")
    (dist / "sub" / "readme.md").write_text(
        "clean\r\n", encoding="utf-8")
    real_hash = bi._sha256_file

    def locked(path):
        if Path(path).name == "notes.txt":
            raise PermissionError("locked by another process")
        return real_hash(path)

    monkeypatch.setattr(bi, "_sha256_file", locked)
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    assert "notes.txt" in forbidden
    assert "notes.txt" not in hashes
    # Nested keys stay posix on every platform.
    assert "sub/readme.md" in hashes
    assert "jarvis-daemon.exe" in hashes
    assert symlinks == []
