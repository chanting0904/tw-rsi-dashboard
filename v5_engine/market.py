"""Load saved official market data and compute V5 indicators once."""
import json
import os
from pathlib import Path
import pandas as pd
import numpy as np
from live_plan import prepare_prices, completed_week_days, unscheduled_closures
from publish_gate import load_holidays
from .context import MarketContext


def backfill_reduction_reasons(reasons, path):
    """Fill reasons the historical snapshot lacks; never overwrite a recorded reason."""
    if not path.exists():
        return reasons
    rows = json.loads(path.read_text(encoding='utf-8'))['rows']
    reasons = reasons.copy()
    for row in rows:
        day, code = pd.Timestamp(row['day']), str(row['code'])
        if code not in reasons.columns:
            reasons[code] = pd.Series(index=reasons.index, dtype=object)
        if day not in reasons.index:
            reasons.loc[day] = None
        if pd.isna(reasons.at[day, code]) or str(reasons.at[day, code]) == '':
            reasons.at[day, code] = row['reason']
    return reasons.sort_index()


def on_sessions(frame, sessions):
    """把依公告日記錄的財報對到交易日。週六或休市日寫入的更正，下一個交易日起生效；
    直接 reindex 到交易日會把那些日期整列丟掉，之後永遠沿用舊值。"""
    return frame.reindex(frame.index.union(sessions)).ffill().reindex(sessions)


def exit_average(close, days=60):
    """（最後收盤, 均線）；停牌或無成交日沿用最後收盤，否則缺一天報價就會空白 days 天、出場規則失效。"""
    last_close = close.ffill()
    return last_close, last_close.rolling(days).mean()


