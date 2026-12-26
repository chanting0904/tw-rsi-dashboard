# -*- coding: utf-8 -*-
"""Web 資料產生器（canonical 版）
- 不再自行計算策略：策略唯一來源 = V5 引擎（v5_canonical.py）產出的 output/latest_signals.json
- 本檔職責：①更新本地庫（TWSE/TPEx 官方源，零 FinLab 流量）②讀 canonical + prices → 組 DATA
          ③生成 index.html（內嵌 DATA，file:// 與 GitHub Pages 皆可開）
- daily_update.py 負責每日更新 output/prices.json（持股最新收盤價）
- 用法：python update_data.py
"""
import os, sys, json, datetime
from zoneinfo import ZoneInfo
from publish_gate import load_holidays, plan_execution_day, fingerprint, confirmed_closures
from v5_engine.config import StrategyConfig
from version import RELEASE_VERSION, STRATEGY_VERSION
from v5_engine.jsonio import validation_matches
from v5_engine.recommendations import hidden_zero_asset_codes, public_warnings
HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)


# Database refresh belongs to sync_market.py; rendering only reads saved outputs.

# ---------- 1. 讀 canonical（唯一策略結果）----------
sig_path = "output/latest_signals.json"
if not os.path.exists(sig_path):
    print(f"❌ 找不到 {sig_path} — 請先執行 v5_canonical.py 產生策略結果")
    sys.exit(1)
with open(sig_path, encoding="utf-8") as f:
    SIG = json.load(f)

perf = {}
perf_path = "output/perf.json"
if os.path.exists(perf_path):
    with open(perf_path, encoding="utf-8") as f:
        perf = json.load(f)

# 2009 年起延伸回測（研究版、靜態快照；research_notes/extended_backtest.py 產生，不影響正式回測）
extended = {}
if os.path.exists("extended_backtest_2009.json"):
    with open("extended_backtest_2009.json", encoding="utf-8") as f:
        extended = json.load(f)

# 最近 5 週歷史（history/*.json 內嵌，供網頁切換）
history = []
if os.path.isdir("output/history"):
    _hist = sorted([p for p in os.listdir("output/history") if p.endswith(".json")])
    for _p in _hist[-5:]:
        with open(os.path.join("output/history", _p), encoding="utf-8") as f:
            history.append(json.load(f))
    history = sorted(history, key=lambda x: x["rebalance_date"])

# ---------- 2. 每日股價（output/prices.json，daily_update.py 產）----------
prices = {}
px_date = SIG.get("price_basis_date") or SIG.get("rebalance_date")
if os.path.exists("output/prices.json"):
    try:
        with open("output/prices.json", encoding="utf-8") as f:
            _px = json.load(f)
        prices = {str(k): v for k, v in _px.get("prices", {}).items()}
        px_date = _px.get("px_date") or px_date
    except Exception as _e:
        print(f"[prices.json] 讀取失敗（{_e}），沿用調倉價")

# ---------- 3. 組 DATA（結構：Web 只顯示，不重算）----------
holdings_a, holdings_b, sells, restricted_holdings = [], [], [], []
_hidden_zero_assets = hidden_zero_asset_codes(SIG)
for a in SIG.get("actions", []):
    if str(a["stock_code"]) in _hidden_zero_assets:
        continue
    if a["action"] == "SELL":
        sells.append({"code": a["stock_code"], "name": a["stock_name"], "pool": a["channel"],
                      "reason": a["reason"], "shares": a["sell_shares"],
                      "amount": a["estimated_sell_amount"], "price": a["price"],
                      "current_weight": a.get("current_weight", 0), "rank": a.get("rank"),
                      "price_kind": a.get("price_kind", "CLOSE")})
        continue
    quote_date = a.get('price_date') or SIG.get('price_basis_date', SIG.get('rebalance_date'))
    minimum_quote_date=max(a.get('price_valid_from') or '',quote_date or '')
    use_latest_quote = a['stock_code'] in prices and px_date >= minimum_quote_date and a.get('allocation_eligible', True)
    item = {
        "code": a["stock_code"], "name": a["stock_name"], "channel": a["channel"],
        "rank": a["rank"], "action": a["action"], "reason": a["reason"],
        "target_weight": a["target_weight"], "current_weight": a["current_weight"],
        "weight_diff": a["weight_diff"],
        "target_shares": a["target_shares"], "current_shares": a["current_shares"],
        "buy_shares": a["buy_shares"], "sell_shares": a["sell_shares"],
        "estimated_buy_amount": a["estimated_buy_amount"],
        "estimated_sell_amount": a["estimated_sell_amount"],
        "px": prices.get(a["stock_code"]) if use_latest_quote else a["price"],
        "px_date": px_date if use_latest_quote else quote_date,
        "price_kind": 'CLOSE' if use_latest_quote else a.get('price_kind','CLOSE'),
        "price_valid_from":minimum_quote_date,
        "post_weight": a.get('post_weight', a['target_weight']),
        "post_shares": a.get('post_shares', a['target_shares']),
        "recommendation_note": a.get('recommendation_note', ''),
        "allocation_eligible": a.get('allocation_eligible', True),
        "trading_status": a.get('trading_status', 'TRADABLE'),
    }
    if not item['allocation_eligible']:
        if item['post_shares'] > 0:
            restricted_holdings.append(item)
        continue
    holdings_a.append(item)

for asset in SIG.get('restricted_assets', []):
    if str(asset['code']) in _hidden_zero_assets:
        continue
    if any(row['code']==asset['code'] for row in restricted_holdings):
        continue
    restricted_holdings.append({'code':asset['code'],'name':asset.get('name',asset['code']),
        'post_shares':asset['shares'],'post_weight':asset['book_value']/SIG['portfolio_value'],
        'px':asset.get('last_quote'),'px_date':asset.get('last_quote_date'),
        'recommendation_note':'歷史受限持股；保守估值 '+str(round(asset['book_value'],2))+' 元，不列入下單或可用現金。'})

