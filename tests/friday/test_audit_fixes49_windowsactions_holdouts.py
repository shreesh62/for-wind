"""Audit-fixes49 windows/actions residual holdouts (fakes only)."""
import asyncio
from types import SimpleNamespace

import pytest

SECRET = "s3cr3t-value-49"


def test_result_contradiction_spelling_and_verdict_variants():
    from friday.actions.result import ActionResult, ActionStatus
    for meta in ({"OK": False}, {"Succeeded": False},
                 {"done": False}, {"sent": False},
                 {"Failed": True}, {"ERROR": "boom"}):
        r = ActionResult(ActionStatus.SUCCESS, "x", metadata=meta)
        assert r.is_success is False, meta
        assert r.to_dict()["success"] is False, meta
    # Mutation revalidates, incl. error_category beside success.
    r = ActionResult.success(action="x")
    r.error_category = "timeout"
    assert r.is_success is False
    assert r.to_dict()["status"] == "failed"
    r2 = ActionResult.success(action="x", error_category="timeout")
    assert r2.is_success is False
    # Pinned: verified=False / approved=False are not outcome
    # contradictions (dispatched-unmeasured stays honest success).
    r3 = ActionResult.success(
        action="x", metadata={"verified": False,
                              "approved": False, "landed": True})
    assert r3.is_success is True and r3.verified is False


def test_result_duplicate_keys_merge_fail_safe():
    from friday.actions.result import ActionResult
    for meta in ({"ok": True, "OK": False},
                 {"OK": False, "ok": True},
                 {"ok": True, "ok ": False}):
        r = ActionResult.success(action="x", metadata=meta)
        assert r.is_success is False, meta
    r = ActionResult.failed(
        action="x", error="e",
        metadata={"do_not_retry": True, "DO_NOT_RETRY": False})
    assert r.metadata["do_not_retry"] is True


def test_result_safety_survives_huge_metadata():
    from friday.actions.result import ActionResult
    meta = {f"k{i}": i for i in range(10005)}
    meta["do_not_retry"] = True
    r = ActionResult.failed(action="x", error="e", metadata=meta)
    assert r.metadata["do_not_retry"] is True
    assert r.metadata["_truncated"] is True
    # Many priority spellings cannot push safety past the cap.
    meta2 = {f"ok{i}": True for i in range(60)}
    meta2.update({"ok": True, "OK": False,
                  "do_not_retry": True})
    r2 = ActionResult.success(action="x", metadata=meta2)
    assert r2.metadata["do_not_retry"] is True
    assert r2.is_success is False


def test_result_secret_label_variants_redacted():
    from friday.actions.result import ActionResult
    r = ActionResult.success(action="x", metadata={
        "secrets": SECRET, "passwords": SECRET,
        "cookies": SECRET, "tokens": SECRET,
        "recovery_key": SECRET, "backup_key": SECRET,
        "deploy_key": SECRET, "magic_link": SECRET,
        "reset_link": SECRET, "pass": SECRET,
        "token_count": 3, "key_count": 2})
    d = r.to_dict()
    assert SECRET not in str(d)
    assert d["metadata"]["token_count"] == 3
    assert d["metadata"]["key_count"] == 2


def test_failure_evidence_suffix_and_pending_variants():
    from friday.actions.result import failure_evidence_text
    for txt in ("launch failed", "verification failed",
                "message not in Sent folder", "still queued",
                "pending", "draft only", "scheduled for later",
                "was not completed", "never launched",
                "exit code 1", "returned non-zero",
                "no sent record", "absent from Sent",
                "success: false", "completed with errors",
                "partially sent", "unchanged", "ok. failed"):
        assert failure_evidence_text(txt) is True, txt
    for txt in ("launched Documents", "sent ok",
                "value read-back verified (len=3)",
                "done, verified", "no errors found"):
        assert failure_evidence_text(txt) is False, txt


