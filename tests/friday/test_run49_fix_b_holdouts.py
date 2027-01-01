"""Run49 fix lane B holdouts: Windows semantics simulated on
POSIX, unseen variants of the run49 Windows failures.

- bounded_subprocess: CRLF/lone-CR/split-CRLF child output
  judged as universal-newline text (completed pipe-holder
  answer, tail spew, overflow classification); extensionless
  shebang and .py helpers spawn through the daemon
  interpreter (CreateProcess cannot run them); .bat/.cmd
  helpers route through a validated cmd.exe and refuse
  unquotable arguments instead of injecting them.
- PanelState.close: a store reachable both nested-first and
  direct (the router-service/ledger shape) still closes, so
  Windows teardown can unlink router.db; stores in containers
  inside a component close too; double close is clean.
- Vanished-file recreate: POSIX-spelled $HOME beside a real
  USERPROFILE root still recreates and verifies.
"""
import os
import pathlib
import sys

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")


# ------------------------------------------------ CRLF semantics
def test_crlf_and_lone_cr_normalised_both_streams():
    from friday.bounded_subprocess import run_bounded
    result = run_bounded(
        [sys.executable, "-c",
         "import sys;"
         "sys.stdout.buffer.write(b'one\\r\\ntwo\\rthree\\n');"
         "sys.stderr.buffer.write(b'warn\\r\\n')"],
        timeout_s=10)
    assert result.returncode == 0
    assert result.stdout == "one\ntwo\nthree\n"
    assert result.stderr == "warn\n"
    assert result.stdout_total == len("one\ntwo\nthree\n")


def test_split_crlf_pipe_holder_completed_answer():
    from friday.bounded_subprocess import run_bounded
    result = run_bounded(
        [sys.executable, "-c",
         "import subprocess,sys,time;"
         "subprocess.Popen([sys.executable,'-c',"
         "'import time;time.sleep(3)']);"
         "sys.stdout.buffer.write(b'completed\\r');"
         "sys.stdout.buffer.flush();time.sleep(0.2);"
         "sys.stdout.buffer.write(b'\\n');"
         "sys.stdout.buffer.flush()"],
        timeout_s=3, eof_grace_s=0.1)
    assert result.returncode == 0
    assert result.stdout == "completed\n"
    assert result.pipe_open is True


def test_crlf_tail_spew_trickle_ends_with_lf_marker():
    from friday.bounded_subprocess import run_bounded
    code = (
        "import sys\n"
        "for i in range(2000):\n"
        "    sys.stderr.buffer.write(b'x' * 100 + b'\\r\\n')\n"
        "    sys.stderr.buffer.flush()\n"
        "sys.stderr.buffer.write(b'TAILMARKER\\r\\n')\n")
    result = run_bounded(
        [sys.executable, "-c", code], timeout_s=30,
        max_stderr_chars=4096, stderr_tail=True)
    assert result.returncode == 0
    assert result.overflow is True
    assert len(result.stderr) <= 4096
    assert result.stderr.endswith("TAILMARKER\n")
    assert "\r" not in result.stderr


def test_crlf_spew_overflow_not_spawn_failure():
    from friday.human.agent_desktop import (
        AgentDesktopClient, AgentDesktopError)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        # Extensionless shebang, not executable: the Windows
        # CreateProcess shape.  Spew must classify as
        # OUTPUT_TOO_LARGE, never SPAWN_FAILED.
        binary = pathlib.Path(d) / "agent-desktop"
        binary.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "for i in range(200000):\n"
            "    sys.stdout.buffer.write(b'x' * 100 + b'\\r\\n')\n",
            encoding="utf-8")
        with pytest.raises(AgentDesktopError) as caught:
            AgentDesktopClient(
                binary=str(binary), timeout_s=10).call("status")
        assert caught.value.code == "OUTPUT_TOO_LARGE"


# ------------------------------------------------ script spawn
def test_extensionless_and_py_helpers_spawn(tmp_path):
    from friday.bounded_subprocess import run_bounded
    script = tmp_path / "helper"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys;print('scripted', sys.argv[1])\n",
        encoding="utf-8")
    result = run_bounded([str(script), "hello"], timeout_s=10)
    assert (result.stdout, result.returncode) == (
        "scripted hello\n", 0)

    pyfile = tmp_path / "helper.py"
    pyfile.write_text("print('pyfile')\n", encoding="utf-8")
    result = run_bounded([str(pyfile)], timeout_s=10)
    assert (result.stdout, result.returncode) == ("pyfile\n", 0)


