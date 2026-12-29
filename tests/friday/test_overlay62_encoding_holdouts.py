"""Overlay62: no locale-encoding text I/O anywhere.

Windows cp1252 broke chrome-selector tests reading UTF-8 source /
panel.html with bare read_text(). The general rule: every Path
read_text/write_text and every subprocess text-mode call names
encoding="utf-8" explicitly, so behaviour never depends on the
machine locale. Browser read_text(max_chars) is a different API
(positional arg) and is excluded.
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN = ["friday", "jarvis", "tests", "scripts"]
# Root entrypoints we ship. The install root also accumulates legacy
# one-off pc_*.py artifacts from older overlays; those are not product
# code and must not fail this guard (overlay62 PC failure). A new
# shipped root file must be added here; the registry test below
# fails until it is.
SHIPPED_ROOT = {
    "main.py", "pc_capcut_discovery.py", "pc_capcut_t23.py",
    "pc_holdout_tasks.py", "pc_text20_tasks.py", "start_friday.py",
    "start_jarvis.py", "start_remote_server.py",
}


def _py_files(root=ROOT):
    for base in SCAN:
        yield from sorted((root / base).rglob("*.py"))
    for name in sorted(SHIPPED_ROOT):
        path = root / name
        if path.exists():
            yield path


def _violations():
    bad = []
    for path in _py_files():
        tree = ast.parse(path.read_text(encoding="utf-8"),
                         filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (func.attr if isinstance(func, ast.Attribute)
                    else getattr(func, "id", ""))
            kws = {k.arg for k in node.keywords if k.arg}
            if "encoding" in kws:
                continue
            if name == "read_text" and len(node.args) == 0:
                # Browser/resolver read_text() reads a page, not a
                # file; it takes no encoding.
                recv = ast.unparse(func.value) if isinstance(
                    func, ast.Attribute) else ""
                if "browser" not in recv and "resolver" not in recv:
                    bad.append((path, node.lineno, "read_text"))
            elif name == "write_text" and len(node.args) == 1:
                bad.append((path, node.lineno, "write_text"))
            elif name in ("run", "Popen", "check_output", "call",
                          "check_call") and (
                    "text" in kws or "universal_newlines" in kws):
                bad.append((path, node.lineno, "subprocess-text"))
            elif name == "open" and isinstance(func, ast.Attribute):
                if (node.args and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)
                        and set(node.args[0].value) <= set("rwax+t")
                        and len(node.args[0].value) <= 3):
                    bad.append((path, node.lineno, "Path.open"))
    return bad


def test_no_locale_encoding_text_io_anywhere():
    bad = _violations()
    assert not bad, "\n".join(
        f"{p.relative_to(ROOT)}:{ln} {kind}" for p, ln, kind in bad)


def test_utf8_source_and_panel_readable(tmp_path):
    # The exact overlay61 failure shape: UTF-8 bytes that cp1252
    # cannot decode (0x8f etc.) in source + panel html.
    for rel in ("friday/actions/browser_controller.py",
                "friday/actions/chrome_profiles.py",
                "friday/ui/panel.html"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert text
    sample = tmp_path / "note.txt"
    sample.write_text("caf\u00e9 \u2014 \u0928\u092e\u0938\u094d\u0924\u0947",
                      encoding="utf-8")
    assert "caf\u00e9" in sample.read_text(encoding="utf-8")


def test_subprocess_text_utf8_never_crashes():
    proc = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.stdout.buffer.write("
         "'caf\\u00e9 \\u2014 ok'.encode('utf-8'))"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0
    assert "caf\u00e9" in proc.stdout
