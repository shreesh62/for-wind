"""Lazy ability adapters: real when present, honest when absent.

No heavy import at module load, no downloads in tests. Each
adapter returns a small object with a uniform result shape and
raises AbilityUnavailable with the exact install step instead
of faking output. External tools run through the allowlisted
terminal runner (argv, timeout, output caps, env scrub).
"""
from __future__ import annotations

import csv
import html
import logging
import math
import json
import re
import shutil
import statistics
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from friday.exc_note import exc_note


class AbilityUnavailable(RuntimeError):
    pass


logger = logging.getLogger(__name__)

_MAX_TEXT = 200000
_MAX_ROWS = 50000
_MAX_COLS = 200
_MAX_FINDINGS = 1000


def _redact(value):
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value[:2000])
    except Exception:
        return "[withheld]"


def _redact_text(value):
    """Full-length secret redaction for captured screen/image
    text: OCR/vision output is a secret-capture lane (a password
    or OTP on screen must not ride into logs/model/memory)."""
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)
    except Exception:
        return "[withheld]"


def _bounded_text(value, limit=_MAX_TEXT):
    """(text, truncated) for adapter output, type-safe."""
    if not isinstance(value, str):
        return "", False
    if len(value) > limit:
        return value[:limit], True
    return value, False


_SECRET_KEYS = ("secret", "match", "password", "passwd", "pwd",
                "token", "api_key", "apikey", "api-key",
                "authorization", "credential", "private_key",
                "private-key", "privatekey", "access_key",
                "accesskey", "ssh_key", "signature", "cookie",
                "session", "bearer", "auth", "x-api", "jwt",
                "passphrase")


def _sanitise_finding(value, depth=0):
    """Bounded, secret-free copy of untrusted scanner/probe JSON.

    Scanner findings carry the matched secret itself; returning
    them verbatim leaks it into logs/model context. Secret-shaped
    keys are dropped to a marker, strings are redacted+bounded,
    containers are depth/breadth capped.
    """
    if depth > 6:
        return "[truncated]"
    if isinstance(value, dict):
        out = {}
        items = list(value.items())
        for k, v in items[:50]:
            # Keys themselves can be the secret (a matched token
            # used as a dict key): redact the key text too.
            key = _redact(str(k))[:100] or "[key]"
            _camel = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
            _norm = _camel.lower().replace("-", "_")
            if any(s.replace("-", "_") in _norm
                   for s in _SECRET_KEYS if s != "auth") \
                    or "auth" in _norm.split("_"):
                out[key] = "[redacted]"
            else:
                out[key] = _sanitise_finding(v, depth + 1)
        if len(items) > 50:
            out["[truncated]"] = f"{len(items) - 50} more keys"
        return out
    if isinstance(value, (list, tuple)):
        out = [_sanitise_finding(v, depth + 1)
               for v in value[:100]]
        if len(value) > 100:
            out.append(f"[truncated: {len(value) - 100} more]")
        return out
    if isinstance(value, str):
        return _redact(value)[:1000]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int):
        return value if abs(value) < 10 ** 18 else None
    return str(type(value).__name__)


def _result_ok(result) -> bool:
    """Strict success from a runner/adapter result object.

    A corrupt flag shape (truncated="yes", timed_out=1) is
    contradictory, never a clean success."""
    _err = getattr(result, "error", None)
    # Every rc spelling a runner may use must agree on 0;
    # a status/success/errors contradiction beside ok=True
    # is a failure wearing a success flag.
    for _rc_name in ("returncode", "return_code", "exit_code",
                     "code"):
        _rc = getattr(result, _rc_name, None)
        if _rc is not None and not (
                type(_rc) is int and _rc == 0):
            return False
    _status = getattr(result, "status", None)
    if _status is not None and _status not in (
            "ok", "success", "succeeded", "passed", "complete",
            "completed", 0, 200):
        return False
    _status_code = getattr(result, "status_code", None)
    if _status_code is not None and not (
            type(_status_code) is int
            and 200 <= _status_code < 300):
        return False
    if getattr(result, "success", None) is False:
        return False
    _errors = getattr(result, "errors", None)
    if _errors:
        return False
    return getattr(result, "ok", None) is True \
        and getattr(result, "timed_out", False) in (False, None) \
        and getattr(result, "truncated", False) in (False, None) \
        and not (isinstance(_err, str) and _err.strip()) \
        and _err in (None, "")


def _refuse_dash_path(path) -> Path:
    # A path beginning with '-' is an option to the external
    # tool (ffprobe/scanner), not a file: refuse before argv.
    path = Path(path)
    if str(path).startswith("-"):
        raise AbilityUnavailable(
            "path beginning with '-' refused (option injection)")
    return path


def _require(module: str, install: str):
    if not isinstance(module, str) or not module.replace(
            "_", "").isalnum():
        raise AbilityUnavailable("invalid optional module name")
    try:
        __import__(module)
    except ImportError:
        raise AbilityUnavailable(
            f"{module} not installed; first-use install: {install}")
    except Exception as exc:
        # Present but broken is not "not installed", and the
        # raw message may carry secrets/paths.
        raise AbilityUnavailable(
            f"{module} present but failed to import "
            f"({exc_note(exc)}); reinstall pinned: {install}")
    import importlib
    return importlib.import_module(module)


# -- documents ---------------------------------------------------------------
class DocumentsAdapter:
    """MarkItDown fast path, Docling quality path, text fallback."""

    def convert(self, path: Path) -> dict:
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            # Image -> OCR/doc path, never fake text (tough-b D5).
            result = ImageUnderstandingAdapter().understand(path)
            text, truncated = _bounded_text(result.get("text"))
            truncated = truncated or result.get("truncated") is True
            return {"engine": _redact(result.get("engine"))[:100]
                    if isinstance(result.get("engine"), str)
                    else "none",
                    "markdown": text, "chars": len(text),
                    "ok": result.get("ok") is True and not truncated
                    and not result.get("warning")
                    and not result.get("error"),
                    "truncated": truncated,
                    "detail": _redact(result.get("detail"))[:1000]}
        try:
            markitdown = _require("markitdown",
                                  "pip install markitdown==0.1.10")
            result = markitdown.MarkItDown(
                enable_plugins=False).convert(str(path))
            raw_text = getattr(result, "markdown", None) or \
                getattr(result, "text_content", "")
            if not isinstance(raw_text, str):
                return {"engine": "markitdown", "markdown": "",
                        "chars": 0, "ok": False,
                        "detail": "converter returned non-text "
                                  "output; result unknown"}
            if not raw_text.strip() or "\x00" in raw_text or (
                    path.suffix.lower() == ".pdf"
                    and raw_text.startswith("%PDF")):
                return {"engine": "markitdown", "markdown": "",
                        "chars": 0, "ok": False,
                        "detail": "empty/corrupt conversion: "
                                  "no markdown was produced"}
            text, truncated = _bounded_text(raw_text)
            return {"engine": "markitdown", "markdown": text,
                    "chars": len(text), "ok": True,
                    "truncated": truncated}
        except AbilityUnavailable:
            pass
        if path.suffix.lower() in (".txt", ".md", ".csv", ".json",
                                   ".log"):
            from friday.bounded_io import read_prefix
            raw, truncated = read_prefix(path, 8 * 1024 * 1024)
            text = raw.decode("utf-8", errors="replace")
            text, _cut = _bounded_text(text)
            truncated = truncated or _cut
            return {"engine": "builtin-text", "markdown": text,
                    "chars": len(text),
                    "ok": bool(text.strip()),
                    "truncated": truncated,
                    "detail": "MarkItDown not installed; plain "
                              "text read directly"
                              + (" (truncated at 8 MiB)"
                                 if truncated else "")}
        if path.suffix.lower() == ".docx":
            return self._docx_text(path)
        if path.suffix.lower() == ".xlsx":
            return self._xlsx_text(path)
        raise AbilityUnavailable(
            "MarkItDown not installed and no builtin reader for "
            f"{path.suffix}; pip install markitdown==0.1.10 "
            "(Docling for layout/tables)")

    def _docx_text(self, path: Path) -> dict:
        docx = _require("docx", "pip install python-docx==1.1.2")
        doc = docx.Document(str(path))
        lines, truncated = [], False
        total = 0
        def _add(line):
            nonlocal truncated, total
            if truncated or not isinstance(line, str):
                return
            total += len(line) + 1
            if total > _MAX_TEXT or len(lines) >= _MAX_ROWS:
                truncated = True
                return
            lines.append(line)
        for para in doc.paragraphs:
            if para.text:
                _add(para.text)
            if truncated:
                break
        if not truncated:
            for table in doc.tables:
                for row in table.rows:
                    cells = list(row.cells)
                    if len(cells) > _MAX_COLS:
                        truncated = True
                    _add(" | ".join(
                        c.text if isinstance(c.text, str) else ""
                        for c in cells[:_MAX_COLS]))
                    if truncated:
                        break
                if truncated:
                    break
        text, cut = _bounded_text("\n".join(lines))
        return {"engine": "python-docx", "markdown": text,
                "chars": len(text), "ok": bool(text.strip()),
                "truncated": truncated or cut}

    def _xlsx_text(self, path: Path) -> dict:
        openpyxl = _require("openpyxl",
                            "pip install openpyxl==3.1.5")
        wb = openpyxl.load_workbook(str(path), read_only=True,
                                    data_only=True)
        lines, truncated, total = [], False, 0
        _has_content = False
        sheets = wb.worksheets
        if isinstance(sheets, (list, tuple)) and len(sheets) > 50:
            truncated = True
        for sheet in list(sheets)[:50]:
            lines.append(f"## {str(sheet.title)[:200]}")
            for row in sheet.iter_rows(values_only=True):
                cells = list(row)
                if len(cells) > _MAX_COLS or any(
                        c is not None and len(str(c)) > 1000
                        for c in cells):
                    truncated = True
                if any(c is not None and str(c).strip()
                       for c in cells):
                    _has_content = True
                line = " | ".join(
                    "" if c is None else str(c)[:1000]
                    for c in cells[:_MAX_COLS])
                total += len(line) + 1
                if total > _MAX_TEXT or len(lines) >= _MAX_ROWS:
                    truncated = True
                    break
                lines.append(line)
            if truncated:
                break
        text, cut = _bounded_text("\n".join(lines))
        return {"engine": "openpyxl", "markdown": text,
                "chars": len(text), "ok": _has_content,
                "truncated": truncated or cut}


