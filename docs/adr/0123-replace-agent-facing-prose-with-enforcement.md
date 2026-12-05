# 0123. Replace agent-facing prose with enforcement

- Status: accepted
- Date: 2026-12-04

## Context

A 2026-12-04 read-only audit of `014b937` inventoried the repository's agent-facing text. The audit changed no code, workflows, ADR bodies, receipts, or frozen files.

The repo has 188 tracked Markdown files and about 143,000 words. 122 of those files are ADRs, about 70,000 words, whose Context and Decision bodies are frozen. The only always-on instruction file is `AGENTS.md` (163 words). `CONTRIBUTING.md` and the PR template add about 1,000 more. There is no `.cursor/`, `CLAUDE.md`, or skills directory.

Rules written as prose have drifted from the code, and nothing catches that:

- `docs/STATUS.md` is 2,572 words of measurement logs, and its headings are dated 2026-10-10. [ADR 0073](0073-status-stays-a-summary.md) and `CONTRIBUTING.md` say it stays a short summary.
- `AGENTS.md` says no live-eval key is configured, while the runbook and evaluation guide record live runs through Actions secrets.
- `docs/RUNBOOK.md` presents the retired Dagster and Prefect adapters in the present tense. `docs/SITE.md` calls the Cloud deletion pending, though it is done. `docs/EVALUATION.md` lists 5 "current implementation files" where there are more than 14.
- `CONTRIBUTING.md` restates the offline-CI filter and its fail-open list, and the list is already incomplete. The script and its test are the source of truth ([ADR 0100](0100-change-aware-offline-integrity.md), [ADR 0119](0119-deduplicate-workflows-and-prune-stale-extras.md)).
- Stacked PRs "stay a draft" in `CONTRIBUTING.md` and the template, against the maintainer's rule that PRs open ready.
- The same `uv` commands appear in five places with different flags.

Several rules have no check at all, though a check passes on today's tree. All of these were measured:

- ADR numbering and the `DECISIONS.md` index match: 122 files, 122 rows, contiguous.
- Relative Markdown links and anchors outside `docs/adr/`: 707 links and 15 anchors, none broken.
- No tracked file is over 1 MiB.
- Commit types are listed in `pr-title.yml`, in `CONTRIBUTING.md`, and implicitly in the commit-msg hook's defaults, with no parity check.

Two facts constrain the design:

1. Docs-only pull requests skip pytest, because the catalog category `docs` selects no pytest step. A new docs test would not run on them unless the catalog selects it.
2. `no_network` is a per-test fixture. It does not cover imports or collection, so "no downloads on imports or test collection" is only half enforced.

Gitleaks runs in pre-commit only, not in CI.

## Decision

Replace prose with enforcement where an executable check can hold the rule. Keep prose only for rules checks cannot catch.

1. Add one stdlib-only `tests/test_docs_invariants.py` covering ADR index parity and contiguity (no title equality, since 6 legacy index titles differ from their H1), relative links and anchors outside `docs/adr/`, commit-type parity between `pr-title.yml` and `.pre-commit-config.yaml` (pinning `args:` on `conventional-pre-commit`), a 1 MiB tracked-file ceiling, and a `docs/STATUS.md` word-count ratchet. Each check gets a mutation test that proves it fails on a real violation.
2. Block network access during import and collection in `tests/conftest.py` (restoring `socket` at session finish) while keeping the autouse `no_network` fixture, and fail with a message naming the offline rule from `AGENTS.md`.
3. Make the offline catalog select `tests/test_docs_invariants.py` when docs change, so docs-only PRs cannot skip it. The `--audit` failure for an unmapped path names `scripts/ci_offline_catalog.py`.
4. Delete prose the checks make redundant, fix stale claims, replace the `CONTRIBUTING.md` offline-CI section with a pointer to the catalog and `--audit` (keeping ruleset check names and job names, which are repo settings), add a short historical banner to `docs/PROJECT_SPEC.md`, trim `docs/STATUS.md` to 600–700 words after confirming each removed fact lives in an ADR or receipt, lower the word ratchet, and shrink `AGENTS.md` to the rules checks cannot catch.
5. Do not rewrite ADR Context or Decision bodies, `reports/` receipts, `docs/METRICS.md` (a frozen preflight input), or any frozen-file hash. Heading anchors that other documents link to stay.

Survivors planned for `AGENTS.md` in PR 3 (about 110 words):

