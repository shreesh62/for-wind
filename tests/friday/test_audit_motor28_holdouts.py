"""Audit motor28 holdouts: strict-bool, fabricated success, bounds,
coordinate/pointer honesty, privacy, leaks. Fakes only."""
import math
import pytest

NAN = float("nan"); INF = float("inf")
SECRET = "sk-" + "A" * 40

from friday.overlay.geometry import (GeometryRefusal, Monitor, Rect,
    TargetGeometry, geometry_from_observation, sendinput_absolute)
from friday.motor.coords import (canvas_to_screen, logical_to_physical,
    map_stroke_to_canvas, screen_to_canvas)
from friday.motor.paths import (dedupe, fitts_duration_ms, plan_samples,
    stroke_duration_ms, telemetry, PathSample)
from friday.motor.plan import MotorPlan, MotorRefusal, MotorStep, Stroke
from friday.motor.executor import (MotorExecutor, RecordingBackend,
    Win32PointerBackend)
from friday.motor.settle import element_signature, settle_poll
from friday.overlay.animation import (click_pulse_frames, glide_duration_ms,
    plan_path, trail_points, travel_duration_ms, CursorFrame)
from friday.overlay.cursor import OverlaySettings, VirtualCursor
from friday.overlay.progress import ProgressTracker
from friday.overlay.privacy import safe_target_label, safe_text, step_label
from friday.overlay.render import draw_commands, progress_card_commands
from friday.overlay.win32_overlay import (_LayeredWindow, Win32OverlayService,
    commands_bbox)
from friday.motor.drawing import drawing_plan, heart_stroke, rect_stroke, text_strokes
from friday.motor.paint import (PaintCommand, PaintElement, PaintSurfaceAdapter,
    SimulatedPaintSurface, discover_paint, run_paint, unique_path, verify_png)
from friday.motor.capcut import (CapCutCommand, TimelineCalibration,
    discover_capcut, trim_end_plan, validate_command, volume_plan)
from friday.motor.video_verify import (ExportExpectation, extract_frame,
    probe_media, verify_export)

MON = [Monitor(Rect(0, 0, 1920, 1080), scale=1.0, primary=True)]

# ---- geometry / coords / paths / plan / primitives
def test_sendinput_offscreen_and_nan_refuse():
    # Mapping is pure; real-input layer refuses off-screen.
    be = Win32PointerBackend(monitors=MON, user32=FakeUser32())
    with pytest.raises(GeometryRefusal): be.move(5000, 10)
    with pytest.raises(GeometryRefusal): sendinput_absolute((NAN, 10), MON)
    with pytest.raises(GeometryRefusal): sendinput_absolute((True, 10), MON)

def test_validate_fresh_nan_and_strict_bool():
    g = TargetGeometry("screen", Rect(0,0,10,10), taken_at=100.0,
                       page_visible="false")
    with pytest.raises(GeometryRefusal): g.validate_fresh(now=NAN)
    with pytest.raises(GeometryRefusal): g.validate_fresh(now=101, max_age_s=NAN)
    g2 = TargetGeometry("dom_viewport_css", Rect(0,0,10,10), taken_at=100,
        viewport_css=(800,600), content_origin_screen=(0,0),
        page_visible="false", scroll_css=(0,0))
    with pytest.raises(GeometryRefusal): g2.to_screen(MON)
    with pytest.raises(GeometryRefusal):
        g2.validate_fresh(now=101, current_scroll_css=(NAN, 0))
    g3 = TargetGeometry("screen", Rect(0,0,10,10), taken_at=100,
                        window_rect_screen=Rect(0,0,100,100))
    with pytest.raises(GeometryRefusal):
        g3.validate_fresh(now=101, current_window_rect=Rect(NAN,0,100,100))

