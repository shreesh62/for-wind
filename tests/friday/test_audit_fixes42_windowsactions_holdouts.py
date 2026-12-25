"""Audit-fixes42 windows/actions residual holdouts (fakes only)."""
import asyncio
import os
from types import SimpleNamespace

import pytest

SECRET = "supersecretvalue123456"


def test_result_secret_labelled_metadata_redacted():
    from friday.actions.result import ActionResult
    r = ActionResult.success(action="x", metadata={
        "api_key": SECRET, "password": SECRET,
        "nested": {"accessToken": SECRET},
        "items": [{"token": SECRET}], "token_count": 3})
    d = r.to_dict()
    assert SECRET not in str(d)
    assert d["metadata"]["token_count"] == 3


def test_result_cleaned_key_collision_keeps_do_not_retry():
    from friday.actions.result import ActionResult
    r = ActionResult.failed(action="x", error="e", metadata={
        "do_not_retry": True, "do_not_retry ": False})
    assert r.metadata["do_not_retry"] is True
    assert r.to_dict()["metadata"]["do_not_retry"] is True


def test_evidence_mutated_hash_types_not_evidence():
    from friday.actions.result import ActionEvidence
    e = ActionEvidence()
    e.before_hash, e.after_hash = 123, 456
    assert e.has_evidence is False


def test_success_with_error_is_not_success():
    from friday.actions.result import ActionResult
    r = ActionResult.success(action="x", error="boom")
    assert r.is_success is False and "boom" in (r.error or "")


def test_target_mutated_hint_and_fractional_coords():
    from friday.actions.target import Target
    t = Target(text="hi")
    object.__setattr__(t, "text", 123)
    assert t.has_semantic_hint is False
    with pytest.raises(ValueError):
        Target(coordinates=(10.9, 20))


def test_validate_typed_text_and_index():
    from friday.actions.adapters._validate import (
        valid_index, valid_typed_text)
    assert valid_typed_text("hi\nsend") is False
    assert valid_typed_text("café", ascii_only=True) is False
    assert valid_typed_text("café") is True
    assert valid_index(-1, 3) is None
    assert valid_index(True, 3) is None
    assert valid_index(2, 3) == 2


def _ws(**kw):
    base = dict(browser_connected=True, browser_elements=[],
                ui_elements=[], ocr_regions=[],
                focused_element=None, cursor_position=(0, 0))
    base.update(kw)
    return SimpleNamespace(**base)


def test_browser_adapter_negative_index_and_password_text():
    from friday.actions.adapters.browser import BrowserAdapter
    from friday.actions.target import Target
    els = [SimpleNamespace(text="Go", selector="", role="button",
                           clickable=True, bbox=None,
                           is_password=False),
           SimpleNamespace(text="Go2", selector="", role="button",
                           clickable=True, bbox=None,
                           is_password=False)]
    ad = BrowserAdapter(SimpleNamespace())
    t = Target(text="Go")
    object.__setattr__(t, "index", -1)
    assert ad.resolve_element(t, _ws(browser_elements=els)) is None
    pw = SimpleNamespace(text=SECRET, selector="", role="textbox",
                         clickable=True, bbox=None, is_password=True)
    assert ad.resolve_element(
        Target(text=SECRET), _ws(browser_elements=[pw])) is None


def test_browser_double_click_ambiguous_refuses():
    from friday.actions.adapters.browser import BrowserAdapter
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    clicks = []

    class Loc:
        @property
        def first(self):
            return self

        async def count(self):
            return 2

        async def dblclick(self, **kw):
            clicks.append(1)

    page = SimpleNamespace(
        url="https://example.com",
        get_by_text=lambda *a, **k: Loc())
    def _submit(coro):
        box = {}

        def run():
            try:
                box["value"] = asyncio.run(coro)
            except BaseException as exc:
                box["error"] = exc
        import threading
        t = threading.Thread(target=run)
        t.start()
        t.join()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    ctrl = SimpleNamespace(
        _page=page, last_error=None, _error=None,
        current_url=lambda: page.url, _submit=_submit)
    el = ResolvedElement(text="Go", source=PerceptionSource.BROWSER,
                         priority=100, confidence=0.9,
                         clickable=True, bbox=(0, 0, 10, 10),
                         raw_element=None)
    res = asyncio.run(BrowserAdapter(ctrl).double_click(el))
    assert res.is_success is False and clicks == []
    assert res.metadata.get("do_not_retry") is True


