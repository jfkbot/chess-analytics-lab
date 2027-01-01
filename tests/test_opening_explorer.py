"""Offline opening replay and a small synthetic publication, independent of Pages staging."""

import gzip
import hashlib
import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import chess
import pytest

from chess_analytics import opening_explorer as explorer

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / explorer.SOURCE
HEADER = "eco\tname\tpgn\n"
ORDERS = ("d4 Nf6 c4 e6 Nf3 d5", "d4 d5 c4 e6 Nf3 Nf6")


def played(san):
    board = chess.Board()
    for move in san.split():
        board.push_san(move)
    return board


def fixture_report():
    key = played(ORDERS[0]).epd()
    view = {
        "denominator_games": 90,
        "positions": {
            "a": {
                "position_key": key,
                "games": 19,
                "acyclic_routes": 2,
                "routes": [
                    {"san": "1.d4 Nf6 2.c4 e6 3.Nf3 d5", "games": 10},
                    {"san": "1.d4 d5 2.c4 e6 3.Nf3 Nf6", "games": 9},
                ],
            },
            "b": {
                "position_key": played("e4 e5 Nf3 Nc6 Bb5 a6").epd(),
                "games": 10,
                "acyclic_routes": 2,
                "routes": [{"san": "1.e4 e5 2.Nf3 Nc6 3.Bb5 a6", "games": 9}],
            },
            "c": {"position_key": "suppressed", "games": 9},
            "d": {"position_key": "unranked", "games": 10},
        },
        "rankings": {"recurring": {"ids": ["a", "c"]}, "transposing": {"ids": ["a", "b"]}},
    }
    return {
        "plan": {"min_ply": 6, "max_ply": 20, "position_key_version": explorer.KEY_VERSION},
        "corpus_snapshot_id": "fixture-corpus",
        "visit_snapshot_id": "fixture-visits",
        "training_sources": [
            {"cohort": cohort, "first_date": "2025-01-01", "last_date": "2025-01-02"}
            for cohort in ("elite_reference", "rated_public")
        ],
        "cohorts": {
            "elite_reference": {"views": {"all": view, "family": {}, "lens": {}}},
            "rated_public": {
                "views": {
                    "all": {
                        "denominator_games": 30,
                        "rankings": {"recurring": {"ids": []}, "transposing": {"ids": []}},
                        "positions": {},
                    }
                }
            },
        },
    }


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    directory = tmp_path_factory.mktemp("explorer")
    explorer.publish(ROOT, directory, fixture_report())
    return directory


