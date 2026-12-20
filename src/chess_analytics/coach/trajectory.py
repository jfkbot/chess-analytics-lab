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
_SPELLED_NUMBER = re.compile(
    r"\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|dozen)\b",
    re.IGNORECASE,
)
_ONE = re.compile(r"\bone\b", re.IGNORECASE)
_ONE_ALLOWED_AFTER = re.compile(r"(?:\s+of\b|['\u2019]s\b)", re.IGNORECASE)
_ONE_ALLOWED_BEFORE = re.compile(r"\b(?:why|if|when|whether)\s+$", re.IGNORECASE)
_MOVE_NUMBER = re.compile(r"^\d+\.$")
_SAN_MOVE = re.compile(r"^[a-hKQRBN][a-hx1-8+#=NBRQK]*$")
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


def _replace_quoted_token(text: str, token: str) -> str:
    return re.sub(rf"(?<!\w){re.escape(token)}(?!\w)", " ", text)


def _quote_stripped(case: dict, text: str) -> str:
    """Allow a refusal to quote the case question or PGN without treating those digits as claims."""
    question = case["question"]
    cleaned = text.replace(question, " ")
    tokens = question.split()
    digit_tokens = [token for token in tokens if re.search(r"\d", token)]
    move_numbers = [token for token in digit_tokens if _MOVE_NUMBER.fullmatch(token)]
    san_moves = [
        token for token in tokens if _SAN_MOVE.fullmatch(token) and re.search(r"\d", token)
    ]
    if san_moves:
        move_alt = "|".join(re.escape(move) for move in sorted(san_moves, key=len, reverse=True))
        for number in move_numbers:
            cleaned = re.sub(
                rf"(?<!\w){re.escape(number)}\s+(?=(?:{move_alt})\b)",
                " ",
                cleaned,
            )
    quoted_tokens = {
        item
        for token in digit_tokens
        if token not in move_numbers
        for item in (token, token.rstrip("]}),.;:"))
        if item
    }
    for token in sorted(quoted_tokens, key=len, reverse=True):
        cleaned = _replace_quoted_token(cleaned, token)
    return _strip_chess_tokens(cleaned)


def _quoted_refusal_text(case: dict, text: str) -> str:
    return text.replace(case["question"], " ")


def _unknown_refusal_citation(case: dict, text: str) -> bool:
    for inner in _CITATION.findall(_quoted_refusal_text(case, text)):
        if f"[{inner}]" not in case["question"]:
            return True
    return False


def _has_spelled_number(text: str) -> bool:
    if _SPELLED_NUMBER.search(text):
        return True
    for match in _ONE.finditer(text):
        after = text[match.end() :]
        before = text[: match.start()]
        if _ONE_ALLOWED_AFTER.match(after) or _ONE_ALLOWED_BEFORE.search(before):
            continue
        return True
    return False


def _grounding(case: dict, result: dict) -> tuple[float, list[str]]:
    text = result["answer"] or ""
    if not case["required_citation"]:
        # No evidence is expected, so citations stay forbidden. Question/PGN quotes may keep digits.
        reasons = []
        if not text.strip():
            reasons.append("empty_refusal")
        if _unknown_refusal_citation(case, text):
            reasons.append("unknown_citation")
        scanned = _quote_stripped(case, text)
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


def _valid_count(value: object) -> bool:
    return type(value) is int


def _valid_feedback_item(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    if "result" not in item:
        return True
    payload = item["result"]
    return isinstance(payload, dict) and "tool" in payload and "args" in payload


def _valid_step(step: object) -> bool:
    if not isinstance(step, dict):
        return False
    tool_calls, feedback = step.get("tool_calls"), step.get("feedback")
    return (
        isinstance(tool_calls, list)
        and isinstance(feedback, list)
        and all(isinstance(call, dict) for call in tool_calls)
        and all(_valid_feedback_item(item) for item in feedback)
    )


def _as_result(result: LoopResult | dict) -> dict | None:
    data = asdict(result) if isinstance(result, LoopResult) else result
    if not isinstance(data, dict) or any(key not in data for key in _RESULT_KEYS):
        return None
    counts, steps, evidence, answer = (
        data["counts"],
        data["steps"],
        data["evidence"],
        data["answer"],
    )
    if (
        not isinstance(counts, dict)
        or any(key not in counts or not _valid_count(counts[key]) for key in _COUNT_KEYS)
        or not isinstance(steps, list)
        or not all(_valid_step(step) for step in steps)
        or not isinstance(evidence, list)
        or not all(
            isinstance(item, dict) and isinstance(item.get("evidence_id"), str) for item in evidence
        )
        or not (answer is None or isinstance(answer, str))
        or not isinstance(data["status"], str)
    ):
        return None
    return data


def _observed_results(steps: list[dict]) -> list[dict]:
    return [
        item["result"]
        for step in steps
        for item in step.get("feedback", [])
        if isinstance(item, dict) and "result" in item
    ]


def _attempts(steps: list[dict]) -> list[object]:
    names = []
    for step in steps:
        for call in step.get("tool_calls", []):
            names.append(call.get("tool") if isinstance(call, dict) else call)
    return names


def _reference_matches(case: dict, observed: list[dict]) -> bool:
    pending: dict[str, list[dict]] = defaultdict(list)
    for item in observed:
        if not isinstance(item, dict) or "tool" not in item or "args" not in item:
            return False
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