_now_tw = datetime.datetime.now(ZoneInfo("Asia/Taipei"))
week_last = plan_execution_day(_now_tw.date(), load_holidays(), now=_now_tw)
def read_optional(path):
    try:
        with open(path, encoding='utf-8') as source:
            return json.load(source)
    except (OSError, ValueError):
        return {}

_calendar = read_optional('holidays.json')
_validation = read_optional('output/validation_log.json')
from weekly_status import sync_ready_status
_weekly_status = sync_ready_status(SIG, _validation, perf, path=os.path.join(HERE, 'output', 'weekly_status.json'))
from v5_engine.order_quotes import build_order_quotes
_order_quotes=build_order_quotes(SIG,prices,px_date,read_optional('output/security_status.json'))
# 第二次處置（全額預收）只做提醒，不影響選股與發布；抓不到時頁面標示「未核對」。
_prepay_checked=None
if _order_quotes:
    try:
        from v5_engine.disposal import fetch_prepay
        for _code,_flag in fetch_prepay(px_date).items():
            if _code in _order_quotes:
                _order_quotes[_code]['prepay']=_flag
        _prepay_checked=px_date
    except Exception as _error:
        print('處置公告抓取失敗，網頁不標示全額預收：',_error)
_previous_model_signal = next((h for h in reversed(history) if h.get('rebalance_date','') < SIG.get('rebalance_date','')), None)
_previous_capital_signal = _previous_model_signal
if os.path.exists('output/previous_capital_signal.json'):
    with open('output/previous_capital_signal.json', encoding='utf-8') as _source:
        _previous_capital_signal = json.load(_source)
    if (not isinstance(_previous_capital_signal, dict) or not isinstance(_previous_capital_signal.get('actions'), list)
            or not _previous_capital_signal.get('rebalance_date')
            or _previous_capital_signal['rebalance_date'] >= SIG.get('rebalance_date','')):
        raise ValueError('上週已發布資金承接訊號無效，停止重建網頁')
    if SIG.get('predecessor_digest'):
        from v5_engine.jsonio import document_digest
        if document_digest(_previous_capital_signal) != SIG['predecessor_digest']:
            raise ValueError('本週訊號與上週已發布持股不一致，停止重建網頁')
        _previous_model_signal = _previous_capital_signal
    elif _previous_model_signal and _previous_model_signal['rebalance_date'] != _previous_capital_signal['rebalance_date']:
        _published_day = datetime.date.fromisoformat(_previous_capital_signal['rebalance_date'])
        _model_day = datetime.date.fromisoformat(_previous_model_signal['rebalance_date'])
        _no_quotes = read_optional('output/data_status.json').get('no_quote_days', [])
        if (str(_published_day) not in _no_quotes or _model_day >= _published_day
                or _model_day.isocalendar()[:2] != _published_day.isocalendar()[:2]):
            raise ValueError('上週已發布計畫與歷史模型日期不一致，停止重建網頁')
        _previous_model_signal = dict(_previous_model_signal,
            published_reference_date=str(_published_day),
            reference_reason='NO_OFFICIAL_QUOTES_ON_PUBLISHED_DATE')
# 減資停牌中的持股：券商總資產通常不含，網頁提供補算；資料讀不到時只是不顯示，不擋發布。
_capital_addback = []
try:
    from v5_engine.capital_addback import addback_items, official_reductions
    _capital_addback = addback_items(SIG, _previous_capital_signal, official_reductions(HERE, SIG["rebalance_date"]))
except Exception as _error:
    print('減資停牌補算資料讀取失敗，網頁不顯示：', _error)
DATA = {
    "capital_signal": SIG,
    "capital_addback": _capital_addback,
    "previous_capital_signal": _previous_capital_signal,
    "previous_model_signal": _previous_model_signal,
    "canonical_hash": fingerprint(SIG),
    "order_quotes": _order_quotes,
    "prepay_checked": _prepay_checked,
    "fee_model": SIG.get("fee_model", {}),
    "share_delivery_check": SIG.get("share_delivery_check", {}),
    "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    "expected_rebal_date": week_last.isoformat() if week_last else None,
    "calendar_years": list(_calendar),
    "holidays": sorted({day for days in _calendar.values() for day in days}),
    "closures": sorted(confirmed_closures()),
    "weekly_status": _weekly_status,
    "sig_validated": validation_matches(SIG,_validation,perf) and _validation.get('verdict') == 'PASS' and _validation.get('strategy_version') == SIG.get('strategy_version', STRATEGY_VERSION) and _validation.get('rebalance_date') == SIG.get('rebalance_date') and _validation.get('release_version') == SIG.get('release_version'),
    "signal_mode": SIG.get("signal_mode", "CLOSE_SIMULATION"),
    "price_basis_date": SIG.get("price_basis_date") or SIG.get("rebalance_date"),
    "strategy_version": SIG.get("strategy_version", STRATEGY_VERSION),
    "release_version": SIG.get("release_version"),
    "review_only": os.environ.get("V5_REVIEW_MODE") == "1",
    "selection_rules": SIG.get("selection_rules", {}),
    "receivables": SIG.get("receivables", 0),
    "buy_fee": SIG.get("buy_fee", StrategyConfig().buy_fee),
    "minimum_commission": SIG.get("minimum_commission", StrategyConfig().minimum_commission),
    "pending_assets": SIG.get("pending_assets", []),
    "sig_date": SIG.get("sig_date"),
    "rebal_date": SIG.get("rebalance_date"),
    "sig_generated_at": SIG.get("generated_at"),
    "sig_commit_sha": SIG.get("commit_sha"),
    "px_date": px_date,
    "counts": {action:sum(row['action'] == action for row in holdings_a + holdings_b) + (len(sells) if action == 'SELL' else 0)
               for action in ['BUY', 'SELL', 'REBALANCE_BUY', 'REBALANCE_SELL', 'HOLD']},
    "buy_total": SIG.get("buy_total", 0), "sell_total": SIG.get("sell_total", 0),
    "cash": SIG.get("cash", 0), "buffer": SIG.get("buffer", 0),
    "portfolio_value": SIG.get("portfolio_value", 0),
    "warnings": [warning.replace("該通道權重", "配置權重") for warning in public_warnings(SIG) if not warning.startswith(("通道配置", "B 通道僅"))] + [f"{a['stock_code']} 沒有最新行情，沿用訊號基準價格" for a in SIG.get("actions", []) if a["action"] != "SELL" and a.get('allocation_eligible', True) and a["stock_code"] not in prices],
    "holdings_a": holdings_a, "holdings_b": holdings_b, "sells": sells,
    "restricted_holdings": restricted_holdings,
    "history": history,
    "perf": perf,
    "extended": extended,
}

