"""Stream D operator/Windows/security regressions (non-voice).

Every defect in research/nonvoice-d-operator.md sections 2-3 gets
a hard regression here: passkey priority, OAuth client identity,
BrowserSurface tab/context, SSRF spellings, composite scheme
allowlist, shell_launch validation, type_text submit keys, UIA
password/focus, VirtualDesktop IID, terminal escapes, FileOperator
overwrite/undo, hardening symlink/manifest, abilities
version/licence readiness, autostart injection, foreground
honesty, DM TTL draft cleanup, verification-wall rename.
"""
from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")


# ---------------------------------------------------------------- sign-in
def _obs(text="", elements=(), url="https://www.instagram.com/",
         title="Instagram"):
    from friday.human.perception import Observation
    return Observation(surface="browser", title=title, url=url,
                       elements=tuple(elements), text=text)


def _el(label, role="button", type_=""):
    from friday.human.perception import Element
    return Element(ref=label[:8], role=role, name=label, text=label,
                   attrs={"type": type_, "selector": ""})


class _FakeSurface:
    name = "browser"

    def __init__(self, pages):
        self.pages = list(pages)
        self.actions = []
        self.typed = {}

    def observe(self):
        return self.pages[0] if len(self.pages) == 1 \
            else self.pages.pop(0)

    def open(self, target):
        self.actions.append(("open", target))

    def click(self, element):
        self.actions.append(("click", element.label))

    def type_text(self, element, text, *, allow_submit_keys=False):
        self.actions.append(("type", element.label))
        self.typed[element.label] = text

    def press_key(self, key):
        self.actions.append(("key", key))


def _broker():
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    profile = Profile(user_name="Owner", autonomy_preset="limitless")
    return profile, CredentialBroker(profile, InMemoryBackend())


def test_passkey_outranks_google_button_and_password_form():
    from friday.signin import SignInExecutor, detect_state, \
        resolve_service
    spec = resolve_service("instagram")
    page = _obs("Use your passkey to sign in Continue with Google",
                [_el("Continue with Google")])
    assert detect_state(page, spec) == "passkey"
    pw_page = _obs("Use your passkey or password",
                   [_el("Username", "input", "text"),
                    _el("Password", "input", "password"),
                    _el("Log in")])
    assert detect_state(pw_page, spec) == "passkey"
    profile, broker = _broker()
    broker.store("instagram", "alice", "pw-123456",
                 origin="https://instagram.com")
    surface = _FakeSurface([pw_page])
    result = SignInExecutor(surface, broker, profile).sign_in(
        "instagram")
    assert result.status == "human_lane" and result.whatsapp_flag
    assert surface.typed == {}
    assert not any(a[0] == "click" for a in surface.actions)


def test_oauth_chooser_not_initiated_and_mismatched_redirect_refused():
    from friday.signin import SignInExecutor
    profile, broker = _broker()
    # Foreign OAuth flow on a vetted SSO host: never clicked.
    foreign = _obs(
        "Choose an account alice@example.com",
        [_el("alice@example.com")],
        url="https://accounts.google.com/o/oauth2/auth"
            "?client_id=evil-client"
            "&redirect_uri=https://evil.example/callback",
        title="Sign in")
    surface = _FakeSurface([foreign])
    result = SignInExecutor(surface, broker, profile).sign_in(
        "gmail", username="alice@example.com")
    assert result.status == "refused"
    assert not any(a[0] == "click" for a in surface.actions)
    # Even JARVIS-initiated, a redirect to a non-service host is
    # refused (client identity, not only account identity).
    surface = _FakeSurface([foreign, foreign])
    result = SignInExecutor(surface, broker, profile).sign_in(
        "gmail", username="alice@example.com",
        start_url="https://mail.google.com/")
    assert result.status == "refused"
    assert not any(a[0] == "click" for a in surface.actions)


