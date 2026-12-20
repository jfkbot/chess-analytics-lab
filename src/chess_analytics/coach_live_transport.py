"""Live coach turns over the frozen Responses transport. No coach/ imports of HTTP."""

import json
import math
import os
from collections.abc import Callable
from decimal import Decimal

from chess_analytics.analyst.model_catalog import (
    GROK_MODEL_ID,
    XAI_KEY_ENV,
    grok_reservation_usd,
    resolve_effort,
)
from chess_analytics.analyst.preflight import DEFAULT_MAX_OUTPUT_TOKENS
from chess_analytics.analyst.pricing import KEY_ENV, cache_rates, price_usage
from chess_analytics.coach.tools import coach_tool_contracts
from chess_analytics.coach.transport import ToolCallRequest, TurnRequest, TurnResponse

COACH_PROMPT_CACHE_KEY = "chesslab-coach-live-v1"


def turn_format() -> str:
    """Structured-turn instructions plus the exact six-tool argument contracts."""
    contracts = json.dumps(coach_tool_contracts(), sort_keys=True)
    return (
        "Return one JSON object with tool_calls, status, and answer. "
        "Call tools with call_id, tool, and args_json. "
        "args_json must be a JSON object string whose keys match the named tool. "
        "When finished, use an empty tool_calls list and status answered, refused, "
        "or unsupported, with the explanation in answer. "
        "Tool argument contracts, valid metric_id values, clock bucket names, "
        f"and cohort filter keys: {contracts}"
    )


TURN_FORMAT = turn_format()
TURN_SCHEMA = {
    "type": "object",
    "properties": {
        "tool_calls": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "call_id": {"type": "string"},
                    "tool": {
                        "type": "string",
                        "enum": [
                            "query_metric",
                            "compare_openings",
                            "analyze_clock_pressure",
                            "evaluate_position",
                            "compare_candidate_moves",
                            "predict_human_moves",
                        ],
                    },
                    "args_json": {"type": "string"},
                },
                "required": ["call_id", "tool", "args_json"],
                "additionalProperties": False,
            },
        },
        "status": {
            "type": "string",
            "enum": ["", "answered", "refused", "unsupported"],
        },
        "answer": {"type": "string"},
    },
    "required": ["tool_calls", "status", "answer"],
    "additionalProperties": False,
}
_STATUSES = frozenset({"answered", "refused", "unsupported"})
Send = Callable[[bytes, str], dict]


def key_env_for(model: str) -> str:
    """OpenAI ids read CHESSLAB_OPENAI_API_KEY; grok-4.7 reads CHESSLAB_XAI_API_KEY."""
    return XAI_KEY_ENV if model == GROK_MODEL_ID else KEY_ENV


def require_live_key(model: str) -> str:
    """Read only the named personal key. The other provider key is not a substitute."""
    other = KEY_ENV if model == GROK_MODEL_ID else XAI_KEY_ENV
    if os.environ.get(other):
        raise ValueError(f"refusing a {model} run while {other} is set")
    key = os.environ.get(key_env_for(model))
    if not key:
        raise ValueError("explicit personal API key is absent")
    return key


def quote_coach_turn(
    model: str,
    request: TurnRequest,
    *,
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
) -> bytes:
    """Build one structured Responses request without reading a credential."""
    if type(max_output_tokens) is not int or not 64 <= max_output_tokens <= 2000:
        raise ValueError("bounded max_output_tokens required")
    payload = {
        "model": model,
        "instructions": f"{request.instructions.rstrip()}\n{TURN_FORMAT}",
        "input": _input_text(request),
        "max_output_tokens": max_output_tokens,
        "reasoning": {"effort": resolve_effort(model, None)},
        "store": False,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "chess_coach_turn",
                "strict": True,
                "schema": TURN_SCHEMA,
            }
        },
    }
    if model == GROK_MODEL_ID:
        payload["prompt_cache_key"] = COACH_PROMPT_CACHE_KEY
        return json.dumps(payload, ensure_ascii=True, sort_keys=True).encode()
    return json.dumps(payload, ensure_ascii=True).encode()


def reservation_config(model: str, rates: dict) -> dict:
    """Rates plus the bounded output ceiling used for live quotes."""
    return {
        "model": model,
        "max_output_tokens": DEFAULT_MAX_OUTPUT_TOKENS,
        **rates,
    }


def reserve_coach_turn_usd(model: str, request: TurnRequest, rates: dict) -> Decimal:
    """Quote one live turn from the serialized Responses body, including schema bytes."""
    body = quote_coach_turn(model, request)
    config = reservation_config(model, rates)
    if model == GROK_MODEL_ID:
        cost, _tier = grok_reservation_usd(body, config, resolve_effort(model, None))
        return Decimal(str(cost))
    write_rate, cached_rate = cache_rates(config)
    reserved = (
        (len(body) + 1000) * max(config["input_usd_per_million"], write_rate, cached_rate)
        + config["max_output_tokens"] * config["output_usd_per_million"]
    ) / 1_000_000
    if not math.isfinite(reserved):
        raise ValueError("request cost bound is not finite")
    return Decimal(str(reserved))


