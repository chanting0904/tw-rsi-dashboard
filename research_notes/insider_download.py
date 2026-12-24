# -*- coding: utf-8 -*-
"""內部人持股轉讓事前申報（研究用，只存本機 local_db/insider.sqlite3，不進 repo、不影響正式流程）。

來源：公開資訊觀測站「內部人持股轉讓事前申報彙總表」，依市場×月份區間整批查詢，可中斷續跑。
  python research_notes/insider_download.py
欄位：股票代號、申報日、轉讓方式、股數。不保存申報人姓名與身分。
"""
import re
import sqlite3
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_db' / 'insider.sqlite3'
URL = 'https://mopsov.twse.com.tw/mops/web/ajax_t56sb21'


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.execute('CREATE TABLE IF NOT EXISTS ins(code TEXT, day TEXT, way TEXT, shares INT, market TEXT, note TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS done(y INT, a INT, b INT, market TEXT, rows INT, PRIMARY KEY(y, a, market))')
    return c


def fetch(market, year, a, b):
    body = dict(encodeURIComponent=1, run='', step=1, sstep=1, firstin=1, TYPEK=market, year=year - 1911,
                smonth=f'{a:02d}', emonth=f'{b:02d}')
    for k in range(4):
        try:
            r = requests.post(URL, headers={'User-Agent': 'Mozilla/5.0'}, data=body, timeout=120)
            r.encoding = 'utf-8'
            if r.status_code == 200 and ('申報日期' in r.text or '無符合' in r.text or '查無' in r.text):
                return r.text
        except requests.RequestException:
            pass
        time.sleep(30 * (k + 1))
    raise RuntimeError(f'{market} {year} {a}-{b} 查詢失敗')


def parse(text):
    out, bad = [], 0
    for row in re.findall(r'<tr[^>]*>.*?</tr>', text, re.S):
        cells = [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>|&nbsp;', ' ', x)).strip()
                 for x in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
        k = next((i for i, x in enumerate(cells) if re.fullmatch(r'\d{2,3}/\d{2}/\d{2}', x)), None)
        if k is None:
            continue
        y, m, d = cells[k].split('/')
        code, way = cells[k + 1], cells[k + 5]
        n = cells[k + 6].replace(',', '')
        if not n.isdigit():     # 贈與、信託的股數放在「預定轉讓總股數」
            nums = [x.replace(',', '') for x in cells[k + 9:] if x.replace(',', '').isdigit()]
            n = nums[2] if len(nums) > 2 else ''
        if not re.fullmatch(r'\d{4}', code):
            continue
        if not way or not n:
            bad += 1
            continue
        out.append((code, f'{int(y) + 1911}-{m}-{d}', way, int(n), cells[0]))
    return out, bad


def main(step=2, years=range(2007, 2026)):
    c = con()
    have = {(y, a, m) for y, a, m in c.execute('SELECT y, a, market FROM done')}
    for y in years:
        for a in range(1, 13, step):
            for market in ('sii', 'otc'):
                if (y, a, market) in have:
                    continue
                rows, bad = parse(fetch(market, y, a, a + step - 1))
                c.executemany('INSERT INTO ins VALUES (?,?,?,?,?,?)', [(*r[:4], market, r[4]) for r in rows])
                c.execute('INSERT INTO done VALUES (?,?,?,?,?)', (y, a, a + step - 1, market, len(rows)))
                c.commit()
                print(y, a, market, len(rows), '無法解析', bad, flush=True)
                time.sleep(5)


if __name__ == '__main__':
    main()
