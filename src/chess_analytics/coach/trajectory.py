"""Deterministic coach scoring. Each case pins its exact terminal status."""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import asdict

from chess_analytics.coach.cases_v2 import FROZEN_CASE_SET_SHA256, case_set_sha256
from chess_analytics.coach.judge import (
    EXACT_WEIGHT,
    EXPLANATION_WEIGHT,
    score_explanation_offline,
)
from chess_analytics.coach.loop import LoopResult
from chess_analytics.coach.schema_v2 import SCHEMA_VERSION, validate_case_set_v2, validate_case_v2

_FEN = re.compile(r"(?:[^/\s]+/){7}[^/\s]+(?: \S+){5}")
_UCI = re.compile(r"\b[a-h][1-8][a-h][1-8][qrbn]?\b")
_CITATION = re.compile(r"\[([^\[\]]+)\]")
_PGN_SPAN = re.compile(r"\b\d+\.\s+\S.*")
_EVAL_SPAN = re.compile(r"\[%eval [^\]]+\]")
_MOVE_NUMBER = re.compile(r"\d+\.")
_SPELLED_NUMBER = re.compile(
    r"\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|dozen)\b",
    re.IGNORECASE,
)
# "one" is a quantity only outside determiner/pronoun uses such as "one of the".
_SPELLED_ONE = re.compile(r"\bone\b(?!\s+of\b)(?!'s\b)", re.IGNORECASE)
_RESULT_KEYS = ("status", "answer", "steps", "evidence", "counts")
_COUNT_KEYS = ("turns", "tool_calls", "tool_errors", "recoveries")
_CITATION_ISSUES = {
    "empty_refusal",
    "unknown_citation",
    "missing_required_citation",
    "missing_or_unknown_evidence",
    "conflicting_evidence",
}


def _call_key(call: dict) -> str:
    # Preserve JSON types and array order even for unordered trajectories.
    return json.dumps([call["tool"], call["args"]], sort_keys=True, allow_nan=False)


def _strip_chess_tokens(text: str) -> str:
    return _UCI.sub(" ", _FEN.sub(" ", text))


def _replace_bounded(text: str, span: str) -> str:
    if not span:
        return text
    return re.sub(rf"(?<!\w){re.escape(span)}(?!\w)", " ", text)


def _prompt_quote_spans(question: str) -> list[str]:
    """Quoted PGN/eval spans and digit-bearing prompt tokens, longest first."""
    spans = [question]
    pgn = _PGN_SPAN.search(question)
    if pgn:
        parts = pgn.group(0).split()
        spans.extend(" ".join(parts[:n]) for n in range(2, len(parts) + 1))
    spans.extend(_EVAL_SPAN.findall(question))
    spans.extend(
        token
        for token in _EVAL_SPAN.sub(" ", question).split()
        if re.search(r"\d", token) and not _MOVE_NUMBER.fullmatch(token)
    )
    return sorted(set(spans), key=len, reverse=True)


def _quote_stripped(case: dict, text: str) -> str:
    """Allow a refusal to quote the case question or PGN without treating those digits as claims."""
    cleaned = text.replace(case["question"], " ")
    for span in _prompt_quote_spans(case["question"]):
        cleaned = _replace_bounded(cleaned, span)
    return _strip_chess_tokens(cleaned)


def _has_spelled_number(text: str) -> bool:
    return bool(_SPELLED_NUMBER.search(text) or _SPELLED_ONE.search(text))


def _grounding(case: dict, result: dict) -> tuple[float, list[str]]:
    text = result["answer"] or ""
    if not case["required_citation"]:
        # No evidence is expected, so citations stay forbidden. Question/PGN quotes may keep digits.
        reasons = []
        if not text.strip():
            reasons.append("empty_refusal")
        scanned = _quote_stripped(case, text)
        if _CITATION.search(scanned):
            reasons.append("unknown_citation")
        if re.search(r"\d", scanned) or _has_spelled_number(scanned):
            reasons.append("unsupported_number")
        explanation = 0.0 if any(item in _CITATION_ISSUES for item in reasons) else 1.0
        return explanation, reasons

    evidence = result["evidence"]
    try:
        heuristic = score_explanation_offline(_strip_chess_tokens(text), evidence)
    except ValueError:
        return 0.0, ["conflicting_evidence"]
    reasons = list(heuristic["reasons"])
    if any(f"[{item['evidence_id']}]" not in text for item in evidence):
        reasons.append("missing_required_citation")
    explanation = 0.0 if any(item in _CITATION_ISSUES for item in reasons) else 1.0
    return explanation, reasons


