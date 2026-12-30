# Reliable data. Inspectable analytics. Measured AI.

The project processes selected chess game records and shows which games count
toward each opening and clock statistic. A read-only AI analyst ties reported
results to the version of the data it used, and a coach uses chess tools to analyze
positions. DuckDB and Parquet store reproducible data snapshots. dbt transformations
and recovery checks help validate the data before publication.

Start with the [portfolio overview](https://jfkbot.github.io/chess-analytics-lab/portfolio.html).

The local six-view dashboard remains available. On this site you can inspect
recorded results, explore opening positions and move orders, try the interactive
examples, and follow the offline demo. The [feature overview](FEATURES.md) lists
what the project can do and when features were added.

## Evidence at a glance

- **Checked AI answers.** The OpenAI model `gpt-6-sol` scored 50/50 in each of three live runs on the same fixed test set based on December 1 games. All 150/150 audits of supporting evidence and data access passed. The score applies to those fixed questions. See the [December evaluation checkpoint](M7-DECEMBER.md).
- **Choosing how to handle questions.** The TypeSafe classifier Jev can flag a question for clarification or refusal before the analyst runs. In the paired test, adding this step left final-answer accuracy unchanged and increased cost. Jev remains optional. See the [AI analysis comparison](CLASSIFIER_COMPARISON.md) for the results and recorded failures.
- **Dashboard and transpositions.** The [dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) filters precomputed game statistics and shows opening details and clock samples. It identifies the sources of both the filterable statistics and the summary data. The [transpositions view](TRANSPOSITIONS.md) ranks measured opening positions.
- **Coach tests and traces.** Offline tests score the coach's steps against a fixed set of cases. [Trace Explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) shows individual steps from saved traces and uses synthetic examples when those traces are unavailable. A live coach evaluation has yet to be recorded here.

## Read further

| Question | Evidence and guide |
|---|---|
| What does the project cover? | [Portfolio overview](https://jfkbot.github.io/chess-analytics-lab/portfolio.html) and its [Markdown source](../PORTFOLIO.md) |
| How do I filter the published game statistics? | [Dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) |
| How does the pipeline work? | [Architecture](ARCHITECTURE.md) |
| How are metrics defined? | [Definitions and denominators](METRICS.md) |
| What do the models demonstrate? | [Measured comparison](CLASSIFIER_COMPARISON.md) |
| How did the models perform on a separate analyst benchmark? | [Live model evaluation](https://jfkbot.github.io/chess-analytics-lab/live-eval.html), built from recorded runs |
| How do I inspect the coach's steps? | [Trace Explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) |
| What can the lab do, and in which build stages? | [Feature overview](FEATURES.md) |
| How does the coach agent work? | [ADR 0130](adr/0130-coach-agent-and-trace-explorer.md), [ADR 0117](adr/0117-coach-agent-evals.md) |
| Which study boards occur in my games? | [Local PGN analysis](GAME_IMPORT.md), with explicit player selection and a bounded public reference |
| Which opening positions recur across move orders? | [Transposition analysis](TRANSPOSITIONS.md) and [learning design](TRANSPOSITION_LEARNING.md) |
| Can I reproduce a small example? | [Offline walkthrough](DEMO.md) |
| What is complete and what comes next? | [Current project status](STATUS.md) |

The [documentation guide](README.md) indexes operational runbooks, analytical
memos and historical evidence. The [repository](https://github.com/jfkbot/chess-analytics-lab)
contains the maintained code and contracts. Project author:
[jfkbot on GitHub](https://github.com/jfkbot).
