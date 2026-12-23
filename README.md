# Chess Analytics Lab

Chess Analytics Lab is a reproducible Lichess data platform built with DuckDB,
dbt, and MetricFlow. CI builds a static BI dashboard for GitHub Pages, and an
evidence-bound AI analyst and bounded multi-turn coach agent use checked tools
to answer questions about the data. The local pipeline and static site have
**$0 in recurring infrastructure costs**.

## Live Demo & Surfaces

| Surface | What you can explore |
| --- | --- |
| [Portfolio](https://jfkbot.github.io/chess-analytics-lab/portfolio.html) | Project overview, architecture, and build timeline |
| [Dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) | Filter game results, drill into opening lines and positions, and inspect clock samples |
| [Live eval](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) | Published analyst scorecards and per-case results from recorded live runs |
| [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) | Step-by-step coach tool calls and timings from synthetic traces |
| [Comparison](https://jfkbot.github.io/chess-analytics-lab/comparison.html) | Question-level routing results and costs for rules, Jev, and OpenAI Decisions |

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

## Engineering Highlights & Measured Results

- **Data pipeline.** Caps input, parses PGN game records, deduplicates games,
  quarantines invalid records, and publishes immutable DuckDB and Parquet snapshots.
- **Analytics and BI.** dbt marts and a MetricFlow semantic layer define metrics.
  The static Pages dashboard serves browser filters and opening drill-downs from
  a committed data cube and extract.
- **AI analyst.** Answers cite evidence IDs from checked, read-only tools. The
  analyst scored **50/50 in each of three live runs** on the same frozen 50-case
  December holdout. All **150/150 evidence and access audits** passed. The three
  runs cost about **$0.18 total** in metered API usage.
- **Coach agent.** A bounded multi-turn loop uses six checked tools. Frozen
  `coach_v2` cases test tool-call sequences and boundary behavior.
  [ADR 0130](docs/adr/0130-coach-agent-and-trace-explorer.md)

The analyst score applies only to the fixed holdout, and the archive prefixes for
the clock analysis and analyst holdout each cover one day. The lab analyzes
recorded games and positions for post-game study. [Evaluation methodology](docs/EVALUATION.md) ·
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
pipeline, open a local Streamlit dashboard, and replay recorded analyst plans
without API keys or real-data downloads. [Demo walkthrough](docs/DEMO.md)

## Explore the Repo

| Area | Guides and evidence |
| --- | --- |
| System design and code | [Architecture](docs/ARCHITECTURE.md) · [Repository map](docs/README.md#repository-map) · [Decision records](docs/DECISIONS.md) |
| Project overview | [Portfolio](PORTFOLIO.md) · [Features and timeline](docs/FEATURES.md) · [Current status](docs/STATUS.md) |
| Dashboard and deployment | [Pages dashboard guide](docs/HOSTED_DASHBOARD.md) · [Site runbook](docs/SITE.md) |
| Analysis examples | [Opening memo](docs/M4-OPENINGS.md) · [Clock memo](docs/M4-CLOCK.md) · [Transpositions](docs/TRANSPOSITIONS.md) · [Opening lesson design](docs/TRANSPOSITION_LEARNING.md) |
| Evaluation records | [Evidence index, including failed runs](docs/EVIDENCE_INDEX.md) · [December analyst checkpoint](docs/M7-DECEMBER.md) · [Classifier comparison](docs/CLASSIFIER_COMPARISON.md) |
| Routing experiments | [Jev routing](docs/JEV_ROUTING_RUNBOOK.md) · [Paired final-answer lab](docs/JEV_END_TO_END.md) · [Decisions routing](docs/DECISIONS_ROUTING_RUNBOOK.md) |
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

Install the Git hooks after syncing dependencies.

```sh
pre-commit install
```

After editing `src/`, rerun the sync command with
`--reinstall-package chess-analytics-lab`.

Game data from the [Lichess open database](https://database.lichess.org/) is CC0.
Project code is [GPL-3.0-or-later](LICENSE), copyright (C) 2026 Chess Analytics Lab
contributors. See [third-party notices](THIRD_PARTY_NOTICES.md) for dependency licenses.
