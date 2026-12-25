# -*- coding: utf-8 -*-
"""每日成交筆數、股數、金額與收盤揭示買賣量（研究用，只存本機 local_db/trades.sqlite3，不進 repo、不影響正式流程）。

來源：證交所 MI_INDEX（ALLBUT0999）、櫃買中心 afterTrading/otc；每 3 個交易日取一天（與 odd_download 同取樣日）。
可中斷續跑。揭示量單位：張，早年櫃買沒有這兩欄，存 NULL。
  python research_notes/trades_download.py [起日] [迄日]
  python research_notes/trades_download.py early    # 2004-02～2007-07，只有上市（交易日取自 pre2007_price.csv）
"""
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pandas as pd

from margin_download import get

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'trades.sqlite3'


def num(s):
    s = str(s).replace(',', '').strip()
    try:
        return int(float(s))
    except ValueError:
        return None


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS trades(date TEXT, code TEXT, market TEXT, shares INT, n INT, amount INT, bidv INT, askv INT, PRIMARY KEY(date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT, market TEXT, rows INT, PRIMARY KEY(date, market))')
    return c


def pick(tables, keys):
    """找出含有必要欄位的表，依欄名取值；欄名前後空白不計。"""
    for t in tables or []:
        f = [str(x).strip() for x in (t or {}).get('fields') or []]
        at = [next((i for i, x in enumerate(f) if x.startswith(k)), None) for k in keys]
        if None not in at[:4]:
            return [[None if i is None else x[i] for i in at] for x in t['data']]
    return []


def rows(raw):
    return [(str(x[0]).strip(), *(num(v) for v in x[1:])) for x in raw]


def twse(d):
    j = get(f'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d:%Y%m%d}&type=ALLBUT0999&response=json')
    if j.get('tables') and j.get('date') != f'{d:%Y%m%d}':
        raise RuntimeError(f"日期不符 {d} {j.get('date')}")
    return rows(pick(j.get('tables'), ('證券代號', '成交股數', '成交筆數', '成交金額', '最後揭示買量', '最後揭示賣量')))


def tpex(d):
    j = get(f'https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={d:%Y/%m/%d}&type=EW&response=json')
    if j.get('date') != f'{d:%Y%m%d}':
        raise RuntimeError(f"日期不符 {d} {j.get('date')}")
    return rows(pick(j.get('tables'), ('代號', '成交股數', '成交筆數', '成交金額', '最後買量', '最後賣量')))


def worker(market, fn, days):
    c = con()
    have = {r[0] for r in c.execute('SELECT date FROM done WHERE market=?', (market,))}
    for d in days:
        k = f'{d:%Y-%m-%d}'
        if k in have:
            continue
        x = fn(d)
        if len(x) < 300:
            raise RuntimeError(f'{market} {k} 只有 {len(x)} 檔')
        c.executemany('INSERT OR REPLACE INTO trades VALUES (?,?,?,?,?,?,?,?)', [(k, r[0], market, *r[1:]) for r in x if len(r[0]) == 4])
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (k, market, len(x)))
        c.commit()
        time.sleep(2.5)
    c.close()


def early():
    x = pd.read_csv(ROOT / 'local_db' / 'pre2007_price.csv', header=None, usecols=[0], dtype=str)[0]
    days = [pd.Timestamp(d) for d in sorted(x.unique())[::3]]
    worker('tse', twse, days)
    n = con().execute("SELECT COUNT(*), MIN(rows), MIN(date), MAX(date) FROM done WHERE market='tse' AND date<'2007-08'").fetchone()
    print(len(days), n)
    if n[0] < len(days):
        sys.exit('未抓完')


def main():
    if sys.argv[1:] == ['early']:
        return early()
    a, b = (sys.argv[1:] + ['2008-10-01', '2025-12-31'][len(sys.argv) - 1:])[:2]
    x = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.DatetimeIndex(pd.to_datetime(x['date'] if 'date' in x.columns else x.index)).unique().sort_values()
    days = [d for d in idx[(idx >= '2008-10-01') & (idx <= '2025-12-31')][::3] if pd.Timestamp(a) <= d <= pd.Timestamp(b)]
    con().close()
    ts = [threading.Thread(target=worker, args=v) for v in (('tse', twse, days), ('otc', tpex, days))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    got = con().execute('SELECT market, COUNT(*), SUM(rows), MIN(date), MAX(date) FROM done WHERE date BETWEEN ? AND ? GROUP BY market', (a, b)).fetchall()
    print(len(days), got)
    if len(got) < 2 or min(r[1] for r in got) < len(days):
        sys.exit('未抓完')


if __name__ == '__main__':
    main()
