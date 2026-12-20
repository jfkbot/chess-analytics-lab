"""Local, read-only coach tools over one checked analytical snapshot."""

import math
from pathlib import Path

import duckdb

from chess_analytics.analyst.maia import evidence_material
from chess_analytics.analyst.positions import parse_position
from chess_analytics.analyst.tools import CheckedTools
from chess_analytics.coach.tools import RecordedToolBackend, validate_call
from chess_analytics.common import hash_json

_MISSING = {"engine is not configured", "engine binary is missing", "maia weights are missing"}


class CoachBackendUnavailableError(ValueError):
    """The local tool is unavailable and there is no exact recording."""


def _mean_centipawn_loss(snapshot: Path) -> dict:
    # All sampled moves qualify, including those without clock annotations.
    with duckdb.connect(str(snapshot / "warehouse.duckdb"), read_only=True) as con:
        row = con.execute("""
            select count(*), sum(least(m.centipawn_deterioration, 1000)) / nullif(count(*), 0)
            from fact_move m join fact_game g using (provider, game_id)
            where m.eval_before_cp_white is not null and m.eval_after_cp_white is not null
              and m.centipawn_deterioration is not null
        """).fetchone()
    if row is None:
        raise RuntimeError("mean centipawn loss query returned no row")
    return {"evaluable_moves": row[0], "mean_centipawn_loss": row[1]}


def _summary(name: str, result: dict) -> dict:
    if name == "predict_human_moves":
        values = dict(result["wdl"])
        for move in result["moves"]:
            values[f"{move['uci']}_probability"] = move["probability"]
    elif name in ("evaluate_position", "compare_candidate_moves"):
        values = dict(result["root"])
        for move in result.get("candidates", []):
            values[f"{move['uci']}_cp_loss_vs_best"] = move["cp_loss_vs_best"]
    else:
        values = dict(result)
        if name == "compare_openings":
            for prefix, row in zip(("first", "second"), result["families"], strict=True):
                values[f"{prefix}_games"] = row["eligible_player_games"]
                values[f"{prefix}_score_rate"] = row["score_rate"]
    return {
        key: value
        for key, value in values.items()
        if value is None or (type(value) in (int, float) and math.isfinite(value))
    }


class CoachLiveBackend:
    """Use local tools first. Only missing engine or Maia resources allow replay."""

    def __init__(self, project: Path, fallback: RecordedToolBackend | list[dict] | None = None):
        self._tools = CheckedTools(project)
        self._fallback = RecordedToolBackend(fallback) if isinstance(fallback, list) else fallback

    def _replay(self, name: str, args: dict, reason: str) -> dict:
        if self._fallback is not None:
            try:
                return self._fallback.execute(name, args)
            except ValueError as exc:
                if str(exc) != "no recorded tool payload":
                    raise
        raise CoachBackendUnavailableError(f"{name} unavailable ({reason}), no matching recording")

    def execute(self, name: str, args: dict) -> dict:
        validate_call(name, args)
        if name == "query_metric" and args["metric_id"] == "mean_centipawn_loss":
            result = _mean_centipawn_loss(self._tools.snapshot)
        elif name in ("query_metric", "compare_openings", "analyze_clock_pressure"):
            result = self._tools.execute(name, args)
        else:
            # The analyst parses FEN syntax but python-chess also accepts illegal boards.
            if not parse_position(args["fen"], None, max_moves=0).is_valid():
                raise ValueError("invalid fen")
            call = (
                {"cohort": "elite_reference", **args} if name == "compare_candidate_moves" else args
            )
            try:
                result = self._tools.execute(name, call)
            except ValueError as exc:
                if str(exc) not in _MISSING:
                    raise
                return self._replay(name, args, str(exc))
            if result.get("reason") in ("maia_not_configured", "maia_unavailable"):
                return self._replay(name, args, result["reason"])

        dataset = self._tools.dataset_id
        material = (
            evidence_material(dataset, args, result)
            if name == "predict_human_moves"
            else [dataset, name, args, result]
        )
        payload = {
            "evidence_id": "ev_" + hash_json(material)[:20],
            "values": _summary(name, result),
        }
        if "fen" in args:
            payload["result"] = result
        return payload
