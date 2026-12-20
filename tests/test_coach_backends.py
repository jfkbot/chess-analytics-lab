"""Synthetic warehouse, fake UCI and fake Maia only."""

import os
import shutil
import time
from pathlib import Path

import chess
import duckdb
import pytest

from chess_analytics.analyst import semantic
from chess_analytics.analyst.tools import CheckedTools
from chess_analytics.coach import CoachTools, RecordedToolBackend
from chess_analytics.coach.tools import EVIDENCE_ID, numeric_fields
from chess_analytics.coach_backends import (
    CoachBackendUnavailableError,
    CoachLiveBackend,
    _mean_centipawn_loss,
)
from chess_analytics.common import digest, hash_json, read_json, write_json, writer_lock
from chess_analytics.corpus.publish import build_analytical
from chess_analytics.corpus.source import extracted_path
from chess_analytics.ingest.pipeline import ingest
from chess_analytics.marts.pipeline import build_mart
from chess_analytics.portfolio_demo import _stage_project
from chess_analytics.warehouse.snapshots import build

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "tests/fixtures/engines/fake_uci.py"
HANG = ROOT / "tests/fixtures/engines/hang_uci.py"
WEIGHTS = ROOT / "tests/fixtures/maia/distribution.json"
START = {"fen": chess.STARTING_FEN}
COMPARE = {**START, "candidates": ["a2a3", "e2e4"]}
PREDICT = {**START, "rating_self": 1500, "rating_opp": 1600}
COHORT = {
    "color": "white",
    "rating_min": 1400,
    "rating_max_exclusive": 1600,
    "base_seconds": 60,
    "increment_seconds": 0,
}


@pytest.fixture(scope="module")
def analytical_project(tmp_path_factory):
    project = tmp_path_factory.mktemp("coach") / "project"
    _stage_project(ROOT, project)
    root = project / "data"
    plan = read_json(project / "config/datasets.json")["analytical"]
    with writer_lock(root):
        ingest(project, root, "analytical", extracted_path(root, plan), plan)
        build(project, root, "analytical")
        build_analytical(project, root)
    return project


@pytest.mark.parametrize(
    "name,args",
    [
        ("list_metrics", {}),
        ("query_metric", {"metric_id": "game_draw_rate", "filters": {"sql": ""}}),
        ("compare_openings", {"filters": COHORT}),
        ("analyze_clock_pressure", {"bucket": "noon"}),
        ("evaluate_position", {"fen": ""}),
        ("evaluate_position", {"fen": "8/8/8/8/8/8/8 w - - 0 1"}),
        ("evaluate_position", {"fen": "8/8/8/8/8/8/8/8 w - -"}),
        ("evaluate_position", {"fen": chess.STARTING_FEN.ljust(129, "0")}),
        ("evaluate_position", {**START, "moves": []}),
        ("evaluate_position", {**START, "depth": True}),
        ("evaluate_position", {**START, "depth": 17}),
        ("compare_candidate_moves", {**COMPARE, "depth": 0}),
        ("compare_candidate_moves", {**COMPARE, "cohort": "all"}),
        ("compare_candidate_moves", {**START, "candidates": []}),
        ("compare_candidate_moves", {**START, "candidates": ["e2e9"]}),
        ("compare_candidate_moves", {**START, "candidates": ["a2a3"] * 2}),
        ("compare_candidate_moves", {**START, "candidates": [f"{f}2{f}3" for f in "abcdefg"]}),
        ("predict_human_moves", {**START, "rating_self": 1000}),
        ("predict_human_moves", {**PREDICT, "rating_self": True}),
        ("predict_human_moves", {**PREDICT, "rating_opp": -1}),
        ("predict_human_moves", {**PREDICT, "rating_self": 5001}),
        ("predict_human_moves", {**PREDICT, "top_k": False}),
        ("predict_human_moves", {**PREDICT, "top_k": 21}),
        ("predict_human_moves", {**PREDICT, "model": "23M"}),
    ],
)
def test_rejected_before_dispatch(name, args):
    class Forbidden:
        def execute(self, name, args):
            pytest.fail("unexpected dispatch")

    with pytest.raises(ValueError):
        CoachTools(Forbidden()).execute(name, args)


def recording(name, args):
    result = {"evidence_id": "recorded_1", "values": {"lines": [{"pv": ["e2e4", True, None]}]}}
    return {"tool": name, "args": args, "result": result}


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"values": {}},
        {"evidence_id": "1 bad", "values": {}},
        {"evidence_id": "ok", "values": []},
        {"evidence_id": "ok", "values": {"moves": [float("inf")]}},
        {"evidence_id": "ok", "values": {}, "result": {"rows": [{"cp": float("nan")}]}},
    ],
)
def test_bad_payload(payload):
    item = {**recording("evaluate_position", START), "result": payload}
    with pytest.raises(ValueError, match="payload requires"):
        CoachTools(RecordedToolBackend([item])).execute("evaluate_position", START)


