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
import io
import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional


class AbilityUnavailable(RuntimeError):
    pass


def _require(module: str, install: str):
    try:
        __import__(module)
    except ImportError:
        raise AbilityUnavailable(
            f"{module} not installed; first-use install: {install}")
    import importlib
    return importlib.import_module(module)


# -- documents ---------------------------------------------------------------
class DocumentsAdapter:
    """MarkItDown fast path, Docling quality path, text fallback."""

    def convert(self, path: Path) -> dict:
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(str(path))
        try:
            markitdown = _require("markitdown",
                                  "pip install markitdown==0.1.10")
            result = markitdown.MarkItDown(
                enable_plugins=False).convert(str(path))
            text = getattr(result, "markdown", None) or \
                getattr(result, "text_content", "")
            return {"engine": "markitdown", "markdown": text,
                    "chars": len(text)}
        except AbilityUnavailable:
            pass
        if path.suffix.lower() in (".txt", ".md", ".csv", ".json",
                                   ".log"):
            text = path.read_text(encoding="utf-8",
                                  errors="replace")
            return {"engine": "builtin-text", "markdown": text,
                    "chars": len(text),
                    "detail": "MarkItDown not installed; plain "
                              "text read directly"}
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
        lines = [p.text for p in doc.paragraphs if p.text]
        for table in doc.tables:
            for row in table.rows:
                lines.append(" | ".join(c.text for c in row.cells))
        text = "\n".join(lines)
        return {"engine": "python-docx", "markdown": text,
                "chars": len(text)}

    def _xlsx_text(self, path: Path) -> dict:
        openpyxl = _require("openpyxl",
                            "pip install openpyxl==3.1.5")
        wb = openpyxl.load_workbook(str(path), read_only=True,
                                    data_only=True)
        lines = []
        for sheet in wb.worksheets:
            lines.append(f"## {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                lines.append(" | ".join(
                    "" if c is None else str(c) for c in row))
        text = "\n".join(lines)
        return {"engine": "openpyxl", "markdown": text,
                "chars": len(text)}


def documents() -> DocumentsAdapter:
    return DocumentsAdapter()


class OfficeWriteAdapter:
    def write_docx(self, path: Path, title: str,
                   paragraphs: List[str]) -> dict:
        docx = _require("docx", "pip install python-docx==1.1.2")
        doc = docx.Document()
        if title:
            doc.add_heading(title, level=1)
        for para in paragraphs:
            doc.add_paragraph(para)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(path))
        return {"path": str(path), "bytes": path.stat().st_size}

    def write_xlsx(self, path: Path, rows: List[list],
                   sheet: str = "Sheet") -> dict:
        openpyxl = _require("openpyxl",
                            "pip install openpyxl==3.1.5")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet[:31]
        for row in rows:
            ws.append(row)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(path))
        return {"path": str(path), "bytes": path.stat().st_size,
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
            txts = [row[1] for row in result[0]]
            scores = [row[2] for row in result[0]]
        txts = list(txts or [])
        return {"engine": "rapidocr", "text": "\n".join(txts),
                "lines": txts,
                "confidence": (sum(scores) / len(scores)
                               if scores else None)}


def ocr() -> OcrAdapter:
    return OcrAdapter()


# -- web reader ------------------------------------------------------------------
class WebReaderAdapter:
    def extract(self, html_text: str, url: str = "") -> dict:
        try:
            trafilatura = _require(
                "trafilatura", "pip install trafilatura==2.4.0")
            text = trafilatura.extract(
                html_text, url=url or None,
                include_comments=False) or ""
            meta = trafilatura.extract_metadata(html_text)
            return {"engine": "trafilatura", "text": text,
                    "title": getattr(meta, "title", None),
                    "chars": len(text)}
        except AbilityUnavailable:
            pass
        # Builtin fallback: strip tags, keep paragraph breaks.
        title_match = re.search(r"<title[^>]*>(.*?)</title>",
                                html_text, re.IGNORECASE | re.DOTALL)
        body = re.sub(r"(?is)<(script|style|nav|footer|header)"
                      r".*?</\1>", " ", html_text)
        body = re.sub(r"(?i)</(p|div|li|h[1-6])>", "\n", body)
        text = html.unescape(re.sub(r"<[^>]+>", " ", body))
        text = "\n".join(line.strip() for line in
                         text.splitlines() if line.strip())
        return {"engine": "builtin-html", "text": text,
                "title": html.unescape(title_match.group(1).strip())
                if title_match else None, "chars": len(text),
                "detail": "Trafilatura not installed; builtin "
                          "extraction is rougher"}


def web_reader() -> WebReaderAdapter:
    return WebReaderAdapter()


# -- data ---------------------------------------------------------------------------
class DataAdapter:
    """DuckDB/Polars when present; exact builtin CSV aggregate else.

    Numbers always trace to a computed cell, never LLM arithmetic.
    """

    def csv_summary(self, path: Path) -> dict:
        path = Path(path)
        try:
            duckdb = _require("duckdb", "pip install duckdb==2.0.1")
            conn = duckdb.connect(":memory:")
            conn.execute("SET enable_external_access=false")
            rows = conn.execute(
                "SELECT count(*) FROM read_csv_auto(?)",
                [str(path)]).fetchone()[0]
            cols = [d[0] for d in conn.execute(
                "SELECT * FROM read_csv_auto(?) LIMIT 0",
                [str(path)]).description]
            return {"engine": "duckdb", "rows": rows,
                    "columns": cols}
        except AbilityUnavailable:
            pass
        with path.open(newline="", encoding="utf-8",
                       errors="replace") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            columns = reader.fieldnames or []
        numeric: Dict[str, dict] = {}
        for col in columns:
            values = []
            for row in rows:
                try:
                    values.append(float(str(row[col])
                                        .replace(",", "")))
                except (TypeError, ValueError):
                    values = []
                    break
            if values:
                numeric[col] = {
                    "sum": sum(values), "min": min(values),
                    "max": max(values),
                    "mean": sum(values) / len(values)}
        return {"engine": "builtin-csv", "rows": len(rows),
                "columns": columns, "numeric": numeric,
                "detail": "DuckDB/Polars not installed; exact "
                          "builtin aggregate"}

    def query_csv(self, path: Path, sql: str) -> dict:
        duckdb = _require("duckdb", "pip install duckdb==2.0.1")
        if not re.match(r"(?is)^\s*select\b", sql) or \
                ";" in sql.strip().rstrip(";"):
            raise ValueError("read-only single SELECT only")
        conn = duckdb.connect(":memory:")
        view = str(Path(path)).replace("'", "''")
        conn.execute(
            f"CREATE VIEW data AS SELECT * FROM "
            f"read_csv_auto('{view}')")
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, row))
                for row in cur.fetchmany(1000)]
        return {"engine": "duckdb", "columns": cols, "rows": rows}


