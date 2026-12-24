# -*- coding: utf-8 -*-
"""營收加速是否失效的補充監測（研究用，2026-12-24 定案，供 2027-02-02 複審參考，不影響正式計畫）。

乙：流動性合格的大、小股本股票（扣除當日 V6 大股本候選），依當日可用的 RMA3_6 分組，
前 30% 減後 30% 的等權次日報酬差（百分點），從起始日起相加。不計成本。
界線以 2009～2025 抽樣定案（80 個交易日）：低於 −1.92 警報；−1.92～−0.08 注意；以上沒有警報。
4 個月即使真的失效也只有約三成會觸發警報，沒有警報不代表有效；不取代使用者定的切換規則。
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


def main(start, end=None):
    s = spread(start, end)
    total = s.sum()
    state = '警報：現象可能失效' if total < ALARM else '注意：偏弱' if total < WATCH else '沒有警報（不代表有效）'
    print(f'{s.index[0].date()}～{s.index[-1].date()}，{len(s)} 個交易日，累計 {total:+.2f} 百分點 → {state}')
    if abs(len(s) - DAYS) > 5:
        print(f'注意：界線是以 {DAYS} 個交易日定的，目前 {len(s)} 日，判讀只供參考')


if __name__ == '__main__':
    main(*sys.argv[1:3])
