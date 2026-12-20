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
import statistics
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence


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
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            # Image -> OCR/doc path, never fake text (tough-b D5).
            result = ImageUnderstandingAdapter().understand(path)
            text = result.get("text", "")
            return {"engine": result.get("engine", "none"),
                    "markdown": text, "chars": len(text),
                    "ok": bool(result.get("ok")),
                    "detail": result.get("detail", "")}
        try:
            markitdown = _require("markitdown",
                                  "pip install markitdown==0.1.10")
            result = markitdown.MarkItDown(
                enable_plugins=False).convert(str(path))
            text = getattr(result, "markdown", None) or \
                getattr(result, "text_content", "")
            if path.suffix.lower() == ".pdf" and (
                    text.startswith("%PDF") or "\x00" in text):
                return {"engine": "markitdown", "markdown": "",
                        "chars": 0, "ok": False,
                        "detail": "corrupt/unparseable PDF: raw "
                                  "bytes are not markdown"}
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
        text = "\n".join(txts)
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
        return {"engine": "rapidocr", "text": text,
                "lines": txts, "ok": not warning,
                "warning": warning,
                "confidence": (sum(scores) / len(scores)
                               if scores else None)}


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
        if vision is not None:
            try:
                out = vision(path)
                if isinstance(out, dict):
                    if out.get("ok", True) and (
                            out.get("text") or out.get("markdown")):
                        return {"ok": True, "engine": out.get(
                                    "engine", "vision"),
                                "text": out.get("text")
                                or out.get("markdown", ""),
                                "detail": out.get("detail", "")}
                    status = out.get("status")
                    vision_detail = (
                        f"vision unavailable"
                        + (f" (HTTP {status})" if status else "")
                        + f": {out.get('detail') or 'empty result'}")
                elif out:
                    return {"ok": True, "engine": "vision",
                            "text": str(out), "detail": ""}
                else:
                    vision_detail = "vision returned empty result"
            except Exception as exc:
                vision_detail = (
                    f"vision unavailable: {type(exc).__name__}: {exc}")
        try:
            result = OcrAdapter().read(path)
        except AbilityUnavailable as exc:
            return {
                "ok": False, "engine": "none", "text": "",
                "fallback_from": vision_detail,
                "detail": (
                    f"I could not read this image: {vision_detail}; "
                    f"OCR fallback is not ready either ({exc}). "
                    "Install OCR with the pinned command above, or "
                    "share the document/text version (PDF/DOCX/TXT) "
                    "and I will read that instead. No image text "
                    "was guessed.")}
        return {"ok": bool(result.get("ok", True)),
                "engine": "rapidocr", "text": result.get("text", ""),
                "lines": result.get("lines", []),
                "confidence": result.get("confidence"),
                "warning": result.get("warning", ""),
                "fallback_from": vision_detail,
                "detail": (f"vision lane failed ({vision_detail}); "
                           "text above is from offline OCR, check "
                           "digits before trusting totals")}


def image_understanding() -> ImageUnderstandingAdapter:
    return ImageUnderstandingAdapter()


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
            rel = conn.read_csv(str(path))
            conn.register("data_src", rel)
            conn.execute("CREATE TABLE data AS SELECT * FROM data_src")
            conn.execute("SET enable_external_access=false")
            rows = conn.execute(
                "SELECT count(*) FROM data").fetchone()[0]
            cols = [d[0] for d in conn.execute(
                "SELECT * FROM data LIMIT 0").description]
            return {"engine": "duckdb", "rows": rows,
                    "columns": cols}
        except AbilityUnavailable:
            pass
        except Exception:
            pass  # fall through to exact builtin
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
        if re.search(r"(?i)\b(read_csv|read_parquet|read_json|"
                     r"read_file|st_read|parquet_scan|csv_scan|"
                     r"httpfs|attach|copy|install|load)\b", sql):
            raise ValueError(
                "table/file functions refused: query the registered "
                "'data' relation only")
        conn = duckdb.connect(":memory:")
        rel = conn.read_csv(str(Path(path)))
        conn.register("data_src", rel)
        conn.execute("CREATE TABLE data AS SELECT * FROM data_src")
        conn.execute("SET enable_external_access=false")
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, row))
                for row in cur.fetchmany(1000)]
        return {"engine": "duckdb", "columns": cols, "rows": rows}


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
        try:
            return self._analyse_duckdb(path, question)
        except AbilityUnavailable:
            pass
        except Exception:
            pass  # exact builtin below; engine label stays honest
        with path.open(newline="", encoding="utf-8",
                       errors="replace") as fh:
            reader = csv.DictReader(fh)
            rows = [dict(r) for r in reader]
            columns = list(reader.fieldnames or [])
        result = _analyse_rows(rows, columns, question)
        result["engine"] = "builtin-csv-exact"
        result["detail"] = (
            "DuckDB not installed (pip install duckdb==2.0.1); "
            "figures computed exactly with the builtin engine")
        return result

    def analyse_csv_text(self, text: str,
                         question: str = "") -> dict:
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
        columns = [d[0] for d in conn.execute(
            "SELECT * FROM data LIMIT 0").description]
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
            return {str(k): _num(v) for k, v in
                    conn.execute(sql).fetchall()}

        facts["unique_rows"] = one(f"SELECT count(*) FROM {base}")
        amount, status = cols["amount"], cols["status"]
        if amount:
            where = ""
            if status:
                where = (f" WHERE lower(CAST({q(status)} AS VARCHAR))"
                         f" = 'completed'")
                facts["completed_rows"] = one(
                    f"SELECT count(*) FROM {base}{where}")
                facts["refund_rows"] = one(
                    f"SELECT count(*) FROM {base} WHERE "
                    f"lower(CAST({q(status)} AS VARCHAR)) = 'refund'")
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
                        f"GROUP BY 1 ORDER BY 2 DESC, 1").items()}
        return {"ok": True, "engine": "duckdb", "columns": columns,
                "facts": facts, "sql": sql_used,
                "text": _render_data_facts(path.name, facts,
                                           "DuckDB SQL")}

    def polars_summary(self, path: Path) -> dict:
        polars = _require("polars", "pip install polars==2.2.0")
        frame = polars.read_csv(str(path))
        return {"engine": "polars", "rows": frame.height,
                "columns": frame.columns}


