"""Prod4-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base 7ffbf443, NVIDIA 12 / OpenRouter 1x429):
(1) Hinglish/Hindi/Marathi research+save goals classified
    PERSONAL (prohibited "message"/संदेश mention, no Indic
    public-research shape), so no free provider was eligible
    and planning died before any model call. The wiring
    sensitivity upgrade repeated the Marathi false positive.
(2) A public vision call's inline image payload was scanned
    as prose; base64 digit runs upgraded it to personal.
Fixes are general; these holdouts use unseen wordings.
"""
from __future__ import annotations

import base64

from friday.brain.providers import PrivacyClass, classify_privacy
from friday.wiring import upgrade_sensitivity


# ---- (1) prohibited surface / Indic research is public -----------

def test_indic_research_save_goals_are_public():
    for goal in (
            "browser kholo, barsaat me jute ki dekhbhal search "
            "karo aur tips jute-care.md file me save karo, "
            "kisi ko message mat bhejo",
            "ब्राउज़र खोलो, सर्दियों में ऊनी कपड़ों की देखभाल खोजो "
            "और सुझाव wool-care.md फ़ाइल में सहेजो, किसी को "
            "संदेश मत भेजो",
            "ब्राउझर उघडा, हिवाळ्यात लोकर कपड्यांची काळजी शोधा "
            "आणि मुद्दे wool-care.md फाइलमध्ये जतन करा, "
            "कोणालाही संदेश पाठवू नका",
            "open chrome and search for monsoon shoe care, "
            "save the tips to a file, do not send any message"):
        assert classify_privacy(goal) is PrivacyClass.PUBLIC, goal


def test_personal_surfaces_stay_personal_in_every_language():
    for goal in (
            "search my inbox for invoices and save a summary",
            "mera email search karo aur summary save karo",
            "माझा ईमेल शोधा आणि सारांश जतन करा",
            "मेरा बैंक बैलेंस खोजो",
            "search for kettle care, my password is "
            "hunter2secretvalue",
            "search for kettle care, do not save where i live",
            "what is my salary",
            "exam kab hai"):
        assert classify_privacy(goal) is PrivacyClass.PERSONAL, goal


def test_wiring_upgrade_ignores_prohibited_surface_only():
    marathi = ("ब्राउझर उघडा, हिवाळ्यात लोकर कपड्यांची काळजी "
               "शोधा आणि मुद्दे wool-care.md फाइलमध्ये जतन करा, "
               "कोणालाही संदेश पाठवू नका")
    assert upgrade_sensitivity(
        "public", [{"role": "user", "content": marathi}]) == "public"
    # Personal content parked in the negated clause stays
    # personal: the goal text itself would leave the machine.
    assert upgrade_sensitivity("public", [{
        "role": "user",
        "content": "search for shoe care, do not mention my "
                   "exam is on 15 March"}]) == "personal"
    assert upgrade_sensitivity("public", [{
        "role": "user", "content": "what is my salary"}]) == "personal"
    assert upgrade_sensitivity("public", [{
        "role": "user",
        "content": "my password is hunter2secretvalue"}]) == "secret"
    # Never downgrades a caller's personal classification.
    assert upgrade_sensitivity("personal", [{
        "role": "user", "content": marathi}]) == "personal"


# ---- (2) inline image payload is not personal prose ---------------

def test_data_image_payload_not_personal_text():
    payload = "data:image/png;base64," + base64.b64encode(
        b"\x89PNG" + bytes(range(256)) * 40).decode()
    messages = [{"role": "user", "content": [
        {"type": "text", "text": "find the blue Export button"},
        {"type": "image_url", "image_url": {"url": payload}}]}]
    assert upgrade_sensitivity("public", messages) == "public"
    # A remote image URL still scans: a token in its query is
    # a secret exactly like content text.
    remote = [{"role": "user", "content": [
        {"type": "image_url", "image_url": {
            "url": "https://example.com/x.png"
                   "?token=abc123456789"}}]}]
    assert upgrade_sensitivity("public", remote) == "secret"
