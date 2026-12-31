# 0138. Move-quality pilot recovery

- Status: proposed, accepted on merge
- Date: 2026-12-30

## Pilot evidence

The ADR 0136 pilot stopped early. The operator reported these observations
from the pilot receipt and read-only result recovery.

- Astra's OpenAI `with_engine` batch returned ten HTTP 400 responses. Chat
  Completions rejected function tools combined with the requested
  `reasoning_effort`. The error-file rows had no usage. The batch reported
  zero input and output tokens, while the runner carried $0.494708 as an
  unknown reservation.
- Opus's OpenRouter `no_engine` batch was accepted. The first status GET
  failed about one second after submission. The receipt recorded
  `transport_or_result_failure` without the exception class or HTTP status.
  The batch later completed and its results were recovered read-only.
- Opus answered `mq_012` with valid JSON, a blank line and prose. Whole-content
  parsing turned it into an `invalid_answer` refusal.
- The fresh worktree lacked the pinned local Stockfish setup and analytical
  snapshot required by the checked worker.

The historical receipts and frozen scoring inputs retain their original
contents. This change was checked with offline HTTP fixtures.

## Request and billing changes

Both OpenAI arms use Responses Batch. The Batch JSONL, function-calling and
reasoning contracts supplied for this change use the following shapes.
[Batch guide](https://developers.openai.com/api/docs/guides/batch) ·
[Function calling](https://developers.openai.com/api/docs/guides/function-calling) ·
[Reasoning](https://developers.openai.com/api/docs/guides/reasoning)

```json
{"custom_id":"mq_001","method":"POST","url":"/v1/responses","body":{"model":"gpt-6.3-astra","input":[{"role":"system","content":"…"},{"role":"user","content":"…"}],"reasoning":{"effort":"medium"},"max_output_tokens":2048,"store":false,"include":["reasoning.encrypted_content"]}}
```

The file still uploads with purpose `batch`. Batch creation sends
`{"input_file_id":"…","endpoint":"/v1/responses","completion_window":"24h"}`.
The engine arm adds flat `{"type":"function","name":"…","description":"…",
"parameters":{…},"strict":false}` tools. The existing schemas have optional
properties, so the runner explicitly sets `strict: false` and validates
arguments locally. OpenRouter keeps its Chat Completions wire format,
including nested tools, `messages`, `reasoning.effort` and `max_tokens`.

Responses return `function_call` items with `call_id`, `name` and a JSON string
in `arguments`. Message items contain `output_text` or `refusal` parts.
Follow-ups retain the original input and append every output item in order,
including encrypted reasoning, followed by
`{"type":"function_call_output","call_id":"…","output":"…"}` for each checked
result. Item-level `status` is stripped conservatively during replay. Each
new request keeps `store: false` and requests `reasoning.encrypted_content`.
The history is replayed across batches without `previous_response_id`.
The four-call and four-round limits and the no-engine tool failure rule
apply to both providers.

Reconcile each request at the returned usage. Responses use
`usage.input_tokens` and `usage.output_tokens`. A row with a non-2xx status or
an error object and absent usage settles at zero tokens and zero USD. When
all rows settle, the batch releases its entire reservation. When some row
usage is missing and all rows are accounted for, use valid OpenAI batch token
totals that cover the known tokens. OpenRouter still prefers its whole batch
bill, then row cost and then token rates. Unknown billing retains the
reservation and stops new submissions for that provider. A missing result
also stops scoring the affected arm as complete. Dry-run estimates and
per-submit reservations use the serialized body size plus 128 bytes with
a floor of 1,500 input tokens. The estimate uses the initial engine body for
both expected engine rounds. Actual follow-up reservations include the
conversation history.

## Recovery and parsing

`--resume` uses the source receipt's cases and model scope with the same live
acknowledgement, pricing and per-provider caps. The output is a new receipt
with the source path and SHA-256. The runner fetches each stored batch ID
and rebuilds scoring and any tool history from its results. It never
submits a batch with a stored ID. Each new submission passes the cap check
with earlier charges counted against the cumulative cap. A checkpoint
without a batch ID can represent an interrupted submission. It retains
its reservation and blocks new submissions for that provider, as does any
other unresolved billing.
Recovery depends on provider result availability and the checked local setup.
New receipts record the analytical snapshot ID for subsequent resumes.

Status and result GETs retry 429, 5xx and transient I/O failures with up to
six retries and waits of 1, 2, 4, 8, 16 and 16 seconds. POSTs get one attempt.
Terminal transport failures record the exception class and HTTP status
when present. If the old Astra batch is recovered with all ten 400 rows,
those cases are scored as request failures at zero cost and that batch is
never submitted again.

The parser rule was decided **after seeing pilot output**. Both providers
first parse the entire content. If it is a JSON object, apply the existing
status and scoring-field handling. Otherwise scan left to right for the
first complete top-level brace-delimited object that parses and validates.
The scan respects quoted strings and escapes. An answer requires status
`answered` or `refused`. An extracted `answered` object also requires a UCI
move or a Boolean `acceptable` for the corresponding question type.
Recovered trailing prose, leading prose or fenced JSON is labeled
`json_with_extra_text`. Content with no qualifying object remains an
`invalid_answer` refusal.

## Pilot cases and full-run inference

The 10-case pilot only checks the pipeline and calibrates cost. It is never
used to rank models. `--pilot` preserves the original exposed IDs
`mq_001`, `mq_002`, `mq_012`, `mq_023`, `mq_034`, `mq_045`, `mq_056`,
`mq_067`, `mq_079` and `mq_090`. `--pilot-fresh` uses
`mq_003`, `mq_004`, `mq_013`, `mq_024`, `mq_035`, `mq_046`, `mq_057`,
`mq_068`, `mq_080` and `mq_091`. After excluding the exposed IDs, apply
the same rule as ADR 0136. Select the lowest remaining ID in each phase and
difficulty stratum, then the lowest unused candidate question. Both pilot
sets use the same caps.

Use the existing 100 frozen cases for the full run with no new freeze.
Report headline metrics and paired comparisons for both the full set of
100 and the 90 cases unexposed at this decision. The unexposed 90 are the
primary headline. Report metrics for the exposed ten separately. Costs
cover the full submitted arm because batch billing can lack case-level costs.
Any further case inspection that informs tuning before the full comparison
requires recording the additional exposure and revisiting the headline set.

Use each model's existing Wilson 95% intervals for rates. Pair in-tolerance
results by case ID and use the existing exact two-sided sign test on
discordant pairs (McNemar). Keep the ADR 0136 comparison matrix and compare
complete arms. For centipawn loss, pair cases with a numeric loss in both
arms, clip each loss at 1,000 cp and compute the mean of the paired
differences. Resample the paired differences with replacement 2,000 times
with seed 20261018. The 2.5th and 97.5th percentile bounds give the paired
bootstrap 95% interval. Report the number of eligible pairs because these
intervals condition on both arms supplying a scorable best move.
[Metrics](../METRICS.md) · [ADR 0090](0090-live-eval-scorer-runner-stats.md)

For planning, assume independent case pairs, two-sided alpha 0.05 and 80%
power for a single comparison. Let the in-tolerance discordance rate be
`q = 0.30` and the marginal rate difference be `delta`. Under this
assumption the discordant count is `D ~ Binomial(n, q)`. The number favoring
the better model is `K | D=d ~ Binomial(d, (1 + delta/q)/2)`. The minimum
detectable difference solves
`sum_d P(D=d) * P(2 * P(Binomial(d, 0.5) <= min(K, d-K)) <= 0.05 | D=d) = 0.80`.
Summing the binomial probabilities yields roughly **16.7 percentage points**
at n=90 and **15.9 points** at n=100.

For paired loss, assume the standard deviation of the clipped paired
differences is 100 cp. The normal planning approximation for the minimum
detectable mean difference is
`(z_0.975 + z_0.80) * 100 / sqrt(n)`. It gives **29.5 cp** at n=90 and
**28.0 cp** at n=100 if all pairs provide losses. With only 45 or 50
eligible best-move pairs, those thresholds rise to **41.8 cp** and
**39.6 cp**, respectively, and further exclusions reduce power. These are
planning assumptions. Neither the observed disagreement rate nor the
paired loss variance was estimated from the pilot.
