# -*- coding: utf-8 -*-
"""補回 2009～2013-05 因缺舊制財報而漏掉的下市股（研究用，2026-12-24）。

pre_ifrs_financials.csv 查不到後來下市／合併的公司，factor_lab 全時期資料因此有倖存者偏差。
只處理正式 cap_ok 為否、官方發行股數 ×10 元 ≥6 億的股票日；獲利條件以官方本益比 >0 代替 ROE >0
（兩者都有資料時一致率 85%）。原名單內的股票不動。需要 local_db/valuation_foreign.sqlite3。
2026-12-27（N145）另補「股本與 ROE 兩者都沒有資料」的股票：這種股票 cap_ok 會被當成 True，原本的修補因此跳過（16 檔、1,136 個股票日，全期間）。
  python research_notes/factor_lab.py prepare-full DIR
  python research_notes/fill_delisted.py DIR DIR2      之後 Lab(DIR2)
"""
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
LAST = '2013-05-31'          # 之後正式股本資料已完整
# 被收購而停止交易：最後 6 個交易日起移出名單，讓五個換股日的帳戶都能以釘住的市價出場（引擎預設下市歸零）。
# 2473 思源：新思科技每股 57 元現金收購，2012-11-30 合併完成（SEC 8-K）。3087：依停止交易前股價釘住判斷，未找到公告（N96）。
ACQUIRED = ('2473', '3087')


def weekly(kind, col, idx, codes):
    con = sqlite3.connect(f"file:{(ROOT / 'local_db' / 'valuation_foreign.sqlite3').as_posix()}?mode=ro", uri=True)
    v = pd.read_sql(f"SELECT date, code, {col} x FROM v WHERE kind=?", con, params=[kind])
    con.close()
    v['date'] = pd.to_datetime(v.date)
    v = v.pivot(index='date', columns='code', values='x')
    v = v.where(v > 0)
    if kind == 'pe':
        v = v.notna().astype(float)
    return v.reindex(v.index.union(idx)).ffill(limit=15).reindex(index=idx, columns=codes).shift(1)


def rsi(c, n):
    w = lambda x: x.ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    d = c.diff()
    return 100 - 100 / (1 + w(d.clip(lower=0)) / w((-d).clip(lower=0)))


def absent(name, idx, codes):
    """正式與 IFRS 前財報都沒有這個欄位的股票日（前一日已知）。"""
    old = pd.read_csv(ROOT / 'local_db' / 'pre_ifrs_financials.csv', dtype={'code': str}, parse_dates=['available'])
    new = pd.read_feather(ROOT / 'local_db' / f'{name}.feather').set_index('date')
    new.index, new.columns = pd.to_datetime(new.index), new.columns.astype(str)
    new = new.apply(pd.to_numeric, errors='coerce').reindex(columns=codes)
    old = (old[old.available < new.index[0]].sort_values(['available', 'year', 'quarter'])
           .drop_duplicates(['available', 'code'], keep='last').pivot(index='available', columns='code', values=name).reindex(columns=codes))
    v = pd.concat([old, new])
    return v.reindex(v.index.union(idx)).ffill().reindex(idx).shift(1).isna()


def missing(P, both_absent=False):
    """補回的股票日（布林陣列）；價格與流動性條件同 v5_engine/market.py。
    both_absent=True：改補「股本與 ROE 都沒有資料」的那一組（2009 起、全期間）。"""
    idx, codes, c = P['close'].index, P['close'].columns, P['adjusted'].astype(float)
    add = weekly('foreign', 'b', idx, codes) * 10 >= 6e8
    if both_absent:
        add &= absent('capital', idx, codes) & absent('roe', idx, codes)
        add.loc[idx < '2009-01-01'] = False
    else:
        add &= ~P['cap_ok']
        add.loc[idx > LAST] = False
    r20, tv = rsi(c, 20), P['amount'].rolling(20).mean()
    price = ((rsi(c, 120) > 55) & (rsi(c, 60) < 75) & (r20.pct_change(3, fill_method=None) > .02) & ((r20 > 75).rolling(3).sum() == 3)
             & tv.gt(tv.quantile(.4, axis=1), axis=0)).shift(1).fillna(False).astype(bool)
    buy = (price & add & (weekly('pe', 'a', idx, codes) > 0)).to_numpy()
    sell = (c.ffill().shift(1) < c.ffill().rolling(60).mean().shift(1)).to_numpy() | np.vstack([np.zeros((80, buy.shape[1]), bool), buy[:-80]])
    out, cur, ok = np.zeros_like(buy), np.zeros(buy.shape[1], bool), add.to_numpy()
    for t in range(len(out)):
        cur = (cur | buy[t]) & ~sell[t]
        out[t] = cur & ok[t]
    return out & ~(P['target'] & P['cap_ok']).to_numpy()


def main(src, dst):
    src, dst = Path(src).resolve(), Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    P = dict(pd.read_pickle(src / 'panel.pkl'))
    new = missing(P)
    both = missing(P, both_absent=True) & ~new
    print(f'股本與 ROE 都缺：補回 {both.sum()} 個股票日、{both.any(axis=0).sum()} 檔')
    new |= both
    for f in src.iterdir():
        if f.name not in ('target_a.u8', 'cap_ok.u8', 'panel.pkl'):
            os.link(f, dst / f.name)
    for k, name in (('target', 'target_a.u8'), ('cap_ok', 'cap_ok.u8')):
        P[k] = P[k] | new
        if k == 'target':
            for code in ACQUIRED:
                P[k].loc[P['close'][code].dropna().index[-6]:, code] = False
        P[k].to_numpy().astype('u1').tofile(dst / name)
    pd.to_pickle(P, dst / 'panel.pkl')
    print(f'補回 {new.sum()} 個股票日、{new.any(axis=0).sum()} 檔 → {dst}')


if __name__ == '__main__':
    main(*sys.argv[1:3])
