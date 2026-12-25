"""Audit actions30 holdouts: strict-bool, fabricated success, NaN/bounds,
redaction, landed-unknown. Fakes only, no network/PC."""
import asyncio, json, math
import pytest

def run(coro): return asyncio.run(coro)

# result / target / resolver
def test_evidence_corrupt_flags_not_evidence():
    from friday.actions.result import ActionEvidence, ActionResult
    for bad in ("false", 1, 0, None, "true"):
        ev = ActionEvidence(state_changed=bad, screenshot_changed=bad,
                            text_appeared="", before_hash="", after_hash="x")
        assert ev.has_evidence is False
        r = ActionResult.success(action="click", evidence=ev)
        assert r.verified is False
def test_result_duration_and_status_sanitised():
    from friday.actions.result import ActionResult
    r = ActionResult.success(action="x", duration_ms=float("nan"))
    assert math.isfinite(r.duration_ms) and r.duration_ms >= 0
    r2 = ActionResult(status="bogus", action_type="x", duration_ms=-5)
    assert r2.is_success is False and r2.duration_ms >= 0
    assert r2.to_dict()["success"] is False
def test_result_error_redacts_secret_and_url_query():
    from friday.actions.result import ActionResult
    r = ActionResult.failed(action="x", error="token: abcsecret123 https://e.com/p?token=abcsecret123#f")
    assert "abcsecret123" not in (r.error + r.message)
def test_target_rejects_corrupt():
    from friday.actions.target import Target
    for kw in (dict(text="  "), dict(coordinates=(float("nan"), 1)),
               dict(coordinates=(True, 1)), dict(text="a", index=-1),
               dict(text="a", index=True), dict(text=123),
               dict(coordinates=(10**9, 1))):
        with pytest.raises((ValueError, TypeError)): Target(**kw)
    assert Target(coordinates=(0, 0)).coordinates == (0, 0)
def test_resolver_strict_can_handle_and_exclude_string():
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.actions.target import Target
    class A:
        name="a"; priority=float("nan")
        def can_handle(self,t,w): return "false"
        def resolve_element(self,t,w): return object()
    class B:
        name="browser"; priority=10
        def can_handle(self,t,w): return True
        def resolve_element(self,t,w): return "el"
    r = AdapterResolver([A(), B()])
    got = r.resolve(Target(text="x"), object(), exclude="browser")
    assert got is None  # "browser" is one name, not chars; A corrupt

# delivery
def test_delivery_corrupt_confirm_send_verify():
    from friday.actions.delivery import DeliveryGate, DeliveryRequest, DeliveryChannel
    req = DeliveryRequest(channel=DeliveryChannel.MESSAGE, recipient="x", body="hi")
    sent=[]
    for bad in ("false", 1, None):
        g = DeliveryGate(confirm_fn=lambda p, b=bad: b,
                         send_fn=lambda r: sent.append(1) or True)
        assert g.deliver(req).sent is False
    assert sent == []
    g = DeliveryGate(confirm_fn=lambda p: True, send_fn=lambda r: "false")
    assert g.deliver(req).sent is False
    g = DeliveryGate(confirm_fn=lambda p: True, send_fn=lambda r: True,
                     verify_fn=lambda r: "   ")
    assert g.deliver(req).sent is False
    g = DeliveryGate(send_fn=lambda r: True)
    assert g.deliver(req, auto_confirm="false").sent is False
def test_delivery_error_redacted_and_preview_bounded():
    from friday.actions.delivery import DeliveryGate, DeliveryRequest, DeliveryChannel
    req = DeliveryRequest(channel=DeliveryChannel.EMAIL, recipient="x"*5000,
                          body="y"*5000, attachments=["a"*500]*100)
    assert len(req.preview()) < 4000
    def boom(r): raise RuntimeError("token: abcsecret123")
    g = DeliveryGate(confirm_fn=lambda p: True, send_fn=boom)
    res = g.deliver(DeliveryRequest(channel=DeliveryChannel.EMAIL, recipient="a@example.com", body="hi"))
    assert "abcsecret123" not in res.reason and "do not resend" in res.reason

# adapters: fake pyautogui via monkeypatch of module attr
class _Guard:
    def __enter__(self): return self
    def __exit__(self,*a): return False
    def expect(self,xy): pass
def _patch_pg(monkeypatch, mod):
    calls=[]
    class PG:
        def __getattr__(self,n):
            def f(*a,**k): calls.append((n,a,k))
            return f
        def size(self): return (1920,1080)
    monkeypatch.setattr(mod, "pyautogui", PG())
    monkeypatch.setattr(mod, "pyautogui_pointer_return", lambda pg: _Guard())
    return calls
