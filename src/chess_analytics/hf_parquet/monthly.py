"""Immutable month sets. Ordinals follow sorted shard paths then physical row order."""

import shutil
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from chess_analytics.common import (
    digest,
    disk_bytes,
    guard_disk,
    hash_json,
    read_json,
    write_json,
    writer_lock,
)

from .loader import DISPOSITIONS, ConflictError, validate
from .mapping import HEADERS, OUTPUTS
from .remote import DISK_BUDGET, Remote, Transport, partition, read_manifest
from .source import check_schema

ORDER = {"games": "game_id", "player_games": "game_id, color"}
MEMORY_LIMIT = "4GB"
THREADS = 4


def _counts(shards: list[dict]) -> Counter:
    counts = Counter()
    for shard in shards:
        counts.update(shard["counts"])
    return counts


def _set_spill(conn: duckdb.DuckDBPyConnection, root: Path, scratch: Path, budget: int) -> None:
    remaining = min(budget - disk_bytes(root), shutil.disk_usage(root).free - 100_000_000)
    if remaining <= 0:
        raise ValueError("no disk space remains for DuckDB spill within the disk budget")
    # DuckDB's limit includes spill files it has already written.
    conn.execute("SET max_temp_directory_size = ?", [f"{remaining + disk_bytes(scratch)}B"])


def _repeated_keys(conn: duckdb.DuckDBPyConnection, headers: list[str]) -> bool:
    # First group only IDs. Read fingerprints only to resolve IDs that actually repeat.
    conn.execute(
        """CREATE TEMP TABLE repeated_ids AS
        SELECT game_id FROM read_parquet(?, hive_partitioning=false)
        WHERE reason IS NULL GROUP BY game_id HAVING count(*) > 1""",
        [headers],
    )
    conn.execute(
        """CREATE TEMP TABLE repeated_keys AS
        SELECT game_id, min(source_ordinal) AS first_ordinal,
               min(record_fingerprint) != max(record_fingerprint) AS conflicting
        FROM read_parquet(?, hive_partitioning=false) JOIN repeated_ids USING (game_id)
        WHERE reason IS NULL GROUP BY game_id""",
        [headers],
    )
    conn.execute("DROP TABLE repeated_ids")
    return conn.execute("SELECT EXISTS (FROM repeated_keys WHERE conflicting)").fetchall()[0][0]