def test_delivery_contradictory_result_and_evidence():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest,
        DeliveryResult)
    assert DeliveryResult(
        sent=True, confirmed=False).success is False
    assert DeliveryResult(
        sent=True, confirmed=True, reason="failed").success is False
    assert DeliveryResult(
        sent=True, confirmed=True,
        confirmation_detail="still queued").success is False
    for ev in ("message not in Sent folder", "still queued",
               "draft only", "launch failed"):
        gate = DeliveryGate(
            confirm_fn=lambda p: True, send_fn=lambda r: True,
            verify_fn=lambda r, ev=ev: ev)
        out = gate.deliver(DeliveryRequest(
            channel=DeliveryChannel.MESSAGE, recipient="a",
            body="hi"))
        assert out.sent is False and out.success is False, ev


def test_delivery_preview_app_truncation_refuses_confirm():
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest)
    sent = []
    gate = DeliveryGate(
        confirm_fn=lambda p: True,
        send_fn=lambda r: sent.append(r) or True,
        verify_fn=lambda r: "sent ok")
    out = gate.deliver(DeliveryRequest(
        channel=DeliveryChannel.MESSAGE, recipient="a",
        body="hi", app="x" * 500))
    assert out.sent is False and sent == []
    assert out.reason == (
        "preview would truncate the delivery; refusing "
        "confirmation of a partial preview")


def test_resolver_exclude_spelling_variants():
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.target import Target

    class Fake:
        name = "desktop"
        priority = 80

        def can_handle(self, t, w):
            return True

        def resolve_element(self, t, w):
            return SimpleNamespace(text="x")

    resolver = AdapterResolver([Fake()])
    for exclude in (["Desktop"], [" desktop "], "DESKTOP"):
        assert resolver.resolve(
            Target(text="x"), None, exclude=exclude) is None


