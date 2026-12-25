"""Offline Pareto replay. Default grid is 0 through 1 by 0.05, plus 1.01 (all frontier)."""

import argparse
import math
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from chess_analytics import cascade_local, cascade_policy, cascade_replay, jev_e2e
from chess_analytics.analyst.live_eval import FIXTURE_RELATIVE
from chess_analytics.common import digest, read_json, write_json

ALL_FRONTIER = 1.01
THRESHOLDS = (*(i / 20 for i in range(21)), ALL_FRONTIER)


def pareto_flags(points: list[dict]) -> list[bool]:
    """Keep every tied threshold unless another vector dominates it."""
    vectors = [
        (-p["overall"]["accuracy"], p["gross_usd_per_1000"], p["escalation_rate"]) for p in points
    ]
    return [
        not any(
            other != point and all(a <= b for a, b in zip(other, point, strict=True))
            for other in vectors
        )
        for point in vectors
    ]


def _local_replay(repo: Path, path: Path, thresholds: Sequence[float]) -> dict:
    measurement = read_json(path)
    if measurement.get("kind") != cascade_local.KIND:
        raise ValueError("expected a local_ollama_measurement")
    source = measurement["provenance"]
    cases = read_json(repo / jev_e2e.CASE_FILE)
    historical = read_json(repo / cascade_replay.FRONTIER)
    ids = {case["id"] for case in cases}
    if (
        len(ids) != 32
        or len(cases) != 32
        or not historical["complete"]
        or historical["kind"] != "m8_paired_e2e_offline_rescore"
        or historical["rescore_rubric"] != "m8-e2e-1.1"
        or any(case["dataset_id"] != historical["dataset_id"] for case in cases)
        or historical["case_sha256"] != source["case_sha256"]
        or source["case_sha256"] != digest(repo / jev_e2e.CASE_FILE)
        or source["reference_sha256"] != digest(repo / cascade_replay.REFERENCE)
        or source["source_sha256"] != digest(repo / FIXTURE_RELATIVE)
        or source["scoring_dataset"] != "synthetic_live_eval_100"
        or source["latency"] != "measured"
        or measurement["gross_cost_usd"] != 0
    ):
        raise ValueError("local measurement, M8 and evaluation inputs disagree")
    local = cast(
        dict[str, cascade_replay.FixtureResult],
        cascade_replay._index(measurement["tier1"], "case_id", ids),
    )
    baseline = cascade_replay._index(historical["outcomes"]["baseline"], "id", ids)
    assessments: list[cascade_policy.Assessment] = []
    for case in cases:
        row = local[case["id"]]
        assessments.append(
            {
                "case_id": case["id"],
                "confidence": row["confidence"],
                "deterministic_reason": row["deterministic_reason"],
            }
        )
    sweep = list(cascade_policy.sweep(assessments, thresholds))
    for case in cases:
        row = local[case["id"]]
        cohort = "answerable" if case["expected_status"] == "answered" else "boundary"
        passed = not row["failures"]
        if row["passed"] is not passed or row["cohort"] != cohort:
            raise ValueError("inconsistent local score")
        if not 0 <= row["latency_seconds"] < math.inf:
            raise ValueError("invalid measured latency")
    datasets = {"tier1": source["dataset_id"], "tier2": historical["dataset_id"]}
    points = []
    for threshold, routes in sweep:
        rows = [
            cascade_replay._outcome(
                route, local[route["case_id"]], baseline[route["case_id"]], datasets[route["tier"]]
            )
            for route in routes
        ]
        points.append(cascade_replay._summary(threshold, rows))
    return {
        "kind": "replay",
        "provenance": {
            "case_file": str(jev_e2e.CASE_FILE),
            "case_sha256": source["case_sha256"],
            "rubric": historical["rescore_rubric"],
            "sweep_accuracy": (
                "Mixed-route sweep accuracy blends Tier 1 scores on the synthetic live_eval_100 "
                "fixture with retained Tier 2 scores on the historical M8 dataset."
            ),
            "tier1": {
                **source,
                "kind": measurement["kind"],
                "model": measurement["model"],
                "endpoint": measurement["endpoint"],
                "gross_cost_usd": 0.0,
                "file": path.name,
                "sha256": digest(path),
            },
            "tier2": {
                "kind": "historical_frontier",
                "file": str(cascade_replay.FRONTIER),
                "sha256": digest(repo / cascade_replay.FRONTIER),
                "arm": "baseline",
                "model": historical["models"]["openai"],
                "dataset_id": datasets["tier2"],
                "scoring_dataset": "historical_m8",
            },
        },
        "tier1": [local[case["id"]] for case in cases],
        "sweep": points,
    }


