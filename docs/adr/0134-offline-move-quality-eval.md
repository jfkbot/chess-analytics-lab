# 0134. Offline move-quality evaluation

- Status: proposed, accepted on merge
- Date: 2026-12-30

## Motivation

The analyst and the local engine tools can already report a depth-limited
score for a position ([ADR 0078](0078-engine-grounded-checked-tools.md),
[ADR 0079](0079-engine-tool-evaluation.md)). That measurement checks tool
contracts. It does not ask whether a model can name a strong move, or judge
a candidate move, on held-out positions.

This record plans that measurement. The first pull request after this one
adds an offline case set, a reference recorder, a scorer, and a dry-run
command. It does not call a model, does not spend money, and does not claim
a live result.

## Decision

Freeze one held-out set, `move_quality_v1`, of 100 positions. Score two
question types. Treat Stockfish answers as depth-limited evidence, not as
ground truth. Keep fixture, replay, and any later live result separate.

### Question types

Each case is one of:

1. **Best move.** The question shows a FEN and asks for one legal move.
2. **Candidate move.** The question shows a FEN and one legal candidate,
   and asks whether that candidate is acceptable.

A refusal is a scored outcome. An illegal move is a miss.

### Case selection

The 100 positions are drawn deterministically from committed fixtures,
mainly `tests/fixtures/live_eval_100.pgn`, plus the other tracked PGN
fixtures when they add a legal position. Those fixture games are short, so
the builder continues each game with a fixed capture-preferring rule until
the board is simplified or ply 80. When two moves otherwise tie, the game
site breaks the tie, so identical fixture openings can diverge. The
continuation is a pure function of the recorded moves and the game site.
It is not a sample of human play.

Positions are unique by the first four FEN fields. The set is stratified by
phase and by a difficulty label that does not use the engine:

| Phase | Rule |
|---|---|
| Opening | Ply 20 or earlier, and not an endgame |
| Middlegame | After ply 20, and not an endgame |
| Endgame | At most 10 pieces besides the kings, or no queens and at most 12 such pieces |

| Difficulty | Rule |
|---|---|
| Hard | In check, at least three captures, or at most six legal moves |
| Easy | Not hard, and either ply 10 or earlier or a material gap of at least five pawns |
| Medium | Everything else |

Within each of the nine buckets the builder sorts positions by SHA-256 of
the FEN and takes a fixed quota so the frozen file has 100 cases. Half the
cases, as evenly as the quotas allow, are best-move questions. The rest are
candidate-move questions. The candidate is the move played from that
position in the source or continued game when that move is legal; otherwise
it is the first legal UCI move.

The split field is `holdout`. These positions are not a development set.
Once a live run inspects them, they stay retired for any later claim of
untouched performance.

The case file stores engine-independent fields only. The case-set hash is
the SHA-256 of canonical JSON: cases sorted by id, then `sort_keys=True`.
The manifest records that hash and the case-file hash.

### Reference answers

`scripts/reference_move_quality_v1.py` searches with a direct UCI process.
It does not call the checked tools and it does not call a model. When
`config/engine.json` is missing, the binary is missing, or the configured
hash does not match the file, the script prints a skip and exits 0.

The pinned search matches the existing local engine settings: one thread,
16 MB hash, hash cleared before each search, depth 12, analyse mode on,
strength limiting off, NNUE on when the engine offers those options. The
recorder sets MultiPV to the number of legal moves, capped at 64, so every
legal move can receive a score. Two fresh sessions must agree on best move
and on each recorded score. The reference stores the binary SHA-256, the
UCI name, depth, MultiPV, and the per-move scores.

A mate score is kept as a mate. For centipawn arithmetic only, mate in
`n` is treated as `100000 - 100*n` from the winner's side. That conversion
is a scoring convenience. It is not a claim that mate equals a centipawn
count.

The acceptable-move set is every legal move whose score is within 50
centipawns of the best recorded move. A blunder is a legal move whose
centipawn loss is greater than 200. Both thresholds are part of this
freeze.