def documents() -> DocumentsAdapter:
    return DocumentsAdapter()


class OfficeWriteAdapter:
    def write_docx(self, path: Path, title: str,
                   paragraphs: List[str]) -> dict:
        if not isinstance(title, str) or len(title) > 10000 \
                or not isinstance(paragraphs, (list, tuple)) \
                or len(paragraphs) > 10000 or any(
                    not isinstance(x, str) or len(x) > 100000
                    for x in paragraphs) \
                or sum(len(x) for x in paragraphs) > 2000000:
            raise ValueError(
                "docx title/paragraphs must be bounded strings")
        if not title.strip() and not any(
                para.strip() for para in paragraphs):
            raise ValueError("docx has no content to write")
        if Path(path).is_symlink():
            raise ValueError(
                "docx output is a symlink; refusing write-through")
        docx = _require("docx", "pip install python-docx==1.1.2")
        doc = docx.Document()
        if title:
            doc.add_heading(title, level=1)
        for para in paragraphs:
            doc.add_paragraph(para)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(path))
        return {"path": str(path), "ok": True,
                "bytes": path.stat().st_size}

    def write_xlsx(self, path: Path, rows: List[list],
                   sheet: str = "Sheet") -> dict:
        if not isinstance(sheet, str) or not sheet.strip() \
                or len(sheet) > 31 \
                or any(c in sheet for c in "[]:*?/\\") \
                or not isinstance(rows, (list, tuple)) \
                or len(rows) > _MAX_ROWS or any(
                    not isinstance(r, (list, tuple))
                    or len(r) > _MAX_COLS for r in rows):
            raise ValueError(
                "xlsx rows/sheet must be bounded lists")
        for row in rows:
            for cell in row:
                if isinstance(cell, float) and not math.isfinite(cell):
                    raise ValueError("xlsx cell is non-finite")
                if isinstance(cell, Decimal) \
                        and not cell.is_finite():
                    raise ValueError("xlsx cell is non-finite")
                if isinstance(cell, int) \
                        and not isinstance(cell, bool) \
                        and abs(cell) > 10 ** 18:
                    raise ValueError("xlsx cell magnitude too large")
                if isinstance(cell, str) and len(cell) > 32767:
                    raise ValueError("xlsx cell too long")
        if not rows or not any(
                cell is not None and str(cell).strip()
                for row in rows for cell in row):
            raise ValueError("xlsx has no content to write")
        if Path(path).is_symlink():
            raise ValueError(
                "xlsx output is a symlink; refusing write-through")
        openpyxl = _require("openpyxl",
                            "pip install openpyxl==3.1.5")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet
        for row in rows:
            # Spreadsheet formula injection: a leading =/+/-/@
            # (or tab/CR before it) is a formula when opened.
            ws.append([
                "'" + cell if isinstance(cell, str)
                and cell.lstrip(
                    " \t\r\n\x0b\x0c\u00a0\u2000\u2001\u2002"
                    "\u2003\u2004\u2005\u2006\u2007\u2008"
                    "\u2009\u200a\u202f\u205f\u3000\ufeff"
                    "\u200b\u200c\u200d\u2060"
                )[:1] in ("=", "+", "-", "@", "|", "%",
                          "\uff1d", "\uff0b", "\u2212", "\uff20")
                else cell for cell in row])
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(path))
        return {"path": str(path), "ok": True,
                "bytes": path.stat().st_size,
                "rows": len(rows)}


def office_write() -> OfficeWriteAdapter:
    return OfficeWriteAdapter()


