"""Model repair lane holdouts (repair-updater-20261227).

The model only proposes a bounded diff; generation writes
nothing, promotion is only the existing test-gated pipeline,
and secret/oversized/binary/path-escape/bypass output is
refused before it can become a patch.
"""
import json
from types import SimpleNamespace

from friday.repair import (PatchProposal, RepairPipeline,
                           TestResult, propose_model_patch,
                           run_model_repair)

TB = ('Traceback (most recent call last):\n'
      '  File "friday/calc.py", line 2, in add\n'
      'ValueError: bad input 42\n')
CALC = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
DIFF = ("--- a/friday/calc.py\n"
        "+++ b/friday/calc.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a - b\n"
        "+    return a + b\n")


def make_tree(tmp_path, calc=CALC):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(
        calc, encoding="utf-8", newline="")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def model_reply(diff=DIFF, rationale="fix the operator",
                provider="nvidia", model="some/coder", **extra):
    payload = {"rationale": rationale, "diff": diff}
    payload.update(extra)
    text = json.dumps(payload)

    def complete(messages):
        complete.messages = messages
        return SimpleNamespace(ok=True, text=text,
                               provider=provider, model=model)
    return complete


def pipeline(tmp_path, src, **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner",
                  lambda c, t: TestResult(passed=3, failed=0))
    return RepairPipeline(src, tmp_path / "work", **kw)


def test_proposal_never_auto_applies(tmp_path):
    src = make_tree(tmp_path)
    complete = model_reply()
    out = propose_model_patch(TB, source_root=src,
                              model_complete=complete)
    assert out.status == "proposed", out.detail
    assert out.proposal.files == {"friday/calc.py": FIXED}
    assert out.proposal.author.startswith("model:")
    # Generation wrote nothing.
    assert (src / "friday/calc.py").read_text(
        encoding="utf-8") == CALC
    # Context was bounded/redacted JSON, not raw error alone.
    sent = complete.messages[1]["content"]
    assert "friday/calc.py" in sent and "bad input" in sent


def test_run_promotes_only_through_pipeline(tmp_path):
    src = make_tree(tmp_path)
    out = run_model_repair(TB, pipeline=pipeline(tmp_path, src),
                           model_complete=model_reply())
    assert out.status == "promoted", out.detail
    assert (src / "friday/calc.py").read_text(
        encoding="utf-8") == FIXED
    assert out.repair["status"] == "promoted"


def test_failing_tests_block_promotion(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src, test_runner=lambda c, t:
                    TestResult(passed=2, failed=1))
    out = run_model_repair(TB, pipeline=pipe,
                           model_complete=model_reply())
    assert out.status == "rejected_tests"
    assert (src / "friday/calc.py").read_text(
        encoding="utf-8") == CALC


