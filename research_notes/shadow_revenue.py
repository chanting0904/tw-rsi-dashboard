# -*- coding: utf-8 -*-
"""月營收 K 組合／衰減＋營收 影子紀錄（研究用，不影響正式計畫）。

K 組合：近 3 月營收年增 >30% 資金係數 ×1.5、<0 ×0.5；衰減：targetA 連續成立 ≥45 交易日 ×0.1
（參數 2026-11-23 固定，2027-02 複審）。
V7（2026-11-28 加入）：衰減＋K＋ADX 弱趨勢出場（前日 ADX14<25 且前日收盤<MA20 併入出場條件）。
V7＋股利 D（2026-11-30 加入，參數 2026-11-29 固定）：股利成長 D＝近 250 交易日公告的現金＋股票股利合計
  較前 250 日增加（或由 0 開始配）×1.5、減少（或停發）×0.5，需有 ≥500 交易日公告歷史；D 在進場時鎖定，
  每週與當期 K 相乘後截在 0.5～1.5，再乘衰減係數。
SRc＋衰減（2026-12-13 加入，2027-02 複審主案，參數 2026-12-12 固定）：候選（want_rank）內依月營收年增連續月數
  STREAK（截 ±24）與 RMA3_6＝log(近 3 月平均營收÷近 6 月平均) 各自百分位前 30% ×1.5、後 30% ×0.5，兩者相乘截 0.5～1.5，
  進場鎖定；再乘衰減。STREAK＋衰減為備案（只用 STREAK）。兩者都不含股利 D。2026-10-02～12-11 已用於研究選參，
  只當參考；真正樣本外自 2026-12-12 起。
只用營收加速（2026-12-21 加入，觀察用）：只用 RMA3_6 前 30% ×1.5、後 30% ×0.5（進場鎖定），不含 STREAK 與衰減。
  看過 2009～2026 全時期結果後才挑出，屬事後挑選，真正樣本外自 2026-12-21 起。
RMA×COMP5（2026-12-21 加入，觀察用，2/2 複審參考）：候選內 RMA3_6 與 COMP5 各自前 30% ×1.5、後 30% ×0.5，相乘截 0.5～1.5，
  進場鎖定，無衰減。COMP5＝C90、PREIPO 長、L375−、F500−、SKEW60− 各自每日全市場百分位的平均（至少 3 個有值），shift(1)。
  成分 12-21 才選出，真正樣本外自 2026-12-21 起。
ADX 弱勢出場（2026-12-24 加入，觀察用，非切換候選）：V6 與只用營收加速各自只加「前日 ADX14<25 且前日收盤<MA20」出場。
  參數 2026-11-22 固定；12-24 全時期初驗通過，但嚴格複驗過 4/5（樣本外 2009～2014 信心 81%，未達 95%），
  用來累積新資料，本組真正樣本外自 2026-12-24 起。
分五天調倉（2026-12-24 加入，觀察用）：資金等分五份，分別在週一～週五調倉，各份獨立、不互相再平衡；V6 與只用營收加速各一組。
  沒有可調參數。各區間報酬以該區間起點等分五份計，2015 起年化與回撤以 2015 起點等分計；由五個單日淨值合成，
  未重算小額資金的整股取整與最低手續費。真正樣本外自 2026-12-24 起。
每週排程執行一次：
  1. 本週已發布計畫：逐檔記下營收年增、訊號天數、K 與衰減係數，及套用後的近似權重
  2. 同一套引擎跑 V6 原版、V6+K、V6+衰減+K、V7、V7+D（週五調倉）：實盤起點 2026-10-02 與參數固定日 2026-11-23
     之後的報酬，以及各版本最新的模型持股
  結果寫入 shadow_revenue.md（最新）與 shadow_revenue.jsonl（歷週）。
營收只用 local_db/monthly_revenue.sqlite3 中 available 日之前的資料。
"""
import inspect
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
LOG = HERE / "shadow_revenue.jsonl"
REPORT = HERE / "shadow_revenue.md"
DB = ROOT / "local_db" / "monthly_revenue.sqlite3"
LIVE_START, FIXED, SR_FIXED, RMA_FIXED, ADX_FIXED = "2026-10-02", "2026-11-23", "2026-12-12", "2026-12-21", "2026-12-24"
# 扣掉「看過歷史才挑中」之後的規劃值（研究紀錄 N164、N165）；表格裡的 2015 起年化不是預期。
EXPECT = ("⚠ 表中「2015 起年化」都含事後挑選，不是預期。規劃時：只用營收加速每年約比 V6 多 1.5 點、0 也可能；"
          "ADX 出場約 0；完整候選不預期比只用營收加速好。就算營收加速每年真的多 1.5 點，到 2027-02-02 仍輸 V6 的機率約 42%，"
          "所以複審的輸贏不能證明有沒有用。")
