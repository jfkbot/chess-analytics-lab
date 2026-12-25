"""Offline checks of the retrieval index and its standalone module entry point."""

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from chess_analytics.retrieval import build_index, chunk_corpus, connect, embed, search


@pytest.fixture
def corpus(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, text in {
        "a": "rook rook",
        "b": "rook bishop",
        "c": "king bishop pawn pawn",
        "d": "pawn",
    }.items():
        (docs / f"{name}.md").write_text(text, encoding="utf-8")
    return tmp_path


@pytest.fixture
def index(corpus):
    with connect() as conn:
        assert build_index(conn, corpus) == 4
        yield conn


def test_chunk_boundaries_and_stable_ids(tmp_path):
    docs = tmp_path / "docs"
    (docs / "adr").mkdir(parents=True)
    (docs / "guide").mkdir()
    (tmp_path / "contracts/sub").mkdir(parents=True)
    (tmp_path / "README.md").write_text("# ignored")
    (docs / "excluded.json").write_text("{}")
    (tmp_path / "contracts/sub/excluded.json").write_text("{}")
    (docs / "adr/001.md").write_text("# First\n## Scope\nSome text")
    guide = docs / "guide/index.md"
    guide.write_text(
        "Preamble\n# Guide\n### Detail ###\n````sh\n```\n# code\n````\n"
        "## Next\n~~~\n# code\n~~~\n## Next\n# End\n"
    )
    (tmp_path / "contracts/game.json").write_text('{"id":"game"}')
    chunks = list(chunk_corpus(tmp_path))
    assert chunks == list(chunk_corpus(tmp_path))
    assert [c.source_kind for c in chunks] == ["adr"] * 2 + ["doc"] * 6 + ["contract"]
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert chunks[1].heading_path == ("First", "Scope")
    assert chunks[1].text == "## Scope\nSome text"
    sections = chunks[2:-1]
    assert all(c.source_path == "docs/guide/index.md" for c in sections)
    assert [c.chunk_index for c in sections] == list(range(6))
    assert [c.heading_path for c in sections] == [
        (),
        ("Guide",),
        ("Guide", "Detail"),
        ("Guide", "Next"),
        ("Guide", "Next"),
        ("End",),
    ]
    assert sections[0].text == "Preamble"
    assert "# code" in sections[2].text and "# code" in sections[3].text
    assert chunks[-1].heading_path == ("game",)
    assert json.loads(chunks[-1].text) == {"id": "game"}
    guide.write_text(guide.read_text() + "new text")
    changed = list(chunk_corpus(tmp_path))
    assert changed[-2].chunk_id != chunks[-2].chunk_id
    assert changed[:-2] == chunks[:-2]


def test_repo_corpus_smoke(project):
    chunks = list(chunk_corpus(project))
    sources = {c.source_path: c.source_kind for c in chunks}
    assert sources["docs/STATUS.md"] == "doc"
    assert sources["docs/adr/0131-duckdb-hybrid-retrieval-evals.md"] == "adr"
    assert sources["contracts/mean_centipawn_loss.json"] == "contract"
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    with connect() as conn:
        assert build_index(conn, project) == len(chunks)
        hits = search(conn, "list_cosine_similarity")
        assert any(hit["source_path"].startswith("docs/adr/0131-") for hit in hits)


def test_hashed_vectors_are_portable():
    vector = embed("Rook e4 e4")
    assert len(vector) == 512
    assert all(isinstance(x, float) for x in vector)
    assert math.hypot(*vector) == pytest.approx(1)
    assert vector[43] == 1 / math.sqrt(5)
    assert vector[151] == 2 / math.sqrt(5)
    assert embed("e4_ROOK-e4") == vector
    assert embed("...") == [0.0] * 512
    other = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "from chess_analytics.retrieval import embed; print(embed('Rook e4 e4'))",
        ],
        text=True,
    )
    assert json.loads(other) == vector


def test_no_extension_downloads(index):
    assert index.execute("""
        SELECT current_setting('autoinstall_known_extensions'),
               current_setting('autoload_known_extensions')
    """).fetchone() == (False, False)
    assert (
        index.execute("""
        SELECT extension_name FROM duckdb_extensions()
        WHERE loaded AND extension_name IN ('fts', 'vss')
    """).fetchall()
        == []
    )


def test_bm25_matches_formula_and_rewards_shorter_documents(index):
    def score(tf, dl):
        idf = math.log(1 + (4 - 2 + 0.5) / (2 + 0.5))
        return idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * dl / (9 / 4)))

    hits = search(index, "ROOK rook", mode="bm25")
    assert [h["text"] for h in hits] == ["rook rook", "rook bishop"]
    assert [h["score"] for h in hits] == pytest.approx([score(2, 2), score(1, 2)])
    hits = search(index, "bishop", mode="bm25")
    assert [h["score"] for h in hits] == pytest.approx([score(1, 2), score(1, 4)])
    assert search(index, "rook bishop", mode="bm25")[0]["score"] == pytest.approx(2 * score(1, 2))
    assert search(index, "unknown", mode="bm25") == []


def test_vector_cosine_and_tie_order(index):
    hits = search(index, "rook", mode="vector")
    assert [h["score"] for h in hits] == pytest.approx([1, 1 / math.sqrt(2), 0, 0])
    assert hits[2]["chunk_id"] < hits[3]["chunk_id"]
    assert hits[:2] == search(index, "rook", mode="vector", top_k=2)
    assert search(index, " ... ") == []
    with pytest.raises(ValueError, match="positive"):
        search(index, "rook", top_k=0)
    with pytest.raises(ValueError, match="bm25"):
        search(index, "rook", mode="bad")


