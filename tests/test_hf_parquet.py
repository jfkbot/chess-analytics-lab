"""Offline tests using only the metadata fixture and DuckDB-generated variants."""

from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from chess_analytics.common import digest, read_json
from chess_analytics.hf_parquet import (
    MAPPING_VERSION,
    ConflictError,
    load,
    shard_entry,
    validate,
    verify_source,
)
from chess_analytics.hf_parquet import source as sources

FIXTURE = Path(__file__).parent / "fixtures/hf_parquet/september.parquet"
JANUARY = "data/year=2013/month=01/train-00000-of-00001.parquet"
SEPTEMBER = "data/year=2025/month=09/train-00000-of-00062.parquet"
REVISION = "de4e636eddf568a9394cc01fb0b9e1da04a6babf"


@pytest.fixture
def conn():
    with duckdb.connect() as db:
        db.read_parquet(str(FIXTURE)).create_view("fixture")
        db.execute("CREATE VIEW first_game AS SELECT * FROM fixture LIMIT 1")
        yield db


def derived(conn, tmp_path, query):
    path = tmp_path / "derived.parquet"
    conn.execute(f"COPY ({query}) TO ? (FORMAT PARQUET)", [str(path)])
    return path


def test_fixture(conn, project):
    provenance = read_json(FIXTURE.with_name("provenance.json"))
    assert provenance["path"] == SEPTEMBER
    assert provenance["revision"] == REVISION
    assert digest(FIXTURE) == provenance["sha256"]
    assert len(conn.table("fixture").columns) == 17
    assert "movetext" not in conn.table("fixture").columns
    counts = load(conn, FIXTURE)
    assert counts == {
        "seen": 2000,
        "accepted": 2000,
        "excluded": 0,
        "quarantine": 0,
        "duplicate": 0,
        "conflict": 0,
    }
    assert conn.execute("""
        SELECT count(*) FROM fixture JOIN games ON game_id = right(Site, 8)
        WHERE Event LIKE '% swiss %' AND Event NOT LIKE 'Rated %' AND rated
    """).fetchone() == (53,)
    assert conn.execute("SELECT count(*) FROM player_games").fetchone() == (4000,)
    assert conn.execute(
        "SELECT count(*) FROM game_eligibility WHERE metric_eligible"
    ).fetchone() == (1985,)
    contract = read_json(project / "contracts/tables.json")
    for table, fact in (("games", "fact_game"), ("player_games", "fact_player_game")):
        expected = contract[fact]
        expected.pop("ply_count", None)
        expected.pop("headers_json", None)
        actual = conn.execute(f"DESCRIBE {table}").fetchall()
        assert [(name, dtype) for name, dtype, *_ in actual] == [
            (name, "TIMESTAMP WITH TIME ZONE" if dtype == "TIMESTAMPTZ" else dtype)
            for name, dtype in expected.items()
        ]
    assert conn.execute("SELECT * FROM games WHERE source_ordinal=1").fetchone() == (
        "lichess",
        "N7XFOnPO",
        1,
        "1-0",
        True,
        "Standard",
        datetime(2025, 9, 1).date(),
        datetime(2025, 9, 1, 0, 0, 1, tzinfo=UTC),
        "second",
        "360+3",
        360,
        3,
        "Queen's Indian Defense: Kasparov Variation",
        "E12",
        "Normal",
        False,
        "cc02695cc39e303e4b5f94915d5ee624394a25fafea4d7cd1e97026b492fbf4b",
    )
    assert conn.execute("""
        SELECT * FROM player_games WHERE game_id='N7XFOnPO' ORDER BY color
    """).fetchall() == [
        ("lichess", "N7XFOnPO", "black", "chevalier97", 1798, 2002, 0.0),
        ("lichess", "N7XFOnPO", "white", "joaozinhogibi", 2002, 1798, 1.0),
    ]


def test_quarantine_precedes_dedup(conn, tmp_path):
    changes = [
        ("'https://lichess.org/xN7XFOnPO' AS Site", "invalid_site"),
        ("'http://lichess.org/ABCD-123' AS Site", "invalid_site"),
        ("NULL::VARCHAR AS Site", "invalid_site"),
        ("'1' AS Result", "invalid_result"),
        ("NULL::VARCHAR AS Result", "invalid_result"),
        ("NULL::DATE AS UTCDate", "invalid_utc"),
        ("NULL::TIME AS UTCTime", "invalid_utc"),
        ("-1::SMALLINT AS WhiteElo", "invalid_rating"),
        ("-1::SMALLINT AS BlackElo", "invalid_rating"),
    ]
    queries = [f"SELECT * REPLACE ({change}) FROM first_game" for change, _ in changes]
    queries.append("SELECT * FROM first_game")
    counts = load(conn, derived(conn, tmp_path, " UNION ALL ".join(queries)))
    assert counts["seen"] == len(changes) + 1
    assert counts["quarantine"] == len(changes)
    assert counts["accepted"] == 1
    assert conn.execute("""
        SELECT source_ordinal, reason FROM quarantine ORDER BY source_ordinal
    """).fetchall() == [(i, reason) for i, (_, reason) in enumerate(changes, 1)]


