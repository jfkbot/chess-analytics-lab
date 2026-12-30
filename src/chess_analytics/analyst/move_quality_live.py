"""Budgeted move_quality_v1 Batch API experiment (ADR 0136)."""

from __future__ import annotations

import json
import math
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from http.client import HTTPSConnection
from itertools import combinations
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from chess_analytics.analyst import move_quality as mq
from chess_analytics.analyst.core import run_killable_tool
from chess_analytics.analyst.live_stats import exact_sign_test
from chess_analytics.analyst.tool_catalog import TOOLS_BY_NAME, arguments_match

CHECKED_DATE = "2026-12-30"
PROMPT = 1500
OUTPUT = 2048
MAX_ROUNDS = 4
ENDPOINT = "/v1/chat/completions"
ROUTER = "https://openrouter.ai/api/v1"
OPENAI = "https://api.openai.com/v1"
PILOT_CAPS = {"openrouter": 3, "openai": 2}
TERMINAL_FAILURES = {"failed", "expired", "cancelled"}
INSTRUCTIONS = {"no_engine": mq.NO_ENGINE_INSTRUCTIONS, "with_engine": mq.WITH_ENGINE_INSTRUCTIONS}
ENGINE_TOOLS = ("evaluate_position", "compare_candidate_moves")
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": TOOLS_BY_NAME[name].description,
            "parameters": TOOLS_BY_NAME[name].input_schema,
        },
    }
    for name in ENGINE_TOOLS
]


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


class BatchHttpError(OSError):
    """Non-2xx batch HTTP response. The message stays generic so secrets stay out."""

    def __init__(self, status: int):
        super().__init__("batch HTTP failure")
        self.status = status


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


def _model_plan(spec: Model, count: int, date: str, catalog: dict | None) -> dict:
    incoming, outgoing = _amount(spec.input_rate), _amount(spec.output_rate)
    if spec.provider == "openrouter" and catalog is not None:
        price = catalog[spec.catalog_id]
        incoming = _amount(price["prompt"]) * 1_000_000
        outgoing = _amount(price["completion"]) * 1_000_000
        if not incoming or not outgoing or _amount(price.get("request", 0)):
            raise ValueError("unsupported batch pricing")
    model = {
        "model_id": spec.model_id,
        "catalog_id": spec.catalog_id,
        "tier": spec.tier,
        "vendor": spec.model_id.partition("/")[0] if spec.provider == "openrouter" else "openai",
        "provider": spec.provider,
        "api_harness": "batch_api",
        "price_checked_utc_date": date,
        "input_usd_per_million": incoming,
        "output_usd_per_million": outgoing,
        "arms": {},
        "batches": [],
    }
    model["estimated_usd"] = 3 * count * _price(model, PROMPT, OUTPUT)
    return model


