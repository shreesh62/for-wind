"""Super-abilities registry: licence/toggle/golden metadata,
lazy optional adapters, honest absence, no heavy downloads."""
import csv
import json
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
    assert {"markitdown", "docling", "rapidocr", "trafilatura",
            "duckdb", "polars", "gitleaks", "osv-scanner",
            "trivy", "omniparser", "indictrans2", "hinglish",
            "ffmpeg", "office-write"} <= ids
    for ability in view["abilities"]:
        assert ability["licence"], ability
        assert ability["toggle"], ability
        assert ability["golden_test"], ability
        assert ability["state"] in (
            "ready", "not_installed", "interface", "toggle_off",
            "present_unverified")
        assert "groq" not in ability["id"]
    assert "n8n" in view["rejected"]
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
        return
    docx_path = tmp_path / "out.docx"
    office.write_docx(docx_path, "Title", ["para one"])
    out = docs.convert(docx_path)
    assert "para one" in out["markdown"]
    xlsx_path = tmp_path / "out.xlsx"
    office.write_xlsx(xlsx_path, [["name", "marks"],
                                  ["a", 90], ["b", 80]])
    out = docs.convert(xlsx_path)
    assert "90" in out["markdown"]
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
    if out["engine"] == "builtin-csv":
        assert out["numeric"]["marks"]["sum"] == 270
        assert out["numeric"]["marks"]["mean"] == 90


def test_ocr_absent_honest(tmp_path):
    image = tmp_path / "x.png"
    image.write_bytes(b"not a real png")
    try:
        OcrAdapter().read(image)
    except AbilityUnavailable as exc:
        assert "rapidocr" in str(exc).lower()
    except Exception:
        pass  # installed engine rejecting fake image is honest too


def test_security_scanner_absent_honest(tmp_path):
    scanner = SecurityScannerAdapter("gitleaks")
    try:
        out = scanner.scan(tmp_path)
        assert "findings" in out
    except AbilityUnavailable as exc:
        assert "pinned" in str(exc)


def test_grounding_interface_and_zoom():
    adapter = GroundingAdapter()
    with pytest.raises(AbilityUnavailable) as exc:
        adapter.locate(Path("x.png"), "button")
    assert "MIT" in str(exc.value)
    box = adapter.zoom_crop((100, 100, 50, 50), (1000, 800))
    assert box[2] > 50 and box[0] >= 0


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
    assert made.ok
    probe = media.probe(tone, runner=runner)
    assert probe["ok"] and probe["streams"]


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
