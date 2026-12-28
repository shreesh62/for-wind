"""Suite25 holdouts: worker D1 calling convention + spoken file names."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_worker_every_statement_goes_through_bind():
    src = (ROOT / "cloudflare-queue" / "worker.js").read_text(
        encoding="utf-8")
    # Every prepare(...) terminal call must pass through .bind(...)
    # first: one convention for parameterised and parameterless
    # statements alike, so fakes and real D1 agree.
    terminals = re.findall(r"\)\.(all|run|first)\(\)", src)
    unbound = [ln.strip() for ln in src.splitlines()
               if re.search(r'"\)\.(all|run|first)\(\);', ln)
               and ".bind(" not in ln]
    assert terminals, "no terminal calls found"
    assert unbound == [], unbound


def test_spoken_file_names_say_dot_not_symbol():
    from friday.voice.interfaces import verbalize_for_speech
    assert verbalize_for_speech("open notes.txt") == \
        "open notes dot txt"
    assert verbalize_for_speech("report-final.PDF ready") == \
        "report final dot PDF ready"
    # Decimals are points, never file dots.
    out = verbalize_for_speech("pi is 3.14 roughly")
    assert "dot" not in out
    # Abbreviations keep their spoken form.
    out = verbalize_for_speech("ask mr. sharma")
    assert "dot" not in out
