"""Super-abilities registry: licence/toggle/golden metadata,
lazy optional adapters, honest absence, no heavy downloads."""
import csv
from pathlib import Path

import pytest

from friday.abilities import AbilityRegistry, AbilityUnavailable
from friday.abilities.adapters import (
    DataAdapter, DocumentsAdapter, GroundingAdapter, MediaAdapter,
    OfficeWriteAdapter, OcrAdapter, SecurityScannerAdapter,
    TranslationAdapter, WebReaderAdapter)
from friday.profile import Profile


def test_registry_p0_abilities_and_licences():
    registry = AbilityRegistry()
    view = registry.status_view()
    ids = {a["id"] for a in view["abilities"]}
    assert [a["id"] for a in view["abilities"]] == [
        "markitdown", "docling", "office-write", "rapidocr",
        "image-understanding",
        "trafilatura", "duckdb", "polars", "gitleaks",
        "osv-scanner", "trivy", "omniparser", "indictrans2",
        "hinglish", "ffmpeg"]
    # Exact licence/toggle/golden metadata per ability; state
    # alone varies with what is installed on this machine.
    assert [(a["id"], a["licence"], a["toggle"],
             a["golden_test"]) for a in view["abilities"]] == [
        ("markitdown", "MIT", "files",
         "offer letter + mark sheet extraction"),
        ("docling",
         "MIT code; per-model licence verified at download",
         "files", "table-heavy paper vs hand-checked cells"),
        ("office-write", "MIT", "files",
         "write then re-read values"),
        ("rapidocr", "Apache-2.0 code+models", "files",
         "Devanagari/Roman/receipt digit accuracy"),
        ("image-understanding", "own code + free models",
         "files", "image fixture + OCR fallback honesty"),
        ("trafilatura", "Apache-2.0", "browser",
         "article fixture main-text extraction"),
        ("duckdb", "MIT", "coding",
         "known-answer CSV aggregate"),
        ("polars", "MIT", "coding",
         "known-answer CSV aggregate"),
        ("gitleaks", "MIT (external binary)", "coding",
         "seeded fake secret is [redacted]"),
        ("osv-scanner", "Apache-2.0 (external binary)",
         "coding", "known-vuln lockfile is caught"),
        ("trivy", "Apache-2.0 (external binary)", "coding",
         "seeded secret + vuln lockfile caught"),
        ("omniparser",
         "MIT weights v3 only; AGPL checkpoints rejected",
         "system_control", "labelled screenshot element recall"),
        ("indictrans2", "MIT models+code", "messaging",
         "50 Hinglish/Hindi lines judged"),
        ("hinglish", "own code + free models", "messaging",
         "Hinglish command set"),
        ("ffmpeg",
         "LGPL core; GPL builds never bundled, build checked",
         "files", "probe + licence check + caption sync")]
    for ability in view["abilities"]:
        assert ability["state"] in (
            "ready", "not_installed", "interface", "toggle_off",
            "present_unverified"), ability
    assert "groq" not in ids
    assert view["rejected"] == {
        "n8n": "Sustainable Use licence, not OSI",
        "firecrawl": "AGPL embedding",
        "searxng": "AGPL embedding",
        "mineru": "custom terms + attribution",
        "marker": "OpenRAIL-M weights, revenue cap",
        "nllb": "CC-BY-NC weights",
        "flux-dev": "non-commercial weights",
        "groq": "owner decision: not a JARVIS provider"}
    assert registry.status("n8n")["state"] == "rejected"


def test_registry_toggle_off():
    profile = Profile(user_name="T")
    profile.set_enabled("files", False)
    registry = AbilityRegistry(profile)
    assert registry.status("markitdown")["state"] == "toggle_off"
    with pytest.raises(PermissionError):
        registry.load("markitdown")


def test_registry_lazy_no_heavy_import():
    import sys
    before = set(sys.modules)
    registry = AbilityRegistry()
    registry.status_view()
    loaded = set(sys.modules) - before
    assert not ({"docling", "torch", "rapidocr", "duckdb",
                 "polars", "trafilatura", "markitdown"} & loaded)


