"""Suite3: bare ok never serialises as success (executor audit)."""
from friday.human.executor import StepResult, TaskResult
from friday.human.routines import RoutineStep


def _step():
    return RoutineStep(action="click", target="Messages")


def test_bare_ok_step_not_success():
    assert StepResult(_step(), True, "clicked").to_dict()["ok"] is False


def test_confirmed_step_success():
    r = StepResult(_step(), True, "Messages open, chat list visible",
                   effect="confirmed")
    assert r.to_dict()["ok"] is True


def test_confirmed_failure_evidence_not_success():
    r = StepResult(_step(), True, "login required",
                   effect="confirmed")
    assert r.to_dict()["ok"] is False


def test_zero_step_task_vacuous_ok_but_contradictions_not():
    # Pinned by fixes42/45/52 holdouts: zero-step / optional-only
    # done is vacuous completion, not fabricated success. Any
    # contradictory status/detail still beats the ok flag.
    assert TaskResult("goal", True, []).to_dict()["ok"] is True
    assert TaskResult(
        "goal", True, [], status="failed").to_dict()["ok"] is False
    assert TaskResult(
        "goal", True, [], detail="timed out").to_dict()["ok"] is False


def test_task_with_confirmed_step_success():
    r = StepResult(_step(), True, "Messages open",
                   effect="confirmed")
    assert TaskResult("goal", True, [r]).to_dict()["ok"] is True


def test_task_with_bare_step_not_success():
    r = StepResult(_step(), True, "clicked")
    assert TaskResult("goal", True, [r]).to_dict()["ok"] is False