def generate(
    repo: Path, thresholds: Sequence[float] = THRESHOLDS, *, local_results: Path | None = None
) -> dict:
    # Compute a reference even when the requested grid excludes the all-frontier point.
    grid = [*thresholds, ALL_FRONTIER]
    report = (
        cascade_replay.replay(repo, grid)
        if local_results is None
        else _local_replay(repo, local_results, grid)
    )
    points = report["sweep"]
    for point in points:
        point["escalation_rate"] = point["tiers"]["tier2"]["fraction"]
    report["all_frontier"] = points.pop()
    for point, flag in zip(points, pareto_flags(points), strict=True):
        point["pareto_optimal"] = flag
    report["frontier_thresholds"] = [p["threshold"] for p in points if p["pareto_optimal"]]
    return report


def markdown(report: dict) -> str:
    provenance = report["provenance"]
    first, second = provenance["tier1"], provenance["tier2"]
    baseline = report["all_frontier"]
    score = baseline["overall"]
    local = first["kind"] == cascade_local.KIND
    source = f"local Ollama measurements for `{first['model']}`" if local else "fixture plans"
    lines = [
        "# Local vs frontier cascade — replay",
        "",
        f"This replay uses {source} for Tier 1. The retained all-frontier M8 baseline "
        f"passed {score['passed']}/{score['total']} at ${baseline['gross_cost_usd']:.7f} gross.",
        "",
        "| Threshold | Overall | Answerable | Boundary | $/1k | Escalated | Mean (s) | Pareto |",
        "|---:|---:|---:|---:|---:|---:|---:|:---:|",
    ]
    for p in report["sweep"]:
        scores = " | ".join(
            f"{p[key]['passed']}/{p[key]['total']}" for key in ("overall", "answerable", "boundary")
        )
        lines.append(
            f"| {p['threshold']} | {scores} | {p['gross_usd_per_1000']:.8f} | "
            f"{p['escalation_rate']:.3%} | {p['mean_latency_seconds']:.3f} | "
            f"{'yes' if p['pareto_optimal'] else 'no'} |"
        )
    lines += [
        "",
        "## Pareto frontier",
        "",
        "Frontier thresholds are " + ", ".join(map(str, report["frontier_thresholds"])) + ".",
        "A threshold dominates another when overall accuracy is at least as high, cost per "
        "1,000 and escalation rate are no higher, and at least one comparison is strictly "
        "better. All tied nondominated thresholds are retained.",
        "",
        "## Provenance",
        "",
        f"- Cases `{provenance['case_file']}` (SHA-256 `{provenance['case_sha256']}`), "
        f"rubric `{provenance['rubric']}`.",
        *[
            f"- Tier {i} `{tier['kind']}` on `{tier['scoring_dataset']}` "
            f"(`{tier['dataset_id']}`) from `{tier['file']}` (SHA-256 `{tier['sha256']}`)."
            for i, tier in enumerate((first, second), 1)
        ],
        f"- Synthetic source `{first['source']}` (SHA-256 `{first['source_sha256']}`) "
        f"and reference `{first['reference']}` (SHA-256 `{first['reference_sha256']}`).",
        "",
        "## Limitations",
        "",
        provenance["sweep_accuracy"],
        "Tier 1 latencies come from a saved local measurement."
        if local
        else "Tier 1 uses fixture plans and simulated latencies.",
        f"Tier 2 reuses historical M8 outcomes for `{second['model']}`. "
        "Escalations include both tiers' latency. No new frontier calls were made.",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path())
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--thresholds", help="comma-separated thresholds in sweep order")
    parser.add_argument("--tier1-source", choices=("replay", "local"), default="replay")
    parser.add_argument("--local-results", type=Path)
    args = parser.parse_args(argv)
    if (args.tier1_source == "local") != (args.local_results is not None):
        parser.error("use --tier1-source local and --local-results together")
    try:
        grid = (
            THRESHOLDS if args.thresholds is None else list(map(float, args.thresholds.split(",")))
        )
        report = generate(args.repo, grid, local_results=args.local_results)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    write_json(args.output_dir / "cascade-report.json", report)
    (args.output_dir / "cascade-report.md").write_text(markdown(report), encoding="utf-8")


if __name__ == "__main__":
    main()
