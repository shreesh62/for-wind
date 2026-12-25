"""Canonical install: pins, constraints, no CUDA, licence gate."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _pins(rel):
    out = {}
    for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "==" in line:
            name, rest = line.split("==", 1)
            out[name.lower()] = rest.split(";")[0].split("#")[0].strip()
    return out


def test_no_unpinned_ranges_in_canonical_files():
    for rel in ("requirements.txt", "requirements-windows.txt",
                "requirements-dev.txt", "requirements-abilities.txt",
                "constraints.txt"):
        # An emptied file has no ranges either; require pins.
        assert _pins(rel), rel
        for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                assert ">=" not in s and "~=" not in s, (rel, s)


def test_no_cuda_torch_legacy_stack():
    for rel in ("requirements.txt", "requirements-312.txt",
                "requirements-windows.txt", "constraints.txt"):
        text = (ROOT / rel).read_text(encoding="utf-8").lower()
        for bad in ("torch", "cuda", "faiss", "sentence-transformers",
                    "opencv", "groq"):
            assert bad not in text, (rel, bad)


def test_dev_is_test_only_and_312_is_alias():
    dev = _pins("requirements-dev.txt")
    core = _pins("requirements.txt")
    assert dev and core
    assert not (set(dev) & set(core))
    assert "-r requirements.txt" in \
        (ROOT / "requirements-312.txt").read_text(encoding="utf-8")


def test_constraints_cover_core_pins():
    core = {**_pins("requirements.txt"),
            **_pins("requirements-windows.txt")}
    cons = _pins("constraints.txt")
    assert core and cons
    for name, ver in core.items():
        assert cons.get(name) == ver, name


def test_abilities_cannot_break_core_pins():
    abilities = _pins("requirements-abilities.txt")
    core = _pins("requirements.txt")
    assert abilities and core
    # The overlap this guard exists for must actually exist,
    # or the loop below checks nothing.
    assert set(abilities) & set(core)
    for name in set(abilities) & set(core):
        assert abilities[name] == core[name], name
    assert "constraints.txt" in \
        (ROOT / "requirements-abilities.txt").read_text(encoding="utf-8")


def test_docs_canonical_command_and_first_run_order():
    qs = (ROOT / "docs/QUICKSTART.md").read_text(encoding="utf-8")
    cmd = ("pip install -c constraints.txt -r requirements.txt "
           "-r requirements-windows.txt")
    assert cmd in qs
    assert qs.index("first_run.py") < qs.index("python start_jarvis.py")
    assert "playwright install" not in \
        (ROOT / "scripts/setup_dev_env.ps1").read_text(encoding="utf-8")
    assert "-r requirements-dev.txt" in \
        (ROOT / "scripts/setup_dev_env.ps1").read_text(encoding="utf-8")


def test_installer_licence_placeholder_gate():
    from scripts.build_installer import dry_run
    manifest = dry_run()
    failed = [c["check"] for c in manifest["checks"] if not c["ok"]]
    licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
    if "PLACEHOLDER" in licence:
        assert failed == ["licence-not-placeholder"], failed
        assert manifest["ok"] is False
    else:
        assert "licence-not-placeholder" not in failed
