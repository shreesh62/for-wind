"""Audit-fixes45 windows/actions residual holdouts (fakes only)."""
import asyncio
import os
from types import SimpleNamespace

import pytest

SECRET = "zxqv-9876-plain"


def test_result_contradictory_success_never_success():
    from friday.actions.result import (
        ActionEvidence, ActionResult, ActionStatus)
    r = ActionResult(status=ActionStatus.SUCCESS, action_type="click",
                     error="boom",
                     evidence=ActionEvidence(state_changed=True))
    assert r.is_success is False and r.verified is False
    d = r.to_dict()
    assert d["success"] is False and d["verified"] is False
    assert d["status"] != "success" and "boom" in d["error"]
    # Mutation after construction revalidates too.
    r2 = ActionResult.failed(action="x", error="boom")
    r2.status = ActionStatus.SUCCESS
    assert r2.is_success is False and r2.to_dict()["success"] is False
    # Explicit failure verdicts in metadata beside success.
    for meta in ({"ok": False}, {"success": False},
                 {"failed": True}, {"error": "boom"}):
        r3 = ActionResult.success(action="x", metadata=meta)
        assert r3.is_success is False, meta
        assert r3.to_dict()["success"] is False, meta
    # Pinned: dispatched-unmeasured success carries verified=False
    # metadata and stays success (never verified).
    r4 = ActionResult.success(
        action="x", metadata={"verified": False, "landed": True,
                              "do_not_retry": True})
    assert r4.is_success is True and r4.verified is False


def test_result_flags_strict_and_survive_truncation():
    from friday.actions.result import ActionResult
    meta = {f"k{i}": i for i in range(60)}
    meta["do_not_retry"] = True
    meta["landed_unknown"] = True
    r = ActionResult.success(action="x", metadata=meta)
    assert r.metadata["do_not_retry"] is True
    assert r.metadata["landed_unknown"] is True
    assert r.metadata.get("_truncated") is True
    assert r.to_dict()["metadata"]["do_not_retry"] is True
    # Corrupt verdict flags never read as yes; corrupt safety
    # flags fail safe (landed / do-not-retry), never as "false".
    r2 = ActionResult.success(action="x", metadata={
        "ok": "false", "verified": 1, "approved": "yes",
        "sent": "true", "do_not_retry": "false",
        "landed_unknown": 1, "landed": "false", "failed": 1})
    m = r2.metadata
    assert m["ok"] is False and m["verified"] is False
    assert m["approved"] is False and m["sent"] is False
    assert m["do_not_retry"] is True
    assert m["landed_unknown"] is True and m["landed"] is True
    assert m["failed"] is True
    assert r2.is_success is False  # failed flag beside success


def test_result_secret_key_variants_redacted():
    from friday.actions.result import ActionResult
    r = ActionResult.success(action="x", metadata={
        "passphrase": SECRET, "passcode": SECRET, "totp": SECRET,
        "verification_code": SECRET, "recovery_code": SECRET,
        "encryption_key": SECRET, "signing_key": SECRET,
        "master_key": SECRET, "seed_phrase": SECRET,
        "nested": {"mnemonic": SECRET},
        "verification_status": "done", "key_count": 3})
    d = r.to_dict()
    assert SECRET not in str(d)
    assert d["metadata"]["verification_status"] == "done"
    assert d["metadata"]["key_count"] == 3


def test_timeout_landed_unknown_no_retry_hint():
    from friday.actions.result import ActionResult
    r = ActionResult.timeout(
        action="send", metadata={"landed_unknown": True,
                                 "do_not_retry": True})
    assert "retry" not in r.repair_hints
    r2 = ActionResult.timeout(action="send")
    assert "retry" in r2.repair_hints


def test_ladder_failure_escalates_unknown_stops():
    from friday.windows.matrix import walk_ladder
    from friday.windows.probes import Rung
    calls = []
    res = walk_ladder({
        Rung.OFFICIAL_API: lambda: "not ok",
        Rung.UI_TREE: lambda: calls.append(1) or "done, verified"})
    assert res.ok is True and res.rung is Rung.UI_TREE and calls == [1]
    calls.clear()
    res2 = walk_ladder({
        Rung.OFFICIAL_API: lambda: "outcome unknown; may have landed",
        Rung.UI_TREE: lambda: calls.append(1) or "done"})
    assert res2.ok is False and calls == []


def test_delivery_unknown_evidence_not_sent():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest)
    for ev in ("not delivered", "delivery unknown",
               "no evidence found", "message not found",
               "unsuccessful"):
        eng = DeliveryGate(
            confirm_fn=lambda p: True, send_fn=lambda req: True,
            verify_fn=lambda req, ev=ev: ev)
        out = eng.deliver(DeliveryRequest(
            channel=DeliveryChannel.MESSAGE, recipient="a",
            body="hi"))
        assert out.sent is False and out.success is False, ev
        assert out.reason == (
            "send issued but delivery not verified; "
            "do not resend blindly"), ev


