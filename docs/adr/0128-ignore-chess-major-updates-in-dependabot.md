# 0128. Ignore chess major updates in Dependabot

- Status: accepted
- Date: 2026-12-12

## Context

Dependabot proposed updating `chess` from 1.11.2 to 2.0.0 and `zstandard` from
0.25.0 to 0.26.0 together in the `uv-dependencies` group of
[pull request #127](https://github.com/jfkbot/chess-analytics-lab/pull/127).

The `offline-core` CI job on #127 reported 2 failed, 699 passed, and 37 skipped.
Both failures raised `AttributeError: 'ChildNode' object has no attribute
'comment'. Did you mean: 'comments'?` at `scripts/reference_engine_v1.py:222`.
[CI job log](https://github.com/jfkbot/chess-analytics-lab/actions/runs/48936767685/job/150511880194)

- `tests/test_engine_eval.py::test_position_identity_and_source_annotations_match_independent_code`
- `tests/test_engine_eval.py::test_check_skips_a_missing_or_different_engine_and_fails_closed_without_files`

`chess` 2.0.0 replaced `GameNode.comment`, which `ChildNode` inherited, with
the list-valued `comments` attribute.
[chess 2.0.0 release notes](https://github.com/niklasf/python-chess/releases/tag/v2.0.0)

`scripts/reference_m3.py` also reads `node.comment` at lines 128 and 132, so
those reads would fail for the same reason. `evals/cases/engine_v1_manifest.json`
lists `scripts/reference_engine_v1.py` under `built_by`, making it part of the
frozen `engine_v1` reference path.

## Decision

Dependabot ignores semver-major updates of `chess` in the `uv` ecosystem.
Minor and patch updates to `chess` 1.x remain eligible. The protobuf rule
established the precedent for ignoring major updates in Dependabot.
[ADR 0104](0104-hosted-altair-6-and-pandas-3-pins.md)

## Consequences

`zstandard` and the other eligible `uv` dependencies can update in the grouped
pull request without `chess` 2. The ignore rule keeps the frozen `engine_v1`
reference path intact until a dedicated pull request ports the code to
`chess` 2. Remove the ignore rule when that migration lands. Each earlier
ADR's Context and Decision still apply as written.
