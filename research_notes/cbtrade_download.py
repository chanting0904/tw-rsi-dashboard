# -*- coding: utf-8 -*-
"""可轉債逐日實際成交（研究用，只存本機 local_db/cbtrade.sqlite3，不進 repo、不影響正式流程）。

來源與 cb_download.py 相同，但逐日抓「等價」成交的開高低收、筆數、張數、金額與明日參考價，可中斷續跑。
  python research_notes/cbtrade_download.py 2008-10-01 2018-12-31
"""
import csv
import re
import sqlite3
import sys
import threading
import time

import pandas as pd

from cb_download import ROOT, fetch

DB = ROOT / 'local_db' / 'cbtrade.sqlite3'
COLS = 'close,open,high,low,trades,units,amount,avg,ref'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS cbt(date TEXT, bond TEXT, close REAL, open REAL, high REAL, low REAL, '
              'trades REAL, units REAL, amount REAL, avg REAL, ref REAL, PRIMARY KEY(date, bond))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT PRIMARY KEY, rows INT)')
    return c


def num(s):
    s = s.replace(',', '').strip()
    return float(s) if re.fullmatch(r'-?\d+(\.\d+)?', s) else None


def parse(text, d):
    if not text.startswith('TITLE'):
        return []
    y, m, day = map(int, re.search(r'日期:\s*(\d+)年(\d+)月(\d+)日', text).groups())
    assert (y + 1911, m, day) == (d.year, d.month, d.day), d
    out = []
    for r in csv.reader(text.splitlines()):
        if r and r[0] == 'BODY' and r[1].strip() and r[1].strip() != '合計':
            assert r[3].strip() == '等價', (d, r)
            out.append((d.strftime('%Y-%m-%d'), r[1].strip(), num(r[4]), *(num(r[i]) for i in range(6, 14))))
    return out


def worker(days):
    c = con()
    have = {r[0] for r in c.execute('SELECT date FROM done')}
    for d in days:
        k = d.strftime('%Y-%m-%d')
        if k in have:
            continue
        rows = parse(fetch(d), d)
        c.executemany('INSERT OR REPLACE INTO cbt VALUES (?,?,?,?,?,?,?,?,?,?,?)', rows)
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?)', (k, len(rows)))
        c.commit()
        time.sleep(1.2)
    c.close()


def main():
    close = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.DatetimeIndex(pd.to_datetime(close['date'] if 'date' in close.columns else close.index)).unique().sort_values()
    days = idx[(idx >= sys.argv[1]) & (idx <= sys.argv[2])]
    con().close()
    ts = [threading.Thread(target=worker, args=(days[i::2],)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    n = con().execute('SELECT COUNT(*) FROM done WHERE date BETWEEN ? AND ?', (sys.argv[1], sys.argv[2])).fetchone()[0]
    print(len(days), con().execute('SELECT COUNT(*), SUM(rows=0), MIN(date), MAX(date), SUM(rows) FROM done').fetchall())
    if n != len(days):
        sys.exit(f'未抓齊：{n}/{len(days)}')


if __name__ == '__main__':
    main()
