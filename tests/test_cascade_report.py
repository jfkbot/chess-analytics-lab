import json
import socket
from unittest.mock import Mock, patch

import pytest

from chess_analytics import cascade_local, cascade_replay, cascade_report
from chess_analytics.analyst import live_eval
from chess_analytics.common import digest, read_json, write_json


def test_pareto_ties_tradeoffs_and_strict_dominance():
    vectors = [
        (0.9, 2, 0.4),
        (0.9, 2, 0.4),  # Both copies survive.
        (0.9, 3, 0.4),
        (0.9, 2, 0.5),
        (0.8, 2, 0.4),
        (1.0, 5, 0.6),
        (0.7, 1, 0.5),
        (0.7, 1, 0.6),
        (0.7, 1, 0.6),  # Both copies dominated.
        (0.8, 3, 0.2),
    ]
    points = [
        {"overall": {"accuracy": a}, "gross_usd_per_1000": c, "escalation_rate": e}
        for a, c, e in vectors
    ]
    expected = [True, True, False, False, False, True, True, False, False, True]
    assert cascade_report.pareto_flags(points) == expected
    assert cascade_report.pareto_flags(points[::-1]) == expected[::-1]


@pytest.fixture(scope="module")
def report(tmp_path_factory, live_eval_stage):
    output = tmp_path_factory.mktemp("reports")
    with (
        patch.object(live_eval, "stage_live_fixture", return_value=live_eval_stage),
        patch.object(socket, "create_connection", wraps=socket.create_connection) as connect,
        patch.object(socket.socket, "connect", wraps=socket.socket.connect) as direct,
        patch.object(socket.socket, "connect_ex", wraps=socket.socket.connect_ex) as extended,
    ):
        for run in ("a", "b"):
            cascade_report.main(["--repo", ".", "--output-dir", str(output / run)])
    connect.assert_not_called()
    direct.assert_not_called()
    extended.assert_not_called()
    for name in ("cascade-report.json", "cascade-report.md"):
        assert (output / "a" / name).read_bytes() == (output / "b" / name).read_bytes()
    summary = (output / "a/cascade-report.md").read_text()
    assert "31/32 at $0.0024263 gross" in summary
    assert "fixture plans and simulated latencies" in summary
    assert "Pareto frontier" in summary and "historical_m8" in summary
    result = read_json(output / "a/cascade-report.json")
    assert result["provenance"]["sweep_accuracy"] in summary
    return result


def test_sweep_provenance_costs_and_failures(project, report):
    assert report["kind"] == "replay"
    source = report["provenance"]
    first, second = source["tier1"], source["tier2"]
    assert first["kind"] == "fixture_plan_no_model_response"
    assert first["scoring_dataset"] == "synthetic_live_eval_100"
    assert first["latency"] == "simulated"
    assert second["scoring_dataset"] == "historical_m8"
    assert first["dataset_id"] != second["dataset_id"]
    for tier in (first, second):
        assert tier["sha256"] == digest(project / tier["file"])
    assert "Mixed-route" in source["sweep_accuracy"]
    assert [p["threshold"] for p in report["sweep"]] == list(cascade_report.THRESHOLDS)
    for point in report["sweep"]:
        rows = point["cases"]
        assert len(rows) == 32
        assert point["scoring_dataset_ids"] == sorted({row["scoring_dataset_id"] for row in rows})
        assert all(source[row["tier"]]["dataset_id"] == row["scoring_dataset_id"] for row in rows)
        assert point["escalation_rate"] == point["tiers"]["tier2"]["fraction"]
        assert point["tiers"]["tier1"]["fraction"] == 1 - point["escalation_rate"]
        assert point["gross_usd_per_1000"] == point["gross_cost_usd"] * 1000 / 32
        assert point["mean_latency_seconds"] == point["total_latency_seconds"] / 32
        assert point["failed_case_ids"] == [r["case_id"] for r in rows if r["failures"]]
    half = next(p for p in report["sweep"] if p["threshold"] == 0.5)
    assert half["overall"]["accuracy"] == 31 / 32
    assert half["answerable"]["passed"] == 24 and half["boundary"]["passed"] == 7
    assert half["failed_case_ids"] == ["e2e_x03"]
    assert half["escalation_rate"] == 11 / 32
    assert next(r for r in half["cases"] if r["case_id"] == "e2e_u04")["reason"] == "low_confidence"
    for baseline in (report["all_frontier"], report["sweep"][-1]):
        assert baseline["escalation_rate"] == 1
        assert baseline["overall"]["accuracy"] == 31 / 32
        assert baseline["gross_cost_usd"] == pytest.approx(0.0024263)
        assert baseline["failed_case_ids"] == ["e2e_v01"]


