"""Run60-fix lane A holdouts (unseen variations).

Run60's reported tests/unit ids do not exist in the candidate;
these probe the underlying mechanisms instead: proactive
scheduler daily/catch-up across midnight and year boundary in
simulated timezones/dates, and battery state (discharging /
charging / stable) gating background work, Windows simulated
via fake platform/psutil/ctypes. No PC, voice off.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from friday.brain.scheduler import Job, Scheduler
from friday.presence import sample_presence
from friday.profile import Profile, ProfileGate
from friday.router.buddy import Presence, background_decision

AKL = ZoneInfo("Pacific/Auckland")   # UTC+13 in January
NYC = ZoneInfo("America/New_York")


def ts(tz, y, mo, d, h=0, mi=0, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=tz).timestamp()


def make(tmp_path, now, runner, tz_name, grace=900, profile=None):
    profile = profile or Profile(
        user_name="T", autonomy_preset="limitless")
    sched = Scheduler(tmp_path, ProfileGate(profile),
                      runner=runner, clock=lambda: now[0],
                      missed_grace_seconds=grace)
    sched.timezone_name = tz_name
    return sched


# ------------------------------------------- scheduler catch-up

def test_attempted_skip_job_keeps_final_retry_across_year(
        tmp_path):
    """Error backoff cumulative delay reaches the grace
    boundary; tick latency past it must not turn the last
    retry into skipped_missed (leap-year boundary, Auckland).
    """
    now = [ts(AKL, 2028, 12, 31, 12, 0)]
    calls = []
    sched = make(tmp_path, now,
                 lambda j: calls.append(now[0]) or
                 {"status": "error", "detail": "boom"},
                 "Pacific/Auckland")
    job = sched.create(Job(goal="flaky", kind="daily",
                           daily_time="23:50",
                           missed_policy="skip"))
    # Attempts at 23:50, +60, +120, +240 (backoff), then the
    # 5th lands 37s past the 900s grace, after midnight.
    for t in (ts(AKL, 2028, 12, 31, 23, 50),
              ts(AKL, 2028, 12, 31, 23, 51),
              ts(AKL, 2028, 12, 31, 23, 53),
              ts(AKL, 2028, 12, 31, 23, 57),
              ts(AKL, 2029, 1, 1, 0, 5, 37)):
        now[0] = t
        results = sched.run_due(t)
        assert [r["status"] for r in results] == ["error"], t
        assert results[0]["trigger"] == "due", t
    assert len(calls) == 5
    nxt = sched.get(job.id).next_run
    assert datetime.fromtimestamp(nxt, AKL) == datetime(
        2029, 1, 1, 23, 50, tzinfo=AKL)


def test_small_grace_attempted_job_not_skipped(tmp_path):
    """Grace shorter than one backoff step: a retrying
    skip-policy job still gets its attempts."""
    now = [ts(NYC, 2027, 6, 15, 12, 0)]
    outcomes = iter(["error", "error", "done"])
    sched = make(tmp_path, now,
                 lambda j: {"status": next(outcomes)},
                 "America/New_York", grace=90)
    sched.create(Job(goal="retry me", kind="daily",
                     daily_time="23:58", missed_policy="skip"))
    for t in (ts(NYC, 2027, 6, 15, 23, 58),
              ts(NYC, 2027, 6, 15, 23, 59),
              ts(NYC, 2027, 6, 16, 0, 1, 30)):
        now[0] = t
        results = sched.run_due(t)
    assert [r["status"] for r in results] == ["done"]
    assert results[0]["trigger"] == "due"


def test_gate_denied_skip_job_runs_when_reenabled(tmp_path):
    """Proactive toggled off over midnight is governance,
    not a missed occurrence: re-enabling after the grace
    window runs the job instead of skipping it."""
    profile = Profile(user_name="T",
                      autonomy_preset="limitless")
    profile.set_enabled("proactive_scheduled", False)
    now = [ts(AKL, 2028, 12, 31, 12, 0)]
    ran = []
    sched = make(tmp_path, now,
                 lambda j: ran.append(j.goal) or
                 {"status": "done"},
                 "Pacific/Auckland", profile=profile)
    sched.create(Job(goal="gated", kind="daily",
                     daily_time="23:55", missed_policy="skip"))
    now[0] = ts(AKL, 2028, 12, 31, 23, 55)
    assert sched.run_due(now[0])[0]["status"] == "denied"
    profile.set_enabled("proactive_scheduled", True)
    now[0] = ts(AKL, 2029, 1, 1, 1, 30)
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["done"]
    assert ran == ["gated"]


def test_unattempted_skip_still_skips_across_year(tmp_path):
    """Guard: a genuinely missed (never attempted) skip job
    still skips exactly one occurrence over the year
    boundary and lands on the next day's time."""
    now = [ts(NYC, 2027, 12, 31, 12, 0)]
    ran = []
    sched = make(tmp_path, now,
                 lambda j: ran.append(j.goal) or
                 {"status": "done"}, "America/New_York")
    job = sched.create(Job(goal="skip me", kind="daily",
                           daily_time="23:59",
                           missed_policy="skip"))
    now[0] = ts(NYC, 2028, 1, 1, 0, 40)
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["skipped_missed"]
    assert ran == []
    nxt = sched.get(job.id).next_run
    assert datetime.fromtimestamp(nxt, NYC) == datetime(
        2028, 1, 1, 23, 59, tzinfo=NYC)


