"""Offline index construction and ranked search. Only DuckDB built-ins are needed."""

import math
from pathlib import Path

import duckdb
from duckdb import DuckDBPyConnection

from .corpus import chunk_corpus, embed_terms, tokenize


def connect(db: str | Path = ":memory:", *, read_only: bool = False) -> DuckDBPyConnection:
    return duckdb.connect(
        str(db),
        read_only=read_only,
        config={"autoinstall_known_extensions": False, "autoload_known_extensions": False},
    )


def _load_semantic(conn: DuckDBPyConnection, path: Path, *, temporary: bool = False) -> str:
    """Require exactly one finite, nonzero embedding per current chunk."""
    name = "retrieval_query_vectors" if temporary else "retrieval_semantic"
    scope = "TEMP" if temporary else ""
    conn.execute(
        f"CREATE OR REPLACE {scope} TABLE {name} AS "
        "SELECT chunk_id::VARCHAR AS chunk_id, embedding::DOUBLE[] AS embedding "
        "FROM read_parquet(?)",
        [str(path.resolve(strict=True))],
    )
    valid = conn.execute(f"""
        WITH vectors AS (
            SELECT chunk_id, len(embedding) AS dim,
                   CASE WHEN list_count(embedding) = len(embedding)
                        THEN list_inner_product(embedding, embedding) ELSE 0 END AS norm_sq
            FROM {name}
        )
        SELECT count(*) = count(DISTINCT v.chunk_id)
           AND count(*) = count(c.chunk_id)
           AND count(DISTINCT dim) = 1
           AND bool_and(isfinite(norm_sq) AND norm_sq > 0)
        FROM vectors v FULL JOIN retrieval_chunks c USING (chunk_id)
    """).fetchone()
    if not valid or not valid[0]:
        raise ValueError("expected one valid semantic embedding of consistent size per chunk")
    return name


def build_index(
    conn: DuckDBPyConnection, corpus_root: Path, *, semantic_parquet: Path | None = None
) -> int:
    """Atomically replace this index, including postings and optional semantic vectors."""
    rows = []
    for chunk in chunk_corpus(corpus_root):
        terms = tokenize(chunk.text)
        rows.append({**chunk._asdict(), "terms": terms, "hashed": embed_terms(terms)})
    if not rows:
        raise ValueError("no documents or contracts found")
    conn.begin()
    try:
        conn.execute("CREATE TEMP TABLE retrieval_input AS SELECT r.* FROM unnest(?) t(r)", [rows])
        conn.execute("""
            CREATE OR REPLACE TABLE retrieval_chunks AS
            SELECT * EXCLUDE (terms) REPLACE (heading_path::VARCHAR[] AS heading_path),
                   len(terms) AS dl FROM retrieval_input;
            CREATE OR REPLACE TABLE retrieval_postings AS
            SELECT chunk_id, term, count(*) AS tf
            FROM (SELECT chunk_id, unnest(terms::VARCHAR[]) AS term FROM retrieval_input)
            GROUP BY chunk_id, term;
            DROP TABLE retrieval_input;
        """)
        if semantic_parquet:
            _load_semantic(conn, semantic_parquet)
        else:
            conn.execute("""
                CREATE OR REPLACE TABLE retrieval_semantic (chunk_id VARCHAR, embedding DOUBLE[])
            """)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(rows)


_BM25 = """
    SELECT chunk_id,
           sum(ln(1 + (n - df + 0.5) / (df + 0.5)) * tf * (1.2 + 1)
               / (tf + 1.2 * (1 - 0.75 + 0.75 * dl / avgdl)) ORDER BY term) AS score
    FROM (
        SELECT *, count(*) OVER (PARTITION BY term) AS df
        FROM retrieval_postings WHERE term IN (SELECT unnest($terms))
    ) p
    JOIN retrieval_chunks USING (chunk_id)
    CROSS JOIN (SELECT count(*) AS n, avg(dl) AS avgdl FROM retrieval_chunks)
    GROUP BY chunk_id
"""

_VECTOR = """
    SELECT chunk_id, list_cosine_similarity(embedding, $vector::DOUBLE[]) AS score
    FROM ({vectors}) v
"""

_RRF = """
    WITH lexical AS ({bm25}), dense AS ({vector}), ranks AS (
        SELECT chunk_id, row_number() OVER (ORDER BY score DESC, chunk_id) AS pos FROM lexical
        UNION ALL
        SELECT chunk_id, row_number() OVER (ORDER BY score DESC, chunk_id) AS pos FROM dense
    )
    SELECT chunk_id, sum(1.0 / (60 + pos)) AS score FROM ranks GROUP BY chunk_id
"""


def _vector_arm(
    conn: DuckDBPyConnection, terms: list[str], query_vector: list[float] | None, path: Path | None
) -> tuple[str, list[float]]:
    table = _load_semantic(conn, path, temporary=True) if path else "retrieval_semantic"
    size = conn.execute(f"SELECT len(embedding) FROM {table} LIMIT 1").fetchone()
    if size:
        if query_vector is None or len(query_vector) != size[0]:
            raise ValueError(f"semantic search requires a query vector of size {size[0]}")
        norm_sq = sum(x * x for x in query_vector)
        if not math.isfinite(norm_sq) or norm_sq == 0:
            raise ValueError("query vector must be finite and nonzero")
        return _VECTOR.format(vectors=f"SELECT * FROM {table}"), query_vector
    if query_vector is not None:
        raise ValueError("query vector requires semantic embeddings")
    vectors = "SELECT chunk_id, hashed AS embedding FROM retrieval_chunks WHERE dl > 0"
    return _VECTOR.format(vectors=vectors), embed_terms(terms)


def search(
    conn: DuckDBPyConnection,
    text: str,
    *,
    mode: str = "hybrid",
    top_k: int = 10,
    semantic_parquet: Path | None = None,
    query_vector: list[float] | None = None,
) -> list[dict]:
    """Rank full arms before limiting. Semantic queries must use the fixture's model."""
    if mode not in ("bm25", "vector", "hybrid") or top_k < 1:
        raise ValueError("expected bm25, vector or hybrid and positive top_k")
    terms = tokenize(text)
    if not terms and query_vector is None:
        return []
    params: dict = {"limit": top_k}
    sql = _BM25
    if mode != "vector":
        params["terms"] = terms
    if mode != "bm25":
        vector, params["vector"] = _vector_arm(conn, terms, query_vector, semantic_parquet)
        sql = vector if mode == "vector" else _RRF.format(bm25=_BM25, vector=vector)
    result = conn.execute(
        f"""
        SELECT chunk_id, source_path, source_kind, heading_path, chunk_index, text, score
        FROM ({sql}) ranked JOIN retrieval_chunks USING (chunk_id)
        ORDER BY score DESC, chunk_id LIMIT $limit
        """,
        params,
    )
    columns = [col[0] for col in result.description]
    return [dict(zip(columns, row, strict=True)) for row in result.fetchall()]
