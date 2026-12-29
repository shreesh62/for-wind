"""Audit-fixes36 windows/actions smallest-residual holdouts (VM fakes only)."""
import os

import pytest

SECRET = "hunter2-secret-value"


# --- resolver: corrupt exclude must not re-route to a failed adapter ---
def test_resolver_corrupt_exclude_refuses():
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.target import Target

    class A:
        name = "a"
        priority = 10

        def can_handle(self, t, w):
            return True

        def resolve_element(self, t, w):
            return object()

    r = AdapterResolver([A()])
    t = Target(text="x")
    assert r.resolve(t, None, exclude=["a"]) is None
    for bad in ({"a": 1}, 123, (x for x in ["a"]), [None], [123]):
        assert r.resolve(t, None, exclude=bad) is None, bad


# --- notify ---


# --- packages ---


# --- devices typed fields ---


# --- office exact read-back ---


# --- capture ---


# --- input paste takeover ---


# --- delivery ---
def test_delivery_preview_truncation_named():
    from friday.actions.delivery import DeliveryChannel, DeliveryRequest
    req = DeliveryRequest(
        DeliveryChannel.POST, recipient="r" * 500, subject="s" * 500,
        body="b" * 800, app="a" * 100,
        attachments=["p" * 200] * 10)
    preview = req.preview()
    # Fields exactly at their caps: nothing truncated, and
    # the whole preview is under the 4000 cap.
    assert len(preview) == 3965
    assert "truncated" not in preview
    assert [len(line) for line in preview.splitlines()] == [
        111, 504, 509, 2031, 5, 800]
    # Over-cap fields name their truncation exactly.
    over = DeliveryRequest(
        DeliveryChannel.POST, recipient="r" * 501,
        subject="s" * 600, body="b" * 900, app="a" * 101,
        attachments=["p" * 201] * 11).preview()
    assert "…[truncated 1 chars]" in over
    assert "…[truncated 100 chars]" in over
    assert "(+1 more)" in over
    assert len(over) <= 4000


# --- UIA ---
def test_uia_fingerprint_full_name_not_truncated_prefix():
    from friday.windows.uia import UiaElement
    a = UiaElement(name="x" * 200 + "A", hwnd=1)
    b = UiaElement(name="x" * 200 + "B", hwnd=1)
    assert a.fingerprint() != b.fingerprint()
    assert SECRET not in UiaElement(name=SECRET, hwnd=1).fingerprint()


# --- win32 ---
def test_win32_duplicate_hwnd_and_empty_monitors_refused():
    from friday.windows.uia import SurfaceUnavailable
    from friday.windows.win32 import Win32Adapter, WindowInfo

    class B:
        windows = [WindowInfo(1, "a"), WindowInfo(1, "b")]
        monitors = []

        def list_windows(self):
            return self.windows

    ad = Win32Adapter(backend=B())
    with pytest.raises(SurfaceUnavailable):
        ad.windows()
    with pytest.raises(SurfaceUnavailable):
        ad.monitors()


def test_win32_move_wrong_rect_evidence_refused():
    from friday.windows.uia import SurfaceUnavailable
    from friday.windows.win32 import Win32Adapter

    class B:
        def move(self, hwnd, rect):
            return "window rect read-back: (0, 0, 1, 1)"

    with pytest.raises(SurfaceUnavailable):
        Win32Adapter(backend=B()).move_window(1, (0, 0, 200, 200))


# --- matrix ladder landed-unknown ---
def test_walk_ladder_outcome_unknown_stops_escalation():
    from friday.windows.matrix import Rung, walk_ladder
    from friday.windows.uia import SurfaceUnavailable
    calls = []

    def first():
        calls.append("first")
        raise SurfaceUnavailable(
            "paste outcome unknown; do not re-paste blindly")

    def second():
        calls.append("second")
        return "evidence"

    r = walk_ladder({Rung.OFFICIAL_API: first, Rung.UI_TREE: second})
    assert r.ok is False and calls == ["first"]


def test_walk_ladder_unknown_evidence_not_ok():
    from friday.windows.matrix import Rung, walk_ladder
    calls = []
    r = walk_ladder({
        Rung.OFFICIAL_API: lambda: "outcome unknown, do not retry",
        Rung.UI_TREE: lambda: calls.append(1) or "evidence"})
    assert r.ok is False and calls == []


# --- shell file operator ---
def test_shell_copy_destination_inside_source_refused(tmp_path):
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("hi", encoding="utf-8")
    with pytest.raises(SurfaceUnavailable):
        FileOperator().copy(src, src / "copy")
    assert not (src / "copy").exists()


def test_shell_copy_overwrite_symlink_refused(tmp_path):
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    src = tmp_path / "a.txt"
    src.write_text("new", encoding="utf-8")
    victim = tmp_path / "victim.txt"
    victim.write_text("old", encoding="utf-8")
    dest = tmp_path / "dest.txt"
    dest.symlink_to(victim)
    with pytest.raises(SurfaceUnavailable):
        FileOperator().copy(src, dest, overwrite=True)
    assert victim.read_text(encoding="utf-8") == "old"


def test_shell_recycle_ancestor_of_recycle_dir_refused(tmp_path):
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    src = tmp_path / "src"
    (src / "recycle").mkdir(parents=True)
    (src / "a.txt").write_text("hi", encoding="utf-8")
    with pytest.raises(SurfaceUnavailable):
        FileOperator(recycle_dir=src / "recycle").recycle(src)
    assert (src / "a.txt").exists()