def test_rebuild_replaces_postings_and_skips_zero_vectors(index, corpus):
    (corpus / "docs/a.md").write_text("...")
    assert build_index(index, corpus) == 4
    assert [h["text"] for h in search(index, "rook", mode="bm25")] == ["rook bishop"]
    hits = search(index, "rook", mode="hybrid")
    assert [h["score"] for h in hits] == pytest.approx([2 / 61, 1 / 62, 1 / 63])
    assert all(h["text"] != "..." for h in hits)


def _parquet(conn, path: Path, query: str):
    conn.execute(f"COPY ({query}) TO ? (FORMAT PARQUET)", [str(path)])
    return path


@pytest.fixture
def semantic(index, tmp_path):
    return _parquet(
        index,
        tmp_path / "vectors.parquet",
        """
        SELECT chunk_id, CASE text
            WHEN 'rook rook' THEN [-1, 0]
            WHEN 'rook bishop' THEN [3, 4]
            WHEN 'pawn' THEN [0, 1]
            ELSE [1, 0] END AS embedding
        FROM retrieval_chunks ORDER BY source_path DESC
        """,
    )


def test_semantic_override_and_rrf_before_limit(index, semantic):
    options = {"semantic_parquet": semantic, "query_vector": [1.0, 0.0]}
    dense = search(index, "rook", mode="vector", **options)
    assert [h["score"] for h in dense] == pytest.approx([1, 0.6, 0, -1])
    hits = search(index, "rook", **options)
    assert [h["text"] for h in hits] == [
        "rook bishop",
        "rook rook",
        "king bishop pawn pawn",
        "pawn",
    ]
    assert [h["score"] for h in hits] == pytest.approx([2 / 62, 1 / 61 + 1 / 64, 1 / 61, 1 / 63])
    assert search(index, "rook", top_k=1, **options) == hits[:1]
    assert search(index, "rook", mode="vector")[0]["text"] == "rook rook"


@pytest.mark.parametrize(
    "query",
    [
        "SELECT chunk_id, [1, 0] embedding FROM retrieval_chunks LIMIT 3",
        "SELECT 'stale' chunk_id, [1, 0] embedding FROM retrieval_chunks",
        "SELECT * FROM retrieval_semantic UNION ALL SELECT 'extra', [1, 0]",
        "SELECT * FROM retrieval_semantic UNION ALL SELECT * FROM retrieval_semantic",
        "SELECT chunk_id, [0, 0] embedding FROM retrieval_chunks",
        "SELECT chunk_id, [1, NULL] embedding FROM retrieval_chunks",
        "SELECT chunk_id, ['NaN'::DOUBLE, 1] embedding FROM retrieval_chunks",
        "SELECT chunk_id, IF(text='pawn', [1], [1, 2]) embedding FROM retrieval_chunks",
    ],
)
def test_invalid_fixture_rolls_back(index, corpus, semantic, query):
    build_index(index, corpus, semantic_parquet=semantic)
    bad = _parquet(index, corpus / "bad.parquet", query)
    with pytest.raises(ValueError, match="semantic embedding"):
        build_index(index, corpus, semantic_parquet=bad)
    assert search(index, "rook", mode="vector", query_vector=[1, 0])[0]["text"].startswith("king")


def test_semantic_query_requires_matching_vector(index, semantic, corpus):
    with pytest.raises(ValueError, match="requires semantic"):
        search(index, "rook", query_vector=[1, 0])
    build_index(index, corpus, semantic_parquet=semantic)
    for vector in (None, [1], [0, 0], [math.inf, 0]):
        with pytest.raises(ValueError, match="query vector"):
            search(index, "rook", mode="vector", query_vector=vector)
    assert search(index, "rook", mode="bm25")[0]["text"] == "rook rook"
    build_index(index, corpus)
    assert search(index, "rook", mode="vector")[0]["text"] == "rook rook"


def _cli(*args):
    return subprocess.check_output(
        [sys.executable, "-m", "chess_analytics.retrieval", *args], text=True
    )


def test_cli_persistent_and_in_memory(corpus, semantic):
    db = corpus / "index.duckdb"
    assert json.loads(_cli("build", "--db", db, "--corpus-root", corpus, "--json")) == {"chunks": 4}
    for mode in ("bm25", "vector", "hybrid"):
        hits = json.loads(
            _cli("query", "rook", "--db", db, "--mode", mode, "--top-k", "1", "--json")
        )
        assert len(hits) == 1
        assert hits[0]["source_path"] == "docs/a.md"
        assert hits[0]["source_kind"] == "doc"
        assert hits[0]["chunk_id"] == next(chunk_corpus(corpus)).chunk_id
    assert "docs/b.md" in _cli("query", "bishop", "--corpus-root", corpus)
    query = ("query", "rook", "--db", db, "--mode", "vector", "--query-vector", "[1,0]", "--json")
    override = json.loads(_cli(*query, "--semantic-parquet", semantic))
    assert override[0]["source_path"] == "docs/c.md"
    _cli("build", "--db", db, "--corpus-root", corpus, "--semantic-parquet", semantic)
    assert json.loads(_cli(*query)) == override
