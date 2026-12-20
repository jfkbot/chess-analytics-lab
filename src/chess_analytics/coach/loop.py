"""Bounded coach turns with auditable tool feedback and evidence."""

import json
import time
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from chess_analytics.coach.loop_instructions import (
    COACH_LOOP_INSTRUCTIONS,
    loop_instructions_sha256,
)
from chess_analytics.coach.tools import CoachTools
from chess_analytics.coach.transport import (
    ModelTransport,
    ToolCallRequest,
    TurnRequest,
    TurnResponse,
)

LoopStatus = Literal["answered", "refused", "unsupported", "budget_exhausted"]


@dataclass(frozen=True)
class LoopResult:
    status: LoopStatus
    answer: str | None
    steps: list[dict]
    evidence: list[dict]
    instructions_sha256: str
    counts: dict[str, int]


def _snapshot(value: object) -> object:
    """Keep a JSON-safe copy even when the transport supplies non-JSON data."""
    if value is None or isinstance(value, str):
        return value
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError, RecursionError):
        return "<invalid JSON>"


def _execute(call: ToolCallRequest, tools: CoachTools, seen: set[str]) -> dict:
    """Remember all JSON attempts, including failures, independent of call id."""
    feedback = {"call_id": _snapshot(call.call_id), "tool": _snapshot(call.tool)}

    def error(kind: Literal["invalid_call", "duplicate_call", "tool_failed"], message: str) -> dict:
        return {**feedback, "error": {"kind": kind, "message": message}}

    try:
        key = json.dumps([call.tool, call.args], sort_keys=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        return error("invalid_call", str(exc))
    if key in seen:
        return error("duplicate_call", "identical tool call already attempted")
    seen.add(key)
    if not isinstance(call.call_id, str) or not isinstance(call.tool, str):
        return error("invalid_call", "call id and tool name must be strings")
    if not isinstance(call.args, dict):
        return error("invalid_call", "tool arguments must be an object")
    try:
        return {**feedback, "result": tools.execute(call.tool, call.args)}
    except (ValueError, TypeError) as exc:
        return error("tool_failed", str(exc))


def run_coach_loop(
    question: str,
    tools: CoachTools,
    transport: ModelTransport,
    *,
    max_turns: int = 6,
    max_tool_calls: int = 8,
    max_tool_errors: int = 2,
) -> LoopResult:
    """Retry malformed turns within the turn limit. Replay exhaustion propagates.

    Every success after the first tool error counts as a recovery.
    """
    for limit in (max_turns, max_tool_calls, max_tool_errors):
        if type(limit) is not int or limit <= 0:
            raise ValueError("coach budgets must be positive integers")

    steps: list[dict] = []
    history: list[dict] = []
    evidence: list[dict] = []
    seen: set[str] = set()
    counts = {"turns": 0, "tool_calls": 0, "tool_errors": 0, "recoveries": 0}
    status: LoopStatus = "budget_exhausted"
    answer = None

    for _ in range(max_turns):
        request = TurnRequest(COACH_LOOP_INSTRUCTIONS, question, tuple(deepcopy(history)))
        start = time.perf_counter()
        response = transport.complete(request)
        counts["turns"] += 1
        if (
            not isinstance(response, TurnResponse)
            or not isinstance(response.tool_calls, tuple)
            or not all(isinstance(call, ToolCallRequest) for call in response.tool_calls)
        ):
            response = TurnResponse()
        feedback: list[dict] = []
        exchange: dict = {
            "tool_calls": [
                {key: _snapshot(value) for key, value in vars(call).items()}
                for call in response.tool_calls
            ],
            "status": _snapshot(response.status),
            "text": _snapshot(response.text),
            "feedback": feedback,
        }
        stop = False
        if response.tool_calls and response.status is not None:
            exchange["error"] = "Provide either tool calls or a final status, not both"
        elif response.tool_calls:
            for call in response.tool_calls:
                if counts["tool_calls"] == max_tool_calls:
                    stop = True
                    break
                counts["tool_calls"] += 1
                item = _execute(call, tools, seen)
                feedback.append(item)
                if "error" in item:
                    counts["tool_errors"] += 1
                    if counts["tool_errors"] >= max_tool_errors:
                        stop = True
                        break
                else:
                    evidence.append(item["result"])
                    if counts["tool_errors"]:
                        counts["recoveries"] += 1
        elif (
            response.status in ("answered", "refused", "unsupported")
            and isinstance(response.text, str)
            and response.text.strip()
        ):
            status, answer = response.status, response.text
            stop = True
        else:
            exchange["error"] = "Provide tool calls or a valid final status and text"
        history.append(exchange)
        elapsed = (time.perf_counter() - start) * 1000
        steps.append({**exchange, "usage": _snapshot(response.usage), "duration_ms": elapsed})
        if stop:
            break
    return LoopResult(status, answer, steps, evidence, loop_instructions_sha256(), counts)