CAND_FIXED = "2026-12-26"   # 完整候選（只用營收加速＋ADX 出場＋分五天）登記日
HI, HI_X, LO, LO_X = 0.3, 1.5, 0.0, 0.5
AGE_S, AGE_M = 45, 0.1
ADX_N, ADX_TH, ADX_MA = 14, 25, 20
DG_N, DG_HIST, DG_UP, DG_DN, KD_CLIP = 250, 500, 1.5, 0.5, (0.5, 1.5)
SR_TOP, SR_BOT, SR_HI, SR_LO, SR_CAP = 0.7, 0.3, 1.5, 0.5, 24


def load_adx_market(M, config):
    """以 ADX 弱趨勢出場重建 targetA；找不到錨點就直接失敗。"""
    src = inspect.getsource(M.load_market)
    b = 'sellA = (last_close.shift(1) < ma60.shift(1)) | buyA.shift(80).fillna(False)'
    if src.count(b) != 1:
        raise SystemExit("引擎出場條件程式已變更，影子紀錄需更新：" + b)
    src = src.replace(b, b + f"""
    _up = high.diff(); _dn = -low.diff(); _tol = close * 1e-9   # 相等時不受還原價小數誤差影響（N97，2026-12-26）
    _pdm = _up.where((_up - _dn > _tol) & (_up > _tol), 0.0); _mdm = _dn.where((_dn - _up > _tol) & (_dn > _tol), 0.0)
    _w = lambda x: x.ewm(alpha=1/{ADX_N}, min_periods={ADX_N}, adjust=False).mean()
    _atr = _w(tr); _pdi = 100*_w(_pdm)/_atr; _mdi = 100*_w(_mdm)/_atr
    _adx = _w(100*(_pdi-_mdi).abs()/(_pdi+_mdi))
    _weak = ((_adx.shift(1) < {ADX_TH}) & ((last_close.rolling({ADX_MA}).mean() - last_close).shift(1) > _tol.shift(1))).fillna(False)
    globals()['_ADX_WEAK'] = _weak
    sellA = sellA | _weak""")
    ns = dict(M.__dict__)
    exec(src, ns)
    ctx = ns["load_market"](config, ".")
    return ctx, ns["_ADX_WEAK"]


def yoy3_daily(index, columns):
    con = sqlite3.connect(DB)
    d = pd.read_sql("SELECT ym, code, revenue, available FROM revenue", con)
    con.close()
    d["ym"] = pd.PeriodIndex(d.ym, freq="M")
    rev = d.pivot(index="ym", columns="code", values="revenue").astype(float)
    full = pd.period_range(rev.index.min(), rev.index.max(), freq="M")
    rev = rev.reindex(full)
    av = d.pivot(index="ym", columns="code", values="available").reindex(full)
    m = rev.rolling(3).sum() / rev.shift(12).rolling(3).sum() - 1
    m = m.where(rev.rolling(3).count() == 3).replace([np.inf, -np.inf], np.nan)
    s = m.stack().rename("v").reset_index()
    s.columns = ["ym", "code", "v"]
    a = av.stack().rename("a").reset_index()
    a.columns = ["ym", "code", "a"]
    s = s.merge(a, on=["ym", "code"])
    s["a"] = pd.to_datetime(s["a"])
    s = s.sort_values(["a", "ym"]).drop_duplicates(["a", "code"], keep="last")
    w = s.pivot(index="a", columns="code", values="v")
    out = w.reindex(w.index.union(index)).ffill().reindex(index).reindex(columns=columns)
    return out.shift(1)   # available 當天收盤後才能用


def dividend_growth_daily(index, columns):
    """股利成長 D 倍數（公告日對齊到當日或之後首個交易日，再 shift(1)；與 11-29 研究定義相同）。"""
    from v5_engine.market_store import MarketStore
    a = pd.DataFrame(MarketStore(".").get("dividend_announcement"))
    num = lambda c: pd.to_numeric(a[c], errors="coerce").fillna(0) if c in a else 0
    a["amt"] = (num("盈餘分配之股東現金股利(元/股)") + num("法定盈餘公積、資本公積發放之現金(元/股)")
                + num("盈餘轉增資配股(元/股)") + num("法定盈餘公積、資本公積轉增資配股(元/股)"))
    a["day"] = pd.to_datetime(a["公告日期"], errors="coerce")
    a = a.dropna(subset=["day"])
    p = index.searchsorted(a["day"].values)
    a = a[p < len(index)].assign(d=index[p[p < len(index)]])
    a = a[a["symbol"].isin(columns)]
    amt = a.pivot_table(index="d", columns="symbol", values="amt", aggfunc="sum").reindex(index=index, columns=columns).fillna(0)
    seen = a.pivot_table(index="d", columns="symbol", values="amt", aggfunc="count").reindex(index=index, columns=columns).fillna(0)
    ttm = amt.rolling(DG_N, min_periods=1).sum()
    prev = ttm.shift(DG_N)
    g = ttm / prev - 1
    up = (g > 0) | ((prev == 0) & (ttm > 0))
    dn = (g < 0) & (prev > 0)
    m = pd.DataFrame(np.select([up, dn], [DG_UP, DG_DN], 1.0), index=index, columns=columns)
    m = m.where(seen.cumsum().gt(0).cumsum() >= DG_HIST, 1.0)
    return m.shift(1).fillna(1.0)


