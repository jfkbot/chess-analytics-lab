# Features and timeline

This page maps what the checkout can do and when the major pieces landed.
Dates, ADR numbers, and pull requests come from Git history, [DECISIONS.md](DECISIONS.md),
[STATUS.md](STATUS.md), the milestone notes, and [SITE.md](SITE.md). Fixture, replay,
and live results stay distinct. No live coach receipt is recorded in this checkout.

Live site: [https://jfkbot.github.io/chess-analytics-lab/](https://jfkbot.github.io/chess-analytics-lab/).

## Capability map

### Data pipeline and dbt

Bounded Lichess or synthetic PGN ingestion writes source hashes, quarantine, and
immutable DuckDB/Parquet snapshots. Optional dbt marts and MetricFlow metrics sit
on those snapshots. The default demo needs no API key.

- Guides: [Architecture](ARCHITECTURE.md), [runbook](RUNBOOK.md), [metrics](METRICS.md), [dbt lineage](DBT_LINEAGE.md)
- Code: [`src/chess_analytics/ingest/`](../src/chess_analytics/ingest/), [`warehouse/`](../src/chess_analytics/warehouse/), [`marts/`](../src/chess_analytics/marts/), [`dbt/`](../dbt/)
- Decisions: [ADR 0003](adr/0003-first-vertical-slice.md), [ADR 0006](adr/0006-m2-dbt-and-mart-recovery.md), [ADR 0085](adr/0085-governed-semantic-layer-metricflow.md), [ADR 0086](adr/0086-dbt-engineering-depth.md)

### Analytical corpus and static dashboard

M3 published a bounded analytical prefix. M4 added the local six-view dashboard
and two memos. The public Pages dashboard reads the committed cube and extract;
it does not open a warehouse.

- Live: [Dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html), [Metrics and data](https://jfkbot.github.io/chess-analytics-lab/metrics.html), [Demo](https://jfkbot.github.io/chess-analytics-lab/demo.html)
- Guides: [M4 openings](M4-OPENINGS.md), [M4 clock](M4-CLOCK.md), [hosted dashboard](HOSTED_DASHBOARD.md), [SITE.md](SITE.md)
- Decisions: [ADR 0007](adr/0007-m3-partial-corpus-and-exploratory-analytics.md), [ADR 0008](adr/0008-m4-local-product-and-uncertainty.md), [ADR 0120](adr/0120-replace-hosted-streamlit-with-static-dashboard.md)

### Opening transpositions and local PGN analysis

Measured opening-position rankings, route balance, and public lenses are static
Pages views. Local Chess.com or Lichess PGN import runs in the browser with
explicit player selection.

- Live: [Transpositions](https://jfkbot.github.io/chess-analytics-lab/transpositions.html), [Opening learning](https://jfkbot.github.io/chess-analytics-lab/opening-learning.html), [Analyze games](https://jfkbot.github.io/chess-analytics-lab/import-games.html)
- Guides: [Transpositions](TRANSPOSITIONS.md), [learning design](TRANSPOSITION_LEARNING.md), [local PGN](GAME_IMPORT.md)
- Decisions: [ADR 0061](adr/0061-transposition-learning-in-the-existing-lab.md), [ADR 0069](adr/0069-measured-opening-position-explorer.md), [ADR 0071](adr/0071-local-pgn-imports.md)

### AI analyst and routing evals

The typed analyst runs allowlisted read-only tools and returns evidence IDs.
M5 is fixture replay. M6 and M7 record live holdout checkpoints. M8 Jev and
Decisions routing stay measured experiments with no production promotion.
Published live-eval receipts are on the Live eval page.

- Live: [Comparison](https://jfkbot.github.io/chess-analytics-lab/comparison.html), [Live eval](https://jfkbot.github.io/chess-analytics-lab/live-eval.html)
- Guides: [Evaluation](EVALUATION.md), [classifier comparison](CLASSIFIER_COMPARISON.md), [M6 release](M6-RELEASE.md), [M7 December](M7-DECEMBER.md), [M8](M8.md)
- Code: [`src/chess_analytics/analyst/`](../src/chess_analytics/analyst/)
- Decisions: [ADR 0009](adr/0009-m5-bounded-analyst-and-evaluation-instrument.md), [ADR 0019](adr/0019-accept-the-bounded-m6-typed-analyst-release.md), [ADR 0035](adr/0035-accept-december-sol-v12-after-three-complete-frozen-repetitions.md), [ADR 0044](adr/0044-m8-live-routing-results-and-no-production-promotion.md), [ADR 0051](adr/0051-optional-openai-decisions-classifier.md)

### Coach agent, v2 trajectory evals, and Trace Explorer

ADR 0117 added the offline coach facade on 2026-10-31. ADR 0130, merged
2026-12-20, adds a bounded multi-turn loop, six coach tools, frozen `coach_v2`
cases, trajectory scoring, a manual live runner, JSONL traces, and the static
Trace Explorer. The six tools are `query_metric`, `compare_openings`,
`analyze_clock_pressure`, `evaluate_position`, `compare_candidate_moves`, and
`predict_human_moves`. The `coach_v2` manifest records 12 cases: 6 trajectory,
3 refusal, 2 adversarial, and 1 recovery. Paid coach runs stay on the manual
`live-eval` workflow and need an explicit cap. This checkout records no live
coach receipt under `reports/coach/`.

- Live: [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html)
- Code: [`src/chess_analytics/coach/`](../src/chess_analytics/coach/), [`coach_backends.py`](../src/chess_analytics/coach_backends.py), [`coach_live_runner.py`](../src/chess_analytics/coach_live_runner.py), [`trace.py`](../src/chess_analytics/trace.py), [`evals/cases/coach_v2.json`](../evals/cases/coach_v2.json)
- Workflow: [`.github/workflows/coach-live-eval.yml`](../.github/workflows/coach-live-eval.yml)
- Decisions: [ADR 0117](adr/0117-coach-agent-evals.md), [ADR 0130](adr/0130-coach-agent-and-trace-explorer.md)

## Major feature timeline

```mermaid
timeline
    title Chess Analytics Lab
    2026-10-03 : M0 bootstrap
               : M1-M2 platform
               : M3-M4 corpus and dashboard
               : M5 offline analyst harness
    2026-10-04 : M6 measured release
               : M7 December checkpoint
    2026-10-05 : M8 Jev routing measured
    2026-10-07 : Decisions classifier
    2026-10-09 : Static documentation site
    2026-10-10 : Transpositions and local PGN
    2026-10-31 : Offline coach facade
    2026-11-01 : Portfolio page
    2026-11-23 : Static Pages dashboard
    2026-12-20 : ADR 0130 coach loop and Trace Explorer
```

| When | Milestone | Outcome | Record |
| --- | --- | --- | --- |
| 2026-10-03 | M0 bootstrap | Offline environment, fixtures, and repository scope | [ADR 0001](adr/0001-scope-and-repository.md), commit `6d33213` |
| 2026-10-03 | M1–M2 platform | Bounded ingestion, snapshots, dbt marts, and recovery | [ADR 0003](adr/0003-first-vertical-slice.md), [ADR 0006](adr/0006-m2-dbt-and-mart-recovery.md), [M2](M2.md) |
| 2026-10-03 | M3–M4 corpus and dashboard | Bounded analytical prefix, local six-view dashboard, two memos | [ADR 0007](adr/0007-m3-partial-corpus-and-exploratory-analytics.md), [ADR 0008](adr/0008-m4-local-product-and-uncertainty.md), [M3](M3.md), [M4–M5](M4-M5.md) |
| 2026-10-03 to 2026-10-04 | M5–M7 analyst and depth | Offline 50-case harness; M6 Luna release; M7 December Sol checkpoint | [ADR 0009](adr/0009-m5-bounded-analyst-and-evaluation-instrument.md), [ADR 0019](adr/0019-accept-the-bounded-m6-typed-analyst-release.md), [ADR 0035](adr/0035-accept-december-sol-v12-after-three-complete-frozen-repetitions.md), [M6 release](M6-RELEASE.md), [M7 December](M7-DECEMBER.md) |
| 2026-10-05 to 2026-10-07 | M8 Jev and Decisions routing | Measured routing and paired-answer studies; no production promotion | [ADR 0043](adr/0043-m8-routing-study-and-duckdb-isolation.md), [ADR 0044](adr/0044-m8-live-routing-results-and-no-production-promotion.md), [ADR 0051](adr/0051-optional-openai-decisions-classifier.md), [M8](M8.md) |
| 2026-10-09 to 2026-11-23 | Portfolio hardening and static Pages | Public docs site, transpositions, local PGN, portfolio page, accepted Pages dashboard | [ADR 0055](adr/0055-static-documentation-publication.md), [ADR 0069](adr/0069-measured-opening-position-explorer.md), [ADR 0071](adr/0071-local-pgn-imports.md), [ADR 0118](adr/0118-portfolio-page-presentation.md), [ADR 0120](adr/0120-replace-hosted-streamlit-with-static-dashboard.md), [#88](https://github.com/jfkbot/chess-analytics-lab/pull/88), [#103](https://github.com/jfkbot/chess-analytics-lab/pull/103) |
| 2026-12-20 | ADR 0130 coach agent and Trace Explorer | Multi-turn loop, six-tool backends, `coach_v2` trajectory evals, live runner, Trace Explorer | [ADR 0130](adr/0130-coach-agent-and-trace-explorer.md), [#141](https://github.com/jfkbot/chess-analytics-lab/pull/141), [#142](https://github.com/jfkbot/chess-analytics-lab/pull/142), [#145](https://github.com/jfkbot/chess-analytics-lab/pull/145), [#143](https://github.com/jfkbot/chess-analytics-lab/pull/143), [#148](https://github.com/jfkbot/chess-analytics-lab/pull/148), [#147](https://github.com/jfkbot/chess-analytics-lab/pull/147), [#146](https://github.com/jfkbot/chess-analytics-lab/pull/146) |

Wave merges on `main`: W1a `84ac0ae` coach loop, W1b `92dd44a` six-tool backend,
W1c `fd65130` JSONL trace emitter, W2c `d521379` `trace-explorer.html`, W2a
`48eb337` frozen v2 cases and trajectory scoring, W2b `a37d2e5` coach live-eval
runner and manual workflow. ADR 0130 itself merged as [#141](https://github.com/jfkbot/chess-analytics-lab/pull/141) at `9be090d`.

Current checkout summary: [STATUS.md](STATUS.md). Portfolio overview:
[PORTFOLIO.md](../PORTFOLIO.md).
