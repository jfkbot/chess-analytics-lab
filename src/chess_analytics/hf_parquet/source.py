"""Pinned local sources and the metadata contract for mapping version 1."""

from pathlib import Path

from duckdb import DuckDBPyConnection

from chess_analytics.common import digest, read_json

MAPPING_VERSION = 1

# Insertion order is part of the fingerprint format. Never include movetext.
METADATA = {
    "Event": "VARCHAR",
    "Site": "VARCHAR",
    "White": "VARCHAR",
    "Black": "VARCHAR",
    "Result": "VARCHAR",
    "WhiteTitle": "VARCHAR",
    "BlackTitle": "VARCHAR",
    "WhiteElo": "SMALLINT",
    "BlackElo": "SMALLINT",
    "WhiteRatingDiff": "SMALLINT",
    "BlackRatingDiff": "SMALLINT",
    "UTCDate": "DATE",
    "UTCTime": "TIME",
    "ECO": "VARCHAR",
    "Opening": "VARCHAR",
    "Termination": "VARCHAR",
    "TimeControl": "VARCHAR",
}


def shard_entry(shard_path: str) -> dict:
    """Look up an exact dataset-relative path at the pinned revision."""
    for entry in read_json(Path(__file__).with_name("shards.json")):
        if entry["path"] == shard_path:
            if entry["mapping_version"] != MAPPING_VERSION:
                raise ValueError("unsupported shard mapping version")
            return entry
    raise ValueError(f"unknown shard: {shard_path}")


def verify_source(
    path: Path, shard_path: str, *, row_groups: tuple[int, int] | None = None
) -> None:
    """Check full size and LFS SHA-256, or the recorded sample size and local SHA-256.

    A zero-based inclusive range identifies an already extracted sample. Its digest
    verifies the local bytes against the fetch receipt, not the full upstream shard.
    """
    entry = shard_entry(shard_path)
    if row_groups is None:
        size, checksum = entry["bytes"], entry["lfs_sha256"]
    else:
        sample = entry.get("sample")
        if not sample or tuple(sample["row_groups"]) != row_groups:
            raise ValueError("unknown shard row-group range")
        size, checksum = sample["bytes"], sample["sha256"]
    if path.stat().st_size != size or digest(path) != checksum:
        raise ValueError(f"source size or SHA-256 mismatch: {shard_path}")


def check_schema(conn: DuckDBPyConnection, path: Path) -> None:
    rows = conn.execute(
        "DESCRIBE SELECT * FROM read_parquet(?, hive_partitioning=false)", [str(path)]
    ).fetchall()
    actual = {name: dtype for name, dtype, *_ in rows}
    if actual.get("UTCTime") == "TIME WITH TIME ZONE":
        actual["UTCTime"] = "TIME"
    expected = METADATA.copy()
    if "movetext" in actual:
        expected["movetext"] = "VARCHAR"
    if actual != expected:
        raise ValueError(
            f"unexpected Parquet schema: missing or incompatible "
            f"{sorted(expected.items() - actual.items())}, "
            f"unexpected {sorted(actual.items() - expected.items())}"
        )