def load_market(config, root, *, live_rebalance=None, data_root=None, token=None):
    from .market_store import MarketStore
    data = MarketStore(data_root or root)
    LIVE_DAY = SIGNAL_DAY = None
    close = data.get("price:收盤價").apply(pd.to_numeric, errors="coerce")
    open_ = data.get("price:開盤價").apply(pd.to_numeric, errors="coerce")
    high = data.get("price:最高價").apply(pd.to_numeric, errors="coerce")
    low = data.get("price:最低價").apply(pd.to_numeric, errors="coerce")
    roe_raw = data.get("fundamental_features:ROE稅後")
    roe_f = roe_raw.apply(pd.to_numeric, errors="coerce")
    tv = data.get("price:成交金額").apply(pd.to_numeric, errors="coerce")
    if live_rebalance:
        close, open_, high, low, tv, LIVE_DAY, SIGNAL_DAY = prepare_prices(
            close, open_, high, low, tv, live_rebalance, load_holidays())

    def common(c):
        s = str(c)
        return len(s) == 4 and s.isdigit() and not s.startswith("0")
    keep = [c for c in close.columns if common(c)]

    # ===== 排除創新板（-創、-KY創）；已轉板者只排除轉板日之前 =====
    from .innovation_board import innovation_codes, still_innovation, unregistered_transfers
    excl_innov = set()
    try:
        _info = data.get("company_basic_info")
        if _info is not None and "公司簡稱" in _info.columns:
            excl_innov = innovation_codes(_info)
    except Exception as error:
        raise ValueError(f'公司基本資料讀取失敗，無法排除創新板：{error}') from error
    if _info is None or "公司簡稱" not in _info.columns:
        raise ValueError('公司基本資料缺少「公司簡稱」欄位，無法排除創新板')
    keep = [c for c in keep if c not in excl_innov]
    print(f"[V5] 排除創新板 {len(excl_innov)} 檔，選股池 {len(keep)} 檔")

    close = close[keep]; open_ = open_[[c for c in keep if c in open_.columns]]
    high = high[[c for c in keep if c in high.columns]]; low = low[[c for c in keep if c in low.columns]]
    roe_f = roe_f[[c for c in keep if c in roe_f.columns]]; tv = tv[[c for c in keep if c in tv.columns]]

    # ===== ROE 公告 deadline 對齊（無前視）=====
    roe_dl = roe_raw.deadline()
    roe_dl = roe_dl[[c for c in keep if c in roe_dl.columns]]
    roe_daily = on_sessions(roe_dl, close.index).shift(1)
    roe_ok = roe_daily > 0    # 沒有 ROE 資料（多為 DR 或已下市股）視為不合格

    # ===== 歷史股本（季頻財報 deadline 對齊）=====
    cap_q = data.get("financial_statement:股本").apply(pd.to_numeric, errors="coerce")
    cap_q = cap_q[[c for c in keep if c in cap_q.columns]]
    cap_dl = cap_q.deadline()
    cap_daily = on_sessions(cap_dl, close.index).shift(1)
    cap_ok = cap_daily >= config.cap_threshold    # 沒有股本資料視為不合格
    print(f"[V5] 歷史股本序列就緒：{cap_daily.shape[1]} 檔 x {len(cap_daily)} 交易日 | 門檻 {config.cap_threshold/1e5:.0f} 億")

    # Total-return signals prevent ex-dividend/split gaps from becoming exits.
    raw_close, raw_open, raw_high, raw_low = close, open_, high, low
    adjusted = data.get('etl:adj_close').reindex(index=close.index, columns=close.columns)
    if LIVE_DAY is not None:
        adjusted.loc[LIVE_DAY] = adjusted.loc[SIGNAL_DAY]
    factor = adjusted / close
    if (adjusted.isna() & close.notna()).any().any():
        raise ValueError('還原價格缺漏，不能混合未還原資料發布')
    close, open_, high, low = adjusted, open_*factor, high*factor, low*factor

    # ===== ATR20（Wilder，np.maximum 三元素）=====
    prev_close = close.shift(1)
    tr = np.maximum((high - low).abs(),
                    np.maximum((high - prev_close).abs(), (low - prev_close).abs()))
    atr20 = tr.ewm(alpha=1/20, min_periods=20, adjust=False).mean()
    atr20 = atr20[close.columns]

    def rsi(c, n):
        d = c.diff()
        g = d.clip(lower=0); l = (-d).clip(lower=0)
        ag = g.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
        al = l.ewm(alpha=1/n, min_periods=n, adjust=False).mean()
        return 100 - 100/(1 + ag/al)

    r20, r60, r120 = rsi(close, 20), rsi(close, 60), rsi(close, 120)
    r20s = r20.shift(1)
    last_close, ma60 = exit_average(close)
    tv20 = tv.rolling(20).mean()
    liq = tv20.gt(tv20.quantile(0.40, axis=1), axis=0)

    long_up = (r120 > 55).shift(1)
    mid_ok  = (r60 < 75).shift(1)
    rally   = (r20.pct_change(3, fill_method=None) > 0.02).shift(1)
    stuck   = ((r20 > 75).rolling(3).sum() == 3).shift(1)
    buyA = long_up & mid_ok & rally & stuck & roe_ok & liq.shift(1).fillna(True) & ~still_innovation(close.index, close.columns)
    sellA = (last_close.shift(1) < ma60.shift(1)) | buyA.shift(80).fillna(False)
    targetA = buyA.hold_until(sellA)

    # Retain inert context fields for cached data compatibility only.
    targetB, sw_tsm = None, {}

    days_all = close.index
    weeks = close.resample("W-FRI").last().index
    weeks = weeks[weeks >= pd.Timestamp(config.start_date)]
    holidays = load_holidays()
    closure_moves = {}
    days = completed_week_days(days_all, weeks, holidays, unscheduled_closures(days_all, holidays), closure_moves)

    name_map = {}
    try:
        info = data.get('company_basic_info')
        if info is not None and '公司簡稱' in info.columns:
            name_map = info.set_index('stock_id')['公司簡稱'].to_dict() if 'stock_id' in info.columns else info['公司簡稱'].to_dict()
    except Exception as error:
        raise ValueError(f'公司基本資料讀取失敗，無法對應股票名稱：{error}') from error
    from .corporate_actions import build_events
    announcements = data.get('dividend_announcement')
    tse_type = data.get('dividend_tse:權息')
    tse_before = data.get('dividend_tse:除權息前收盤價')
    tse_reference = data.get('dividend_tse:除權息參考價')
    cash_fallback = (tse_before-tse_reference).where(tse_type.eq('息'))
    otc_cash = data.get('dividend_otc:現金股利')
    cash_fallback = cash_fallback.combine_first(otc_cash)
    stock_grants = data.get('dividend_otc:每千股無償配股')
    splits = None  # The V5 universe excludes ETFs; ordinary splits use official references.
    reductions = []
    for exchange, before_name, reference_name in [('tse','停止買賣前收盤價格','恢復買賣參考價'),('otc','最後交易之收盤價格','減資恢復買賣開始日參考價格')]:
        prefix='capital_reduction_'+exchange+':'
        reasons = data.get(prefix+'減資原因')
        if exchange == 'otc':
            reasons = backfill_reduction_reasons(reasons, Path(root) / 'capital_reduction_reasons_otc.json')
        reductions.append((reasons,data.get(prefix+before_name),data.get(prefix+reference_name)))
    events = build_events(announcements, raw_close, adjusted, cash_fallback, stock_grants, splits, reductions, as_of=SIGNAL_DAY,
                          official_rights=(tse_type, tse_before, tse_reference))
    context = MarketContext(config, raw_close, raw_open, raw_high, raw_low, targetA, targetB, r20s, tv20,
                         ma60, cap_ok, sw_tsm, days, days_all, weeks, LIVE_DAY, SIGNAL_DAY, name_map)
    context.closure_moves = closure_moves
    context.tv20_previous = tv20.shift(1)
    # r20s already ends at the previous actual session. Ranking alone uses
    # its trailing EWM (V6); entry/exit eligibility remains unchanged.
    from .config import rank_scores
    context.a_rank_scores = rank_scores(r20s, config)
    if config.revenue_weight_periods:
        from .revenue_weight import load as load_revenue
        context.revenue_acceleration = load_revenue(Path(data_root or root) / 'local_db' / 'monthly_revenue.sqlite3', close.index, close.columns,
                                                    config.revenue_weight_periods, live_signal_day=SIGNAL_DAY, moves=closure_moves, holidays=holidays)
    context.adjusted_close = adjusted
    context.corporate_events = events
    delivery_path = Path(root)/'v5_engine/share_delivery_events.json'
    context.share_delivery_events = json.loads(delivery_path.read_text(encoding='utf-8')).get('events',[]) if delivery_path.exists() else []
    from .corporate_actions import delivery_registry
    delivery_registry(context.share_delivery_events)
    from .share_delivery import merge_registered, resolve_deliveries
    saved_path=Path(root)/'output/share_delivery_events.json'
    saved=json.loads(saved_path.read_text(encoding='utf-8')).get('events',[]) if saved_path.exists() else []
    registered=merge_registered(context.share_delivery_events,saved)
    context.share_delivery_events,context.share_delivery_status=resolve_deliveries(
        events,registered,SIGNAL_DAY or raw_close.index[-1],start=config.start_date,
        cache_dir=Path(data_root or root)/'finlab_db/share_delivery_cache')
    from .security_status import refresh_security_status
    # Loading data (including report-only runs) must not replace the status
    # snapshot bound to an already published signal. Publication stages it.
    context.security_status = refresh_security_status(None,
        LIVE_DAY or raw_close.index[-1], SIGNAL_DAY or raw_close.index[-1])
    moved = unregistered_transfers(excl_innov, (context.security_status or {}).get('listed', {}))
    if moved:
        print('[V5] 提醒：已離開創新板但未登錄轉板日，仍排除：' + ','.join(moved))
    data.close()
    return context