@pytest.mark.parametrize("control", ["-", "60", "60+x", "60+2+1", "60+"])
def test_missing_values_and_unfinished_games(conn, tmp_path, control):
    path = derived(
        conn,
        tmp_path,
        f"""SELECT * REPLACE ('{control}' AS TimeControl, '*' AS Result,
            'Anonymous' AS White, '?' AS Black, NULL::SMALLINT AS WhiteElo)
            FROM first_game""",
    )
    assert load(conn, path)["accepted"] == 1
    assert conn.execute("""
        SELECT base_seconds, increment_seconds, marked_bot, metric_eligible FROM game_eligibility
    """).fetchone() == (None, None, False, False)
    assert conn.execute("""
        SELECT player_key, rating, opponent_rating, score FROM player_games ORDER BY color
    """).fetchall() == [(None, 1798, None, None), (None, None, 1798, None)]


def test_bot_and_draw(conn, tmp_path):
    path = derived(
        conn,
        tmp_path,
        """SELECT * REPLACE ('1/2-1/2' AS Result, 'BOT' AS BlackTitle,
            NULL::VARCHAR AS Black) FROM first_game""",
    )
    load(conn, path)
    assert conn.execute("SELECT marked_bot, metric_eligible FROM game_eligibility").fetchone() == (
        True,
        False,
    )
    assert conn.execute("SELECT min(score), max(score) FROM player_games").fetchone() == (0.5, 0.5)
    assert conn.execute("SELECT player_key FROM player_games WHERE color='black'").fetchone() == (
        None,
    )


def test_duplicate_ignores_movetext_and_keeps_first_ordinal(conn, tmp_path):
    path = derived(
        conn,
        tmp_path,
        """SELECT *, 'a' AS movetext FROM first_game
           UNION ALL SELECT *, 'b' AS movetext FROM first_game""",
    )
    counts = load(conn, path)
    assert counts["duplicate"] == counts["accepted"] == 1
    assert conn.execute("SELECT source_ordinal FROM games").fetchall() == [(1,)]
    assert conn.execute("SELECT count(*) FROM player_games").fetchone() == (2,)


def test_conflict_withholds_all_copies_and_preserves_prior_load(conn, tmp_path):
    previous = load(conn, FIXTURE)
    path = derived(
        conn,
        tmp_path,
        """(SELECT * FROM fixture LIMIT 2)
            UNION ALL SELECT * FROM first_game
            UNION ALL SELECT * REPLACE ('' AS WhiteTitle) FROM first_game""",
    )
    with pytest.raises(ConflictError, match="conflicting duplicate") as caught:
        load(conn, path)
    assert caught.value.counts == {
        "seen": 4,
        "conflict": 3,
        "accepted": 1,
        "duplicate": 0,
        "quarantine": 0,
        "excluded": 0,
    }
    validate(conn, previous)
    assert ("hf_rows",) not in conn.execute("SHOW TABLES").fetchall()


@pytest.mark.parametrize(
    ("projection", "column"),
    [
        ("* EXCLUDE (Opening)", "Opening"),
        ("* RENAME (WhiteRatingDiff AS WhiteDiff)", "WhiteRatingDiff"),
        ("* REPLACE (UTCTime::VARCHAR AS UTCTime)", "UTCTime"),
        ("* REPLACE (BlackElo::INTEGER AS BlackElo)", "BlackElo"),
        ("*, 0 AS movetext", "movetext"),
        ("*, '' AS extra", "extra"),
    ],
)
def test_reject_schema_drift(conn, tmp_path, projection, column):
    path = derived(conn, tmp_path, f"SELECT {projection} FROM first_game")
    with pytest.raises(ValueError, match=f"unexpected Parquet schema.*{column}"):
        load(conn, path)