def test_every_flag_matches_definition(report):
    def dominates(a, b):
        return (
            a["overall"]["accuracy"] >= b["overall"]["accuracy"]
            and a["gross_usd_per_1000"] <= b["gross_usd_per_1000"]
            and a["escalation_rate"] <= b["escalation_rate"]
            and (
                a["overall"]["accuracy"] > b["overall"]["accuracy"]
                or a["gross_usd_per_1000"] < b["gross_usd_per_1000"]
                or a["escalation_rate"] < b["escalation_rate"]
            )
        )

    frontier = []
    for point in report["sweep"]:
        optimal = not any(dominates(other, point) for other in report["sweep"])
        assert point["pareto_optimal"] is optimal
        if optimal:
            frontier.append(point["threshold"])
    assert report["frontier_thresholds"] == frontier == [i / 20 for i in range(11)]


def test_saved_local_measurement_drives_sweep_without_fixture_plans(
    project, tmp_path, live_eval_stage
):
    plan = {
        "status": "answered",
        "interpretation": "descriptive_observed_prefix",
        "actions": [{"tool": "get_dataset_coverage", "args": {}}],
        "confidence": 0.5,
    }
    reply = (200, json.dumps({"message": {"content": json.dumps(plan)}}).encode())
    transport = Mock(side_effect=[(200, b"bad output")] + [reply] * 31)
    measurement = cascade_local.measure(
        project, stage=live_eval_stage, enabled=True, transport=transport
    )
    path = tmp_path / "measured.json"
    measurement["tier1"].reverse()
    write_json(path, measurement)
    with patch.object(cascade_replay, "replay", side_effect=AssertionError("fixture replay")):
        cascade_report.main(
            [
                "--repo",
                str(project),
                "--output-dir",
                str(tmp_path),
                "--tier1-source",
                "local",
                "--local-results",
                str(path),
                "--thresholds",
                "0.5,0.51",
            ]
        )
    report = read_json(tmp_path / "cascade-report.json")
    assert report["kind"] == "replay"
    first = report["provenance"]["tier1"]
    assert first["kind"] == "local_ollama_measurement"
    assert first["latency"] == "measured" and first["model"] == measurement["model"]
    assert first["sha256"] == digest(path)
    assert first["scoring_dataset"] == "synthetic_live_eval_100"
    assert report["provenance"]["tier2"]["scoring_dataset"] == "historical_m8"
    low, high = report["sweep"]
    assert low["escalation_rate"] == 1 / 32
    assert high["escalation_rate"] == 1
    assert low["cases"][0]["reason"] == "plan_validation_failure"
    assert "Malformed" in report["tier1"][0]["failures"][0]
    assert high["cases"][1]["reason"] == "low_confidence"
    assert low["cases"][1]["tier1_seconds"] == measurement["tier1"][-2]["latency_seconds"]
    assert report["all_frontier"]["gross_cost_usd"] == pytest.approx(0.0024263)
    summary = (tmp_path / "cascade-report.md").read_text()
    assert "local Ollama measurements" in summary and "simulated" not in summary
    measurement["provenance"]["case_sha256"] = "different"
    write_json(path, measurement)
    with pytest.raises(ValueError, match="disagree"):
        cascade_report.generate(project, local_results=path)


@pytest.mark.parametrize("args", [["--tier1-source", "local"], ["--local-results", "x.json"]])
def test_requires_explicit_source_and_file_together(args, tmp_path):
    with pytest.raises(SystemExit):
        cascade_report.main(["--output-dir", str(tmp_path), *args])
