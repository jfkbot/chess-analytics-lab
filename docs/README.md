# Documentation guide

**Live website:** [Documentation site](https://jfkbot.github.io/chess-analytics-lab/).

Start here if this is your first visit. Chess Analytics Lab is a local learning
and portfolio project combining a reliable data pipeline, opening/clock analytics,
an evaluated analyst, and a tool-calling coach agent. You can explore the pipeline,
dashboard, and analyst replay without credentials or real archive downloads. The
default demo uses authored synthetic games; historical live evaluations are
recorded separately. The [feature overview](FEATURES.md) maps capabilities and
build stages.

## Choose a path

### Live views & demos

| Your goal | Read / do next | What you will get |
|---|---|---|
| See the visitor overview | [Portfolio overview](../PORTFOLIO.md) and [portfolio.html](https://jfkbot.github.io/chess-analytics-lab/portfolio.html) | Data and analytics engineering surfaces, tools, and evaluation evidence |
| Run something immediately | [Offline demo](DEMO.md) | Install, build four unique fixture games, explore six dashboard views, replay checked answers |
| Explore the published cube | [Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) and [dashboard guide](HOSTED_DASHBOARD.md) | Filters, KPI deltas, opening drills, clock samples and scoped provenance; static page built from the committed cube and extract |
| Explore measured positions | [Transpositions](TRANSPOSITIONS.md) | [Interactive analytics](https://jfkbot.github.io/chess-analytics-lab/transpositions.html), route balance, coverage and public lenses |
| Analyze local game exports | [Local PGN guide](GAME_IMPORT.md) | Select Chess.com/Lichess files and a player per provider; inspect White-game recurrence and selected public-set coverage |
| Explore opening learning | [Transposition learning](TRANSPOSITION_LEARNING.md) | [Interactive HTML](https://jfkbot.github.io/chess-analytics-lab/opening-learning.html), illustrative walkthrough, learning rationale and evaluation design |
| See capabilities and build stages | [Feature overview](FEATURES.md) | Pillar map, live Pages links, and the major build-stage timeline |

### Data & analytics

| Your goal | Read / do next | What you will get |
|---|---|---|
| Understand the system | [Architecture](ARCHITECTURE.md) → [data dictionary](DATA_DICTIONARY.md) | Pipeline, code boundaries, table grain and provenance |
| Understand an analysis | [Metric contracts](METRICS.md) → [opening memo](M4-OPENINGS.md) / [clock memo](M4-CLOCK.md) | Denominators, cohort filters, missingness and limits |
| Operate or extend the pipeline | [Runbook](RUNBOOK.md) → [sources](DATA_SOURCES.md) | Bounded acquisition, recovery, optional dbt |

### AI evals, tools & operations

| Your goal | Read / do next | What you will get |
|---|---|---|
| Assess the AI evidence | [Evaluation guide](EVALUATION.md) → [evidence index](EVIDENCE_INDEX.md) | Fixture tests versus actual responses; frozen references and retained failures |
| Read the live analyst scores | [Live eval page](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) | Raw pass rate, intervals, hard fail, and per-case chart from the committed receipts |
| Compare live move quality | [December 31 results](MOVE_QUALITY_RESULTS.md) and [Pages report](https://jfkbot.github.io/chess-analytics-lab/move-quality.html) | Accuracy, engine lift, paired tests, failures and costs from the full 100-position run |
| Inspect coach traces | [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) | Span waterfall, status and kind filters, and expandable span details from committed traces or synthetic fixtures |
| Read the coach-agent plan | [ADR 0130](adr/0130-coach-agent-and-trace-explorer.md) | Multi-turn loop, six-tool backends, `coach_v2` trajectory evals, live runner, Trace Explorer |
| Call the checked tools from another client | [MCP guide](MCP.md) | Optional stdio server; per-call evidence; planner scores do not transfer. [Real August prefix](MCP_EXAMPLE.md) |
| Score a position locally | [Engine checks](ENGINE.md) | Configured local engine, opening continuations, and the offline move-quality holdout; not a new accuracy claim |
| Compare rules, Jev and Decisions | [Classifier comparison](CLASSIFIER_COMPARISON.md) | Shared-case scores, cost and conclusions readable directly on GitHub |
| Reproduce optional classifier exercises | [Jev routing](JEV_ROUTING_RUNBOOK.md), [paired answers](JEV_END_TO_END.md), [Decisions](DECISIONS_ROUTING_RUNBOOK.md) | Offline harness/replay commands and separate live spending gates |
| Continue development | [Contributing](../CONTRIBUTING.md) → [current status](STATUS.md) → [decision records](DECISIONS.md) | Completed phases, next gates and choices; new decisions are ADRs only |

## Repository map

| Location | Purpose |
|---|---|
| `src/chess_analytics/` | Foundation CLI, ingestion/warehouse, offline demo and optional classifier studies |
| `src/chess_analytics/marts/`, `dbt/` | Local marts and their validation/recovery path |
| `src/chess_analytics/corpus/`, `src/chess_analytics/dashboard/` | Analytical source/moves, parameterized metrics, Streamlit dashboard |
| `src/chess_analytics/analyst/` | Checked read-only tools, typed plans, provider adapter, evaluation harness, and optional stdio MCP server |
| `src/chess_analytics/coach/`, `coach_backends.py`, `coach_live_runner.py` | Offline coach facade, multi-turn loop, six-tool backends, v2 cases, trajectory scoring, and the manual live runner |
| `src/chess_analytics/trace.py` (`reports/coach/traces/` on live runs) | OpenTelemetry-shaped JSONL spans for the Trace Explorer; directory not present in this checkout |
| `evals/cases/coach_v2.json` | Frozen 12-case coach v2 set: trajectory, refusal, adversarial, and recovery |
| `docs/FEATURES.md` | Capability map and major feature timeline |
| `docs/MCP.md` | How to run the optional stdio MCP server from Claude Desktop or Cursor |
| `docs/MCP_EXAMPLE.md` | Recorded MCP calls on the real August prefix, with evidence IDs and local reproduction limits |
| `docs/ENGINE.md` | Local engine checks, opening continuations, and the offline move-quality holdout |
| `contracts/`, `config/`, `evals/` | Definitions, bounded source plans, frozen questions and reference manifests |
| `evals/baselines/analyst_gate_v1.json` | Committed offline analyst scorecard. CI fails when replay differs. Not an LLM-quality score |
| `evals/cases/analyst_live_v1.json` | Frozen 48 questions for a manual live analyst eval. The offline runner does not call a model |
| `tests/fixtures/`, `tests/` | Tracked synthetic inputs, independent expected values and offline regressions |
| `docs/adr/`, `docs/DECISIONS.md` | Numbered decision records and their index. New decisions go here; [status](STATUS.md) stays a short summary |
| `reports/` | Compact historical evidence and the original comparison report |
| `site/`, `scripts/build_docs_site.py` | Static website assets and generation from maintained guides |
| `work/`, `data/` | Ignored local outputs and bulk warehouses. `data/public/dashboard_extract.json` supplies the Pages dashboard's extract provenance |

Paths with `m2`–`m5` identify where components were introduced; `M0`–`M8` files
record development milestones. They are not instructions to rerun all milestones
or a requirement to read everything in order. Historical names and frozen hashes
are retained deliberately; use the functional guides above as the public entry
points.

## Current guides versus historical records

This guide, the root README, demo, architecture, runbook, metric definitions and
evaluation guide describe how to use the current checkout. The milestone notes,
original [project brief](PROJECT_SPEC.md), [pre-fix review](REPOSITORY_REVIEW.md),
[hardening handoff](PORTFOLIO_HANDOFF.md) and old candidate audits preserve what
was planned or true at their recorded dates. Their “not uploaded” or “pending”
statements describe those historical candidates. Consult [STATUS](STATUS.md)
for current publication and verification, rather than inferring it from an old
report. The evidence index identifies which files require ignored real data.

## Viewing reports and reproducing results

GitHub renders Markdown guides, but displays `.html` reports as source. Read
[the published comparison](https://jfkbot.github.io/chess-analytics-lab/comparison.html)
for an interactive guide, or the
[full rendered report](https://jfkbot.github.io/chess-analytics-lab/reports/decisions-routing-comparison.html)
for tables, confusion matrices and threshold plots. You can also open the tracked
report locally. See [the website runbook](SITE.md) for source mapping and publication.

The demo and fixture tests can be reproduced from tracked files after dependency
installation. Real metrics need the exact bounded archive bytes; full rescoring
of historic live experiments needs retained ignored responses. A JSON checkpoint
is evidence of a recorded experiment, not a way to regenerate provider outputs.
Live commands need personal configuration and a new explicit spending cap; old
approvals and provider credits do not authorize another run.

For typography, shared dashboard styling and image maintenance, see
[the visual style guide](DESIGN.md).
