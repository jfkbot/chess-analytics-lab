# Decisions

## Key design decisions

- [0006 · dbt and mart recovery](adr/0006-m2-dbt-and-mart-recovery.md) explains why dbt runs on a copy and publishes only after validation, with failed attempts retained for diagnosis.
- [0085 · Shared metric definitions](adr/0085-governed-semantic-layer-metricflow.md) ties MetricFlow queries to a matching, validated mart and keeps a reviewed SQL fallback.
- [0086 · dbt contracts and CI](adr/0086-dbt-engineering-depth.md) adds schema contracts, eligibility tests, lineage, and checks for changed models and their dependents.
- [0120 · Static dashboard](adr/0120-replace-hosted-streamlit-with-static-dashboard.md) publishes interactive charts from a versioned Parquet cube and tracks the cube and extract provenance separately.
- [0122 · CI reliability](adr/0122-ci-hardening-and-dbt-test-distribution.md) records job timeouts, uncancelled main runs, and a test-distribution trial whose 5-second median gain missed the 10-second threshold.
- [0130 · Coach and trace explorer](adr/0130-coach-agent-and-trace-explorer.md) adds bounded tool use, tests for multi-turn behavior, and traces that show the evidence behind each answer.
- [0133 · Lichess Parquet ingestion](adr/0133-lichess-parquet-source.md) pins the upstream dataset and defines bounded monthly loads into separate metadata snapshots.

Each accepted choice is a short record in [docs/adr/](adr/). Add the next number
when a choice should outlive the chat that made it. [Status](STATUS.md) is a
short summary of the current checkout, not a log of new decisions.