def test_batch_helper_routes_via_cmd_and_refuses_unquotable():
    from friday.bounded_subprocess import _spawn_argv
    env = {"COMSPEC": r"C:\Windows\System32\cmd.exe",
           "SYSTEMROOT": r"C:\Windows"}
    argv = _spawn_argv(
        r"C:\tools\claude.cmd", ["-p", "hi there"],
        windows=True, env=env)
    assert argv[:5] == [env["COMSPEC"], "/d", "/v:off", "/s", "/c"]
    assert argv[5] == r'"C:\tools\claude.cmd" "-p" "hi there"'
    for bad in ("%PATH%", 'say "hi"', "line\nbreak"):
        with pytest.raises(OSError):
            _spawn_argv(r"C:\tools\claude.cmd", [bad],
                        windows=True, env=env)
    # A spoofed COMSPEC that does not name cmd.exe falls back
    # to the System32 spelling, never the planted shell.
    argv = _spawn_argv(
        r"C:\tools\npm.bat", ["--version"], windows=True,
        env={"COMSPEC": r"C:\planted\evil.exe",
             "SYSTEMROOT": r"C:\Windows"})
    assert argv[0].replace("/", "\\").lower().endswith(
        r"system32\cmd.exe")


# ------------------------------------------------ close-then-unlink
def test_panel_close_reaches_nested_first_store(tmp_path):
    # The run49 shape: component reachable nested-first (via
    # an adapter) and direct; the seen-set must not poison
    # the shallower path that expands to its ledger.
    from friday.api.routes.panel import PanelState
    from friday.router.quota import QuotaLedger
    from friday.sqlite_guard import StoreClosedError

    class Component:
        pass

    class Adapter:
        pass

    ledger = QuotaLedger(tmp_path)
    component = Component()
    component.ledger = ledger
    component.stores = [QuotaLedger(tmp_path / "sub")]
    adapter = Adapter()
    adapter.component = component

    panel = PanelState.__new__(PanelState)
    # Adapter inserted first: stack pops direct attributes in
    # reverse, so also exercise the nested-first order by
    # putting the component last among direct attributes.
    panel.adapter = adapter
    panel.quota = QuotaLedger(tmp_path / "direct")
    panel.component = component
    panel.close()
    assert panel.close_errors == []
    for store in (ledger, component.stores[0], panel.quota):
        assert type(store._conn).__name__ == "_ClosedConnection"
    # Closed handles release the file: unlink is the Windows
    # teardown operation that hit WinError 32.
    (tmp_path / "router.db").unlink()
    assert not (tmp_path / "router.db").exists()
    with pytest.raises(StoreClosedError):
        ledger._conn.execute("SELECT 1")
    # Double close stays clean and idempotent.
    panel.close()
    assert panel.close_errors == []


def test_close_store_double_close_via_conn_property(tmp_path):
    from friday.router.quota import QuotaLedger
    from friday.sqlite_guard import close_store

    class Wrapper:
        def __init__(self, ledger):
            self._ledger = ledger

        @property
        def conn(self):
            # Property over the closed connection raises the
            # typed closed error on lookup after first close.
            return self._ledger._conn.execute

    ledger = QuotaLedger(tmp_path)
    wrapper = Wrapper(ledger)
    assert close_store(ledger) is True
    # Second close (shared-store revisit) is not a failure.
    assert close_store(ledger) is True
    assert close_store(wrapper) is True


# ------------------------------------------------ vanished recreate
def test_vanished_recreate_posix_home_beside_userprofile(
        tmp_path, monkeypatch):
    # $HOME is a Git-Bash POSIX spelling; USERPROFILE names
    # the real root the redacted evidence path expands from.
    # The file vanishes before read-back, so no size proof
    # can pick the root: fallback + recreate must still land
    # on the same real path and verify.
    import tempfile
    from friday.actions.file_tool import FileTool
    from friday.executor import ExecutionContext, GoalExecutor
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import OperatorStep
    from friday.tools.registry import ToolCapability

    home = pathlib.Path.home()
    monkeypatch.setenv("HOME", "/c/Users/nonexistent-posix-home")
    monkeypatch.setenv("USERPROFILE", str(home))

    class VanishingTool(FileTool):
        def __init__(self, output_dir):
            super().__init__(output_dir=output_dir)
            self.calls = 0

        def create_file(self, filename, content="",
                        approved=False):
            self.calls += 1
            result = super().create_file(
                filename, content, approved)
            if self.calls == 1 and result.is_success:
                raw = result.evidence.raw["path"]
                rest = raw[1:].lstrip("/\\") \
                    if raw.startswith("~") else raw
                target = home / rest \
                    if raw.startswith("~") else pathlib.Path(raw)
                target.unlink()
            return result

    with tempfile.TemporaryDirectory(dir=tmp_path) as d:
        tool = VanishingTool(d)
        ex = GoalExecutor(file_tool=tool)
        ctx = ExecutionContext(goal="make a file")
        ctx.generated_content = "hello world content"
        step = OperatorStep(
            capability=ToolCapability.CREATE_FILE, tool_name="t",
            target="notes.txt", description="step",
            status=TaskStatus.PENDING, order=0)
        out = ex._execute_step(step, ctx)
        assert out.startswith("Created file:"), out
        assert tool.calls == 2
        assert pathlib.Path(ctx.created_files[0]).read_text(
            encoding="utf-8") == "hello world content"