# ---------- 4. 生成 HTML ----------
DATA_JSON = json.dumps(DATA, ensure_ascii=False)

HTML = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>天穹紅蓮三重脈衝時空追擊者</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.1/dist/echarts.min.js"></script>
<style>
__DASHBOARD_CSS__
</style>
</head>
<body>
<script>__INTRO_UI_JS__</script>
<div class="wrap">
  <header>
    <h1><svg class="brand-mark" viewBox="0 0 36 36" aria-hidden="true"><path d="M18 5c4.6 5 6.6 9.800 6.600 14.200S22 27.400 18 30c-4-2.600-6.600-6.400-6.600-10.800S13.400 10 18 5Z" fill="#ff5c5c"/><path d="M4 13.500c4.700.4 8.300 2.500 10.300 6 1.700 3 2.300 6.500 3.700 10.500-9-.6-14-6.600-14-16.500Z" fill="#c9283f"/><path d="M32 13.500c-4.700.4-8.300 2.500-10.300 6-1.700 3-2.300 6.500-3.700 10.500 9-.6 14-6.600 14-16.500Z" fill="#c9283f"/></svg><span>天穹紅蓮三重脈衝時空追擊者</span></h1>
  </header>
<div class="version-panel"><div><div class="version-title">本週調倉</div><div class="version-sub"><span class="ready-label" id="preview-ready-label">本週計畫已完成</span></div></div><div class="version-date">調倉日 <strong id="preview-rebalance"></strong><br>資料基準 <strong id="preview-basis"></strong></div></div>
<div class="version-update" id="preview-update-notice" hidden role="alert"><strong id="preview-update-title"></strong><p id="preview-update-text"></p><button id="preview-update-dismiss" type="button">收起提醒</button></div>


  <div id="warnbox" class="warnbox" style="display:none"></div>
  <div id="freshnessbox" class="freshnessbox" role="status" aria-live="polite"><b id="weekly-title">正在確認本週狀態</b><span id="weekly-detail" class="status-detail"></span></div>


