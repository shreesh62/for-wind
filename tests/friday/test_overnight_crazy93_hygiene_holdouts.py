"""Overnight crazy93 hygiene/dead-code round-2 holdouts.

VM-only, fakes only.  Pins the re-derived module matrix
(313/299/14/0), ruff-F/E9-class cleanliness by AST (no dead
private defs/methods/constants, no unreachable statements
beyond the one deliberate generator marker), the strict_number
dedup equivalence, the compress_archive zipfile regression,
no top-level import cycles, utf-8/no-coding-declaration, and
test-file naming/collectability shape.
"""
from __future__ import annotations

import ast
import collections
import importlib.util
import math
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROD = sorted(list((ROOT / "friday").rglob("*.py"))
              + list((ROOT / "jarvis").rglob("*.py")))

_TEXTS = None
_COUNTS = None
_TREES = {}


def _texts():
    global _TEXTS
    if _TEXTS is None:
        _TEXTS = {}
        for base in ("friday", "jarvis", "tests", "scripts",
                     "packaging"):
            for p in sorted((ROOT / base).rglob("*.py")):
                _TEXTS[p] = p.read_text(encoding="utf-8",
                                        errors="replace")
        for p in sorted(ROOT.glob("*.py")):
            _TEXTS[p] = p.read_text(encoding="utf-8",
                                    errors="replace")
    return _TEXTS


def _tree(path):
    if path not in _TREES:
        _TREES[path] = ast.parse(_texts()[path])
    return _TREES[path]


