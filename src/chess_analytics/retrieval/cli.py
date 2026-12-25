"""Run with python -m chess_analytics.retrieval build|query|eval."""

import argparse
import json
from pathlib import Path

import duckdb

from .eval import check_ablation_gate, evaluate_benchmark, load_qrels
from .index import build_index, connect, search


def _query_vector(value: str) -> list[float]:
    vector = json.loads(value)
    if not isinstance(vector, list) or any(type(x) not in (int, float) for x in vector):
        raise argparse.ArgumentTypeError("expected a JSON array of numbers")
    return [float(x) for x in vector]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline DuckDB retrieval")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="create or replace an index")
    query = commands.add_parser("query", help="search an index or build in memory")
    benchmark = commands.add_parser("eval", help="evaluate BM25, hashed vectors and hybrid RRF")
    benchmark.add_argument("--qrels", type=Path, default=Path("evals/retrieval/qrels_v1.json"))
    benchmark.add_argument("--gate", action="store_true", help="exit 1 if ablation checks fail")
    for sub in (build, query, benchmark):
        sub.add_argument("--db", default=":memory:", help="DuckDB file (default in memory)")
        sub.add_argument("--corpus-root", type=Path, default=Path.cwd(), help="root for builds")
        sub.add_argument("--json", action="store_true")
    for sub in (build, query):
        sub.add_argument(
            "--semantic-parquet",
            type=Path,
            help="local chunk_id and embedding list columns, one row per chunk",
        )
    query.add_argument("text")
    query.add_argument("--mode", choices=("bm25", "vector", "hybrid"), default="hybrid")
    query.add_argument("--top-k", type=int, default=10)
    query.add_argument(
        "--query-vector", type=_query_vector, help="JSON array from the same semantic model"
    )
    args = parser.parse_args(argv)
    building = args.command == "build"
    try:
        with connect(args.db, read_only=not building and args.db != ":memory:") as conn:
            if building:
                count = build_index(conn, args.corpus_root, semantic_parquet=args.semantic_parquet)
                print(json.dumps({"chunks": count}) if args.json else f"Indexed {count} chunks")
                return 0
            if args.db == ":memory:":
                build_index(conn, args.corpus_root)
            if args.command == "eval":
                report = evaluate_benchmark(conn, load_qrels(args.qrels))
                if args.gate:
                    report["gate"] = check_ablation_gate(report)
                print(json.dumps(report, indent=None if args.json else 2))
                return int(args.gate and not report["gate"]["passed"])
            hits = search(
                conn,
                args.text,
                mode=args.mode,
                top_k=args.top_k,
                semantic_parquet=args.semantic_parquet,
                query_vector=args.query_vector,
            )
            if args.json:
                print(json.dumps(hits, ensure_ascii=False))
            else:
                for hit in hits:
                    heading = " > ".join(hit["heading_path"])
                    print(f"{hit['score']:.6f}  {hit['source_path']}  {heading}")
                    print(hit["text"], end="\n\n")
            return 0
    except (OSError, ValueError, duckdb.Error) as exc:
        parser.error(str(exc))
