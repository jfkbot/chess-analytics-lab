# 0129. Plan fixes from the simplification audit

- Status: proposed, accepted on merge
- Date: 2026-12-13

## Context

On 2026-12-13, `gpt-6.3-astra` ran a read-only “simplify, improve, delete”
audit of commit `e7c8a88`. It changed no files. The report lives outside the
repository. It labels findings H1–H5 and M1–M19. The plan numbers below
pair each item with its audit labels.

- **#1 (H1)** A cold Streamlit load calls `validate_analytical()` nine times
  on the same snapshot, with four more calls per opening comparison
  (`src/chess_analytics/corpus/publish.py:146`).
- **#2 (H2)** In `dashboard/dashboard.py`, `figures()` computes results for
  all views before selecting one. Reruns repeat an uncached
  `opening_comparison()` with up to 400 bootstrap repetitions per family.
- **#3 (H3)** `scripts/build_docs_site.py` calls `checked_positions()` at
  lines 627, 683 and 1068. The audit counted 14,308 route moves per pass,
  or 42,924 per build.
- **#4 (H4)** On every interaction, `render()` in
  `site/assets/dashboard-ui.mjs` replaces the entire Pages dashboard.
  This closes open `<details>` elements and can lose keyboard focus.
- **#5 (H5)** The date filters are active before `dashboard.json` loads.
  Changing both dates during loading reproduced the error
  `Cannot read properties of undefined (reading 'kpis')`.
- **#6 (M8)** Only `tests/test_dashboard_cube.py` uses the Python `Drill`
  and navigation helpers in `dashboard_cube.py` (lines 210–215 and 755–810).
  The [Pages dashboard](0120-replace-hosted-streamlit-with-static-dashboard.md)
  handles navigation in JavaScript.
- **#7 (M15)** Two standalone Node parity steps in
  `.github/workflows/offline.yml:139–146` only print JSON.
  `tests/test_game_import.py` already compares the same script's output
  against Python results for both fixtures.
- **#8 (M16)** `tests/test_ci_offline_changes.py` uses October timing
  medians to calculate seconds saved in correctness tests.
- **#9 (M1–M3)** `site/assets/site.js:21–28` wraps tables at runtime.
  The browser also builds the opening corpus table from embedded JSON.
  `scripts/templates/shell.html.j2` renders the navigation twice.
- **#10 (M12–M13)** `corpus/moves.py:100–129` retains metadata for every
  accepted game before sampling. `mistake_training.py` holds all fetched
  moves in memory while building training rows.

The audit also identified smaller, low-impact cleanup items.

## Decision

John approved this plan on 2026-12-13 at 14:11 CT. Merge this ADR and its
index row first, in a dedicated PR. The docs tests require contiguous ADR
numbers, so parallel implementation PRs cannot each add an ADR.

### Wave 1

After this ADR merges, run A–E concurrently, with one worktree and one
Codex writer per PR. Every writer uses `gpt-6.3-astra` at high effort.

- **A. Streamlit computation (#1 and #2).** Validate the snapshot once per
  operation and pass the checked manifest to dependent calculations. Use
  cached loaders for individual views and cache `opening_comparison()`.
- **B. Site build (#3).** Validate the inputs once per build and pass the
  checked positions to all three renderers.
- **C. Pages dashboard (#4 and #5).** Render only the sections affected by
  each interaction. Disable filters until `dashboard.json` loads.
- **D. Python navigation (#6).** Delete `Drill` and its navigation API.
- **E. Pages rendering (#9).** Wrap tables at build time, render the opening
  corpus table with Jinja and use a single responsive navigation layout.

### Wave 2

Start F–H after all of wave 1 lands.

- **F. Offline CI (#7 and #8).** Remove the two redundant Node steps and
  replace timing arithmetic with direct assertions about step selection.
- **G. Memory use (#10).** Reduce memory use during move sampling and
  training-row loading. Review for risks to the data model and statistics.
- **H. Low-impact cleanup.** Batch the smaller items in one PR.

### PR boundaries and safeguards

Keep paired fixes together to avoid conflicts. In A, both fixes edit
`dashboard.py` and `analysis.py`. In C, both edit `dashboard-ui.mjs` and its
template. In F, both touch the offline CI map. Give each other theme its
own PR.

Open each PR ready for review with one theme. Rebase to update it. Use
squash merges only and never merge without John's approval. Review C and E
visually at 1280px and 390px.

Never rewrite historical eval receipts, merged ADR bodies, `docs/METRICS.md`
or frozen-file hashes. Keep standalone public metric functions independently
checked. Preserve the stale-publication safeguards in
[ADR 0121](0121-scoped-implementation-hash.md) by never caching
`current_snapshot()` globally by directory name or TTL.

## Consequences

The work takes up to nine PRs, including this ADR and A–H. Wave 2 waits
for wave 1 to merge. The risky PRs A, B, F and G get cold review. Eval and
statistics outputs must remain identical throughout both waves.

Defer `hashlib.file_digest()` because changing `common.py` would change
snapshot identities. The Streamlit forms suggested in section 2 of the
audit are outside the approved plan. Each earlier ADR's Context and
Decision still apply as written.
