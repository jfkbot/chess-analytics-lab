# 0126. Record unverified reproducibility for retired M6 dependent scripts

- Status: accepted
- Date: 2026-12-08

## Context

[ADR 0124](0124-retire-unreferenced-milestone-scripts.md) plans the retirement of 12
unreferenced milestone scripts. Its step 5 covers the M6 scripts other than
`scripts/report_m6_live.py`: `scripts/report_m6_holdout.py` (162 lines),
`scripts/audit_m6_holdout.py` (98 lines), and `scripts/report_m6_development.py`
(74 lines), which this pull request retires. Two of them import from
`scripts/report_m6_live.py`, which step 6 retires afterwards.

ADR 0124 records that reproduction from Git alone was blocked for these scripts
because they require gitignored `data/analyst_attempts/`, and that
`scripts/report_m6_holdout.py` has also drifted from its committed outputs. The
2026-12-07 offline probe did not run them, because the raw attempt records and
run summaries under `data/analyst_attempts/` are not in the repository or its
history. The probe found:

- `scripts/report_m6_holdout.py` writes `reports/M6-holdout-live.json`, its
  repeats, and the later M6 v2 and M7 run reports. Since the first M6 holdout
  reports, the script has added fields such as `response_selection`,
  `transport_retries`, `tool_steps`, and `gross_cost_accounted_usd`. Those
  fields are absent from `reports/M6-holdout-live.json` and its repeats, so
  even with the raw records the current script would not reproduce them byte
  for byte.
- `scripts/audit_m6_holdout.py` writes `reports/M6-holdout-audit-1.json`, the
  M6 v2 audits, and the M7 audit reports. It checks evidence traces in the raw
  attempt records, which the committed exports do not keep.
- `scripts/report_m6_development.py` writes
  `reports/M6-development-progress.json`. It calls `build` from
  `scripts/report_m6_live.py`, which reads the same missing raw records and
  summaries.

None of the three scripts was reproduced before retirement.

## Decision

Retire `scripts/report_m6_holdout.py`, `scripts/audit_m6_holdout.py`, and
`scripts/report_m6_development.py` as unreferenced. Record that their
reproducibility could not be verified from Git. The committed outputs stay in
the repository as historical evidence.

## Consequences

Recover any of the three scripts with `git show be454eb:scripts/<name>.py`. This
record adds to ADR 0124 and does not change its Context or Decision.
