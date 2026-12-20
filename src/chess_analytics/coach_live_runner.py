"""Meter injected coach turns and write a separate receipt and trace per run."""

import json
import math
import os
import re
import subprocess
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from chess_analytics.analyst.live_runner import recorded_rates
from chess_analytics.analyst.model_catalog import (
    GROK_MODEL_ID,
    REASONING_RESERVE_TOKENS,
    XAI_KEY_ENV,
    prompt_token_ceiling,
)
from chess_analytics.analyst.preflight import DEFAULT_MAX_OUTPUT_TOKENS
from chess_analytics.analyst.pricing import KEY_ENV
from chess_analytics.coach.budget import FIRST_LIVE_COACH_CAP_USD, FIRST_LIVE_COACH_MODEL
from chess_analytics.coach.loop import LoopResult, run_coach_loop
from chess_analytics.coach.loop_instructions import (
    COACH_LOOP_INSTRUCTIONS,
    loop_instructions_sha256,
)
from chess_analytics.coach.tools import CoachTools
from chess_analytics.coach.transport import ModelTransport, TurnRequest, TurnResponse
from chess_analytics.coach_live_transport import live_coach_factory, require_live_key
from chess_analytics.common import digest, hash_json
from chess_analytics.trace import DeterministicIdGenerator, TraceWriter, write_trace_jsonl

_SECRET = re.compile(
    r"sk-|xai-|authorization|bearer\b|api[\W_]*key|password|secret|credentials?|"
    r"(?<![\w.])/\S|[a-z]:[\\/]|\\\\",
    re.I,
)
_UNSAFE_KEY = re.compile(r"auth|token|cookie|private|passwd|pwd", re.I)
_TOKENS = ("input_tokens", "output_tokens")
_CACHED = "cached_tokens"


def _scrub(value: Any) -> Any:
    if isinstance(value, str) and _SECRET.search(value):
        return "[redacted]"
    if isinstance(value, dict):
        return {
            k: _scrub(v)
            for k, v in value.items()
            if not (_SECRET.search(k) or _UNSAFE_KEY.search(k))
        }
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def _redact_error(exc: BaseException) -> str:
    message = f"{type(exc).__name__}: {exc}"
    for name in (KEY_ENV, XAI_KEY_ENV):
        key = os.environ.get(name)
        if key:
            message = message.replace(key, "[redacted]")
    return message


def _git_sha(repo: Path) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _case_fields(case) -> tuple[str, str]:
    def get(key):
        return case.get(key) if isinstance(case, dict) else getattr(case, key, None)

    case_id, question = get("id"), get("question")
    if not all(isinstance(s, str) and s.strip() for s in (case_id, question)):
        raise ValueError("case id and question required")
    return _scrub(case_id), str(question)


class _BudgetStopError(Exception):
    """No further turns can be funded."""


@dataclass
class _Budget:
    model: str
    cap: Decimal
    live: bool
    rates: dict
    spent: Decimal = Decimal(0)
    held: Decimal = Decimal(0)
    stopped: bool = False

    def price(self, incoming: int, outgoing: int) -> Decimal:
        return (
            incoming * Decimal(str(self.rates["input_usd_per_million"]))
            + outgoing * Decimal(str(self.rates["output_usd_per_million"]))
        ) / 1_000_000

    def reserve(self, request: TurnRequest) -> Decimal:
        # Requote the growing history, including tool feedback, before every turn.
        prompt = prompt_token_ceiling(json.dumps(vars(request)).encode())
        reasoning = REASONING_RESERVE_TOKENS["low"] if self.model == FIRST_LIVE_COACH_MODEL else 0
        return self.price(prompt, DEFAULT_MAX_OUTPUT_TOKENS + reasoning)

    @property
    def remaining(self) -> float:
        return max(0.0, float(self.cap - self.spent - self.held))

    def charge(self, usage, reserve: Decimal) -> dict:
        usage = usage if isinstance(usage, dict) else {}
        valid = {k: usage[k] for k in _TOKENS if type(usage.get(k)) is int and usage[k] >= 0}
        tokens = {k: valid.get(k, 0) for k in _TOKENS}
        cost = self.price(*tokens.values())
        self.spent += cost
        if self.live and len(valid) < 2:
            self.held = max(Decimal(0), reserve - cost)
            self.stopped = True
        self.stopped |= self.spent >= self.cap
        charged = {
            **tokens,
            "cost_usd": float(cost),
            "usage_missing": int(not valid),
            "reserved_usd": float(reserve),
            "remaining_usd": self.remaining,
        }
        cached = usage.get(_CACHED)
        if type(cached) is int and cached >= 0:
            charged[_CACHED] = cached
        return charged


