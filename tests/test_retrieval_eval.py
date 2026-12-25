"""Document-level retrieval metrics, frozen judgments and the offline ablation gate."""

import hashlib
import json
import subprocess
import sys
from collections import Counter
from math import log2
from pathlib import Path

import pytest

from chess_analytics.retrieval import (
    build_index,
    check_ablation_gate,
    chunk_corpus,
    connect,
    evaluate_benchmark,
    load_qrels,
    mrr_at_k,
    ndcg_at_k,
    recall_at_k,
)

QRELS = Path("evals/retrieval/qrels_v1.json")
SHA256 = "d4b7b1f8d23bf8f52a8d021ee767007953eafa7210c000ee622198dfc4380427"


def test_first_chunk_sets_rank_and_each_document_counts_once():
    hits = [{"source_path": p} for p in ("miss", "miss", "other", "other", "primary")]
    grades = {"primary": 2, "other": 1}
    assert recall_at_k(hits, grades, 2) == 0.5
    assert recall_at_k(hits, grades, 3) == 1
    assert mrr_at_k(hits, grades, 1) == 0
    assert mrr_at_k(hits, grades, 3) == 0.5
    ideal = 3 + 1 / log2(3)
    assert ndcg_at_k(hits, grades, 3) == pytest.approx((1 / log2(3) + 3 / 2) / ideal)
    assert ndcg_at_k(["other"], grades, 1) == pytest.approx(1 / 3)
    assert ndcg_at_k(["primary", "other"], grades, 10) == 1


@pytest.mark.parametrize("metric", [recall_at_k, mrr_at_k, ndcg_at_k])
def test_zero_scores(metric):
    assert metric([], {"a": 2}, 5) == 0
    assert metric(["b"], {"a": 1}, 10) == 0
    assert metric(["a"], {}, 5) == 0
    assert metric(["a"], {"a": 1}, 0) == 0
    assert metric(["b"] * 20 + ["a"], {"a": 1}, 1) == 0


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("schema_version", 2, "schema_version"),
        ("schema_version", True, "schema_version"),
        ("query_id", "dev-02", "duplicate query_id"),
        ("query_id", "", "query_id"),
        ("query", "  ", "query"),
        ("split", "test", "30 dev"),
        ("split", "other", "30 dev"),
        ("qrels", {}, "qrels"),
        ("qrels", [], "qrels"),
        ("qrels", dict.fromkeys("abcd", 1), "qrels"),
        ("qrels", {" ": 1}, "document ID"),
        *(("qrels", {"a": grade}, "grade") for grade in (True, 1.0, "2", 0, -1, 3)),
    ],
)
def test_invalid_qrels(project, tmp_path, field, value, error):
    data = json.loads((project / QRELS).read_bytes())
    target = data if field == "schema_version" else data["queries"][0]
    target[field] = value
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=error):
        load_qrels(path)


def test_frozen_benchmark_integrity(project):
    paths = {c.source_path for c in chunk_corpus(project)}
    benchmark = load_qrels(project / QRELS, corpus_paths=paths)
    assert benchmark.qrels_sha256 == SHA256
    assert Counter(q.split for q in benchmark.queries) == {"dev": 30, "test": 20}
    assert len({q.query for q in benchmark.queries}) == 50
    dev, test = (
        {p for q in benchmark.queries if q.split == split for p in q.qrels}
        for split in ("dev", "test")
    )
    assert dev.isdisjoint(test)
    assert dev | test <= paths
    with pytest.raises(ValueError, match="M7-DECEMBER"):
        load_qrels(project / QRELS, corpus_paths=paths - {"docs/M7-DECEMBER.md"})


def test_evaluation_checks_the_built_index(project):
    with connect() as conn:
        build_index(conn, project)
        conn.execute("DELETE FROM retrieval_chunks WHERE source_path = 'docs/METRICS.md'")
        with pytest.raises(ValueError, match="METRICS"):
            evaluate_benchmark(conn, load_qrels(project / QRELS))


