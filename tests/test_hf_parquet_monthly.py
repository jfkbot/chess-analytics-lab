"""Exercise publication and rollback with fixture-derived whole shards."""

import json
import shutil
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import duckdb
import pytest

from chess_analytics.common import digest, read_json, writer_lock
from chess_analytics.hf_parquet import ConflictError, load_months, remote
from chess_analytics.hf_parquet.__main__ import main

FIXTURE = Path(__file__).parent / "fixtures/hf_parquet/september.parquet"
SEP = "2025-09"
AUG = "2025-08"
FIRST = "SELECT * EXCLUDE (n) FROM fixture WHERE n=0"
COUNTS = dict(accepted=0, duplicate=0, quarantine=0, excluded=0, conflict=0, seen=0)


@pytest.fixture
def sample(tmp_path):
    output = tmp_path / "out"
    manifest = tmp_path / "manifest.json"
    entries, bodies = [], {}

    def add(query, month=SEP):
        path = f"data/year=2025/month={month[-2:]}/part-{len(entries)}.parquet"
        local = tmp_path / "derived.parquet"
        db.execute(f"COPY ({query}) TO ? (FORMAT PARQUET)", [str(local)])
        bodies[path] = local.read_bytes()
        entries.append(
            {**remote.PIN, "path": path, "lfs_sha256": digest(local), "bytes": local.stat().st_size}
        )
        manifest.write_text(json.dumps(entries[::-1]))

    def serve(url):
        assert not list(output.rglob("source*.parquet"))
        assert not list(output.rglob("*.part"))
        body = bodies[url.split(f"/resolve/{remote.REVISION}/")[1]]
        response = BytesIO(body)
        response.status = 200
        return response

    with duckdb.connect() as db:
        db.execute(
            """CREATE TEMP TABLE fixture AS
            SELECT * EXCLUDE (file_row_number), file_row_number AS n
            FROM read_parquet(?, file_row_number=true)""",
            [str(FIXTURE)],
        )
        transport = Mock(side_effect=serve)
        kwargs = dict(
            output=output, months=[SEP], allow_network=True, manifest=manifest, transport=transport
        )
        yield SimpleNamespace(
            **kwargs, add=add, kwargs=kwargs, db=db, entries=entries, bodies=bodies
        )


def assert_clean(output):
    assert sorted(p.name for p in output.iterdir()) == ["writer.lock"]


def test_month_set(sample, tmp_path):
    sample.db.execute("CREATE TABLE games AS SELECT 42 AS untouched")
    sample.add("SELECT * EXCLUDE (n), 'ignored' AS movetext FROM fixture WHERE n<2")
    sample.add("""SELECT * EXCLUDE (n) FROM fixture WHERE n IN (0,2)
                  UNION ALL SELECT * EXCLUDE (n) REPLACE ('?' AS Result) FROM fixture WHERE n=0""")
    sample.add(FIRST, AUG)
    args = sample.kwargs | {"months": [SEP, AUG, SEP]}
    total_bytes = sum(s["bytes"] for s in sample.entries)
    receipt = load_months(**args, max_download_bytes=total_bytes)
    snapshot = sample.output / receipt["snapshot_id"]
    assert read_json(snapshot / "receipt.json") == receipt
    assert digest(snapshot / "manifest.json") == receipt["manifest_sha256"]
    loaded = read_json(snapshot / "manifest.json")
    assert [s["path"] for s in loaded] == sorted(sample.bodies)
    for shard, expected in zip(
        loaded, sorted(sample.entries, key=lambda s: s["path"]), strict=True
    ):
        assert shard.items() >= expected.items()
    assert [s["month"] for s in loaded] == [AUG, SEP, SEP]
    assert loaded[0]["counts"] == COUNTS | dict(seen=1, accepted=1)
    assert loaded[1]["counts"] == COUNTS | dict(seen=2, accepted=2)
    assert loaded[2]["counts"] == COUNTS | dict(seen=3, accepted=1, duplicate=1, quarantine=1)
    assert receipt["months"][SEP]["accepted"] == 3
    assert receipt["months"][SEP]["source_bytes"] == total_bytes - loaded[0]["bytes"]
    assert receipt["months"][AUG]["seen"] == 1
    paths = list(snapshot.rglob("*.parquet"))
    assert receipt["totals"] == COUNTS | dict(
        accepted=4,
        seen=6,
        duplicate=1,
        quarantine=1,
        source_bytes=total_bytes,
        extract_bytes=sum(p.stat().st_size for p in paths),
    )
    assert len(paths) == 4
    for path in paths:
        assert path.name in ("games.parquet", "player_games.parquet")
        month = "2025-" + path.parent.name[-2:]
        assert digest(path) == receipt["months"][month]["extract_sha256"][path.stem]
        compression = sample.db.execute(
            "SELECT DISTINCT compression FROM parquet_metadata(?)", [str(path)]
        ).fetchall()
        assert compression == [("ZSTD",)]
    assert {p.name for p in snapshot.iterdir()} == {"manifest.json", "receipt.json", "months"}
    folder = snapshot / "months/year=2025/month=09"
    games = sample.db.read_parquet(str(folder / "games.parquet"))
    assert "movetext" not in games.columns
    assert (
        games.project("game_id").fetchall() == games.project("game_id").order("game_id").fetchall()
    )
    assert games.project("source_ordinal").order("source_ordinal").fetchall() == [(1,), (2,), (4,)]
    assert sample.db.read_parquet(str(folder / "player_games.parquet")).shape[0] == 6
    assert sample.db.execute("SELECT * FROM games").fetchall() == [(42,)]
    assert sample.transport.call_count == 3

    sample.manifest.write_text(json.dumps(sample.entries))
    assert (
        load_months(sample.output, [AUG, SEP], manifest=sample.manifest, transport=pytest.fail)
        == receipt
    )
    assert load_months(**(args | {"output": tmp_path / "again"})) == receipt
    smaller = load_months(**sample.kwargs)
    assert smaller["snapshot_id"] != receipt["snapshot_id"]
    assert read_json(snapshot / "receipt.json") == receipt