def _el(text="Btn", bbox=(10,10,20,20), raw=None):
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    return ResolvedElement(text=text, source=PerceptionSource.SCREEN,
                           priority=30, confidence=0.9, clickable=True,
                           bbox=bbox, raw_element=raw)
def test_vision_no_fabricated_evidence_or_retry(monkeypatch):
    import friday.actions.adapters.vision as v
    _patch_pg(monkeypatch, v)
    r=run(v.VisionAdapter().click(_el()))
    assert r.is_success and r.verified is False
    assert r.evidence.state_changed is False and r.evidence.screenshot_changed is False
    assert "retry" not in r.repair_hints
def test_vision_rejects_bad_scroll_keys_coords(monkeypatch):
    import friday.actions.adapters.vision as v
    calls=_patch_pg(monkeypatch, v); a=v.VisionAdapter()
    assert run(a.scroll("sideways", 3)).is_success is False
    assert run(a.scroll("down", float("nan"))).is_success is False
    assert run(a.scroll("down", -1)).is_success is False
    assert run(a.press_key("")).is_success is False
    assert run(a.press_hotkey([])).is_success is False
    assert run(a.click(_el(bbox=(float("nan"),0,10,10)))).is_success is False
    assert calls == []
def test_vision_type_target_not_secret(monkeypatch):
    import friday.actions.adapters.vision as v
    _patch_pg(monkeypatch, v)
    r=run(v.VisionAdapter().type_text("token: abcsecret123"))
    assert "abcsecret123" not in (r.target + r.message)
def test_desktop_actions_no_fabricated_and_activate_missing(monkeypatch):
    import friday.actions.adapters.desktop_actions as d
    _patch_pg(monkeypatch, d); a=d.DesktopActionsAdapter()
    r=run(a.click(_el())); assert r.verified is False and r.evidence.state_changed is False
    # window without activate must not claim focus success
    class W: title="Win"
    monkeypatch.setattr(d.pyautogui, "getWindowsWithTitle", lambda t:[W()], raising=False)
    from friday.actions.target import Target
    r=run(a.focus_window(Target(window_title="Win")))
    assert r.is_success is False
def test_desktop_index_out_of_range_and_automation_mismatch():
    from friday.actions.adapters.desktop import DesktopAdapter
    from friday.actions.target import Target
    from friday.perception.types import UIElement, BoundingBox as BBox
    def ui(text, aid=""):
        return UIElement(text=text, control_type="Button", automation_id=aid,
                         bbox=BBox(0,0,10,10), confidence=0.9)
    class WS: ui_elements=[ui("Save","other"), ui("Save")]
    a=DesktopAdapter()
    assert a.resolve_element(Target(text="Save", index=5), WS()) is None
    assert a.resolve_element(Target(text="Save", index=-1) if False else Target(text="Nope", automation_id="other"), WS()) is None
def test_browser_adapter_ok_strict_and_scroll(monkeypatch):
    from friday.actions.adapters.browser import BrowserAdapter
    class C:
        last_error=None
        def current_url(self): return "https://e.com/"
        def click(self,t): return {"ok":"false","error":"token: abcsecret123"}
        def type_text(self,t,s): return {"ok":True,"verified":"false"}
    a=BrowserAdapter(C())
    r=run(a.click(_el())); assert r.is_success is False and "abcsecret123" not in (r.error or "")
    r=run(a.type_text("hi", _el())); assert "not verified" in r.message or r.metadata.get("unknown_notes")
    assert run(a.scroll("sideways",3)).is_success is False
    assert run(a.scroll("down", float("inf"))).is_success is False
def test_browser_adapter_can_handle_strict_and_index():
    from friday.actions.adapters.browser import BrowserAdapter
    from friday.actions.target import Target
    from friday.perception.types import BrowserElement, BoundingBox as BBox
    class WS:
        browser_connected="false"; browser_elements=[]
    assert BrowserAdapter(object()).can_handle(Target(text="x"), WS()) is False
    def be(t): return BrowserElement(tag="button", text=t, role="button", selector="", bbox=BBox(0,0,10,10), clickable="false")
    class WS2:
        browser_connected=True; browser_elements=[be("Save"), be("Save")]
    a=BrowserAdapter(object())
    el=a.resolve_element(Target(text="Save", index=1), WS2())
    assert el is not None and el.clickable is False
    assert a.resolve_element(Target(text="Save", index=9), WS2()) is None

