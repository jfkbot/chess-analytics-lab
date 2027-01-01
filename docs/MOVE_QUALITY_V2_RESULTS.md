# Move-quality v2

## Key findings

Live accuracy, uncertainty, reliability and spend are pending. The offline
freeze contains 396 positions from 128 source games. It also identifies 18
positions for repeatability. The v1 receipt supplies usage proxies for the
v2 cost estimate. Fixture and replay scores describe the harness.

The [run plan](adr/0140-move-quality-v2.md) specifies the primary comparison
between Astra and Opus without engine access. The scorer reports the paired
accuracy gap and its interval, discordant counts, and the exact two-sided
McNemar p-value. Wilson 95% intervals accompany individual accuracies.

## Cost and accuracy

Use the scorecard's `cost_accuracy_frontier` for the Pareto plot. Plot gross
first-pass arm spend against in-tolerance accuracy, with Wilson intervals.
The arm records also give cost per correct and identify Batch or synchronous
pricing. Spend includes submitted failures.

## Difficulty bands and price tiers

Each model and arm has nine `bands` rows and two `question_types` rows with
counts and Wilson intervals. Compare models within each tier on the same
band. The phase and complexity labels serve as proxies.

## Open and closed models at matched prices

The scorer's `price_matches` records the nearest closed no-engine prices by
ratio, including ties within 1.5×. The price basis is two million input tokens
and one million output tokens at Batch rates. Use the corresponding complete
no-engine arms and paired rows for accuracy gaps and uncertainty.

## Reasoning effort

Plot Luna's low, medium and high first-pass accuracy by arm with Wilson
intervals. The results use identical cases and count the low configuration
once. The repeatability section gives each repeat-subset accuracy, its sample
standard deviation and the fraction of cases that switch correctness.

## Engine lift by tier

Use each low-effort configuration's two accuracy endpoints for the slope
chart, grouped by tier. The scorecard averages paired changes equally over
the complete baseline model pairs within each tier and lists those models.
Google's slopes combine engine access and a change to synchronous transport.
The paired interval resamples source games.

## Reliability and spend

Use `failure_rates` for bars showing format errors, explicit refusals,
timeouts, truncations and tool errors as shares of all submitted cases.
Categories can overlap. Report incomplete arms separately. The scorecard
has gross and known spend, unresolved reservations, and cost per correct for
each pass. Null values represent unavailable estimates or zero denominators.

## Methods and reproduction

The [manifest](../evals/cases/move_quality_v2_manifest.json) records fixture,
case, reference, instruction, price catalog and run-plan hashes. Cases reuse
the v1 legal PGN walk, including deterministic synthetic continuations
through ply 80. The four-field FEN key excludes overlap with v1. Within each
band, each source game contributes at most one position. Games can recur
across bands. Neither synthetic continuations nor a depth-12 search support
population or ground-truth claims.

The OpenRouter catalog bytes hashed in ADR 0140 were unavailable for the
freeze. The implementation used the operator-supplied December 31, 2026
snapshot. All 13 Batch IDs and the three Google synchronous IDs matched the
ADR's token rates and met its context limits. The operator-supplied January 1,
2027 snapshot refreshed both Gemini 3.8 Flash entries. Batch rates are
$0.75 input and $3.75 output per million tokens. Synchronous rates are
$1.65 input and $8.25 output per million tokens. The manifest pins the
filtered catalog at SHA-256
`9073094e63f0e1c0b8c9f9ae0fa0269ad6eb880ba2490b42527d1152a2686297`.
[Filtered catalog snapshot](../evals/move_quality_v2/openrouter_catalog.json)

