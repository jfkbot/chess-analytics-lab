"""Manual, opt-in Tier 1 measurement against a locally installed Ollama model."""

import argparse
import hashlib
import json
import math
import time
from collections.abc import Callable
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory

from chess_analytics import cascade_policy as policy
from chess_analytics import cascade_replay as replay
from chess_analytics import jev_e2e
from chess_analytics.analyst import core, live_eval
from chess_analytics.analyst.tools import CheckedTools
from chess_analytics.common import digest, read_json, write_json
from chess_analytics.dashboard.analysis import current_snapshot_with_manifest

KIND = "local_ollama_measurement"
HOST = "127.0.0.1:11434"
MODEL = "llama3.2:3b"
Transport = Callable[[dict, float], tuple[int, bytes]]
PROMPT = """Plan descriptive queries on the observed prefix. Return exactly one JSON object
with status, interpretation ("descriptive_observed_prefix"), actions and numeric confidence
in [0,1]. For status "answered", give 1-4 actions {"tool": name, "args": object}. Never
compute answers. For missing essential filters use "needs_clarification", for causal or
inaccessible claims use "unsupported". Both use empty actions.
Tools and args: get_dataset_coverage {}, query_metric {metric_id,filters},
analyze_clock_pressure {bucket}, compare_clock_buckets {first,second},
compare_openings {filters}. Use full family names. Filters for opening_usage are {family},
game_draw_rate {}, opening_player_score {family,color,rating_min,rating_max_exclusive,
base_seconds,increment_seconds} with lowercase color. For differences use compare_openings
with the same filters but families (two names) replacing family. Clock metrics use {bucket}
with under_10, 10_to_29, 30_to_59 or 60_plus. Available metric IDs: """


class OllamaError(RuntimeError):
    """The server or model is unavailable, so the measurement cannot continue."""


def _post(payload: dict, timeout: float) -> tuple[int, bytes]:
    # Direct loopback only. Do not consult proxy settings or follow redirects.
    connection = HTTPConnection(HOST, timeout=timeout)
    try:
        connection.request(
            "POST", "/api/chat", json.dumps(payload), {"Content-Type": "application/json"}
        )
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _request(payload: dict, timeout: float, transport: Transport) -> bytes:
    try:
        status, body = transport(payload, timeout)
    except TimeoutError as exc:
        raise OllamaError(f"Ollama timed out after {timeout}s") from exc
    except (OSError, HTTPException) as exc:
        raise OllamaError(f"Ollama server unavailable at {HOST}: {exc}") from exc
    if status != 200:
        if b"model" in body.lower() and b"not found" in body.lower():
            raise OllamaError(f"Ollama model {payload['model']} not found (HTTP {status})")
        raise OllamaError(f"Ollama HTTP {status}")
    return body


def _unique(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def _parse(body: bytes) -> tuple[dict, float]:
    envelope = json.loads(body, object_pairs_hook=_unique)
    if isinstance(envelope, dict) and envelope.get("error"):
        raise OllamaError(f"Ollama server error: {envelope['error']}")
    content = envelope["message"]["content"]
    if not isinstance(content, str) or envelope.get("done") is False:
        raise ValueError("invalid chat response")
    plan = json.loads(content, object_pairs_hook=_unique)
    json.dumps(plan, allow_nan=False)
    if not isinstance(plan, dict) or set(plan) != policy.PLAN_FIELDS | {"confidence"}:
        raise ValueError("invalid plan fields")
    confidence = plan.pop("confidence")
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        raise ValueError("invalid confidence")
    return plan, confidence


def _execute(
    stage: Path, question: str, body: bytes
) -> tuple[dict, float | None, str | None, dict | str]:
    try:
        plan, confidence = _parse(body)
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        reason = policy.deterministic_reason({}, None, error=exc)
        return {}, None, reason, f"Malformed Ollama output: {exc}"
    if not policy._valid_structure(plan):
        return plan, confidence, policy.deterministic_reason(plan, None), "Malformed plan structure"
    try:
        answer = core.execute_plan(stage, question, plan, source=KIND)
    except AssertionError:
        raise
    except Exception as exc:
        reason = policy.deterministic_reason(plan, None, error=exc)
        return plan, confidence, reason, f"{type(exc).__name__}: {exc}"
    return plan, confidence, policy.deterministic_reason(plan, answer), answer


def measure(
    repo: Path,
    *,
    enabled: bool = False,
    model: str = MODEL,
    timeout: float = 120,
    transport: Transport = _post,
    stage: Path | None = None,
) -> dict:
    if enabled is not True:
        raise ValueError("Local measurement requires explicit opt-in with --enable-ollama")
    if not model.strip() or "cloud" in model.lower() or not 0 < timeout < math.inf:
        raise ValueError("Specify a local model and a finite positive timeout")
    with TemporaryDirectory() as workspace:
        project = stage or live_eval.stage_live_fixture(repo, Path(workspace))
        snapshot, manifest = current_snapshot_with_manifest(project)
        prompt = PROMPT + json.dumps(CheckedTools(project).list_metrics()["metric_ids"])
        cases = read_json(repo / jev_e2e.CASE_FILE)
        case_sha = digest(repo / jev_e2e.CASE_FILE)
        executions = []
        for case in cases:
            question = case["question"]
            payload = {
                "model": model,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0},
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": question},
                ],
            }
            start = time.monotonic()
            body = _request(payload, timeout, transport)
            plan, confidence, reason, outcome = _execute(project, question, body)
            assessment: replay.FixtureAssessment = {
                "case_id": case["id"],
                "confidence": confidence,
                "deterministic_reason": reason,
                "latency_seconds": time.monotonic() - start,
            }
            executions.append((plan, assessment, outcome))

    # Only bind gold after every routing input has been measured.
    reference = read_json(repo / replay.REFERENCE)
    if manifest["source_sha256"] != reference["source_sha256"]:
        raise ValueError("staged dataset and synthetic references disagree")
    rows = []
    for case, (plan, assessment, outcome) in zip(cases, executions, strict=True):
        expected = reference["expected_results"].get(case["id"])
        bound = {**case, "dataset_id": snapshot.name, "expected_result": expected}
        rows.append({"plan": plan, **replay._score(bound, assessment, outcome)})
    return {
        "kind": KIND,
        "model": model,
        "endpoint": f"http://{HOST}/api/chat",
        "gross_cost_usd": 0.0,
        "provenance": {
            "latency": "measured",
            "timeout_seconds": timeout,
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            "case_file": str(jev_e2e.CASE_FILE),
            "case_sha256": case_sha,
            "source": reference["source"],
            "source_sha256": manifest["source_sha256"],
            "reference": str(replay.REFERENCE),
            "reference_sha256": digest(repo / replay.REFERENCE),
            "dataset_id": snapshot.name,
            "scoring_dataset": "synthetic_live_eval_100",
        },
        "tier1": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", type=Path, default=Path())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--enable-ollama", action="store_true")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    try:
        result = measure(
            args.repo, enabled=args.enable_ollama, model=args.model, timeout=args.timeout
        )
    except (ValueError, OllamaError) as exc:
        parser.error(str(exc))
    write_json(args.output, result)


if __name__ == "__main__":
    main()
