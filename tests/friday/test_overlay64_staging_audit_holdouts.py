"""Overlay64: generated staging files must compile, no dup kwargs.

Overlay63's installer reached the PC with a duplicate
``encoding=`` keyword (SyntaxError at import) because the staging
generator appended encoding kwargs blindly and nothing compiled the
generated installer/runner/templates before transfer.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "overlay_staging_audit", ROOT / "scripts" / "overlay_staging_audit.py")
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)


def test_duplicate_encoding_kwarg_caught():
    src = ("import subprocess\n"
           "subprocess.run([], text=True, encoding='utf-8', "
           "errors='replace', encoding='utf-8', errors='replace')\n")
    errors = audit.audit_source("installer.py", src)
    assert any("encoding" in e for e in errors), errors
    assert any("errors" in e for e in errors), errors


def test_duplicate_any_kwarg_caught_not_just_encoding():
    for kw in ("timeout", "cwd", "capture_output", "shell"):
        src = f"run([], {kw}=1, {kw}=2)\n"
        assert audit.audit_source("x.py", src), kw


def test_clean_source_and_prose_pass():
    assert audit.audit_source(
        "x.py", "import subprocess\n"
        "subprocess.run([], text=True, encoding='utf-8', "
        "errors='replace')\n") == []
    # Prose mentioning a duplicate call is not a template.
    assert audit.audit_source(
        "x.py", 'msg = "never write f(encoding=1, encoding=2)"\n') == []
    # **kwargs unpacking beside named kwargs is legal.
    assert audit.audit_source(
        "x.py", "f(encoding='utf-8', **opts)\n") == []


def test_embedded_template_duplicate_caught():
    make = ('runner = """import subprocess\n'
            "subprocess.run([], timeout=1800, timeout=1800)\n"
            '"""\n')
    errors = audit.audit_source("make_overlay.py", make)
    assert any("template" in e and "timeout" in e for e in errors), errors
    clean = ('runner = """import subprocess\n'
             "subprocess.run([], timeout=1800, encoding='utf-8')\n"
             '"""\n')
    assert audit.audit_source("make_overlay.py", clean) == []


def test_syntax_error_caught():
    assert audit.audit_source("x.py", "def broken(:\n")


def test_every_shipped_python_file_compiles_no_dup_kwargs():
    # Same shipped scope as the encoding guard: product dirs plus
    # tracked root entrypoints, never legacy install-root artifacts.
    shipped_root = {
        "main.py", "pc_capcut_discovery.py", "pc_capcut_t23.py",
        "pc_holdout_tasks.py", "pc_text20_tasks.py", "start_friday.py",
        "start_jarvis.py", "start_remote_server.py",
    }
    paths = []
    for base in ("friday", "jarvis", "tests", "scripts"):
        paths.extend(sorted((ROOT / base).rglob("*.py")))
    paths.extend(ROOT / name for name in sorted(shipped_root)
                 if (ROOT / name).exists())
    assert len(paths) > 300
    # audit_files refuses >1000 paths rather than truncating;
    # the shipped tree outgrew that cap, so audit every file
    # in cap-sized chunks instead of weakening the refusal.
    errors = []
    for i in range(0, len(paths), 1000):
        errors.extend(audit.audit_files(
            paths[i:i + 1000], templates=False))
    assert not errors, "\n".join(errors[:20])
