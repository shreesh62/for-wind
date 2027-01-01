"""Suite58 fix A holdouts: matrix truth, duplicate set
literals, locale text I/O.

Defects pinned (present at base aa234bdc): the module
matrix docs/tests still carried 328/313/15/0 after
friday.voice.tinyasr landed (tree: 329/314/15/0); the
prod21-d ring in _SENSITIVE_HEADER_TOKENS re-listed
spo2/vaccination/udyam/voiceprint/signature, which were
already in the set, so the literal had duplicates while
membership was unchanged; the same re-listing class sat
in secrets_text identity frozensets (chassis, flat,
vehicle) and the installer's forbidden-top-dirs set
(.oci); and test_prod21_a's subprocess used text=True
with locale encoding.

General rules: counts are derived from the tree/guard,
never copied; no set literal (or set/frozenset of a
literal tuple/list) in production or scripts repeats a
constant; deduped tokens stay members and keep their
judgement; subprocess text mode names its encoding.
"""
from __future__ import annotations

import ast
import collections
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _guard():
    spec = importlib.util.spec_from_file_location(
        "wiring_guard58",
        ROOT / "tests/friday/test_nonvoice_wiring_guard.py")
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    return guard


def test_matrix_derived_from_tree_and_docs_agree():
    guard = _guard()
    mods = guard._modules()
    prod = {m for m in mods
            if m.startswith(("friday", "jarvis"))}
    reach = guard._reachable(mods, [
        "main", "start_jarvis", "friday.api.server",
        "jarvis.api.server", "friday.daemon.__main__"])
    cli = guard._reachable(mods, [
        "friday.benchmarks.__main__", "friday.benchmarks.speed",
        "friday.hardening.doctor", "friday.overlay.harness",
        "friday.motor.harness", "scripts.build_installer"])
    total = len(prod)
    reachable = len(reach & prod)
    # The module that moved the count is real and wired.
    assert "friday.voice.tinyasr" in prod
    assert "friday.voice.tinyasr" in reach
    assert (cli - reach) & prod == guard.CLI_ONLY
    assert prod - reach - (cli - reach) == set()
    assert total == reachable + len(guard.CLI_ONLY)
    for doc in ("docs/legacy-quarantine.md",
                "docs/spec-compliance.md"):
        flat = " ".join(
            (ROOT / doc).read_text(
                encoding="utf-8").split())
        assert f"{total} modules" in flat or \
            f"{total} production modules" in flat, doc
        assert f"{reachable} reachable" in flat, doc
        assert f"{len(guard.CLI_ONLY)} explicit" in flat, doc
    # Whisper removal also moved the onboarding manifest
    # size; the download count in docs is derived too.
    models = (ROOT / "friday/onboarding/models.py").read_text(
        encoding="utf-8")
    downloads = len(re.findall(r"_spec\(id=", models))
    notice = " ".join((ROOT / "NOTICE.md").read_text(
        encoding="utf-8").split())
    assert f"All {downloads} onboarding" in notice
    spec_doc = " ".join((ROOT / "docs/spec-compliance.md")
                         .read_text(encoding="utf-8").split())
    assert f"all {downloads} onboarding" in spec_doc


def test_no_duplicate_set_literals_production_or_scripts():
    offenders = []
    for base in ("friday", "jarvis", "scripts"):
        for path in sorted((ROOT / base).rglob("*.py")):
            tree = ast.parse(path.read_text(
                encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                elts = None
                if isinstance(node, ast.Set):
                    elts = node.elts
                elif isinstance(node, ast.Call) and getattr(
                        node.func, "id", "") in (
                        "set", "frozenset") and node.args \
                        and isinstance(node.args[0],
                                       (ast.Tuple, ast.List)):
                    elts = node.args[0].elts
                if elts is None:
                    continue
                vals = [e.value for e in elts
                        if isinstance(e, ast.Constant)]
                for val, count in collections.Counter(
                        map(repr, vals)).items():
                    if count > 1:
                        offenders.append(
                            f"{path.relative_to(ROOT)}:"
                            f"{node.lineno} {val}")
    assert offenders == [], offenders


def test_deduped_sensitive_tokens_still_judged():
    from friday.safety.web_fetch import (
        _SENSITIVE_HEADER_TOKENS, _is_sensitive_header)
    for token in ("spo2", "vaccination", "udyam",
                  "voiceprint", "signature"):
        assert token in _SENSITIVE_HEADER_TOKENS, token
    for header in ("X-Spo2", "XSpo2", "X-Vaccination",
                   "XVaccination", "X-Udyam", "XUdyam",
                   "X-Voiceprint", "XVoiceprint",
                   "X-Signature", "XSignature"):
        assert _is_sensitive_header(header), header
    for header in ("X-Request-Id", "User-Agent",
                   "X-Client-Version", "X-Form-Id"):
        assert not _is_sensitive_header(header), header


def test_deduped_identity_and_installer_members_kept():
    from friday import secrets_text
    assert "chassis" in secrets_text._IDENTITY_BARE
    assert "chassis" in secrets_text._IDENTITY_NOUNS
    assert {"flat", "vehicle", "survey", "plot", "mac",
            "device"} <= secrets_text._IDENTITY_NUMBER_STEMS
    spec = importlib.util.spec_from_file_location(
        "build_installer58",
        ROOT / "scripts/build_installer.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    assert ".oci" in installer._FORBIDDEN_SHIPPED_TOP_DIRS
    assert installer._forbidden_shipped((".oci", "config"))
    assert installer._forbidden_shipped(("oci.txt",))


def test_prod21_subprocess_text_names_encoding():
    path = ROOT / "tests/friday/test_prod21_a_holdouts.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = getattr(func, "attr", getattr(func, "id", ""))
        if name not in ("Popen", "run", "check_output",
                        "call", "check_call"):
            continue
        kws = {kw.arg: kw.value for kw in node.keywords}
        text = kws.get("text", kws.get("universal_newlines"))
        if text is None or (isinstance(text, ast.Constant)
                            and text.value is not True):
            continue
        checked += 1
        encoding = kws.get("encoding")
        assert encoding is not None and not (
            isinstance(encoding, ast.Constant)
            and encoding.value is None), node.lineno
    assert checked >= 1
