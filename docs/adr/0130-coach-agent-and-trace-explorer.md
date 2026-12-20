# 0130. Plan the coach agent loop and trace explorer

- Status: proposed, accepted on merge
- Date: 2026-12-20

## Context

On 2026-12-20, John chose two AI-engineering portfolio expansions for the
job search. Both extend [ADR 0117](0117-coach-agent-evals.md).

- **#1. Multi-step coach agent.** Today `coach/` is an offline facade with
  a recorded-payload backend and a `fixture_fake` oracle. It makes no
  multi-turn decisions. The expansion adds a bounded multi-turn loop,
  warehouse, Stockfish and Maia-3 tool backends, frozen coach cases,
  trajectory and adversarial scoring, and a manual live-eval runner.
- **#3. Trace and eval explorer.** Evals emit JSON receipts that reviewers
  rarely open. The expansion adds OpenTelemetry-shaped JSONL traces and a
  static Trace & Eval Explorer on GitHub Pages, so a reviewer can inspect
  each case's model and tool steps and compare runs.

## Decision

John approved this plan on 2026-12-20 ("proceed with all"). Merge this ADR
and its index row first, in a dedicated PR. The docs tests require
contiguous ADR numbers, so parallel implementation PRs cannot each add an
ADR.

### Coach import boundary

Keep the strict boundary of `src/chess_analytics/coach/*.py`, which
`tests/test_coach_offline.py` checks: no `urllib`, `httpx`, `requests`,
`socket` or `os` imports, and no `chess_analytics.analyst.*` imports.
New loop and schema modules inside `coach/` must pass the same check.

Put the warehouse, MetricFlow, Stockfish and Maia-3 adapters in a new
top-level module, `src/chess_analytics/coach_backends.py`, outside
`coach/`. It may import the analyst tool code; `coach/` never does. The
loop reaches backends only through an injected protocol, so offline tests
and replay keep using recorded payloads.

### Instructions and schema compatibility

Leave `COACH_INSTRUCTIONS` and the v1 case schema in `coach/schema.py`
untouched, so existing tests and hashes stay green. Put the multi-turn loop
instructions in a new `coach/loop_instructions.py`, with their own
`sha256`. Coach receipts record that hash, not the single-turn hash.

Add a v2 case schema for refusal and adversarial cases. It allows zero
expected calls, which v1 rejects (v1 requires one to four). Unanswerable
prompts, out-of-scope requests and PGN prompt-injection cases then have a
valid expected outcome: a refusal with no tool calls.

### Receipts and traces

Store coach eval receipts under `reports/coach/` as
`coach-eval-receipt-*.json`, and traces under `reports/coach/traces/`
as `*.jsonl`. This replaces the receipt prefix proposed in ADR 0117
(`reports/live-eval-receipt-coach-*.json`).

Leave `reports/live-eval-receipt-*.json`, which `live-eval.html` reads,
completely untouched, along with the analyst receipts' history.

### Span schema

Add a stdlib-only JSONL emitter, `src/chess_analytics/trace.py`. Do not
add the OpenTelemetry SDK or any exporter. Use OpenTelemetry GenAI semantic
conventions where they apply (`gen_ai.request.model`,
`gen_ai.usage.*`), plus project fields: `tool.name`, `tool.args`,
`evidence_id`, `duckdb.duration_ms` and `cost_usd`.

Committed trace fixtures are deterministic: stable span and parent ids
derived from the case and step, fixed key order, and no wall-clock
timestamps. Timing fields, when present in fixtures, come from the
recorded run, not the clock at build time.

### Pages navigation

Add `trace-explorer.html` to `LAB_NAV` in
`scripts/build_docs_site.py` as the twelfth Pages view. W2c also updates `site/assets/site.css`,
`docs/SITE.md` and `tests/test_docs_site.py`. The page is built
deterministically from committed traces, with stdlib and static assets
only and $0 runtime infrastructure.

### PR slice plan

Each PR stays near the 400-line soft limit, opens ready for review, and has
one theme.

- **Wave 0.** This ADR and its `docs/DECISIONS.md` row.
- **Wave 1**, in parallel after Wave 0 merges:
  - **W1a** `feat/coach-agent-loop`: bounded multi-turn coach loop, replay
    transport, error recovery and loop instructions.
  - **W1b** `feat/coach-tool-backends`: warehouse, MetricFlow, Stockfish
    and Maia-3 backends in `coach_backends.py`.
  - **W1c** `feat/trace-span-emitter`: the JSONL span emitter in
    `trace.py`.
- **Wave 2**, after Wave 1 lands:
  - **W2a** `feat/coach-trajectory-evals`: frozen coach cases, the v2
    schema, and trajectory and adversarial scoring.
  - **W2b** `feat/coach-live-runner`: coach live-eval runner, receipts
    under `reports/coach/`, and a manual workflow.
  - **W2c** `feat/trace-explorer-page`: the static Trace & Eval Explorer.

### Review and safeguards

W1a, W1b and W1c touch eval logic or the trace schema, so each gets a
Grok 4.7 high cold review. W2c is a display PR and gets a visual review at
1280px and 390px.

Hard invariants:

- Frozen analyst files (`live_runner.FROZEN_FILES`) stay untouched.
- `docs/STATUS.md` stays untouched; it is at its 696-word limit.
- Historical receipts, merged ADR bodies and `docs/METRICS.md` stay
  untouched.
- PRs make no paid live runs. Paid runs use only the manual `live-eval`
  environment, with John's approval and an explicit cap.

## Consequences

The work takes up to seven PRs: this ADR, three in Wave 1 and three in
Wave 2. Parallel worktrees may touch shared files; the PR that merges
second rebases on main first. The ADR 0117 rules still apply: exact checks
carry most of the score, the judge stays `gpt-6-luna`, and analyst
receipts remain byte-stable.

## Out of scope

- The calibrated LLM-as-a-judge study, hybrid RAG and the local-versus-
  frontier router from the same pitch.
- Any paid live coach run in these PRs.
- The OpenTelemetry SDK, hosted tracing backends or other runtime services.