@dataclass
class _MeteredTransport:
    factory: Callable[[Any], ModelTransport]
    case: Any
    budget: _Budget
    writer: TraceWriter
    case_id: str
    turns: list[dict] = field(default_factory=list)
    history: tuple[dict, ...] = ()
    transport: ModelTransport | None = None

    def complete(self, request: TurnRequest) -> TurnResponse:
        self.history = request.history
        reserve = self.budget.reserve(request)
        if self.budget.stopped or self.budget.spent + reserve > self.budget.cap:
            self.budget.stopped = True
            raise _BudgetStopError
        if self.transport is None:
            self.transport = self.factory(self.case)
        with self.writer.span("coach.turn", "llm") as span:
            span.attributes = {
                "case.id": self.case_id,
                "gen_ai.system": "xai" if self.budget.model == GROK_MODEL_ID else "openai",
                "gen_ai.request.model": self.budget.model,
                "turn": len(self.turns) + 1,
                "gen_ai.usage.input_tokens": 0,
                "gen_ai.usage.output_tokens": 0,
                "cost_usd": 0.0,
            }
            response = self.transport.complete(request)
            turn = self.budget.charge(response.usage, reserve)
            self.turns.append(turn)
            span.attributes.update({f"gen_ai.usage.{k}": turn[k] for k in _TOKENS})
            if _CACHED in turn:
                span.attributes["cached_input_tokens"] = turn[_CACHED]
            span.attributes["cost_usd"] = turn["cost_usd"]
        if self.budget.stopped and response.tool_calls:
            raise _BudgetStopError
        return response

    def trace_tools(self, steps) -> dict:
        counts = dict(turns=len(self.turns), tool_calls=0, tool_errors=0, recoveries=0)
        for number, step in enumerate(steps, 1):
            for call, item in zip(step["tool_calls"], step["feedback"], strict=False):
                counts["tool_calls"] += 1
                with self.writer.span("coach.tool", "tool") as span:
                    span.attributes = _scrub(
                        {
                            "case.id": self.case_id,
                            "turn": number,
                            "tool.name": call["tool"],
                            "tool.args": call["args"],
                            "evidence_id": item.get("result", {}).get("evidence_id"),
                        }
                    )
                    if "error" in item:
                        counts["tool_errors"] += 1
                        span.status = "error"
                        span.attributes["tool.error"] = _scrub(item["error"])
                    elif counts["tool_errors"]:
                        counts["recoveries"] += 1
        return counts


def _case(meter: _MeteredTransport, question, tools, loop_runner, scorer):
    row = {"case_id": meter.case_id, "answer": None, "status": "not_run"}
    before = meter.budget.spent
    if not meter.budget.stopped:
        try:
            result = loop_runner(question, tools, meter)
        except (EOFError, _BudgetStopError) as exc:
            counts = meter.trace_tools(meter.history)
            if isinstance(exc, EOFError):
                row.update(status="failed", error="replay_exhausted")
            elif meter.turns:
                row["status"] = "budget_exhausted"
        except Exception as exc:
            counts = meter.trace_tools(meter.history)
            row.update(status="failed", error=_scrub(_redact_error(exc)))
        else:
            meter.trace_tools(result.steps)
            counts = result.counts
            row.update(status=result.status, answer=_scrub(result.answer))
            if scorer is not None:
                row["score"] = _scrub(scorer(meter.case, result))
    else:
        counts = dict(turns=0, tool_calls=0, tool_errors=0, recoveries=0)
    turns = meter.turns
    totals = {k: sum(turn[k] for turn in turns) for k in (*_TOKENS, "usage_missing")}
    return {
        **row,
        **totals,
        **counts,
        "counts": counts,
        "turn_usage": turns,
        "cost_usd": float(meter.budget.spent - before),
    }