The [v1 50 cp rubric](adr/0134-offline-move-quality-eval.md#metrics) counts
illegal moves and failed answers as misses. The scorer clips centipawn loss
at 1,000 cp and computes loss gaps only where both answers are legal,
non-mate best-move answers. Only pass one enters the main comparisons.
The exact McNemar test and Wilson intervals assume independent positions.
Positions from the same game can be correlated, so those measures can
overstate precision. Paired intervals use 2,000 source-game resamples with
seed 20261018 to account for clustering by game.
The secondary family covers baseline within-arm pairs, engine lifts and
Luna effort pairs, with Holm adjustment at 0.05. Missing comparisons retain
their family slots.

### Offline quote and scoring

```sh
uv run --locked --offline python scripts/run_move_quality_live_v2.py \
  --dry-run --openrouter-cap-usd 34 --openai-cap-usd 10

uv run --locked --offline python scripts/score_move_quality_v2.py work/receipt.json
```

For a holdout receipt, add `--charts work/move-quality-v2-charts.json` to
export a Vega-Lite specification with the six report views and embedded
scorecard data.

Dry-run is the default. It reads the checked-in filtered OpenRouter catalog
and prints planned request counts, gross usage estimates, their shares of
any supplied caps and the largest initial reservations. The full grid
estimates $28.9251 on OpenRouter (85.07% of the $34 cap, just above the
85% planning target) and $6.5413 on OpenAI (65.41% of the $10 cap). Later tool histories
can increase reservations. Repeat `--model` or pass a comma-separated list
with `--models` to quote a subset. Both pilot flags use separate disjoint
ten-position scopes with no extra passes.

Rebuild the case manifest and compare two fresh reference sessions offline.

```sh
uv run --locked --offline python scripts/build_move_quality_v2_cases.py
uv run --locked --offline python scripts/reference_move_quality_v2.py \
  --check --engine /path/to/pinned/stockfish
```

Use `--write` to generate the reference and seal the manifest after a rebuild.
The reference file's generation time is excluded from the session comparison.

### Live controls and resuming

An authorized run needs the [checked local engine and analytical snapshot
setup](ENGINE.md), written finite positive caps and dedicated personal provider
keys. Put the approval and pricing check in the ignored
`work/move-quality-v2-personal.json`. This example uses the approved $34
OpenRouter ceiling and the ADR's OpenAI rates and ceiling. Replace the date
with the actual UTC check date before a live run.

```json
{
  "personal_account_acknowledged": true,
  "providers": {
    "openai": {
      "written_cap_usd": "10",
      "price_checked_utc_date": "2026-12-31",
      "batch_usd_per_million": {
        "gpt-6.3-astra": ["4", "20"],
        "gpt-6.2-sol": ["1", "5"],
        "gpt-6-luna": ["0.05", "0.25"]
      }
    },
    "openrouter": {"written_cap_usd": "34"}
  }
}
```

Supply keys through `CHESSLAB_MOVE_QUALITY_V2_OPENAI_API_KEY` and
`CHESSLAB_MOVE_QUALITY_V2_OPENROUTER_API_KEY`. Pass `--live`,
`--acknowledge-personal-account`, the matching provider caps and both
`--openai-price-checked-utc-date` and `--openrouter-price-checked-utc-date` for
the providers in the ledger. Confirm the direct OpenAI Batch rates before
recording them. The live preflight checks the OpenRouter catalog on the
specified UTC day. ADR 0140 authorizes no spending.
New submissions pause if pricing becomes stale at the next UTC date.

Each invocation checkpoints to a new output path, by default
`work/move-quality-v2-<id>.json`. Continue with `--resume <latest-receipt>`
and the same written caps for prior providers. Resume inherits the source
receipt's model selection and scope. Select a new scope on the same ledger
with `--holdout`, `--pilot` or `--pilot-fresh`. Keep the receipt, lock and
successor files in their original location with
`work/move-quality-v2-ledger.json`. The runner recovers
confirmed Batch IDs with GET. A submission rejected with HTTP 401, 402 or
429 releases its reservation, records a zero-charge attempt and pauses the
provider. Explicit resume checkpoints a new submission at the pending round
with its saved history when replayable. Unknown billing retains the
reservation and blocks new submissions for that provider. Earlier pilot,
repeat and subset spend stays on the ledger.
Use `--scope` with the scorer to inspect earlier scopes separately.