def test_to_screen_degenerate_and_outside():
    for b in (Rect(NAN,0,10,10), Rect(0,0,0,10), Rect(0,0,10,0)):
        with pytest.raises(GeometryRefusal):
            TargetGeometry("screen", b).to_screen(MON)
    with pytest.raises(GeometryRefusal):  # screenshot outside capture
        TargetGeometry("screenshot_px", Rect(900,0,10,10),
            capture_rect_screen=Rect(0,0,800,600),
            capture_size_px=(800,600)).to_screen(MON)
    with pytest.raises(GeometryRefusal):  # normalized huge size
        TargetGeometry("normalized", Rect(0.1,0.1,5,5),
            capture_rect_screen=Rect(0,0,800,600)).to_screen(MON)
    with pytest.raises(GeometryRefusal):
        Rect.from_seq([True, 0, 10, 10])
    with pytest.raises(GeometryRefusal):
        Rect.from_seq(["0", 0, 10, 10])

def test_geometry_from_observation_malformed_no_raise():
    class Obs: pass
    o = Obs(); o.source="dom"; o.surface="browser"; o.snap_id="x"
    o.taken_at="bad"; o.geometry={"page_visible":"false",
        "window_rect_screen":["bad"], "viewport_css":"bad",
        "device_pixel_ratio":"bad", "scroll_css":(NAN,0)}
    g = geometry_from_observation([0,0,10,10], o)
    assert g is not None
    assert g.page_visible is False
    assert g.viewport_css is None
    assert g.device_pixel_ratio == 0.0
    assert g.taken_at == 0.0
    with pytest.raises(GeometryRefusal): g.to_screen(MON)

def test_coords_strict_and_bounded():
    with pytest.raises(GeometryRefusal): screen_to_canvas((1,1), Rect(NAN,0,100,100))
    with pytest.raises(GeometryRefusal):
        logical_to_physical((1,1), Monitor(Rect(NAN,0,100,100)))
    with pytest.raises(GeometryRefusal):
        canvas_to_screen((0.5,0.5), Rect(0,0,100,100), clamp="false")
    with pytest.raises(GeometryRefusal): canvas_to_screen((True,0), Rect(0,0,100,100))
    with pytest.raises(GeometryRefusal):
        map_stroke_to_canvas([(i/30000, 0.5) for i in range(30000)],
                             Rect(0,0,100,100))

def test_paths_negative_bool_bounded():
    with pytest.raises(ValueError): fitts_duration_ms(-100)
    assert fitts_duration_ms(500, min_ms=-50) == \
        pytest.approx(611.8297415135119)
    assert stroke_duration_ms(500, min_ms=-50) == \
        pytest.approx(555.5555555555555)
    with pytest.raises(ValueError): dedupe([(True, 0), (1, 1)])
    with pytest.raises(ValueError): dedupe([("1", 0), (1, 1)])
    with pytest.raises(ValueError):
        dedupe([(float(i), 0) for i in range(30000)])
    with pytest.raises(ValueError):
        plan_samples([(0,0),(10,0)], duration_ms=10**9)
    t = telemetry([PathSample(0, NAN, 0, NAN), PathSample(10, 1, 1, 5)])
    assert (t.samples, t.length_px, t.peak_speed_px_s,
            t.duration_ms, t.profile) == (0, 0, 0, 0, "")

def test_plan_strict_bool_and_caps():
    with pytest.raises(MotorRefusal): Stroke([(0,0),(1,1)], closed="false")
    with pytest.raises(MotorRefusal): Stroke([(0,0),(1,1)], hold_down_ms=10**9)
    with pytest.raises(MotorRefusal): Stroke([(0,0),(1,1)], speed_px_s=10**9)
    with pytest.raises(MotorRefusal): MotorStep("wait", wait_ms=10**9)
    with pytest.raises(MotorRefusal):
        MotorPlan("x", [MotorStep("wait"), MotorStep("wait")], declared_steps=1)
    with pytest.raises(MotorRefusal):
        MotorPlan("x", [MotorStep("wait")] * 5000)