def test_primitives_navigate_explicit_failure_not_success():
    from friday.actions import primitives
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource

    class Nav:
        name = "nav"
        priority = 10

        def __init__(self, verdict):
            self._controller = SimpleNamespace(
                navigate=lambda url: verdict)

        def can_handle(self, t, ws):
            return True

        def resolve_element(self, t, ws):
            return ResolvedElement(
                text="x", source=PerceptionSource.BROWSER,
                priority=10, confidence=1.0, clickable=True,
                bbox=(0, 0, 1, 1), raw_element=None)

    ws = SimpleNamespace(browser_connected=True,
                         browser_elements=[], ui_elements=[],
                         ocr_regions=[], focused_element=None,
                         cursor_position=(0, 0))
    old = primitives._resolver
    try:
        for verdict in ({"ok": True, "status": "not_ok"},
                        {"ok": True, "error_code": 500},
                        {"ok": True, "succeeded": False},
                        {"ok": True, "errors": ["boom"]}):
            primitives._resolver = AdapterResolver([Nav(verdict)])
            res = asyncio.run(primitives.navigate(
                "https://example.com/", ws))
            assert res.is_success is False, verdict
            assert res.metadata.get("do_not_retry") is True
    finally:
        primitives._resolver = old


def test_truncated_inventory_never_resolves():
    from friday.actions.adapters._validate import bounded_items
    from friday.actions.adapters.vision import VisionAdapter
    from friday.actions.target import Target
    assert bounded_items(list(range(6000))) == []
    assert len(bounded_items(list(range(10)))) == 10

    class BBox:
        x, y, width, height = 0, 0, 10, 10

    def region(text):
        return SimpleNamespace(text=text, bbox=BBox(),
                               confidence=0.9)
    ws = SimpleNamespace(ocr_regions=(
        [region("Submit")]
        + [region(f"filler{i}") for i in range(5000)]
        + [region("Submit")]))
    va = VisionAdapter()
    # Duplicate past the cap: truncated inventory is unknown,
    # never a unique match.
    assert va.resolve_element(Target(text="Submit"), ws) is None


def test_focus_window_truncated_inventory_refuses(monkeypatch):
    import friday.actions.adapters.desktop as desktop_mod
    from friday.actions.adapters.desktop import DesktopAdapter
    from friday.actions.target import Target

    def win(title):
        return SimpleNamespace(title=title, isMinimized=False,
                               restore=lambda: None,
                               activate=lambda: None)
    windows = [win("App")] + [win(f"App {i}") for i in range(1000)]
    monkeypatch.setattr(
        desktop_mod, "pyautogui",
        SimpleNamespace(getWindowsWithTitle=lambda title: windows))
    r = asyncio.run(DesktopAdapter().focus_window(
        Target(window_title="App")))
    assert r.is_success is False
    assert "truncat" in (r.error or "") or \
        "ambiguous" in (r.error or "")


def test_file_tool_reserved_superscript_and_short_name(tmp_path):
    from friday.actions.file_tool import FileTool
    ft = FileTool(output_dir=tmp_path)
    for name in ("com\u00b9.txt", "lpt\u00b2.txt", "com\u00b3.txt",
                 "PASSWO~1.txt", "CREDEN~1.json"):
        out = ft.create_file(name, "x")
        assert not out.is_success, name
        assert not (tmp_path / name).exists(), name
    assert ft.create_file("ordinary-notes.txt", "x").is_success is True


def test_file_tool_write_through_symlink_refused(tmp_path):
    from friday.actions.file_tool import FileTool
    ft = FileTool(output_dir=tmp_path)
    real = tmp_path / "real.txt"
    real.write_text("real", encoding="utf-8")
    link = tmp_path / "link.txt"
    os.symlink(real, link)
    # Approval naming the link must not recycle/overwrite/append
    # its target: identity is the named object.
    assert ft.delete_file("link.txt", approved=True).is_success is False
    assert real.exists() and os.path.lexists(link)
    assert ft.create_file(
        "link.txt", "clobber", approved=True).is_success is False
    assert real.read_text(encoding="utf-8") == "real"
    assert ft.append_file("link.txt", " more").is_success is False
    assert real.read_text(encoding="utf-8") == "real"
    # Reading through the link stays allowed (content only).
    assert ft.read_file("link.txt").is_success is True


def test_shell_launch_short_name_document_refused():
    from friday.windows.shell import validate_launch_target
    from friday.windows.uia import SurfaceUnavailable
    with pytest.raises(SurfaceUnavailable):
        validate_launch_target(r"C:\Users\x\DOCUME~1.txt")
    assert validate_launch_target(r"C:\Users\x\notes.txt")


def test_browser_explicit_failure_variants():
    from friday.actions.primitives import _explicit_failure
    for d in ({"ok": True, "error_code": 500},
              {"ok": True, "errors": ["boom"]},
              {"ok": True, "succeeded": False},
              {"ok": True, "is_success": "false"},
              {"ok": True, "status": "not_ok"},
              {"ok": True, "status": "unsuccessful"},
              {"ok": True, "status": 0},
              {"ok": True, "failure": True},
              {"ok": True, "exception": "boom"},
              {"ok": True, "exit_code": 1}):
        assert _explicit_failure(d), d
    for d in ({"ok": True}, {"ok": True, "error_code": 0},
              {"ok": True, "errors": []},
              {"ok": True, "exit_code": 0},
              {"ok": True, "verified": False}):
        assert _explicit_failure(d) is None, d

    class Obj:
        success = False
    assert _explicit_failure(Obj()) == (
        "automation reported success not true")

    class Obj2:
        status = "failed"
    assert _explicit_failure(Obj2()) == (
        "automation reported failed status")
