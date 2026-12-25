"""Offline DuckDB retrieval over project documentation and contracts."""

from .corpus import Chunk, chunk_corpus, embed
from .eval import (
    check_ablation_gate,
    evaluate_benchmark,
    load_qrels,
    mrr_at_k,
    ndcg_at_k,
    recall_at_k,
)
from .index import build_index, connect, search

__all__ = [
    "Chunk",
    "build_index",
    "check_ablation_gate",
    "chunk_corpus",
    "connect",
    "embed",
    "evaluate_benchmark",
    "load_qrels",
    "mrr_at_k",
    "ndcg_at_k",
    "recall_at_k",
    "search",
]
