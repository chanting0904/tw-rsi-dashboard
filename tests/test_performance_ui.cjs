const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {calculateRange, init} = require('../performance_ui.js');

const realPerf = JSON.parse(fs.readFileSync(path.join(__dirname, '../output/perf.json'), 'utf8'));
const sample = {start_capital: 100, nav: [
  ['2023-12-28', 100], ['2023-12-29', 200],
  ['2024-01-02', 150], ['2024-06-28', 240], ['2024-12-31', 220],
  ['2025-01-02', 110], ['2025-12-31', 330]
]};

function fixture({perf = sample, library = 'working'} = {}) {
  const elements = {}, chartCalls = [], connected = [], ranges = [];
  function element(id) {
    return elements[id] ??= {
      id, value: '', textContent: '', className: '', children: [], handlers: {},
      appendChild(child) { this.children.push(child); },
      addEventListener(type, handler) { (this.handlers[type] ??= []).push(handler); },
      dispatch(type) { for (const handler of this.handlers[type] || []) handler(); }
    };
  }
  const document = {getElementById: element, createElement: () => ({value: '', textContent: ''})};
  const charts = library === 'missing' ? null : {
    init(node) {
      if (library === 'throwing' || (library === 'partial' && chartCalls.length % 2 === 1)) throw Error('chart renderer failed');
      const instance = {id: node.id, options: [], disposed: false,
        setOption(option) { if (library === 'draw-throwing') throw Error('chart update failed'); this.options.push(option); },
        dispose() { this.disposed = true; }, resize() {}};
      chartCalls.push(instance); return instance;
    },
    connect(group) { connected.push(group); }
  };
  element('cap').value = '100037'; element('cap-previous').value = '100000';
  const controller = init({perf, document, charts, onRange: result => ranges.push(result)});
  return {element, elements, chartCalls, connected, ranges, controller};
}

test('published full-period daily NAV reproduces CAGR and MDD within publication rounding', () => {
  const first = Number(realPerf.nav[0][0].slice(0, 4));
  const last = Number(realPerf.nav.at(-1)[0].slice(0, 4));
  const result = calculateRange(realPerf, realPerf.start_capital, first, last);
  assert.ok(Math.abs(result.cagr - realPerf.cagr) < .000051);
  assert.ok(Math.abs(result.mdd - realPerf.mdd) < .000051);
  assert.equal(result.observations, realPerf.nav.length);
  assert.equal(result.endDate, realPerf.completed_through);
  assert.equal(result.navSeries.at(-1)[1], realPerf.nav.at(-1)[1]);
});

test('every published calendar-year return and drawdown matches the selected daily range', () => {
  for (const year of realPerf.yearly) {
    const result = calculateRange(realPerf, realPerf.start_capital, year.year, year.year);
    assert.ok(Math.abs(result.returnRate * 100 - year.ret) < .0051, `${year.year} return`);
    assert.ok(Math.abs(result.mdd * 100 - year.mdd) < .0051, `${year.year} MDD`);
  }
});

test('first-day fees are included rather than rebasing on the first already-reduced NAV', () => {
  const result = calculateRange({start_capital: 100, nav: [['2024-01-02', 99], ['2024-01-03', 110]]}, 1000, 2024, 2024);
  assert.equal(result.navSeries[0][1], 1000);
  assert.equal(result.navSeries[1][1], 990);
  assert.ok(Math.abs(result.returnRate - .10) < 1e-12);
  assert.ok(Math.abs(result.mdd + .01) < 1e-12);
  assert.ok(Math.abs(result.ddSeries[1][1] + 1) < 1e-12);
});

test('a later year uses the preceding observed close and resets its own drawdown peak', () => {
  const result = calculateRange(sample, 1000, 2024, 2024);
  assert.equal(result.basisDate, '2023-12-29');
  assert.deepEqual(result.navSeries[0], ['2023-12-29', 1000]);
  assert.deepEqual(result.navSeries.at(-1), ['2024-12-31', 1100]);
  assert.ok(Math.abs(result.returnRate - .1) < 1e-12);
  assert.equal(result.mdd, -.25);
  const next = calculateRange(sample, 1000, 2025, 2025);
  assert.equal(next.basisDate, '2024-12-31');
  assert.equal(next.mdd, -.5);
  assert.equal(next.returnRate, .5);
});

