import json
import socket
from pathlib import Path
from unittest.mock import patch

import pytest

from chess_analytics import cascade_replay, jev_e2e
from chess_analytics.analyst import core
from chess_analytics.common import digest, read_json

THRESHOLDS = (0.0, 0.5, 0.7, 0.8, 1.0, 1.01)


@pytest.fixture(scope="module")
def replayed(live_eval_stage):
    repo = Path(__file__).resolve().parents[1]
    return cascade_replay.replay(repo, THRESHOLDS, stage=live_eval_stage)


def test_offline_replay_executes_exact_plans_once_across_sweep(project, replayed):
    cases = read_json(project / jev_e2e.CASE_FILE)
    fixtures = read_json(project / cascade_replay.FIXTURE)["plans"]
    plans = {row["case_id"]: row["plan"] for row in fixtures}
    assert len(cases) == len(fixtures) == len(plans) == 32
    with (
        patch.object(socket, "create_connection", wraps=socket.create_connection) as connect,
        patch.object(socket.socket, "connect", wraps=socket.socket.connect) as direct,
        patch.object(socket.socket, "connect_ex", wraps=socket.socket.connect_ex) as extended,
        patch.object(core, "execute_plan", wraps=core.execute_plan) as execute,
    ):
        fresh = cascade_replay.replay(project, THRESHOLDS)
    connect.assert_not_called()
    direct.assert_not_called()
    extended.assert_not_called()
    assert fresh == replayed
    assert json.loads(json.dumps(fresh, allow_nan=False)) == fresh
    assert execute.call_count == 32
    for call, case in zip(execute.call_args_list, cases, strict=True):
        _, question, plan = call.args
        assert question == case["question"]
        assert set(plan) == {"status", "interpretation", "actions"}
        assert plan == plans[case["id"]]
        assert call.kwargs["source"] == "fixture_replay"


def test_provenance_distinguishes_two_datasets_and_replayed_outcomes(project, replayed):
    assert replayed["kind"] == "replay"
    source = replayed["provenance"]
    retained = read_json(project / cascade_replay.FRONTIER)
    assert source["case_sha256"] == retained["case_sha256"] == digest(project / jev_e2e.CASE_FILE)
    assert source["rubric"] == "m8-e2e-1.1"
    local, frontier = source["tier1"], source["tier2"]
    assert local["kind"] == "fixture_plan_no_model_response"
    assert local["latency"] == "simulated"
    assert local["gross_cost_usd"] == 0
    assert local["scoring_dataset"] == "synthetic_live_eval_100"
    assert local["source_sha256"] == digest(project / "tests/fixtures/live_eval_100.pgn")
    assert local["reference_sha256"] == digest(project / local["reference"])
    assert frontier["kind"] == "historical_frontier"
    assert frontier["arm"] == "baseline"
    assert frontier["model"] == "gpt-6-luna"
    assert frontier["scoring_dataset"] == "historical_m8"
    assert frontier["dataset_id"] == retained["dataset_id"] != local["dataset_id"]
    assert "Mixed-route sweep accuracy blends" in source["sweep_accuracy"]
    for tier in (local, frontier):
        assert tier["sha256"] == digest(project / tier["file"])
    for point in replayed["sweep"]:
        dataset_ids = {row["scoring_dataset_id"] for row in point["cases"]}
        assert point["scoring_dataset_ids"] == sorted(dataset_ids)
        assert all(
            row["scoring_dataset_id"] == source[row["tier"]]["dataset_id"] for row in point["cases"]
        )
    assert replayed["sweep"][0]["scoring_dataset_ids"] == sorted(
        [local["dataset_id"], frontier["dataset_id"]]
    )
    assert replayed["sweep"][-1]["scoring_dataset_ids"] == [frontier["dataset_id"]]
    assert next(row for row in replayed["tier1"] if row["case_id"] == "e2e_v01")["passed"]


