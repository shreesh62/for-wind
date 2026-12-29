"""Lazy import health: every module imports cleanly, in isolation.

A module that only imports because some other module happened to
be imported first (circular imports, import-time side effects,
missing optional dependencies) is a latent startup failure: the
first entrypoint that touches it in a different order breaks.
This check imports each ``friday``/``jarvis`` module in its own
subprocess, so import order can never mask a defect.

It is deliberately lazy/opt-in: spawning one subprocess per
module takes tens of seconds, so nothing runs it at startup or
on panel polling. Doctor runs it only when asked
(``python -m friday.hardening.doctor --import-health``), and the
test suite wires it as a regression gate.

Skips are explicit, never silent:

* Entrypoint modules (``__main__``) are skipped with a stated
  reason: importing them as a submodule is not how they run.
  They are exercised through their real CLI surface in tests.
* A module whose import fails only because a Windows-only
  dependency (``win32api`` and friends) is absent on a
  non-Windows platform is reported as a platform skip, not a
  failure. Any other import error is a failure everywhere.
"""
from __future__ import annotations

import itertools
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

__all__ = [
    "ENTRYPOINT_SUFFIX",
    "WINDOWS_ONLY_DEPENDENCIES",
    "check_import_health",
    "classify_skip",
    "discover_modules",
]

# Entrypoints: run as `python -m <package>`, covered via their
# CLI in tests; importing them as submodules proves nothing
# about that. Classified by suffix rule, not a name registry,
# so a future entrypoint is skipped explicitly by construction.
ENTRYPOINT_SUFFIX = ".__main__"

# Dependencies that only exist on Windows. An import failure
# naming one of these, on a non-Windows platform, is a platform
# skip; the same failure on Windows is a real failure.
WINDOWS_ONLY_DEPENDENCIES = frozenset({
    "win32api", "win32con", "win32gui", "win32process",
    "win32com", "pywintypes", "pywinauto", "comtypes",
})

# Importing a module must never launch a browser, surface, mic
# or wake word as a side effect; force the inert modes.
_INERT_ENV = {
    "JARVIS_DRY_RUN": "1",
    "FRIDAY_DRY_RUN": "1",
    "JARVIS_NO_SURFACE": "1",
    "AUTO_LAUNCH_CHROME": "0",
    "DISABLE_MIC": "1",
    "DISABLE_WAKE_WORD": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    # The parent decodes child output as utf-8 (see
    # _import_one); make the child write utf-8 even when its
    # locale encoding is cp1252 (Windows).
    "PYTHONIOENCODING": "utf-8",
}

_IMPORT_SNIPPET = (
    "import importlib, sys; importlib.import_module(sys.argv[1])"
)


def _repo_root() -> Path:
    # friday/hardening/import_health.py -> repo root.
    return Path(__file__).resolve().parents[2]


