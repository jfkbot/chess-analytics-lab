# Reliable data. Inspectable analytics. Measured AI.

The project connects a bounded chess-game ingestion pipeline, opening and clock
analytics with explicit denominators, a read-only AI analyst whose answers carry
snapshot-bound evidence, and a tool-calling coach agent. Local DuckDB and Parquet
keep the system reproducible; dbt models and recovery checks demonstrate how
the data is validated before publication.

Start with the [portfolio overview](https://jfkbot.github.io/chess-analytics-lab/portfolio.html).

| Live surface | What it shows |
| --- | --- |
| [Portfolio overview](https://jfkbot.github.io/chess-analytics-lab/portfolio.html) | Maintained Markdown overview of the lab |
| [Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) | Cube filters, opening drills, clock samples, and scoped provenance |
| [Live eval](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) | Committed analyst receipts |
| [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) | Recorded coach spans from committed traces or synthetic fixtures |
| [Comparison](https://jfkbot.github.io/chess-analytics-lab/comparison.html) | Measured routing studies with no production promotion |

The local six-view dashboard remains available. The website also lets you inspect
recorded results, explore measured opening positions and move orders, try
illustrative controls, and follow the offline demo. The [feature overview](FEATURES.md)
maps capabilities and delivery stages.

## Evidence at a glance

- **M7 typed analyst.** Three live repetitions each scored 50/50 on the frozen December 1 holdout, and all 150/150 evidence/access audits passed. See the [live eval report](https://jfkbot.github.io/chess-analytics-lab/live-eval.html). This is a fixed-case result, not general model accuracy.
- **M8 routing.** Better routing did not establish better final answers: the retained paired experiment found equal correctness and a higher cost with the Jev gate. Details and retained failures are in the [classifier comparison](CLASSIFIER_COMPARISON.md).
- **Static dashboard and transpositions.** The [Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) filters the published cube with opening drills, clock samples, and separate cube/extract provenance. Measured opening-position rankings live on the transpositions view.
- **Coach agent and Trace Explorer.** The `coach_v2` trajectory harness scores frozen cases offline. Trace Explorer prefers committed traces and falls back to synthetic fixtures. This checkout records no live coach receipt. Inspect spans on the [trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html).

## Read further

| Question | Evidence and guide |
|---|---|
| What is the visitor overview? | [Portfolio overview](https://jfkbot.github.io/chess-analytics-lab/portfolio.html) and [PORTFOLIO.md](../PORTFOLIO.md) |
| How do I filter the published cube? | [Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) |
| How does the pipeline work? | [Architecture](ARCHITECTURE.md) |
| How are metrics defined? | [Definitions and denominators](METRICS.md) |
| What do the models demonstrate? | [Measured comparison](CLASSIFIER_COMPARISON.md) |
| How did the live analyst score? | [Live eval report](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) |
| How do I inspect coach traces? | [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) |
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
