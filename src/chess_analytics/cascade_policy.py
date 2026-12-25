"""Deterministic checks precede confidence. Routing never reads reference answers."""

import math
from collections.abc import Iterator, Sequence
from typing import Literal, TypedDict

from chess_analytics.analyst.core import MAX_STEPS, STATUSES

PLAN_FIELDS = {"status", "interpretation", "actions"}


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


def _grounded(answer: dict, trace: list[dict], actions: list[dict]) -> bool:
    ids = answer.get("evidence_ids")
    result = answer.get("result")
    if (
        len(trace) != len(actions)
        or not isinstance(ids, list)
        or not all(isinstance(key, str) and key.strip() for key in ids)
        or ids != [step.get("evidence_id") for step in trace]
        or any(
            not step.get("result")
            or step.get("tool") != action["tool"]
            or step.get("args") != action["args"]
            for step, action in zip(trace, actions, strict=True)
        )
        or not isinstance(result, dict)
        or result != trace[-1].get("result")
        or answer.get("grounded") is False
        or result.get("grounded") is False
        or result.get("denominator") == 0
    ):
        return False
    # A zero numerator is meaningful. An undefined rate or difference is not.
    return not any(
        value is None
        for key, value in result.items()
        if key in {"value", "score_rate", "error_proxy_rate", "evaluation_coverage"}
        or key.endswith("_difference_first_minus_second")
    )


def deterministic_reason(
    plan: dict, expected_status: str, answer: dict | None, *, error: Exception | None = None
) -> str | None:
    """Distinguish malformed plans from checked tools rejecting a well-formed call."""
    if not isinstance(plan, dict) or not _valid_structure(plan):
        return "plan_validation_failure"
    if error is not None:
        return "tool_failure"
    answer = answer or {}
    trace = answer.get("evidence") or []
    if _failed(answer.get("result")) or any(_failed(step.get("result")) for step in trace):
        return "tool_failure"
    if plan["status"] == "answered" and not _grounded(answer, trace, plan["actions"]):
        return "insufficient_evidence"
    if expected_status != "answered" or plan["status"] != "answered":
        return "boundary"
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