# -- OCR ----------------------------------------------------------------------
class OcrAdapter:
    def read(self, image_path: Path) -> dict:
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        try:
            rapidocr = _require("rapidocr",
                                "pip install rapidocr==3.10.0")
        except AbilityUnavailable:
            try:
                rapidocr = _require(
                    "rapidocr_onnxruntime",
                    "pip install rapidocr==3.10.0")
            except AbilityUnavailable:
                raise AbilityUnavailable(
                    "RapidOCR not installed; pip install "
                    "rapidocr==3.10.0 (Devanagari golden set must "
                    "pass before digits are trusted)")
        engine_cls = getattr(rapidocr, "RapidOCR", None)
        if engine_cls is None:
            raise AbilityUnavailable(
                "rapidocr present but RapidOCR class missing; "
                "version mismatch, reinstall pinned")
        result = engine_cls()(str(path))
        # rapidocr v3 returns object with txts/scores; older tuple.
        txts = getattr(result, "txts", None)
        scores = getattr(result, "scores", None)
        if txts is None and isinstance(result, (list, tuple)) \
                and result and isinstance(result[0], list):
            try:
                txts = [row[1] for row in result[0]]
                scores = [row[2] for row in result[0]]
            except (TypeError, IndexError, KeyError):
                txts, scores = None, None
        _corrupt = False
        _engine_error = getattr(result, "error", None)
        if isinstance(_engine_error, str) \
                and _engine_error.strip():
            _corrupt = True
        _boxes = getattr(result, "boxes", None)
        if isinstance(_boxes, (list, tuple)) \
                and isinstance(txts, (list, tuple)) \
                and len(_boxes) != len(txts):
            _corrupt = True
        if isinstance(txts, str) or not isinstance(
                txts, (list, tuple)):
            txts = []
            _corrupt = True
        if any(not isinstance(t, str) for t in txts):
            _corrupt = True
        _txts_truncated = len(txts) > 1000 or any(
            isinstance(t, str) and len(t) > 10000 for t in txts)
        txts = [t[:10000] for t in txts[:1000]
                if isinstance(t, str)]
        text, _cut = _bounded_text("\n".join(txts))
        _cut = _cut or _txts_truncated
        # Devanagari gate: digit/zero soup with no letters is the
        # known RapidOCR failure on Devanagari; never pass it as
        # confident text (D-H5).
        letters = sum(ch.isalpha() for ch in text)
        digits = sum(ch.isdigit() for ch in text)
        warning = ""
        if text.strip() and letters == 0 and digits >= 3:
            warning = ("OCR returned digit-only output; this is the "
                       "known Devanagari failure mode. Text is NOT "
                       "trusted; use a Devanagari-capable OCR or "
                       "read the image directly.")
        clean_scores = []
        if scores is not None and not isinstance(
                scores, (list, tuple)):
            _corrupt = True
        if isinstance(scores, (list, tuple)):
            if len(scores) > 1000:
                _cut = True
            for score in scores[:1000]:
                if isinstance(score, bool) or not isinstance(
                        score, (int, float)):
                    continue
                try:
                    value = float(score)
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(value) and 0.0 <= value <= 1.0:
                    clean_scores.append(value)
        if isinstance(scores, (list, tuple)) and scores \
                and len(clean_scores) != min(len(scores), 1000):
            _corrupt = True
        if isinstance(scores, (list, tuple)) and txts \
                and len(scores) != len(txts):
            # Confidence over a subset is a shrinking
            # denominator: partial, never a clean average.
            _corrupt = True
            clean_scores = []
        if _corrupt and not warning:
            warning = ("OCR returned corrupt lines/scores; "
                       "result is partial/unknown, not clean text")
        if not text.strip() and not warning:
            warning = ("OCR returned no text; the image may be "
                       "blank or unreadable (unknown, not "
                       "verified empty)")
        return {"engine": "rapidocr", "text": _redact_text(text),
                "lines": [_redact_text(t) for t in txts],
                "ok": not warning and not _cut,
                "truncated": _cut,
                "warning": warning,
                "confidence": (sum(clean_scores) / len(clean_scores)
                               if clean_scores else None)}


def ocr() -> OcrAdapter:
    return OcrAdapter()


class ImageUnderstandingAdapter:
    """Vision first when a caller supplies it, honest OCR/doc
    fallback when vision is unavailable (tough-b D5: the free
    Super-VL image path returned 503 content-safety-screening in
    3/3 runs). Never invents image text: if neither lane works the
    result says so with the exact install step."""

    def understand(self, image_path: Path, *,
                   vision: Optional[Callable[[Path], Any]] = None
                   ) -> dict:
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        vision_detail = "no vision model was supplied"
        vision_truncated = False
        if vision is not None:
            try:
                out = vision(path)
                if isinstance(out, dict):
                    text = out.get("text") or out.get("markdown")
                    _status = out.get("status")
                    if out.get("ok") is True and isinstance(
                            text, str) and text.strip() \
                            and not out.get("error") \
                            and not (type(_status) is int
                                     and _status >= 400):
                        bounded, truncated = _bounded_text(text)
                        truncated = truncated or \
                            out.get("truncated") not in (False, None)
                        return {"ok": not truncated,
                                "engine": _redact(
                                    out.get("engine"))[:100]
                                if isinstance(out.get("engine"), str)
                                else "vision",
                                "text": _redact_text(bounded),
                                "truncated": truncated,
                                "detail": _redact(
                                    out.get("detail"))[:1000]}
                    status = out.get("status")
                    vision_detail = (
                        "vision unavailable"
                        + (f" (HTTP {status})" if isinstance(
                            status, int) and not isinstance(
                            status, bool) else "")
                        + ": " + (_redact(out.get("detail"))[:500]
                                  or "empty/unverified result"))
                elif isinstance(out, str) and out.strip():
                    # A bare string carries no verdict: it is
                    # unverified text, not vision evidence.
                    _b, vision_truncated = _bounded_text(out)
                    vision_detail = (
                        "vision returned text with no ok verdict")
                else:
                    vision_detail = "vision returned empty result"
            except Exception as exc:
                vision_detail = (
                    f"vision unavailable: {exc_note(exc)}")
        try:
            result = OcrAdapter().read(path)
        except AbilityUnavailable as exc:
            return {
                "ok": False, "engine": "none", "text": "",
                "truncated": vision_truncated,
                "fallback_from": vision_detail,
                "detail": (
                    f"I could not read this image: {vision_detail}; "
                    f"OCR fallback is not ready either ({exc_note(exc)}). "
                    "Install OCR with the pinned command above, or "
                    "share the document/text version (PDF/DOCX/TXT) "
                    "and I will read that instead. No image text "
                    "was guessed.")}
        ocr_text, ocr_cut = _bounded_text(result.get("text"))
        return {"ok": result.get("ok") is True and not ocr_cut
                and not vision_truncated,
                "engine": "rapidocr",
                "text": _redact_text(ocr_text),
                "truncated": ocr_cut or vision_truncated,
                "lines": [_redact_text(ln[:10000]) for ln in
                          result.get("lines", [])[:1000]
                          if isinstance(ln, str)]
                if isinstance(result.get("lines"), list) else [],
                "confidence": result.get("confidence")
                if isinstance(result.get("confidence"),
                              (int, float))
                and not isinstance(result.get("confidence"), bool)
                and math.isfinite(float(result["confidence"]))
                and 0.0 <= float(result["confidence"]) <= 1.0
                else None,
                "warning": _redact(result.get("warning"))[:1000],
                "fallback_from": vision_detail,
                "detail": (f"vision lane failed ({vision_detail}); "
                           "text above is from offline OCR, check "
                           "digits before trusting totals")}


def image_understanding() -> ImageUnderstandingAdapter:
    return ImageUnderstandingAdapter()


# -- web reader ------------------------------------------------------------------
class WebReaderAdapter:
    def extract(self, html_text: str, url: str = "") -> dict:
        if not isinstance(html_text, str):
            raise ValueError("html_text must be a string")
        input_truncated = len(html_text) > 2000000
        if input_truncated:
            html_text = html_text[:2000000]
        if not isinstance(url, str):
            url = ""
        try:
            trafilatura = _require(
                "trafilatura", "pip install trafilatura==2.4.0")
            raw = trafilatura.extract(
                html_text, url=url or None,
                include_comments=False) or ""
            meta = trafilatura.extract_metadata(html_text)
            text, cut = _bounded_text(raw)
            title = getattr(meta, "title", None)
            return {"engine": "trafilatura",
                    "ok": bool(text.strip())
                    and not (input_truncated or cut),
                    "text": text,
                    "title": title[:500]
                    if isinstance(title, str) else None,
                    "chars": len(text),
                    "truncated": input_truncated or cut}
        except AbilityUnavailable:
            pass
        # Builtin fallback: strip tags, keep paragraph breaks.
        title_match = re.search(r"<title[^>]*>(.*?)</title>",
                                html_text, re.IGNORECASE | re.DOTALL)
        body = re.sub(
            r"(?is)<(script|style|nav|footer|header|template)"
            r"[^>]*>.*?(?:</\1>|$)|<!--.*?(?:-->|$)",
            " ", html_text)
        body = re.sub(r"(?i)</(p|div|li|h[1-6])>", "\n", body)
        text = html.unescape(re.sub(r"<[^>]+>", " ", body))
        text = "\n".join(line.strip() for line in
                         text.splitlines() if line.strip())
        text, cut = _bounded_text(text)
        return {"engine": "builtin-html",
                "ok": bool(text.strip())
                and not (input_truncated or cut),
                "text": text,
                "title": html.unescape(
                    title_match.group(1).strip())[:500]
                if title_match else None, "chars": len(text),
                "truncated": input_truncated or cut,
                "detail": "Trafilatura not installed; builtin "
                          "extraction is rougher"}