def _month(
    root: Path,
    stage: Path,
    shards: list[dict],
    remote: Remote,
    budget: int,
    memory_limit: str,
    threads: int,
) -> None:
    folder = stage / "months" / partition(shards[0]["month"])
    folder.mkdir(parents=True)
    config = {"memory_limit": memory_limit, "threads": threads}
    with (
        TemporaryDirectory(dir=stage) as work,
        duckdb.connect(config={**config, "temp_directory": str(Path(work) / "spill")}) as conn,
    ):
        scratch = Path(work) / "spill"
        source = stage / "source.parquet"
        headers = [str(Path(work) / f"headers-{i}.parquet") for i in range(len(shards))]
        offset = 0
        for i, (shard, header) in enumerate(zip(shards, headers, strict=True)):
            guard_disk(root, budget, shard["bytes"])
            remote.download(shard, source, root=root, disk_budget_bytes=budget)
            _set_spill(conn, root, scratch, budget)
            check_schema(conn, source)
            seen = conn.execute(
                f"CREATE TEMP TABLE headers AS SELECT * EXCLUDE (shard) FROM ({HEADERS})",
                [offset, i, str(source)],
            ).fetchall()[0][0]
            source.unlink()
            _set_spill(conn, root, scratch, budget)
            conn.execute("COPY headers TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [header])
            guard_disk(root, budget)
            conn.execute("DROP TABLE headers")
            shard["counts"] = dict.fromkeys(DISPOSITIONS, 0) | {"seen": seen}
            offset += seen

        _set_spill(conn, root, scratch, budget)
        conflicting = _repeated_keys(conn, headers)
        for i, (shard, header) in enumerate(zip(shards, headers, strict=True)):
            _set_spill(conn, root, scratch, budget)
            conn.execute(
                """CREATE TEMP TABLE hf_rows AS
                SELECT h.*, CASE
                    WHEN reason IS NOT NULL THEN 'quarantine'
                    WHEN conflicting THEN 'conflict'
                    WHEN source_ordinal != first_ordinal THEN 'duplicate'
                    ELSE 'accepted'
                END AS disposition
                FROM read_parquet(?, hive_partitioning=false) h
                LEFT JOIN repeated_keys USING (game_id)""",
                [header],
            )
            Path(header).unlink()
            groups = conn.execute("SELECT disposition, count(*) FROM hf_rows GROUP BY ALL")
            shard["counts"].update(groups.fetchall())
            if conflicting:
                conn.execute("DROP TABLE hf_rows")
                continue
            conn.execute(OUTPUTS)
            # Use a single ordered writer so row group boundaries are independent of threads.
            conn.execute("SET threads = 1")
            for table, order in ORDER.items():
                _set_spill(conn, root, scratch, budget)
                conn.execute(
                    f"COPY (SELECT * FROM {table} ORDER BY {order}) TO ? "
                    "(FORMAT PARQUET, COMPRESSION ZSTD)",
                    [str(folder / f"{table}-{i:05}.parquet")],
                )
                guard_disk(root, budget)
                conn.execute(f"DROP TABLE {table}")
            conn.execute("SET threads = ?", [threads])

        counts = _counts(shards)
        if conflicting:
            raise ConflictError(dict(counts))
        conn.execute("DROP TABLE repeated_keys; DROP TABLE quarantine")
        _set_spill(conn, root, scratch, budget)
        for table in ORDER:
            conn.read_parquet(
                str(folder / f"{table}-*.parquet"), hive_partitioning=False
            ).create_view(table)
        validate(conn, counts)


def _implementation_digest() -> str:
    return hash_json({p.name: digest(p) for p in sorted(Path(__file__).parent.glob("*.py"))})


def _snapshot_id(plan: dict, implementation: str) -> str:
    return hash_json({"implementation_sha256": implementation, "plan": plan})[:24]


def _receipt(
    folder: Path, snapshot_id: str, loaded: dict, discovered: bool, implementation: str
) -> dict:
    months, totals = {}, Counter()
    for month, shards in loaded.items():
        files = sorted((folder / "months" / partition(month)).glob("*.parquet"))
        total = len(shards)
        if {p.name for p in files} != {f"{t}-{i:05}.parquet" for t in ORDER for i in range(total)}:
            raise ValueError("snapshot extract layout mismatch")
        counts = _counts(shards)
        counts["source_bytes"] = sum(s["bytes"] for s in shards)
        counts["extract_bytes"] = sum(p.stat().st_size for p in files)
        totals.update(counts)
        complete = all(
            Path(s["path"]).name == f"train-{i:05}-of-{total:05}.parquet"
            for i, s in enumerate(shards)
        )
        months[month] = {
            **counts,
            "complete": complete,
            "extract_sha256": {p.name: digest(p) for p in files},
        }
    return {
        "snapshot_id": snapshot_id,
        "implementation_sha256": implementation,
        "discovered": discovered,
        "manifest_sha256": digest(folder / "manifest.json"),
        "months": months,
        "totals": dict(totals),
    }


def _read_receipt(folder: Path) -> dict:
    receipt = read_json(folder / "receipt.json")
    if not (
        isinstance(receipt, dict)
        and isinstance(receipt.get("discovered"), bool)
        and isinstance(receipt.get("months"), dict)
    ):
        raise ValueError("invalid snapshot receipt")
    return receipt


def _verify(folder: Path, months: list[str], receipt: dict, implementation: str) -> dict:
    manifest = folder / "manifest.json"
    if (
        digest(manifest) != receipt.get("manifest_sha256")
        or _snapshot_id(read_manifest(manifest, months), implementation) != folder.name
    ):
        raise ValueError("snapshot manifest mismatch")
    loaded = {m: [] for m in months}
    for entry in read_json(manifest):
        loaded[entry["month"]].append(entry)
    if receipt != _receipt(folder, folder.name, loaded, receipt["discovered"], implementation):
        raise ValueError("snapshot receipt or extract mismatch")
    return receipt


def load_months(
    output: Path,
    months: Iterable[str],
    *,
    manifest: Path | None = None,
    allow_network: bool = False,
    disk_budget_bytes: int = DISK_BUDGET,
    max_download_bytes: int | None = None,
    max_shard_bytes: int | None = None,
    memory_limit: str = MEMORY_LIMIT,
    threads: int = THREADS,
    transport: Transport | None = None,
) -> dict:
    """Build or verify one snapshot. Total download bytes include tree response bodies.

    Each month has numbered extract pairs in sorted shard path order. Within
    a file, rows are ordered by game_id, then color for player_games.
    A month is complete only when its shard names form the full train-N-of-M set.
    Partial sets and other naming schemes are recorded as incomplete.
    """
    output = output.resolve()
    if any(char in str(output) for char in "*?["):
        raise ValueError("output path must not contain Parquet glob characters")
    selected = sorted(set(months))
    if not selected:
        raise ValueError("select at least one month")
    for month in selected:
        partition(month)
    remote = Remote(allow_network, transport, max_download_bytes)
    implementation = _implementation_digest()
    with writer_lock(output):
        guard_disk(output, disk_budget_bytes)
        if manifest is None:
            # Only a previous tree listing establishes coverage at the pinned revision.
            for path in output.glob("[0-9a-f]" * 24 + "/receipt.json"):
                try:
                    prior = _read_receipt(path.parent)
                except (OSError, ValueError):
                    continue
                if (
                    prior["discovered"]
                    and prior.get("implementation_sha256") == implementation
                    and sorted(prior["months"]) == selected
                ):
                    return _verify(path.parent, selected, prior, implementation)
            plan = {m: remote.discover(m) for m in selected}
        else:
            plan = read_manifest(manifest, selected)
        snapshot_id = _snapshot_id(plan, implementation)
        target = output / snapshot_id
        if target.exists():
            return _verify(target, selected, _read_receipt(target), implementation)
        shards = [s for group in plan.values() for s in group]
        remaining = remote.remaining_bytes
        if remaining is not None and sum(s["bytes"] for s in shards) > remaining:
            raise ValueError("total download byte cap exceeded")
        largest = max(s["bytes"] for s in shards)
        if max_shard_bytes is not None and largest > max_shard_bytes:
            raise ValueError("shard exceeds download byte cap")
        guard_disk(output, disk_budget_bytes, largest)
        with TemporaryDirectory(dir=output) as tmp:
            stage = Path(tmp)
            for group in plan.values():
                _month(output, stage, group, remote, disk_budget_bytes, memory_limit, threads)
            write_json(stage / "manifest.json", shards)
            guard_disk(output, disk_budget_bytes)
            receipt = _receipt(stage, snapshot_id, plan, manifest is None, implementation)
            write_json(stage / "receipt.json", receipt)
            guard_disk(output, disk_budget_bytes)
            stage.rename(target)
            return receipt