def _name_counts():
    global _COUNTS
    if _COUNTS is None:
        _COUNTS = collections.Counter()
        for text in _texts().values():
            _COUNTS.update(
                re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
    return _COUNTS


# -- module matrix ---------------------------------------------------

def test_module_matrix_counts_and_docs():
    spec = importlib.util.spec_from_file_location(
        "wiring_guard",
        ROOT / "tests/friday/test_nonvoice_wiring_guard.py")
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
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
    # Re-derive and update both docs when a lane legitimately
    # adds/removes a production module; do not just bump here.
    # Run33 re-derivation: 328 prod / 313 reachable /
    # 15 CLI-only, zero unreachable (friday.process_kill
    # shared hard-kill semantics, reachable from kill lanes).
    assert len(prod) == 328, len(prod)
    assert len(reach & prod) == 313, len(reach & prod)
    assert (cli - reach) & prod == guard.CLI_ONLY
    assert len(guard.CLI_ONLY) == 15
    assert prod - reach - (cli - reach) == set()
    for doc in ("docs/legacy-quarantine.md",
                "docs/spec-compliance.md"):
        text = (ROOT / doc).read_text(encoding="utf-8")
        assert "328" in text and "313" in text, doc
        assert "307 production" not in text, doc
        assert "293 reachable" not in text, doc


# -- dead code --------------------------------------------------------

def test_no_dead_private_top_level_defs():
    counts = _name_counts()
    dead = []
    for p in PROD:
        for n in _tree(p).body:
            if isinstance(n, (ast.FunctionDef,
                              ast.AsyncFunctionDef, ast.ClassDef)) \
                    and n.name.startswith("_") \
                    and not n.name.startswith("__") \
                    and counts[n.name] <= 1:
                dead.append(f"{p.relative_to(ROOT)}:{n.lineno} "
                            f"{n.name}")
    assert dead == [], dead


def test_no_dead_private_methods():
    # Exempt: pydantic validators (decorated, framework-called)
    # and ConversationEngine._do_* (getattr f"_do_{intent}").
    counts = _name_counts()
    dead = []
    for p in PROD:
        for cls in ast.walk(_tree(p)):
            if not isinstance(cls, ast.ClassDef):
                continue
            for n in cls.body:
                if isinstance(n, (ast.FunctionDef,
                                  ast.AsyncFunctionDef)) \
                        and n.name.startswith("_") \
                        and not n.name.startswith("__") \
                        and not n.decorator_list \
                        and not n.name.startswith("_do_") \
                        and counts[n.name] <= 1:
                    dead.append(
                        f"{p.relative_to(ROOT)}:{n.lineno} "
                        f"{cls.name}.{n.name}")
    assert dead == [], dead


def test_no_dead_private_module_constants():
    counts = _name_counts()
    dead = []
    for p in PROD:
        for n in _tree(p).body:
            targets = []
            if isinstance(n, ast.Assign):
                targets = [t.id for t in n.targets
                           if isinstance(t, ast.Name)]
            elif isinstance(n, ast.AnnAssign) \
                    and isinstance(n.target, ast.Name):
                targets = [n.target.id]
            for name in targets:
                if name.startswith("_") \
                        and not name.startswith("__") \
                        and counts[name] <= 1:
                    dead.append(f"{p.relative_to(ROOT)}:"
                                f"{n.lineno} {name}")
    assert dead == [], dead


def test_removed_dead_names_stay_gone():
    joined = "\n".join(
        t for p, t in _texts().items()
        if p.name != Path(__file__).name)
    for name in ("_explicit_no", "_probe_model",
                 "_answer_prompt", "_task_control_target",
                 "_recover_overlay_open_exact",
                 "_spotify_via_search_uri", "_FAST_STEPS",
                 "_ARITH_GATE_SYMBOL", "_SENSITIVE_HEADERS",
                 "_ENV_DROP", "_HttpsOnlyRedirectHandler"):
        assert not re.search(rf"\b{name}\b", joined), name


def test_no_unreachable_statements_beyond_generator_marker():
    found = []
    for p in PROD:
        for n in ast.walk(_tree(p)):
            for field in ("body", "orelse", "finalbody"):
                blk = getattr(n, field, None)
                if isinstance(blk, list):
                    for i, stmt in enumerate(blk[:-1]):
                        if isinstance(stmt, (ast.Return, ast.Raise,
                                             ast.Break,
                                             ast.Continue)):
                            found.append(
                                (p.relative_to(ROOT).as_posix(),
                                 blk[i + 1].lineno))
            if isinstance(n, (ast.If, ast.While)) \
                    and isinstance(n.test, ast.Constant) \
                    and n.test.value in (False, 0, None):
                found.append((p.relative_to(ROOT).as_posix(), n.lineno))
    # The single hit is vault's deliberate `yield` after raise:
    # it makes stream_transport a generator function, so the
    # cloud-disabled error surfaces on iteration, not on call.
    assert len(found) == 1, found
    assert found[0][0] == "friday/router/vault.py", found


# -- strict_number dedup ----------------------------------------------

SAMPLES = [0, 1, -2.5, 1e308, True, False, "5", None,
           float("nan"), float("inf"), float("-inf"),
           10 ** 400, [], {}, object()]


def test_strict_number_semantics():
    from friday.verdict import strict_number
    assert strict_number(0) == 0.0
    assert isinstance(strict_number(3), float)
    assert strict_number(-2.5) == -2.5
    for bad in (True, False, "5", None, float("nan"),
                float("inf"), float("-inf"), 10 ** 400, [], {}):
        assert strict_number(bad) is None, bad


def test_strict_number_one_definition_ten_aliases():
    import friday.cloudqueue.core as cloudqueue
    import friday.cognition.state as state
    import friday.deliberation.preference_resolver as pref
    import friday.learning.engine as engine
    import friday.learning.validation as validation
    import friday.overlay.win32_overlay as win32
    import friday.temporal.aging as aging
    import friday.voice.interfaces as voice_if
    import friday.voice.streaming as streaming
    import friday.world.belief as belief
    from friday.verdict import strict_number

    aliases = [state._strict_number, pref._strict_number,
               engine._strict_number, validation._strict,
               aging._strict, belief._strict,
               cloudqueue._finite_number,
               voice_if._strict_number,
               streaming._strict_number, win32._num]
    for alias in aliases:
        assert alias is strict_number
        for sample in SAMPLES:
            got, want = alias(sample), strict_number(sample)
            assert got == want or (got is None and want is None) \
                or (isinstance(got, float) and math.isnan(got)
                    and isinstance(want, float)
                    and math.isnan(want)), sample


def test_strict_number_variants_stay_distinct():
    # Bounded lane refuses huge-but-finite; shared helper does not.
    from friday.verdict import strict_number
    from friday.windows.real_backends import _finite_number
    assert strict_number(10 ** 16) == float(10 ** 16)
    assert _finite_number(10 ** 16) is None
    # Panel validator raises instead of returning None.
    from friday.api.routes.panel import _strict_number as panel
    assert panel(5) == 5
    with pytest.raises(ValueError):
        panel("5")
    with pytest.raises(ValueError):
        panel(True)


def test_kernel_redacted_bounded_copies_equivalent():
    # Import-boundary local copies (documented in each module);
    # they must not drift apart behaviourally.
    from friday.kernel.execution import \
        _redacted_bounded as a
    from friday.kernel.kernel import _redacted_bounded as b
    from friday.kernel.memory_sink import \
        _redacted_bounded as c
    samples = [("plain text here", 100), ("x" * 5000, 50),
               ("token=sk-fakefakefakefake1234567890 end", 40),
               ("", 10), (None, 10), ("text", 0), ("text", True),
               ("word " * 300, 37)]
    for value, limit in samples:
        assert a(value, limit) == b(value, limit) \
            == c(value, limit), (value, limit)


# -- compress zipfile regression ---------------------------------------

def test_compress_archive_roundtrip(tmp_path):
    from friday.human.file_ops import (compress_archive,
                                       extract_archive)
    home = tmp_path
    (home / "Documents").mkdir()
    (home / "Downloads").mkdir()
    (home / "Documents" / "note.txt").write_text(
        "hello hygiene", encoding="utf-8")
    out = compress_archive("Documents/note.txt", home=home)
    assert out["verified"] is True and out["files"] == 1
    back = extract_archive("Documents/note.zip", "Downloads/out",
                           home=home)
    assert back["verified"] is True
    assert (home / "Downloads/out/note.txt").read_text(
        encoding="utf-8") == "hello hygiene"


def test_file_ops_import_stays_lazy_for_archive_codecs():
    code = (
        "import sys\n"
        "import friday.human.file_ops\n"
        "assert 'zipfile' not in sys.modules, 'zipfile eager'\n"
        "assert 'tarfile' not in sys.modules, 'tarfile eager'\n"
        "print('lazy-ok')\n")
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT,
        capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    assert "lazy-ok" in proc.stdout


# -- import cycles / encoding / naming ---------------------------------

def test_no_top_level_import_cycles():
    mods = {}
    for base in ("friday", "jarvis"):
        for p in sorted((ROOT / base).rglob("*.py")):
            parts = list(p.relative_to(ROOT)
                         .with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mods[".".join(parts)] = p
    edges = {m: set() for m in mods}
    for name, p in mods.items():
        is_pkg = p.name == "__init__.py"
        stack = list(_tree(p).body)
        while stack:
            node = stack.pop()
            if isinstance(node, ast.If):
                # TYPE_CHECKING blocks are not runtime imports.
                test = node.test
                if isinstance(test, ast.Name) \
                        and test.id == "TYPE_CHECKING":
                    continue
                stack += list(ast.iter_child_nodes(node))
                continue
            if isinstance(node, ast.Try):
                stack += list(ast.iter_child_nodes(node))
                continue
            cands = []
            if isinstance(node, ast.Import):
                cands = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    bp = name.split(".") if is_pkg \
                        else name.split(".")[:-1]
                    keep = bp[:len(bp) - node.level + 1]
                    base = ".".join(
                        keep + ([node.module] if node.module
                                else []))
                else:
                    base = node.module or ""
                if base:
                    cands = [base] + [f"{base}.{a.name}"
                                      for a in node.names]
            for cand in cands:
                parts = cand.split(".")
                for i in range(len(parts), 0, -1):
                    hit = ".".join(parts[:i])
                    if hit in mods:
                        if hit != name:
                            edges[name].add(hit)
                        break
    # Tarjan SCC (recursive; 311 modules is shallow enough
    # with an explicit raised limit for the DFS).
    sys.setrecursionlimit(10000)
    index, low, on_stack, stack, comps = {}, {}, set(), [], []
    counter = [0]

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in edges[v]:
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                comps.append(sorted(comp))

    for v in edges:
        if v not in index:
            strong(v)
    assert comps == [], comps


def test_utf8_and_no_coding_declarations():
    for p, text in _texts().items():
        # _texts decoded with replace; prove strict utf-8 here.
        p.read_bytes().decode("utf-8")
        for line in text.splitlines()[:2]:
            assert not re.search(r"coding[:=]", line), \
                (p, line)


def test_test_file_naming_and_no_shadowing():
    helpers = {"conftest.py", "__init__.py",
               "language_corpus.py", "fixtures.py", "mock_api.py"}
    shadowed, empty = [], []
    for p in sorted((ROOT / "tests").rglob("*.py")):
        if p.name in helpers:
            continue
        assert p.name.startswith("test_"), p
        tree = _tree(p)
        seen, count = {}, 0
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef,
                              ast.AsyncFunctionDef)) \
                    and n.name.startswith("test_"):
                count += 1
                if n.name in seen:
                    shadowed.append((str(p), n.name))
                seen[n.name] = n.lineno
            if isinstance(n, ast.ClassDef):
                inner = {}
                for m in n.body:
                    if isinstance(m, (ast.FunctionDef,
                                      ast.AsyncFunctionDef)) \
                            and m.name.startswith("test_"):
                        count += 1
                        if m.name in inner:
                            shadowed.append(
                                (str(p), f"{n.name}.{m.name}"))
                        inner[m.name] = m.lineno
        if count == 0:
            empty.append(p.relative_to(ROOT).as_posix())
    assert shadowed == [], shadowed
    assert empty == [], empty


def test_no_todo_fixme_comments_in_production():
    hits = []
    for p in PROD:
        for i, line in enumerate(
                _texts()[p].splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith("#") and re.search(
                    r"\b(TODO|FIXME)\b", stripped):
                hits.append(f"{p.relative_to(ROOT)}:{i}")
    assert hits == [], hits