# ---- executor / settle
def test_executor_strict_flags_and_backend():
    ex = MotorExecutor(RecordingBackend(), return_pointer="false",
                       leave_cursor="false", reduced_motion="false")
    assert ex.return_pointer is False and ex.leave_cursor is False
    assert ex.reduced_motion is False
    b = RecordingBackend()
    with pytest.raises((MotorRefusal, ValueError)): b.move(NAN, 0)
    with pytest.raises((MotorRefusal, ValueError)): b.button_down("bogus")

class FakeUser32:
    def __init__(self): self.cursor=(0,0); self.set_ok=0; self.get_ok=0
    def SetCursorPos(self,x,y): return self.set_ok
    def GetCursorPos(self,pt):
        o=getattr(pt,"_obj",pt); o.x,o.y=5,6; return self.get_ok
    def SendInput(self,*a): return 1

def test_win32_pointer_honesty():
    u = FakeUser32(); be = Win32PointerBackend(user32=u)
    with pytest.raises(MotorRefusal): be.move(10,10)
    with pytest.raises(MotorRefusal): be.get_position()
    with pytest.raises((MotorRefusal, ValueError)): be.move(NAN,10)
    with pytest.raises((MotorRefusal, ValueError)): be.button_down("bogus")

def test_executor_error_redacted_and_no_fabricated_return():
    class Boom(RecordingBackend):
        def move(self,x,y): raise RuntimeError("failed " + SECRET + " x"*500)
    plan = MotorPlan("p",[MotorStep("move",point=(10,10))])
    r = MotorExecutor(Boom()).execute(plan)
    assert r.ok is False and SECRET not in r.error
    assert r.error.startswith("RuntimeError: failed [redacted]")
    assert len(r.error) == 300 and r.error.endswith("…")
    class NanOrigin(RecordingBackend):
        def get_position(self): return (NAN,NAN)
    be = NanOrigin(); ex = MotorExecutor(be)
    r = ex.execute(plan)
    assert ex.pointer_returned is False
    assert all(not (isinstance(e[1],float) and math.isnan(e[1]))
               for e in be.events if e[0]=="move")

def test_executor_missing_delivery_and_wait_only_first_action():
    class Bare:
        def move(self,x,y): pass
        def button_down(self,b="left"): pass
        def button_up(self,b="left"): pass
        def click(self,b="left"): pass
        def key(self,k): pass
        def type_text(self,t): pass
        def get_position(self): return (0,0)
    with pytest.raises(MotorRefusal):
        MotorExecutor(Bare()).execute(MotorPlan("p",[MotorStep("wait",wait_ms=1)]))
    r = MotorExecutor(RecordingBackend()).execute(
        MotorPlan("p",[MotorStep("wait",wait_ms=1)]))
    assert r.ok is True and r.first_action_ms is None
    assert r.steps_done == 1

def test_executor_click_uncertain_not_released_twice():
    class ClickBoom(RecordingBackend):
        def click(self,button="left"):
            self.button_down(button); self.button_up(button)
            raise RuntimeError("uncertain after click")
    be = ClickBoom()
    r = MotorExecutor(be).execute(MotorPlan("p",[MotorStep("click",point=(5,5))]))
    assert r.ok is False
    assert [e[0] for e in be.events].count("up") == 1

def test_executor_clock_nan_fails_not_hangs():
    calls=[0]
    def sleeper(s):
        calls[0]+=1
        if calls[0]>20: raise RuntimeError("spin guard")
    ex = MotorExecutor(RecordingBackend(), clock=lambda: NAN, sleeper=sleeper)
    r = ex.execute(MotorPlan("p",[MotorStep("wait",wait_ms=1000)]))
    assert r.ok is False
    assert r.error == "ValueError: wait due time invalid: nan"
    assert calls[0] == 0