test('bad capital, reversed years, missing ranges and invalid NAV refuse a result', () => {
  for (const capital of [0, -1, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1])
    assert.throws(() => calculateRange(sample, capital, 2024, 2025), /本金/);
  assert.throws(() => calculateRange(sample, 100, 2025, 2024), /年份/);
  assert.throws(() => calculateRange(sample, 100, 2010, 2011), /沒有回測/);
  assert.throws(() => calculateRange({start_capital: 100, nav: []}, 100, 2024, 2025), /尚無/);
  assert.throws(() => calculateRange({start_capital: 100, nav: [['2024-01-02', 100], ['2024-01-02', 101]]}, 100, 2024, 2024), /不完整/);
  assert.throws(() => calculateRange({start_capital: 100, nav: [['2024-01-02', NaN]]}, 100, 2024, 2024), /不完整/);
});

test('typing twice the calculator capital doubles cards and asset chart without changing percentage results', () => {
  const f = fixture();
  const first = f.ranges.at(-1), beforeDD = f.chartCalls[1].options.at(-1).series[0].data;
  const beforePercent = [f.element('pc-ret').textContent, f.element('pc-cagr').textContent, f.element('pc-mdd').textContent];
  f.element('pc-cap').value = '200000'; f.element('pc-cap').dispatch('input');
  const after = f.ranges.at(-1);
  assert.equal(after.endAsset, first.endAsset * 2);
  assert.equal(f.element('pc-end').textContent, 'NT$660,000');
  assert.equal(f.element('pc-profit').textContent, 'NT$460,000');
  const asset = f.chartCalls[0].options.at(-1).series[0].data;
  assert.equal(asset[0][1], 200000); assert.equal(asset.at(-1)[1], 660000);
  assert.deepEqual(f.chartCalls[1].options.at(-1).series[0].data, beforeDD);
  assert.deepEqual([f.element('pc-ret').textContent, f.element('pc-cagr').textContent, f.element('pc-mdd').textContent], beforePercent);
  assert.equal(f.element('cap').value, '100037');
  assert.equal(f.element('cap-previous').value, '100000');
});

test('changing either year redraws both charts and sends the same range to the monthly-table callback', () => {
  const f = fixture();
  assert.deepEqual(f.element('pc-y0').children.map(x => Number(x.value)), [2023, 2024, 2025]);
  f.element('pc-y0').value = '2024'; f.element('pc-y0').dispatch('change');
  f.element('pc-y1').value = '2024'; f.element('pc-y1').dispatch('change');
  const current = f.ranges.at(-1);
  assert.equal(current.startYear, 2024); assert.equal(current.endYear, 2024);
  assert.equal(f.element('pc-end').textContent, 'NT$110,000');
  for (const chart of f.chartCalls) {
    const option = chart.options.at(-1);
    assert.equal(option.xAxis.min, '2023-12-29');
    assert.equal(option.xAxis.max, '2024-12-31');
    assert.equal(option.series[0].data.at(-1)[0], '2024-12-31');
  }
  assert.equal(f.element('pc-start-date').textContent, '2023-12-29 起');
  assert.equal(f.element('pc-end-date').textContent, '截至 2024-12-31');
  assert.equal(f.ranges.length, 3);
});

test('a range shorter than a year shows the return but no annualised figure', () => {
  const early = structuredClone(sample); early.nav = [...early.nav.map(row => [...row]), ['2026-01-05', early.nav.at(-1)[1] * 1.01], ['2026-01-09', early.nav.at(-1)[1] * 1.03]];
  const f = fixture({perf: early});
  for (const id of ['pc-y1', 'pc-y0']) { f.element(id).value = '2026'; f.element(id).dispatch('change'); }
  assert.equal(f.element('pc-years').textContent, '未滿一年'); assert.equal(f.element('pc-cagr').textContent, '—'); assert.match(f.element('pc-ret').textContent, /3\.00/);
  for (const id of ['pc-y0', 'pc-y1']) { f.element(id).value = '2024'; f.element(id).dispatch('change'); }
  assert.match(f.element('pc-years').textContent, /1\.0 年/); assert.match(f.element('pc-cagr').textContent, /%/);
});

test('return-view chart remains a percentage curve when capital changes', () => {
  const f = fixture();
  f.element('pc-view').value = 'return'; f.element('pc-view').dispatch('change');
  const before = f.chartCalls[0].options.at(-1).series[0].data;
  assert.equal(f.chartCalls[0].options.at(-1).series[0].name, '累積報酬');
  f.element('pc-cap').value = '200000'; f.element('pc-cap').dispatch('input');
  assert.deepEqual(f.chartCalls[0].options.at(-1).series[0].data, before);
  assert.equal(f.element('pc-end').textContent, 'NT$660,000');
});