def test_replay_counts_and_determinism(assets, tmp_path):
    explorer.publish(ROOT, tmp_path, fixture_report())
    for filename in ("opening-index-v1.json", "opening-counts-v1.json"):
        raw = (assets / filename).read_bytes()
        assert raw == (tmp_path / filename).read_bytes()
        assert (
            raw
            == json.dumps(
                json.loads(raw), ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        )
    raw = (assets / "opening-index-v1.json").read_bytes()
    assert len(raw) <= 1_500_000
    assert len(gzip.compress(raw, compresslevel=9, mtime=0)) <= 250_000
    index = json.loads(raw)
    assert index["source_commit"] == "468fab651fdf9d85683f1536b60a90c069b45c32"
    assert index["parser_version"] == "1.11.2"
    assert index["position_key_version"] == "standard-fen-first-four-legal-ep-1.0"
    assert (
        index["manifest_sha256"]
        == hashlib.sha256((SOURCE / "manifest.txt").read_bytes()).hexdigest()
    )
    lines, positions = index["lines"], index["positions"]
    assert len(lines) == 3865
    assert len(positions) == 7982
    assert sum(map(len, positions.values())) == 37700
    assert max(len(moves.split()) for _, _, moves in lines) == 36
    assert sum(n > 1 for n in Counter(name for _, name, _ in lines).values()) == 307
    assert len(positions[played("e4").epd()]) == 2032
    assert chess.Board().epd() not in positions
    assert all(matches == sorted(matches) for matches in positions.values())


def test_both_arrivals_match_the_same_lines(assets):
    index = json.loads((assets / "opening-index-v1.json").read_bytes())
    first, second = (played(order).epd() for order in ORDERS)
    assert first == second
    visits = index["positions"][first]
    assert len({identifier for identifier, _ in visits}) == len(visits) == 92
    assert {ply for _, ply in visits} == {6}
    lines = [index["lines"][identifier] for identifier, _ in visits]
    assert len({tuple(moves.split()[:6]) for _, _, moves in lines}) == 7
    assert {("E04", "Catalan Opening: Open Defense"), ("D24", "Queen's Gambit Accepted")} <= {
        (eco, name) for eco, name, _ in lines
    }


def test_repeated_visits_and_duplicate_names():
    rows = "A00\tSame\t1. Nf3 Nf6 2. Ng1 Ng8 3. Nf3\nA00\tSame\t1. Nf3 d5\n"
    index = explorer.named_index({"a.tsv": (HEADER + rows).encode()})
    assert index["positions"][played("Nf3").epd()] == [(0, 1), (0, 5), (1, 1)]
    assert index["positions"][chess.Board().epd()] == [(0, 4)]


def test_cell_floor_and_union_without_family_counts(assets):
    raw = (assets / "opening-counts-v1.json").read_bytes()
    assert len(raw) <= 64_000
    data = json.loads(raw)
    assert data["visit_snapshot_id"] == "fixture-visits"
    assert data["corpus_snapshot_id"] == "fixture-corpus"
    assert data["cohorts"]["rated_public"]["positions"] == {}
    elite = data["cohorts"]["elite_reference"]
    assert elite["windows"] == [["2025-01-01", "2025-01-02"]]
    assert elite["denominator_games"] == 90
    assert elite["positions"] == {
        played(ORDERS[0]).epd(): {
            "games": 19,
            "acyclic_routes": 2,
            "routes": [{"san": "1.d4 Nf6 2.c4 e6 3.Nf3 d5", "games": 10}],
        },
        played("e4 e5 Nf3 Nc6 Bb5 a6").epd(): {"games": 10, "acyclic_routes": 2, "routes": []},
    }


@pytest.mark.parametrize("name", ["manifest.txt", "e.tsv", "COPYING.txt", "README.md"])
def test_corrupt_sources_fail_before_decode(tmp_path, name):
    directory = tmp_path / explorer.SOURCE
    shutil.copytree(SOURCE, directory)
    (directory / name).write_bytes(b"\xff")
    with pytest.raises(ValueError, match=r"digest changed|SHA-256 mismatch"):
        explorer.publish(tmp_path, tmp_path, fixture_report())
    assert not (tmp_path / "opening-index-v1.json").exists()


@pytest.mark.parametrize(
    "row",
    ["A00\tMissing", "A00\t\t1. e4", "XYZ\tBad\t1. e4", "A00\tBad\t1. e4\textra"],
)
def test_malformed_row_identifies_source(row):
    with pytest.raises(ValueError, match=r"a.tsv:2"):
        explorer.named_index({"a.tsv": (HEADER + row).encode()})


@pytest.mark.parametrize("pgn", ["1. e5", "1. --", "1. e4 1-0", "1. e4 e5 2.", "1. e4 e5 junk"])
def test_unconsumed_or_illegal_move_fails_build(tmp_path, monkeypatch, pgn):
    raw = (HEADER + "A00\tTest\t" + pgn).encode()
    monkeypatch.setattr(explorer, "verified_sources", lambda _: {"a.tsv": raw})
    with pytest.raises(ValueError, match=r"a.tsv:2 .*move"):
        explorer.publish(ROOT, tmp_path, fixture_report())


@pytest.mark.parametrize("limit", ["INDEX_BYTES", "INDEX_GZIP_BYTES", "COUNTS_BYTES"])
def test_size_limits_fail_publication(tmp_path, monkeypatch, limit):
    monkeypatch.setattr(explorer, limit, 1)
    monkeypatch.setattr(explorer, "verified_sources", lambda _: {})
    with pytest.raises(ValueError, match="exceeds"):
        explorer.publish(ROOT, tmp_path, fixture_report())
    assert not list(tmp_path.iterdir())


def test_chess_js_every_visit_and_special_keys(assets):
    absent = played("e4")
    legal = played("e4 a6 e5 d5")
    pinned = chess.Board("k3r3/8/8/3pP3/8/8/8/4K3 w - d6 0 5")
    assert absent.epd().endswith(" -")
    assert legal.epd().endswith(" d6")
    assert pinned.has_pseudo_legal_en_passant() and pinned.epd().endswith(" -")
    start = chess.Board()
    clocks = chess.Board(start.epd() + " 43 99")
    turn = chess.Board(start.fen().replace(" w ", " b "))
    rights = chess.Board(start.fen().replace("KQkq", "Qkq"))
    repeat = played("Nf3 Nf6 Ng1 Ng8")
    assert start.epd() == clocks.epd() == repeat.epd()
    assert len({start.epd(), turn.epd(), rights.epd()}) == 3
    boards = [absent, legal, pinned, start, clocks, turn, rights, repeat]
    subprocess.run(
        ["node", ROOT / "tests/js/opening_parity.mjs", assets / "opening-index-v1.json"],
        input=json.dumps([[b.fen(en_passant="fen"), b.epd()] for b in boards]),
        text=True,
        check=True,
        timeout=60,
    )