def test_settle_strict_bool_and_redaction():
    out = settle_poll(lambda: [1], timeout_s=0.05, wait=lambda s: None,
                      conclusive=lambda v: "false")
    assert out.met is False
    out = settle_poll(lambda: [1], timeout_s=0.05, wait=lambda s: None,
                      conclusive=lambda v: 1)
    assert out.met is False
    class E: name="x"; role="button"; bounds=Rect(0,0,10,10)
    e=E(); e.enabled="false"; e.value=""
    assert element_signature([e])[0][3] is False
    def boom(): raise RuntimeError(SECRET + " y"*500)
    out = settle_poll(boom, timeout_s=0.01, wait=lambda s: None,
                      conclusive=lambda v: True)
    assert SECRET not in out.settle_error
    assert len(out.settle_error) == 299
    assert out.settle_error.endswith("…")
    assert out.met is False

# ---- animation / hover / tracking
def test_animation_nan_strict_caps():
    with pytest.raises(ValueError): travel_duration_ms(NAN)
    with pytest.raises(ValueError): glide_duration_ms(-5)
    assert travel_duration_ms(500, reduced_motion="false") == \
        pytest.approx(596.6990456911182)
    with pytest.raises(ValueError): plan_path((0,0),(NAN,0))
    assert len(click_pulse_frames((0,0), fps=10**9)) == 102
    frames=[CursorFrame(i,i,i) for i in range(5000)]
    trail = trail_points(frames, max_points=10**9)
    assert len(trail) == 99
    assert trail[0] == {"opacity": 0.003, "radius": 3.05,
                         "x": 4504.0, "y": 4504.0}
    assert trail[-1]["x"] == 4994.0


# ---- cursor / progress / privacy / render / wiring
def test_cursor_settings_and_intent_honesty():
    s=OverlaySettings(enabled="false", fps=NAN, idle_hide_s=INF)
    assert s.enabled is False and math.isfinite(s.fps)
    cur=VirtualCursor(OverlaySettings(), monitors=MON)
    i=cur.intent("t","click",Rect(5000,5000,50,50),label="x")
    assert i.visible is False
    i=cur.intent("t","click",Rect(10,10,50,50),label="x",delivery="bogus")
    # Corrupt delivery is normalised to the honest "none",
    # never echoed back as a real delivery lane.
    assert i.delivery == "none"
    assert i.visible is True
    cur.follow_point(5000,5000)
    assert cur.tick()["visible"] is False
    assert OverlaySettings.from_dict("bad").enabled is True


def test_progress_caps_and_restore():
    tr=ProgressTracker(max_events=10**9, max_finished=10**9)
    assert tr._max_events == 10000 and tr._max_finished == 1000
    tid=tr.create_task("g")
    tr.plan_ready(tid,[{"action":"a"}]*2000)
    assert tr.get(tid)["fraction"] is None  # truncated total unknown
    tr2=ProgressTracker()
    tr2.restore_state({"tasks":[{"id":"x","goal":"g","state":"done",
        "steps":[{"index":0,"label":"a","status":"done"}],
        "steps_total":"false"}]})
    assert tr2.get("x")["fraction"] is None

def test_privacy_more_shapes():
    assert safe_text("go www.example.com/x?token="+SECRET) == "go [link]"
    assert safe_text(r"open \\server\share\secret.txt") == "open [path]"
    assert safe_target_label("1-2-3-4-5-6")=="[code]"
    assert step_label("type","Search",typed_chars=-5) == "Typing in Search"
    capped = safe_text("word "*100000)
    assert len(capped) == 240 and capped.endswith("…")

