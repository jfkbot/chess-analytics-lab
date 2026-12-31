# 0139. Google tool schema and output budget

- Status: proposed, accepted on merge
- Date: 2026-12-31

## Pilot evidence

John approved this plan and model at 21:59 CT on 2026-12-30. The fresh
ADR 0138 pilot then failed on the two Google models. Later decisions at
23:25 CT on 2026-12-30 revised the cap rule and the schema diagnosis.
John chose the Google `with_engine` route at 04:58 CT on 2026-12-31.

- Every `with_engine` request to `google/gemini-4-argon` and
  `google/gemini-4-neon` through OpenRouter Batch failed with zero tokens:
  `Failed to parse parameters_json_schema for function
  'default_api:evaluate_position': schema at properties.candidates must be
  a boolean or an object`.
- Neon returned `finish_reason=length` on 5 of 10 `no_engine` cases.
  Medium reasoning used the whole 2,048-token output limit.

Historical receipts, frozen cases, hashes and earlier ADR bodies stay
unchanged. This pull request made no live provider calls. A separate
approved probe spent $0.015 in total.

## Tool schemas

The engine tools are `evaluate_position` and `compare_candidate_moves`.
The catalog `candidates` schema was already a valid object:

```json
{"type":"array","minItems":1,"maxItems":6,"items":{"type":"string","minLength":4,"maxLength":5}}
```

`wire_schema` is a detached copy of that object. The copy does not change
the wire schema and does not fix the Google Batch failure.

The approved probe found a provider-side bug:

- Through OpenRouter synchronous Chat Completions, Argon accepted the
  original two-tool schema.
- Through the OpenRouter Batch endpoint, routed to Vertex, each tool
  alone worked.
- Both tools together failed every time with
  `schema at properties.candidates|cohort must be a boolean or an object`,
  attributed to `evaluate_position`.
- The same two-tool Batch failure remained after stripping `minLength`,
  `maxLength`, `minItems`, `maxItems` and `additionalProperties`.

The failure is in OpenRouter's Vertex batch conversion of multi-tool
Google requests. It is not an invalid local schema.

## Google with_engine route

`google/gemini-4-argon` and `google/gemini-4-neon` send `with_engine`
requests through OpenRouter synchronous Chat Completions
(`POST https://openrouter.ai/api/v1/chat/completions`) at the standard
non-batch price. Their `no_engine` arm and every other model stay on the
batch path.

Each sync request uses the same body as the batch path: messages, both
tools, `max_tokens` 8192 and reasoning effort medium. It also sends the
base model id and `usage.include` so per-request cost is recorded. Sync
calls run with concurrency 2. Before each call, settled known spend plus
reservations plus that request's worst case at the standard price must
stay within the provider cap. A POST is never retried. A failed call
records `error_class` and HTTP status. A clear 4xx rejection, such as
400, settles at zero and the arm continues. A timeout, connection drop,
5xx or unreadable response keeps the worst-case reservation as unknown
cost, counts it toward the cap, and stops further sync requests for that
provider with `unknown_billing`. Repeated 401, 402 or 429 responses also
stop that provider, and the arm is not marked complete. Tool loops
continue per case up to `max_rounds`.

The frozen price table keeps the existing batch rates and adds a separate
sync tier: Argon $4 / $20 per million tokens, Neon $3 / $15 per million
tokens. Dry runs and reservations use the sync tier for these arms.

Receipts record `api_harness` per model and arm (`batch_api` or
`sync_chat_completions`) and the price tier. Cost-per-correct notes which
tier was used. Sync receipts keep the scoring and audit fields from each
response. For tool-call responses, they also keep `reasoning_details`
when every entry is `reasoning.encrypted`, retaining only `type`, `data`,
`id`, `index` and `format` in the original order. This carries Gemini
thought signatures in `google-gemini-v1` blocks. The saved OpenRouter
reasoning guide documents these blocks and requires replaying the full
sequence in order. Its examples do not show signatures on tool calls.
For Gemini's OpenAI-compatible tool-call form, the runner also keeps a
string at `extra_content.google.thought_signature` when present on a
replayable tool call. It drops the remaining tool-call metadata.

`reasoning.text`, `reasoning.summary`, unknown types, malformed details,
or a message-level `reasoning` or `reasoning_content` string cause the
receipt to omit the entire sequence and set `reasoning_replay` to
`restart`. Before any checkpoint or receipt is written, the runner also
removes plaintext reasoning recursively from every persisted structure,
including nested objects, tool-call IDs, usage values and JSON tool
arguments. It keeps only `reasoning.encrypted` entries and Google thought
signatures.

