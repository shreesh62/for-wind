"""Whole-vision lane D holdouts (2026-12-28).

Scope: model router/free-key wiring (code audit only, no real
API calls), voice-last/off-by-default, packaging/updater/
signing/licences/installer/autostart/locks, self-repair
test-gating, big-AI escalation redaction, speed/lightweight
budgets. Unseen variations, not replays of neighbour tests:
per-model TPM enforcement, repair-lane identity aliases,
confidential escalation consent, tzdata lock warning.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --- model router: free-key hard guard, privacy ----------------

def test_seed_registry_free_and_privacy_shape():
    from friday.router.providers import (
        SEED_PROVIDERS, PrivacyClass, is_free_model_id,
        model_id_is_groq)
    ids = [p.id for p in SEED_PROVIDERS]
    assert "groq" not in ids
    assert not any(model_id_is_groq(m.id)
                   for p in SEED_PROVIDERS for m in p.models)
    orouter = next(p for p in SEED_PROVIDERS
                   if p.id == "openrouter")
    assert orouter.models
    assert all(is_free_model_id(m.id) for m in orouter.models)
    assert "free_suffix_models" in orouter.quirks
    assert "data_collection_deny" in orouter.quirks
    assert orouter.privacy is PrivacyClass.PUBLIC_ONLY
    nvidia = next(p for p in SEED_PROVIDERS if p.id == "nvidia")
    assert nvidia.privacy is PrivacyClass.PUBLIC_ONLY
    assert nvidia.trains_on_data is True


def test_registry_custom_aliases_keep_hard_rules():
    from friday.router.providers import (
        PrivacyClass, ProviderRegistry, Sensitivity)
    reg = ProviderRegistry(settings={
        "router.allow_personal_nvidia": True,
        "router.allow_personal_providers": ["nvidia", "mine"]})
    # NVIDIA personal hard block survives every toggle spelling.
    assert reg.personal_allowed("nvidia") is False
    assert reg.privacy_allows(
        "nvidia", Sensitivity.PERSONAL) is False
    assert reg.privacy_allows(
        "nvidia", Sensitivity.SECRET) is False
    assert reg.privacy_allows(
        "nvidia", Sensitivity.PUBLIC) is True
    # OpenRouter under a custom name keeps :free/deny/public.
    spec = reg.add_custom({
        "id": "mine", "name": "Open-Router mirror",
        "base_url": "https://proxy.example/v1",
        "privacy": "personal-ok", "trains_on_data": False,
        "models": [{"id": "vendor/model:free",
                    "roles": ["executor"],
                    "deny_compatible": True}]})
    assert spec.privacy is PrivacyClass.PUBLIC_ONLY
    assert "free_suffix_models" in spec.quirks
    assert "data_collection_deny" in spec.quirks
    with pytest.raises(ValueError):
        reg.add_custom({
            "id": "sneaky", "name": "plain",
            "base_url": "https://proxy.example/groq/v1",
            "models": []})


def test_free_model_id_exact_shape_only():
    from friday.router.providers import is_free_model_id
    assert is_free_model_id("vendor/model-1.5:free") is True
    for bad in ("vendor/model:FREE", "vendor/model::free",
                "vendor/:free", "vendor/model:free:free",
                "vendor//model:free", "/vendor/model:free",
                "vendor/model:free ", "vendor/model%3Afree",
                "vendor/model.:free", None, 42):
        assert is_free_model_id(bad) is False, bad


# --- quota / circuit -------------------------------------------

def _quota_spec(tpm=1000):
    from friday.router.providers import (
        ModelSpec, PrivacyClass, ProviderSpec, QuotaSpec, Role)
    return ProviderSpec(
        id="gemini-like", name="G",
        base_url="https://example.com/v1",
        privacy=PrivacyClass.PUBLIC_ONLY, quota=QuotaSpec(),
        models=[ModelSpec(id="m1", roles=(Role.EXECUTOR,),
                          tpm=tpm),
                ModelSpec(id="m2", roles=(Role.EXECUTOR,),
                          tpm=tpm)])


def test_per_model_tpm_enforced_live_snapshot_reserve(tmp_path):
    """Gemini seeds carry per-model tpm with no provider tpm;
    validating the limit without enforcing it burned the
    free-tier token minute."""
    from friday.router.providers import Role
    from friday.router.quota import QuotaLedger
    led = QuotaLedger(path=tmp_path / "q.db")
    spec = _quota_spec()
    now = 1_700_000_000.0
    led.record(spec, "m1", Role.EXECUTOR, ok=True,
               tokens_in=900, now=now)
    assert led.headroom(spec, Role.EXECUTOR, est_tokens=200,
                        model_id="m1", now=now + 1)[0] is False
    assert led.headroom(spec, Role.EXECUTOR, est_tokens=100,
                        model_id="m1", now=now + 1)[0] is True
    # Another model's minute is its own budget.
    assert led.headroom(spec, Role.EXECUTOR, est_tokens=200,
                        model_id="m2", now=now + 1)[0] is True
    # Routing snapshot agrees with the live ledger.
    snap = led.snapshot([spec], now=now + 1)
    assert snap.headroom(spec, Role.EXECUTOR, est_tokens=200,
                         model_id="m1")[0] is False
    # A reservation holds its estimated tokens too.
    token = led.reserve(spec, Role.EXECUTOR, est_tokens=100,
                        model_id="m1", now=now + 1)
    assert token
    assert led.headroom(spec, Role.EXECUTOR, est_tokens=1,
                        model_id="m1", now=now + 2)[0] is False
    snap = led.snapshot([spec], now=now + 2)
    assert snap.headroom(spec, Role.EXECUTOR, est_tokens=1,
                         model_id="m1")[0] is False
    assert led.reserve(spec, Role.EXECUTOR, est_tokens=1,
                       model_id="m1", now=now + 2) is None
    led.release_reservation(token)
    assert led.headroom(spec, Role.EXECUTOR, est_tokens=100,
                        model_id="m1", now=now + 2)[0] is True
    # Last-minute window really is a minute.
    assert led.headroom(spec, Role.EXECUTOR, est_tokens=200,
                        model_id="m1", now=now + 61)[0] is True
    led.close()


def test_circuit_breaker_half_open_single_probe():
    from friday.router.quota import Breaker
    b = Breaker()
    now = 1_700_000_000.0
    for _ in range(3):
        b.on_failure("server_error", now=now)
    assert b.allows(now=now + 1)[0] is False
    assert b.peek(now=now + 61)[0] is True
    assert b.allows(now=now + 61) == (True, "half_open_probe")
    # Exactly one probe; the next caller is refused.
    assert b.allows(now=now + 61)[0] is False
    b.on_failure("server_error", now=now + 62)
    assert b.allows(now=now + 63)[0] is False
    # 429 honours a bounded Retry-After, key_invalid is sticky.
    b2 = Breaker()
    b2.on_failure("rate_limited", retry_after_s=10 ** 9, now=now)
    assert b2.allows(now=now + 3601)[0] is True
    b3 = Breaker()
    b3.on_failure("key_invalid", now=now)
    assert b3.allows(now=now + 10 ** 7)[0] is False


# --- voice last / off by default --------------------------------

def test_voice_off_by_default_every_preset_and_corrupt():
    from friday.profile.model import PRESETS, Profile
    from friday.voice.loop import VoiceLoop
    from friday.voice.pipeline import VoicePipeline
    for preset in PRESETS.values():
        assert int(preset["voice_listening"]) == 0
    assert Profile().explicitly_enabled("voice_listening") is False
    for levels in ({}, {"voice_listening": 0},
                   {"voice_listening": True},
                   {"voice_listening": "1"},
                   {"voice_listening": 99}):
        prof = Profile()
        prof.toggle_levels = levels
        pipe = VoicePipeline(prof)
        assert pipe.enabled is False, levels
        assert VoiceLoop(pipe).start()["status"] == "toggle_off"
    # Explicit opt-in alone still cannot open a mic without
    # models: honest models_missing, never a start.
    prof = Profile()
    prof.toggle_levels = {"voice_listening": 2}
    pipe = VoicePipeline(prof)
    assert pipe.enabled is True
    assert VoiceLoop(pipe).start()["status"] == "models_missing"


def test_voice_package_import_is_lazy_lightweight():
    out = subprocess.run(
        [sys.executable, "-c",
         "import sys, friday.voice; print("
         "'friday.voice.pipeline' in sys.modules,"
         " 'friday.voice.interfaces' in sys.modules)"],
        capture_output=True, text=True, encoding="utf-8",
        cwd=ROOT, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "False False"


# --- packaging / updater / signing / licences / locks -----------

@pytest.fixture(scope="module")
def dry():
    bi = _load("bi_whole_vision_d", "scripts/build_installer.py")
    return bi, bi.dry_run()


def test_packaging_dry_run_honest_warnings(dry):
    bi, local = dry
    assert local["ok"] is True
    assert all(c["ok"] is True for c in local["checks"])
    warnings = local["warnings"]
    # Every known release blocker is named, none is a pass:
    # GPL bundle, unsigned, placeholder pubkey, Cargo.lock,
    # and the tzdata Windows-lock gap.
    assert any(w.startswith("GPL-3.0-or-later")
               for w in warnings)
    assert any("unsigned" in w for w in warnings)
    assert any("updater pubkey is a placeholder" in w
               for w in warnings)
    assert any(w.startswith("Cargo.lock missing")
               for w in warnings)
    assert any("tzdata==2025.2 missing from "
               "requirements-lock-windows.txt" in w
               for w in warnings)
    # Strict/distribution gates fail while any remain.
    assert bi.dry_run(strict_release=True)["ok"] is False
    dist = bi.dry_run(for_distribution=True)
    assert dist["ok"] is False
    assert dist["distribution_ok"] is False


def test_tzdata_pin_present_in_requirements_absent_in_lock():
    for rel in ("requirements.txt", "requirements-windows.txt",
                "constraints.txt"):
        assert 'tzdata==2025.2; platform_system == "Windows"' \
            in (ROOT / rel).read_text(encoding="utf-8"), rel
    # The gap the warning names is real today; if the lock is
    # regenerated on Windows this assertion is the reminder
    # to retire it (never hand-write the hash here).
    lock = (ROOT / "requirements-lock-windows.txt").read_text(
        encoding="utf-8")
    assert "tzdata" not in lock
    assert not (ROOT / "shell/src-tauri/Cargo.lock").exists()


def test_shell_validator_only_owner_blockers():
    from friday.shell.validate import validate_shell_tree
    problems = validate_shell_tree(ROOT / "shell")
    assert len(problems) == 2
    assert problems[0].startswith(
        "updater pubkey is a placeholder")
    assert problems[1].startswith("Cargo.lock missing")
    conf = json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))
    assert conf["bundle"]["active"] is False
    assert conf["bundle"]["createUpdaterArtifacts"] is False
    assert conf["plugins"]["updater"]["pubkey"] == \
        "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY"


def test_updater_manifest_refuses_unsigned_and_mismatch():
    mlj = _load("mlj_whole_vision_d",
                "scripts/make_latest_json.py")
    url = ("https://github.com/shreesh62/for-wind/releases/"
           "download/v0.2.0/Jarvis-Setup.exe")
    with pytest.raises(ValueError):
        mlj.build_manifest(version="0.2.0", url=url,
                           signature="")
    with pytest.raises(ValueError):
        mlj.build_manifest(version="0.2.0", url=url,
                           signature="not-a-minisign-sig")
    with pytest.raises(ValueError):
        mlj.build_manifest(
            version="0.3.0", url=url,
            signature="dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZQ==")


def test_licence_apache_core_gpl_bundle_named():
    licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Apache License" in licence
    assert "Version 2.0" in licence
    notice = (ROOT / "NOTICE.md").read_text(encoding="utf-8")
    assert "Distribution warning: GPL components" in notice
    for name in ("mouseinfo", "phonemizer", "espeakng-loader"):
        assert name in notice


def test_autostart_defaults_off_and_task_shape():
    from friday.daemon.autostart import (
        AutostartSpec, task_xml)
    from friday.profile.registry import core_registry
    defaults = core_registry().defaults()
    assert defaults["shell.autostart"] is False
    assert defaults["shell.update_check"] is False
    xml = task_xml(AutostartSpec(
        command=r"C:\Jarvis\jarvis-daemon.exe",
        arguments="run", working_dir=r"C:\Jarvis"))
    assert "<LogonTrigger>" in xml
    assert "<LogonType>InteractiveToken</LogonType>" in xml
    assert "<RunLevel>LeastPrivilege</RunLevel>" in xml
    assert "<WakeToRun>false</WakeToRun>" in xml
    with pytest.raises(ValueError):
        task_xml(AutostartSpec(command=r"C:\Windows\cmd.exe",
                               arguments="/c calc"))


# --- self-repair: test-gated, identity aliases ------------------

def test_repair_identity_canonical_aliases():
    from friday.repair.model_lane import _identity_problem
    for provider, model in (
            ("open-router", "vendor/model"),
            ("open_router", "vendor/model"),
            ("openrouter", "vendor/model:FREE"),
            ("openrouter", "vendor/model::free"),
            ("openrouter", "vendor/:free"),
            ("gr\u043eq", "vendor/model"),
            ("custom", "groq/model:free")):
        assert _identity_problem(provider, model), \
            (provider, model)
    assert _identity_problem(
        "openrouter", "vendor/model:free") == ""
    assert _identity_problem("nvidia", "nvidia/nemotron") == ""
    assert _identity_problem("custom", "vendor/model") == ""


def test_repair_model_lane_refuses_paid_identity(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    (tmp_path / "mod.py").write_text("x = 1\n", encoding="utf-8")
    outcome = propose_model_patch(
        "ValueError in mod.py", source_root=tmp_path,
        target_paths=["mod.py"],
        model_complete=lambda messages: {
            "ok": True, "text": "{}",
            "provider": "open-router", "model": "vendor/model"})
    assert outcome.status == "refused"
    assert outcome.proposal is None
    # Generation wrote nothing; promotion is pipeline-only.
    assert (tmp_path / "mod.py").read_text(
        encoding="utf-8") == "x = 1\n"


# --- big-AI escalation: redacted, consent aliases ---------------

def test_escalation_personal_aliases_one_source():
    from friday.escalation import (
        PERSONAL_SENSITIVITIES, is_personal_sensitivity)
    assert PERSONAL_SENSITIVITIES == frozenset(
        {"personal", "private", "confidential"})
    for value in ("personal", " Private ", "CONFIDENTIAL"):
        assert is_personal_sensitivity(value) is True
    for value in ("public", "secret", "", None, 1, True):
        assert is_personal_sensitivity(value) is False
    # The panel confirm gate reads the same helper, so a
    # confidential goal cannot skip confirm_personal.
    panel = (ROOT / "friday/api/routes/panel.py").read_text(
        encoding="utf-8")
    assert "is_personal_sensitivity(req.sensitivity)" in panel


def test_escalation_packet_drops_personal_and_secret():
    from friday.escalation.core import (
        ContextItem, EscalationRequest, build_packet, redact)
    for sens in ("personal", "private", "confidential"):
        packet = build_packet(EscalationRequest(
            goal="summarise this",
            sensitivity=sens,
            context=[ContextItem(
                "note", "diary-marker", sensitivity=sens)]),
            "claude", allow_personal=False)
        assert "diary-marker" not in packet.prompt
        assert any("personal, toggle off" in d
                   for d in packet.dropped)
    with pytest.raises(ValueError):
        build_packet(EscalationRequest(
            goal="x", sensitivity="secret"), "claude")
    out = redact("mail me at a@example.com password=hunter2secret")
    assert "a@example.com" not in out
    assert "hunter2secret" not in out


# --- speed / lightweight budgets ---------------------------------

def test_speed_targets_verdict_never_fake_pass():
    from friday.benchmarks.speed import (
        TARGETS_MS, _all_targets_ok, percentile, summarise)
    assert TARGETS_MS["fastpath_route"] <= 5.0
    assert TARGETS_MS["parser"] <= 50.0
    assert _all_targets_ok({}) is False
    assert _all_targets_ok(
        {k: {"ok": True} for k in TARGETS_MS}) is True
    assert _all_targets_ok(
        {k: {"ok": True} for k in list(TARGETS_MS)[:-1]}
    ) is False
    # Corrupt samples are unmeasured, not a fast pass.
    assert summarise([1.0, float("nan")])["n"] == 0
    assert percentile([], 95) == 0.0
    assert percentile([10.0], 95) == 10.0
