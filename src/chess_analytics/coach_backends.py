"""Local, read-only coach tools over one checked analytical snapshot."""

import json
import math
import os
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

import duckdb

from chess_analytics.analyst.core import MAX_WORKER_OUTPUT_BYTES
from chess_analytics.analyst.maia import evidence_material
from chess_analytics.analyst.positions import parse_position
from chess_analytics.analyst.tools import CheckedTools
from chess_analytics.coach.tools import RecordedToolBackend, validate_call
from chess_analytics.common import hash_json

_MISSING = {"engine is not configured", "engine binary is missing", "maia weights are missing"}
_WORKER_ERRORS: dict[str, type[Exception]] = {
    cls.__name__: cls
    for cls in (ValueError, TypeError, FileNotFoundError, PermissionError, OSError, TimeoutError)
}
# Candidate comparisons can also fail while reading the local opening shards.
_WORKER_ERRORS.update(
    {k: v for k, v in vars(duckdb).items() if isinstance(v, type) and issubclass(v, duckdb.Error)}
)


class CoachBackendUnavailableError(ValueError):
    """The local tool timed out or a missing resource has no exact recording."""


def _run_engine(tools: CheckedTools, name: str, args: dict, timeout_s: float) -> dict:
    # run_killable_tool drops the checked error text needed for exact replay.
    project = tools.project.resolve()
    request = json.dumps({"project": str(project), "tool": name, "args": args})
    with subprocess.Popen(
        [sys.executable, "-m", "chess_analytics.analyst.tool_worker"],
        cwd=project,
        env={"PATH": os.defpath, "PYTHONNOUSERSITE": "1"},
        start_new_session=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as worker:
        try:
            output, _ = worker.communicate(request, timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            if sys.platform == "linux":
                with suppress(ProcessLookupError):
                    os.killpg(worker.pid, signal.SIGKILL)
            else:
                # analyst.worker_launch starts the engine in a separate session
                # here. Its watcher must survive to killpg and reap that engine.
                worker.kill()
            worker.communicate()
            raise CoachBackendUnavailableError(
                f"{name} unavailable (engine timed out after {timeout_s}s)"
            ) from exc

    if len(output.encode()) > MAX_WORKER_OUTPUT_BYTES:
        raise ValueError("tool worker returned too much data")
    try:
        message = json.loads(output)
    except json.JSONDecodeError as exc:
        raise RuntimeError("tool worker returned invalid output") from exc
    if worker.returncode or not message.get("ok"):
        error_type = _WORKER_ERRORS.get(message["error_type"], RuntimeError)
        raise error_type(message["error"])
    if message["dataset_id"] != tools.dataset_id:
        raise ValueError("worker dataset mismatch")
    return message["result"]


def _mean_centipawn_loss(snapshot: Path) -> dict:
    # All sampled moves qualify, including those without clock annotations.
    with duckdb.connect(str(snapshot / "warehouse.duckdb"), read_only=True) as con:
        row = con.execute("""
            select count(*), sum(least(m.centipawn_deterioration, 1000)) / nullif(count(*), 0)
            from fact_move m left join fact_game g using (provider, game_id)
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

    def __init__(
        self,
        project: Path,
        fallback: RecordedToolBackend | list[dict] | None = None,
        timeout_s: float = 30.0,
    ):
        if type(timeout_s) not in (int, float) or not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be a positive finite number")
        self._timeout_s = timeout_s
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
                if name == "predict_human_moves":
                    result = self._tools.execute(name, call)
                else:
                    result = _run_engine(self._tools, name, call, self._timeout_s)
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