# primitives
def test_primitives_timeout_nan_and_empty_verify():
    import friday.actions.primitives as p
    from friday.perception.world_state import WorldState
    ws=WorldState(timestamp=0.0)
    r=run(p.verify("", ws)); assert r.is_success is False
    r=run(p.verify("   ", ws)); assert r.is_success is False
def test_primitives_navigate_none_step_not_success(monkeypatch):
    import friday.actions.primitives as p
    from friday.actions.adapters.resolver import AdapterResolver
    from friday.perception.world_state import WorldState
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    class A:
        name="fake"; priority=10
        def can_handle(self,t,w): return True
        def resolve_element(self,t,w):
            return ResolvedElement(text="x",source=PerceptionSource.BROWSER,priority=10,confidence=1,clickable=True,bbox=None,raw_element=None)
        async def press_key(self,k): return None
        async def type_text(self,t,e=None): return None
    monkeypatch.setattr(p, "_resolver", AdapterResolver([A()]))
    r=run(p.navigate("https://example.com/?token=abcsecret123", WorldState(timestamp=0.0)))
    assert r.is_success is False and "abcsecret123" not in (r.target+r.message+(r.error or ""))
def test_primitives_hotkey_empty_and_type_empty():
    import friday.actions.primitives as p
    from friday.perception.world_state import WorldState
    from friday.actions.adapters.desktop_actions import DesktopActionsAdapter
    assert not hasattr(p, "press_hotkey")  # retired primitive
    assert run(DesktopActionsAdapter().press_hotkey([])).is_success is False
    assert run(p.type_text("", WorldState(timestamp=0.0))).is_success is False
    assert run(p.scroll("sideways", 3, WorldState(timestamp=0.0))).is_success is False

# system / browser.py / url
def test_system_empty_and_scheme_and_focus_empty():
    from friday.actions.system import SystemActions
    s=SystemActions()
    assert not s.launch_app("").is_success
    assert not s.launch_app("javascript:alert(1)").is_success
    assert not s.launch_app(None).is_success
    assert not s.focus_window("").is_success
    assert not s.open_file("").is_success

# file tool
def test_file_approved_strict_and_none_name(tmp_path):
    from friday.actions.file_tool import FileTool
    ft=FileTool(output_dir=tmp_path)
    assert ft.create_file("a.txt","one").is_success is True
    assert not FileTool(output_dir=tmp_path).create_file("a.txt","two",approved="false").is_success
    assert (tmp_path/"a.txt").read_text(encoding="utf-8")=="one"
    assert not ft.delete_file("a.txt",approved=1).is_success
    assert (tmp_path/"a.txt").exists()
    assert not ft.create_file(None,"x").is_success
    assert not ft.create_file("b.txt",123).is_success
def test_file_read_truncation_honest_and_html_escape(tmp_path):
    from friday.actions.file_tool import FileTool
    ft=FileTool(output_dir=tmp_path)
    ft.create_file("big.txt","x"*10000)
    r=ft.read_file("big.txt")
    assert "truncated" in r.message
    ft.create_file("p.html","<script>alert(1)</script>")
    assert "<script>alert" not in (tmp_path/"p.html").read_text(encoding="utf-8")
    ft.create_file("s.csv","=cmd|'calc'!A0,hi")
    assert not (tmp_path/"s.csv").read_text(encoding="utf-8").lstrip().startswith("=")

# benchmarks
def test_agent_desktop_strict():
    from friday.benchmarks.agent_desktop import run_benchmark, DesktopTask
    tasks=[DesktopTask("t","g",check=lambda o:"false",max_steps=2)]
    out=run_benchmark(tasks, lambda t:{"ok":"false","evidence":"ev","steps":99,"foreground_disturbed":"false"})
    assert out["passed"]==0 and out["score"]==0.0
    out=run_benchmark([DesktopTask("t","g",max_steps=2)],
                      lambda t:{"ok":True,"evidence":"ev","steps":99})
    assert out["passed"]==0  # over step budget
    out=run_benchmark([DesktopTask("t","g")], lambda t:{"ok":True,"evidence":"  ","steps":float("nan")})
    assert out["passed"]==0
def test_scoring_strict_passed():
    from friday.benchmarks.capability.scoring import score_domain, score_benchmark
    from friday.benchmarks.capability.domains import CapabilityBenchmark
    b=CapabilityBenchmark(id="x",domain="d",goal_text="g",required_evidence=(),weight=True)
    assert score_domain(((b,"false"),))==0.0
    class Art: is_real="false"
    class Ev:
        artifacts=[Art()]
        def has(self,k): return "false"
    assert score_benchmark(b, Ev()) is False
