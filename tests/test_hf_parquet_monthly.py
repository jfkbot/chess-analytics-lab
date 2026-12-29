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
from chess_analytics.hf_parquet import ConflictError, load_months, monthly, remote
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

    def add(query, month=SEP, name=None):
        name = name or f"part-{len(entries)}"
        path = f"data/year=2025/month={month[-2:]}/{name}.parquet"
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


def discovery_transport(sample):
    def serve(url):
        if "/tree/" not in url:
            return sample.transport(url)
        tree = [
            {
                "type": "file",
                "path": entry["path"],
                "lfs": {
                    "oid": entry["lfs_sha256"],
                    "size": entry["bytes"],
                },
            }
            for entry in sample.entries
            if entry["path"].split("/")[2] == url.split("/")[-1]
        ]
        response = BytesIO(json.dumps(tree).encode())
        response.status, response.headers = 200, {}
        return response

    return Mock(side_effect=serve)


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
    assert len(paths) == 6
    for path in paths:
        assert path.name in {
            f"{table}-{i:05}.parquet" for table in ("games", "player_games") for i in range(2)
        }
        month = "2025-" + path.parent.name[-2:]
        assert digest(path) == receipt["months"][month]["extract_sha256"][path.name]
        compression = sample.db.execute(
            "SELECT DISTINCT compression FROM parquet_metadata(?)", [str(path)]
        ).fetchall()
        assert compression == [("ZSTD",)]
    assert {p.name for p in snapshot.iterdir()} == {"manifest.json", "receipt.json", "months"}
    folder = snapshot / "months/year=2025/month=09"
    games = sample.db.read_parquet(str(folder / "games-*.parquet"))
    assert "movetext" not in games.columns
    for path in folder.glob("games-*.parquet"):
        ids = sample.db.read_parquet(str(path)).project("game_id").fetchall()
        assert ids == sorted(ids)
    assert games.project("source_ordinal").order("source_ordinal").fetchall() == [(1,), (2,), (4,)]
    assert sample.db.read_parquet(str(folder / "player_games-*.parquet")).shape[0] == 6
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
        path = next(snapshot.rglob("games-*.parquet"))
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
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=99_999_999 + size))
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


def test_budget_after_extract(sample, monkeypatch):
    sample.add("SELECT * EXCLUDE (n) FROM fixture")
    guard = monthly.guard_disk

    def check_write(root, budget, reserve=0):
        try:
            guard(root, budget, reserve)
        except ValueError:
            assert list(root.rglob("player_games-*.parquet"))
            raise

    monkeypatch.setattr(monthly, "guard_disk", check_write)
    with pytest.raises(ValueError, match="allowance"):
        load_months(**sample.kwargs, disk_budget_bytes=sample.entries[0]["bytes"] * 7 // 5)
    sample.transport.assert_called_once()
    assert_clean(sample.output)


def test_preflight_allows_small_extracts(sample):
    for n in range(2):
        sample.add(
            f"""SELECT * EXCLUDE (n),
                (SELECT string_agg(sha256(i::VARCHAR), '') FROM range(20000) r(i)) AS movetext
                FROM fixture WHERE n={n}"""
        )
    largest = max(entry["bytes"] for entry in sample.entries)
    receipt = load_months(**sample.kwargs, disk_budget_bytes=largest + 30_000)
    assert receipt["totals"]["accepted"] == 2
    assert receipt["totals"]["extract_bytes"] < largest // 20


def test_no_room_for_spill(sample):
    sample.add(FIRST)
    with pytest.raises(ValueError, match="no disk space remains for DuckDB spill"):
        load_months(**sample.kwargs, disk_budget_bytes=sample.entries[0]["bytes"])
    assert_clean(sample.output)


def test_extract_bytes_match_across_threads(sample, tmp_path):
    sample.add(
        f"""SELECT f.* REPLACE ('https://lichess.org/' || lpad(i::VARCHAR, 8, '0') AS Site)
            FROM ({FIRST}) f, range(130000) r(i)"""
    )
    sample.add(FIRST)
    single = load_months(**sample.kwargs, threads=1)
    parallel = load_months(**(sample.kwargs | {"output": tmp_path / "parallel"}), threads=4)
    assert single == parallel
    assert single["months"][SEP]["accepted"] == 130001


def test_discovered_rerun_matches_implementation(sample, monkeypatch):
    sample.add(FIRST)
    transport = discovery_transport(sample)
    args = sample.kwargs | {"manifest": None, "transport": transport}
    monkeypatch.setattr(monthly, "_implementation_digest", lambda: "a" * 64)
    first = load_months(**args)
    monkeypatch.setattr(monthly, "_implementation_digest", lambda: "b" * 64)
    second = load_months(**args)
    assert first["snapshot_id"] != second["snapshot_id"]
    assert first["manifest_sha256"] == second["manifest_sha256"]
    assert first["implementation_sha256"] == "a" * 64
    assert second["implementation_sha256"] == "b" * 64
    assert transport.call_count == 4
    assert load_months(**(args | {"allow_network": False, "transport": pytest.fail})) == second


def test_invalid_receipt_does_not_block_unrelated_discovery(sample):
    sample.add(FIRST, AUG)
    sample.add(FIRST)
    transport = discovery_transport(sample)
    args = sample.kwargs | {"manifest": None, "transport": transport}
    august_args = args | {"months": [AUG]}
    receipt = load_months(**august_args)
    broken = sample.output / receipt["snapshot_id"] / "receipt.json"
    broken.write_text("invalid")
    assert load_months(**args)["months"].keys() == {SEP}
    with pytest.raises(ValueError):
        load_months(**august_args)
    assert broken.read_text() == "invalid"
    assert sample.transport.call_count == 2


@pytest.mark.parametrize(
    ("names", "complete"),
    [
        (["train-00001-of-00002", "train-00000-of-00002"], True),
        (["train-00000-of-00002"], False),
        (["train-00000-of-00002", "train-00001-of-00003"], False),
        (["train-00001-of-00002", "train-00002-of-00002"], False),
        (["part-0"], False),
    ],
)
def test_month_completeness(sample, names, complete):
    for name in names:
        sample.add(FIRST, name=name)
    receipt = load_months(**sample.kwargs)
    assert receipt["months"][SEP]["complete"] is complete


def test_cli(sample, capsys, monkeypatch):
    sample.add(FIRST)
    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    help_text = capsys.readouterr().out
    assert all(
        flag in help_text for flag in ("--max-download-bytes", "--memory-limit", "--threads")
    )
    args = ["--output", str(sample.output), "--month", SEP]
    with pytest.raises(SystemExit) as failed:
        main(args)
    assert failed.value.code != 0
    assert "--allow-network" in capsys.readouterr().err
    assert_clean(sample.output)

    monkeypatch.setattr(remote, "_open", discovery_transport(sample))
    main([*args, "--allow-network", "--memory-limit", "64MB", "--threads", "2"])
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