def test_adapter_corrupt_element_fails_not_crashes(monkeypatch):
    import friday.actions.adapters.desktop_actions as da
    import friday.actions.adapters.vision as vision
    calls = []
    fake = SimpleNamespace(
        click=lambda *a: calls.append(a),
        size=lambda: (1000, 800),
        scroll=lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(da, "pyautogui", fake)
    monkeypatch.setattr(vision, "pyautogui", fake)
    res = asyncio.run(da.DesktopActionsAdapter().click(None))
    assert res.is_success is False and calls == []
    res = asyncio.run(vision.VisionAdapter().click(None))
    assert res.is_success is False and calls == []
    # Named element with corrupt geometry: no screen-center
    # scroll substitution.
    res = asyncio.run(da.DesktopActionsAdapter().scroll(
        "down", 3, SimpleNamespace(bbox=("bad",), text="elem")))
    assert res.is_success is False and calls == []
    assert res.error_category == "invalid_input"


def test_primitives_corrupt_shapes_do_not_crash_or_fake():
    from friday.actions import primitives as prim
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.result import ActionResult
    from friday.actions.target import Target

    assert prim._timeout_ms(-10 ** 400) == 0.0

    class BadMeta:
        name = "bad"
        priority = 10

        def can_handle(self, t, w):
            return True

        def resolve_element(self, t, w):
            return SimpleNamespace(
                text="x", source=SimpleNamespace(value="uia"))

        async def click(self, el):
            r = ActionResult.failed(action="click", error="no")
            r.metadata = "corrupt"
            return r

    old = prim._resolver
    prim._resolver = AdapterResolver([BadMeta()])
    try:
        res = asyncio.run(prim.click(Target(text="x"),
                                     SimpleNamespace()))
        assert res.is_success is False
        assert res.metadata["do_not_retry"] is True
        # Huge cursor is unknown coordinates, not a crash.
        # (press_key primitive retired; type_text is live.)
        assert not hasattr(prim, "press_key")
        res = asyncio.run(prim.type_text(
            "x", SimpleNamespace(
                focused_element=object(), browser_connected=False,
                cursor_position=(10 ** 9, 5))))
        assert isinstance(res, ActionResult)
    finally:
        prim._resolver = old
    # Corrupt perception containers are not an observation.
    res = asyncio.run(prim.observe(SimpleNamespace(
        sources_used=["uia"], browser_elements="abc",
        ui_elements=None, ocr_regions=[],
        to_summary=lambda: "s", browser_connected=False)))
    assert res.is_success is False
    res = asyncio.run(prim.verify("x", None))
    assert res.is_success is False


def test_primitives_click_timeout_and_labelling():
    from friday.actions import primitives as prim
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.result import ActionResult
    from friday.actions.target import Target

    class Slow:
        name = "slow"
        priority = 10

        def can_handle(self, t, w):
            return True

        def resolve_element(self, t, w):
            return SimpleNamespace(text="x")  # no .source

        async def click(self, el):
            await asyncio.sleep(5)
            return ActionResult.success(action="click")

    class Fast(Slow):
        name = "fast"

        async def click(self, el):
            return ActionResult.success(action="click")

    old = prim._resolver
    try:
        assert not hasattr(prim, "drag")  # retired primitive
        prim._resolver = AdapterResolver([Slow()])
        res = asyncio.run(prim.click(
            Target(text="x"), SimpleNamespace(), timeout_ms=50))
        assert res.is_success is False
        assert res.metadata["do_not_retry"] is True
        assert res.repair_hints == ["check_state", "re_observe"]
        prim._resolver = AdapterResolver([Fast()])
        res = asyncio.run(prim.click(
            Target(text="x"), SimpleNamespace()))
        assert res.is_success is True
        assert res.metadata["source"] == "unknown"
    finally:
        prim._resolver = old


def test_system_unc_exec_and_inventory_shapes(monkeypatch):
    import friday.actions.system as system
    actions = system.SystemActions()
    for target in (r"\\host\share\evil.exe",
                   "//host/share/evil.exe",
                   "/\\host/share/evil.exe"):
        res = actions.launch_app(target)
        assert res.is_success is False, target
        assert res.error_category == "invalid_input"
    res = actions.open_file("/\\host/share/notes.txt")
    assert res.error_category == "invalid_input"
    for name in ("evil.msc", "evil.chm", "evil.iso",
                 "evil.msix", "evil.pif"):
        res = actions.open_file("C:\\x\\" + name)
        assert res.is_success is False, name
        assert res.error == (
            "refusing to open an executable target"), name
    monkeypatch.setattr(system, "pyautogui", SimpleNamespace(
        getAllWindows=lambda: "abc"))
    assert actions.list_windows() == []
    assert actions.last_list_windows_error == "inventory_unknown"
    monkeypatch.setattr(system, "pyautogui", SimpleNamespace(
        getAllWindows=lambda: [SimpleNamespace(title=f"w{i}")
                               for i in range(600)]))
    assert len(actions.list_windows()) == 500
    assert actions.last_list_windows_error == "inventory_truncated"
    monkeypatch.setattr(system, "pyautogui", SimpleNamespace(
        getWindowsWithTitle=lambda t: "abc"))
    res = actions.focus_window("Doc")
    assert res.is_success is False
    assert res.error_category == "ambiguous"


def test_system_spawn_exception_landed_unknown(monkeypatch):
    import friday.actions.system as system
    actions = system.SystemActions()
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")

    def boom(command):
        raise RuntimeError("spawn exploded")

    monkeypatch.setattr(actions, "_spawn", boom)
    res = actions.launch_app("notepad")
    assert res.is_success is False
    assert res.metadata["landed_unknown"] is True
    assert res.metadata["do_not_retry"] is True
    assert res.repair_hints == ["re_observe", "check_app_open"]


def test_filetool_secret_and_repo_name_variants(tmp_path):
    from friday.actions.file_tool import FileTool
    out = tmp_path / "out"
    work = tmp_path / "work"
    out.mkdir()
    work.mkdir()
    tool = FileTool(output_dir=out, allowed_roots=[work])
    for name in ("recovery-key.txt", "backup-key.txt",
                 "deploy-key.txt", "key.txt", "tokens.txt",
                 "backup_id_rsa.txt", "prod.env",
                 "config.env", "magic-link.txt", "Local State",
                 "x/.hg/hgrc", "x/.svn/entries"):
        res = tool.create_file(name, "hi")
        assert res.is_success is False, name
    # Repo config in a workspace root is refused; the same
    # draft inside the inert output dir stays allowed.
    res = tool.create_file(str(work / ".gitmodules"), "hi")
    assert res.is_success is False
    res = tool.create_file(str(work / ".gitattributes"), "hi")
    assert res.is_success is False
    assert tool.create_file(".gitmodules", "hi").is_success is True
    # Ordinary neighbours stay usable.
    for name in ("key-points.txt", "keyboard-layout.txt",
                 "secret-recipe.txt", "environment.txt"):
        assert tool.create_file(name, "hi").is_success is True, name


def test_filetool_surrogate_content_never_truncates(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=tmp_path)
    assert tool.create_file("note.txt", "original").is_success is True
    res = tool.create_file("note.txt", "bad\ud800text")
    assert res.is_success is False
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "original"
    res = tool.append_file("fresh.txt", "bad\ud800")
    assert res.is_success is False
    assert not (tmp_path / "fresh.txt").exists()


def test_filetool_empty_root_refused(tmp_path):
    from pathlib import Path

    from friday.actions.file_tool import FileTool
    with pytest.raises(ValueError):
        FileTool(output_dir=Path(""))
    with pytest.raises(ValueError):
        FileTool(output_dir=tmp_path, allowed_roots=5)
    tool = FileTool(output_dir=tmp_path,
                    allowed_roots=[Path("")])
    assert tool.allowed_roots == (tmp_path.resolve(),)


def test_shell_csp_extra_directives_and_connect():
    from friday.shell.validate import _validate_csp
    base = ("default-src 'self'; script-src 'self'; "
            "frame-src http://127.0.0.1:8801; "
            "connect-src 'self' http://127.0.0.1:8801; "
            "object-src 'none'; base-uri 'none'; "
            "form-action 'none'")
    assert _validate_csp(base) == []
    for extra in ("; navigate-to https://evil.example",
                  "; report-uri https://evil.example/r",
                  "; report-to collector",
                  "; sandbox allow-scripts"):
        directive = extra.split("; ")[1].split(" ")[0]
        assert _validate_csp(base + extra) == [
            f"CSP {directive} is refused: the shell neither "
            "navigates by policy, reports to a collector, "
            "nor sandboxes its own frontend"], extra
    no_connect = ("default-src 'self' http://127.0.0.1:8801 "
                  "data:; script-src 'self'; "
                  "frame-src http://127.0.0.1:8801")
    assert _validate_csp(no_connect) == [
        "CSP connect-src missing: daemon traffic must be "
        "named explicitly",
        "CSP object-src must be exactly 'none' (the shell "
        "has no plugins, base element or forms)",
        "CSP base-uri must be exactly 'none' (the shell "
        "has no plugins, base element or forms)",
        "CSP form-action must be exactly 'none' (the shell "
        "has no plugins, base element or forms)"]


def test_shell_overcap_and_window_url_spellings():
    import copy
    import json
    from pathlib import Path

    from friday.shell.validate import (
        validate_capabilities, validate_tauri_config)
    root = Path(__file__).resolve().parents[2]
    conf = json.loads(
        (root / "shell/src-tauri/tauri.conf.json")
        .read_text(encoding="utf-8"))
    bad = copy.deepcopy(conf)
    bad["bundle"]["icon"] = ["icon.ico"] * 501
    assert validate_tauri_config(bad)[0] == (
        "too many bundle icons; refusing a truncated "
        "validation")
    bad = copy.deepcopy(conf)
    bad["bundle"]["resources"] = {f"r{i}": "x"
                                  for i in range(101)}
    assert validate_tauri_config(bad)[0] == (
        "too many bundle resources; refusing a truncated "
        "validation")
    for url in ("\\\\host\\share\\orb.html",
                "/\\host/share/orb.html",
                " javascript:alert(1)", "vbscript:msgbox"):
        bad = copy.deepcopy(conf)
        bad["app"]["windows"][0]["url"] = url
        problems = validate_tauri_config(bad)
        assert (
            "window orb url is remote/non-local: shell "
            "windows load only the bundled frontend"
            in problems), url
    caps = {"x.json": {"identifier": "x",
                       "windows": ["panel"] * 101,
                       "permissions": []}}
    assert validate_capabilities(caps) == [
        "x.json: too many capability windows; refusing a "
        "truncated validation"]
