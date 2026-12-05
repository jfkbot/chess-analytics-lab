# Status — 2026-11-23

**M0–M7 are accepted locally. M8 routing, end-to-end Jev comparisons, and the optional
Decisions classifier are measured, with no production promotion. Portfolio hardening is
verified locally and in a fresh export. Original project code is GPL-3.0-or-later.**
Projects 1–3 remain in https://github.com/jfkbot/chess-analytics-lab. Decisions are
indexed in [DECISIONS.md](DECISIONS.md). Counts and retained failures are in the [evidence index](EVIDENCE_INDEX.md). Measurement logs live in
the linked ADRs, in `reports/`, and in Git history. This summary was refreshed on
2026-12-05 from those records.

## Checkout structure

Milestone packages live under `src/chess_analytics/` as `marts`, `corpus`, `dashboard`,
and `analyst`. Plan recovery, pricing, and frozen preflight sit beside the Responses
adapter. `provider` and `experiment` still re-export the functions tests and scripts
import. The twelve copied month and holdout builders are one `chesslab m7 --campaign`
command. Historical preflight JSON still names the old scripts.

Required check names stay `offline` and `portfolio`. CI step selection, the
`offline-core` split, the 13 dbt-marked tests, timeouts, and uncancelled `main` runs are
ADRs 0100, 0112, 0113, and 0122. On 2026-10-10 the dashboard and docs suite passed 121
tests and skipped 15. Tiny snapshot `bcdba5157163d9fd032a50fa` kept source hash
`130df65e85d18e78bbafd89daf6696c2596e03abf939adf47f2dcbdc4d33e75b`. On Node 24, `node
--test tests/js` failed with `MODULE_NOT_FOUND`; the catalogued explicit-file command
passed.

The site is https://jfkbot.github.io/chess-analytics-lab/. John has deleted the
Community Cloud app. Local six-view Streamlit remains. The 2026-11-23 preview review at
1280px and 390px is commit `7f25296`. Acceptance and rollback are in [ADR 0120](adr/0120-replace-hosted-streamlit-with-static-dashboard.md) and [the site record](SITE.md#dashboard-acceptance-before-pr-3).
Scoped hashes are [ADR 0121](adr/0121-scoped-implementation-hash.md). Opening rankings stay off the branch tip ([ADR 0074](adr/0074-offline-checks-and-hidden-controls.md)). Dagster and
Prefect adapters are retired ([ADR 0119](adr/0119-deduplicate-workflows-and-prune-stale-extras.md)).

## Phase tracker

| Phase | State | Record |
|---|---|---|
| M0 bootstrap | Done | Offline environment and fixtures |
| M1 vertical slice | Done | Bounded foundation ingestion and reference metric |
| M2 reliable platform | Done | dbt, recovery, and operational checks |
| M3 analytical corpus and metrics | Done | Bounded prefix, coverage, and independent checks |
| M4 analytics product | Done | Local six-view dashboard and two memos |
| M5 analyst/eval harness | Done | Checked tools and 50-case replay; no model result |
| M6 measured release | Done | [Release checkpoint](M6-RELEASE.md). Failed attempts retained |
| M7 depth | Done | [December checkpoint](M7-DECEMBER.md). Earlier failures retained |
| M8 Jev | Measured; no production promotion | [Route](../reports/M8-routing-checkpoint.json), [end-to-end](../reports/M8-e2e-checkpoint.json), [lab](JEV_END_TO_END.md) |
| M8 Decisions extension | Measured optional classifier; no production promotion | [Checkpoint](../reports/decisions-checkpoint.json), [runbook](DECISIONS_ROUTING_RUNBOOK.md) |
| Portfolio readiness | Verified locally; repository public | [Evidence](EVIDENCE_INDEX.md), [review](FINAL_RELEASE_REVIEW.md), [handoff](PORTFOLIO_HANDOFF.md) |
| Documentation website | Published | [Runbook](SITE.md), [checkpoint](../reports/docs-site-checkpoint.json) |
| Personalized recommender | Backlog | Outside first-release scope |

## Current dataset versions

- Tiny demo: snapshot `f2541bd7776d980764465e4b`, source SHA-256 `130df65e85d18e78bbafd89daf6696c2596e03abf939adf47f2dcbdc4d33e75b`, draw rate 0.2. Snapshot ids include the implementation hash.
- Foundation source `lichess_db_standard_rated_2013-01.pgn.zst`, SHA-256 `aa40b3671fa3cf1072eb182892cd90b0e1e003a4a5943492f64b77e7f3fd1635`, snapshot `b57f51ff70cc3c1637e641c7` in ignored `data/published/`. Dates, 218 missing ratings, and byte counts are in [reports/foundation-manifest.json](../reports/foundation-manifest.json).
- Earlier tiny snapshot `0fdc4ce15185898c10b4f155`. M2 marts: foundation `3b34836ba025a78a54e96c46`, tiny `52810ff8c95a2c7f9b0acacd`, in the M2 regression receipts under `reports/`.
- M3 source snapshot `6cf51473f8da6ae6b12ea5c2`. Analytical snapshot `84a38a404815ed2729917d76` is also the M4 figure and M5 case id. M3 rows are ignored locally; manifests, contracts, references, and cases are tracked. The M5 case-set SHA-256 is in [the manifest](../evals/cases/m5_manifest.json).
- M1 metric/table contract version 1.0.0. Original M1 implementation commit `a617582b7df05193485d07721c6f21cccda72df0`.

## Limits

Live model calls stay disabled until personal configuration and an explicit spending cap
exist for that run. The manual workflow reads `CHESSLAB_OPENAI_API_KEY` or
`CHESSLAB_XAI_API_KEY` from the `live-eval` environment, and only the secret for the
selected provider. Doppler holds those names ([ADR 0114](adr/0114-doppler-secrets-source-of-truth.md)). This repository does not contain
either key. The live-eval id stays `gpt-6-sol` ([ADR 0091](adr/0091-manual-live-eval-workflow.md)).

M1 and M2 cover fixed complete Lichess exports and one local writer. The 2013 archive is
ingestion evidence. Later month sources are ordered archive prefixes. Opening labels
come from provider tags. Clock and evaluation coverage is sparse; the >=200-centipawn
deterioration measure is exploratory. M4 intervals describe focal-player resampling
inside the observed prefix. Free-form SQL stays disabled. Inspected holdouts stay
retired for any future untouched model claim. Stockfish enrichment, OpenRouter,
restricted SQL, and the recommender stay follow-ups. No new live study is authorized by
this checkout.

Do not append measurement logs here.
