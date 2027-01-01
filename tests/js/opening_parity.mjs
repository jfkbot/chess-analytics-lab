import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { positionKey } from '../../site/assets/game-import-core.mjs';
import { Chess } from '../../site/assets/vendor/chess-1.4.0.mjs';

for (const [fen, key] of JSON.parse(readFileSync(0, 'utf8'))) {
  assert.equal(positionKey(new Chess(fen)), key);
}

const { lines, positions } = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const visits = {};
for (const [id, [, , moves]] of lines.entries()) {
  const board = new Chess();
  for (const [offset, uci] of moves.split(' ').entries()) {
    board.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
    (visits[positionKey(board)] ??= []).push([id, offset + 1]);
  }
}
assert.deepEqual(visits, positions);