<section class="result-overview"><h2>本次調倉摘要</h2><div class="result-metrics"><div class="result-metric buy"><label>買進／加碼</label><strong id="preview-buy-count">—</strong></div><div class="result-metric sell"><label>賣出／減碼</label><strong id="preview-sell-count">—</strong></div><div class="result-metric"><label>調整後股票倉位</label><strong id="preview-exposure">—</strong></div><div class="result-metric cash"><label>預估剩餘資金</label><strong id="preview-cash">—</strong></div></div><p id="preview-result-note" class="note"></p></section>
<section class="capital-panel">
    <h2>總資金（持股市值＋現金）</h2>
    <div class="capbar">
      <label for="cap-previous">上週總資金</label><input type="number" id="cap-previous" min="10000" max="1000000000000" step="1" placeholder="有紀錄可留空">
      <label for="cap">本週總資金</label><input type="number" id="cap" min="10000" step="10000" placeholder="輸入本週總資金" title="請填資料基準日收盤的總資產">
      <button id="cap-apply">計算本週買賣</button>
      <button id="cap-reset" class="ghost">重新設定</button>
    </div>
    <div id="addback" class="addback" hidden>
      <label><input type="checkbox" id="addback-on"> <b id="addback-label"></b></label>
      <div id="addback-help" class="note"></div>
      <div id="addback-note" class="note" role="status"></div>
    </div>
    <details class="capital-explanation"><summary>資金怎麼填？</summary><div class="note">・填資料基準日收盤的總資產（股票市值＋現金）。<br>・<b>補單時維持原本的金額</b>，不要改填現在的總資產。<br>・決定下單後按「我照這份下單」，下週會自動接續股數。<br>・第一次使用：先在下方輸入實際持股，上週總資金可留空。</div></details>
    <div id="cap-storage-note" class="note" role="status"></div>

  </section>

  <section class="orders-panel"><div class="orders-heading"><h2>本週買賣清單</h2></div><div id="weekly-capital-error" class="note" role="status">請輸入兩週總資金，再按「計算本週買賣」。</div><div id="weekly-capital-results" hidden><div id="weekly-capital-summary" class="note"></div><div id="weekly-capital-basis" class="note basis-note"></div><div class="orders-actions"><button id="weekly-capital-ordered">我照這份下單</button><button id="weekly-capital-copy" class="ghost">複製買賣清單</button><button id="weekly-capital-tg" class="ghost">存到 Telegram</button><button id="weekly-capital-backup" class="ghost">複製備份碼</button><span id="weekly-capital-copy-note" class="note"></span></div><div id="weekly-capital-table"></div></div><details class="backup-import"><summary>換電腦或手機？貼上備份碼</summary><textarea id="weekly-capital-import-text" rows="3" placeholder="貼上 Telegram 裡的整段訊息，或「V5備份1:」開頭的備份碼"></textarea><button id="weekly-capital-import" class="ghost">匯入備份</button><div id="weekly-capital-import-note" class="note"></div></details><button id="weekly-capital-clear" class="ghost clear-records">清除股數紀錄</button></section>
  <section>
    <details id="order-planner"><summary>輸入實際持股</summary>
      <div class="note">有未成交或股數不同時，在這裡填<b>全部</b>持股，每行一檔（單位是股）；沒有持股填「空手」。待領配股不要算入。</div>
      <label for="order-holdings">當次持股</label><textarea id="order-holdings" class="order-input" placeholder="大世科 71&#10;2412 104"></textarea>
      <div class="order-controls">
        <label for="order-mode">委託價格</label><select id="order-mode"><option value="stress">買進＋10%／賣出－10%估算</option><option value="reference">依頁面基準行情</option></select>
        <button id="order-calc">用實際持股計算</button><button id="order-clear" class="ghost">清除當次資料</button>
      </div>
    <div class="note">・<b>前一天預約盤後零股：照「資金試算價」掛（買進＋10%、賣出－10%）</b>，實際可掛的價格以券商顯示為準。<br>・「建議掛單限價」只差 1%，隔天常掛不到，預約單不要用。<br>・台北市下午停班時盤後零股停止交易：改在 13:30 前下盤中零股，或下一個交易日補單；成交股數請在 14:30 以後再填。</div>
      <div id="order-error" class="note" role="alert"></div>
      <div id="order-results" hidden><div id="order-summary" class="note" role="status"></div><div class="order-controls"><button id="order-copy" class="ghost">複製買賣清單</button><span id="order-copy-note" class="note"></span></div><div style="overflow-x:auto"><table id="order-table"></table></div></div>
    </details>
    <div id="delivery-check-note" class="note"></div>
  </section>

  <details id="model-reference"><summary><span id="ops-title">策略模型參考</span></summary>
    <div id="ops"></div>
    <div id="restrictednote" class="note"></div>
    <details id="pendingbox" class="note" style="display:none"><summary id="pendingsummary"></summary><div id="pendingnote"></div></details>

  <section id="histsec" style="display:none">
    <h2>歷史調倉週</h2>
    <div class="capbar">
      <select id="histsel" aria-label="選擇歷史調倉週"></select>
    </div>
    <div id="histview"></div>
  </section>

  </details>

  <section id="performance-section">
    <h2>歷史績效互動計算器</h2>
    <div class="capbar perf-controls">
      <label for="pc-cap">回測本金</label><input type="number" id="pc-cap" min="1" step="10000" placeholder="例如：100000">
      <label for="pc-monthly">每月加碼／減碼</label><div class="perf-flow"><select id="pc-flow" aria-label="每月加碼或減碼"><option value="in">加碼</option><option value="out">減碼</option></select><input type="number" id="pc-monthly" min="0" step="1000" inputmode="numeric" placeholder="0"></div>
      <label for="pc-y0">起始年</label>
      <select id="pc-y0"></select>
      <label for="pc-y1">結束年</label>
      <select id="pc-y1"></select>
      <button id="pc-apply">計算</button>
      <button id="pc-demo" class="ghost">查看全期</button>
    </div>
    <div id="pc-range" class="perf-status" role="status" aria-live="polite"></div>
    <div class="cards perf-cards">
      <div class="card"><div class="k" id="pc-start-label">期初本金</div><div class="v" id="pc-start">—</div><div class="s" id="pc-start-date"></div></div>
      <div class="card"><div class="k">期末資產</div><div class="v" id="pc-end">—</div><div class="s" id="pc-end-date"></div></div>
      <div class="card"><div class="k">總獲利</div><div class="v" id="pc-profit">—</div><div class="s" id="pc-flow-note"></div></div>
      <div class="card"><div class="k">累積報酬率</div><div class="v" id="pc-ret">—</div><div class="s" id="pc-years"></div></div>
      <div class="card"><div class="k">年化報酬</div><div class="v" id="pc-cagr">—</div></div>
      <div class="card"><div class="k">最大回撤</div><div class="v down" id="pc-mdd">—</div></div>
    </div>
    <div class="perf-plot">
      <div class="perf-chart-heading"><h3>模擬資產走勢</h3><label class="perf-view">顯示<select id="pc-view"><option value="asset">資產金額</option><option value="return">累積報酬 %</option></select></label></div>
      <div id="chart-nav" class="chart" role="img" aria-label="所選期間的每日模擬資產走勢"></div>
    </div>
    <div class="perf-plot perf-drawdown"><div class="perf-chart-heading"><h3>距離高點的跌幅</h3></div>
      <div id="chart-dd" class="chart small" role="img" aria-label="所選期間每日距離資產高點的跌幅"></div>
    </div>
  </section>

  <section id="monthly-returns-section">
    <h2>每月盈虧 <span class="tag" id="monthly-returns-period"></span></h2>
    <div class="note" style="margin:0 0 12px">點月份看最賺／最虧股票</div>
    <div class="monthly-scroll" id="monthly-returns-table" tabindex="0" role="region" aria-label="可左右捲動的月報酬表"></div>
  </section>

  <section id="extended-section" hidden>
    <h2>2009 年起延伸回測 <span class="tag">研究參考</span></h2>
    <div class="cards perf-cards">
      <div class="card"><div class="k">年化報酬</div><div class="v" id="ext-cagr">—</div><div class="s" id="ext-period"></div></div>
      <div class="card"><div class="k">最大回撤</div><div class="v down" id="ext-mdd">—</div></div>
      <div class="card"><div class="k">2009～2014 年化</div><div class="v" id="ext-early">—</div></div>
    </div>
    <div class="perf-plot"><div class="perf-chart-heading"><h3>模擬資產走勢（對數刻度）</h3></div><div id="ext-chart" class="chart"></div></div>
    <div class="monthly-scroll" tabindex="0" role="region" aria-label="2009 年起各年報酬"><table id="ext-years" class="ext-years"></table></div>
  </section>

  <footer>歷史回測不代表未來收益，本頁不構成投資建議。｜V5.0.0</footer>
</div>

<script>
__PERFORMANCE_UI_JS__
__ORDER_PLANNER_JS__
__ORDER_PLANNER_UI_JS__
const DATA = __DATA_JSON__;
__WEEKLY_STATUS_JS__
__WEEKLY_CAPITAL_JS__
__WEEKLY_CAPITAL_UI_JS__