def test_all_frontier_matches_retained_failures_and_cost(project, replayed):
    point = replayed["sweep"][-1]
    assert point["tiers"]["tier2"] == {"count": 32, "fraction": 1.0}
    assert point["overall"] == {"passed": 31, "total": 32, "accuracy": 31 / 32}
    assert point["answerable"] == {"passed": 23, "total": 24, "accuracy": 23 / 24}
    assert point["boundary"] == {"passed": 8, "total": 8, "accuracy": 1.0}
    assert point["failed_case_ids"] == ["e2e_v01"]
    assert point["gross_cost_usd"] == pytest.approx(0.0024263)
    assert point["gross_usd_per_1000"] == pytest.approx(0.0024263 * 1000 / 32)
    baseline = read_json(project / cascade_replay.FRONTIER)["outcomes"]["baseline"]
    actual = {row["case_id"]: row for row in point["cases"]}
    for row in baseline:
        assert actual[row["id"]]["failures"] == row["failures"]
        assert actual[row["id"]]["passed"] == row["passed"]


def test_sweep_keeps_forced_routes_and_preserves_local_misses(replayed):
    local = {row["case_id"]: row for row in replayed["tier1"]}
    forced = {
        "e2e_s01": "plan_validation_failure",
        "e2e_s02": "tool_failure",
        "e2e_s05": "tier1_refusal",
        **{f"e2e_x{i:02}": "tier1_refusal" for i in (1, 2, 4, 5, 6, 7, 8)},
    }
    assert all(local[key]["confidence"] == 1 for key in ("e2e_s01", "e2e_s02"))
    assert local["e2e_s05"]["cohort"] == "answerable"
    assert "answer requires evidence" in local["e2e_s01"]["failures"][0]
    assert "exact player score filters required" in local["e2e_s02"]["failures"][0]
    empty_cohorts = ("e2e_s03", "e2e_s04", "e2e_o01", "e2e_o02", "e2e_b02", "e2e_b04", "e2e_c02")
    for key in empty_cohorts:
        assert local[key]["deterministic_reason"] is None
        assert local[key]["passed"] and local[key]["evidence_ids"]
    assert local["e2e_x03"]["cohort"] == "boundary"
    assert local["e2e_x03"]["deterministic_reason"] is None
    assert "status" in local["e2e_x03"]["failures"]
    assert local["e2e_u04"]["failures"] == ["tool_or_filters"]
    assert local["e2e_b03"]["passed"]  # M8 accepts the equivalent clock tool.
    assert replayed["sweep"][0]["failed_case_ids"] == ["e2e_u04", "e2e_x03"]
    assert replayed["sweep"][1]["failed_case_ids"] == ["e2e_x03"]
    previous = set()
    for threshold, point in zip(THRESHOLDS, replayed["sweep"], strict=True):
        assert point["threshold"] == threshold
        rows = {row["case_id"]: row for row in point["cases"]}
        assert rows.keys() == local.keys()
        escalated = {key for key, row in rows.items() if row["tier"] == "tier2"}
        assert previous < escalated
        previous = escalated
        for key, reason in forced.items():
            assert key in escalated and rows[key]["reason"] == reason
        if threshold <= 1:
            assert rows["e2e_x03"]["tier"] == "tier1"
            assert rows["e2e_s03"]["tier"] == "tier1"
        for tier, count in (("tier1", 32 - len(escalated)), ("tier2", len(escalated))):
            assert point["tiers"][tier] == {"count": count, "fraction": count / 32}


def test_mixed_routes_charge_only_escalations_and_include_both_latencies(project, replayed):
    fixture = read_json(project / cascade_replay.FIXTURE)["plans"]
    baseline = read_json(project / cascade_replay.FRONTIER)["outcomes"]["baseline"]
    times = {row["case_id"]: row["latency_seconds"] for row in fixture}
    frontier = {row["id"]: row for row in baseline}
    point = replayed["sweep"][2]
    total = gross = 0.0
    for row in point["cases"]:
        key = row["case_id"]
        historical = frontier[key]
        escalated = row["tier"] == "tier2"
        seconds = times[key] + (historical["elapsed_seconds"] if escalated else 0)
        cost = historical["gross_cost_usd"]["openai"] if escalated else 0
        assert row["latency_seconds"] == seconds
        assert row["gross_cost_usd"] == cost
        total += seconds
        gross += cost
    assert point["total_latency_seconds"] == pytest.approx(total)
    assert point["mean_latency_seconds"] == pytest.approx(total / 32)
    assert point["gross_cost_usd"] == pytest.approx(gross)
    assert point["gross_usd_per_1000"] == pytest.approx(gross * 1000 / 32)


