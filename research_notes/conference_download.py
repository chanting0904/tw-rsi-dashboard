# -*- coding: utf-8 -*-
"""法人說明會召開紀錄（研究用，只存本機 local_db/conference.sqlite3，不進 repo、不影響正式流程）。

來源：公開資訊觀測站「法人說明會一覽表」，依市場×年月整批查詢，可中斷續跑。
  python research_notes/conference_download.py
欄位：股票代號、召開日（跨日取第一天）。
"""
import re
import sqlite3
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'conference.sqlite3'
URL = 'https://mopsov.twse.com.tw/mops/web/ajax_t100sb02_1'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS conf(code TEXT, day TEXT, market TEXT, PRIMARY KEY(code, day))')
    c.execute('CREATE TABLE IF NOT EXISTS done(ym TEXT, market TEXT, rows INT, PRIMARY KEY(ym, market))')
    return c


def fetch(market, year, month):
    body = dict(encodeURIComponent=1, step=1, firstin=1, off=1, TYPEK=market, year=year - 1911, month=f'{month:02d}', co_id='')
    for k in range(5):
        try:
            r = requests.post(URL, headers={'User-Agent': 'Mozilla/5.0'}, data=body, timeout=60)
            r.encoding = 'utf-8'
            if r.status_code == 200 and ('<table' in r.text or '無符合' in r.text or '查無' in r.text):
                return r.text
        except requests.RequestException:
            pass
        time.sleep(30 * (k + 1))
    raise RuntimeError(f'{market} {year}-{month:02d} 查詢失敗')


def parse(text):
    out = set()
    for row in re.findall(r'<tr[^>]*class=.?(?:even|odd).*?</tr>', text, re.S):
        cells = [re.sub(r'<[^>]+>|&nbsp;|\s+', ' ', x).strip() for x in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
        m = re.match(r'(\d{2,3})/(\d{2})/(\d{2})', cells[2]) if len(cells) > 2 else None
        if m and re.fullmatch(r'\d{4}', cells[0]):
            out.add((cells[0], f'{int(m[1]) + 1911}-{m[2]}-{m[3]}'))
    return out


def main():
    c = con()
    have = set(c.execute('SELECT ym, market FROM done'))
    for y in range(2007, 2026):
        for m in range(1, 13):
            for market in ('sii', 'otc'):
                key = (f'{y}-{m:02d}', market)
                if key in have:
                    continue
                rows = parse(fetch(market, y, m))
                c.executemany('INSERT OR REPLACE INTO conf VALUES (?,?,?)', [(*r, market) for r in rows])
                c.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (*key, len(rows)))
                c.commit()
                time.sleep(4)
    print(c.execute('SELECT substr(ym,1,4), market, SUM(rows) FROM done GROUP BY 1,2').fetchall())


if __name__ == '__main__':
    main()
