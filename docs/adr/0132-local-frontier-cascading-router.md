# 0132. Plan the local-versus-frontier cascading router

- Status: proposed, accepted on merge
- Date: 2026-12-24

## Context

[ADR 0130](0130-coach-agent-and-trace-explorer.md) lists the local-versus-
frontier router from the same pitch under Out of scope. This record plans
that work for the analyst.

The [M8 paired rescore](../../reports/M8-e2e-paired-rescore.json) applies
the `m8-e2e-1.1` rubric offline to one paired live run. Direct Luna
(`gpt-6-luna`) scored 31/32 at $0.0024263 in gross API cost. The paid Jev
gate with Luna fallback also scored 31/32 and cost $0.0025039
($0.002503882 before rounding). Direct Luna achieved the same accuracy
at lower cost. Both arms failed `e2e_v01`, the observed UTC dates case.
This motivates testing a $0 local first tier in place of a paid gate.

## Decision

John approved this design on 2026-12-24. Use all 32 analyst end-to-end
cases in [`jev_e2e_v1`](../../evals/cases/jev_e2e_v1.json), including 24
answerable and eight boundary cases. Keep the same case IDs and report
both cohorts alongside the overall score.

### Plan execution and escalation

Tier 1 is a local model with $0 in API fees. It emits a typed plan with
`status`, `interpretation`, and `actions`. Run the plan through the frozen
`analyst.core.execute_plan`, which checks plan structure, executes actions
through `CheckedTools`, and records evidence IDs. Execution itself needs
neither a model call nor an API key. Carry confidence separately from the
plan so the executor receives only fields in its existing contract.

Escalate to Tier 2, the frontier analyst, on plan validation failure,
tool failure, missing or insufficient evidence, or a boundary case.
These conditions take precedence over confidence. Also escalate when
confidence falls below a configurable threshold. Sweep that threshold
with the deterministic conditions in force, and retain each case's route
and escalation reason.

### Offline replay and optional local run

CI uses deterministic fixture replay with zero network.
`tests/conftest.py` blocks socket connections. Replay executes committed
Tier 1 plans, applies the escalation policy, and joins escalated cases
by case ID to retained direct-frontier outcomes such as the baseline arm
of the M8 paired rescore. The committed reports retain outcomes and
failures. Raw frontier answers are unavailable in the checkout, and
`analyst.provider.live_answer` requires an API key even with an injected
transport. The replay can use the retained scores, costs, and latencies
without calling the provider or reconstructing answers.

PR 3 adds an optional manual Ollama runner for a 3–4B model on an Apple
M3 Mac with 16 GB of memory. It uses `127.0.0.1:11434` and costs $0 in
API fees. Ollama is not installed yet. CI uses its committed fixtures
without any local-model dependency in `pyproject.toml`.

### Modules, report and comparison page

Add four top-level modules under `src/chess_analytics/`:

- `cascade_policy.py` for deterministic escalation and threshold rules.
- `cascade_replay.py` for fixture execution and retained-outcome replay.
- `cascade_local.py` for the optional manual Ollama runner.
- `cascade_report.py` for the Pareto sweep and its report.

Report accuracy, gross API cost per 1,000 requests, latency, and the
share handled by each tier at each threshold. Keep fixture results,
local measurements, and historical frontier outcomes distinct. Label
the combined sweep as replay and preserve per-case failures and source
provenance.

Add a static “Local vs frontier cascade” section to `comparison.html`
below the existing routing explorer. Show an inline SVG Pareto scatter
of accuracy versus $/1k requests, a latency view, a threshold selector,
and a tier breakdown. Build the section from the sweep report.

### Frozen boundaries

Keep `src/chess_analytics/analyst/*` untouched, including all 14 files
listed in `live_runner.FROZEN_FILES`. Preserve `coach/instructions.py`,
the v1 `coach/schema.py`, `docs/METRICS.md`, `docs/STATUS.md`, the hashing
helpers in `common.py`, historical receipts, and merged ADR bodies.
Preserve both hash checks in `scripts/build_docs_site.py`'s `routing()`
builder for `comparison.html`: report file hashes from
`decisions-checkpoint.json` and case hashes from the routing manifests.

### PR sequence

1. PR 1 adds this ADR and its `docs/DECISIONS.md` row.
2. PR 2 adds the cascade policy and deterministic offline replay.
3. PR 3 adds the optional Ollama runner and Pareto sweep report.
4. PR 4 adds the cascade Pareto section to `comparison.html`.

ADR 0131 (DuckDB hybrid RAG) is a parallel track and must merge first.
The docs tests require contiguous ADR numbers. Rebase this branch after
0131 merges so the index contains both entries in order.

These PRs make no paid live runs. Any later paid run uses only the manual
`live-eval` environment with John's approval, a recorded personal-account
acknowledgement, and an explicit spending cap for that run.

## Consequences

The sweep shows how the confidence threshold trades off frontier use,
accuracy, cost, and latency on the fixed workload. Requests escalated
after Tier 1 work carry both tiers' latency. The existing M8 results
provide the historical comparison, and the local run supplies a separate
measurement on the specified hardware.

Under the historical broad `src/**/*.py` hash, adding these modules would
change `implementation_hash` and therefore the `dataset_id` in new
live-eval receipts. Such drift is expected when hash inputs change.
[ADR 0121](0121-scoped-implementation-hash.md) scoped the current hashes,
and the four top-level cascade modules fall outside those inputs.

## Out of scope

- Paid live runs and hosted services.
- Changes to frozen files or retained evidence.
- The DuckDB hybrid RAG track (ADR 0131).
