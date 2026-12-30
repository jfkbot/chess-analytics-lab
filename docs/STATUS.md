# Status — 2026-12-30

**Main `094d7f5` includes offline retrieval, analyst routing replay, and bounded
monthly Lichess Parquet loads. GitHub Pages publishes the dashboard and
evaluation reports. Project code is GPL-3.0-or-later.**
[Decisions](DECISIONS.md) · [Measured evidence and retained failures](EVIDENCE_INDEX.md)

## Checkout structure

`marts`, `corpus`, `dashboard`, and `analyst` live under `src/chess_analytics/`.
Plan recovery, pricing, and frozen preflight sit beside the Responses adapter.
`chesslab m7 --campaign` replaced the month and holdout builders named in
historical preflight JSON.

Required CI checks are `offline` and `portfolio`. The `offline-core` split and
13 dbt-marked tests follow ADRs 0100, 0112, and 0113.
[ADR 0122](adr/0122-ci-hardening-and-dbt-test-distribution.md) records timeouts,
uncancelled main runs, and the rejected dbt scheduling trial (60s median vs 65s baseline).

The [Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html)
replaced the deleted Community Cloud app. Local six-view Streamlit remains.
The 2026-11-23 previews at 1280px and 390px are from `7f25296`.
[Acceptance and rollback](SITE.md#dashboard-acceptance-before-pr-3) ·
[ADR 0120](adr/0120-replace-hosted-streamlit-with-static-dashboard.md) ·
[Scoped hashes](adr/0121-scoped-implementation-hash.md)

The full opening rankings are materialized separately from the
[checked publication record](../reports/opening-positions-checkpoint.json).

## Phase tracker

- **Pipeline and analytics.** M0–M7 are accepted locally, from bootstrap through
  dbt recovery, the analytical corpus, dashboard, and analyst evaluation. The
  publication checks ran locally and from a [fresh export](FINAL_RELEASE_REVIEW.md).
  Dagster and Prefect are [retired](adr/0119-deduplicate-workflows-and-prune-stale-extras.md).
  The [semantic layer](adr/0115-metrics-layer.md) and
  [mistake classifier](adr/0116-mistake-classifier.md) have first slices merged.
- **Analyst and coach.** Synthetic fixtures and deterministic plan replay check the
  harness. The [M6 release](M6-RELEASE.md) and [December analyst checkpoint](M7-DECEMBER.md)
  retain failed live attempts. December scored 50/50 per repetition across three
  live runs on its frozen holdout, with 150/150 evidence and access audits.
  The earlier sandbox attempt stopped before scoring and remains in the
  cumulative cost ledger. The [coach loop](adr/0130-coach-agent-and-trace-explorer.md)
  and [Trace Explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html)
  are available with synthetic traces. No live coach run is recorded.
- **Retrieval.** [ADR 0131](adr/0131-duckdb-hybrid-retrieval-evals.md) uses built-in DuckDB
  SQL for BM25, hashed vectors, and rank fusion. The [published benchmark](https://jfkbot.github.io/chess-analytics-lab/retrieval.html)
  uses [50 frozen queries](../evals/retrieval/qrels_v1.json), 30 development and 20 test.
  At `094d7f5`, BM25 led hybrid on test Recall@10 (0.983 vs 0.933) and NDCG@10
  (0.831 vs 0.764). The offline ablation check passed.
- **Routing.** The [route](../reports/M8-routing-checkpoint.json), [paired answer](../reports/M8-e2e-paired-rescore.json),
  and [optional classifier](../reports/decisions-checkpoint.json) experiments remain
  outside production. Both arms of the paired live study missed `e2e_v01` and scored
  31/32 after offline rescoring. Direct hosted routing cost less in that run.
  The [cascade comparison](https://jfkbot.github.io/chess-analytics-lab/comparison.html)
  combines synthetic local plans with retained hosted outcomes. At threshold 0,
  replay scores 30/32 and escalates 10/32. [ADR 0132](adr/0132-local-frontier-cascading-router.md)
  also defines the optional local Ollama runner.
- **Monthly Parquet.** [ADR 0133](adr/0133-lichess-parquet-source.md) pins
  `Lichess/standard-chess-games`. The [loader](../src/chess_analytics/hf_parquet/)
  supports local shards and opt-in anonymous HTTPS with a configurable download
  cap and a 5 GB default disk budget. Immutable game and player-game extracts
  record shard hashes, counts, and month completeness. They skip movetext and
  legal-move replay and stay separate from dbt. The December 29 spike matched
  121,332 January 2013 game IDs with zero mismatches on compared PGN fields.
  September validation includes an
  [ordered 2,000-row metadata fixture](../tests/fixtures/hf_parquet/provenance.json).

## Current dataset versions

- Tiny fixture `f2541bd7776d980764465e4b`, draw rate 0.2, source SHA-256
  `130df65e85d18e78bbafd89daf6696c2596e03abf939adf47f2dcbdc4d33e75b`. Prior tiny snapshot
  `0fdc4ce15185898c10b4f155` and M2 marts `3b34836ba025a78a54e96c46` (foundation)
  and `52810ff8c95a2c7f9b0acacd` (tiny) remain in historical reports.
- January 2013 full foundation `b57f51ff70cc3c1637e641c7`. Source hash, bytes,
  dates, and 218 missing ratings are in the [manifest](../reports/foundation-manifest.json).
  The M1 contract version is 1.0.0, from commit `a617582b7df05193485d07721c6f21cccda72df0`.
- August prefix source `6cf51473f8da6ae6b12ea5c2`; analytical snapshot
  `84a38a404815ed2729917d76` underlies the M4 figures and
  [M5 cases](../evals/cases/m5_manifest.json). Full payloads stay local.

## Limits

[Live calls](adr/0089-llm-quality-evaluation.md) require personal configuration,
recorded personal-account acknowledgement, and an explicit run cap. The manual
`live-eval` environment reads only the selected provider's key.
[Doppler setup](adr/0114-doppler-secrets-source-of-truth.md) ·
[Live analyst model ID](adr/0091-manual-live-eval-workflow.md)

PGN publication uses one local writer. Recent ordered prefixes cover first-day
windows. Opening labels come from the source. Sparse clock and evaluation
annotations limit the exploratory 200-centipawn proxy. M4 intervals resample focal
players within the observed prefix. Free-form SQL stays disabled and inspected
holdouts remain retired. Stockfish enrichment, OpenRouter, restricted SQL, and
the personalized recommender remain follow-ups.

Do not append measurement logs here.
