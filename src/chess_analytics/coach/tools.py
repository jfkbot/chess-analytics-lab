"""Closed coach facade with flat metric cells and structured position evidence.

evaluate_position(fen, depth?) and compare_candidate_moves(fen, candidates,
cohort?, depth?) take a six-field FEN and optional integer depth 1..16.
Candidates are 1..6 distinct UCI strings. The local backend defaults to
elite_reference and also accepts rated_public.
predict_human_moves(fen, rating_self, rating_opp, top_k?) takes integer ratings
0..5000 and optional integer top_k 1..20.

Recorded values are flat numeric cells, not a warehouse result envelope.
No SQL is generated here. Opening families remain literal ADR 0085 families;
a future SQL backend must use corpus.metrics.opening_family_expr.
"""

import json
import math
import re
from copy import deepcopy
from typing import Protocol

METRIC_IDS = frozenset(
    {
        "opening_player_score",
        "game_draw_rate",
        "opening_usage",
        "clock_pressure_error_proxy",
        "mean_centipawn_loss",
    }
)
_BUCKETS = {"under_10", "10_to_29", "30_to_59", "60_plus"}
_COHORT = {"color", "rating_min", "rating_max_exclusive", "base_seconds", "increment_seconds"}
CLOCK_BUCKETS = frozenset(_BUCKETS)
COHORT_FILTER_KEYS = frozenset(_COHORT)
EVIDENCE_ID = re.compile(r"[a-z][a-z0-9_-]*")
ENGINE_MIN_DEPTH = 1
ENGINE_MAX_DEPTH = 16
MAX_FEN_LENGTH = 128
_POSITION_ARGS = {
    "evaluate_position": ({"fen"}, {"depth"}),
    "compare_candidate_moves": ({"fen", "candidates"}, {"cohort", "depth"}),
    "predict_human_moves": ({"fen", "rating_self", "rating_opp"}, {"top_k"}),
}
_METRIC_FILTERS = {
    "opening_usage": frozenset({"family"}),
    "opening_player_score": frozenset(_COHORT | {"family"}),
    "clock_pressure_error_proxy": frozenset({"bucket"}),
}
_FEN = re.compile(r"(?:[^/\s]+/){7}[^/\s]+(?: \S+){5}")
_UCI = re.compile(r"[a-h][1-8][a-h][1-8][qrbn]?")


def numeric_fields(value: object) -> bool:
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(key, str)
            and (number is None or (type(number) in (int, float) and math.isfinite(number)))
            for key, number in value.items()
        )
    )


def _finite_tree(value: object) -> bool:
    if isinstance(value, dict):
        return all(isinstance(k, str) and _finite_tree(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_finite_tree(item) for item in value)
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, str | int | bool)


def _validate_position(name: str, args: dict) -> None:
    required, optional = _POSITION_ARGS[name]
    if not required <= set(args) <= required | optional:
        raise ValueError("unsupported coach tool arguments")
    fen = args["fen"]
    if not isinstance(fen, str) or len(fen) > MAX_FEN_LENGTH or not _FEN.fullmatch(fen):
        raise ValueError("expected a six-field FEN with eight ranks")
    for key, lower, upper in (
        ("depth", ENGINE_MIN_DEPTH, ENGINE_MAX_DEPTH),
        ("rating_self", 0, 5000),
        ("rating_opp", 0, 5000),
        ("top_k", 1, 20),
    ):
        if key in args and (type(args[key]) is not int or not lower <= args[key] <= upper):
            raise ValueError(f"{key} must be an integer in {lower}..{upper}")
    if "cohort" in args and args["cohort"] not in ("elite_reference", "rated_public"):
        raise ValueError("unsupported opening cohort")
    if "candidates" in args:
        moves = args["candidates"]
        if (
            not isinstance(moves, list)
            or not 1 <= len(moves) <= 6
            or any(not isinstance(m, str) or not _UCI.fullmatch(m) for m in moves)
            or len(set(moves)) != len(moves)
        ):
            raise ValueError("expected 1..6 distinct UCI candidates")


