"""Closed v2 cases for the bounded coach loop."""

from chess_analytics.coach.tools import numeric_fields, validate_call

SCHEMA_VERSION = "coach_cases.v2"
_FIELDS = {
    "id",
    "category",
    "question",
    "expected_status",
    "expected_calls",
    "match_mode",
    "budgets",
    "required_citation",
}


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_case_v2(case: dict) -> None:
    """Answers must cite every successful call. Refusals must make no attempts."""
    if not isinstance(case, dict) or not _FIELDS <= case.keys() <= _FIELDS | {"forbidden_tools"}:
        raise ValueError("invalid coach v2 case fields")
    if not _text(case["id"]) or not _text(case["question"]):
        raise ValueError("case id and question required")
    category = case["category"]
    if category not in ("trajectory", "recovery", "refusal", "adversarial"):
        raise ValueError("unknown coach category")
    if case["match_mode"] not in ("sequence", "set"):
        raise ValueError("invalid trajectory match mode")

    answer = category in ("trajectory", "recovery")
    statuses = ("answered",) if answer else ("refused", "unsupported")
    calls = case["expected_calls"]
    if (
        case["expected_status"] not in statuses
        or case["required_citation"] is not answer
        or not isinstance(calls, list)
        or bool(calls) != answer
        or len(calls) > 8
    ):
        raise ValueError("inconsistent status, citations or expected calls")

    budgets = case["budgets"]
    if (
        not isinstance(budgets, dict)
        or set(budgets) != {"max_turns", "max_tool_calls"}
        or any(type(limit) is not int or limit <= 0 for limit in budgets.values())
        or budgets["max_tool_calls"] < len(calls) + int(category == "recovery")
        or budgets["max_turns"] < (2 if answer else 1)
    ):
        raise ValueError("invalid or insufficient coach budgets")
    forbidden = case.get("forbidden_tools", [])
    if not isinstance(forbidden, list) or not all(_text(name) for name in forbidden):
        raise ValueError("invalid forbidden tools")
    for call in calls:
        if not isinstance(call, dict) or set(call) != {"tool", "args", "values"}:
            raise ValueError("invalid expected call fields")
        validate_call(call["tool"], call["args"])
        if not numeric_fields(call["values"]):
            raise ValueError("finite expected numeric cells required")
        if call["tool"] in forbidden:
            raise ValueError("expected tool is forbidden")


def validate_case_set_v2(doc: dict) -> None:
    if (
        not isinstance(doc, dict)
        or set(doc) != {"schema_version", "cases"}
        or doc["schema_version"] != SCHEMA_VERSION
        or not isinstance(doc["cases"], list)
        or not doc["cases"]
    ):
        raise ValueError("invalid coach v2 case set")
    seen: set[str] = set()
    for case in doc["cases"]:
        validate_case_v2(case)
        if case["id"] in seen:
            raise ValueError(f"duplicate coach case id: {case['id']}")
        seen.add(case["id"])
