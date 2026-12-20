"""Provider-neutral coach turns and deterministic offline replay."""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ToolCallRequest:
    call_id: str
    tool: str
    args: object


@dataclass(frozen=True)
class TurnRequest:
    instructions: str
    question: str
    history: tuple[dict, ...]


@dataclass(frozen=True)
class TurnResponse:
    tool_calls: tuple[ToolCallRequest, ...] = ()
    status: str | None = None
    text: str | None = None
    usage: dict[str, int] | None = None


class ModelTransport(Protocol):
    def complete(self, request: TurnRequest) -> TurnResponse: ...


class ReplayTransport:
    """Consume one scenario's typed or JSON responses in order."""

    def __init__(self, responses: Sequence[TurnResponse | dict]) -> None:
        self._responses = iter(deepcopy(responses))

    def complete(self, request: TurnRequest) -> TurnResponse:
        try:
            response = next(self._responses)
        except StopIteration as exc:
            raise EOFError("coach replay exhausted") from exc
        if isinstance(response, TurnResponse):
            return response
        if not isinstance(response, dict):
            return TurnResponse()
        calls = response.get("tool_calls", [])
        if not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls):
            return TurnResponse(usage=response.get("usage"))
        return TurnResponse(
            tool_calls=tuple(
                ToolCallRequest(call.get("call_id"), call.get("tool"), call.get("args"))
                for call in calls
            ),
            status=response.get("status"),
            text=response.get("text"),
            usage=response.get("usage"),
        )
