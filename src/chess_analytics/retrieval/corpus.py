"""Deterministic, repository-relative chunks and the offline vector baseline."""

import hashlib
import json
import math
import re
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple


class Chunk(NamedTuple):
    chunk_id: str
    source_path: str
    source_kind: str
    heading_path: tuple[str, ...]
    chunk_index: int
    text: str


def _sections(markdown: str) -> Iterator[tuple[tuple[str, ...], str]]:
    """Keep ATX headings in the text and ignore heading markers inside code fences."""
    headings: dict[int, str] = {}
    lines: list[str] = []
    fence = ""
    for line in markdown.splitlines():
        marker = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker:
            fence = marker[1]
        elif heading := re.match(r" {0,3}(#{1,6})\s+(.+)", line):
            if text := "\n".join(lines).strip():
                yield tuple(headings.values()), text
            lines.clear()
            level = len(heading[1])
            headings = {k: v for k, v in headings.items() if k < level}
            headings[level] = re.sub(r"\s+#+\s*$", "", heading[2]).strip()
        lines.append(line)
    if text := "\n".join(lines).strip():
        yield tuple(headings.values()), text


def chunk_corpus(root: Path) -> Iterator[Chunk]:
    """Read only v1 sources. Content changes invalidate stale Parquet keys."""
    for pattern in ("docs/**/*.md", "contracts/*.json"):
        paths = root.glob(pattern, case_sensitive=True)
        for path in sorted(paths, key=lambda p: p.as_posix()):
            if path.is_symlink() or not path.is_file():
                continue
            source = path.relative_to(root).as_posix()
            content = path.read_text(encoding="utf-8")
            if path.suffix == ".json":
                kind = "contract"
                json.loads(content)
                sections = [((path.stem,), content.strip())]
            else:
                kind = "adr" if source.startswith("docs/adr/") else "doc"
                sections = _sections(content)
            for index, (headings, text) in enumerate(sections):
                key = json.dumps([source, index, headings, text]).encode()
                yield Chunk(hashlib.sha256(key).hexdigest(), source, kind, headings, index, text)


def tokenize(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def embed(text: str) -> list[float]:
    """Hash term counts into 512 bins. Tokenless input gives the zero vector."""
    return embed_terms(tokenize(text))


def embed_terms(terms: list[str]) -> list[float]:
    counts = [0] * 512
    for term in terms:
        digest = hashlib.sha256(term.encode()).digest()
        counts[int.from_bytes(digest[:2], "big") % 512] += 1
    norm = math.sqrt(sum(x * x for x in counts)) or 1
    return [x / norm for x in counts]
