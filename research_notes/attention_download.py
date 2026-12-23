# -*- coding: utf-8 -*-
"""注意股公告（研究用，只存本機 local_db/attention.sqlite3，不進 repo、不影響正式流程）。

來源：證交所 announcement/notice、櫃買中心 bulletin/attention，逐月查詢，可中斷續跑。公告於當日收盤後發布。
  python research_notes/attention_download.py
"""
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pandas as pd

from margin_download import get

DB = Path(__file__).resolve().parents[1] / 'local_db' / 'attention.sqlite3'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS notice(date TEXT, code TEXT, market TEXT, reason TEXT, PRIMARY KEY(date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(ym TEXT, market TEXT, rows INT, PRIMARY KEY(ym, market))')
    return c


def fetch(market, m):
    a, b = m.start_time, m.end_time
    if market == 'tse':
        j = get(f'https://www.twse.com.tw/rwd/zh/announcement/notice?querytype=1&startDate={a:%Y%m%d}&endDate={b:%Y%m%d}&stockNo=&sortKind=STKNO&response=json')
        rows = j.get('data') or []
    else:
        j = get(f'https://www.tpex.org.tw/www/zh-tw/bulletin/attention?startDate={a:%Y/%m/%d}&endDate={b:%Y/%m/%d}&code=&cate=&type=all&order=date&response=json')
        rows = (j.get('tables') or [{}])[0].get('data') or []
    out = []
    for x in rows:
        y, mo, d = str(x[5]).replace('.', '/').split('/')
        day = f'{int(y) + 1911}-{mo}-{d}'
        if day[:7] != str(m):
            raise RuntimeError(f'日期不符 {market} {m} {day}')
        out.append((day, str(x[1]).strip(), market, str(x[4])))
    return out


def worker(market, months):
    c = con()
    have = {r[0] for r in c.execute('SELECT ym FROM done WHERE market=?', (market,))}
    for m in months:
        if str(m) in have:
            continue
        rows = fetch(market, m)
        c.executemany('INSERT OR REPLACE INTO notice VALUES (?,?,?,?)', rows)
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (str(m), market, len(rows)))
        c.commit()
        time.sleep(2)
    c.close()


def main():
    months = list(pd.period_range('2008-01', '2025-12', freq='M'))
    con().close()
    ts = [threading.Thread(target=worker, args=(m, months)) for m in ('tse', 'otc')]
    [t.start() for t in ts]
    [t.join() for t in ts]
    n = con().execute('SELECT market, COUNT(*), SUM(rows), SUM(rows=0) FROM done GROUP BY market').fetchall()
    print(n)
    if len(n) < 2 or min(x[1] for x in n) < len(months):
        sys.exit('未抓完')


if __name__ == '__main__':
    main()
