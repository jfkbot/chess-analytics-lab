"""Hand-authored replay turns against synthetic offline coach recordings."""

import json
import socket
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from chess_analytics.coach import CoachTools, RecordedToolBackend, instructions_sha256
from chess_analytics.coach.loop import run_coach_loop
from chess_analytics.coach.loop_instructions import (
    COACH_LOOP_INSTRUCTIONS,
    loop_instructions_sha256,
)
from chess_analytics.coach.transport import ReplayTransport, ToolCallRequest, TurnResponse

FIXTURES = Path(__file__).parent / "fixtures"
REPLAY = json.loads((FIXTURES / "coach_loop_replay.json").read_text())
RECORDINGS = json.loads((FIXTURES / "coach_offline.json").read_text())["recordings"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    forbidden = Mock(side_effect=AssertionError("coach replay attempted network access"))
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)


@pytest.fixture
def tools() -> CoachTools:
    return CoachTools(RecordedToolBackend(RECORDINGS))


def test_chain(tools: CoachTools) -> None:
    replay = Mock(wraps=ReplayTransport(REPLAY["chain"]))
    question = "Show mean loss and the under-10-second error proxy."
    result = run_coach_loop(question, tools, replay, max_turns=3, max_tool_calls=2)
    assert result.status == "answered" and result.answer == REPLAY["chain"][-1]["text"]
    assert result.counts == {"turns": 3, "tool_calls": 2, "tool_errors": 0, "recoveries": 0}
    assert [item["evidence_id"] for item in result.evidence] == ["accuracy_1", "clock_1"]
    assert result.instructions_sha256 == loop_instructions_sha256()
    assert len(result.steps) == 3
    assert result.steps[0]["usage"] == {"input_tokens": 80}
    assert result.steps[-1]["text"] == result.answer
    assert all(step["duration_ms"] >= 0 for step in result.steps)
    json.dumps(asdict(result), allow_nan=False)
    requests = [call.args[0] for call in replay.complete.call_args_list]
    assert [len(request.history) for request in requests] == [0, 1, 2]
    for request in requests:
        assert request.question == question and request.instructions == COACH_LOOP_INSTRUCTIONS
    for exchange, evidence in zip(requests[-1].history, result.evidence, strict=True):
        assert exchange["feedback"][0]["result"] == evidence


def test_error_feedback_and_recoveries(tools: CoachTools) -> None:
    turns = REPLAY["recovery"]
    replay = Mock(wraps=ReplayTransport(turns))
    result = run_coach_loop("Clock pressure?", tools, replay, max_tool_errors=2)
    feedback = replay.complete.call_args_list[1].args[0].history[0]["feedback"]
    assert feedback == result.steps[0]["feedback"]
    assert feedback == [
        {
            "call_id": "bad",
            "tool": "analyze_clock_pressure",
            "error": {"kind": "tool_failed", "message": "unsupported clock bucket"},
        }
    ]
    assert result.status == "answered" and result.evidence[0]["evidence_id"] == "clock_1"
    assert result.counts == {"turns": 3, "tool_calls": 2, "tool_errors": 1, "recoveries": 1}
    replay = ReplayTransport(turns[:1] + REPLAY["chain"])
    assert run_coach_loop("Both?", tools, replay).counts["recoveries"] == 2


def test_type_error_feedback(tools: CoachTools) -> None:
    facade = Mock(wraps=tools)
    facade.execute.side_effect = TypeError("unexpected argument type")
    replay = Mock(wraps=ReplayTransport([REPLAY["chain"][0], *REPLAY["unsupported"]]))
    result = run_coach_loop("Metrics?", facade, replay)
    assert result.status == "unsupported" and not result.evidence
    assert result.counts["tool_errors"] == 1
    feedback = replay.complete.call_args_list[1].args[0].history[0]["feedback"]
    assert feedback == result.steps[0]["feedback"]
    assert feedback[0]["error"] == {"kind": "tool_failed", "message": "unexpected argument type"}


def test_duplicate_ignores_key_order_and_id(tools: CoachTools) -> None:
    facade = Mock(wraps=tools)
    result = run_coach_loop("Draw rate?", facade, ReplayTransport(REPLAY["duplicate"]))
    facade.execute.assert_called_once()
    assert result.steps[1]["feedback"][0]["error"]["kind"] == "duplicate_call"
    assert result.counts["tool_calls"] == 2 and len(result.evidence) == 1