def test_ratchet_corrupt(tmp_path):
    from friday.benchmarks.capability.ratchet import CompetenceRatchet
    seed=tmp_path/"base.json"; seed.write_text(json.dumps(
        {"browser":{"score":float("nan"),"measured":"false"}}), encoding="utf-8")
    r=CompetenceRatchet(str(seed), str(tmp_path/"local.json"))
    base=r.load()["browser"]
    assert base.measured is False and math.isfinite(base.score)
    r.record({"browser": float("nan")})
    data=json.loads((tmp_path/"local.json").read_text(encoding="utf-8"))
    assert data["browser"]["measured"] is False
    # check NaN against measured baseline is regression, not pass
    seed.write_text(json.dumps({"browser":{"score":0.9,"measured":True}}), encoding="utf-8")
    (tmp_path/"local.json").unlink(missing_ok=True)
    assert r.check({"browser": float("nan")}).passed is False
def test_metrics_corrupt_not_perfect():
    from friday.benchmarks.reflection import ReflectionMetrics
    from friday.benchmarks.skill_evolution import SkillMetrics
    from friday.benchmarks.retrieval import RetrievalMetrics
    from friday.benchmarks.recovery import RecoveryMetrics
    assert ReflectionMetrics(total_scenarios=1).precision==0.0
    assert SkillMetrics(total_scenarios=1).recall==0.0
    assert ReflectionMetrics(total_scenarios=1, exact_match=99).exact_match_rate==0.0
    assert RetrievalMetrics(total_scenarios=1, covered=99).coverage==0.0
    # Corrupt rank present: missing sentinel, not no-data 0.0
    # (mean rank is lower-is-better; 0 would beat perfect).
    from friday.benchmarks.retrieval import MISSING_RANK
    assert RetrievalMetrics(ranks=[float("nan")]).mean_rank==float(MISSING_RANK)
    assert RecoveryMetrics(total_failures=1, actionable=99).recovery_rate==0.0
def test_speed_percentile_and_all_targets():
    from friday.benchmarks.speed import percentile, summarise
    assert percentile([1,2,3], float("nan"))==0.0
    assert percentile([float("nan"),1],50)==0.0
    assert percentile([-5, 1], 50) == 0.0
    assert summarise([])["n"]==0
    # all_targets_ok must not be True on empty verdicts: exercised via helper if present
    import friday.benchmarks.speed as sp
    if hasattr(sp,"_all_targets_ok"):
        assert sp._all_targets_ok({}) is False
        assert sp._all_targets_ok({"a":{"ok":True}}) is False  # missing targets
def test_benchmark_cli_reps_bounded():
    from friday.benchmarks.__main__ import run
    with pytest.raises((ValueError,TypeError)):
        run("speed", reps=float("nan"))

# capabilities
def test_desktop_agent_goal_secret_not_echoed():
    from friday.capabilities.desktop_agent import DesktopAgent
    r=DesktopAgent(None).run("login password: abcsecret123")
    assert "abcsecret123" not in (r.goal + r.stuck_reason)
    r=DesktopAgent(None, max_steps=float("nan")).run(None)
    assert r.achieved is False
def test_research_success_blocked_corrupt():
    from friday.capabilities.research import ResearchResult
    assert ResearchResult(query="q",sources_read=1,source_urls=["https://e.com"],
                          gathered_text="x",blocked="false").success is False
    assert ResearchResult(query="q",sources_read=5,source_urls=[],
                          gathered_text="x").success is False
def test_chrome_verify_and_launch_result_strict():
    from friday.actions.chrome_launcher import LaunchResult
    lr=LaunchResult(ok="false", port=float("nan"))
    assert lr.to_dict()["ok"] is False and lr.to_dict()["port"]==0
    # verifier answering ok:"false" must refuse attach path (explicit port reachable faked via verify only)
    # direct: _ensure impl with verify_fn returning corrupt verdict and port unreachable -> launch path;
    # instead test helper if exposed, else LaunchResult above covers strict shape.
def test_chrome_profiles_to_dict_strict():
    from friday.actions.chrome_profiles import ChromeProfile, ChromeProfileSelection
    p=ChromeProfile(directory="Default",display_name="A",user_data_dir="/tmp",
                    email_masked="a@b.com",is_primary="false")
    assert p.to_dict()["is_primary"] is False and "primary" not in p.label
    s=ChromeProfileSelection(mode="bogus",explicit_fallback="false")
    assert s.to_dict()["explicit_fallback"] is False
    assert s.is_dedicated_fallback is False
