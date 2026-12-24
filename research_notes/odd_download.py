# -*- coding: utf-8 -*-
"""盤後零股成交與未成交買賣量（研究用，只存本機 local_db/odd.sqlite3，不進 repo、不影響正式流程）。

來源：證交所 TWT53U（上市）、櫃買中心 afterTrading/odd（上櫃）。每 3 個交易日取一天，可中斷續跑。
  python research_notes/odd_download.py
欄位：成交股數、筆數、成交金額（元）、最後揭示（未成交）買量、賣量（股）。
"""
import sqlite3
import threading
import time
from pathlib import Path

import pandas as pd

from margin_download import get, num

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'odd.sqlite3'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS odd(date TEXT, code TEXT, market TEXT, shares INT, trades INT, amount INT, bid INT, ask INT, PRIMARY KEY(date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT, market TEXT, rows INT, PRIMARY KEY(date, market))')
    return c


def parse(d, market, fields, data):
    k = [next(i for i, x in enumerate(fields) if any(n in x for n in names)) for names in
         (('成交股數',), ('成交筆數',), ('成交金額',), ('揭示買量', '未成交買量'), ('揭示賣量', '未成交賣量'))]
    return [(d.strftime('%Y-%m-%d'), x[0].strip(), market, *[num(x[i]) for i in k]) for x in data]


def twse(d):
    j = get(f'https://www.twse.com.tw/rwd/zh/afterTrading/TWT53U?date={d:%Y%m%d}&selectType=ALLBUT0999&response=json')
    if not j.get('data'):
        return []
    assert j['date'] == d.strftime('%Y%m%d')
    return parse(d, 'tse', j['fields'], j['data'])


def tpex(d):
    j = get(f'https://www.tpex.org.tw/www/zh-tw/afterTrading/odd?type=Daily&date={d:%Y/%m/%d}&response=json')
    t = (j.get('tables') or [{}])[0]
    if not t.get('data'):
        return []
    assert j['date'] == d.strftime('%Y%m%d')
    return parse(d, 'otc', t['fields'], t['data'])


def worker(market, fn, days):
    c = con()
    have = {r[0] for r in c.execute('SELECT date FROM done WHERE market=?', (market,))}
    for d in days:
        if d.strftime('%Y-%m-%d') in have:
            continue
        rows = fn(d)
        c.executemany('INSERT OR REPLACE INTO odd VALUES (?,?,?,?,?,?,?,?)', rows)
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (d.strftime('%Y-%m-%d'), market, len(rows)))
        c.commit()
        time.sleep(2)
    c.close()


def main():
    close = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.DatetimeIndex(pd.to_datetime(close['date'] if 'date' in close.columns else close.index)).unique().sort_values()
    days = idx[(idx >= '2008-10-01') & (idx <= '2025-12-31')][::3]
    con().close()
    ts = [threading.Thread(target=worker, args=a) for a in (('tse', twse, days), ('otc', tpex, days))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    print(len(days), con().execute('SELECT market, COUNT(*), SUM(rows=0), MIN(date), MAX(date), SUM(rows) FROM done GROUP BY market').fetchall())


if __name__ == '__main__':
    main()
