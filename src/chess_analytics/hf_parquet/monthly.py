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
from .mapping import CLASSIFY, HEADERS, OUTPUTS
from .remote import DISK_BUDGET, Remote, Transport, partition, read_manifest
from .source import check_schema

ORDER = {"games": "game_id", "player_games": "game_id, color"}


def _counts(shards: list[dict]) -> Counter:
    counts = Counter()
    for shard in shards:
        counts.update(shard["counts"])
    return counts


def _reserve(shards: list[dict]) -> int:
    # Estimate both compressed projections at 20% of whole-shard bytes.
    return max(4096, sum(s["bytes"] for s in shards) // 5)


def _month(root: Path, stage: Path, shards: list[dict], remote: Remote, budget: int) -> None:
    folder = stage / "months" / partition(shards[0]["month"])
    folder.mkdir(parents=True)
    reserve = _reserve(shards)
    peak = max(s["bytes"] for s in shards) + reserve
    guard_disk(root, budget, peak)
    available = min(budget - disk_bytes(root), shutil.disk_usage(root).free - 100_000_000)
    config = {"max_temp_directory_size": f"{available - peak}B", "threads": 1}
    with (
        TemporaryDirectory(dir=stage) as scratch,
        duckdb.connect(config={**config, "temp_directory": scratch}) as conn,
    ):
        offset = 0
        for i, shard in enumerate(shards):
            source = stage / f"source-{i}.parquet"
            guard_disk(root, budget, shard["bytes"] + reserve)
            remote.download(shard, source, root=root, disk_budget_bytes=budget)
            check_schema(conn, source)
            append = "INSERT INTO headers" if i else "CREATE TEMP TABLE headers AS"
            seen = conn.execute(f"{append} {HEADERS}", [offset, i, str(source)]).fetchall()[0][0]
            shard["counts"] = dict.fromkeys(DISPOSITIONS, 0) | {"seen": seen}
            offset += seen
            source.unlink()

        conn.execute(f"CREATE TEMP TABLE hf_rows AS {CLASSIFY}; DROP TABLE headers")
        groups = conn.execute("SELECT shard, disposition, count(*) FROM hf_rows GROUP BY ALL")
        for i, disposition, count in groups.fetchall():
            shards[i]["counts"][disposition] = count
        counts = _counts(shards)
        if counts["conflict"]:
            raise ConflictError(dict(counts))
        conn.execute(OUTPUTS)
        validate(conn, counts)
        guard_disk(root, budget, reserve)
        for table, order in ORDER.items():
            conn.execute(
                f"COPY (SELECT * FROM {table} ORDER BY {order}) TO ? "
                "(FORMAT PARQUET, COMPRESSION ZSTD)",
                [str(folder / f"{table}.parquet")],
            )
            guard_disk(root, budget)


def _receipt(folder: Path, snapshot_id: str, loaded: dict, discovered: bool) -> dict:
    months, totals = {}, Counter()
    for month, shards in loaded.items():
        files = {t: folder / "months" / partition(month) / f"{t}.parquet" for t in ORDER}
        counts = _counts(shards)
        counts["source_bytes"] = sum(s["bytes"] for s in shards)
        counts["extract_bytes"] = sum(p.stat().st_size for p in files.values())
        totals.update(counts)
        months[month] = {**counts, "extract_sha256": {t: digest(p) for t, p in files.items()}}
    return {
        "snapshot_id": snapshot_id,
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


def _verify(folder: Path, months: list[str], receipt: dict) -> dict:
    manifest = folder / "manifest.json"
    if (
        digest(manifest) != receipt.get("manifest_sha256")
        or hash_json(read_manifest(manifest, months))[:24] != folder.name
    ):
        raise ValueError("snapshot manifest mismatch")
    loaded = {m: [] for m in months}
    for entry in read_json(manifest):
        loaded[entry["month"]].append(entry)
    if receipt != _receipt(folder, folder.name, loaded, receipt["discovered"]):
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
    transport: Transport | None = None,
) -> dict:
    """Build or verify one snapshot. Total download bytes include tree response bodies.

    Extracts are ordered by game_id, then color for player_games. External
    manifests define the selected shards and may cover only part of a month.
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
    with writer_lock(output):
        guard_disk(output, disk_budget_bytes)
        if manifest is None:
            # Only a previous tree listing establishes coverage at the pinned revision.
            for path in output.glob("[0-9a-f]" * 24 + "/receipt.json"):
                prior = _read_receipt(path.parent)
                if prior["discovered"] and sorted(prior["months"]) == selected:
                    return _verify(path.parent, selected, prior)
            plan = {m: remote.discover(m) for m in selected}
        else:
            plan = read_manifest(manifest, selected)
        snapshot_id = hash_json(plan)[:24]
        target = output / snapshot_id
        if target.exists():
            return _verify(target, selected, _read_receipt(target))
        shards = [s for group in plan.values() for s in group]
        remaining = remote.remaining_bytes
        if remaining is not None and sum(s["bytes"] for s in shards) > remaining:
            raise ValueError("total download byte cap exceeded")
        largest = max(s["bytes"] for s in shards)
        if max_shard_bytes is not None and largest > max_shard_bytes:
            raise ValueError("shard exceeds download byte cap")
        guard_disk(output, disk_budget_bytes, largest + sum(map(_reserve, plan.values())))
        with TemporaryDirectory(dir=output) as tmp:
            stage = Path(tmp)
            for group in plan.values():
                _month(output, stage, group, remote, disk_budget_bytes)
            write_json(stage / "manifest.json", shards)
            receipt = _receipt(stage, snapshot_id, plan, manifest is None)
            write_json(stage / "receipt.json", receipt)
            guard_disk(output, disk_budget_bytes)
            stage.rename(target)
            return receipt
