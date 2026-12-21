"""Offline stdlib-only guards for documentation invariants.

Replaces prose-only rules for ADR index parity/contiguity, relative Markdown
links and anchors, Conventional Commits type parity, the 1 MiB tracked-file
ceiling, and the docs/STATUS.md word-count ratchet.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
MAX_TRACKED_BYTES = 1_048_576
STATUS_MAX_WORDS = 696

_ADR_FILE = re.compile(r"^(\d{4})-[a-z0-9-]+\.md$")
_ADR_ROW = re.compile(
    r"^\|\s*(\d{4})\s*\|\s*\d{4}-\d{2}-\d{2}\s*\|\s*\[[^\]]+\]\(adr/([^)]+)\)\s*\|$"
)
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
_INLINE_LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_INLINE_CODE = re.compile(r"`[^`]+`")
_EXTERNAL = ("http://", "https://", "mailto:", "tel:", "data:")


def _tracked_files(root: Path = ROOT) -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=root, text=True)
    return [line for line in out.splitlines() if line]


def _strip_fenced(text: str) -> str:
    kept: list[str] = []
    fence_char, fence_len = "", 0
    for line in text.splitlines():
        match = _FENCE.match(line)
        if match:
            tok = match.group(1)
            if not fence_char:
                fence_char, fence_len = tok[0], len(tok)
                kept.append("")
                continue
            if tok[0] == fence_char and len(tok) >= fence_len and not line.strip()[len(tok) :]:
                fence_char, fence_len = "", 0
                kept.append("")
                continue
        kept.append("" if fence_char else line)
    return "\n".join(kept)


def _heading_slugs(text: str) -> set[str]:
    counts: dict[str, int] = {}
    slugs: set[str] = set()
    for line in _strip_fenced(text).splitlines():
        match = _HEADING.match(line)
        if not match:
            continue
        heading = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", match.group(1))
        heading = re.sub(r"`([^`]+)`", r"\1", heading).strip().lower()
        base = re.sub(r"[^\w\s-]", "", heading).replace(" ", "-")
        seen = counts.get(base, 0)
        slugs.add(base if seen == 0 else f"{base}-{seen}")
        counts[base] = seen + 1
    return slugs


def check_adr_index(decisions_text: str, adr_filenames: list[str]) -> list[str]:
    problems: list[str] = []
    file_nums: list[str] = []
    for name in sorted(adr_filenames):
        match = _ADR_FILE.fullmatch(name)
        if match is None:
            problems.append(f"adr-index: unexpected ADR filename {name}")
        else:
            file_nums.append(match.group(1))
    rows = [
        (m.group(1), m.group(2))
        for line in decisions_text.splitlines()
        if (m := _ADR_ROW.match(line.strip()))
    ]
    row_nums = [num for num, _ in rows]
    row_files = [name for _, name in rows]
    for num, name in rows:
        if not name.startswith(f"{num}-"):
            problems.append(f"adr-index: row {num} points to {name}")
    if len(set(row_files)) != len(row_files) or set(row_files) != set(adr_filenames):
        problems.append("adr-index: DECISIONS.md rows do not match docs/adr/ files")
    expected = [f"{i:04d}" for i in range(1, len(adr_filenames) + 1)]
    if file_nums != expected or row_nums != expected:
        problems.append("adr-contiguity: ADR numbers are not contiguous from 0001")
    return problems


def check_relative_links(
    root: Path,
    md_paths: list[str],
    overrides: dict[str, str] | None = None,
) -> list[str]:
    resolved_root = root.resolve()
    overrides = overrides or {}
    slug_cache: dict[Path, set[str]] = {}
    problems: list[str] = []

    def _read(path: Path) -> str:
        rel = path.relative_to(resolved_root).as_posix()
        return overrides[rel] if rel in overrides else path.read_text(encoding="utf-8")

    for rel in md_paths:
        if rel.startswith("docs/adr/"):
            continue
        source = (resolved_root / rel).resolve()
        body = _INLINE_CODE.sub("", _strip_fenced(_read(source)))
        for match in _INLINE_LINK.finditer(body):
            raw = match.group(1).strip()
            if not raw or raw.startswith(_EXTERNAL):
                continue
            target = raw.split()[0].strip("<>")
            path_part, sep, anchor = target.partition("#")
            dest = source if not path_part else (source.parent / unquote(path_part)).resolve()
            if not dest.is_relative_to(resolved_root) or not dest.exists():
                problems.append(f"broken-link: {rel} -> {target}")
            elif sep and dest.is_file() and dest.suffix == ".md":
                slugs = slug_cache.setdefault(dest, _heading_slugs(_read(dest)))
                if anchor not in slugs:
                    problems.append(f"broken-anchor: {rel} -> {target}")
    return problems


def _parse_pr_title_types(text: str) -> list[str]:
    match = re.search(r"(?m)^([ ]*)types:\s*\|[^\n]*\n((?:\1[ ]+\S[^\n]*\n?)+)", text)
    if not match:
        return []
    return [tok for line in match.group(2).splitlines() if (tok := line.strip()) and tok[0] != "#"]


def _parse_precommit_types(text: str) -> list[str]:
    match = re.search(
        r"(?m)^([ ]*)- id: conventional-pre-commit\n((?:\1[ ]+[^\n]*\n?)*)",
        text,
    )
    if not match:
        return []
    block = match.group(2)
    flow = re.search(r"(?m)^\s*args:\s*\[([^\]]*)\]", block)
    if flow:
        items = [tok.strip().strip("\"'") for tok in flow.group(1).split(",")]
        return [tok for tok in items if tok and not tok.startswith("-")]
    seq = re.search(r"(?m)^([ ]*)args:\s*\n((?:\1[ ]+-\s+\S[^\n]*\n?)+)", block)
    if not seq:
        return []
    items = [line.strip()[2:].strip().strip("\"'") for line in seq.group(2).splitlines()]
    return [tok for tok in items if tok and not tok.startswith("-")]


def check_commit_type_parity(pr_title_text: str, precommit_text: str) -> list[str]:
    wf_types = _parse_pr_title_types(pr_title_text)
    hook_types = _parse_precommit_types(precommit_text)
    if not wf_types or not hook_types or len(set(wf_types)) != len(wf_types):
        return ["commit-types: missing or duplicate commit types"]
    if wf_types != hook_types:
        return [f"commit-types: pr-title.yml {wf_types} != .pre-commit-config.yaml {hook_types}"]
    return []


def check_tracked_file_sizes(sizes: dict[str, int], limit: int = MAX_TRACKED_BYTES) -> list[str]:
    return [f"file-size: {p} is {s} bytes > {limit}" for p, s in sorted(sizes.items()) if s > limit]


def check_status_word_count(status_text: str, max_words: int = STATUS_MAX_WORDS) -> list[str]:
    words = len(status_text.split())
    return [] if words <= max_words else [f"status-words: {words} > {max_words}"]


def test_adr_index_matches_files_and_is_contiguous():
    adr_files = [
        Path(p).name for p in _tracked_files() if p.startswith("docs/adr/") and p.endswith(".md")
    ]
    assert (
        check_adr_index((ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8"), adr_files) == []
    )


def test_relative_links_and_anchors_resolve():
    assert check_relative_links(ROOT, [p for p in _tracked_files() if p.endswith(".md")]) == []


def test_commit_types_match_between_pr_title_and_precommit():
    pr_title = (ROOT / ".github/workflows/pr-title.yml").read_text(encoding="utf-8")
    precommit = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert check_commit_type_parity(pr_title, precommit) == []


def test_no_tracked_file_exceeds_one_mib():
    sizes = {rel: (ROOT / rel).stat().st_size for rel in _tracked_files() if (ROOT / rel).is_file()}
    assert check_tracked_file_sizes(sizes) == []


def test_status_word_count_stays_within_ratchet():
    assert check_status_word_count((ROOT / "docs/STATUS.md").read_text(encoding="utf-8")) == []


def test_each_docs_invariant_fails_when_mutated():
    adr_files = sorted(
        Path(p).name for p in _tracked_files() if p.startswith("docs/adr/") and p.endswith(".md")
    )
    decisions = (ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8")
    pr_title = (ROOT / ".github/workflows/pr-title.yml").read_text(encoding="utf-8")
    precommit = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    status = (ROOT / "docs/STATUS.md").read_text(encoding="utf-8")
    last_adr = adr_files[-1]
    last_num, next_num = last_adr[:4], f"{int(last_adr[:4]) + 1:04d}"
    next_adr = f"{next_num}{last_adr[4:]}"

    cases = {
        "adr-missing": (
            "adr-index",
            check_adr_index("\n".join(decisions.splitlines()[:-1]), adr_files),
        ),
        "adr-dangling": ("adr-index", check_adr_index(decisions, adr_files[:-1])),
        "adr-mismatch": (
            "adr-index",
            check_adr_index(decisions.replace(f"| {last_num} |", "| 9999 |", 1), adr_files),
        ),
        "adr-gap": (
            "adr-contiguity",
            check_adr_index(
                decisions.replace(last_adr, next_adr).replace(f"| {last_num} |", f"| {next_num} |"),
                [*adr_files[:-1], next_adr],
            ),
        ),
        "broken-link": (
            "broken-link",
            check_relative_links(ROOT, ["README.md"], {"README.md": "[x](docs/nope.md)\n"}),
        ),
        "escaping-link": (
            "broken-link",
            check_relative_links(ROOT, ["README.md"], {"README.md": "[x](../../../etc/passwd)\n"}),
        ),
        "broken-anchor": (
            "broken-anchor",
            check_relative_links(
                ROOT, ["CONTRIBUTING.md"], {"CONTRIBUTING.md": "[x](README.md#nope)\n"}
            ),
        ),
        "commit-types-workflow": (
            "commit-types",
            check_commit_type_parity(pr_title.replace("            revert\n", "", 1), precommit),
        ),
        "commit-types-hook": (
            "commit-types",
            check_commit_type_parity(pr_title, precommit.replace(", revert]", "]")),
        ),
        "commit-types-unpinned": (
            "commit-types",
            check_commit_type_parity(
                pr_title, re.sub(r"\n\s*args: \[feat,[^\n]+", "", precommit, count=1)
            ),
        ),
        "file-size": ("file-size", check_tracked_file_sizes({"big.bin": MAX_TRACKED_BYTES + 1})),
        "status-words": (
            "status-words",
            check_status_word_count(f"{status} {'extra ' * (STATUS_MAX_WORDS + 1)}"),
        ),
    }
    seen: set[str] = set()
    for name, (code, problems) in cases.items():
        assert code in {item.split(":", 1)[0] for item in problems}, (name, problems)
        seen.add(code)
    assert seen == {
        "adr-index",
        "adr-contiguity",
        "broken-link",
        "broken-anchor",
        "commit-types",
        "file-size",
        "status-words",
    }
