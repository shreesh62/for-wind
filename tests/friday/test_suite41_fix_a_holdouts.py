"""suite41 fix lane A holdouts (base 5c946753).

Failure: test_jarvis_api_server_delegates_and_runs_as_main
doubled friday.api.server.main as a zero-argument callable,
but the jarvis.api.server shim is a CLI launcher and calls
main(sys.argv[1:]) -- the prod3-a/suite40 contract: every
CLI launcher forwards its command line explicitly to the one
validator (so --help answers and unknown flags refuse
instead of silently booting), while a programmatic main()
with argv=None means "no arguments" and never inherits the
host process's argv. The production shim was correct; the
double was stale. These holdouts pin the general contract
with unseen argv shapes, exit codes and failure modes so a
future "fix" cannot regress either side (dropping the
forwarded argv would boot on --help/typos; inheriting host
argv in main() would mask env guidance for embedders).

Synthetic tmp data only; voice off, dry-run, no PC, no
sends, no real secrets.
"""
from __future__ import annotations

import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FAKE_SECRET = "sk-suite41-fake-not-a-real-secret-0123456789"


def _run_as_main(monkeypatch, fake_main, argv):
    """Run jarvis.api.server as __main__ with main doubled."""
    import friday.api.server as friday_server

    monkeypatch.setattr(friday_server, "main", fake_main)
    monkeypatch.setattr(sys, "argv", ["jarvis.api.server",
                                      *argv])
    monkeypatch.delitem(sys.modules, "jarvis.api.server",
                        raising=False)
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("jarvis.api.server",
                         run_name="__main__")
    return excinfo.value.code


# ------------------------------------------- argv forwarding, unseen

@pytest.mark.parametrize("argv", [
    [],
    ["-h"],
    ["--help"],
    ["--prot", "8802"],
    ["--port=8802"],
    ["serve"],
    [""],
    ["--help", "extra"],
    [FAKE_SECRET],
    ["--ünïcode-flag", "✓"],
    ["a"] * 64,
])
@pytest.mark.parametrize("code", [0, 2, 42])
def test_shim_forwards_argv_verbatim_and_exits_with_code(
        monkeypatch, argv, code):
    seen = []

    def fake_main(passed):
        seen.append(passed)
        return code

    assert _run_as_main(monkeypatch, fake_main, argv) == code
    # Forwarded untouched: the shim does no parsing,
    # filtering, echoing or reordering of its own; the one
    # validator in friday.api.server decides.
    assert seen == [argv]
    # A slice, not sys.argv itself: the validator (or a
    # future caller) mutating what it received must not
    # corrupt the host process's argv.
    assert seen[0] is not sys.argv
    seen[0].append("mutated")
    assert sys.argv == ["jarvis.api.server", *argv]


def test_shim_none_exit_code_is_not_coerced(monkeypatch):
    # SystemExit(None) is a clean process exit; the shim
    # must not invent a code of its own.
    assert _run_as_main(
        monkeypatch, lambda argv: None, []) is None


@pytest.mark.parametrize("exc", [
    KeyboardInterrupt(),
    RuntimeError("boot exploded"),
])
def test_shim_propagates_main_exceptions(monkeypatch, exc):
    def fake_main(argv):
        raise exc

    import friday.api.server as friday_server
    monkeypatch.setattr(friday_server, "main", fake_main)
    monkeypatch.setattr(sys, "argv", ["jarvis.api.server"])
    monkeypatch.delitem(sys.modules, "jarvis.api.server",
                        raising=False)
    # Not swallowed, not converted to an exit code: a real
    # boot failure stays visible as itself.
    with pytest.raises(type(exc)):
        runpy.run_module("jarvis.api.server",
                         run_name="__main__")


def test_importing_shim_does_not_run_main(monkeypatch):
    import friday.api.server as friday_server

    def forbidden(argv=None):
        raise AssertionError("main ran on import")

    monkeypatch.setattr(friday_server, "main", forbidden)
    monkeypatch.delitem(sys.modules, "jarvis.api.server",
                        raising=False)
    namespace = runpy.run_module(
        "jarvis.api.server", run_name="jarvis.api.server")
    assert namespace["main"] is forbidden
    assert namespace["__all__"] == [
        "create_app", "main", "start_server"]


def test_shim_exports_are_the_friday_objects():
    import friday.api.server as friday_server
    import jarvis.api.server as jarvis_server

    assert jarvis_server.create_app is friday_server.create_app
    assert jarvis_server.main is friday_server.main
    assert jarvis_server.start_server is \
        friday_server.start_server


def test_programmatic_main_via_shim_ignores_host_argv(
        tmp_path, monkeypatch, capsys):
    # The other side of the contract, reached through the
    # shim's export: main() with no argv is an embedded
    # call, so host flags must not mask env guidance.
    import jarvis.api.server as jarvis_server

    monkeypatch.setattr(sys, "argv", [
        "supervisor", "--config", "x.toml", "--prot"])
    monkeypatch.setenv("JARVIS_PORT", "notaport")
    monkeypatch.setenv(
        "JARVIS_ENV_FILE", str(tmp_path / "nonexistent.env"))
    assert jarvis_server.main() == 2
    out = capsys.readouterr().out
    assert "not a valid port" in out
    assert "unknown argument" not in out


# --------------------------------- real CLI parity, final end state

def _child_env(tmp_path, **overrides):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("JARVIS_", "FRIDAY_"))
           and not any(tag in k.upper() for tag in (
               "API_KEY", "TOKEN", "SECRET", "GROQ",
               "NVIDIA", "OPENROUTER"))}
    env.update(
        HOME=str(tmp_path / "home"),
        JARVIS_PROFILES_ROOT=str(tmp_path / "profiles"),
        JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
        JARVIS_NO_SURFACE="1",
        JARVIS_DISABLE_VOICE_AUTOSTART="1",
        JARVIS_ENV_FILE=str(tmp_path / "nonexistent.env"),
        PYTHONDONTWRITEBYTECODE="1",
        FRIDAY_STATE_DIR=str(tmp_path / "state"),
        FRIDAY_REQUIRE_REAL_CHROME="0")
    env.update(overrides)
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    return env


def _run_child(tmp_path, argv, **env_overrides):
    return subprocess.run(
        [sys.executable, *argv], cwd=str(ROOT),
        env=_child_env(tmp_path, **env_overrides),
        capture_output=True, text=True, timeout=120,
        encoding="utf-8", errors="replace")


@pytest.mark.parametrize("args,code", [
    (["--help"], 0),
    (["-h"], 0),
    (["--prot", "8802"], 2),
    (["--help", "extra"], 2),
    ([FAKE_SECRET], 2),
])
def test_jarvis_and_friday_module_clis_agree(
        tmp_path, args, code):
    # Identical validation for every launcher, proven on
    # the real command line: same exit code, same output,
    # no boot side effects, unknown args never echoed.
    results = {}
    for label, module in (("jarvis", "jarvis.api.server"),
                          ("friday", "friday.api.server")):
        result = _run_child(tmp_path, ["-m", module, *args])
        results[label] = result
        assert result.returncode == code, \
            result.stdout + result.stderr
        assert "usage:" in result.stdout
        assert FAKE_SECRET not in \
            result.stdout + result.stderr
        assert "--prot" not in result.stdout + result.stderr
        assert "Traceback" not in result.stderr
    assert results["jarvis"].stdout == results["friday"].stdout
    assert not (tmp_path / "profiles").exists()
