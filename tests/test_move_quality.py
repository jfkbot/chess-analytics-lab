"""Offline move-quality scorer, freeze, and replay checks. No network and no live model."""

import importlib.util
import json
from pathlib import Path

import chess
import pytest

from chess_analytics.analyst.move_quality import (
    CASE_SET,
    NO_ENGINE_INSTRUCTIONS,
    RUBRIC_VERSION,
    WITH_ENGINE_INSTRUCTIONS,
    case_set_digest,
    instructions_sha256,
    load_cases,
    load_reference,
    score_case,
    score_replay,
)
from chess_analytics.common import digest

ROOT = Path(__file__).resolve().parents[1]


def _script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.removesuffix(".py"), path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_frozen_cases_match_manifest_and_builder():
    manifest, cases = load_cases(ROOT)
    assert manifest["case_set"] == CASE_SET
    assert manifest["cases"] == 100
    assert len(cases) == 100
    assert {case["split"] for case in cases} == {"holdout"}
    assert case_set_digest(cases) == manifest["case_set_sha256"]
    assert digest(ROOT / "evals/cases/move_quality_v1.json") == manifest["case_file_sha256"]
    rebuilt = _script("build_move_quality_v1_cases.py").select_cases(
        _script("build_move_quality_v1_cases.py").collect_positions(ROOT)
    )
    assert rebuilt == cases
    strata = {(case["phase"], case["difficulty"]) for case in cases}
    assert strata == {
        ("opening", "easy"),
        ("opening", "medium"),
        ("opening", "hard"),
        ("middlegame", "easy"),
        ("middlegame", "medium"),
        ("middlegame", "hard"),
        ("endgame", "easy"),
        ("endgame", "medium"),
        ("endgame", "hard"),
    }
    types = {case["question_type"] for case in cases}
    assert types == {"best_move", "evaluate_candidate"}
    for case in cases:
        board = chess.Board(case["fen"])
        assert board.legal_moves.count() > 0
        if case["question_type"] == "evaluate_candidate":
            move = chess.Move.from_uci(case["candidate_move"])
            assert move in board.legal_moves


def test_reference_manifest_and_skip_without_engine(tmp_path):
    manifest, cases = load_cases(ROOT)
    reference = load_reference(ROOT)
    assert reference is not None
    assert digest(ROOT / "evals/references/move_quality_v1.json") == manifest["reference_sha256"]
    assert reference["case_set_sha256"] == manifest["case_set_sha256"]
    assert (
        reference["engine"]["binary_sha256"]
        == "00628bd9c9855c1b7ff93d7f8d51b413586cdc6336fe637f9a14a61531a05aca"
    )
    assert reference["engine"]["settings"]["depth"] == 12
    assert reference["tolerance_cp"] == 50
    for case in cases:
        row = reference["cases"][case["id"]]
        board = chess.Board(case["fen"])
        legal = {move.uci() for move in board.legal_moves}
        assert set(row["moves"]) == legal
        assert row["best_move"] in row["acceptable_moves"]
        assert set(row["acceptable_moves"]) <= legal
    module = _script("reference_move_quality_v1.py")
    assert module.main(["--project", str(tmp_path)]) == 0
    skipped = module.compare_reference(tmp_path)
    assert skipped == {"status": "skipped", "reason": "engine_not_configured"}


def test_scorer_marks_legal_top1_tolerance_blunder_and_refusal():
    _manifest, cases = load_cases(ROOT)
    reference = load_reference(ROOT)
    best = next(case for case in cases if case["question_type"] == "best_move")
    candidate = next(case for case in cases if case["question_type"] == "evaluate_candidate")
    ref_best = reference["cases"][best["id"]]
    board = chess.Board(best["fen"])
    top = score_case(best, {"status": "answered", "move": ref_best["best_move"]}, ref_best)
    assert top["legal"] is True
    assert top["top1"] is True
    assert top["in_tolerance"] is True
    assert top["correct"] is True
    illegal = score_case(best, {"status": "answered", "move": "a1a1"}, ref_best)
    assert illegal["legal"] is False
    assert illegal["correct"] is False
    refused = score_case(best, {"status": "refused"}, ref_best)
    assert refused["refused"] is True
    worst_uci = max(ref_best["moves"], key=lambda uci: ref_best["moves"][uci]["cp_loss"])
    worst = score_case(best, {"status": "answered", "move": worst_uci}, ref_best)
    assert worst["legal"] is True
    if ref_best["moves"][worst_uci]["cp_loss"] > 200:
        assert worst["blunder"] is True
        assert worst["in_tolerance"] is False
    expected = (
        candidate["candidate_move"] in reference["cases"][candidate["id"]]["acceptable_moves"]
    )
    yes = score_case(
        candidate,
        {"status": "answered", "acceptable": True},
        reference["cases"][candidate["id"]],
    )
    no = score_case(
        candidate,
        {"status": "answered", "acceptable": False},
        reference["cases"][candidate["id"]],
    )
    assert yes["correct"] is expected
    assert no["correct"] is (not expected)
    assert board.legal_moves.count() > 0


def test_replay_dry_run_and_instruction_hashes(tmp_path):
    replay = json.loads((ROOT / "evals/replay/move_quality_v1_harness.json").read_text())
    assert replay["kind"] == "recorded_replay_no_model_call"
    assert replay["instructions_sha256"] == instructions_sha256(NO_ENGINE_INSTRUCTIONS)
    assert instructions_sha256(NO_ENGINE_INSTRUCTIONS) != instructions_sha256(
        WITH_ENGINE_INSTRUCTIONS
    )
    scored = score_replay(ROOT, replay, load_reference(ROOT))
    assert scored["cases"] == 100
    assert scored["kind"] == "move-quality replay score; not a live model result"
    assert scored["rubric_version"] == RUBRIC_VERSION
    assert scored["refusal_rate"] == 0.01
    assert scored["cost_usd"] == 0
    assert scored["reference_used"] is True
    cli = _script("score_move_quality_v1.py")
    assert cli.main(["--project", str(ROOT), "--dry-run"]) == 0
    missing = score_replay(ROOT, replay, None)
    assert missing["reference_used"] is False
    assert missing["legal_move_rate"] is not None


def test_case_hash_fails_closed_when_file_changes(tmp_path):
    destination = tmp_path / "evals/cases"
    destination.mkdir(parents=True)
    (destination / "move_quality_v1.json").write_text(
        (ROOT / "evals/cases/move_quality_v1.json").read_text().replace("mq_001", "mq_999", 1)
    )
    (destination / "move_quality_v1_manifest.json").write_text(
        (ROOT / "evals/cases/move_quality_v1_manifest.json").read_text()
    )
    with pytest.raises(ValueError, match="hash changed"):
        load_cases(tmp_path)
