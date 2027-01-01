"""Checkpointed, provider-budgeted execution for ADR 0140."""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from chess_analytics.analyst import move_quality as rubric
from chess_analytics.analyst import move_quality_live as v1
from chess_analytics.analyst import move_quality_v2 as mq
from chess_analytics.analyst.core import run_killable_tool
from chess_analytics.common import digest

KIND = "move_quality_v2_live"
PERSONAL_CONFIG = "work/move-quality-v2-personal.json"
LEDGER_ROOT = "work/move-quality-v2-ledger.json"
KEY_NAMES = {
    "openai": "CHESSLAB_MOVE_QUALITY_V2_OPENAI_API_KEY",
    "openrouter": "CHESSLAB_MOVE_QUALITY_V2_OPENROUTER_API_KEY",
}


def _live_controls(project, freeze, providers, openai_date, ack, today):
    if not ack:
        raise ValueError("live requires --acknowledge-personal-account")
    personal = mq.read(project / PERSONAL_CONFIG)
    if personal.get("personal_account_acknowledged") is not True:
        raise ValueError("record the personal account and written caps in the local config")
    for provider, cap in providers.items():
        configured = personal.get("providers", {}).get(provider, {})
        if (
            configured.get("written_cap_usd") is None
            or v1._amount(configured["written_cap_usd"]) != cap
        ):
            raise ValueError(f"the written {provider} cap must match the CLI cap")
    if "openai" in providers:
        config = personal["providers"]["openai"]
        if openai_date != today or config.get("price_checked_utc_date") != today:
            raise ValueError("same-day UTC check of direct OpenAI Batch prices required")
        expected = {
            mq.submit_id(name): [Decimal(rate) for rate in row["batch"]]
            for name, row in freeze.models.items()
            if name.startswith("openai/")
        }
        rates = config.get("batch_usd_per_million", {})
        if rates.keys() != expected.keys() or any(
            [v1._amount(rate) for rate in rates[name]] != values
            for name, values in expected.items()
        ):
            raise ValueError("direct OpenAI Batch prices differ from the freeze")


def _router_prices(freeze, http, today, checked_date):
    if checked_date != today:
        raise ValueError("same-day UTC check of OpenRouter prices required")
    catalog = json.loads(http("GET", v1.ROUTER + "/models", {}, None))
    mq.verify_catalog(freeze.models, catalog)
    current = {row["id"]: row["pricing"] for row in catalog["data"]}
    for row in freeze.catalog["data"]:
        before = row["pricing"].get("overrides", [])
        if current[row["id"]].get("overrides", []) != before:
            raise ValueError(f"OpenRouter pricing override drift: {row['id']}")


def _transports(providers, http, sleep):
    result = {}
    for provider in providers:
        key = os.getenv(KEY_NAMES[provider], "").strip()
        if not key:
            raise ValueError(f"missing dedicated personal key in {KEY_NAMES[provider]}")
        cls, url = (
            (v1.OpenAIBatch, v1.OPENAI) if provider == "openai" else (v1.OpenRouterBatch, v1.ROUTER)
        )
        result[provider] = cls(url, key, http, sleep)
    return result


@contextmanager
def _lock(path):
    lock = path.with_name(path.name + ".lock")
    with lock.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"receipt is in use: {path}") from exc
        yield


def _successor(path: Path) -> Path:
    return path.with_name(path.name + ".successor")


def _require_latest(anchor: Path, resume: Path | None) -> None:
    if not anchor.is_file():
        if resume is not None:
            raise ValueError("resume needs the original worktree ledger")
        return
    latest = Path(mq.read(anchor)["output"])
    seen = set()
    while _successor(latest).is_file():
        if latest in seen:
            raise ValueError("invalid ledger chain")
        seen.add(latest)
        latest = Path(mq.read(_successor(latest))["output"])
    if latest != resume:
        raise ValueError(f"resume the latest receipt at {latest}")


