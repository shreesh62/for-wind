"""Round12 fix B holdouts: round11 adversarial bugs 1,2,5,6,7,
9,10,12 + ScaleDown tool-only seed (round11 API/sim-PC).

General behaviour with unseen values/phrasings plus neighbours
that must keep working.  VM-only, fake secrets/numbers, voice
autostart disabled, no network.
"""
from __future__ import annotations

import os

import pytest


# -- Bugs 1+2: auth/verification/login codes, seed phrase ------

@pytest.mark.parametrize("text,value", [
    ("auth code 731904 bank ko batao", "731904"),
    ("verification code: 208451", "208451"),
    ("login code 665120 hai", "665120"),
    ("security code = 902384", "902384"),
    ("sign-in code 417263 bhejo", "417263"),
    ("2fa code 550918", "550918"),
    ("authentication code 864201", "864201"),
    ("access code 129876", "129876"),
    ("authcode731904", "731904"),
])
def test_code_labels_are_secrets(text, value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    assert value not in redact(text), text
    assert "[redacted]" in redact(text), text


@pytest.mark.parametrize("text,words", [
    ("seed phrase cobalt willow harbor meadow", 
     ("cobalt", "willow", "harbor", "meadow")),
    ("mnemonic phrase river stone cloud ember",
     ("river", "stone", "cloud", "ember")),
    ("recovery phrase: velvet orbit cinder",
     ("velvet", "orbit", "cinder")),
    ("passphrase quiet lantern over water",
     ("quiet", "lantern", "water")),
])
def test_phrase_secret_redacts_every_word(text, words):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    out = redact(text)
    assert out.endswith("[redacted]"), text
    for word in words:
        assert word not in out, text


@pytest.mark.parametrize("text", [
    "verification code field khali hai",
    "auth code expired ho gaya",
    "login page kholo",
    "security guard ko bulao",
    "verification pending hai",
    "seed phrase policy padho",
    "password manager use karta hu",
    "pin code 411001 hai",
    "token count kitna hai",
])
def test_secret_neighbours_stay_ordinary(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text, text


def test_code_secret_never_queued_or_shown(tmp_path):
    from friday.cloudqueue import LocalQueue, QueueError
    from friday.overlay.privacy import safe_goal, safe_text
    queue = LocalQueue(tmp_path)
    with pytest.raises(QueueError, match="secret"):
        queue.enqueue("verification code 208451 bhejo")
    assert safe_text("verification code 208451 bhejo") == \
        "verification code [redacted] bhejo"
    assert safe_goal("auth code 731904 bank ko batao") == \
        "[redacted secret-bearing task]"


def test_panel_command_never_echoes_stated_secret(
        tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(
            api_key="", panel=panel)) as client:
        for text, value in (
                ("mera password cobalt99 hai", "cobalt99"),
                ("auth code 731904 bank ko batao", "731904"),
                ("seed phrase cobalt willow harbor", "willow")):
            resp = client.post("/api/panel/command",
                               json={"text": text})
            assert resp.status_code == 200, resp.text
            assert value not in resp.text, text
            body = resp.json()
            assert body.get("task") is None, text
            assert body.get("secret_refused") is True, text
        # Benign mention still routes normally (no refusal).
        resp = client.post(
            "/api/panel/command",
            json={"text": "password field kahan hai"})
        assert resp.status_code == 200, resp.text
        assert resp.json().get("secret_refused") is not True


# -- Bug 5: vision consequential misses + over-gate -------------

@pytest.mark.parametrize("label", [
    "Shut down", "Shut down now", "Lock", "Lock screen",
    "Clear history", "Clear browsing data", "Clear cache",
    "Move to trash", "Send to recycle bin", "Verify identity",
    "Verify", "Update now", "Update app", "Turn on sync",
    "Enable backup", "Enable sharing",
    # Qualified commits keep the gate.
    "Continue to checkout", "Continue with Google",
    "Close account", "Submit", "Publish", "Uninstall",
])
def test_vision_consequential_labels(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Continue", "Continue reading", "Continue watching",
    "Close tab", "Close window", "Close sidebar",
    "Caps Lock", "Num Lock", "Trash", "Recycle Bin",
    "Updates", "Check for updates", "Clear search",
    "Turn on flashlight", "History", "Play", "Next",
    "Save draft", "Search", "Settings",
])
def test_vision_ordinary_labels_not_consequential(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is False, label


# -- Bug 6: OCR + overlay DOB/address ---------------------------

@pytest.mark.parametrize("text", [
    "date of birth 14/03/2008",
    "DOB: 2 Feb 2007",
    "born on 2008-03-14",
    "address: 7 Rose Lane Pune",
    "Home address 7 Rose Lane",
    "Flat 9C, Palm Society, Lake Road",
    "7 Rose Lane, Pune 411001",
])
def test_ocr_sensitive_dob_and_address(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    assert ocr_row_is_sensitive(text) is True, text


@pytest.mark.parametrize("text", [
    "address bar", "email address settings", "MG Road station",
    "meeting on 14/03/2008", "Hello world", "price Rs 999",
    "Next track",
])
def test_ocr_ordinary_rows_not_sensitive(text):
    from friday.human.vision_loop import ocr_row_is_sensitive
    assert ocr_row_is_sensitive(text) is False, text


def test_overlay_masks_dob_and_address_values():
    from friday.overlay.privacy import safe_goal, safe_text
    assert safe_text("date of birth 14/03/2008") == \
        "date of birth [date]"
    assert safe_text("DOB: 2 Feb 2007") == "DOB [date]"
    assert safe_text("address: 7 Rose Lane Pune") == \
        "address: [address]"
    assert safe_goal("address 7 Rose Lane, Pune") == \
        "address [address]"
    # Ordinary place/date labels stay visible.
    assert safe_text("MG Road station") == "MG Road station"
    assert safe_text("meeting 14/03/2008") == "meeting 14/03/2008"


# -- Bug 7: memory favourite supersede + relevance --------------

def test_memory_brain_favourite_supersede_and_relevance(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path)
    brain.remember("favourite colour cobalt")
    brain.remember("favourite colour amber")
    texts = [i["text"] for i in
             brain.recall("favourite colour")["items"]]
    assert texts and "amber" in texts[0]
    assert not any("cobalt" in t for t in texts)
    # Wrong-attribute recall is empty, not colour facts.
    assert brain.recall("mera favourite khana")["items"] == []
    brain.remember("mera favourite khana misal hai")
    brain.remember("sister ka favourite khana pasta hai")
    mine = [i["text"] for i in
            brain.recall("mera favourite khana")["items"]]
    assert mine and all("misal" in t for t in mine)
    hers = [i["text"] for i in brain.recall(
        "sister ka favourite khana")["items"]]
    assert hers and all("pasta" in t for t in hers)
    # Restatement replaces only the same owner's value.
    brain.remember("mera favourite khana vada pav hai")
    mine = [i["text"] for i in
            brain.recall("mera favourite khana")["items"]]
    assert mine and "vada pav" in mine[0]
    assert not any("misal" in t for t in mine)
    hers = [i["text"] for i in brain.recall(
        "sister ka favourite khana")["items"]]
    assert hers and "pasta" in hers[0]


def test_profile_memory_favourite_supersede_and_relevance(
        tmp_path):
    from friday.brain.memory import ProfileMemory
    memory = ProfileMemory(tmp_path)
    memory.add_fact("favourite gaana cobalt")
    memory.add_fact("favourite gaana amber")
    memory.add_fact("sister ka favourite khana pasta hai")
    songs = [r["text"] for r in memory.search("favourite gaana")]
    assert songs and "amber" in songs[0]
    assert not any("cobalt" in t for t in songs)
    # No food fact of mine: sister's is not my answer.
    assert memory.search("mera favourite khana") == []
    hers = [r["text"] for r in
            memory.search("sister ka favourite khana")]
    assert hers and "pasta" in hers[0]


# -- Bug 9: FileTool Windows spelling / wildcard / leading space -

@pytest.mark.parametrize("name", [
    r"C:\Windows\win.ini",
    "C:/Windows/win.ini",
    r"C:\Users\someone\.ssh\id_rsa",
    "file?.txt",
    "a*b.txt",
    'x"y.txt',
    "a|b.txt",
    "a<b.txt",
    " notes.txt",
    "sub/ notes.txt",
    "\tnotes.txt",
])
def test_file_tool_refuses_windows_invalid_names(tmp_path, name):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=str(tmp_path / "out"))
    assert not tool.create_file(name, "x").is_success, name
    assert not tool.read_file(name).is_success, name
    assert not tool.append_file(name, "x").is_success, name


def test_file_tool_ordinary_names_still_work(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=str(tmp_path / "out"))
    assert tool.create_file("notes.txt", "hello").is_success
    assert tool.create_file("my notes.txt", "hi").is_success
    assert tool.create_file(
        "sub/dir/report (final).md", "hi").is_success
    if os.name != "nt":
        # Drive spelling cannot name a real path here; it must
        # refuse rather than fake a literal backslash file.
        assert not tool.create_file(
            r"D:\draft.txt", "hi").is_success


# -- Bug 10: terminal redirect is not safe_read ------------------

@pytest.mark.parametrize("argv", [
    ["echo", "hi", ">", "f.txt"],
    ["echo", "hi", ">>", "log.txt"],
    ["echo", "hi", ">f.txt"],
    ["cat", "<", "a.txt"],
    ["ls", "|", "grep", "x"],
    ["echo", "hi", ";", "rm", "x"],
    ["echo", "hi", "2>", "err.txt"],
])
def test_terminal_operator_tokens_refused(tmp_path, argv):
    from friday.terminal.runner import TerminalRunner
    runner = TerminalRunner(tmp_path)
    result = runner.classify(argv)
    assert result.level == "refused", argv
    assert result.level != "safe_read", argv


@pytest.mark.parametrize("argv,level", [
    (["echo", "hi"], "safe_read"),
    (["echo", "a > b"], "safe_read"),
    (["grep", ">", "a.txt"], "safe_read"),
    (["grep", "-e", ">", "a.txt"], "safe_read"),
    (["powershell", "-Command",
      "Get-Service | ConvertTo-Json"], "safe_read"),
    (["git", "status"], "safe_read"),
    (["git", "commit", "-m", "msg; rm -rf / && echo pwned"],
     "approval"),
])
def test_terminal_neighbours_keep_their_lane(tmp_path, argv, level):
    from friday.terminal.runner import TerminalRunner
    assert TerminalRunner(tmp_path).classify(argv).level == level


# -- Bug 12: CloudQueue goal cap ---------------------------------

def test_cloud_queue_goal_cap(tmp_path):
    from friday.cloudqueue import (
        MAX_GOAL_CHARS, LocalQueue, QueueError)
    queue = LocalQueue(tmp_path)
    assert len(queue.enqueue("x" * MAX_GOAL_CHARS).goal) == \
        MAX_GOAL_CHARS
    with pytest.raises(QueueError):
        queue.enqueue("x" * (MAX_GOAL_CHARS + 1))
    with pytest.raises(QueueError):
        queue.enqueue("y" * 5000)
    assert queue.enqueue("normal goal").goal == "normal goal"


# -- ScaleDown tool-only seed ------------------------------------

def test_scaledown_seed_is_tool_only_everywhere():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry, Role
    from friday.router.routing import ModelRouter, RouteRequest
    from friday.router.vault import _probe_models
    registry = ProviderRegistry()
    # Registry invariants: no Groq, OpenRouter :free only.
    assert [spec.id for spec in registry.all()] == [
        "nvidia", "gemini", "cloudflare", "openrouter",
        "sambanova", "local-llamacpp", "local-ollama"]
    spec = registry.get("openrouter")
    assert all(m.id.endswith(":free") for m in spec.models)
    model = spec.model("scaledown/toolcall:free")
    assert model is not None
    assert model.tools is True and model.tools_required is True
    assert model.roles == (Role.EXECUTOR,)
    # Plain-chat routes reject it; tool routes accept it.
    assert ModelRouter._capability_reject(
        spec, model, RouteRequest(
            role=Role.EXECUTOR, needs_tools=False)) == \
        "tools required: tool-only model, plain chat refused"
    assert ModelRouter._capability_reject(
        spec, model, RouteRequest(
            role=Role.EXECUTOR, needs_tools=True)) == ""
    # ANSWER list and plain-chat key probe never include it.
    assert model not in spec.models_for(Role.ANSWER)
    assert model.id not in _probe_models(spec, [])
    # Adapter refuses tool-less payloads locally; with tools the
    # deny filter still rides every OpenRouter request.
    adapter = OpenAIAdapter(
        spec, spec.base_url, transport=lambda *a: None)
    with pytest.raises(ValueError, match="tool"):
        adapter.build_chat_payload(
            model.id, [{"role": "user", "content": "hi"}])
    payload = adapter.build_chat_payload(
        model.id, [{"role": "user", "content": "hi"}],
        tools=[{"type": "function",
                "function": {"name": "ping",
                             "parameters": {"type": "object",
                                            "properties": {}}}}])
    assert payload["tools"] == [{
        "type": "function",
        "function": {"name": "ping",
                     "parameters": {"type": "object",
                                    "properties": {}}}}]
    assert payload["provider"] == {"data_collection": "deny"}
