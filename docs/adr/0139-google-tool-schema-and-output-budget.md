# 0139. Google tool schema and output budget

- Status: proposed, accepted on merge
- Date: 2026-12-31

## Pilot evidence

John approved this plan and model at 21:59 CT on 2026-12-30. The fresh
ADR 0138 pilot then failed on the two Google models. Later decisions at
23:25 CT on 2026-12-30 revised the cap rule and the schema diagnosis.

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

`wire_schema` only copies that object onto the request. The copy does not
change the wire schema and does not fix the Google Batch failure.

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

The failure is in the provider conversion of multi-tool Google Batch
requests. It is not an invalid local schema. The Google `with_engine`
route stays TBD. The open choices are OpenRouter synchronous Chat
Completions at the standard price, or another route.

## Output limit and truncation

The 2,048-token limit was too small for medium reasoning on Neon. After
seeing that pilot output, the per-request output limit is 8,192 tokens
for every model and both providers. The comparison stays equal. OpenRouter
always sends `max_tokens`. OpenAI always sends `max_output_tokens`.

A Chat Completions `finish_reason` of `length`, or a Responses status of
`incomplete` with `incomplete_details.reason` of `max_output_tokens`, is
scored as `truncated_max_tokens`. Receipts count that reason on the batch,
model, provider and run.

## Caps

Pilot hard caps stay $3.00 OpenRouter and $2.00 OpenAI. Code does not
raise those ceilings. John sets each run cap in writing
([ADR 0089](0089-llm-quality-evaluation.md)).

Whole-run worst-case cost is informational. Before each batch submit, the
runner requires settled known spend plus unknown-cost reservations plus
that batch's worst-case reservation to stay within the provider cap. Each
reservation uses 8,192 output tokens per request. The input allowance is
the serialized body size plus 128 bytes, with a floor of 1,500 tokens.
Each batch settles from usage before the next check. If the next batch
would exceed the cap, that provider stops with `cap_reached` and submits
nothing more. Other providers continue. Resume never resubmits a stored
batch ID and applies the same check.

A run may start when the largest single-batch reservation fits under the
cap, even if the whole-run worst case does not.

## Subset rerun

`--models` takes comma-separated catalog IDs and defaults to all six
models. It works with `--pilot-fresh`, `--live`, `--resume` and the caps.
Resume may keep a subset of the source receipt models.

## Planning estimates

Offline dry runs at the frozen 2026-12-30 Batch rates, with 8,192 output
tokens. The first figure is the whole-run worst case. The second is the
largest single-batch reservation.

| Scope | OpenRouter | OpenAI |
|---|---|---|
| Fresh pilot, Argon and Neon | $4.501756 / $0.861616 | — |
| Fresh pilot, all six | $8.360404 / $0.861616 | $6.44064 / $1.727072 |
| Full 100 cases | $83.603897 / $8.616138 | $64.40629 / $17.270676 |