def test_deterministic_across_threads_and_time_annotations(conn, tmp_path):
    def fingerprints(path, threads):
        conn.execute(f"SET threads={threads}")
        load(conn, path)
        return conn.execute("""
            SELECT game_id, record_fingerprint, played_at FROM games ORDER BY source_ordinal
        """).fetchall()

    expected = fingerprints(FIXTURE, 1)
    assert fingerprints(FIXTURE, 4) == expected
    conn.execute("SET TimeZone='America/Chicago'")
    path = derived(
        conn,
        tmp_path,
        """SELECT * REPLACE ((UTCTime::VARCHAR || '+00')::TIMETZ AS UTCTime) FROM fixture""",
    )
    assert conn.execute(
        "SELECT typeof(UTCTime) FROM read_parquet(?) LIMIT 1", [str(path)]
    ).fetchone() == ("TIME WITH TIME ZONE",)
    assert fingerprints(path, 4) == expected


def test_fingerprint_tracks_unmapped_fields(conn, tmp_path):
    load(conn, FIXTURE)
    original = conn.execute(
        "SELECT record_fingerprint FROM games WHERE source_ordinal=1"
    ).fetchone()
    path = derived(
        conn, tmp_path, "SELECT * REPLACE (0::SMALLINT AS WhiteRatingDiff) FROM first_game"
    )
    load(conn, path)
    assert conn.execute("SELECT record_fingerprint FROM games").fetchone() != original


def test_validation_catches_corruption(conn):
    counts = load(conn, FIXTURE)
    with pytest.raises(ValueError, match="reconciliation"):
        validate(conn, {**counts, "seen": 0})
    conn.execute("UPDATE player_games SET opponent_rating=-1 WHERE color='white'")
    with pytest.raises(ValueError, match=r"'rating_symmetry': [1-9]"):
        validate(conn, counts)


def test_manifest():
    pins = {
        JANUARY: (37303902, "0aa5515863dc728d9938f35d3714261d263263697907050b5fb83d7faa46342c"),
        SEPTEMBER: (1001990985, "048b01ad9c2e6b712bd8eec1a7d044d76397b030b544642ce58c1e66e5c3ff80"),
        "data/year=2025/month=09/train-00001-of-00062.parquet": (
            1013070003,
            "23feb1c8641270eead4b039c0abf8e3299fc74d7b3c857e17f183db3afe2361c",
        ),
    }
    assert len(read_json(Path(sources.__file__).with_name("shards.json"))) == 3
    for path, (size, checksum) in pins.items():
        entry = shard_entry(path)
        assert entry["dataset"] == "Lichess/standard-chess-games"
        assert entry["revision"] == REVISION
        assert entry["path"] == path
        assert entry["bytes"] == size
        assert entry["lfs_sha256"] == checksum
        assert entry["mapping_version"] == MAPPING_VERSION == 1
    assert shard_entry(SEPTEMBER)["sample"] == {
        "row_groups": [0, 299],
        "bytes": 215278705,
        "sha256": "366575778ee648c6b60cfd336639db9063ad2366166d55c2f84b41d89cef5407",
    }
    with pytest.raises(ValueError, match="unknown shard"):
        shard_entry("missing")


def test_verification_distinguishes_full_and_partial(conn, monkeypatch):
    with pytest.raises(ValueError, match="mismatch"):
        load(conn, FIXTURE, shard_path=JANUARY)
    with pytest.raises(ValueError, match="row-group range"):
        verify_source(FIXTURE, SEPTEMBER, row_groups=(0, 1))
    entry = shard_entry(SEPTEMBER)
    monkeypatch.setattr(sources, "shard_entry", lambda _: entry)
    entry["bytes"] = FIXTURE.stat().st_size
    entry["sample"].update(bytes=entry["bytes"], sha256=digest(FIXTURE))
    assert load(conn, FIXTURE, shard_path=SEPTEMBER, row_groups=(0, 299))["accepted"] == 2000
    with pytest.raises(ValueError, match="mismatch"):
        verify_source(FIXTURE, SEPTEMBER)
    entry["lfs_sha256"] = digest(FIXTURE)
    verify_source(FIXTURE, SEPTEMBER)
    entry["sample"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="mismatch"):
        verify_source(FIXTURE, SEPTEMBER, row_groups=(0, 299))


def test_remote_path_rejected_before_scan(conn):
    with pytest.raises(FileNotFoundError):
        load(conn, Path("https://example.invalid/games.parquet"))


def test_empty_name_is_distinct_from_missing(conn, tmp_path):
    path = derived(
        conn, tmp_path, "SELECT * REPLACE ('' AS White, NULL::VARCHAR AS Black) FROM first_game"
    )
    load(conn, path)
    assert conn.execute("SELECT color, player_key FROM player_games ORDER BY color").fetchall() == [
        ("black", None),
        ("white", ""),
    ]