def web_reader() -> WebReaderAdapter:
    return WebReaderAdapter()


# -- data ---------------------------------------------------------------------------
def _read_csv_bounded(path: Path):
    """(rows, columns, truncated): never materialise a whole
    unbounded CSV to compute a capped aggregate."""
    rows, truncated = [], False
    with Path(path).open(newline="", encoding="utf-8",
                         errors="replace") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        if len(fieldnames) > _MAX_COLS or any(
                not isinstance(c, str) or len(c) > 200
                for c in fieldnames) \
                or len(set(fieldnames)) != len(fieldnames):
            truncated = True
        columns = [str(c)[:200] for c in fieldnames[:_MAX_COLS]]
        for row in reader:
            if len(rows) >= _MAX_ROWS:
                truncated = True
                break
            items = list(row.items())
            if len(items) > _MAX_COLS or any(
                    not isinstance(k, str)
                    or (isinstance(v, str) and len(v) > 10000)
                    or v is None for k, v in items):
                truncated = True
            rows.append({
                k[:200]: (v[:10000] if isinstance(v, str) else v)
                for k, v in items[:_MAX_COLS]
                if isinstance(k, str)})
    return rows, columns, truncated


class DataAdapter:
    """DuckDB/Polars when present; exact builtin CSV aggregate else.

    Numbers always trace to a computed cell, never LLM arithmetic.
    """

    def csv_summary(self, path: Path) -> dict:
        path = Path(path)
        try:
            duckdb = _require("duckdb", "pip install duckdb==2.0.1")
            conn = duckdb.connect(":memory:")
            rel = conn.read_csv(str(path))
            conn.register("data_src", rel)
            conn.execute("CREATE TABLE data AS SELECT * FROM data_src")
            conn.execute("SET enable_external_access=false")
            rows = conn.execute(
                "SELECT count(*) FROM data").fetchone()[0]
            cols = [str(d[0])[:200] for d in conn.execute(
                "SELECT * FROM data LIMIT 0").description
                ][:_MAX_COLS]
            # Same known-answer contract as the builtin lane:
            # numeric aggregates for every numeric column, so
            # callers never lose the figures just because the
            # faster engine happened to be installed.
            numeric: Dict[str, dict] = {}
            _numeric_types = (
                "TINYINT", "SMALLINT", "INTEGER", "BIGINT",
                "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER",
                "UBIGINT", "FLOAT", "DOUBLE", "DECIMAL")
            for _name, _type, *_rest in conn.execute(
                    "DESCRIBE data").fetchall()[:_MAX_COLS]:
                if not str(_type).upper().startswith(
                        _numeric_types):
                    continue
                _quoted = '"' + str(_name).replace(
                    '"', '""') + '"'
                _agg = conn.execute(
                    f"SELECT sum({_quoted}), min({_quoted}), "
                    f"max({_quoted}), avg({_quoted}) "
                    "FROM data").fetchone()
                if _agg is None or _agg[0] is None:
                    continue
                _vals = [float(v) for v in _agg]
                if all(math.isfinite(v) for v in _vals):
                    numeric[str(_name)[:200]] = {
                        "sum": _vals[0], "min": _vals[1],
                        "max": _vals[2], "mean": _vals[3]}
            return {"engine": "duckdb",
                    "rows": int(rows) if isinstance(
                        rows, int) else 0,
                    "columns": cols,
                    "numeric": numeric,
                    "truncated": bool(
                        isinstance(rows, int)
                        and rows > _MAX_ROWS)}
        except AbilityUnavailable:
            fallback_reason = "DuckDB not installed"
        except Exception as exc:  # noqa: BLE001
            fallback_reason = f"DuckDB failed ({exc_note(exc)})"
            logger.warning("adapters csv_summary %s",
                           fallback_reason)
        rows, columns, truncated = _read_csv_bounded(path)
        numeric: Dict[str, dict] = {}
        for col in columns:
            values = []
            for row in rows:
                try:
                    value = float(str(row[col]).replace(",", ""))
                    if not math.isfinite(value):
                        raise ValueError("non-finite")
                    values.append(value)
                except (TypeError, ValueError):
                    values = []
                    break
            if values:
                total = math.fsum(values)
                if math.isfinite(total):
                    numeric[col] = {
                        "sum": total, "min": min(values),
                        "max": max(values),
                        "mean": total / len(values)}
        return {"engine": "builtin-csv", "rows": len(rows),
                "columns": columns, "numeric": numeric,
                "truncated": truncated,
                "detail": f"{fallback_reason}; exact "
                          "builtin aggregate"
                          + (" (truncated at "
                             f"{_MAX_ROWS} rows)"
                             if truncated else "")}

    def query_csv(self, path: Path, sql: str) -> dict:
        if not isinstance(sql, str) or len(sql) > 10000:
            raise ValueError("read-only single SELECT only")
        if not re.match(r"(?is)^\s*select\b", sql) or \
                ";" in sql.strip().rstrip(";"):
            raise ValueError("read-only single SELECT only")
        # Strip comments first so FROM/**/ 'file' cannot hide,
        # and ban function-family prefixes (read_csv_auto,
        # pragma_*, duckdb_*) not only exact names.
        _sql_nc = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
        _sql_nc = re.sub(r"--[^\n]*", " ", _sql_nc)
        if re.search(r"(?i)\b(read_\w+|st_read\w*|"
                     r"parquet_\w+|csv_scan|httpfs|attach|copy|"
                     r"install|load|load_extension|getenv|"
                     r"current_setting|pragma\w*|glob|"
                     r"duckdb_\w+|iceberg_\w+|delta_\w+|"
                     r"sqlite_\w+|postgres_\w+|mysql_\w+|"
                     r"information_schema|pg_catalog|"
                     r"json_scan|xlsx_scan|excel_scan|"
                     r"odbc_\w+|spatial_\w+)\b",
                     _sql_nc) \
                or re.search(r"(?i)\b(from|join)\s*['\"]",
                             _sql_nc) \
                or re.search(r"(?i),\s*['\"][^'\"]*['\"]",
                             _sql_nc):
            raise ValueError(
                "table/file functions refused: query the registered "
                "'data' relation only")
        duckdb = _require("duckdb", "pip install duckdb==2.0.1")
        conn = duckdb.connect(":memory:")
        rel = conn.read_csv(str(Path(path)))
        conn.register("data_src", rel)
        conn.execute("CREATE TABLE data AS SELECT * FROM data_src")
        conn.execute("SET enable_external_access=false")
        cur = conn.execute(sql)
        cols = [str(d[0])[:200] for d in cur.description][:_MAX_COLS]
        raw_rows = cur.fetchmany(1001)
        truncated = len(raw_rows) > 1000
        if len(set(cols)) != len(cols):
            truncated = True
        def _cell(value):
            nonlocal truncated
            if isinstance(value, float) and not math.isfinite(value):
                return None
            if isinstance(value, Decimal) \
                    and not value.is_finite():
                return None
            if isinstance(value, str):
                if len(value) > 10000:
                    truncated = True
                return value[:10000]
            if isinstance(value, (bytes, bytearray, list, dict)):
                truncated = True
                return _sanitise_finding(
                    value.decode("utf-8", "replace")
                    if isinstance(value, (bytes, bytearray))
                    else value)
            if isinstance(value, int) \
                    and not isinstance(value, bool) \
                    and abs(value) > 10 ** 18:
                return None
            return value
        rows = [{col: _cell(value) for col, value in
                 zip(cols, row)} for row in raw_rows[:1000]]
        return {"engine": "duckdb", "columns": cols, "rows": rows,
                "truncated": truncated}

    # -- exact chat data answers (tough-b D3) -------------------------
    def analyse_csv(self, path: Path, question: str = "") -> dict:
        """Exact aggregates over a data file. DuckDB SQL when
        present; identical Decimal builtin semantics when absent.
        Duplicate id rows count once (first kept); revenue uses
        completed rows only when a status column exists. Numbers
        are computed here, never by a model."""
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        fallback_reason = "DuckDB not installed"
        try:
            return self._analyse_duckdb(path, question)
        except AbilityUnavailable:
            pass
        except Exception as exc:  # noqa: BLE001
            fallback_reason = f"DuckDB failed ({exc_note(exc)})"
            logger.warning("adapters analyse_csv %s",
                           fallback_reason)
        rows, columns, truncated = _read_csv_bounded(path)
        result = _analyse_rows(rows, columns, question)
        result["engine"] = "builtin-csv-exact"
        result["truncated"] = truncated
        if truncated:
            result["facts"]["truncated"] = True
            result["text"] += (
                f"\n- Truncated at {_MAX_ROWS} rows; figures "
                "cover the rows read, not the whole file.")
        result["detail"] = (
            f"{fallback_reason} (pip install duckdb==2.0.1); "
            "figures computed exactly with the builtin engine"
            + ("; truncated" if truncated else ""))
        return result

    def analyse_csv_text(self, text: str,
                         question: str = "") -> dict:
        if not isinstance(text, str) or len(text) > 5000000:
            raise ValueError("csv text must be a bounded string")
        with tempfile.NamedTemporaryFile(
                "w", suffix=".csv", delete=False,
                encoding="utf-8", newline="") as fh:
            fh.write(text)
            tmp = Path(fh.name)
        try:
            return self.analyse_csv(tmp, question)
        finally:
            tmp.unlink(missing_ok=True)

    def _analyse_duckdb(self, path: Path, question: str) -> dict:
        duckdb = _require("duckdb", "pip install duckdb==2.0.1")
        conn = duckdb.connect(":memory:")
        suffix = path.suffix.lower()
        if suffix in (".csv", ".tsv"):
            rel = conn.read_csv(str(path))
        elif suffix == ".json":
            rel = conn.read_json(str(path))
        elif suffix == ".parquet":
            rel = conn.read_parquet(str(path))
        else:
            raise AbilityUnavailable(
                f"no exact data reader for {suffix}; convert to "
                "CSV or install MarkItDown (pip install "
                "markitdown==0.1.10)")
        conn.register("data_src", rel)
        conn.execute("CREATE TABLE data AS SELECT * FROM data_src")
        conn.execute("SET enable_external_access=false")
        columns = [str(d[0])[:200] for d in conn.execute(
            "SELECT * FROM data LIMIT 0").description][:_MAX_COLS]
        cols = _pick_columns(columns)
        q = lambda name: '"' + name.replace('"', '""') + '"'
        if cols["id"]:
            base = (f"(SELECT * FROM (SELECT *, ROW_NUMBER() OVER "
                    f"(PARTITION BY {q(cols['id'])}) AS _rn FROM data)"
                    f" WHERE _rn = 1)")
        else:
            base = "data"
        facts: Dict[str, Any] = {}
        sql_used: List[str] = []

        def one(sql):
            sql_used.append(sql)
            row = conn.execute(sql).fetchone()
            return row[0] if row else None

        def grouped(sql):
            sql_used.append(sql)
            rows = conn.execute(sql).fetchmany(1001)
            if len(rows) > 1000:
                facts["truncated"] = True
            return {str(k)[:200]: _num(v)
                    for k, v in rows[:1000]}

        facts["unique_rows"] = one(f"SELECT count(*) FROM {base}")
        if isinstance(facts["unique_rows"], int) and \
                facts["unique_rows"] > _MAX_ROWS:
            facts["truncated"] = True
        amount, status = cols["amount"], cols["status"]
        if amount:
            # Valid amounts only in aggregates; NaN/inf/bad/
            # absurd rows are counted as invalid, exactly as
            # the builtin engine counts them.
            cast = f"try_cast({q(amount)} AS DOUBLE)"
            valid = (f"{cast} IS NOT NULL AND isfinite({cast}) "
                     f"AND abs({cast}) <= 1e18")
            completed_where = ""
            if status:
                completed_where = (
                    f" WHERE lower(CAST({q(status)} AS VARCHAR))"
                    f" = 'completed'")
                facts["completed_rows"] = one(
                    f"SELECT count(*) FROM {base}{completed_where}")
                facts["refund_rows"] = one(
                    f"SELECT count(*) FROM {base} WHERE "
                    f"lower(CAST({q(status)} AS VARCHAR)) = 'refund'")
            scope_count = one(
                f"SELECT count(*) FROM {base}{completed_where}")
            valid_count = one(
                f"SELECT count(*) FROM {base}{completed_where}"
                f"{' AND' if completed_where else ' WHERE'} {valid}")
            if isinstance(scope_count, int) and isinstance(
                    valid_count, int) and scope_count > valid_count:
                facts["invalid_amount_rows"] = \
                    scope_count - valid_count
            where = (completed_where
                     + (" AND " if completed_where else " WHERE ")
                     + valid)
            facts["total"] = _num(one(
                f"SELECT sum(CAST({q(amount)} AS DOUBLE)) "
                f"FROM {base}{where}"))
            facts["median"] = _num(one(
                f"SELECT median(CAST({q(amount)} AS DOUBLE)) "
                f"FROM {base}{where}"))
            if cols["customer"]:
                excl = one(
                    f"SELECT sum(CAST({q(amount)} AS DOUBLE)) "
                    f"FROM {base}{where}"
                    f"{' AND' if where else ' WHERE'} "
                    f"CAST({q(cols['customer'])} AS VARCHAR) "
                    f"<> 'test@example.com'")
                if excl is not None and _num(excl) != facts["total"]:
                    facts["total_excl_test"] = _num(excl)
            if cols["region"]:
                facts["by_region"] = grouped(
                    f"SELECT coalesce(nullif(CAST({q(cols['region'])}"
                    f" AS VARCHAR), ''), 'UNKNOWN'), "
                    f"sum(CAST({q(amount)} AS DOUBLE)) "
                    f"FROM {base}{where} GROUP BY 1 ORDER BY 1")
            if cols["date"]:
                facts["by_month"] = grouped(
                    f"SELECT substr(CAST({q(cols['date'])} AS "
                    f"VARCHAR), 1, 7), "
                    f"sum(CAST({q(amount)} AS DOUBLE)) "
                    f"FROM {base}{where} GROUP BY 1 ORDER BY 1")
            if cols["product"]:
                facts["product_counts"] = {
                    str(k): int(v) for k, v in grouped(
                        f"SELECT CAST({q(cols['product'])} AS "
                        f"VARCHAR), count(*) FROM {base}{where} "
                        f"GROUP BY 1 ORDER BY 2 DESC, 1").items()
                    if isinstance(v, (int, float))
                    and math.isfinite(float(v))}
        return {"ok": True, "engine": "duckdb", "columns": columns,
                "facts": facts, "sql": sql_used,
                "truncated": bool(facts.get("truncated")),
                "text": _render_data_facts(path.name, facts,
                                           "DuckDB SQL")}

    def polars_summary(self, path: Path) -> dict:
        polars = _require("polars", "pip install polars==2.2.0")
        frame = polars.read_csv(str(path))
        return {"engine": "polars",
                "rows": int(frame.height),
                "columns": [str(c)[:200] for c in
                            list(frame.columns)[:_MAX_COLS]],
                "truncated": bool(frame.height > _MAX_ROWS)}


