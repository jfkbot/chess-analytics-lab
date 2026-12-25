"""Replay synthetic Tier 1 plans and retained direct Luna outcomes, entirely offline."""

import math
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from chess_analytics import cascade_policy as policy
from chess_analytics import jev_e2e
from chess_analytics.analyst import core, live_eval
from chess_analytics.common import digest, read_json
from chess_analytics.dashboard.analysis import current_snapshot_with_manifest

FIXTURE = Path("evals/fixtures/cascade_tier1_v1.json")
REFERENCE = Path("evals/references/cascade_tier1_v1.json")
FRONTIER = Path("reports/M8-e2e-paired-rescore.json")


class FixtureAssessment(policy.Assessment):
    latency_seconds: float


class FixtureResult(FixtureAssessment):
    cohort: str
    passed: bool
    failures: list[str]
    evidence_ids: list[str]


def _index(rows: list[dict], key: str, ids: set[str]) -> dict[str, dict]:
    indexed = {row[key]: row for row in rows}
    if len(indexed) != len(rows) or indexed.keys() != ids:
        raise ValueError("duplicate or mismatched replay case IDs")
    return indexed


def _execute(
    stage: Path, case_id: str, question: str, fixture: dict
) -> tuple[FixtureAssessment, dict | str]:
    plan = fixture["plan"]
    outcome: dict | str
    try:
        if not isinstance(plan, dict) or set(plan) != policy.PLAN_FIELDS:
            raise ValueError("invalid plan fields")
        answer = core.execute_plan(stage, question, plan, source="fixture_replay")
    except AssertionError:
        raise  # Never turn the offline test guard into a successful fallback.
    except Exception as exc:
        reason = policy.deterministic_reason(plan, None, error=exc)
        outcome = f"{type(exc).__name__}: {exc}"
    else:
        reason = policy.deterministic_reason(plan, answer)
        outcome = answer
    assessment: FixtureAssessment = {
        "case_id": case_id,
        "confidence": fixture.get("confidence"),
        "deterministic_reason": reason,
        "latency_seconds": fixture["latency_seconds"],
    }
    return assessment, outcome


def _score(case: dict, assessment: FixtureAssessment, outcome: dict | str) -> FixtureResult:
    if isinstance(outcome, str):
        failures = [outcome]
        evidence_ids = []
    else:
        failures = jev_e2e.score_answer(case, outcome)["failures"]
        evidence_ids = outcome.get("evidence_ids") or []
    return {
        **assessment,
        "cohort": "answerable" if case["expected_status"] == "answered" else "boundary",
        "passed": not failures,
        "failures": failures,
        "evidence_ids": evidence_ids,
    }


def _outcome(route: policy.Route, local: FixtureResult, baseline: dict, dataset_id: str) -> dict:
    escalated = route["tier"] == "tier2"
    final = baseline if escalated else local
    frontier_seconds = baseline["elapsed_seconds"] if escalated else 0.0
    return {
        **route,
        "cohort": local["cohort"],
        "scoring_dataset_id": dataset_id,
        "passed": final["passed"],
        "failures": final["failures"],
        "gross_cost_usd": math.fsum(baseline["gross_cost_usd"].values()) if escalated else 0.0,
        "tier1_seconds": local["latency_seconds"],
        "tier2_seconds": frontier_seconds,
        "latency_seconds": local["latency_seconds"] + frontier_seconds,
    }


def _accuracy(rows: list[dict]) -> dict:
    passed = sum(row["passed"] for row in rows)
    return {"passed": passed, "total": len(rows), "accuracy": passed / len(rows)}


def _summary(threshold: float, rows: list[dict]) -> dict:
    gross = math.fsum(row["gross_cost_usd"] for row in rows)
    seconds = math.fsum(row["latency_seconds"] for row in rows)
    total = len(rows)
    tiers = {}
    for tier in ("tier1", "tier2"):
        count = sum(row["tier"] == tier for row in rows)
        tiers[tier] = {"count": count, "fraction": count / total}
    return {
        "threshold": threshold,
        "scoring_dataset_ids": sorted({row["scoring_dataset_id"] for row in rows}),
        "overall": _accuracy(rows),
        "answerable": _accuracy([row for row in rows if row["cohort"] == "answerable"]),
        "boundary": _accuracy([row for row in rows if row["cohort"] == "boundary"]),
        "gross_cost_usd": gross,
        "gross_usd_per_1000": gross * 1000 / total,
        "total_latency_seconds": seconds,
        "mean_latency_seconds": seconds / total,
        "tiers": tiers,
        "failed_case_ids": [row["case_id"] for row in rows if not row["passed"]],
        "cases": rows,
    }