def session_check(index, start, end=None):
    """起訖日之間少了整天行情就中止。休市表、已核對的颱風日、官方確認無交易的日子不算缺（N159）。"""
    from publish_gate import confirmed_closures
    calendar = json.loads((ROOT / "holidays.json").read_text(encoding="utf-8"))
    skip = {d for days in calendar.values() for d in days} | confirmed_closures()
    have = {d.date().isoformat() for d in pd.DatetimeIndex(index)}
    want = [d.date().isoformat() for d in pd.bdate_range(start, end or pd.DatetimeIndex(index)[-1])]
    lost = [d for d in want if d not in skip and d not in have]
    if lost:
        raise SystemExit("缺少整天行情：" + "、".join(lost) + "（先更新程式庫與 local_db；若是臨時休市，data_status.json 的 no_quote_days 應該有這天）")


def delivery_note(status):
    """配股上市日的官方查詢失敗時，查不到的配股會一直鎖住，各版本報酬可能有小誤差，要在報告註明。"""
    bad = [f"{s['market']} {s['year']}" for s in (status or {}).get("sources", []) if not s.get("ok")]
    return ["", "⚠ 官方配股上市日查詢失敗（" + "、".join(bad) + "），部分配股可能沒算入，請重跑一次再比較。"] if bad else []


def revenue_status(day):
    """營收庫到 day 為止該有的月份不完整就中止（保留舊報告並告警），避免用舊營收卻看起來是新的。"""
    import monthly_revenue
    day = pd.Timestamp(day).date()
    con = sqlite3.connect(DB)
    try:
        monthly_revenue.check(con, day)
        ym, n = con.execute("SELECT ym, COUNT(*) FROM revenue WHERE available <= ? GROUP BY ym ORDER BY ym DESC LIMIT 1", (day.isoformat(),)).fetchone()
        last = con.execute("SELECT MAX(available) FROM revenue WHERE available <= ?", (day.isoformat(),)).fetchone()[0]
    finally:
        con.close()
    return dict(month=ym, rows=n, available=last)


def revenue_factors_daily(index, columns):
    """STREAK（單月營收年增連續月數，截 ±24）與 RMA3_6；available 對齊到當日或之後首個交易日，
    最多沿用 70 個交易日，再 shift(1)（與 12-12 研究定義相同）。"""
    con = sqlite3.connect(DB)
    d = pd.read_sql("SELECT ym, code, revenue, available FROM revenue", con)
    con.close()
    d["ym"] = pd.PeriodIndex(d.ym, freq="M")
    rev = d.pivot(index="ym", columns="code", values="revenue").astype(float)
    full = pd.period_range(rev.index.min(), rev.index.max(), freq="M")
    rev = rev.reindex(full)
    av = d.pivot(index="ym", columns="code", values="available").reindex(full)

    def daily(m):
        s = m.replace([np.inf, -np.inf], np.nan).stack().rename("v").reset_index()
        s.columns = ["ym", "code", "v"]
        a = av.stack().rename("a").reset_index()
        a.columns = ["ym", "code", "a"]
        s = s.merge(a, on=["ym", "code"])
        s["a"] = pd.to_datetime(s["a"])
        p = index.searchsorted(s["a"].values)
        s = s[p < len(index)].assign(a=index[p[p < len(index)]])
        s = s.sort_values(["a", "ym"]).drop_duplicates(["a", "code"], keep="last")
        return s.pivot(index="a", columns="code", values="v").reindex(index).ffill(limit=70).reindex(columns=columns).shift(1)

    Y = (rev / rev.shift(12) - 1).values
    st = np.full(Y.shape, np.nan)
    prev = np.zeros(Y.shape[1])
    for i in range(len(full)):
        yy = Y[i]
        cur = np.where(yy > 0, np.where(prev > 0, prev + 1, 1), np.where(yy < 0, np.where(prev < 0, prev - 1, -1), 0))
        cur = np.where(np.isnan(yy), np.nan, cur)
        prev = np.nan_to_num(cur)
        st[i] = np.clip(cur, -SR_CAP, SR_CAP)
    streak = daily(pd.DataFrame(st, index=full, columns=rev.columns))
    rma = daily(np.log(rev.rolling(3).mean() / rev.rolling(6).mean()).where(rev.rolling(6).count() == 6))
    return streak, rma


