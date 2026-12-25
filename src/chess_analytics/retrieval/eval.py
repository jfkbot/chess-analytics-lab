"""Frozen document-level evaluation of the three offline retrieval arms (ADR 0131)."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from math import isclose, log2
from pathlib import Path
from statistics import fmean
from time import perf_counter
from types import MappingProxyType
from typing import NamedTuple

from duckdb import DuckDBPyConnection

from .index import search

_SPLITS = {"dev": 30, "test": 20}
_MODES = ("bm25", "vector", "hybrid")
type Grades = Mapping[str, int]
type Ranking = Iterable[str | Mapping[str, str]]


class Query(NamedTuple):
    query_id: str
    split: str
    query: str
    qrels: Grades


class Benchmark(NamedTuple):
    queries: tuple[Query, ...]
    qrels_sha256: str


def _documents(ranked: Ranking, k: int) -> list[str]:
    """First chunk wins. Only distinct source paths consume a rank."""
    paths = (hit if isinstance(hit, str) else hit["source_path"] for hit in ranked)
    return list(dict.fromkeys(paths))[: max(k, 0)]


def recall_at_k(ranked: Ranking, qrels: Grades, k: int) -> float:
    relevant = {path for path, grade in qrels.items() if grade > 0}
    return len(relevant.intersection(_documents(ranked, k))) / len(relevant) if relevant else 0.0


def mrr_at_k(ranked: Ranking, qrels: Grades, k: int) -> float:
    """Single-query reciprocal rank. The benchmark averages this over all queries."""
    for rank, path in enumerate(_documents(ranked, k), 1):
        if qrels.get(path, 0) > 0:
            return 1 / rank
    return 0.0


def ndcg_at_k(ranked: Ranking, qrels: Grades, k: int) -> float:
    def dcg(grades: Iterable[int]) -> float:
        return sum((2**grade - 1) / log2(rank + 1) for rank, grade in enumerate(grades, 1))

    ideal = dcg(sorted(qrels.values(), reverse=True)[: max(k, 0)])
    actual = dcg(qrels.get(path, 0) for path in _documents(ranked, k))
    return actual / ideal if ideal else 0.0


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _parse_query(row: dict) -> Query:
    if not isinstance(row, dict) or row.keys() != set(Query._fields):
        raise ValueError("expected query_id, split, query and qrels")
    for field in ("query_id", "query", "split"):
        if not isinstance(row[field], str) or not row[field].strip():
            raise ValueError(f"expected non-empty {field}")
    grades = row["qrels"]
    if not isinstance(grades, dict) or not 1 <= len(grades) <= 3:
        raise ValueError("expected qrels for 1 to 3 documents")
    for path, grade in grades.items():
        if not path.strip() or type(grade) is not int or grade not in (1, 2):
            raise ValueError(f"invalid document ID or grade for {row['query_id']}: {path!r}")
    return Query(row["query_id"], row["split"], row["query"], MappingProxyType(grades))


def _check_paths(queries: tuple[Query, ...], corpus_paths: Iterable[str]) -> None:
    missing = {path for q in queries for path in q.qrels}.difference(corpus_paths)
    if missing:
        raise ValueError(f"graded documents missing from corpus: {sorted(missing)}")


def load_qrels(path: Path, *, corpus_paths: Iterable[str] | None = None) -> Benchmark:
    """Validate v1 and bind the judgments to the exact bytes used for scoring."""
    raw = path.read_bytes()
    data = json.loads(raw, object_pairs_hook=_unique_keys)
    if not isinstance(data, dict) or data.keys() != {"schema_version", "queries"}:
        raise ValueError("expected schema_version and queries")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("expected schema_version 1")
    if not isinstance(data["queries"], list):
        raise ValueError("expected a list of queries")
    queries = tuple(_parse_query(row) for row in data["queries"])
    if len({q.query_id for q in queries}) != len(queries):
        raise ValueError("duplicate query_id")
    if Counter(q.split for q in queries) != _SPLITS:
        raise ValueError("expected 30 dev and 20 test queries")
    if corpus_paths is not None:
        _check_paths(queries, corpus_paths)
    return Benchmark(queries, hashlib.sha256(raw).hexdigest())


def _rank_documents(
    conn: DuckDBPyConnection, query: str, mode: str, k: int, limit: int
) -> list[str]:
    """Expand the chunk window if one source crowds out other documents."""
    while True:
        hits = search(conn, query, mode=mode, top_k=limit)
        docs = _documents(hits, k)
        if len(docs) == k or len(hits) < limit:
            return docs
        limit *= 2


def _score(docs: list[str], grades: Grades) -> dict[str, float]:
    return {
        "recall_at_5": recall_at_k(docs, grades, 5),
        "recall_at_10": recall_at_k(docs, grades, 10),
        "mrr_at_10": mrr_at_k(docs, grades, 10),
        "ndcg_at_5": ndcg_at_k(docs, grades, 5),
        "ndcg_at_10": ndcg_at_k(docs, grades, 10),
    }


def evaluate_benchmark(
    conn: DuckDBPyConnection,
    qrels: Benchmark,
    *,
    modes: tuple[str, ...] = _MODES,
    top_k_docs: int = 10,
    chunk_fetch_k: int = 50,
) -> dict:
    """Macro-average over queries, including misses. Latency is mean search ms per query."""
    if top_k_docs < 1 or chunk_fetch_k < 1:
        raise ValueError("expected positive document and chunk limits")
    counts = dict(
        conn.execute(
            "SELECT source_path, count(*) FROM retrieval_chunks GROUP BY source_path"
        ).fetchall()
    )
    _check_paths(qrels.queries, counts)
    sizes = Counter(q.split for q in qrels.queries)
    sizes["overall"] = len(qrels.queries)
    metrics: dict[str, dict] = {split: {} for split in sizes}
    latency_ms = {}
    for mode in modes:
        scores: dict[str, list[dict[str, float]]] = {split: [] for split in sizes}
        elapsed = 0.0
        for q in qrels.queries:
            start = perf_counter()
            docs = _rank_documents(conn, q.query, mode, top_k_docs, chunk_fetch_k)
            elapsed += perf_counter() - start
            row = _score(docs, q.qrels)
            scores[q.split].append(row)
            scores["overall"].append(row)
        latency_ms[mode] = 1000 * elapsed / sizes["overall"]
        for split, rows in scores.items():
            metrics[split][mode] = {key: fmean(r[key] for r in rows) for key in rows[0]}
    return {
        "qrels_sha256": qrels.qrels_sha256,
        "query_counts": dict(sizes),
        "corpus_docs": len(counts),
        "corpus_chunks": sum(counts.values()),
        "metrics": metrics,
        "latency_ms": latency_ms,
    }


def check_ablation_gate(report: dict) -> dict:
    """Require coverage and graded ranking quality independently on both splits.

    ADR 0131 specifies no thresholds. V1 requires three quarters of relevant
    documents on average and 60% of ideal discounted gain at ten. Allow 0.10
    absolute loss against the stronger baseline on each metric, equivalent to
    two full query losses on test or three on dev. This is a regression budget,
    not a statistical claim. Timings and the overall mean cannot rescue a split.
    """
    checks = []
    margin = 0.10
    for split in _SPLITS:
        arms = report["metrics"][split]
        if not all(mode in arms for mode in _MODES):
            raise ValueError("gate requires bm25, vector and hybrid")
        for metric, floor in (("recall_at_10", 0.75), ("ndcg_at_10", 0.60)):
            hybrid = arms["hybrid"][metric]
            baseline = max(("bm25", "vector"), key=lambda mode: arms[mode][metric])
            best = arms[baseline][metric]
            loss = best - hybrid
            within_margin = loss <= margin or isclose(loss, margin, rel_tol=1e-14)
            checks.append(
                {
                    "split": split,
                    "metric": metric,
                    "hybrid": hybrid,
                    "floor": floor,
                    "baseline": baseline,
                    "baseline_score": best,
                    "loss": loss,
                    "margin": margin,
                    "passed": hybrid >= floor and within_margin,
                }
            )
    return {"passed": all(check["passed"] for check in checks), "checks": checks}