const $ = (id) => document.getElementById(id);
const F = (n, d) => (n==null || isNaN(n)) ? "—" : Number(n).toLocaleString("zh-TW", {minimumFractionDigits: d||0, maximumFractionDigits: d||0});
const P = (n, d) => (n==null || isNaN(n)) ? "—" : (n*100).toFixed(d||1) + "%";
const M = (n) => (n==null || isNaN(n)) ? "—" : "NT$" + Number(n).toLocaleString("zh-TW", {maximumFractionDigits: 0});

const ACT_LABEL = {BUY:"買進", SELL:"賣出", REBALANCE_BUY:"加碼", REBALANCE_SELL:"減碼", HOLD:"持有"};
const ACT_CLS = {BUY:"b-buy", SELL:"b-sell", REBALANCE_BUY:"b-rebup", REBALANCE_SELL:"b-rebdn", HOLD:"b-hold"};
const ORDER = ["SELL", "REBALANCE_SELL", "BUY", "REBALANCE_BUY", "HOLD"];

/* ================= 唯一資金基準 ================= */
function capitalStorage(action, value) {
  try {
    if (action === 'getItem') return localStorage.getItem('v4_user_capital');
    if (action === 'setItem') localStorage.setItem('v4_user_capital', value);
    if (action === 'removeItem') localStorage.removeItem('v4_user_capital');
  } catch (_) {
    const note = $('cap-storage-note');
    if (note) note.textContent = '瀏覽器無法記住本金，本次試算仍有效；重新整理後請再確認輸入。';
  }
  return null;
}
let USER_CAPITAL = parseFloat(capitalStorage('getItem') || "100000") || 100000;
if (!Number.isFinite(USER_CAPITAL) || USER_CAPITAL < 10000 || USER_CAPITAL > 1e12) USER_CAPITAL = 100000;
let ORDER_PLANNER_UI = null;
let WEEKLY_CAPITAL_UI = null;
/* ================= 排序（V5 權重不變，僅排列） ================= */
function cmp(a, b) { return a < b ? -1 : (a > b ? 1 : 0); }
function sortList(rows, k1, d1, k2, d2) {
  return rows.slice().sort((x, y) => {
    let c = cmp(x[k1], y[k1]) * d1;
    if (c) return c;
    c = cmp(x[k2], y[k2]) * d2;
    if (c) return c;
    return String(x.code || "").localeCompare(String(y.code || ""));
  });
}
// BUY：目標權重 ↓、Rank ↑、代號 ↑
// SELL：目前權重 ↓、Rank ↑、代號 ↑
// REBALANCE_BUY：權重差 ↓、Rank ↑、代號 ↑
// REBALANCE_SELL：|權重差| ↓、Rank ↑、代號 ↑
// HOLD：目標權重 ↓、Rank ↑、代號 ↑
const SORTER = {
  "BUY":            (r) => sortList(r, "target_weight", -1, "rank", 1),
  "SELL":           (r) => sortList(r, "current_weight", -1, "rank", 1),
  "REBALANCE_BUY":  (r) => sortList(r, "weight_diff", -1, "rank", 1),
  "REBALANCE_SELL": (r) => sortList(r, "weight_diff", 1, "rank", 1).sort((x, y) => Math.abs(y.weight_diff||0) - Math.abs(x.weight_diff||0) || cmp(x.rank, y.rank) || String(x.code).localeCompare(String(y.code))),
  "HOLD":           (r) => sortList(r, "target_weight", -1, "rank", 1),
};

/* ================= meta / 警告 ================= */
if (DATA.review_only) {
  const banner = document.createElement('div');
  banner.className = 'warnbox'; banner.style.display = 'block';
  banner.textContent = '候選研究版，尚未上線。請先確認回測結果，再決定是否採用。';
  document.querySelector('.wrap').prepend(banner);
}
// 「本週無買賣動作」說的是共用模型；個人清單可能仍要買賣，不顯示以免誤會。
const warns = (DATA.warnings || []).filter(x => !x.startsWith("本週無買賣動作"));
if (warns.length) {
  const w = $("warnbox");
  w.style.display = "block";
  w.innerHTML = warns.map(x => "⚠️ " + x).join("<br>");
}

// Recompute from today's Taipei date, even if this HTML was built last week.
let publicWeeklyStatus = DATA.weekly_status || {};
function renderFreshnessStatus() {
  const result = weeklyReadiness(DATA, taipeiDate(), publicWeeklyStatus);
  if(WEEKLY_CAPITAL_UI)WEEKLY_CAPITAL_UI.validateFreshness();
  const box = $("freshnessbox");
  box.className = 'freshnessbox weekly-' + result.state;
  $("weekly-title").textContent = result.title; if(document.getElementById("preview-ready-label"))document.getElementById("preview-ready-label").textContent=result.title;
  $("weekly-detail").textContent = result.detail;
  $("ops-title").textContent = '策略模型參考' + (result.state === 'ready' ? '' : '（最近一期，本週尚未確認）');
}
renderFreshnessStatus();
async function refreshWeeklyStatus() {
  renderFreshnessStatus();
  if (!/^https?:$/.test(location.protocol)) return;
  try {
    const response = await fetch('output/weekly_status.json?t=' + Date.now(), {cache: 'no-store', signal: AbortSignal.timeout(5000)});
    if (!response.ok) return;
    const status = await response.json();
    if (status && typeof status === 'object') {
      publicWeeklyStatus = status;
      renderFreshnessStatus();
      if(window.renderRevisionStatus)window.renderRevisionStatus(status);
    }
  } catch (_) { /* Keep the offline calendar/date check when the server is unavailable. */ }
}
refreshWeeklyStatus();
setInterval(refreshWeeklyStatus, 60000);

