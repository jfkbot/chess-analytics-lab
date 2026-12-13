import assert from 'node:assert/strict';
import { test } from 'node:test';
import { barDomain, breadcrumb, climb, Cube, selectFamily, selectLine } from '../../site/assets/dashboard-core.mjs';

function payload(rows) {
  const grains = {};
  for (const row of rows) {
    const { grain, ...values } = row;
    grains[grain] ||= { columns: Object.keys(values), dictionaries: {}, rows: [] };
    grains[grain].rows.push(grains[grain].columns.map((key) => values[key]));
  }
  return { version: 1, grains, clock_ranks: {} };
}
const fixture = (rows) => new Cube(payload(rows));
const f = { start: '2026-08-01', end: '2026-08-31' };
const cell = { grain: 'result_cell', cohort: 'rated_public', period: '2026-08', period_start: '2026-08-01', period_end: '2026-08-31', time_control: '180+0', color: 'white', rating_band: '1400_1599', opening_family: 'Sicilian', games: 100, wins: 40, draws: 10, losses: 50, rating_diff: 5, mean_ply: 60 };

test('carried cuts stay empty; unsupported dimensions are captioned', () => {
  const cube = fixture([{ ...cell, grain: 'game_cell', color: null, rating_band: null }]);
  assert.equal(cube.query('game_cell', { ...f, time_control: 'never' }).length, 0);
  assert.equal(cube.collect('game_cell', { ...f, time_control: 'never' }).rows.length, 0);
  assert.deepEqual(cube.ignored('game_cell', { ...f, color: 'black', rating_band: '2000_plus' }), ['color', 'rating']);
});
test('rating subset and multiple filters intersect', () => {
  const cube = fixture([cell]);
  assert.equal(cube.query('result_cell', { ...f, rating_band: '1200_1599', color: 'white' }).length, 1);
  assert.equal(cube.query('result_cell', { ...f, rating_band: '1200_1599', color: 'black' }).length, 0);
});
test('prior periods require equal blocks, contiguous months, cohort and span', () => {
  const cube = fixture([{ ...cell, period: '2026-07', period_start: '2026-07-01', period_end: '2026-07-31', wins: 30 }, cell]);
  const cards = cube.kpis(f);
  assert.match(cards[1].detail, /\+10.0 pp vs prior/);
  assert.equal(cards[1].value, '40.0%');
  for (const change of [{ period: '2026-06' }, { cohort: 'other' }, { period_end: '2026-07-30' }]) {
    const other = fixture([{ ...cell, period: '2026-07', period_start: '2026-07-01', period_end: '2026-07-31', ...change }, cell]);
    assert.doesNotMatch(other.kpis(f)[1].detail, /vs prior/);
  }
});
test('default bounds, KPIs and periods exclude elite rows even in an expanded range', () => {
  const publicRows = [cell, { ...cell, grain: 'game_cell' }, { ...cell, grain: 'corpus_month' }];
  const elite = publicRows.map((r) => ({ ...r, cohort: 'elite_reference', period: '2025-11', period_start: '2025-11-01', period_end: '2025-11-30', games: 240086, wins: 200000, mean_ply: 100 }));
  const cube = fixture([...elite, ...publicRows]);
  assert.deepEqual(cube.bounds(), [f.start, f.end]);
  for (const cut of [f, { ...f, start: '2025-11-01' }]) {
    assert.deepEqual(cube.kpis(cut), fixture(publicRows).kpis(f));
    assert.equal(cube.kpis(cut)[0].value, '100');
    assert.deepEqual(cube.periods(cut).rows, [{ label: '2026-08', games: 100 }]);
  }
});
test('result rate subtitles name the selected perspective, including All colors', () => {
  const cube = fixture([cell, { ...cell, color: 'black', wins: 50, losses: 40 }]);
  for (const color of [null, 'white', 'black']) {
    const cards = cube.kpis({ ...f, color }).slice(1, 4);
    for (const card of cards) assert.match(card.detail, color === 'black' ? /Black perspective/ : /White perspective/);
    assert.equal(cards[0].value, color === 'black' ? '50.0%' : '40.0%');
  }
});
test('Games subtitle distinguishes the default range from a full-window date fallback', () => {
  const cube = fixture([cell, { ...cell, grain: 'game_cell' }, { ...cell, grain: 'corpus_month' }]);
  const [start, end] = cube.bounds();
  assert.equal(cube.kpis({ start, end })[0].detail, 'rated public games in range');
  const narrow = { start: '2026-08-02', end: '2026-08-31' };
  assert.deepEqual(cube.periods(narrow).rows, []);
  assert.equal(cube.kpis(narrow)[0].value, '100');
  assert.equal(cube.kpis(narrow)[0].detail, 'full published rated-public window; date filter unavailable');
});
test('clock rates stay within the August cohort', () => {
  const clock = { ...cell, grain: 'clock_slice', cohort: 'm3_august_prefix', clock_band: 'under_10', moves: 200, evaluable_moves: 100, proxy_errors: 20 };
  const cube = fixture([clock, { ...clock, cohort: 'elite_reference', proxy_errors: 80 }]);
  assert.equal(cube.clock(f).rows[0].error_proxy_rate, 0.2);
  assert.equal(cube.kpis(f).at(-1).value, '20.0%');
});
test('drills retain clock state and breadcrumbs; single-position back skips position', () => {
  const family = selectFamily({ clock_band: 'under_10' }, 'Sicilian');
  const line = selectLine(family, { label: 'e4 c5', fens: ['fen'] });
  assert.equal(line.fen, 'fen');
  assert.deepEqual(breadcrumb(line), ['Openings', 'Sicilian', 'e4 c5', 'Position']);
  assert.deepEqual(climb(line), family);
  const multi = selectLine(family, { label: 'e4 c5', fens: ['fen-a', 'fen-b'] });
  assert.equal(multi.fen, null);
  assert.deepEqual(climb({ ...multi, fen: 'fen-b' }, 2), multi);
  assert.equal(selectFamily(line, null).clock_band, 'under_10');
});
test('period empty date cut never widens and unsupported filters have captions', () => {
  const cube = fixture([{ ...cell, grain: 'corpus_month' }]);
  assert.equal(cube.periods({ start: '2000-01-01', end: '2000-01-02', color: 'black' }).rows.length, 0);
  assert.match(cube.periods({ ...f, color: 'black' }).caption, /not split by color/);
});
test('August clock fallback is explicit and absent controls never reuse it', () => {
  const cube = fixture([{ ...cell, grain: 'clock_slice', cohort: 'm3_august_prefix', color: null, opening_family: null, clock_band: 'under_10', moves: 200, evaluable_moves: 100, proxy_errors: 20 }]);
  assert.match(cube.clock({ start: '2025-01-01', end: '2025-01-31' }).caption, /August prefix/);
  assert.equal(cube.clock({ ...f, time_control: 'never' }).rows.length, 0);
  assert.equal(cube.clockGames({ ...f, time_control: 'never' }, 'under_10').total, 0);
  assert.throws(() => cube.clockGames(f, 'invalid'));
  assert.throws(() => cube.clockGames(f, 'under_10', 0));
});
test('count axes use zero and rate axes span ten percent below the minimum to the maximum', () => {
  assert.deepEqual(barDomain([30, 40]), [0, 40]);
  assert.deepEqual(barDomain([0, 0]), [0, 1]);
  assert.deepEqual(barDomain([0.8, 0.9], false), [0.9 * 0.8, 0.9]);
  assert.deepEqual(barDomain([0.193, 0.121, 0.077, 0.083], false), [0.9 * 0.077, 0.193]);
  assert.deepEqual(barDomain([0.8, 0.8], false), [0.9 * 0.8, 0.8]);
  assert.deepEqual(barDomain([0.8], false), [0.9 * 0.8, 0.8]);
  assert.deepEqual(barDomain([-0.1, 0.2], false), [0, 0.2]);
  assert.deepEqual(barDomain([0, 0], false), [0, 1]);
  assert.deepEqual(barDomain([0], false), [0, 1]);
  assert.deepEqual(barDomain([], false), [0, 1]);
});
test('invalid exported JSON fails visibly', () => {
  assert.throws(() => new Cube({ version: 2, grains: {} }));
});