def run_coach_eval(
    repo: Path,
    cases: Sequence[Any],
    *,
    max_run_usd: float,
    transport_factory: Callable[[Any], ModelTransport] | None = None,
    tools: CoachTools,
    model: str = FIRST_LIVE_COACH_MODEL,
    mode: str = "replay",
    acknowledged: bool = False,
    output_dir: Path | None = None,
    deterministic: bool = False,
    run_id: str | None = None,
    rates: dict | None = None,
    scorer: Callable[[Any, LoopResult], Any] | None = None,
    loop_runner=run_coach_loop,
    git_sha: str | None = None,
    dry_run: bool = False,
) -> dict:
    """Return the receipt or a key-free first-turn quote. Offline factories must be local.

    Rates are USD per million input and output tokens. A scorer receives the
    original case and LoopResult and returns a JSON value.
    """
    if mode not in ("live", "fixture", "replay"):
        raise ValueError("unknown coach mode")
    if type(max_run_usd) not in (int, float) or not math.isfinite(max_run_usd) or max_run_usd <= 0:
        raise ValueError("finite positive max_run_usd required")
    if mode == "live":
        if acknowledged is not True:
            raise ValueError("personal-account acknowledgement required")
        if max_run_usd > FIRST_LIVE_COACH_CAP_USD:
            raise ValueError(f"live cap exceeds {FIRST_LIVE_COACH_CAP_USD} USD")
    prices = recorded_rates(model, rates)
    selected = {k: prices.get(k) for k in ("input_usd_per_million", "output_usd_per_million")}
    if any(
        v is None or type(v) not in (int, float) or not math.isfinite(v) or v < 0
        for v in selected.values()
    ):
        raise ValueError("finite nonnegative input and output rates required")
    budget = _Budget(_scrub(model), Decimal(str(max_run_usd)), mode == "live", selected)
    fields = [_case_fields(case) for case in cases]
    if not fields or len({key for key, _ in fields}) != len(fields):
        raise ValueError("expected nonempty cases with distinct ids")
    seed = hash_json([mode, model, fields])
    if run_id is None:
        run_id = seed[:24] if deterministic else uuid.uuid4().hex
    if not re.fullmatch(r"[\w-][\w.-]{0,119}", run_id) or _SECRET.search(run_id):
        raise ValueError("unsafe coach run id")
    output = output_dir or repo / "reports/coach"
    receipt = output / f"coach-eval-receipt-{run_id}.json"
    trace = output / "traces" / f"{run_id}.jsonl"
    for path in (receipt, trace):
        if any(p.startswith("live-eval-receipt-") for p in path.parts + path.resolve().parts):
            raise ValueError("reserved analyst receipt path")
        if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
            raise ValueError("refusing linked output file")
    plan = {
        "source": mode,
        "model": budget.model,
        "rates": selected,
        "max_run_usd": max_run_usd,
        "personal_account_acknowledged": acknowledged is True,
        "loop_instructions_sha256": loop_instructions_sha256(),
    }
    if dry_run:
        quotes = [budget.reserve(TurnRequest(COACH_LOOP_INSTRUCTIONS, q, ())) for _, q in fields]
        return {
            **plan,
            "dry_run": True,
            "cases": len(fields),
            "first_turns_reserved_usd": float(sum(quotes)),
        }
    if transport_factory is None:
        if mode == "live":
            require_live_key(model)
            transport_factory = live_coach_factory(model)
        else:
            raise ValueError("transport_factory required")
    writer = (
        TraceWriter(DeterministicIdGenerator(run_id + seed), clock=lambda: 0)
        if deterministic
        else TraceWriter()
    )
    rows = []
    with writer.span("coach.eval", "eval", attributes={"source": mode}) as root:
        for case, (key, question) in zip(cases, fields, strict=True):
            with writer.span("coach.case", "agent", attributes={"case.id": key}) as span:
                meter = _MeteredTransport(transport_factory, case, budget, writer, key)
                row = _case(meter, question, tools, loop_runner, scorer)
                span.attributes["outcome"] = row["status"]
                if row["status"] in ("failed", "budget_exhausted"):
                    span.status = "error"
                rows.append(row)
        status = "budget_stopped" if budget.stopped else "complete"
        root.attributes["outcome"] = status
    statuses = Counter(row["status"] for row in rows)
    totals = {
        k: sum(row[k] for row in rows) for k in (*_TOKENS, "usage_missing", "turns", "tool_calls")
    }
    trace.parent.mkdir(parents=True, exist_ok=True)
    write_trace_jsonl(trace, writer.spans)
    result = {
        **plan,
        **totals,
        "receipt_version": "1",
        "run_id": run_id,
        "status": status,
        "git_sha": _scrub(git_sha if git_sha is not None else _git_sha(repo)),
        "trace_path": trace.relative_to(output).as_posix(),
        "trace_sha256": digest(trace),
        "spent_usd": float(budget.spent),
        "over_cap": budget.spent > budget.cap,
        "remaining_usd": budget.remaining,
        "unknown_cost_reservation_usd": float(budget.held),
        "cases": rows,
        "summary": {
            **totals,
            "cost_usd": float(budget.spent),
            "cases_total": len(rows),
            "cases_run": len(rows) - statuses["not_run"],
            "cases_not_run": statuses["not_run"],
            "by_status": dict(statuses),
        },
    }
    receipt.write_text(
        json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return result