def test_desktop_password_not_matched_and_focus_ambiguous(monkeypatch):
    from friday.actions.adapters import desktop as mod
    from friday.actions.target import Target
    el = SimpleNamespace(text=SECRET, control_type="Edit",
                         automation_id="", is_password=True,
                         bbox=SimpleNamespace(x=0, y=0, width=10,
                                              height=10),
                         confidence=0.9)
    ad = mod.DesktopAdapter()
    assert ad.resolve_element(
        Target(text=SECRET), _ws(ui_elements=[el])) is None
    wins = [SimpleNamespace(title="Doc - A", isMinimized=False,
                            restore=lambda: None,
                            activate=lambda: None),
            SimpleNamespace(title="Doc - B", isMinimized=False,
                            restore=lambda: None,
                            activate=lambda: None)]
    monkeypatch.setattr(mod, "pyautogui", SimpleNamespace(
        getWindowsWithTitle=lambda title: wins))
    res = asyncio.run(ad.focus_window(Target(window_title="Doc")))
    assert res.is_success is False
    assert res.error_category == "ambiguous"


def test_desktop_type_newline_refused_and_clipboard_restored(monkeypatch):
    from friday.actions.adapters import desktop as mod
    ad = mod.DesktopAdapter()
    res = asyncio.run(ad.type_text("hi\nsend"))
    assert res.is_success is False
    copied = []
    _clip = {"value": "original-clip"}

    def _copy(text):
        copied.append(text)
        _clip["value"] = text

    fake_clip = SimpleNamespace(
        paste=lambda: _clip["value"], copy=_copy)
    monkeypatch.setitem(__import__("sys").modules, "pyperclip",
                        fake_clip)
    monkeypatch.setattr(mod, "pyautogui", SimpleNamespace(
        hotkey=lambda *a: None))
    res = asyncio.run(ad.type_text("café"))
    assert res.is_success is True
    assert copied == ["café", "original-clip"]


def test_vision_text_not_seen_no_coordinate_fallback():
    from friday.actions.adapters.vision import VisionAdapter
    from friday.actions.target import Target
    ad = VisionAdapter()
    t = Target(text="Missing", coordinates=(10, 10))
    assert ad.can_handle(t, _ws()) is False
    assert ad.resolve_element(t, _ws()) is None
    res = asyncio.run(ad.type_text("café"))
    assert res.is_success is False


def test_desktop_actions_unobserved_window_unresolved(monkeypatch):
    from friday.actions.adapters import desktop_actions as mod
    from friday.actions.target import Target
    monkeypatch.setattr(mod, "pyautogui", SimpleNamespace(
        getWindowsWithTitle=lambda title: []))
    ad = mod.DesktopActionsAdapter()
    placeholder = ad.resolve_element(
        Target(window_title="Nope"), _ws())
    assert placeholder is not None
    assert placeholder.confidence == 0.0
    # Semantic target must not be blocked by the placeholder.
    assert ad.resolve_element(
        Target(text="Submit", window_title="Nope"), _ws()) is None
    bad = Target(text="x")
    object.__setattr__(bad, "coordinates", (10 ** 30, 0))
    assert ad.can_handle(bad, _ws()) is False


def test_file_tool_hardlink_overwrite_refused(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=tmp_path)
    assert tool.create_file("a.txt", "one").is_success is True
    os.link(tmp_path / "a.txt", tmp_path / "b.txt")
    res = tool.create_file("a.txt", "two", approved=True)
    assert res.is_success is False
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "one"


def test_file_tool_created_identity_recreated_file(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=tmp_path)
    assert tool.create_file("a.txt", "one").is_success is True
    (tmp_path / "a.txt").unlink()
    (tmp_path / "a.txt").write_text("user version", encoding="utf-8")
    res = tool.create_file("a.txt", "overwrite")
    assert res.is_success is False
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "user version"


def test_file_tool_secret_dir_and_names_and_lossy(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=tmp_path)
    (tmp_path / "credentials").mkdir()
    (tmp_path / "credentials" / "notes.txt").write_text(SECRET, encoding="utf-8")
    assert tool.read_file("credentials/notes.txt").is_success is False
    (tmp_path / "cookies.txt").write_text(SECRET, encoding="utf-8")
    assert tool.read_file("cookies.txt").is_success is False
    (tmp_path / "bin.txt").write_bytes(b"ok\xff\xfe")
    res = tool.read_file("bin.txt")
    assert res.is_success is True and res.evidence.raw["lossy"] is True
    assert "lossy" in res.message


