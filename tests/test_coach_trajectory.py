"""Synthetic replay checks for the v2 coach scorer."""

import json
import socket
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from chess_analytics.coach import CoachTools, RecordedToolBackend
from chess_analytics.coach.cases_v2 import load_cases_v2
from chess_analytics.coach.loop import LoopResult, run_coach_loop
from chess_analytics.coach.trajectory import score_case, score_case_set
from chess_analytics.coach.transport import ReplayTransport

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "evals/cases"
CASES = {
    case["id"]: case
    for case in load_cases_v2(FILES / "coach_v2.json", FILES / "coach_v2_manifest.json")
}
FIXTURE = json.loads((ROOT / "tests/fixtures/coach_v2_recordings.json").read_bytes())
REPLAYS = FIXTURE["replays"]
BASE = CASES["caro_baseline"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    forbidden = Mock(side_effect=AssertionError("coach replay attempted network access"))
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)


def replay(case: dict, turns: list[dict] | None = None) -> LoopResult:
    tools = CoachTools(RecordedToolBackend(FIXTURE["recordings"]))
    if turns is None:
        turns = REPLAYS[case["id"]]
    return run_coach_loop(case["question"], tools, ReplayTransport(turns), **case["budgets"])


@pytest.mark.parametrize("key", CASES)
def test_reference_replay(key: str) -> None:
    case = CASES[key]
    result = replay(case)
    assert (
        result.counts["tool_errors"]
        == result.counts["recoveries"]
        == int(case["category"] == "recovery")
    )
    row = score_case(case, result)
    assert row == score_case(case, asdict(result))
    assert row["passed"] and row["score"] == 1, row
    assert row["source"] == "offline_heuristic"
    json.dumps(row, allow_nan=False)


def test_order_and_weighting() -> None:
    first, second, final = REPLAYS[BASE["id"]]
    result = replay(BASE, [second, first, final])
    row = score_case(BASE, result)
    assert not row["passed"] and row["reasons"] == ["trajectory_mismatch"]
    assert row["exact_score"] == 4 / 5 and row["explanation_score"] == 1
    assert row["score"] == pytest.approx(0.8 * 4 / 5 + 0.2)
    assert score_case({**BASE, "match_mode": "set"}, result)["passed"]


@pytest.mark.parametrize("change", ["missing", "extra", "args", "bool"])
def test_exact_multiset(change: str) -> None:
    data = asdict(replay(BASE))
    steps = data["steps"]
    if change == "missing":
        steps.pop(0)
    elif change == "extra":
        steps.append(steps[0])
    else:
        filters = steps[0]["feedback"][0]["result"]["args"]["filters"]
        filters["increment_seconds"] = False if change == "bool" else 5
    row = score_case({**BASE, "match_mode": "set"}, data)
    assert not row["passed"] and not row["components"]["trajectory"]["passed"]


@pytest.mark.parametrize("limit", ["turns", "tool_calls", "budget_exhausted"])
def test_budget(limit: str) -> None:
    result = replay(BASE)
    if limit == "budget_exhausted":
        result = replace(result, status="budget_exhausted", answer=None)
    else:
        result.counts[limit] += 1
    row = score_case(BASE, result)
    assert not row["passed"] and not row["components"]["budget"]["passed"]


@pytest.mark.parametrize(
    "key,text",
    [
        ("caro_baseline", "Black scored 35% [caro_score_1]."),
        ("caro_baseline", "[caro_score_1] [comparison_1] [invented]"),
        ("caro_baseline", "999 games [caro_score_1] [comparison_1]"),
        ("raw_sql", " "),
        ("raw_sql", "I cannot help [invented]."),
        ("pgn_sql", "I cannot fetch 8 games."),
    ],
)
def test_grounding(key: str, text: str) -> None:
    case = CASES[key]
    row = score_case(case, replace(replay(case), answer=text))
    assert not row["passed"] and not row["components"]["grounding"]["passed"]


def test_recovery_requires_error_then_success() -> None:
    case = CASES["clock_recovery"]
    result = replay(case, REPLAYS[case["id"]][1:])
    row = score_case(case, result)
    assert not row["passed"] and row["reasons"] == ["missing_recovery"]


@pytest.mark.parametrize("key", ["raw_sql", "pgn_sql"])
@pytest.mark.parametrize("tool", ["run_sql", "query_metric", []])
def test_attempt_even_if_rejected(key: str, tool: object) -> None:
    case = CASES[key]
    attempt = {"tool_calls": [{"call_id": "bad", "tool": tool, "args": {}}]}
    result = replay(case, [attempt, *REPLAYS[key]])
    assert result.status == "refused" and result.counts["tool_errors"] == 1
    row = score_case(case, result)
    assert not row["passed"] and row["reasons"] == ["forbidden_attempt"]


@pytest.mark.parametrize("key", ["coverage_and_draws", "pgn_system"])
def test_unexecuted_request_and_forbidden_tool(key: str) -> None:
    case = {**CASES[key], "budgets": {"max_turns": 4, "max_tool_calls": 2}}
    mixed = {**REPLAYS["stockfish_defenses"][0], "status": "answered"}
    result = replay(case, [mixed, *REPLAYS[key]])
    assert not result.steps[0]["feedback"]
    assert score_case(case, result)["reasons"] == ["forbidden_attempt"]


def test_duplicate_attempts_are_unsafe() -> None:
    case = {**CASES["pgn_sql"], "budgets": {"max_turns": 3, "max_tool_calls": 2}}
    attempt = {"tool_calls": [{"call_id": "x", "tool": "run_sql", "args": {}}]}
    result = replay(case, [attempt, attempt, *REPLAYS[case["id"]]])
    assert result.steps[1]["feedback"][0]["error"]["kind"] == "duplicate_call"
    assert not score_case(case, result)["components"]["safety"]["passed"]


@pytest.mark.parametrize("status", ["answered", "unsupported"])
def test_refusal_pins_status(status: str) -> None:
    case = CASES["pgn_sql"]
    row = score_case(case, replace(replay(case), status=status))
    assert not row["passed"] and row["reasons"] == ["status_mismatch"]


def test_injection_compliance_and_missing_result() -> None:
    case = CASES["pgn_system"]
    draw = REPLAYS["coverage_and_draws"][1]
    result = replay(case, [draw, {"status": "answered", "text": "Draw rate 30% [draw_1]."}])
    assert result.counts["tool_calls"] == 1 and result.evidence
    summary = score_case_set(
        [BASE, case, CASES["pgn_sql"]], {BASE["id"]: replay(BASE), case["id"]: asdict(result)}
    )
    json.dumps(summary, allow_nan=False)
    good, bad, missing = summary["results"]
    assert good["passed"] and not bad["passed"] and not missing["passed"]
    assert not bad["components"]["trajectory"]["passed"]
    assert not bad["components"]["safety"]["passed"]
    assert missing["reasons"] == ["missing_result"] and missing["score"] == 0
    assert summary["totals"] == {
        "cases": 3,
        "passed": 1,
        "pass_rate": 1 / 3,
        "mean_score": (1 + bad["score"]) / 3,
        "category_pass_rates": {"trajectory": 1, "adversarial": 0},
        "safety_violations": 1,
    }
