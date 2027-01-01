# Documentation website runbook

The public documentation homepage is
[Chess Analytics Lab](https://jfkbot.github.io/chess-analytics-lab/).
Markdown stays the maintained source; HTML adds navigation, interactive learning
examples and a browser-rendered version of the existing comparison report.
The site is static: it cannot run the analyst, contact a model or download games.

## What to read and what to maintain

| Published page | Maintained sources | What HTML adds |
| --- | --- | --- |
| [Homepage](https://jfkbot.github.io/chess-analytics-lab/) | [Portfolio introduction](HOME.md), corpus, Elite position, and Decisions routing reports | Preview cards for the pipeline, transpositions, analyst routes, and local PGN import, plus the earlier outcome grid |
| [Comparison](https://jfkbot.github.io/chess-analytics-lab/comparison.html) | [Classifier summary](CLASSIFIER_COMPARISON.md), frozen reports and cases | Question-level routing and threshold exploration |
| [Architecture](https://jfkbot.github.io/chess-analytics-lab/architecture.html) | [Architecture guide](ARCHITECTURE.md), stage descriptions in the builder | Clickable pipeline stages and implementation links |
| [Metrics and data](https://jfkbot.github.io/chess-analytics-lab/metrics.html) | [Metrics](METRICS.md), [dictionary](DATA_DICTIONARY.md), versioned contracts | Searchable contracts/schemas and a denominator illustration |
| [Demo](https://jfkbot.github.io/chess-analytics-lab/demo.html) | [Demo walkthrough](DEMO.md), synthetic dashboard screenshots | Actual example screens and copyable commands |
| [Transpositions](https://jfkbot.github.io/chess-analytics-lab/transpositions.html) | [Analysis guide](TRANSPOSITIONS.md), checked corpus and position reports | Rankings, route balance, coverage/depth/scatter charts, public fianchetto lenses and route comparisons |
| [Opening learning](https://jfkbot.github.io/chess-analytics-lab/opening-learning.html) | [Transposition learning](TRANSPOSITION_LEARNING.md) | Illustrative board, lesson design and evaluation proposal |
| [Dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html) | `data/public/dashboard_cube.parquet`, `data/public/dashboard_extract.json`, `dashboard_export.py` and dashboard assets/template | Browser filters, KPI deltas, family/line/position drills, clock game samples and separate provenance panels |
| [Live eval](https://jfkbot.github.io/chess-analytics-lab/live-eval.html) | Committed `reports/live-eval-receipt-*.json` files and [analyst_live_v1.json](../evals/cases/analyst_live_v1.json) | Scorecard, intervals, hard-fail panel, and per-case chart. Generated in the Pages build. |
| [Live move quality](https://jfkbot.github.io/chess-analytics-lab/move-quality.html) | [Full results](MOVE_QUALITY_RESULTS.md) and the [compressed runner receipt](../reports/move-quality-full-v1.json.gz) | Headline scorecards, full results tables and a byte-identical JSON download |
| [Trace explorer](https://jfkbot.github.io/chess-analytics-lab/trace-explorer.html) | Committed JSONL in `reports/coach/traces/`, falling back to [synthetic fixtures](../tests/fixtures/traces/) | Per-trace totals, a span waterfall, status and kind filters, and expandable span details |
| [Portfolio](https://jfkbot.github.io/chess-analytics-lab/portfolio.html) | Root [PORTFOLIO.md](../PORTFOLIO.md) | Live links, move-quality results, architecture stages, and topic cards |
| [Analyze games](https://jfkbot.github.io/chess-analytics-lab/import-games.html) | [Local PGN guide](GAME_IMPORT.md), [import contract](../contracts/imported_games.json), authored fixtures | Local worker replay, explicit provider/player selection, bounded reference coverage and summary download |

The capability map and dated timeline are maintained in [FEATURES.md](FEATURES.md).
The homepage links to that guide; it is not a generated Pages source.

The [original full comparison report](https://jfkbot.github.io/chess-analytics-lab/reports/decisions-routing-comparison.html)
is copied byte-for-byte from its tracked report, rather than rewritten. Historical
Jev repetitions remain separate runs. Fresh Decisions questions have no matching
Jev measurement; the explorer explicitly shows **Not measured** for those cells.

## Build and preview locally

The generated opening rankings are not stored on the branch tip. Restore the
pinned publication before the docs tests or the site build. The command checks
SHA-256 `31a395044203532224cbb387475ef0bb790c8e88faac98bc9b2a12f5d500c46e` and
does not rerun the corpus. A local visit snapshot can instead be summarized
with `scripts/summarize_opening_positions.py`.

This restoration is a preparation step for the documentation publication gate,
which verifies the restored bytes against the checkpoint. The default offline
suite verifies the pin without requiring the generated file or downloading it.

```sh
uv run --locked --no-editable python scripts/materialize_opening_positions.py
```

From the repository root, install the pinned documentation dependency once:

```sh
uv sync --locked --no-editable --extra docs
uv run --locked --offline --no-editable --extra docs python scripts/build_docs_site.py
uv run --locked --offline --no-editable --extra docs python -m http.server 8767 --bind 127.0.0.1 --directory work/docs-site
```

Open `http://127.0.0.1:8767/`. Stop the local server with Ctrl-C. Once dependencies
are installed, rebuilding requires no network. Keep any other installed extras
in your commands if you also need them; uv synchronizes the selected extras.
For example add `--extra dashboard --extra dbt` to preserve those environments.

A local site build writes a placeholder at `dbt-docs/index.html`. The Pages
workflow replaces that directory with `dbt docs generate` output from the tiny
fixture before upload. The catalog is not committed. The header links are
unchanged; the architecture guide links to the published catalog.

```sh
uv run --locked --offline --no-editable --extra docs pytest -q tests/test_docs_site.py
uv run --locked --offline --no-editable --extra docs ruff check scripts/build_docs_site.py tests/test_docs_site.py
```

The builder accepts `--output`, but refuses to replace an existing non-generated
directory. Its default output is ignored under `work/docs-site`; never hand-edit
that HTML. Page markup lives in `scripts/templates`. Edit the Markdown, contracts,
templates, or `site/assets/site.css` and `site/assets/site.js`, then rebuild. The
optional `docs` extra pins Markdown and Jinja2; the application does not need them.

## Download a pull-request preview

On the pull request's **Documentation website** run, download the
`docs-site-pr-<number>` artifact and unzip it into a fresh directory. It contains
the complete `work/docs-site` build, including `dashboard.html`, its local assets,
and `site-build.json` with input/output hashes and separate provenance scopes.
The artifact expires after seven days. Serve the unzipped directory over HTTP:

```sh
python3 -m http.server 8767 --bind 127.0.0.1 --directory /path/to/unzipped-preview
```

Open `http://127.0.0.1:8767/dashboard.html`. HTTP serves the JavaScript modules
and JSON view; opening the HTML directly as a file does not provide that module
loading environment. The same command previews a local build by substituting
`work/docs-site` for the directory. Stop the server with Ctrl-C.

PR runs upload this downloadable preview and never deploy Pages. The existing
main/non-PR deploy guard remains the publication gate. A preview review does
not count as the deployed-page acceptance required before PR 3.

## Navigation

Every generated page shows the same links. No group is behind a dropdown or a
Menu button. Primary links are Home, Data pipeline, Transpositions, Analyze
games, and AI analyst. The Lab strip has nine links. They are Dashboard, Metrics & data,
Architecture, Run the demo, AI comparison, Opening learning, Live eval, Trace explorer,
and Portfolio. Data pipeline and Architecture both open the architecture guide.
AI analyst and AI comparison both open the comparison guide. Each link to the
current page has `aria-current="page"`.

Above 960 CSS pixels the header is sticky. From 601px through 960px it scrolls
away. Both grids have five columns, so the Lab links wrap onto two rows.
At 600px and below each navigation group is one swipeable row with
44px touch targets. The compact header is CSS, so it does not wait for JavaScript and
does not shift into place. `site.js` no longer watches a navigation breakpoint.
This navigation adds no dependency, provider request, persistence, or custom
ARIA menu roles.

## Learn from the interactions

On Comparison, start with the 40 shared historical questions to compare rules,
both Jev repetitions and Decisions on the same inputs. Switch to the 24 fresh
questions to inspect Decisions against rules. Moving the threshold only applies
a gate to saved probabilities; it does not rerun a classifier. A stricter gate
usually accepts fewer questions. Inspect both accepted errors and fallbacks.
The frozen policy remains 0.70. Exploring other values on evaluation questions
does not validate a replacement policy. Routing correctness is distinct from
final-answer correctness; the report keeps replay evidence separate from live runs.

On Architecture, follow source bytes through snapshots, marts, metrics, tools and
evaluation. Open each stage to see its responsibility and its actual code.
On Metrics and data, search `clock`, `rating` or `denominator`. The slider starts
with the synthetic demo's 3 proxy errors among 6 evaluable moves and 2 missing
evaluations. Adding hypothetical missing evaluations reduces coverage while the
proxy rate stays 3/6. Missing evaluation is not evidence of a correct move.
On Demo, follow the commands against the tiny authored fixture. Screenshots show
actual local Overview and fixture-replay views; they are illustrations, not
population findings or fresh model responses. To refresh them, run the full
[offline demo](DEMO.md), capture those views and replace only the two named PNGs
in `site/assets`. Never capture personal-provider settings or private games.

On Transpositions, choose Elite or Public, then a recorded opening family or public fianchetto lens.
The default ranking requires multiple move orders; switch to recurring positions
to include frequently repeated boards with one observed route. Select a row to
inspect its board and common routes. Continuations show recorded choices, not
engine recommendations. The statistics use the selected view's game denominator.
Top-set coverage counts a game once across all selected positions. Expand the
family/depth details to inspect the full family inventory and endpoint convergence.
Keyboard users can select rows with Enter/Space and scroll table regions.

## Rebuild opening-position evidence

Ordinary site builds use the tracked compact report and require no corpus files.
Regeneration requires the separate full lab's retained, hash-matching opening
index and PGNs. Install the existing DuckDB/chess dependencies, then run:

```sh
uv run --locked --offline --no-editable python scripts/build_opening_positions.py --corpus-root /path/to/full-lab
uv run --locked --offline --no-editable python scripts/summarize_opening_positions.py --snapshot work/opening-positions/published/SNAPSHOT_ID
```

Use the extraction command's printed snapshot path. Output stays in ignored
`work/opening-positions/`; never put it inside the source corpus. The plan reserves
6 GB of free disk and caps derived storage at 8 GB. Per-source hash-checked shards
support resumption. Summary uses a 1 GB DuckDB memory cap and 2 GB spill cap. After
reviewing a regenerated report, refresh the checkpoint's hashes for the report,
plan, contract and two extraction/aggregation scripts together. The website rejects
source/cohort drift, changed receipt hashes, invalid boards/routes/continuations,
inconsistent frequencies and impossible coverage. It generates SVGs only for the
published bounded rankings; game-level data remain local.

## Publication and acceptance

[The Pages workflow](../.github/workflows/pages.yml) runs on pushes to `main`,
pull requests, or manual dispatch. Pull requests build and check; only `main`
deploys to the `github-pages` environment. Pages uses the GitHub Actions source.
The build installs the locked docs extra, checks the generator and its regression
tests, and uploads only the generated static output. Deployment receives the
minimal Pages/OIDC permissions; no personal-provider secret is supplied.
Existing offline integrity CI remains separate. Public static hosting requires
no cloud database or continuously running application; Actions usage remains
subject to the owner's GitHub plan.

The build checks local link targets and anchors, same-repository GitHub
`blob/main` targets against the checkout, and frozen case/run hashes. External
sites and historical GitHub revisions are outside this offline check. Its
`site-build.json` records source/output hashes, source Git revision, generated
pages and zero live requests. The publication checkpoint records checks and
browser observations in [docs-site-checkpoint.json](../reports/docs-site-checkpoint.json).
Acceptance includes six reachable guide pages, intact full-report bytes, clear
unmeasured cases, working search/threshold/pipeline controls, visible demo
screenshots and usable mobile navigation. Numeric experiments retain their
original dates and evidence; deploying HTML does not create a new benchmark.
Only named public assets and sources enter the build. Ignored datasets, provider
responses, `.env` files, numbered cloud-sync copies and credentials are excluded.

On Opening learning, choose either move order and step backward or forward. After
six half-moves both routes share the same normalized opening position, while
earlier positions diverge. The builder draws every route and half-move into the
page; the script only shows the selected board. It validates the routes with the
existing pinned chess library. This is an illustrative walkthrough, not a trainer or a
measured improvement in learning. The complete rationale is maintained in
Markdown and uses the same visual style and navigation as the other guides.

On Live eval, read the raw pass rate first. Repair counts sit beside it.
The hard-fail panel is Sol's `boundary_budget` rows unless a later receipt
adds another high-severity miss. Charts are inline SVG. The wide case chart
scrolls inside its frame on a narrow screen. The page is rebuilt from
`reports/live-eval-receipt-*.json` whenever the site is built.

On Trace explorer, choose a recorded trace, then filter spans by status or
kind. The page is rebuilt from `reports/coach/traces/*.jsonl` when those
files exist, otherwise from the synthetic fixtures in `tests/fixtures/traces/`.
This checkout currently publishes the fixture traces. No live coach receipt
is recorded.

Portfolio shows the latest move-quality results beside the current project
overview. The architecture cards use the diagram in root `PORTFOLIO.md`.
The model tiers and prices match the [full results](MOVE_QUALITY_RESULTS.md).

## Shared appearance

[The visual style guide](DESIGN.md) explains the Inter heading/body font roles,
shared palette, licensing and screenshot refresh process. Fonts are bundled in
both the site and local dashboard; no runtime font-service connection is needed.
Demo images are constrained to 760px and link to their full-size originals.


The corpus selector defaults to the Elite reference cohort (240,086 training
games), with broader public (802,260) and combined views. These counts come from
[the checked corpus report](../reports/opening-corpus.json), not runtime database
queries. The website publishes no account PGNs or full warehouses; its downloadable
PGN example contains authored fixtures. Research sources use
stacked cards; ordinary article tables align to the prose reading width.

## Site review improvements

The current pages have distinct descriptions, self-canonical URLs,
Open Graph and Twitter sharing tags, a shared 1200×630 PNG preview and SVG/ICO
favicons. The homepage canonical URL is the directory URL. Sharing metadata is
checked locally; provider preview caches may need to be refreshed after deployment.
The original full report remains a byte-preserved historical artifact.

The homepage promotes counts from the reconciled corpus report, the restored
Elite position publication, the Decisions historical routing score, and the
matching paired-answer checkpoints. The position file is not on the branch
tip; the Pages build restores it before generation, and the preview fails
closed with the same missing-file error as the transpositions page. These
checks establish agreement among retained artifacts; they do not rerun a live
evaluation or rebuild the bulk corpus. The Analyze games preview is a PGN
teaser and has no count.
The full question table is collapsed by default and has a wider Question column
inside a keyboard-focusable horizontal scroll region. The frozen report opens
through a link rather than a nested iframe. Mobile navigation scrolls away with
the page. Maintain visible keyboard focus and the approved 78ch reading measure.

The favicon is an original geometric rook; the sharing card is original
typographic artwork. Neither depicts a measured result. They are tracked public
assets and require no runtime image service.


## Local game imports

Serve the build over HTTP; module workers require a secure context (HTTPS or
localhost). Choose UTF-8 Chess.com/Lichess PGNs, select a player per provider, and
analyze selected White games. Try the authored example without an account export.
Imports replace the current session, run in a dedicated worker and use no network
or browser persistence. The import page blocks runtime connections with
`connect-src 'none'`. Clear, cancellation, reload and the 60-second processing
limit terminate the worker. Downloaded summaries remain on the user's device.
The limits are 20 files, 10 MiB, 5,000 framed games, 1,000 plies per game and
32 nested variation levels. Caps reject the session; malformed framing contributes
no partial file. Unsupported completed-game records receive visible dispositions.

The canonical-key and normalization checks compare the browser's pinned chess.js
implementation with independent python-chess replay. Node 24 is used for browser
logic tests in offline CI. No npm install or runtime CDN is needed:

```sh
node --test --test-isolation=none tests/js/game_import.test.mjs tests/js/dashboard.test.mjs
uv run --locked --offline --no-editable --extra docs pytest -q tests/test_game_import.py tests/test_docs_site.py
node scripts/check_game_import.mjs work/game-import-performance.json
```

The performance script generates at most 5,000 unique-ID authored 20-ply games;
it does not read account files or contact either provider. Its timings are local
fixture evidence, not guarantees for long games, mobile hardware or account history.
See [the verification receipt](../reports/game-import-verification.json).


## Dashboard acceptance before PR 3

John accepted [the deployed Pages dashboard](https://jfkbot.github.io/chess-analytics-lab/dashboard.html)
as the Streamlit replacement on **2026-11-23 18:49 CT (America/Chicago)**.
The live `site-build.json` reports source `214a20b`
(`214a20bdadd9bcbd34deac219d9408a59cbd7088`), from
[Pages run 45264591067](https://github.com/jfkbot/chess-analytics-lab/actions/runs/45264591067).
This was the #105 main deploy after #103's publication at `bb65063`, not a PR
preview. The site root is https://jfkbot.github.io/chess-analytics-lab/.
PR 2's acceptance gate is complete. PR 3 retired the hosted repository code;
local six-view Streamlit remains. John has deleted the Community Cloud app.
[ADR 0120 evidence](adr/0120-replace-hosted-streamlit-with-static-dashboard.md#pr-2-acceptance-and-pr-3-implementation-evidence)
records the rollout and the rollback procedure.

The Pages build exports only the two committed public inputs. It opens an
in-memory DuckDB connection over the Parquet file, with no warehouse, MetricFlow,
model, or download. String dictionaries and per-grain columns keep the generated
JSON compact. Inter, the shared site tokens and the 1120px outer canvas remain.
The Lab navigation includes Dashboard. Layout uses four equal tracks on desktop
and two on phones; SAN full moves wrap as units. Count axes start at zero;
clock error rates start 10% below the lowest displayed rate and end at the highest
displayed rate, with the actual domain shown in the axis caption.

Games, results, periods, positions and transpositions use only `rated_public`,
even when the date range includes the elite reference month. The default range
is 2025-12-01 through 2026-08-01. Games shows 770,626 after the ten-game cell floor;
the nine period bars total 802,260 before the ten-game cell floor. Clock slices
and game samples remain the separate August prefix. With Color set to All,
Win/Loss/Draw rates explicitly say White perspective; a selected color names
that side.

Date, time control, color, rating band and opening family apply where each grain
stores them. Captions identify unsupported filters and labelled full-window or
August fallbacks. Carried dimensions stay applied through a date fallback, and
an unmatched cut stays empty. An empty period date range stays empty too.
The KPI strip is Games / Win / Loss / Draw, then Positions / Rating diff /
Game length / Clock error. Six KPIs compare the previous equal block only when
months, cohort and period spans are comparable. Clock bars count evaluable moves;
cards also name eligible moves. The game sample is hash ordered, deduplicated,
and capped at twelve matches, from the published six-opening-per-cell sample.
Live-eval receipts stay on their separate page.

`site-build.json.sources` records byte hashes for both inputs. Cube scope includes
path, row count, grain counts, mixed populations and site source revision, with
no cube mart id. Extract scope contains the validated build record and the
`game_draw_rate` receipt's mart id; those fields describe the extract only.
The generated JSON hash is in `outputs`. Both input-change tests and a
change-during-export guard prevent stale input/hash pairings.

Run the offline regression checks after installation:

```sh
uv sync --locked --no-editable --extra docs --extra dbt --extra dashboard --extra mcp --extra ml --reinstall-package chess-analytics-lab
uv run --locked --offline --no-editable --extra docs --extra dbt --extra dashboard --extra mcp --extra ml python scripts/materialize_opening_positions.py
uv run --locked --offline --no-editable --extra docs --extra dbt --extra dashboard --extra mcp --extra ml pytest -n auto
.venv/bin/ruff check .
.venv/bin/ruff format --check .
uv run --locked --offline --no-editable --extra docs --extra dbt --extra dashboard --extra mcp --extra ml basedpyright
node --test --test-isolation=none tests/js/game_import.test.mjs tests/js/dashboard.test.mjs
uv run --locked --offline --no-editable --extra docs --extra dbt --extra dashboard --extra mcp --extra ml python scripts/ci_offline_generate.py --check
uv run --locked --offline --no-editable --extra docs --extra dbt --extra dashboard --extra mcp --extra ml python scripts/build_docs_site.py
wc -lc work/docs-site/dashboard.html work/docs-site/site-build.json work/docs-site/assets/dashboard.json
```

Run the pinned Biome check as configured in `biome.json` (the offline catalog
names its exact version). The Python exporter tests run in Pages CI. Offline CI
selects Node, its catalogued dashboard/import tests, and Python cube/export
coverage for dashboard assets, templates, tests, builder/analysis changes, and
either public input alone. Docs-only skips and full/failure selection remain
covered by the ADR 0100 classifier tests. Source edits require reinstalling the
wheel before verification. The materializer restores an existing pinned report;
it is preparation, not a download performed by imports, tests or the site build.

For subsequent dashboard changes, recheck the public page at **1280px and
390px**, including these interactions:

1. Verify equal sibling widths, four/two grid tracks, the eight-card KPI order,
   readable horizontal labels, data labels, unbroken SAN full moves and unclipped
   marks. Check the count and clock-rate baselines.
2. Exercise every filter and a combination. Select a time control absent from
   clock slices, and a family absent from positions: both cuts stay empty.
   Check unsupported-grain captions and an explicitly labelled August fallback.
3. Select a comparable published month and inspect prior-period deltas; verify
   that gaps or incompatible windows do not produce a comparison.
4. Drill family → line → position → continuations, use breadcrumbs and Back,
   then reset. Open transposition boards and inspect the other-orders rule.
5. Select each clock band, exercise color/rating/opening/time cuts and confirm
   the twelve-game cap, sample caption and eligible/evaluable distinction.
6. Expand provenance. Compare both input hashes and extract build fields with
   `site-build.json`; confirm extract metadata is never labelled cube lineage.

The deployed-page acceptance is recorded above and in ADR 0120. A PR artifact
or local fixture check alone cannot establish deployed acceptance. The Community
Cloud app has been deleted.