def test_run_once_catchup_labelled_missed_next_day_intact(
        tmp_path):
    now = [ts(AKL, 2028, 12, 30, 12, 0)]
    sched = make(tmp_path, now,
                 lambda j: {"status": "done"},
                 "Pacific/Auckland")
    job = sched.create(Job(goal="early", kind="daily",
                           daily_time="00:05",
                           missed_policy="run_once"))
    now[0] = ts(AKL, 2028, 12, 31, 23, 55)
    results = sched.run_due(now[0])
    assert results[0]["status"] == "done"
    assert results[0]["trigger"] == "missed"
    nxt = sched.get(job.id).next_run
    assert datetime.fromtimestamp(nxt, AKL) == datetime(
        2029, 1, 1, 0, 5, tzinfo=AKL)


# ------------------------------------------------------ battery

def _raw_backend():
    return lambda: {
        "user_input_age_s": 9999.0, "fullscreen": False,
        "mic_in_use": False, "camera_in_use": False,
        "notification_state": "accepts",
        "thermal_throttling": False, "thermal_celsius": 40.0}


def test_battery_failure_keeps_cpu_sample_win32():
    class Psutil:
        @staticmethod
        def sensors_battery():
            raise RuntimeError("battery probe gone")

        @staticmethod
        def cpu_percent(interval=None):
            return 4.0

    presence, _ = sample_presence(
        _raw_backend(), platform="win32", psutil_module=Psutil)
    assert presence.user_cpu_percent == 4.0
    assert presence.on_battery is None
    decision = background_decision(presence)
    assert decision.defer is True
    assert decision.reasons == ["power source unknown"]


def test_cpu_failure_keeps_battery_sample_win32():
    class Batt:
        power_plugged = False
        percent = 82

    class Psutil:
        @staticmethod
        def sensors_battery():
            return Batt()

        @staticmethod
        def cpu_percent(interval=None):
            raise RuntimeError("cpu probe gone")

    presence, _ = sample_presence(
        _raw_backend(), platform="win32", psutil_module=Psutil)
    assert presence.on_battery is True
    assert presence.battery_percent == 82.0
    assert presence.user_cpu_percent is None
    assert background_decision(presence).reasons == [
        "user CPU unknown"]


def test_battery_trend_discharging_charging_stable():
    # Discharging through the threshold.
    for pct, defer in ((88, False), (45, False), (30, False),
                       (29.9, True), (12, True)):
        d = background_decision(Presence(
            on_battery=True, plugged_in=False,
            battery_percent=pct))
        assert d.defer is defer, pct
    # Charging at a low level does not defer; unplugging at
    # the same level does.
    assert not background_decision(Presence(
        on_battery=False, plugged_in=True,
        battery_percent=12)).defer
    assert background_decision(Presence(
        on_battery=True, plugged_in=False,
        battery_percent=12)).defer
    # Stable at the threshold stays allowed, reason honest.
    d = background_decision(Presence(
        on_battery=True, plugged_in=False,
        battery_percent=29.9))
    assert d.reasons == ["battery 29.9% below 30%"]


def test_partial_power_signal_decides_corrupt_still_gates():
    # Only one of the complementary pair read: it decides.
    assert not background_decision(Presence(
        on_battery=None, plugged_in=True,
        battery_percent=None)).defer
    assert not background_decision(Presence(
        on_battery=False, plugged_in=None,
        battery_percent=None)).defer
    d = background_decision(Presence(
        on_battery=None, plugged_in=False,
        battery_percent=10))
    assert d.reasons == ["battery 10% below 30%"]
    d = background_decision(Presence(
        on_battery=True, plugged_in=None, battery_percent=10))
    assert d.reasons == ["battery 10% below 30%"]
    # Present-but-corrupt is not absent: still gates.
    d = background_decision(Presence(
        on_battery="junk", plugged_in=True,
        battery_percent=90))
    assert d.defer and "power source unknown" in d.reasons
    # Contradictory known pair keeps the deferring reading.
    assert background_decision(Presence(
        on_battery=True, plugged_in=True,
        battery_percent=10)).defer


def test_windows_battery_sentinels():
    """SYSTEM_POWER_STATUS 255 = unknown percent/AC; the
    reader must not fabricate a level (Windows simulated)."""
    import ctypes

    from friday.windows.real_backends import _battery

    def fake_ctypes(ac, percent):
        class Kernel32:
            @staticmethod
            def GetSystemPowerStatus(byref_status):
                status = byref_status._obj
                status.ACLineStatus = ac
                status.BatteryLifePercent = percent
                return 1

        class Windll:
            kernel32 = Kernel32()

        class Fake:
            Structure = ctypes.Structure
            c_ubyte = ctypes.c_ubyte
            c_ulong = ctypes.c_ulong
            windll = Windll()

            @staticmethod
            def byref(obj):
                return ctypes.byref(obj)

        return Fake

    assert _battery(fake_ctypes(1, 255)) == (None, False)
    assert _battery(fake_ctypes(0, 255)) == (None, True)
    assert _battery(fake_ctypes(255, 255)) == (None, True)
    assert _battery(fake_ctypes(0, 41)) == (41, True)
    assert _battery(fake_ctypes(1, 41)) == (41, False)