# ---------------------------------------------------------------- surfaces
@pytest.mark.parametrize("target", [
    "http://10.0.0.5/", "http://172.16.0.9/", "http://172.31.0.9/",
    "http://192.168.1.1/admin", "http://0x7f000001/",
    "http://0177.0.0.1/", "http://127.000.0.1/", "http://0x7f.1/",
    "http://2130706433/", "http://2852039166/",
    "http://169.254.169.254/latest/", "http://[::1]/",
    "http://[fe80::1]/", "http://[::ffff:127.0.0.1]/",
    "http://100.64.0.1/", "http://router.local/",
    "http://metadata.google.internal/", "http://0/",
])
def test_ssrf_non_global_every_spelling_refused(target):
    from friday.human.surfaces import ssrf_refusal
    assert ssrf_refusal(target)


@pytest.mark.parametrize("target", [
    "https://example.com", "https://www.instagram.com/",
    "http://172.32.0.1/", "http://8.8.8.8/", "notepad",
])
def test_ssrf_global_allowed(target):
    from friday.human.surfaces import ssrf_refusal
    assert ssrf_refusal(target) is None


def test_browser_surface_own_tab_never_reuses_or_new_context():
    from friday.human.surfaces import BrowserSurface, \
        SurfaceUnavailable

    class Page:
        pass

    user_page = Page()

    class Context:
        pages = [user_page]

        def new_page(self):
            return Page()

    class Browser:
        contexts = [Context()]

        def new_context(self):
            raise AssertionError("new_context must never be used")

    class PW:
        class chromium:
            @staticmethod
            def connect_over_cdp(endpoint):
                return Browser()

    surface = BrowserSurface.connect_cdp(
        "http://127.0.0.1:9222", profile_label="Real profile",
        verify_fn=lambda endpoint: None,
        playwright_factory=lambda: PW())
    assert surface._page is not user_page
    assert surface._own_tab is True

    class EmptyBrowser:
        contexts = []

        def new_context(self):
            raise AssertionError("new_context must never be used")

    class EmptyPW:
        class chromium:
            @staticmethod
            def connect_over_cdp(endpoint):
                return EmptyBrowser()

    with pytest.raises(SurfaceUnavailable):
        BrowserSurface.connect_cdp(
            "http://127.0.0.1:9222", verify_fn=lambda e: None,
            playwright_factory=lambda: EmptyPW())


@pytest.mark.parametrize("target", [
    "file:///etc/passwd", "javascript:alert(1)",
    "data:text/html,hi", "chrome://settings", "about:config",
    "steam://run/1", "C:\\evil.exe", "\\\\server\\share\\x.pdf",
    "ms-settings:evil-page",
])
def test_composite_scheme_allowlist_no_desktop(target):
    from friday.wiring import CompositeSurface
    surface = CompositeSurface(browser=object(), desktop=None)
    with pytest.raises(RuntimeError):
        surface.open(target)


def test_type_text_submit_keys_refused():
    from friday.human.surfaces import BrowserSurface, \
        SurfaceUnavailable

    class Keyboard:
        typed = []

        def type(self, text):
            self.typed.append(text)

    class Page:
        keyboard = Keyboard()

    surface = BrowserSurface(Page())
    with pytest.raises(SurfaceUnavailable):
        surface.type_text(None, "hello\n")
    with pytest.raises(SurfaceUnavailable):
        surface.type_text(None, "hello\tworld")
    surface.type_text(None, "hello", allow_submit_keys=False)
    assert Page.keyboard.typed == ["hello"]

    from friday.windows.real_backends import send_unicode_text
    from friday.windows.uia import SurfaceUnavailable as WinUnavailable
    with pytest.raises(WinUnavailable):
        send_unicode_text("hi\n", ctypes_mod=object())


