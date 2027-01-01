# 0140. Move-quality v2 live evaluation plan

- Status: proposed, accepted on merge
- Date: 2026-12-31

## Decision

Compare **13 models on 396 new positions** to measure accuracy, engine
lift by price tier and repeatability. Build alongside v1, preserving its
scripts, prompts, hashes and receipts. This decision authorizes no spending.

The [December 31 v1 run](../MOVE_QUALITY_RESULTS.md) cost $8.35. Among the
five highest no-engine scores on `unexposed_90`, the smallest unadjusted
paired p was 0.0703. The ten pairs disagreed on correctness 104 times in
900 comparisons. Use **q = 104/900** as the planning discordance.

### Power and holdout

The primary comparison is Astra versus Opus without tools. Assume independent
cases and an accuracy gap of five percentage points. Let
`D ~ Binomial(n, q)` and `K | D=d ~ Binomial(d, (1 + 0.05/q)/2)`.
Sum the joint probabilities where the exact two-sided McNemar p-value
`min(1, 2 × P[Binomial(d, 0.5) ≤ min(K, d−K)])` is at most α = 0.05
([ADR 0138](0138-move-quality-pilot-recovery.md)). Power rises from 18.6%
at 90 to 79.4% at 378 and **81.5% at 396**, clearing 80% with balanced
bands. At q = 0.15 it falls to 69.8%. Shared games can reduce effective
sample size. This calculation covers neither subgroups nor adjusted tests.

Reuse the [v1 builder](../../scripts/build_move_quality_v1_cases.py) rules
for the four [PGN fixtures](../../evals/cases/move_quality_v1_manifest.json),
including illegal-game skips, candidate selection and continuations to ply
80. Deduplicate by the first four FEN fields and exclude all 100 v1 keys.
At `5992440` this leaves 6,869 positions and at least 92 games in each of
the nine [ADR 0134](0134-offline-move-quality-eval.md) bands.

- **Phase.** Endgame takes precedence at ≤10 non-kings or ≤12 without
  queens. Otherwise opening runs through ply 20, then middlegame.
- **Complexity.** Hard means in check, ≥3 legal captures or ≤6 legal moves.
  Of the rest, easy means ply ≤10 or a material gap ≥5 pawns. All others
  are medium. These labels are proxies.
- **Sampling.** In each phase × complexity band take the first 44 by
  SHA-256 of the FEN key, skipping repeated games (fixture, game index)
  within each band. This selects 396 positions from 128 games.
  Alternate `best_move` and `evaluate_candidate`, 22 each. Freeze the first
  two per band (18 cases) for three passes per configuration and arm.
  Run two extra passes after the main pass without response reuse. Report
  the three subset accuracies, sample standard deviation and fraction
  switching correctness. Only pass one enters the main comparisons.

Keep the [v1 reference procedure](../../scripts/reference_move_quality_v1.py)
with pinned Stockfish 16, direct UCI depth 12, one thread, 16 MB hash
cleared per search, MultiPV up to 64, missing moves searched separately
and two matching sessions. Before any calls freeze IDs, source games,
continuations, bands, repeat IDs and settings in
`evals/cases/move_quality_v2_manifest.json`. Verify SHA-256 for fixtures,
case file, canonical set, reference, engine pin, unchanged arm instructions
and run plan before quoting, resuming or scoring.

### Grid and gross cost estimate