function dashboard(t, fetch) {
  const fen = 'rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq -';
  const data = payload([
    cell, { ...cell, grain: 'game_cell' },
    { ...cell, grain: 'opening_family', cohort: 'rated_public', color: null, rating_band: null, time_control: null },
    { ...cell, grain: 'opening_line', cohort: 'rated_public', opening_line: '1.e4 c5 2.Nf3', fen, color: null, rating_band: null, time_control: null },
    { ...cell, grain: 'opening_position', cohort: 'rated_public', fen },
    { ...cell, grain: 'opening_continuation', cohort: 'rated_public', fen, continuation: 'Nf3' },
    { ...cell, grain: 'transposition', fen, ply: 1 },
    { ...cell, grain: 'transposition_route', fen, ply: 2, opening_line: '1.e4 c5' },
    { ...cell, grain: 'clock_slice', cohort: 'm3_august_prefix', clock_band: 'under_10', moves: 200, evaluable_moves: 100, proxy_errors: 10 },
    { ...cell, grain: 'clock_game', cohort: 'm3_august_prefix', lichess_id: 'abcdefgh', clock_band: 'under_10', white_rating: 1500, black_rating: 1550, opening_line: 'Sicilian' },
    { ...cell, grain: 'corpus_month' },
  ]);
  data.clock_ranks = { abcdefgh: '1' };
  const handlers = {};
  const fieldset = { disabled: true };
  const elements = Object.fromEntries(
    ['start', 'end', 'time_control', 'color', 'rating_band', 'opening_family'].map((name) => [
      name,
      { value: '', set defaultValue(value) { this.value = value; } },
    ]),
  );
  const listen = (name, handler) => { handlers[name] = handler; };
  const form = { elements, addEventListener: listen, querySelector: () => fieldset };
  const status = {};
  const view = {
    children: [],
    addEventListener: listen,
    hasChildNodes() { return this.children.length > 0; },
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren() { this.children = []; },
  };
  const root = { querySelector: (selector) => ({ form, '#dashboard-status': status, '#dashboard-view': view })[selector] };
  const saved = { document: globalThis.document, fetch: globalThis.fetch };
  t.after(() => Object.assign(globalThis, saved));
  globalThis.document = {
    querySelector: () => root,
    createElement: () => ({
      contains(active) { return active?.parentNode === this; },
      set innerHTML(html) { this.firstChild = { html }; },
      get innerHTML() { return this.firstChild.html; },
    }),
  };
  const response = { ok: true, json: async () => data };
  globalThis.fetch = fetch ?? (async () => response);
  const ready = import(`../../site/assets/dashboard-ui.mjs?${t.name}`);
  const click = (action, index = 0, band) => handlers.click({
    target: { closest: () => ({ dataset: { action, index, band } }) },
  });
  return { ready, response, fieldset, elements, handlers, view, status, click };
}

