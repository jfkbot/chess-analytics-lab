# 0136. Live move-quality run plan

- Status: proposed, accepted on merge
- Date: 2026-12-30

## Decision

Freeze the live design anticipated by [ADR 0134](0134-offline-move-quality-eval.md).
Use one Chat Completions Batch API harness for both arms of every model.
There is no Codex CLI route. This decision authorizes no spending and
records no live results.

### Matrix and prices

Compare providers across each row and the two tiers down each column.
The rows name the models selected for this experiment.

| Tier | OpenAI | Anthropic | Google |
|---|---|---|---|
| Top | `gpt-6.3-astra` | Claude Opus 5.6 | Gemini 4 Argon |
| Mid | `gpt-6.2-sol` | Claude Sonnet 5.6 | Gemini 4 Neon |

Opus and Argon are price-matched at $4/$20 standard and $2/$10 Batch.
The top row does not represent each provider's absolute top model.
Anthropic's top model, Claude Fable 5.2, costs $8/$40 standard and
$4/$20 Batch.

The 2026-12-30 UTC price snapshot below gives USD per million input/output
tokens. Batch rates are 50% of standard. The sources are the
[OpenAI pricing table](https://developers.openai.com/api/docs/pricing)
and the supplied OpenRouter `GET /api/v1/models` catalog snapshot.
The offline checks use those recorded rates.

| Billing provider | Catalog ID | Submit model | Standard | Batch |
|---|---|---|---|---|
| OpenAI | `gpt-6.3-astra` | `gpt-6.3-astra` | $8/$40 | $4.00/$20.00 |
| OpenRouter | `anthropic/claude-opus-5.6:batch` | `anthropic/claude-opus-5.6` | $4/$20 | $2.00/$10.00 |
| OpenRouter | `google/gemini-4-argon:batch` | `google/gemini-4-argon` | $4/$20 | $2.00/$10.00 |
| OpenAI | `gpt-6.2-sol` | `gpt-6.2-sol` | $2/$10 | $1.00/$5.00 |
| OpenRouter | `anthropic/claude-sonnet-5.6:batch` | `anthropic/claude-sonnet-5.6` | $2/$10 | $1.00/$5.00 |
| OpenRouter | `google/gemini-4-neon:batch` | `google/gemini-4-neon` | $3/$15 | $1.50/$7.50 |

Every request, including follow-ups, uses medium reasoning effort and a
2,048-token output cap. OpenRouter uses `"reasoning":{"effort":"medium"}`
and `"max_tokens":2048`. OpenAI uses `"reasoning_effort":"medium"` and
`"max_completion_tokens":2048`.

### Frozen positions and arms

Load the [manifest](../../evals/cases/move_quality_v1_manifest.json) and
check case, reference and instruction hashes before quoting. For the
pilot, take the lowest ID in each phase and difficulty stratum, then the
lowest unused candidate question (`mq_002`). In ID order the ten cases are
`mq_001`, `mq_002`, `mq_012`, `mq_023`, `mq_034`, `mq_045`, `mq_056`,
`mq_067`, `mq_079`, `mq_090`. This gives five `best_move` and five
`evaluate_candidate` questions across all nine strata. The full run uses
all 100 positions. Identify the ten pilot positions as previously exposed
after any live pilot. Never tune on them or claim an untouched full set.

Each model gets the frozen question and the same arm-specific instructions
from [move_quality.py](../../src/chess_analytics/analyst/move_quality.py).

- `no_engine` uses `NO_ENGINE_INSTRUCTIONS` in one batch without tools.
- `with_engine` uses `WITH_ENGINE_INSTRUCTIONS`. Round one includes all
  positions and the schemas for `evaluate_position` and
  `compare_candidate_moves`. Validate arguments and run up to four tool
  calls per response through the isolated checked worker and
  [engine.py](../../src/chess_analytics/analyst/engine.py). Append the
  assistant calls and matching tool results to the history. Submit only
  waiting positions in the next batch. Stop at four rounds on both APIs.
  A request for more tools at that limit counts as a refusal.

The checked tools provide depth-limited evidence. Their after-move scores
can differ from the frozen root scores used for grading.

### Batch transports

The [OpenRouter quickstart](https://openrouter.ai/docs/batch-quickstart)
specifies a streamed request body. The `:batch` suffix exposes catalog
pricing. Strip it for submission. Never send that slug to synchronous
`/api/v1/chat/completions`. Use `$OPENROUTER_API_KEY` for
`POST https://openrouter.ai/api/v1/batches`. Serialize
`"endpoint":"/v1/chat/completions"` and the base `model` before
`requests` to avoid HTTP 400. Each request carries `custom_id` and
`body`. Poll `GET /api/v1/batches/{id}` until `completed`, `failed`,
`expired` or `cancelled`. Read inline `batch.results` or follow
`next_cursor` on [paginated results](https://openrouter.ai/docs/guides/features/batch-api/pagination)
at `GET /api/v1/batches/{id}/results`. Prefer batch `usage.cost`,
then row `usage.cost`, then checked token rates.

The [OpenAI Batch guide](https://developers.openai.com/api/docs/guides/batch)
uses `$OPENAI_API_KEY` and a JSONL file. Each line has this shape.

```json
{"custom_id":"mq_001","method":"POST","url":"/v1/chat/completions","body":{"model":"gpt-6.3-astra","messages":[{"role":"user","content":"..."}],"reasoning_effort":"medium","max_completion_tokens":2048}}
```

Upload multipart with `purpose="batch"` to
`POST https://api.openai.com/v1/files`. Create the job at
`POST https://api.openai.com/v1/batches` with
`{"input_file_id":"...","endpoint":"/v1/chat/completions","completion_window":"24h"}`.
Poll `GET https://api.openai.com/v1/batches/{id}` until a terminal status.
Download JSONL from `GET https://api.openai.com/v1/files/{output_file_id}/content`
and read the error file when present. Price `usage.prompt_tokens` and
`usage.completion_tokens` at the checked OpenAI Batch rates. On both APIs
match rows by `custom_id` regardless of result order.

### Spending and failure handling

[ADR 0089](0089-llm-quality-evaluation.md) applies. Require personal
configuration, recorded acknowledgement and written approval of finite
positive caps for this run before enabling `--live`. Credits confer no
permission. OpenAI bills directly outside the $50/month OpenRouter cap.
Check remaining monthly allowance separately. Never pool the two budgets.

| Scope | OpenRouter | OpenAI |
|---|---|---|
| Pilot hard cap | $3.00 | $2.00 |
| Pilot preflight estimate | $2.2893 | $1.7610 |
| Full planning range, pending pilot usage | ~$17–23 | ~$15–18 |
| Full preflight at frozen rates | $22.893 | $17.61 |

The full run requires its own written per-provider cap approval. On run
day fetch the public OpenRouter catalog and confirm the OpenAI Batch rates
against the official table. Record `price_checked_utc_date` in UTC. If
the OpenAI rates changed, stop and update the snapshot before running.

Preflight assumes 1,500 prompt and 2,048 completion tokens per call,
one round without tools and two expected rounds with tools. Multiply each
token budget by its per-million rate, divide by one million and sum by
billing provider. Refuse the entire run before reading keys if either
estimate exceeds its cap. Read only the selected providers' keys.

Serialize batches. Before each submission reserve at least the planning
allowance for each waiting case. Increase the input allowance to the
serialized request body byte length plus 128 when larger. Stop that
provider with `stopped_by_cap: true` if known spend reaches the cap or
adding the reservation would exceed it. Reconcile before another send.
An accepted job can incur charges before usage is available. The local
guard controls submissions and cannot cancel an unexpected billed overrun.
Record any overrun and halt that provider. Retain unknown reservations and
stop on transport failure, incomplete results or unknown billing. If a batch
ends `failed`, `expired` or `cancelled` and the results fetch returns a
non-2xx response, record `batch_<status>` and the results HTTP status rather
than a generic transport failure. Never retry automatically.

### Receipts and comparisons

Write a new JSON receipt with the run ID, evidence kind, hashes, selected
case IDs, model and catalog IDs, `provider` (`openrouter` or `openai`),
`api_harness` (`batch_api`), dated prices, settings and batch IDs. Record
token counts and estimated and actual USD per model and provider, caps,
`stopped_by_cap`, failures and scored rows. Keep dry runs, fixtures,
replay scores and live runs separate.

Use the ADR 0134 scorer and Wilson 95% intervals for each defined rate.
For complete arms pair correctness by case ID. Use the exact two-sided
sign test on discordant pairs from [ADR 0090](0090-live-eval-scorer-runner-stats.md).
Compare arms within model and compare models within arm across each row
and down each column. Instruction hashes must match within an arm.
Keep partial rows and withhold comparisons involving incomplete arms.
