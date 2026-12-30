"""Offline scorer for the frozen move-quality holdout.

Stockfish scores are depth-limited evidence, not ground truth. This module
does not call a model, does not read an API key, and does not edit the
historical live-eval scorers.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import chess

from chess_analytics.analyst.live_stats import wilson_interval
from chess_analytics.common import digest

RUBRIC_VERSION = "move-quality-1.0"
CASE_SET = "move_quality_v1"
TOLERANCE_CP = 50
BLUNDER_CP = 200
CLIP_CP = 1000
MATE_BASE = 100_000
MATE_STEP = 100
PINNED_ENGINE_SHA256 = "00628bd9c9855c1b7ff93d7f8d51b413586cdc6336fe637f9a14a61531a05aca"
CASES_PATH = "evals/cases/move_quality_v1.json"
MANIFEST_PATH = "evals/cases/move_quality_v1_manifest.json"
REFERENCE_PATH = "evals/references/move_quality_v1.json"
REPLAY_PATH = "evals/replay/move_quality_v1_harness.json"

NO_ENGINE_INSTRUCTIONS = """Answer the chess question using only the position in the prompt.
Return JSON with status answered or refused.
For a best-move question, include one UCI move.
For a candidate-move question, include acceptable true or false.
A refused answer is allowed. Do not invent a move that is not legal.
The engine score, if you mention one, is depth-limited evidence, not ground truth.
"""

WITH_ENGINE_INSTRUCTIONS = """Answer the chess question using the position in the prompt.
You may use the local engine tools evaluate_position and compare_candidate_moves.
Return JSON with status answered or refused.
For a best-move question, include one UCI move.
For a candidate-move question, include acceptable true or false.
A refused answer is allowed. Do not invent a move that is not legal.
Engine scores are depth-limited evidence, not ground truth.
"""


def instructions_sha256(instructions: str) -> str:
    return hashlib.sha256(instructions.encode("utf-8")).hexdigest()


def case_set_digest(cases: list) -> str:
    payload = json.dumps(sorted(cases, key=lambda case: case["id"]), sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def load_cases(project: Path) -> tuple[dict, list]:
    manifest = json.loads((project / MANIFEST_PATH).read_text())
    cases = json.loads((project / CASES_PATH).read_text())
    if case_set_digest(cases) != manifest["case_set_sha256"]:
        raise ValueError("move-quality case set hash changed")
    if digest(project / CASES_PATH) != manifest["case_file_sha256"]:
        raise ValueError("move-quality case file hash changed")
    return manifest, cases


def load_reference(project: Path) -> dict | None:
    path = project / REFERENCE_PATH
    if not path.is_file():
        return None
    manifest = json.loads((project / MANIFEST_PATH).read_text())
    expected = manifest.get("reference_sha256")
    if not isinstance(expected, str) or digest(path) != expected:
        raise ValueError("move-quality reference hash changed")
    return json.loads(path.read_text())


def equivalent_cp(white_cp: int | None, white_mate: int | None, *, white_to_move: bool) -> int:
    """Map a recorded score to a mover-side number. Mate uses a fixed stand-in."""
    if white_mate is not None:
        signed = MATE_BASE - MATE_STEP * abs(white_mate)
        if white_mate < 0:
            signed = -signed
        return signed if white_to_move else -signed
    if white_cp is None:
        raise ValueError("reference score is missing")
    return white_cp if white_to_move else -white_cp


def score_case(case: dict, answer: dict, reference: dict | None) -> dict:
    """Score one replayed answer. Missing reference still scores legality and refusal."""
    board = chess.Board(case["fen"])
    status = answer.get("status")
    refused = status == "refused"
    result = {
        "answered": status == "answered",
        "blunder": False,
        "case_id": case["id"],
        "correct": False,
        "cp_loss": None,
        "in_tolerance": False,
        "legal": False,
        "question_type": case["question_type"],
        "refused": refused,
        "rubric_version": RUBRIC_VERSION,
        "top1": False,
    }
    if refused or status != "answered":
        result["refused"] = True
        return result
    if case["question_type"] == "best_move":
        return _score_best_move(board, case, answer, reference, result)
    return _score_candidate(board, case, answer, reference, result)


def score_replay(project: Path, replay: dict, reference: dict | None = None) -> dict:
    """Score a replay file against the frozen cases. Replay is not a live result."""
    manifest, cases = load_cases(project)
    if reference is not None:
        checked = load_reference(project)
        if checked is None:
            raise ValueError("move-quality reference hash changed")
    by_id = {case["id"]: case for case in cases}
    answers = {row["case_id"]: row for row in replay.get("answers", [])}
    scored = []
    for case in cases:
        answer = answers.get(case["id"], {"status": "refused"})
        ref_case = None if reference is None else reference.get("cases", {}).get(case["id"])
        scored.append(score_case(case, answer, ref_case))
    extra = sorted(set(answers) - set(by_id))
    if extra:
        raise ValueError(f"replay has unknown case ids: {extra[:3]}")
    return summarize(manifest, replay, scored, reference is not None)


def summarize(manifest: dict, replay: dict, scored: list[dict], has_reference: bool) -> dict:
    best = [row for row in scored if row["question_type"] == "best_move"]
    answered_best = [row for row in best if row["answered"]]
    legal_best = [row for row in answered_best if row["legal"]]
    clipped = [min(row["cp_loss"], CLIP_CP) for row in legal_best if row["cp_loss"] is not None]
    correct = sum(1 for row in scored if row["correct"])
    cost = _replay_cost(replay)
    legal_hits = len(legal_best)
    top1_hits = sum(1 for row in best if row["top1"])
    in_tolerance_hits = sum(1 for row in scored if row["in_tolerance"])
    blunder_hits = sum(1 for row in legal_best if row["blunder"])
    refusal_hits = sum(1 for row in scored if row["refused"])
    return {
        "arm": replay.get("arm"),
        "average_centipawn_loss": None if not clipped else sum(clipped) / len(clipped),
        "average_centipawn_loss_n": len(clipped),
        "blunder_rate": _rate(blunder_hits, len(legal_best)),
        "blunder_wilson": _wilson(blunder_hits, len(legal_best)),
        "case_set_sha256": manifest["case_set_sha256"],
        "cases": len(scored),
        "correct": correct,
        "cost_per_correct_answer": None if correct == 0 else cost / correct,
        "cost_usd": cost,
        "in_tolerance_rate": _rate(in_tolerance_hits, len(scored)),
        "in_tolerance_wilson": _wilson(in_tolerance_hits, len(scored)),
        "instructions_sha256": replay.get("instructions_sha256"),
        "kind": "move-quality replay score; not a live model result",
        "legal_move_rate": _rate(legal_hits, len(answered_best)),
        "legal_move_wilson": _wilson(legal_hits, len(answered_best)),
        "reference_used": has_reference,
        "refusal_rate": _rate(refusal_hits, len(scored)),
        "refusal_wilson": _wilson(refusal_hits, len(scored)),
        "rubric_version": RUBRIC_VERSION,
        "top1_match_rate": _rate(top1_hits, len(best)),
        "top1_wilson": _wilson(top1_hits, len(best)),
        "rows": scored,
    }


def _score_best_move(board, case, answer, reference, result) -> dict:
    move_text = answer.get("move")
    move = _legal_move(board, move_text)
    result["legal"] = move is not None
    if move is None or reference is None:
        return result
    played = reference["moves"].get(move.uci())
    best = reference["moves"].get(reference["best_move"])
    if played is None or best is None:
        return result
    mate_involved = best.get("white_mate") is not None or played.get("white_mate") is not None
    result["cp_loss"] = None if mate_involved else played["cp_loss"]
    result["top1"] = move.uci() == reference["best_move"]
    result["in_tolerance"] = move.uci() in reference["acceptable_moves"]
    result["blunder"] = played["cp_loss"] > BLUNDER_CP
    result["correct"] = result["in_tolerance"]
    return result


def _wilson(successes: int, trials: int) -> dict | None:
    if trials < 1:
        return None
    return wilson_interval(successes, trials)


def _score_candidate(board, case, answer, reference, result) -> dict:
    candidate = case["candidate_move"]
    result["legal"] = _legal_move(board, candidate) is not None
    acceptable = answer.get("acceptable")
    if not isinstance(acceptable, bool) or reference is None:
        return result
    expected = candidate in reference["acceptable_moves"]
    result["in_tolerance"] = acceptable is expected
    result["correct"] = result["in_tolerance"]
    result["top1"] = False
    return result


def _legal_move(board: chess.Board, text: object) -> chess.Move | None:
    if not isinstance(text, str):
        return None
    try:
        move = chess.Move.from_uci(text)
    except ValueError:
        return None
    if move not in board.legal_moves:
        return None
    return move


def _rate(part: int, whole: int) -> float | None:
    if whole == 0:
        return None
    return part / whole


def _replay_cost(replay: dict) -> float:
    total = 0.0
    if isinstance(replay.get("cost_usd"), int | float) and not isinstance(
        replay.get("cost_usd"), bool
    ):
        total = float(replay["cost_usd"])
    for row in replay.get("answers", []):
        value = row.get("cost_usd", 0)
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        total += float(value)
    return total