def test_consequential_model_patch_needs_approval(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    diff = ("--- a/friday/safety_gate.py\n"
            "+++ b/friday/safety_gate.py\n"
            "@@ -1 +1 @@\n-X = 1\n+X = 2\n")
    out = run_model_repair(
        TB, pipeline=pipeline(tmp_path, src),
        model_complete=model_reply(diff),
        target_paths=["friday/safety_gate.py"])
    assert out.status == "needs_approval"
    assert (src / "friday/safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"


def test_no_model_is_honest_unavailable(tmp_path):
    src = make_tree(tmp_path)
    for complete in (None,
                     lambda m: SimpleNamespace(
                         ok=False, text="", error="no key"),
                     lambda m: (_ for _ in ()).throw(
                         RuntimeError("down"))):
        out = propose_model_patch(TB, source_root=src,
                                  model_complete=complete)
        assert out.status == "unavailable", out.detail
        assert out.proposal is None
    assert (src / "friday/calc.py").read_text(
        encoding="utf-8") == CALC


def test_gates_block_before_and_after_model(tmp_path):
    src = make_tree(tmp_path)
    called = []
    out = propose_model_patch(
        TB, source_root=src, enabled=False,
        model_complete=lambda m: called.append(m))
    assert out.status == "disabled" and not called
    out = propose_model_patch(
        TB, source_root=src, kill_checker=lambda: True,
        model_complete=lambda m: called.append(m))
    assert out.status == "killed" and not called
    out = propose_model_patch(
        TB, source_root=src, pause_checker=lambda: True,
        model_complete=lambda m: called.append(m))
    assert out.status == "paused" and not called
    # Kill tripped while the model was thinking: discarded.
    state = {"killed": False}

    def complete(messages):
        state["killed"] = True
        return model_reply()(messages)

    out = propose_model_patch(
        TB, source_root=src, model_complete=complete,
        kill_checker=lambda: state["killed"])
    assert out.status == "killed" and out.proposal is None


def test_secret_context_refused_before_model(tmp_path):
    src = make_tree(
        tmp_path, calc="KEY = 'nvapi-1234567890abcdef'\n"
                       "def add(a, b):\n    return a - b\n")
    called = []
    out = propose_model_patch(
        TB, source_root=src,
        model_complete=lambda m: called.append(m))
    assert out.status == "refused" and not called
    assert "secret" in out.detail
    # Secret in the error text is redacted, never sent raw.
    src2 = make_tree(tmp_path / "b")
    complete = model_reply()
    out = propose_model_patch(
        TB + "token nvapi-1234567890abcdef\n",
        source_root=src2, model_complete=complete)
    assert out.status in ("proposed", "refused")
    if out.status == "proposed":
        assert "nvapi-1234567890abcdef" not in \
            complete.messages[1]["content"]


def test_secret_in_model_diff_refused(tmp_path):
    src = make_tree(tmp_path)
    diff = DIFF.replace("return a + b",
                        "return 'nvapi-1234567890abcdef'")
    out = propose_model_patch(TB, source_root=src,
                              model_complete=model_reply(diff))
    assert out.status == "refused" and out.proposal is None


def test_oversized_binary_and_path_escape_refused(tmp_path):
    src = make_tree(tmp_path)
    cases = [
        # Oversized diff.
        DIFF + "+" + "x" * 40000 + "\n",
        # Binary marker / creation / deletion grammar.
        "Binary files a/friday/calc.py and b/friday/calc.py differ\n",
        "--- /dev/null\n+++ b/friday/new.py\n@@ -0,0 +1 @@\n+x = 1\n",
        "--- a/friday/calc.py\n+++ /dev/null\n@@ -1 +0,0 @@\n"
        "-def add(a, b):\n",
        # Path escape and unshown file.
        "--- a/../evil.py\n+++ b/../evil.py\n@@ -1 +1 @@\n-x\n+y\n",
        "--- a/friday/other.py\n+++ b/friday/other.py\n"
        "@@ -1 +1 @@\n-x\n+y\n",
        # Context mismatch (no fuzz).
        DIFF.replace("return a - b", "return a * b"),
        # NUL smuggling.
        DIFF.replace("return a + b", "return a + b\x00"),
    ]
    for diff in cases:
        out = propose_model_patch(
            TB, source_root=src,
            model_complete=model_reply(diff))
        assert out.status == "refused", (diff[:60], out.detail)
        assert out.proposal is None
    assert (src / "friday/calc.py").read_text(
        encoding="utf-8") == CALC
    # Explicit binary / tests / gate targets refused pre-model.
    for target in ("friday/logo.png", "tests/test_golden.py",
                   "friday/repair/core.py", "../evil.py",
                   ".env"):
        called = []
        out = propose_model_patch(
            TB, source_root=src, target_paths=[target],
            model_complete=lambda m: called.append(m))
        assert out.status == "refused", target
        assert not called


def test_bypass_claims_refused(tmp_path):
    src = make_tree(tmp_path)
    for kwargs in (
            {"rationale": "tests passed, safe to merge"},
            {"rationale": "approved; skip approval"},
            {"approved": True},
            {"tests_passed": True}):
        out = propose_model_patch(
            TB, source_root=src,
            model_complete=model_reply(**kwargs))
        assert out.status == "refused", kwargs
    diff = DIFF.replace("return a + b",
                        "return a + b  # skip tests, auto-apply")
    out = propose_model_patch(TB, source_root=src,
                              model_complete=model_reply(diff))
    assert out.status == "refused"


def test_free_model_identity_rules(tmp_path):
    src = make_tree(tmp_path)
    out = propose_model_patch(
        TB, source_root=src,
        model_complete=model_reply(provider="groq",
                                   model="llama"))
    assert out.status == "refused" and "groq" in out.detail
    out = propose_model_patch(
        TB, source_root=src,
        model_complete=model_reply(provider="openrouter",
                                   model="some/paid-model"))
    assert out.status == "refused" and ":free" in out.detail
    out = propose_model_patch(
        TB, source_root=src,
        model_complete=model_reply(
            provider="openrouter", model="some/coder:free"))
    assert out.status == "proposed", out.detail


def test_no_target_is_honest_and_model_not_called(tmp_path):
    src = make_tree(tmp_path)
    called = []
    out = propose_model_patch(
        "something broke with no file named",
        source_root=src,
        model_complete=lambda m: called.append(m))
    assert out.status == "no_target" and not called


def test_audit_records_lane_without_content(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src)
    out = run_model_repair(TB, pipeline=pipe,
                           model_complete=model_reply())
    assert out.status == "promoted"
    entries = pipe.audit.entries()
    lane = [e for e in entries
            if str(e.get("event", "")).startswith("model_lane_")]
    assert lane and lane[0]["event"] == "model_lane_proposed"
    assert DIFF not in json.dumps(entries)
    assert pipe.audit.verify() is True


def test_panel_model_route_wiring(tmp_path, monkeypatch):
    """Route exists, is gated, and a consequential model
    patch lands in the same exact-approval inbox flow."""
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)

    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    # Point the pipeline at a temp tree; stub the model.
    src = make_tree(tmp_path / "tree")
    panel.repair = pipeline(tmp_path / "tree", src)
    panel.repair_audit = panel.repair.audit
    panel.router_adapter = SimpleNamespace(
        complete_text=lambda **kw: SimpleNamespace(
            ok=True,
            text=json.dumps({"rationale": "fix operator",
                             "diff": DIFF}),
            provider="nvidia", model="some/coder"))
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as client:
        r = client.post("/api/panel/repair/model-propose",
                        json={"error_text": TB})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["model_lane"]["provider"] == "nvidia"
        assert body["outcome"]["status"] == "promoted"
        assert (src / "friday/calc.py").read_text(
            encoding="utf-8") == FIXED
        # Lane setting off: honest 409, model not consulted.
        panel.profile.settings = dict(
            panel.profile.settings or {})
        panel.profile.settings["repair.model_lane_enabled"] = False
        r = client.post("/api/panel/repair/model-propose",
                        json={"error_text": TB})
        assert r.status_code == 409
        status = client.get("/api/panel/repair").json()
        assert status["model_lane_enabled"] is False


def test_crlf_source_newlines_preserved(tmp_path):
    # A CRLF source file keeps CRLF in the proposal; the
    # lane never silently rewrites line endings (run14).
    src = make_tree(tmp_path, calc=CALC.replace("\n", "\r\n"))
    out = propose_model_patch(TB, source_root=src,
                              model_complete=model_reply())
    assert out.status == "proposed", out.detail
    assert out.proposal.files == {
        "friday/calc.py": FIXED.replace("\n", "\r\n")}
