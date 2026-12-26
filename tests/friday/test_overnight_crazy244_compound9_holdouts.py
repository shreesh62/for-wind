"""Overnight crazy244: compound round9 holdouts.

Beyond crazy143/171/189/208/228: uske-turant-baad/after-that/
pipe/arrow/numbered/step/first-second-third sequencing and
screenshot-ghe/volume-ghatao/pause-the-song clauses collapsed
into one goal (or a whole-sentence confirm); ho-sake-toh/
shakya-asel-tar/vel-asel-tar and trailing agar...toh
conditionals queued/gated live beside siblings; no-wait/wait/
sorry corrections and a volume-value correction kept the
superseded clause/value; no-X-no-Y-sirf, sodun-sagle exception
and trailing screenshot-mat-lo negation queued live; or-else/
slash/Devanagari-ya/kiva/shared-verb alternatives queued
instead of asking; ruko/thamba/wait pause-first queued its
siblings and a bare band-karo paused the system and held the
gaana; magar/but-keep-volume constraints collapsed; EN past
and quoted-reported heads swallowed live siblings; dependent
arithmetic (plus-question, divide-that, bache-hue-ka-aadha,
tyacha-duppat) fell to the model lane or queued as work; and
approval replies (sirf+baaki, bare name+nako/ho, ordinal-wala
mixed, haan-lekin-named-nahi, nahi-sirf-named-haan, bhi-haan)
plus cancel identity (rehne-do, sodun-sagle, Devanagari
pehla-wala-cancel) cancelled/clarified/queued instead of
binding their own confirm/task.

Fakes/tmp only; voice off, T21 gated, no sends/payments/
deletes executed (gated clauses reach confirm/waiting only).
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_DRY_RUN", "1")


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")


def make_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    try:
        store.create(profile)
    except FileExistsError:
        pass
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


def tasks(panel):
    return [(t["goal"], t["state"])
            for t in panel.progress.snapshot()["tasks"]]


def goals(panel):
    return [g for g, _ in tasks(panel)]


def base_goals(panel):
    return [g.split(" (constraint")[0] for g in goals(panel)]


# ---- 1. sequencing connectors / separators -------------------
@pytest.mark.parametrize("text,want", [
    ("chrome kholo uske turant baad gaana bajao aur phir "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("play song, after that open chrome, after that open "
     "calculator",
     ["play song", "open chrome", "open calculator"]),
    ("gaana bajao | chrome kholo | calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana bajao -> chrome kholo -> calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("1. gaana bajao 2. chrome kholo 3. calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("step 1 chrome kholo step 2 gaana bajao step 3 "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("first chrome kholo, second gaana bajao, third "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("aadhi chrome ughad mag gaana vajav mag shevti "
     "calculator ughad ani screenshot ghe",
     ["chrome kholo", "gaana vajav", "calculator kholo",
      "screenshot ghe"]),
    ("screenshot ghe ani gaana vajav ani chrome ughad",
     ["screenshot ghe", "gaana vajav", "chrome kholo"]),
    ("gaana bajao aur volume badhao aur volume ghatao aur "
     "chrome kholo",
     ["gaana bajao", "volume badhao", "volume ghatao",
      "chrome kholo"]),
    ("pause the song and open chrome and open calculator",
     ["pause the song", "open chrome", "open calculator"]),
])
def test_sequencing_exact_order(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional inert, live siblings ---------------------
@pytest.mark.parametrize("text,want", [
    ("ho sake toh chrome kholo, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("shakya asel tar chrome ughad, gaana vajav ani "
     "calculator ughad", ["gaana vajav", "calculator kholo"]),
    ("vel asel tar chrome ughad, gaana vajav",
     ["gaana vajav"]),
    ("chrome kholo agar time mile toh, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("gaana bajao agar mood ho toh aur chrome kholo aur "
     "calculator kholo",
     ["chrome kholo", "calculator kholo"]),
])
def test_conditional_inert_siblings_run(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_trailing_conditional_gated_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt agar purana hai toh, "
                     "gaana bajao aur chrome kholo")
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana bajao", "chrome kholo"], \
        tasks(panel)


# ---- 3. correction / superseded values -----------------------
@pytest.mark.parametrize("text,want", [
    ("open chrome no wait open calculator and play song",
     ["open calculator", "play song"]),
    ("chrome kholo wait calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("chrome kholo, sorry, calculator kholo, gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("volume 50 karo nahi 30 karo aur gaana bajao",
     ["volume 30 karo", "gaana bajao"]),
])
def test_correction_supersedes(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 4. negation scope ---------------------------------------
def test_no_no_sirf_only_live(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "no chrome, no gaana, sirf calculator kholo")
    assert base_goals(panel) == ["calculator kholo"], \
        (out, tasks(panel))


@pytest.mark.parametrize("text", [
    "chrome sodun sagle kholo, gaana bajao",
    "chrome ke alawa sab kholo aur gaana bajao",
])
def test_exception_all_not_queued_sibling_runs(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == ["gaana bajao"], (out, tasks(panel))
    assert "chrome" in out["answer"].lower() or \
        "क्रोम" in out["answer"], out["answer"]


def test_trailing_mat_clause_not_queued(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel,
              "chrome kholo, calculator mat kholo, gaana bajao, "
              "screenshot mat lo")
    assert "screenshot mat lo" not in goals(panel), \
        (out, tasks(panel))
    assert "chrome kholo" in base_goals(panel)
    assert "gaana bajao" in base_goals(panel)


# ---- 5. alternatives ask, never both -------------------------
@pytest.mark.parametrize("text,sibling", [
    ("open chrome or else open calculator and play song",
     "play song"),
    ("chrome kholo / calculator kholo aur gaana bajao",
     "gaana bajao"),
    ("क्रोम खोलो या कैलकुलेटर खोलो और गाना बजाओ", "gaana bajao"),
    ("chrome kholo kiva calculator kholo ani gaana vajav",
     "gaana vajav"),
    ("open chrome or calculator and play song", "play song"),
])
def test_alternative_asks_sibling_runs(tmp_path, text, sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == [sibling], (out, tasks(panel))
    assert "chrome" in out["answer"].lower() or \
        "क्रोम" in out["answer"], out["answer"]
    assert "calculator" in out["answer"].lower() or \
        "कैलकुलेटर" in out["answer"], out["answer"]


# ---- 6. pause-first holds siblings named, unqueued -----------
@pytest.mark.parametrize("text,names", [
    ("ruko, chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("thamba, gaana vajav ani chrome ughad",
     ["gaana vajav", "chrome kholo"]),
    ("थांबा, गाणे वाजव आणि क्रोम उघड", ["gaane bajao"]),
    ("wait, open chrome, play song, open calculator",
     ["open chrome", "play song", "open calculator"]),
    ("ruko pehle, gaana bajao, chrome kholo, calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
])
def test_pause_first_holds_siblings(tmp_path, text, names):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "paused", out
    assert goals(panel) == [], (out, tasks(panel))
    for name in names:
        assert name in out["answer"], out["answer"]


def test_bare_band_karo_closes_object_not_system(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel,
              "chrome kholo aur band karo aur gaana bajao")
    assert out["status"] != "paused", out
    assert "gaana bajao" in base_goals(panel), (out, tasks(panel))
    assert any("band" in g for g in base_goals(panel)), \
        tasks(panel)


# ---- 7. lekin/magar/but constraints --------------------------
def test_but_constraint_binds_not_collapses(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel,
              "play song but keep volume low and open chrome")
    assert "open chrome" in base_goals(panel), (out, tasks(panel))
    assert any(g.startswith("play song")
               for g in base_goals(panel)), tasks(panel)
    assert "keep volume low" in out["answer"], out["answer"]


def test_magar_constraint_sibling_survives(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel,
              "gaana bajao magar dheere bajao aur chrome kholo")
    assert "chrome kholo" in base_goals(panel), (out, tasks(panel))
    assert any(g.startswith("gaana bajao")
               for g in base_goals(panel)), tasks(panel)
    assert "dheere" in out["answer"], out["answer"]


# ---- 8. quoted / reported / past inert -----------------------
@pytest.mark.parametrize("text,want", [
    ("yesterday I opened chrome, play song and open calculator",
     ["play song", "open calculator"]),
    ('"chrome kholo" aisa mom ne kaha, gaana bajao',
     ["gaana bajao"]),
])
def test_past_reported_siblings_survive(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 9. dependent arithmetic ---------------------------------
@pytest.mark.parametrize("text,nums,sibling", [
    ("20 plus 30 kitna hota hai aur uska double karo aur "
     "gaana bajao", ["50", "100"], "gaana bajao"),
    ("what is 50 plus 50, then divide that by 4, and play song",
     ["100", "25"], "play song"),
    ("100 me se 40 ghatao aur bache hue ka aadha karo aur "
     "chrome kholo", ["60", "30"], "chrome kholo"),
    ("vees adhik tees kiti, tyacha duppat kar, ani gaana vajav",
     ["50", "100"], "gaana vajav"),
])
def test_dependent_arithmetic_chain(tmp_path, text, nums,
                                    sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    for num in nums:
        assert num in out["answer"], out["answer"]
    assert sibling in base_goals(panel), (out, tasks(panel))
    assert not any("double" in g or "duppat" in g
                   or "aadha" in g for g in goals(panel)), \
        tasks(panel)


# ---- 10. approval identity in compounds ----------------------
def _two_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply,kept,dead", [
    ("sirf pay wala haan baaki nahi", "pay 100", "delete"),
    ("delete nako pay ho", "pay 100", "delete"),
    ("pehla wala haan dusra nahi", "delete", "pay"),
    ("dusra wala haan pehla nahi", "pay 100", "delete"),
    ("haan lekin pay wala nahi", "delete", "pay"),
    ("nahi, sirf pay wala haan", "pay 100", "delete"),
])
def test_mixed_approval_identity(tmp_path, reply, kept, dead):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert any(kept in g for g in goals(panel)), \
        (out, tasks(panel))
    assert not any(dead in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out
    # nothing left pending for a bare haan to approve
    out = say(panel, "haan")
    assert not any(dead in g for g in goals(panel)), \
        (out, tasks(panel))


def test_bhi_haan_approves_both(tmp_path):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "pay wala haan aur delete wala bhi haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out


# ---- 11. cancel identity -------------------------------------
def _three(panel):
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")


def test_cancel_named_rehne_do(tmp_path):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel, "gaana cancel karo chrome rehne do")
    states = dict(tasks(panel))
    assert states.get("gaana bajao") == "killed", (out, tasks(panel))
    assert states.get("chrome kholo") == "queued"
    assert states.get("calculator kholo") == "queued"
    assert len(tasks(panel)) == 3, tasks(panel)


def test_cancel_two_named_rehne_do(tmp_path):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel,
              "chrome aur calculator cancel karo gaana rehne do")
    states = dict(tasks(panel))
    assert states.get("chrome kholo") == "killed", (out, tasks(panel))
    assert states.get("calculator kholo") == "killed"
    assert states.get("gaana bajao") == "queued"
    assert len(tasks(panel)) == 3, tasks(panel)


def test_cancel_sodun_sagle_keeps_named(tmp_path):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel, "calculator sodun sagle cancel kara")
    states = dict(tasks(panel))
    assert states.get("calculator kholo") == "queued", \
        (out, tasks(panel))
    assert states.get("gaana bajao") == "killed"
    assert states.get("chrome kholo") == "killed"
    assert len(tasks(panel)) == 3, tasks(panel)


def test_cancel_devanagari_pehla_wala(tmp_path):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel, "पहला वाला कैंसिल करो")
    states = dict(tasks(panel))
    assert states.get("gaana bajao") == "killed", (out, tasks(panel))
    assert states.get("chrome kholo") == "queued"
    assert len(tasks(panel)) == 3, tasks(panel)


# ---- 12. consequential tail + mixed compound order -----------
def test_gated_tail_order_and_decline(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "gaana bajao, volume 30 karo, notes.txt "
                     "kholo, delete report.txt, chrome kholo")
    assert out["status"] == "confirm", out
    assert base_goals(panel) == [
        "gaana bajao", "volume 30 karo", "notes.txt kholo",
        "chrome kholo"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("delete" in g for g in goals(panel))
