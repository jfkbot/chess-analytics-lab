# Full move-quality live evaluation

<!-- BEGIN GENERATED MOVE-QUALITY SUMMARY -->

## Key findings

Accuracy uses the `unexposed_90` scope. Cost per correct divides the no-engine arm's actual spend by its correct answers across all 100 cases.

Prices are USD per million input/output tokens. Google's with-engine arms used synchronous Standard rates. All no-engine arms and the other with-engine arms used Batch.

The tiers are matched by price within each provider's lineup and are not each provider's flagship ([ADR 0136](adr/0136-live-move-quality-run-plan.md#matrix-and-prices)).

| Model | Tier | No engine | With engine | Price | Cost per correct |
| --- | --- | --- | --- | --- | --- |
| GPT-6.3-Astra | Top | 76/90 | 82/90 | $4/$20 Batch | $0.004351 |
| Claude Opus 5.6 | Top | 75/90 | 82/90 | $2/$10 Batch | $0.007055 |
| Gemini 4 Argon | Top | 37/90 | 44/90 | $2/$10 Batch<br>$4/$20 Standard | $0.005179 |
| GPT-6.2-Sol | Mid | 74/90 | 82/90 | $1/$5 Batch | $0.002324 |
| Gemini 4 Neon | Mid | 73/90 | 74/90 | $1.5/$7.5 Batch<br>$3/$15 Standard | $0.020342 |
| Claude Sonnet 5.6 | Mid | 70/90 | 81/90 | $1/$5 Batch | $0.003727 |

- Without the engine, the 5 highest-scoring models (Astra, Opus, Sol, Neon, and Sonnet) had no significant pairwise differences at 0.05 (smallest unadjusted pairwise p = 0.0703). Only Argon scored significantly below every other model. In the top tier, Argon trailed price-matched Opus by 42.2 percentage points.
- Mid-tier Sol matched the leaders and had the lowest cost per correct without the engine ($0.002324).
- The engine improved all 6 models. The only significant changes were for Sonnet (+12.2 pp, p=0.013) and Sol (+8.9 pp, p=0.039). Neon barely changed (+1.1 pp).
- Most of Argon's misses across both arms were answer-format errors or explicit refusals (49 format errors and 14 explicit refusals out of 99 misses).

The `unexposed_90` scope still includes the 10 fresh-pilot cases.

<!-- GENERATED MOVE-QUALITY CHARTS -->

![Accuracy by model](images/move-quality-accuracy-by-model.svg)

*Accuracy by model and engine access on unexposed_90, with Wilson 95% confidence intervals.*

![Cost vs accuracy](images/move-quality-cost-vs-accuracy.svg)

*No-engine unexposed_90 accuracy with Wilson 95% confidence intervals versus cost per correct across all 100 cases.*

<!-- END GENERATED MOVE-QUALITY SUMMARY -->

**HTML version:** [Move-quality results and JSON download](https://jfkbot.github.io/chess-analytics-lab/move-quality.html).

## Method, scope and caveats

The December 31, 2026 run completed both arms for six models on the frozen
100-case `move_quality_v1` set. `no_engine` answers from the position in the
prompt. `with_engine` can call checked Stockfish tools. The grader uses Stockfish
16 at depth 12 as a depth-limited reference. Accuracy is the share of submitted
cases scored in tolerance under the [move-quality rubric](adr/0134-offline-move-quality-eval.md#metrics),
including best-move questions and candidate assessments. This report measures live provider
responses. The [offline fixture and replay results](EVALUATION.md#engine-tool-fixture-and-replay)
cover harness behavior separately.

The primary `unexposed_90` scope excludes only the original pilot's IDs, as
specified in [ADR 0138](adr/0138-move-quality-pilot-recovery.md). It still includes
the ten cases used in the fresh pilot and the Google rerun
(`mq_003`, `mq_004`, `mq_013`, `mq_024`, `mq_035`, `mq_046`, `mq_057`,
`mq_068`, `mq_080`, `mq_091`). `all_100` covers every submitted case and
`exposed_10` covers the original pilot cases.

- Refusals include parsing, tool and truncation failures, so failure columns
  overlap with total refusals. The parenthesized count gives explicit model
  refusals, identified as refused rows without a recorded failure.
- Exact two-sided McNemar p-values pair correctness by case ID and are unadjusted
  for multiple comparisons. Engine lift and rows marked “Yes” follow the
  [runner matrix](adr/0136-live-move-quality-run-plan.md#receipts-and-comparisons).
  The exposed-only comparisons are computed separately using the same pairing
  rules. Rows marked “Supplementary” extend the matrix.
- The cp bootstrap clips losses at 1,000 cp and uses 2,000 resamples with seed
  20261018. Paired intervals use only cases scorable in both arms under
  comparison. Individual mean cp intervals are supplementary.
- Costs cover full submitted arms, with cost per correct based on all 100 cases
  per arm. Both OpenAI models used Responses Batch. Claude and Gemini used
  OpenRouter. Gemini `with_engine` used synchronous Chat Completions at the
  standard tier, while all other arms used Batch. The Gemini engine comparison
  therefore combines engine access with a transport and price-tier change.

<!-- BEGIN GENERATED MOVE-QUALITY RESULTS -->

Centipawn loss (cp) is conditional on scorable best-move answers. Argon's headline means use only 5 scored answers without engine access and 7 with access. Each table gives the eligible sample size. `n/a` marks an unavailable estimate.

## unexposed_90 (headline)

| Model | Arm | Correct | Accuracy (Wilson 95%) | Mean cp loss [95% CI] | n | Invalid answers | Invalid tool calls | Refusals (explicit) | Truncations | Other |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Astra | no_engine | 76/90 | 84.4% (75.6%–90.5%) | 20.4 [10.9, 32.0] | 43 | 0 | 0 | 0 (0) | 0 | 0 |
| Astra | with_engine | 82/90 | 91.1% (83.4%–95.4%) | 10.4 [5.7, 15.6] | 43 | 0 | 0 | 0 (0) | 0 | 0 |
| Opus | no_engine | 75/90 | 83.3% (74.3%–89.6%) | 21.3 [12.0, 31.7] | 42 | 0 | 0 | 0 (0) | 0 | 0 |
| Opus | with_engine | 82/90 | 91.1% (83.4%–95.4%) | 10.4 [5.7, 15.6] | 43 | 0 | 0 | 0 (0) | 0 | 0 |
| Argon | no_engine | 37/90 | 41.1% (31.5%–51.4%) | 69.2 [4.2, 186.2] | 5 | 28 | 0 | 39 (11) | 0 | 0 |
| Argon | with_engine | 44/90 | 48.9% (38.8%–59.0%) | 0.3 [0.0, 0.9] | 7 | 21 | 4 | 28 (3) | 0 | 0 |
| Sol | no_engine | 74/90 | 82.2% (73.1%–88.8%) | 22.7 [12.7, 34.4] | 42 | 0 | 0 | 0 (0) | 0 | 0 |
| Sol | with_engine | 82/90 | 91.1% (83.4%–95.4%) | 9.6 [5.0, 15.2] | 42 | 0 | 1 | 1 (0) | 0 | 0 |
| Sonnet | no_engine | 70/90 | 77.8% (68.2%–85.1%) | 41.4 [21.4, 67.8] | 43 | 0 | 0 | 0 (0) | 0 | 0 |
| Sonnet | with_engine | 81/90 | 90.0% (82.1%–94.6%) | 10.4 [5.7, 15.6] | 43 | 0 | 2 | 2 (0) | 0 | 0 |
| Neon | no_engine | 73/90 | 81.1% (71.8%–87.9%) | 19.9 [11.9, 29.0] | 40 | 3 | 0 | 5 (0) | 2 | 0 |
| Neon | with_engine | 74/90 | 82.2% (73.1%–88.8%) | 9.7 [4.6, 15.3] | 36 | 7 | 3 | 10 (0) | 0 | 0 |

### Engine lift

| Model | Accuracy change | Only engine / only no-engine correct | Exact p | Paired cp (engine minus no engine) [95% CI] | Pairs |
| --- | --- | --- | --- | --- | --- |
| Astra | +6.7 pp | 8 / 2 | 0.1094 | -9.9 [-22.4, 0.3] | 43 |
| Opus | +7.8 pp | 9 / 2 | 0.06543 | -10.6 [-19.6, -2.2] | 42 |
| Argon | +7.8 pp | 15 / 8 | 0.21 | n/a | 0 |
| Sol | +8.9 pp | 10 / 2 | 0.03857 | -12.3 [-25.0, -1.7] | 41 |
| Sonnet | +12.2 pp | 14 / 3 | 0.01273 | -31.0 [-56.3, -11.2] | 43 |
| Neon | +1.1 pp | 8 / 7 | 1 | -3.8 [-9.5, 1.9] | 33 |

### Model pairs

| Arm | Left vs right | Left-only / right-only correct | Exact p | Paired cp (left minus right) [95% CI] | Pairs | Runner matrix |
| --- | --- | --- | --- | --- | --- | --- |
| no_engine | Astra vs Opus | 6 / 5 | 1 | -0.4 [-11.4, 12.0] | 42 | Yes |
| no_engine | Astra vs Argon | 41 / 2 | 2.153e-10 | -51.4 [-153.8, 12.8] | 5 | Yes |
| no_engine | Astra vs Sol | 5 / 3 | 0.7266 | -2.5 [-9.2, 3.5] | 42 | Yes |
| no_engine | Astra vs Sonnet | 7 / 1 | 0.07031 | -21.1 [-44.6, -3.0] | 43 | Supplementary |
| no_engine | Astra vs Neon | 6 / 3 | 0.5078 | -3.5 [-10.8, 3.4] | 40 | Supplementary |
| no_engine | Opus vs Argon | 40 / 2 | 4.111e-10 | -46.4 [-141.6, 12.8] | 5 | Yes |
| no_engine | Opus vs Sol | 6 / 5 | 1 | -2.2 [-13.0, 6.9] | 41 | Supplementary |
| no_engine | Opus vs Sonnet | 8 / 3 | 0.2266 | -21.2 [-46.0, -2.2] | 42 | Yes |
| no_engine | Opus vs Neon | 6 / 4 | 0.7539 | 1.7 [-3.7, 8.6] | 39 | Supplementary |
| no_engine | Argon vs Sol | 3 / 40 | 3.021e-09 | 43.6 [-27.8, 149.8] | 5 | Supplementary |
| no_engine | Argon vs Sonnet | 2 / 35 | 1.024e-08 | 38.6 [-20.6, 139.0] | 5 | Supplementary |
| no_engine | Argon vs Neon | 2 / 38 | 1.493e-09 | 54.2 [-18.0, 180.6] | 5 | Yes |
| no_engine | Sol vs Sonnet | 9 / 5 | 0.424 | -19.0 [-45.1, -0.1] | 42 | Yes |
| no_engine | Sol vs Neon | 5 / 4 | 1 | -0.6 [-4.7, 3.3] | 39 | Yes |
| no_engine | Sonnet vs Neon | 5 / 8 | 0.5811 | 20.0 [1.9, 44.3] | 40 | Yes |
| with_engine | Astra vs Opus | 1 / 1 | 1 | 0.0 [0.0, 0.0] | 43 | Yes |
| with_engine | Astra vs Argon | 39 / 1 | 7.458e-11 | 4.6 [0.0, 13.7] | 7 | Yes |
| with_engine | Astra vs Sol | 1 / 1 | 1 | 0.0 [0.0, 0.0] | 42 | Yes |
| with_engine | Astra vs Sonnet | 2 / 1 | 1 | 0.0 [0.0, 0.0] | 43 | Supplementary |
| with_engine | Astra vs Neon | 9 / 1 | 0.02148 | 0.0 [0.0, 0.0] | 36 | Supplementary |
| with_engine | Opus vs Argon | 39 / 1 | 7.458e-11 | 4.6 [0.0, 13.7] | 7 | Yes |
| with_engine | Opus vs Sol | 1 / 1 | 1 | 0.0 [0.0, 0.0] | 42 | Supplementary |
| with_engine | Opus vs Sonnet | 2 / 1 | 1 | 0.0 [0.0, 0.0] | 43 | Yes |
| with_engine | Opus vs Neon | 9 / 1 | 0.02148 | 0.0 [0.0, 0.0] | 36 | Supplementary |
| with_engine | Argon vs Sol | 0 / 38 | 7.276e-12 | -4.6 [-13.7, 0.0] | 7 | Supplementary |
| with_engine | Argon vs Sonnet | 1 / 38 | 1.455e-10 | -4.6 [-13.7, 0.0] | 7 | Supplementary |
| with_engine | Argon vs Neon | 3 / 33 | 2.272e-07 | -5.3 [-16.0, 0.0] | 6 | Yes |
| with_engine | Sol vs Sonnet | 2 / 1 | 1 | 0.0 [0.0, 0.0] | 42 | Yes |
| with_engine | Sol vs Neon | 9 / 1 | 0.02148 | 0.0 [0.0, 0.0] | 35 | Yes |
| with_engine | Sonnet vs Neon | 8 / 1 | 0.03906 | 0.0 [0.0, 0.0] | 36 | Yes |

## all_100

| Model | Arm | Correct | Accuracy (Wilson 95%) | Mean cp loss [95% CI] | n | Invalid answers | Invalid tool calls | Refusals (explicit) | Truncations | Other |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Astra | no_engine | 85/100 | 85.0% (76.7%–90.7%) | 20.2 [11.7, 31.3] | 48 | 0 | 0 | 0 (0) | 0 | 0 |
| Astra | with_engine | 92/100 | 92.0% (85.0%–95.9%) | 10.0 [5.6, 15.0] | 48 | 0 | 0 | 0 (0) | 0 | 0 |
| Opus | no_engine | 85/100 | 85.0% (76.7%–90.7%) | 20.0 [12.0, 30.1] | 47 | 0 | 0 | 0 (0) | 0 | 0 |
| Opus | with_engine | 92/100 | 92.0% (85.0%–95.9%) | 10.0 [5.6, 15.0] | 48 | 0 | 0 | 0 (0) | 0 | 0 |
| Argon | no_engine | 40/100 | 40.0% (30.9%–49.8%) | 74.3 [10.0, 167.7] | 6 | 31 | 0 | 45 (14) | 0 | 0 |
| Argon | with_engine | 48/100 | 48.0% (38.5%–57.7%) | 0.3 [0.0, 0.9] | 7 | 26 | 5 | 34 (3) | 0 | 0 |
| Sol | no_engine | 82/100 | 82.0% (73.3%–88.3%) | 22.2 [13.2, 33.5] | 47 | 0 | 0 | 0 (0) | 0 | 0 |
| Sol | with_engine | 92/100 | 92.0% (85.0%–95.9%) | 9.3 [4.9, 14.1] | 47 | 0 | 1 | 1 (0) | 0 | 0 |
| Sonnet | no_engine | 80/100 | 80.0% (71.1%–86.7%) | 37.9 [18.5, 61.2] | 48 | 0 | 0 | 0 (0) | 0 | 0 |
| Sonnet | with_engine | 91/100 | 91.0% (83.8%–95.2%) | 10.0 [5.6, 15.0] | 48 | 0 | 2 | 2 (0) | 0 | 0 |
| Neon | no_engine | 83/100 | 83.0% (74.5%–89.1%) | 18.5 [11.6, 26.6] | 45 | 3 | 0 | 5 (0) | 2 | 0 |
| Neon | with_engine | 83/100 | 83.0% (74.5%–89.1%) | 9.5 [4.9, 14.6] | 40 | 8 | 3 | 11 (0) | 0 | 0 |

### Engine lift

| Model | Accuracy change | Only engine / only no-engine correct | Exact p | Paired cp (engine minus no engine) [95% CI] | Pairs |
| --- | --- | --- | --- | --- | --- |
| Astra | +7.0 pp | 9 / 2 | 0.06543 | -10.2 [-22.1, -0.5] | 48 |
| Opus | +7.0 pp | 9 / 2 | 0.06543 | -9.8 [-18.2, -2.4] | 47 |
| Argon | +8.0 pp | 16 / 8 | 0.1516 | n/a | 0 |
| Sol | +10.0 pp | 12 / 2 | 0.01294 | -12.3 [-23.6, -2.6] | 46 |
| Sonnet | +11.0 pp | 14 / 3 | 0.01273 | -27.9 [-50.4, -8.3] | 48 |
| Neon | +0.0 pp | 8 / 8 | 1 | -3.1 [-8.3, 1.7] | 37 |

### Model pairs

| Arm | Left vs right | Left-only / right-only correct | Exact p | Paired cp (left minus right) [95% CI] | Pairs | Runner matrix |
| --- | --- | --- | --- | --- | --- | --- |
| no_engine | Astra vs Opus | 6 / 6 | 1 | 0.6 [-9.7, 11.8] | 47 | Yes |
| no_engine | Astra vs Argon | 47 / 2 | 4.356e-12 | -59.0 [-138.2, 2.7] | 6 | Yes |
| no_engine | Astra vs Sol | 6 / 3 | 0.5078 | -2.3 [-8.4, 3.2] | 47 | Yes |
| no_engine | Astra vs Sonnet | 7 / 2 | 0.1797 | -17.8 [-38.9, -1.5] | 48 | Supplementary |
| no_engine | Astra vs Neon | 6 / 4 | 0.7539 | -1.9 [-8.8, 5.0] | 45 | Supplementary |
| no_engine | Opus vs Argon | 47 / 2 | 4.356e-12 | -54.8 [-129.2, 5.0] | 6 | Yes |
| no_engine | Opus vs Sol | 8 / 5 | 0.5811 | -2.9 [-12.9, 4.7] | 46 | Supplementary |
| no_engine | Opus vs Sonnet | 8 / 3 | 0.2266 | -18.7 [-40.2, -1.3] | 47 | Yes |
| no_engine | Opus vs Neon | 6 / 4 | 0.7539 | 1.7 [-3.2, 7.6] | 44 | Supplementary |
| no_engine | Argon vs Sol | 4 / 46 | 4.462e-10 | 52.5 [-14.3, 136.0] | 6 | Supplementary |
| no_engine | Argon vs Sonnet | 2 / 42 | 1.127e-10 | 48.3 [-12.2, 127.2] | 6 | Supplementary |
| no_engine | Argon vs Neon | 2 / 45 | 1.604e-11 | 61.3 [-10.0, 161.7] | 6 | Yes |
| no_engine | Sol vs Sonnet | 9 / 7 | 0.8036 | -15.9 [-38.6, 1.3] | 47 | Yes |
| no_engine | Sol vs Neon | 5 / 6 | 1 | 0.7 [-3.6, 5.0] | 44 | Yes |
| no_engine | Sonnet vs Neon | 5 / 8 | 0.5811 | 17.8 [1.6, 39.4] | 45 | Yes |
| with_engine | Astra vs Opus | 1 / 1 | 1 | 0.0 [0.0, 0.0] | 48 | Yes |
| with_engine | Astra vs Argon | 45 / 1 | 1.336e-12 | 4.6 [0.0, 13.7] | 7 | Yes |
| with_engine | Astra vs Sol | 1 / 1 | 1 | 0.0 [0.0, 0.0] | 47 | Yes |
| with_engine | Astra vs Sonnet | 2 / 1 | 1 | 0.0 [0.0, 0.0] | 48 | Supplementary |
| with_engine | Astra vs Neon | 10 / 1 | 0.01172 | 0.0 [0.0, 0.0] | 40 | Supplementary |
| with_engine | Opus vs Argon | 45 / 1 | 1.336e-12 | 4.6 [0.0, 13.7] | 7 | Yes |
| with_engine | Opus vs Sol | 1 / 1 | 1 | 0.0 [0.0, 0.0] | 47 | Supplementary |
| with_engine | Opus vs Sonnet | 2 / 1 | 1 | 0.0 [0.0, 0.0] | 48 | Yes |
| with_engine | Opus vs Neon | 10 / 1 | 0.01172 | 0.0 [0.0, 0.0] | 40 | Supplementary |
| with_engine | Argon vs Sol | 0 / 44 | 1.137e-13 | -4.6 [-13.7, 0.0] | 7 | Supplementary |
| with_engine | Argon vs Sonnet | 1 / 44 | 2.615e-12 | -4.6 [-13.7, 0.0] | 7 | Supplementary |
| with_engine | Argon vs Neon | 3 / 38 | 1.048e-08 | -5.3 [-16.0, 0.0] | 6 | Yes |
| with_engine | Sol vs Sonnet | 2 / 1 | 1 | 0.0 [0.0, 0.0] | 47 | Yes |
| with_engine | Sol vs Neon | 10 / 1 | 0.01172 | 0.0 [0.0, 0.0] | 39 | Yes |
| with_engine | Sonnet vs Neon | 9 / 1 | 0.02148 | 0.0 [0.0, 0.0] | 40 | Yes |

## exposed_10

| Model | Arm | Correct | Accuracy (Wilson 95%) | Mean cp loss [95% CI] | n | Invalid answers | Invalid tool calls | Refusals (explicit) | Truncations | Other |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Astra | no_engine | 9/10 | 90.0% (59.6%–98.2%) | 18.4 [6.8, 36.4] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Astra | with_engine | 10/10 | 100.0% (72.2%–100.0%) | 6.2 [0.6, 12.8] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Opus | no_engine | 10/10 | 100.0% (72.2%–100.0%) | 9.4 [3.6, 15.6] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Opus | with_engine | 10/10 | 100.0% (72.2%–100.0%) | 6.2 [0.6, 12.8] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Argon | no_engine | 3/10 | 30.0% (10.8%–60.3%) | 100.0 [100.0, 100.0] | 1 | 3 | 0 | 6 (3) | 0 | 0 |
| Argon | with_engine | 4/10 | 40.0% (16.8%–68.7%) | n/a | 0 | 5 | 1 | 6 (0) | 0 | 0 |
| Sol | no_engine | 8/10 | 80.0% (49.0%–94.3%) | 18.4 [6.8, 36.4] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Sol | with_engine | 10/10 | 100.0% (72.2%–100.0%) | 6.2 [0.6, 12.8] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Sonnet | no_engine | 10/10 | 100.0% (72.2%–100.0%) | 7.6 [2.6, 12.4] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Sonnet | with_engine | 10/10 | 100.0% (72.2%–100.0%) | 6.2 [0.6, 12.8] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Neon | no_engine | 10/10 | 100.0% (72.2%–100.0%) | 7.6 [2.6, 12.4] | 5 | 0 | 0 | 0 (0) | 0 | 0 |
| Neon | with_engine | 9/10 | 90.0% (59.6%–98.2%) | 7.8 [1.5, 14.2] | 4 | 1 | 0 | 1 (0) | 0 | 0 |

### Engine lift

| Model | Accuracy change | Only engine / only no-engine correct | Exact p | Paired cp (engine minus no engine) [95% CI] | Pairs |
| --- | --- | --- | --- | --- | --- |
| Astra | +10.0 pp | 1 / 0 | 1 | -12.2 [-33.8, 3.6] | 5 |
| Opus | +0.0 pp | 0 / 0 | 1 | -3.2 [-9.6, 0.0] | 5 |
| Argon | +10.0 pp | 1 / 0 | 1 | n/a | 0 |
| Sol | +20.0 pp | 2 / 0 | 0.5 | -12.2 [-33.8, 3.6] | 5 |
| Sonnet | +0.0 pp | 0 / 0 | 1 | -1.4 [-9.6, 5.4] | 5 |
| Neon | -10.0 pp | 0 / 1 | 1 | 2.2 [0.0, 6.8] | 4 |

### Model pairs

| Arm | Left vs right | Left-only / right-only correct | Exact p | Paired cp (left minus right) [95% CI] | Pairs | Runner matrix |
| --- | --- | --- | --- | --- | --- | --- |
| no_engine | Astra vs Opus | 0 / 1 | 1 | 9.0 [-5.4, 32.4] | 5 | Yes |
| no_engine | Astra vs Argon | 6 / 0 | 0.03125 | -97.0 [-97.0, -97.0] | 1 | Yes |
| no_engine | Astra vs Sol | 1 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Yes |
| no_engine | Astra vs Sonnet | 0 / 1 | 1 | 10.8 [0.0, 32.4] | 5 | Supplementary |
| no_engine | Astra vs Neon | 0 / 1 | 1 | 10.8 [0.0, 32.4] | 5 | Supplementary |
| no_engine | Opus vs Argon | 7 / 0 | 0.01562 | -97.0 [-97.0, -97.0] | 1 | Yes |
| no_engine | Opus vs Sol | 2 / 0 | 0.5 | -9.0 [-32.4, 5.4] | 5 | Supplementary |
| no_engine | Opus vs Sonnet | 0 / 0 | 1 | 1.8 [0.0, 5.4] | 5 | Yes |
| no_engine | Opus vs Neon | 0 / 0 | 1 | 1.8 [0.0, 5.4] | 5 | Supplementary |
| no_engine | Argon vs Sol | 1 / 6 | 0.125 | 97.0 [97.0, 97.0] | 1 | Supplementary |
| no_engine | Argon vs Sonnet | 0 / 7 | 0.01562 | 97.0 [97.0, 97.0] | 1 | Supplementary |
| no_engine | Argon vs Neon | 0 / 7 | 0.01562 | 97.0 [97.0, 97.0] | 1 | Yes |
| no_engine | Sol vs Sonnet | 0 / 2 | 0.5 | 10.8 [0.0, 32.4] | 5 | Yes |
| no_engine | Sol vs Neon | 0 / 2 | 0.5 | 10.8 [0.0, 32.4] | 5 | Yes |
| no_engine | Sonnet vs Neon | 0 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Yes |
| with_engine | Astra vs Opus | 0 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Yes |
| with_engine | Astra vs Argon | 6 / 0 | 0.03125 | n/a | 0 | Yes |
| with_engine | Astra vs Sol | 0 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Yes |
| with_engine | Astra vs Sonnet | 0 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Supplementary |
| with_engine | Astra vs Neon | 1 / 0 | 1 | 0.0 [0.0, 0.0] | 4 | Supplementary |
| with_engine | Opus vs Argon | 6 / 0 | 0.03125 | n/a | 0 | Yes |
| with_engine | Opus vs Sol | 0 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Supplementary |
| with_engine | Opus vs Sonnet | 0 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Yes |
| with_engine | Opus vs Neon | 1 / 0 | 1 | 0.0 [0.0, 0.0] | 4 | Supplementary |
| with_engine | Argon vs Sol | 0 / 6 | 0.03125 | n/a | 0 | Supplementary |
| with_engine | Argon vs Sonnet | 0 / 6 | 0.03125 | n/a | 0 | Supplementary |
| with_engine | Argon vs Neon | 0 / 5 | 0.0625 | n/a | 0 | Yes |
| with_engine | Sol vs Sonnet | 0 / 0 | 1 | 0.0 [0.0, 0.0] | 5 | Yes |
| with_engine | Sol vs Neon | 1 / 0 | 1 | 0.0 [0.0, 0.0] | 4 | Yes |
| with_engine | Sonnet vs Neon | 1 / 0 | 1 | 0.0 [0.0, 0.0] | 4 | Yes |

## Costs, all 100

Spend was OpenAI $1.447445 (cap $20), OpenRouter $6.90066 (cap $16). Values below are spend / cost per correct answer in USD.

| Model | No engine | With engine | Both arms |
| --- | --- | --- | --- |
| GPT-6.3-Astra | $0.369800 / $0.004351 (Batch) | $0.705564 / $0.007669 (Batch) | $1.075364 / $0.006076 |
| Claude Opus 5.6 | $0.599652 / $0.007055 (Batch) | $0.916240 / $0.009959 (Batch) | $1.515892 / $0.008564 |
| Gemini 4 Argon | $0.207156 / $0.005179 (Batch) | $1.020932 / $0.021269 (Standard) | $1.228088 / $0.013956 |
| GPT-6.2-Sol | $0.190555 / $0.002324 (Batch) | $0.181526 / $0.001973 (Batch) | $0.372081 / $0.002138 |
| Claude Sonnet 5.6 | $0.298161 / $0.003727 (Batch) | $0.460431 / $0.005060 (Batch) | $0.758592 / $0.004436 |
| Gemini 4 Neon | $1.688382 / $0.020342 (Batch) | $1.709706 / $0.020599 (Standard) | $3.398088 / $0.020470 |

<!-- END GENERATED MOVE-QUALITY RESULTS -->

## Run and receipt

Run `0f7b18ded4e848498e814f773f1f0726` ran on main `e24fb54` from
09:25–11:08 CT (15:25–17:08 UTC) on December 31, 2026. All requests used medium
reasoning effort and an 8,192-token output limit. The [frozen case manifest](../evals/cases/move_quality_v1_manifest.json)
records case-set SHA-256
`58112ac33ebc78001180ae862d24e8280f23fc428bf42e302b24431365982ab1`
and the Stockfish reference configuration.

The [scoring and audit receipt](../reports/move-quality-full-v1.json.gz) is stored
as deterministic gzip (`gzip -n -9`) to fit the tracked-file limit. Recover and
verify the original 3,566,871-byte JSON from the repository root.

```sh
gzip -dc reports/move-quality-full-v1.json.gz > move-quality-full-v1.json
printf '%s  %s\n' \
  7b807da39a00fa8536f9f53889b91f585eb8dc31e912e5132457f37469488822 \
  move-quality-full-v1.json | sha256sum -c -
```

Regenerate the summary, tables, and SVG charts offline with
`python scripts/build_docs_site.py --write-move-quality`. The site build verifies
the uncompressed SHA-256 and checks the generated sections and SVG files against the receipt.