test('invalid input clears stale values and charts, then a valid edit recreates both charts', () => {
  const f = fixture();
  f.element('pc-y0').value = '2025'; f.element('pc-y1').value = '2024'; f.element('pc-y0').dispatch('change');
  for (const id of ['pc-start', 'pc-ret', 'pc-profit', 'pc-end', 'pc-cagr', 'pc-mdd']) assert.equal(f.element(id).textContent, '—');
  assert.match(f.element('pc-range').textContent, /年份/);
  assert.ok(f.chartCalls.slice(0, 2).every(c => c.disposed));
  assert.match(f.element('chart-nav').textContent, /有效/);
  assert.match(f.element('chart-dd').textContent, /有效/);
  f.element('pc-y1').value = '2025'; f.element('pc-y1').dispatch('change');
  assert.equal(f.chartCalls.length, 4);
  assert.equal(f.element('pc-end').textContent, 'NT$150,000');
  assert.equal(f.chartCalls[2].options.at(-1).series[0].data.at(-1)[1], 150000);
  assert.equal(f.chartCalls[3].options.at(-1).series[0].data.at(-1)[0], '2025-12-31');
});

for (const library of ['missing', 'throwing', 'partial', 'draw-throwing']) {
  test(`${library} chart library leaves calculator cards and callbacks usable`, () => {
    let f;
    assert.doesNotThrow(() => { f = fixture({library}); });
    assert.match(f.element('chart-nav').textContent, /股數試算仍可使用/);
    assert.match(f.element('chart-dd').textContent, /股數試算仍可使用/);
    f.element('pc-cap').value = '200000';
    assert.doesNotThrow(() => f.element('pc-cap').dispatch('input'));
    assert.equal(f.element('pc-end').textContent, 'NT$660,000');
    assert.equal(f.ranges.at(-1).capital, 200000);
  });
}

const flat = {start_capital: 100, nav: [
  ['2024-01-02', 100], ['2024-01-31', 100], ['2024-02-01', 200], ['2024-02-29', 200], ['2024-03-01', 100], ['2024-03-29', 200]
]};

test('a monthly amount of zero reproduces the original result exactly', () => {
  const plain = calculateRange(realPerf, 100000, 2015, 2025), zero = calculateRange(realPerf, 100000, 2015, 2025, 0);
  assert.deepEqual(zero, plain);
  assert.equal(plain.times, 0); assert.equal(plain.invested, 100000); assert.equal(plain.profit, plain.endAsset - 100000);
});

const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-6, `${actual} ≠ ${expected}`);
const BUY = 1 - .000399, SELL = 1 - .003399;

test('monthly additions wait in cash until the rebalance day and withdrawals are sold the rebalance day before', () => {
  // 2024-02-01 是週四：加碼 100 先放現金，週五 2/2 才買；提領的 100 在前一個換股日 1/26 先賣好。
  const nav = {start_capital: 100, nav: [
    ['2024-01-25', 100], ['2024-01-26', 100], ['2024-01-31', 200], ['2024-02-01', 200], ['2024-02-02', 400], ['2024-02-05', 800]
  ]};
  const add = calculateRange(nav, 1000, 2024, 2024, 100);
  assert.deepEqual(add.navSeries.slice(0, 5).map(row => row[1]), [1000, 1000, 1000, 2000, 2100]);
  near(add.navSeries[5][1], 4000 + 100 * BUY); near(add.endAsset, 8000 + 200 * BUY);
  const out = calculateRange(nav, 1000, 2024, 2024, -100);
  near(out.navSeries[4][1], (1000 - 100 / SELL) * 2); near(out.endAsset, (1000 - 100 / SELL) * 8);
  assert.equal(out.withdrawn, 100); assert.equal(out.depletedDate, null);
});

test('monthly additions count as invested money and then follow the strategy', () => {
  const r = calculateRange(flat, 1000, 2024, 2024, 100);
  // 2/1、3/1 都是當週最後一筆，當天就買，另扣買進費用：2000＋100；÷2＋100；×2。
  const a = 2000 + 100 * BUY, b = a / 2 + 100 * BUY;
  [1000, 1000, 1000, a, a, b, b * 2].forEach((value, i) => near(r.navSeries[i][1], value));
  assert.equal(r.times, 2); assert.equal(r.invested, 1200); near(r.profit, b * 2 - 1200);
  near(r.returnRate, (b * 2 - 1200) / 1200);
  assert.deepEqual(r.investedSeries.at(-1), ['2024-03-29', 1200]);
  assert.equal(r.mdd, calculateRange(flat, 1000, 2024, 2024).mdd);
});