def test_documents_text_and_office_roundtrip(tmp_path):
    docs = DocumentsAdapter()
    txt = tmp_path / "note.txt"
    txt.write_text("hello jarvis", encoding="utf-8")
    out = docs.convert(txt)
    assert out["markdown"] == "hello jarvis"
    office = OfficeWriteAdapter()
    import importlib.util
    if importlib.util.find_spec("docx") is None:
        with pytest.raises(AbilityUnavailable):
            office.write_docx(tmp_path / "out.docx", "T", ["x"])
    else:
        docx_path = tmp_path / "out.docx"
        office.write_docx(docx_path, "Title", ["para one"])
        out = docs.convert(docx_path)
        assert "para one" in out["markdown"]
    if importlib.util.find_spec("openpyxl") is None:
        with pytest.raises(AbilityUnavailable):
            office.write_xlsx(tmp_path / "out.xlsx", [["a", 90]])
    else:
        xlsx_path = tmp_path / "out.xlsx"
        office.write_xlsx(xlsx_path, [["name", "marks"],
                                      ["a", 90], ["b", 80]])
        out = docs.convert(xlsx_path)
        assert "name | marks" in out["markdown"]
        assert "a | 90" in out["markdown"]
        assert "b | 80" in out["markdown"]
    with pytest.raises(FileNotFoundError):
        docs.convert(tmp_path / "missing.pdf")
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-fake")
    try:
        docs.convert(pdf)
    except AbilityUnavailable as exc:
        assert "markitdown" in str(exc).lower()
    # If markitdown happens to be installed, conversion is real.


def test_web_reader_fallback():
    reader = WebReaderAdapter()
    out = reader.extract(
        "<html><head><title>News</title></head><body>"
        "<nav>menu</nav><p>Real story here.</p>"
        "<script>evil()</script></body></html>")
    assert "Real story" in out["text"]
    assert "evil" not in out["text"]
    assert out["title"] == "News"


def test_data_csv_known_answer(tmp_path):
    path = tmp_path / "marks.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["name", "marks"])
        writer.writerows([["a", 90], ["b", 80], ["c", 100]])
    out = DataAdapter().csv_summary(path)
    assert out["rows"] == 3
    assert out["columns"] == ["name", "marks"]
    # Known answer whichever engine ran (duckdb or builtin):
    # a conditional assert here hid the duckdb lane returning
    # no numeric aggregates at all.
    assert out["numeric"]["marks"] == {
        "sum": 270.0, "min": 80.0, "max": 100.0, "mean": 90.0}


def test_ocr_absent_honest(tmp_path):
    image = tmp_path / "x.png"
    image.write_bytes(b"not a real png")
    import importlib.util
    if importlib.util.find_spec("rapidocr") is None:
        with pytest.raises(AbilityUnavailable, match="RapidOCR"):
            OcrAdapter().read(image)
    else:
        # Installed engine must reject a fake image honestly,
        # never return confident text for it.
        try:
            out = OcrAdapter().read(image)
        except AbilityUnavailable:
            pass
        else:
            assert out["ok"] is False
            assert out["text"] == ""


def test_security_scanner_absent_honest(tmp_path):
    scanner = SecurityScannerAdapter("gitleaks")
    import shutil
    if shutil.which("gitleaks") is None:
        with pytest.raises(AbilityUnavailable, match="pinned"):
            scanner.scan(tmp_path)
    else:
        out = scanner.scan(tmp_path)
        assert out["findings"] == []


def test_grounding_interface_and_zoom():
    adapter = GroundingAdapter()
    with pytest.raises(AbilityUnavailable) as exc:
        adapter.locate(Path("x.png"), "button")
    assert "MIT" in str(exc.value)
    box = adapter.zoom_crop((100, 100, 50, 50), (1000, 800))
    assert box == (25, 25, 200, 200)


def test_translation_detect_routes():
    adapter = TranslationAdapter()
    assert adapter.detect("मुझे घर जाना है")["route"] == \
        "indictrans2"
    assert adapter.detect("mujhe ghar jana hai")["script"] == \
        "roman-hinglish"
    assert adapter.detect("I want to go home")["script"] == "latin"
    with pytest.raises(AbilityUnavailable):
        adapter.translate("hello")


def test_ffmpeg_licence_and_probe(tmp_path):
    import shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg absent")
    media = MediaAdapter()
    licence = media.licence()
    assert licence["bundlable"] is False
    # Real probe on a generated tone via terminal approval lane.
    from friday.terminal import TerminalRunner
    runner = TerminalRunner(tmp_path)
    tone = tmp_path / "tone.wav"
    made = runner.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=1", str(tone)],
        approved=True, timeout_s=60)
    assert made.ok is True
    probe = media.probe(tone, runner=runner)
    assert probe["ok"] is True
    assert len(probe["streams"]) == 1


def test_ability_status_via_conversation(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, ProfileStore)
    profile = Profile(user_name="T", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    out = panel.conversation.handle("super abilities")
    assert out["intent"] == "ability_list"
    assert "markitdown" in out["answer"]
    out = panel.conversation.handle("duckdb status")
    assert out["intent"] == "ability_status"
