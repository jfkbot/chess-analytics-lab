"""Offline DuckDB retrieval over project documentation and contracts."""

from .corpus import Chunk, chunk_corpus, embed
from .index import build_index, connect, search

__all__ = ["Chunk", "build_index", "chunk_corpus", "connect", "embed", "search"]
