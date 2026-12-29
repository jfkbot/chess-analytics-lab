"""DuckDB mapping from source metadata to the isolated game and player tables."""

from .source import MAPPING_VERSION, METADATA

# SHA-256 of DuckDB's compact UTF-8 JSON array [1, ...] in METADATA order.
# JSON strings are quoted and escaped, integers are signed decimal, and null is
# distinct from every string. UTCDate is YYYY-MM-DD. UTCTime is the integer
# microseconds since UTC midnight, ignoring the Parquet adjusted-to-UTC flag.
# Neither source ordinal nor the PGN fingerprint participates in this format.
_FIELDS = {name: f'"{name}"' for name in METADATA}
_FIELDS["UTCDate"] = "UTCDate::VARCHAR"
_FIELDS["UTCTime"] = "epoch_us(UTCTime::TIME)"
_FINGERPRINT = f"sha256(json_array({MAPPING_VERSION}, {', '.join(_FIELDS.values())}))"

# One temporary table serves the counts, quarantine and both output projections.
# Partition invalid rows separately so a bad header cannot poison a valid game.
CLASSIFY = rf"""
    CREATE TEMP TABLE hf_rows AS
    WITH headers AS (
        SELECT file_row_number + 1 AS source_ordinal, right(Site, 8) AS game_id,
               Result, UTCDate, UTCTime::TIME AS utc_time, TimeControl, Opening, ECO,
               Termination, White, Black, WhiteElo::BIGINT AS white_rating,
               BlackElo::BIGINT AS black_rating,
               coalesce(WhiteTitle = 'BOT' OR BlackTitle = 'BOT', false) AS marked_bot,
               {_FINGERPRINT} AS record_fingerprint,
               CASE
                   WHEN Site IS NULL OR NOT regexp_full_match(
                       Site, 'https?://lichess[.]org/[A-Za-z0-9]{{8}}') THEN 'invalid_site'
                   WHEN Result IS NULL OR Result NOT IN ('1-0','0-1','1/2-1/2','*')
                       THEN 'invalid_result'
                   WHEN UTCDate IS NULL OR UTCTime IS NULL THEN 'invalid_utc'
                   WHEN WhiteElo < 0 OR BlackElo < 0 THEN 'invalid_rating'
               END AS reason
        FROM read_parquet(?, file_row_number=true, hive_partitioning=false)
    )
    SELECT *, CASE
        WHEN reason IS NOT NULL THEN 'quarantine'
        WHEN min(record_fingerprint) OVER w != max(record_fingerprint) OVER w THEN 'conflict'
        WHEN source_ordinal != min(source_ordinal) OVER w THEN 'duplicate'
        ELSE 'accepted'
    END AS disposition
    FROM headers
    WINDOW w AS (PARTITION BY game_id, reason IS NULL)
"""

OUTPUTS = r"""
    CREATE OR REPLACE TABLE quarantine AS
    SELECT source_ordinal, reason, record_fingerprint FROM hf_rows WHERE disposition='quarantine';

    CREATE OR REPLACE TABLE games AS
    SELECT 'lichess' AS provider, game_id, source_ordinal, Result AS result,
           true AS rated, 'Standard' AS variant, UTCDate AS utc_date,
           (UTCDate + utc_time) AT TIME ZONE 'UTC' AS played_at,
           'second' AS timestamp_precision, TimeControl AS time_control,
           try_cast(regexp_extract(TimeControl, '^([0-9]+)\+([0-9]+)$', 1) AS BIGINT)
               AS base_seconds,
           try_cast(regexp_extract(TimeControl, '^([0-9]+)\+([0-9]+)$', 2) AS BIGINT)
               AS increment_seconds,
           Opening AS source_opening, ECO AS source_eco, Termination AS termination,
           marked_bot, record_fingerprint
    FROM hf_rows WHERE disposition='accepted';

    CREATE OR REPLACE VIEW game_eligibility AS
    SELECT *, result IN ('1-0','0-1','1/2-1/2') AND NOT marked_bot AS metric_eligible FROM games;

    CREATE OR REPLACE TABLE player_games AS
    WITH accepted AS (
        SELECT *, CASE Result WHEN '1-0' THEN 1 WHEN '0-1' THEN 0 WHEN '1/2-1/2' THEN 0.5 END
            ::DOUBLE AS white_score
        FROM hf_rows WHERE disposition='accepted'
    )
    SELECT 'lichess' AS provider, game_id, color,
           CASE WHEN name NOT IN ('', '?', 'Anonymous') THEN lower(name) END AS player_key,
           rating, opponent_rating, score
    FROM accepted, LATERAL (VALUES
        ('white', White, white_rating, black_rating, white_score),
        ('black', Black, black_rating, white_rating, 1 - white_score)
    ) AS p(color, name, rating, opponent_rating, score);

    DROP TABLE hf_rows;
"""
