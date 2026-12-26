(function (root) {
  'use strict';

  // 金額加權年化：解出讓所有投入、提領與期末資產折現後相加為 0 的年報酬率。
  function annualReturn(flows) {
    const value = rate => flows.reduce((sum, [years, amount]) => sum + amount * Math.exp(-rate * years), 0);
    let low = -Math.min(50, 500 / Math.max(1, ...flows.map(([years]) => years))), high = 50;  // 年數長時縮小範圍，避免指數溢位
    if (!(value(low) > 0) || !(value(high) < 0)) return null;
    for (let i = 0; i < 200; i++) {
      const middle = (low + high) / 2;
      if (value(middle) > 0) low = middle; else high = middle;
    }
    return Math.exp((low + high) / 2) - 1;
  }

  const BUY_FEE = 0.000399, SELL_FEE = 0.003399;
  const weekOf = date => Math.floor((Date.parse(date) / 86400000 + 3) / 7);

  // monthly：每月第一個交易日加碼（正）或提領（負）；起始月只有本金，從第二個月開始。
  // 加碼等到當天或之後的換股日（每週最後交易日）才買；提領在前一個換股日先賣好。買賣都另計費用。
  function calculateRange(perf, capital, startYear, endYear, monthly = 0) {
    if (!Number.isFinite(capital) || capital <= 0 || capital > Number.MAX_SAFE_INTEGER)
      throw Error('請輸入大於 0 的有效本金。');
    if (!Number.isFinite(monthly) || Math.abs(monthly) > Number.MAX_SAFE_INTEGER)
      throw Error('請輸入有效的每月金額。');
    if (!Number.isInteger(startYear) || !Number.isInteger(endYear) || startYear > endYear)
      throw Error('起始年份不能晚於結束年份。');
    const nav = perf.nav || [];
    if (!nav.length) throw Error('尚無歷史績效資料。');
    let previousDate = '';
    for (const [date, value] of nav) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || date <= previousDate || !Number.isFinite(value) || value <= 0)
        throw Error('歷史資產資料不完整，暫停試算。');
      previousDate = date;
    }
    const first = nav.findIndex(row => Number(row[0].slice(0, 4)) >= startYear);
    let last = nav.length - 1;
    while (last >= 0 && Number(nav[last][0].slice(0, 4)) > endYear) last--;
    if (first < 0 || last < first) throw Error('所選年份沒有回測資料。');
    const basis = first > 0 ? nav[first - 1][1] : Number(perf.start_capital);
    if (!(basis > 0) || !Number.isFinite(basis)) throw Error('缺少有效的回測期初本金。');
    const basisDate = first > 0 ? nav[first - 1][0] : nav[first][0];
    const endDate = nav[last][0];
    const years = (Date.parse(endDate) - Date.parse(basisDate)) / 86400000 / 365.25;
    const growth = nav[last][1] / basis;
    const navSeries = [[basisDate, capital]], ddSeries = [[basisDate, 0]], returnSeries = [[basisDate, 0]];
    const investedSeries = [[basisDate, capital]], flows = [[0, -capital]];
    // 資產以「基準淨值單位」記帳：沒有每月金額時，結果與直接等比例換算完全相同。
    let peak = basis, mdd = 0, units = capital / basis, invested = capital, withdrawn = 0, times = 0, depletedDate = null;
    const newMonth = i => i > first && nav[i][0].slice(0, 7) !== nav[i - 1][0].slice(0, 7);
    const isRebalance = i => i === nav.length - 1 || weekOf(nav[i][0]) !== weekOf(nav[i + 1][0]);
    let cash = 0;
    const sales = new Map();
    if (monthly < 0) for (let i = first; i <= last; i++) if (newMonth(i)) {
      let sell = i - 1;
      while (sell >= first && !isRebalance(sell)) sell--;
      if (sell < first) sell = i;
      sales.set(sell, (sales.get(sell) || 0) - monthly);
    }
    for (let i = first; i <= last; i++) {
      const [date, value] = nav[i];
      peak = Math.max(peak, value);
      const dd = value / peak - 1;
      mdd = Math.min(mdd, dd);
      if (sales.has(i)) {
        const sold = Math.min(sales.get(i) / (1 - SELL_FEE), units * value);
        units -= sold / value;
        cash += sold * (1 - SELL_FEE);
      }
      let asset = monthly ? units * value + cash : capital * value / basis;
      if (monthly && !depletedDate && newMonth(i)) {
        const amount = monthly > 0 ? monthly : -Math.min(-monthly, cash);
        if (amount > 0) invested += amount; else withdrawn -= amount;
        times++;
        flows.push([(Date.parse(date) - Date.parse(basisDate)) / 86400000 / 365.25, -amount]);
        cash += amount;
        asset = units * value + cash;
        if (monthly < 0 && !(asset > 0.005)) { asset = units = cash = 0; depletedDate = date; }
      }
      if (monthly > 0 && cash > 0 && isRebalance(i)) {
        units += cash * (1 - BUY_FEE) / value;
        cash = 0;
        asset = units * value;
      }
      navSeries.push([date, asset]);
      investedSeries.push([date, invested - withdrawn]);
      ddSeries.push([date, dd * 100]);
      returnSeries.push([date, monthly ? ((asset + withdrawn) / invested - 1) * 100 : (value / basis - 1) * 100]);
    }
    const endAsset = times ? navSeries[navSeries.length - 1][1] : capital * growth;
    if (!Number.isFinite(endAsset) || !Number.isFinite(invested)) throw Error('金額超出可計算範圍。');
    const cagr = years > 0 ? growth ** (1 / years) - 1 : 0;
    return {capital, monthly, startYear, endYear, basisDate, endDate, years, growth, endAsset,
      invested, withdrawn, times, depletedDate, profit: endAsset + withdrawn - invested,
      returnRate: times ? (endAsset + withdrawn) / invested - 1 : growth - 1,
      cagr: times ? annualReturn([...flows, [years, endAsset]]) : cagr,
      mdd, navSeries, ddSeries, returnSeries, investedSeries, observations: last - first + 1};
  }

  function init({perf, document: doc = root.document, charts = root.echarts, onRange = () => {}}) {
    const $ = id => doc.getElementById(id);
    const money = value => 'NT$' + Math.round(value).toLocaleString('zh-TW');
    const percent = value => (value * 100).toFixed(2) + '%';
    const years = [...new Set((perf.nav || []).map(row => Number(row[0].slice(0, 4))))].sort((a, b) => a - b);
    const chartIds = ['chart-nav', 'chart-dd'];
    const instances = [];
    let result = null;
    const text = (id, value) => { $(id).textContent = value; };
    const colored = (id, value, number) => {
      text(id, value); $(id).className = 'v ' + (number >= 0 ? 'up' : 'down');
    };
    function clearCharts(message) {
      for (const instance of instances) instance.dispose();
      instances.length = 0;
      for (const id of chartIds) text(id, message);
    }
    function draw() {
      if (!result) return;
      if (!charts) {
        clearCharts('圖表暫時無法載入；上方績效數字、買賣清單與股數試算仍可使用。');
        return;
      }
      try {
        if (!instances.length) {
          for (const id of chartIds) {
            text(id, ''); instances.push(charts.init($(id)));
          }
          instances.forEach(instance => { instance.group = 'v5-performance'; });
          charts.connect('v5-performance');
        }
        const returns = $('pc-view').value === 'return';
        const axisColor = '#b9c7dd';
        const base = {
          animation: false, backgroundColor: 'transparent',
          grid: {left: 12, right: 24, top: 20, bottom: 12, containLabel: true},
          tooltip: {trigger: 'axis', confine: true, backgroundColor: '#26344e', borderWidth: 0,
            textStyle: {color: '#f5f5f7'}, axisPointer: {type: 'line', lineStyle: {color: '#b9c7dd', type: 'dashed'}}},
          xAxis: {type: 'time', boundaryGap: false, min: result.basisDate, max: result.endDate,
            axisLine: {lineStyle: {color: 'rgba(160,190,240,.3)'}}, axisTick: {show: false},
            axisLabel: {color: axisColor, hideOverlap: true}},
          yAxis: {type: 'value', axisLabel: {color: axisColor}, splitNumber: 4,
            splitLine: {lineStyle: {color: 'rgba(160,190,240,.14)'}}}
        };
        const compact = v => Math.abs(v) >= 100000000 ? (v / 100000000).toFixed(1) + '億'
          : Math.abs(v) >= 10000 ? (v / 10000).toFixed(1).replace(/\.0$/, '') + '萬' : Math.round(v).toLocaleString('zh-TW');
        const lines = result.times > 0 && !returns;
        instances[0].setOption({...base,
          grid: {...base.grid, top: lines ? 36 : 20},
          legend: {show: lines, top: 0, right: 8, icon: 'roundRect', itemWidth: 14, itemHeight: 3, textStyle: {color: axisColor, fontSize: 12}},
          tooltip: {...base.tooltip, valueFormatter: v => returns ? Number(v).toFixed(2) + '%' : money(Number(v))},
          yAxis: {...base.yAxis, axisLabel: {color: axisColor, formatter: v => returns ? Number(v).toLocaleString('zh-TW', {maximumFractionDigits: 2}) + '%' : compact(v)}},
          series: [{name: returns ? '累積報酬' : '模擬資產', type: 'line', smooth: false,
            data: returns ? result.returnSeries : result.navSeries, showSymbol: false,
            lineStyle: {color: '#8cc4ff', width: 2}, itemStyle: {color: '#8cc4ff'},
            areaStyle: {color: {type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
              colorStops: [{offset: 0, color: 'rgba(110,170,255,.30)'}, {offset: 1, color: 'rgba(110,170,255,0)'}]}}},
            ...(lines ? [{name: result.monthly > 0 ? '累計投入' : '本金扣掉提領', type: 'line', step: 'end',
              data: result.investedSeries, showSymbol: false, itemStyle: {color: '#ffca78'},
              lineStyle: {color: '#ffca78', width: 1.5, type: 'dashed'}}] : [])]
        }, true);
        instances[1].setOption({...base,
          tooltip: {...base.tooltip, valueFormatter: v => Number(v).toFixed(2) + '%'},
          yAxis: {...base.yAxis, max: 0, axisLabel: {color: axisColor, formatter: v => Number(v).toFixed(0) + '%'}},
          series: [{name: '距離區間高點', type: 'line', smooth: false, data: result.ddSeries,
            showSymbol: false, lineStyle: {color: '#68e3ae', width: 1.5}, areaStyle: {color: 'rgba(104,227,174,.15)'}}]
        }, true);
      } catch (_) {
        clearCharts('圖表暫時無法載入；上方績效數字、買賣清單與股數試算仍可使用。');
      }
    }
    function update() {
      try {
        const amount = Number($('pc-monthly').value || 0);
        if (!(amount >= 0)) throw Error('每月金額請填 0 以上；要減碼請在左邊選「減碼」。');
        result = calculateRange(perf, Number($('pc-cap').value), Number($('pc-y0').value), Number($('pc-y1').value),
          $('pc-flow').value === 'out' ? -amount : amount);
      } catch (error) {
        result = null;
        for (const id of ['pc-start', 'pc-ret', 'pc-profit', 'pc-end', 'pc-cagr', 'pc-mdd']) text(id, '—');
        for (const id of ['pc-start-date', 'pc-end-date', 'pc-years', 'pc-flow-note']) text(id, '');
        text('pc-range', error.message); $('pc-range').className = 'perf-status invalid';
        clearCharts('請先完成有效的本金與年份設定。');
        onRange(null);
        return;
      }
      const {times, monthly} = result, adding = times > 0 && monthly > 0;
      text('pc-start-label', adding ? '總投入' : '期初本金');
      text('pc-start', money(result.invested));
      text('pc-start-date', adding ? '含每月加碼 ' + times + ' 次' : result.basisDate + ' 起');
      colored('pc-ret', percent(result.returnRate), result.returnRate);
      const partial = result.years < 0.98;   // 未滿一年不換算年化（完整年度最短約 0.986 年）
      text('pc-years', partial ? '未滿一年' : result.years.toFixed(1) + ' 年');
      colored('pc-profit', money(result.profit), result.profit);
      text('pc-flow-note', result.withdrawn ? '含已提領 ' + money(result.withdrawn) : '');
      text('pc-end', money(result.endAsset)); text('pc-end-date', '截至 ' + result.endDate);
      if (partial || result.cagr === null) { text('pc-cagr', '—'); $('pc-cagr').className = 'v'; }
      else colored('pc-cagr', percent(result.cagr), result.cagr);
      text('pc-mdd', percent(result.mdd));
      text('pc-range', result.depletedDate ? '資產在 ' + result.depletedDate + ' 提領完畢。' : '');
      $('pc-range').className = 'perf-status' + (result.depletedDate ? ' invalid' : '');
      onRange(result);
      draw();
    }
    for (const id of ['pc-y0', 'pc-y1']) {
      for (const year of years) {
        const option = doc.createElement('option'); option.value = year; option.textContent = year + '年';
        $(id).appendChild(option);
      }
      $(id).addEventListener('change', update);
    }
    for (const id of ['pc-cap', 'pc-monthly']) $(id).addEventListener('input', update);
    $('pc-flow').addEventListener('change', update);
    $('pc-apply').addEventListener('click', update);
    $('pc-demo').addEventListener('click', () => {
      $('pc-y0').value = years[0] ?? ''; $('pc-y1').value = years.at(-1) ?? ''; update();
    });
    $('pc-view').addEventListener('change', draw);
    $('pc-y0').value = years[0] ?? ''; $('pc-y1').value = years.at(-1) ?? '';
    $('pc-cap').value = 100000;
    if (root.addEventListener) root.addEventListener('resize', () => instances.forEach(instance => instance.resize()));
    if (root.ResizeObserver) {
      const observer = new root.ResizeObserver(() => instances.forEach(instance => instance.resize()));
      chartIds.forEach(id => observer.observe($(id)));
    }
    update();
    return {update};
  }

  const api = {calculateRange, init};
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.HistoricalPerformance = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