def test_executor_type_step_newline_refused_unless_allowed():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    from friday.profile import Profile, ProfileGate
    from friday.human.perception import Observation

    class Surface:
        name = "browser"

        def __init__(self):
            self.typed = []
            self.keys = []

        def observe(self):
            return Observation(
                surface="browser", title="Chat",
                url="https://example.com/",
                elements=(_el("Message", "textbox", "text"),),
                text="Message")

        def open(self, target):
            pass

        def click(self, element):
            pass

        def type_text(self, element, text):
            self.typed.append(text)

        def press_key(self, key):
            self.keys.append(key)

        def scroll(self, direction="down", amount=3):
            pass

        def screenshot(self):
            return "x"

    profile = Profile(user_name="T", autonomy_preset="limitless")
    surface = Surface()
    operator = HumanOperator(surface, ProfileGate(profile),
                             pace_seconds=0)
    result = operator.run("dm", "messaging", [RoutineStep(
        "type", "Message", text="hi\nthere", exact=True)])
    assert not result.ok
    assert surface.typed == [] and surface.keys == []
    result = operator.run("dm", "messaging", [RoutineStep(
        "type", "Message", text="hi\nthere", exact=True,
        allow_submit_keys=True)])
    assert surface.keys == ["Enter"]


# ---------------------------------------------------------------- windows
@pytest.mark.parametrize("target", [
    "\\\\server\\share\\x.pdf", "C:\\x.pdf:stream",
    "javascript:alert(1)", "steam://run/1", "C:\\evil.exe",
    "evil.lnk", "evil.py", "archive.zip",
    "ms-settings:evil", "notepad -p file",
    "http://192.168.0.1/", "-rf",
])
def test_shell_launch_validation_refused(target):
    from friday.windows.real_backends import shell_launch
    from friday.windows.uia import SurfaceUnavailable
    calls = []
    with pytest.raises(SurfaceUnavailable):
        shell_launch(target, shell_execute=lambda *a: calls.append(a) or 99)
    assert calls == []


@pytest.mark.parametrize("target", [
    "notepad", "Documents", "ms-settings:network-wifi",
    "https://example.com", "C:\\Users\\x\\report.pdf",
])
def test_shell_launch_validation_allowed(target):
    from friday.windows.real_backends import shell_launch
    calls = []
    out = shell_launch(
        target, shell_execute=lambda *a: calls.append(a) or 99)
    assert "opened" in out and calls[0][2] == target
    # Executable with exact approval naming the resolved path.
    out = shell_launch(
        "C:\\tools\\app.exe", approved_target="C:\\tools\\app.exe",
        shell_execute=lambda *a: 99)
    assert "opened" in out


def test_uia_password_value_never_exposed_and_window_gated():
    from friday.windows.uia import (
        FakeUiaBackend, SurfaceUnavailable, UiaAdapter, UiaElement,
        pattern_status)
    pw = UiaElement("Password", "Edit", value="hunter2",
                    is_password=True, patterns=("Value", "Text"))
    ok = UiaElement("OK", "Button", hwnd=1, runtime_id=(1,),
                    patterns=("Invoke", "Window"))
    adapter = UiaAdapter(backend=FakeUiaBackend([pw, ok]))
    tree = adapter.tree()
    assert tree[0].value is None
    assert "Text" not in tree[0].patterns
    assert pattern_status()["unbound"] == ["Text", "Grid",
                                           "Transform"]
    with pytest.raises(SurfaceUnavailable):
        adapter.find("")
    with pytest.raises(SurfaceUnavailable):
        adapter.act(ok, "Invoke")          # no fingerprint
    with pytest.raises(SurfaceUnavailable):
        adapter.act(ok, "Window",
                    observed_fingerprint=ok.fingerprint())
    assert "verified" in adapter.act(
        ok, "Window", observed_fingerprint=ok.fingerprint(),
        foreground_lane=True)
    with pytest.raises(SurfaceUnavailable):
        adapter.act(ok, "Text",
                    observed_fingerprint=ok.fingerprint())