def test_duplicate_ignores_nested_key_order() -> None:
    first = ToolCallRequest("first", "query_metric", {"filters": {"a": 1, "b": 2}})
    second = ToolCallRequest("again", "query_metric", {"filters": {"b": 2, "a": 1}})
    facade = Mock(spec=CoachTools)
    facade.execute.return_value = {"evidence_id": "metric_1"}
    replay = ReplayTransport([TurnResponse(tool_calls=(first, second)), *REPLAY["unsupported"]])
    result = run_coach_loop("Metrics?", facade, replay)
    facade.execute.assert_called_once_with(first.tool, first.args)
    assert result.steps[0]["feedback"][1]["error"]["kind"] == "duplicate_call"
    assert result.counts["tool_errors"] == 1


@pytest.mark.parametrize(
    "tool,args,kind",
    [
        ([], {}, "invalid_call"),
        ("query_metric", object(), "invalid_call"),
        ("run_sql", {}, "tool_failed"),
        ("analyze_clock_pressure", {"bucket": "60_plus"}, "tool_failed"),
    ],
)
def test_rejected_call(tools: CoachTools, tool: object, args: object, kind: str) -> None:
    call = {"call_id": "bad", "tool": tool, "args": args}
    replay = ReplayTransport([{"tool_calls": [call]}, *REPLAY["unsupported"]])
    result = run_coach_loop("Missing metric?", tools, replay)
    assert result.status == "unsupported" and not result.evidence
    error = result.steps[0]["feedback"][0]["error"]
    assert error["kind"] == kind and error["message"]
    json.dumps(result.steps, allow_nan=False)


def test_turn_limit(tools: CoachTools) -> None:
    result = run_coach_loop("Metrics?", tools, ReplayTransport(REPLAY["chain"]), max_turns=1)
    assert result.status == "budget_exhausted" and result.answer is None
    assert result.counts["turns"] == len(result.steps) == len(result.evidence) == 1


@pytest.mark.parametrize(
    "budget,expected_errors",
    [
        ({"max_tool_calls": 2}, ["invalid_call", "duplicate_call"]),
        ({"max_tool_errors": 1}, ["invalid_call"]),
    ],
)
def test_stop_mid_batch(
    tools: CoachTools, budget: dict[str, int], expected_errors: list[str]
) -> None:
    calls = (
        ToolCallRequest("a", "query_metric", []),
        ToolCallRequest("b", "query_metric", []),
        ToolCallRequest("c", "analyze_clock_pressure", {"bucket": "under_10"}),
    )
    replay = ReplayTransport([TurnResponse(tool_calls=calls)])
    result = run_coach_loop("Metrics?", tools, replay, **budget)
    assert result.status == "budget_exhausted" and result.answer is None
    assert result.counts == {
        "turns": 1,
        "tool_calls": len(expected_errors),
        "tool_errors": len(expected_errors),
        "recoveries": 0,
    }
    assert not result.evidence
    errors = [item["error"]["kind"] for item in result.steps[0]["feedback"]]
    assert errors == expected_errors


@pytest.mark.parametrize("max_tool_errors", [1, 2])
def test_tool_error_cap_across_turns(tools: CoachTools, max_tool_errors: int) -> None:
    turns = [
        TurnResponse(
            tool_calls=(ToolCallRequest(bucket, "analyze_clock_pressure", {"bucket": bucket}),)
        )
        for bucket in ("fast", "60_plus")
    ]
    replay = Mock(wraps=ReplayTransport([*turns, *REPLAY["unsupported"]]))
    result = run_coach_loop("Clock pressure?", tools, replay, max_tool_errors=max_tool_errors)
    assert result.status == "budget_exhausted"
    assert result.counts["tool_errors"] == result.counts["tool_calls"] == max_tool_errors
    assert replay.complete.call_count == max_tool_errors
    assert [step["feedback"][0]["error"]["kind"] for step in result.steps] == [
        "tool_failed"
    ] * max_tool_errors