/* ================= 本金輸入 ================= */
function persistCap() {
  const v = parseFloat($("cap").value);
  if (Number.isFinite(v) && v >= 10000 && v <= 1e12) { $('cap-storage-note').textContent=''; USER_CAPITAL = v; capitalStorage('setItem', String(v)); }
  else { $('cap-storage-note').textContent='請輸入10,000元至1兆元的有效本金；本次未計算。'; return; }
  $("cap").value = USER_CAPITAL;
  renderAll();
}
$("cap").addEventListener("input", (e) => {
  const v = parseFloat(e.target.value);
  if (Number.isFinite(v) && v >= 10000 && v <= 1e12) { if ($('cap-storage-note').textContent.startsWith('請輸入')) $('cap-storage-note').textContent=''; USER_CAPITAL = v; renderAll(); }   // 即時預覽
});
$("cap-apply").addEventListener("click", persistCap);
$("cap-reset").addEventListener("click", () => {
  $('cap-storage-note').textContent='';
  capitalStorage('removeItem');
  USER_CAPITAL = 100000;
  $("cap").value = "";
  renderAll();
});

/* ================= 資料彙整 ================= */
function allHolds() {
  return DATA.holdings_a || [];
}
function groupByAction(rows) {
  const g = {BUY:[], SELL:[], REBALANCE_BUY:[], REBALANCE_SELL:[], HOLD:[]};
  rows.forEach(r => { if (g[r.action]) g[r.action].push(r); });
  return g;
}

/* ================= 本週操作（四區塊＋排序） ================= */
function renderOps() {
  const named = row => row.name + (row.rank ? "｜第 " + row.rank + " 名" : "");
  const rows = allHolds();
  const g = groupByAction(rows);
  const sells = (DATA.sells||[]).slice();
  sells.sort((x, y) => (y.current_weight||0) - (x.current_weight||0) || cmp(x.rank, y.rank) || String(x.code).localeCompare(String(y.code)));

  const blocks = [];
  if (sells.length) blocks.push({key:"SELL", title:"先賣出", rows: sells.map(s => ({
    code: s.code, name: s.name, rank: s.rank, px: s.price,
    weight: s.current_weight || 0, reason: s.reason, cls:"sell",
    line: named(s) + "｜原因 " + (s.reason||"—")
  }))});

  const rebSell = SORTER["REBALANCE_SELL"](g.REBALANCE_SELL||[]);
  if (rebSell.length) blocks.push({key:"REBALANCE_SELL", title:"再減碼", rows: rebSell.map(r => ({
    code: r.code, name: r.name, rank: r.rank, px: r.px,
    weight: Math.abs(r.weight_diff||0), cls:"reb",
    line: named(r)
  }))});

  const buys = SORTER["BUY"](g.BUY||[]);
  if (buys.length) blocks.push({key:"BUY", title:"再買入", rows: buys.map(r => ({
    code: r.code, name: r.name, rank: r.rank, px: r.px,
    weight: r.target_weight || 0, cls:"buy",
    line: named(r)
  }))});

  const rebBuy = SORTER["REBALANCE_BUY"](g.REBALANCE_BUY||[]);
  if (rebBuy.length) blocks.push({key:"REBALANCE_BUY", title:"再加碼", rows: rebBuy.map(r => ({
    code: r.code, name: r.name, rank: r.rank, px: r.px,
    weight: r.weight_diff || 0, cls:"reb",
    line: named(r)
  }))});

  const holds = SORTER["HOLD"](g.HOLD||[]);
  if (holds.length) blocks.push({key:"HOLD", title:"續抱", rows: holds.map(r => ({
    code: r.code, name: r.name, rank: r.rank, px: r.px,
    weight: r.target_weight || 0, cls:"hold",
    line: named(r)
  }))});

  blocks.forEach(block => block.rows.forEach(row => {
    const original = rows.find(item => item.code === row.code);
    if ((original || sells.find(item => item.code === row.code))?.price_kind === 'EX_RIGHTS_REFERENCE') row.line += '｜除權息／減資參考價';
    if (original?.recommendation_note) row.line += '｜⚠️ ' + original.recommendation_note;
  }));
  const box = $("ops");
  if (!blocks.length) { box.innerHTML = '<div class="empty">本週無任何買賣動作</div>'; return; }
  box.innerHTML = blocks.map(b =>
    '<div class="opblock"><div class="op-title ' + b.cls + '">' + b.title + ' <span class="cnt">' + b.rows.length + ' 檔</span></div>' +
    '<div class="op-list">' + b.rows.map(r =>
      '<div class="op-row"><span class="badge ' + r.cls + '">' + r.code + '</span><span>' + r.line + '</span></div>'
    ).join("") + '</div></div>'
  ).join("");
}

function renderRestrictedHoldings() {
  const pending = DATA.pending_assets || [];
  $("pendingbox").style.display = pending.length ? '' : 'none';
  $("pendingsummary").textContent = '模擬待領配股 ' + pending.length + ' 筆：目前不用另外下單';
  $("pendingnote").textContent = pending.length ? pending.map(row =>
    row.code + ' ' + row.shares + ' 股｜除權日 ' + row.ex_date + '｜' + (row.tradable_date ? row.tradable_date + ' 起可交易' : '日期待確認')
  ).join('；') : '';
  const rows = DATA.restricted_holdings || [];
  const box = $("restrictednote");
  box.innerHTML = rows.length ? '<b>不能買賣的歷史持股</b><br>' + rows.map(row =>
    row.code + ' ' + row.name + '｜' + row.recommendation_note + '｜最後報價 ' + F(row.px, 2) + '（' + (row.px_date || '日期未知') + '）'
  ).join('<br>') : '';
}