def _num(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(out):
        return None
    return int(out) if out == int(out) and abs(out) < 1e15 else out


def _pick_columns(columns: Sequence[str]) -> Dict[str, Optional[str]]:
    lower = {c.lower(): c for c in columns}

    def pick(*names, suffix=None):
        for name in names:
            if name in lower:
                return lower[name]
        if suffix:
            for low, orig in lower.items():
                if low.endswith(suffix):
                    return orig
        return None

    return {
        "id": pick("order_id", "id", suffix="_id"),
        "amount": pick("amount", "total", "revenue", "price",
                       "value", "sales"),
        "status": pick("status", "state"),
        "date": pick("date", "order_date", "created_at", "month"),
        "region": pick("region", "area", "zone"),
        "product": pick("product", "item", "category"),
        "customer": pick("customer", "email", "customer_email",
                         "user"),
    }


def _dec(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None
    # NaN/inf and absurd magnitudes are invalid amounts, not
    # figures: they must be counted, never crash or total.
    if not out.is_finite() or abs(out) > Decimal(10) ** 18:
        return None
    return out


def _analyse_rows(rows: List[dict], columns: List[str],
                  question: str = "") -> dict:
    cols = _pick_columns(columns)
    seen, unique = set(), []
    for row in rows:
        if cols["id"]:
            key = row.get(cols["id"])
            # Missing/blank ids are unknown identity, not one
            # shared row: never dedupe them together.
            if key is not None and str(key).strip() != "":
                if key in seen:
                    continue
                seen.add(key)
        unique.append(row)
    facts: Dict[str, Any] = {"unique_rows": len(unique)}
    amount, status = cols["amount"], cols["status"]
    if amount:
        if status:
            completed = [r for r in unique if str(
                r.get(status, "")).lower() == "completed"]
            facts["completed_rows"] = len(completed)
            facts["refund_rows"] = sum(
                1 for r in unique
                if str(r.get(status, "")).lower() == "refund")
        else:
            completed = unique
        values = [v for v in (_dec(r.get(amount))
                              for r in completed) if v is not None]
        invalid = len(completed) - len(values)
        if invalid:
            # Bad/NaN/inf amounts are excluded AND counted:
            # an "exact" total must not silently drop rows.
            facts["invalid_amount_rows"] = invalid
        facts["total"] = _num(sum(values, Decimal(0)))
        facts["median"] = _num(statistics.median(values)) \
            if values else None
        if cols["customer"]:
            excl = sum((v for r in completed
                        if str(r.get(cols["customer"], ""))
                        != "test@example.com"
                        for v in [_dec(r.get(amount))]
                        if v is not None), Decimal(0))
            if _num(excl) != facts["total"]:
                facts["total_excl_test"] = _num(excl)
        for fact_key, col, key_fn in (
                ("by_region", cols["region"],
                 lambda r: str(r.get(cols["region"]) or "UNKNOWN")),
                ("by_month", cols["date"],
                 lambda r: str(r.get(cols["date"], ""))[:7])):
            if col:
                grouped: Dict[str, Decimal] = {}
                for row in completed:
                    val = _dec(row.get(amount))
                    if val is not None:
                        grouped[key_fn(row)] = grouped.get(
                            key_fn(row), Decimal(0)) + val
                if len(grouped) > 1000:
                    facts["truncated"] = True
                _merged: Dict[str, Decimal] = {}
                for k in sorted(grouped)[:1000]:
                    _merged[k[:200]] = _merged.get(
                        k[:200], Decimal(0)) + grouped[k]
                if len(_merged) != min(len(grouped), 1000):
                    facts["truncated"] = True
                facts[fact_key] = {
                    k: _num(v) for k, v in _merged.items()}
        if cols["product"]:
            counts: Dict[str, int] = {}
            for row in completed:
                name = str(row.get(cols["product"], ""))
                counts[name] = counts.get(name, 0) + 1
            if len(counts) > 1000:
                facts["truncated"] = True
            _pcounts: Dict[str, int] = {}
            for k, v in counts.items():
                _pcounts[k[:200]] = _pcounts.get(k[:200], 0) + v
            if len(_pcounts) != len(counts):
                facts["truncated"] = True
            facts["product_counts"] = dict(sorted(
                _pcounts.items(),
                key=lambda kv: (-kv[1], kv[0]))[:1000])
    return {"ok": True, "columns": columns, "facts": facts,
            "text": _render_data_facts("data", facts, "exact builtin")}


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _render_data_facts(name: str, facts: dict, engine: str) -> str:
    lines = [f"Exact figures for {name} (computed with {engine}, "
             "not model-estimated):"]
    if "unique_rows" in facts:
        lines.append(f"- Unique rows (duplicate ids counted once): "
                     f"{_fmt(facts['unique_rows'])}")
    if "completed_rows" in facts:
        lines.append(f"- Completed rows: "
                     f"{_fmt(facts['completed_rows'])}")
    if facts.get("total") is not None:
        scope = "completed " if "completed_rows" in facts else ""
        lines.append(f"- Total {scope}amount: {_fmt(facts['total'])}")
    if facts.get("total_excl_test") is not None:
        lines.append("- Total excluding test@example.com: "
                     f"{_fmt(facts['total_excl_test'])}")
    if facts.get("median") is not None:
        lines.append(f"- Median amount: {_fmt(facts['median'])}")
    if "refund_rows" in facts:
        lines.append(f"- Refund rows: {_fmt(facts['refund_rows'])}")
    if facts.get("invalid_amount_rows"):
        lines.append(
            "- Invalid amount rows excluded from totals: "
            f"{_fmt(facts['invalid_amount_rows'])}")
    if facts.get("truncated"):
        lines.append("- Truncated: figures cover only the "
                     "bounded rows/groups read.")
    for key, label in (("by_region", "By region"),
                       ("by_month", "By month"),
                       ("product_counts", "Product counts")):
        if facts.get(key):
            items = list(facts[key].items())
            inner = ", ".join(
                f"{k}: {_fmt(v)}" for k, v in items[:100])
            if len(items) > 100:
                inner += f", [truncated: {len(items) - 100} more]"
            lines.append(f"- {label}: {inner}")
    text = "\n".join(lines)
    if len(text) > 20000:
        text = text[:20000] + "\n- [truncated]"
    return text


_DATA_INTENT = re.compile(
    r"(?i)\b(analy[sz]e|total|revenue|sum|median|average|mean|"
    r"count|how many|group|breakdown|sales|data)\b")
_DATA_FILE = re.compile(
    r"(?i)([\w~][\w./\\-]*\.(?:csv|tsv|parquet|json|xlsx))\b")


def chat_data_answer(text: str,
                     roots: Sequence[Path] = ()) -> Optional[dict]:
    """Route a chat data question to exact SQL when data is present.

    Returns None when this is not a data question (model lane keeps
    it); an honest missing-file result when a named data file cannot
    be found, so totals are never fabricated (tough-b D3)."""
    if not isinstance(text, str) or not text \
            or len(text) > 5000000 \
            or not _DATA_INTENT.search(text):
        return None
    if re.search(r"(?i)\b(delete|remove|write|create|script|code|"
                 r"rename|move)\b", text):
        return None
    # Roots are a confinement boundary when supplied: a named
    # file (or a symlink inside a root) that resolves outside
    # every root is not read.  With no roots, cwd is the root.
    root_list = []
    _roots_truncated = False
    if isinstance(roots, (str, bytes)):
        return {"ok": False, "engine": "none",
                "text": "Data roots are malformed; refusing "
                        "to widen the search to the cwd."}
    if roots:
        try:
            _root_iter = iter(roots)
        except TypeError:
            return {"ok": False, "engine": "none",
                    "text": "Data roots are malformed; refusing "
                            "to widen the search to the cwd."}
        for root in _root_iter:
            if len(root_list) >= 20:
                _roots_truncated = True
                break
            try:
                root_list.append(Path(root).resolve())
            except Exception:
                _roots_truncated = True
                continue
    if _roots_truncated:
        return {"ok": False, "engine": "none",
                "truncated": True,
                "text": "Too many/malformed data roots; refusing "
                        "a truncated confinement search."}
    if not root_list:
        root_list = [Path.cwd().resolve()]
    def _confined(candidate):
        try:
            resolved = Path(candidate).resolve()
        except Exception:
            return None
        if any(resolved == root or root in resolved.parents
               for root in root_list):
            return resolved
        return None
    match = _DATA_FILE.search(text)
    if match:
        ref = match.group(1).strip("`'\"")
        candidates = [Path(ref).expanduser()]
        for root in root_list:
            candidates.append(root / ref)
        found = None
        for candidate in candidates:
            confined = _confined(candidate)
            if confined is not None and confined.is_file():
                found = confined
                break
        if found is None:
            name = Path(ref).name
            for root in root_list:
                if root.is_dir():
                    hits = []
                    _scan_truncated = False
                    for scanned, cand in enumerate(
                            root.rglob(name)):
                        if scanned >= 20000:
                            _scan_truncated = True
                            break
                        if len(hits) >= 2:
                            break
                        confined = _confined(cand)
                        if confined is not None \
                                and confined.is_file():
                            hits.append(confined)
                    if len(hits) > 1:
                        return {"ok": False, "engine": "none",
                                "ambiguous_file": name[:200],
                                "text": (
                                    f"Multiple files named '{name}' "
                                    "match in the places I can read, "
                                    "so the data file is ambiguous; "
                                    "I will not guess which one. "
                                    "Share the full path and I will "
                                    "compute exact figures.")}
                    if _scan_truncated:
                        return {"ok": False, "engine": "none",
                                "truncated": True,
                                "text": "Data file search was "
                                        "truncated; the match may "
                                        "be ambiguous, so I will "
                                        "not guess which file."}
                    if hits:
                        found = hits[0]
                        break
        if found is None:
            return {"ok": False, "engine": "none",
                    "missing_file": ref[:500],
                    "text": (f"I could not find the data file "
                             f"'{ref[:200]}' in the places I can "
                             "read, so I will not guess its "
                             "totals. Share the file or its full "
                             "path and I will compute exact "
                             "figures with DuckDB SQL.")}
        if found.suffix.lower() == ".xlsx":
            return {"ok": False, "engine": "none",
                    "text": ("Exact SQL analysis needs CSV/Parquet/"
                             "JSON here; convert the spreadsheet to "
                             "CSV (or install MarkItDown: pip install "
                             "markitdown==0.1.10) and I will compute "
                             "the figures exactly.")}
        return DataAdapter().analyse_csv(found, text)
    # Inline CSV pasted into the chat.
    _all_lines = text.splitlines()
    lines = [ln for ln in _all_lines[:_MAX_ROWS + 1]
             if ln.count(",") >= 2]
    if len(_all_lines) > _MAX_ROWS + 1 and len(lines) >= 3:
        return {"ok": False, "engine": "none", "truncated": True,
                "text": "Inline CSV is too large; refusing "
                        "figures from a truncated paste."}
    if len(lines) >= 3 and re.search(
            r"(?i)(amount|total|status|date|region|product)",
            lines[0]):
        return DataAdapter().analyse_csv_text("\n".join(lines), text)
    return None


def data_analysis() -> DataAdapter:
    return DataAdapter()


class PolarsAdapter(DataAdapter):
    def csv_summary(self, path: Path) -> dict:
        return self.polars_summary(path)


def polars_analysis() -> PolarsAdapter:
    return PolarsAdapter()


class DoclingAdapter(DocumentsAdapter):
    def convert(self, path: Path) -> dict:
        path = _refuse_dash_path(path)
        if not path.is_file():
            raise AbilityUnavailable(
                "document not found or not a regular file")
        docling = _require("docling", "pip install docling==2.158.0")
        converter = docling.DocumentConverter()
        result = converter.convert(str(path))
        raw = result.document.export_to_markdown()
        text, truncated = _bounded_text(raw)
        return {"engine": "docling", "markdown": text,
                "chars": len(text),
                "ok": isinstance(raw, str) and bool(text.strip())
                and not truncated,
                "truncated": truncated}


def docling_documents() -> DoclingAdapter:
    return DoclingAdapter()


# -- security scanners (pinned external) ---------------------------------------------
_SCAN_ARGV = {
    "gitleaks": lambda root: ["gitleaks", "detect", "--source",
                              str(root), "--no-git",
                              "--report-format", "json"],
    "osv-scanner": lambda root: ["osv-scanner", "scan", "source",
                                 "-r", str(root),
                                 "--format", "json"],
    "trivy": lambda root: ["trivy", "fs", "--format", "json",
                           "--scanners", "vuln,secret", str(root)],
}


class SecurityScannerAdapter:
    def __init__(self, tool: str):
        self.tool = tool

    def scan(self, root: Path, *, runner: Any = None) -> dict:
        if self.tool not in _SCAN_ARGV:
            raise AbilityUnavailable(
                "unknown security scanner; pinned tools only")
        if shutil.which(self.tool) is None:
            raise AbilityUnavailable(
                f"{self.tool} not installed; pinned external "
                "binary, hash-verified, never curl|sh latest")
        root = _refuse_dash_path(root)
        argv = _SCAN_ARGV[self.tool](root)
        if runner is None:
            from friday.terminal.runner import TerminalRunner
            runner = TerminalRunner(Path(root))
        result = runner.run(argv, timeout_s=300)
        findings = []
        parse_error = ""
        stdout = getattr(result, "stdout", "")
        if not isinstance(stdout, str):
            stdout = ""
            parse_error = ("scanner output was not text; "
                           "findings unknown, not clean")
        if not parse_error and len(stdout) > 2_000_000:
            parse_error = ("scanner output over cap; "
                           "findings unknown, not clean")
        if not parse_error and not stdout.strip():
            parse_error = ("scanner produced no output; "
                           "findings unknown, not clean")
        try:
            parsed = json.loads(stdout or "[]")
            if isinstance(parsed, list):
                findings = parsed
            elif isinstance(parsed, dict):
                if parsed.get("error") or parsed.get("errors") \
                        or parsed.get("Errors") \
                        or parsed.get("truncated") is True:
                    raise ValueError(
                        "scanner reported an explicit failure")
                if "Results" not in parsed \
                        and "results" not in parsed:
                    raise ValueError(
                        "scanner object has no results field")
                raw = parsed.get("Results", parsed.get("results", []))
                if not isinstance(raw, list):
                    raise ValueError("results is not a list")
                for entry in raw:
                    if isinstance(entry, dict) and \
                            isinstance(entry.get("packages"), list):
                        for pkg in entry["packages"]:
                            if len(findings) > _MAX_FINDINGS:
                                break
                            findings.append({
                                "source": entry.get("source"),
                                **(pkg if isinstance(pkg, dict)
                                   else {"package": pkg})})
                    elif isinstance(entry, dict) and \
                            "packages" in entry:
                        raise ValueError("packages is not a list")
                    else:
                        findings.append(entry)
            else:
                raise ValueError("scanner output is not a "
                                 "list/object")
        except ValueError as exc:
            findings = []
            parse_error = (f"scanner output unparseable "
                           f"({type(exc).__name__}); findings "
                           f"unknown, not clean")
        truncated = len(findings) > _MAX_FINDINGS or \
            getattr(result, "truncated", False) not in (False, None)
        findings = [_sanitise_finding(f)
                    for f in findings[:_MAX_FINDINGS]]
        returncode = getattr(result, "returncode", None)
        _rc_corrupt = returncode is not None and (
            isinstance(returncode, bool)
            or not isinstance(returncode, int))
        if _rc_corrupt:
            returncode = None
            parse_error = parse_error or (
                "scanner returncode corrupt; findings unknown")
        # gitleaks/osv exit 1 WITH findings = scan succeeded.
        # Strict ok, no timeout/truncation: a partial scan is
        # never "clean".
        ok = (not parse_error) and not truncated and (
            (_result_ok(result)
             and returncode in (0, None))
            or (returncode == 1 and bool(findings)
                and getattr(result, "timed_out", False)
                in (False, None)
                and getattr(result, "truncated", False)
                in (False, None)))
        detail = parse_error or _redact(
            getattr(result, "detail", ""))[:500] or _redact(
            getattr(result, "stderr", ""))[:500]
        if truncated and not parse_error:
            detail = (detail + "; " if detail else "") + \
                "scan output truncated; findings partial"
        return {"tool": self.tool, "ok": ok,
                "returncode": returncode,
                "findings": findings,
                "truncated": truncated,
                "detail": detail}


def security_scanner(tool: str) -> SecurityScannerAdapter:
    return SecurityScannerAdapter(tool)


# -- grounding / translation interfaces ------------------------------------------------
class GroundingAdapter:
    """OmniParser v3 MIT fallback interface; never vision-first."""

    def locate(self, image_path: Path, query: str) -> dict:
        raise AbilityUnavailable(
            "OmniParser v3 MIT weights are an opt-in sidecar "
            "download (hash-pinned); UIA/DOM/OCR lanes run first. "
            "AGPL checkpoints are rejected by the registry.")

    @staticmethod
    def zoom_crop(box: tuple, image_size: tuple,
                  factor: float = 2.0) -> tuple:
        """Zoom-refine geometry: crop around a coarse box."""
        if not isinstance(box, (list, tuple)) or \
                not isinstance(image_size, (list, tuple)):
            raise ValueError("zoom_crop geometry must be numeric")
        try:
            x, y, w, h = box
            width, height = image_size
            if any(isinstance(v, bool) or not isinstance(
                    v, (int, float)) for v in
                    (x, y, w, h, width, height, factor)):
                raise ValueError("zoom_crop geometry must be numeric")
            values = [float(v) for v in (x, y, w, h, width,
                                         height, factor)]
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "zoom_crop geometry must be numeric") from exc
        if any(isinstance(v, bool) for v in
               (x, y, w, h, width, height, factor)) or any(
                not math.isfinite(v) for v in values):
            raise ValueError(
                "zoom_crop geometry must be finite")
        x, y, w, h, width, height, factor = values
        if w <= 0 or h <= 0 or width <= 0 or height <= 0 \
                or factor <= 0:
            raise ValueError(
                "zoom_crop sizes/factor must be positive")
        factor = min(factor, 100.0)
        cx, cy = x + w / 2, y + h / 2
        cw, ch = min(width, w * factor * 2), \
            min(height, h * factor * 2)
        x0 = max(0, min(width - cw, cx - cw / 2))
        y0 = max(0, min(height - ch, cy - ch / 2))
        return (int(x0), int(y0), int(cw), int(ch))


def grounding() -> GroundingAdapter:
    return GroundingAdapter()


_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_HINGLISH_WORDS = {"hai", "nahi", "karo", "kar", "mujhe", "bhai",
                   "kal", "aaj", "yaad", "bhejo", "chalu", "band",
                   "kya", "mera", "tum", "rakho", "baje", "baad"}


class TranslationAdapter:
    def detect(self, text: str) -> dict:
        if not isinstance(text, str):
            raise ValueError("text must be a string")
        truncated = len(text) > 100000
        text = text[:100000]
        if _DEVANAGARI.search(text):
            script = "devanagari"
        elif set(re.findall(r"[a-z]+", text.lower())) & \
                _HINGLISH_WORDS:
            script = "roman-hinglish"
        else:
            script = "latin"
        return {"script": script, "truncated": truncated,
                "route": ("indictrans2" if script == "devanagari"
                          else "llm-transliteration"
                          if script == "roman-hinglish"
                          else "passthrough")}

    def translate(self, text: str, *, target: str = "hi") -> dict:
        detected = self.detect(text)
        raise AbilityUnavailable(
            "IndicTrans2 distilled pack is an opt-in download "
            "(MIT, hash-pinned); Roman Hinglish routes to the "
            f"LLM transliteration layer. Detected: {detected}")


def translation() -> TranslationAdapter:
    return TranslationAdapter()


# -- media (FFmpeg external) ----------------------------------------------------------------
class MediaAdapter:
    def probe(self, path: Path, *, runner: Any = None) -> dict:
        if isinstance(path, str) and (
                "://" in path or (
                    re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", path)
                    and not re.match(r"^[A-Za-z]:[\\/]", path))):
            raise AbilityUnavailable(
                "media probe path must be a local file, "
                "not a URL/protocol")
        path = _refuse_dash_path(path)
        if shutil.which("ffprobe") is None:
            raise AbilityUnavailable(
                "ffprobe not installed; user-installed FFmpeg "
                "via winget, build licence checked (ffmpeg -L)")
        argv = ["ffprobe", "-v", "quiet", "-print_format", "json",
                "-show_format", "-show_streams", str(path)]
        if runner is None:
            from friday.terminal.runner import TerminalRunner
            runner = TerminalRunner(Path(path).parent)
        result = runner.run(argv, timeout_s=60)
        parse_error = ""
        stdout = getattr(result, "stdout", "")
        try:
            if isinstance(stdout, str) \
                    and len(stdout) > 2_000_000:
                raise ValueError("probe output over cap")
            data = json.loads(stdout or "{}") \
                if isinstance(stdout, str) else None
            if not isinstance(data, dict):
                raise ValueError("probe output is not an object")
            if not isinstance(data.get("format", {}), dict) \
                    or not isinstance(data.get("streams", []), list):
                raise ValueError("probe format/streams malformed")
            if data.get("error") or data.get("errors"):
                raise ValueError("probe reported explicit failure")
            if any(not isinstance(s, dict)
                   for s in data.get("streams", [])):
                raise ValueError("probe stream entry malformed")
        except ValueError as exc:
            data = {}
            parse_error = (f"ffprobe output unparseable "
                           f"({type(exc).__name__})")
        if not parse_error and not data.get("format") \
                and not data.get("streams"):
            parse_error = ("ffprobe returned no format/streams; "
                           "probe unknown, not a media file")
        streams = data.get("streams", [])[:100]
        detail = parse_error or _redact(
            getattr(result, "detail", ""))[:500] or _redact(
            getattr(result, "stderr", ""))[:500] or (
            "" if _result_ok(result) else "ffprobe failed")
        _streams_truncated = len(data.get("streams", [])) > 100
        return {"ok": _result_ok(result) and not parse_error
                and not _streams_truncated,
                "format": _sanitise_finding(data.get("format", {})),
                "streams": [_sanitise_finding(s) for s in streams],
                "truncated": len(data.get("streams", [])) > 100
                or getattr(result, "truncated", False) is True,
                "detail": detail}

    def licence(self, *, runner: Any = None) -> dict:
        if shutil.which("ffmpeg") is None:
            raise AbilityUnavailable("ffmpeg not installed")
        if runner is None:
            from friday.terminal.runner import TerminalRunner
            runner = TerminalRunner(Path.cwd())
        result = runner.run(["ffmpeg", "-version"], timeout_s=30)
        stdout = getattr(result, "stdout", "")
        stderr = getattr(result, "stderr", "")
        text = (stdout if isinstance(stdout, str) else "") + \
            (stderr if isinstance(stderr, str) else "")
        # Unknown unless the probe actually succeeded AND the
        # output looks like an ffmpeg version banner with a
        # configuration line to judge the build from.
        if not _result_ok(result) or "ffmpeg version" not in \
                text.lower() or "configuration:" not in \
                text.lower():
            return {"gpl_build": None, "bundlable": False,
                    "detail": ("ffmpeg licence unknown: version "
                               "probe failed or unrecognised; "
                               "treated as external only, "
                               "never bundled")}
        gpl = "--enable-gpl" in text.lower()
        nonfree = "--enable-nonfree" in text.lower()
        return {"gpl_build": gpl, "nonfree_build": nonfree,
                "bundlable": False,
                "detail": ("GPL build: external subprocess only, "
                           "never bundled" if gpl else
                           "nonfree build: external subprocess "
                           "only, never bundled" if nonfree else
                           "LGPL-class build: still external, "
                           "never bundled")}


def media() -> MediaAdapter:
    return MediaAdapter()