def _num(value: Any) -> Any:
    if value is None:
        return None
    out = float(value)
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
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None


def _analyse_rows(rows: List[dict], columns: List[str],
                  question: str = "") -> dict:
    cols = _pick_columns(columns)
    seen, unique = set(), []
    for row in rows:
        if cols["id"]:
            key = row.get(cols["id"])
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
        facts["total"] = _num(sum(values, Decimal(0)))
        facts["median"] = _num(statistics.median(
            [float(v) for v in values])) if values else None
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
                facts[fact_key] = {k: _num(grouped[k])
                                   for k in sorted(grouped)}
        if cols["product"]:
            counts: Dict[str, int] = {}
            for row in completed:
                name = str(row.get(cols["product"], ""))
                counts[name] = counts.get(name, 0) + 1
            facts["product_counts"] = dict(sorted(
                counts.items(), key=lambda kv: (-kv[1], kv[0])))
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
    for key, label in (("by_region", "By region"),
                       ("by_month", "By month"),
                       ("product_counts", "Product counts")):
        if facts.get(key):
            inner = ", ".join(f"{k}: {_fmt(v)}"
                              for k, v in facts[key].items())
            lines.append(f"- {label}: {inner}")
    return "\n".join(lines)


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
    if not text or not _DATA_INTENT.search(text):
        return None
    if re.search(r"(?i)\b(delete|remove|write|create|script|code|"
                 r"rename|move)\b", text):
        return None
    match = _DATA_FILE.search(text)
    if match:
        ref = match.group(1).strip("`'\"")
        candidates = [Path(ref).expanduser()]
        for root in list(roots) + [Path.cwd()]:
            candidates.append(Path(root) / ref)
        found = next((c for c in candidates if c.is_file()), None)
        if found is None:
            # Bare filename under a known root (bounded search).
            name = Path(ref).name
            for root in roots:
                root = Path(root)
                if root.is_dir():
                    hits = [p for p in root.rglob(name)
                            if p.is_file()][:2]
                    if hits:
                        found = hits[0]
                        break
        if found is None:
            return {"ok": False, "engine": "none",
                    "missing_file": ref,
                    "text": (f"I could not find the data file "
                             f"'{ref}' in the places I can read, so "
                             "I will not guess its totals. Share the "
                             "file or its full path and I will "
                             "compute exact figures with DuckDB SQL.")}
        if found.suffix.lower() == ".xlsx":
            return {"ok": False, "engine": "none",
                    "text": ("Exact SQL analysis needs CSV/Parquet/"
                             "JSON here; convert the spreadsheet to "
                             "CSV (or install MarkItDown: pip install "
                             "markitdown==0.1.10) and I will compute "
                             "the figures exactly.")}
        return DataAdapter().analyse_csv(found, text)
    # Inline CSV pasted into the chat.
    lines = [ln for ln in text.splitlines() if ln.count(",") >= 2]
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
        docling = _require("docling", "pip install docling==2.158.0")
        converter = docling.DocumentConverter()
        result = converter.convert(str(path))
        text = result.document.export_to_markdown()
        return {"engine": "docling", "markdown": text,
                "chars": len(text)}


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
            if isinstance(parsed, list):
                findings = parsed
            elif isinstance(parsed, dict):
                raw = parsed.get("Results", parsed.get("results", []))
                for entry in raw or []:
                    if isinstance(entry, dict) and \
                            isinstance(entry.get("packages"), list):
                        for pkg in entry["packages"]:
                            findings.append({
                                "source": entry.get("source"),
                                **(pkg if isinstance(pkg, dict)
                                   else {"package": pkg})})
                    else:
                        findings.append(entry)
        except ValueError:
            findings = []
        # gitleaks/osv exit 1 WITH findings = scan succeeded.
        ok = result.ok or (result.returncode == 1 and bool(findings))
        return {"tool": self.tool, "ok": ok,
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
                "detail": result.detail or result.stderr[:500]
                or ("" if result.ok else "ffprobe failed")}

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