def price_live_usage(model: str, rates: dict, usage: object) -> tuple[float, str]:
    """Price a live provider usage object with the frozen analyst helpers."""
    payload = usage.get("raw", usage) if isinstance(usage, dict) else usage
    return price_usage(reservation_config(model, rates), payload)


def parse_coach_turn(response: object) -> TurnResponse:
    """Map one Responses payload onto the loop's TurnResponse."""
    usage = usage_from_response(response)
    raw = _turn_object(response)
    if raw is None:
        return TurnResponse(usage=usage)
    calls = _tool_calls(raw.get("tool_calls"))
    status = raw.get("status")
    text = raw.get("answer", raw.get("text"))
    if calls:
        return TurnResponse(tool_calls=calls, usage=usage)
    if status in _STATUSES and isinstance(text, str) and text.strip():
        return TurnResponse(status=status, text=text, usage=usage)
    return TurnResponse(usage=usage)


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


def usage_from_response(response: object) -> dict | None:
    """Keep the provider usage object, including reasoning tokens and tick cost."""
    usage = response.get("usage") if isinstance(response, dict) else None
    if not isinstance(usage, dict):
        return None
    counted: dict = {"raw": dict(usage)}
    for key in ("input_tokens", "output_tokens", "total_tokens", "cost_in_usd_ticks"):
        if _count(usage.get(key)):
            counted[key] = usage[key]
    details = usage.get("input_tokens_details")
    if isinstance(details, dict):
        counted["input_tokens_details"] = dict(details)
        cached = details.get("cached_tokens")
    else:
        cached = usage.get("cached_tokens", usage.get("cached_input_tokens"))
    if _count(cached):
        counted["cached_tokens"] = cached
        counted["cached_input_tokens"] = cached
    output_details = usage.get("output_tokens_details")
    if isinstance(output_details, dict):
        counted["output_tokens_details"] = dict(output_details)
        reasoning = output_details.get("reasoning_tokens")
        if _count(reasoning):
            counted["reasoning_tokens"] = reasoning
    if "num_server_side_tools_used" in usage:
        counted["num_server_side_tools_used"] = usage["num_server_side_tools_used"]
    return counted if len(counted) > 1 else None


def live_coach_factory(model: str, send: Send | None = None):
    """Return a per-case factory for run_coach_eval."""

    def factory(_case):
        return LiveCoachTransport(model, send=send)

    return factory


class LiveCoachTransport:
    """Call the provider once per turn and return a typed coach response."""

    def __init__(
        self,
        model: str,
        *,
        send: Send | None = None,
        max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    ):
        self.model = model
        self._send = send or _send
        self._max_output_tokens = max_output_tokens

    def complete(self, request: TurnRequest) -> TurnResponse:
        key = require_live_key(self.model)
        body = quote_coach_turn(self.model, request, max_output_tokens=self._max_output_tokens)
        try:
            response = self._send(body, key)
        except Exception as exc:
            raise RuntimeError(_redact_error(exc, key)) from None
        return parse_coach_turn(response)


def _send(body: bytes, key: str) -> dict:
    from chess_analytics.analyst.provider import _default_transport

    return _default_transport(body, key)


def _input_text(request: TurnRequest) -> str:
    history = json.dumps(list(request.history), ensure_ascii=True, sort_keys=True)
    return f"Question:\n{request.question}\n\nPrior turns:\n{history}"


def _turn_object(response: object) -> dict | None:
    for chunk in _output_chunks(response):
        try:
            raw = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if isinstance(raw, dict):
            return raw
    return None


def _output_chunks(response: object) -> list[str]:
    if not isinstance(response, dict):
        return []
    chunks = [
        part.get("text")
        for item in response.get("output", [])
        if isinstance(item, dict)
        for part in item.get("content", [])
        if isinstance(part, dict) and part.get("type") == "output_text"
    ]
    extra = response.get("output_text")
    if isinstance(extra, str):
        chunks.append(extra)
    return [chunk for chunk in chunks if isinstance(chunk, str)]


def _tool_calls(raw: object) -> tuple[ToolCallRequest, ...]:
    if not isinstance(raw, list):
        return ()
    calls = []
    for item in raw:
        if not isinstance(item, dict):
            return ()
        args = item.get("args", item.get("args_json"))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = item.get("args_json")
        call_id = item.get("call_id")
        tool = item.get("tool")
        calls.append(
            ToolCallRequest(
                call_id if isinstance(call_id, str) else "",
                tool if isinstance(tool, str) else "",
                args,
            )
        )
    return tuple(calls)


def _redact_error(exc: BaseException, key: str) -> str:
    message = f"{type(exc).__name__}: {exc}"
    if key:
        message = message.replace(key, "[redacted]")
    for name in (KEY_ENV, XAI_KEY_ENV):
        present = os.environ.get(name)
        if present:
            message = message.replace(present, "[redacted]")
    return message
