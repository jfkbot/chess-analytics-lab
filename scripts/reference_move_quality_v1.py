"""Independent move_quality_v1 references. This file does not call checked tools.

Searches go through python-chess and a direct UCI process. A missing engine
config, a missing binary, or a hash mismatch skips and exits 0.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import chess
import chess.engine

from chess_analytics.analyst.move_quality import (
    BLUNDER_CP,
    CASE_SET,
    PINNED_ENGINE_SHA256,
    REFERENCE_PATH,
    TOLERANCE_CP,
    case_set_digest,
    equivalent_cp,
    load_cases,
)
from chess_analytics.common import digest, write_json

PROJECT = Path(__file__).resolve().parents[1]
DEPTH = 12
THREADS = 1
HASH_MB = 16
MULTIPV_CAP = 64
_REQUIRED = ("Threads", "Hash", "Clear Hash")
_PREFERRED = (
    ("UCI_AnalyseMode", True),
    ("UCI_LimitStrength", False),
    ("Use NNUE", True),
)


def read_engine_config(project: Path) -> dict | None:
    path = project / "config" / "engine.json"
    if not path.is_file():
        return None
    payload = json.loads(path.read_text())
    binary = Path(payload["binary_path"])
    if not binary.is_file():
        return {"reason": "engine_binary_missing"}
    actual = digest(binary)
    if actual != payload.get("binary_sha256"):
        return {"reason": "engine_config_hash_mismatch"}
    if actual != PINNED_ENGINE_SHA256:
        return {"reason": "engine_binary_differs"}
    return {"binary": binary, "binary_sha256": actual, "binary_bytes": binary.stat().st_size}


def build_reference(project: Path, identity: dict) -> dict:
    _manifest, cases = load_cases(project)
    first = _score_cases(cases, identity["binary"])
    second = _score_cases(cases, identity["binary"])
    _require_repeat(first, second)
    return {
        "kind": "move_quality_v1 independent reference; depth-limited evidence, not ground truth",
        "case_set": CASE_SET,
        "case_set_sha256": case_set_digest(cases),
        "generated_utc": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "tolerance_cp": TOLERANCE_CP,
        "blunder_cp": BLUNDER_CP,
        "engine": {
            "available": True,
            "binary_bytes": identity["binary_bytes"],
            "binary_path_recorded": False,
            "binary_sha256": identity["binary_sha256"],
            "name": first["name"],
            "settings": {
                "clear_hash_before_each_search": True,
                "depth": DEPTH,
                "hash_mb": HASH_MB,
                "multipv": "legal_move_count_capped_at_64",
                "multipv_cap": MULTIPV_CAP,
                "threads": THREADS,
            },
        },
        "cases": first["cases"],
        "repeat": {"sessions": 2, "scores_matched": True},
    }


def write_outputs(project: Path, reference: dict) -> dict:
    write_json(project / REFERENCE_PATH, reference)
    manifest_path = project / "evals/cases/move_quality_v1_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["reference_file"] = REFERENCE_PATH
    manifest["reference_sha256"] = digest(project / REFERENCE_PATH)
    manifest["engine"] = reference["engine"]
    manifest["tolerance_cp"] = TOLERANCE_CP
    manifest["blunder_cp"] = BLUNDER_CP
    write_json(manifest_path, manifest)
    return manifest


def compare_reference(project: Path) -> dict:
    identity = read_engine_config(project)
    if identity is None:
        return {"status": "skipped", "reason": "engine_not_configured"}
    if "reason" in identity:
        return {"status": "skipped", "reason": identity["reason"]}
    path = project / REFERENCE_PATH
    if not path.is_file():
        return {"status": "skipped", "reason": "reference_not_written"}
    recorded = json.loads(path.read_text())
    if identity["binary_sha256"] != recorded["engine"]["binary_sha256"]:
        return {"status": "skipped", "reason": "engine_binary_differs"}
    fresh = build_reference(project, identity)
    if fresh["cases"] != recorded["cases"]:
        return {"status": "failed", "reason": "reference scores changed"}
    return {"status": "passed", "binary_sha256": identity["binary_sha256"]}


def _score_cases(cases: list[dict], binary: Path) -> dict:
    session = _Session(binary)
    try:
        scored = {}
        multipv_used = []
        for case in cases:
            board = chess.Board(case["fen"])
            row = session.score_board(board)
            scored[case["id"]] = row
            multipv_used.append(row["multipv"])
        return {"name": session.name, "cases": scored, "multipv_used": multipv_used}
    finally:
        session.close()


def _require_repeat(first: dict, second: dict) -> None:
    if first["cases"] != second["cases"]:
        raise RuntimeError("reference sessions disagreed")


class _Session:
    def __init__(self, binary: Path):
        command = [sys.executable, str(binary)] if binary.suffix == ".py" else [str(binary)]
        try:
            self.engine = chess.engine.SimpleEngine.popen_uci(command, timeout=10)
        except (chess.engine.EngineError, OSError, TimeoutError) as exc:
            raise RuntimeError("engine failed") from exc
        self.name = self.engine.id.get("name") if self.engine.id else None
        if not isinstance(self.name, str) or not self.name.strip():
            self.close()
            raise RuntimeError("engine failed")
        self.options = _configure(self.engine)

    def score_board(self, board: chess.Board) -> dict:
        legal = list(board.legal_moves)
        if not legal:
            raise RuntimeError("position has no legal moves")
        multipv = min(len(legal), MULTIPV_CAP)
        self.engine.configure({"Clear Hash": None})
        lines = _analyse(self.engine, board, multipv)
        by_move = {}
        for info in lines:
            parsed = _line_move(board, info)
            if parsed is None:
                continue
            by_move[parsed["uci"]] = parsed
        missing = [move for move in legal if move.uci() not in by_move]
        for move in missing:
            self.engine.configure({"Clear Hash": None})
            info = self.engine.analyse(board, chess.engine.Limit(depth=DEPTH), root_moves=[move])
            parsed = _root_score(board, move, info)
            by_move[move.uci()] = parsed
        return _pack_position(board, by_move, multipv)

    def close(self) -> None:
        try:
            self.engine.quit()
        except chess.engine.EngineError:
            self.engine.close()


def _configure(engine) -> list[str]:
    missing = [name for name in _REQUIRED if name not in engine.options]
    if missing:
        raise RuntimeError("engine failed")
    options = {"Threads": THREADS, "Hash": HASH_MB}
    for name, value in _PREFERRED:
        if name in engine.options:
            options[name] = value
    engine.configure(options)
    engine.configure({"Clear Hash": None})
    return sorted([*options, "Clear Hash"])


def _analyse(engine, board: chess.Board, multipv: int) -> list[dict]:
    if "MultiPV" not in engine.options:
        return []
    info = engine.analyse(board, chess.engine.Limit(depth=DEPTH), multipv=multipv)
    if isinstance(info, dict):
        return [info]
    return list(info)


def _line_move(board: chess.Board, info: dict) -> dict | None:
    pv = info.get("pv") or []
    if not pv or not isinstance(pv[0], chess.Move) or pv[0] not in board.legal_moves:
        return None
    return _root_score(board, pv[0], info)


def _root_score(board: chess.Board, move: chess.Move, info: dict) -> dict:
    score = info.get("score")
    if score is None:
        raise RuntimeError("engine returned no score")
    white = score.white()
    white_cp = white.score(mate_score=None)
    white_mate = white.mate()
    nodes = info.get("nodes")
    achieved = info.get("depth")
    if isinstance(nodes, bool) or not isinstance(nodes, int) or nodes < 0:
        nodes = None
    if isinstance(achieved, bool) or not isinstance(achieved, int):
        achieved = None
    return {
        "uci": move.uci(),
        "white_cp": white_cp,
        "white_mate": white_mate,
        "nodes": nodes,
        "depth": achieved,
    }


def _pack_position(board: chess.Board, by_move: dict, multipv: int) -> dict:
    white_to_move = board.turn == chess.WHITE
    ranked = []
    for uci, row in by_move.items():
        mover = equivalent_cp(row["white_cp"], row["white_mate"], white_to_move=white_to_move)
        ranked.append((mover, uci, row))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    best_mover, best_uci, _best_row = ranked[0]
    moves = {}
    acceptable = []
    for mover, uci, row in ranked:
        loss = best_mover - mover
        packed = {
            "white_cp": row["white_cp"],
            "white_mate": row["white_mate"],
            "cp_loss": loss,
            "depth": row["depth"],
        }
        moves[uci] = packed
        if loss <= TOLERANCE_CP:
            acceptable.append(uci)
    acceptable.sort()
    return {
        "acceptable_moves": acceptable,
        "best_move": best_uci,
        "multipv": multipv,
        "moves": dict(sorted(moves.items())),
        "side_to_move": "white" if white_to_move else "black",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write move_quality_v1 independent references")
    parser.add_argument("--project", type=Path, default=PROJECT)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        result = compare_reference(args.project)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] != "failed" else 1
    identity = read_engine_config(args.project)
    if identity is None or "reason" in identity:
        reason = None if identity is None else identity["reason"]
        print(json.dumps({"status": "skipped", "reason": reason or "engine_not_configured"}))
        return 0
    if not args.write:
        print(
            json.dumps(
                {
                    "status": "not_written",
                    "engine_configured": True,
                    "binary_sha256": identity["binary_sha256"],
                }
            )
        )
        return 0
    reference = build_reference(args.project, identity)
    manifest = write_outputs(args.project, reference)
    print(
        json.dumps(
            {
                "status": "written",
                "binary_sha256": identity["binary_sha256"],
                "case_set_sha256": manifest["case_set_sha256"],
                "reference_sha256": manifest["reference_sha256"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
