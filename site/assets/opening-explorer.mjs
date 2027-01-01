import { positionKey } from './game-import-core.mjs';
import { Chess } from './vendor/chess-1.4.0.mjs';

const byId = (id) => document.getElementById(id);
const number = (n) => n.toLocaleString('en-US');
const pieces = { p: 'pawn', k: 'king', n: 'knight', q: 'queen', r: 'rook', b: 'bishop' };
const side = (color) => (color === 'w' ? 'White' : 'Black');
const start = positionKey(new Chess());
const pageSize = 50;

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

// Keep full moves intact in history, example routes and matching lines.
function notation(moves, render = (move) => move) {
  const fragment = document.createDocumentFragment();
  for (let i = 0; i < moves.length; i += 2) {
    const pair = element('span');
    pair.append(`${i / 2 + 1}.`, render(moves[i], i + 1));
    if (moves[i + 1]) pair.append(' ', render(moves[i + 1], i + 2));
    fragment.append(pair, ' ');
  }
  return fragment;
}

function replay(uci) {
  const game = new Chess();
  return uci.map((move) =>
    game.move({ from: move.slice(0, 2), to: move.slice(2, 4), promotion: move[4] }),
  );
}

let board = new Chess();
let route = [];
let cursor = 0;
let selected = null;
let page = 0;
let index;
let counts;

const squares = new Map();
let focusSquare = 'e2';
function focus(square) {
  squares.get(focusSquare).tabIndex = -1;
  focusSquare = square;
  const button = squares.get(square);
  button.tabIndex = 0;
  button.focus();
}

function drawBoard() {
  const targets = selected ? board.moves({ square: selected, verbose: true }) : [];
  const last = route[cursor - 1];
  for (const [square, button] of squares) {
    const piece = board.get(square);
    const target = targets.some((move) => move.to === square);
    button.classList.toggle('target', target);
    button.classList.toggle('last', last?.from === square || last?.to === square);
    button.setAttribute('aria-pressed', selected === square);
    const label = piece ? `${side(piece.color)} ${pieces[piece.type]}` : 'empty';
    button.setAttribute('aria-label', `${square}, ${label}${target ? ', legal destination' : ''}`);
    const symbol = piece ? piece.color + piece.type.toUpperCase() : '';
    if (button.dataset.piece === symbol) continue;
    button.dataset.piece = symbol;
    button.replaceChildren();
    if (piece) {
      const image = element('img');
      image.src = `assets/pieces/${symbol}.svg`;
      image.alt = '';
      image.draggable = false;
      button.append(image);
    }
  }
}

function select(square, message = '') {
  selected = square;
  byId('feedback').textContent = message;
  drawBoard();
}

function play(move) {
  navigate([...route.slice(0, cursor), move], cursor + 1);
}

function activate(square) {
  focus(square);
  if (selected === square) return select(null);
  if (board.get(square)?.color === board.turn()) return select(square);
  if (!selected) return select(null, `Select a ${side(board.turn())} piece first.`);
  const choices = board.moves({ square: selected, verbose: true }).filter((m) => m.to === square);
  if (!choices.length) return select(selected, `Illegal move from ${selected} to ${square}.`);
  if (!choices[0].promotion) return play(choices[0]);
  const dialog = byId('promotion');
  dialog.returnValue = '';
  dialog.onclose = () => {
    const move = choices.find((m) => m.promotion === dialog.returnValue);
    if (move) play(move);
    else select(null);
    focus(square);
  };
  dialog.showModal();
}