Use the supplied 2026-12-31 [OpenRouter catalog](https://openrouter.ai/api/v1/models)
snapshot `.openrouter-models.json`, SHA-256
`32b4d01f829e095b812aed873fdbe6ac5d6b0a9cba89f28c2e1e79dc65b28dc4`.
Prices are USD per million input/output tokens. Strip `:batch` on submission.
Send OpenAI directly to Responses Batch, also stripping `openai/`. Its
OpenRouter prices are references only. Use OpenRouter Chat Completions
Batch for the rest except Google's engine arm, which uses the base ID
and synchronous rates in parentheses per [ADR 0139](0139-google-tool-schema-and-output-budget.md).

| Catalog ID | Tier | Context tokens | Input/output | v1 usage proxy | Both arms USD |
|---|---|---:|---|---|---:|
| `openai/gpt-6.3-astra:batch` | Flagship | 1,050,000 | 4/20 | Astra | 4.646 |
| `openai/gpt-6.2-sol:batch` | Mid | 1,050,000 | 1/5 | Sol | 1.607 |
| `openai/gpt-6-luna:batch` | Small | 1,050,000 | 0.05/0.25 | Sol, three efforts | 0.288 |
| `anthropic/claude-opus-5.6:batch` | Flagship | 1,000,000 | 2/10 | Opus | 6.549 |
| `anthropic/claude-sonnet-5.6:batch` | Mid | 1,000,000 | 1/5 | Sonnet | 3.277 |
| `anthropic/claude-haiku-5.5:batch` | Small | 1,000,000 | 0.05/0.25 | Sonnet | 0.164 |
| `google/gemini-4-argon:batch` | Flagship | 1,048,576 | 2/10 (4/20) | Argon | 5.305 |
| `google/gemini-3.8-flash:batch` | Mid | 1,048,576 | 0.375/1.875 (0.825/4.125) | Neon | 3.855 |
| `google/gemini-3.1-flash-lite:batch` | Small | 1,048,576 | 0.125/0.75 (0.25/1.5) | Neon | 1.414 |
| `moonshotai/kimi-k3.1-pro:batch` | Open mid | 1,048,576 | 0.372/5.583 | Router mean | 3.440 |
| `meta/muse-glimmer-30b:batch` | Open small | 131,072 | 0.24/0.96 | Router mean | 0.796 |
| `deepseek/deepseek-v4.1-flash-1214:batch` | Open small | 1,048,576 | 0.05/0.15 | Router mean | 0.139 |
| `qwen/qwen4-35b-a3b:batch` | Open small | 1,048,576 | 0.03/0.18 | Router mean | 0.132 |

Compare tiers within each provider and providers within each tier
([ADR 0136](0136-live-move-quality-run-plan.md)). Price two million input
and one million output tokens at Batch rates for every lineup, including
open weights (`is_open_weight=true`). Small costs under $2, mid $2 to
under $10 and flagship $10 or more. Match each open model to the nearest
closed no-engine price by ratio within 1.5×, retaining ties. Kimi pairs
with Sol and Sonnet, Muse with Flash Lite, DeepSeek and Qwen with Luna and Haiku.

Use **low** reasoning effort across all 13 models. DeepSeek, Qwen and
Kimi lack medium in the snapshot. Sweep Luna on identical inputs at low,
medium and high ($0.080, $0.080 and $0.128), counting low once.
Keep `no_engine` tool-free and `with_engine` limited to v1's checked
`evaluate_position` and `compare_candidate_moves`, four calls per response,
four rounds and 8,192 output tokens per request. With 432 trials per arm
(396 + 2 × 18), 15 configurations give 12,960 initial requests and
**19,440 planned** at two engine rounds (32,400 at four, before recovery).

From the [v1 receipt](../../reports/move-quality-full-v1.json.gz)
`0f7b18ded4e848498e814f773f1f0726`, sum `batches[].prompt_tokens` and
`completion_tokens` across all rounds and failures per 100 cases. Router
mean averages the four v1 OpenRouter models. Use v1 medium usage for low
and medium, doubling completion tokens for high. Each arm costs an estimated
`4.32 × (input × input rate + output × output rate) / 1,000,000`.

| Tokens per 100 | No engine in/out | With engine in/out |
|---|---:|---:|
| Astra | 15,015 / 15,487 | 135,191 / 8,240 |
| Sol | 15,015 / 35,108 | 138,536 / 8,598 |
| Opus | 19,946 / 55,976 | 288,725 / 33,879 |
| Sonnet | 19,946 / 55,643 | 283,481 / 35,390 |
| Argon | 18,448 / 17,026 | 188,643 / 13,318 |
| Neon | 18,448 / 221,428 | 239,887 / 66,003 |

Repeating 36 cases would cost an estimated $27.16 on OpenRouter. Cutting
to 18 keeps both estimates below 85% of their hard caps. Unrounded rows
give **OpenAI $6.54 of $10** and **OpenRouter $25.07 of $30**. Actual
token use can vary, especially on new models and follow-ups.

### Follow-up build contract

- Add `scripts/build_move_quality_v2_cases.py`, `scripts/reference_move_quality_v2.py`,
  `scripts/run_move_quality_live_v2.py` and `scripts/score_move_quality_v2.py`
  with new modules and versioned artifacts. Keep v1 flags including
  `--live`, `--acknowledge-personal-account`, `--openrouter-cap-usd`,
  `--openai-cap-usd`, `--openai-price-checked-utc-date`, `--output`, `--resume`,
  `--model`, `--models`, `--offline-prices`, `--pilot` and `--pilot-fresh`.
  Any pilot uses separate cases and counts against the caps. None is planned.
- Default to `--dry-run`, mutually exclusive with `--live`. Print request
  counts, estimated costs and largest reservations from frozen prices
  without network or credential access.
- Require [ADR 0089](0089-llm-quality-evaluation.md) personal configuration,
  recorded acknowledgement, written finite positive caps and same-day UTC
  checks of direct OpenAI and OpenRouter prices. Reject drift, missing
  controls or caps above $10/$30 respectively. Enforce one ledger per
  provider across all models, arms, repeats, subsets, pilots and resumes.
- Reuse v1 reservations. Split batches into at most 16 requests, shrinking
  to fit. Before each batch or sync call require settled spend plus pending
  and unknown reservations plus the new maximum ≤ cap. Reserve
  `max(1500, serialized body bytes + 128)` input and 8,192 output per
  request at applicable rates. Reconcile usage, retain unknowns and stop
  that provider on uncertain billing or insufficient funds. Never retry
  POSTs. Checkpoint attempts by model, effort, arm, pass, case and round.
  Preserve failures, usage, costs and partial receipts in new output paths.
- Test offline with PGN, reference, replay and mocked provider fixtures.
  Cover disjointness, quotas, hash drift, v1 reproduction, dry-run isolation,
  pricing, cap stops, resume without duplicate charges, parser failures,
  pairing, repeat counts and interval calculations.

### Scoring and results

Report in-tolerance accuracy with Wilson 95% intervals by model, arm,
band and question type under ADR 0134's 50 cp rubric. Keep illegal moves
and failed answers as misses. Beside accuracy show counts and rates for
format errors, explicit refusals, timeouts, truncations and tool errors
over all submitted cases. Cost per correct divides gross arm spend including
failures by correct answers for the same pass. Show zero denominators as n/a.

Pair only complete arms by case ID with matching freezes. Report discordant
counts and exact two-sided McNemar p-values. Apply Holm at 0.05 to one
secondary family covering all remaining baseline model pairs within arm,
engine lifts per configuration and Luna effort pairs within arm. Report
raw and adjusted p-values. Average paired accuracy changes (with minus
without engine) equally across baseline models per tier and flag Google's
transport change.

Average centipawn loss on legal, non-mate best-move answers after clipping
at 1,000 cp. Show eligible counts and use jointly scorable pairs for gaps.
Give paired 95% percentile bootstrap intervals for accuracy gaps, lift and
cp loss using 2,000 source-game resamples, seed 20261018, keeping positions
and configurations together. Describe incomplete arms separately.

Start `docs/MOVE_QUALITY_V2_RESULTS.md` with **Key findings**, uncertainty
and reliability. Follow with the cost versus accuracy Pareto frontier,
accuracy by difficulty band per tier, open versus closed at matched price,
effort-scaling curve, engine-lift slope chart by tier and reliability bars.
Close with methods, synthetic continuation and depth limits, failure and
spend tables, hashes and receipt reproduction. Separate fixtures, replay
and live evidence. Limit conclusions to the measured holdout.
