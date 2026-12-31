# 0139. Google tool schema and output budget

- Status: proposed, accepted on merge
- Date: 2026-12-31

## Pilot evidence

John approved this plan and model at 21:59 CT on 2026-12-30. The fresh
ADR 0138 pilot then failed on the two Google models. The operator reported
these observations. This change made no live provider calls.

- Every `with_engine` request to `google/gemini-4-argon` and
  `google/gemini-4-neon` through OpenRouter failed with zero tokens:
  `Failed to parse parameters_json_schema for function
  'default_api:evaluate_position': schema at properties.candidates must be
  a boolean or an object`.
- Neon returned `finish_reason=length` on 5 of 10 `no_engine` cases.
  Medium reasoning used the whole 2,048-token output limit.

Historical receipts, frozen cases, hashes and earlier ADR bodies stay
unchanged. Offline fixtures checked the request bodies and scoring.

## Tool schemas

The engine tools are `evaluate_position` and `compare_candidate_moves`.
Their catalog schemas already describe `candidates` as an array object.
The live runner previously placed those catalog objects on the wire by
identity. Google's function-calling parser requires every property schema
to be a boolean or an object.

The request builder now copies each schema through `wire_schema`. Every
property schema stays a dict or a bool. A bare list or tuple becomes
`{"type":"array","items":{...}}`. Argument checks still use the catalog
schemas, so the engine tools accept and return the same values.

The `candidates` schema on the wire was and remains:

```json
{"type":"array","minItems":1,"maxItems":6,"items":{"type":"string","minLength":4,"maxLength":5}}
```

The copy is detached from the catalog. OpenRouter Chat Completions and
OpenAI Responses bodies both carry that object schema.

## Output limit and truncation

The 2,048-token limit was too small for medium reasoning on Neon. After
seeing that pilot output, the per-request output limit is 8,192 tokens
for every model and both providers. The comparison stays equal. OpenRouter
always sends `max_tokens`. OpenAI always sends `max_output_tokens`.

Dry-run estimates and per-submit reservations use 8,192 completion tokens
per waiting case. The input allowance is still the serialized body size
plus 128 bytes, with a floor of 1,500 tokens.

A Chat Completions `finish_reason` of `length`, or a Responses status of
`incomplete` with `incomplete_details.reason` of `max_output_tokens`, is
scored as `truncated_max_tokens`. Receipts count that reason on the batch,
model, provider and run.

The ADR 0136 pilot ceilings of $3.00 OpenRouter and $2.00 OpenAI sit below
the new planning estimates. Pilot hard caps are now $9.00 and $7.00 so a
fresh-pilot preflight can fit. A live run still needs personal
configuration, acknowledgement and a written cap for that run
([ADR 0089](0089-llm-quality-evaluation.md)). These ceilings authorize no
spending.

## Subset rerun

`--models` takes comma-separated catalog IDs and defaults to all six
models. It works with `--pilot-fresh`, `--live`, `--resume` and the caps.
Resume may keep a subset of the source receipt models. It polls stored
batch IDs and never submits a batch that already has an ID.

## Planning estimates

Offline dry runs at the frozen 2026-12-30 Batch rates, with 8,192 output
tokens:

| Scope | OpenRouter | OpenAI |
|---|---|---|
| Fresh pilot, Argon and Neon | $4.501756 | — |
| Fresh pilot, all six | $8.360404 | $6.44064 |
| Full 100 cases | $83.603897 | $64.40629 |

The original ten-case pilot estimates are $8.360521 OpenRouter and
$6.44073 OpenAI.
