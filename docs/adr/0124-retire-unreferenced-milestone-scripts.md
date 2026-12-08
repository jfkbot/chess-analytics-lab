# 0124. Retire unreferenced milestone scripts

- Status: accepted
- Date: 2026-12-07

## Context

The 2026-12-06 dead-weight review found 12 milestone scripts with no references
from tests, CI, docs, receipts, or frozen hash maps in the current tree. History
holds only a removed ruff per-file setting that named `scripts/build_m5_cases.py`. A 2026-12-07 offline probe checked which scripts could reproduce their
committed outputs.

- Byte-identical reproduction came from `scripts/check_m4_figures.py`
  (`reports/M4-reference-check.json`), `scripts/build_m5_cases.py` (53 M5 case
  and replay-plan outputs), `scripts/report_m7_checkpoint.py`
  (`reports/M7-checkpoint.json`), and `scripts/check_m7_checkpoint.py` (M7
  holdout v2 and v3 checkpoints). Commit `0b9ee5e` removed the last script's
  inputs under [ADR 0067](0067-keep-only-referenced-historical-reports.md).
  Those inputs remain in history.
- Reproduction from Git alone was blocked for `scripts/build_m7_clock_dev.py`
  and `scripts/m7_depth_feasibility.py`, which require the local data tree.
  `scripts/report_m6_live.py`, `scripts/report_m6_holdout.py`,
  `scripts/audit_m6_holdout.py`, and `scripts/report_m6_development.py` require
  gitignored `data/analyst_attempts/`. `scripts/report_m6_holdout.py` has also
  drifted from its committed outputs.
- The probe never ran the live-spend helpers `scripts/dev_m7_june.py` and
  `scripts/run_m7_repetitions.py`. The documented live runner is
  `python -m chess_analytics.analyst.experiment run`.

## Decision

Retire all 12 scripts in milestone pull requests, with one theme per PR, in
this order.

1. M4 and M5 in this PR.
2. M7 checkpoints.
3. M7 live-spend helpers.
4. M7 data scripts.
5. M6 scripts other than `scripts/report_m6_live.py`.
6. `scripts/report_m6_live.py` after retiring the M6 scripts that import it.

## Consequences

Committed reports and receipts stay as historical evidence. Recover any retired
script with `git show d966a5b:scripts/<name>.py`.

The retirement excludes files listed in `live_runner.FROZEN_FILES`,
`scripts/dev_m7_sol.py`, the opening-positions checkpoint scripts
(`scripts/build_opening_positions.py`, `scripts/summarize_opening_positions.py`,
and `scripts/check_opening_insights.py`), `scripts/build_m6_holdout.py`,
and `scripts/reference_m6_holdout.py`.