def comp5_daily(ctx):
    """COMP5（與 12-21 研究定義相同）：C90、PREIPO 長、L375−、F500−、SKEW60− 各自全市場百分位平均，shift(1)。"""
    adj = ctx.adjusted_close if ctx.adjusted_close is not None else ctx.close
    idx, codes = adj.index, adj.columns
    f = adj / ctx.close
    ah, al = ctx.high.reindex(index=idx, columns=codes) * f, ctx.low.reindex(index=idx, columns=codes) * f
    up = (al > ah.shift(1)).astype(float).where(ah.shift(1).notna() & al.notna())
    dn = (ah < al.shift(1)).astype(float).where(al.shift(1).notna() & ah.notna())
    c90 = (up - dn).rolling(90, min_periods=72).sum()
    info = pd.read_feather("local_db/basic_info.feather").drop_duplicates("stock_id")
    info.index = info.stock_id.astype(str)
    td = lambda k: pd.to_datetime(info[k], errors="coerce")
    pre = ((td("上市日期").fillna(td("上櫃日期")) - td("成立日期")).dt.days / 365.25).reindex(codes)
    pre = pd.DataFrame(np.tile(pre.to_numpy(), (len(idx), 1)), index=idx, columns=codes)
    r = np.log(adj).diff()
    beat = r.gt(r.mean(axis=1), axis=0).astype(float).where(r.notna())
    l375 = -beat.rolling(375, min_periods=300).mean()
    f500 = -ctx.targetA.reindex(index=idx, columns=codes).fillna(False).astype(float).shift(20).rolling(500, min_periods=400).mean()
    skw = -r.rolling(60, min_periods=48).skew()
    parts = [x.astype(float).replace([np.inf, -np.inf], np.nan).rank(axis=1, pct=True) for x in (c90, pre, l375, f500, skw)]
    cnt = sum(x.notna().astype(int) for x in parts)
    return ((sum(x.fillna(0) for x in parts) / cnt).where(cnt >= 3)).shift(1)


def rank_mult(values):
    """候選內百分位：前 30% ×1.5、後 30% ×0.5，缺值 ×1。"""
    p = pd.Series(values, dtype=float).rank(pct=True)
    return p.apply(lambda x: 1.0 if pd.isna(x) else (SR_HI if x >= SR_TOP else (SR_LO if x <= SR_BOT else 1.0)))


def sr_locker(fS, fR=None):
    """回傳 _LM(c, wk, want_rank)：每週對候選算一次係數並快取，進場時鎖定。"""
    cache = {}

    def lm(c, wk, wr=None):
        if wr is None:
            return 1.0
        if wk not in cache:
            m = rank_mult({x: fS(x, wk) for x in wr})
            if fR is not None:
                m = (m * rank_mult({x: fR(x, wk) for x in wr})).clip(KD_CLIP[0], KD_CLIP[1])
            cache[wk] = m.to_dict()
        return float(cache[wk].get(c, 1.0))
    return lm


def lookup(df):
    cols = {c: i for i, c in enumerate(df.columns)}
    idx = {d: i for i, d in enumerate(df.index)}
    arr = df.values
    return lambda c, w: float(arr[idx[w], cols[c]]) if c in cols and w in idx else 1.0


def k_of(y):
    if y is None or pd.isna(y):
        return 1.0
    return HI_X if y > HI else (LO_X if y < LO else 1.0)


def patch_engine():
    """在資金係數乘上 _AM(code, 週, 進場鎖定倍數)；進場時另以 _LM(code, 週) 鎖定倍數存入持股 dm。
    找不到錨點就直接失敗，避免引擎改版後默默算錯。"""
    import v5_engine.execution as E
    import v5_engine.simulation as SIM
    import v5_engine.security_status as SS
    SS.refresh_security_status = lambda *a, **k: json.load(open("output/security_status.json", encoding="utf-8"))
    src = inspect.getsource(E.execute_week)
    held = ' * _AM(code2, wk, pos[code2].get("dm", 1.0))'
    new = ' * _AM(code2, wk, _LM(code2, wk, want_rank))'
    for a, add in (('ccoef[code2] = pos[code2]["wc"]', held), ('ccoef[code2] = coef_of(want_rank.get(code2, 8))', new),
                   ('ccoef2[code2] = pos[code2]["wc"]', held), ('ccoef2[code2] = coef_of(want_rank.get(code2, 8))', new)):
        if src.count(a) != 1:
            raise SystemExit("引擎資金係數程式已變更，影子紀錄需更新：" + a)
        src = src.replace(a, a + add)
    for a, b in (("cur.update(wc=coef_of(want_rank.get(c,8))", "cur.update(dm=_LM(c,wk,want_rank),wc=coef_of(want_rank.get(c,8))"),
                 ("'wc':coef_of(want_rank.get(c,8)),'rank'", "'dm':_LM(c,wk,want_rank),'wc':coef_of(want_rank.get(c,8)),'rank'")):
        if src.count(a) != 1:
            raise SystemExit("引擎進場係數程式已變更，影子紀錄需更新：" + a)
        src = src.replace(a, b)
    E._AM = lambda c, w, dm=1.0: 1.0
    E._LM = lambda c, w, wr=None: 1.0
    exec(src, E.__dict__)
    SIM.execute_week = E.execute_week
    return E, SIM


# 收盤後才開始計的起點（10/2 收盤成交、11-23 與 12-21 盤中或收盤後登記）以當天收盤為基準；
# 其餘登記日是週六或開盤前，以登記前最後一個收盤為基準，否則會漏算登記後第一個交易日（N151）。
CLOSE_BASED = {LIVE_START, FIXED, RMA_FIXED}


def base_day(index, start):
    """累計報酬的基準日。"""
    day = pd.Timestamp(start)
    if start in CLOSE_BASED:
        return index[index >= day][0] if (index >= day).any() else None
    return index[index < day][-1] if (index < day).any() else None