PR 1 implements CI cleanup and pruning in ADR 0119. PR 2 implements the static
dashboard publication, separately scoped provenance, CI tests and PR previews
from ADR 0120. John accepted the deployed [Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html)
on 2026-11-23 at 18:49 CT, source `214a20b`; the
[deployment record](SITE.md#dashboard-acceptance-before-pr-3) completes PR 2's gate.
PR 3 removes the hosted Streamlit repository code while retaining local Streamlit.
John has deleted the Cloud app (ADR 0120 evidence). PR 4 implements scoped
hashing locally; the 2026-11-23 amendment refuses a stale or missing ingest
implementation hash before checked tools or quoting, and includes `common.py`
in `analytics_hash()` (ADR 0121). ADR 0122 records PR B as rejected: #106 closed
unmerged after its timing improvement missed the keep gate.

| Number | Date | Record |
|---|---|---|
| 0001 | 2026-10-03 | [Scope and repository](adr/0001-scope-and-repository.md) |
| 0002 | 2026-10-03 | [Environment](adr/0002-environment.md) |
| 0003 | 2026-10-03 | [First vertical slice](adr/0003-first-vertical-slice.md) |
| 0004 | 2026-10-03 | [Cost, AI and licensing](adr/0004-cost-ai-and-licensing.md) |
| 0005 | 2026-10-03 | [Parallel orchestration learning path](adr/0005-parallel-orchestration-learning-path.md) |
| 0006 | 2026-10-03 | [M2 dbt and mart recovery](adr/0006-m2-dbt-and-mart-recovery.md) |
| 0007 | 2026-10-03 | [M3 partial corpus and exploratory analytics](adr/0007-m3-partial-corpus-and-exploratory-analytics.md) |
| 0008 | 2026-10-03 | [M4 local product and uncertainty](adr/0008-m4-local-product-and-uncertainty.md) |
| 0009 | 2026-10-03 | [M5 bounded analyst and evaluation instrument](adr/0009-m5-bounded-analyst-and-evaluation-instrument.md) |
| 0010 | 2026-10-03 | [M6 offline release preparation](adr/0010-m6-offline-release-preparation.md) |
| 0011 | 2026-10-03 | [Shorter local key variable](adr/0011-shorter-local-key-variable.md) |
| 0012 | 2026-10-03 | [Optional M6 provider JSON](adr/0012-optional-m6-provider-json.md) |
| 0013 | 2026-10-03 | [First actual M6 development pilot](adr/0013-first-actual-m6-development-pilot.md) |
| 0014 | 2026-10-03 | [Further M6 development, still below release gate](adr/0014-further-m6-development-still-below-release-gate.md) |
| 0015 | 2026-10-03 | [Development gate reached, release gate untested](adr/0015-development-gate-reached-release-gate-untested.md) |
| 0016 | 2026-10-04 | [Freeze a new M6 family-split holdout before live scoring](adr/0016-freeze-a-new-m6-family-split-holdout-before-live-scoring.md) |
| 0017 | 2026-10-04 | [Holdout accuracy passed once; release held on repeatability](adr/0017-holdout-accuracy-passed-once-release-held-on-repeatability.md) |
| 0018 | 2026-10-04 | [Explicit adapter recovery, provider comparison deferred](adr/0018-explicit-adapter-recovery-provider-comparison-deferred.md) |
| 0019 | 2026-10-04 | [Accept the bounded M6 typed-analyst release](adr/0019-accept-the-bounded-m6-typed-analyst-release.md) |
| 0020 | 2026-10-04 | [Start M7 with error-driven depth; defer provider alternatives](adr/0020-start-m7-with-error-driven-depth-defer-provider-alternatives.md) |
| 0021 | 2026-10-04 | [Always recommend a spend cap with an estimate](adr/0021-always-recommend-a-spend-cap-with-an-estimate.md) |
| 0022 | 2026-10-04 | [Freeze M7 holdout under approved $0.50 cumulative cap](adr/0022-freeze-m7-holdout-under-approved-0-50-cumulative-cap.md) |
| 0023 | 2026-10-04 | [Retire inspected M7 v1; freeze fresh v2 under the same cap](adr/0023-retire-inspected-m7-v1-freeze-fresh-v2-under-the-same-cap.md) |
| 0024 | 2026-10-04 | [Preserve failed M7 v2 gate and freeze a targeted v3 split](adr/0024-preserve-failed-m7-v2-gate-and-freeze-a-targeted-v3-split.md) |
| 0025 | 2026-10-04 | [Preserve v3 boundary miss; freeze one final v4 split](adr/0025-preserve-v3-boundary-miss-freeze-one-final-v4-split.md) |
| 0026 | 2026-10-04 | [Stop M7 v4 on provider rejection; keep M7 open](adr/0026-stop-m7-v4-on-provider-rejection-keep-m7-open.md) |
| 0027 | 2026-10-04 | [Bounded cross-month M7 data and product-condition gate](adr/0027-bounded-cross-month-m7-data-and-product-condition-gate.md) |
| 0028 | 2026-10-04 | [M8 Jev route selection deferred to a narrow measured task](adr/0028-m8-jev-route-selection-deferred-to-a-narrow-measured-task.md) |
| 0029 | 2026-10-04 | [Preserve May/April failed gates; repair only unambiguous plans](adr/0029-preserve-may-april-failed-gates-repair-only-unambiguous-plans.md) |
| 0030 | 2026-10-04 | [Retire stopped March v9; freeze February v10 under the same cap](adr/0030-retire-stopped-march-v9-freeze-february-v10-under-the-same-cap.md) |
| 0031 | 2026-10-04 | [Retire February v10 and prepare new January source](adr/0031-retire-february-v10-and-prepare-new-january-source.md) |
| 0032 | 2026-10-04 | [Freeze January v11 after bounded suffix recovery](adr/0032-freeze-january-v11-after-bounded-suffix-recovery.md) |
| 0033 | 2026-10-04 | [Retire January Luna gate; test Sol on inspected cases](adr/0033-retire-january-luna-gate-test-sol-on-inspected-cases.md) |
| 0034 | 2026-10-04 | [Freeze December Sol v12; request a cumulative cap only after offline checks](adr/0034-freeze-december-sol-v12-request-a-cumulative-cap-only-after-offline-checks.md) |
| 0035 | 2026-10-04 | [Accept December Sol v12 after three complete frozen repetitions](adr/0035-accept-december-sol-v12-after-three-complete-frozen-repetitions.md) |
| 0036 | 2026-10-04 | [M8 research ranks semantic routing above cost routing](adr/0036-m8-research-ranks-semantic-routing-above-cost-routing.md) |
| 0037 | 2026-10-04 | [Pin M7 baseline and isolate M8 variants within one repository](adr/0037-pin-m7-baseline-and-isolate-m8-variants-within-one-repository.md) |
| 0038 | 2026-10-04 | [Review first; defer implementation and Jev](adr/0038-review-first-defer-implementation-and-jev.md) |
| 0039 | 2026-10-04 | [Portfolio integrity and offline release path](adr/0039-portfolio-integrity-and-offline-release-path.md) |
| 0040 | 2026-10-04 | [Clean-export acceptance and publication boundary](adr/0040-clean-export-acceptance-and-publication-boundary.md) |
| 0041 | 2026-10-05 | [Portfolio code license](adr/0041-portfolio-code-license.md) |
| 0042 | 2026-10-05 | [Executable offline walkthrough](adr/0042-executable-offline-walkthrough.md) |
| 0043 | 2026-10-05 | [M8 routing study and DuckDB isolation](adr/0043-m8-routing-study-and-duckdb-isolation.md) |
| 0044 | 2026-10-05 | [M8 live routing results and no production promotion](adr/0044-m8-live-routing-results-and-no-production-promotion.md) |
| 0045 | 2026-10-05 | [M8 paired final-answer study](adr/0045-m8-paired-final-answer-study.md) |
| 0046 | 2026-10-05 | [Final publication review gate](adr/0046-final-publication-review-gate.md) |
| 0047 | 2026-10-05 | [Publication fixes after review](adr/0047-publication-fixes-after-review.md) |
| 0048 | 2026-10-05 | [Private portfolio repository](adr/0048-private-portfolio-repository.md) |
| 0049 | 2026-10-05 | [Public portfolio publication](adr/0049-public-portfolio-publication.md) |
| 0050 | 2026-10-06 | [Separate public business examples](adr/0050-separate-public-business-examples.md) |
| 0051 | 2026-10-07 | [Optional OpenAI Decisions classifier](adr/0051-optional-openai-decisions-classifier.md) |
| 0052 | 2026-10-07 | [Lead the comparison with results](adr/0052-lead-the-comparison-with-results.md) |
| 0053 | 2026-10-07 | [First-visit documentation and publication](adr/0053-first-visit-documentation-and-publication.md) |
| 0054 | 2026-10-07 | [Reviewed changes published](adr/0054-reviewed-changes-published.md) |
| 0055 | 2026-10-09 | [Static documentation publication](adr/0055-static-documentation-publication.md) |
| 0056 | 2026-10-09 | [Shared typography and presentation](adr/0056-shared-typography-and-presentation.md) |
| 0057 | 2026-10-09 | [Inter throughout](adr/0057-inter-throughout.md) |
| 0058 | 2026-10-09 | [Try Sora throughout](adr/0058-try-sora-throughout.md) |
| 0059 | 2026-10-09 | [DM Sans approved after compact reading comparison](adr/0059-dm-sans-approved-after-compact-reading-comparison.md) |
| 0060 | 2026-10-09 | [Inter Medium selected for current guides and dashboard](adr/0060-inter-medium-selected-for-current-guides-and-dashboard.md) |
| 0061 | 2026-10-09 | [Transposition learning in the existing lab](adr/0061-transposition-learning-in-the-existing-lab.md) |
| 0062 | 2026-10-09 | [Public quality corpus and manageable local storage](adr/0062-public-quality-corpus-and-manageable-local-storage.md) |
| 0063 | 2026-10-09 | [Consistent guide reading width](adr/0063-consistent-guide-reading-width.md) |
| 0064 | 2026-10-09 | [Wider prose and explicit analytical table widths](adr/0064-wider-prose-and-explicit-analytical-table-widths.md) |
| 0065 | 2026-10-09 | [Shared outer canvas and semantic table columns](adr/0065-shared-outer-canvas-and-semantic-table-columns.md) |
| 0066 | 2026-10-10 | [One M7 campaign command](adr/0066-one-m7-campaign-command.md) |
| 0067 | 2026-10-10 | [Keep only referenced historical reports](adr/0067-keep-only-referenced-historical-reports.md) |
| 0068 | 2026-10-09 | [Evidence-first site review improvements](adr/0068-evidence-first-site-review-improvements.md) |
| 0069 | 2026-10-10 | [Measured opening-position explorer](adr/0069-measured-opening-position-explorer.md) |
| 0070 | 2026-10-10 | [Public transposition insights](adr/0070-public-transposition-insights.md) |
| 0071 | 2026-10-10 | [Local PGN imports](adr/0071-local-pgn-imports.md) |
| 0072 | 2026-10-10 | [Opening rankings stay outside the tip](adr/0072-opening-rankings-stay-outside-the-tip.md) |
| 0073 | 2026-10-10 | [Status stays a summary](adr/0073-status-stays-a-summary.md) |
| 0074 | 2026-10-10 | [Keep offline checks independent of publication artifacts](adr/0074-offline-checks-and-hidden-controls.md) |
| 0075 | 2026-10-10 | [Group site navigation and collapse it on mobile](adr/0075-grouped-site-navigation.md) |
| 0076 | 2026-10-10 | [Show primary guides and a Lab strip](adr/0076-visible-site-navigation.md) |
| 0077 | 2026-10-17 | [Stdio MCP for checked tools](adr/0077-stdio-mcp-checked-tools.md) |
| 0078 | 2026-10-17 | [Engine-grounded checked tools](adr/0078-engine-grounded-checked-tools.md) |
| 0079 | 2026-10-17 | [Engine tool evaluation](adr/0079-engine-tool-evaluation.md) |
| 0080 | 2026-10-17 | [MCP worked example on the real August prefix](adr/0080-mcp-worked-example.md) |
| 0081 | 2026-10-17 | [Human-move prediction with Maia-3](adr/0081-human-move-prediction-maia3.md) |
| 0082 | 2026-10-17 | [Maia calibration limit and the 1.d4 reply view](adr/0082-maia-calibration-and-d4-repertoire.md) |
| 0083 | 2026-10-17 | [Maia corpus calibration plan](adr/0083-maia-corpus-calibration-plan.md) |
| 0084 | 2026-10-17 | [Maia corpus calibration results](adr/0084-maia-corpus-calibration-results.md) |
| 0085 | 2026-10-18 | [Governed MetricFlow semantic layer](adr/0085-governed-semantic-layer-metricflow.md) |
| 0086 | 2026-10-18 | [dbt tests, contracts, exposures, lineage, and slim CI](adr/0086-dbt-engineering-depth.md) |
| 0087 | 2026-10-18 | [Incremental player_games measured, not adopted](adr/0087-incremental-player-games.md) |
| 0088 | 2026-10-18 | [Offline analyst eval regression gate](adr/0088-offline-analyst-eval-regression-gate.md) |
| 0089 | 2026-10-18 | [LLM quality evaluation plan and 100-game fixture](adr/0089-llm-quality-evaluation.md) |
| 0090 | 2026-10-19 | [Live eval scorer, runner, and statistics](adr/0090-live-eval-scorer-runner-stats.md) |
| 0091 | 2026-10-20 | [Manual live-eval workflow](adr/0091-manual-live-eval-workflow.md) |
| 0092 | 2026-10-20 | [Public aggregate extract for a hosted read-only dashboard](adr/0092-public-aggregate-extract.md) |
| 0093 | 2026-10-21 | [First live-eval receipts](adr/0093-first-live-eval-receipts.md) |
| 0094 | 2026-10-21 | [Hosted read-only dashboard](adr/0094-hosted-read-only-dashboard.md) |
| 0095 | 2026-10-21 | [grok-4.7 live eval and reasoning-effort sensitivity](adr/0095-grok-4-7-live-eval.md) |
| 0096 | 2026-10-21 | [Published live-eval report](adr/0096-published-live-eval-report.md) |
| 0097 | 2026-10-21 | [Keep the grok HTTP error body](adr/0097-grok-http-error-detail.md) |
| 0098 | 2026-10-21 | [Hosted dashboard analysis](adr/0098-hosted-dashboard-analysis.md) |
| 0099 | 2026-10-21 | [grok-4.7 live-eval receipts and reasoning-effort sweep](adr/0099-grok-live-eval-receipt.md) |
| 0100 | 2026-10-21 | [Change-aware offline integrity](adr/0100-change-aware-offline-integrity.md) |
| 0101 | 2026-10-21 | [Hosted dashboard cube](adr/0101-hosted-bi-cube.md) |
| 0102 | 2026-10-21 | [Live-eval chart precision on the hosted page](adr/0102-live-eval-chart-precision.md) |
| 0103 | 2026-10-22 | [Security pins for Pillow and certifi](adr/0103-security-pins-for-pillow-and-certifi.md) |
| 0104 | 2026-10-24 | [Hosted Altair 6 and pandas 3 pins](adr/0104-hosted-altair-6-and-pandas-3-pins.md) |
| 0105 | 2026-10-24 | [KPI deltas on the hosted strip](adr/0105-kpi-period-deltas.md) |
| 0106 | 2026-10-24 | [Clock-band game sample](adr/0106-clock-band-game-sample.md) |
| 0107 | 2026-10-24 | [Hosted repository source reload](adr/0107-hosted-repository-source-reload.md) |
| 0108 | 2026-10-25 | [Dagster packages update together](adr/0108-dagster-packages-update-together.md) |
| 0109 | 2026-10-26 | [Pre-render the opening board](adr/0109-prerender-the-opening-board.md) |
| 0110 | 2026-10-26 | [DuckDB 2.0](adr/0110-duckdb-2.md) |
| 0111 | 2026-10-26 | [Parallel offline pytest](adr/0111-parallel-offline-pytest.md) |
| 0112 | 2026-10-26 | [Split the no-dbt pytest step into its own job](adr/0112-split-offline-pytest-job.md) |
| 0113 | 2026-10-31 | [Select dbt tests in the dbt-extra pytest step](adr/0113-select-dbt-pytest.md) |
| 0114 | 2026-10-31 | [Doppler as the secrets source of truth](adr/0114-doppler-secrets-source-of-truth.md) |
| 0115 | 2026-10-31 | [Metrics layer for Streamlit KPIs and Pages cards](adr/0115-metrics-layer.md) |
| 0116 | 2026-10-31 | [Mistake classifier and risky-positions view](adr/0116-mistake-classifier.md) |
| 0117 | 2026-10-31 | [Coach agent and live-eval grading](adr/0117-coach-agent-evals.md) |
| 0118 | 2026-11-01 | [Portfolio presentation from maintained Markdown](adr/0118-portfolio-page-presentation.md) |
| 0119 | 2026-11-22 | [Deduplicate offline CI and prune stale extras](adr/0119-deduplicate-workflows-and-prune-stale-extras.md) |
| 0120 | 2026-11-22 | [Replace the hosted Streamlit app with a static Pages dashboard](adr/0120-replace-hosted-streamlit-with-static-dashboard.md) |
| 0121 | 2026-11-22 | [Scope implementation_hash to pipeline and contract modules](adr/0121-scoped-implementation-hash.md) |
| 0122 | 2026-11-22 | [Harden CI workflows and trial module-scoped dbt test distribution](adr/0122-ci-hardening-and-dbt-test-distribution.md) |
| 0123 | 2026-12-04 | [Replace agent-facing prose with enforcement](adr/0123-replace-agent-facing-prose-with-enforcement.md) |
| 0124 | 2026-12-07 | [Retire unreferenced milestone scripts](adr/0124-retire-unreferenced-milestone-scripts.md) |
| 0125 | 2026-12-07 | [Record unverified reproducibility for retired M7 data scripts](adr/0125-record-unverified-reproducibility-for-retired-m7-data-scripts.md) |
| 0126 | 2026-12-08 | [Record unverified reproducibility for retired M6 dependent scripts](adr/0126-record-unverified-reproducibility-for-retired-m6-dependent-scripts.md) |
| 0127 | 2026-12-08 | [Record unverified reproducibility for retired M6 live report script](adr/0127-record-unverified-reproducibility-for-retired-m6-live-report-script.md) |
| 0128 | 2026-12-12 | [Ignore chess major updates in Dependabot](adr/0128-ignore-chess-major-updates-in-dependabot.md) |
| 0129 | 2026-12-13 | [Plan fixes from the simplification audit](adr/0129-plan-audit-simplification-fixes.md) |
| 0130 | 2026-12-20 | [Plan the coach agent loop and trace explorer](adr/0130-coach-agent-and-trace-explorer.md) |
| 0131 | 2026-12-24 | [Plan hybrid retrieval evals in DuckDB](adr/0131-duckdb-hybrid-retrieval-evals.md) |
| 0132 | 2026-12-24 | [Plan the local-versus-frontier cascading router](adr/0132-local-frontier-cascading-router.md) |
| 0133 | 2026-12-29 | [Plan a Lichess Parquet source from Hugging Face](adr/0133-lichess-parquet-source.md) |
| 0134 | 2026-12-30 | [Offline move-quality evaluation](adr/0134-offline-move-quality-eval.md) |
| 0135 | 2026-12-30 | [Dashboard mart inputs](adr/0135-dashboard-mart-inputs.md) |
| 0136 | 2026-12-30 | [Live move-quality run plan](adr/0136-live-move-quality-run-plan.md) |
| 0137 | 2026-12-30 | [Opening position explorer](adr/0137-opening-position-explorer.md) |
| 0138 | 2026-12-30 | [Move-quality pilot recovery](adr/0138-move-quality-pilot-recovery.md) |
| 0139 | 2026-12-31 | [Google tool schema and output budget](adr/0139-google-tool-schema-and-output-budget.md) |
| 0140 | 2026-12-31 | [Move-quality v2 live evaluation plan](adr/0140-move-quality-v2.md) |
