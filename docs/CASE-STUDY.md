# Building Chess Analytics Lab

Does Black score better with the Sicilian Defense or the French Defense?
How often do players make costly moves when time runs low?

The [opening comparison](M4-OPENINGS.md) counts games from Black's perspective
within a rating band at a fixed time control. The [clock study](M4-CLOCK.md)
counts moves. A move can have a clock reading and still lack the engine
evaluations needed to judge it. Counting every such move as a success would
make players look more accurate wherever annotations are sparse.

Whether a percentage appears on a dashboard or in an AI answer, checking
it requires the same evidence. Which source games did it use? What qualified
for the denominator? Which calculation produced the result?

## Constraints

- The pipeline runs locally with a [recurring infrastructure target of $0](../README.md#engineering-highlights--measured-results).
  After installation, the [offline demo](DEMO.md) uses synthetic games and
  saved analyst plans. It needs no API keys, archive downloads or dbt build.
- [Download limits](../src/chess_analytics/corpus/source.py) bound the bytes
  fetched and the complete games extracted. An archive prefix is the start
  of the file in source order. Its observed dates limit what it can describe.
- [Live model calls](adr/0089-llm-quality-evaluation.md) stay off by default.
  They require personal configuration and an explicit spending cap per run.
  The manual workflow also requires recorded personal-account acknowledgement.
- [Holdout questions and references](EVALUATION.md) are frozen before scoring.
  Once inspected for tuning, a set can support development and regression
  tests, but a fresh performance claim needs a new holdout.

## From game records to answers

```mermaid
flowchart TD
    P["Lichess or synthetic PGN"] --> I["Cap input, parse, deduplicate and quarantine"]
    I --> S["DuckDB and Parquet source snapshot"]
    S --> A["Analytical snapshot with sampled moves"]
    S --> M["dbt mart on a copy"]
    A -->|Sampled moves| M
    M --> F["MetricFlow semantic layer"]
    M -->|Matching views| L["Local Streamlit"]
    A -->|Adjustment and fallback| L
    A --> T["Read-only analyst tools"]
    F -->|Matching metrics| T
    T --> E["Analyst answers and evidence"]
    E --> R["Scored records of replay and live runs"]
    F --> X["Public extract with fixed August draw rate"]
    X --> B["Offline site build"]
    C["Public Parquet cube"] --> B
    B --> G["GitHub Pages"]
```

### Publish only what can be reconciled

The [parser](../src/chess_analytics/ingest/pgn.py) replays the main line of
each Portable Game Notation (PGN) record to check move legality and verifies
that the final result matches the header. The [ingestion pipeline](../src/chess_analytics/ingest/pipeline.py)
quarantines malformed games with their original text, source position and
reason. It counts deliberate exclusions such as unrated games separately.
For a repeated provider and game ID, an identical fingerprint counts as a
duplicate. A conflicting fingerprint stops publication of the batch.

The [snapshot builder](../src/chess_analytics/warehouse/snapshots.py) checks
record counts, unique keys, both colors and agreement between player scores
and game results before making an immutable snapshot current. Its manifest
ties the published files to the source hash. The [analytical build](../src/chess_analytics/corpus/publish.py)
adds moves from games [selected by game ID](../src/chess_analytics/corpus/moves.py)
independently of whether the moves have clocks or evaluations.

### Where the dashboards get their numbers

The [mart builder](../src/chess_analytics/marts/pipeline.py) runs dbt on a copy
of the source database, adding the matching sampled moves for analytical builds.
It checks the transformed counts before publishing the tables and views.
[MetricFlow](../dbt/models/marts/_semantic.yml) compiles named metrics into SQL.
For example, the [opening share query](../src/chess_analytics/analyst/semantic.py)
counts the requested family separately from the total for all known openings.
Filtering both counts to the same family would make every share look identical.

The [dbt dependency declarations](../dbt/models/exposures.yml) distinguish
the [inputs to each dashboard](adr/0135-dashboard-mart-inputs.md).

- **Local Streamlit** reads opening shares from `games`, raw opening scores
  from `player_games` and clock pressure from `move_evals` when the published
  mart matches the analytical snapshot. The app [falls back to that snapshot](../src/chess_analytics/dashboard/dashboard.py)
  if the mart is missing, mismatched or cannot be validated, or if a view
  query fails. For marts without sampled moves, clocks always come from the snapshot.
  Coverage comes from manifests and rating adjustments use snapshot rows.
  An invalid analytical snapshot stops the app.
- **GitHub Pages** shows a fixed August prefix draw rate from a saved
  MetricFlow result in the public extract. The [offline exporter](../src/chess_analytics/dashboard_export.py)
  verifies the query origin and stops the build if the counts disagree with
  the corresponding row in the public cube, a file of precomputed data.
  Filtered cards and charts use the cube. They cover a different set of
  rated public games after small groups are removed, plus a separate August
  clock sample. Neither the build nor the browser opens the analytical warehouse.

### Route questions and check the answers

The model routes a question by proposing a plan. It can request clarification,
decline an unsupported claim or select typed, read-only tools and filters.
Local code computes the numbers. Each evidence ID binds a dataset, tool,
arguments and result. The [executor](../src/chess_analytics/analyst/core.py)
rejects an answer without evidence.

For draw rate, opening usage and opening score, the [metric tools](../src/chess_analytics/analyst/semantic.py)
use MetricFlow when the source, models and semantic manifest match. If validation
or the query fails, they use reviewed SQL on the analytical snapshot.
Clock questions use the snapshot directly.

The [evaluator](EVALUATION.md) checks the selected tools, results and evidence
against frozen expectations. Offline replay executes saved plans. Live runs
measure model decisions and preserve responses, failures and costs.

## Alternatives and trade-offs

- [Free-form SQL](adr/0009-m5-bounded-analyst-and-evaluation-instrument.md)
  would support more questions. Read-only database access alone cannot
  isolate file and network operations, so the analyst exposes named tools.
- [Transforming the source in place](adr/0006-m2-dbt-and-mart-recovery.md)
  would save disk space. A separate mart keeps the source queryable and
  leaves the previous mart current if a build fails.
- [Hosted Streamlit](adr/0120-replace-hosted-streamlit-with-static-dashboard.md)
  required separate dependency pins and reload workarounds. Static Pages
  removed that maintenance. Filters are limited to published dimensions.
- [Dagster and Prefect](ORCHESTRATION.md) produced matching fixture results.
  The project [retired the adapters](adr/0119-deduplicate-workflows-and-prune-stale-extras.md)
  because unused dependencies still required updates. The Python command
  runs the stage, publish and verify steps directly.

## What the measurements show

**Draw rate.** The [tiny test fixture](../tests/fixtures/expected.json) starts
with 26 records. After 2 exclusions and 2 quarantines, 22 games remain.
Excluding a marked bot game and an unknown result leaves **4 draws in 20
eligible games**. The [fixed August reference on Pages](adr/0135-dashboard-mart-inputs.md#offline-evidence)
records **3,669 draws in 99,117 eligible games**.

**Opening study.** Of [1,295,879 unique accepted games](../reports/opening-corpus.json),
**1,042,346** qualified for the opening index. They had completed results,
no marked bots, at least 20 plies (individual turns) and both players rated
at least 1,000. The [index](DATA_SOURCES.md#opening-training-corpus--october-9-2026)
excludes the historical archive used to test ingestion. It keeps the curated
Elite group of 240,086 games separate from 802,260 public games drawn from
first-day archive prefixes.

**Clock pressure.** In the [August 1, 2026 sample](M4-CLOCK.md) of games without a
time increment, the player's previous clock reading put 20,978 eligible
moves under 10 seconds. Only 1,191 had comparable evaluations before and
after the move (**5.7% coverage**). Of those, 230 lost at least 200
centipawns from the mover's perspective (**19.3%**). Sparse annotations and
differences in game phase and player strength limit any causal interpretation.

**Homepage AI analysis.** The OpenAI Decisions classifier chose the correct
route for **39/40** questions in the [historical routing test](../reports/decisions-historical-test.json).
The homepage draws its [final answer counts](../reports/decisions-checkpoint.json)
from the direct analyst baseline of a separate paired experiment. The analyst
answered **23/24** answerable questions correctly. On **8/8** questions it
should decline, it correctly asked for clarification or marked the request
unsupported.

**December holdout.** On questions about games from December 1, 2025,
the [live analyst](M7-DECEMBER.md) scored **50/50 in each of three
runs** on the same frozen set. All **150/150** evidence and access audits
passed. The completed runs cost **$0.177895900** in gross metered usage.
This measures repeatability on those questions. The [separate live evaluation](EVALUATION.md#live-analyst-quality-plan)
uses 48 questions about synthetic games.

## What failed

An [early live test](M6-RELEASE.md) missed answerable questions about clock
coverage. The analyst declined without calling a tool. The [next tests](M7.md)
distinguished counting available evaluations from attributing mistakes to
time pressure.

The [initial December attempt](M7-DECEMBER.md#observed-result--gate-met) stopped when
DNS resolution failed. With no usage report, the ledger kept the full
reservation as unknown cost.

The [paired experiment behind the homepage answers](JEV_END_TO_END.md)
compared the analyst alone with a version that first asked a classifier
whether to clarify or decline. The scorer rejected a correct clock result
because a coverage check came after it. The original **30/32** scores remain
recorded. Checking all validated evidence raised both scores to **31/32**
offline, without another model call. Both versions still declined a question
about observed dates. The classifier raised gross cost from **$0.00242630**
to **$0.002503882** for the same accuracy, so it [stayed experimental](adr/0045-m8-paired-final-answer-study.md).

A [continuous integration trial](adr/0122-ci-hardening-and-dbt-test-distribution.md)
grouped dbt tests by module to reuse setup. Median runtime fell from 65s to
60s, short of the required 10s improvement. The change was dropped.

## Where to go next

- [Architecture and data boundaries](ARCHITECTURE.md) and [key design decisions](DECISIONS.md#key-design-decisions)
- [Recovery tests for failed publication, retry, backfill and rollback](../tests/test_m2.py)
- [Evaluation methods](EVALUATION.md) and [recorded runs and failures](EVIDENCE_INDEX.md)