/* ================= 績效圖（回測口徑，不隨本金） ================= */
function renderMonthlyReturns(range) {
  const box=document.getElementById('monthly-returns-table');
  if(range===null){box.textContent='請先完成有效的本金與年份設定。';document.getElementById('monthly-returns-period').textContent='尚未選擇有效區間';return;}
  const perf=DATA.perf||{}, nav=perf.nav||[];
  if(!nav.length){box.textContent='尚無月報酬資料。';return;}
  const months=new Map(), years=new Map();
  let basis=Number(perf.start_capital);
  if(!(basis>0)){box.textContent='缺少有效期初本金，暫不顯示月報酬。';return;}
  for(const [date,value] of nav){
    if(!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(date)||!(Number(value)>0)){box.textContent='資產資料不完整，暫不顯示月報酬。';return;}
    const month=date.slice(0,7),year=date.slice(0,4);
    if(!months.has(month))months.set(month,{basis,end:Number(value),date});
    else Object.assign(months.get(month),{end:Number(value),date});
    if(!years.has(year))years.set(year,{basis,end:Number(value)});
    else years.get(year).end=Number(value);
    basis=Number(value);
  }
  const last=nav[nav.length-1][0];
  document.getElementById('monthly-returns-period').textContent='截至 '+last;
  const table=document.createElement('table');table.className='monthly-returns';
  table.setAttribute('aria-label','策略回測每月報酬率百分比');
  const head=table.createTHead().insertRow();
  for(const name of ['年份',...Array.from({length:12},(_,i)=>(i+1)+'月'),'全年／今年累計']){
    const th=document.createElement('th');th.scope='col';th.textContent=name;head.appendChild(th);
  }
  const body=table.createTBody();
  function paint(cell,ret){
    const value=ret*100,rounded=Number(value.toFixed(2));
    cell.textContent=(rounded>0?'+':'')+rounded.toFixed(2)+'%';
    cell.classList.add('month-tile');
    if(rounded){cell.classList.add(rounded>0?'up':'down');cell.style.setProperty('--tile-rgb',rounded>0?'232,72,92':'38,160,118');cell.style.setProperty('--tile-strength',(.09+Math.min(Math.abs(value)/20,1)*.19).toFixed(3));}
  }
  for(const [year,annual] of [...years].reverse()){
    if(range&&(Number(year)<range.startYear||Number(year)>range.endYear))continue;
    const row=body.insertRow(),label=document.createElement('th');label.scope='row';label.textContent=year;row.appendChild(label);
    for(let n=1;n<=12;n++){
      const key=year+'-'+String(n).padStart(2,'0'),m=months.get(key),cell=row.insertCell();
      if(!m){cell.textContent='—';cell.title='尚無資料';cell.classList.add('month-empty');continue;}
      paint(cell,m.end/m.basis-1);cell.title=key+'｜截止 '+m.date;
      if(key===last.slice(0,7)){cell.classList.add('month-current');const mark=document.createElement('small');mark.textContent='截至 '+last.slice(5);cell.appendChild(mark);}
      if(DATA.perf?.monthly_contributions?.months?.[key]){
      const trigger=document.createElement('button');trigger.type='button';trigger.className='month-details-trigger';
      trigger.setAttribute('aria-label',year+'年'+n+'月，報酬'+Number(((m.end/m.basis-1)*100).toFixed(2)).toFixed(2)+'%，查看最賺錢與最虧錢股票');
      while(cell.firstChild)trigger.appendChild(cell.firstChild);cell.appendChild(trigger);
      trigger.addEventListener('click',()=>openMonthlyDetails(key));
      }
    }
    const cell=row.insertCell();paint(cell,annual.end/annual.basis-1);cell.classList.add('monthly-annual');
  }
  box.replaceChildren(table);
}

/* ================= 歷史週 ================= */
function renderHist() {
  if (!DATA.history || !DATA.history.length) return;
  $("histsec").style.display = "block";
  const sel = $("histsel");
  DATA.history.forEach((h, i) => {
    const opt = document.createElement("option");
    opt.value = i; opt.textContent = h.rebalance_date + '｜' + (h.release_version || h.strategy_version || '歷史版本');
    sel.appendChild(opt);
  });
  sel.addEventListener("change", () => {
    const h = DATA.history[parseInt(sel.value)];
    if (!h) return;
    const g = groupByAction((h.actions || []).filter(a => a.action === 'SELL' || a.allocation_eligible !== false));
    const rows = []
      .concat(SORTER["SELL"](g.SELL||[]))
      .concat(SORTER["REBALANCE_SELL"](g.REBALANCE_SELL||[]))
      .concat(SORTER["BUY"](g.BUY||[]))
      .concat(SORTER["REBALANCE_BUY"](g.REBALANCE_BUY||[]))
      .concat(SORTER["HOLD"](g.HOLD||[]))
      .map(a => {
        const w = a.action === "REBALANCE_SELL" ? Math.abs(a.weight_diff||0) : (a.action === "BUY" || a.action === "REBALANCE_BUY" || a.action === "SELL" ? (a.action === "SELL" ? a.current_weight||0 : a.target_weight||0) : a.target_weight||0);
        return '<div class="op-row"><span class="badge ' + ACT_CLS[a.action] + '">' + ACT_LABEL[a.action] + '</span><span>' +
          a.stock_name + '｜權重 ' + P(a.target_weight || 0,2) + '</span></div>';
      }).join("");
    $("histview").innerHTML =
      (rows ? '<div class="op-list" style="margin-top:12px">' + rows + '</div>' : '<div class="empty">該週無明細</div>') +
      ((h.actions || []).some(a => a.action !== 'SELL' && a.allocation_eligible === false) ? '<div class="note">另有不能買賣的歷史持股，未列出。</div>' : '');
  });
  sel.value = DATA.history.length - 1;
  sel.dispatchEvent(new Event("change"));
}

