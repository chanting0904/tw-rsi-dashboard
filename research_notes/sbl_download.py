# -*- coding: utf-8 -*-
"""借券賣出餘額（研究用，只存本機 local_db/sbl.sqlite3，不進 repo、不影響正式流程）。

來源：證交所 TWT93U（上市，2009 起）、櫃買中心 margin/sbl（上櫃，2012 以前查無資料）。每 5 個交易日取一天，可中斷續跑。
  python research_notes/sbl_download.py
單位：股。欄位：借券賣出當日餘額、當日賣出、次一營業日可借券賣出限額。
"""
import sqlite3
import threading
import time
from pathlib import Path

import pandas as pd

from margin_download import get, num

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'sbl.sqlite3'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS sbl(date TEXT, code TEXT, market TEXT, bal INT, sell INT, quota INT, PRIMARY KEY(date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT, market TEXT, rows INT, PRIMARY KEY(date, market))')
    return c


def parse(d, market, fields, data):
    """前 8 欄屬融券，之後才是借券賣出（欄名重複，改用位置；早年欄位較少，今日餘額位置不同）。"""
    tail = list(fields[8:])
    b = 8 + next(i for i, x in enumerate(tail) if x in ('今日餘額', '當日餘額'))
    return [(d.strftime('%Y-%m-%d'), x[0].strip(), market, num(x[b]), num(x[9]), num(x[b + 1])) for x in data]


def twse(d):
    j = get(f'https://www.twse.com.tw/rwd/zh/marginTrading/TWT93U?date={d:%Y%m%d}&response=json')
    if not j.get('data'):
        return []
    assert j['date'] == d.strftime('%Y%m%d')
    return parse(d, 'tse', j['fields'], j['data'])


def tpex(d):
    j = get(f'https://www.tpex.org.tw/www/zh-tw/margin/sbl?date={d:%Y/%m/%d}&response=json')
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
        c.executemany('INSERT OR REPLACE INTO sbl VALUES (?,?,?,?,?,?)', rows)
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (d.strftime('%Y-%m-%d'), market, len(rows)))
        c.commit()
        time.sleep(2)
    c.close()


def main():
    close = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.DatetimeIndex(pd.to_datetime(close['date'] if 'date' in close.columns else close.index)).unique().sort_values()
    days = idx[(idx >= '2008-12-01') & (idx <= '2025-12-31')][::5]
    con().close()
    ts = [threading.Thread(target=worker, args=('tse', twse, days)),
          threading.Thread(target=worker, args=('otc', tpex, [d for d in days if d >= pd.Timestamp('2012-06-01')]))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    print(con().execute('SELECT market, COUNT(*), SUM(rows=0), MIN(date), MAX(date), SUM(rows) FROM done GROUP BY market').fetchall())


if __name__ == '__main__':
    main()
