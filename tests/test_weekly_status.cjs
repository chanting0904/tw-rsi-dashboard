const test = require('node:test');
const assert = require('node:assert/strict');
const {taipeiDate, weeklyReadiness, weeklyCapitalReady} = require('../weekly_status.js');
const data = {calendar_years: ['2026'], holidays: ['2026-10-09'],
  rebal_date: '2026-10-16', sig_date: '2026-10-15', price_basis_date: '2026-10-15',
  signal_mode: 'PRE_CLOSE_PLAN', sig_validated: true};
test('Taipei rolls into next day before UTC does', () => assert.equal(taipeiDate(new Date('2026-10-15T23:00:00Z')), '2026-10-16'));
test('correct prior-close plan is ready', () => assert.equal(weeklyReadiness(data, '2026-10-16').state, 'ready'));
test('old page is waiting before Friday', () => assert.equal(weeklyReadiness({...data, rebal_date: '2026-10-07'}, '2026-10-14').title, '等待本週資料'));
test('old green page cannot remain ready in next week', () => assert.equal(weeklyReadiness(data, '2026-10-19').state, 'waiting'));
test('missing validation is never ready', () => assert.equal(weeklyReadiness({...data, sig_validated: false}, '2026-10-16').state, 'waiting'));
test('unscheduled closure before the rebalance day moves the basis, not the rebalance day', () => {
  // 週四 2026-10-15 臨時休市：週五計畫改用週三收盤。
  const typhoon = {...data, sig_date: '2026-10-14', price_basis_date: '2026-10-14'};
  assert.equal(weeklyReadiness(typhoon, '2026-10-16').state, 'waiting');
  const result = weeklyReadiness({...typhoon, closures: ['2026-10-15']}, '2026-10-16');
  assert.equal(result.state, 'ready');
  assert.equal(result.expected, '2026-10-16');
});
test('closure on the rebalance day keeps the same plan for the next session', () => {
  // 2026-10-23（五）颱風臨時休市，10-26 補假，實際執行日是 10-27（二）。
  const plan = {calendar_years: ['2026'], holidays: ['2026-10-09', '2026-10-26'], closures: ['2026-10-23'],
    rebal_date: '2026-10-23', sig_date: '2026-10-22', price_basis_date: '2026-10-22', signal_mode: 'PRE_CLOSE_PLAN', sig_validated: true};
  const status = {rebalance_date: '2026-10-23', state: 'ready'};
  for (const day of ['2026-10-23', '2026-10-24', '2026-10-26', '2026-10-27']) {
    const result = weeklyReadiness(plan, day, status);
    assert.equal(result.state, 'ready', day);
    assert.equal(result.execution, '2026-10-27');
    assert.match(result.detail, /已失效.*2026-10-27/);
    assert.equal(weeklyCapitalReady(plan, day, status), true);
  }
  assert.equal(weeklyReadiness(plan, '2026-10-28', status).state, 'waiting');
  assert.equal(weeklyReadiness({...plan, sig_validated: false}, '2026-10-27', status).state, 'waiting');
  assert.equal(weeklyReadiness({...plan, closures: []}, '2026-10-27', status).state, 'waiting');
  assert.equal(weeklyReadiness(plan, '2026-10-23', {rebalance_date: '2026-10-23', state: 'failed'}).state, 'failed');
  // 下一份計畫已發布時以新計畫為準。
  const next = {...plan, rebal_date: '2026-10-30', sig_date: '2026-10-29', price_basis_date: '2026-10-29'};
  assert.equal(weeklyReadiness(next, '2026-10-29', status).title, '本週計畫已完成');
});
test('wrong price basis is never ready', () => assert.equal(weeklyReadiness({...data, price_basis_date: '2026-10-14'}, '2026-10-16').state, 'waiting'));
test('current failure takes precedence over matching date', () => assert.equal(weeklyReadiness(data, '2026-10-16', {rebalance_date:'2026-10-16', state:'failed'}).state, 'failed'));
test('old failure cannot override this week', () => assert.equal(weeklyReadiness(data, '2026-10-16', {rebalance_date:'2026-10-08', state:'failed'}).state, 'ready'));
test('ready status with old page asks for refresh', () => assert.equal(weeklyReadiness({...data, rebal_date:'2026-10-07'}, '2026-10-16', {rebalance_date:'2026-10-16', state:'ready'}).title, '本週計畫已更新，請重新整理'));
test('retrying is not ready', () => assert.match(weeklyReadiness(data, '2026-10-16', {rebalance_date:'2026-10-16', state:'retrying', attempt:2}).title, /重試/));
test('Friday holiday plans Thursday', () => assert.equal(weeklyReadiness(data, '2026-10-08').expected, '2026-10-08'));
test('missing annual calendar never assumes ready', () => assert.equal(weeklyReadiness(data, '2027-01-08').state, 'failed'));
test('fully closed week has no plan', () => assert.equal(weeklyReadiness({...data, holidays: ['2026-10-12','2026-10-13','2026-10-14','2026-10-15','2026-10-16']}, '2026-10-16').title, '本週休市，沒有調倉計畫'));

test('validated current close simulation is ready with matching published fingerprint',()=>{
 const close={...data,signal_mode:'CLOSE_SIMULATION',price_basis_date:'2026-10-16',canonical_hash:'abc'};
 assert.equal(weeklyReadiness(close,'2026-10-18',{rebalance_date:'2026-10-16',state:'ready',canonical_hash:'abc'}).title,'本週收盤模擬已更新');
});
test('close simulation cannot pass early, without validation or mismatched fingerprint',()=>{
 const close={...data,signal_mode:'CLOSE_SIMULATION',price_basis_date:'2026-10-16',canonical_hash:'abc'};
 const status={rebalance_date:'2026-10-16',state:'ready',canonical_hash:'abc'};
 for(const [record,date,state] of [[close,'2026-10-15',status],[{...close,sig_validated:false},'2026-10-18',status],[close,'2026-10-18',{...status,canonical_hash:'other'}]])assert.notEqual(weeklyReadiness(record,date,state).state,'ready');
});

test('Monday-only week plan published on previous Friday evening is ready', () => {
  const cny = {calendar_years: ['2027'], holidays: ['2027-02-02','2027-02-03','2027-02-04','2027-02-05'],
    rebal_date: '2027-02-01', sig_date: '2027-01-29', price_basis_date: '2027-01-29', signal_mode: 'PRE_CLOSE_PLAN', sig_validated: true};
  for (const day of ['2027-01-29', '2027-01-30', '2027-01-31', '2027-02-01']) {
    const result = weeklyReadiness(cny, day);
    assert.equal(result.state, 'ready');
    assert.equal(result.expected, '2027-02-01');
  }
  // 週五白天仍是週五計畫；週五晚間計畫尚未發布時繼續顯示週五。
  const friday = {...cny, rebal_date: '2027-01-29', sig_date: '2027-01-28', price_basis_date: '2027-01-28'};
  assert.equal(weeklyReadiness(friday, '2027-01-29').state, 'ready');
  assert.equal(weeklyReadiness(friday, '2027-01-30').expected, '2027-02-01');
});
