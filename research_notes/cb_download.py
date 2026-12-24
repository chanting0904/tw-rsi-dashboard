# -*- coding: utf-8 -*-
"""上市櫃可轉債每日行情（研究用，只存本機 local_db/cb.sqlite3，不進 repo、不影響正式流程）。

來源：櫃買中心「轉(交)換公司債買賣斷交易行情表」CSV，2008 年起。每 5 個交易日取一天，可中斷續跑。
  python research_notes/cb_download.py
欄位：債券代號（前 4 碼＝發行公司股票代號）、名稱、明日參考價。當天在表上＝當天仍流通掛牌。
"""
import csv
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'cb.sqlite3'
URL = 'https://www.tpex.org.tw/storage/bond_zone/tradeinfo/cb/{0:%Y}/{0:%Y%m}/RSta0113.{0:%Y%m%d}-C.csv'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS cb(date TEXT, bond TEXT, name TEXT, ref REAL, PRIMARY KEY(date, bond))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT PRIMARY KEY, rows INT)')
    return c


def fetch(d):
    for k in range(4):
        try:
            req = urllib.request.Request(URL.format(d), headers={'User-Agent': 'Mozilla/5.0'})
            return urllib.request.urlopen(req, timeout=40).read().decode('cp950', 'replace')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return ''
        except OSError:
            pass
        time.sleep(10 * (k + 1))
    raise RuntimeError(f'{d:%Y-%m-%d} 抓取失敗')


def parse(text, d):
    if not text.startswith('TITLE'):
        return []
    y, m, day = map(int, re.search(r'日期:\s*(\d+)年(\d+)月(\d+)日', text).groups())
    assert (y + 1911, m, day) == (d.year, d.month, d.day), d
    out = []
    for r in csv.reader(text.splitlines()):
        if r and r[0] == 'BODY' and r[1].strip():
            ref = r[13].strip().replace(',', '')
            out.append((d.strftime('%Y-%m-%d'), r[1].strip(), r[2].strip(), float(ref) if ref else None))
    return out


def worker(days):
    c = con()
    have = {r[0] for r in c.execute('SELECT date FROM done')}
    for d in days:
        if d.strftime('%Y-%m-%d') in have:
            continue
        rows = parse(fetch(d), d)
        c.executemany('INSERT OR REPLACE INTO cb VALUES (?,?,?,?)', rows)
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?)', (d.strftime('%Y-%m-%d'), len(rows)))
        c.commit()
        time.sleep(1.5)
    c.close()


def main():
    close = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.DatetimeIndex(pd.to_datetime(close['date'] if 'date' in close.columns else close.index)).unique().sort_values()
    days = idx[(idx >= '2008-01-02') & (idx <= '2025-12-31')][::5]
    con().close()
    ts = [threading.Thread(target=worker, args=(days[i::2],)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    print(len(days), con().execute('SELECT COUNT(*), SUM(rows=0), MIN(date), MAX(date), SUM(rows) FROM done').fetchall())


if __name__ == '__main__':
    main()