def test_expands_chunk_window_and_includes_misses(project, tmp_path, monkeypatch):
    data = json.loads((project / QRELS).read_bytes())
    for row in data["queries"]:
        row["qrels"] = {"docs/answer.md": 2}
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(data))
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "answer.md").write_text("answer")
    (docs / "other.md").write_text("# One\n# Two")

    def search(conn, text, *, mode, top_k):
        if text == data["queries"][0]["query"]:
            return []
        paths = ["docs/other.md", "docs/other.md", "docs/answer.md"]
        return [{"source_path": p} for p in paths[:top_k]]

    monkeypatch.setattr("chess_analytics.retrieval.eval.search", search)
    with connect() as conn:
        build_index(conn, tmp_path)
        report = evaluate_benchmark(conn, load_qrels(path), modes=("bm25",), chunk_fetch_k=2)
    overall = report["metrics"]["overall"]["bm25"]
    assert overall["recall_at_5"] == 49 / 50
    assert overall["mrr_at_10"] == 49 / 100
    with pytest.raises(ValueError, match="requires bm25, vector and hybrid"):
        check_ablation_gate(report)


def test_real_corpus_ablation(project):
    benchmark = load_qrels(project / QRELS)
    chunks = list(chunk_corpus(project))
    reports = []
    for _ in range(2):
        with connect() as conn:
            build_index(conn, project)
            report = evaluate_benchmark(conn, benchmark)
            extensions = conn.execute("""
                SELECT extension_name FROM duckdb_extensions()
                WHERE loaded AND extension_name IN ('fts', 'vss')
            """).fetchall()
            assert not extensions
        latency = report.pop("latency_ms")
        assert latency.keys() == {"bm25", "vector", "hybrid"}
        assert all(ms >= 0 for ms in latency.values())
        reports.append(report)
    assert reports[0] == reports[1]
    assert report["query_counts"] == {"dev": 30, "test": 20, "overall": 50}
    assert report["corpus_docs"] == len({c.source_path for c in chunks})
    assert report["corpus_chunks"] == len(chunks)
    assert report["qrels_sha256"] == hashlib.sha256((project / QRELS).read_bytes()).hexdigest()
    metrics = report["metrics"]
    for mode, overall in metrics["overall"].items():
        assert overall.keys() == {
            "recall_at_5",
            "recall_at_10",
            "mrr_at_10",
            "ndcg_at_5",
            "ndcg_at_10",
        }
        for key, score in overall.items():
            expected = (30 * metrics["dev"][mode][key] + 20 * metrics["test"][mode][key]) / 50
            assert score == pytest.approx(expected)
    gate = check_ablation_gate(report)
    assert gate["passed"], gate["checks"]


def test_gate_catches_floor_and_competitive_misses_even_on_one_split():
    metrics = {
        split: {
            mode: {"recall_at_10": 0.8, "ndcg_at_10": 0.65} for mode in ("bm25", "vector", "hybrid")
        }
        for split in ("dev", "test")
    }
    metrics["test"]["bm25"]["recall_at_10"] = 0.9
    metrics["dev"]["hybrid"]["ndcg_at_10"] = 0.7
    metrics["dev"]["bm25"]["ndcg_at_10"] = 0.8
    assert check_ablation_gate({"metrics": metrics})["passed"]  # Exact 0.10 margin
    metrics["dev"]["hybrid"]["recall_at_10"] = 0.74  # Within margin, below floor
    metrics["test"]["vector"]["ndcg_at_10"] = 0.8  # Hybrid above floor, outside margin
    gate = check_ablation_gate({"metrics": metrics})
    assert not gate["passed"]
    assert {(c["split"], c["metric"]) for c in gate["checks"] if not c["passed"]} == {
        ("dev", "recall_at_10"),
        ("test", "ndcg_at_10"),
    }


@pytest.mark.parametrize("miss", [False, True])
def test_cli_eval(project, tmp_path, miss):
    path = project / QRELS
    if miss:
        data = json.loads(path.read_bytes())
        for row in data["queries"]:
            row["query"] = "..."  # Tokenless queries return no hits in any arm
        path = tmp_path / "miss.json"
        path.write_text(json.dumps(data))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "chess_analytics.retrieval",
            "eval",
            "--qrels",
            path,
            "--json",
            "--gate",
        ],
        cwd=project,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == int(miss), result.stderr
    report = json.loads(result.stdout)
    assert report["qrels_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert report["gate"]["passed"] is not miss
    assert len(report["gate"]["checks"]) == 4
