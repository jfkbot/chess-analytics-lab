"""Budgeted move_quality_v1 Batch API experiment (ADRs 0136, 0138 and 0139)."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from http.client import HTTPSConnection, IncompleteRead
from itertools import combinations
from pathlib import Path
from random import Random
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from chess_analytics.analyst import move_quality as mq
from chess_analytics.analyst.core import run_killable_tool
from chess_analytics.analyst.engine import _engine_binary
from chess_analytics.analyst.live_stats import exact_sign_test
from chess_analytics.analyst.tool_catalog import TOOLS_BY_NAME, arguments_match
from chess_analytics.dashboard.analysis import current_snapshot

CHECKED_DATE = "2026-12-30"
PROMPT = 1500
OUTPUT = 8192
MAX_ROUNDS = 4
CHAT_ENDPOINT = "/v1/chat/completions"
RESPONSES_ENDPOINT = "/v1/responses"
ROUTER = "https://openrouter.ai/api/v1"
OPENAI = "https://api.openai.com/v1"
PILOT_CAPS = {"openrouter": 3, "openai": 2}
RESUME_FORMAT = 2
SYNC_CONCURRENCY = 2
PLAINTEXT_REASONING_KEYS = {"reasoning", "reasoning_content", "thinking"}
SYNC_RATES = {
    "google/gemini-4-argon": (4.0, 20.0),
    "google/gemini-4-neon": (3.0, 15.0),
}
TERMINAL_FAILURES = {"failed", "expired", "cancelled"}
INSTRUCTIONS = {"no_engine": mq.NO_ENGINE_INSTRUCTIONS, "with_engine": mq.WITH_ENGINE_INSTRUCTIONS}
ENGINE_TOOLS = ("evaluate_position", "compare_candidate_moves")


def wire_schema(schema: dict) -> dict:
    """Return a detached copy of a tool schema. This does not change tool semantics."""
    if not isinstance(schema, dict):
        raise ValueError("tool parameters must be an object schema")
    return copy.deepcopy(schema)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": TOOLS_BY_NAME[name].description,
            "parameters": wire_schema(TOOLS_BY_NAME[name].input_schema),
        },
    }
    for name in ENGINE_TOOLS
]
RESPONSES_TOOLS = [{"type": "function", **tool["function"], "strict": False} for tool in TOOLS]
EXPOSED_PILOT_IDS = (
    "mq_001",
    "mq_002",
    "mq_012",
    "mq_023",
    "mq_034",
    "mq_045",
    "mq_056",
    "mq_067",
    "mq_079",
    "mq_090",
)


@dataclass(frozen=True)
class Model:
    tier: str
    catalog_id: str
    input_rate: float
    output_rate: float

    @property
    def model_id(self) -> str:
        return self.catalog_id.removesuffix(":batch")

    @property
    def provider(self) -> str:
        return "openrouter" if self.catalog_id.endswith(":batch") else "openai"


MATRIX = (
    Model("top", "gpt-6.3-astra", 4, 20),
    Model("top", "anthropic/claude-opus-5.6:batch", 2, 10),
    Model("top", "google/gemini-4-argon:batch", 2, 10),
    Model("mid", "gpt-6.2-sol", 1, 5),
    Model("mid", "anthropic/claude-sonnet-5.6:batch", 1, 5),
    Model("mid", "google/gemini-4-neon:batch", 1.5, 7.5),
)


def select_pilot_cases(cases: list[dict]) -> list[str]:
    """Lowest ID per frozen stratum, plus the first unused candidate question."""
    first = {}
    ordered = sorted(cases, key=lambda case: case["id"])
    for case in ordered:
        first.setdefault((case["phase"], case["difficulty"]), case["id"])
    ids = set(first.values())
    if (
        len(ids) != 9
        or sum(case["question_type"] == "best_move" for case in ordered if case["id"] in ids) != 5
    ):
        raise ValueError("unexpected pilot strata")
    for case in ordered:
        if case["id"] not in ids and case["question_type"] == "evaluate_candidate":
            return sorted([*ids, case["id"]])
    raise ValueError("missing pilot candidate")


def select_fresh_pilot_cases(cases: list[dict]) -> list[str]:
    return select_pilot_cases([case for case in cases if case["id"] not in EXPOSED_PILOT_IDS])


def _case_ids(cases: list[dict], pilot_set: str | None) -> list[str]:
    if pilot_set == "original":
        return select_pilot_cases(cases)
    if pilot_set == "fresh":
        return select_fresh_pilot_cases(cases)
    return [case["id"] for case in cases]


class BatchHttpError(OSError):
    """Non-2xx batch HTTP response. The message stays generic so secrets stay out."""

    def __init__(self, status: int):
        super().__init__("batch HTTP failure")
        self.status = status


def _http_status(exc: Exception) -> int | None:
    if isinstance(exc, BatchHttpError):
        return exc.status
    if isinstance(exc, HTTPError):
        return exc.code
    return None


def _http(method: str, url: str, headers: dict, data: bytes | None) -> bytes:
    """Keep bearer headers on the original host. Never follow redirects or retry POSTs."""
    parts = urlsplit(url)
    connection = HTTPSConnection(parts.netloc, timeout=120)
    try:
        connection.request(
            method, parts.path + ("?" + parts.query if parts.query else ""), data, headers
        )
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            raise BatchHttpError(response.status)
        return response.read()
    finally:
        connection.close()


def fetch_prices() -> dict:
    return json.loads(_http("GET", ROUTER + "/models", {}, None))


def _amount(value) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError("invalid USD amount")
    return number


def _price(model: dict, prompt: int, completion: int) -> Decimal:
    return (
        prompt * model["input_usd_per_million"] + completion * model["output_usd_per_million"]
    ) / 1_000_000


def _sync_arm(model: dict, arm: str) -> bool:
    return model.get("vendor") == "google" and arm == "with_engine"


def _priced(model: dict, arm: str) -> dict:
    if not _sync_arm(model, arm):
        return model
    return {
        **model,
        "input_usd_per_million": model["sync_input_usd_per_million"],
        "output_usd_per_million": model["sync_output_usd_per_million"],
    }


def _arm_harness(model: dict, arm: str) -> dict:
    sync = _sync_arm(model, arm)
    return {
        "api_harness": "sync_chat_completions" if sync else "batch_api",
        "price_tier": "sync" if sync else "batch",
    }


def _model_plan(spec: Model, cases: dict, date: str, catalog: dict | None) -> dict:
    incoming, outgoing = _amount(spec.input_rate), _amount(spec.output_rate)
    if spec.provider == "openrouter" and catalog is not None:
        price = catalog[spec.catalog_id]
        incoming = _amount(price["prompt"]) * 1_000_000
        outgoing = _amount(price["completion"]) * 1_000_000
        if not incoming or not outgoing or _amount(price.get("request", 0)):
            raise ValueError("unsupported batch pricing")
    vendor = spec.model_id.partition("/")[0] if spec.provider == "openrouter" else "openai"
    model = {
        "model_id": spec.model_id,
        "catalog_id": spec.catalog_id,
        "tier": spec.tier,
        "vendor": vendor,
        "provider": spec.provider,
        "api_harness": "mixed" if vendor == "google" else "batch_api",
        "price_checked_utc_date": date,
        "input_usd_per_million": incoming,
        "output_usd_per_million": outgoing,
        "arms": {},
        "batches": [],
    }
    if vendor == "google":
        sync_in, sync_out = SYNC_RATES[spec.model_id]
        model["sync_input_usd_per_million"] = _amount(sync_in)
        model["sync_output_usd_per_million"] = _amount(sync_out)
    model["harness"] = {arm: _arm_harness(model, arm) for arm in INSTRUCTIONS}
    model["estimated_usd"] = sum(
        _arm_estimate(model, cases, arm, rounds)
        for arm, rounds in (("no_engine", 1), ("with_engine", 2))
    )
    return model


def _arm_estimate(model, cases, arm, rounds):
    priced = _priced(model, arm)
    requests = _requests(priced, arm, _initial_input(cases, arm))
    if _sync_arm(model, arm):
        unit = sum((_reservation(priced, [request]) for request in requests), Decimal(0))
    else:
        unit = _reservation(priced, requests)
    return rounds * unit


def _plans(selected, cases, offline, fetcher, openai_date, today):
    try:
        catalog = None
        if not offline and any(spec.provider == "openrouter" for spec in selected):
            catalog = {item["id"]: item["pricing"] for item in fetcher()["data"]}
        return {
            spec.model_id: _model_plan(
                spec,
                cases,
                openai_date if spec.provider == "openai" else (CHECKED_DATE if offline else today),
                catalog,
            )
            for spec in selected
        }
    except Exception:
        raise ValueError("missing or invalid OpenRouter :batch prices") from None


class BatchTransport:
    def __init__(self, base: str, key: str, http: Callable, sleep: Callable):
        self.base = base
        self.headers = {"Authorization": "Bearer " + key}
        self.http = http
        self.sleep = sleep

    def get_bytes(self, path: str) -> bytes:
        for attempt in range(6):
            try:
                return self.http("GET", self.base + path, self.headers, None)
            except (OSError, IncompleteRead) as exc:
                status = _http_status(exc)
                if status is not None and status != 429 and not 500 <= status < 600:
                    raise
                self.sleep(min(2**attempt, 16))
        return self.http("GET", self.base + path, self.headers, None)

    def get(self, path):
        return json.loads(self.get_bytes(path))

    def post(self, path, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers = {**self.headers, "Content-Type": content_type}
        return json.loads(self.http("POST", self.base + path, headers, data))

    def poll(self, batch_id: str) -> dict:
        # Vertex can take up to 96 hours.
        for _ in range(6000):
            batch = self.get("/batches/" + batch_id)
            if batch["status"] == "completed" or batch["status"] in TERMINAL_FAILURES:
                return batch
            self.sleep(60)
        raise TimeoutError("batch polling limit")


class OpenRouterBatch(BatchTransport):
    def submit(self, model_id: str, requests: list[dict]) -> str:
        # The streaming parser needs both fields before the first request.
        return self.post(
            "/batches",
            {
                "endpoint": CHAT_ENDPOINT,
                "model": model_id.removesuffix(":batch"),
                "requests": requests,
            },
        )["id"]

    def results(self, batch: dict) -> list[dict]:
        if batch.get("results") is not None:
            return batch["results"]
        path = f"/batches/{batch['id']}/results"
        rows = []
        cursor = None
        for _ in range(100):
            page = self.get(path + ("?" + urlencode({"cursor": cursor}) if cursor else ""))
            rows.extend(page["data"])
            cursor = page.get("next_cursor")
            if not cursor:
                return rows
        raise ValueError("too many results pages")


class OpenAIBatch(BatchTransport):
    def submit(self, _model_id: str, requests: list[dict]) -> str:
        lines = [
            json.dumps(
                {
                    "custom_id": row["custom_id"],
                    "method": "POST",
                    "url": RESPONSES_ENDPOINT,
                    "body": row["body"],
                }
            )
            for row in requests
        ]
        boundary = uuid4().hex
        data = "\r\n".join(
            [
                f"--{boundary}",
                'Content-Disposition: form-data; name="purpose"',
                "",
                "batch",
                f"--{boundary}",
                'Content-Disposition: form-data; name="file"; filename="moves.jsonl"',
                "Content-Type: application/jsonl",
                "",
                "\n".join(lines) + "\n",
                f"--{boundary}--",
                "",
            ]
        ).encode()
        upload = self.post("/files", data, f"multipart/form-data; boundary={boundary}")
        return self.post(
            "/batches",
            {
                "input_file_id": upload["id"],
                "endpoint": RESPONSES_ENDPOINT,
                "completion_window": "24h",
            },
        )["id"]

    def results(self, batch: dict) -> list[dict]:
        rows = []
        for field in ("output_file_id", "error_file_id"):
            if file_id := batch.get(field):
                data = self.get_bytes(f"/files/{quote(file_id, safe='')}/content")
                rows.extend(json.loads(line) for line in data.splitlines() if line.strip())
        return rows


def _initial_input(cases: dict, arm: str) -> dict:
    return {
        case_id: [
            {"role": "system", "content": INSTRUCTIONS[arm]},
            {"role": "user", "content": case["question"]},
        ]
        for case_id, case in cases.items()
    }


def _requests(model: dict, arm: str, pending: dict) -> list[dict]:
    options: dict = {"reasoning": {"effort": "medium"}}
    router = model["provider"] == "openrouter"
    if router:
        options["max_tokens"] = OUTPUT
        if _sync_arm(model, arm):
            options["model"] = model["model_id"]
            options["usage"] = {"include": True}
    else:
        options.update(
            model=model["model_id"],
            max_output_tokens=OUTPUT,
            store=False,
            include=["reasoning.encrypted_content"],
        )
    if arm == "with_engine":
        options["tools"] = TOOLS if router else RESPONSES_TOOLS
    input_key = "messages" if router else "input"
    return [
        {"custom_id": case_id, "body": {input_key: items, **options}}
        for case_id, items in pending.items()
    ]


def _reservation(model, requests):
    # Reserve more for long histories, including the serialized tool schemas.
    prompt = sum(max(PROMPT, len(json.dumps(row["body"]).encode()) + 128) for row in requests)
    return _price(model, prompt, len(requests) * OUTPUT)


def _largest_batch(model, cases):
    sizes = []
    for arm in INSTRUCTIONS:
        priced = _priced(model, arm)
        requests = _requests(priced, arm, _initial_input(cases, arm))
        if _sync_arm(model, arm):
            sizes.extend(_reservation(priced, [request]) for request in requests)
        else:
            sizes.append(_reservation(priced, requests))
    return max(sizes)


def _committed(provider_batches):
    totals = _totals(provider_batches)
    return totals["known_usd"] + totals["unknown_cost_reservation_usd"]


def _tokens(usage: dict, *, responses: bool = False) -> tuple[int, int] | None:
    keys = (
        ("input_tokens", "output_tokens") if responses else ("prompt_tokens", "completion_tokens")
    )
    prompt, completion = (usage.get(key) for key in keys)
    if prompt is None or completion is None:
        return None
    if any(type(n) is not int or n < 0 for n in (prompt, completion)):
        raise ValueError("invalid usage")
    return prompt, completion


def _reconcile(model: dict, entry: dict, rows: list[dict], batch_usage: dict) -> dict:
    """Prefer the whole OpenRouter bill over row costs. Never add both."""
    router = model["provider"] == "openrouter"
    bodies = {}
    costs = []
    for row in rows:
        case_id = row["custom_id"]
        if case_id not in entry["case_ids"] or case_id in bodies:
            raise ValueError("unexpected or duplicate result")
        response = row.get("response") or {}
        body = response.get("body") or {}
        failed = (
            row.get("error") is not None
            or body.get("error") is not None
            or not 200 <= response.get("status_code", 200) < 300
        )
        bodies[case_id] = {} if failed else body
        usage = body.get("usage") or {}
        cost = usage.get("cost") if router else None
        tokens = _tokens(usage, responses=not router and "prompt_tokens" not in usage)
        if tokens is not None:
            prompt, completion = tokens
            entry["prompt_tokens"] += prompt
            entry["completion_tokens"] += completion
            if cost is None:
                cost = _price(model, prompt, completion)
        elif failed and not usage:
            cost = Decimal(0)
        else:
            entry["missing_usage"].append(case_id)
        if cost is not None:
            costs.append(_amount(cost))
    entry["missing_results"] = sorted(set(entry["case_ids"]) - bodies.keys())
    if entry["actual_usd"] is None:
        if len(costs) == len(entry["case_ids"]):
            entry["actual_usd"] = sum(costs)
        elif (
            not router
            and not entry["missing_results"]
            and (totals := _tokens(batch_usage, responses="prompt_tokens" not in batch_usage))
            is not None
            and all(
                value >= entry[key]
                for key, value in zip(("prompt_tokens", "completion_tokens"), totals, strict=True)
            )
        ):
            entry["prompt_tokens"], entry["completion_tokens"] = totals
            entry["actual_usd"] = _price(model, *totals)
            entry["usage_source"] = "batch"
        else:
            entry["known_usd"] = sum(costs)
    return bodies


def _truncated(body: dict, responses: bool) -> bool:
    if responses and "choices" not in body:
        details = body.get("incomplete_details")
        return (
            body.get("status") == "incomplete"
            and isinstance(details, dict)
            and details.get("reason") == "max_output_tokens"
        )
    choices = body.get("choices")
    return (
        isinstance(choices, list)
        and bool(choices)
        and isinstance(choices[0], dict)
        and choices[0].get("finish_reason") == "length"
    )


def _failure_counts(batches) -> dict[str, int]:
    counts: dict[str, int] = {}
    for batch in batches:
        for reason in batch.get("failures", {}).values():
            counts[reason] = counts.get(reason, 0) + 1
    return dict(sorted(counts.items()))


def _message(body: dict, responses: bool) -> dict:
    if not responses or "output" not in body:
        # Read older OpenAI Chat Completions results during recovery.
        return body["choices"][0]["message"]
    items = body["output"]
    parts = [part for item in items if item["type"] == "message" for part in item["content"]]
    calls = [
        {"id": item["call_id"], "function": {"name": item["name"], "arguments": item["arguments"]}}
        for item in items
        if item["type"] == "function_call"
    ]
    refusal = any(part["type"] == "refusal" for part in parts)
    texts = [part["text"] for part in parts if part["type"] == "output_text"]
    return {
        "content": "".join(texts) if all(isinstance(text, str) for text in texts) else None,
        "refusal": refusal,
        "tool_calls": calls,
    }


def _follow_up(project, history, message, dispatch, events, *, responses, output, recorded=None):
    calls = message["tool_calls"]
    if not isinstance(calls, list) or len(calls) > 4:
        raise ValueError("invalid tool calls")
    if recorded is not None and len(recorded) != len(calls):
        raise ValueError("recorded tool results do not match the saved tool calls")
    if responses:
        if output is None:
            output = [
                {"type": "function_call", "call_id": call["id"], **call["function"]}
                for call in calls
            ]
        history.extend(
            {key: value for key, value in item.items() if key != "status"} for item in output
        )
    else:
        assistant = {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
        if "reasoning_details" in message:
            assistant["reasoning_details"] = message["reasoning_details"]
        history.append(assistant)
    results = []
    for index, call in enumerate(calls):
        function = call["function"]
        name = function["name"]
        args = json.loads(function["arguments"])
        if name not in ENGINE_TOOLS or not arguments_match(TOOLS_BY_NAME[name].input_schema, args):
            raise ValueError("unsupported tool or arguments")
        if recorded is None:
            _, result = dispatch(project, name, args)
        else:
            saved = recorded[index]
            if saved.get("id") != call.get("id") or saved.get("name") != name:
                raise ValueError("recorded tool result mismatch")
            result = saved["result"]
        events.append(name)
        results.append({"id": call["id"], "name": name, "result": result})
        if responses:
            history.append(
                {
                    "type": "function_call_output",
                    "call_id": call["id"],
                    "output": json.dumps(result),
                }
            )
        else:
            history.append(
                {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)}
            )
    return results


def _scoring_fields(answer: dict) -> dict:
    if answer.get("status") not in ("answered", "refused"):
        raise ValueError("invalid answer")
    # Keep only scoring fields. Free text, reasoning and provider errors stay out.
    result = {"status": answer["status"]}
    if isinstance(answer.get("acceptable"), bool):
        result["acceptable"] = answer["acceptable"]
    if isinstance(answer.get("move"), str) and re.fullmatch(
        "[a-h][1-8][a-h][1-8][qrbn]?", answer["move"]
    ):
        result["move"] = answer["move"]
    return result


def _json_objects(content: str):
    start = depth = 0
    quoted = escaped = False
    for index, char in enumerate(content):
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char in "{[":
            if depth == 0:
                start = index
            depth += 1
        elif char == '"' and depth:
            quoted = True
        elif char in "}]" and depth:
            depth -= 1
            if depth == 0 and content[start] == "{" and char == "}":
                yield content[start : index + 1]


def _answer(content, question_type: str) -> tuple[dict, str | None]:
    try:
        whole = json.loads(content)
    except json.JSONDecodeError:
        whole = None
    if isinstance(whole, dict):
        return _scoring_fields(whole), None
    if isinstance(content, str):
        field = "move" if question_type == "best_move" else "acceptable"
        for candidate in _json_objects(content):
            try:
                answer = _scoring_fields(json.loads(candidate))
            except ValueError:
                continue
            if answer["status"] == "refused" or field in answer:
                return answer, "json_with_extra_text"
    raise ValueError("invalid answer")


def _advance(
    project, entry, bodies, pending, answers, dispatch, cases, responses, replay_cases=None
):
    replay_cases = set() if replay_cases is None else set(replay_cases)
    follow_up = {}
    for case_id, messages in pending.items():
        if case_id not in bodies:
            follow_up[case_id] = messages
            continue
        replay = case_id in replay_cases
        if replay and case_id in entry.get("failures", {}):
            answers[case_id] = {"status": "refused"}
            continue
        body = bodies[case_id]
        failure = "request_failed"
        try:
            if body and _truncated(body, responses):
                failure = "truncated_max_tokens"
                raise ValueError
            message = _message(body, responses)
            if message.get("tool_calls"):
                if entry.get("error"):
                    follow_up[case_id] = messages
                    continue
                failure = "invalid_tool_call"
                if entry["arm"] == "no_engine" or entry["round"] == MAX_ROUNDS:
                    failure = "unexpected_tool" if entry["arm"] == "no_engine" else "round_limit"
                    raise ValueError
                recorded = (entry.get("tool_results") or {}).get(case_id) if replay else None
                reuse = isinstance(recorded, list)
                events = [] if reuse else entry.setdefault("tools", {}).setdefault(case_id, [])
                if not reuse:
                    events.clear()
                results = _follow_up(
                    project,
                    messages,
                    message,
                    dispatch,
                    events,
                    responses=responses,
                    output=body.get("output") if responses else None,
                    recorded=recorded if reuse else None,
                )
                if not reuse:
                    entry.setdefault("tool_results", {})[case_id] = results
                follow_up[case_id] = messages
            else:
                failure = "invalid_answer"
                if responses and "output" in body and message["refusal"]:
                    answers[case_id] = {"status": "refused"}
                    continue
                answer, note = _answer(message["content"], cases[case_id]["question_type"])
                answers[case_id] = answer
                if note:
                    entry.setdefault("parse_notes", {})[case_id] = note
        except Exception:
            answers[case_id] = {"status": "refused"}
            entry["failures"][case_id] = failure
    return follow_up


def _totals(batches):
    known = sum(
        (b["actual_usd"] if b["actual_usd"] is not None else b.get("known_usd", 0)) for b in batches
    )
    unknown = [b for b in batches if b["actual_usd"] is None]
    return {
        "prompt_tokens": sum(b["prompt_tokens"] for b in batches),
        "completion_tokens": sum(b["completion_tokens"] for b in batches),
        "actual_usd": None if unknown else known,
        "known_usd": known,
        "unknown_cost_reservation_usd": sum(b["reserved_usd"] for b in unknown),
    }


def _record_error(entry: dict, exc: Exception, reason="transport_or_result_failure"):
    entry.update(error=reason, error_class=type(exc).__name__)
    if (status := _http_status(exc)) is not None:
        entry["error_http_status"] = status


def _pricing(model: dict, arm: str | None = None) -> dict:
    priced = _priced(model, arm) if arm else model
    return {
        "input_usd_per_million": priced["input_usd_per_million"],
        "output_usd_per_million": priced["output_usd_per_million"],
        "price_checked_utc_date": model["price_checked_utc_date"],
        **(_arm_harness(model, arm) if arm else {}),
    }


def _new_entry(model, arm, number, pending, reserve):
    return {
        "arm": arm,
        "round": number,
        "case_ids": list(pending),
        "batch_id": None,
        "status": "submitting",
        "reserved_usd": reserve,
        "pricing": _pricing(model, arm),
        "actual_usd": None,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "missing_usage": [],
        "failures": {},
        "tools": {},
    }


def _collect(transport, model, entry):
    current = _new_entry(
        model, entry["arm"], entry["round"], entry["case_ids"], entry["reserved_usd"]
    )
    current.update(batch_id=entry["batch_id"], status=entry["status"], pricing=entry["pricing"])
    bodies = {}
    terminal = None
    try:
        batch = transport.poll(entry["batch_id"])
        current["status"] = batch["status"]
        if batch["status"] in TERMINAL_FAILURES:
            terminal = "batch_" + batch["status"]
        usage = batch.get("usage") or {}
        if model["provider"] == "openrouter" and usage.get("cost") is not None:
            current["actual_usd"] = _amount(usage["cost"])
        try:
            rows = transport.results(batch)
        except Exception as exc:
            if (status := _http_status(exc)) is not None:
                current["results_http_status"] = status
            raise
        bodies = _reconcile({**model, **entry["pricing"]}, current, rows, usage)
    except Exception as exc:
        _record_error(current, exc, terminal or "transport_or_result_failure")

    if current["actual_usd"] is None:
        if entry["actual_usd"] is not None:
            for key in ("actual_usd", "prompt_tokens", "completion_tokens"):
                current[key] = entry[key]
        else:
            current["known_usd"] = max(current.get("known_usd", 0), entry.get("known_usd", 0))
    if "error" not in current:
        if terminal:
            current["error"] = terminal
        elif current["actual_usd"] is None:
            current["error"] = "unknown_usage"
        elif current["missing_results"]:
            current["error"] = "missing_results"
    entry.clear()
    entry.update(current)
    return bodies


def _sync_call(transport, body):
    try:
        return transport.post("/chat/completions", body), None
    except Exception as exc:
        return None, exc


def _encrypted_entry(item):
    if (
        not isinstance(item, dict)
        or item.get("type") != "reasoning.encrypted"
        or not isinstance(item.get("data"), str)
        or (item.get("id") is not None and not isinstance(item["id"], str))
        or ("index" in item and not isinstance(item["index"], int | float))
        or ("format" in item and not isinstance(item["format"], str))
    ):
        return None
    return {key: item[key] for key in ("type", "data", "id", "index", "format") if key in item}


def _encrypted_reasoning(details):
    if not isinstance(details, list):
        return None
    kept = [_encrypted_entry(item) for item in details]
    if any(item is None for item in kept):
        return None
    return kept


def _opaque_reasoning_details(details):
    if not isinstance(details, list):
        return []
    return [kept for item in details if (kept := _encrypted_entry(item)) is not None]


def _strip_plaintext_reasoning(value):
    """Drop plaintext reasoning from every persisted structure."""
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if key in PLAINTEXT_REASONING_KEYS:
                continue
            if key == "reasoning_details":
                kept = _opaque_reasoning_details(item)
                if kept:
                    cleaned[key] = kept
                continue
            cleaned[key] = _strip_plaintext_reasoning(item)
        return cleaned
    if isinstance(value, list):
        return [_strip_plaintext_reasoning(item) for item in value]
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in "{[":
            try:
                parsed = json.loads(value)
            except ValueError:
                return value
            cleaned = _strip_plaintext_reasoning(parsed)
            if cleaned != parsed:
                return json.dumps(cleaned, separators=(",", ":"), ensure_ascii=False)
        return value
    return value


def _scalar_usage(usage):
    kept = {}
    if not isinstance(usage, dict):
        return kept
    for key in ("prompt_tokens", "completion_tokens", "cost"):
        value = usage.get(key)
        if key in usage and isinstance(value, int | float | str) and not isinstance(value, bool):
            kept[key] = value
    return kept


def _audited_tool_calls(raw_calls, replayable):
    calls = []
    if not isinstance(raw_calls, list):
        return calls
    for call in raw_calls:
        function = call.get("function") if isinstance(call, dict) else None
        if not isinstance(function, dict):
            continue
        call_id = call.get("id")
        name = function.get("name")
        arguments = function.get("arguments")
        kept_call = {
            "id": call_id if isinstance(call_id, str) else None,
            "type": "function",
            "function": {
                "name": name if isinstance(name, str) else None,
                "arguments": arguments if isinstance(arguments, str) else None,
            },
        }
        extra = call.get("extra_content")
        google = extra.get("google") if isinstance(extra, dict) else None
        signature = google.get("thought_signature") if isinstance(google, dict) else None
        if replayable and isinstance(signature, str):
            kept_call["extra_content"] = {"google": {"thought_signature": signature}}
        calls.append(kept_call)
    return calls


def _audit_sync_response(entry, body):
    """Store scoring fields and the opaque metadata needed for tool replay."""
    raw_choices = body.get("choices")
    choices = raw_choices if isinstance(raw_choices, list) else []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    raw_message = choice.get("message")
    message = raw_message if isinstance(raw_message, dict) else {}
    kept = {}
    content = message.get("content")
    if isinstance(content, str):
        kept["content"] = content
    raw_calls = message.get("tool_calls") or []
    replayable = True
    if raw_calls:
        details = _encrypted_reasoning(message.get("reasoning_details", []))
        replayable = details is not None and not any(
            isinstance(message.get(key), str) for key in ("reasoning", "reasoning_content")
        )
        if not replayable:
            entry["reasoning_replay"] = "restart"
        elif "reasoning_details" in message:
            kept["reasoning_details"] = details
    calls = _audited_tool_calls(raw_calls, replayable)
    if calls:
        kept["tool_calls"] = calls
    finish = choice.get("finish_reason")
    entry["response"] = _strip_plaintext_reasoning(
        {
            "choices": [
                {
                    "finish_reason": finish if isinstance(finish, str) else None,
                    "message": kept,
                }
            ],
            "usage": _scalar_usage(body.get("usage")),
        }
    )


def _settle_sync(model, entry, body, exc):
    if exc is not None:
        _record_error(entry, exc, "request_failed")
        status = _http_status(exc)
        # Only a clear 4xx releases the reservation. Timeouts, drops and 5xx may bill.
        entry["actual_usd"] = Decimal(0) if status is not None and 400 <= status < 500 else None
        entry["status"] = "failed"
        if entry["actual_usd"] is None:
            entry["error"] = "unknown_billing"
        return {}
    if not isinstance(body, dict):
        _record_error(entry, ValueError("invalid sync response"), "unknown_billing")
        entry["actual_usd"] = None
        entry["status"] = "failed"
        return {}
    try:
        _audit_sync_response(entry, body)
    except (TypeError, AttributeError, ValueError) as err:
        _record_error(entry, err, "unknown_usage")
        entry["actual_usd"] = None
        entry["status"] = "completed"
        return body
    try:
        usage = body.get("usage") or {}
        tokens = _tokens(usage)
        cost = usage.get("cost")
        billed = None if cost is None else _amount(cost)
    except (ValueError, InvalidOperation, TypeError, AttributeError) as err:
        _record_error(entry, err, "unknown_usage")
        entry["actual_usd"] = None
        entry["status"] = "completed"
        return body
    if tokens is None:
        entry["missing_usage"].append(entry["case_ids"][0])
        entry["error"] = "unknown_usage"
        entry["actual_usd"] = None
        entry["status"] = "completed"
        return body
    prompt, completion = tokens
    entry["prompt_tokens"] = prompt
    entry["completion_tokens"] = completion
    priced = {**model, **entry["pricing"]}
    entry["actual_usd"] = billed if billed is not None else _price(priced, prompt, completion)
    entry["status"] = "completed"
    return body


def _provider_batches(receipt, provider):
    return [
        batch
        for item in receipt["models"].values()
        if item["provider"] == provider
        for batch in item["batches"]
    ]


def _sync_can_submit(provider, batches, reserve, ready):
    if any(batch.get("error") == "unknown_billing" for batch in batches):
        provider["incomplete_reason"] = "unknown_billing"
        return False
    if any(
        batch["actual_usd"] is None and batch.get("status") not in {"submitting", "failed"}
        for batch in batches
    ):
        provider["incomplete_reason"] = "unknown_usage"
        return False
    if _committed(batches) + reserve > provider["cap_usd"]:
        if not ready:
            provider.update(stopped_by_cap=True, incomplete_reason="cap_reached")
        return False
    return True


def _sync_batch_id(model, arm, number, case_id, attempt):
    slug = model["model_id"].replace("/", "-").replace(".", "-")
    suffix = f"-a{attempt}" if attempt > 1 else ""
    return f"sync-{slug}-{arm}-r{number}-{case_id}{suffix}"


def _replay_sync_round(provider, pending, saved):
    bodies = {}
    for entry in saved:
        case_id = entry["case_ids"][0]
        if case_id not in pending:
            provider["incomplete_reason"] = "resume_case_mismatch"
            return None
        if entry.get("response") is not None:
            bodies[case_id] = entry["response"]
        elif entry.get("error"):
            bodies[case_id] = {}
        else:
            provider["incomplete_reason"] = "unconfirmed_submission"
            return None
    return bodies


def _legacy_sync_round(provider, model, pending, entry, recovered, attempts):
    if entry["batch_id"] is None:
        provider["incomplete_reason"] = "unconfirmed_submission"
        return None, True
    case_ids = {case_id for case_id in entry["case_ids"] if case_id not in attempts}
    if case_ids != pending.keys() - attempts.keys():
        provider["incomplete_reason"] = "resume_case_mismatch"
        return None, True
    bodies = {
        case_id: body
        for case_id, body in recovered[(model["provider"], entry["batch_id"])].items()
        if case_id in case_ids
    }
    if entry.get("error"):
        provider["incomplete_reason"] = entry["error"]
        return bodies, True
    return bodies, False


def _settle_sync_wave(model, provider, bodies, ready, results, checkpoint):
    for (entry, _body), (response, exc) in zip(ready, results, strict=True):
        try:
            bodies[entry["case_ids"][0]] = _settle_sync(model, entry, response, exc)
        except Exception as err:
            _record_error(entry, err, "unknown_usage")
            entry["actual_usd"] = None
            entry["status"] = "completed"
            if isinstance(response, dict) and "response" not in entry:
                _audit_sync_response(entry, response)
            bodies[entry["case_ids"][0]] = response if isinstance(response, dict) else {}
        status = entry.get("error_http_status")
        if status in {401, 402, 429}:
            provider["incomplete_reason"] = f"provider_http_{status}"
        elif entry.get("error") == "unknown_billing":
            provider["incomplete_reason"] = "unknown_billing"
        checkpoint()


def _fill_sync_todo(
    receipt, model, arm, number, pending, todo, bodies, transport, checkpoint, attempts
):
    provider = receipt["providers"][model["provider"]]
    while todo and not provider["incomplete_reason"]:
        ready = []
        while todo and len(ready) < SYNC_CONCURRENCY:
            case_id = todo[0]
            request = _requests(model, arm, {case_id: pending[case_id]})[0]
            reserve = _reservation(_priced(model, arm), [request])
            batches = _provider_batches(receipt, model["provider"])
            if not _sync_can_submit(provider, batches, reserve, ready):
                break
            todo.pop(0)
            entry = _new_entry(model, arm, number, [case_id], reserve)
            attempt = attempts.get(case_id, 1)
            entry["batch_id"] = _sync_batch_id(model, arm, number, case_id, attempt)
            if attempt > 1:
                entry["sync_attempt"] = attempt
            model["batches"].append(entry)
            ready.append((entry, request["body"]))
        if not ready:
            break
        checkpoint()
        with ThreadPoolExecutor(max_workers=SYNC_CONCURRENCY) as pool:
            futures = [pool.submit(_sync_call, transport, body) for _entry, body in ready]
            results = [future.result() for future in futures]
        _settle_sync_wave(model, provider, bodies, ready, results, checkpoint)
        if provider["known_usd"] > provider["cap_usd"]:
            provider.update(stopped_by_cap=True, incomplete_reason="cap_overrun")


def _copy_round_marks(model, arm, number, round_entry, attempts):
    for item in model["batches"]:
        if item["arm"] != arm or item["round"] != number:
            continue
        for case_id in item["case_ids"]:
            if item.get("sync_attempt", 1) != attempts.get(case_id, 1):
                continue
            if case_id in round_entry["failures"]:
                item["failures"][case_id] = round_entry["failures"][case_id]
            if case_id in round_entry.get("tools", {}):
                item.setdefault("tools", {})[case_id] = round_entry["tools"][case_id]
            if case_id in round_entry.get("tool_results", {}):
                item.setdefault("tool_results", {})[case_id] = round_entry["tool_results"][case_id]


def _round_marks(entries):
    marks = {"arm": None, "round": None, "tools": {}, "failures": {}, "tool_results": {}}
    for entry in entries:
        marks["failures"].update(entry.get("failures") or {})
        marks["tools"].update(entry.get("tools") or {})
        marks["tool_results"].update(entry.get("tool_results") or {})
    return marks


def _needs_follow_up(entry, case_id):
    body = entry.get("response")
    return (
        entry["round"] < MAX_ROUNDS
        and case_id not in entry.get("failures", {})
        and body is not None
        and not _truncated(body, False)
        and bool(_message(body, False).get("tool_calls"))
    )


def _saved_sync_attempts(entries):
    # Restart an unfinished case when any round in the current attempt cannot be replayed.
    by_case = {}
    for entry in entries:
        for case_id in entry["case_ids"]:
            by_case.setdefault(case_id, []).append(entry)

    attempts = {}
    for case_id, case_entries in by_case.items():
        attempt = max(entry.get("sync_attempt", 1) for entry in case_entries)
        current = [entry for entry in case_entries if entry.get("sync_attempt", 1) == attempt]
        latest = current[-1]
        if _needs_follow_up(latest, case_id) and any(
            entry.get("reasoning_replay") == "restart" for entry in current
        ):
            attempt += 1
        if attempt > 1:
            attempts[case_id] = attempt
    return attempts


def _run_sync_arm(
    project, receipt, model, arm, cases, reference, transport, dispatch, checkpoint, recovered
):
    provider = receipt["providers"][model["provider"]]
    pending = _initial_input(cases, arm)
    answers = {}
    arm_error = False
    reached = 0
    history = [entry for entry in model["batches"] if entry["arm"] == arm]
    attempts = _saved_sync_attempts(history)
    saved, legacy = {}, {}
    for entry in history:
        if entry["pricing"].get("api_harness") != "sync_chat_completions":
            legacy[entry["round"]] = entry
        elif entry.get("sync_attempt", 1) == attempts.get(entry["case_ids"][0], 1):
            saved.setdefault(entry["round"], []).append(entry)
    if any(entry.get("error") == "unknown_billing" for entry in history):
        provider["incomplete_reason"] = "unknown_billing"
    elif any(entry.get("error") == "unknown_usage" for entry in history):
        provider["incomplete_reason"] = "unknown_usage"
    for number in range(1, MAX_ROUNDS + 1):
        bodies = _replay_sync_round(provider, pending, saved.get(number, []))
        if bodies is None:
            arm_error = True
            break
        if number in legacy:
            legacy_bodies, failed = _legacy_sync_round(
                provider, model, pending, legacy[number], recovered, attempts
            )
            if legacy_bodies is None:
                arm_error = True
                break
            arm_error = arm_error or failed
            bodies.update(legacy_bodies)
        todo = [
            case_id
            for case_id in pending
            if case_id not in bodies and (number not in legacy or case_id in attempts)
        ]
        _fill_sync_todo(
            receipt, model, arm, number, pending, todo, bodies, transport, checkpoint, attempts
        )
        if provider["incomplete_reason"] and todo:
            break
        reached = number
        saved_round = [
            entry
            for entry in [*saved.get(number, []), *([legacy[number]] if number in legacy else [])]
        ]
        replay_cases = {
            case_id for entry in saved_round for case_id in entry["case_ids"] if case_id in bodies
        }
        round_entry = {"arm": arm, "round": number, "tools": {}, "failures": {}, "tool_results": {}}
        if replay_cases:
            round_entry.update(_round_marks(saved_round))
            round_entry.update(arm=arm, round=number)
        pending = _advance(
            project,
            round_entry,
            bodies,
            pending,
            answers,
            dispatch,
            cases,
            False,
            replay_cases=replay_cases,
        )
        _copy_round_marks(model, arm, number, round_entry, attempts)
        checkpoint()
        if provider["known_usd"] > provider["cap_usd"]:
            provider.update(stopped_by_cap=True, incomplete_reason="cap_overrun")
        if provider["incomplete_reason"] or not pending:
            break
    scored = [
        {**mq.score_case(cases[cid], answer, reference["cases"][cid]), "answer": answer}
        for cid, answer in answers.items()
    ]
    costs = [b["actual_usd"] for b in model["batches"] if b["arm"] == arm]
    if (
        not pending
        and not arm_error
        and not provider["incomplete_reason"]
        and costs
        and all(cost is not None for cost in costs)
    ):
        model["arms"][arm] = _summarize_arm(receipt, arm, scored, sum(costs), model)
    elif scored or reached or history or provider["incomplete_reason"]:
        model["arms"][arm] = {"complete": False, "rows": scored, "pending": list(pending)}
    checkpoint()


def _submit(transport, model, entry, requests, checkpoint):
    try:
        batch_id = transport.submit(model["model_id"], requests)
        if (
            not isinstance(batch_id, str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]+", batch_id)
            or transport.headers["Authorization"].removeprefix("Bearer ") in batch_id
        ):
            raise ValueError("invalid batch id")
    except Exception as exc:
        _record_error(entry, exc)
        return {}
    entry.update(batch_id=batch_id, status="submitted")
    checkpoint()
    return _collect(transport, model, entry)


def _run_arm(
    project, receipt, model, arm, cases, reference, transport, dispatch, checkpoint, recovered
):
    if _sync_arm(model, arm):
        _run_sync_arm(
            project,
            receipt,
            model,
            arm,
            cases,
            reference,
            transport,
            dispatch,
            checkpoint,
            recovered,
        )
        return
    provider = receipt["providers"][model["provider"]]
    saved = {entry["round"]: entry for entry in model["batches"] if entry["arm"] == arm}
    pending = _initial_input(cases, arm)
    answers = {}
    arm_error = False
    reached = 0
    for number in range(1, MAX_ROUNDS + 1):
        if number in saved:
            entry = saved[number]
            if entry["batch_id"] is None:
                break
            if set(entry["case_ids"]) != pending.keys():
                provider["incomplete_reason"] = "resume_case_mismatch"
                arm_error = True
                break
            bodies = recovered[(model["provider"], entry["batch_id"])]
            replay_cases = set(entry["case_ids"])
        else:
            if provider["incomplete_reason"]:
                break
            requests = _requests(model, arm, pending)
            reserve = _reservation(_priced(model, arm), requests)
            batches = [
                batch
                for item in receipt["models"].values()
                if item["provider"] == model["provider"]
                for batch in item["batches"]
            ]
            if any(batch["actual_usd"] is None for batch in batches):
                provider["incomplete_reason"] = "unknown_usage"
                break
            if _committed(batches) + reserve > provider["cap_usd"]:
                provider.update(stopped_by_cap=True, incomplete_reason="cap_reached")
                break
            entry = _new_entry(model, arm, number, pending, reserve)
            model["batches"].append(entry)
            checkpoint()
            bodies = _submit(transport, model, entry, requests, checkpoint)
            replay_cases = set()
        reached = number
        pending = _advance(
            project,
            entry,
            bodies,
            pending,
            answers,
            dispatch,
            cases,
            model["provider"] == "openai",
            replay_cases=replay_cases,
        )
        if entry.get("error"):
            provider["incomplete_reason"] = entry["error"]
            arm_error = True
        checkpoint()
        if provider["known_usd"] > provider["cap_usd"]:
            provider.update(stopped_by_cap=True, incomplete_reason="cap_overrun")
        if arm_error or not pending:
            break

    scored = [
        {**mq.score_case(cases[cid], answer, reference["cases"][cid]), "answer": answer}
        for cid, answer in answers.items()
    ]
    if not pending and not arm_error and reached >= max(saved, default=0):
        total = sum(b["actual_usd"] for b in model["batches"] if b["arm"] == arm)
        model["arms"][arm] = _summarize_arm(receipt, arm, scored, total, model)
    elif scored or reached or saved or provider["incomplete_reason"] == "cap_reached":
        model["arms"][arm] = {"complete": False, "rows": scored, "pending": list(pending)}
    checkpoint()


def _summarize_arm(receipt, arm, scored, total, model):
    harness = _arm_harness(model, arm)
    meta = {
        "arm": arm,
        "instructions_sha256": receipt["instructions"][arm],
        "cost_usd": float(total),
        **harness,
    }
    if receipt["pilot"]:
        metrics = mq.summarize(receipt, meta, scored, True)
    else:
        exposed = [row for row in scored if row["case_id"] in EXPOSED_PILOT_IDS]
        headline = [row for row in scored if row["case_id"] not in EXPOSED_PILOT_IDS]
        metrics = mq.summarize(receipt, meta, headline, True)
        excluded = {"rows", "kind", "instructions_sha256", "cost_usd", "cost_per_correct_answer"}
        for scope, rows in (("all_cases", scored), ("exposed_pilot", exposed)):
            metrics[scope] = {
                key: value
                for key, value in mq.summarize(receipt, {"arm": arm}, rows, True).items()
                if key not in excluded
            }
        metrics.update(headline_scope="unexposed_90", cost_per_correct_answer=None, rows=scored)
    metrics.update(kind=receipt["kind"], complete=True, **harness)
    metrics["cost_per_correct_price_tier"] = harness["price_tier"]
    return metrics


def _compare_cp_loss(left: dict, right: dict) -> dict:
    differences = [
        min(row["cp_loss"], mq.CLIP_CP) - min(right[cid]["cp_loss"], mq.CLIP_CP)
        for cid, row in sorted(left.items())
        if row["cp_loss"] is not None and right[cid]["cp_loss"] is not None
    ]
    n = len(differences)
    if not n:
        return {"pairs": 0, "mean_left_minus_right": None, "ci95": None}
    rng = Random(20261018)
    estimates = sorted(sum(rng.choices(differences, k=n)) / n for _ in range(2000))
    return {
        "pairs": n,
        "mean_left_minus_right": sum(differences) / n,
        "ci95": [estimates[math.floor(1999 * 0.025)], estimates[math.ceil(1999 * 0.975)]],
    }


def _comparisons(models: dict, case_scope: set[str]) -> list:
    complete = [
        (name, arm, metrics)
        for name, model in models.items()
        for arm, metrics in model["arms"].items()
        if metrics["complete"]
    ]
    comparisons = []
    for (left, a, x), (right, b, y) in combinations(complete, 2):
        if left != right and (
            a != b
            or (
                models[left]["tier"] != models[right]["tier"]
                and models[left]["vendor"] != models[right]["vendor"]
            )
        ):
            continue
        left_rows = {row["case_id"]: row for row in x["rows"] if row["case_id"] in case_scope}
        right_rows = {row["case_id"]: row for row in y["rows"] if row["case_id"] in case_scope}
        comparisons.append(
            {
                "left": [left, a],
                "right": [right, b],
                **exact_sign_test(
                    {cid: [row["in_tolerance"]] for cid, row in left_rows.items()},
                    {cid: [row["in_tolerance"]] for cid, row in right_rows.items()},
                ),
                "paired_centipawn_loss": _compare_cp_loss(left_rows, right_rows),
            }
        )
    return comparisons


def _providers(selected, caps, pilot, live):
    providers = {}
    for provider in sorted({spec.provider for spec in selected}):
        cap = caps[provider]
        if live and (not cap or not math.isfinite(cap) or cap <= 0):
            raise ValueError(f"live mode requires a positive --{provider}-cap-usd")
        if cap is not None and (not math.isfinite(cap) or cap <= 0):
            raise ValueError("caps must be positive and finite")
        if live and pilot and cap is not None and cap > PILOT_CAPS[provider]:
            raise ValueError(f"{provider} cap exceeds pilot limit")
        providers[provider] = {
            "cap_usd": None if cap is None else _amount(cap),
            "stopped_by_cap": False,
            "incomplete_reason": None,
        }
    return providers


def _transport(provider, http, sleep):
    key = os.getenv(provider.upper() + "_API_KEY", "").strip()
    if not key:
        raise ValueError(f"missing personal {provider} key")
    if provider == "openai":
        return OpenAIBatch(OPENAI, key, http, sleep)
    return OpenRouterBatch(ROUTER, key, http, sleep)


def _save(receipt, output):
    public = _strip_plaintext_reasoning(
        json.loads(json.dumps(receipt, default=float, allow_nan=False))
    )
    if not isinstance(public, dict):
        raise ValueError("receipt must be an object")
    if output is not None:
        tmp = output.with_suffix(".tmp-" + receipt["run_id"])
        tmp.write_text(json.dumps(public, indent=2) + "\n")
        tmp.replace(output)
    return public


def _preflight_engine(project: Path, fen: str) -> tuple[str, str]:
    config = project / "config/engine.json"
    if not config.is_file():
        raise ValueError(f"missing engine config {config}")
    try:
        _, engine_hash = _engine_binary(project)
    except ValueError as exc:
        raise ValueError(f"{config}: {exc}") from None
    if engine_hash != mq.PINNED_ENGINE_SHA256:
        raise ValueError(f"{config}: engine binary SHA-256 differs from the move-quality pin")

    pointer = project / "data/analytical-moves-current.json"
    try:
        identity = json.loads(pointer.read_text()).get("analytical_id")
        if isinstance(identity, str) and re.fullmatch(r"[0-9a-f]{24}", identity):
            snapshot = project / "data/analytical/published" / identity
            if not snapshot.is_dir():
                raise ValueError(f"missing analytical snapshot directory {snapshot}")
            manifest = json.loads((snapshot / "manifest.json").read_text())
            source_id = manifest.get("source_snapshot_id")
            if isinstance(source_id, str) and re.fullmatch(r"[0-9a-f]{24}", source_id):
                source = project / "data/published" / source_id / "manifest.json"
                if not source.is_file():
                    raise ValueError(f"missing analytical source manifest {source}")
        snapshot = current_snapshot(project)
    except Exception as exc:
        raise ValueError(f"checked analytical snapshot unavailable via {pointer}: {exc}") from None
    try:
        dataset_id, probe = run_killable_tool(project, "evaluate_position", {"fen": fen})
        if probe["engine"]["binary_sha256"] != engine_hash:
            raise ValueError("checked engine SHA-256 changed")
        if dataset_id != snapshot.name:
            raise ValueError("checked analytical snapshot changed")
    except Exception as exc:
        raise ValueError(
            f"checked engine probe failed for {config}: {type(exc).__name__}"
        ) from None
    return engine_hash, dataset_id


def _resume_models(models: list[str] | None, saved_models: list[str]) -> list[str]:
    if models is None:
        return saved_models
    requested = [spec.model_id for spec in _resolve_models(models)]
    if not set(requested) <= set(saved_models):
        raise ValueError("resume models must be in the source receipt")
    return requested


def _resolve_models(models: list[str] | None) -> list[Model]:
    selected = [
        spec
        for spec in MATRIX
        if models is None or spec.model_id in models or spec.catalog_id in models
    ]
    if not selected or (models is not None and len(selected) != len(models)):
        raise ValueError("select distinct models from ADR 0136")
    return selected


def _read_resume(resume, output, live, http):
    if not live:
        raise ValueError("--resume requires --live")
    if output is not None and output.resolve() == resume.resolve():
        raise ValueError("--resume requires a new output path")
    raw = resume.read_bytes()
    source = json.loads(raw)
    kinds = {"live"} if http is _http else {"live", "fixture"}
    if (
        not isinstance(source, dict)
        or source.get("schema_version") != "move-quality-batch-v1"
        or source.get("kind") not in kinds
        or not isinstance(source.get("models"), dict)
    ):
        raise ValueError("--resume requires a live move-quality batch receipt")
    if (
        source.get("resume_format") != RESUME_FORMAT
        or not isinstance(source.get("selected_models"), list)
        or not isinstance(source.get("all_models_complete"), bool)
    ):
        raise ValueError(
            "resume receipt predates the current format; start a new run instead of migrating it"
        )
    saved_output = source.get("max_output_tokens", 2048)
    if saved_output != OUTPUT:
        raise ValueError(
            f"resume receipt max_output_tokens {saved_output} differs from the current {OUTPUT}"
        )
    return source, {"path": str(resume.resolve()), "sha256": sha256(raw).hexdigest()}


def _restored_entry(old):
    pricing = old.get("pricing") or {}
    entry = {
        **old,
        "pricing": {
            **pricing,
            "input_usd_per_million": _amount(pricing["input_usd_per_million"]),
            "output_usd_per_million": _amount(pricing["output_usd_per_million"]),
        },
        "reserved_usd": _amount(old["reserved_usd"]),
        "actual_usd": None if old["actual_usd"] is None else _amount(old["actual_usd"]),
    }
    if "known_usd" in old:
        entry["known_usd"] = _amount(old["known_usd"])
    return entry


def _restore_batches(plans, source, ids):
    seen = set()
    for name, model in plans.items():
        past = source["models"][name]
        if (past["provider"], past["catalog_id"]) != (model["provider"], model["catalog_id"]):
            raise ValueError("resume model or provider mismatch")
        rounds = dict.fromkeys(INSTRUCTIONS, 0)
        sync_rounds = {}
        for old in past["batches"]:
            batch_id = old["batch_id"]
            # A pre-submit checkpoint without an ID may have reached the provider.
            arm, number = old["arm"], old["round"]
            case_ids = old["case_ids"]
            sync = (old.get("pricing") or {}).get("api_harness") == "sync_chat_completions"
            attempt = old.get("sync_attempt", 1)
            key = (model["provider"], name, batch_id) if sync else (model["provider"], batch_id)
            if (
                (
                    batch_id is not None
                    and (not re.fullmatch(r"[a-zA-Z0-9_-]+", batch_id) or key in seen)
                )
                or arm not in rounds
                or not 1 <= number <= MAX_ROUNDS
                or not isinstance(attempt, int)
                or attempt < 1
                or not case_ids
                or len(case_ids) != len(set(case_ids))
                or not set(case_ids).issubset(ids)
                or (sync and len(case_ids) != 1)
                or (
                    not sync
                    and (
                        attempt != 1
                        or number != rounds[arm] + 1
                        or (number == 1 and set(case_ids) != set(ids))
                    )
                )
            ):
                raise ValueError("invalid saved batch in resume receipt")
            if sync:
                case_key = (arm, case_ids[0])
                previous = sync_rounds.get(case_key)
                if attempt == 1:
                    valid = rounds[arm] <= number <= rounds[arm] + 1 and (
                        previous is None or previous == (attempt, number - 1)
                    )
                elif number == 1:
                    valid = previous is not None and previous[0] == attempt - 1
                else:
                    valid = previous == (attempt, number - 1)
                if not valid:
                    raise ValueError("invalid saved sync attempt in resume receipt")
                sync_rounds[case_key] = (attempt, number)
            if attempt == 1:
                rounds[arm] = max(rounds[arm], number)
            if batch_id is not None:
                seen.add(key)
            pricing = old.get("pricing") or _pricing(past)
            model["batches"].append(_restored_entry({**old, "pricing": pricing}))


def _saved_submission_unconfirmed(entry):
    return entry.get("batch_id") is None or (
        (entry.get("pricing") or {}).get("api_harness") == "sync_chat_completions"
        and entry.get("response") is None
        and not entry.get("error")
    )


def _carry_omitted_models(receipt, source):
    receipt["active_models"] = receipt["selected_models"]
    for name, past in source["models"].items():
        if name in receipt["models"]:
            continue
        carried = copy.deepcopy(past)
        provider_name = past["provider"]
        if provider_name not in receipt["providers"]:
            previous = source.get("providers", {}).get(provider_name, {"incomplete_reason": None})
            receipt["providers"][provider_name] = copy.deepcopy(previous)
        provider = receipt["providers"][provider_name]
        for old in carried.get("batches", []):
            if _saved_submission_unconfirmed(old):
                provider["incomplete_reason"] = "unconfirmed_submission"
            elif old.get("error") == "unknown_billing":
                provider["incomplete_reason"] = "unknown_billing"
            elif old.get("error") == "unknown_usage" or (
                old.get("actual_usd") is None and old.get("status") not in {"submitting", "failed"}
            ):
                provider["incomplete_reason"] = "unknown_usage"
            pricing = old.get("pricing") or {}
            if "input_usd_per_million" in pricing:
                pricing["input_usd_per_million"] = _amount(pricing["input_usd_per_million"])
                pricing["output_usd_per_million"] = _amount(pricing["output_usd_per_million"])
            old["pricing"] = pricing
            old["reserved_usd"] = _amount(old["reserved_usd"])
            if "known_usd" in old:
                old["known_usd"] = _amount(old["known_usd"])
            if old.get("actual_usd") is not None:
                old["actual_usd"] = _amount(old["actual_usd"])
        receipt["models"][name] = carried


def run(
    project: Path,
    *,
    pilot: bool = False,
    pilot_fresh: bool = False,
    resume: Path | None = None,
    models: list[str] | None = None,
    live: bool = False,
    openrouter_cap_usd: float | None = None,
    openai_cap_usd: float | None = None,
    acknowledge_personal_account: bool = False,
    offline_prices: bool = False,
    openai_price_checked_utc_date: str = CHECKED_DATE,
    output: Path | None = None,
    fetcher: Callable = fetch_prices,
    http: Callable = _http,
    sleep: Callable = time.sleep,
    dispatch: Callable = run_killable_tool,
) -> dict:
    if pilot and pilot_fresh:
        raise ValueError("choose only one pilot set")
    pilot_set = "fresh" if pilot_fresh else "original" if pilot else None
    source = resumed_from = None
    if resume is not None:
        source, resumed_from = _read_resume(resume, output, live, http)
        saved_set = source.get("pilot_set", "original" if source["pilot"] else None)
        if pilot_set is not None and pilot_set != saved_set:
            raise ValueError("resume pilot selection differs from the source receipt")
        if saved_set not in (None, "original", "fresh"):
            raise ValueError("resume uses the model and pilot scope from the source receipt")
        models = _resume_models(models, list(source["models"]))
        pilot_set = saved_set
    selected = _resolve_models(models)
    now = datetime.now(UTC)
    today = now.date().isoformat()
    caps = {"openai": openai_cap_usd, "openrouter": openrouter_cap_usd}
    if live and not acknowledge_personal_account:
        raise ValueError("live mode requires --acknowledge-personal-account")
    if live and offline_prices:
        raise ValueError("--offline-prices is for dry runs only")
    providers = _providers(selected, caps, pilot_set is not None, live)
    if live and "openai" in providers and openai_price_checked_utc_date != today:
        raise ValueError("recheck OpenAI Batch rates and supply --openai-price-checked-utc-date")

    manifest, frozen = mq.load_cases(project)
    reference = mq.load_reference(project)
    if reference is None or reference["case_set_sha256"] != manifest["case_set_sha256"]:
        raise ValueError("missing or mismatched frozen reference")
    instructions = {key: mq.instructions_sha256(value) for key, value in INSTRUCTIONS.items()}
    if instructions != manifest["instructions"]:
        raise ValueError("move-quality instructions changed")
    ids = _case_ids(frozen, pilot_set)
    cases = {case["id"]: case for case in frozen if case["id"] in ids}
    if source is not None and (
        source.get("case_ids") != ids
        or source.get("instructions") != instructions
        or any(
            source.get(field) != manifest[field]
            for field in ("case_set_sha256", "case_file_sha256", "reference_sha256")
        )
    ):
        raise ValueError("resume receipt differs from the selected frozen cases or instructions")
    engine_hash = analytical_id = None
    if live and dispatch is run_killable_tool:
        engine_hash, analytical_id = _preflight_engine(project, frozen[0]["fen"])
        if source is not None and source.get("analytical_id", analytical_id) != analytical_id:
            raise ValueError(
                "resume requires the analytical snapshot recorded in the source receipt"
            )
    plans = _plans(selected, cases, offline_prices, fetcher, openai_price_checked_utc_date, today)
    if source is not None:
        _restore_batches(plans, source, ids)
    for name, provider in providers.items():
        provider_models = [plan for plan in plans.values() if plan["provider"] == name]
        estimate = sum(plan["estimated_usd"] for plan in provider_models)
        largest = max(_largest_batch(plan, cases) for plan in provider_models)
        provider["estimated_usd"] = estimate
        provider["largest_batch_usd"] = largest
        cap = provider["cap_usd"]
        provider["start_allowed"] = None if cap is None else largest <= cap
        if live and source is None and provider["start_allowed"] is False:
            raise ValueError(f"{name} largest batch reservation ${largest} exceeds cap")

    receipt = {
        "schema_version": "move-quality-batch-v1",
        "resume_format": RESUME_FORMAT,
        "run_id": uuid4().hex,
        "started_utc": now.isoformat(),
        "api_harness": (
            "mixed"
            if any(spec.model_id.startswith("google/") for spec in selected)
            else "batch_api"
        ),
        "kind": "dry_run" if not live else ("live" if http is _http else "fixture"),
        "pilot": pilot_set is not None,
        "pilot_set": pilot_set,
        "exposed_pilot_ids": list(EXPOSED_PILOT_IDS),
        "case_ids": ids,
        "case_set_sha256": manifest["case_set_sha256"],
        "case_file_sha256": manifest["case_file_sha256"],
        "reference_sha256": manifest["reference_sha256"],
        "instructions": instructions,
        "rubric_version": mq.RUBRIC_VERSION,
        "offline_prices": offline_prices,
        "acknowledge_personal_account": acknowledge_personal_account,
        "reasoning_effort": "medium",
        "max_output_tokens": OUTPUT,
        "failure_counts": {},
        "expected_prompt_tokens": PROMPT,
        "expected_rounds": {"no_engine": 1, "with_engine": 2},
        "max_rounds": MAX_ROUNDS,
        "providers": providers,
        "models": plans,
        "selected_models": list(plans),
        "complete": False,
        "all_models_complete": False,
        "paired_sign_tests": [],
    }
    if live and output is None:
        output = project / "work" / f"move-quality-{receipt['run_id']}.json"
    if resumed_from is not None:
        receipt["resumed_from"] = resumed_from
    if engine_hash is not None:
        receipt.update(engine_sha256=engine_hash, analytical_id=analytical_id)
    transports = {name: _transport(name, http, sleep) for name in providers} if live else {}
    if source is not None:
        _carry_omitted_models(receipt, source)

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.touch(exist_ok=False)
    if not live:
        return _save(receipt, output)

    return _execute(project, receipt, output, cases, reference, transports, dispatch)


def _execute(project, receipt, output, cases, reference, transports, dispatch):
    plans, providers = receipt["models"], receipt["providers"]

    def checkpoint():
        for model in plans.values():
            model.update(_totals(model["batches"]))
            model["failure_counts"] = _failure_counts(model["batches"])
        for name, provider in providers.items():
            batches = _provider_batches(receipt, name)
            provider.update(_totals(batches))
            provider["failure_counts"] = _failure_counts(batches)
        receipt["failure_counts"] = _failure_counts(
            [batch for model in plans.values() for batch in model["batches"]]
        )
        _save(receipt, output)

    checkpoint()
    recovered = {}
    active = receipt["selected_models"]
    for name in active:
        model = plans[name]
        provider = model["provider"]
        for entry in model["batches"]:
            if _saved_submission_unconfirmed(entry):
                providers[provider]["incomplete_reason"] = "unconfirmed_submission"
                continue
            if entry.get("pricing", {}).get("api_harness") == "sync_chat_completions":
                if entry.get("error") == "unknown_billing":
                    providers[provider]["incomplete_reason"] = "unknown_billing"
                elif entry.get("error") == "unknown_usage" or (
                    entry.get("response") is not None and entry["actual_usd"] is None
                ):
                    providers[provider]["incomplete_reason"] = "unknown_usage"
                continue
            recovered[(provider, entry["batch_id"])] = _collect(transports[provider], model, entry)
            if entry.get("error"):
                providers[provider]["incomplete_reason"] = entry["error"]
            checkpoint()
        if providers[provider]["known_usd"] > providers[provider]["cap_usd"]:
            providers[provider].update(stopped_by_cap=True, incomplete_reason="cap_overrun")

    for model_name in active:
        model = plans[model_name]
        name = model["provider"]
        for arm in INSTRUCTIONS:
            _run_arm(
                project,
                receipt,
                model,
                arm,
                cases,
                reference,
                transports[name],
                dispatch,
                checkpoint,
                recovered,
            )
    completed = {
        name
        for name, model in plans.items()
        if all(model["arms"].get(arm, {}).get("complete") for arm in INSTRUCTIONS)
        and providers[model["provider"]]["incomplete_reason"] is None
    }
    receipt["complete"] = completed.issuperset(active)
    receipt["all_models_complete"] = completed == plans.keys() and all(
        provider["incomplete_reason"] is None for provider in providers.values()
    )
    if not receipt["pilot"]:
        all_cases = set(cases)
        receipt["paired_sign_tests"] = _comparisons(plans, all_cases.difference(EXPOSED_PILOT_IDS))
        receipt["paired_sign_tests_all_cases"] = _comparisons(plans, all_cases)
    return _save(receipt, output)