for (let rank = 8; rank >= 1; rank--) {
  for (let i = 0; i < 8; i++) {
    const file = 'abcdefgh'[i];
    const square = file + rank;
    const button = element('button');
    button.dataset.square = square;
    button.dataset.rank = i === 0 ? rank : '';
    button.dataset.file = rank === 1 ? file : '';
    button.tabIndex = square === focusSquare ? 0 : -1;
    button.classList.toggle('dark', board.squareColor(square) === 'dark');
    button.onclick = () => activate(square);
    button.onkeydown = (event) => {
      if (event.key === 'Escape') return select(null);
      const delta = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[
        event.key
      ];
      if (!delta || event.altKey || event.metaKey) return;
      event.preventDefault();
      const next = 'abcdefgh'[i + delta[0]] + (rank + delta[1]);
      if (squares.has(next)) focus(next);
    };
    squares.set(square, button);
    byId('board').append(button);
  }
}

function navigate(moves, ply, save = true) {
  route = moves;
  cursor = ply;
  board = new Chess(route[cursor - 1]?.after);
  if (save) history.pushState({ moves: moves.map((m) => m.lan), ply }, '');
  page = 0;
  select(null);
  const turn = side(board.turn());
  byId('turn').textContent = board.isCheckmate()
    ? `${turn} is checkmated`
    : board.isStalemate()
      ? 'Stalemate'
      : `${turn} to move${board.inCheck() ? ' · Check' : ''}`;
  byId('cursor').textContent = `Ply ${ply} / ${moves.length}`;
  byId('back').disabled = !ply;
  byId('forward').disabled = ply === moves.length;
  byId('reset').disabled = !moves.length;
  byId('position-key').textContent = positionKey(board);
  byId('examples').hidden = positionKey(board) !== start;
  const san = notation(moves, (move, step) => {
    const button = element('button', move.san);
    button.setAttribute('aria-label', `Ply ${step}, ${move.san}`);
    if (step === ply) button.setAttribute('aria-current', 'step');
    button.onclick = () => {
      navigate(route, step);
      byId('history').querySelector('[aria-current]').focus();
    };
    return button;
  });
  byId('history').replaceChildren(san);
  renderLines();
  renderCounts();
}

function openRoute(moves, ply) {
  navigate(moves, ply);
  focus(moves[ply - 1].to);
  byId('board').scrollIntoView({ block: 'center', behavior: 'instant' });
}

byId('back').onclick = () => navigate(route, cursor - 1);
byId('forward').onclick = () => navigate(route, cursor + 1);
byId('reset').onclick = () => {
  navigate([], 0);
  focus('e2');
};
for (const [id, uci] of [
  ['knight-first', 'd2d4 g8f6 c2c4 e7e6 g1f3 d7d5'],
  ['center-first', 'd2d4 d7d5 c2c4 e7e6 g1f3 g8f6'],
]) {
  const moves = replay(uci.split(' '));
  byId(id).append(notation(moves.map((m) => m.san)));
  byId(id).onclick = () => openRoute(moves, moves.length);
}

function lineCard([id, ply]) {
  const [eco, name, uci] = index.lines[id];
  const moves = replay(uci.split(' '));
  const card = element('article');
  card.className = 'explorer-card';
  const title = element('h3', name);
  title.prepend(element('span', eco), ' ');
  const ending = ply === moves.length ? 'Ends here' : 'Continues';
  const mover = ply % 2 ? 'White' : 'Black';
  const arrival = element('p', `${mover} · Move ${Math.ceil(ply / 2)} · Ply ${ply} · ${ending}`);
  const san = element('div');
  san.className = 'san';
  san.append(
    notation(moves, (move, step) => (step === ply ? element('mark', move.san) : move.san)),
  );
  const button = element('button', 'Open line');
  button.onclick = () => openRoute(moves, ply);
  card.append(title, arrival, san, button);
  return card;
}

