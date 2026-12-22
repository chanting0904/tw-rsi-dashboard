# -*- coding: utf-8 -*-
"""融資融券每日餘額（研究用，只存本機 local_db/margin.sqlite3，不進 repo、不影響正式流程）。

來源：證交所 MI_MARGN（上市）、櫃買中心 margin/balance（上櫃），自 2009-01-01 起逐交易日下載，可中斷續跑。
  python research_notes/margin_download.py [起日 YYYY-MM-DD] [迄日]
單位：張。欄位：融資買進／賣出／今日餘額、融券賣出／買進／今日餘額、資券互抵。
"""
import sqlite3
import sys
import time
import threading
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'margin.sqlite3'
H = {'User-Agent': 'Mozilla/5.0'}
num = lambda s: None if s in (None, '', '-', '--') else int(float(str(s).replace(',', '')))


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS margin(date TEXT, code TEXT, market TEXT, fin_buy INT, fin_sell INT, fin_bal INT,'
              ' short_sell INT, short_buy INT, short_bal INT, offset INT, PRIMARY KEY(date, code))')
    c.execute('CREATE TABLE IF NOT EXISTS done(date TEXT, market TEXT, rows INT, PRIMARY KEY(date, market))')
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


def twse(d):
    j = get(f'https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={d:%Y%m%d}&selectType=ALL&response=json')
    for t in j.get('tables', []):
        f = t.get('fields') or []
        if f[:2] == ['代號', '名稱'] and len(f) >= 15:
            return [(d.strftime('%Y-%m-%d'), x[0].strip(), 'tse', num(x[2]), num(x[3]), num(x[6]), num(x[9]), num(x[8]), num(x[12]), num(x[14]))
                    for x in t['data']]
    return []


def tpex(d):
    j = get(f'https://www.tpex.org.tw/www/zh-tw/margin/balance?date={d:%Y/%m/%d}&response=json')
    for t in j.get('tables', []):
        f = t.get('fields') or []
        if f[:2] == ['代號', '名稱'] and '資餘額' in f:
            i = {k: f.index(k) for k in ('資買', '資賣', '資餘額', '券賣', '券買', '券餘額', '資券相抵(張)')}
            return [(d.strftime('%Y-%m-%d'), x[0].strip(), 'otc', num(x[i['資買']]), num(x[i['資賣']]), num(x[i['資餘額']]),
                     num(x[i['券賣']]), num(x[i['券買']]), num(x[i['券餘額']]), num(x[i['資券相抵(張)']])) for x in t['data']]
    return []


def worker(market, fn, days, pause):
    c = con()
    have = {r[0] for r in c.execute('SELECT date FROM done WHERE market=?', (market,))}
    for d in days:
        if d.strftime('%Y-%m-%d') in have:
            continue
        rows = fn(d)
        c.executemany('INSERT OR REPLACE INTO margin VALUES (?,?,?,?,?,?,?,?,?,?)', rows)
        c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (d.strftime('%Y-%m-%d'), market, len(rows)))
        c.commit()
        if d.day <= 3 and d.month in (1, 7):
            print(market, d.date(), len(rows), flush=True)
        time.sleep(pause)
    c.close()


def main():
    a = pd.Timestamp(sys.argv[1] if len(sys.argv) > 1 else '2009-01-01')
    b = pd.Timestamp(sys.argv[2]) if len(sys.argv) > 2 else pd.Timestamp.today().normalize()
    close = pd.read_feather(ROOT / 'local_db' / 'close.feather')
    idx = pd.to_datetime(close[close.columns[0]] if 'date' in close.columns else close.index)
    days = [d for d in pd.DatetimeIndex(idx).unique().sort_values() if a <= d <= b]
    con().close()
    ts = [threading.Thread(target=worker, args=('tse', twse, days, 2.0)), threading.Thread(target=worker, args=('otc', tpex, days, 2.0))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    c = con()
    print(c.execute('SELECT market, COUNT(*), SUM(rows=0), MIN(date), MAX(date) FROM done GROUP BY market').fetchall())


if __name__ == '__main__':
    main()