def test_render_strict_and_redacted():
    cmds=draw_commands({"visible":"false","x":10,"y":10,"label":"hi"})
    assert cmds==[]
    cmds=draw_commands({"visible":True,"x":NAN,"y":10,"label":SECRET})
    assert cmds==[]
    cmds=draw_commands({"visible":True,"x":10,"y":10,"label":SECRET,
                        "opacity":5,"trail":[{"x":1,"y":1,"radius":3,"opacity":1}]*500})
    assert SECRET not in str(cmds) and len(cmds) == 39
    assert [c.get("opacity", 1) for c in cmds][-4:] == \
        [1.0, 1.0, 1.0, 1.0]
    assert max(c.get("opacity", 1) for c in cmds) == 1.0
    card=progress_card_commands({"goal":SECRET,"state":"running",
        "steps_total":True,"steps_done":1,"elapsed_s":NAN})
    assert SECRET not in str(card) and "nan" not in str(card).lower()


# ---- win32 overlay
class FakeDll:
    def __init__(self): self.calls=[]; self.ret=1
    def __getattr__(self,name):
        def f(*a):
            self.calls.append((name,a)); return self.ret
        return f

def test_win32_window_honesty_and_leaks():
    u,g,k=FakeDll(),FakeDll(),FakeDll()
    w=_LayeredWindow(u,g,k,"cls",capture_excluded="false")
    assert w.capture_excluded is False
    w.hwnd=123; w.visible=True; u.ret=0
    assert w.hide() is False and w.visible is True
    assert w.destroy() is False and w.hwnd==123
    assert commands_bbox([{"op":"circle","x":NAN,"y":0,"radius":5}]) is None
    w2=_LayeredWindow(u,g,k,"cls"); w2.hwnd=1
    assert w2.render([{"op":"circle","x":NAN,"y":0,"radius":5}]) is False
    # GDI handle leak on draw exception
    class BadGdi(FakeDll):
        def RoundRect(self,*a): raise RuntimeError("boom")
    g2=BadGdi(); w3=_LayeredWindow(u,g2,k,"cls")
    with pytest.raises(RuntimeError):
        w3._draw(1,{"op":"round_rect","rect":{"x":0,"y":0,"w":10,"h":10},
                    "fill":"#10162b","fill_opacity":1,"stroke":"#ffffff"},
                 Rect(0,0,100,100))
    assert [c[0] for c in g2.calls].count("DeleteObject") == 2
    assert g2.calls[-1][0] == "DeleteObject"

def test_win32_current_card_future_not_held():
    tr=ProgressTracker(clock=lambda:100.0); tid=tr.create_task("g")
    tr.task_done(tid)
    svc=Win32OverlayService(VirtualCursor(),tr)
    svc._now=lambda: 0.0  # finished_at in future vs now
    assert svc._current_card() is None

# ---- drawing / video / paint / capcut / verify
def test_drawing_bounds_and_privacy():
    with pytest.raises(MotorRefusal): text_strokes("A"*500)
    with pytest.raises(MotorRefusal): text_strokes("HELLO",origin=(0.08,0.95),height=0.2)
    with pytest.raises((MotorRefusal,ValueError)): rect_stroke(0,0,-1,1)
    with pytest.raises((MotorRefusal,ValueError)): heart_stroke((0.5,0.5),-0.2)
    plan=drawing_plan("house",text="HELLO",group_styles="false")
    assert plan.name == "draw house + text (5 chars)"
    assert [s.label for s in plan.strokes if "HELLO" in s.label] == []


def test_paint_discovery_and_verify_bounds(tmp_path):
    els=[PaintElement("Pencil","button",Rect(0,0,40,40),enabled="false"),
         PaintElement("4px","menuitem",Rect(0,0,40,20),enabled="false"),
         PaintElement("Canvas","pane",Rect(0,200,800,600))]
    disc=discover_paint(els)
    assert disc.tools == {} and disc.sizes == []
    p=tmp_path/"x.png"
    from PIL import Image; Image.new("RGB",(10,10),"white").save(p)
    assert verify_png(p,min_ink_fraction=NAN)["ok"] is False
    assert verify_png(p,min_ink_fraction=-1)["ok"] is False
    with pytest.raises(ValueError): PaintSurfaceAdapter().wait(10**9)
    # unique_path second collision
    a=tmp_path/"a.png"; a.write_bytes(b"x")
    u1=unique_path(a); u1.write_bytes(b"x")
    u2 = unique_path(a)
    assert u1.name.startswith("a-") and u1.suffix == ".png"
    assert u2.name == u1.stem + "-2.png"
    assert not u2.exists()