The Ubuntu `stockfish` `16-1build1` binary already named in ADR 0078 and
ADR 0079 is the intended pin: `/usr/games/stockfish`, SHA-256
`00628bd9c9855c1b7ff93d7f8d51b413586cdc6336fe637f9a14a61531a05aca`. A
different binary is a skip, not a silent rewrite of the reference.

### Metrics

The scorer reports, separately for each arm:

| Metric | Meaning |
|---|---|
| Legal-move rate | Best-move answers that name a legal move, over answered best-move cases |
| Top-1 match | Best-move answers that equal the recorded best move |
| In-tolerance rate | Best-move answers in the acceptable set, and candidate answers whose yes/no matches that set |
| Average centipawn loss | Mean loss of legal best-move answers against the recorded best move, omitting answers where either score is a mate |
| Blunder rate | Legal best-move answers with loss greater than 200 |
| Refusal rate | Answers marked refused, over all cases |
| Cost per correct answer | Total recorded cost divided by the count of correct answers; replay cost is 0 |

Correct means: a best-move answer in the acceptable set, or a candidate
answer whose yes/no matches membership in that set. Illegal answers and
refusals are not correct.

### Arms and like-for-like rules

Two arms are planned:

- **No engine tool.** The model sees the position and must answer from
  that text.
- **Engine tool.** The model may use the existing local engine tools, then
  answer.

A later comparison of models inside one arm requires the same instructions
hash. The two arms have different instructions, because one arm may call a
tool. Replay files record the arm and the instructions hash they used.

### Offline scoring in this checkout

The scorer lives in a new module. It does not edit `evaluation.py`,
`live_score.py`, `live_runner.py`, or any other file in
`live_runner.FROZEN_FILES`. Unit tests use recorded references and replayed
answers. They do not open a network socket. CI does not download Stockfish.
If no engine is configured, reference comparison skips and does not fail
the suite. The dry-run command scores a replay file and prints the metrics.
It does not read an API key.

### Future live run

A live run is out of scope here. When John later authorizes one, the plan
is:

- Send the same frozen cases through OpenRouter.
- Compare about four or five named models.
- Run both arms, with the instructions hash held fixed inside each arm.
- Recheck prices on the day of the run.
- Set an explicit finite spending cap for that run.
- Start only after John approves that cap in writing.

This record does not set the cap and does not treat unused credit as
permission. Live calls stay disabled until personal configuration and that
cap exist ([ADR 0089](0089-llm-quality-evaluation.md)).

## Threats to validity

The 100 positions come from synthetic fixtures and a fixed continuation,
not from a random sample of Lichess games. A score on this set does not
transfer to other openings, ratings, or time controls.

Stockfish at depth 12 can disagree with a deeper search, with another
build, or with another CPU. Node counts already moved in earlier engine
checks. The reference is depth-limited evidence.

The 50 and 200 centipawn lines are chosen cuts. A different cut would
change the acceptable set and the blunder rate.

Difficulty labels ignore the engine. A position marked easy can still be
hard for a model, and the reverse.

The no-engine arm can still recall famous positions. The with-engine arm
can copy the tool's best move, which measures tool use more than chess
judgment.

Fixture games and continued games are public in this repository. A model
trained on this checkout could have seen the FENs. That is another reason
the set is a frozen holdout for this project, not a general chess test.

A replay score is a harness check. It is not a model result.

## Implementation steps

1. Land this ADR and its `docs/DECISIONS.md` row.
2. Add the case builder, the frozen 100-case file, and the manifest.
3. Add the reference recorder that skips when no engine is configured.
4. Add the scorer, recorded replay fixtures, unit tests, and the dry-run
   command.
5. Describe the measurement in plain words in `docs/ENGINE.md`.

## Consequences

The repository can score replayed move answers offline, with no key and
no Stockfish in CI. A later live run still needs its own freeze, a fresh
price check, and John's approved cap. Historical engine_v1 cases, live-eval
receipts, and frozen analyst files stay as they were.