def segment(nav, start):
    day = base_day(nav.index, start)
    s = nav[nav.index >= day] if day is not None else nav.iloc[:0]
    return None if len(s) < 2 else float(s.iloc[-1] / s.iloc[0] - 1)


def moved_text(ctx, start):
    """週一～週四各份帳戶因休市改到別天的調倉日，直接由引擎的調倉日推出。"""
    out = []
    for w, name in zip(range(1, 5), "一二三四"):
        days = [d for d in ctx.pick_days(w) if d >= pd.Timestamp(start) - pd.Timedelta(days=6) and d.weekday() != w - 1]
        moved = [f"{d.month}/{d.day}" for d in days if d >= pd.Timestamp(start)]
        if moved:
            out.append(f"週{name}那份改在 {'、'.join(moved)}")
    return "；".join(out) or "沒有"


def split_five(navs):
    """五個調倉日等分資金、各自獨立；回傳與 segment 相容的淨值函式：start=None 為全期。"""
    f = pd.concat(navs, axis=1).ffill()

    def nav(start=None):
        day = None if start is None else base_day(f.index, start)
        x = f if start is None else f[f.index >= day] if day is not None else f.iloc[:0]
        x = x.dropna()
        return (x / x.iloc[0]).mean(axis=1) if len(x) else x.iloc[:, 0]
    return nav


def signal_age(target):
    """targetA 連續成立的交易日數（與研究定義相同）。"""
    t = target.astype(bool)
    c = t.cumsum()
    return c - c.where(~t).ffill().fillna(0)


def holdings_of(result):
    st = result["closing_state"]
    vals = {}
    for code, p in st["positions"].items():
        sh = p.get("shares", p.get("sh", p.get("qty", 0))) if isinstance(p, dict) else p
        vals[code] = float(sh) * st["valuation_prices"].get(code, 0.0)
    nav = float(st["nav"])
    return {c: v / nav for c, v in sorted(vals.items(), key=lambda kv: -kv[1]) if v > 0}


def adx_flag(weak, day, code):
    """調倉日還沒有行情時（計畫提前到前一週五晚上發布）回傳 None＝未知，不可當成「否」。"""
    if len(weak.index) and day > weak.index[-1]:
        return None
    return bool(weak.at[day, code]) if code in weak.columns and day in weak.index else False


def plan_rows(sig, y, age, dg, weak):
    """單一調倉計畫的逐檔近似權重。"""
    day = pd.Timestamp(sig["rebalance_date"])
    on = y.index[y.index <= day][-1]
    lo, hi = KD_CLIP
    acts = [a for a in sig["actions"] if a.get("strategy_target_weight")]
    total = sum(a["strategy_target_weight"] for a in acts)
    rows = []
    for a in acts:
        c = a["stock_code"]
        yy = y.at[on, c] if c in y.columns else np.nan
        g = int(age.at[on, c]) if c in age.columns else 0
        rows.append(dict(code=c, rank=a.get("rank"), weight=a["strategy_target_weight"],
                         yoy3=None if pd.isna(yy) else round(float(yy), 4), age=g, k=k_of(yy),
                         decay=AGE_M if g >= AGE_S else 1.0, adx_exit=adx_flag(weak, day, c),
                         dg=float(dg.at[on, c]) if c in dg.columns else 1.0))
    for key, f in (("shadow_weight", lambda r: r["k"]), ("shadow_weight_dk", lambda r: r["k"] * r["decay"]),
                   ("shadow_weight_dkd", lambda r: min(max(r["k"] * r["dg"], lo), hi) * r["decay"])):
        s = sum(r["weight"] * f(r) for r in rows)
        for r in rows:
            r[key] = round(r["weight"] * f(r) * total / s, 5) if s else r["weight"]
    for r in rows:
        r["weight"] = round(r["weight"], 5)
    return rows


def missing_weeks(old, plans, latest_day, build):
    """補上漏記的調倉週。下一份計畫提早發布時（如 2027-01-29 晚上發布 02-01），最新計畫已不是當週那份，
    逐檔權重改由 output/history 補記；當時未補到的各版本報酬不回填（報酬每次都整段重算）。"""
    if not old:
        return []
    have, first = {o["rebalance_date"] for o in old}, min(o["rebalance_date"] for o in old)
    return [dict(rebalance_date=p["rebalance_date"], strategy_version=p["strategy_version"], data_through=None,
                 holdings=build(p), model={})
            for p in plans if first < p["rebalance_date"] < latest_day and p["rebalance_date"] not in have]


