"""Transactional candidate loading and output validation."""

from pathlib import Path

from duckdb import DuckDBPyConnection

from .mapping import CLASSIFY, HEADERS, OUTPUTS
from .source import check_schema, verify_source

DISPOSITIONS = ("accepted", "duplicate", "excluded", "quarantine", "conflict")

CHECKS = {
    "game_keys": """SELECT count(*) FROM (
        SELECT provider, game_id FROM games GROUP BY ALL HAVING count(*) != 1)""",
    "player_keys": """SELECT count(*) FROM (
        SELECT provider, game_id, color FROM player_games GROUP BY ALL HAVING count(*) != 1)""",
    "required_game_fields": """SELECT count(*) FROM games WHERE provider IS DISTINCT FROM 'lichess'
        OR game_id IS NULL OR NOT regexp_full_match(game_id, '[A-Za-z0-9]{8}')
        OR result IS NULL OR result NOT IN ('1-0','0-1','1/2-1/2','*')
        OR rated IS DISTINCT FROM true OR variant IS DISTINCT FROM 'Standard'
        OR source_ordinal IS NULL OR source_ordinal < 1 OR marked_bot IS NULL
        OR utc_date IS NULL OR played_at IS NULL OR timestamp_precision IS DISTINCT FROM 'second'
        OR record_fingerprint IS NULL""",
    "two_participants": """SELECT count(*) FROM (
        SELECT g.provider, g.game_id FROM games g LEFT JOIN player_games p
        USING(provider, game_id) GROUP BY ALL
        HAVING count(p.color) != 2 OR count(DISTINCT p.color) != 2)""",
    "no_orphans": """SELECT count(*) FROM player_games ANTI JOIN games USING(provider, game_id)""",
    "participant_scores": """SELECT count(*) FROM player_games JOIN games USING(provider, game_id)
        WHERE color IS NULL OR color NOT IN ('white','black')
        OR score IS DISTINCT FROM CASE WHEN result = '*' THEN NULL
        WHEN result = '1/2-1/2' THEN 0.5
        WHEN (result = '1-0' AND color = 'white') OR
             (result = '0-1' AND color = 'black') THEN 1.0 ELSE 0.0 END""",
    "score_conservation": """SELECT count(*) FROM (
        SELECT provider, game_id FROM player_games GROUP BY ALL HAVING sum(score) != 1)""",
    "wins_equal_losses": """SELECT abs(count(*) FILTER (WHERE score = 1) -
        count(*) FILTER (WHERE score = 0)) FROM player_games""",
    "rating_symmetry": """SELECT count(*) FROM player_games w JOIN player_games b
        USING(provider,game_id) WHERE w.color='white' AND b.color='black'
        AND (w.rating IS DISTINCT FROM b.opponent_rating OR
             b.rating IS DISTINCT FROM w.opponent_rating)""",
}


class ConflictError(ValueError):
    """Every valid copy of a conflicting game counts as a conflict."""

    def __init__(self, counts: dict[str, int]):
        self.counts = counts
        super().__init__("conflicting duplicate; entire candidate withheld pending resolution")


def validate(conn: DuckDBPyConnection, counts: dict[str, int]) -> None:
    """Raise if any game, participant or disposition invariant fails."""
    failures = {name: conn.execute(sql).fetchall()[0][0] for name, sql in CHECKS.items()}
    actual = conn.execute("SELECT count(*) FROM games").fetchall()[0][0]
    failures["accepted_count"] = abs(actual - counts["accepted"])
    failures["reconciliation"] = abs(counts["seen"] - sum(counts[k] for k in DISPOSITIONS))
    if any(failures.values()):
        raise ValueError(f"quality checks failed: {failures}")


def load(
    conn: DuckDBPyConnection,
    path: Path,
    *,
    shard_path: str | None = None,
    row_groups: tuple[int, int] | None = None,
) -> dict[str, int]:
    """Atomically replace games, player_games, game_eligibility and quarantine.

    Use a dedicated DuckDB connection. Supply the upstream shard_path for verified
    full shards and add row_groups for a pinned local sample. Omit both only for
    local derivatives such as test fixtures, which have no upstream checksum.
    Source ordinals start at one in the supplied file. A conflict aborts the
    entire load, preserving earlier tables and exposing counts on ConflictError.
    """
    path = path.resolve(strict=True)
    if not path.is_file() or any(char in str(path) for char in "*?["):
        raise ValueError("expected a single local Parquet file")
    if shard_path is not None:
        verify_source(path, shard_path, row_groups=row_groups)
    elif row_groups is not None:
        raise ValueError("row_groups requires a shard_path")
    check_schema(conn, path)
    conn.begin()
    try:
        conn.execute(
            f"CREATE TEMP TABLE hf_rows AS WITH headers AS ({HEADERS}) {CLASSIFY}",
            [0, 0, str(path)],
        )
        counts: dict[str, int] = dict.fromkeys(DISPOSITIONS, 0)
        groups = conn.execute("SELECT disposition, count(*) FROM hf_rows GROUP BY ALL")
        counts.update(groups.fetchall())
        counts["seen"] = conn.execute("SELECT count(*) FROM hf_rows").fetchall()[0][0]
        if counts["conflict"]:
            raise ConflictError(counts)
        conn.execute(OUTPUTS)
        validate(conn, counts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return counts
