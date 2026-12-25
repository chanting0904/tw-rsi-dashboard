# -*- coding: utf-8 -*-
"""盤後定價交易（14:00～14:30 以收盤價成交）成交與未成交張數（研究用，只存本機 local_db/fixprice.sqlite3，不進 repo）。

來源：證交所 BFT41U、櫃買中心 afterTrading/fixPricing；與 trades_download 同取樣日（每 3 個交易日取一天），可中斷續跑。單位：張。
  python research_notes/fixprice_download.py [起日] [迄日]
"""
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pandas as pd

from margin_download import get
from trades_download import num, pick

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'fixprice.sqlite3'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS fix(date TEXT, code TEXT, market TEXT, filled INT, bid INT, ask INT, PRIMARY KEY(date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT, market TEXT, rows INT, PRIMARY KEY(date, market))')
    return c


def fetch(url, d, keys):
    j = get(url)
    if j.get('date') != f'{d:%Y%m%d}':
        raise RuntimeError(f"日期不符 {d} {j.get('date')}")
    return [(str(x[0]).strip(), *(num(v) for v in x[1:])) for x in pick(j.get('tables') or [j], keys)]


def twse(d):
    return fetch(f'https://www.twse.com.tw/rwd/zh/afterTrading/BFT41U?date={d:%Y%m%d}&selectType=ALL&response=json', d,
                 ('證券代號', '成交數量', '最後揭示買量', '最後揭示賣量'))


def tpex(d):
    return fetch(f'https://www.tpex.org.tw/www/zh-tw/afterTrading/fixPricing?date={d:%Y/%m/%d}&response=json', d,
                 ('代號', '成交張數', '委買未成交張數', '委賣未成交張數'))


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
        c.executemany('INSERT OR REPLACE INTO fix VALUES (?,?,?,?,?,?)', [(k, r[0], market, *r[1:]) for r in x if len(r[0]) == 4])
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (k, market, len(x)))
        c.commit()
        time.sleep(2.0)
    c.close()


def main():
    a, b = (sys.argv[1:] + ['2008-10-01', '2018-12-31'][len(sys.argv) - 1:])[:2]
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
