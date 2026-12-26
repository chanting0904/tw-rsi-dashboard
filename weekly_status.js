/* Shared, offline-capable weekly readiness calculation. */
function taipeiDate(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit'
  }).formatToParts(now);
  const value = type => parts.find(part => part.type === type).value;
  return `${value('year')}-${value('month')}-${value('day')}`;
}

function weeklyReadiness(data, today = taipeiDate(), status = data.weekly_status || {}) {
  const day = new Date(today + 'T00:00:00Z');
  const year = today.slice(0, 4);
  if (!(data.calendar_years || []).includes(year)) {
    return {state: 'failed', title: '交易日曆尚未更新', detail: '目前無法確認本週調倉日，請等待更新。'};
  }
  const holidays = new Set(data.holidays || []);
  // 颱風等臨時休市：調倉日不變，但訊號基準日要往前找實際有交易的日子（與 publish_gate.prev_session_str 一致）。
  const closures = new Set(data.closures || []);
  const iso = value => value.toISOString().slice(0, 10);
  const monday = new Date(day);
  monday.setUTCDate(day.getUTCDate() - ((day.getUTCDay() + 6) % 7));
  const lastOfWeek = start => {
    for (let offset = 4; offset >= 0; offset--) {
      const candidate = new Date(start);
      candidate.setUTCDate(start.getUTCDate() + offset);
      if (!holidays.has(iso(candidate))) return iso(candidate);
    }
    return null;
  };
  const priorSession = date => {
    const prior = new Date(date + 'T00:00:00Z');
    do { prior.setUTCDate(prior.getUTCDate() - 1); }
    while ([0, 6].includes(prior.getUTCDay()) || holidays.has(iso(prior)) || closures.has(iso(prior)));
    return iso(prior);
  };
  const priorTrading = date => {
    const prior = new Date(date + 'T00:00:00Z');
    do { prior.setUTCDate(prior.getUTCDate() - 1); }
    while ([0, 6].includes(prior.getUTCDay()) || holidays.has(iso(prior)));
    return iso(prior);
  };
  const nextSession = date => {
    const next = new Date(date + 'T00:00:00Z');
    do { next.setUTCDate(next.getUTCDate() + 1); }
    while ([0, 6].includes(next.getUTCDay()) || holidays.has(iso(next)) || closures.has(iso(next)));
    return iso(next);
  };
  // 原定調倉日臨時休市：預約單只在當天有效，同一份計畫延到之後第一個交易日收盤執行，不重算（與 live_plan.completed_week_days 一致）。
  const postponed = () => {
    const planned = data.rebal_date;
    if (!planned || !closures.has(planned) || data.signal_mode !== 'PRE_CLOSE_PLAN' || data.sig_validated !== true
        || data.price_basis_date !== priorSession(planned) || data.sig_date !== priorSession(planned)) return null;
    const execution = nextSession(planned);
    if (today > execution || !(data.calendar_years || []).includes(execution.slice(0, 4))) return null;
    return {state: 'ready', expected: planned, execution, title: '調倉日臨時休市，計畫延後執行',
      detail: `原定 ${planned} 臨時休市，當天的預約單已失效。請重新預約 ${execution} 的盤後零股，照同一份計畫下單，不重新計算。`};
  };
  let expected = lastOfWeek(monday);
  if (!expected) return {state: 'waiting', title: '本週休市，沒有調倉計畫', detail: '下方保留最近一期資料。'};
  // 下週只有一個交易日且緊接本週調倉日（例如 2027-02-01）：本週調倉日晚上就發布下週計畫（與 publish_gate.plan_execution_day 一致）。
  if (today >= expected) {
    let following = null;
    for (let weeks = 1; weeks <= 3 && !following; weeks++) {
      const start = new Date(monday);
      start.setUTCDate(monday.getUTCDate() + 7 * weeks);
      following = lastOfWeek(start);
    }
    if (following && priorTrading(following) === expected
        && (today > expected || data.rebal_date === following || status.rebalance_date === following)) expected = following;
  }
  const basis = priorSession(expected);
  const current = status.rebalance_date === expected;
  const suffix = `調倉日 ${expected}｜資料基準 ${basis}。`;
  if (current && status.state === 'failed') {
    return {state: 'failed', expected, title: '本週更新失敗', detail: suffix + '本次流程尚未完成，請等待恢復確認。'};
  }
  if (current && status.state === 'retrying') {
    return {state: 'waiting', expected, title: '更新遇到問題，正在自動重試', detail: suffix + `已嘗試 ${status.attempt || 1}/${status.max_attempts || 3} 次。`};
  }
  const delayed = postponed();
  if (delayed) return delayed;
  const ready = data.rebal_date === expected && data.signal_mode === 'PRE_CLOSE_PLAN'
    && data.price_basis_date === basis && data.sig_date === basis && data.sig_validated === true;
  if (ready) return {state: 'ready', expected, title: '本週計畫已完成', detail: suffix + '最後交易日收盤執行；未成交部分下週首個交易日補單。若當天臨時休市，預約單會失效，請在下一個交易日重掛同一份。'};
  const closeReady = data.rebal_date === expected && today >= expected
    && data.signal_mode === 'CLOSE_SIMULATION' && data.sig_date === basis
    && data.price_basis_date === expected && data.sig_validated === true
    && current && status.state === 'ready' && !!data.canonical_hash
    && status.canonical_hash === data.canonical_hash;
  if (closeReady) return {state: 'ready', expected, title: '本週收盤模擬已更新', detail: suffix + '下方為收盤模擬結果；補單股數可用當次持股試算核對。'};
  if (current && status.state === 'ready') {
    return {state: 'waiting', expected, title: '本週計畫已更新，請重新整理', detail: suffix + '目前這個頁面仍是舊版本。'};
  }
  return {state: 'waiting', expected, title: today < expected ? '等待本週資料' : '等待本週更新完成',
    detail: suffix + `下方仍是 ${data.rebal_date || '尚無日期'} 的資料，尚非本週新計畫。`};
}

/* The latest confirmed close remains usable for next-session remainder orders. */
function weeklyCapitalReady(data,today=taipeiDate(),status=data.weekly_status||{}) {
  const current=weeklyReadiness(data,today,status);
  if(current.state==='ready')return true;
  if(current.state==='failed'||!current.expected||today>=current.expected)return false;
  if(status.rebalance_date===current.expected&&['running','retrying','failed'].includes(status.state))return false;
  const day=new Date(today+'T00:00:00Z');
  day.setUTCDate(day.getUTCDate()-((day.getUTCDay()+6)%7)-1);
  return weeklyReadiness(data,day.toISOString().slice(0,10),status).state==='ready';
}

if (typeof module !== 'undefined' && module.exports) module.exports = {taipeiDate, weeklyReadiness, weeklyCapitalReady};
