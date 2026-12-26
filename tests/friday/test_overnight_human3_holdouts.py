"""Overnight human3 holdouts: editor-content-exact fake shapes
plus literal-read fixes across onboarding/events/world/
recovery/competence/observability/temporal/cloudqueue/tools/
config/shell.  Unseen values throughout; no test-specific
behaviour in production code.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from friday.human.surfaces import DesktopSurface
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeDesktop, FakeElement, FakeWindow)


def _surface():
    return DesktopSurface(
        desktop_factory=lambda: FakeDesktop(FakeWindow()),
        launcher=lambda *a, **k: "opened",
        window_lister=lambda: [], audio=FakeAudio(),
        sleeper=lambda s: None, clock=lambda: 0.0)


def _editor(elements):
    win = FakeWindow()
    win.elements = elements
    return win


# ------------------------------------------- editor content exact
@pytest.mark.parametrize("shape", [
    "iface_value", "iface_legacy", "iface_text", "value",
    "get_value", "callable_value",
])
def test_editor_value_shapes_all_prove_exact(tmp_path, shape):
    target = tmp_path / "harbour-ledger-7q.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8",
                      newline="")
    doc = FakeElement("", "Document")
    doc.value = "unrelated"
    if shape == "iface_value":
        doc.value = "alpha\nbeta\n"
    elif shape == "iface_legacy":
        doc.iface_value = None
        doc.iface_legacy = SimpleNamespace(
            CurrentValue="alpha\r\nbeta\r\n")
    elif shape == "iface_text":
        doc.iface_value = None
        doc.iface_text = SimpleNamespace(DocumentRange=(
            SimpleNamespace(GetText=lambda n: "alpha\nbeta")))
    elif shape == "value":
        doc.iface_value = None
        doc.value = "alpha\nbeta\n"
    elif shape == "get_value":
        doc.iface_value = None
        doc.get_value = lambda: "alpha\nbeta\n"
    else:
        doc.iface_value = None
        doc.value = lambda: "alpha\nbeta\n"
    assert _surface()._editor_content_exact(
        _editor([doc]), str(target)) is True


def test_editor_unreadable_empty_file_never_proves(tmp_path):
    target = tmp_path / "empty-9z.txt"
    target.write_text("", encoding="utf-8", newline="")
    doc = FakeElement("", "Document", value="")
    doc.iface_value = None
    doc.value = None
    assert _surface()._editor_content_exact(
        _editor([doc]), str(target)) is False
    # A readable empty buffer does prove an empty file.
    doc2 = FakeElement("", "Document", value="")
    assert _surface()._editor_content_exact(
        _editor([doc2]), str(target)) is True


def test_editor_find_box_exact_beside_other_document_no_proof(
        tmp_path):
    target = tmp_path / "notes-3x.txt"
    target.write_text("alpha\n", encoding="utf-8", newline="")
    doc = FakeElement("", "Document", value="someone else\n")
    find = FakeElement("Find", "Edit", value="alpha\n")
    assert _surface()._editor_content_exact(
        _editor([find, doc]), str(target)) is False


def test_editor_two_disagreeing_documents_ambiguous(tmp_path):
    target = tmp_path / "notes-3x.txt"
    target.write_text("alpha\n", encoding="utf-8", newline="")
    exact = FakeElement("", "Document", value="alpha\n")
    other = FakeElement("", "Document", value="beta\n")
    assert _surface()._editor_content_exact(
        _editor([exact, other]), str(target)) is False
    # An empty auxiliary pane does not create ambiguity.
    empty = FakeElement("", "Document", value="")
    assert _surface()._editor_content_exact(
        _editor([exact, empty]), str(target)) is True


def test_editor_window_itself_is_the_document(tmp_path):
    target = tmp_path / "solo-1a.txt"
    target.write_text("solo\n", encoding="utf-8", newline="")
    win = FakeElement("", "Document", value="solo\n")
    assert _surface()._editor_content_exact(win, str(target)) is True


def test_editor_document_not_starved_by_chrome_cap(tmp_path):
    target = tmp_path / "deep-8m.txt"
    target.write_text("deep\n", encoding="utf-8", newline="")
    chrome = [FakeElement(f"Tab {i}", "TabItem")
              for i in range(400)]
    doc = FakeElement("", "Document", value="deep\n")
    assert _surface()._editor_content_exact(
        _editor(chrome + [doc]), str(target)) is True


def test_editor_non_string_value_is_corrupt_not_proof(tmp_path):
    target = tmp_path / "num-2b.txt"
    target.write_text("42\n", encoding="utf-8", newline="")
    doc = FakeElement("", "Document", value=42)
    assert _surface()._editor_content_exact(
        _editor([doc]), str(target)) is False


# ------------------------------------------------------ onboarding
def _spec(data, **kw):
    from friday.onboarding.models import ModelSpec
    return ModelSpec(
        id="m", role="stt", filename="m.bin",
        url="https://example.invalid/m.bin", licence="MIT",
        approx_bytes=len(data), exact_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        hash_verified=True, pinned=True, **kw)


def test_short_content_length_is_resumable_not_quarantined(
        tmp_path):
    from friday.onboarding.models import ModelDownloader
    data = b"hello world hello"
    downloader = ModelDownloader(
        tmp_path,
        opener=lambda url, headers: (
            200, {"Content-Length": "5"}, [data[:5]]),
        free_space=lambda p: 10 ** 12)
    out = downloader.download(_spec(data), consent=True)
    assert out.status == "interrupted"
    assert list(tmp_path.glob("*.bad")) == []


def test_clean_short_stream_is_resumable_not_quarantined(
        tmp_path):
    from friday.onboarding.models import ModelDownloader
    data = b"hello world hello"
    downloader = ModelDownloader(
        tmp_path,
        opener=lambda url, headers: (200, {}, [data[:5]]),
        free_space=lambda p: 10 ** 12)
    out = downloader.download(_spec(data), consent=True)
    assert out.status == "interrupted"
    assert (tmp_path / "m.bin.part").read_bytes() == data[:5]


def test_symlinked_member_is_not_installed(tmp_path):
    from friday.onboarding.models import ModelDownloader
    data = b"archive-bytes"
    spec = _spec(data)
    spec = dataclasses.replace(
        spec, role="stt_binary", filename="m.zip",
        url="https://example.invalid/m.zip",
        extract_to="whisper.cpp",
        required_member="whisper.cpp/Release/whisper-cli.exe")
    (tmp_path / "m.zip").write_bytes(data)
    member = tmp_path / spec.required_member
    member.parent.mkdir(parents=True)
    outside = tmp_path / "outside.exe"
    outside.write_bytes(b"exe")
    member.symlink_to(outside)
    downloader = ModelDownloader(tmp_path)
    assert downloader.installed(spec) is False
    assert downloader.state(spec)["status"] == "corrupt"


# ---------------------------------------------------------- events
def test_verify_signature_corrupt_event_is_false_not_crash():
    from friday.events.event import verify_signature
    assert verify_signature(None) is False
    assert verify_signature(object()) is False


def test_frozendict_hash_honours_numeric_equality():
    from friday.events.event import FrozenDict
    for value in (1, 1.0, True, Decimal(1), Fraction(1, 1)):
        assert hash(FrozenDict({"a": value})) == \
            hash(FrozenDict({"a": 1}))


# ----------------------------------------------------- world/aging
def test_belief_decay_is_idempotent_at_same_instant():
    from friday.world.belief import Belief
    belief = Belief("x", 0.9, "s", observed_at=1000.0,
                    last_updated=1000.0)
    once = belief.decay(0.01, now=1010.0)
    twice = once.decay(0.01, now=1010.0)
    later = once.decay(0.01, now=1020.0)
    assert once.confidence == pytest.approx(0.8)
    assert twice.confidence == pytest.approx(once.confidence)
    assert later.confidence == pytest.approx(0.7)


def test_belief_surrogate_and_long_ids_hash_not_crash():
    from friday.world.belief import Belief
    belief = Belief("x", 0.5, "s", id="\ud800" * 600)
    assert belief.id.startswith("id-sha256:")


def test_provenance_long_ids_keep_ancestry_and_self_check():
    from friday.world.provenance import build_derivation_chain
    long_id = "p" * 600
    chain = build_derivation_chain([([], long_id)], "own")
    assert len(chain) == 1
    assert chain[0].startswith("id-sha256:")
    # The same long id as own_id is still self-reference.
    assert build_derivation_chain(
        [([], long_id)], long_id) == []


# ------------------------------------------------ recovery/competence
def test_recovery_goal_identity_not_truncated_alias():
    from friday.recovery.engine import RecoveryEngine
    from friday.verification.evidence_law import (
        ExecutionEvidence)
    engine = RecoveryEngine()
    one = engine.recover(
        goal_id="g" * 201 + "A", requirement="x",
        evidence=ExecutionEvidence(), competence=1.0)
    two = engine.recover(
        goal_id="g" * 201 + "B", requirement="x",
        evidence=ExecutionEvidence(), competence=1.0)
    assert one.goal_id != two.goal_id
    assert one.to_payload()["note"]


def test_competence_explicit_failure_statuses():
    from friday.competence.model import _explicit_failure
    for status in ("partial_success", "not_verified",
                   "skipped", "errored", "pending",
                   "failed: boom"):
        assert _explicit_failure({"status": status}) is True, status
    assert _explicit_failure({"status": "done"}) is False


def test_attach_duplicate_never_double_subscribes():
    from friday.competence.model import CompetenceModel
    from friday.observability.failure_log import (
        FailureLogSubscriber)
    from friday.recovery.engine import RecoveryEngine

    class Kernel:
        def __init__(self):
            self.subs = []

        def subscribe(self, event_type, handler):
            self.subs.append(event_type)

    for attach in (CompetenceModel().attach,
                   RecoveryEngine().attach,
                   FailureLogSubscriber().attach):
        kernel = Kernel()
        attach(kernel)
        attach(kernel)
        assert len(kernel.subs) == len(set(kernel.subs))


# ------------------------------------------------------- cloudqueue
@pytest.mark.parametrize("value,expected", [
    (1e15, "1000000000000000"),
    (1e16, "10000000000000000"),
    (1e21, "1e+21"),
    (1.5e-7, "1.5e-7"),
    (1.5e-6, "0.0000015"),
    (-0.0, "0"),
    (2.5, "2.5"),
])
def test_canonical_number_matches_js(value, expected):
    from friday.cloudqueue.core import _canonical_json
    assert _canonical_json({"x": value}) == \
        '{"x":' + expected + "}"


def test_claim_corrupt_row_failed_and_skipped(tmp_path):
    from friday.cloudqueue.core import LocalQueue
    queue = LocalQueue(tmp_path, clock=lambda: 1000.0)
    queue.enqueue("corrupt one", kind="gui",
                  idempotency_key="bad")
    queue.enqueue("good one", kind="gui",
                  idempotency_key="good")
    queue._conn.execute(
        "UPDATE tasks SET payload='{corrupt',"
        "status='ready_gui' WHERE key='bad'")
    queue._conn.execute(
        "UPDATE tasks SET status='ready_gui' WHERE key='good'")
    queue._conn.commit()
    claimed = queue.claim_ready_gui()
    assert [task.idempotency_key for task in claimed] == ["good"]
    assert queue._conn.execute(
        "SELECT status FROM tasks WHERE key='bad'"
    ).fetchone()[0] == "failed"
    queue.close()


# ------------------------------------------------------------ config
def test_broken_symlink_config_is_corrupt_not_unset(tmp_path):
    from friday.config.browser_config import (
        _CorruptConfig, _load)
    (tmp_path / "config.json").symlink_to(
        tmp_path / "missing.json")
    with pytest.raises(_CorruptConfig):
        _load({}, tmp_path)


def test_chromium_ancestor_mention_is_not_chromium(tmp_path):
    from friday.config.browser_config import (
        _is_chromium_udd, _validated_user_data_dir)
    udd = tmp_path / "chromium-backup" / "Chrome" / "User Data"
    udd.mkdir(parents=True)
    assert _is_chromium_udd(str(udd)) is False
    assert _validated_user_data_dir(str(udd)) == str(udd)
    real = tmp_path / "Chromium" / "User Data"
    real.mkdir(parents=True)
    assert _is_chromium_udd(str(real)) is True
    assert _validated_user_data_dir(str(real)) is None


# ------------------------------------------------------------- shell
def _real_conf():
    root = Path(__file__).resolve().parents[2]
    return json.loads(
        (root / "shell/src-tauri/tauri.conf.json").read_text(
            encoding="utf-8"))


def test_shell_unknown_csp_directive_refused():
    from friday.shell.validate import _validate_csp
    csp = ("default-src 'self'; script-src 'self'; "
           "connect-src 'self' http://127.0.0.1:8801; "
           "frame-src http://127.0.0.1:8801; "
           "evil-src https://evil.example")
    assert any("evil-src" in p for p in _validate_csp(csp))


@pytest.mark.parametrize("mutate", [
    lambda c: c["app"]["security"].update(
        assetProtocol={"enable": "true"}),
    lambda c: c["app"]["security"].update(
        dangerousDisableAssetCspModification="true"),
    lambda c: c["app"]["windows"][0].update(devtools="true"),
    lambda c: c["bundle"].update(resources={
        "../../dist/jarvis-daemon": "jarvis-daemon",
        "x": "../../evil"}),
])
def test_shell_string_bool_and_dest_traversal_refused(mutate):
    from friday.shell.validate import validate_tauri_config
    conf = _real_conf()
    mutate(conf)
    problems = [p for p in validate_tauri_config(conf)
                if "pubkey" not in p]
    assert problems


def test_next_same_base_episode_cycles_to_transport():
    # Unseen names: session next lands on an episode about
    # the current song; the app transport Next must get its
    # press instead of 25 media-session version skips.
    from tests.friday.test_overlay17_general_holdouts import (
        SkipAudio, _skip_surface, media)
    from tests.friday.test_overlay14_general_holdouts import (
        FakeElement, Rect, plays)

    def to_episode():
        audio.media_state = media(
            "Copper Meadow by June Vale", "",
            album="Meadow Stories Weekly", duration_s=1400.0)

    audio = SkipAudio(media("Copper Meadow", "June Vale"),
                      on_next=to_episode)
    nxt = FakeElement(
        "Next", "Button",
        on_click=plays(audio, "Harbour Lights", "Theo Marr"),
        rect=Rect(700, 850, 60, 44))
    surface, _window = _skip_surface(audio, [nxt])
    out = surface.media_control("next")
    assert "Harbour Lights by Theo Marr" in out