def main():
    E, SIM = patch_engine()
    import v5_engine.market as M
    from v5_engine.config import StrategyConfig
    from version import RELEASE_VERSION
    ctx = M.load_market(StrategyConfig(), ".")
    session_check(ctx.close.index, LIVE_START)
    revenue = revenue_status(ctx.close.index[-1])
    ctx7, weak = load_adx_market(M, StrategyConfig())
    notes = delivery_note(ctx.share_delivery_status) or delivery_note(ctx7.share_delivery_status)
    y = yoy3_daily(ctx.close.index, ctx.close.columns)
    age = signal_age(ctx.targetA)
    age7 = signal_age(ctx7.targetA).reindex(index=y.index, columns=y.columns).fillna(0)
    kdf = pd.DataFrame(np.select([y > HI, y < LO], [HI_X, LO_X], 1.0), index=y.index, columns=y.columns)
    ddf = (age.reindex(index=kdf.index, columns=kdf.columns).fillna(0) >= AGE_S).astype(float) * (AGE_M - 1) + 1
    ddf7 = (age7 >= AGE_S).astype(float) * (AGE_M - 1) + 1
    dg = dividend_growth_daily(y.index, y.columns)
    kL, d7L, dgL = lookup(kdf), lookup(ddf7), lookup(dg)
    lo, hi = KD_CLIP
    v7d = (lambda c, w, dm: min(max(kL(c, w) * dm, lo), hi) * d7L(c, w), lambda c, w, wr=None: dgL(c, w))
    streak, rma = revenue_factors_daily(y.index, y.columns)
    dL = lookup(ddf)
    fS = lambda c, w: float(streak.at[w, c]) if c in streak.columns and w in streak.index else np.nan
    fR = lambda c, w: float(rma.at[w, c]) if c in rma.columns and w in rma.index else np.nan
    comp = comp5_daily(ctx)
    fC = lambda c, w: float(comp.at[w, c]) if c in comp.columns and w in comp.index else np.nan
    am_decay = lambda c, w, dm=1.0: dm * dL(c, w)
    variants = {"V6 原版": (ctx, None), "V6 + 營收 K": (ctx, kdf), "V6 + 衰減 + 營收 K": (ctx, kdf * ddf),
                "舊V7原型（衰減＋K＋ADX）": (ctx7, kdf * ddf7), "舊V7原型＋股利 D": (ctx7, v7d),
                "V7 64（SRc＋衰減 S45，複審主案）": (ctx, ("SR", fS, fR)), "STREAK＋衰減（備案）": (ctx, ("SR", fS, None)),
                "只用營收加速（RMA，觀察）": (ctx, ("SRN", fR, None)),
                "RMA×COMP5（觀察）": (ctx, ("SRN", fC, fR)),
                "V6＋ADX 出場（觀察）": (ctx7, None),
                "只用營收加速＋ADX 出場（觀察）": (ctx7, ("SRN", fR, None))}

    split = {"V6 原版": "V6 分五天調倉（觀察）", "只用營收加速（RMA，觀察）": "只用營收加速 分五天調倉（觀察）",
             "V7 64（SRc＋衰減 S45，複審主案）": "V7 64 五日平均（複審用）",
             "只用營收加速＋ADX 出場（觀察）": "完整候選：營收加速＋ADX 出場＋分五天（觀察）"}

    # 1. 本週已發布計畫，逐檔套用係數的近似權重
    sig = json.load(open("output/latest_signals.json", encoding="utf-8"))
    build = lambda plan: plan_rows(plan, y, age, dg, weak)
    rows = build(sig)

    # 2. 同引擎回測三個版本（週五調倉），取實盤區間報酬與最新模型持股
    def use(df):
        """設定係數。每次回測前都要重設：營收倍數依日期快取，五份帳戶在長假同日調倉時候選不同，不可共用。"""
        E._LM = lambda c, w, wr=None: 1.0
        if df is None:
            E._AM = lambda c, w, dm=1.0: 1.0
        elif isinstance(df, tuple) and df[0] == "SR":
            E._AM, E._LM = am_decay, sr_locker(df[1], df[2])
        elif isinstance(df, tuple) and df[0] == "SRN":
            E._AM, E._LM = (lambda c, w, dm=1.0: dm), sr_locker(df[1], df[2])
        elif isinstance(df, tuple):
            E._AM, E._LM = df
        else:
            f = lookup(df)
            E._AM = lambda c, w, dm=1.0, f=f: f(c, w)

    res, later = {}, {}
    for name, (vctx, df) in variants.items():
        use(df)
        r = SIM.run_reference(vctx, 5, "close", record=False)
        nav = r["nav"].set_index("date")["nav"] if "date" in r["nav"].columns else r["nav"]["nav"]
        res[name] = dict(live=segment(nav, LIVE_START), fixed=segment(nav, FIXED), sr=segment(nav, SR_FIXED), rma=segment(nav, RMA_FIXED), adx=segment(nav, ADX_FIXED), cand=segment(nav, CAND_FIXED), cagr=r["cagr"], mdd=r["mdd"],
                         last=str(pd.Timestamp(nav.index[-1]).date()), holdings=holdings_of(r))
        if name in split:
            runs = []
            for w in range(1, 5):
                use(df)
                runs.append(SIM.run_reference(vctx, w, "close", record=False))
            runs.append(r)
            five = split_five([x["nav"].set_index("date")["nav"] if "date" in x["nav"].columns else x["nav"]["nav"] for x in runs])
            full, held = five(), [holdings_of(x) for x in runs]
            seg = {k: segment(five(d), d) for k, d in (("live", LIVE_START), ("fixed", FIXED), ("sr", SR_FIXED), ("rma", RMA_FIXED), ("adx", ADX_FIXED), ("cand", CAND_FIXED))}
            hold = {c: sum(h.get(c, 0) for h in held) / 5 for h in held for c in h}
            later[split[name]] = dict(seg, cagr=float(full.iloc[-1] ** (365.25 / (full.index[-1] - full.index[0]).days) - 1),
                                      mdd=float((full / full.cummax() - 1).min()), last=str(pd.Timestamp(full.index[-1]).date()),
                                      holdings=dict(sorted(hold.items(), key=lambda kv: -kv[1])))
    res.update(later)
    E._AM = lambda c, w, dm=1.0: 1.0
    E._LM = lambda c, w, wr=None: 1.0

    snap = dict(rebalance_date=sig["rebalance_date"], strategy_version=sig["strategy_version"], release_version=RELEASE_VERSION, base_rule=2,
                data_through=res["V6 原版"]["last"], revenue=revenue, holdings=rows,
                model={n: dict(live=v["live"], fixed=v["fixed"], sr=v["sr"], rma=v["rma"], adx=v["adx"], cand=v["cand"],
                               holdings={c: round(w, 5) for c, w in v["holdings"].items()}) for n, v in res.items()})
    old = [json.loads(l) for l in LOG.read_text(encoding="utf-8").splitlines()] if LOG.exists() else []
    plans = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path("output/history").glob("*.json"))]
    old += missing_weeks(old, plans, snap["rebalance_date"], build)
    old = [o for o in old if o["rebalance_date"] != snap["rebalance_date"]] + [snap]
    LOG.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in sorted(old, key=lambda o: o["rebalance_date"])),
                   encoding="utf-8")

    day0 = lambda start: f"{base_day(ctx.close.index, start):%m-%d}"
    pct = lambda v: "—" if v is None else f"{v * 100:+.2f}%"
    lines = ["# 月營收／衰減＋營收 影子紀錄", "",
             "研究用，不影響正式計畫。參數 2026-11-23 固定，2027-02 複審：",
             f"- 營收 K：近 3 月營收年增 >30% 資金係數 ×{HI_X}、<0 ×{LO_X}",
             f"- 衰減：targetA 連續成立 ≥{AGE_S} 交易日係數 ×{AGE_M}",
             f"- 舊V7原型：衰減＋K＋ADX 弱趨勢出場（前日 ADX{ADX_N}<{ADX_TH} 且收盤<MA{ADX_MA}，2026-11-28 加入）",
             f"- 舊V7原型＋股利 D：近 {DG_N} 交易日公告股利合計較前期增 ×{DG_UP}、減 ×{DG_DN}（進場鎖定），"
             f"與 K 相乘後截在 {KD_CLIP[0]}～{KD_CLIP[1]}，再乘衰減（2026-11-30 加入，參數 2026-11-29 固定，真正樣本外自 2026-11-29 起）",
             f"- V7 64（原稱 V7 67，V6.0.24 漲跌停修正後重算）＝SRc＋衰減 S45（2027-02 複審主案；名稱後的數字＝命名當時（V6.0.24）2015～2026-10-02 週五 run_reference 年化 64.25%，之後補回下市股等修正，現值見下表）：候選內月營收連續成長月數 STREAK 與 RMA3_6 各自前 30% ×{SR_HI}、後 30% ×{SR_LO}，"
             f"相乘截在 {KD_CLIP[0]}～{KD_CLIP[1]}（進場鎖定），再乘衰減，不含股利 D；STREAK＋衰減為備案（2026-12-13 加入，"
             f"參數 {SR_FIXED} 固定）。{LIVE_START}～{SR_FIXED} 已用於研究選參，只當參考，真正樣本外自 {SR_FIXED} 起",
             f"- 只用營收加速（觀察）：只用 RMA3_6 前 30% ×{SR_HI}、後 30% ×{SR_LO}（進場鎖定），不含 STREAK 與衰減；"
             f"看過 2009～2026 結果後才挑出（事後挑選），真正樣本外自 {RMA_FIXED} 起",
             f"- RMA×COMP5（觀察，2/2 複審參考）：RMA3_6 與 COMP5（C90、PREIPO 長、L375−、F500−、SKEW60− 全市場百分位平均）"
             f"各自前 30% ×{SR_HI}、後 30% ×{SR_LO}，相乘截在 {KD_CLIP[0]}～{KD_CLIP[1]}（進場鎖定），無衰減；成分 12-21 選出，真正樣本外自 {RMA_FIXED} 起",
             f"- ADX 出場（觀察，非切換候選）：V6 與只用營收加速各自只加「前日 ADX{ADX_N}<{ADX_TH} 且收盤<MA{ADX_MA}」出場；"
             f"12-24 嚴格複驗過 4/5（樣本外 2009～2014 信心未達 95%），真正樣本外自 {ADX_FIXED} 起",
             f"- 分五天調倉（觀察）：資金等分五份，週一～週五各調一份，各份獨立；V6 與只用營收加速各一組，沒有可調參數。"
             f"由五個單日淨值合成，未重算小額資金的整股取整與最低手續費；真正樣本外自 {ADX_FIXED} 起",
             f"- 完整候選（觀察，複審參考）：只用營收加速＋ADX 出場＋分五天，三項規則與上面各自相同、沒有新參數；"
             f"三項都是看過 2009～2025 結果後挑出，真正樣本外自 {CAND_FIXED} 起；不改 2027-02-02 複審規則",
             "每週六排程自動更新（research_notes/shadow_revenue.py）。", *notes, "",
             f"## 同引擎比較（除分五天外皆週五調倉，資料至 {res['V6 原版']['last']}）", "",
             f"| 版本 | 實盤起點 {LIVE_START} 起 | 參數固定 {FIXED} 起 | 主案固定 {SR_FIXED} 起（基準 {day0(SR_FIXED)} 收盤） | 營收加速登記 {RMA_FIXED} 起 | ADX 出場／分五天登記 {ADX_FIXED} 起（基準 {day0(ADX_FIXED)} 收盤） | 完整候選登記 {CAND_FIXED} 起（基準 {day0(CAND_FIXED)} 收盤） | 2015 起年化 | MDD |", "|---|---|---|---|---|---|---|---|---|"]
    for n, v in res.items():
        lines.append(f"| {n} | {pct(v['live'])} | {pct(v['fixed'])} | {pct(v['sr'])} | {pct(v['rma'])} | {pct(v['adx'])} | {pct(v['cand'])} | {v['cagr'] * 100:.2f}% | {v['mdd'] * 100:.2f}% |")
    base = res["V6 分五天調倉（觀察）"]["live"]
    lines += ["", f"## 2027-02-02 複審對照（自 {LIVE_START} 起，資料至 {res['V6 原版']['last']}；月營收最新 {revenue['month']} 月份 {revenue['rows']} 筆、最近一次可用日 {revenue['available']}）", "",
              "依使用者規則：五個換股日的累計報酬平均，仍輸 V6 就不換；贏了也要通過既有複審條件。週五版並列參考。", "", EXPECT, "",
              "| 版本 | 五日平均 | 減 V6 | 只看週五 | 減 V6 |", "|---|---|---|---|---|"]
    for n in ("V6 原版", "V7 64（SRc＋衰減 S45，複審主案）", "只用營收加速（RMA，觀察）"):
        five_, fri = res[split[n]]["live"], res[n]["live"]
        gap = lambda v, z: "—" if n == "V6 原版" else f"{(v - z) * 100:+.2f} 點"
        lines.append(f"| {n} | {pct(five_)} | {gap(five_, base)} | {pct(fri)} | {gap(fri, res['V6 原版']['live'])} |")
    lines += ["", "- 三列用同一個回測引擎，可互相比較；網頁的正式績效用另一套計算（逐週計畫器），V6 數字會略有不同，不要拿網頁的 V6 來比這張表。",
              f"- 週一～週四遇休市，改到該週最後交易日；本期順延：{moved_text(ctx, LIVE_START)}。",
              "- 12-26 獨立重算到 12/18：換引擎、換休市順延方式，「只用營收加速」對 V6 的差距會變動約 0.5 點；差距在 1 點以內時，不要當成確定的輸贏。V7 64 落後的方向不受影響。"]
    lines += ["", f"## 本週已發布計畫（調倉日 {sig['rebalance_date']}）逐檔套用係數的近似權重", "",
              "| 代號 | 名次 | 正式權重 | 近 3 月營收年增 | 訊號天數 | K | 衰減 | 股利 D | 只加營收 | 衰減＋營收 | 衰減＋K×D | ADX 出場 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for h in rows:
        yy = "—" if h["yoy3"] is None else f"{h['yoy3'] * 100:+.1f}%"
        lines.append(f"| {h['code']} | {h['rank']} | {h['weight'] * 100:.2f}% | {yy} | {h['age']} | ×{h['k']} | ×{h['decay']} | ×{h['dg']} | "
                     f"{h['shadow_weight'] * 100:.2f}% | {h['shadow_weight_dk'] * 100:.2f}% | "
                     f"{h['shadow_weight_dkd'] * 100:.2f}% | {'未知' if h['adx_exit'] is None else '是' if h['adx_exit'] else '—'} |")
    lines += ["", "## 模型持股（各版本自 2015 起連續回測到最新資料日的持股權重）", ""]
    codes = list(dict.fromkeys(c for v in res.values() for c in v["holdings"]))
    lines += ["| 代號 | " + " | ".join(res) + " |", "|---" * (len(res) + 1) + "|"]
    for c in codes:
        lines.append(f"| {c} | " + " | ".join(f"{v['holdings'].get(c, 0) * 100:.1f}%" if c in v["holdings"] else "—"
                                             for v in res.values()) + " |")
    lines += ["", f"歷週紀錄共 {len(old)} 週，見 shadow_revenue.jsonl。V6.0.49 之前各週是用當時的引擎與基準日算的，不可與之後的週直接相減；"
              "比較走勢請以本報告表格為準（每次整段重算）。", ""]
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
