#!/usr/bin/env python3
"""Read-only CapCut discovery dump for Shreesh's PC (T23 preflight).

This script NEVER clicks, types, drags, opens/closes a project, imports,
or exports. It only reads:
  * top-level windows owned by capcut.exe (plus title-only matches,
    clearly labelled as such), so a separate import/export dialog
    window is captured instead of silently missed;
  * the full UIA tree of each such window (path/depth, name, role,
    class, automation id, bounds, enabled/visible, Value / RangeValue /
    Toggle / SelectionItem / ExpandCollapse state; password values are
    never read);
  * process exe path + file/product version, ffmpeg/ffprobe presence,
    free disk, window rect / DPI / foreground state;
  * a window-crop screenshot per window (PIL ImageGrab; never a
    full-desktop shot);
  * JARVIS's own classification of the same elements via
    friday.motor.capcut.discover_capcut(...).dump() when importable
    from --root, per window (mirroring production, which pins ONE
    window) and combined (labelled hypothetical).

Navigation between states is manual: --guided prompts the operator to
put CapCut into each state (home, empty editor, import dialog,
bin+timeline, transitions, text, audio/basic, export dialog) in a
DISPOSABLE new project, then press Enter to capture. Existing user
projects are never touched by this script; the operator must not use
one for the guided stages either. In the export-dialog stage, open the
dialog and capture its labels only -- do NOT click the final Export.

Outputs (local only; titles/paths/project names may appear):
  <out-dir>/<label>.json        full dump per stage
  <out-dir>/<label>-w<n>.png    window-crop screenshot(s)
  <out-dir>/summary.json/.md    index: counts, controls, ambiguous,
                                clips/bin, pro/blocking names, files

Exit codes: 0 = every requested stage captured a CapCut window;
2 = usage error / not Windows; 3 = no CapCut window found;
4 = partial (a stage was skipped or found no window).

Usage on the PC (coordinator only, after approval; voice irrelevant):
  python pc_capcut_discovery.py --label current
  python pc_capcut_discovery.py --guided
  python pc_capcut_discovery.py --labels home,export-dialog
  python pc_capcut_discovery.py --self-test   # VM-safe, no Windows APIs
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

DEFAULT_ROOT = Path(r"C:\Projects\JARVIS\for wind")

GUIDED_STAGES = [
    ("home",
     "CapCut HOME screen visible (create-project control, any popup). "
     "Do not dismiss a popup before capturing it."),
    ("editor-empty",
     "A NEW disposable empty project open in the editor (never an "
     "existing user project). Do not import anything yet."),
    ("import-dialog",
     "In that disposable project, open the Import file dialog and "
     "leave it open. Capture first; cancel it yourself afterwards."),
    ("bin-timeline",
     "Disposable project with the jarvis-t23 test clips imported and "
     "placed on the timeline (manual import/drag by the operator). "
     "If no test clips exist yet, skip this stage with 's'."),
    ("transitions",
     "Transitions tab open in the disposable project (Dissolve tile "
     "visible if present; note any Pro badge in the screenshot)."),
    ("text",
     "Text tab open in the disposable project (Add text / default "
     "text controls visible)."),
    ("audio-basic",
     "A timeline clip selected with Audio > Basic open (Volume "
     "slider visible) in the disposable project."),
    ("export-dialog",
     "Export dialog OPEN in the disposable project. Capture its "
     "labels only: do NOT click the final Export button, do not "
     "change name/folder/format. Close/cancel it yourself after."),
]

_INTERESTING = re.compile(
    r"export|format|codec|resolution|frame|bit ?rate|mp4|mov|h\.?264|"
    r"h\.?265|file ?name|folder|path|create|new project|import|media|"
    r"transition|dissolve|text|audio|volume|timeline|split|magnet|"
    r"snap|settings|pro\b|premium|upgrade|trial|watermark|sign in|"
    r"log in|close|cancel|open|save|aspect|fps|720|1080|2160|4k",
    re.IGNORECASE)


def slug(text: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", str(text).strip().lower())
    return out.strip("-") or "stage"


def interesting_labels(elements: list[dict]) -> list[dict]:
    """Named elements whose label matters for alias/grounding work
    (export-dialog fields above all), duplicates kept: a duplicated
    'Export' is exactly what production must refuse on."""
    rows = []
    for e in elements:
        name = str(e.get("name") or "").strip()
        if name and _INTERESTING.search(name):
            rows.append({
                "name": name, "role": e.get("role", ""),
                "enabled": e.get("enabled"),
                "visible": e.get("visible"),
                "value": e.get("value", ""),
                "bounds": e.get("bounds"),
                "path": e.get("path", ""),
            })
    return rows


def duplicate_names(elements: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for e in elements:
        name = str(e.get("name") or "").strip()
        if name:
            counts[name] = counts.get(name, 0) + 1
    return {n: c for n, c in sorted(counts.items()) if c > 1}


# ------------------------------------------------------------ process info
def _exe_for_pid(pid: int) -> str:
    try:
        import psutil  # type: ignore
        return str(psutil.Process(pid).exe() or "")
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if handle:
                try:
                    buf = ctypes.create_unicode_buffer(32768)
                    size = wintypes.DWORD(len(buf))
                    if kernel32.QueryFullProcessImageNameW(
                            handle, 0, buf, ctypes.byref(size)):
                        return buf.value
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            pass
    return ""


def file_version(exe: str) -> dict:
    """File/product version of the CapCut exe, read-only. PowerShell
    VersionInfo first (reliable), pywin32 second; {} if neither."""
    if not exe:
        return {}
    try:
        env = dict(os.environ, JARVIS_EXE_PATH=exe)
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "$v=(Get-Item -LiteralPath $env:JARVIS_EXE_PATH).VersionInfo;"
             "[pscustomobject]@{file_version=$v.FileVersion;"
             "product_version=$v.ProductVersion;"
             "product_name=$v.ProductName;"
             "company=$v.CompanyName}|ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=30, env=env, encoding="utf-8", errors="replace")
        if out.returncode == 0 and out.stdout.strip():
            data = json.loads(out.stdout.strip().splitlines()[-1])
            if isinstance(data, dict) and any(data.values()):
                return {k: str(v or "") for k, v in data.items()}
    except Exception:
        pass
    try:
        from win32api import GetFileVersionInfo  # type: ignore
        info = GetFileVersionInfo(exe, "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return {"file_version": ".".join(str(x) for x in (
            ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF))}
    except Exception:
        return {}


def tool_version(name: str) -> dict:
    path = shutil.which(name)
    if not path:
        return {"present": False, "path": "", "version": ""}
    version = ""
    try:
        out = subprocess.run([path, "-version"], capture_output=True,
                             text=True, timeout=20, encoding="utf-8", errors="replace")
        lines = (out.stdout or out.stderr or "").strip().splitlines()
        version = lines[0].strip() if lines else ""
    except Exception as exc:
        version = f"error: {type(exc).__name__}"
    return {"present": True, "path": path, "version": version}


# ---------------------------------------------------------------- UIA read
def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _rect_dict(rect) -> Optional[dict]:
    if rect is None:
        return None
    try:
        return {"left": int(rect.left), "top": int(rect.top),
                "right": int(rect.right), "bottom": int(rect.bottom),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top)}
    except Exception:
        return None


def _pattern_state(ctrl, is_password: bool) -> dict:
    state: dict[str, Any] = {}
    if not is_password:
        value = _safe(lambda: ctrl.iface_value.CurrentValue)
        if value not in (None, ""):
            state["value"] = str(value)[:500]
    rng = _safe(lambda: ctrl.iface_range_value)
    if rng is not None:
        vals = {k: _safe(lambda k=k: getattr(rng, k))
                for k in ("CurrentValue", "CurrentMinimum",
                          "CurrentMaximum", "CurrentSmallChange",
                          "CurrentLargeChange")}
        if any(v is not None for v in vals.values()):
            state["range_value"] = {
                k.replace("Current", "").lower(): v
                for k, v in vals.items()}
    toggle = _safe(lambda: ctrl.iface_toggle.CurrentToggleState)
    if toggle is not None:
        state["toggle_state"] = int(toggle)
    selected = _safe(
        lambda: ctrl.iface_selection_item.CurrentIsSelected)
    if selected is not None:
        state["is_selected"] = bool(selected)
    expand = _safe(
        lambda: ctrl.iface_expand_collapse
        .CurrentExpandCollapseState)
    if expand is not None:
        state["expand_collapse_state"] = int(expand)
    return state


def element_row(ctrl, path: str, depth: int) -> dict:
    info = ctrl.element_info
    is_password = bool(getattr(info, "is_password", False))
    row = {
        "path": path, "depth": depth,
        "name": str(getattr(info, "name", "") or ""),
        "role": str(getattr(info, "control_type", "") or ""),
        "localized_role": str(
            getattr(info, "localized_control_type", "") or ""),
        "class_name": str(getattr(info, "class_name", "") or ""),
        "automation_id": str(
            getattr(info, "automation_id", "") or ""),
        "framework_id": str(getattr(info, "framework_id", "") or ""),
        "handle": int(getattr(info, "handle", 0) or 0),
        "process_id": int(getattr(info, "process_id", 0) or 0),
        "bounds": _rect_dict(getattr(info, "rectangle", None)),
        "enabled": bool(getattr(info, "enabled", False)),
        "visible": bool(_safe(ctrl.is_visible, False)),
        "is_password": is_password,
    }
    for key, attr in (("help_text", "help_text"),
                      ("item_status", "item_status"),
                      ("item_type", "item_type")):
        val = str(getattr(info, attr, "") or "")
        if val:
            row[key] = val[:300]
    row.update(_pattern_state(ctrl, is_password))
    row.setdefault("value", "")
    return row


def walk_tree(win, max_nodes: int, max_depth: int) -> dict:
    """Iterative UIA tree walk preserving parentage (path/depth).
    Flat descendants() alone cannot show which pane a control
    belongs to; production's cap also silently drops late-tree
    controls, so truncation here is explicit, never silent."""
    rows: list[dict] = []
    errors: list[str] = []
    truncated = False
    stack = [(win, "0", 0)]
    while stack:
        ctrl, path, depth = stack.pop()
        if len(rows) >= max_nodes:
            truncated = True
            break
        try:
            rows.append(element_row(ctrl, path, depth))
        except Exception as exc:
            if len(errors) < 20:
                errors.append(f"{path}: {type(exc).__name__}: {exc}")
            continue
        if depth >= max_depth:
            if _safe(ctrl.children, []):
                truncated = True
            continue
        children = _safe(ctrl.children, []) or []
        # A huge child list must not blow the stack before the
        # node cap is ever checked.
        if len(children) > max_nodes:
            truncated = True
            children = children[:max_nodes]
        for i in range(len(children) - 1, -1, -1):
            stack.append((children[i], f"{path}.{i}", depth + 1))
    flat_count = _safe(lambda: len(win.descendants()))
    return {"elements": rows, "element_count": len(rows),
            "flat_descendant_count": flat_count,
            "truncated": truncated, "max_nodes": max_nodes,
            "max_depth": max_depth, "walk_errors": errors}


def classify(root: Path, rows: list[dict], process: str,
             title: str, truncated: bool) -> dict:
    """JARVIS's own view of these elements (discover_capcut dump),
    fed descendants only, exactly like DesktopSurface does."""
    try:
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from friday.motor.capcut import discover_capcut
        from friday.motor.paint import PaintElement
        from friday.overlay.geometry import Rect
    except Exception as exc:
        return {"available": False,
                "error": f"{type(exc).__name__}: {exc}"}
    elements = []
    for r in rows:
        if r.get("depth", 0) == 0:
            continue  # the window itself; production sees descendants
        b = r.get("bounds") or {}
        bounds = (Rect(b["left"], b["top"], b["width"], b["height"])
                  if b else None)
        elements.append(PaintElement(
            name=r.get("name", ""), role=r.get("role", ""),
            bounds=bounds, enabled=bool(r.get("enabled")),
            value=str(r.get("value", "") or "")))
    try:
        dump = discover_capcut(elements, process=process, title=title,
                               truncated=truncated).dump()
    except Exception as exc:
        return {"available": False,
                "error": f"{type(exc).__name__}: {exc}"}
    dump["available"] = True
    return dump


def screenshot_window(rect: Optional[dict], out_path: Path) -> dict:
    if not rect or rect["width"] <= 0 or rect["height"] <= 0:
        return {"ok": False, "reason": "no usable window rect"}
    if rect["left"] <= -30000 or rect["top"] <= -30000:
        return {"ok": False, "reason": "window minimised/off-screen"}
    try:
        from PIL import ImageGrab  # type: ignore
        img = ImageGrab.grab(
            bbox=(rect["left"], rect["top"],
                  rect["right"], rect["bottom"]),
            all_screens=True)
        img.save(str(out_path))
        return {"ok": True, "path": str(out_path),
                "size": list(img.size),
                "bytes": out_path.stat().st_size}
    except Exception as exc:
        return {"ok": False,
                "reason": f"{type(exc).__name__}: {exc}"}


def foreground_handle() -> int:
    if os.name != "nt":
        return 0
    try:
        import ctypes
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def window_dpi(handle: int) -> Optional[int]:
    if os.name != "nt" or not handle:
        return None
    try:
        import ctypes
        dpi = ctypes.windll.user32.GetDpiForWindow(handle)
        return int(dpi) or None
    except Exception:
        return None


def find_capcut_windows(focus: bool = False) -> list[dict]:
    from pywinauto import Desktop
    desktop = Desktop(backend="uia")
    found = []
    for win in desktop.windows():
        try:
            title = str(win.window_text() or "")
            pid = int(win.process_id() or 0)
            handle = int(win.handle or 0)
        except Exception:
            continue
        exe = _exe_for_pid(pid) if pid else ""
        exe_name = Path(exe).name.lower() if exe else ""
        if exe_name == "capcut.exe":
            match = "process"
        elif "capcut" in title.lower():
            match = "title_only"  # e.g. a browser tab; labelled, kept
        else:
            continue
        rect = _rect_dict(_safe(win.rectangle))
        found.append({
            "window": win, "title": title, "pid": pid,
            "handle": handle, "exe": exe, "exe_name": exe_name,
            "match": match, "rect": rect,
            "visible": bool(_safe(win.is_visible, False)),
            "enabled": bool(_safe(win.is_enabled, False)),
            "dpi": window_dpi(handle),
            "is_foreground": bool(handle and
                                  handle == foreground_handle()),
        })
    # Real CapCut windows first, foreground first among them.
    found.sort(key=lambda w: (w["match"] != "process",
                              not w["is_foreground"],
                              not w["visible"]))
    if focus:
        for w in found:
            if w["match"] == "process" and w["visible"]:
                _safe(w["window"].set_focus)
                time.sleep(0.4)
                w["is_foreground"] = bool(
                    w["handle"] and
                    w["handle"] == foreground_handle())
                break
    return found


def capture_stage(label: str, instruction: str, root: Path,
                  out_dir: Path, args) -> dict:
    started = time.time()
    windows = find_capcut_windows(focus=args.focus)
    stage: dict[str, Any] = {
        "label": label, "instruction": instruction,
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "window_count": len(windows),
        "process_window_count": sum(
            1 for w in windows if w["match"] == "process"),
        "windows": [], "screenshots": [],
    }
    combined_rows: list[dict] = []
    for idx, w in enumerate(windows):
        walk = walk_tree(w["window"], args.max_nodes, args.max_depth)
        rows = walk.pop("elements")
        combined_rows.extend(rows)
        shot = {"ok": False, "reason": "disabled by --no-screenshot"}
        if not args.no_screenshot:
            shot = screenshot_window(
                w["rect"], out_dir / f"{label}-w{idx}.png")
        stage["screenshots"].append(shot)
        stage["windows"].append({
            "index": idx, "title": w["title"], "pid": w["pid"],
            "handle": w["handle"], "exe": w["exe"],
            "exe_name": w["exe_name"], "match": w["match"],
            "rect": w["rect"], "visible": w["visible"],
            "enabled": w["enabled"], "dpi": w["dpi"],
            "is_foreground": w["is_foreground"],
            **walk,
            "named_count": sum(1 for r in rows
                               if str(r.get("name") or "").strip()),
            "duplicate_names": duplicate_names(rows),
            "interesting_labels": interesting_labels(rows),
            "classification": classify(
                root, rows, w["exe_name"], w["title"],
                bool(walk.get("truncated"))),
            "screenshot": shot,
            "elements": rows,
        })
    proc_windows = [w for w in windows if w["match"] == "process"]
    if proc_windows:
        stage["combined_classification"] = classify(
            root, combined_rows, "capcut.exe",
            proc_windows[0]["title"],
            any(w["truncated"] for w in stage["windows"]))
        stage["combined_classification"]["note"] = (
            "hypothetical: production pins ONE window; per-window "
            "classification above is what the routine would see")
    stage["elapsed_s"] = round(time.time() - started, 2)
    (out_dir / f"{label}.json").write_text(
        json.dumps(stage, indent=2, ensure_ascii=False),
        encoding="utf-8")
    return stage


def stage_brief(stage: dict) -> dict:
    brief = {"label": stage["label"],
             "window_count": stage["window_count"],
             "process_window_count": stage["process_window_count"],
             "elapsed_s": stage.get("elapsed_s"),
             "file": f"{stage['label']}.json", "windows": []}
    for w in stage["windows"]:
        cls = w.get("classification") or {}
        brief["windows"].append({
            "index": w["index"], "title": w["title"],
            "match": w["match"], "pid": w["pid"],
            "rect": w["rect"], "dpi": w["dpi"],
            "is_foreground": w["is_foreground"],
            "element_count": w["element_count"],
            "flat_descendant_count": w["flat_descendant_count"],
            "named_count": w["named_count"],
            "truncated": w["truncated"],
            "editor_ready": cls.get("editor_ready"),
            "home_ready": cls.get("home_ready"),
            "controls": cls.get("controls"),
            "ambiguous": cls.get("ambiguous"),
            "clips": cls.get("clips"), "bin": cls.get("bin"),
            "pro_names": cls.get("pro_names"),
            "blocking": cls.get("blocking"),
            "screenshot": w["screenshot"],
        })
    return brief


def write_summary(out_dir: Path, meta: dict, stages: list[dict],
                  skipped: list[str]) -> dict:
    summary = {"meta": meta, "skipped_stages": skipped,
               "stages": [stage_brief(s) for s in stages]}
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8")
    lines = ["# CapCut discovery dump", "",
             f"- captured: {meta.get('captured_at')}",
             f"- root: `{meta.get('root')}`",
             f"- capcut exe: `{meta.get('capcut_exe') or 'not found'}`",
             f"- version: {meta.get('capcut_version') or 'unknown'}",
             f"- ffmpeg: {meta.get('ffmpeg')}",
             f"- ffprobe: {meta.get('ffprobe')}",
             f"- free disk bytes (root drive): "
             f"{meta.get('free_disk_bytes')}",
             f"- skipped stages: {skipped or 'none'}",
             "- read-only: no clicks/keys/drags/import/export by "
             "this script; keep this folder local (titles/paths).",
             ""]
    for s in summary["stages"]:
        lines.append(f"## {s['label']} "
                     f"({s['process_window_count']} CapCut window(s), "
                     f"{s['elapsed_s']}s) -> `{s['file']}`")
        for w in s["windows"]:
            lines.append(
                f"- w{w['index']} [{w['match']}] {w['title']!r} "
                f"elements={w['element_count']} "
                f"flat={w['flat_descendant_count']} "
                f"named={w['named_count']} "
                f"truncated={w['truncated']} "
                f"editor_ready={w['editor_ready']} "
                f"home_ready={w['home_ready']} "
                f"controls={w['controls']} "
                f"ambiguous={w['ambiguous']} clips={w['clips']} "
                f"bin={w['bin']} pro={w['pro_names']} "
                f"blocking={w['blocking']} shot={w['screenshot']}")
        lines.append("")
    (out_dir / "summary.md").write_text("\n".join(lines),
                                       encoding="utf-8")
    return summary


def self_test() -> int:
    rows = [
        {"path": "0", "depth": 0, "name": "CapCut", "role": "Window"},
        {"path": "0.0", "depth": 1, "name": "Export", "role": "Button",
         "enabled": True, "visible": True, "value": "",
         "bounds": {"left": 1, "top": 2, "width": 3, "height": 4}},
        {"path": "0.1", "depth": 1, "name": "Export", "role": "Button",
         "enabled": True, "visible": True, "value": "",
         "bounds": None},
        {"path": "0.2", "depth": 1, "name": "Random", "role": "Text"},
        {"path": "0.3", "depth": 1, "name": "File name",
         "role": "Edit", "value": "jarvis-t23-export"},
    ]
    labels = interesting_labels(rows)
    assert [r["name"] for r in labels] == [
        "Export", "Export", "File name"], labels
    assert duplicate_names(rows) == {"Export": 2}
    assert slug("Export Dialog!") == "export-dialog"
    assert slug("") == "stage"
    print("SELF_TEST_OK labels/duplicates/slug")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(DEFAULT_ROOT),
                    help="JARVIS project root on the PC")
    ap.add_argument("--out-dir", default="",
                    help="default <root>/capcut-discovery/<timestamp>")
    ap.add_argument("--label", default="current",
                    help="single snapshot label (default: current)")
    ap.add_argument("--labels", default="",
                    help="comma list; prompts before each capture")
    ap.add_argument("--guided", action="store_true",
                    help="the 8 audit stages, prompted one by one")
    ap.add_argument("--focus", action="store_true",
                    help="set_focus the CapCut window before capture "
                         "(no click; default off = pure read)")
    ap.add_argument("--no-screenshot", action="store_true")
    ap.add_argument("--max-nodes", type=int, default=12000)
    ap.add_argument("--max-depth", type=int, default=40)
    ap.add_argument("--wait", type=float, default=0.0,
                    help="seconds to wait for a CapCut window "
                         "(single-label mode)")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if os.name != "nt":
        print("This discovery script must run on Shreesh's Windows "
              "PC (UIA). Use --self-test on the VM.")
        return 2
    if not 100 <= args.max_nodes <= 100000 or \
            not 1 <= args.max_depth <= 200:
        print("USAGE ERROR: --max-nodes 100..100000, "
              "--max-depth 1..200")
        return 2
    import math as _math
    if not _math.isfinite(args.wait) or \
            not 0 <= args.wait <= 3600:
        print("USAGE ERROR: --wait must be finite, 0..3600")
        return 2

    root = Path(args.root)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else (
        root / "capcut-discovery" / stamp)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.guided:
        plan = list(GUIDED_STAGES)
    elif args.labels:
        plan = [(slug(x), "Operator-arranged state: " + x.strip())
                for x in args.labels.split(",") if x.strip()]
    else:
        plan = [(slug(args.label), "Single snapshot of the current "
                                   "CapCut state, as-is.")]
    if not plan:
        print("USAGE ERROR: empty stage list")
        return 2
    # Slug-colliding labels ("Export Dialog" / "export-dialog")
    # would overwrite each other's stage JSON/screenshots.
    _seen: dict = {}
    _deduped = []
    for _label, _instr in plan:
        _n = _seen.get(_label, 0) + 1
        _seen[_label] = _n
        _deduped.append(
            (_label if _n == 1 else f"{_label}-{_n}", _instr))
    plan = _deduped

    print("READ-ONLY CapCut discovery. This script sends no clicks, "
          "keys or drags and never imports/exports. Guided stages "
          "must use a DISPOSABLE new project, never a user project.")
    print(f"Output: {out_dir}")

    stages: list[dict] = []
    skipped: list[str] = []
    single = len(plan) == 1 and not args.guided and not args.labels
    for label, instruction in plan:
        if not single:
            print(f"\n[{label}] {instruction}")
            answer = input("Enter = capture, s = skip, q = quit: ")
            answer = answer.strip().lower()
            if answer == "q":
                skipped.append(label + " (quit)")
                break
            if answer == "s":
                skipped.append(label)
                print(f"SKIPPED {label}")
                continue
        deadline = time.time() + max(0.0, args.wait)
        while True:
            stage = capture_stage(label, instruction, root,
                                  out_dir, args)
            if stage["process_window_count"] or \
                    time.time() >= deadline:
                break
            time.sleep(1.0)
        stages.append(stage)
        brief = stage_brief(stage)
        print(f"CAPTURED {label}: "
              f"{stage['process_window_count']} CapCut window(s), "
              f"{stage['window_count']} total match(es), "
              f"{stage['elapsed_s']}s -> {label}.json")
        for w in brief["windows"]:
            print(f"  w{w['index']} [{w['match']}] {w['title']!r} "
                  f"elements={w['element_count']} "
                  f"named={w['named_count']} "
                  f"editor_ready={w['editor_ready']} "
                  f"home_ready={w['home_ready']} "
                  f"controls={w['controls']} "
                  f"ambiguous={w['ambiguous']}")

    capcut_exe = ""
    for s in stages:
        for w in s["windows"]:
            if w["match"] == "process" and w["exe"]:
                capcut_exe = w["exe"]
                break
    meta = {
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "root": str(root), "out_dir": str(out_dir),
        "capcut_exe": capcut_exe,
        "capcut_version": file_version(capcut_exe),
        "ffmpeg": tool_version("ffmpeg"),
        "ffprobe": tool_version("ffprobe"),
        "free_disk_bytes": _safe(
            lambda: shutil.disk_usage(str(root)).free),
        "python": sys.version.split()[0],
        "focus_used": bool(args.focus),
        "screenshots": not args.no_screenshot,
    }
    write_summary(out_dir, meta, stages, skipped)
    print(f"\nSUMMARY {out_dir / 'summary.md'}")
    print(f"VERSION {meta['capcut_version'] or 'unknown'} "
          f"exe={capcut_exe or 'not found'}")
    if not any(s["process_window_count"] for s in stages):
        print("NO_CAPCUT_WINDOW: open CapCut first, then rerun. "
              "Nothing was clicked or changed.")
        return 3
    if skipped or any(not s["process_window_count"] for s in stages):
        print("PARTIAL: some stage(s) skipped or windowless; see "
              "summary.md")
        return 4
    print("DISCOVERY_DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
