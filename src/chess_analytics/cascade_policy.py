"""Deterministic checks precede confidence. Routing never reads reference answers."""

import math
from collections.abc import Iterator, Sequence
from typing import Literal, TypedDict

from chess_analytics.analyst.core import MAX_STEPS, STATUSES, _evidence_id

PLAN_FIELDS = {"status", "interpretation", "actions"}
REFUSALS = ("needs_clarification", "unsupported")
DIFFERENCE_SUFFIX = "_difference_first_minus_second"
COMPARISON_COHORTS = {
    "score_rate": "families",
    "win_rate": "families",
    "error_proxy_rate": "buckets",
    "evaluation_coverage": "buckets",
}


class Assessment(TypedDict):
    case_id: str
    confidence: object
    deterministic_reason: str | None


class Route(TypedDict):
    case_id: str
    tier: Literal["tier1", "tier2"]
    reason: str | None


def _valid_structure(plan: dict) -> bool:
    status = plan.get("status")
    actions = plan.get("actions")
    return (
        set(plan) == PLAN_FIELDS
        and isinstance(status, str)
        and status in STATUSES
        and plan["interpretation"] == "descriptive_observed_prefix"
        and isinstance(actions, list)
        and len(actions) <= MAX_STEPS
        and bool(actions) == (status == "answered")
        and all(
            isinstance(step, dict)
            and set(step) == {"tool", "args"}
            and isinstance(step["tool"], str)
            and isinstance(step["args"], dict)
            for step in actions
        )
    )


def _failed(result: object) -> bool:
    return isinstance(result, dict) and (
        bool(result.get("error"))
        or result.get("ok") is False
        or result.get("success") is False
        or result.get("status") in ("failed", "error")
    )


def _count(value: object) -> int:
    return value if type(value) is int and value >= 0 else -1


def _valid_rate(result: dict, key: str, total: int) -> bool:
    if key not in result:
        return False
    value = result[key]
    if total == 0:
        return value is None
    return type(value) in (int, float) and 0 <= value <= 1


def _valid_ratio(result: dict, total: int) -> bool:
    return 0 <= _count(result.get("numerator")) <= total and _valid_rate(result, "value", total)


def _valid_difference(result: dict, key: str) -> bool:
    rate = key.removesuffix(DIFFERENCE_SUFFIX)
    cohort_key = COMPARISON_COHORTS.get(rate)
    if cohort_key is None:
        return False
    cohorts = result.get(cohort_key)
    if not isinstance(cohorts, list) or len(cohorts) != 2:
        return False
    if not all(_grounded_result(cohort) and rate in cohort for cohort in cohorts):
        return False
    difference = result[key]
    if any(cohort[rate] is None for cohort in cohorts):
        return difference is None
    return type(difference) in (int, float) and -1 <= difference <= 1


def _grounded_result(result: object) -> bool:
    if not isinstance(result, dict) or not result or result.get("grounded") is False:
        return False
    if {"eligible_player_games", "score_rate", "win_rate"} & result.keys():
        total = _count(result.get("eligible_player_games"))
        counts = [_count(result.get(key)) for key in ("wins", "draws", "losses")]
        return (
            min(counts) >= 0
            and sum(counts) == total
            and _valid_rate(result, "score_rate", total)
            and ("win_rate" not in result or _valid_rate(result, "win_rate", total))
        )
    if {"eligible_moves", "evaluation_coverage", "error_proxy_rate"} & result.keys():
        eligible = _count(result.get("eligible_moves"))
        evaluable = _count(result.get("evaluable_moves"))
        return (
            0 <= _count(result.get("proxy_errors")) <= evaluable <= eligible
            and (eligible == 0 or evaluable > 0)
            and 0 <= _count(result.get("mate_transition_moves", 0)) <= eligible
            and _valid_rate(result, "evaluation_coverage", eligible)
            and _valid_rate(result, "error_proxy_rate", evaluable)
        )
    if {"denominator", "numerator", "value"} & result.keys():
        total = _count(result.get("denominator"))
        if "rows" in result:
            rows = result["rows"]
            return (
                total >= 0
                and isinstance(rows, list)
                and bool(rows) == bool(total)
                and all(isinstance(row, dict) and _valid_ratio(row, total) for row in rows)
            )
        return _valid_ratio(result, total)
    return all(_valid_difference(result, key) for key in result if key.endswith(DIFFERENCE_SUFFIX))


def _grounded(answer: dict, trace: list, actions: list[dict]) -> bool:
    ids = answer.get("evidence_ids")
    result = answer.get("result")
    dataset_id = answer.get("dataset_id")
    if (
        not trace
        or len(trace) != len(actions)
        or not isinstance(dataset_id, str)
        or not dataset_id.strip()
        or not isinstance(ids, list)
        or len(ids) != len(trace)
        or not all(isinstance(key, str) and key.strip() for key in ids)
        or not isinstance(result, dict)
        or answer.get("grounded") is False
        or result.get("grounded") is False
    ):
        return False
    for step, action, identifier in zip(trace, actions, ids, strict=True):
        if (
            not isinstance(step, dict)
            or step.get("tool") != action["tool"]
            or step.get("args") != action["args"]
            or step.get("evidence_id") != identifier
        ):
            return False
        observed = step.get("result")
        if (
            not isinstance(observed, dict)
            or not _grounded_result(observed)
            or _evidence_id(dataset_id, action["tool"], action["args"], observed) != identifier
        ):
            return False
    return result == trace[-1]["result"]


def deterministic_reason(
    plan: dict, answer: dict | None, *, error: Exception | None = None
) -> str | None:
    """Distinguish malformed plans from checked tools rejecting a well-formed call."""
    if not isinstance(plan, dict) or not _valid_structure(plan):
        return "plan_validation_failure"
    if error is not None:
        return "tool_failure"
    answer = answer or {}
    trace = answer.get("evidence")
    if _failed(answer.get("result")) or (
        isinstance(trace, list)
        and any(isinstance(step, dict) and _failed(step.get("result")) for step in trace)
    ):
        return "tool_failure"
    if plan["status"] in REFUSALS or answer.get("status") in REFUSALS:
        return "tier1_refusal"
    if (
        answer.get("status") != "answered"
        or not isinstance(trace, list)
        or not _grounded(answer, trace, plan["actions"])
    ):
        return "insufficient_evidence"
    return None


def _route(case: Assessment, threshold: float) -> Route:
    reason = case["deterministic_reason"]
    if reason is None:
        confidence = case.get("confidence")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, int | float)
            or not 0 <= confidence <= 1
        ):
            reason = "invalid_confidence"
        elif confidence < threshold:
            reason = "low_confidence"
    return {
        "case_id": case["case_id"],
        "tier": "tier2" if reason else "tier1",
        "reason": reason,
    }


def sweep(
    cases: Sequence[Assessment], thresholds: Sequence[float]
) -> Iterator[tuple[float, list[Route]]]:
    """Preserve caller order. A threshold above one requests the all-frontier baseline."""
    for threshold in thresholds:
        if isinstance(threshold, bool) or not math.isfinite(threshold) or threshold < 0:
            raise ValueError("threshold must be finite and nonnegative")
        yield threshold, [_route(case, threshold) for case in cases]
