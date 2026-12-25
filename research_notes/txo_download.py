# -*- coding: utf-8 -*-
"""台指月選每日行情（研究用，只存本機 local_db/txo.sqlite3，不進 repo、不影響正式流程）。

來源：FinMind 公開 API TaiwanOptionDaily（一般時段、月選）與加權指數日收盤，可中斷續跑。
  python research_notes/txo_download.py 2008-12 2018-12
"""
import json
import sqlite3
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

DB = Path(__file__).resolve().parents[1] / 'local_db' / 'txo.sqlite3'
API = 'https://api.finmindtrade.com/api/v4/data?dataset={}&data_id={}&start_date={}&end_date={}'


def get(*a):
    for k in range(4):
        try:
            req = urllib.request.Request(API.format(*a), headers={'User-Agent': 'Mozilla/5.0'})
            r = json.loads(urllib.request.urlopen(req, timeout=60).read())
            assert r['msg'] == 'success', r['msg']
            return r['data']
        except OSError:
            if k == 3:
                raise
            time.sleep(5 * (k + 1))


def month(p):
    d = get('TaiwanOptionDaily', 'TXO', p.start_time.date(), p.end_time.date())
    time.sleep(1)
    return p, [(x['date'], x['contract_date'], x['strike_price'], x['call_put'], x['close'], x['settlement_price'],
                x['volume'], x['open_interest'])
               for x in d if x['trading_session'] == 'position' and len(x['contract_date']) == 6]


def main():
    c = sqlite3.connect(DB)
    c.execute('CREATE TABLE IF NOT EXISTS txo(date TEXT, ym TEXT, strike REAL, cp TEXT, close REAL, settle REAL, '
              'volume INT, oi INT, PRIMARY KEY(date, ym, strike, cp))')
    c.execute('CREATE TABLE IF NOT EXISTS taiex(date TEXT PRIMARY KEY, close REAL)')
    c.execute('CREATE TABLE IF NOT EXISTS done(m TEXT PRIMARY KEY, rows INT)')
    ps = list(pd.period_range(sys.argv[1], sys.argv[2], freq='M'))
    have = {x[0] for x in c.execute('SELECT m FROM done')}
    with ThreadPoolExecutor(3) as ex:
        for p, rows in ex.map(month, [p for p in ps if str(p) not in have]):
            c.executemany('INSERT OR REPLACE INTO txo VALUES (?,?,?,?,?,?,?,?)', rows)
            c.execute('INSERT OR REPLACE INTO done VALUES (?,?)', (str(p), len(rows)))
            c.commit()
    ix = get('TaiwanStockPrice', 'TAIEX', ps[0].start_time.date(), ps[-1].end_time.date())
    c.executemany('INSERT OR REPLACE INTO taiex VALUES (?,?)', [(x['date'], x['close']) for x in ix])
    c.commit()
    n = c.execute('SELECT COUNT(*), MIN(rows) FROM done WHERE m BETWEEN ? AND ?', (str(ps[0]), str(ps[-1]))).fetchone()
    print(n, c.execute('SELECT COUNT(*), COUNT(DISTINCT date), MIN(date), MAX(date) FROM txo').fetchone(),
          c.execute('SELECT COUNT(*), MIN(date), MAX(date) FROM taiex').fetchone())
    if n[0] != len(ps) or not n[1]:
        sys.exit('未抓齊')


if __name__ == '__main__':
    main()
