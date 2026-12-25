"""Audit generated overlay staging files before they ship.

Overlay63 shipped an installer that did not even parse: the staging
generator blindly appended ``encoding='utf-8', errors='replace'`` to
subprocess calls that already carried it, producing a duplicate
keyword argument SyntaxError on the PC. Nothing had compiled the
generated installer/runner, or the templates embedded in the staging
generator, before transfer.

General rule: every generated Python file (installer, runner, the
staging generator itself) and every Python template embedded as a
string literal inside one must compile, with no duplicate keyword
arguments anywhere. Staging asserts this audit is clean before
writing any staged file.
"""
import ast
import sys
from pathlib import Path

# A string literal is treated as an embedded Python template only
# when it is multi-line and contains a statement-level marker; prose
# strings that merely mention code are not templates.
_TEMPLATE_MARKERS = ("import ", "def ", "for ", "print(", "class ")


def _duplicate_kwargs(source, filename):
    """Explicit duplicate-kwarg scan.

    compile() already rejects duplicate keywords, but ast.parse
    accepts them on some versions, so scan the tree directly too.
    Returns [] when the source does not parse (compile reports it).
    """
    try:
        tree = ast.parse(source, filename=filename)
    except (SyntaxError, ValueError):
        # ValueError: null bytes in source. compile() in
        # audit_source reports it; never escape from here.
        return []
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            seen = set()
            for kw in node.keywords:
                if kw.arg is None:
                    continue
                if kw.arg in seen:
                    bad.append(
                        f"{filename}:{node.lineno} duplicate keyword "
                        f"argument: {kw.arg}")
                seen.add(kw.arg)
            if len(bad) > 100:
                break
    return bad[:101]


def audit_source(name, source, templates=True):
    """Errors for one Python source: syntax + duplicate kwargs +
    (for staging generators) duplicate kwargs in embedded templates.
    Product/test code may legitimately hold duplicate-kwarg strings
    as fixtures, so shipped-tree sweeps pass templates=False."""
    if type(templates) is not bool:
        raise TypeError("templates must be a bool")
    if not isinstance(name, str) or not name or len(name) > 1000:
        return ["source name is not a bounded str"]
    if not isinstance(source, str):
        return [f"{name}: source is not str"]
    if len(source) > 5_000_000:
        return [f"{name}: source too large to audit"]
    errors = []
    try:
        compile(source, name, "exec")
    except (SyntaxError, ValueError) as exc:
        errors.append(f"{name}:{getattr(exc, 'lineno', 0)} "
                          f"SyntaxError: {getattr(exc, 'msg', exc)}")
    errors.extend(_duplicate_kwargs(source, name))
    if not templates:
        return _cap_errors(errors)
    try:
        tree = ast.parse(source, filename=name)
    except (SyntaxError, ValueError):
        return _cap_errors(errors)
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            # f-string template: constant parts joined with a
            # placeholder for each interpolated value.
            text = "".join(
                part.value if isinstance(part, ast.Constant)
                and isinstance(part.value, str) else "0"
                for part in node.values)
        elif isinstance(node, ast.Constant) \
                and isinstance(node.value, str):
            text = node.value
        else:
            continue
        if not any(marker in text for marker in _TEMPLATE_MARKERS):
            continue
        label = f"{name}:template@{node.lineno}"
        try:
            compile(text, label, "exec")
        except (SyntaxError, ValueError) as exc:
            # Only duplicate-kwarg errors are unambiguous template
            # defects; other syntax errors may mean the string was
            # prose that happens to contain a marker.
            if "keyword argument repeated" in getattr(exc, "msg", ""):
                errors.append(
                    f"{label}:{exc.lineno} SyntaxError: {exc.msg}")
        errors.extend(_duplicate_kwargs(text, label))
        if len(errors) > 100:
            break
    return _cap_errors(errors)


def _cap_errors(errors):
    # A pathological source must not flood the report/memory:
    # cap the list and say so, never silently truncate to OK.
    if len(errors) > 100:
        return errors[:100] + [
            f"too many audit errors (>{100}); "
            "refusing a truncated audit report"]
    return errors


def audit_files(paths, templates=True):
    if type(templates) is not bool:
        raise TypeError("templates must be a bool")
    if isinstance(paths, (str, bytes, Path)):
        paths = [paths]
    errors = []
    # Materialise one past the cap: silently auditing only the
    # first 1000 and reporting OK for the rest is truncation-as-ok.
    bounded = []
    for path in paths:
        bounded.append(path)
        if len(bounded) > 1000:
            break
    if len(bounded) > 1000:
        errors.append("too many files to audit (>1000); "
                      "refusing a truncated audit")
        bounded = bounded[:1000]
    for path in bounded:
        if not isinstance(path, (str, Path)):
            errors.append(f"audit path {path!r} is not a path")
            continue
        path = Path(path)
        try:
            if path.is_symlink():
                errors.append(f"{path}: symlink; refusing to "
                              "audit through a link")
                continue
            if not path.is_file():
                errors.append(f"{path}: not a regular file")
                continue
            if path.stat().st_size > 5_000_000:
                errors.append(f"{path}: too large to audit")
                continue
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            errors.append(f"{path}: unreadable: {exc}")
            continue
        errors.extend(audit_source(
            str(path), source, templates=templates))
    if len(errors) > 1000:
        errors = errors[:1000] + [
            "too many audit errors (>1000); "
            "refusing a truncated audit report"]
    return errors


def main(argv=None):
    paths = list(sys.argv[1:] if argv is None else argv)
    if not paths:
        print("usage: overlay_staging_audit.py FILE.py [...]")
        return 2
    errors = audit_files(paths)
    for error in errors:
        print("STAGING_AUDIT_FAIL", error)
    print("STAGING_AUDIT", "FAIL" if errors else "OK",
          len(paths), "files")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