test('monthly withdrawals count as money taken out and stop once the assets are used up', () => {
  const r = calculateRange(flat, 1000, 2024, 2024, -500);
  // 每次先賣 500÷(1−賣出費用)：1/2 剩 A，2/1 漲一倍後再賣一次剩 B，3/1 腰斬、3/29 回到 B。
  const sold = 500 / SELL, left = (1000 - sold) * 2 - sold;
  near(r.endAsset, left); near(r.withdrawn, 1000); assert.equal(r.invested, 1000);
  near(r.profit, left); assert.equal(r.depletedDate, null);
  const empty = calculateRange(flat, 1000, 2024, 2024, -1500);
  // 1/2 要先賣 1,500 但資產只有 1,000：全部賣掉、2/1 全數領出，之後不再變動。
  near(empty.withdrawn, 1000 * SELL); assert.equal(empty.endAsset, 0); assert.equal(empty.depletedDate, '2024-02-01');
  assert.equal(empty.times, 1); assert.equal(empty.navSeries.at(-1)[1], 0); near(empty.profit, 1000 * SELL - 1000);
});

test('annual return with monthly money discounts every flow back to zero', () => {
  for (const amount of [5000, -2000]) {
    const r = calculateRange(realPerf, 100000, 2016, 2025, amount);
    const at = date => (Date.parse(date) - Date.parse(r.basisDate)) / 86400000 / 365.25;
    let total = -100000 + r.endAsset * (1 + r.cagr) ** -r.years, before = 100000;
    for (const [date, invested] of r.investedSeries) { total -= (invested - before) * (1 + r.cagr) ** -at(date); before = invested; }
    assert.ok(Math.abs(total) < .01, `${amount}: ${total}`);
    assert.equal(r.times, 119);
  }
  const steady = {start_capital: 100, nav: [['2023-12-29', 100]]};
  for (let i = 1; i <= 24; i++) {
    const date = new Date(Date.UTC(2024, i, 0)).toISOString().slice(0, 10);
    steady.nav.push([date, 100 * 1.2 ** ((Date.parse(date) - Date.parse('2023-12-29')) / 86400000 / 365.25)]);
  }
  const rate = calculateRange(steady, 1000, 2024, 2025, 300).cagr;
  assert.ok(rate < .2 && rate > .199, `只應少一點買進費用：${rate}`);
});

test('annual return still works when the record grows past 14 years', () => {
  const nav = [];
  for (let day = Date.UTC(2015, 0, 5), value = 100; day < Date.UTC(2045, 0, 1); day += 7 * 86400000, value *= 1.005) nav.push([new Date(day).toISOString().slice(0, 10), value]);
  for (const end of [2028, 2030, 2044]) for (const amount of [10000, -100]) {
    const rate = calculateRange({start_capital: 100, nav}, 100000, 2015, end, amount).cagr;
    assert.ok(Math.abs(rate - (1.005 ** (365.25 / 7) - 1)) < .002, `${end} ${amount}: ${rate}`);
  }
});

test('the monthly field drives cards and chart, and bad amounts are refused', () => {
  const f = fixture({perf: flat});
  f.element('pc-cap').value = '1000'; f.element('pc-monthly').value = '100'; f.element('pc-monthly').dispatch('input');
  assert.equal(f.element('pc-start-label').textContent, '總投入'); assert.equal(f.element('pc-start').textContent, 'NT$1,200');
  assert.equal(f.element('pc-end').textContent, 'NT$2,300');
  assert.deepEqual(f.chartCalls[0].options.at(-1).series.map(x => x.name), ['模擬資產', '累計投入']);
  f.element('pc-flow').value = 'out'; f.element('pc-monthly').value = '1500'; f.element('pc-flow').dispatch('change');
  assert.match(f.element('pc-range').textContent, /2024-02-01 提領完畢/); assert.match(f.element('pc-flow-note').textContent, /997/);
  f.element('pc-monthly').value = '-5'; f.element('pc-monthly').dispatch('input');
  assert.match(f.element('pc-range').textContent, /每月金額/); assert.equal(f.element('pc-end').textContent, '—');
  f.element('pc-monthly').value = ''; f.element('pc-monthly').dispatch('input');
  assert.equal(f.element('pc-start-label').textContent, '期初本金'); assert.equal(f.element('pc-end').textContent, 'NT$2,000');
  assert.equal(f.chartCalls.at(-2).options.at(-1).series.length, 1);
});
