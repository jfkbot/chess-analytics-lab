# 0135. Dashboard mart inputs

- Status: accepted on merge
- Date: 2026-12-30

## Decision

Streamlit checks the analytical snapshot on each rerun and resolves its source
through [ADR 0085](0085-governed-semantic-layer-metricflow.md). Cache keys include
the published mart path. Read-only SQL uses `games` for the known-opening count
and top twelve shares, `player_games` for raw scores and `move_evals` for clock
buckets and strata. Staged facts supply mate transitions, time controls and
ratings. Coverage stays on manifests and adjustment on analytical player rows.

A missing or mismatched mart, unavailable dbt validation or failed view query
keeps the snapshot path. Tiny and foundation transforms have no sampled moves,
so their clocks always use the snapshot. A bad analytical snapshot still stops
the app. Exposure YAML participates in both analytical and mart identity.
Rebuild local publications after this change. Model SQL and semantic YAML stay
unchanged.

Pages renders a fixed August prefix reference from the public extract's
`game_draw_rate` receipt. The extract builder records MetricFlow only after
matching the published counts. The offline site build checks the recorded mart
identity, origin, ten-game floor and exact agreement with the single
`august_draw` cube row. Failure stops publication. No warehouse is opened.
Filtered results cover a different, floor-filtered rated-public population.
All interactive cards and charts remain on the cube, including its separate
August clock sample. This implements part of [ADR 0115](0115-metrics-layer.md).

## Offline evidence

- On the synthetic demo, snapshot `66f94cf147684d9ff95d1d4f` and mart
  `57e4c4eaf206020021e284af` agreed on both 2/4 shares, Black scores 50% and
  25% (Sicilian, French), and 0/6 and 3/6 clock errors under 10s and at 30–59s.
  Removing and restoring the pointer in Streamlit preserved these values.
  The tiny analytical fixture also matched the snapshot and returned 4/20
  through MetricFlow.
- The committed receipt for mart `9d3ca923a6f1cd06d82a8645` gives 3,669 draws
  in 99,117 games (3.70%). The default Pages card stayed at 26,873/730,055
  (3.7%). This checks published aggregates offline. The original August
  warehouse was unavailable.
