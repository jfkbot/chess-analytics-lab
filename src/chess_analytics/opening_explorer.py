"""Offline Pages assets for the opening position explorer (ADR 0137)."""

import gzip
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import chess

from chess_analytics.dashboard_cube import MIN_CELL

SOURCE = Path("site/vendor/chess-openings")
COMMIT = "468fab651fdf9d85683f1536b60a90c069b45c32"
MANIFEST = "1ac4c8db9e0d2e8be79a5518149ba98385c80e8f473c4e32a4fa9e49fb37d5a8"
NOTICES = {
    "README.md": "bf7f1a1dc5de97559d34371a46f9d4f83fdcba461feb33d7703479f1740d1a38",
    "COPYING.txt": "a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499",
}
TSVS = tuple(f"{letter}.tsv" for letter in "abcde")
KEY_VERSION = "standard-fen-first-four-legal-ep-1.0"
INDEX_BYTES = 1_500_000
INDEX_GZIP_BYTES = 250_000
COUNTS_BYTES = 64_000


def verified_sources(directory: Path) -> dict[str, bytes]:
    """Authenticate the complete set before interpreting any TSV as text."""
    manifest = (directory / "manifest.txt").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("Opening manifest digest changed")
    hashes = {
        name: sha for sha, name in (row.split("  ") for row in manifest.decode().splitlines())
    }
    if tuple(hashes) != TSVS:
        raise ValueError("Unexpected opening files")
    sources = {}
    for name, expected in (hashes | NOTICES).items():
        raw = (directory / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Opening source SHA-256 mismatch for {name}")
        if name in hashes:
            sources[name] = raw
    return sources


def replay(pgn: str, location: str) -> Iterator[tuple[str, str]]:
    """Consume the TSV's numbered SAN grammar strictly, including the last token."""
    board = chess.Board()
    tokens = iter(pgn.split())
    while True:
        token = next(tokens, None)
        if token is None and board.ply():
            return
        if board.turn == chess.WHITE:
            if token != f"{board.fullmove_number}.":
                raise ValueError(
                    f"{location} expected move {board.fullmove_number}., got {token!r}"
                )
            token = next(tokens, None)
        try:
            move = board.parse_san(token or "")
            if not move or board.san(move) != token:
                raise ValueError("Expected canonical SAN")
        except ValueError as error:
            raise ValueError(
                f"{location} invalid move {token!r} at ply {board.ply() + 1}"
            ) from error
        board.push(move)
        yield move.uci(), board.epd()


def named_index(sources: dict[str, bytes]) -> dict:
    lines = []
    positions: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for filename, raw in sources.items():
        rows = iter(raw.decode("utf-8").splitlines())
        if next(rows, "") != "eco\tname\tpgn":
            raise ValueError(f"{filename}:1 invalid header")
        for number, row in enumerate(rows, 2):
            location = f"{filename}:{number}"
            fields = row.split("\t")
            if len(fields) != 3 or not all(field.strip() for field in fields):
                raise ValueError(f"{location} malformed opening row {row!r}")
            eco, name, pgn = fields
            if not re.fullmatch(r"[A-E][0-9]{2}", eco) or eco[0].lower() != filename[0]:
                raise ValueError(f"{location} invalid ECO {eco!r}")
            moves = []
            # File, row and ply iteration already give the required (ID, ply) order.
            for ply, (uci, key) in enumerate(replay(pgn, location), 1):
                moves.append(uci)
                positions[key].append((len(lines), ply))
            lines.append((eco, name, " ".join(moves)))
    return {
        "schema_version": "1.0",
        "position_key_version": KEY_VERSION,
        "source_commit": COMMIT,
        "manifest_sha256": MANIFEST,
        "parser_version": chess.__version__,
        "lines": lines,
        "positions": positions,
    }


def ranked_counts(view: dict) -> dict:
    ids = {
        identifier
        for kind in ("recurring", "transposing")
        for identifier in view["rankings"][kind]["ids"][:20]
    }
    positions = {}
    for identifier in ids:
        board = view["positions"][identifier]
        if board["games"] < MIN_CELL:
            continue
        positions[board["position_key"]] = {
            "games": board["games"],
            "acyclic_routes": board["acyclic_routes"],
            "routes": [
                {"san": route["san"], "games": route["games"]}
                for route in board["routes"][:3]
                if route["games"] >= MIN_CELL
            ],
        }
    return positions


def game_counts(report: dict) -> dict:
    plan = report["plan"]
    if plan["position_key_version"] != KEY_VERSION:
        raise ValueError("Explorer and publication position keys differ")
    cohorts = {}
    for cohort in ("elite_reference", "rated_public"):
        view = report["cohorts"][cohort]["views"]["all"]
        cohorts[cohort] = {
            "denominator_games": view["denominator_games"],
            "windows": [
                [s["first_date"], s["last_date"]]
                for s in report["training_sources"]
                if s["cohort"] == cohort
            ],
            "positions": ranked_counts(view),
        }
    return {
        "schema_version": "1.0",
        "position_key_version": KEY_VERSION,
        "corpus_snapshot_id": report["corpus_snapshot_id"],
        "visit_snapshot_id": report["visit_snapshot_id"],
        "min_ply": plan["min_ply"],
        "max_ply": plan["max_ply"],
        "cohorts": cohorts,
    }


def compact(data: dict, limit: int, compressed_limit: int | None = None) -> bytes:
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if len(raw) > limit:
        raise ValueError(f"Opening asset exceeds {limit} raw bytes")
    if compressed_limit is not None:
        compressed = gzip.compress(raw, compresslevel=9, mtime=0)
        if len(compressed) > compressed_limit:
            raise ValueError(f"Opening asset exceeds {compressed_limit} gzip bytes")
    return raw


def publish(repo: Path, assets: Path, report: dict) -> list[Path]:
    directory = repo / SOURCE
    index = named_index(verified_sources(directory))
    lines = compact(index, INDEX_BYTES, INDEX_GZIP_BYTES)
    counts = compact(game_counts(report), COUNTS_BYTES)
    (assets / "opening-index-v1.json").write_bytes(lines)
    (assets / "opening-counts-v1.json").write_bytes(counts)
    return [directory / name for name in (*TSVS, *NOTICES, "manifest.txt")]