def test_tool_call_cap_across_turns(tools: CoachTools) -> None:
    facade = Mock(wraps=tools)
    replay = ReplayTransport([*REPLAY["chain"][:2], REPLAY["duplicate"][0]])
    result = run_coach_loop("Metrics?", facade, replay, max_tool_calls=2)
    assert result.status == "budget_exhausted"
    assert result.counts == {"turns": 3, "tool_calls": 2, "tool_errors": 0, "recoveries": 0}
    assert [item["evidence_id"] for item in result.evidence] == ["accuracy_1", "clock_1"]
    assert facade.execute.call_count == 2
    assert result.steps[2]["feedback"] == []


@pytest.mark.parametrize("limit", ["max_turns", "max_tool_calls", "max_tool_errors"])
@pytest.mark.parametrize("value", [True, 0, -1, 1.5])
def test_invalid_budget(tools: CoachTools, limit: str, value: object) -> None:
    with pytest.raises(ValueError, match="positive integers"):
        run_coach_loop("Metrics?", tools, ReplayTransport([]), **{limit: value})


@pytest.mark.parametrize("status", ["refused", "unsupported"])
def test_terminal_status(tools: CoachTools, status: str) -> None:
    result = run_coach_loop("Out of scope?", tools, ReplayTransport(REPLAY[status]))
    assert result.status == status and result.answer == REPLAY[status][0]["text"]
    assert not result.evidence and result.counts["tool_calls"] == 0


def test_direct_answer(tools: CoachTools) -> None:
    replay = ReplayTransport([TurnResponse(status="answered", text="Here is the answer.")])
    result = run_coach_loop("Can you answer directly?", tools, replay)
    assert result.status == "answered" and result.answer == "Here is the answer."
    assert result.counts == {"turns": 1, "tool_calls": 0, "tool_errors": 0, "recoveries": 0}
    assert result.evidence == []


def test_mixed_tool_calls_and_status(tools: CoachTools) -> None:
    facade = Mock(wraps=tools)
    mixed = {**REPLAY["chain"][0], "status": "answered", "text": "Premature answer."}
    final = TurnResponse(status="answered", text="Here is the answer.")
    replay = Mock(wraps=ReplayTransport([mixed, final]))
    result = run_coach_loop("Metrics?", facade, replay, max_turns=2)
    facade.execute.assert_not_called()
    assert result.counts["tool_calls"] == 0
    assert result.status == "answered" and result.answer == final.text
    exchange = replay.complete.call_args_list[1].args[0].history[0]
    assert exchange["error"] == result.steps[0]["error"]
    assert exchange["error"] == "Provide either tool calls or a final status, not both"
    assert exchange["status"] == "answered" and exchange["feedback"] == []


@pytest.mark.parametrize("text", ["", "   "])
def test_blank_terminal_text(tools: CoachTools, text: str) -> None:
    blank = TurnResponse(status="answered", text=text)
    final = TurnResponse(status="answered", text="Here is the answer.")
    replay = Mock(wraps=ReplayTransport([blank, final]))
    result = run_coach_loop("Metrics?", tools, replay, max_turns=2)
    assert result.status == "answered" and result.answer == final.text
    exchange = replay.complete.call_args_list[1].args[0].history[0]
    assert exchange["error"] == result.steps[0]["error"]
    assert exchange["error"] == "Provide tool calls or a valid final status and text"


@pytest.mark.parametrize("turn", [{"status": "unknown"}, {"tool_calls": None}, {}])
def test_malformed_turn_and_exhaustion(tools: CoachTools, turn: dict) -> None:
    replay = Mock(wraps=ReplayTransport([turn, turn]))
    result = run_coach_loop("Metrics?", tools, replay, max_turns=2)
    assert result.status == "budget_exhausted" and result.counts["turns"] == 2
    assert replay.complete.call_args.args[0].history[0]["error"] == result.steps[0]["error"]
    with pytest.raises(EOFError, match="replay exhausted"):
        run_coach_loop("Metrics?", tools, replay)


def test_instructions_hash() -> None:
    assert loop_instructions_sha256() == instructions_sha256(COACH_LOOP_INSTRUCTIONS)
    assert loop_instructions_sha256() != instructions_sha256()
    assert loop_instructions_sha256() == (
        "55e2fc5a4bec5df530a8c7116d2df95296b48e0701eb6793b8f05fb7df184747"
    )
    for tool in (
        "query_metric",
        "compare_openings",
        "analyze_clock_pressure",
        "evaluate_position",
        "compare_candidate_moves",
        "predict_human_moves",
    ):
        assert tool in COACH_LOOP_INSTRUCTIONS
