# 0131. Plan hybrid retrieval evals in DuckDB

- Status: proposed, accepted on merge
- Date: 2026-12-24

## Context

On 2026-12-20, John chose AI-engineering portfolio expansions for the job
search. This ADR plans track #2, hybrid RAG with retrieval evals in DuckDB.
It is listed as out of scope in
[ADR 0130](0130-coach-agent-and-trace-explorer.md).

The project already pins `duckdb==2.0.1` as a core dependency. The `fts`
and `vss` extensions are uninstalled, and `tests/conftest.py` blocks
socket connections. Extension downloads would fail in offline tests, so
the design uses only built-in DuckDB SQL.

## Decision

Merge this ADR and its index row first, in a dedicated PR. The docs tests
require contiguous ADR numbers, so ADR 0131 merges before the parallel
ADR 0132.

### Offline DuckDB design

Use DuckDB 2.0.1 offline with `autoinstall_known_extensions=false`. Keep
the index within built-in SQL and add zero core dependencies.

Use pure-SQL BM25 over a postings table for the lexical arm. Set `k1` to
1.2 and `b` to 0.75.

Use the built-in `list_cosine_similarity` for the vector arm. Combine the
lexical and vector ranks with SQL Reciprocal Rank Fusion (RRF) at `k=60`.

### Corpus

Chunk project docs, ADRs and contracts by heading. Limit the v1 corpus to
those sources.

### Embeddings

Use deterministic 512-dimensional hashed vectors as the baseline. Run
that baseline in offline CI.

Generate the optional semantic vectors locally and commit them as a
Parquet fixture for ablation. CI reads the fixture offline.

### Surface and evals

Expose retrieval through a standalone CLI. Freeze a 50-query benchmark in
`evals/retrieval/qrels_v1.json` with 30 dev queries and 20 test queries.

Compare BM25, Vector and Hybrid RRF on the same benchmark. Report
Recall@5, Recall@10, MRR@10 and NDCG@10 for each arm.

Publish the results on a new `retrieval.html` Pages view. Add the page to
`LAB_NAV` in `scripts/build_docs_site.py`. Keep `search_docs` out of the
v1 coach tools.

### Frozen boundary

- Leave `analyst/*` untouched, including `live_runner.FROZEN_FILES`.
- Leave `coach/instructions.py` and the v1 `coach/schema.py` untouched.
- Keep `docs/METRICS.md` read-only and leave `common.py` hashing untouched.
- Leave historical receipts and merged ADR bodies untouched.
- Leave `docs/STATUS.md` untouched at its 696-word limit.

### PR slice plan

Each PR stays near the 400-line soft limit, opens ready for review, and has
one theme.

- **PR 1.** This ADR and its `docs/DECISIONS.md` row.
- **PR 2.** Offline DuckDB hybrid index in `src/chess_analytics/retrieval/`
  with BM25, hashed vectors, RRF and the standalone CLI.
- **PR 3.** Frozen 50-query benchmark and ablation gate.
- **PR 4.** The `retrieval.html` Pages view.

### Review and safeguards

PR 2 and PR 3 touch retrieval or eval logic, so each gets a cold review.
PR 4 is a display PR and gets a visual review at 1280px and 390px.

Run the retrieval work offline at $0. Keep paid live runs out of these
PRs.

## Consequences

The work takes four PRs. The hashed baseline is deterministic and
reproducible in CI. The optional semantic arm is for ablation only.

Parallel worktrees may touch shared files. The PR that merges second
rebases on main first.

## Out of scope

- An openings corpus and a `search_docs` coach tool in v1.
- DuckDB `fts` and `vss` extensions, new dependencies and hosted vector
  stores.
- Paid runs.
- The coach agent loop, trace explorer and cascading router from the
  other tracks.
