# Reliable data. Inspectable analytics. Measured AI.

The project connects a bounded chess-game ingestion pipeline, opening and clock
analytics with explicit denominators, a read-only AI analyst whose answers carry
snapshot-bound evidence, and a tool-calling coach agent. Local DuckDB and Parquet
keep the system reproducible; dbt models and recovery checks demonstrate how
the data is validated before publication.

The [Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) filters the
published cube with opening drills, clock samples and separate cube/extract
provenance. The local six-view dashboard remains available.
The [live eval](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) page
shows committed analyst receipts. The [trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html)
shows recorded coach spans from committed traces or synthetic fixtures.
The website also lets you inspect recorded results,
explore measured opening positions and move orders, try illustrative controls,
and follow the offline demo. The [feature overview](FEATURES.md) maps capabilities
and the dated milestone timeline.

## What the comparison teaches

Jev is TypeSafe AI's typed decision model. OpenAI Decisions is the optional
classifier studied alongside it. Both select task routes; neither replaces
the checked calculations that produce a chess metric.

Better routing did not establish better final answers. The retained paired
experiment found equal correctness and a higher cost with the Jev gate.
The later Decisions final-answer comparison uses saved-answer replay rather
than a new live pairing. These are small, dated experiments, with failures
and limitations retained alongside their results.

## Read further

| Question | Evidence and guide |
|---|---|
| How does the pipeline work? | [Architecture](ARCHITECTURE.md) |
| How are metrics defined? | [Definitions and denominators](METRICS.md) |
| What do the models demonstrate? | [Measured comparison](CLASSIFIER_COMPARISON.md) |
| How did the live analyst score? | [Live eval report](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) |
| How do I inspect coach traces? | [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) |
| What can the lab do, and when did it land? | [Feature overview](FEATURES.md) |
| How does the coach agent work? | [ADR 0130](adr/0130-coach-agent-and-trace-explorer.md), [ADR 0117](adr/0117-coach-agent-evals.md) |
| Which study boards occur in my games? | [Local PGN analysis](GAME_IMPORT.md), with explicit player selection and a bounded public reference |
| Which opening positions recur across move orders? | [Transposition analysis](TRANSPOSITIONS.md) and [learning design](TRANSPOSITION_LEARNING.md) |
| Can I reproduce a small example? | [Offline walkthrough](DEMO.md) |
| What is complete and what comes next? | [Current project status](STATUS.md) |

The [documentation guide](README.md) indexes operational runbooks, analytical
memos and historical evidence. The [repository](https://github.com/jfkbot/chess-analytics-lab)
contains the maintained code and contracts. Project author:
[jfkbot on GitHub](https://github.com/jfkbot).
