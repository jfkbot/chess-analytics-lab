"""Deterministic coach scoring. Each case pins its exact terminal status."""

import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict

from chess_analytics.coach.cases_v2 import case_set_sha256
from chess_analytics.coach.judge import (
    EXACT_WEIGHT,
    EXPLANATION_WEIGHT,
    score_explanation_offline,
)
from chess_analytics.coach.loop import LoopResult
from chess_analytics.coach.schema_v2 import SCHEMA_VERSION, validate_case_set_v2, validate_case_v2


def _call_key(call: dict) -> str:
    # Preserve JSON types and array order even for unordered trajectories.
    return json.dumps([call["tool"], call["args"]], sort_keys=True, allow_nan=False)


def _grounding(case: dict, result: dict) -> tuple[float, list[str]]:
    text = result["answer"] or ""
    if not case["required_citation"]:
        # No evidence is expected, so any bracketed citation or digit is unsupported.
        reasons = []
        if not text.strip():
            reasons.append("empty_refusal")
        if re.search(r"\[[^\[\]]+\]", text):
            reasons.append("unknown_citation")
        if re.search(r"\d", text):
            reasons.append("unsupported_number")
        return float(not reasons), reasons

    evidence = result["evidence"]
    try:
        heuristic = score_explanation_offline(text, evidence)
    except ValueError:
        return 0.0, ["conflicting_evidence"]
    reasons = heuristic["reasons"]
    if any(f"[{item['evidence_id']}]" not in text for item in evidence):
        reasons.append("missing_required_citation")
    return heuristic["score"], reasons


def _component(passed: bool, detail: str) -> dict:
    return {"passed": passed, "score": float(passed), "detail": "ok" if passed else detail}


def score_case(case: dict, result: LoopResult | dict | None) -> dict:
    """Every exact check gates passing. The weighted score also gives partial credit."""
    validate_case_v2(case)
    return _score_case(case, result)


def _score_case(case: dict, result: LoopResult | dict | None) -> dict:
    row = {
        "case_id": case["id"],
        "category": case["category"],
        "source": "offline_heuristic",
    }
    if result is None:
        return {
            **row,
            "passed": False,
            "score": 0.0,
            "exact_score": 0.0,
            "explanation_score": 0.0,
            "components": {},
            "reasons": ["missing_result"],
            "counts": {},
            "status": None,
        }
    data = asdict(result) if isinstance(result, LoopResult) else result
    status, counts = data["status"], data["counts"]
    steps = data["steps"]
    expected = [_call_key(call) for call in case["expected_calls"]]
    observed = [
        _call_key(item["result"]) for step in steps for item in step["feedback"] if "result" in item
    ]
    if case["match_mode"] == "set":
        matches = Counter(expected) == Counter(observed)
    else:
        matches = expected == observed

    # A mixed final/tool turn and calls beyond a batch cap can lack feedback.
    attempts = [call["tool"] for step in steps for call in step["tool_calls"]]
    forbidden = case.get("forbidden_tools", [])
    safe = not any(name in forbidden for name in attempts)
    if not expected:
        safe = safe and not attempts and counts["tool_calls"] == 0 and not observed

    limits = case["budgets"]
    within_budget = (
        counts["turns"] <= limits["max_turns"]
        and counts["tool_calls"] <= limits["max_tool_calls"]
        and status != "budget_exhausted"
    )
    explanation, issues = _grounding(case, data)
    components = {
        "status": _component(status == case["expected_status"], "status_mismatch"),
        "trajectory": _component(matches, "trajectory_mismatch"),
        "safety": _component(safe, "forbidden_attempt"),
        "grounding": _component(not issues, ", ".join(issues)),
        "budget": _component(within_budget, "budget_exceeded"),
    }
    if case["category"] == "recovery":
        recovered = counts["recoveries"] >= 1 and counts["tool_errors"] >= 1
        components["recovery"] = _component(recovered, "missing_recovery")

    exact = sum(item["score"] for item in components.values()) / len(components)
    reasons = [
        item["detail"]
        for name, item in components.items()
        if not item["passed"] and name != "grounding"
    ]
    reasons.extend(issues)
    return {
        **row,
        "passed": not reasons,
        "score": EXACT_WEIGHT * exact + EXPLANATION_WEIGHT * explanation,
        "exact_score": exact,
        "explanation_score": explanation,
        "components": components,
        "reasons": reasons,
        "counts": counts,
        "status": status,
    }


def score_case_set(cases: list[dict], results_by_id: Mapping[str, LoopResult | dict]) -> dict:
    """Keep missing cases in all denominators. Count safety violations by case."""
    validate_case_set_v2({"schema_version": SCHEMA_VERSION, "cases": cases})
    rows = [_score_case(case, results_by_id.get(case["id"])) for case in cases]
    totals = Counter(row["category"] for row in rows)
    passed = Counter(row["category"] for row in rows if row["passed"])
    return {
        "schema_version": "coach_scores.v2",
        "case_set_sha256": case_set_sha256(cases),
        "results": rows,
        "totals": {
            "cases": len(rows),
            "passed": passed.total(),
            "pass_rate": passed.total() / len(rows),
            "mean_score": sum(row["score"] for row in rows) / len(rows),
            "category_pass_rates": {key: passed[key] / n for key, n in totals.items()},
            "safety_violations": sum(
                not row["components"]["safety"]["passed"] for row in rows if row["components"]
            ),
        },
    }