def test_uia_real_backend_password_value_and_iid():
    from friday.windows.real_backends import (
        PywinautoUiaBackend, VirtualDesktopComBackend, _safe_value)
    assert VirtualDesktopComBackend.IID == \
        "{A5CD92FF-29BE-454C-8D04-D82879FB3F1B}"
    assert VirtualDesktopComBackend.IID != \
        VirtualDesktopComBackend.CLSID

    class Info:
        name = "Password"
        control_type = "Edit"
        handle = 7
        runtime_id = (7,)
        is_password = True

        class rectangle:
            left = top = 0

            @staticmethod
            def width():
                return 10

            @staticmethod
            def height():
                return 10

    class Ctrl:
        element_info = Info()

        def get_value(self):
            return "hunter2"

        def window_text(self):
            return "hunter2"

    assert _safe_value(Ctrl()) is None

    class Root:
        def descendants(self):
            return [Ctrl()]

    class Desktop:
        def active(self):
            return Root()

    backend = PywinautoUiaBackend(desktop_factory=lambda: Desktop())
    elements = backend.tree()
    assert elements[0].is_password and elements[0].value is None


def test_windows_operator_foreground_disturbed_honest():
    from friday.windows.operator import WindowsOperator
    from friday.windows.probes import Rung
    operator = WindowsOperator()
    # Foreground rung: announced, serialised, and disturbed=True.
    result = operator.run(
        "open notepad",
        {Rung.FOREGROUND: lambda: "opened via foreground"})
    if result.route is not None and result.ok:
        assert result.foreground_disturbed is True
    # Direct ladder shape regardless of matrix routing:
    from friday.windows.matrix import walk_ladder
    ladder = walk_ladder({Rung.FOREGROUND: lambda: "done"})
    assert ladder.ok and ladder.rung is Rung.FOREGROUND


def test_gmail_url_quoting_and_dedicated_no_relaunch():
    from friday.windows.chrome import ChromeBridge
    assert ChromeBridge.gmail_url("a/b#c d") == \
        "https://mail.google.com/mail/u/0/#search/a%2Fb%23c%20d"
    source = Path("friday/windows/chrome.py").read_text(encoding="utf-8")
    assert "already" in source and "not relaunched" in source


# ---------------------------------------------------------------- terminal
def _runner(tmp_path):
    from friday.terminal.runner import TerminalRunner
    return TerminalRunner(tmp_path)


@pytest.mark.parametrize("argv", [
    ["powershell", "-Command", "Get-Date & calc"],
    ["powershell", "-Command", "Get-Date || calc"],
    ["powershell", "-Command", "Get-Date\ncalc"],
    ["powershell", "-Command", "Get-Content .env"],
    ["powershell", "-Command",
     r"Get-ItemProperty HKLM:\Software\Microsoft"],
    ["powershell", "-Command", "Select-String -Path ../x.txt hi"],
    ["git", "diff", "--no-index", "/etc/passwd", "/dev/null"],
    ["git", "show", "HEAD:.env"],
    ["git", "blame", "/etc/passwd"],
    ["gitleaks", "detect", "--source", "/etc"],
    ["gitleaks", "detect", "--config", "x.toml"],
    ["curl", "-K", "cfg.txt", "https://example.com"],
    ["curl", "--cert", "c.pem", "https://example.com"],
    ["curl", "https://0x7f000001/"],
])
def test_terminal_escapes_refused(tmp_path, argv):
    assert _runner(tmp_path).classify(argv).level == "refused"


@pytest.mark.parametrize("argv", [
    ["date", "010112002027"], ["hostname", "newname"],
    ["cargo", "metadata"], ["npm", "view", "react"],
    ["winget", "search", "git"], ["ipconfig", "/release"],
    ["trivy", "image", "alpine"],
])
def test_terminal_write_or_network_forms_approval(tmp_path, argv):
    assert _runner(tmp_path).classify(argv).level == "approval"


@pytest.mark.parametrize("argv", [
    ["powershell", "-Command", "Get-Process | Select-Object Name"],
    ["powershell", "-Command", "Get-Content notes.txt"],
    ["git", "diff", "--no-index", "a.txt", "b.txt"],
    ["git", "log", "--oneline", "-5"], ["date"], ["hostname"],
    ["trivy", "fs", "."], ["npm", "list"],
])
def test_terminal_safe_reads_still_safe(tmp_path, argv):
    assert _runner(tmp_path).classify(argv).level == "safe_read"