def repeated(tools, name, args):
    payload = tools.execute(name, args)
    assert payload == tools.execute(name, args)
    assert EVIDENCE_ID.fullmatch(payload["evidence_id"])
    assert numeric_fields(payload["values"])
    assert payload["tool"] == name and payload["args"] == args
    return payload


def test_snapshot_metrics(analytical_project):
    tools = CoachTools(CoachLiveBackend(analytical_project))
    checked = CheckedTools(analytical_project)
    for metric, filters in (
        ("game_draw_rate", {}),
        ("opening_usage", {"family": "French Defense"}),
        ("opening_player_score", {**COHORT, "family": "French Defense"}),
        ("clock_pressure_error_proxy", {"bucket": "under_10"}),
    ):
        args = {"metric_id": metric, "filters": filters}
        result = checked.query_metric(**args)
        assert repeated(tools, "query_metric", args)["values"] == {
            k: v for k, v in result.items() if v is None or type(v) in (int, float)
        }
    args = {"metric_id": "mean_centipawn_loss", "filters": {}}
    # Three annotated games each have one 250 cp loss across five evaluable moves.
    assert repeated(tools, "query_metric", args)["values"] == {
        "mean_centipawn_loss": 50,
        "evaluable_moves": 15,
    }
    clock = repeated(tools, "analyze_clock_pressure", {"bucket": "30_to_59"})
    assert (
        clock["values"]["error_proxy_rate"]
        == checked.analyze_clock_pressure("30_to_59")["error_proxy_rate"]
    )
    filters = {**COHORT, "families": ["Sicilian Defense", "French Defense"]}
    values = repeated(tools, "compare_openings", {"filters": filters})["values"]
    comparison = checked.compare_openings(filters)
    for label, row in zip(("first", "second"), comparison["families"], strict=True):
        assert values[f"{label}_score_rate"] == row["score_rate"]
        assert values[f"{label}_games"] == row["eligible_player_games"]
    assert values["score_rate_difference_first_minus_second"] == -0.25


@pytest.mark.dbt
def test_governed_draw_rate(dbt, analytical_project, tmp_path, monkeypatch):
    project = shutil.copytree(analytical_project, tmp_path / "project")
    root = project / "data"
    with writer_lock(root):
        build_mart(project, root, "analytical", dbt)
    expected = CheckedTools(project).query_metric("game_draw_rate", {})
    calls = []
    query_rows = semantic.query_rows

    def spy(warehouse, manifest, metrics, **kwargs):
        rows = query_rows(warehouse, manifest, metrics, **kwargs)
        calls.append(metrics)
        return rows

    monkeypatch.setattr(semantic, "query_rows", spy)
    tools = CoachTools(CoachLiveBackend(project))
    payload = tools.execute("query_metric", {"metric_id": "game_draw_rate", "filters": {}})
    assert calls == [["drawn_games", "eligible_games", "game_draw_rate"]]
    assert payload["values"] == {
        key: expected[key] for key in ("numerator", "denominator", "value")
    }


def test_loss_exclusions_and_clamp(tmp_path):
    warehouse = str(tmp_path / "warehouse.duckdb")
    with duckdb.connect(warehouse) as con:
        con.execute("create table fact_game as select 'test' provider, 1 game_id")
        con.execute("""
            create table fact_move as select * from (values
                ('test', 1, null, 0, 500), ('test', 1, 0, null, 500), ('test', 1, 0, 0, null)
            ) t(provider, game_id, eval_before_cp_white, eval_after_cp_white,
                centipawn_deterioration)
        """)
    assert _mean_centipawn_loss(tmp_path) == {"evaluable_moves": 0, "mean_centipawn_loss": None}
    with duckdb.connect(warehouse) as con:
        con.execute(
            "insert into fact_move values ('test', 1, 1200, 0, 1200), ('test', 2, 20, 0, 20)"
        )
    assert _mean_centipawn_loss(tmp_path) == {"evaluable_moves": 2, "mean_centipawn_loss": 510}


def configure(project, *, missing=False, engine=ENGINE):
    binary = project / "missing" if missing else engine
    write_json(
        project / "config/engine.json",
        {"version": "1", "binary_path": str(binary), "binary_sha256": digest(engine)},
    )
    config = read_json(ROOT / "config/maia.example.json")
    model = config["models"]["23M"]
    model.update(
        weights_path=str(project / "missing" if missing else WEIGHTS),
        sha256=digest(WEIGHTS),
        bytes=WEIGHTS.stat().st_size,
    )
    config["models"] = {"23M": model}
    write_json(project / "config/maia.json", config)


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), True, "1"])
def test_invalid_engine_timeout(analytical_project, timeout):
    with pytest.raises(ValueError, match="timeout_s"):
        CoachLiveBackend(analytical_project, timeout_s=timeout)