def discover_modules(
        roots: Sequence[str] = ("friday", "jarvis"),
        base: Optional[Path] = None) -> List[str]:
    """All importable module names under ``roots``, sorted."""
    base = Path(base) if base is not None else _repo_root()
    modules: List[str] = []
    if isinstance(roots, str):
        roots = (roots,)
    if not isinstance(roots, (list, tuple)):
        roots = ()
    for root in list(roots)[:10]:
        if not isinstance(root, str) or "/" in root or "\\" in root \
                or root in ("", ".", ".."):
            continue
        package_dir = base / root
        if not package_dir.is_dir():
            continue
        found = []
        for cand in package_dir.rglob("*.py"):
            found.append(cand)
            if len(found) >= 20000:
                break
        for path in sorted(found):
            parts = list(path.relative_to(base)
                         .with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if parts:
                modules.append(".".join(parts))
    return sorted(set(modules))


def classify_skip(module: str) -> Optional[str]:
    """Explicit skip reason for ``module``, or None to import it."""
    if not isinstance(module, str):
        return None
    if module.endswith(ENTRYPOINT_SUFFIX):
        package = module[: -len(ENTRYPOINT_SUFFIX)]
        return (f"entrypoint: python -m {package} "
                f"(CLI-tested, not import-tested)")
    return None


def _platform_skip_reason(error: str,
                          platform: str) -> Optional[str]:
    if platform.startswith("win"):
        return None
    for dep in sorted(WINDOWS_ONLY_DEPENDENCIES):
        # Exact module name: 'win32api_evil' is not the
        # Windows-only 'win32api' and must not skip.
        if f"No module named '{dep}'" in error or \
                f"No module named '{dep}." in error:
            return (f"platform: needs Windows-only dependency "
                    f"{dep!r}, absent on {platform}")
    return None


def _import_one(module: str, *, cwd: Path, env: Dict[str, str],
                timeout_s: float) -> dict:
    started = time.monotonic()
    # Bounded streaming (prod3-d): a module spewing output at
    # import time must not balloon RAM before its verdict;
    # timeout reaps the whole tree, helpers included.
    from friday.bounded_subprocess import run_bounded
    try:
        proc = run_bounded(
            [sys.executable, "-c", _IMPORT_SNIPPET, module],
            timeout_s=timeout_s, max_stdout_chars=65536,
            max_stderr_chars=65536, stderr_tail=True,
            cwd=str(cwd), env=env, eof_grace_s=0.1)
    except OSError as exc:
        return {"module": module, "status": "failed",
                "error": f"import check could not start: "
                         f"{type(exc).__name__}",
                "elapsed_s": round(time.monotonic() - started, 3)}
    if proc.timed_out:
        return {"module": module, "status": "failed",
                "error": f"import timed out after {timeout_s}s",
                "elapsed_s": round(time.monotonic() - started, 3)}
    elapsed = round(time.monotonic() - started, 3)
    if proc.returncode == 0:
        return {"module": module, "status": "ok", "error": "",
                "elapsed_s": elapsed}
    lines = (proc.stderr or proc.stdout or "").strip().splitlines()
    # Redact before truncating: cutting the line at 400
    # first could sever a secret label from its value and
    # leave the fragment visible. The kept head is several
    # times the output bound.
    error = lines[-1][:4000] if lines else (
        f"exit code {proc.returncode}")
    try:
        from friday.secrets_text import redact as _redact
        error = _redact(error)[:400]
    except Exception:  # noqa: BLE001 - withhold raw error
        error = f"exit code {proc.returncode} (detail withheld)"
    reason = _platform_skip_reason(error, sys.platform)
    if reason is not None:
        return {"module": module, "status": "skipped",
                "error": reason, "elapsed_s": elapsed}
    return {"module": module, "status": "failed",
            "error": error, "elapsed_s": elapsed}


def check_import_health(
        modules: Optional[Iterable[str]] = None,
        *, base: Optional[Path] = None,
        timeout_s: float = 60.0,
        workers: int = 8) -> dict:
    """Import every module in its own subprocess; report honestly.

    Returns a JSON-safe dict: total/ok counts plus explicit
    ``failed`` and ``skipped`` lists (module + reason). A module
    is never silently dropped: every discovered module appears
    in exactly one of ok/failed/skipped accounting.
    """
    # Each worker is a subprocess: corrupt/huge workers or
    # timeout must not fry the machine this check protects.
    if isinstance(workers, bool):
        workers = 8
    try:
        workers = int(workers)
    except (TypeError, ValueError, OverflowError):
        workers = 8
    workers = max(1, min(16, workers))
    from friday.polling import bounded_seconds
    timeout_s = bounded_seconds(
        timeout_s, default=60.0, maximum=3600.0) or 60.0
    cwd = Path(base) if base is not None else _repo_root()
    if isinstance(modules, str):
        modules = [modules]
    pre_failed: List[dict] = []
    if modules is not None:
        try:
            iterator = iter(modules)
        except TypeError:
            iterator = iter(())
        raw_items = list(itertools.islice(iterator, 20001))
        raw_names = [m for m in raw_items
                     if isinstance(m, str) and m]
        corrupt_entries = len(raw_items) - len(raw_names)
        if corrupt_entries:
            # Corrupt entries dropped silently made the
            # accounting read complete over a partial list.
            pre_failed.append({
                "module": "<corrupt>",
                "error": f"{corrupt_entries} corrupt module "
                         "entr(ies) could not be checked"})
        if len(raw_names) > 20000:
            # Truncation is a failure entry, never a complete
            # accounting of a partial list.
            pre_failed.append({
                "module": "<truncated>",
                "error": "module list too large to check fully"})
            raw_names = raw_names[:20000]
        names = []
        for name in sorted(set(raw_names)):
            if len(name) > 200:
                # Importing the truncated name would check a
                # different module than the one requested.
                pre_failed.append({
                    "module": name,
                    "error": "module name too long to check"})
            else:
                names.append(name)
    else:
        names = discover_modules(base=cwd)
    skipped = [{"module": name, "reason": classify_skip(name)}
               for name in names if classify_skip(name)]
    to_import = [name for name in names
                 if classify_skip(name) is None]
    # Importing a module executes its top-level code: it gets
    # an allowlisted environment, never the daemon's API keys
    # or tokens (same containment as the repair test runner).
    _env_allow = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE",
                  "WINDIR", "COMSPEC", "LANG", "LC_ALL", "TZ",
                  "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
                  "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                  "TMP", "TEMP", "TMPDIR")
    env = {k: os.environ[k] for k in _env_allow
           if k in os.environ}
    env.update(_INERT_ENV)
    # The subprocess must import from this tree, not an
    # installed copy that happens to shadow it.
    env["PYTHONPATH"] = str(cwd) + (
        os.pathsep + env["PYTHONPATH"]
        if env.get("PYTHONPATH") else "")
    started = time.monotonic()
    results: List[dict] = []
    if to_import:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(
                lambda name: _import_one(
                    name, cwd=cwd, env=env,
                    timeout_s=timeout_s),
                to_import))
    failed = pre_failed + [
        {"module": r["module"], "error": r["error"]}
        for r in results if r["status"] == "failed"]
    skipped.extend(
        {"module": r["module"], "reason": r["error"]}
        for r in results if r["status"] == "skipped")
    ok = sum(1 for r in results if r["status"] == "ok")
    return {
        # Total is the checked-module count (capped); a
        # truncation/long-name failure entry makes the
        # accounting exceed it, which doctor reads as warn.
        "total": len(names),
        "ok": ok,
        "failed": sorted(failed, key=lambda r: r["module"]),
        "skipped": sorted(skipped, key=lambda r: r["module"]),
        "elapsed_s": round(time.monotonic() - started, 3),
        "platform": sys.platform,
    }