# ---------------------------------------------------------------- files
def test_file_operator_overwrite_undo_journal(tmp_path):
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    src = tmp_path / "a.txt"
    dst = tmp_path / "b.txt"
    src.write_text("one")
    dst.write_text("existing")
    operator = FileOperator(journal_path=tmp_path / "journal.jsonl",
                            recycle_dir=tmp_path / "bin")
    with pytest.raises(SurfaceUnavailable):
        operator.copy(src, dst)
    with pytest.raises(SurfaceUnavailable):
        operator.move(src, dst)
    dst.unlink()
    operator.copy(src, dst)
    dst.write_text("changed since copy")
    with pytest.raises(SurfaceUnavailable):
        operator.undo_last()               # would destroy newer work
    assert dst.read_text(encoding="utf-8") == "changed since copy"
    dst.write_text("one")
    assert "undid copy" in operator.undo_last()
    assert not dst.exists()
    # Undo state persisted across reconstruction.
    again = FileOperator(journal_path=tmp_path / "journal.jsonl",
                         recycle_dir=tmp_path / "bin")
    assert again.undo_last() == "nothing to undo"
    # Recycle names unique within the same second.
    operator.recycle(src)
    src.write_text("two")
    operator.recycle(src)
    assert len(list((tmp_path / "bin").iterdir())) == 2
    # Corrupt journal line quarantined, construction survives.
    journal = tmp_path / "journal.jsonl"
    journal.write_text(journal.read_text(encoding="utf-8") + "{corrupt\n")
    healed = FileOperator(journal_path=journal,
                          recycle_dir=tmp_path / "bin")
    assert healed.quarantined_journal_lines == ["{corrupt"]
    assert healed.journal


def test_hardening_symlink_manifest_duplicates(tmp_path):
    from friday.hardening.core import backup_profile, restore_profile
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "profile.toml").write_text('user_name = "Alex"\n')
    (profile / "memory.db").write_bytes(b"sqlite-ish")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret")
    (profile / "link.txt").symlink_to(outside)
    dest = tmp_path / "backup.zip"
    out = backup_profile(profile, dest)
    assert out["status"] == "ok"
    assert any("symlink" in s for s in out["skipped"])
    assert out["personal_data_files"] == ["memory.db"]
    with zipfile.ZipFile(dest) as archive:
        assert "link.txt" not in archive.namelist()
    restored = restore_profile(dest, tmp_path / "restored")
    assert restored["status"] == "ok" and restored["manifest_verified"]
    # Manifest-less refused without explicit approval.
    plain = tmp_path / "plain.zip"
    with zipfile.ZipFile(plain, "w") as archive:
        archive.writestr("ok.txt", "fine")
    assert restore_profile(plain, tmp_path / "r2")["status"] == \
        "refused"
    # Duplicate + case-collision + ADS + reserved quarantined.
    hostile = tmp_path / "hostile.zip"
    with zipfile.ZipFile(hostile, "w") as archive:
        archive.writestr("a.txt", "one")
        archive.writestr("A.txt", "two")
        archive.writestr("b.txt:stream", "ads")
        archive.writestr("CON.txt", "reserved")
        archive.writestr("a.txt", "dup")
    out = restore_profile(hostile, tmp_path / "r3",
                          allow_manifestless=True)
    assert out["restored"] == ["a.txt"]
    assert len(out["quarantined"]) == 4


# ---------------------------------------------------------------- abilities
def test_abilities_duplicate_rejected_and_readiness():
    from friday.abilities.registry import Ability, AbilityRegistry
    registry = AbilityRegistry(
        which=lambda name: f"/usr/bin/{name}",
        runner=lambda argv: (0, "ffmpeg version 7.0 --enable-gpl"
                             if "ffmpeg" in argv[0]
                             else "8.18.0"))
    ffmpeg = registry.status("ffmpeg")
    assert ffmpeg["state"] == "present_unverified"
    assert ffmpeg["ready"] is False
    assert "GPL" in ffmpeg["detail"]
    gitleaks = registry.status("gitleaks")
    assert gitleaks["state"] == "ready" and gitleaks["verified"]
    with pytest.raises(ValueError):
        registry.register(Ability(
            "ffmpeg", "dup", "dup", "MIT", "files", "external",
            binary="ffmpeg"))
    with pytest.raises(ValueError):
        registry.register(Ability(
            "innocent", "x", "x", "MIT", "files", "external",
            binary="groq"))
    with pytest.raises(ValueError):
        registry.register(Ability(
            "innocent2", "x", "x", "AGPL-3.0", "files", "python",
            module="innocent2"))
    wrong = AbilityRegistry(
        which=lambda name: f"/usr/bin/{name}",
        runner=lambda argv: (0, "7.0.0"))
    assert wrong.status("gitleaks")["state"] == \
        "present_unverified"


