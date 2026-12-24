"""Panel UI regressions from the desktop screenshot (vm-run/panel-desktop).

Defects pinned: Safety/Voice dumped raw compact JSON that overflowed
the card, textareas rendered as small white browser-default boxes, and
ops/import outputs were unformatted single-line JSON.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")


def test_no_raw_json_dumped_into_panel():
    # No element is filled with compact JSON.stringify output any more.
    assert not re.search(r"(textContent|innerHTML)\s*=\s*JSON\.stringify",
                         HTML)
    for raw in ('$("wiring").textContent', '$("voiceOut").textContent',
                '$("opsOut").textContent', '$("importOut").textContent'):
        assert raw not in HTML


def test_safety_and_voice_are_human_readable_summaries():
    assert "function wiringSummary" in HTML
    assert "function voiceSummary" in HTML
    for label in ("Kill switch", "Laptop control", "Chat providers",
                  "Local models", "Cloud queue", "Heartbeat",
                  "Wake word", "Speech to text",
                  "Voice is not ready yet"):
        assert label in HTML
    # Full detail is still available, pretty-printed, behind a disclosure.
    assert "<details><summary>Technical details</summary>" in HTML
    assert "JSON.stringify(value, null, 2)" in HTML


def test_ops_and_import_outputs_pretty_and_wrapped():
    assert "function showOutput" in HTML
    assert '<pre class="output">' in HTML
    for handler in ("importPreview", "escRun", "cloudSave", "queueSync",
                    "repairBtn", "voiceDownload", "voiceStart",
                    "voiceStop"):
        assert f'$("{handler}").onclick' in HTML
    assert HTML.count("runInto(") >= 8
    # Output blocks wrap long unbroken strings instead of overflowing.
    output_css = re.search(r"\.output\{([^}]*)\}", HTML).group(1)
    assert "white-space:pre-wrap" in output_css
    assert "overflow-wrap:anywhere" in output_css


def test_textareas_dark_and_full_width():
    # Textareas share the dark input styling, not browser defaults.
    assert "input,select,textarea{background:#0d1222" in HTML
    textarea_css = re.search(r"\n  textarea\{([^}]*)\}", HTML).group(1)
    assert "width:100%" in textarea_css
    assert "display:block" in textarea_css
    assert "resize:vertical" in textarea_css
    for tid in ("importText", "profileImportText"):
        assert f'<textarea id="{tid}"' in HTML


def test_cards_cannot_overflow_horizontally():
    section_css = re.search(r"\n  section\{([^}]*)\}", HTML).group(1)
    assert "overflow-wrap:anywhere" in section_css
    assert "min-width:0" in section_css
    assert ".row>*{min-width:0}" in HTML


def test_voice_download_consent_retries_unverified():
    # PC consent defect: confirm text promised acceptance but the
    # request always sent allow_unverified=false, so download could
    # never proceed. Verified first, explicit second consent retries.
    assert 'r.status === "unverified_hash"' in HTML
    assert "allow_unverified: true" in HTML
    assert "no pinned checksum yet" in HTML