function renderLines() {
  const summary = byId('summary');
  const matches = byId('matches');
  const list = byId('lines');
  list.replaceChildren();
  byId('pager').hidden = true;
  byId('range').textContent = '';
  const key = positionKey(board);
  try {
    if (index === null) throw new Error();
    const visits = index?.positions[key] ?? [];
    if (!index || key === start || !visits.length) {
      summary.textContent = matches.textContent = !index
        ? 'Loading named lines…'
        : key === start
          ? 'Play a first move'
          : 'No matching named line';
      return;
    }
    const prefixes = new Set(
      visits.map(([id, ply]) => index.lines[id][2].split(' ', ply).join(' ')),
    );
    const total = visits.length;
    const first = page * pageSize;
    const rows = visits.slice(first, first + pageSize);
    list.replaceChildren(...rows.map(lineCard));
    const label = `${number(total)} ${total === 1 ? 'match' : 'matches'}`;
    matches.textContent = `Named lines · ${label}`;
    summary.textContent = `${label} via ${number(prefixes.size)} distinct move ${prefixes.size === 1 ? 'order' : 'orders'}.`;
    byId('range').textContent =
      `${number(first + 1)}–${number(first + rows.length)} of ${number(total)}`;
    byId('pager').hidden = total <= pageSize;
    byId('previous').disabled = !page;
    byId('next').disabled = first + rows.length >= total;
  } catch {
    matches.textContent = summary.textContent = 'Could not load named lines';
  }
}

function changePage(step) {
  page += step;
  renderLines();
  byId('lines-title').focus({ preventScroll: true });
  byId('named-lines').scrollIntoView({ behavior: 'instant' });
}
byId('matches').onclick = () => {
  if (positionKey(board) === start) focus('e2');
  else changePage(0);
};
byId('previous').onclick = () => changePage(-1);
byId('next').onclick = () => changePage(1);

function cohortPanel(title, cohort, window) {
  const panel = element('section');
  const entry = cohort.positions[positionKey(board)];
  const eligible = number(cohort.denominator_games);
  panel.append(element('h3', title), element('p', `${window} · ${eligible} eligible games`));
  if (!entry) {
    panel.append(element('strong', 'No published count in this window'));
    return panel;
  }
  panel.append(
    element(
      'strong',
      `${number(entry.games)} games · ${number(entry.acyclic_routes)} acyclic routes`,
    ),
  );
  if (!entry.routes.length) panel.append(element('p', 'No published route with 10+ games'));
  else {
    panel.append(element('p', 'Partial examples · share of all games at this board'));
    for (const { san, games } of entry.routes) {
      const row = element('div');
      row.className = 'explorer-bar';
      const moves = element('span');
      moves.append(notation(san.replaceAll(/\d+\./g, '').split(' ')));
      row.append(
        moves,
        element('strong', `${number(games)} · ${((100 * games) / entry.games).toFixed(1)}%`),
      );
      panel.append(row);
    }
  }
  return panel;
}

function renderCounts() {
  const target = byId('counts');
  target.replaceChildren();
  if (counts === undefined) {
    target.textContent = 'Loading game counts…';
    return;
  }
  try {
    const { elite_reference: elite, rated_public: rated } = counts.cohorts;
    target.append(
      cohortPanel('Elite reference', elite, `Curated ${elite.windows[0].join(' through ')}`),
      cohortPanel(
        'Rated public',
        rated,
        'Nine ordered first-day prefixes, December 2025 through August 2026',
      ),
    );
  } catch {
    target.textContent = 'Could not load published game counts';
  }
}

async function load(name) {
  try {
    const response = await fetch(`assets/opening-${name}-v1.json`);
    if (!response.ok) return null;
    const data = await response.json();
    if (
      data.schema_version !== '1.0' ||
      data.position_key_version !== 'standard-fen-first-four-legal-ep-1.0'
    )
      return null;
    return data;
  } catch {
    return null;
  }
}

function restore(state) {
  const dialog = byId('promotion');
  if (dialog.open) {
    dialog.onclose = null;
    dialog.close();
  }
  navigate(replay(state?.moves ?? []), state?.ply ?? 0, false);
}
window.addEventListener('popstate', (event) => restore(event.state));
restore(history.state);
load('index').then((data) => {
  index = data;
  renderLines();
});
load('counts').then((data) => {
  counts = data;
  renderCounts();
});