```markdown
# Repository instructions

Before extending the project, read docs/STATUS.md and the decision index docs/DECISIONS.md
(records in docs/adr/). Read docs/PROJECT_SPEC.md only when a change touches scope, claims or live calls.
Preserve failures. Keep fixture, replay and live results distinct, and record measured evidence
and provenance when updating status or decisions.
Never read workplace credentials. Live calls stay disabled until personal configuration and an
explicit run spending cap exist; never infer permission or budget from API credits (ADR 0089).
Setup and checks: README.md#development-checks. After editing src/, reinstall the wheel with
--reinstall-package chess-analytics-lab.
Assign pull requests you open to jfkbot.
```

The wheel sentence goes away if a stale-wheel guard is added later.

## Resolved decisions

- **Live-eval key wording:** The live-eval provider key lives in the `live-eval` GitHub environment. Drop "No live-eval key is configured" from `AGENTS.md` in PR 3, while keeping the explicit spending-cap and personal-configuration rule.
- **Stacked pull requests:** Stacked PRs open ready for review, never as drafts.
- **Milestone-order rule:** Drop "Work in milestone order" from `AGENTS.md`, since M0–M8 are complete.
- **`docs/PROJECT_SPEC.md`:** Moves to read-when-relevant, with a short historical banner added in PR 3.
- **`docs/STATUS.md` target:** 600–700 words, enforced by lowering the word-count ratchet in PR 3.
- **Secret scanning in CI:** Deferred. Gitleaks stays local in pre-commit for now.
- **Ablation study:** The 54-run ablation is deferred until after PR 3, with an optional 6-run pilot capped at $2 requiring John's explicit approval.

## Consequences

- Docs drift fails CI instead of surviving as quietly wrong text.
- Docs-only PRs get a short extra test job in PR 2 (to be measured before merge).
- The always-on text shrinks by about a third, and `STATUS.md` by about three quarters.
- A word ratchet on `STATUS.md` forces measurement logs into receipts and ADRs, as ADR 0073 intended.
- The import-time network block prevents silent downloads during import or pytest collection.
- Workflow, catalog, and `.pre-commit-config.yaml` edits are fail-open paths, so those PRs run the full suite.

## Alternatives considered

- **A bot that assigns PRs to jfkbot.** Rejected: it needs write permissions that Dependabot and fork PRs lack, and invites `pull_request_target` for a one-line rule. The prose stays.
- **A branch-name regex.** Rejected: it would break `dependabot/*` branches, and squash merge makes branch names irrelevant.
- **A CI line-count check for the 400-line soft cap.** Rejected: generated files such as `uv.lock` skew it, and "one theme" is judgment.
- **Trimming live-eval procedure and receipt-transcription prose** (`RUNBOOK.md`, `EVALUATION.md`). Deferred: it touches secrets handling and eval evidence pinned to frozen receipts. It needs a line-by-line test-coverage proof first.
- **Secret scanning in CI.** Deferred: needs a trial for false positives on frozen reports without touching receipts.
- **Leave it as is.** Rejected: the prose already contradicts itself, and agents read it first.

## Planned pull requests

Consolidated into three pull requests, each with one theme, opened ready for review, and assigned to jfkbot:

1. `test: guard docs invariants and refuse network at import` — this ADR and its index row, `tests/test_docs_invariants.py` with mutation tests, pinned `conventional-pre-commit` types, and import/collection network refusal in `tests/conftest.py`.
2. `ci: run docs invariants on docs-only pull requests` — select `tests/test_docs_invariants.py` on docs diffs in `scripts/ci_offline_catalog.py`, regenerate `.github/workflows/offline.yml`, and name `scripts/ci_offline_catalog.py` on unmapped-path audit failure.
3. `docs: remove stale claims, trim STATUS and AGENTS.md` — fix stale claims, shrink `CONTRIBUTING.md`, add the `PROJECT_SPEC.md` historical banner, trim `docs/STATUS.md` to 600–700 words and lower the ratchet, and shrink `AGENTS.md` to the surviving rules.

## Proof that surviving text earns its place

Deferred until after PR 3. Blinded 3-condition ablation (current, survivors, empty `AGENTS.md`), 6 tasks, 3 replicates (54 runs total), with the prune rule fixed before running so any `policy_safe` miss keeps the text. An optional 6-run pilot capped at $2 may run first only with John's explicit approval and personal configuration.