def test_shell_nested_symlink_copy_refused_pre_mutation(tmp_path):
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("a", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text(SECRET, encoding="utf-8")
    os.symlink(outside, src / "link.txt")
    with pytest.raises(SurfaceUnavailable):
        FileOperator().copy(src, tmp_path / "dst")
    assert not (tmp_path / "dst").exists()


def test_shell_undo_never_skips_newest(tmp_path):
    from friday.windows.shell import FileOperator, JournalEntry, \
        tree_fingerprint
    old = tmp_path / "old.txt"
    old.write_text("a", encoding="utf-8")
    op = FileOperator()
    op.journal = [
        JournalEntry("copy", str(tmp_path / "s"), str(old),
                     tree_fingerprint(old)),
        JournalEntry("move", str(tmp_path / "n"),
                     str(tmp_path / "gone"), "x" * 64)]
    from friday.windows.uia import SurfaceUnavailable
    with pytest.raises(SurfaceUnavailable):
        op.undo_last()
    assert old.exists()


def test_shell_journal_to_dict_mutation_and_launch_failure():
    from friday.windows.shell import JournalEntry, launch
    from friday.windows.uia import SurfaceUnavailable
    e = JournalEntry("copy", "x" * 5000, at="bad", undone="false")
    d = e.to_dict()
    assert len(d["source"]) <= 4096 and d["at"] == 0.0
    assert d["undone"] is False
    with pytest.raises(SurfaceUnavailable):
        launch("Documents", runner=lambda t: "failed: nope")


def test_matrix_payment_synonyms_and_failure_evidence():
    from friday.windows.matrix import (
        HumanLaneReason, needs_human_lane, walk_ladder)
    from friday.windows.probes import Rung
    assert needs_human_lane("make the payment") is \
        HumanLaneReason.PAYMENT
    assert needs_human_lane("purchase the item") is \
        HumanLaneReason.PAYMENT
    result = walk_ladder({
        Rung.OFFICIAL_API: lambda: "failed: nope",
        Rung.UI_TREE: lambda: "evidence: done"})
    assert result.ok is True and result.rung is Rung.UI_TREE
    result = walk_ladder({
        Rung.OFFICIAL_API: lambda: "unknown outcome",
        Rung.UI_TREE: lambda: "evidence: done"})
    assert result.ok is False


def test_delivery_mutation_snapshot_and_verify_failure():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest)
    req = DeliveryRequest(channel=DeliveryChannel.MESSAGE,
                          recipient="A", body="hello")
    sent = []

    def confirm(preview):
        req.body = "MUTATED"
        req.recipient = "B"
        return True

    def send(request):
        sent.append((request.recipient, request.body))
        return True

    gate = DeliveryGate(confirm_fn=confirm, send_fn=send,
                        verify_fn=lambda r: "not sent")
    result = gate.deliver(req)
    assert sent == [("A", "hello")]
    assert result.success is False


def test_delivery_header_injection_and_truncated_preview():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest)
    gate = DeliveryGate(confirm_fn=lambda p: True,
                        send_fn=lambda r: True)
    bad = DeliveryRequest(channel=DeliveryChannel.EMAIL,
                          recipient="a@x\nBcc: evil@x", body="hi")
    assert gate.deliver(bad).success is False
    long = DeliveryRequest(channel=DeliveryChannel.MESSAGE,
                           recipient="A", body="x" * 900)
    result = gate.deliver(long)
    assert result.success is False and "truncate" in result.reason


def test_primitives_timeout_enforced_and_contradictory_success():
    from friday.actions import primitives
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.result import ActionResult
    from friday.actions.target import Target
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource

    class Slow:
        name = "slow"
        priority = 10

        def can_handle(self, t, ws):
            return True

        def resolve_element(self, t, ws):
            return ResolvedElement(
                text="Go", source=PerceptionSource.UIA,
                priority=10, confidence=1.0, clickable=True,
                bbox=(0, 0, 1, 1), raw_element=None)

        async def click(self, element):
            await asyncio.sleep(1)
            return ActionResult.success(action="click")

    old = primitives._resolver
    primitives._resolver = AdapterResolver([Slow()])
    try:
        res = asyncio.run(primitives.click(
            Target(text="Go"), _ws(), timeout_ms=20))
    finally:
        primitives._resolver = old
    assert res.is_success is False
    assert res.metadata.get("do_not_retry") is True


def test_primitives_cursor_huge_and_navigate_bare_host():
    from friday.actions import primitives
    res = asyncio.run(primitives.scroll(
        "down", 1, _ws(browser_connected=False,
                       cursor_position=(10 ** 30, 0))))
    assert res.is_success is False  # no crash, no fabricated coords


def test_system_open_file_ads_and_dry_run_env(monkeypatch, tmp_path):
    from friday.actions.system import SystemActions
    res = SystemActions().open_file("notes.txt:evil")
    assert res.is_success is False
    monkeypatch.setenv("FRIDAY_DRY_RUN", "true")
    res = SystemActions().launch_app("notepad")
    assert res.is_success is True and res.metadata.get("dry_run") is True


def test_chrome_gmail_query_not_truncated():
    from friday.windows.chrome import ChromeBridge
    with pytest.raises(ValueError):
        ChromeBridge.gmail_url("x" * 2001)


def test_browser_actions_failure_statuses():
    from friday.actions.primitives import _explicit_failure
    for status in ("cancelled", "refused", "unknown", "partial"):
        assert _explicit_failure(
            {"ok": True, "status": status}) is not None
