# -*- coding: utf-8 -*-
"""營收加速是否失效的補充監測（研究用，2026-12-24 定案，供 2027-02-02 複審參考，不影響正式計畫）。

乙：流動性合格的大、小股本股票（扣除當日 V6 大股本候選），依當日可用的 RMA3_6 分組，
前 30% 減後 30% 的等權次日報酬差（百分點），從起始日起相加。不計成本。
界線以 2009～2025 抽樣定案（80 個交易日）：低於 −1.92 警報；−1.92～−0.08 注意；以上沒有警報。
4 個月即使真的失效也只有約三成會觸發警報，沒有警報不代表有效；不取代使用者定的切換規則。

另外兩條（2026-12-26 N66 定案）：全部流動性合格股票，前一日收盤可知的訊號，等權次日報酬差（百分點）。
強勢＝V6 排名分數最強 10% 減全體平均；弱勢出場＝沒有弱勢訊號的減有弱勢訊號的（ADX14<25 且收盤<MA20）。
名單內排名（2026-12-26 N125 定案）＝當天 V6 名單排名前 10 檔減其餘，名單不到 15 檔的日子不算。
這條雜訊很大：真的失效時 4 個月內只有約 17% 會警報，有效時也有約 6% 誤觸，只供參考。
  python research_notes/revenue_monitor.py 2026-10-02 [結束日]
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'research_notes')]
os.chdir(ROOT)

import numpy as np
import pandas as pd

ALARM, WATCH, DAYS = -1.92, -0.08, 80
SWING = {'營收加速': (0.30, -0.64, 0.32), '強勢': (0.66, -1.05, -0.02), '弱勢出場': (0.34, -0.53, 0.38), '名單內排名': (1.37, -0.84, -0.38)}   # 2015-06～2025：每日標準差；80 日 t 值的 2.5%、10% 分位（N112）
LINES = {'強勢': (-3.41, 0.20), '弱勢出場': (-1.76, 0.86), '名單內排名': (-10.43, -7.33)}   # 警報、注意
LONG = {245: {'強勢': 10, '營收加速': 5}, 490: {'強勢': 27, '營收加速': 14}}   # 滿一年、滿兩年的警訊線（N647，2027-01-02 定案；有效時約一成多會誤報）


def check_data(start, end=None):
    """行情沒到結束日、中間少一整天、營收過期或某天缺一個市場時直接中止，不給看似正常的結論。"""
    import shadow_revenue as SH
    from v5_engine.market_store import MarketStore
    close = pd.DataFrame(MarketStore('.').get('price:收盤價'))
    count = close[[c for c in close if len(str(c)) == 4 and str(c)[0] != '0']].notna().sum(axis=1)   # 只數普通股：2026-10-27 起不再存 ETF
    count.index = pd.to_datetime(count.index)
    count, last = count[count > 0], count[count > 0].index[-1]
    if end and last < pd.Timestamp(end):
        raise SystemExit(f'本機行情只到 {last.date()}，還沒到 {end}；請先執行 python db_release.py download')
    SH.session_check(count.index, start, min(last, pd.Timestamp(end or last)))
    short = count[count < count.shift(1) * .9]
    short = short[(short.index >= pd.Timestamp(start)) & (short.index <= pd.Timestamp(end or last))]
    if len(short):
        raise SystemExit('單日股票數比前一日少一成以上，可能缺一個市場：' + '、'.join(str(d.date()) for d in short.index))
    print('月營收', SH.revenue_status(min(last, pd.Timestamp(end or last))))


def spread(start, end=None):
    """回傳每日強弱差（百分點），索引為報酬實現日。"""
    import shadow_revenue as SH
    import v5_engine.market as M
    from v5_engine.config import StrategyConfig
    from v5_engine.market_store import MarketStore
    ctx = M.load_market(StrategyConfig(), '.')
    idx, codes = ctx.close.index, ctx.close.columns
    num = lambda x: x.reindex(index=idx, columns=codes).apply(pd.to_numeric, errors='coerce')
    price = np.log(num(ctx.adjusted_close).ffill(limit=10)).to_numpy()
    value = num(MarketStore('.').get('price:成交金額')).rolling(20).mean()   # 不可用 amount.feather（2026-10 起缺資料）
    liquid = value.gt(value.quantile(.4, axis=1), axis=0).shift(1, fill_value=False).to_numpy()
    big = ctx.cap_ok.reindex(index=idx, columns=codes).fillna(True).astype(bool).to_numpy()
    target = ctx.targetA.reindex(index=idx, columns=codes).fillna(False).astype(bool).to_numpy()
    cap = pd.read_feather('local_db/capital.feather').set_index('date')
    cap.index, cap.columns = pd.to_datetime(cap.index), cap.columns.astype(str)
    cap = cap.reindex(columns=codes).apply(pd.to_numeric, errors='coerce').ffill()
    cap = cap.reindex(idx.union(cap.index)).ffill().reindex(idx)
    now, prev = cap.to_numpy(float), cap.shift(1).to_numpy(float)
    small = ~big & (prev > 0) & (prev < 6e5) & (now < 6e5)                   # 單位千元，6e5＝6 億
    rma = SH.revenue_factors_daily(idx, pd.Index(codes))[1].reindex(index=idx, columns=codes).to_numpy(float)
    use = (big | small) & liquid & ~(big & target)
    out = {}
    for t in range(len(idx) - 1):
        day = idx[t + 1]
        if day < pd.Timestamp(start) or (end and day > pd.Timestamp(end)):
            continue
        ret = np.exp(price[t + 1] - price[t]) - 1
        j = np.where(use[t] & np.isfinite(ret) & np.isfinite(rma[t]))[0]
        if len(j) < 30:
            raise ValueError(f'{day.date()} 可用股票只有 {len(j)} 檔，資料可能缺漏')
        rank = pd.Series(rma[t, j]).rank(pct=True).to_numpy()
        out[day] = (ret[j][rank >= .7].mean() - ret[j][rank <= .3].mean()) * 100
    return pd.Series(out)


def momentum_spreads(start, end=None):
    """強勢、弱勢出場（N66）與名單內排名（N125）的每日強弱差（百分點），索引為報酬實現日。"""
    import shadow_revenue as SH
    import v5_engine.market as M
    from v5_engine.config import StrategyConfig
    from v5_engine.market_store import MarketStore
    ctx, weak = SH.load_adx_market(M, StrategyConfig())
    idx, codes = ctx.close.index, ctx.close.columns
    num = lambda x: x.reindex(index=idx, columns=codes).apply(pd.to_numeric, errors='coerce')
    c, value = num(ctx.adjusted_close), num(MarketStore('.').get('price:成交金額')).rolling(20).mean()
    liquid = (value.gt(value.quantile(.4, axis=1), axis=0) & num(ctx.close).notna()).shift(1, fill_value=False).to_numpy()
    ret = c.pct_change(fill_method=None).to_numpy(float) * 100
    ok = liquid & (np.abs(ret) <= 11)
    d, ewm = c.diff(), lambda x: x.ewm(alpha=1 / 20, min_periods=20, adjust=False).mean()
    rsi = 100 - 100 / (1 + ewm(d.clip(lower=0)) / ewm((-d).clip(lower=0)))
    score = rsi.ewm(span=5, adjust=False).mean().shift(1).to_numpy()
    pct = pd.DataFrame(np.where(ok & np.isfinite(score), score, np.nan)).rank(axis=1, pct=True).to_numpy()
    weak = weak.reindex(index=idx, columns=codes).fillna(False).to_numpy(bool)

    def mean(mask):
        mask = mask & ok
        n = mask.sum(axis=1)
        return np.where(n >= 20, np.where(mask, ret, 0).sum(axis=1) / np.maximum(n, 1), np.nan)
    v6 = M.load_market(StrategyConfig(), '.')   # 純 V6 名單；上面的 ctx 已套弱勢出場，不能拿來算名單內排名
    held = (v6.targetA.reindex(index=idx, columns=codes).fillna(False).astype(bool)
            & v6.cap_ok.reindex(index=idx, columns=codes).fillna(True).astype(bool)).to_numpy()
    clean = np.where(np.abs(ret) <= 11, ret, np.nan)

    def inside(t):
        j = np.flatnonzero(held[t] & np.isfinite(clean[t]) & np.isfinite(score[t]))
        if len(j) < 15:
            return np.nan
        j = j[np.argsort(-score[t, j], kind='stable')]
        return clean[t, j[:10]].mean() - clean[t, j[10:]].mean()
    out = pd.DataFrame({'強勢': mean(pct > .9) - mean(np.isfinite(pct)), '弱勢出場': mean(~weak) - mean(weak),
                        '名單內排名': [inside(t) for t in range(len(idx))]}, idx)
    out = out[(out.index >= pd.Timestamp(start)) & (out.index <= pd.Timestamp(end or idx[-1]))]
    if out['強勢'].isna().any():
        raise ValueError('有交易日可用股票不足，資料可能缺漏')
    return out


def main(start, end=None):
    check_data(start, end)
    show('營收加速', spread(start, end), ALARM, WATCH)
    for name, s in momentum_spreads(start, end).items():
        s = s.dropna()
        if len(s) < 20:
            print(f'【{name}】可計算的交易日只有 {len(s)} 天，太少，不判讀')
            continue
        show(name, s, *LINES[name])


def show(name, s, alarm, watch):
    total = s.sum()
    state = '警報：現象可能失效' if total < alarm else '注意：偏弱' if total < watch else '沒有警報（不代表有效）'
    year = next((d for d in LONG if abs(len(s) - d) <= 10 and name in LONG[d]), None)
    if year:
        state = '改看下面滿一年／兩年的界線'
    print(f'【{name}】{s.index[0].date()}～{s.index[-1].date()}，{len(s)} 個交易日，累計 {total:+.2f} 百分點 → {state}')
    base, low, few = SWING[name]
    t = total / (s.std() * len(s) ** .5)
    word = '異常' if t < low else '少見' if t < few else '常見'
    print(f'  波動調整（只供參考，不取代上面的界線）：每日起伏是平常的 {s.std() / base:.1f} 倍，調整後 t {t:+.2f}，歷史上算{word}')
    if year:
        line = LONG[year][name]
        print(f'  約 {year} 個交易日改看這條線：累計低於 {line:+d} 算警訊 → {"警訊：優勢可能變弱；先查資料與程式，不要自動賣（N653：過去 7 段都是誤報）" if total < line else "沒有警訊（優勢剩一半時也常抓不到）"}')
    elif abs(len(s) - DAYS) > 5:
        print(f'注意：界線是以 {DAYS} 個交易日定的，目前 {len(s)} 日，判讀只供參考')


if __name__ == '__main__':
    main(*sys.argv[1:3])
