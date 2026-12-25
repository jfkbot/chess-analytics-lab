import math

import pytest

from chess_analytics.cascade_policy import deterministic_reason, sweep

STEP = {"tool": "query_metric", "args": {"metric_id": "game_draw_rate", "filters": {}}}
PLAN = {"status": "answered", "interpretation": "descriptive_observed_prefix", "actions": [STEP]}


def _answer(**changes):
    result = {"numerator": 0, "denominator": 100, "value": 0.0}
    return {
        "status": "answered",
        "result": result,
        "evidence_ids": ["ev_1"],
        "evidence": [{**STEP, "result": result, "evidence_id": "ev_1"}],
        **changes,
    }


def _assert_forced(reason, *, plan=PLAN, expected="answered", answer=None, error=None):
    observed = deterministic_reason(plan, expected, answer, error=error)
    case = {"case_id": "one", "confidence": 1.0, "deterministic_reason": observed}
    for _, routes in sweep([case], [0.0, 1.0, 1.1]):
        assert routes == [{"case_id": "one", "tier": "tier2", "reason": reason}]


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "invented"},
        {"actions": []},
        {"actions": "query_metric"},
        {"actions": [STEP] * 5},
        {"actions": [{"tool": "query_metric"}]},
        {"actions": [{**STEP, "args": "not an object"}]},
        {"status": "unsupported"},
        {"confidence": 1.0},
    ],
)
def test_invalid_plan_precedes_confidence(changes):
    _assert_forced(
        "plan_validation_failure", plan={**PLAN, **changes}, error=ValueError("bad plan")
    )


@pytest.mark.parametrize("error", [TimeoutError(), RuntimeError(), ValueError("invalid filter")])
def test_tool_exception_on_a_structurally_valid_call(error):
    _assert_forced("tool_failure", error=error)


@pytest.mark.parametrize("failure", [{"ok": False}, {"error": "timeout"}, {"status": "failed"}])
def test_tool_failure_in_final_or_earlier_result(failure):
    _assert_forced("tool_failure", answer=_answer(result=failure))
    answer = _answer()
    answer["evidence"].insert(0, {**STEP, "result": failure, "evidence_id": "ev_0"})
    answer["evidence_ids"].insert(0, "ev_0")
    _assert_forced("tool_failure", plan={**PLAN, "actions": [STEP, STEP]}, answer=answer)


@pytest.mark.parametrize(
    "changes",
    [
        {"evidence_ids": []},
        {"evidence_ids": [""]},
        {"evidence_ids": ["different"]},
        {"evidence": []},
        {"result": None},
        {"result": {"value": 42}},
        {"grounded": False},
    ],
)
def test_insufficient_or_unlinked_evidence(changes):
    _assert_forced("insufficient_evidence", answer=_answer(**changes))


def test_missing_ids_and_undefined_rates_escalate_but_zero_is_grounded():
    answer = _answer()
    assert deterministic_reason(PLAN, "answered", answer) is None
    del answer["evidence_ids"]
    _assert_forced("insufficient_evidence", answer=answer)
    empty = _answer()
    empty["result"].update(value=None, denominator=0)
    _assert_forced("insufficient_evidence", answer=empty)


@pytest.mark.parametrize("status", ["unsupported", "needs_clarification"])
def test_either_boundary_status_forces_escalation(status):
    _assert_forced("boundary", expected=status, answer=_answer())
    _assert_forced("boundary", plan={**PLAN, "status": status, "actions": []})


@pytest.mark.parametrize("confidence", [None, True, "1", -0.01, 1.1, math.nan, math.inf, -math.inf])
def test_invalid_confidence_escalates_even_at_zero(confidence):
    case = {"case_id": "test", "deterministic_reason": None}
    cases = [case, {**case, "case_id": "other", "confidence": confidence}]
    _, routes = next(sweep(cases, [0.0]))
    assert all(row["tier"] == "tier2" and row["reason"] == "invalid_confidence" for row in routes)


def test_sweep_preserves_order_and_uses_strict_comparison():
    case = {"case_id": "one", "confidence": 0.7, "deterministic_reason": None}
    thresholds = [0.71, 0.7, 0.0, 0.71]
    points = list(sweep([case], thresholds))
    assert [t for t, _ in points] == thresholds
    assert [r[0]["reason"] for _, r in points] == ["low_confidence", None, None, "low_confidence"]
    assert [r[0]["tier"] for _, r in points] == ["tier2", "tier1", "tier1", "tier2"]


@pytest.mark.parametrize("threshold", [math.nan, math.inf, -1.0, True])
def test_invalid_threshold_rejected(threshold):
    with pytest.raises(ValueError, match="threshold"):
        list(sweep([], [threshold]))