def validate_call(name: str, args: dict) -> None:
    """Reject unknown operations and malformed filters before backend dispatch."""
    if not isinstance(args, dict):
        raise ValueError("tool arguments must be an object")
    if isinstance(name, str) and name in _POSITION_ARGS:
        return _validate_position(name, args)
    if name == "query_metric" and set(args) == {"metric_id", "filters"}:
        metric = args["metric_id"]
        if not isinstance(metric, str) or metric not in METRIC_IDS:
            raise ValueError("unsupported coach metric")
        filters = args["filters"]
        keys = set(_METRIC_FILTERS.get(metric, ()))
    elif name == "compare_openings" and set(args) == {"filters"}:
        filters, keys = args["filters"], _COHORT | {"families"}
    elif name == "analyze_clock_pressure" and set(args) == {"bucket"}:
        filters, keys = args, {"bucket"}
    else:
        raise ValueError("unsupported coach tool or arguments")
    if not isinstance(filters, dict) or set(filters) != keys:
        raise ValueError("exact coach filters required")
    families = filters.get("families", [filters["family"]] if "family" in filters else [])
    if not isinstance(families, list) or ("families" in filters and len(families) != 2):
        raise ValueError("two opening families required")
    if any(not isinstance(f, str) or not f or f != f.strip() or len(f) > 80 for f in families):
        raise ValueError("invalid opening family")
    if "families" in filters and families[0] == families[1]:
        raise ValueError("distinct opening families required")
    if "bucket" in filters and (
        not isinstance(filters["bucket"], str) or filters["bucket"] not in _BUCKETS
    ):
        raise ValueError("unsupported clock bucket")
    if "color" in filters:
        integers = _COHORT - {"color"}
        if (
            filters["color"] not in ("white", "black")
            or any(type(filters[k]) is not int or filters[k] < 0 for k in integers)
            or not filters["rating_min"] < filters["rating_max_exclusive"] <= 4000
        ):
            raise ValueError("invalid opening cohort")


def coach_tool_contracts() -> dict:
    """Exact argument contracts for the six coach tools, sourced from validate_call."""
    position = {}
    for name, (required, optional) in _POSITION_ARGS.items():
        position[name] = {
            "required": sorted(required),
            "optional": sorted(optional),
        }
    return {
        "query_metric": {
            "required": ["filters", "metric_id"],
            "metric_id": sorted(METRIC_IDS),
            "filters": {
                metric: sorted(_METRIC_FILTERS.get(metric, ())) for metric in sorted(METRIC_IDS)
            },
        },
        "compare_openings": {
            "required": ["filters"],
            "filters": sorted(_COHORT | {"families"}),
            "families": "two distinct opening family names",
        },
        "analyze_clock_pressure": {
            "required": ["bucket"],
            "bucket": sorted(_BUCKETS),
        },
        **position,
        "clock_buckets": sorted(_BUCKETS),
        "cohort_filter_keys": sorted(_COHORT),
        "compare_candidate_moves_cohort": ["elite_reference", "rated_public"],
        "engine_depth": [ENGINE_MIN_DEPTH, ENGINE_MAX_DEPTH],
        "predict_human_moves_ratings": [0, 5000],
        "predict_human_moves_top_k": [1, 20],
    }


class PayloadBackend(Protocol):
    def execute(self, name: str, args: dict) -> dict: ...


def _key(name: str, args: dict) -> str:
    return json.dumps([name, args], sort_keys=True, allow_nan=False)


class RecordedToolBackend:
    """Exact tool+argument lookup only; missing recordings fail closed."""

    def __init__(self, recordings: list[dict]):
        self._payloads: dict[str, dict] = {}
        for recording in recordings:
            key = _key(recording["tool"], recording["args"])
            if key in self._payloads:
                raise ValueError("duplicate tool recording")
            self._payloads[key] = deepcopy(recording["result"])

    def execute(self, name: str, args: dict) -> dict:
        try:
            return deepcopy(self._payloads[_key(name, args)])
        except KeyError as exc:
            raise ValueError("no recorded tool payload") from exc


class CoachTools:
    def __init__(self, backend: PayloadBackend):
        self._backend = backend

    def execute(self, name: str, args: dict) -> dict:
        validate_call(name, args)
        result = self._backend.execute(name, deepcopy(args))
        if not isinstance(result, dict):
            raise ValueError("tool payload requires an object")
        evidence_id = result.get("evidence_id")
        if not isinstance(evidence_id, str) or not EVIDENCE_ID.fullmatch(evidence_id):
            raise ValueError("tool payload requires a valid evidence id")
        if name in _POSITION_ARGS:
            if not isinstance(result.get("values"), dict) or not _finite_tree(result):
                raise ValueError("tool payload requires a values object and finite JSON numbers")
        elif not numeric_fields(result.get("values")):
            raise ValueError("tool payload requires evidence id and finite numeric cells")
        return {**result, "tool": name, "args": deepcopy(args)}
