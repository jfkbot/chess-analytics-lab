"""Freeze the move_quality_v1 holdout from committed PGN fixtures.

The builder does not call Stockfish and does not call a model. Later-phase
positions come from a fixed continuation of the short fixture games.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import chess
import chess.pgn

from chess_analytics.analyst.move_quality import (
    CASE_SET,
    NO_ENGINE_INSTRUCTIONS,
    WITH_ENGINE_INSTRUCTIONS,
    case_set_digest,
    instructions_sha256,
)
from chess_analytics.common import digest, write_json

PROJECT = Path(__file__).resolve().parents[1]
FIXTURES = (
    "tests/fixtures/live_eval_100.pgn",
    "tests/fixtures/portfolio_annotated.pgn",
    "tests/fixtures/tiny.pgn",
    "tests/fixtures/maia/corpus.pgn",
)
CASE_COUNT = 100
MAX_PLY = 80
QUOTAS = {
    ("opening", "easy"): 12,
    ("opening", "medium"): 11,
    ("opening", "hard"): 11,
    ("middlegame", "easy"): 11,
    ("middlegame", "medium"): 11,
    ("middlegame", "hard"): 11,
    ("endgame", "easy"): 11,
    ("endgame", "medium"): 11,
    ("endgame", "hard"): 11,
}
VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}


def fen_key(board: chess.Board) -> str:
    return " ".join(board.fen().split()[:4])


def non_king_pieces(board: chess.Board) -> int:
    return sum(1 for piece in board.piece_map().values() if piece.piece_type != chess.KING)


def phase_of(board: chess.Board, ply: int) -> str:
    remaining = non_king_pieces(board)
    queens = len(board.pieces(chess.QUEEN, chess.WHITE)) + len(
        board.pieces(chess.QUEEN, chess.BLACK)
    )
    if remaining <= 10 or (queens == 0 and remaining <= 12):
        return "endgame"
    if ply <= 20:
        return "opening"
    return "middlegame"


def material_gap(board: chess.Board) -> int:
    gap = 0
    for piece in board.piece_map().values():
        value = VALUES[piece.piece_type]
        gap += value if piece.color == chess.WHITE else -value
    return abs(gap)


def difficulty_of(board: chess.Board, ply: int) -> str:
    legal = board.legal_moves.count()
    captures = sum(1 for move in board.legal_moves if board.is_capture(move))
    if board.is_check() or captures >= 3 or legal <= 6:
        return "hard"
    if ply <= 10 or material_gap(board) >= 5:
        return "easy"
    return "medium"


def pick_continuation(board: chess.Board, salt: str) -> chess.Move:
    legal = list(board.legal_moves)
    captures = [move for move in legal if board.is_capture(move)]
    pool = captures or legal

    def rank(move: chess.Move) -> tuple:
        captured = board.piece_at(move.to_square)
        capture_value = VALUES[captured.piece_type] if captured else 0
        if board.is_en_passant(move):
            capture_value = 1
        board.push(move)
        gives_check = board.is_check()
        board.pop()
        mover = board.piece_at(move.from_square)
        piece_move = 0 if mover is not None and mover.piece_type == chess.PAWN else 1
        dest_file = chess.square_file(move.to_square)
        dest_rank = chess.square_rank(move.to_square)
        center = -(abs(dest_file - 3.5) + abs(dest_rank - 3.5))
        tie = hashlib.sha256(f"{salt}:{move.uci()}".encode()).hexdigest()
        return (capture_value, 1 if gives_check else 0, piece_move, center, tie)

    return max(pool, key=rank)


def collect_positions(project: Path) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for relative in FIXTURES:
        path = project / relative
        with path.open() as handle:
            game_index = 0
            while True:
                game = chess.pgn.read_game(handle)
                if game is None:
                    break
                if game.errors:
                    game_index += 1
                    continue
                _walk_game(found, game, relative, game_index)
                game_index += 1
    return found


def select_cases(positions: dict[str, dict]) -> list[dict]:
    buckets: dict[tuple[str, str], list[dict]] = {key: [] for key in QUOTAS}
    for row in positions.values():
        buckets[(row["phase"], row["difficulty"])].append(row)
    chosen: list[dict] = []
    for key, quota in QUOTAS.items():
        rows = sorted(
            buckets[key], key=lambda row: hashlib.sha256(row["fen_key"].encode()).hexdigest()
        )
        if len(rows) < quota:
            raise ValueError(f"not enough positions for {key}: {len(rows)} < {quota}")
        chosen.extend(rows[:quota])
    chosen.sort(key=lambda row: (row["phase"], row["difficulty"], row["fen_key"]))
    cases = []
    for index, row in enumerate(chosen, start=1):
        question_type = "best_move" if index % 2 else "evaluate_candidate"
        cases.append(_case(index, row, question_type))
    if len(cases) != CASE_COUNT:
        raise ValueError(f"expected {CASE_COUNT} cases, built {len(cases)}")
    return cases


def write_cases(project: Path) -> dict:
    cases = select_cases(collect_positions(project))
    case_path = project / "evals/cases/move_quality_v1.json"
    write_json(case_path, cases)
    manifest = {
        "built_by": "scripts/build_move_quality_v1_cases.py",
        "canonicalization": "sha256 of json.dumps(cases sorted by id, sort_keys=True) utf-8",
        "case_file": "evals/cases/move_quality_v1.json",
        "case_file_sha256": digest(case_path),
        "case_set": CASE_SET,
        "case_set_sha256": case_set_digest(cases),
        "cases": len(cases),
        "fixtures": list(FIXTURES),
        "holdout": True,
        "instructions": {
            "no_engine": instructions_sha256(NO_ENGINE_INSTRUCTIONS),
            "with_engine": instructions_sha256(WITH_ENGINE_INSTRUCTIONS),
        },
        "kind": "move_quality_v1 frozen holdout; not a model result",
        "live_provider": "no live run; a future live run needs its own freeze and a finite cap",
        "question_types": _counts(cases, "question_type"),
        "quotas": {f"{phase}_{difficulty}": quota for (phase, difficulty), quota in QUOTAS.items()},
        "split": "holdout",
        "strata": _strata(cases),
    }
    write_json(project / "evals/cases/move_quality_v1_manifest.json", manifest)
    return manifest


def _walk_game(found: dict[str, dict], game, relative: str, game_index: int) -> None:
    board = game.board()
    site = game.headers.get("Site") or f"{relative}:{game_index}"
    played: list[chess.Move] = []
    probe = board.copy()
    for move in game.mainline_moves():
        if move not in probe.legal_moves:
            return
        played.append(move)
        probe.push(move)
    start_next = played[0] if played else None
    _consider(found, board, 0, relative, game_index, site, start_next, False)
    for ply, move in enumerate(played, start=1):
        board.push(move)
        nxt = played[ply] if ply < len(played) else None
        _consider(found, board, ply, relative, game_index, site, nxt, False)
    if (
        played
        and not board.is_game_over(claim_draw=False)
        and board.legal_moves.count()
        and board.ply() < MAX_PLY
    ):
        key = fen_key(board)
        if key in found:
            found[key]["candidate_move"] = pick_continuation(board, site).uci()
    continued = False
    while not board.is_game_over(claim_draw=False) and board.ply() < MAX_PLY:
        if board.legal_moves.count() == 0:
            break
        move = pick_continuation(board, site)
        board.push(move)
        continued = True
        nxt = None
        if not board.is_game_over(claim_draw=False) and board.legal_moves.count():
            nxt = pick_continuation(board, site)
        _consider(found, board, board.ply(), relative, game_index, site, nxt, continued)


def _consider(
    found: dict[str, dict],
    board: chess.Board,
    ply: int,
    relative: str,
    game_index: int,
    site: str | None,
    next_move: chess.Move | None,
    continued: bool,
) -> None:
    if board.is_game_over(claim_draw=False) or board.legal_moves.count() == 0:
        return
    key = fen_key(board)
    if key in found:
        return
    candidate = next_move.uci() if next_move is not None else _fallback_candidate(board)
    found[key] = {
        "candidate_move": candidate,
        "continued": continued,
        "difficulty": difficulty_of(board, ply),
        "fen": board.fen(),
        "fen_key": key,
        "game_index": game_index,
        "phase": phase_of(board, ply),
        "ply": ply,
        "side_to_move": "white" if board.turn == chess.WHITE else "black",
        "site": site,
        "source": relative,
    }


def _fallback_candidate(board: chess.Board) -> str:
    return sorted(move.uci() for move in board.legal_moves)[0]


def _case(index: int, row: dict, question_type: str) -> dict:
    fen = row["fen"]
    if question_type == "best_move":
        question = f"What is the best move in this position? Reply with one UCI move.\nFEN: {fen}"
        candidate = None
    else:
        candidate = row["candidate_move"]
        question = (
            f"Is {candidate} an acceptable move in this position? Reply yes or no.\nFEN: {fen}"
        )
    return {
        "candidate_move": candidate,
        "continued": row["continued"],
        "difficulty": row["difficulty"],
        "expected_status": "answered",
        "fen": fen,
        "game_index": row["game_index"],
        "id": f"mq_{index:03d}",
        "phase": row["phase"],
        "ply": row["ply"],
        "question": question,
        "question_type": question_type,
        "side_to_move": row["side_to_move"],
        "site": row["site"],
        "source": row["source"],
        "split": "holdout",
    }


def _counts(cases: list[dict], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for case in cases:
        counts[case[key]] = counts.get(case[key], 0) + 1
    return dict(sorted(counts.items()))


def _strata(cases: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for case in cases:
        key = f"{case['phase']}_{case['difficulty']}"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def main() -> None:
    manifest = write_cases(PROJECT)
    print(manifest["case_set_sha256"])


if __name__ == "__main__":
    main()