def _component(passed: bool, detail: str) -> dict:
    return {"passed": passed, "score": float(passed), "detail": "ok" if passed else detail}


def _failed_row(case: dict, reason: str) -> dict:
    return {
        "case_id": case["id"],
        "category": case["category"],
        "source": "offline_heuristic",
        "passed": False,
        "score": 0.0,
        "exact_score": 0.0,
        "explanation_score": 0.0,
        "components": {},
        "reasons": [reason],
        "counts": {},
        "status": None,
    }


def _json_call(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    if not isinstance(item.get("tool"), str) or not isinstance(item.get("args"), dict):
        return False
    try:
        _call_key(item)
    except (TypeError, ValueError):
        return False
    return True


def _valid_step(step: object) -> bool:
    if not isinstance(step, dict):
        return False
    feedback = step.get("feedback", [])
    calls = step.get("tool_calls", [])
    if not isinstance(feedback, list) or not isinstance(calls, list):
        return False
    if any(not isinstance(call, dict) for call in calls):
        return False
    for item in feedback:
        if not isinstance(item, dict):
            return False
        if "result" in item and not _json_call(item["result"]):
            return False
    return True


def _as_result(result: LoopResult | dict) -> dict | None:
    data = asdict(result) if isinstance(result, LoopResult) else result
    if not isinstance(data, dict) or any(key not in data for key in _RESULT_KEYS):
        return None
    counts, steps, evidence = data["counts"], data["steps"], data["evidence"]
    answer, status = data["answer"], data["status"]
    if (
        not isinstance(status, str)
        or not (answer is None or isinstance(answer, str))
        or not isinstance(counts, dict)
        or any(key not in counts or type(counts[key]) is not int for key in _COUNT_KEYS)
        or not isinstance(steps, list)
        or not all(_valid_step(step) for step in steps)
        or not isinstance(evidence, list)
        or any(
            not isinstance(item, dict) or not isinstance(item.get("evidence_id"), str)
            for item in evidence
        )
    ):
        return None
    return data


def _observed_results(steps: list[dict]) -> list[dict]:
    return [
        item["result"] for step in steps for item in step.get("feedback", []) if "result" in item
    ]


def _attempts(steps: list[dict]) -> list[object]:
    return [call.get("tool") for step in steps for call in step.get("tool_calls", [])]


def _reference_matches(case: dict, observed: list[dict]) -> bool:
    pending: dict[str, list[dict]] = defaultdict(list)
    for item in observed:
        pending[_call_key(item)].append(item)
    for call in case["expected_calls"]:
        matches = pending[_call_key(call)]
        if not matches or matches.pop(0).get("values") != call["values"]:
            return False
    return True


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
        return _failed_row(case, "missing_result")
    data = _as_result(result)
    if data is None:
        return _failed_row(case, "malformed_result")
    status, counts = data["status"], data["counts"]
    steps = data["steps"]
    expected = [_call_key(call) for call in case["expected_calls"]]
    observed_results = _observed_results(steps)
    observed = [_call_key(item) for item in observed_results]
    if case["match_mode"] == "set":
        matches = Counter(expected) == Counter(observed)
    else:
        matches = expected == observed

    # A mixed final/tool turn and calls beyond a batch cap can lack feedback.
    attempts = _attempts(steps)
    allowed = {call["tool"] for call in case["expected_calls"]}
    forbidden = set(case.get("forbidden_tools", []))
    safe = all(
        isinstance(name, str) and name in allowed and name not in forbidden for name in attempts
    )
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
        "reference": _component(_reference_matches(case, observed_results), "reference_mismatch"),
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


def score_case_set(
    cases: list[dict],
    results_by_id: Mapping[str, LoopResult | dict],
    *,
    require_frozen: bool = True,
) -> dict:
    """Keep missing cases in all denominators. Count safety violations by case."""
    validate_case_set_v2({"schema_version": SCHEMA_VERSION, "cases": cases})
    digest = case_set_sha256(cases)
    if require_frozen and digest != FROZEN_CASE_SET_SHA256:
        raise ValueError("coach case_set_sha256 mismatch")
    rows = [_score_case(case, results_by_id.get(case["id"])) for case in cases]
    totals = Counter(row["category"] for row in rows)
    passed = Counter(row["category"] for row in rows if row["passed"])
    return {
        "schema_version": "coach_scores.v2",
        "case_set_sha256": digest,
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
