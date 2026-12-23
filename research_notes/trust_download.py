# -*- coding: utf-8 -*-
"""投信每日買賣超（研究用，只存本機 local_db/trust.sqlite3，不進 repo、不影響正式流程）。

來源：證交所 TWT44U（全部有交易個股）、櫃買中心 insti/sitcStat（買超、賣超排行；早年每日各只列前 15 名）。
可中斷續跑。單位：股。
  python research_notes/trust_download.py [起日] [迄日]
"""
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pandas as pd

from margin_download import get

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'trust.sqlite3'
num = lambda s: float(str(s).replace(',', ''))


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS trust(date TEXT, code TEXT, market TEXT, net REAL, PRIMARY KEY(date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT, market TEXT, rows INT, PRIMARY KEY(date, market))')
    return c


def twse(d):
    j = get(f'https://www.twse.com.tw/rwd/zh/fund/TWT44U?date={d:%Y%m%d}&response=json')
    if j.get('data') and j.get('date') != f'{d:%Y%m%d}':
        raise RuntimeError(f'日期不符 {d}')
    return [(x[1].strip(), num(x[5])) for x in j.get('data') or []]


def tpex(d):
    out = []
    for k in ('buy', 'sell'):
        t = (get(f'https://www.tpex.org.tw/www/zh-tw/insti/sitcStat?type=Daily&date={d:%Y/%m/%d}&searchType={k}&response=json').get('tables') or [{}])[0]
        if t.get('data') and t.get('date') != f'{d.year - 1911}/{d:%m/%d}':
            raise RuntimeError(f"日期不符 {d} {t.get('date')}")
        # 2012-04-10 等日買賣超欄空白，用買進－賣出補
        out += [(x[1].strip(), (num(x[5]) if str(x[5]).strip() else num(x[3]) - num(x[4])) * 1000) for x in t.get('data') or []]
        time.sleep(1.5)
    return out


def worker(market, fn, days):
    c = con()
    have = {r[0] for r in c.execute('SELECT date FROM done WHERE market=?', (market,))}
    for d in days:
        k = d.strftime('%Y-%m-%d')
        if k in have:
            continue
        rows = fn(d)
        c.executemany('INSERT OR REPLACE INTO trust VALUES (?,?,?,?)', [(k, a, market, b) for a, b in rows])
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (k, market, len(rows)))
        c.commit()
        if market == 'tse':
            time.sleep(2.0)
    c.close()


def main():
    a = pd.Timestamp(sys.argv[1] if len(sys.argv) > 1 else '2008-09-01')
    b = pd.Timestamp(sys.argv[2] if len(sys.argv) > 2 else '2025-12-31')
    x = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.DatetimeIndex(pd.to_datetime(x['date'] if 'date' in x.columns else x.index)).unique().sort_values()
    days = [d for d in idx if a <= d <= b]
    con().close()
    ts = [threading.Thread(target=worker, args=v) for v in (('tse', twse, days), ('otc', tpex, days))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    print(len(days), con().execute('SELECT market, COUNT(*), SUM(rows=0), SUM(rows), MIN(date), MAX(date) FROM done GROUP BY market').fetchall())
    n = [con().execute('SELECT COUNT(*) FROM done WHERE market=? AND date BETWEEN ? AND ?', (m, f'{a:%Y-%m-%d}', f'{b:%Y-%m-%d}')).fetchone()[0] for m in ('tse', 'otc')]
    if min(n) < len(days):
        sys.exit(f'未抓完：上市 {n[0]}、上櫃 {n[1]}，應為 {len(days)}')


if __name__ == '__main__':
    main()