def _save(path: Path, receipt: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w") as stream:
        json.dump(receipt, stream, default=str, separators=(",", ":"), allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _settle_rejected_post(row):
    # Only errors from submission can release the reservation and leave the case pending.
    if (
        row.get("batch_id") is not None
        or row.get("error_http_status") not in {401, 402, 429}
        or (row["status"], row.get("error"))
        not in {("submitting", "transport_or_result_failure"), ("failed", "request_failed")}
    ):
        return False
    reason = "provider_rejected_request"
    row.update(
        status="rejected",
        error=reason,
        actual_usd=Decimal(0),
        processed=True,
        answers={},
        next_inputs={},
        failures=dict.fromkeys(row["case_ids"], reason),
    )
    return True


def _load(resume, freeze, caps):
    if resume is None:
        return None
    if _successor(resume).exists():
        raise ValueError(f"resume the latest receipt at {mq.read(_successor(resume))['output']}")
    source = mq.read(resume)
    if (
        source["kind"] != KIND
        or source.get("schema_version") != 1
        or source["freeze_sha256"] != freeze.id
        or source["max_output_tokens"] != v1.OUTPUT
        or source.get("acknowledge_personal_account") is not True
    ):
        raise ValueError("resume freeze or receipt format differs")
    if any(caps[provider] != v1._amount(amount) for provider, amount in source["caps_usd"].items()):
        raise ValueError("resume requires the same written caps for prior providers")
    previous = source.get("resumed_from")
    if previous:
        parent = Path(previous["path"])
        successor = _successor(parent)
        if (
            not successor.is_file()
            or mq.read(successor)["output"] != str(resume)
            or digest(parent) != previous["sha256"]
        ):
            raise ValueError("receipt does not match its checkpointed ledger chain")
    for row in source["entries"]:
        _settle_rejected_post(row)
    return source


class Ledger:
    def __init__(self, receipt, output):
        self.receipt = receipt
        self.output = output
        self.entries = receipt["entries"]
        self.stops = {}
        self.spent = {}
        for provider, cap in receipt["caps_usd"].items():
            self.spent[provider] = self.totals(provider)["committed_usd"]
            if self.spent[provider] > cap:
                raise ValueError(f"prior {provider} commitments exceed the written cap")

    def save(self):
        _save(self.output, self.receipt)

    def totals(self, provider):
        known, unknown = Decimal(0), Decimal(0)
        for row in self.entries:
            if row["provider"] != provider:
                continue
            if row["actual_usd"] is None:
                unknown += v1._amount(row["reserved_usd"])
                known += v1._amount(row.get("known_usd", 0))
            else:
                known += v1._amount(row["actual_usd"])
        return {
            "known_usd": known,
            "unknown_reservations_usd": unknown,
            "committed_usd": known + unknown,
        }

    def add(self, row):
        self.entries.append(row)
        self.spent[row["provider"]] += row["reserved_usd"]
        self.save()

    def settle(self, row, *, recovery=False):
        provider = row["provider"]
        # A recovered row may already have known charges in the opening balance.
        if recovery:
            self.spent[provider] = self.totals(provider)["committed_usd"]
        elif row["actual_usd"] is not None:
            self.spent[provider] += row["actual_usd"] - row["reserved_usd"]
        else:
            self.spent[provider] += row.get("known_usd", 0)
        if row["actual_usd"] is None:
            self.stops[provider] = "unknown_billing"
        elif self.spent[provider] > self.receipt["caps_usd"][provider]:
            self.stops[provider] = "cap_exceeded_by_reported_usage"
        elif row["status"] == "rejected":
            self.stops.setdefault(provider, "provider_rejected_request")
        self.save()

    def fit(self, model, requests, arm, limit):
        provider = model["provider"]
        priced = v1._priced(model, arm)
        remaining = self.receipt["caps_usd"][provider] - self.spent[provider]
        picked, reserve = [], Decimal(0)
        for request in requests[:limit]:
            cost = v1._reservation(priced, [request])
            if reserve + cost > remaining:
                break
            picked.append(request)
            reserve += cost
        if not picked:
            self.stops[provider] = "cap_reached"
            self.save()
        return picked, reserve


def _audit_batch_bodies(model, row, bodies):
    safe = {}
    for case_id, body in bodies.items():
        if not body:
            safe[case_id] = {}
        elif model["provider"] == "openrouter":
            audit = {}
            v1._audit_sync_response(audit, body)
            safe[case_id] = audit["response"]
            if audit.get("reasoning_replay") == "restart":
                row.setdefault("restart_cases", []).append(case_id)
        else:
            safe_body = v1._strip_plaintext_reasoning(body)
            if isinstance(safe_body, dict) and isinstance(safe_body.get("output"), list):
                safe_body["output"] = _safe_responses_history(safe_body["output"])
            safe[case_id] = safe_body
    row["responses"] = safe


def _safe_responses_history(items):
    return [
        {
            **{key: item[key] for key in ("type", "id", "encrypted_content") if key in item},
            "summary": [],
        }
        if isinstance(item, dict) and item.get("type") == "reasoning"
        else item
        for item in items
    ]


def _finish(project, row, bodies, pending, cases, model, dispatch):
    if _settle_rejected_post(row):
        return {}
    answers = {}
    responses = model["provider"] == "openai"
    follow = {}
    replayed = set(row.get("tool_results", {}))

    def checked_dispatch(project, name, arguments):
        try:
            return dispatch(project, name, arguments)
        except TimeoutError:
            row.setdefault("tool_timeouts", []).append(case_id)
            raise

    for case_id, body in bodies.items():
        if not responses and body and not v1._truncated(body, responses):
            # Chat Completions also exposes explicit refusals outside content.
            choices = body.get("choices") or []
            message = (
                choices[0].get("message", {}) if choices and isinstance(choices[0], dict) else {}
            )
            if message.get("refusal") and not message.get("tool_calls"):
                answers[case_id] = {"status": "refused"}
                continue
        follow.update(
            v1._advance(
                project,
                row,
                {case_id: body},
                {case_id: pending[case_id]},
                answers,
                checked_dispatch,
                cases,
                responses,
                replay_cases=replayed,
            )
        )
        if case_id in row.get("tool_timeouts", []):
            row["failures"][case_id] = "tool_timeout"
        answer = answers.get(case_id, {})
        expected = "move" if cases[case_id]["question_type"] == "best_move" else "acceptable"
        if answer.get("status") == "answered" and expected not in answer:
            row["failures"][case_id] = "invalid_answer"
    row["answers"] = answers
    row["next_inputs"] = {
        case_id: v1._strip_plaintext_reasoning(
            _safe_responses_history(history) if responses else history
        )
        for case_id, history in follow.items()
    }
    if row.get("error") and not bodies:
        for case_id in row["case_ids"]:
            row["failures"][case_id] = row["error"]
    return follow


def _input_for(entries, case, attempt, arm, number):
    if number == 1:
        return v1._initial_input({case["id"]: case}, arm)[case["id"]]
    for previous in reversed(entries):
        if previous["round"] == number - 1 and previous["attempts"].get(case["id"]) == attempt:
            return previous["next_inputs"][case["id"]]
    raise ValueError(f"missing checkpointed history for {case['id']}")


def _normalize(row):
    row.setdefault("error_http_status", None)
    row.setdefault("next_inputs", {})
    row.setdefault("answers", {})
    row.setdefault("failures", {})
    return row


def _recover(project, ledger, freeze, configs, transports, dispatch):
    seen = []
    for row in ledger.entries:
        _normalize(row)
        if not row.get("processed") and row.get("batch_id"):
            model = configs[row["configuration"]]
            cases = freeze.cases[row["scope"]]
            matching = [item for item in seen if _run_key(item) == _run_key(row)]
            pending = {
                cid: _input_for(
                    matching, cases[cid], row["attempts"][cid], row["arm"], row["round"]
                )
                for cid in row["case_ids"]
            }
            for key in ("reserved_usd", "actual_usd", "known_usd"):
                if row.get(key) is not None:
                    row[key] = v1._amount(row[key])
            bodies = _collect_batch(transports[row["provider"]], model, row)
            _finish(project, row, bodies, pending, cases, model, dispatch)
            row["processed"] = _processed(row)
            ledger.settle(row, recovery=True)
        elif row["actual_usd"] is None:
            ledger.stops[row["provider"]] = "unknown_billing"
        if not row.get("processed") and row["actual_usd"] is not None:
            ledger.stops.setdefault(row["provider"], "missing_results")
        seen.append(row)


def _collect_batch(transport, model, row):
    # v1 reconciliation replaces the dict. Preserve the v2 trial identity.
    identity = {key: row[key] for key in ("configuration", "scope", "pass", "attempts", "provider")}
    retained = {key: row[key] for key in ("tool_results", "tools", "tool_timeouts") if key in row}
    row["pricing"] = v1._pricing(model, row["arm"])
    recorded = _BatchResults(transport)
    bodies = v1._collect(recorded, model, row)
    row.update(identity, **retained, response_errors=recorded.errors)
    if recorded.statuses:
        row["response_http_statuses"] = recorded.statuses
    _normalize(row)
    _audit_batch_bodies(model, row, bodies)
    return bodies


class _BatchResults:
    def __init__(self, transport):
        self.poll = transport.poll
        self.get_results = transport.results
        self.errors = {}
        self.statuses = {}

    def results(self, batch):
        rows = self.get_results(batch)
        for row in rows:
            response = row.get("response") or {}
            status = response.get("status_code")
            if type(status) is int and not 200 <= status < 300:
                self.statuses[row["custom_id"]] = status
            error = row.get("error") or (response.get("body") or {}).get("error")
            if isinstance(error, dict):
                code = error.get("code") or error.get("type")
                if isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", code):
                    self.errors[row["custom_id"]] = code
            if response.get("status_code") in {408, 504}:
                self.errors[row["custom_id"]] = "request_timeout"
        return rows


def _processed(row):
    return (
        row["actual_usd"] is not None
        and not row.get("missing_results")
        and row.get("error") != "transport_or_result_failure"
    )


def _run_key(row):
    return row["scope"], row["configuration"], row["arm"], row["pass"]


def _pending(entries, initial):
    """Restore the most recent attempt for each case, including unresolved submissions."""
    pending = {cid: (1, 1, history) for cid, history in initial.items()}
    restart = set()
    for row in entries:
        if row["status"] == "rejected":
            continue
        for cid in row["case_ids"]:
            pending.pop(cid, None)
            if cid not in row["next_inputs"] or not row["processed"]:
                continue
            identity = cid, row["attempts"][cid]
            if cid in row.get("restart_cases", []):
                restart.add(identity)
            if identity in restart:
                pending[cid] = (1, row["attempts"][cid] + 1, initial[cid])
            else:
                pending[cid] = (row["round"] + 1, row["attempts"][cid], row["next_inputs"][cid])
    return pending


def _done(entries, ids):
    return ids <= {cid for row in entries if row.get("processed") for cid in row["answers"]}


def _checked_request_size(freeze, model, arm, request):
    name = model["catalog_id"]
    if v1._sync_arm(model, arm):
        name = model["model_id"]
    row = next(row for row in freeze.catalog["data"] if row["id"] == name)
    prompt = max(v1.PROMPT, len(json.dumps(request["body"]).encode()) + 128)
    thresholds = [override["min_prompt_tokens"] for override in row["pricing"].get("overrides", [])]
    return prompt + v1.OUTPUT <= freeze.models[model["catalog_id"]]["context"] and (
        not thresholds or prompt < min(thresholds)
    )


def _submit(project, ledger, execution, key, cases, model, pending, number):
    freeze, transports, dispatch, utc_date = execution
    arm = key[2]
    provider = model["provider"]
    if utc_date() != model["price_checked_utc_date"]:
        ledger.stops[provider] = "stale_pricing"
        return
    transport = transports[provider]
    sync = v1._sync_arm(model, arm)
    histories = {cid: saved[2] for cid, saved in pending.items() if saved[0] == number}
    outgoing = mq.requests(model, arm, histories)
    limit = v1.SYNC_CONCURRENCY if sync else freeze.plan["request_limits"]["batch_size"]
    if not all(_checked_request_size(freeze, model, arm, row) for row in outgoing[:limit]):
        ledger.stops[provider] = "request_exceeds_frozen_price_context"
        return
    picked, reservation = ledger.fit(model, outgoing, arm, limit)
    if not picked:
        return
    if sync:
        priced = v1._priced(model, arm)
        batches = [([request], v1._reservation(priced, [request])) for request in picked]
    else:
        batches = [(picked, reservation)]
    rows = [
        _checkpoint_attempt(ledger, key, model, number, pending, requests, reserve)
        for requests, reserve in batches
    ]
    if sync:
        results = _sync_requests(transport, picked)
    else:
        results = [_send_batch(ledger, transport, model, rows[0], picked)]
    for row, result in zip(rows, results, strict=True):
        bodies = _sync_result(model, row, result) if sync else result
        ids = row["case_ids"]
        current = {cid: histories[cid] for cid in ids}
        follow_up = _finish(project, row, bodies, current, cases, model, dispatch)
        row["processed"] = _processed(row)
        if not row["processed"] and row["actual_usd"] is not None:
            ledger.stops[provider] = "missing_results"
        ledger.settle(row)
        for cid in ids:
            _, attempt, _ = pending.pop(cid)
            if cid in follow_up and row["processed"]:
                pending[cid] = (number + 1, attempt, follow_up[cid])


def _checkpoint_attempt(ledger, key, model, number, pending, picked, reservation):
    scope, config, arm, pass_number = key
    ids = [request["custom_id"] for request in picked]
    row = _normalize(v1._new_entry(model, arm, number, ids, reservation))
    row.update(scope=scope, configuration=config, provider=model["provider"], processed=False)
    row["pass"] = pass_number
    row["attempts"] = {cid: pending[cid][1] for cid in ids}
    ledger.add(row)
    return row


def _sync_requests(transport, picked):
    with ThreadPoolExecutor(max_workers=v1.SYNC_CONCURRENCY) as pool:
        futures = [pool.submit(v1._sync_call, transport, request["body"]) for request in picked]
        return [future.result() for future in futures]


def _sync_result(model, row, result):
    cid = row["case_ids"][0]
    body = v1._settle_sync(model, row, *result)
    if "response" in row:
        row["responses"] = {cid: row.pop("response")}
    if row.pop("reasoning_replay", None) == "restart":
        row["restart_cases"] = [cid]
    return {cid: body}


def _send_batch(ledger, transport, model, row, picked):
    try:
        batch_id = transport.submit(model["model_id"], picked)

        if not isinstance(batch_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", batch_id):
            raise ValueError("invalid batch ID")
        if transport.headers["Authorization"].removeprefix("Bearer ") in batch_id:
            raise ValueError("invalid batch ID")
    except Exception as exc:
        v1._record_error(row, exc)
        return {}
    row.update(batch_id=batch_id, status="submitted")
    ledger.save()
    return _collect_batch(transport, model, row)


def _execute(project, ledger, execution, selected, scope):
    freeze = execution[0]
    runs = {}
    for number, cases in freeze.passes(scope):
        for config, model in selected.items():
            for arm in mq.ARMS:
                key = scope, config, arm, number
                if number > 1 and not runs[config, arm, 1]:
                    runs[config, arm, number] = False
                    continue
                entries = [row for row in ledger.entries if _run_key(row) == key]
                pending = _pending(entries, v1._initial_input(cases, arm))
                while pending and model["provider"] not in ledger.stops:
                    earliest = min(saved[0] for saved in pending.values())
                    _submit(project, ledger, execution, key, cases, model, pending, earliest)
                entries = [row for row in ledger.entries if _run_key(row) == key]
                runs[config, arm, number] = _done(entries, cases.keys())
    return (
        all(runs.values()) and not {m["provider"] for m in selected.values()} & ledger.stops.keys()
    )


def run_live(
    project,
    freeze,
    selected,
    scope,
    caps,
    *,
    output=None,
    resume=None,
    acknowledge=False,
    openai_date=None,
    router_date=None,
    http=v1._http,
    sleep=time.sleep,
    dispatch=run_killable_tool,
    preflight=v1._preflight_engine,
    today=None,
):
    def utc_date():
        return today or datetime.now(UTC).date().isoformat()

    checked_date = utc_date()
    if not acknowledge:
        raise ValueError("live requires --acknowledge-personal-account")
    caps = mq.caps_for(freeze, caps, set())
    resume = None if resume is None else resume.resolve()
    output = (output or project / "work" / f"move-quality-v2-{uuid4().hex}.json").resolve()
    anchor = (project / LEDGER_ROOT).resolve()
    if output == resume:
        raise ValueError("resume needs a new output path")
    if output == anchor or output == (project / PERSONAL_CONFIG).resolve():
        raise ValueError("output must be separate from the ledger and approval")
    output.parent.mkdir(parents=True, exist_ok=True)
    anchor.parent.mkdir(parents=True, exist_ok=True)
    with _lock(anchor), _lock(output), _lock(resume) if resume else nullcontext():
        _require_latest(anchor, resume)
        if output.exists() or _successor(output).exists():
            raise ValueError("live output must be a new path")
        source = _load(resume, freeze, caps)
        all_models = freeze.configurations(None)
        if selected is None:
            selected = (
                {key: all_models[key] for key in source["selected_configurations"]}
                if source
                else all_models
            )
        scope = scope or (source["scope"] if source else mq.HOLDOUT)
        providers = {row["provider"] for row in selected.values()}
        if source:
            providers.update(source["caps_usd"])
        written = {provider: caps[provider] for provider in sorted(providers)}
        if any(cap is None for cap in written.values()):
            raise ValueError("every prior or selected provider needs a written cap")
        _live_controls(project, freeze, written, openai_date, acknowledge, checked_date)
        engine, snapshot = preflight(project, next(iter(freeze.cases[scope].values()))["fen"])
        if engine != freeze.manifest["engine"]["binary_sha256"]:
            raise ValueError("checked tool engine differs from the freeze")
        if source and snapshot != source["analytical_id"]:
            raise ValueError("analytical snapshot differs from the source receipt")
        transports = _transports(providers, http, sleep)
        if "openrouter" in providers:
            _router_prices(freeze, http, checked_date, router_date)
        for model in all_models.values():
            model["price_checked_utc_date"] = checked_date
        selected = {key: all_models[key] for key in selected}
        receipt = {
            "kind": KIND,
            "schema_version": 1,
            "run_id": uuid4().hex,
            "started_utc": datetime.now(UTC).isoformat(),
            "freeze_sha256": freeze.id,
            "max_output_tokens": v1.OUTPUT,
            "acknowledge_personal_account": True,
            "rubric_version": rubric.RUBRIC_VERSION,
            "analytical_id": snapshot,
            "engine_sha256": freeze.manifest["engine"]["binary_sha256"],
            "price_checked_utc_date": checked_date,
            "caps_usd": written,
            "entries": [] if source is None else source["entries"],
            "scope": scope,
            "selected_configurations": list(selected),
            "complete": False,
        }
        if resume:
            receipt["resumed_from"] = {"path": str(resume), "sha256": digest(resume)}
        ledger = Ledger(receipt, output)
        ledger.save()
        if resume:
            _save(_successor(resume), {"output": str(output)})
        else:
            _save(anchor, {"output": str(output)})
        _recover(project, ledger, freeze, all_models, transports, dispatch)
        receipt["complete"] = _execute(
            project, ledger, (freeze, transports, dispatch, utc_date), selected, scope
        )
        receipt["providers"] = {
            provider: {
                **ledger.totals(provider),
                "cap_usd": written[provider],
                "incomplete_reason": ledger.stops.get(provider),
            }
            for provider in written
        }
        ledger.save()
    return output, receipt