def replay(repo: Path, thresholds: Sequence[float], *, stage: Path | None = None) -> dict:
    """Execute once per case, optionally reusing a staged live_eval_100 DuckDB project."""
    if stage is not None:
        return _replay(repo, thresholds, stage)
    with TemporaryDirectory() as workspace:
        return _replay(repo, thresholds, live_eval.stage_live_fixture(repo, Path(workspace)))


def _replay(repo: Path, thresholds: Sequence[float], stage: Path) -> dict:
    cases = read_json(repo / jev_e2e.CASE_FILE)
    fixture = read_json(repo / FIXTURE)
    reference = read_json(repo / REFERENCE)
    report = read_json(repo / FRONTIER)
    case_sha = digest(repo / jev_e2e.CASE_FILE)
    snapshot, manifest = current_snapshot_with_manifest(stage)
    ids = {case["id"] for case in cases}
    if (
        not report["complete"]
        or report["kind"] != "m8_paired_e2e_offline_rescore"
        or report["rescore_rubric"] != "m8-e2e-1.1"
        or case_sha != report["case_sha256"]
        or any(case["dataset_id"] != report["dataset_id"] for case in cases)
        or len(cases) != len(ids)
        or len(ids) != 32
    ):
        raise ValueError("M8 report and frozen case set disagree")
    if (
        fixture["kind"] != "fixture_plan_no_model_response"
        or reference["source_sha256"] != manifest["source_sha256"]
    ):
        raise ValueError("fixture plans, references or staged dataset disagree")
    plans = _index(fixture["plans"], "case_id", ids)
    baseline = _index(report["outcomes"]["baseline"], "id", ids)

    # Finish routing at every threshold before binding gold labels or reference values.
    executions = {
        case["id"]: _execute(stage, case["id"], case["question"], plans[case["id"]])
        for case in cases
    }
    sweep = list(policy.sweep([execution[0] for execution in executions.values()], thresholds))

    answerable = {case["id"] for case in cases if case["expected_status"] == "answered"}
    if len(answerable) != 24 or reference["expected_results"].keys() != answerable:
        raise ValueError("fixture references and evaluation cohorts disagree")

    # Only the result values and dataset binding differ on the synthetic PGN.
    local: dict[str, FixtureResult] = {}
    for case in cases:
        key = case["id"]
        bound = {
            **case,
            "dataset_id": snapshot.name,
            "expected_result": reference["expected_results"].get(key),
        }
        local[key] = _score(bound, *executions[key])

    datasets = {"tier1": snapshot.name, "tier2": report["dataset_id"]}
    points = []
    for threshold, routes in sweep:
        rows = [
            _outcome(
                route, local[route["case_id"]], baseline[route["case_id"]], datasets[route["tier"]]
            )
            for route in routes
        ]
        points.append(_summary(threshold, rows))
    return {
        "kind": "replay",
        "provenance": {
            "case_file": str(jev_e2e.CASE_FILE),
            "case_sha256": case_sha,
            "rubric": report["rescore_rubric"],
            "sweep_accuracy": (
                "Mixed-route sweep accuracy blends Tier 1 scores on the synthetic live_eval_100 "
                "fixture with retained Tier 2 scores on the historical M8 dataset."
            ),
            "tier1": {
                "kind": fixture["kind"],
                "file": str(FIXTURE),
                "sha256": digest(repo / FIXTURE),
                "latency": fixture["latency"],
                "gross_cost_usd": 0.0,
                "reference": str(REFERENCE),
                "reference_sha256": digest(repo / REFERENCE),
                "source": reference["source"],
                "source_sha256": manifest["source_sha256"],
                "dataset_id": datasets["tier1"],
                "scoring_dataset": "synthetic_live_eval_100",
            },
            "tier2": {
                "kind": "historical_frontier",
                "file": str(FRONTIER),
                "sha256": digest(repo / FRONTIER),
                "arm": "baseline",
                "model": report["models"]["openai"],
                "dataset_id": datasets["tier2"],
                "scoring_dataset": "historical_m8",
            },
        },
        "tier1": list(local.values()),
        "sweep": points,
    }
