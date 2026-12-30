"""Read-only, parameterized M3 metrics over a validated analytical snapshot."""

from pathlib import Path

import duckdb

from chess_analytics.common import digest
from chess_analytics.corpus.publish import validate_analytical

BUCKETS = {"under_10", "10_to_29", "30_to_59", "60_plus"}


def opening_family_expr(column: str = "source_opening") -> str:
    """Family is the trimmed text before the first colon. A blank family is null."""
    return f"nullif(trim(split_part({column}, ':', 1)), '')"


def opening_usage(project: Path, snapshot: Path, family: str) -> dict:
    manifest = validate_analytical(snapshot)
    with duckdb.connect(str(snapshot / "warehouse.duckdb"), read_only=True) as con:
        family_expr = opening_family_expr()
        row = con.execute(
            f"""
            select count(*) filter (where {family_expr} = ?),
                   count(*) filter (where {family_expr} is not null),
                   count(*) filter (where {family_expr} is null)
            from fact_game
            where result in ('1-0','0-1','1/2-1/2') and not marked_bot
        """,
            [family],
        ).fetchone()
    if row is None:
        raise RuntimeError("opening usage query returned no row")
    numerator, denominator, unknown = row
    return {
        "metric_id": "opening_usage",
        "version": "1.0.0",
        "contract_sha256": digest(project / "contracts/opening_usage.json"),
        "analytical_id": manifest["analytical_id"],
        "family": family,
        "numerator": numerator,
        "denominator": denominator,
        "unknown_opening_games": unknown,
        "value": numerator / denominator if denominator else None,
        "scope": "observed bounded prefix only",
    }


def opening_player_score(
    project: Path,
    snapshot: Path,
    *,
    family: str,
    color: str,
    rating_min: int,
    rating_max_exclusive: int,
    base_seconds: int,
    increment_seconds: int,
    manifest: dict | None = None,
    mart: Path | None = None,
) -> dict:
    if color not in {"white", "black"} or rating_min >= rating_max_exclusive:
        raise ValueError("invalid color or half-open rating band")
    if manifest is None:
        manifest = validate_analytical(snapshot)
    with duckdb.connect(str(mart or snapshot / "warehouse.duckdb"), read_only=True) as con:
        family_expr = opening_family_expr("g.source_opening")
        query = f"""
            select count(*) filter (where p.score = 1),
                   count(*) filter (where p.score = 0.5),
                   count(*) filter (where p.score = 0),
                   sum(p.score)
            from fact_player_game p join fact_game g using (provider, game_id)
            where p.color = ? and p.rating >= ? and p.rating < ?
              and g.base_seconds = ? and g.increment_seconds = ?
              and {family_expr} = ?
              and g.result in ('1-0','0-1','1/2-1/2') and not g.marked_bot
        """
        if mart:
            query = """
                select coalesce(sum(eligible_win), 0), coalesce(sum(eligible_draw), 0),
                       coalesce(sum(eligible_loss), 0), sum(eligible_score)
                from player_games
                where color = ? and rating >= ? and rating < ?
                  and base_seconds = ? and increment_seconds = ? and opening_family = ?
            """
        row = con.execute(
            query,
            [color, rating_min, rating_max_exclusive, base_seconds, increment_seconds, family],
        ).fetchone()
    if row is None:
        raise RuntimeError("opening player score query returned no row")
    wins, draws, losses, score = row
    total = wins + draws + losses
    return {
        "metric_id": "opening_player_score",
        "version": "1.0.0",
        "contract_sha256": digest(project / "contracts/opening_player_score.json"),
        "analytical_id": manifest["analytical_id"],
        "filters": {
            "family": family,
            "color": color,
            "rating_min": rating_min,
            "rating_max_exclusive": rating_max_exclusive,
            "base_seconds": base_seconds,
            "increment_seconds": increment_seconds,
        },
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "eligible_player_games": total,
        "win_rate": wins / total if total else None,
        "score_rate": score / total if total else None,
        "low_support": total < 100,
        "scope": "descriptive observed prefix; no causal claim",
    }


def clock_pressure(
    project: Path,
    snapshot: Path,
    bucket: str,
    *,
    manifest: dict | None = None,
    mart: Path | None = None,
) -> dict:
    if bucket not in BUCKETS:
        raise ValueError("unsupported clock bucket")
    if manifest is None:
        manifest = validate_analytical(snapshot)
    with duckdb.connect(str(mart or snapshot / "warehouse.duckdb"), read_only=True) as con:
        query = """
            select count(*),
                   count(*) filter (where m.centipawn_deterioration is not null),
                   count(*) filter (where m.error_proxy),
                   count(*) filter (where m.eval_before_mate_white is not null
                                      or m.eval_after_mate_white is not null)
            from fact_move m join fact_game g using (provider, game_id)
            where m.clock_bucket = ? and g.increment_seconds = 0
              and g.result in ('1-0','0-1','1/2-1/2') and not g.marked_bot
        """
        if mart:
            # The view omits mate transitions. Its staged source retains both mate fields.
            query = """
                select count(*), count(*) filter (where m.evaluable),
                       count(*) filter (where m.error_proxy),
                       count(*) filter (where f.eval_before_mate_white is not null
                                           or f.eval_after_mate_white is not null)
                from move_evals m join games g using (game_key)
                join fact_move f on (m.provider, m.game_id, m.ply) = (f.provider, f.game_id, f.ply)
                where m.clock_bucket = ? and g.increment_seconds = 0 and g.eligible_game = 1
            """
        row = con.execute(query, [bucket]).fetchone()
    if row is None:
        raise RuntimeError("clock pressure query returned no row")
    eligible, evaluable, errors, mates = row
    return {
        "metric_id": "clock_pressure_error_proxy",
        "version": "1.0.0",
        "contract_sha256": digest(project / "contracts/clock_pressure_error_proxy.json"),
        "coverage_contract_sha256": digest(project / "contracts/evaluation_coverage.json"),
        "analytical_id": manifest["analytical_id"],
        "bucket": bucket,
        "eligible_moves": eligible,
        "evaluable_moves": evaluable,
        "proxy_errors": errors,
        "mate_transition_moves": mates,
        "evaluation_coverage": evaluable / eligible if eligible else None,
        "error_proxy_rate": errors / evaluable if evaluable else None,
        "scope": "exploratory source-evaluation proxy in sampled games of observed prefix",
    }