# ---------------------------------------------------------------- autostart
def test_autostart_injection_and_validation(tmp_path):
    from friday.daemon.autostart import (
        AutostartSpec, default_spec, install_script_ps1, task_xml,
        uninstall_script_ps1)
    for bad in (AutostartSpec(command="x", task_name="a'b"),
                AutostartSpec(command="x", delay_s=-1),
                AutostartSpec(command="x", restart_count=-1),
                AutostartSpec(command="x", restart_interval_min=0)):
        with pytest.raises(ValueError):
            task_xml(bad)
    with pytest.raises(ValueError):
        uninstall_script_ps1("x'; calc; '")
    spec = default_spec(tmp_path, profile_dir=tmp_path / 'a"b')
    assert '\\"' in spec.arguments
    script = install_script_ps1(spec)
    assert "@'\n" not in script and "'@" not in script
    assert "LeastPrivilege" in task_xml(spec)
    assert "InteractiveToken" in task_xml(spec)


# ---------------------------------------------------------------- DM TTL
def test_dm_ttl_expiry_clears_only_own_draft(tmp_path):
    from tests.friday.test_prod_gate_integration import (
        _FakeOperator, _dm_engine)
    operator = _FakeOperator(pre_ok=True)
    engine = _dm_engine(tmp_path, operator)
    out = engine.handle("message jasleen on instagram saying hi",
                        session="dm")
    assert out["status"] == "confirm"
    pending = engine._pending["dm"]
    pending.created -= 10000               # past PENDING_TTL_S
    out = engine.handle("what time is it", session="dm")
    keys = [c[0] for c in operator.calls]
    assert any(k.endswith(":clear") for k in keys)
    assert not any(k.endswith(":send") for k in keys)
    assert "expired" in out["answer"]
    # User-draft case: pre-open refused, expiry clears nothing.
    operator2 = _FakeOperator(pre_ok=False)
    engine2 = _dm_engine(tmp_path / "second", operator2)
    engine2.handle("message jasleen on instagram saying hi",
                   session="dm")
    engine2._pending["dm"].created -= 10000
    engine2.handle("what time is it", session="dm")
    assert not any(c[0].endswith(":clear")
                   for c in operator2.calls)


def test_submit_guard_message_names_window(tmp_path):
    from friday.human.executor import SubmitGuard
    guard = SubmitGuard(ttl_s=600)
    assert guard.ttl_s == 600
    source = Path("friday/human/executor.py").read_text(encoding="utf-8")
    assert "within the last" in source
    assert "wait for the window to expire" in source


def test_verification_wall_rename_no_solver():
    assert not Path("friday/capabilities/captcha_solver.py").exists()
    from friday.capabilities.verification_wall import \
        wait_for_human_verification
    assert wait_for_human_verification(None) is False
    source = Path("friday/capabilities/web_agent.py").read_text(encoding="utf-8")
    assert "captcha_solver" not in source
    assert "attempt_captcha" not in source


def test_notice_regenerated_honest():
    notice = Path("NOTICE.md").read_text(encoding="utf-8")
    assert "faster-whisper" not in notice
    assert "stdlib-only" not in notice
    assert "dedicated JARVIS profile + dedicated" not in notice
    assert "python-telegram-bot" in notice
    assert "LGPL-3.0" in notice
    assert "windows python lock" in notice.lower()
    assert "requirements-lock-linux.txt" in notice
    for package in ("fastapi", "playwright", "pywin32", "keyring"):
        assert package in notice