def data_analysis() -> DataAdapter:
    return DataAdapter()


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
        if shutil.which(self.tool) is None:
            raise AbilityUnavailable(
                f"{self.tool} not installed; pinned external "
                "binary, hash-verified, never curl|sh latest")
        argv = _SCAN_ARGV[self.tool](Path(root))
        if runner is None:
            from friday.terminal.runner import TerminalRunner
            runner = TerminalRunner(Path(root))
        result = runner.run(argv, timeout_s=300)
        findings = []
        try:
            parsed = json.loads(result.stdout or "[]")
            findings = parsed if isinstance(parsed, list) else \
                parsed.get("Results", parsed.get("results", []))
        except ValueError:
            findings = []
        return {"tool": self.tool, "ok": result.ok,
                "returncode": result.returncode,
                "findings": findings,
                "detail": result.detail or result.stderr[:500]}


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
        x, y, w, h = box
        width, height = image_size
        cx, cy = x + w / 2, y + h / 2
        cw, ch = min(width, w * factor * 2), min(height, h * factor * 2)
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
        if _DEVANAGARI.search(text):
            script = "devanagari"
        elif set(re.findall(r"[a-z]+", text.lower())) & \
                _HINGLISH_WORDS:
            script = "roman-hinglish"
        else:
            script = "latin"
        return {"script": script,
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
        try:
            data = json.loads(result.stdout or "{}")
        except ValueError:
            data = {}
        return {"ok": result.ok, "format": data.get("format", {}),
                "streams": data.get("streams", []),
                "detail": result.detail}

    def licence(self, *, runner: Any = None) -> dict:
        if shutil.which("ffmpeg") is None:
            raise AbilityUnavailable("ffmpeg not installed")
        if runner is None:
            from friday.terminal.runner import TerminalRunner
            runner = TerminalRunner(Path.cwd())
        result = runner.run(["ffmpeg", "-version"], timeout_s=30)
        text = result.stdout + result.stderr
        gpl = "--enable-gpl" in text
        return {"gpl_build": gpl,
                "bundlable": False,
                "detail": ("GPL build: external subprocess only, "
                           "never bundled" if gpl else
                           "LGPL-class build: still external, "
                           "never bundled")}


def media() -> MediaAdapter:
    return MediaAdapter()