@pytest.mark.parametrize("change", ["manifest", "receipt", "extract"])
def test_no_overwrite_on_corruption(sample, change):
    sample.add(FIRST)
    receipt = load_months(**sample.kwargs)
    snapshot = sample.output / receipt["snapshot_id"]
    path = snapshot / f"{change}.json"
    if change == "extract":
        path = next(snapshot.rglob("games.parquet"))
        path.write_bytes(b"corrupt")
    else:
        payload = read_json(path)
        counts = payload[0]["counts"] if change == "manifest" else payload["totals"]
        counts["seen"] += 1
        path.write_text(json.dumps(payload))
    before = digest(path)
    with pytest.raises(ValueError, match="mismatch"):
        load_months(**sample.kwargs)
    assert digest(path) == before
    sample.transport.assert_called_once()


def test_conflict_aborts_all_months(sample):
    sample.add(FIRST, AUG)
    sample.add(f"{FIRST} UNION ALL {FIRST}")
    sample.add("""SELECT * EXCLUDE(n) REPLACE ('?' AS Black) FROM fixture WHERE n<2""")
    with pytest.raises(ConflictError) as error:
        load_months(**(sample.kwargs | {"months": [AUG, SEP]}))
    assert error.value.counts == COUNTS | dict(seen=4, conflict=3, accepted=1)
    assert_clean(sample.output)


def test_verification_before_mapping(sample):
    sample.add(FIRST)
    sample.add(FIRST)
    path = sample.entries[1]["path"]
    sample.bodies[path] = b"x" * len(sample.bodies[path])
    with pytest.raises(ValueError, match="SHA-256"):
        load_months(**sample.kwargs)
    assert_clean(sample.output)


def test_preflight(sample, monkeypatch):
    sample.add(FIRST)
    sample.add(FIRST)
    size = sample.entries[0]["bytes"]
    with pytest.raises(ValueError, match="total"):
        load_months(**sample.kwargs, max_download_bytes=size)
    with pytest.raises(ValueError, match="shard"):
        load_months(**sample.kwargs, max_shard_bytes=size - 1)
    with writer_lock(sample.output), pytest.raises(ValueError, match="writer"):
        load_months(**sample.kwargs)
    existing = sample.output / "existing"
    existing.write_bytes(bytes(size * 2))
    with pytest.raises(ValueError, match="allowance"):
        load_months(**sample.kwargs, disk_budget_bytes=size * 2)
    existing.unlink()
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=100_000_000 + size))
    with pytest.raises(ValueError, match="free disk"):
        load_months(**sample.kwargs)
    sample.transport.assert_not_called()
    assert_clean(sample.output)


def test_budget_during_stream(sample):
    sample.add(FIRST)
    size = sample.entries[0]["bytes"]
    existing = sample.output / "concurrent"

    class Interrupted(BytesIO):
        status = 200

        def read(self, n):
            if self.tell():
                existing.write_bytes(bytes(100_000))
            return super().read(min(n, size // 2))

    sample.transport.side_effect = lambda _: Interrupted(next(iter(sample.bodies.values())))
    with pytest.raises(ValueError, match="allowance"):
        load_months(**sample.kwargs, disk_budget_bytes=100_000)
    existing.unlink()
    assert_clean(sample.output)


def test_budget_after_extract(sample):
    sample.add("SELECT * EXCLUDE (n) FROM fixture")
    with pytest.raises(ValueError, match="allowance"):
        load_months(**sample.kwargs, disk_budget_bytes=sample.entries[0]["bytes"] * 5 // 4)
    sample.transport.assert_called_once()
    assert_clean(sample.output)


def test_cli(sample, capsys, monkeypatch):
    sample.add(FIRST)
    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    assert "--max-download-bytes" in capsys.readouterr().out
    args = ["--output", str(sample.output), "--month", SEP]
    with pytest.raises(SystemExit) as failed:
        main(args)
    assert failed.value.code != 0
    assert "--allow-network" in capsys.readouterr().err
    assert_clean(sample.output)

    entry = sample.entries[0]

    def serve(url):
        if "/tree/" not in url:
            return sample.transport(url)
        tree = [
            {
                "type": "file",
                "path": entry["path"],
                "size": entry["bytes"],
                "lfs": {"oid": entry["lfs_sha256"]},
            }
        ]
        response = BytesIO(json.dumps(tree).encode())
        response.status, response.headers = 200, {}
        return response

    monkeypatch.setattr(remote, "_open", serve)
    main([*args, "--allow-network"])
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["totals"]["accepted"] == 1
    monkeypatch.setattr(remote, "_open", pytest.fail)
    main([*args, "--allow-network"])
    assert json.loads(capsys.readouterr().out) == receipt
    main([*args, "--manifest", str(sample.manifest)])
    assert json.loads(capsys.readouterr().out) == receipt


def test_cli_conflict_counts(sample, capsys, monkeypatch):
    sample.add(FIRST)
    sample.add("""SELECT * EXCLUDE (n) REPLACE ('?' AS White) FROM fixture WHERE n=0""")
    monkeypatch.setattr(remote, "_open", sample.transport)
    with pytest.raises(SystemExit) as failure:
        main(
            [
                "--output",
                str(sample.output),
                "--month",
                SEP,
                "--manifest",
                str(sample.manifest),
                "--allow-network",
            ]
        )
    assert failure.value.code != 0
    assert '"conflict": 2' in capsys.readouterr().err
    assert_clean(sample.output)
