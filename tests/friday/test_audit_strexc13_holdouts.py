"""STREXC13 holdouts: str(exc) must never be the sole diagnostic.

T02 root cause: a bare pywinauto NoPatternInterfaceError() has an
empty str(exc); formatting only ``{exc}`` erased the type and the
failure read as an unnamed empty error.  The shared helper names
the type, redacts secret-looking message content, strips URL
queries/home paths and bounds length.
"""
import ast
import pathlib

from friday.exc_note import exc_note


class NoPatternInterfaceError(Exception):
    pass


def test_bare_exception_produces_named_type():
    assert exc_note(NoPatternInterfaceError()) == \
        "NoPatternInterfaceError (empty message)"
    assert exc_note(TimeoutError()) == "TimeoutError (empty message)"
    assert exc_note(ValueError("   ")) == "ValueError (empty message)"


def test_normal_message_preserved_with_type():
    assert exc_note(ValueError("bad port 99999")) == \
        "ValueError: bad port 99999"
    # whitespace/newlines collapsed, meaning kept
    assert exc_note(RuntimeError("line one\n  line two")) == \
        "RuntimeError: line one line two"


def test_secret_looking_message_redacted():
    note = exc_note(RuntimeError("api_key=sk-1234567890abcdef failed"))
    assert "sk-1234567890abcdef" not in note
    assert note.startswith("RuntimeError: ")
    note = exc_note(RuntimeError("password is hunter2secret"))
    assert "hunter2secret" not in note
    note = exc_note(RuntimeError(
        "Bearer abcdefghijklmnopqrstuvwxyz0123456789 rejected"))
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in note


def test_url_query_and_home_path_masked():
    note = exc_note(RuntimeError(
        "GET https://example.test/cb?token=abc123secret&u=1 failed"))
    assert note == ("RuntimeError: GET "
                    "https://example.test/cb?[redacted] failed")
    note = exc_note(RuntimeError(
        r"cannot read C:\Users\someone\private\file.txt"))
    assert note == r"RuntimeError: cannot read ~\private\file.txt"


def test_long_message_truncated_type_survives():
    note = exc_note(RuntimeError("x" * 5000))
    assert len(note) == 300
    assert note == "RuntimeError: " + "x" * 285 + "…"


def test_unstringifiable_exception_still_named():
    class Hostile(Exception):
        def __str__(self):
            raise RuntimeError("nope")

    assert exc_note(Hostile()) == "Hostile (empty message)"


def test_migrated_adapter_error_field_never_empty():
    # Desktop adapter error=str(exc) sites: a bare exception must
    # still produce a named, non-empty error field (callers read
    # "" as no-error).
    from friday.actions.adapters import desktop as mod

    src = pathlib.Path(mod.__file__).read_text(encoding="utf-8")
    assert "error=str(exc)" not in src
    assert "error=exc_note(exc)" in src


def test_no_sole_diagnostic_str_exc_remains():
    """AST inventory pin: remaining str(exc)/{exc} sites in friday/
    are only the legit classes -- the helper itself, classification
    matching, string-typed error vars, and empty-guarded user-facing
    validation text.  Any new sole-diagnostic site fails here."""
    root = pathlib.Path(__file__).resolve().parents[2] / "friday"
    allowed_files = {
        "exc_note.py",            # the helper itself
        "actions/browser_controller.py",  # classification + str var
        "actions/desktop_browser.py",     # str vars
        "actions/result.py",      # error string param
        "api/routes/memory.py",   # validation, empty-guarded
        "browser_unknown.py",     # last_error strings
        "conversation/engine.py",  # validation, empty-guarded
        "core.py",                # last_error strings
        "executor.py",            # error string
        "human/pointer_layout.py",  # fmt() of fields
        "human/surfaces.py",      # diag reassembly/classification
        "models/providers/nvidia_provider.py",  # classification
        "repair/core.py",         # fingerprint hash input
        "router/adapter.py",      # err dict/str
        "safety/web_fetch.py",    # SSRF refusal, empty-guarded
        "api/routes/websocket.py",  # error is a str var
        "cognition/reflection.py",  # error is a float var
        "router/vault.py",  # ProviderConfigError user text
        "sqlite_guard.py",  # classification matching
    }
    common = {"exc", "e", "err", "error", "ex", "exception"}
    offenders = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel in allowed_files:
            continue
        src = path.read_text(errors="ignore", encoding="utf-8")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        bound = {n.name for n in ast.walk(tree)
                 if isinstance(n, ast.ExceptHandler) and n.name}
        names = bound | common
        parent = {}
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n):
                parent[c] = n

        def stmt_seg(n):
            while n in parent and not isinstance(parent[n], ast.stmt):
                n = parent[n]
            return ast.get_source_segment(src, parent.get(n, n)) or ""

        for n in ast.walk(tree):
            var = None
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id == "str" and len(n.args) == 1
                    and isinstance(n.args[0], ast.Name)
                    and n.args[0].id in names):
                var = n.args[0].id
            elif (isinstance(n, ast.FormattedValue)
                    and isinstance(n.value, ast.Name)
                    and n.value.id in names and n.conversion == -1):
                var = n.value.id
            elif (isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr in ("debug", "info", "warning",
                                        "warn", "error", "exception",
                                        "critical", "log")):
                for a in n.args[1:]:
                    if isinstance(a, ast.Name) and a.id in names:
                        var = a.id
                        n = a
                        break
            if var is None:
                continue
            seg = stmt_seg(n)
            if "__name__" in seg or "_exc_note" in seg \
                    or "exc_note" in seg:
                continue  # already typed
            offenders.append(f"{rel}:{n.lineno} {seg.strip()[:100]}")
    assert offenders == []
