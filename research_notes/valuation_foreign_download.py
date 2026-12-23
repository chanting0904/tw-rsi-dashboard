# -*- coding: utf-8 -*-
"""外資持股比率、本益比、股價淨值比：每週最後交易日快照（研究用，只存本機 local_db/valuation_foreign.sqlite3，不進 repo、不影響正式流程）。

來源：證交所 MI_QFIIS、BWIBBU_d；櫃買中心 insti/qfii、afterTrading/peQryDate。可中斷續跑。
  python research_notes/valuation_foreign_download.py [起日] [迄日]
"""
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'valuation_foreign.sqlite3'
H = {'User-Agent': 'Mozilla/5.0'}


def num(s):
    try:
        return float(str(s).replace(',', '').replace('%', ''))
    except ValueError:
        return None


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS v(kind TEXT, date TEXT, code TEXT, market TEXT, a REAL, b REAL, PRIMARY KEY(kind, date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(kind TEXT, date TEXT, market TEXT, rows INT, PRIMARY KEY(kind, date, market))')
    return c


def get(url):
    for k in range(5):
        try:
            r = requests.get(url, headers=H, timeout=60)
            if r.status_code < 500:
                return r.json()
        except (requests.RequestException, ValueError):
            pass
        time.sleep(20 * (k + 1))
    raise RuntimeError('下載失敗：' + url)


def col(fields, *keys):
    return next(i for i, f in enumerate(fields) if any(k in f for k in keys))


def fetch(kind, market, d):
    if market == 'tse':
        u = ('fund/MI_QFIIS?selectType=ALLBUT0999' if kind == 'foreign' else 'afterTrading/BWIBBU_d?selectType=ALL')
        t = get(f'https://www.twse.com.tw/rwd/zh/{u}&date={d:%Y%m%d}&response=json')
    else:
        u = 'insti/qfii' if kind == 'foreign' else 'afterTrading/peQryDate'
        t = (get(f'https://www.tpex.org.tw/www/zh-tw/{u}?date={d:%Y/%m/%d}&response=json').get('tables') or [{}])[0]
    f, data = t.get('fields') or [], t.get('data') or []
    if not data:
        return []
    c = col(f, '證券代號', '股票代號', '代號')
    if kind == 'foreign':      # a＝外資持股比率 %，b＝發行股數
        i = next(i for i, x in enumerate(f) if '持股比率' in x and '上限' not in x)
        j = col(f, '發行股數')
    else:                      # a＝本益比（虧損為空），b＝股價淨值比
        i, j = col(f, '本益比'), col(f, '股價淨值比')
    return [(kind, d.strftime('%Y-%m-%d'), x[c].strip(), market, num(x[i]), num(x[j])) for x in data]


def worker(market, days):
    c = con()
    have = set(c.execute('SELECT kind, date FROM done WHERE market=?', (market,)))
    for d in days:
        for kind in ('foreign', 'pe'):
            k = (kind, d.strftime('%Y-%m-%d'))
            if k in have:
                continue
            rows = fetch(kind, market, d)
            c.executemany('INSERT OR REPLACE INTO v VALUES (?,?,?,?,?,?)', rows)
            c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?,?)', (*k, market, len(rows)))
            c.commit()
            time.sleep(2.0)
        if d.dayofyear <= 7:
            print(market, d.date(), len(rows), flush=True)
    c.close()


def main():
    a = pd.Timestamp(sys.argv[1] if len(sys.argv) > 1 else '2008-01-01')
    b = pd.Timestamp(sys.argv[2] if len(sys.argv) > 2 else '2025-12-31')
    x = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.DatetimeIndex(pd.to_datetime(x['date'] if 'date' in x.columns else x.index)).unique().sort_values()
    idx = idx[(idx >= a) & (idx <= b)]
    days = list(pd.Series(idx, index=idx).groupby(idx.to_period('W')).max())
    con().close()
    ts = [threading.Thread(target=worker, args=(m, days)) for m in ('tse', 'otc')]
    [t.start() for t in ts]
    [t.join() for t in ts]
    print(con().execute('SELECT kind, market, COUNT(*), SUM(rows=0), SUM(rows), MIN(date), MAX(date) FROM done GROUP BY kind, market').fetchall())


if __name__ == '__main__':
    main()
