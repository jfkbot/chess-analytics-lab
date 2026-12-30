"""Offline move-quality scorer, freeze, and replay checks. No network and no live model."""

import importlib.util
import json
from pathlib import Path

import chess
import pytest

from chess_analytics.analyst.move_quality import (
    CASE_SET,
    CLIP_CP,
    NO_ENGINE_INSTRUCTIONS,
    RUBRIC_VERSION,
    WITH_ENGINE_INSTRUCTIONS,
    case_set_digest,
    equivalent_cp,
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
    builder = _script("build_move_quality_v1_cases.py")
    pool = builder.collect_positions(ROOT)
    assert len(pool) > 5000
    live_eval = [
        row for row in pool.values() if row["source"] == "tests/fixtures/live_eval_100.pgn"
    ]
    assert len(live_eval) > 5000
    assert len(pool) == 6969
    assert all(row["site"] != "https://lichess.org/test0026" for row in pool.values())
    rebuilt = builder.select_cases(pool)
    assert rebuilt == cases
    assert all(case["site"] != "https://lichess.org/test0026" for case in cases)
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
    sources = {case["source"] for case in cases}
    assert "tests/fixtures/live_eval_100.pgn" in sources
    assert sources <= {
        "tests/fixtures/live_eval_100.pgn",
        "tests/fixtures/portfolio_annotated.pgn",
        "tests/fixtures/tiny.pgn",
        "tests/fixtures/maia/corpus.pgn",
    }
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
    for bad in ("e4", "", None, 12):
        parsed = score_case(best, {"status": "answered", "move": bad}, ref_best)
        assert parsed["legal"] is False
        assert parsed["correct"] is False
    refused = score_case(best, {"status": "refused"}, ref_best)
    assert refused["refused"] is True
    other = score_case(best, {"status": "error"}, ref_best)
    assert other["refused"] is True
    blunder_case = next(
        case
        for case in cases
        if case["question_type"] == "best_move"
        and max(row["cp_loss"] for row in reference["cases"][case["id"]]["moves"].values()) > 200
    )
    blunder_ref = reference["cases"][blunder_case["id"]]
    worst_uci = max(blunder_ref["moves"], key=lambda uci: blunder_ref["moves"][uci]["cp_loss"])
    worst = score_case(blunder_case, {"status": "answered", "move": worst_uci}, blunder_ref)
    assert worst["legal"] is True
    assert worst["blunder"] is True
    assert worst["in_tolerance"] is False
    mate_case = next(
        case
        for case in cases
        if case["question_type"] == "best_move"
        and reference["cases"][case["id"]]["moves"][reference["cases"][case["id"]]["best_move"]][
            "white_mate"
        ]
        is not None
    )
    mate_ref = reference["cases"][mate_case["id"]]
    mate_top = score_case(
        mate_case, {"status": "answered", "move": mate_ref["best_move"]}, mate_ref
    )
    assert mate_top["top1"] is True
    assert mate_top["cp_loss"] is None
    missed = next(uci for uci, row in mate_ref["moves"].items() if row["cp_loss"] > 200)
    missed_score = score_case(mate_case, {"status": "answered", "move": missed}, mate_ref)
    assert missed_score["cp_loss"] is None
    assert missed_score["blunder"] is True
    assert missed_score["in_tolerance"] is False
    tie_case = next(
        case
        for case in cases
        if case["question_type"] == "best_move"
        and sum(
            1 for row in reference["cases"][case["id"]]["moves"].values() if row["cp_loss"] == 0
        )
        > 1
    )
    tie_ref = reference["cases"][tie_case["id"]]
    tied = next(
        uci
        for uci, row in tie_ref["moves"].items()
        if row["cp_loss"] == 0 and uci != tie_ref["best_move"]
    )
    tied_score = score_case(tie_case, {"status": "answered", "move": tied}, tie_ref)
    assert tied_score["in_tolerance"] is True
    assert tied_score["top1"] is False
    assert tied_score["correct"] is True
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
    assert scored["legal_move_wilson"]["method"] == "wilson"
    assert scored["top1_wilson"]["trials"] == 50
    assert scored["average_centipawn_loss"] is None or scored["average_centipawn_loss"] <= CLIP_CP
    assert any(row["cp_loss"] is not None and row["cp_loss"] > CLIP_CP for row in scored["rows"])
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


def test_reference_hash_fails_closed_when_file_changes(tmp_path):
    cases = tmp_path / "evals/cases"
    refs = tmp_path / "evals/references"
    cases.mkdir(parents=True)
    refs.mkdir(parents=True)
    (cases / "move_quality_v1.json").write_text(
        (ROOT / "evals/cases/move_quality_v1.json").read_text()
    )
    (cases / "move_quality_v1_manifest.json").write_text(
        (ROOT / "evals/cases/move_quality_v1_manifest.json").read_text()
    )
    (refs / "move_quality_v1.json").write_text(
        (ROOT / "evals/references/move_quality_v1.json")
        .read_text()
        .replace('"tolerance_cp": 50', '"tolerance_cp": 51', 1)
    )
    with pytest.raises(ValueError, match="reference hash changed"):
        load_reference(tmp_path)
    replay = json.loads((ROOT / "evals/replay/move_quality_v1_harness.json").read_text())
    with pytest.raises(ValueError, match="reference hash changed"):
        score_replay(tmp_path, replay, {"cases": {}})


def test_equivalent_cp_uses_mover_side_and_mate_stand_in():
    assert equivalent_cp(40, None, white_to_move=True) == 40
    assert equivalent_cp(40, None, white_to_move=False) == -40
    assert equivalent_cp(None, 2, white_to_move=True) == 99800
    assert equivalent_cp(None, 2, white_to_move=False) == -99800
    assert equivalent_cp(None, -3, white_to_move=True) == -99700


def test_parser_error_game_is_skipped():
    path = ROOT / "tests/fixtures/tiny.pgn"
    bad = None
    with path.open() as handle:
        game_index = 0
        while True:
            game = chess.pgn.read_game(handle)
            if game is None:
                break
            if game.headers.get("Site") == "https://lichess.org/test0026":
                bad = game
                assert game_index == 25
                break
            game_index += 1
    assert bad is not None
    assert bad.errors
    assert [move.uci() for move in bad.mainline_moves()] == ["e2e4", "e7e5"]
    builder = _script("build_move_quality_v1_cases.py")
    walked: dict = {}
    builder._walk_game(walked, bad, "tests/fixtures/tiny.pgn", 25)
    assert walked
    pool = builder.collect_positions(ROOT)
    assert all(row["site"] != "https://lichess.org/test0026" for row in pool.values())
    _manifest, cases = load_cases(ROOT)
    assert all(case["site"] != "https://lichess.org/test0026" for case in cases)


def test_recorder_skips_unpinned_binary(tmp_path):
    binary = tmp_path / "engine.bin"
    binary.write_bytes(b"not-the-pinned-stockfish")
    config = tmp_path / "config"
    config.mkdir()
    (config / "engine.json").write_text(
        json.dumps({"binary_path": str(binary), "binary_sha256": digest(binary)})
    )
    module = _script("reference_move_quality_v1.py")
    assert module.read_engine_config(tmp_path) == {"reason": "engine_binary_differs"}
    assert module.main(["--project", str(tmp_path), "--write"]) == 0