Resume accepts only a receipt written in the current format, marked
`resume_format` 2, with `selected_models` and `all_models_complete`.
Receipts from earlier commits of this change, including `fe2fea6` and
`7f969ff`, are refused with a clear error and are not migrated. Resume
starts a case again from its initial input at round 1 when any recorded
round in the current attempt is marked `restart` and the loop still needs
a follow-up. A terminal case is left as recorded. Resume never
re-executes tools. It reuses the recorded tool results, including
recorded failures and timeouts. A complete receipt sends no new paid
requests on resume, and its spend stays unchanged. Requests from all
attempts remain in the receipt and count toward the cap. Sync request IDs
include model, arm, round and case. Restarted requests also carry
`sync_attempt` and its `-aN` ID suffix. A current-format receipt that
still holds a Google `with_engine` batch ID is polled, never resent.
Mocked HTTP cases cover encrypted replay, the tool-call signature field,
restart when an earlier round cannot be replayed, recorded tool failures,
nested reasoning removal, refusal of an older receipt format, and resume
without new sync requests for completed loops.

Revisit this route if OpenRouter fixes Vertex batch conversion of
multi-tool Google requests.

## Output limit and truncation

The 2,048-token limit was too small for medium reasoning on Neon. After
seeing that pilot output, the per-request output limit is 8,192 tokens
for every model and both providers. The comparison stays equal. OpenRouter
always sends `max_tokens`. OpenAI always sends `max_output_tokens`.
Resume checks the receipt's `max_output_tokens` before any provider
request and rejects a mismatch. A missing field is treated as 2,048.
The 2026-12-30 fresh-pilot receipt used 2,048 tokens, so the Argon and
Neon rerun will start fresh with `--pilot-fresh --models`.

A Chat Completions `finish_reason` of `length`, or a Responses status of
`incomplete` with `incomplete_details.reason` of `max_output_tokens`, is
scored as `truncated_max_tokens`. Receipts count that reason on the batch,
model, provider and run.

## Caps

Pilot hard caps stay $3.00 OpenRouter and $2.00 OpenAI. Code does not
raise those ceilings. John sets each run cap in writing
([ADR 0089](0089-llm-quality-evaluation.md)).

Whole-run worst-case cost is informational. Before each batch submit, or
each Google sync request, the runner requires settled known spend plus
unknown-cost reservations plus that unit's worst-case reservation to stay
within the provider cap. Each reservation uses 8,192 output tokens per
request. The input allowance is the serialized body size plus 128 bytes,
with a floor of 1,500 tokens. Each batch or sync request settles from
usage before the next check. If the next unit would exceed the cap, that
provider stops with `cap_reached` and submits nothing more. Other
providers continue. Resume applies the same check to any fresh
submissions, including reasoning restarts. A subset resume loads
every model's prior known spend and unresolved reservations from the
source receipt, and it carries omitted models through unchanged.

A run may start when the largest single-batch or single-request
reservation fits under the cap, even if the whole-run worst case does not.

## Subset rerun

`--models` takes comma-separated catalog IDs and defaults to all six
models. It works with `--pilot-fresh`, `--live`, `--resume` and the caps.
Resume may keep a subset of the source receipt models.
`selected_models` lists the models executed by this run. `complete` and
the CLI exit status cover the selected models' arms and provider status.
Unresolved billing or submissions on an omitted model still block a
shared provider because its cap covers both models. A reason on a provider
used only by omitted models affects `all_models_complete`, which requires
complete arms for every model in the receipt and no provider
`incomplete_reason`. Both completion fields agree on a fresh run.

## Planning estimates

Offline dry runs at the frozen 2026-12-30 Batch rates, with Google
`with_engine` on the sync tier and 8,192 output tokens. The first figure
is the whole-run worst case. The second is the largest single-batch or
single-request reservation.

| Scope | OpenRouter | OpenAI |
|---|---|---|
| Fresh pilot, Argon and Neon | $7.526032 / $0.8492 | — |
| Fresh pilot, all six | $11.38468 / $0.861616 | $6.44064 / $1.727072 |
| Full 100 cases | $113.84658 / $8.616138 | $64.40629 / $17.270676 |