def test_paint_tool_fallback_refused(tmp_path):
    surf=SimulatedPaintSurface()
    orig=surf.elements
    surf.elements=lambda:[e for e in orig() if e.name!="Brushes"]
    cmd=PaintCommand(subject="house",tool="brush",
                     save_path=str(tmp_path/"o.png"))
    r=run_paint(cmd,surf)
    assert r.ok is False
    assert r.error.startswith(
        "MotorRefusal: Paint brush tool not found; "
        "tools seen: ['color1', 'eraser', 'fill', "
        "'pencil', 'select', 'size', 'text']")

def test_capcut_validate_discovery_plans():
    cmd=CapCutCommand(inputs=["a.mp4"],fps=0)
    with pytest.raises(MotorRefusal): validate_command(cmd)
    cmd=CapCutCommand(inputs=[f"{i}.mp4" for i in range(100)])
    with pytest.raises(MotorRefusal): validate_command(cmd)
    els=[PaintElement("Timeline","pane",Rect(0,0,800,100),enabled="false"),
         PaintElement("Volume 150%","slider",Rect(0,0,200,20))]
    disc=discover_capcut(els,truncated="false")
    assert disc.timeline is None and disc.truncated is False
    # 150% is corrupt, not clamped into a plausible level.
    assert disc.volume_value is None
    clip=PaintElement("Clip 1","",Rect(0,0,200,50))
    with pytest.raises(MotorRefusal):
        TimelineCalibration.from_clip(clip,2.0,timeline_start_s=NAN)
    calib=TimelineCalibration(100,0)
    with pytest.raises((MotorRefusal,ValueError)): trim_end_plan(clip,calib,NAN)
    disc2=discover_capcut([PaintElement("Volume 50%","slider",Rect(0,0,200,20))])
    with pytest.raises((MotorRefusal,ValueError)): volume_plan(disc2,2.0)

def test_video_verify_strict(tmp_path):
    p=tmp_path/"v.mp4"; p.write_bytes(b"x"*20000)
    def runner(argv):
        return (False,'{"format":{"duration":"2"},"streams":'
                '[{"codec_type":"video","codec_name":"h264",'
                '"width":640,"height":360,"avg_frame_rate":"-30"}]}',"")
    info=probe_media(p,runner=runner,which=lambda x:"/bin/ffprobe")
    assert info.ok is False
    called=[]
    assert extract_frame(p,NAN,tmp_path/"f.png",
        runner=lambda a: called.append(a) or (0,"",""),
        which=lambda x:"/bin/ffmpeg") is None and not called
    exp=ExportExpectation.from_dict({"require_audio":"false"})
    assert exp.require_audio is False
    # tail colour on very short media must be checked, not omitted
    def runner2(argv):
        if argv[0]=="ffprobe":
            return (0,'{"format":{"duration":"0.5"},"streams":'
                    '[{"codec_type":"video","codec_name":"h264",'
                    '"width":640,"height":360,"avg_frame_rate":"30"}]}',"")
        return (1,"","no frame")
    v=verify_export(p,ExportExpectation(tail_colour="red",min_bytes=1),
                    runner=runner2,which=lambda x:"/bin/x",
                    work_dir=tmp_path)
    assert v["ok"] is False
    assert "tail_colour" in [c["name"] for c in v["checks"]]
    tail = [c for c in v["checks"] if c["name"] == "tail_colour"]
    assert len(tail) == 1 and tail[0]["ok"] is False