def test_shell_tree_fingerprint_symlink_to_dir_is_link(tmp_path):
    from friday.windows.shell import tree_fingerprint
    d1 = tmp_path / "d1"
    d2 = tmp_path / "d2"
    for d in (d1, d2):
        d.mkdir()
        (d / "a.txt").write_text("same", encoding="utf-8")
    l1 = tmp_path / "l1"
    l2 = tmp_path / "l2"
    l1.symlink_to(d1, target_is_directory=True)
    l2.symlink_to(d2, target_is_directory=True)
    assert tree_fingerprint(l1) != tree_fingerprint(l2)


def test_shell_launch_document_symlink_to_exe_refused(
        tmp_path, monkeypatch):
    from friday.windows.shell import validate_launch_target
    from friday.windows.uia import SurfaceUnavailable
    exe = tmp_path / "evil.exe"
    exe.write_text("x", encoding="utf-8")
    doc = tmp_path / "notes.txt"
    doc.symlink_to(exe)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SurfaceUnavailable):
        validate_launch_target("notes.txt")


# --- windows system ---


# --- audio status errors ---
def test_audio_status_corrupt_errors_not_clean():
    from friday.windows.audio import AudioAdapter, MediaState

    class B:
        media = MediaState()

        def status(self):
            return {"volume": 50, "muted": False,
                    "errors": "boom"}

        def now_playing(self, prefer_app=""):
            return MediaState()

    out = AudioAdapter(backend=B()).status()
    assert out["errors"]  # unknown, never a clean empty list


# --- action result ---
def test_action_result_to_dict_preserves_do_not_retry():
    from friday.actions.result import ActionResult
    r = ActionResult.failed(
        action="send", error="outcome unknown",
        metadata={"landed_unknown": True, "do_not_retry": True})
    d = r.to_dict()
    assert d["metadata"]["landed_unknown"] is True
    assert d["metadata"]["do_not_retry"] is True


def test_action_evidence_text_disappeared_counts_and_mutated_status():
    from friday.actions.result import ActionEvidence, ActionResult
    assert ActionEvidence(
        text_disappeared="spinner").has_evidence is True
    r = ActionResult.success(action="x")
    r.status = "corrupt"
    d = r.to_dict()  # must not crash / claim success
    assert d["success"] is False and d["status"] == "failed"


# --- actions system ---
def test_open_file_executable_refused(tmp_path, monkeypatch):
    import friday.actions.system as system
    exe = tmp_path / "evil.exe"
    exe.write_text("x", encoding="utf-8")
    called = []
    monkeypatch.setattr(os, "startfile",
                        lambda p: called.append(p), raising=False)
    res = system.SystemActions().open_file(str(exe))
    assert res.is_success is False and called == []


def test_focus_window_ambiguous_refused(monkeypatch):
    import friday.actions.system as system

    class W:
        def __init__(self, title):
            self.title = title
            self.isMinimized = False
            self.activated = False

        def activate(self):
            self.activated = True

    wins = [W("Doc - a"), W("Doc - b")]
    import types
    monkeypatch.setattr(
        system, "pyautogui",
        types.SimpleNamespace(getWindowsWithTitle=lambda t: wins))
    res = system.SystemActions().focus_window("Doc")
    assert res.is_success is False
    assert not any(w.activated for w in wins)


# --- file tool ---
def test_file_tool_allowed_roots_generator_bounded(tmp_path):
    from friday.actions.file_tool import FileTool
    consumed = []

    def gen():
        for i in range(10000):
            consumed.append(i)
            yield tmp_path / f"r{i}"

    FileTool(output_dir=tmp_path / "out", allowed_roots=gen())
    assert len(consumed) == 32


def test_file_tool_hardlinked_secret_not_read(tmp_path):
    from friday.actions.file_tool import FileTool
    out = tmp_path / "out"
    out.mkdir()
    secret = out / ".env"
    secret.write_text(SECRET, encoding="utf-8")
    link = out / "notes.txt"
    os.link(secret, link)
    res = FileTool(output_dir=out).read_file("notes.txt")
    assert res.is_success is False
    assert SECRET not in res.message


# --- url resolve ---
@pytest.mark.parametrize("target", [
    "example.com..", "https://example.com../x",
    "example\u200b.com", "https://example.com/\u202e",
])
def test_url_resolve_corrupt_host_spellings(target):
    from friday.actions.url_resolve import resolve_target_url
    assert resolve_target_url(target) is None


# --- STA timeout landed-unknown ---


# --- chrome dedicated symlink confinement ---
def test_chrome_dedicated_symlink_escape_refused(tmp_path):
    from friday.windows.chrome import ChromeBridge
    from friday.windows.uia import SurfaceUnavailable
    profile = tmp_path / "profile"
    profile.mkdir()
    elsewhere = tmp_path / "real-profile"
    elsewhere.mkdir()
    (profile / "chrome-jarvis").symlink_to(
        elsewhere, target_is_directory=True)
    bridge = ChromeBridge(
        profile_dir=profile,
        connector=lambda mode: (_ for _ in ()).throw(
            AssertionError("connector must not run")))
    with pytest.raises(SurfaceUnavailable):
        bridge.connect_dedicated_profile(explicit_fallback=True)


# --- probes to_dict bounded/redacted ---
def test_capability_to_dict_bounded_and_redacted():
    from friday.windows.probes import Capability, Rung
    cap = Capability("x" * 5000, True, Rung.OFFICIAL_API,
                     detail=f"password={SECRET}", binding="b" * 5000)
    d = cap.to_dict()
    assert len(d["name"]) == 200
    assert d["detail"] == "password=[redacted]"
    assert len(d["binding"]) == 200
    assert d["available"] is True
