# Chess Analytics Lab

Chess Analytics Lab is a reproducible Lichess data platform. It validates game
records, publishes immutable DuckDB and Parquet snapshots, and defines analytical
metrics in dbt and MetricFlow. Its [opening-study index](reports/opening-corpus.json)
contains **1,042,346 completed games** of at least 20 plies, with both players
rated 1000 or higher and marked bots excluded. It combines 240,086 games from
the curated November 2025 Elite month and 802,260 from nine ordered first-day
archive prefixes from December 2025 through August 2026.
[Data sources and coverage](docs/DATA_SOURCES.md#opening-training-corpus--october-9-2026)

- **Opening transpositions.** In the Elite cohort, 50,653 distinct move orders
  without repeated positions led to 27,264 distinct positions after Black's
  fourth move. [Transposition analysis](docs/TRANSPOSITIONS.md) ·
  [Measured counts](reports/opening-positions-dashboard.json)
- **Clock pressure.** In a sample of zero-increment games from August 1, 2026,
  source evaluations showed a deterioration of at least 200 centipawns on 19.3%
  of evaluable moves that began with under 10 seconds. With only 5.7% evaluation
  coverage in that band, the result is exploratory. [Clock analysis](docs/M4-CLOCK.md)
- **Analyst evaluation.** The analyst scored 50/50 in each of three live runs
  on the same frozen holdout drawn from the December 1, 2025 archive prefix.
  All 150 evidence and access audits passed. The three runs cost about $0.18
  in metered API usage. [December checkpoint](docs/M7-DECEMBER.md)

[Open the live site](https://jfkbot.github.io/chess-analytics-lab/)

![Published chess dashboard with date, time-control and rating filters above game, result and clock summary cards](docs/images/dashboard.png)

*The GitHub Pages dashboard shows published rated-public game aggregates and a separate clock sample.*

## Start here

1. [Build a dbt mart locally](docs/M2.md#build-and-inspect) and inspect the validation and publication steps.
2. [Read the recovery tests](tests/test_m2.py) to see how failed builds preserve the current mart and how backfills and rollback are checked.
3. [Read the key design decisions](docs/DECISIONS.md#key-design-decisions) behind snapshots, metrics, testing, and deployment.
4. [Read the engineering case study](docs/CASE-STUDY.md) to see how the dashboards and AI analyst produce checkable answers.

## Live Demo & Surfaces

| Surface | What you can explore |
| --- | --- |
| [Portfolio](https://jfkbot.github.io/chess-analytics-lab/portfolio.html) | Project overview, live move-quality results, and architecture |
| [Dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) | Filter game results, drill into opening lines and positions, and inspect clock samples |
| [Live eval](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) | Recorded model runs on a separate 48-case suite built on synthetic games |
| [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) | Step-by-step coach tool calls and timings from synthetic traces |
| [Comparison](https://jfkbot.github.io/chess-analytics-lab/comparison.html) | Recorded routing comparisons and an offline replay of local-to-hosted routing |

## Architecture

```mermaid
%%{init: {'themeVariables': {'fontFamily': 'Inter, system-ui, -apple-system, sans-serif'}}}%%
flowchart LR
  src[Lichess archive / synthetic PGN]
  ingest[ingest: caps, parse, dedup, quarantine]
  snap[warehouse: immutable DuckDB / Parquet]
  marts[dbt marts + MetricFlow]
  corpus[corpus: sampled moves, openings, clock]
  surfaces[Streamlit / Pages extract]
  agents[analyst + coach tools]
  evals[offline gate + live-eval receipts]

  src --> ingest --> snap --> marts
  snap --> corpus
  marts --> surfaces
  marts --> agents
  corpus --> surfaces
  corpus --> agents
  agents --> evals
```

Streamlit uses matching mart views for opening shares, raw scores and clock
pressure, with the analytical snapshot as fallback. Pages reads a fixed August
draw rate from a public MetricFlow receipt. Its filtered KPIs and charts use
the public cube. The site build runs offline.

## Engineering Highlights & Measured Results

- **Data pipeline.** Caps input, parses PGN game records, deduplicates games,
  quarantines invalid records, and publishes immutable DuckDB and Parquet snapshots.
- **Analytics and BI.** dbt marts and a MetricFlow semantic layer define metrics.
  The static Pages dashboard serves browser filters and opening drill-downs from
  a committed data cube. The local pipeline and static site have $0 in
  recurring infrastructure costs.
- **AI analyst.** Answers cite evidence IDs from checked, read-only tools.
- **Coach agent.** A bounded multi-turn loop uses six checked tools. A fixed
  test suite checks tool-call sequences and when the coach should decline.
  [ADR 0130](docs/adr/0130-coach-agent-and-trace-explorer.md)

The lab analyzes recorded games and positions for post-game study.
[Evaluation methodology](docs/EVALUATION.md) ·
[Data sources and coverage](docs/DATA_SOURCES.md) · [Metric definitions](docs/METRICS.md)

## Five-minute offline demo

Use Git and uv on macOS or Ubuntu. uv can install the pinned Python 3.12
interpreter during setup. On Windows, run the demo in a Linux environment for
Unix file-lock support. [Install uv](https://docs.astral.sh/uv/)

```sh
git clone https://github.com/jfkbot/chess-analytics-lab.git
cd chess-analytics-lab
uv sync --locked --no-editable --extra dashboard
uv run --locked --offline --no-editable --extra dashboard chesslab demo --scope all
CHESSLAB_PROJECT="$PWD/work/portfolio-demo/project" \
  uv run --locked --offline --no-editable --extra dashboard \
  streamlit run src/chess_analytics/dashboard/dashboard.py
```

Setup may download dependencies. The demo uses synthetic games to run the
pipeline, open a local Streamlit dashboard, and replay prewritten analyst plans
without API keys or real-data downloads. `chesslab demo --scope all` skips the
optional dbt transform. The [demo walkthrough](docs/DEMO.md) explains how to
run dbt separately.

## Explore the Repo

| Area | Guides and evidence |
| --- | --- |
| System design and code | [Architecture](docs/ARCHITECTURE.md) · [Repository map](docs/README.md#repository-map) · [Decision records](docs/DECISIONS.md) |
| Project overview | [Portfolio](PORTFOLIO.md) · [Features and timeline](docs/FEATURES.md) · [Current status](docs/STATUS.md) |
| Dashboard and deployment | [Pages dashboard guide](docs/HOSTED_DASHBOARD.md) · [Site runbook](docs/SITE.md) |
| Analysis examples | [Opening memo](docs/M4-OPENINGS.md) · [Clock memo](docs/M4-CLOCK.md) · [Transpositions](docs/TRANSPOSITIONS.md) · [Opening lesson design](docs/TRANSPOSITION_LEARNING.md) |
| Evaluation records | [Evidence index, including failed runs](docs/EVIDENCE_INDEX.md) · [December analyst checkpoint](docs/M7-DECEMBER.md) · [Classifier comparison](docs/CLASSIFIER_COMPARISON.md) |
| Routing experiments | [Typed routing study](docs/JEV_ROUTING_RUNBOOK.md) · [Paired final-answer study](docs/JEV_END_TO_END.md) · [Classifier runbook](docs/DECISIONS_ROUTING_RUNBOOK.md) |
| Optional tools | [MCP server](docs/MCP.md) · [Maia move probabilities](docs/MAIA.md) · [Local PGN import](docs/GAME_IMPORT.md) |
| Setup and operations | [Local runbook](docs/RUNBOOK.md) |

## Development checks

```sh
uv sync --locked --no-editable --extra dbt --extra dashboard
uv run --no-sync pytest -q
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync basedpyright
```

Install the Git hooks with pre-commit through uv.

```sh
uvx pre-commit install
```

After editing `src/`, rerun the sync command with
`--reinstall-package chess-analytics-lab`.

Game data from the [Lichess open database](https://database.lichess.org/) is CC0.
Project code is [GPL-3.0-or-later](LICENSE), copyright (C) 2026 Chess Analytics Lab
contributors. See [third-party notices](THIRD_PARTY_NOTICES.md) for dependency licenses.
