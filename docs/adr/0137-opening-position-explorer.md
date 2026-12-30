# 0137. Opening position explorer

- Status: proposed, accepted on merge
- Date: 2026-12-30

## Motivation

[Transpositions](https://jfkbot.github.io/chess-analytics-lab/transpositions.html)
starts with ranked White decisions. Selecting a board shows observed routes
and labels from games that reached it (`scripts/build_docs_site.py:1585-1593`,
`scripts/templates/opening_positions.html.j2:1-24`). A game's opening name
and ECO can depend on moves played later. The five examples describe those
games and cannot define the position (`docs/TRANSPOSITIONS.md:43-55`).

The learning walkthrough reaches one board by `1.d4 Nf6 2.c4 e6 3.Nf3 d5`
or `1.d4 d5 2.c4 e6 3.Nf3 Nf6` (`scripts/templates/transpositions.html.j2:18-22`).
Both should show the same lines, including “Catalan Opening: Open Defense”
(E04) and “Queen's Gambit Accepted” (D24). Which other named lines
pass through that board? How often did the retained games reach it, and
by which routes? This record plans a playable board for a later build PR.

## Decision

Link a separate static `opening-explorer.html` from Transpositions. Keep
the existing rankings and the illustrative learning walkthrough intact
(`docs/TRANSPOSITION_LEARNING.md:5-17`). After each half-move look up the
board independently in a named-line index and in published game counts.
Either result can exist alone. No application server or live calls.

### One position key

Use standard chess and `standard-fen-first-four-legal-ep-1.0`. The key is
the exact EPD string from python-chess 1.11.2 `Board.epd()` without operations.
Join piece placement, side to move, castling rights and en passant with
single spaces. Keep a target square only if at least one en passant capture
is legal. Use `-` after `1.e4` or when the only capturing pawn is pinned.
Keep `d6` after `1.e4 a6 2.e5 d5`. Ignore clocks and repetition history.

ADR 0134 specifies four fields (`docs/adr/0134-offline-move-quality-eval.md:49-51`).
Its builder takes the first four fields of default `board.fen()`
(`scripts/build_move_quality_v1_cases.py:54-55`). That default is
`en_passant="legal"`, explicit in `scripts/build_opening_positions.py:36-37`.
Both builders and EPD agreed at all 37,700 visits in the replay below.
The corpus retains the key alongside a shortened digest
(`contracts/opening_positions.json:6-8`, `scripts/build_opening_positions.py:73-91`).
Join on the string. In the browser use the same four fields as
`site/assets/game-import-core.mjs:15` with default chess.js `fen()`, which
checks king safety (`site/assets/vendor/chess-1.4.0.mjs:1928-1964`).

### Named lines

Vendor the five original TSVs from [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings/tree/468fab651fdf9d85683f1536b60a90c069b45c32)
at `468fab651fdf9d85683f1536b60a90c069b45c32` (2026-12-29).
Retain attribution, the [README](https://raw.githubusercontent.com/lichess-org/chess-openings/468fab651fdf9d85683f1536b60a90c069b45c32/README.md)
and [CC0 1.0 Universal dedication](https://github.com/lichess-org/chess-openings/blob/468fab651fdf9d85683f1536b60a90c069b45c32/COPYING.txt).
Verify original bytes before decoding. The ASCII SHA-256 manifest below
uses two spaces before each filename and LF after every line, including
the last. Its SHA-256 is
`1ac4c8db9e0d2e8be79a5518149ba98385c80e8f473c4e32a4fa9e49fb37d5a8`.

```text
3282e4c9155289a29224f9a85fba0decb46efa35c2fa5e39662d2ac48fb0f793  a.tsv
1caf6e1d6c95bb98a146d2fbd762aec8509941bc690629a7b32a97a236d7f6e1  b.tsv
ebae9b555b1d2b9384865f6085ee51c30779aa5d4572d447901b43d173a3f571  c.tsv
1cf4057a8aece94f27bb3f278ad410ee2844831a642364eeceaafa091dbcceda  d.tsv
c77173d82ed8a4a08605857b2cabf93bdbd18d208c8158c38029ae4fbb6085f7  e.tsv
```

1. Read UTF-8 columns `eco`, `name`, `pgn` in file and row order. Assign
   consecutive zero-based line IDs. Replay each PGN mainline legally from
   the standard start. Fail on malformed rows, unconsumed moves or illegal
   play and report the file, row and failing move.
2. After every ply from 1 through the final move, emit
   `(EPD, line ID, name, ECO, ply, side)`. Include intermediate positions,
   repeated visits at different plies and all lines sharing a name or ECO.
   At the initial board prompt for a first move. There is no ply-zero row.
3. Side means the mover who reached the board, White on odd plies and
   Black on even plies. Display that side, move number `(ply + 1) // 2`
   and ply from the source line, independently of the user's move count.
   The TSVs have no side field. Include White systems and Black defenses
   together without assigning ownership from a name, ECO or last mover.
4. Return every visit for the key, regardless of the path played. Show
   the full name, ECO code and SAN line with the arrival marked. Distinguish
   lines ending here from those continuing. A shared prefix alone proves
   no transposition.

### Static index and offline build

Local replay of the pinned 395,074 TSV bytes with python-chess 1.11.2
found 3,865 legal lines, zero illegal moves, 7,982 distinct positions
after the start and 37,700 visits. The longest line has 36 plies.
307 names occur on multiple lines. The busiest board, after `1.e4`,
matches 2,032 lines.

| Measured compact JSON | Raw bytes | Gzip bytes |
|---|---:|---:|
| Lines only | 417,202 | 52,346 |
| Lines and EPD to line ID/ply pairs | 1,276,277 | 211,848 |

Generate `assets/opening-index-v1.json` into the Pages output only. Choose
the expanded form so phones can look up a board without replaying every
line. Store `lines` as arrays of `[eco, name, space-separated UCI]` and
`positions` as EPD to lists of `[line ID, ply]` sorted by ID then ply.
Derive side from ply. Include schema and key versions, source commit,
manifest digest and parser version. Use compact UTF-8 with sorted object
keys and no timestamps. Cap this file at 1,500,000 raw bytes and 250,000
gzip bytes (level 9, mtime 0). Load it once on the explorer page only.

CI builds and tests the index offline from tracked inputs with locked
dependencies. Use a small fixture for corpus tests in a clean checkout.
Pages already stages the checked rankings before site generation
(`.github/workflows/pages.yml:26-29`). That separate restore can fetch a
pinned blob (`scripts/materialize_opening_positions.py:24-33`). Keep it
outside the offline builder. With the report staged, verify it through
`scripts/build_docs_site.py:617-638` and `scripts/build_docs_site.py:671-678`.
Fail publication on missing or changed inputs. Never download games,
fetch upstream packages or substitute fixture counts during the build.

### Observed games and routes

Extract only `cohorts[cohort].views.all.positions` from the materialized
`reports/opening-positions.json:24128-24133` and
`reports/opening-positions.json:57622-57627` into a separate static JSON
file capped at 64,000 raw bytes. Include snapshot IDs, windows and
denominators. Key by cohort and full `position_key`. Take the union of the
top 20 recurring and top 20 transposing boards once per key. Never add
family or lens counts. The 1,000-game minimum selects families only
(`config/opening-positions.json:3-13`, `contracts/opening_positions.json:18-26`).

Show the game count and eligible total for each cohort separately with
fixed windows and no date slicing
(`reports/opening-positions.json:66254-66335`,
`docs/TRANSPOSITION_LEARNING.md:53-72`).

| Cohort | Observed window | Eligible games |
|---|---|---:|
| `elite_reference` | Curated 2025-11-01 through 2025-11-30 | 240,086 |
| `rated_public` | Nine ordered first-day prefixes, December 2025 through August 2026 | 802,260 |

Count each game once per board at its earliest White decision on even
plies 6–20. This window applies to corpus visits, independent of the
user's current ply. Repetition prefixes count toward games only. Show
the reported distinct acyclic route count and up to three published
acyclic SAN arrivals with their counts. Divide route counts by all games
at that board (`contracts/opening_positions.json:9-22`, `docs/TRANSPOSITIONS.md:5-19`).

Apply the dashboard floor of 10 games separately to each board and
each displayed route (`src/chess_analytics/dashboard_cube.py:35-36`).
Keep the board total even with fewer than two visible routes. Label the
examples as partial. The cube skips null-family views and requires two
surviving routes for its `transposition` summary and `transposition_route`
rows (`src/chess_analytics/dashboard_cube.py:365-371`,
`src/chess_analytics/dashboard_cube.py:1069-1111`). Its summary `ply`
counts retained routes. It cannot supply line depth or all-opening totals.

For an absent or suppressed board show “No published count in this window”
for that cohort. Never infer zero. Distinguish “No published route with 10+ games”,
“No matching named line” and an asset load error. Keep board play working
on a data error and clear stale results on every move.

### Board and navigation

Reuse the vendored chess.js 1.4.0 rules module and its recorded npm
integrity, tarball and module hashes (`site/assets/vendor/chess-js-provenance.json:2-11`).
The unchanged `dist/esm/chess.js` is 107,052 bytes, SHA-256
`76c7c34f0e2e9ab076521a5d6fe786a9cce537bb1b6f29d32a9c9970b5b232d2`.
Retain the copyright, conditions and disclaimer of its GPL-3.0-compatible
[BSD-2-Clause license](https://raw.githubusercontent.com/jhlywa/chess.js/v1.4.0/LICENSE).
Build a small project-owned HTML/CSS board with the site's python-chess
piece SVGs (`scripts/build_docs_site.py:762-766`, `THIRD_PARTY_NOTICES.md:63-68`).

Support click or tap to select and move, promotion choice, arrow-key
square navigation, Enter or Space to select and Escape to cancel. Label
squares and pieces, show focus and announce turn, errors and match count.
Provide Back and Forward by ply, reset and selectable SAN history. Playing
from an earlier ply replaces the continuation. Opening a matching line
loads its route at the highlighted ply with its remaining moves available.
Restore route and cursor on browser Back and Forward. Page through results
50 at a time with the total visible and every match reachable.

At 1280px use equal-width cards in each row. At 390px stack them without
horizontal page scrolling. Give sibling cards the same title format and styling,
at least 1.5 body line height and 1rem padding. Wrap long names and keys.
Keep each SAN full move together, including its number and both moves
when present. Wrap only between full moves.

## Alternatives and limits

The Lichess explorer API needs live requests and has its own population.
Live calls are excluded. Recorded labels miss unplayed lines and can use
later moves. Matching only terminal boards misses intermediate visits.
A move-prefix tree alone misses other paths to the same position.

The current all-openings rankings contain only 20 distinct boards per
cohort. Local comparison by EPD found named lines for all 20 Elite boards
and 18 public boards. Keep both unmatched public boards. A match does
not establish which opening a player intended. The cohorts cannot estimate
personal frequency, move quality or learning gains. A source update needs
a new pin, measurements and size checks.

## Acceptance criteria for the build PR

- Rebuild twice offline with identical bytes, verify pins and licenses,
  reproduce the replay counts and report actual sizes against both budgets.
  Corrupt inputs, illegal SAN and oversized output must fail the build.
- Compare Python and chess.js keys on every line. Test legal, absent and
  pinned en passant, castling rights, turn, clock differences, repetitions,
  duplicate names and arrivals at different plies.
- Replay both move orders above. Local replay found the same 92 lines
  via seven distinct prefixes at ply 6. Both paths must show 6,431 Elite
  games, 28 acyclic routes and
  examples with 2,140, 1,716 and 484 games
  (`reports/opening-positions.json:24421-24424`,
  `reports/opening-positions.json:24457-24465`,
  `reports/opening-positions.json:24492-24513`). This key is absent from
  the public all-openings ranking. Test 9 versus 10 games and each
  missing-data state independently.
- Exercise both widths with keyboard and pointer, branching, history,
  promotion, illegal moves, long names and all 2,032 first-move matches
  after `1.e4`. Check wrapping, focus, zero console errors and no external
  requests. Retain screenshots and the offline test results.