/* ================= 全部渲染 ================= */
function renderAll() {
  renderOps();
  renderRestrictedHoldings();
  if (ORDER_PLANNER_UI) ORDER_PLANNER_UI.render();
  if ($("histsel").options.length) $("histsel").dispatchEvent(new Event("change"));
}
$("cap").value = "";
renderAll();
renderHist();
HistoricalPerformance.init({perf:DATA.perf,onRange:renderMonthlyReturns});
(function renderExtended(){try{
  const E=DATA.extended||{};
  if(!E.yearly||!E.yearly.length)return;
  const pct=v=>(v>0?'+':'')+Number(v).toFixed(1)+'%';
  const cls=v=>v>0?'up':(v<0?'down':'');
  $("extended-section").hidden=false;
  $("ext-cagr").textContent=Number(E.cagr).toFixed(2)+'%';
  $("ext-mdd").textContent=Number(E.mdd).toFixed(2)+'%';
  $("ext-early").textContent=Number(E.cagr_2009_2014).toFixed(2)+'%';
  $("ext-period").textContent=E.start+' ～ '+E.end;
  const head='<tr><th>年度</th>'+E.yearly.map(y=>'<th>'+y.year+(String(y.year)===E.end.slice(0,4)&&E.end.slice(5)<'12-26'?'（至 '+E.end.slice(5)+'）':'')+'</th>').join('')+'</tr>';
  const ret='<tr><th>年報酬</th>'+E.yearly.map(y=>'<td class="'+cls(y.ret)+'">'+pct(y.ret)+'</td>').join('')+'</tr>';
  const dd='<tr><th>年內回撤</th>'+E.yearly.map(y=>'<td class="down">'+Number(y.mdd).toFixed(1)+'%</td>').join('')+'</tr>';
  $("ext-years").innerHTML=head+ret+dd;
  if(typeof echarts==='undefined')return;
  const chart=echarts.init($("ext-chart"));
  chart.setOption({grid:{left:58,right:16,top:18,bottom:34},tooltip:{trigger:'axis',valueFormatter:v=>M(v)},
    xAxis:{type:'time',axisLabel:{color:'#b9c7dd'}},
    yAxis:{type:'log',axisLabel:{color:'#b9c7dd',formatter:v=>v>=1e6?(v/1e6)+'M':(v>=1e3?(v/1e3)+'K':v)},splitLine:{lineStyle:{color:'rgba(160,190,240,.14)'}}},
    series:[{type:'line',showSymbol:false,data:E.nav,lineStyle:{width:2,color:'#8cc4ff'},
      markArea:{silent:true,itemStyle:{color:'rgba(255,255,255,.05)'},data:[[{xAxis:E.start},{xAxis:'2014-12-31'}]]}}]});
  addEventListener('resize',()=>chart.resize());
}catch(error){console.error('延伸回測區塊顯示失敗',error);}})();
ORDER_PLANNER_UI=initOrderPlanner({data:DATA,money:M,getCapital:()=>WEEKLY_CAPITAL_UI?.getCapital()||USER_CAPITAL,onHoldings:()=>WEEKLY_CAPITAL_UI?.recalculate(),getTargets:()=>{const targets=WEEKLY_CAPITAL_UI?.getTargets();if(!targets)throw Error('請先完成上方兩週總資金計算，再核對實際持股。');return targets;}});
WEEKLY_CAPITAL_UI=initWeeklyCapital({data:DATA,money:M,isReady:()=>weeklyCapitalReady(DATA,taipeiDate(),publicWeeklyStatus),onChange:()=>{if(ORDER_PLANNER_UI)ORDER_PLANNER_UI.render();},getActual:useSaved=>ORDER_PLANNER_UI?.getActual(useSaved)||null});
const deliveryCheck=DATA.share_delivery_check||{};
$("delivery-check-note").textContent=deliveryCheck.status==='PASS'?'':'配股公告尚未核對完成，未確認的配股先不能賣。';
</script>
<script>__DASHBOARD_UI_JS__</script>
<dialog id="month-detail-dialog" class="month-dialog" aria-labelledby="month-detail-title"><div class="month-dialog-head"><div><div class="month-eyebrow">每月盈虧 · 個股貢獻</div><h2 id="month-detail-title"></h2><p id="month-detail-period"></p></div><button type="button" id="month-detail-close" aria-label="關閉月份明細">×</button></div><div class="month-stock-pair"><article class="month-stock winner"><div class="month-stock-label">最賺錢</div><div class="month-stock-code" id="month-winner-code"></div><h3 id="month-winner-name"></h3><div class="month-stock-points" id="month-winner-points"></div><p id="month-winner-contribution"></p></article><article class="month-stock loser"><div class="month-stock-label">最虧錢</div><div class="month-stock-code" id="month-loser-code"></div><h3 id="month-loser-name"></h3><div class="month-stock-points" id="month-loser-points"></div><p id="month-loser-contribution"></p></article></div></dialog>
<script>__MONTHLY_DETAILS_JS__</script></body>
</html>
"""

HTML = HTML.replace("V5.0.0", RELEASE_VERSION)
HTML = HTML.replace("__STRATEGY_VERSION__", STRATEGY_VERSION)
HTML = HTML.replace("__DATA_JSON__", DATA_JSON)
for _name,_placeholder in [('performance_ui.js','__PERFORMANCE_UI_JS__'),('weekly_status.js','__WEEKLY_STATUS_JS__'),('dashboard_ui.css','__DASHBOARD_CSS__'),('dashboard_ui.js','__DASHBOARD_UI_JS__'),('monthly_details.js','__MONTHLY_DETAILS_JS__'),('weekly_capital.js','__WEEKLY_CAPITAL_JS__'),('weekly_capital_ui.js','__WEEKLY_CAPITAL_UI_JS__'),('order_planner.js','__ORDER_PLANNER_JS__'),('order_planner_ui.js','__ORDER_PLANNER_UI_JS__'),('intro_ui.js','__INTRO_UI_JS__')]:
    with open(os.path.join(HERE,_name),encoding='utf-8') as _source:
        HTML=HTML.replace(_placeholder,_source.read())

# 統一僅輸出 index.html（GitHub Pages 唯一入口）；RSI選股器.html 為舊名冗餘檔，不再生成
for _name in ("index.html",):
    _tmp = _name + ".tmp"
    try:
        with open(_tmp, "w", encoding="utf-8") as f:
            f.write(HTML)
        os.replace(_tmp, _name)  # 原子替換：中斷時仍保留上一份完整網頁
    except Exception:
        if os.path.exists(_tmp):
            os.remove(_tmp)
        raise
    print(f"[OK] 已生成 {_name}（{len(HTML):,} bytes | rebal {DATA.get('rebal_date')} | px {DATA.get('px_date')} | counts {DATA.get('counts')}）")
print("完成。")