def _plans(selected, count, offline, fetcher, openai_date, today):
    try:
        catalog = None
        if not offline and any(spec.provider == "openrouter" for spec in selected):
            catalog = {item["id"]: item["pricing"] for item in fetcher()["data"]}
        return {
            spec.model_id: _model_plan(
                spec,
                count,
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

    def get(self, path):
        return json.loads(self.http("GET", self.base + path, self.headers, None))

    def post(self, path, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers = {**self.headers, "Content-Type": content_type}
        return json.loads(self.http("POST", self.base + path, headers, data))

    def poll(self, batch_id: str) -> dict:
        # Vertex can take up to 96 hours.
        for _ in range(6000):
            batch = self.get("/batches/" + batch_id)
            if batch["status"] in {"completed", "failed", "expired", "cancelled"}:
                return batch
            self.sleep(60)
        raise TimeoutError("batch polling limit")


class OpenRouterBatch(BatchTransport):
    def submit(self, model_id: str, requests: list[dict]) -> str:
        # The streaming parser needs both fields before the first request.
        return self.post(
            "/batches",
            {
                "endpoint": ENDPOINT,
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
    def submit(self, model_id: str, requests: list[dict]) -> str:
        lines = [
            json.dumps(
                {
                    "custom_id": row["custom_id"],
                    "method": "POST",
                    "url": ENDPOINT,
                    "body": {"model": model_id, **row["body"]},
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
                "endpoint": ENDPOINT,
                "completion_window": "24h",
            },
        )["id"]

    def results(self, batch: dict) -> list[dict]:
        rows = []
        for field in ("output_file_id", "error_file_id"):
            if file_id := batch.get(field):
                url = f"{self.base}/files/{file_id}/content"
                data = self.http("GET", url, self.headers, None)
                rows.extend(json.loads(line) for line in data.splitlines() if line.strip())
        return rows


def _requests(provider: str, arm: str, pending: dict) -> list[dict]:
    options = (
        {"reasoning": {"effort": "medium"}, "max_tokens": OUTPUT}
        if provider == "openrouter"
        else {"reasoning_effort": "medium", "max_completion_tokens": OUTPUT}
    )
    if arm == "with_engine":
        options["tools"] = TOOLS
    return [
        {"custom_id": case_id, "body": {"messages": messages, **options}}
        for case_id, messages in pending.items()
    ]


def _reservation(model, requests):
    # Reserve more for long histories, including the serialized tool schemas.
    prompt = sum(max(PROMPT, len(json.dumps(row["body"]).encode()) + 128) for row in requests)
    return _price(model, prompt, len(requests) * OUTPUT)


def _tokens(usage: dict) -> tuple[int, int]:
    prompt, completion = usage["prompt_tokens"], usage["completion_tokens"]
    if any(type(n) is not int or n < 0 for n in (prompt, completion)):
        raise ValueError("invalid usage")
    return prompt, completion


def _reconcile(model: dict, entry: dict, rows: list[dict]) -> dict:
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
        bodies[case_id] = (
            body if not row.get("error") and response.get("status_code", 200) == 200 else {}
        )
        usage = body.get("usage") or {}
        cost = usage.get("cost") if router else None
        if "prompt_tokens" in usage and "completion_tokens" in usage:
            prompt, completion = _tokens(usage)
            entry["prompt_tokens"] += prompt
            entry["completion_tokens"] += completion
            if cost is None:
                cost = _price(model, prompt, completion)
        else:
            entry["missing_usage"].append(case_id)
        if cost is not None:
            costs.append(_amount(cost))
    if entry["actual_usd"] is None:
        if len(costs) == len(entry["case_ids"]):
            entry["actual_usd"] = sum(costs)
        else:
            entry["known_usd"] = sum(costs)
    entry["missing_results"] = sorted(set(entry["case_ids"]) - bodies.keys())
    return bodies


def _follow_up(project, messages, message, dispatch, events):
    calls = message["tool_calls"]
    if not isinstance(calls, list) or len(calls) > 4:
        raise ValueError("invalid tool calls")
    assistant = {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
    if "reasoning_details" in message:
        assistant["reasoning_details"] = message["reasoning_details"]
    messages.append(assistant)
    for call in calls:
        function = call["function"]
        name = function["name"]
        args = json.loads(function["arguments"])
        if name not in ENGINE_TOOLS or not arguments_match(TOOLS_BY_NAME[name].input_schema, args):
            raise ValueError("unsupported tool or arguments")
        _, result = dispatch(project, name, args)
        events.append(name)
        messages.append(
            {
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result),
            }
        )


def _answer(message: dict) -> dict:
    answer = json.loads(message["content"])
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


def _advance(project, entry, bodies, pending, answers, dispatch):
    follow_up = {}
    for case_id, messages in pending.items():
        if case_id not in bodies:
            follow_up[case_id] = messages
            continue
        body = bodies[case_id]
        failure = "request_failed"
        try:
            message = body["choices"][0]["message"]
            if message.get("tool_calls"):
                if entry.get("error"):
                    follow_up[case_id] = messages
                    continue
                failure = "invalid_tool_call"
                if entry["arm"] == "no_engine" or entry["round"] == MAX_ROUNDS:
                    failure = "unexpected_tool" if entry["arm"] == "no_engine" else "round_limit"
                    raise ValueError
                events = entry["tools"][case_id] = []
                _follow_up(project, messages, message, dispatch, events)
                follow_up[case_id] = messages
            else:
                failure = "invalid_answer"
                answers[case_id] = _answer(message)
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


def _submit(transport, model, entry, requests, checkpoint):
    try:
        batch_id = transport.submit(model["model_id"], requests)
        if (
            not isinstance(batch_id, str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]+", batch_id)
            or transport.headers["Authorization"].removeprefix("Bearer ") in batch_id
        ):
            raise ValueError("invalid batch id")
        entry.update(batch_id=batch_id, status="submitted")
        checkpoint()
        batch = transport.poll(batch_id)
        entry["status"] = batch["status"]
        if model["provider"] == "openrouter":
            total = (batch.get("usage") or {}).get("cost")
            if total is not None:
                entry["actual_usd"] = _amount(total)
        try:
            rows = transport.results(batch)
        except Exception as exc:
            # A terminal failed/expired/cancelled batch keeps that status even if
            # the results fetch itself returns non-2xx. Still halt; never retry.
            if (http_status := getattr(exc, "status", None)) is not None:
                entry["results_http_status"] = http_status
            if batch["status"] in TERMINAL_FAILURES:
                entry["error"] = "batch_" + batch["status"]
                return {}
            raise
        bodies = _reconcile(model, entry, rows)
    except Exception:
        entry["error"] = "transport_or_result_failure"
        return {}
    if batch["status"] != "completed":
        entry["error"] = "batch_" + batch["status"]
    elif entry["actual_usd"] is None:
        entry["error"] = "unknown_usage"
    elif entry["missing_results"]:
        entry["error"] = "missing_results"
    return bodies


def _run_arm(project, receipt, model, arm, cases, reference, transport, dispatch, checkpoint):
    provider = receipt["providers"][model["provider"]]
    pending = {
        case_id: [
            {"role": "system", "content": INSTRUCTIONS[arm]},
            {"role": "user", "content": case["question"]},
        ]
        for case_id, case in cases.items()
    }
    answers = {}
    for number in range(1, MAX_ROUNDS + 1):
        requests = _requests(model["provider"], arm, pending)
        reserve = _reservation(model, requests)
        spent = provider["actual_usd"]
        if spent >= provider["cap_usd"] or spent + reserve > provider["cap_usd"]:
            provider.update(stopped_by_cap=True, incomplete_reason="cap")
            break
        entry = {
            "arm": arm,
            "round": number,
            "case_ids": list(pending),
            "batch_id": None,
            "status": "submitting",
            "reserved_usd": reserve,
            "actual_usd": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "missing_usage": [],
            "failures": {},
            "tools": {},
        }
        model["batches"].append(entry)
        checkpoint()
        bodies = _submit(transport, model, entry, requests, checkpoint)
        pending = _advance(project, entry, bodies, pending, answers, dispatch)
        if entry.get("error"):
            provider["incomplete_reason"] = entry["error"]
        if entry["actual_usd"] is not None and spent + entry["actual_usd"] > provider["cap_usd"]:
            provider.update(stopped_by_cap=True, incomplete_reason="cap_overrun")
        checkpoint()
        if provider["incomplete_reason"] or not pending:
            break

    scored = [
        {**mq.score_case(cases[cid], answer, reference["cases"][cid]), "answer": answer}
        for cid, answer in answers.items()
    ]
    if len(scored) == len(cases) and not provider["incomplete_reason"]:
        total = sum(b["actual_usd"] for b in model["batches"] if b["arm"] == arm)
        meta = {
            "arm": arm,
            "instructions_sha256": receipt["instructions"][arm],
            "cost_usd": float(total),
        }
        metrics = mq.summarize(receipt, meta, scored, True)
        metrics.update(kind=receipt["kind"], complete=True)
        model["arms"][arm] = metrics
    else:
        model["arms"][arm] = {"complete": False, "rows": scored, "pending": list(pending)}
    checkpoint()


def _comparisons(models: dict) -> list:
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
        comparisons.append(
            {
                "left": [left, a],
                "right": [right, b],
                **exact_sign_test(
                    {row["case_id"]: [row["correct"]] for row in x["rows"]},
                    {row["case_id"]: [row["correct"]] for row in y["rows"]},
                ),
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
    public = json.loads(json.dumps(receipt, default=float, allow_nan=False))
    if output is not None:
        tmp = output.with_suffix(".tmp-" + receipt["run_id"])
        tmp.write_text(json.dumps(public, indent=2) + "\n")
        tmp.replace(output)
    return public


def run(
    project: Path,
    *,
    pilot: bool = False,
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
    selected = [
        spec
        for spec in MATRIX
        if models is None or spec.model_id in models or spec.catalog_id in models
    ]
    if not selected or (models is not None and len(selected) != len(models)):
        raise ValueError("select distinct models from ADR 0136")
    now = datetime.now(UTC)
    today = now.date().isoformat()
    caps = {"openai": openai_cap_usd, "openrouter": openrouter_cap_usd}
    providers = _providers(selected, caps, pilot, live)
    if live and not acknowledge_personal_account:
        raise ValueError("live mode requires --acknowledge-personal-account")
    if live and offline_prices:
        raise ValueError("--offline-prices is for dry runs only")
    if live and "openai" in providers and openai_price_checked_utc_date != today:
        raise ValueError("recheck OpenAI Batch rates and supply --openai-price-checked-utc-date")

    manifest, frozen = mq.load_cases(project)
    reference = mq.load_reference(project)
    if reference is None or reference["case_set_sha256"] != manifest["case_set_sha256"]:
        raise ValueError("missing or mismatched frozen reference")
    instructions = {key: mq.instructions_sha256(value) for key, value in INSTRUCTIONS.items()}
    if instructions != manifest["instructions"]:
        raise ValueError("move-quality instructions changed")
    ids = select_pilot_cases(frozen) if pilot else [case["id"] for case in frozen]
    cases = {case["id"]: case for case in frozen if case["id"] in ids}
    plans = _plans(
        selected, len(ids), offline_prices, fetcher, openai_price_checked_utc_date, today
    )
    for name, provider in providers.items():
        estimate = sum(m["estimated_usd"] for m in plans.values() if m["provider"] == name)
        provider["estimated_usd"] = estimate
        if live and estimate > provider["cap_usd"]:
            raise ValueError(f"{name} preflight estimate ${estimate} exceeds cap")

    receipt = {
        "schema_version": "move-quality-batch-v1",
        "run_id": uuid4().hex,
        "started_utc": now.isoformat(),
        "api_harness": "batch_api",
        "kind": "dry_run" if not live else ("live" if http is _http else "fixture"),
        "pilot": pilot,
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
        "expected_prompt_tokens": PROMPT,
        "expected_rounds": {"no_engine": 1, "with_engine": 2},
        "max_rounds": MAX_ROUNDS,
        "providers": providers,
        "models": plans,
        "complete": False,
        "paired_sign_tests": [],
    }
    if live and output is None:
        output = project / "work" / f"move-quality-{receipt['run_id']}.json"
    transports = {name: _transport(name, http, sleep) for name in providers} if live else {}
    if live and dispatch is run_killable_tool:
        # Verify the configured engine and local snapshot before spending.
        try:
            _, probe = dispatch(project, "evaluate_position", {"fen": frozen[0]["fen"]})
            receipt["engine_sha256"] = probe["engine"]["binary_sha256"]
        except Exception:
            raise ValueError(
                "checked engine unavailable, check the local snapshot and config"
            ) from None

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.touch(exist_ok=False)
    if not live:
        return _save(receipt, output)

    def checkpoint():
        for model in plans.values():
            model.update(_totals(model["batches"]))
        for name, provider in providers.items():
            provider.update(
                _totals(
                    [
                        batch
                        for m in plans.values()
                        if m["provider"] == name
                        for batch in m["batches"]
                    ]
                )
            )
        _save(receipt, output)

    checkpoint()
    for model in plans.values():
        name = model["provider"]
        for arm in INSTRUCTIONS:
            if providers[name]["incomplete_reason"]:
                break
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
            )
    receipt["complete"] = all(p["incomplete_reason"] is None for p in providers.values())
    receipt["paired_sign_tests"] = _comparisons(plans)
    return _save(receipt, output)
