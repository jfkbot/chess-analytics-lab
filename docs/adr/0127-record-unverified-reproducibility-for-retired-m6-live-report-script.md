# 0127. Record unverified reproducibility for retired M6 live report script

- Status: accepted
- Date: 2026-12-08

## Context

[ADR 0124](0124-retire-unreferenced-milestone-scripts.md) plans the retirement of 12
unreferenced milestone scripts. Its step 6, the last step, covers
`scripts/report_m6_live.py` (200 lines), which this pull request retires. The two
M6 scripts that imported it, `scripts/report_m6_holdout.py` and
`scripts/report_m6_development.py`, were retired in step 5.

ADR 0124 records that reproduction from Git alone was blocked for this script
because it requires gitignored `data/analyst_attempts/`. The 2026-12-07 offline
probe did not run it, because the raw attempt records and run summaries under
`data/analyst_attempts/` are not in the repository or its history. The probe
found that `scripts/report_m6_live.py` is the only writer of
`reports/M6-live-pilot.json`, and that the export does not keep the raw
`provider_response` structure. Since that output was last committed, the script
has changed only by a module-path rename, but Git cannot regenerate the output
without the raw records.

[ADR 0126](0126-record-unverified-reproducibility-for-retired-m6-dependent-scripts.md)
recorded the same finding for the three step 5 scripts. It names this script
only as their dependency and does not record its retirement.

The script was not reproduced before retirement.

## Decision

Retire `scripts/report_m6_live.py` as unreferenced. Record that its
reproducibility could not be verified from Git. The committed output stays in
the repository as historical evidence.

## Consequences

Recover the script with `git show dcf2c4e:scripts/report_m6_live.py`. This record
adds to ADR 0124 and ADR 0126 and does not change their Context or Decision.
