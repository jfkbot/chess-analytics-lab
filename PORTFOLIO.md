# Chess Analytics Lab

Chess Analytics Lab turns chess game records into reproducible opening and clock-pressure analysis. Published dashboards use versioned data, and checked tools let AI agents cite the evidence behind their answers. Created by [John (jfkbot)](https://github.com/jfkbot).

## Live

- Dashboard: https://jfkbot.github.io/chess-analytics-lab/dashboard.html
- Analyst eval receipts: https://jfkbot.github.io/chess-analytics-lab/live-eval.html
- Trace Explorer: https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html

## Move-quality live eval

**Run: December 31, 2026** · six models · 100 frozen cases · with and without Stockfish · $8.35 total

**Top tier** · $4/$20 Batch for GPT-6.3-Astra · $2/$10 Batch for Claude Opus 5.6 and Gemini 4 Argon · $4/$20 Standard for Gemini 4 Argon

**Mid tier** · $1/$5 Batch for GPT-6.2-Sol and Claude Sonnet 5.6 · $1.5/$7.5 Batch for Gemini 4 Neon · $3/$15 Standard for Gemini 4 Neon

Prices are USD per million input/output tokens. Tiers match prices within each provider's lineup and include models below flagship level.

The grader uses Stockfish at depth 12 as its reference.

- On `unexposed_90`, the five highest-scoring models show no significant pairwise differences without the engine (smallest unadjusted McNemar p = 0.07). This scope includes the 10 fresh-pilot cases.
- Mid-tier Sol has the lowest cost per correct answer without the engine ($0.002324 across all cases).
- Most misses for top-tier Argon across both arms are answer-format errors or explicit refusals.

[Results and charts](https://jfkbot.github.io/chess-analytics-lab/move-quality.html#key-findings) · [Run and receipt on GitHub](https://github.com/jfkbot/chess-analytics-lab/blob/main/docs/MOVE_QUALITY_RESULTS.md#run-and-receipt)

## Architecture

```mermaid
%%{init: {'themeVariables': {'fontFamily': 'Inter, system-ui, -apple-system, sans-serif'}}}%%
flowchart LR
  src[Source PGN]
  ingest[Ingest]
  snap[DuckDB / Parquet snapshots]
  marts[dbt marts + MetricFlow]
  corpus[Analytical corpus]
  surfaces[Dashboards]
  agents[Analyst + coach tools]
  evals[Evaluation evidence]

  src --> ingest --> snap --> marts
  snap --> corpus
  marts --> surfaces
  marts --> agents
  corpus --> surfaces
  corpus --> agents
  agents --> evals
```

[Decisions log](docs/DECISIONS.md)

## Data engineering

Ingestion records source hashes, deduplicates games, and quarantines invalid records. The pipeline validates snapshots before publication, and recovery checks verify that a failed build leaves the current data available. Offline CI exercises recovery on small fixtures. See the [Architecture guide](docs/ARCHITECTURE.md).

## Metrics and dashboard

dbt and MetricFlow define shared metrics for opening outcomes and centipawn loss. The public dashboard uses a versioned extract with filters for dates, ratings and time controls. The clock-pressure view reports how many moves have source evaluations alongside its exploratory error rate. See [Metrics & data](docs/METRICS.md) for denominators and coverage.

## AI agents and evals

The analyst cites evidence from checked, read-only tools. Offline replay checks how it uses tools and cites evidence. Trace Explorer shows synthetic coach traces. The coach has no live receipt.

## Local demo

The [README quickstart](README.md#five-minute-offline-demo) runs the pipeline on synthetic games, opens the local Streamlit dashboard, and replays analyst answers without API keys. The demo checks an opening comparison and a clock-pressure metric against hand-checked values from the fixture.
