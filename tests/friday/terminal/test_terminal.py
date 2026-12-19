"""Terminal on the VM as ready as his PC: allowlist categories,
real process/file/git/python/package/network/system commands,
chaining/injection refusal, timeouts, output capture, env scrub."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from friday.terminal import TerminalRunner, parse_command_string


@pytest.fixture()
def runner(tmp_path):
    return TerminalRunner(tmp_path)


def git_init(root: Path):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"],
                   cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"],
                   cwd=root, check=True)
    (root / "a.txt").write_text("hello\n")
    subprocess.run(["git", "add", "a.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root,
                   check=True)


# --------------------------------------------------------------- classification
@pytest.mark.parametrize("argv,level", [
    (["git", "status"], "safe_read"),
    (["git", "log", "--oneline", "-5"], "safe_read"),
    (["git", "push"], "approval"),
    (["git", "commit", "-m", "x"], "approval"),
    (["git", "-c", "core.sshCommand=evil", "status"], "refused"),
    (["python", "--version"], "safe_read"),
    (["python", "-c", "print(1)"], "refused"),
    (["python", "-m", "pytest", "-q"], "approval"),
    (["pip", "list"], "safe_read"),
    (["pip", "install", "requests"], "approval"),
    (["npm", "list"], "safe_read"),
    (["npm", "install"], "approval"),
    (["winget", "list"], "safe_read"),
    (["winget", "install", "Git.Git"], "approval"),
    (["ffmpeg", "-version"], "safe_read"),
    (["ffprobe", "x.mp4"], "safe_read"),
    (["ffmpeg", "-i", "a.mp4", "b.mp4"], "approval"),
    (["gitleaks", "detect"], "safe_read"),
    (["osv-scanner", "scan"], "safe_read"),
    (["trivy", "fs", "."], "safe_read"),
    (["powershell", "-Command", "Get-Service"], "safe_read"),
    (["powershell", "-Command",
      "Get-CimInstance Win32_Battery | ConvertTo-Json"],
     "safe_read"),
    (["powershell", "-Command", "Remove-Item C:\\x"], "refused"),
    (["powershell", "-EncodedCommand", "AAAA"], "refused"),
    (["cmd", "/c", "dir"], "refused"),
    (["bash", "-c", "ls"], "refused"),
    (["rm", "-rf", "/"], "refused"),
    (["del", "x"], "refused"),
    (["sudo", "ls"], "refused"),
    (["reg", "add", "HKCU\\x"], "refused"),
    (["cat", ".env"], "refused"),
    (["cat", "id_rsa"], "refused"),
    (["curl", "file:///etc/passwd"], "refused"),
    (["curl", "http://169.254.169.254/latest"], "refused"),
    (["curl", "https://example.com"], "approval"),
    (["ping", "127.0.0.1"], "safe_read"),
    (["unknown-tool", "--help"], "refused"),
    (["taskkill", "/IM", "chrome.exe"], "approval"),
    (["mkdir", "newdir"], "approval"),
])
def test_classify(runner, argv, level):
    assert runner.classify(argv).level == level, argv


@pytest.mark.parametrize("text", [
    "git status; rm -rf /",
    "git status && cat .env",
    "ls | grep secret",
    "echo hi > file.txt",
    "echo $(whoami)",
    "echo `whoami`",
    "ls\nrm x",
    "sudo ls",
])
def test_chaining_injection_refused(runner, text):
    result = runner.run_string(text)
    assert not result.ok
    assert result.classification == "refused"


def test_argv_metachars_are_inert_data(runner, tmp_path):
    git_init(tmp_path)
    (tmp_path / "b.txt").write_text("x")
    subprocess.run(["git", "add", "b.txt"], cwd=tmp_path,
                   check=True)
    result = runner.run(
        ["git", "commit", "-m", "msg; rm -rf / && echo pwned"],
        approved=True)
    assert result.ok
    log = runner.run(["git", "log", "--oneline", "-1"])
    assert "pwned" in log.stdout  # message stored, never executed
    assert (tmp_path / "a.txt").exists()


# --------------------------------------------------------------- real execution VM
def test_real_git_reads(runner, tmp_path):
    git_init(tmp_path)
    status = runner.run(["git", "status", "--porcelain"])
    assert status.ok and status.stdout.strip() == ""
    log = runner.run_string("git log --oneline -1")
    assert log.ok and "init" in log.stdout


def test_real_python_and_package_queries(runner):
    version = runner.run(["python", "--version"])
    assert version.ok and "Python 3" in (
        version.stdout + version.stderr)
    pip_list = runner.run(["python", "-m", "pip", "list"],
                          timeout_s=60)
    assert pip_list.ok and "pip" in pip_list.stdout.lower()


def test_real_files_and_system(runner, tmp_path):
    (tmp_path / "note.txt").write_text("line1\nline2\n")
    ls = runner.run(["ls", "-la"]) if os.name != "nt" else \
        runner.run(["dir"])
    assert ls.ok and "note.txt" in ls.stdout
    who = runner.run(["whoami"])
    assert who.ok and who.stdout.strip()
    info = runner.system_info()
    assert info["cpu_count"] >= 1
    assert info["disk_free_gb"] > 0
    assert info["tools"]["git"] is True
    procs = runner.processes(limit=5)
    assert isinstance(procs, list)


def test_real_network_ping_localhost(runner):
    args = ["ping", "-c", "1", "-W", "2", "127.0.0.1"] \
        if os.name != "nt" else ["ping", "-n", "1", "127.0.0.1"]
    result = runner.run(args, timeout_s=10)
    if not result.ok and "not permitted" in result.stderr:
        # VM sandbox blocks raw ICMP sockets; classification and
        # honest failure are the evidence here, socket test below
        # proves real network reachability.
        assert result.classification == "safe_read"
    else:
        assert result.ok, result.stderr


def test_real_network_socket_localhost(runner, tmp_path):
    import socket as _socket
    server = _socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    script = tmp_path / "net.py"
    script.write_text(
        f"import socket; s=socket.create_connection("
        f"('127.0.0.1', {port}), timeout=5); "
        f"print('connected'); s.close()\n")
    try:
        result = runner.run(["python", "net.py"], approved=True,
                            timeout_s=10)
    finally:
        server.close()
    assert result.ok and "connected" in result.stdout


def test_ffmpeg_probe_real(runner, tmp_path):
    if not runner.system_info()["tools"]["ffmpeg"]:
        pytest.skip("ffmpeg not on this machine")
    version = runner.run(["ffmpeg", "-version"])
    assert version.ok and "ffmpeg" in version.stdout.lower()
    # Generate a 1s tone and probe it back (approval-class write).
    out = tmp_path / "tone.wav"
    made = runner.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=1", str(out)],
        approved=True, timeout_s=60)
    assert made.ok and out.exists()
    probe = runner.run(["ffprobe", "-v", "quiet", "-show_format",
                        str(out)])
    assert probe.ok and "duration" in probe.stdout


def test_approval_required_not_executed(runner, tmp_path):
    result = runner.run(["mkdir", "newdir"])
    assert not result.ok
    assert result.classification == "approval"
    assert not (tmp_path / "newdir").exists()
    result = runner.run(["mkdir", "newdir"], approved=True)
    assert result.ok and (tmp_path / "newdir").exists()


def test_timeout_kills_tree(runner, tmp_path):
    script = tmp_path / "sleepy.py"
    script.write_text("import time; time.sleep(30)\n")
    started = time.time()
    result = runner.run(["python", "sleepy.py"], approved=True,
                        timeout_s=1)
    assert result.timed_out and not result.ok
    assert time.time() - started < 10


def test_output_cap(runner, tmp_path):
    script = tmp_path / "loud.py"
    script.write_text("print('x' * 200000)\n")
    result = runner.run(["python", "loud.py"], approved=True)
    assert result.ok and result.truncated
    assert len(result.stdout) <= runner.max_output_chars + 100
    assert "truncated" in result.stdout


def test_env_scrubbed(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "super-secret-value")
    monkeypatch.setenv("SOME_TOKEN", "token-value")
    script = tmp_path / "env.py"
    script.write_text(
        "import os; print(sorted(k for k in os.environ "
        "if 'KEY' in k or 'TOKEN' in k))\n")
    result = runner.run(["python", "env.py"], approved=True)
    assert result.ok
    assert "super-secret-value" not in result.stdout
    assert "MY_API_KEY" not in result.stdout


def test_cwd_confinement(runner, tmp_path):
    result = runner.run(["ls"], cwd="../")
    assert not result.ok and result.classification == "refused"
    (tmp_path / "sub").mkdir()
    result = runner.run(["pwd"] if os.name != "nt" else ["dir"],
                        cwd="sub")
    assert result.ok


def test_script_outside_root_refused(runner):
    result = runner.run(["python", "/etc/passwd.py"],
                        approved=True)
    assert result.classification == "refused"


def test_missing_binary_honest(runner):
    result = runner.run(["gitleaks", "detect"])
    if result.ok:
        pytest.skip("gitleaks installed here")
    assert "not installed" in result.detail


def test_kill_switch_blocks(runner):
    runner.kill_check = lambda: True
    result = runner.run(["whoami"])
    assert not result.ok and "kill" in result.detail


def test_parse_command_string_quotes():
    argv = parse_command_string('git commit -m "hello world"')
    assert argv == ["git", "commit", "-m", "hello world"]


def test_software_domain_uses_allowlist(tmp_path):
    from friday.domains.software import SoftwareDomain
    # Without injection it refuses rather than free-shelling.
    bare = SoftwareDomain(root=tmp_path)
    assert not bare.run(["git", "--version"])["ok"]
    domain = SoftwareDomain(root=tmp_path,
                            terminal_runner=TerminalRunner(tmp_path))
    out = domain.run(["git", "--version"])
    assert out["ok"]
    out = domain.run(["rm", "-rf", "/"], approved=True)
    assert not out["ok"] and out["classification"] == "refused"
    out = domain.run(["python", "-c", "print(1)"], approved=True)
    assert not out["ok"]


def test_powershell_template_timeout_honest():
    from friday.windows.system import PowerShellWorker
    from friday.windows.uia import SurfaceUnavailable
    worker = PowerShellWorker(runner=lambda script: "not json")
    with pytest.raises(SurfaceUnavailable):
        worker.query("battery")
    with pytest.raises(KeyError):
        worker.query("rm_everything")
