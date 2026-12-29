# 0133. Plan a Lichess Parquet source from Hugging Face

- Status: proposed, accepted on merge
- Date: 2026-12-29

## Context

`ingest/acquire.py` downloads bounded Lichess PGN `.zst` archives.
`ingest/pgn.py` uses python-chess to replay moves for legality.
`ingest/pipeline.py` stages JSONL and deduplicates by `(provider, game_id)`
with a `record_fingerprint` hashed from raw PGN. `warehouse/snapshots.py`
builds immutable DuckDB/Parquet snapshots. The January 2013 foundation has
121,332 accepted games. Later corpora are mostly day-one prefixes.

John wants to process as many games as possible efficiently. Hugging Face
hosts `Lichess/standard-chess-games` under CC0-1.0, with 6,771,826,271
standard rated games in 26,138 Parquet files totaling about 4.94 TB across
153 monthly Hive partitions from 2013-01 through 2025-09. The dataset card
calls it a work in progress and says breaking changes may occur.

The inspected 2013-01, 2017-04, 2025-01 and 2025-09 shards had the same
18 columns. They are `Event`, `Site`, `White`, `Black`, `Result`,
`WhiteTitle`, `BlackTitle`, `WhiteElo`, `BlackElo`, `WhiteRatingDiff`,
`BlackRatingDiff`, `UTCDate`, `UTCTime`, `ECO`, `Opening`, `Termination`,
`TimeControl`, and `movetext`. Ratings are `int16`. `movetext` holds SAN
moves with clock and eval comments. It accounts for 84.3% of compressed
column bytes in 2013-01 and about 91% in the other inspected shards.

A 2026-12-29 spike tested a prototype on the full 2013-01 shard (121,332
games, 37.3 MB) and row groups 0–299 of 2025-09 shard 0 (300,000 games,
215.3 MB). The latter is an ordered prefix covering 2025-09-01 from
00:00:00 through 04:34:20. The 2013-01 cross-check against the repo PGN
parser matched all 121,332 game IDs with zero mismatches on result,
`utc_date`, `time_control`, white and black ratings, opening, ECO,
termination, and `marked_bot`.

On an 8-core Intel Xeon Linux box with 16 GB RAM, the median of five
warm-cache runs at four threads was 250,791 games/s in DuckDB and
1,449,567 games/s in Polars for 2013-01. For the 2025 prefix, the rates
were 370,904 and 1,527,831 games/s respectively. In a single run, the
repo PGN parser processed 121,332 games in 262.7 s (462 games/s). The PGN
parser replayed every move for legality. The prototype skipped `movetext`
entirely. Untuned DuckDB SQL may explain part of the gap with Polars.

For the 2025 prefix, zstd took 8.34 MB for the source without `movetext`
and 8.15 MB for the derived game table, about 27 bytes per game. In the
prefix, 1,496 swiss games lacked the `Rated ` prefix in `Event`, 33 had
`Result` of `*`, and 303 had `TimeControl` of `-`. Linear scaling from
that prefix gives order-of-magnitude estimates of 87.6 million rows in
2025-09 and a derived game table of 2.4 GB per recent month or 184 GB for
all 6.77 billion games.

## Decision

### Source and engine

John approved this design on 2026-12-29. Use `Lichess/standard-chess-games`
under CC0-1.0 for 2013-01 through 2025-09. Pin the work-in-progress dataset
to revision `de4e636eddf568a9394cc01fb0b9e1da04a6babf`. Use only DuckDB
2.0.1 with built-in Parquet support and zero new dependencies. No Polars.

### Isolation and columns

Define the schema in the new `src/chess_analytics/hf_parquet/` package.
Output lives in its own namespace and does not feed `published.fact_game`
or dbt in v1. Existing snapshot IDs stay unchanged. Keep `ingest`,
`warehouse`, `metrics`, `common.py`, `contracts/`, `dbt/`,
`docs/METRICS.md`, frozen analyst files, existing files in `reports/`, and
merged ADRs intact.

Write `games` and `player_games` using `fact_game` and `fact_player_game`
names and semantics where available. Skip `movetext` and omit `ply_count`
and `headers_json`. The dataset sets `rated=true` and `variant='Standard'`.

### Eligibility and fingerprint

Keep swiss games whose `Event` lacks `Rated `, since the dataset includes
them as rated. Match `int_game_eligibility` by requiring a completed result
(`1-0`, `0-1` or `1/2-1/2`) and no `marked_bot` flag. Draws are eligible.
Skipping legal-move replay is a documented trust assumption about the
publisher's conversion.

In DuckDB SQL, compute `record_fingerprint` as SHA-256 over a canonical,
versioned serialization of the 17 non-`movetext` source columns. Set
`mapping_version = 1`. It is not comparable with the PGN fingerprint.

### Validation and provenance

Reject unexpected schemas. Apply `ingest/pgn.py` header rules where
applicable. Quarantine invalid `Site` or `Result`, missing date or time,
and out-of-range ratings. Deduplicate by `game_id`. Identical fingerprints
mark duplicates. Differing fingerprints mark a conflict and withhold all
copies, as in `ingest/pipeline.py`. Report counts per disposition. Require
unique keys, two participants per game, and output score conservation.
Record the dataset, revision, path, LFS SHA-256, byte size, optional
row-group range, and `mapping_version` in the source manifest.

### Delivery plan

1. PR 1 adds this ADR and its `docs/DECISIONS.md` row.
2. PR 2 adds the local loader, pinned source manifest, mapping, validation,
   and checks. The loader needs no network and no CLI beyond a Python API.
   Commit an offline fixture of about 2,000 metadata-only rows from the
   2025-09 prefix, including swiss. `tests/conftest.py` blocks sockets.
3. PR 3 adds month-by-month loads, bounded remote acquisition, compact
   zstd monthly extracts, a loaded-shard manifest, receipts, and a default
   5 GB disk budget. Each month set is an immutable snapshot, consistent
   with [ADR 0087](0087-incremental-player-games.md). Discard source shards.

Defer `movetext`-derived `ply_count`, clocks, evals, and any Pages summary.

### Risks

- Pinning and schema rejection guard against breaking changes. The source
  has `int16` ratings and null titles. A whole 2025 shard is about 1 GB.
- Timings come from Linux Xeon hardware. John's M3 Mac was untested. The
  2025 sample covers only an ordered September 1 prefix.
- Keep swiss games whose `Event` names fail the PGN `Rated ` rule.
- Fingerprint semantics differ from the PGN fingerprint. Skipping
  legal-move replay relies on the documented trust assumption.

## Consequences

Isolation preserves published marts. Skipping `movetext` avoids about 91%
of recent compressed source bytes. The disk budget limits month selection.

## Out of scope

- Polars and other new dependencies.
- Feeding `published.fact_game` or dbt in v1.
- `movetext`-derived `ply_count`, clocks, and evals, and any Pages summary.
- Network acquisition in the loader PR.
- Changes to frozen files or merged ADRs.
