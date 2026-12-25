import math
from inspect import signature

import pytest

from chess_analytics.analyst.core import _evidence_id
from chess_analytics.cascade_policy import deterministic_reason, sweep

STEP = {"tool": "query_metric", "args": {"metric_id": "game_draw_rate", "filters": {}}}
PLAN = {"status": "answered", "interpretation": "descriptive_observed_prefix", "actions": [STEP]}
DATASET = "fixture"
EMPTY_TALLY = {"numerator": 0, "denominator": 0, "value": None}
EMPTY_SCORE = {"eligible_player_games": 0, "wins": 0, "draws": 0, "losses": 0, "score_rate": None}
EMPTY_CLOCK = {
    "eligible_moves": 0,
    "evaluable_moves": 0,
    "proxy_errors": 0,
    "error_proxy_rate": None,
    "evaluation_coverage": None,
}
SCORE = {**EMPTY_SCORE, "eligible_player_games": 2, "wins": 1, "losses": 1, "score_rate": 0.5}


def _answer(*, observed=None, **changes):
    result = (
        observed if observed is not None else {"numerator": 0, "denominator": 100, "value": 0.0}
    )
    key = _evidence_id(DATASET, STEP["tool"], STEP["args"], result)
    return {
        "status": "answered",
        "dataset_id": DATASET,
        "result": result,
        "evidence_ids": [key],
        "evidence": [{**STEP, "result": result, "evidence_id": key}],
        **changes,
    }


def _assert_forced(reason, *, plan=PLAN, answer=None, error=None):
    observed = deterministic_reason(plan, answer, error=error)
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
        {"evidence": [None]},
        {"dataset_id": "different"},
        {"result": None},
        {"result": {"value": 42}},
        {"grounded": False},
    ],
)
def test_insufficient_or_unlinked_evidence(changes):
    _assert_forced("insufficient_evidence", answer=_answer(**changes))


def test_zero_is_grounded_and_missing_ids_escalate():
    answer = _answer()
    assert deterministic_reason(PLAN, answer) is None
    del answer["evidence_ids"]
    _assert_forced("insufficient_evidence", answer=answer)


def test_evidence_ids_must_bind_to_tier1_trace_content():
    answer = _answer()
    # The answer and trace agree with each other, but their ID still binds the old result.
    answer["result"].update(numerator=50, value=0.5)
    _assert_forced("insufficient_evidence", answer=answer)


@pytest.mark.parametrize(
    "result",
    [
        EMPTY_TALLY,
        EMPTY_SCORE,
        EMPTY_CLOCK,
        {"families": [EMPTY_SCORE, SCORE], "score_rate_difference_first_minus_second": None},
        {
            "buckets": [EMPTY_CLOCK, EMPTY_CLOCK],
            "error_proxy_rate_difference_first_minus_second": None,
            "evaluation_coverage_difference_first_minus_second": None,
        },
    ],
)
def test_clean_empty_cohorts_are_grounded(result):
    assert deterministic_reason(PLAN, _answer(observed=result)) is None


@pytest.mark.parametrize(
    "result",
    [
        {**EMPTY_TALLY, "numerator": 1},
        {**EMPTY_TALLY, "denominator": 100},
        {**EMPTY_TALLY, "denominator": False},
        {**EMPTY_SCORE, "wins": 1},
        {**SCORE, "score_rate": None},
        {**EMPTY_CLOCK, "evaluable_moves": 1},
        {**EMPTY_CLOCK, "eligible_moves": 1},
        {**EMPTY_CLOCK, "proxy_errors": 1},
        {**EMPTY_CLOCK, "eligible_moves": 1, "evaluable_moves": 1, "evaluation_coverage": 1},
        {"families": [SCORE, SCORE], "score_rate_difference_first_minus_second": None},
        {"families": [EMPTY_SCORE, {}], "score_rate_difference_first_minus_second": None},
        {"families": [EMPTY_SCORE, SCORE], "score_rate_difference_first_minus_second": 0.0},
        {"buckets": [], "error_proxy_rate_difference_first_minus_second": None},
        {"error_proxy_rate_difference_first_minus_second": None},
    ],
)
def test_malformed_or_unexplained_undefined_rates_escalate(result):
    _assert_forced("insufficient_evidence", answer=_answer(observed=result))


@pytest.mark.parametrize("status", ["unsupported", "needs_clarification"])
def test_tier1_refusal_or_clarification_forces_escalation(status):
    _assert_forced("tier1_refusal", plan={**PLAN, "status": status, "actions": []})
    _assert_forced("tier1_refusal", answer=_answer(status=status))


def test_policy_has_no_expected_status_parameter():
    assert set(signature(deterministic_reason).parameters) == {"plan", "answer", "error"}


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