test('filters stay disabled and events are harmless until the cube loads', async (t) => {
  const started = Promise.withResolvers();
  const pending = Promise.withResolvers();
  const ui = dashboard(t, () => {
    started.resolve();
    return pending.promise;
  });
  await started.promise;
  ui.elements.start.value = f.start;
  ui.elements.end.value = f.end;
  assert.doesNotThrow(() => ui.handlers.change());
  ui.handlers.reset();
  ui.click('family');
  assert.equal(ui.fieldset.disabled, true);
  pending.resolve(ui.response);
  await ui.ready;
  assert.equal(ui.fieldset.disabled, false);
  assert.equal(ui.view.children.length, 5);
});

test('a failed fetch leaves filters disabled', async (t) => {
  const ui = dashboard(t, async () => ({ ok: false, status: 503 }));
  await ui.ready;
  assert.match(ui.status.textContent, /Dashboard unavailable: HTTP 503/);
  assert.equal(ui.fieldset.disabled, true);
  assert.doesNotThrow(() => ui.handlers.change());
});

test('clock and opening drills query and replace only their own section', async (t) => {
  const { ready, view, click } = dashboard(t);
  await ready;
  click('family');
  const nodes = [...view.children];
  const [, openings, , clock] = nodes;
  const queries = ['kpis', 'openings', 'transpositions', 'clock', 'periods'].map(
    (name) => t.mock.method(Cube.prototype, name).mock,
  );
  function check(action, changed) {
    const before = nodes.map((node) => node.firstChild);
    action();
    assert.deepEqual(view.children.filter((node, i) => node.firstChild !== before[i]), [changed]);
    assert.deepEqual(
      queries.map((query) => query.callCount()),
      nodes.map((node) => Number(node === changed)),
    );
    for (const query of queries) query.resetCalls();
  }
  const band = clock.innerHTML.match(/data-band="([^"]+)"/)[1];
  assert.equal(band, 'under_10');
  document.activeElement = { parentNode: clock, dataset: { action: 'clock', index: '0' } };
  let focused;
  clock.querySelector = (selector) => ({ focus() { focused = selector; } });
  check(() => click('clock', 0, band), clock);
  assert.equal(focused, '[data-action="clock"][data-index="0"]');
  check(() => click('all-bands'), clock);
  check(() => click('line'), openings);
  check(() => click('crumb', 1), openings);
  check(() => click('line'), openings);
  check(() => click('back'), openings);
  click('back');
  assert.deepEqual(queries.map((query) => query.callCount()), [1, 1, 1, 1, 1]);
});