@pytest.mark.parametrize(
    "name,args", [("evaluate_position", START), ("compare_candidate_moves", COMPARE)]
)
def test_hung_engine_is_killed_without_replay(analytical_project, tmp_path, name, args):
    project = shutil.copytree(analytical_project, tmp_path / "project")
    configure(project, engine=HANG)
    tools = CoachTools(CoachLiveBackend(project, [recording(name, args)], timeout_s=1.5))
    started = time.monotonic()
    with pytest.raises(
        CoachBackendUnavailableError, match=rf"{name} unavailable .*timed out after 1\.5s"
    ):
        tools.execute(name, args)
    assert time.monotonic() - started < 10
    pid = int((project / "engine-hang.pid").read_text())
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("hung engine survived the worker timeout")


def test_engine_hash_error_never_replays(analytical_project, tmp_path):
    project = shutil.copytree(analytical_project, tmp_path / "project")
    configure(project)
    config = project / "config/engine.json"
    write_json(config, {**read_json(config), "binary_sha256": "0" * 64})
    tools = CoachTools(CoachLiveBackend(project, [recording("evaluate_position", START)]))
    with pytest.raises(ValueError, match=r"^engine binary hash mismatch$"):
        tools.execute("evaluate_position", START)


def test_fake_engine(analytical_project, tmp_path):
    project = shutil.copytree(analytical_project, tmp_path / "project")
    configure(project)
    tools = CoachTools(CoachLiveBackend(project))
    evaluation = repeated(tools, "evaluate_position", {**START, "depth": 16})
    assert evaluation["result"]["engine"]["binary_sha256"] == digest(ENGINE)
    assert evaluation["values"]["depth"] == 16
    compared = repeated(tools, "compare_candidate_moves", COMPARE)
    assert compared["result"]["cohort"] == "elite_reference"
    assert compared["values"]["a2a3_cp_loss_vs_best"] == 0
    dataset = CheckedTools(project).dataset_id
    for payload in (evaluation, compared):
        material = [dataset, payload["tool"], payload["args"], payload["result"]]
        assert payload["evidence_id"] == "ev_" + hash_json(material)[:20]
    public = tools.execute("compare_candidate_moves", {**COMPARE, "cohort": "rated_public"})
    assert public["result"]["cohort"] == "rated_public"
    assert public["evidence_id"] != compared["evidence_id"]


def test_fake_maia(analytical_project, tmp_path, monkeypatch):
    project = shutil.copytree(analytical_project, tmp_path / "project")
    configure(project)
    tools = CoachTools(CoachLiveBackend(project, [recording("predict_human_moves", PREDICT)]))
    prediction = repeated(tools, "predict_human_moves", PREDICT)
    assert prediction["values"]["e2e4_probability"] == 0.625
    assert prediction["result"]["provenance"]["weights_sha256"] == digest(WEIGHTS)
    jitter = prediction["result"]
    jitter["moves"][0]["probability"] += 1e-6
    monkeypatch.setattr(CheckedTools, "predict_human_moves", lambda self, **kwargs: jitter)
    assert tools.execute("predict_human_moves", PREDICT)["evidence_id"] == prediction["evidence_id"]
    jitter["reason"] = "maia_unavailable"
    assert tools.execute("predict_human_moves", PREDICT)["evidence_id"] == "recorded_1"


@pytest.mark.parametrize("missing", [False, True])
def test_recorded_fallback(analytical_project, tmp_path, missing):
    project = shutil.copytree(analytical_project, tmp_path / "project")
    if missing:
        configure(project, missing=True)
    calls = [
        ("evaluate_position", START),
        ("compare_candidate_moves", COMPARE),
        ("predict_human_moves", {**PREDICT, "top_k": 20}),
    ]
    items = [recording(name, args) for name, args in calls]
    replay = CoachTools(CoachLiveBackend(project, RecordedToolBackend(items)))
    unavailable = CoachTools(CoachLiveBackend(project))
    for name, args in calls:
        assert replay.execute(name, args) == {
            **recording(name, args)["result"],
            "tool": name,
            "args": args,
        }
        with pytest.raises(CoachBackendUnavailableError, match=r"missing|configured"):
            unavailable.execute(name, args)
    with pytest.raises(CoachBackendUnavailableError, match="no matching recording"):
        replay.execute("predict_human_moves", PREDICT)


def test_illegal_positions_never_replayed(analytical_project):
    for name, args, error in (
        ("evaluate_position", {"fen": "8/8/8/8/8/8/8/8 w - - 0 1"}, "invalid fen"),
        ("compare_candidate_moves", {**START, "candidates": ["e2e5"]}, "illegal candidate"),
    ):
        tools = CoachTools(CoachLiveBackend(analytical_project, [recording(name, args)]))
        with pytest.raises(ValueError, match=error):
            tools.execute(name, args)
