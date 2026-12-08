# 0125. Record unverified reproducibility for retired M7 data scripts

- Status: accepted
- Date: 2026-12-07

## Context

[ADR 0124](0124-retire-unreferenced-milestone-scripts.md) plans the retirement of 12
unreferenced milestone scripts. Its step 4 covers the M7 data scripts
`scripts/build_m7_clock_dev.py` (145 lines) and `scripts/m7_depth_feasibility.py`
(66 lines), which this pull request retires.

ADR 0124 records that reproduction from Git alone was blocked for both scripts
because they require the local data tree. The 2026-12-07 offline probe found:

- `scripts/build_m7_clock_dev.py` writes `evals/cases/m7_clock_dev.json` and
  `reports/M7-clock-dev-offline.json`. Its oracle step reads the ignored local
  snapshot (`data/analytical-moves-current.json` and
  `data/analytical/published/<id>/warehouse.duckdb`). With the oracle and scorer
  stubbed, the 12 cases matched the committed case file, but the recorded
  `oracle_passed` value could not be re-verified.
- `scripts/m7_depth_feasibility.py` writes `reports/M7-depth-feasibility.json`.
  It reads the ignored local data tree under `data/analytical/` and
  `data/published/`. Six measured fields match values in the committed M3
  manifests, but the three disk-size fields depend on the local filesystem and
  `stockfish_on_path` depends on the local PATH, so Git cannot reproduce them.

Neither script was byte-identically reproduced before retirement.

## Decision

Retire `scripts/build_m7_clock_dev.py` and `scripts/m7_depth_feasibility.py` as
unreferenced. Record that their reproducibility could not be verified from Git.
The committed outputs stay in the repository as historical evidence.

## Consequences

Recover either script with `git show c8258fa:scripts/<name>.py`. This record adds
to ADR 0124 and does not change its Context or Decision.