test('a filter change retains sections whose markup did not change', async (t) => {
  const { ready, elements, handlers, view } = dashboard(t);
  await ready;
  const [, openings, transpositions] = view.children;
  const before = transpositions.firstChild;
  before.html = before.html.replace('<details>', '<details open>');
  const query = t.mock.method(Cube.prototype, 'transpositions');
  elements.opening_family.value = 'Sicilian';
  handlers.change();
  assert.equal(query.mock.callCount(), 1);
  assert.equal(view.children[2].firstChild, before);
  assert.match(transpositions.innerHTML, /<details open>/);
  assert.match(openings.innerHTML, /data-action="line"/);
});

test('UI renders the shared query results, drills, reset, empty cut and invalid dates offline', async (t) => {
  const { ready, elements, handlers, view, status, click } = dashboard(t);
  await ready;
  const [kpis, openings, , clock] = view.children;
  assert.match(kpis.className, /dash-kpis/);
  assert.match(clock.innerHTML, /Rate axis: 9.0%–10.0%/);
  assert.match(kpis.innerHTML, /White perspective/);
  assert.match(clock.innerHTML, /200 eligible moves/);
  assert.match(clock.innerHTML, /100 evaluable moves/);
  assert.match(kpis.innerHTML, /<h2>Games<\/h2>/);
  click('family');
  assert.equal(elements.opening_family.value, 'Sicilian');
  assert.match(openings.innerHTML, /dash-move">1. e4 c5<\/span>/);
  assert.doesNotMatch(openings.innerHTML, /1. 1.e4/);
  click('line');
  assert.match(openings.innerHTML, /dash-board/);
  assert.match(openings.innerHTML, /Continuation moves/);
  click('crumb', 0);
  assert.equal(elements.opening_family.value, '');
  click('clock', 0, 'under_10');
  assert.match(clock.innerHTML, /game sample/);
  assert.match(clock.innerHTML, /lichess.org\/abcdefgh/);
  assert.match(clock.innerHTML, /six most common openings/);
  elements.time_control.value = 'absent'; handlers.change();
  assert.match(clock.innerHTML, /No cells for this cut/);
  assert.doesNotMatch(clock.innerHTML, /lichess.org\/abcdefgh/);
  elements.start.value = '2100-01-01'; handlers.change();
  assert.match(status.textContent, /valid date range/);
  assert.equal(view.children.length, 0);
  elements.start.value = '2026-08-01'; elements.time_control.value = '';
  handlers.reset(); await Promise.resolve();
  assert.match(view.children[0].className, /dash-kpis/);
});