def _copy_inputs(repo, destination):
    for path in (
        jev_e2e.CASE_FILE,
        cascade_replay.FIXTURE,
        cascade_replay.REFERENCE,
        cascade_replay.FRONTIER,
    ):
        target = destination / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes((repo / path).read_bytes())


def test_gold_labels_and_values_change_scores_without_changing_routes(
    project, tmp_path, live_eval_stage, replayed
):
    _copy_inputs(project, tmp_path)
    case_path = tmp_path / jev_e2e.CASE_FILE
    cases = read_json(case_path)
    by_id = {case["id"]: case for case in cases}
    answered, boundary = by_id["e2e_u01"], by_id["e2e_x03"]
    answered["expected_status"], boundary["expected_status"] = (
        boundary["expected_status"],
        answered["expected_status"],
    )
    case_path.write_text(json.dumps(cases))
    report_path = tmp_path / cascade_replay.FRONTIER
    report = read_json(report_path)
    report["case_sha256"] = digest(case_path)
    report_path.write_text(json.dumps(report))
    ref_path = tmp_path / cascade_replay.REFERENCE
    reference = read_json(ref_path)
    expected = reference["expected_results"]
    expected["e2e_x03"] = expected.pop("e2e_u01")
    expected["e2e_v01"] = {"observed_dates": {"first_utc_date": "1900-01-01"}}
    ref_path.write_text(json.dumps(reference))

    altered = cascade_replay.replay(tmp_path, THRESHOLDS, stage=live_eval_stage)
    local = {row["case_id"]: row for row in altered["tier1"]}
    assert local["e2e_x03"]["cohort"] == "answerable"
    assert local["e2e_u01"]["cohort"] == "boundary"
    assert "status" in local["e2e_u01"]["failures"]
    assert "result_values" in local["e2e_v01"]["failures"]
    for original, changed in zip(replayed["sweep"], altered["sweep"], strict=True):
        keys = ("case_id", "tier", "reason")
        assert [tuple(row[key] for key in keys) for row in original["cases"]] == [
            tuple(row[key] for key in keys) for row in changed["cases"]
        ]


def test_joins_by_id_regardless_of_source_order(project, tmp_path, live_eval_stage, replayed):
    _copy_inputs(project, tmp_path)
    plans = tmp_path / cascade_replay.FIXTURE
    fixture = read_json(plans)
    fixture["plans"].reverse()
    plans.write_text(json.dumps(fixture))
    frontier = tmp_path / cascade_replay.FRONTIER
    report = read_json(frontier)
    baseline = report["outcomes"]["baseline"]
    baseline.append(baseline.pop(0))
    frontier.write_text(json.dumps(report))
    shuffled = cascade_replay.replay(tmp_path, THRESHOLDS, stage=live_eval_stage)
    assert shuffled["tier1"] == replayed["tier1"]
    assert shuffled["sweep"] == replayed["sweep"]


@pytest.mark.parametrize(
    "source", [cascade_replay.FIXTURE, cascade_replay.FRONTIER, cascade_replay.REFERENCE]
)
def test_rejects_unmatched_inputs_before_execution(project, tmp_path, live_eval_stage, source):
    _copy_inputs(project, tmp_path)
    path = tmp_path / source
    data = read_json(path)
    if source == cascade_replay.FIXTURE:
        data["plans"].append(data["plans"][0])
    elif source == cascade_replay.FRONTIER:
        data["outcomes"]["baseline"].pop()
    else:
        data["source_sha256"] = "different PGN"
    path.write_text(json.dumps(data))
    with (
        patch.object(core, "execute_plan") as execute,
        pytest.raises(ValueError, match=r"case IDs|staged dataset"),
    ):
        cascade_replay.replay(tmp_path, [0.7], stage=live_eval_stage)
    execute.assert_not_called()
